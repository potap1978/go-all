"""The standalone parser from install.sh must agree with the panel without PYTHONPATH."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from kaskad import util
from kaskad.gw import proxy_exit
from tests.fakes_gw import parser_source
from tests.test_util_redact_s1 import bash_redact


class ProxyCLI(unittest.TestCase):
    socks = "socks5://mockUser:mockPass%40x@192.0.2.12:1080?udp=1#office"
    http = "http-proxy://mockUser:mockPass%40x@[2001:db8::14]:8080#computer"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        lib = self.root / "opt/kaskad/lib"
        lib.mkdir(parents=True)
        (lib / "current").symlink_to(Path(__file__).resolve().parents[1] / "lib", target_is_directory=True)
        self.parser = self.root / "egress_parse.py"
        self.parser.write_text(parser_source(), encoding="utf-8")

    def parse(self, text, *args):
        proc = subprocess.run([sys.executable, "-I", str(self.parser), *args], input=text, text=True,
                              capture_output=True, cwd=self.root, check=True, timeout=15,
                              env=dict(os.environ, KASKAD_ROOT=str(self.root), K3_OPT=""))
        self.safe(proc.stderr)
        return proc.stdout

    def safe(self, text):
        self.assertNotIn("mockUser", text)
        self.assertNotIn("mockPass", text)

    def test_standalone_pool_and_bot(self):
        pool = self.socks + "\n" + self.http + "\n"
        self.assertEqual(self.parse(pool, "extract", "--paste"), pool)
        labels = self.parse(pool, "list", "--measure")
        self.safe(labels)
        self.assertIn("office", labels)
        self.assertIn("[2001:db8::14]:8080", labels)
        peers = self.parse(pool, "peers")
        self.safe(peers)
        for key in (self.socks, self.http):
            digest = hashlib.sha1(proxy_exit.peer_key(key).encode()).hexdigest()[:16]
            self.assertIn(digest, peers)
        cfg = json.loads(self.parse(pool, "config"))
        self.assertEqual([x["protocol"] for x in cfg["outbounds"][:2]], ["socks", "http"])
        self.assertFalse(cfg["inbounds"][0]["settings"]["udp"])
        self.assertTrue(json.loads(self.parse(self.socks, "config"))["inbounds"][0]["settings"]["udp"])

    def test_no_hidden_credentials_or_direct_loop(self):
        for line in (self.socks.replace("192.0.2.12", "127.0.0.1"),
                     self.http.replace("[2001:db8::14]", "169.254.169.254"),
                     self.http.replace("#computer", "?udp=1")):
            self.assertEqual(self.parse(line, "extract", "--paste"), "")
        text = "\n".join([self.socks, self.http, self.http.replace("http-proxy", "HTTP"),
                          self.socks.replace("socks5", "SOCKS5H"), self.socks.replace("socks5", "socks")]) + "\n"
        for output in [util.redact(text), bash_redact(text)]:
            self.safe(output)
            self.assertEqual(output.count("@"), 5)
