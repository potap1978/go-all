"""3.3.7.18 часть А, п. 5 (R-3318a): «Сертификат для IP-адреса кончается через 0 ч · продление не идёт» — тик не дошёл до
записи попытки, и карточка не говорила почему.

* таймер выключен (его делает только удачный выпуск; ``enable`` упал; убран) — ``timer_state`` по ссылке в
  timers.target.wants, карточка «таймер выключен»; ``update units`` после обновления включает его сам
  (``heal_timer``), неудачный ручной ``ipcert issue`` при сертификате — тоже;
* открытый режим выключен — сертификат не нужен: тревоги нет (раньше «0 ч — не идёт» навсегда);
* тик упал раньше попытки (адрес не определился, сбой на диске/ключе) — попытка записана, причина в карточке;
* причина снаружи (порт 80 закрыт) — текст говорит, что сделать."""

import os
from unittest import mock

from kaskad import util
from kaskad.errors import KaskadError
from kaskad.gw import hostmon as H
from kaskad.gw import hostprobe
from kaskad.gw import sys as gsys
from kaskad.ipcert import ops, store
from kaskad.ipcert.http01 import Refusal
from kaskad.panel import conf
from tests.gw.test_hostmon import Node
from tests.ipcert.test_ipcert import IP, IpCase

WANTS = "timers.target.wants"


def link_timer():
    d = os.path.join(os.path.dirname(gsys.unit_path(ops.TIMER)), WANTS)
    os.makedirs(d, exist_ok=True)
    os.symlink(gsys.unit_path(ops.TIMER), os.path.join(d, ops.TIMER))


def ip_cert(**kw):
    return dict({"what": "ip", "hours_left": 20.0, "state": "expiring", "renew_left_h": 72, "try_ok": None,
                 "try_at": None, "reason": None}, **kw)


def card(c):
    node = Node()
    node.tick(hour=True, certs=[c])
    return node.rs("cert")["find"]["key"], H.light(node.st, "ru")["top"][0]["text"]


class TimerTest(IpCase):
    def test_the_state_of_the_timer_by_its_link(self):
        self.assertEqual(ops.timer_state(), "none")
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()                                                  # the fake systemctl makes no link
        self.assertEqual(ops.timer_state(), "off")
        self.assertEqual(ops.status(self.runner)["timer_state"], "off")
        link_timer()
        self.assertEqual(ops.timer_state(), "on")

    def test_update_units_switches_it_on(self):
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        os.unlink(gsys.unit_path(ops.TIMER))                          # removed by hand / never made
        with mock.patch.object(ops, "ensure_units") as ens:
            self.assertTrue(ops.heal_timer(self.runner))
        ens.assert_called_once_with(self.runner)
        with mock.patch.object(ops, "ensure_units") as ens, mock.patch.object(ops, "timer_state", return_value="on"):
            self.assertFalse(ops.heal_timer(self.runner))             # on — nothing
        conf.save({"schema": 1, "public": {"on": False}})
        with mock.patch.object(ops, "ensure_units") as ens:
            self.assertFalse(ops.heal_timer(self.runner))             # not needed — nothing
        ens.assert_not_called()

    def test_a_timer_switched_off_stays_off(self):
        # REV-3318a П10: ``update units`` runs at every start of the daemons — a timer there and off is the owner's
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        self.assertEqual(ops.timer_state(), "off")
        with mock.patch.object(ops, "ensure_units") as ens:
            self.assertFalse(ops.heal_timer(self.runner))
        ens.assert_not_called()

    def test_a_refused_issue_keeps_the_timer(self):
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        os.unlink(gsys.unit_path(ops.TIMER))
        with mock.patch.object(ops, "_issue", side_effect=Refusal("challenge", "порт 80 закрыт")), \
                mock.patch.object(ops, "ensure_units") as ens:
            with self.assertRaises(Refusal):
                ops.issue(self.runner, force=True, crypto=self.crypto)
        ens.assert_called_once_with(self.runner)


class FirstIssueRetryTest(IpCase):
    """3.3.7.26 (stand 3.3.7.25: «Нужен сейчас: да · таймер продления: нет»): the first issue failed — no certificate,
    no timer, never tried again (Happ/Karing users of the address kept the self-signed one). Now the failure makes the
    timer (twice a day — the backoff; a limit's ``retry_after`` respected by ``issue``) and says so in the journal; a
    node of before gets it from ``update units``; not needed, never tried, removed by the owner — nothing."""

    def refused(self):
        with mock.patch.object(ops, "_issue", side_effect=Refusal("challenge", "порт 80 закрыт")), \
                mock.patch.object(util, "log_action") as log:
            with self.assertRaises(Refusal):
                ops.issue(self.runner, ip=IP, crypto=self.crypto)
        return [c.args[0] for c in log.call_args_list]

    def test_a_failed_first_issue_makes_the_timer_and_says_so(self):
        self.runner.on(["systemctl"], (0, "", ""))
        self.assertIsNone(store.info())
        self.assertEqual(ops.timer_state(), "none")
        logs = self.refused()
        self.assertTrue(os.path.exists(gsys.unit_path(ops.TIMER)))
        self.assertTrue(ops.status(self.runner)["timer"])
        self.assertIn("IPCERT: сертификата на IP ещё нет, выпуск не удался — следующая попытка сама, по таймеру "
                      "kaskad-ipcert.timer (раз в 12 ч)", logs)
        link_timer()
        self.assertNotIn("IPCERT: сертификата на IP ещё нет", "".join(self.refused()))   # the timer's own try: no line
        with mock.patch.object(ops, "issue") as iss:                  # the timer tries again: the certificate is none
            ops.tick(self.runner)
        iss.assert_called_once()

    def test_not_needed_no_timer(self):
        conf.save({"schema": 1, "public": {"on": False}})
        with mock.patch.object(ops, "ensure_units") as ens:
            self.refused()
        ens.assert_not_called()

    def test_update_units_makes_it_for_a_node_that_failed_before(self):
        with mock.patch.object(ops, "ensure_units") as ens:
            self.assertFalse(ops.heal_timer(self.runner))             # never tried: nothing
            store.note_try(True)
            self.assertFalse(ops.heal_timer(self.runner))             # no failure on record: nothing
            store.note_try(False, "challenge", "порт 80 закрыт")
            with mock.patch.object(util, "log_action") as log:
                self.assertTrue(ops.heal_timer(self.runner))
            self.assertIn("следующая попытка сама", log.call_args[0][0])
            ens.assert_called_once_with(self.runner)
            store.purge()                                             # ``ipcert remove``: the owner's — nothing
            self.assertFalse(ops.heal_timer(self.runner))
        ens.assert_called_once_with(self.runner)

    def test_update_units_never_arms_it_after_a_private_address(self):
        """REV-26-rest F6: a refusal of ``check_ip`` (a private address, or none) contacts no Let's Encrypt and makes no
        timer (``_arm_after_refusal``); ``update units`` armed one for it all the same."""
        self.runner.on(["systemctl"], (0, "", ""))
        with mock.patch.object(util, "log_action"), self.assertRaises(Refusal) as cm:
            ops.issue(self.runner, ip="10.0.0.5", crypto=self.crypto)
        self.assertEqual(cm.exception.reason, "private")
        self.assertEqual((store.meta().get("last_try") or {}).get("reason"), "private")
        self.assertFalse(ops.heal_timer(self.runner))
        self.assertEqual(ops.timer_state(), "none")


class TickRecordsTest(IpCase):
    def test_an_address_not_found_is_a_try(self):
        # REV-3318a З9: the address not found (the network, the probe) — «net» and what happened, not «private»
        with mock.patch.object(ops, "public_ip", side_effect=KaskadError("нет адреса")):
            res = ops.tick(self.runner)
        self.assertFalse(res["ok"])
        lt = store.meta()["last_try"]
        self.assertEqual((lt["ok"], lt["reason"]), (False, "net"))
        self.assertIn("не удалось узнать внешний IP-адрес сервера (нет адреса)", lt["text"])
        with mock.patch.object(ops, "public_ip", side_effect=Refusal("private", "адрес 10.0.0.5 не публичный")):
            ops.tick(self.runner)
        lt = store.meta()["last_try"]
        self.assertEqual((lt["reason"], lt["text"]), ("private", "адрес 10.0.0.5 не публичный"))

    def test_a_failure_on_the_server_is_a_try(self):
        with mock.patch.object(ops, "_issue", side_effect=OSError(28, "No space left on device")), \
                mock.patch.object(ops.kcrypto, "Openssl", return_value=self.crypto):
            res = ops.tick(self.runner)
        self.assertEqual((res["action"], res["reason"]), ("failed", "server"))
        lt = store.meta()["last_try"]
        self.assertEqual((lt["ok"], lt["reason"]), (False, "server"))
        self.assertIn("No space left on device", lt["text"])
        with mock.patch.object(ops, "issue", side_effect=TypeError("boom")):
            res = ops.tick(self.runner)                               # never dies silently
        self.assertEqual(res["action"], "failed")
        self.assertIn("boom", store.meta()["last_try"]["text"])


class ProbeTest(IpCase):
    def test_not_needed_no_alarm_needed_with_timer_and_text(self):
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        store.note_try(False, "something_new", "x" * 500)
        got = hostprobe._certs({})
        self.assertEqual([c["what"] for c in got], ["ip"])
        self.assertEqual(got[0]["timer"], "off")
        self.assertEqual(got[0]["try_text"], "x" * hostprobe.TRY_TEXT_MAX)
        conf.save({"schema": 1, "public": {"on": False}})            # the open mode off: nobody uses it
        self.assertEqual(hostprobe._certs({}), [])

    def test_the_panel_on_the_domain_no_alarm_of_the_ip(self):
        """ALERT-1 п. 5: the domain's valid certificate serves the panel and the links (``conf.site_cert``) — the IP one
        of the quick setup left on disk, renewal failing, says nothing anywhere (the light, the problems, the header, the
        bot: all from this list); the renewal itself goes on while the open mode is on (old links by the address)."""
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        store.note_try(False, "challenge", "порт 80 закрыт")
        self.assertEqual([c["what"] for c in hostprobe._certs({})], ["ip"])
        with mock.patch.object(conf, "site_cert", return_value=("example.com", "CRT", "KEY")):
            self.assertEqual(hostprobe._certs({}), [])
            self.assertTrue(ops.needed())                             # not «зря»: the address keeps its certificate
        with mock.patch.object(conf, "site_cert", side_effect=RuntimeError("broken")):
            self.assertEqual([c["what"] for c in hostprobe._certs({})], ["ip"])     # not known — as before


class CardTest(IpCase):
    def test_the_card_says_why(self):
        key, text = card(ip_cert(hours_left=0.0, state="expired", timer="off"))
        self.assertEqual(key, "gw_host.find.cert_ip.crit_notimer")
        self.assertIn("таймер kaskad-ipcert.timer выключен", text)
        self.assertIn("kaskadctl ipcert issue", text)
        key, text = card(ip_cert(timer="on"))
        self.assertEqual(key, "gw_host.find.cert_ip.crit_notry")
        self.assertIn("продление не запускалось", text)
        node = Node()
        key, text = card(ip_cert(timer="on", try_ok=False, try_at=node.now + 10.0, reason="challenge"))
        self.assertIn("откройте TCP 80 снаружи", text)                 # outside: what to do
        key, text = card(ip_cert(try_ok=False, try_at=node.now + 10.0, reason="odd", try_text="сбой на сервере"))
        self.assertTrue(text.endswith("продление не удалось: сбой на сервере"), text)
        key, _ = card(ip_cert(try_ok=False, try_at=node.now + 10.0, reason="odd"))
        self.assertEqual(key, "gw_host.find.cert_ip.crit_noreason")     # as before: a failure without words

    def test_the_general_reasons_say_the_try_itself(self):
        # REV-3318a З9: «server», «private», «net» — the words of the try (which disk, which address), not the general
        node = Node()
        for code, said in (("server", "сбой на сервере при выпуске: No space left on device"),
                           ("private", "Адрес 10.0.0.5 не публичный"),
                           ("net", "не удалось узнать внешний IP-адрес сервера (timeout)")):
            with self.subTest(code):
                _, text = card(ip_cert(try_ok=False, try_at=node.now + 10.0, reason=code, try_text=said))
                self.assertTrue(text.endswith("продление не удалось: " + said), text)
        _, text = card(ip_cert(try_ok=False, try_at=node.now + 10.0, reason="server"))
        self.assertIn("ошибка выпуска сертификата", text)                 # no text kept — the words as before
        _, text = card(ip_cert(try_ok=False, try_at=node.now + 10.0, reason="challenge", try_text="raw acme"))
        self.assertIn("откройте TCP 80 снаружи", text)                    # a reason with advice keeps its words

    def test_the_text_of_the_try_is_redacted(self):
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        store.note_try(False, "server", "token 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw2 failed")
        got = hostprobe._certs({})
        self.assertNotIn("AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw2", got[0]["try_text"])


class ServedTest(IpCase):
    """ALERT-1 п. 4 (Н-56): what the open mode answers with — from the files (``ipcert.store.status()`` for the IP)."""

    def test_the_ip_one_the_domain_one_the_node_one(self):
        from kaskad.panel import cli as pcli
        from kaskad.site import ops as sops
        self.assertEqual(conf.served_cert()["kind"], "node")
        self.assertIsNone(pcli._ip_cert_line())
        self.runner.on(["systemctl"], (0, "", ""))
        self.issue()
        got = conf.served_cert()
        self.assertEqual((got["kind"], got["name"], got["until"]), ("ip", "1.1.1.1", store.status()["not_after"]))
        self.assertIn("1.1.1.1", pcli._ip_cert_line())
        self.assertIn("Let's Encrypt", pcli._ip_cert_line())
        from tests.ipcert.fakeca import cert_pem
        with mock.patch.object(conf, "site_cert", return_value=("example.com", cert_pem(hours=2000), "KEY")):
            self.assertEqual(conf.served_cert()["kind"], "domain")
            self.assertIsNone(pcli._ip_cert_line())
        with mock.patch.object(conf, "site_cert", side_effect=RuntimeError("broken")):
            self.assertIsNone(conf.served_cert())                     # never raises
        with mock.patch.object(sops, "port80", return_value={"free": True, "who": ""}), \
                mock.patch.object(sops, "port443", return_value={"free": True, "who": "", "shared443": None}), \
                mock.patch.object(sops.acme, "have_certbot", return_value=False):
            doc = sops.status(self.runner)
        self.assertEqual(doc["panel_cert"]["kind"], "ip")
        self.assertEqual(doc["node_kinds"], [])                       # no SSTP / OpenConnect here
        conf.save({"schema": 1, "public": {"on": False}})
        with mock.patch.object(sops, "port80", return_value={"free": True, "who": ""}), \
                mock.patch.object(sops, "port443", return_value={"free": True, "who": "", "shared443": None}), \
                mock.patch.object(sops.acme, "have_certbot", return_value=False):
            self.assertIsNone(sops.status(self.runner)["panel_cert"])   # the open mode off: no line
