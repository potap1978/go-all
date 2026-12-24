"""TrustTunnel inbound, step В2 (handoff/SPEC-TT-2026-11-02.md §4.6, §6.1, §8 «В2»): the SOCKS bridge ``gw-tt`` of the
gateway xray — the inbound (no sniffing, the accounts of the TT devices), the chains ``tt-<login>-…`` by the helper taken
out of SOCKS5 (whose output stays byte for byte: the golden ``socks5-golden.json`` was written BEFORE the helper moved),
the UDP of the bridge (one path or closed), ``gw-tt`` among the clients of the block of private addresses, nft (the
bridge port by uid, the server only to 127.0.0.1) and the places of ``XRAY_BRIDGED`` (pending, collect, trace).

Golden: tests/fixtures/gw/tt/ (``KASKAD_GOLDEN_UPDATE=1`` rewrites them — review the diff)."""

import copy
import json
import os
import types
import unittest
from unittest import mock

from kaskad.gw import collect, exits, model, pending, registry, trace, xray
from kaskad.gw.inbounds import tt as ttm
from tests import realbin
from tests.fakes_gw import (strip_client_dns_and_sniff, strip_pipe_buffer, unseal_legs,
                            unstage_outbound_mss, unstage_vless_mux)
from tests.gw.s1_xray import S1Case

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "fixtures", "gw", "tt")


def golden(case, name, doc):
    p = os.path.join(GOLDEN, name)
    text = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    if os.environ.get("KASKAD_GOLDEN_UPDATE"):
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return
    with open(p, encoding="utf-8") as f:
        case.assertEqual(text, f.read(), "golden %s differs (KASKAD_GOLDEN_UPDATE=1 rewrites it)" % name)


class Socks5ByteForByteTest(S1Case):
    """The helper of the chains moved out of ``Socks5Inbound`` (В2): SOCKS5 draws exactly what it drew before — per
    account (lists of «Россия напрямую» per user, the route of the device, a pin), the UDP rule (one path, different
    paths, UDP off) and the whole render of xray (the shared lists of stage 1, the balancers, the order)."""

    def outputs(self):
        s5 = registry.get("socks5")
        out = {}
        self.node()
        out["udp_off"] = {"inbounds": s5.xray_inbounds(self.st, self.sec), "routing": s5.xray_routing(self.st, self.sec)}
        self.st["gateway"]["inbounds"]["socks5"]["udp"] = True
        out["udp_mixed"] = {"routing": s5.xray_routing(self.st, self.sec), "udp": s5.udp_target(self.st, self.sec)}
        out["render_mixed"] = self.render()
        for d in self.st["gateway"]["devices"]:
            d["route"] = {"via": "pool", "fail": "block"}
        self.st["gateway"]["users"][1]["route"] = None
        out["udp_one"] = {"routing": s5.xray_routing(self.st, self.sec), "udp": s5.udp_target(self.st, self.sec)}
        out["render_one"] = self.render()
        self.dev("d-00000002")["route"] = {"via": "exit:" + self.bid, "fail": "block"}
        out["render_pin"] = self.render()
        out["pins"] = s5.xray_routing(self.st, self.sec, lambda route, dev: (
            {"outboundTag": "gx-" + dev["id"]} if dev else {"balancerTag": "gw-all"}))
        return out

    def test_socks5_output_is_byte_for_byte(self):
        out = self.outputs()
        self.assertTrue(any(r.get("network") == "udp" for r in out["udp_one"]["routing"]))       # the scenarios bite
        self.assertFalse(any(r.get("network") == "udp" for r in out["udp_mixed"]["routing"]))
        self.assertTrue(any(str(r.get("ruleTag", "")).startswith("sk-") and "domain" in r
                            for r in out["udp_off"]["routing"]))                                  # lists per user
        for k in ("render_mixed", "render_one", "render_pin"):    # T-25: the AWG leg ForceIPv4; 3.4.12: sniff/DNS/buf/MSS/mux
            self.assertEqual(unseal_legs(out[k]), 1, k)
            self.assertEqual(unstage_outbound_mss(out[k]), 2, k)
            self.assertEqual(unstage_vless_mux(out[k]), 2, k)
            self.assertEqual(strip_pipe_buffer(out[k]), 1, k)
            n_sniff, n_obs, _ = strip_client_dns_and_sniff(out[k])
            self.assertEqual((n_sniff, n_obs), (1, 2), k)
        golden(self, "socks5-golden.json", json.loads(json.dumps(out).replace(self.root, "")))


TT_UID = 991
REAL_TARGET = exits.target                      # S1Case fakes it for the render; the trace wants the real one
KNOWN = model.INBOUND_KINDS                    # «tt» — a known kind since the joint С-3


class BridgeCase(S1Case):
    """S1Case (three devices, the pool, SOCKS5, the lists ready) + TrustTunnel: every device has «tt» and its own TT
    password; ``tt`` is a known kind (the joint С-3) — xray.render takes the adapter in."""

    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(model, "INBOUND_KINDS", KNOWN),
                  mock.patch.object(ttm, "_getpwnam", lambda name: types.SimpleNamespace(pw_uid=TT_UID))):
            p.start()
            self.addCleanup(p.stop)
        self.tt = registry.get("tt")

    def tt_node(self, socks=True):
        self.node(socks=socks)
        self.st["gateway"]["inbounds"]["tt"] = {"enabled": True, "port": 24443, "h3": True, "on443": False,
                                                "cert": "auto"}
        for d in self.st["gateway"]["devices"]:
            d["access"].append("tt")
            self.sec[ttm.password_key(d["id"])] = "tt-pw-" + d["id"][-4:]
        return self.st

    def same_route(self):
        for d in self.st["gateway"]["devices"]:
            d["route"] = {"via": "pool", "fail": "block"}
        self.st["gateway"]["users"][1]["route"] = None


def strip(rules, tag):
    out = []
    for r in rules:
        r = dict(r)
        r.pop("ruleTag", None)
        r["inboundTag"] = ["X" if t == tag else t for t in r["inboundTag"]]
        out.append(r)
    return out


class BridgeAdapterTest(BridgeCase):
    def test_the_inbound(self):
        self.tt_node()
        self.st["gateway"]["devices"][2]["access"].remove("tt")            # a device without TrustTunnel
        ib = self.tt.xray_inbounds(self.st, self.sec)
        self.assertEqual(ib, [{"tag": "gw-tt", "listen": "127.0.0.1", "port": 13090, "protocol": "socks",
                               "settings": {"auth": "password", "udp": True,
                                            "accounts": [{"user": "router-0002", "pass": "tt-pw-0002"},
                                                         {"user": "telefon-0001", "pass": "tt-pw-0001"}]}}])
        self.assertNotIn("sniffing", ib[0])                                  # Р-5: never sniffing on the bridge
        self.assertNotIn("socks5", json.dumps(ib))                          # TT passwords only, never SOCKS5's
        self.sec.pop(ttm.password_key("d-00000001"))                        # no password yet: not in the bridge
        self.assertEqual([a["user"] for a in self.tt.xray_inbounds(self.st, self.sec)[0]["settings"]["accounts"]],
                         ["router-0002"])
        self.st["gateway"]["inbounds"]["tt"]["enabled"] = False
        self.assertEqual((self.tt.xray_inbounds(self.st, self.sec), self.tt.xray_routing(self.st, self.sec)), ([], []))

    def test_no_account_no_inbound(self):
        self.tt_node()
        for d in self.st["gateway"]["devices"]:
            self.sec.pop(ttm.password_key(d["id"]))
        self.assertEqual(self.tt.xray_inbounds(self.st, self.sec), [])
        self.assertIsNone(self.tt.udp_target(self.st, self.sec))
        self.assertEqual(self.tt.xray_routing(self.st, self.sec), [])

    def test_chains_are_those_of_socks5(self):
        """The same devices on SOCKS5 and on the bridge: the same chains (per-user lists, the route, a pin), only the tag
        of the inbound and the prefix ``tt-`` differ; the UDP rule ``tt-_udp-…`` after the chains."""
        self.tt_node()
        self.st["gateway"]["inbounds"]["socks5"]["udp"] = True
        self.same_route()
        s5 = registry.get("socks5")
        for target in (None, lambda route, dev: {"outboundTag": "gx-" + dev["id"]} if dev else {"balancerTag": "gw-all"}):
            a, b = s5.xray_routing(self.st, self.sec, target), self.tt.xray_routing(self.st, self.sec, target)
            self.assertEqual(strip(b, "gw-tt"), strip(a, "gw-socks5"))
        rules = self.tt.xray_routing(self.st, self.sec)
        self.assertTrue(any("domain" in r for r in rules))                  # the lists of «Россия напрямую» per user
        for r in rules:
            self.assertEqual(r["inboundTag"], ["gw-tt"])
            self.assertRegex(r["ruleTag"], r"^tt-(telefon-0001|router-0002|noutbuk-0003|_udp)-[0-9a-f]{10}-\d+$")
        self.assertEqual(rules[-1]["network"], "udp")
        self.assertEqual(rules[-1]["balancerTag"], "pool")
        self.assertTrue(rules[-1]["ruleTag"].startswith("tt-_udp-"))
        self.assertNotIn("user", rules[-1])

    def test_udp_one_path_or_closed(self):
        self.tt_node()
        self.assertIsNone(self.tt.udp_target(self.st, self.sec))           # three routes: closed, never somebody else's
        self.assertFalse([r for r in self.tt.xray_routing(self.st, self.sec) if r.get("network") == "udp"])
        self.same_route()
        self.assertEqual(self.tt.udp_target(self.st, self.sec), {"balancerTag": "pool"})
        self.assertEqual(self.tt.udp_target(self.st, self.sec, lambda route, dev: {"outboundTag": "gx-a"}),
                         {"outboundTag": "gx-a"})                             # one pin of all: by the device
        self.st["gateway"]["devices"][0]["access"] = ["socks5"]              # only the TT accounts count, not SOCKS5 …
        self.st["gateway"]["devices"][0]["route"] = {"via": "direct", "fail": "block"}
        self.assertEqual(self.tt.udp_target(self.st, self.sec), {"balancerTag": "pool"})
        self.st["gateway"]["devices"][1]["route"] = {"via": "direct", "fail": "block"}
        self.assertIsNone(self.tt.udp_target(self.st, self.sec))           # … and theirs differ now


class BridgeRenderTest(BridgeCase):
    def test_render(self):
        """The bridge in the whole config of xray: its inbound without sniffing, ``gw-tt`` among the clients of the
        block of private addresses, of the node's addresses and of localhost, its chains among the hot ones."""
        self.tt_node()
        cfg = self.render()
        ib = [i for i in cfg["inbounds"] if i.get("tag") == "gw-tt"]
        self.assertEqual(len(ib), 1)
        self.assertEqual(ib[0].get("sniffing"), xray.CLIENT_SNIFF)
        rules = cfg["routing"]["rules"]
        priv = [r for r in rules if r.get("outboundTag") == "block" and "ip" in r and "tproxy-in" in r["inboundTag"]]
        local = [r for r in rules if r.get("domain") == ["full:localhost"] and "tproxy-in" in r["inboundTag"]]
        self.assertTrue(priv and local)
        for r in priv + local:
            self.assertIn("gw-tt", r["inboundTag"])
        first_tt = min(i for i, r in enumerate(rules) if str(r.get("ruleTag", "")).startswith("tt-"))
        self.assertLess(rules.index(priv[0]), first_tt)
        self.assertIn("gw-tt", xray.hot_tags(self.st, self.sec))
        self.assertEqual(xray.add_modes(self.st, self.sec)["gw-tt"], xray.WHOLE)   # an account: the bridge replaced whole
        self.assertIn("gw-tt", xray.whole_tags())                           # (T-3318 С-2: never a restart of xray)
        self.assertEqual(cfg["outbounds"][0]["tag"], "block")
        self.assertIn("tt-", xray.hot_prefixes())
        self.assertFalse([r for r in rules if "gw-tt" in r.get("inboundTag", []) and r.get("outboundTag") == "direct"
                          and "user" not in r and "domain" not in r and "ip" not in r])   # no way out for all of TT
        ok = realbin.xray_check(cfg)
        if ok is not None:
            self.assertTrue(ok[0], ok[1][-500:])

    def test_a_route_moves_live_a_new_account_replaces_the_bridge(self):
        self.tt_node(socks=False)
        old = self.render()
        tags = xray.hot_tags(self.st, self.sec)
        self.assertEqual(tags, ["gw-tt"])
        self.dev("d-00000001")["route"] = {"via": "direct", "fail": "block"}
        new = self.render()
        plan = xray.hot_plan(old, new, tags, modes=xray.add_modes(self.st, self.sec))
        self.assertIsNotNone(plan)                                          # its chain through the API, no restart
        self.assertTrue(any(str(t).startswith("tt-telefon-0001-") for t in plan["rm_rules"]) or plan["routing"])
        self.st["gateway"]["devices"].append(dict(copy.deepcopy(self.dev("d-00000001")), id="d-00000009",
                                                  login="planshet-0009", access=["tt"]))
        self.sec[ttm.password_key("d-00000009")] = "tt-pw-0009"
        self.assertIsNone(xray.hot_plan(new, self.render(), tags, modes=xray.add_modes(self.st, self.sec)))  # no whole
        plan = xray.hot_plan(new, self.render(), tags, modes=xray.add_modes(self.st, self.sec), whole=xray.whole_tags())
        self.assertEqual((plan["rm_inbounds"], [i["tag"] for i in plan["add_inbounds"]]), (["gw-tt"], ["gw-tt"]))

    def test_no_tt_before_the_joint(self):
        """Before С-3 «tt» is no known kind: the config of xray is that of 3.3.7.16 even with a record of TT."""
        self.node()
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in KNOWN if k != "tt")):
            plain = self.render()
            self.tt_node()
            with_record = self.render()
        self.assertEqual(with_record, plain)                                 # byte for byte: TT is not there at all
        self.assertIn("gw-tt", json.dumps(self.render()))                   # after С-3 it is


class NftTest(BridgeCase):
    def test_rules(self):
        self.tt_node()
        self.assertEqual(ttm.nft_rules(self.st), {
            "out": ["ip daddr 127.0.0.1 meta l4proto { tcp, udp } th dport 13090 meta skuid != { 0, 991 } reject",
                    "meta skuid 991 ct direction original ip daddr != 127.0.0.1 drop",
                    "meta skuid 991 ct direction original ip daddr 127.0.0.1 meta l4proto { tcp, udp } th dport != 13090 "
                    "drop"],
            "out6": ["meta skuid 991 ct direction original drop"]})
        self.st["gateway"]["inbounds"]["tt"]["enabled"] = False             # switched off: the fence stays
        self.assertEqual(len(ttm.nft_rules(self.st)["out"]), 3)

    def test_no_user_yet_root_alone(self):
        self.tt_node()
        with mock.patch.object(ttm, "_getpwnam", mock.Mock(side_effect=KeyError("kaskad-tt"))):
            self.assertEqual(ttm.nft_rules(self.st), {
                "out": ["ip daddr 127.0.0.1 meta l4proto { tcp, udp } th dport 13090 meta skuid != 0 reject"],
                "out6": []})

    def test_nothing_without_the_inbound(self):
        self.node()
        self.assertEqual(ttm.nft_rules(self.st), {"out": [], "out6": []})
        self.tt_node()
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in KNOWN if k != "tt")):
            self.assertEqual(ttm.nft_rules(self.st), {"out": [], "out6": []})      # before С-3: the table as before


class BridgedPlacesTest(BridgeCase):
    """§6.1, the places of ``XRAY_BRIDGED`` of step В2: xray decides for the TT devices."""

    def test_pending(self):
        self.assertTrue(pending.via_xray("tt", {"port": 24444}))
        self.assertFalse(pending.via_xray("tt", {"mtu": 1280}))

    def test_trace(self):
        self.assertIn("tt", trace.XRAY_IN)
        self.tt_node(socks=False)
        d = self.dev("d-00000001")
        d["access"] = ["tt"]
        with mock.patch.object(exits, "target", REAL_TARGET):
            ctx = trace.context(self.st, pool=self.pool, snap=exits.load_snapshot(), v=None, table={}, dns_feats={},
                                socks_files={})
            res = trace.trace(self.st, d["id"], "8.8.8.8", ctx=ctx, resolver=lambda name: ([], "нет"))
        self.assertTrue(res["who"]["socks"])
        self.assertTrue(any("TrustTunnel" in n and "xray" in n for n in res["notes"]), res["notes"])

    def test_collect_fingerprint(self):
        """The decision of xray depends on the targets of the TT devices: another pin of one — another fingerprint."""
        self.tt_node(socks=False)
        for d in self.st["gateway"]["devices"]:
            d["access"] = ["tt"]
        dec = self.dec()
        a = collect.fingerprint(self.st, dec, self.pool)
        dec = self.dec(pins={"d-00000001": self.bid, "d-00000002": self.bid, "d-00000003": self.vid})
        self.assertNotEqual(a, collect.fingerprint(self.st, dec, self.pool))


if __name__ == "__main__":
    unittest.main()
