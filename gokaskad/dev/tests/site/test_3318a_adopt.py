"""3.3.7.18 часть А, п. 4 (R-3318a): домен задан, DNS ведёт сюда, сертификат Let's Encrypt домена действует — узел
сам берёт его (копия для панели и страниц, автопродление), и ссылки идут через домен. Причина у пользователя: домен
задан заново после «Убрать домен» (сертификат остался на диске, состояние его не называет: ``cert`` "") — копии нет,
``site.model.active`` None, панель на IP; ``tick`` такое пропускал (``cert`` не «letsencrypt»)."""

import os
from unittest import mock

from kaskad import state
from kaskad.site import model, ops
from tests.site.sitecase import DOMAIN, SiteCase


class AdoptTest(SiteCase):
    def removed_then_set_again(self, name="le"):
        self.put_live(name)                              # «Убрать домен» leaves certbot's certificate (limits)
        return ops.set_domain(self.w.runner, DOMAIN)

    def test_set_again_takes_the_live_certificate(self):
        res = self.removed_then_set_again()
        self.assertTrue(res.get("adopted"))
        self.assertEqual(self.site()["cert"], "letsencrypt")
        self.assertTrue(os.path.exists(model.fullchain_path()))
        self.assertIsNotNone(model.active(state.load()))
        self.assertEqual(self.certbot.calls, [])                     # no new issue: Let's Encrypt limits
        self.assertIn("взят", self.log_text())
        from kaskad.panel import conf
        self.assertEqual(conf.public_host({"public": {"host": "192.0.2.10"}}), DOMAIN)   # the links by the domain

    def test_not_a_staging_one_nor_another_name_nor_dns_elsewhere(self):
        res = self.removed_then_set_again("staging")
        self.assertFalse(res.get("adopted"))
        self.assertEqual(self.site()["cert"], "")
        self.assertFalse(os.path.exists(model.fullchain_path()))
        with mock.patch.object(ops, "_live", return_value=None):
            self.assertFalse(ops.adopt(self.w.runner)["adopted"])
        self.put_live("le")
        self.assertFalse(ops.adopt(self.w.runner, {"state": "elsewhere"})["adopted"])
        self.assertFalse(ops.adopt(self.w.runner, {"state": "ok", "cloudflare": True})["adopted"])
        self.assertFalse(os.path.exists(model.fullchain_path()))

    def test_the_watchdog_and_a_copy_of_the_settings_never_take_it(self):
        ops.set_domain(self.w.runner, DOMAIN)
        self.put_live("le")                                          # came later: only the owner takes it
        self.assertEqual(ops.tick(self.w.runner)["action"], "none")
        self.assertEqual(self.site()["cert"], "")
        res = ops.set_domain(self.w.runner, DOMAIN, keep_working=False)   # kaskad.backup: same_node decides itself
        self.assertFalse(res.get("adopted"))
        self.assertFalse(os.path.exists(model.fullchain_path()))

    def test_cert_installed_by_hand_takes_it_the_hook_as_before(self):
        ops.set_domain(self.w.runner, DOMAIN)
        self.put_live("le")
        got = ops.cert_installed(self.w.runner, lineage="/etc/letsencrypt/live/%s" % DOMAIN)
        self.assertNotIn("adopted", got)                             # certbot's deploy hook: only the copy
        self.assertEqual(self.site()["cert"], "")
        got = ops.cert_installed(self.w.runner)
        self.assertTrue(got["adopted"])
        self.assertEqual(self.site()["cert"], "letsencrypt")

    def test_the_links_of_people_moved_from_the_ip_are_said(self):
        hosts = iter([("192.0.2.10", 3), (DOMAIN, 3)])
        with mock.patch.object(ops, "_people_host", side_effect=lambda: next(hosts)):
            res = self.removed_then_set_again()
        text = " ".join(res.get("warnings") or [])
        self.assertIn("теперь на домене %s, а не на IP 192.0.2.10 (пользователей со ссылками: 3)" % DOMAIN, text)
        self.assertIn("подписку лучше добавить заново", text)
        self.assertEqual(ops._links_moved(("old.example.com", 3)), "")          # a change of the domain says it
        self.assertEqual(ops._links_moved(None), "")


class KeysDomainStatusTest(SiteCase):
    def test_site_status_says_the_keys_take_the_domain(self):
        from kaskad.gw import model as gm
        from kaskad.site import cli as site_cli
        st = state.load()
        st.setdefault("gateway", {}).update(host="203.0.113.10", host_auto=True,
                                            inbounds={"wg": {"enabled": True}})      # a protocol of such keys on
        state.save(st)
        self.put_live("le")
        ops.set_domain(self.w.runner, DOMAIN)                        # taken: the copy is valid
        s = model.peek(state.load())
        if "203.0.113.10" not in (s["dns"] or {}).get("a", []):
            self.skipTest("the fake DNS of SiteCase answers another address")
        self.assertEqual(gm.client_host(state.load()), DOMAIN)
        doc = ops.status(self.w.runner)
        self.assertEqual((doc["host_is_domain"], doc["keys_domain"]), (False, True))
        lines = site_cli.status_lines(doc)
        self.assertTrue(any("домен: в ключах WireGuard" in ln for ln in lines), lines)
        # REV-3318a З7 / П11: how to keep the keys on the IP, no «сам — в ключах»
        self.assertTrue(any("Оставить ключи на IP: kaskadctl gw host 203.0.113.10" in ln for ln in lines), lines)
        self.assertFalse(any("сам — в ключах" in ln for ln in lines))
        st = state.load()
        st["gateway"]["inbounds"] = {"sstp": {"enabled": True}}                # no such protocol: nothing to say
        state.save(st)
        self.assertFalse(ops.status(self.w.runner)["keys_domain"])
