"""HUNT-security 2026-11-15 U-2: the downloads of code from GitHub in install.sh (the self-update ``_k3_su_fetch``, its
peek ``_k3_su_peek``, the version of a branch ``k3_branch_version``, ``kaskad_gh_curl`` — the AmneziaWG core, the
scripts of 2.x) follow redirects only to https — with the key AND without it (the anonymous try had curl's default:
http and ftp redirects allowed). The functions run with a fake ``curl`` that logs its arguments: the keyed try fails,
so the anonymous one runs too."""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The fork installs from the monorepo potap1978/go-all: the URL of a branch goes through k3_mono_path
FUNCS = ("k3_curl_escape", "k3_mono_path", "_k3_su_fetch", "_k3_su_peek", "k3_branch_version", "kaskad_gh_curl")
FAKE_CURL = """#!/bin/bash
printf '%s\\n' "$*" >> "$CURL_LOG"
out=""; prev=""
for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
for a in "$@"; do if [ "$a" = "--config" ]; then printf "403"; exit 22; fi; done
body='#!/bin/bash
KASKAD_VERSION="9.9.9"
'
if [ -n "$out" ]; then printf '%s' "$body" > "$out"; else printf '%s' "$body"; fi
"""


def sh_function(src, name):
    i = src.index("\n%s() {" % name) + 1
    return src[i:src.index("\n}\n", i) + 3]


@unittest.skipUnless(shutil.which("bash"), "no bash")
class AnonymousDownloadsRedirectOnlyToHttpsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="k3-u2-")
        self.addCleanup(shutil.rmtree, self.d, True)
        os.mkdir(os.path.join(self.d, "bin"))
        fake = os.path.join(self.d, "bin", "curl")
        with open(fake, "w") as f:
            f.write(FAKE_CURL)
        os.chmod(fake, stat.S_IRWXU)
        self.log = os.path.join(self.d, "curl.log")
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.src = "".join(sh_function(sh, n) for n in FUNCS)

    def run_sh(self, body):
        env = dict(os.environ, PATH=os.path.join(self.d, "bin") + os.pathsep + os.environ.get("PATH", ""),
                   CURL_LOG=self.log)
        script = ('K3_REPO=owner/repo; KASKAD_DIR="$1"; K3_UPDATE_PEEK_BYTES=4096\n' + self.src + body)
        return subprocess.run(["bash", "-c", script, "x", self.d], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60)

    def calls(self):
        with open(self.log) as f:
            return [ln for ln in f.read().splitlines() if ln]

    def test_every_try_keyed_or_not_redirects_only_to_https(self):
        out, hdr = os.path.join(self.d, "upd.sh"), os.path.join(self.d, "hdr")
        r = self.run_sh('_k3_su_fetch main "%s" TOKEN "%s" || exit 11\n'
                        '_k3_su_fetch main "%s" "" "%s" || exit 12\n'
                        '_k3_su_peek main "%s" TOKEN "%s" || exit 13\n'
                        'v=$(k3_branch_version main TOKEN) && [ "$v" = 9.9.9 ] || exit 14\n'
                        'v=$(k3_branch_version main) && [ "$v" = 9.9.9 ] || exit 15\n'
                        'kaskad_gh_curl TOKEN https://example.com/a "%s" 10; kaskad_gh_curl "" https://example.com/a "%s" 10'
                        ' || exit 16\n' % (out, hdr, out, hdr, out, hdr, out, out))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        anon = [c for c in calls if "--config" not in c]
        keyed = [c for c in calls if "--config" in c]
        self.assertEqual((len(keyed), len(anon)), (4, 6), calls)          # every keyed try fell back to anonymous
        for c in calls:
            self.assertIn("--proto-redir =https", c, c)
        self.assertNotIn("TOKEN", "\n".join(calls))                      # the key never in argv (as before)


class XrayReleaseRedirectOnlyToHttpsTest(unittest.TestCase):
    """REV-26 U2-b: the download of the xray release (``egress_ensure_xray_now``) had curl's default redirects too —
    the SHA pin catches a swapped file, the flag keeps it the same as every other download of code."""

    def test_every_curl_of_the_function_redirects_only_to_https(self):
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            body = sh_function(f.read(), "egress_ensure_xray_now").replace("\\\n", " ")
        calls = [ln for ln in body.splitlines() if " curl " in " %s " % ln.strip()]
        self.assertTrue(calls)
        for c in calls:
            self.assertIn("--proto-redir =https", c, c)
