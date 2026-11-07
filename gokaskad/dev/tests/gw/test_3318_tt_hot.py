"""T-3318 С-2 (k3/stand/logs/T-3318.md): a TrustTunnel device added or deleted restarted the gateway xray — the panel
behind it (the domain on 443, VLESS TLS in front of the site) lost the answer of ``POST /devices`` («Нет связи с
панелью»), a second click made a second device. Now the SOCKS bridge gw-tt is replaced WHOLE through xray's API
(``xray.WHOLE``: ``rmi`` + ``adi``, accounts included — socks is no UserManager), what a removed account had open goes
by ``ss -K`` (``cut_whole_conns``); a restart only when that cut is not proven. The same for the bridge that comes with
the first account and goes with the last (TrustTunnel on/off, T-3318-tt п. 4).

What stays a restart: a user of VLESS/SOCKS5 leaving, a new SOCKS5 account, a TT device into «block» by choice."""

import copy
import json
from unittest import mock

from kaskad import util
from kaskad.gw import xray
from kaskad.gw.inbounds import tt as ttm
from kaskad.panel import scheme
from kaskad.sysrun import FakeRunner
from tests.gw.test_tt_bridge import KNOWN, BridgeCase
from kaskad.gw import model


def bridge(cfg):
    return [i for i in cfg["inbounds"] if i.get("tag") == "gw-tt"]


def accounts(cfg):
    ib = bridge(cfg)
    return [a["user"] for a in ib[0]["settings"]["accounts"]] if ib else []


class HotPlanTest(BridgeCase):
    def plan(self, old, new):
        return xray.hot_plan(old, new, xray.hot_tags(self.st, self.sec), modes=xray.add_modes(self.st, self.sec),
                             whole=xray.whole_tags())

    def test_the_bridge_is_replaced_whole(self):
        self.assertEqual(xray.whole_tags(), ("gw-tt",))
        self.tt_node()
        self.assertEqual(xray.add_modes(self.st, self.sec)["gw-tt"], xray.WHOLE)
        self.assertIsNone(xray.add_modes(self.st, self.sec)["gw-socks5"])     # SOCKS5 itself: a restart as before

    def test_a_new_account_goes_live(self):
        self.tt_node()
        old = self.render()
        d = copy.deepcopy(self.dev("d-00000001"))
        d.update(id="d-00000009", login="planshet-0009", access=["tt"])
        self.st["gateway"]["devices"].append(d)
        self.sec[ttm.password_key("d-00000009")] = "tt-pw-0009"
        new = self.render()
        self.assertIn("planshet-0009", accounts(new))
        plan = self.plan(old, new)
        self.assertIsNotNone(plan)                                        # before the fix: None — a restart
        self.assertEqual(plan["rm_inbounds"], ["gw-tt"])
        self.assertEqual([i["tag"] for i in plan["add_inbounds"]], ["gw-tt"])
        self.assertIn("planshet-0009", accounts({"inbounds": plan["add_inbounds"]}))
        self.assertEqual(plan["add_users"], [])                           # never ``adu`` on socks
        self.assertTrue(any(str(r["ruleTag"]).startswith("tt-planshet-0009-") for r in plan["add_rules"])
                        or plan["routing"])
        self.assertEqual(xray.whole_left(old, new, xray.whole_tags()), [])  # nobody left: nothing to cut
        # without ``whole`` (an old caller) — the restart of before, never a live ``adu`` on socks
        self.assertIsNone(xray.hot_plan(old, new, xray.hot_tags(self.st, self.sec),
                                        modes=xray.add_modes(self.st, self.sec)))

    def test_a_removed_account_goes_live_and_is_cut(self):
        self.tt_node()
        old = self.render()
        self.dev("d-00000002")["access"].remove("tt")
        new = self.render()
        self.assertNotIn("router-0002", accounts(new))
        plan = self.plan(old, new)
        self.assertIsNotNone(plan)
        self.assertEqual(plan["rm_inbounds"], ["gw-tt"])
        self.assertEqual(xray.whole_left(old, new, xray.whole_tags()), ["gw-tt"])
        self.sec[ttm.password_key("d-00000001")] = "a-new-password"      # a new password: it leaves too
        self.assertEqual(xray.whole_left(new, self.render(), xray.whole_tags()), ["gw-tt"])

    def test_the_first_account_and_the_last(self):
        """The bridge comes with the first TT account and goes with the last (or with TrustTunnel off): no change of the
        base — ``adi`` / ``rmi``, the block of private addresses for gw-tt with the routing as a whole."""
        self.tt_node()
        pw = dict((k, v) for k, v in self.sec.items() if k.endswith(".tt.password"))
        for k in pw:
            self.sec.pop(k)
        none = self.render()
        self.assertEqual(bridge(none), [])
        self.sec.update(pw)
        some = self.render()
        up = self.plan(none, some)
        self.assertIsNotNone(up)
        self.assertEqual(([i["tag"] for i in up["add_inbounds"]], up["rm_inbounds"]), (["gw-tt"], []))
        self.assertIsNotNone(up["routing"])                              # gw-tt among the clients of the private block
        self.st["gateway"]["inbounds"]["tt"]["enabled"] = False
        off = self.render()
        down = self.plan(some, off)
        self.assertIsNotNone(down)
        self.assertEqual((down["add_inbounds"], down["rm_inbounds"]), ([], ["gw-tt"]))
        self.assertEqual(xray.whole_left(some, off, xray.whole_tags()), ["gw-tt"])

    def test_what_stays_a_restart(self):
        self.tt_node()
        old = self.render()
        self.dev("d-00000002")["access"].remove("socks5")                 # a SOCKS5 account leaves
        self.assertIsNone(self.plan(old, self.render()))
        self.dev("d-00000002")["access"].append("socks5")
        self.tt_node(socks=False)
        old = self.render()
        self.dev("d-00000001")["route"] = {"via": "block", "fail": "block"}  # a TT device into «block» by choice
        self.assertIsNone(self.plan(old, self.render()))


class ApplyLockedTest(BridgeCase):
    """``_apply_locked`` with the real plan: a TT account changes — the API, no restart of xray; one removed — its
    connections cut; the cut not proven — the restart of before (and its words)."""

    def run_apply(self, old, new, cut=2):
        util.atomic_write(xray.config_path(), util.json_text(old), 0o600)
        plans, cuts, out = [], [], {}
        front = mock.Mock()
        front.after_xray.return_value = None
        with mock.patch.multiple(xray, _hy2_seen=mock.Mock(return_value={}), _hy2_note=mock.DEFAULT, _test=mock.DEFAULT,
                                 hot_apply=mock.Mock(side_effect=lambda r, x, p, bo=None: plans.append(p) or True),
                                 _front=mock.Mock(return_value=front), guarded_ports=mock.Mock(return_value=[]),
                                 _note_pending=mock.Mock(return_value=True), pending=mock.Mock(return_value=None),
                                 cut_whole_conns=mock.Mock(side_effect=lambda r, o, t: cuts.append(list(t)) or cut)), \
                mock.patch.object(xray.gsys, "unit_active", return_value=True), \
                mock.patch.object(xray.gsys, "ensure_unit", return_value={"started": False, "restarted": False}) as eu:
            xray._apply_locked(self.st, self.sec, FakeRunner(), new, util.json_text(new), "/usr/local/bin/xray", False,
                               None, False, False, out)
        return bool(eu.call_args.kwargs.get("restart")), plans, cuts, out

    def test_a_new_account_no_restart(self):
        self.tt_node()
        old = self.render()
        d = copy.deepcopy(self.dev("d-00000001"))
        d.update(id="d-00000009", login="planshet-0009", access=["tt"])
        self.st["gateway"]["devices"].append(d)
        self.sec[ttm.password_key("d-00000009")] = "tt-pw-0009"
        restart, plans, cuts, out = self.run_apply(old, self.render())
        self.assertFalse(restart)                                         # before the fix: True — the answer lost
        self.assertEqual(len(plans), 1)
        self.assertEqual(cuts, [])                                        # nobody left
        self.assertNotIn("notes", out)

    def test_a_removed_account_cut_no_restart(self):
        self.tt_node()
        old = self.render()
        self.dev("d-00000002")["access"].remove("tt")
        restart, plans, cuts, out = self.run_apply(old, self.render())
        self.assertFalse(restart)
        self.assertEqual(cuts, [["gw-tt"]])
        self.assertEqual(out["whole_cut"], 2)

    def test_the_cut_not_proven_restarts(self):
        self.tt_node()
        old = self.render()
        self.dev("d-00000002")["access"].remove("tt")
        restart, plans, cuts, out = self.run_apply(old, self.render(), cut=None)
        self.assertTrue(restart)                                          # as before: the restart cuts it
        self.assertEqual(out["notes"], [xray.tr("gw_xray.cut_note")])


class AnswerLaterTest(BridgeCase):
    """REV-3318-post-stand З-1: a write of the panel (ANSWER, ``xray.after_answer``) — the cut of the bridge not
    proven, or the API refused the plan: the restart is owed to after the answer (the mark «owed» and the mark of the
    answer), the collector waits for it (AFTER_HOLD_S), the call after the answer restarts the file; a config
    ``xray -test`` refuses or one that takes direct Russia away — inside the request, as before."""

    def apply_once(self, new, defer, cut=None, hot=True, ru=None):
        front = mock.Mock()
        front.after_xray.return_value = None
        out = {}
        extra = {} if ru is None else {"ru_direct_paths": ru}
        with mock.patch.multiple(xray, _hy2_seen=mock.Mock(return_value={}), _hy2_note=mock.DEFAULT, _test=mock.DEFAULT,
                                 hot_apply=mock.Mock(return_value=hot), _front=mock.Mock(return_value=front),
                                 guarded_ports=mock.Mock(return_value=[]), cut_whole_conns=mock.Mock(return_value=cut),
                                 **extra), \
                mock.patch.object(xray.gsys, "unit_active", return_value=True), \
                mock.patch.object(xray.gsys, "ensure_unit", side_effect=lambda r, u, t, restart=False: {
                    "started": False, "restarted": bool(restart)}) as eu:
            done = xray._apply_locked(self.st, self.sec, FakeRunner(), new, util.json_text(new), "/usr/local/bin/xray",
                                      False, None, defer, False, out)
        return done, any(c.kwargs.get("restart") for c in eu.call_args_list), out

    def removed(self):
        self.tt_node()
        old = self.render()
        util.atomic_write(xray.config_path(), util.json_text(old), 0o600)
        self.dev("d-00000002")["access"].remove("tt")
        return old, self.render()

    def test_the_cut_not_proven_restarts_after_the_answer(self):
        _old, new = self.removed()
        with xray.after_answer() as box:
            done, restart, out = self.apply_once(new, xray.ANSWER, cut=None)
        self.assertFalse(restart)                                   # before the fix: True — the answer died with it
        self.assertEqual((done, out.get("deferred")), (False, True))
        self.assertEqual(out["notes"], [xray.tr("gw_xray.cut_note")])
        self.assertTrue(box["token"])
        self.assertEqual(xray.after_token(), box["token"])
        self.assertEqual(xray.pending(), set())                     # a restart owed, nothing of Russia
        self.assertEqual(util.read_text(xray.config_path()), util.json_text(new))
        done, restart, out = self.apply_once(new, xray.STORM)        # the collector within the hold: waits
        self.assertEqual((done, restart, out.get("deferred")), (False, False, True))
        done, restart, out = self.apply_once(new, False)             # ops.xray_after_answer: the file, restarted
        self.assertEqual((done, restart), (True, True))
        self.assertIsNone(xray.pending())

    def test_the_panel_gone_the_collector_restarts_after_the_hold(self):
        _old, new = self.removed()
        with xray.after_answer():
            self.apply_once(new, xray.ANSWER, cut=None)
        with mock.patch.object(xray, "_after_held", return_value=False):
            done, restart, _out = self.apply_once(new, xray.STORM)
        self.assertEqual((done, restart), (True, True))

    def test_another_write_meanwhile_owes_it_to_its_own_answer(self):
        """The restart owed, the call after the answer not yet run: a write that changes nothing of xray (a name) and
        one that changes it (a new TT device; owed — no API plan) restart nothing inside their requests either — the
        last token owns the restart (the call of the first does nothing)."""
        _old, new = self.removed()
        with xray.after_answer() as first:
            self.apply_once(new, xray.ANSWER, cut=None)
        with xray.after_answer() as same:
            done, restart, out = self.apply_once(new, xray.ANSWER)
        self.assertEqual((done, restart, out.get("deferred")), (False, False, True))
        self.assertNotIn(same["token"], (None, first["token"]))
        d = copy.deepcopy(self.dev("d-00000001"))
        d.update(id="d-00000009", login="planshet-0009", access=["tt"])
        self.st["gateway"]["devices"].append(d)
        self.sec[ttm.password_key("d-00000009")] = "tt-pw-0009"
        newer = self.render()
        with xray.after_answer() as other:
            done, restart, out = self.apply_once(newer, xray.ANSWER)
        self.assertEqual((done, restart, out.get("deferred")), (False, False, True))
        self.assertEqual(xray.after_token(), other["token"])
        self.assertEqual(util.read_text(xray.config_path()), util.json_text(newer))
        self.assertEqual(self.apply_once(newer, False)[:2], (True, True))
        self.assertIsNone(xray.pending())

    def test_the_api_refused_restarts_after_the_answer(self):
        self.tt_node()
        old = self.render()
        util.atomic_write(xray.config_path(), util.json_text(old), 0o600)
        d = copy.deepcopy(self.dev("d-00000001"))
        d.update(id="d-00000009", login="planshet-0009", access=["tt"])
        self.st["gateway"]["devices"].append(d)
        self.sec[ttm.password_key("d-00000009")] = "tt-pw-0009"
        new = self.render()
        with xray.after_answer() as box:
            done, restart, out = self.apply_once(new, xray.ANSWER, hot=False)
        self.assertEqual((done, restart, out.get("deferred"), bool(box["token"])), (False, False, True, True))
        self.assertIsNotNone(xray.pending())
        self.assertEqual(self.apply_once(new, False)[:2], (True, True))

    def test_what_stays_inside_the_request(self):
        _old, new = self.removed()
        done, restart, out = self.apply_once(new, False, cut=None)  # the CLI, the bot, the tunnel: no scope
        self.assertEqual((done, restart), (True, True))
        _old, new = self.removed()
        with xray.after_answer() as box, \
                mock.patch.object(xray, "_takes", return_value=xray.KaskadError("refused")):
            done, restart, out = self.apply_once(new, xray.ANSWER, cut=None)    # xray -test refuses it: as before
        self.assertEqual((done, restart, box["token"]), (True, True, None))
        _old, new = self.removed()
        gone = lambda c: {("gw-vless", "x")} if c != new else set()            # noqa: E731
        with xray.after_answer() as box:
            done, restart, out = self.apply_once(new, xray.ANSWER, cut=None, ru=gone)  # Russia taken away: now
        self.assertEqual((done, restart, box["token"]), (True, True, None))


class HotCallsTest(BridgeCase):
    def test_rmi_then_adi_the_passwords_in_a_file_only(self):
        self.tt_node()
        old = self.render()
        self.dev("d-00000002")["access"].remove("tt")
        plan = xray.hot_plan(old, self.render(), xray.hot_tags(self.st, self.sec),
                             modes=xray.add_modes(self.st, self.sec), whole=xray.whole_tags())
        calls, files = [], []
        put = lambda doc: files.append(doc) or "/f%d" % len(files)          # noqa: E731
        self.assertTrue(xray._hot_calls(plan, "--server=x", put, lambda a: calls.append(a) or True))
        names = [c[0] for c in calls]
        self.assertLess(names.index("rmi"), names.index("adi"))
        self.assertIn("gw-tt", calls[names.index("rmi")])
        self.assertNotIn("tt-pw-0001", json.dumps(calls))                  # never in argv
        self.assertIn("tt-pw-0001", json.dumps(files))                     # in the 0600 file of ``put``
        self.assertNotIn("tt-pw-0002", json.dumps(files))                  # the removed one is not in the new bridge


def ss_world(before, after, pid=4242, which=True):
    seen = {"killed": False}

    def ss(argv, input):
        if "-K" in argv:
            seen["killed"] = True
            return (0, "", "")
        return (0, after if seen["killed"] else before, "")
    r = FakeRunner(binaries={"ss"} if which else set()).on(["ss"], ss)
    r.on(["systemctl", "show", "-p", "MainPID"], "%d\n" % pid)
    return r


def ss_line(local, peer, pid=4242, name="xray"):
    return 'tcp   ESTAB 0      0      %s    %s users:(("%s",pid=%d,fd=9))' % (local, peer, name, pid)


class CutWholeTest(BridgeCase):
    def setUp(self):
        super().setUp()
        self.tt_node()
        self.old = self.render()
        self.logs = []
        p = mock.patch.object(xray.util, "log_action", side_effect=self.logs.append)
        p.start()
        self.addCleanup(p.stop)

    def test_xray_sockets_of_the_bridge_closed(self):
        before = "\n".join([ss_line("127.0.0.1:13090", "127.0.0.1:50001"), ss_line("127.0.0.1:13090", "127.0.0.1:50002"),
                            ss_line("127.0.0.1:50001", "127.0.0.1:13090", pid=991, name="trusttunnel_endp")])
        r = ss_world(before, "")
        self.assertEqual(xray.cut_whole_conns(r, self.old, ["gw-tt"]), 2)
        kill = r.commands(["ss", "-K"])
        self.assertEqual(kill, [xray.SS_KILL + ["src", "127.0.0.1", "and", "sport", "=", ":13090", "and", "(",
                                                "sport", "=", ":13090", ")"]])
        self.assertIn("2 of 2 connections closed", self.logs[-1])

    def test_nothing_open_and_failures(self):
        self.assertEqual(xray.cut_whole_conns(ss_world("", ""), self.old, ["gw-tt"]), 0)
        line = ss_line("127.0.0.1:13090", "127.0.0.1:50001")
        self.assertIsNone(xray.cut_whole_conns(ss_world(line, line), self.old, ["gw-tt"]))   # the kernel cannot
        self.assertIn("NOT all", self.logs[-1])
        self.assertIsNone(xray.cut_whole_conns(ss_world("", "", which=False), self.old, ["gw-tt"]))   # no ss
        self.assertEqual(xray.cut_whole_conns(ss_world("", ""), self.old, ["gw-nothing"]), 0)


class SchemeWordsTest(BridgeCase):
    """«Применить» says what really restarts: a TT account — the server of TrustTunnel only; into «block» — xray."""

    def ctx(self):
        d = self.st["gateway"]["devices"][0]
        return scheme._Ctx([], {}, live={"devices": {d["id"]: {"online": True, "inbound": "tt"}}})

    def test_tt_account_restarts_tt_only(self):
        self.tt_node(socks=False)
        new = copy.deepcopy(self.st)
        new["gateway"]["devices"][1]["access"].remove("tt")
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            got = scheme.disruptions(self.st, new, self.ctx(), ready=False)
        self.assertEqual([x["what"] for x in got if x["what"] != "dns"], ["tt"])
        self.assertEqual(got[0]["text"], ttm.tr("panel.scheme.disruptTtN", n=1))

    def test_tt_into_block_restarts_xray(self):
        self.tt_node(socks=False)
        new = copy.deepcopy(self.st)
        new["gateway"]["devices"][1]["route"] = {"via": "block", "fail": "block"}
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            got = [x for x in scheme.disruptions(self.st, new, self.ctx(), ready=False) if x["what"] != "dns"]
        self.assertEqual([x["what"] for x in got], ["xray"])
        self.assertEqual(got[0]["text"], ttm.tr("panel.scheme.disruptXrayTtN", n=1))

    def test_socks5_and_tt_both_said(self):
        self.tt_node()
        new = copy.deepcopy(self.st)
        new["gateway"]["devices"][1]["access"] = []
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            got = [x["what"] for x in scheme.disruptions(self.st, new, self.ctx(), ready=False) if x["what"] != "dns"]
        self.assertEqual(got, ["xray", "tt"])
