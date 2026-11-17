"""HUNT-security 2026-11-15 U-2: the downloads of code from GitHub in install.sh (the self-update ``_k3_su_fetch``,
its peek ``_k3_su_peek``, the version of a branch ``k3_branch_version``, ``kaskad_gh_curl`` — the AmneziaWG core,
the scripts of 2.x) follow redirects only to https — with the key AND without it (the anonymous try had curl's
default: http and ftp redirects allowed). The functions run with a fake ``curl`` shell function that logs its
arguments: the keyed try fails, so the anonymous one runs too.

REV-28: a cut download leaves a file of the full length padded with NUL bytes (curl RC=28), while its first line is
still ``#!/bin/bash``. ``_k3_su_fetch`` must check the exit code and the integrity and retry; ``_k3_su_valid`` must
reject such a file instead of calling it a syntax error."""

import os
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# На Windows CreateProcess ищет bash.exe в System32 раньше PATH (там WSL-заглушка), поэтому нужен явный путь.
BASH = shutil.which("bash")
FUNCS = ("k3_upd_url", "_k3_su_fetch", "_k3_su_peek", "k3_branch_version", "kaskad_gh_curl", "_k3_su_valid")

# Подмена curl через shell-функцию: не зависит от PATH и работает в Git Bash. Режим задаётся CURL_MODE.
CURL_STUB = r"""
curl() {
  printf '%s\n' "$*" >> "$CURL_LOG"
  out=""; prev=""
  for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
  if [ "${CURL_MODE:-ok}" = keyed-fail ]; then
    for a in "$@"; do [ "$a" = "--config" ] && return 22; done
  fi
  cut=0
  [ "${CURL_MODE:-ok}" = cut-all ] && cut=1
  [ "${CURL_MODE:-ok}" = cut-first ] && [ "$(wc -l < "$CURL_LOG")" -le 1 ] && cut=1
  if [ "$cut" = 1 ]; then
    printf '#!/bin/bash\nKASKAD_VERSION="9.9.9"\nesac\n# K3_EOF: fake install.sh\n' > "$out"
    head -c 4096 /dev/zero >> "$out"
    return 28
  fi
  body='#!/bin/bash
KASKAD_VERSION="9.9.9"
esac
# K3_EOF: fake install.sh
'
  if [ -n "$out" ]; then printf '%s' "$body" > "$out"; else printf '%s' "$body"; fi
  return 0
}
"""


def sh_function(src, name):
    i = src.index("\n%s() {" % name) + 1
    return src[i:src.index("\n}\n", i) + 3]


def posix_path(p):
    """Git Bash не понимает 'C:\\...' как аргумент/scripts path — нужен '/c/...'."""
    if os.name != "nt":
        return p
    p = p.replace("\\", "/")
    return "/" + p.replace(":", "", 1) if len(p) > 1 and p[1] == ":" else p


@unittest.skipUnless(BASH, "no bash")
class AnonymousDownloadsRedirectOnlyToHttpsTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="k3-u2-")
        self.addCleanup(shutil.rmtree, self.d, True)
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.src = CURL_STUB + "".join(sh_function(sh, n) for n in FUNCS)

    def run_sh(self, body, mode="ok"):
        script = ('K3_REPO=owner/repo; KASKAD_DIR="$1"; K3_UPDATE_PEEK_BYTES=4096; '
                  'CURL_LOG="$1/curl.log"; CURL_MODE=%s\n'
                  'RED=""; NC=""; t() { echo "$1"; }\n' % mode + self.src + body)
        return subprocess.run([BASH, "-c", script, "x", posix_path(self.d)], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60)

    def calls(self):
        with open(os.path.join(self.d, "curl.log")) as f:
            return [ln for ln in f.read().splitlines() if ln]

    def test_every_try_keyed_or_not_redirects_only_to_https(self):
        r = self.run_sh('_k3_su_fetch main "$1/upd.sh" TOKEN "$1/hdr" || exit 11\n'
                        '_k3_su_fetch main "$1/upd.sh" "" "$1/hdr" || exit 12\n'
                        '_k3_su_peek main "$1/upd.sh" TOKEN "$1/hdr" || exit 13\n'
                        'v=$(k3_branch_version main TOKEN) && [ "$v" = 9.9.9 ] || exit 14\n'
                        'v=$(k3_branch_version main) && [ "$v" = 9.9.9 ] || exit 15\n'
                        'kaskad_gh_curl TOKEN https://example.com/a "$1/a" 10; kaskad_gh_curl "" https://example.com/a "$1/b" 10'
                        ' || exit 16\n', mode="keyed-fail")
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        calls = self.calls()
        anon = [c for c in calls if "--config" not in c]
        keyed = [c for c in calls if "--config" in c]
        self.assertEqual((len(keyed), len(anon)), (4, 6), calls)          # every keyed try fell back to anonymous
        for c in calls:
            self.assertIn("--proto-redir =https", c, c)
        self.assertNotIn("TOKEN", "\n".join(calls))                      # the key never in argv (as before)

    def test_cut_download_is_retried_and_accepted(self):
        r = self.run_sh('_k3_su_fetch main "$1/upd.sh" "" "$1/hdr" || exit 21\n'
                        'grep -q \'^KASKAD_VERSION="9.9.9"\' "$1/upd.sh" || exit 22\n', mode="cut-first")
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        self.assertEqual(len(self.calls()), 2, self.calls())              # RC=28 → one retry

    def test_all_cut_downloads_fail(self):
        r = self.run_sh('_k3_su_fetch main "$1/upd.sh" "" "$1/hdr" && exit 21; :\n', mode="cut-all")
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        self.assertEqual(len(self.calls()), 2, self.calls())              # two attempts, then give up

    def test_valid_rejects_nul_padded_file(self):
        r = self.run_sh('printf \'#!/bin/bash\\nKASKAD_VERSION="9.9.9"\\nesac\\n# K3_EOF: x\\n\' > "$1/bad.sh"\n'
                        'head -c 128 /dev/zero >> "$1/bad.sh"\n'
                        '_k3_su_valid "$1/bad.sh" && exit 21; :\n')
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        self.assertIn("UP_PARTIAL", r.stdout)

    def test_valid_rejects_file_without_version_or_tail(self):
        r = self.run_sh('printf \'#!/bin/bash\\nKASKAD_VERSION="9.9.9"\\n\' > "$1/bad.sh"\n'
                        '_k3_su_valid "$1/bad.sh" && exit 21; :\n')
        self.assertEqual(r.returncode, 0, (r.stdout, r.stderr))
        self.assertIn("UP_PARTIAL", r.stdout)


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


class SelfUpdateNeverAsksForGitHubKeyTest(unittest.TestCase):
    """«Обновить» не задаёт вопросов о ключе: репозиторий публичный, повторы делает _k3_su_fetch."""

    def test_failure_branch_has_no_key_prompt_or_key_storage(self):
        with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
            body = sh_function(f.read(), "self_update").replace("\r\n", "\n")
        m = re.search(r'    if \[ "\$ok" -eq 0 \]; then\n.*?\n    fi\n', body, re.S)
        self.assertIsNotNone(m, "the update-failure branch of self_update() is missing")
        fail = m.group(0)
        self.assertIn("k3_mark update_fetch_failed", fail)
        self.assertIn("UP_FETCHFAIL", fail)
        for marker in ("UP_PAT_ASK", "UP_PAT_HOW", "UP_PAT_SAVED", "UP_PAT_BAD",
                       "new_token", "read -", "UPDATE_TOKEN", "GITHUB_PAT"):
            self.assertNotIn(marker, fail, marker)

    def test_fetchfail_message_does_not_claim_private_repository(self):
        for lang in ("ru", "en"):
            path = os.path.join(ROOT, "lib", "kaskad", "i18n", "sh", "menu.%s.sh" % lang)
            with open(path, encoding="utf-8") as f:
                line = next(ln for ln in f if ln.startswith("M_%s_UP_FETCHFAIL=" % lang))
            self.assertNotIn("private", line.lower())
            self.assertNotIn("приватн", line.lower())

    def test_update_messages_do_not_mention_a_key(self):
        checks = (("lib/kaskad/i18n/catalog/ru/cli.json", '"cli.update.fetch":'),
                  ("lib/kaskad/i18n/catalog/en/cli.json", '"cli.update.fetch":'),
                  ("lib/kaskad/i18n/sh/menu.ru.sh", "M_ru_UP_CHK_FETCH="),
                  ("lib/kaskad/i18n/sh/menu.en.sh", "M_en_UP_CHK_FETCH="))
        for rel, prefix in checks:
            with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                line = next(ln for ln in f if prefix in ln)
            low = line.lower()
            for marker in ("github key", "ключ github", "меню 8", "menu 8"):
                self.assertNotIn(marker, low, "%s: %s" % (rel, marker))
