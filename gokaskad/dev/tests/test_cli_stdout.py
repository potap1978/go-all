"""SEC-3371 П-1: stdout of kaskadctl never gives a raw byte 0x80–0x9F of a text that is not UTF-8 (an old name read
with ``surrogateescape``): «?» instead — under the locale C (surrogateescape) and under UTF-8 (strict: no crash)."""

import io
import os
import subprocess
import sys
import unittest

from kaskad import cli

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class SafeStdoutTest(unittest.TestCase):
    def test_a_lone_byte_is_replaced(self):
        for errors in ("surrogateescape", "strict"):
            raw = io.BytesIO()
            s = io.TextIOWrapper(raw, encoding="utf-8", errors=errors)
            cli.safe_stdout(s)
            s.write("a\udc9b2J Вена\n")
            s.flush()
            self.assertEqual(raw.getvalue(), "a?2J Вена\n".encode("utf-8"), errors)

    def test_not_a_text_wrapper_is_left(self):
        cli.safe_stdout(io.StringIO())                          # no reconfigure: nothing raised

    def test_the_entry_of_kaskadctl_calls_it(self):
        lib = os.path.join(ROOT, "lib")
        env = dict(os.environ, LC_ALL="C", LANG="C")
        code = ("import runpy, sys; sys.path.insert(0, %r); sys.argv = ['kaskadctl', 'version']; "
                "runpy.run_module('kaskad', run_name='__main__', alter_sys=True)") % lib
        r = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(lib, "kaskad", "__main__.py"), encoding="utf-8") as f:
            self.assertIn("safe_stdout()", f.read())
        # the locale C: stdout of python is surrogateescape — a raw 0x9B without safe_stdout
        code = "import sys; sys.path.insert(0, %r); from kaskad import cli; %s sys.stdout.write('a\\udc9b2J\\n')"
        for call, want in (("cli.safe_stdout();", b"a?2J\n"), ("", b"a\x9b2J\n")):
            r = subprocess.run([sys.executable, "-I", "-c", code % (lib, call)], env=env, capture_output=True, timeout=60)
            self.assertEqual(r.stdout, want, (call, r.stderr))

    def test_the_version_a_parser_reads(self):
        # REV-26-last A3: «kaskadctl version» went from 2 words («Kaskad 3.3.7.25») to 3 («goKaskad K-3 3.3.7.26»).
        # Who reads it: tools/k3_install_test.sh (the whole line), the live smoke check (the first dotted number);
        # MCP and the rest take --json; install.sh only its exit code; goInstaller and the migration read
        # KASKAD_VERSION= of the file. No one takes the 2nd word. The version is the last word and the only number
        import json
        import re
        from kaskad import __version__
        lib = os.path.join(ROOT, "lib")
        code = ("import runpy, sys; sys.path.insert(0, %r); sys.argv = ['kaskadctl', 'version'] + sys.argv[1:]; "
                "runpy.run_module('kaskad', run_name='__main__', alter_sys=True)") % lib
        out = {}
        for flag in ("", "--json"):
            r = subprocess.run([sys.executable, "-I", "-c", code] + ([flag] if flag else []), capture_output=True,
                               timeout=60, env=dict(os.environ, LC_ALL="C.UTF-8"))
            self.assertEqual(r.returncode, 0, r.stderr)
            out[flag] = r.stdout.decode("utf-8")
        self.assertEqual(out[""], "goKaskad K-3 %s\n" % __version__)
        self.assertEqual(out[""].split()[-1], __version__)
        self.assertEqual(re.findall(r"\b\d+\.\d+\.\d+(?:\.\d+)?\b", out[""]), [__version__])
        self.assertEqual(json.loads(out["--json"]), {"version": __version__})

if __name__ == "__main__":
    unittest.main()
