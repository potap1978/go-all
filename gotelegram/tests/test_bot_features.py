import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOT_PATH = ROOT / "gotelegram-bot" / "bot.py"
CATALOG_PATH = ROOT / "templates_catalog.json"
INSTALL_PATH = ROOT / "install.sh"


class BotFeatureTests(unittest.TestCase):
    def test_catalog_contains_template_ids_that_break_raw_callback_data(self):
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        raw_lengths = [
            len(f"pro_tpl_{tpl['id']}".encode("utf-8"))
            for cat in catalog.get("categories", [])
            for tpl in cat.get("templates", [])
        ]

        self.assertTrue(any(length > 64 for length in raw_lengths))

    def test_bot_uses_short_template_callback_keys(self):
        source = BOT_PATH.read_text(encoding="utf-8")

        self.assertNotIn("callback_data=f\"pro_tpl_{tpl['id']}\"", source)
        self.assertNotIn('callback_data=f"pro_confirm_{tpl_id}"', source)
        self.assertIn("pro_template_map", source)
        self.assertIn("resolve_pro_template_id", source)

    def test_template_callbacks_are_restart_safe_hashes(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        category_body = re.search(
            r"async def cb_pro_category\(.*?(?=\n\n(?:async )?def |\n\n#)",
            source,
            flags=re.S,
        )
        resolve_body = re.search(
            r"def resolve_pro_template_id\(.*?(?=\n\n(?:async )?def |\n\n#)",
            source,
            flags=re.S,
        )
        self.assertIsNotNone(category_body)
        self.assertIsNotNone(resolve_body)

        self.assertIn('pro_template_key_for_id(context, tpl["id"])', category_body.group(0))
        self.assertNotIn("enumerate(templates)", category_body.group(0))
        self.assertNotIn("mapping.clear()", category_body.group(0))
        self.assertIn('load_templates_catalog_cache()["by_hash"]', resolve_body.group(0))
        cache_body = re.search(
            r"def load_templates_catalog_cache\(.*?(?=\n\n(?:async )?def |\n\n#)",
            source,
            flags=re.S,
        )
        self.assertIsNotNone(cache_body)
        self.assertIn("load_json(TEMPLATES_CATALOG)", cache_body.group(0))
        self.assertIn("hashlib.sha1", cache_body.group(0))

    def test_telemt_version_checks_systemd_path_fallbacks(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        version_body = re.search(
            r"async def get_telemt_version\(\).*?(?=\n\n(?:async )?def |\n\n#)",
            source,
            flags=re.S,
        )
        self.assertIsNotNone(version_body)
        body = version_body.group(0)

        self.assertIn('"--version"', body)
        self.assertIn('"-V"', body)
        self.assertIn('"/usr/local/bin/telemt"', body)
        self.assertIn("for command in", body)
        self.assertIn("for args in", body)
        self.assertNotIn('"-v"', body)

    def test_telemt_update_menu_reuses_version_helper(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        update_body = re.search(
            r"async def cb_menu_update\(.*?(?=\n\n(?:async )?def |\n\n#)",
            source,
            flags=re.S,
        )
        self.assertIsNotNone(update_body)
        body = update_body.group(0)

        self.assertIn("await get_telemt_version()", body)
        self.assertNotIn('sh("telemt", "--version")', body)

    def test_installer_auto_updates_existing_bot_files(self):
        source = INSTALL_PATH.read_text(encoding="utf-8")
        auto_body = re.search(
            r"auto_update_bot_if_possible\(\).*?(?=\n\n[A-Za-z0-9_]+\(\) |\n\n#)",
            source,
            flags=re.S,
        )
        self.assertIsNotNone(auto_body)

        auto_text = auto_body.group(0)
        self.assertIn('bot_service_status', auto_text)
        self.assertIn('bot_install', auto_text)
        self.assertIn('cmp -s "$SCRIPT_DIR/gotelegram-bot/bot.py" "$BOT_DIR/bot.py"', auto_text)
        self.assertIn('cmp -s "$SCRIPT_DIR/gotelegram-bot/i18n.py" "$BOT_DIR/i18n.py"', auto_text)
        self.assertIn('cmp -s "$SCRIPT_DIR/gotelegram-bot/requirements.txt" "$BOT_DIR/requirements.txt"', auto_text)
        # Проверяем ПОРЯДОК, а не буквальное соседство: между вызовами со временем
        # появился auto_update_telemt_if_possible, и жёсткая склейка строк начала
        # падать на нетронутой ветке — тест краснел, ничего не находя по существу.
        steps = (
            'auto_migrate_legacy_state || true',
            'auto_update_bot_if_possible || true',
            'auto_install_admin_web_if_possible || true',
        )
        for step in steps:
            self.assertIn(step, source, f'нет вызова: {step}')
        positions = [source.index(step) for step in steps]
        self.assertEqual(
            positions, sorted(positions),
            'порядок должен быть: миграция -> обновление бота -> установка веб-панели',
        )




class BotWebLimitsTests(unittest.TestCase):
    def test_limits_inserted_before_vhosts(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        ns = {"re": re, "List": list}
        exec("from typing import List\n" + source[source.index("WEB_SECRET_MODE = "):source.index("def save_telemt_users(")], ns)
        lines = ["[web]", 'carrier = "https"', "[[web.vhosts]]", 'host = "x"']
        out = ns["_ensure_web_limits"](lines)
        self.assertIn("[web.limits]", out)
        self.assertLess(out.index("[web.limits]"), out.index("[[web.vhosts]]"))
        self.assertEqual(ns["_ensure_web_limits"](out), out)
        body = re.search(r"def save_telemt_users\(.*?(?=\n\n(?:async )?def )", source, flags=re.S)
        self.assertIn("_ensure_web_limits(out)", body.group(0))

class BotWebProxyTests(unittest.TestCase):
    """Помощники профилей WEB в боте выполняются как есть, из исходника."""

    def _helpers(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        start = source.index("WEB_SECRET_MODE = ")
        end = source.index("def save_telemt_users(")
        ns = {"re": re, "List": list}
        exec("from typing import List\n" + source[start:end], ns)
        return ns

    def test_web_profiles_follow_users(self):
        ns = self._helpers()
        lines = ["[access.users]", 'main = "aa"', "", "[[web.vhosts]]", 'host = "x"',
                 "", "[[web.vhosts.profiles]]", 'user = "gone"', 'secret_mode = "dd"', ""]
        stripped = ns["_strip_web_profiles"](lines)
        self.assertNotIn('user = "gone"', stripped)
        self.assertIn("[[web.vhosts]]", stripped)
        rendered = ['main = "aa"', '"Dima" = "bb"']
        profiles = ns["_web_profile_lines"](rendered)
        self.assertEqual([l for l in profiles if l.startswith("user = ")], ['user = "main"', 'user = "Dima"'])

    def test_save_telemt_users_syncs_profiles(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        body = re.search(r"def save_telemt_users\(.*?(?=\n\n(?:async )?def )", source, flags=re.S)
        self.assertIsNotNone(body)
        self.assertIn("_strip_web_profiles(out)", body.group(0))
        self.assertIn("_web_profile_lines(rendered)", body.group(0))

class BotWebHostTests(unittest.TestCase):
    """Меню WEB: отдельное имя, legacy-предупреждение, блокеры своими словами.

    Блок от «WEB-прокси» до cb_web_on исполняется как есть; install.sh и
    Telegram подменены, _t возвращает ключ словаря.
    """

    def _ns(self, status=None, action_result=None, domain="example.com"):
        import asyncio
        import html
        import types
        from typing import Dict, List, Optional

        source = BOT_PATH.read_text(encoding="utf-8")
        chunk = source[source.index("# ── WEB-прокси (Telegram Desktop 7.1+) ─"):source.index("async def cb_web_on(")]
        state = {"actions": [], "edits": [], "replies": [], "busy": False}

        class Button:
            def __init__(self, text, callback_data=None):
                self.text, self.callback_data = text, callback_data

        class Markup:
            def __init__(self, rows):
                self.rows = rows

        async def run_bot_action(action, timeout=300, **params):
            state["actions"].append((action, timeout, params))
            if action == "web-status":
                return dict(status or {"status": "ok", "enabled": False})
            return dict(action_result or {"status": "ok", "message": "ok"})

        async def safe_edit_message(query, text, reply_markup=None, parse_mode=None):
            state["edits"].append((text, [b.callback_data for row in reply_markup.rows for b in row]))

        async def warp_busy(query):
            return state["busy"]

        ns = {
            "re": re, "html": html, "Any": object, "Dict": Dict, "List": List, "Optional": Optional,
            "Update": object, "ContextTypes": types.SimpleNamespace(DEFAULT_TYPE=object),
            "InlineKeyboardButton": Button, "InlineKeyboardMarkup": Markup,
            "run_bot_action": run_bot_action, "safe_edit_message": safe_edit_message,
            "_warp_busy": warp_busy, "_BOT_ACTION_LOCK": asyncio.Lock(),
            "_t": lambda uid, key, **kw: key, "_uid": lambda update: 1,
            "_back_row": lambda uid, cb: [Button("back", cb)],
            "_arm_text_waiter": lambda ctx: ctx.user_data.__setitem__("_waiter_since", 0),
            "load_json": lambda path: {"domain": domain}, "GOTELEGRAM_CONFIG": "cfg",
        }
        # общие помощники плашки «адрес не в DNS» живут у экрана адресов
        exec(source[source.index("DNS_LIST_MAX = "):source.index("DNS_LIST_MAX = ") + 20].splitlines()[0], ns)
        exec(source[source.index("def _dns_ip_list("):source.index("def _edge_dns_tag(")], ns)
        exec(chunk, ns)   # блок включает и set_web_host_from_text

        async def answer(*a, **kw):
            return None

        async def reply_text(text, reply_markup=None, parse_mode=None):
            state["replies"].append((text, [b.callback_data for row in reply_markup.rows for b in row] if reply_markup else []))

        update = types.SimpleNamespace(
            callback_query=types.SimpleNamespace(answer=answer),
            effective_user=types.SimpleNamespace(id=1),
            message=types.SimpleNamespace(reply_text=reply_text),
        )
        context = types.SimpleNamespace(user_data={})
        return ns, state, update, context

    def _run(self, coro):
        import asyncio
        return asyncio.run(coro)

    def test_host_input_rejects_obvious_garbage(self):
        ns, *_ = self._ns()
        norm = ns["_web_host_normalize"]
        self.assertEqual(norm(" WWW.Example.COM. "), "www.example.com")
        for bad in ("", "www example.com", "example", "a..example.com", "a" * 250 + ".com", "x.com;id"):
            self.assertEqual(norm(bad), "", bad)

    def test_legacy_on_warns_and_offers_host(self):
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": True, "legacy": True, "blocker": "need_web_host",
            "carrier": "https", "bridge": "ok", "link": "tg://webproxy?server=example.com&secret=dd00"})
        self._run(ns["_render_web_menu"](update, context))
        text, buttons = state["edits"][-1]
        self.assertIn("web_legacy_warn", text)
        self.assertIn("web_host", buttons)
        self.assertNotIn("web_block_need_web_host", text)   # включён — блокер не показываем

    def test_need_web_host_blocker_explained_and_input_offered(self):
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": False, "blocker": "need_web_host", "web_host": ""})
        self._run(ns["_render_web_menu"](update, context))
        text, buttons = state["edits"][-1]
        self.assertIn("web_block_need_web_host", text)
        self.assertNotIn("web_on", buttons)
        self.assertIn("web_host", buttons)

    def test_name_shown_and_no_host_button_without_pro(self):
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": False, "blocker": "", "web_host": "www.example.com"})
        self._run(ns["_render_web_menu"](update, context))
        text, buttons = state["edits"][-1]
        self.assertIn("web_host_label: <code>www.example.com</code>", text)
        self.assertIn("web_on", buttons)
        ns, state, update, context = self._ns(status={"status": "ok", "enabled": False, "blocker": "need_pro"})
        self._run(ns["_render_web_menu"](update, context))
        self.assertNotIn("web_host", state["edits"][-1][1])

    def test_no_host_button_without_core_or_address(self):
        for blocker in ("need_core", "need_addr", "need_cert", "need_pro"):
            ns, state, update, context = self._ns(status={"status": "ok", "enabled": False, "blocker": blocker})
            self._run(ns["_render_web_menu"](update, context))
            self.assertNotIn("web_host", state["edits"][-1][1], blocker)

    def test_ip_like_name_rejected(self):
        ns, *_ = self._ns()
        self.assertEqual(ns["_web_host_normalize"]("1.2.3.45"), "")
        self.assertEqual(ns["_web_host_normalize"]("web.3com.io"), "web.3com.io")

    def test_legacy_name_change_warns_about_old_links(self):
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": True, "legacy": True, "blocker": "need_web_host"})
        self._run(ns["_render_web_menu"](update, context))
        self._run(ns["cb_web_host"](update, context))
        self.assertIn("web_host_legacy_warn", state["edits"][-1][0])
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": True, "legacy": False, "web_host": "www.example.com"})
        self._run(ns["_render_web_menu"](update, context))
        self._run(ns["cb_web_host"](update, context))
        self.assertNotIn("web_host_legacy_warn", state["edits"][-1][0])

    def test_transport_failure_is_translated(self):
        ns, state, update, context = self._ns(action_result={
            "status": "error", "message": "install.sh did not return a JSON result", "code": "transport"})
        context.user_data["awaiting_web_host"] = True
        self._run(ns["set_web_host_from_text"](update, context, "www.example.com"))
        self.assertIn("web_result_unknown", state["replies"][-1][0])
        self.assertNotIn("install.sh", state["replies"][-1][0])

    def test_web_host_timeout_covers_worst_case(self):
        ns, *_ = self._ns()
        self.assertGreaterEqual(ns["_WEB_HOST_TIMEOUT"], 420)

    def test_vhost_host_parser_is_exact(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        ns = {}
        exec(source[source.index("def _web_vhost_host("):source.index("def _main_secret(")], ns)
        parse = ns["_web_vhost_host"]
        core = '[[web.vhosts]]\nhosts_extra = "bad"\nhostname = "bad2"\nhost = "www.example.com" # WEB\n'
        self.assertEqual(parse(core), "www.example.com")
        self.assertEqual(parse('[[web.vhosts]]\nhost = www.example.com # c\n'), "www.example.com")
        self.assertEqual(parse('[server]\nhost = "x"\n'), "")

    def test_web_menu_warns_about_missing_dns(self):
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": True, "web_host": "www.example.com", "server_ips": 2,
            "dns_web_missing": ["2.2.2.2"]})
        self._run(ns["_render_web_menu"](update, context))
        self.assertIn("dns_missing_one", state["edits"][-1][0])
        ns, state, update, context = self._ns(status={
            "status": "ok", "enabled": True, "web_host": "www.example.com"})   # старый install.sh
        self._run(ns["_render_web_menu"](update, context))
        self.assertNotIn("dns_missing", state["edits"][-1][0])

    def test_host_must_be_subdomain_before_install_sh(self):
        ns, state, update, context = self._ns()
        context.user_data["awaiting_web_host"] = True
        for bad in ("www.other.com", "example.com", "wwwexample.com"):
            self._run(ns["set_web_host_from_text"](update, context, bad))
            self.assertIn("web_host_not_sub", state["replies"][-1][0], bad)
        self.assertEqual(state["actions"], [])
        self.assertTrue(context.user_data.get("awaiting_web_host"))
        self.assertTrue(ns["_web_host_is_sub"]("www.example.com", "Example.com."))
        self.assertTrue(ns["_web_host_is_sub"]("www.x.com", ""))   # домен не известен — не судим

    def test_installer_not_sub_code_translated(self):
        ns, state, update, context = self._ns(action_result={
            "status": "error", "message": "raw", "code": "web_host_not_sub"})
        context.user_data["awaiting_web_host"] = True
        self._run(ns["set_web_host_from_text"](update, context, "www.example.com"))
        self.assertIn("web_host_not_sub", state["replies"][-1][0])
        self.assertNotIn("raw", state["replies"][-1][0])

    def test_host_success_warns_about_missing_dns(self):
        ns, state, update, context = self._ns(action_result={
            "status": "ok", "message": "set", "web_host": "www.example.com", "dns_missing": "2.2.2.2 3.3.3.3"})
        context.user_data["awaiting_web_host"] = True
        self._run(ns["set_web_host_from_text"](update, context, "www.example.com"))
        self.assertIn("dns_missing_many", state["replies"][-1][0])
        ns, state, update, context = self._ns(action_result={"status": "ok", "message": "set", "dns_missing": ""})
        context.user_data["awaiting_web_host"] = True
        self._run(ns["set_web_host_from_text"](update, context, "www.example.com"))
        self.assertNotIn("dns_missing", state["replies"][-1][0])

    def test_shared443_blocker_uses_bot_text_not_raw_code(self):
        ns, state, update, context = self._ns(status={"status": "ok", "enabled": False, "blocker": "need_no_shared443"})
        self._run(ns["_render_web_menu"](update, context))
        self.assertIn("web_block_need_no_shared443", state["edits"][-1][0])
        ns, state, update, context = self._ns(action_result={
            "status": "error", "message": "raw bash text", "code": "need_no_shared443"})
        self._run(ns["_web_toggle"](update, context, "web-on"))
        self.assertIn("web_block_need_no_shared443", state["edits"][-1][0])
        self.assertNotIn("raw bash text", state["edits"][-1][0])

    def test_enable_without_name_goes_straight_to_input(self):
        ns, state, update, context = self._ns(action_result={
            "status": "error", "message": "… WEB-прокси → 4.", "code": "need_web_host"})
        self._run(ns["_web_toggle"](update, context, "web-on"))
        text, buttons = state["edits"][-1]
        self.assertTrue(context.user_data.get("awaiting_web_host"))
        self.assertIn("web_block_need_web_host", text)
        self.assertIn("web_host_ask", text)
        self.assertEqual(buttons, ["menu_web"])

    def test_carrier_change_warns_about_iphone(self):
        ns, state, update, context = self._ns()
        self._run(ns["_web_toggle"](update, context, "web-carrier", carrier="websocket"))
        self.assertIn("web_carrier_ios", state["edits"][-1][0])
        ns, state, update, context = self._ns()
        self._run(ns["_web_toggle"](update, context, "web-carrier", carrier="https"))
        self.assertNotIn("web_carrier_ios", state["edits"][-1][0])

    def test_host_text_input_runs_web_host_with_long_timeout(self):
        ns, state, update, context = self._ns(action_result={"status": "ok", "message": "set www.example.com"})
        context.user_data["awaiting_web_host"] = True
        self._run(ns["set_web_host_from_text"](update, context, "bad name"))
        self.assertEqual(state["replies"][-1][0], "web_host_badfmt")
        self.assertTrue(context.user_data.get("awaiting_web_host"))   # ждём исправленное имя
        self.assertEqual(state["actions"], [])
        self._run(ns["set_web_host_from_text"](update, context, "WWW.Example.com"))
        action, timeout, params = state["actions"][-1]
        self.assertEqual((action, params), ("web-host", {"host": "www.example.com"}))
        self.assertGreaterEqual(timeout, 150)
        self.assertNotIn("awaiting_web_host", context.user_data)
        self.assertTrue(state["replies"][-1][0].startswith("\u2705"))

    def test_host_failure_offers_retry(self):
        ns, state, update, context = self._ns(action_result={
            "status": "error", "message": "Name www.example.com does not point <here>", "code": "web_host"})
        context.user_data["awaiting_web_host"] = True
        self._run(ns["set_web_host_from_text"](update, context, "www.example.com"))
        text, buttons = state["replies"][-1]
        self.assertIn("&lt;here&gt;", text)          # текст install.sh экранирован под HTML
        self.assertEqual(buttons, ["web_host", "menu_web"])

    def test_host_waiter_is_wired(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        clear = re.search(r"def _clear_text_waiters\(.*?(?=\n\S)", source, flags=re.S).group(0)
        self.assertIn('"awaiting_web_host"', clear)
        self.assertIn('"web_host": cb_web_host,', source)
        handler = re.search(r"async def handle_text_message\(.*?(?=\n\nasync def |\n\ndef )", source, flags=re.S).group(0)
        self.assertIn('context.user_data.get("awaiting_web_host", False)', handler)
        # ожидание ловится раньше ввода имени ключа — иначе имя WEB ушло бы в новый ключ
        self.assertLess(handler.index("awaiting_web_host"), handler.index('"awaiting_user_name"'))


class BotEdgeDnsTests(unittest.TestCase):
    """Экран адресов: отметки DNS у каждого адреса и плашка о пропущенных."""

    def _render(self, payload, domain="example.com"):
        import asyncio
        import html
        import types
        from typing import Any, Dict, List, Optional

        source = BOT_PATH.read_text(encoding="utf-8")
        chunk = source[source.index("EDGE_MAX_ROWS = 40"):source.index("async def cb_sec_state(")]
        edits = []

        class Button:
            def __init__(self, text, callback_data=None):
                self.text, self.callback_data = text, callback_data

        async def run_bot_action(action, timeout=300, **params):
            return dict(payload)

        async def safe_edit_message(query, text, reply_markup=None, parse_mode=None):
            edits.append(text)

        async def require_auth(update, context):
            return True

        async def answer(*a, **kw):
            return None

        ns = {
            "html": html, "Any": Any, "Dict": Dict, "List": List, "Optional": Optional,
            "Update": object, "ContextTypes": types.SimpleNamespace(DEFAULT_TYPE=object),
            "InlineKeyboardButton": Button, "InlineKeyboardMarkup": lambda rows: rows,
            "run_bot_action": run_bot_action, "safe_edit_message": safe_edit_message,
            "require_auth": require_auth, "_uid": lambda u: 1,
            "_t": lambda uid, key, **kw: {"dns_missing_one": "ONE {ips} @ {name}",
                                          "dns_missing_many": "MANY {ips} @ {name}"}.get(key, key),
            "_hum_bytes": lambda v, uid: "0", "_back_row": lambda uid, cb: [Button("back", cb)],
            "load_json": lambda path: {"domain": domain}, "GOTELEGRAM_CONFIG": "cfg",
        }
        exec(chunk, ns)
        update = types.SimpleNamespace(callback_query=types.SimpleNamespace(answer=answer))
        asyncio.run(ns["cb_edgeips"](update, None))
        return edits[-1], ns

    def _ips(self, **extra):
        base = [{"ip": "1.1.1.1", "reach": "ok", "conns": 3}, {"ip": "2.2.2.2", "reach": "ok", "conns": 0}]
        for e in base:
            e.update(extra)
        return base

    def test_marks_and_plaques_when_dns_checked(self):
        ips = self._ips(dns_domain=True, dns_web=True)
        ips[1].update(dns_domain=False, dns_web=False)
        text, _ = self._render({"status": "ok", "ips": ips, "web_host": "www.example.com", "dns": {
            "checked": True, "domain_missing": ["2.2.2.2"], "web_missing": ["2.2.2.2"]}})
        self.assertIn("DNS ✓ WEB ✓", text)
        self.assertIn("DNS ✗ WEB ✗", text)
        self.assertIn("ONE 2.2.2.2 @ example.com", text)
        self.assertIn("ONE 2.2.2.2 @ www.example.com", text)
        self.assertIn("edge_dns_legend", text)

    def test_no_web_mark_without_web_name(self):
        text, _ = self._render({"status": "ok", "ips": self._ips(dns_domain=True, dns_web=None),
                                "dns": {"checked": True, "domain_missing": [], "web_missing": []}})
        self.assertIn("DNS ✓", text)
        self.assertNotIn("WEB ✓", text)
        self.assertNotIn("WEB ✗", text)
        self.assertNotIn("@", text)

    def test_unchecked_or_old_installer_claims_nothing(self):
        for payload in ({"status": "ok", "ips": self._ips(dns_domain=False, dns_web=False),
                         "dns": {"checked": False, "domain_missing": ["1.1.1.1"]}},
                        {"status": "ok", "ips": self._ips()}):
            text, _ = self._render(payload)
            self.assertNotIn("DNS ✗", text)
            self.assertNotIn("@", text)
            self.assertNotIn("edge_dns_legend", text)

    def test_error_payload_shows_error_instead_of_nodata(self):
        text, _ = self._render({"status": "error", "message": "edgeips <boom>"})
        self.assertIn("edgeips &lt;boom&gt;", text)
        self.assertNotIn("edge_nodata", text)

    def test_many_missing_listed_compactly(self):
        _, ns = self._render({"status": "ok", "ips": self._ips()})
        many = ns["_dns_missing_text"](1, "example.com", [f"10.0.0.{i}" for i in range(12)])
        self.assertTrue(many.startswith("MANY 10.0.0.0, "))
        self.assertIn("(+4)", many)
        self.assertEqual(ns["_dns_ip_list"]("1.1.1.1  2.2.2.2"), ["1.1.1.1", "2.2.2.2"])
        self.assertEqual(ns["_dns_ip_list"](""), [])
        self.assertEqual(ns["_dns_ip_list"](None), [])


class BotTelemtHotReloadTests(unittest.TestCase):
    """Правка ключей применяется перезагрузкой конфига (SIGHUP + API ядра), рестарт — запасной путь.

    Блок исполняется как есть, из исходника; ядро и systemd подменены.
    """

    def _ns(self, version="3.4.18", status="ready", apply_on_hup=True, last_offset=-50):
        import asyncio
        import os
        import signal
        import tempfile
        import time
        import types
        from typing import Any, Dict, List, Optional, Tuple
        from urllib.parse import quote

        source = BOT_PATH.read_text(encoding="utf-8")
        start = source.index("TELEMT_HOT_REVOKE_MIN_VERSION = ")
        end = source.index("async def telemt_api_get(")
        tmp = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False)
        tmp.write("[access.users]\n")
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        now = int(time.time())
        state = {
            "version": version, "status": status, "started": now - 100, "count": 5,
            "last": now + last_offset, "ready_at": now - 10, "in_runtime": False,
            "kills": [], "sh": [], "restarts": 0,
        }

        async def fake_sh(*args, timeout=60):
            state["sh"].append(args)
            if args[:2] == ("systemctl", "is-active"):
                return 0, "active\n", ""
            if args[:2] == ("systemctl", "show"):
                return 0, "4242\n", ""
            return 0, "", ""

        async def fake_api(path):
            if path == "/v1/system/info":
                return {"ok": True, "data": {
                    "version": state["version"], "process_started_at_epoch_secs": state["started"],
                    "config_reload_count": state["count"], "last_config_reload_epoch_secs": state["last"]}}
            if path == "/v1/runtime/initialization":
                return {"ok": True, "data": {"status": state["status"], "ready_at_epoch_secs": state["ready_at"]}}
            if path.startswith("/v1/users/"):
                return {"ok": True, "data": {"username": path.rsplit("/", 1)[1], "in_runtime": state["in_runtime"]}}
            return None

        def fake_kill(pid, sig):
            state["kills"].append((pid, sig))
            if apply_on_hup:
                state["count"] += 1
                state["last"] = int(time.time())
                state["in_runtime"] = True

        async def fake_restart():
            state["restarts"] += 1
            return True

        ns = {
            "asyncio": asyncio, "re": re, "signal": signal, "time": time, "quote": quote,
            "os": types.SimpleNamespace(getenv=os.getenv, stat=os.stat, kill=fake_kill),
            "Any": Any, "Dict": Dict, "List": List, "Optional": Optional, "Tuple": Tuple,
            "sh": fake_sh, "telemt_api_get": fake_api, "spawn_task": asyncio.ensure_future,
            "_telemt_request_restart": fake_restart, "TELEMT_SERVICE": "telemt",
            "TELEMT_CONFIG": tmp.name, "_TELEMT_RESTART_REQUIRED": False,
            "logger": types.SimpleNamespace(info=lambda *a, **k: None, warning=lambda *a, **k: None),
        }
        exec(source[start:end], ns)
        ns["TELEMT_RELOAD_TIMEOUT"] = 1.5
        ns["TELEMT_RELOAD_POLL"] = 0.02
        ns["TELEMT_RELOAD_SETTLE"] = 0.05
        return ns, state

    def _run(self, coro):
        import asyncio
        return asyncio.run(coro)

    def test_new_key_applied_by_sighup_without_restart(self):
        import signal
        ns, state = self._ns()
        self.assertTrue(self._run(ns["telemt_hot_reload"](False, ["bob"])))
        self.assertEqual(state["kills"], [(4242, signal.SIGHUP)])
        self.assertFalse(any("restart" in a for a in state["sh"]))

    def test_revoke_on_old_core_needs_restart(self):
        # 3.4.18/3.5.5: перезагрузка не рвёт живые сессии отозванного ключа
        ns, state = self._ns(version="3.4.18")
        self.assertFalse(self._run(ns["telemt_hot_reload"](True, [])))
        self.assertEqual(state["kills"], [])

    def test_revoke_on_new_core_is_hot(self):
        ns, state = self._ns(version="3.5.14")
        self.assertTrue(self._run(ns["telemt_hot_reload"](True, [])))
        self.assertEqual(len(state["kills"]), 1)

    def test_unconfirmed_reload_falls_back(self):
        ns, state = self._ns(apply_on_hup=False)
        self.assertFalse(self._run(ns["telemt_hot_reload"](False, ["bob"])))
        self.assertEqual(len(state["kills"]), 1)

    def test_no_sighup_while_core_is_starting(self):
        # SIGHUP до регистрации обработчика убил бы процесс
        ns, state = self._ns(status="initializing")
        self.assertFalse(self._run(ns["telemt_hot_reload"](False, [])))
        self.assertEqual(state["kills"], [])

    def test_watcher_already_applied_is_confirmed(self):
        # inotify-watcher опубликовал снимок раньше нас: счётчик после SIGHUP не растёт
        ns, state = self._ns(apply_on_hup=False, last_offset=1)
        state["in_runtime"] = True
        self.assertTrue(self._run(ns["telemt_hot_reload"](False, ["bob"])))

    def test_restart_only_fields_force_restart(self):
        ns, state = self._ns()
        ns["_TELEMT_RESTART_REQUIRED"] = True
        self.assertFalse(self._run(ns["telemt_hot_reload"](False, [])))
        self.assertEqual(state["kills"], [])

    def test_strict_mark_ignores_same_second_reload(self):
        # снимок до записи: подтверждает только рост счётчика, не секундная метка
        ns, _ = self._ns()
        applied = ns["_telemt_config_applied"]
        before = {"process_started_at_epoch_secs": 100, "config_reload_count": 3}
        same = {"process_started_at_epoch_secs": 100, "config_reload_count": 3, "last_config_reload_epoch_secs": 200}
        self.assertFalse(applied(before, same, 200.7, True, True))
        self.assertTrue(applied(before, dict(same, config_reload_count=4), 200.7, True, True))

    def test_mark_before_write_confirms_by_counter(self):
        import time
        ns, state = self._ns(version="3.5.14", apply_on_hup=False, last_offset=1)
        state["in_runtime"] = True
        mark = {"process_started_at_epoch_secs": state["started"], "config_reload_count": state["count"]}
        # счётчик не вырос: секундная метка «после записи» больше не подтверждает
        self.assertFalse(self._run(ns["telemt_hot_reload"](True, [], mark)))
        # watcher опубликовал запись: счётчик вырос относительно снимка — без SIGHUP
        ns, state = self._ns(version="3.5.14", apply_on_hup=False)
        mark = {"process_started_at_epoch_secs": state["started"], "config_reload_count": state["count"]}
        state["count"] += 1
        state["last"] = int(time.time())
        self.assertTrue(self._run(ns["telemt_hot_reload"](True, [], mark)))
        self.assertEqual(state["kills"], [])

    def test_no_sighup_when_core_restarted_during_pid_read(self):
        import time
        for names, expect in (([], True), (["bob"], False)):
            ns, state = self._ns()
            inner = ns["sh"]

            async def sh_restarting(*args, timeout=60, _inner=inner, _state=state):
                if args[:2] == ("systemctl", "show"):
                    _state["started"] = int(time.time()) + 5   # ядро перезапустили в окне
                return await _inner(*args, timeout=timeout)

            ns["sh"] = sh_restarting
            self.assertEqual(self._run(ns["telemt_hot_reload"](False, names)), expect)
            self.assertEqual(state["kills"], [])

    def test_only_not_found_means_key_is_gone(self):
        ns, _ = self._ns()
        payloads = {}

        async def api(path):
            return payloads.get(path)

        ns["telemt_api_get"] = api
        payloads["/v1/users/bob"] = {"ok": False, "error": {"code": "not_found", "message": "User not found"}}
        self.assertTrue(self._run(ns["_telemt_users_in_runtime"](["bob"])))
        for err in ({"code": "unauthorized"}, {"code": "internal_error"}, "boom", None):
            payloads["/v1/users/bob"] = {"ok": False, "error": err}
            self.assertFalse(self._run(ns["_telemt_users_in_runtime"](["bob"])), err)
        payloads["/v1/users/bob"] = None
        self.assertFalse(self._run(ns["_telemt_users_in_runtime"](["bob"])))

    def test_config_applied_signals(self):
        ns, _ = self._ns()
        applied = ns["_telemt_config_applied"]
        before = {"process_started_at_epoch_secs": 100, "config_reload_count": 3}
        self.assertTrue(applied(None, {"process_started_at_epoch_secs": 201}, 200.5, False))
        self.assertFalse(applied(None, {"process_started_at_epoch_secs": 200}, 200.5, False))
        self.assertTrue(applied(before, {"process_started_at_epoch_secs": 100, "config_reload_count": 4}, 200, False))
        # перезапуск процесса обнуляет счётчик — сравнивать счётчики разных процессов нельзя
        self.assertFalse(applied(before, {"process_started_at_epoch_secs": 150, "config_reload_count": 9}, 200, False))
        now = {"process_started_at_epoch_secs": 100, "config_reload_count": 3, "last_config_reload_epoch_secs": 200}
        self.assertFalse(applied(before, now, 200.7, False))
        self.assertTrue(applied(before, now, 200.7, True))
        self.assertFalse(applied(before, None, 200, True))
        self.assertEqual(ns["_telemt_version_tuple"]("3.5.14"), (3, 5, 14))
        self.assertLess(ns["_telemt_version_tuple"]("3.5.5"), ns["TELEMT_HOT_REVOKE_MIN_VERSION"])
        self.assertEqual(ns["_telemt_version_tuple"]("garbage"), ())

    def test_worker_restarts_only_when_reload_fails(self):
        import asyncio

        async def scenario(ns):
            await ns["refresh_telemt_after_user_change"]("add", ["bob"])
            await ns["refresh_telemt_after_user_change"]("limit")
            while ns["_TELEMT_APPLY_RUNNING"]:
                await asyncio.sleep(0.01)

        ns, state = self._ns()
        self._run(scenario(ns))
        self.assertEqual(state["restarts"], 0)
        ns, state = self._ns(apply_on_hup=False)
        self._run(scenario(ns))
        self.assertGreaterEqual(state["restarts"], 1)

    def test_user_change_call_sites_pass_change_kind(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        self.assertIn('refresh_telemt_after_user_change("add", [name], before=mark)', source)
        self.assertIn('refresh_telemt_after_user_change("revoke", before=mark)', source)
        self.assertIn('refresh_telemt_after_user_change("limit", before=mark)', source)
        self.assertNotIn("refresh_telemt_after_user_change()", source)
        # снимок счётчика берётся до записи: в каждом месте вызова mark есть раньше save_*
        self.assertEqual(source.count("mark = await telemt_reload_mark()"), 4)
        body = re.search(r"async def refresh_telemt_after_user_change\(.*?(?=\n\n(?:async )?def )", source, flags=re.S)
        self.assertNotIn('"restart"', body.group(0))
        save = re.search(r"def save_telemt_users\(.*?(?=\n\n(?:async )?def )", source, flags=re.S)
        self.assertIn("_TELEMT_RESTART_REQUIRED = True", save.group(0))


def _load_bot_module_stubbed():
    """Import gotelegram-bot/bot.py with lightweight stubs for optional telegram/dotenv deps."""
    import importlib.util
    import sys
    import types

    saved = {}
    stub_names = ("dotenv", "telegram", "telegram.ext", "telegram.error")
    for name in stub_names:
        saved[name] = sys.modules.get(name)

    try:
        if "dotenv" not in sys.modules:
            dotenv_mod = types.ModuleType("dotenv")
            dotenv_mod.load_dotenv = lambda *a, **kw: False
            sys.modules["dotenv"] = dotenv_mod

        if "telegram" not in sys.modules:
            tg = types.ModuleType("telegram")
            for cls_name in (
                "ReplyKeyboardRemove", "ReplyKeyboardMarkup", "KeyboardButton",
                "MenuButtonWebApp", "MenuButtonCommands", "BotCommand",
                "WebAppInfo", "Update", "InputFile", "InputMediaPhoto",
            ):
                setattr(tg, cls_name, type(cls_name, (), {
                    "__init__": lambda self, *a, **kw: self.__dict__.update(kw) or setattr(self, "_args", a)
                }))

            class _Btn:
                def __init__(self, text, callback_data=None, web_app=None):
                    self.text = text
                    self.callback_data = callback_data
                    self.web_app = web_app

            class _Markup:
                def __init__(self, inline_keyboard):
                    self.inline_keyboard = inline_keyboard

            tg.InlineKeyboardButton = _Btn
            tg.InlineKeyboardMarkup = _Markup
            sys.modules["telegram"] = tg

            tg_ext = types.ModuleType("telegram.ext")
            for cls_name in ("Application", "CommandHandler", "CallbackQueryHandler", "MessageHandler"):
                setattr(tg_ext, cls_name, type(cls_name, (), {}))
            tg_ext.ContextTypes = types.SimpleNamespace(DEFAULT_TYPE=object)
            tg_ext.filters = types.SimpleNamespace(TEXT=1, COMMAND=2)
            sys.modules["telegram.ext"] = tg_ext

            tg_err = types.ModuleType("telegram.error")

            class _TelegramError(Exception):
                pass

            class _BadRequest(_TelegramError):
                pass

            tg_err.TelegramError = _TelegramError
            tg_err.BadRequest = _BadRequest
            sys.modules["telegram.error"] = tg_err

        spec = importlib.util.spec_from_file_location("gt_bot_under_test", BOT_PATH)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for name, prev in saved.items():
            if prev is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prev


class Wave1BotSecurityAndReliabilityTests(unittest.TestCase):
    """Wave 1 unit tests for W1-BOT-01..W1-BOT-19."""

    def setUp(self):
        self.bot = _load_bot_module_stubbed()

    def _run(self, coro):
        import asyncio
        return asyncio.run(coro)

    # ── W1-BOT-01 & W1-BOT-14: custom git symlink stripping, service strip, perms, git flags ──
    def test_custom_git_rejects_symlinks_and_strips_service_files(self):
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            secret_file = Path(tmp) / "host_secret.txt"
            secret_file.write_text("TOP_SECRET_TOKEN", encoding="utf-8")
            secret_dir = Path(tmp) / "secret_dir"
            secret_dir.mkdir()
            (secret_dir / "leak.txt").write_text("LEAKED", encoding="utf-8")

            clone_dir = Path(tmp) / "clone"
            clone_dir.mkdir()
            (clone_dir / "index.html").write_text("<html>ok</html>", encoding="utf-8")
            (clone_dir / "style.css").write_text("body{}", encoding="utf-8")
            (clone_dir / "README.md").write_text("Template Author", encoding="utf-8")
            (clone_dir / "package.json").write_text("{}", encoding="utf-8")
            (clone_dir / ".gitignore").write_text("node_modules\n", encoding="utf-8")
            (clone_dir / ".github").mkdir()
            (clone_dir / ".github" / "ci.yml").write_text("name: ci", encoding="utf-8")
            (clone_dir / "node_modules").mkdir()
            (clone_dir / "node_modules" / "x.js").write_text("x", encoding="utf-8")
            os.symlink(str(secret_file), str(clone_dir / "leak.txt"))
            os.symlink(str(secret_dir), str(clone_dir / "leak_dir"))

            target_dir = Path(tmp) / "custom_templates" / "custom_abc"
            ok, staged = self.bot._stage_custom_git_sync(str(clone_dir), str(target_dir), "https://example.com/repo.git")
            self.assertTrue(ok)
            self.assertFalse((target_dir / "leak.txt").exists())
            self.assertFalse((target_dir / "leak_dir").exists())

            web_root = Path(tmp) / "www" / "gotelegram-site"
            self.bot.WEBSITE_ROOT = str(web_root)
            self.bot._deploy_custom_template_sync(staged, "custom_abc", "https://example.com/repo.git")

            self.assertTrue((web_root / "index.html").is_file())
            self.assertTrue((web_root / "style.css").is_file())
            for forbidden in ("leak.txt", "leak_dir", "README.md", "package.json", ".gitignore", ".github", "node_modules", ".custom_git_source"):
                self.assertFalse((web_root / forbidden).exists(), forbidden)
            self.assertEqual(stat.S_IMODE(os.stat(web_root).st_mode), 0o755)
            self.assertEqual(stat.S_IMODE(os.stat(web_root / "index.html").st_mode), 0o644)

    def test_custom_git_rejects_symlinked_index_html(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            secret_file = Path(tmp) / "passwd"
            secret_file.write_text("root:x:0:0", encoding="utf-8")
            clone_dir = Path(tmp) / "clone"
            clone_dir.mkdir()
            os.symlink(str(secret_file), str(clone_dir / "index.html"))

            target_dir = Path(tmp) / "custom_templates" / "custom_bad"
            ok, code = self.bot._stage_custom_git_sync(str(clone_dir), str(target_dir), "https://example.com/bad.git")
            self.assertFalse(ok)
            self.assertEqual(code, "cg_no_index")

    def test_custom_git_clone_hardens_git_flags_and_deploy_order(self):
        source = BOT_PATH.read_text(encoding="utf-8")
        dl = re.search(r"async def _download_custom_git_template\(.*?(?=\n\nasync def )", source, flags=re.S).group(0)
        self.assertIn('"core.symlinks=false"', dl)
        self.assertIn('"core.hooksPath=/dev/null"', dl)
        self.assertIn('"core.fsmonitor=false"', dl)
        self.assertIn('"GIT_TERMINAL_PROMPT"', dl)
        self.assertIn("start_new_session=True", dl)
        self.assertIn("TemporaryDirectory", dl)
        self.assertIn("os.killpg", dl)
        self.assertIn("await proc.wait()", dl)

        ht = re.search(r"async def handle_text_message\(.*?(?=\n\nasync def )", source, flags=re.S).group(0)
        self.assertLess(ht.index("_deploy_custom_template_sync"), ht.index('config["template_id"] = tpl_id'))
        self.assertLess(ht.index("FileLock(USER_LOCK_FILE)"), ht.index("_deploy_custom_template_sync"))

    # ── W1-BOT-02 & W1-BOT-10: tomllib strict load refuses wipe, main guard, foreign key parity ──
    def test_load_toml_strict_refuses_corrupt_toml_and_save_refuses_losing_main(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text('[access.users]\nmain = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n".dotuser" = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n', encoding="utf-8")
            self.bot.TELEMT_CONFIG = str(cfg)

            users = self.bot.load_telemt_users(strict=True)
            self.assertIn("main", users)
            self.assertIn(".dotuser", users)

            # Refusal to lose 'main' from non-empty existing config
            self.assertFalse(self.bot.save_telemt_users({"bob": "cccccccccccccccccccccccccccccccc"}))
            self.assertIn('main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"', cfg.read_text(encoding="utf-8"))

            # Corrupt TOML raises TomlLoadError on strict path (never silently returns {})
            cfg.write_text("[access.users\nbroken === toml\n", encoding="utf-8")
            with self.assertRaises(self.bot.TomlLoadError):
                self.bot.load_telemt_users(strict=True)
            with self.assertRaises(self.bot.TomlLoadError):
                self.bot.load_user_max_unique_ips(strict=True)

    def test_save_toml_int_table_and_disabled_users_preserve_foreign_keys(self):
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text(
                '[access.users]\nmain = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n\n'
                '[access.user_max_unique_ips]\nmain = 3\n"foreign+key" = 5\n',
                encoding="utf-8",
            )
            disabled = Path(tmp) / "disabled_users.json"
            disabled.write_text(
                json.dumps({"version": 1, "users": {"foreign+disabled": "dddd", "alice": "eeee"}}),
                encoding="utf-8",
            )
            self.bot.TELEMT_CONFIG = str(cfg)
            self.bot.DISABLED_USERS_FILE = str(disabled)

            self.assertTrue(self.bot.save_user_max_unique_ips({"main": 4}))
            toml_text = cfg.read_text(encoding="utf-8")
            self.assertIn('"foreign+key" = 5', toml_text)
            self.assertIn('"main" = 4', toml_text)
            self.assertEqual(stat.S_IMODE(os.stat(cfg).st_mode), 0o600)

            self.assertTrue(self.bot.save_disabled_users({"bob": "ffff"}))
            dis_data = json.loads(disabled.read_text(encoding="utf-8"))
            self.assertEqual(dis_data["users"].get("foreign+disabled"), "dddd")
            self.assertEqual(dis_data["users"].get("bob"), "ffff")
            self.assertEqual(stat.S_IMODE(os.stat(disabled).st_mode), 0o600)

    def test_normalize_max_unique_ips_strict_canonical_validation(self):
        self.assertEqual(self.bot.normalize_max_unique_ips("0"), 0)
        self.assertEqual(self.bot.normalize_max_unique_ips("2"), 2)
        self.assertEqual(self.bot.normalize_max_unique_ips("1000000"), 1000000)
        for bad in ("1", "01", "02", "00", "-1", "+2", "1.5", "1000001", True, False, "abc"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.bot.normalize_max_unique_ips(bad)

    # ── W1-BOT-03 & W1-BOT-04: canonical lock, restore flock, 0600 secret writes ──
    def test_canonical_lock_and_restore_flock(self):
        self.assertEqual(self.bot.USER_LOCK_FILE, "/run/gotelegram/admin-users.lock")
        self.assertEqual(self.bot.CONFIG_JSON_LOCK, self.bot.USER_LOCK_FILE)
        source = BOT_PATH.read_text(encoding="utf-8")
        restore_fn = re.search(r"async def launch_full_restore\(.*?(?=\n\ndef )", source, flags=re.S).group(0)
        self.assertIn("flock 9", restore_fn)
        self.assertIn("export GT_CONFIG_LOCK_HELD=1", restore_fn)
        self.assertIn("close_fds=True", restore_fn)

    def test_save_allowed_ids_uses_lock_and_0600(self):
        import os
        import stat
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            env_path = Path(tmp) / ".env"
            env_path.write_text("BOT_TOKEN=123456:ABCDEF_secret_token_value\n", encoding="utf-8")
            self.bot.ENV_FILE = str(env_path)
            self.bot.USER_LOCK_FILE = str(Path(tmp) / "admin-users.lock")
            self.bot.ALLOWED_IDS = {111222}
            self.assertTrue(self.bot._save_allowed_ids())
            self.assertEqual(stat.S_IMODE(os.stat(env_path).st_mode), 0o600)
            self.assertIn("ALLOWED_IDS=111222", env_path.read_text(encoding="utf-8"))

    # ── W1-BOT-05: persistent one-time claim deadline survives reboots + add_admin return check ──
    def test_admin_claim_deadline_persists_expiry_across_reboots(self):
        import tempfile
        import time

        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / ".admin_claimed"
            self.bot.ADMIN_CLAIMED_MARKER = str(marker)
            self.bot._WAITING_FOR_ADMIN = True
            self.bot.ADMIN_CLAIM_WINDOW_SECONDS = 600
            self.bot._BOT_START_WALL = time.time()

            # Fresh boot opens window and persists deadline:<epoch>
            self.assertTrue(self.bot.admin_claim_open())
            self.assertTrue(marker.read_text(encoding="utf-8").startswith("deadline:"))

            # Simulate window expiring, then VPS reboot resetting _BOT_START_WALL
            marker.write_text(f"deadline:{int(time.time()) - 5}\n", encoding="utf-8")
            self.bot._BOT_START_WALL = time.time()
            self.assertFalse(self.bot.admin_claim_open())
            self.assertEqual(marker.read_text(encoding="utf-8").strip(), "expired")
            # Second reboot still closed
            self.bot._BOT_START_WALL = time.time()
            self.assertFalse(self.bot.admin_claim_open())

    def test_admin_claim_checks_add_admin_return_value(self):
        import types

        self.bot._WAITING_FOR_ADMIN = True
        self.bot.admin_claim_open = lambda: True
        self.bot.add_admin = lambda uid: False
        edits = []

        async def fake_edit(query, text, **kw):
            edits.append(text)

        async def fake_answer(*a, **kw):
            return None

        self.bot.safe_edit_message = fake_edit
        update = types.SimpleNamespace(
            callback_query=types.SimpleNamespace(data="admin_confirm_42", answer=fake_answer),
            effective_user=types.SimpleNamespace(id=42),
        )
        context = types.SimpleNamespace(user_data={})
        self._run(self.bot.handle_callback(update, context))
        self.assertTrue(edits)
        self.assertIn(".env", edits[-1])
        self.assertNotIn("Вы назначены", edits[-1])
        self.assertNotIn("You are now assigned", edits[-1])

    # ── W1-BOT-06 & W1-BOT-18: status_backups, Maintenance, /keyboard, SSH path, warp_key_badfmt ──
    def test_i18n_keys_and_wording_fixes(self):
        ru = json.loads((ROOT / "gotelegram-bot" / "lang" / "ru.json").read_text(encoding="utf-8"))
        en = json.loads((ROOT / "gotelegram-bot" / "lang" / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(ru["status_backups"], "Бекапов")
        self.assertEqual(en["status_backups"], "Backups")
        self.assertIn("Maintenance", en["web_block_need_core"])
        self.assertNotIn("Service", en["web_block_need_core"])
        self.assertIn("/keyboard", ru["help_lines"])
        self.assertIn("/keyboard", en["help_lines"])
        self.assertIn("XXXXXXXX-XXXXXXXX-XXXXXXXX", ru["warp_key_badfmt"])
        self.assertIn("XXXXXXXX-XXXXXXXX-XXXXXXXX", en["warp_key_badfmt"])
        self.assertNotIn("restart the bot and press /start", en["admin_claim_expired"])
        self.assertIn("2) Установить/Обновить", ru["lite_install_cli_body"])
        self.assertIn("2) Установить/Обновить", ru["pro_install_cli_body"])

    # ── W1-BOT-07: HTML escaping in cmd_addadmin, miniapp, cb_menu_update, get_status_text ──
    def test_cmd_addadmin_escapes_html_rejects_nonpositive_and_empty_parts(self):
        import types

        self.bot.ALLOWED_IDS = {1}
        self.bot._WAITING_FOR_ADMIN = False
        replies = []

        async def reply_text(text, **kw):
            replies.append((text, kw))

        update = types.SimpleNamespace(
            effective_user=types.SimpleNamespace(id=1),
            message=types.SimpleNamespace(reply_text=reply_text),
        )
        # Comma-only args must not crash with empty message
        ctx_empty = types.SimpleNamespace(args=[",", " , "], user_data={})
        self._run(self.bot.cmd_addadmin(update, ctx_empty))
        self.assertTrue(replies[-1][0].strip())

        # Malicious HTML + non-positive ID
        ctx_bad = types.SimpleNamespace(args=["<12345>", "0", "-99"], user_data={})
        self._run(self.bot.cmd_addadmin(update, ctx_bad))
        self.assertIn("&lt;12345&gt;", replies[-1][0])
        self.assertIn("-99", replies[-1][0])
        self.assertNotIn("<12345>", replies[-1][0])

    def test_miniapp_menu_escapes_html_and_handles_status_error(self):
        import types

        edits = []

        async def fake_edit(query, text, reply_markup=None, parse_mode=None, **kw):
            btns = [b.callback_data for row in reply_markup.inline_keyboard for b in row] if reply_markup else []
            edits.append((text, btns, parse_mode))

        self.bot.safe_edit_message = fake_edit

        async def fake_action_err(action, timeout=300, **params):
            return {"status": "error", "message": "boom <err> & fail"}

        self.bot.run_bot_action = fake_action_err
        update = types.SimpleNamespace(
            callback_query=types.SimpleNamespace(),
            effective_user=types.SimpleNamespace(id=1),
        )
        self._run(self.bot._render_miniapp_menu(update, types.SimpleNamespace(user_data={}), note="⚠️ <raw>"))
        text, btns, _ = edits[-1]
        self.assertIn("boom &lt;err&gt; &amp; fail", text)
        self.assertIn("&lt;raw&gt;", text)
        self.assertNotIn("ma_on", btns)

        async def fake_action_ok(action, timeout=300, **params):
            return {"status": "ok", "url": "", "blocker": "<bad_blocker>"}

        self.bot.run_bot_action = fake_action_ok
        self._run(self.bot._render_miniapp_menu(update, types.SimpleNamespace(user_data={})))
        self.assertIn("&lt;bad_blocker&gt;", edits[-1][0])

    # ── W1-BOT-08 & W1-BOT-19: i18n lazy default lang, mtime cache, defensive load, atomic save ──
    def test_i18n_lazy_default_lang_and_mtime_cache(self):
        import importlib.util
        import os
        import stat
        import tempfile

        spec = importlib.util.spec_from_file_location("gt_i18n_test", ROOT / "gotelegram-bot" / "i18n.py")
        i18n = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(i18n)

        # W1-BOT-19: unused DEFAULT_LANG removed
        self.assertFalse(hasattr(i18n, "DEFAULT_LANG"))

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"language": "ru"}), encoding="utf-8")
            marker = Path(tmp) / ".language"
            ulangs = Path(tmp) / "user_langs.json"
            ulangs.write_text(json.dumps({"bad_key": "en", "123": "en"}), encoding="utf-8")

            i18n.GOTELEGRAM_CONFIG = cfg
            i18n.GOTELEGRAM_LANG_MARKER = marker
            i18n.USER_LANG_FILE = ulangs
            i18n._USER_LANGS = {}
            i18n._USER_LANGS_LOADED = False
            i18n._DEFAULT_LANG_CACHE = {"key": None, "val": "en"}

            # Defensive loading skips bad_key without dropping 123
            calls = []
            orig_detect = i18n._detect_default_lang

            def tracked_detect():
                calls.append(1)
                return orig_detect()

            i18n._detect_default_lang = tracked_detect
            self.assertEqual(i18n.get_user_lang(123), "en")
            # Known user MUST NOT call _detect_default_lang at all
            self.assertEqual(calls, [])

            # Unknown user calls _detect_default_lang once, then hits mtime cache
            i18n._detect_default_lang = orig_detect
            orig_open = open
            open_hits = []

            def counting_open(path, *a, **kw):
                if str(path) == str(cfg):
                    open_hits.append(1)
                return orig_open(path, *a, **kw)

            import builtins
            builtins.open = counting_open
            try:
                self.assertEqual(i18n.get_user_lang(999), "ru")
                self.assertEqual(i18n.get_user_lang(999), "ru")
                self.assertEqual(len(open_hits), 1)
            finally:
                builtins.open = orig_open

            # Atomic save writes 0600
            self.assertTrue(i18n.set_user_lang(555, "ru"))
            self.assertEqual(stat.S_IMODE(os.stat(ulangs).st_mode), 0o600)

    # ── W1-BOT-09: run_bot_action scans past corrupt/non-status trailing JSON lines ──
    def test_run_bot_action_scans_past_corrupt_and_non_status_json_lines(self):
        async def fake_sh(*args, timeout=300):
            stdout = (
                'info line\n'
                '{"status":"ok","value":"good"}\n'
                '{"not_a_status": true}\n'
                '{corrupt json line}\n'
            )
            return 0, stdout, ""

        self.bot.sh = fake_sh
        res = self._run(self.bot.run_bot_action("dummy"))
        self.assertEqual(res, {"status": "ok", "value": "good"})

    # ── W1-BOT-12: Lite export resolves public IPv4 once ──
    def test_lite_export_resolves_public_ip_once(self):
        import tempfile
        import types

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"mode": "lite", "port": 443, "mask_host": "google.com"}), encoding="utf-8")
            self.bot.GOTELEGRAM_CONFIG = str(cfg)
            self.bot.ALLOWED_IDS = {1}
            self.bot._WAITING_FOR_ADMIN = False

            records = {
                f"u{i}": {"secret": f"{i:032x}", "enabled": True, "max_unique_ips": 0}
                for i in range(5)
            }
            self.bot.load_user_records = lambda strict=False: records

            ip_calls = []

            async def fake_sh(*args, timeout=60):
                if "https://api.ipify.org" in args:
                    ip_calls.append(args)
                    return 0, "203.0.113.10\n", ""
                if args[:2] == ("which", "qrencode"):
                    return 1, "", ""
                return 0, "", ""

            self.bot.sh = fake_sh
            docs = []
            answers = []

            async def fake_answer(*a, **kw):
                answers.append((a, kw))

            async def fake_edit(*a, **kw):
                return True

            async def fake_reply_doc(**kw):
                docs.append(kw)

            async def fake_reply_text(*a, **kw):
                return None

            self.bot.safe_edit_message = fake_edit
            update = types.SimpleNamespace(
                effective_user=types.SimpleNamespace(id=1),
                callback_query=types.SimpleNamespace(
                    answer=fake_answer,
                    message=types.SimpleNamespace(reply_document=fake_reply_doc, reply_text=fake_reply_text),
                ),
            )
            self._run(self.bot.cb_user_export(update, types.SimpleNamespace(user_data={})))
            self.assertEqual(len(ip_calls), 1, f"expected 1 ipify call, got {len(ip_calls)}")
            self.assertEqual(len(answers), 1, "cb_user_export must answer callback exactly once")
            self.assertEqual(len(docs), 1)

    # ── W1-BOT-17: post-restart traffic delta & deterministic backup hash token ──
    def test_user_traffic_history_handles_counter_reset(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "user_stats_history.csv"
            hist.write_text(
                "epoch,user,total_octets\n"
                "1000,alice,1000\n"
                "1060,alice,2500\n"
                "1120,alice,500\n",
                encoding="utf-8",
            )
            self.bot.USER_STATS_HISTORY = str(hist)
            out = self.bot.user_traffic_history_summary("alice", 1)
            # Delta = (2500 - 1000) + 500 = 2000 B = 2.0 KB (previously dropped 500 B -> 1.5 KB)
            self.assertIn("2.0 KB", out)

    def test_backup_cb_key_resolves_deterministically_after_new_backup(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            self.bot.BACKUP_DIR = tmp
            b1 = Path(tmp) / "gotelegram_2026_01.tar.gz"
            b1.write_bytes(b"abc")
            tok1 = self.bot._backup_cb_key(b1.name)
            # Adding a newer archive shifts list ordering, but hash token still resolves to b1
            b2 = Path(tmp) / "gotelegram_2026_02.tar.gz"
            b2.write_bytes(b"def")
            self.assertEqual(self.bot._resolve_backup_cb_key(tok1), b1.name)

    def test_mutating_user_handlers_abort_without_overwriting_corrupt_toml(self):
        import tempfile
        import types

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            broken_content = "[access.users\nbroken === toml\n"
            cfg.write_text(broken_content, encoding="utf-8")
            self.bot.TELEMT_CONFIG = str(cfg)
            self.bot.USER_LOCK_FILE = str(Path(tmp) / "admin-users.lock")
            self.bot.DISABLED_USERS_FILE = str(Path(tmp) / "disabled.json")

            async def fake_mark():
                return None

            self.bot.telemt_reload_mark = fake_mark
            replies = []

            async def reply_text(text, **kw):
                replies.append(text)

            update = types.SimpleNamespace(
                effective_user=types.SimpleNamespace(id=1),
                message=types.SimpleNamespace(reply_text=reply_text),
            )
            ctx = types.SimpleNamespace(user_data={})
            res = self._run(self.bot.create_user_from_text(update, ctx, "bob"))
            self.assertTrue(res)
            self.assertEqual(cfg.read_text(encoding="utf-8"), broken_content)
            self.assertIn("config.toml", replies[-1])

    def test_status_guards_and_action_failures_surfaced(self):
        import types

        edits = []
        replies = []
        answered = []

        async def fake_edit(query, text, reply_markup=None, parse_mode=None, **kw):
            btns = [b.callback_data for row in reply_markup.inline_keyboard for b in row] if reply_markup else []
            edits.append((text, btns))

        async def fake_answer(*a, **kw):
            answered.append((a, kw))

        async def fake_reply(text, **kw):
            replies.append(text)

        self.bot.safe_edit_message = fake_edit
        update = types.SimpleNamespace(
            effective_user=types.SimpleNamespace(id=1),
            callback_query=types.SimpleNamespace(
                data="adpi_set~p1",
                answer=fake_answer,
                message=types.SimpleNamespace(reply_text=fake_reply),
            ),
        )
        ctx = types.SimpleNamespace(user_data={})

        # WARP menu status failure hides enable/disable buttons
        async def fake_warp_err():
            return {"status": "error", "message": "warp-status timeout"}

        self.bot._warp_read_status = fake_warp_err
        self._run(self.bot._render_warp_menu(update, ctx))
        self.assertIn("warp-status timeout", edits[-1][0])
        self.assertNotIn("warp_on_free", edits[-1][1])

        # Anti-DPI menu status failure hides preset buttons
        async def fake_adpi_err(action, timeout=300, **params):
            return {"status": "error", "message": "lock busy"}

        self.bot.run_bot_action = fake_adpi_err
        self._run(self.bot._render_antidpi_menu(update, ctx))
        self.assertIn("lock busy", edits[-1][0])
        self.assertNotIn("adpi_set~p4", edits[-1][1])

        # cb_antidpi_set aborts preset-apply if mekofix-off fails
        called = []

        async def fake_off_fails(action, timeout=300, **params):
            called.append(action)
            if action == "mekofix-off":
                return {"status": "error", "message": "nft remove failed"}
            return {"status": "ok", "state": "on", "version": "v3", "current": "4"}

        self.bot.run_bot_action = fake_off_fails
        self._run(self.bot.cb_antidpi_set(update, ctx))
        self.assertIn("mekofix-off", called)
        self.assertNotIn("preset-apply", called)
        self.assertIn("nft remove failed", replies[-1])

        # cb_web_carrier answers callback first and aborts on web-status error
        answered.clear()
        called.clear()

        async def fake_web_err(action, timeout=300, **params):
            called.append(action)
            return {"status": "error", "message": "web-status err"}

        self.bot.run_bot_action = fake_web_err
        self._run(self.bot.cb_web_carrier(update, ctx))
        self.assertEqual(len(answered), 1)
        self.assertEqual(called, ["web-status", "web-status"])

    def test_user_toggle_rolls_back_on_partial_write_failure(self):
        import tempfile
        import types

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.toml"
            cfg.write_text(
                '[access.users]\nmain = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n'
                'bob = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n',
                encoding="utf-8",
            )
            disabled = Path(tmp) / "disabled_users.json"
            self.bot.TELEMT_CONFIG = str(cfg)
            self.bot.DISABLED_USERS_FILE = str(disabled)
            self.bot.USER_LOCK_FILE = str(Path(tmp) / "admin-users.lock")

            async def fake_mark():
                return None

            self.bot.telemt_reload_mark = fake_mark
            # Force save_telemt_users to fail after save_disabled_users succeeded
            self.bot.save_telemt_users = lambda users: False
            edits = []

            async def fake_edit(query, text, reply_markup=None, **kw):
                edits.append((text, reply_markup))

            async def fake_answer(*a, **kw):
                return None

            self.bot.safe_edit_message = fake_edit
            tok = self.bot.user_cb_key("bob")
            update = types.SimpleNamespace(
                effective_user=types.SimpleNamespace(id=1),
                callback_query=types.SimpleNamespace(data=f"user_toggle~{tok}~off", answer=fake_answer),
            )
            self._run(self.bot.cb_user_toggle(update, types.SimpleNamespace(user_data={})))
            # Rollback must have removed bob from disabled_users.json so there is no split state
            self.assertNotIn("bob", self.bot.load_disabled_users())
            self.assertIsNotNone(edits[-1][1], "error screen must include Back button")

    def test_drop_foreign_keyboard_marks_reply_kb_shown(self):
        import tempfile
        import types

        with tempfile.TemporaryDirectory() as tmp:
            self.bot.KEYBOARD_CLEANED_FILE = str(Path(tmp) / ".keyboard_cleaned.json")
            self.bot.REPLY_KB_STATE_FILE = str(Path(tmp) / ".reply_keyboard.json")
            sent = []

            async def fake_send(**kw):
                sent.append(kw)

            bot_obj = types.SimpleNamespace(send_message=fake_send)
            update = types.SimpleNamespace(
                effective_chat=types.SimpleNamespace(id=777),
                effective_user=types.SimpleNamespace(id=1),
                get_bot=lambda: bot_obj,
            )
            self._run(self.bot._drop_foreign_keyboard(update))
            self.assertEqual(len(sent), 1)
            self.assertTrue(self.bot._reply_kb_shown(777))

    def test_templates_catalog_mtime_cache_avoids_repeated_json_loads(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cat = Path(tmp) / "templates_catalog.json"
            cat.write_text(json.dumps({
                "categories": [{"id": "biz", "name": "Biz", "templates": [{"id": "tpl_1", "name": "One"}]}]
            }), encoding="utf-8")
            self.bot.TEMPLATES_CATALOG = str(cat)
            self.bot._TEMPLATES_CATALOG_CACHE = {"sig": None, "catalog": None, "by_id": {}, "by_hash": {}, "by_cat": {}}

            loads = []
            orig_load = self.bot.load_json

            def counting_load(path):
                if path == str(cat):
                    loads.append(path)
                return orig_load(path)

            self.bot.load_json = counting_load
            c1 = self.bot.load_templates_catalog_cache()
            c2 = self.bot.load_templates_catalog_cache()
            self.assertIs(c1, c2)
            self.assertEqual(len(loads), 1)
            self.assertEqual(c1["by_id"]["tpl_1"]["name"], "One")

    def test_install_gotelegram_bot_sh_hardening(self):
        sh_text = (ROOT / "install_gotelegram_bot.sh").read_text(encoding="utf-8")
        self.assertIn("Description=GoTelegram v${GT_VER} Local Web Admin", sh_text)
        self.assertNotIn("Description=GoTelegram v2.5.0 Local Web Admin", sh_text)
        self.assertIn("umask 077", sh_text)
        self.assertIn("BOT_LANG=", sh_text)
        self.assertIn("if ! read -r TOKEN; then", sh_text)

    # ── W1-REV-04 & W1-REV-05: launch_full_restore detaches via systemd-run & sources telemt_config + shared443
    def test_w1_rev_04_05_launch_full_restore_systemd_run_and_libs(self):
        import tempfile
        import types
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            self.bot.USER_LOCK_FILE = str(Path(tmp) / "run" / "admin-users.lock")
            self.bot.BACKUP_RESTORE_LOG = str(Path(tmp) / "restore.log")
            calls = []

            async def fake_exec(*args, **kwargs):
                calls.append((args, kwargs))
                return types.SimpleNamespace(wait=self._async_val(0))

            with mock.patch.object(self.bot.shutil, "which", return_value="/usr/bin/systemd-run"), \
                 mock.patch.object(self.bot.asyncio, "create_subprocess_exec", side_effect=fake_exec):
                self._run(self.bot.launch_full_restore("/opt/gotelegram/backups/b.tar.gz"))

            self.assertEqual(len(calls), 1)
            argv, kwargs = calls[0]
            self.assertEqual(argv[0], "/usr/bin/systemd-run")
            self.assertIn("--quiet", argv)
            self.assertIn("--no-block", argv)
            self.assertIn("--collect", argv)
            self.assertTrue(any(a.startswith("--unit=gotelegram-restore-") for a in argv))
            shell_cmd = argv[-1]
            self.assertIn("/opt/gotelegram/lib/telemt_config.sh", shell_cmd)
            self.assertIn("/opt/gotelegram/lib/shared443.sh", shell_cmd)
            self.assertIn("restore.log", shell_cmd)
            self.assertIn("flock 9", shell_cmd)

            # Fallback when systemd-run is absent
            calls.clear()
            with mock.patch.object(self.bot.shutil, "which", return_value=None), \
                 mock.patch.object(self.bot.asyncio, "create_subprocess_exec", side_effect=fake_exec):
                self._run(self.bot.launch_full_restore("/opt/gotelegram/backups/b.tar.gz"))
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0][0], "bash")
            self.assertTrue(calls[0][1].get("start_new_session"))
            self.assertTrue(calls[0][1].get("close_fds"))

    @staticmethod
    def _async_val(v):
        async def _fn():
            return v
        return _fn

    # ── W1-REV-08 & W1-REV-14: no reply_text inside FileLock, .gotelegram_template_id written, no utcnow()
    def test_w1_rev_08_14_no_reply_in_filelock_template_id_and_utc(self):
        import ast
        import tempfile
        import warnings

        # 1) AST check: zero reply_text calls inside any `async with FileLock(...)` block
        tree = ast.parse(BOT_PATH.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncWith):
                is_filelock = any(
                    isinstance(item.context_expr, ast.Call)
                    and isinstance(item.context_expr.func, ast.Name)
                    and item.context_expr.func.id == "FileLock"
                    for item in node.items
                )
                if is_filelock:
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Attribute) and sub.attr == "reply_text":
                            self.fail(f"reply_text awaited inside FileLock at line {sub.lineno}")

        # 2) _deploy_custom_template_sync writes .gotelegram_template_id & .gotelegram_template_source
        with tempfile.TemporaryDirectory() as tmp:
            src_dir = Path(tmp) / "src"
            web_root = Path(tmp) / "www"
            src_dir.mkdir()
            (src_dir / "index.html").write_text("<h1>Custom</h1>", encoding="utf-8")
            (src_dir / ".custom_git_source").write_text("https://github.com/a/b\n", encoding="utf-8")
            self.bot.WEBSITE_ROOT = str(web_root)
            self.bot._deploy_custom_template_sync(str(src_dir), "custom_abc123", "https://github.com/a/b")
            self.assertEqual((web_root / ".gotelegram_template_id").read_text(encoding="utf-8").strip(), "custom_abc123")
            self.assertEqual((web_root / ".gotelegram_template_source").read_text(encoding="utf-8").strip(), "https://github.com/a/b")
            self.assertFalse((web_root / ".custom_git_source").exists())

            # 3) save_disabled_users uses timezone-aware UTC (no utcnow DeprecationWarning)
            self.bot.DISABLED_USERS_FILE = str(Path(tmp) / "disabled.json")
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", DeprecationWarning)
                self.assertTrue(self.bot.save_disabled_users({"alice": "a" * 32}))
            self.assertFalse(
                any("utcnow" in str(w.message) for w in caught),
                f"save_disabled_users triggered utcnow DeprecationWarning: {caught}",
            )
            saved = json.loads((Path(tmp) / "disabled.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["updated_at"].endswith("Z"))

    # ── W2-PERF-04: slim cached templates_catalog entries preserve used fields & drop bulky unused keys
    def test_w2_perf_04_slim_templates_catalog_cache(self):
        import hashlib
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cat = Path(tmp) / "templates_catalog.json"
            repeated_desc = "Corporate landing page with minimalist layout"
            cat.write_text(json.dumps({
                "categories": [
                    {
                        "id": "business",
                        "name": "Business",
                        "icon": "🏢",
                        "extra_cat_blob": "x" * 1024,
                        "templates": [
                            {
                                "id": "tpl_alpha",
                                "name": "Alpha",
                                "description": repeated_desc,
                                "preview_url": "https://example.test/alpha",
                                "repo_url": "https://github.com/example/alpha",
                                "source": "html5up",
                                "sparse_path": "alpha",
                                "license": "MIT",
                                "stars": 123,
                                "tags": ["corp", "landing"],
                                "screenshots": ["https://example.test/s1.png"],
                                "author": "someone",
                            },
                            {
                                "id": "tpl_beta",
                                "name": "Beta",
                                "description": repeated_desc,
                                "preview_url": "",
                                "repo_url": "https://github.com/example/beta",
                                "source": "html5up",
                                "license": "CC-BY-3.0",
                            },
                        ],
                    }
                ]
            }), encoding="utf-8")
            self.bot.TEMPLATES_CATALOG = str(cat)
            self.bot._TEMPLATES_CATALOG_CACHE = {"sig": None, "catalog": None, "by_id": {}, "by_hash": {}, "by_cat": {}}

            cache = self.bot.load_templates_catalog_cache()
            # Category preserves id, name, templates and strips unused icon / extra_cat_blob
            biz = cache["by_cat"]["business"]
            self.assertEqual(set(biz.keys()), {"id", "name", "templates"})
            self.assertEqual(biz["name"], "Business")
            self.assertEqual(len(biz["templates"]), 2)

            # Template entries preserve all bot-used fields and drop bulky unused keys
            alpha = cache["by_id"]["tpl_alpha"]
            beta = cache["by_id"]["tpl_beta"]
            self.assertEqual(alpha["id"], "tpl_alpha")
            self.assertEqual(alpha["name"], "Alpha")
            self.assertEqual(alpha.get("description"), repeated_desc)
            self.assertIn("preview_url", alpha)
            self.assertEqual(alpha["preview_url"], "https://example.test/alpha")
            for unused in ("repo_url", "source", "sparse_path", "license", "stars", "tags", "screenshots", "author"):
                self.assertNotIn(unused, alpha)

            # Empty preview_url is omitted so cb_pro_template doesn't emit a broken empty link
            self.assertNotIn("preview_url", beta)
            self.assertEqual(beta.get("description"), repeated_desc)
            # Repeated descriptions are interned to share a single string object
            self.assertIs(alpha["description"], beta["description"])

            # by_hash and template_display_name keep working identically
            expected_hash = hashlib.sha1(b"tpl_alpha").hexdigest()[:12]
            self.assertEqual(cache["by_hash"][expected_hash], "tpl_alpha")
            self.assertEqual(self.bot.template_display_name("tpl_alpha"), "Alpha (tpl_alpha)")

            # W2-REV-05: atomic dict replacement never mutates snapshots held by concurrent readers
            snap1 = cache
            cat.write_text(json.dumps({
                "categories": [{"id": "newcat", "name": "New", "templates": [{"id": "tpl_gamma", "name": "Gamma"}]}]
            }), encoding="utf-8")
            snap2 = self.bot.load_templates_catalog_cache()
            self.assertIsNot(snap1, snap2)
            self.assertIn("tpl_alpha", snap1["by_id"])
            self.assertNotIn("tpl_gamma", snap1["by_id"])
            self.assertIn("tpl_gamma", snap2["by_id"])
            self.assertIs(self._run(self.bot.get_templates_catalog_cache()), snap2)
            # Deleting catalog replaces cache atomically without mutating snap2
            cat.unlink()
            snap3 = self.bot.load_templates_catalog_cache()
            self.assertIsNot(snap2, snap3)
            self.assertIn("tpl_gamma", snap2["by_id"])
            self.assertIsNone(snap3["catalog"])

    # ── Wave 3 fixes: W3-02, W3-03, W3-07, W3-08, W3-10, W3-11 ──
    def test_w3_02_03_07_08_10_11_bot_fixes(self):
        import os
        import tempfile
        import tomllib
        from unittest import mock

        # W3-02: protocol allowlist flags on _download_custom_git_template
        source = BOT_PATH.read_text(encoding="utf-8")
        dl = re.search(r"async def _download_custom_git_template\(.*?(?=\n\nasync def )", source, flags=re.S).group(0)
        for flag in (
            '"protocol.allow=never"',
            '"protocol.https.allow=always"',
            '"protocol.ext.allow=never"',
            '"protocol.file.allow=never"',
        ):
            self.assertIn(flag, dl)

        # W3-03: tpl_err_too_big present in both en/ru and rendered in cb_pro_confirm
        en_lang = json.loads((ROOT / "gotelegram-bot" / "lang" / "en.json").read_text(encoding="utf-8"))
        ru_lang = json.loads((ROOT / "gotelegram-bot" / "lang" / "ru.json").read_text(encoding="utf-8"))
        self.assertIn("tpl_err_too_big", en_lang)
        self.assertIn("tpl_err_too_big", ru_lang)

        edits = []
        orig_edit = self.bot.safe_edit_message
        orig_action = self.bot.run_bot_action
        orig_load_json = self.bot.load_json
        orig_cache = self.bot.get_templates_catalog_cache
        orig_allowed = set(self.bot.ALLOWED_IDS)
        try:
            async def fake_edit(q, text, **kw):
                edits.append(text)
            async def fake_action(action, **kw):
                return {"status": "error", "code": "too_big", "message": "template exceeds maximum allowed size (150 MB)"}
            async def fake_cache():
                return {"by_hash": {"deadbeef1234": "big_tpl"}, "by_id": {"big_tpl": {"id": "big_tpl", "name": "Big"}}}
            self.bot.safe_edit_message = fake_edit
            self.bot.run_bot_action = fake_action
            self.bot.load_json = lambda p: {"mode": "pro", "domain": "example.test"}
            self.bot.get_templates_catalog_cache = fake_cache
            self.bot.ALLOWED_IDS = {42}
            q = mock.MagicMock()
            q.data = "pro_confirm_deadbeef1234"
            q.answer = mock.AsyncMock()
            u = mock.MagicMock()
            u.effective_user.id = 42
            u.callback_query = q
            ctx = mock.MagicMock()
            ctx.user_data = {"pro_tpl_map": {"deadbeef1234": "big_tpl"}}
            self._run(self.bot.cb_pro_confirm(u, ctx))
            self.assertTrue(edits)
            self.assertNotIn("(<code>too_big</code>)", edits[-1])
            self.assertTrue(
                en_lang["tpl_err_too_big"] in edits[-1] or ru_lang["tpl_err_too_big"] in edits[-1],
                edits[-1],
            )
        finally:
            self.bot.safe_edit_message = orig_edit
            self.bot.run_bot_action = orig_action
            self.bot.load_json = orig_load_json
            self.bot.get_templates_catalog_cache = orig_cache
            self.bot.ALLOWED_IDS = orig_allowed

        # W3-08: @branch parsing parity with lib/templates_catalog.sh:606
        self.assertEqual(
            self.bot._parse_custom_git_url("https://example.com/repo.git@feature/foo"),
            ("https://example.com/repo.git", "feature/foo"),
        )
        self.assertEqual(
            self.bot._parse_custom_git_url("https://example.com/repo.git@main"),
            ("https://example.com/repo.git", "main"),
        )
        self.assertEqual(
            self.bot._parse_custom_git_url("https://example.com/repo.git@"),
            ("https://example.com/repo.git", None),
        )
        self.assertEqual(
            self.bot._parse_custom_git_url("https://example.com/@org/repo.git"),
            ("https://example.com/@org/repo.git", None),
        )
        for bad_branch in ("--bare", "-x", "a..b", "feat/", "main.lock", "a//b"):
            _, br = self.bot._parse_custom_git_url(f"https://example.com/repo.git@{bad_branch}")
            self.assertIsNone(br, f"Must reject bad branch: {bad_branch}")

        # W3-10: _web_profile_lines supports single-quoted TOML keys with escaping
        profs = self.bot._web_profile_lines([r"""'single"q' = "1111" """, r"""'a\b' = "2222" """])
        self.assertIn('user = "single\\"q"', profs)
        self.assertIn('user = "a\\\\b"', profs)

        # W3-07 & W3-11: single atomic save_telemt_users_and_limits, mkstemp, and restart flag only after replace
        with tempfile.TemporaryDirectory() as raw:
            cfg = Path(raw) / "config.toml"
            dis = Path(raw) / "disabled.json"
            lock_f = Path(raw) / "users.lock"
            cfg.write_text(
                '[access.users]\n'
                'main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n'
                '"bob" = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n'
                '[access.user_max_unique_ips]\n'
                '"bob" = 4\n'
                '[[web.vhosts]]\n'
                'host = "web.example.test"\n',
                encoding="utf-8",
            )
            self.bot.TELEMT_CONFIG = str(cfg)
            self.bot.DISABLED_USERS_FILE = str(dis)
            self.bot.USER_LOCK_FILE = str(lock_f)

            # W3-11: os.replace failure must NOT set _TELEMT_RESTART_REQUIRED and must clean up temp files
            self.bot._TELEMT_RESTART_REQUIRED = False
            with mock.patch("os.replace", side_effect=OSError("ENOSPC")):
                self.assertFalse(
                    self.bot.save_telemt_users({"main": "a" * 32, "bob": "b" * 32})
                )
            self.assertFalse(self.bot._TELEMT_RESTART_REQUIRED, "_TELEMT_RESTART_REQUIRED must stay False on failed os.replace")
            self.assertEqual([p.name for p in Path(raw).iterdir() if ".tmp" in p.name], [])

            self.bot._TELEMT_RESTART_REQUIRED = False
            with mock.patch("os.replace", side_effect=OSError("ENOSPC")):
                self.assertFalse(
                    self.bot.save_telemt_users_and_limits({"main": "a" * 32}, {})
                )
            self.assertFalse(self.bot._TELEMT_RESTART_REQUIRED)
            self.assertEqual([p.name for p in Path(raw).iterdir() if ".tmp" in p.name], [])

            # R3-07: save_toml_int_table os.replace failure cleans up temp file and preserves flag
            self.bot._TELEMT_RESTART_REQUIRED = False
            with mock.patch("os.replace", side_effect=OSError("ENOSPC")):
                self.assertFalse(
                    self.bot.save_toml_int_table("access.user_max_unique_ips", {"bob": 6})
                )
            self.assertFalse(self.bot._TELEMT_RESTART_REQUIRED)
            self.assertEqual([p.name for p in Path(raw).iterdir() if ".tmp" in p.name], [])

            # W3-07: cb_user_delete_confirm removes active user + IP limit in a SINGLE atomic write and revokes
            replace_calls = []
            orig_replace = os.replace
            def counting_replace(src, dst):
                replace_calls.append((src, dst))
                return orig_replace(src, dst)

            refreshes = []
            orig_refresh = self.bot.refresh_telemt_after_user_change
            orig_mark = self.bot.telemt_reload_mark
            orig_edit2 = self.bot.safe_edit_message
            orig_allowed2 = set(self.bot.ALLOWED_IDS)
            try:
                async def fake_mark():
                    return 7
                async def fake_refresh(mode, *a, **kw):
                    refreshes.append((mode, kw.get("before")))
                async def fake_edit2(q, text, **kw):
                    pass
                self.bot.telemt_reload_mark = fake_mark
                self.bot.refresh_telemt_after_user_change = fake_refresh
                self.bot.safe_edit_message = fake_edit2
                self.bot.ALLOWED_IDS = {42}
                q = mock.MagicMock()
                q.data = f"user_delok~{self.bot.user_cb_key('bob')}"
                q.answer = mock.AsyncMock()
                u = mock.MagicMock()
                u.effective_user.id = 42
                u.callback_query = q
                with mock.patch("os.replace", side_effect=counting_replace):
                    self._run(self.bot.cb_user_delete_confirm(u, mock.MagicMock()))
            finally:
                self.bot.refresh_telemt_after_user_change = orig_refresh
                self.bot.telemt_reload_mark = orig_mark
                self.bot.safe_edit_message = orig_edit2
                self.bot.ALLOWED_IDS = orig_allowed2

            self.assertEqual(len(replace_calls), 1, f"Expected single atomic write, got {replace_calls}")
            self.assertEqual(refreshes, [("revoke", 7)])
            self.assertTrue(self.bot._TELEMT_RESTART_REQUIRED)
            parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
            self.assertNotIn("bob", parsed["access"]["users"])
            self.assertNotIn("bob", parsed["access"].get("user_max_unique_ips", {}))

            # Even if save_disabled_users fails after telemt.toml committed, revoke refresh still runs
            cfg.write_text(
                '[access.users]\n'
                'main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n'
                '"carol" = "cccccccccccccccccccccccccccccccc"\n',
                encoding="utf-8",
            )
            dis.write_text(json.dumps({"version": 1, "users": {"carol": "c" * 32}}), encoding="utf-8")
            refreshes2 = []
            orig_save_dis = self.bot.save_disabled_users
            try:
                async def fake_mark2():
                    return 9
                async def fake_refresh2(mode, *a, **kw):
                    refreshes2.append((mode, kw.get("before")))
                async def fake_edit3(q, text, **kw):
                    pass
                self.bot.telemt_reload_mark = fake_mark2
                self.bot.refresh_telemt_after_user_change = fake_refresh2
                self.bot.safe_edit_message = fake_edit3
                self.bot.save_disabled_users = lambda d: False
                self.bot.ALLOWED_IDS = {42}
                q2 = mock.MagicMock()
                q2.data = f"user_delok~{self.bot.user_cb_key('carol')}"
                q2.answer = mock.AsyncMock()
                u2 = mock.MagicMock()
                u2.effective_user.id = 42
                u2.callback_query = q2
                self._run(self.bot.cb_user_delete_confirm(u2, mock.MagicMock()))
            finally:
                self.bot.save_disabled_users = orig_save_dis
                self.bot.refresh_telemt_after_user_change = orig_refresh
                self.bot.telemt_reload_mark = orig_mark
                self.bot.safe_edit_message = orig_edit2
                self.bot.ALLOWED_IDS = orig_allowed2
            self.assertEqual(refreshes2, [("revoke", 9)])

    def test_antidpi_crashed_v4_status_not_disguised_as_meko_style(self):
        """Release 2.10.64: crashed/stopped V4 with configured=v4 must NOT check p4 and must show adpi_v4_state_err."""
        import sys
        import tempfile
        import types
        edits = []

        async def fake_edit(query, text, reply_markup=None, **kw):
            labels = []
            if reply_markup is not None:
                for row in reply_markup.inline_keyboard:
                    for btn in row:
                        labels.append((btn.callback_data, btn.text))
            edits.append((text, labels))

        orig_edit = self.bot.safe_edit_message
        orig_act = self.bot.run_bot_action
        i18n_mod = sys.modules.get("i18n")
        orig_lang_file = getattr(i18n_mod, "USER_LANG_FILE", None) if i18n_mod else None
        td_lang = tempfile.TemporaryDirectory()
        try:
            if i18n_mod is not None:
                i18n_mod.USER_LANG_FILE = Path(td_lang.name) / "user_langs.json"
            self.bot.safe_edit_message = fake_edit
            update = types.SimpleNamespace(
                effective_user=types.SimpleNamespace(id=1),
                callback_query=types.SimpleNamespace(data="menu_antidpi"),
            )
            ctx = types.SimpleNamespace(user_data={})

            async def fake_crashed(action, timeout=300, **params):
                if action == "mekofix-status":
                    return {
                        "status": "ok",
                        "state": "off",
                        "version": "",
                        "v4": False,
                        "v4_installed": True,
                        "v4_rules": False,
                        "v4_profile": "v3",
                        "v4_ios": "split",
                        "v4_other_fragment": "on",
                        "configured": "v4",
                    }
                if action == "preset-status":
                    return {"status": "ok", "current": "4"}
                return {"status": "ok"}

            self.bot.run_bot_action = fake_crashed

            # RU and EN: anti-DPI menu shows warning + adpi_v4_state_err, and p4 is NOT checked
            for lang, expected_err in (
                ("ru", "V4 остановлен / сбой (правила не активны)"),
                ("en", "V4 stopped / failed (rules inactive)"),
            ):
                self.bot.set_user_lang(1, lang)
                self._run(self.bot._render_antidpi_menu(update, ctx))
                txt, btns = edits[-1]
                self.assertIn("⚠️", txt)
                self.assertIn(expected_err, txt)
                for cb, lbl in btns:
                    self.assertFalse(lbl.startswith("✅"), f"No preset must be checked on crashed V4 ({cb}: {lbl})")

                # V4 submenu shows ⚠️ adpi_v4_state_err when configured=v4 or v4_installed=True
                self._run(self.bot._render_adpi_v4_menu(update, ctx))
                v4_txt, _ = edits[-1]
                self.assertIn("⚠️", v4_txt)
                self.assertIn(expected_err, v4_txt)

            # V4 submenu shows draft label only when neither configured=v4 nor v4_installed
            async def fake_draft(action, timeout=300, **params):
                return {
                    "status": "ok",
                    "state": "off",
                    "v4": False,
                    "v4_installed": False,
                    "v4_rules": False,
                    "v4_profile": "v3",
                    "v4_ios": "split",
                    "v4_other_fragment": "on",
                    "configured": "",
                }

            self.bot.run_bot_action = fake_draft
            self.bot.set_user_lang(1, "en")
            self._run(self.bot._render_adpi_v4_menu(update, ctx))
            draft_txt, _ = edits[-1]
            self.assertIn("V4 inactive (saved draft)", draft_txt)
            self.assertNotIn("V4 stopped / failed", draft_txt)
        finally:
            self.bot.safe_edit_message = orig_edit
            self.bot.run_bot_action = orig_act
            if i18n_mod is not None and orig_lang_file is not None:
                i18n_mod.USER_LANG_FILE = orig_lang_file
            td_lang.cleanup()


if __name__ == "__main__":
    unittest.main()
