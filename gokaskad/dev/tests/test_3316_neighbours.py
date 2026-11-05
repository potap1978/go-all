"""3.3.7.16 (REV-3316-v2 З-2): «nginx соседа» — known projects whose vhost owns 443 (``site.nginx.neighbours``).

Our own vhosts were searched as well: the random panel prefix («app-» + base64url: «-», both cases) or the owner's
domain spelling «x-ui» / «govless» / … made Kaskad its own neighbour — TLS on 443 and the site refused, the vhost
written without ``ssl_reject_handshake``.  Only foreign configurations are searched now (sites-enabled by name and
text, ``nginx -T`` by file and text), and a name counts where a word starts («nginx-ui» is not 3x-ui)."""

import os
from unittest import mock

from kaskad import paths, sysrun, util
from kaskad.site import nginx, ops
from tests.helpers import RootCase
from tests.site import test_port80 as P

# Every name of the list, in the cases base64url can give it.
WORDS = ("x-ui", "X-Ui", "3X-UI", "govless", "GoVLESS", "goamnezia", "goTelegram")


def spelled_prefix(word):
    """A panel prefix of the real shape (``app-`` + 86 base64url characters) holding ``word``."""
    body = ("Qz7_" * 30)[:40] + word
    return "app-" + (body + "k9-L" * 30)[:86]


class NeighboursTest(RootCase):
    def setUp(self):
        super().setUp()
        self.r = sysrun.FakeRunner({"nginx"})
        self.r.on(["nginx", "-T"], lambda argv, input: (0, self.dump(), ""))

    def dump(self):
        """``nginx -T`` as nginx prints it: conf.d/*.conf and sites-enabled/* under their production names."""
        out = []
        for d, conf_only in (("/etc/nginx/conf.d", True), (nginx.SITES_ENABLED, False)):
            try:
                names = sorted(os.listdir(paths.P(d)))
            except OSError:
                continue
            for name in names:
                if conf_only and not name.endswith(".conf"):
                    continue
                text = util.read_text(os.path.join(paths.P(d), name))
                if text is not None:
                    out.append("# configuration file %s/%s:\n%s\n" % (d, name, text))
        return "".join(out)

    def ours(self, prefix, domain="vpn.example.com"):
        """Our site vhost and our ACME vhost, as Kaskad writes them, each with its link in sites-enabled."""
        self.write(nginx.VHOST, nginx.render(domain, prefix, reject_handshake=True, version="1.24.0", ipv6=False))
        self.write(nginx.ACME_VHOST, nginx.render_acme(domain, ipv6=False), 0o644)
        os.makedirs(paths.P(nginx.SITES_ENABLED), exist_ok=True)
        for target, link in ((nginx.vhost_path(), nginx.enabled_path()),
                             (nginx.acme_vhost_path(), nginx.acme_enabled_path())):
            if os.path.lexists(link):
                os.unlink(link)
            os.symlink(target, link)

    def foreign(self, name, text, d=nginx.SITES_ENABLED):
        self.write(d + "/" + name, text, 0o644)

    def test_our_vhosts_spelling_a_name_are_no_neighbour(self):
        for word in WORDS:
            with self.subTest(word=word):
                prefix = spelled_prefix(word)
                self.ours(prefix, domain=word.lower() + ".example.com")
                self.assertIn(word, util.read_text(nginx.vhost_path()))
                self.assertIn(word.lower() + ".example.com", util.read_text(nginx.acme_vhost_path()))
                self.assertIn(word, self.dump())             # nginx -T does print our prefix
                self.assertEqual(nginx.neighbours(None), [])
                self.assertEqual(nginx.neighbours(self.r), [])
                self.assertTrue(nginx.can_reject_handshake(self.r))

    def test_a_real_panel_under_our_marker_is_found(self):
        """REV-3316-v3-xui Х-1: ours are known by the name, not by the marker — our vhost taken as a sample for a real
        3x-ui on 8443 (nothing else sees 8443: ``_foreign_listen`` looks at 443) does not hide it.  Before the fix —
        [] (the marker hid the file whole)."""
        self.ours(spelled_prefix("x-ui"))
        sample = nginx.MARK + "\nserver {\n listen 8443 ssl; root /usr/local/x-ui/web; }\n"
        for name, d in (("x-ui", nginx.SITES_ENABLED), ("kaskad-x-ui", nginx.SITES_ENABLED),
                        ("x-ui.conf", "/etc/nginx/conf.d")):
            with self.subTest(name=name):
                self.foreign(name, sample, d=d)
                try:
                    if d == nginx.SITES_ENABLED:
                        self.assertEqual(nginx.neighbours(None), ["3x-ui"])
                    self.assertEqual(nginx.neighbours(self.r), ["3x-ui"])
                finally:
                    os.unlink(paths.P(d + "/" + name))
        self.foreign("x-ui", nginx.ACME_MARK + "\nserver { listen 80; root /usr/local/x-ui/web; }\n")
        self.assertEqual(nginx.neighbours(None), ["3x-ui"])
        self.assertEqual(nginx.neighbours(self.r), ["3x-ui"])

    def test_a_real_neighbour_is_still_found(self):
        cases = (
            ("3x-ui", "server { listen 443 ssl; server_name panel.example.com; }\n", ["3x-ui"]),
            ("x-ui.conf", "server { listen 443 ssl; }\n", ["3x-ui"]),
            ("panel", "server {\n    listen 443 ssl;\n    location / { root /usr/local/x-ui/web; }\n}\n", ["3x-ui"]),
            ("goamnezia", "server { listen 443 ssl; server_name example.com; }\n", ["goAmnezia"]),
            ("site", "server { listen 443 ssl; root /opt/goVLESS/www; }\n", ["goVLESS"]),
            # REV-3316-v3-xui Х-2: the fork tx-ui — by its name and by its path
            ("tx-ui", "server { listen 443 ssl; location / { proxy_pass http://127.0.0.1:2053; } }\n", ["3x-ui"]),
            ("panel2", "server { listen 443 ssl; root /usr/local/tx-ui/web; }\n", ["3x-ui"]),
        )
        for name, text, want in cases:
            with self.subTest(name=name):
                self.ours(spelled_prefix("govless"))
                self.foreign(name, text)
                try:
                    self.assertEqual(nginx.neighbours(None), want)
                    self.assertEqual(nginx.neighbours(self.r), want)
                    self.assertFalse(nginx.can_reject_handshake(self.r))
                finally:
                    os.unlink(paths.P(nginx.SITES_ENABLED + "/" + name))

    def test_a_neighbour_only_nginx_t_names_is_found_by_its_file(self):
        """conf.d is not read by name: only ``nginx -T`` tells «conf.d/gotelegram.conf»."""
        self.ours(spelled_prefix("x-ui"))
        self.foreign("gotelegram.conf", "server { listen 443 ssl; }\n", d="/etc/nginx/conf.d")
        self.assertEqual(nginx.neighbours(None), [])
        self.assertEqual(nginx.neighbours(self.r), ["goTelegram"])

    def test_a_name_inside_another_word_is_no_neighbour(self):
        """nginx-ui (a panel of its own) is not 3x-ui: its vhost is a foreign site, as any other."""
        self.foreign("nginx-ui", "server { listen 8443 ssl; location / { proxy_pass http://127.0.0.1:9000; } }\n")
        self.assertEqual(nginx.neighbours(None), [])
        self.assertEqual(nginx.neighbours(self.r), [])
        self.assertEqual(nginx.foreign_sites(), ["sites-enabled/nginx-ui"])


class SpelledPrefixSiteTest(P.Port80Case):
    """The node's way with a prefix spelling «x-ui»: the site on, the prefix rotated, the site on again."""

    WORD = "x-Ui"

    def setUp(self):
        from kaskad.panel import conf
        real = conf.new_proxy_path

        def spelled():
            p = real()
            return p[:44] + self.WORD + p[44 + len(self.WORD):]
        p = mock.patch.object(conf, "new_proxy_path", spelled)
        p.start()
        self.addCleanup(p.stop)
        super().setUp()
        self.with_domain(issued="le")

    def test_rotate_keeps_the_handshake_rejection(self):
        self.to_site()
        self.assertIn(self.WORD, util.read_text(nginx.vhost_path()))
        ops.rotate_panel_path(self.w.runner)
        vhost = util.read_text(nginx.vhost_path())
        self.assertIn(self.WORD, vhost)                      # the new prefix spells it too
        self.assertTrue("ssl_reject_handshake on;" in vhost, "the vhost lost ssl_reject_handshake")
        self.assertEqual(nginx.neighbours(self.w.runner), [])

    def test_the_site_on_again_is_not_refused(self):
        self.to_site()
        self.assertIn(self.WORD, util.read_text(nginx.vhost_path()))
        ops.site_checks(ops._load(), self.w.runner, for_vless=False)  # no Refusal «neighbour»
        self.to_site()
        self.assertEqual(self.files(), {"site": True, "acme": False, "default": False, "mark": True})
