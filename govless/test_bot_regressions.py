#!/usr/bin/env python3
# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""Focused unit regressions for Telegram bot helper behavior."""

from __future__ import annotations

import importlib
import os
import sys
import types
import unittest
from pathlib import Path

# Keep existing English unit regressions deterministic even on a live server
# where /opt/govless/.language == "ru".
os.environ.setdefault("GOVLESS_BOT_LANG_FILES", "")
os.environ.setdefault("GOVLESS_BOT_LANGS_FILE", "")

ROOT = Path(__file__).resolve().parent
BOT_DIR = ROOT / "phase-a" / "bot"
sys.path.insert(0, str(BOT_DIR))


# Bot helper imports only need these types at import time; avoid aiohttp locally.
class _RpcError(Exception):
    def __init__(self, code_or_msg=0, message="", data=None, detail=None):
        if isinstance(code_or_msg, int):
            self.code = code_or_msg
            self.message = message
        else:
            self.code = -1
            self.message = str(code_or_msg)
        super().__init__(self.message)
        self.data = data if data is not None else detail
        self.detail = detail if detail is not None else data


class _RpcTransportError(Exception):
    pass


sys.modules.setdefault(
    "rpc",
    types.SimpleNamespace(
        GovlessRpcClient=object,
        RpcError=_RpcError,
        RpcTransportError=_RpcTransportError,
        set_current_tg_id=lambda _uid: None,
        reset_current_tg_id=lambda _token: None,
    ),
)


class _DummyFilter:
    def __getattr__(self, _name):
        return self

    def __call__(self, *_args, **_kwargs):
        return self

    def __eq__(self, _other):
        return self

    def __and__(self, _other):
        return self

    def __invert__(self):
        return self

    def in_(self, *_args, **_kwargs):
        return self

    def startswith(self, *_args, **_kwargs):
        return self

    def regexp(self, *_args, **_kwargs):
        return self


class _DummyRouter:
    def __init__(self, *_args, **_kwargs):
        pass

    def message(self, *_args, **_kwargs):
        return lambda fn: fn

    def callback_query(self, *_args, **_kwargs):
        return lambda fn: fn


class _DummyButton:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _DummyMarkup:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


sys.modules.setdefault(
    "aiogram",
    types.SimpleNamespace(F=_DummyFilter(), Router=_DummyRouter),
)
sys.modules.setdefault(
    "aiogram.filters",
    types.SimpleNamespace(
        Command=lambda *_args, **_kwargs: object(),
        CommandStart=lambda *_args, **_kwargs: object(),
        CommandObject=object,
    ),
)
sys.modules.setdefault(
    "aiogram.types",
    types.SimpleNamespace(
        BufferedInputFile=lambda data, filename="file": types.SimpleNamespace(
            data=data, filename=filename
        ),
        CallbackQuery=object,
        InlineKeyboardButton=_DummyButton,
        InlineKeyboardMarkup=_DummyMarkup,
        MenuButtonCommands=lambda **kw: types.SimpleNamespace(**kw),
        MenuButtonWebApp=lambda **kw: types.SimpleNamespace(**kw),
        Message=object,
        WebAppInfo=lambda **kw: types.SimpleNamespace(**kw),
    ),
)
sys.modules.setdefault("handlers.confirm", types.SimpleNamespace(ACTIONS={}, start_confirm=object()))

common = importlib.import_module("common")
clients = importlib.import_module("handlers.clients")


class BotRateLimitTests(unittest.TestCase):
    def test_callback_navigation_has_more_headroom_than_message_commands(self) -> None:
        limiter = common.RateLimiter()

        for _ in range(limiter.MESSAGE_PER_MINUTE):
            allowed, _retry_after = limiter.check(101, scope="callback")
            self.assertTrue(allowed)

        allowed, retry_after = limiter.check(101, scope="callback")

        self.assertTrue(allowed)
        self.assertIsNone(retry_after)

    def test_message_commands_still_enter_cooldown_after_ten_per_minute(self) -> None:
        limiter = common.RateLimiter()

        for _ in range(limiter.MESSAGE_PER_MINUTE):
            allowed, _retry_after = limiter.check(202, scope="message")
            self.assertTrue(allowed)

        allowed, retry_after = limiter.check(202, scope="message")

        self.assertFalse(allowed)
        self.assertEqual(retry_after, limiter.MESSAGE_COOLDOWN_SECONDS)


class BotResultFormattingTests(unittest.TestCase):
    def test_ok_result_is_not_rendered_as_python_dict(self) -> None:
        self.assertEqual(common.format_rpc_result_for_chat({"ok": True}), "")

    def test_new_subscription_url_result_is_human_readable(self) -> None:
        self.assertEqual(
            common.format_rpc_result_for_chat({"new_sub_url": "http://example/sub"}),
            "\nNew subscription URL:\n<code>http://example/sub</code>",
        )


class BotClientCardFormattingTests(unittest.TestCase):
    def test_expiry_timestamp_is_rendered_as_human_date(self) -> None:
        self.assertEqual(clients._fmt_expiry(1767225600), "2026-01-01 00:00 UTC")

    def test_expiry_zero_is_rendered_as_unlimited(self) -> None:
        self.assertEqual(clients._fmt_expiry(0), "—")

    def test_pro_client_card_prioritizes_subscription_before_direct_key(self) -> None:
        markup = clients._card_kb(
            {
                "uuid": "11111111-1111-1111-1111-111111111111",
                "enabled": True,
                "link": "vless://redacted",
                "sub_url": "https://example.test/sub/redacted",
            }
        )
        labels = [row[0].kwargs["text"] for row in markup.kwargs["inline_keyboard"] if row]

        self.assertLess(labels.index("🔗 Subscription URL"), labels.index("🔗 Send VLESS link"))


menu = importlib.import_module("handlers.menu")


class BotTlsModeViewTests(unittest.TestCase):
    def test_pro_tls_view_marks_active_option_and_exposes_three_modes(self) -> None:
        text, kb = menu._tls_view(
            {
                "available": True,
                "mode": "pro",
                "domain": "vpn.example.test",
                "transport": "tcp",
                "tls_version": "1.2",
                "vision": False,
            }
        )
        self.assertIn("TLS 1.2 only (no Vision)", text)
        cb_map = {
            row[0].kwargs["callback_data"]: row[0].kwargs["text"]
            for row in kb.kwargs["inline_keyboard"]
            if row
        }
        self.assertIn("tls:set:1.2-1.3", cb_map)
        self.assertIn("tls:set:1.2", cb_map)
        self.assertIn("tls:set:1.3", cb_map)
        self.assertTrue(cb_map["tls:set:1.2"].startswith("✅ "))
        self.assertFalse(cb_map["tls:set:1.2-1.3"].startswith("✅ "))

    def test_lite_tls_view_explains_reality_requires_tls13(self) -> None:
        text, kb = menu._tls_view({"available": False, "mode": "lite"})
        self.assertIn("Reality requires TLS 1.3", text)
        cbs = [row[0].kwargs["callback_data"] for row in kb.kwargs["inline_keyboard"] if row]
        self.assertNotIn("tls:set:1.2", cbs)

    def test_pro_without_active_inbound_shows_missing_inbound_message(self) -> None:
        text, _kb = menu._tls_view({"available": False, "mode": "pro"})
        self.assertIn("No active Pro TLS inbound found on port 443", text)
        self.assertNotIn("Reality requires TLS 1.3", text)

    def test_cb_tls_set_calls_rpc_and_updates_message(self) -> None:
        import asyncio

        calls = []

        class _FakeRpc:
            async def call(self, method, params):
                calls.append((method, params))
                return {
                    "available": True,
                    "mode": "pro",
                    "domain": "vpn.example.test",
                    "transport": "tcp",
                    "tls_version": params["tls_version"],
                    "vision": False,
                }

        edited = []
        answered = []

        class _FakeMsg:
            async def edit_text(self, text, **kw):
                edited.append((text, kw))

        class _FakeCall:
            data = "tls:set:1.2"
            from_user = types.SimpleNamespace(id=777)
            message = _FakeMsg()

            async def answer(self, text="", **kw):
                answered.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        orig_get_rpc = menu.get_rpc
        common.CONFIG.admin_ids.add(777)
        menu.get_rpc = lambda: _FakeRpc()
        try:
            asyncio.run(menu.cb_tls_set(_FakeCall()))
        finally:
            common.CONFIG.admin_ids.clear()
            common.CONFIG.admin_ids.update(orig_admins)
            menu.get_rpc = orig_get_rpc

        self.assertEqual(calls, [("tls.set", {"tls_version": "1.2"})])
        self.assertTrue(any("Switched to" in t for t, _ in edited))


class DaemonPanelUrlLiveOverlayTests(unittest.TestCase):
    def test_system_status_overlays_live_db_port_and_base_path_on_creds_url(self) -> None:
        import asyncio
        import sqlite3
        import tempfile

        sys.path.insert(0, str(ROOT / "phase-a"))
        sys.modules.setdefault(
            "aiohttp",
            types.SimpleNamespace(
                ClientSession=object,
                CookieJar=object,
                ClientError=Exception,
                ClientTimeout=lambda **_kw: None,
            ),
        )
        methods_mod = importlib.import_module("govlessctl.methods")
        state_mod = importlib.import_module("govlessctl.state_db")

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "x-ui.db"
            creds_path = Path(td) / "creds"
            creds6_path = Path(td) / "creds6"
            state_path = Path(td) / "state.db"

            con = sqlite3.connect(str(db_path))
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [("webPort", "17043"), ("webBasePath", "/admin")],
            )
            con.commit()
            con.close()

            creds_path.write_text(
                "USERNAME=admin\nPASSWORD=secret\nPORT=49280\nWEB_PATH=/old/\n"
                "URL=https://vpn.example.test:49280/old/\nMODE=pro\n",
                encoding="utf-8",
            )
            creds6_path.write_text(
                "URL=https://[2001:db8::1]:49280/old/\n",
                encoding="utf-8",
            )

            state_db = state_mod.StateDB(str(state_path))
            fake_xui = types.SimpleNamespace(url="https://127.0.0.1:17043/admin")
            m = methods_mod.Methods(state=state_db, xui=fake_xui, bot_env={})
            m._creds_path = str(creds_path)
            m._xui_db_path = str(db_path)

            orig_systemctl = methods_mod._systemctl_active
            orig_proc = methods_mod._proc_running
            orig_xver = methods_mod._xray_version
            orig_pver = methods_mod._xui_panel_version
            orig_inb = methods_mod.read_inbounds_from_db
            orig_cfg = methods_mod._read_config_json
            methods_mod._systemctl_active = lambda _u: True
            methods_mod._proc_running = lambda _p: True
            methods_mod._xray_version = lambda: "26.11.9"
            methods_mod._xui_panel_version = lambda: "v3.12.0"
            methods_mod.read_inbounds_from_db = lambda *_a, **_k: []
            methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.example.test"}
            try:
                st = asyncio.run(m.system_status({}, {"tg_id": 1}))
                self.assertEqual(st["panel_url"], "https://vpn.example.test:17043/admin/")
                methods_mod._read_config_json = lambda: {"mode": "lite", "server_ip": "2001:db8::1"}
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds6_path), str(db_path)),
                    "https://[2001:db8::1]:17043/admin/",
                )
            finally:
                methods_mod._systemctl_active = orig_systemctl
                methods_mod._proc_running = orig_proc
                methods_mod._xray_version = orig_xver
                methods_mod._xui_panel_version = orig_pver
                methods_mod.read_inbounds_from_db = orig_inb
                methods_mod._read_config_json = orig_cfg


def _load_control_plane_modules():
    import importlib.util

    sys.path.insert(0, str(ROOT / "phase-a"))
    sys.modules.setdefault(
        "aiohttp",
        types.SimpleNamespace(
            ClientSession=object,
            CookieJar=object,
            ClientError=Exception,
            ClientConnectionError=OSError,
            ClientTimeout=lambda **kw: types.SimpleNamespace(**kw),
            UnixConnector=lambda **kw: types.SimpleNamespace(**kw),
            TCPConnector=lambda **kw: types.SimpleNamespace(**kw),
        ),
    )
    # Ensure aiogram.Bot exists for handlers.webapp / handlers.admin
    aiogram_mod = sys.modules["aiogram"]
    if not hasattr(aiogram_mod, "Bot"):
        aiogram_mod.Bot = object
    state_mod = importlib.import_module("govlessctl.state_db")
    xui_mod = importlib.import_module("govlessctl.xui_client")
    methods_mod = importlib.import_module("govlessctl.methods")
    admin_mod = importlib.import_module("handlers.admin")
    webapp_mod = importlib.import_module("handlers.webapp")

    spec = importlib.util.spec_from_file_location("real_bot_rpc", BOT_DIR / "rpc.py")
    assert spec and spec.loader
    real_rpc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_rpc)
    return state_mod, xui_mod, methods_mod, admin_mod, webapp_mod, real_rpc


class ControlPlaneAndBotBugFixTests(unittest.TestCase):
    def test_ctl01_ctl05_ctl13_egress_strict_mode_and_ipv6_and_bot_env_perms(self) -> None:
        import os
        import subprocess
        import tempfile

        egress_sh = ROOT / "lib" / "egress.sh"
        with tempfile.TemporaryDirectory() as td:
            script = f"""
            set -euo pipefail
            RED=""; GREEN=""; YELLOW=""; CYAN=""; WHITE=""; NC=""
            export EGRESS_DIR="{td}/egress"
            export EGRESS_SYSTEMD_DIR="{td}/systemd"
            export EGRESS_PROBE_BIN="{td}/bin/govless-egress-probe"
            export BOT_ENV="{td}/etc/bot.env"
            t() {{ echo "$1"; }}
            tf() {{ echo "$@"; }}
            log_info() {{ :; }}
            systemctl() {{ return 3; }}
            source "{egress_sh}"
            # CTL-01: empty pool count, status, list, 1-key set_active / set_auto under set -euo pipefail
            [ "$(_egr_count)" = "0" ]
            egress_list >/dev/null
            egress_status >/dev/null
            mkdir -p "$EGRESS_DIR"
            cat > "$EGRESS_UP" <<'EOF'
vless://00000000-0000-4000-8000-000000000001@[2001:db8::1]:8443?security=tls&type=tcp#v6node
EOF
            egress_set_active 1
            egress_set_auto
            egress_list >/dev/null
            egress_status >/dev/null
            # CTL-13: IPv6 bracketed endpoint parsing & 0600 bot.env creation
            [ "$(egress_active_endpoint)" = "2001:db8::1 8443" ]
            egress_set_bot_proxy "socks5://127.0.0.1:10808"
            grep -q '^BOT_PROXY=socks5://127.0.0.1:10808$' "$BOT_ENV"
            egress_set_bot_proxy ""
            grep -q '^BOT_PROXY=$' "$BOT_ENV"
            # CTL-01 locale block without SIGPIPE
            LC_ALL=""
            if [[ "${{LC_ALL:-}}" != *UTF-8* && "${{LC_ALL:-}}" != *utf8* ]]; then
                _l=$(awk 'tolower($0) ~ /^(c|en_us)\\.utf-?8$/ {{print; exit}}' <<<"$(locale -a 2>/dev/null || true)" 2>/dev/null || true)
                if [ -n "$_l" ]; then export LC_ALL="$_l"; fi
            fi
            # CTL-01 / REV-CTL-01: egress_menu </dev/null exits cleanly on EOF (0ms, no fork storm),
            # and direct egress_add_key + >32-key egress_import + egress_remove_key pass under set -euo pipefail
            egress_rebuild() {{ return 0; }}
            egress_test() {{ return 0; }}
            egress_alt_enter() {{ :; }}
            egress_alt_leave() {{ :; }}
            egress_cur_hide() {{ :; }}
            egress_cur_show() {{ :; }}
            rm -f "$EGRESS_UP"
            egress_menu </dev/null
            egress_add_key "vless://00000000-0000-4000-8000-000000000001@198.51.100.1:443?security=tls&type=tcp#k1" >/dev/null
            [ "$(_egr_count)" = "1" ]
            egress_menu </dev/null
            big_links=""
            for n in $(seq 1 40); do
                big_links="${{big_links}}vless://00000000-0000-4000-8000-$(printf '%012d' "$n")@198.51.100.2:443?security=tls&type=tcp#k${{n}}"$'\n'
            done
            EGRESS_MAX=35 egress_import "$big_links" >/dev/null
            [ "$(_egr_count)" = "35" ]
            egress_remove_key 1 >/dev/null
            [ "$(_egr_count)" = "34" ]
            # CTL-05: 0-AWG sync tears down and egress_uninstall_all removes EGRESS_DIR
            egress_awg_sync
            egress_uninstall_all
            [ ! -d "$EGRESS_DIR" ]
            """
            res = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=15)
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            mode = os.stat(Path(td) / "etc" / "bot.env").st_mode & 0o777
            self.assertIn(mode, (0o600, 0o640))

    def test_ctl02_statedb_sets_0660_after_creating_fresh_db_and_reopen(self) -> None:
        import os
        import tempfile

        state_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "state.db"
            old_umask = os.umask(0o022)
            try:
                sdb = state_mod.StateDB(str(db_path))
                self.assertEqual(os.stat(db_path).st_mode & 0o777, 0o660)
                os.chmod(db_path, 0o644)
                sdb.reopen()
                self.assertEqual(os.stat(db_path).st_mode & 0o777, 0o660)
                sdb.close()
            finally:
                os.umask(old_umask)

    def test_ctl03_notifications_perms_tunnel_pref_and_html_escape(self) -> None:
        import asyncio
        import os
        import tempfile

        state_mod, _xui_mod, methods_mod, _admin_mod, webapp_mod, _real_rpc = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:2053"), bot_env={})
            m._etc_dir = td
            res = asyncio.run(
                m.notifications_set(
                    {"prefs": {"tunnel_url_changed": False, "client_added": True}},
                    {"tg_id": "12345"},
                )
            )
            self.assertTrue(res["ok"])
            pref_file = Path(td) / "notify.12345.json"
            self.assertEqual(os.stat(pref_file).st_mode & 0o777, 0o640)
            with self.assertRaises(methods_mod.MethodError) as ctx_err:
                asyncio.run(m.notifications_set({"prefs": {"client_added": True}}, {"tg_id": "../bad"}))
            self.assertEqual(ctx_err.exception.code, 401)

            # Verify notify_watcher HTML-escapes `<` and `&` and respects prefs
            qpath = Path(td) / "notify.queue"
            qpath.write_text(
                '{"event":"site_template_changed","message":"git failed: <tag> & err"}\n',
                encoding="utf-8",
            )
            sent = []

            class _FakeBot:
                async def send_message(self, chat_id, text, **kw):
                    sent.append((chat_id, text, kw))
                    raise asyncio.CancelledError()

            orig_q = webapp_mod.NOTIFY_QUEUE
            orig_tpl = webapp_mod.NOTIFY_PREFS_TEMPLATE
            orig_poll = webapp_mod.NOTIFY_POLL_SECONDS
            orig_refresh = webapp_mod.refresh_admins
            orig_admins = set(common.CONFIG.admin_ids)
            webapp_mod.NOTIFY_QUEUE = str(qpath)
            webapp_mod.NOTIFY_PREFS_TEMPLATE = str(Path(td) / "notify.{tg}.json")
            webapp_mod.NOTIFY_POLL_SECONDS = 0.0
            webapp_mod.refresh_admins = lambda **_k: asyncio.sleep(0)
            common.CONFIG.admin_ids = {12345}
            try:
                self.assertFalse(webapp_mod._wants_event(12345, "tunnel_url_changed"))
                try:
                    asyncio.run(webapp_mod.notify_watcher(_FakeBot()))
                except asyncio.CancelledError:
                    pass
            finally:
                webapp_mod.NOTIFY_QUEUE = orig_q
                webapp_mod.NOTIFY_PREFS_TEMPLATE = orig_tpl
                webapp_mod.NOTIFY_POLL_SECONDS = orig_poll
                webapp_mod.refresh_admins = orig_refresh
                common.CONFIG.admin_ids = orig_admins
            self.assertEqual(len(sent), 1)
            self.assertIn("&lt;tag&gt; &amp; err", sent[0][1])
            self.assertEqual(sent[0][2].get("parse_mode"), "HTML")
            sdb.close()

    def test_ctl04_traffic_unit_bytes_in_webapp_and_gib_in_bot(self) -> None:
        import asyncio

        _state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        # Sub-1-MiB byte cap (0.0005 GiB = 536870 B) must stay 536870 bytes when unit="bytes"
        self.assertEqual(methods_mod._traffic_limit_to_bytes(536870, unit="bytes"), 536870)
        self.assertEqual(methods_mod._traffic_limit_to_bytes(50, unit="gib"), 50 * 1024**3)

        app_jsx = (ROOT / "phase-a" / "webapp" / "dist" / "app.jsx").read_text(encoding="utf-8")
        app_js = (ROOT / "phase-a" / "webapp" / "dist" / "app.js").read_text(encoding="utf-8")
        self.assertIn('params.traffic_unit = "bytes"', app_jsx)
        self.assertIn('fields.traffic_unit = "bytes"', app_jsx)
        self.assertIn('params.traffic_unit = "bytes"', app_js)
        self.assertIn('fields.traffic_unit = "bytes"', app_js)

        calls = []

        class _FakeRpc:
            async def call(self, method, params):
                calls.append((method, params))
                if method == "client.list":
                    return [{"uuid": "11111111-1111-1111-1111-111111111111", "name": "alice", "enabled": True}]
                return {"uuid": "11111111-1111-1111-1111-111111111111", "link": "vless://x"}

        class _FakeMsg:
            from_user = types.SimpleNamespace(id=777)

            async def answer(self, *_a, **_kw):
                pass

        orig_admins = set(common.CONFIG.admin_ids)
        orig_get_rpc = clients.get_rpc
        common.CONFIG.admin_ids.add(777)
        clients.get_rpc = lambda: _FakeRpc()
        try:
            asyncio.run(clients.cmd_add_client(_FakeMsg(), types.SimpleNamespace(args="alice 25")))
            asyncio.run(clients.cmd_set_limit(_FakeMsg(), types.SimpleNamespace(args="alice 40")))
        finally:
            common.CONFIG.admin_ids = orig_admins
            clients.get_rpc = orig_get_rpc

        add_call = next(p for m, p in calls if m == "client.add")
        upd_call = next(p for m, p in calls if m == "client.update")
        self.assertEqual(add_call["traffic_unit"], "gib")
        self.assertEqual(upd_call["fields"]["traffic_unit"], "gib")

    def test_ctl06_ctl12_ctl14_qalive04_systemd_and_webapp_hygiene(self) -> None:
        import re

        extract_sh = (ROOT / "phase-a" / "systemd" / "bin" / "govless-tunnel-url-extract").read_text(encoding="utf-8")
        bot_unit = (ROOT / "phase-a" / "systemd" / "govless-bot.service").read_text(encoding="utf-8")
        install_sh = (ROOT / "phase-a" / "systemd" / "install" / "install_phase_a.sh").read_text(encoding="utf-8")
        app_jsx = (ROOT / "phase-a" / "webapp" / "dist" / "app.jsx").read_text(encoding="utf-8")
        index_html = (ROOT / "phase-a" / "webapp" / "dist" / "index.html").read_text(encoding="utf-8")

        self.assertNotIn("reload-or-restart govless-bot", extract_sh)
        self.assertIn("ExecReload=/bin/true", bot_unit)
        # QA-LIVE-04: sites-available checked before sites-enabled + readlink -f
        self.assertLess(
            install_sh.index("            /etc/nginx/sites-available/govless \\"),
            install_sh.index("            /etc/nginx/sites-enabled/govless \\"),
        )
        self.assertIn("readlink -f", install_sh)
        self.assertIn('elif [ "$MODE" = "pro" ]', install_sh)

        # CTL-12: every L.<key> used in app.jsx exists in STR.ru and STR.en
        m_ru = re.search(r"\n  ru\s*:\s*\{", app_jsx)
        assert m_ru
        b = app_jsx.index("{", m_ru.start())
        d = 0
        j = b
        while j < len(app_jsx):
            if app_jsx[j] == "{":
                d += 1
            elif app_jsx[j] == "}":
                d -= 1
                if d == 0:
                    break
            j += 1
        ru_body = re.sub(r'"(?:[^"\\]|\\.)*"', '""', app_jsx[b + 1 : j])
        ru_keys = set(re.findall(r"([A-Za-z_]\w*)\s*:", ru_body))
        used_keys = set(re.findall(r"\bL\.([A-Za-z_]\w*)", app_jsx))
        self.assertEqual(sorted(used_keys - ru_keys), [])
        # REV-CTL-03: govlessctl CLI socket timeout matches 190s long-RPC budget
        cli_mod = importlib.import_module("govlessctl.cli")
        self.assertEqual(cli_mod.SOCKET_TIMEOUT_SECONDS, 190)

        # CTL-14: TG.close() wired in Header, react.production.min.js + fresh cache bust in index.html
        self.assertIn("TG.close()", app_jsx)
        self.assertIn("react.production.min.js", index_html)
        self.assertIn("app.js?v=20270102-1510", index_html)
        self.assertIn("style.css?v=20270102-1510", index_html)

    def test_ctl08_rpc_timeout_no_mutating_retry_and_qalive02_repair_env(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, _admin_mod, _webapp_mod, real_rpc = _load_control_plane_modules()

        # 1. Mutating RPC must NOT retry on asyncio.TimeoutError, whereas read-only RPC retries 3x
        posts = []

        class _TimeoutSession:
            closed = False

            def post(self, _url, **kw):
                posts.append(kw.get("timeout"))

                class _Ctx:
                    async def __aenter__(self):
                        raise asyncio.TimeoutError("simulated timeout")

                    async def __aexit__(self, *_a):
                        return False

                return _Ctx()

        client = real_rpc.GovlessRpcClient()
        client._session = _TimeoutSession()
        orig_backoff = real_rpc.RETRY_BACKOFF_SECONDS
        real_rpc.RETRY_BACKOFF_SECONDS = 0.0
        try:
            with self.assertRaises(real_rpc.RpcTransportError):
                asyncio.run(client.call("backup.create", {}))
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0].total, 190.0)

            posts.clear()
            with self.assertRaises(real_rpc.RpcTransportError):
                asyncio.run(client.call("system.status", {}))
            self.assertEqual(len(posts), 3)
        finally:
            real_rpc.RETRY_BACKOFF_SECONDS = orig_backoff

        # 2. QA-LIVE-02: repair_run passes GOVLESS_FROM_DAEMON=1 asynchronously
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            fake_xui = types.SimpleNamespace(
                url="http://127.0.0.1:2053",
                _logged_in_at=123.0,
                _creds_from_disk=False,
                _apply_creds=lambda _c: None,
            )
            m = methods_mod.Methods(state=sdb, xui=fake_xui, bot_env={})
            seen_cmds = []

            async def _fake_exec(cmd, *, timeout=30.0):
                seen_cmds.append((cmd, timeout))
                return 0, "ok-out", ""

            orig_exec = methods_mod._run_exec
            methods_mod._run_exec = _fake_exec
            try:
                res = asyncio.run(m.repair_run({}, {"tg_id": 1}))
            finally:
                methods_mod._run_exec = orig_exec
            self.assertTrue(res["ok"])
            self.assertTrue(any("GOVLESS_FROM_DAEMON=1 repair_user_facing" in " ".join(c) for c, _ in seen_cmds))
            sdb.close()

    def test_ctl09_cert_force_renew_validation_and_single_use_confirm_token(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:2053"), bot_env={})

            for bad in ("--help", "-v", "..", "../etc/passwd", "127.0.0.1", "10.0.0.1"):
                with self.assertRaises(methods_mod.MethodError) as err_ctx:
                    asyncio.run(m.cert_force_renew({"domain_or_ip": bad}, {"tg_id": 1}))
                self.assertEqual(err_ctx.exception.code, 400, msg=f"accepted {bad}")

            # Raw confirm string without server-issued confirm_token must get 412 with token
            with self.assertRaises(methods_mod.MethodError) as confirm_ctx:
                asyncio.run(
                    m.cert_force_renew(
                        {"domain_or_ip": "vpn.example.com", "confirm": "RENEW vpn.example.com"},
                        {"tg_id": 1},
                    )
                )
            self.assertEqual(confirm_ctx.exception.code, 412)
            self.assertTrue(confirm_ctx.exception.data["confirm_token"])
            sdb.close()

    def test_ctl10_dynamic_admins_exact_name_priority_audit_chunking_and_claim_codes(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, admin_mod, *_ = _load_control_plane_modules()

        # 1. Exact client name "cafe" beats earlier client's UUID prefix "cafe1234-..."
        orig_fetch = clients._fetch_clients

        async def _fake_fetch():
            return [
                {"uuid": "cafe1234-1111-1111-1111-111111111111", "name": "alice"},
                {"uuid": "99999999-2222-2222-2222-222222222222", "name": "cafe"},
            ]

        clients._fetch_clients = _fake_fetch
        try:
            picked = asyncio.run(clients._resolve_identifier("cafe"))
            self.assertEqual(picked["name"], "cafe")
            picked_pref = asyncio.run(clients._resolve_identifier("cafe1234"))
            self.assertEqual(picked_pref["name"], "alice")
        finally:
            clients._fetch_clients = orig_fetch

        # 2. admin_only refreshes CONFIG.admin_ids via admin.list on miss
        orig_admins = set(common.CONFIG.admin_ids)
        orig_env_admins = set(common.CONFIG.env_admin_ids)
        orig_last = common._LAST_ADMIN_REFRESH
        orig_rpc = common.get_rpc

        class _AdminRpc:
            async def call(self, method, _params):
                if method == "admin.list":
                    return ["88888"]
                return {}

        called_ok = []

        @common.admin_only
        async def _protected(ev):
            called_ok.append(ev.from_user.id)

        common.CONFIG.admin_ids = set()
        common.CONFIG.env_admin_ids = set()
        common._LAST_ADMIN_REFRESH = 0.0
        common.get_rpc = lambda: _AdminRpc()
        try:
            asyncio.run(_protected(types.SimpleNamespace(from_user=types.SimpleNamespace(id=88888))))
            self.assertEqual(called_ok, [88888])
        finally:
            common.CONFIG.admin_ids = orig_admins
            common.CONFIG.env_admin_ids = orig_env_admins
            common._LAST_ADMIN_REFRESH = orig_last
            common.get_rpc = orig_rpc

        # 3. /audit chunks on whole lines so <code> tags are never split
        chunks_sent = []
        tc = self

        class _AuditRpc:
            async def call(self, method, _params):
                tc.assertEqual(method, "audit.tail")
                return [
                    {"ts": 1767225600, "admin_tg": "1", "action": "client.update", "target": "x" * 180}
                    for _ in range(45)
                ]

        class _AuditMsg:
            from_user = types.SimpleNamespace(id=777)

            async def answer(self, text, **kw):
                chunks_sent.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        orig_admin_rpc = admin_mod.get_rpc
        common.CONFIG.admin_ids.add(777)
        admin_mod.get_rpc = lambda: _AuditRpc()
        try:
            asyncio.run(admin_mod.cmd_audit(_AuditMsg(), types.SimpleNamespace(args="45")))
        finally:
            common.CONFIG.admin_ids = orig_admins
            admin_mod.get_rpc = orig_admin_rpc

        self.assertGreater(len(chunks_sent), 1)
        for text, _kw in chunks_sent:
            self.assertLessEqual(len(text), 4000)
            self.assertEqual(text.count("<code>"), text.count("</code>"))

        # 4. admin_claim distinguishes 403 invalid token vs 409 already claimed
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(
                state=sdb,
                xui=types.SimpleNamespace(url="http://127.0.0.1:2053"),
                bot_env={"ADMIN_CLAIM_TOKEN": "good-secret"},
            )
            with self.assertRaises(methods_mod.MethodError) as bad_tok:
                asyncio.run(m.admin_claim({"token": "wrong-secret", "tg_id": "111"}, {}))
            self.assertEqual(bad_tok.exception.code, 403)

            ok_res = asyncio.run(m.admin_claim({"token": "good-secret", "tg_id": "111"}, {}))
            self.assertTrue(ok_res["ok"])

            with self.assertRaises(methods_mod.MethodError) as claimed_err:
                asyncio.run(m.admin_claim({"token": "wrong-secret", "tg_id": "222"}, {}))
            self.assertEqual(claimed_err.exception.code, 409)
            sdb.close()

    def test_ctl11_qalive01_qalive05_qalive06_xui_v312_sync_and_mode_hygiene(self) -> None:
        import asyncio
        import sqlite3
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()

        # 1. String booleans in _normalize_client_payload
        self.assertFalse(xui_mod._normalize_client_payload({"enable": "false"})["enable"])
        self.assertFalse(xui_mod._normalize_client_payload({"enable": "0"})["enable"])
        self.assertTrue(xui_mod._normalize_client_payload({"enable": "true"})["enable"])

        # 2. QA-LIVE-06: build_vless_links skips disabled clients & honors default_fp on Pro TLS
        inbounds = [
            {
                "id": 1,
                "enable": 1,
                "protocol": "vless",
                "port": 443,
                "settings_obj": {
                    "clients": [
                        {"id": "11111111-1111-1111-1111-111111111111", "email": "active-u", "enable": True},
                        {"id": "22222222-2222-2222-2222-222222222222", "email": "disabled-u", "enable": False},
                    ]
                },
                "stream_obj": {"network": "tcp", "security": "tls", "tlsSettings": {"serverName": "vpn.example.com"}},
            }
        ]
        links = xui_mod.build_vless_links("vpn.example.com", inbounds, only_enabled=True, default_fp="chrome")
        self.assertEqual([x["name"] for x in links], ["active-u"])
        self.assertIn("fp=chrome", links[0]["link"])

        # 3. QA-LIVE-01: toggle_inbound calls /panel/api/inbounds/setEnable/<id> first
        req_calls = []

        class _TestXui(xui_mod.XuiClient):
            def __init__(self):
                self._enabled = True

            async def get_inbound(self, inbound_id: int):
                return {"id": inbound_id, "port": 443, "enable": self._enabled, "settings": "{}"}

            async def _request(self, method: str, path: str, *, json_body=None, data=None, retries=3):
                req_calls.append((method, path, json_body))
                if "/setEnable/" in path:
                    self._enabled = bool(json_body["enable"])
                return {"success": True}

        tx = _TestXui()
        asyncio.run(tx.toggle_inbound(1, False))
        self.assertEqual(req_calls[0], ("POST", "/panel/api/inbounds/setEnable/1", {"enable": False}))

        # 4. CTL-11 & QA-LIVE-05: client_traffics.enable, v3 clients table dup check, and Lite site.template_status
        with tempfile.TemporaryDirectory() as td:
            xui_db = Path(td) / "x-ui.db"
            con = sqlite3.connect(str(xui_db))
            con.execute("CREATE TABLE clients(id TEXT, email TEXT UNIQUE)")
            con.execute("INSERT INTO clients VALUES('99999999-9999-9999-9999-999999999999', 'orphan-bob')")
            con.commit()
            con.close()

            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            fake_xui = types.SimpleNamespace(
                url="http://127.0.0.1:2053",
                get_onlines=lambda: asyncio.sleep(0, result=[]),
            )
            m = methods_mod.Methods(state=sdb, xui=fake_xui, bot_env={})

            orig_inb = methods_mod.read_inbounds_from_db
            orig_tf = methods_mod.read_client_traffics_from_db
            orig_cfg = methods_mod._read_config_json
            orig_set = methods_mod.read_xui_settings_from_db
            orig_db_path = methods_mod.XUI_DB_PATH
            methods_mod.read_inbounds_from_db = lambda *_a, **_k: inbounds
            methods_mod.read_client_traffics_from_db = lambda *_a, **_k: {"active-u": {"up": 10, "down": 20, "enable": 0}}
            methods_mod._read_config_json = lambda: {"mode": "lite", "server_ip": "45.15.162.157", "domain": "stale-pro.example.com"}
            methods_mod.read_xui_settings_from_db = lambda *_a, **_k: {}
            # REV-CTL-02: monkeypatch ONLY methods_mod.XUI_DB_PATH (no read_client_emails_from_db override)
            methods_mod.XUI_DB_PATH = str(xui_db)
            try:
                clist = asyncio.run(m.client_list({}, {"tg_id": 1}))
                by_name = {c["name"]: c for c in clist}
                self.assertFalse(by_name["active-u"]["enabled"])
                self.assertEqual(by_name["active-u"]["link"], "")

                with self.assertRaises(methods_mod.MethodError) as dup_err:
                    asyncio.run(m.client_add({"name": "Orphan-Bob"}, {"tg_id": 1}))
                self.assertEqual(dup_err.exception.code, 409)

                st = asyncio.run(m.site_template_status({}, {"tg_id": 1}))
                self.assertFalse(st["available"])
                self.assertIsNone(st["domain"])
                self.assertIsNone(st["current"])
            finally:
                methods_mod.read_inbounds_from_db = orig_inb
                methods_mod.read_client_traffics_from_db = orig_tf
                methods_mod._read_config_json = orig_cfg
                methods_mod.read_xui_settings_from_db = orig_set
                methods_mod.XUI_DB_PATH = orig_db_path
                sdb.close()


class Round2PhaseARegressionTests(unittest.TestCase):
    def test_r2_01_r2_14_r2_18_xui_client_flow_override_uuid_and_vless_links(self) -> None:
        import asyncio
        import sqlite3
        import tempfile

        _state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()

        with tempfile.TemporaryDirectory() as td:
            xui_db = Path(td) / "x-ui.db"
            con = sqlite3.connect(str(xui_db))
            con.execute(
                "CREATE TABLE clients("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, uuid TEXT, flow TEXT)"
            )
            con.execute(
                "CREATE TABLE client_inbounds("
                "client_id INTEGER, inbound_id INTEGER, flow_override TEXT)"
            )
            uid1 = "11111111-1111-1111-1111-111111111111"
            uid2 = "22222222-2222-2222-2222-222222222222"
            con.execute("INSERT INTO clients(email, uuid, flow) VALUES(?, ?, '')", ("alice", uid1))
            con.execute("INSERT INTO clients(email, uuid, flow) VALUES(?, ?, '')", ("bob", uid2))
            # alice has stale flow_override="xtls-rprx-vision" on inbound 7 while clients.flow==""
            con.execute("INSERT INTO client_inbounds VALUES(1, 7, 'xtls-rprx-vision')")
            con.execute("INSERT INTO client_inbounds VALUES(2, 7, '')")
            con.commit()
            con.close()

            # R2-14: read_client_emails_from_db selects clients.uuid instead of integer clients.id
            em_map = xui_mod.read_client_emails_from_db(str(xui_db))
            self.assertEqual(em_map["alice"], {uid1})
            inb_rows = [{"settings_obj": {"clients": [{"id": uid1, "email": "alice"}]}}]
            excl = methods_mod._collect_existing_emails(
                inb_rows, exclude_uuid=uid1, db_path=str(xui_db)
            )
            self.assertNotIn("alice", excl)
            self.assertIn("bob", excl)

            # R2-01: update_inbound_tls_version inspects client_inbounds.flow_override
            updated_calls = []

            class _FlowXui(xui_mod.XuiClient):
                def __init__(self, db_p: str):
                    self._db_path = db_p

                async def get_inbound(self, inbound_id: int):
                    return {
                        "id": inbound_id,
                        "port": 443,
                        "settings": '{"clients":['
                        '{"id":"11111111-1111-1111-1111-111111111111","email":"alice","flow":""},'
                        '{"id":"22222222-2222-2222-2222-222222222222","email":"bob","flow":""}]}',
                        "streamSettings": '{"network":"tcp","security":"tls","tlsSettings":{"minVersion":"1.2","maxVersion":"1.3"}}',
                    }

                async def update_client(self, inbound_id: int, uuid: str, client_obj: dict, *, old_email=None):
                    updated_calls.append((inbound_id, uuid, client_obj["email"], client_obj["flow"]))
                    return {"success": True}

                async def _request(self, method: str, path: str, *, json_body=None, data=None, retries=3):
                    return {"success": True}

                async def restart_xray(self):
                    return {"success": True}

            fx = _FlowXui(str(xui_db))
            # Target TLS 1.2 -> target_flow == "". Only alice has flow_override="xtls-rprx-vision".
            asyncio.run(fx.update_inbound_tls_version(7, "1.2", "1.2"))
            self.assertEqual(updated_calls, [(7, uid1, "alice", "")])

        # R2-18: build_vless_links brackets IPv6, URL-encodes pbk/sni/fp/sid, and emits xhttp &host=
        v6_inbounds = [
            {
                "id": 3,
                "enable": 1,
                "protocol": "vless",
                "port": 443,
                "settings_obj": {
                    "clients": [{"id": uid1, "email": "alice", "enable": True}]
                },
                "stream_obj": {
                    "network": "xhttp",
                    "security": "reality",
                    "realitySettings": {
                        "settings": {"publicKey": "AbCd+Ef/Gh=", "fingerprint": "safari"},
                        "serverNames": ["www.icloud.com"],
                        "shortIds": ["01ab"],
                    },
                    "xhttpSettings": {
                        "path": "/api/v1",
                        "mode": "packet-up",
                        "host": "cdn.example.com",
                    },
                },
            }
        ]
        built = xui_mod.build_vless_links("2001:db8::1", v6_inbounds, only_enabled=True)
        self.assertEqual(len(built), 1)
        uri = built[0]["link"]
        self.assertIn("@[2001:db8::1]:443?", uri)
        self.assertIn("pbk=AbCd%2BEf%2FGh%3D", uri)
        self.assertIn("&host=cdn.example.com", uri)
        self.assertIn("&mode=packet-up", uri)

    def test_r2_02_r2_03_r2_04_backup_restore_corrupt_statedb_maint_lock_and_stdin_xuilogin(self) -> None:
        import asyncio
        import os
        import sqlite3
        import subprocess
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()

        # R2-03: _lib_bash sources lib/website.sh so generate_nginx_pro_config & teardown_lite_nginx exist
        orig_env = os.environ.get("GOVLESS_INSTALLER")
        os.environ["GOVLESS_INSTALLER"] = str(ROOT / "govless.sh")
        try:
            cmd = methods_mod._lib_bash(
                "declare -F generate_nginx_pro_config >/dev/null && declare -F teardown_lite_nginx >/dev/null"
            )
            self.assertIn("source lib/website.sh 2>/dev/null || true;", cmd[2])
            chk = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            self.assertEqual(chk.returncode, 0, msg=chk.stderr)
        finally:
            if orig_env is None:
                os.environ.pop("GOVLESS_INSTALLER", None)
            else:
                os.environ["GOVLESS_INSTALLER"] = orig_env

        # R2-02: StateDB.reopen() quarantines corrupt state.db and leaves self.conn usable
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / "state.db"
            sdb = state_mod.StateDB(str(db_p))
            sdb.invite_admin("777")
            sdb.close()
            db_p.write_bytes(b"NOT A SQLITE DATABASE AT ALL")
            sdb.reopen()
            # Must NOT raise ProgrammingError: Cannot operate on a closed database
            sdb.audit("777", "post.corrupt", "ok")
            self.assertEqual(len(sdb.audit_tail(5)), 1)
            corrupt_files = list(Path(td).glob("state.db.corrupt.*"))
            self.assertGreaterEqual(len(corrupt_files), 1)
            sdb.close()

        # R2-02: backup_restore path/symlink/non-tgz/nested validation
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            bdir.mkdir()
            sub = bdir / "nested"
            sub.mkdir()
            real_tgz = bdir / "govless-20261218T120000Z.tgz"
            real_tgz.write_bytes(b"dummy")
            nested_tgz = sub / "govless-20261218T120000Z.tgz"
            nested_tgz.write_bytes(b"dummy")
            bad_ext = bdir / "govless.tar"
            bad_ext.write_bytes(b"dummy")
            outside = Path(td) / "outside.tgz"
            outside.write_bytes(b"dummy")
            sym_out = bdir / "sym-out.tgz"
            os.symlink(str(outside), str(sym_out))
            sym_in = bdir / "sym-in.tgz"
            os.symlink(str(real_tgz), str(sym_in))

            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:2053"), bot_env={})
            m._backup_dir = str(bdir)

            for bad_path in (str(sym_out), str(sym_in), str(nested_tgz), str(bad_ext), f"{bdir}/../outside.tgz"):
                with self.assertRaises(methods_mod.MethodError) as ctx_err:
                    asyncio.run(m.backup_restore({"path": bad_path}, {"tg_id": 1}))
                self.assertEqual(ctx_err.exception.code, 400, msg=f"failed to reject {bad_path}")

            with self.assertRaises(methods_mod.MethodError) as nf_err:
                asyncio.run(m.backup_restore({"path": str(bdir / "missing.tgz")}, {"tg_id": 1}))
            self.assertEqual(nf_err.exception.code, 404)

            # Valid .tgz reaches 412 confirm prompt
            with self.assertRaises(methods_mod.MethodError) as cf_err:
                asyncio.run(m.backup_restore({"path": str(real_tgz)}, {"tg_id": 1}))
            self.assertEqual(cf_err.exception.code, 412)

            # R2-04: _maint_lock serializes concurrent backup_create + repair_run, and backup_create extracts exact path
            active_count = 0
            max_active = 0
            older_exact = bdir / "govless-20261218T010101Z-2.tgz"
            older_exact.write_bytes(b"exact-archive")
            newer_other = bdir / "govless-20261218T090909Z.tgz"
            newer_other.write_bytes(b"newer-unrelated")
            os.utime(str(older_exact), (1000, 1000))
            os.utime(str(newer_other), (2000, 2000))

            async def _serial_exec(cmd, *, timeout=30.0, stdin_data=None):
                nonlocal active_count, max_active
                active_count += 1
                max_active = max(max_active, active_count)
                await asyncio.sleep(0.05)
                active_count -= 1
                joined = " ".join(cmd)
                if "backup_govless" in joined:
                    return 0, f"\x1b[32m✓\x1b[0m Backup: {older_exact} (12K, 4 files)\n", ""
                return 0, "repair-ok", ""

            fake_xui = types.SimpleNamespace(
                url="http://127.0.0.1:2053",
                _logged_in_at=1.0,
                _creds_from_disk=False,
                _apply_creds=lambda _c: None,
            )
            m.xui = fake_xui
            orig_exec = methods_mod._run_exec
            methods_mod._run_exec = _serial_exec
            try:
                async def _burst():
                    return await asyncio.gather(
                        m.backup_create({}, {"tg_id": 1}),
                        m.repair_run({}, {"tg_id": 1}),
                    )

                bk_res, rp_res = asyncio.run(_burst())
            finally:
                methods_mod._run_exec = orig_exec

            self.assertEqual(max_active, 1)
            self.assertEqual(bk_res["path"], str(older_exact))
            self.assertTrue(rp_res["ok"])

            # R2-04: panel_creds_rotate feeds credentials via stdin to keyinstall.py xuilogin (never on argv!)
            xui_db = Path(td) / "x-ui.db"
            con = sqlite3.connect(str(xui_db))
            con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
            con.execute("INSERT INTO users VALUES(1, 'oldadmin', 'oldpass')")
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            con.execute("INSERT INTO settings VALUES('secret', 'oldsecret')")
            con.commit()
            con.close()

            creds_f = Path(td) / "govless_credentials"
            creds_f.write_text("USERNAME=oldadmin\nPASSWORD=oldpass\nURL=https://127.0.0.1:2053/\n", encoding="utf-8")

            exec_records = []
            real_run_exec = methods_mod._run_exec

            async def _spy_exec(cmd, *, timeout=30.0, stdin_data=None):
                exec_records.append((list(cmd), stdin_data))
                if cmd and cmd[0] == "systemctl":
                    return 0, "", ""
                return await real_run_exec(cmd, timeout=timeout, stdin_data=stdin_data)

            class _RotateXui:
                url = "https://127.0.0.1:2053"
                username = "oldadmin"
                password = "oldpass"
                creds = {"USERNAME": "oldadmin", "PASSWORD": "oldpass"}
                _logged_in_at = 0.0
                _creds_from_disk = False

                def _apply_creds(self, c):
                    self.creds.update(c)

                async def close(self):
                    pass

                async def _login(self):
                    self._logged_in_at = 1.0

            m.xui = _RotateXui()
            m._xui_db_path = str(xui_db)
            m._creds_path = str(creds_f)
            orig_sleep = asyncio.sleep
            orig_notify = m._notify
            m._notify = lambda *_a, **_kw: orig_sleep(0)
            orig_xui_db_global = methods_mod.XUI_DB_PATH
            methods_mod.XUI_DB_PATH = str(xui_db)
            methods_mod._run_exec = _spy_exec

            async def _fast_sleep(_d):
                await orig_sleep(0)

            asyncio.sleep = _fast_sleep
            try:
                with self.assertRaises(methods_mod.MethodError) as rot_412:
                    asyncio.run(m.panel_creds_rotate({}, {"tg_id": 1}))
                self.assertEqual(rot_412.exception.code, 412)
                tok = rot_412.exception.data["confirm_token"]
                rot_res = asyncio.run(
                    m.panel_creds_rotate(
                        {"confirm": "ROTATE PANEL", "confirm_token": tok},
                        {"tg_id": 1},
                    )
                )
            finally:
                m._notify = orig_notify
                asyncio.sleep = orig_sleep
                methods_mod._run_exec = real_run_exec
                methods_mod.XUI_DB_PATH = orig_xui_db_global

            self.assertTrue(rot_res["ok"])
            new_u, new_p = rot_res["username"], rot_res["password"]
            # Assert no subprocess argv contained -password or new_pass!
            for argv_list, _stdin in exec_records:
                self.assertNotIn("-password", argv_list)
                self.assertNotIn(new_p, argv_list)
                self.assertNotIn(new_u, argv_list)
            self.assertTrue(any("xuilogin" in a for a, _ in exec_records))
            con = sqlite3.connect(str(xui_db))
            db_u, db_p = con.execute("SELECT username, password FROM users WHERE id=1").fetchone()
            db_sec = con.execute("SELECT value FROM settings WHERE key='secret'").fetchone()[0]
            con.close()
            self.assertEqual(db_u, new_u)
            self.assertEqual(db_p, new_p)
            self.assertNotEqual(db_sec, "oldsecret")
            sdb.close()

        # R2-04: XuiClient._request recovers cleanly when session raises RuntimeError("Session is closed")
        created_sessions = 0

        class _ClosingFirstSession:
            def __init__(self, fail_closed: bool):
                self.closed = False
                self._fail_closed = fail_closed

            def request(self, *_a, **_kw):
                fail = self._fail_closed

                class _Ctx:
                    async def __aenter__(self):
                        if fail:
                            raise RuntimeError("Session is closed")
                        return types.SimpleNamespace(
                            status=200,
                            text=lambda: asyncio.sleep(0, result='{"success":true,"obj":["ok"]}'),
                        )

                    async def __aexit__(self, *_e):
                        return False

                return _Ctx()

            async def close(self):
                self.closed = True

        class _ResilientXui(xui_mod.XuiClient):
            def __init__(self):
                self.url = "http://127.0.0.1:2053"
                self._session = None
                self._csrf = "tok"
                self._login_lock = asyncio.Lock()
                self._login_lock_loop = None
                self._logged_in_at = 9999999999.0

            async def _login(self):
                return

            async def _ensure_session(self):
                nonlocal created_sessions
                if self._session is None or self._session.closed:
                    created_sessions += 1
                    self._session = _ClosingFirstSession(fail_closed=(created_sessions == 1))
                return self._session

        rx = _ResilientXui()
        resp = asyncio.run(rx._request("GET", "/panel/api/inbounds/list"))
        self.assertEqual(created_sessions, 2)
        self.assertEqual(resp["obj"], ["ok"])

    def test_r2_06_daemon_415_missing_ct_pro_loopback_admin_isolation_and_lru_cap(self) -> None:
        import asyncio
        import hashlib
        import hmac
        import json
        import tempfile
        import time
        import urllib.parse

        state_mod, *_ = _load_control_plane_modules()

        class _FakeResp:
            def __init__(self, status=200, payload=None, headers=None):
                self.status = status
                self.payload = payload
                self.headers = headers or {}

        fake_web = types.SimpleNamespace(
            middleware=lambda fn: fn,
            json_response=lambda payload, status=200, headers=None: _FakeResp(
                status=status, payload=payload, headers=headers
            ),
            Response=lambda **kw: _FakeResp(status=200),
            Application=dict,
            Request=object,
        )
        orig_web = getattr(sys.modules["aiohttp"], "web", None)
        sys.modules["aiohttp"].web = fake_web
        try:
            daemon_mod = importlib.reload(importlib.import_module("govlessctl.daemon"))
            daemon_mod._RL_BUCKETS.clear()
            daemon_mod._RL_BUCKETS_LOCAL.clear()

            bot_token = "123456:ABCDEF_TEST_BOT_TOKEN"
            now = int(time.time())
            user_json = json.dumps({"id": 777, "first_name": "Admin"}, separators=(",", ":"))
            pairs = {"auth_date": str(now), "user": user_json}
            dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
            sk = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
            sig = hmac.new(sk, dcs.encode(), hashlib.sha256).hexdigest()
            valid_init_data = urllib.parse.urlencode({**pairs, "hash": sig})

            with tempfile.TemporaryDirectory() as td:
                sdb = state_mod.StateDB(str(Path(td) / "state.db"))
                sdb.invite_admin("777")
                fake_app = {
                    "methods": types.SimpleNamespace(
                        dispatch_table=lambda: {"admin.list": lambda _p, _c: asyncio.sleep(0, result=["777"])}
                    ),
                    "bot_env_cache": types.SimpleNamespace(
                        get=lambda: {"BOT_TOKEN": bot_token, "ADMIN_IDS": "777", "WEBAPP_AUTH_TTL": "86400"}
                    ),
                    "state": sdb,
                }

                class _Req:
                    def __init__(self, method, headers, body_bytes, app=None):
                        self.method = method
                        self.headers = headers
                        self._body = body_bytes
                        self.app = app
                        self.transport = None

                    async def read(self):
                        return self._body

                    async def json(self):
                        return json.loads(self._body.decode("utf-8"))

                # 1) Missing Content-Type must be rejected with 415
                no_ct_req = _Req(
                    "POST",
                    {},
                    b'{"jsonrpc":"2.0","id":1,"method":"admin.list","caller":"local"}',
                    app=fake_app,
                )
                r_415 = asyncio.run(daemon_mod.handle_rpc(no_ct_req))
                self.assertEqual(r_415.status, 415)

                # 2) Pro mode 127.0.0.1 flood: 70 unauthenticated probes hit 429, real HMAC admin gets 200!
                async def _ok_h(_req):
                    return _FakeResp(status=200)

                unauth_body = b'{"jsonrpc":"2.0","id":1,"method":"system.status","caller":"webapp","initData":"bad"}'
                for i in range(70):
                    resp = asyncio.run(
                        daemon_mod.rate_limit_mw(
                            _Req("POST", {"X-Real-IP": "127.0.0.1", "Content-Type": "application/json"}, unauth_body, app=fake_app),
                            _ok_h,
                        )
                    )
                    if i >= 60:
                        self.assertEqual(resp.status, 429)

                admin_body = json.dumps(
                    {"jsonrpc": "2.0", "id": 2, "method": "admin.list", "caller": "webapp", "initData": valid_init_data}
                ).encode("utf-8")
                admin_resp = asyncio.run(
                    daemon_mod.rate_limit_mw(
                        _Req("POST", {"X-Real-IP": "127.0.0.1", "Content-Type": "application/json"}, admin_body, app=fake_app),
                        daemon_mod.handle_rpc,
                    )
                )
                self.assertEqual(admin_resp.status, 200)
                self.assertEqual(admin_resp.payload["result"], ["777"])

                # 3) _RL_BUCKETS capped at <= 1024 entries under spoofed IP spray
                for idx in range(1300):
                    asyncio.run(
                        daemon_mod.rate_limit_mw(
                            _Req("POST", {"X-Real-IP": f"198.51.{idx // 250}.{idx % 250}"}, unauth_body, app=fake_app),
                            _ok_h,
                        )
                    )
                self.assertLessEqual(len(daemon_mod._RL_BUCKETS), daemon_mod._RL_MAX_BUCKETS)
                sdb.close()
        finally:
            if orig_web is not None:
                sys.modules["aiohttp"].web = orig_web

    def test_r2_12_atomic_confirm_validators_auth_bot_and_webapp_bounds(self) -> None:
        import asyncio
        import hashlib
        import hmac
        import json
        import subprocess
        import tempfile
        import threading
        import time
        import urllib.parse

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        auth_mod = importlib.import_module("govlessctl.auth")

        # 1) Atomic single-use consume_pending_confirm under 24 concurrent threads + action/target check
        with tempfile.TemporaryDirectory() as td:
            db_file = str(Path(td) / "state.db")
            sdb = state_mod.StateDB(db_file)
            sdb.store_pending_confirm("tok-1", "RESTART", "system", "RESTART", ttl=300)
            # Mismatched action/target must NOT consume the token
            self.assertIsNone(
                sdb.consume_pending_confirm(
                    "tok-1", "RESTART", expected_action="DELETE-CLIENT", expected_target="system"
                )
            )

            barrier = threading.Barrier(24)
            wins = []
            lock = threading.Lock()

            def _worker():
                local_db = state_mod.StateDB(db_file)
                try:
                    barrier.wait(timeout=5)
                    res = local_db.consume_pending_confirm(
                        "tok-1", "RESTART", expected_action="RESTART", expected_target="system"
                    )
                    if res is not None:
                        with lock:
                            wins.append(res)
                finally:
                    local_db.close()

            threads = [threading.Thread(target=_worker) for _ in range(24)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
            self.assertEqual(len(wins), 1)

            # 2) _require_int, _traffic_limit_to_bytes, expiry_ts, audit_tail, client_list, client_add label
            for bad_int in (float("inf"), float("-inf"), float("nan"), True, False, "abc", None):
                with self.assertRaises(methods_mod.MethodError) as e_ctx:
                    methods_mod._require_int(bad_int, "f")
                self.assertEqual(e_ctx.exception.code, 400)
            with self.assertRaises(methods_mod.MethodError):
                methods_mod._require_int(101, "f", max_v=100)
            with self.assertRaises(methods_mod.MethodError):
                methods_mod._traffic_limit_to_bytes(10**10, unit="gib")

            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:2053"), bot_env={})
            self.assertEqual(asyncio.run(m.audit_tail({"limit": None}, {"tg_id": 1})), [])
            with self.assertRaises(methods_mod.MethodError) as aud_err:
                asyncio.run(m.audit_tail({"limit": "abc"}, {"tg_id": 1}))
            self.assertEqual(aud_err.exception.code, 400)
            with self.assertRaises(methods_mod.MethodError) as cl_err:
                asyncio.run(m.client_list({"inbound_id": "abc"}, {"tg_id": 1}))
            self.assertEqual(cl_err.exception.code, 400)
            with self.assertRaises(methods_mod.MethodError) as lbl_err:
                asyncio.run(m.client_add({"name": "alice", "label": 123}, {"tg_id": 1}))
            self.assertEqual(lbl_err.exception.code, 400)
            with self.assertRaises(methods_mod.MethodError) as exp_err:
                asyncio.run(m.client_add({"name": "alice", "expiry_ts": 253402300800}, {"tg_id": 1}))
            self.assertEqual(exp_err.exception.code, 400)
            sdb.close()

        # 3) auth.py hardening: non-dict user, future auth_date, WEBAPP_AUTH_TTL <= 0
        bt = "11111:TEST_TOKEN"

        def _sign(fields: dict) -> str:
            dcs = "\n".join(f"{k}={fields[k]}" for k in sorted(fields))
            sk = hmac.new(b"WebAppData", bt.encode(), hashlib.sha256).digest()
            h = hmac.new(sk, dcs.encode(), hashlib.sha256).hexdigest()
            return urllib.parse.urlencode({**fields, "hash": h})

        now = int(time.time())
        with self.assertRaises(auth_mod.AuthError) as non_dict_err:
            auth_mod.authenticate_request(
                {"caller": "webapp", "initData": _sign({"auth_date": str(now), "user": "123"})},
                None,
                {"BOT_TOKEN": bt, "ADMIN_IDS": "123"},
            )
        self.assertEqual(non_dict_err.exception.code, 401)

        with self.assertRaises(auth_mod.AuthError) as fut_err:
            auth_mod.verify_webapp_init_data(
                _sign({"auth_date": str(now + 3600), "user": '{"id":123}'}), bt
            )
        self.assertEqual(fut_err.exception.code, 401)

        with self.assertRaises(auth_mod.AuthError) as ttl0_err:
            auth_mod.authenticate_request(
                {"caller": "webapp", "initData": _sign({"auth_date": "1", "user": '{"id":123}'})},
                None,
                {"BOT_TOKEN": bt, "ADMIN_IDS": "123", "WEBAPP_AUTH_TTL": "0"},
            )
        self.assertEqual(ttl0_err.exception.code, 401)

        # 4) Bot clients.py: negative expiry_ts, overflow expiry_ts, and days <= 36500 cap
        self.assertEqual(clients._fmt_expiry(-2592000), "30d after first use")
        self.assertEqual(clients._fmt_expiry(260997696000), "—")
        with self.assertRaises(ValueError):
            clients._parse_nonnegative_int("36501", "days", max_v=clients.MAX_EXPIRY_DAYS)

        # 5) WebApp app.js (R2-12 + R2-17): test compiled JS helpers & ModalBus.onDismiss in Node
        app_js_path = ROOT / "phase-a" / "webapp" / "dist" / "app.js"
        node_probe = f"""
        const fs = require("fs"), vm = require("vm");
        const src = fs.readFileSync({json.dumps(str(app_js_path))}, "utf8")
          .replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
        const ctx = {{
          window: {{ location: {{ hash: "#/" }}, history: {{ replaceState: () => {{}} }}, addEventListener: () => {{}} }},
          document: {{ documentElement: {{ setAttribute: () => {{}} }}, body: {{ style: {{}} }}, getElementById: () => ({{}}) }},
          localStorage: {{ getItem: () => null, setItem: () => {{}} }},
          navigator: {{ clipboard: {{ writeText: async () => {{}} }} }},
          React: {{ useState: (v) => [v, () => {{}}], useEffect: () => {{}}, useRef: (v) => ({{ current: v }}), createElement: (...a) => a, Fragment: "F" }},
          ReactDOM: {{ createRoot: () => ({{ render: () => {{}} }}) }},
          TOKENS: {{ D2: {{}}, L5: {{}} }},
          fetch: async () => ({{}}),
          AbortController: function() {{ this.abort = () => {{}}; }},
          setTimeout, clearTimeout, setInterval, clearInterval, Date, Math, Number, String, Boolean, Promise, Object, Array, RegExp, Error, URL, JSON, parseFloat, isNaN, isFinite,
        }};
        vm.createContext(ctx);
        vm.runInContext(src, ctx);
        const lex = vm.runInContext("({{ STR, ModalBus }})", ctx);
        const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};
        assert(ctx.formatTs(-2592000) === null, "negative ts must return null in formatTs");
        assert(ctx.formatTs(86400 * 100000000) === null, "overflow ts must return null in formatTs");
        assert(ctx.formatTs(1767225600) === "2026-01-01", "valid ts must format YYYY-MM-DD");
        assert(ctx.formatClientExpiry(-2592000, lex.STR.en, false) === "30d after first use", "negative card expiry");
        assert(ctx.formatClientExpiry(-2592000, lex.STR.en, true) === "30d after first use", "negative list expiry");
        assert(ctx.parseLimitGbInput("-10").ok === false, "negative limitGB must fail");
        assert(ctx.parseLimitGbInput("abc").ok === false, "non-numeric limitGB must fail");
        assert(ctx.parseLimitGbInput("1048577").ok === false, ">1PiB limitGB must fail");
        assert(ctx.parseLimitGbInput("10").bytes === 10 * 1024 * 1024 * 1024, "10 GiB");
        assert(ctx.parseExpiryDateInput("0026-12-31").ok === false, "pre-1970 date must fail");
        assert(ctx.parseExpiryDateInput("2026-02-31").ok === false, "impossible calendar date must fail");
        assert(ctx.parseExpiryDateInput("invalid").ok === false, "garbage date must fail");
        assert(ctx.parseExpiryDateInput("2027-01-15").ok === true, "valid date must pass");
        // Backdrop dismiss on typedConfirm must resolve Promise to false!
        lex.ModalBus.set = () => {{}};
        let resolvedVal = "pending";
        ctx.typedConfirm({{}}, lex.STR.en, "RESTART", "desc").then(v => {{ resolvedVal = v; }});
        assert(typeof lex.ModalBus.onDismiss === "function", "ModalBus.onDismiss must be registered");
        const fn = lex.ModalBus.onDismiss; lex.ModalBus.onDismiss = null; fn();
        setImmediate(() => {{
          if (resolvedVal !== false) {{ console.error("backdrop did not resolve false:", resolvedVal); process.exit(1); }}
        }});
        """
        import shutil
        if shutil.which("node"):
            node_res = subprocess.run(["node", "-e", node_probe], capture_output=True, text=True, timeout=10)
            self.assertEqual(node_res.returncode, 0, msg=node_res.stderr)

    def test_r2_18_menu_alert_truncation_and_cli_string_args_and_412_output(self) -> None:
        import asyncio
        import io
        from contextlib import redirect_stderr

        _load_control_plane_modules()
        cli_mod = importlib.import_module("govlessctl.cli")

        # 1) CLI _parse_arg preserves string-schema keys as str while parsing numeric/bool keys
        self.assertEqual(cli_mod._parse_arg("name=1234"), ("name", "1234"))
        self.assertEqual(cli_mod._parse_arg("name=true"), ("name", "true"))
        self.assertEqual(cli_mod._parse_arg("token=998877"), ("token", "998877"))
        self.assertEqual(cli_mod._parse_arg("tls_version=1.2"), ("tls_version", "1.2"))
        self.assertEqual(cli_mod._parse_arg("traffic_limit=50"), ("traffic_limit", 50))
        self.assertEqual(cli_mod._parse_arg("enable=false"), ("enable", False))

        # 2) CLI --format text displays confirm + confirm_token on 412 needs_confirm
        orig_post = cli_mod.post_rpc
        cli_mod.post_rpc = lambda *_a, **_kw: {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {
                "code": 412,
                "message": "typed-confirm required",
                "data": {
                    "needs_confirm": True,
                    "confirm": "DELETE alice",
                    "confirm_token": "tok_abc123",
                    "description": "Confirm delete",
                },
            },
        }
        buf = io.StringIO()
        try:
            with redirect_stderr(buf):
                rc = cli_mod.main(["client.delete", "--arg", "uuid=u1"])
        finally:
            cli_mod.post_rpc = orig_post
        self.assertEqual(rc, 1)
        err_out = buf.getvalue()
        self.assertIn("DELETE alice", err_out)
        self.assertIn("tok_abc123", err_out)

        # 3) menu.py truncates >200-char alert messages to <= 190 chars
        alerts = []

        class _LongErrRpc:
            async def call(self, _method, _params):
                raise menu.RpcError(500, "X" * 320)

        class _FakeCall:
            from_user = types.SimpleNamespace(id=777)
            message = None

            async def answer(self, text="", **kw):
                alerts.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        orig_rpc = menu.get_rpc
        common.CONFIG.admin_ids.add(777)
        menu.get_rpc = lambda: _LongErrRpc()
        try:
            asyncio.run(menu.cb_panel_public(_FakeCall()))
            asyncio.run(menu.cb_panel_ssh(_FakeCall()))
        finally:
            common.CONFIG.admin_ids = orig_admins
            menu.get_rpc = orig_rpc

        self.assertEqual(len(alerts), 2)
        for txt, kw in alerts:
            self.assertTrue(kw.get("show_alert"))
            self.assertLessEqual(len(txt), 190)

    def test_v154_xui_cred_sync_bcrypt_panel_credentials_and_login_120s_cache(self) -> None:
        import asyncio
        import json
        import os
        import shutil
        import sqlite3
        import subprocess
        import tempfile

        state_mod, xui_mod, methods_mod, _admin_mod, _webapp_mod, _real_rpc = _load_control_plane_modules()
        sys.path.insert(0, str(ROOT / "lib"))
        import keyinstall as ki  # type: ignore[import-not-found]
        import xui_cred_sync as xcs  # type: ignore[import-not-found]

        def _mk_2a(pw: str) -> str:
            try:
                h = ki.bcrypt_hash(pw)
                return "$2a$" + h[4:]
            except Exception:
                ht = shutil.which("htpasswd") or "/usr/sbin/htpasswd"
                res = subprocess.run(
                    [ht, "-nbBi", "-C", "10", "u"],
                    input=pw.encode("utf-8"),
                    capture_output=True,
                    check=True,
                )
                return "$2a$" + res.stdout.decode("ascii").strip().split(":", 1)[1][4:]

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "x-ui.db"
            creds_path = Path(td) / "creds"
            cfg_path = Path(td) / "config.json"
            state_path = Path(td) / "state.db"

            cfg_path.write_text(
                json.dumps({"mode": "pro", "domain": "vpn.example.test", "server_ip": "83.141.86.225"}),
                encoding="utf-8",
            )
            cert_file = Path(td) / "fullchain.pem"
            key_file = Path(td) / "privkey.pem"
            cert_file.write_text("DUMMY CERT\n", encoding="utf-8")
            key_file.write_text("DUMMY KEY\n", encoding="utf-8")
            old_pw = "InitialSecret_1"
            con = sqlite3.connect(str(db_path))
            con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
            con.execute("INSERT INTO users VALUES(1, 'old_admin', ?)", (_mk_2a(old_pw),))
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [
                    ("webPort", "24500"),
                    ("webBasePath", "/oldbase/"),
                    ("webCertFile", str(cert_file)),
                    ("webKeyFile", str(key_file)),
                ],
            )
            con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER, protocol TEXT, settings TEXT, stream_settings TEXT, enable INTEGER)")
            con.commit()
            con.close()

            creds_path.write_text(
                f"USERNAME=old_admin\nPASSWORD={old_pw}\nPORT=24500\nWEB_PATH=/oldbase/\n"
                "URL=https://vpn.example.test:24500/oldbase/\nMODE=pro\n",
                encoding="utf-8",
            )
            os.chmod(creds_path, 0o600)

            state_db = state_mod.StateDB(str(state_path))
            fake_xui = types.SimpleNamespace(url="https://127.0.0.1:24500/oldbase")
            m = methods_mod.Methods(state=state_db, xui=fake_xui, bot_env={})
            m._creds_path = str(creds_path)
            m._xui_db_path = str(db_path)

            orig_gov_cfg = methods_mod.GOVLESS_CONFIG
            methods_mod.GOVLESS_CONFIG = str(cfg_path)
            try:
                # 1) Initial verified credentials match x-ui.db bcrypt hash
                info0 = asyncio.run(m.panel_access_get({}, {"tg_id": 1}))
                self.assertEqual(info0["username"], "old_admin")
                self.assertEqual(info0["password"], old_pw)
                self.assertTrue(info0["password_available"])
                self.assertEqual(info0["port"], 24500)
                self.assertEqual(info0["url"], "https://vpn.example.test:24500/oldbase/")

                # 2) Simulated `/usr/bin/x-ui` setting rotation updates x-ui.db + creds file via xui_cred_sync
                menu_pw = "MenuNewPass$2a$77"
                con = sqlite3.connect(str(db_path))
                con.execute("UPDATE users SET username=?, password=? WHERE id=1", ("menu_admin", _mk_2a(menu_pw)))
                con.execute("UPDATE settings SET value='29111' WHERE key='webPort'")
                con.execute("UPDATE settings SET value='/newbase/' WHERE key='webBasePath'")
                con.commit()
                con.close()
                rc_sync = xcs.sync_credentials_file(
                    cli_args=["setting", "-username", "menu_admin", "-password", menu_pw],
                    db_path=str(db_path),
                    creds_path=str(creds_path),
                    cfg_path=str(cfg_path),
                )
                self.assertEqual(rc_sync, 0)

                info1 = asyncio.run(m.panel_access_get({}, {"tg_id": 1}))
                self.assertEqual(info1["username"], "menu_admin")
                self.assertEqual(info1["password"], menu_pw)
                self.assertTrue(info1["password_available"])
                self.assertEqual(info1["port"], 29111)
                self.assertEqual(info1["url"], "https://vpn.example.test:29111/newbase/")

                # 3) Direct x-ui.db change (browser Web UI bypassing /usr/bin/x-ui):
                #    username updates to webui_user, stale password is hidden (None / password_available=False)!
                webui_pw = "BrowserWebUiOnly_99"
                con = sqlite3.connect(str(db_path))
                con.execute("UPDATE users SET username=?, password=? WHERE id=1", ("webui_user", _mk_2a(webui_pw)))
                con.commit()
                con.close()

                u_chk, p_chk = methods_mod._panel_credentials(str(creds_path), str(db_path))
                self.assertEqual((u_chk, p_chk), ("webui_user", None))
                info2 = asyncio.run(m.panel_access_get({}, {"tg_id": 1}))
                self.assertEqual(info2["username"], "webui_user")
                self.assertIsNone(info2["password"])
                self.assertFalse(info2["password_available"])
            finally:
                methods_mod.GOVLESS_CONFIG = orig_gov_cfg

            # 4) XuiClient._login() invalidates <120s session cache immediately when creds file or x-ui.db changes!
            #    Restore synced creds in file + DB first:
            xcs.sync_credentials_file(
                cli_args=["setting", "-username", "webui_user", "-password", webui_pw],
                db_path=str(db_path),
                creds_path=str(creds_path),
                cfg_path=str(cfg_path),
            )
            login_calls: list[tuple[str, str, str]] = []
            jar_clears: list[int] = []

            class _FakeResp:
                def __init__(self, status: int, body: str):
                    self.status = status
                    self._body = body

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_a):
                    return False

                async def text(self) -> str:
                    return self._body

            expected_auth = {"user": "webui_user", "pass": webui_pw, "url": "https://127.0.0.1:29111/newbase"}

            class _FakeJar:
                def clear(self):
                    jar_clears.append(1)

                def __iter__(self):
                    return iter([])

            class _FakeSession:
                closed = False

                def get(self, url, **_kw):
                    if url.endswith("/csrf-token"):
                        return _FakeResp(200, '{"success": true, "obj": "csrf_tok"}')
                    return _FakeResp(200, '<meta name="csrf-token" content="csrf_tok">')

                def post(self, url, data=None, **_kw):
                    u = (data or {}).get("username", "")
                    p = (data or {}).get("password", "")
                    login_calls.append((url, u, p))
                    ok = (
                        url == f"{expected_auth['url']}/login"
                        and u == expected_auth["user"]
                        and p == expected_auth["pass"]
                    )
                    return _FakeResp(200, json.dumps({"success": ok, "msg": "ok" if ok else "bad creds"}))

            xc = xui_mod.XuiClient(creds=None)
            xc._creds_from_disk = True
            xc._creds_path = str(creds_path)
            xc._db_path = str(db_path)
            xc._creds_sig = xui_mod._creds_file_sig(str(creds_path))
            xc._apply_creds(xui_mod.load_credentials(str(creds_path)))
            fake_sess = _FakeSession()
            xc._session = fake_sess
            xc._cookie_jar = _FakeJar()

            async def _fake_ensure():
                return fake_sess

            xc._ensure_session = _fake_ensure  # type: ignore[method-assign]

            # Initial login at t=now
            asyncio.run(xc._login())
            self.assertEqual(len(login_calls), 1)
            self.assertEqual(login_calls[-1], ("https://127.0.0.1:29111/newbase/login", "webui_user", webui_pw))

            # Second _login() <1s later with no changes hits <120s session cache (no extra POST /login)
            asyncio.run(xc._login())
            self.assertEqual(len(login_calls), 1)

            # Now operator changes username, password & port via x-ui <1s after login (well within <120s!)
            fast_pw = "Sub120sRotated!55"
            con = sqlite3.connect(str(db_path))
            con.execute("UPDATE users SET username=?, password=? WHERE id=1", ("fast_admin", _mk_2a(fast_pw)))
            con.execute("UPDATE settings SET value='30555' WHERE key='webPort'")
            con.commit()
            con.close()
            xcs.sync_credentials_file(
                cli_args=["setting", "-username", "fast_admin", "-password", fast_pw],
                db_path=str(db_path),
                creds_path=str(creds_path),
                cfg_path=str(cfg_path),
            )
            expected_auth.update({"user": "fast_admin", "pass": fast_pw, "url": "https://127.0.0.1:30555/newbase"})

            # Must IMMEDIATELY bypass <120s cache, reload creds + DB URL, and re-login with new pair!
            asyncio.run(xc._login())
            self.assertEqual(len(login_calls), 2)
            self.assertEqual(login_calls[-1], ("https://127.0.0.1:30555/newbase/login", "fast_admin", fast_pw))

            # Even without touching creds file sig, if users.username or webPort drifts in x-ui.db within <120s,
            # _login() detects DB drift and re-logins immediately!
            con = sqlite3.connect(str(db_path))
            con.execute("UPDATE settings SET value='30666' WHERE key='webPort'")
            con.commit()
            con.close()
            expected_auth["url"] = "https://127.0.0.1:30666/newbase"
            asyncio.run(xc._login())
            self.assertEqual(len(login_calls), 3)
            self.assertEqual(login_calls[-1], ("https://127.0.0.1:30666/newbase/login", "fast_admin", fast_pw))


class Round3BotAndWebAppRegressionTests(unittest.TestCase):
    def test_bw_b3_dual_field_client_update_single_confirm_no_deadlock(self) -> None:
        import asyncio
        import tempfile
        import time

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        uid = "11111111-1111-1111-1111-111111111111"
        now = int(time.time())
        inbounds = [
            {
                "id": 1,
                "enable": 1,
                "protocol": "vless",
                "port": 443,
                "settings_obj": {
                    "clients": [
                        {
                            "id": uid,
                            "email": "alice",
                            "enable": True,
                            "totalGB": 10 * 1024**3,
                            "expiryTime": (now + 5 * 86400) * 1000,
                        }
                    ]
                },
                "stream_obj": {"network": "tcp", "security": "reality"},
            }
        ]
        updated_payloads = []

        class _FakeXui:
            url = "http://127.0.0.1:2053"

            async def update_client(self, inbound_id, uuid, client_obj, *, old_email=None, patch_obj=None):
                updated_payloads.append((inbound_id, uuid, client_obj, patch_obj))
                return {"success": True}

        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=_FakeXui(), bot_env={})
            orig_inb = methods_mod.read_inbounds_from_db
            methods_mod.read_inbounds_from_db = lambda *_a, **_k: inbounds
            try:
                dual_fields = {
                    "traffic_limit": 100 * 1024**3,
                    "traffic_unit": "bytes",
                    "expiry_ts": now + 90 * 86400,
                }
                with self.assertRaises(methods_mod.MethodError) as err1:
                    asyncio.run(m.client_update({"uuid": uid, "fields": dual_fields}, {"tg_id": 1}))
                self.assertEqual(err1.exception.code, 412)
                tok = err1.exception.data["confirm_token"]
                phrase = err1.exception.data["confirm"]
                res = asyncio.run(
                    m.client_update(
                        {
                            "uuid": uid,
                            "fields": dual_fields,
                            "confirm": phrase,
                            "confirm_token": tok,
                        },
                        {"tg_id": 1},
                    )
                )
                self.assertTrue(res["ok"])
                self.assertEqual(len(updated_payloads), 1)
            finally:
                methods_mod.read_inbounds_from_db = orig_inb
                sdb.close()

    def test_bw_s3_bw_s14_bw_n3_bw_n10_lite_webapp_server_security_and_assets(self) -> None:
        import http.client
        import importlib.util
        import json
        import tempfile
        import threading

        srv_spec = importlib.util.spec_from_file_location(
            "govless_webapp_server", ROOT / "phase-a" / "webapp" / "server.py"
        )
        assert srv_spec and srv_spec.loader
        srv_mod = importlib.util.module_from_spec(srv_spec)
        srv_spec.loader.exec_module(srv_mod)

        # DESIGN_CSP must be gone and WEBAPP_CSP must not contain unsafe-eval or cdnjs
        self.assertFalse(hasattr(srv_mod, "DESIGN_CSP"))
        self.assertNotIn("unsafe-eval", srv_mod.WEBAPP_CSP)
        self.assertNotIn("cdnjs.cloudflare.com", srv_mod.WEBAPP_CSP)

        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        manifest = json.loads((dist_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["start_url"], "./")
        self.assertEqual(manifest["scope"], "./")

        with tempfile.TemporaryDirectory() as td:
            sock_path = str(Path(td) / "missing.sock")
            handler_cls = srv_mod.make_handler_class(str(dist_dir), sock_path)
            httpd = srv_mod.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                def _req(method: str, path: str, body: bytes = b"", headers: dict | None = None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request(method, path, body=body or None, headers=headers or {})
                        resp = conn.getresponse()
                        data = resp.read()
                        hdrs = resp.getheaders()
                        return resp.status, data, hdrs
                    finally:
                        conn.close()

                # 1) Missing Content-Type -> HTTP 415 JSON-RPC error, zero duplicate headers, no CSP on JSON
                st, body, hdrs = _req("POST", "/api/rpc", b'{"method":"system.status"}')
                self.assertEqual(st, 415)
                self.assertEqual(json.loads(body)["error"]["code"], 415)
                low_counts = {}
                for k, _v in hdrs:
                    low_counts[k.lower()] = low_counts.get(k.lower(), 0) + 1
                self.assertEqual(low_counts.get("x-content-type-options"), 1)
                self.assertEqual(low_counts.get("referrer-policy"), 1)
                self.assertEqual(low_counts.get("strict-transport-security"), 1)
                self.assertNotIn("content-security-policy", low_counts)

                # 2) text/plain Content-Type -> HTTP 415
                st_tp, _body_tp, _hdrs_tp = _req(
                    "POST",
                    "/api/rpc",
                    b'{"method":"system.status"}',
                    {"Content-Type": "text/plain"},
                )
                self.assertEqual(st_tp, 415)

                # 3) Valid application/json; charset=utf-8 passes CSRF guard -> 503 missing sock, no dup headers
                st_ok, body_ok, hdrs_ok = _req(
                    "POST",
                    "/api/rpc",
                    b'{"jsonrpc":"2.0","id":1,"method":"system.status"}',
                    {"Content-Type": "application/json; charset=utf-8"},
                )
                self.assertEqual(st_ok, 503)
                self.assertEqual(json.loads(body_ok)["error"]["code"], 503)
                ok_counts = {}
                for k, _v in hdrs_ok:
                    ok_counts[k.lower()] = ok_counts.get(k.lower(), 0) + 1
                self.assertEqual(ok_counts.get("x-content-type-options"), 1)
                self.assertEqual(ok_counts.get("referrer-policy"), 1)
                self.assertEqual(ok_counts.get("strict-transport-security"), 1)
                self.assertNotIn("content-security-policy", ok_counts)

                # 4) /design/ and /design/index.html blocked with 404 (including percent-encoded variant)
                for p in ("/design/", "/design/index.html", "/design", "/%64esign/index.html"):
                    st_d, _b_d, _h_d = _req("GET", p)
                    self.assertEqual(st_d, 404, msg=f"{p} should be 404")

                # 5) Static index.html + vendored React UMD files serve 200 with strict CSP
                st_idx, body_idx, hdrs_idx = _req("GET", "/")
                self.assertEqual(st_idx, 200)
                self.assertIn(b"vendor/react.production.min.js", body_idx)
                self.assertNotIn(b"cdnjs.cloudflare.com", body_idx)
                self.assertNotIn(b"design/variants-light.js", body_idx)
                csp_vals = [v for k, v in hdrs_idx if k.lower() == "content-security-policy"]
                self.assertEqual(len(csp_vals), 1)
                self.assertNotIn("unsafe-eval", csp_vals[0])

                for vendor_file in ("/vendor/react.production.min.js", "/vendor/react-dom.production.min.js"):
                    st_v, body_v, _h_v = _req("GET", vendor_file)
                    self.assertEqual(st_v, 200)
                    self.assertIn(b"React", body_v)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_bw_s5_s16_n7_n8_n9_n15_gc16_bot_handlers(self) -> None:
        import asyncio
        import hashlib
        import importlib.util

        # Load real confirm, start, site modules (test_bot_regressions top-level mocked handlers.confirm)
        site_mod = importlib.import_module("handlers.site")
        start_mod = importlib.import_module("handlers.start")
        confirm_spec = importlib.util.spec_from_file_location(
            "real_handlers_confirm", BOT_DIR / "handlers" / "confirm.py"
        )
        assert confirm_spec and confirm_spec.loader
        confirm_mod = importlib.util.module_from_spec(confirm_spec)
        sys.modules["real_handlers_confirm"] = confirm_mod
        confirm_spec.loader.exec_module(confirm_mod)

        # 1) BW-S5: safe_answer_cb answers strictly once even with frozen object + cb.id,
        #    and safe_edit_text swallows "message is not modified" cleanly.
        ans_calls = []

        class _FrozenCall:
            __slots__ = ("id", "data", "from_user", "message")

            def __init__(self, cid: str, data: str = "", msg=None):
                self.id = cid
                self.data = data
                self.from_user = types.SimpleNamespace(id=777)
                self.message = msg

            async def answer(self, text=None, **kw):
                ans_calls.append((self.id, text, kw))

        fc = _FrozenCall("cb-frozen-1")
        self.assertTrue(asyncio.run(common.safe_answer_cb(fc, "first")))
        self.assertFalse(asyncio.run(common.safe_answer_cb(fc, "second", show_alert=True)))
        self.assertEqual(len(ans_calls), 1)
        self.assertEqual(ans_calls[0][1], "first")

        class _NotModMsg:
            async def edit_text(self, *_a, **_kw):
                raise RuntimeError("Telegram server says - Bad Request: message is not modified")

        self.assertFalse(asyncio.run(common.safe_edit_text(_NotModMsg(), "same")))

        # 2) BW-S5: cb_card on missing client answers strictly ONCE with show_alert=True
        orig_admins = set(common.CONFIG.admin_ids)
        orig_clients_rpc = clients.get_rpc
        common.CONFIG.admin_ids.add(777)
        ans_calls.clear()

        class _EmptyClientsRpc:
            async def call(self, method, _params):
                if method == "client.list":
                    return []
                return {}

        clients.get_rpc = lambda: _EmptyClientsRpc()
        try:
            asyncio.run(clients.cb_card(_FrozenCall("cb-card-miss", "cl:c:deadbeef", _NotModMsg())))
        finally:
            clients.get_rpc = orig_clients_rpc
            common.CONFIG.admin_ids = orig_admins
        self.assertEqual(len(ans_calls), 1)
        self.assertTrue(ans_calls[0][2].get("show_alert"))
        self.assertIn("not found", str(ans_calls[0][1]).lower())

        # 3) BW-N8: _list_kb clamps negative and out-of-range page numbers
        sample_clients = [
            {"uuid": f"00000000-0000-4000-8000-{i:012d}", "name": f"u{i}", "enabled": True}
            for i in range(10)
        ]
        kb_neg = clients._list_kb(sample_clients, -5)
        kb_hi = clients._list_kb(sample_clients, 999)
        neg_cbs = [b.kwargs["callback_data"] for r in kb_neg.kwargs["inline_keyboard"] for b in r]
        hi_cbs = [b.kwargs["callback_data"] for r in kb_hi.kwargs["inline_keyboard"] for b in r]
        self.assertIn("cl:l:1", neg_cbs)
        self.assertNotIn("cl:l:-6", neg_cbs)
        self.assertIn("cl:l:0", hi_cbs)
        self.assertNotIn("cl:l:1000", hi_cbs)

        # 4) BW-N7: menu.cb_sys_audit formats timestamps as YYYY-MM-DD HH:MM:SS UTC
        edited_audit = []

        class _CaptureMsg:
            async def edit_text(self, text, **kw):
                edited_audit.append((text, kw))

            async def answer(self, text, **kw):
                edited_audit.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        orig_menu_rpc = menu.get_rpc
        common.CONFIG.admin_ids.add(777)

        class _AuditMenuRpc:
            async def call(self, method, _params):
                if method == "audit.tail":
                    return [{"ts": 1767225600, "admin_tg": "777", "action": "tls.set", "target": "1.2"}]
                return {}

        menu.get_rpc = lambda: _AuditMenuRpc()
        try:
            asyncio.run(menu.cb_sys_audit(_FrozenCall("cb-audit-1", "sys:audit", _CaptureMsg())))
        finally:
            menu.get_rpc = orig_menu_rpc
            common.CONFIG.admin_ids = orig_admins
        self.assertEqual(len(edited_audit), 1)
        self.assertIn("2026-01-01 00:00:00 UTC", edited_audit[0][0])
        self.assertNotIn("1767225600", edited_audit[0][0])

        # 5) BW-S5 & BW-S16: site.py st:noop indicator + hash-keyed backups survive list prepend
        site_edits = []
        applied_params = []

        class _SiteMsg:
            async def edit_text(self, text, **kw):
                site_edits.append((text, kw))

        backups_state = [
            {"name": "site-2026-12-18-old.tgz", "path": "/var/backups/old.tgz", "size": 2048},
            {"name": "site-2026-12-17-older.tgz", "path": "/var/backups/older.tgz", "size": 1024},
        ]

        class _SiteRpc:
            async def call(self, method, params):
                if method == "site.template_list":
                    return {"items": [{"name": "Biz", "source": "gh", "key": "abc123", "category_en": "Biz"}], "page": 0, "pages": 2, "total": 10}
                if method == "site.template_status":
                    return {"available": True, "backups": list(backups_state)}
                if method == "site.template_apply":
                    applied_params.append(params)
                    return {"job": {"id": "j1", "state": "done", "ok": True}}
                if method == "site.template_job":
                    return {"job": {"id": "j1", "state": "done", "ok": True, "name": "restored", "http_code": 200}}
                return {}

        orig_admins = set(common.CONFIG.admin_ids)
        orig_site_rpc = site_mod.get_rpc
        orig_poll = site_mod.JOB_POLL_SECONDS
        common.CONFIG.admin_ids.add(777)
        site_mod.get_rpc = lambda: _SiteRpc()
        site_mod.JOB_POLL_SECONDS = 0.0
        try:
            asyncio.run(site_mod.cb_list(_FrozenCall("cb-st-list", "st:l:biz:0", _SiteMsg())))
            list_kb = site_edits[-1][1]["reply_markup"].kwargs["inline_keyboard"]
            list_cbs = [b.kwargs["callback_data"] for r in list_kb for b in r]
            self.assertIn("st:noop", list_cbs)
            self.assertNotIn("st:l:biz:0", list_cbs)

            asyncio.run(site_mod.cb_backups(_FrozenCall("cb-st-bk", "st:bk", _SiteMsg())))
            bk_kb = site_edits[-1][1]["reply_markup"].kwargs["inline_keyboard"]
            target_key = hashlib.sha1(b"site-2026-12-18-old.tgz").hexdigest()[:12]
            self.assertEqual(bk_kb[0][0].kwargs["callback_data"], f"st:bk:{target_key}")

            # Prepend a new backup before confirming restore — hash lookup must still restore old.tgz!
            backups_state.insert(0, {"name": "site-2026-12-19-newest.tgz", "path": "/var/backups/newest.tgz", "size": 4096})
            asyncio.run(site_mod.cb_backup_go(_FrozenCall("cb-st-bkgo", f"st:bkgo:{target_key}", _SiteMsg())))
            self.assertEqual(applied_params[-1]["restore"], "/var/backups/old.tgz")
        finally:
            site_mod.get_rpc = orig_site_rpc
            site_mod.JOB_POLL_SECONDS = orig_poll
            common.CONFIG.admin_ids = orig_admins

        # 6) BW-N9 & GC-16: /help gated for non-admin, unified /start language, confirm uses server TTL=300
        sent_start = []

        class _ReplyMsg:
            def __init__(self, uid: int):
                self.from_user = types.SimpleNamespace(id=uid)

            async def answer(self, text, **kw):
                sent_start.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        orig_env = set(common.CONFIG.env_admin_ids)
        orig_start_rpc = start_mod.get_rpc
        orig_common_rpc = common.get_rpc
        orig_last_ref = common._LAST_ADMIN_REFRESH
        common.CONFIG.admin_ids = {777}
        common.CONFIG.env_admin_ids = {777}
        common._LAST_ADMIN_REFRESH = 0.0

        class _AdminListRpc:
            async def call(self, method, _params):
                return ["777"] if method == "admin.list" else {}

        start_mod.get_rpc = lambda: _AdminListRpc()
        common.get_rpc = lambda: _AdminListRpc()
        try:
            asyncio.run(start_mod.cmd_help(_ReplyMsg(999999)))
            non_admin_help = sent_start[-1][0]
            self.assertNotIn("/invite", non_admin_help)
            self.assertNotIn("/addclient", non_admin_help)
            self.assertNotIn("/siteurl", non_admin_help)

            asyncio.run(start_mod.cmd_help(_ReplyMsg(777)))
            admin_help = sent_start[-1][0]
            self.assertIn("/invite", admin_help)
            self.assertIn("/addclient", admin_help)

            # Unclaimed /start is English (unified with claimed non-admin /start)
            common.CONFIG.admin_ids = set()
            common.CONFIG.env_admin_ids = set()
            start_mod.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result=[]))
            asyncio.run(start_mod.cmd_start(_ReplyMsg(555), types.SimpleNamespace()))
            unclaimed_txt = sent_start[-1][0]
            self.assertIn("not linked to an admin yet", unclaimed_txt)
        finally:
            common.CONFIG.admin_ids = orig_admins
            common.CONFIG.env_admin_ids = orig_env
            common._LAST_ADMIN_REFRESH = orig_last_ref
            start_mod.get_rpc = orig_start_rpc
            common.get_rpc = orig_common_rpc

        self.assertEqual(common.PendingConfirm.TTL_SECONDS, 300)
        self.assertEqual(common.CONFIG.pending_ttl, 300.0)
        confirm_msgs = []
        confirm_cb_ans = []

        class _ConfirmCb:
            id = "cb-confirm-ttl"
            data = "cl:del:u1"
            from_user = types.SimpleNamespace(id=777)
            message = types.SimpleNamespace(
                answer=lambda text, **kw: asyncio.sleep(0, result=confirm_msgs.append(text))
            )

            async def answer(self, text=None, **kw):
                confirm_cb_ans.append((text, kw))

        asyncio.run(
            confirm_mod.start_confirm(
                _ConfirmCb(),
                action_key="delete_client",
                context={"uuid": "u1", "name": "alice", "confirm_token": "t1", "ttl": 300},
            )
        )
        self.assertIn("300s (5 min) TTL", confirm_msgs[-1])
        self.assertNotIn("60s TTL", confirm_msgs[-1])
        self.assertEqual(len(confirm_cb_ans), 1)
        common.PENDING.clear(777)

        # Verify panel_lockout confirm refreshes original panel message on success (BW-S5)
        panel_refreshed = []

        class _PanelRefreshMsg:
            async def edit_text(self, text, **kw):
                panel_refreshed.append((text, kw))

            async def answer(self, text, **kw):
                confirm_msgs.append(text)

        class _PanelLockoutRpc:
            async def call(self, method, params):
                if method == "panel.access_set" and not params.get("confirm"):
                    raise menu.RpcError(
                        412,
                        "confirm required",
                        {"needs_confirm": True, "confirm_token": "tok-pl", "ttl": 300},
                    )
                if method == "panel.access_set" and params.get("confirm"):
                    return {"ok": True}
                if method == "panel.access_get":
                    return {"listen": "127.0.0.1", "port": 2053, "url": "https://p:2053/", "mode": "ssh-only"}
                return {}

        orig_admins = set(common.CONFIG.admin_ids)
        orig_menu_rpc = menu.get_rpc
        orig_menu_start = menu.start_confirm
        orig_confirm_rpc = confirm_mod.get_rpc
        common.CONFIG.admin_ids.add(777)
        menu.get_rpc = lambda: _PanelLockoutRpc()
        menu.start_confirm = confirm_mod.start_confirm
        confirm_mod.get_rpc = lambda: _PanelLockoutRpc()
        try:
            asyncio.run(menu.cb_panel_ssh(_FrozenCall("cb-panel-ssh-1", "m:panel:ssh", _PanelRefreshMsg())))
            reply_ok = types.SimpleNamespace(
                from_user=types.SimpleNamespace(id=777),
                text="LOCKOUT-RISK PROCEED",
                answer=lambda text, **kw: asyncio.sleep(0, result=confirm_msgs.append(text)),
            )
            asyncio.run(confirm_mod.maybe_confirm(reply_ok))
        finally:
            menu.get_rpc = orig_menu_rpc
            menu.start_confirm = orig_menu_start
            confirm_mod.get_rpc = orig_confirm_rpc
            common.CONFIG.admin_ids = orig_admins
            common.PENDING.clear(777)
        self.assertEqual(len(panel_refreshed), 1)
        self.assertIn("127.0.0.1", panel_refreshed[0][0])

        # 7) BW-N15: QR sends PNG photo when qrencode is available, falls back to <pre> text when absent
        qr_photos = []
        qr_texts = []

        class _QrMsg:
            async def answer_photo(self, photo, **kw):
                qr_photos.append((photo, kw))

            async def answer(self, text, **kw):
                qr_texts.append((text, kw))

        class _QrRpc:
            async def call(self, method, _params):
                if method == "client.list":
                    return [{"uuid": "11111111-1111-1111-1111-111111111111", "name": "alice", "link": "vless://u@h:443#alice"}]
                if method == "client.qr":
                    return {"kind": "vless", "link": "vless://u@h:443#alice", "qr_text": "███"}
                return {}

        orig_admins = set(common.CONFIG.admin_ids)
        orig_clients_rpc = clients.get_rpc
        orig_render_png = clients._render_qr_png
        common.CONFIG.admin_ids.add(777)
        clients.get_rpc = lambda: _QrRpc()
        try:
            async def _fake_png(_payload):
                return b"\x89PNG\r\n\x1a\nFAKEPNG"

            clients._render_qr_png = _fake_png
            asyncio.run(clients.cb_qr_vless(_FrozenCall("cb-qr-png", "cl:qrv:11111111111111111111111111111111", _QrMsg())))
            self.assertEqual(len(qr_photos), 1)
            self.assertTrue(qr_photos[0][0].data.startswith(b"\x89PNG"))

            async def _no_png(_payload):
                return None

            clients._render_qr_png = _no_png
            asyncio.run(clients.cb_qr_vless(_FrozenCall("cb-qr-txt", "cl:qrv:11111111111111111111111111111111", _QrMsg())))
            self.assertEqual(len(qr_texts), 1)
            self.assertIn("<pre>███</pre>", qr_texts[0][0])
        finally:
            clients._render_qr_png = orig_render_png
            clients.get_rpc = orig_clients_rpc
            common.CONFIG.admin_ids = orig_admins

    def test_bw_s6_bw_s15_gc11_tunnel_watcher_recovery_and_notify_flock(self) -> None:
        import asyncio
        import fcntl
        import tempfile

        _state_mod, _xui_mod, _methods_mod, _admin_mod, webapp_mod, _real_rpc = _load_control_plane_modules()

        # 1) BW-S6 & GC-11: startup UNKNOWN_URL -> first healthy tunnel_watcher tick recovers & sets menu button!
        menu_sets = []
        sent_msgs = []
        refresh_calls = []

        class _BotStub:
            async def set_chat_menu_button(self, chat_id, menu_button):
                menu_sets.append((chat_id, menu_button))

            async def send_message(self, chat_id, text, **kw):
                sent_msgs.append((chat_id, text))

        ticks = 0
        url_seq = [
            webapp_mod.UNKNOWN_URL,  # startup apply_menu_buttons_once fails
            ("https://vpn.example.test/app/?v=1", "pro"),  # tick 1 recovers from UNKNOWN_URL
            ("https://abc.trycloudflare.com/", "quick"),   # tick 2 switches URL -> notifies admins
        ]

        async def _fake_fetch():
            nonlocal ticks
            val = url_seq[min(ticks, len(url_seq) - 1)]
            ticks += 1
            return val

        sleep_calls = 0

        async def _fast_sleep(_sec):
            nonlocal sleep_calls
            sleep_calls += 1
            if sleep_calls > 2:
                raise asyncio.CancelledError()

        async def _fake_refresh(**_kw):
            refresh_calls.append(1)
            return common.CONFIG.admin_ids

        orig_fetch = webapp_mod._fetch_current_url
        orig_mtimes = webapp_mod._mtimes
        orig_refresh = webapp_mod.refresh_admins
        orig_sleep = webapp_mod.asyncio.sleep
        orig_applied = webapp_mod._applied_url
        orig_applied_adm = set(webapp_mod._applied_admins)
        orig_admins = set(common.CONFIG.admin_ids)
        orig_wants = webapp_mod._wants_event

        webapp_mod._fetch_current_url = _fake_fetch
        webapp_mod._mtimes = lambda: (None, None)
        webapp_mod.refresh_admins = _fake_refresh
        webapp_mod.asyncio.sleep = _fast_sleep
        webapp_mod._applied_url = webapp_mod.UNKNOWN_URL
        webapp_mod._applied_admins = set()
        webapp_mod._wants_event = lambda _tg, _ev: True
        common.CONFIG.admin_ids = {1001}
        try:
            bot = _BotStub()
            asyncio.run(webapp_mod.apply_menu_buttons_once(bot))
            self.assertEqual(len(menu_sets), 0)
            self.assertIs(webapp_mod._applied_url, webapp_mod.UNKNOWN_URL)

            asyncio.run(webapp_mod.tunnel_watcher(bot))
            # Tick 1 recovered from UNKNOWN_URL (applied button, no spam); tick 2 switched URL (applied + notified)
            self.assertEqual(len(menu_sets), 2)
            self.assertEqual(menu_sets[0][1].web_app.url, "https://vpn.example.test/app/?v=1")
            self.assertEqual(menu_sets[1][1].web_app.url, "https://abc.trycloudflare.com/")
            self.assertEqual(len(sent_msgs), 1)
            self.assertIn("Tunnel URL updated", sent_msgs[0][1])
            self.assertGreaterEqual(len(refresh_calls), 2)
        finally:
            webapp_mod._fetch_current_url = orig_fetch
            webapp_mod._mtimes = orig_mtimes
            webapp_mod.refresh_admins = orig_refresh
            webapp_mod.asyncio.sleep = orig_sleep
            webapp_mod._applied_url = orig_applied
            webapp_mod._applied_admins = orig_applied_adm
            webapp_mod._wants_event = orig_wants
            common.CONFIG.admin_ids = orig_admins

        # 2) BW-S15: _drain_queue acquires fcntl.flock LOCK_EX and unlocks cleanly
        flock_ops = []
        orig_flock = webapp_mod.fcntl.flock

        def _spy_flock(fd, op):
            flock_ops.append(op)
            return orig_flock(fd, op)

        with tempfile.TemporaryDirectory() as td:
            qpath = Path(td) / "notify.queue"
            qpath.write_text('{"event":"manual","message":"hi"}\n', encoding="utf-8")
            orig_q = webapp_mod.NOTIFY_QUEUE
            webapp_mod.NOTIFY_QUEUE = str(qpath)
            webapp_mod.fcntl.flock = _spy_flock
            try:
                items = webapp_mod._drain_queue()
            finally:
                webapp_mod.NOTIFY_QUEUE = orig_q
                webapp_mod.fcntl.flock = orig_flock
            self.assertEqual(items, [{"event": "manual", "message": "hi"}])
            self.assertEqual(qpath.read_text(encoding="utf-8"), "")
            self.assertIn(fcntl.LOCK_EX, flock_ops)
            self.assertIn(fcntl.LOCK_UN, flock_ops)

    def test_bw_s1_s2_s7_to_s12_n1_to_n16_nit3_nit4_gc07_gc12_gc16_webapp_vm(self) -> None:
        import json
        import shutil
        import subprocess

        if not shutil.which("node"):
            self.skipTest("node not available")

        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        app_jsx = (dist_dir / "app.jsx").read_text(encoding="utf-8")

        # Static checks on JSX wiring for UI-level fixes
        self.assertNotIn("function DesignFrame(", app_jsx)
        self.assertNotIn('if(confirm(L.backup_done_q))', app_jsx)
        self.assertIn("await askConfirm(L.backup_done_q)", app_jsx)
        self.assertIn("rel_expiry_warn_fmt", app_jsx)
        self.assertIn("••••••••••••••••", app_jsx)
        self.assertNotIn("blur(5px)", app_jsx)
        self.assertIn("`${c.inbound_id||0}:${c.uuid}`", app_jsx)
        self.assertIn("/^[1-9]\\d{0,18}$/", app_jsx)
        self.assertIn('step={inputType==="number" ? "any" : undefined}', app_jsx)
        self.assertNotIn('s.transport||"reality"', app_jsx)

        node_probe = f"""
        const fs = require("fs"), vm = require("vm");
        const dist = {json.dumps(str(dist_dir))};
        let fetchCalls = 0;
        const hashListeners = [];
        const ctx = {{
          window: {{
            location: {{ hash: "#/" }},
            history: {{ length: 1, back: () => {{}}, replaceState: () => {{}} }},
            addEventListener: (ev, cb) => {{ if (ev === "hashchange") hashListeners.push(cb); }},
            removeEventListener: () => {{}},
          }},
          self: null,
          document: {{
            documentElement: {{ setAttribute: () => {{}} }},
            body: {{ style: {{}}, appendChild: () => {{}}, removeChild: () => {{}} }},
            getElementById: () => ({{}}),
            createElement: () => ({{ style: {{}}, setAttribute: () => {{}}, select: () => {{}} }}),
            execCommand: () => true,
          }},
          localStorage: {{ getItem: () => null, setItem: () => {{}} }},
          navigator: {{ clipboard: {{ writeText: async () => {{ throw new Error("denied"); }} }} }},
          fetch: async (_url, init) => {{
            fetchCalls++;
            const body = JSON.parse(init.body);
            if (body.method === "tls.set") {{
              return {{ ok: true, status: 200, json: async () => ({{ result: {{ available: true, tls_version: "1.2", restarting: true }} }}) }};
            }}
            if (body.method === "system.status" && fetchCalls === 2) {{
              throw new TypeError("Failed to fetch");
            }}
            return {{ ok: true, status: 200, json: async () => ({{ result: {{ mode: "pro", version: "1.5.4" }} }}) }};
          }},
          AbortController: function() {{ this.abort = () => {{}}; }},
          console, setTimeout: (fn, _ms) => {{ fn(); return 1; }}, clearTimeout: () => {{}},
          setInterval, clearInterval, Date, Math, Number, String, Boolean, Promise, Object, Array,
          RegExp, Error, TypeError, URL, URLSearchParams, JSON, parseFloat, isNaN, isFinite, Set, Map, Symbol, WeakMap,
        }};
        ctx.window.window = ctx.window;
        ctx.self = ctx.window;
        ctx.globalThis = ctx;
        vm.createContext(ctx);

        // BW-N10: vendored React 18.3.1 UMD loads offline without CDN
        vm.runInContext(fs.readFileSync(dist + "/vendor/react.production.min.js", "utf8"), ctx);
        vm.runInContext(fs.readFileSync(dist + "/vendor/react-dom.production.min.js", "utf8"), ctx);
        ctx.React = ctx.window.React;
        ctx.ReactDOM = ctx.window.ReactDOM;

        // BW-S1: variants-light.js + variants-dark.js load together with zero SyntaxError
        ctx.window.CONTENT = {{ clients: [] }};
        vm.runInContext(fs.readFileSync(dist + "/design/variants-light.js", "utf8"), ctx);
        vm.runInContext(fs.readFileSync(dist + "/design/variants-dark.js", "utf8"), ctx);

        // Load compiled app.js (without ReactDOM.createRoot)
        const appSrc = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
        vm.runInContext(appSrc, ctx);
        const lex = vm.runInContext("({{ STR, ModalBus, openModal, closeModal, dismissTopModal, dismissAllModals, rpc, isAuthError, isTransientError }})", ctx);
        const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};

        // BW-S2: auth & transient classifiers
        assert(lex.isAuthError({{ code: 403 }}) === true, "403 must be auth error");
        assert(lex.isAuthError({{ code: 401 }}) === true, "401 must be auth error");
        assert(lex.isTransientError({{ code: 503 }}) === true, "503 must be transient");
        assert(lex.isTransientError({{ code: 429 }}) === true, "429 must be transient");
        assert(lex.isTransientError(new TypeError("Failed to fetch")) === true, "network error must be transient");

        // BW-S7: tiny < 5 MiB traffic cap never pre-fills "0" and parses back non-zero
        const pf500k = ctx.formatLimitGbPrefill(512000);
        assert(pf500k !== "0" && pf500k !== "", "500 KiB prefill must not be 0: " + pf500k);
        assert(ctx.parseLimitGbInput(pf500k).ok && ctx.parseLimitGbInput(pf500k).bytes > 0, "500 KiB prefill must parse > 0");
        const pf1b = ctx.formatLimitGbPrefill(1);
        assert(pf1b !== "0" && ctx.parseLimitGbInput(pf1b).ok && ctx.parseLimitGbInput(pf1b).bytes > 0, "1B prefill must parse > 0");

        // BW-S8: today parses at 23:59:59Z (> now), past date rejected
        const todayStr = new Date().toISOString().slice(0, 10);
        const todayRes = ctx.parseExpiryDateInput(todayStr);
        assert(todayRes.ok === true && todayRes.ts > Math.floor(Date.now() / 1000) - 5, "today date must be valid end-of-day");
        const pastRes = ctx.parseExpiryDateInput("2020-01-01");
        assert(pastRes.ok === false && pastRes.past === true, "past date must fail with past=true");

        // BW-S9: modal stack preserves EditFieldModal when TypedConfirm cancels; dismissAllModals closes all
        lex.openModal("EDIT_MODAL");
        assert(lex.ModalBus.stack.length === 1, "edit modal pushed");
        let tcResult = "pending";
        ctx.typedConfirm({{}}, lex.STR.en, "UPDATE-TRAFFIC a", "desc", 300).then(v => {{ tcResult = v; }});
        assert(lex.ModalBus.stack.length === 2, "typedConfirm must stack above edit modal");
        lex.dismissTopModal();
        assert(lex.ModalBus.stack.length === 1 && lex.ModalBus.stack[0].node === "EDIT_MODAL", "edit modal must survive typedConfirm cancel");
        lex.dismissAllModals();
        assert(lex.ModalBus.stack.length === 0, "dismissAllModals must clear modal stack");

        // BW-N1, N2, N4, N7, Nit4
        assert(ctx.stripAnsi("\\x1b[1;37mRepair\\x1b[0m") === "Repair", "stripAnsi");
        assert(lex.STR.ru.repair_warn === "Восстановление завершено с предупреждениями", "STR.ru.repair_warn");
        assert(lex.STR.en.repair_warn === "Repair finished with warnings", "STR.en.repair_warn");
        assert(ctx.formatClientExpiry(-7200, lex.STR.ru, false) === "2 ч. после 1-го подключения", "RU hours relative expiry");
        assert(ctx.formatTsDateTime(1767225600) === "2026-01-01 00:00:00", "formatTsDateTime");
        assert(ctx.ruPlural(1, "файл", "файла", "файлов") === "файл", "ruPlural 1");
        assert(ctx.ruPlural(2, "файл", "файла", "файлов") === "файла", "ruPlural 2");
        assert(ctx.ruPlural(5, "файл", "файла", "файлов") === "файлов", "ruPlural 5");

        // BW-B1 client retry: system.status after tls.set recovers from transient TypeError("Failed to fetch")
        (async () => {{
          const r1 = await lex.rpc("tls.set", {{ tls_version: "1.2" }});
          assert(r1.tls_version === "1.2", "tls.set succeeded");
          const r2 = await lex.rpc("system.status", {{}});
          assert(r2.mode === "pro" && fetchCalls === 3, "system.status retried after bounce, calls=" + fetchCalls);
          if (tcResult !== false) throw new Error("typedConfirm did not resolve false: " + tcResult);
        }})().catch(e => {{ console.error(e); process.exit(1); }});
        """
        node_res = subprocess.run(["node", "-e", node_probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(node_res.returncode, 0, msg=node_res.stderr)

    def test_r3_postreview_closures(self) -> None:
        """Close S-1, S-2, N-1, N-2, N-3, Nit-2, Nit-3, LIVE-2, LIVE-3, LIVE-4."""
        import asyncio
        import http.client
        import importlib
        import importlib.util
        import json
        import os
        import shutil
        import sqlite3
        import subprocess
        import sys
        import tempfile
        import threading
        import time
        import types
        from pathlib import Path
        from urllib.parse import quote

        REPO_ROOT = Path(__file__).resolve().parent

        # ── [S-1] + [LIVE-2] + [LIVE-3]: server.py /design bypass hardening + nginx snippet ──
        srv_spec = importlib.util.spec_from_file_location("govless_webapp_server_r3", REPO_ROOT / "phase-a" / "webapp" / "server.py")
        assert srv_spec and srv_spec.loader
        srv_mod = importlib.util.module_from_spec(srv_spec)
        srv_spec.loader.exec_module(srv_mod)

        dist_dir = str(REPO_ROOT / "phase-a" / "webapp" / "dist")
        with tempfile.TemporaryDirectory() as td:
            handler_cls = srv_mod.make_handler_class(dist_dir, os.path.join(td, "no.sock"))
            httpd = srv_mod.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                def _raw_req(method: str, path: str) -> int:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request(method, path)
                        resp = conn.getresponse()
                        resp.read()
                        return resp.status
                    finally:
                        conn.close()

                blocked_paths = (
                    "/design",
                    "/design/",
                    "/design/index.html",
                    "//design/index.html",
                    "/%2fdesign/index.html",
                    "/%2Fdesign/index.html",
                    "/./design/index.html",
                    "/a/../design/index.html",
                    "///design/README.md",
                    "/design/variants-dark.js",
                    "/%2f%2fdesign/index.html?x=1",
                )
                for p in blocked_paths:
                    self.assertEqual(_raw_req("GET", p), 404, msg=f"GET {p} must return 404")
                    self.assertEqual(_raw_req("HEAD", p), 404, msg=f"HEAD {p} must return 404")
                for ok_p in ("/", "/index.html", "/app.js"):
                    self.assertEqual(_raw_req("GET", ok_p), 200, msg=f"GET {ok_p} must return 200")
            finally:
                httpd.shutdown()
                httpd.server_close()

        nginx_conf = (REPO_ROOT / "phase-a" / "systemd" / "nginx" / "govless-webapp.conf").read_text(encoding="utf-8")
        self.assertIn("location = /app {\n    absolute_redirect off;\n    return 301 /app/;\n}", nginx_conf)
        self.assertIn("location = /app/design {\n    return 404;\n}", nginx_conf)
        self.assertIn("location ^~ /app/design/ {\n    return 404;\n}", nginx_conf)

        # ── [S-2]: _lib_bash must source lib/egress.sh so backup.restore invokes egress_rebuild ──
        methods_mod = importlib.import_module("govlessctl.methods")
        xui_mod = importlib.import_module("govlessctl.xui_client")
        state_mod = importlib.import_module("govlessctl.state_db")
        cmd = methods_mod._lib_bash("true")
        self.assertIn("source lib/egress.sh", cmd[-1])

        # ── [N-1]: panel.creds_rotate creates temp creds with 0600 + O_NOFOLLOW + PID under umask 022 ──
        xcs_spec = importlib.util.spec_from_file_location("xui_cred_sync_r3", REPO_ROOT / "lib" / "xui_cred_sync.py")
        assert xcs_spec and xcs_spec.loader
        xcs = importlib.util.module_from_spec(xcs_spec)
        xcs_spec.loader.exec_module(xcs)

        src_methods = (REPO_ROOT / "phase-a" / "govlessctl" / "methods.py").read_text(encoding="utf-8")
        src_xcs = (REPO_ROOT / "lib" / "xui_cred_sync.py").read_text(encoding="utf-8")
        self.assertIn("O_NOFOLLOW", src_methods)
        self.assertIn("O_NOFOLLOW", src_xcs)

        old_umask = os.umask(0o022)
        try:
            with tempfile.TemporaryDirectory() as td:
                creds_f = Path(td) / ".govless_credentials"
                db_f = Path(td) / "x-ui.db"
                state_f = Path(td) / "state.db"
                creds_f.write_text("USERNAME=old\nPASSWORD=oldpass\nPORT=2053\nWEB_PATH=/\nURL=https://127.0.0.1:2053/\nMODE=lite\n", encoding="utf-8")
                con = sqlite3.connect(str(db_f))
                con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
                con.execute("INSERT INTO users VALUES(1, 'old', 'oldpass')")
                con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
                con.commit()
                con.close()

                seen_tmp_modes: list[tuple[str, int]] = []
                real_replace = os.replace

                def _spy_replace(src: str, dst: str) -> None:
                    if str(dst) == str(creds_f):
                        seen_tmp_modes.append((str(src), os.stat(src).st_mode & 0o777))
                    real_replace(src, dst)

                async def _fake_set_creds(u: str, p: str, **_kw):
                    c = sqlite3.connect(str(db_f))
                    c.execute("UPDATE users SET username=?, password=? WHERE id=1", (u, p))
                    c.commit(); c.close()
                    return (0, "ok", "")

                async def _fake_exec(*_a, **_kw):
                    return (0, "", "")

                class _FakeXuiN1:
                    url = "https://127.0.0.1:2053"
                    username = "old"
                    password = "oldpass"
                    creds = {"USERNAME": "old", "PASSWORD": "oldpass"}
                    _logged_in_at = 0.0
                    _creds_from_disk = False

                    def _apply_creds(self, c):
                        self.creds.update(c)

                    async def close(self):
                        pass

                    async def _login(self):
                        self._logged_in_at = 1.0

                fake_xui = _FakeXuiN1()

                sdb = state_mod.StateDB(str(state_f))
                m = methods_mod.Methods(state=sdb, xui=fake_xui, bot_env={})
                m._creds_path = str(creds_f)
                m._xui_db_path = str(db_f)

                orig_set = methods_mod._set_xui_panel_creds
                orig_run = methods_mod._run_exec
                orig_notify = m._notify
                orig_sleep = asyncio.sleep
                methods_mod._set_xui_panel_creds = _fake_set_creds
                methods_mod._run_exec = _fake_exec
                m._notify = lambda *_a, **_kw: orig_sleep(0)
                async def _fast_sleep(_d):
                    await orig_sleep(0)
                asyncio.sleep = _fast_sleep
                os.replace = _spy_replace  # type: ignore[assignment]
                try:
                    with self.assertRaises(methods_mod.MethodError) as rot_412:
                        asyncio.run(m.panel_creds_rotate({}, {"tg_id": 1, "caller": "local"}))
                    tok = rot_412.exception.data["confirm_token"]
                    res = asyncio.run(
                        m.panel_creds_rotate(
                            {"confirm": "ROTATE PANEL", "confirm_token": tok},
                            {"tg_id": 1, "caller": "local"},
                        )
                    )
                    self.assertTrue(res["ok"])
                finally:
                    methods_mod._set_xui_panel_creds = orig_set
                    methods_mod._run_exec = orig_run
                    m._notify = orig_notify
                    asyncio.sleep = orig_sleep
                    os.replace = real_replace  # type: ignore[assignment]

                self.assertTrue(seen_tmp_modes, "expected atomic temp creds replace")
                tmp_name, tmp_mode = seen_tmp_modes[0]
                self.assertIn(f".tmp.{os.getpid()}", tmp_name)
                self.assertEqual(tmp_mode, 0o600, f"temp creds mode must be 0600, got {oct(tmp_mode)}")
        finally:
            os.umask(old_umask)

        # ── [N-2]: tunnel_watcher per-admin backoff & no spam to already-synced admins ──
        bot_dir = str(REPO_ROOT / "phase-a" / "bot")
        if bot_dir not in sys.path:
            sys.path.insert(0, bot_dir)
        webapp_mod = importlib.import_module("handlers.webapp")
        bot_common = importlib.import_module("common")

        orig_state = (
            webapp_mod._applied_url,
            set(webapp_mod._applied_admins),
            webapp_mod._last_attempted_url,
            dict(webapp_mod._admin_fail_counts),
            dict(webapp_mod._admin_next_retry),
            set(bot_common.CONFIG.admin_ids),
            webapp_mod._fetch_current_url,
            webapp_mod.refresh_admins,
            webapp_mod._mtimes,
            webapp_mod.asyncio.sleep,
            webapp_mod.time.monotonic,
        )
        try:
            fake_clock = [1000.0]
            calls_by_admin: dict[int, list[str]] = {101: [], 102: []}

            class _FakeBotN2:
                async def set_chat_menu_button(self, chat_id: int, menu_button) -> None:
                    url = getattr(getattr(menu_button, "web_app", None), "url", "")
                    calls_by_admin.setdefault(chat_id, []).append(url)
                    if chat_id == 102:
                        raise RuntimeError("BadRequest: chat not found")

                async def send_message(self, *_a, **_kw) -> None:
                    return None

            url_seq = [
                ("https://pro.example/app/", "pro"),  # tick 1: A ok, B fails (retry @1060)
                ("https://pro.example/app/", "pro"),  # tick 2 @1030: B backed off -> 0 calls
                ("https://pro.example/app/", "pro"),  # tick 3 @1065: ONLY B retried (fails -> retry @1365)
                ("https://pro.example/app/", "pro"),  # tick 4 @1100: B backed off -> 0 calls
                ("https://new.example/app/", "pro"),  # tick 5 @1130: URL changed -> backoff reset, both A & B called
            ]
            tick_times = [1000.0, 1030.0, 1065.0, 1100.0, 1130.0]
            tick_i = [0]

            async def _fake_sleep(_s: float) -> None:
                if tick_i[0] >= len(tick_times):
                    raise asyncio.CancelledError()
                fake_clock[0] = tick_times[tick_i[0]]
                tick_i[0] += 1

            async def _fake_fetch():
                return url_seq[tick_i[0] - 1]

            async def _noop_refresh(**_kw) -> None:
                return None

            webapp_mod._applied_url = webapp_mod.UNKNOWN_URL
            webapp_mod._applied_admins = set()
            webapp_mod._last_attempted_url = webapp_mod.UNKNOWN_URL
            webapp_mod.reset_menu_button_backoff()
            bot_common.CONFIG.admin_ids = {101, 102}
            webapp_mod._fetch_current_url = _fake_fetch
            webapp_mod.refresh_admins = _noop_refresh
            webapp_mod._mtimes = lambda: (None, None)
            webapp_mod.asyncio.sleep = _fake_sleep
            webapp_mod.time.monotonic = lambda: fake_clock[0]

            asyncio.run(webapp_mod.tunnel_watcher(_FakeBotN2()))
            # Admin 101 called once for pro.example and once for new.example (NOT on ticks 2, 3, 4)
            self.assertEqual(calls_by_admin[101], ["https://pro.example/app/", "https://new.example/app/"])
            # Admin 102 called on tick 1, retried on tick 3 (after 60s), skipped on ticks 2 & 4, and reset on tick 5
            self.assertEqual(calls_by_admin[102], ["https://pro.example/app/", "https://pro.example/app/", "https://new.example/app/"])
        finally:
            (
                webapp_mod._applied_url,
                webapp_mod._applied_admins,
                webapp_mod._last_attempted_url,
                webapp_mod._admin_fail_counts,
                webapp_mod._admin_next_retry,
                bot_common.CONFIG.admin_ids,
                webapp_mod._fetch_current_url,
                webapp_mod.refresh_admins,
                webapp_mod._mtimes,
                webapp_mod.asyncio.sleep,
                webapp_mod.time.monotonic,
            ) = orig_state

        # ── [N-3]: build_vless_links settings.serverName + _subscription_url_for_client quote & empty subPath ──
        ib_reality = [{
            "id": 1,
            "port": 443,
            "enable": True,
            "protocol": "vless",
            "remark": "r3",
            "settings_obj": {"clients": [{"id": "11111111-1111-4111-8111-111111111111", "email": "alice", "enable": True, "flow": "xtls-rprx-vision"}]},
            "stream_obj": {
                "network": "tcp",
                "security": "reality",
                "realitySettings": {
                    "serverNames": ["fallback.example.com"],
                    "shortIds": ["abcd"],
                    "settings": {"publicKey": "PUB123", "fingerprint": "chrome", "serverName": "preferred.example.com", "spiderX": "/"},
                },
            },
        }]
        links = xui_mod.build_vless_links("198.51.100.9", ib_reality)
        self.assertEqual(len(links), 1)
        self.assertIn("sni=preferred.example.com", links[0]["link"])
        self.assertNotIn("sni=fallback.example.com", links[0]["link"])

        sub_id_tricky = "a/b+c?d"
        q_expected = quote(sub_id_tricky, safe="")
        with tempfile.TemporaryDirectory() as sub_td:
            sub_cert = Path(sub_td) / "sub.crt"
            sub_key = Path(sub_td) / "sub.key"
            sub_cert.write_text("CERT\n", encoding="utf-8")
            sub_key.write_text("KEY\n", encoding="utf-8")
            sub_url_1 = methods_mod._subscription_url_for_client(
                {"subId": sub_id_tricky, "enable": True},
                cfg={"mode": "pro", "domain": "vpn.test", "sub_port": 2096, "sub_path": "/sub/"},
                settings={
                    "subEnable": "true",
                    "subPort": "2096",
                    "subPath": "",
                    "subCertFile": str(sub_cert),
                    "subKeyFile": str(sub_key),
                },
            )
            self.assertEqual(sub_url_1, f"https://vpn.test:2096/sub/{q_expected}")
        sub_url_2 = methods_mod._subscription_url_for_client(
            {"subId": sub_id_tricky, "enable": True},
            cfg={"mode": "lite"},
            settings={"subEnable": "true", "subURI": "https://sub.example.test/my/"},
        )
        self.assertEqual(sub_url_2, f"https://sub.example.test/my/{q_expected}")

        # ── [Nit-2]: Quoted password roundtrip across xui_client, methods, xui_cred_sync ──
        with tempfile.TemporaryDirectory() as td:
            for pw in ('"quoted"', "'single'"):
                cf = Path(td) / "creds"
                cf.write_text(f"USERNAME=u1\nPASSWORD={pw}\nPORT=2053\nWEB_PATH=/\nURL=https://127.0.0.1:2053/\nMODE=lite\n", encoding="utf-8")
                self.assertEqual(xui_mod.load_credentials(str(cf))["PASSWORD"], pw)
                self.assertEqual(xcs.parse_creds_file(str(cf))["PASSWORD"], pw)
                u_read, p_read = methods_mod._panel_credentials(creds_path=str(cf), db_path=os.path.join(td, "no.db"))
                self.assertEqual((u_read, p_read), ("u1", pw))

        # ── [Nit-3]: HTTPS inference requires BOTH webCertFile AND webKeyFile non-empty & existing ──
        with tempfile.TemporaryDirectory() as td:
            real_cert = Path(td) / "cert.pem"
            real_key = Path(td) / "key.pem"
            real_cert.write_text("CERT\n", encoding="utf-8")
            real_key.write_text("KEY\n", encoding="utf-8")
            db_only_cert = Path(td) / "only_cert.db"
            con = sqlite3.connect(str(db_only_cert))
            con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
            con.execute("INSERT INTO users VALUES(1, 'adm', 'pw')")
            con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY)")
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [("webPort", "24500"), ("webBasePath", "/p/"), ("webCertFile", str(real_cert)), ("webKeyFile", "")],
            )
            con.commit(); con.close()

            self.assertEqual(xui_mod._local_panel_url_from_db(str(db_only_cert)), "http://127.0.0.1:24500/p")
            cf2 = Path(td) / "creds2"
            cf2.write_text("USERNAME=adm\nPASSWORD=pw\nPORT=24500\nWEB_PATH=/p/\nURL=https://vpn.test:24500/p/\nMODE=pro\n", encoding="utf-8")
            sdb2 = state_mod.StateDB(str(Path(td) / "s2.db"))
            m2 = methods_mod.Methods(state=sdb2, xui=types.SimpleNamespace(url="http://127.0.0.1:24500/p"), bot_env={})
            orig_cfg_r3 = methods_mod._read_config_json
            methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test"}
            try:
                self.assertEqual(m2._read_panel_url_from_creds(str(cf2), str(db_only_cert)), "http://vpn.test:24500/p/")
                self.assertEqual(xcs.sync_credentials_file(cli_args=["setting", "-show"], db_path=str(db_only_cert), creds_path=str(cf2), cfg_path=str(Path(td) / "no.json")), 0)
                self.assertTrue(xcs.parse_creds_file(str(cf2))["URL"].startswith("http://"))

                # Adding existing webKeyFile restores https://
                con = sqlite3.connect(str(db_only_cert))
                con.execute("UPDATE settings SET value=? WHERE key='webKeyFile'", (str(real_key),))
                con.commit(); con.close()
                self.assertEqual(xui_mod._local_panel_url_from_db(str(db_only_cert)), "https://127.0.0.1:24500/p")
                self.assertEqual(m2._read_panel_url_from_creds(str(cf2), str(db_only_cert)), "https://vpn.test:24500/p/")
                self.assertEqual(xcs.sync_credentials_file(cli_args=["setting", "-show"], db_path=str(db_only_cert), creds_path=str(cf2), cfg_path=str(Path(td) / "no.json")), 0)
                self.assertTrue(xcs.parse_creds_file(str(cf2))["URL"].startswith("https://"))
            finally:
                methods_mod._read_config_json = orig_cfg_r3
                sdb2.close()

        # ── [LIVE-4]: ADMIN_IDS semicolon parity + app.js old Telegram client & openLink guard ──
        old_env_admins = os.environ.get("ADMIN_IDS")
        try:
            os.environ["ADMIN_IDS"] = "111;222, 333  444;555"
            cfg_obj = bot_common.Config()
            self.assertEqual(cfg_obj.admin_ids, {111, 222, 333, 444, 555})
        finally:
            if old_env_admins is None:
                os.environ.pop("ADMIN_IDS", None)
            else:
                os.environ["ADMIN_IDS"] = old_env_admins

        if shutil.which("node"):
            node_check = f"""
            const fs = require("fs"), vm = require("vm");
            const dist = {json.dumps(dist_dir)};
            const opened = [];
            const ctx = vm.createContext({{
              console, setTimeout, clearTimeout, setInterval, clearInterval, URL, Date, Math, JSON, Error, TypeError,
              window: {{
                location: {{ hash: "#/site", pathname: "/app/", href: "https://example.test/app/#/site" }},
                addEventListener: () => {{}}, removeEventListener: () => {{}},
                matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
                Telegram: {{ WebApp: {{ ready: () => {{}}, expand: () => {{}}, initData: "", initDataUnsafe: {{}} }} }}, // NO enableClosingConfirmation!
                open: (u, tgt, feat) => opened.push({{ u, tgt, feat }}),
              }},
              document: {{
                documentElement: {{ style: {{ setProperty: () => {{}} }} }},
                getElementById: () => ({{}}),
                addEventListener: () => {{}}, removeEventListener: () => {{}},
                createElement: () => ({{ style: {{}}, select: () => {{}} }}),
                body: {{ appendChild: () => {{}}, removeChild: () => {{}} }},
                execCommand: () => true,
              }},
              localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
              navigator: {{ clipboard: {{ writeText: async () => {{}} }} }},
              fetch: async () => ({{ ok: true, status: 200, text: async () => JSON.stringify({{ jsonrpc: "2.0", id: 1, result: {{}} }}) }}),
            }});
            ctx.self = ctx.window; ctx.globalThis = ctx;
            vm.runInContext(fs.readFileSync(dist + "/vendor/react.production.min.js", "utf8"), ctx);
            vm.runInContext(fs.readFileSync(dist + "/vendor/react-dom.production.min.js", "utf8"), ctx);
            ctx.React = ctx.window.React; ctx.ReactDOM = ctx.window.ReactDOM;
            const appSrc = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
            vm.runInContext(appSrc, ctx);
            // Verify openLink behavior in compiled app.js
            const m = appSrc.match(/const openLink = u => \\{{[\\s\\S]*?\\n  \\}};/);
            if (!m) throw new Error("openLink not found in app.js");
            const fn = vm.runInContext("(function(TG, window){{ " + m[0] + "; return openLink; }})", ctx)(null, ctx.window);
            fn("javascript:alert(1)");
            fn("data:text/html,<script>alert(1)</script>");
            fn("");
            fn(null);
            fn("https://example.com/demo");
            fn("http://example.com/demo");
            if (opened.length !== 2) throw new Error("expected 2 safe opens, got " + JSON.stringify(opened));
            if (opened[0].feat !== "noopener,noreferrer" || opened[1].feat !== "noopener,noreferrer") {{
              throw new Error("missing noopener,noreferrer: " + JSON.stringify(opened));
            }}
            """
            nres = subprocess.run(["node", "-e", node_check], capture_output=True, text=True, timeout=15)
            self.assertEqual(nres.returncode, 0, msg=nres.stderr)


class Wave4PhaseARegressionTests(unittest.TestCase):
    """Comprehensive unit regressions for all 21 Wave-4 Phase-A fixes."""

    def test_u26_sec01_socket_group_isolation_and_fallback(self) -> None:
        import grp
        import os
        import tempfile

        _load_control_plane_modules()
        user_sh = (ROOT / "phase-a" / "systemd" / "install" / "install_govless_user.sh").read_text(encoding="utf-8")
        ctl_unit = (ROOT / "phase-a" / "systemd" / "govlessctl.service").read_text(encoding="utf-8")

        self.assertIn('SOCK_GROUP="${GOVLESS_SOCK_GROUP:-govless-sock}"', user_sh)
        self.assertIn('groupadd --system "$SOCK_GROUP"', user_sh)
        self.assertIn('usermod -a -G "$SOCK_GROUP" "$USER_NAME"', user_sh)
        self.assertIn('usermod -a -G "$SOCK_GROUP" "$web_user"', user_sh)
        self.assertIn('gpasswd -d "$web_user" "$GROUP_NAME"', user_sh)
        self.assertNotIn('usermod -a -G "$GROUP_NAME" "$web_user"', user_sh)
        self.assertIn("root:govless-sock 0660", ctl_unit)

        fake_web = types.SimpleNamespace(
            middleware=lambda fn: fn,
            json_response=lambda payload, status=200, headers=None: types.SimpleNamespace(
                status=status, payload=payload, headers=headers or {}
            ),
            Response=lambda **kw: types.SimpleNamespace(status=200, text=kw.get("text", "")),
            Application=dict,
            Request=object,
        )
        orig_web = getattr(sys.modules["aiohttp"], "web", None)
        sys.modules["aiohttp"].web = fake_web
        try:
            daemon_mod = importlib.reload(importlib.import_module("govlessctl.daemon"))
            self.assertEqual(daemon_mod.SOCKET_GROUP, "govless-sock")
            self.assertEqual(daemon_mod.SOCKET_GROUP_FALLBACK, "govless")

            with tempfile.TemporaryDirectory() as td:
                sock_p = str(Path(td) / "ctl.sock")
                chowns: list[tuple[str, int, int]] = []
                orig_getgrnam = daemon_mod.grp.getgrnam
                orig_chown = daemon_mod.os.chown

                def _fake_gr_both(name: str):
                    if name == "govless-sock":
                        return types.SimpleNamespace(gr_gid=991)
                    if name == "govless":
                        return types.SimpleNamespace(gr_gid=992)
                    raise KeyError(name)

                def _fake_gr_fallback(name: str):
                    if name == "govless":
                        return types.SimpleNamespace(gr_gid=992)
                    raise KeyError(name)

                daemon_mod.os.chown = lambda p, u, g: chowns.append((p, u, g))  # type: ignore[assignment]
                try:
                    daemon_mod.grp.getgrnam = _fake_gr_both  # type: ignore[assignment]
                    s1 = daemon_mod.setup_unix_socket(path=sock_p)
                    s1.close()
                    self.assertEqual(chowns[-1], (sock_p, 0, 991))
                    self.assertEqual(os.stat(sock_p).st_mode & 0o777, 0o660)

                    daemon_mod.grp.getgrnam = _fake_gr_fallback  # type: ignore[assignment]
                    s2 = daemon_mod.setup_unix_socket(path=sock_p)
                    s2.close()
                    self.assertEqual(chowns[-1], (sock_p, 0, 992))
                finally:
                    daemon_mod.grp.getgrnam = orig_getgrnam
                    daemon_mod.os.chown = orig_chown
        finally:
            if orig_web is not None:
                sys.modules["aiohttp"].web = orig_web

    def test_u26_sec02_statedb_refuses_symlinks_and_uses_nofollow_fchmod(self) -> None:
        import errno
        import os
        import sqlite3
        import tempfile

        state_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "target_root_xui.db"
            con = sqlite3.connect(str(target))
            con.execute("CREATE TABLE secret(x TEXT)")
            con.commit()
            con.close()
            os.chmod(target, 0o600)

            sym_db = Path(td) / "state.db"
            os.symlink(str(target), str(sym_db))
            with self.assertRaises(OSError) as err_ctx:
                state_mod.StateDB(str(sym_db))
            self.assertEqual(err_ctx.exception.errno, errno.ELOOP)
            # Target file permissions MUST remain untouched at 0600!
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)

            # Even calling _fix_db_perms directly with a symlinked -wal must NEVER chmod target!
            real_db = Path(td) / "real_state.db"
            sdb = state_mod.StateDB(str(real_db))
            sdb.close()
            wal_p = Path(str(real_db) + "-wal")
            if wal_p.exists() or wal_p.is_symlink():
                wal_p.unlink()
            os.symlink(str(target), str(wal_p))
            sdb._fix_db_perms()
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)

    def test_u26_race01_race02_deferred_restart_cancellation_and_unified_write_lock(self) -> None:
        import asyncio
        import json
        import sqlite3
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            bdir = Path(td) / "backups"
            bdir.mkdir()
            bk_tgz = bdir / "govless-20261219T000000Z.tgz"
            bk_tgz.write_bytes(b"dummy")

            # 1) Deferred restart is an in-process cancellable asyncio.Task cancelled by backup.restore
            restarts_fired: list[list[str]] = []

            async def _spy_exec(cmd, *, timeout=30.0, stdin_data=None, env=None):
                if cmd and cmd[0] == "systemctl" and "restart" in cmd:
                    restarts_fired.append(list(cmd))
                return 0, "", ""

            class _FakeRestoreProc:
                returncode = 0

                async def communicate(self):
                    await asyncio.sleep(0.12)
                    return b"restored ok", b""

            fake_xui = types.SimpleNamespace(
                url="http://127.0.0.1:2053",
                _logged_in_at=1.0,
                _creds_from_disk=False,
                _apply_creds=lambda _c: None,
                close=lambda: asyncio.sleep(0),
            )
            m = methods_mod.Methods(state=sdb, xui=fake_xui, bot_env={})
            m._backup_dir = str(bdir)

            orig_run_exec = methods_mod._run_exec
            orig_create_subproc = asyncio.create_subprocess_exec
            methods_mod._run_exec = _spy_exec

            async def _fake_subproc(*_a, **_kw):
                return _FakeRestoreProc()

            asyncio.create_subprocess_exec = _fake_subproc  # type: ignore[assignment]
            try:
                async def _scenario_cancel():
                    # Schedule a deferred x-ui restart 0.08s from now, then immediately start backup.restore
                    task = m._defer_xui_restart(0.08)
                    self.assertIsInstance(task, asyncio.Task)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "local"})
                    tok = e412.exception.data["confirm_token"]
                    phrase = e412.exception.data["confirm"]
                    res = await m.backup_restore(
                        {"path": str(bk_tgz), "confirm": phrase, "confirm_token": tok},
                        {"tg_id": 1, "caller": "local"},
                    )
                    self.assertTrue(res["ok"])
                    await asyncio.sleep(0.12)
                    self.assertTrue(task.cancelled() or task.done())

                asyncio.run(_scenario_cancel())
                self.assertEqual(restarts_fired, [], "cancelled deferred x-ui restart must NEVER fire mid-restore")

                # When NOT cancelled, the tracked deferred restart runs via _run_exec under _xui_write_lock
                async def _scenario_fires():
                    task = m._defer_xui_restart(0.05)
                    self.assertIsNotNone(task)
                    await task

                asyncio.run(_scenario_fires())
                self.assertEqual(restarts_fired, [["systemctl", "restart", "x-ui"]])
            finally:
                methods_mod._run_exec = orig_run_exec
                asyncio.create_subprocess_exec = orig_create_subproc

            # 2) U26-RACE-02: Concurrent tls.set("1.2") + client.add serialize via _xui_write_lock
            #    so client.add NEVER creates a Vision-flow client on a TLS 1.2 inbound!
            tls_state = {"maxVersion": "1.3"}
            added_clients: list[dict] = []
            order_log: list[str] = []

            class _SyncTlsXui:
                url = "http://127.0.0.1:2053"
                _logged_in_at = 1.0

                async def update_inbound_tls_version(self, inbound_id, min_v, max_v, *, restart_xray=True):
                    order_log.append("tls_start")
                    await asyncio.sleep(0.05)
                    tls_state["maxVersion"] = max_v
                    order_log.append("tls_end")
                    return {"inbound_id": inbound_id, "flow": "" if max_v == "1.2" else "xtls-rprx-vision", "xray_restarted": True}

                async def add_client(self, inbound_id, client_obj):
                    order_log.append("add_client")
                    added_clients.append(dict(client_obj))
                    return {"success": True}

            def _dyn_inbounds(_db=None):
                return [{
                    "id": 1,
                    "port": 443,
                    "protocol": "vless",
                    "enable": 1,
                    "settings_obj": {"clients": []},
                    "stream_obj": {
                        "network": "tcp",
                        "security": "tls",
                        "tlsSettings": {"minVersion": "1.2", "maxVersion": tls_state["maxVersion"], "serverName": "vpn.test"},
                    },
                }]

            m2 = methods_mod.Methods(state=sdb, xui=_SyncTlsXui(), bot_env={})
            orig_inb = methods_mod.read_inbounds_from_db
            orig_cfg = methods_mod._read_config_json
            orig_set = methods_mod.read_xui_settings_from_db
            orig_notify = m2._notify
            orig_inst = methods_mod._installer_script
            orig_wcfg = methods_mod._write_config_key
            methods_mod.read_inbounds_from_db = _dyn_inbounds
            methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test", "transport": "tcp"}
            methods_mod.read_xui_settings_from_db = lambda *_a, **_k: {}
            methods_mod._installer_script = lambda: None
            methods_mod._write_config_key = lambda *_a, **_k: None
            m2._notify = lambda *_a, **_k: asyncio.sleep(0)
            try:
                async def _race():
                    t_tls = asyncio.create_task(m2.tls_set({"tls_version": "1.2"}, {"tg_id": 1, "caller": "local"}))
                    await asyncio.sleep(0.01)  # ensure tls.set holds _xui_write_lock first
                    t_add = asyncio.create_task(m2.client_add({"name": "race-user"}, {"tg_id": 1, "caller": "local"}))
                    await asyncio.gather(t_tls, t_add)

                asyncio.run(_race())
            finally:
                methods_mod.read_inbounds_from_db = orig_inb
                methods_mod._read_config_json = orig_cfg
                methods_mod.read_xui_settings_from_db = orig_set
                methods_mod._installer_script = orig_inst
                methods_mod._write_config_key = orig_wcfg
                m2._notify = orig_notify
                sdb.close()

            self.assertEqual(order_log, ["tls_start", "tls_end", "add_client"])
            self.assertEqual(len(added_clients), 1)
            self.assertEqual(added_clients[0]["flow"], "", "client added during tls.set(1.2) must NOT get Vision flow")

    def test_u26_race03_xui_client_auth_lock_and_session_gen_no_stale_wipe(self) -> None:
        import asyncio
        import json

        _state_mod, xui_mod, *_ = _load_control_plane_modules()

        login_count = 0
        req_count = 0
        jar_clears = 0

        class _MockJar:
            def __init__(self):
                self.token = "stale-cookie"

            def clear(self):
                nonlocal jar_clears
                jar_clears += 1
                self.token = ""

            def __iter__(self):
                return iter([])

        class _RespCtx:
            def __init__(self, status: int, body: str, delay: float = 0.0):
                self.status = status
                self._body = body
                self._delay = delay

            async def __aenter__(self):
                if self._delay:
                    await asyncio.sleep(self._delay)
                return self

            async def __aexit__(self, *_a):
                return False

            async def text(self):
                return self._body

        jar = _MockJar()

        class _MockSession:
            closed = False

            def get(self, url, **_kw):
                return _RespCtx(200, '{"success":true,"obj":"fresh-csrf"}')

            def post(self, url, **_kw):
                nonlocal login_count
                login_count += 1
                jar.token = f"fresh-cookie-{login_count}"
                return _RespCtx(200, '{"success":true,"msg":"ok"}')

            def request(self, method, url, headers=None, **_kw):
                nonlocal req_count
                req_count += 1
                # Capture cookie at send time; stagger stale 401 responses so request #2/#3
                # finish AFTER request #1 has already logged in and populated fresh-cookie!
                sent_cookie = jar.token
                sent_csrf = (headers or {}).get("X-CSRF-Token", "")
                if sent_cookie.startswith("fresh-cookie-") and sent_csrf == "fresh-csrf":
                    return _RespCtx(200, json.dumps({"success": True, "obj": [{"id": 1}]}))
                delay = 0.01 if req_count == 1 else (0.04 if req_count == 2 else 0.07)
                return _RespCtx(401, "expired", delay=delay)

        xc = xui_mod.XuiClient({"URL": "http://127.0.0.1:2053", "USERNAME": "a", "PASSWORD": "b"})
        xc._session = _MockSession()
        xc._cookie_jar = jar
        xc._csrf = "stale-csrf"
        xc._logged_in_at = 9999999999.0  # pretend <120s cached stale session
        xc._session_gen = 1

        async def _fake_ensure():
            return xc._session

        xc._ensure_session = _fake_ensure  # type: ignore[method-assign]

        async def _run_three():
            return await asyncio.gather(
                xc.list_inbounds(),
                xc.list_inbounds(),
                xc.list_inbounds(),
            )

        results = asyncio.run(_run_three())
        self.assertEqual(len(results), 3)
        self.assertTrue(all(r == [{"id": 1}] for r in results))
        self.assertEqual(login_count, 1, "3 concurrent stale-401 requests should trigger exactly 1 re-login")

    def test_u26_sec03_sec04_daemon_invalid_utf8_charset_healthz_and_relay_header(self) -> None:
        import asyncio
        import hashlib
        import hmac
        import json
        import tempfile
        import time
        import urllib.parse

        state_mod, *_ = _load_control_plane_modules()

        class _FakeResp:
            def __init__(self, status=200, payload=None, text="", headers=None):
                self.status = status
                self.payload = payload
                self.text = text
                self.headers = headers or {}

        fake_web = types.SimpleNamespace(
            middleware=lambda fn: fn,
            json_response=lambda payload, status=200, headers=None: _FakeResp(
                status=status, payload=payload, headers=headers
            ),
            Response=lambda **kw: _FakeResp(status=200, text=kw.get("text", "")),
            Application=dict,
            Request=object,
        )
        orig_web = getattr(sys.modules["aiohttp"], "web", None)
        sys.modules["aiohttp"].web = fake_web
        try:
            daemon_mod = importlib.reload(importlib.import_module("govlessctl.daemon"))
            daemon_mod._RL_BUCKETS.clear()
            daemon_mod._RL_BUCKETS_LOCAL.clear()

            bot_token = "999999:TEST_WAVE4_TOKEN"
            now = int(time.time())
            user_json = json.dumps({"id": 777, "first_name": "Admin"}, separators=(",", ":"))
            pairs = {"auth_date": str(now), "user": user_json}
            dcs = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
            sk = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
            sig = hmac.new(sk, dcs.encode(), hashlib.sha256).hexdigest()
            valid_init_data = urllib.parse.urlencode({**pairs, "hash": sig})

            with tempfile.TemporaryDirectory() as td:
                sdb = state_mod.StateDB(str(Path(td) / "state.db"))
                sdb.invite_admin("777")
                fake_app = {
                    "methods": types.SimpleNamespace(
                        dispatch_table=lambda: {"admin.list": lambda _p, _c: asyncio.sleep(0, result=["777"])}
                    ),
                    "bot_env_cache": types.SimpleNamespace(
                        get=lambda: {"BOT_TOKEN": bot_token, "ADMIN_IDS": "777", "WEBAPP_AUTH_TTL": "86400"}
                    ),
                    "state": sdb,
                }

                class _Req:
                    def __init__(self, method, path, headers, body_bytes=b"", app=None, charset=None):
                        self.method = method
                        self.path = path
                        self.headers = headers
                        self._body = body_bytes
                        self.app = app
                        self.charset = charset
                        self.transport = None

                    async def read(self):
                        return self._body

                # U26-SEC-03: invalid UTF-8 bytes -> clean HTTP 400 -32700 (no HTTP 500 traceback)
                r_bad_utf8 = asyncio.run(
                    daemon_mod.handle_rpc(
                        _Req("POST", "/rpc", {"Content-Type": "application/json"}, b"\xff\xfe\x80", app=fake_app)
                    )
                )
                self.assertEqual(r_bad_utf8.status, 400)
                self.assertEqual(r_bad_utf8.payload["error"]["code"], -32700)

                # U26-SEC-03: unknown Content-Type charset -> clean HTTP 400 -32700
                r_bad_cs = asyncio.run(
                    daemon_mod.handle_rpc(
                        _Req(
                            "POST",
                            "/rpc",
                            {"Content-Type": "application/json; charset=nonexistent-codec-xyz"},
                            b'{"jsonrpc":"2.0","method":"admin.list","id":1}',
                            app=fake_app,
                            charset="nonexistent-codec-xyz",
                        )
                    )
                )
                self.assertEqual(r_bad_cs.status, 400)
                self.assertEqual(r_bad_cs.payload["error"]["code"], -32700)

                # U26-SEC-04: exhaust 127.0.0.1 unauth bucket with 65 bad POSTs
                async def _ok_h(_req):
                    return _FakeResp(status=200)

                unauth_body = b'{"jsonrpc":"2.0","id":1,"method":"admin.list","caller":"webapp","initData":"bad"}'
                for i in range(65):
                    r = asyncio.run(
                        daemon_mod.rate_limit_mw(
                            _Req(
                                "POST",
                                "/rpc",
                                {"X-Govless-Relay": "webapp", "X-Real-IP": "127.0.0.1", "Content-Type": "application/json"},
                                unauth_body,
                                app=fake_app,
                            ),
                            _ok_h,
                        )
                    )
                    if i >= 60:
                        self.assertEqual(r.status, 429)

                # GET /healthz with Pro proxy headers MUST still return 200 ok!
                hz_resp = asyncio.run(
                    daemon_mod.rate_limit_mw(
                        _Req("GET", "/healthz", {"X-Govless-Relay": "webapp", "X-Real-IP": "127.0.0.1"}, app=fake_app),
                        daemon_mod.handle_healthz,
                    )
                )
                self.assertEqual(hz_resp.status, 200)
                self.assertEqual(hz_resp.text, "ok")

                # Admin POST with X-Govless-Relay: webapp and NO "caller" field in JSON body -> 200 (not 429)!
                admin_no_caller_body = json.dumps(
                    {"jsonrpc": "2.0", "id": 2, "method": "admin.list", "initData": valid_init_data}
                ).encode("utf-8")
                admin_resp = asyncio.run(
                    daemon_mod.rate_limit_mw(
                        _Req(
                            "POST",
                            "/rpc",
                            {"X-Govless-Relay": "webapp", "X-Real-IP": "127.0.0.1", "Content-Type": "application/json"},
                            admin_no_caller_body,
                            app=fake_app,
                        ),
                        daemon_mod.handle_rpc,
                    )
                )
                self.assertEqual(admin_resp.status, 200)
                self.assertEqual(admin_resp.payload["result"], ["777"])
                sdb.close()
        finally:
            if orig_web is not None:
                sys.modules["aiohttp"].web = orig_web

    def test_u26_nit01_lite_server_forbids_directory_listing(self) -> None:
        import http.client
        import importlib.util
        import tempfile
        import threading

        srv_spec = importlib.util.spec_from_file_location("govless_webapp_server_w4", ROOT / "phase-a" / "webapp" / "server.py")
        assert srv_spec and srv_spec.loader
        srv_mod = importlib.util.module_from_spec(srv_spec)
        srv_spec.loader.exec_module(srv_mod)

        dist_dir = str(ROOT / "phase-a" / "webapp" / "dist")
        with tempfile.TemporaryDirectory() as td:
            handler_cls = srv_mod.make_handler_class(dist_dir, str(Path(td) / "no.sock"))
            httpd = srv_mod.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                for method in ("GET", "HEAD"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request(method, "/vendor/")
                        resp = conn.getresponse()
                        resp.read()
                        self.assertEqual(resp.status, 403, msg=f"{method} /vendor/ must return 403")
                    finally:
                        conn.close()
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_r4_l01_install_phase_a_apt_lock_detects_posix_fcntl_lock(self) -> None:
        import fcntl
        import os
        import subprocess
        import tempfile

        ipa_sh = (ROOT / "phase-a" / "systemd" / "install" / "install_phase_a.sh").read_text(encoding="utf-8")
        self.assertIn("fcntl.lockf(", ipa_sh)

        with tempfile.TemporaryDirectory() as td:
            lock_f = Path(td) / "lock-frontend"
            lock_f.write_text("", encoding="utf-8")
            # Hold a real POSIX F_SETLK write lock in a child process (just like apt/dpkg)
            holder = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import fcntl, os, sys, time; "
                    "fd = os.open(sys.argv[1], os.O_RDWR); "
                    "fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); "
                    "print('LOCKED', flush=True); "
                    "sys.stdin.read()",
                    str(lock_f),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                assert holder.stdout is not None and holder.stdin is not None
                line = holder.stdout.readline().strip()
                self.assertEqual(line, "LOCKED")
                # Probe using the exact python snippet from install_phase_a.sh
                probe_code = (
                    "import errno, fcntl, os, sys\n"
                    "p = sys.argv[1]\n"
                    "fd = os.open(p, os.O_RDWR)\n"
                    "try:\n"
                    "  try:\n"
                    "    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                    "    fcntl.lockf(fd, fcntl.LOCK_UN)\n"
                    "  except OSError as exc:\n"
                    "    if exc.errno in (errno.EACCES, errno.EAGAIN): sys.exit(1)\n"
                    "finally: os.close(fd)\n"
                )
                r_held = subprocess.run([sys.executable, "-c", probe_code, str(lock_f)])
                self.assertEqual(r_held.returncode, 1, "POSIX F_SETLK lock MUST be detected as held")
                holder.stdin.close()
                holder.wait(timeout=5)
                r_free = subprocess.run([sys.executable, "-c", probe_code, str(lock_f)])
                self.assertEqual(r_free.returncode, 0, "Released POSIX lock must be detected as free")
            finally:
                if holder.poll() is None:
                    holder.kill()
                    holder.wait()
                if holder.stdout is not None:
                    holder.stdout.close()
                if holder.stdin is not None:
                    holder.stdin.close()

    def test_r4_xe04_xe12_xe13_xe14_panel_url_sub_scheme_and_creds_rollback(self) -> None:
        import asyncio
        import sqlite3
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / "x-ui.db"
            creds_p = Path(td) / "creds"
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            cert_f = Path(td) / "cert.pem"
            key_f = Path(td) / "key.pem"

            # R4-XE-04 + R4-XE-12: missing cert/key files -> http:// AND webDomain preferred as host
            con = sqlite3.connect(str(db_p))
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [
                    ("webPort", "24218"),
                    ("webBasePath", "/panel/"),
                    ("webCertFile", str(cert_f)),  # does NOT exist on disk yet
                    ("webKeyFile", str(key_f)),    # does NOT exist on disk yet
                    ("webDomain", "panel-custom.example.com"),
                ],
            )
            con.commit()
            con.close()
            creds_p.write_text("URL=https://old.example.com:2053/old/\n", encoding="utf-8")

            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:24218"), bot_env={})
            self.assertEqual(xui_mod._local_panel_url_from_db(str(db_p)), "http://127.0.0.1:24218/panel")
            self.assertEqual(
                m._read_panel_url_from_creds(str(creds_p), str(db_p)),
                "http://panel-custom.example.com:24218/panel/",
            )

            # Once both files exist on disk -> https:// (still honoring webDomain!)
            cert_f.write_text("CERT\n", encoding="utf-8")
            key_f.write_text("KEY\n", encoding="utf-8")
            self.assertEqual(xui_mod._local_panel_url_from_db(str(db_p)), "https://127.0.0.1:24218/panel")
            self.assertEqual(
                m._read_panel_url_from_creds(str(creds_p), str(db_p)),
                "https://panel-custom.example.com:24218/panel/",
            )

            # R4-XE-13: absent subCertFile/subKeyFile rows (x-ui setting -reset) in Pro -> http://
            cli = {"subId": "sub-abc", "enable": True}
            pro_cfg = {"mode": "pro", "domain": "vpn.example.com", "sub_port": 37763, "sub_path": "/subp/"}
            self.assertEqual(
                methods_mod._subscription_url_for_client(cli, cfg=pro_cfg, settings={"subPort": "37763", "subPath": "/subp/"}),
                "http://vpn.example.com:37763/subp/sub-abc",
            )
            # Existing subCertFile + subKeyFile -> https://
            self.assertEqual(
                methods_mod._subscription_url_for_client(
                    cli,
                    cfg=pro_cfg,
                    settings={
                        "subPort": "37763",
                        "subPath": "/subp/",
                        "subCertFile": str(cert_f),
                        "subKeyFile": str(key_f),
                    },
                ),
                "https://vpn.example.com:37763/subp/sub-abc",
            )

            # R4-XE-14: _set_xui_panel_creds falls back to xui_bin when xuilogin rejects prior spaced/UTF-8 password
            calls: list[list[str]] = []
            orig_run_exec = methods_mod._run_exec
            orig_ki = methods_mod._keyinstall_script

            async def _fake_exec(cmd, *, timeout=30.0, stdin_data=None, env=None):
                calls.append(list(cmd))
                if cmd and cmd[0] == "/fake/x-ui":
                    return 0, "ok", ""
                return 1, "", "keyinstall.py: xuilogin: ValueError"

            methods_mod._run_exec = _fake_exec
            methods_mod._keyinstall_script = lambda: "/fake/keyinstall.py"
            try:
                rc, _out, _err = asyncio.run(
                    methods_mod._set_xui_panel_creds(
                        "admin",
                        "привет мир 🔑",
                        db_path=str(db_p),
                        xui_bin="/fake/x-ui",
                    )
                )
            finally:
                methods_mod._run_exec = orig_run_exec
                methods_mod._keyinstall_script = orig_ki
                sdb.close()
            self.assertEqual(rc, 0)
            self.assertEqual(calls[-1], ["/fake/x-ui", "setting", "-username", "admin", "-password", "привет мир 🔑"])

    def test_r4_bw01_bw02_bw10_bw12_bot_watchers_invite_clamping_and_siteurl(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, admin_mod, webapp_mod, _real_rpc = _load_control_plane_modules()
        site_mod = importlib.import_module("handlers.site")

        # ── R4-BW-01: url1 -> url2 switch with failing set_chat_menu_button obeys backoff and NEVER spams ──
        orig_state = (
            webapp_mod._applied_url,
            set(webapp_mod._applied_admins),
            webapp_mod._last_attempted_url,
            dict(webapp_mod._admin_fail_counts),
            dict(webapp_mod._admin_next_retry),
            set(common.CONFIG.admin_ids),
            webapp_mod._fetch_current_url,
            webapp_mod.refresh_admins,
            webapp_mod._mtimes,
            webapp_mod.asyncio.sleep,
            webapp_mod.time.monotonic,
            webapp_mod._wants_event,
        )
        try:
            fake_clock = [2000.0]
            menu_calls = []
            notify_msgs = []
            fail_menu = [True]

            class _FlakyBot:
                async def set_chat_menu_button(self, chat_id: int, menu_button) -> None:
                    menu_calls.append((fake_clock[0], chat_id, getattr(getattr(menu_button, "web_app", None), "url", "")))
                    if fail_menu[0]:
                        raise RuntimeError("Bad Request: chat not found")

                async def send_message(self, chat_id: int, text: str, **_kw) -> None:
                    notify_msgs.append((fake_clock[0], chat_id, text))

            # Start already synced on url1, then switch to url2 and run 4 ticks inside 60s, then succeed at +65s
            tick_plan = [
                (2000.0, ("https://url2.example/app/", "quick"), True),   # attempt 1 -> fails (retry @2060)
                (2015.0, ("https://url2.example/app/", "quick"), True),   # backed off -> 0 calls
                (2030.0, ("https://url2.example/app/", "quick"), True),   # backed off -> 0 calls
                (2045.0, ("https://url2.example/app/", "quick"), True),   # backed off -> 0 calls
                (2065.0, ("https://url2.example/app/", "quick"), False),  # retry due -> succeeds -> notify ONCE!
                (2095.0, ("https://url2.example/app/", "quick"), False),  # already synced -> 0 calls, 0 msgs
            ]
            ti = [0]

            async def _fake_sleep(_s: float) -> None:
                if ti[0] >= len(tick_plan):
                    raise asyncio.CancelledError()
                ts, _u, should_fail = tick_plan[ti[0]]
                fake_clock[0] = ts
                fail_menu[0] = should_fail
                ti[0] += 1

            async def _fake_fetch():
                return tick_plan[ti[0] - 1][1]

            async def _noop_refresh(**_kw) -> None:
                return None

            webapp_mod._applied_url = "https://url1.example/app/"
            webapp_mod._applied_admins = {100001}
            webapp_mod._last_attempted_url = "https://url1.example/app/"
            webapp_mod.reset_menu_button_backoff()
            common.CONFIG.admin_ids = {100001}
            webapp_mod._fetch_current_url = _fake_fetch
            webapp_mod.refresh_admins = _noop_refresh
            webapp_mod._mtimes = lambda: (None, None)
            webapp_mod.asyncio.sleep = _fake_sleep
            webapp_mod.time.monotonic = lambda: fake_clock[0]
            webapp_mod._wants_event = lambda _tg, _ev: True

            asyncio.run(webapp_mod.tunnel_watcher(_FlakyBot()))
            self.assertEqual([t for t, _, _ in menu_calls], [2000.0, 2065.0])
            self.assertEqual(len(notify_msgs), 1)
            self.assertEqual(notify_msgs[0][0], 2065.0)
        finally:
            (
                webapp_mod._applied_url,
                webapp_mod._applied_admins,
                webapp_mod._last_attempted_url,
                webapp_mod._admin_fail_counts,
                webapp_mod._admin_next_retry,
                common.CONFIG.admin_ids,
                webapp_mod._fetch_current_url,
                webapp_mod.refresh_admins,
                webapp_mod._mtimes,
                webapp_mod.asyncio.sleep,
                webapp_mod.time.monotonic,
                webapp_mod._wants_event,
            ) = orig_state

        # ── R4-BW-02: /invite and admin.invite validate 1 <= tg_id <= 9223372036854775807 ──
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:2053"), bot_env={})
            for bad_id in (0, -5, "0", "000", "0123", True, 9223372036854775808, "999999999999999999999999999999", "abc", None):
                with self.assertRaises(methods_mod.MethodError) as e_ctx:
                    asyncio.run(m.admin_invite({"tg_id": bad_id}, {"tg_id": "1"}))
                self.assertEqual(e_ctx.exception.code, 400, msg=f"admin.invite must reject {bad_id!r}")
            ok1 = asyncio.run(m.admin_invite({"tg_id": 1}, {"tg_id": "1"}))
            ok_max = asyncio.run(m.admin_invite({"tg_id": "9223372036854775807"}, {"tg_id": "1"}))
            self.assertTrue(ok1["ok"] and ok_max["ok"])
            sdb.close()

        bot_invite_replies: list[str] = []
        bot_rpc_calls: list[tuple[str, dict]] = []

        class _InviteMsg:
            from_user = types.SimpleNamespace(id=777)

            async def answer(self, text, **_kw):
                bot_invite_replies.append(text)

        class _InviteRpc:
            async def call(self, method, params):
                bot_rpc_calls.append((method, params))
                return {"ok": True}

        orig_admins = set(common.CONFIG.admin_ids)
        orig_admin_rpc = admin_mod.get_rpc
        common.CONFIG.admin_ids = {777}
        admin_mod.get_rpc = lambda: _InviteRpc()
        try:
            for bad_arg in ("0", "-1", "000", "9223372036854775808", "999999999999999999999999999999"):
                asyncio.run(admin_mod.cmd_invite(_InviteMsg(), types.SimpleNamespace(args=bad_arg), None))
            self.assertEqual(bot_rpc_calls, [], "bot /invite must reject out-of-range tg_id before RPC")
        finally:
            common.CONFIG.admin_ids = orig_admins
            admin_mod.get_rpc = orig_admin_rpc

        # ── R4-BW-10: HTML escape before safe length clamping (<= 4000, no torn entities) ──
        clamped = common.clamp_html_escaped("<" * 3500, 4000)
        self.assertLessEqual(len(clamped), 4000)
        self.assertTrue(clamped.endswith("&lt;…"), msg=f"unexpected tail: {clamped[-16:]!r}")
        self.assertEqual(clamped.count("&lt;"), (len(clamped) - 1) // 4)

        client_msgs: list[str] = []

        class _MsgCap:
            from_user = types.SimpleNamespace(id=777)

            async def answer(self, text, **_kw):
                client_msgs.append(text)

        orig_admins = set(common.CONFIG.admin_ids)
        orig_clients_rpc = clients.get_rpc
        orig_site_rpc = site_mod.get_rpc
        common.CONFIG.admin_ids = {777}
        clients.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result=[]))
        site_mod.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result={"items": [], "total": 0}))
        try:
            asyncio.run(clients.cmd_set_limit(_MsgCap(), types.SimpleNamespace(args=f"{'<' * 1200} 10")))
            asyncio.run(clients.cmd_set_expiry(_MsgCap(), types.SimpleNamespace(args=f"{'a' * 4080} 30")))
            asyncio.run(site_mod.cmd_site(_MsgCap(), types.SimpleNamespace(args="<" * 1200)))
            asyncio.run(site_mod.cmd_site(_MsgCap(), types.SimpleNamespace(args="x" * 4080)))
        finally:
            common.CONFIG.admin_ids = orig_admins
            clients.get_rpc = orig_clients_rpc
            site_mod.get_rpc = orig_site_rpc
        self.assertEqual(len(client_msgs), 4)
        for msg_txt in client_msgs:
            self.assertLessEqual(len(msg_txt), 4000)
            self.assertEqual(msg_txt.count("<code>"), msg_txt.count("</code>"))

        # notify_watcher with 3500x '<' must clamp <= 4000 (not expand to 14,000!)
        with tempfile.TemporaryDirectory() as td:
            qpath = Path(td) / "notify.queue"
            qpath.write_text('{"event":"manual","message":"' + ("<" * 3500) + '"}\n', encoding="utf-8")
            delivered: list[str] = []

            class _CapBot:
                async def send_message(self, _cid, text, **_kw):
                    delivered.append(text)
                    raise asyncio.CancelledError()

            orig_nw = (webapp_mod.NOTIFY_QUEUE, webapp_mod.NOTIFY_POLL_SECONDS, webapp_mod.refresh_admins, set(common.CONFIG.admin_ids), webapp_mod._wants_event)
            webapp_mod.NOTIFY_QUEUE = str(qpath)
            webapp_mod.NOTIFY_POLL_SECONDS = 0.0
            webapp_mod.refresh_admins = lambda **_k: asyncio.sleep(0)
            webapp_mod._wants_event = lambda _t, _e: True
            common.CONFIG.admin_ids = {12345}
            try:
                try:
                    asyncio.run(webapp_mod.notify_watcher(_CapBot()))
                except asyncio.CancelledError:
                    pass
            finally:
                (webapp_mod.NOTIFY_QUEUE, webapp_mod.NOTIFY_POLL_SECONDS, webapp_mod.refresh_admins, common.CONFIG.admin_ids, webapp_mod._wants_event) = orig_nw
            self.assertEqual(len(delivered), 1)
            self.assertLessEqual(len(delivered[0]), 4000)
            self.assertTrue(delivered[0].endswith("&lt;…"))

        # ── R4-BW-12: /siteurl daemon outage must NOT claim "Another template job replaced this one" ──
        siteurl_edits: list[str] = []

        class _SentMsg:
            async def edit_text(self, text, **_kw):
                siteurl_edits.append(text)

        class _SiteUrlMsg:
            from_user = types.SimpleNamespace(id=777)

            async def answer(self, _text, **_kw):
                return _SentMsg()

        class _OutageSiteRpc:
            async def call(self, method, _params):
                if method == "site.template_apply":
                    return {"job": {"id": "job123", "state": "running"}}
                raise site_mod.RpcTransportError("daemon down")

        orig_admins = set(common.CONFIG.admin_ids)
        orig_site_rpc = site_mod.get_rpc
        orig_poll = site_mod.JOB_POLL_SECONDS
        orig_wait = site_mod.JOB_MAX_WAIT
        common.CONFIG.admin_ids = {777}
        site_mod.get_rpc = lambda: _OutageSiteRpc()
        site_mod.JOB_POLL_SECONDS = 0.0
        site_mod.JOB_MAX_WAIT = 0
        try:
            asyncio.run(site_mod.cmd_siteurl(_SiteUrlMsg(), types.SimpleNamespace(args="https://github.com/example/repo")))
        finally:
            common.CONFIG.admin_ids = orig_admins
            site_mod.get_rpc = orig_site_rpc
            site_mod.JOB_POLL_SECONDS = orig_poll
            site_mod.JOB_MAX_WAIT = orig_wait
        self.assertEqual(len(siteurl_edits), 1)
        self.assertNotIn("Another template job replaced this one", siteurl_edits[0])
        self.assertIn("Could not reach govlessctl", siteurl_edits[0])

    def test_r4_bw03_to_bw09_bw14_webapp_fixes_and_compiled_bundle(self) -> None:
        import json
        import shutil
        import subprocess

        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        app_jsx = (dist_dir / "app.jsx").read_text(encoding="utf-8")
        app_js = (dist_dir / "app.js").read_text(encoding="utf-8")
        style_css = (dist_dir / "style.css").read_text(encoding="utf-8")

        # R4-BW-03: #/site category grid uses minmax(0, 1fr) + minWidth: 0 + overflowWrap: "anywhere"
        self.assertIn('gridTemplateColumns:"minmax(0, 1fr) minmax(0, 1fr)"', app_jsx)
        self.assertIn('overflowWrap:"anywhere"', app_jsx)
        self.assertIn("minmax(0, 1fr) minmax(0, 1fr)", app_js)

        # R4-BW-04: SiteTemplateScreen unmount cleanup + persistent poll error surfacing
        self.assertIn("mountedRef.current = false; stopPoll();", app_jsx)
        self.assertIn("pollErrCountRef.current >= 3", app_jsx)
        self.assertIn("pollErrCountRef.current >= 3", app_js)

        # R4-BW-05: validity.badInput checked in AddClientSheet & EditFieldModal
        self.assertIn("validity.badInput", app_jsx)
        self.assertIn("validity.badInput", app_js)

        # R4-BW-06: Header title truncation + flexShrink:0 on buttons
        self.assertIn('minWidth:0,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",textAlign:"center"', app_jsx)

        # R4-BW-07: QRModal uses className="qr-svg"
        self.assertIn('className="qr-svg"', app_jsx)
        self.assertIn('"qr-svg"', app_js)

        # R4-BW-08: destructive busyRef guards + TG.BackButton dismisses top modal first
        self.assertIn("actionBusyRef", app_jsx)
        self.assertIn("restartBusyRef", app_jsx)
        self.assertIn("toggleBusyRef", app_jsx)
        self.assertIn("if (ModalBus.stack.length > 0)", app_jsx)
        self.assertIn("if (ModalBus.stack.length > 0)", app_js)

        # R4-BW-09: Pro Cloudflare Quick / Named label uses s.mode
        self.assertIn('${s.mode==="pro"?"Pro":"Lite"} · Cloudflare Quick', app_jsx)
        self.assertIn('${s.mode==="pro"?"Pro":"Lite"} · Named', app_jsx)
        self.assertNotIn('"Lite · Cloudflare Quick"', app_jsx)

        # R4-BW-14: style.css html[data-theme="light"] selector + system light media query + html.style.background
        self.assertIn('html[data-theme="light"]', style_css)
        self.assertIn('html[data-theme="dark"]', style_css)
        self.assertIn('html[data-theme="system"]', style_css)
        self.assertNotIn('[data-theme="light"] html', style_css)
        self.assertNotIn('[data-theme="dark"] html', style_css)
        self.assertIn("document.documentElement.style.background = T.bg", app_jsx)
        self.assertIn("document.documentElement.style.background = T.bg", app_js)

        # Node VM check: ModalBus.listeners notifies when modals open/dismiss (R4-BW-08)
        if shutil.which("node"):
            probe = f"""
            const fs = require("fs"), vm = require("vm");
            const dist = {json.dumps(str(dist_dir))};
            const ctx = vm.createContext({{
              console, setTimeout, clearTimeout, setInterval, clearInterval, URL, Date, Math, JSON, Error, TypeError, Set,
              window: {{
                location: {{ hash: "#/clients/123" }},
                history: {{ length: 2, back: () => {{ throw new Error("should not navigate back while modal open"); }} }},
                addEventListener: () => {{}}, removeEventListener: () => {{}},
              }},
              document: {{
                documentElement: {{ style: {{}}, setAttribute: () => {{}} }},
                body: {{ style: {{}} }},
                getElementById: () => ({{}}),
              }},
              localStorage: {{ getItem: () => null, setItem: () => {{}} }},
              navigator: {{}},
              fetch: async () => ({{ ok: true, status: 200, json: async () => ({{ result: {{}} }}) }}),
            }});
            ctx.self = ctx.window; ctx.globalThis = ctx;
            vm.runInContext(fs.readFileSync(dist + "/vendor/react.production.min.js", "utf8"), ctx);
            vm.runInContext(fs.readFileSync(dist + "/vendor/react-dom.production.min.js", "utf8"), ctx);
            ctx.React = ctx.window.React; ctx.ReactDOM = ctx.window.ReactDOM;
            const src = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
            vm.runInContext(src, ctx);
            const api = vm.runInContext("({{ ModalBus, openModal, dismissTopModal }})", ctx);
            const events = [];
            api.ModalBus.listeners.add((n) => events.push(n));
            let dismissed = false;
            api.openModal("QR_MODAL", () => {{ dismissed = true; }});
            if (api.ModalBus.stack.length !== 1 || events[0] !== 1) throw new Error("listener did not observe open");
            api.dismissTopModal();
            if (!dismissed || api.ModalBus.stack.length !== 0 || events[1] !== 0) throw new Error("dismissTopModal failed");
            """
            res = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=15)
            self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_r4_postreview_closures(self) -> None:
        """Close Wave-4 review findings S-1, N-2, Nit-1, Nit-2."""
        import asyncio
        import importlib.util
        import json
        import os
        import re
        import shlex
        import shutil
        import sqlite3
        import stat
        import subprocess
        import sys
        import tempfile
        import time

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()

        # ── [S-1] U26-SEC-02: O_NONBLOCK prevents FIFO hang in StateDB._fix_db_perms and Methods._notify ──
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / "state.db"
            sdb = state_mod.StateDB(str(db_p))
            sdb.close()

            wal_fifo = Path(str(db_p) + "-wal")
            if wal_fifo.exists() or wal_fifo.is_symlink():
                wal_fifo.unlink()
            os.mkfifo(str(wal_fifo), 0o600)
            os.chmod(str(wal_fifo), 0o600)

            t0 = time.monotonic()
            sdb._fix_db_perms()
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.0, f"StateDB._fix_db_perms hung on FIFO ({elapsed:.2f}s)")
            st_wal = os.lstat(str(wal_fifo))
            self.assertTrue(stat.S_ISFIFO(st_wal.st_mode))
            self.assertFalse(stat.S_ISREG(st_wal.st_mode))
            self.assertEqual(st_wal.st_mode & 0o777, 0o600)

            # Methods._notify on a planted FIFO (no reader) must return immediately (ENXIO) without blocking
            fifo_q = Path(td) / "notify.fifo"
            os.mkfifo(str(fifo_q), 0o600)
            os.chmod(str(fifo_q), 0o600)
            reg_q = Path(td) / "notify.queue"
            m = methods_mod.Methods(
                state=state_mod.StateDB(str(Path(td) / "s2.db")),
                xui=types.SimpleNamespace(url="http://127.0.0.1:2053"),
                bot_env={},
            )
            orig_nq = methods_mod.NOTIFY_QUEUE
            try:
                methods_mod.NOTIFY_QUEUE = str(fifo_q)
                t0 = time.monotonic()
                asyncio.run(m._notify("manual", "fifo test"))
                elapsed_q = time.monotonic() - t0
                self.assertLess(elapsed_q, 1.0, f"Methods._notify hung on FIFO ({elapsed_q:.2f}s)")
                st_q = os.lstat(str(fifo_q))
                self.assertTrue(stat.S_ISFIFO(st_q.st_mode))
                self.assertEqual(st_q.st_mode & 0o777, 0o600)

                # Regular notify queue file still works normally with O_NONBLOCK
                methods_mod.NOTIFY_QUEUE = str(reg_q)
                asyncio.run(m._notify("manual", "ok regular"))
                lines = reg_q.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 1)
                self.assertEqual(json.loads(lines[0])["message"], "ok regular")
            finally:
                methods_mod.NOTIFY_QUEUE = orig_nq
                m.state.close()

        # ── [N-2] R4-BW-05: live DOM validity.badInput overrides latched React 18 badInput state ──
        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        if shutil.which("node"):
            bad_input_probe = f"""
            const fs = require("fs"), vm = require("vm");
            const dist = {json.dumps(str(dist_dir))};
            const rpcCalls = [];
            const toasts = [];
            let stateStore = [], refStore = [], hookIdx = 0, refIdx = 0;
            const MockReact = {{
              createElement: (type, props, ...children) => ({{ type, props: props || {{}}, children: children.flat() }}),
              Fragment: "Fragment",
              useState: (init) => {{
                const i = hookIdx++;
                if (!(i in stateStore)) stateStore[i] = typeof init === "function" ? init() : init;
                return [stateStore[i], (v) => {{ stateStore[i] = typeof v === "function" ? v(stateStore[i]) : v; }}];
              }},
              useRef: (init) => {{
                const i = refIdx++;
                if (!(i in refStore)) refStore[i] = {{ current: init }};
                return refStore[i];
              }},
              useEffect: () => {{}},
            }};
            const ctx = vm.createContext({{
              console, setTimeout, clearTimeout, setInterval, clearInterval, URL, Date, Math, JSON, Error, TypeError, Set,
              Number, String, Boolean, Promise, Object, Array, RegExp, parseFloat, isNaN, isFinite,
              AbortController: function() {{ this.signal = {{}}; this.abort = () => {{}}; }},
              React: MockReact,
              ReactDOM: {{ createRoot: () => ({{ render: () => {{}} }}) }},
              window: {{
                React: MockReact,
                location: {{ hash: "#/clients" }},
                addEventListener: () => {{}}, removeEventListener: () => {{}},
                matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
              }},
              document: {{
                documentElement: {{ style: {{}}, setAttribute: () => {{}} }},
                body: {{ style: {{}} }},
                getElementById: () => ({{}}),
              }},
              localStorage: {{ getItem: () => null, setItem: () => {{}} }},
              navigator: {{}},
              fetch: async (_url, init) => {{
                const body = JSON.parse(init.body);
                rpcCalls.push(body);
                return {{ ok: true, status: 200, json: async () => ({{ result: {{ ok: true, uuid: "new-uuid" }} }}) }};
              }},
            }});
            ctx.self = ctx.window; ctx.globalThis = ctx;
            const src = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
            vm.runInContext(src, ctx);
            const api = vm.runInContext("({{ STR, DEFAULT_TOKENS, AddClientSheet, EditFieldModal, ToastBus }})", ctx);
            api.ToastBus.listeners.add((msg, kind) => toasts.push({{ msg, kind }}));

            const walk = (node, pred, acc = []) => {{
              if (!node || typeof node !== "object") return acc;
              if (pred(node)) acc.push(node);
              if (Array.isArray(node.children)) {{
                for (const c of node.children) walk(c, pred, acc);
              }}
              return acc;
            }};
            const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};

            (async () => {{
              const T = api.DEFAULT_TOKENS.D2;
              const L = api.STR.en;

              // 1) EditFieldModal (kind="limit"): latch badInput=true via onChange, then clear live DOM validity without onChange
              stateStore = []; refStore = [];
              const renderEdit = () => {{
                hookIdx = 0; refIdx = 0;
                return api.EditFieldModal({{
                  T, L, kind: "limit",
                  client: {{ uuid: "u1", name: "alice", traffic_limit: 50 * 1073741824 }},
                  onSave: () => {{}},
                }});
              }};
              let tree = renderEdit();
              let inp = walk(tree, n => n.type === "input")[0];
              const domInput = {{ value: "50", validity: {{ badInput: false }} }};
              inp.props.ref.current = domInput;

              // Simulate typing "50--" -> browser clears value to "" and sets validity.badInput = true
              domInput.value = "";
              domInput.validity.badInput = true;
              inp.props.onChange({{ target: domInput }});
              tree = renderEdit();
              let saveBtn = walk(tree, n => n.type === "button")[1];
              await saveBtn.props.onClick();
              assert(rpcCalls.length === 0, "EditFieldModal must block submit while DOM badInput=true");
              assert(toasts.length === 1 && toasts[0].msg.includes(L.bad_limit_gb), "expected bad_limit_gb toast: " + JSON.stringify(toasts));

              // Backspace back to empty: browser clears validity.badInput = false, React 18 suppresses onChange (state badInput stays true!)
              domInput.validity.badInput = false;
              tree = renderEdit();
              saveBtn = walk(tree, n => n.type === "button")[1];
              await saveBtn.props.onClick();
              assert(rpcCalls.length === 1 && rpcCalls[0].method === "client.update", "EditFieldModal must submit after DOM badInput clears: " + JSON.stringify(rpcCalls));
              assert(rpcCalls[0].params.fields.traffic_limit === 0, "cleared limit must save 0 (unlimited): " + JSON.stringify(rpcCalls[0]));

              // Fallback when ref.current is absent: badInput state=true must still block
              inp.props.ref.current = null;
              tree = renderEdit();
              saveBtn = walk(tree, n => n.type === "button")[1];
              await saveBtn.props.onClick();
              assert(rpcCalls.length === 1, "EditFieldModal fallback must block when ref is null and badInput state is true");

              // 2) AddClientSheet: both limitRef and expiryRef clear latched badInput without onChange
              rpcCalls.length = 0; toasts.length = 0; stateStore = []; refStore = [];
              const renderAdd = () => {{
                hookIdx = 0; refIdx = 0;
                return api.AddClientSheet({{ T, L, onDone: () => {{}} }});
              }};
              tree = renderAdd();
              let inputs = walk(tree, n => n.type === "input");
              const limDom = {{ value: "", validity: {{ badInput: false }} }};
              const expDom = {{ value: "", validity: {{ badInput: false }} }};
              inputs[0].props.onChange({{ target: {{ value: "bob" }} }});
              inputs[1].props.ref.current = limDom;
              inputs[2].props.ref.current = expDom;

              // Latch limitBadInput=true -> blocked
              limDom.validity.badInput = true;
              inputs[1].props.onChange({{ target: limDom }});
              tree = renderAdd();
              let createBtn = walk(tree, n => n.type === "button")[1];
              await createBtn.props.onClick();
              assert(rpcCalls.length === 0 && toasts.at(-1).msg.includes(L.bad_limit_gb), "AddClientSheet must block on live limit badInput");

              // Clear limit DOM badInput WITHOUT onChange, latch expiryBadInput=true -> blocked on expiry
              limDom.validity.badInput = false;
              expDom.validity.badInput = true;
              walk(tree, n => n.type === "input")[2].props.onChange({{ target: expDom }});
              tree = renderAdd();
              createBtn = walk(tree, n => n.type === "button")[1];
              await createBtn.props.onClick();
              assert(rpcCalls.length === 0 && toasts.at(-1).msg.includes(L.bad_expiry_date), "AddClientSheet must block on live expiry badInput");

              // Clear expiry DOM badInput WITHOUT onChange -> submit succeeds with unlimited/no expiry!
              expDom.validity.badInput = false;
              tree = renderAdd();
              createBtn = walk(tree, n => n.type === "button")[1];
              await createBtn.props.onClick();
              assert(rpcCalls.length === 1 && rpcCalls[0].method === "client.add", "AddClientSheet must succeed once DOM badInput clears");
              assert(rpcCalls[0].params.name === "bob" && !("traffic_limit" in rpcCalls[0].params) && !("expiry_ts" in rpcCalls[0].params), JSON.stringify(rpcCalls[0]));
            }})().catch(e => {{ console.error(e); process.exit(1); }});
            """
            nres = subprocess.run(["node", "-e", bad_input_probe], capture_output=True, text=True, timeout=15)
            self.assertEqual(nres.returncode, 0, msg=nres.stderr)

        # ── [Nit-1] R4-XE-14: RE_LOGIN uses \Z so trailing newline is rejected ──
        ki_spec = importlib.util.spec_from_file_location("ki_postreview", ROOT / "lib" / "keyinstall.py")
        assert ki_spec and ki_spec.loader
        ki_mod = importlib.util.module_from_spec(ki_spec)
        ki_spec.loader.exec_module(ki_mod)
        self.assertIsNone(ki_mod.RE_LOGIN.match("admin\n"))
        self.assertIsNone(ki_mod.RE_LOGIN.match("pass\n"))
        self.assertIsNotNone(ki_mod.RE_LOGIN.match("adm 1"))
        self.assertIsNotNone(ki_mod.RE_LOGIN.match(" lead привет 🔑 "))
        with tempfile.TemporaryDirectory() as td:
            db_l = Path(td) / "x-ui.db"
            con = sqlite3.connect(str(db_l))
            con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
            con.execute("INSERT INTO users VALUES(1, 'admin', 'old')")
            con.commit()
            con.close()
            with self.assertRaises(ValueError):
                ki_mod.set_panel_login(str(db_l), "admin\n", "validpass")
            with self.assertRaises(ValueError):
                ki_mod.set_panel_login(str(db_l), "admin", "validpass\n")

        # ── [Nit-2] R4-L01: install_phase_a.sh _apt_lock_held uses exit 42 & never treats rc=127 as held ──
        inst_sh = (ROOT / "phase-a" / "systemd" / "install" / "install_phase_a.sh").read_text(encoding="utf-8")
        self.assertIn("sys.exit(42)", inst_sh)
        self.assertIn("errno.EWOULDBLOCK", inst_sh)
        fn_match = re.search(r"(?ms)^_apt_lock_held\(\)\s*\{.*?^\}", inst_sh)
        self.assertIsNotNone(fn_match, "_apt_lock_held() not found in install_phase_a.sh")
        fn_body = fn_match.group(0)

        with tempfile.TemporaryDirectory() as td:
            lf = os.path.join(td, "dpkg.lock")
            Path(lf).write_bytes(b"")
            patched_fn = fn_body.replace(
                "/var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock",
                shlex.quote(lf),
            )

            # Real POSIX fcntl.lockf lock held -> returns 0 (HELD); released -> returns 1 (FREE)
            holder = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    (
                        "import fcntl, sys, time; f = open(sys.argv[1], 'r+b'); "
                        "fcntl.lockf(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); "
                        "print('LOCKED', flush=True); time.sleep(10)"
                    ),
                    lf,
                ],
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                assert holder.stdout and holder.stdout.readline().strip() == "LOCKED"
                r_held = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", patched_fn + "\n_apt_lock_held && echo HELD || echo FREE"],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(r_held.stdout.strip(), "HELD")
            finally:
                if holder.stdout:
                    holder.stdout.close()
                holder.terminate()
                holder.wait(timeout=5)

            r_free = subprocess.run(
                ["bash", "-euo", "pipefail", "-c", patched_fn + "\n_apt_lock_held && echo HELD || echo FREE"],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(r_free.stdout.strip(), "FREE")

            # Mocked python3 exiting 127 or 1 -> MUST return 1 (FREE), never stall 900s!
            fake_bin = os.path.join(td, "fbin")
            os.makedirs(fake_bin)
            py_stub = os.path.join(fake_bin, "python3")
            for rc_val in (127, 1):
                Path(py_stub).write_text(f"#!/bin/sh\nexit {rc_val}\n", encoding="utf-8")
                os.chmod(py_stub, 0o755)
                r_err = subprocess.run(
                    ["bash", "-euo", "pipefail", "-c", patched_fn + "\n_apt_lock_held && echo HELD || echo FREE"],
                    env=dict(os.environ, PATH=fake_bin + ":" + os.environ.get("PATH", "")),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(r_err.stdout.strip(), "FREE", msg=f"python3 rc={rc_val} must NOT be treated as lock held")


class Wave5PhaseARegressionTests(unittest.TestCase):
    """Regression tests for all 14 Wave-5 Slice-B Phase-A fixes."""

    def test_r5_ui01_d03_statedb_retains_wal_locks_and_rejects_journal_fifo(self) -> None:
        import errno
        import os
        import stat
        import subprocess
        import tempfile
        import time

        state_mod, *_ = _load_control_plane_modules()

        user_sh = (ROOT / "phase-a" / "systemd" / "install" / "install_govless_user.sh").read_text(encoding="utf-8")
        ipa_sh = (ROOT / "phase-a" / "systemd" / "install" / "install_phase_a.sh").read_text(encoding="utf-8")
        self.assertIn("2750", user_sh)
        self.assertIn("2750", ipa_sh)

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "state.db"
            old_umask = os.umask(0o022)
            try:
                sdb = state_mod.StateDB(str(db_path))
                try:
                    sdb.invite_admin("100001")
                    self.assertEqual(os.stat(db_path).st_mode & 0o777, 0o660)
                    wal_path = Path(str(db_path) + "-wal")
                    shm_path = Path(str(db_path) + "-shm")
                    self.assertTrue(wal_path.exists())
                    self.assertTrue(shm_path.exists())
                    self.assertEqual(os.stat(wal_path).st_mode & 0o777, 0o660)
                    self.assertEqual(os.stat(shm_path).st_mode & 0o777, 0o660)

                    # On Linux, assert /proc/locks retains SQLite's POSIX advisory lock for our PID.
                    if sys.platform.startswith("linux") and os.path.isfile("/proc/locks"):
                        my_pid = str(os.getpid())
                        locks_txt = Path("/proc/locks").read_text(encoding="utf-8", errors="replace")
                        pid_locks = [
                            ln for ln in locks_txt.splitlines()
                            if "POSIX" in ln and "ADVISORY" in ln and f" {my_pid} " in ln
                        ]
                        self.assertGreaterEqual(
                            len(pid_locks),
                            1,
                            msg=f"StateDB lost SQLite POSIX advisory lock in /proc/locks:\n{locks_txt}",
                        )

                    # External sqlite3 WAL checkpoint(TRUNCATE) must NOT unlink -wal/-shm while StateDB is open.
                    subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            "import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); "
                            "c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall(); c.close()",
                            str(db_path),
                        ],
                        check=True,
                        timeout=10,
                    )
                    self.assertTrue(wal_path.exists(), "external checkpoint unlinked state.db-wal (DMS lock lost)")
                    self.assertTrue(shm_path.exists(), "external checkpoint unlinked state.db-shm (DMS lock lost)")

                    # Subsequent writes via the open StateDB must be immediately visible to external sqlite3.
                    sdb.invite_admin("100077")
                    ext_out = subprocess.check_output(
                        [
                            sys.executable,
                            "-c",
                            "import json, sqlite3, sys; c = sqlite3.connect(sys.argv[1]); "
                            "print(json.dumps([r[0] for r in c.execute('SELECT tg_id FROM govless_admins ORDER BY tg_id')])); "
                            "c.close()",
                            str(db_path),
                        ],
                        text=True,
                        timeout=10,
                    ).strip()
                    self.assertEqual(ext_out, '["100001", "100077"]')
                finally:
                    sdb.close()
            finally:
                os.umask(old_umask)

            # R5-D-03: state.db-journal FIFO must be rejected immediately (ELOOP) without hanging.
            jdb = Path(td) / "journal_test.db"
            jfifo = Path(str(jdb) + "-journal")
            os.mkfifo(str(jfifo), 0o600)
            os.chmod(str(jfifo), 0o600)
            t0 = time.monotonic()
            with self.assertRaises(OSError) as err_ctx:
                state_mod.StateDB(str(jdb))
            self.assertEqual(err_ctx.exception.errno, errno.ELOOP)
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertTrue(stat.S_ISFIFO(os.lstat(str(jfifo)).st_mode))
            self.assertEqual(os.lstat(str(jfifo)).st_mode & 0o777, 0o600)

    def test_r5_s1_phase_a_all_curl_calls_pass_q_first(self) -> None:
        import re

        bad_calls: list[str] = []
        phase_a_dir = ROOT / "phase-a"
        for p in sorted(phase_a_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(ROOT).as_posix()
            if "/__pycache__/" in rel or "/webapp/dist/" in rel:
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for lineno, raw_line in enumerate(text.splitlines(), 1):
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                # Strip trailing inline shell/python comments conservatively
                code = re.split(r"(?:^|\s)#", raw_line, maxsplit=1)[0]
                for m in re.finditer(r"(?<![A-Za-z0-9_./-])curl\s+([^\n]+)", code):
                    rest = m.group(1).strip()
                    if not (rest.startswith("-q ") or rest == "-q" or rest.startswith("--disable ") or rest == "--disable"):
                        bad_calls.append(f"{rel}:{lineno}: {stripped}")
                for m in re.finditer(r'\[\s*["\']curl["\']\s*,\s*([^\]]+)\]', code):
                    rest = m.group(1).strip()
                    if not (rest.startswith('"-q"') or rest.startswith("'-q'") or rest.startswith('"--disable"') or rest.startswith("'--disable'")):
                        bad_calls.append(f"{rel}:{lineno}: {stripped}")
        self.assertEqual(bad_calls, [], msg="Found curl calls without -q as first arg:\n" + "\n".join(bad_calls))

    def test_r5_d01_site_current_rejects_symlinks_and_nonblocking_fifo(self) -> None:
        import os
        import tempfile
        import time

        _state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            secret = Path(td) / "root_secret"
            secret.write_text("SUPER_SECRET_ROOT_LINE=canary123\n", encoding="utf-8")
            os.chmod(secret, 0o600)

            webroot = Path(td) / "www"
            webroot.mkdir()
            orig_wr = methods_mod.SITE_WEBROOT
            methods_mod.SITE_WEBROOT = str(webroot)
            try:
                # Empty webroot -> __none__
                self.assertEqual(methods_mod._site_current(), {"id": "__none__", "source_url": ""})

                # Symlinks to root secret must NEVER leak contents
                os.symlink(str(secret), str(webroot / ".govless_template_id"))
                os.symlink(str(secret), str(webroot / ".govless_template_source"))
                os.symlink(str(secret), str(webroot / "index.html"))
                cur_sym = methods_mod._site_current()
                self.assertNotIn("canary123", str(cur_sym))
                self.assertEqual(cur_sym, {"id": "__unknown__", "source_url": ""})

                # FIFOs in webroot must NEVER hang
                for fn in (".govless_template_id", ".govless_template_source", "index.html"):
                    (webroot / fn).unlink()
                    os.mkfifo(str(webroot / fn), 0o600)
                t0 = time.monotonic()
                cur_fifo = methods_mod._site_current()
                self.assertLess(time.monotonic() - t0, 1.0, "_site_current hung on FIFO")
                self.assertEqual(cur_fifo, {"id": "__unknown__", "source_url": ""})

                # Regular files work normally
                for fn in (".govless_template_id", ".govless_template_source", "index.html"):
                    (webroot / fn).unlink()
                (webroot / "index.html").write_text("This server is configured and operating normally", encoding="utf-8")
                self.assertEqual(methods_mod._site_current(), {"id": "__stub__", "source_url": ""})

                (webroot / ".govless_template_id").write_text("tpl_123\n", encoding="utf-8")
                (webroot / ".govless_template_source").write_text("https://github.com/a/b\n", encoding="utf-8")
                self.assertEqual(
                    methods_mod._site_current(),
                    {"id": "tpl_123", "source_url": "https://github.com/a/b"},
                )
            finally:
                methods_mod.SITE_WEBROOT = orig_wr

    def test_r5_d02_auth_date_unicode_and_huge_digits_return_401_and_rate_limit(self) -> None:
        import asyncio
        import json
        import tempfile

        state_mod, *_ = _load_control_plane_modules()
        auth_mod = importlib.import_module("govlessctl.auth")
        bot_token = "123456:TEST_TOKEN"

        for malformed in (
            "hash=deadbeef&auth_date=\u00b2",
            "hash=deadbeef&auth_date=" + ("9" * 4500),
            "hash=deadbeef&auth_date=1234567890123456",
        ):
            with self.assertRaises(auth_mod.AuthError) as err_ctx:
                auth_mod.verify_webapp_init_data(malformed, bot_token)
            self.assertEqual(err_ctx.exception.code, 401)

        class _FakeResp:
            def __init__(self, status=200, payload=None, headers=None):
                self.status = status
                self.payload = payload
                self.headers = headers or {}

        fake_web = types.SimpleNamespace(
            middleware=lambda fn: fn,
            json_response=lambda payload, status=200, headers=None: _FakeResp(
                status=status, payload=payload, headers=headers
            ),
            Response=lambda **kw: _FakeResp(status=200),
            Application=dict,
            Request=object,
        )
        orig_web = getattr(sys.modules["aiohttp"], "web", None)
        sys.modules["aiohttp"].web = fake_web
        try:
            daemon_mod = importlib.reload(importlib.import_module("govlessctl.daemon"))
            daemon_mod._RL_BUCKETS.clear()
            with tempfile.TemporaryDirectory() as td:
                sdb = state_mod.StateDB(str(Path(td) / "state.db"))
                fake_app = {
                    "methods": types.SimpleNamespace(dispatch_table=lambda: {}),
                    "bot_env_cache": types.SimpleNamespace(get=lambda: {"BOT_TOKEN": bot_token, "ADMIN_IDS": "777"}),
                    "state": sdb,
                }

                class _Req:
                    def __init__(self, headers, body_bytes):
                        self.method = "POST"
                        self.path = "/rpc"
                        self.headers = headers
                        self._body = body_bytes
                        self.app = fake_app
                        self.transport = None
                        self.charset = "utf-8"

                    async def read(self):
                        return self._body

                for ip, bad_init in (
                    ("198.51.100.11", "hash=deadbeef&auth_date=\u00b2"),
                    ("198.51.100.12", "hash=deadbeef&auth_date=" + ("9" * 4500)),
                ):
                    raw = json.dumps(
                        {"jsonrpc": "2.0", "id": 1, "method": "system.status", "caller": "webapp", "initData": bad_init}
                    ).encode("utf-8")
                    statuses = []
                    for _ in range(65):
                        r = asyncio.run(
                            daemon_mod.rate_limit_mw(
                                _Req({"X-Real-IP": ip, "Content-Type": "application/json"}, raw),
                                daemon_mod.handle_rpc,
                            )
                        )
                        statuses.append(r.status)
                    self.assertEqual(statuses[:60], [401] * 60)
                    self.assertEqual(statuses[60:], [429] * 5)
                sdb.close()
        finally:
            if orig_web is not None:
                sys.modules["aiohttp"].web = orig_web

    def test_r5_d03_notify_nonblocking_off_event_loop_under_flock_contention(self) -> None:
        import asyncio
        import json
        import subprocess
        import tempfile
        import time

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            qpath = Path(td) / "notify.queue"
            qpath.write_text("", encoding="utf-8")
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="http://127.0.0.1:2053"), bot_env={})

            # Hold LOCK_SH in a separate child process (just like a govless-group reader).
            holder = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "import fcntl, sys; f = open(sys.argv[1], 'r'); "
                    "fcntl.flock(f.fileno(), fcntl.LOCK_SH); "
                    "print('LOCKED', flush=True); sys.stdin.read()",
                    str(qpath),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
            orig_nq = methods_mod.NOTIFY_QUEUE
            methods_mod.NOTIFY_QUEUE = str(qpath)
            try:
                assert holder.stdout and holder.stdin
                self.assertEqual(holder.stdout.readline().strip(), "LOCKED")

                async def _probe():
                    max_gap = 0.0
                    done = asyncio.Event()

                    async def _heartbeat():
                        nonlocal max_gap
                        prev = time.monotonic()
                        while not done.is_set():
                            await asyncio.sleep(0.01)
                            now = time.monotonic()
                            max_gap = max(max_gap, now - prev)
                            prev = now

                    hb = asyncio.create_task(_heartbeat())
                    t0 = time.monotonic()
                    await m._notify("manual", "contended event")
                    elapsed = time.monotonic() - t0
                    done.set()
                    await hb
                    return elapsed, max_gap

                elapsed, max_gap = asyncio.run(_probe())
                self.assertLess(elapsed, 1.5, f"_notify hung under LOCK_SH contention ({elapsed:.2f}s)")
                self.assertLess(max_gap, 0.08, f"_notify blocked event loop (max tick gap {max_gap:.3f}s)")

                # Release LOCK_SH -> normal write succeeds immediately.
                holder.stdin.close()
                holder.wait(timeout=5)
                asyncio.run(m._notify("manual", "delivered ok"))
                lines = qpath.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(lines), 1)
                self.assertEqual(json.loads(lines[0])["message"], "delivered ok")
            finally:
                methods_mod.NOTIFY_QUEUE = orig_nq
                if holder.poll() is None:
                    holder.kill()
                    holder.wait()
                if holder.stdout:
                    holder.stdout.close()
                if holder.stdin and not holder.stdin.closed:
                    holder.stdin.close()
                sdb.close()

    def test_r5_d04_ui02_deferred_restart_flush_failed_rpc_preserve_and_inbound_cancel(self) -> None:
        import asyncio
        import sqlite3
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            bdir = Path(td) / "backups"
            bdir.mkdir()
            bk_tgz = bdir / "govless-20261219T000001Z.tgz"
            bk_tgz.write_bytes(b"dummy")

            exec_calls: list[list[str]] = []

            async def _spy_exec(cmd, *, timeout=30.0, stdin_data=None, env=None):
                exec_calls.append(list(cmd))
                return 0, "", ""

            class _FakeRestoreProc:
                returncode = 0

                async def communicate(self):
                    return b"restored ok", b""

            toggle_seq: list[tuple[int, bool]] = []

            class _FakeXui:
                url = "http://127.0.0.1:2053"
                username = "adm"
                password = "old"
                creds = {"USERNAME": "adm", "PASSWORD": "old"}
                _logged_in_at = 1.0
                _creds_from_disk = False

                def _apply_creds(self, c):
                    self.creds.update(c)

                async def close(self):
                    pass

                async def toggle_inbound(self, ib_id: int, enable: bool):
                    toggle_seq.append((ib_id, enable))
                    return {"success": True}

                async def update_inbound_tls_version(self, *_a, **_kw):
                    raise xui_mod.XuiError(502, "simulated 3x-ui failure")

            m = methods_mod.Methods(state=sdb, xui=_FakeXui(), bot_env={})
            m._backup_dir = str(bdir)

            orig_exec = methods_mod._run_exec
            orig_act = methods_mod._systemctl_active
            orig_cfg = methods_mod._read_config_json
            orig_inb = methods_mod.read_inbounds_from_db
            orig_subp = asyncio.create_subprocess_exec
            orig_set_creds = methods_mod._set_xui_panel_creds
            orig_xui_bin = methods_mod._xui_real_binary
            methods_mod._run_exec = _spy_exec
            methods_mod._systemctl_active = lambda u: u == "nginx"
            try:
                # 1) SIGTERM flush: sticky restart_nginx survives coalesced _defer_xui_restart(restart_nginx=False)
                #    and flushes BOTH x-ui and nginx via systemctl --no-block restart.
                async def _s1():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    m._defer_xui_restart(5.0, restart_nginx=False)
                    await m.flush_pending_deferred_restarts()

                asyncio.run(_s1())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "--no-block", "restart", "nginx"], exec_calls)

                # 2) R5-UI-02: Pro Mini App backup.restore schedules deferred restart for BOTH x-ui and nginx.
                exec_calls.clear()
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test"}

                async def _fake_subproc(*_a, **_kw):
                    return _FakeRestoreProc()

                asyncio.create_subprocess_exec = _fake_subproc  # type: ignore[assignment]

                async def _s2():
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "webapp"})
                    res = await m.backup_restore(
                        {
                            "path": str(bk_tgz),
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": 1, "caller": "webapp"},
                    )
                    self.assertTrue(res["ok"] and res["restarting"])
                    self.assertTrue(m._deferred_xui_restart_nginx)
                    # Flush immediately to verify both services were queued
                    await m.flush_pending_deferred_restarts()

                asyncio.run(_s2())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "--no-block", "restart", "nginx"], exec_calls)

                # 3a) Failing tls.set in Lite mode (409) does NOT drop prior pending deferred x-ui restart!
                exec_calls.clear()
                methods_mod._read_config_json = lambda: {"mode": "lite"}

                async def _s3a():
                    task = m._defer_xui_restart(0.08)
                    with self.assertRaises(methods_mod.MethodError) as err409:
                        await m.tls_set({"tls_version": "1.2"}, {"tg_id": 1, "caller": "webapp"})
                    self.assertEqual(err409.exception.code, 409)
                    assert task is not None
                    await task

                asyncio.run(_s3a())
                self.assertIn(["systemctl", "restart", "x-ui"], exec_calls)

                # 3b) Failing tls.set in Pro mode (502 XuiError) re-arms prior pending deferred restart!
                exec_calls.clear()
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test"}
                methods_mod.read_inbounds_from_db = lambda *_a, **_k: [
                    {
                        "id": 1,
                        "port": 443,
                        "protocol": "vless",
                        "enable": 1,
                        "settings_obj": {"clients": []},
                        "stream_obj": {"network": "tcp", "security": "tls", "tlsSettings": {"minVersion": "1.2", "maxVersion": "1.3"}},
                    }
                ]

                async def _s3b():
                    m._defer_xui_restart(0.08)
                    with self.assertRaises(methods_mod.MethodError) as err502:
                        await m.tls_set({"tls_version": "1.2"}, {"tg_id": 1, "caller": "webapp"})
                    self.assertEqual(err502.exception.code, 502)
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    await m.flush_pending_deferred_restarts()

                asyncio.run(_s3b())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)

                # 3c) Failing panel.creds_rotate re-arms prior pending deferred restart!
                exec_calls.clear()
                xui_db = Path(td) / "xui.db"
                con = sqlite3.connect(str(xui_db))
                con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
                con.execute("INSERT INTO users VALUES(1, 'adm', 'old')")
                con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
                con.commit()
                con.close()
                m._xui_db_path = str(xui_db)
                methods_mod._xui_real_binary = lambda: "/fake/x-ui"

                async def _fail_creds(*_a, **_kw):
                    return 1, "", "db busy"

                methods_mod._set_xui_panel_creds = _fail_creds

                async def _s3c():
                    m._defer_xui_restart(0.08)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.panel_creds_rotate({}, {"tg_id": 1, "caller": "webapp"})
                    with self.assertRaises(methods_mod.MethodError) as e500:
                        await m.panel_creds_rotate(
                            {"confirm": e412.exception.data["confirm"], "confirm_token": e412.exception.data["confirm_token"]},
                            {"tg_id": 1, "caller": "webapp"},
                        )
                    self.assertEqual(e500.exception.code, 500)
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    await m.flush_pending_deferred_restarts()

                asyncio.run(_s3c())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)

                # 4) inbound.toggle(1, True) cancels pending deferred inbound.toggle(1, False) -> no out-of-order disable!
                toggle_seq.clear()
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test"}
                orig_sleep = asyncio.sleep

                async def _s4():
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.inbound_toggle({"inbound_id": 1, "enable": False}, {"tg_id": 1, "caller": "webapp"})
                    dis = await m.inbound_toggle(
                        {
                            "inbound_id": 1,
                            "enable": False,
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": 1, "caller": "webapp"},
                    )
                    self.assertTrue(dis.get("deferred"))
                    self.assertIn(1, m._deferred_inbound_tasks)
                    en = await m.inbound_toggle({"inbound_id": 1, "enable": True}, {"tg_id": 1, "caller": "webapp"})
                    self.assertTrue(en["ok"])
                    self.assertNotIn(1, m._deferred_inbound_tasks)
                    await orig_sleep(0.05)

                asyncio.run(_s4())
                self.assertEqual(toggle_seq, [(1, True)])
            finally:
                methods_mod._run_exec = orig_exec
                methods_mod._systemctl_active = orig_act
                methods_mod._read_config_json = orig_cfg
                methods_mod.read_inbounds_from_db = orig_inb
                asyncio.create_subprocess_exec = orig_subp  # type: ignore[assignment]
                methods_mod._set_xui_panel_creds = orig_set_creds
                methods_mod._xui_real_binary = orig_xui_bin
                sdb.close()

    def test_r5_rev01_rev03_rev04_deferred_nginx_repair_restore_and_cert_renew(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            bdir = Path(td) / "backups"
            bdir.mkdir()
            bk_tgz = bdir / "govless-20261219T000002Z.tgz"
            bk_tgz.write_bytes(b"dummy")

            exec_calls: list[list[str]] = []
            fail_repair_timeout = {"on": False}

            async def _spy_exec(cmd, *, timeout=30.0, stdin_data=None, env=None):
                exec_calls.append(list(cmd))
                if fail_repair_timeout["on"] and any("repair_user_facing" in str(a) for a in cmd):
                    raise asyncio.TimeoutError()
                return 0, "ok", ""

            class _FakeXui:
                url = "http://127.0.0.1:2053"
                username = "adm"
                password = "old"
                creds = {"USERNAME": "adm", "PASSWORD": "old"}
                _logged_in_at = 1.0
                _creds_from_disk = False

                def _apply_creds(self, c):
                    self.creds.update(c)

                async def close(self):
                    pass

                async def restart_xray(self):
                    return {"success": True}

            m = methods_mod.Methods(state=sdb, xui=_FakeXui(), bot_env={})
            m._backup_dir = str(bdir)

            orig_exec = methods_mod._run_exec
            orig_act = methods_mod._systemctl_active
            orig_en = methods_mod._systemctl_enabled
            orig_link = methods_mod.NGINX_SITE_LINK
            orig_cfg = methods_mod._read_config_json
            orig_subp = asyncio.create_subprocess_exec
            orig_which = methods_mod.shutil.which

            methods_mod._run_exec = _spy_exec
            methods_mod._systemctl_active = lambda u: u == "nginx"
            methods_mod._systemctl_enabled = lambda _u: False
            methods_mod.NGINX_SITE_LINK = str(Path(td) / "no-govless-vhost-link")
            methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test"}
            methods_mod.shutil.which = lambda name: "/usr/bin/certbot" if name == "certbot" else orig_which(name)
            try:
                # 1) R5-REV-01a: repair_run (webapp) preserves sticky restart_nginx=True
                exec_calls.clear()

                async def _rev01_webapp():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    res = await m.repair_run({}, {"tg_id": 1, "caller": "webapp"})
                    self.assertTrue(res["ok"] and res["restarting"])
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    self.assertTrue(m._deferred_xui_restart_nginx)
                    self.assertFalse(m._deferred_xui_stop_nginx)
                    await m._cancel_deferred_xui_restart(include_inbounds=True)

                asyncio.run(_rev01_webapp())

                # 2) R5-REV-01b: repair_run (local) flushes superseded x-ui + nginx synchronously
                exec_calls.clear()

                async def _rev01_local_restart():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    res = await m.repair_run({}, {"tg_id": 1, "caller": "local"})
                    self.assertTrue(res["ok"])
                    self.assertFalse(m._has_pending_deferred_xui_restart())

                asyncio.run(_rev01_local_restart())
                self.assertIn(["systemctl", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "restart", "nginx"], exec_calls)

                # Also verify repair_run (local) flushes superseded stop_nginx=True synchronously
                exec_calls.clear()

                async def _rev01_local_stop():
                    m._defer_xui_restart(5.0, stop_nginx=True)
                    res = await m.repair_run({}, {"tg_id": 1, "caller": "local"})
                    self.assertTrue(res["ok"])
                    self.assertFalse(m._has_pending_deferred_xui_restart())

                asyncio.run(_rev01_local_stop())
                self.assertIn(["systemctl", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "stop", "nginx"], exec_calls)

                # 3) R5-REV-01c: repair_run timeout (504) re-arms prior deferred x-ui + nginx restart
                exec_calls.clear()
                fail_repair_timeout["on"] = True

                async def _rev01_timeout():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e504:
                        await m.repair_run({}, {"tg_id": 1, "caller": "webapp"})
                    self.assertEqual(e504.exception.code, 504)
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    self.assertTrue(m._deferred_xui_restart_nginx)
                    await m._cancel_deferred_xui_restart(include_inbounds=True)

                asyncio.run(_rev01_timeout())
                fail_repair_timeout["on"] = False

                # 4) R5-REV-01d: failing backup_restore (500) re-arms prior deferred x-ui + nginx restart
                class _FailRestoreProc:
                    returncode = 1

                    async def communicate(self):
                        return b"", b"corrupt archive"

                async def _spawn_fail(*_a, **_kw):
                    return _FailRestoreProc()

                asyncio.create_subprocess_exec = _spawn_fail  # type: ignore[assignment]

                async def _rev01_restore_fail():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "webapp"})
                    with self.assertRaises(methods_mod.MethodError) as e500:
                        await m.backup_restore(
                            {
                                "path": str(bk_tgz),
                                "confirm": e412.exception.data["confirm"],
                                "confirm_token": e412.exception.data["confirm_token"],
                            },
                            {"tg_id": 1, "caller": "webapp"},
                        )
                    self.assertEqual(e500.exception.code, 500)
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    self.assertTrue(m._deferred_xui_restart_nginx)
                    await m._cancel_deferred_xui_restart(include_inbounds=True)

                asyncio.run(_rev01_restore_fail())

                # 4b) R5-REV-01e: timed-out backup_restore (504) also re-arms prior deferred x-ui + nginx restart
                class _TimeoutRestoreProc:
                    returncode = None

                    async def communicate(self):
                        raise asyncio.TimeoutError()

                    def kill(self):
                        self.returncode = -9

                    async def wait(self):
                        return -9

                async def _spawn_timeout(*_a, **_kw):
                    return _TimeoutRestoreProc()

                asyncio.create_subprocess_exec = _spawn_timeout  # type: ignore[assignment]

                async def _rev01_restore_timeout():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "webapp"})
                    with self.assertRaises(methods_mod.MethodError) as e504:
                        await m.backup_restore(
                            {
                                "path": str(bk_tgz),
                                "confirm": e412.exception.data["confirm"],
                                "confirm_token": e412.exception.data["confirm_token"],
                            },
                            {"tg_id": 1, "caller": "webapp"},
                        )
                    self.assertEqual(e504.exception.code, 504)
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    self.assertTrue(m._deferred_xui_restart_nginx)
                    await m._cancel_deferred_xui_restart(include_inbounds=True)

                asyncio.run(_rev01_restore_timeout())

                # 5) R5-REV-03: cert_force_renew (webapp) with had_nginx=True uses graceful
                #    `reload nginx` synchronously (NEVER `restart nginx`) and preserves
                #    `_deferred_xui_restart_nginx is True` on return.
                exec_calls.clear()

                async def _rev03_cert_webapp():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.cert_force_renew(
                            {"domain_or_ip": "vpn.test", "force_even_if_fresh": True},
                            {"tg_id": "1", "caller": "webapp"},
                        )
                    res = await m.cert_force_renew(
                        {
                            "domain_or_ip": "vpn.test",
                            "force_even_if_fresh": True,
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": "1", "caller": "webapp"},
                    )
                    self.assertTrue(res["ok"] and res.get("restarting"))
                    self.assertTrue(m._has_pending_deferred_xui_restart())
                    self.assertTrue(m._deferred_xui_restart_nginx)
                    await m._cancel_deferred_xui_restart(include_inbounds=True)

                asyncio.run(_rev03_cert_webapp())
                self.assertIn(["systemctl", "reload", "nginx"], exec_calls)
                self.assertNotIn(["systemctl", "restart", "nginx"], exec_calls)

                # Non-webapp cert_force_renew with had_nginx=True still runs sync `restart nginx`
                exec_calls.clear()

                async def _rev03_cert_local():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.cert_force_renew(
                            {"domain_or_ip": "vpn.test", "force_even_if_fresh": True},
                            {"tg_id": "1", "caller": "local"},
                        )
                    res = await m.cert_force_renew(
                        {
                            "domain_or_ip": "vpn.test",
                            "force_even_if_fresh": True,
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": "1", "caller": "local"},
                    )
                    self.assertTrue(res["ok"])
                    self.assertFalse(m._has_pending_deferred_xui_restart())

                asyncio.run(_rev03_cert_local())
                self.assertIn(["systemctl", "restart", "nginx"], exec_calls)

                # 6) R5-REV-04: Pro -> Lite backup_restore schedules deferred `stop nginx`
                #    (both normal runner execution and SIGTERM --no-block flush), respects
                #    mutual exclusivity between restart_nginx and stop_nginx, and skips
                #    stop_nginx when nginx remains enabled (multi-site / KI).
                cfg_state = {"mode": "pro"}
                methods_mod._read_config_json = lambda: (
                    {"mode": "pro", "domain": "vpn.test"} if cfg_state["mode"] == "pro" else {"mode": "lite"}
                )

                class _ProToLiteProc:
                    returncode = 0

                    async def communicate(self):
                        cfg_state["mode"] = "lite"
                        return b"restored lite", b""

                async def _spawn_pro_to_lite(*_a, **_kw):
                    return _ProToLiteProc()

                asyncio.create_subprocess_exec = _spawn_pro_to_lite  # type: ignore[assignment]

                # 6a) Mutual exclusivity: latest explicit mode wins
                async def _rev04_mutex():
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    self.assertTrue(m._deferred_xui_restart_nginx and not m._deferred_xui_stop_nginx)
                    m._defer_xui_restart(5.0, stop_nginx=True)
                    self.assertTrue(m._deferred_xui_stop_nginx and not m._deferred_xui_restart_nginx)
                    m._defer_xui_restart(5.0)  # sticky stop_nginx survives default call
                    self.assertTrue(m._deferred_xui_stop_nginx and not m._deferred_xui_restart_nginx)
                    m._defer_xui_restart(5.0, restart_nginx=True)
                    self.assertTrue(m._deferred_xui_restart_nginx and not m._deferred_xui_stop_nginx)
                    await m._cancel_deferred_xui_restart(include_inbounds=True)

                asyncio.run(_rev04_mutex())

                # 6b) Pro -> Lite deferred runner executes `systemctl stop nginx`
                exec_calls.clear()
                cfg_state["mode"] = "pro"

                async def _rev04_runner():
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "webapp"})
                    res = await m.backup_restore(
                        {
                            "path": str(bk_tgz),
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": 1, "caller": "webapp"},
                    )
                    self.assertTrue(res["ok"] and res["restarting"])
                    self.assertTrue(m._deferred_xui_stop_nginx)
                    self.assertFalse(m._deferred_xui_restart_nginx)
                    # Replace with short-delay task preserving sticky stop_nginx to verify runner
                    task = m._defer_xui_restart(0.05)
                    assert task is not None
                    await task

                asyncio.run(_rev04_runner())
                self.assertIn(["systemctl", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "stop", "nginx"], exec_calls)
                self.assertNotIn(["systemctl", "restart", "nginx"], exec_calls)

                # 6c) Pro -> Lite SIGTERM flush executes `systemctl --no-block stop nginx`
                exec_calls.clear()
                cfg_state["mode"] = "pro"

                async def _rev04_sigterm():
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "webapp"})
                    res = await m.backup_restore(
                        {
                            "path": str(bk_tgz),
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": 1, "caller": "webapp"},
                    )
                    self.assertTrue(res["ok"] and res["restarting"])
                    self.assertTrue(m._deferred_xui_stop_nginx)
                    await m.flush_pending_deferred_restarts()

                asyncio.run(_rev04_sigterm())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "--no-block", "stop", "nginx"], exec_calls)
                self.assertNotIn(["systemctl", "--no-block", "restart", "nginx"], exec_calls)

                # 6d) Multi-site / enabled nginx is NOT stopped on Pro -> Lite restore
                exec_calls.clear()
                cfg_state["mode"] = "pro"
                methods_mod._systemctl_enabled = lambda u: u == "nginx"

                async def _rev04_multisite():
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.backup_restore({"path": str(bk_tgz)}, {"tg_id": 1, "caller": "webapp"})
                    res = await m.backup_restore(
                        {
                            "path": str(bk_tgz),
                            "confirm": e412.exception.data["confirm"],
                            "confirm_token": e412.exception.data["confirm_token"],
                        },
                        {"tg_id": 1, "caller": "webapp"},
                    )
                    self.assertTrue(res["ok"] and res["restarting"])
                    self.assertFalse(m._deferred_xui_stop_nginx)
                    self.assertFalse(m._deferred_xui_restart_nginx)
                    await m.flush_pending_deferred_restarts()

                asyncio.run(_rev04_multisite())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)
                self.assertNotIn(["systemctl", "--no-block", "stop", "nginx"], exec_calls)
            finally:
                methods_mod._run_exec = orig_exec
                methods_mod._systemctl_active = orig_act
                methods_mod._systemctl_enabled = orig_en
                methods_mod.NGINX_SITE_LINK = orig_link
                methods_mod._read_config_json = orig_cfg
                asyncio.create_subprocess_exec = orig_subp  # type: ignore[assignment]
                methods_mod.shutil.which = orig_which
                sdb.close()

    def test_r5_d05_cert_renew_lock_split_prelock_412_timeout_503_and_disconnect_guard(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        uid = "11111111-1111-1111-1111-111111111111"
        inbounds = [
            {
                "id": 1,
                "port": 443,
                "protocol": "vless",
                "enable": 1,
                "settings_obj": {
                    "clients": [
                        {"id": uid, "email": "alice", "enable": True, "totalGB": 10 * 1024**3, "expiryTime": 0}
                    ]
                },
                "stream_obj": {"network": "tcp", "security": "tls", "tlsSettings": {"minVersion": "1.2", "maxVersion": "1.3"}},
            }
        ]
        events: list[str] = []
        added_clients: list[str] = []

        class _SpyXui:
            url = "http://127.0.0.1:2053"
            _logged_in_at = 1.0

            async def add_client(self, _ib_id, client_obj):
                added_clients.append(client_obj["email"])
                events.append("client_add_done")
                return {"success": True}

            async def restart_xray(self):
                return {"success": True}

        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=_SpyXui(), bot_env={})

            orig_inb = methods_mod.read_inbounds_from_db
            orig_cfg = methods_mod._read_config_json
            orig_set = methods_mod.read_xui_settings_from_db
            orig_exec = methods_mod._run_exec
            orig_which = methods_mod.shutil.which
            orig_act = methods_mod._systemctl_active
            orig_notify = m._notify
            orig_timeout = methods_mod.XUI_WRITE_LOCK_TIMEOUT

            methods_mod.read_inbounds_from_db = lambda *_a, **_k: inbounds
            methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.example.com"}
            methods_mod.read_xui_settings_from_db = lambda *_a, **_k: {}
            methods_mod._systemctl_active = lambda _u: False
            m._notify = lambda *_a, **_k: asyncio.sleep(0)
            try:
                # 1) cert.force_renew runs ACME subprocess OUTSIDE _xui_write_lock so client.add finishes first!
                acme_started = asyncio.Event()

                async def _slow_acme(cmd, *, timeout=30.0, stdin_data=None, env=None):
                    if cmd and any(tok in str(cmd[0]) for tok in ("certbot", "acme.sh")):
                        events.append("acme_start")
                        acme_started.set()
                        await asyncio.sleep(0.12)
                        events.append("acme_end")
                    return 0, "", ""

                methods_mod._run_exec = _slow_acme
                methods_mod.shutil.which = lambda name: "/usr/bin/certbot" if name == "certbot" else orig_which(name)

                async def _s1():
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.cert_force_renew({"domain_or_ip": "vpn.example.com"}, {"tg_id": 1})
                    t_cert = asyncio.create_task(
                        m.cert_force_renew(
                            {
                                "domain_or_ip": "vpn.example.com",
                                "confirm": e412.exception.data["confirm"],
                                "confirm_token": e412.exception.data["confirm_token"],
                                "force_even_if_fresh": True,
                            },
                            {"tg_id": 1},
                        )
                    )
                    await asyncio.wait_for(acme_started.wait(), timeout=5.0)
                    await m.client_add({"name": "fast-user"}, {"tg_id": 1})
                    res = await t_cert
                    self.assertTrue(res["ok"])

                asyncio.run(_s1())
                self.assertEqual(events, ["acme_start", "client_add_done", "acme_end"])

                # 2) Pre-lock 412 checks return immediately even while _xui_write_lock is held!
                async def _s2():
                    async with m._get_xui_write_lock():
                        for coro in (
                            m.client_delete({"uuid": uid}, {"tg_id": 1}),
                            m.client_reset_traffic({"uuid": uid}, {"tg_id": 1}),
                            m.subscription_rotate({"uuid": uid}, {"tg_id": 1}),
                            m.inbound_toggle({"inbound_id": 1, "enable": False}, {"tg_id": 1}),
                            m.client_update(
                                {"uuid": uid, "fields": {"traffic_limit": 100 * 1024**3, "traffic_unit": "bytes"}},
                                {"tg_id": 1},
                            ),
                        ):
                            with self.assertRaises(methods_mod.MethodError) as e412:
                                await asyncio.wait_for(coro, timeout=0.2)
                            self.assertEqual(e412.exception.code, 412)

                asyncio.run(_s2())

                # 3) Bounded lock timeout -> clean 503 busy (lock remains healthy afterward)
                methods_mod.XUI_WRITE_LOCK_TIMEOUT = 0.05

                async def _s3():
                    async with m._get_xui_write_lock():
                        with self.assertRaises(methods_mod.MethodError) as e503:
                            await m.client_add({"name": "busy-user"}, {"tg_id": 1})
                        self.assertEqual(e503.exception.code, 503)
                    ok_res = await m.client_add({"name": "after-busy"}, {"tg_id": 1})
                    self.assertTrue(ok_res["uuid"])

                asyncio.run(_s3())

                # 4) Disconnected peer waiting on _xui_write_lock NEVER executes ghost mutation after release!
                methods_mod.XUI_WRITE_LOCK_TIMEOUT = 2.0
                added_clients.clear()

                async def _s4():
                    disconnected = {"val": False}

                    async def _ghost_req():
                        tok = methods_mod.set_current_request_disconnect_check(lambda: disconnected["val"])
                        try:
                            return await m.client_add({"name": "ghost1"}, {"tg_id": 1})
                        finally:
                            methods_mod.reset_current_request_disconnect_check(tok)

                    async with m._get_xui_write_lock():
                        task = asyncio.create_task(_ghost_req())
                        await asyncio.sleep(0.03)
                        disconnected["val"] = True  # client timed out & closed socket while waiting
                    with self.assertRaises(methods_mod.MethodError) as e499:
                        await task
                    self.assertEqual(e499.exception.code, 499)

                asyncio.run(_s4())
                self.assertEqual(added_clients, [], "disconnected caller must NEVER execute ghost client.add")
            finally:
                methods_mod.read_inbounds_from_db = orig_inb
                methods_mod._read_config_json = orig_cfg
                methods_mod.read_xui_settings_from_db = orig_set
                methods_mod._run_exec = orig_exec
                methods_mod.shutil.which = orig_which
                methods_mod._systemctl_active = orig_act
                m._notify = orig_notify
                methods_mod.XUI_WRITE_LOCK_TIMEOUT = orig_timeout
                sdb.close()

    def test_r5_xu01_read_panel_url_heals_cleared_webdomain_from_config_and_ca_san(self) -> None:
        import shutil
        import sqlite3
        import subprocess
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            db_p = Path(td) / "x-ui.db"
            creds_p = Path(td) / "creds"
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            cert_f = Path(td) / "fullchain.pem"
            key_f = Path(td) / "privkey.pem"
            cert_f.write_text("CERT\n", encoding="utf-8")
            key_f.write_text("KEY\n", encoding="utf-8")

            con = sqlite3.connect(str(db_p))
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [
                    ("webPort", "24218"),
                    ("webBasePath", "/panel/"),
                    ("webCertFile", str(cert_f)),
                    ("webKeyFile", str(key_f)),
                    ("webDomain", ""),  # cleared in 3X-UI Web UI!
                ],
            )
            con.commit()
            con.close()
            # Stale creds file still pinned to the deleted webDomain
            creds_p.write_text("URL=https://panel.custom.test:24218/panel/\nMODE=pro\n", encoding="utf-8")

            m = methods_mod.Methods(state=sdb, xui=types.SimpleNamespace(url="https://127.0.0.1:24218/panel"), bot_env={})
            orig_cfg = methods_mod._read_config_json
            try:
                # 1) Pro mode: heals back to config.json domain
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.example.com", "server_ip": "45.15.162.157"}
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds_p), str(db_p)),
                    "https://vpn.example.com:24218/panel/",
                )

                # 2) Lite mode (no custom CA cert): heals back to config.json server_ip
                methods_mod._read_config_json = lambda: {"mode": "lite", "server_ip": "45.15.162.157"}
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds_p), str(db_p)),
                    "https://45.15.162.157:24218/panel/",
                )

                # 3) Lite mode with a valid CA-signed cert SAN: prefers CA cert DNS SAN over raw IP
                openssl = shutil.which("openssl")
                if openssl:
                    ca_key = Path(td) / "ca.key"
                    ca_crt = Path(td) / "ca.crt"
                    leaf_csr = Path(td) / "leaf.csr"
                    ext_f = Path(td) / "leaf.ext"
                    ext_f.write_text("subjectAltName=DNS:panel-ca.example.com\n", encoding="utf-8")
                    subprocess.run(
                        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "30", "-subj", "/CN=TestCA"],
                        check=True,
                        capture_output=True,
                    )
                    subprocess.run(
                        [openssl, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key_f), "-out", str(leaf_csr), "-subj", "/CN=panel-ca.example.com"],
                        check=True,
                        capture_output=True,
                    )
                    subprocess.run(
                        [openssl, "x509", "-req", "-in", str(leaf_csr), "-CA", str(ca_crt), "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(cert_f), "-days", "30", "-extfile", str(ext_f)],
                        check=True,
                        capture_output=True,
                    )
                    self.assertEqual(
                        m._read_panel_url_from_creds(str(creds_p), str(db_p)),
                        "https://panel-ca.example.com:24218/panel/",
                    )

                # 4) Non-empty settings.webDomain still takes priority over config.json
                con = sqlite3.connect(str(db_p))
                con.execute("UPDATE settings SET value='active.custom.test' WHERE key='webDomain'")
                con.commit()
                con.close()
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.example.com"}
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds_p), str(db_p)),
                    "https://active.custom.test:24218/panel/",
                )
            finally:
                methods_mod._read_config_json = orig_cfg
                sdb.close()

    def test_r5_ui03_tunnel_watcher_start_race_url2_notify_and_url1_none_url1_recovery(self) -> None:
        import asyncio

        _state_mod, _xui_mod, _methods_mod, _admin_mod, webapp_mod, _real_rpc = _load_control_plane_modules()

        orig_state = (
            webapp_mod._applied_url,
            set(webapp_mod._applied_admins),
            webapp_mod._last_attempted_url,
            dict(webapp_mod._admin_fail_counts),
            dict(webapp_mod._admin_next_retry),
            set(common.CONFIG.admin_ids),
            webapp_mod._fetch_current_url,
            webapp_mod.refresh_admins,
            webapp_mod._mtimes,
            webapp_mod.asyncio.sleep,
            webapp_mod._wants_event,
        )
        try:
            url1 = "https://pro1.example/app/"
            url2 = "https://quick2.trycloudflare.com/"

            # ── Race A: /start runs during url1 -> url2 transition -> watcher MUST still send "Tunnel URL updated"! ──
            btn_calls: list[str | None] = []
            notifs: list[str] = []

            class _BotA:
                async def set_chat_menu_button(self, chat_id: int, menu_button) -> None:
                    btn_calls.append(getattr(getattr(menu_button, "web_app", None), "url", None))

                async def send_message(self, chat_id: int, text: str, **_kw) -> None:
                    notifs.append(text)

            cur_url_a: list = [(url2, "quick")]
            tick_a = [0]

            async def _sleep_a(_s: float) -> None:
                tick_a[0] += 1
                if tick_a[0] == 1:
                    # Simulate admin tapping /start BEFORE the watcher's first tick!
                    await webapp_mod.apply_menu_buttons_once(bot_a)
                else:
                    raise asyncio.CancelledError()

            async def _fetch_a():
                return cur_url_a[0]

            async def _noop_refresh(**_kw) -> None:
                return None

            bot_a = _BotA()
            webapp_mod._applied_url = url1
            webapp_mod._applied_admins = {100001}
            webapp_mod._last_attempted_url = url1
            webapp_mod.reset_menu_button_backoff()
            common.CONFIG.admin_ids = {100001}
            webapp_mod._fetch_current_url = _fetch_a
            webapp_mod.refresh_admins = _noop_refresh
            webapp_mod._mtimes = lambda: (None, None)
            webapp_mod.asyncio.sleep = _sleep_a
            webapp_mod._wants_event = lambda _tg, _ev: True

            asyncio.run(webapp_mod.tunnel_watcher(bot_a))
            self.assertEqual(btn_calls, [url2], "only /start should call set_chat_menu_button (no duplicate)")
            self.assertEqual(len(notifs), 1, "watcher MUST emit 'Tunnel URL updated' even when /start applied url2 first")
            self.assertIn("Tunnel URL updated", notifs[0])

            # ── Race B: url1 -> None (/start runs during None) -> url1 (mtimes unchanged) MUST re-apply url1! ──
            btn_calls_b: list[str | None] = []
            notifs_b: list[str] = []

            class _BotB:
                async def set_chat_menu_button(self, chat_id: int, menu_button) -> None:
                    btn_calls_b.append(getattr(getattr(menu_button, "web_app", None), "url", None))

                async def send_message(self, chat_id: int, text: str, **_kw) -> None:
                    notifs_b.append(text)

            cur_url_b: list = [None]
            tick_b = [0]

            async def _sleep_b(_s: float) -> None:
                tick_b[0] += 1
                if tick_b[0] == 1:
                    # /start runs while tunnel is None -> sets MenuButtonCommands
                    cur_url_b[0] = None
                    await webapp_mod.apply_menu_buttons_once(bot_b)
                    # Tunnel returns to url1 before watcher tick (mtimes unchanged)
                    cur_url_b[0] = (url1, "pro")
                else:
                    raise asyncio.CancelledError()

            async def _fetch_b():
                return cur_url_b[0]

            bot_b = _BotB()
            webapp_mod._applied_url = url1
            webapp_mod._applied_admins = {100001}
            webapp_mod._last_attempted_url = url1
            webapp_mod.reset_menu_button_backoff()
            webapp_mod._fetch_current_url = _fetch_b
            webapp_mod.asyncio.sleep = _sleep_b

            asyncio.run(webapp_mod.tunnel_watcher(bot_b))
            self.assertEqual(btn_calls_b, [None, url1], "watcher MUST restore url1 after /start applied None")
            self.assertEqual(webapp_mod._applied_url, url1)
        finally:
            (
                webapp_mod._applied_url,
                webapp_mod._applied_admins,
                webapp_mod._last_attempted_url,
                webapp_mod._admin_fail_counts,
                webapp_mod._admin_next_retry,
                common.CONFIG.admin_ids,
                webapp_mod._fetch_current_url,
                webapp_mod.refresh_admins,
                webapp_mod._mtimes,
                webapp_mod.asyncio.sleep,
                webapp_mod._wants_event,
            ) = orig_state

    def test_r5_ui04_ui05_ui06_ui07_webapp_qr_wrap_busyref_modal_a11y_and_backup_busyop(self) -> None:
        import json
        import shutil
        import subprocess

        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        app_jsx = (dist_dir / "app.jsx").read_text(encoding="utf-8")
        app_js = (dist_dir / "app.js").read_text(encoding="utf-8")

        # R5-UI-04: QRModal wraps cleanly on 320px viewports
        self.assertIn('display:"flex",flexWrap:"wrap",gap:8,marginTop:14', app_jsx)
        self.assertIn('flex:"1 1 120px"', app_jsx)
        self.assertIn('flexWrap: "wrap"', app_js)

        # R5-UI-06: ModalHost role="dialog" aria-modal="true", Escape/Tab handling, <form> in modals
        self.assertIn('role="dialog"', app_jsx)
        self.assertIn('aria-modal="true"', app_jsx)
        self.assertIn('e.key === "Escape"', app_jsx)
        self.assertIn('e.key === "Tab"', app_jsx)
        self.assertIn('role: "dialog"', app_js)
        self.assertIn('"aria-modal": "true"', app_js)

        # R5-UI-07: BackupScreenReal splits busy into busyOp ("create" | "restore" | null)
        self.assertIn('const [busyOp, setBusyOp] = useState(null);', app_jsx)
        self.assertIn('setBusyOp("create")', app_jsx)
        self.assertIn('setBusyOp("restore")', app_jsx)
        self.assertIn('busyOp==="create"?L.creating_backup:L.btn_create_backup', app_jsx)

        if not shutil.which("node"):
            self.skipTest("node not available")

        probe = f"""
        const fs = require("fs"), vm = require("vm");
        const dist = {json.dumps(str(dist_dir))};
        const rpcCalls = [];
        const keyListeners = [];
        let stateStore = [], refStore = [], effectQueue = [], hookIdx = 0, refIdx = 0;
        const MockReact = {{
          createElement: (type, props, ...children) => ({{ type, props: props || {{}}, children: children.flat() }}),
          Fragment: "Fragment",
          useState: (init) => {{
            const i = hookIdx++;
            if (!(i in stateStore)) stateStore[i] = typeof init === "function" ? init() : init;
            return [stateStore[i], (v) => {{ stateStore[i] = typeof v === "function" ? v(stateStore[i]) : v; }}];
          }},
          useRef: (init) => {{
            const i = refIdx++;
            if (!(i in refStore)) refStore[i] = {{ current: init }};
            return refStore[i];
          }},
          useEffect: (fn, _deps) => {{ effectQueue.push(fn); }},
        }};
        let activeEl = null;
        const ctx = vm.createContext({{
          console, setTimeout, clearTimeout, setInterval, clearInterval, URL, Date, Math, JSON, Error, TypeError, Set,
          Number, String, Boolean, Promise, Object, Array, RegExp, parseFloat, isNaN, isFinite,
          AbortController: function() {{ this.signal = {{}}; this.abort = () => {{}}; }},
          React: MockReact,
          ReactDOM: {{ createRoot: () => ({{ render: () => {{}} }}) }},
          window: {{
            React: MockReact,
            location: {{ hash: "#/clients" }},
            addEventListener: (ev, cb) => {{ if (ev === "keydown") keyListeners.push(cb); }},
            removeEventListener: (ev, cb) => {{
              if (ev === "keydown") {{
                const idx = keyListeners.indexOf(cb);
                if (idx >= 0) keyListeners.splice(idx, 1);
              }}
            }},
            matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
          }},
          document: {{
            get activeElement() {{ return activeEl; }},
            documentElement: {{ style: {{}}, setAttribute: () => {{}} }},
            body: {{ style: {{}} }},
            getElementById: () => ({{}}),
          }},
          localStorage: {{ getItem: () => null, setItem: () => {{}} }},
          navigator: {{}},
          fetch: async (_url, init) => {{
            const body = JSON.parse(init.body);
            rpcCalls.push(body);
            await new Promise(r => setTimeout(r, 20));
            return {{ ok: true, status: 200, json: async () => ({{ result: {{ ok: true, uuid: "new-u1" }} }}) }};
          }},
        }});
        ctx.self = ctx.window; ctx.globalThis = ctx;
        const src = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
        vm.runInContext(src, ctx);
        const api = vm.runInContext("({{ STR, DEFAULT_TOKENS, ModalBus, openModal, ModalHost, TypedConfirm, AddClientSheet, EditFieldModal, BackupScreenReal, AdminsScreenReal, RepairScreen }})", ctx);
        const walk = (node, pred, acc = []) => {{
          if (!node || typeof node !== "object") return acc;
          if (pred(node)) acc.push(node);
          if (Array.isArray(node.children)) for (const c of node.children) walk(c, pred, acc);
          return acc;
        }};
        const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};

        (async () => {{
          const T = api.DEFAULT_TOKENS.D2;
          const L = api.STR.en;

          // 1) R5-UI-05: AddClientSheet synchronous busyRef blocks rapid double-click (1 RPC, not 2!)
          stateStore = []; refStore = []; effectQueue = []; rpcCalls.length = 0;
          const renderAdd = () => {{ hookIdx = 0; refIdx = 0; return api.AddClientSheet({{ T, L, onDone: () => {{}} }}); }};
          let tree = renderAdd();
          const addForm = walk(tree, n => n.type === "form")[0];
          assert(addForm, "AddClientSheet must wrap inputs in <form>");
          walk(tree, n => n.type === "input")[0].props.onChange({{ target: {{ value: "alice" }} }});
          tree = renderAdd();
          const addBtns = walk(tree, n => n.type === "button");
          assert(addBtns[0].props.type === "button" && addBtns[1].props.type === "submit", "AddClientSheet button types");
          const p1 = addBtns[1].props.onClick({{ preventDefault: () => {{}} }});
          const p2 = addBtns[1].props.onClick({{ preventDefault: () => {{}} }});
          await Promise.all([p1, p2]);
          assert(rpcCalls.length === 1, "AddClientSheet double-click fired " + rpcCalls.length + " RPCs");

          // 2) R5-UI-05 + R5-UI-06: EditFieldModal double-click blocked & <form onSubmit> works
          stateStore = []; refStore = []; effectQueue = []; rpcCalls.length = 0;
          const renderEdit = () => {{ hookIdx = 0; refIdx = 0; return api.EditFieldModal({{ T, L, kind: "name", client: {{ uuid: "u1", name: "alice" }}, onSave: () => {{}} }}); }};
          tree = renderEdit();
          const editForm = walk(tree, n => n.type === "form")[0];
          assert(editForm, "EditFieldModal must wrap inputs in <form>");
          const ep1 = editForm.props.onSubmit({{ preventDefault: () => {{}} }});
          const ep2 = editForm.props.onSubmit({{ preventDefault: () => {{}} }});
          await Promise.all([ep1, ep2]);
          assert(rpcCalls.length === 1 && rpcCalls[0].method === "client.update", "EditFieldModal double-submit fired " + rpcCalls.length);

          // 3) R5-UI-06: TypedConfirm <form onSubmit> submits on Enter when phrase matches
          stateStore = []; refStore = []; effectQueue = [];
          let tcResolved = null;
          const renderTc = () => {{ hookIdx = 0; refIdx = 0; return api.TypedConfirm({{ T, L, expected: "DELETE a", description: "d", onResolve: v => {{ tcResolved = v; }} }}); }};
          tree = renderTc();
          walk(tree, n => n.type === "input")[0].props.onChange({{ target: {{ value: "DELETE a" }} }});
          tree = renderTc();
          const tcForm = walk(tree, n => n.type === "form")[0];
          assert(tcForm, "TypedConfirm must wrap in <form>");
          tcForm.props.onSubmit({{ preventDefault: () => {{}} }});
          assert(tcResolved === true, "TypedConfirm form submit must resolve true");

          // 4) R5-UI-06: ModalHost Escape dismisses top modal & Tab/Shift+Tab wraps inside top dialog
          stateStore = []; refStore = []; effectQueue = []; keyListeners.length = 0;
          let dismissed = false;
          api.ModalBus.stack.length = 0;
          api.openModal("BODY", () => {{ dismissed = true; }});
          hookIdx = 0; refIdx = 0;
          const hostTree = api.ModalHost();
          const dlgNode = walk(hostTree, n => n.props && n.props.role === "dialog")[0];
          assert(dlgNode && dlgNode.props["aria-modal"] === "true", "ModalHost must set role=dialog aria-modal=true");
          const focused = [];
          const bFirst = {{ disabled: false, getAttribute: () => null, focus: () => {{ activeEl = bFirst; focused.push("first"); }} }};
          const bLast = {{ disabled: false, getAttribute: () => null, focus: () => {{ activeEl = bLast; focused.push("last"); }} }};
          const fakeDlg = {{
            contains: (el) => el === bFirst || el === bLast || el === fakeDlg,
            querySelectorAll: () => [bFirst, bLast],
            focus: () => {{ activeEl = fakeDlg; }},
          }};
          dlgNode.props.ref.current = fakeDlg;
          for (const ef of effectQueue) ef();
          assert(activeEl === bFirst, "ModalHost must auto-focus first focusable node");
          activeEl = bLast;
          let tabPrevented = false;
          keyListeners[0]({{ key: "Tab", shiftKey: false, preventDefault: () => {{ tabPrevented = true; }} }});
          assert(tabPrevented && activeEl === bFirst, "Tab at last must wrap to first");
          let shiftTabPrevented = false;
          keyListeners[0]({{ key: "Tab", shiftKey: true, preventDefault: () => {{ shiftTabPrevented = true; }} }});
          assert(shiftTabPrevented && activeEl === bLast, "Shift+Tab at first must wrap to last");
          keyListeners[0]({{ key: "Escape", preventDefault: () => {{}} }});
          assert(dismissed && api.ModalBus.stack.length === 0, "Escape must dismiss top modal");

          // 5) R5-UI-07: BackupScreenReal busyOp="restore" keeps top button text at btn_create_backup while disabling it
          stateStore = [[{{ path: "/b/1.tgz", name: "1.tgz", size: 100, ts: 1767225600 }}], null, "restore", 0];
          refStore = []; effectQueue = [];
          hookIdx = 0; refIdx = 0;
          const bkTree = api.BackupScreenReal({{ T, L, themePref: "dark", onThemeClick: () => {{}}, navigate: () => {{}} }});
          const bkButtons = walk(bkTree, n => n.type === "button" && n.props && n.props.onClick);
          const createBtn = bkButtons.find(b => b.children.join("").includes(L.btn_create_backup) || b.children.join("").includes(L.creating_backup));
          assert(createBtn, "BackupScreenReal create button not found");
          assert(createBtn.props.disabled === true, "Create button must be disabled during restore");
          assert(createBtn.children.join("") === L.btn_create_backup, "Create button must NOT show creating_backup during restore: " + createBtn.children.join(""));
        }})().catch(e => {{ console.error(e); process.exit(1); }});
        """
        res = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, msg=res.stderr)


class Wave6PhaseARegressionTests(unittest.TestCase):
    """Wave-6 regression coverage for R6-D-01..05, R6-XE-01/02/04, R6-UI-01/02."""

    def test_r6_d01_non_ascii_hmac_compare_digest_auth_confirm_and_admin_claim(self) -> None:
        import asyncio
        import json
        import tempfile
        import time
        import urllib.parse

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        auth_mod = importlib.import_module("govlessctl.auth")
        bot_token = "123456:WAVE6_R6D01_TOKEN"
        now = int(time.time())

        # 1) verify_webapp_init_data rejects non-ASCII hash (raw UTF-8, URL-encoded, lone surrogate) with AuthError(401)
        for bad_init in (
            f"auth_date={now}&hash=привет",
            urllib.parse.urlencode({"auth_date": str(now), "hash": "привет"}),
            f"auth_date={now}&hash=\ud800",
            f"auth_date={now}&query_id=\ud800&hash=deadbeef",
        ):
            with self.assertRaises(auth_mod.AuthError) as ctx:
                auth_mod.verify_webapp_init_data(bad_init, bot_token)
            self.assertEqual(ctx.exception.code, 401)

        # 2) rate_limit_mw + handle_rpc return clean HTTP 401 (never 500) and enforce 60 req/min rate limit!
        class _FakeResp:
            def __init__(self, payload=None, status=200, text=None, headers=None):
                self.payload = payload
                self.status = status
                self.text = text
                self.headers = headers or {}

        fake_web = types.SimpleNamespace(
            middleware=lambda fn: fn,
            json_response=lambda data, status=200, headers=None: _FakeResp(data, status=status, headers=headers),
            Response=lambda **kw: _FakeResp(status=200),
            Application=dict,
            Request=object,
        )
        orig_web = getattr(sys.modules["aiohttp"], "web", None)
        sys.modules["aiohttp"].web = fake_web
        try:
            daemon_mod = importlib.reload(importlib.import_module("govlessctl.daemon"))
            daemon_mod._RL_BUCKETS.clear()
            daemon_mod._RL_BUCKETS_LOCAL.clear()
            with tempfile.TemporaryDirectory() as td:
                sdb = state_mod.StateDB(str(Path(td) / "state.db"))
                fake_app = {
                    "methods": types.SimpleNamespace(dispatch_table=lambda: {}),
                    "bot_env_cache": types.SimpleNamespace(get=lambda: {"BOT_TOKEN": bot_token, "ADMIN_IDS": "777"}),
                    "state": sdb,
                }

                class _Req:
                    def __init__(self, headers, body_bytes):
                        self.method = "POST"
                        self.path = "/rpc"
                        self.headers = headers
                        self._body = body_bytes
                        self.app = fake_app
                        self.transport = None
                        self.charset = "utf-8"

                    async def read(self):
                        return self._body

                raw_body = json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "system.status",
                        "caller": "webapp",
                        "initData": f"auth_date={now}&hash=привет",
                    }
                ).encode("utf-8")
                statuses = []
                for _ in range(65):
                    r = asyncio.run(
                        daemon_mod.rate_limit_mw(
                            _Req({"X-Real-IP": "198.51.100.77", "Content-Type": "application/json"}, raw_body),
                            daemon_mod.handle_rpc,
                        )
                    )
                    statuses.append(r.status)
                self.assertEqual(statuses[:60], [401] * 60)
                self.assertEqual(statuses[60:], [429] * 5)

                # 3) Cyrillic mistype in typed-confirm returns None cleanly (never TypeError) and preserves token
                sdb.store_pending_confirm("tok-r6", "DELETE", "ember-wolf", "DELETE ember-wolf", ttl=300)
                self.assertIsNone(
                    sdb.consume_pending_confirm(
                        "tok-r6",
                        "ВУДУЕУ ember-wolf",
                        expected_action="DELETE",
                        expected_target="ember-wolf",
                    )
                )
                self.assertIsNotNone(
                    sdb.consume_pending_confirm(
                        "tok-r6",
                        "DELETE ember-wolf",
                        expected_action="DELETE",
                        expected_target="ember-wolf",
                    )
                )

                # 4) Cyrillic admin.claim token rejected cleanly with False / MethodError(403), never TypeError/500
                self.assertFalse(sdb.admin_claim_atomic("секрет-кириллица", "ascii-claim-token", "100001"))
                self.assertFalse(sdb.is_admin_claimed())
                m = methods_mod.Methods(
                    state=sdb,
                    xui=types.SimpleNamespace(url="http://127.0.0.1:2053"),
                    bot_env={"ADMIN_CLAIM_TOKEN": "ascii-claim-token"},
                )
                with self.assertRaises(methods_mod.MethodError) as claim_err:
                    asyncio.run(m.admin_claim({"token": "секрет-кириллица", "tg_id": "100001"}, {"caller": "local"}))
                self.assertEqual(claim_err.exception.code, 403)
                self.assertFalse(sdb.is_admin_claimed())
                sdb.close()
        finally:
            if orig_web is not None:
                sys.modules["aiohttp"].web = orig_web

    def test_r6_d02_statedb_reopen_preserves_db_on_operational_error_and_quarantines_corrupt(self) -> None:
        import sqlite3
        import tempfile

        state_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "state.db"
            sdb = state_mod.StateDB(str(db_path))
            sdb.admin_claim_first_atomic("100001")
            sdb.invite_admin("100002", invited_by="100001")
            sdb.audit("100001", "test.event", "target")

            # 1) Transient SQLITE_BUSY / OperationalError MUST re-raise without quarantining or wiping state.db
            orig_connect = state_mod._connect
            try:
                def _busy_connect(_path):
                    raise sqlite3.OperationalError("database is locked")

                state_mod._connect = _busy_connect
                with self.assertRaises(sqlite3.OperationalError):
                    sdb.reopen()
                self.assertEqual(list(Path(td).glob("state.db.corrupt.*")), [])

                def _ro_connect(_path):
                    raise sqlite3.OperationalError("attempt to write a readonly database")

                state_mod._connect = _ro_connect
                with self.assertRaises(sqlite3.OperationalError):
                    sdb.reopen()
                self.assertEqual(list(Path(td).glob("state.db.corrupt.*")), [])
            finally:
                state_mod._connect = orig_connect

            # Healthy DB still intact with all admins and claim preserved
            sdb.reopen()
            self.assertTrue(sdb.is_admin_claimed())
            self.assertEqual(sdb.get_admin_ids(), ["100001", "100002"])

            # 2) Genuine file corruption MUST quarantine as .corrupt.<ts> and create a clean working DB
            sdb.close()
            db_path.write_bytes(b"NOT A SQLITE DATABASE HEADER" * 128)
            sdb.reopen()
            quarantined = list(Path(td).glob("state.db.corrupt.*"))
            self.assertTrue(quarantined, "genuine corrupt state.db must be quarantined")
            self.assertEqual(sdb.get_admin_ids(), [])
            self.assertFalse(sdb.is_admin_claimed())
            sdb.close()

    def test_r6_d03_backup_create_strips_ansi_on_error_path(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(
                state=sdb,
                xui=types.SimpleNamespace(url="http://127.0.0.1:2053"),
                bot_env={},
            )
            m._backup_dir = td
            orig_exec = methods_mod._run_exec
            try:
                async def _ansi_fail_stdout(_cmd, **_kw):
                    return (
                        1,
                        "\n  \x1b[1m\x1b[1;37m▸ Creating backup\x1b[0m\n  \x1b[0;31m✗\x1b[0m  tar failed\n",
                        "",
                    )

                methods_mod._run_exec = _ansi_fail_stdout
                with self.assertRaises(methods_mod.MethodError) as err1:
                    asyncio.run(m.backup_create({}, {"tg_id": 1}))
                self.assertEqual(err1.exception.code, 500)
                self.assertIn("tar failed", err1.exception.message)
                self.assertNotIn("\x1b", err1.exception.message)

                async def _ansi_fail_stderr(_cmd, **_kw):
                    return 1, "", "\x1b[0;31mpermission denied\x1b[0m\n"

                methods_mod._run_exec = _ansi_fail_stderr
                with self.assertRaises(methods_mod.MethodError) as err2:
                    asyncio.run(m.backup_create({}, {"tg_id": 1}))
                self.assertEqual(err2.exception.code, 500)
                self.assertIn("permission denied", err2.exception.message)
                self.assertNotIn("\x1b", err2.exception.message)
            finally:
                methods_mod._run_exec = orig_exec
                sdb.close()

    def test_r6_d04_rate_limit_mw_isolates_non_local_peercred_from_root_and_bot(self) -> None:
        import asyncio
        import socket

        _load_control_plane_modules()

        class _FakeResp:
            def __init__(self, payload=None, status=200, headers=None):
                self.payload = payload
                self.status = status
                self.headers = headers or {}

        fake_web = types.SimpleNamespace(
            middleware=lambda fn: fn,
            json_response=lambda data, status=200, headers=None: _FakeResp(data, status=status, headers=headers),
            Response=lambda **kw: _FakeResp(status=200),
            Application=dict,
            Request=object,
        )
        orig_web = getattr(sys.modules["aiohttp"], "web", None)
        sys.modules["aiohttp"].web = fake_web
        try:
            daemon_mod = importlib.reload(importlib.import_module("govlessctl.daemon"))
            daemon_mod._RL_BUCKETS.clear()
            daemon_mod._RL_BUCKETS_LOCAL.clear()

            www_sock = types.SimpleNamespace(family=socket.AF_UNIX, tag="www")
            root_sock = types.SimpleNamespace(family=socket.AF_UNIX, tag="root")
            err_sock = types.SimpleNamespace(family=socket.AF_UNIX, tag="err")

            def _fake_peercred(sock):
                if sock.tag == "www":
                    return (2001, 33, 33)  # www-data
                if sock.tag == "root":
                    return (2002, 0, 0)  # root
                raise OSError("SO_PEERCRED failed")

            class _Transport:
                def __init__(self, sock):
                    self._sock = sock

                def get_extra_info(self, key):
                    return self._sock if key == "socket" else None

            class _Req:
                def __init__(self, sock, body_bytes):
                    self.method = "POST"
                    self.path = "/rpc"
                    self.headers = {"Content-Type": "application/json"}
                    self._body = body_bytes
                    self.app = {}
                    self.transport = _Transport(sock)

                async def read(self):
                    return self._body

            async def _ok_h(_req):
                return _FakeResp(status=200)

            orig_pc = daemon_mod.get_peercred
            orig_allowed = daemon_mod._allowed_local_uids
            daemon_mod.get_peercred = _fake_peercred
            daemon_mod._allowed_local_uids = lambda: {0, 999}
            try:
                spoof_body = b'{"jsonrpc":"2.0","id":1,"method":"admin.list","caller":"local"}'
                www_statuses = []
                for _ in range(70):
                    r = asyncio.run(daemon_mod.rate_limit_mw(_Req(www_sock, spoof_body), _ok_h))
                    www_statuses.append(r.status)
                self.assertEqual(www_statuses[:60], [200] * 60)
                self.assertEqual(www_statuses[60:], [429] * 10)
                self.assertIn("webapp:unauth:peer:33", daemon_mod._RL_BUCKETS)
                self.assertEqual(len(daemon_mod._RL_BUCKETS_LOCAL.get("local", ())), 0)

                # root local caller is completely unaffected!
                root_resp = asyncio.run(daemon_mod.rate_limit_mw(_Req(root_sock, spoof_body), _ok_h))
                self.assertEqual(root_resp.status, 200)
                self.assertEqual(len(daemon_mod._RL_BUCKETS_LOCAL["local"]), 1)

                # OSError from get_peercred fails closed into isolated peer:unknown bucket
                err_resp = asyncio.run(daemon_mod.rate_limit_mw(_Req(err_sock, spoof_body), _ok_h))
                self.assertEqual(err_resp.status, 200)
                self.assertIn("webapp:unauth:peer:unknown", daemon_mod._RL_BUCKETS)
                self.assertEqual(len(daemon_mod._RL_BUCKETS_LOCAL["local"]), 1)
            finally:
                daemon_mod.get_peercred = orig_pc
                daemon_mod._allowed_local_uids = orig_allowed
        finally:
            if orig_web is not None:
                sys.modules["aiohttp"].web = orig_web

    def test_r6_d05_system_restart_preserves_deferred_nginx_lock_and_flush_symmetry(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(
                state=sdb,
                xui=types.SimpleNamespace(url="http://127.0.0.1:2053", _logged_in_at=0.0),
                bot_env={},
            )
            popen_cmds: list[list[str]] = []
            exec_calls: list[list[str]] = []

            orig_popen = methods_mod.subprocess.Popen
            orig_active = methods_mod._systemctl_active
            orig_elig = methods_mod._nginx_deferred_stop_eligible
            orig_exec = methods_mod._run_exec
            orig_timeout = methods_mod.XUI_WRITE_LOCK_TIMEOUT
            try:
                methods_mod.subprocess.Popen = lambda cmd, **_kw: popen_cmds.append(list(cmd))

                async def _fake_exec(cmd, **_kw):
                    exec_calls.append(list(cmd))
                    return 0, "", ""

                methods_mod._run_exec = _fake_exec

                # 1) Pre-lock 412 confirm check does not block on busy _xui_write_lock;
                #    confirmed call waits on lock and returns 503 when lock is held!
                methods_mod.XUI_WRITE_LOCK_TIMEOUT = 0.05

                async def _test_locking():
                    async with m._get_xui_write_lock():
                        with self.assertRaises(methods_mod.MethodError) as e412:
                            await m.system_restart({}, {"tg_id": 1})
                        self.assertEqual(e412.exception.code, 412)
                        tok = e412.exception.data["confirm_token"]
                        with self.assertRaises(methods_mod.MethodError) as e503:
                            await m.system_restart(
                                {"confirm": "RESTART", "confirm_token": tok},
                                {"tg_id": 1},
                            )
                        self.assertEqual(e503.exception.code, 503)

                asyncio.run(_test_locking())
                self.assertEqual(popen_cmds, [])

                # 2) Pending Pro->Pro deferred restart_nginx=True is flushed in system.restart command
                methods_mod.XUI_WRITE_LOCK_TIMEOUT = orig_timeout
                methods_mod._systemctl_active = lambda unit: unit == "nginx"
                methods_mod._nginx_deferred_stop_eligible = lambda: False

                async def _test_pro_restart():
                    m._defer_xui_restart(10.0, restart_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.system_restart({}, {"tg_id": 1})
                    tok = e412.exception.data["confirm_token"]
                    res = await m.system_restart({"confirm": "RESTART", "confirm_token": tok}, {"tg_id": 1})
                    self.assertTrue(res["ok"])
                    self.assertFalse(m._has_pending_deferred_xui_restart())

                asyncio.run(_test_pro_restart())
                self.assertEqual(len(popen_cmds), 1)
                cmd_pro = popen_cmds[-1][2]
                self.assertIn("systemctl restart nginx", cmd_pro)
                self.assertLess(
                    cmd_pro.index("systemctl restart nginx"),
                    cmd_pro.index("systemctl restart x-ui govlessctl govless-bot"),
                )

                # 3) Pending Pro->Lite deferred stop_nginx=True respects _nginx_deferred_stop_eligible()
                methods_mod._nginx_deferred_stop_eligible = lambda: True

                async def _test_lite_stop():
                    m._defer_xui_restart(10.0, stop_nginx=True)
                    with self.assertRaises(methods_mod.MethodError) as e412:
                        await m.system_restart({}, {"tg_id": 1})
                    tok = e412.exception.data["confirm_token"]
                    await m.system_restart({"confirm": "RESTART", "confirm_token": tok}, {"tg_id": 1})

                asyncio.run(_test_lite_stop())
                cmd_stop = popen_cmds[-1][2]
                self.assertIn("systemctl stop nginx", cmd_stop)
                self.assertLess(
                    cmd_stop.index("systemctl stop nginx"),
                    cmd_stop.index("systemctl restart x-ui govlessctl govless-bot"),
                )

                # 4) Symmetry: cancel_pending_deferred_restarts(flush=True) honors _nginx_deferred_stop_eligible()
                exec_calls.clear()
                methods_mod._nginx_deferred_stop_eligible = lambda: False

                async def _test_flush_ineligible():
                    m._defer_xui_restart(10.0, stop_nginx=True)
                    await m.cancel_pending_deferred_restarts(flush=True)

                asyncio.run(_test_flush_ineligible())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)
                self.assertNotIn(["systemctl", "--no-block", "stop", "nginx"], exec_calls)

                exec_calls.clear()
                methods_mod._nginx_deferred_stop_eligible = lambda: True

                async def _test_flush_eligible():
                    m._defer_xui_restart(10.0, stop_nginx=True)
                    await m.cancel_pending_deferred_restarts(flush=True)

                asyncio.run(_test_flush_eligible())
                self.assertIn(["systemctl", "--no-block", "restart", "x-ui"], exec_calls)
                self.assertIn(["systemctl", "--no-block", "stop", "nginx"], exec_calls)
            finally:
                methods_mod.subprocess.Popen = orig_popen
                methods_mod._systemctl_active = orig_active
                methods_mod._nginx_deferred_stop_eligible = orig_elig
                methods_mod._run_exec = orig_exec
                methods_mod.XUI_WRITE_LOCK_TIMEOUT = orig_timeout
                sdb.close()

    def test_r6_xe01_panel_creds_rotate_2fa_and_raw_sqlite_rollback(self) -> None:
        import asyncio
        import shutil
        import sqlite3
        import subprocess
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()

        def _make_bcrypt(pw: str) -> str:
            ht = shutil.which("htpasswd") or ("/usr/sbin/htpasswd" if Path("/usr/sbin/htpasswd").exists() else None)
            if ht:
                r = subprocess.run(
                    [ht, "-nbBi", "-C", "5", "u"],
                    input=pw.encode("utf-8"),
                    capture_output=True,
                    check=True,
                )
                return r.stdout.decode("ascii", "replace").strip().split(":", 1)[1]
            return pw

        orig_pass_real = "R4Pass123!"
        orig_hash = _make_bcrypt(orig_pass_real)

        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            xui_db = Path(td) / "x-ui.db"
            creds_f = Path(td) / "govless_credentials"

            def _reset_db(two_factor: str = "false") -> None:
                if xui_db.exists():
                    xui_db.unlink()
                con = sqlite3.connect(str(xui_db))
                con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT, login_epoch INTEGER)")
                con.execute("INSERT INTO users VALUES(1, 'r6cliadmin', ?, 7)", (orig_hash,))
                con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
                con.executemany(
                    "INSERT INTO settings VALUES(?, ?)",
                    [
                        ("secret", "orig-session-secret"),
                        ("twoFactorEnable", two_factor),
                    ],
                )
                con.commit()
                con.close()

            orig_exec = methods_mod._run_exec
            orig_sleep = asyncio.sleep
            orig_xui_bin = methods_mod._xui_real_binary
            orig_set_creds = methods_mod._set_xui_panel_creds

            async def _fake_set_creds(user: str, password: str, *, db_path: str, xui_bin=None):
                new_h = _make_bcrypt(password)
                con = sqlite3.connect(db_path)
                con.execute(
                    "UPDATE users SET username = ?, password = ?, login_epoch = login_epoch + 1 WHERE id = 1",
                    (user, new_h),
                )
                con.commit()
                con.close()
                return 0, "ok", ""

            async def _fake_exec(cmd, **_kw):
                return 0, "", ""

            async def _fast_sleep(_d):
                await orig_sleep(0)

            try:
                methods_mod._run_exec = _fake_exec
                methods_mod._xui_real_binary = lambda: "/usr/local/x-ui/x-ui"
                methods_mod._set_xui_panel_creds = _fake_set_creds
                asyncio.sleep = _fast_sleep

                # Case A: 2FA enabled (Bot/CLI caller) succeeds via DB bcrypt check + HTTP reachability without calling /login!
                _reset_db(two_factor="true")
                creds_f.write_text("USERNAME=r6cliadmin\nPASSWORD=\nURL=https://127.0.0.1:2053/\n", encoding="utf-8")
                login_called = []
                probe_called = []

                class _TwoFaXui:
                    url = "https://127.0.0.1:2053"
                    username = "r6cliadmin"
                    password = ""
                    creds = {"USERNAME": "r6cliadmin", "PASSWORD": ""}
                    _logged_in_at = 0.0
                    _creds_from_disk = False

                    def _apply_creds(self, c):
                        self.creds.update(c)
                        self.username = c.get("USERNAME", self.username)
                        self.password = c.get("PASSWORD", self.password)

                    async def close(self):
                        pass

                    async def _login(self):
                        login_called.append(True)
                        raise xui_mod.XuiError(401, "login failed: Invalid username or password or two-factor code.")

                    async def probe_reachable(self):
                        probe_called.append(True)

                m = methods_mod.Methods(state=sdb, xui=_TwoFaXui(), bot_env={})
                m._xui_db_path = str(xui_db)
                m._creds_path = str(creds_f)
                m._notify = lambda *_a, **_kw: orig_sleep(0)

                with self.assertRaises(methods_mod.MethodError) as e412:
                    asyncio.run(m.panel_creds_rotate({}, {"tg_id": 1, "caller": "local"}))
                tok = e412.exception.data["confirm_token"]
                res_2fa = asyncio.run(
                    m.panel_creds_rotate({"confirm": "ROTATE PANEL", "confirm_token": tok}, {"tg_id": 1, "caller": "local"})
                )
                self.assertTrue(res_2fa["ok"])
                self.assertEqual(login_called, [], "2FA panel rotation must not fail on TOTP-gated /login")
                self.assertTrue(probe_called, "2FA panel rotation must check panel HTTP reachability")
                con = sqlite3.connect(str(xui_db))
                db_u, db_h = con.execute("SELECT username, password FROM users WHERE id=1").fetchone()
                db_sec = con.execute("SELECT value FROM settings WHERE key='secret'").fetchone()[0]
                con.close()
                self.assertEqual(db_u, res_2fa["username"])
                self.assertTrue(xui_mod.verify_xui_password(res_2fa["password"], db_h))
                self.assertNotEqual(db_sec, "orig-session-secret")
                self.assertIn(f"PASSWORD={res_2fa['password']}", creds_f.read_text(encoding="utf-8"))

                # Case B: Rollback with EMPTY PASSWORD= restores EXACT raw SQLite (user, hash, epoch, secret) — no lockout!
                _reset_db(two_factor="false")
                creds_f.write_text("USERNAME=r6cliadmin\nPASSWORD=\nURL=https://127.0.0.1:2053/\n", encoding="utf-8")
                m.xui = _TwoFaXui()
                with self.assertRaises(methods_mod.MethodError) as e412_b:
                    asyncio.run(m.panel_creds_rotate({}, {"tg_id": 1, "caller": "local"}))
                tok_b = e412_b.exception.data["confirm_token"]
                with self.assertRaises(methods_mod.MethodError) as err_b:
                    asyncio.run(
                        m.panel_creds_rotate({"confirm": "ROTATE PANEL", "confirm_token": tok_b}, {"tg_id": 1, "caller": "local"})
                    )
                self.assertEqual(err_b.exception.code, 500)
                con = sqlite3.connect(str(xui_db))
                rb_u, rb_h, rb_ep = con.execute("SELECT username, password, login_epoch FROM users WHERE id=1").fetchone()
                rb_sec = con.execute("SELECT value FROM settings WHERE key='secret'").fetchone()[0]
                con.close()
                self.assertEqual((rb_u, rb_h, rb_ep, rb_sec), ("r6cliadmin", orig_hash, 7, "orig-session-secret"))

                # Case C: Rollback with STALE PASSWORD=OldStalePass123 preserves real DB password R4Pass123! (no clobber!)
                _reset_db(two_factor="false")
                creds_f.write_text("USERNAME=r6cliadmin\nPASSWORD=OldStalePass123\nURL=https://127.0.0.1:2053/\n", encoding="utf-8")
                m.xui = _TwoFaXui()
                with self.assertRaises(methods_mod.MethodError) as e412_c:
                    asyncio.run(m.panel_creds_rotate({}, {"tg_id": 1, "caller": "local"}))
                tok_c = e412_c.exception.data["confirm_token"]
                with self.assertRaises(methods_mod.MethodError) as err_c:
                    asyncio.run(
                        m.panel_creds_rotate({"confirm": "ROTATE PANEL", "confirm_token": tok_c}, {"tg_id": 1, "caller": "local"})
                    )
                self.assertEqual(err_c.exception.code, 500)
                con = sqlite3.connect(str(xui_db))
                rb_u2, rb_h2 = con.execute("SELECT username, password FROM users WHERE id=1").fetchone()
                con.close()
                self.assertEqual(rb_u2, "r6cliadmin")
                self.assertEqual(rb_h2, orig_hash)
                self.assertTrue(xui_mod.verify_xui_password(orig_pass_real, rb_h2))
                self.assertFalse(xui_mod.verify_xui_password("OldStalePass123", rb_h2))

                # Case D: 2FA panel rollback when HTTP reachability fails restores exact raw SQLite row & secret!
                _reset_db(two_factor="1")
                creds_f.write_text("USERNAME=r6cliadmin\nPASSWORD=\nURL=https://127.0.0.1:2053/\n", encoding="utf-8")

                class _Unreachable2FaXui(_TwoFaXui):
                    async def probe_reachable(self):
                        raise xui_mod.XuiError(503, "connection refused")

                m.xui = _Unreachable2FaXui()
                with self.assertRaises(methods_mod.MethodError) as e412_d:
                    asyncio.run(m.panel_creds_rotate({}, {"tg_id": 1, "caller": "local"}))
                tok_d = e412_d.exception.data["confirm_token"]
                with self.assertRaises(methods_mod.MethodError) as err_d:
                    asyncio.run(
                        m.panel_creds_rotate({"confirm": "ROTATE PANEL", "confirm_token": tok_d}, {"tg_id": 1, "caller": "local"})
                    )
                self.assertEqual(err_d.exception.code, 500)
                con = sqlite3.connect(str(xui_db))
                rb_u3, rb_h3, rb_ep3 = con.execute("SELECT username, password, login_epoch FROM users WHERE id=1").fetchone()
                rb_sec3 = con.execute("SELECT value FROM settings WHERE key='secret'").fetchone()[0]
                con.close()
                self.assertEqual((rb_u3, rb_h3, rb_ep3, rb_sec3), ("r6cliadmin", orig_hash, 7, "orig-session-secret"))
            finally:
                methods_mod._run_exec = orig_exec
                methods_mod._xui_real_binary = orig_xui_bin
                methods_mod._set_xui_panel_creds = orig_set_creds
                asyncio.sleep = orig_sleep
                sdb.close()

    def test_r6_xe02_post_setting_reset_compiled_defaults(self) -> None:
        import sqlite3
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            db_full = Path(td) / "x-ui-reset.db"
            con = sqlite3.connect(str(db_full))
            con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
            con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER)")
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            # Exact post `x-ui setting -reset` state: webPort/webBasePath/webCertFile/webKeyFile deleted!
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [("subPath", "/sub/"), ("subJsonPath", "/json/"), ("subClashPath", "/clash/")],
            )
            con.commit()
            con.close()

            self.assertTrue(xui_mod.is_full_xui_db(str(db_full)))
            self.assertEqual(xui_mod._local_panel_url_from_db(str(db_full)), "http://127.0.0.1:2053")

            # XuiClient switches to http://127.0.0.1:2053 instead of stale public HTTPS creds_url
            xc = xui_mod.XuiClient(creds={"URL": "https://govless.example.com:24218/secret/"})
            xc._db_path = str(db_full)
            xc._apply_creds({"URL": "https://govless.example.com:24218/secret/"})
            self.assertEqual(xc.url, "http://127.0.0.1:2053")

            creds_p = Path(td) / "creds"
            creds_p.write_text("URL=https://govless.example.com:24218/secret/\nMODE=pro\n", encoding="utf-8")
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            m = methods_mod.Methods(state=sdb, xui=xc, bot_env={})
            orig_cfg = methods_mod._read_config_json
            try:
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "govless.example.com", "server_ip": "83.141.86.225"}
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds_p), str(db_full)),
                    "http://govless.example.com:2053/",
                )
                methods_mod._read_config_json = lambda: {"mode": "lite", "server_ip": "83.141.86.225"}
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds_p), str(db_full)),
                    "http://83.141.86.225:2053/",
                )

                # Even an empty settings table in a full 3X-UI DB applies compiled defaults
                con = sqlite3.connect(str(db_full))
                con.execute("DELETE FROM settings")
                con.commit()
                con.close()
                self.assertEqual(xui_mod._local_panel_url_from_db(str(db_full)), "http://127.0.0.1:2053")
                self.assertEqual(
                    m._read_panel_url_from_creds(str(creds_p), str(db_full)),
                    "http://83.141.86.225:2053/",
                )

                # Partial mock DB (no users/inbounds tables and no webPort) still returns None
                db_partial = Path(td) / "partial.db"
                con2 = sqlite3.connect(str(db_partial))
                con2.execute("CREATE TABLE settings(key TEXT, value TEXT)")
                con2.execute("INSERT INTO settings VALUES('subPath', '/sub/')")
                con2.commit()
                con2.close()
                self.assertFalse(xui_mod.is_full_xui_db(str(db_partial)))
                self.assertIsNone(xui_mod._local_panel_url_from_db(str(db_partial)))
            finally:
                methods_mod._read_config_json = orig_cfg
                sdb.close()

    def test_r6_xe04_panel_domain_cert_san_skips_wildcards(self) -> None:
        import shutil
        import subprocess
        import tempfile

        openssl = shutil.which("openssl")
        if not openssl:
            self.skipTest("openssl not available")

        _state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            ca_key = Path(td) / "ca.key"
            ca_crt = Path(td) / "ca.crt"
            subprocess.run(
                [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "30", "-subj", "/CN=TestCA"],
                check=True,
                capture_output=True,
            )

            def _issue(name: str, san_line: str) -> tuple[str, str]:
                key_f = Path(td) / f"{name}.key"
                csr_f = Path(td) / f"{name}.csr"
                crt_f = Path(td) / f"{name}.crt"
                ext_f = Path(td) / f"{name}.ext"
                ext_f.write_text(f"subjectAltName={san_line}\n", encoding="utf-8")
                subprocess.run(
                    [openssl, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key_f), "-out", str(csr_f), "-subj", "/CN=panel.test"],
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [openssl, "x509", "-req", "-in", str(csr_f), "-CA", str(ca_crt), "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(crt_f), "-days", "30", "-extfile", str(ext_f)],
                    check=True,
                    capture_output=True,
                )
                return str(crt_f), str(key_f)

            # 1) Wildcard-only cert -> returns None (never emits https://*.wild-panel.example.org)
            w_crt, w_key = _issue("wild", "DNS:*.wild-panel.example.org")
            self.assertIsNone(methods_mod._panel_domain_cert_san(w_crt, w_key))

            # 2) Dual-SAN cert (wildcard first, apex second) -> skips wildcard and picks apex!
            d_crt, d_key = _issue("dual", "DNS:*.wild-panel.example.org,DNS:apex-panel.example.org")
            self.assertEqual(methods_mod._panel_domain_cert_san(d_crt, d_key), "apex-panel.example.org")

    def test_r6_ui01_ui02_webapp_double_tap_guards_and_modal_autofocus_opener_restore(self) -> None:
        import json
        import shutil
        import subprocess

        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        app_jsx = (dist_dir / "app.jsx").read_text(encoding="utf-8")
        app_js = (dist_dir / "app.js").read_text(encoding="utf-8")

        self.assertIn("const qrBusyRef = useRef(false);", app_jsx)
        self.assertIn("apply({restore:b.path}, b.name, L.site_restore_q)", app_jsx)
        self.assertIn("ModalBus.opener", app_jsx)
        self.assertIn("ModalBus.opener", app_js)
        self.assertIn("ModalBus.lastFocus", app_jsx)
        self.assertIn("ModalBus.lastFocus", app_js)

        if not shutil.which("node"):
            self.skipTest("node not available")

        probe = f"""
        const fs = require("fs"), vm = require("vm");
        const dist = {json.dumps(str(dist_dir))};
        const rpcCalls = [];
        let confirmCalls = 0;
        const confirmMsgs = [];
        let stateStore = [], refStore = [], effectQueue = [], hookIdx = 0, refIdx = 0;
        const MockReact = {{
          createElement: (type, props, ...children) => ({{ type, props: props || {{}}, children: children.flat() }}),
          Fragment: "Fragment",
          useState: (init) => {{
            const i = hookIdx++;
            if (!(i in stateStore)) stateStore[i] = typeof init === "function" ? init() : init;
            return [stateStore[i], (v) => {{ stateStore[i] = typeof v === "function" ? v(stateStore[i]) : v; }}];
          }},
          useRef: (init) => {{
            const i = refIdx++;
            if (!(i in refStore)) refStore[i] = {{ current: init }};
            return refStore[i];
          }},
          useEffect: (fn, _deps) => {{ effectQueue.push(fn); }},
        }};
        let activeEl = null;
        const docListeners = {{}};
        const bodyEl = {{ tagName: "BODY", focus: () => {{ activeEl = bodyEl; }} }};
        const ctx = vm.createContext({{
          console, setTimeout, clearTimeout, setInterval, clearInterval, URL, Date, Math, JSON, Error, TypeError, Set,
          Number, String, Boolean, Promise, Object, Array, RegExp, parseFloat, isNaN, isFinite,
          AbortController: function() {{ this.signal = {{}}; this.abort = () => {{}}; }},
          React: MockReact,
          ReactDOM: {{ createRoot: () => ({{ render: () => {{}} }}) }},
          window: {{
            React: MockReact,
            location: {{ hash: "#/site" }},
            addEventListener: () => {{}},
            removeEventListener: () => {{}},
            matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
            confirm: (msg) => {{ confirmCalls++; confirmMsgs.push(String(msg || "")); return true; }},
          }},
          document: {{
            get activeElement() {{ return activeEl; }},
            documentElement: {{ style: {{}}, setAttribute: () => {{}} }},
            body: bodyEl,
            getElementById: () => ({{}}),
            addEventListener: (ev, fn) => {{ (docListeners[ev] = docListeners[ev] || []).push(fn); }},
            removeEventListener: (ev, fn) => {{ if (docListeners[ev]) docListeners[ev] = docListeners[ev].filter(f => f !== fn); }},
          }},
          localStorage: {{ getItem: () => null, setItem: () => {{}} }},
          navigator: {{}},
          fetch: async (_url, init) => {{
            const body = JSON.parse(init.body);
            rpcCalls.push(body);
            await new Promise(r => setTimeout(r, 20));
            if (body.method === "client.qr") {{
              return {{ ok: true, status: 200, json: async () => ({{ result: {{ kind: "vless", link: "vless://u", qr_png_b64: "" }} }}) }};
            }}
            if (body.method === "tls.set") {{
              return {{ ok: true, status: 200, json: async () => ({{ result: {{ available: true, mode: "pro", tls_version: body.params.tls_version, vision: false }} }}) }};
            }}
            return {{ ok: true, status: 200, json: async () => ({{ result: {{ ok: true, job: {{ state: "running", name: "site_1.tgz" }} }} }}) }};
          }},
        }});
        ctx.self = ctx.window; ctx.globalThis = ctx;
        const src = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
        vm.runInContext(src, ctx);
        const api = vm.runInContext("({{ STR, DEFAULT_TOKENS, ModalBus, openModal, dismissTopModal, ModalHost, SiteTemplateScreen, ClientCardScreen, TlsModeScreen }})", ctx);
        const walk = (node, pred, acc = []) => {{
          if (!node || typeof node !== "object") return acc;
          if (pred(node)) acc.push(node);
          if (Array.isArray(node.children)) for (const c of node.children) walk(c, pred, acc);
          return acc;
        }};
        const flatText = (node) => {{
          if (node == null || typeof node === "boolean") return "";
          if (typeof node === "string" || typeof node === "number") return String(node);
          if (Array.isArray(node)) return node.map(flatText).join("");
          if (node.children) return flatText(node.children);
          return "";
        }};
        const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};

        (async () => {{
          const T = api.DEFAULT_TOKENS.D2;
          const L = api.STR.en;

          // 1) R6-UI-01: SiteTemplateScreen backup Restore double-tap triggers only 1 confirm & 1 RPC
          stateStore = [
            {{ available: true, mode: "pro", domain: "vpn.test", current: {{ kind: "stub" }}, backups: [{{ path: "/opt/govless/site-backups/site_1.tgz", name: "site_1.tgz", size: 100, ts: 1767225600 }}] }},
            null, [], "", "", "", null, false, null, Date.now(), "", true, "",
          ];
          refStore = [{{ current: true }}, {{ current: null }}, {{ current: 0 }}, {{ current: false }}];
          effectQueue = []; rpcCalls.length = 0; confirmCalls = 0;
          hookIdx = 0; refIdx = 0;
          const siteTree = api.SiteTemplateScreen({{ T, L, themePref: "dark", onThemeClick: () => {{}}, navigate: () => {{}} }});
          const restoreBtn = walk(siteTree, n => n.type === "button" && flatText(n).includes(L.site_restore))[0];
          assert(restoreBtn, "SiteTemplateScreen backup Restore button not found");
          const sr1 = restoreBtn.props.onClick();
          const sr2 = restoreBtn.props.onClick();
          await Promise.all([sr1, sr2]);
          assert(confirmCalls === 1, "Site backup restore double-tap opened " + confirmCalls + " confirms");
          assert(confirmMsgs[0] === L.site_restore_q.replace("{{n}}", "site_1.tgz"),
            "Site backup restore must use L.site_restore_q, got: " + confirmMsgs[0]);
          assert(rpcCalls.length === 1 && rpcCalls[0].method === "site.template_apply" && rpcCalls[0].params.restore === "/opt/govless/site-backups/site_1.tgz",
            "Site backup restore double-tap fired " + rpcCalls.length + " RPCs");

          // 2) R6-UI-01: ClientCardScreen.onShowQR double-tap fires only 1 client.qr RPC and opens 1 modal
          api.ModalBus.stack.length = 0;
          stateStore = [{{ uuid: "u1", name: "alice", inbound_id: 1, enabled: true, link: "vless://u", sub_url: "", up: 0, down: 0, total_gb: 0, expiry_time: 0, limit_ip: 0 }}, null, 0, false];
          refStore = []; effectQueue = []; rpcCalls.length = 0;
          hookIdx = 0; refIdx = 0;
          const cardTree = api.ClientCardScreen({{ T, L, uuid: "u1", inboundId: 1, themePref: "dark", onThemeClick: () => {{}}, navigate: () => {{}} }});
          const qrBtn = walk(cardTree, n => n.type === "button" && flatText(n).includes("QR"))[0];
          assert(qrBtn, "ClientCardScreen QR button not found");
          const q1 = qrBtn.props.onClick();
          const q2 = qrBtn.props.onClick();
          await Promise.all([q1, q2]);
          assert(rpcCalls.length === 1 && rpcCalls[0].method === "client.qr", "QR double-tap fired " + rpcCalls.length + " RPCs");
          assert(api.ModalBus.stack.length === 1, "QR double-tap stacked " + api.ModalBus.stack.length + " modals");

          // 3) R6-UI-01: TlsModeScreen.pick double-tap fires only 1 tls.set RPC
          stateStore = [{{ available: true, mode: "pro", domain: "vpn.test", tls_version: "1.2-1.3", vision: true }}, null, ""];
          refStore = []; effectQueue = []; rpcCalls.length = 0;
          hookIdx = 0; refIdx = 0;
          const tlsTree = api.TlsModeScreen({{ T, L, themePref: "dark", onThemeClick: () => {{}}, navigate: () => {{}} }});
          const applyBtns = walk(tlsTree, n => n.type === "button" && n.props && typeof n.props.onClick === "function" && !n.props.disabled);
          const pickBtn = applyBtns.find(b => flatText(b).includes(L.btn_apply));
          assert(pickBtn, "TlsModeScreen apply button not found");
          const t1 = pickBtn.props.onClick();
          const t2 = pickBtn.props.onClick();
          await Promise.all([t1, t2]);
          assert(rpcCalls.length === 1 && rpcCalls[0].method === "tls.set", "TlsModeScreen double-tap fired " + rpcCalls.length + " RPCs");

          // 4) R6-UI-02: openModal captures opener BEFORE autoFocus overwrites document.activeElement,
          //    and closing stacked autoFocus modals restores focus cleanly to the opener button!
          api.ModalBus.stack.length = 0;
          api.ModalBus.opener = null;
          stateStore = []; refStore = []; effectQueue = [];
          let openerFocusCount = 0;
          const openerBtn = {{ tag: "BUTTON", isConnected: true, focus: () => {{ activeEl = openerBtn; openerFocusCount++; }} }};
          const modalInput = {{ tag: "INPUT", isConnected: true, disabled: false, getAttribute: () => null, focus: () => {{ activeEl = modalInput; }} }};
          const confirmInput = {{ tag: "INPUT", isConnected: true, disabled: false, getAttribute: () => null, focus: () => {{ activeEl = confirmInput; }} }};
          activeEl = openerBtn;
          api.openModal("EDIT_MODAL", () => {{}});
          assert(api.ModalBus.opener === openerBtn, "openModal must capture opener synchronously");
          // Simulate React commit phase autoFocus moving focus to modalInput BEFORE ModalHost useEffect runs!
          activeEl = modalInput;
          hookIdx = 0; refIdx = 0; effectQueue = [];
          let hTree = api.ModalHost();
          let dlg = walk(hTree, n => n.props && n.props.role === "dialog")[0];
          dlg.props.ref.current = {{ contains: (el) => el === modalInput, querySelectorAll: () => [modalInput], focus: () => {{}} }};
          for (const ef of effectQueue) ef();

          // Stack TypedConfirm on top with its own autoFocus input
          api.openModal("TYPED_CONFIRM", () => {{}});
          activeEl = confirmInput;
          hookIdx = 0; refIdx = 0; effectQueue = [];
          hTree = api.ModalHost();
          dlg = walk(hTree, n => n.props && n.props.role === "dialog" && !n.props["aria-hidden"])[0];
          dlg.props.ref.current = {{ contains: (el) => el === confirmInput, querySelectorAll: () => [confirmInput], focus: () => {{}} }};
          for (const ef of effectQueue) ef();

          // Close both modals (inputs detach from DOM)
          api.dismissTopModal();
          confirmInput.isConnected = false;
          api.dismissTopModal();
          modalInput.isConnected = false;
          activeEl = bodyEl;
          hookIdx = 0; refIdx = 0; effectQueue = [];
          api.ModalHost();
          for (const ef of effectQueue) ef();
          assert(activeEl === openerBtn && openerFocusCount === 1, "Focus must be restored to openerBtn after closing autoFocus modals");
          assert(api.ModalBus.opener === null, "ModalBus.opener must be cleared after close");

          // 5) R6-LIVE-01: Async 412-gated trigger disables itself (Chromium blurs to BODY) BEFORE openModal(),
          //    and on Escape it is still disabled until caller's finally {{ setBusy(false) }} commits.
          api.ModalBus.stack.length = 0;
          api.ModalBus.opener = null;
          api.ModalBus.lastFocus = null;
          stateStore = []; refStore = []; effectQueue = [];
          for (const k of Object.keys(docListeners)) delete docListeners[k];
          // Mount ModalHost so capture-phase focusin/click listeners attach to document
          hookIdx = 0; refIdx = 0; effectQueue = [];
          api.ModalHost();
          for (const ef of effectQueue) ef();
          assert((docListeners.focusin || []).length >= 1 && (docListeners.click || []).length >= 1,
            "ModalHost must attach focusin and click listeners on document");

          let resetFocusCount = 0;
          const resetBtn = {{
            tagName: "BUTTON",
            isConnected: true,
            disabled: false,
            closest: (sel) => sel === '[role="dialog"]' ? null : resetBtn,
            focus: () => {{ if (!resetBtn.disabled) {{ activeEl = resetBtn; resetFocusCount++; }} }},
          }};
          const spanInsideBtn = {{
            tagName: "SPAN",
            closest: (sel) => sel === '[role="dialog"]' ? null : resetBtn,
          }};
          // User clicks span inside Reset traffic button -> capture listener records resetBtn
          for (const fn of docListeners.click) fn({{ target: spanInsideBtn }});
          assert(api.ModalBus.lastFocus === resetBtn, "capture click must record closest interactive button");

          // React click handler sets disabled=true during 412 RPC -> Chromium blurs activeElement to BODY
          resetBtn.disabled = true;
          activeEl = bodyEl;
          // 412 arrives -> typedConfirm opens modal while activeElement is BODY
          api.openModal("TYPED_CONFIRM_ASYNC", () => {{}});
          assert(api.ModalBus.opener === resetBtn, "openModal must fall back to ModalBus.lastFocus instead of BODY");

          // Clicks inside modal overlay must NOT overwrite ModalBus.lastFocus
          const insideDialogBtn = {{
            tagName: "BUTTON",
            isConnected: true,
            closest: (sel) => sel === '[role="dialog"]' ? {{}} : insideDialogBtn,
            focus: () => {{}},
          }};
          for (const fn of docListeners.click) fn({{ target: insideDialogBtn }});
          assert(api.ModalBus.lastFocus === resetBtn, "modal clicks must not overwrite ModalBus.lastFocus");

          // ModalHost renders open modal and saves opener
          const asyncConfirmInput = {{ tagName: "INPUT", isConnected: true, disabled: false, getAttribute: () => null, focus: () => {{ activeEl = asyncConfirmInput; }} }};
          activeEl = asyncConfirmInput;
          hookIdx = 0; refIdx = 0; effectQueue = [];
          hTree = api.ModalHost();
          dlg = walk(hTree, n => n.props && n.props.role === "dialog")[0];
          dlg.props.ref.current = {{ contains: (el) => el === asyncConfirmInput, querySelectorAll: () => [asyncConfirmInput], focus: () => {{}} }};
          // Run only the [topId] effect (index 1) so mount effect does not duplicate listeners
          effectQueue[1]();

          // Escape dismisses modal while resetBtn is STILL disabled (before finally {{ setBusy(false) }})
          api.dismissTopModal();
          asyncConfirmInput.isConnected = false;
          activeEl = bodyEl;
          hookIdx = 0; refIdx = 0; effectQueue = [];
          api.ModalHost();
          effectQueue[1]();
          assert(resetFocusCount === 0, "must defer focus while opener button is still disabled");

          // Simulate React committing finally {{ setBusy(false) }} on next tick
          setTimeout(() => {{ resetBtn.disabled = false; }}, 10);
          await new Promise(r => setTimeout(r, 90));
          assert(activeEl === resetBtn && resetFocusCount === 1,
            "deferred retry must restore focus to resetBtn once re-enabled (got count=" + resetFocusCount + ")");
          process.exit(0);
        }})().catch(e => {{ console.error(e); process.exit(1); }});
        """
        res = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, msg=res.stderr)

    def test_r7_xe01_panel_access_get_post_setting_reset_ignores_stale_marker(self) -> None:
        import asyncio
        import sqlite3
        import tempfile

        state_mod, xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            db_full = Path(td) / "x-ui-reset.db"
            con = sqlite3.connect(str(db_full))
            con.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT, password TEXT)")
            con.execute("INSERT INTO users VALUES(1, 'r7admin', 'pw')")
            con.execute("CREATE TABLE inbounds(id INTEGER PRIMARY KEY, port INTEGER)")
            con.execute("CREATE TABLE settings(key TEXT, value TEXT)")
            # Exact post `x-ui setting -reset` state: webListen/webPort/webBasePath/webCertFile/webKeyFile absent
            con.executemany(
                "INSERT INTO settings VALUES(?, ?)",
                [("subPath", "/sub/"), ("subJsonPath", "/json/"), ("subClashPath", "/clash/")],
            )
            con.commit()
            con.close()

            creds_p = Path(td) / "creds"
            creds_p.write_text("USERNAME=r7admin\nPASSWORD=pw\nURL=https://vpn.example.test:24218/sec/\nMODE=pro\n", encoding="utf-8")
            marker_p = Path(td) / "panel.access"
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            xc = xui_mod.XuiClient(creds={"URL": "http://127.0.0.1:2053"})
            xc._db_path = str(db_full)
            m = methods_mod.Methods(state=sdb, xui=xc, bot_env={})
            m._xui_db_path = str(db_full)
            m._creds_path = str(creds_p)

            orig_marker = methods_mod.PANEL_ACCESS_FILE
            orig_cfg = methods_mod._read_config_json
            try:
                methods_mod.PANEL_ACCESS_FILE = str(marker_p)
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.example.test", "server_ip": "83.141.86.225"}

                # 1) Stale PANEL_ACCESS_FILE written by prior panel.access_set("ssh-only") ("127.0.0.1")
                #    or literal "ssh-only" MUST be ignored when full 3X-UI DB has no webListen row.
                for stale_val in ("127.0.0.1", "ssh-only"):
                    marker_p.write_text(stale_val, encoding="utf-8")
                    info = asyncio.run(m.panel_access_get({}, {"tg_id": 1, "caller": "local"}))
                    self.assertEqual(info["mode"], "public", f"stale={stale_val!r}: {info}")
                    self.assertEqual(info["listen"], "0.0.0.0", f"stale={stale_val!r}: {info}")
                    self.assertEqual(info["port"], 2053, f"stale={stale_val!r}: {info}")

                # 2) Explicit webListen='127.0.0.1' in full 3X-UI DB still reports ssh-only accurately.
                con = sqlite3.connect(str(db_full))
                con.execute("INSERT INTO settings VALUES('webListen', '127.0.0.1')")
                con.commit()
                con.close()
                info_ssh = asyncio.run(m.panel_access_get({}, {"tg_id": 1, "caller": "local"}))
                self.assertEqual(info_ssh["mode"], "ssh-only")
                self.assertEqual(info_ssh["listen"], "127.0.0.1")

                # 3) Absent/non-full x-ui.db still honors PANEL_ACCESS_FILE fallback.
                marker_p.write_text("127.0.0.1", encoding="utf-8")
                m._xui_db_path = str(Path(td) / "missing-xui.db")
                info_fb = asyncio.run(m.panel_access_get({}, {"tg_id": 1, "caller": "local"}))
                self.assertEqual(info_fb["mode"], "ssh-only")
                self.assertEqual(info_fb["listen"], "127.0.0.1")
            finally:
                methods_mod.PANEL_ACCESS_FILE = orig_marker
                methods_mod._read_config_json = orig_cfg
                sdb.close()

    def test_r7_d02_surrogate_confirm_token_and_claim_returns_false_412(self) -> None:
        import asyncio
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()
        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))
            try:
                sdb.store_pending_confirm("tok-valid-r7", "SYSTEM-RESTART", "all", "RESTART", ttl=300)

                # 1) Lone UTF-16 surrogates in confirm_token or submitted return None cleanly (zero UnicodeEncodeError)
                self.assertIsNone(
                    sdb.consume_pending_confirm(
                        "\ud800",
                        "RESTART",
                        expected_action="SYSTEM-RESTART",
                        expected_target="all",
                    )
                )
                self.assertIsNone(
                    sdb.consume_pending_confirm(
                        "tok-valid-r7",
                        "\ud800",
                        expected_action="SYSTEM-RESTART",
                        expected_target="all",
                    )
                )

                # 2) Methods._check_confirm returns False and RPC system.restart returns 412 (not HTTP 500 -32603)
                m = methods_mod.Methods(
                    state=sdb,
                    xui=types.SimpleNamespace(url="http://127.0.0.1:2053"),
                    bot_env={"ADMIN_CLAIM_TOKEN": "ascii-claim-token"},
                )
                self.assertFalse(
                    m._check_confirm({"confirm_token": "\ud800", "confirm": "RESTART"}, "SYSTEM-RESTART", "all")
                )
                with self.assertRaises(methods_mod.MethodError) as err_412:
                    asyncio.run(
                        m.system_restart(
                            {"confirm_token": "\ud800", "confirm": "RESTART"},
                            {"tg_id": 1, "caller": "webapp"},
                        )
                    )
                self.assertEqual(err_412.exception.code, 412)

                # 3) Original valid confirm token remains untouched and consumable
                consumed = sdb.consume_pending_confirm(
                    "tok-valid-r7",
                    "RESTART",
                    expected_action="SYSTEM-RESTART",
                    expected_target="all",
                )
                self.assertIsNotNone(consumed)
                self.assertEqual(consumed["action"], "SYSTEM-RESTART")

                # 4) Lone UTF-16 surrogates in admin_claim_atomic / admin_claim_first_atomic return False cleanly
                self.assertFalse(sdb.admin_claim_atomic("\ud800", "ascii-claim-token", "100001"))
                self.assertFalse(sdb.admin_claim_atomic("ascii-claim-token", "ascii-claim-token", "\ud800"))
                self.assertFalse(sdb.admin_claim_first_atomic("\ud800"))
                self.assertFalse(sdb.is_admin_claimed())
            finally:
                sdb.close()


class BotLocalizationAndSwitchTests(unittest.TestCase):
    def setUp(self) -> None:
        import importlib.util

        if not hasattr(sys.modules["aiogram"], "Bot"):
            sys.modules["aiogram"].Bot = object
        self.i18n = importlib.import_module("i18n")
        self.start_mod = importlib.import_module("handlers.start")
        confirm_spec = importlib.util.spec_from_file_location(
            "real_handlers_confirm_i18n", BOT_DIR / "handlers" / "confirm.py"
        )
        assert confirm_spec and confirm_spec.loader
        self.confirm_mod = importlib.util.module_from_spec(confirm_spec)
        sys.modules["real_handlers_confirm_i18n"] = self.confirm_mod
        confirm_spec.loader.exec_module(self.confirm_mod)
        self.site_mod = importlib.import_module("handlers.site")
        self.webapp_mod = importlib.import_module("handlers.webapp")
        self.orig_lang_prefs_path = self.i18n.LANG_PREFS_PATH
        self.orig_env_files = os.environ.get("GOVLESS_BOT_LANG_FILES")
        self.orig_env_prefs = os.environ.get("GOVLESS_BOT_LANGS_FILE")
        self.orig_bot_lang = os.environ.get("BOT_LANG")
        self.i18n.LANG_PREFS_PATH = None
        os.environ["GOVLESS_BOT_LANG_FILES"] = ""
        os.environ["GOVLESS_BOT_LANGS_FILE"] = ""
        os.environ.pop("BOT_LANG", None)
        self.i18n.reset_caches_for_tests()

    def tearDown(self) -> None:
        self.i18n.LANG_PREFS_PATH = self.orig_lang_prefs_path
        if self.orig_env_files is None:
            os.environ.pop("GOVLESS_BOT_LANG_FILES", None)
        else:
            os.environ["GOVLESS_BOT_LANG_FILES"] = self.orig_env_files
        if self.orig_env_prefs is None:
            os.environ.pop("GOVLESS_BOT_LANGS_FILE", None)
        else:
            os.environ["GOVLESS_BOT_LANGS_FILE"] = self.orig_env_prefs
        if self.orig_bot_lang is None:
            os.environ.pop("BOT_LANG", None)
        else:
            os.environ["BOT_LANG"] = self.orig_bot_lang
        self.i18n.reset_caches_for_tests()

    def test_auto_russian_detection_from_telegram_locale_and_server_seed(self) -> None:
        import asyncio
        import tempfile

        # 1) Russian / CIS Telegram language_code yields Russian across /start, /help, menu, clients, TLS, confirm
        sent: list[tuple[str, dict]] = []

        class _RuMsg:
            def __init__(self, uid: int, lc: str):
                self.from_user = types.SimpleNamespace(id=uid, language_code=lc)

            async def answer(self, text: str, **kw):
                sent.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        orig_env_admins = set(common.CONFIG.env_admin_ids)
        orig_start_rpc = self.start_mod.get_rpc
        orig_common_rpc = common.get_rpc
        orig_menu_rpc = menu.get_rpc
        orig_last_ref = common._LAST_ADMIN_REFRESH
        try:
            # Unclaimed /start in Russian (ru-RU)
            common.CONFIG.admin_ids = set()
            common.CONFIG.env_admin_ids = set()
            self.start_mod.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result=[]))
            asyncio.run(self.start_mod.cmd_start(_RuMsg(501, "ru-RU"), types.SimpleNamespace()))
            self.assertIn("Бот ещё не привязан к администратору", sent[-1][0])
            self.assertIn("/admin &lt;ADMIN_CLAIM_TOKEN&gt;", sent[-1][0])

            # Admin /help in Ukrainian locale ("uk" -> RU)
            common.CONFIG.admin_ids = {777}
            common.CONFIG.env_admin_ids = {777}
            common._LAST_ADMIN_REFRESH = 0.0
            common.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result=["777"]))
            asyncio.run(self.start_mod.cmd_help(_RuMsg(777, "uk")))
            self.assertIn("Команды бота goVLESS", sent[-1][0])
            self.assertIn("/lang [ru|en]", sent[-1][0])

            # Admin /menu renders Russian main menu + language switch button
            menu.get_rpc = lambda: types.SimpleNamespace(
                call=lambda *_a, **_k: asyncio.sleep(
                    0,
                    result={"mode": "pro", "transport": "tcp", "xui_active": True, "xray_active": True, "nginx_active": True, "panel_url": "https://p/"},
                )
            )
            asyncio.run(menu.cmd_menu(_RuMsg(777, "ru")))
            self.assertIn("Выберите раздел:", sent[-1][0])
            kb_rows = sent[-1][1]["reply_markup"].kwargs["inline_keyboard"]
            labels = [btn.kwargs["text"] for row in kb_rows for btn in row]
            cbs = [btn.kwargs["callback_data"] for row in kb_rows for btn in row]
            self.assertIn("🔌 Прокси / VPN", labels)
            self.assertIn("🌐 Язык: Русский / EN", labels)
            self.assertIn("m:lang", cbs)

            # Client card & TLS view & typed confirm in RU (ASCII confirm token preserved!)
            tok = self.i18n.set_current_lang("ru")
            try:
                card_txt = clients._card_text({"name": "alice", "enabled": True, "online": True, "traffic_used": 0, "traffic_limit": 0, "expiry_ts": -86400, "sub_url": "https://s", "uuid": "u-1"})
                self.assertIn("Статус:", card_txt)
                self.assertIn("1 дн. после первого подключения", card_txt)
                card_labels = [row[0].kwargs["text"] for row in clients._card_kb({"uuid": "11111111-1111-1111-1111-111111111111", "enabled": True, "link": "vless://x", "sub_url": "https://s"}).kwargs["inline_keyboard"] if row]
                self.assertIn("🔗 Ссылка подписки", card_labels)
                self.assertIn("🔗 Отправить VLESS-ключ", card_labels)

                tls_txt, _ = menu._tls_view({"available": True, "mode": "pro", "domain": "vpn.test", "transport": "tcp", "tls_version": "1.2", "vision": False})
                self.assertIn("Режим TLS (Pro)", tls_txt)
                self.assertIn("только TLS 1.2 (без Vision)", tls_txt)

                confirm_sent: list[str] = []
                asyncio.run(
                    self.confirm_mod.start_confirm(
                        types.SimpleNamespace(
                            from_user=types.SimpleNamespace(id=777, language_code="ru"),
                            answer=lambda text, **_kw: asyncio.sleep(0, result=confirm_sent.append(text)),
                        ),
                        action_key="delete_client",
                        context={"uuid": "u1", "name": "alice", "confirm_token": "t1", "ttl": 300},
                    )
                )
                self.assertIn("Опасное действие", confirm_sent[-1])
                self.assertIn("<code>DELETE alice</code>", confirm_sent[-1])
                common.PENDING.clear(777)
            finally:
                self.i18n.reset_current_lang(tok)

            # 2) Server .language seed file = "ru" gives Russian even when Telegram client is "en" or missing
            with tempfile.TemporaryDirectory() as td:
                seed = Path(td) / ".language"
                seed.write_text("ru\n", encoding="utf-8")
                os.environ["GOVLESS_BOT_LANG_FILES"] = str(seed)
                self.i18n.reset_caches_for_tests()
                self.assertEqual(self.i18n.resolve_lang(user=types.SimpleNamespace(id=888, language_code="en")), "ru")
                self.assertEqual(self.i18n.resolve_lang(user=types.SimpleNamespace(id=889)), "ru")
        finally:
            common.CONFIG.admin_ids = orig_admins
            common.CONFIG.env_admin_ids = orig_env_admins
            common._LAST_ADMIN_REFRESH = orig_last_ref
            self.start_mod.get_rpc = orig_start_rpc
            common.get_rpc = orig_common_rpc
            menu.get_rpc = orig_menu_rpc

    def test_admin_language_switch_persists_syncs_menu_button_and_commands(self) -> None:
        import asyncio
        import json
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            prefs_file = Path(td) / "bot_langs.json"
            seed_file = Path(td) / ".language"
            seed_file.write_text("ru\n", encoding="utf-8")
            os.environ["GOVLESS_BOT_LANGS_FILE"] = str(prefs_file)
            os.environ["GOVLESS_BOT_LANG_FILES"] = str(seed_file)
            self.i18n.reset_caches_for_tests()

            # Provide BotCommand / BotCommandScopeChat in stubbed aiogram.types temporarily
            aiogram_types = sys.modules["aiogram.types"]
            had_bc = hasattr(aiogram_types, "BotCommand")
            had_scope = hasattr(aiogram_types, "BotCommandScopeChat")
            orig_bc = getattr(aiogram_types, "BotCommand", None)
            orig_scope = getattr(aiogram_types, "BotCommandScopeChat", None)
            aiogram_types.BotCommand = lambda **kw: types.SimpleNamespace(**kw)
            aiogram_types.BotCommandScopeChat = lambda **kw: types.SimpleNamespace(**kw)

            cmd_sets: list[tuple[list, object]] = []
            menu_btn_sets: list[tuple[int, object]] = []
            edits: list[tuple[str, dict]] = []
            cb_toasts: list[tuple[object, dict]] = []
            msg_replies: list[tuple[str, dict]] = []

            class _FakeBot:
                async def set_my_commands(self, commands, scope=None, **_kw):
                    cmd_sets.append((commands, scope))

                async def set_chat_menu_button(self, chat_id, menu_button):
                    menu_btn_sets.append((chat_id, menu_button))

            fake_bot = _FakeBot()

            class _FakeCall:
                def __init__(self, cid: str, data: str, uid: int, lc: str = "ru"):
                    self.id = cid
                    self.data = data
                    self.bot = fake_bot
                    self.from_user = types.SimpleNamespace(id=uid, language_code=lc)
                    self.message = types.SimpleNamespace(
                        edit_text=lambda text, **kw: asyncio.sleep(0, result=edits.append((text, kw))),
                        answer=lambda text, **kw: asyncio.sleep(0, result=msg_replies.append((text, kw))),
                    )

                async def answer(self, text=None, **kw):
                    cb_toasts.append((text, kw))

            class _FakeMsg:
                def __init__(self, uid: int, text: str = "/lang", lc: str = "ru"):
                    self.bot = fake_bot
                    self.text = text
                    self.from_user = types.SimpleNamespace(id=uid, language_code=lc)

                async def answer(self, text: str, **kw):
                    msg_replies.append((text, kw))

            orig_admins = set(common.CONFIG.admin_ids)
            orig_env_admins = set(common.CONFIG.env_admin_ids)
            orig_menu_rpc = menu.get_rpc
            orig_web_fetch = self.webapp_mod._fetch_current_url
            orig_web_refresh = self.webapp_mod.refresh_admins
            orig_applied_url = self.webapp_mod._applied_url
            orig_applied_adm = set(self.webapp_mod._applied_admins)
            orig_last_att = self.webapp_mod._last_attempted_url
            try:
                common.CONFIG.admin_ids = {777}
                common.CONFIG.env_admin_ids = {777}
                menu.get_rpc = lambda: types.SimpleNamespace(
                    call=lambda *_a, **_k: asyncio.sleep(
                        0,
                        result={"mode": "pro", "transport": "tcp", "xui_active": True, "xray_active": True, "nginx_active": True, "panel_url": "https://p/"},
                    )
                )
                self.webapp_mod._fetch_current_url = lambda: asyncio.sleep(0, result=("https://vpn.example.test/app/", "pro"))
                self.webapp_mod.refresh_admins = lambda **_k: asyncio.sleep(0, result={777})
                self.webapp_mod._applied_url = self.webapp_mod.UNKNOWN_URL
                self.webapp_mod._applied_admins = set()
                self.webapp_mod._last_attempted_url = self.webapp_mod.UNKNOWN_URL

                # Switch RU -> EN via inline button lang:set:en
                asyncio.run(menu.cb_lang_set(_FakeCall("cb-l-en", "lang:set:en", 777, "ru")))
                self.assertTrue(prefs_file.is_file())
                self.assertEqual(stat.S_IMODE(os.lstat(prefs_file).st_mode), 0o640)
                self.assertEqual(json.loads(prefs_file.read_text(encoding="utf-8")), {"777": "en"})
                self.assertEqual(self.i18n.resolve_lang(user=types.SimpleNamespace(id=777, language_code="ru")), "en")
                self.assertEqual(cb_toasts[-1][0], "Language: English")
                self.assertIn("Choose a section:", edits[-1][0])
                self.assertEqual(menu_btn_sets[-1][1].text, "Open app")
                self.assertEqual(menu_btn_sets[-1][1].web_app.url, "https://vpn.example.test/app/")
                self.assertEqual(cmd_sets[-1][1].chat_id, 777)
                self.assertTrue(any(c.command == "lang" and "Switch language" in c.description for c in cmd_sets[-1][0]))

                # Switch EN -> RU via /lang ru command
                asyncio.run(menu.cmd_lang(_FakeMsg(777, "/lang ru", "en"), types.SimpleNamespace(args="ru")))
                self.assertEqual(json.loads(prefs_file.read_text(encoding="utf-8")), {"777": "ru"})
                self.assertIn("Язык переключён на русский", msg_replies[-2][0])
                self.assertIn("Выберите раздел:", msg_replies[-1][0])
                self.assertEqual(menu_btn_sets[-1][1].text, "Меню")
                self.assertEqual(menu_btn_sets[-1][1].web_app.url, "https://vpn.example.test/app/")
                self.assertTrue(any(c.command == "lang" and "Сменить язык" in c.description for c in cmd_sets[-1][0]))

                # Invalid /lang argument shows usage + picker and keeps saved "ru"
                asyncio.run(menu.cmd_lang(_FakeMsg(777, "/lang fr", "ru"), types.SimpleNamespace(args="fr")))
                self.assertIn("/lang [ru|en]", msg_replies[-1][0])
                self.assertEqual(json.loads(prefs_file.read_text(encoding="utf-8")), {"777": "ru"})

                # Non-admin /lang en and cb_lang_set are rejected and must NOT write to bot_langs.json
                orig_common_rpc = common.get_rpc
                common.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result=["777"]))
                try:
                    asyncio.run(menu.cmd_lang(_FakeMsg(999999, "/lang en", "ru"), types.SimpleNamespace(args="en")))
                    self.assertEqual(msg_replies[-1][0], "Нет доступа.")
                    asyncio.run(menu.cb_lang_set(_FakeCall("cb-nonadm-lang", "lang:set:en", 999999, "ru")))
                    self.assertEqual(cb_toasts[-1][0], "Нет доступа.")
                    self.assertTrue(cb_toasts[-1][1].get("show_alert"))
                finally:
                    common.get_rpc = orig_common_rpc
                self.assertEqual(json.loads(prefs_file.read_text(encoding="utf-8")), {"777": "ru"})

                # Persistence failure (symlink target) alerts admin and does NOT update menu/commands/button
                victim = Path(td) / "victim_target.txt"
                victim.write_text("UNTOUCHED", encoding="utf-8")
                sym_prefs = Path(td) / "sym_langs.json"
                os.symlink(victim, sym_prefs)
                os.environ["GOVLESS_BOT_LANGS_FILE"] = str(sym_prefs)
                self.i18n.reset_caches_for_tests()
                edits_before = len(edits)
                cmds_before = len(cmd_sets)
                btn_before = len(menu_btn_sets)
                asyncio.run(menu.cb_lang_set(_FakeCall("cb-sym-fail", "lang:set:en", 777, "ru")))
                self.assertTrue(cb_toasts[-1][1].get("show_alert"))
                self.assertIn("Не удалось сохранить язык", str(cb_toasts[-1][0]))
                self.assertEqual(len(edits), edits_before)
                self.assertEqual(len(cmd_sets), cmds_before)
                self.assertEqual(len(menu_btn_sets), btn_before)
                asyncio.run(menu.cmd_lang(_FakeMsg(777, "/lang en", "ru"), types.SimpleNamespace(args="en")))
                self.assertIn("Не удалось сохранить язык", msg_replies[-1][0])
                self.assertEqual(victim.read_text(encoding="utf-8"), "UNTOUCHED")
            finally:
                common.CONFIG.admin_ids = orig_admins
                common.CONFIG.env_admin_ids = orig_env_admins
                menu.get_rpc = orig_menu_rpc
                self.webapp_mod._fetch_current_url = orig_web_fetch
                self.webapp_mod.refresh_admins = orig_web_refresh
                self.webapp_mod._applied_url = orig_applied_url
                self.webapp_mod._applied_admins = orig_applied_adm
                self.webapp_mod._last_attempted_url = orig_last_att
                if had_bc:
                    aiogram_types.BotCommand = orig_bc
                else:
                    delattr(aiogram_types, "BotCommand")
                if had_scope:
                    aiogram_types.BotCommandScopeChat = orig_scope
                else:
                    delattr(aiogram_types, "BotCommandScopeChat")

    def test_symlink_prefs_refused_and_site_picker_uses_active_lang(self) -> None:
        import asyncio
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            victim = Path(td) / "victim.txt"
            victim.write_text("KEEP-ME", encoding="utf-8")
            link_path = Path(td) / "bot_langs.json"
            os.symlink(victim, link_path)
            os.environ["GOVLESS_BOT_LANGS_FILE"] = str(link_path)
            self.i18n.reset_caches_for_tests()

            self.assertFalse(self.i18n.set_saved_user_lang(777, "ru"))
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP-ME")
            self.assertIsNone(self.i18n.get_saved_user_lang(777))

            # Same-tick, same-size atomic replace invalidates cache via st_ino
            ino_path = Path(td) / "ino_langs.json"
            os.environ["GOVLESS_BOT_LANGS_FILE"] = str(ino_path)
            self.i18n.reset_caches_for_tests()
            ino_path.write_text('{"777": "ru"}\n', encoding="utf-8")
            st0 = os.lstat(ino_path)
            self.assertEqual(self.i18n.get_saved_user_lang(777), "ru")
            tmp_rep = Path(td) / "ino_langs.new"
            tmp_rep.write_text('{"777": "en"}\n', encoding="utf-8")
            os.utime(tmp_rep, ns=(st0.st_atime_ns, st0.st_mtime_ns))
            os.replace(tmp_rep, ino_path)
            self.assertEqual(self.i18n.get_saved_user_lang(777), "en")

            # Replacing an existing prefs file with a symlink must return None (no stale mem fallback)
            os.unlink(ino_path)
            os.symlink(victim, ino_path)
            self.assertIsNone(self.i18n.get_saved_user_lang(777))

            # Reject Unicode non-ASCII digits in prefs JSON and prefix-match false positives in .language
            bad_json = Path(td) / "bad_digits.json"
            bad_json.write_text('{"\u0661": "ru", "777": "ru"}\n', encoding="utf-8")
            os.environ["GOVLESS_BOT_LANGS_FILE"] = str(bad_json)
            self.i18n.reset_caches_for_tests()
            self.assertIsNone(self.i18n.get_saved_user_lang(1))
            self.assertEqual(self.i18n.get_saved_user_lang(777), "ru")

            for bad_seed in ("enabled\n", "runtime\n", "english\n"):
                sfile = Path(td) / "seed.lang"
                sfile.write_text(bad_seed, encoding="utf-8")
                os.environ["GOVLESS_BOT_LANG_FILES"] = str(sfile)
                self.assertIsNone(self.i18n._read_server_lang(), msg=f"seed {bad_seed!r} must be rejected")

        # Clients RU validation errors, admin.py RU messages, middleware & default CIS commands
        os.environ["GOVLESS_BOT_LANGS_FILE"] = ""
        os.environ["GOVLESS_BOT_LANG_FILES"] = ""
        self.i18n.reset_caches_for_tests()
        ru_replies: list[str] = []

        class _RuCmdMsg:
            def __init__(self, uid: int):
                self.from_user = types.SimpleNamespace(id=uid, language_code="ru")

            async def answer(self, text: str, **_kw):
                ru_replies.append(text)

        admin_mod = importlib.import_module("handlers.admin")
        bot_mod = importlib.import_module("bot")
        orig_admins = set(common.CONFIG.admin_ids)
        orig_cli_rpc = clients.get_rpc
        try:
            common.CONFIG.admin_ids = {777}
            clients.get_rpc = lambda: types.SimpleNamespace(call=lambda *_a, **_k: asyncio.sleep(0, result={}))
            asyncio.run(clients.cmd_add_client(_RuCmdMsg(777), types.SimpleNamespace(args="alice abc")))
            self.assertIn("лимит_ГБ", ru_replies[-1])
            self.assertNotIn("traffic_gb", ru_replies[-1])
            asyncio.run(clients.cmd_add_client(_RuCmdMsg(777), types.SimpleNamespace(args="alice 10 -1")))
            self.assertIn("Параметр «дни» должен быть", ru_replies[-1])
            self.assertNotIn("дни должен", ru_replies[-1])
            self.assertNotIn("days", ru_replies[-1])

            asyncio.run(admin_mod.cmd_admin_claim(_RuCmdMsg(501), types.SimpleNamespace(args=""), None))
            self.assertIn("Использование:", ru_replies[-1])

            # LanguageMiddleware + RateLimitMiddleware produce RU message on rate limit
            mw_lang = bot_mod.LanguageMiddleware()
            mw_rl = bot_mod.RateLimitMiddleware()
            rl_msg = _RuCmdMsg(555001)
            for _ in range(common.RATE_LIMITER.MESSAGE_PER_MINUTE + 1):
                asyncio.run(mw_lang(lambda ev, d: mw_rl(lambda _e, _d: asyncio.sleep(0), ev, d), rl_msg, {}))
            self.assertIn("Слишком много запросов", ru_replies[-1])

            # _set_default_commands registers RU commands for all CIS locales (ru, uk, be, kk)
            reg_calls: list[tuple[list, object]] = []

            class _CmdBot:
                async def set_my_commands(self, cmds, language_code=None):
                    reg_calls.append((cmds, language_code))

            orig_bc = bot_mod.BotCommand
            bot_mod.BotCommand = lambda **kw: types.SimpleNamespace(**kw)
            try:
                asyncio.run(bot_mod._set_default_commands(_CmdBot()))
            finally:
                bot_mod.BotCommand = orig_bc
            registered_lcs = {lc for _cmds, lc in reg_calls}
            self.assertTrue({None, "en", "ru", "uk", "be", "kk"}.issubset(registered_lcs))
        finally:
            common.CONFIG.admin_ids = orig_admins
            clients.get_rpc = orig_cli_rpc

        # Site picker in RU mode renders Russian category names and sends lang="ru" to site.template_apply
        cat_edits: list[tuple[str, dict]] = []
        apply_calls: list[dict] = []
        _SITE_TPL = {
            "id": "t1", "key": "k1", "name": "Demo", "source": "gh",
            "category": "business", "category_ru": "Бизнес и корпоративные", "category_en": "Business",
        }

        class _SiteRuRpc:
            async def call(self, method, params):
                if method == "site.template_categories":
                    return [{"id": "business", "name": "Бизнес и корпоративные", "name_en": "Business", "count": 42}]
                if method == "site.template_list":
                    # Mirrors govlessctl _site_public(): category is the raw ASCII slug
                    return {"items": [dict(_SITE_TPL)], "page": 0, "pages": 1, "total": 1}
                if method == "site.template_get":
                    return {"template": dict(_SITE_TPL)}
                if method == "site.template_apply":
                    apply_calls.append(dict(params))
                    return {"job": {"id": "j1", "state": "done", "ok": True, "name": "Demo", "http_code": 200}}
                if method == "site.template_job":
                    return {"job": {"id": "j1", "state": "done", "ok": True, "name": "Demo", "http_code": 200}}
                return {}

        class _RuCall:
            def __init__(self, cid: str, data: str):
                self.id = cid
                self.data = data
                self.from_user = types.SimpleNamespace(id=777, language_code="ru")
                self.message = types.SimpleNamespace(
                    edit_text=lambda text, **kw: asyncio.sleep(0, result=cat_edits.append((text, kw))),
                )

            async def answer(self, *_a, **_kw):
                return None

        orig_admins = set(common.CONFIG.admin_ids)
        orig_site_rpc = self.site_mod.get_rpc
        orig_poll = self.site_mod.JOB_POLL_SECONDS
        try:
            common.CONFIG.admin_ids.add(777)
            self.site_mod.get_rpc = lambda: _SiteRuRpc()
            self.site_mod.JOB_POLL_SECONDS = 0.0

            asyncio.run(self.site_mod.cb_categories(_RuCall("cb-cat-ru", "st:cat")))
            self.assertIn("Категории шаблонов", cat_edits[-1][0])
            cat_btns = [b.kwargs["text"] for row in cat_edits[-1][1]["reply_markup"].kwargs["inline_keyboard"] for b in row]
            self.assertIn("Бизнес и корпоративные (42)", cat_btns)

            asyncio.run(self.site_mod.cb_list(_RuCall("cb-list-ru", "st:l:business:0")))
            self.assertIn("📂 Бизнес и корпоративные", cat_edits[-1][0])
            self.assertNotIn("📂 business", cat_edits[-1][0])

            asyncio.run(self.site_mod.cb_view(_RuCall("cb-view-ru", "st:v:k1:business:0")))
            self.assertIn("Категория: Бизнес и корпоративные", cat_edits[-1][0])
            self.assertNotIn("Категория: business", cat_edits[-1][0])
            tok = self.i18n.set_current_lang("ru")
            try:
                self.assertIn("Категория: Бизнес и корпоративные", self.site_mod._card_text(dict(_SITE_TPL)))
            finally:
                self.i18n.reset_current_lang(tok)
            tok = self.i18n.set_current_lang("en")
            try:
                self.assertIn("Category: Business", self.site_mod._card_text(dict(_SITE_TPL)))
            finally:
                self.i18n.reset_current_lang(tok)

            asyncio.run(self.site_mod.cb_apply(_RuCall("cb-app-ru", "st:a:k1")))
            self.assertEqual(len(apply_calls), 1)
            self.assertEqual(apply_calls[0]["lang"], "ru")
            self.assertIn("Шаблон установлен", cat_edits[-1][0])
        finally:
            common.CONFIG.admin_ids = orig_admins
            self.site_mod.get_rpc = orig_site_rpc
            self.site_mod.JOB_POLL_SECONDS = orig_poll

    def test_default_commands_follow_server_lang_bot_lang_and_start_sets_chat_commands(self) -> None:
        import asyncio
        import tempfile

        bot_mod = importlib.import_module("bot")

        def _run_defaults() -> tuple[dict, list]:
            reg: dict = {}
            deleted: list = []

            class _CmdBot:
                async def set_my_commands(self, cmds, language_code=None):
                    reg[language_code] = {c.command: c.description for c in cmds}

                async def delete_my_commands(self, language_code=None):
                    deleted.append(language_code)

            orig_bc = bot_mod.BotCommand
            bot_mod.BotCommand = lambda **kw: types.SimpleNamespace(**kw)
            try:
                asyncio.run(bot_mod._set_default_commands(_CmdBot()))
            finally:
                bot_mod.BotCommand = orig_bc
            return reg, deleted

        with tempfile.TemporaryDirectory() as td:
            seed = Path(td) / ".language"
            seed.write_text("ru\n", encoding="utf-8")
            os.environ["GOVLESS_BOT_LANG_FILES"] = str(seed)
            self.i18n.reset_caches_for_tests()

            # RU server, no BOT_LANG: default + CIS are RU, no EN-specific list (stale one deleted)
            reg, deleted = _run_defaults()
            self.assertEqual(reg[None]["start"], "Главное меню / статус")
            self.assertNotIn("en", reg)
            self.assertEqual(deleted, ["en"])
            for lc in ("ru", "uk", "be", "kk"):
                self.assertEqual(reg[lc]["site"], "Сайт-маскировка (Pro): статус / поиск")

            # BOT_LANG=en overrides the RU server seed for every locale
            os.environ["BOT_LANG"] = "en"
            self.i18n.reset_caches_for_tests()
            reg, deleted = _run_defaults()
            self.assertEqual(deleted, [])
            for lc in (None, "en", "ru", "uk", "be", "kk"):
                self.assertEqual(reg[lc]["start"], "Main menu / status", msg=f"lc={lc}")

            # BOT_LANG=ru on an EN server: every locale RU
            seed.write_text("en\n", encoding="utf-8")
            os.environ["BOT_LANG"] = "ru"
            self.i18n.reset_caches_for_tests()
            reg, _deleted = _run_defaults()
            for lc in (None, "en", "ru", "uk", "be", "kk"):
                self.assertEqual(reg[lc]["start"], "Главное меню / статус", msg=f"lc={lc}")

            # EN server, no BOT_LANG: EN default/en, RU for CIS locales
            os.environ.pop("BOT_LANG", None)
            self.i18n.reset_caches_for_tests()
            reg, deleted = _run_defaults()
            self.assertEqual(deleted, [])
            self.assertEqual(reg[None]["start"], "Main menu / status")
            self.assertEqual(reg["en"]["start"], "Main menu / status")
            self.assertEqual(reg["kk"]["start"], "Главное меню / статус")

            # /start for an admin applies per-chat commands in the resolved language
            seed.write_text("ru\n", encoding="utf-8")
            self.i18n.reset_caches_for_tests()
            aiogram_types = sys.modules["aiogram.types"]
            had_bc = hasattr(aiogram_types, "BotCommand")
            had_scope = hasattr(aiogram_types, "BotCommandScopeChat")
            orig_bc = getattr(aiogram_types, "BotCommand", None)
            orig_scope = getattr(aiogram_types, "BotCommandScopeChat", None)
            aiogram_types.BotCommand = lambda **kw: types.SimpleNamespace(**kw)
            aiogram_types.BotCommandScopeChat = lambda **kw: types.SimpleNamespace(**kw)
            chat_cmds: list = []
            order: list = []

            class _ChatBot:
                async def set_my_commands(self, commands, scope=None, **_kw):
                    order.append("commands")
                    chat_cmds.append(({c.command: c.description for c in commands}, scope))

            class _Msg:
                def __init__(self, uid: int, lc: str):
                    self.from_user = types.SimpleNamespace(id=uid, language_code=lc)

                async def answer(self, *_a, **_kw):
                    return None

            async def _fake_apply(_bot, target_admins=None):
                order.append("menu_button")

            async def _fake_render(_msg):
                order.append("render")

            orig_is_admin = self.start_mod.is_admin
            orig_apply = self.start_mod.h_webapp.apply_menu_buttons_once
            orig_render = self.start_mod.render_main_menu
            try:
                self.start_mod.is_admin = lambda _uid: True
                self.start_mod.h_webapp.apply_menu_buttons_once = _fake_apply
                self.start_mod.render_main_menu = _fake_render
                # EN Telegram client on an RU server -> RU per-chat commands
                asyncio.run(self.start_mod.cmd_start(_Msg(4242, "en"), _ChatBot()))
                self.assertEqual(order, ["menu_button", "commands", "render"])
                self.assertEqual(chat_cmds[-1][0]["start"], "Главное меню / статус")
                self.assertEqual(chat_cmds[-1][1].chat_id, 4242)
                # BOT_LANG=en -> EN per-chat commands even for a RU client
                os.environ["BOT_LANG"] = "en"
                self.i18n.reset_caches_for_tests()
                asyncio.run(self.start_mod.cmd_start(_Msg(4243, "ru"), _ChatBot()))
                self.assertEqual(chat_cmds[-1][0]["start"], "Main menu / status")
                self.assertEqual(chat_cmds[-1][1].chat_id, 4243)
            finally:
                self.start_mod.is_admin = orig_is_admin
                self.start_mod.h_webapp.apply_menu_buttons_once = orig_apply
                self.start_mod.render_main_menu = orig_render
                if had_bc:
                    aiogram_types.BotCommand = orig_bc
                else:
                    delattr(aiogram_types, "BotCommand")
                if had_scope:
                    aiogram_types.BotCommandScopeChat = orig_scope
                else:
                    delattr(aiogram_types, "BotCommandScopeChat")

    def test_bot_sources_py38_html_tag_parity_and_callback_lengths(self) -> None:
        import ast
        import re

        bot_files = sorted(BOT_DIR.rglob("*.py"))
        self.assertGreaterEqual(len(bot_files), 9)
        tag_re = re.compile(r"</?(?:b|code|i|pre)>")
        pick_checked = 0

        for path in bot_files:
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
            if path.name != "__init__.py":
                self.assertIn(
                    "from __future__ import annotations",
                    src,
                    msg=f"{path} missing future annotations for Python 3.8 compatibility",
                )
            self.assertNotIn("asyncio.to_thread", src, msg=f"{path} uses Python 3.9+ asyncio.to_thread")
            for node in ast.walk(tree):
                if hasattr(ast, "Match") and isinstance(node, ast.Match):
                    self.fail(f"{path} uses Python 3.10+ match/case")
                if isinstance(node, ast.Attribute) and node.attr in ("removeprefix", "removesuffix"):
                    self.fail(f"{path} uses Python 3.9+ str.{node.attr}")
                # Check static callback_data <= 64 UTF-8 bytes
                if isinstance(node, ast.keyword) and node.arg == "callback_data":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        self.assertLessEqual(
                            len(node.value.value.encode("utf-8")),
                            64,
                            msg=f"{path}: callback_data too long: {node.value.value!r}",
                        )
                # Check static + f-string pick(ru, en) pairs for non-empty strings & matching HTML tags
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "pick":
                    self.assertGreaterEqual(len(node.args), 2, msg=f"{path}:{node.lineno}: pick() needs 2 args")
                    ru_arg, en_arg = node.args[0], node.args[1]

                    def _extract_literal(expr):
                        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
                            return expr.value
                        if isinstance(expr, ast.JoinedStr):
                            return "".join(
                                v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "{}"
                                for v in expr.values
                            )
                        return None

                    ru_s = _extract_literal(ru_arg)
                    en_s = _extract_literal(en_arg)
                    if ru_s is not None and en_s is not None:
                        self.assertTrue(ru_s.strip(), msg=f"{path}:{node.lineno}: empty RU string")
                        self.assertTrue(en_s.strip(), msg=f"{path}:{node.lineno}: empty EN string")
                        ru_tags = tag_re.findall(ru_s)
                        en_tags = tag_re.findall(en_s)
                        self.assertEqual(
                            ru_tags,
                            en_tags,
                            msg=f"{path}:{node.lineno}: HTML tag mismatch RU={ru_tags} EN={en_tags}",
                        )
                        pick_checked += 1

        self.assertGreater(pick_checked, 40, "expected substantial pick(ru, en) coverage across bot handlers")

        # Verify bot._build_commands and i18n.COMMAND_SPECS stay identical
        bot_mod = importlib.import_module("bot")
        orig_bot_cmd = bot_mod.BotCommand
        aiogram_types = sys.modules["aiogram.types"]
        had_bc = hasattr(aiogram_types, "BotCommand")
        orig_types_bc = getattr(aiogram_types, "BotCommand", None)
        stub_bc = lambda **kw: types.SimpleNamespace(**kw)
        bot_mod.BotCommand = stub_bc
        aiogram_types.BotCommand = stub_bc
        try:
            for lng in ("ru", "en"):
                a = [(c.command, c.description) for c in bot_mod._build_commands(lng)]
                b = [(c.command, c.description) for c in self.i18n.build_bot_commands(lng)]
                self.assertEqual(a, b, msg=f"command list drift between bot.py and i18n.py for {lng}")
        finally:
            bot_mod.BotCommand = orig_bot_cmd
            if had_bc:
                aiogram_types.BotCommand = orig_types_bc
            else:
                delattr(aiogram_types, "BotCommand")


class V1510RegressionTests(unittest.TestCase):
    """Comprehensive v1.5.10 regression tests for Bot, Mini App, and Core."""

    def _load_real_confirm(self):
        import importlib.util

        name = "real_handlers_confirm_v1510"
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, BOT_DIR / "handlers" / "confirm.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
        return mod

    def test_v1510_bot_site_409_preview_url_and_empty_job_abort(self) -> None:
        import asyncio

        site_mod = importlib.import_module("handlers.site")

        # 1. Lite 409 (reason="pro_only") vs Busy 409 (job={...}) in EN and RU
        pro_err = _RpcError(409, "cover site is available in Pro mode only", {"reason": "pro_only"})
        busy_err = _RpcError(409, "a template change is already running", {"job": {"id": "j1", "state": "running"}})

        pro_en = site_mod._rpc_error_text("Apply failed", pro_err, lang="en")
        busy_en = site_mod._rpc_error_text("Apply failed", busy_err, lang="en")
        self.assertIn("Pro mode", pro_en)
        self.assertNotIn("already running", pro_en.lower())
        self.assertIn("already running", busy_en.lower())
        self.assertNotIn("Pro mode", busy_en)

        pro_ru = site_mod._rpc_error_text("Не удалось", pro_err, lang="ru")
        busy_ru = site_mod._rpc_error_text("Не удалось", busy_err, lang="ru")
        self.assertIn("Pro", pro_ru)
        self.assertNotIn("уже выполняется", pro_ru.lower())
        self.assertIn("уже выполняется", busy_ru.lower())

        # 2. Invalid preview_url filtered in _is_safe_http_url and _card_kb
        self.assertTrue(site_mod._is_safe_http_url("https://demo.example.test/p"))
        self.assertTrue(site_mod._is_safe_http_url("http://example.test"))
        for bad_url in (None, "", "javascript:alert(1)", "ftp://example.test", "https://bad url/x", "https://", "data:text/html,x"):
            self.assertFalse(site_mod._is_safe_http_url(bad_url), msg=f"should reject {bad_url!r}")
            kb_bad = site_mod._card_kb({"key": "k1", "preview_url": bad_url}, "business", 0)
            url_btns = [
                b.kwargs.get("url")
                for row in kb_bad.kwargs["inline_keyboard"]
                for b in row
                if b.kwargs.get("url")
            ]
            self.assertEqual(url_btns, [], msg=f"button leaked for {bad_url!r}")

        kb_good = site_mod._card_kb({"key": "k1", "preview_url": " https://demo.example.test/ok "}, "business", 0)
        url_btns_good = [
            b.kwargs.get("url")
            for row in kb_good.kwargs["inline_keyboard"]
            for b in row
            if b.kwargs.get("url")
        ]
        self.assertEqual(url_btns_good, ["https://demo.example.test/ok"])

        # 3. _apply_and_wait aborts cleanly on 2x empty-job 200 (not waiting JOB_MAX_WAIT)
        poll_count = 0
        edits: list[str] = []

        class _EmptyJobRpc:
            async def call(self, method, _params):
                nonlocal poll_count
                if method == "site.template_apply":
                    return {"job": {"id": "j42", "state": "running"}}
                if method == "site.template_job":
                    poll_count += 1
                    return {"job": None}
                return {}

        class _Msg:
            async def edit_text(self, text, **_kw):
                edits.append(text)

        class _Call:
            id = "cb-empty-job"
            data = "st:a:k1"
            from_user = types.SimpleNamespace(id=777)
            message = _Msg()

            async def answer(self, *_a, **_kw):
                return None

        orig_rpc = site_mod.get_rpc
        orig_poll = site_mod.JOB_POLL_SECONDS
        orig_max = site_mod.JOB_MAX_WAIT
        site_mod.get_rpc = lambda: _EmptyJobRpc()
        site_mod.JOB_POLL_SECONDS = 0.0
        site_mod.JOB_MAX_WAIT = 999.0
        try:
            asyncio.run(site_mod._apply_and_wait(_Call(), {"template_id": "t1"}, "Demo"))
        finally:
            site_mod.get_rpc = orig_rpc
            site_mod.JOB_POLL_SECONDS = orig_poll
            site_mod.JOB_MAX_WAIT = orig_max

        self.assertEqual(poll_count, 2)
        self.assertTrue(edits and "no longer tracked" in edits[-1], msg=edits)

    def test_v1510_bot_stale_confirm_cf_cancel_and_safe_edit_photo_fallback(self) -> None:
        import asyncio

        confirm_mod = self._load_real_confirm()
        uid = 915101
        common.PENDING.clear(uid)

        # 1. Stale callback (call.message=None) must NOT arm PENDING
        answers: list[tuple[object, dict]] = []

        class _StaleCall:
            id = "cb-stale-cf"
            data = "cl:del:1111"
            from_user = types.SimpleNamespace(id=uid)
            message = None

            async def answer(self, text=None, **kw):
                answers.append((text, kw))

        asyncio.run(
            confirm_mod.start_confirm(
                _StaleCall(),
                action_key="delete_client",
                context={"uuid": "11111111-1111-4111-8111-111111111111", "name": "alice"},
            )
        )
        self.assertIsNone(common.PENDING.get(uid))
        self.assertTrue(answers and answers[-1][1].get("show_alert") is True)

        # 2. Live start_confirm arms PENDING with cf:cancel button; cf:cancel clears PENDING
        sent_prompts: list[tuple[str, dict]] = []
        edited_msgs: list[tuple[str, dict]] = []

        class _LiveMsg:
            async def answer(self, text, **kw):
                sent_prompts.append((text, kw))

            async def edit_text(self, text, **kw):
                edited_msgs.append((text, kw))

        class _LiveCall:
            def __init__(self, cid: str, data: str):
                self.id = cid
                self.data = data
                self.from_user = types.SimpleNamespace(id=uid)
                self.message = _LiveMsg()

            async def answer(self, text=None, **kw):
                answers.append((text, kw))

        orig_admins = set(common.CONFIG.admin_ids)
        common.CONFIG.admin_ids.add(uid)
        try:
            asyncio.run(
                confirm_mod.start_confirm(
                    _LiveCall("cb-live-cf", "cl:del:1111"),
                    action_key="delete_client",
                    context={"uuid": "11111111-1111-4111-8111-111111111111", "name": "alice"},
                )
            )
            self.assertIsNotNone(common.PENDING.get(uid))
            prompt_cbs = [
                b.kwargs["callback_data"]
                for row in sent_prompts[-1][1]["reply_markup"].kwargs["inline_keyboard"]
                for b in row
            ]
            self.assertIn("cf:cancel", prompt_cbs)

            asyncio.run(confirm_mod.cb_confirm_cancel(_LiveCall("cb-cancel-1", "cf:cancel")))
            self.assertIsNone(common.PENDING.get(uid))
            self.assertIn("cancelled", edited_msgs[-1][0].lower())

            # Second cancel tap when already inactive
            asyncio.run(confirm_mod.cb_confirm_cancel(_LiveCall("cb-cancel-2", "cf:cancel")))
            self.assertIn("already", edited_msgs[-1][0].lower())
        finally:
            common.PENDING.clear(uid)
            common.CONFIG.admin_ids = orig_admins

        # 3. safe_edit_text photo/uneditable fallback vs unmodified no-op vs unexpected error
        photo_answers: list[tuple[str, dict]] = []

        class _PhotoMsg:
            async def edit_text(self, *_a, **_kw):
                raise RuntimeError("Telegram server says - Bad Request: there is no text in the message to edit")

            async def answer(self, text, **kw):
                photo_answers.append((text, kw))

        class _SameMsg:
            async def edit_text(self, *_a, **_kw):
                raise RuntimeError("Bad Request: message is not modified")

            async def answer(self, text, **kw):
                photo_answers.append(("SHOULD_NOT_CALL", kw))

        class _BrokenMsg:
            async def edit_text(self, *_a, **_kw):
                raise RuntimeError("Internal server error 500")

        self.assertTrue(asyncio.run(common.safe_edit_text(_PhotoMsg(), "<b>Updated</b>", parse_mode="HTML")))
        self.assertEqual(len(photo_answers), 1)
        self.assertEqual(photo_answers[0][0], "<b>Updated</b>")
        self.assertFalse(asyncio.run(common.safe_edit_text(_SameMsg(), "same")))
        self.assertEqual(len(photo_answers), 1)
        with self.assertRaises(RuntimeError):
            asyncio.run(common.safe_edit_text(_BrokenMsg(), "boom"))

    def test_v1510_bot_clients_link_pagination_edit_help_and_qr_split(self) -> None:
        import asyncio

        uid = 915102
        cid = "11111111-2222-4333-8444-555555555555"
        ckey = cid.replace("-", "")
        rpc_calls: list[tuple[str, dict]] = []
        sent_msgs: list[tuple[str, dict]] = []
        edited_msgs: list[tuple[str, dict]] = []
        cb_answers: list[tuple[object, dict]] = []

        class _Msg:
            async def answer(self, text, **kw):
                sent_msgs.append((text, kw))

            async def edit_text(self, text, **kw):
                edited_msgs.append((text, kw))

        class _Call:
            def __init__(self, cid_s: str, data: str):
                self.id = cid_s
                self.data = data
                self.from_user = types.SimpleNamespace(id=uid)
                self.message = _Msg()

            async def answer(self, text=None, **kw):
                cb_answers.append((text, kw))

        qr_response: dict = {"link": ""}

        class _ClientsRpc:
            async def call(self, method, params):
                rpc_calls.append((method, dict(params)))
                if method == "client.list":
                    return [{"uuid": cid, "name": "alice", "enabled": True, "link": ""}]
                if method == "client.qr":
                    return dict(qr_response)
                return {}

        orig_admins = set(common.CONFIG.admin_ids)
        orig_rpc = clients.get_rpc
        orig_png = clients._render_qr_png
        common.CONFIG.admin_ids.add(uid)
        clients.get_rpc = lambda: _ClientsRpc()
        clients._render_qr_png = lambda _link: asyncio.sleep(0, result=None)
        try:
            # 1. cb_link passes prefer_subscription=False and alerts when link is empty
            asyncio.run(clients.cb_link(_Call("cb-link-empty", f"cl:link:{ckey}:2")))
            qr_call = next(p for m, p in rpc_calls if m == "client.qr")
            self.assertEqual(qr_call, {"uuid": cid, "prefer_subscription": False})
            self.assertEqual(sent_msgs, [])
            self.assertTrue(cb_answers and cb_answers[-1][1].get("show_alert") is True)
            self.assertIn("not available", str(cb_answers[-1][0]).lower())

            # Non-empty link from client.qr is sent
            qr_response.update({"link": "vless://alice@example.test:443#alice"})
            asyncio.run(clients.cb_link(_Call("cb-link-ok", f"cl:link:{ckey}:2")))
            self.assertEqual(len(sent_msgs), 1)
            self.assertIn("vless://alice@example.test:443#alice", sent_msgs[-1][0])

            # 2. Client card pagination & cb_edit_help Back -> cl:c:<key>:2 and cl:l:2
            card_kb = clients._card_kb(
                {"uuid": cid, "enabled": True, "link": "vless://x", "sub_url": "https://x/sub/1"},
                page=2,
            )
            card_cbs = [
                b.kwargs["callback_data"]
                for row in card_kb.kwargs["inline_keyboard"]
                for b in row
            ]
            self.assertIn(f"cl:edit:{ckey}:2", card_cbs)
            self.assertIn("cl:l:2", card_cbs)

            asyncio.run(clients.cb_edit_help(_Call("cb-edit-2", f"cl:edit:{ckey}:2")))
            edit_cbs = [
                b.kwargs["callback_data"]
                for row in edited_msgs[-1][1]["reply_markup"].kwargs["inline_keyboard"]
                for b in row
            ]
            self.assertIn(f"cl:c:{ckey}:2", edit_cbs)
            self.assertIn("cl:l:2", edit_cbs)

            # 3. Text QR >4096 split into 2 messages when QR alone fits <=4096
            sent_msgs.clear()
            qr_response.clear()
            qr_response.update({
                "qr_text": "#" * 3800,
                "link": "vless://" + ("a" * 450),
                "kind": "vless",
            })
            asyncio.run(clients._send_qr(_Call("cb-qr-split", f"cl:qrv:{ckey}:1"), prefer_subscription=False))
            self.assertEqual(len(sent_msgs), 2)
            self.assertTrue(all(len(t) <= 4096 for t, _ in sent_msgs))
            self.assertIn("<pre>", sent_msgs[0][0])
            self.assertIn("vless://", sent_msgs[1][0])
            self.assertIsNotNone(sent_msgs[1][1].get("reply_markup"))

            # 4. Text QR >4096 alone falls back to link-only message <=4096
            sent_msgs.clear()
            qr_response.update({"qr_text": "#" * 4300, "link": "vless://short", "kind": "vless"})
            asyncio.run(clients._send_qr(_Call("cb-qr-huge", f"cl:qrv:{ckey}:1"), prefer_subscription=False))
            self.assertEqual(len(sent_msgs), 1)
            self.assertLessEqual(len(sent_msgs[0][0]), 4096)
            self.assertIn("vless://short", sent_msgs[0][0])
            self.assertNotIn("<pre>", sent_msgs[0][0])
        finally:
            common.CONFIG.admin_ids = orig_admins
            clients.get_rpc = orig_rpc
            clients._render_qr_png = orig_png

    def test_v1510_bot_menu_ssh_back_tls_non_tcp_start_outage_and_plurals(self) -> None:
        import asyncio

        i18n_mod = importlib.import_module("i18n")
        start_mod = importlib.import_module("handlers.start")
        uid = 915103

        # 1. m:ssh:mode Back -> m:vpn; m:ssh:repair Back -> m:manage
        edits: list[tuple[str, dict]] = []

        class _Msg:
            async def edit_text(self, text, **kw):
                edits.append((text, kw))

        class _Call:
            def __init__(self, cid_s: str, data: str):
                self.id = cid_s
                self.data = data
                self.from_user = types.SimpleNamespace(id=uid)
                self.message = _Msg()

            async def answer(self, *_a, **_kw):
                return None

        orig_admins = set(common.CONFIG.admin_ids)
        common.CONFIG.admin_ids.add(uid)
        try:
            asyncio.run(menu.cb_ssh_only(_Call("cb-ssh-mode", "m:ssh:mode")))
            mode_cbs = [
                b.kwargs["callback_data"]
                for row in edits[-1][1]["reply_markup"].kwargs["inline_keyboard"]
                for b in row
            ]
            self.assertIn("m:vpn", mode_cbs)
            self.assertNotIn("m:manage", mode_cbs)

            asyncio.run(menu.cb_ssh_only(_Call("cb-ssh-rep", "m:ssh:repair")))
            rep_cbs = [
                b.kwargs["callback_data"]
                for row in edits[-1][1]["reply_markup"].kwargs["inline_keyboard"]
                for b in row
            ]
            self.assertIn("m:manage", rep_cbs)
        finally:
            common.CONFIG.admin_ids = orig_admins

        # 2. Non-TCP _tls_view omits "+ Vision" in text and buttons
        for tr in ("xhttp", "grpc"):
            txt, kb = menu._tls_view({
                "available": True,
                "mode": "pro",
                "domain": "vpn.example.test",
                "transport": tr,
                "tls_version": "1.2-1.3",
                "vision": True,
            })
            self.assertNotIn("Vision", txt, msg=f"transport={tr} leaked Vision in text")
            btn_labels = [b.kwargs["text"] for row in kb.kwargs["inline_keyboard"] for b in row]
            self.assertFalse(any("Vision" in lbl for lbl in btn_labels), msg=f"transport={tr} leaked Vision in buttons: {btn_labels}")
        tcp_txt, tcp_kb = menu._tls_view({
            "available": True,
            "mode": "pro",
            "domain": "vpn.example.test",
            "transport": "tcp",
            "tls_version": "1.2-1.3",
            "vision": True,
        })
        self.assertIn("Vision", tcp_txt)
        self.assertTrue(any("Vision" in b.kwargs["text"] for row in tcp_kb.kwargs["inline_keyboard"] for b in row))

        # 3. /start daemon outage reply (does NOT tell user bot is unclaimed)
        start_replies: list[str] = []

        class _StartMsg:
            def __init__(self, lc: str):
                self.from_user = types.SimpleNamespace(id=555777, language_code=lc)

            async def answer(self, text, **_kw):
                start_replies.append(text)

        class _DownRpc:
            async def call(self, _method, _params):
                raise _RpcTransportError("daemon socket gone")

        orig_admins = set(common.CONFIG.admin_ids)
        orig_start_rpc = start_mod.get_rpc
        common.CONFIG.admin_ids = set()
        start_mod.get_rpc = lambda: _DownRpc()
        try:
            asyncio.run(start_mod.cmd_start(_StartMsg("en"), object()))
            self.assertIn("temporarily unavailable", start_replies[-1].lower())
            self.assertNotIn("ADMIN_CLAIM_TOKEN", start_replies[-1])

            asyncio.run(start_mod.cmd_start(_StartMsg("ru"), object()))
            self.assertIn("временно недоступна", start_replies[-1].lower())
            self.assertNotIn("ADMIN_CLAIM_TOKEN", start_replies[-1])
        finally:
            common.CONFIG.admin_ids = orig_admins
            start_mod.get_rpc = orig_start_rpc

        # 4. RU/EN pluralization helpers
        ru_cases = [
            (0, "клиентов"), (1, "клиент"), (2, "клиента"), (4, "клиента"), (5, "клиентов"),
            (11, "клиентов"), (12, "клиентов"), (14, "клиентов"),
            (21, "клиент"), (22, "клиента"), (25, "клиентов"),
            (101, "клиент"), (111, "клиентов"), ("bad", "клиентов"),
        ]
        for n, expected in ru_cases:
            self.assertEqual(i18n_mod.plural_ru(n, "клиент", "клиента", "клиентов"), expected, msg=f"n={n}")
        for n, expected in ((0, "clients"), (1, "client"), (2, "clients"), (-1, "client"), (None, "clients")):
            self.assertEqual(i18n_mod.plural_en(n, "client", "clients"), expected, msg=f"n={n}")

    def test_v1510_bot_i18n_no_bleed_and_notify_watcher_bilingual_and_truncation_reset(self) -> None:
        import asyncio
        import builtins
        import json
        import tempfile

        i18n_mod = importlib.import_module("i18n")
        _sm, _xm, _mm, _am, webapp_mod, _rr = _load_control_plane_modules()

        orig_langs_file = os.environ.get("GOVLESS_BOT_LANGS_FILE")
        orig_lang_files = os.environ.get("GOVLESS_BOT_LANG_FILES")
        orig_bot_lang = os.environ.get("BOT_LANG")
        orig_q = webapp_mod.NOTIFY_QUEUE
        orig_tpl = webapp_mod.NOTIFY_PREFS_TEMPLATE
        orig_poll = webapp_mod.NOTIFY_POLL_SECONDS
        orig_refresh = webapp_mod.refresh_admins
        orig_admins = set(common.CONFIG.admin_ids)
        orig_offset = webapp_mod._notify_offset
        try:
            with tempfile.TemporaryDirectory() as td:
                prefs_path = Path(td) / "bot_langs.json"
                os.environ["GOVLESS_BOT_LANGS_FILE"] = str(prefs_path)
                os.environ["GOVLESS_BOT_LANG_FILES"] = ""
                os.environ.pop("BOT_LANG", None)
                i18n_mod.reset_caches_for_tests()

                # 1. resolve_lang(uid=...) must NOT bleed CURRENT_LANG from another user's context
                tok = i18n_mod.set_current_lang("ru")
                try:
                    self.assertEqual(i18n_mod.resolve_lang(), "ru")
                    self.assertEqual(i18n_mod.resolve_lang(uid=808001), "en")
                finally:
                    i18n_mod.reset_current_lang(tok)

                # 2. notify_watcher sends message_ru to RU admin and message_en to EN admin
                self.assertTrue(i18n_mod.set_saved_user_lang(1001, "ru"))
                self.assertTrue(i18n_mod.set_saved_user_lang(1002, "en"))
                qpath = Path(td) / "notify.queue"
                qpath.write_text(
                    json.dumps({
                        "event": "client_added",
                        "message": "fallback",
                        "message_ru": "Добавлен <alice> & ok",
                        "message_en": "Added <alice> & ok",
                    }) + "\n",
                    encoding="utf-8",
                )
                delivered: dict[int, str] = {}

                class _FakeBot:
                    async def send_message(self, chat_id, text, **_kw):
                        delivered[chat_id] = text
                        if len(delivered) >= 2:
                            raise asyncio.CancelledError()

                webapp_mod.NOTIFY_QUEUE = str(qpath)
                webapp_mod.NOTIFY_PREFS_TEMPLATE = str(Path(td) / "notify.{tg}.json")
                webapp_mod.NOTIFY_POLL_SECONDS = 0.0
                webapp_mod.refresh_admins = lambda **_k: asyncio.sleep(0)
                common.CONFIG.admin_ids = {1001, 1002}
                try:
                    asyncio.run(webapp_mod.notify_watcher(_FakeBot()))
                except asyncio.CancelledError:
                    pass

                self.assertEqual(delivered.get(1001), "Добавлен &lt;alice&gt; &amp; ok")
                self.assertEqual(delivered.get(1002), "Added &lt;alice&gt; &amp; ok")

                # 3. _drain_queue read-only fallback resets _notify_offset when queue truncates/shrinks
                long_line = json.dumps({"event": "manual", "message": "A" * 120}) + "\n"
                short_line = json.dumps({"event": "manual", "message": "short"}) + "\n"
                qpath.write_text(long_line, encoding="utf-8")
                webapp_mod._notify_offset = 0

                real_open = builtins.open

                def _ro_open(file, mode="r", *args, **kwargs):
                    if str(file) == str(qpath) and "r+" in mode:
                        raise PermissionError("read-only queue")
                    return real_open(file, mode, *args, **kwargs)

                builtins.open = _ro_open
                try:
                    items1 = webapp_mod._drain_queue()
                    self.assertEqual([i["message"] for i in items1], ["A" * 120])
                    self.assertGreater(webapp_mod._notify_offset, len(short_line))
                    # Simulate daemon truncating/rotating file to smaller payload
                    qpath.write_text(short_line, encoding="utf-8")
                    items2 = webapp_mod._drain_queue()
                    self.assertEqual([i["message"] for i in items2], ["short"])
                    self.assertEqual(webapp_mod._notify_offset, len(short_line.encode("utf-8")))
                finally:
                    builtins.open = real_open
        finally:
            if orig_langs_file is None:
                os.environ.pop("GOVLESS_BOT_LANGS_FILE", None)
            else:
                os.environ["GOVLESS_BOT_LANGS_FILE"] = orig_langs_file
            if orig_lang_files is None:
                os.environ.pop("GOVLESS_BOT_LANG_FILES", None)
            else:
                os.environ["GOVLESS_BOT_LANG_FILES"] = orig_lang_files
            if orig_bot_lang is None:
                os.environ.pop("BOT_LANG", None)
            else:
                os.environ["BOT_LANG"] = orig_bot_lang
            i18n_mod.reset_caches_for_tests()
            webapp_mod.NOTIFY_QUEUE = orig_q
            webapp_mod.NOTIFY_PREFS_TEMPLATE = orig_tpl
            webapp_mod.NOTIFY_POLL_SECONDS = orig_poll
            webapp_mod.refresh_admins = orig_refresh
            common.CONFIG.admin_ids = orig_admins
            webapp_mod._notify_offset = orig_offset

    def test_v1510_webapp_server_py_errors_and_timeout(self) -> None:
        import http.client
        import importlib.util
        import json
        import socket
        import tempfile
        import threading

        srv_spec = importlib.util.spec_from_file_location(
            "govless_webapp_server_v1510", ROOT / "phase-a" / "webapp" / "server.py"
        )
        assert srv_spec and srv_spec.loader
        srv_mod = importlib.util.module_from_spec(srv_spec)
        srv_spec.loader.exec_module(srv_mod)

        # 1. Handler socket timeout == 30
        self.assertEqual(srv_mod.WebAppHandler.timeout, 30)

        # 2. _proxy_to_daemon catches http.client.HTTPException -> 503 JSON
        orig_conn_cls = srv_mod.UnixHTTPConnection

        class _BrokenHttpConn:
            def __init__(self, *_a, **_kw):
                pass

            def request(self, *_a, **_kw):
                return None

            def getresponse(self):
                raise http.client.RemoteDisconnected("daemon dropped connection")

            def close(self):
                return None

        srv_mod.UnixHTTPConnection = _BrokenHttpConn
        try:
            status, body, ctype = srv_mod._proxy_to_daemon(
                "POST", "/rpc", b"{}", "/tmp/fake.sock", 5.0, "application/json"
            )
            self.assertEqual(status, 503)
            self.assertEqual(ctype, "application/json")
            parsed = json.loads(body.decode("utf-8"))
            self.assertEqual(parsed["error"]["code"], 503)
        finally:
            srv_mod.UnixHTTPConnection = orig_conn_cls

        # 3. Live HTTP checks: GET /api/rpc -> 405 JSON+Allow; 400 & 413 JSON without CSP
        dist_dir = str(ROOT / "phase-a" / "webapp" / "dist")
        with tempfile.TemporaryDirectory() as td:
            handler_cls = srv_mod.make_handler_class(dist_dir, os.path.join(td, "no.sock"))
            httpd = srv_mod.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                def _http(method: str, path: str, body: bytes | None = None, headers: dict | None = None):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        conn.request(method, path, body=body, headers=headers or {})
                        resp = conn.getresponse()
                        raw = resp.read()
                        return resp.status, dict(resp.getheaders()), raw
                    finally:
                        conn.close()

                # GET /api/rpc -> 405 JSON + Allow: POST, no CSP
                st, hdrs, raw = _http("GET", "/api/rpc")
                self.assertEqual(st, 405)
                self.assertEqual(hdrs.get("Allow"), "POST")
                self.assertEqual(hdrs.get("Content-Type"), "application/json")
                self.assertNotIn("Content-Security-Policy", hdrs)
                self.assertEqual(json.loads(raw.decode())["error"]["code"], 405)

                # Invalid JSON object -> 400 JSON, no CSP
                st, hdrs, raw = _http("POST", "/api/rpc", b"[1,2]", {"Content-Type": "application/json"})
                self.assertEqual(st, 400)
                self.assertEqual(hdrs.get("Content-Type"), "application/json")
                self.assertNotIn("Content-Security-Policy", hdrs)
                self.assertEqual(json.loads(raw.decode())["error"]["code"], 400)

                # Raw socket for non-numeric Content-Length (400) and huge Content-Length (413)
                def _raw_post(cl_val: str) -> tuple[int, dict[str, str], bytes]:
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                        req = (
                            f"POST /api/rpc HTTP/1.1\r\n"
                            f"Host: 127.0.0.1:{port}\r\n"
                            f"Content-Type: application/json\r\n"
                            f"Content-Length: {cl_val}\r\n"
                            f"Connection: close\r\n\r\n"
                        ).encode("ascii")
                        s.sendall(req)
                        chunks = []
                        while True:
                            buf = s.recv(4096)
                            if not buf:
                                break
                            chunks.append(buf)
                    raw_resp = b"".join(chunks)
                    head, _, body_b = raw_resp.partition(b"\r\n\r\n")
                    lines = head.decode("iso-8859-1").split("\r\n")
                    code = int(lines[0].split()[1])
                    hmap = {}
                    for ln in lines[1:]:
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            hmap[k.strip()] = v.strip()
                    return code, hmap, body_b

                st400, h400, b400 = _raw_post("not-a-number")
                self.assertEqual(st400, 400)
                self.assertEqual(h400.get("Content-Type"), "application/json")
                self.assertNotIn("Content-Security-Policy", h400)
                self.assertEqual(json.loads(b400.decode())["error"]["code"], 400)

                st413, h413, b413 = _raw_post(str(srv_mod.MAX_BODY + 1))
                self.assertEqual(st413, 413)
                self.assertEqual(h413.get("Content-Type"), "application/json")
                self.assertNotIn("Content-Security-Policy", h413)
                self.assertEqual(json.loads(b413.decode())["error"]["code"], 413)
            finally:
                httpd.shutdown()
                httpd.server_close()

    def test_v1510_webapp_app_js_node_vm_fixes(self) -> None:
        import json
        import shutil
        import subprocess

        if not shutil.which("node"):
            self.skipTest("node not available")

        dist_dir = ROOT / "phase-a" / "webapp" / "dist"
        style_css = (dist_dir / "style.css").read_text(encoding="utf-8")
        self.assertIn("#0c1322", style_css)

        probe = f"""
        const fs = require("fs"), vm = require("vm");
        const dist = {json.dumps(str(dist_dir))};
        const MockReact = {{
          createElement: (type, props, ...children) => ({{ type, props: props || {{}}, children: children.flat() }}),
          Fragment: "Fragment",
          useState: (init) => [typeof init === "function" ? init() : init, () => {{}}],
          useRef: (init) => ({{ current: init }}),
          useEffect: () => {{}},
        }};
        const ctx = vm.createContext({{
          console, setTimeout, clearTimeout, setInterval, clearInterval, URL, Date, Math, JSON, Error, TypeError, Set,
          Number, String, Boolean, Promise, Object, Array, RegExp, parseFloat, isNaN, isFinite,
          AbortController: function() {{ this.signal = {{}}; this.abort = () => {{}}; }},
          React: MockReact,
          ReactDOM: {{ createRoot: () => ({{ render: () => {{}} }}) }},
          window: {{
            React: MockReact,
            location: {{ hash: "#/" }},
            addEventListener: () => {{}},
            removeEventListener: () => {{}},
            matchMedia: () => ({{ matches: false, addEventListener: () => {{}} }}),
          }},
          document: {{
            documentElement: {{ style: {{}}, setAttribute: () => {{}} }},
            body: {{}},
            getElementById: () => ({{}}),
            addEventListener: () => {{}},
            removeEventListener: () => {{}},
          }},
          localStorage: {{ getItem: () => null, setItem: () => {{}} }},
          navigator: {{ language: "en-US" }},
          fetch: async () => ({{ ok: true, status: 200, json: async () => ({{ result: {{}} }}) }}),
        }});
        ctx.self = ctx.window; ctx.globalThis = ctx;
        const src = fs.readFileSync(dist + "/app.js", "utf8").replace(/ReactDOM\\.createRoot[\\s\\S]*$/, "");
        vm.runInContext(src, ctx);
        const api = vm.runInContext("({{ detectLang, pickConfirmDesc, parentRouteForHash, Avatar, btn, DEFAULT_TOKENS }})", ctx);
        const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};

        // 1. detectLang: CIS -> ru, non-CIS / regional EN -> en
        for (const c of ["ru", "ru-RU", "RU_ru", "uk-UA", "be_BY", "kk", "kk-KZ", ""]) {{
          assert(api.detectLang(c) === "ru", "expected ru for " + JSON.stringify(c));
        }}
        for (const c of ["en", "en-US", "en_GB", "de-DE", "fr", "zh-CN", "tr"]) {{
          assert(api.detectLang(c) === "en", "expected en for " + JSON.stringify(c));
        }}

        // 2. pickConfirmDesc: description_ru/en, description_is_default, bilingual " / ", legacy Cyrillic in EN
        assert(api.pickConfirmDesc({{ description_ru: "Удалить?", description_en: "Delete?" }}, "fb", "ru") === "Удалить?", "ru localized");
        assert(api.pickConfirmDesc({{ description_ru: "Удалить?", description_en: "Delete?" }}, "fb", "en") === "Delete?", "en localized");
        assert(api.pickConfirmDesc({{ description: "ACT requires typed confirmation", description_is_default: true }}, "custom-fb", "en") === "custom-fb", "default flag fallback");
        assert(api.pickConfirmDesc({{ description: "Русский текст / English text" }}, "fb", "ru") === "Русский текст", "bilingual ru split");
        assert(api.pickConfirmDesc({{ description: "Русский текст / English text" }}, "fb", "en") === "English text", "bilingual en split");
        assert(api.pickConfirmDesc({{ description: "Только русский текст" }}, "en-fb", "en") === "en-fb", "legacy Cyrillic in en falls back");

        // 3. parentRouteForHash
        assert(api.parentRouteForHash("#/") === null, "root -> null");
        assert(api.parentRouteForHash("") === null, "empty -> null");
        assert(api.parentRouteForHash("#") === null, "hash -> null");
        assert(api.parentRouteForHash("#/clients/1111-2222") === "#/clients", "client detail -> clients");
        assert(api.parentRouteForHash("#/clients/1111?tab=qr") === "#/clients", "client detail with query -> clients");
        assert(api.parentRouteForHash("#/inbounds/3") === "#/inbounds", "inbound detail -> inbounds");
        assert(api.parentRouteForHash("#/clients") === "#/", "clients list -> root");
        assert(api.parentRouteForHash("#/site") === "#/", "site -> root");

        // 4. Avatar hsl + "---" -> "?"
        const avDash = api.Avatar({{ T: api.DEFAULT_TOKENS.D2, name: "---", hue: 210 }});
        assert(avDash.props.style.background === "hsl(210 38% 45%)", "unexpected Avatar hsl: " + avDash.props.style.background);
        assert(avDash.children[0] === "?", "expected ? for ---, got " + JSON.stringify(avDash.children));
        const avDef = api.Avatar({{ T: api.DEFAULT_TOKENS.L5, name: "Alice Bob" }});
        assert(avDef.props.style.background === "hsl(145 38% 45%)", "default hue 145");
        assert(avDef.children[0] === "AB", "expected AB, got " + JSON.stringify(avDef.children));

        // 5. D2 danger button contrast (#0c1322) vs L5 (#fff)
        assert(api.btn(api.DEFAULT_TOKENS.D2, "danger").color === "#0c1322", "D2 danger text must be #0c1322");
        assert(api.btn(api.DEFAULT_TOKENS.L5, "danger").color === "#fff", "L5 danger text must be #fff");
        console.log("OK");
        """
        res = subprocess.run(["node", "-e", probe], capture_output=True, text=True, timeout=15)
        self.assertEqual(res.returncode, 0, msg=res.stderr or res.stdout)
        self.assertIn("OK", res.stdout)

    def test_v1510_core_methods_regressions(self) -> None:
        import asyncio
        import json
        import tempfile

        state_mod, _xui_mod, methods_mod, *_ = _load_control_plane_modules()

        with tempfile.TemporaryDirectory() as td:
            sdb = state_mod.StateDB(str(Path(td) / "state.db"))

            class _StubXui:
                url = "http://127.0.0.1:2053"
                _logged_in_at = 1.0
                _creds_from_disk = False

                def _apply_creds(self, _c):
                    return None

                async def close(self):
                    return None

            m = methods_mod.Methods(state=sdb, xui=_StubXui(), bot_env={})
            m._etc_dir = td
            qpath = Path(td) / "notify.queue"

            orig_notify_q = methods_mod.NOTIFY_QUEUE
            orig_cfg = methods_mod._read_config_json
            orig_site_to = methods_mod.SITE_JOB_TIMEOUT
            orig_subproc = methods_mod.asyncio.create_subprocess_exec
            orig_run_exec = methods_mod._run_exec
            orig_named = methods_mod.TUNNEL_URL_NAMED_FILE
            orig_quick = methods_mod.TUNNEL_URL_FILE
            orig_cat_path = methods_mod._site_catalog_path
            orig_systemctl = methods_mod._systemctl_active
            orig_proc = methods_mod._proc_running
            orig_xver = methods_mod._xray_version
            orig_pver = methods_mod._xui_panel_version
            orig_inb = methods_mod.read_inbounds_from_db
            orig_val_bak = m._validate_backup_restore_path
            methods_mod.NOTIFY_QUEUE = str(qpath)
            try:
                # 1. Bilingual _notify JSONL + notify_admins forwarding
                asyncio.run(m._notify("client_added", "ru_fallback", message_ru="RU msg", message_en="EN msg"))
                asyncio.run(m.notify_admins({"message": "m0", "message_ru": "M_RU", "message_en": "M_EN"}, {"tg_id": "1"}))
                q_lines = [json.loads(ln) for ln in qpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertEqual(q_lines[0]["message_ru"], "RU msg")
                self.assertEqual(q_lines[0]["message_en"], "EN msg")
                self.assertEqual(q_lines[1]["message_ru"], "M_RU")
                self.assertEqual(q_lines[1]["message_en"], "M_EN")

                # 2. _site_job_run timeout & spawn audit + bilingual notify
                qpath.write_text("", encoding="utf-8")
                methods_mod.SITE_JOB_TIMEOUT = 0.05

                class _HangProc:
                    pid = 999999

                    async def communicate(self):
                        await asyncio.sleep(5)
                        return b"", b""

                    def kill(self):
                        return None

                    async def wait(self):
                        return -9

                async def _spawn_hang(*_a, **_kw):
                    return _HangProc()

                methods_mod.asyncio.create_subprocess_exec = _spawn_hang
                tjob = {"id": "j-to", "state": "running", "action": "apply", "target": "t1", "name": "T1", "admin_tg": "42", "lang": "ru"}
                asyncio.run(m._site_job_run(tjob, "/opt/govless-installer/govless.sh", ["--site-template-apply", "t1"]))
                self.assertEqual(tjob["error_code"], "timeout")

                async def _spawn_boom(*_a, **_kw):
                    raise OSError("exec denied")

                methods_mod.asyncio.create_subprocess_exec = _spawn_boom
                sjob = {"id": "j-sp", "state": "running", "action": "apply", "target": "t2", "name": "T2", "admin_tg": "42", "lang": "en"}
                asyncio.run(m._site_job_run(sjob, "/opt/govless-installer/govless.sh", ["--site-template-apply", "t2"]))
                self.assertEqual(sjob["error_code"], "spawn")

                site_notifs = [json.loads(ln) for ln in qpath.read_text(encoding="utf-8").splitlines() if ln.strip()]
                self.assertEqual(len(site_notifs), 2)
                self.assertIn("таймаут", site_notifs[0]["message_ru"])
                self.assertIn("timeout", site_notifs[0]["message_en"])
                self.assertIn("ошибка запуска", site_notifs[1]["message_ru"])
                self.assertIn("spawn error", site_notifs[1]["message_en"])
                audit_rows = sdb.conn.execute(
                    "SELECT action, after_json FROM govless_audit WHERE action='site.template_result'"
                ).fetchall()
                audit_codes = {json.loads(r["after_json"])["error_code"] for r in audit_rows}
                self.assertTrue({"timeout", "spawn"}.issubset(audit_codes))

                # 3. _issue_confirm description_ru/description_en/description_is_default
                with self.assertRaises(methods_mod.MethodError) as c1:
                    m._issue_confirm("ACT", "t", "ACT t", description_ru="RU D", description_en="EN D")
                self.assertEqual(c1.exception.code, 412)
                self.assertEqual(c1.exception.data["description_ru"], "RU D")
                self.assertEqual(c1.exception.data["description_en"], "EN D")
                self.assertEqual(c1.exception.data["description"], "RU D / EN D")
                self.assertNotIn("description_is_default", c1.exception.data)

                with self.assertRaises(methods_mod.MethodError) as c2:
                    m._issue_confirm("ACT2", "t", "ACT2 t")
                self.assertEqual(c2.exception.code, 412)
                self.assertTrue(c2.exception.data.get("description_is_default"))

                # 4. Lite site.template_apply 409 {"reason": "pro_only"}
                methods_mod._read_config_json = lambda: {"mode": "lite"}
                with self.assertRaises(methods_mod.MethodError) as c409:
                    asyncio.run(m.site_template_apply({"stub": True}, {"tg_id": "1"}))
                self.assertEqual(c409.exception.code, 409)
                self.assertEqual(c409.exception.data, {"reason": "pro_only"})

                # 5. repair.run & backup.restore rc==0 merge stdout+stderr into stdout and stderr==""
                async def _ok_repair(_cmd, *, timeout=30.0):
                    return 0, "\x1b[32mrepaired-ok\x1b[0m\n", "stderr-note\n"

                methods_mod._run_exec = _ok_repair
                rep_res = asyncio.run(m.repair_run({}, {"tg_id": "1"}))
                self.assertTrue(rep_res["ok"])
                self.assertIn("repaired-ok", rep_res["stdout"])
                self.assertIn("stderr-note", rep_res["stdout"])
                self.assertEqual(rep_res["stderr"], "")

                bak_f = Path(td) / "govless-test.tgz"
                bak_f.write_bytes(b"tgz")
                m._validate_backup_restore_path = lambda _p: str(bak_f)
                with self.assertRaises(methods_mod.MethodError) as br_cf:
                    asyncio.run(m.backup_restore({"path": str(bak_f)}, {"tg_id": "1"}))
                self.assertEqual(br_cf.exception.code, 412)
                br_tok = br_cf.exception.data["confirm_token"]
                br_str = br_cf.exception.data["confirm"]

                class _OkRestoreProc:
                    returncode = 0

                    async def communicate(self):
                        return b"\x1b[32mrestored-ok\x1b[0m\n", b"restore-stderr-note\n"

                async def _spawn_restore(*_a, **_kw):
                    return _OkRestoreProc()

                methods_mod.asyncio.create_subprocess_exec = _spawn_restore
                br_res = asyncio.run(
                    m.backup_restore({"path": str(bak_f), "confirm_token": br_tok, "confirm": br_str}, {"tg_id": "1"})
                )
                self.assertTrue(br_res["ok"])
                self.assertIn("restored-ok", br_res["stdout"])
                self.assertIn("restore-stderr-note", br_res["stdout"])
                self.assertEqual(br_res["stderr"], "")

                # 6. tunnel_url_get ?v= / &v= on named and quick
                named_f = Path(td) / "tunnel.url.named"
                quick_f = Path(td) / "tunnel.url"
                methods_mod.TUNNEL_URL_NAMED_FILE = str(named_f)
                methods_mod.TUNNEL_URL_FILE = str(quick_f)
                methods_mod._read_config_json = lambda: {"mode": "lite"}

                named_f.write_text("https://app.example.test\n", encoding="utf-8")
                res_named = asyncio.run(m.tunnel_url_get({}, {"tg_id": "1"}))
                self.assertEqual(res_named["source"], "named")
                self.assertEqual(res_named["url"], f"https://app.example.test?v={methods_mod.WEBAPP_CACHE_BUST}")

                named_f.unlink()
                quick_f.write_text("https://abc.trycloudflare.com/app/?foo=1#home\n", encoding="utf-8")
                res_quick = asyncio.run(m.tunnel_url_get({}, {"tg_id": "1"}))
                self.assertEqual(res_quick["source"], "quick")
                self.assertEqual(
                    res_quick["url"],
                    f"https://abc.trycloudflare.com/app/?foo=1&v={methods_mod.WEBAPP_CACHE_BUST}#home",
                )
                self.assertEqual(
                    methods_mod._with_cache_bust("https://x.test/?v=old&a=1#frag"),
                    f"https://x.test/?v={methods_mod.WEBAPP_CACHE_BUST}&a=1#frag",
                )

                # 7. _catalog 404 & _server_host 412
                methods_mod._site_catalog_path = lambda: None
                with self.assertRaises(methods_mod.MethodError) as cat_err:
                    m._catalog()
                self.assertEqual(cat_err.exception.code, 404)

                with self.assertRaises(methods_mod.MethodError) as host_err:
                    methods_mod._server_host({"mode": "lite", "server_ip": "127.0.0.1"})
                self.assertEqual(host_err.exception.code, 412)

                # 8. system.status xray_active (/usr/local/x-ui/bin/xray) & live transport
                seen_procs: list[str] = []
                methods_mod._systemctl_active = lambda _u: True
                methods_mod._proc_running = lambda name: (seen_procs.append(name) or name == "/usr/local/x-ui/bin/xray")
                methods_mod._xray_version = lambda: "26.11.9"
                methods_mod._xui_panel_version = lambda: "v3.12.0"
                methods_mod._read_config_json = lambda: {"mode": "pro", "domain": "vpn.test", "transport": "tcp"}
                methods_mod.read_inbounds_from_db = lambda *_a, **_k: [
                    {"id": 5, "enable": True, "protocol": "vless", "port": 443, "remark": "govless-pro",
                     "stream_obj": {"network": "xhttp", "security": "tls", "tlsSettings": {"minVersion": "1.2", "maxVersion": "1.3"}}}
                ]
                st = asyncio.run(m.system_status({}, {"tg_id": "1"}))
                self.assertIn("/usr/local/x-ui/bin/xray", seen_procs)
                self.assertTrue(st["xray_active"])
                self.assertEqual(st["transport"], "xhttp")

                # 9. _active_pro_tls_info custom Pro port + non-VLESS skip
                custom_inbounds = [
                    {"id": 10, "enable": True, "protocol": "trojan", "port": 443, "remark": "govless-trojan",
                     "stream_obj": {"network": "tcp", "security": "tls", "tlsSettings": {"minVersion": "1.3", "maxVersion": "1.3"}}},
                    {"id": 7, "enable": True, "protocol": "vless", "port": 8443, "remark": "govless-custom",
                     "stream_obj": {"network": "tcp", "security": "tls", "tlsSettings": {"minVersion": "1.2", "maxVersion": "1.2"}}},
                ]
                tls_custom = methods_mod._active_pro_tls_info(custom_inbounds, {"mode": "pro", "domain": "vpn.test"})
                self.assertTrue(tls_custom["available"])
                self.assertEqual(tls_custom["inbound_id"], 7)
                self.assertEqual(tls_custom["tls_version"], "1.2")

                # 10. notifications_get uses _etc_dir & notifications_set partial merge
                asyncio.run(m.notifications_set({"prefs": {"client_added": False}}, {"tg_id": "555"}))
                asyncio.run(m.notifications_set({"prefs": {"daemon_restart": True}}, {"tg_id": "555"}))
                got_prefs = asyncio.run(m.notifications_get({}, {"tg_id": "555"}))["prefs"]
                self.assertFalse(got_prefs["client_added"])
                self.assertTrue(got_prefs["daemon_restart"])
            finally:
                methods_mod.NOTIFY_QUEUE = orig_notify_q
                methods_mod._read_config_json = orig_cfg
                methods_mod.SITE_JOB_TIMEOUT = orig_site_to
                methods_mod.asyncio.create_subprocess_exec = orig_subproc
                methods_mod._run_exec = orig_run_exec
                methods_mod.TUNNEL_URL_NAMED_FILE = orig_named
                methods_mod.TUNNEL_URL_FILE = orig_quick
                methods_mod._site_catalog_path = orig_cat_path
                methods_mod._systemctl_active = orig_systemctl
                methods_mod._proc_running = orig_proc
                methods_mod._xray_version = orig_xver
                methods_mod._xui_panel_version = orig_pver
                methods_mod.read_inbounds_from_db = orig_inb
                m._validate_backup_restore_path = orig_val_bak
                sdb.close()


if __name__ == "__main__":
    unittest.main()
