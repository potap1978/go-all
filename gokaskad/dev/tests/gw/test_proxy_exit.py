"""Proxy exits use the normal pool, policy and Xray, including the UDP restrictions."""

import json
import os
from unittest import mock

from kaskad import paths, state, util
from kaskad.errors import KaskadError
from kaskad.gw import collect, exits, exitsubs, model, net, ops, policy, policy_ops, proxy_exit, v6x, xray
from kaskad.gw.inbounds.socks5 import Socks5Inbound
from tests.fakes_gw import VLESS_A, install_parser, write_pool, write_ru_pool
from tests.gw.test_collect_s1 import S1World
from tests.gwcase import GwCase


UDP = "socks5://sample%40user:sample%3Apass@192.0.2.4:1080?udp=1#Socks"
TCP = "socks5://192.0.2.5:1080?udp=0"
HTTP = "http-proxy://sample%40user:sample%3Apass@[2001:db8::4]:3128#Http"
SECRETS = ("sample%40user", "sample@user", "sample%3Apass", "sample:pass")


class ProxyPool(GwCase):
    def setUp(self):
        super().setUp()
        self.st = self.scenario(save=False)
        install_parser()
        self.parser = exits.load_parser()
        write_pool([UDP, TCP, HTTP])
        self.pool = exits.pool(parser=self.parser)
        self.u, self.t, self.h = self.pool

    def safe(self, obj):
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(obj, ensure_ascii=False))

    def config(self, gateway=None, pool=None):
        return xray.render(self.st, {}, self.pool if pool is None else pool, decision={"gw_all": gateway})

    def test_identity_preview_auth_public_and_observatory(self):
        self.assertEqual(self.parser.PARSER_VERSION, exits.PARSER_MIN)
        for key in [UDP, TCP, HTTP]:
            self.assertEqual(exits.peer_key(key), self.parser.peer_key(key))
            self.safe([exits.peer_key(key), self.parser.pool_label(key), util.redact(key)])
        self.assertEqual(exits.peer_key(UDP), exits.peer_key(UDP.replace("sample%3Apass", "other").replace("1#", "0#")))
        self.assertNotEqual(exits.peer_key(UDP), exits.peer_key(UDP.replace("sample%40user", "different")))
        self.assertEqual(exits.key_address(HTTP), "[2001:db8::4]:3128")
        self.assertTrue(exits.is_subscription("http://192.0.2.45:3128"))
        self.assertTrue(ops.exit_preview(self.w.runner, "http://192.0.2.45:3128")["subscription"])
        self.assertFalse(exits.is_subscription(HTTP))
        self.assertEqual(exitsubs.keys_of(UDP + "\n" + HTTP, self.parser), [UDP, HTTP])
        preview = ops.exit_preview(self.w.runner, UDP + "\n" + HTTP)
        self.safe(preview)
        self.assertFalse(preview["subscription"])
        self.assertEqual([(i["proto"], i["udp"]) for i in preview["items"]], [("socks5", True), ("http", False)])
        self.assertEqual([e["mark"] for e in self.pool], [769, 770, 771])
        self.assertEqual([e["outbound"]["protocol"] for e in self.pool], ["socks", "socks", "http"])
        self.assertEqual([e["outbound"]["streamSettings"]["sockopt"]["domainStrategy"] for e in self.pool],
                         ["ForceIPv4", "ForceIPv4", "ForceIPv6"])
        self.assertNotIn("users", self.t["outbound"]["settings"]["servers"][0])
        for e in [self.u, self.h]:
            self.assertEqual(e["outbound"]["settings"]["servers"][0]["users"],
                             [{"user": "sample@user", "pass": "sample:pass"}])
        self.assertEqual(os.stat(paths.egress_up()).st_mode & 0o777, 0o600)
        rows = ops.exits_view(self.w.runner, self.st)
        self.safe(rows)
        self.assertEqual([(r["proto"], r["udp_status"], r["ip"]) for r in rows],
                         [("socks5", "unknown", "v4"), ("socks5", "off", "v4"), ("http", "unsupported", "v6")])
        self.assertTrue(all(r["kind"] == "xray" and r["sec"] == "none" for r in rows))
        # A hostile proxy's error string may contain a token even without a recognisable URI.
        obs = {e["tag"]: {"alive": False, "last_error_reason": "sample:pass", "delay": 50} for e in self.pool}
        self.safe(exits.probe(self.w.runner, self.pool, doc={"observatory": obs}))

    def test_proxy_tcp_target_in_pool_and_live_config(self):
        from kaskad.gw import latency, xcount
        # UDP ASSOCIATE still starts with a TCP connection to the SOCKS server.
        self.assertEqual([latency.endpoint(e) for e in self.pool],
                         [("192.0.2.4", 1080), ("192.0.2.5", 1080), ("2001:db8::4", 3128)])
        cfg = self.config()
        sidecar = {"protocol": "socks", "tag": "gx-e-aabbcc1122",
                   "settings": {"servers": [{"address": "127.0.0.1", "port": 13101}]}}
        cfg["outbounds"].append(sidecar)
        self.assertIsNone(latency.endpoint({"kind": "xray", "outbound": sidecar}))
        with open(xray.config_path(), "w") as f:
            json.dump(cfg, f)
        targets = xcount.config_targets()
        self.assertNotIn("e-aabbcc1122", targets)
        for e in self.pool:
            self.assertFalse(latency.udp_transport(e))
            target = latency.identity(e)
            self.assertIsNotNone(target)
            self.assertEqual(targets[e["id"]], target)
            public = {"id": e["id"], "proto": e["proto"], "kind": "xray"}
            self.assertTrue(latency.matches(public, target))
            self.assertFalse(latency.matches(public, "stale"))
            rec = {e["id"]: {"alive": True}}
            latency.update(rec, {"pool": [e], "tcp": {e["id"]: (37, 1000)}, "plan": {}, "probed": {}}, set(), 1000)
            self.assertEqual(latency.view(rec[e["id"]], 1001, 300, 300, public)["tcp_ms"], 37)

    def test_invalid_or_unsupported_options_fail_closed(self):
        for line in [HTTP.replace("#", "?udp=1#"), TCP.replace("?udp=0", "?udp=wrong"),
                     "socks5://127.0.0.1:1080", "http-proxy://[::1]:80", "socks5://metadata.internal:80"]:
            self.assertIsNone(proxy_exit.outbound(line, "tag"))
            self.assertFalse(proxy_exit.peer_key(line))
        for line in [HTTP, VLESS_A]:
            with self.assertRaises(KaskadError):
                exits.rewrite_endpoint(line, udp=True)
        with self.assertRaises(KaskadError):
            exits.rewrite_endpoint(TCP, udp="false")
        self.assertEqual(policy_ops._extract_edit_line(HTTP.replace("http-proxy:", "http:"), self.parser), HTTP)
        with self.assertRaises(KaskadError):
            policy_ops._extract_edit_line("http://sub.invalid/path", self.parser)
        new = exits.rewrite_endpoint(UDP, host="2001:db8::20", port=3100, udp=False, parser=self.parser)
        self.assertEqual(new, UDP.replace("192.0.2.4:1080?udp=1", "[2001:db8::20]:3100?udp=0"))

    def test_v4_v6_tproxy_only_UDP_capable_exit_and_probe(self):
        with mock.patch.object(v6x, "wanted", return_value=True):
            cfg = self.config(self.u["tag"])
        by_tag = {i["tag"]: i for i in cfg["inbounds"]}
        for e in self.pool:
            tag = exits.tproxy_tag(e["id"])
            twin = v6x.twin_tag(tag)
            self.assertEqual(by_tag[twin]["listen"], "::1")
            route = [r for r in cfg["routing"]["rules"] if twin in r.get("inboundTag", [])]
            self.assertTrue(all(tag in r["inboundTag"] for r in route))
            if e["udp"]:
                self.assertEqual(route[-1]["outboundTag"], e["tag"])
                self.assertNotIn("network", route[-1])
            else:
                self.assertEqual([(r.get("network"), r["outboundTag"]) for r in route[-2:]],
                                 [("udp", "block"), ("tcp", e["tag"])])
        probes = [ib for tag, ib in by_tag.items() if tag.startswith("probe-udp-")]
        self.assertEqual(len(probes), 1)
        self.assertEqual(probes[0]["port"], xray.probe_port(self.u))
        self.assertEqual(probes[0]["listen"], "127.0.0.1")
        self.assertEqual(probes[0]["settings"]["network"], "udp")
        self.assertIn(probes[0]["port"], xray.guarded_ports(cfg))
        p = net.plan(self.st, self.w.runner)
        self.assertTrue(any("udp dport @gw_xports" in r and "meta skuid != 0 reject" in r
                            for r in net.root_only_rules(p)))
        self.assertFalse(any("udp" in r for r in net.root_only_rules({})))

    def test_only_udp_enabled_probes_reserve_a_datagram_socket(self):
        ps = {(pr, p) for pr, p, _ in xray.internal_ports(self.st, self.pool, self.w.runner)}
        for e in self.pool:
            port = xray.probe_port(e)
            self.assertIn(("tcp", port), ps)
            self.assertEqual(("udp", port) in ps, e["udp"])
        occupied = xray.probe_port(self.u)
        self.w.ss = ('udp   UNCONN 0 0 0.0.0.0:%d 0.0.0.0:* users:(("busy",pid=902,fd=7))\n' % occupied)
        busy = xray.port_conflicts(self.w.runner, self.st, self.pool)
        self.assertEqual(len(busy), 1)
        self.assertIn(":%d/udp" % occupied, busy[0])
        self.w.ss = self.w.ss.replace(str(occupied), str(xray.probe_port(self.h)))
        self.assertFalse(xray.port_conflicts(self.w.runner, self.st, self.pool))

    def test_shared_user_rules_balancers_and_no_dns_bypass(self):
        t, u = self.t["tag"], self.u["tag"]
        d = model.devices(self.st)[0]
        d["access"].append("socks5")
        model.set_route(d, "exit:" + self.t["id"], fail="direct", st=self.st, pool=self.pool)
        self.st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080, "udp": True}
        dec = exits.decision(self.st, pool_exits=self.pool, alive={e["id"] for e in self.pool})
        dec["gw_all"] = t
        with mock.patch.object(Socks5Inbound, "accounts", return_value=[(d, "one", "test")]):
            cfg = xray.render(self.st, {}, self.pool, decision=dec)
        rules = cfg["routing"]["rules"]
        user = [r for r in rules if "one" in r.get("user", ())]
        self.assertEqual([(r.get("network"), r.get("outboundTag")) for r in user[-2:]], [("udp", "block"), ("tcp", t)])
        self.assertTrue(all(r.get("network") == "tcp" for r in rules if r.get("outboundTag") in (t, self.h["tag"])))
        self.assertFalse(xray._plain_block(cfg))
        self.assertEqual(cfg["outbounds"][0]["tag"], "block")
        self.assertEqual(next(r["outboundTag"] for r in rules if r.get("inboundTag") == ["dns-in"]), "proxy-dns")
        self.assertTrue(any(r.get("inboundTag") == [xray.INT_DNS_TAG] and r.get("balancerTag") == "gw-all"
                            and r["network"] == "tcp" for r in rules))
        self.assertEqual([s for s in cfg["dns"]["servers"] if isinstance(s, str)],
                         ["https://%s/dns-query" % ip for ip in xray.INT_DNS_SERVERS])
        bals = {b["tag"]: b for b in cfg["routing"]["balancers"]}
        self.assertEqual(bals["gw-vless-udp"]["selector"], [u])
        self.assertEqual(bals["gw-vless-udp"]["fallbackTag"], "block")
        self.assertNotIn("proxy-dns", {o["tag"] for o in self.config(u)["outbounds"]})
        self.assertNotIn("proxy-dns", {o["tag"] for o in self.config(None, [self.u])["outbounds"]})

    def test_owner_closes_existing_udp_association_only_when_needed(self):
        d = model.devices(self.st)[0]
        d["access"].append("socks5")
        self.st["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080, "udp": True}

        def to(e):
            model.set_route(d, "exit:" + e["id"], fail="block", st=self.st, pool=self.pool)
            dec = exits.decision(self.st, pool_exits=self.pool, alive={x["id"] for x in self.pool})
            dec["gw_all"] = self.t["tag"]
            with mock.patch.object(Socks5Inbound, "accounts", return_value=[(d, "one", "test")]):
                return xray.render(self.st, {}, self.pool, decision=dec)

        on, off, http = to(self.u), to(self.t), to(self.h)
        tags = ["gw-socks5"]
        for cfg in (off, http):
            udp = [r for r in cfg["routing"]["rules"] if r.get("network") == "udp"
                   and r.get("inboundTag") == tags and not r.get("user")]
            self.assertEqual([r["outboundTag"] for r in udp], ["block"])
            self.assertIsNone(xray.hot_plan(on, cfg, tags, owner=True))
            self.assertIsNotNone(xray.hot_plan(cfg, on, tags, owner=True))
        self.assertIsNotNone(xray.hot_plan(off, http, tags, owner=True))
        # A subscription edit changes the ID. With the same gateway the DNS
        # config stays equal, but reused TPROXY ports still need a clean start.
        before = self.config(self.t["tag"])
        write_pool([UDP.replace("udp=1", "udp=0"), TCP, HTTP])
        after = self.config(self.t["tag"], exits.pool(parser=self.parser))
        self.assertTrue(proxy_exit.closes_udp(before, after))
        self.assertIsNone(xray.hot_plan(before, after, [], owner=True))

    def test_deferred_switch_does_not_override_a_udp_balancer_to_tcp_only(self):
        before, after = self.config("direct"), self.config(self.t["tag"])
        self.assertTrue(any(r.get("balancerTag") == "gw-all" and not r.get("network")
                            for r in before["routing"]["rules"]))
        self.assertIsNone(xray.hot_plan(before, after, []))
        decision = {"gw_all": self.t["tag"]}
        fp = collect.fingerprint(self.st, decision, self.pool)
        with mock.patch.object(collect, "_unit_start", return_value=5), \
                mock.patch.object(xray, "has_balancer", return_value=True), \
                mock.patch.object(xray, "balancer_override", return_value=True) as override:
            xray.note_applied("before", 1)
            collect._gw_all(self.w.runner, decision, self.pool, fp)
            override.assert_called_with(self.w.runner, "block", "gw-all")
            xray.note_applied(fp, 2)
            collect._gw_all(self.w.runner, decision, self.pool, fp)
            override.assert_called_with(self.w.runner, self.t["tag"], "gw-all")

    def test_domestic_proxy_respects_membership_and_quota(self):
        write_pool([TCP])
        write_ru_pool([UDP, HTTP])
        all_exits = exits.pool(parser=self.parser, roles=exits.ROLES)
        self.assertEqual([e["role"] for e in all_exits], ["abroad", "ru", "ru"])
        self.assertEqual([e["index"] for e in all_exits], [1, 201, 202])
        cfg = xray.render(self.st, {}, all_exits, decision={"quota_off": [self.h["id"]]})
        foreign, home, off = all_exits
        self.assertEqual(cfg["observatory"]["subjectSelector"], ["gx-"])
        self.assertNotIn(off["tag"], {o["tag"] for o in cfg["outbounds"]})
        self.assertIn(home["tag"], {o["tag"] for o in cfg["outbounds"]})
        self.assertTrue(home["tag"].startswith("gr-"))
        self.assertIn(foreign["tag"], {o["tag"] for o in cfg["outbounds"]})
        self.assertTrue(all(home["tag"] not in b["selector"] for b in cfg["routing"]["balancers"]))

    def test_aaaa_only_proxy_in_both_groups(self):
        write_pool([TCP.replace("192.0.2.5", "socks.example")])
        write_ru_pool([HTTP.replace("[2001:db8::4]", "http.example")])
        with mock.patch.object(exits, "server_family", return_value=6):
            pool = exits.pool(parser=self.parser, roles=exits.ROLES)
            for gateway in (pool[0]["tag"], "block"):
                cfg = self.config(gateway, pool)
                dns6 = [s for s in cfg["dns"]["servers"] if isinstance(s, dict)
                        and s["address"] == "localhost" and s.get("queryStrategy") == "UseIPv6"]
                self.assertEqual(dns6[0]["domains"], ["full:http.example", "full:socks.example"])
                for e in pool:
                    ob = next(o for o in cfg["outbounds"] if o["tag"] == e["tag"])
                    self.assertEqual(ob["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv6")

    def test_udp_snapshot_cadence_and_expiry(self):
        eid = self.u["id"]
        pol = policy.load(self.st, self.pool)
        probe = {e["id"]: {"alive": True} for e in self.pool}
        with mock.patch.object(proxy_exit, "check_udp", return_value={eid: False}) as check:
            collect._proxy_udp(self.st, pol, self.pool, {}, probe, 1000)
            collect._proxy_udp(self.st, pol, self.pool, {}, probe, 1010)
            self.assertEqual(check.call_count, 1)
            self.assertEqual(set(check.call_args[0][0]), {eid})
        snap = exits.merge({}, probe, [eid])[0]
        self.assertTrue(snap["exits"][eid]["alive"])
        snap = exits.merge(snap, {eid: {"alive": True}}, [eid])[0]
        exits.save_snapshot(snap)
        self.assertNotIn("proxy_udp", util.read_text(exits.snapshot_path()))
        new = exits.load_snapshot()
        self.assertEqual(exits.public(self.u, self.st, new)["udp_status"], "failed")
        new["exits"][eid]["proxy_udp"]["ok"] = True
        self.assertEqual(exits.public(self.u, self.st, new)["udp_status"], "ok")
        self.now += proxy_exit.UDP_FRESH + 1
        self.assertEqual(exits.public(self.u, self.st, new)["udp_status"], "unknown")


class EditProxy(S1World):
    def test_toggle_keeps_placement_and_routes(self):
        result = ops.exit_add(self.w.runner, TCP, group="main")
        eid = result["added"][0]["id"]
        policy_ops.exit_set(self.w.runner, eid, name="Sample")
        with state.transaction() as st:
            model.set_default_route(st, "exit:" + eid, "block", pool=exits.pool(self.w.runner))
        where = policy.tier_of(policy.load(state.load(), exits.pool(self.w.runner)), eid)[1]
        preview = policy_ops.exit_edit(self.w.runner, eid, udp=True, dry=True)
        self.assertTrue(preview["changed"])
        self.assertIn(TCP, exits.pool_lines())
        result = policy_ops.exit_edit(self.w.runner, eid, udp=True)
        self.assertTrue(result["changed"])
        new = result["id"]
        self.assertNotEqual(eid, new)
        self.assertIn(TCP.replace("udp=0", "udp=1"), exits.pool_lines())
        st = state.load()
        self.assertEqual(model.exit_pref(st, new)["name"], "Sample")
        self.assertEqual(exits.default_route(st)["via"], "exit:" + new)
        self.assertEqual(policy.tier_of(policy.load(st, exits.pool(self.w.runner)), new)[1], where)
