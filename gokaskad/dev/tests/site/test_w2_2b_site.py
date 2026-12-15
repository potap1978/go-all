"""Wave 2 · Stream 2B ([q35] + [q37]) comprehensive unit, security, API, CLI, Bot & Frontend tests.

Covers:
  1. [q35] www.<domain> -> <domain> redirect toggle & optional secondary domain in model/nginx/acme/ops/panel/cli
     preserving .well-known/acme-challenge, Let's Encrypt certs, SNI/443 sharing (behind xray), and secret panel path.
  2. Safe Staging Fetcher (github_src.py): isolated 0700 staging, strict SSRF/URL validation (pinned 40-hex commit_sha),
     <= 32 MiB archive cap, <= 64 MiB & <= 400 files extraction cap, zip-slip (..), absolute path, tar & zip symlink,
     and special device/FIFO rejection.
  3. [q37] 3-Layer Anti-Tampering Scanner (scanner.py): Layer 1 (Code/XSS/eval/Function/inline on*/external script/
     external meta-refresh/SVG script/obfuscation/.php), Layer 2 (Ads/Trackers/Miners/external iframe/form/Referer),
     Layer 3 (RU & EN VPN/VLESS/Xray/casino/betting/politics/crypto-scam stop-words).
  4. Real-Time Catalog Liveness Filter & Commit-Pin Drift Gate across Web (/api/site/templates?live=1,
     POST /api/site/template), Telegram Bot (bot/site.py: category, search, random, card, install), and CLI
     (kaskadctl site templates --live): dead/404/unreachable repos hidden, 300s TTL cache, and 409 preview_required
     gate on upstream commit drift until staged, scanned, previewed, and confirmed (confirm_sha == staged_sha).
  5. Isolated Staging Preview Route (/api/site/staging/preview & /api/site/staging/preview/<path>): admin-auth only
     (401 unauthenticated), strict CSP sandbox + X-Frame-Options: SAMEORIGIN + Cache-Control: no-store, traversal &
     symlink blocking.
  6. Atomic Promotion, 1-Click Rollback & site.ops.check / ops.tick SHA-256 manifest tamper detection.
  7. Frontend (pages/site-guard.js, pages/site-guard-i18n-{ru,en}.js, site-guard.css): Node.js behavior, RU/EN key
     parity & zero Cyrillic in EN, strict CSP (zero inline style attributes / .style mutations), responsive CSS checks.
"""

import hashlib
import io
import json
import os
import re
import socket
import stat
import subprocess
import tarfile
import tempfile
import unittest
import urllib.error
import zipfile
from unittest import mock

from kaskad import cli as kcli
from kaskad import paths, state, sysrun, util
from kaskad.errors import CONFLICT, USAGE, KaskadError
from kaskad.panel import conf as pconf
from kaskad.site import acme, github_src, model, nginx, ops, scanner
from kaskad.site import templates as T
from kaskad.site import tplhealth as H
from tests.bot.test_site_cover import CoverCase
from tests.helpers import RootCase
from tests.panel.panelcase import PanelCase
from tests.site.sitecase import DOMAIN

SHA_A = "9f4c2a1000000000000000000000000000000001"
SHA_B = "e39c4b2000000000000000000000000000000002"
SHA_C = "4b81e0c000000000000000000000000000000003"

CLEAN_INDEX_HTML = (
    "<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
    "<title>Zerno Coffee Roasters</title>"
    "<link rel=\"stylesheet\" href=\"css/style.css\"></head>"
    "<body><main><h1>Specialty Coffee Roasted Weekly</h1>"
    "<p>Small-batch arabica beans from Ethiopia, Colombia, and Guatemala.</p>"
    "<img src=\"img/beans.webp\" alt=\"Coffee beans\"></main></body></html>"
)
CLEAN_STYLE_CSS = "body { font-family: sans-serif; background: #14110f; color: #f5ede3; }\n"


def make_zip_bytes(entries, symlinks=(), specials=()):
    """Build an in-memory .zip archive from ``{path: bytes|str}``, optional symlink entries, and special modes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            info = zipfile.ZipInfo(name)
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            zf.writestr(info, raw)
        for link_name, target in symlinks:
            info = zipfile.ZipInfo(link_name)
            info.create_system = 3
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, target.encode("utf-8"))
        for spec_name, mode_bits in specials:
            info = zipfile.ZipInfo(spec_name)
            info.create_system = 3
            info.external_attr = mode_bits << 16
            zf.writestr(info, b"")
    return buf.getvalue()


def make_tar_gz_bytes(entries, symlinks=(), hardlinks=(), fifos=()):
    """Build an in-memory .tar.gz archive with optional top-level GitHub wrapper directory."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, content in entries.items():
            raw = content.encode("utf-8") if isinstance(content, str) else bytes(content)
            ti = tarfile.TarInfo(name=name)
            ti.size = len(raw)
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(raw))
        for link_name, target in symlinks:
            ti = tarfile.TarInfo(name=link_name)
            ti.type = tarfile.SYMTYPE
            ti.linkname = target
            ti.mode = 0o777
            tf.addfile(ti)
        for link_name, target in hardlinks:
            ti = tarfile.TarInfo(name=link_name)
            ti.type = tarfile.LNKTYPE
            ti.linkname = target
            tf.addfile(ti)
        for fifo_name in fifos:
            ti = tarfile.TarInfo(name=fifo_name)
            ti.type = tarfile.FIFOTYPE
            ti.mode = 0o600
            tf.addfile(ti)
    return buf.getvalue()


class FakeHttpResp(object):
    def __init__(self, body, status=200, headers=None):
        self._buf = io.BytesIO(body)
        self.status = status
        self.headers = dict(headers or {})

    def read(self, n=-1):
        return self._buf.read(n)

    def getcode(self):
        return self.status

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# ── 1. [q35] www. Redirect & Secondary Domain Tests ────────────────────────

class WwwAndSecondaryDomainTest(RootCase):

    def setUp(self):
        super().setUp()
        self.r = sysrun.FakeRunner({"nginx"})
        self.nginx_test_rc = 0
        self.nginx_dump = "# configuration file /etc/nginx/sites-enabled/kaskad:\n# Kaskad 3: site vhost.\n"
        self.r.on(["nginx", "-v"], (0, "", "nginx version: nginx/1.24.0\n"))
        self.r.on(["nginx", "-t"], lambda argv, inp: (self.nginx_test_rc, "ok\n" if not self.nginx_test_rc else "",
                                                      "bad config\n" if self.nginx_test_rc else ""))
        self.r.on(["nginx", "-T"], lambda argv, inp: (0, self.nginx_dump, ""))
        self.r.on(["systemctl", "is-active", "nginx"], (0, "active\n", ""))
        self.r.on(["systemctl", "enable", "nginx"], (0, "", ""))
        self.r.on(["systemctl", "start", "nginx"], (0, "", ""))
        self.r.on(["systemctl", "reload", "nginx"], (0, "", ""))

    def test_model_www_and_secondary_validation(self):
        self.assertEqual(model.www_domain_of("vpn.example.com"), "www.vpn.example.com")
        self.assertEqual(model.www_domain_of("www.vpn.example.com"), "")
        self.assertEqual(model.parse_secondary_domain("", primary="vpn.example.com"), "")
        self.assertEqual(model.parse_secondary_domain("Alt.Example.org", primary="vpn.example.com"), "alt.example.org")
        for same in ("vpn.example.com", "VPN.EXAMPLE.COM", "www.vpn.example.com"):
            with self.assertRaises(KaskadError) as ctx:
                model.parse_secondary_domain(same, primary="vpn.example.com")
            self.assertEqual(ctx.exception.code, USAGE)
        s = model.peek({"site": {"domain": "vpn.example.com", "www_redirect": True,
                                 "secondary_domain": "alt.example.org"}})
        self.assertEqual(model.extra_domains(s), ["www.vpn.example.com", "alt.example.org"])

    def test_nginx_render_www_and_secondary_preserves_acme_certs_behind_and_secret(self):
        secret = "app-" + "Q" * 86
        base = nginx.render(DOMAIN, secret, ipv6=True, version="1.24.0")
        self.assertNotIn("www." + DOMAIN, base)
        self.assertIn("location = /%s/api/site/staging/zip" % secret, base)
        self.assertIn("client_max_body_size 32m;", base)
        # B9: voice transcription endpoint receives an explicit 8m body size override in nginx
        self.assertIn("location = /%s/api/gw/ai/transcribe" % secret, base)
        self.assertIn("client_max_body_size 8m;", base)

        both = nginx.render(DOMAIN, secret, ipv6=True, version="1.24.0",
                            www_redirect=True, secondary_domain="alt.example.org",
                            behind="/run/kaskad/nginx-front.sock", h2c="/run/kaskad/nginx-front-h2c.sock")
        # S2: primary server_name stays strictly primary; both www.<domain> and secondary_domain get dedicated 301 blocks!
        self.assertIn("server_name vpn.example.com;", both)
        self.assertIn("server_name www.vpn.example.com;", both)
        self.assertIn("server_name alt.example.org;", both)
        # ACME challenge is served BEFORE the 301 redirect on port 80 for both www.<domain> AND secondary_domain
        for host_hdr in ("server_name www.vpn.example.com;", "server_name alt.example.org;"):
            redir_80 = both.index(host_hdr)
            p80_acme = both.index("location ^~ /.well-known/acme-challenge/", redir_80)
            p80_redir = both.index("return 301 https://vpn.example.com$request_uri;", redir_80)
            self.assertLess(p80_acme, p80_redir)
        # Behind-xray unix sockets, HTTPS www+secondary->apex 301 server blocks, and secret panel location remain intact
        self.assertIn("listen unix:/run/kaskad/nginx-front.sock proxy_protocol;", both)
        self.assertIn("listen unix:/run/kaskad/nginx-front-h2c.sock http2 proxy_protocol;", both)
        self.assertEqual(both.count("return 301 https://vpn.example.com$request_uri;"), 4)
        self.assertIn("location ^~ /%s/" % secret, both)

        direct_443 = nginx.render(DOMAIN, secret, ipv6=True, version="1.24.0",
                                  www_redirect=False, secondary_domain="alt.example.org")
        self.assertEqual(direct_443.count("server_name alt.example.org;"), 2)
        self.assertEqual(direct_443.count("return 301 https://vpn.example.com$request_uri;"), 2)

    def test_ops_www_and_secondary_live_rewrite_refresh_and_rollback_on_nginx_error(self):
        secret = "app-" + "S" * 86
        pconf.set_proxy(True, path=secret, domain=DOMAIN)
        with state.locked():
            st = state.load()
            model.site(st).update(domain=DOMAIN, mode="site", cert="letsencrypt")
            state.save(st)
        pkgs_p = paths.P("/etc/kaskad/site/pkgs")
        util.ensure_dir(os.path.dirname(pkgs_p), 0o700)
        util.atomic_write(pkgs_p, "nginx\n", 0o600)
        nginx.write(self.r, DOMAIN, secret)

        res = ops.set_www_redirect(self.r, True)
        self.assertTrue(res["www_redirect"])
        self.assertEqual(res["www_domain"], "www." + DOMAIN)
        self.assertIn("www." + DOMAIN, util.read_text(nginx.vhost_path()))

        res2 = ops.set_secondary_domain(self.r, "mirror.example.net")
        self.assertEqual(res2["secondary_domain"], "mirror.example.net")
        self.assertIn("mirror.example.net", util.read_text(nginx.vhost_path()))
        # vhost_refresh check sees the file is current with www_redirect + secondary_domain
        self.assertTrue(ops.vhost_refresh(self.r, check=True)["current"])

        # If nginx -t rejects a rewrite, state rolls back cleanly
        self.nginx_test_rc = 1
        with self.assertRaises(ops.Refusal):
            ops.set_www_redirect(self.r, False)
        self.assertTrue(model.peek(state.load())["www_redirect"])

    def test_acme_extra_domains_support(self):
        argv = acme.issue_argv("vpn.example.com", "ops@example.com", False, False,
                               webroot="/var/www/kaskad-acme",
                               extra_domains=["www.vpn.example.com", "alt.example.org"])
        self.assertEqual(argv[argv.index("-d"):argv.index("--expand")],
                         ["-d", "vpn.example.com", "-d", "www.vpn.example.com", "-d", "alt.example.org"])
        self.assertIn("--expand", argv)

    def test_s2_ops_issue_and_renewal_pass_extra_domains_and_flag_cert_needs_reissue(self):
        secret = "app-" + "R" * 86
        pconf.set_proxy(True, path=secret, domain=DOMAIN)
        ren_p = model.renewal_conf(DOMAIN)
        util.ensure_dir(os.path.dirname(ren_p), 0o755)
        util.atomic_write(ren_p, "[renewalparams]\nauthenticator = webroot\n", 0o644)
        with state.locked():
            st = state.load()
            model.site(st).update(
                domain=DOMAIN,
                mode="site",
                cert="letsencrypt",
                acme_email="ops@example.com",
                dns={"state": "ok", "ready": True, "own": ["203.0.113.5"], "a": ["203.0.113.5"],
                     "aaaa": [], "cloudflare": False},
            )
            state.save(st)
        pkgs_p = paths.P("/etc/kaskad/site/pkgs")
        util.ensure_dir(os.path.dirname(pkgs_p), 0o700)
        util.atomic_write(pkgs_p, "nginx\n", 0o600)
        nginx.write(self.r, DOMAIN, secret)

        apex_only_cert = {
            "names": [DOMAIN],
            "staging": False,
            "not_after": "2027-06-01T00:00:00Z",
            "sha256": "11" * 32,
        }
        expanded_cert = {
            "names": [DOMAIN, "www." + DOMAIN, "alt.example.org"],
            "staging": False,
            "not_after": "2027-06-01T00:00:00Z",
            "sha256": "22" * 32,
        }
        cur_cert = [apex_only_cert]
        seen_argv = []

        def fake_run_certbot(runner, argv):
            seen_argv.append(list(argv))
            cur_cert[0] = expanded_cert
            return mock.Mock(ok=True, out="ok", err=""), "ok"

        with mock.patch.object(ops, "_live", side_effect=lambda d: cur_cert[0] if d == DOMAIN else None), \
                mock.patch.object(ops.certinfo, "expired", return_value=False), \
                mock.patch.object(ops.certinfo, "days_left", return_value=75), \
                mock.patch.object(ops.certinfo, "covers", side_effect=lambda info, name: name in info["names"]), \
                mock.patch.object(ops.certinfo, "doc", side_effect=lambda info, kind: {"kind": kind, "names": info["names"]}), \
                mock.patch.object(ops, "port80", return_value={"free": True, "who": None, "conflicts": []}), \
                mock.patch.object(ops.dns, "check", return_value={"state": "ok", "ready": True, "own": ["203.0.113.5"],
                                                                  "a": ["203.0.113.5"], "aaaa": [], "cloudflare": False,
                                                                  "advice": ""}), \
                mock.patch.object(acme, "ensure_certbot", return_value=None), \
                mock.patch.object(acme, "run_certbot", side_effect=fake_run_certbot), \
                mock.patch.object(ops, "_finish", return_value=[]):
            r_www = ops.set_www_redirect(self.r, True)
            self.assertTrue(r_www["cert_needs_reissue"])
            r_sec = ops.set_secondary_domain(self.r, "alt.example.org")
            self.assertTrue(r_sec["cert_needs_reissue"])
            ren_txt = util.read_text(ren_p)
            self.assertIn("www.%s = %s" % (DOMAIN, nginx.acme_root()), ren_txt)
            self.assertIn("alt.example.org = %s" % nginx.acme_root(), ren_txt)

            # Because apex_only_cert does NOT cover www.vpn.example.com or alt.example.org, ops.issue re-issues with --expand!
            issued = ops.issue(self.r)
            self.assertTrue(issued["issued"])
            self.assertEqual(len(seen_argv), 1)
            self.assertEqual(
                seen_argv[0][seen_argv[0].index("-d"):seen_argv[0].index("--expand") + 1],
                ["-d", DOMAIN, "-d", "www." + DOMAIN, "-d", "alt.example.org", "--expand"],
            )
            self.assertFalse(ops.status(self.r)["cert_needs_reissue"])


# ── 2. Safe Staging Fetcher Security Tests ─────────────────────────────────

class SafeStagingSecurityTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.tmp.name})
        p.start()
        self.addCleanup(p.stop)

    def test_url_and_ssrf_validation(self):
        ok = github_src.parse_github_url("https://github.com/zerno/coffee")
        self.assertEqual((ok["owner"], ok["repo"], ok["commit_sha"]), ("zerno", "coffee", ""))
        pinned = github_src.parse_github_url("https://codeload.github.com/zerno/coffee/tar.gz/" + SHA_A)
        self.assertEqual(pinned["commit_sha"], SHA_A)

        bad_urls = [
            "http://github.com/zerno/coffee",
            "https://evil.example.com/zerno/coffee",
            "https://127.0.0.1/zerno/coffee",
            "https://169.254.169.254/latest/meta-data",
            "https://user:pass@github.com/zerno/coffee",
            "https://github.com:8443/zerno/coffee",
            "https://github.com/zerno/coffee?foo=1",
            "https://github.com/zerno/../etc",
            "https://github.com/zerno/coffee/archive/refs/heads/main.zip",
            "https://codeload.github.com/zerno/coffee/tar.gz/main",
        ]
        for u in bad_urls:
            with self.assertRaises(KaskadError, msg=u) as ctx:
                github_src.parse_github_url(u)
            self.assertEqual(ctx.exception.code, USAGE)

        # Shorthand github.com/owner/repo and owner/repo accepted (S5)
        sh1 = github_src.parse_github_url("github.com/zerno/coffee")
        sh2 = github_src.parse_github_url("zerno/coffee")
        self.assertEqual((sh1["owner"], sh1["repo"]), ("zerno", "coffee"))
        self.assertEqual((sh2["owner"], sh2["repo"]), ("zerno", "coffee"))

        # S3: CGNAT 100.64.0.0/10 (including 100.100.100.200) and NAT64 64:ff9b::/96, 64:ff9b:1::/48 are rejected!
        for cgnat_ip in ("100.100.100.200", "100.64.0.1", "100.127.255.254", "64:ff9b::8.8.8.8", "64:ff9b:1::1"):
            self.assertFalse(H._public(cgnat_ip), cgnat_ip)
        self.assertTrue(H._public("93.184.216.34"))

        # DNS resolving github.com to loopback / link-local / private / CGNAT / IPv6-mapped loopback -> SSRF blocked!
        for bad_ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "100.100.100.200", "::1", "::ffff:127.0.0.1"):
            fake_addr = [(socket.AF_INET if ":" not in bad_ip else socket.AF_INET6, socket.SOCK_STREAM, 6, "", (bad_ip, 0))]
            with mock.patch.object(H, "_resolve", return_value=fake_addr):
                with self.assertRaises(KaskadError, msg=bad_ip) as ctx:
                    github_src.check_ssrf("https://github.com/zerno/coffee")
                self.assertEqual(ctx.exception.data["reason"], "ssrf_blocked")

        # Z1: Socket-level IP pinning prevents DNS-rebinding TOCTOU (93.184.216.34 on check #1 -> 127.0.0.1 on call #2)
        dns_calls = []

        def rebinding_resolver(host, *args, **kwargs):
            dns_calls.append(host)
            ip = "93.184.216.34" if len(dns_calls) == 1 else "127.0.0.1"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

        connected_targets = []

        class DummySslSock(object):
            def makefile(self, *a, **kw):
                return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")

            def close(self):
                pass

        class DummySslCtx(object):
            def wrap_socket(self, sock, server_hostname=None):
                connected_targets.append(("tls_sni", server_hostname))
                return DummySslSock()

        def fake_tcp_connect(addr, timeout=None, source_address=None):
            connected_targets.append(("tcp", addr))
            return mock.Mock()

        with mock.patch.object(H, "_resolve", side_effect=rebinding_resolver), \
                mock.patch.object(github_src, "_create_tcp_socket", side_effect=fake_tcp_connect):
            host_checked, pinned_ip = github_src.resolve_and_check_ssrf(
                "https://codeload.github.com/zerno/coffee/tar.gz/" + SHA_A
            )
            self.assertEqual((host_checked, pinned_ip), ("codeload.github.com", "93.184.216.34"))
            conn = github_src.PinnedHTTPSConnection(
                "codeload.github.com", pinned_ip=pinned_ip, timeout=5, context=DummySslCtx()
            )
            conn.connect()
            # DNS was queried ONCE; socket connected strictly to 93.184.216.34:443 with SNI codeload.github.com (never 127.0.0.1!)
            self.assertEqual(len(dns_calls), 1)
            self.assertEqual(connected_targets, [("tcp", ("93.184.216.34", 443)), ("tls_sni", "codeload.github.com")])

        # Redirect handler blocks redirect to non-GitHub host
        redir = github_src._SafeGitHubRedirect()
        with self.assertRaises(KaskadError):
            redir.redirect_request(None, None, 302, "Found", {}, "https://evil.example.com/payload.tar.gz")

    def test_zip_slip_absolute_path_symlink_and_special_rejection(self):
        out = os.path.join(self.tmp.name, "extract-test")
        for bad_path in ("../etc/passwd", "sub/../../escape.html", "..\\windows\\win.ini", "/etc/shadow", "C:\\x.html"):
            raw = make_zip_bytes({bad_path: "pwned"})
            with self.assertRaises(KaskadError, msg=bad_path) as ctx:
                github_src.extract_zip_bytes(raw, out)
            self.assertEqual(ctx.exception.data["reason"], "unsafe_archive")

        sym_zip = make_zip_bytes({"index.html": CLEAN_INDEX_HTML}, symlinks=[("leak.txt", "/etc/passwd")])
        with self.assertRaises(KaskadError) as ctx:
            github_src.extract_zip_bytes(sym_zip, out)
        self.assertEqual(ctx.exception.data["detail"], "symlink")

        fifo_zip = make_zip_bytes({"index.html": CLEAN_INDEX_HTML}, specials=[("pipe", stat.S_IFIFO | 0o600)])
        with self.assertRaises(KaskadError) as ctx:
            github_src.extract_zip_bytes(fifo_zip, out)
        self.assertEqual(ctx.exception.data["detail"], "special_file")

    def test_tar_traversal_symlink_hardlink_and_fifo_rejection(self):
        out = os.path.join(self.tmp.name, "tar-test")
        for raw, expect_detail in (
            (make_tar_gz_bytes({"../escape.html": "bad"}), "path_traversal"),
            (make_tar_gz_bytes({"/abs/escape.html": "bad"}), "absolute_path"),
            (make_tar_gz_bytes({"index.html": "ok"}, symlinks=[("sym", "/etc/passwd")]), "symlink"),
            (make_tar_gz_bytes({"index.html": "ok"}, hardlinks=[("hard", "index.html")]), "symlink"),
            (make_tar_gz_bytes({"index.html": "ok"}, fifos=["myfifo"]), "special_file"),
        ):
            with self.assertRaises(KaskadError) as ctx:
                github_src.extract_tar_bytes(raw, out)
            self.assertEqual(ctx.exception.data["detail"], expect_detail)

    def test_archive_size_extracted_size_and_file_count_limits(self):
        out = os.path.join(self.tmp.name, "limits-test")
        # > 400 files rejected
        many = make_zip_bytes(dict(("f%d.html" % i, "hi") for i in range(github_src.MAX_EXTRACTED_FILES + 2)))
        with self.assertRaises(KaskadError) as ctx:
            github_src.extract_zip_bytes(many, out)
        self.assertEqual(ctx.exception.data["reason"], "too_many_files")

        # Extracted size limit enforced
        small_zip = make_zip_bytes({"index.html": "A" * 4096})
        with mock.patch.object(github_src, "MAX_EXTRACTED_BYTES", 2048):
            with self.assertRaises(KaskadError) as ctx:
                github_src.extract_zip_bytes(small_zip, out)
            self.assertEqual(ctx.exception.data["reason"], "too_big")

        # Compressed archive size limit enforced during download
        big_resp = FakeHttpResp(b"X" * 4096, headers={"Content-Length": str(github_src.MAX_ARCHIVE_BYTES + 1)})
        with mock.patch.object(github_src, "_open_archive", return_value=big_resp):
            with self.assertRaises(KaskadError) as ctx:
                github_src.download_pinned_archive("zerno", "coffee", SHA_A)
            self.assertEqual(ctx.exception.data["reason"], "too_big")

    def test_staging_permissions_0700_and_well_known_stripping(self):
        raw = make_zip_bytes({
            "index.html": CLEAN_INDEX_HTML,
            "css/style.css": CLEAN_STYLE_CSS,
            "img/beans.webp": b"RIFFxxxxWEBP",
            ".well-known/acme-challenge/forged": "spoof",
        })
        meta = github_src.stage_zip(raw, filename="coffee.zip")
        self.assertTrue(meta["scan"]["ok"])
        sdir = github_src.staging_dir()
        self.assertEqual(stat.S_IMODE(os.stat(sdir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(github_src.staging_site_dir(), "index.html")).st_mode), 0o600)
        self.assertFalse(os.path.exists(os.path.join(github_src.staging_site_dir(), ".well-known")))


# ── 3. [q37] 3-Layer Anti-Tampering Scanner Tests ──────────────────────────

class ThreeLayerScannerTest(unittest.TestCase):

    def _scan_files(self, files):
        with tempfile.TemporaryDirectory() as td:
            for rel, content in files.items():
                p = os.path.join(td, *rel.split("/"))
                os.makedirs(os.path.dirname(p), exist_ok=True)
                mode = "wb" if isinstance(content, (bytes, bytearray)) else "w"
                with open(p, mode, **({} if mode == "wb" else {"encoding": "utf-8"})) as f:
                    f.write(content)
            return scanner.scan_tree(td)

    def test_clean_static_template_passes_all_layers(self):
        rep = self._scan_files({
            "index.html": CLEAN_INDEX_HTML,
            "css/style.css": CLEAN_STYLE_CSS,
            "img/beans.webp": b"RIFF0000WEBP",
        })
        self.assertTrue(rep["ok"])
        self.assertFalse(rep["blocked"])
        for k in ("code_xss", "ads_trackers", "stopwords", "site_ops_check"):
            self.assertTrue(rep["layers"][k]["ok"], k)

    def test_layer1_detects_xss_eval_external_scripts_meta_refresh_svg_and_php(self):
        cases = [
            ({"index.html": "<html><body><script>eval('1')</script></body></html>"}, "eval_or_function"),
            ({"index.html": "<html><body><script>new Function('return 1')()</script></body></html>"}, "eval_or_function"),
            ({"index.html": "<html><body onclick=\"steal()\">Hi</body></html>"}, "inline_event_handler"),
            ({"index.html": "<html><body><a href=\"javascript:alert(1)\">x</a></body></html>"}, "javascript_uri"),
            ({"index.html": "<html><head><script src=\"https://cdn.evil.test/x.js\"></script></head><body>Hi</body></html>"},
             "external_script"),
            ({"index.html": "<html><head><meta http-equiv=\"refresh\" content=\"0;url=https://evil.test\"></head><body>Hi</body></html>"},
             "external_meta_refresh"),
            ({"index.html": CLEAN_INDEX_HTML, "img/logo.svg": "<svg><script>alert(1)</script></svg>"}, "svg_script"),
            ({"index.html": CLEAN_INDEX_HTML, "js/app.js": "var _0x4a2f=['abc']; atob('YWJj');"}, "obfuscated_payload"),
            ({"index.html": CLEAN_INDEX_HTML, "backdoor.php": "<?php system($_GET['c']); ?>"}, "server_script"),
        ]
        for files, expected_rule in cases:
            rep = self._scan_files(files)
            self.assertFalse(rep["ok"], expected_rule)
            self.assertFalse(rep["layers"]["code_xss"]["ok"], expected_rule)
            rules = [f["rule"] for f in rep["layers"]["code_xss"]["findings"]]
            self.assertIn(expected_rule, rules)

    def test_layer2_detects_trackers_miners_external_iframes_forms_and_referer_leaks(self):
        cases = [
            ({"index.html": "<html><body>https://www.googletagmanager.com/gtm.js</body></html>"}, "ad_or_tracker_network"),
            ({"index.html": "<html><body>https://mc.yandex.ru/metrika/tag.js</body></html>"}, "ad_or_tracker_network"),
            ({"index.html": CLEAN_INDEX_HTML, "js/m.js": "const pool = 'stratum+tcp://pool.test:3333';"}, "crypto_miner"),
            ({"index.html": "<html><body><iframe src=\"https://ads.example.org/frame\"></iframe></body></html>"},
             "external_iframe"),
            ({"index.html": "<html><body><form action=\"https://collect.example.org/post\"></form></body></html>"},
             "external_form_action"),
            ({"index.html": "<html><body><img src=\"https://pixel.example.org/p.png\"></body></html>"},
             "referer_leak_asset"),
            ({"index.html": CLEAN_INDEX_HTML, "css/ext.css": "body { background: url(https://track.example.org/bg.jpg); }"},
             "referer_leak_css"),
        ]
        for files, expected_rule in cases:
            rep = self._scan_files(files)
            self.assertFalse(rep["ok"], expected_rule)
            self.assertFalse(rep["layers"]["ads_trackers"]["ok"], expected_rule)
            rules = [f["rule"] for f in rep["layers"]["ads_trackers"]["findings"]]
            self.assertIn(expected_rule, rules)

    def test_layer3_detects_ru_and_en_stopwords(self):
        cases = [
            ("<html><body><h1>Fast VLESS Reality VPN proxy</h1></body></html>", "vpn_proxy"),
            ("<html><body><p>Быстрый обход блокировок РКН и купить впн</p></body></html>", "vpn_proxy_ru"),  # i18n: skip
            ("<html><body><p>Play 1xBet online casino slots &amp; roulette</p></body></html>", "casino_betting"),
            ("<html><body><p>Лучшее онлайн казино и ставки на спорт</p></body></html>", "casino_betting_ru"),  # i18n: skip
            ("<html><body><p>Join our election rally and political campaign</p></body></html>", "politics_en"),
            ("<html><body><p>Срочная петиция и митинг оппозиции</p></body></html>", "politics"),  # i18n: skip
            ("<html><body><p>Claim your crypto airdrop — enter seed phrase</p></body></html>", "scam_fundraising"),
            ("<html><body><p>Срочный сбор средств и сид-фраза кошелька</p></body></html>", "scam_fundraising_ru"),  # i18n: skip
        ]
        for html_text, expected_group in cases:
            rep = self._scan_files({"index.html": html_text})
            self.assertFalse(rep["ok"], expected_group)
            self.assertFalse(rep["layers"]["stopwords"]["ok"], expected_group)
            rules = [f["rule"] for f in rep["layers"]["stopwords"]["findings"]]
            self.assertIn(expected_group, rules)


# ── 4. Panel API, Preview CSP, Commit-Pin Gate, Rollback & Tamper Check ────

class PanelSiteGuardApiTest(PanelCase):

    def setUp(self):
        super().setUp()
        self.cat_items = [
            {
                "id": "gh_coffee_alive",
                "name": "Zerno Coffee Roastery",
                "source": "github",
                "license": "MIT",
                "description": "Specialty coffee roastery template",
                "repo_url": "https://github.com/zerno/coffee",
                "sparse_path": "",
                "preview_url": "https://example.org/zerno/",
            },
            {
                "id": "gh_dead_404",
                "name": "Deleted Theme 404",
                "source": "github",
                "license": "MIT",
                "description": "Removed by author",
                "repo_url": "https://github.com/dead/gone404",
                "sparse_path": "",
                "preview_url": "https://example.org/dead/",
            },
            {
                "id": "gh_timeout_net",
                "name": "Unreachable Repo",
                "source": "github",
                "license": "MIT",
                "description": "Timed out",
                "repo_url": "https://github.com/slow/timeout",
                "sparse_path": "",
                "preview_url": "https://example.org/slow/",
            },
            {
                "id": "gh_clay_drift",
                "name": "Atelie Clay Studio",
                "source": "github",
                "license": "MIT",
                "description": "Ceramics workshop",
                "repo_url": "https://github.com/atelie/clay",
                "sparse_path": "",
                "preview_url": "https://example.org/clay/",
            },
        ]
        raw_cat = json.dumps({"categories": [
            {"id": "business", "name": "Business", "icon": "x", "templates": self.cat_items}
        ]}, ensure_ascii=False).encode("utf-8")
        p = mock.patch.object(T, "CATALOG_SHA256", hashlib.sha256(raw_cat).hexdigest())
        p.start()
        self.addCleanup(p.stop)
        util.ensure_dir(os.path.dirname(T.catalog_path()), 0o755)
        with open(T.catalog_path(), "wb") as f:
            f.write(raw_cat)
        T.build_index()

        self.live_map = {
            "https://github.com/zerno/coffee": ("alive", SHA_A, "main"),
            "https://github.com/dead/gone404": ("gone", "", ""),
            "https://github.com/slow/timeout": ("unreachable", "", ""),
            "https://github.com/atelie/clay": ("alive", SHA_A, "main"),
        }
        p_probe = mock.patch.object(
            H, "_probe_one_commit_raw",
            side_effect=lambda runner, url, branch=None, timeout=2.5: self.live_map.get(url, ("gone", "", "")),
        )
        p_probe.start()
        self.addCleanup(p_probe.stop)

    def test_realtime_liveness_hides_dead_and_unreachable_and_enforces_409_commit_drift_gate(self):
        # 1) Default GET /api/site/templates (without explicit ?live=1) runs live filter & hides 404 + unreachable repos!
        first = self.ok("GET", "/api/site/templates?category=business")
        ids = [it["id"] for it in first["items"]]
        self.assertEqual(ids, ["gh_coffee_alive", "gh_clay_drift"])
        self.assertEqual((first["checked_count"], first["live_count"], first["hidden_count"]), (4, 2, 2))
        self.assertFalse(first["items"][1]["commit_changed"])
        self.assertEqual(first["items"][1]["verified_sha"], SHA_A)

        # 2) Within 300s TTL cache, upstream change is cached unless force=1 or TTL advances
        self.live_map["https://github.com/atelie/clay"] = ("alive", SHA_B, "main")
        cached_res = self.ok("GET", "/api/site/templates?category=business&live=1")
        self.assertFalse(cached_res["items"][1]["commit_changed"])

        # Advance clock past 300s TTL -> drift detected!
        now_t = H._clock() + H.LIVE_TTL + 5
        with mock.patch.object(H, "_clock", return_value=now_t):
            drifted = self.ok("GET", "/api/site/templates?category=business&live=1")
            clay = next(it for it in drifted["items"] if it["id"] == "gh_clay_drift")
            self.assertTrue(clay["commit_changed"])
            self.assertEqual((clay["verified_sha"], clay["live_sha"]), (SHA_A, SHA_B))

            # 3) Direct install of drifted template is BLOCKED with 409 preview_required!
            refused = self.err(409, "POST", "/api/site/template", {"id": "gh_clay_drift"})
            self.assertEqual(refused["reason"], "preview_required")
            self.assertEqual((refused["verified_sha"], refused["live_sha"]), (SHA_A, SHA_B))

            # 4) Stage the exact new commit SHA_B in sandbox, verify scanner & preview, then confirm SHA_B -> 200 OK!
            tar_bytes = make_tar_gz_bytes({
                "clay-" + SHA_B + "/index.html": CLEAN_INDEX_HTML.replace("Zerno", "Atelie Clay"),
                "clay-" + SHA_B + "/css/style.css": CLEAN_STYLE_CSS,
                "clay-" + SHA_B + "/img/beans.webp": b"RIFF0000WEBP",
            })
            with mock.patch.object(github_src, "download_pinned_archive", return_value=tar_bytes) as dl:
                staged = self.ok("POST", "/api/site/staging/github", {
                    "url": "https://github.com/atelie/clay",
                    "commit_sha": SHA_B,
                    "template_id": "gh_clay_drift",
                })
                dl.assert_called_once_with("atelie", "clay", SHA_B, kind="tar.gz")
            self.assertEqual(staged["staging"]["commit_sha"], SHA_B)
            self.assertTrue(staged["staging"]["scan"]["ok"])

            # Wrong confirm_sha is still blocked with 409 preview_required!
            wrong = self.err(409, "POST", "/api/site/staging/apply", {"confirm_sha": SHA_A})
            self.assertEqual(wrong["reason"], "preview_required")

            # Exact confirm_sha == staged_sha promotes atomically and updates verified_sha pin!
            applied = self.ok("POST", "/api/site/staging/apply", {"confirm_sha": SHA_B})
            self.assertEqual((applied["id"], applied["commit_sha"]), ("gh_clay_drift", SHA_B))
            self.assertEqual(github_src.get_template_pin("gh_clay_drift"), SHA_B)

    def test_preview_route_requires_admin_auth_enforces_sandbox_csp_and_blocks_traversal(self):
        zip_bytes = make_zip_bytes({
            "index.html": CLEAN_INDEX_HTML,
            "css/style.css": CLEAN_STYLE_CSS,
            "img/beans.webp": b"RIFF0000WEBP",
        })
        staged = self.ok("POST", "/api/site/staging/zip?name=roastery.zip", raw_body=zip_bytes,
                         headers={"Content-Type": "application/zip"})
        self.assertTrue(staged["staging"]["scan"]["ok"])
        ptok = staged["staging"]["ptok"]
        self.assertTrue(ptok)

        # Unauthenticated request WITHOUT capability token (outside tunnel, no admin session cookie) -> 401!
        unauth = self.call("GET", "/api/site/staging/preview/index.html", tunnel=False)
        self.assertEqual(unauth.status, 401)
        unauth_css = self.call("GET", "/api/site/staging/preview/css/style.css", tunnel=False)
        self.assertEqual(unauth_css.status, 401)

        # S4: Capability-token preview route works inside <iframe sandbox=""> (no Cookie, Origin: null, cross-site)
        iframe_headers = {"Origin": "null", "Sec-Fetch-Site": "cross-site"}
        cap_html = self.call("GET", "/api/site/staging/preview/%s/index.html" % ptok,
                             headers=iframe_headers, tunnel=False)
        self.assertEqual(cap_html.status, 200)
        self.assertIn("Zerno Coffee Roasters", cap_html.text)
        self.assertEqual(cap_html.headers.get("content-security-policy"), github_src.PREVIEW_CSP)
        self.assertEqual(cap_html.headers.get("cross-origin-resource-policy"), "cross-origin")
        self.assertEqual(cap_html.headers.get("cache-control"), "no-store")
        self.assertEqual(cap_html.headers.get("referrer-policy"), "no-referrer")

        cap_css = self.call("GET", "/api/site/staging/preview/%s/css/style.css" % ptok,
                            headers=iframe_headers, tunnel=False)
        self.assertEqual(cap_css.status, 200)
        self.assertIn("text/css", cap_css.headers.get("content-type", ""))
        self.assertEqual(cap_css.headers.get("cross-origin-resource-policy"), "cross-origin")

        cap_img = self.call("GET", "/api/site/staging/preview/%s/img/beans.webp" % ptok,
                            headers=iframe_headers, tunnel=False)
        self.assertEqual(cap_img.status, 200)
        self.assertEqual(cap_img.headers.get("cross-origin-resource-policy"), "cross-origin")

        # Tampered or expired ptok returns 404 without leaking staging existence
        bad_tok = ptok[:-2] + ("AA" if ptok[-2:] != "AA" else "BB")
        self.assertEqual(
            self.call("GET", "/api/site/staging/preview/%s/css/style.css" % bad_tok,
                      headers=iframe_headers, tunnel=False).status,
            404,
        )
        expired_clock = github_src._clock() + github_src.PREVIEW_TOKEN_TTL + 5
        with mock.patch.object(github_src, "_clock", return_value=expired_clock):
            self.assertEqual(
                self.call("GET", "/api/site/staging/preview/%s/css/style.css" % ptok,
                          headers=iframe_headers, tunnel=False).status,
                404,
            )

        # Authenticated request -> 200 with strict sandbox CSP + CORP: cross-origin + SAMEORIGIN + no-store
        prev = self.call("GET", "/api/site/staging/preview/index.html")
        self.assertEqual(prev.status, 200)
        self.assertIn("Zerno Coffee Roasters", prev.text)
        self.assertEqual(prev.headers.get("content-security-policy"), github_src.PREVIEW_CSP)
        self.assertEqual(prev.headers.get("cross-origin-resource-policy"), "cross-origin")
        self.assertEqual(prev.headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertEqual(prev.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(prev.headers.get("cache-control"), "no-store")

        css_resp = self.call("GET", "/api/site/staging/preview/css/style.css")
        self.assertEqual(css_resp.status, 200)
        self.assertIn("text/css", css_resp.headers.get("content-type", ""))

        # Traversal and dotfile reads are rejected
        for bad_rel in ("../meta.json", ".hidden", "css/../../meta.json"):
            r = self.call("GET", "/api/site/staging/preview/" + bad_rel)
            self.assertIn(r.status, (400, 404), bad_rel)

        # Injecting a symlink inside staging_site_dir is rejected by read_staged_file
        os.symlink("/etc/hosts", os.path.join(github_src.staging_site_dir(), "hosts.html"))
        sym_resp = self.call("GET", "/api/site/staging/preview/hosts.html")
        self.assertEqual(sym_resp.status, 404)

    def test_dirty_archive_is_staged_for_report_but_blocked_on_apply(self):
        dirty_zip = make_zip_bytes({
            "index.html": "<html><body><h1>Buy VLESS VPN</h1><script>eval('x')</script></body></html>",
        })
        staged = self.ok("POST", "/api/site/staging/zip?name=dirty.zip", raw_body=dirty_zip,
                         headers={"Content-Type": "application/zip"})
        self.assertFalse(staged["staging"]["scan"]["ok"])
        self.assertTrue(staged["staging"]["scan"]["blocked"])
        sha = staged["staging"]["commit_sha"]

        blocked = self.err(409, "POST", "/api/site/staging/apply", {"confirm_sha": sha})
        self.assertEqual(blocked["reason"], "scan_blocked")

    def test_clone_changed_after_probe_refuses_before_first_publication(self):
        tid = "gh_coffee_alive"
        os.makedirs(paths.site_root(), 0o755, exist_ok=True)
        page = os.path.join(paths.site_root(), "index.html")
        util.atomic_write(page, b"original", 0o644)
        for known_pin in (False, True):
            if known_pin:
                github_src.set_template_pin(tid, SHA_A)
            with self.subTest(known_pin=known_pin), mock.patch.object(T, "ensure_git"), \
                    mock.patch.object(T, "download", return_value=("unused", SHA_B)), \
                    mock.patch.object(T, "_put") as swap:
                error = self.err(409, "POST", "/api/site/template", {"id": tid})
                self.assertEqual(error["reason"], "preview_required")
                self.assertEqual((error["verified_sha"], error["live_sha"]), (SHA_A, SHA_B))
                swap.assert_not_called()
                self.assertEqual(util.read_text(page), "original")
                self.assertEqual(github_src.get_template_pin(tid), SHA_A if known_pin else None)

    def test_s3_unpinned_catalog_install_runs_3layer_scanner_seeds_pin_and_blocks_compromised_repo(self):
        # Clear pins.json so gh_coffee_alive has NO prior verified_sha entry!
        if os.path.exists(github_src.pins_path()):
            os.unlink(github_src.pins_path())
        self.assertIsNone(github_src.get_template_pin("gh_coffee_alive"))

        # Put an existing clean page in /var/www/kaskad-site to verify compromised template never overwrites it
        os.makedirs(paths.site_root(), 0o755, exist_ok=True)
        util.atomic_write(os.path.join(paths.site_root(), "index.html"), CLEAN_INDEX_HTML.encode("utf-8"), 0o644)

        # 1) Compromised upstream catalog repo (stop-word + eval) is caught by scanner.scan_tree inside templates._build!
        def fake_compromised_download(runner, rec, work):
            sdir = os.path.join(work, "site")
            os.makedirs(sdir, 0o700, exist_ok=True)
            with open(os.path.join(sdir, "index.html"), "w", encoding="utf-8") as f:
                f.write("<!doctype html><html><head><title>Casino</title></head><body>"
                        "<p>" + ("Royal Casino bonus slots " * 20) + "</p>"
                        "<script>eval('steal()')</script></body></html>")
            return sdir, SHA_A

        with mock.patch.object(T, "ensure_git", return_value=None), \
                mock.patch.object(T, "download", side_effect=fake_compromised_download):
            refused = self.err(409, "POST", "/api/site/template", {"id": "gh_coffee_alive"})
        self.assertEqual(refused["reason"], "scan_blocked")
        # Compromised commit MUST NOT be recorded as verified_sha, and live site root stays intact!
        self.assertIsNone(github_src.get_template_pin("gh_coffee_alive"))
        self.assertIn("Zerno Coffee Roasters", util.read_text(os.path.join(paths.site_root(), "index.html")))

        # 2) Clean unpinned catalog repo passes 3-layer scanner, installs, and seeds verified_sha = SHA_A in pins.json!
        def fake_clean_download(runner, rec, work):
            sdir = os.path.join(work, "site")
            os.makedirs(os.path.join(sdir, "css"), 0o700, exist_ok=True)
            with open(os.path.join(sdir, "index.html"), "w", encoding="utf-8") as f:
                f.write(CLEAN_INDEX_HTML)
            with open(os.path.join(sdir, "css", "style.css"), "w", encoding="utf-8") as f:
                f.write(CLEAN_STYLE_CSS)
            return sdir, SHA_A

        with mock.patch.object(T, "ensure_git", return_value=None), \
                mock.patch.object(T, "download", side_effect=fake_clean_download):
            ok_install = self.ok("POST", "/api/site/template", {"id": "gh_coffee_alive"})
        self.assertTrue(ok_install["ok"])
        self.assertEqual(github_src.get_template_pin("gh_coffee_alive"), SHA_A)

        # Subsequent upstream drift to SHA_B now triggers 409 preview_required!
        self.live_map["https://github.com/zerno/coffee"] = ("alive", SHA_B, "main")
        future_t = H._clock() + H.LIVE_TTL + 10
        with mock.patch.object(H, "_clock", return_value=future_t):
            drift_err = self.err(409, "POST", "/api/site/template", {"id": "gh_coffee_alive"})
        self.assertEqual(drift_err["reason"], "preview_required")
        self.assertEqual((drift_err["verified_sha"], drift_err["live_sha"]), (SHA_A, SHA_B))

    def test_atomic_promotion_1click_rollback_and_ops_check_tamper_detection(self):
        # Deploy v1 via zip staging
        v1_zip = make_zip_bytes({
            "index.html": CLEAN_INDEX_HTML,
            "css/style.css": CLEAN_STYLE_CSS,
            "img/beans.webp": b"RIFF0000WEBP",
        })
        s1 = self.ok("POST", "/api/site/staging/zip?name=v1.zip", raw_body=v1_zip,
                     headers={"Content-Type": "application/zip"})["staging"]
        p1 = self.ok("POST", "/api/site/staging/apply", {"confirm_sha": s1["commit_sha"]})
        self.assertTrue(p1["ok"])
        # Verify zero extra dotfiles in /var/www/kaskad-site
        self.assertEqual(sorted(os.listdir(paths.site_root())),
                         [".kaskad_template_id", ".kaskad_template_source", "css", "img", "index.html"])

        # Deploy v2 via zip staging -> v1 is backed up to /var/backups/kaskad/site/previous
        v2_html = CLEAN_INDEX_HTML.replace("Weekly", "Daily V2")
        v2_zip = make_zip_bytes({
            "index.html": v2_html,
            "css/style.css": CLEAN_STYLE_CSS,
            "img/beans.webp": b"RIFF0000WEBP",
        })
        s2 = self.ok("POST", "/api/site/staging/zip?name=v2.zip", raw_body=v2_zip,
                     headers={"Content-Type": "application/zip"})["staging"]
        p2 = self.ok("POST", "/api/site/staging/apply", {"confirm_sha": s2["commit_sha"]})
        self.assertTrue(p2["backup"])

        # Configure active site state and verify ops.check reports verified SHA-256 manifest
        secret = "app-" + "P" * 86
        pconf.set_proxy(True, path=secret, domain=DOMAIN)
        with state.locked():
            st = state.load()
            model.site(st).update(
                domain=DOMAIN,
                mode="site",
                cert="letsencrypt",
                dns={"state": "ok", "ready": True, "own": ["203.0.113.5"], "a": ["203.0.113.5"],
                     "aaaa": [], "cloudflare": False},
            )
            state.save(st)
        fake_cert = {"kind": "letsencrypt", "staging": False, "days_left": 75, "not_after": "2027-03-04T00:00:00Z"}
        curl_ok = lambda runner, url, resolve: 301 if url.startswith("http://") else (404 if "/app-xxx" in url else 200)

        with mock.patch.object(ops, "cert_doc", return_value=fake_cert), \
                mock.patch.object(ops, "_curl_code", side_effect=curl_ok):
            chk_ok = ops.check(self.w.runner)
            self.assertTrue(chk_ok["ok"])
            self.assertEqual(chk_ok["verdict"], "ok")
            self.assertEqual(chk_ok["integrity"]["status"], "verified")

            # Tamper with index.html on disk directly -> ops.check & ops.tick catch SHA-256 mismatch!
            idx_file = os.path.join(paths.site_root(), "index.html")
            with open(idx_file, "a", encoding="utf-8") as f:
                f.write("\n<!-- unauthorized tamper -->\n")
            chk_bad = ops.check(self.w.runner)
            self.assertFalse(chk_bad["ok"])
            self.assertTrue(chk_bad["tampered"])
            self.assertEqual(chk_bad["integrity"]["status"], "tampered")
            self.assertEqual(chk_bad["integrity"]["modified"], ["index.html"])

            with mock.patch.object(ops, "dns_refresh", return_value=None):
                tick_res = ops.tick(self.w.runner)
                self.assertTrue(tick_res.get("tampered"))

            # 1-click rollback restores v1 atomically and re-verifies SHA-256 integrity!
            rb = self.ok("POST", "/api/site/rollback")
            self.assertTrue(rb["ok"])
            self.assertIn("Weekly", util.read_text(idx_file))
            self.assertNotIn("Daily V2", util.read_text(idx_file))

            chk_restored = ops.check(self.w.runner)
            self.assertTrue(chk_restored["ok"])
            self.assertEqual(chk_restored["integrity"]["status"], "verified")


# ── 5. Telegram Bot (bot/site.py) & CLI Parity Tests ───────────────────────

class BotAndCliLivenessDriftGateTest(CoverCase):

    def test_bot_hides_dead_and_unreachable_repos_and_blocks_commit_drift_install(self):
        self.make_app()
        # Category "landing" (index 1) has 2 templates: fx/landing1 and fx/landing2
        u1 = "https://github.com/fx/landing1"
        u2 = "https://github.com/fx/landing2"
        tid1 = "gh_landing_01_" + "x" * 90
        tid2 = "gh_landing_02_" + "x" * 90

        # Mark landing1 as 404 (gone) and landing2 as alive at SHA_A
        live_table = {
            u1: ("gone", "", ""),
            u2: ("alive", SHA_A, "main"),
        }
        with mock.patch.object(H, "_probe_one_commit_raw",
                               side_effect=lambda r, url, branch=None, timeout=2.5: live_table.get(url, ("unreachable", "", ""))):
            # Need real _probe_one_commit_raw instead of CoverCase's repo_state patch
            with mock.patch.object(H, "repo_state", H._ORIG_REPO_STATE):
                # Seed SHA_A pin for landing2 so subsequent push of SHA_B triggers commit_changed gate
                github_src.set_template_pin(tid2, SHA_A)
                self.press("sdtc:1:1")
                self.assertTrue(self.app.scheduler.wait_idle(15))
                txt = self.last_text()
                # Dead repo landing1 is flagged removed & non-selectable, and opening its card has NO Install button!
                self.assertIn("шаблон 2", txt)      # i18n: skip
                self.press("sdti:" + T.short_key(tid1))
                self.assertTrue(self.app.scheduler.wait_idle(15))
                self.assertNotIn("sdty:" + T.short_key(tid1), [d for _, d in self.buttons()])

                # Pressing stale sdty: on dead landing1 is refused immediately without running deploy
                with self.fake_site() as dep_dead:
                    self.press("sdty:" + T.short_key(tid1))
                    self.assertEqual(dep_dead.call_count, 0)
                self.assertIn("❌", self.last_text())

                # Upstream pushes new commit SHA_B to landing2 -> bot marks ⚠ Новый коммит & blocks sdty: install!
                live_table[u2] = ("alive", SHA_B, "main")
                now_t = H._clock() + H.LIVE_TTL + 10
                with mock.patch.object(H, "_clock", return_value=now_t):
                    self.press("sdti:" + T.short_key(tid2))
                    card_txt = self.last_text()
                    self.assertIn(SHA_A[:7], card_txt)
                    self.assertIn(SHA_B[:7], card_txt)
                    # Install button MUST NOT be offered on drifted commit!
                    card_btns = [d for _, d in self.buttons()]
                    self.assertNotIn("sdty:" + T.short_key(tid2), card_btns)

                    # Even a stale sdty: callback from chat history is blocked by enforce_template_gate!
                    with self.fake_site() as dep:
                        self.press("sdty:" + T.short_key(tid2))
                        self.assertEqual(dep.call_count, 0)
                        blocked_txt = self.last_text()
                        self.assertIn("⚠️", blocked_txt)
                        self.assertIn(SHA_B[:7], blocked_txt)

    def test_cli_live_templates_and_stage_commands(self):
        u1 = "https://github.com/fx/travel1"
        u2 = "https://github.com/fx/travel2"
        live_table = {u1: ("gone", "", ""), u2: ("alive", SHA_C, "main")}
        with mock.patch.object(H, "repo_state", H._ORIG_REPO_STATE), \
                mock.patch.object(H, "_probe_one_commit_raw",
                                  side_effect=lambda r, url, branch=None, timeout=2.5: live_table.get(url, ("gone", "", ""))):
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                # S3: default `kaskadctl site templates` (also used by MCP `site_templates`) omits `gone` repos without needing `--live`!
                rc = kcli.main(["site", "templates", "--category", "travel", "--json"])
            self.assertEqual(rc, 0)
            doc = json.loads(out.getvalue())
            self.assertEqual(len(doc["items"]), 1)
            self.assertEqual(doc["items"][0]["live_sha"], SHA_C)
            self.assertEqual(doc["hidden_count"], 1)


# ── 6. Frontend (site-guard.js, site-guard-i18n-{ru,en}.js, site-guard.css) ─

class SiteGuardFrontendTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        root = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
        cls.static_dir = os.path.join(root, "lib", "kaskad", "panel", "static")
        cls.js_path = os.path.join(cls.static_dir, "pages", "site-guard.js")
        cls.ru_path = os.path.join(cls.static_dir, "pages", "site-guard-i18n-ru.js")
        cls.en_path = os.path.join(cls.static_dir, "pages", "site-guard-i18n-en.js")
        cls.css_path = os.path.join(cls.static_dir, "site-guard.css")

    def _read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_csp_clean_and_i18n_parity(self):
        js = self._read(self.js_path)
        ru = self._read(self.ru_path)
        en = self._read(self.en_path)
        # Strict CSP (Z3): zero inline style attributes and zero .style. mutations
        self.assertNotIn(".style.", js)
        self.assertNotIn("style.setProperty", js)
        self.assertIsNone(re.search(r'\bstyle\s*:\s*["\']', js))
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("eval(", js)
        # S5: zero forbidden wording ("обход"), zero angle brackets in dictionaries, zero https:// literals in JS/i18n
        self.assertNotIn("обход", ru.lower())   # i18n: skip
        self.assertNotIn("<", ru.split("window.KASKAD_I18N", 1)[1])
        self.assertNotIn("<", en.split("window.KASKAD_I18N", 1)[1])
        self.assertNotIn("https://", js)
        self.assertNotIn("https://", ru)
        self.assertNotIn("https://", en)
        self.assertIn("window.KASKAD_I18N_ADD_EN", en)
        # Zero Cyrillic in English dictionary file
        self.assertIsNone(re.search(r"[\u0400-\u04FF]", en))

    def test_css_responsive_and_layout_contracts(self):
        css = self._read(self.css_path)
        for must in (
            ".w2-sg-root .w2-badge-88",
            ".w2-sg-root .w2-grid2-eq",
            ".w2-sg-root .w2-mono-pill",
            ".w2-sg-root .w2-card-compact",
            ".w2-sg-root .w2-cat-list .gx-list__i",
            "grid-template-columns: 36px minmax(0, 1fr) 118px 156px 192px;",
            ".w2-sg-root .w2-modal-backdrop",
            "position: fixed;",
            "inset: 0;",
            "display: grid;",
            "place-items: center;",
            ".w2-sg-root .w2-preview-frame.is-mobile",
            "@media (max-width: 1023.98px)",
            "@media (max-width: 600px)",
        ):
            self.assertIn(must, css)

    def test_nodejs_pure_helpers_and_dom_controller_mount(self):
        script = r"""
global.window = {};
const registeredParts = {};
window.KaskadPanel = {
  // Exact app.js:5801 contract (B7): requires typeof def.build === "function"!
  part(name, def) {
    if (name && def && typeof def.build === "function") registeredParts[name] = def;
  }
};
global.location = { pathname: "/sec-pref99/index.html" };
require(%s);
require(%s);
const ru = window.KASKAD_I18N_ADD["site-guard"];
const en = window.KASKAD_I18N_ADD_EN["site-guard"];
const ruKeys = Object.keys(ru);
const enKeys = Object.keys(en);

// Minimal DOM stub to mount KaskadSiteGuard and verify zero style mutations & modal/tab rendering
function mkNode(tag) {
  return {
    tagName: String(tag).toUpperCase(),
    className: "",
    hidden: false,
    disabled: false,
    value: "",
    dataset: {},
    attrs: {},
    children: [],
    listeners: {},
    get firstChild() { return this.children[0] || null; },
    appendChild(c) { this.children.push(c); return c; },
    removeChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); return c; },
    setAttribute(k, v) { if (k === "style") throw new Error("CSP_VIOLATION_INLINE_STYLE"); this.attrs[k] = String(v); },
    addEventListener(ev, fn) { this.listeners[ev] = fn; }
  };
}
global.document = {
  documentElement: { lang: "ru" },
  createElement: (t) => mkNode(t),
  createElementNS: (_ns, t) => mkNode(t),
  createTextNode: (s) => ({ nodeType: 3, textContent: String(s) })
};
window.addEventListener = () => {};

require(%s);
const SG = window.KaskadSiteGuard;
const P = SG.pure;

const driftRow = P.describeCatalogRow({
  id: "gh_clay",
  name: "Atelie Clay",
  repo: "https://github.com/atelie/clay",
  verified_sha: %s,
  live_sha: %s,
  commit_changed: true
});
const okRow = P.describeCatalogRow({
  id: "gh_coffee",
  name: "Zerno Coffee",
  repo: "https://github.com/zerno/coffee",
  verified_sha: %s,
  live_sha: %s,
  commit_changed: false
});
const scanRows = P.describeScanRows({
  commit_sha: %s,
  file_count: 14,
  extracted_bytes: 421888,
  formats: ["HTML", "CSS", "WebP"],
  scan: {
    ok: true,
    layers: {
      code_xss: { ok: true, count: 0 },
      ads_trackers: { ok: true, count: 0 },
      stopwords: { ok: true, count: 0 },
      site_ops_check: { ok: true, count: 0 }
    }
  }
});

const mountRoot = mkNode("div");
const partDef = registeredParts["site-guard"];
const ctl = partDef.build(mountRoot, {
  domain: "vpn.example.com",
  mode: "site",
  www_redirect: true,
  cert: { kind: "letsencrypt", not_after: "2027-03-04T00:00:00Z" },
  site: {
    guard: {
      commit_sha: %s,
      backup: true,
      staging: {
        source_kind: "github",
        repo: "zerno/coffee",
        repo_url: "https://github.com/zerno/coffee",
        branch: "main",
        commit_sha: %s,
        file_count: 14,
        extracted_bytes: 421888,
        formats: ["HTML", "CSS", "WebP"],
        scan: {
          ok: true,
          layers: {
            code_xss: { ok: true, count: 0 },
            ads_trackers: { ok: true, count: 0 },
            stopwords: { ok: true, count: 0 },
            site_ops_check: { ok: true, count: 0 }
          }
        }
      }
    }
  }
});

function findById(node, id) {
  if (!node || typeof node !== "object") return null;
  if (node.attrs && node.attrs.id === id) return node;
  for (const c of (node.children || [])) {
    const f = findById(c, id);
    if (f) return f;
  }
  return null;
}

const openBtn = findById(mountRoot, "openPreviewModalBtn");
openBtn.listeners.click();
const modalAfterOpen = findById(mountRoot, "sitePreviewModal");

const fakePtok = "6755f0a1b2_" + "A".repeat(43);
console.log(JSON.stringify({
  partRegistered: Boolean(partDef && typeof partDef.build === "function"),
  rootHasScopedClass: Boolean(mountRoot.firstChild && mountRoot.firstChild.className.indexOf("w2-sg-root") >= 0),
  sameKeyCount: ruKeys.length === enKeys.length,
  missingInEn: ruKeys.filter((k) => !(k in en)),
  missingInRu: enKeys.filter((k) => !(k in ru)),
  driftRow,
  okRow,
  scanBadges: scanRows.map((r) => r.badge),
  previewUrlFallback: P.buildPreviewUrl({ commit_sha: %s }),
  previewUrlTokenized: P.buildPreviewUrl({ commit_sha: %s, ptok: fakePtok }),
  modalOpened: modalAfterOpen && modalAfterOpen.hidden === false,
  tabIdx: findById(mountRoot, "siteSourceTabs").dataset.idx
}));
""" % (
            json.dumps(self.ru_path),
            json.dumps(self.en_path),
            json.dumps(self.js_path),
            json.dumps(SHA_A),
            json.dumps(SHA_B),
            json.dumps(SHA_A),
            json.dumps(SHA_A),
            json.dumps(SHA_A),
            json.dumps(SHA_A),
            json.dumps(SHA_A),
            json.dumps(SHA_A),
            json.dumps(SHA_A),
        )
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
        out = json.loads(proc.stdout)
        self.assertTrue(out["partRegistered"])
        self.assertTrue(out["rootHasScopedClass"])
        self.assertTrue(out["sameKeyCount"])
        self.assertEqual(out["missingInEn"], [])
        self.assertEqual(out["missingInRu"], [])
        self.assertTrue(out["driftRow"]["commitChanged"])
        self.assertEqual(out["driftRow"]["shaLabel"], "9f4c → e39c")
        self.assertFalse(out["okRow"]["commitChanged"])
        self.assertEqual(out["okRow"]["shaLabel"], "9f4c2a1")
        self.assertEqual(len(out["scanBadges"]), 4)
        self.assertEqual(out["previewUrlFallback"], "/sec-pref99/api/site/staging/preview/index.html?sha=9f4c2a100000")
        self.assertEqual(
            out["previewUrlTokenized"],
            "/sec-pref99/api/site/staging/preview/6755f0a1b2_" + ("A" * 43) + "/index.html",
        )
        self.assertTrue(out["modalOpened"])
        self.assertEqual(out["tabIdx"], "1")


if __name__ == "__main__":
    unittest.main()
