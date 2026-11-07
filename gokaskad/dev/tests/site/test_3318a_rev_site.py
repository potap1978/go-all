"""REV-3318a (k3/stand/logs/REV-3318a-2026-11-06.md), домен на стороне сайта:

* С3 — ``site tick`` раз в сутки проверяет DNS заново: домен ушёл на другой сервер или за Cloudflare — ключи снова на
  IP, владельцу строка (почему, IP, кому выдать заново); резолверы молчат — прежняя проверка остаётся и стареет;
* С4 — «Убрать домен» и смена домена называют устройства, чьи ключи шли на домен (WireGuard и др.), — «выдать заново»;
* З5 — мастер (шаги «domain» и «cert») берёт сертификат с диска без сайта и TLS у VLESS: их включает своя карточка;
* З6 — сертификат с диска берётся сам, только когда DNS ведёт сюда (не partial, не unknown); ``cert-installed`` вручную
  при таком DNS копию не делает и говорит почему;
* З7 — ``site status``, бот и панель: при ключах на домене нет «адрес — не домен», есть «оставить ключи на IP»."""

import os
import re
from unittest import mock

from kaskad import state
from kaskad.bot import site as bsite
from kaskad.gw import model as gm
from kaskad.site import dns, model, ops
from tests.site.sitecase import DOMAIN, NODE, SiteCase

NEW = "other.example.org"


class KeysCase(SiteCase):
    """The keys of WireGuard on the domain: the address found by itself, the only A record, a live certificate."""

    def setUp(self):
        super().setUp()
        st = state.load()
        st["gateway"] = {"enabled": True, "host": NODE, "host_auto": True, "inbounds": {"wg": {"enabled": True}},
                         "users": [{"id": "u-mama", "name": "Мама"}],
                         "devices": [{"id": "d-lap", "name": "Ноутбук", "user": "u-mama", "access": ["wg"],
                                      "platform": "linux"}]}
        state.save(st)
        self.put_live("le")
        self.assertTrue(ops.set_domain(self.w.runner, DOMAIN).get("adopted"))
        self.assertEqual(gm.client_host(state.load()), DOMAIN)

    def keys_rows(self, rows):
        return [(r["device"], r["kind"]) for r in rows or [] if r.get("keys") == DOMAIN]


class TickDnsTest(KeysCase):
    def test_the_domain_moved_elsewhere_the_keys_on_the_ip_and_said(self):
        self.answers = {dns.A: ("ok", ["198.51.100.7"]), dns.AAAA: ("ok", [])}
        ops.tick(self.w.runner)
        self.assertEqual(model.peek(state.load())["dns"]["state"], "elsewhere")
        self.assertEqual(gm.client_host(state.load()), NODE)
        text = " ".join(self.notified)
        self.assertIn("снова на IP %s" % NODE, text)
        self.assertIn("Ноутбук (Мама)", text)                               # whom to give the keys again
        self.assertIn("больше не идёт в ключи", text)
        n = len(self.notified)
        ops.tick(self.w.runner)
        self.assertEqual(len(self.notified), n)                             # said once, not every night

    def test_behind_cloudflare_the_ip(self):
        self.answers = {dns.A: ("ok", ["104.16.1.1"]), dns.AAAA: ("ok", [])}
        ops.tick(self.w.runner)
        self.assertTrue(model.peek(state.load())["dns"]["cloudflare"])
        self.assertEqual(gm.client_host(state.load()), NODE)

    def test_an_own_aaaa_added_the_ip(self):
        self.answers = {dns.A: ("ok", [NODE]), dns.AAAA: ("ok", ["2001:db8::10"])}
        with mock.patch.object(dns, "own_addresses", return_value=([NODE], ["2001:db8::10"])):
            ops.tick(self.w.runner)
        self.assertEqual(gm.client_host(state.load()), NODE)
        self.assertTrue(any("AAAA" in t for t in self.notified), self.notified)

    def test_silent_resolvers_keep_the_last_check(self):
        before = model.peek(state.load())["dns"]
        self.answers = {dns.A: ("fail", []), dns.AAAA: ("fail", [])}
        ops.tick(self.w.runner)
        self.assertEqual(model.peek(state.load())["dns"], before)            # a glitch of a night flips nothing
        self.assertEqual(gm.client_host(state.load()), DOMAIN)
        self.assertEqual(self.notified, [])
        s = state.load()
        s["site"]["dns"]["checked_at"] = "2026-01-01T00:00:00Z"              # still silent, the check old: it goes
        state.save(s)
        ops.tick(self.w.runner)
        self.assertEqual(model.peek(state.load())["dns"]["state"], "unknown")
        self.assertEqual(gm.client_host(state.load()), NODE)
        self.assertEqual(len(self.notified), 1)
        ops.tick(self.w.runner)
        self.assertEqual(len(self.notified), 1)                             # said once

    def test_the_check_is_renewed(self):
        s = state.load()
        s["site"]["dns"]["checked_at"] = "2026-01-01T00:00:00Z"              # old: the IP
        state.save(s)
        self.assertEqual(gm.client_host(state.load()), NODE)
        ops.tick(self.w.runner)
        self.assertEqual(gm.client_host(state.load()), DOMAIN)              # renewed: the domain again
        self.assertEqual(self.notified, [])


class ClearTest(KeysCase):
    def test_clear_names_the_devices_with_the_domain_in_the_keys(self):
        res = ops.clear(self.w.runner, yes=True)
        self.assertEqual(self.keys_rows(res["affected"]), [("d-lap", "wg")])
        self.assertIn("WireGuard: домен %s больше не идёт в ключи" % DOMAIN, res["text"])
        self.assertIn("Ноутбук (Мама)", res["text"])
        self.assertEqual(gm.client_host(state.load()), NODE)

    def test_keys_on_the_ip_by_hand_nobody(self):
        s = state.load()
        s["gateway"]["host_auto"] = False
        state.save(s)
        res = ops.clear(self.w.runner, yes=True)
        self.assertEqual(self.keys_rows(res["affected"]), [])
        self.assertNotIn("больше не идёт в ключи", res.get("text") or "")

    def test_change_of_the_domain_names_them_too(self):
        self.certbot.pem = "other"
        self.answers_for[NEW] = {dns.A: ("ok", [NODE]), dns.AAAA: ("ok", [])}
        res = ops.set_domain(self.w.runner, NEW)
        self.assertEqual(res.get("changed_from"), DOMAIN)
        self.assertEqual(self.keys_rows(res["affected"]), [("d-lap", "wg")])
        self.assertTrue(any("домен %s больше не идёт в ключи" % DOMAIN in w for w in res["warnings"]),
                        res["warnings"])


class AdoptDnsTest(SiteCase):
    def test_partial_and_unknown_take_nothing(self):
        for why, ans in (("partial", ("ok", [NODE, "198.51.100.7"])), ("unknown", ("fail", []))):
            with self.subTest(why):
                state.save(state.empty())
                self.answers = {dns.A: ans, dns.AAAA: ("ok", [])}
                self.put_live("le")
                res = ops.set_domain(self.w.runner, DOMAIN)
                self.assertFalse(res.get("adopted"))
                self.assertEqual(self.site()["cert"], "")
                self.assertFalse(os.path.exists(model.fullchain_path()))

    def test_cert_installed_by_hand_checks_dns_first(self):
        self.answers = {dns.A: ("ok", ["198.51.100.7"]), dns.AAAA: ("ok", [])}
        self.put_live("le")
        ops.set_domain(self.w.runner, DOMAIN)
        got = ops.cert_installed(self.w.runner)
        self.assertEqual(got.get("skipped"), "dns")
        self.assertIn("действует, но не взят", got["text"])
        self.assertIn("198.51.100.7", got["text"])                          # what DNS says
        self.assertFalse(os.path.exists(model.fullchain_path()))           # no copy: the links stay where they are
        self.assertEqual(self.site()["cert"], "")
        self.answers = {dns.A: ("ok", [NODE]), dns.AAAA: ("ok", [])}       # fixed
        self.assertTrue(ops.cert_installed(self.w.runner).get("adopted"))
        self.assertEqual(self.site()["cert"], "letsencrypt")

    def test_the_hook_copies_as_before(self):
        self.answers = {dns.A: ("ok", ["198.51.100.7"]), dns.AAAA: ("ok", [])}
        self.put_live("le")
        ops.set_domain(self.w.runner, DOMAIN)
        got = ops.cert_installed(self.w.runner, lineage="/etc/letsencrypt/live/%s" % DOMAIN)
        self.assertNotIn("skipped", got)                                    # certbot's deploy hook: only the copy

    def test_the_hint_of_the_links_needs_dns_too(self):
        from kaskad.panel import conf
        self.answers = {dns.A: ("ok", ["198.51.100.7"]), dns.AAAA: ("ok", [])}
        self.put_live("le")
        ops.set_domain(self.w.runner, DOMAIN)
        self.assertEqual(conf._domain_live(), "")                         # «cert-installed» would refuse
        self.answers = {dns.A: ("ok", [NODE]), dns.AAAA: ("ok", [])}
        ops.check_dns(self.w.runner)
        self.assertEqual(conf._domain_live(), DOMAIN)


class WizardTest(SiteCase):
    def setUp(self):
        super().setUp()
        from kaskad.setup import model as smodel_setup
        smodel_setup.update(lambda d: d.update(password_set=True))

    def test_the_wizard_takes_the_certificate_without_site_and_tls(self):
        from kaskad.gw import ops as gops
        from kaskad.setup import steps
        self.put_live("le")
        with mock.patch.object(gops, "vless_after_cert", return_value=None) as after:
            got = steps.run("domain", {"name": DOMAIN}, self.w.runner)
        self.assertTrue(got["ok"], got)
        self.assertEqual(self.site()["cert"], "letsencrypt")               # taken
        after.assert_not_called()                                           # «Не включать сайт» still means it
        state.save(state.empty())
        self.put_live("le")
        with mock.patch.object(gops, "vless_after_cert", return_value=None) as after:
            ops.set_domain(self.w.runner, DOMAIN)                           # the CLI and the bot: as «issue»
        after.assert_called_once()

    def test_the_step_cert_too(self):
        from kaskad.gw import ops as gops
        from kaskad.setup import steps
        self.put_live("le")
        with mock.patch.object(gops, "vless_after_cert", return_value=None) as after:
            got = steps.run("cert", {"name": DOMAIN}, self.w.runner)
        self.assertTrue(got["ok"], got)
        self.assertEqual(self.site()["cert"], "letsencrypt")
        after.assert_not_called()


class TextsTest(KeysCase):
    def test_the_bot_says_the_keys_are_on_the_domain(self):
        doc = ops.status(self.w.runner)
        self.assertTrue(doc["keys_domain"])
        text = bsite.status_text(doc, None)
        self.assertIn("на домене", text)
        self.assertIn("Оставить ключи на IP", text)
        self.assertNotIn("не домен", text)
        s = state.load()
        s["gateway"]["host_auto"] = False                                   # kept on the IP by hand
        state.save(s)
        text = bsite.status_text(ops.status(self.w.runner), None)
        self.assertIn("Адрес для клиентов — не домен", text)

    def test_the_panel_says_it_under_the_ip(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..", "lib", "kaskad", "panel", "static")
        app = open(os.path.join(root, "app.js"), encoding="utf-8").read()
        self.assertIn("keysDomain: j.keys_domain === true", app)
        self.assertRegex(app, r'v\.keysDom \? t\("st\.gwKeysDom", \{ domain: v\.name \|\| v\.dom \}\)')
        for lang, words in (("ru", "Оставить ключи на IP"), ("en", "keep the keys on the IP")):
            js = open(os.path.join(root, "i18n-%s.js" % lang), encoding="utf-8").read()
            m = re.search(r'"st\.gwKeysDom": "([^"]+)"', js)
            self.assertIsNotNone(m, lang)
            self.assertIn("{domain}", m.group(1))
            self.assertIn(words, m.group(1))


from tests.test_gw_vless_front import FrontCase  # noqa: E402 — the node with VLESS of the tests of the front


class VlessRealityClearTest(FrontCase):
    """С4 for VLESS on Reality: its links name the domain by ``client_host`` — «Убрать домен» changes only the address
    in them; that is no price of a site (no «Сайт на домене выключится…»), the devices are in «выдать заново»."""

    def test_clear_lists_vless_without_the_price_of_the_site(self):
        from kaskad.site import ops as site_ops
        rec = gm.inbound(state.load(), "vless")
        self.assertEqual(rec.get("security") or "reality", "reality")
        self.assertEqual(gm.client_host(state.load()), DOMAIN)
        u, _, _ = self.link(self.dev["id"])
        self.assertEqual(u.hostname, DOMAIN)
        res = site_ops.clear(self.w.runner)                               # no ``yes``: nothing to consent to
        self.assertIn(self.dev["id"], [r["device"] for r in res["affected"] if r.get("kind") == "vless"])
        self.assertIn("VLESS", res["text"])
        self.assertIn("больше не идёт в ключи", res["text"])
        self.assertNotIn("Сайт на домене выключится", res["text"])
        u, _, _ = self.link(self.dev["id"])
        self.assertEqual(u.hostname, NODE)
