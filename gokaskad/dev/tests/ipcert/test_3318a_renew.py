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

from kaskad.errors import KaskadError
from kaskad.gw import hostmon as H
from kaskad.gw import hostprobe
from kaskad.gw import sys as gsys
from kaskad.ipcert import ops, store
from kaskad.ipcert.http01 import Refusal
from kaskad.panel import conf
from tests.gw.test_hostmon import Node
from tests.ipcert.test_ipcert import IpCase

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
