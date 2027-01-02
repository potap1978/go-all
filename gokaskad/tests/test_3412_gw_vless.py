"""Regression tests for goKaskad K-3 3.4.12 gateway fixes (Track 1):

1. Item 1 [BLOCKER]:
   - Plain DNS (port 53 TCP/UDP) interception on Xray client inbounds (gw-vless, gw-socks5, gw-hy2, gw-tt)
     above ``blocked_ips`` -> hardcoded local dnsmasq freedom redirects (``gw-dns-ru`` 10.77.0.1:5394 for
     eligible ``ru_direct`` users when ``kaskad-gw-dnsru`` is wanted, ``gw-dns-local`` 10.77.0.1:5354 for
     ``all_exit`` users and safe fallback when kernel inbounds are disabled).
   - ``gw_out`` explicitly permits ``meta skuid <kaskad-xray>`` TCP/UDP to ``10.77.0.1:{5354, 5394}`` before
     ``xray_fence`` while keeping all other ports/private targets blocked.
   - Raw-IP domain sniffing (``destOverride: ["http", "tls", "quic"]``) on Xray client inbounds with
     ``routeOnly: False`` (SSRF guardrail Р-5, SPEC-TT-2026-11-02.md:67): Russian YouTube GGC raw-IP TLS/QUIC
     connections match ``geosite:youtube -> gx-<exit>`` and dial ``domain:port`` on the exit; spoofed public
     SNI to ``169.254.169.254`` never dials ``169.254.169.254``; spoofed SNI resolving to private IP is blocked
     by ``IPOnDemand`` + ``blocked_ips``; BitTorrent handshakes remain blocked when ``block_torrent=True``.
2. Item 2 [SERIOUS]:
   - Xray ``policy.levels["0"]["bufferSize"] == 512`` (512 KiB internal relay pipe vs 4 KiB default).
   - ``net.core.rmem_max`` and ``net.core.wmem_max`` raised to ``8388608`` (8 MiB) in ``install.sh``
     (``90-kaskad-tuning.conf``) and on gateway ``nft.apply`` (``net.ensure_socket_buffers``) without lowering
     higher admin-configured values.
3. Item 3 [SERIOUS]:
   - ``exits.decision()`` recomputes ``gw_all`` via ``assign.gw_all`` immediately when the stored ``gw_all``
     exit is disabled (``"off"``) or missing, eliminating the 10s deleted-outbound DNS blackhole.
   - ``xray._hot_calls`` applies ``bo -b gw-all <want_all>`` before ``rmo`` even on incremental rule updates
     (``plan["routing"] is None``) whenever ``gw_all`` changed or its previous outbound is being removed.
"""

import copy
import hashlib
import json
import os
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from kaskad import nft, paths, secrets, state, util
from kaskad.gw import dns, exits, net, pins, policy as P, v6net, xray
from kaskad.rules import apply as rules_apply, lists
from tests import fakes_gw, realbin
from tests.gw.test_xray_fence_u1 import CLAUSES, LOCAL, XRAY_UID, pkt, verdict
from tests.test_gw_vless import VlessCase, consented
from tests.test_rules_gw import RulesGwCase

MAN = {"geosite": {"codes": [c.upper() for c in lists.CATEGORIES]}, "geoip": {"codes": ["DIRECT"]}}


class VlessDnsAndSniffingTest(VlessCase):
    def setUp(self):
        super().setUp()
        self.enabled_world()
        write = [fakes_gw.VLESS_A, fakes_gw.VLESS_B]
        fakes_gw.write_pool(write)
        self.pool = exits.pool(self.w.runner)
        self.vid = self.pool[0]["id"]
        self.bid = self.pool[1]["id"]
        rc, _, err = self.run_json("gw", "inbound", "install", "wg")
        self.assertEqual(rc, 0, err)
        rc, _, err = self.run_json("gw", "inbound", "install", "vless")
        self.assertEqual(rc, 0, err)
        self.ok("gw", "user", "add", "Artem")
        self.ok("gw", "user", "add", "Bob")
        rc1, doc1, err1 = self.run_json("gw", "device", "add", "Artem", "iPhone", "--platform", "ios",
                                        "--access", "wg,vless")
        self.assertEqual(rc1, 0, err1)
        self.dev_ru = doc1["device"]
        rc2, doc2, err2 = self.run_json("gw", "device", "add", "Bob", "Laptop", "--platform", "macos",
                                        "--access", "wg,vless")
        self.assertEqual(rc2, 0, err2)
        self.dev_all = doc2["device"]
        with state.transaction() as st:
            consented(st)
            st["gateway"]["rules"] = {"default": "all_exit", "block_ads": True, "block_torrent": False}
            for u in st["gateway"]["users"]:
                if u["name"] == "Artem":
                    u["rules"] = "ru_direct"
                else:
                    u["rules"] = "all_exit"
        self.st = state.load()
        self.sec = secrets.load()

    def _render(self, st=None, pool=None, block_torrent=False):
        st = copy.deepcopy(self.st if st is None else st)
        st["gateway"]["rules"]["block_torrent"] = block_torrent
        pool = self.pool if pool is None else pool
        with mock.patch.object(rules_apply, "manifest", lambda *a, **kw: copy.deepcopy(MAN)), \
                mock.patch.object(rules_apply, "ready", lambda *a, **kw: True), \
                mock.patch.object(rules_apply, "groups", lambda *a, **kw: {
                    "block": ["ads.example"], "force": ["youtube.com", "googlevideo.com"],
                    "direct": ["yandex.example"], "missing": []}):
            dec = exits.decision(st, pool_exits=pool, alive={e["id"] for e in pool})
            cfg = xray.render(st, self.sec, pool, ["203.0.113.10"], dec)
            xray.ru_guard(st, cfg)
            return cfg

    def test_client_inbounds_always_have_safe_routeonly_false_sniffing(self):
        for bt in (False, True):
            cfg = self._render(block_torrent=bt)
            by_tag = {ib["tag"]: ib for ib in cfg["inbounds"]}
            self.assertEqual(
                by_tag["gw-vless"].get("sniffing"),
                {"enabled": True, "destOverride": ["http", "tls", "quic"],
                 "metadataOnly": False, "routeOnly": False},
            )
            # Kernel TPROXY inbounds never get domain destOverride: empty destOverride when bt=True, absent when False
            if bt:
                self.assertEqual(by_tag["tproxy-in"].get("sniffing"),
                                 {"enabled": True, "destOverride": [], "metadataOnly": False, "routeOnly": True})
            else:
                self.assertNotIn("sniffing", by_tag["tproxy-in"])
            # Internal inbounds never sniff
            for internal in ("dns-in", "dns-in2", "pool-socks", "stats-in", "metrics-in"):
                if internal in by_tag:
                    self.assertNotIn("sniffing", by_tag[internal])

    def test_port53_redirected_above_blocked_ips_per_user_profile_and_vless_only_dnsru(self):
        cfg = self._render()
        obs = {o["tag"]: o for o in cfg["outbounds"]}
        self.assertEqual(
            obs[xray.LOCAL_DNS_TAG]["settings"],
            {
                "redirect": "10.77.0.1:%d" % dns.PORT,
                "domainStrategy": "ForceIPv4",
                "userLevel": xray.DNS_USER_LEVEL,
                "finalRules": [{"action": "allow", "ip": ["10.77.0.1/32"], "port": str(dns.PORT)}],
            },
        )
        self.assertEqual(
            obs[xray.LOCAL_DNS_RU_TAG]["settings"],
            {
                "redirect": "10.77.0.1:%d" % dns.PORT_RU,
                "domainStrategy": "ForceIPv4",
                "userLevel": xray.DNS_USER_LEVEL,
                "finalRules": [{"action": "allow", "ip": ["10.77.0.1/32"], "port": str(dns.PORT_RU)}],
            },
        )
        # Default first outbound remains block, and last two remain direct + fail-block
        tags = [o["tag"] for o in cfg["outbounds"]]
        self.assertEqual(tags[0], "block")
        self.assertEqual(tags[-2:], ["direct", xray.FAIL_BLOCK])
        self.assertEqual(xray.freedom_leaks(cfg), [])

        rules = cfg["routing"]["rules"]
        idx_ru_dns = next(i for i, r in enumerate(rules)
                          if r.get("port") == 53 and r.get("outboundTag") == xray.LOCAL_DNS_RU_TAG)
        idx_loc_dns = next(i for i, r in enumerate(rules)
                           if r.get("port") == 53 and r.get("outboundTag") == xray.LOCAL_DNS_TAG)
        idx_blocked = next(i for i, r in enumerate(rules)
                           if "192.168.0.0/16" in (r.get("ip") or []) and "gw-vless" in (r.get("inboundTag") or []))
        self.assertLess(idx_ru_dns, idx_loc_dns)
        self.assertLess(idx_loc_dns, idx_blocked, "port 53 redirect must sit above blocked_ips for 192.168.1.1:53 Wi-Fi DNS")
        self.assertEqual(rules[idx_ru_dns]["user"], [self.dev_ru["login"]])
        self.assertEqual(rules[idx_ru_dns]["inboundTag"], ["gw-vless"])
        self.assertNotIn("user", rules[idx_loc_dns])
        self.assertEqual(rules[idx_loc_dns]["inboundTag"], ["gw-vless"])

        # Wave 2 [С-2]: when WG/kernel inbounds are disabled on a VLESS-only node with Artem (ru_direct) and Bob (all_exit),
        # kaskad-gw-dnsru IS STILL wanted (without kernel nftset= lines), so Artem's :53 still uses 10.77.0.1:5394
        # while Bob's :53 uses 10.77.0.1:5354!
        st_no_wg = copy.deepcopy(self.st)
        st_no_wg["gateway"]["inbounds"]["wg"]["enabled"] = False
        with mock.patch.object(rules_apply, "ready", lambda *a, **kw: True), \
                mock.patch.object(rules_apply, "groups", lambda *a, **kw: {
                    "block": ["ads.example"], "force": ["youtube.com"],
                    "direct": ["yandex.example"], "missing": []}):
            self.assertFalse(rules_apply.kernel_clients(st_no_wg))
            self.assertTrue(rules_apply.dnsru_clients(st_no_wg))
            self.assertTrue(dns.ru_wanted(st_no_wg))
            ru_conf = dns.ru_text_of(st_no_wg, True)
            self.assertIn("yandex.example", ru_conf)
            self.assertNotIn("nftset=", ru_conf)
        cfg_no_wg = self._render(st=st_no_wg)
        port53_rules = [r for r in cfg_no_wg["routing"]["rules"] if r.get("port") == 53]
        self.assertEqual([r["outboundTag"] for r in port53_rules],
                         [xray.LOCAL_DNS_RU_TAG, xray.LOCAL_DNS_TAG])

        # When every active user is all_exit, kaskad-gw-dnsru is NOT wanted and :53 uses only gw-dns-local
        st_all_exit = copy.deepcopy(st_no_wg)
        for u in st_all_exit["gateway"]["users"]:
            u["rules"] = "all_exit"
        with mock.patch.object(rules_apply, "ready", lambda *a, **kw: True), \
                mock.patch.object(rules_apply, "groups", lambda *a, **kw: {
                    "block": ["ads.example"], "force": ["youtube.com"],
                    "direct": ["yandex.example"], "missing": []}):
            self.assertFalse(dns.ru_wanted(st_all_exit))
        cfg_all_exit = self._render(st=st_all_exit)
        port53_all = [r for r in cfg_all_exit["routing"]["rules"] if r.get("port") == 53]
        self.assertEqual([r["outboundTag"] for r in port53_all], [xray.LOCAL_DNS_TAG])

    def test_wave2_int_dns_local_cache_query_strategy_and_outage_hot_switch(self):
        # 1) Mixed node (Artem ru_direct + Bob all_exit) with live foreign exits:
        #    - queryStrategy is UseIPv4 when V6T is off (0 redundant AAAA queries)
        #    - gw-dns-int routes to gw-dns-local (10.77.0.1:5354) -> local RAM cache hit & zero Р-Г9 leak for Bob
        cfg_up = self._render()
        self.assertEqual(cfg_up["dns"]["queryStrategy"], "UseIPv4")
        int_up = next(r for r in cfg_up["routing"]["rules"] if r.get("inboundTag") == [xray.INT_DNS_TAG])
        self.assertEqual(int_up.get("outboundTag"), xray.LOCAL_DNS_TAG)

        # 2) Same mixed node when ALL foreign exits die (alive=set()):
        #    - Bob (all_exit, fail=block) is closed with FAIL_BLOCK above blocked_ips (so Bob never triggers IPOnDemand)
        #    - Artem (ru_direct) keeps :53 -> gw-dns-ru AND Russian direct rules
        #    - gw-dns-int hot-switches via adrules (hot_plan != None, zero Xray restart!) to gw-dns-ru (10.77.0.1:5394)
        with mock.patch.object(rules_apply, "manifest", lambda *a, **kw: copy.deepcopy(MAN)), \
                mock.patch.object(rules_apply, "ready", lambda *a, **kw: True), \
                mock.patch.object(rules_apply, "groups", lambda *a, **kw: {
                    "block": ["ads.example"], "force": ["youtube.com", "googlevideo.com"],
                    "direct": ["yandex.example"], "missing": []}):
            dec_down = exits.decision(self.st, pool_exits=self.pool, alive=set())
            cfg_down = xray.render(self.st, self.sec, self.pool, ["203.0.113.10"], dec_down)
            xray.ru_guard(self.st, cfg_down)
        int_down = next(r for r in cfg_down["routing"]["rules"] if r.get("inboundTag") == [xray.INT_DNS_TAG])
        self.assertEqual(int_down.get("outboundTag"), xray.LOCAL_DNS_RU_TAG)
        rules_down = cfg_down["routing"]["rules"]
        idx_bob_closed = next(i for i, r in enumerate(rules_down)
                              if r.get("user") == [self.dev_all["login"]] and r.get("outboundTag") == xray.FAIL_BLOCK)
        idx_first_ip = next(i for i, r in enumerate(rules_down) if r.get("ip"))
        self.assertLess(idx_bob_closed, idx_first_ip)
        plan = xray.hot_plan(cfg_up, cfg_down, ["gw-vless"])
        self.assertIsNotNone(plan, "foreign exit outage switch must apply via hot API without restarting Xray")

        # 3) Single-profile ru_direct node (all active Xray users are ru_direct): gw-dns-int ALWAYS routes to gw-dns-ru
        st_ru_only = copy.deepcopy(self.st)
        for u in st_ru_only["gateway"]["users"]:
            u["rules"] = "ru_direct"
        cfg_ru_only = self._render(st=st_ru_only)
        int_ru = next(r for r in cfg_ru_only["routing"]["rules"] if r.get("inboundTag") == [xray.INT_DNS_TAG])
        self.assertEqual(int_ru.get("outboundTag"), xray.LOCAL_DNS_RU_TAG)

        # 4) SPEC-V6T §5 (v6x.py / test_v6_xray.py): toggling V6T (v6net.on) keeps cfg["dns"] static (UseIPv4, hot-switchable)
        st_v6 = copy.deepcopy(self.st)
        st_v6["gateway"]["v6"] = {"enabled": True, "prefix": "fd42:7777:1::/48", "dns6": True}
        with mock.patch.object(v6net, "on", lambda *_a, **_kw: True):
            cfg_v6 = self._render(st=st_v6)
        self.assertEqual(cfg_v6["dns"]["queryStrategy"], "UseIPv4")
        self.assertEqual(cfg_v6["dns"], cfg_up["dns"])

    def test_wave2_dnsmasq_capacity_secondary_upstream_and_dns_in_conn_idle(self):
        # [С-3]: dnsmasq cache-size=4096, dns-forward-max=1024, dual pool upstreams 127.0.0.1#10853 & 127.0.0.1#10855
        dtext, _ = dns.text_of(self.st, True)
        self.assertIn("cache-size=4096\n", dtext)
        self.assertIn("dns-forward-max=1024\n", dtext)
        self.assertIn("server=127.0.0.1#10853\n", dtext)
        self.assertIn("server=127.0.0.1#10855\n", dtext)

        # Xray dns-in (10853 -> 1.1.1.1:53) + dns-in2 (10855 -> 1.0.0.1:53), userLevel: 1, policy.levels["1"].connIdle=15
        cfg = self._render()
        by_tag = {ib["tag"]: ib for ib in cfg["inbounds"]}
        self.assertEqual(by_tag["dns-in"]["port"], 10853)
        self.assertEqual(by_tag["dns-in"]["settings"]["address"], "1.1.1.1")
        self.assertEqual(by_tag["dns-in"]["settings"]["userLevel"], 1)
        self.assertEqual(by_tag["dns-in2"]["port"], 10855)
        self.assertEqual(by_tag["dns-in2"]["settings"]["address"], "1.0.0.1")
        self.assertEqual(by_tag["dns-in2"]["settings"]["userLevel"], 1)
        self.assertEqual(cfg["policy"]["levels"]["1"], xray.DNS_LEVEL_POLICY)
        self.assertEqual(cfg["policy"]["levels"]["1"]["connIdle"], 15)
        self.assertEqual(cfg["policy"]["levels"]["1"]["uplinkOnly"], 1)
        self.assertEqual(cfg["policy"]["levels"]["1"]["downlinkOnly"], 2)
        # policy.levels["1"] is also emitted when pool_tags is empty if extra_tags (Xray client inbound) is present
        cfg_no_pool = self._render(pool=[])
        self.assertEqual(cfg_no_pool["policy"]["levels"]["1"], xray.DNS_LEVEL_POLICY)
        # Port 10855 is registered in internal_ports (clash detection) and NOT in guarded_ports (unprivileged dnsmasq)
        iports = {(pr, port) for pr, port, _ in xray.internal_ports(self.st, self.pool)}
        self.assertIn(("tcp", 10855), iports)
        self.assertIn(("udp", 10855), iports)
        self.assertNotIn(10855, xray.guarded_ports(cfg))

    def test_wave2_gw_fwd6_fast_icmpv6_reject_when_v6t_off(self):
        # [З-4]: When V6T is off, gw_fwd6 rejects client IPv6 immediately with ICMPv6 admin-prohibited
        st = copy.deepcopy(self.st)
        st["gateway"]["inbounds"]["ikev2"] = {"enabled": True}
        r6_off = net.rules6(st)
        self.assertTrue(all("reject with icmpv6 type admin-prohibited" in r for r in r6_off), r6_off)
        self.assertIn("meta ipsec exists reject with icmpv6 type admin-prohibited", r6_off)
        # When V6T is on, tail spoof-guard rules remain silent drops
        with mock.patch.object(v6net, "on", lambda *_a, **_kw: True):
            r6_on = net.rules6(st)
        self.assertTrue(all(r.endswith(" drop") for r in r6_on), r6_on)

    def test_pipe_buffer_size_512_kib_in_policy(self):
        cfg = self._render()
        self.assertEqual(cfg["policy"]["levels"]["0"]["bufferSize"], 512)

    def test_wave3_multigroup_priority_failover_and_port53_not_blackholed_on_mixed_node(self):
        # Wave 3 [С-1]: 2 foreign groups (`main` -> vid DEAD, `g-bak` -> bid ALIVE, so `gw_all` is ALIVE on bid),
        # Artem (`ru_direct`, `main`), Bob (`all_exit`, `main`), and a priority rule (`category:youtube -> group:g-bak`).
        st = copy.deepcopy(self.st)
        doc = P.default_doc("compat")
        doc["groups"][0]["tiers"][0]["exits"] = [self.vid]
        doc["groups"].append({
            "id": "g-bak", "name": "Backup", "role": "abroad", "mode": "even",
            "fail": "block", "per_connection": False,
            "tiers": [{"id": "t1", "exits": [self.bid]}],
        })
        st["gateway"]["exit_policy"] = doc
        st["gateway"]["rules_priority"] = {
            "items": [
                {"id": "pr-11223344", "enabled": True, "who": "all", "source": "category:youtube",
                 "action": "group:g-bak"},
                {"id": "ru", "enabled": True, "who": "all", "source": "geoip:ru", "action": "direct"},
            ],
        }
        with mock.patch.object(rules_apply, "manifest", lambda *a, **kw: copy.deepcopy(MAN)), \
                mock.patch.object(rules_apply, "ready", lambda *a, **kw: True), \
                mock.patch.object(rules_apply, "groups", lambda *a, **kw: {
                    "block": ["ads.example"], "force": ["youtube.com", "googlevideo.com"],
                    "direct": ["yandex.example"], "missing": []}):
            dec = exits.decision(st, pool_exits=self.pool, alive={self.bid})
            self.assertEqual(dec["gw_all"], exits.tag(self.bid))
            cfg = xray.render(st, self.sec, self.pool, ["203.0.113.10"], dec)
            xray.ru_guard(st, cfg)

        rules = cfg["routing"]["rules"]
        # 1) gw-dns-int stays on gw-dns-local (5354, alive via gw-all -> bid, zero Р-Г9 leak for Bob!)
        int_rule = next(r for r in rules if r.get("inboundTag") == [xray.INT_DNS_TAG])
        self.assertEqual(int_rule.get("outboundTag"), xray.LOCAL_DNS_TAG)
        # 2) No early FAIL_BLOCK rule seals Bob above port:53 or above ls-* priority failover rules!
        idx_port53 = next(i for i, r in enumerate(rules)
                          if r.get("port") == 53 and r.get("outboundTag") == xray.LOCAL_DNS_TAG)
        idx_yt_bak = next(i for i, r in enumerate(rules)
                          if r.get("balancerTag") == "gw-g-g-bak" and self.dev_all["login"] in (r.get("user") or ()))
        bob_fail_indices = [i for i, r in enumerate(rules)
                            if r.get("user") == [self.dev_all["login"]] and r.get("outboundTag") == xray.FAIL_BLOCK]
        self.assertEqual(len(bob_fail_indices), 1)
        self.assertGreater(bob_fail_indices[0], idx_port53)
        self.assertGreater(bob_fail_indices[0], idx_yt_bak)

        # 3) Even without customized priority rules, while `gw-all` is alive on `g-bak` (`self.bid`), Bob's `:53`
        #    (`gw-dns-local`) is NOT blackholed at `first_ip` and `gw-dns-int` stays on `gw-dns-local`!
        st_no_prio = copy.deepcopy(st)
        st_no_prio["gateway"].pop("rules_priority", None)
        with mock.patch.object(rules_apply, "manifest", lambda *a, **kw: copy.deepcopy(MAN)), \
                mock.patch.object(rules_apply, "ready", lambda *a, **kw: True), \
                mock.patch.object(rules_apply, "groups", lambda *a, **kw: {
                    "block": ["ads.example"], "force": ["youtube.com", "googlevideo.com"],
                    "direct": ["yandex.example"], "missing": []}):
            cfg_np = xray.render(st_no_prio, self.sec, self.pool, ["203.0.113.10"], dec)
            xray.ru_guard(st_no_prio, cfg_np)
        rules_np = cfg_np["routing"]["rules"]
        int_np = next(r for r in rules_np if r.get("inboundTag") == [xray.INT_DNS_TAG])
        self.assertEqual(int_np.get("outboundTag"), xray.LOCAL_DNS_TAG)
        idx_p53_np = next(i for i, r in enumerate(rules_np)
                          if r.get("port") == 53 and r.get("outboundTag") == xray.LOCAL_DNS_TAG)
        bob_fail_np = [i for i, r in enumerate(rules_np)
                       if r.get("user") == [self.dev_all["login"]] and r.get("outboundTag") == xray.FAIL_BLOCK]
        self.assertEqual(len(bob_fail_np), 1)
        self.assertGreater(bob_fail_np[0], idx_p53_np)

    def test_wave3_vless_xudp_mux_with_mandatory_vision_udp443_guardrail(self):
        # Wave 3 [З-1]: verify BOTH install.sh `vless_outbound` AND `xray._outbound_for` fallback emit exact safe mux
        parser = exits.load_parser(self.w.runner)
        ob_vision = parser.vless_outbound(fakes_gw.VLESS_A, "gx-vision")
        self.assertEqual(
            ob_vision.get("mux"),
            {"enabled": True, "concurrency": -1, "xudpConcurrency": 64, "xudpProxyUDP443": "reject"},
        )
        plain_tls = ("vless://11111111-1111-1111-1111-111111111111@vpn.example.org:443"
                     "?security=tls&type=ws&path=%2Fws&sni=vpn.example.org#ws")
        ob_ws = parser.vless_outbound(plain_tls, "gx-ws")
        self.assertEqual(
            ob_ws.get("mux"),
            {"enabled": True, "concurrency": -1, "xudpConcurrency": 64, "xudpProxyUDP443": "allow"},
        )
        # Fallback in xray._outbound_for for stored/upgraded VLESS outbound dicts without "mux"
        legacy_e = copy.deepcopy(self.pool[0])
        legacy_e["outbound"] = copy.deepcopy(legacy_e["outbound"])
        legacy_e["outbound"].pop("mux", None)
        rebuilt = xray._outbound_for(legacy_e, {})
        self.assertEqual(
            rebuilt.get("mux"),
            {"enabled": True, "concurrency": -1, "xudpConcurrency": 64, "xudpProxyUDP443": "reject"},
        )


class GwOutDnsAllowAndSocketBuffersTest(RulesGwCase):
    def test_gw_out_allows_xray_to_local_dnsmasq_ports_only_when_xray_inbound_enabled(self):
        st = self.ru_state()
        self.w.users.uids[net.XRAY_USER] = XRAY_UID
        clauses = list(CLAUSES) + [
            (r'th dport \{ ([\d, ]+) \} ', lambda pk, m, s: pk["dport"] in [int(x) for x in m[1].split(",")])
        ]
        # Kernel-only node (no Xray client inbound enabled): least-privilege — 5354/5394 stay closed to kaskad-xray
        p0 = net.plan(st)
        chain0 = dict(net.rules(st, p0))["gw_out"]
        sets0 = {"gw_nets": ["10.77.0.0/16"], "gw_priv": list(net.PRIVATE), "local": LOCAL,
                 "gw_xports": set(p0.get("xray_ports") or [10851, 10852, 10854, 12699, 12701])}
        with mock.patch("tests.gw.test_xray_fence_u1.CLAUSES", clauses):
            for port in (dns.PORT, dns.PORT_RU):
                self.assertEqual(verdict(chain0, sets0, pkt("10.77.0.1", port, l4="udp")), "drop", port)

        # Enable an Xray client inbound (vless): 10.77.0.1:{5354, 5394} TCP/UDP open; all other ports/IPs dropped
        st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 443}
        p = net.plan(st)
        chain = dict(net.rules(st, p))["gw_out"]
        sets = {"gw_nets": ["10.77.0.0/16"], "gw_priv": list(net.PRIVATE), "local": LOCAL,
                "gw_xports": set(p.get("xray_ports") or [10851, 10852, 10854, 12699, 12701])}
        with mock.patch("tests.gw.test_xray_fence_u1.CLAUSES", clauses):
            for port in (dns.PORT, dns.PORT_RU):
                for l4 in ("tcp", "udp"):
                    self.assertEqual(verdict(chain, sets, pkt("10.77.0.1", port, l4=l4)), "accept", (port, l4))
            for bad_ip, bad_port in (("10.77.0.1", 22), ("10.77.0.1", 5364), ("10.77.0.1", 8080),
                                     ("10.77.1.10", dns.PORT), ("192.168.1.1", dns.PORT), ("203.0.113.5", dns.PORT)):
                for l4 in ("tcp", "udp"):
                    self.assertEqual(verdict(chain, sets, pkt(bad_ip, bad_port, l4=l4)), "drop", (bad_ip, bad_port, l4))
        # Verify fake nft compiles and verifies the live table cleanly
        nft.apply(st, self.w.runner)
        self.assertEqual(nft.verify(st, nft.read_live(self.w.runner)), [])

    def test_socket_buffers_raised_on_nft_apply_and_in_install_sh(self):
        st = self.scenario()
        self.w.sysctl.values["net.core.rmem_max"] = "212992"
        self.w.sysctl.values["net.core.wmem_max"] = "212992"
        nft.apply(st, self.w.runner)
        self.assertEqual(self.w.sysctl.values["net.core.rmem_max"], "8388608")
        self.assertEqual(self.w.sysctl.values["net.core.wmem_max"], "8388608")
        gw_sysctl = self.read("/etc/sysctl.d/90-kaskad-gw.conf")
        self.assertIn("net.core.rmem_max=8388608", gw_sysctl)
        self.assertIn("net.core.wmem_max=8388608", gw_sysctl)

        # Higher admin-configured ceiling is never lowered
        self.w.sysctl.values["net.core.rmem_max"] = "16777216"
        self.assertEqual(net.ensure_socket_buffers(self.w.runner), [])
        self.assertEqual(self.w.sysctl.values["net.core.rmem_max"], "16777216")

        # install.sh 90-kaskad-tuning.conf template carries both keys too
        with open(fakes_gw.INSTALL_SH, encoding="utf-8") as f:
            inst = f.read()
        self.assertIn("net.core.rmem_max=8388608", inst)
        self.assertIn("net.core.wmem_max=8388608", inst)


class HotDisableGwAllTest(VlessCase):
    def test_disabling_primary_exit_immediately_recomputes_gw_all_and_emits_bo_before_rmo(self):
        self.enabled_world()
        fakes_gw.write_pool([fakes_gw.VLESS_A, fakes_gw.VLESS_B])
        pool = exits.pool(self.w.runner)
        e1, e2 = pool[0]["id"], pool[1]["id"]
        # Snapshot has both exits healthy; pins.json has gw_all pinned to e1
        util.atomic_write(exits.snapshot_path(), json.dumps({
            "exits": {e1: {"state": "ok", "alive": True}, e2: {"state": "ok", "alive": True}}
        }), 0o600)
        pins._write(paths.pins_json(),
                    {"version": 1, "gw_all": exits.tag(e1), "groups": {"main": {"pins": {}, "active_tier": "t1"}}})

        st = state.load()
        self.assertEqual(exits.decision(st, pool_exits=pool)["gw_all"], exits.tag(e1))

        # Admin disables primary exit e1: decision() immediately moves gw_all to e2 without waiting for collector
        st["gateway"].setdefault("exits", {})[e1] = {"enabled": False}
        dec = exits.decision(st, pool_exits=pool)
        self.assertEqual(dec["gw_all"], exits.tag(e2))

        # _hot_calls emits bo -b gw-all gx-<e2> BEFORE rmo gx-<e1> even when plan["routing"] is None
        calls = []
        plan = {
            "add_outbounds": [], "rm_outbounds": [exits.tag(e1)],
            "add_inbounds": [], "rm_inbounds": [exits.tproxy_tag(e1)],
            "add_rules": [], "rm_rules": ["px-%s-deadbeef00-0" % e1],
            "routing": None, "has_gw_all": True, "bo_changed": True,
            "add_users": [], "rm_users": [], "modes": {}, "inbounds": {},
        }
        ok = xray._hot_calls(plan, "--server=127.0.0.1:10854", lambda doc: "/tmp/f",
                             lambda argv: calls.append(argv) or True, bo=dec["gw_all"])
        self.assertTrue(ok)
        verbs = [c[0] for c in calls]
        self.assertIn("bo", verbs)
        self.assertLess(verbs.index("bo"), verbs.index("rmo"), calls)
        bo_call = next(c for c in calls if c[0] == "bo")
        self.assertEqual(bo_call[-3:], ["-b", "gw-all", exits.tag(e2)])


@unittest.skipUnless(realbin.xray_path(), "real Xray binary not cached")
class RealXraySniffingAndDnsIntegrationTest(unittest.TestCase):
    """Live end-to-end execution of the pinned Xray binary proving:
    1. Raw-IP connection to Russian GGC IP (77.88.55.242:443) with SNI www.youtube.com matches geosite/domain
       youtube rule above Russian IP -> direct rule, and dials ATYP=Domain www.youtube.com:443 on the exit.
    2. SSRF Р-5 check: raw-IP connection to 169.254.169.254:443 with spoofed public SNI www.youtube.com
       overwrites destination to ATYP=Domain www.youtube.com:443 (NEVER dials 169.254.169.254 on the exit!).
    3. SSRF Р-5 check 2: spoofed SNI resolving to 169.254.169.254 is blocked by IPOnDemand + blocked_ips.
    4. BitTorrent handshake is still blocked by protocol:["bittorrent"] under routeOnly:False + destOverride.
    5. Plain UDP & TCP DNS (:53) to RFC1918 Wi-Fi router (192.168.1.1:53) and Russian DNS (77.88.8.8:53)
       are intercepted above blocked_ips and answered by local dnsmasq port.
    """

    @staticmethod
    def _free_port(kind=socket.SOCK_STREAM):
        s = socket.socket(socket.AF_INET, kind)
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    @staticmethod
    def _tls_hello(sni):
        host = sni.encode("ascii")
        ext = (struct.pack("!HH", 0x0000, len(host) + 5)
               + struct.pack("!HB", len(host) + 3, 0)
               + struct.pack("!H", len(host)) + host)
        body = (b"\x03\x03" + (b"\x01" * 32) + b"\x00"
                + struct.pack("!HH", 2, 0x1301) + b"\x01\x00"
                + struct.pack("!H", len(ext)) + ext)
        hs = b"\x01" + struct.pack("!I", len(body))[1:] + body
        return b"\x16\x03\x01" + struct.pack("!H", len(hs)) + hs

    def test_live_xray_routing_ssrf_bt_and_dns(self):
        xray_bin = realbin.xray_path()
        exit_port = self._free_port()
        dns_port = self._free_port(socket.SOCK_DGRAM)
        in_port = self._free_port()
        seen_exit = []
        seen_direct = []
        seen_dns = []
        seen_qtypes = []

        direct_port = self._free_port()

        def socks_recorder(port, sink):
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", port))
            srv.listen(16)
            while True:
                try:
                    c, _ = srv.accept()
                except OSError:
                    break

                def handle(conn):
                    try:
                        conn.settimeout(2)
                        conn.recv(16)
                        conn.sendall(b"\x05\x00")
                        req = conn.recv(260)
                        if len(req) >= 4:
                            atyp = req[3]
                            if atyp == 1:
                                addr = socket.inet_ntoa(req[4:8])
                                dport = struct.unpack("!H", req[8:10])[0]
                            elif atyp == 3:
                                ln = req[4]
                                addr = req[5:5 + ln].decode("utf-8", "replace")
                                dport = struct.unpack("!H", req[5 + ln:7 + ln])[0]
                            else:
                                addr, dport = "atyp=%d" % atyp, 0
                            sink.append((atyp, addr, dport))
                            conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
                            time.sleep(0.05)
                    except OSError:
                        pass
                    finally:
                        conn.close()
                threading.Thread(target=handle, args=(c,), daemon=True).start()
            return srv

        def dns_resp(q, ip_s):
            return (q[:2] + b"\x81\x80\x00\x01\x00\x01\x00\x00\x00\x00" + q[12:]
                    + b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + socket.inet_aton(ip_s))

        def run_udp_dns():
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.bind(("127.0.0.1", dns_port))
            while True:
                try:
                    data, addr = u.recvfrom(512)
                except OSError:
                    break
                seen_dns.append("udp")
                if len(data) >= 16:
                    qtype = struct.unpack("!H", data[-4:-2])[0]
                    seen_qtypes.append(qtype)
                if b"evil" in data:
                    ip_s = "169.254.169.254"
                elif b"yandex" in data:
                    ip_s = "77.88.55.242"
                else:
                    ip_s = "142.250.185.206"
                u.sendto(dns_resp(data, ip_s), addr)

        tcp_lock = threading.Lock()
        active_tcp = [0]
        max_active_tcp = [0]
        eof_holds_ms = []

        def run_tcp_dns():
            t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            t.bind(("127.0.0.1", dns_port))
            t.listen(128)
            while True:
                try:
                    c, _ = t.accept()
                except OSError:
                    break
                with tcp_lock:
                    if active_tcp[0] >= 20:  # Emulate dnsmasq compiled-in `#define MAX_PROCS 20` TCP child cap
                        c.close()
                        continue
                    active_tcp[0] += 1
                    if active_tcp[0] > max_active_tcp[0]:
                        max_active_tcp[0] = active_tcp[0]

                def handle_tcp(conn):
                    try:
                        conn.settimeout(3)
                        raw = conn.recv(512)
                        if len(raw) >= 14:
                            seen_dns.append("tcp")
                            r = dns_resp(raw[2:], "142.250.185.206")
                            conn.sendall(struct.pack("!H", len(r)) + r)
                            t_sent = time.monotonic()
                            # Wait for Xray freedom to close its end (Wave 2 held 5.002s; Wave 3 closes in ~0ms)
                            while conn.recv(64):
                                pass
                            eof_holds_ms.append((time.monotonic() - t_sent) * 1000.0)
                    except OSError:
                        pass
                    finally:
                        with tcp_lock:
                            active_tcp[0] -= 1
                        conn.close()

                threading.Thread(target=handle_tcp, args=(c,), daemon=True).start()

        threading.Thread(target=socks_recorder, args=(exit_port, seen_exit), daemon=True).start()
        threading.Thread(target=socks_recorder, args=(direct_port, seen_direct), daemon=True).start()
        threading.Thread(target=run_udp_dns, daemon=True).start()
        threading.Thread(target=run_tcp_dns, daemon=True).start()

        api_port = self._free_port()
        cfg = {
            "log": {"loglevel": "warning"},
            "api": {"tag": "gw-stats", "services": ["HandlerService", "RoutingService", "StatsService"]},
            "dns": {"tag": "gw-dns-int", "queryStrategy": "UseIPv4", "disableFallbackIfMatch": True,
                    "servers": ["1.1.1.1", "1.0.0.1"]},
            "inbounds": [
                {"tag": "stats-in", "listen": "127.0.0.1", "port": api_port, "protocol": "dokodemo-door",
                 "settings": {"address": "127.0.0.1"}},
                {
                    "tag": "gw-socks5", "listen": "127.0.0.1", "port": in_port, "protocol": "socks",
                    "settings": {"auth": "noauth", "udp": True},
                    "sniffing": copy.deepcopy(xray.CLIENT_SNIFF),
                },
            ],
            "outbounds": [
                {"tag": "block", "protocol": "blackhole"},
                {"tag": xray.FAIL_BLOCK, "protocol": "blackhole"},
                {"tag": "gx-exit", "protocol": "socks",
                 "settings": {"servers": [{"address": "127.0.0.1", "port": exit_port}]}},
                xray._local_dns_outbound(xray.LOCAL_DNS_TAG, "127.0.0.1", dns_port),
                xray._local_dns_outbound(xray.LOCAL_DNS_RU_TAG, "127.0.0.1", dns_port),
                {"tag": "direct", "protocol": "socks",
                 "settings": {"servers": [{"address": "127.0.0.1", "port": direct_port}]}},
            ],
            "routing": {
                "domainStrategy": "IPOnDemand",
                "rules": [
                    {"type": "field", "inboundTag": ["stats-in"], "outboundTag": "gw-stats"},
                    {"type": "field", "inboundTag": ["gw-dns-int"], "outboundTag": xray.LOCAL_DNS_RU_TAG},
                    {"type": "field", "inboundTag": ["gw-socks5"], "port": 53, "outboundTag": xray.LOCAL_DNS_RU_TAG},
                    {"type": "field", "inboundTag": ["gw-socks5"],
                     "ip": ["127.0.0.0/8", "10.0.0.0/8", "169.254.0.0/16", "192.168.0.0/16"],
                     "outboundTag": "block"},
                    {"type": "field", "inboundTag": ["gw-socks5"], "domain": ["full:localhost"],
                     "outboundTag": "block"},
                    {"type": "field", "inboundTag": ["gw-socks5"], "protocol": ["bittorrent"],
                     "outboundTag": "block"},
                    {"type": "field", "inboundTag": ["gw-socks5"],
                     "domain": ["domain:youtube.com", "domain:googlevideo.com"], "outboundTag": "gx-exit"},
                    {"type": "field", "inboundTag": ["gw-socks5"], "ip": ["77.88.0.0/16"], "outboundTag": "direct"},
                    {"type": "field", "inboundTag": ["gw-socks5"], "outboundTag": "gx-exit"},
                ],
            },
            "policy": {"levels": {"0": {"connIdle": 300, "bufferSize": xray.PIPE_BUFFER_KIB},
                                  "1": dict(xray.DNS_LEVEL_POLICY)}},
        }
        # Verify real xray run -test and ado accept _local_dns_outbound with finalRules
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf_ado:
            json.dump({"outbounds": [xray._local_dns_outbound("gw-dns-ado-test", "10.77.0.1", dns.PORT)]}, tf_ado)
            ado_path = tf_ado.name
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(cfg, f)
            cfg_path = f.name
        chk = subprocess.run([xray_bin, "run", "-test", "-c", cfg_path],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
        self.assertEqual(chk.returncode, 0, chk.stderr.decode("utf-8", "replace"))
        proc = subprocess.Popen([xray_bin, "run", "-c", cfg_path],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.time() + 4.0
            while time.time() < deadline:
                try:
                    probe = socket.create_connection(("127.0.0.1", in_port), timeout=0.2)
                    probe.close()
                    break
                except OSError:
                    time.sleep(0.05)

            def send_tcp(ip, port, payload, read_reply=False):
                s = socket.create_connection(("127.0.0.1", in_port), timeout=2)
                s.sendall(b"\x05\x01\x00")
                self.assertEqual(s.recv(2), b"\x05\x00")
                s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton(ip) + struct.pack("!H", port))
                self.assertEqual(s.recv(10)[:2], b"\x05\x00")
                s.sendall(payload)
                rep = s.recv(128) if read_reply else b""
                time.sleep(0.15)
                s.close()
                return rep

            # 1) Russian GGC IP + YouTube SNI -> routed to gx-exit as ATYP=3 domain, NOT direct
            send_tcp("77.88.55.242", 443, self._tls_hello("rr1---sn-jvhnu5g-n8vr.googlevideo.com"))
            # 2) Russian IP + Russian SNI -> routed to direct as ATYP=3 yandex.example
            send_tcp("77.88.55.242", 443, self._tls_hello("yandex.example"))
            # 3) SSRF Р-5: 169.254.169.254 + spoofed www.youtube.com SNI -> dials domain www.youtube.com, NEVER 169.254.169.254
            send_tcp("169.254.169.254", 443, self._tls_hello("www.youtube.com"))
            # 4) SSRF Р-5: public IP + spoofed SNI resolving to 169.254.169.254 -> blocked by IPOnDemand + blocked_ips
            send_tcp("8.8.8.8", 443, self._tls_hello("evil.attacker.invalid"))
            # 5) Raw non-TLS to 169.254.169.254 -> blocked
            send_tcp("169.254.169.254", 80, b"RAW\r\n")
            # 6) BitTorrent handshake -> blocked
            send_tcp("8.8.8.8", 6881, b"\x13BitTorrent protocol" + b"\x00" * 48)

            self.assertEqual(seen_exit, [
                (3, "rr1---sn-jvhnu5g-n8vr.googlevideo.com", 443),
                (3, "www.youtube.com", 443),
            ])
            self.assertEqual(seen_direct, [(3, "yandex.example", 443)])

            # 7) TCP + UDP :53 to 192.168.1.1:53 (RFC1918 Wi-Fi DNS) and 77.88.8.8:53 (Russian DNS),
            #    PLUS Wave 3 [З-2]: 50-query 35-way simultaneous TCP :53 burst against MAX_PROCS=20 TCP DNS cap!
            q = b"\xab\xcd\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07youtube\x03com\x00\x00\x01\x00\x01"
            tcp_ans = send_tcp("192.168.1.1", 53, struct.pack("!H", len(q)) + q, read_reply=True)
            self.assertEqual(tcp_ans[2:4], b"\xab\xcd")

            def one_tcp_dns(idx):
                qi = struct.pack("!H", 0x1000 + idx) + q[2:]
                for attempt in range(8):
                    s = socket.create_connection(("127.0.0.1", in_port), timeout=4)
                    try:
                        s.settimeout(4)
                        s.sendall(b"\x05\x01\x00")
                        if s.recv(2) != b"\x05\x00":
                            continue
                        s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton("192.168.1.1") + struct.pack("!H", 53))
                        if s.recv(10)[:2] != b"\x05\x00":
                            continue
                        s.sendall(struct.pack("!H", len(qi)) + qi)
                        rep = b""
                        while len(rep) < 4:
                            chunk = s.recv(128)
                            if not chunk:
                                break
                            rep += chunk
                        if rep[2:4] == struct.pack("!H", 0x1000 + idx):
                            return True
                    finally:
                        s.close()
                    time.sleep(0.75)
                return False

            with ThreadPoolExecutor(max_workers=35) as pool_ex:
                burst_ok = list(pool_ex.map(one_tcp_dns, range(50)))
            self.assertEqual(burst_ok.count(True), 50, "50/50 35-way concurrent TCP :53 queries must succeed")
            self.assertTrue(eof_holds_ms)
            self.assertLess(max(eof_holds_ms), 2600.0, "freedom userLevel:1 must release TCP :53 sockets within 2s downlinkOnly")

            ctrl = socket.create_connection(("127.0.0.1", in_port), timeout=2)
            ctrl.sendall(b"\x05\x01\x00")
            ctrl.recv(2)
            ctrl.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
            relay_port = struct.unpack("!H", ctrl.recv(10)[8:10])[0]
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.settimeout(2)
            for dst in ("192.168.1.1", "77.88.8.8"):
                u.sendto(b"\x00\x00\x00\x01" + socket.inet_aton(dst) + struct.pack("!H", 53) + q,
                         ("127.0.0.1", relay_port))
                ur, _ = u.recvfrom(512)
                self.assertIn( socket.inet_aton("142.250.185.206"), ur)
            u.close()
            ctrl.close()
            self.assertIn("tcp", seen_dns)
            self.assertGreaterEqual(seen_dns.count("udp"), 2)
            # 8) Wave 2 [Б-1]: live `xray api ado` accepts _local_dns_outbound with finalRules
            ado_res = subprocess.run([xray_bin, "api", "ado", "--server=127.0.0.1:%d" % api_port, ado_path],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
            self.assertEqual(ado_res.returncode, 0, ado_res.stderr.decode("utf-8", "replace"))
            # 9) Wave 2 [Б-2]: UseIPv4 emitted ONLY QTYPE=1 (A) queries and ZERO QTYPE=28 (AAAA) queries!
            self.assertTrue(seen_qtypes)
            self.assertNotIn(28, seen_qtypes, "UseIPv4 must emit zero AAAA (QTYPE=28) DNS queries")
            self.assertTrue(all(qt == 1 for qt in seen_qtypes), seen_qtypes)
            # 10) Wave 2 [Б-2]: Simulate dead foreign exit (`rmo gx-exit`) — Russian site via raw-IP TLS SNI still
            #     completes via gw-dns-ru -> direct in < 300ms (NO 8.01s freeze!)
            rmo_res = subprocess.run([xray_bin, "api", "rmo", "--server=127.0.0.1:%d" % api_port, "gx-exit"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
            self.assertEqual(rmo_res.returncode, 0, rmo_res.stderr.decode("utf-8", "replace"))
            t0 = time.monotonic()
            s = socket.create_connection(("127.0.0.1", in_port), timeout=2)
            s.sendall(b"\x05\x01\x00")
            self.assertEqual(s.recv(2), b"\x05\x00")
            s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton("77.88.55.242") + struct.pack("!H", 443))
            self.assertEqual(s.recv(10)[:2], b"\x05\x00")
            s.sendall(self._tls_hello("outage-check.yandex.example"))
            deadline_ru = time.monotonic() + 1.0
            while time.monotonic() < deadline_ru and (3, "outage-check.yandex.example", 443) not in seen_direct:
                time.sleep(0.01)
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            s.close()
            self.assertIn((3, "outage-check.yandex.example", 443), seen_direct)
            self.assertLess(elapsed_ms, 400.0, "Russian site handshake during foreign exit outage must not freeze")
        finally:
            proc.terminate()
            proc.wait(timeout=5)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
            for p in (cfg_path, ado_path):
                if os.path.exists(p):
                    os.unlink(p)

    def test_live_xray_vless_xudp_mux_and_vision_udp443_reject(self):
        """Wave 3 [З-1]: Live end-to-end verification on real Xray 26.3.27 with install.sh `vless_outbound`:
        - 150 concurrent (35-way) UDP :53 queries over VLESS + TLS 1.3 + xtls-rprx-vision + XUDP mux succeed 150/150
          in <= 4 outer TCP connections (vs ~150 outer handshakes without mux).
        - UDP :443 (QUIC) remains strictly rejected on xtls-rprx-vision (`xudpProxyUDP443: "reject"`).
        - TCP stream transfers cleanly over un-muxed Vision (`concurrency: -1`).
        """
        xray_bin = realbin.xray_path()
        tmp_dir = tempfile.mkdtemp(prefix="k3-w3-xudp-")
        srv_proc = cli_proc = None
        cleanup_socks = []
        try:
            cert_pem = os.path.join(tmp_dir, "cert.pem")
            key_pem = os.path.join(tmp_dir, "key.pem")
            subprocess.run(
                ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                 "-nodes", "-keyout", key_pem, "-out", cert_pem, "-subj", "/CN=vless.example",
                 "-addext", "subjectAltName=DNS:vless.example", "-days", "1"],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10,
            )
            with open(cert_pem, encoding="ascii") as f:
                der = ssl.PEM_cert_to_DER_cert(f.read())
            pcs_sha = hashlib.sha256(der).hexdigest()

            # Bind all 4 local helper sockets synchronously BEFORE spawning threads/Xray (zero TOCTOU or startup race)
            proxy_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            proxy_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            proxy_srv.bind(("127.0.0.1", 0))
            proxy_srv.listen(64)
            proxy_port = proxy_srv.getsockname()[1]

            dns_u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            dns_u.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
            dns_u.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
            dns_u.bind(("127.0.0.1", 0))
            dns_udp_port = dns_u.getsockname()[1]

            quic_u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            quic_u.bind(("127.0.0.1", 0))
            quic_sink_port = quic_u.getsockname()[1]

            echo_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            echo_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            echo_srv.bind(("127.0.0.1", 0))
            echo_srv.listen(16)
            tcp_echo_port = echo_srv.getsockname()[1]

            cleanup_socks.extend([proxy_srv, dns_u, quic_u, echo_srv])

            vless_srv_port = self._free_port()
            udp_in_base = self._free_port(socket.SOCK_DGRAM)
            socks_in_port = self._free_port()

            outer_conns = [0]
            outer_lock = threading.Lock()
            quic_seen = []

            def tcp_proxy_counter():
                while True:
                    try:
                        c_in, _ = proxy_srv.accept()
                    except OSError:
                        break
                    with outer_lock:
                        outer_conns[0] += 1

                    def relay(cin):
                        try:
                            cout = socket.create_connection(("127.0.0.1", vless_srv_port), timeout=3)
                        except OSError:
                            cin.close()
                            return
                        cleanup_socks.extend([cin, cout])

                        def pump(src, dst):
                            try:
                                while True:
                                    buf = src.recv(16384)
                                    if not buf:
                                        break
                                    dst.sendall(buf)
                            except OSError:
                                pass
                            finally:
                                try:
                                    dst.shutdown(socket.SHUT_WR)
                                except OSError:
                                    pass

                        threading.Thread(target=pump, args=(cin, cout), daemon=True).start()
                        threading.Thread(target=pump, args=(cout, cin), daemon=True).start()

                    threading.Thread(target=relay, args=(c_in,), daemon=True).start()

            def udp_dns_server():
                while True:
                    try:
                        data, addr = dns_u.recvfrom(512)
                    except OSError:
                        break
                    ans = (data[:2] + b"\x81\x80\x00\x01\x00\x01\x00\x00\x00\x00" + data[12:]
                           + b"\xc0\x0c\x00\x01\x00\x01\x00\x00\x00\x3c\x00\x04" + socket.inet_aton("93.184.216.34"))
                    dns_u.sendto(ans, addr)

            def udp_quic_sink():
                while True:
                    try:
                        data, addr = quic_u.recvfrom(512)
                    except OSError:
                        break
                    quic_seen.append(data)
                    quic_u.sendto(b"QUIC-ACK", addr)

            def tcp_echo_server():
                while True:
                    try:
                        c, _ = echo_srv.accept()
                    except OSError:
                        break
                    data = c.recv(256)
                    c.sendall(b"ECHO:" + data)
                    c.close()

            for fn in (tcp_proxy_counter, udp_dns_server, udp_quic_sink, tcp_echo_server):
                threading.Thread(target=fn, daemon=True).start()

            uuid = "11111111-1111-1111-1111-111111111111"
            srv_cfg = {
                "log": {"loglevel": "warning"},
                "inbounds": [{
                    "tag": "vless-in", "listen": "127.0.0.1", "port": vless_srv_port, "protocol": "vless",
                    "settings": {"clients": [{"id": uuid, "flow": "xtls-rprx-vision"}], "decryption": "none"},
                    "streamSettings": {
                        "network": "tcp", "security": "tls",
                        "tlsSettings": {"certificates": [{"certificateFile": cert_pem, "keyFile": key_pem}]},
                    },
                }],
                "outbounds": [
                    {"tag": "dns-local-sink", "protocol": "freedom",
                     "settings": {"redirect": "127.0.0.1:%d" % dns_udp_port}},
                    {"tag": "quic-local-sink", "protocol": "freedom",
                     "settings": {"redirect": "127.0.0.1:%d" % quic_sink_port}},
                    {"tag": "direct", "protocol": "freedom"},
                ],
                "routing": {"rules": [
                    {"type": "field", "inboundTag": ["vless-in"], "network": "udp", "port": 53,
                     "outboundTag": "dns-local-sink"},
                    {"type": "field", "inboundTag": ["vless-in"], "network": "udp", "port": 443,
                     "outboundTag": "quic-local-sink"},
                    {"type": "field", "inboundTag": ["vless-in"], "outboundTag": "direct"},
                ]},
            }
            # Build client VLESS outbound via real install.sh `vless_outbound`!
            ep_dir = os.path.join(tmp_dir, "egress")
            os.makedirs(ep_dir, exist_ok=True)
            subprocess.run(
                ["bash", "-c", 'source "$1" --lib >/dev/null 2>&1 && EGRESS_DIR="$2" '
                               'EGRESS_PARSE_PY="$2/egress_parse.py" egress_ensure_parser',
                 "_", fakes_gw.INSTALL_SH, ep_dir],
                check=True, timeout=10,
            )
            import importlib.util
            spec = importlib.util.spec_from_file_location("w3_ep", os.path.join(ep_dir, "egress_parse.py"))
            ep_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ep_mod)
            # Bypass _server_problem(127.0.0.1) only to target our local 127.0.0.1 test server
            ep_mod._server_problem = lambda _h: None
            vless_link = ("vless://%s@127.0.0.1:%d?security=tls&type=tcp&flow=xtls-rprx-vision"
                          "&sni=vless.example&fp=chrome&pcs=%s#w3" % (uuid, proxy_port, pcs_sha))
            vless_ob = ep_mod.vless_outbound(vless_link, "gx-vless", mss=1360)
            self.assertEqual(
                vless_ob.get("mux"),
                {"enabled": True, "concurrency": -1, "xudpConcurrency": 64, "xudpProxyUDP443": "reject"},
            )

            cli_cfg = {
                "log": {"loglevel": "warning"},
                "inbounds": [
                    {"tag": "dns-in", "listen": "127.0.0.1", "port": udp_in_base, "protocol": "dokodemo-door",
                     "settings": {"address": "1.1.1.1", "port": 53, "network": "udp", "userLevel": 1}},
                    {"tag": "socks-in", "listen": "127.0.0.1", "port": socks_in_port, "protocol": "socks",
                     "settings": {"auth": "noauth", "udp": True}},
                ],
                "outbounds": [vless_ob],
                "routing": {"rules": [{"type": "field", "inboundTag": ["dns-in", "socks-in"],
                                       "outboundTag": "gx-vless"}]},
                "policy": {"levels": {"0": {"connIdle": 300, "bufferSize": 512},
                                      "1": dict(xray.DNS_LEVEL_POLICY)}},
            }
            srv_cfg_p = os.path.join(tmp_dir, "srv.json")
            cli_cfg_p = os.path.join(tmp_dir, "cli.json")
            with open(srv_cfg_p, "w", encoding="utf-8") as f:
                json.dump(srv_cfg, f)
            with open(cli_cfg_p, "w", encoding="utf-8") as f:
                json.dump(cli_cfg, f)

            srv_proc = subprocess.Popen([xray_bin, "run", "-c", srv_cfg_p],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            cli_proc = subprocess.Popen([xray_bin, "run", "-c", cli_cfg_p],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            # 1) 150-query 35-way concurrent UDP :53 burst (each from a fresh ephemeral UDP socket, like dnsmasq)
            q_tail = b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"

            def one_udp_query(idx, timeout=1.5):
                txid = struct.pack("!H", 0x2000 + idx)
                us = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                try:
                    for attempt in range(2):
                        us.settimeout(0.5 if attempt == 0 else timeout)
                        us.sendto(txid + q_tail, ("127.0.0.1", udp_in_base))
                        try:
                            resp, _ = us.recvfrom(512)
                            if resp[:2] == txid and socket.inet_aton("93.184.216.34") in resp:
                                return True
                        except OSError:
                            continue
                    return False
                finally:
                    us.close()

            deadline = time.time() + 4.0
            while time.time() < deadline:
                if one_udp_query(999, timeout=0.4):
                    break
                time.sleep(0.05)

            with ThreadPoolExecutor(max_workers=35) as ex_pool:
                udp_results = list(ex_pool.map(one_udp_query, range(150)))
            self.assertEqual(udp_results.count(True), 150, "150/150 UDP :53 queries over XUDP mux must succeed")
            self.assertLessEqual(outer_conns[0], 4,
                                 "XUDP mux (xudpConcurrency=64) must use <= 4 outer TCP connections for 150 UDP queries")

            # 2) UDP :443 (QUIC) MUST remain rejected on xtls-rprx-vision (`xudpProxyUDP443: "reject"`)
            ctrl = socket.create_connection(("127.0.0.1", socks_in_port), timeout=2)
            ctrl.sendall(b"\x05\x01\x00")
            self.assertEqual(ctrl.recv(2), b"\x05\x00")
            ctrl.sendall(b"\x05\x03\x00\x01\x00\x00\x00\x00\x00\x00")
            relay_p = struct.unpack("!H", ctrl.recv(10)[8:10])[0]
            uq = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            uq.settimeout(0.4)
            uq.sendto(b"\x00\x00\x00\x01" + socket.inet_aton("8.8.8.8") + struct.pack("!H", 443) + b"QUIC-HELLO",
                      ("127.0.0.1", relay_p))
            with self.assertRaises(socket.timeout):
                uq.recvfrom(256)
            uq.close()
            ctrl.close()
            self.assertEqual(quic_seen, [], "UDP :443 must never traverse xtls-rprx-vision (`xudpProxyUDP443: reject`)")

            # 3) Un-muxed TCP (`concurrency: -1`) transfers cleanly over Vision
            stcp = socket.create_connection(("127.0.0.1", socks_in_port), timeout=3)
            stcp.sendall(b"\x05\x01\x00")
            self.assertEqual(stcp.recv(2), b"\x05\x00")
            stcp.sendall(b"\x05\x01\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", tcp_echo_port))
            self.assertEqual(stcp.recv(10)[:2], b"\x05\x00")
            stcp.sendall(b"VISION-TCP-OK")
            self.assertEqual(stcp.recv(64), b"ECHO:VISION-TCP-OK")
            stcp.close()
        finally:
            for p in (cli_proc, srv_proc):
                if p is not None:
                    p.terminate()
                    p.wait(timeout=5)
                    for stream in (p.stdout, p.stderr):
                        if stream is not None:
                            stream.close()
            for sk in cleanup_socks:
                try:
                    sk.close()
                except OSError:
                    pass
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
