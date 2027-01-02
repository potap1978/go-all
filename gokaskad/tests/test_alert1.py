"""ALERT-1 (11.11, owner: «Исправляй, зачем тревожить пользователей»): the alarms that cried for nothing or led nowhere —
the advice of the IP certificate (Н-61), the texts of what the panel answers with (Н-56), the thresholds of «Повторы TCP».
The certificate re-read (Н-62), the branch of its text and the domain (п. 1, 2, 5) are in tests/gw/test_hostmon.py,
tests/gw/test_collect_host.py, tests/gw/test_hostprobe.py, tests/ipcert/test_3318a_renew.py, tests/bot/test_monitor.py."""

import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANGS = ("ru", "en")
HEAD_W = 79                     # install.sh k3_menu_draw: w = cols > 80 ? 79 : cols - 1


def _cat(lang, part):
    with open(os.path.join(ROOT, "lib/kaskad/i18n/catalog", lang, part + ".json"), encoding="utf-8") as f:
        return json.load(f)


def _sh(lang, key):
    with open(os.path.join(ROOT, "lib/kaskad/i18n/sh/menu.%s.sh" % lang), encoding="utf-8") as f:
        m = re.search(r"^M_%s_%s='([^']*)'" % (lang, key), f.read(), re.M)
    return m.group(1)


class HostCertAdviceTest(unittest.TestCase):
    """Н-61: «…причина — 22; раздел «Сертификат для IP» веб-панели» — the panel has no such section, «причина — 22»
    reads as a cause, the header cut it at «разд…»."""

    def test_the_advice_leads_to_what_exists_and_fits_the_header(self):
        for lang in LANGS:
            adv = _cat(lang, "summary")["summary.advice.host_cert"]
            self.assertIn("kaskadctl ipcert status", adv, lang)
            self.assertIn({"ru": "пункт 22", "en": "item 22"}[lang], adv, lang)
            for bad in ("раздел", "веб-панел", "причина — 22", "section", "web panel", "cause — 22"):
                self.assertNotIn(bad, adv, (lang, bad))
            # the header: «  <advice> · подробно — 21» in w − 2 columns (k3_head_lines), one problem or more
            for tail in (_sh(lang, "MM_H_DETAILS"), _sh(lang, "MM_H_MORE") % 9):
                self.assertLessEqual(len(adv), HEAD_W - 2 - len(" · " + tail), (lang, tail))


class ServedCertTextsTest(unittest.TestCase):
    """Н-56: «Домен: не задан (всё на самоподписанном сертификате узла)» while the panel answers with Let's Encrypt for
    the IP — `site status`, `panel status`, the lead of «Настройки → Домен и сайт» say what is served in fact."""

    def doc(self, **kw):
        d = {"domain": None, "cert": {"kind": "selfsigned", "not_after": "2036-11-08T10:00:00Z"}, "port80": {},
             "site": {}, "use": {}, "panel_cert": {"kind": "ip", "name": "192.0.2.10", "until": "2026-11-18T09:37:00Z"},
             "node_kinds": ["sstp", "ocserv"]}
        d.update(kw)
        return d

    def test_site_status_says_what_the_panel_answers_with(self):
        from kaskad import i18n
        from kaskad.site import cli
        with i18n.use_lang("ru"):
            text = "\n".join(cli.status_lines(self.doc()))
            self.assertNotIn("всё на самоподписанном", text)
            self.assertIn("Панель и страницы пользователей: Let's Encrypt для IP-адреса 192.0.2.10 (до 18.11.2026)", text)
            self.assertIn("На самоподписанном сертификате узла: SSTP, OpenConnect (до 08.11.2036)", text)
            self.assertNotIn("Сертификат: самоподписанный узла", text)       # «the» certificate — no more
            text = "\n".join(cli.status_lines(self.doc(panel_cert={"kind": "node", "until": "2036-11-08T10:00:00Z"},
                                                       node_kinds=[])))
            self.assertIn("Панель и страницы пользователей: самоподписанный сертификат узла (до 08.11.2036)", text)
            text = "\n".join(cli.status_lines(self.doc(panel_cert=None, node_kinds=[])))   # the open mode off
            self.assertIn("Сертификат: самоподписанный узла", text)
        with i18n.use_lang("en"):
            text = "\n".join(cli.status_lines(self.doc()))
            self.assertIn("Let’s Encrypt for the IP address 192.0.2.10", text)
            self.assertNotIn("everything is on the server’s self-signed", text)

    def test_the_texts_of_before_are_gone(self):
        for lang in LANGS:
            self.assertNotIn({"ru": "самоподписанн", "en": "self-signed"}[lang],
                             _cat(lang, "site_cli")["site_cli.status.no_domain"], lang)
        for lang in LANGS:
            with open(os.path.join(ROOT, "lib/kaskad/panel/static/i18n-%s.js" % lang), encoding="utf-8") as f:
                js = f.read()
            lead = re.search(r'^  "site\.lead": "(.*)",$', js, re.M).group(1)
            self.assertNotIn({"ru": "самоподписанн", "en": "self-signed"}[lang], lead, lang)
            for k in ("site.leadNode", "site.leadIp", "site.leadIpNode"):
                self.assertIn('"%s":' % k, js, (lang, k))
        with open(os.path.join(ROOT, "lib/kaskad/panel/static/app.js"), encoding="utf-8") as f:
            app = f.read()
        self.assertIn('U.sec(t("site.title"), siteLead(s)', app)
        self.assertIn("j.panel_cert", app)


if __name__ == "__main__":
    unittest.main()


from kaskad import state                                                           # noqa: E402
from kaskad.gw import exits, live, xray                                            # noqa: E402
from tests.fakes_nft import F443, save_state                                       # noqa: E402
from tests.test_gw_integration import RealAdapterCase                              # noqa: E402


class XrayNotNeededTest(RealAdapterCase):
    """Н-70 (stand 11.11): the last SOCKS5 device deleted — ``xray.apply`` stops xray (nothing draws an inbound), and
    the live doc said «Не работает: xray шлюза» on a healthy node for good. The live doc and ``gw status`` now ask
    the same ``xray.needed``."""

    def live_doc(self):
        return live.Live().full(state.load(), self.w.runner, {}, {}, exits.pool(self.w.runner),
                                now=1791190000.0)["gateway"]

    def test_the_last_socks5_device_gone_is_no_fault(self):
        save_state([F443])
        self.ok("gw", "enable")
        self.ok("gw", "inbound", "install", "socks5")
        self.ok("gw", "user", "add", "Мама")
        d = self.add_device_socks5()
        self.assertTrue(self.w.sysd.units[xray.UNIT]["active"])
        gw = self.live_doc()
        self.assertTrue(gw["services"]["xray"])
        self.ok("gw", "device", "del", d["id"])
        self.assertFalse(self.w.sysd.units[xray.UNIT]["active"])                    # stopped by design
        gw = self.live_doc()
        self.assertIsNone(gw["services"]["xray"])
        self.assertEqual([i for i in gw["issues"] if i["kind"] == "gw_service"], [])
        rc, out, _ = self.run_cli("gw", "status")
        self.assertIn("xray: остановлен — не нужен", out)
        self.assertNotIn("xray: не работает", out)

    def test_xray_needed_and_down_still_cries(self):
        save_state([F443])
        self.ok("gw", "enable")
        self.ok("gw", "inbound", "install", "socks5")
        self.ok("gw", "user", "add", "Мама")
        self.add_device_socks5()
        self.w.sysd.units[xray.UNIT]["active"] = False                              # crashed
        gw = self.live_doc()
        self.assertFalse(gw["services"]["xray"])
        self.assertEqual(len([i for i in gw["issues"] if i["kind"] == "gw_service"]), 1)
        rc, out, _ = self.run_cli("gw", "status")
        self.assertIn("xray: не работает", out)

    def add_device_socks5(self):
        rc, doc, err = self.run_json("gw", "device", "add", "Мама", "ПК", "--access", "socks5", "--route", "direct",
                                     "--direct-ok")
        self.assertEqual(rc, 0, err)
        return doc.get("device") or doc


import argparse                                                                    # noqa: E402
import io                                                                          # noqa: E402
from unittest import mock                                                          # noqa: E402

from kaskad.i18n import use_lang                                                   # noqa: E402
from kaskad.ipcert import cli as icli, ops as ipops                                # noqa: E402
from tests.helpers import zone                                                     # noqa: E402

BUSY = {"ru": "Порт 80/tcp занят: python3 (pid 9). Let's Encrypt проверяет адрес только через порт 80, а Kaskad "
              "чужие службы не останавливает. Освободите TCP 80 и запустите kaskadctl ipcert issue.",
        "en": "Port 80/tcp is in use: python3 (pid 9). Let’s Encrypt checks the address only through port 80, and "
              "Kaskad doesn’t stop other services. Free TCP 80 and run kaskadctl ipcert issue."}


class IpcertStatusStuckTest(unittest.TestCase):
    """Н-68 (stand 11.11): the renewal failed (port 80 taken) — ``ipcert status`` said «скоро продлится» and «Работаем
    на своём сертификате», while Let's Encrypt's was still served; the journal of the service had no reason."""

    def doc(self, lang, **kw):
        d = {"state": "expiring", "ip": "192.0.2.10", "for_ip": "192.0.2.10", "not_after": "2026-11-12T13:41:00Z",
             "hours_left": 18, "staging": False, "needed": True, "timer": True, "timer_state": "on", "serving": True,
             "domain": None, "port": 59850,
             "last_try": {"ok": False, "at": "2026-11-11T19:00:00Z", "reason": "port80", "text": BUSY[lang]}}
        d.update(kw)
        return d

    def test_a_failed_renewal_is_said_so(self):
        for lang, title, serve in (("ru", "Сертификат Let's Encrypt на IP: не продлевается — последняя попытка не удалась",
                                    "Пока панель по адресу отдаёт этот сертификат; не продлится до "),
                                   ("en", "Let’s Encrypt IP certificate: not renewing — the last try failed",
                                    "For now the panel serves this certificate at the address; not renewed by ")):
            with use_lang(lang), zone("UTC"):
                lines = icli._status_lines(self.doc(lang))
            text = "\n".join(lines)
            self.assertTrue(lines[0].startswith(title), lines[0])
            self.assertIn(serve, text)
            self.assertIn("kaskadctl ipcert issue", text)
            self.assertNotIn("скоро продлится", text)
            for wrong in ("Работаем на своём", "keeps its own"):
                self.assertNotIn(wrong, text)

    def test_own_certificate_when_nothing_is_served(self):
        with use_lang("ru"), zone("UTC"):
            text = "\n".join(icli._status_lines(self.doc("ru", serving=False, state="expired", hours_left=0)))
        self.assertIn("истёк", text)
        self.assertIn("свой сертификат узла — браузер предупредит один раз", text)

    NOW = 1794426060.0                                     # 2026-11-11T19:41:00Z: 18 h before not_after of doc()

    def test_a_renewal_not_yet_tried_in_the_tone_of_health(self):
        """Н-76 (stand r11): 18 h left, no try since this certificate — health «продление не запускалось после выпуска»,
        ``ipcert status`` «скоро продлится»: one state, two tones. Now the same: «ещё не запускалось» and how to renew;
        «скоро продлится» — only where health is quiet (≥ 48 h, a try in the window of the renewal)."""
        old_try = {"ok": True, "at": "2026-11-05T19:00:00Z"}
        for lang, word, now_line in (("ru", "кончается, а продление ещё не запускалось", "Продлить сейчас — kaskadctl ipcert issue"),
                                     ("en", "expiring, and no renewal has run yet", "Renew now — kaskadctl ipcert issue")):
            with use_lang(lang), zone("UTC"):
                for kw in ({"last_try": old_try}, {"last_try": None, "hours_left": 30}):
                    lines = icli._status_lines(self.doc(lang, **kw), now=self.NOW)
                    self.assertTrue(lines[0].endswith(": " + word), lines[0])
                    self.assertTrue([x for x in lines if x.startswith(now_line)], lines)
                    self.assertFalse([x for x in lines if "Пока панель" in x or "For now" in x], lines)
        with use_lang("ru"), zone("UTC"):
            soon = "Сертификат Let's Encrypt на IP: скоро продлится"
            self.assertEqual(icli._status_lines(self.doc("ru", last_try=old_try, hours_left=60), now=self.NOW)[0], soon)
            fresh = {"ok": True, "at": "2026-11-11T12:00:00Z"}                  # a try in the window, after the start
            lines = icli._status_lines(self.doc("ru", last_try=fresh), now=self.NOW)
            self.assertEqual(lines[0], soon)
            self.assertFalse([x for x in lines if x.startswith("Продлить сейчас")], lines)

    def test_no_timer_is_not_renewing_soon(self):
        """Н-76: the timer off — health «продление не идёт: таймер выключен», the line of the timer «продления не будет»;
        the title does not say «скоро продлится» above it."""
        for lang, word in (("ru", "не продлевается — таймер продления не включён"),
                           ("en", "not renewing — the renewal timer is not on")):
            with use_lang(lang), zone("UTC"):
                for st in ("off", "none"):
                    lines = icli._status_lines(self.doc(lang, last_try=None, hours_left=60, timer_state=st,
                                                        timer=st == "off"), now=self.NOW)
                    self.assertTrue(lines[0].endswith(": " + word), lines[0])

    def test_with_the_domain_a_quiet_line(self):                                   # Н-69: ipcert status too
        for lang, want in (("ru", "Панель на домене example.com от него не зависит: сертификат IP нужен только для "
                                  "входа по адресу https://192.0.2.10:59850."),
                           ("en", "The panel on the domain example.com does not depend on it: the IP certificate is "
                                  "only for entering by the address https://192.0.2.10:59850.")):
            with use_lang(lang), zone("UTC"):
                lines = icli._status_lines(self.doc(lang, domain="example.com"))
            self.assertIn(want, lines)
            self.assertFalse([x for x in lines if "браузер" in x or "browser" in x], lines)

    def test_status_knows_the_domain(self):
        with mock.patch("kaskad.panel.conf.site_cert", return_value=("example.com", "PEM", "KEY")), \
                mock.patch("kaskad.panel.conf.load", return_value={"public": {"on": True, "port": 59850}}):
            self.assertEqual(ipops._panel_view(), {"domain": "example.com", "port": 59850})
        with mock.patch("kaskad.panel.conf.site_cert", side_effect=OSError("boom")):
            self.assertEqual(ipops._panel_view(), {"domain": None, "port": None})

    def tick(self, res, quiet):
        err, out = io.StringIO(), io.StringIO()
        with mock.patch.object(ipops, "tick", return_value=res), mock.patch("sys.stderr", err), \
                mock.patch("sys.stdout", out), mock.patch("kaskad.sysrun.default_runner", return_value=None), \
                use_lang("ru"):
            rc = icli.cmd_tick(argparse.Namespace(quiet=quiet, json=False))
        return rc, err.getvalue(), out.getvalue()

    def test_the_timer_leaves_the_reason_in_the_journal(self):
        rc, err, out = self.tick({"ok": False, "action": "failed", "reason": "port80", "text": BUSY["ru"]}, True)
        self.assertEqual(rc, 1)
        self.assertEqual(err, "Сертификат на IP не продлён: %s\n" % BUSY["ru"])
        rc, err, out = self.tick({"ok": False, "action": "none", "why": "нет адреса"}, True)
        self.assertEqual(err, "Сертификат на IP не продлён: нет адреса\n")
        tok = "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw2"
        rc, err, out = self.tick({"ok": False, "action": "failed", "reason": "server", "text": "сбой: " + tok}, True)
        self.assertTrue(err.startswith("Сертификат на IP не продлён: сбой: "), err)
        self.assertNotIn(tok, err)                                                  # the journal gets no token
        rc, err, out = self.tick({"ok": True, "action": "none", "why": "valid"}, True)
        self.assertEqual((rc, err, out), (0, "", ""))
        rc, err, out = self.tick({"ok": False, "action": "none", "why": "нет адреса"}, False)
        self.assertIn("нет адреса", out + err)
        self.assertNotIn("Продлевать нечего", out + err)

    def test_no_refusal_claims_the_own_certificate(self):
        for lang in LANGS:
            cat = _cat(lang, "ipcert")
            for key in ("ipcert.port80.busy", "ipcert.err.challenge", "ipcert.err.limit", "ipcert.err.limit_when",
                        "ipcert.err.private", "ipcert.err.profile"):
                self.assertNotRegex(cat[key], "своём сертификате|own certificate", key)
            self.assertIn("kaskadctl ipcert issue", cat["ipcert.port80.busy"])


from kaskad import summary as ksummary                                             # noqa: E402
from kaskad.gw import hostmon as H, hostprobe                                      # noqa: E402
from kaskad.ipcert import store as ipstore                                         # noqa: E402
from kaskad.panel import conf as pconf                                             # noqa: E402
from tests.gw.test_hostmon import Node                                             # noqa: E402
from tests.ipcert.test_ipcert import IpCase                                        # noqa: E402

IP_ALARM = "Сертификат для IP-адреса"


class IpCertWithDomainEverywhereTest(IpCase):
    """Н-69 (stand 11.11, C3): the domain's valid certificate serves the panel, the IP one of the quick setup has 18 h
    left and its renewal failed — red «Сертификат для IP-адреса кончается через 18 ч» was in the four places: «Обзор»
    of the panel (live.json: the light and the issues), the header of the SSH menu and item 21 (``summary``: the
    issues of live.json), item 22 (``host health``: the light). All four are fed by ``hostprobe._certs`` → ``hostmon``:
    the chain is run here with the real probe, the control case (no domain) still cries."""

    def chain(self, domain):
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        ipstore.note_try(False, "port80", BUSY["ru"])
        real = ipstore.status
        dom = ("example.com", "CRT", "KEY") if domain else None
        with mock.patch.object(ipstore, "status", lambda ip=None: dict(real(ip), state="expiring", hours_left=18.0)), \
                mock.patch.object(pconf, "site_cert", return_value=dom):
            certs = hostprobe._certs({})
        node = Node()
        node.tick(hour=True, certs=certs)
        light = H.light(node.st, "ru")                                              # 22 and «Обзор»: the light
        doc = live.Live().full(state.load(), self.runner, {}, {"host": light}, [], now=1791190000.0)
        with mock.patch.object(ksummary, "_live", return_value=(doc, 1.0)), \
                mock.patch("kaskad.gw.model.enabled", return_value=True), \
                mock.patch.object(hostprobe, "read_health", return_value=(light, "collector")):
            summ = ksummary.summary()                                               # the header and 21
        return light, doc["gateway"], summ

    def texts(self, light, gw, summ):
        return {"22": [t["text"] for t in light["top"]] + [H.say(a["msg"], "ru") for a in light["alarms"]],
                "live": [i["detail"] for i in gw["issues"]],
                "summary": [p["detail"] for p in summ["problems"]] + ksummary.text_lines(summ)}

    def test_no_domain_it_cries_everywhere(self):
        light, gw, summ = self.chain(domain=False)
        self.assertEqual(light["level"], "crit")
        self.assertEqual(summ["host"], {"level": "crit"})
        for where, got in self.texts(light, gw, summ).items():
            self.assertTrue([t for t in got if IP_ALARM in t], (where, got))

    def test_with_the_domain_nowhere(self):
        light, gw, summ = self.chain(domain=True)
        self.assertNotEqual(light["level"], "crit")
        self.assertEqual(light["alarms"], [])
        self.assertNotEqual(summ["host"], {"level": "crit"})
        for where, got in self.texts(light, gw, summ).items():
            self.assertFalse([t for t in got if IP_ALARM in t or "ipcert" in t], (where, got))


def _panel_word(lang, key):
    with open(os.path.join(ROOT, "lib/kaskad/panel/static/i18n-%s.js" % lang), encoding="utf-8") as f:
        return re.search(r'^\s*"%s": "([^"]*)"' % re.escape(key), f.read(), re.M).group(1)


class HostAdviceWordsTest(unittest.TestCase):
    """ALERT-1, from п. 7: the advice of the site's certificate named a «Сайт» section the panel has not — it is
    «Настройки → Домен и сайт» (its words are taken from the panel's own catalogs); the clock's advice said that TLS and
    Reality break at any wrong time — it says from how many seconds what breaks (hostmon.CLOCK_WARN)."""

    def test_the_site_certificate_points_to_the_real_section(self):
        for lang in LANGS:
            where = "%s → %s" % (_panel_word(lang, "nav.settings"), _panel_word(lang, "site.title"))
            text = _cat(lang, "gw_host")["gw_host.advice.cert"]
            self.assertIn(where, text)
            self.assertIn("19", text)
            self.assertNotIn("«Сайт»", text)
            self.assertNotIn("“Site”", text)

    def test_the_clock_says_from_where_it_breaks(self):
        for lang, want in (("ru", "от 30 с"), ("en", "from 30 s")):
            text = _cat(lang, "gw_host")["gw_host.advice.clock"]
            self.assertIn(want, text)
            self.assertIn("timedatectl set-ntp true", text)
            self.assertNotRegex(text, "ломаются TLS и Reality|TLS and Reality break")
