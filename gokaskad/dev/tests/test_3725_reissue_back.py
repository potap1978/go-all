"""3.3.7.25 E-a (stand 3.3.7.23): a port or MTU set back by hand (``gw inbound set``, not «Вернуть прежние») to the
value the devices were issued with marked them «выдайте заново» again — the hard mark «не подключится» was false.

Now the mark keeps the value the device's file carries (``had``: the value before the change that first marked it);
an application whose port/MTU equals it takes that reason off (``reissue.mark`` with ``values``), «Что изменится» does
not list the device, the answer names nobody. A device issued meanwhile carries the new value: marked as before. A mark
of an older version (no ``had``) — unknown: kept until an issue."""

import json
import os
from unittest import mock

from kaskad import state
from kaskad.gw import model, ops, reissue
from kaskad.panel import userpage
from tests import test_r15_reissue as r15r
from tests.gwcase import GwCase
from tests.test_gw_hy2 import Hy2Case
from tests.test_gw_ops import CliGwCase
from tests.test_r15_settings import SettingsWorld

PORT0, MTU0 = 41023, 1280          # awg2 of the world: Телефон (wg, awg2), Роутер (awg2)


def tearDownModule():
    r15r.tearDownModule()


class BackByHandTest(SettingsWorld, CliGwCase):
    def marks(self):
        return reissue.load().get("awg2", {})

    def awg2(self):
        rec = model.inbound(state.load(), "awg2")
        return rec["port"], int(rec["params"]["MTU"])

    def test_the_port_set_back_takes_the_marks_off(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        self.assertEqual(sorted(self.marks()), sorted([self.dev["Телефон"], self.dev["Роутер"]]))
        for m in self.marks().values():
            self.assertEqual((m["what"], m["hard"], m["had"]), (["port"], True, {"port": PORT0}))
        plan = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, dry=True)
        self.assertEqual((plan["reissue"]["hard"], plan["reissue"]["soft"], plan["need_yes"]), ([], [], False))
        res = ops.inbound_settings(self.w.runner, "awg2", port=PORT0)          # nothing hard: no «yes» asked
        self.assertEqual(self.awg2()[0], PORT0)
        self.assertEqual(self.marks(), {})
        self.assertEqual(res["reissue"], [])
        self.assertNotIn("выда", res["text"])                                 # «применено», nobody to give again

    def test_two_changes_then_back(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        ops.inbound_settings(self.w.runner, "awg2", port=42500, yes=True)
        self.assertEqual(set(m["had"]["port"] for m in self.marks().values()), {PORT0})   # the first value stays
        ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(self.marks(), {})

    def test_the_mtu_set_back(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", mtu=1300)
        self.assertEqual(set(tuple(m["what"]) for m in self.marks().values()), {("mtu",)})
        ops.inbound_settings(self.w.runner, "awg2", mtu=MTU0)
        self.assertEqual(self.awg2()[1], MTU0)
        self.assertEqual(self.marks(), {})

    def test_a_device_issued_meanwhile_is_marked(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        ops.issue(self.w.runner, self.dev["Роутер"], inbound="awg2")          # its file carries 41999 now
        plan = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, dry=True)
        self.assertEqual([d["id"] for d in plan["reissue"]["hard"]], [self.dev["Роутер"]])
        self.assertTrue(plan["need_yes"])
        res = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(sorted(self.marks()), [self.dev["Роутер"]])
        r = self.marks()[self.dev["Роутер"]]
        self.assertEqual((r["what"], r["hard"], r["had"], r["by"]), (["port"], True, {"port": 41999}, res["id"]))
        self.assertEqual([d["id"] for d in res["reissue"]], [self.dev["Роутер"]])
        self.assertIn("Роутер", res["text"])
        self.assertNotIn("Телефон", res["text"])

    def test_the_port_back_the_mtu_stays_and_undo_brings_the_mark_back(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", port=41999, mtu=1300, yes=True)
        full = dict(self.marks())
        res = ops.inbound_settings(self.w.runner, "awg2", port=PORT0)          # soft only now: no «yes»
        for i, m in self.marks().items():
            self.assertEqual((m["what"], m["hard"], m["had"], m["by"]), (["mtu"], False, {"mtu": MTU0}, res["id"]))
            self.assertEqual(m["was"]["what"], ["port", "mtu"])
        self.assertEqual(res["reissue"], [])                                   # the soft marks stay from before
        ops.inbound_settings_undo(self.w.runner, "awg2")                        # back to 41999: the full mark again
        self.assertEqual(self.awg2(), (41999, 1300))
        for i, m in self.marks().items():
            self.assertEqual((m["what"], m["hard"], m["had"]), (full[i]["what"], True, {"port": PORT0, "mtu": MTU0}))

    def test_undo_of_a_set_back_marks_again_and_a_second_set_back_takes_it_off(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(self.marks(), {})
        undo = ops.inbound_settings_undo(self.w.runner, "awg2", yes=True)     # 41999 again: their files carry 41023
        self.assertEqual(self.awg2()[0], 41999)
        self.assertEqual(sorted(d["id"] for d in undo["reissue"]), sorted(self.marks()))
        for m in self.marks().values():
            self.assertEqual((m["what"], m["hard"], m["had"]), (["port"], True, {"port": PORT0}))
        ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(self.marks(), {})

    def test_a_mark_of_an_older_version_is_kept(self):
        self.world()
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        with reissue._locked():                                                # as 3.3.7.24 wrote it: no «had»
            marks = reissue.load()
            for m in marks["awg2"].values():
                m.pop("had")
            reissue._save(marks)
        ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(sorted(self.marks()), sorted([self.dev["Телефон"], self.dev["Роутер"]]))
        for m in self.marks().values():
            self.assertEqual((m["what"], m["hard"]), (["port"], True))
            self.assertNotIn("had", m)                                         # still unknown

    def test_the_other_protocol_is_not_touched(self):
        self.world()
        ops.inbound_settings(self.w.runner, "wg", port=51999, yes=True)
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(self.marks(), {})
        self.assertEqual(list(reissue.load()["wg"]), [self.dev["Телефон"]])


class FetchedThenBackTest(SettingsWorld, CliGwCase):
    """REV-25-ui С-1: «Показать» on /p/ and the subscription (``ops.issue`` with ``mark=False``) give the settings of now
    with no «выдали» — the mark stays, but the device may have taken the new port. Its ``had`` goes (unknown): the port
    set back by hand names it again, as before 3.3.7.25, instead of a silently broken device."""

    def user(self, name):
        st = state.load()
        return model.find_user(st, model.get_device(st, self.dev[name])["user"])

    def show(self, name):
        """«Показать» on the person's page: every device and protocol of the user (panel/userpage.build_keys)."""
        self.assertIsNotNone(userpage.build_keys(self.user(name), "t" * 32, self.w.runner))

    def test_wg_shown_then_the_port_set_back_still_names_the_phone(self):
        self.world()
        p0 = model.inbound(state.load(), "wg")["port"]
        tel = self.dev["Телефон"]
        ops.inbound_settings(self.w.runner, "wg", port=51999, yes=True)
        self.assertEqual(reissue.load()["wg"][tel]["had"], {"port": p0})
        self.show("Телефон")                                                  # the QR of 51999 scanned
        m = reissue.load()["wg"][tel]
        self.assertEqual((m["what"], m["hard"]), (["port"], True))           # still «ждёт настроек»
        self.assertNotIn("had", m)                                            # what its file carries: unknown
        plan = ops.inbound_settings(self.w.runner, "wg", port=p0, dry=True)
        self.assertEqual([d["id"] for d in plan["reissue"]["hard"]], [tel])
        self.assertIn("Телефон", plan["reissue_text"]["hard"])
        res = ops.inbound_settings(self.w.runner, "wg", port=p0, yes=True)
        self.assertIn(tel, reissue.load()["wg"])
        self.assertEqual([d["id"] for d in res["reissue"]], [tel])
        self.assertIn("выдайте", res["text"])

    def test_subscription_then_the_port_set_back_still_names_the_phone(self):
        self.world()
        p0 = model.inbound(state.load(), "wg")["port"]
        tel = self.dev["Телефон"]
        ops.inbound_settings(self.w.runner, "wg", port=51999, yes=True)
        self.assertIsNotNone(userpage.build_sub(self.user("Телефон"), self.w.runner))   # the app refreshed it
        self.assertNotIn("had", reissue.load()["wg"][tel])
        before = os.stat(reissue.path()).st_mtime_ns
        userpage.build_sub(self.user("Телефон"), self.w.runner)                          # the next refresh: no write
        self.assertEqual(os.stat(reissue.path()).st_mtime_ns, before)
        res = ops.inbound_settings(self.w.runner, "wg", port=p0, yes=True)
        self.assertIn(tel, reissue.load()["wg"])
        self.assertIn("Телефон", res["text"])

    def test_awg_shown_with_no_session_then_back(self):
        self.world()
        tel, rt = self.dev["Телефон"], self.dev["Роутер"]
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        self.show("Телефон")
        plan = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, dry=True)
        self.assertEqual([d["id"] for d in plan["reissue"]["hard"]], [tel])  # the router was not shown anything
        res = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertEqual(sorted(reissue.load().get("awg2", {})), [tel])
        self.assertEqual([d["id"] for d in res["reissue"]], [tel])
        self.assertNotIn(rt, [d["id"] for d in res["reissue"]])

    def test_the_bot_shows_nothing_yet_had_stays(self):
        """The bot asks with ``mark=False`` and says «выдали» itself once it shows the records (gateway.py): asked
        only, the device got nothing — ``had`` stays."""
        self.world()
        tel = self.dev["Телефон"]
        ops.inbound_settings(self.w.runner, "wg", port=51999, yes=True)
        ops.issue(self.w.runner, tel, inbound="wg", where="bot", mark=False)
        self.assertIn("had", reissue.load()["wg"][tel])

    def test_had_goes_from_was_too(self):
        """«Вернуть прежние» of a later change brings ``was`` back: no ``had`` there either."""
        self.world()
        tel = self.dev["Телефон"]
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        ops.inbound_settings(self.w.runner, "awg2", mtu=1300)
        self.assertIn("had", reissue.load()["awg2"][tel]["was"])
        self.show("Телефон")
        m = reissue.load()["awg2"][tel]
        self.assertNotIn("had", m)
        self.assertNotIn("had", m["was"])
        ops.inbound_settings_undo(self.w.runner, "awg2", yes=True)              # the MTU back: the port mark of before
        ops.inbound_settings(self.w.runner, "awg2", port=PORT0, yes=True)
        self.assertIn(tel, reissue.load()["awg2"])

    def test_a_fetch_with_no_had_writes_nothing(self):
        self.world()
        ops.inbound_settings(self.w.runner, "wg", port=51999, yes=True)
        ops.issue(self.w.runner, self.dev["Телефон"], inbound="wg")            # «Выдать»: the mark goes
        before = os.stat(reissue.path()).st_mtime_ns
        self.show("Телефон")
        self.assertEqual(os.stat(reissue.path()).st_mtime_ns, before)

    def test_a_failure_never_fails_the_fetch(self):
        self.world()
        ops.inbound_settings(self.w.runner, "wg", port=51999, yes=True)
        with mock.patch.object(reissue, "_locked", side_effect=OSError(11, "busy")):
            got = ops.issue(self.w.runner, self.dev["Телефон"], inbound="wg", where="page", mark=False)
        self.assertTrue(got["ok"])


class PerDeviceHardTest(SettingsWorld, CliGwCase):
    """REV-25-ui З-2: «не подключится» or «желательно» is said per device from what it needs of the change — the port
    set back by hand with a new MTU in one application: the devices that carry the port again need only the MTU."""

    def ids(self, rows):
        return [d["id"] for d in rows]

    def test_the_port_back_and_a_new_mtu_is_soft(self):
        self.world()
        tel, rt = self.dev["Телефон"], self.dev["Роутер"]
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        plan = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, mtu=1300, dry=True)
        self.assertEqual((self.ids(plan["reissue"]["hard"]), sorted(self.ids(plan["reissue"]["soft"]))),
                         ([], sorted([tel, rt])))
        self.assertFalse(plan["need_yes"])
        self.assertEqual(plan["reissue_text"]["hard"], "")
        res = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, mtu=1300)   # no «yes»: nobody is cut off
        self.assertNotIn("не подключатся", res["text"])
        self.assertIn("лучше выдать", res["text"])
        for m in reissue.load()["awg2"].values():
            self.assertEqual((m["what"], m["hard"]), (["mtu"], False))

    def test_a_device_issued_meanwhile_stays_hard_in_the_same_apply(self):
        self.world()
        tel, rt = self.dev["Телефон"], self.dev["Роутер"]
        ops.inbound_settings(self.w.runner, "awg2", port=41999, yes=True)
        ops.issue(self.w.runner, rt, inbound="awg2")                           # its file carries 41999
        plan = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, mtu=1300, dry=True)
        self.assertEqual((self.ids(plan["reissue"]["hard"]), self.ids(plan["reissue"]["soft"])), ([rt], [tel]))
        self.assertTrue(plan["need_yes"])
        res = ops.inbound_settings(self.w.runner, "awg2", port=PORT0, mtu=1300, yes=True)
        hard, soft = res["text"].split("не подключатся")[1].split(". ", 1)
        self.assertIn("Роутер", hard)
        self.assertNotIn("Телефон", hard)
        self.assertIn("лучше выдать", soft)
        self.assertIn("Телефон", soft)
        marks = reissue.load()["awg2"]
        self.assertEqual((marks[rt]["hard"], marks[tel]["hard"]), (True, False))


class Hy2BackTest(Hy2Case):
    """REV-25-ui З-1: the Hysteria2 port set back by hand — the answer names those marked now, as «Что изменится»."""

    def test_the_port_set_back_names_nobody(self):
        self.install()
        d = self.add_device()
        self.link(d["id"])
        p0 = self.rec()["port"]
        rc, doc, err = self.run_json("gw", "inbound", "port", "hy2", "8443")
        self.assertEqual(rc, 0, err)
        self.assertEqual([r["id"] for r in doc["reissue"]], [d["id"]])          # the change itself: named
        self.assertIn("Hysteria2", doc["text"])
        rc, doc, err = self.run_json("gw", "inbound", "port", "hy2", str(p0))
        self.assertEqual(rc, 0, err)
        self.assertIsNone(reissue.load().get("hy2"))
        self.assertEqual(doc["reissue"], [])
        self.assertNotIn("выдайте", doc["text"])


class HadFileTest(GwCase):
    """``had`` in reissue.json: read softly, dropped with its reason."""

    def test_the_read_drops_what_does_not_belong(self):
        doc = {"why": {"awg2": {"d-00000001": {"what": ["port"], "hard": True, "at": {"port": 5},
                                               "had": {"port": 41023, "mtu": 1280, "nope": 1, "udp_port": "x"}},
                                "d-00000002": {"what": ["mtu"], "hard": False, "had": {"mtu": True}}}}}
        os.makedirs(os.path.dirname(reissue.path()), exist_ok=True)
        with open(reissue.path(), "w") as f:
            json.dump(doc, f)
        m = reissue.load()["awg2"]
        self.assertEqual(m["d-00000001"]["had"], {"port": 41023})              # mtu is not its reason
        self.assertNotIn("had", m["d-00000002"])                               # a bool is no value

    def test_without_drops_the_values_of_the_reason(self):
        m = {"what": ["port", "mtu"], "hard": True, "at": {}, "had": {"port": 1, "mtu": 2},
             "was": {"what": ["port"], "hard": True, "at": {}, "had": {"port": 1}}}
        self.assertEqual(reissue._without(m, "port"), {"what": ["mtu"], "hard": True, "at": {}, "had": {"mtu": 2}})

    def test_carried(self):
        self.assertEqual(reissue.carried(None, "port", {"port": 5, "mtu": 7}), {"port": 5})
        self.assertIsNone(reissue.carried({"what": ["port"], "hard": True, "at": {}}, "port", {"port": 5}))
        m = {"what": ["port"], "hard": False, "at": {}, "had": {"udp_port": 1194}}
        self.assertEqual(reissue.carried(m, "port", {"tcp_port": 443}), {"udp_port": 1194, "tcp_port": 443})
        # OpenVPN: both remotes moved; one set back — the port stays; both back — taken off
        m = dict(m, had={"udp_port": 1194, "tcp_port": 443})
        self.assertEqual(reissue._needs(m, ["port"], ({"udp_port": 1195}, {"udp_port": 1194, "tcp_port": 444})),
                         (["port"], {"udp_port": 1194, "tcp_port": 443}))
        self.assertEqual(reissue._needs(m, ["port"], ({"tcp_port": 444}, {"udp_port": 1194, "tcp_port": 443})),
                         ([], {}))
        # without values (every other caller): as 3.3.7.15
        self.assertEqual(reissue._needs(m, ["port", "mtu"], None), (["port", "mtu"], {}))
