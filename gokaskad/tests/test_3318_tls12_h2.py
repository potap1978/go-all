"""3.3.7.18 (решение владельца 06.11, опыт goTelegram: стабильнее и меньше фильтрации): у НОВОГО входа —

    - SSTP и OpenConnect: только TLS 1.2 (``inbounds.<kind>.tls.versions`` = "1.2" в записи, accel-ppp
      ``ssl-protocol=tls1.2``, ocserv ``:-VERS-TLS1.3``); выбор в «Настройках протокола» прежний, у «только 1.2» —
      «рекомендуем»;
    - VLESS TLS: ссылки с ``alpn=h2,http/1.1`` (``inbounds.vless.tls.alpn``) — ссылка, поля, QR, подписка, /p/, бот и
      MCP берут её из одного места (``VlessInbound.link``); версии — «1.2 и 1.3» (Vision — только TLS 1.3); сервер
      xray — тоже ALPN h2 + http/1.1, посетители сайта, чей TLS выбрал h2, — во второй fallback «h2», на h2c-сокет
      nginx (``site-h2.sock``; синтаксис по версии nginx), прочие — на прежний сокет.

Работающие узлы не переключаются: запись без поля (3.3.7.17 и старше) читается как раньше, ``gw apply``/sync поле не
дописывают, повторная установка возвращает прежнюю запись как есть. Переход Reality → TLS (ссылки и так выдаются
заново) дописывает h2, только если поля нет (решение координатора 06.11, REV-3318b-tls заметно 1).
"""

import os
from unittest import mock

from kaskad import state, util
from kaskad.gw import model, ops, xray
from kaskad.gw.inbounds import accel
from kaskad.gw.inbounds import ocserv as ocin
from kaskad.gw.inbounds import tunnel
from kaskad.gw.inbounds import vless as vin
from kaskad.i18n import tr
from kaskad.site import front, nginx
from tests.site.sitecase import DOMAIN
from tests.test_gw_ops import CliGwCase
from tests.test_gw_vless_front import FrontCase
from tests.test_r15_tls import TlsWorld


def ssl_line(st):
    return [ln for ln in accel.conf_text(st, ["sstp"]).splitlines() if ln.startswith("ssl-protocol")]


def pri_line(st):
    return [ln for ln in ocin.OcservInbound().conf_text(st).splitlines() if ln.startswith("tls-priorities")]


class NewInboundTlsTest(TlsWorld, CliGwCase):
    def setUp(self):
        super().setUp()
        self.enabled_world()                            # wg, sstp, ocserv as dummies (TlsWorld.dummies), none installed

    def test_a_new_sstp_and_openconnect_get_tls_12(self):
        for k in ("wg", "sstp", "ocserv"):
            self.cli("gw", "inbound", "install", k)
        st = state.load()
        self.assertEqual((model.inbound(st, "sstp")["tls"], model.inbound(st, "ocserv")["tls"]),
                         ({"versions": "1.2"}, {"versions": "1.2"}))
        self.assertNotIn("tls", model.inbound(st, "wg"))
        self.assertEqual(ssl_line(st), ["ssl-protocol=tls1.2"])
        self.assertTrue(pri_line(st)[0].endswith(':-VERS-TLS1.3"'), pri_line(st))
        v = ops.inbound_settings_view(self.w.runner, "sstp")["tls"]
        self.assertEqual(v["cur"], "1.2")
        self.assertEqual([c["value"] for c in v["choices"]], ["1.2-1.3", "1.3", "1.2"])     # the choice stays
        self.assertEqual(v["choices"][2]["hint"], "рекомендуем: работает стабильнее, фильтры режут реже")
        # «1.2 и 1.3» chosen by hand: no field — the record of before, read as before
        ops.inbound_settings(self.w.runner, "ocserv", tls="1.2-1.3", yes=True)
        self.assertNotIn("tls", self.rec("ocserv"))
        self.assertEqual(ops._tls_of(state.load(), "ocserv"), "1.2-1.3")

    def test_an_inbound_of_before_is_not_switched(self):
        """Обновление: запись без поля — «1.2 и 1.3», как было; apply и повторная установка поле не дописывают."""
        for k in ("sstp", "ocserv"):
            self.cli("gw", "inbound", "install", k)
        st = state.load()
        for k in ("sstp", "ocserv"):
            model.inbound(st, k).pop("tls")                 # the record as 3.3.7.17 left it
        state.save(st)
        self.cli("gw", "apply")
        st = state.load()
        self.assertEqual([("tls" in model.inbound(st, k)) for k in ("sstp", "ocserv")], [False, False])
        self.assertEqual(ssl_line(st), ["ssl-protocol=tls1.2,tls1.3"])
        self.assertEqual(pri_line(st), ['tls-priorities = "NORMAL:%SERVER_PRECEDENCE:%COMPAT:-VERS-SSL3.0:'
                                        '-VERS-TLS1.0:-VERS-TLS1.1"'])
        self.assertEqual(ops.inbound_settings_view(self.w.runner, "sstp")["tls"]["cur"], "1.2-1.3")
        # removed and installed again: the kept record comes back as it was (not a new inbound)
        self.cli("gw", "inbound", "uninstall", "sstp")
        self.cli("gw", "inbound", "install", "sstp")
        self.assertNotIn("tls", self.rec("sstp"))
        # a choice written before stays («только 1.3» of an older version)
        st = state.load()
        model.inbound(st, "ocserv")["tls"] = {"versions": "1.3"}
        state.save(st)
        self.cli("gw", "apply")
        self.assertEqual(self.rec("ocserv")["tls"], {"versions": "1.3"})

    def test_the_constants(self):
        self.assertEqual((tunnel.TLS_DEFAULT, tunnel.TLS_NEW), ("1.2-1.3", "1.2"))
        self.assertEqual(tunnel.tls_versions({}), "1.2-1.3")                     # no field ≠ a new inbound
        self.assertEqual(ops.fresh_fields("vless"), {"tls": {"alpn": "h2,http/1.1"}, "fp": "safari"})
        self.assertEqual((ops.fresh_fields("wg"), ops.fresh_fields("hy2")), ({}, {}))


class NewVlessAlpnTest(FrontCase):
    def tls_mode(self):
        from kaskad.site import ops as sops
        got = sops.mode(self.w.runner, "site", yes=True)
        self.assertEqual(got["vless"]["security"], "tls")

    def test_a_new_vless_links_with_h2_and_http11(self):
        self.assertEqual(self.rec()["tls"], {"alpn": "h2,http/1.1"})
        u, q, _ = self.link(self.dev["id"])                                     # Reality: no ALPN in the link
        self.assertEqual(q["security"], "reality")
        self.assertNotIn("alpn", q)
        self.assertIsNone(ops.vless_view(state.load())["alpn"])                # nor in the card (придирка 3)
        self.assertNotIn("ALPN", self.ok("gw", "vless", "show")[0])
        self.tls_mode()
        u, q, doc = self.link(self.dev["id"])
        self.assertEqual((q["security"], q["alpn"], q["fp"]), ("tls", "h2,http/1.1", "safari"))
        body = [i for i in doc["items"] if i["format"] == "link"][0]["body"]
        self.assertIn("&alpn=h2%2Chttp%2F1.1&", body)                         # the comma and the slash escaped
        rows = [i for i in doc["items"] if i["format"] == "fields"][0]["body"]
        self.assertIn(["ALPN", "h2,http/1.1"], rows)
        qr = [i for i in doc["items"] if i["format"] == "qr"][0]["body"]
        self.assertEqual(qr, [body])                                            # the QR is the same link
        ts = self.vless_ib()["streamSettings"]["tlsSettings"]
        self.assertEqual((ts["alpn"], ts["minVersion"]), (["h2", "http/1.1"], "1.2"))  # the server: h2 first too
        self.assertEqual(ops.vless_view(state.load())["alpn"], "h2,http/1.1")
        self.assertIn("ALPN: h2,http/1.1", self.ok("gw", "vless", "show")[0])  # the text of the command too (придирка 2)
        # «только 1.3» keeps the ALPN of the links (other keys of ``tls`` stay)
        ops.inbound_settings(self.w.runner, "vless", tls="1.3", yes=True)
        self.assertEqual(self.rec()["tls"], {"alpn": "h2,http/1.1", "versions": "1.3"})
        self.assertEqual(self.link(self.dev["id"])[1]["alpn"], "h2,http/1.1")

    def old_record(self):
        st = state.load()
        model.inbound(st, "vless").pop("tls")                                   # the record as 3.3.7.17 left it
        state.save(st)

    def test_a_vless_of_before_keeps_http11(self):
        """VLESS TLS of 3.3.7.17 (no field): gw apply and sync do not write it — the links as they were."""
        self.tls_mode()
        self.old_record()
        self.ok("gw", "apply")
        self.ok("gw", "vless", "sync")
        self.assertNotIn("tls", self.rec())
        u, q, doc = self.link(self.dev["id"])
        self.assertEqual(q["alpn"], "http/1.1")
        self.assertEqual(ops.vless_view(state.load())["alpn"], "http/1.1")
        self.assertIn("ALPN: http/1.1", self.ok("gw", "vless", "show")[0])
        rows = [i for i in doc["items"] if i["format"] == "fields"][0]["body"]
        self.assertIn(["ALPN", "http/1.1"], rows)
        # a value this version does not know — as before
        for bad in ("h3", ["h2"], 5):
            self.assertEqual(vin.alpn_of({"tls": {"alpn": bad}}), "http/1.1", bad)
        self.assertEqual(vin.alpn_of({"tls": "x"}), "http/1.1")

    def assert_h2(self):
        self.assertEqual(self.rec()["tls"]["alpn"], "h2,http/1.1")
        self.assertEqual(vin.server_alpn(self.rec()), ["h2", "http/1.1"])
        ib = self.vless_ib()
        self.assertEqual(ib["streamSettings"]["tlsSettings"]["alpn"], ["h2", "http/1.1"])
        self.assertEqual(len(ib["settings"]["fallbacks"]), 2)
        self.assertTrue(front.nginx_h2c())                                      # the site has its h2c socket
        u, q, doc = self.link(self.dev["id"])
        self.assertEqual((q["security"], q["alpn"]), ("tls", "h2,http/1.1"))
        body = [i for i in doc["items"] if i["format"] == "link"][0]["body"]
        self.assertIn("&alpn=h2%2Chttp%2F1.1&", body)

    def test_reality_to_tls_of_an_older_record_gets_h2(self):
        """Заметно 1 (решение координатора 06.11): Reality 3.3.7.17 (no field) → TLS — the links are given again
        anyway: h2 + http/1.1 on the server and in the links. Every way of the transition: the site switched on by it
        (``vless_to_tls`` → ``site mode site``), the site on already (→ ``sync``), ``site mode site`` itself."""
        self.old_record()
        got = ops.vless_to_tls(self.w.runner, yes=True)
        self.assertEqual((got["ok"], got["security"], got["changed"]), (True, "tls", True))
        self.assert_h2()

    def test_reality_to_tls_with_the_site_on_gets_h2(self):
        self.site_next_to_reality()
        self.old_record()
        got = ops.vless_to_tls(self.w.runner, yes=True)
        self.assertEqual((got["ok"], got["security"]), (True, "tls"))
        self.assert_h2()

    def test_site_mode_site_of_an_older_record_gets_h2(self):
        self.old_record()
        self.tls_mode()
        self.assert_h2()
        self.assertEqual(self.rec()["tls"], {"alpn": "h2,http/1.1"})

    def test_reality_to_tls_keeps_an_alpn_written(self):
        """Заметно 1: an ALPN written (``http/1.1``, other keys of ``tls``) stays as it is after Reality → TLS."""
        st = state.load()
        model.inbound(st, "vless")["tls"] = {"alpn": "http/1.1", "versions": "1.3"}
        state.save(st)
        got = ops.vless_to_tls(self.w.runner, yes=True)
        self.assertEqual((got["ok"], got["security"]), (True, "tls"))
        self.assertEqual(self.rec()["tls"], {"alpn": "http/1.1", "versions": "1.3"})
        ib = self.vless_ib()
        self.assertEqual(ib["streamSettings"]["tlsSettings"]["alpn"], ["http/1.1"])
        self.assertEqual(ib["settings"]["fallbacks"], [{"dest": front.sock_path(), "xver": 1}])
        self.assertEqual(self.link(self.dev["id"])[1]["alpn"], "http/1.1")

    def test_alpn_to_tls(self):
        for t, want, wrote in ((None, {"alpn": "h2,http/1.1"}, True), ({}, {"alpn": "h2,http/1.1"}, True),
                               ({"versions": "1.3"}, {"versions": "1.3", "alpn": "h2,http/1.1"}, True),
                               ({"alpn": ""}, {"alpn": "h2,http/1.1"}, True),
                               ({"alpn": "http/1.1"}, {"alpn": "http/1.1"}, False),
                               ({"alpn": "h3"}, {"alpn": "h3"}, False), ("x", "x", False)):
            rec = {} if t is None else {"tls": t}
            self.assertEqual((vin.alpn_to_tls(rec), rec["tls"]), (wrote, want), t)

    def test_a_reinstall_keeps_the_record(self):
        st = state.load()
        model.inbound(st, "vless").pop("tls")
        state.save(st)
        self.ok("gw", "inbound", "uninstall", "vless")
        self.ok("gw", "inbound", "install", "vless")
        self.assertNotIn("tls", self.rec())


SECRET = "app-" + "A" * 86


class ServerH2Test(FrontCase):
    """HTTP/2 на сервере (решение владельца 06.11): новый вход — ALPN h2 + http/1.1 и два fallback, nginx за xray —
    второй сокет h2c; вход до 3.3.7.18 — ALPN http/1.1 и один fallback, его vhost при обновлении не меняется."""

    def tls_mode(self):
        from kaskad.site import ops as sops
        self.assertEqual(sops.mode(self.w.runner, "site", yes=True)["vless"]["security"], "tls")

    def old_record(self):
        st = state.load()
        model.inbound(st, "vless").pop("tls")                                   # the record as 3.3.7.17 left it
        state.save(st)

    def old_vhost(self):
        """The vhost behind xray as 3.3.7.17 wrote it: one socket, no h2c."""
        from kaskad.panel import conf
        old = nginx.render(DOMAIN, conf.load()["proxy"]["path"], version="1.24.0", ipv6=False, reject80=True,
                           behind=front.sock_path())
        util.atomic_write(nginx.vhost_path(), old, 0o600)
        self.assertTrue(front.nginx_behind() and not front.nginx_h2c())
        return old

    def test_a_new_inbound_offers_h2_and_hands_it_to_the_h2c_socket(self):
        self.tls_mode()
        ib = self.vless_ib()
        self.assertEqual(ib["streamSettings"]["tlsSettings"]["alpn"], ["h2", "http/1.1"])
        self.assertEqual(ib["settings"]["fallbacks"], [{"dest": front.sock_path(), "xver": 1},
                                                       {"alpn": "h2", "dest": front.h2c_path(), "xver": 1}])
        self.assertEqual(os.path.dirname(front.h2c_path()), front.sock_dir())  # the same locked directory (0750)
        self.assertTrue(front.config_h2c(self.cfg()))
        text = self.vhost()                                                     # FakeNginx: nginx 1.24 (Ubuntu 24.04)
        lines = [ln.strip() for ln in text.splitlines()]
        self.assertEqual(lines[lines.index("listen unix:%s proxy_protocol;" % front.sock_path()) + 1],
                         "listen unix:%s http2 proxy_protocol;" % front.h2c_path())
        self.assertNotIn("http2 on;", text)
        self.assertNotIn("listen 443", text)
        # the site off: xray lets 443 go, nginx back on it — no socket left in the vhost, both away with the directory
        from kaskad.site import ops as sops
        sops.mode(self.w.runner, "domain", yes=True)
        self.assertFalse(front.nginx_behind() or front.nginx_h2c())
        for p in (front.sock_path(), front.h2c_path()):
            util.atomic_write(p, "", 0o600)
        front.drop_sock_dir()
        self.assertFalse(os.path.exists(front.sock_dir()))

    def old_node(self):
        """VLESS TLS as 3.3.7.17 left it: no field, xray with ALPN http/1.1 and one fallback, the vhost with one
        socket."""
        self.tls_mode()
        self.old_record()
        self.ok("gw", "apply")
        return self.old_vhost()

    def test_an_inbound_of_before_is_the_same_after_the_update(self):
        """Обновление 3.3.7.17 → эта сборка: запись без поля и vhost с одним сокетом — gw apply и refresh vhost не
        меняют ни xray (ALPN http/1.1, один fallback), ни nginx (байт в байт)."""
        old = self.old_node()
        self.ok("gw", "apply")
        from kaskad.site import ops as sops
        self.assertFalse(sops.vhost_refresh(self.w.runner).get("changed"))
        self.assertEqual(self.vhost(), old)
        ts = self.vless_ib()["streamSettings"]["tlsSettings"]
        self.assertEqual(ts["alpn"], ["http/1.1"])
        want = [{"dest": front.sock_path(), "xver": 1}]                            # the one fallback of before
        self.assertEqual(self.vless_ib()["settings"]["fallbacks"], want)
        self.assertFalse(front.config_h2c(self.cfg()))
        self.assertEqual((vin.server_alpn({}), vin.fallbacks({})), (["http/1.1"], want))

    def test_a_vhost_without_h2c_gets_it_before_xray_needs_it(self):
        """Вход с h2 (новый) при vhost без h2c-сокета (vhost прежней версии, импорт копии): gw apply сначала дописывает
        h2c-сокет nginx — посетители HTTP/2 не попадают в несуществующий сокет."""
        self.tls_mode()
        self.old_vhost()
        was = len(self.log())
        self.ok("gw", "apply")
        self.assertTrue(front.nginx_behind() and front.nginx_h2c())
        self.assertIn("listen unix:%s http2 proxy_protocol;" % front.h2c_path(), self.vhost())
        # the journal says what was done: the HTTP/2 socket added, not «the site went behind xray» (придирка 5)
        new = self.log()[was:]
        with util.journal_lang():
            self.assertIn(tr("site.front.log_h2c", sock=front.h2c_path()), new)
            self.assertNotIn(tr("site.front.log_behind", sock=front.sock_path()), new)

    def test_nginx_refusing_the_h2c_socket_keeps_xray_and_the_vhost(self):
        """Придирка 6: the vhost behind xray already, xray goes to h2 (the field written), ``nginx -t`` refuses the
        h2c socket — ``gw_xray.site_failed``: the config of xray the old one, its tmp file gone, the vhost as it was."""
        old = self.old_node()
        cfg = util.read_text(xray.config_path())
        st = state.load()
        model.inbound(st, "vless")["tls"] = {"alpn": vin.ALPN_NEW}
        state.save(st)
        self.nginx.refuse = os.path.basename(front.h2c_path())
        rc, doc, _ = self.run_json("gw", "apply")                            # apply goes on: a warning, not a failure
        self.assertEqual(rc, 0)
        self.assertIn(tr("gw_xray.site_failed", err="").rstrip(" :"), doc["xray_error"])
        self.assertIn(doc["xray_error"], doc["warnings"][0])
        self.assertEqual(util.read_text(xray.config_path()), cfg)              # xray keeps what it runs
        self.assertEqual(self.vless_ib()["streamSettings"]["tlsSettings"]["alpn"], ["http/1.1"])
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(xray.config_path()), "xray.new.json")))
        self.assertEqual(self.vhost(), old)
        self.assertFalse(front.nginx_h2c())
        # nginx takes it again: the next apply writes the socket, then xray
        self.nginx.refuse = None
        self.ok("gw", "apply")
        self.assertTrue(front.nginx_h2c())
        self.assertEqual(self.vless_ib()["streamSettings"]["tlsSettings"]["alpn"], ["h2", "http/1.1"])

    def test_refresh_keeps_the_h2c_socket_and_follows_the_version(self):
        """refresh ничего не решает заново: h2c-сокет остаётся, синтаксис — по версии nginx (обновили до 1.26 —
        ``http2 on;`` вместо устаревшего ``listen … http2``)."""
        self.tls_mode()
        from kaskad.site import ops as sops
        self.assertFalse(sops.vhost_refresh(self.w.runner).get("changed"))
        with mock.patch.object(nginx, "_version", return_value="1.26.3"):
            self.assertTrue(sops.vhost_refresh(self.w.runner)["changed"])
        text = self.vhost()
        self.assertIn("listen unix:%s proxy_protocol;\n    listen unix:%s proxy_protocol;" % (
            front.sock_path(), front.h2c_path()), text)
        self.assertIn("    http2 on;\n", text)
        self.assertNotIn(" http2 proxy_protocol", text)


class H2cRenderTest(TlsWorld, CliGwCase):
    def test_the_lines_by_the_version_of_nginx(self):
        sock, h2c = "/run/kaskad-vless/site.sock", "/run/kaskad-vless/site-h2.sock"
        for version, listen, on in (("1.22.1", "listen unix:%s http2 proxy_protocol;" % h2c, False),   # Debian 12
                                    ("1.24.0", "listen unix:%s http2 proxy_protocol;" % h2c, False),   # Ubuntu 24.04
                                    ("1.25.1", "listen unix:%s proxy_protocol;" % h2c, True),
                                    ("1.26.3", "listen unix:%s proxy_protocol;" % h2c, True),          # Debian 13
                                    (None, "listen unix:%s http2 proxy_protocol;" % h2c, False)):      # not known
            text = nginx.render(DOMAIN, SECRET, version=version, ipv6=True, reject80=True, behind=sock, h2c=h2c)
            self.assertIn("    listen unix:%s proxy_protocol;\n    %s\n" % (sock, listen), text, version)
            self.assertEqual("http2 on;" in text, on, version)
            for gone in ("listen 443", "ssl_certificate", "ssl_reject_handshake"):
                self.assertNotIn(gone, text, version)
            # no h2c — the vhost of before byte for byte; h2c without ``behind`` — nothing (nginx on 443 has h2 itself)
            self.assertEqual(nginx.render(DOMAIN, SECRET, version=version, ipv6=True, reject80=True, behind=sock),
                             text.replace("\n    " + listen, "").replace("\n    http2 on;", ""), version)
            self.assertEqual(nginx.render(DOMAIN, SECRET, version=version, ipv6=True, h2c=h2c),
                             nginx.render(DOMAIN, SECRET, version=version, ipv6=True), version)

    def test_both_sockets_pass_real_nginx_test_when_available(self):
        """Настоящий ``nginx -t`` (tests/realbin.py): vhost за xray с h2c-сокетом по версии этого nginx. Нет nginx
        (Mac) — пропуск; на сервере — проверка."""
        import re
        import subprocess
        import tempfile
        from tests import realbin
        nginx_bin = realbin.nginx_path()
        if not nginx_bin:
            self.skipTest("SKIP нет nginx: vhost с h2c-сокетом не проверен настоящим nginx -t")
        res = subprocess.run([nginx_bin, "-v"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        found = re.search(r"nginx/(\d+\.\d+\.\d+)", res.stdout.decode("utf-8", "replace"))
        with tempfile.TemporaryDirectory(prefix="kaskad-nginx-") as work:
            text = nginx.render(DOMAIN, SECRET, version=found.group(1) if found else None, ipv6=False,
                                behind=os.path.join(work, "site.sock"), h2c=os.path.join(work, "site-h2.sock"))
            ok, out = realbin.nginx_check(text.replace("listen 80;", "listen 18080;"))
            self.assertTrue(ok, out[-1500:])
