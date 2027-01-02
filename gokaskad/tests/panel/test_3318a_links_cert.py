"""3.3.7.18 часть А, п. 2 (R-3318a; стенд T-complaint-sub-2026-11-06 №1): на порту ссылок открытого режима нет годного
сертификата (ни копии сертификата домена, ни Let's Encrypt на IP) — панель отдаёт самоподписанный сертификат узла, и
приложения подписки и браузеры ему не доверяют. Владелец видит это: «Требует внимания» обзора панели, ``panel status``,
``site status``, шапка SSH-меню (``summary``), бот (экран домена). Текст — что не так и что сделать: ``kaskadctl ipcert
issue`` (TCP 80) и, когда сертификат домена лежит на диске, ``kaskadctl site cert-installed`` (ссылки — на домен)."""

import os
from unittest import mock

from kaskad import summary
from kaskad.panel import conf
from kaskad.site import cli as site_cli
from kaskad.site import ops
from tests.site.sitecase import DOMAIN, SiteCase

IP = "192.0.2.10"


def public(on=True, port=58103):
    os.makedirs(os.path.dirname(conf.config_path()), exist_ok=True)
    conf.save({"schema": 1, "public": {"on": on, "port": port, "bind": IP, "host": IP}})


class LinksCertTest(SiteCase):
    def test_self_signed_is_said_with_what_to_do(self):
        public()
        got = conf.links_cert()
        self.assertEqual((got["served"], got["host"], got["port"], got["domain"]), ("node", IP, 58103, ""))
        text = conf.links_cert_warning()
        self.assertIn("https://%s:58103/" % IP, text)
        self.assertIn("приложения подписки и браузеры ему не доверяют", text)
        self.assertIn("kaskadctl ipcert issue", text)
        self.assertIn("TCP 80", text)
        self.assertNotIn("cert-installed", text)                     # no certificate of a domain to take

    def test_the_domain_certificate_on_disk_names_cert_installed(self):
        public()
        ops.set_domain(self.w.runner, "other." + DOMAIN)              # set, no certificate of its own
        self.put_live("le")                                          # DOMAIN's — not of the domain set: not offered
        self.assertNotIn("cert-installed", conf.links_cert_warning())
        ops.set_domain(self.w.runner, DOMAIN, keep_working=False)    # as 3.3.7.17 left it: set, not taken
        text = conf.links_cert_warning()
        self.assertIn("kaskadctl site cert-installed", text)
        self.assertIn("ссылки перейдут на домен", text)
        self.assertIn("подписку нужно добавить заново", text)

    def test_nothing_to_say(self):
        public(on=False)
        self.assertIsNone(conf.links_cert())
        self.assertEqual(conf.links_cert_warning(), "")
        public()
        with mock.patch.object(conf, "ip_cert", return_value=("C", "K")):
            self.assertEqual(conf.links_cert()["served"], "ip")
            self.assertEqual(conf.links_cert_warning(), "")
        with mock.patch.object(conf, "site_cert", return_value=(DOMAIN, "C", "K")):
            self.assertEqual(conf.links_cert()["served"], "domain")
            self.assertEqual(conf.links_cert_warning(), "")
        with mock.patch.object(conf, "pages_domain", return_value=DOMAIN):     # the pages behind nginx on 443
            self.assertIsNone(conf.links_cert())
        with mock.patch.object(conf, "links_cert", side_effect=OSError("boom")):
            self.assertEqual(conf.links_cert_warning(), "")

    def test_every_place_of_the_owner(self):
        public()
        want = conf.links_cert_warning()
        self.assertTrue(want)
        doc = ops.status(self.w.runner)
        self.assertEqual(doc["links_warning"], want)
        from kaskad.bot import site as bot_site
        ctx = mock.Mock()
        ctx.app.my_ip = IP
        self.assertIn(want.split(" — ")[0], bot_site.status_text(doc, ctx))     # no domain: the bot says it too
        ops.set_domain(self.w.runner, DOMAIN)
        self.assertIn("⚠ " + want, site_cli.status_lines(ops.status(self.w.runner)))
        from kaskad.panel import cli as panel_cli
        pdoc = panel_cli.status_doc(self.w.runner)
        self.assertEqual(pdoc["links_warning"], want)
        sdoc = summary.summary()
        self.assertIn(want, [p["detail"] for p in sdoc["problems"] if p["kind"] == "panel_cert"])
        self.assertTrue(any(want in ln for ln in summary.text_lines(sdoc)))
        from kaskad.panel import api
        self.assertIn(want, api._overview_core(False)["warnings"])   # «Требует внимания»: a row of its own
        text = bot_site.status_text(dict(ops.status(self.w.runner), host_is_domain=True), ctx)
        self.assertIn(want.split(" — ")[0], text)
