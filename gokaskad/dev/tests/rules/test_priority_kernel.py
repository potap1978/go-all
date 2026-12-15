"""Priority order, DNS timeout sets and exit changes in both families of the fake gateway."""

from unittest import mock

from kaskad import nft, state
from kaskad.gw import exits, net, v6net
from kaskad.rules import apply, ops, priority, store
from tests.gw.v6t_case import V6Case
from tests.rules.test_w2_2a_rules import _commit_synthetic_store


class KernelPriorityTest(V6Case):
    def setUp(self):
        super().setUp()
        _commit_synthetic_store()
        st = self.scenario(enabled=False, save=False)
        st["gen"] = 2
        st["gateway"]["rules"] = {"default": "all_exit", "block_ads": False, "block_torrent": False}
        self.v6_on(st)
        self.rf = ops.rf_of(confirm=True, via="panel", who="admin")
        self.device = st["gateway"]["devices"][0]["id"]
        self.other = st["gateway"]["devices"][1]["id"]
        self.who = "device:" + self.device
        self.rank = 0

    def add(self, name, entries, action, who="all"):
        lid = ops.create_custom_list(None, name=name, kind="manual", entries=entries + "\n")["item"]["id"]
        ops.add_priority_item(None, name=name, source_val="custom:" + lid, action=action, who=who,
                              position=self.rank, rf=self.rf)
        self.rank += 1
        return lid

    def apply_table(self):
        st = state.load()
        st["gateway"]["enabled"] = True
        nft.apply(st, self.w.runner)
        return st

    def families(self):
        for suffix, table, family, chain in (("4", "kaskad", "ip", "gw_prio"), ("6", "kaskad6", "ip6", "gw_prio6")):
            yield suffix, self.w.nft.table(table, family)["sets"], self.w.nft.rules(chain, table, family)

    def test_scoped_cidr_between_global_rules(self):
        for first, middle in (("direct", "block"), ("block", "direct")):
            with self.subTest(first=first):
                if not self.rank:
                    self.add("Other", "198.51.100.0/24\n2001:db8:aaaa::/48", first)
                    self.add("Personal", "203.0.113.0/24\n2001:db8:bbbb::/48", middle, self.who)
                    self.add("All", "203.0.113.0/24\n2001:db8:bbbb::/48", first)
                else:
                    for item, action in zip(priority.stored_priority_items(state.load()), (first, middle, first)):
                        ops.update_priority_item(None, item["id"], action=action, rf=self.rf)
                st = self.apply_table()
                for suffix, sets, rules in self.families():
                    dst = "203.0.113.0/24" if suffix == "4" else "2001:db8:bbbb::/48"
                    ip = "203.0.113.2" if suffix == "4" else "2001:db8:bbbb::1"
                    self.assertEqual(priority.dry_run(st, ip, device_id=self.device)["action"], middle)
                    self.assertEqual(priority.dry_run(st, ip, device_id=self.other)["action"], first)
                    self.assertEqual(len(rules), 3)
                    self.assertNotIn(dst, sets[rules[0].split("@")[1].split()[0]]["elems"])
                    src = "10.77.1.10" if suffix == "4" else v6net.addr6(st, "10.77.1.10")
                    self.assertIn("saddr { %s }" % src, rules[1])
                    self.assertIn(dst, rules[1])
                    self.assertIn(dst, sets[rules[2].split("@")[1].split()[0]]["elems"])
                    for line, action in zip(rules, (first, middle, first)):
                        self.assertTrue(line.endswith("drop" if action == "block" else "0x201 return"))

    @staticmethod
    def bindings(st):
        return {d: entry for entry in priority.compile_kernel_priority(st)["dnsmasq_nftsets"]
                for d in entry["domains"]}

    def test_dns_cache_follows_domains_on_reorder_and_retires_edited_list(self):
        private, public = "private.example.org", "public.example.org"
        self.add("Private", private, "block", self.who)
        lid = self.add("Public", public, "direct", self.who)
        before = self.bindings(self.apply_table())
        for suffix, sets, rules in self.families():
            table = "ip kaskad" if suffix == "4" else "ip6 kaskad6"
            for domain, last in ((private, "1"), (public, "2")):
                ip = ("203.0.113." if suffix == "4" else "2001:db8::") + last
                name = before[domain]["set" + suffix]
                self.w.nft.run_script("add element %s %s { %s }\n" % (table, name, ip), True)
        order = [x["id"] for x in priority.stored_priority_items(state.load())]
        order[:2] = reversed(order[:2])
        ops.reorder_priority(None, order, rf=self.rf)
        st = self.apply_table()
        self.assertEqual(self.bindings(st), before)
        dns = apply.dnsmasq_lines(st, aaaa=True)
        for suffix, sets, rules in self.families():
            for i, (domain, last, verdict) in enumerate(((public, "2", "0x201 return"), (private, "1", "drop"))):
                name = before[domain]["set" + suffix]
                ip = ("203.0.113." if suffix == "4" else "2001:db8::") + last
                self.assertEqual(list(sets[name]["elems"]), [ip])
                self.assertIn("@" + name, rules[i])
                self.assertTrue(rules[i].endswith(verdict))
                self.assertTrue(any(line.startswith("nftset=/%s/" % domain) and name in line for line in dns))
        ops.update_custom_list(None, lid, entries="new.example.org\n", rf=self.rf)
        after = self.bindings(self.apply_table())
        for suffix, sets, rules in self.families():
            key = "set" + suffix
            self.assertNotIn(before[public][key], sets)
            self.assertFalse(sets[after["new.example.org"][key]]["elems"])
            self.assertTrue(sets[before[private][key]]["elems"])

    def test_legacy_timeout_sets_retired_on_upgrade(self):
        self.apply_table()
        for family, table in ((4, "ip kaskad"), (6, "ip6 kaskad6")):
            for name in ("gw_pr%d_1" % family, "gw_ru_cdns%d" % family):
                ip = "203.0.113.25" if family == 4 else "2001:db8::25"
                self.w.nft.run_script(
                    "add set %s %s { type ipv%d_addr; flags timeout; timeout 6h; }\n"
                    "add element %s %s { %s }\n" % (table, name, family, table, name, ip), True)
        self.add("Private", "private.example.org", "block", self.who)
        self.add("Public", "public.example.org", "direct")
        self.apply_table()
        for suffix, sets, rules in self.families():
            self.assertNotIn("gw_pr%s_1" % suffix, sets)
            self.assertNotIn("gw_ru_cdns" + suffix, sets)
            for rule in rules:
                self.assertFalse(sets[rule.split("@")[1].split()[0]]["elems"])

    def test_only_scoped_domain_without_builtin_lists(self):
        self.add("Private", "private.example.org", "block", self.who)
        st = state.load()
        for item in st["gateway"]["rules_priority"]["items"]:
            if item["id"] in priority.BUILTIN_IDS:
                item["enabled"] = False
        with mock.patch.object(store, "active", return_value=None):
            bindings = self.bindings(st)["private.example.org"]
            self.assertIn("nftset=/private.example.org/4#ip#kaskad#%s,6#ip6#kaskad6#%s"
                          % (bindings["set4"], bindings["set6"]), apply.dnsmasq_lines(st, aaaa=True))

    def test_global_direct_domains_keep_their_ranks(self):
        self.add("Other", "other.example.org", "direct")
        self.add("Personal", "private.example.org", "block", self.who)
        self.add("All", "private.example.org", "direct")
        st = self.apply_table()
        bindings = self.bindings(st)
        for suffix, sets, rules in self.families():
            self.assertEqual(len(rules), 3)
            name = bindings["private.example.org"]["set" + suffix]
            self.assertNotIn(name, rules[0])
            self.assertTrue(rules[1].endswith("@%s drop" % name))
            self.assertTrue(rules[2].endswith("@%s meta mark set 0x201 return" % name))

    def test_exit_down_then_back_with_unchanged_default_route(self):
        self.add("Exit", "203.0.113.0/24\n2001:db8:bbbb::/48\nvideo.example.org", "exit:" + self.vid)
        st = state.load()
        st["gateway"]["enabled"] = True
        for device in st["gateway"]["devices"]:
            device["route"] = {"via": "exit:" + self.aid, "fail": "block"}
        nft.apply(st, self.w.runner)
        route = self.w.nft.elements("gw_route")
        pool = exits.pool(self.w.runner, roles=exits.ROLES)
        for alive, mark in (({self.aid}, "0x102"), ({self.aid, self.vid}, "0x301")):
            decision = exits.decision(st, pool_exits=pool, alive=alive)
            with mock.patch.object(self.w.runner, "run", wraps=self.w.runner.run) as run:
                self.assertTrue(net.update_map(self.w.runner, st, decision=decision))
                self.assertFalse(net.update_map(self.w.runner, st, decision=decision))
            scripts = [call.kwargs["input"] for call in run.call_args_list if call.args[0][:2] == [nft.NFT, "-f"]]
            self.assertEqual(len(scripts), 1)
            self.assertIn("replace rule ip kaskad gw_prio handle", scripts[0])
            self.assertIn("replace rule ip6 kaskad6 gw_prio6 handle", scripts[0])
            self.assertEqual(self.w.nft.elements("gw_route"), route)
            for suffix, sets, rules in self.families():
                self.assertEqual(len(rules), 2)
                for rule in rules:
                    self.assertTrue(rule.endswith("meta mark set %s return" % mark), rule)
