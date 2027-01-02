"""T-25 (serious, found on the code by the coordinator): an AmneziaWG leg of the gateway's xray (``gx-``/``gr-``: a
``freedom`` with the mark of its leg) was ``domainStrategy: UseIPv4``. xray 26.3.27 (proxy/freedom/freedom.go): a
freedom without Force* dials the DOMAIN itself when its lookup through xray's DNS fails (NXDOMAIN, no A record, a
timeout of the pool) — the Go resolver of the node (the hoster's DNS) answered past the exits for every SOCKS5, VLESS,
Hysteria2, TrustTunnel user on an AWG exit, «всё через выход» too, and a name with only AAAA went out by IPv6. Now every
leg is ForceIPv4 (``xray.seal_legs`` at the end of ``_render_s1``: no lookup — no connection); only «direct» keeps
UseIPv4 (the rules of those who go directly reach it, their traffic leaves the node anyway). ``xray.freedom_leaks`` is
the invariant: here on hand-made scenarios and the update of a node; on 400 random states —
tests/gw/test_ru_invariant.py."""

import copy
import json

from kaskad import secrets, util
from kaskad.gw import exits, xray
from tests.gw.s1_xray import S1Case
from tests.gwcase import GwCase
from tests.test_rules_apply_ru_exit import _XrayCase


def freedoms(cfg):
    """{tag: domainStrategy} of every freedom of ``cfg`` (None — no strategy: xray's AsIs)."""
    return dict((ob["tag"], (ob.get("settings") or {}).get("domainStrategy")) for ob in cfg["outbounds"]
                if ob.get("protocol") == "freedom")


class LegsTest(S1Case):
    def test_every_freedom_but_direct_is_force(self):
        self.node()
        cfg = self.render()
        self.assertEqual(freedoms(cfg), {"gx-" + self.aid: "ForceIPv4", xray.LOCAL_DNS_TAG: "ForceIPv4",
                                         xray.LOCAL_DNS_RU_TAG: "ForceIPv4", "direct": "UseIPv4"})
        self.assertEqual(xray.freedom_leaks(cfg), [])
        # the proxy exits carry the name to their server; their own sockopt resolves only the server, Force as before
        for ob in cfg["outbounds"]:
            if ob["tag"] in ("gx-" + self.vid, "gx-" + self.bid):
                self.assertEqual((ob["protocol"], ob["streamSettings"]["sockopt"]["domainStrategy"]),
                                 ("vless", "ForceIPv4"))
        # the record of the pool (the parser's outbound — the bot's proxy builds its own from it) is not changed
        rec = next(e for e in self.pool if e["id"] == self.aid)
        self.assertEqual(rec["outbound"]["settings"]["domainStrategy"], "UseIPv4")

    def test_all_exit_user_on_an_awg_exit(self):
        """The case of the finding: a SOCKS5 user «всё через выход» pinned to the AmneziaWG exit — its chain ends in
        the leg, and the leg never dials a name its lookup did not give; nothing of it reaches «direct»."""
        self.node()
        for o in self.st["gateway"]["devices"] + self.st["gateway"]["users"]:
            o["rules"], o["route"] = "all_exit", None              # the pool: each device by its pin
        cfg = self.render(self.dec(pins={"d-00000001": self.aid, "d-00000002": self.aid, "d-00000003": self.aid}))
        legs = [r for r in cfg["routing"]["rules"] if str(r.get("ruleTag") or "").startswith("sk-")]
        self.assertTrue(legs)
        self.assertEqual(set(r["outboundTag"] for r in legs), {"gx-" + self.aid})
        self.assertFalse([r for r in cfg["routing"]["rules"] if r.get("outboundTag") == "direct"])
        self.assertEqual(freedoms(cfg)["gx-" + self.aid], "ForceIPv4")
        self.assertEqual(xray.freedom_leaks(cfg), [])

    def test_ru_direct_keeps_direct_use_ipv4(self):
        """«Россия напрямую» (an updated node, gen 1): the lists go to «direct» — UseIPv4 stays, so with every exit
        down the sites of the list still open on VLESS and the like after two failed lookups (≈ 15 s, card С-1)."""
        self.node()
        cfg = self.render()
        self.assertTrue([r for r in cfg["routing"]["rules"] if r.get("outboundTag") == "direct" and r.get("user")])
        self.assertEqual(freedoms(cfg)["direct"], "UseIPv4")

    def test_a_planted_leg_is_caught(self):
        self.node()
        cfg = self.render()
        for planted in ({"domainStrategy": "UseIPv4"}, {"domainStrategy": "AsIs"}, {}, None):
            bad = copy.deepcopy(cfg)
            ob = next(o for o in bad["outbounds"] if o["tag"] == "gx-" + self.aid)
            if planted is None:
                ob.pop("settings")
            else:
                ob["settings"] = planted
            self.assertEqual(xray.freedom_leaks(bad), ["outbound:gx-" + self.aid], planted)
        bad = copy.deepcopy(cfg)
        bad["outbounds"].insert(0, {"tag": "gx-new", "protocol": "freedom", "settings": {"domainStrategy": "UseIP"}})
        self.assertEqual(xray.freedom_leaks(bad), ["outbound:gx-new"])
        bad = copy.deepcopy(cfg)                     # a balancer falling back to «direct» or taking it by its selector
        bad["routing"]["balancers"][0]["fallbackTag"] = "direct"
        bad["routing"]["balancers"].append({"tag": "b-any", "selector": [""], "fallbackTag": "block"})
        self.assertEqual(xray.freedom_leaks(bad), sorted(["balancer:%s" % cfg["routing"]["balancers"][0]["tag"],
                                                          "balancer:b-any"]))

    def test_seal_copies_and_keeps_a_force(self):
        shared = {"domainStrategy": "UseIPv4"}
        cfg = {"outbounds": [{"tag": "gx-a", "protocol": "freedom", "settings": shared},
                             {"tag": "gx-b", "protocol": "freedom", "settings": {"domainStrategy": "ForceIPv6v4"}},
                             {"tag": "gx-c", "protocol": "freedom"},
                             {"tag": "direct", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}},
                             {"tag": "gx-v", "protocol": "vless", "settings": {}}]}
        self.assertIs(xray.seal_legs(cfg), cfg)
        self.assertEqual(shared, {"domainStrategy": "UseIPv4"})                 # a new dict, never the shared one
        self.assertEqual(freedoms(cfg), {"gx-a": "ForceIPv4", "gx-b": "ForceIPv6v4", "gx-c": "ForceIPv4",
                                         "direct": "UseIPv4"})
        self.assertEqual(cfg["outbounds"][-1], {"tag": "gx-v", "protocol": "vless", "settings": {}})
        self.assertEqual(xray.freedom_leaks(cfg), [])


class RuLegTest(_XrayCase):
    def test_the_leg_of_a_russian_exit_is_force(self):
        """«gr-<id>» — the AmneziaWG of a home router: the lists «напрямую» of its users go there; a name its lookup
        did not give is not dialed by the node's resolver either."""
        st = self.socks(self.world(save=False))
        awg = [e["id"] for e in self.ru_rows if e.get("kind") == "awg"]
        self.assertEqual(len(awg), 1)
        dec = self.dec(st, alive=set(e["id"] for e in self.pool() if e["id"] in awg or exits.role_of(e) != "ru"))
        _, cfg = self.rules(st, dec)
        self.assertEqual(exits.ru_target(st, st["gateway"]["devices"][0], dec)["xray"]["outboundTag"],
                         exits.RU_PREFIX + awg[0])
        ru = dict((t, s) for t, s in freedoms(cfg).items() if t.startswith(exits.RU_PREFIX))
        self.assertEqual(list(ru.values()), ["ForceIPv4"])
        self.assertTrue([r for r in cfg["routing"]["rules"] if r.get("outboundTag") in ru])
        self.assertEqual(xray.freedom_leaks(cfg), [])


class UpdateTest(GwCase):
    def test_a_node_of_before_takes_it_live_once(self):
        """The update: ``gw apply`` (install.sh after the update) finds xray.json of 3.3.7.24 — the leg UseIPv4 — and
        replaces the leg through the API (``rmo`` + ``ado``, §2.7), no restart; the next round draws the same file —
        nothing at all (never a restart or a call per round of the collector)."""
        self.with_xports()                           # a node of stage 1 (B3): gw_xports in the table
        st = self.scenario()
        self.assertTrue(xray.apply(st, secrets.load(), self.w.runner)["started"])
        path = xray.config_path()
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual(freedoms(cfg)["gx-" + self.aid], "ForceIPv4")
        old = copy.deepcopy(cfg)                     # what 3.3.7.24 wrote and runs
        next(o for o in old["outbounds"] if o["tag"] == "gx-" + self.aid)["settings"] = {"domainStrategy": "UseIPv4"}
        self.assertEqual(xray.freedom_leaks(old), ["outbound:gx-" + self.aid])
        util.atomic_write(path, util.json_text(old), 0o600)
        restarts = self.w.sysd.restarts.get(xray.UNIT, 0)
        self.w.xray.api[:] = []
        res = xray.apply(st, secrets.load(), self.w.runner)
        self.assertEqual((res["changed"], res["restarted"]), (True, False))
        self.assertEqual(res.get("hot"), {"rm_outbounds": 1, "add_outbounds": 1})
        self.assertEqual([v for v, _, _ in self.w.xray.api], ["rmo", "ado"])
        self.assertEqual(self.w.xray.api[0][1][-1:], ["gx-" + self.aid])
        self.assertEqual(self.w.xray.api[1][2][0]["outbounds"][0]["settings"], {"domainStrategy": "ForceIPv4"})
        self.assertEqual(self.w.sysd.restarts.get(xray.UNIT, 0), restarts)
        with open(path, encoding="utf-8") as f:
            self.assertEqual(json.load(f), cfg)
        self.w.xray.api[:] = []
        res = xray.apply(st, secrets.load(), self.w.runner)
        self.assertEqual((res["changed"], res["restarted"]), (False, False))
        self.assertEqual(self.w.xray.api, [])
