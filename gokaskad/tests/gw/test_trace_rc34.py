"""Route simulation against the gateway's own decisions and the scheme's node/edge ids."""
from kaskad import i18n
from kaskad.errors import KaskadError, USAGE
from kaskad.gw import exits, model, policy, trace
from tests.gw.test_trace import D1, U1, DNS, fake_dns
from tests.gw.test_trace_ru import HOME, RU_SITE, RuTraceCase


class TraceRoutes(RuTraceCase):
    def simulate(self, st, target="8.8.8.8", who=D1, alive=None, inbound=None):
        ctx = trace.context(st)
        if alive is not None:
            ctx["alive"] = set(alive)
            ctx["decision"] = exits.decision(st, pool_exits=ctx["pool"], alive=set(alive))
        if inbound in trace.XRAY_IN:
            ctx["socks_files"] = {"geoip": {"codes": ["DIRECT"]}, "geosite": {"codes": ["CATEGORY-RU"]}}
        return trace.trace(st, who, target, ctx=ctx, resolver=fake_dns(DNS), inbound=inbound)

    def test_domestic_route_at_all_three_levels(self):
        st = self.ru_world(ru_via="direct")
        gw = st["gateway"]
        for source, obj, field in (("device", gw["devices"][0], "route"), ("user", gw["users"][0], "route"),
                                   ("default", gw["routes"], "default")):
            with self.subTest(source=source):
                obj[field] = {"via": model.ALL_RU_GROUP, "fail": "block"}
                res = self.simulate(st)
                expected = exits.target(st, gw["devices"][0], trace.context(st)["decision"])
                self.assertEqual(res["route"]["from"], source)
                self.assertEqual(res["exit"]["id"], expected["exit"])
                self.assertIn("внутренняя группа «Дом»", self.texts(res))
                self.assertNotIn("None", self.texts(res))
                hl = res["highlight"]
                self.assertEqual(hl["target"], "rug:" + HOME)
                self.assertEqual(hl["edges"][-1], "route:ru_direct:all_ru_group")
                self.assertEqual(hl["rows"]["rug:" + HOME], res["exit"]["id"])
                self.assertNotIn("exit:" + res["exit"]["id"], hl["nodes"])
                self.assertNotIn("all_ru_group", hl["nodes"])
                self.assertEqual(self.simulate(st, RU_SITE)["verdict"], "direct")
                obj[field] = None

    def test_no_domestic_group_uses_failure_policy_not_main(self):
        st = self.world()
        for fail in ("direct", "block"):
            st["gateway"]["users"][0]["route"] = {"via": model.ALL_RU_GROUP, "fail": fail}
            res = self.simulate(st)
            self.assertEqual(res["verdict"], fail)
            self.assertEqual(res["highlight"]["edges"][-1], "fail:ru_direct:all_ru_group:" + fail)
            self.assertNotIn("all_ru_group", res["highlight"]["nodes"])
            self.assertIn("внутренней группы нет", self.texts(res).lower())
            self.assertNotIn("пул", self.texts(res))

    def test_people_and_trace_agree_on_domestic_route_even_after_deletion(self):
        from kaskad.panel import api
        st = self.ru_world(fail="block", ru_via="direct")
        gw = st["gateway"]
        gw["users"][0]["route"] = {"via": model.ALL_RU_GROUP, "fail": "block"}
        live = {"no_exit": {D1: {"group": "main", "step": "last_block", "since": 1}},
                "no_exit_ru": {D1: {"group": HOME, "step": "last_block", "since": 2}}}
        net = api._nets(st, live)[D1]
        self.assertEqual((net["step"], net["group"], net["since"]), ("exit", HOME, None))
        self.assertEqual(self.simulate(st)["verdict"], "exit")
        for rid in self.rids:
            gw.setdefault("exits", {}).setdefault(rid, {})["enabled"] = False
        net = api._nets(st, live)[D1]
        self.assertEqual((net["step"], net["since"]), ("last_block", 2))
        self.assertEqual(self.simulate(st)["verdict"], "block")
        gw["exit_policy"]["groups"] = [g for g in gw["exit_policy"]["groups"] if g["id"] != HOME]
        for fail in ("block", "direct"):
            gw["users"][0]["route"]["fail"] = fail
            net = api._nets(st, live)[D1]
            self.assertEqual((net["step"], net["group"], net["since"]), ("last_" + fail, None, None))
            self.assertFalse(net["missing"])
            self.assertEqual(self.simulate(st)["verdict"], fail)

    def test_evicted_exit_and_return(self):
        st = self.world()
        st["gateway"]["devices"][0]["route"] = {"via": "exit:" + self.vid}
        for alive, now in (([self.aid], self.aid), ([self.vid, self.aid], self.vid)):
            res = self.simulate(st, alive=alive)
            hl = res["highlight"]
            self.assertEqual(hl["via"], "exit:" + self.vid)
            self.assertEqual(hl["target"], "exit:" + now)
            self.assertEqual(hl["edges"][-1], "route:ru_direct:exit:" + now)
            self.assertEqual([n for n in hl["nodes"] if n.startswith("exit:")], ["exit:" + now])
            self.assertEqual(res["exit"]["id"], now)

    def test_foreign_group_member(self):
        st = self.world()
        pol = policy.default_doc("standard")
        pol["groups"].append(policy.default_group("g-123456", "abroad", "standard", name="EU", exits=[self.aid]))
        st["gateway"]["exit_policy"] = pol
        st["gateway"]["devices"][0]["route"] = {"via": "group:g-123456"}
        res = self.simulate(st)
        self.assertEqual(res["highlight"]["edges"][-2:], ["route:ru_direct:group:g-123456", "member:" + self.aid])
        self.assertEqual(res["highlight"]["rows"]["group:g-123456"], self.aid)

    def test_main_fallback_keeps_independent_russian_group_or_explicit_block(self):
        st = self.ru_world(fail="block")
        dev = st["gateway"]["devices"][0]
        dev["access"] = ["wg", "socks5"]
        st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
        for via in ("pool", "direct", "block"):
            for fail in ("block", "direct"):
                dev["route"] = {"via": via, "fail": fail}
                for kind in dev["access"]:
                    for target in (RU_SITE, "77.88.1.200"):
                        with self.subTest(via=via, fail=fail, kind=kind, target=target):
                            res = self.simulate(st, target, alive=self.rids, inbound=kind)
                            if via == "block":
                                self.assertEqual(res["reason"], "route_block")
                                self.assertIsNone(res["ru"])
                                continue
                            self.assertEqual(res["verdict"], "exit")
                            self.assertEqual(res["ru"]["group"], HOME)
                            self.assertEqual(res["highlight"]["edges"][-1], "rulink:" + HOME)
                            self.assertEqual(res["highlight"]["rows"]["rug:" + HOME], res["exit"]["id"])
                            self.assertNotIn("direct", res["highlight"]["nodes"])
                            self.assertNotIn("мимо выходов", self.texts(res))
                            self.assertNotIn("они идут напрямую", self.texts(res))
        dev["route"] = {"via": "pool", "fail": "block"}
        res = self.simulate(st, alive=self.rids)
        self.assertEqual(res["verdict"], "block")
        self.assertIn("через группу «Дом»", self.texts(res))
        self.assertNotIn("и сайты России тоже", self.texts(res))

    def test_domestic_last_steps_are_distinct_from_foreign_last_block(self):
        for fail in ("direct", "block"):
            st = self.ru_world(fail=fail)
            res = self.simulate(st, RU_SITE, alive=[])
            self.assertEqual(res["verdict"], fail)
            self.assertEqual(res["ru"]["step"], "last_" + fail)
            hl = res["highlight"]
            self.assertIn("rulink:" + HOME, hl["edges"])
            self.assertNotIn("cat:ru_direct:ru", hl["edges"])
            self.assertEqual("rudirect:" + HOME in hl["edges"], fail == "direct")
            self.assertEqual("direct" in hl["nodes"], fail == "direct")
            self.assertEqual("они идут напрямую" in self.texts(res), fail == "direct")

    def test_foreign_failure_does_not_claim_russia_is_closed(self):
        st = self.world(alive=False)
        for target in ("8.8.8.8", "openai.com", RU_SITE):
            res = self.simulate(st, target)
            self.assertEqual(res["verdict"], "direct" if target == RU_SITE else "block")
            self.assertNotIn("и сайты России тоже", self.texts(res))
            self.assertNotIn("устройство сейчас заблокировано", self.texts(res))

    def test_ipv6_limitation_belongs_to_the_check(self):
        st = self.world()
        for on in (False, True):
            st["gateway"]["v6"] = {"on": on}
            for lang, phrase, bad in (("ru", "Проверка пути", "шлюз"), ("en", "route check", "gateway")):
                with i18n.use_lang(lang):
                    for target in ("2001:db8::1", "https://[2001:db8::1]:8443/a", {"kind": "ip", "value": "::1"}):
                        with self.subTest(lang=lang, on=on, target=target), self.assertRaises(KaskadError) as caught:
                            self.simulate(st, target)
                        self.assertEqual(caught.exception.code, USAGE)
                        self.assertIn(phrase, str(caught.exception))
                        self.assertNotIn(bad, str(caught.exception).lower())
                    self.assertEqual(self.simulate(st, "https://77.88.1.2:443/a")["verdict"], "direct")
                    v6 = self.run_trace(st, D1, "ipv6.example", {"ipv6.example": ["2001:db8::1"]})
                    self.assertFalse(v6["resolve"]["ok"])
                    self.assertFalse(v6["origin"])

    def test_no_promise_for_disabled_gateway_or_user(self):
        st = self.world(enabled=False)
        self.assertFalse(self.simulate(st)["origin"])
        st["gateway"]["users"][0]["enabled"] = False
        self.assertEqual(self.simulate(st, RU_SITE, who=U1)["reason"], "off")

    def test_no_xray_block_without_the_domain_asset(self):
        st = self.world()
        st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
        st["gateway"]["devices"][0]["access"] = ["wg", "socks5"]
        ctx = trace.context(st, socks_files={})
        for kind, expected in (("wg", "block"), ("socks5", "exit")):
            res = trace.trace(st, D1, "ad.mail.ru", ctx=ctx, resolver=fake_dns(DNS), inbound=kind)
            self.assertEqual(res["verdict"], expected)
        self.assertIn("нет файла списков", self.texts(res))
        self.assertNotIn("блок для всех устройств", self.texts(res))
