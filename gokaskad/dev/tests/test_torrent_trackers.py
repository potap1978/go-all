"""TORRENT-2: Kaskad's own tracker list (rules/trackers.py) in the category torrent of «Торрент-трекеры и раздачи», the
trackers of the downloaded list by address . port, the announce of a plain HTTP tracker (k3/stand/logs: after TORRENT-1
an encrypted exchange with peers found through trackers not on RoscomVPN's list went on).

    the list          BUNDLED (offline, without the lists of RoscomVPN too) + ngosang/trackerslist (untrusted: parsed
                      strictly, capped, the last good copy kept) -> dnsmasq ``address=/name/`` and xray ``domain:name``
    by address        gw_pre, gw_out (xray), gw_tun6, gw_out6 (xray IPv6): ``ip daddr . th dport { A . P }`` drop; xray
                      ``ip`` + ``port`` -> block for SOCKS5, VLESS, TrustTunnel, Hysteria2
    plain announce    ``GET /announce?info_hash=``, ``GET /announce.php?info_hash=``, ``GET /ann?info_ha`` from the start
                      of the TCP data (one rule per data offset, as the handshake of TORRENT-1)
Off — none of it; ``gw purge`` takes the stored copies."""

import json
import os
import stat
from unittest import mock

from kaskad import nft, secrets, state
from kaskad.gw import exits, net, v6net, xray
from kaskad.rules import apply as rapply
from kaskad.rules import lists, ops, source, store, trackers
from tests.fakes_gw import register_dummies
from tests.rules_helpers import FakeHttp, release, seed_small
from tests.test_rules_gw import SOCKS_IN, RulesGwCase
from tests.test_torrent_block import _on

RAW_ALL, JSD_ALL = trackers.FILES[0][1]
RAW_IP, JSD_IP = trackers.FILES[1][1]
GOOD_ALL = b"""udp://tracker.alpha-open.org:1337/announce

http://tracker.alpha-open.org:1337/announce
udp://open.beta-trk.net:6969/announce
https://gamma-trk.xyz:443/announce
http://Delta-Trk.example.ORG./announce
udp://tr4ck3r.duckdns.org:6969/announce
udp://tracker.sber.ru:6969/announce
udp://sber.ru:6969/announce
"""
GOOD_IP = b"""udp://93.158.213.92:1337/announce
http://93.158.213.92:1337/announce
udp://185.121.168.96:1337/announce
udp://91.216.110.53:451/announce
https://45.9.60.30:443/announce
udp://[2a01:4f8:c0c:1234::1]:6969/announce
"""
IP_RULE4 = ("meta l4proto { tcp, udp } ip daddr . th dport { 45.9.60.30 . 443, 91.216.110.53 . 451, "
            "93.158.213.92 . 1337, 185.121.168.96 . 1337 } drop")
IP_RULE6 = "meta l4proto { tcp, udp } ip6 daddr . th dport { 2a01:4f8:c0c:1234::1 . 6969 } drop"


def _store(name, data):
    p = trackers.path(name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)


def _stored():
    _store("trackers_all.txt", GOOD_ALL)
    _store("trackers_all_ip.txt", GOOD_IP)


class ParseTest(RulesGwCase):
    def test_good_lines(self):
        got = trackers.parse(GOOD_ALL + GOOD_IP)
        self.assertEqual(got["hosts"], ["delta-trk.example.org", "gamma-trk.xyz", "open.beta-trk.net", "sber.ru",
                                        "tr4ck3r.duckdns.org", "tracker.alpha-open.org", "tracker.sber.ru"])
        self.assertEqual(got["ip4"], [("45.9.60.30", 443), ("91.216.110.53", 451), ("93.158.213.92", 1337),
                                      ("185.121.168.96", 1337)])
        self.assertEqual(got["ip6"], [("2a01:4f8:c0c:1234::1", 6969)])
        self.assertEqual((got["bad"], got["protected"], got["over"]), (0, 0, 0))

    def test_junk_is_one_line_each_and_never_taken(self):
        junk = ["ftp://tracker.example.org:21/announce", "udp://tracker.example.org/announce",
                "http://user:pw@tracker.example.org/announce", "http://tracker.example.org:0/announce",
                "http://tracker.example.org:70000/announce", "udp://10.0.0.1:6969/announce",
                "udp://127.0.0.1:6969/announce", "udp://100.64.1.1:6969/announce", "udp://224.0.0.1:6969/announce",
                "udp://0.0.0.0:6969/announce", "udp://255.255.255.255:6969/announce", "udp://192.168.1.1:80/announce",
                "udp://[::1]:6969/announce", "udp://[fe80::1]:6969/announce", "udp://[::ffff:93.158.213.92]:6969/a",
                "http://[2001:db8::1]:80/announce", "udp://[fc00::1]:6969/announce", "udp://localhost:6969/announce",
                "udp://tracker:6969/announce", "udp://tracker.123:6969/announce", "http://exa mple.org/announce",
                "udp://t.example.org:6969/announce address=/google.com/", "udp://-bad-.example.org:6969/announce",
                "http://t.example.org/announce\x00", "http://1.2.3/announce", "javascript:alert(1)",
                "udp://a..b.org:1/announce", "http://трекер.рф/announce", "http://t.example.org:80:81/announce",
                "udp://t.example.org:6969#/../../etc", "address=/google.com/", "server=/x/1.2.3.4",
                "udp://[2a01:4f8::1:6969/announce", "http://t.example.org:-1/announce"]
        got = trackers.parse("\n".join(junk).encode("utf-8"))
        self.assertEqual(got["bad"], len(junk) - 1, got)          # «#/../..» is a fragment: t.example.org is a name
        self.assertEqual(got["hosts"], ["t.example.org"])
        self.assertEqual((got["ip4"], got["ip6"]), ([], []))
        for name in got["hosts"]:                                  # nothing dnsmasq or xray would read as syntax
            self.assertEqual(lists.norm_domain(name), name)

    def test_protected_names(self):
        lines = ["udp://%s:6969/announce" % n for n in (
            "github.com", "raw.githubusercontent.com", "ngosang.github.io", "google.com", "www.google.com",
            "duckdns.org", "co.uk", "spb.ru", "com.ru", "cdn.jsdelivr.net", "jsdelivr.net", "archive.org",
            "githubusercontent.com")]
        lines += ["udp://tr.duckdns.org:6969/announce", "udp://x.spb.ru:6969/announce"]
        got = trackers.parse("\n".join(lines))
        self.assertEqual(got["hosts"], ["tr.duckdns.org", "x.spb.ru"])
        self.assertEqual(got["protected"], len(lines) - 2)
        self.assertTrue(trackers.protected("bt1.archive.org"))      # a downloaded name; BUNDLED takes it on its own
        self.assertIn("bt1.archive.org", trackers.BUNDLED)

    def test_not_a_list(self):
        with self.assertRaises(ValueError):
            trackers.parse(b"udp://t.example.org:1/a\n" * ((trackers.MAX_BYTES // 24) + 2))
        with self.assertRaises(ValueError):
            trackers.parse(b"udp://t.example.org:1/a\n\xff\xfe\n")
        with self.assertRaises(ValueError):
            trackers.parse(b"\n" * (trackers.MAX_LINES + 1))

    def test_caps(self):
        with mock.patch.object(trackers, "MAX_HOSTS", 2), mock.patch.object(trackers, "MAX_IPS", 1):
            got = trackers.parse(GOOD_ALL + GOOD_IP)
        self.assertEqual(len(got["hosts"]), 2)
        self.assertEqual((len(got["ip4"]), len(got["ip6"])), (1, 1))
        self.assertEqual(got["over"], 7 - 2 + 4 - 1)

    def test_bundled_names_are_plain_and_cover_what_was_asked(self):
        for n in trackers.BUNDLED:
            self.assertEqual(lists.norm_domain(n), n)
            self.assertIn(".", n)
        self.assertEqual(len(trackers.BUNDLED), len(set(trackers.BUNDLED)))
        for n in ("rutracker.org", "t-ru.org", "rutor.info", "nnmclub.to", "nnm-club.me", "kinozal.tv",
                  "thepiratebay.org", "1337x.to", "rarbg.to", "yts.mx", "torrentgalaxy.to", "nyaa.si", "eztv.re",
                  "limetorrents.lol", "torlock.com", "opentrackr.org", "openbittorrent.com", "stealth.si",
                  "tracker.torrent.eu.org", "exodus.desync.com", "open.demonii.com", "tracker.tiny-vps.com",
                  "explodie.org", "torrent.ubuntu.com"):
            self.assertIn(n, trackers.BUNDLED)


class MergeTest(RulesGwCase):
    def test_on_merges_into_the_category_off_not(self):
        st = self.ru_state()
        g = rapply.groups(st)
        self.assertNotIn("t-ru.org", g["block"])
        self.assertNotIn("tracker.example", g["block"])                         # the category torrent of the geosite
        _stored()
        st = _on(st)
        g = rapply.groups(st)
        for n in ("t-ru.org", "rutracker.org", "torrent.ubuntu.com", "tracker.example", "tracker.alpha-open.org",
                  "gamma-trk.xyz", "tr4ck3r.duckdns.org", "tracker.sber.ru"):
            self.assertIn(n, g["block"], n)
        # a downloaded name that is a name «directly» (WHITELIST sber.ru) — never blocked; its subdomain may be
        self.assertNotIn("sber.ru", g["block"])
        self.assertIn("sber.ru", g["direct"])
        lines = rapply.dnsmasq_lines(st)
        self.assertIn("address=/t-ru.org/", lines)                                 # bt.t-ru.org … bt5.t-ru.org with it
        self.assertFalse([x for x in lines if x.startswith("address=/") and x.endswith(".t-ru.org/")])
        self.assertIn("address=/tracker.alpha-open.org/", lines)
        self.assertIn("address=/tracker.sber.ru/", lines)
        self.assertNotIn("address=/sber.ru/", lines)

    def test_names_follow_the_stored_files_and_the_lists(self):
        cats = {"whitelist": {"domains": ["gamma-trk.xyz"]}}
        self.assertEqual(trackers.block_names(cats), sorted(trackers.BUNDLED))
        _stored()
        os.utime(trackers.path("trackers_all.txt"), ns=(1, 1))                   # a version of its own
        got = trackers.block_names(cats)
        self.assertIn("tracker.alpha-open.org", got)
        self.assertNotIn("gamma-trk.xyz", got)                                    # «directly» in these lists
        self.assertIs(trackers.block_names(cats), got)                            # kept while nothing changed
        self.assertIn("gamma-trk.xyz", trackers.block_names({}))                  # other lists — counted again
        _store("trackers_all.txt", GOOD_ALL.replace(b"alpha", b"zeta"))
        os.utime(trackers.path("trackers_all.txt"), ns=(2, 2))
        self.assertIn("tracker.zeta-open.org", trackers.block_names(cats))

    def test_offline_bundled_without_any_list(self):
        st = self.scenario()
        self.assertIsNone(store.active())
        self.assertEqual(rapply.dnsmasq_lines(st), [])
        lines = rapply.dnsmasq_lines(_on(st))
        self.assertIn("address=/t-ru.org/", lines)
        self.assertIn("address=/rutracker.org/", lines)
        self.assertEqual(len([x for x in lines if x.startswith("address=/")]),
                         len(lists.minimal(trackers.BUNDLED)))
        self.assertTrue(lines[0].startswith("# Kaskad:"))


class UpdateTest(RulesGwCase):
    def http(self, all_=GOOD_ALL, ip=GOOD_IP, raw=True):
        h = release()
        if all_ is not None:
            h.files[RAW_ALL if raw else JSD_ALL] = all_
        if ip is not None:
            h.files[RAW_IP if raw else JSD_IP] = ip
        return h

    def test_stores_keeps_the_last_good_and_takes_the_mirror(self):
        res = trackers.update(self.http())
        self.assertEqual((res["changed"], res["warnings"], res["hosts"], res["ip4"], res["ip6"]), (True, [], 7, 4, 1))
        self.assertEqual(stat.S_IMODE(os.stat(trackers.path("trackers_all.txt")).st_mode), 0o644)
        self.assertFalse(trackers.update(self.http())["changed"])               # the same — nothing written
        # broken lists (too few trackers, not UTF-8, too big, nothing at all) — refused, the stored copies stay
        for bad in (b"udp://one.example.org:1/a\n", b"\xff\xfe" * 10, b"udp://x.example.org:1/a\n" * 20000, None):
            h = self.http(all_=bad, ip=bad)
            res = trackers.update(h)
            self.assertFalse(res["changed"])
            self.assertEqual(len(res["warnings"]), 2)
            self.assertEqual([m["code"] for m in res["warnings"]], ["rules.update.trackers_failed"] * 2)
            self.assertEqual((res["hosts"], res["ip4"]), (7, 4))
            with open(trackers.path("trackers_all.txt"), "rb") as f:
                self.assertEqual(f.read(), GOOD_ALL)
        # the mirror when raw.githubusercontent.com is away
        h = self.http(all_=GOOD_ALL.replace(b"gamma", b"omega"), raw=False)
        res = trackers.update(h)
        self.assertTrue(res["changed"])
        self.assertIn(JSD_ALL, h.calls)
        self.assertIn("omega-trk.xyz", trackers.load()["hosts"])

    def test_only_https_after_the_redirects(self):
        class Plain(FakeHttp):
            def get(self, url, max_bytes):
                got = FakeHttp.get(self, url, max_bytes)
                return dict(got, url=url.replace("https://", "http://"))
        h = Plain(self.http().files)
        res = trackers.update(h)
        self.assertFalse(res["changed"])
        self.assertEqual(len(res["warnings"]), 2)
        self.assertFalse(os.path.exists(trackers.path("trackers_all.txt")))

    def test_rules_update_applies_a_new_list_only_while_the_switch_is_on(self):
        ops.update(http=self.http(all_=None, ip=None), apply_live=False, log=lambda t: None)      # the lists themselves
        for on, want in ((False, 0), (True, 1)):
            st = self.scenario()
            state.save(_on(st, on))
            for p in (trackers.path(n) for n, _ in trackers.FILES):
                if os.path.exists(p):
                    os.unlink(p)
            with mock.patch.object(ops, "apply_system", return_value={"applied": True}) as ap:
                res = ops.update(http=self.http(), apply_live=True, log=lambda t: None)
            self.assertFalse(res["changed"])                                     # RoscomVPN: the same
            self.assertTrue(res["trackers"]["changed"])
            self.assertEqual(ap.call_count, want, on)
        with mock.patch.object(ops, "apply_system") as ap:                     # nothing new — nothing applied
            ops.update(http=self.http(), apply_live=True, log=lambda t: None)
        self.assertEqual(ap.call_count, 0)
        res = ops.update(http=self.http(all_=None, ip=None), apply_live=False, log=lambda t: None)
        self.assertEqual(len(res["warnings"]), 2)                                # said, the stored copies stay
        self.assertTrue(store.load_status()["ok"])
        state.save(_on(state.load(), False))                                    # off: the list unused — no news
        res = ops.update(http=self.http(all_=None, ip=None), apply_live=False, log=lambda t: None)
        self.assertEqual(res["warnings"], [])
        self.assertEqual(res["trackers"]["hosts"], 7)


class KernelTest(RulesGwCase):
    def test_announce_rules(self):
        got = [r for r in rapply.nft_bt_rules() if " 0x" + b"GET /ann".hex() in r]
        self.assertEqual(len(got), len(rapply.BT_DOFFS) * len(rapply.BT_ANNOUNCE))
        for d in rapply.BT_DOFFS:
            for a in rapply.BT_ANNOUNCE:
                self.assertEqual(len(a) % 4, 0)
                self.assertTrue(a.startswith(b"GET /ann") and b"?info_ha" in a)
                rule = "tcp doff %d %s drop" % (d, rapply._raw_at(d * 32, a))
                self.assertIn(rule, got)
                words = rule.split()[3:-1]
                at, data = d * 32, b""
                for i in range(0, len(words), 2):
                    off, ln = (int(x) for x in words[i][len("@th,"):].split(","))
                    self.assertEqual(off, at)
                    self.assertLessEqual(ln, 128)
                    at += ln
                    data += bytes.fromhex(words[i + 1][2:]).rjust(ln // 8, b"\0")
                self.assertEqual(data, a)
        self.assertIn(b"GET /announce?info_hash=", rapply.BT_ANNOUNCE)
        self.assertIn(b"GET /announce.php?info_hash=", rapply.BT_ANNOUNCE)

    def test_ip_rules_on_off(self):
        _stored()
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        off = dict(net.rules(st))
        self.assertNotIn("daddr . th dport", "\n".join(r for rs in off.values() for r in rs))
        self.assertNotIn("GET", json.dumps(rapply.nft_bt_rules()))                 # hex only, never a text
        on = dict(net.rules(_on(st)))
        pre = on["gw_pre"]
        self.assertIn(IP_RULE4, pre)
        first_tproxy = next(n for n, r in enumerate(pre) if r.startswith("ct state established,related"))
        self.assertLess(pre.index(IP_RULE4), first_tproxy)
        self.assertEqual(pre.index(IP_RULE4), pre.index(rapply.nft_dns_guard("ip")[-1]) + 1)
        self.assertIn("meta skuid 990 " + IP_RULE4, on["gw_out"])
        self.assertEqual(rapply.nft_tracker_ip_rules("ip", pairs=[]), [])

    def test_live_table_on_off_and_purge(self):
        _stored()
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        nft.apply(st, self.w.runner)
        rc, doc, err = self.run_json("rules", "block", "torrent", "off")
        self.assertEqual(rc, 0, err)
        before = {c: list(self.w.nft.rules(c)) for c in net.CHAINS}
        rc, doc, err = self.run_json("rules", "block", "torrent", "on")
        self.assertEqual(rc, 0, err)
        pre = self.w.nft.rules("gw_pre")
        self.assertIn(IP_RULE4, pre)
        for r in rapply.nft_bt_rules():
            self.assertIn(r, pre)
        self.assertIn("meta skuid 990 " + IP_RULE4, self.w.nft.rules("gw_out"))
        self.assertEqual(nft.verify(state.load(), nft.read_live(self.w.runner)), [])
        self.assertIn(IP_RULE4, self.read("/etc/kaskad/net/kaskad.nft"))
        rc, doc, err = self.run_json("rules", "block", "torrent", "off")
        self.assertEqual(rc, 0, err)
        self.assertEqual({c: list(self.w.nft.rules(c)) for c in net.CHAINS}, before)
        self.assertNotIn("daddr . th dport", self.read("/etc/kaskad/net/kaskad.nft"))
        # gw purge: the stored copies go with the lists
        self.assertTrue(os.path.exists(trackers.path("trackers_all_ip.txt")))
        store.purge()
        self.assertFalse(os.path.exists(trackers.path("trackers_all_ip.txt")))
        self.assertEqual(trackers.ip_ports("ip"), [])

    def test_ipv6(self):
        _stored()
        p6 = {"prefix": "fd00:0:1::/48", "vless": [(0x301, exits.VLESS_PORT_BASE + 1)], "rx6": None,
              "subnets": {"fd00:0:1:100::/64": {"ifaces": set(["kgw-wg"]), "ipsec": False}}}
        on = v6net.tun_rules(dict(p6, bt=True, bt6=trackers.ip_ports("ip6")))
        self.assertIn(IP_RULE6, on)
        self.assertLess(on.index(IP_RULE6), next(n for n, r in enumerate(on) if "tproxy" in r))
        self.assertNotIn(IP_RULE6, v6net.tun_rules(dict(p6, bt=False, bt6=trackers.ip_ports("ip6"))))
        st = self.scenario()
        self.assertEqual(len(net.rules6_out(990, st)), 3)                # the loopback + U-1 (net.xray_fence6, U1-c)
        out6 = net.rules6_out(990, _on(st))
        self.assertIn("meta skuid 990 " + IP_RULE6, out6)
        self.assertEqual([r for r in out6 if "@th," in r], rapply.nft_bt_rules("meta skuid 990 "))
        self.assertEqual(net.rules6_out(1, None), net.rules6_out(1, None))


class XrayTest(RulesGwCase):
    def render(self, on, lists_=True):
        st = self.ru_state(save=False) if lists_ else self.scenario(save=False)
        register_dummies(("socks5", {"proto": "tcp", "default_port": 1080, "ifaces": [], "xray_inbound": SOCKS_IN}))
        g = st["gateway"]
        g["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
        for d in g["devices"]:
            d["access"].append("socks5")
        return xray.render(_on(st, on), secrets.load(), exits.pool(self.w.runner))

    def test_on_by_name_and_by_address_off_nothing(self):
        _stored()
        off = self.render(False)
        self.assertNotIn("domain:t-ru.org", json.dumps(off))
        self.assertNotIn("93.158.213.92", json.dumps(off))
        cfg = self.render(True)
        rules = cfg["routing"]["rules"]
        names = [r for r in rules if "domain:t-ru.org" in r.get("domain", [])]
        self.assertEqual(len(names), 1)
        self.assertEqual((names[0]["inboundTag"], names[0]["outboundTag"]), (["socks-in"], "block"))
        for n in ("domain:rutracker.org", "domain:tracker.alpha-open.org", "domain:torrent.ubuntu.com"):
            self.assertIn(n, names[0]["domain"])
        byip = [r for r in rules if r.get("ip") and r.get("port") and r.get("outboundTag") == "block"]
        self.assertEqual(byip, [
            {"type": "field", "inboundTag": ["socks-in"], "outboundTag": "block",
             "ip": ["45.9.60.30"], "port": "443"},
            {"type": "field", "inboundTag": ["socks-in"], "outboundTag": "block",
             "ip": ["91.216.110.53"], "port": "451"},
            {"type": "field", "inboundTag": ["socks-in"], "outboundTag": "block",
             "ip": ["93.158.213.92", "185.121.168.96"], "port": "1337"},
            {"type": "field", "inboundTag": ["socks-in"], "outboundTag": "block",
             "ip": ["2a01:4f8:c0c:1234::1"], "port": "6969"},
        ])
        first_user = next(n for n, r in enumerate(rules) if r.get("user") and r.get("port") != 53)
        self.assertLess(rules.index(names[0]), first_user)
        for rule in byip:
            self.assertLess(rules.index(rule), first_user)

    def test_without_the_lists_of_roscomvpn_the_names_all_the_same(self):
        cfg = self.render(True, lists_=False)
        names = [r for r in cfg["routing"]["rules"] if "domain:t-ru.org" in r.get("domain", [])]
        self.assertEqual(len(names), 1)
        self.assertFalse([d for d in names[0]["domain"] if d.startswith("ext:")])
        self.assertFalse([r for r in cfg["routing"]["rules"] if r.get("port") and r.get("port") != 53])  # nothing downloaded — no address
