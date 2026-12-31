import json
import os
import re
import stat
import subprocess
import tempfile
import textwrap
import tomllib
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_bash(script: str, env_extra: dict[str, str] | None = None, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["bash", "-u", "-c", script],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def install_sh_sourcer(tmp_dir: Path) -> Path:
    """Create a sourceable copy of install.sh with the trailing main invocation stripped."""
    src = (ROOT / "install.sh").read_text(encoding="utf-8")
    lines = src.splitlines()
    assert lines[-1].strip() == 'main "$@"', lines[-5:]
    # Symlink repo lib/ next to install_funcs.sh so SCRIPT_DIR resolves lib/*.sh.
    lib_link = tmp_dir / "lib"
    if not lib_link.exists():
        lib_link.symlink_to(ROOT / "lib")
    # Strip trailing `--selftest` / `main "$@"` tail so bash can safely `source` all functions.
    cut = src.rindex("# --selftest:")
    helper_path = tmp_dir / "install_funcs.sh"
    helper_path.write_text(src[:cut], encoding="utf-8")
    return helper_path


class WebProxyConfigFixesTests(unittest.TestCase):
    def test_generate_telemt_toml_writes_complete_web_config_atomically(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            etc = tmp / "etc" / "telemt"
            etc.mkdir(parents=True)
            cfg_toml = etc / "config.toml"
            gt_cfg = tmp / "opt" / "gotelegram" / "config.json"
            gt_cfg.parent.mkdir(parents=True)
            gt_cfg.write_text(
                json.dumps({
                    "mode": "pro",
                    "domain": "example.com",
                    "web_enabled": True,
                    "web_host": "web.example.com",
                    "web_carrier": "https",
                }),
                encoding="utf-8",
            )
            cfg_toml.write_text(
                textwrap.dedent("""\
                    [access.users]
                    main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                    bob = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

                    [access.user_max_unique_ips]
                    bob = 3
                """),
                encoding="utf-8",
            )

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            mv_log = tmp / "mv.log"
            # Wrap mv to capture EVERY atomic intermediate file written onto cfg_toml.
            mv_bin = bin_dir / "mv"
            mv_bin.write_text(
                textwrap.dedent(f"""\
                    #!/usr/bin/env bash
                    src="${{@: -2:1}}"
                    dst="${{@: -1:1}}"
                    if [ "$dst" = "{cfg_toml}" ] && [ -f "$src" ]; then
                        cp "$src" "{tmp}/captured_$(wc -l < "{mv_log}" 2>/dev/null || echo 0).toml"
                        echo "$src -> $dst" >> "{mv_log}"
                    fi
                    exec /bin/mv "$@"
                """),
                encoding="utf-8",
            )
            mv_bin.chmod(0o755)
            ip_bin = bin_dir / "ip"
            ip_bin.write_text("#!/usr/bin/env bash\necho '1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10 uid 0'\n", encoding="utf-8")
            ip_bin.chmod(0o755)
            telemt_bin = bin_dir / "telemt"
            telemt_bin.write_text("#!/usr/bin/env bash\necho 'telemt 3.5.17'\n", encoding="utf-8")
            telemt_bin.chmod(0o755)

            script = textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TELEMT_BIN="{telemt_bin}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{cfg_toml}"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt_config.sh"
                get_server_ip() {{ echo "203.0.113.10"; }}
                generate_telemt_toml "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" 443 pro example.com 8443 "{cfg_toml}"
                validate_telemt_config "{cfg_toml}"
            """)
            res = run_bash(script)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            # Exactly ONE atomic mv touched config.toml (no incomplete multi-step writes).
            mv_entries = mv_log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(mv_entries), 1, mv_entries)

            parsed = tomllib.loads(cfg_toml.read_text(encoding="utf-8"))
            self.assertEqual(set(parsed["access"]["users"].keys()), {"main", "bob"})
            self.assertEqual(parsed["access"]["user_max_unique_ips"]["bob"], 3)
            self.assertTrue(parsed["web"]["enabled"])
            self.assertEqual(parsed["web"]["limits"]["max_profiles"], 4096)
            web_listeners = [l for l in parsed["server"]["listeners"] if l.get("transport") == "web"]
            self.assertEqual(len(web_listeners), 1)
            profiles = parsed["web"]["vhosts"][0]["profiles"]
            self.assertEqual([p["user"] for p in profiles], ["main", "bob"])

    def test_replace_telemt_users_block_syncs_profiles_before_mv_and_rejects_empty_web(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            cfg_toml = tmp / "config.toml"
            cfg_toml.write_text(
                textwrap.dedent("""\
                    [general]
                    use_middle_proxy = true

                    [server]
                    port = 443

                    [[server.listeners]]
                    ip = "0.0.0.0"
                    port = 443

                    [[server.listeners]]
                    ip = "127.0.0.1"
                    port = 18080
                    transport = "web"
                    web_trusted_proxy_cidrs = ["127.0.0.1/32"]

                    [censorship]
                    tls_domain = "example.com"

                    [access.users]
                    main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                    alice = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

                    [web]
                    enabled = true
                    carrier = "https"

                    [web.limits]
                    max_profiles = 4096

                    [[web.vhosts]]
                    host = "web.example.com"
                    public_addr = "203.0.113.10:443"

                    [[web.vhosts.profiles]]
                    user = "main"
                    secret_mode = "dd"

                    [[web.vhosts.profiles]]
                    user = "alice"
                    secret_mode = "dd"
                """),
                encoding="utf-8",
            )
            res = run_bash(textwrap.dedent(f"""\
                export TELEMT_CONFIG="{cfg_toml}"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt_config.sh"
                new_users=$'main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"\ncarol = "cccccccccccccccccccccccccccccccc"'
                replace_telemt_users_block "$new_users" "{cfg_toml}"
                validate_telemt_config "{cfg_toml}"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            parsed = tomllib.loads(cfg_toml.read_text(encoding="utf-8"))
            self.assertEqual(
                [p["user"] for p in parsed["web"]["vhosts"][0]["profiles"]],
                ["main", "carol"],
            )

            # Empty users while [[web.vhosts]] exists must fail and leave existing config intact.
            before = cfg_toml.read_text(encoding="utf-8")
            bad = run_bash(textwrap.dedent(f"""\
                export TELEMT_CONFIG="{cfg_toml}"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt_config.sh"
                replace_telemt_users_block "# comment only" "{cfg_toml}"
            """))
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(cfg_toml.read_text(encoding="utf-8"), before)

    def test_validate_telemt_config_rejects_broken_web_invariants(self):
        base = textwrap.dedent("""\
            [server]
            port = 443

            [[server.listeners]]
            ip = "0.0.0.0"
            port = 443

            [[server.listeners]]
            ip = "127.0.0.1"
            port = 18080
            transport = "web"
            web_trusted_proxy_cidrs = ["127.0.0.1/32"]

            [censorship]
            tls_domain = "example.com"

            [access.users]
            main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

            [web]
            enabled = true
            carrier = "https"

            [[web.vhosts]]
            host = "example.com"
            public_addr = "203.0.113.10:443"

            [[web.vhosts.profiles]]
            user = "main"
            secret_mode = "dd"
        """)
        with tempfile.TemporaryDirectory() as raw:
            p = Path(raw) / "config.toml"

            def check(txt: str) -> subprocess.CompletedProcess[str]:
                p.write_text(txt, encoding="utf-8")
                return run_bash(
                    f'source "{ROOT}/lib/common.sh"; source "{ROOT}/lib/telemt_config.sh"; validate_telemt_config "{p}"'
                )

            self.assertEqual(check(base).returncode, 0)
            # 1) Empty profiles
            no_prof = base.replace('[[web.vhosts.profiles]]\nuser = "main"\nsecret_mode = "dd"\n', "")
            self.assertNotEqual(check(no_prof).returncode, 0)
            # 2) Missing transport = "web"
            no_tr = base.replace('transport = "web"\n', "")
            self.assertNotEqual(check(no_tr).returncode, 0)
            # 3) Profile references missing user
            ghost = base.replace('user = "main"', 'user = "ghost"')
            self.assertNotEqual(check(ghost).returncode, 0)
            # 4) Exceeds default 32 max_profiles when [web.limits] absent
            many = base + '\n'.join(
                '[[web.vhosts.profiles]]\nuser = "main"\nsecret_mode = "dd"' for _ in range(33)
            )
            self.assertNotEqual(check(many).returncode, 0)

    def test_nginx_limits_single_line_events_and_stream_map_bucket(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            stream_dir = tmp / "stream-conf.d"
            stream_dir.mkdir()
            ng_main = tmp / "nginx.conf"
            ng_main.write_text(
                textwrap.dedent(f"""\
                    user www-data;
                    worker_processes auto;
                    events {{ worker_connections 768; }}
                    http {{
                        map_hash_bucket_size 64;
                    }}
                    stream {{
                        include {stream_dir}/*.conf;
                    }}
                """),
                encoding="utf-8",
            )
            stream_conf = stream_dir / "gotelegram-web-front.conf"
            s443_conf = stream_dir / "gotelegram-shared443.conf"

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            nginx_bin = bin_dir / "nginx"
            nginx_bin.write_text('#!/usr/bin/env bash\necho "nginx version: nginx/1.24.0 --with-stream" >&2\n', encoding="utf-8")
            nginx_bin.chmod(0o755)

            long_host = "very-long-web-subdomain-name." + ("a" * 50) + "." + ("b" * 50) + ".example.com"
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export NGINX_MAIN_CONF="{ng_main}"
                export WEB_FRONT_STREAM_CONF="{stream_conf}"
                export SHARED443_STREAM_CONF="{s443_conf}"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/shared443.sh"
                source "{ROOT}/lib/website.sh"
                shared443_install_stream_module() {{ return 0; }}
                web_front_write_stream_config "{long_host}"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            ng_text = ng_main.read_text(encoding="utf-8")
            # Must NOT duplicate worker_connections directive inside single-line events { ... }
            self.assertEqual(ng_text.count("worker_connections"), 1, ng_text)
            self.assertIn("worker_connections 16384;", ng_text)
            self.assertIn("worker_rlimit_nofile 65535;", ng_text)
            # map_hash_bucket_size inside http {} must NOT suppress stream map_hash_bucket_size!
            sc_text = stream_conf.read_text(encoding="utf-8")
            self.assertIn("map_hash_bucket_size 256;", sc_text)

            # Adding map_hash_bucket_size directly inside stream {} must suppress duplicate in stream_conf.
            ng_main.write_text(ng_text.replace("stream {\n", "stream {\n    map_hash_bucket_size 128;\n"), encoding="utf-8")
            res2 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export NGINX_MAIN_CONF="{ng_main}"
                export WEB_FRONT_STREAM_CONF="{stream_conf}"
                export SHARED443_STREAM_CONF="{s443_conf}"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/shared443.sh"
                source "{ROOT}/lib/website.sh"
                shared443_install_stream_module() {{ return 0; }}
                web_front_write_stream_config "web.example.com"
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            self.assertNotIn("map_hash_bucket_size", stream_conf.read_text(encoding="utf-8"))

    def test_shared443_detect_nginx_stream_checks_module_load(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            ng_main = tmp / "nginx.conf"
            ng_main.write_text("events {}\nhttp {}\n", encoding="utf-8")
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            (bin_dir / "nginx").write_text(
                textwrap.dedent("""\
                    #!/usr/bin/env bash
                    if [ "${1:-}" = "-V" ]; then
                        echo "configure arguments: --with-stream=dynamic" >&2
                    fi
                """),
                encoding="utf-8",
            )
            (bin_dir / "nginx").chmod(0o755)
            # Even with --with-stream=dynamic and no ngx_stream_module in nginx -T or load_module, detect must return 1.
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export NGINX_MAIN_CONF="{ng_main}"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/shared443.sh"
                shared443_detect_nginx_stream
            """))
            self.assertNotEqual(res.returncode, 0)

    def test_web_apply_locked_rc2_restores_nginx_snapshot_without_touching_telemt(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            inst_funcs = install_sh_sourcer(tmp)
            etc = tmp / "etc" / "telemt"
            etc.mkdir(parents=True)
            telemt_cfg = etc / "config.toml"
            orig_toml = textwrap.dedent("""\
                [server]
                port = 443

                [censorship]
                tls_domain = "example.com"

                [access.users]
                main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            """)
            telemt_cfg.write_text(orig_toml, encoding="utf-8")

            gt_cfg = tmp / "opt" / "gotelegram" / "config.json"
            gt_cfg.parent.mkdir(parents=True)
            gt_cfg.write_text(
                json.dumps({
                    "mode": "pro",
                    "domain": "example.com",
                    "web_enabled": True,
                    "web_host": "web.example.com",
                    "web_carrier": "https",
                }),
                encoding="utf-8",
            )

            ng_dir = tmp / "nginx"
            (ng_dir / "sites-available").mkdir(parents=True)
            (ng_dir / "sites-enabled").mkdir(parents=True)
            (ng_dir / "stream-conf.d").mkdir(parents=True)
            ng_main = ng_dir / "nginx.conf"
            orig_ng_main = "worker_processes 1;\nevents { worker_connections 512; }\n"
            ng_main.write_text(orig_ng_main, encoding="utf-8")
            site_conf = ng_dir / "sites-available" / "gotelegram"
            orig_site = "# original working site config\n"
            site_conf.write_text(orig_site, encoding="utf-8")
            site_link = ng_dir / "sites-enabled" / "gotelegram"
            site_link.symlink_to(site_conf)
            stream_conf = ng_dir / "stream-conf.d" / "gotelegram-web-front.conf"

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            calls = tmp / "calls.log"
            (bin_dir / "nginx").write_text(
                textwrap.dedent(f"""\
                    #!/usr/bin/env bash
                    if [ "${{1:-}}" = "-t" ]; then
                        echo "nginx: [emerg] simulated syntax failure" >&2
                        exit 1
                    fi
                    echo "nginx version: nginx/1.24.0 --with-stream" >&2
                """),
                encoding="utf-8",
            )
            (bin_dir / "nginx").chmod(0o755)
            (bin_dir / "systemctl").write_text(
                f'#!/usr/bin/env bash\necho "systemctl $*" >> "{calls}"\nexit 0\n',
                encoding="utf-8",
            )
            (bin_dir / "systemctl").chmod(0o755)
            telemt_bin = bin_dir / "telemt"
            telemt_bin.write_text("#!/usr/bin/env bash\necho 'telemt 3.5.17'\n", encoding="utf-8")
            telemt_bin.chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TELEMT_BIN="{telemt_bin}"
                export GOTELEGRAM_DIR="{gt_cfg.parent}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{telemt_cfg}"
                export NGINX_MAIN_CONF="{ng_main}"
                export NGINX_SITE_CONF="{site_conf}"
                export NGINX_SITE_LINK="{site_link}"
                export WEB_FRONT_STREAM_CONF="{stream_conf}"
                export SHARED443_STREAM_CONF="{ng_dir}/stream-conf.d/gotelegram-shared443.conf"
                export LOG_FILE="{tmp}/install.log"
                source "{inst_funcs}"
                get_server_ip() {{ echo "203.0.113.10"; }}
                shared443_install_stream_module() {{ return 0; }}
                shared443_ensure_nginx_include() {{ printf '\nstream {{\n    include {ng_dir}/stream-conf.d/*.conf;\n}}\n' >> "{ng_main}"; }}
                restart_telemt() {{ echo "restart_telemt" >> "{calls}"; return 0; }}
                _web_apply_locked
                echo "RC=$?"
            """))
            self.assertIn("RC=2", res.stdout, res.stdout + res.stderr)
            self.assertIn("simulated syntax failure", res.stderr)
            # telemt config must NEVER have been mutated and restart/stop must NOT have fired!
            self.assertEqual(telemt_cfg.read_text(encoding="utf-8"), orig_toml)
            call_log = calls.read_text(encoding="utf-8") if calls.exists() else ""
            self.assertNotIn("restart_telemt", call_log)
            self.assertNotIn("systemctl stop", call_log)
            # nginx main conf, site conf, symlink, and absent stream conf must all be rolled back!
            self.assertEqual(ng_main.read_text(encoding="utf-8"), orig_ng_main)
            self.assertEqual(site_conf.read_text(encoding="utf-8"), orig_site)
            self.assertFalse(stream_conf.exists())

    def test_web_apply_locked_stops_active_telemt_before_listener_change(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            inst_funcs = install_sh_sourcer(tmp)
            etc = tmp / "etc" / "telemt"
            etc.mkdir(parents=True)
            telemt_cfg = etc / "config.toml"
            telemt_cfg.write_text(
                textwrap.dedent("""\
                    [server]
                    port = 443

                    [[server.listeners]]
                    ip = "0.0.0.0"
                    port = 443

                    [censorship]
                    tls_domain = "example.com"

                    [access.users]
                    main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                """),
                encoding="utf-8",
            )
            gt_cfg = tmp / "opt" / "gotelegram" / "config.json"
            gt_cfg.parent.mkdir(parents=True)
            gt_cfg.write_text(
                json.dumps({
                    "mode": "pro",
                    "domain": "example.com",
                    "web_enabled": True,
                    "web_host": "web.example.com",
                    "web_carrier": "https",
                }),
                encoding="utf-8",
            )

            ng_dir = tmp / "nginx"
            (ng_dir / "sites-available").mkdir(parents=True)
            (ng_dir / "sites-enabled").mkdir(parents=True)
            (ng_dir / "stream-conf.d").mkdir(parents=True)
            ng_main = ng_dir / "nginx.conf"
            ng_main.write_text("worker_processes 1;\nevents { worker_connections 512; }\n", encoding="utf-8")
            site_conf = ng_dir / "sites-available" / "gotelegram"
            site_link = ng_dir / "sites-enabled" / "gotelegram"
            stream_conf = ng_dir / "stream-conf.d" / "gotelegram-web-front.conf"

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            calls = tmp / "calls.log"
            (bin_dir / "nginx").write_text(
                '#!/usr/bin/env bash\n[ "${1:-}" = "-V" ] && echo "--with-stream" >&2\nexit 0\n',
                encoding="utf-8",
            )
            (bin_dir / "nginx").chmod(0o755)
            # Fail if stop happens AFTER transport = "web" is already written into config.toml
            (bin_dir / "systemctl").write_text(
                textwrap.dedent(f"""\
                    #!/usr/bin/env bash
                    echo "systemctl $*" >> "{calls}"
                    if [ "${{1:-}}" = "stop" ] && [ "${{2:-}}" = "telemt" ]; then
                        if grep -q '^transport = "web"' "{telemt_cfg}" 2>/dev/null; then
                            echo "STOP_AFTER_TOML_WRITE" >> "{calls}"
                        else
                            echo "STOP_BEFORE_TOML_WRITE" >> "{calls}"
                        fi
                    fi
                    exit 0
                """),
                encoding="utf-8",
            )
            (bin_dir / "systemctl").chmod(0o755)
            telemt_bin = bin_dir / "telemt"
            telemt_bin.write_text("#!/usr/bin/env bash\necho 'telemt 3.5.17'\n", encoding="utf-8")
            telemt_bin.chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TELEMT_BIN="{telemt_bin}"
                export GOTELEGRAM_DIR="{gt_cfg.parent}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{telemt_cfg}"
                export NGINX_MAIN_CONF="{ng_main}"
                export NGINX_SITE_CONF="{site_conf}"
                export NGINX_SITE_LINK="{site_link}"
                export WEB_FRONT_STREAM_CONF="{stream_conf}"
                export SHARED443_STREAM_CONF="{ng_dir}/stream-conf.d/gotelegram-shared443.conf"
                export LOG_FILE="{tmp}/install.log"
                source "{inst_funcs}"
                get_server_ip() {{ echo "203.0.113.10"; }}
                shared443_install_stream_module() {{ return 0; }}
                shared443_ensure_nginx_include() {{ printf '\nstream {{\n    include {ng_dir}/stream-conf.d/*.conf;\n}}\n' >> "{ng_main}"; }}
                _web_front_nginx_on_443() {{ return 0; }}
                restart_telemt() {{ echo "restart_telemt" >> "{calls}"; return 0; }}
                _web_apply_locked
                echo "RC=$?"
            """))
            self.assertIn("RC=0", res.stdout, res.stdout + res.stderr)
            call_log = calls.read_text(encoding="utf-8")
            self.assertIn("STOP_BEFORE_TOML_WRITE", call_log)
            self.assertNotIn("STOP_AFTER_TOML_WRITE", call_log)
            self.assertIn("restart_telemt", call_log)
            parsed = tomllib.loads(telemt_cfg.read_text(encoding="utf-8"))
            self.assertTrue(parsed["web"]["enabled"])
            self.assertEqual([p["user"] for p in parsed["web"]["vhosts"][0]["profiles"]], ["main"])


class StatsSnapshotFixesTests(unittest.TestCase):
    def test_stats_collect_purges_legacy_snapshots_and_leaves_no_tmp_or_snap_files(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            stats_dir = tmp / "run_gt"
            snap_dir = stats_dir / "snapshots"
            snap_dir.mkdir(parents=True)
            for i in range(10):
                (snap_dir / f"snap_20261101000{i}.json").write_text('{"ts":1}', encoding="utf-8")

            opt_dir = tmp / "opt_gt"
            opt_dir.mkdir()
            cfg = opt_dir / "config.json"
            cfg.write_text(json.dumps({"port": 443, "stats_enabled": True}), encoding="utf-8")
            telemt_cfg = tmp / "config.toml"
            telemt_cfg.write_text('[server]\nport = 443\n[access.users]\nmain = "aa"\n', encoding="utf-8")

            work_tmp = tmp / "work_tmp"
            work_tmp.mkdir()
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            (bin_dir / "iptables").write_text(
                textwrap.dedent("""\
                    #!/usr/bin/env bash
                    case "${1:-}" in
                        -S) echo "-A GOTELEGRAM_STATS -p tcp -m tcp --dport 443"; echo "-A GOTELEGRAM_STATS -i lo -p tcp -m tcp --dport 8443" ;;
                        -L)
                            if [ "${2:-}" = "GOTELEGRAM_STATS" ] && [ "${3:-}" = "-v" ]; then
                                echo "10 12345 tcp dpt:443"
                                echo "2 456 all lo tcp dpt:8443"
                            fi ;;
                    esac
                    exit 0
                """),
                encoding="utf-8",
            )
            (bin_dir / "iptables").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TMPDIR="{work_tmp}"
                export STATS_DIR="{stats_dir}"
                export SNAPSHOTS_DIR="{snap_dir}"
                export CURRENT_SNAPSHOT="{stats_dir}/stats_current.json"
                export HISTORY_FILE="{opt_dir}/stats_history.csv"
                export USER_HISTORY_FILE="{opt_dir}/user_stats_history.csv"
                export CONFIG_FILE="{cfg}"
                export TELEMT_CONFIG_FILE="{telemt_cfg}"
                export TELEMT_CONFIG="{telemt_cfg}"
                source "{ROOT}/lib/stats.sh"
                stats_init
                stats_collect
                stats_collect
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertFalse(snap_dir.exists())
            self.assertEqual(list(stats_dir.rglob("snap_*.json")), [])
            self.assertEqual(list(work_tmp.iterdir()), [])
            cur = json.loads((stats_dir / "stats_current.json").read_text(encoding="utf-8"))
            self.assertEqual(cur["proxy_bytes"], 12345)
            self.assertEqual(cur["site_bytes"], 456)


class MeInitShared443AndMekoV4FixesTests(unittest.TestCase):
    def test_generate_telemt_toml_sets_nat_ip_only_behind_nat(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            ip_bin = bin_dir / "ip"

            # 1) Behind NAT: private src 10.0.1.5 + public IP 203.0.113.55
            ip_bin.write_text("#!/usr/bin/env bash\necho '1.1.1.1 via 10.0.1.1 dev eth0 src 10.0.1.5 uid 0'\n", encoding="utf-8")
            ip_bin.chmod(0o755)
            out1 = tmp / "nat.toml"
            res1 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt_config.sh"
                get_server_ip() {{ echo "203.0.113.55"; }}
                generate_telemt_toml "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" 443 lite google.com 443 "{out1}"
            """))
            self.assertEqual(res1.returncode, 0, res1.stdout + res1.stderr)
            parsed1 = tomllib.loads(out1.read_text(encoding="utf-8"))
            self.assertEqual(parsed1["general"].get("middle_proxy_nat_ip"), "203.0.113.55")

            # 2) Direct public IP: no middle_proxy_nat_ip emitted
            ip_bin.write_text("#!/usr/bin/env bash\necho '1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.55 uid 0'\n", encoding="utf-8")
            out2 = tmp / "direct.toml"
            res2 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt_config.sh"
                get_server_ip() {{ echo "203.0.113.55"; }}
                generate_telemt_toml "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" 443 lite google.com 443 "{out2}"
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            parsed2 = tomllib.loads(out2.read_text(encoding="utf-8"))
            self.assertNotIn("middle_proxy_nat_ip", parsed2["general"])

    def test_shared443_sync_telemt_if_active_preserves_bind_and_public_port(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            cfg_toml = tmp / "config.toml"
            s443_cfg = tmp / "shared443.json"
            s443_cfg.write_text(
                json.dumps({"enabled": True, "public_port": 443, "telemt_target": "127.0.0.1:7443"}),
                encoding="utf-8",
            )
            res = run_bash(textwrap.dedent(f"""\
                export TELEMT_CONFIG="{cfg_toml}"
                export SHARED443_CONFIG="{s443_cfg}"
                export SHARED443_STREAM_CONF="{tmp}/shared443.conf"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt_config.sh"
                source "{ROOT}/lib/shared443.sh"
                generate_telemt_toml "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" 7443 pro example.com 8443 "{cfg_toml}"
                shared443_sync_telemt_if_active
                validate_telemt_config "{cfg_toml}"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            parsed = tomllib.loads(cfg_toml.read_text(encoding="utf-8"))
            self.assertEqual(parsed["server"]["port"], 7443)
            self.assertEqual(parsed["general"]["links"]["public_port"], 443)
            self.assertEqual(parsed["server"]["listeners"][0]["ip"], "127.0.0.1")
            self.assertEqual(parsed["server"]["listeners"][0]["port"], 7443)

    def test_telemt_check_me_init_hint_warns_on_degraded_me(self):
        with tempfile.TemporaryDirectory() as raw:
            bin_dir = Path(raw) / "bin"
            bin_dir.mkdir()
            (bin_dir / "curl").write_text(
                '#!/usr/bin/env bash\necho \'{"ok":true,"data":{"degraded":true,"me":{"status":"failed","last_error":"All ME servers for DC failed at init: ME NAT source observation is unavailable or expired"}}}\'\n',
                encoding="utf-8",
            )
            (bin_dir / "curl").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                source "{ROOT}/lib/common.sh"
                source "{ROOT}/lib/telemt.sh"
                _telemt_check_me_init_hint
            """))
            self.assertEqual(res.returncode, 0)
            self.assertIn("ME-пул деградирован", res.stderr)
            self.assertIn("middle_proxy_nat_ip", res.stderr)

    def test_mekofix_v4_excludes_loopback_pins_v107_and_fixes_lua(self):
        with tempfile.TemporaryDirectory() as raw:
            v4_root = Path(raw) / "v4"
            v4_root.mkdir()
            res = run_bash(textwrap.dedent(f"""\
                export V4_ROOT="{v4_root}"
                source "{ROOT}/lib/mekofix_v4.sh"
                echo "VER=$V4_ZAPRET_VER"
                echo "SHA_X86=$(_v4_pinned_sha v1.0.7 linux-x86_64)"
                echo "SHA_ARM=$(_v4_pinned_sha v1.0.7 linux-arm64)"
                _v4_write_conf 443
                V4_PROFILE=v3 _v4_write_lua
                cp "$V4_LUA" "{v4_root}/lua/mtproto_v3.lua"
                V4_PROFILE=v1 _v4_write_lua
                V4_BACKEND=nft _v4_write_rules_script 443
                echo "===NFT==="
                "$V4_RULES" show
                V4_BACKEND=iptables _v4_write_rules_script 443
                echo "===IPT==="
                "$V4_RULES" show
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = res.stdout
            self.assertIn("VER=v1.0.7", out)
            self.assertIn("SHA_X86=4bb2634f0266bcc3cbe5988f4fc8c5e824649dd11edc418e71a415096c2505b0", out)
            self.assertIn("SHA_ARM=ca522241267acc290259bce7ef8c99a2f37c5665d63c9f37226f9d14b9805243", out)

            nft_part = out.split("===NFT===")[1].split("===IPT===")[0]
            ipt_part = out.split("===IPT===")[1]
            self.assertEqual(nft_part.count('oifname "lo" return'), 3, nft_part)
            self.assertEqual(nft_part.count('iifname "lo" return'), 1, nft_part)
            self.assertIn("iptables -t raw -A OUTPUT -p tcp --dport 443 -j GT_MEKOFIX_V4_RAW", ipt_part)
            self.assertIn("iptables -t mangle -A OUTPUT ! -o lo -p tcp --dport 443", ipt_part)
            self.assertIn("iptables -t mangle -A PREROUTING ! -i lo -p tcp --dport 443", ipt_part)
            self.assertIn("iptables -t mangle -A POSTROUTING ! -o lo -p tcp --sport 443", ipt_part)

            conf_txt = (v4_root / "etc" / "mtproto.conf").read_text(encoding="utf-8")
            self.assertFalse(conf_txt.strip().endswith("--new"), conf_txt)

            v3_lua = (v4_root / "lua" / "mtproto_v3.lua").read_text(encoding="utf-8")
            self.assertIn("if n == 8 and o[8] and o[8].kind == 0 then n = 7 end", v3_lua)
            self.assertIn("function paws(ctx, desync)", v3_lua)

            lua_txt = (v4_root / "lua" / "mtproto.lua").read_text(encoding="utf-8")
            self.assertIn("if flags == TH_SYN and not desync.outgoing then", lua_txt)
            self.assertIn("local saved_badsum = desync.arg[\"badsum\"]", lua_txt)
            self.assertIn("desync.arg[\"badsum\"] = saved_badsum", lua_txt)
            self.assertIn("if not rawsend_payload_segmented(desync, first) then", lua_txt)

    def test_auto_migrate_preserves_shared443_cleans_snapshots_and_restarts_stats(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            inst_funcs = install_sh_sourcer(tmp)
            gt_dir = tmp / "opt" / "gotelegram"
            gt_dir.mkdir(parents=True)
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(
                json.dumps({
                    "version": "2.7.16",
                    "mode": "pro",
                    "domain": "example.com",
                    "port": 443,
                    "secret": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "telemt_version": "recommended",
                    "preset_id": 4,
                    "tls_protocols": "TLSv1.2",
                    "tls12_forced": True,
                }),
                encoding="utf-8",
            )
            etc = tmp / "etc" / "telemt"
            etc.mkdir(parents=True)
            telemt_cfg = etc / "config.toml"
            telemt_cfg.write_text(
                textwrap.dedent("""\
                    [general]
                    use_middle_proxy = true

                    [general.links]
                    public_port = 443

                    [server]
                    port = 7443

                    [[server.listeners]]
                    ip = "127.0.0.1"
                    port = 7443

                    [censorship]
                    tls_domain = "example.com"
                    mask_port = 8443

                    [access.users]
                    main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                    bob = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
                """),
                encoding="utf-8",
            )
            s443_cfg = gt_dir / "shared443.json"
            s443_cfg.write_text(
                json.dumps({"enabled": True, "public_port": 443, "telemt_target": "127.0.0.1:7443"}),
                encoding="utf-8",
            )
            stats_dir = tmp / "run_gt"
            snap_dir = stats_dir / "snapshots"
            snap_dir.mkdir(parents=True)
            (snap_dir / "snap_202611010000.json").write_text("{}", encoding="utf-8")

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            calls = tmp / "sys.log"
            (bin_dir / "systemctl").write_text(
                textwrap.dedent(f"""\
                    #!/usr/bin/env bash
                    echo "$*" >> "{calls}"
                    exit 0
                """),
                encoding="utf-8",
            )
            (bin_dir / "systemctl").chmod(0o755)
            (bin_dir / "nginx").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "nginx").chmod(0o755)
            (bin_dir / "ip").write_text("#!/usr/bin/env bash\necho '1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10'\n", encoding="utf-8")
            (bin_dir / "ip").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export GOTELEGRAM_DIR="{gt_dir}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{telemt_cfg}"
                export SHARED443_CONFIG="{s443_cfg}"
                export SHARED443_STREAM_CONF="{tmp}/shared443.conf"
                export WEBSITE_ROOT="{tmp}/www"
                export STATS_DIR="{stats_dir}"
                export LOG_FILE="{tmp}/install.log"
                source "{inst_funcs}"
                confirm() {{ return 0; }}
                snapshot_preupgrade_state() {{ return 0; }}
                detect_deployed_template_id() {{ echo ""; }}
                detect_template_source() {{ echo ""; }}
                gt_migrate_rescue_warp_middleproxy() {{ return 0; }}
                gt_migrate_bump_ip_limit_one() {{ return 0; }}
                gt_migrate_normalize_mode() {{ return 0; }}
                tls12_force_on_upgrade() {{ return 0; }}
                apply_network_sysctl() {{ return 0; }}
                dns_resolver_tune() {{ return 0; }}
                apply_log_hygiene() {{ return 0; }}
                metrics_install_timer() {{ return 0; }}
                acme_webroot_prepare() {{ return 0; }}
                edgeips_ssh_notify() {{ return 0; }}
                restart_telemt() {{ echo "restart_telemt" >> "{calls}"; return 0; }}
                _auto_migrate_legacy_state_locked
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertFalse(snap_dir.exists())
            sys_log = calls.read_text(encoding="utf-8")
            self.assertIn("restart gotelegram-stats.service", sys_log)
            parsed = tomllib.loads(telemt_cfg.read_text(encoding="utf-8"))
            self.assertEqual(parsed["server"]["port"], 7443)
            self.assertEqual(parsed["general"]["links"]["public_port"], 443)
            self.assertEqual(parsed["server"]["listeners"][0]["ip"], "127.0.0.1")
            self.assertEqual(parsed["server"]["listeners"][0]["port"], 7443)
            self.assertEqual(set(parsed["access"]["users"].keys()), {"main", "bob"})
            cfg_after = json.loads(gt_cfg.read_text(encoding="utf-8"))
            self.assertEqual(cfg_after["port"], 443)


class TestZapret2V4Experimental(unittest.TestCase):
    def test_v4_profiles_ios_syntax_and_iptables_conversion(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            v4_root = tmp / "v4"
            res = run_bash(textwrap.dedent(f"""\
                export V4_ROOT="{v4_root}"
                export V4_BACKEND="iptables"
                export V4_QNUM="215"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                v4_profile_set v3 split on >/dev/null
                _v4_paths; _v4_state_load
                _v4_write_conf 443
                _v4_write_lua
                _v4_write_rules_script 443
                echo "===DESC==="
                v4_mode_desc
                echo "===LUA==="
                cat "$V4_LUA"
                echo "===CONF==="
                cat "$V4_CONF"
                echo "===RULES==="
                "$V4_RULES" show
                v4_profile_set v2 exclude >/dev/null
                echo "===DESC2==="
                v4_mode_desc
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = res.stdout
            self.assertIn("zapret2 v3 (paws hold=500 sh=92 · iOS:split)", out)
            self.assertIn("if n == 8 and o[8] and o[8].kind == 0 then n = 7 end", out)
            self.assertIn("local DEF_TSBACK = 120000", out)
            self.assertIn("--uid=65534:65534", out)
            # iptables interface wildcard must use '+' instead of '*'
            self.assertIn("-o kgw-+ -j RETURN", out)
            self.assertIn("-i awg+ -j RETURN", out)
            self.assertNotIn("kgw-*", out)
            self.assertIn("--tcp-flags FIN,SYN,RST,ACK ACK -m connmark --mark 0x00040000/0x00040000 -j RETURN", out)
            self.assertIn("zapret2 v2 (win=768 len=256 · iOS:exclude)", out)
            # Saved pre-install state persists in state.conf
            state_txt = (v4_root / "etc" / "state.conf").read_text(encoding="utf-8")
            self.assertIn("V4_PROFILE='v2'", state_txt)
            self.assertIn("V4_IOS='exclude'", state_txt)

    def test_v4_kernel_sysctl_save_and_restore(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            v4_root = tmp / "v4"
            sysctl_d = tmp / "sysctl.d"
            modules_d = tmp / "modules-load.d"
            state_sys = tmp / "sys_vals"
            sysctl_d.mkdir(); modules_d.mkdir()
            state_sys.write_text(
                "net.ipv4.tcp_tw_reuse=2\n"
                "net.netfilter.nf_conntrack_acct=0\n"
                "net.core.rmem_max=33554432\n"
                "net.core.wmem_max=33554432\n"
                "net.ipv4.tcp_rmem=4096 131072 33554432\n"
                "net.ipv4.tcp_wmem=4096 16384 33554432\n",
                encoding="utf-8",
            )
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            (bin_dir / "modprobe").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "modprobe").chmod(0o755)
            sysctl_mock = bin_dir / "sysctl"
            sysctl_mock.write_text(textwrap.dedent(f"""\
                #!/usr/bin/env python3
                import sys
                from pathlib import Path
                p = Path({str(state_sys)!r})
                data = {{}}
                for ln in p.read_text().splitlines():
                    if "=" in ln:
                        k, v = ln.split("=", 1)
                        data[k.strip()] = v.strip()
                args = sys.argv[1:]
                if not args: sys.exit(0)
                if args[0] == "--system": sys.exit(0)
                if args[0] == "-n" and len(args) >= 2:
                    print(data.get(args[1], ""))
                    sys.exit(0 if args[1] in data else 1)
                if args[0] == "-w" and len(args) >= 2 and "=" in args[1]:
                    k, v = args[1].split("=", 1)
                    data[k] = v
                    p.write_text("\\n".join(f"{{kk}}={{vv}}" for kk, vv in data.items()) + "\\n")
                    sys.exit(0)
            """), encoding="utf-8")
            sysctl_mock.chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export V4_ROOT="{v4_root}"
                export V4_SYSCTL_FILE_OVERRIDE="{sysctl_d}/99-gotelegram-zapret2.conf"
                export V4_MODULES_FILE_OVERRIDE="{modules_d}/gotelegram-zapret2.conf"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                _v4_paths
                _v4_kernel_apply
                cat "$V4_SYSCTL_FILE"
                echo "===APPLIED==="
                cat "{state_sys}"
                _v4_kernel_restore
                echo "===RESTORED==="
                cat "{state_sys}"
                test ! -f "$V4_SYSCTL_FILE" && echo "SYSCTL_RM_OK"
                test ! -f "$V4_MODULES_FILE" && echo "MOD_RM_OK"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            out = res.stdout
            self.assertIn("net.ipv4.tcp_tw_reuse = 1", out)
            self.assertIn("net.core.rmem_max = 16777216", out)
            self.assertIn("net.ipv4.tcp_rmem = 4096 131072 16777216", out)
            self.assertIn("SYSCTL_RM_OK", out)
            self.assertIn("MOD_RM_OK", out)
            restored = state_sys.read_text(encoding="utf-8")
            self.assertIn("net.ipv4.tcp_tw_reuse=2", restored)
            self.assertIn("net.netfilter.nf_conntrack_acct=0", restored)
            self.assertIn("net.core.rmem_max=33554432", restored)
            self.assertIn("net.ipv4.tcp_rmem=4096 131072 33554432", restored)

    def test_migration_detects_hyphenated_shared443_and_triggers_v4_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)
            gt_dir = tmp / "gt"
            gt_dir.mkdir()
            etc = tmp / "etc"
            etc.mkdir()
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(json.dumps({
                "version": "2.10.61", "mode": "pro", "port": 7443,
                "secret": "a" * 32, "domain": "example.com", "mask_host": "example.com",
                "telemt_version": "recommended",
                "mekofix": "v4", "preset_id": "4", "tls_protocols": "TLSv1.2",
            }), encoding="utf-8")
            telemt_cfg = etc / "config.toml"
            telemt_cfg.write_text(textwrap.dedent("""\
                [general]
                use_middle_proxy = true
                [general.links]
                public_port = 443 # comment
                [server]
                port = 7443
                [[server.listeners]]
                ip = "127.0.0.1"
                port = 7443
                [censorship]
                tls_domain = "example.com"
                mask_port = 8443
                [access.users]
                main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            """), encoding="utf-8")
            # Default hyphenated filename shared-443.json WITHOUT setting SHARED443_CONFIG
            (gt_dir / "shared-443.json").write_text(
                json.dumps({"enabled": True, "public_port": 443, "telemt_target": "127.0.0.1:7443"}),
                encoding="utf-8",
            )
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            calls = tmp / "calls.log"
            (bin_dir / "systemctl").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            (bin_dir / "ip").write_text("#!/usr/bin/env bash\necho '1.1.1.1 via 203.0.113.1 dev eth0 src 203.0.113.10'\n", encoding="utf-8")
            (bin_dir / "ip").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export GOTELEGRAM_DIR="{gt_dir}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{telemt_cfg}"
                export SHARED443_STREAM_CONF="{tmp}/absent.conf"
                export WEBSITE_ROOT="{tmp}/www"
                export STATS_DIR="{tmp}/run_gt"
                export LOG_FILE="{tmp}/install.log"
                source "{inst_funcs}"
                confirm() {{ return 0; }}
                snapshot_preupgrade_state() {{ return 0; }}
                detect_deployed_template_id() {{ echo ""; }}
                detect_template_source() {{ echo ""; }}
                gt_migrate_rescue_warp_middleproxy() {{ return 0; }}
                gt_migrate_bump_ip_limit_one() {{ return 0; }}
                choose_telemt_version() {{ return 0; }}
                v4_is_active() {{ return 0; }}
                v4_upgrade_if_needed() {{ echo "V4_UPG=$*" >> "{calls}"; return 0; }}
                tls12_force_on_upgrade() {{ return 0; }}
                apply_network_sysctl() {{ return 0; }}
                dns_resolver_tune() {{ return 0; }}
                apply_log_hygiene() {{ return 0; }}
                metrics_install_timer() {{ return 0; }}
                acme_webroot_prepare() {{ return 0; }}
                edgeips_ssh_notify() {{ return 0; }}
                restart_telemt() {{ return 0; }}
                _auto_migrate_legacy_state_locked
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("V4_UPG=443", calls.read_text(encoding="utf-8"))
            self.assertEqual(json.loads(gt_cfg.read_text(encoding="utf-8"))["port"], 443)
            self.assertEqual(tomllib.loads(telemt_cfg.read_text(encoding="utf-8"))["server"]["port"], 7443)

    def test_web_apply_locked_rc3_waits_for_nginx_release_before_restart(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)
            gt_dir = tmp / "gt"; gt_dir.mkdir()
            etc = tmp / "etc"; etc.mkdir()
            ng_dir = tmp / "nginx"; ng_dir.mkdir()
            sdir = ng_dir / "stream-conf.d"; sdir.mkdir()
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(json.dumps({
                "version": "2.10.62", "mode": "pro", "port": 443,
                "secret": "a" * 32, "domain": "example.com", "mask_host": "example.com",
                "web_enabled": "true", "web_host": "web.example.com", "preset_id": "4",
            }), encoding="utf-8")
            telemt_cfg = etc / "config.toml"
            telemt_cfg.write_text("[general]\nuse_middle_proxy = true\n[[server.listeners]]\nip = \"0.0.0.0\"\nport = 443\n[access.users]\nmain = \"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"\n", encoding="utf-8")
            site_conf = ng_dir / "site.conf"; site_conf.write_text("server {}\n", encoding="utf-8")
            ng_main = ng_dir / "nginx.conf"; ng_main.write_text(f"events {{}}\nstream {{ include {sdir}/*.conf; }}\n", encoding="utf-8")
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            log = tmp / "seq.log"
            cnt_file = tmp / "nginx_poll_cnt"; cnt_file.write_text("0")
            (bin_dir / "nginx").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "nginx").chmod(0o755)
            (bin_dir / "systemctl").write_text(f"#!/usr/bin/env bash\necho \"systemctl $*\" >> \"{log}\"\nexit 0\n", encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export GOTELEGRAM_DIR="{gt_dir}" GOTELEGRAM_CONFIG="{gt_cfg}" TELEMT_CONFIG="{telemt_cfg}"
                export NGINX_MAIN_CONF="{ng_main}" NGINX_SITE_CONF="{site_conf}" NGINX_SITE_LINK="{ng_dir}/site.link"
                export WEB_FRONT_STREAM_CONF="{sdir}/gotelegram-web-front.conf"
                source "{inst_funcs}"
                generate_telemt_toml() {{ printf '[[server.listeners]]\nip = "127.0.0.1"\nport = 7443\n[[server.listeners]]\nip = "127.0.0.1"\nport = 18080\ntransport = "web"\n[[web.vhosts]]\nhost = "web.example.com"\n[[web.vhosts.profiles]]\nuser = "main"\n' > "$6"; }}
                validate_telemt_config() {{ return 0; }}
                generate_nginx_config() {{ return 0; }}
                _web_front_nginx_on_443() {{
                    local c=$(cat "{cnt_file}")
                    c=$((c + 1)); echo "$c" > "{cnt_file}"
                    echo "poll443=$c" >> "{log}"
                    [ "$c" -le 2 ] && return 0 || return 1
                }}
                _rt_calls=0
                restart_telemt() {{
                    _rt_calls=$((_rt_calls + 1))
                    echo "restart_telemt=$_rt_calls" >> "{log}"
                    [ "$_rt_calls" -eq 1 ] && return 1 || return 0
                }}
                _web_apply_locked
                echo "RC=$?"
            """))
            self.assertIn("RC=3", res.stdout)
            seq = log.read_text(encoding="utf-8").splitlines()
            # Rollback must poll443 until cleared (poll443=1, 2, 3) BEFORE restart_telemt=2
            self.assertLess(seq.index("poll443=3"), seq.index("restart_telemt=2"), seq)
            self.assertIn("0.0.0.0", telemt_cfg.read_text(encoding="utf-8"))

    def test_web_apply_locked_sigterm_restores_snapshot_and_exits_143(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)
            gt_dir = tmp / "gt"; gt_dir.mkdir()
            etc = tmp / "etc"; etc.mkdir()
            ng_dir = tmp / "nginx"; ng_dir.mkdir()
            sdir = ng_dir / "stream-conf.d"; sdir.mkdir()
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(json.dumps({"version": "2.10.62", "mode": "pro", "port": 443, "secret": "a" * 32, "domain": "example.com"}), encoding="utf-8")
            telemt_cfg = etc / "config.toml"; telemt_cfg.write_text("ORIG_TOML\n", encoding="utf-8")
            site_conf = ng_dir / "site.conf"; site_conf.write_text("ORIG_SITE\n", encoding="utf-8")
            ng_main = ng_dir / "nginx.conf"; ng_main.write_text("ORIG_NGINX\n", encoding="utf-8")
            tdir = tmp / "tmp"; tdir.mkdir()
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            (bin_dir / "systemctl").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" TMPDIR="{tdir}"
                export GOTELEGRAM_DIR="{gt_dir}" GOTELEGRAM_CONFIG="{gt_cfg}" TELEMT_CONFIG="{telemt_cfg}"
                export NGINX_MAIN_CONF="{ng_main}" NGINX_SITE_CONF="{site_conf}" NGINX_SITE_LINK="{ng_dir}/site.link"
                export WEB_FRONT_STREAM_CONF="{sdir}/front.conf"
                source "{inst_funcs}"
                generate_telemt_toml() {{ echo "STAGE_TOML" > "$6"; }}
                validate_telemt_config() {{ return 0; }}
                generate_nginx_config() {{ echo "MUTATED_SITE" > "$NGINX_SITE_CONF"; kill -TERM $BASHPID; }}
                _web_apply_locked
            """))
            self.assertEqual(res.returncode, -15, res.stdout + res.stderr)
            self.assertEqual(site_conf.read_text(encoding="utf-8"), "ORIG_SITE\n")
            self.assertEqual(telemt_cfg.read_text(encoding="utf-8"), "ORIG_TOML\n")
            self.assertEqual(list(tdir.iterdir()), [])
            self.assertEqual(list(etc.glob("*.stage.*")), [])

    def test_v4_ipt_up_failure_cwd_noglob_and_stopped_cleanup(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)
            v4_root = tmp / "v4"
            cwd_glob = tmp / "cwd_wg"; cwd_glob.mkdir()
            (cwd_glob / "wg0.conf").write_text("x", encoding="utf-8")
            (cwd_glob / "kgw-test").write_text("x", encoding="utf-8")
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            ipt_log = tmp / "ipt.log"
            # Mock iptables that succeeds on everything EXCEPT -j NFQUEUE (-C always misses)
            (bin_dir / "iptables").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "$*" >> "{ipt_log}"
                for a in "$@"; do
                    [ "$a" = "-C" ] && exit 1
                    [ "$a" = "NFQUEUE" ] && exit 1
                done
                exit 0
            """), encoding="utf-8")
            (bin_dir / "iptables").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{v4_root}" V4_BACKEND="iptables" V4_QNUM="215"
                cd "{cwd_glob}"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                _v4_validate_ifaces "$V4_EXCLUDE_IFACES_DEFAULT" || exit 11
                _v4_write_rules_script 443
                echo "===IPT_SHOW==="
                "$V4_RULES" show
                echo "===NFT_SHOW==="
                V4_BACKEND=nft _v4_write_rules_script 443
                "$V4_RULES" show
                V4_BACKEND=iptables _v4_write_rules_script 443
                "$V4_RULES" up && echo "UNEXPECTED_UP_OK" || echo "IPT_UP_FAILED_OK"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("IPT_UP_FAILED_OK", res.stdout)
            self.assertNotIn("wg0.conf", res.stdout)
            self.assertNotIn("kgw-test", res.stdout)
            self.assertIn('oifname "wg*" return', res.stdout)
            self.assertIn("-o wg+ -j RETURN", res.stdout)
            # Failed ipt_up must have triggered ipt_down cleanup (-X GT_MEKOFIX_V4_PRE)
            self.assertIn("-t mangle -X GT_MEKOFIX_V4_PRE", ipt_log.read_text(encoding="utf-8"))

            # Stopped/leftover V4 must be uninstalled by _gt_drop_external_fix and state reset
            gt_dir = tmp / "gt"; gt_dir.mkdir()
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(json.dumps({"version": "2.10.62", "mekofix": "v4"}), encoding="utf-8")
            v4_bin = v4_root / "bin" / "nfqws2"; v4_bin.parent.mkdir(parents=True, exist_ok=True)
            v4_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"); v4_bin.chmod(0o755)
            (v4_root / "etc").mkdir(parents=True, exist_ok=True)
            (v4_root / "etc" / "mtproto.conf").write_text("--qnum=215\n", encoding="utf-8")
            (v4_root / "lua").mkdir(parents=True, exist_ok=True)
            (v4_root / "lua" / "mtproto.lua").write_text("function paws() end\n", encoding="utf-8")
            (bin_dir / "systemctl").write_text("#!/usr/bin/env bash\nexit 3\n", encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            res2 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{v4_root}"
                export GOTELEGRAM_DIR="{gt_dir}" GOTELEGRAM_CONFIG="{gt_cfg}"
                source "{inst_funcs}"
                _v4_require_root() {{ return 0; }}
                v4_profile_set v2 exclude >/dev/null
                _gt_drop_external_fix || exit 2
                echo "UNINST=$(v4_is_installed && echo YES || echo NO)"
                echo "DESC_AFTER=$(v4_mode_desc)"
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            self.assertIn("UNINST=NO", res2.stdout)
            self.assertIn("DESC_AFTER=zapret2 v3 (paws hold=500 sh=92 · iOS:split)", res2.stdout)

    def test_v4_json_escaping_sysctl_zz_and_upgrade_order(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)
            v4_root = tmp / "v4"
            gt_dir = tmp / "gt"; gt_dir.mkdir()
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(json.dumps({"version": "2.10.62", "mekofix": 'v4"\\bad'}), encoding="utf-8")
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            sc_log = tmp / "sc.log"
            (bin_dir / "systemctl").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "$*" >> "{sc_log}"
                [ "$1" = "is-active" ] && exit 0
                exit 0
            """), encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{v4_root}"
                export GOTELEGRAM_DIR="{gt_dir}" GOTELEGRAM_CONFIG="{gt_cfg}"
                source "{inst_funcs}"
                _v4_paths
                echo "DEFAULT_SYSCTL=$V4_SYSCTL_FILE"
                V4_ZAPRET_VER='v1.0.7\\evil"x'
                v4_status_json
                _bot_action_dispatch_locked --action=mekofix-status --json
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
            self.assertIn("DEFAULT_SYSCTL=/etc/sysctl.d/99-zz-gotelegram-zapret2.conf", lines[0])
            j1 = json.loads(lines[1])
            self.assertEqual(j1["version"], 'v1.0.7\\evil"x')
            j2 = json.loads(lines[2])
            self.assertEqual(j2["configured"], 'v4"\\bad')

            # Verify v4_upgrade_if_needed calls daemon-reload BEFORE restart and tcp_rmem small value isn't raised
            (v4_root / "bin").mkdir(parents=True, exist_ok=True)
            v4_bin = v4_root / "bin" / "nfqws2"
            v4_bin.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"); v4_bin.chmod(0o755)
            (v4_root / "etc").mkdir(parents=True, exist_ok=True)
            (v4_root / "etc" / "zapret2.version").write_text("zapret2 v1.0.7\n", encoding="utf-8")
            (v4_root / "etc" / "mtproto.conf").write_text("--qnum=201\n", encoding="utf-8")
            (v4_root / "lua").mkdir(parents=True, exist_ok=True)
            (v4_root / "lua" / "zapret-lib.lua").write_text("-- lib\n", encoding="utf-8")
            (v4_root / "lua" / "zapret-antidpi.lua").write_text("-- adpi\n", encoding="utf-8")
            (v4_root / "lua" / "mtproto.lua").write_text("-- lua\n", encoding="utf-8")
            unit_dir = tmp / "unit"; unit_dir.mkdir()
            sysctl_f = tmp / "zz-sys.conf"
            mod_f = tmp / "mod.conf"
            res3 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{v4_root}"
                export V4_SYSCTL_FILE_OVERRIDE="{sysctl_f}" V4_MODULES_FILE_OVERRIDE="{mod_f}"
                export V4_DISABLE_VERIFY=1
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                _v4_require_root() {{ return 0; }}
                _v4_paths() {{
                    V4_BIN_DIR="{v4_root}/bin"; V4_BIN="{v4_root}/bin/nfqws2"; V4_RULES="{v4_root}/bin/v4-rules.sh"
                    V4_LUA_DIR="{v4_root}/lua"; V4_LUA="{v4_root}/lua/mtproto.lua"
                    V4_ETC_DIR="{v4_root}/etc"; V4_CONF="{v4_root}/etc/mtproto.conf"; V4_STATE="{v4_root}/etc/state.conf"
                    V4_UNIT_DIR="{unit_dir}"; V4_UNIT="{unit_dir}/gotelegram-mekofix-v4.service"
                    V4_LOG="{tmp}/v4.log"; V4_SYSCTL_FILE="{sysctl_f}"; V4_MODULES_FILE="{mod_f}"
                }}
                _v4_pinned_sha() {{ echo ""; }}
                _v4_sha256() {{ echo ""; }}
                _v4_pids() {{ echo "99999"; }}
                _v4_validate_staged() {{ return 0; }}
                _v4_rules_present() {{ return 0; }}
                _v4_kernel_apply() {{ return 0; }}
                v4_upgrade_if_needed 443
            """))
            self.assertEqual(res3.returncode, 0, res3.stdout + res3.stderr)
            sc_lines = sc_log.read_text(encoding="utf-8").splitlines()
            dr_idx = next(i for i, l in enumerate(sc_lines) if l == "daemon-reload")
            rs_idx = next(i for i, l in enumerate(sc_lines) if l.startswith("restart "))
            self.assertLess(dr_idx, rs_idx, sc_lines)

            # Verify _v4_kernel_apply does NOT raise a 6MB tcp_rmem when only rmem_max > 16MB,
            # and v4-rules.sh up caps tcp_rmem > 16MB
            (bin_dir / "modprobe").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "modprobe").chmod(0o755)
            (bin_dir / "nft").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "nft").chmod(0o755)
            sys_kv = tmp / "sys_kv"
            sys_kv.write_text(
                "net.ipv4.tcp_tw_reuse=2\n"
                "net.netfilter.nf_conntrack_acct=0\n"
                "net.core.rmem_max=33554432\n"
                "net.core.wmem_max=212992\n"
                "net.ipv4.tcp_rmem=4096 131072 6291456\n"
                "net.ipv4.tcp_wmem=4096 16384 4194304\n",
                encoding="utf-8",
            )
            (bin_dir / "sysctl").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env python3
                import sys
                from pathlib import Path
                p = Path({str(sys_kv)!r})
                data = dict(l.split("=", 1) for l in p.read_text().splitlines() if "=" in l)
                a = sys.argv[1:]
                if a and a[0] == "-n":
                    print(data.get(a[1], "")); sys.exit(0)
                if a and a[0] == "-w" and "=" in a[1]:
                    k, v = a[1].split("=", 1); data[k] = v
                    p.write_text("\\n".join(f"{{kk}}={{vv}}" for kk, vv in data.items()) + "\\n")
            """), encoding="utf-8")
            (bin_dir / "sysctl").chmod(0o755)
            sysctl_f2 = tmp / "zz2.conf"
            mod_f2 = tmp / "mod2.conf"
            res4 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{tmp}/v4_k"
                export V4_SYSCTL_FILE_OVERRIDE="{sysctl_f2}" V4_MODULES_FILE_OVERRIDE="{mod_f2}"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                _v4_paths
                _v4_kernel_apply
                cat "{sysctl_f2}"
                echo "===AFTER_CAP==="
                cat "{sys_kv}"
                sysctl -w "net.ipv4.tcp_rmem=4096 131072 33554432"
                V4_BACKEND=nft _v4_write_rules_script 443
                "$V4_RULES" up >/dev/null
                echo "===AFTER_RULES_UP==="
                cat "{sys_kv}"
            """))
            self.assertEqual(res4.returncode, 0, res4.stdout + res4.stderr)
            self.assertNotIn("net.ipv4.tcp_rmem = 4096 131072 16777216", res4.stdout.split("===AFTER_CAP===")[0])
            self.assertIn("net.ipv4.tcp_rmem=4096 131072 6291456", res4.stdout.split("===AFTER_CAP===")[1].split("===AFTER_RULES_UP===")[0])
            self.assertIn("net.ipv4.tcp_rmem=4096 131072 16777216", res4.stdout.split("===AFTER_RULES_UP===")[1])

    def test_v4_upgrade_from_v103_updates_to_v107_merges_excludes_and_rolls_back_on_fail(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            v4_root = tmp / "v4"
            for sub in ("bin", "etc", "lua"):
                (v4_root / sub).mkdir(parents=True)
            unit_dir = tmp / "unit"
            unit_dir.mkdir()
            sysctl_f = tmp / "zz-sys.conf"
            mod_f = tmp / "mod.conf"

            bin_f = v4_root / "bin" / "nfqws2"
            bin_f.write_text("OLD_V103_BIN", encoding="utf-8")
            bin_f.chmod(0o755)
            (v4_root / "etc" / "zapret2.version").write_text("zapret2 v1.0.3\n", encoding="utf-8")
            (v4_root / "etc" / "mtproto.conf").write_text("--qnum=201\n", encoding="utf-8")
            (v4_root / "lua" / "mtproto.lua").write_text("-- old\n", encoding="utf-8")
            (v4_root / "lua" / "zapret-lib.lua").write_text("-- old-lib\n", encoding="utf-8")
            (unit_dir / "gotelegram-mekofix-v4.service").write_text("[Unit]\nDescription=old\n", encoding="utf-8")
            state_f = v4_root / "etc" / "state.conf"
            state_f.write_text(textwrap.dedent("""\
                V4_PORT='443'
                V4_QNUM='201'
                V4_BACKEND='nft'
                V4_ZAPRET_VER='v1.0.3'
                V4_EXCLUDE_IFACES='awg* wg* tun*'
                V4_MODULE_VERSION='1.0'
            """), encoding="utf-8")

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            sc_log = tmp / "sc.log"
            (bin_dir / "systemctl").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "$*" >> "{sc_log}"
                exit 0
            """), encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)

            # Case 1: upgrade succeeds -> V4_ZAPRET_VER becomes v1.0.7, excludes merged, service restarted & verified
            res_ok = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{v4_root}"
                export V4_SYSCTL_FILE_OVERRIDE="{sysctl_f}" V4_MODULES_FILE_OVERRIDE="{mod_f}"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                _v4_require_root() {{ return 0; }}
                _v4_paths() {{
                    V4_BIN_DIR="{v4_root}/bin"; V4_BIN="{v4_root}/bin/nfqws2"; V4_RULES="{v4_root}/bin/v4-rules.sh"
                    V4_LUA_DIR="{v4_root}/lua"; V4_LUA="{v4_root}/lua/mtproto.lua"
                    V4_ETC_DIR="{v4_root}/etc"; V4_CONF="{v4_root}/etc/mtproto.conf"; V4_STATE="{v4_root}/etc/state.conf"
                    V4_UNIT_DIR="{unit_dir}"; V4_UNIT="{unit_dir}/gotelegram-mekofix-v4.service"
                    V4_LOG="{tmp}/v4.log"; V4_SYSCTL_FILE="{sysctl_f}"; V4_MODULES_FILE="{mod_f}"
                }}
                _v4_download_bundle() {{
                    printf 'NEW_V107_BIN' > "$V4_BIN"; chmod 755 "$V4_BIN"
                    printf 'zapret2 %s\\n' "$V4_ZAPRET_VER" > "$V4_ETC_DIR/zapret2.version"
                    V4_BIN_SHA="4bb2634f"
                    return 0
                }}
                _v4_pids() {{ echo "88888"; }}
                _v4_validate_staged() {{ return 0; }}
                _v4_rules_present() {{ return 0; }}
                _v4_kernel_apply() {{ return 0; }}
                v4_upgrade_if_needed 443
            """))
            self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
            self.assertEqual(bin_f.read_text(encoding="utf-8"), "NEW_V107_BIN")
            self.assertIn("zapret2 v1.0.7", (v4_root / "etc" / "zapret2.version").read_text(encoding="utf-8"))
            new_state = state_f.read_text(encoding="utf-8")
            self.assertIn("V4_ZAPRET_VER='v1.0.7'", new_state)
            self.assertIn("V4_PROFILE='v3'", new_state)
            self.assertIn("kawg*", new_state)
            self.assertIn("kgw-*", new_state)
            self.assertIn("ppp*", new_state)
            rules_txt = (v4_root / "bin" / "v4-rules.sh").read_text(encoding="utf-8")
            self.assertIn("fib daddr type != local return", rules_txt)
            self.assertIn("fib saddr type != local return", rules_txt)

            # Case 2: upgrade from v1.0.3 where new v1.0.7 fails post-restart active check -> must fail & rollback
            bin_f.write_text("OLD_V103_BIN", encoding="utf-8")
            (v4_root / "etc" / "zapret2.version").write_text("zapret2 v1.0.3\n", encoding="utf-8")
            (unit_dir / "gotelegram-mekofix-v4.service").write_text("[Unit]\nDescription=old\n", encoding="utf-8")
            state_f.write_text(textwrap.dedent("""\
                V4_PORT='443'
                V4_QNUM='201'
                V4_BACKEND='nft'
                V4_ZAPRET_VER='v1.0.3'
                V4_EXCLUDE_IFACES='awg* wg* tun*'
                V4_MODULE_VERSION='1.0'
            """), encoding="utf-8")
            res_fail = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH" V4_ROOT="{v4_root}"
                export V4_SYSCTL_FILE_OVERRIDE="{sysctl_f}" V4_MODULES_FILE_OVERRIDE="{mod_f}"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                _v4_require_root() {{ return 0; }}
                _v4_paths() {{
                    V4_BIN_DIR="{v4_root}/bin"; V4_BIN="{v4_root}/bin/nfqws2"; V4_RULES="{v4_root}/bin/v4-rules.sh"
                    V4_LUA_DIR="{v4_root}/lua"; V4_LUA="{v4_root}/lua/mtproto.lua"
                    V4_ETC_DIR="{v4_root}/etc"; V4_CONF="{v4_root}/etc/mtproto.conf"; V4_STATE="{v4_root}/etc/state.conf"
                    V4_UNIT_DIR="{unit_dir}"; V4_UNIT="{unit_dir}/gotelegram-mekofix-v4.service"
                    V4_LOG="{tmp}/v4.log"; V4_SYSCTL_FILE="{sysctl_f}"; V4_MODULES_FILE="{mod_f}"
                }}
                _v4_download_bundle() {{
                    printf 'BROKEN_V107_BIN' > "$V4_BIN"; chmod 755 "$V4_BIN"
                    printf 'zapret2 %s\\n' "$V4_ZAPRET_VER" > "$V4_ETC_DIR/zapret2.version"
                    return 0
                }}
                _v4_pids() {{
                    if [ "$(cat "$V4_BIN" 2>/dev/null)" = "BROKEN_V107_BIN" ]; then
                        echo ""
                    else
                        echo "77777"
                    fi
                }}
                _v4_validate_staged() {{ return 0; }}
                _v4_rules_present() {{ return 0; }}
                _v4_kernel_apply() {{ return 0; }}
                v4_upgrade_if_needed 443
            """))
            self.assertNotEqual(res_fail.returncode, 0, res_fail.stdout + res_fail.stderr)
            self.assertEqual(bin_f.read_text(encoding="utf-8"), "OLD_V103_BIN")
            self.assertIn("zapret2 v1.0.3", (v4_root / "etc" / "zapret2.version").read_text(encoding="utf-8"))
            self.assertIn("V4_ZAPRET_VER='v1.0.3'", state_f.read_text(encoding="utf-8"))
            self.assertIn("Description=old", (unit_dir / "gotelegram-mekofix-v4.service").read_text(encoding="utf-8"))

    def test_shared443_public_port_links_and_web_guards(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            inst_funcs = install_sh_sourcer(tmp)
            gt_dir = tmp / "opt" / "gotelegram"
            gt_dir.mkdir(parents=True)
            gt_cfg = gt_dir / "config.json"
            gt_cfg.write_text(
                json.dumps({
                    "mode": "pro",
                    "domain": "example.com",
                    "port": 443,
                    "secret": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "web_enabled": False,
                }),
                encoding="utf-8",
            )
            etc = tmp / "etc" / "telemt"
            etc.mkdir(parents=True)
            telemt_cfg = etc / "config.toml"
            telemt_cfg.write_text(textwrap.dedent("""\
                [general.links]
                public_port = 443

                [server]
                port = 7443

                [[server.listeners]]
                ip = "127.0.0.1"
                port = 7443

                [censorship]
                tls_domain = "example.com"
                mask_port = 8443

                [access.users]
                main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            """), encoding="utf-8")
            s443_cfg = gt_dir / "shared-443.json"
            s443_cfg.write_text(json.dumps({"enabled": True, "public_port": 443, "telemt_target": "127.0.0.1:7443"}), encoding="utf-8")
            s443_stream = tmp / "shared443.conf"
            s443_stream.write_text("# stream\n", encoding="utf-8")
            le_dir = tmp / "le" / "example.com"
            le_dir.mkdir(parents=True)
            (le_dir / "fullchain.pem").write_text("cert\n", encoding="utf-8")
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            (bin_dir / "telemt").write_text("#!/usr/bin/env bash\necho 'telemt 3.5.17'\n", encoding="utf-8")
            (bin_dir / "telemt").chmod(0o755)
            (bin_dir / "qrencode").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "qrencode").chmod(0o755)
            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export GOTELEGRAM_DIR="{gt_dir}" GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{telemt_cfg}" TELEMT_BIN="{bin_dir}/telemt"
                export SHARED443_CONFIG="{s443_cfg}" SHARED443_STREAM_CONF="{s443_stream}"
                source "{inst_funcs}"
                get_server_ip() {{ echo "203.0.113.10"; }}
                telemt_status() {{ echo "running"; }}
                echo "===LINK==="; menu_link
                echo "===SHARE==="; menu_share
                echo "===INFO==="; show_proxy_info "$TELEMT_CONFIG"
                echo "===USERS==="; users_link "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                echo "===BLOCKER==="; web_blocker
                echo "===HOST==="
                if web_set_host "www.example.com" 2>&1; then echo "UNEXPECTED_OK"; else echo "HOST_BLOCKED"; fi
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertNotIn("port=7443", res.stdout)
            self.assertIn("port=443", res.stdout)
            self.assertIn("===BLOCKER===\nneed_no_shared443", res.stdout)
            self.assertIn("HOST_BLOCKED", res.stdout)

    def test_bot_save_telemt_users_preserves_foreign_keys_and_fsyncs(self):
        bot_src = (ROOT / "gotelegram-bot" / "bot.py").read_text(encoding="utf-8")
        self.assertIn('"need_no_shared443"', bot_src[bot_src.index("_WEB_HOST_BLOCKERS"):bot_src.index("_WEB_HOST_BLOCKERS") + 150])
        self.assertIn("os.fsync(f.fileno())", bot_src[bot_src.index("def save_telemt_users("):bot_src.index("def save_telemt_users(") + 2500])
        app_src = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('"need_no_shared443"', app_src[app_src.index("WEB_HOST_BLOCKERS"):app_src.index("WEB_HOST_BLOCKERS") + 150])

        with tempfile.TemporaryDirectory() as raw:
            cfg = Path(raw) / "config.toml"
            cfg.write_text(textwrap.dedent("""\
                [access.users]
                main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
                "manual+1" = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

                [[web.vhosts]]
                host = "web.example.com"
            """), encoding="utf-8")
            errs: list[str] = []
            ns: dict[str, object] = {
                "os": os,
                "re": re,
                "json": json,
                "TELEMT_CONFIG": str(cfg),
                "_TELEMT_RESTART_REQUIRED": False,
                "_USER_NAME_RE": re.compile(r"^(?=.*[A-Za-z0-9])[A-Za-z0-9_.-]{1,48}$"),
                "logger": type("L", (), {"error": lambda self, *a: errs.append(str(a))})(),
            }
            from typing import Any, Dict, List
            ns.update({"Any": Any, "Dict": Dict, "List": List})
            exec(
                bot_src[bot_src.index("def quote_toml_key("):bot_src.index("def save_toml_int_table(")],
                ns,
            )
            exec(
                bot_src[bot_src.index("def _parse_toml_key("):bot_src.index("async def _telemt_deferred_restart(")],
                ns,
            )
            users = {"main": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "bob": "cccccccccccccccccccccccccccccccc"}
            self.assertTrue(ns["save_telemt_users"](users), errs)
            written = cfg.read_text(encoding="utf-8")
            self.assertEqual(written.count('"manual+1"'), 2, written)
            self.assertIn('user = "manual+1"', written)
            self.assertIn('user = "bob"', written)

    def test_no_forbidden_wording_in_user_strings_and_v4_code(self):
        # Enforce feedback_no_bypass_wording.md on all touched files & translations
        forbidden = re.compile(
            r"(\u043e\u0431\u0445\u043e\u0434\s+\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432"
            r"|\u043e\u0431\u043e\u0439\u0442\u0438\s+\u0431\u043b\u043e\u043a\u0438\u0440\u043e\u0432"
            r"|\u0440\u0430\u0437\u0431\u043b\u043e\u043a\u0438\u0440"
            r"|bypass\s+censorship"
            r"|\u0442\u0441\u043f\u0443"
            r"|\b\u0440\u043a\u043d\b)",
            re.IGNORECASE | re.UNICODE,
        )
        targets = [
            ROOT / "install.sh",
            ROOT / "lib" / "mekofix_v4.sh",
            ROOT / "lib" / "telemt_config.sh",
            ROOT / "lib" / "website.sh",
            ROOT / "lib" / "lang" / "ru.sh",
            ROOT / "lib" / "lang" / "en.sh",
            ROOT / "gotelegram-bot" / "bot.py",
            ROOT / "gotelegram-bot" / "lang" / "ru.json",
            ROOT / "gotelegram-bot" / "lang" / "en.json",
            ROOT / "admin-web" / "server.py",
            ROOT / "admin-web" / "static" / "app.js",
        ]
        hits = []
        for path in targets:
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if forbidden.search(line):
                    hits.append(f"{path.name}:{lineno}: {line.strip()[:120]}")
        self.assertEqual(hits, [], "\n".join(hits))


class TestWave1NetFixes(unittest.TestCase):
    def test_v4_iptables_transit_guards_connbytes_and_ios_exclude(self):
        with tempfile.TemporaryDirectory() as td:
            v4_root = Path(td) / "v4"
            res = run_bash(textwrap.dedent(f"""\
                export V4_ROOT="{v4_root}" V4_BACKEND="iptables" V4_QNUM="215"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                v4_profile_set v3 exclude on >/dev/null
                _v4_paths; _v4_state_load
                _v4_write_rules_script 443
                echo "===IPT==="
                "$V4_RULES" show
                echo "===NFT==="
                V4_BACKEND="nft" _v4_write_rules_script 443
                "$V4_RULES" show
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            ipt_out, nft_out = res.stdout.split("===NFT===", 1)
            # W1-NET-03: transit guards + v3 PKT_LIMIT connbytes + iOS exclude parity in iptables
            self.assertIn("iptables -t mangle -A GT_MEKOFIX_V4_PRE -m addrtype ! --dst-type LOCAL -j RETURN", ipt_out)
            self.assertIn("iptables -t mangle -A GT_MEKOFIX_V4_POST -m addrtype ! --src-type LOCAL -j RETURN", ipt_out)
            self.assertIn("-m connbytes --connbytes 41: --connbytes-dir original --connbytes-mode packets -j RETURN", ipt_out)
            self.assertIn("-m connbytes --connbytes 41: --connbytes-dir reply --connbytes-mode packets -j RETURN", ipt_out)
            self.assertIn("-m u32 --u32 32&0x000FFFFF=0x0002FFFF", ipt_out)
            self.assertIn("-m connmark --mark 0x00080000/0x00080000 -j RETURN", ipt_out)
            # W1-NET-19: masked nftables fwmark/ct mark operations (no raw clobber/exact compare)
            self.assertIn("meta mark and 0x40040000 == 0x40040000 tcp sport", nft_out)
            self.assertIn("ct mark set ct mark or 0x00040000", nft_out)
            self.assertIn("ct mark and 0x00040000 == 0x00040000", nft_out)
            self.assertIn("ct mark set ct mark or 0x00080000", nft_out)
            self.assertIn("ct mark and 0x00080000 == 0x00080000", nft_out)

    def test_template_symlink_blocking_and_nginx_disable_symlinks(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            git_log = tmp / "git.log"
            (bin_dir / "git").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                printf 'PROMPT=%s ARGS=%s\\n' "${{GIT_TERMINAL_PROMPT:-}}" "$*" >> "{git_log}"
                exit 0
            """), encoding="utf-8")
            (bin_dir / "git").chmod(0o755)

            # Prepare a directory with a symlinked home.html -> secret and a regular template with a symlinked leak
            secret_f = tmp / "secret.txt"
            secret_f.write_text("TOP_SECRET", encoding="utf-8")
            sym_repo = tmp / "sym_repo"; sym_repo.mkdir()
            (sym_repo / "home.html").symlink_to(secret_f)

            cache_parent = tmp / "gotelegram_templates.abcd1234"
            tpl_dir = cache_parent / "tpl1"
            tpl_dir.mkdir(parents=True)
            (tpl_dir / "index.html").write_text("<html><body>hello site</body></html>", encoding="utf-8")
            (tpl_dir / "leak.txt").symlink_to(secret_f)
            (tpl_dir / ".custom_git_source").write_text("https://example.com/repo.git\n", encoding="utf-8")

            web_root = tmp / "www_root"
            ng_site = tmp / "site.conf"
            ng_link = tmp / "site.link"
            gt_cfg = tmp / "config.json"
            gt_cfg.write_text(json.dumps({"mode": "pro", "domain": "example.com", "miniapp_path": "valid_app-01"}), encoding="utf-8")
            tcfg = tmp / "telemt.toml"
            tcfg.write_text('[[server.listeners]]\ntransport = "web"\n', encoding="utf-8")

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export WEBSITE_ROOT="{web_root}"
                export NGINX_SITE_CONF="{ng_site}"
                export NGINX_SITE_LINK="{ng_link}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{tcfg}"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'templates_catalog.sh'}"
                source "{ROOT / 'lib' / 'website.sh'}"
                _tpl_git_clone "https://example.com/repo.git" "{tmp}/dest" || true
                if _tpl_pick_index_dir "{sym_repo}" >/dev/null 2>&1; then
                    echo "SYMLINK_PICKED_BAD"
                    exit 1
                fi
                echo "SYMLINK_HOME_BLOCKED=OK"
                if _tpl_sparse_path_ok "../etc" || _tpl_sparse_path_ok "-flag"; then
                    echo "SPARSE_BAD"
                    exit 1
                fi
                echo "SPARSE_GUARD=OK"
                if get_template_info "definitely_missing_tpl_id_xyz" >/dev/null 2>&1; then
                    echo "MISSING_TPL_BAD"
                    exit 1
                fi
                echo "MISSING_TPL_RC=OK"
                deploy_template_to_nginx "{tpl_dir}" "tpl1"
                generate_nginx_config "example.com" 8443
                echo "SITE_GEN=OK"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("SYMLINK_HOME_BLOCKED=OK", res.stdout)
            self.assertIn("SPARSE_GUARD=OK", res.stdout)
            self.assertIn("MISSING_TPL_RC=OK", res.stdout)
            self.assertFalse((sym_repo / "index.html").exists())
            # Git hardening flags + GIT_TERMINAL_PROMPT=0
            glog = git_log.read_text(encoding="utf-8")
            self.assertIn("PROMPT=0", glog)
            self.assertIn("-c core.symlinks=false", glog)
            self.assertIn("-c core.hooksPath=/dev/null", glog)
            self.assertIn("-c core.fsmonitor=false", glog)
            # Symlink stripped on deploy and cache dir cleaned up on process exit
            self.assertTrue((web_root / "index.html").is_file())
            self.assertFalse((web_root / "leak.txt").exists() or (web_root / "leak.txt").is_symlink())
            self.assertFalse(cache_parent.exists())
            # disable_symlinks on; and 600s outer timeout when web_on=1/front=0 (W1-NET-02, W1-NET-08)
            conf_txt = ng_site.read_text(encoding="utf-8")
            self.assertIn("disable_symlinks on;", conf_txt)
            self.assertIn("proxy_read_timeout 600s;", conf_txt)
            self.assertIn("proxy_send_timeout 600s;", conf_txt)

    def test_nginx_map_bucket_dedup_miniapp_validation_and_web_sync(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stream_dir = tmp / "stream-conf.d"; stream_dir.mkdir()
            ng_main = tmp / "nginx.conf"
            ng_main.write_text(textwrap.dedent(f"""\
                worker_processes auto;
                events {{ worker_connections 16384; }}
                stream {{
                    map_hash_bucket_size 64;
                    include {stream_dir}/*.conf;
                }}
            """), encoding="utf-8")
            stream_conf = stream_dir / "gotelegram-web-front.conf"
            s443_conf = stream_dir / "gotelegram-shared443.conf"
            ng_site = tmp / "site.conf"
            ng_link = tmp / "site.link"
            gt_cfg = tmp / "config.json"
            gt_cfg.write_text(json.dumps({
                "mode": "pro",
                "domain": "example.com",
                "miniapp_path": "evil; return 200 pwned; #",
            }), encoding="utf-8")

            bin_dir = tmp / "bin"; bin_dir.mkdir()
            calls_log = tmp / "calls.log"
            (bin_dir / "nginx").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "nginx $*" >> "{calls_log}"
                if [ "${{1:-}}" = "-t" ]; then exit 1; fi
                echo "nginx version: nginx/1.24.0 --with-stream" >&2
                exit 0
            """), encoding="utf-8")
            (bin_dir / "nginx").chmod(0o755)
            (bin_dir / "systemctl").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "systemctl $*" >> "{calls_log}"
                exit 0
            """), encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            (bin_dir / "ss").write_text('#!/usr/bin/env bash\necho "LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:((\\"telemt\\",pid=1,fd=3))"\n', encoding="utf-8")
            (bin_dir / "ss").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export NGINX_MAIN_CONF="{ng_main}"
                export WEB_FRONT_STREAM_CONF="{stream_conf}"
                export SHARED443_STREAM_CONF="{s443_conf}"
                export NGINX_SITE_CONF="{ng_site}"
                export NGINX_SITE_LINK="{ng_link}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export TELEMT_CONFIG="{tmp}/empty.toml"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                source "{ROOT / 'lib' / 'website.sh'}"
                shared443_install_stream_module() {{ return 0; }}
                # W1-NET-04: existing smaller map_hash_bucket_size 64 in nginx.conf must NOT emit duplicate in stream_conf
                web_front_write_stream_config "web.example.com"
                # W1-NET-06: invalid miniapp_path must be rejected/omitted; invalid domain rejected
                generate_nginx_config "example.com" 8443
                if generate_nginx_config "bad domain; #" 8443 >/dev/null 2>&1; then
                    echo "BAD_DOM_ACCEPTED"; exit 1
                fi
                echo "BAD_DOM_REJECTED=OK"
                # W1-NET-06 shared443 validation
                if shared443_write_stream_config "example.com" "bad;domain" "127.0.0.1:8443" >/dev/null 2>&1; then
                    echo "BAD_S443_ACCEPTED"; exit 1
                fi
                echo "BAD_S443_REJECTED=OK"
                # W1-NET-05: web_front_sync_before_restart must run nginx -t BEFORE stopping telemt & remove newly written stream conf on fail
                rm -f "{stream_conf}"
                web_front_in_core() {{ return 0; }}
                web_vhost_host() {{ echo "web.example.com"; }}
                _web_front_nginx_on_443() {{ return 1; }}
                if web_front_sync_before_restart; then
                    echo "SYNC_SHOULD_FAIL"; exit 1
                fi
                echo "SYNC_FAIL_OK"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("BAD_DOM_REJECTED=OK", res.stdout)
            self.assertIn("BAD_S443_REJECTED=OK", res.stdout)
            self.assertIn("SYNC_FAIL_OK", res.stdout)
            # map_hash_bucket_size bumped in nginx.conf (count=1) and NOT duplicated in stream_conf
            ng_txt = ng_main.read_text(encoding="utf-8")
            self.assertEqual(ng_txt.count("map_hash_bucket_size"), 1, ng_txt)
            self.assertIn("map_hash_bucket_size 128;", ng_txt)
            # Newly created stream_conf was cleaned up on nginx -t failure, and telemt was NEVER stopped!
            self.assertFalse(stream_conf.exists())
            self.assertNotIn("systemctl stop", calls_log.read_text(encoding="utf-8"))
            # Injected miniapp_path must NOT appear in nginx site conf
            site_txt = ng_site.read_text(encoding="utf-8")
            self.assertNotIn("pwned", site_txt)
            self.assertNotIn("MINIAPP_LOCATION_PLACEHOLDER", site_txt)

    def test_v4_ssh_extra_ports_range_and_v3_autotune_cap(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            v4_root = tmp / "v4"
            (v4_root / "etc").mkdir(parents=True)
            (v4_root / "bin").mkdir(parents=True)
            (v4_root / "lua").mkdir(parents=True)
            (v4_root / "bin" / "nfqws2").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (v4_root / "bin" / "nfqws2").chmod(0o755)
            (v4_root / "etc" / "mtproto.conf").write_text("--qnum=201\n", encoding="utf-8")
            (v4_root / "lua" / "mtproto.lua").write_text("-- lua\n", encoding="utf-8")
            (v4_root / "etc" / "state.conf").write_text(textwrap.dedent("""\
                V4_PORT='443'
                V4_EXTRA_PORTS=''
                V4_MODULE_VERSION='1.0'
            """), encoding="utf-8")

            mf_dir = tmp / "mf"; mf_dir.mkdir()
            mf_state = mf_dir / "state.conf"
            mf_state.write_text("version=v3\nbackend=nft\nports=443\nprofile=auto\nburst=25\nrate=54/minute\nnolimit=0\n", encoding="utf-8")
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            (bin_dir / "nft").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                if [ "${1:-}" = "list" ]; then
                    cat <<'NFT'
                table inet gotelegram_mekofix {
                  chain input {
                    counter packets 100 comment "trusted_nolimit"
                    counter packets 50 comment "other_limited"
                    counter packets 9000 comment "other_reject"
                  }
                }
                NFT
                fi
                exit 0
            """), encoding="utf-8")
            (bin_dir / "nft").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export V4_ROOT="{v4_root}"
                export MEKOFIX_DIR="{mf_dir}"
                export MEKOFIX_STATE="{mf_state}"
                export MEKOFIX_RULES="{mf_dir}/rules.sh"
                export MEKOFIX_LOG="{mf_dir}/mf.log"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                source "{ROOT / 'lib' / 'mekofix.sh'}"
                _v4_ssh_ports() {{ echo "22 2222"; }}
                _v4_require_root() {{ return 0; }}
                # W1-NET-23: legacy 1.0 state without V4_PROFILE must load V4_PROFILE=v1 and allow clearing V4_EXTRA_PORTS
                V4_EXTRA_PORTS="8443"
                _v4_state_load
                echo "LEGACY_PROF=$V4_PROFILE"
                echo "CLEARED_EXTRA=[$V4_EXTRA_PORTS]"
                # W1-NET-09: V4_EXTRA_PORTS range covering SSH port must be rejected by v4_install
                if V4_EXTRA_PORTS="1-1024" v4_install 443 >/dev/null 2>&1; then echo "RANGE_BAD"; exit 1; fi
                if V4_EXTRA_PORTS="8443,2222" v4_install 443 >/dev/null 2>&1; then echo "PORT_BAD"; exit 1; fi
                if v4_upgrade_if_needed 22 >/dev/null 2>&1; then echo "UPG_SSH_BAD"; exit 1; fi
                echo "SSH_RANGE_GUARD=OK"
                # W1-NET-12: mekofix_autotune cap must be anchored to MEKOFIX_BASE_BURST (not unbounded 2*burst)
                mekofix_autotune
                mekofix_autotune
                mekofix_autotune
                echo "FINAL_BURST=$(mekofix_state_get burst)"
                # W1-NET-13: mekofix_is_active detects live nft table even when rules.sh is absent
                rm -f "$MEKOFIX_RULES"
                mekofix_is_active && echo "LIVE_NFT_ACTIVE=OK"
                # W1-NET-23: mekofix_apply rejects shell injection in ports
                if mekofix_apply v3 "443;id" nft >/dev/null 2>&1; then echo "BAD_PORTS_ACCEPTED"; exit 1; fi
                echo "PORTS_GUARD=OK"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("LEGACY_PROF=v1", res.stdout)
            self.assertIn("CLEARED_EXTRA=[]", res.stdout)
            self.assertIn("SSH_RANGE_GUARD=OK", res.stdout)
            self.assertIn("FINAL_BURST=30", res.stdout)
            self.assertIn("LIVE_NFT_ACTIVE=OK", res.stdout)
            self.assertIn("PORTS_GUARD=OK", res.stdout)

    def test_logbudget_glob_safety_atop_trim_and_journald_rc(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cwd_dir = tmp / "cwd"; cwd_dir.mkdir()
            (cwd_dir / "gotelegram-bot").write_text("x", encoding="utf-8")
            (cwd_dir / "access.log.1").write_text("x", encoding="utf-8")

            atop_dir = tmp / "atop"; atop_dir.mkdir()
            old_atop = atop_dir / "atop_20250101"
            old_atop.write_bytes(b"A" * 5000)
            today_str = subprocess.check_output(["date", "+%Y%m%d"], text=True).strip()
            today_atop = atop_dir / f"atop_{today_str}"
            today_atop.write_bytes(b"B" * 5000)

            res = run_bash(textwrap.dedent(f"""\
                cd "{cwd_dir}"
                source "{ROOT / 'lib' / 'logbudget.sh'}"
                _logb_set_name_args "gotelegram* access.log*"
                printf 'ARGS=%s\\n' "${{_LOGB_NAME_ARGS[*]}}"
                # Budget 6000 bytes: must delete old atop_20250101 while keeping today's active atop file
                _logb_trim_dir "{atop_dir}" "" 6000
                [ ! -f "{old_atop}" ] && echo "OLD_ATOP_TRIMMED=OK"
                [ -f "{today_atop}" ] && echo "TODAY_ATOP_KEPT=OK"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("ARGS=( -name gotelegram* -o -name access.log* )", res.stdout)
            self.assertIn("OLD_ATOP_TRIMMED=OK", res.stdout)
            self.assertIn("TODAY_ATOP_KEPT=OK", res.stdout)

    def test_stats_history_preservation_anchored_dpt_and_edgeips_cgnat(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stats_dir = tmp / "run_gt"; stats_dir.mkdir()
            opt_dir = tmp / "opt"; opt_dir.mkdir()
            hist = opt_dir / "stats_history.csv"
            orig_csv = "epoch,proxy_bytes,site_bytes\n1700000000,1000,200\n1700000060,2500,500\n"
            hist.write_text(orig_csv, encoding="utf-8")
            cfg = opt_dir / "config.json"
            cfg.write_text(json.dumps({"port": 443, "stats_enabled": True}), encoding="utf-8")

            bin_dir = tmp / "bin"; bin_dir.mkdir()
            ip_bin_dir = tmp / "ip_bin"; ip_bin_dir.mkdir()
            # Failing sort simulates OOM / disk full during cleanup
            (bin_dir / "sort").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            (bin_dir / "sort").chmod(0o755)
            # Mock iptables with dpt:4430 listed BEFORE dpt:443 to test prefix-collision anchoring
            (bin_dir / "iptables").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                if [ "${1:-}" = "-L" ]; then
                    cat <<'IPT'
                Chain GOTELEGRAM_STATS (1 references)
                    pkts      bytes target     prot opt in     out     source               destination
                     999     999999            tcp  --  *      *       0.0.0.0/0            0.0.0.0/0            tcp dpt:4430
                      42      12345            tcp  --  *      *       0.0.0.0/0            0.0.0.0/0            tcp dpt:443
                       7        777            tcp  --  lo     *       0.0.0.0/0            0.0.0.0/0            tcp dpt:8443
                IPT
                fi
                exit 0
            """), encoding="utf-8")
            (bin_dir / "iptables").chmod(0o755)
            (ip_bin_dir / "ip").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                cat <<'IPOUT'
                2: eth0    inet 203.0.113.10/24 scope global eth0
                3: tailscale0    inet 100.64.0.1/32 scope global tailscale0
                4: wg1    inet 100.127.255.254/32 scope global wg1
                5: eth1    inet 100.63.0.1/24 scope global eth1
                6: eth2    inet 100.128.0.1/24 scope global eth2
                IPOUT
            """), encoding="utf-8")
            (ip_bin_dir / "ip").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export STATS_DIR="{stats_dir}"
                export HISTORY_FILE="{hist}"
                export USER_HISTORY_FILE="{opt_dir}/user_stats_history.csv"
                export CURRENT_SNAPSHOT="{stats_dir}/stats_current.json"
                export CONFIG_FILE="{cfg}"
                export TELEMT_CONFIG_FILE="{opt_dir}/telemt.toml"
                export STATS_CLEANUP_STAMP="{stats_dir}/cleanup.stamp"
                source "{ROOT / 'lib' / 'stats.sh'}"
                # W1-NET-17: cleanup failure must NOT wipe HISTORY_FILE
                if stats_cleanup_history; then echo "CLEANUP_UNEXPECTED_OK"; exit 1; fi
                echo "CLEANUP_FAILED_SAFELY=OK"
                # W1-NET-18: dpt:443 must NOT match dpt:4430
                stats_collect
                # W1-NET-24: show_traffic_stats must restore previous INT trap
                trap 'echo CALLER_INT_TRAP' INT
                show_traffic_stats 2>/dev/null
                trap -p INT
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("CLEANUP_FAILED_SAFELY=OK", res.stdout)
            self.assertIn("CALLER_INT_TRAP", res.stdout)
            # History CSV must remain completely intact (not overwritten with 0 bytes)
            self.assertTrue(hist.read_text(encoding="utf-8").startswith(orig_csv))
            cur = json.loads((stats_dir / "stats_current.json").read_text(encoding="utf-8"))
            self.assertEqual(cur["proxy_bytes"], 12345)
            self.assertEqual(cur["proxy_pkts"], 42)
            self.assertEqual(cur["site_bytes"], 777)

            # W1-NET-18: edgeips_list excludes CGNAT 100.64.0.0/10 but keeps 100.63/100.128/public
            res2 = run_bash(textwrap.dedent(f"""\
                export PATH="{ip_bin_dir}:$PATH"
                source "{ROOT / 'lib' / 'edgeips.sh'}"
                edgeips_list
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            ips = res2.stdout.splitlines()
            self.assertIn("203.0.113.10", ips)
            self.assertIn("100.63.0.1", ips)
            self.assertIn("100.128.0.1", ips)
            self.assertNotIn("100.64.0.1", ips)
            self.assertNotIn("100.127.255.254", ips)

    def test_warp_probe_failopen_recovery_foreign_table_and_clean_stdout(self):
        import socket
        import threading

        # 1) Live server: accepts, reads 1 byte, replies/closes immediately -> probe MUST succeed (rc=0)
        live_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        live_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        live_sock.bind(("127.0.0.1", 0))
        live_sock.listen(5)
        live_port = live_sock.getsockname()[1]

        # 2) Blackhole server (simulates Cloudflare edge fake-handshake): accepts TCP connect, never replies -> MUST fail (rc=1)
        bh_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        bh_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        bh_sock.bind(("127.0.0.1", 0))
        bh_sock.listen(5)
        bh_port = bh_sock.getsockname()[1]

        stop_ev = threading.Event()
        held_conns = []

        def serve_live():
            live_sock.settimeout(0.2)
            while not stop_ev.is_set():
                try:
                    c, _ = live_sock.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                try:
                    c.settimeout(1.0)
                    c.recv(16)
                    c.sendall(b"X")
                except OSError:
                    pass
                finally:
                    c.close()

        def serve_bh():
            bh_sock.settimeout(0.2)
            while not stop_ev.is_set():
                try:
                    c, _ = bh_sock.accept()
                    held_conns.append(c)
                except socket.timeout:
                    continue
                except OSError:
                    break

        t1 = threading.Thread(target=serve_live, daemon=True)
        t2 = threading.Thread(target=serve_bh, daemon=True)
        t1.start(); t2.start()

        try:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                cfg = tmp / "config.json"
                cfg.write_text(json.dumps({"warp_egress": "on", "warp_tier": "free"}), encoding="utf-8")
                tcfg = tmp / "telemt.toml"
                tcfg.write_text("use_middle_proxy = true\n", encoding="utf-8")
                ip_log = tmp / "ip.log"
                bin_dir = tmp / "bin"; bin_dir.mkdir()
                # Mock `ip`: table 7788 holds a FOREIGN route on dev eth0
                (bin_dir / "ip").write_text(textwrap.dedent(f"""\
                    #!/usr/bin/env bash
                    echo "$*" >> "{ip_log}"
                    if [ "${{1:-}}" = "route" ] && [ "${{2:-}}" = "show" ]; then
                        echo "default via 10.0.0.1 dev eth0"
                        exit 0
                    fi
                    if [ "${{1:-}}" = "rule" ] && [ "${{2:-}}" = "list" ]; then
                        exit 0
                    fi
                    exit 0
                """), encoding="utf-8")
                (bin_dir / "ip").chmod(0o755)
                (bin_dir / "systemctl").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
                (bin_dir / "systemctl").chmod(0o755)

                res = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export GOTELEGRAM_DIR="{tmp}"
                    export GOTELEGRAM_CONFIG="{cfg}"
                    export TELEMT_CONFIG="{tcfg}"
                    export WARP_LOG="{tmp}/warp.log"
                    export WARP_FAIL_FILE="{tmp}/warp.fail"
                    export WARP_RESCUE_FILE="{tmp}/warp.rescue"
                    export WARP_NOTE_FILE="{tmp}/warp.note"
                    export WARP_TIER_TS_FILE="{tmp}/warp.tier_ts"
                    source "{ROOT / 'lib' / 'common.sh'}"
                    GOTELEGRAM_DIR="{tmp}"
                    GOTELEGRAM_CONFIG="{cfg}"
                    TELEMT_CONFIG="{tcfg}"
                    source "{ROOT / 'lib' / 'warp_connector.sh'}"
                    source "{ROOT / 'lib' / 'warp_egress.sh'}"
                    # W1-NET-01 / W1-NET-14: real-response probe succeeds on live, fails on blackhole
                    _warp_endpoint_responds 127.0.0.1 {live_port} 2 && echo "LIVE_PROBE=OK"
                    if _warp_endpoint_responds 127.0.0.1 {bh_port} 1; then echo "BH_BAD"; exit 1; fi
                    echo "BH_PROBE=BLOCKED"
                    # W1-NET-15: _warp_teardown_routing must NOT flush foreign table 7788
                    _warp_teardown_routing
                    # W1-NET-01: unified watchdog with use_middle_proxy=true enters recoverable fo=1 on strike 3 (keeps warp_egress=on!), calls reissue at strike 2, and recovers when healthy!
                    _REISSUE_CALLS=0
                    _HEALTH_OK=0
                    _ROUTE_ON=1
                    _warp_health() {{ [ "$_HEALTH_OK" = "1" ]; }}
                    _warp_routing_present() {{ [ "$_ROUTE_ON" = "1" ]; }}
                    _warp_setup_routing() {{ _ROUTE_ON=1; return 0; }}
                    _warp_teardown_routing() {{ _ROUTE_ON=0; return 0; }}
                    _warp_refresh_tier() {{ return 0; }}
                    warp_egress_reissue() {{ _REISSUE_CALLS=$((_REISSUE_CALLS + 1)); return 1; }}
                    _warp_watch_core  # strike 1
                    _warp_watch_core  # strike 2 -> triggers reissue
                    _warp_watch_core  # strike 3 -> enters recoverable fail-open (fo=1), warp_egress stays on!
                    echo "AFTER3_ROUTE=$_ROUTE_ON REISSUE=$_REISSUE_CALLS FAIL=$(cat "$WARP_FAIL_FILE") CFG_WARP=$(jq -r .warp_egress "{cfg}")"
                    _HEALTH_OK=1
                    _warp_watch_core  # recovery!
                    echo "AFTER_REC_ROUTE=$_ROUTE_ON FAIL_EXISTS=$([ -f "$WARP_FAIL_FILE" ] && echo 1 || echo 0)"
                    # W1-CORE-09: _warp_apply_key_locked stdout must be strictly clean even when wgcf/wc_* print noise
                    wc_down() {{ echo "NOISY_DOWN"; return 0; }}
                    wc_apply_plus_wgcf() {{ echo "NOISY_APPLY"; wc_reason ok; return 0; }}
                    wc_generate_profile() {{ echo "NOISY_WGCF_GENERATE_BANNER"; return 0; }}
                    wc_build_warp_conf() {{ echo "NOISY_BUILD"; return 0; }}
                    wc_up() {{ echo "NOISY_UP"; return 0; }}
                    wc_persist_iface() {{ echo "NOISY_PERSIST"; return 0; }}
                    wc_verify_iface() {{ echo "plus"; }}
                    KEY_OUT=$(_warp_apply_key_locked "AAAA-BBBB-CCCC-DDDD")
                    echo "KEY_STDOUT=[$KEY_OUT]"
                """))
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn("LIVE_PROBE=OK", res.stdout)
                self.assertIn("BH_PROBE=BLOCKED", res.stdout)
                self.assertNotIn("route flush table 7788", ip_log.read_text(encoding="utf-8"))
                self.assertIn("AFTER3_ROUTE=0 REISSUE=1", res.stdout)
                self.assertIn(":1 CFG_WARP=on", res.stdout)
                self.assertIn("AFTER_REC_ROUTE=1 FAIL_EXISTS=0", res.stdout)
                self.assertIn("KEY_STDOUT=[ok]", res.stdout)
        finally:
            stop_ev.set()
            for c in held_conns:
                try:
                    c.close()
                except OSError:
                    pass
            live_sock.close()
            bh_sock.close()

    def test_pipefail_large_output_no_sigpipe(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            # Generate >200 KB output with the target match on line 1 (maximizes SIGPIPE risk under pipefail!)
            (bin_dir / "nft").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                echo "queue num 201 bypass"
                python3 -c 'print(("x" * 100 + "\\n") * 2500)'
            """), encoding="utf-8")
            (bin_dir / "nft").chmod(0o755)
            (bin_dir / "iptables-save").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                echo "-A FOREIGN_DPI_PRE -j NFQUEUE --queue-num 202 --queue-bypass"
                python3 -c 'print(("# " + "y" * 100 + "\\n") * 2500)'
            """), encoding="utf-8")
            (bin_dir / "iptables-save").chmod(0o755)
            (bin_dir / "systemctl").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                if [ "${1:-}" = "list-unit-files" ]; then
                    echo "zapret2.service enabled"
                    echo "mtpr-synfix.service enabled"
                    echo "gotelegram-warp-watch.timer enabled"
                    python3 -c 'print(("dummy-unit-padding-0000000000.service static\\n") * 5000)'
                    exit 0
                fi
                if [ "${1:-}" = "is-active" ]; then exit 0; fi
                exit 0
            """), encoding="utf-8")
            (bin_dir / "systemctl").chmod(0o755)
            (bin_dir / "nginx").write_text(textwrap.dedent("""\
                #!/usr/bin/env bash
                if [ "${1:-}" = "-V" ]; then
                    echo "configure arguments: --with-stream=dynamic" >&2
                    exit 0
                fi
                if [ "${1:-}" = "-T" ]; then
                    echo "load_module modules/ngx_stream_module.so;"
                    python3 -c 'print(("# " + "z" * 100 + "\\n") * 2500)'
                    exit 0
                fi
                exit 0
            """), encoding="utf-8")
            (bin_dir / "nginx").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                set -uo pipefail
                export PATH="{bin_dir}:$PATH"
                export V4_ROOT="{tmp}/v4"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                source "{ROOT / 'lib' / 'mekofix.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                source "{ROOT / 'lib' / 'metrics.sh'}"
                _v4_queue_in_use 201 && echo "Q201=OK"
                _v4_queue_in_use 202 && echo "Q202=OK"
                _v4_foreign_found >/dev/null && echo "V4_FOREIGN=OK"
                mekofix_foreign_found >/dev/null && echo "MF_FOREIGN=OK"
                shared443_detect_nginx_stream && echo "S443_STREAM=OK"
                echo "WATCH=$(warp_watch_status)"
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("Q201=OK", res.stdout)
            self.assertIn("Q202=OK", res.stdout)
            self.assertIn("V4_FOREIGN=OK", res.stdout)
            self.assertIn("MF_FOREIGN=OK", res.stdout)
            self.assertIn("S443_STREAM=OK", res.stdout)
            self.assertIn("WATCH=on:", res.stdout)


class TestWave2ShellFixes(unittest.TestCase):
    def test_w2_live_02_shared443_valid_target_ipv4_ipv6_host_and_rejections(self):
        script = textwrap.dedent(f"""\
            source "{ROOT / 'lib' / 'common.sh'}"
            source "{ROOT / 'lib' / 'shared443.sh'}"
            ok_cases=(
                "127.0.0.1:7443"
                "0.0.0.0:443"
                "255.255.255.255:65535"
                "10.0.0.1:1"
                "[::1]:7443"
                "[2001:db8::1]:443"
                "[::]:8443"
                "[1:2:3:4:5:6:7:8]:443"
                "[1:2:3:4:5:6::7]:443"
                "[::1:2:3:4:5:6:7]:443"
                "[1:2:3:4:5:6:7::]:443"
                "localhost:8443"
                "proxy.example.com:443"
            )
            bad_cases=(
                ""
                "127.0.0.1:0"
                "127.0.0.1:07443"
                "127.0.0.1:65536"
                "127.0.0.1:99999999999999999999"
                "256.0.0.1:7443"
                "01.0.0.1:7443"
                "127.0.0.1"
                "127.0.0.1:7443; evil"
                "127.0.0.1:7443 {{ }}"
                "127.0.0.1:7443 extra"
                "[]:7443"
                "[deadbeef]:7443"
                "[1::2::3]:7443"
                "[:::]:7443"
                "[:1]:7443"
                "[12345::1]:7443"
                "[1:2:3:4:5:6:7:8:9]:443"
                "[1:2:3]:443"
                "[1:2:3:4:5:6:7::8]:443"
                "[1:2:3:4:5:6:7:8::]:443"
                "[::1:2:3:4:5:6:7:8]:443"
                "[::1]:0443"
                "bad..example.com:443"
                "localhost:0"
                "localhost:70000"
            )
            for t in "${{ok_cases[@]}}"; do
                if ! _shared443_valid_target "$t"; then
                    echo "UNEXPECTED_REJECT:$t"
                    exit 1
                fi
            done
            for t in "${{bad_cases[@]}}"; do
                if _shared443_valid_target "$t"; then
                    echo "UNEXPECTED_ACCEPT:$t"
                    exit 2
                fi
            done
            if _shared443_valid_target $'127.0.0.1:7443\\nevil'; then
                echo "UNEXPECTED_ACCEPT:newline"
                exit 3
            fi
            if _shared443_valid_target $'127.0.0.1:7443\\revil'; then
                echo "UNEXPECTED_ACCEPT:cr"
                exit 4
            fi
            echo "TARGETS_OK"
        """)
        res = run_bash(script)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("TARGETS_OK", res.stdout)

    def test_w2_live_01_shared443_disable_preserves_telemt_when_inactive_or_web_front(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            bin_dir = tmp / "bin"; bin_dir.mkdir()
            sc_log = tmp / "systemctl.log"
            (bin_dir / "nginx").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "nginx").chmod(0o755)
            (bin_dir / "systemctl").write_text(
                f"#!/usr/bin/env bash\necho \"$*\" >> \"{sc_log}\"\nexit 0\n",
                encoding="utf-8",
            )
            (bin_dir / "systemctl").chmod(0o755)
            (bin_dir / "ss").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_dir / "ss").chmod(0o755)

            orig_toml = textwrap.dedent("""\
                [general.links]
                public_port = 443

                [server]
                port = 7443
                listen_addr_ipv4 = "127.0.0.1"

                [[server.listeners]]
                ip = "127.0.0.1"
                port = 7443

                [access.users]
                main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            """)

            # Case 1: had=0 (stream conf absent) -> shared443_disable 1 MUST NOT touch config.toml or restart telemt
            t1 = tmp / "case1.toml"
            t1.write_text(orig_toml, encoding="utf-8")
            res1 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TELEMT_CONFIG="{t1}"
                export SHARED443_STREAM_CONF="{tmp}/absent1.conf"
                export SHARED443_CONFIG="{tmp}/absent1.json"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                shared443_disable 1
            """))
            self.assertEqual(res1.returncode, 0, res1.stdout + res1.stderr)
            self.assertEqual(t1.read_text(encoding="utf-8"), orig_toml)
            self.assertFalse(sc_log.exists() and "restart telemt" in sc_log.read_text(encoding="utf-8"))

            # Case 2: had=1 BUT web_front_in_core is true -> shared443_disable 1 MUST NOT clobber config.toml
            t2 = tmp / "case2.toml"
            t2.write_text(orig_toml, encoding="utf-8")
            s2 = tmp / "active2.conf"
            s2.write_text("# stream\n", encoding="utf-8")
            sc_log.unlink(missing_ok=True)
            res2 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TELEMT_CONFIG="{t2}"
                export SHARED443_STREAM_CONF="{s2}"
                export SHARED443_CONFIG="{tmp}/active2.json"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                web_front_in_core() {{ return 0; }}
                shared443_disable 1
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            self.assertFalse(s2.exists())
            self.assertEqual(t2.read_text(encoding="utf-8"), orig_toml)
            self.assertNotIn("restart telemt", sc_log.read_text(encoding="utf-8") if sc_log.exists() else "")

            # Case 3: had=1 AND web_front_in_core is false -> shared443_disable 1 restores 0.0.0.0:443
            t3 = tmp / "case3.toml"
            t3.write_text(orig_toml, encoding="utf-8")
            s3 = tmp / "active3.conf"
            s3.write_text("# stream\n", encoding="utf-8")
            sc_log.unlink(missing_ok=True)
            res3 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export TELEMT_CONFIG="{t3}"
                export SHARED443_STREAM_CONF="{s3}"
                export SHARED443_CONFIG="{tmp}/active3.json"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                web_front_in_core() {{ return 1; }}
                shared443_disable 1
            """))
            self.assertEqual(res3.returncode, 0, res3.stdout + res3.stderr)
            self.assertFalse(s3.exists())
            parsed3 = tomllib.loads(t3.read_text(encoding="utf-8"))
            self.assertEqual(parsed3["server"]["port"], 443)
            self.assertEqual(parsed3["server"]["listeners"][0]["ip"], "0.0.0.0")
            self.assertEqual(parsed3["server"]["listeners"][0]["port"], 443)

    def test_w2_live_03_mekofix_v4_no_awk_v_escaped_dot_and_clean_gawk(self):
        import shutil
        v4_src = (ROOT / "lib" / "mekofix_v4.sh").read_text(encoding="utf-8")
        self.assertIsNone(
            re.search(r"awk\b[^\n]*-v\b[^\n]*\\\\\.", v4_src),
            "lib/mekofix_v4.sh must not use \\\\. inside awk -v regex variables",
        )
        # Also verify across all lib/*.sh
        for sh_file in sorted((ROOT / "lib").glob("*.sh")):
            txt = sh_file.read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"awk\b[^\n]*-v\b[^\n]*\\\\\.", txt),
                f"{sh_file.name} contains awk -v with \\\\.",
            )
        gawk = shutil.which("gawk")
        if gawk:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                bin_dir = tmp / "bin"; bin_dir.mkdir()
                (bin_dir / "awk").symlink_to(gawk)
                (bin_dir / "systemctl").write_text(
                    "#!/usr/bin/env bash\necho 'zapret2.service enabled'\necho 'nfqws@0.service enabled'\n",
                    encoding="utf-8",
                )
                (bin_dir / "systemctl").chmod(0o755)
                res = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export V4_ROOT="{tmp}/v4"
                    source "{ROOT / 'lib' / 'common.sh'}"
                    source "{ROOT / 'lib' / 'mekofix_v4.sh'}"
                    _v4_foreign_found
                """))
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertIn("zapret2.service", res.stdout)
                self.assertIn("nfqws.service", res.stdout)
                self.assertNotIn("escape sequence", res.stderr)

    def test_w2_live_04_selftest_passes_under_en_us_utf8(self):
        st_src = (ROOT / "lib" / "selftest.sh").read_text(encoding="utf-8")
        self.assertIn("LC_ALL=C sort -u \"$calls\"", st_src)
        res = subprocess.run(
            ["bash", "install.sh", "--selftest"],
            cwd=ROOT,
            env={**os.environ, "LC_ALL": "en_US.UTF-8"},
            text=True,
            capture_output=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, res.stdout[-1500:] + res.stderr)
        self.assertNotIn("провалено", res.stdout)

    def test_w2_perf_02_03_stats_collect_change_gated_low_forks_and_fast_warp_watch(self):
        import shutil
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            run_dir = tmp / "run"; run_dir.mkdir()
            snap_dir = run_dir / "snapshots"; snap_dir.mkdir()
            (snap_dir / "snap_legacy.json").write_text("{}", encoding="utf-8")
            opt_dir = tmp / "opt"; opt_dir.mkdir()
            cfg = opt_dir / "config.json"
            cfg.write_text(json.dumps({"port": 443, "stats_enabled": True}), encoding="utf-8")
            toml = opt_dir / "config.toml"
            toml.write_text("[server]\nport = 443\n", encoding="utf-8")
            cnt_file = tmp / "counters.txt"
            cnt_file.write_text("10 1000 2 200\n", encoding="utf-8")

            bin_dir = tmp / "bin"; bin_dir.mkdir()
            exec_log = tmp / "execs.log"
            for cmd in ("date", "stat", "cat", "mktemp", "chmod", "mv", "mkdir", "awk", "jq", "curl"):
                real = shutil.which(cmd)
                if real:
                    p = bin_dir / cmd
                    p.write_text(f"#!/usr/bin/env bash\necho {cmd} >> \"{exec_log}\"\nexec \"{real}\" \"$@\"\n", encoding="utf-8")
                    p.chmod(0o755)
            ipt = bin_dir / "iptables"
            ipt.write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo iptables >> "{exec_log}"
                if [ "${{1:-}}" = "-L" ] && [ "${{3:-}}" = "-v" ]; then
                    read -r pp pb sp sb < "{cnt_file}"
                    echo "$pp $pb tcp -- * * 0.0.0.0/0 0.0.0.0/0 tcp dpt:443"
                    echo "$sp $sb tcp -- lo * 0.0.0.0/0 0.0.0.0/0 tcp dpt:8443"
                fi
                exit 0
            """), encoding="utf-8")
            ipt.chmod(0o755)

            guard_log = tmp / "guard.log"
            script = textwrap.dedent(f"""\
                export PATH="{bin_dir}:/opt/homebrew/bin:/usr/bin:/bin"
                export STATS_DIR="{run_dir}" SNAPSHOTS_DIR="{snap_dir}"
                export CURRENT_SNAPSHOT="{run_dir}/stats_current.json"
                export HISTORY_FILE="{opt_dir}/h.csv" USER_HISTORY_FILE="{opt_dir}/u.csv"
                export CONFIG_FILE="{cfg}" TELEMT_CONFIG="{toml}" TELEMT_CONFIG_FILE="{toml}"
                export STATS_CLEANUP_STAMP="{run_dir}/cleanup" USER_STATS_COLLECT_STAMP="{run_dir}/u.stamp"
                export EDGEIPS_STAMP="{run_dir}/edgeips.last" EDGEIPS_SSH_STAMP="{run_dir}/edgeips.ssh"
                source "{ROOT / 'lib' / 'stats.sh'}"
                source "{ROOT / 'lib' / 'edgeips.sh'}"
                edgeips_ssh_guard() {{ echo "guard" >> "{guard_log}"; }}
                # Pre-populate edgeips stamp with current ts so sample is in cooldown
                printf -v _now '%(%s)T' -1
                printf '%s\\n' "$_now" > "$EDGEIPS_STAMP"
                printf '%s\\n' "$_now" > "$STATS_CLEANUP_STAMP"

                # 1) First call writes snapshot, cleans snapshots/, runs guard once
                stats_collect
                [ ! -d "$SNAPSHOTS_DIR" ] || {{ echo "SNAP_DIR_LEFT"; exit 1; }}
                [ -f "$CURRENT_SNAPSHOT" ] || {{ echo "NO_CUR_SNAP"; exit 2; }}

                # 2) Three consecutive idle ticks (identical counters): must NOT fork date/mktemp/chmod/cat/mv/stat
                : > "{exec_log}"
                stats_collect
                stats_collect
                stats_collect
                cp "{exec_log}" "{tmp}/idle_execs.log"

                # 3) Counter change MUST immediately rewrite snapshot
                echo "15 2500 3 300" > "{cnt_file}"
                stats_collect
                cat "$CURRENT_SNAPSHOT"

                # 4) Direct stats_is_enabled honors immediate config.json change
                printf '{{"port":443,"stats_enabled":false}}\\n' > "$CONFIG_FILE"
                if stats_is_enabled; then
                    echo "DIRECT_ENABLED_STALE"
                    exit 3
                fi
                echo "DIRECT_DISABLED_OK"
            """)
            res = run_bash(script)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn('"proxy_bytes":2500', res.stdout)
            self.assertIn('"site_bytes":300', res.stdout)
            self.assertIn("DIRECT_DISABLED_OK", res.stdout)
            # Guard ran once on first tick, throttled on ticks 2..5
            self.assertEqual(len(guard_log.read_text(encoding="utf-8").splitlines()), 1)
            # Idle ticks executed only iptables + awk (<= 2 cmds/tick, zero date/mktemp/chmod/cat/mv)
            idle_cmds = (tmp / "idle_execs.log").read_text(encoding="utf-8").splitlines()
            self.assertLessEqual(len(idle_cmds), 6, idle_cmds)
            for forbidden in ("date", "mktemp", "chmod", "cat", "mv", "jq", "curl"):
                self.assertNotIn(forbidden, idle_cmds, idle_cmds)

            # W2-PERF-03: warp_watch_status queries only gotelegram-warp-watch.timer --no-legend (not all units)
            sc_args_log = tmp / "sc_args.log"
            sc_bin = tmp / "sc_bin"; sc_bin.mkdir()
            (sc_bin / "systemctl").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "$*" >> "{sc_args_log}"
                if [ "${{1:-}}" = "list-unit-files" ]; then
                    if [ "${{2:-}}" = "gotelegram-warp-watch.timer" ]; then
                        echo "gotelegram-warp-watch.timer enabled"
                    fi
                    exit 0
                fi
                if [ "${{1:-}}" = "is-active" ]; then exit 0; fi
                exit 0
            """), encoding="utf-8")
            (sc_bin / "systemctl").chmod(0o755)
            res_m = run_bash(textwrap.dedent(f"""\
                export PATH="{sc_bin}:$PATH"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'metrics.sh'}"
                echo "WS=$(warp_watch_status)"
            """))
            self.assertEqual(res_m.returncode, 0, res_m.stdout + res_m.stderr)
            self.assertIn("WS=on:", res_m.stdout)
            self.assertTrue(sc_args_log.exists(), "systemctl stub was never invoked")
            sc_lines = sc_args_log.read_text(encoding="utf-8").splitlines()
            # Never invoke bare `list-unit-files` without an explicit unit name
            for line in sc_lines:
                if line.startswith("list-unit-files"):
                    self.assertIn("gotelegram-warp-watch.timer", line)
                    self.assertIn("--no-legend", line)
            timer_file_present = (
                Path("/etc/systemd/system/gotelegram-warp-watch.timer").is_file()
                or Path("/lib/systemd/system/gotelegram-warp-watch.timer").is_file()
            )
            if not timer_file_present:
                self.assertIn("list-unit-files gotelegram-warp-watch.timer --no-legend", sc_lines)
            metrics_src = (ROOT / "lib" / "metrics.sh").read_text(encoding="utf-8")
            self.assertIn("systemctl list-unit-files gotelegram-warp-watch.timer --no-legend", metrics_src)

    def test_w2_rev_02_shared443_disable_gates_on_nginx_release(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            orig_toml = textwrap.dedent("""\
                [general.links]
                public_port = 443

                [server]
                port = 7443
                listen_addr_ipv4 = "127.0.0.1"

                [[server.listeners]]
                ip = "127.0.0.1"
                port = 7443

                [access.users]
                main = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
            """)

            # Case A: nginx -t fails -> nginx_released=0 -> MUST NOT rewrite telemt or restart telemt
            bin_a = tmp / "bin_a"; bin_a.mkdir()
            sc_a = tmp / "sc_a.log"
            (bin_a / "nginx").write_text("#!/usr/bin/env bash\nexit 1\n", encoding="utf-8")
            (bin_a / "nginx").chmod(0o755)
            (bin_a / "systemctl").write_text(f"#!/usr/bin/env bash\necho \"$*\" >> \"{sc_a}\"\nexit 0\n", encoding="utf-8")
            (bin_a / "systemctl").chmod(0o755)
            (bin_a / "ss").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_a / "ss").chmod(0o755)
            t_a = tmp / "a.toml"; t_a.write_text(orig_toml, encoding="utf-8")
            s_a = tmp / "a.conf"; s_a.write_text("# stream\n", encoding="utf-8")
            res_a = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_a}:$PATH"
                export TELEMT_CONFIG="{t_a}"
                export SHARED443_STREAM_CONF="{s_a}"
                export SHARED443_CONFIG="{tmp}/a.json"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                web_front_in_core() {{ return 1; }}
                shared443_disable 1
            """))
            self.assertEqual(res_a.returncode, 0, res_a.stdout + res_a.stderr)
            self.assertEqual(t_a.read_text(encoding="utf-8"), orig_toml)
            self.assertFalse(sc_a.exists() and "restart telemt" in sc_a.read_text(encoding="utf-8"))
            self.assertNotIn("shared-443 снят", res_a.stdout)

            # Case B: nginx -t passes, reload runs, BUT ss still shows nginx bound on :443 -> MUST NOT rewrite telemt
            bin_b = tmp / "bin_b"; bin_b.mkdir()
            sc_b = tmp / "sc_b.log"
            (bin_b / "nginx").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_b / "nginx").chmod(0o755)
            (bin_b / "systemctl").write_text(f"#!/usr/bin/env bash\necho \"$*\" >> \"{sc_b}\"\nexit 0\n", encoding="utf-8")
            (bin_b / "systemctl").chmod(0o755)
            (bin_b / "ss").write_text(
                "#!/usr/bin/env bash\necho 'LISTEN 0 511 0.0.0.0:443 0.0.0.0:* users:((\"nginx\",pid=123,fd=6))'\n",
                encoding="utf-8",
            )
            (bin_b / "ss").chmod(0o755)
            (bin_b / "sleep").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_b / "sleep").chmod(0o755)
            t_b = tmp / "b.toml"; t_b.write_text(orig_toml, encoding="utf-8")
            s_b = tmp / "b.conf"; s_b.write_text("# stream\n", encoding="utf-8")
            res_b = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_b}:$PATH"
                export TELEMT_CONFIG="{t_b}"
                export SHARED443_STREAM_CONF="{s_b}"
                export SHARED443_CONFIG="{tmp}/b.json"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                web_front_in_core() {{ return 1; }}
                shared443_disable 1
            """))
            self.assertEqual(res_b.returncode, 0, res_b.stdout + res_b.stderr)
            self.assertEqual(t_b.read_text(encoding="utf-8"), orig_toml)
            sc_b_txt = sc_b.read_text(encoding="utf-8") if sc_b.exists() else ""
            self.assertIn("reload nginx", sc_b_txt)
            self.assertNotIn("restart telemt", sc_b_txt)
            self.assertNotIn("shared-443 снят", res_b.stdout)

            # Case C: nginx -t passes and ss is absent -> nginx_released=1 -> restores telemt
            bin_c = tmp / "bin_c"; bin_c.mkdir()
            sc_c = tmp / "sc_c.log"
            (bin_c / "nginx").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (bin_c / "nginx").chmod(0o755)
            (bin_c / "systemctl").write_text(f"#!/usr/bin/env bash\necho \"$*\" >> \"{sc_c}\"\nexit 0\n", encoding="utf-8")
            (bin_c / "systemctl").chmod(0o755)
            t_c = tmp / "c.toml"; t_c.write_text(orig_toml, encoding="utf-8")
            s_c = tmp / "c.conf"; s_c.write_text("# stream\n", encoding="utf-8")
            res_c = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_c}:/usr/bin:/bin"
                export TELEMT_CONFIG="{t_c}"
                export SHARED443_STREAM_CONF="{s_c}"
                export SHARED443_CONFIG="{tmp}/c.json"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'shared443.sh'}"
                command() {{ [ "$1" = "-v" ] && [ "$2" = "ss" ] && return 1; builtin command "$@"; }}
                web_front_in_core() {{ return 1; }}
                shared443_disable 1
            """))
            self.assertEqual(res_c.returncode, 0, res_c.stdout + res_c.stderr)
            parsed_c = tomllib.loads(t_c.read_text(encoding="utf-8"))
            self.assertEqual(parsed_c["server"]["port"], 443)
            self.assertEqual(parsed_c["server"]["listeners"][0]["ip"], "0.0.0.0")
            self.assertIn("restart telemt", sc_c.read_text(encoding="utf-8"))

    def test_w2_rev_04_08_09_stats_user_minute_drift_tmp_symlink_and_edgeips_interval(self):
        import shutil
        stats_src = (ROOT / "lib" / "stats.sh").read_text(encoding="utf-8")
        # W2-REV-09: unused GOTELEGRAM_STATS_DAEMON=1 removed from systemd ExecStart
        self.assertNotIn("GOTELEGRAM_STATS_DAEMON", stats_src)
        # W2-REV-08: tmp path uses BASHPID:-$$
        self.assertIn("${CURRENT_SNAPSHOT}.tmp.${BASHPID:-$$}", stats_src)

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            run_dir = tmp / "run"; run_dir.mkdir()
            opt_dir = tmp / "opt"; opt_dir.mkdir()
            cfg = opt_dir / "config.json"
            cfg.write_text(json.dumps({"port": 443, "stats_enabled": False}), encoding="utf-8")
            toml = opt_dir / "config.toml"
            toml.write_text('[access.users]\n"alice" = "' + ("a" * 32) + '"\n', encoding="utf-8")
            uhist = opt_dir / "user_stats_history.csv"
            ustamp = run_dir / "last_user_stats_minute"
            curl_log = tmp / "curl.log"

            bin_dir = tmp / "bin"; bin_dir.mkdir()
            (bin_dir / "curl").write_text(textwrap.dedent(f"""\
                #!/usr/bin/env bash
                echo "$*" >> "{curl_log}"
                printf '{{"data":{{"total_octets":100,"current_connections":1,"active_unique_ips":1,"recent_unique_ips":1}}}}\\n'
            """), encoding="utf-8")
            (bin_dir / "curl").chmod(0o755)
            # Ensure jq is available (real or minimal stub)
            if not shutil.which("jq"):
                (bin_dir / "jq").write_text("#!/usr/bin/env bash\nprintf '100\\t1\\t1\\t1\\n'\n", encoding="utf-8")
                (bin_dir / "jq").chmod(0o755)

            # 1) W2-REV-04: stats_collect_users(m-1) then stats_collect_users(m) MUST NOT skip minute m
            import time as _time
            base_min = (int(_time.time()) // 60) * 60
            prev_min = base_min - 60
            res_u = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export STATS_DIR="{run_dir}"
                export USER_HISTORY_FILE="{uhist}"
                export USER_STATS_COLLECT_STAMP="{ustamp}"
                export TELEMT_CONFIG_FILE="{toml}"
                export STATS_CLEANUP_STAMP="{run_dir}/cleanup"
                printf '%s\\n' "{base_min}" > "$STATS_CLEANUP_STAMP"
                source "{ROOT / 'lib' / 'stats.sh'}"
                stats_collect_users {base_min - 1}
                stats_collect_users {base_min}
                stats_collect_users {base_min + 1}
            """))
            self.assertEqual(res_u.returncode, 0, res_u.stdout + res_u.stderr)
            rows = uhist.read_text(encoding="utf-8").splitlines()
            epochs = [r.split(",")[0] for r in rows[1:]]
            self.assertEqual(epochs, [str(prev_min), str(base_min)], rows)
            # base_min + 1 was fast-path skipped (only 2 curl calls total: for prev_min and base_min)
            self.assertEqual(len(curl_log.read_text(encoding="utf-8").splitlines()), 2)

            # 2) W2-REV-08: pre-existing symlink at ${CURRENT_SNAPSHOT}.tmp.${BASHPID:-$$} is unlinked, target untouched
            victim = tmp / "victim.txt"
            victim.write_text("DO_NOT_TOUCH", encoding="utf-8")
            snap = run_dir / "stats_current.json"
            res_sym = run_bash(textwrap.dedent(f"""\
                export STATS_DIR="{run_dir}"
                export CURRENT_SNAPSHOT="{snap}"
                source "{ROOT / 'lib' / 'stats.sh'}"
                ln -s "{victim}" "${{CURRENT_SNAPSHOT}}.tmp.${{BASHPID:-$$}}"
                _stats_write_current_json '{{"ts":100,"proxy_bytes":42}}' "42:1:0:0" 100
            """))
            self.assertEqual(res_sym.returncode, 0, res_sym.stdout + res_sym.stderr)
            self.assertEqual(victim.read_text(encoding="utf-8"), "DO_NOT_TOUCH")
            self.assertIn('"proxy_bytes":42', snap.read_text(encoding="utf-8"))

            # 3) W2-REV-09: stats_collect honors EDGEIPS_SSH_INTERVAL < 30
            guard_log = tmp / "guard_fast.log"
            res_g = run_bash(textwrap.dedent(f"""\
                export STATS_DIR="{run_dir}"
                export SNAPSHOTS_DIR="{run_dir}/snapshots"
                export CURRENT_SNAPSHOT="{snap}"
                export CONFIG_FILE="{cfg}"
                export EDGEIPS_SSH_INTERVAL=1
                source "{ROOT / 'lib' / 'stats.sh'}"
                edgeips_ssh_guard() {{ echo "$2" >> "{guard_log}"; }}
                stats_collect
                sleep 1.1
                stats_collect
            """))
            self.assertEqual(res_g.returncode, 0, res_g.stdout + res_g.stderr)
            self.assertEqual(len(guard_log.read_text(encoding="utf-8").splitlines()), 2)


class MetricsAndPeriodicLoadFixesTests(unittest.TestCase):
    """Regression suite for 1-vCPU Load Average & fork-storm elimination across metrics, WARP, stats, and timers."""

    def test_met_probe_single_python_process_protocol_scoring_ipv6_and_injection_safety(self):
        import socket
        import struct
        import threading

        stop = threading.Event()
        closers = []
        received_frames = []

        def start_tcp_server(mode: str, family=socket.AF_INET):
            srv = socket.socket(family, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            bind_host = "::1" if family == socket.AF_INET6 else "127.0.0.1"
            srv.bind((bind_host, 0))
            srv.listen(64)
            port = srv.getsockname()[1]
            held = []

            def run():
                srv.settimeout(0.2)
                while not stop.is_set():
                    try:
                        conn, _ = srv.accept()
                    except OSError:
                        continue
                    if mode == "reply1":
                        try:
                            conn.settimeout(1.0)
                            data = conn.recv(16)
                            received_frames.append(data)
                            conn.sendall(b"\x01")
                        except OSError:
                            pass
                        finally:
                            conn.close()
                    elif mode == "eof":
                        try:
                            conn.settimeout(1.0)
                            data = conn.recv(16)
                            received_frames.append(data)
                        except OSError:
                            pass
                        finally:
                            conn.close()
                    elif mode == "reset":
                        try:
                            conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                        except OSError:
                            pass
                        conn.close()
                    elif mode == "blackhole":
                        # Accept TCP handshake immediately (like Cloudflare WARP edge) then stay silent.
                        held.append(conn)

            th = threading.Thread(target=run, daemon=True)
            th.start()

            def cleanup():
                srv.close()
                for c in held:
                    try:
                        c.close()
                    except OSError:
                        pass
                th.join(timeout=2)

            closers.append(cleanup)
            return port

        # Allocate an unused port that is guaranteed closed (ECONNREFUSED).
        closed_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        closed_sock.bind(("127.0.0.1", 0))
        refused_port = closed_sock.getsockname()[1]
        closed_sock.close()

        try:
            p_reply = start_tcp_server("reply1")
            p_eof = start_tcp_server("eof")
            p_rst = start_tcp_server("reset")
            p_bh = start_tcp_server("blackhole")
            has_v6 = True
            try:
                p_v6 = start_tcp_server("reply1", family=socket.AF_INET6)
            except OSError:
                has_v6 = False
                p_v6 = 0

            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                work_tmp = tmp / "tmp_work"
                work_tmp.mkdir()
                pwn_file = tmp / "pwned"

                # Group 1: 3/3 alive (reply1, eof, reply1) -> 100
                # Group 2: 2/3 alive (reply1, eof, refused) -> 66
                # Group 3: 1/3 alive (eof, reset, blackhole) -> 33
                # Group 4: 0/3 alive (refused, reset, blackhole) -> 0
                # Plus extra 4th endpoint in Group 4 (reply1) that MUST be ignored when MET_PROBE_PER_GROUP=3
                # Plus malformed/injection lines that MUST be safely ignored
                map_lines = [
                    "# proxy-config test",
                    f"proxy_for 1 127.0.0.1:{p_reply};",
                    f"proxy_for 1 127.0.0.1:{p_eof};",
                    f"proxy_for 1 127.0.0.1:{p_reply};",
                    f"proxy_for 2 127.0.0.1:{p_reply};",
                    f"proxy_for 2 127.0.0.1:{p_eof};",
                    f"proxy_for 2 127.0.0.1:{refused_port};",
                    f"proxy_for 3 127.0.0.1:{p_eof};",
                    f"proxy_for 3 127.0.0.1:{p_rst};",
                    f"proxy_for 3 127.0.0.1:{p_bh};",
                    f"proxy_for 4 127.0.0.1:{refused_port};",
                    f"proxy_for 4 127.0.0.1:{p_rst};",
                    f"proxy_for 4 127.0.0.1:{p_bh};",
                    f"proxy_for 4 127.0.0.1:{p_reply};",
                    f"proxy_for 1 $(touch {pwn_file}):443;",
                    f"proxy_for ../../etc 127.0.0.1:{p_reply};",
                    "proxy_for 1 999.999.999.999:443;",
                    f"proxy_for 1 127.0.0.1:70000;",
                ]
                map_file = tmp / "proxy-config-v4.txt"
                map_file.write_text("\n".join(map_lines) + "\n", encoding="utf-8")

                # Wrap python3 to prove PEAK PYTHON == 1 and TOTAL PYTHON CALLS == 1 per _met_probe!
                bin_dir = tmp / "bin"
                bin_dir.mkdir()
                real_py = subprocess.check_output(["which", "python3"], text=True).strip()
                py_log = tmp / "py_calls.log"
                py_active = tmp / "py_active"
                py_wrap = bin_dir / "python3"
                py_wrap.write_text(textwrap.dedent(f"""\
                    #!/usr/bin/env bash
                    mkdir -p "{py_active}"
                    touch "{py_active}/$$"
                    cur=$(ls -1 "{py_active}" 2>/dev/null | wc -l | tr -d ' ')
                    echo "start pid=$$ concurrent=$cur" >> "{py_log}"
                    "{real_py}" "$@"
                    rc=$?
                    rm -f "{py_active}/$$"
                    exit $rc
                """), encoding="utf-8")
                py_wrap.chmod(0o755)

                # 1) All 4 groups probed (ss returns unrelated peer) -> 100 + 66 + 33 + 0 = 199 / 400
                res = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export TMPDIR="{work_tmp}"
                    export MET_TG_MAP="{map_file}"
                    export MET_PROBE_TIMEOUT="0.4"
                    export MET_PROBE_PER_GROUP="3"
                    source "{ROOT / 'lib' / 'metrics.sh'}"
                    ss() {{ echo "0 0 10.0.0.2:22 198.51.100.9:54321"; }}
                    _met_probe
                """))
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(res.stdout.strip(), "199 400")
                self.assertFalse(pwn_file.exists(), "Injection payload in proxy-config MUST NOT execute")
                self.assertEqual(list(work_tmp.iterdir()), [], "_met_probe MUST create zero /tmp directories")
                calls = py_log.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(calls), 1, f"Expected exactly 1 python3 invocation, got: {calls}")
                self.assertIn("concurrent=1", calls[0])
                self.assertTrue(any(f == b"\xef" * 8 for f in received_frames), received_frames)

                # 2) Live-group filtering via ss (established peer matches 127.0.0.1 -> groups 1..4 all have 127.0.0.1;
                #    test distinct group IP filtering with IPv6 [::1] when available)
                if has_v6:
                    v6_map = tmp / "proxy-config-v6.txt"
                    v6_map.write_text(
                        f"proxy_for -1 [::1]:{p_v6};\nproxy_for 2 127.0.0.1:{refused_port};\n",
                        encoding="utf-8",
                    )
                    res_v6 = run_bash(textwrap.dedent(f"""\
                        export MET_TG_MAP="{v6_map}"
                        export MET_PROBE_TIMEOUT="0.5"
                        source "{ROOT / 'lib' / 'metrics.sh'}"
                        ss() {{ echo "0 0 [::1]:51234 [::1]:{p_v6}"; }}
                        _met_probe
                    """))
                    self.assertEqual(res_v6.returncode, 0, res_v6.stdout + res_v6.stderr)
                    # Only live group -1 ([::1]) should be measured -> 100 100
                    self.assertEqual(res_v6.stdout.strip(), "100 100")

                # 3) python3-missing fallback: build restricted PATH without python3, verify bounded shell fallback
                no_py_bin = tmp / "no_py_bin"
                no_py_bin.mkdir()
                for tool in ("awk", "sed", "sort", "head", "cat", "rm", "mktemp", "timeout", "printf", "wc", "stat", "chmod", "mv", "tail", "date"):
                    found = subprocess.run(["which", tool], capture_output=True, text=True)
                    if found.returncode == 0 and found.stdout.strip():
                        (no_py_bin / tool).symlink_to(found.stdout.strip())
                res_fb = run_bash(textwrap.dedent(f"""\
                    export TMPDIR="{work_tmp}"
                    export MET_TG_MAP="{map_file}"
                    export MET_PROBE_TIMEOUT="1"
                    export MET_PROBE_PER_GROUP="3"
                    source "{ROOT / 'lib' / 'metrics.sh'}"
                    export PATH="{no_py_bin}"
                    ss() {{ return 0; }}
                    _met_probe
                """))
                self.assertEqual(res_fb.returncode, 0, res_fb.stdout + res_fb.stderr)
                self.assertEqual(res_fb.stdout.strip(), "199 400")
                self.assertFalse(pwn_file.exists())
                self.assertEqual(list(work_tmp.iterdir()), [], "Shell fallback leaked temp directory")

                # 3b) SIGTERM during python3-missing shell fallback against blackhole cleans up $TMPDIR
                import signal
                import time as _time
                bh_only_map = tmp / "bh_only.txt"
                bh_only_map.write_text(f"proxy_for 1 127.0.0.1:{p_bh};\n", encoding="utf-8")
                sig_proc = subprocess.Popen(
                    [
                        "bash", "-u", "-c",
                        textwrap.dedent(f"""\
                            export TMPDIR="{work_tmp}"
                            export MET_TG_MAP="{bh_only_map}"
                            export MET_PROBE_TIMEOUT="5"
                            source "{ROOT / 'lib' / 'metrics.sh'}"
                            export PATH="{no_py_bin}"
                            ss() {{ return 0; }}
                            _met_probe
                        """),
                    ],
                    cwd=ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=True,
                )
                for _ in range(30):
                    if list(work_tmp.iterdir()):
                        break
                    _time.sleep(0.05)
                os.killpg(sig_proc.pid, signal.SIGTERM)
                sig_proc.communicate(timeout=5)
                self.assertEqual(list(work_tmp.iterdir()), [], "SIGTERM during shell fallback leaked temp directory")

                # 4) Missing/empty MET_TG_MAP falls back to _met_probe_legacy in a single python3 call
                py_log.write_text("", encoding="utf-8")
                res_leg = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export MET_TG_MAP="{tmp}/missing_map.txt"
                    export MET_TG_PROBES="127.0.0.1"
                    source "{ROOT / 'lib' / 'metrics.sh'}"
                    _warp_probe_port() {{ echo "{p_reply}"; }}
                    _met_probe 2
                """))
                self.assertEqual(res_leg.returncode, 0, res_leg.stdout + res_leg.stderr)
                self.assertEqual(res_leg.stdout.strip(), "2 2")
                self.assertEqual(len(py_log.read_text(encoding="utf-8").splitlines()), 1)
        finally:
            stop.set()
            for fn in closers:
                fn()

    def test_met_probe_36_blackhole_worst_case_wall_clock_and_single_thread(self):
        import socket
        import threading
        import time

        bh_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        bh_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        bh_srv.bind(("127.0.0.1", 0))
        bh_srv.listen(128)
        bh_port = bh_srv.getsockname()[1]
        stop = threading.Event()
        held = []

        def accept_blackhole():
            bh_srv.settimeout(0.2)
            while not stop.is_set():
                try:
                    c, _ = bh_srv.accept()
                    held.append(c)
                except OSError:
                    continue

        th = threading.Thread(target=accept_blackhole, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                # 12 DC groups * 3 endpoints = 36 blackholed targets
                lines = [
                    f"proxy_for {g} 127.0.0.1:{bh_port};"
                    for g in range(1, 13)
                    for _ in range(3)
                ]
                map_file = tmp / "map36.txt"
                map_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

                # With MET_PROBE_TIMEOUT=0.3 and MET_PROBE_CONCURRENCY=12:
                # 36 / 12 = 3 waves * 0.3s = ~0.9s (proving Semaphore(12) bounds concurrency
                # AND total wall-clock scales to 3 * 3s = 9s << 30s at MET_PROBE_TIMEOUT=3s).
                t0 = time.monotonic()
                res = run_bash(textwrap.dedent(f"""\
                    export MET_TG_MAP="{map_file}"
                    export MET_PROBE_TIMEOUT="0.3"
                    export MET_PROBE_PER_GROUP="3"
                    export MET_PROBE_CONCURRENCY="12"
                    source "{ROOT / 'lib' / 'metrics.sh'}"
                    ss() {{ return 0; }}
                    _met_probe
                """))
                elapsed = time.monotonic() - t0
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                self.assertEqual(res.stdout.strip(), "0 1200")
                self.assertGreaterEqual(elapsed, 0.85, f"Semaphore(12) must bound 36 probes into 3 waves (took {elapsed:.2f}s)")
                self.assertLess(elapsed, 2.2, f"36 blackholed probes took too long ({elapsed:.2f}s)")
        finally:
            stop.set()
            bh_srv.close()
            for c in held:
                try:
                    c.close()
                except OSError:
                    pass
            th.join(timeout=2)

    def test_metrics_sample_tick_standalone_no_common_sh_and_strict_0600_perms(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            loss_log = tmp / "gotelegram-loss.log"
            cf_log = tmp / "gotelegram-cf.log"
            cf_snap = tmp / "cf.snap"
            victim = tmp / "victim.txt"
            victim.write_text("KEEP", encoding="utf-8")
            # Pre-plant symlink at loss_log -> must be unlinked, never written through!
            loss_log.symlink_to(victim)

            closed_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM) if "socket" in globals() else __import__("socket").socket(__import__("socket").AF_INET, __import__("socket").SOCK_STREAM)
            closed_sock.bind(("127.0.0.1", 0))
            closed_port = closed_sock.getsockname()[1]
            closed_sock.close()

            map_file = tmp / "empty_or_refused.txt"
            map_file.write_text(f"proxy_for 1 127.0.0.1:{closed_port};\n", encoding="utf-8")

            # Run WITHOUT sourcing lib/common.sh (exact ExecStart environment of gotelegram-metrics.service)
            res = run_bash(textwrap.dedent(f"""\
                export MET_TG_MAP="{map_file}"
                export MET_LOSS_LOG="{loss_log}"
                export MET_CF_LOG="{cf_log}"
                export MET_CF_SNAP="{cf_snap}"
                export MET_CF_IFACE="gt_nonexistent_warp0"
                export MET_PROBE_TIMEOUT="0.3"
                source "{ROOT / 'lib' / 'metrics.sh'}"
                ss() {{ return 0; }}
                metrics_sample_tick
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP")
            self.assertFalse(loss_log.is_symlink())
            self.assertEqual(stat.S_IMODE(loss_log.stat().st_mode), 0o600)
            parts = loss_log.read_text(encoding="utf-8").strip().split()
            self.assertEqual(len(parts), 3)
            self.assertEqual(parts[1:], ["100", "0"])

            # Repair pre-existing 0644 permissions automatically on tick
            loss_log.chmod(0o644)
            res2 = run_bash(textwrap.dedent(f"""\
                export MET_TG_MAP="{map_file}"
                export MET_LOSS_LOG="{loss_log}"
                export MET_CF_LOG="{cf_log}"
                export MET_CF_SNAP="{cf_snap}"
                export MET_CF_IFACE="gt_nonexistent_warp0"
                export MET_PROBE_TIMEOUT="0.3"
                source "{ROOT / 'lib' / 'metrics.sh'}"
                ss() {{ return 0; }}
                metrics_sample_tick
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            self.assertEqual(stat.S_IMODE(loss_log.stat().st_mode), 0o600)

    def test_timer_deresonance_nice_and_same_version_upgrade_reconcile(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)
            sdir = tmp / "systemd"
            sdir.mkdir()
            gt_dir = tmp / "opt" / "gotelegram"
            gt_dir.mkdir(parents=True)
            gt_cfg = gt_dir / "config.json"
            # Same version as GOTELEGRAM_VERSION (dynamically read from lib/common.sh) to test Trap 2 early-return upgrade path!
            cur_ver = re.search(r'^GOTELEGRAM_VERSION="([^"]+)"', (ROOT / "lib" / "common.sh").read_text(encoding="utf-8"), re.M).group(1)
            self.assertEqual(cur_ver, "2.10.68")
            gt_cfg.write_text(
                json.dumps({"version": cur_ver, "mode": "pro", "domain": "example.com", "port": 443, "secret": "a" * 32}),
                encoding="utf-8",
            )

            # Seed legacy 2.10.65 unit files lacking RandomizedDelaySec / Nice
            (sdir / "gotelegram-metrics.service").write_text(
                "[Unit]\nDescription=old\n[Service]\nType=oneshot\nExecStart=/bin/bash -c 'source /opt/gotelegram/lib/common.sh; source /opt/gotelegram/lib/metrics.sh; metrics_sample_tick'\n",
                encoding="utf-8",
            )
            (sdir / "gotelegram-metrics.timer").write_text(
                "[Unit]\nDescription=old\n[Timer]\nOnBootSec=30\nOnUnitActiveSec=30\nAccuracySec=5\n[Install]\nWantedBy=timers.target\n",
                encoding="utf-8",
            )
            (sdir / "gotelegram-warp-watch.service").write_text(
                "[Unit]\nDescription=old warp\n[Service]\nType=oneshot\nExecStart=/bin/true\n",
                encoding="utf-8",
            )
            (sdir / "gotelegram-warp-watch.timer").write_text(
                "[Unit]\nDescription=old warp\n[Timer]\nOnBootSec=45\nOnUnitActiveSec=30\nAccuracySec=5\n",
                encoding="utf-8",
            )
            (sdir / "gotelegram-stats.service").write_text(
                "[Unit]\nDescription=stats\n[Service]\nType=simple\nUser=root\nExecStart=/bin/true\n",
                encoding="utf-8",
            )

            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            sc_log = tmp / "systemctl.log"
            (bin_dir / "systemctl").write_text(
                f'#!/usr/bin/env bash\necho "$*" >> "{sc_log}"\nexit 0\n',
                encoding="utf-8",
            )
            (bin_dir / "systemctl").chmod(0o755)

            res = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export GOTELEGRAM_DIR="{gt_dir}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export MET_SYSTEMD_DIR="{sdir}"
                export WARP_SYSTEMD_DIR="{sdir}"
                export MET_LOSS_LOG="{tmp}/loss.log"
                export MET_CF_LOG="{tmp}/cf.log"
                export GT_CONFIG_LOCK="{tmp}/users.lock"
                source "{inst_funcs}"
                auto_migrate_legacy_state
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

            met_svc = (sdir / "gotelegram-metrics.service").read_text(encoding="utf-8")
            met_tmr = (sdir / "gotelegram-metrics.timer").read_text(encoding="utf-8")
            warp_svc = (sdir / "gotelegram-warp-watch.service").read_text(encoding="utf-8")
            warp_tmr = (sdir / "gotelegram-warp-watch.timer").read_text(encoding="utf-8")
            stats_svc = (sdir / "gotelegram-stats.service").read_text(encoding="utf-8")

            self.assertIn("Nice=19", met_svc)
            self.assertIn("IOSchedulingClass=best-effort", met_svc)
            self.assertIn("IOSchedulingPriority=7", met_svc)
            self.assertNotIn("lib/common.sh", met_svc)
            self.assertIn("AccuracySec=1s", met_tmr)
            self.assertIn("RandomizedDelaySec=5", met_tmr)

            self.assertIn("Nice=19", warp_svc)
            self.assertIn("AccuracySec=1s", warp_tmr)
            self.assertIn("RandomizedDelaySec=5", warp_tmr)
            self.assertIn("Nice=10", stats_svc)

            sc_calls = sc_log.read_text(encoding="utf-8").splitlines()
            self.assertIn("daemon-reload", sc_calls)
            self.assertIn("enable --now gotelegram-metrics.timer", sc_calls)
            # Trap 1: MUST explicitly restart gotelegram-metrics.timer so active timer re-arms RandomizedDelaySec!
            self.assertIn("restart gotelegram-metrics.timer", sc_calls)
            # WARP refresh uses try-restart (never enabling WARP if disabled)
            self.assertIn("try-restart gotelegram-warp-watch.timer", sc_calls)
            self.assertNotIn("enable --now gotelegram-warp-watch.timer", sc_calls)

            # Second run must be a 0-call idempotent no-op!
            sc_log.write_text("", encoding="utf-8")
            res2 = run_bash(textwrap.dedent(f"""\
                export PATH="{bin_dir}:$PATH"
                export GOTELEGRAM_DIR="{gt_dir}"
                export GOTELEGRAM_CONFIG="{gt_cfg}"
                export MET_SYSTEMD_DIR="{sdir}"
                export WARP_SYSTEMD_DIR="{sdir}"
                export MET_LOSS_LOG="{tmp}/loss.log"
                export MET_CF_LOG="{tmp}/cf.log"
                export GT_CONFIG_LOCK="{tmp}/users.lock"
                source "{inst_funcs}"
                auto_migrate_legacy_state
            """))
            self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
            self.assertEqual(sc_log.read_text(encoding="utf-8").strip(), "")

    def test_warp_batch_probes_status_shortcircuit_stats_batch_users_and_sshd_cache(self):
        import socket
        import threading

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(32)
        port = srv.getsockname()[1]
        stop = threading.Event()

        def serve():
            srv.settimeout(0.2)
            while not stop.is_set():
                try:
                    c, _ = srv.accept()
                    try:
                        c.settimeout(1.0)
                        c.recv(16)
                        c.sendall(b"\x01")
                    finally:
                        c.close()
                except OSError:
                    continue

        th = threading.Thread(target=serve, daemon=True)
        th.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                bin_dir = tmp / "bin"
                bin_dir.mkdir()
                real_py = subprocess.check_output(["which", "python3"], text=True).strip()
                py_calls = tmp / "py.log"
                (bin_dir / "python3").write_text(
                    f'#!/usr/bin/env bash\necho "py" >> "{py_calls}"\nexec "{real_py}" "$@"\n',
                    encoding="utf-8",
                )
                (bin_dir / "python3").chmod(0o755)
                curl_calls = tmp / "curl.log"
                (bin_dir / "curl").write_text(
                    textwrap.dedent(f"""\
                        #!/usr/bin/env bash
                        echo "$*" >> "{curl_calls}"
                        case "$*" in
                            */v1/users)
                                printf '{{"ok":true,"data":[{{"username":"u1","total_octets":10,"current_connections":1,"active_unique_ips":1,"recent_unique_ips":1}},{{"username":"u2","total_octets":20,"current_connections":2,"active_unique_ips":2,"recent_unique_ips":3}},{{"username":"u3","total_octets":30,"current_connections":0,"active_unique_ips":0,"recent_unique_ips":1}}]}}\\n'
                                ;;
                            *)
                                exit 1
                                ;;
                        esac
                    """),
                    encoding="utf-8",
                )
                (bin_dir / "curl").chmod(0o755)
                wg_calls = tmp / "wg.log"
                (bin_dir / "wg").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{wg_calls}"\nexit 1\n', encoding="utf-8")
                (bin_dir / "wg").chmod(0o755)
                sshd_calls = tmp / "sshd.log"
                (bin_dir / "sshd").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{sshd_calls}"\necho "port 2222"\n', encoding="utf-8")
                (bin_dir / "sshd").chmod(0o755)

                wmap = tmp / "wmap.txt"
                wmap.write_text(f"proxy_for 1 127.0.0.1:{port};\nproxy_for 2 127.0.0.1:{port};\n", encoding="utf-8")
                cfg = tmp / "config.json"
                cfg.write_text('{"warp_egress":"off","warp_tier":""}', encoding="utf-8")

                # 1) _warp_probe_tg 5 + warp_egress_coverage_json + warp_egress_status_json when iface down
                res_w = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export GOTELEGRAM_CONFIG="{cfg}"
                    export WARP_MAP_V4="{wmap}"
                    export WARP_ME_PORT="{port}"
                    export WARP_IFACE="gt_down_iface0"
                    source "{ROOT / 'lib' / 'common.sh'}"
                    source "{ROOT / 'lib' / 'warp_egress.sh'}"
                    _warp_middle_proxy_on() {{ return 0; }}
                    ip() {{ return 1; }}
                    p=$(_warp_probe_tg 5 127.0.0.1 {port})
                    c=$(warp_egress_coverage_json)
                    sj=$(warp_egress_status_json)
                    st=$(warp_egress_status)
                    printf 'PROBE=%s\\nCOV=%s\\nSJ=%s\\nST=%s\\n' "$p" "$c" "$sj" "$(printf '%s' "$st" | tr '\\n' ';')"
                """))
                self.assertEqual(res_w.returncode, 0, res_w.stdout + res_w.stderr)
                lines = dict(l.split("=", 1) for l in res_w.stdout.strip().splitlines())
                p_parts = lines["PROBE"].split()
                self.assertEqual(p_parts[0], "5")
                self.assertEqual(p_parts[1], "5")
                self.assertEqual(p_parts[5], "0")
                cov = json.loads(lines["COV"])
                self.assertEqual(cov["probe_alive"], 1)
                self.assertEqual(cov["probe_total"], 1)
                sj = json.loads(lines["SJ"])
                self.assertEqual(sj["iface"], "down")
                self.assertEqual(sj["routing"], "off")
                self.assertEqual(sj["handshake"], -1)
                # 1 python3 call for _warp_probe_tg + 1 python3 call for warp_egress_coverage_json = 2 total (was 6+)
                self.assertEqual(len(py_calls.read_text(encoding="utf-8").splitlines()), 2)
                # 0 curl and 0 wg calls when gtwarp is down!
                self.assertFalse(curl_calls.exists())
                self.assertFalse(wg_calls.exists())

                # 2) stats_collect_users batch /v1/users:
                #    Minute 1 returns valid empty {"ok":true,"data":[]} -> must NOT poison _STATS_USERS_BATCH_UNSUPPORTED!
                #    Minute 2 returns populated batch data -> still uses 1 curl call (total 2 curl calls across 2 minutes, not 1+3=4).
                toml = tmp / "telemt.toml"
                toml.write_text('[access.users]\nu1 = "' + "a" * 32 + '"\nu2 = "' + "b" * 32 + '"\nu3 = "' + "c" * 32 + '"\n', encoding="utf-8")
                uhist = tmp / "uhist.csv"
                empty_flag = tmp / "return_empty_batch"
                empty_flag.write_text("1", encoding="utf-8")
                (bin_dir / "curl").write_text(
                    textwrap.dedent(f"""\
                        #!/usr/bin/env bash
                        echo "$*" >> "{curl_calls}"
                        case "$*" in
                            */v1/users)
                                if [ -f "{empty_flag}" ]; then
                                    rm -f "{empty_flag}"
                                    printf '{{"ok":true,"data":[]}}\\n'
                                else
                                    printf '{{"ok":true,"data":[{{"username":"u1","total_octets":10,"current_connections":1,"active_unique_ips":1,"recent_unique_ips":1}},{{"username":"u2","total_octets":20,"current_connections":2,"active_unique_ips":2,"recent_unique_ips":3}},{{"username":"u3","total_octets":30,"current_connections":0,"active_unique_ips":0,"recent_unique_ips":1}}]}}\\n'
                                fi
                                ;;
                            *)
                                exit 1
                                ;;
                        esac
                    """),
                    encoding="utf-8",
                )
                (bin_dir / "curl").chmod(0o755)
                res_s = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export STATS_DIR="{tmp}"
                    export USER_HISTORY_FILE="{uhist}"
                    export USER_STATS_COLLECT_STAMP="{tmp}/ustamp"
                    export TELEMT_CONFIG_FILE="{toml}"
                    export STATS_CLEANUP_STAMP="{tmp}/cstamp"
                    echo 1800000000 > "{tmp}/cstamp"
                    source "{ROOT / 'lib' / 'stats.sh'}"
                    stats_collect_users 1800000010
                    stats_collect_users 1800000070
                    echo "UNSUP=${{_STATS_USERS_BATCH_UNSUPPORTED:-0}}"
                """))
                self.assertEqual(res_s.returncode, 0, res_s.stdout + res_s.stderr)
                self.assertIn("UNSUP=0", res_s.stdout)
                self.assertEqual(len(curl_calls.read_text(encoding="utf-8").splitlines()), 2)
                u_rows = uhist.read_text(encoding="utf-8").splitlines()
                self.assertEqual(len(u_rows), 4, u_rows)  # header + 3 users from minute 2
                self.assertIn("1800000060,u2,20,2,2,3", u_rows)

                # 3) edgeips_ssh_guard caches sshd -T across ticks and invalidates on sshd_config change
                sshd_cfg = tmp / "sshd_config"
                sshd_cfg.write_text("Port 2222\n", encoding="utf-8")
                res_e = run_bash(textwrap.dedent(f"""\
                    export PATH="{bin_dir}:$PATH"
                    export EDGEIPS_STATE_DIR="{tmp}"
                    export EDGEIPS_SSH_STAMP="{tmp}/ssh.stamp"
                    export EDGEIPS_SSHD_CONFIG="{sshd_cfg}"
                    export EDGEIPS_SSHD_CONFIG_DIR="{tmp}/sshd_d"
                    export EDGEIPS_SSH_INTERVAL=5
                    source "{ROOT / 'lib' / 'edgeips.sh'}"
                    ss() {{ echo "0 128 0.0.0.0:2222 0.0.0.0:*"; }}
                    edgeips_list() {{ echo "203.0.113.10"; }}
                    edgeips_ssh_configured() {{ echo "203.0.113.10"; }}
                    edgeips_ssh_guard 0 1000
                    edgeips_ssh_guard 0 1010
                    edgeips_ssh_guard 0 1020
                    echo "COUNT1=$(wc -l < "{sshd_calls}" | tr -d ' ')"
                    echo "# touched" >> "{sshd_cfg}"
                    edgeips_ssh_guard 0 1030
                    echo "COUNT2=$(wc -l < "{sshd_calls}" | tr -d ' ')"
                """))
                self.assertEqual(res_e.returncode, 0, res_e.stdout + res_e.stderr)
                self.assertIn("COUNT1=1", res_e.stdout)
                self.assertIn("COUNT2=2", res_e.stdout)
        finally:
            stop.set()
            srv.close()
            th.join(timeout=2)

    # ── Release 2.10.67: B2-02, B2-04, B2-05, B2-06, B2-07, B2-08, B2-09, B2-10 ──
    def test_release_2_10_67_os_release_port_and_neighbor_hardening(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            inst_funcs = install_sh_sourcer(tmp)

            # B2-02: safe line-by-line /etc/os-release parsing (zero code exec, no `;` bypass)
            pwn = tmp / "pwned"
            bad_os_22 = tmp / "os_release_22"
            bad_os_22.write_text(
                f'ID=ubuntu\n'
                f'VERSION_ID="22.04"\n'
                f'VERSION_CODENAME=jammy\n'
                f'PRETTY_NAME="Ubuntu 22.04 LTS; $(touch {pwn}) `touch {pwn}`"\n'
                f'FOO=bar touch {pwn}\n',
                encoding="utf-8",
            )
            good_os_24 = tmp / "os_release_24"
            good_os_24.write_text(
                'ID=ubuntu\nVERSION_ID="24.04"\nVERSION_CODENAME=noble\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n',
                encoding="utf-8",
            )
            res_os = run_bash(textwrap.dedent(f"""\
                set -euo pipefail
                source "{inst_funcs}"
                source "{ROOT / 'lib' / 'warp_connector.sh'}"
                export GT_OS_RELEASE="{bad_os_22}"
                export WC_OS_RELEASE="{bad_os_22}"
                check_os
                wc_require_debianlike
                codename=$(_wc_os_release_field VERSION_CODENAME)
                [ "$codename" = "jammy" ] || exit 11
                if preflight_os_gate; then
                    echo "GATE_BYPASSED"
                    exit 12
                fi
                export GT_OS_RELEASE="{good_os_24}"
                preflight_os_gate || exit 13
                echo "OS_RELEASE_OK"
            """))
            self.assertEqual(res_os.returncode, 0, res_os.stdout + res_os.stderr)
            self.assertIn("OS_RELEASE_OK", res_os.stdout)
            self.assertFalse(pwn.exists(), "/etc/os-release injection executed!")

            # B2-04: check_port & port_occupant under pipefail with large ss output & decoy columns
            mock_bin = tmp / "bin_ss"
            mock_bin.mkdir()
            (mock_bin / "ss").write_text(
                textwrap.dedent("""\
                    #!/usr/bin/env bash
                    echo 'LISTEN 0 4096 127.0.0.1:8443 0.0.0.0:443 users:(("decoy:443",pid=11,fd=3))'
                    echo 'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("nginx",pid=4242,fd=6))'
                    for i in $(seq 10000 12500); do
                        echo "LISTEN 0 128 127.0.0.1:${i} 0.0.0.0:* users:((\\"extra\\",pid=${i},fd=3))"
                    done
                """),
                encoding="utf-8",
            )
            (mock_bin / "ss").chmod(0o755)
            res_ss = run_bash(textwrap.dedent(f"""\
                set -euo pipefail
                export PATH="{mock_bin}:$PATH"
                source "{inst_funcs}"
                c443=$(check_port 443)
                echo "C443=$c443"
                occ443=$(port_occupant 443)
                echo "OCC443=$occ443"
                if check_port 80; then exit 21; fi
                if port_occupant 80; then exit 22; fi
                echo "SS_OK"
            """))
            self.assertEqual(res_ss.returncode, 0, res_ss.stdout + res_ss.stderr)
            self.assertIn("OCC443=nginx (pid 4242)", res_ss.stdout)
            self.assertIn("0.0.0.0:443", res_ss.stdout)
            self.assertNotIn("decoy:443", res_ss.stdout)
            self.assertIn("SS_OK", res_ss.stdout)

            # B2-06: logbudget guards global journald/vacuum when neighbor go* products exist
            fs_root = tmp / "fsroot"
            (fs_root / "usr/local/x-ui").mkdir(parents=True)
            (fs_root / "usr/local/x-ui/x-ui").write_text("bin", encoding="utf-8")
            (fs_root / "opt/govless").mkdir(parents=True)
            (fs_root / "opt/govless/config.json").write_text('{"mode":"pro"}', encoding="utf-8")
            jconf = tmp / "journald" / "99-gotelegram.conf"
            jdir = tmp / "journal_dir"
            jdir.mkdir()
            (jdir / "big.journal").write_bytes(b"x" * 2048)
            jlog = tmp / "journalctl.log"
            jbin = tmp / "bin_j"
            jbin.mkdir()
            (jbin / "journalctl").write_text(f'#!/usr/bin/env bash\necho "$*" >> "{jlog}"\n', encoding="utf-8")
            (jbin / "journalctl").chmod(0o755)
            (jbin / "systemctl").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (jbin / "systemctl").chmod(0o755)
            marker = tmp / "gt" / ".global-journal-allowed"
            res_lb = run_bash(textwrap.dedent(f"""\
                set -euo pipefail
                export PATH="{jbin}:$PATH"
                export LOGB_FS_ROOT="{fs_root}"
                export LOGB_JOURNALD_CONF="{jconf}"
                export LOGB_JOURNAL_DIR="{jdir}"
                export LOGB_GLOBAL_JOURNAL_MARKER="{marker}"
                export LOGB_COMPONENT_MB=0
                export GT_NONINTERACTIVE=1
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'logbudget.sh'}"
                logb_apply_journald
                [ ! -f "{jconf}" ] || exit 31
                logb_enforce
                [ ! -f "{jlog}" ] || exit 32
                # Explicit env opt-in applies global journald + vacuum
                GOTELEGRAM_GLOBAL_JOURNAL=1 logb_apply_journald || rc=$?
                [ -f "{jconf}" ] || exit 33
                [ -s "{jlog}" ] || exit 34
                # Interactive confirmation persists opt-in marker
                rm -f "{jconf}" "{jlog}" "{marker}"
                export GT_NONINTERACTIVE=0
                export LOGB_ALLOW_STDIN_PROMPT=1
                confirm() {{ return 0; }}
                logb_apply_journald || true
                [ -f "{jconf}" ] && [ -f "{marker}" ] || exit 35
                echo "LOGB_GUARD_OK"
            """))
            self.assertEqual(res_lb.returncode, 0, res_lb.stdout + res_lb.stderr)
            self.assertIn("LOGB_GUARD_OK", res_lb.stdout)

            # B2-07: backup & restore /etc/nginx/sites-enabled/default (symlink + file + :80 busy guard)
            ng_dir = tmp / "nginx"
            (ng_dir / "sites-available").mkdir(parents=True)
            (ng_dir / "sites-enabled").mkdir(parents=True)
            avail_def = ng_dir / "sites-available" / "default"
            avail_def.write_text("server { listen 80 default_server; }\n", encoding="utf-8")
            en_def = ng_dir / "sites-enabled" / "default"
            en_def.symlink_to(avail_def)
            bk_dir = tmp / "gt_backup"
            ng_bin = tmp / "bin_ng"
            ng_bin.mkdir()
            (ng_bin / "nginx").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (ng_bin / "nginx").chmod(0o755)
            (ng_bin / "ss").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            (ng_bin / "ss").chmod(0o755)
            res_ng = run_bash(textwrap.dedent(f"""\
                set -euo pipefail
                export PATH="{ng_bin}:$PATH"
                export NGINX_DEFAULT_SITE="{en_def}"
                export NGINX_DEFAULT_BACKUP_DIR="{bk_dir}"
                source "{ROOT / 'lib' / 'common.sh'}"
                source "{ROOT / 'lib' / 'website.sh'}"
                _nginx_backup_and_disable_default
                [ ! -e "{en_def}" ] && [ ! -L "{en_def}" ] || exit 41
                [ -f "{bk_dir}/nginx-default.symlink" ] || exit 42
                # While :80 is occupied by a neighbor vhost, restore must skip
                printf 'server {{ listen 80; }}\\n' > "{ng_dir}/sites-enabled/neighbor.conf"
                _nginx_restore_default_if_port80_free
                [ ! -L "{en_def}" ] || exit 43
                # Once :80 is free, restore symlink cleanly
                rm -f "{ng_dir}/sites-enabled/neighbor.conf"
                _nginx_restore_default_if_port80_free
                [ -L "{en_def}" ] || exit 44
                [ "$(readlink "{en_def}")" = "{avail_def}" ] || exit 45
                # File-copy default backup & restore
                rm -f "{en_def}"
                printf 'regular-default\\n' > "{en_def}"
                _nginx_backup_and_disable_default
                [ -f "{bk_dir}/nginx-default.file" ] || exit 46
                _nginx_restore_default_if_port80_free
                [ -f "{en_def}" ] && [ ! -L "{en_def}" ] || exit 47
                [ "$(cat "{en_def}")" = "regular-default" ] || exit 48
                echo "NGINX_DEFAULT_OK"
            """))
            self.assertEqual(res_ng.returncode, 0, res_ng.stdout + res_ng.stderr)
            self.assertIn("NGINX_DEFAULT_OK", res_ng.stdout)

            # B2-08: EOF returns non-zero (cancel) instead of substituting empty Enter
            bot_dir = tmp / "bot"
            bot_dir.mkdir()
            (bot_dir / ".env").write_text("BOT_TOKEN=123456:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\nALLOWED_IDS=111,222\n", encoding="utf-8")
            (bot_dir / ".admin_claimed").write_text("111\n", encoding="utf-8")
            bash_bin = "/opt/homebrew/bin/bash" if Path("/opt/homebrew/bin/bash").exists() else "bash"
            res_eof = subprocess.run(
                [bash_bin, "-u", "-c", textwrap.dedent(f"""\
                set -uo pipefail
                source "{inst_funcs}"
                source "{ROOT / 'lib' / 'metrics.sh'}"
                BOT_DIR="{bot_dir}"
                BOT_SERVICE="gotelegram-bot"
                systemctl() {{ return 0; }}
                # EOF on second read of bot_edit_config option 2 must cancel and preserve ALLOWED_IDS & .admin_claimed
                if printf '2\\n' | bot_edit_config >/dev/null 2>&1; then exit 51; fi
                grep -q '^ALLOWED_IDS=111,222$' "{bot_dir}/.env" || exit 52
                [ -f "{bot_dir}/.admin_claimed" ] || exit 53
                # EOF on offer_mekofix_setup, offer_warp_setup, show_disclaimer must return non-zero
                mekofix_apply() {{ echo SHOULD_NOT_RUN; return 0; }}
                mekofix_is_active() {{ return 1; }}
                mekofix_plan() {{ return 0; }}
                if offer_mekofix_setup </dev/null >/dev/null 2>&1; then exit 54; fi
                warp_egress_enable() {{ echo SHOULD_NOT_RUN; return 0; }}
                if offer_warp_setup </dev/null >/dev/null 2>&1; then exit 55; fi
                GOTELEGRAM_DIR="{tmp}/disc"
                mkdir -p "$GOTELEGRAM_DIR"
                if show_disclaimer --gate </dev/null >/dev/null 2>&1; then exit 56; fi
                [ ! -f "$GOTELEGRAM_DIR/.disclaimer-accepted" ] || exit 57
                # EOF on web_menu must return non-zero without looping
                if web_menu </dev/null >/dev/null 2>&1; then exit 58; fi
                echo "EOF_CANCEL_OK"
            """)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
                start_new_session=True,
            )
            self.assertEqual(res_eof.returncode, 0, res_eof.stdout + res_eof.stderr)
            self.assertIn("EOF_CANCEL_OK", res_eof.stdout)

            # B2-05, B2-09, B2-10: NEIGHBOURS.md, README token-free curl -K, lowercase pro, no CR
            nb = (ROOT / "NEIGHBOURS.md").read_text(encoding="utf-8")
            for port in ("443", "80", "8443", "9090", "9091", "1984", "18080", "8444"):
                self.assertIn(port, nb)
            for tok in ("must", "soft", "info", "pro", "lite", "shared-443", "gotelegram-web-front.conf", "mtproto-proxy"):
                self.assertIn(tok, nb)
            self.assertNotIn("goTelegram Pro", nb)
            self.assertNotIn("GoTelegram Pro", nb)

            readme = (ROOT / "README.md").read_text(encoding="utf-8")
            self.assertIn('curl -K <(printf \'header = "Authorization: token %s"\\n\' "$GOTELEGRAM_PAT")', readme)
            self.assertNotIn('-H "Authorization: token $GOTELEGRAM_PAT"', readme)
            self.assertTrue(readme.startswith("# goTelegram pro\n"))
            self.assertIn("### 2.10.67", readme)

            common_bytes = (ROOT / "lib" / "common.sh").read_bytes()
            self.assertNotIn(b"\r", common_bytes)
            common_txt = common_bytes.decode("utf-8")
            self.assertIn('GOTELEGRAM_VERSION="2.10.68"', common_txt)
            self.assertIn('GOTELEGRAM_NAME="goTelegram pro"', common_txt)
            self.assertIn("goTelegram pro — Установка", (ROOT / "bootstrap.sh").read_text(encoding="utf-8"))



# ── Release 2.10.68: systemd unit status, logbudget timer re-arm, teardown hygiene ──
class SystemdUnitHygiene21068Tests(unittest.TestCase):
    """list-unit-files exit code, logbudget timer re-arm, stop+reset-failed on teardown."""

    BASH = "/opt/homebrew/bin/bash" if Path("/opt/homebrew/bin/bash").exists() else "bash"

    def _run(self, script: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.BASH, "-u", "-c", script],
            cwd=ROOT, text=True, capture_output=True, check=False, timeout=30,
            stdin=subprocess.DEVNULL,
        )

    @staticmethod
    def _calls(path: Path) -> list[str]:
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def test_service_status_returns_not_installed_on_empty_list_unit_files(self):
        """systemd prints «0 unit files listed.» and exits 0 for a missing unit."""
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            inst_funcs = install_sh_sourcer(tmp)
            res = self._run(textwrap.dedent(f"""\
                source "{inst_funcs}"
                LISTED=""; ACTIVE=1
                systemctl() {{
                    case "$1" in
                        list-unit-files)
                            # real systemd: exit 0 whether or not anything matched
                            local u; for u in "$@"; do
                                case "$u" in *.service) [ -n "$LISTED" ] && printf '%s enabled enabled\\n' "$u" ;; esac
                            done
                            [ -z "$LISTED" ] && [[ " $* " != *" --no-legend "* ]] && echo "0 unit files listed."
                            return 0 ;;
                        is-active) [ "$ACTIVE" = 1 ] && return 0; return 3 ;;
                    esac
                    return 0
                }}
                [ "$(bot_service_status)" = not_installed ] || exit 11
                [ "$(admin_web_service_status)" = not_installed ] || exit 12
                LISTED=1; ACTIVE=0
                [ "$(bot_service_status)" = stopped ] || exit 13
                [ "$(admin_web_service_status)" = stopped ] || exit 14
                ACTIVE=1
                [ "$(bot_service_status)" = running ] || exit 15
                [ "$(admin_web_service_status)" = running ] || exit 16
                echo STATUS_OK
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("STATUS_OK", res.stdout)
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        # exit-code-only form must not come back
        self.assertNotRegex(src, r'if ! systemctl list-unit-files "\$(BOT_SERVICE|ADMIN_WEB_SERVICE)\.service" &>/dev/null')
        for svc in ("ADMIN_WEB_SERVICE", "BOT_SERVICE"):
            self.assertIn(f'[ -z "$(systemctl list-unit-files --no-legend "${svc}.service" 2>/dev/null)" ]', src)

    def test_logbudget_timer_rearmed_when_unchanged_but_disabled_or_stopped(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            sdir = tmp / "systemd"
            sdir.mkdir()
            calls = tmp / "calls.log"

            def run(enabled: int, active: int) -> list[str]:
                calls.write_text("", encoding="utf-8")
                res = self._run(textwrap.dedent(f"""\
                    source "{ROOT / 'lib' / 'logbudget.sh'}"
                    LOGB_SYSTEMD_DIR="{sdir}"
                    systemctl() {{
                        echo "$*" >> "{calls}"
                        case "$1" in
                            is-enabled) [ "{enabled}" = 1 ] && return 0; return 1 ;;
                            is-active)  [ "{active}" = 1 ] && return 0; return 3 ;;
                        esac
                        return 0
                    }}
                    logb_install_timer || exit 21
                """))
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                return self._calls(calls)

            enable = "enable --now gotelegram-logbudget.timer"
            first = run(enabled=1, active=1)  # fresh files → changed=1
            self.assertTrue((sdir / "gotelegram-logbudget.timer").is_file())
            self.assertTrue((sdir / "gotelegram-logbudget.service").is_file())
            self.assertIn("daemon-reload", first)
            self.assertIn(enable, first)

            healthy = run(enabled=1, active=1)  # unchanged, enabled and running → no-op
            self.assertNotIn(enable, healthy)
            self.assertNotIn("daemon-reload", healthy)

            disabled = run(enabled=0, active=1)  # unchanged but disabled → re-arm
            self.assertIn(enable, disabled)
            self.assertNotIn("daemon-reload", disabled)

            stopped = run(enabled=1, active=0)  # unchanged, enabled but stopped → re-arm
            self.assertIn(enable, stopped)

    def _assert_order(self, lines: list[str], *needles: str) -> None:
        idx = []
        for n in needles:
            hits = [i for i, l in enumerate(lines) if l.startswith(n)]
            self.assertTrue(hits, f"{n!r} not called; calls={lines}")
            idx.append(hits[0])
        self.assertEqual(idx, sorted(idx), f"wrong order {needles}; calls={lines}")

    def test_metrics_remove_timer_stops_service_before_unlink_and_resets_failed(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            sdir = tmp / "systemd"
            sdir.mkdir()
            (sdir / "gotelegram-metrics.service").write_text("[Service]\n", encoding="utf-8")
            (sdir / "gotelegram-metrics.timer").write_text("[Timer]\n", encoding="utf-8")
            calls = tmp / "calls.log"
            res = self._run(textwrap.dedent(f"""\
                source "{ROOT / 'lib' / 'metrics.sh'}"
                MET_SYSTEMD_DIR="{sdir}"
                systemctl() {{
                    local f=0; [ -f "{sdir}/gotelegram-metrics.service" ] && f=1
                    echo "$* file=$f" >> "{calls}"; return 0
                }}
                metrics_remove_timer
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = self._calls(calls)
            self.assertIn("stop gotelegram-metrics.service file=1", lines)
            self.assertIn("reset-failed gotelegram-metrics.timer gotelegram-metrics.service file=0", lines)
            self._assert_order(lines, "disable --now gotelegram-metrics.timer", "stop gotelegram-metrics.service",
                               "daemon-reload", "reset-failed")
            self.assertFalse((sdir / "gotelegram-metrics.service").exists())

    def test_backup_schedule_off_stops_service_before_unlink_and_resets_failed(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            calls = tmp / "calls.log"
            res = self._run(textwrap.dedent(f"""\
                source "{ROOT / 'lib' / 'backup.sh'}"
                GOTELEGRAM_DIR="{tmp}/gt"; BACKUP_DIR="{tmp}/gt/backup"
                log_error() {{ echo "ERR $*" >&2; }}
                systemctl() {{ echo "systemctl $*" >> "{calls}"; return 0; }}
                # never touch the real /etc/systemd/system from a test
                rm() {{ echo "rm $*" >> "{calls}"; return 0; }}
                set_backup_schedule off || exit 31
                grep -q '"frequency": "off"' "{tmp}/gt/backup_schedule.json" || exit 32
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = self._calls(calls)
            self._assert_order(lines, "systemctl disable --now gotelegram-backup.timer",
                               "systemctl stop gotelegram-backup.service",
                               "rm -f /etc/systemd/system/gotelegram-backup.timer",
                               "systemctl daemon-reload",
                               "systemctl reset-failed gotelegram-backup.timer gotelegram-backup.service")

    def test_mekofix_remove_stops_tuner_service_and_resets_failed(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            calls = tmp / "calls.log"
            res = self._run(textwrap.dedent(f"""\
                source "{ROOT / 'lib' / 'mekofix.sh'}"
                MEKOFIX_RULES="{tmp}/absent-rules.sh"; MEKOFIX_STATE="{tmp}/state.conf"
                systemctl() {{ echo "systemctl $*" >> "{calls}"; return 0; }}
                rm() {{ echo "rm $*" >> "{calls}"; return 0; }}
                nft() {{ return 1; }}
                iptables() {{ return 1; }}
                _mf_cfg_set() {{ return 0; }}
                _mf_log() {{ return 0; }}
                mekofix_remove || exit 41
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = self._calls(calls)
            self._assert_order(lines, "systemctl disable --now gotelegram-mekofix-tune.timer",
                               "systemctl stop gotelegram-mekofix-tune.service",
                               "rm -f /etc/systemd/system/gotelegram-mekofix-tune.timer",
                               "systemctl daemon-reload",
                               "systemctl reset-failed gotelegram-mekofix.service gotelegram-mekofix-tune.timer gotelegram-mekofix-tune.service")

    def test_warp_remove_units_resets_failed_after_daemon_reload(self):
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            sdir = tmp / "systemd"
            sdir.mkdir()
            calls = tmp / "calls.log"
            res = self._run(textwrap.dedent(f"""\
                source "{ROOT / 'lib' / 'warp_egress.sh'}"
                WARP_SYSTEMD_DIR="{sdir}"
                systemctl() {{ echo "$*" >> "{calls}"; return 0; }}
                _warp_remove_units
            """))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            lines = self._calls(calls)
            self._assert_order(lines, "stop gotelegram-warp-watch.service", "daemon-reload",
                               "reset-failed gotelegram-warp-watch.timer gotelegram-warp-watch.service "
                               "gotelegram-warp-egress.service wg-quick@gtwarp.service")

    def test_full_removal_resets_failed_units_after_daemon_reload(self):
        src = (ROOT / "install.sh").read_text(encoding="utf-8")
        start = src.index("gotelegram-logbudget.timer gotelegram-logbudget.service; do")
        block = src[start:start + 1200]
        reload_at = block.index("systemctl daemon-reload")
        reset_at = block.index("systemctl reset-failed")
        self.assertLess(reload_at, reset_at)
        for unit in ("gotelegram-backup.timer", "gotelegram-backup.service",
                     "gotelegram-logrotate.timer", "gotelegram-logrotate.service",
                     "gotelegram-logbudget.timer", "gotelegram-logbudget.service"):
            self.assertIn(unit, block[reset_at:])
        rm_admin = src[src.index("remove_admin_web() {"):]
        rm_admin = rm_admin[:rm_admin.index("\n}\n")]
        self.assertLess(rm_admin.index("daemon-reload"), rm_admin.index('reset-failed "${ADMIN_WEB_SERVICE}.service"'))

    def test_neighbours_unit_list_matches_code(self):
        nb = (ROOT / "NEIGHBOURS.md").read_text(encoding="utf-8")
        line = next(l for l in nb.splitlines() if l.startswith("- **Системные юниты:**"))
        units = set(re.findall(r"`([A-Za-z0-9@_.-]+\.(?:service|timer))`", line))
        self.assertNotIn("gotelegram-stats.timer", units)
        for must in ("gotelegram-mekofix.service", "gotelegram-mekofix-tune.service",
                     "gotelegram-mekofix-tune.timer", "wg-quick@gtwarp.service",
                     "gotelegram-stats.service", "gotelegram-warp-watch.timer"):
            self.assertIn(must, units)
        code = "\n".join(
            f.read_text(encoding="utf-8", errors="replace")
            for f in [ROOT / "install.sh", ROOT / "install_gotelegram_bot.sh", *sorted((ROOT / "lib").glob("*.sh"))]
        )
        # every listed product stem is really created somewhere in the code
        for unit in units:
            stem = unit.rsplit(".", 1)[0]
            if stem.startswith("wg-quick@"):
                self.assertIn('WARP_IFACE="${WARP_IFACE:-gtwarp}"', code)
                continue
            self.assertIn(stem, code, unit)
        self.assertNotIn("gotelegram-stats.timer", code)


if __name__ == "__main__":
    unittest.main()
