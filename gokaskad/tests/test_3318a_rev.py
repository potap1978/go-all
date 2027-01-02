"""REV-3318a С1–С3 (k3/stand/logs/REV-3318a-2026-11-06.md): домен идёт в ключи, только когда он годится КАЖДОМУ
протоколу ключей; при любом сомнении — IP, как было.

* С1 — у домена есть AAAA (даже своя): OpenVPN, L2TP, PPTP, SOCKS5 IPv6 не принимают, VLESS Reality слушает IPv6
  только с IPv6 выдачи, у UDP-ключа нет пути назад на A — IP; AAAA не проверена (резолвер молчал) — тоже IP;
* С2 — A-записей несколько (даже все свои) — IP: клиент попал бы на адрес, где приём закрыт замком или выдача другая;
* С3 — проверка DNS старше ``site.dns.FRESH`` — IP (домен перенесли, включили Cloudflare); свежая — домен.

Адреса документации: 192.0.2.0/24, 2001:db8::/32, example.com."""

import time
import unittest
from unittest import mock

from kaskad import util
from kaskad.gw import model
from kaskad.site import dns as sdns
from tests.test_3318a_host import DOM, IP, copy_on, st


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


class AaaaTest(unittest.TestCase):
    def setUp(self):
        copy_on(self)

    def test_own_aaaa_keeps_the_ip(self):
        s = st(aaaa=("2001:db8::10",), aaaa_foreign=False)               # the node's own IPv6
        self.assertEqual(model.client_host(s), IP)
        s["gateway"]["addresses"] = {"give": {"items": [{"ip": "2001:db8::10"}]}}     # even with the IPv6 of giving
        self.assertEqual(model.client_host(s), IP)

    def test_an_unanswered_aaaa_question_keeps_the_ip(self):
        s = st()
        s["site"]["dns"]["aaaa_unknown"] = True
        self.assertEqual(model.client_host(s), IP)

    def test_no_aaaa_the_domain(self):
        self.assertEqual(model.client_host(st()), DOM)

    def test_the_check_says_whether_aaaa_was_answered(self):
        answers = {sdns.A: ("ok", [IP]), sdns.AAAA: ("fail", [])}
        with mock.patch.object(sdns, "query", lambda name, qtype, servers=None: answers[qtype]), \
                mock.patch.object(sdns, "own_addresses", return_value=([IP], [])):
            doc = sdns.check(DOM, {}, None)
            self.assertIs(doc["aaaa_unknown"], True)
            answers[sdns.AAAA] = ("ok", [])
            self.assertIs(sdns.check(DOM, {}, None)["aaaa_unknown"], False)


class ManyATest(unittest.TestCase):
    def setUp(self):
        copy_on(self)

    def test_two_own_a_records_keep_the_ip(self):
        s = st(a=(IP, "192.0.2.20"))
        s["site"]["dns"]["own"] = [IP, "192.0.2.20"]                    # both of this node, «ok»
        self.assertEqual(model.client_host(s), IP)
        s["gateway"]["addresses"] = {"in": {"*": [IP]}}                  # the lock: only IP takes connections
        self.assertEqual(model.client_host(s), IP)

    def test_the_only_a_record_the_domain(self):
        s = st(a=(IP,))
        s["gateway"]["addresses"] = {"in": {"*": [IP]}}
        self.assertEqual(model.client_host(s), DOM)


class FreshTest(unittest.TestCase):
    def setUp(self):
        copy_on(self)

    def test_an_old_check_keeps_the_ip(self):
        old = st(checked_at=iso(time.time() - sdns.FRESH - 60))
        self.assertEqual(model.client_host(old), IP)
        self.assertEqual(model.client_host(old, any_age=True), DOM)      # whom to give again: it may be in the keys
        self.assertEqual(model.client_host(st(checked_at=iso(time.time() - sdns.FRESH + 3600))), DOM)

    def test_no_or_a_broken_time_keeps_the_ip(self):
        for at in ("", "вчера", "2026-13-40T99:00:00Z"):
            s = st()
            s["site"]["dns"]["checked_at"] = at
            with self.subTest(at):
                self.assertEqual(model.client_host(s), IP)
        s = st()
        del s["site"]["dns"]["checked_at"]
        self.assertEqual(model.client_host(s), IP)

    def test_fresh(self):
        now = time.time()
        self.assertTrue(sdns.fresh({"checked_at": util.now_iso()}))
        self.assertTrue(sdns.fresh({"checked_at": iso(now - 3600)}, now))
        self.assertFalse(sdns.fresh({"checked_at": iso(now - sdns.FRESH - 1)}, now))
        self.assertFalse(sdns.fresh({"checked_at": iso(now + 86400)}, now))    # from the future: a clock gone wrong
        self.assertFalse(sdns.fresh(None))


if __name__ == "__main__":
    unittest.main()
