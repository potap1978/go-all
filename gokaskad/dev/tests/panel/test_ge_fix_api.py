"""Правки API «Групп» / «Всех выходов» по проверке (stand/logs/REV-groups-exits-api.md; бриф
BRIEF-fix-groups-exits-2026-11-03): слова причин очереди с их подробностями (З2), ожидание замка — без «попробуйте через
минуту» (п. 9), отпечаток ``exits`` — от того, что меняет ответ (п. 11)."""

import json
import os

from kaskad import paths
from kaskad.gw.probe import queue
from tests.panel.panelcase import PanelCase
from tests.panel.test_ge_speedq_api import QID, doc


class SpeedqWordsTest(PanelCase):
    def put(self, d):
        os.makedirs(os.path.dirname(queue.path()), exist_ok=True)
        with open(queue.path(), "w") as f:
            json.dump(d, f)

    def items(self):
        q = self.ok("GET", "/api/gw/speedtest")["queue"]
        self.assertEqual(q["id"], QID)
        return dict((x["id"], x) for x in q["items"])

    def test_the_upload_reason_with_its_details(self):
        # З2: «Соединение оборвалось ({what})» — подробность ↑ из up_why_args, без «{»
        d = doc()
        d["items"][0].update(up_why="read", up_why_args={"what": "ConnectionResetError"})
        d["items"].append({"id": "e-ffffffffff", "state": "done", "down": 40.0, "up": None, "up_why": "error",
                           "up_why_args": {"what": "ValueError"}})
        self.put(d)
        it = self.items()
        for eid, what in (("e-aaaaaaaaaa", "ConnectionResetError"), ("e-ffffffffff", "ValueError")):
            self.assertIn(what, it[eid]["up_why_text"])
            self.assertNotIn("{", it[eid]["up_why_text"])

    def test_waiting_for_the_lock_is_not_try_later(self):
        # п. 9: элемент очереди ждёт и повторяет сам — «ждёт: идёт другой тест», не «попробуйте через минуту»
        d = doc()
        d["items"][4].update(why="busy", until=None)
        d["items"].append({"id": "e-ffffffffff", "state": "failed", "why": "busy"})
        self.put(d)
        it = self.items()
        wait, failed = it["e-eeeeeeeeee"]["why_text"], it["e-ffffffffff"]["why_text"]
        self.assertTrue(wait)
        self.assertNotIn("через минуту", wait)
        self.assertNotEqual(wait, failed)                       # «не удалось — занято» (900 с) — прежние слова


class FingerprintTest(PanelCase):
    def test_exits_part_follows_what_changes_the_answer(self):
        # п. 11: metrics.db-wal пишется раз в минуту, а ответ GET /api/gw/exits (кэш по своим файлам) от него не
        # меняется — часть ``exits`` отпечатка тоже не должна
        a = self.ok("GET", "/api/gw/exits/fp")["parts"]["exits"]
        wal = paths.metrics_db() + "-wal"
        os.makedirs(os.path.dirname(wal), exist_ok=True)
        with open(wal, "wb") as f:
            f.write(b"x" * 4096)
        self.assertEqual(self.ok("GET", "/api/gw/exits/fp")["parts"]["exits"], a)
        st = paths.state()
        with open(st, "a") as f:
            f.write(" ")                                        # то, из чего сделан ответ, — меняет
        self.assertNotEqual(self.ok("GET", "/api/gw/exits/fp")["parts"]["exits"], a)
