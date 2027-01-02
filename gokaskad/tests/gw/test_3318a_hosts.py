"""REV-3318a З8: какой адрес каждый адаптер пишет в настройки устройства. Домен сайта (``tunnel.client_host``) — только
там, где имя не проверяется сертификатом узла: OpenVPN (``remote``), L2TP и PPTP (сервер), SOCKS5 (ссылка). IKEv2, SSTP
и OpenConnect на самоподписанном — IP узла (``tunnel.host``: их сертификат выпущен на него). Заглушка ядра
(tests/gwstub) отдаёт ``client_host`` = ``gateway.host``, поэтому здесь он подменён на другое имя — перепутанный вызов
в адаптере сразу виден (мутация из проверки: l2tp/openvpn/pptp/socks5 → ``tunnel.host``, ikev2 → ``client_host``)."""

import json
from unittest import mock

from tests.gw.test_ipsec_ikev2 import IpsecCase
from tests.gw.test_ocserv import OcCase
from tests.gw.test_openvpn import OvpnCase
from tests.gw.test_socks5 import SocksCase
from tests.gw.ppp_case import INBOUNDS, PppCase, device, gw_state

KEYS = "keys.example.com"
IP = "203.0.113.10"


def keys_on_domain(test):
    p = mock.patch.object(test.gw.model, "client_host", lambda st: KEYS)
    p.start()
    test.addCleanup(p.stop)


def flat(res):
    return json.dumps(res, ensure_ascii=False)


class OpenvpnTest(OvpnCase):
    def test_remote_is_the_name_of_the_keys(self):
        keys_on_domain(self)
        self.st["gateway"]["inbounds"]["openvpn"]["tcp_port"] = 8443
        self.ov.prepare(self.st, self.sec, self.runner)
        body = self.ov.issue(self.st, self.sec, self.dev("d-laptop"), None)["body"]
        self.assertIn("remote %s 1194 udp\nremote %s 8443 tcp\n" % (KEYS, KEYS), body)
        self.assertNotIn("remote %s" % IP, body)


class SocksTest(SocksCase):
    def test_the_link_names_the_name_of_the_keys(self):
        keys_on_domain(self)
        self.s5.prepare(self.st, self.sec)
        text = flat(self.s5.issue(self.st, self.sec, self.dev("d-pc"), None))
        self.assertIn(KEYS, text)
        self.assertNotIn(IP, text)


class IpsecTest(IpsecCase):
    def test_l2tp_on_the_name_of_the_keys_ikev2_on_the_ip(self):
        keys_on_domain(self)
        self.ready()
        l2 = flat(self.l2tp.issue(self.st, self.sec, self.dev(self.st, "d-win"), "windows"))
        self.assertIn(KEYS, l2)                                     # PSK: no certificate checks the name
        self.assertNotIn(IP, l2)
        ike = flat(self.ikev2.issue(self.st, self.sec, self.dev(self.st, "d-win"), "windows"))
        self.assertIn(IP, ike)                                      # the certificate of the node is for the IP
        self.assertNotIn(KEYS, ike)


def ppp_devices():
    return [device("d-win", "Ноутбук", "windows", ["pptp", "sstp"], login="noutbuk-3c4d", kind="laptop")]


class PppHostsTest(PppCase):
    def setUp(self):
        super().setUp()
        self.st = gw_state(dict((k, dict(INBOUNDS[k])) for k in ("pptp", "sstp")), ppp_devices())
        self.sec.update({"dev.d-win.password": "WinPass6789xyz"})

    def test_pptp_on_the_name_of_the_keys_sstp_self_signed_on_the_ip(self):
        keys_on_domain(self)
        self.installed("pptp", "sstp")
        for k in ("pptp", "sstp"):
            self.adapter(k).prepare(self.st, self.sec, self.runner)
        dev = self.dev(self.st, "d-win")
        pp = flat(self.adapter("pptp").issue(self.st, self.sec, dev, "windows"))
        self.assertIn(KEYS, pp)
        self.assertNotIn(IP, pp)
        ss = flat(self.adapter("sstp").issue(self.st, self.sec, dev, "windows"))
        self.assertIn(IP, ss)                                       # self-signed for the IP
        self.assertNotIn(KEYS, ss)


class OcservTest(OcCase):
    def test_self_signed_on_the_ip(self):
        keys_on_domain(self)
        self.oc.prepare(self.st, self.sec, self.runner)
        text = flat(self.oc.issue(self.st, self.sec, self.dev("d-mac"), None))
        self.assertIn("https://%s:4443" % IP, text)
        self.assertNotIn(KEYS, text)
