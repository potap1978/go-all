"""Regression tests for 3.5.9 goInstaller-ready contract (B-GK-01, B-GK-02, B-GK-03, B-GK-05)."""

import io
import json
import os
import re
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


class CliUpdateExpectVersionAndBranchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-359-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._old_env = os.environ.get("KASKAD_ROOT")
        os.environ["KASKAD_ROOT"] = self.tmp
        self.runner = sysrun.FakeRunner()
        self._old_runner = sysrun._default
        sysrun._default = self.runner
        cmd = paths.command()
        os.makedirs(os.path.dirname(cmd), exist_ok=True)
        with open(cmd, "w", encoding="utf-8") as fh:
            fh.write('#!/bin/bash\nKASKAD_VERSION="3.5.8"\nesac\n')
        os.chmod(cmd, 0o755)

    def tearDown(self):
        sysrun._default = self._old_runner
        if self._old_env is None:
            os.environ.pop("KASKAD_ROOT", None)
        else:
            os.environ["KASKAD_ROOT"] = self._old_env

    def run_json(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            rc = cli.main(list(argv) + ["--json"])
        return rc, json.loads(out.getvalue())

    def test_help_advertises_expect_version_and_branch(self):
        for lang in ("ru", "en"):
            with use_lang(lang):
                parser = cli.build_parser()
                buf = io.StringIO()
                with self.assertRaises(SystemExit) as cm:
                    with mock.patch.object(sys, "stdout", buf):
                        parser.parse_args(["update", "run", "--help"])
                self.assertEqual(cm.exception.code, 0)
                help_txt = buf.getvalue()
                self.assertIn("--expect-version", help_txt)
                self.assertIn("--branch", help_txt)
                self.assertIn("--yes", help_txt)
                self.assertIn("--json", help_txt)

    def test_expect_version_match_and_branch_forwarding(self):
        expected_argv = [paths.command(), "--self-update", "--expect-version", "3.5.9", "--branch", "dev"]

        def upd(argv, inp):
            with open(paths.command(), "w", encoding="utf-8") as fh:
                fh.write('#!/bin/bash\nKASKAD_VERSION="3.5.9"\nesac\n')
            os.chmod(paths.command(), 0o755)
            return 0, "[OK] Updated to v3.5.9 (branch dev).\n@K3:update_done:3.5.9:dev\n", ""

        self.runner.on(expected_argv, upd)
        rc, doc = self.run_json("update", "run", "--yes", "--expect-version", "3.5.9", "--branch", "dev")
        self.assertEqual(rc, 0)
        self.assertEqual((doc["ok"], doc["updated"], doc["from"], doc["to"]), (True, True, "3.5.8", "3.5.9"))
        self.assertIn((expected_argv, {"K3_MARKS": "1"}), self.runner.envs)

    def test_expect_version_mismatch_returns_structured_error(self):
        expected_argv = [paths.command(), "--self-update", "--expect-version", "3.5.9", "--branch", "dev"]
        self.runner.on(
            expected_argv,
            (1, "[ERROR] Branch dev now has v3.6.0, expected v3.5.9.\n@K3:update_version_mismatch:3.5.9:3.6.0:dev\n", ""),
        )
        for lang in ("ru", "en"):
            with use_lang(lang):
                rc, doc = self.run_json("update", "run", "--yes", "--expect-version", "3.5.9", "--branch", "dev")
                self.assertEqual(rc, errors.ERROR)
                self.assertFalse(doc["ok"])
                self.assertEqual(doc["data"]["reason"], "version_mismatch")
                self.assertEqual(doc["data"]["code"], "version_mismatch")
                self.assertEqual(doc["data"]["expected_version"], "3.5.9")
                self.assertEqual(doc["data"]["actual_version"], "3.6.0")
                self.assertEqual(doc["data"]["branch"], "dev")
                self.assertIn("3.5.9", doc["error"])
                self.assertIn("3.6.0", doc["error"])

    def test_invalid_branch_and_expect_version_rejected_before_exec(self):
        for bad_br in ("../main", "a..b", "/abs", "a//b", "main/", "x.lock", "a" * 65):
            rc, doc = self.run_json("update", "run", "--yes", "--branch", bad_br)
            self.assertEqual(rc, errors.USAGE, bad_br)
            self.assertEqual(doc["data"]["reason"], "bad_branch")
        rc, doc = self.run_json("update", "run", "--yes", "--branch=-flag")
        self.assertEqual((rc, doc["data"]["reason"]), (errors.USAGE, "bad_branch"))
        for bad_ver in ("bad", "v3.5.9", "3.5.9;id", "3"):
            rc, doc = self.run_json("update", "run", "--yes", "--expect-version", bad_ver)
            self.assertEqual(rc, errors.USAGE, bad_ver)
            self.assertEqual(doc["data"]["reason"], "bad_expect_version")
        self.assertEqual(self.runner.calls, [])


@unittest.skipUnless(_bash(), "bash required")
class BashSelfUpdateShaAndDropinTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-359-sh-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.kroot = os.path.join(self.tmp, "root")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(os.path.join(self.kroot, "etc", "kaskad"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "usr", "local", "bin"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "opt", "kaskad", "bin"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "var", "log"), exist_ok=True)
        os.makedirs(self.bin, exist_ok=True)
        self.install_sh = os.path.join(ROOT, "install.sh")
        self.sh_dir = os.path.join(ROOT, "lib", "kaskad", "i18n", "sh")

    def _run_sh(self, body, extra_env=None):
        env = dict(os.environ)
        for k in ("GH_TOKEN", "GITHUB_TOKEN", "KASKAD_BRANCH", "KASKAD_COMMIT", "K3_NO_SHA_API"):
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
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=45,
        )

    def _install_mock_curl_and_systemctl(self, sha, remote_ver, api_fail=False):
        self.argv_log = os.path.join(self.tmp, "curl_argv.log")
        self.url_log = os.path.join(self.tmp, "curl_url.log")
        cand_path = os.path.join(self.tmp, "cand.sh")
        with open(cand_path, "w", encoding="utf-8") as fh:
            fh.write(
                '#!/bin/bash\n'
                'KASKAD_VERSION="%s"\n'
                'if [ "${1:-}" = "--k3-post-update" ]; then exit 0; fi\n'
                'case "${1:-}" in\n'
                '  *) : ;;\n'
                'esac\n' % remote_ver
            )
        os.chmod(cand_path, 0o755)
        curl_sh = os.path.join(self.bin, "curl")
        with open(curl_sh, "w", encoding="utf-8") as fh:
            fh.write(
                "#!/usr/bin/env bash\n"
                'printf "%%s\\n" "$*" >> "%s"\n'
                'out="" url="" want_code=0\n'
                'while [ $# -gt 0 ]; do\n'
                '  case "$1" in\n'
                '    -o) out="$2"; shift 2 ;;\n'
                '    -w) want_code=1; shift 2 ;;\n'
                '    --config|-K|-H|-r|--connect-timeout|--max-time|--proto-redir) shift 2 ;;\n'
                '    http://*|https://*) url="$1"; shift ;;\n'
                '    *) shift ;;\n'
                '  esac\n'
                'done\n'
                'printf "%%s\\n" "$url" >> "%s"\n'
                'case "$url" in\n'
                '  https://api.github.com/repos/*/commits/*)\n'
                '    [ "%s" = "1" ] && exit 22\n'
                '    printf "%%s" "%s"; exit 0 ;;\n'
                '  https://raw.githubusercontent.com/*/install.sh)\n'
                '    if [ -n "$out" ]; then cp "%s" "$out"; else cat "%s"; fi\n'
                '    [ "$want_code" = "1" ] && printf "200"\n'
                '    exit 0 ;;\n'
                '  *) exit 22 ;;\n'
                'esac\n' % (self.argv_log, self.url_log, "1" if api_fail else "0", sha, cand_path, cand_path)
            )
        os.chmod(curl_sh, stat.S_IRWXU)

        sc_sh = os.path.join(self.bin, "systemctl")
        with open(sc_sh, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env bash\nexit 3\n")
        os.chmod(sc_sh, stat.S_IRWXU)

    def test_no_head_pipe_grep_in_install_sh(self):
        with open(self.install_sh, "r", encoding="utf-8") as fh:
            src = fh.read()
        p_start = src.index("# >>> K3_PAYLOAD")
        p_end = src.index("# <<< K3_PAYLOAD")
        code = src[:p_start] + src[p_end:]
        bad = [ln for ln in code.splitlines() if not ln.lstrip().startswith("#") and re.search(r"\bhead\b.*\|\s*grep\b", ln)]
        self.assertEqual(bad, [])

    def test_self_update_expect_version_mismatch_leaves_program_untouched(self):
        sha = "a" * 40
        self._install_mock_curl_and_systemctl(sha=sha, remote_ver="3.6.0")
        cmd = os.path.join(self.kroot, "usr", "local", "bin", "gokaskad")
        orig = '#!/bin/bash\nKASKAD_VERSION="3.5.8"\ncase "${1:-}" in *) : ;; esac\n'
        with open(cmd, "w", encoding="utf-8") as fh:
            fh.write(orig)
        os.chmod(cmd, 0o755)
        cfg = os.path.join(self.kroot, "etc", "kaskad", "config")
        with open(cfg, "w", encoding="utf-8") as fh:
            fh.write('KASKAD_BRANCH="main"\n')

        res = self._run_sh(
            'init_config\nK3_MARKS=1 self_update --expect-version=3.5.9 --branch=dev\n',
            extra_env={"GH_TOKEN": "ghp_SECRETTOKEN999"},
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("@K3:update_version_mismatch:3.5.9:3.6.0:dev", res.stdout)
        with open(cmd, "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read(), orig)
        self.assertFalse(os.path.exists(cmd + ".bak"))
        with open(cfg, "r", encoding="utf-8") as fh:
            self.assertIn('KASKAD_BRANCH="main"', fh.read())
        with open(self.argv_log, "r", encoding="utf-8") as fh:
            self.assertNotIn("ghp_SECRETTOKEN999", fh.read())

    def test_self_update_sha_resolution_branch_persistence_and_fallback(self):
        sha = "b" * 40
        target_ver = "3.5.10"
        self._install_mock_curl_and_systemctl(sha=sha, remote_ver=target_ver, api_fail=False)
        cmd = os.path.join(self.kroot, "usr", "local", "bin", "gokaskad")
        with open(cmd, "w", encoding="utf-8") as fh:
            fh.write('#!/bin/bash\nKASKAD_VERSION="3.5.8"\ncase "${1:-}" in *) : ;; esac\n')
        os.chmod(cmd, 0o755)

        res = self._run_sh(
            'init_config\nK3_MARKS=1 self_update --expect-version %s --branch dev\n' % target_ver,
            extra_env={"GH_TOKEN": "ghp_SECRETTOKEN777"},
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("@K3:update_done:%s:dev" % target_ver, res.stdout)
        with open(self.url_log, "r", encoding="utf-8") as fh:
            urls = fh.read().splitlines()
        self.assertIn("https://api.github.com/repos/anten-ka/kaskad-pro/commits/dev", urls)
        self.assertIn("https://raw.githubusercontent.com/anten-ka/kaskad-pro/%s/install.sh" % sha, urls)
        with open(self.argv_log, "r", encoding="utf-8") as fh:
            self.assertNotIn("ghp_SECRETTOKEN777", fh.read())
        with open(os.path.join(self.kroot, "etc", "kaskad", "config"), "r", encoding="utf-8") as fh:
            cfg_txt = fh.read()
        self.assertIn('KASKAD_BRANCH="dev"', cfg_txt)
        self.assertIn('KASKAD_COMMIT="%s"' % sha, cfg_txt)
        with open(os.path.join(self.kroot, "etc", "kaskad", ".install-source"), "r", encoding="utf-8") as fh:
            src_txt = fh.read()
        self.assertIn("branch=dev\n", src_txt)
        self.assertIn("sha=%s\n" % sha, src_txt)
        self.assertIn("repo=anten-ka/kaskad-pro", src_txt)

        # Fallback to <branch> when GitHub API fails
        self._install_mock_curl_and_systemctl(sha=sha, remote_ver="3.5.9", api_fail=True)
        res_fb = self._run_sh('v=$(k3_branch_version dev "ghp_SECRETTOKEN777") && printf "VER=%s\\n" "$v"\n')
        self.assertEqual(res_fb.returncode, 0, res_fb.stderr)
        self.assertIn("VER=3.5.9", res_fb.stdout)
        with open(self.url_log, "r", encoding="utf-8") as fh:
            fb_urls = fh.read().splitlines()
        self.assertIn("https://raw.githubusercontent.com/anten-ka/kaskad-pro/dev/install.sh", fb_urls)

    def test_mcp_dropin_lifecycle_and_neighbours_doc(self):
        res = self._run_sh(
            'k3_write_mcp_wrapper && k3_mcp_link && k3_mcp_dropin_write\n'
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        dropin = os.path.join(self.kroot, "etc", "go-mcp.d", "gokaskad.json")
        self.assertTrue(os.path.isfile(dropin))
        self.assertEqual(stat.S_IMODE(os.stat(dropin).st_mode), 0o644)
        with open(dropin, "r", encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual(doc["owner"], "gokaskad")
        self.assertEqual(doc["stdio_bin"], "/usr/local/bin/kaskad-mcp")
        self.assertEqual(doc["http_url"], "http://127.0.0.1:1980/api/v1/mcp")

        # Sibling drop-in survives k3_mcp_unlink
        sibling = os.path.join(self.kroot, "etc", "go-mcp.d", "goamnezia.json")
        with open(sibling, "w", encoding="utf-8") as fh:
            fh.write('{"owner":"goamnezia"}\n')
        res_rm = self._run_sh("k3_mcp_unlink\n")
        self.assertEqual(res_rm.returncode, 0)
        self.assertFalse(os.path.exists(dropin))
        self.assertTrue(os.path.isfile(sibling))

        nb_path = os.path.join(ROOT, "NEIGHBOURS.md")
        self.assertTrue(os.path.isfile(nb_path))
        with open(nb_path, "r", encoding="utf-8") as fh:
            nb = fh.read()
        for tok in ("must", "soft", "info", "1980", "13090", "10854", "10853", "8443", "443", "80", "goKaskad pro"):
            self.assertIn(tok, nb)
        self.assertNotIn("goAmnezia Pro", nb)
        self.assertNotIn("goVLESS Pro", nb)
        self.assertNotIn("Kaskad PRO", nb)


if __name__ == "__main__":
    unittest.main()
