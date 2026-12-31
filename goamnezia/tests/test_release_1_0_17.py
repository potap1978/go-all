# -*- coding: utf-8 -*-
"""Focused offline regression tests for goAmnezia pro 1.0.17 (B-GA-01 .. B-GA-04).

Covers:
  - B-GA-01: Pure line-by-line /etc/os-release parser (never sources /etc/os-release; immune to
             command substitution, backticks, semicolons, and PATH/IFS/GOAMNEZIA_* clobbering).
  - B-GA-02: Interactive nginx sites-enabled/default backup (symlink & regular file with mode)
             and restore on site disable / uninstall when :80 is otherwise unused; lowercase `pro`.
  - B-GA-03: Headless `--action=upgrade` (`--expect-version`, `--branch`, `--json`), `0600` curl
             config from `/opt/go-installer/token` with zero PAT in argv, `gopack.sha256` verification,
             TOCTOU `version_mismatch` rejection before touching `/opt/goamnezia`, atomic rollback on
             post-upgrade failure, `/etc/go-mcp.d/goamnezia.json` lifecycle, and MCP README paths.
  - B-GA-04: Explicit `must`/`soft`/`info` port levels in NEIGHBOURS.md and canonical `changelog.json`.
"""

import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASH = os.environ.get("BASH5") or ("/opt/homebrew/bin/bash" if os.path.exists("/opt/homebrew/bin/bash") else "bash")


def _check_balanced_parens(text):
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


class OsReleaseParserTests(unittest.TestCase):
    """B-GA-01: /etc/os-release is parsed line-by-line and never sourced."""

    def test_no_shell_script_sources_os_release(self):
        source_re = re.compile(r"(?:^|[;&|({\s])(?:\.|source)\s+[\"']?/etc/os-release\b")
        offenders = []
        for path in sorted(ROOT.rglob("*.sh")):
            rel = path.relative_to(ROOT).as_posix()
            for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                stripped = line.lstrip()
                if stripped.startswith("#"):
                    continue
                if source_re.search(line):
                    offenders.append("%s:%d: %s" % (rel, lineno, line.strip()))
        self.assertEqual(offenders, [], "Found forbidden sourcing of /etc/os-release: %r" % offenders)

    def test_line_by_line_parser_handles_quotes_and_blocks_injections(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="ga-osrel-"))
        try:
            sentinel_cmd = tmp / "pwned_cmd"
            sentinel_bt = tmp / "pwned_bt"
            sentinel_semi = tmp / "pwned_semi"
            os_rel = tmp / "os-release"
            os_rel.write_text(
                "# Comment line\n"
                "\n"
                "ID=\"ubuntu\"\n"
                "VERSION_ID='24.04'\n"
                "VERSION_CODENAME=noble\n"
                "PRETTY_NAME=\"Ubuntu 24.04 \\\"Noble\\\" $(touch %s) `touch %s` ; touch %s\"\n"
                "PATH=\"/nonexistent/hijack\"\n"
                "GOAMNEZIA_VERSION=\"0.0.0-hijacked\"\n"
                % (sentinel_cmd, sentinel_bt, sentinel_semi),
                encoding="utf-8",
            )
            script = (
                'set -euo pipefail\n'
                'export GOAMNEZIA_DRY_RUN=1 GOAMNEZIA_OS_RELEASE="$1"\n'
                'source "$2/lib/common.sh"\n'
                'source "$2/lib/i18n.sh"\n'
                'load_language en >/dev/null 2>&1\n'
                'orig_path="$PATH"\n'
                'orig_ver="$GOAMNEZIA_VERSION"\n'
                'check_os\n'
                'python3 -I - "$GA_OS_ID" "$GA_OS_VERSION_ID" "$GA_OS_VERSION_CODENAME" '
                '"$GA_OS_PRETTY_NAME" "$PATH" "$orig_path" "$GOAMNEZIA_VERSION" "$orig_ver" <<\'PY\'\n'
                'import json, sys\n'
                'gid, gver, gcode, gpretty, p_now, p_orig, v_now, v_orig = sys.argv[1:9]\n'
                'assert p_now == p_orig, (p_now, p_orig)\n'
                'assert v_now == v_orig, (v_now, v_orig)\n'
                'print(json.dumps({"id": gid, "version_id": gver, "codename": gcode, "pretty": gpretty}))\n'
                'PY\n'
            )
            proc = subprocess.run(
                [BASH, "-c", script, "_", str(os_rel), str(ROOT)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(sentinel_cmd.exists(), "$(...) was executed!")
            self.assertFalse(sentinel_bt.exists(), "backticks were executed!")
            self.assertFalse(sentinel_semi.exists(), "semicolon command was executed!")
            parsed = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(parsed["id"], "ubuntu")
            self.assertEqual(parsed["version_id"], "24.04")
            self.assertEqual(parsed["codename"], "noble")
            self.assertIn('Ubuntu 24.04 "Noble"', parsed["pretty"])

            # Missing file -> check_os returns 1 and sets os_unknown
            missing_proc = subprocess.run(
                [
                    BASH,
                    "-c",
                    'export GOAMNEZIA_DRY_RUN=1 GOAMNEZIA_OS_RELEASE="$1"; '
                    'source "$2/lib/common.sh"; source "$2/lib/i18n.sh"; load_language en >/dev/null 2>&1; '
                    'if check_os 2>/dev/null; then exit 99; fi; printf "%s" "$GA_LAST_ERROR_CODE"',
                    "_",
                    str(tmp / "missing-os-release"),
                    str(ROOT),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
            )
            self.assertEqual(missing_proc.returncode, 0, missing_proc.stderr)
            self.assertEqual(missing_proc.stdout.strip(), "os_unknown")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class NginxDefaultAndNamingTests(unittest.TestCase):
    """B-GA-02 & B-GA-04: sites-enabled/default backup/restore, lowercase pro, and NEIGHBOURS port levels."""

    def _run_website_script(self, tmp, body):
        env = dict(os.environ)
        env.update(
            {
                "GOAMNEZIA_DRY_RUN": "1",
                "GOAMNEZIA_DIR": str(tmp / "ga"),
                "GOAMNEZIA_LOCK_DIR": str(tmp / "run"),
                "GOAMNEZIA_LOG_FILE": str(tmp / "ga.log"),
                "GOAMNEZIA_AUDIT_LOG": str(tmp / "audit.log"),
                "GOAMNEZIA_SERVER_IP": "203.0.113.10",
                "GOAMNEZIA_NGINX_DIR": str(tmp / "nginx"),
                "GOAMNEZIA_SITE_ROOT": str(tmp / "site"),
                "GOAMNEZIA_ACME_ROOT": str(tmp / "acme"),
                "GOAMNEZIA_LE_DIR": str(tmp / "le"),
                "GOAMNEZIA_SYSTEMD_DIR": str(tmp / "systemd"),
                "GOAMNEZIA_SECRET_TMPDIR": str(tmp / "shm"),
            }
        )
        for d in ("ga", "run", "nginx/sites-available", "nginx/sites-enabled", "shm"):
            (tmp / d).mkdir(parents=True, exist_ok=True)
        cfg = tmp / "ga" / "config.json"
        if not cfg.exists():
            cfg.write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "version": "1.0.18",
                        "installed": True,
                        "mode": "lite",
                        "lang": "en",
                        "domain": "",
                        "server_ip": "203.0.113.10",
                        "profiles": {},
                    }
                ),
                encoding="utf-8",
            )
            os.chmod(cfg, 0o600)
        full = (
            'set -euo pipefail\n'
            'source "$1/lib/common.sh"\n'
            'source "$1/lib/i18n.sh"\n'
            'load_language en >/dev/null 2>&1\n'
            'source "$1/lib/website.sh"\n'
            + body
        )
        return subprocess.run(
            [BASH, "-c", full, "_", str(ROOT)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )

    def test_symlink_default_backed_up_and_restored_when_port80_unused(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="ga-ngdef-sym-"))
        try:
            sa_def = tmp / "nginx" / "sites-available" / "default"
            se_def = tmp / "nginx" / "sites-enabled" / "default"
            (sa_def.parent).mkdir(parents=True, exist_ok=True)
            (se_def.parent).mkdir(parents=True, exist_ok=True)
            sa_def.write_text("server { listen 80 default_server; }\n", encoding="utf-8")
            os.symlink("../sites-available/default", se_def)

            r1 = self._run_website_script(tmp, "website_ensure_nginx\nwebsite_write_conf example.com http\n")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertFalse(os.path.lexists(se_def), "sites-enabled/default should be removed during site setup")
            meta = json.loads((tmp / "ga" / "state" / "nginx-default.json").read_text(encoding="utf-8"))
            self.assertEqual(meta, {"kind": "symlink", "target": "../sites-available/default"})

            r2 = self._run_website_script(tmp, "_website_remove_vhost_locked\n")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertTrue(os.path.islink(se_def), "sites-enabled/default symlink must be restored on teardown")
            self.assertEqual(os.readlink(se_def), "../sites-available/default")
            self.assertFalse((tmp / "ga" / "state" / "nginx-default.json").exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_regular_file_default_preserved_and_skipped_if_neighbor_uses_port80(self):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="ga-ngdef-file-"))
        try:
            se_def = tmp / "nginx" / "sites-enabled" / "default"
            se_def.parent.mkdir(parents=True, exist_ok=True)
            payload = "server {\n    listen 80 default_server;\n    # custom hand-edited default\n}\n"
            se_def.write_text(payload, encoding="utf-8")
            os.chmod(se_def, 0o640)

            r1 = self._run_website_script(tmp, "website_ensure_nginx\nwebsite_write_conf example.com http\n")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertFalse(os.path.lexists(se_def))

            # Place a neighbor vhost on :80 -> teardown must NOT clobber :80 with default
            neighbor = tmp / "nginx" / "sites-enabled" / "govless"
            neighbor.write_text("server {\n    listen 80;\n    server_name neighbor.example.com;\n}\n", encoding="utf-8")
            r2 = self._run_website_script(tmp, "_website_remove_vhost_locked\n")
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertFalse(os.path.lexists(se_def), "Must not restore default when :80 is used by neighbor vhost")

            # Once neighbor frees :80, explicit restore (as on uninstall) restores byte-for-byte & mode 0640
            neighbor.unlink()
            r3 = self._run_website_script(tmp, "ga_site_nginx_default_restore\n")
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertTrue(se_def.is_file() and not se_def.is_symlink())
            self.assertEqual(se_def.read_text(encoding="utf-8"), payload)
            self.assertEqual(stat.S_IMODE(se_def.stat().st_mode), 0o640)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_neighbours_port_levels_and_lowercase_pro_naming(self):
        neighbours = (ROOT / "NEIGHBOURS.md").read_text(encoding="utf-8")
        self.assertIn("| Ресурс | Уровень | Значение | Примечание |", neighbours)
        for lvl in ("`must`", "`soft`", "`info`"):
            self.assertIn(lvl, neighbours)
        bad_pro_re = re.compile(
            r"\b(?:goVLESS|goTelegram|goDNS|goKaskad|goWARP|goAmnezia|Kaskad|Semi)[ -](?:Pro|PRO)\b"
        )
        self.assertEqual(bad_pro_re.findall(neighbours), [], "Uppercase Pro/PRO left in NEIGHBOURS.md")
        for lang in ("ru", "en"):
            menu_txt = (ROOT / "lib" / "lang" / ("%s.d" % lang) / "menu.sh").read_text(encoding="utf-8")
            upd_lines = [ln for ln in menu_txt.splitlines() if ln.startswith("I18N[upd_l")]
            self.assertEqual(len(upd_lines), 12)
            for ln in upd_lines:
                self.assertEqual(bad_pro_re.findall(ln), [], "%s: %s" % (lang, ln))


class HeadlessUpgradeAndMcpDropinTests(unittest.TestCase):
    """B-GA-03: --action=upgrade contract, checksum & version_mismatch guards, rollback, and /etc/go-mcp.d."""

    def _seed_installed_1_0_16(self, base):
        ga_dir = base / "opt" / "goamnezia"
        bin_dir = base / "bin"
        mcp_drop_dir = base / "etc" / "go-mcp.d"
        for rel in ("install.sh", "bootstrap.sh", "gopack.json"):
            dst = ga_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dst)
        for sub in ("lib", "goamnezia-mcp"):
            shutil.copytree(ROOT / sub, ga_dir / sub)
        # Stamp installed copy as 1.0.16
        common = ga_dir / "lib" / "common.sh"
        common.write_text(
            common.read_text(encoding="utf-8").replace('GOAMNEZIA_VERSION="1.0.18"', 'GOAMNEZIA_VERSION="1.0.16"', 1),
            encoding="utf-8",
        )
        (ga_dir / "config.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "version": "1.0.16",
                    "installed": True,
                    "mode": "pro",
                    "lang": "en",
                    "domain": "vpn.example.com",
                    "server_ip": "203.0.113.10",
                    "profiles": {},
                    "site": {"cert": "letsencrypt", "mcp_location": True},
                    "mcp": {"http_enabled": False, "http_port": 1986},
                }
            ),
            encoding="utf-8",
        )
        os.chmod(ga_dir / "config.json", 0o600)
        (ga_dir / "users.json").write_text('{"schema":1,"users":[]}\n', encoding="utf-8")
        os.chmod(ga_dir / "users.json", 0o600)
        (ga_dir / ".language").write_text("en\n", encoding="utf-8")
        (ga_dir / ".install-source").write_text(
            "branch=dev\nrepo=potap1978/go-all\nref=7cfd789d27793da1f6fedb2d31ed828317de46b6\n",
            encoding="utf-8",
        )
        bin_dir.mkdir(parents=True, exist_ok=True)
        os.symlink(ga_dir / "install.sh", bin_dir / "goamnezia")
        return ga_dir, bin_dir, mcp_drop_dir

    def _base_env(self, base, ga_dir, bin_dir, mcp_drop_dir):
        env = dict(os.environ)
        for k in ("GOAMNEZIA_PAT", "GH_TOKEN", "GOAMNEZIA_UPGRADE_LOCAL_TREE", "GOAMNEZIA_UPGRADE_TARBALL"):
            env.pop(k, None)
        env.update(
            {
                "GOAMNEZIA_DRY_RUN": "1",
                "GOAMNEZIA_DIR": str(ga_dir),
                "GOAMNEZIA_BIN_DIR": str(bin_dir),
                "GOAMNEZIA_MCP_DROPIN_DIR": str(mcp_drop_dir),
                "GOAMNEZIA_LOCK_DIR": str(base / "run"),
                "GOAMNEZIA_LOG_FILE": str(base / "ga.log"),
                "GOAMNEZIA_AUDIT_LOG": str(base / "audit.log"),
                "GOAMNEZIA_SYSTEMD_DIR": str(base / "systemd"),
                "GOAMNEZIA_SECRET_TMPDIR": str(base / "shm"),
                "BOT_DIR": str(base / "opt" / "goamnezia-bot"),
                "ADMIN_DIR": str(base / "opt" / "goamnezia-admin"),
                "MCP_DIR": str(base / "opt" / "goamnezia-mcp"),
                "TMPDIR": str(base / "tmp"),
            }
        )
        for d in ("run", "systemd", "shm", "tmp"):
            (base / d).mkdir(parents=True, exist_ok=True)
        return env

    def test_version_mismatch_and_invalid_branch_abort_before_touching_install_dir(self):
        base = pathlib.Path(tempfile.mkdtemp(prefix="ga-upg-mismatch-"))
        try:
            ga_dir, bin_dir, mcp_drop_dir = self._seed_installed_1_0_16(base)
            env = self._base_env(base, ga_dir, bin_dir, mcp_drop_dir)

            # 1. Invalid branch with '..' rejected immediately
            bad_br = subprocess.run(
                [BASH, str(bin_dir / "goamnezia"), "--action=upgrade", "--branch=dev/../main", "--json"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
            )
            self.assertEqual(bad_br.returncode, 2)
            bad_payload = json.loads(bad_br.stdout.strip())
            self.assertEqual(bad_payload["status"], "error")
            self.assertEqual(bad_payload["code"], "invalid_branch")

            # 2. Version mismatch rejected BEFORE touching /opt/goamnezia
            env["GOAMNEZIA_UPGRADE_LOCAL_TREE"] = str(ROOT)
            mismatch = subprocess.run(
                [BASH, str(bin_dir / "goamnezia"), "--action=upgrade", "--expect-version=9.9.9", "--branch=dev", "--json"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            self.assertEqual(mismatch.returncode, 1, mismatch.stderr)
            lines = [ln for ln in mismatch.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1, mismatch.stdout)
            res = json.loads(lines[0])
            self.assertEqual(res["status"], "error")
            self.assertEqual(res["code"], "version_mismatch")
            self.assertEqual(res["expected_version"], "9.9.9")
            self.assertEqual(res["actual_version"], "1.0.18")
            self.assertIn('GOAMNEZIA_VERSION="1.0.16"', (ga_dir / "lib" / "common.sh").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((ga_dir / "config.json").read_text(encoding="utf-8"))["version"], "1.0.16")
            self.assertFalse((ga_dir / ".prev_code").exists())
            self.assertEqual(list((base / "tmp").glob("goamnezia-upg.*")), [])
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_tampered_gopack_sha256_rejected_before_touching_install_dir(self):
        base = pathlib.Path(tempfile.mkdtemp(prefix="ga-upg-badsha-"))
        try:
            ga_dir, bin_dir, mcp_drop_dir = self._seed_installed_1_0_16(base)
            env = self._base_env(base, ga_dir, bin_dir, mcp_drop_dir)
            cand = base / "cand"
            cand.mkdir()
            for rel in ("bootstrap.sh", "install.sh", "gopack.json", "gopack.sha256"):
                shutil.copy2(ROOT / rel, cand / rel)
            shutil.copytree(ROOT / "lib", cand / "lib")
            # Tamper gopack.json without regenerating gopack.sha256
            (cand / "gopack.json").write_text(
                (cand / "gopack.json").read_text(encoding="utf-8").replace('"deps":[]', '"deps":[] '),
                encoding="utf-8",
            )
            env["GOAMNEZIA_UPGRADE_LOCAL_TREE"] = str(cand)
            proc = subprocess.run(
                [BASH, str(bin_dir / "goamnezia"), "--action=upgrade", "--expect-version=1.0.18", "--json"],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 1)
            res = json.loads(proc.stdout.strip())
            self.assertEqual(res["status"], "error")
            self.assertEqual(res["code"], "checksum_mismatch")
            self.assertIn('GOAMNEZIA_VERSION="1.0.16"', (ga_dir / "lib" / "common.sh").read_text(encoding="utf-8"))
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_full_github_tarball_upgrade_with_token_file_zero_argv_pat_and_mcp_dropin(self):
        base = pathlib.Path(tempfile.mkdtemp(prefix="ga-upg-e2e-"))
        try:
            ga_dir, bin_dir, mcp_drop_dir = self._seed_installed_1_0_16(base)
            env = self._base_env(base, ga_dir, bin_dir, mcp_drop_dir)

            # Build a real GitHub-shaped tarball from current ROOT
            new_sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
            tar_path = base / "repo.tar.gz"
            prefix = "potap1978-go-all-%s" % new_sha[:7]
            with tarfile.open(tar_path, "w:gz") as tf:
                for ln in (ROOT / "gopack.sha256").read_text(encoding="utf-8").splitlines():
                    _, rel = ln.split("  ", 1)
                    tf.add(ROOT / rel, arcname="%s/%s" % (prefix, rel))
                tf.add(ROOT / "gopack.sha256", arcname="%s/gopack.sha256" % prefix)

            secret_pat = "ghp_SUPER_SECRET_TEST_TOKEN_987654321"
            tok_file = base / "go-installer-token"
            tok_file.write_text(secret_pat + "\n", encoding="utf-8")
            os.chmod(tok_file, 0o600)

            curl_log = base / "curl_calls.jsonl"
            fake_bin = base / "fakebin"
            fake_bin.mkdir()
            fake_curl = fake_bin / "curl"
            fake_curl.write_text(
                "#!/usr/bin/env python3\n"
                "import json, os, shutil, stat, sys\n"
                "argv = sys.argv[1:]\n"
                "cfg_path = None\n"
                "out_path = None\n"
                "write_fmt = ''\n"
                "url = ''\n"
                "i = 0\n"
                "while i < len(argv):\n"
                "    a = argv[i]\n"
                "    if a in ('--config', '-K'): cfg_path = argv[i + 1]; i += 2; continue\n"
                "    if a == '-o': out_path = argv[i + 1]; i += 2; continue\n"
                "    if a == '-w': write_fmt = argv[i + 1]; i += 2; continue\n"
                "    if a == '-H': i += 2; continue\n"
                "    if a == '--max-time': i += 2; continue\n"
                "    if a.startswith('https://'): url = a\n"
                "    i += 1\n"
                "cfg_mode = stat.S_IMODE(os.stat(cfg_path).st_mode) if cfg_path and os.path.exists(cfg_path) else None\n"
                "cfg_has_auth = False\n"
                "if cfg_path and os.path.exists(cfg_path):\n"
                "    cfg_has_auth = ('Authorization: token ' + os.environ['TEST_EXPECT_PAT']) in open(cfg_path, encoding='utf-8').read()\n"
                "with open(os.environ['TEST_CURL_LOG'], 'a', encoding='utf-8') as lf:\n"
                "    lf.write(json.dumps({'argv': argv, 'url': url, 'cfg_mode': cfg_mode, 'cfg_has_auth': cfg_has_auth}) + '\\n')\n"
                "if '/commits/' in url:\n"
                "    open(out_path, 'w', encoding='utf-8').write(os.environ['TEST_NEW_SHA'])\n"
                "    if '%{http_code}' in write_fmt: sys.stdout.write('200')\n"
                "    sys.exit(0)\n"
                "if '/tarball/' in url:\n"
                "    shutil.copyfile(os.environ['TEST_TARBALL'], out_path)\n"
                "    if '%{http_code}' in write_fmt: sys.stdout.write('200')\n"
                "    sys.exit(0)\n"
                "if '%{http_code}' in write_fmt: sys.stdout.write('404')\n"
                "sys.exit(0)\n",
                encoding="utf-8",
            )
            os.chmod(fake_curl, 0o755)

            env["GOAMNEZIA_TOKEN_FILE"] = str(tok_file)
            env["PATH"] = "%s:%s" % (fake_bin, env.get("PATH", ""))
            env["TEST_EXPECT_PAT"] = secret_pat
            env["TEST_CURL_LOG"] = str(curl_log)
            env["TEST_NEW_SHA"] = new_sha
            env["TEST_TARBALL"] = str(tar_path)

            # Omit --branch so it defaults to `dev` from .install-source
            proc = subprocess.run(
                [BASH, str(bin_dir / "goamnezia"), "--action=upgrade", "--expect-version=1.0.18", "--json"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=90,
            )
            self.assertEqual(proc.returncode, 0, "STDOUT: %s\nSTDERR: %s" % (proc.stdout, proc.stderr))
            lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1, proc.stdout)
            res = json.loads(lines[0])
            self.assertEqual(
                res,
                {
                    "status": "success",
                    "contract": 1,
                    "product": "goamnezia",
                    "branch": "dev",
                    "from_version": "1.0.16",
                    "installed_version": "1.0.18",
                },
            )

            # Verify curl security: PAT NEVER appeared in argv across any curl invocation, and HTTP calls used 0600 --config
            calls = [json.loads(ln) for ln in curl_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            for c in calls:
                self.assertNotIn(secret_pat, " ".join(c["argv"]), "PAT leaked into curl argv!")
            http_calls = [c for c in calls if c["url"]]
            self.assertEqual(len(http_calls), 2, http_calls)
            for c in http_calls:
                self.assertEqual(c["cfg_mode"], 0o600)
                self.assertTrue(c["cfg_has_auth"])
            self.assertIn("/commits/dev", http_calls[0]["url"])
            self.assertIn("/tarball/" + new_sha, http_calls[1]["url"])

            # Verify installed files, migrated config.json, .install-source SHA, and /etc/go-mcp.d/goamnezia.json
            self.assertIn('GOAMNEZIA_VERSION="1.0.18"', (ga_dir / "lib" / "common.sh").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((ga_dir / "config.json").read_text(encoding="utf-8"))["version"], "1.0.18")
            src_txt = (ga_dir / ".install-source").read_text(encoding="utf-8")
            self.assertIn("branch=dev\n", src_txt)
            self.assertIn("ref=%s\n" % new_sha, src_txt)
            self.assertFalse((ga_dir / ".prev_code").exists())

            dropin_file = mcp_drop_dir / "goamnezia.json"
            self.assertTrue(dropin_file.is_file())
            self.assertEqual(stat.S_IMODE(dropin_file.stat().st_mode), 0o644)
            dropin = json.loads(dropin_file.read_text(encoding="utf-8"))
            self.assertEqual(dropin["owner"], "goamnezia")
            self.assertEqual(dropin["stdio_bin"], "/usr/local/bin/goamnezia-mcp")
            self.assertEqual(dropin["version"], "1.0.18")
            self.assertIs(dropin["http_enabled"], False)
            self.assertIsNone(dropin["http_port"])

            # Verify HTTP MCP active port reflection & zero secrets in drop-in + uninstall cleanup
            (ga_dir / "agents.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "agents": [
                            {
                                "id": "a-1234",
                                "secret": "TOP_SECRET_PATH_43_CHARS_AAAAAAAAAAAAAAAAAA",
                                "token_sha256": "deadbeef",
                                "enabled": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            cfg_doc = json.loads((ga_dir / "config.json").read_text(encoding="utf-8"))
            cfg_doc["mcp"] = {"http_enabled": True, "http_port": 2986}
            (ga_dir / "config.json").write_text(json.dumps(cfg_doc), encoding="utf-8")
            toggle = subprocess.run(
                [
                    BASH,
                    "-c",
                    'source "$1/lib/common.sh"; source "$1/lib/i18n.sh"; load_language en >/dev/null 2>&1; '
                    'source "$1/lib/website.sh"; source "$1/lib/agents.sh"; ga_mcp_dropin_write',
                    "_",
                    str(ga_dir),
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
            )
            self.assertEqual(toggle.returncode, 0, toggle.stderr)
            raw_dropin = dropin_file.read_text(encoding="utf-8")
            self.assertNotIn("TOP_SECRET_PATH", raw_dropin)
            self.assertNotIn("deadbeef", raw_dropin)
            dropin2 = json.loads(raw_dropin)
            self.assertIs(dropin2["http_enabled"], True)
            self.assertEqual(dropin2["http_port"], 2986)

            rm_proc = subprocess.run(
                [
                    BASH,
                    "-c",
                    'source "$1/lib/common.sh"; source "$1/lib/agents.sh"; ga_mcp_dropin_remove',
                    "_",
                    str(ga_dir),
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=20,
            )
            self.assertEqual(rm_proc.returncode, 0, rm_proc.stderr)
            self.assertFalse(dropin_file.exists())
        finally:
            shutil.rmtree(base, ignore_errors=True)

    def test_atomic_rollback_when_post_upgrade_health_check_fails(self):
        base = pathlib.Path(tempfile.mkdtemp(prefix="ga-upg-rollback-"))
        try:
            ga_dir, bin_dir, mcp_drop_dir = self._seed_installed_1_0_16(base)
            env = self._base_env(base, ga_dir, bin_dir, mcp_drop_dir)

            # Build broken 1.0.19 candidate whose `--action=status` crashes during ga_upd_check
            broken = base / "broken-tree"
            broken.mkdir()
            for ln in (ROOT / "gopack.sha256").read_text(encoding="utf-8").splitlines():
                _, rel = ln.split("  ", 1)
                if rel in ("gopack.json", "gopack.sha256"):
                    continue
                dst = broken / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dst)
            b_common = broken / "lib" / "common.sh"
            b_common.write_text(
                b_common.read_text(encoding="utf-8").replace('GOAMNEZIA_VERSION="1.0.18"', 'GOAMNEZIA_VERSION="1.0.19"', 1),
                encoding="utf-8",
            )
            b_inst = broken / "install.sh"
            b_inst.write_text(
                b_inst.read_text(encoding="utf-8").replace(
                    "        status)\n",
                    '        status)\n            ga_emit_json error "boom" "code=broken_candidate"; return 1 ;;\n        _never_status)\n',
                    1,
                ),
                encoding="utf-8",
            )

            env["GOAMNEZIA_UPGRADE_LOCAL_TREE"] = str(broken)
            env["GOAMNEZIA_UPGRADE_SHA"] = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
            proc = subprocess.run(
                [BASH, str(bin_dir / "goamnezia"), "--action=upgrade", "--expect-version=1.0.19", "--branch=dev", "--json"],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=90,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            res = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(res["status"], "error")
            self.assertEqual(res["code"], "upgrade_failed")
            # Rolled back cleanly to 1.0.16!
            self.assertIn('GOAMNEZIA_VERSION="1.0.16"', (ga_dir / "lib" / "common.sh").read_text(encoding="utf-8"))
            self.assertEqual(json.loads((ga_dir / "config.json").read_text(encoding="utf-8"))["version"], "1.0.16")
            self.assertIn(
                "ref=7cfd789d27793da1f6fedb2d31ed828317de46b6",
                (ga_dir / ".install-source").read_text(encoding="utf-8"),
            )
        finally:
            shutil.rmtree(base, ignore_errors=True)


class ChangelogAndMcpReadmeTests(unittest.TestCase):
    """B-GA-03 & B-GA-04: canonical changelog.json and goamnezia-mcp/README.md paths."""

    def test_canonical_changelog_json_and_mcp_readme(self):
        cl = json.loads((ROOT / "changelog.json").read_text(encoding="utf-8"))
        self.assertEqual(cl["schema_version"], 1)
        self.assertEqual(cl["product"], "goamnezia")
        self.assertEqual(cl["product_name"], "goAmnezia pro")
        self.assertEqual(cl["latest_version"], "1.0.18")
        versions = [r["version"] for r in cl["releases"]]
        self.assertEqual(versions, ["1.0.18", "1.0.17", "1.0.16", "1.0.15", "1.0.14", "1.0.13", "1.0.12", "1.0.11"])
        bad_pro_re = re.compile(r"\b(?:goVLESS|goTelegram|goDNS|goKaskad|goWARP|goAmnezia)[ -](?:Pro|PRO)\b")
        for rel in cl["releases"]:
            self.assertEqual(
                rel["release_url"],
                "https://github.com/potap1978/go-all/blob/main/v1/notes/goamnezia/%s.md" % rel["version"],
            )
            for field in ("title", "summary"):
                for lang in ("ru", "en"):
                    txt = rel[field][lang]
                    self.assertTrue(_check_balanced_parens(txt), (rel["version"], field, lang, txt))
                    self.assertEqual(bad_pro_re.findall(txt), [], (rel["version"], field, lang))
            for cat, items in rel["highlights"].items():
                for item in items:
                    for lang in ("ru", "en"):
                        txt = item[lang]
                        self.assertTrue(_check_balanced_parens(txt), (rel["version"], cat, lang, txt))
                        self.assertEqual(bad_pro_re.findall(txt), [], (rel["version"], cat, lang))

        mcp_readme = (ROOT / "goamnezia-mcp" / "README.md").read_text(encoding="utf-8")
        self.assertIn("/usr/local/bin/goamnezia-mcp", mcp_readme)
        self.assertIn("/opt/goamnezia/goamnezia-mcp/server.py", mcp_readme)

        gopack = json.loads((ROOT / "gopack.json").read_text(encoding="utf-8"))
        self.assertEqual(gopack["version"], "1.0.18")
        self.assertIn("upgrade", gopack["caps"])


if __name__ == "__main__":
    unittest.main()
