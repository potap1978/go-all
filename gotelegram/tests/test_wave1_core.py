#!/usr/bin/env python3
"""Wave 1 Core regression tests covering W1-CORE-01..21 and W1-BOT-04/05/18 (shell side)."""
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import time
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _sourceable_install_sh(tmp_dir: pathlib.Path) -> pathlib.Path:
    """Create a sourceable copy of install.sh with trailing main/selftest dispatch stripped."""
    src = (ROOT / "install.sh").read_text(encoding="utf-8")
    # Point SCRIPT_DIR to real repo root so lib/ and lang/ are resolved properly
    src = re.sub(
        r'^_gt_src=.*?\nunset _gt_src$',
        f'SCRIPT_DIR="{ROOT}"',
        src,
        count=1,
        flags=re.M | re.S,
    )
    src = re.sub(r'\nif \[ "\$\{1:-\}" = "--selftest" \]; then[\s\S]*$', '\n', src)
    out = tmp_dir / "install_sourceable.sh"
    out.write_text(src, encoding="utf-8")
    return out


def _run_bash(script: str, env: dict | None = None, check: bool = False) -> subprocess.CompletedProcess:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    proc = subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        env=full_env,
        timeout=30,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"bash failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return proc


class TestWave1Core(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="gt_w1_core_")
        self.tmp = pathlib.Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    # ── W1-CORE-01: run_with_spinner never removes /dev/null ─────────────────
    def test_w1_core_01_spinner_never_rm_dev_null(self):
        rm_log = self.tmp / "rm.log"
        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        spinner_start() {{ :; }}
        spinner_stop() {{ :; }}
        mktemp() {{ return 1; }}
        rm() {{
            printf '%s\\n' "$@" >> "{rm_log}"
            for a in "$@"; do
                if [ "$a" = "/dev/null" ]; then
                    echo "FORBIDDEN_RM_DEV_NULL" >&2
                    return 99
                fi
            done
            command rm "$@"
        }}
        run_with_spinner "ok_task" true
        rc1=$?
        run_with_spinner "fail_task" false
        rc2=$?
        printf 'rc1=%d rc2=%d\\n' "$rc1" "$rc2"
        """
        proc = _run_bash(script)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("rc1=0 rc2=1", proc.stdout)
        self.assertNotIn("FORBIDDEN_RM_DEV_NULL", proc.stderr)
        if rm_log.exists():
            self.assertNotIn("/dev/null", rm_log.read_text(encoding="utf-8").splitlines())

    # ── W1-CORE-02 & W1-CORE-03: backup/restore security, state, catalog, order
    def test_w1_core_02_03_backup_restore_security_and_completeness(self):
        env_root = self.tmp / "fs"
        gt_dir = env_root / "opt/gotelegram"
        bot_dir = env_root / "opt/gotelegram-bot"
        telemt_dir = env_root / "etc/telemt"
        ng_avail = env_root / "etc/nginx/sites-available"
        ng_en = env_root / "etc/nginx/sites-enabled"
        ng_stream = env_root / "etc/nginx/stream-conf.d"
        le_dir = env_root / "etc/letsencrypt"
        web_root = env_root / "var/www/site"
        mf_dir = env_root / "opt/gotelegram-mekofix"
        warp_dir = env_root / "opt/gotelegram-warp"
        bk_dir = self.tmp / "backups"
        tmp_sub = self.tmp / "tmp_sub"
        order_log = self.tmp / "order.log"

        for d in [
            gt_dir, bot_dir, telemt_dir, ng_avail, ng_en, ng_stream,
            le_dir / "live/example.test", le_dir / "archive/example.test", le_dir / "renewal",
            web_root, mf_dir / "v4/etc", mf_dir / "v4/lua", warp_dir, bk_dir, tmp_sub,
        ]:
            d.mkdir(parents=True, exist_ok=True)

        (gt_dir / "config.json").write_text(
            json.dumps({"mode": "pro", "port": 443, "domain": "example.test", "secret": "a" * 32, "warp_key": "K-1"}),
            encoding="utf-8",
        )
        (gt_dir / "shared-443.json").write_text('{"xray_domain":"x.test"}', encoding="utf-8")
        (gt_dir / "templates_catalog.json").write_text('{"catalog":"static-14mb"}', encoding="utf-8")
        (telemt_dir / "config.toml").write_text('[access.users]\nmain = "' + "a" * 32 + '"\n', encoding="utf-8")
        (bot_dir / ".env").write_text("BOT_TOKEN=123456:ABCDEF\n", encoding="utf-8")
        (ng_avail / "gotelegram").write_text("server {}\n", encoding="utf-8")
        (ng_stream / "gotelegram-web-front.conf").write_text("map $ssl_preread_server_name $x {}\n", encoding="utf-8")
        (ng_stream / "gotelegram-shared443.conf").write_text("server { listen 443; }\n", encoding="utf-8")
        (le_dir / "archive/example.test/privkey1.pem").write_text("SECRET-PRIVKEY\n", encoding="utf-8")
        (le_dir / "live/example.test/privkey.pem").symlink_to("../../archive/example.test/privkey1.pem")
        (web_root / "index.html").write_text("<h1>hello</h1>\n", encoding="utf-8")
        (mf_dir / "state.conf").write_text("version=v3\n", encoding="utf-8")
        (mf_dir / "v4/etc/state.conf").write_text("V4_PROFILE='v3'\n", encoding="utf-8")
        (mf_dir / "v4/etc/mtproto.conf").write_text("--lua-init=x\n", encoding="utf-8")
        (mf_dir / "v4/lua/mtproto.lua").write_text("return {}\n", encoding="utf-8")
        (warp_dir / "wgcf").write_text("BINARY-SKIP\n", encoding="utf-8")
        (warp_dir / "wgcf-account.toml").write_text("access_token = 'secret'\n", encoding="utf-8")
        (warp_dir / "gtwarp.conf").write_text("[Interface]\nPrivateKey = xyz\n", encoding="utf-8")

        base_vars = f"""
        set -uo pipefail
        export TMPDIR="{tmp_sub}"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/backup.sh"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{gt_dir}/config.json"
        BOT_DIR="{bot_dir}"
        TELEMT_CONFIG="{telemt_dir}/config.toml"
        NGINX_SITE_CONF="{ng_avail}/gotelegram"
        NGINX_SITE_LINK="{ng_en}/gotelegram"
        WEB_FRONT_STREAM_CONF="{ng_stream}/gotelegram-web-front.conf"
        SHARED443_STREAM_CONF="{ng_stream}/gotelegram-shared443.conf"
        LETSENCRYPT_DIR="{le_dir}"
        WEBSITE_ROOT="{web_root}"
        MEKOFIX_DIR="{mf_dir}"
        WARP_DIR="{warp_dir}"
        BACKUP_DIR="{bk_dir}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        get_server_ip() {{ echo "1.2.3.4"; }}
        get_language() {{ echo "en"; }}
        stop_telemt() {{ echo "stop_telemt" >> "{order_log}"; }}
        is_telemt_installed() {{ return 0; }}
        install_telemt_service() {{ :; }}
        start_telemt() {{ echo "start_telemt" >> "{order_log}"; }}
        show_proxy_info() {{ :; }}
        nginx() {{ echo "nginx:$*" >> "{order_log}"; return 0; }}
        systemctl() {{ echo "systemctl:$*" >> "{order_log}"; return 0; }}
        chown() {{ return 0; }}
        """

        # 1. Create plain + encrypted backup and inspect contents
        proc = _run_bash(base_vars + '\ncreate_backup ""\ncreate_backup "mytestpass"\n', check=True)
        lines = [l.strip() for l in proc.stdout.splitlines() if l.strip()]
        plain_bk = pathlib.Path(lines[0])
        enc_bk = pathlib.Path(lines[1])
        self.assertTrue(plain_bk.exists())
        self.assertTrue(enc_bk.exists())

        tar_list = subprocess.run(["tar", "tzf", str(plain_bk)], capture_output=True, text=True, check=True).stdout
        self.assertNotIn("templates_catalog.json", tar_list)
        self.assertNotIn("/warp/wgcf\n", tar_list)
        self.assertIn("nginx-stream/gotelegram-web-front.conf", tar_list)
        self.assertIn("nginx-stream/gotelegram-shared443.conf", tar_list)
        self.assertIn("mekofix/state.conf", tar_list)
        self.assertIn("mekofix/v4/etc/state.conf", tar_list)
        self.assertIn("mekofix/v4/etc/mtproto.conf", tar_list)
        self.assertIn("mekofix/v4/lua/mtproto.lua", tar_list)
        self.assertNotIn("mekofix/v4/etc/mtproto.lua", tar_list)
        self.assertIn("warp/wgcf-account.toml", tar_list)
        self.assertIn("warp/gtwarp.conf", tar_list)

        # 2. Cancel encrypted restore -> zero leftover decrypted tar/dirs in TMPDIR
        cancel_script = base_vars + f'\nconfirm() {{ return 1; }}\nrestore_backup "{enc_bk}" "mytestpass"\n'
        _run_bash(cancel_script, check=True)
        self.assertEqual(list(tmp_sub.iterdir()), [], "Cancelled encrypted restore leaked temp files!")

        # 3. Wipe targets (including entire mf_dir to test umask 077 dir creation), restore encrypted backup
        import shutil
        for p in [
            gt_dir / "config.json", gt_dir / "shared-443.json", telemt_dir / "config.toml",
            bot_dir / ".env", ng_stream / "gotelegram-web-front.conf", ng_stream / "gotelegram-shared443.conf",
            le_dir / "archive/example.test/privkey1.pem", warp_dir / "gtwarp.conf",
        ]:
            if p.exists() or p.is_symlink():
                p.unlink()
        shutil.rmtree(mf_dir)
        order_log.write_text("", encoding="utf-8")

        _run_bash(base_vars + f'\nrestore_backup "{enc_bk}" "mytestpass" yes\n', check=True)

        # Verify zero leaked temp files in TMPDIR
        self.assertEqual(list(tmp_sub.iterdir()), [], "Restore leaked temp files!")

        # Verify strict 0600 modes on all secrets
        for secret_file in [
            gt_dir / "config.json",
            gt_dir / "shared-443.json",
            telemt_dir / "config.toml",
            bot_dir / ".env",
            le_dir / "archive/example.test/privkey1.pem",
            warp_dir / "wgcf-account.toml",
            warp_dir / "gtwarp.conf",
            mf_dir / "v4/etc/state.conf",
            mf_dir / "v4/etc/mtproto.conf",
        ]:
            self.assertTrue(secret_file.exists(), f"Missing restored file {secret_file}")
            mode = stat.S_IMODE(secret_file.stat().st_mode)
            self.assertEqual(mode, 0o600, f"{secret_file} has mode {oct(mode)}, expected 0o600")

        # Verify stream configs, MEKO lua/dirs permissions (0755 dirs, 0644 mtproto.lua under umask 077)
        self.assertTrue((ng_stream / "gotelegram-web-front.conf").exists())
        self.assertTrue((ng_stream / "gotelegram-shared443.conf").exists())
        self.assertEqual((mf_dir / "state.conf").read_text(encoding="utf-8").strip(), "version=v3")
        self.assertEqual((mf_dir / "v4/lua/mtproto.lua").read_text(encoding="utf-8").strip(), "return {}")
        self.assertEqual(stat.S_IMODE((mf_dir / "v4/lua/mtproto.lua").stat().st_mode), 0o644)
        for mfd in (mf_dir, mf_dir / "v4", mf_dir / "v4/etc", mf_dir / "v4/lua"):
            self.assertEqual(stat.S_IMODE(mfd.stat().st_mode), 0o755, f"{mfd} must be 0755 for uid 65534 traversal")

        # Verify nginx starts/reloads BEFORE start_telemt
        calls = order_log.read_text(encoding="utf-8").splitlines()
        ng_idx = next(i for i, c in enumerate(calls) if c.startswith("systemctl:reload nginx") or c.startswith("systemctl:start nginx"))
        telemt_idx = calls.index("start_telemt")
        self.assertLess(ng_idx, telemt_idx, f"nginx must start/reload before start_telemt; calls={calls}")

        # 4. Verify legacy archive: older templates_catalog.json never overwrites newer catalog,
        # AND legacy mekofix/v4/etc/mtproto.lua migrates to v4/lua/mtproto.lua (0644)
        legacy_stage = self.tmp / "legacy_bk/gotelegram_backup_20250101_000000"
        (legacy_stage / "mekofix/v4/etc").mkdir(parents=True)
        (legacy_stage / "mekofix/v4/etc/mtproto.lua").write_text("-- legacy lua\n", encoding="utf-8")
        old_cat = legacy_stage / "templates_catalog.json"
        old_cat.write_text('{"catalog":"OLD"}', encoding="utf-8")
        os.utime(old_cat, (1700000000, 1700000000))
        legacy_tar = self.tmp / "legacy.tar.gz"
        subprocess.run(["tar", "czf", str(legacy_tar), "-C", str(self.tmp / "legacy_bk"), "gotelegram_backup_20250101_000000"], check=True)
        (mf_dir / "v4/lua/mtproto.lua").unlink()
        new_cat = gt_dir / "templates_catalog.json"
        new_cat.write_text('{"catalog":"NEW-DISTRO"}', encoding="utf-8")
        now_ts = time.time() + 60
        os.utime(new_cat, (now_ts, now_ts))
        _run_bash(base_vars + f'\nrestore_backup "{legacy_tar}" "" yes\n', check=True)
        self.assertEqual(new_cat.read_text(encoding="utf-8"), '{"catalog":"NEW-DISTRO"}')
        self.assertEqual((mf_dir / "v4/lua/mtproto.lua").read_text(encoding="utf-8").strip(), "-- legacy lua")
        self.assertEqual(stat.S_IMODE((mf_dir / "v4/lua/mtproto.lua").stat().st_mode), 0o644)

        # 5. Verify post-restore V4 reconciliation: fresh host warns; installed host reconciles & starts
        v4_bk_stage = self.tmp / "v4_bk/gotelegram_backup_20260101_000000"
        (v4_bk_stage / "mekofix/v4/etc").mkdir(parents=True)
        (v4_bk_stage / "gotelegram.json").write_text(json.dumps({"mode": "lite", "port": 443, "mekofix": "v4"}), encoding="utf-8")
        (v4_bk_stage / "mekofix/v4/etc/state.conf").write_text("V4_PORT='443'\nV4_PROFILE='v3'\n", encoding="utf-8")
        v4_tar = self.tmp / "v4_bk.tar.gz"
        subprocess.run(["tar", "czf", str(v4_tar), "-C", str(self.tmp / "v4_bk"), "gotelegram_backup_20260101_000000"], check=True)
        p_fresh = _run_bash(
            base_vars + f'\nsource "{ROOT}/lib/mekofix_v4.sh"\nrestore_backup "{v4_tar}" "" yes\n',
            check=True,
        )
        self.assertIn("nfqws2", p_fresh.stdout + p_fresh.stderr)
        rec_log = self.tmp / "v4_reconcile.log"
        _run_bash(
            base_vars + f"""
            source "{ROOT}/lib/mekofix_v4.sh"
            v4_is_installed() {{ return 0; }}
            v4_is_active() {{ return 1; }}
            _v4_apply_config_change() {{ echo "apply:$1" >> "{rec_log}"; return 0; }}
            v4_start() {{ echo "start" >> "{rec_log}"; return 0; }}
            restore_backup "{v4_tar}" "" yes
            """,
            check=True,
        )
        self.assertEqual(rec_log.read_text(encoding="utf-8").splitlines(), ["apply:443", "start"])
        # N3: if _v4_apply_config_change fails, v4_start must NOT be called
        rec_fail_log = self.tmp / "v4_reconcile_fail.log"
        _run_bash(
            base_vars + f"""
            source "{ROOT}/lib/mekofix_v4.sh"
            v4_is_installed() {{ return 0; }}
            v4_is_active() {{ return 1; }}
            _v4_apply_config_change() {{ echo "apply_fail:$1" >> "{rec_fail_log}"; return 1; }}
            v4_start() {{ echo "start_should_not_run" >> "{rec_fail_log}"; return 0; }}
            restore_backup "{v4_tar}" "" yes
            """,
            check=True,
        )
        self.assertEqual(rec_fail_log.read_text(encoding="utf-8").splitlines(), ["apply_fail:443"])

    # ── W1-CORE-04, W1-CORE-05, W1-CORE-16: migration version deferral & recovery
    def test_w1_core_04_05_16_migration_version_and_recovery(self):
        inst = _sourceable_install_sh(self.tmp)
        gt_dir = self.tmp / "gt"
        bk_dir = self.tmp / "bk"
        gt_dir.mkdir()
        bk_dir.mkdir()
        cfg = gt_dir / "config.json"
        cfg.write_text(
            json.dumps({
                "version": "2.9.0",
                "mode": "lite",
                "port": 443,
                "secret": "a" * 32,
                "mask_host": "google.com",
                "language": "ru",
                "installed_at": "2026-01-01T00:00:00+00:00",
                "stats_enabled": False,
                "mekofix": "v3",
                "preset_id": "4",
                "tls_protocols": "TLSv1.2",
                "tls12_forced": "2.10.61",
                "web_host": "w.example.com",
                "preset_ratings": {"4": 5},
            }),
            encoding="utf-8",
        )
        script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        BACKUP_DIR="{bk_dir}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        get_language() {{ echo ru; }}
        write_normalized_gotelegram_config lite 443 '{"a"*32}' google.com "" "" "" --keep-version
        """
        _run_bash(script, check=True)
        data = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], "2.9.0", "Must NOT prematurely stamp new version during migration")
        self.assertIs(data["stats_enabled"], False)
        self.assertEqual(data["mekofix"], "v3")
        self.assertEqual(data["web_host"], "w.example.com")
        self.assertEqual(data["preset_ratings"], {"4": 5})
        self.assertEqual(stat.S_IMODE(cfg.stat().st_mode), 0o600)

        # W1-CORE-16: corrupt config.json recovers installed_at from ./opt/gotelegram/config.json in preupgrade tar
        snap_stage = self.tmp / "snap_stage"
        (snap_stage / "opt/gotelegram").mkdir(parents=True)
        (snap_stage / "opt/gotelegram/config.json").write_text(
            json.dumps({"installed_at": "2025-06-15T12:34:56+00:00"}), encoding="utf-8"
        )
        subprocess.run(
            ["tar", "czf", str(bk_dir / "preupgrade_2.10.62_20260101_000000.tar.gz"), "-C", str(snap_stage), "./opt/gotelegram/config.json"],
            check=True,
        )
        cfg.write_text("{CORRUPT_JSON", encoding="utf-8")
        (gt_dir / ".language").write_text("ru\n", encoding="utf-8")
        _run_bash(script, check=True)
        recovered = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertEqual(recovered["installed_at"], "2025-06-15T12:34:56+00:00")
        self.assertEqual(recovered["language"], "ru")
        self.assertEqual(recovered["version"], "", "Corrupt config with --keep-version must not stamp new version")

        # W1-CORE-05: GT_NONINTERACTIVE=1 skips confirm and writes .pending_upgrade_from
        cfg.write_text(
            json.dumps({"version": "2.10.60", "mode": "lite", "port": 443, "secret": "a" * 32, "mask_host": "google.com", "telemt_version": "recommended"}),
            encoding="utf-8",
        )
        telemt_cfg = self.tmp / "config.toml"
        telemt_cfg.write_text('[general]\n[server]\nport = 443\n[server.api]\nmetrics_listen = "127.0.0.1:9092"\n[access.users]\nmain = "' + "a" * 32 + '"\n[censorship]\ntls_domain = "google.com"\n', encoding="utf-8")
        mig_script = f"""
        set -uo pipefail
        source "{inst}"
        export GT_NONINTERACTIVE=1
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        TELEMT_CONFIG="{telemt_cfg}"
        BACKUP_DIR="{bk_dir}"
        WEBSITE_ROOT="{self.tmp}/www_empty"
        BOT_DIR="{self.tmp}/bot_empty"
        NGINX_SITE_CONF="{self.tmp}/ng_empty"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        confirm() {{ echo "SHOULD_NOT_PROMPT" >&2; return 1; }}
        tls12_force_on_upgrade() {{ GT_UPGRADE_NOTICE_CODE="tls12_forced"; GT_UPGRADE_NOTICE="TLS notice"; }}
        gt_migrate_rescue_warp_middleproxy() {{ :; }}
        gt_migrate_bump_ip_limit_one() {{ :; }}
        gt_migrate_normalize_mode() {{ :; }}
        generate_telemt_toml() {{ :; }}
        replace_telemt_users_block() {{ :; }}
        apply_network_sysctl() {{ :; }}
        dns_resolver_tune() {{ :; }}
        apply_log_hygiene() {{ :; }}
        metrics_install_timer() {{ :; }}
        edgeips_ssh_notify() {{ :; }}
        systemctl() {{ return 1; }}
        auto_migrate_legacy_state
        """
        proc = _run_bash(mig_script, check=True)
        self.assertNotIn("SHOULD_NOT_PROMPT", proc.stderr)
        self.assertEqual((gt_dir / ".pending_upgrade_from").read_text(encoding="utf-8").strip(), "2.10.60")
        self.assertIn("tls12_forced", (gt_dir / ".pending_upgrade_notice").read_text(encoding="utf-8"))

    # ── W1-CORE-06: bot_action_change_lite_domain invariant & rollback ───────
    def test_w1_core_06_lite_domain_invariant_and_rollback(self):
        inst = _sourceable_install_sh(self.tmp)
        gt_dir = self.tmp / "gt"
        gt_dir.mkdir()
        cfg = gt_dir / "config.json"
        toml_path = self.tmp / "config.toml"
        secret = "b" * 32
        cfg.write_text(json.dumps({"mode": "lite", "port": 443, "secret": secret, "mask_host": "google.com", "domain": "stale.example"}), encoding="utf-8")
        orig_toml = f"""[general]
use_middle_proxy = true
[server]
port = 443
[censorship]
tls_domain = "google.com"
mask_port = 443
tls_emulation = true
[access.users]
main = "{secret}"
"alice.one" = "{"c"*32}"
"""
        toml_path.write_text(orig_toml, encoding="utf-8")

        # Success path: domain cleared to "", mask_host updated, users preserved
        ok_script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        TELEMT_CONFIG="{toml_path}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        restart_telemt() {{ return 0; }}
        bot_action_change_lite_domain "cloudflare.com" 1
        """
        proc = _run_bash(ok_script, check=True)
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["status"], "success")
        updated_cfg = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertEqual(updated_cfg["mask_host"], "cloudflare.com")
        self.assertEqual(updated_cfg["domain"], "", "Lite mode MUST clear domain to empty string")
        parsed_toml = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed_toml["censorship"]["tls_domain"], "cloudflare.com")
        self.assertIn("alice.one", parsed_toml["access"]["users"])

        # Failure path: restart_telemt fails -> live config.toml rolled back byte-for-byte
        before_fail = toml_path.read_text(encoding="utf-8")
        fail_script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        TELEMT_CONFIG="{toml_path}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        restart_telemt() {{ return 1; }}
        bot_action_change_lite_domain "microsoft.com" 1
        """
        proc = _run_bash(fail_script)
        self.assertEqual(proc.returncode, 8)
        res_fail = json.loads(proc.stdout.strip())
        self.assertEqual(res_fail["code"], "restart_failed")
        self.assertEqual(toml_path.read_text(encoding="utf-8"), before_fail, "config.toml must roll back on restart failure")
        self.assertEqual(json.loads(cfg.read_text(encoding="utf-8"))["mask_host"], "cloudflare.com")

    # ── W1-CORE-07 & W1-CORE-08: IP limits validation, single-commit delete, dotted add_secret
    def test_w1_core_07_08_users_ip_limit_delete_and_add_secret(self):
        toml_path = self.tmp / "config.toml"
        reload_log = self.tmp / "reloads.log"
        s1, s2, s3 = "1" * 32, "2" * 32, "3" * 32
        toml_path.write_text(
            f"""[server]
port = 443
[censorship]
tls_domain = "google.com"
[access.users]
main = "{s1}"
"bob" = "{s2}"
"axb" = "{s3}"
[access.user_max_unique_ips]
"bob" = 5
""",
            encoding="utf-8",
        )

        # Leading zeros, 1, >1000000 rejected; 0, 2, 1000000 accepted
        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/i18n.sh"
        load_language en
        source "{ROOT}/lib/telemt_config.sh"
        source "{ROOT}/lib/users.sh"
        TELEMT_CONFIG="{toml_path}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        telemt_apply_user_change() {{ echo "apply:$*" >> "{reload_log}"; return 0; }}
        restart_telemt() {{ echo "restart" >> "{reload_log}"; return 0; }}
        for bad in 1 01 00 05 1000001 -2 1.5 abc ""; do
            if users_set_ip_limit bob "$bad" >/dev/null 2>&1; then
                echo "UNEXPECTED_ACCEPT:$bad"
                exit 1
            fi
        done
        users_set_ip_limit bob 1000000 >/dev/null 2>&1 || exit 2
        users_set_ip_limit bob 2 >/dev/null 2>&1 || exit 3
        users_set_ip_limit bob 0 >/dev/null 2>&1 || exit 4
        users_set_ip_limit bob 4 >/dev/null 2>&1 || exit 5
        : > "{reload_log}"
        users_delete bob >/dev/null 2>&1 || exit 6
        add_secret_to_config "a.b" "{"4"*32}" "$TELEMT_CONFIG" >/dev/null 2>&1 || exit 7
        add_secret_to_config "a.b" "{"5"*32}" "$TELEMT_CONFIG" >/dev/null 2>&1 || exit 8
        """
        _run_bash(script, check=True)

        parsed = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        # Single reload on delete, and bob stripped from both users and user_max_unique_ips
        self.assertEqual(len(reload_log.read_text(encoding="utf-8").splitlines()), 1)
        self.assertNotIn("bob", parsed["access"]["users"])
        self.assertNotIn("bob", parsed["access"].get("user_max_unique_ips", {}))
        # Dotted username stored as flat quoted key, sibling axb NOT deleted, updated cleanly
        self.assertIn("axb", parsed["access"]["users"])
        self.assertEqual(parsed["access"]["users"]["a.b"], "5" * 32)
        self.assertNotIn("a", parsed["access"]["users"])

    # ── W1-CORE-09: bot_emit_json escaping, rc propagation, --json non-root, bools
    def test_w1_core_09_json_contract_and_exit_codes(self):
        inst = _sourceable_install_sh(self.tmp)
        script = f"""
        set -uo pipefail
        source "{inst}"
        msg=$'line1\\nline2\\r\\t"quote"\\\\bs\\001\\007end'
        val=$'v1\\nv2\\t"q"\\033[31m'
        bot_emit_json "ok" "$msg" "detail=$val" "bool:applicable=true" "bool:changed=false"
        """
        proc = _run_bash(script, check=True)
        out_lines = proc.stdout.splitlines()
        self.assertEqual(len(out_lines), 1, f"Expected single-line JSON, got: {out_lines!r}")
        d = json.loads(out_lines[0])
        self.assertEqual(d["status"], "ok")
        self.assertEqual(d["message"], 'line1\nline2\r\t"quote"\\bsend')
        self.assertEqual(d["detail"], 'v1\nv2\t"q"[31m')
        self.assertIs(d["applicable"], True)
        self.assertIs(d["changed"], False)

        # warp-off and miniapp-off propagate non-zero exit codes and emit error JSON
        rc_script = f"""
        set -uo pipefail
        source "{inst}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        warp_egress_disable() {{ return 1; }}
        miniapp_disable() {{ return 1; }}
        o1=$(bot_action_dispatch --action=warp-off --json 2>/dev/null); rc1=$?
        o2=$(bot_action_dispatch --action=miniapp-off --json 2>/dev/null); rc2=$?
        printf '%d\\t%s\\n%d\\t%s\\n' "$rc1" "$o1" "$rc2" "$o2"
        """
        proc = _run_bash(rc_script, check=True)
        r1, r2 = proc.stdout.splitlines()
        self.assertTrue(r1.startswith("1\t"))
        self.assertEqual(json.loads(r1.split("\t", 1)[1])["status"], "error")
        self.assertTrue(r2.startswith("1\t"))
        self.assertEqual(json.loads(r2.split("\t", 1)[1])["status"], "error")

        # tls-protocols --json emits native boolean for applicable
        gt_dir = self.tmp / "gt_tls"
        gt_dir.mkdir()
        (gt_dir / "config.json").write_text('{"mode":"lite"}', encoding="utf-8")
        tls_script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{gt_dir}/config.json"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        bot_action_dispatch --action=tls-protocols --json 2>/dev/null
        """
        proc = _run_bash(tls_script, check=True)
        tls_d = json.loads(proc.stdout.strip())
        self.assertIs(tls_d["applicable"], False)

        # Non-root --action=... --json emits valid JSON error
        if os.geteuid() != 0:
            proc_nr = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--action=web-status", "--json"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(proc_nr.returncode, 0)
            nr_d = json.loads(proc_nr.stdout.strip())
            self.assertEqual(nr_d["status"], "error")
            self.assertEqual(nr_d["code"], "need_root")

    # ── W1-CORE-10: gt_with_config_lock bounded wait & no unlocked fallback ──
    def test_w1_core_10_config_lock_no_unlocked_fallback(self):
        fake_bin = self.tmp / "bin"
        fake_bin.mkdir()
        fake_flock = fake_bin / "flock"
        # Mock flock that always fails (simulating timeout) and records its arguments
        flock_args = self.tmp / "flock_args.log"
        fake_flock.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{flock_args}"\nexit 1\n',
            encoding="utf-8",
        )
        fake_flock.chmod(0o755)
        ran_marker = self.tmp / "ran.marker"

        script = f"""
        set -uo pipefail
        export PATH="{fake_bin}:$PATH"
        source "{ROOT}/lib/common.sh"
        GT_CONFIG_LOCK="{self.tmp}/admin-users.lock"
        GT_CONFIG_LOCK_TIMEOUT=7
        cb() {{ touch "{ran_marker}"; }}
        gt_with_config_lock cb
        """
        proc = _run_bash(script)
        self.assertEqual(proc.returncode, 75, f"Expected EX_TEMPFAIL(75), got {proc.returncode}")
        self.assertFalse(ran_marker.exists(), "gt_with_config_lock MUST NOT fall through unlocked on flock failure")
        self.assertIn("-w 7", flock_args.read_text(encoding="utf-8"))

        # Also test unwritable lock path never falls through unlocked
        script_unwritable = f"""
        set -uo pipefail
        export PATH="{fake_bin}:$PATH"
        source "{ROOT}/lib/common.sh"
        GT_CONFIG_LOCK="/nonexistent_root_dir_xyz/sub/lock"
        cb() {{ touch "{ran_marker}"; }}
        gt_with_config_lock cb
        """
        proc2 = _run_bash(script_unwritable)
        self.assertEqual(proc2.returncode, 75)
        self.assertFalse(ran_marker.exists())

    # ── W1-CORE-11: pipefail + large output does NOT trigger SIGPIPE ─────────
    def test_w1_core_11_no_sigpipe_under_pipefail(self):
        inst = _sourceable_install_sh(self.tmp)
        script = f"""
        set -euo pipefail
        source "{inst}"
        # Generate >150 KB output with match on line 1 (would SIGPIPE any upstream | grep -q)
        _big_pad() {{ python3 -c 'print(("x" * 100 + "\\n") * 2000)'; }}
        systemctl() {{
            if [ "${{1:-}}" = "list-unit-files" ]; then
                echo "3x-ui.service enabled"
                _big_pad
            elif [ "${{1:-}}" = "is-active" ]; then
                return 0
            fi
        }}
        ss() {{
            echo 'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("telemt",pid=1,fd=3),("xray",pid=2,fd=4))'
            _big_pad
        }}
        docker() {{
            echo "$V1_CONTAINER_NAME"
            _big_pad
        }}
        ufw() {{
            echo "Status: active"
            echo "443/tcp ALLOW Anywhere"
            _big_pad
        }}
        firewall-cmd() {{ echo "not running"; }}
        detect_3xui
        detect_3xui_443_listener
        detect_v1_installation
        preflight_firewall 443
        tcfg="{self.tmp}/t.toml"
        printf '[server]\\nport = 443\\n' > "$tcfg"
        TELEMT_CONFIG="$tcfg" wait_telemt_ready 1
        echo "ALL_PIPEFAIL_OK"
        """
        proc = _run_bash(script, check=True)
        self.assertIn("ALL_PIPEFAIL_OK", proc.stdout)

    # ── W1-CORE-12 & W1-CORE-13: client_mss with mekofix & empty preset_id; profiles parity & speed
    def test_w1_core_12_13_client_mss_and_web_profiles(self):
        gt_dir = self.tmp / "gt_mss"
        gt_dir.mkdir()
        cfg = gt_dir / "config.json"
        cfg.write_text(json.dumps({"mekofix": "v3", "preset_id": ""}), encoding="utf-8")
        out_toml = self.tmp / "out.toml"

        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/telemt_config.sh"
        GOTELEGRAM_CONFIG="{cfg}"
        TELEMT_PRESET_PREF=""
        unset -f preset_params 2>/dev/null || true
        generate_telemt_toml "{"a"*32}" 443 lite "google.com" 443 "{out_toml}" >/dev/null 2>&1
        """
        _run_bash(script, check=True)
        parsed = tomllib.loads(out_toml.read_text(encoding="utf-8"))
        self.assertEqual(parsed["server"]["client_mss"], "", "mekofix active with empty preset_id must disable client_mss")

        # W1-CORE-13: quoted keys parity with bot.py:3009 + speed on 1000 users
        sample_users = "\n".join([
            '# comment line',
            'main = "aaaa"',
            '"alice.bob" = "bbbb"',
            '"user with spaces" = "cccc"',
            '"esc \\"quote\\" \\\\bs" = "dddd"',
            '"кириллица" = "eeee"',
            '"" = "should_skip"',
            '   bare_user-1.2 = "ffff"',
        ])
        prof_script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/telemt_config.sh"
        users=$(cat <<'UEOF'
{sample_users}
UEOF
)
        telemt_web_render_profiles "$users"
        """
        proc = _run_bash(prof_script, check=True)
        # Compare against exact bot.py:3009 regex
        expected = []
        for raw in sample_users.splitlines():
            m = re.match(r'^\s*"((?:[^"\\]|\\.)+)"\s*=', raw) or re.match(r'^\s*([A-Za-z0-9_.-]+)\s*=', raw)
            if m:
                expected += ["", "[[web.vhosts.profiles]]", f'user = "{m.group(1)}"', 'secret_mode = "dd"']
        self.assertEqual(proc.stdout.splitlines(), expected)

        # Speed benchmark: 1000 users must complete in < 1.0s (single awk, not 1000 sed forks)
        bulk_file = self.tmp / "bulk_users.txt"
        bulk_file.write_text("\n".join(f'"user_{i}" = "{"a"*32}"' for i in range(1000)) + "\n", encoding="utf-8")
        t0 = time.monotonic()
        proc_bulk = _run_bash(
            f'source "{ROOT}/lib/common.sh"; source "{ROOT}/lib/telemt_config.sh"; '
            f'u=$(cat "{bulk_file}"); telemt_web_render_profiles "$u" | grep -c "^user ="',
            check=True,
        )
        elapsed = time.monotonic() - t0
        self.assertEqual(proc_bulk.stdout.strip(), "1000")
        self.assertLess(elapsed, 1.5, f"telemt_web_render_profiles took {elapsed:.2f}s for 1000 users")

    # ── W1-CORE-14, W1-CORE-15, W1-CORE-17..21, W1-BOT-04/05/18 ──────────────
    def test_w1_core_14_15_17_21_and_bot_shell_fixes(self):
        inst = _sourceable_install_sh(self.tmp)
        inst_src = (ROOT / "install.sh").read_text(encoding="utf-8")

        # W1-CORE-14: no hardcoded /tmp/{venv,pip,imp}_err
        for bad_tmp in ("/tmp/venv_err", "/tmp/pip_err", "/tmp/imp_err"):
            self.assertNotIn(bad_tmp, inst_src)

        # W1-CORE-15: menu_remove safety guard and teardown coverage
        self.assertIn('[ "$GOTELEGRAM_DIR" != "/" ]', inst_src)
        self.assertIn("gotelegram-backup.timer", inst_src)
        self.assertIn("gotelegram-logbudget.timer", inst_src)
        self.assertIn("/usr/local/bin/gotelegram", inst_src)

        # W1-BOT-18: obsolete menu 12 -> 4, bot_access_open accurate, legal disclaimer untouched
        self.assertNotIn("run menu 12 →", inst_src)
        self.assertIn("run menu 4 →", inst_src)
        ru_lang = (ROOT / "lib/lang/ru.sh").read_text(encoding="utf-8")
        en_lang = (ROOT / "lib/lang/en.sh").read_text(encoding="utf-8")
        self.assertNotIn('I18N[bot_access_open]="все пользователи"', ru_lang)
        self.assertNotIn('I18N[bot_access_open]="all users"', en_lang)

        # W1-CORE-17: web_set_carrier rollback + miniapp-rotate preserves prior miniapp_path on nginx -t failure
        gt_dir = self.tmp / "gt_17"
        gt_dir.mkdir()
        cfg = gt_dir / "config.json"
        cfg.write_text(json.dumps({"mode": "pro", "domain": "d.example", "web_enabled": "true", "web_carrier": "https", "miniapp_path": "app-old123"}), encoding="utf-8")
        s17 = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        telemt_web_enabled() {{ return 0; }}
        _web_set_carrier_locked() {{ return 1; }}
        web_set_carrier websocket >/dev/null 2>&1 && exit 10
        bot_service_status() {{ echo running; }}
        generate_nginx_config() {{ return 0; }}
        nginx() {{ return 1; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_enable --rotate >/dev/null 2>&1 && exit 11
        exit 0
        """
        _run_bash(s17, check=True)
        d17 = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertEqual(d17["web_carrier"], "https", "web_set_carrier must roll back on failure")
        self.assertEqual(d17["miniapp_path"], "app-old123", "miniapp_enable --rotate must preserve previous path on nginx -t failure")

        # W1-CORE-19: lib/telemt.sh journalctl on stderr + update_telemt passes $latest and checks start_telemt rc
        s19 = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/telemt.sh"
        systemctl() {{ return 1; }}
        wait_telemt_ready() {{ return 1; }}
        journalctl() {{ echo "JOURNAL_LINE"; }}
        out=$(start_telemt 2>/dev/null)
        [ -z "$out" ] || {{ echo "STDOUT_POLLUTED:$out"; exit 1; }}
        dl_arg=""
        check_telemt_update() {{ echo "3.9.9"; return 0; }}
        get_installed_telemt_version() {{ echo "3.5.0"; }}
        confirm() {{ return 0; }}
        stop_telemt() {{ :; }}
        download_telemt() {{ dl_arg="$1"; return 0; }}
        start_telemt() {{ return 1; }}
        if update_telemt >/dev/null 2>&1; then exit 2; fi
        [ "$dl_arg" = "3.9.9" ] || {{ echo "BAD_DL_ARG:$dl_arg"; exit 3; }}
        """
        _run_bash(s19, check=True)

        # W1-CORE-20: lazy-sourcing keeps selftest/backup/templates_catalog unloaded at source time
        s20 = f"""
        set -uo pipefail
        source "{inst}"
        [ "${{_GT_LOADED_SELFTEST:-0}}" = "0" ] || exit 1
        [ "${{_GT_LOADED_BACKUP:-0}}" = "0" ] || exit 2
        [ "${{_GT_LOADED_TEMPLATES_CATALOG:-0}}" = "0" ] || exit 3
        type interactive_backup >/dev/null 2>&1 || exit 4
        type interactive_restore >/dev/null 2>&1 || exit 5
        type download_template >/dev/null 2>&1 || exit 6
        """
        _run_bash(s20, check=True)

        # W1-CORE-21: leading-zero port in save_gotelegram_config, non-numeric port in validate_telemt_config, logs-status fallback
        s21 = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_CONFIG="{self.tmp}/c21.json"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        get_language() {{ echo en; }}
        save_gotelegram_config telemt lite "0443" "{"a"*32}" "google.com" "" ""
        bad_toml="{self.tmp}/bad_port.toml"
        printf '[server]\\nport = abc\\n[access.users]\\nmain = "{"a"*32}"\\n[censorship]\\ntls_domain = "google.com"\\n' > "$bad_toml"
        validate_telemt_config "$bad_toml" >/dev/null 2>&1 && exit 10
        logb_status() {{ printf '\\nfree -\\ntelemt 12 100 12\\n\\n'; }}
        bot_action_dispatch --action=logs-status --json 2>/dev/null
        """
        proc21 = _run_bash(s21, check=True)
        self.assertEqual(json.loads((self.tmp / "c21.json").read_text(encoding="utf-8"))["port"], 443)
        ls_json = json.loads(proc21.stdout.strip())
        self.assertEqual(ls_json["free_mb"], 0)
        self.assertEqual(len(ls_json["components"]), 1)

        # W1-CORE-18: BASH_SOURCE[0] guarded when piped via stdin (bash -s)
        head_snippet = "\n".join((ROOT / "install.sh").read_text(encoding="utf-8").splitlines()[:40])
        proc_pipe = subprocess.run(
            ["bash", "-s"],
            input=head_snippet + '\necho "SCRIPT_DIR=$SCRIPT_DIR"\n',
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc_pipe.returncode, 0, proc_pipe.stderr)
        self.assertIn("SCRIPT_DIR=/opt/gotelegram", proc_pipe.stdout)

        # W1-BOT-04 & W1-BOT-05: env_file_set / env_file_del atomic 0600 + bot_edit_config removes .admin_claimed
        bot_dir = self.tmp / "bot_dir"
        bot_dir.mkdir()
        env_file = bot_dir / ".env"
        claimed = bot_dir / ".admin_claimed"
        claimed.write_text("1\n", encoding="utf-8")
        s_env = f"""
        set -uo pipefail
        source "{inst}"
        BOT_DIR="{bot_dir}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        systemctl() {{ return 0; }}
        env_file_set "{env_file}" BOT_TOKEN "123456:ABCDEF"
        env_file_set "{env_file}" ALLOWED_IDS "111,222"
        printf '2\\n\\n' | bot_edit_config >/dev/null 2>&1
        """
        _run_bash(s_env, check=True)
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
        self.assertEqual(env_file.read_text(encoding="utf-8"), "BOT_TOKEN=123456:ABCDEF\n")
        self.assertFalse(claimed.exists(), "Clearing ALLOWED_IDS must delete .admin_claimed")

        # W1-CORE-14: snapshot_preupgrade_state creates 0600 archive and leaves zero temp dirs
        snap_tmp = self.tmp / "snap_tmp"
        snap_tmp.mkdir()
        snap_gt = self.tmp / "snap_gt"
        snap_gt.mkdir()
        snap_bk = self.tmp / "snap_bk"
        (snap_gt / "config.json").write_text('{"secret":"s"}', encoding="utf-8")
        s_snap = f"""
        set -uo pipefail
        export TMPDIR="{snap_tmp}"
        source "{inst}"
        GOTELEGRAM_DIR="{snap_gt}"
        GOTELEGRAM_CONFIG="{snap_gt}/config.json"
        BACKUP_DIR="{snap_bk}"
        TELEMT_CONFIG="{self.tmp}/none.toml"
        NGINX_SITE_CONF="{self.tmp}/none.ng"
        WEBSITE_ROOT="{self.tmp}/none_www"
        BOT_DIR="{self.tmp}/none_bot"
        snapshot_preupgrade_state
        """
        _run_bash(s_snap, check=True)
        archives = list(snap_bk.glob("preupgrade_*.tar.gz"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(stat.S_IMODE(archives[0].stat().st_mode), 0o600)
        self.assertEqual(list(snap_tmp.iterdir()), [], "snapshot_preupgrade_state leaked temp dir")

        # W1-CORE-20: users_show_table associative array cache renders personal & global limits
        tbl_toml = self.tmp / "tbl.toml"
        tbl_toml.write_text(
            '[access]\nuser_max_unique_ips_global_each = 3\n[access.users]\nmain = "11111111222222223333333344444444"\n"a.b-1" = "55555555666666667777777788888888"\n[access.user_max_unique_ips]\n"a.b-1" = 7\n',
            encoding="utf-8",
        )
        s_tbl = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/i18n.sh"
        load_language en
        source "{ROOT}/lib/telemt_config.sh"
        source "{ROOT}/lib/users.sh"
        GOTELEGRAM_DIR="{self.tmp}/empty_gt"
        TELEMT_CONFIG="{tbl_toml}"
        users_show_table
        """
        proc_tbl = _run_bash(s_tbl, check=True)
        self.assertIn("a.b-1", proc_tbl.stdout)
        self.assertIn(" 7 ", proc_tbl.stdout)
        self.assertIn(" 3* ", proc_tbl.stdout)

        # W1-CORE-17: _web_snap_restore atomic restore + _web_on_sig restarts telemt if active
        self.assertIn('_gt_web_was_active', inst_src)
        self.assertIn('mktemp "${dst}.restore.XXXXXX"', inst_src)

    # ── W1-REV-01 & W1-REV-09: apply_preset preserves IP limits, syncs shared443 pre-validate, full rollback
    def test_w1_rev_01_09_apply_preset_ip_limits_shared443_and_rollback(self):
        inst = _sourceable_install_sh(self.tmp)
        gt_dir = self.tmp / "gt_rev01"
        gt_dir.mkdir()
        cfg = gt_dir / "config.json"
        toml_path = self.tmp / "telemt_rev01.toml"
        order_log = self.tmp / "rev01_order.log"
        secret = "a" * 32
        cfg.write_text(json.dumps({"mode": "lite", "port": 443, "secret": secret, "mask_host": "google.com"}), encoding="utf-8")
        orig_toml = (
            f'[general]\nuse_middle_proxy = true\n[server]\nport = 443\n'
            f'[censorship]\ntls_domain = "google.com"\nmask_port = 443\ntls_emulation = true\n'
            f'[access.users]\nmain = "{secret}"\n"alice" = "{"b"*32}"\n'
            f'[access.user_max_unique_ips]\n"alice" = 4\n'
        )
        toml_path.write_text(orig_toml, encoding="utf-8")

        ok_script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        TELEMT_CONFIG="{toml_path}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        diagnose_set_cc() {{ echo "set_cc:$1" >> "{order_log}"; }}
        shared443_sync_telemt_if_active() {{
            echo "shared443:$TELEMT_CONFIG" >> "{order_log}"
            [ "$TELEMT_CONFIG" != "{toml_path}" ] || return 9
            return 0
        }}
        validate_telemt_config() {{
            echo "validate:$1" >> "{order_log}"
            return 0
        }}
        restart_telemt() {{ echo "restart" >> "{order_log}"; return 0; }}
        apply_preset 4
        """
        _run_bash(ok_script, check=True)
        parsed = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        self.assertEqual(parsed["access"]["user_max_unique_ips"]["alice"], 4, "W1-REV-01: IP limits must survive apply_preset")
        self.assertIn("alice", parsed["access"]["users"])
        events = order_log.read_text(encoding="utf-8").splitlines()
        s443_idx = next(i for i, e in enumerate(events) if e.startswith("shared443:"))
        val_idx = next(i for i, e in enumerate(events) if e.startswith("validate:"))
        self.assertLess(s443_idx, val_idx, f"W1-REV-09: shared443 sync must run BEFORE validate; events={events}")
        self.assertEqual(list(self.tmp.glob(".preset*")), [], "No leftover .preset temp files after success")

        # Failure on restart_telemt with originally ABSENT preset_id -> restores config.toml & removes preset_id
        cfg.write_text(json.dumps({"mode": "lite", "port": 443, "secret": secret, "mask_host": "google.com"}), encoding="utf-8")
        before_fail = toml_path.read_text(encoding="utf-8")
        fail_script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        TELEMT_CONFIG="{toml_path}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        diagnose_set_cc() {{ :; }}
        shared443_sync_telemt_if_active() {{ return 0; }}
        validate_telemt_config() {{ return 0; }}
        restart_telemt() {{ return 1; }}
        apply_preset 2
        """
        proc = _run_bash(fail_script)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(toml_path.read_text(encoding="utf-8"), before_fail, "config.toml must be restored on restart failure")
        self.assertEqual(stat.S_IMODE(toml_path.stat().st_mode), 0o600)
        cfg_after = json.loads(cfg.read_text(encoding="utf-8"))
        self.assertNotIn("preset_id", cfg_after, "Empty/absent old_preset must be removed on rollback")
        self.assertEqual(list(self.tmp.glob(".preset*")), [], "No leftover .preset temp files after rollback")

    # ── W1-REV-02: systemd $$ escaping & exit 0 when no logrotate configs exist
    def test_w1_rev_02_logbudget_systemd_escaping_and_empty_guard(self):
        src = (ROOT / "lib/logbudget.sh").read_text(encoding="utf-8")
        m = re.search(r'ExecStart=(/bin/bash -c [^\n]+)', src)
        self.assertIsNotNone(m)
        raw_line = m.group(1)
        # In bash double-quoted want="...", \$\$ becomes $$ in the unit file
        unit_exec = raw_line.replace(r'\"', '"').replace(r'\$', '$').replace('${lr_args}', '/nonexistent_lr_a /nonexistent_lr_b')
        self.assertIn('$$f', unit_exec)
        self.assertIn('$${#cfgs[@]}', unit_exec)
        self.assertIn('$${cfgs[@]}', unit_exec)
        self.assertNotRegex(unit_exec, r'(?<!\$)\$f\b')
        self.assertNotRegex(unit_exec, r'(?<!\$)\$\{#?cfgs')

        # Simulate systemd's $$ -> $ unescaping and run the inner bash -c command
        inner = re.search(r"'([^']+)'", unit_exec).group(1).replace('$$', '$')
        proc_empty = subprocess.run(["/bin/bash", "-c", inner], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc_empty.returncode, 0, f"Empty cfgs must exit 0, got {proc_empty.returncode}: {proc_empty.stderr}")

        # Verify with an existing config file that cfgs array expands properly
        dummy_cfg = self.tmp / "lr.conf"
        dummy_cfg.write_text("# dummy\n", encoding="utf-8")
        inner_hit = inner.replace('/nonexistent_lr_a /nonexistent_lr_b', str(dummy_cfg)).replace('/usr/sbin/logrotate', '/bin/echo')
        proc_hit = subprocess.run(["/bin/bash", "-c", inner_hit], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc_hit.returncode, 0)
        self.assertEqual(proc_hit.stdout.strip(), str(dummy_cfg))

    # ── Regression: minimal Ubuntu 24.04 with /etc/logrotate.d but no logrotate binary
    def test_logbudget_missing_logrotate_binary_clean(self):
        sandbox = self.tmp / "lr_sandbox"
        lr_dir = sandbox / "etc/logrotate.d"
        sd_dir = sandbox / "etc/systemd/system"
        lr_dir.mkdir(parents=True)
        sd_dir.mkdir(parents=True)
        missing_lr = sandbox / "usr/sbin/logrotate"
        mock_bin = self.tmp / "lr_mock_bin"
        mock_bin.mkdir()
        sys_log = self.tmp / "systemctl.log"
        sc = mock_bin / "systemctl"
        sc.write_text(
            f"#!/bin/bash\nprintf '%s\\n' \"$*\" >> '{sys_log}'\n"
            f"if [ \"${{1:-}}\" = \"is-enabled\" ] && [ -n \"${{MOCK_TIMER_DISABLED:-}}\" ]; then exit 1; fi\n"
            f"exit 0\n",
            encoding="utf-8",
        )
        sc.chmod(0o755)
        # Provide minimal standard utilities on PATH without any logrotate binary
        for tool in ("cat", "mkdir", "printf", "find", "wc", "grep", "cut", "sed", "mv", "awk", "rm", "date"):
            found = shutil.which(tool)
            if found and not (mock_bin / tool).exists():
                (mock_bin / tool).symlink_to(found)

        # Sandbox lib/logbudget.sh paths so real /etc is never touched
        lb_src = (ROOT / "lib/logbudget.sh").read_text(encoding="utf-8")
        lb_sandbox = (
            lb_src
            .replace("/etc/logrotate.d", str(lr_dir))
            .replace("/etc/systemd/system", str(sd_dir))
            .replace("/etc/default/atop", str(sandbox / "etc/default/atop"))
            .replace("/var/log/nginx", str(sandbox / "var/log/nginx"))
            .replace("/var/log/atop", str(sandbox / "var/log/atop"))
            .replace("/usr/sbin/logrotate", str(missing_lr))
        )
        lb_path = self.tmp / "logbudget_sandbox.sh"
        lb_path.write_text(lb_sandbox, encoding="utf-8")

        # 1) Absent binary: /etc/logrotate.d exists, timer must be disabled & reset-failed, layer-3 enabled
        script_absent = (
            f'set -euo pipefail\n'
            f'export PATH="{mock_bin}"\n'
            f'log_warning() {{ printf "WARN:%s\\n" "$*" >&2; }}\n'
            f'source "{lb_path}"\n'
            f'logb_apply_logrotate\n'
            f'logb_install_timer\n'
        )
        res_absent = subprocess.run(["/bin/bash", "-c", script_absent], capture_output=True, text=True, timeout=10)
        self.assertEqual(res_absent.returncode, 0, res_absent.stderr)
        self.assertTrue((lr_dir / "gotelegram").is_file())
        self.assertIn("WARN:", res_absent.stderr)

        unit_text = (sd_dir / "gotelegram-logrotate.service").read_text(encoding="utf-8")
        self.assertIn(f"ConditionFileIsExecutable={missing_lr}", unit_text)
        self.assertIn("$$lr", unit_text)
        self.assertIn("$$(", unit_text)
        self.assertNotRegex(unit_text, r"(?<!\$)\$lr\b")
        self.assertNotRegex(unit_text, r"(?<!\$)\$\(")
        m = re.search(r"ExecStart=/bin/bash -c '([^']+)'", unit_text)
        self.assertIsNotNone(m, unit_text)
        inner = m.group(1).replace("$$", "$")
        # Execute generated ExecStart with an existing config file and no logrotate binary
        res_exec = subprocess.run(
            ["/bin/bash", "-c", inner],
            capture_output=True,
            text=True,
            env={"PATH": str(mock_bin)},
            timeout=10,
        )
        self.assertEqual(res_exec.returncode, 0, f"Expected clean exit 0 when logrotate absent: {res_exec.stderr}")
        self.assertEqual(res_exec.stderr.strip(), "")

        calls = sys_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("daemon-reload", calls)
        self.assertIn("disable --now gotelegram-logrotate.timer", calls)
        self.assertIn("reset-failed gotelegram-logrotate.service", calls)
        self.assertNotIn("enable --now gotelegram-logrotate.timer", calls)
        self.assertIn("enable --now gotelegram-logbudget.timer", calls)

        # 2) Dynamic binary outside systemd default PATH: ExecStart still invokes resolved binary
        sys_log.write_text("", encoding="utf-8")
        alt_bin = sandbox / "opt/bin"
        alt_bin.mkdir(parents=True)
        alt_lr = alt_bin / "logrotate"
        alt_lr.write_text("#!/bin/bash\nprintf 'LR:%s\\n' \"$*\"\n", encoding="utf-8")
        alt_lr.chmod(0o755)
        script_present = (
            f'set -euo pipefail\n'
            f'export PATH="{alt_bin}:{mock_bin}"\n'
            f'source "{lb_path}"\n'
            f'logb_apply_logrotate\n'
        )
        res_present = subprocess.run(["/bin/bash", "-c", script_present], capture_output=True, text=True, timeout=10)
        self.assertEqual(res_present.returncode, 0, res_present.stderr)
        unit_text2 = (sd_dir / "gotelegram-logrotate.service").read_text(encoding="utf-8")
        self.assertIn(f"ConditionFileIsExecutable={alt_lr}", unit_text2)
        m2 = re.search(r"ExecStart=/bin/bash -c '([^']+)'", unit_text2)
        self.assertIsNotNone(m2, unit_text2)
        res_exec2 = subprocess.run(
            ["/bin/bash", "-c", m2.group(1).replace("$$", "$")],
            capture_output=True,
            text=True,
            env={"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"},
            timeout=10,
        )
        self.assertEqual(res_exec2.returncode, 0, res_exec2.stderr)
        self.assertIn(f"LR:{lr_dir / 'gotelegram'}", res_exec2.stdout)
        calls2 = sys_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("enable --now gotelegram-logrotate.timer", calls2)
        self.assertNotIn("disable --now gotelegram-logrotate.timer", calls2)

        # 2b) Recovery when logrotate appears at default path with changed=0 and disabled timer
        missing_lr.parent.mkdir(parents=True, exist_ok=True)
        missing_lr.write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        missing_lr.chmod(0o755)
        script_recover = (
            f'set -euo pipefail\n'
            f'export PATH="{mock_bin}"\n'
            f'source "{lb_path}"\n'
            f'logb_apply_logrotate\n'
        )
        # First pass aligns unit text to missing_lr; second pass exercises changed=0 + disabled timer
        subprocess.run(["/bin/bash", "-c", script_recover], check=True, capture_output=True, text=True, timeout=10)
        sys_log.write_text("", encoding="utf-8")
        res_recover = subprocess.run(
            ["/bin/bash", "-c", f'export MOCK_TIMER_DISABLED=1\n{script_recover}'],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res_recover.returncode, 0, res_recover.stderr)
        calls_rec = sys_log.read_text(encoding="utf-8").splitlines()
        self.assertNotIn("daemon-reload", calls_rec)
        self.assertIn("enable --now gotelegram-logrotate.timer", calls_rec)
        self.assertNotIn("disable --now gotelegram-logrotate.timer", calls_rec)

        # 3) Installer package lists include logrotate
        common_src = (ROOT / "lib/common.sh").read_text(encoding="utf-8")
        self.assertRegex(common_src, r"local optional=\([^)]*\blogrotate\b[^)]*\)")
        deps_src = (ROOT / "lib/deps.sh").read_text(encoding="utf-8")
        self.assertIn('"core|logrotate|cmd:logrotate|logrotate|warn|', deps_src)

    # ── W1-REV-03: backup restore rejects symlinks in atomic copy, site/, custom_templates/ while keeping LE live symlinks
    def test_w1_rev_03_backup_restore_blocks_symlinks_keeps_le_live(self):
        env_root = self.tmp / "fs_rev03"
        gt_dir = env_root / "opt/gotelegram"
        telemt_dir = env_root / "etc/telemt"
        le_dir = env_root / "etc/letsencrypt"
        web_root = env_root / "var/www/site"
        for d in (gt_dir, telemt_dir, le_dir, web_root):
            d.mkdir(parents=True, exist_ok=True)
        outside_secret = self.tmp / "host_secret.txt"
        outside_secret.write_text("TOP_SECRET_HOST_FILE\n", encoding="utf-8")

        # Build crafted backup archive containing symlinks
        stage = self.tmp / "craft_bk"
        bk_root = stage / "gotelegram_backup_20260425_000000"
        (bk_root / "site").mkdir(parents=True)
        (bk_root / "custom_templates" / "tpl1").mkdir(parents=True)
        (bk_root / "letsencrypt" / "archive" / "example.test").mkdir(parents=True)
        (bk_root / "letsencrypt" / "live" / "example.test").mkdir(parents=True)
        (bk_root / "config.toml").symlink_to(outside_secret)
        (bk_root / "site" / "index.html").write_text("<h1>ok</h1>\n", encoding="utf-8")
        (bk_root / "site" / "leak.txt").symlink_to(outside_secret)
        (bk_root / "custom_templates" / "tpl1" / "index.html").write_text("<h1>t1</h1>\n", encoding="utf-8")
        (bk_root / "custom_templates" / "tpl1" / "leak.txt").symlink_to(outside_secret)
        (bk_root / "letsencrypt" / "archive" / "example.test" / "privkey1.pem").write_text("LE-KEY\n", encoding="utf-8")
        (bk_root / "letsencrypt" / "live" / "example.test" / "privkey.pem").symlink_to("../../archive/example.test/privkey1.pem")

        tar_path = self.tmp / "crafted.tar.gz"
        subprocess.run(["tar", "czf", str(tar_path), "-C", str(stage), "gotelegram_backup_20260425_000000"], check=True)

        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/backup.sh"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{gt_dir}/config.json"
        BOT_DIR="{env_root}/opt/bot"
        TELEMT_CONFIG="{telemt_dir}/config.toml"
        NGINX_SITE_CONF="{env_root}/etc/nginx/sites-available/gt"
        NGINX_SITE_LINK="{env_root}/etc/nginx/sites-enabled/gt"
        LETSENCRYPT_DIR="{le_dir}"
        WEBSITE_ROOT="{web_root}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        stop_telemt() {{ :; }}
        is_telemt_installed() {{ return 0; }}
        start_telemt() {{ :; }}
        show_proxy_info() {{ :; }}
        nginx() {{ return 0; }}
        systemctl() {{ return 0; }}
        chown() {{ return 0; }}
        restore_backup "{tar_path}" "" yes
        """
        _run_bash(script, check=True)
        self.assertFalse((telemt_dir / "config.toml").exists(), "Symlink config.toml MUST NOT be copied")
        self.assertTrue((web_root / "index.html").is_file())
        self.assertFalse((web_root / "leak.txt").exists() or (web_root / "leak.txt").is_symlink(), "site symlink must be stripped")
        self.assertTrue((gt_dir / "custom_templates" / "tpl1" / "index.html").is_file())
        ct_leak = gt_dir / "custom_templates" / "tpl1" / "leak.txt"
        self.assertFalse(ct_leak.exists() or ct_leak.is_symlink(), "custom_templates symlink must be stripped")
        le_link = le_dir / "live" / "example.test" / "privkey.pem"
        self.assertTrue(le_link.is_symlink(), "letsencrypt/live/* symlinks must remain intact")
        self.assertEqual(os.readlink(le_link), "../../archive/example.test/privkey1.pem")

    # ── W1-REV-06: SO_BINDTODEVICE fails closed when iface is non-empty
    def test_w1_rev_06_so_bindtodevice_fails_closed(self):
        import socket
        import threading

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        port = srv.getsockname()[1]
        stop = threading.Event()

        def serve():
            srv.settimeout(0.2)
            while not stop.is_set():
                try:
                    c, _ = srv.accept()
                    try:
                        c.recv(16)
                        c.sendall(b"x")
                    finally:
                        c.close()
                except OSError:
                    continue

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        try:
            script = f"""
            set -uo pipefail
            source "{ROOT}/lib/warp_egress.sh"
            _warp_endpoint_responds 127.0.0.1 {port} 2 || exit 10
            if _warp_endpoint_responds 127.0.0.1 {port} 2 gt_nonexistent_iface0; then
                echo "FELL_BACK_TO_DEFAULT_ROUTE" >&2
                exit 20
            fi
            echo "FAIL_CLOSED_OK"
            """
            proc = _run_bash(script, check=True)
            self.assertIn("FAIL_CLOSED_OK", proc.stdout)
        finally:
            stop.set()
            srv.close()
            th.join(timeout=2)

    # ── W1-REV-07 & W1-REV-10: strict lock order (no AB-BA) & stale me-failopen cleanup
    def test_w1_rev_07_10_warp_lock_order_and_note_cleanup(self):
        inst = _sourceable_install_sh(self.tmp)
        gt_dir = self.tmp / "gt_w7"
        gt_dir.mkdir()
        cfg = gt_dir / "config.json"
        cfg.write_text(json.dumps({"warp_egress": "on", "mode": "lite", "port": 443, "secret": "a" * 32}), encoding="utf-8")
        ev_log = self.tmp / "warp_events.log"
        note_file = self.tmp / "warp.note"
        fail_file = self.tmp / "warp.fail"

        # 1) warp_egress_watch_tick runs _warp_refresh_tier OUTSIDE wc_with_lock iface
        # 2) bot_action_dispatch for warp-on/off/key does NOT hold GT_CONFIG_LOCK_HELD
        # 3) _warp_reissue_core & healthy _warp_watch_core clear stale me-failopen note, preserve key note
        script = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        GT_CONFIG_LOCK="{self.tmp}/admin-users.lock"
        WC_LOCK_DIR="{self.tmp}/wc-locks"
        WARP_NOTE_FILE="{note_file}"
        WARP_FAIL_FILE="{fail_file}"
        WARP_RESCUE_FILE="{self.tmp}/warp.rescue"
        WARP_LOG="{self.tmp}/warp.log"
        WARP_CONF="{self.tmp}/gtwarp.conf"

        _warp_watch_core() {{ echo "watch:wc=${{_WC_LOCKS_HELD:-none}}" >> "{ev_log}"; rm -f "$WARP_FAIL_FILE"; return 0; }}
        _warp_refresh_tier() {{ echo "tier:wc=${{_WC_LOCKS_HELD:-none}}" >> "{ev_log}"; return 0; }}
        warp_egress_watch_tick

        warp_egress_enable() {{ echo "warp_on:cfg=${{GT_CONFIG_LOCK_HELD:-0}}" >> "{ev_log}"; return 0; }}
        warp_egress_disable() {{ echo "warp_off:cfg=${{GT_CONFIG_LOCK_HELD:-0}}" >> "{ev_log}"; return 0; }}
        warp_egress_apply_key() {{ echo "warp_key:cfg=${{GT_CONFIG_LOCK_HELD:-0}}" >> "{ev_log}"; echo "ok"; return 0; }}
        bot_action_dispatch --action=warp-on --json >/dev/null
        bot_action_dispatch --action=warp-off --json >/dev/null
        bot_action_dispatch --action=warp-key --key=free --json >/dev/null

        # Reload real _warp_watch_core and _warp_reissue_core to test W1-REV-10
        source "{ROOT}/lib/warp_egress.sh"
        WARP_NOTE_FILE="{note_file}"
        WARP_FAIL_FILE="{fail_file}"
        WARP_RESCUE_FILE="{self.tmp}/warp.rescue"
        WARP_LOG="{self.tmp}/warp.log"
        WARP_CONF="{self.tmp}/gtwarp.conf"
        _warp_load_connector() {{ return 0; }}
        wc_down() {{ return 0; }}
        wc_generate_profile() {{ return 0; }}
        wc_build_warp_conf() {{ return 0; }}
        wc_up() {{ return 0; }}
        wc_persist_iface() {{ return 0; }}
        _warp_reach_via_warp() {{ return 0; }}
        _warp_setup_routing() {{ return 0; }}
        _warp_routing_present() {{ return 0; }}
        _warp_health() {{ return 0; }}
        ip() {{ return 0; }}
        systemctl() {{ return 0; }}

        echo "me-failopen" > "$WARP_NOTE_FILE"
        _warp_reissue_core
        [ ! -e "$WARP_NOTE_FILE" ] || {{ echo "REISSUE_LEFT_NOTE" >&2; exit 31; }}

        echo "me-failopen" > "$WARP_NOTE_FILE"
        rm -f "$WARP_FAIL_FILE"
        _warp_watch_core
        [ ! -e "$WARP_NOTE_FILE" ] || {{ echo "WATCH_LEFT_NOTE" >&2; exit 32; }}

        echo "device-limit-1056" > "$WARP_NOTE_FILE"
        _warp_watch_core
        [ "$(cat "$WARP_NOTE_FILE")" = "device-limit-1056" ] || {{ echo "WATCH_WIPED_KEY_NOTE" >&2; exit 33; }}
        """
        _run_bash(script, check=True)
        evs = ev_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(evs[0], "watch:wc=iface")
        self.assertEqual(evs[1], "tier:wc=none", "W1-REV-07: _warp_refresh_tier must run OUTSIDE warp-iface.lock")
        self.assertIn("warp_on:cfg=0", evs)
        self.assertIn("warp_off:cfg=0", evs)
        self.assertIn("warp_key:cfg=0", evs)

        # 4) auto_migrate_legacy_state calls gt_migrate_rescue_warp_middleproxy OUTSIDE gt_with_config_lock
        mig_log = self.tmp / "mig_lock.log"
        s_mig = f"""
        set -uo pipefail
        source "{inst}"
        GT_CONFIG_LOCK="{self.tmp}/admin-users.lock"
        flock() {{ return 0; }}
        _auto_migrate_legacy_state_locked() {{
            echo "mig_locked:cfg=${{GT_CONFIG_LOCK_HELD:-0}}" >> "{mig_log}"
            _GT_MIGRATE_RESCUE_WARP=1
            return 0
        }}
        gt_migrate_rescue_warp_middleproxy() {{
            echo "rescue:cfg=${{GT_CONFIG_LOCK_HELD:-0}}" >> "{mig_log}"
            return 0
        }}
        auto_migrate_legacy_state
        """
        _run_bash(s_mig, check=True)
        self.assertEqual(
            mig_log.read_text(encoding="utf-8").splitlines(),
            ["mig_locked:cfg=1", "rescue:cfg=0"],
            "W1-REV-07: gt_migrate_rescue_warp_middleproxy must run OUTSIDE admin-users.lock",
        )

    # ── W1-REV-11 & W1-REV-14 (sparse-checkout flags): too_big code & .last_error preserved
    def test_w1_rev_11_template_too_big_and_sparse_checkout_flags(self):
        inst = _sourceable_install_sh(self.tmp)
        gt_dir = self.tmp / "gt_tpl11"
        gt_dir.mkdir()
        cfg = gt_dir / "config.json"
        cfg.write_text(json.dumps({"mode": "pro", "domain": "example.test", "secret": "a" * 32}), encoding="utf-8")

        # 1) bot_action_change_template emits code=too_big
        s1 = f"""
        set -uo pipefail
        source "{inst}"
        _GT_LOADED_TEMPLATES_CATALOG=1
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{cfg}"
        TEMPLATES_CACHE="{self.tmp}/tpl_cache_rev11"
        mkdir -p "$TEMPLATES_CACHE"
        _templates_cache_dir() {{ printf '%s' "$TEMPLATES_CACHE"; }}
        get_template_info() {{ echo '{{"id":"big1"}}'; }}
        ensure_deps() {{ return 0; }}
        download_template() {{
            printf 'too_big' > "$TEMPLATES_CACHE/.last_error"
            return 1
        }}
        bot_action_change_template "big1" 1
        """
        proc1 = _run_bash(s1)
        self.assertEqual(proc1.returncode, 5)
        payload = json.loads(proc1.stdout.strip())
        self.assertEqual(payload["code"], "too_big")

        # 2) download_template in main shell preserves $TEMPLATES_CACHE/.last_error on too_big failure
        s2 = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/i18n.sh"
        load_language en
        source "{ROOT}/lib/templates_catalog.sh"
        TEMPLATES_CACHE=""
        TPL_MAX_SIZE_MB=10
        get_template_info() {{ echo '{{"repo_url":"https://github.com/org/repo.git","sparse_path":"","source":"github","name":"BigTpl"}}'; }}
        _tpl_git_clone() {{ mkdir -p "$2"; echo "<h1>hi</h1>" > "$2/index.html"; return 0; }}
        _clone_dir_size_mb() {{ echo "250"; }}
        if download_template "big1"; then exit 10; fi
        [ -f "$TEMPLATES_CACHE/.last_error" ] || {{ echo "MISSING_LAST_ERROR" >&2; exit 11; }}
        cat "$TEMPLATES_CACHE/.last_error"
        """
        proc2 = _run_bash(s2, check=True)
        self.assertEqual(proc2.stdout.strip(), "too_big")

        # 3) W1-REV-14: sparse-checkout set passes core.hooksPath=/dev/null and core.fsmonitor=false
        tc_src = (ROOT / "lib/templates_catalog.sh").read_text(encoding="utf-8")
        self.assertIn("-c core.symlinks=false -c core.hooksPath=/dev/null -c core.fsmonitor=false sparse-checkout set", tc_src)

    # ── W1-REV-12: MEKO V4 partial kernel apply rollback & tightened IPT_IOS_U32 mask
    def test_w1_rev_12_mekofix_v4_kernel_rollback_and_u32_mask(self):
        v4_src = (ROOT / "lib/mekofix_v4.sh").read_text(encoding="utf-8")
        self.assertIn("40&0xFFFF0000=0x02040000", v4_src)
        self.assertNotIn("40&0xFF000000=0x02000000", v4_src)

        restore_log = self.tmp / "v4_krestore.log"
        v4_dir = self.tmp / "v4_root"
        (v4_dir / "etc").mkdir(parents=True)
        (v4_dir / "lua").mkdir(parents=True)
        (v4_dir / "etc" / "state.conf").write_text("V4_PORT=443\nV4_PROFILE=v3\nV4_IOS=split\n", encoding="utf-8")
        (v4_dir / "etc" / "zapret2.version").write_text("zapret2 v1.0.7\n", encoding="utf-8")
        (v4_dir / "nfqws2").write_text("bin", encoding="utf-8")
        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        V4_DIR="{v4_dir}"
        V4_BIN="{v4_dir}/nfqws2"
        V4_ETC_DIR="{v4_dir}/etc"
        V4_STATE="{v4_dir}/etc/state.conf"
        V4_CONF="{v4_dir}/etc/mtproto.conf"
        V4_RULES="{v4_dir}/v4-rules.sh"
        V4_LUA_DIR="{v4_dir}/lua"
        V4_UNIT="{self.tmp}/v4.service"
        V4_SYSCTL_FILE="{self.tmp}/99-v4.conf"
        V4_LEGACY_SYSCTL_FILE="{self.tmp}/99-leg.conf"
        V4_MODULES_FILE="{self.tmp}/v4-mod.conf"
        _v4_paths() {{ :; }}
        _v4_require_root() {{ return 0; }}
        v4_is_installed() {{ return 0; }}
        v4_is_active() {{ return 0; }}
        _v4_port_is_ssh() {{ return 1; }}
        _v4_pinned_sha() {{ echo ""; }}
        _v4_write_unit() {{ return 0; }}
        _v4_have() {{ return 1; }}
        _v4_kernel_apply() {{ return 1; }}
        _v4_apply_config_change() {{ return 1; }}
        _v4_kernel_restore() {{ echo "krestore:$*" >> "{restore_log}"; return 0; }}
        v4_upgrade_if_needed 443
        """
        proc = _run_bash(script)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("krestore:1", restore_log.read_text(encoding="utf-8"))

    # ── W1-REV-13: users.sh chmod 600 after cp & exact quoted-key parsing
    def test_w1_rev_13_users_stage_0600_and_quoted_toml_keys(self):
        toml_path = self.tmp / "users_rev13.toml"
        s1, s2, s3, s4 = "1" * 32, "2" * 32, "3" * 32, "4" * 32
        toml_path.write_text(
            f'[server]\nport = 443\n[censorship]\ntls_domain = "google.com"\n'
            f'[access.users]\n'
            f'main = "{s1}"\n'
            f'"bob" = "{s2}"\n'
            f'"bob=extra" = "{s3}"\n'
            f'"bob\\"q" = "{s4}"\n'
            f'[access.user_max_unique_ips]\n'
            f'"bob=extra" = 9\n'
            f'"bob\\"q" = 8\n'
            f'"bob" = 5\n',
            encoding="utf-8",
        )
        os.chmod(toml_path, 0o644)  # intentionally loose perms to test chmod 600 AFTER cp
        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/i18n.sh"
        load_language en
        source "{ROOT}/lib/telemt_config.sh"
        source "{ROOT}/lib/users.sh"
        TELEMT_CONFIG="{toml_path}"
        GT_CONFIG_LOCK="{self.tmp}/users.lock"
        telemt_apply_user_change() {{ return 0; }}
        restart_telemt() {{ return 0; }}

        lim=$(users_ip_limit bob)
        [ "$lim" = "5" ] || {{ echo "WRONG_BOB_LIM:$lim" >&2; exit 10; }}
        users_set_ip_limit bob 4 >/dev/null
        users_delete bob >/dev/null
        """
        _run_bash(script, check=True)
        self.assertEqual(stat.S_IMODE(toml_path.stat().st_mode), 0o600)
        parsed = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        self.assertNotIn("bob", parsed["access"]["users"])
        self.assertEqual(parsed["access"]["users"]["bob=extra"], s3)
        self.assertEqual(parsed["access"]["users"]['bob"q'], s4)
        self.assertNotIn("bob", parsed["access"]["user_max_unique_ips"])
        self.assertEqual(parsed["access"]["user_max_unique_ips"]["bob=extra"], 9)
        self.assertEqual(parsed["access"]["user_max_unique_ips"]['bob"q'], 8)

    # ── W1-REV-14 (shell nitpicks): strict port regex & stats.sh history sig invalidation
    def test_w1_rev_14_port_regex_and_stats_history_sig(self):
        # Port regex rejects leading zeros
        s_port = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/shared443.sh"
        source "{ROOT}/lib/website.sh"
        _shared443_valid_port 443 || exit 1
        _shared443_valid_port 0443 && exit 2
        _shared443_valid_port 0 && exit 3
        _shared443_valid_target "127.0.0.1:0443" && exit 4
        generate_nginx_config "example.com" "0443" true >/dev/null 2>&1 && exit 5
        echo "PORTS_OK"
        """
        proc_p = _run_bash(s_port, check=True)
        self.assertIn("PORTS_OK", proc_p.stdout)

        # stats.sh invalidates _STATS_LAST_HIST_TS when HISTORY_FILE is replaced in-place
        hist = self.tmp / "stats_history.csv"
        cur_snap = self.tmp / "stats_current.json"
        s_stats = f"""
        set -uo pipefail
        source "{ROOT}/lib/stats.sh"
        STATS_DIR="{self.tmp}"
        HISTORY_FILE="{hist}"
        CURRENT_SNAPSHOT="{cur_snap}"
        CONFIG_FILE="{self.tmp}/nonexistent_cfg.json"
        TELEMT_CONFIG_FILE="{self.tmp}/nonexistent_telemt.toml"
        STATS_CLEANUP_STAMP="{self.tmp}/cleanup_stamp"
        iptables() {{ echo "10 1000 0 0 0 eth0 0 0 0 dpt:443"; echo "5 500 0 0 0 lo 0 0 0 dpt:8443"; }}
        stats_collect_users() {{ :; }}
        stats_cleanup_history() {{ :; }}
        edgeips_sample() {{ :; }}

        # Prime cache with future-ish timestamp 2000000040
        printf 'epoch,proxy_bytes,site_bytes\\n2000000040,10,20\\n' > "$HISTORY_FILE"
        _STATS_LAST_HIST_FILE="$HISTORY_FILE"
        _STATS_LAST_HIST_SIG="$(_stats_file_sig "$HISTORY_FILE")"
        _STATS_LAST_HIST_TS=2000000040

        # Simulate backup restore replacing HISTORY_FILE atomically with older timestamp
        tmp_r="{self.tmp}/hist_restored"
        printf 'epoch,proxy_bytes,site_bytes\\n1000000020,1,2\\n' > "$tmp_r"
        mv -f "$tmp_r" "$HISTORY_FILE"

        # Now collect sample -> must detect changed inode/size/mtime and append current minute!
        stats_collect >/dev/null
        wc -l < "$HISTORY_FILE" | tr -d ' '
        """
        proc_s = _run_bash(s_stats, check=True)
        self.assertEqual(proc_s.stdout.strip(), "3", "In-place replaced HISTORY_FILE must invalidate cached _STATS_LAST_HIST_TS")

    # ── W3-01: backup restore blocks symlinked parent/child dirs & validates LE live links
    def test_w3_01_backup_blocks_dir_symlinks_and_validates_le_live_links(self):
        env_root = self.tmp / "fs_w3_01"
        gt_dir = env_root / "opt/gotelegram"
        bot_dir = env_root / "opt/bot"
        telemt_dir = env_root / "etc/telemt"
        ng_stream = env_root / "etc/nginx/stream-conf.d"
        le_dir = env_root / "etc/letsencrypt"
        web_root = env_root / "var/www/site"
        mf_dir = env_root / "opt/mekofix"
        warp_dir = env_root / "opt/warp"
        for d in (gt_dir, bot_dir, telemt_dir, ng_stream, le_dir, web_root, mf_dir, warp_dir):
            d.mkdir(parents=True, exist_ok=True)

        secret_dir = self.tmp / "host_secrets"
        secret_dir.mkdir()
        (secret_dir / "privkey1.pem").write_text("TOP_SECRET\n", encoding="utf-8")
        (secret_dir / "gotelegram-web-front.conf").write_text("SECRET_STREAM\n", encoding="utf-8")
        (secret_dir / "state.conf").write_text("SECRET_MF\n", encoding="utf-8")
        (secret_dir / "gtwarp.conf").write_text("SECRET_WARP\n", encoding="utf-8")
        (secret_dir / ".env").write_text("BOT_TOKEN=SECRET\n", encoding="utf-8")

        # Crafted backup_dir with symlinked parent directories (exact W3-01 repro)
        bdir = self.tmp / "crafted_dir_symlinks"
        (bdir / "letsencrypt").mkdir(parents=True)
        (bdir / "letsencrypt" / "live").symlink_to(secret_dir)
        (bdir / "letsencrypt" / "archive").symlink_to(secret_dir)
        (bdir / "letsencrypt" / "renewal").symlink_to(secret_dir)
        (bdir / "nginx-stream").symlink_to(secret_dir)
        (bdir / "mekofix" / "v4").mkdir(parents=True)
        (bdir / "mekofix" / "v4" / "etc").symlink_to(secret_dir)
        (bdir / "warp").symlink_to(secret_dir)
        (bdir / "bot").symlink_to(secret_dir)

        bdir_link = self.tmp / "bdir_symlink"
        bdir_link.symlink_to(bdir)

        script = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/backup.sh"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{gt_dir}/config.json"
        BOT_DIR="{bot_dir}"
        TELEMT_CONFIG="{telemt_dir}/config.toml"
        NGINX_SITE_CONF="{env_root}/etc/nginx/sites-available/gt"
        NGINX_SITE_LINK="{env_root}/etc/nginx/sites-enabled/gt"
        WEB_FRONT_STREAM_CONF="{ng_stream}/gotelegram-web-front.conf"
        SHARED443_STREAM_CONF="{ng_stream}/gotelegram-shared443.conf"
        LETSENCRYPT_DIR="{le_dir}"
        WEBSITE_ROOT="{web_root}"
        MEKOFIX_DIR="{mf_dir}"
        WARP_DIR="{warp_dir}"
        if _restore_backup_configs_locked "{bdir_link}"; then exit 99; fi
        _restore_backup_configs_locked "{bdir}"
        """
        _run_bash(script, check=True)
        self.assertFalse((le_dir / "live" / "privkey1.pem").exists(), "Symlinked letsencrypt/live MUST NOT be dereferenced")
        self.assertFalse((le_dir / "archive" / "privkey1.pem").exists(), "Symlinked letsencrypt/archive MUST NOT be dereferenced")
        self.assertFalse((ng_stream / "gotelegram-web-front.conf").exists(), "Symlinked nginx-stream MUST NOT be dereferenced")
        self.assertFalse((mf_dir / "v4" / "etc" / "state.conf").exists(), "Symlinked mekofix/v4/etc MUST NOT be dereferenced")
        self.assertFalse((warp_dir / "gtwarp.conf").exists(), "Symlinked warp MUST NOT be dereferenced")
        self.assertFalse((bot_dir / ".env").exists(), "Symlinked bot MUST NOT be dereferenced")

        # Validate leaf symlinks inside letsencrypt/live/<domain>/
        bdir2 = self.tmp / "crafted_le_links"
        (bdir2 / "letsencrypt" / "archive" / "example.test").mkdir(parents=True)
        (bdir2 / "letsencrypt" / "archive" / "example.test" / "privkey1.pem").write_text("REAL_KEY\n", encoding="utf-8")
        (bdir2 / "letsencrypt" / "live" / "example.test").mkdir(parents=True)
        (bdir2 / "letsencrypt" / "live" / "example.test" / "privkey.pem").symlink_to("../../archive/example.test/privkey1.pem")
        (bdir2 / "letsencrypt" / "live" / "example.test" / "escape.pem").symlink_to("../../archive/example.test/../../../etc/passwd")
        (bdir2 / "letsencrypt" / "live" / "example.test" / "cross.pem").symlink_to("../../archive/other.test/privkey1.pem")
        (bdir2 / "letsencrypt" / "live" / "example.test" / "abs.pem").symlink_to("/etc/passwd")
        (bdir2 / "letsencrypt" / "live" / "evil.test").symlink_to(secret_dir)

        script2 = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/backup.sh"
        GOTELEGRAM_DIR="{gt_dir}"
        GOTELEGRAM_CONFIG="{gt_dir}/config.json"
        BOT_DIR="{bot_dir}"
        TELEMT_CONFIG="{telemt_dir}/config.toml"
        NGINX_SITE_CONF="{env_root}/etc/nginx/sites-available/gt"
        NGINX_SITE_LINK="{env_root}/etc/nginx/sites-enabled/gt"
        LETSENCRYPT_DIR="{le_dir}"
        WEBSITE_ROOT="{web_root}"
        _restore_backup_configs_locked "{bdir2}"
        """
        _run_bash(script2, check=True)
        good_link = le_dir / "live" / "example.test" / "privkey.pem"
        self.assertTrue(good_link.is_symlink())
        self.assertEqual(os.readlink(good_link), "../../archive/example.test/privkey1.pem")
        for bad in (
            le_dir / "live" / "example.test" / "escape.pem",
            le_dir / "live" / "example.test" / "cross.pem",
            le_dir / "live" / "example.test" / "abs.pem",
            le_dir / "live" / "evil.test",
        ):
            self.assertFalse(bad.exists() or bad.is_symlink(), f"Malicious LE entry must be rejected: {bad}")

        # R3-07: symlinked $bdir/letsencrypt root directory itself is blocked
        le_root_dst = self.tmp / "le_root_sym_dst"
        le_root_dst.mkdir()
        bdir_le_root = self.tmp / "crafted_le_root_symlink"
        bdir_le_root.mkdir()
        (bdir_le_root / "letsencrypt").symlink_to(secret_dir)
        _run_bash(
            f'set -uo pipefail\nsource "{ROOT}/lib/common.sh"\nsource "{ROOT}/lib/backup.sh"\n'
            f'GOTELEGRAM_DIR="{gt_dir}" GOTELEGRAM_CONFIG="{gt_dir}/config.json" BOT_DIR="{bot_dir}" '
            f'TELEMT_CONFIG="{telemt_dir}/config.toml" NGINX_SITE_CONF="{env_root}/ng" '
            f'NGINX_SITE_LINK="{env_root}/ngl" LETSENCRYPT_DIR="{le_root_dst}" WEBSITE_ROOT="{web_root}" '
            f'_restore_backup_configs_locked "{bdir_le_root}"\n',
            check=True,
        )
        self.assertEqual(list(le_root_dst.iterdir()), [], "Symlinked letsencrypt root MUST NOT be dereferenced")

        # R3-03 & R3-06: legacy certs/ rejects path-traversal domain and copies valid certs atomically (0600/0644)
        le_legacy_dst = self.tmp / "le_legacy_dst"
        (le_legacy_dst / "live").mkdir(parents=True)
        bdir_trav = self.tmp / "crafted_legacy_certs_trav"
        (bdir_trav / "certs").mkdir(parents=True)
        (bdir_trav / "gotelegram.json").write_text('{"domain":"../../escaped"}\n', encoding="utf-8")
        (bdir_trav / "certs" / "fullchain.pem").write_text("TRAV_CERT\n", encoding="utf-8")
        gt_trav = self.tmp / "gt_trav"
        gt_trav.mkdir()
        _run_bash(
            f'set -uo pipefail\nsource "{ROOT}/lib/common.sh"\nsource "{ROOT}/lib/backup.sh"\n'
            f'GOTELEGRAM_DIR="{gt_trav}" GOTELEGRAM_CONFIG="{gt_trav}/config.json" BOT_DIR="{bot_dir}" '
            f'TELEMT_CONFIG="{telemt_dir}/config.toml" NGINX_SITE_CONF="{env_root}/ng" '
            f'NGINX_SITE_LINK="{env_root}/ngl" LETSENCRYPT_DIR="{le_legacy_dst}" WEBSITE_ROOT="{web_root}" '
            f'_restore_backup_configs_locked "{bdir_trav}"\n',
            check=True,
        )
        self.assertFalse((self.tmp / "escaped").exists(), "R3-03: ../../escaped domain MUST NOT traverse outside LETSENCRYPT_DIR/live")
        self.assertEqual(list((le_legacy_dst / "live").iterdir()), [])

        bdir_ok_certs = self.tmp / "legacy_certs_ok"
        (bdir_ok_certs / "certs").mkdir(parents=True)
        (bdir_ok_certs / "gotelegram.json").write_text('{"domain":"legacy.example.test"}\n', encoding="utf-8")
        (bdir_ok_certs / "certs" / "privkey.pem").write_text("PRIV_LEGACY\n", encoding="utf-8")
        (bdir_ok_certs / "certs" / "fullchain.pem").write_text("CERT_LEGACY\n", encoding="utf-8")
        (bdir_ok_certs / "certs" / "privkey.pem").chmod(0o644)
        _run_bash(
            f'set -uo pipefail\nsource "{ROOT}/lib/common.sh"\nsource "{ROOT}/lib/backup.sh"\n'
            f'GOTELEGRAM_DIR="{gt_trav}" GOTELEGRAM_CONFIG="{gt_trav}/config.json" BOT_DIR="{bot_dir}" '
            f'TELEMT_CONFIG="{telemt_dir}/config.toml" NGINX_SITE_CONF="{env_root}/ng" '
            f'NGINX_SITE_LINK="{env_root}/ngl" LETSENCRYPT_DIR="{le_legacy_dst}" WEBSITE_ROOT="{web_root}" '
            f'_restore_backup_configs_locked "{bdir_ok_certs}"\n',
            check=True,
        )
        self.assertEqual(stat.S_IMODE((le_legacy_dst / "live" / "legacy.example.test" / "privkey.pem").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((le_legacy_dst / "live" / "legacy.example.test" / "fullchain.pem").stat().st_mode), 0o644)

    # ── W3-02, W3-04, W3-05, W3-06, W3-09, W3-10, W3-12, W3-14, W3-15, W3-16 ──
    def test_w3_shell_hardening_and_parity(self):
        inst = _sourceable_install_sh(self.tmp)

        # W3-02: sparse-checkout set enforces protocol allowlist
        tc_src = (ROOT / "lib/templates_catalog.sh").read_text(encoding="utf-8")
        self.assertIn(
            "-c protocol.allow=never -c protocol.https.allow=always -c protocol.ext.allow=never -c protocol.file.allow=never "
            "-c core.symlinks=false -c core.hooksPath=/dev/null -c core.fsmonitor=false sparse-checkout set",
            tc_src,
        )

        # W3-04: deferred EXIT trap chaining under set -euo pipefail (no premature $var expansion or recursion)
        tpl_cache = self.tmp / "gotelegram_templates.w304a"
        dep_cache = self.tmp / "gotelegram_templates.w304b"
        tpl_cache.mkdir()
        dep_cache.mkdir()
        s04 = f"""
        set -euo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/templates_catalog.sh"
        source "{ROOT}/lib/website.sh"
        TEMPLATES_CACHE="{tpl_cache}"
        trap 'echo "cleanup $unset_later"' EXIT
        _templates_register_cleanup
        _templates_register_cleanup
        _website_register_deploy_cache "{dep_cache}"
        _website_register_deploy_cache "{dep_cache}"
        # Re-registration after forced reset must not self-chain infinitely
        _TPL_CLEANUP_REGISTERED=0
        _templates_register_cleanup
        unset_later="DEFERRED_OK"
        """
        proc04 = _run_bash(s04, check=True)
        self.assertIn("cleanup DEFERRED_OK", proc04.stdout)
        self.assertFalse(tpl_cache.exists(), "TEMPLATES_CACHE must be cleaned on exit")
        self.assertFalse(dep_cache.exists(), "deploy cache must be cleaned on exit")

        # R3-02: EXIT trap wrappers preserve $? (both 42 and 0) for previous EXIT trap under set -euo pipefail
        for label, reg_code in [
            ("templates", '_templates_register_cleanup'),
            ("website", f'_website_register_deploy_cache "{self.tmp}/gotelegram_templates.r302w"'),
            ("chained", f'_templates_register_cleanup; _website_register_deploy_cache "{self.tmp}/gotelegram_templates.r302c"'),
        ]:
            p_rc42 = _run_bash(
                f'set -euo pipefail\nsource "{ROOT}/lib/common.sh"\nsource "{ROOT}/lib/templates_catalog.sh"\n'
                f'source "{ROOT}/lib/website.sh"\ntrap \'rc=$?; echo "PREV_TRAP_RC=$rc"\' EXIT\n{reg_code}\nexit 42\n'
            )
            self.assertEqual(p_rc42.returncode, 42, f"{label}: expected exit 42, got {p_rc42.returncode}: {p_rc42.stderr}")
            self.assertIn("PREV_TRAP_RC=42", p_rc42.stdout, f"{label}: prev trap did not observe $?=42: {p_rc42.stdout!r}")

            p_rc0 = _run_bash(
                f'set -euo pipefail\nsource "{ROOT}/lib/common.sh"\nsource "{ROOT}/lib/templates_catalog.sh"\n'
                f'source "{ROOT}/lib/website.sh"\ntrap \'rc=$?; echo "PREV_TRAP_RC=$rc"\' EXIT\n{reg_code}\nexit 0\n'
            )
            self.assertEqual(p_rc0.returncode, 0, f"{label}: expected exit 0")
            self.assertIn("PREV_TRAP_RC=0", p_rc0.stdout, f"{label}: prev trap did not observe $?=0")

        # R3-04: _parse_custom_git_url never splits on userinfo@host and matches bot.py @branch rules
        s_r304 = f"""
        set -euo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/templates_catalog.sh"
        _parse_custom_git_url "https://user:pass@github.com/org/repo.git"
        printf '1|%s|%s\\n' "$CUSTOM_GIT_CLEAN" "$CUSTOM_GIT_BRANCH"
        _parse_custom_git_url "https://user:pass@github.com/org/repo.git@dev"
        printf '2|%s|%s\\n' "$CUSTOM_GIT_CLEAN" "$CUSTOM_GIT_BRANCH"
        _parse_custom_git_url "https://github.com/org/repo@feature/foo"
        printf '3|%s|%s\\n' "$CUSTOM_GIT_CLEAN" "$CUSTOM_GIT_BRANCH"
        _parse_custom_git_url "https://github.com/org/repo.git@--bare"
        printf '4|%s|%s\\n' "$CUSTOM_GIT_CLEAN" "$CUSTOM_GIT_BRANCH"
        _parse_custom_git_url "https://example.com/@org/repo.git"
        printf '5|%s|%s\\n' "$CUSTOM_GIT_CLEAN" "$CUSTOM_GIT_BRANCH"
        """
        proc_r304 = _run_bash(s_r304, check=True)
        self.assertEqual(
            proc_r304.stdout.splitlines(),
            [
                "1|https://user:pass@github.com/org/repo.git|",
                "2|https://user:pass@github.com/org/repo.git|dev",
                "3|https://github.com/org/repo.git|feature/foo",
                "4|https://github.com/org/repo.git@--bare.git|",
                "5|https://example.com/@org/repo.git|",
            ],
        )

        # W3-05: restore_backup does NOT stop services when lock times out; restarts them if restore fails
        bk_stage = self.tmp / "w305_stage"
        (bk_stage / "gotelegram_backup_20260425_000001").mkdir(parents=True)
        (bk_stage / "gotelegram_backup_20260425_000001" / "gotelegram.json").write_text('{"mode":"lite"}\n', encoding="utf-8")
        bk_tar = self.tmp / "w305.tar.gz"
        subprocess.run(["tar", "czf", str(bk_tar), "-C", str(bk_stage), "gotelegram_backup_20260425_000001"], check=True)
        ev_lock_fail = self.tmp / "w305_lockfail.log"
        ev_apply_fail = self.tmp / "w305_applyfail.log"
        fake_bin = self.tmp / "w305_bin"
        fake_bin.mkdir()
        fake_flock = fake_bin / "flock"
        fake_flock.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake_flock.chmod(0o755)
        s05_lock = f"""
        set -uo pipefail
        export PATH="{fake_bin}:$PATH"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/backup.sh"
        GT_CONFIG_LOCK="{self.tmp}/w305.lock"
        GT_CONFIG_LOCK_TIMEOUT=1
        stop_telemt() {{ echo "stop_telemt" >> "{ev_lock_fail}"; }}
        systemctl() {{ echo "systemctl:$*" >> "{ev_lock_fail}"; return 0; }}
        restore_backup "{bk_tar}" "" yes
        """
        proc05_lock = _run_bash(s05_lock)
        self.assertNotEqual(proc05_lock.returncode, 0)
        self.assertFalse(ev_lock_fail.exists(), "Lock timeout MUST NOT stop telemt or nginx")

        s05_fail = f"""
        set -uo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/backup.sh"
        GT_CONFIG_LOCK="{self.tmp}/w305_ok.lock"
        stop_telemt() {{ echo "stop_telemt" >> "{ev_apply_fail}"; }}
        start_telemt() {{ echo "start_telemt" >> "{ev_apply_fail}"; }}
        is_telemt_installed() {{ return 0; }}
        nginx() {{ return 0; }}
        systemctl() {{ echo "systemctl:$*" >> "{ev_apply_fail}"; return 0; }}
        _restore_backup_configs_locked() {{ return 1; }}
        restore_backup "{bk_tar}" "" yes
        """
        proc05_fail = _run_bash(s05_fail)
        self.assertNotEqual(proc05_fail.returncode, 0)
        ev_lines = ev_apply_fail.read_text(encoding="utf-8").splitlines()
        self.assertIn("stop_telemt", ev_lines)
        self.assertIn("start_telemt", ev_lines)
        self.assertIn("systemctl:start nginx", ev_lines)
        self.assertNotIn("systemctl:reload nginx", ev_lines)
        self.assertLess(ev_lines.index("systemctl:start nginx"), ev_lines.index("start_telemt"))

        # W3-06 & R3-05/R3-07: miniapp_enable & miniapp_disable rollback on gen/test/reload failure
        gt_06 = self.tmp / "gt_w306"
        gt_06.mkdir()
        cfg_06 = gt_06 / "config.json"
        cfg_06.write_text(json.dumps({"mode": "pro", "domain": "d.example", "miniapp_path": "app-prev06"}), encoding="utf-8")
        sc_log_06 = self.tmp / "w306_sc.log"
        s06 = f"""
        set -uo pipefail
        source "{inst}"
        GOTELEGRAM_DIR="{gt_06}"
        GOTELEGRAM_CONFIG="{cfg_06}"
        GT_CONFIG_LOCK="{self.tmp}/w306.lock"
        bot_service_status() {{ echo running; }}
        generate_nginx_config() {{ return 1; }}
        nginx() {{ return 0; }}
        systemctl() {{ echo "$*" >> "{sc_log_06}"; return 0; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_enable --rotate >/dev/null 2>&1 && exit 10
        p1=$(config_get miniapp_path)
        [ "$p1" = "app-prev06" ] || {{ echo "ENABLE_GEN_NO_ROLLBACK:$p1" >&2; exit 11; }}
        generate_nginx_config() {{ return 0; }}
        nginx() {{ return 1; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_enable --rotate >/dev/null 2>&1 && exit 18
        p1b=$(config_get miniapp_path)
        [ "$p1b" = "app-prev06" ] || {{ echo "ENABLE_TEST_NO_ROLLBACK:$p1b" >&2; exit 19; }}
        nginx() {{ return 0; }}
        systemctl() {{ echo "$*" >> "{sc_log_06}"; return 1; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_enable --rotate >/dev/null 2>&1 && exit 20
        p1c=$(config_get miniapp_path)
        [ "$p1c" = "app-prev06" ] || {{ echo "ENABLE_RELOAD_NO_ROLLBACK:$p1c" >&2; exit 21; }}
        generate_nginx_config() {{ return 1; }}
        systemctl() {{ echo "$*" >> "{sc_log_06}"; return 0; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_disable >/dev/null 2>&1 && exit 12
        p2=$(config_get miniapp_path)
        [ "$p2" = "app-prev06" ] || {{ echo "DISABLE_GEN_NO_ROLLBACK:$p2" >&2; exit 13; }}
        generate_nginx_config() {{ return 0; }}
        nginx() {{ return 1; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_disable >/dev/null 2>&1 && exit 14
        p3=$(config_get miniapp_path)
        [ "$p3" = "app-prev06" ] || {{ echo "DISABLE_TEST_NO_ROLLBACK:$p3" >&2; exit 15; }}
        nginx() {{ return 0; }}
        systemctl() {{ echo "$*" >> "{sc_log_06}"; return 1; }}
        GT_MINIAPP_NO_BOT_RESTART=1 miniapp_disable >/dev/null 2>&1 && exit 16
        p4=$(config_get miniapp_path)
        [ "$p4" = "app-prev06" ] || {{ echo "DISABLE_RELOAD_NO_ROLLBACK:$p4" >&2; exit 17; }}
        echo "W306_OK"
        """
        proc06 = _run_bash(s06, check=True)
        self.assertIn("W306_OK", proc06.stdout)
        sc_calls_06 = sc_log_06.read_text(encoding="utf-8").splitlines()
        # Both enable and disable reload failures attempt restart fallback during rollback too
        self.assertGreaterEqual(sc_calls_06.count("restart nginx"), 4, sc_calls_06)

        # W3-09: edgeips_status_json succeeds under set -euo pipefail when edgeips_dns_missing returns 2
        s09 = f"""
        set -euo pipefail
        source "{ROOT}/lib/edgeips.sh"
        config_get() {{
            case "$1" in
                domain) echo "example.test" ;;
                web_host) echo "web.example.test" ;;
                *) echo "" ;;
            esac
        }}
        edgeips_windows() {{ echo "no-data"; }}
        edgeips_probe() {{ true; }}
        edgeips_ssh_audit() {{ true; }}
        edgeips_dns_missing() {{ echo "203.0.113.9"; return 2; }}
        edgeips_status_json
        """
        proc09 = _run_bash(s09, check=True)
        d09 = json.loads(proc09.stdout.strip())
        self.assertIs(d09["dns"]["checked"], True)
        self.assertEqual(d09["dns"]["domain_missing"], ["203.0.113.9"])
        self.assertEqual(d09["dns"]["web_missing"], ["203.0.113.9"])

        # R3-01: killing a background subshell running edgeips_status_json MUST NOT signal the parent shell
        edge_tmp = self.tmp / "edge_r301_tmp"
        edge_tmp.mkdir()
        s_r301 = f"""
        set -uo pipefail
        export TMPDIR="{edge_tmp}"
        source "{ROOT}/lib/edgeips.sh"
        config_get() {{
            case "$1" in
                domain) echo "example.test" ;;
                web_host) echo "web.example.test" ;;
                *) echo "" ;;
            esac
        }}
        edgeips_windows() {{ echo "no-data"; }}
        edgeips_probe() {{ true; }}
        edgeips_ssh_audit() {{ true; }}
        edgeips_dns_missing() {{ exec sleep 5; }}
        trap 'echo PARENT_GOT_TERM' TERM
        edgeips_status_json >/dev/null &
        sub=$!
        sleep 0.2
        kill -TERM "$sub"
        wait "$sub"
        echo "SUB_RC=$?"
        """
        proc_r301 = _run_bash(s_r301, check=True)
        self.assertIn("SUB_RC=143", proc_r301.stdout)
        self.assertNotIn("PARENT_GOT_TERM", proc_r301.stdout)
        self.assertEqual(list(edge_tmp.iterdir()), [], "R3-01: temp dir must be cleaned up on subshell SIGTERM")

        # W3-10: 3-writer parity for single-quoted TOML keys in [[web.vhosts.profiles]]
        sample_w310 = "\n".join([
            'main = "aaaa"',
            '"double=q" = "bbbb"',
            r"""'single"q' = "cccc" """,
            r"""'path\to\user' = "dddd" """,
            r"""'a\"b' = "eeee" """,
            "'' = \"skip\"",
            '"" = "skip"',
            'bare_u-1.2 = "ffff"',
        ])
        proc10 = _run_bash(
            f'set -euo pipefail\nsource "{ROOT}/lib/common.sh"\nsource "{ROOT}/lib/telemt_config.sh"\n'
            f'u=$(cat <<\'UEOF\'\n{sample_w310}\nUEOF\n)\ntelemt_web_render_profiles "$u"\n',
            check=True,
        )
        shell_lines = proc10.stdout.splitlines()
        # Compare byte-for-byte with bot.py and server.py _web_profile_lines
        for py_path in (ROOT / "admin-web" / "server.py", ROOT / "gotelegram-bot" / "bot.py"):
            py_src = py_path.read_text(encoding="utf-8")
            ns = {"re": re}
            chunk = re.search(
                r"WEB_SECRET_MODE = [^\n]+\n+def _web_profile_lines\(.*?(?=\n\nWEB_MAX_PROFILES)",
                py_src,
                flags=re.S,
            )
            self.assertIsNotNone(chunk, str(py_path))
            exec("from typing import List\n" + chunk.group(0), ns)
            py_lines = ns["_web_profile_lines"](sample_w310.splitlines())
            self.assertEqual(shell_lines, py_lines, f"3-writer mismatch with {py_path.name}")
        # Verify emitted profiles parse cleanly as TOML with exact unescaped usernames
        parsed_prof = tomllib.loads("[web]\n[[web.vhosts]]\nhost = \"w.test\"\n" + "\n".join(shell_lines) + "\n")
        got_users = [p["user"] for p in parsed_prof["web"]["vhosts"][0]["profiles"]]
        self.assertEqual(got_users, ["main", "double=q", 'single"q', r"path\to\user", r'a\"b', "bare_u-1.2"])

        # W3-12 & W3-16: users_count returns 0 / rc=0 on empty [access.users]; ENVIRON["_GT_KEY"] handles backslash keys
        empty_toml = self.tmp / "empty_users.toml"
        empty_toml.write_text("[access.users]\n[server]\nport = 443\n", encoding="utf-8")
        bs_toml = self.tmp / "bs_users.toml"
        bs_toml.write_text("[access.users]\n'a\\nb' = \"11111111222222223333333344444444\"\n", encoding="utf-8")
        s12_16 = f"""
        set -euo pipefail
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/telemt_config.sh"
        source "{ROOT}/lib/users.sh"
        c=$(users_count "{empty_toml}")
        [ "$c" = "0" ] || {{ echo "BAD_COUNT:$c" >&2; exit 21; }}
        TELEMT_CONFIG="{bs_toml}"
        users_exists 'a\\nb' || {{ echo "MISSING_BS_KEY" >&2; exit 22; }}
        echo "W312_16_OK"
        """
        proc12_16 = _run_bash(s12_16, check=True)
        self.assertIn("W312_16_OK", proc12_16.stdout)
        self.assertIn('ENVIRON["_GT_KEY"]', (ROOT / "lib/telemt_config.sh").read_text(encoding="utf-8"))
        self.assertNotIn('awk -v n="$name"', (ROOT / "lib/telemt_config.sh").read_text(encoding="utf-8"))
        self.assertNotIn("awk -F'\\t' -v n=", (ROOT / "lib/users.sh").read_text(encoding="utf-8"))

        # W3-14: logbudget unconditionally lists both logrotate configs in lr_args
        lb_src = (ROOT / "lib/logbudget.sh").read_text(encoding="utf-8")
        self.assertIn('local lr_args="/etc/logrotate.d/gotelegram /etc/logrotate.d/gotelegram-nginx"', lb_src)
        self.assertNotIn('[ -f /etc/logrotate.d/gotelegram-nginx ] && lr_args=', lb_src)

        # Release 2.10.66: consistent version across shell, server, and index.html
        self.assertIn('GOTELEGRAM_VERSION="2.10.66"', (ROOT / "lib/common.sh").read_text(encoding="utf-8"))
        self.assertIn("goTelegram Pro v2.10.66", (ROOT / "install.sh").read_text(encoding="utf-8").splitlines()[2])
        self.assertIn('VERSION = "2.10.66"', (ROOT / "admin-web/server.py").read_text(encoding="utf-8"))
        self.assertIn("?v=2.10.66", (ROOT / "admin-web/static/index.html").read_text(encoding="utf-8"))

    # ── Release 2.10.64: MEKO V4 umask 077 perms, debug log, fail-closed verify ──
    def test_v4_hardening_umask077_perms_and_verify(self):
        parent = self.tmp / "meko_parent"
        v4_root = parent / "v4"
        mock_bin = self.tmp / "mock_bin"
        mock_bin.mkdir()
        for cmd in ("systemctl", "nft", "curl", "tar", "sha256sum"):
            p = mock_bin / cmd
            p.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            p.chmod(0o755)
        verify_dump = self.tmp / "verify_dump.txt"

        script = f"""
        set -euo pipefail
        umask 077
        export PATH="{mock_bin}:$PATH"
        export V4_ROOT="{v4_root}"
        export V4_DRY_RUN=1
        export V4_DEBUG=1
        export V4_NO_CONFIRM=1
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        chown() {{ return 0; }}
        # Pre-plant 0700 parent, 0600 zapret-lib.lua, and 0644 debug log to verify healing
        mkdir -p "{v4_root}/lua" "{v4_root}/log"
        chmod 700 "{parent}" "{v4_root}" "{v4_root}/lua" "{v4_root}/log"
        printf '%s\\n' "-- lib" > "{v4_root}/lua/zapret-lib.lua"
        chmod 600 "{v4_root}/lua/zapret-lib.lua"
        printf 'old\\n' > "{v4_root}/log/nfqws2-debug.log"
        chmod 644 "{v4_root}/log/nfqws2-debug.log"
        v4_install 443
        # N4: fresh V4_DEBUG=1 under permissive umask 022 pre-creates nfqws2-debug.log with mode 0600
        rm -f "{v4_root}/log/nfqws2-debug.log"
        ( umask 022; _v4_write_conf 443 )
        [ -f "{v4_root}/log/nfqws2-debug.log" ] || exit 90
        # Also verify lib/mekofix.sh sets 0755 on MEKOFIX_DIR under umask 077
        MEKOFIX_DIR="{self.tmp}/mf_v3"
        MEKOFIX_STATE="$MEKOFIX_DIR/state.conf"
        _mf_state_save v3 nft 443
        # Plant mock V4_BIN that dumps temp conf passed to it
        cat > "{v4_root}/bin/nfqws2" <<'BINEOF'
#!/usr/bin/env bash
cfg="${{1#@}}"
cat "$cfg" >> "{verify_dump}"
echo "---" >> "{verify_dump}"
exit 0
BINEOF
        chmod 755 "{v4_root}/bin/nfqws2"
        _v4_verify_conf
        _v4_verify_lua
        # Fail closed when mktemp fails
        mktemp() {{ return 1; }}
        _v4_verify_conf && exit 91 || true
        [ -n "$V4_LAST_ERROR" ] || exit 92
        V4_LAST_ERROR=""
        _v4_verify_lua && exit 93 || true
        [ -n "$V4_LAST_ERROR" ] || exit 94
        echo "PERMS_VERIFY_OK"
        """
        proc = _run_bash(script, check=True)
        self.assertIn("PERMS_VERIFY_OK", proc.stdout)
        for d in (parent, v4_root, v4_root / "bin", v4_root / "lua", v4_root / "etc", v4_root / "log", self.tmp / "mf_v3"):
            self.assertEqual(stat.S_IMODE(d.stat().st_mode), 0o755, f"{d} expected 0755")
        for f in (v4_root / "lua/zapret-lib.lua", v4_root / "lua/mtproto.lua", v4_root / "etc/README"):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o644, f"{f} expected 0644")
        for f in (v4_root / "etc/mtproto.conf", v4_root / "etc/state.conf", v4_root / "log/nfqws2-debug.log"):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600, f"{f} expected 0600")
        self.assertEqual(stat.S_IMODE((v4_root / "bin/v4-rules.sh").stat().st_mode), 0o755)
        # Verify --debug= is in mtproto.conf, but stripped from temp configs passed to nfqws2
        self.assertIn("--debug=@", (v4_root / "etc/mtproto.conf").read_text(encoding="utf-8"))
        dumped = verify_dump.read_text(encoding="utf-8")
        self.assertIn("--dry-run", dumped)
        self.assertIn("--intercept=0", dumped)
        self.assertNotIn("--debug=", dumped)

    # ── Release 2.10.64: _v4_queue_in_use & v4-rules.sh up auto-reallocation ──
    def test_v4_hardening_queue_detection_and_runtime_reallocation(self):
        mock_bin = self.tmp / "qbin"
        mock_bin.mkdir()
        proc_file = self.tmp / "nfnetlink_queue"
        proc_file.write_text("  201 99999     0 2 65531     0     0        0  1\n", encoding="utf-8")
        nft_applied = self.tmp / "nft_applied.txt"
        (mock_bin / "nft").write_text(f"""#!/usr/bin/env bash
if [ "$1" = "list" ] && [ "$2" = "ruleset" ]; then
    cat <<'EOF'
table ip gotelegram_mekofix_v4 {{
    chain prerouting {{
        meta mark and 0x40000000 == 0x00000000 tcp dport 443 counter queue flags bypass to 204
    }}
}}
table inet other_dpi {{
    chain in_q {{
        tcp dport 443 counter queue flags bypass to 202
        tcp dport 8443 queue num 206 bypass
        tcp dport 8444 queue to 210-212
        tcp dport 8445 queue flags bypass,fanout to 220-222
        tcp dport 8446 queue flags bypass to 2010
    }}
}}
EOF
    exit 0
fi
if [ "$1" = "-f" ] && [ "$2" = "-" ]; then
    cat > "{nft_applied}"
    exit 0
fi
exit 0
""", encoding="utf-8")
        (mock_bin / "nft").chmod(0o755)
        (mock_bin / "iptables-save").write_text("""#!/usr/bin/env bash
cat <<'EOF'
*mangle
-A GT_MEKOFIX_V4_PRE -m mark ! --mark 0x40000000/0x40000000 -j NFQUEUE --queue-num 230 --queue-bypass
-A INPUT -p tcp --dport 443 -j NFQUEUE --queue-num 231 --queue-bypass
-A INPUT -p tcp --dport 443 -j NFQUEUE --queue-num 2310 --queue-bypass
-A INPUT -p tcp --dport 443 -j NFQUEUE --queue-balance 235:238 --queue-bypass
COMMIT
EOF
""", encoding="utf-8")
        (mock_bin / "iptables-save").chmod(0o755)
        (mock_bin / "ip6tables-save").write_text("""#!/usr/bin/env bash
cat <<'EOF'
*mangle
-A INPUT -p tcp --dport 443 -j NFQUEUE --queue-num 240 --queue-bypass
-A INPUT -p tcp --dport 443 -j NFQUEUE --queue-balance 245:247 --queue-bypass
COMMIT
EOF
""", encoding="utf-8")
        (mock_bin / "ip6tables-save").chmod(0o755)
        (mock_bin / "sysctl").write_text("#!/usr/bin/env bash\necho 1\n", encoding="utf-8")
        (mock_bin / "sysctl").chmod(0o755)

        v4_root = self.tmp / "v4_q"
        script = f"""
        set -euo pipefail
        export PATH="{mock_bin}:$PATH"
        export V4_ROOT="{v4_root}"
        export V4_NFQ_PROC_FILE="{proc_file}"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        # Busy queues
        for q in 201 202 206 210 211 212 220 221 222 231 235 236 238 240 245 246 247; do
            _v4_queue_in_use "$q" || {{ echo "EXPECTED_BUSY:$q" >&2; exit 10; }}
        done
        # Free queues (including own table 204, own ipt chain 230, and prefix non-matches)
        for q in 20 203 204 205 207 209 213 219 223 230 232 234 239 241 244 248; do
            _v4_queue_in_use "$q" && {{ echo "EXPECTED_FREE:$q" >&2; exit 11; }} || true
        done
        # Generate v4 artifacts pinned to 201 with min=201 max=205
        V4_BACKEND=nft V4_QNUM=201 V4_QNUM_MIN=201 V4_QNUM_MAX=205 V4_PORT=443
        _v4_write_conf 443
        _v4_write_lua
        _v4_write_rules_script 443
        _v4_state_save
        # Run v4-rules.sh up with 201 busy in proc and 202 busy in foreign nft -> must pick 203
        NFQ_PROC_FILE="{proc_file}" "{v4_root}/bin/v4-rules.sh" up
        echo "REALLOC_OK"
        """
        proc = _run_bash(script, check=True)
        self.assertIn("REALLOC_OK", proc.stdout)
        self.assertIn("очередь 201 занята другим процессом — переключено на свободную NFQUEUE 203", proc.stdout)
        self.assertIn("--qnum=203", (v4_root / "etc/mtproto.conf").read_text(encoding="utf-8"))
        self.assertIn("V4_QNUM='203'", (v4_root / "etc/state.conf").read_text(encoding="utf-8"))
        self.assertIn("QNUM='203'", (v4_root / "bin/v4-rules.sh").read_text(encoding="utf-8"))
        self.assertEqual(stat.S_IMODE((v4_root / "etc/mtproto.conf").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((v4_root / "etc/state.conf").stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((v4_root / "bin/v4-rules.sh").stat().st_mode), 0o755)
        applied = nft_applied.read_text(encoding="utf-8")
        self.assertIn("table ip gotelegram_mekofix_v4 { }\ndelete table ip gotelegram_mekofix_v4\n", applied)
        self.assertIn("queue num 203 bypass", applied)
        # Verify predefrag has notrack ABOVE oifname "lo" return
        predefrag = applied[applied.index("chain predefrag"):applied.index("chain output")]
        self.assertLess(predefrag.index("counter notrack"), predefrag.index('oifname "lo" return'))

        # Exhausted queue range -> exits 1 with explicit message
        proc_full = self.tmp / "nfq_full"
        proc_full.write_text("  203 111 0 2 65531 0 0 0 1\n  204 112 0 2 65531 0 0 0 1\n  205 113 0 2 65531 0 0 0 1\n  201 114 0 2 65531 0 0 0 1\n", encoding="utf-8")
        p_ex = _run_bash(
            f'export PATH="{mock_bin}:$PATH"\nNFQ_PROC_FILE="{proc_full}" "{v4_root}/bin/v4-rules.sh" up\n',
            check=False,
        )
        self.assertNotEqual(p_ex.returncode, 0)
        self.assertIn("ОШИБКА: все очереди NFQUEUE 201..205 заняты", p_ex.stdout)

        # S2.1: empty proc file + static foreign nft rule on 201 -> reallocates to 202
        s2_bin = self.tmp / "s2bin"
        s2_bin.mkdir()
        (s2_bin / "sysctl").write_text("#!/usr/bin/env bash\necho 1\n", encoding="utf-8")
        (s2_bin / "sysctl").chmod(0o755)
        (s2_bin / "nft").write_text("""#!/usr/bin/env bash
if [ "$1" = "list" ] && [ "$2" = "ruleset" ]; then
    printf 'table inet foreign_s2 {\\n  chain c { queue flags bypass to 201 }\\n}\\n'
    exit 0
fi
exit 0
""", encoding="utf-8")
        (s2_bin / "nft").chmod(0o755)
        s2_root = self.tmp / "v4_s2"
        proc_empty = self.tmp / "nfq_empty"
        proc_empty.write_text("", encoding="utf-8")
        _run_bash(f"""
        set -euo pipefail
        export PATH="{s2_bin}:$PATH" V4_ROOT="{s2_root}"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        V4_BACKEND=nft V4_QNUM=201 V4_QNUM_MIN=201 V4_QNUM_MAX=205 V4_PORT=443
        _v4_write_conf 443
        _v4_write_lua
        _v4_write_rules_script 443
        _v4_state_save
        NFQ_PROC_FILE="{proc_empty}" "{s2_root}/bin/v4-rules.sh" up
        """, check=True)
        self.assertIn("--qnum=202", (s2_root / "etc/mtproto.conf").read_text(encoding="utf-8"))
        self.assertIn("V4_QNUM='202'", (s2_root / "etc/state.conf").read_text(encoding="utf-8"))
        self.assertIn("QNUM='202'", (s2_root / "bin/v4-rules.sh").read_text(encoding="utf-8"))

        # S2.2: active own nfqws2 running with @CONF_FILE on 201 -> manual v4-rules.sh up does NOT steal rules to 202
        s22_root = self.tmp / "v4_s22"
        fake_proc = self.tmp / "fake_proc"
        (fake_proc / "4242").mkdir(parents=True)
        (fake_proc / "4242/cmdline").write_bytes(
            f"{s22_root}/bin/nfqws2\x00@{s22_root}/etc/mtproto.conf\x00".encode("utf-8")
        )
        s22_bin = self.tmp / "s22bin"
        s22_bin.mkdir()
        (s22_bin / "sysctl").write_text("#!/usr/bin/env bash\necho 1\n", encoding="utf-8")
        (s22_bin / "sysctl").chmod(0o755)
        (s22_bin / "nft").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        (s22_bin / "nft").chmod(0o755)
        (s22_bin / "pgrep").write_text("#!/usr/bin/env bash\necho 4242\n", encoding="utf-8")
        (s22_bin / "pgrep").chmod(0o755)
        p_s22 = _run_bash(f"""
        set -euo pipefail
        export PATH="{s22_bin}:$PATH" V4_ROOT="{s22_root}"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        V4_BACKEND=nft V4_QNUM=201 V4_QNUM_MIN=201 V4_QNUM_MAX=205 V4_PORT=443
        _v4_write_conf 443
        _v4_write_lua
        _v4_write_rules_script 443
        _v4_state_save
        V4_PROC_DIR="{fake_proc}" NFQ_PROC_FILE="{proc_file}" "{s22_root}/bin/v4-rules.sh" up
        """, check=True)
        self.assertNotIn("переключено на свободную", p_s22.stdout)
        self.assertIn("--qnum=201", (s22_root / "etc/mtproto.conf").read_text(encoding="utf-8"))
        self.assertIn("V4_QNUM='201'", (s22_root / "etc/state.conf").read_text(encoding="utf-8"))
        self.assertIn("QNUM='201'", (s22_root / "bin/v4-rules.sh").read_text(encoding="utf-8"))

        # S2.3: symlinked state.conf -> reallocation fails cleanly AND rolls back mtproto.conf to 201 (no split-brain)
        s23_root = self.tmp / "v4_s23"
        _run_bash(f"""
        set -euo pipefail
        export PATH="{s2_bin}:$PATH" V4_ROOT="{s23_root}"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        V4_BACKEND=nft V4_QNUM=201 V4_QNUM_MIN=201 V4_QNUM_MAX=205 V4_PORT=443
        _v4_write_conf 443
        _v4_write_lua
        _v4_write_rules_script 443
        _v4_state_save
        """, check=True)
        real_state = self.tmp / "real_state_target.conf"
        real_state.write_text("V4_QNUM='201'\n", encoding="utf-8")
        (s23_root / "etc/state.conf").unlink()
        (s23_root / "etc/state.conf").symlink_to(real_state)
        p_s23 = _run_bash(
            f'export PATH="{s2_bin}:$PATH"\nNFQ_PROC_FILE="{proc_file}" "{s23_root}/bin/v4-rules.sh" up\n',
            check=False,
        )
        self.assertNotEqual(p_s23.returncode, 0)
        self.assertIn("выполнен откат", p_s23.stdout)
        self.assertIn("--qnum=201", (s23_root / "etc/mtproto.conf").read_text(encoding="utf-8"))
        self.assertIn("QNUM='201'", (s23_root / "bin/v4-rules.sh").read_text(encoding="utf-8"))

    # ── Release 2.10.64: env override, state hygiene, Lua, orphan cleanup, lock, deferred upgrade ──
    def test_v4_hardening_override_state_lua_orphan_lock_and_status(self):
        inst = _sourceable_install_sh(self.tmp)
        mock_bin = self.tmp / "hbin"
        mock_bin.mkdir()
        for cmd in ("systemctl", "nft", "iptables", "curl", "tar", "sha256sum"):
            p = mock_bin / cmd
            p.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            p.chmod(0o755)
        flock_log = self.tmp / "flock.log"
        flock_mode = self.tmp / "flock.mode"
        flock_mode.write_text("ok", encoding="utf-8")
        (mock_bin / "flock").write_text(f"""#!/usr/bin/env bash
echo "$*" >> "{flock_log}"
[ "$(cat "{flock_mode}" 2>/dev/null)" = "busy" ] && exit 1
exit 0
""", encoding="utf-8")
        (mock_bin / "flock").chmod(0o755)

        v4_root = self.tmp / "v4_h"
        v4_empty = self.tmp / "v4_empty"
        gt_dir = self.tmp / "gt_h"
        gt_dir.mkdir()
        (gt_dir / "config.json").write_text(json.dumps({"version": "2.10.60", "mode": "lite", "port": 443, "mekofix": "v4"}), encoding="utf-8")

        script = f"""
        set -euo pipefail
        export PATH="{mock_bin}:$PATH"
        export V4_ROOT="{v4_root}"
        export V4_LOCK_FILE="{self.tmp}/v4.lock"
        export V4_DRY_RUN=1
        export V4_NO_CONFIRM=1
        export GOTELEGRAM_DIR="{gt_dir}"
        export GOTELEGRAM_CONFIG="{gt_dir}/config.json"
        source "{inst}"

        # 1. Seed nft state, then reinstall with explicit V4_BACKEND=iptables override
        mkdir -p "{v4_root}/etc"
        cat > "{v4_root}/etc/state.conf" <<'EOF'
V4_BACKEND='nft'
V4_PORT='443'
EOF
        V4_BACKEND=iptables v4_install 443
        grep -q "^V4_BACKEND='iptables'$" "{v4_root}/etc/state.conf" || exit 21
        grep -q "^BACKEND='iptables'$" "{v4_root}/bin/v4-rules.sh" || exit 22
        # Verify raw|OUTPUT in ipt_hooks has NO '! -o lo'
        ipt_show=$("{v4_root}/bin/v4-rules.sh" show)
        printf '%s\\n' "$ipt_show" | grep -q 'iptables -t raw -A OUTPUT -p tcp --sport 443 -j GT_MEKOFIX_V4_RAW' || exit 23
        printf '%s\\n' "$ipt_show" | grep -q 'iptables -t raw -A OUTPUT ! -o lo' && exit 24 || true

        # 2. Lua compliance: paws TAIL_CAP checked before rawsend head; v1 SYN+ACK checks desync.outgoing
        lua_v3=$(cat "{v4_root}/lua/mtproto.lua")
        paws_blk=$(printf '%s\\n' "$lua_v3" | awk '/if not state\\.paws_hold then/,/return VERDICT_DROP/')
        tc_line=$(printf '%s\\n' "$paws_blk" | grep -n 'TAIL_CAP' | head -1 | cut -d: -f1)
        rs_line=$(printf '%s\\n' "$paws_blk" | grep -n 'rawsend_payload_segmented(desync, head)' | head -1 | cut -d: -f1)
        [ -n "$tc_line" ] && [ -n "$rs_line" ] && [ "$tc_line" -lt "$rs_line" ] || exit 25
        V4_PROFILE=v1 _v4_write_lua "{self.tmp}/v1.lua"
        grep -q 'if desync\\.outgoing and flags == (TH_SYN + TH_ACK) then' "{self.tmp}/v1.lua" || exit 26

        # 3. State hygiene: unquoted vars load, tampered V4_UID/V4_GID sanitized, empty root resets
        cat > "{v4_root}/etc/state.conf" <<'EOF'
V4_PORT=8443
V4_QNUM=215
V4_UID='0 --exec=bad'
V4_GID='bad'
V4_DEBUG='1'
V4_ZAPRET_VER='v1.0.8'
EOF
        _v4_state_load
        [ "$V4_PORT" = "8443" ] && [ "$V4_QNUM" = "215" ] || exit 27
        [ "$V4_UID" = "65534" ] && [ "$V4_GID" = "65534" ] || exit 28
        V4_UID=0 V4_GID=0 V4_DEBUG=1 V4_ZAPRET_VER=v1.0.8
        V4_ROOT="{v4_empty}" _v4_state_load
        [ "$V4_UID" = "65534" ] && [ "$V4_GID" = "65534" ] && [ "$V4_DEBUG" = "0" ] && [ "$V4_ZAPRET_VER" = "v1.0.7" ] || exit 29
        export V4_ROOT="{v4_root}"

        # 4. _v4_with_lock re-entrancy & timeout rc=75 + V4_LAST_ERROR
        : > "{flock_log}"
        _inner() {{ _v4_with_lock true; V4_LAST_ERROR="propagated-err"; return 0; }}
        _v4_with_lock _inner
        [ "$V4_LAST_ERROR" = "propagated-err" ] || exit 30
        [ "$(wc -l < "{flock_log}" | tr -d ' ')" = "1" ] || exit 31
        echo busy > "{flock_mode}"
        rc_lock=0
        _v4_with_lock true || rc_lock=$?
        [ "$rc_lock" = "75" ] || exit 32
        [[ "$V4_LAST_ERROR" == *"таймаут"* ]] || exit 33
        echo ok > "{flock_mode}"

        # 5. Orphan cleanup: v4_stop calls _v4_kill_ours & cleans nft/ipt when v4-rules.sh missing;
        # _gt_drop_external_fix triggers v4_uninstall on orphan pid / unit / symlink unit and fails if pid persists
        kill_called=0
        ipt_purged=0
        _v4_kill_ours() {{ kill_called=1; }}
        _v4_ipt_purge() {{ ipt_purged=1; }}
        _v4_require_root() {{ return 0; }}
        rm -f "{v4_root}/bin/v4-rules.sh"
        V4_DRY_RUN=0 v4_stop >/dev/null
        [ "$kill_called" = "1" ] && [ "$ipt_purged" = "1" ] || exit 34

        uninst_cnt=0
        orphan_pid="42424"
        v4_is_active() {{ return 1; }}
        v4_is_installed() {{ return 1; }}
        _v4_rules_present() {{ return 1; }}
        _v4_pids() {{ [ -n "$orphan_pid" ] && echo "$orphan_pid" || true; }}
        v4_uninstall() {{ uninst_cnt=$((uninst_cnt + 1)); orphan_pid=""; return 0; }}
        mekofix_is_active() {{ return 1; }}
        bot_update_config_field() {{ return 0; }}
        _gt_drop_external_fix || exit 35
        [ "$uninst_cnt" = "1" ] || exit 36
        # Persistent orphan PID must fail _gt_drop_external_fix post-check
        orphan_pid="55555"
        v4_uninstall() {{ uninst_cnt=$((uninst_cnt + 1)); return 0; }}
        _gt_drop_external_fix && exit 45 || true
        orphan_pid=""
        # Symlinked unit file must also trigger v4_uninstall
        ln -sf /nonexistent/unit.service "{self.tmp}/orphan.service"
        _v4_paths() {{ V4_UNIT="{self.tmp}/orphan.service"; }}
        _gt_drop_external_fix || exit 37
        [ "$uninst_cnt" = "3" ] || exit 38

        # 6. Deferred v4_upgrade_if_needed runs OUTSIDE GT_CONFIG_LOCK_HELD, skips on locked failure, and runs for direct callers (N2)
        upg_lock_seen="unset"
        _auto_migrate_legacy_state_locked() {{ gt_migrate_normalize_mode 443; return 0; }}
        v4_is_active() {{ return 0; }}
        v4_upgrade_if_needed() {{ upg_lock_seen="${{GT_CONFIG_LOCK_HELD:-free}}:$1"; return 0; }}
        GT_CONFIG_LOCK="{self.tmp}/cfg.lock" auto_migrate_legacy_state
        [ "$upg_lock_seen" = "free:443" ] || {{ echo "BAD_DEFER:$upg_lock_seen" >&2; exit 39; }}
        upg_lock_seen="skipped"
        _auto_migrate_legacy_state_locked() {{ gt_migrate_normalize_mode 443; return 1; }}
        GT_CONFIG_LOCK="{self.tmp}/cfg.lock" auto_migrate_legacy_state && exit 46 || true
        [ "$upg_lock_seen" = "skipped" ] || {{ echo "SHOULD_SKIP_ON_FAIL:$upg_lock_seen" >&2; exit 47; }}
        upg_lock_seen="none"
        GT_CONFIG_LOCK_HELD=1 gt_migrate_normalize_mode 8443
        [ "$upg_lock_seen" = "1:8443" ] || {{ echo "DIRECT_DROPPED:$upg_lock_seen" >&2; exit 48; }}

        # 6b. _v4_journal_err skips benign 'LUA v5.1 LuaJIT' banner when real error is present
        journalctl() {{
            printf '%s\\n' "nfq_create_queue(): Operation not permitted" "LUA v5.1 LuaJIT 2.1 OpenResty"
        }}
        V4_LAST_ERROR=""
        _v4_journal_err
        [ "$V4_LAST_ERROR" = "nfq_create_queue(): Operation not permitted" ] || {{ echo "BAD_JERR:$V4_LAST_ERROR" >&2; exit 49; }}

        # 7. mekofix-status requires BOTH v4_is_active AND _v4_rules_present; emits v4_installed & v4_rules
        v4_is_installed() {{ return 0; }}
        v4_is_active() {{ return 0; }}
        _v4_rules_present() {{ return 1; }}
        st_norules=$(_bot_action_dispatch_locked --action=mekofix-status --json)
        echo "ST_NORULES=$st_norules"
        _v4_rules_present() {{ return 0; }}
        st_ok=$(_bot_action_dispatch_locked --action=mekofix-status --json)
        echo "ST_OK=$st_ok"

        # 8. mekofix-apply & v4-config surface V4_LAST_ERROR in JSON message
        gt_ensure_synfix() {{ _v4_set_err "nfq_create_queue(): Operation not permitted"; return 1; }}
        err_apply=$(_bot_action_dispatch_locked --action=mekofix-apply --version=v4 --json || true)
        echo "ERR_APPLY=$err_apply"
        v4_profile_set() {{ _v4_set_err "LUA syntax error in mtproto.lua"; return 1; }}
        err_cfg=$(_bot_action_dispatch_locked --action=v4-config --profile=v2 --json || true)
        echo "ERR_CFG=$err_cfg"
        echo "HARDENING_ALL_OK"
        """
        proc = _run_bash(script, check=True)
        self.assertIn("HARDENING_ALL_OK", proc.stdout)
        kv = {}
        for ln in proc.stdout.splitlines():
            for prefix in ("ST_NORULES=", "ST_OK=", "ERR_APPLY=", "ERR_CFG="):
                if ln.startswith(prefix):
                    kv[prefix[:-1]] = json.loads(ln[len(prefix):])
        self.assertEqual(kv["ST_NORULES"]["state"], "off")
        self.assertFalse(kv["ST_NORULES"]["v4"])
        self.assertTrue(kv["ST_NORULES"]["v4_installed"])
        self.assertFalse(kv["ST_NORULES"]["v4_rules"])
        self.assertEqual(kv["ST_NORULES"]["configured"], "v4")

        self.assertEqual(kv["ST_OK"]["state"], "on")
        self.assertTrue(kv["ST_OK"]["v4"])
        self.assertTrue(kv["ST_OK"]["v4_installed"])
        self.assertTrue(kv["ST_OK"]["v4_rules"])

        self.assertEqual(kv["ERR_APPLY"]["status"], "error")
        self.assertIn("nfq_create_queue(): Operation not permitted", kv["ERR_APPLY"]["message"])
        self.assertEqual(kv["ERR_CFG"]["status"], "error")
        self.assertIn("LUA syntax error in mtproto.lua", kv["ERR_CFG"]["message"])

        # S1: v4_install preserves V4_QNUM reallocated by ExecStartPre (v4-rules.sh up) during systemctl enable --now
        s1_root = self.tmp / "v4_s1"
        s1_unit_dir = self.tmp / "s1_units"
        s1_unit_dir.mkdir()
        s1_proc = _run_bash(f"""
        set -euo pipefail
        export PATH="{mock_bin}:$PATH"
        export V4_ROOT="{s1_root}"
        export V4_LOCK_FILE="{self.tmp}/s1.lock"
        export V4_DRY_RUN=0
        export V4_NO_CONFIRM=1
        export V4_BACKEND=nft
        export V4_SYSCTL_FILE_OVERRIDE="{self.tmp}/s1_sysctl.conf"
        export V4_MODULES_FILE_OVERRIDE="{self.tmp}/s1_mod.conf"
        source "{ROOT}/lib/common.sh"
        source "{ROOT}/lib/mekofix_v4.sh"
        _v4_require_root() {{ return 0; }}
        _v4_foreign_found() {{ return 1; }}
        _v4_find_free_queue() {{ echo "201"; }}
        _v4_download_bundle() {{ mkdir -p "$V4_BIN_DIR" "$V4_LUA_DIR" "$V4_ETC_DIR"; printf '#!/usr/bin/env bash\\nexit 0\\n' > "$V4_BIN"; chmod 755 "$V4_BIN"; return 0; }}
        _v4_kernel_apply() {{ return 0; }}
        _v4_write_unit() {{ V4_UNIT="{s1_unit_dir}/$V4_SERVICE"; printf '[Unit]\\n' > "$V4_UNIT"; return 0; }}
        _v4_validate_staged() {{ return 0; }}
        v4_is_active() {{ return 0; }}
        _v4_rules_present() {{ return 0; }}
        _v4_queue_in_use() {{ [ "$1" = "203" ]; }}
        sleep() {{ return 0; }}
        systemctl() {{
            if [ "${{1:-}}" = "enable" ]; then
                # Simulate ExecStartPre=v4-rules.sh up reallocating busy 201 -> 203
                sed -i.bak "s/^V4_QNUM=.*/V4_QNUM='203'/" "$V4_STATE"
                rm -f "$V4_STATE.bak"
            fi
            return 0
        }}
        v4_install 443
        echo "S1_QNUM=$V4_QNUM"
        """, check=True)
        self.assertIn("S1_QNUM=203", s1_proc.stdout)
        self.assertIn("V4_QNUM='203'", (s1_root / "etc/state.conf").read_text(encoding="utf-8"))
        self.assertNotIn("V4_QNUM='201'", (s1_root / "etc/state.conf").read_text(encoding="utf-8"))

        # N1: _v4_set_err produces valid UTF-8 even under LC_ALL=C on macOS /bin/bash 3.2
        n1_proc = subprocess.run(
            ["/bin/bash", "-c", f'export LC_ALL=C; source "{ROOT}/lib/mekofix_v4.sh"; _v4_set_err "a$(printf "я%.0s" {{1..100}})"; printf "%s" "$V4_LAST_ERROR"'],
            capture_output=True,
            timeout=10,
            check=True,
        )
        decoded = n1_proc.stdout.decode("utf-8")
        self.assertTrue(decoded.startswith("aяяя"))
        self.assertLessEqual(len(n1_proc.stdout), 180)


if __name__ == "__main__":
    unittest.main()
