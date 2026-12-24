"""TORRENT-1: «Торрент-трекеры и раздачи» (``gateway.rules.block_torrent``) blocks the BitTorrent protocol, not only the
~430 names of the list (k3/stand/logs/T-torrent-block-2026-11-12.md: the exchange, plain and encrypted, and DHT went on).

    the kernel path   gw_pre: DHT, the connect of a UDP tracker, the plain handshake (one rule per TCP data offset), DoT,
                      DoH of the public resolvers — before the marks and TPROXY; any :53 of a client -> the dnsmasq of
                      the gateway (gw_pre returns it, gw_dns DNATs it); gw_tun6 (IPv6 of the devices) the same, :53 dropped
    the xray sockets  gw_out: the same signatures with ``meta skuid <xray>`` (direct, AmneziaWG legs: plain payload)
    xray              the client inbounds sniff the protocol only (empty destOverride), ``protocol: bittorrent`` -> block
                      right after the block of private addresses; tproxy-<id> — in the rules px- of its exit

Off — the table and the config of xray byte for byte as without the switch; on -> off takes everything away (the chains
are refilled by every apply); ``gw disable`` takes the chains; a state of 3.3.7.19 with the switch on gets the rules
from the first apply of the new code (install.sh runs ``gw apply`` after the update)."""

import json
import os

from kaskad import nft, secrets, state
from kaskad.gw import exits, net, v6net, xray
from kaskad.rules import apply as rapply
from tests.fakes_gw import register_dummies
from tests.test_rules_gw import SOCKS_IN, RulesGwCase

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DHT_Q = "meta l4proto udp @th,64,96 0x64313a6164323a696432303a drop"
DHT_R = "meta l4proto udp @th,64,96 0x64313a7264323a696432303a drop"
UDP_TRK = "meta l4proto udp @th,64,64 0x41727101980 drop"
HS = "0x13426974546f7272656e742070726f74"
DOT = "meta l4proto { tcp, udp } th dport 853 counter drop"
DNS_ANY = "meta l4proto { tcp, udp } th dport 53 ct mark set ct mark or 0x4b000000 return"
DNS_OWN = "ip daddr 10.77.0.1 " + DNS_ANY


def _on(st, on=True):
    st["gateway"].setdefault("rules", {})["block_torrent"] = on
    return st


def _all(rules):
    return [r for _, rs in rules for r in rs]


class SignatureTest(RulesGwCase):
    def test_the_signatures_are_what_they_say(self):
        self.assertEqual(bytes.fromhex(rapply.BT_DHT[0]), b"d1:ad2:id20:")         # a KRPC query (BEP 5)
        self.assertEqual(bytes.fromhex(rapply.BT_DHT[1]), b"d1:rd2:id20:")         # a KRPC answer
        self.assertEqual(int(rapply.BT_UDP_TRACKER, 16), 0x41727101980)            # BEP 15
        self.assertEqual(bytes.fromhex(rapply.BT_HANDSHAKE), b"\x13BitTorrent protocol"[:16])
        self.assertEqual(rapply.BT_DOFFS, tuple(range(5, 16)))
        got = rapply.nft_bt_rules()
        self.assertEqual(got[:3], [DHT_Q, DHT_R, UDP_TRK])
        self.assertEqual(got[3:14], ["tcp doff %d @th,%d,128 %s drop" % (d, d * 32, HS) for d in range(5, 16)])
        self.assertEqual(len(got[14:]), 11 * len(rapply.BT_ANNOUNCE))             # TORRENT-2: tests/test_torrent_trackers.py
        self.assertTrue(all(r.startswith("meta skuid 990 ") for r in rapply.nft_bt_rules("meta skuid 990 ")))
        self.assertFalse([r for r in got if "utp" in r.lower()])                    # uTP by one byte — never
        for fam, doh in (("ip", rapply.DOH4), ("ip6", rapply.DOH6)):
            g = rapply.nft_dns_guard(fam)
            self.assertEqual(g[0], DOT)
            self.assertTrue(g[1].startswith("%s daddr { " % fam) and g[1].endswith("th dport 443 counter drop"))
            self.assertEqual(len(doh), len(set(doh)))
        for ip in ("8.8.8.8", "1.1.1.1", "9.9.9.9", "94.140.14.14", "77.88.8.8"):
            self.assertIn(ip, rapply.DOH4)
        self.assertNotIn("10.77.0.1", rapply.DOH4)


class KernelTest(RulesGwCase):
    def test_off_draws_nothing_new(self):
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        rules = net.rules(st)
        text = "\n".join(_all(rules))
        for w in ("@th,", "tcp doff", "dport 853", "8.8.8.8"):
            self.assertNotIn(w, text)
        self.assertIn(DNS_OWN, dict(rules)["gw_pre"])
        self.assertTrue(all("ip daddr 10.77.0.1 " in r for r in dict(rules)["gw_dns"]))
        self.assertEqual(net.dns_match(st), "ip daddr 10.77.0.1 ")

    def test_on_the_kernel_path(self):
        st = _on(self.scenario())
        self.w.users.uids[net.XRAY_USER] = 990
        rules = dict(net.rules(st))
        pre = rules["gw_pre"]
        i = pre.index
        sig = rapply.nft_bt_rules() + rapply.nft_dns_guard("ip")
        self.assertEqual(pre[i("ip daddr @gw_nets return") + 1:i("ip daddr @gw_nets return") + 1 + len(sig)], sig)
        first_tproxy = next(n for n, r in enumerate(pre) if r.startswith("ct state established,related"))
        self.assertLess(i(sig[-1]), first_tproxy)                  # before TPROXY: the VLESS legs of the kernel too
        self.assertLess(i(sig[-1]), i("meta mark set ip saddr map @gw_route"))
        # DNS: any :53 returns before the cut of the blocked devices; gw_dns DNATs any :53 to the dnsmasq of the gateway
        self.assertNotIn(DNS_OWN, pre)
        self.assertLess(i(DNS_ANY), i("ip saddr != @gw_live drop"))
        self.assertEqual(net.dns_match(st), "")
        dns = rules["gw_dns"]
        self.assertFalse([r for r in dns if "ip daddr" in r])
        self.assertEqual(len([r for r in dns if "dnat to 10.77.0.1:" in r]), 4)
        self.assertTrue(all(r.startswith("ip saddr @gw_nets ") for r in dns))
        # the sockets of xray: the same signatures
        out = rules["gw_out"]
        self.assertEqual([r for r in out if "@th," in r], rapply.nft_bt_rules("meta skuid 990 "))
        loop = next(n for n, r in enumerate(out) if r.startswith("meta skuid 990 ip daddr 127.0.0.0/8"))
        fence = net.xray_fence(990)                              # U-1: the fence sits between the loopback and ours
        self.assertEqual(out[loop + 1:loop + 1 + len(fence)], fence)
        self.assertEqual(out[loop + 1 + len(fence)], "meta skuid 990 " + DHT_Q)
        # nothing in the forward chain, the post-routing or IPv6 of the old table
        for c in ("gw_fwd", "gw_post"):
            self.assertFalse([r for r in rules[c] if "@th," in r or "853" in r])

    def test_on_off_through_the_cli_and_the_live_table(self):
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        nft.apply(st, self.w.runner)
        rc, doc, err = self.run_json("rules", "block", "torrent", "off")      # the table as the CLI applies it
        self.assertEqual(rc, 0, err)
        before = {c: list(self.w.nft.rules(c)) for c in net.CHAINS}
        self.assertFalse([r for rs in before.values() for r in rs if "@th," in r])
        rc, doc, err = self.run_json("rules", "block", "torrent", "on")
        self.assertEqual(rc, 0, err)
        self.assertTrue(doc["rules"]["block_torrent"])
        pre = self.w.nft.rules("gw_pre")
        for r in rapply.nft_bt_rules() + rapply.nft_dns_guard("ip") + [DNS_ANY]:
            self.assertIn(r, pre)
        self.assertNotIn(DNS_OWN, pre)
        self.assertIn("meta skuid 990 " + UDP_TRK, self.w.nft.rules("gw_out"))
        self.assertEqual(nft.verify(state.load(), nft.read_live(self.w.runner)), [])
        self.assertIn(DHT_Q, self.read("/etc/kaskad/net/kaskad.nft"))           # the boot file too
        rc, doc, err = self.run_json("rules", "block", "torrent", "off")
        self.assertEqual(rc, 0, err)
        self.assertEqual({c: list(self.w.nft.rules(c)) for c in net.CHAINS}, before)
        self.assertNotIn("@th,", self.read("/etc/kaskad/net/kaskad.nft"))
        self.assertEqual(nft.verify(state.load(), nft.read_live(self.w.runner)), [])

    def test_gw_disable_takes_them(self):
        st = _on(self.scenario())
        nft.apply(st, self.w.runner)
        self.assertIn(DHT_Q, self.w.nft.rules("gw_pre"))
        script = net.teardown_script(nft.read_live(self.w.runner))
        self.assertEqual(self.w.nft.run_script(script, True)[0], 0, script)
        left = [r["text"] for ch in self.w.nft.table()["chains"].values() for r in ch["rules"]]
        self.assertFalse([r for r in left if "@th," in r or "dport 853" in r])

    def test_update_from_3_3_7_19_with_the_switch_on(self):
        """A state of 3.3.7.19 (the switch on, no new key) — the first apply of the new code draws everything."""
        st = self.scenario(save=False)
        st["gateway"]["rules"] = {"default": "all_exit", "block_ads": True, "block_torrent": True}
        state.save(st)
        st = state.load()
        full = nft.render_full(st)
        for r in [DHT_Q, DHT_R, UDP_TRK, DOT, DNS_ANY]:
            self.assertIn(r, full)
        self.assertIn(DNS_ANY, nft.render_update(st, None))
        with open(os.path.join(REPO, "install.sh"), encoding="utf-8") as f:
            sh = f.read()
        self.assertIn('k3ctl gw apply >/dev/null 2>&1 || log_action "$(K3_LANG=$(k3_log_lang) t LOG_GW_APPLY_FAIL)"', sh)

    def test_ipv6_of_the_devices(self):
        p6 = {"prefix": "fd00:0:1::/48", "vless": [(0x301, exits.VLESS_PORT_BASE + 1)], "rx6": None,
              "subnets": {"fd00:0:1:100::/64": {"ifaces": set(["kgw-wg"]), "ipsec": False}}}
        off = v6net.tun_rules(dict(p6, bt=False))
        self.assertFalse([r for r in off if "@th," in r or "dport 53" in r or "853" in r])
        on = v6net.tun_rules(dict(p6, bt=True))
        sig = rapply.nft_bt_rules() + ["meta l4proto { tcp, udp } th dport 53 drop"] + rapply.nft_dns_guard("ip6")
        at = on.index("ip6 daddr @gw_priv6 drop") + 1
        self.assertEqual(on[at:at + len(sig)], sig)
        self.assertLess(at + len(sig) - 1, next(n for n, r in enumerate(on) if "tproxy" in r))
        self.assertIn("2001:4860:4860::8888", sig[-1])
        self.assertEqual(len(on) - len(off), len(sig))


class XrayTest(RulesGwCase):
    def socks_state(self, on):
        st = self.ru_state(save=False)
        register_dummies(("socks5", {"proto": "tcp", "default_port": 1080, "ifaces": [], "xray_inbound": SOCKS_IN}))
        g = st["gateway"]
        g["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
        for d in g["devices"]:
            d["access"].append("socks5")
        return _on(st, on)

    def render(self, on):
        st = self.socks_state(on)
        return xray.render(st, secrets.load(), exits.pool(self.w.runner))

    def test_on_sniffs_the_protocol_only_off_as_before(self):
        off, cfg = self.render(False), self.render(True)
        self.assertEqual(dict((ib["tag"], ib["sniffing"]) for ib in off["inbounds"] if "sniffing" in ib),
                         {"socks-in": xray.CLIENT_SNIFF})
        self.assertNotIn("bittorrent", json.dumps(off))
        sniffed = dict((ib["tag"], ib["sniffing"]) for ib in cfg["inbounds"] if "sniffing" in ib)
        xr = [ib["tag"] for ib in cfg["inbounds"] if ib["tag"].startswith("tproxy-") and ib["tag"] != "tproxy-in"]
        self.assertTrue(xr, "the scenario has a VLESS exit")
        self.assertEqual(sorted(sniffed), sorted(["tproxy-in", "socks-in"] + xr))
        self.assertEqual(sniffed["socks-in"], xray.CLIENT_SNIFF)
        for tag, s in sniffed.items():
            if tag == "socks-in":
                continue
            # TPROXY inbounds keep protocol-only sniffing (empty destOverride)
            self.assertEqual(s, {"enabled": True, "destOverride": [], "metadataOnly": False, "routeOnly": True})
        for ib in cfg["inbounds"]:                       # the probes, the pool, DNS, the API, the metrics: as before
            if ib["tag"] not in sniffed:
                self.assertNotIn("sniffing", ib)
        rules = cfg["routing"]["rules"]
        bt = [r for r in rules if r.get("protocol")]
        self.assertTrue(all(r["protocol"] == ["bittorrent"] and r["outboundTag"] == "block" for r in bt))
        main = [r for r in bt if "tproxy-in" in r["inboundTag"]][0]
        self.assertEqual(main["inboundTag"], ["tproxy-in", "socks-in"])          # never pool-socks
        private = next(n for n, r in enumerate(rules) if "127.0.0.0/8" in r.get("ip", []) and "tproxy-in" in r["inboundTag"])
        self.assertEqual(rules.index(main), private + 2)                          # after the block of addresses, localhost
        first_user = next(n for n, r in enumerate(rules) if r.get("user") and r.get("port") != 53)
        self.assertLess(rules.index(main), first_user)
        for tag in xr:                                   # each exit: its own rule, before its route, tagged px-<id>-…
            own = [r for r in rules if str(r.get("ruleTag", "")).startswith(xray.PX_PREFIX + tag[len("tproxy-"):] + "-")]
            self.assertEqual([r.get("protocol") for r in own], [None, None, ["bittorrent"], None])
            self.assertEqual(own[2]["inboundTag"], [tag])
        # only these rules, the sniffing and (TORRENT-2) Kaskad's tracker list differ from the config without the switch
        own = lambda r: r.get("protocol") or any(str(d).startswith("domain:") for d in r.get("domain", []))
        strip = lambda c: json.dumps({"i": [dict((k, v) for k, v in ib.items() if k != "sniffing") for ib in c["inbounds"]],
                                      "r": [dict((k, v) for k, v in r.items() if k != "ruleTag") for r in c["routing"]["rules"]
                                            if not own(r)], "o": c["outbounds"]}, sort_keys=True)
        self.assertEqual(strip(off), strip(cfg))

    def test_a_switch_restarts_xray(self):
        """The sniffing is in the base of the config: on or off — a restart, never a half-live config through the API."""
        st = self.socks_state(False)
        sec = secrets.load()
        tags = xray.hot_tags(st, sec)
        off, on = self.render(False), self.render(True)
        self.assertNotEqual(xray._base(off, tags), xray._base(on, tags))
        self.assertIsNone(xray.hot_plan(off, on, tags))
        self.assertIsNone(xray.hot_plan(on, off, tags))

    def test_twins_of_ipv6_carry_it(self):
        from kaskad.gw import v6x
        cfg = self.render(True)
        xr = [ib for ib in cfg["inbounds"] if ib["tag"].startswith("tproxy-") and ib["tag"] != "tproxy-in"]
        twin = v6x.twin(xr[0])
        self.assertEqual(twin["sniffing"], xr[0]["sniffing"])
