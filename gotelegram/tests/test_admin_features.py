import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = ROOT / "admin-web" / "server.py"


def load_server(tmpdir: Path):
    os.environ["GOTELEGRAM_BACKUP_DIR"] = str(tmpdir / "backups")
    os.environ["GOTELEGRAM_DIR"] = str(tmpdir / "gotelegram")
    os.environ["TELEMT_CONFIG"] = str(tmpdir / "etc" / "telemt" / "config.toml")
    os.environ["GOTELEGRAM_DISABLED_USERS"] = str(tmpdir / "gotelegram" / "disabled_users.json")
    module_name = "gotelegram_admin_server_test"
    sys.modules.pop(module_name, None)
    spec = importlib.util.spec_from_file_location(module_name, SERVER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class AdminFeatureTests(unittest.TestCase):
    def test_backup_path_accepts_only_local_archives(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            server = load_server(tmpdir)
            server.BACKUP_DIR.mkdir(parents=True)
            good = server.BACKUP_DIR / "gotelegram_backup_20260425_120000.tar.gz"
            good.write_text("backup", encoding="utf-8")
            encrypted = server.BACKUP_DIR / "gotelegram_backup_20260425_120001.tar.gz.enc"
            encrypted.write_text("backup", encoding="utf-8")
            legacy = server.BACKUP_DIR / "backup_20260425_120002.tar.gz"
            legacy.write_text("backup", encoding="utf-8")

            self.assertEqual(server.safe_backup_path(good.name), good.resolve())
            self.assertEqual(server.safe_backup_path(encrypted.name), encrypted.resolve())
            self.assertEqual(server.safe_backup_path(legacy.name), legacy.resolve())

            with self.assertRaises(ValueError):
                server.safe_backup_path("../outside.tar.gz")
            with self.assertRaises(ValueError):
                server.safe_backup_path("gotelegram_backup_20260425_120000.tar.gz.sha256")
            with self.assertRaises(FileNotFoundError):
                server.safe_backup_path("missing.tar.gz")

    def test_backup_schedule_calendar_rejects_unknown_values(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            self.assertEqual(server.backup_schedule_calendar("daily"), "*-*-* 03:20:00")
            self.assertEqual(server.backup_schedule_calendar("weekly"), "Sun 03:20:00")
            self.assertEqual(server.backup_schedule_calendar("monthly"), "*-*-01 03:20:00")
            self.assertIsNone(server.backup_schedule_calendar("off"))

            with self.assertRaises(ValueError):
                server.backup_schedule_calendar("hourly")

    def test_user_records_include_active_disabled_and_ip_limits(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            server = load_server(tmpdir)
            server.TELEMT_CONFIG.parent.mkdir(parents=True)
            server.TELEMT_CONFIG.write_text(
                "\n".join([
                    "[access.users]",
                    'main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"',
                    'client = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"',
                    "",
                    "[access.user_max_unique_ips]",
                    "main = 0",
                    "client = 2",
                    "disabled = 1",
                    "",
                ]),
                encoding="utf-8",
            )
            server.DISABLED_USERS_FILE.parent.mkdir(parents=True)
            server.DISABLED_USERS_FILE.write_text(
                json.dumps({"users": {"disabled": "cccccccccccccccccccccccccccccccc"}}),
                encoding="utf-8",
            )

            records = server.read_user_records()

            self.assertTrue(records["client"]["enabled"])
            self.assertEqual(records["client"]["max_unique_ips"], 2)
            self.assertFalse(records["disabled"]["enabled"])
            self.assertEqual(records["disabled"]["max_unique_ips"], 1)
            self.assertEqual(records["main"]["max_unique_ips"], 0)

    def test_write_user_max_unique_ips_preserves_other_toml_sections(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            server.TELEMT_CONFIG.parent.mkdir(parents=True)
            server.TELEMT_CONFIG.write_text(
                "\n".join([
                    "[server]",
                    "port = 443",
                    "",
                    "[access.users]",
                    'main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"',
                    'client = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"',
                    "",
                    "[access.user_max_unique_ips]",
                    "client = 3",
                    "old = 4",
                    "",
                    "[network]",
                    'dns_overrides = ["example.com:8443:127.0.0.1"]',
                    "",
                ]),
                encoding="utf-8",
            )

            server.write_user_max_unique_ips({"main": 1, "client": 0, "new": 5})
            text = server.TELEMT_CONFIG.read_text(encoding="utf-8")

            self.assertIn("[server]\nport = 443", text)
            self.assertIn("[network]\ndns_overrides", text)
            self.assertIn("[access.user_max_unique_ips]", text)
            self.assertIn('"main" = 1', text)
            self.assertIn('"new" = 5', text)
            self.assertNotIn("client = 3", text)
            self.assertNotIn("old = 4", text)

    def test_key_card_traffic_uses_live_ip_counts_not_stale_history(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            stale_history = {
                "epoch": 1000,
                "total_octets": 100,
                "current_connections": 16,
                "active_unique_ips": 8,
                "recent_unique_ips": 5,
            }
            original = server.runtime_user_traffic
            server.runtime_user_traffic = lambda name, enabled=True: {
                "ok": True,
                "enabled": True,
                "total_octets": 200,
                "current_connections": 0,
                "active_unique_ips": 0,
                "recent_unique_ips": 0,
            }
            try:
                snapshot = server.current_user_traffic_snapshot("client", True, stale_history, now=2000)
            finally:
                server.runtime_user_traffic = original

            self.assertEqual(snapshot["epoch"], 2000)
            self.assertEqual(snapshot["total_octets"], 200)
            self.assertEqual(snapshot["current_connections"], 0)
            self.assertEqual(snapshot["active_unique_ips"], 0)
            self.assertEqual(snapshot["recent_unique_ips"], 0)

    def test_key_card_traffic_fallback_keeps_only_historical_total(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            stale_history = {
                "epoch": 1000,
                "total_octets": 100,
                "current_connections": 16,
                "active_unique_ips": 8,
                "recent_unique_ips": 5,
            }
            original = server.runtime_user_traffic
            server.runtime_user_traffic = lambda name, enabled=True: {"ok": False}
            try:
                snapshot = server.current_user_traffic_snapshot("client", True, stale_history, now=2000)
            finally:
                server.runtime_user_traffic = original

            self.assertEqual(snapshot["epoch"], 1000)
            self.assertEqual(snapshot["total_octets"], 100)
            self.assertEqual(snapshot["current_connections"], 0)
            self.assertEqual(snapshot["active_unique_ips"], 0)
            self.assertEqual(snapshot["recent_unique_ips"], 0)

    def test_keys_view_uses_card_layout_without_horizontal_table(self):
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        styles = (ROOT / "admin-web" / "static" / "styles.css").read_text(encoding="utf-8")
        index = (ROOT / "admin-web" / "static" / "index.html").read_text(encoding="utf-8")

        self.assertNotIn('class="actions"', app_js)
        self.assertIn('class="key-card', app_js)
        self.assertIn('class="key-card-actions"', app_js)
        self.assertIn('class="action-buttons"', app_js)
        self.assertIn('class="key-name-button"', app_js)
        self.assertIn(".key-card .mini-actions,\n.key-card .action-buttons", styles)
        self.assertIn("grid-template-columns: 1fr", styles)
        self.assertIn("min-height: 44px", styles)
        self.assertNotIn("td.actions", styles)
        self.assertIn('class="keys-list" id="usersTable"', index)
        self.assertNotIn('class="keys-table"', index)

    def test_topbar_has_five_second_auto_refresh_toggle(self):
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        styles = (ROOT / "admin-web" / "static" / "styles.css").read_text(encoding="utf-8")
        index = (ROOT / "admin-web" / "static" / "index.html").read_text(encoding="utf-8")

        self.assertIn('id="autoRefreshToggle"', index)
        self.assertIn('data-i18n-title="autoRefresh"', index)
        self.assertIn("gotelegram-auto-refresh", app_js)
        self.assertIn("AUTO_REFRESH_MS = 5000", app_js)
        self.assertIn("setInterval", app_js)
        self.assertIn("clearInterval", app_js)
        self.assertIn(".auto-refresh-toggle", styles)

    def test_get_config_value_secret_accepts_quoted_main_user(self):
        with tempfile.TemporaryDirectory() as raw:
            config = Path(raw) / "config.toml"
            config.write_text(
                "\n".join([
                    "[access.users]",
                    '"main" = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"',
                    '"client" = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"',
                    "",
                ]),
                encoding="utf-8",
            )
            script = "\n".join([
                "set -e",
                f"source {shlex.quote(str(ROOT / 'lib' / 'telemt_config.sh'))}",
                f"get_config_value secret {shlex.quote(str(config))}",
            ])

            result = subprocess.run(
                ["bash", "-lc", script],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")

    def test_telemt_users_block_detects_quoted_main_user(self):
        script = "\n".join([
            "set -e",
            f"source {shlex.quote(str(ROOT / 'lib' / 'telemt_config.sh'))}",
            "block=$'\"main\" = \"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"\\n\"client\" = \"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\"'",
            "telemt_users_block_has_main \"$block\"",
        ])

        result = subprocess.run(
            ["bash", "-lc", script],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_telemt_restart_requests_are_debounced(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            calls = []
            original_run = server.run
            original_status = server.service_status
            try:
                server._LAST_TELEMT_RESTART = 0.0
                server.TELEMT_RESTART_DEBOUNCE_SECONDS = 30.0
                server.service_status = lambda name: "running"

                def fake_run(cmd, timeout=8):
                    calls.append(cmd)
                    return 0, "", ""

                server.run = fake_run
                self.assertTrue(server.request_service_restart("telemt"))
                self.assertTrue(server.request_service_restart("telemt"))
            finally:
                server.run = original_run
                server.service_status = original_status

            restart_calls = [cmd for cmd in calls if cmd[:3] == ["systemctl", "--no-block", "restart"]]
            self.assertEqual(len(restart_calls), 1)


class SiteStatusTests(unittest.TestCase):
    """Проверка сайта идёт на 127.0.0.1:443 с SNI домена, мимо DNS сервера
    (29.10.2026: резолвер хостера терял запросы, панель видела «сайт лежит»)."""

    def test_site_check_goes_local_without_dns(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            calls = []

            def fake_run(cmd, timeout=8):
                calls.append((cmd, timeout))
                return 0, "200", ""

            server.run = fake_run
            data = server.site_status({"domain": "example.com", "mode": "pro"}, force=True)
            self.assertEqual(len(calls), 1)
            cmd, timeout = calls[0]
            self.assertEqual(cmd[0], "curl")
            i = cmd.index("--resolve")
            self.assertEqual(cmd[i + 1], "example.com:443:127.0.0.1")
            i = cmd.index("--max-time")
            self.assertEqual(cmd[i + 1], "5")
            # при https_proxy в окружении curl ушёл бы в прокси мимо --resolve
            i = cmd.index("--noproxy")
            self.assertEqual(cmd[i + 1], "*")
            self.assertEqual(cmd[-1], "https://example.com/")
            self.assertLessEqual(timeout, 8)
            self.assertTrue(data["ok"])
            self.assertEqual((data["http_code"], data["url"]), (200, "https://example.com/"))

            server.run = lambda cmd, timeout=8: (28, "000", "curl: (28) timed out")
            self.assertFalse(server.site_status({"domain": "example.com", "mode": "pro"}, force=True)["ok"])

    def test_site_check_skips_lite_and_empty_domain(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            calls = []
            server.run = lambda cmd, timeout=8: calls.append(cmd) or (0, "200", "")
            lite = server.site_status({"domain": "example.com", "mode": "lite"}, force=True)
            empty = server.site_status({"domain": "", "mode": "pro"}, force=True)
            self.assertEqual(calls, [])
            self.assertFalse(lite["checked"])
            self.assertEqual(empty["error"], "domain_missing")




class WebLimitsTests(unittest.TestCase):
    """[web.limits].max_profiles: у ядра по умолчанию 32, профиль — на каждый ключ."""

    def test_limits_inserted_before_vhosts(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            lines = ["[web]", 'carrier = "https"', "", "[[web.vhosts]]", 'host = "x"', "[[web.vhosts.profiles]]", 'user = "main"']
            out = server._ensure_web_limits(lines)
            i = out.index("[web.limits]")
            self.assertEqual(out[i + 1], f"max_profiles = {server.WEB_MAX_PROFILES}")
            self.assertLess(i, out.index("[[web.vhosts]]"))
            with_limits = ["[web.limits]", "max_profiles = 4096", "[[web.vhosts]]"]
            self.assertEqual(server._ensure_web_limits(list(with_limits)), with_limits)
            no_web = ["[access.users]", '"main" = "ab"']
            self.assertEqual(server._ensure_web_limits(list(no_web)), no_web)

    def test_write_telemt_users_adds_limits_to_old_config(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
            body = ['[general]', 'use_middle_proxy = true', '', '[access.users]', 'main = "aa"', '', '[network]', '',
                    '[web]', 'enabled = true', '', '[[web.vhosts]]', 'host = "example.test"', '',
                    '[[web.vhosts.profiles]]', 'user = "main"', 'secret_mode = "dd"']
            server.TELEMT_CONFIG.write_text("\n".join(body) + "\n", encoding="utf-8")
            server.write_telemt_users({"main": "aa", "fresh": "cc"})
            text = server.TELEMT_CONFIG.read_text(encoding="utf-8")
            self.assertIn("[web.limits]", text)
            self.assertLess(text.index("[web.limits]"), text.index("[[web.vhosts]]"))
            self.assertEqual(text.count("[web.limits]"), 1)

class WebProxyTests(unittest.TestCase):
    """WEB-профили пересобираются из [access.users] в той же записи, что и ключи.

    Профиль, ссылающийся на удалённого пользователя, делает конфиг telemt
    невалидным — а панель после правки ключей перезапускает telemt.
    """

    def _cfg(self, server, web: bool) -> None:
        server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        body = ['[general]', 'use_middle_proxy = true', '', '[access.users]', 'main = "aa"', 'old = "bb"', '', '[network]']
        if web:
            body += ['', '[web]', 'enabled = true', '', '[[web.vhosts]]', 'host = "example.test"',
                     '', '[web.vhosts.decoy]', 'mode = "http_upstream"',
                     '', '[[web.vhosts.profiles]]', 'user = "main"', 'secret_mode = "dd"',
                     '', '[[web.vhosts.profiles]]', 'user = "old"', 'secret_mode = "dd"']
        server.TELEMT_CONFIG.write_text("\n".join(body) + "\n", encoding="utf-8")

    def test_write_telemt_users_keeps_web_profiles_in_sync(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            self._cfg(server, web=True)
            server.write_telemt_users({"main": "aa", "fresh": "cc"})
            text = server.TELEMT_CONFIG.read_text(encoding="utf-8")
            profiles = re.findall(r'\[\[web\.vhosts\.profiles\]\]\nuser = "([^"]+)"', text)
            self.assertEqual(profiles, ["main", "fresh"])          # удалённый old исчез, новый fresh появился
            self.assertEqual(text.count("[[web.vhosts]]"), 1)      # сама vhost не тронута
            self.assertIn('[network]', text)
            # профили стоят ПОСЛЕ vhost: иначе TOML отнёс бы их не к той таблице
            self.assertLess(text.index("[[web.vhosts]]"), text.index("[[web.vhosts.profiles]]"))

    def test_write_telemt_users_without_web_adds_no_profiles(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            self._cfg(server, web=False)
            server.write_telemt_users({"main": "aa"})
            self.assertNotIn("[[web.vhosts.profiles]]", server.TELEMT_CONFIG.read_text(encoding="utf-8"))

    def test_web_link_only_when_enabled_in_pro(self):
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))
            # ссылка требует не только флаг, но и WEB-listener в конфиге ядра
            self._cfg(server, web=True)
            server.TELEMT_CONFIG.write_text(server.TELEMT_CONFIG.read_text(encoding="utf-8")
                                            + '\n[[server.listeners]]\nip = "127.0.0.1"\nport = 18080\ntransport = "web"\n', encoding="utf-8")
            on = {"mode": "pro", "domain": "example.test", "web_enabled": "true"}
            self.assertEqual(server.web_link("ab" * 16, on), "tg://webproxy?server=example.test&secret=dd" + "ab" * 16)
            self.assertEqual(server.web_link("ab" * 16, dict(on, web_enabled="false")), "")
            self.assertEqual(server.web_link("ab" * 16, dict(on, mode="lite")), "")
            self.assertEqual(server.web_link("", on), "")
            # флаг есть, а в конфиге ядра WEB нет (ядро без поддержки) — ссылки быть не должно
            self._cfg(server, web=False)
            self.assertEqual(server.web_link("ab" * 16, on), "")


class WebHostTests(unittest.TestCase):
    """Отдельное имя WEB: панель задаёт его через install.sh --action=web-host."""

    def test_host_input_rejects_obvious_garbage(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            norm = server.web_host_normalize
            self.assertEqual(norm(" WWW.Example.COM. "), "www.example.com")
            self.assertEqual(norm("web.xn--p1ai"), "web.xn--p1ai")
            for bad in ("", "www example.com", "example", "-a.example.com", "a..example.com",
                        "www.example.com;reboot", "a" * 250 + ".com", "www.пример.рф"):
                self.assertEqual(norm(bad), "", bad)

    def test_web_cli_passes_host_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            calls = []

            def fake_run(cmd, timeout=8):
                calls.append((cmd, timeout))
                return 0, '{"status":"ok","message":"set","web_host":"www.example.com"}\n', ""

            server.run = fake_run
            data, error = server.web_cli("web-host", timeout=server.WEB_HOST_TIMEOUT, host="www.example.com")
            self.assertEqual((data.get("status"), error), ("ok", ""))
            cmd, timeout = calls[0]
            self.assertIn("--action=web-host", cmd)
            self.assertIn("--host=www.example.com", cmd)
            self.assertFalse(any(c.startswith("--carrier=") for c in cmd))
            # certbot --expand идёт до двух минут — таймаут с запасом
            self.assertGreaterEqual(timeout, 150)

    def test_post_web_routes_host_with_long_timeout(self):
        source = SERVER_PATH.read_text(encoding="utf-8")
        body = re.search(r'if path == "/api/web":\n\s+act = .*?return\n\n', source, flags=re.S)
        self.assertIsNotNone(body)
        text = body.group(0)
        self.assertIn('"host": "web-host"', text)
        self.assertIn("web_host_normalize(", text)
        self.assertIn("WEB_HOST_TIMEOUT if act == \"host\"", text)

    def test_ip_like_name_rejected_and_timeout_covers_worst_case(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            self.assertEqual(server.web_host_normalize("1.2.3.45"), "")
            self.assertEqual(server.web_host_normalize("web.3com.io"), "web.3com.io")
            self.assertGreaterEqual(server.WEB_HOST_TIMEOUT, 420)

    def test_vhost_host_is_exact_key_and_cached(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
            server.TELEMT_CONFIG.write_text(
                '[[server.listeners]]\ntransport = "web"\n\n[[web.vhosts]]\nhosts_extra = "bad"\n'
                'hostname = "bad2"\nhost = "www.example.com" # WEB\n', encoding="utf-8")
            self.assertEqual(server.web_vhost_host(), "www.example.com")
            self.assertTrue(server.web_configured_in_core())
            self.assertEqual(server._web_vhost_host_in('[[web.vhosts]]\nhost = www.example.com # c\n'), "www.example.com")
            # список ключей не перечитывает файл на каждый ключ
            reads = []
            orig = type(server.TELEMT_CONFIG).read_text

            def counting(path_self, *a, **kw):
                reads.append(1)
                return orig(path_self, *a, **kw)

            from unittest import mock
            with mock.patch.object(type(server.TELEMT_CONFIG), "read_text", counting):
                cfg = {"mode": "pro", "domain": "example.com", "web_enabled": "true"}
                links = [server.web_link("ab" * 16, cfg) for _ in range(50)]
            self.assertEqual(reads, [])
            self.assertTrue(all(l.startswith("tg://webproxy?server=www.example.com&") for l in links))
            # файл сменился — разбор заново
            server.TELEMT_CONFIG.write_text('[[web.vhosts]]\nhost = "w2.example.com"\n', encoding="utf-8")
            self.assertEqual(server.web_vhost_host(), "w2.example.com")
            self.assertFalse(server.web_configured_in_core())

    def test_post_web_single_flight_and_transport_code(self):
        source = SERVER_PATH.read_text(encoding="utf-8")
        body = re.search(r'if path == "/api/web":\n\s+act = .*?return\n\n', source, flags=re.S).group(0)
        self.assertIn("_WEB_ACTION_LOCK.acquire(blocking=False)", body)
        self.assertIn('{"code": "busy"}', body)
        self.assertIn('{"code": "transport"}', body)

    def test_host_must_be_subdomain(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = load_server(Path(tmp))
            sub = server.web_host_is_sub
            self.assertTrue(sub("www.example.com", "example.com"))
            self.assertTrue(sub("www.example.com", "Example.COM."))
            self.assertFalse(sub("example.com", "example.com"))
            self.assertFalse(sub("wwwexample.com", "example.com"))
            self.assertFalse(sub("www.other.com", "example.com"))
            self.assertTrue(sub("www.other.com", ""))
        source = SERVER_PATH.read_text(encoding="utf-8")
        body = re.search(r'if path == "/api/web":\n\s+act = .*?return\n\n', source, flags=re.S).group(0)
        # проверка до вызова install.sh
        self.assertLess(body.index('"web_host_not_sub"'), body.index("web_cli("))

    def test_dns_marks_and_plaques_in_panel(self):
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        for key in ("webHostNotSub", "webDomainExample", "dnsMissingOne", "dnsMissingMany", "edgeDnsLegend"):
            self.assertEqual(len(re.findall(r"\n    %s: " % key, app_js)), 2, key)
        edge = app_js[app_js.index("function renderEdgeIps("):app_js.index("function renderPort443(")]
        # без dns.checked ничего не утверждаем; dns_web = null — без отметки WEB
        self.assertIn("const dnsChecked = dns.checked === true;", edge)
        self.assertIn('dnsChecked && typeof e.dns_web === "boolean"', edge)
        self.assertIn("dns.domain_missing", edge)
        self.assertIn("dns.web_missing", edge)
        self.assertIn("dnsIpList(d.dns_web_missing)", app_js)
        self.assertIn("dnsIpList(data && data.dns_missing)", app_js)
        # отказ «не поддомен» — до запроса к серверу и переведённым текстом
        action = app_js[app_js.index("async function webAction("):app_js.index("function webHostIsSub(")]
        self.assertLess(action.index("webHostIsSub(body.host)"), action.index('api("/api/web"'))
        self.assertIn('code === "web_host_not_sub" ? webHostNotSubText()', action)

    def test_web_card_shows_name_legacy_and_blockers_in_both_languages(self):
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        for key in ("webBlock_need_web_host", "webBlock_need_no_shared443", "webHostLabel",
                    "webHostSet", "webHostBad", "webLegacyWarn", "webHostApplying",
                    "webHostLegacyHint", "webResultUnknown", "webBusy"):
            self.assertEqual(len(re.findall(r"\n    %s: " % key, app_js)), 2, key)
        self.assertIn("d.legacy === true", app_js)
        self.assertIn("data-web-host", app_js)
        self.assertIn('data-web="host"', app_js)
        # код отказа install.sh доезжает до экрана, а не теряется в api()
        self.assertIn("err.code = String(data.data.code)", app_js)
        self.assertIn('needHost = code === "need_web_host"', app_js)
        # поле имени не показываем там, где имя бесполезно
        self.assertIn('const WEB_HOST_BLOCKERS = ["need_pro", "need_cert", "need_core", "need_addr", "need_no_shared443"];', app_js)
        # после успеха поле перестаёт держать набранный текст
        self.assertIn("delete inp.dataset.dirty", app_js)
        self.assertIn("(?![0-9]+$)", app_js)
        self.assertIn('transport: "webResultUnknown"', app_js)
        self.assertIn('timeout: act === "host" ? WEB_HOST_CLIENT_TIMEOUT_MS', app_js)


class TelemtHotReloadTests(unittest.TestCase):
    """Правка ключей применяется перезагрузкой конфига (SIGHUP + API ядра), рестарт — запасной путь."""

    def _server(self, raw, version="3.4.18", status="ready", apply_on_hup=True, api_up=True):
        import signal
        import time
        from unittest import mock

        server = load_server(Path(raw))
        server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        server.TELEMT_CONFIG.write_text("[access.users]\n", encoding="utf-8")
        server.TELEMT_RELOAD_TIMEOUT = 1.5
        server.TELEMT_RELOAD_POLL = 0.02
        server.TELEMT_RELOAD_SETTLE = 0.05
        now = int(time.time())
        state = {"started": now - 100, "count": 5, "last": now - 50, "in_runtime": False,
                 "kills": [], "runs": [], "restarts": 0}

        def fake_run(cmd, timeout=8):
            state["runs"].append(cmd)
            if cmd[:2] == ["systemctl", "is-active"]:
                return 0, "active\n", ""
            if cmd[:2] == ["systemctl", "show"]:
                return 0, "4242\n", ""
            return 0, "", ""

        def fake_api(path, http_errors=False):
            if not api_up:
                return None
            if path == "/v1/system/info":
                return {"ok": True, "data": {
                    "version": version, "process_started_at_epoch_secs": state["started"],
                    "config_reload_count": state["count"], "last_config_reload_epoch_secs": state["last"]}}
            if path == "/v1/runtime/initialization":
                return {"ok": True, "data": {"status": status, "ready_at_epoch_secs": now - 10}}
            if path.startswith("/v1/users/"):
                return {"ok": True, "data": {"in_runtime": state["in_runtime"]}}
            return None

        def fake_kill(pid, sig):
            state["kills"].append((pid, sig))
            if apply_on_hup:
                state["count"] += 1
                state["last"] = int(time.time())
                state["in_runtime"] = True

        def fake_restart(name):
            state["restarts"] += 1
            return True

        server.run = fake_run
        server.telemt_api = fake_api
        server.request_service_restart = fake_restart
        patcher = mock.patch.object(server.os, "kill", fake_kill)
        patcher.start()
        self.addCleanup(patcher.stop)
        state["sighup"] = signal.SIGHUP
        return server, state

    def test_new_key_applied_by_sighup_without_restart(self):
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw)
            self.assertTrue(server.telemt_hot_reload(False, ["bob"]))
            self.assertEqual(state["kills"], [(4242, state["sighup"])])
            self.assertFalse(any("restart" in cmd for cmd in state["runs"]))

    def test_revoke_hot_only_on_cores_that_cut_live_sessions(self):
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw, version="3.5.5")
            self.assertFalse(server.telemt_hot_reload(True, []))
            self.assertEqual(state["kills"], [])
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw, version="3.5.14")
            self.assertTrue(server.telemt_hot_reload(True, []))

    def test_silent_api_or_starting_core_means_restart_without_sighup(self):
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw, api_up=False)
            self.assertFalse(server.telemt_hot_reload(False, []))
            self.assertEqual(state["kills"], [])
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw, status="initializing")
            self.assertFalse(server.telemt_hot_reload(False, []))
            self.assertEqual(state["kills"], [])

    def test_unconfirmed_reload_falls_back_to_restart(self):
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw, apply_on_hup=False)
            self.assertTrue(server.request_telemt_apply("add", ["bob"]))
            for _ in range(300):
                if not server._TELEMT_APPLY_RUNNING:
                    break
                time.sleep(0.01)
            self.assertEqual(len(state["kills"]), 1)
            self.assertEqual(state["restarts"], 1)

    def test_confirmed_reload_does_not_restart(self):
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw)
            self.assertTrue(server.request_telemt_apply("add", ["bob"]))
            self.assertTrue(server.request_telemt_apply("limit"))
            for _ in range(300):
                if not server._TELEMT_APPLY_RUNNING:
                    break
                time.sleep(0.01)
            self.assertEqual(state["restarts"], 0)
            self.assertGreaterEqual(len(state["kills"]), 1)

    def test_added_web_limits_require_restart(self):
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw)
            server.TELEMT_CONFIG.write_text(
                "[access.users]\nmain = \"aa\"\n\n[web]\ncarrier = \"https\"\n\n[[web.vhosts]]\nhost = \"x\"\n",
                encoding="utf-8")
            server.write_telemt_users({"main": "aa"})
            self.assertTrue(server._TELEMT_RESTART_REQUIRED)
            self.assertFalse(server.telemt_hot_reload(False, []))
            self.assertEqual(state["kills"], [])

    def test_user_endpoints_use_hot_apply(self):
        source = SERVER_PATH.read_text(encoding="utf-8")
        handlers = source[source.index('if path == "/api/users":'):source.index("def send_static(")]
        self.assertNotIn('request_service_restart("telemt")', handlers)
        self.assertIn('request_telemt_apply("add", [name], before=mark)', handlers)
        self.assertIn('request_telemt_apply("revoke", before=mark)', handlers)
        self.assertIn('request_telemt_apply("limit", before=mark)', handlers)
        # снимок счётчика перезагрузок — до записи, в каждом обработчике ключей
        self.assertEqual(handlers.count("mark = telemt_reload_mark()"), 4)

    def test_core_404_means_key_is_gone(self):
        import io
        import urllib.error
        from unittest import mock
        with tempfile.TemporaryDirectory() as raw:
            server = load_server(Path(raw))

            def answer(body, code):
                def fake_urlopen(url, timeout=0):
                    raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(body))
                return fake_urlopen

            not_found = b'{"ok":false,"error":{"code":"not_found","message":"User not found"}}'
            with mock.patch.object(server.urllib.request, "urlopen", answer(not_found, 404)):
                self.assertIsNone(server.telemt_api("/v1/users/bob"))   # прежние вызовы не задеты
                self.assertTrue(server._telemt_users_in_runtime(["bob"]))
            with mock.patch.object(server.urllib.request, "urlopen", answer(b"not json", 404)):
                self.assertTrue(server._telemt_users_in_runtime(["bob"]))
            # 401/5xx и ошибки разбора — не «ключа нет», а «не подтверждено»
            for body, code in ((b'{"ok":false,"error":{"code":"unauthorized"}}', 401),
                               (b'{"ok":false,"error":{"code":"internal_error"}}', 500),
                               (b"oops", 503)):
                with mock.patch.object(server.urllib.request, "urlopen", answer(body, code)):
                    self.assertFalse(server._telemt_users_in_runtime(["bob"]), code)

    def test_mark_before_write_confirms_by_counter(self):
        import time
        with tempfile.TemporaryDirectory() as raw:
            server, state = self._server(raw, version="3.5.14", apply_on_hup=False)
            state["last"] = int(time.time()) + 1        # секундная метка «после записи»
            mark = {"process_started_at_epoch_secs": state["started"], "config_reload_count": state["count"]}
            self.assertTrue(server.telemt_hot_reload(True, []))          # по-старому: подтверждено
            self.assertFalse(server.telemt_hot_reload(True, [], mark))   # со снимком: счётчик не вырос
            state["count"] += 1
            kills = len(state["kills"])
            self.assertTrue(server.telemt_hot_reload(True, [], mark))
            self.assertEqual(len(state["kills"]), kills)                 # без SIGHUP

    def test_no_sighup_when_core_restarted_during_pid_read(self):
        import time
        for names, expect in (([], True), (["bob"], False)):
            with tempfile.TemporaryDirectory() as raw:
                server, state = self._server(raw)
                inner = server.run

                def run_restarting(cmd, timeout=8, _inner=inner, _state=state):
                    if cmd[:2] == ["systemctl", "show"]:
                        _state["started"] = int(time.time()) + 5   # ядро перезапустили в окне
                    return _inner(cmd, timeout=timeout)

                server.run = run_restarting
                self.assertEqual(server.telemt_hot_reload(False, names), expect)
                self.assertEqual(state["kills"], [])


class UsersShHotReloadTests(unittest.TestCase):
    """lib/users.sh: SIGHUP + подтверждение через API ядра; curl/systemctl/kill подменены."""

    def _run(self, call, version="3.4.18", apply_on_hup=True, api_up=True):
        with tempfile.TemporaryDirectory() as raw:
            d = Path(raw)
            (d / "config.toml").write_text("[access.users]\n", encoding="utf-8")
            script = "\n".join([
                f"D={shlex.quote(str(d))}",
                f"VER={shlex.quote(version)}",
                f"APPLY={'1' if apply_on_hup else '0'}",
                f"API={'1' if api_up else '0'}",
                'TELEMT_SERVICE=telemt; TELEMT_CONFIG="$D/config.toml"',
                "export GOTELEGRAM_TELEMT_RELOAD_TIMEOUT=2",
                f"source {shlex.quote(str(ROOT / 'lib' / 'users.sh'))}",
                'NOW=$(date +%s)',
                'systemctl() { case "$1" in is-active) return 0 ;; show) echo 4242 ;; esac; }',
                'kill() { echo "$*" >> "$D/kills"; [ "$APPLY" = 1 ] && : > "$D/hup"; return 0; }',
                'restart_telemt() { echo restarted >> "$D/restarts"; return 0; }',
                'curl() {',
                '  local url="${@: -1}"; [ "$API" = 1 ] || return 7',
                '  local cnt=5 last=$((NOW-50)) rt=false',
                '  [ -f "$D/hup" ] && { cnt=6; last=$(date +%s); rt=true; }',
                '  case "$url" in',
                '    */v1/system/info) echo "{\\"ok\\":true,\\"data\\":{\\"version\\":\\"$VER\\",\\"process_started_at_epoch_secs\\":$((NOW-100)),\\"config_reload_count\\":$cnt,\\"last_config_reload_epoch_secs\\":$last}}" ;;',
                '    */v1/runtime/initialization) echo "{\\"ok\\":true,\\"data\\":{\\"status\\":\\"ready\\",\\"ready_at_epoch_secs\\":$((NOW-10))}}" ;;',
                '    */v1/users/*) echo "{\\"ok\\":true,\\"data\\":{\\"in_runtime\\":$rt}}" ;;',
                '  esac',
                '}',
                f"{call}; rc=$?",
                'echo "rc=$rc kills=$(wc -l < "$D/kills" 2>/dev/null | tr -d " " || echo 0) restarts=$(cat "$D/restarts" 2>/dev/null | wc -l | tr -d " ")"',
            ])
            result = subprocess.run(["bash", "-c", script], cwd=ROOT, text=True,
                                    capture_output=True, check=False, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip().splitlines()[-1]

    def test_new_key_applied_without_restart(self):
        out = self._run("telemt_apply_user_change add bob")
        self.assertTrue(out.startswith("rc=0 kills=1 "), out)
        self.assertTrue(out.endswith("restarts=0"), out)

    def test_revoke_on_old_core_restarts_without_sighup(self):
        out = self._run("telemt_apply_user_change revoke", version="3.4.18")
        self.assertIn("rc=0", out)
        self.assertTrue(out.endswith("restarts=1"), out)
        self.assertNotIn("kills=1", out)

    def test_revoke_on_new_core_is_hot(self):
        out = self._run("telemt_hot_reload revoke", version="3.5.14")
        self.assertTrue(out.startswith("rc=0 kills=1"), out)

    def test_unconfirmed_or_silent_api_falls_back(self):
        out = self._run("telemt_apply_user_change limit", apply_on_hup=False)
        self.assertTrue(out.startswith("rc=0 kills=1"), out)
        self.assertTrue(out.endswith("restarts=1"), out)
        out = self._run("telemt_hot_reload add bob", api_up=False)
        self.assertTrue(out.startswith("rc=1"), out)
        self.assertNotIn("kills=1", out)

    def test_callers_use_hot_apply(self):
        source = (ROOT / "lib" / "users.sh").read_text(encoding="utf-8")
        # Every silent restart_telemt call must be gated behind web_limits_added = 1
        # (both _users_commit and atomic _users_delete_locked).
        gated_restarts = re.findall(
            r'if \[ "\$web_limits_added" = 1 \]; then\s+restart_telemt >/dev/null',
            source,
        )
        self.assertGreaterEqual(len(gated_restarts), 1)
        self.assertEqual(source.count("restart_telemt >/dev/null"), len(gated_restarts))
        self.assertIn("web_limits_added=1", source)
        self.assertIn('_users_commit "$block" add "$name"', source)
        self.assertTrue(
            '_users_commit "$block" revoke' in source or "telemt_apply_user_change revoke" in source
        )
        self.assertIn("telemt_apply_user_change limit", source)


def _signed_init_data(bot_token: str, user_id: int, auth_date: int | None = None) -> str:
    import hashlib
    import hmac
    import urllib.parse

    data = {
        "auth_date": str(int(auth_date if auth_date is not None else time.time())),
        "user": json.dumps({"id": user_id, "username": "admin"}, separators=(",", ":")),
    }
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    data["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urllib.parse.urlencode(data)


class Wave1AdminWebTests(unittest.TestCase):
    """Comprehensive Wave 1 regression tests for W1-WEB-01..W1-WEB-19."""

    def _start_http(self, server):
        import threading

        srv_cls = getattr(server, "AdminHTTPServer", server.ThreadingHTTPServer)
        httpd = srv_cls(("127.0.0.1", 0), server.AdminHandler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return f"http://127.0.0.1:{port}"

    def _http_req(self, base: str, path: str, method: str = "GET",
                  headers: dict | None = None, body: dict | None = None):
        import urllib.error
        import urllib.request

        hdrs = dict(headers or {})
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(base + path, data=raw, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as exc:
            data = exc.read()
            hdr = dict(exc.headers.items())
            exc.close()
            return exc.code, hdr, data

    def test_miniapp_session_and_qr_without_cookies(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_BOT_DIR"] = str(tmpdir / "bot")
            os.environ["GOTELEGRAM_CONFIG"] = str(tmpdir / "gotelegram" / "config.json")
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "0"
            try:
                server = load_server(tmpdir)
                server.BOT_DIR.mkdir(parents=True, exist_ok=True)
                bot_token = "123456:TEST_TOKEN_SECRET"
                (server.BOT_DIR / ".env").write_text(
                    f"BOT_TOKEN={bot_token}\nALLOWED_IDS=42\n", encoding="utf-8"
                )
                server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.TELEMT_CONFIG.write_text(
                    '[access.users]\n"main" = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n',
                    encoding="utf-8",
                )
                server.GOTELEGRAM_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.GOTELEGRAM_CONFIG.write_text(
                    json.dumps({"mode": "pro", "domain": "example.test", "port": 443}),
                    encoding="utf-8",
                )
                server.run_bytes = lambda cmd, timeout=8: (0, b"\x89PNG\r\n\x1a\nFAKE", "")
                base = self._start_http(server)
                init_data = _signed_init_data(bot_token, 42)

                # W1-WEB-01: /api/session returns ok with X-Telegram-Init-Data even with zero cookies
                code, hdrs, body = self._http_req(
                    base, "/api/session",
                    headers={"X-GoTelegram-Admin": "1", "X-Telegram-Init-Data": init_data},
                )
                self.assertEqual(code, 200)
                parsed = json.loads(body.decode("utf-8"))
                self.assertEqual(parsed["data"]["state"], "ok")
                self.assertEqual(parsed["data"]["seconds"], server.SESSION_TTL)
                self.assertIn("img-src 'self' data: blob:", hdrs.get("Content-Security-Policy", ""))

                # QR works via auth header without cookies
                code, hdrs, png = self._http_req(
                    base, "/api/users/main/qr",
                    headers={"X-GoTelegram-Admin": "1", "X-Telegram-Init-Data": init_data},
                )
                self.assertEqual(code, 200)
                self.assertEqual(hdrs.get("Content-Type"), "image/png")
                self.assertTrue(png.startswith(b"\x89PNG"))

                # POST /api/auth/verify uses SameSite=None; Secure for public iframe/Mini App, Strict for normal browser
                captured = {"code": ""}
                server._telegram_send = lambda cid, txt, html_mode=False: (
                    captured.__setitem__("code", re.search(r"(\d{6})", txt).group(1)) or (True, "")
                )
                c1, _, _ = self._http_req(
                    base, "/api/auth/request", method="POST",
                    headers={"X-GoTelegram-Admin": "1", "X-Forwarded-Host": "example.test"},
                    body={},
                )
                self.assertEqual(c1, 200)
                c2, h2, _ = self._http_req(
                    base, "/api/auth/verify", method="POST",
                    headers={
                        "X-GoTelegram-Admin": "1",
                        "X-Forwarded-Host": "example.test",
                        "Sec-Fetch-Dest": "iframe",
                    },
                    body={"code": captured["code"]},
                )
                self.assertEqual(c2, 200)
                self.assertIn("SameSite=None", h2.get("Set-Cookie", ""))
                self.assertIn("Secure", h2.get("Set-Cookie", ""))
                self.assertEqual(h2.get("Cache-Control"), "no-store")
            finally:
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)
                os.environ.pop("GOTELEGRAM_CONFIG", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)

    def test_safe_localstorage_in_index_and_app_js(self):
        index = (ROOT / "admin-web" / "static" / "index.html").read_text(encoding="utf-8")
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('try { stored = localStorage.getItem("gotelegram-theme")', index)
        self.assertIn("function safeStorageGet(", app_js)
        self.assertIn("function safeStorageSet(", app_js)
        # No raw localStorage.getItem / setItem outside safeStorageGet/safeStorageSet
        outside = app_js[app_js.index("const TOKEN_STORAGE_KEY"):]
        self.assertNotIn("localStorage.getItem(", outside)
        self.assertNotIn("localStorage.setItem(", outside)
        # Mini App auth header in pollSession & fetch-based blob QR with revoke cleanup
        poll_fn = app_js[app_js.index("async function pollSession("):app_js.index("function handleAuthState(")]
        self.assertIn("X-Telegram-Init-Data", poll_fn)
        qr_fn = app_js[app_js.index("async function showUserQr("):app_js.index("let _logsReqId")]
        self.assertIn("URL.createObjectURL(", qr_fn)
        self.assertIn("X-Telegram-Init-Data", qr_fn)
        self.assertIn("URL.revokeObjectURL(", app_js)

    def test_mekofix_v4_active_matches_running_and_v1_profile_default(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            v4_root = tmpdir / "v4"
            (v4_root / "etc").mkdir(parents=True)
            (v4_root / "etc" / "state.conf").write_text("V4_MODULE_VERSION='1.0'\nV4_IOS='split'\n", encoding="utf-8")
            os.environ["V4_ROOT"] = str(v4_root)
            try:
                server = load_server(tmpdir)
                server.service_status = lambda name, snapshot=None: "running"
                summary = server.mekofix_status_summary({"mekofix": "v4"})
                self.assertTrue(summary["v4_active"])
                self.assertFalse(summary["v4_installed"])
                self.assertEqual(summary["v4_service"], "running")
                self.assertEqual(summary["v4_profile"], "v1")

                (v4_root / "bin").mkdir(parents=True, exist_ok=True)
                v4_bin = v4_root / "bin" / "nfqws2"
                v4_bin.write_text("#!/bin/sh\n", encoding="utf-8")
                (v4_root / "etc" / "mtproto.conf").write_text("--qnum=201\n", encoding="utf-8")
                (v4_root / "etc" / "state.conf").write_text("V4_MODULE_VERSION='2.0'\n", encoding="utf-8")
                # Non-executable binary or missing mtproto.lua must report v4_installed=False
                self.assertFalse(server.mekofix_status_summary({"mekofix": "v4"})["v4_installed"])
                v4_bin.chmod(0o755)
                self.assertFalse(server.mekofix_status_summary({"mekofix": "v4"})["v4_installed"])
                (v4_root / "lua").mkdir(parents=True, exist_ok=True)
                (v4_root / "lua" / "mtproto.lua").write_text("function paws() end\n", encoding="utf-8")
                summary2 = server.mekofix_status_summary({"mekofix": "v4"})
                self.assertEqual(summary2["v4_profile"], "v3")
                self.assertTrue(summary2["v4_installed"])

                server.service_status = lambda name, snapshot=None: "failed"
                summary3 = server.mekofix_status_summary({"mekofix": "v4"})
                self.assertFalse(summary3["v4_active"])
                self.assertEqual(summary3["v4_service"], "failed")
                self.assertTrue(summary3["v4_installed"])

                # Verify protectionSummaryText in app.js renders failed / starting / not installed / stopped / running honestly
                app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
                fn_src = app_js[app_js.index("function protectionSummaryText("):app_js.index("function renderConfig(")]
                node_script = (
                    "const state = { lang: 'ru' };\n"
                    + fn_src + "\n"
                    + "const assert = require('assert');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: true, v4_installed: true, v4_service: 'running', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'failed', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (ошибка)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'activating', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (запуск...)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'reloading', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (запуск...)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: false, v4_service: 'inactive', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (не установлен)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'inactive', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (остановлен)');\n"
                    + "state.lang = 'en';\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'failed', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (failed)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'activating', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (starting...)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: false, v4_service: 'inactive', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (not installed)');\n"
                    + "assert.strictEqual(protectionSummaryText({ mekofix: { configured: 'v4', v4_active: false, v4_installed: true, v4_service: 'inactive', v4_profile: 'v3', v4_ios: 'split' } }), 'MEKO V4 (zapret2 · v3 · iOS:split) (stopped)');\n"
                    + "console.log('V4_SUMMARY_JS_OK');\n"
                )
                nres = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, timeout=10, check=True)
                self.assertIn("V4_SUMMARY_JS_OK", nres.stdout)
            finally:
                os.environ.pop("V4_ROOT", None)

    def test_tfa_verify_is_strictly_per_bucket(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_BOT_DIR"] = str(tmpdir / "bot")
            try:
                server = load_server(tmpdir)
                server.BOT_DIR.mkdir(parents=True, exist_ok=True)
                (server.BOT_DIR / ".env").write_text("BOT_TOKEN=tok\nALLOWED_IDS=1\n", encoding="utf-8")
                codes = []
                server._telegram_send = lambda cid, txt, html_mode=False: (
                    codes.append(re.search(r"(\d{6})", txt).group(1)) or (True, "")
                )

                ok1, _ = server.tfa_request("127.0.0.1", public=False, renew=True)
                ok2, _ = server.tfa_request("127.0.0.1", public=True, renew=False)
                self.assertTrue(ok1 and ok2)
                renew_code, public_code = codes[0], codes[1]

                # Cross-bucket verification must fail and must NOT burn attempts on the other bucket
                ok_cross, _ = server.tfa_verify(public_code, server.TFA_BUCKET_RENEW)
                self.assertFalse(ok_cross)
                self.assertEqual(server._TFA_CODES[server.TFA_BUCKET_PUBLIC]["attempts"], 0)

                # Exhausting public bucket must NOT lock out renew bucket
                for _ in range(server.TFA_MAX_ATTEMPTS):
                    server.tfa_verify("999999", server.TFA_BUCKET_PUBLIC)
                self.assertNotIn(server.TFA_BUCKET_PUBLIC, server._TFA_CODES)
                self.assertIn(server.TFA_BUCKET_RENEW, server._TFA_CODES)

                ok_renew, _ = server.tfa_verify(renew_code, server.TFA_BUCKET_RENEW)
                self.assertTrue(ok_renew)
            finally:
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)

    def test_launch_restore_backup_uses_systemd_run_trap_and_lock_env(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_USER_LOCK"] = str(tmpdir / "run" / "admin-users.lock")
            os.environ["GOTELEGRAM_BACKUP_RESTORE_LOG"] = str(tmpdir / "restore.log")
            try:
                server = load_server(tmpdir)
                server.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
                archive = server.BACKUP_DIR / "gotelegram_backup_20260425_120000.tar.gz.enc"
                archive.write_text("enc", encoding="utf-8")

                calls = []
                server.run = lambda cmd, timeout=8: (calls.append(cmd) or (0, "", ""))
                with mock.patch.object(server.shutil, "which", return_value="/usr/bin/systemd-run"):
                    res = server.launch_restore_backup(archive.name, password="top-secret-password")
                self.assertTrue(res["started"])
                self.assertEqual(len(calls), 1)
                cmd = calls[0]
                self.assertEqual(cmd[0], "/usr/bin/systemd-run")
                self.assertIn("--collect", cmd)
                self.assertTrue(any(c.startswith("--unit=gotelegram-restore-") for c in cmd))
                shell_cmd = cmd[-1]
                self.assertNotIn("top-secret-password", shell_cmd)
                self.assertIn("trap 'rm -f -- ", shell_cmd)
                self.assertIn("export GT_CONFIG_LOCK_HELD=1", shell_cmd)
                self.assertIn("/opt/gotelegram/lib/telemt_config.sh", shell_cmd)
                self.assertIn("/opt/gotelegram/lib/shared443.sh", shell_cmd)
                self.assertIn("mkdir -p ", shell_cmd)
                self.assertLess(shell_cmd.index("rm -f -- "), shell_cmd.index("restore_backup "))

                # Fallback to Popen when systemd-run is absent
                popen_calls = []
                with mock.patch.object(server.shutil, "which", return_value=None), \
                     mock.patch.object(server.subprocess, "Popen", side_effect=lambda *a, **kw: popen_calls.append((a, kw))):
                    res2 = server.launch_restore_backup(archive.name, password="pw2")
                self.assertTrue(res2["started"])
                self.assertEqual(len(popen_calls), 1)
                self.assertTrue(popen_calls[0][1].get("start_new_session"))
            finally:
                os.environ.pop("GOTELEGRAM_USER_LOCK", None)
                os.environ.pop("GOTELEGRAM_BACKUP_RESTORE_LOG", None)

    def test_canonical_config_lock_and_atomic_write_language(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ.pop("GOTELEGRAM_CONFIG_LOCK", None)
            os.environ.pop("GOTELEGRAM_USER_LOCK", None)
            server_default = load_server(tmpdir)
            self.assertEqual(server_default.CONFIG_JSON_LOCK, server_default.USER_LOCK_FILE)
            self.assertEqual(str(server_default.CONFIG_JSON_LOCK), "/run/gotelegram/admin-users.lock")

            lock_path = tmpdir / "run" / "admin-users.lock"
            os.environ["GOTELEGRAM_USER_LOCK"] = str(lock_path)
            os.environ["GOTELEGRAM_CONFIG"] = str(tmpdir / "gotelegram" / "config.json")
            os.environ["GOTELEGRAM_BOT_DIR"] = str(tmpdir / "bot")
            try:
                server = load_server(tmpdir)
                self.assertEqual(server.CONFIG_JSON_LOCK, lock_path)
                # Re-entrant FileLock on same thread must not deadlock
                with server.FileLock(lock_path):
                    with server.FileLock(lock_path):
                        pass

                server.BOT_DIR.mkdir(parents=True, exist_ok=True)
                bot_env = server.BOT_DIR / ".env"
                bot_env.write_text("BOT_TOKEN=abc\nBOT_LANG=en\nALLOWED_IDS=1\n", encoding="utf-8")
                replaces = []
                orig_replace = server.os.replace

                def spy_replace(src, dst):
                    replaces.append((str(src), str(dst)))
                    return orig_replace(src, dst)

                with mock.patch.object(server.os, "replace", side_effect=spy_replace):
                    res = server.write_language("ru")
                self.assertEqual(res, {"language": "ru"})
                self.assertTrue(any(dst == str(bot_env) for _, dst in replaces))
                env_text = bot_env.read_text(encoding="utf-8")
                self.assertIn("BOT_TOKEN=abc", env_text)
                self.assertIn("BOT_LANG=ru", env_text)
                self.assertEqual(bot_env.stat().st_mode & 0o777, 0o600)
                self.assertEqual((server.INSTALL_DIR / ".language").read_text(encoding="utf-8").strip(), "ru")
                self.assertEqual(json.loads(server.GOTELEGRAM_CONFIG.read_text(encoding="utf-8"))["language"], "ru")
            finally:
                os.environ.pop("GOTELEGRAM_USER_LOCK", None)
                os.environ.pop("GOTELEGRAM_CONFIG", None)
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)

    def test_edge_ips_backup_schedule_caching_and_overview_dedup_and_users_circuit_breaker(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_CONFIG"] = str(tmpdir / "gotelegram" / "config.json")
            os.environ["GOTELEGRAM_BACKUP_SCHEDULE"] = str(tmpdir / "gotelegram" / "backup_schedule.json")
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "1"
            try:
                server = load_server(tmpdir)
                server.GOTELEGRAM_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.GOTELEGRAM_CONFIG.write_text(
                    json.dumps({"mode": "pro", "domain": "example.test", "language": "en"}),
                    encoding="utf-8",
                )
                server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.TELEMT_CONFIG.write_text(
                    "[censorship]\nmask_port = 8443\n[access.users]\n"
                    + "\n".join(f'"u{i}" = "{i:032x}"' for i in range(10)) + "\n",
                    encoding="utf-8",
                )

                # 1) edge_ips_status single-IP fast-path + caching
                calls = []

                def fake_run_single(cmd, timeout=8):
                    calls.append(cmd)
                    if cmd[:2] == ["ip", "-4"]:
                        return 0, "2: eth0 inet 203.0.113.10/24 scope global eth0\n", ""
                    if cmd[:2] == ["systemctl", "is-active"]:
                        return 0, "active\n", ""
                    if cmd[:2] == ["systemctl", "is-enabled"]:
                        return 0, "enabled\n", ""
                    if cmd[:2] == ["systemctl", "show"]:
                        return 0, "Mon 2026-05-01 03:20:00 UTC\n", ""
                    if cmd[0] == "ss":
                        return 0, "", ""
                    if cmd[0] == "curl":
                        return 0, "200", ""
                    return 0, "", ""

                server.run = fake_run_single
                server.telemt_api = lambda path, http_errors=False: None

                r1 = server.edge_ips_status()
                r2 = server.edge_ips_status()
                self.assertEqual(r1, {"ips": [], "count": 0})
                self.assertEqual(r2, {"ips": [], "count": 0})
                self.assertEqual(sum(1 for c in calls if c[:2] == ["ip", "-4"]), 1)
                self.assertEqual(sum(1 for c in calls if c[0] == "bash"), 0)

                # 2) backup_schedule_status caching
                calls.clear()
                b1 = server.backup_schedule_status()
                b2 = server.backup_schedule_status()
                self.assertEqual(b1, b2)
                self.assertEqual(sum(1 for c in calls if "gotelegram-backup.timer" in c), 3)

                # 3) overview_payload deduplicates systemctl and ss calls
                calls.clear()
                server.overview_payload()
                telemt_checks = [c for c in calls if c == ["systemctl", "is-active", "telemt"]]
                nginx_checks = [c for c in calls if c == ["systemctl", "is-active", "nginx"]]
                stats_checks = [c for c in calls if c == ["systemctl", "is-active", "gotelegram-stats"]]
                ss_tcp = [c for c in calls if c == ["ss", "-H", "-ltnp"]]
                ss_udp = [c for c in calls if c == ["ss", "-H", "-lunp"]]
                self.assertEqual(len(telemt_checks), 1)
                self.assertEqual(len(nginx_checks), 1)
                self.assertEqual(len(stats_checks), 1)
                self.assertEqual(len(ss_tcp), 1)
                self.assertEqual(len(ss_udp), 1)

                # 4) /api/users circuit breaker short-circuits on first transport error
                api_calls = []
                server._TELEMT_USERS_BATCH_SUPPORTED = None

                def dead_api(path, http_errors=False):
                    api_calls.append(path)
                    return None

                server.telemt_api = dead_api
                base = self._start_http(server)
                code, _, body = self._http_req(base, "/api/users", headers={"X-GoTelegram-Admin": "1"})
                self.assertEqual(code, 200)
                users_list = json.loads(body.decode("utf-8"))["data"]
                self.assertEqual(len(users_list), 10)
                self.assertEqual(len(api_calls), 1)

                # 5) downsample_history caps >1000 rows while preserving delta sums
                big = [{"epoch": 1000 + i * 60, "proxy_bytes": i * 10, "site_bytes": i * 5,
                        "proxy_delta": 10, "site_delta": 5} for i in range(5000)]
                ds = server.downsample_history(big, max_points=1000)
                self.assertLessEqual(len(ds), 1000)
                self.assertEqual(sum(r["proxy_delta"] for r in ds), 50000)
                self.assertEqual(sum(r["site_delta"] for r in ds), 25000)
            finally:
                os.environ.pop("GOTELEGRAM_CONFIG", None)
                os.environ.pop("GOTELEGRAM_BACKUP_SCHEDULE", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)

    def test_login_routes_serve_login_page_and_localize(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_CONFIG"] = str(tmpdir / "gotelegram" / "config.json")
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "0"
            try:
                server = load_server(tmpdir)
                server.GOTELEGRAM_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.GOTELEGRAM_CONFIG.write_text(json.dumps({"language": "en"}), encoding="utf-8")
                base = self._start_http(server)

                for route in ("/login", "/login.html"):
                    code, _, body = self._http_req(base, route)
                    html_text = body.decode("utf-8")
                    self.assertEqual(code, 200)
                    self.assertIn('id="tfa"', html_text)
                    self.assertIn("<title>Sign in</title>", html_text)
                    self.assertNotIn("app-shell", html_text)

                server.GOTELEGRAM_CONFIG.write_text(json.dumps({"language": "ru"}), encoding="utf-8")
                code, _, body = self._http_req(base, "/login")
                self.assertEqual(code, 200)
                self.assertIn("<title>Вход</title>", body.decode("utf-8"))
            finally:
                os.environ.pop("GOTELEGRAM_CONFIG", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)

    def test_sessions_tickets_and_tfa_use_monotonic_clock(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_BOT_DIR"] = str(tmpdir / "bot")
            try:
                server = load_server(tmpdir)
                server.BOT_DIR.mkdir(parents=True, exist_ok=True)
                (server.BOT_DIR / ".env").write_text("BOT_TOKEN=tok\nALLOWED_IDS=1\n", encoding="utf-8")
                captured = {"code": ""}
                server._telegram_send = lambda cid, txt, html_mode=False: (
                    captured.__setitem__("code", re.search(r"(\d{6})", txt).group(1)) or (True, "")
                )

                tok = server.session_create()
                tkt = server.ticket_create()
                ok_req, _ = server.tfa_request("127.0.0.1", public=True)
                self.assertTrue(ok_req)

                # Simulate NTP wall-clock jump +100000s forward: monotonic deadlines must survive
                jumped = time.time() + 100000
                with mock.patch.object(server.time, "time", return_value=jumped):
                    self.assertEqual(server.session_state(tok)[0], "ok")
                    self.assertTrue(server.ticket_redeem(tkt))
                    ok_ver, _ = server.tfa_verify(captured["code"], server.TFA_BUCKET_PUBLIC)
                    self.assertTrue(ok_ver)
            finally:
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)

    def test_client_ip_spoofing_guard_and_html_escape_and_tfa_rollback(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_BOT_DIR"] = str(tmpdir / "bot")
            try:
                server = load_server(tmpdir)
                server.BOT_DIR.mkdir(parents=True, exist_ok=True)
                (server.BOT_DIR / ".env").write_text("BOT_TOKEN=tok\nALLOWED_IDS=1\n", encoding="utf-8")

                # client_ip ignores X-Real-IP unless X-Forwarded-Host is present
                handler = server.AdminHandler.__new__(server.AdminHandler)
                handler.client_address = ("127.0.0.1", 55555)
                handler.headers = {"X-Real-IP": "198.51.100.99"}
                self.assertEqual(handler.client_ip(), "127.0.0.1")
                handler.headers = {"X-Forwarded-Host": "example.test", "X-Real-IP": "198.51.100.99"}
                self.assertEqual(handler.client_ip(), "198.51.100.99")

                # HTML escaping & control-char stripping in Telegram message
                sent_texts = []
                server._telegram_send = lambda cid, txt, html_mode=False: (sent_texts.append(txt) or (True, ""))
                ok, _ = server.tfa_request("<script>\r\nevil</script>", public=False)
                self.assertTrue(ok)
                self.assertIn("&lt;script&gt;", sent_texts[0])
                self.assertNotIn("<script>", sent_texts[0])

                # Failed send rollback must NOT evict a newer valid code & must prune empty _TFA_REQUESTS
                server._TFA_CODES.clear()
                server._TFA_REQUESTS.clear()
                newer_entry = {"hash": "newer", "expires": time.monotonic() + 300, "attempts": 0, "sent_at": -1.0}

                def fail_and_race(cid, txt, html_mode=False):
                    server._TFA_CODES["10.0.0.9"] = newer_entry
                    return False, "timeout"

                server._telegram_send = fail_and_race
                ok_fail, _, status_fail = server._tfa_request("10.0.0.9", public=False)
                self.assertFalse(ok_fail)
                self.assertEqual(status_fail, 503)
                self.assertIs(server._TFA_CODES.get("10.0.0.9"), newer_entry)
                self.assertNotIn("10.0.0.9", server._TFA_REQUESTS)
            finally:
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)

    def test_read_telemt_port_and_port_443_separate_host_web_stream(self):
        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_CONFIG"] = str(tmpdir / "gotelegram" / "config.json")
            try:
                server = load_server(tmpdir)
                server.GOTELEGRAM_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.GOTELEGRAM_CONFIG.write_text(
                    json.dumps({"mode": "pro", "domain": "example.test", "web_host": "www.example.test"}),
                    encoding="utf-8",
                )
                server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.TELEMT_CONFIG.write_text(
                    "\n".join([
                        "[server]",
                        "port = 443",
                        "",
                        "[[server.listeners]]",
                        'ip = "127.0.0.1"',
                        "port = 18080",
                        'transport = "web"',
                        "",
                        "[[server.listeners]]",
                        'ip = "127.0.0.1"',
                        "port = 7443",
                        "proxy_protocol = true",
                        "",
                        "[[web.vhosts]]",
                        'host = "www.example.test"',
                        "",
                    ]),
                    encoding="utf-8",
                )
                self.assertEqual(server.read_telemt_port(), 7443)
                self.assertTrue(server._web_front_in_core())

                def fake_run(cmd, timeout=8):
                    if cmd == ["ss", "-H", "-ltnp"]:
                        return 0, (
                            'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=100,fd=6))\n'
                            'LISTEN 0 128 127.0.0.1:7443 0.0.0.0:* users:(("telemt",pid=200,fd=7))\n'
                            'LISTEN 0 128 127.0.0.1:8445 0.0.0.0:* users:(("nginx",pid=100,fd=8))\n'
                        ), ""
                    if cmd[:2] == ["systemctl", "is-active"]:
                        return 0, "active\n", ""
                    return 0, "", ""

                server.run = fake_run
                p443 = server.port_443_status()
                self.assertEqual(p443["configured_port"], 7443)
                self.assertEqual(p443["listeners"][0]["role"], "edge")
                targets = {r["target"] for r in p443["routes"]}
                self.assertIn("127.0.0.1:7443", targets)
                self.assertIn("127.0.0.1:8445", targets)
            finally:
                os.environ.pop("GOTELEGRAM_CONFIG", None)

    def test_web_profile_lines_foreign_quoted_keys_and_no_double_write_on_delete(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_USER_LOCK"] = str(tmpdir / "run" / "admin-users.lock")
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "1"
            try:
                server = load_server(tmpdir)
                profiles = server._web_profile_lines([
                    '"user with space" = "aa"',
                    '"иван" = "bb"',
                    'plain_user = "cc"',
                ])
                joined = "\n".join(profiles)
                self.assertIn('user = "user with space"', joined)
                self.assertIn('user = "иван"', joined)
                self.assertIn('user = "plain_user"', joined)

                # Strict canonical integer validation in normalize_max_unique_ips
                for bad in (1, "1", "1.5", "01", True, 1.5, -1, "abc"):
                    with self.assertRaises(ValueError, msg=repr(bad)):
                        server.normalize_max_unique_ips(bad)
                self.assertEqual(server.normalize_max_unique_ips(0), 0)
                self.assertEqual(server.normalize_max_unique_ips("2"), 2)

                # Single write to TELEMT_CONFIG on DELETE of active user with IP limit
                server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.TELEMT_CONFIG.write_text(
                    '[access.users]\n"main" = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\n'
                    '"bob" = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"\n\n'
                    '[access.user_max_unique_ips]\n"bob" = 3\n',
                    encoding="utf-8",
                )
                server.DISABLED_USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
                server.DISABLED_USERS_FILE.write_text(
                    json.dumps({"users": {"offuser": "cccccccccccccccccccccccccccccccc"}}),
                    encoding="utf-8",
                )
                server.telemt_api = lambda path, http_errors=False: None
                server.request_telemt_apply = lambda *a, **kw: True
                base = self._start_http(server)

                writes = []
                orig_atomic = server._atomic_write_text

                def count_atomic(path, text, mode=0o600):
                    writes.append(Path(path))
                    return orig_atomic(path, text, mode=mode)

                with mock.patch.object(server, "_atomic_write_text", side_effect=count_atomic):
                    code, _, _ = self._http_req(base, "/api/users/bob", method="DELETE",
                                                headers={"X-GoTelegram-Admin": "1"})
                    self.assertEqual(code, 200)
                    self.assertEqual(writes.count(server.TELEMT_CONFIG), 1)
                    self.assertNotIn(server.DISABLED_USERS_FILE, writes)

                    writes.clear()
                    code2, _, _ = self._http_req(base, "/api/users/offuser", method="DELETE",
                                                 headers={"X-GoTelegram-Admin": "1"})
                    self.assertEqual(code2, 200)
                    self.assertEqual(writes.count(server.TELEMT_CONFIG), 0)
                    self.assertEqual(writes.count(server.DISABLED_USERS_FILE), 1)
            finally:
                os.environ.pop("GOTELEGRAM_USER_LOCK", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)

    def test_miniapp_non_admin_returns_403_and_cache_eviction_preserves_protected_keys(self):
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_BOT_DIR"] = str(tmpdir / "bot")
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "0"
            try:
                server = load_server(tmpdir)
                server.BOT_DIR.mkdir(parents=True, exist_ok=True)
                bot_token = "999999:TEST_SECRET"
                (server.BOT_DIR / ".env").write_text(
                    f"BOT_TOKEN={bot_token}\nALLOWED_IDS=100\n", encoding="utf-8"
                )
                base = self._start_http(server)

                # Non-admin with valid Telegram signature must get 403 (not 401)
                non_admin_init = _signed_init_data(bot_token, 777)
                code, _, body = self._http_req(
                    base, "/api/auth/miniapp", method="POST",
                    headers={"X-GoTelegram-Admin": "1"},
                    body={"init_data": non_admin_init},
                )
                self.assertEqual(code, 403)

                # Admin gets 200 + Cache-Control: no-store
                admin_init = _signed_init_data(bot_token, 100)
                code, hdrs, body = self._http_req(
                    base, "/api/auth/miniapp", method="POST",
                    headers={"X-GoTelegram-Admin": "1"},
                    body={"init_data": admin_init},
                )
                self.assertEqual(code, 200)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertTrue(json.loads(body.decode("utf-8")).get("ok"))

                # _bot_username does not cache empty string on transient failure
                server._BOT_USERNAME_CACHE.clear()
                with mock.patch.object(server.urllib.request, "urlopen", side_effect=OSError("timeout")):
                    self.assertEqual(server._bot_username(), "")
                self.assertNotIn(bot_token, server._BOT_USERNAME_CACHE)

                # /api/auth/request returns 503 when bot unconfigured (not 429)
                (server.BOT_DIR / ".env").write_text("", encoding="utf-8")
                code_unconf, _, _ = self._http_req(
                    base, "/api/auth/request", method="POST",
                    headers={"X-GoTelegram-Admin": "1"},
                    body={},
                )
                self.assertEqual(code_unconf, 503)

                # _cache_store preserves protected keys when >64 dynamic CSV keys are stored
                with server._CACHE_LOCK:
                    server._CACHES.clear()
                    server._CACHES["public_ip"] = (999999.0, "203.0.113.1")
                    server._CACHES["site_status"] = (("example.test", 999999.0), {"ok": True})
                    server._CACHES["edge_ips"] = (999999.0, {"ips": [], "count": 0})
                    server._CACHES["backup_schedule"] = ((None, 999999.0), {"frequency": "off"})
                for i in range(80):
                    server._cache_store(f"user_stats_history:u{i}:240", (1, 1), [i])
                with server._CACHE_LOCK:
                    for key in ("public_ip", "site_status", "edge_ips", "backup_schedule"):
                        self.assertIn(key, server._CACHES)
                    dynamic_keys = [k for k in server._CACHES if k not in server._PROTECTED_CACHE_KEYS]
                    self.assertLessEqual(len(dynamic_keys), 64)
            finally:
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)

    def test_frontend_mobile_warp_i18n_and_guards(self):
        styles = (ROOT / "admin-web" / "static" / "styles.css").read_text(encoding="utf-8")
        index = (ROOT / "admin-web" / "static" / "index.html").read_text(encoding="utf-8")
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")

        # W1-WEB-11 mobile layout & W1-WEB-19 cache-buster
        self.assertIn(".traffic-summary,\n  .traffic-summary.compact {", styles)
        self.assertIn(".muted {", styles)
        self.assertIn(".sidebar-backdrop", styles)
        self.assertIn('<section class="panel" id="edgeIpsCard" hidden>', index)
        self.assertIn("?v=2.10.66", index)
        self.assertIn('id="sidebarBackdrop"', index)
        self.assertIn('id="sidebarCloseBtn"', index)

        # W1-WEB-14 WARP i18n keys in both languages + _warpBusy + carrier preservation
        for key in ("warpTitle", "warpFailOpen", "warpProbe", "warpApplying", "warpKeyBad"):
            self.assertEqual(len(re.findall(r"\n    %s: " % key, app_js)), 2, key)
        self.assertIn("let _warpBusy = false;", app_js)
        self.assertIn("prevCarrier", app_js)

        # W1-WEB-07 / W1-WEB-15 / W1-WEB-19 frontend guards
        self.assertIn("visibilitychange", app_js)
        self.assertIn("document.hidden", app_js)
        self.assertNotIn("Math.max(...", app_js)
        self.assertIn("^(?=.*[A-Za-z0-9])[A-Za-z0-9_.-]{1,48}$", app_js)
        self.assertIn('eventObj.key !== "Escape"', app_js)
        # Lazy logs: startup tail must not eagerly call loadLogs()
        tail = app_js[app_js.rindex("startSessionPoll();"):]
        self.assertNotIn("loadLogs();", tail)

    def test_w1_rev_14_server_security_hardening(self):
        import hashlib
        import hmac
        import time
        import urllib.parse
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            bot_dir = tmpdir / "bot"
            bot_dir.mkdir(parents=True, exist_ok=True)
            bot_token = "987654321:TEST_TOKEN_FOR_REV14"
            (bot_dir / ".env").write_text(f"BOT_TOKEN={bot_token}\nALLOWED_IDS=42\n", encoding="utf-8")
            os.environ["GOTELEGRAM_BOT_DIR"] = str(bot_dir)
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "0"
            try:
                server = load_server(tmpdir)

                # 1) CGNAT 100.64.0.0/10 matched as private in _EDGE_PRIVATE_V4_RE
                for priv in ("100.64.0.1", "100.100.1.2", "100.127.255.254"):
                    self.assertIsNotNone(server._EDGE_PRIVATE_V4_RE.match(priv), priv)
                for pub in ("100.63.255.254", "100.128.0.1", "203.0.113.5"):
                    self.assertIsNone(server._EDGE_PRIVATE_V4_RE.match(pub), pub)

                # 2) render_login_page escapes "</" as "<\/" inside embedded JSON
                with mock.patch.dict(server.LOGIN_I18N["en"], {"badResp": "oops </script><img src=x>"}):
                    html_out = server.render_login_page("en", True, 1984)
                self.assertNotIn("</script><img", html_out)
                self.assertIn("<\\/script>", html_out)
                self.assertIn("X-Telegram-Init-Data", html_out)

                # 3) verify_telegram_init_data_signature rejects far-future auth_date (>300s skew)
                def _sign(auth_date: int) -> str:
                    fields = {"auth_date": str(auth_date), "user": json.dumps({"id": 42})}
                    check_str = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
                    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
                    fields["hash"] = hmac.new(secret, check_str.encode(), hashlib.sha256).hexdigest()
                    return urllib.parse.urlencode(fields)

                now = int(time.time())
                self.assertEqual(server.verify_telegram_init_data_signature(_sign(now + 60)), "42")
                self.assertIsNone(server.verify_telegram_init_data_signature(_sign(now + 600)))

                # 4) POST /api/auth/verify emits SameSite=None for Sec-Fetch-Dest: iframe or X-Telegram-Init-Data
                base = self._start_http(server)
                for ctx_name, extra_hdrs, expect_ss in [
                    ("iframe", {"Sec-Fetch-Dest": "iframe"}, "SameSite=None"),
                    ("initdata", {"X-Telegram-Init-Data": "dummy"}, "SameSite=None"),
                    ("browser", {"Sec-Fetch-Dest": "empty"}, "SameSite=Strict"),
                ]:
                    bucket = server._tfa_bucket("198.51.100.10", True)
                    server._TFA_CODES[bucket] = {
                        "hash": server._tfa_hash("654321"),
                        "expires": time.monotonic() + 300,
                        "attempts": 0,
                    }
                    hdrs = {
                        "X-GoTelegram-Admin": "1",
                        "X-Forwarded-Host": "panel.example.test",
                        "X-Real-IP": "198.51.100.10",
                        **extra_hdrs,
                    }
                    code, resp_hdrs, _ = self._http_req(base, "/api/auth/verify", method="POST", headers=hdrs, body={"code": "654321"})
                    self.assertEqual(code, 200, ctx_name)
                    cookie = next((v for k, v in resp_hdrs.items() if k.lower() == "set-cookie"), "")
                    self.assertIn(expect_ss, cookie, f"{ctx_name}: got {cookie}")
            finally:
                os.environ.pop("GOTELEGRAM_BOT_DIR", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)

    def test_w2_perf_01_singleflight_coalescing_invalidation_and_http_cache(self):
        import concurrent.futures
        import threading
        import time

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            os.environ["GOTELEGRAM_CONFIG"] = str(tmpdir / "gotelegram" / "config.json")
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "1"
            os.environ.pop("GOTELEGRAM_NO_API_CACHE", None)
            try:
                server = load_server(tmpdir)
                server.GOTELEGRAM_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.GOTELEGRAM_CONFIG.write_text(
                    json.dumps({"mode": "pro", "domain": "example.test", "language": "en"}),
                    encoding="utf-8",
                )
                server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
                server.TELEMT_CONFIG.write_text(
                    '[access.users]\n"main" = "' + ("a" * 32) + '"\n',
                    encoding="utf-8",
                )

                # 1) Singleflight: 10 concurrent callers execute loader() ONCE
                calls = []
                gate = threading.Event()
                started = threading.Event()
                barrier = threading.Barrier(10)

                def slow_loader():
                    calls.append(1)
                    started.set()
                    gate.wait(timeout=5)
                    return {"val": 42}

                def worker():
                    barrier.wait(timeout=5)
                    return server._sf_cached("sf_test", 10.0, slow_loader)

                with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                    futs = [pool.submit(worker) for _ in range(10)]
                    self.assertTrue(started.wait(timeout=5))
                    time.sleep(0.05)
                    gate.set()
                    results = [f.result(timeout=5) for f in futs]

                self.assertEqual(len(calls), 1)
                self.assertTrue(all(r == {"val": 42} for r in results))
                # Cached hit within TTL does not re-run loader
                self.assertEqual(server._sf_cached("sf_test", 10.0, slow_loader), {"val": 42})
                self.assertEqual(len(calls), 1)

                # 2) Mid-flight invalidation NEVER poisons cache with stale data
                server.invalidate_response_caches()
                old_entered = threading.Event()
                old_release = threading.Event()

                def stale_loader():
                    old_entered.set()
                    old_release.wait(timeout=5)
                    return "stale_v1"

                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    f_old = pool.submit(server._sf_cached, "race_key", 10.0, stale_loader)
                    self.assertTrue(old_entered.wait(timeout=5))
                    # Mutation occurs mid-flight
                    server.invalidate_response_caches()
                    # New caller after invalidation gets fresh data immediately (doesn't wait on stale)
                    f_new = pool.submit(server._sf_cached, "race_key", 10.0, lambda: "fresh_v2")
                    self.assertEqual(f_new.result(timeout=5), "fresh_v2")
                    # Stale loader finishes after fresh value was cached — must NOT overwrite cache
                    old_release.set()
                    self.assertEqual(f_old.result(timeout=5), "stale_v1")

                self.assertEqual(
                    server._sf_cached("race_key", 10.0, lambda: "should_not_run"),
                    "fresh_v2",
                )

                # 3) GOTELEGRAM_NO_API_CACHE=1 bypasses cache
                os.environ["GOTELEGRAM_NO_API_CACHE"] = "1"
                try:
                    self.assertEqual(
                        server._sf_cached("race_key", 10.0, lambda: "bypassed"),
                        "bypassed",
                    )
                finally:
                    os.environ.pop("GOTELEGRAM_NO_API_CACHE", None)

                # 4) HTTP /api/web coalescing, non-caching of errors, and POST invalidation
                server.invalidate_response_caches()
                web_calls = []
                web_gate = threading.Event()
                web_started = threading.Event()

                def fake_web_cli(action, carrier="", timeout=30, host=""):
                    web_calls.append(action)
                    if action == "web-status":
                        web_started.set()
                        web_gate.wait(timeout=5)
                        return {"enabled": True, "carrier": "https", "bridge": "ok"}, ""
                    return {"status": "ok", "enabled": False}, ""

                server.web_cli = fake_web_cli
                base = self._start_http(server)
                hdrs = {"X-GoTelegram-Admin": "1"}
                http_barrier = threading.Barrier(10)

                def get_web():
                    http_barrier.wait(timeout=5)
                    return self._http_req(base, "/api/web", headers=hdrs)

                with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                    futs = [pool.submit(get_web) for _ in range(10)]
                    self.assertTrue(web_started.wait(timeout=5))
                    time.sleep(0.05)
                    web_gate.set()
                    resps = [f.result(timeout=10) for f in futs]

                self.assertTrue(all(code == 200 for code, _, _ in resps))
                self.assertEqual(web_calls.count("web-status"), 1)

                # POST /api/web invalidates cached web-status immediately
                code, _, _ = self._http_req(base, "/api/web", method="POST", headers=hdrs, body={"action": "off"})
                self.assertEqual(code, 200)
                code, _, _ = self._http_req(base, "/api/web", headers=hdrs)
                self.assertEqual(code, 200)
                self.assertEqual(web_calls.count("web-status"), 2)

                # status=error is NOT cached
                server.invalidate_response_caches()
                err_calls = []

                def failing_web_cli(action, carrier="", timeout=30, host=""):
                    err_calls.append(action)
                    return {"status": "error", "message": "busy"}, ""

                server.web_cli = failing_web_cli
                c1, _, _ = self._http_req(base, "/api/web", headers=hdrs)
                c2, _, _ = self._http_req(base, "/api/web", headers=hdrs)
                self.assertEqual((c1, c2), (503, 503))
                self.assertEqual(len(err_calls), 2)

                # 5) HTTP /api/warp coalescing + POST invalidation
                server.invalidate_response_caches()
                warp_calls = []

                def fake_warp_cli(action, key="", timeout=30):
                    warp_calls.append(action)
                    return {"status": "ok", "warp_egress": "on", "routing": "on"}, ""

                server.warp_cli = fake_warp_cli
                self.assertEqual(self._http_req(base, "/api/warp", headers=hdrs)[0], 200)
                self.assertEqual(self._http_req(base, "/api/warp", headers=hdrs)[0], 200)
                self.assertEqual(warp_calls.count("warp-status"), 1)
                self.assertEqual(
                    self._http_req(base, "/api/warp", method="POST", headers=hdrs, body={"action": "off"})[0],
                    200,
                )
                self.assertEqual(self._http_req(base, "/api/warp", headers=hdrs)[0], 200)
                self.assertEqual(warp_calls.count("warp-status"), 2)

                # 6) /api/users invalidates automatically when TELEMT_CONFIG changes on disk
                server.invalidate_response_caches()
                server.telemt_api = lambda path, http_errors=False: None
                c_u1, _, b_u1 = self._http_req(base, "/api/users", headers=hdrs)
                self.assertEqual(c_u1, 200)
                self.assertEqual(len(json.loads(b_u1.decode("utf-8"))["data"]), 1)
                server.TELEMT_CONFIG.write_text(
                    '[access.users]\n"main" = "' + ("a" * 32) + '"\n"bob" = "' + ("b" * 32) + '"\n',
                    encoding="utf-8",
                )
                c_u2, _, b_u2 = self._http_req(base, "/api/users", headers=hdrs)
                self.assertEqual(c_u2, 200)
                self.assertEqual(len(json.loads(b_u2.decode("utf-8"))["data"]), 2)
            finally:
                os.environ.pop("GOTELEGRAM_CONFIG", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)
                os.environ.pop("GOTELEGRAM_NO_API_CACHE", None)

    def test_w2_ui_01_to_05_i18n_rerender_qr_and_styles(self):
        app_js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        index = (ROOT / "admin-web" / "static" / "index.html").read_text(encoding="utf-8")
        styles = (ROOT / "admin-web" / "static" / "styles.css").read_text(encoding="utf-8")

        # W2-UI-01: applyI18n immediately re-renders all cached dynamic views
        apply_body = app_js[app_js.index("function applyI18n()"):app_js.index("function setTheme(")]
        for fn in ("renderOverview()", "renderUsers()", "renderUserTraffic()", "renderEvents()", "renderLogsView()", "_renderWebInner(true)", "_renderWarpInner(true)"):
            self.assertIn(fn, apply_body, f"applyI18n missing {fn}")

        # W2-UI-02: localized noEvents, logsLines, logsExit in both EN and RU + full key parity
        for key in ("noEvents", "logsLines", "logsExit", "logsNoData"):
            self.assertEqual(len(re.findall(r"\n    %s: " % key, app_js)), 2, key)
        en_block = app_js[app_js.index("  en: {"):app_js.index("  ru: {")]
        ru_block = app_js[app_js.index("  ru: {"):app_js.index("\n};\n\nconst state")]
        en_keys = set(re.findall(r"\n    ([A-Za-z0-9_]+): ", en_block))
        ru_keys = set(re.findall(r"\n    ([A-Za-z0-9_]+): ", ru_block))
        self.assertEqual(en_keys, ru_keys)

        # W2-UI-03 & W2-REV-10: QR modal hides #qrImage, removes data-i18n="loading" from #qrLoading, tracks _qrState
        self.assertIn('<span id="qrLoading" class="qr-loading" hidden>Loading...</span>', index)
        self.assertIn('<img id="qrImage" alt="Telegram proxy QR" hidden>', index)
        self.assertIn(".qr-frame img[hidden]", styles)
        self.assertIn("renderQrModalI18n();", apply_body)
        qr_body = app_js[app_js.index("async function showUserQr("):app_js.index("let _logsReqId")]
        self.assertIn("img.hidden = true;", qr_body)
        self.assertIn("img.onload =", qr_body)
        self.assertIn("img.hidden = false;", qr_body)

        # W2-UI-04 & W2-UI-05: topbar select height, flex-centered icon buttons, mobile settings alignment
        self.assertIn(".top-actions > .language-select", styles)
        self.assertIn("height: 36px;", styles)
        icon_block = styles[styles.index(".icon-btn {"):styles.index(".mobile-only {")]
        self.assertIn("display: inline-flex;", icon_block)
        self.assertIn("align-items: center;", icon_block)
        self.assertIn("justify-content: center;", icon_block)
        mobile_720 = styles[styles.index("@media (max-width: 720px)"):]
        self.assertIn("#settingsPublic", mobile_720)
        self.assertIn("text-align: left;", mobile_720)

    def test_w2_rev_01_03_singleflight_cache_if_exception_and_file_stamps(self):
        import threading
        import time
        from concurrent.futures import ThreadPoolExecutor

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = tmp / "config.json"
            cfg.write_text(json.dumps({"port": 443, "language": "en"}), encoding="utf-8")
            toml = tmp / "config.toml"
            toml.write_text('[access.users]\n"main" = "' + ("a" * 32) + '"\n', encoding="utf-8")
            cur_stats = tmp / "stats_current.json"
            cur_stats.write_text('{"ts":1,"proxy_bytes":10}', encoding="utf-8")
            hist = tmp / "stats_history.csv"
            hist.write_text("epoch,proxy_bytes,site_bytes\n60,10,0\n", encoding="utf-8")
            uhist = tmp / "user_stats_history.csv"
            uhist.write_text("epoch,user,total_octets,current_connections,active_unique_ips,recent_unique_ips\n", encoding="utf-8")
            bdir = tmp / "backups"
            bdir.mkdir()

            os.environ["GOTELEGRAM_CONFIG"] = str(cfg)
            os.environ["GOTELEGRAM_TRUST_TUNNEL"] = "1"
            os.environ.pop("GOTELEGRAM_NO_API_CACHE", None)
            try:
                server = load_server(tmp)
                server.GOTELEGRAM_CONFIG = cfg
                server.TELEMT_CONFIG = toml
                server.DISABLED_USERS_FILE = tmp / "disabled_users.json"
                server.SHARED_443_CONFIG = tmp / "shared443.json"
                server.BACKUP_SCHEDULE_FILE = tmp / "schedule.json"
                server.CURRENT_STATS = cur_stats
                server.HISTORY_FILE = hist
                server.USER_HISTORY_FILE = uhist
                server.BACKUP_DIR = bdir
                server.INSTALL_DIR = tmp
                server.invalidate_response_caches()

                # W2-REV-01a: cache_if raising must NEVER hang concurrent waiters or wedge _SF_INFLIGHT
                entered = threading.Event()
                release = threading.Event()

                def slow_loader():
                    entered.set()
                    release.wait(timeout=3)
                    return ("payload", "")

                def bad_cache_if(_res):
                    raise RuntimeError("cache_if exploded")

                with ThreadPoolExecutor(max_workers=4) as pool:
                    f_leader = pool.submit(server._sf_cached, "bad_pred", 10.0, slow_loader, cache_if=bad_cache_if)
                    self.assertTrue(entered.wait(timeout=3))
                    f_waiters = [
                        pool.submit(server._sf_cached, "bad_pred", 10.0, slow_loader, cache_if=bad_cache_if)
                        for _ in range(3)
                    ]
                    time.sleep(0.05)
                    release.set()
                    for fut in [f_leader, *f_waiters]:
                        with self.assertRaisesRegex(RuntimeError, "cache_if exploded"):
                            fut.result(timeout=3)

                self.assertNotIn("bad_pred", server._SF_INFLIGHT)
                self.assertEqual(server._sf_cached("bad_pred", 10.0, lambda: "recovered"), "recovered")

                # W2-REV-01b: /api/web cache_if guards non-dict res[0] without AttributeError
                server.web_cli = lambda action, carrier="", timeout=30, host="": (["not-a-dict"], "")
                server.invalidate_response_caches()
                base = self._start_http(server)
                hdrs = {"X-GoTelegram-Admin": "1"}
                code, _, body = self._http_req(base, "/api/web", headers=hdrs)
                self.assertEqual(code, 503, body)
                self.assertNotIn("web_status", server._SF_INFLIGHT)
                self.assertNotIn("web_status", server._SF_CACHE)

                # W2-REV-03a: _stat_key includes st_ino and detects inode swap even with identical mtime_ns + size
                f_swap = tmp / "swap.dat"
                f_swap.write_bytes(b"aaaa")
                st0 = f_swap.stat()
                k0 = server._stat_key(f_swap)
                self.assertEqual(len(k0), 3)
                self.assertEqual(k0[0], st0.st_ino)
                f_new = tmp / "swap.new"
                f_new.write_bytes(b"bbbb")
                os.utime(f_new, ns=(st0.st_atime_ns, st0.st_mtime_ns))
                os.replace(f_new, f_swap)
                k1 = server._stat_key(f_swap)
                self.assertNotEqual(k0, k1)

                # W2-REV-03b: _overview_files_stamp tracks CURRENT_STATS, HISTORY_FILE, BACKUP_DIR
                ov0 = server._overview_files_stamp()
                cur_stats.write_text('{"ts":2,"proxy_bytes":999}', encoding="utf-8")
                ov1 = server._overview_files_stamp()
                self.assertNotEqual(ov0, ov1)
                hist.write_text("epoch,proxy_bytes,site_bytes\n60,10,0\n120,20,5\n", encoding="utf-8")
                ov2 = server._overview_files_stamp()
                self.assertNotEqual(ov1, ov2)
                (bdir / "backup_1.tar.gz").write_bytes(b"archive")
                ov3 = server._overview_files_stamp()
                self.assertNotEqual(ov2, ov3)

                # W2-REV-03c: _users_files_stamp tracks USER_HISTORY_FILE
                us0 = server._users_files_stamp()
                uhist.write_text(
                    "epoch,user,total_octets,current_connections,active_unique_ips,recent_unique_ips\n"
                    "60,main,500,1,1,1\n",
                    encoding="utf-8",
                )
                us1 = server._users_files_stamp()
                self.assertNotEqual(us0, us1)
            finally:
                os.environ.pop("GOTELEGRAM_CONFIG", None)
                os.environ.pop("GOTELEGRAM_TRUST_TUNNEL", None)
                os.environ.pop("GOTELEGRAM_NO_API_CACHE", None)

    def test_w2_rev_06_10_node_apply_i18n_and_qr_modal_transitions(self):
        import shutil
        import textwrap
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node is required for JS execution harness")

        harness = textwrap.dedent("""\
            const fs = require("fs");
            const vm = require("vm");
            const assert = require("assert");

            const appPath = process.argv[1];
            const htmlPath = process.argv[2];
            const appSrc = fs.readFileSync(appPath, "utf8");
            const htmlSrc = fs.readFileSync(htmlPath, "utf8");

            function makeEl(id = "") {
              const attrs = new Map();
              const classes = new Set();
              return {
                id,
                textContent: "",
                innerHTML: "",
                value: "",
                placeholder: "",
                title: "",
                alt: "",
                src: "",
                hidden: false,
                disabled: false,
                dataset: {},
                style: {},
                onload: null,
                onerror: null,
                classList: {
                  add: (...xs) => xs.forEach((x) => classes.add(x)),
                  remove: (...xs) => xs.forEach((x) => classes.delete(x)),
                  toggle: (x, force) => {
                    if (force === undefined) {
                      if (classes.has(x)) classes.delete(x);
                      else classes.add(x);
                    } else if (force) classes.add(x);
                    else classes.delete(x);
                  },
                  contains: (x) => classes.has(x),
                },
                setAttribute(k, v) { attrs.set(k, String(v)); },
                getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
                removeAttribute(k) {
                  attrs.delete(k);
                  if (k === "src") this.src = "";
                },
                addEventListener() {},
                querySelector() { return null; },
                querySelectorAll() { return []; },
                contains() { return false; },
                closest() { return null; },
              };
            }

            const byId = new Map();
            const i18nEls = [];
            function getById(id) {
              if (!byId.has(id)) byId.set(id, makeEl(id));
              return byId.get(id);
            }

            // Parse real id + data-i18n attributes from index.html so regressions in HTML fail immediately
            const tagRe = /<[a-zA-Z0-9]+\\b([^>]*)>/g;
            let m;
            while ((m = tagRe.exec(htmlSrc)) !== null) {
              const attrsStr = m[1];
              const idM = /\\bid="([^"]+)"/.exec(attrsStr);
              const i18nM = /\\bdata-i18n="([^"]+)"/.exec(attrsStr);
              if (idM || i18nM) {
                const el = idM ? getById(idM[1]) : makeEl("");
                if (/\\bhidden\\b/.test(attrsStr)) el.hidden = true;
                if (i18nM) {
                  el.dataset.i18n = i18nM[1];
                  i18nEls.push(el);
                }
              }
            }

            const docEl = { lang: "en", dataset: { theme: "light" } };
            const document = {
              documentElement: docEl,
              hidden: false,
              title: "",
              getElementById: (id) => getById(id),
              querySelector: (sel) => {
                if (sel && sel.startsWith("#")) return getById(sel.slice(1));
                return null;
              },
              querySelectorAll: (sel) => {
                if (sel === "[data-i18n]") return i18nEls;
                return [];
              },
              addEventListener() {},
            };

            const storage = () => {
              const map = new Map();
              return {
                getItem: (k) => (map.has(k) ? map.get(k) : null),
                setItem: (k, v) => map.set(k, String(v)),
                removeItem: (k) => map.delete(k),
              };
            };

            let fetchMode = "boot";
            const fetchStub = (url) => {
              if (fetchMode === "boot") {
                return new Promise(() => {});
              }
              if (fetchMode === "qr_503") {
                return Promise.resolve({
                  ok: false,
                  status: 503,
                  clone() { return this; },
                  json: async () => ({}),
                });
              }
              if (fetchMode === "qr_200") {
                return Promise.resolve({
                  ok: true,
                  status: 200,
                  blob: async () => ({ type: "image/png" }),
                });
              }
              if (fetchMode === "qr_reject") {
                return Promise.reject(new Error("network down"));
              }
              return Promise.reject(new Error("unexpected fetch: " + url));
            };

            const ctx = {
              document,
              location: { search: "", hash: "#dashboard", pathname: "/", href: "http://127.0.0.1:1984/", origin: "http://127.0.0.1:1984" },
              history: { replaceState() {} },
              navigator: { clipboard: { writeText: async () => {} } },
              localStorage: storage(),
              sessionStorage: storage(),
              URL: Object.assign(URL, {
                createObjectURL: () => "blob:qr-test",
                revokeObjectURL: () => {},
              }),
              URLSearchParams,
              AbortController,
              fetch: fetchStub,
              setTimeout: () => 1,
              clearTimeout: () => {},
              setInterval: () => 1,
              clearInterval: () => {},
              requestAnimationFrame: () => 1,
              cancelAnimationFrame: () => {},
              console,
              Date,
              Math,
              Number,
              String,
              Boolean,
              Array,
              Object,
              Set,
              Map,
              Promise,
              Error,
              encodeURIComponent,
              decodeURIComponent,
            };
            ctx.window = ctx;
            ctx.window.addEventListener = () => {};

            vm.createContext(ctx);
            vm.runInContext(
              appSrc + "\\n;globalThis.__test = { state, applyI18n, showUserQr, closeQrModal, getQrState: () => _qrState };",
              ctx,
              { filename: appPath }
            );

            (async () => {
              const { state, applyI18n, showUserQr, closeQrModal, getQrState } = ctx.__test;

              // 1) applyI18n() works cleanly on null initial state (both EN and RU)
              assert.strictEqual(state.overview, null);
              assert.strictEqual(state.stats, null);
              assert.strictEqual(state.usersLoaded, false);
              assert.strictEqual(state.userTraffic, null);
              state.lang = "ru";
              applyI18n();
              assert.strictEqual(docEl.lang, "ru");
              assert.strictEqual(getById("qrTitle").textContent, "Сканирование прокси Telegram");
              state.lang = "en";
              applyI18n();
              assert.strictEqual(docEl.lang, "en");
              assert.strictEqual(getById("qrTitle").textContent, "Scan Telegram proxy");

              state.users = [
                { name: "alice", enabled: true, link: "tg://proxy?server=1.2.3.4", web_link: "tg://proxy?server=web.test" },
              ];

              // 2) Loading -> Error (HTTP 503, web=true) -> EN<->RU preserves localized error & updates #qrTitle
              fetchMode = "qr_503";
              await showUserQr("alice", true);
              assert.strictEqual(getQrState().open, true);
              assert.strictEqual(getQrState().web, true);
              assert.strictEqual(getQrState().status, "error");
              assert.strictEqual(getById("qrModal").hidden, false);
              assert.strictEqual(getById("qrImage").hidden, true);
              assert.strictEqual(getById("qrLoading").hidden, false);
              assert.strictEqual(getById("qrLoading").textContent, "QR code is unavailable");
              assert.strictEqual(getById("qrTitle").textContent, "Scan WEB proxy (Desktop 7.1+) · alice");

              state.lang = "ru";
              applyI18n();
              assert.strictEqual(getById("qrLoading").hidden, false);
              assert.strictEqual(getById("qrLoading").textContent, "QR-код недоступен");
              assert.strictEqual(getById("qrTitle").textContent, "Сканирование WEB-прокси (Desktop 7.1+) · alice");

              state.lang = "en";
              applyI18n();
              assert.strictEqual(getById("qrLoading").textContent, "QR code is unavailable");
              assert.strictEqual(getById("qrTitle").textContent, "Scan WEB proxy (Desktop 7.1+) · alice");

              // 3) Loading -> Ready (HTTP 200 + img.onload) -> EN->RU keeps #qrLoading hidden & updates #qrTitle
              fetchMode = "qr_200";
              await showUserQr("alice", false);
              assert.strictEqual(getQrState().status, "loading");
              assert.strictEqual(getById("qrImage").hidden, true);
              assert.strictEqual(getById("qrLoading").hidden, false);
              assert.strictEqual(getById("qrLoading").textContent, "Loading...");

              state.lang = "ru";
              applyI18n();
              assert.strictEqual(getById("qrLoading").textContent, "Загрузка...");
              assert.strictEqual(getById("qrTitle").textContent, "Сканирование прокси Telegram · alice");

              getById("qrImage").onload();
              assert.strictEqual(getQrState().status, "ready");
              assert.strictEqual(getById("qrImage").hidden, false);
              assert.strictEqual(getById("qrLoading").hidden, true);

              state.lang = "en";
              applyI18n();
              assert.strictEqual(getById("qrLoading").hidden, true);
              assert.strictEqual(getById("qrTitle").textContent, "Scan Telegram proxy · alice");

              // 4) img.onerror transitions back to error and survives EN<->RU
              getById("qrImage").onerror();
              assert.strictEqual(getQrState().status, "error");
              assert.strictEqual(getById("qrImage").hidden, true);
              assert.strictEqual(getById("qrLoading").hidden, false);
              assert.strictEqual(getById("qrLoading").textContent, "QR code is unavailable");
              state.lang = "ru";
              applyI18n();
              assert.strictEqual(getById("qrLoading").textContent, "QR-код недоступен");

              // 5) closeQrModal resets state cleanly
              closeQrModal();
              assert.strictEqual(getQrState().open, false);
              assert.strictEqual(getQrState().status, "idle");
              assert.strictEqual(getById("qrModal").hidden, true);
              assert.strictEqual(getById("qrLoading").hidden, true);
              assert.strictEqual(getById("qrImage").hidden, true);

              console.log("NODE_JS_HARNESS_OK");
            })().catch((err) => {
              console.error(err);
              process.exit(1);
            });
        """)

        res = subprocess.run(
            [
                node_bin,
                "-e",
                harness,
                str(ROOT / "admin-web" / "static" / "app.js"),
                str(ROOT / "admin-web" / "static" / "index.html"),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("NODE_JS_HARNESS_OK", res.stdout)

    # ── Wave 3 fixes: W3-10, W3-13, W3-15 ──────────────────────────────────
    def test_w3_10_13_15_server_fixes(self):
        import tomllib
        from unittest import mock

        with tempfile.TemporaryDirectory() as raw:
            tmpdir = Path(raw)
            server = load_server(tmpdir)

            # Release 2.10.66: VERSION bumped to 2.10.66
            self.assertEqual(server.VERSION, "2.10.66")

            # W3-10: _web_profile_lines supports single-quoted TOML keys with escaping
            profs = server._web_profile_lines([
                'main = "aaaa"',
                r"""'single"q' = "bbbb" """,
                r"""'path\to\u' = "cccc" """,
            ])
            parsed = tomllib.loads('[web]\n[[web.vhosts]]\nhost = "w.test"\n' + "\n".join(profs) + "\n")
            self.assertEqual(
                [p["user"] for p in parsed["web"]["vhosts"][0]["profiles"]],
                ["main", 'single"q', r"path\to\u"],
            )

            # W3-13: POST /api/users/<name>/enabled requires a strict JSON boolean
            server.USER_LOCK_FILE = tmpdir / "users.lock"
            server.TELEMT_CONFIG.parent.mkdir(parents=True, exist_ok=True)
            server.TELEMT_CONFIG.write_text('[access.users]\nmain = "' + ("a" * 32) + '"\n', encoding="utf-8")
            server.DISABLED_USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
            server.DISABLED_USERS_FILE.write_text(
                json.dumps({"version": 1, "users": {"alice": "b" * 32}}),
                encoding="utf-8",
            )
            base = self._start_http(server)
            hdrs = {"X-GoTelegram-Token": "test-admin-token-1234567890", "X-GoTelegram-Admin": "1"}
            with mock.patch.object(server, "request_telemt_apply", return_value=True):
                for bad_body in ({"enabled": "false"}, {"enabled": "true"}, {"enabled": 1}, {"enabled": 0}, {}):
                    code, _, payload = self._http_req(
                        base, "/api/users/alice/enabled", method="POST", headers=hdrs, body=bad_body
                    )
                    self.assertEqual(code, 400, f"Expected 400 for {bad_body!r}, got {code}: {payload}")
                    self.assertNotIn("alice", server.read_telemt_users(), f"Must stay disabled after {bad_body!r}")

                code_on, _, payload_on = self._http_req(
                    base, "/api/users/alice/enabled", method="POST", headers=hdrs, body={"enabled": True}
                )
                self.assertEqual(code_on, 200, payload_on)
                self.assertIn("alice", server.read_telemt_users())

                code_off, _, payload_off = self._http_req(
                    base, "/api/users/alice/enabled", method="POST", headers=hdrs, body={"enabled": False}
                )
                self.assertEqual(code_off, 200, payload_off)
                self.assertNotIn("alice", server.read_telemt_users())


if __name__ == "__main__":
    unittest.main()
