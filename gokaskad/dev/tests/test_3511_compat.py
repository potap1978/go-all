"""Regression tests for 3.5.11 rollback & headless-update compatibility.

1. k3_return_to_2x() cleans leftover 3.x entrypoints (/usr/local/bin/kaskadctl,
   /usr/local/bin/kaskad-mcp) and MCP drop-in (/etc/go-mcp.d/gokaskad.json),
   respecting KASKAD_ROOT/K3_* prefix variables while preserving sibling
   drop-ins, foreign files/symlinks, and /opt/kaskad.
2. k3_download_213() fetches tag v2.13.4 instead of v2.13.
3. lib/kaskad/cli_update.py:script() refuses headless kaskadctl update
   check/run when /usr/local/bin/gokaskad exists and is not K-3 3.x (e.g. a
   rolled-back 2.13.4 or free script), instead of silently falling back to a
   leftover /opt/kaskad/bin/gokaskad 3.x copy.
"""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB_DIR = os.path.join(ROOT, "lib")
if LIB_DIR not in sys.path:
    sys.path.insert(0, LIB_DIR)

from kaskad import cli, cli_update, errors, paths, sysrun  # noqa: E402
from kaskad.i18n import use_lang  # noqa: E402


def _bash():
    for cand in ("/opt/homebrew/bin/bash", "/usr/local/bin/bash", "/bin/bash"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which("bash")


class CliUpdateRolledBack2xRefusalTest(unittest.TestCase):
    """Fix 3: cli_update.script() must not fall back to /opt/kaskad/bin/gokaskad when /usr/local/bin/gokaskad is 2.x."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-3511-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._old_env = os.environ.get("KASKAD_ROOT")
        os.environ["KASKAD_ROOT"] = self.tmp
        self.runner = sysrun.FakeRunner()
        self._old_runner = sysrun._default
        sysrun._default = self.runner
        os.makedirs(os.path.dirname(paths.command()), exist_ok=True)
        os.makedirs(os.path.dirname(paths.script_copy()), exist_ok=True)

    def tearDown(self):
        sysrun._default = self._old_runner
        if self._old_env is None:
            os.environ.pop("KASKAD_ROOT", None)
        else:
            os.environ["KASKAD_ROOT"] = self._old_env

    def _write_script(self, path, version):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = "#!/bin/bash\n"
        if version is not None:
            body += 'KASKAD_VERSION="%s"\n' % version
        body += "case \"${1:-}\" in *) : ;; esac\n"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.chmod(path, 0o755)

    def _run_json(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            rc = cli.main(list(argv) + ["--json"])
        return rc, json.loads(out.getvalue())

    def test_script_refuses_rolled_back_2x_even_when_opt_copy_is_3x(self):
        self._write_script(paths.command(), "2.13.4")
        self._write_script(paths.script_copy(), "3.5.11")

        for lang in ("ru", "en"):
            with self.subTest(lang=lang), use_lang(lang):
                with self.assertRaises(errors.KaskadError) as cm:
                    cli_update.script()
                self.assertEqual(cm.exception.code, errors.UNSUPPORTED)
                self.assertIn("2.13.4", str(cm.exception))

                rc, doc = self._run_json("update", "run", "--yes", "--expect-version", "3.5.11", "--branch", "main")
                self.assertEqual(rc, errors.UNSUPPORTED)
                self.assertFalse(doc["ok"])
                self.assertEqual(doc["code"], errors.UNSUPPORTED)
                self.assertIn("2.13.4", doc["error"])

                rc_chk, doc_chk = self._run_json("update", "check")
                self.assertEqual(rc_chk, errors.UNSUPPORTED)
                self.assertFalse(doc_chk["ok"])
                self.assertEqual(doc_chk["code"], errors.UNSUPPORTED)

        self.assertEqual(self.runner.calls, [])

    def test_script_refuses_free_unversioned_command_even_when_opt_copy_is_3x(self):
        self._write_script(paths.command(), None)
        self._write_script(paths.script_copy(), "3.5.11")
        with use_lang("en"):
            with self.assertRaises(errors.KaskadError) as cm:
                cli_update.script()
        self.assertEqual(cm.exception.code, errors.UNSUPPORTED)
        self.assertEqual(self.runner.calls, [])

    def test_script_falls_back_to_opt_copy_only_when_command_is_absent(self):
        self._write_script(paths.script_copy(), "3.5.11")
        self.assertEqual(cli_update.script(), paths.script_copy())

    def test_script_returns_command_when_3x(self):
        self._write_script(paths.command(), "3.5.11")
        self._write_script(paths.script_copy(), "3.5.10")
        self.assertEqual(cli_update.script(), paths.command())


@unittest.skipUnless(_bash(), "bash required")
class BashRollback2xCompatTest(unittest.TestCase):
    """Fixes 1 & 2: k3_return_to_2x removes 3.x entrypoints/drop-in and k3_download_213 fetches v2.13.4."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-3511-sh-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.kroot = os.path.join(self.tmp, "root")
        self.bin = os.path.join(self.tmp, "bin")
        self.kopt = os.path.join(self.kroot, "opt", "kaskad")
        os.makedirs(os.path.join(self.kroot, "etc", "kaskad"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "etc", "systemd", "system"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "usr", "local", "bin"), exist_ok=True)
        os.makedirs(os.path.join(self.kopt, "bin"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "var", "log"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "var", "backups", "kaskad"), exist_ok=True)
        os.makedirs(self.bin, exist_ok=True)
        self.install_sh = os.path.join(ROOT, "install.sh")
        self.sh_dir = os.path.join(ROOT, "lib", "kaskad", "i18n", "sh")
        self.url_log = os.path.join(self.tmp, "curl_url.log")
        self._install_mocks()

    def _write_exec(self, path, content):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(path, 0o755)

    def _install_mocks(self):
        # Minimal 2.13.4 payload served ONLY at tag v2.13.4
        self.v2134_path = os.path.join(self.tmp, "v2.13.4.sh")
        self._write_exec(
            self.v2134_path,
            '#!/bin/bash\nKASKAD_VERSION="2.13.4"\ncase "${1:-}" in\n  *) : ;;\nesac\n',
        )
        # Mock curl: log every URL, succeed ONLY for .../v2.13.4/install.sh
        self._write_exec(
            os.path.join(self.bin, "curl"),
            "#!/usr/bin/env bash\n"
            'out="" url=""\n'
            'while [ $# -gt 0 ]; do\n'
            '  case "$1" in\n'
            '    -o) out="$2"; shift 2 ;;\n'
            '    --config|-K|-H|-w|--connect-timeout|--max-time|--proto|--proto-redir|--max-filesize) shift 2 ;;\n'
            '    http://*|https://*) url="$1"; shift ;;\n'
            '    *) shift ;;\n'
            '  esac\n'
            'done\n'
            'printf "%%s\\n" "$url" >> "%s"\n'
            'case "$url" in\n'
            '  https://raw.githubusercontent.com/potap1978/go-all/main/gokaskad/k-2retro/install.sh)\n'
            '    if [ -n "$out" ]; then cp "%s" "$out"; else cat "%s"; fi\n'
            '    exit 0 ;;\n'
            '  *) exit 22 ;;\n'
            'esac\n' % (self.url_log, self.v2134_path, self.v2134_path),
        )
        self._write_exec(
            os.path.join(self.bin, "systemctl"),
            "#!/usr/bin/env bash\n"
            'case "${1:-}" in is-active) exit 3 ;; esac\n'
            "exit 0\n",
        )
        self._write_exec(os.path.join(self.bin, "clear"), "#!/usr/bin/env bash\nexit 0\n")
        # Fake kaskadctl wrapper inside $K3_OPT/bin
        self._write_exec(
            os.path.join(self.kopt, "bin", "kaskadctl"),
            "#!/usr/bin/env bash\n"
            'if [ "${1:-}" = "migrate" ] && [ "${2:-}" = "backups" ]; then\n'
            '  printf \'{"ok": true, "backups": []}\\n\'\n'
            '  exit 0\n'
            'fi\n'
            "exit 0\n",
        )
        self._write_exec(
            os.path.join(self.kopt, "bin", "kaskad-mcp"),
            "#!/usr/bin/env bash\nexit 0\n",
        )
        self._write_exec(
            os.path.join(self.kopt, "bin", "gokaskad"),
            '#!/bin/bash\nKASKAD_VERSION="3.5.11"\ncase "${1:-}" in *) : ;; esac\n',
        )
        self._write_exec(
            os.path.join(self.kroot, "usr", "local", "bin", "gokaskad"),
            '#!/bin/bash\nKASKAD_VERSION="3.5.11"\ncase "${1:-}" in *) : ;; esac\n',
        )
        with open(os.path.join(self.kroot, "etc", "kaskad", "state.json"), "w", encoding="utf-8") as fh:
            json.dump({"engine": "legacy", "schema": 1}, fh)

    def _run_sh(self, body, stdin_text="", extra_env=None):
        env = dict(os.environ)
        for k in (
            "GH_TOKEN", "GITHUB_TOKEN", "KASKAD_BRANCH", "KASKAD_COMMIT",
            "K3_CTL_LINK", "K3_MCP_LINK", "K3_MCP_DROPIN", "K3_CMD", "K3_OPT",
        ):
            env.pop(k, None)
        env.update({
            "KASKAD_ROOT": self.kroot,
            "PATH": self.bin + os.pathsep + env.get("PATH", "/usr/bin:/bin"),
            "LANG": "en_US.UTF-8",
            "KASKAD_LANG": "en",
        })
        if extra_env:
            env.update(extra_env)
        script = (
            'source "$1" --lib >/dev/null 2>&1 || exit 97\n'
            'for f in "$2"/*.sh; do . "$f"; done\n'
            + body
        )
        return subprocess.run(
            [_bash(), "-c", script, "x", self.install_sh, self.sh_dir],
            env=env,
            input=stdin_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=45,
        )

    def test_download_213_fetches_v2_13_4_tag(self):
        out = os.path.join(self.tmp, "downloaded.sh")
        res = self._run_sh(
            'k3_download_213 "%s" && printf "VER=%%s\\n" "$(k3_file_version "%s")"\n' % (out, out),
            extra_env={"GH_TOKEN": "ghp_testtoken"},
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("VER=2.13.4", res.stdout)
        with open(self.url_log, "r", encoding="utf-8") as fh:
            urls = fh.read().splitlines()
        self.assertIn("https://raw.githubusercontent.com/potap1978/go-all/main/gokaskad/k-2retro/install.sh", urls)
        self.assertNotIn("https://raw.githubusercontent.com/anten-ka/kaskad-pro/v2.13/install.sh", urls)

    def test_return_to_2x_unlinks_kaskadctl_kaskad_mcp_and_dropin(self):
        # Seed local 2.13.4 backup so rollback completes locally without network
        prev_dir = os.path.join(self.kopt, "prev")
        os.makedirs(prev_dir, exist_ok=True)
        shutil.copy2(self.v2134_path, os.path.join(prev_dir, "gokaskad-2.13.4"))

        # Create 3.x symlinks and MCP drop-in + sibling drop-in
        res_setup = self._run_sh("k3_ctl_link && k3_mcp_link && k3_mcp_dropin_write\n")
        self.assertEqual(res_setup.returncode, 0, res_setup.stderr)
        ctl_link = os.path.join(self.kroot, "usr", "local", "bin", "kaskadctl")
        mcp_link = os.path.join(self.kroot, "usr", "local", "bin", "kaskad-mcp")
        dropin = os.path.join(self.kroot, "etc", "go-mcp.d", "gokaskad.json")
        sibling = os.path.join(self.kroot, "etc", "go-mcp.d", "goamnezia.json")
        with open(sibling, "w", encoding="utf-8") as fh:
            fh.write('{"owner":"goamnezia"}\n')
        self.assertTrue(os.path.islink(ctl_link))
        self.assertTrue(os.path.islink(mcp_link))
        self.assertTrue(os.path.isfile(dropin))

        res = self._run_sh("k3_return_to_2x\n", stdin_text="1\n\n")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        cmd = os.path.join(self.kroot, "usr", "local", "bin", "gokaskad")
        with open(cmd, "r", encoding="utf-8") as fh:
            self.assertIn('KASKAD_VERSION="2.13.4"', fh.read())
        self.assertFalse(os.path.lexists(ctl_link), "kaskadctl symlink must be removed on 2.x rollback")
        self.assertFalse(os.path.lexists(mcp_link), "kaskad-mcp symlink must be removed on 2.x rollback")
        self.assertFalse(os.path.lexists(dropin), "gokaskad.json MCP drop-in must be removed on 2.x rollback")
        self.assertTrue(os.path.isfile(sibling), "sibling MCP drop-in must be preserved")
        self.assertTrue(os.path.isfile(os.path.join(self.kopt, "bin", "gokaskad")), "/opt/kaskad must stay")

    def test_return_to_2x_over_network_downloads_v2134_and_cleans_entrypoints(self):
        # No local 2.x backup -> must download v2.13.4 from GitHub AND unlink 3.x entrypoints
        res_setup = self._run_sh("k3_ctl_link && k3_mcp_link && k3_mcp_dropin_write\n")
        self.assertEqual(res_setup.returncode, 0, res_setup.stderr)
        ctl_link = os.path.join(self.kroot, "usr", "local", "bin", "kaskadctl")
        mcp_link = os.path.join(self.kroot, "usr", "local", "bin", "kaskad-mcp")
        dropin = os.path.join(self.kroot, "etc", "go-mcp.d", "gokaskad.json")

        res = self._run_sh("k3_return_to_2x\n", stdin_text="1\n\n", extra_env={"GH_TOKEN": "ghp_testtoken"})
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

        cmd = os.path.join(self.kroot, "usr", "local", "bin", "gokaskad")
        with open(cmd, "r", encoding="utf-8") as fh:
            self.assertIn('KASKAD_VERSION="2.13.4"', fh.read())
        self.assertFalse(os.path.lexists(ctl_link))
        self.assertFalse(os.path.lexists(mcp_link))
        self.assertFalse(os.path.lexists(dropin))
        with open(self.url_log, "r", encoding="utf-8") as fh:
            urls = fh.read().splitlines()
        self.assertIn("https://raw.githubusercontent.com/potap1978/go-all/main/gokaskad/k-2retro/install.sh", urls)

    def test_return_to_2x_cancel_keeps_entrypoints_and_foreign_files_untouched(self):
        prev_dir = os.path.join(self.kopt, "prev")
        os.makedirs(prev_dir, exist_ok=True)
        shutil.copy2(self.v2134_path, os.path.join(prev_dir, "gokaskad-2.13.4"))

        res_setup = self._run_sh("k3_ctl_link && k3_mcp_link && k3_mcp_dropin_write\n")
        self.assertEqual(res_setup.returncode, 0, res_setup.stderr)
        ctl_link = os.path.join(self.kroot, "usr", "local", "bin", "kaskadctl")
        mcp_link = os.path.join(self.kroot, "usr", "local", "bin", "kaskad-mcp")
        dropin = os.path.join(self.kroot, "etc", "go-mcp.d", "gokaskad.json")

        # Cancel ("2") keeps everything intact
        res_cancel = self._run_sh("k3_return_to_2x\n", stdin_text="2\n")
        self.assertEqual(res_cancel.returncode, 0, res_cancel.stdout + res_cancel.stderr)
        self.assertTrue(os.path.islink(ctl_link))
        self.assertTrue(os.path.islink(mcp_link))
        self.assertTrue(os.path.isfile(dropin))

        # Foreign regular files at kaskadctl/kaskad-mcp survive rollback
        os.unlink(ctl_link)
        os.unlink(mcp_link)
        self._write_exec(ctl_link, "#!/bin/sh\necho foreign-ctl\n")
        self._write_exec(mcp_link, "#!/bin/sh\necho foreign-mcp\n")
        res_go = self._run_sh("k3_return_to_2x\n", stdin_text="1\n\n")
        self.assertEqual(res_go.returncode, 0, res_go.stdout + res_go.stderr)
        self.assertTrue(os.path.isfile(ctl_link) and not os.path.islink(ctl_link))
        self.assertTrue(os.path.isfile(mcp_link) and not os.path.islink(mcp_link))
        self.assertFalse(os.path.lexists(dropin))


if __name__ == "__main__":
    unittest.main()
