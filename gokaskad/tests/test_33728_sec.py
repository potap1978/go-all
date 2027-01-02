"""Security & Ubuntu 26.04 aptlock regression tests for 3.3.7.28 (SWARM-28-sec: SEC-B1, SEC-S1..S3, SEC-Z1..Z4, SEC-P1..P2, U26-3)."""

import http.client
import http.server
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from kaskad import aptlock, paths, sysrun, util
from kaskad.errors import USAGE, KaskadError
from kaskad.gw.probe import fetch as pfetch
from kaskad.ipcert import acme, http01
from kaskad.mcp import keys as mkeys
from kaskad.mcp import server as mcp_srv
from kaskad.panel import auth, conf, routes, server, ux
from tests.helpers import RootCase
from tests.ipcert.fakeca import FakeCA, FakeCrypto
from tests.panel.panelcase import PanelCase
from tests.test_i18n_terms_sh import bash4

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL_SH = os.path.join(ROOT, "install.sh")
SH_DIR = os.path.join(ROOT, "lib", "kaskad", "i18n", "sh")


class BashSecurityTest(unittest.TestCase):
    """SEC-B1, SEC-S3 (bash log_action), SEC-Z1, SEC-P2, U26-3 (k3_apt_wait) in install.sh."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="k3-sec28-")
        self.kroot = os.path.join(self.tmp, "root")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(os.path.join(self.kroot, "etc", "kaskad"), exist_ok=True)
        os.makedirs(os.path.join(self.kroot, "var", "log"), exist_ok=True)
        os.makedirs(self.bin, exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_sh(self, body, extra_env=None, stdin=b""):
        env = dict(os.environ)
        for k in ("KASKAD_LANG", "LC_ALL"):
            env.pop(k, None)
        env.update({
            "KASKAD_ROOT": self.kroot,
            "PATH": self.bin + ":" + env.get("PATH", "/usr/bin:/bin"),
            "LANG": "en_US.UTF-8",
        })
        if extra_env:
            env.update(extra_env)
        head = (
            'source "$1" --lib >/dev/null 2>&1 || exit 97\n'
            'for f in "$2"/*.sh; do . "$f"; done\n'
        )
        r = subprocess.run([bash4(), "-c", head + body, "x", INSTALL_SH, SH_DIR],
                           env=env, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    def _install_curl_spy(self):
        cfg_dump = os.path.join(self.tmp, "curl_stdin.txt")
        argv_dump = os.path.join(self.tmp, "curl_argv.txt")
        curl_sh = os.path.join(self.bin, "curl")
        with open(curl_sh, "w", encoding="utf-8") as f:
            f.write("#!/usr/bin/env bash\n"
                    'printf "%%s\\n" "$*" >> "%s"\n'
                    'cat >> "%s"\n'
                    'echo "vless://11111111-2222-3333-4444-555555555555@198.51.100.9:443?type=tcp&security=reality&pbk=8FXcm8haAt5zxGJFC6-71alFTj_LhAL5hbOx7QBE6lc&sid=80cd0a54&sni=www.microsoft.com#ok"\n'
                    % (argv_dump, cfg_dump))
        os.chmod(curl_sh, 0o755)
        return cfg_dump, argv_dump

    def test_sec_b1_multiline_url_never_reaches_curl_config(self):
        cfg_dump, argv_dump = self._install_curl_spy()
        target_file = os.path.join(self.tmp, "dropped")
        payload = "https://sub.example.test/sub\noutput %s\n#" % target_file
        rc, _ = self.run_sh(
            'egress_ensure_parser() { :; }\n'
            'EGRESS_PARSE_PY=/bin/true\n'
            'inp=$(cat)\n'
            'egress_collect_links "$inp" >/dev/null 2>&1 || true\n',
            stdin=payload.encode("utf-8"),
        )
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(cfg_dump), "multi-line input must not invoke curl -K -")
        self.assertFalse(os.path.exists(target_file))

        # Single-line valid URL still works and passes --proto / --proto-redir / --max-filesize
        rc2, _ = self.run_sh(
            'egress_ensure_parser() { :; }\n'
            'EGRESS_PARSE_PY=/bin/true\n'
            'egress_collect_links "  https://sub.example.test/s-%s  " >/dev/null 2>&1 || true\n' % ("A" * 43),
        )
        self.assertEqual(rc2, 0)
        with open(cfg_dump, encoding="utf-8") as f:
            cfg = f.read()
        self.assertEqual(cfg.splitlines(), ['url = "https://sub.example.test/s-%s/all.vpn"' % ("A" * 43)])
        with open(argv_dump, encoding="utf-8") as f:
            argv = f.read()
        self.assertIn("--proto =http,https", argv)
        self.assertIn("--proto-redir =http,https", argv)
        self.assertIn("--max-filesize 1048576", argv)

    def test_sec_b1_curl_escape_and_bot_state_permissions(self):
        cfg_dump, _ = self._install_curl_spy()
        rc, out = self.run_sh(
            'hdr=$(mktemp "%s/hdr.XXXXXX")\n'
            '_k3_su_fetch main "%s/out.sh" $\'ghp_abc"\\noutput /tmp/evil\\r\\n\' "$hdr" || true\n'
            'cat "$hdr"\n'
            'BOT_TOKEN=$\'123:abc"\\noutput /tmp/evil\'\n'
            'BOT_PROXY=$\'socks5://127.0.0.1:9"\\nheader = "X: 1\'\n'
            'tg_curl getMe >/dev/null 2>&1 || true\n'
            'bot_set_state system "UPDATE_TOKEN=secret123"\n'
            'stat -c %%a "$BOT_STATE_DIR/system" 2>/dev/null || stat -f %%Lp "$BOT_STATE_DIR/system"\n'
            % (self.tmp, self.tmp)
        )
        self.assertEqual(rc, 0, out)
        lines = [ln for ln in out.splitlines() if ln.strip()]
        # Header config must be a single line with escaped quote and stripped newline
        self.assertEqual(len([ln for ln in lines if ln.startswith("header =")]), 1, out)
        self.assertNotIn("output /tmp/evil\n", out)
        self.assertEqual(lines[-1], "600")
        with open(cfg_dump, encoding="utf-8") as f:
            tg_cfg = f.read().splitlines()
        self.assertEqual(len(tg_cfg), 2, tg_cfg)
        self.assertTrue(tg_cfg[0].startswith('url = "https://api.telegram.org/bot'))
        self.assertTrue(tg_cfg[1].startswith('proxy = "socks5://'))

    def test_sec_s3_bash_log_action_refuses_symlink(self):
        victim = os.path.join(self.tmp, "victim.txt")
        with open(victim, "w", encoding="utf-8") as f:
            f.write("intact\n")
        log_link = os.path.join(self.kroot, "var", "log", "kaskad.log")
        os.symlink(victim, log_link)
        rc, _ = self.run_sh('log_action "injected line"\n')
        self.assertEqual(rc, 0)
        with open(victim, encoding="utf-8") as f:
            self.assertEqual(f.read(), "intact\n")

    def test_sec_z1_bot_callbacks_and_get_my_ip_validate_ip(self):
        ping_mark = os.path.join(self.tmp, "ping_called")
        with open(os.path.join(self.bin, "ping"), "w", encoding="utf-8") as f:
            f.write('#!/usr/bin/env bash\nprintf "%%s\\n" "$*" >> "%s"\nexit 1\n' % ping_mark)
        os.chmod(os.path.join(self.bin, "ping"), 0o755)
        with open(os.path.join(self.bin, "curl"), "w", encoding="utf-8") as f:
            f.write('#!/usr/bin/env bash\necho "<html>captive portal ; touch %s</html>"\n' % ping_mark)
        os.chmod(os.path.join(self.bin, "curl"), 0o755)
        rc, out = self.run_sh(
            'edits=0\n'
            'tg_edit() { edits=$((edits+1)); }\n'
            'tg_send() { :; }\n'
            'for cb in "ps:-f" "po:-s65507" "p10:-i0.1" "p60:127.0.0.1;id" "ma:bad_ip"; do\n'
            '    bot_handle_callback 100 1 "" "$cb"\n'
            'done\n'
            'wait\n'
            'smart_ping "-f" 1 || true\n'
            'tcp_ping "127.0.0.1/admin#" 80 1 || true\n'
            'get_my_ip\n'
            'echo "EDITS=$edits MY_IP=$MY_IP"\n'
        )
        self.assertEqual(rc, 0, out)
        self.assertIn("EDITS=5 MY_IP=N/A", out)
        self.assertFalse(os.path.exists(ping_mark), "ping must never run on non-IP arguments")

    def test_u26_3_default_apt_wait_is_1200s(self):
        rc, out = self.run_sh('K3_LANG=en; echo "WAIT=$K3_APT_WAIT MIN=$(t I_APT_10MIN)"\n')
        self.assertEqual(rc, 0, out)
        self.assertIn("WAIT=1200 MIN=20 minutes", out)


class PanelHostAndCsrfSecTest(PanelCase):
    """SEC-S1, SEC-S2, SEC-Z2, SEC-P1 in lib/kaskad/panel/*."""

    def test_sec_s1_malformed_host_rejected_and_trailing_dot_preserved(self):
        for bad in (
            "localhost:@evil.example/x#",
            "localhost:80@evil.example",
            "[::1]@evil.example",
            "[::1]evil.example",
            "[::1]:0",
            "[::1]:70000",
            "[2001:db8::1%eth0]:8443",
            "127.0.0.1:0",
            "127.0.0.1:65536",
            "127.0.0.1:abc",
            "127.0.0.1.",
            "999.0.0.1",
            "example..com",
            "-bad.example.com",
            "bad-.example.com",
            "vpn.example.com..",
        ):
            self.assertIsNone(server._parse_host(bad), bad)
            self.assertEqual(server._host_name(bad), "", bad)
            self.assertEqual(server.canonical_host(bad), "", bad)
            r = self.call("GET", "/api/panel", headers={"Host": bad})
            self.assertEqual(r.status, 403, (bad, r.status))

        # Valid hosts & REV-26-rest F7 trailing-dot canonicalization
        self.assertEqual(server._parse_host("VPN.Example.COM.:8443"), ("vpn.example.com", 8443))
        self.assertEqual(server.canonical_host("VPN.Example.COM.:8443"), "vpn.example.com:8443")
        self.assertEqual(server.canonical_host("[2001:DB8::0001]:8443"), "[2001:db8::1]:8443")
        self.assertEqual(self.call("GET", "/api/panel", headers={"Host": "localhost.:1980"}).status, 200)

        # POST /api/panel/link never builds an @authority hijack URL
        r_link = self.call("POST", "/api/panel/link", {"ttl": 300}, headers={"Host": "localhost.:1980"})
        self.assertEqual(r_link.status, 200, r_link.body)
        self.assertTrue(r_link.json()["url"].startswith("http://localhost:1980/login?t="), r_link.json())

    def test_sec_s1_duplicate_host_400_and_multi_cookie_joined(self):
        port = self.panel.servers["local"][0].server_address[1]
        # Raw socket with two Host headers -> 400 Bad Request
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b"GET /api/panel HTTP/1.1\r\nHost: 127.0.0.1\r\nHost: evil.example\r\nConnection: close\r\n\r\n")
            raw = s.recv(4096).decode("utf-8", "replace")
        self.assertTrue(raw.startswith("HTTP/1.1 400 "), raw)

        # Multiple Cookie headers (RFC 9113 §8.2.3 HTTP/2 split) are joined with "; "
        auth.set_password("StrongPass123!")
        conf.save(dict(conf.load(), require_password=True))
        self.panel.reload()
        tok = auth.SESSIONS.create("password", "127.0.0.1")
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            c.putrequest("GET", "/api/panel", skip_host=True)
            c.putheader("Host", "127.0.0.1:%d" % port)
            c.putheader("Cookie", "other=1")
            c.putheader("Cookie", "%s=%s" % (auth.COOKIE, tok))
            c.endheaders()
            resp = c.getresponse()
            resp.read()
            self.assertEqual(resp.status, 200)
        finally:
            c.close()

    def test_sec_s2_populated_get_routes_and_same_site_blocked(self):
        for path in ("/api/mcp", "/api/site/categories", "/api/site/templates",
                     "/api/gw", "/api/gw/inbounds", "/api/gw/vless/masks"):
            for hdr in ({"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Origin": "http://127.0.0.1:3000"}):
                n = len(self.w.runner.calls)
                r = self.call("GET", path, headers=hdr)
                self.assertEqual(r.status, 403, (path, hdr, r.status))
                self.assertEqual(self.w.runner.calls[n:], [], (path, hdr))

    def test_sec_z2_policy_check_url_rate_limits_per_session_token(self):
        pfetch.LinkLimiter. _shared = None  # ensure independent check via fresh sessions
        s1 = {"via": "password", "ip": "127.0.0.1", "token": "tok_session_alpha_1234567890"}
        s2 = {"via": "password", "ip": "127.0.0.1", "token": "tok_session_bravo_1234567890"}
        from kaskad.panel import api
        req1 = routes.Request("POST", "/api/gw/policy/check-url", {}, {}, b'{"url":"https://example.com"}',
                              None, s1, "127.0.0.1", "http")
        req2 = routes.Request("POST", "/api/gw/policy/check-url", {}, {}, b'{"url":"https://example.com"}',
                              None, s2, "127.0.0.1", "http")
        # First call in session 1 consumes its 30s slot (returns 200 with no_exit since pool is empty)
        r1 = api.gw_policy_check_url(req1)
        self.assertEqual(r1.status, 200)
        # Immediate second call in session 1 hits per-session 429
        with self.assertRaises(routes.HttpError) as cm:
            api.gw_policy_check_url(req1)
        self.assertEqual(cm.exception.status, 429)
        # Session 2 from the SAME IP has its own bucket and succeeds!
        r2 = api.gw_policy_check_url(req2)
        self.assertEqual(r2.status, 200)

    def test_sec_p1_trailing_newlines_rejected_and_userpage_sfs_normalized(self):
        tok = auth.issue_link(by="test", ttl=300)
        self.assertFalse(auth.link_alive(tok + "\n"))
        self.assertFalse(auth.redeem_link(tok + "\n"))
        self.assertTrue(auth.link_alive(tok))
        self.assertEqual(auth.cookie_token({"cookie": "%s=%s\nx" % (auth.COOKIE, "a" * 32)}), "")
        from kaskad.panel import userpage
        req_up = routes.Request("POST", "/p/x/keys", {}, {"content-type": "application/json", "sec-fetch-site": " Same-Origin "},
                                b"{}", mock.Mock(group=lambda _: "x"), None, "198.51.100.5", "https")
        with mock.patch.object(userpage, "authorize", return_value={"enabled": False}), \
                mock.patch.object(userpage.GUARDS, "nonce_take", return_value=True):
            self.assertEqual(userpage.keys(req_up).status, 403)
        self.assertFalse(conf.PROXY_PATH_RE.match("abcdef\n"))
        self.assertFalse(conf.DOMAIN_RE.match("vpn.example.com\n"))
        self.assertIsNone(auth.LOGIN_RE.match("admin\n"))
        with self.assertRaises(routes.HttpError) as cm:
            req = routes.Request("DELETE", "/api/mcp/keys/x", {}, {}, b"",
                                 mock.Mock(group=lambda _: "SHA256:" + "A" * 43 + "\n"),
                                 {"via": "tunnel"}, "127.0.0.1", "http")
            ux.mcp_key_del(req)
        self.assertEqual(cm.exception.status, 400)


class McpAndLogSecTest(RootCase):
    """SEC-S3 (+ util.log_action Guardrail #4), SEC-Z1 (mcp/keys.py), SEC-Z4 (actions.json)."""

    def test_sec_s3_audit_and_util_log_refuse_symlinks_and_fifo(self):
        victim = os.path.join(self.root, "victim.txt")
        with open(victim, "w", encoding="utf-8") as f:
            f.write("original\n")
        audit_link = os.path.join(self.root, "var", "log", "kaskad-mcp.log")
        os.makedirs(os.path.dirname(audit_link), exist_ok=True)
        os.symlink(victim, audit_link)

        log = mcp_srv.Log(40, io.StringIO())
        aud = mcp_srv.Audit(audit_link, log)
        self.assertFalse(aud.writable())
        aud.write("call", "version", "version", {}, "ok", 0, 1)
        with open(victim, encoding="utf-8") as f:
            self.assertEqual(f.read(), "original\n")

        # Pre-existing 0644 regular file is tightened to 0600 on open
        os.unlink(audit_link)
        with open(audit_link, "w", encoding="utf-8") as f:
            f.write("")
        os.chmod(audit_link, 0o644)
        self.assertTrue(aud.writable())
        self.assertEqual(os.stat(audit_link).st_mode & 0o777, 0o600)

        # util.log_action refuses symlink at /var/log/kaskad.log and tightens 0644 -> 0600
        klog = paths.log()
        os.makedirs(os.path.dirname(klog), exist_ok=True)
        os.symlink(victim, klog)
        util.log_action("must not write through symlink")
        with open(victim, encoding="utf-8") as f:
            self.assertEqual(f.read(), "original\n")
        os.unlink(klog)
        with open(klog, "w", encoding="utf-8") as f:
            f.write("")
        os.chmod(klog, 0o644)
        util.log_action("safe regular file")
        self.assertEqual(os.stat(klog).st_mode & 0o777, 0o600)
        with open(klog, encoding="utf-8") as f:
            self.assertIn("safe regular file", f.read())

    def test_sec_s3_mcp_oversized_line_returns_parse_error_without_dropping_session(self):
        ctl = os.path.join(self.root, "ctl")
        with open(ctl, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\necho \'{"ok":true}\'\n')
        os.chmod(ctl, 0o755)
        env = {
            "KASKAD_MCP_CTL": ctl,
            "KASKAD_MCP_AUDIT": os.path.join(self.root, "audit.log"),
        }
        err_buf = io.StringIO()
        settings, log, catalog, bridge, audit = mcp_srv.build(env, os.path.dirname(mcp_srv.__file__), err_buf)
        srv = mcp_srv.Server(settings, catalog, bridge, audit, log)
        huge = b'{"jsonrpc":"2.0","id":1,"method":"ping","pad":"' + (b"A" * (mcp_srv.MAX_RPC_LINE + 50000)) + b'"}\n'
        valid = b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
        out = io.BytesIO()
        rc = mcp_srv.serve(srv, io.BytesIO(huge + valid), out, log)
        self.assertEqual(rc, 0)
        replies = [json.loads(ln.decode("utf-8")) for ln in out.getvalue().splitlines() if ln.strip()]
        self.assertEqual(len(replies), 2, replies)
        self.assertEqual(replies[0]["error"]["code"], mcp_srv.PARSE_ERROR)
        self.assertEqual(replies[1]["id"], 2)
        self.assertEqual(replies[1]["result"], {})

    def test_sec_z1_and_p1_mcp_keys_host_and_label_validation(self):
        with mock.patch("kaskad.gw.model.public_host", return_value="203.0.113.55"):
            for unsafe in ("N/A", "-oProxyCommand=id", "1.2.3.4; id", "<html>bad</html>", "999.1.1.1", "bad host"):
                self.assertEqual(mkeys.host_guess(unsafe), "203.0.113.55", unsafe)
        self.assertEqual(mkeys.host_guess("203.0.113.10"), "203.0.113.10")
        self.assertEqual(mkeys.host_guess("[2001:db8::1]"), "2001:db8::1")
        self.assertEqual(mkeys.host_guess("vpn.example.com."), "vpn.example.com")

        ed = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHYQVexUVwrWE3ClSz+u3fw9zsSdIB/hQ6bgD7OtwSt8"
        with self.assertRaises(KaskadError) as cm:
            mkeys.add(ed, label="agent\n")
        self.assertEqual(cm.exception.code, USAGE)
        with self.assertRaises(KaskadError) as cm2:
            mkeys.delete("SHA256:" + "A" * 43 + "\n")
        self.assertEqual(cm2.exception.code, USAGE)

    def test_sec_z4_mcp_actions_schema_bounds(self):
        with open(os.path.join(os.path.dirname(mcp_srv.__file__), "actions.json"), encoding="utf-8") as f:
            doc = json.load(f)
        pt = doc["param_types"]
        self.assertEqual(pt["addr_rotate"]["maxLength"], 8)
        rx = pt["addr_rotate"]["pattern"]
        import re
        self.assertIsNotNone(re.fullmatch(rx, "off"))
        self.assertIsNotNone(re.fullmatch(rx, "1"))
        self.assertIsNotNone(re.fullmatch(rx, "90"))
        for bad in ("0", "91", "-1", "on", "1;id"):
            self.assertIsNone(re.fullmatch(rx, bad), bad)
        self.assertEqual(pt["inbounds"]["maxLength"], 256)
        self.assertEqual(pt["backup_parts"]["maxLength"], 256)


class IpcertSecTest(RootCase):
    """SEC-Z3: ACME URL scheme / redirect downgrade checks and Standalone HTTP-01 connection cleanup."""

    def test_sec_z3_acme_rejects_file_non_https_and_downgrade_redirects(self):
        for bad_url in (
            "file:///etc/passwd",
            "ftp://example.com/dir",
            "http://example.com/dir",
            "http://169.254.169.254/latest/meta-data/",
            "https://user:pass@acme.example.com/dir",
            "https://acme.example.com/dir\r\nX-Injected: 1",
        ):
            with self.assertRaises(acme.AcmeError) as cm:
                acme.http_request("GET", bad_url, timeout=2)
            self.assertEqual(cm.exception.reason, "net", bad_url)

        # Client also blocks non-HTTPS step URLs returned by a malicious directory even with custom transport
        ca = FakeCA("1.1.1.1")
        crypto = FakeCrypto()
        key = os.path.join(self.root, "acc.key")
        crypto._gen(key)
        cli = acme.Client("https://ca.test/dir", crypto, key, transport=ca.transport)
        cli._dir = {"newNonce": "file:///etc/hostname", "newOrder": "https://ca.test/new-order"}
        with self.assertRaises(acme.AcmeError) as cm2:
            cli._nonce()
        self.assertEqual(cm2.exception.reason, "net")

        # Token with trailing newline rejected by fullmatch
        def bad_authz_transport(method, url, body, headers, timeout):
            return 200, {"replay-nonce": "n1"}, json.dumps({
                "status": "pending",
                "challenges": [{"type": "http-01", "url": "https://ca.test/ch", "token": "a" * 20 + "\n"}],
            }).encode("utf-8")
        cli2 = acme.Client("https://ca.test/dir", crypto, key, transport=bad_authz_transport)
        cli2._nonces.append("n0")
        cli2.kid = "https://ca.test/acct/1"
        with self.assertRaises(acme.AcmeError) as cm3:
            cli2.http01("https://ca.test/authz/1")
        self.assertEqual(cm3.exception.reason, "server")

        # Loopback HTTP test server redirecting to file:// or external http:// is blocked by _SafeRedirect
        class RedirHandler(http.server.BaseHTTPRequestHandler):
            target = "file:///etc/passwd"

            def log_message(self, fmt, *a):
                pass

            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", self.target)
                self.end_headers()

        srv = http.server.HTTPServer(("127.0.0.1", 0), RedirHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            for target in ("file:///etc/passwd", "http://169.254.169.254/latest"):
                RedirHandler.target = target
                with self.assertRaises(acme.AcmeError) as cm4:
                    acme.http_request("GET", "http://127.0.0.1:%d/dir" % port, timeout=3)
                self.assertEqual(cm4.exception.reason, "net", target)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_sec_z3_standalone_http01_closes_stalled_sockets_on_stop(self):
        runner = sysrun.FakeRunner()
        st = http01.Standalone(runner, port=0, host="127.0.0.1").start()
        self.assertEqual(http01._Handler.timeout, http01.SOCKET_TIMEOUT)
        # Open an idle Slowloris socket that sends no request line
        idle = socket.create_connection(("127.0.0.1", st.port), timeout=3)
        try:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and not st.srv._socks:
                time.sleep(0.02)
            self.assertEqual(len(st.srv._socks), 1)
            t0 = time.monotonic()
            st.stop()
            self.assertLess(time.monotonic() - t0, 1.5, "Standalone.stop() must abort stalled sockets promptly")
            self.assertIsNone(st.srv)
        finally:
            idle.close()


if __name__ == "__main__":
    unittest.main()
