"""Regressions for 3.4.12 Track 2 (Items 8, 9, 10):
- Item 8: Built-in ``torrent`` stays visible as an off toggle in ``Правила и списки`` by default, stays two-way synced
  with ``Правила › Блокировка`` (``set_blocks``) and ``doh_status``, and bridges ``Фильтр узла`` / ``Server filter``
  terminology in RU & EN.
- Item 9: ``rules.apply.torrent_on`` and ``panel.scheme.build`` honor ``torrent``'s active schedule window (turning off
  kernel/Xray BitTorrent protocol, DNS-guard, and tracker-IP rules outside the window and reloading on schedule boundary
  transitions); ``POST /api/rules/priority/items`` with ``source='builtin:torrent'`` unifies onto ``id='torrent'``;
  ``reorder_priority`` prevents dragging global protocol-level ``torrent`` below routing rules.
- Item 10: ``xray_tracker_ip_rules`` groups tracker ``(IP, port)`` pairs without Cartesian ``IPs x Ports`` over-blocking.
"""

import datetime
import json
import os
import time
import unittest
from unittest import mock

from kaskad import i18n, secrets, state, tz
from kaskad.errors import USAGE, KaskadError
from kaskad.gw import collect, exits, model, net, xray
from kaskad.panel import scheme
from kaskad.rules import apply as rapply
from kaskad.rules import ops as rules_ops
from kaskad.rules import priority
from tests.fakes_gw import register_dummies
from tests.test_rules_gw import SOCKS_IN, RulesGwCase
from tests.test_torrent_trackers import IP_RULE4, _stored


def _expanded_pairs(rules):
    got = set()
    for r in rules:
        ports = [int(p) for p in str(r["port"]).split(",") if p]
        for ip in r["ip"]:
            for p in ports:
                got.add((ip, p))
    return got


class RulesTorrent3412Test(RulesGwCase):

    def test_item8_torrent_visible_by_default_synced_and_deletable(self):
        # 1. Fresh state (block_torrent=False): torrent is rank #2 (disabled) in priority list & doh_status
        doc = rules_ops.get_priority()
        self.assertEqual([x["id"] for x in doc["items"]], ["ads", "torrent", "force", "ru"])
        tor_row = doc["items"][1]
        self.assertEqual((tor_row["id"], tor_row["enabled"], tor_row["deletable"]), ("torrent", False, True))
        with i18n.use_lang("ru"):
            self.assertEqual(rules_ops.get_priority()["items"][1]["name"], "Торрент-трекеры и раздачи")
        with i18n.use_lang("en"):
            self.assertEqual(rules_ops.get_priority()["items"][1]["name"], "Torrent trackers & transfers")

        doh0 = priority.doh_status(state.load())["dns_filter"]
        self.assertFalse(doh0["block_torrent"])
        self.assertFalse(doh0["torrent_effective"])

        # 2. Upgraded 3.4.11 state that stored only ["ads", "force", "ru"] gets "torrent" at index 1 (not after "ru")
        with state.transaction() as st:
            st["gateway"][priority.PRIORITY_KEY] = {
                "items": [
                    {"id": "ads", "builtin": True, "enabled": True, "source": "builtin:ads", "action": "block", "who": "all"},
                    {"id": "force", "builtin": True, "enabled": True, "source": "builtin:force", "action": "group:main", "who": "all"},
                    {"id": "ru", "builtin": True, "enabled": True, "source": "geoip:ru", "action": "direct", "who": "all"},
                ]
            }
        st_upg = state.load()
        self.assertEqual([x["id"] for x in priority.stored_priority_items(st_upg)], ["ads", "torrent", "force", "ru"])
        self.assertFalse(priority.stored_priority_items(st_upg)[1]["enabled"])
        self.assertFalse(priority.is_customized(st_upg))

        # 3. Two-way sync: priority toggle -> block_torrent & doh_status, then set_blocks -> priority toggle
        rules_ops.update_priority_item(self.w.runner, "torrent", enabled=True)
        st1 = state.load()
        self.assertTrue(model.rules_conf(st1)["block_torrent"])
        doh1 = priority.doh_status(st1)["dns_filter"]
        self.assertEqual((doh1["block_torrent"], doh1["torrent_effective"]), (True, True))

        rules_ops.set_blocks(self.w.runner, torrent=False)
        st2 = state.load()
        self.assertFalse(model.rules_conf(st2)["block_torrent"])
        items2 = priority.stored_priority_items(st2)
        self.assertEqual([x["id"] for x in items2], ["ads", "torrent", "force", "ru"])
        self.assertFalse(items2[1]["enabled"])

        # 4. Deletion puts "torrent" in removed_builtins; set_blocks(torrent=True) restores it at index 1
        del_res = rules_ops.delete_priority_item(self.w.runner, "torrent")
        self.assertIn("torrent", del_res["priority"]["removed_builtins"])
        self.assertEqual([x["id"] for x in priority.stored_priority_items(state.load())], ["ads", "force", "ru"])
        with self.assertRaises(KaskadError) as cm:
            rules_ops.delete_priority_item(self.w.runner, "torrent")
        self.assertTrue((cm.exception.data or {}).get("not_found"))

        rules_ops.set_blocks(self.w.runner, torrent=True)
        st3 = state.load()
        self.assertNotIn("torrent", priority.removed_builtins(st3))
        items3 = priority.stored_priority_items(st3)
        self.assertEqual([x["id"] for x in items3], ["ads", "torrent", "force", "ru"])
        self.assertTrue(items3[1]["enabled"])

    def test_item8_terminology_bridge_ru_en(self):
        static_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "lib", "kaskad", "panel", "static",
        )
        with open(os.path.join(static_dir, "i18n-ru.js"), encoding="utf-8") as f:
            ru_main = f.read()
        with open(os.path.join(static_dir, "i18n-en.js"), encoding="utf-8") as f:
            en_main = f.read()
        self.assertIn("Фильтр узла", ru_main)
        self.assertIn("Server filter", en_main)
        for key in ("ru.filterToBlock", "ru.filterToPrio"):
            self.assertIn('"%s":' % key, ru_main)
            self.assertIn('"%s":' % key, en_main)
        for rel in ("pages/rules-lists-i18n-ru.js", "pages/rules-lists-i18n-en.js"):
            with open(os.path.join(static_dir, rel), encoding="utf-8") as f:
                txt = f.read()
            for key in ("rl.torrentFilterK", "rl.torrentFilterMain", "rl.torrentFilterSubOn",
                        "rl.torrentFilterSchedOff", "rl.torrentFilterOff", "rl.torrentTopTip"):
                self.assertIn('"%s":' % key, txt, (rel, key))

    def test_item9_scheduled_torrent_gates_kernel_xray_scheme_and_collector_reload(self):
        st = self.ru_state(save=True)
        register_dummies(("socks5", {"proto": "tcp", "default_port": 1080, "ifaces": [], "xray_inbound": SOCKS_IN}))
        with state.transaction() as cur:
            cur["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
            for d in cur["gateway"]["devices"]:
                if "socks5" not in d["access"]:
                    d["access"].append("socks5")
        _stored()

        sched = {"days": [1, 2, 3, 4, 5, 6, 7], "start": "09:00", "end": "18:00"}
        rules_ops.update_priority_item(self.w.runner, "torrent", enabled=True, schedule=sched)

        t_in = time.struct_time((2026, 12, 23, 12, 0, 0, 2, 357, 0))
        t_out = time.struct_time((2026, 12, 23, 22, 0, 0, 2, 357, 0))
        dt_in = datetime.datetime(2026, 12, 23, 12, 0)
        dt_out = datetime.datetime(2026, 12, 23, 22, 0)

        st_now = state.load()
        pool = exits.pool(self.w.runner)
        sec = secrets.load()

        # Inside 09:00..18:00 window -> protocol, DNS-guard, tracker-IP, Xray sniffing, and Scheme filter row are ON
        with mock.patch.object(tz, "local", return_value=t_in):
            self.assertTrue(rapply.torrent_on(st_now))
            nft_in = "\n".join(r for _, rs in net.rules(st_now) for r in rs)
            for bt_line in rapply.nft_bt_rules():
                self.assertIn(bt_line, nft_in)
            for dg_line in rapply.nft_dns_guard("ip"):
                self.assertIn(dg_line, nft_in)
            self.assertIn(IP_RULE4, nft_in)

            xcfg_in = xray.render(st_now, sec, pool)
            tp_ib_in = next(ib for ib in xcfg_in["inbounds"] if ib.get("tag") == "tproxy-in")
            s_ib_in = next(ib for ib in xcfg_in["inbounds"] if ib.get("tag") == "socks-in")
            self.assertEqual(tp_ib_in.get("sniffing"),
                             {"enabled": True, "destOverride": [], "metadataOnly": False, "routeOnly": True})
            self.assertEqual(s_ib_in.get("sniffing"), xray.CLIENT_SNIFF)
            self.assertTrue(any(r.get("protocol") == ["bittorrent"] for r in xcfg_in["routing"]["rules"]))
            self.assertIn("93.158.213.92", json.dumps(xcfg_in))

            doh_in = priority.doh_status(st_now)["dns_filter"]
            self.assertEqual((doh_in["block_torrent"], doh_in["torrent_effective"]), (True, True))

            g_in = scheme.build(st_now, pool, {"exits": {}}, scheme.load_layout(), lists_ready=True, now_dt=dt_in)
            f_in = next(n for n in g_in["nodes"] if n["id"] == "filter")["data"]
            self.assertTrue(f_in["torrent"])
            self.assertTrue(next(r for r in f_in["rows"] if r["id"] == "torrent")["on"])

        # Outside 09:00..18:00 window -> protocol, DNS-guard, tracker-IP, TPROXY sniffing, and Scheme filter row turn OFF
        # while Xray client inbounds keep safe CLIENT_SNIFF (routeOnly: False) without bittorrent block rules
        with mock.patch.object(tz, "local", return_value=t_out):
            self.assertFalse(rapply.torrent_on(st_now))
            nft_out = "\n".join(r for _, rs in net.rules(st_now) for r in rs)
            for bt_line in rapply.nft_bt_rules():
                self.assertNotIn(bt_line, nft_out)
            for dg_line in rapply.nft_dns_guard("ip"):
                self.assertNotIn(dg_line, nft_out)
            self.assertNotIn(IP_RULE4, nft_out)

            xcfg_out = xray.render(st_now, sec, pool)
            tp_ib_out = next(ib for ib in xcfg_out["inbounds"] if ib.get("tag") == "tproxy-in")
            s_ib_out = next(ib for ib in xcfg_out["inbounds"] if ib.get("tag") == "socks-in")
            self.assertNotIn("sniffing", tp_ib_out)
            self.assertEqual(s_ib_out.get("sniffing"), xray.CLIENT_SNIFF)
            self.assertFalse(any(r.get("protocol") == ["bittorrent"] for r in xcfg_out["routing"]["rules"]))
            self.assertNotIn("93.158.213.92", json.dumps(xcfg_out))

            doh_out = priority.doh_status(st_now)["dns_filter"]
            self.assertEqual((doh_out["block_torrent"], doh_out["torrent_effective"]), (True, False))

            g_out = scheme.build(st_now, pool, {"exits": {}}, scheme.load_layout(), lists_ready=True, now_dt=dt_out)
            f_out = next(n for n in g_out["nodes"] if n["id"] == "filter")["data"]
            self.assertFalse(f_out["torrent"])
            self.assertFalse(next(r for r in f_out["rows"] if r["id"] == "torrent")["on"])

        # Collector schedule transition across 18:00 boundary triggers rules_ops.apply and persists new prio-sched.json
        priority.write_schedule_sig(priority.schedule_sig(st_now, now_dt=dt_in))
        self.assertEqual(priority.read_schedule_sig(), [("torrent", True)])
        with mock.patch.object(tz, "local", return_value=t_out), \
                mock.patch.object(rules_ops, "apply") as apply_mock:
            changed = collect._priority_schedule_round(st_now, self.w.runner)
        self.assertTrue(changed)
        apply_mock.assert_called_once_with(self.w.runner, probe=False)
        self.assertEqual(priority.read_schedule_sig(), [("torrent", False)])

    def test_item9_add_builtin_torrent_unifies_onto_core_item(self):
        rules_ops.delete_priority_item(self.w.runner, "torrent")
        self.assertNotIn("torrent", [x["id"] for x in priority.stored_priority_items(state.load())])

        sched = {"days": [1, 2, 3, 4, 5], "start": "10:00", "end": "19:00"}
        added = rules_ops.add_priority_item(
            self.w.runner, name="", source_val="builtin:torrent", action="block", who="all",
            enabled=True, schedule=sched,
        )
        self.assertEqual(added["item"]["id"], "torrent")
        st = state.load()
        self.assertTrue(model.rules_conf(st)["block_torrent"])
        items = priority.stored_priority_items(st)
        self.assertEqual([x["id"] for x in items], ["ads", "torrent", "force", "ru"])
        self.assertEqual(items[1]["schedule"], sched)
        self.assertFalse([x for x in items if x["id"].startswith("pr-")])

        # Adding builtin:torrent again updates id="torrent" in place without creating duplicates
        again = rules_ops.add_priority_item(
            self.w.runner, name="Torrents", source_val="builtin:torrent", action="block", who="all",
            enabled=False, schedule=None,
        )
        self.assertEqual(again["item"]["id"], "torrent")
        st2 = state.load()
        self.assertFalse(model.rules_conf(st2)["block_torrent"])
        self.assertEqual([x["id"] for x in priority.stored_priority_items(st2)], ["ads", "torrent", "force", "ru"])

        # Misuse rejected: non-block action or per-user target on builtin:torrent, or mutating custom rule into builtin:torrent
        with self.assertRaises(KaskadError) as cm_act:
            rules_ops.add_priority_item(self.w.runner, name="Bad", source_val="builtin:torrent", action="group:main")
        self.assertEqual(cm_act.exception.code, USAGE)

        custom_id = rules_ops.add_priority_item(
            self.w.runner, name="YouTube", source_val="category:youtube", action="group:main",
        )["item"]["id"]
        with self.assertRaises(KaskadError) as cm_upd:
            rules_ops.update_priority_item(self.w.runner, custom_id, source_val="builtin:torrent")
        self.assertEqual(cm_upd.exception.code, USAGE)

    def test_item9_reorder_guards_and_hoist_on_enable(self):
        rf = rules_ops.rf_of(confirm=True, via="panel", who="admin")
        # Swapping torrent above ads is valid; dragging torrent below force or ru is rejected
        res_ok = rules_ops.reorder_priority(self.w.runner, ["torrent", "ads", "force", "ru"], rf=rf)
        self.assertEqual([x["id"] for x in res_ok["priority"]["items"]], ["torrent", "ads", "force", "ru"])

        for bad_order in (["ads", "force", "torrent", "ru"], ["ads", "force", "ru", "torrent"]):
            with self.assertRaises(KaskadError) as cm:
                rules_ops.reorder_priority(self.w.runner, bad_order, rf=rf)
            self.assertEqual(cm.exception.code, USAGE)

        # Custom non-block rule above disabled torrent is permitted until torrent is enabled, which hoists torrent
        pr_route = rules_ops.add_priority_item(
            self.w.runner, name="Steam Route", source_val="category:steam", action="group:main", position=0,
        )["item"]["id"]
        self.assertEqual(
            [x["id"] for x in priority.stored_priority_items(state.load())],
            [pr_route, "torrent", "ads", "force", "ru"],
        )

        rules_ops.update_priority_item(self.w.runner, "torrent", enabled=True)
        self.assertEqual(
            [x["id"] for x in priority.stored_priority_items(state.load())],
            ["torrent", pr_route, "ads", "force", "ru"],
        )
        # While torrent is enabled, placing a routing rule above torrent is rejected
        with self.assertRaises(KaskadError) as cm_en:
            rules_ops.reorder_priority(self.w.runner, [pr_route, "torrent", "ads", "force", "ru"], rf=rf)
        self.assertEqual(cm_en.exception.code, USAGE)

        # Global block rule above enabled torrent IS allowed
        pr_blk = rules_ops.add_priority_item(
            self.w.runner, name="Custom Block", source_val="category:twitch", action="block", who="all", position=0,
        )["item"]["id"]
        self.assertEqual(
            [x["id"] for x in priority.stored_priority_items(state.load())],
            [pr_blk, "torrent", pr_route, "ads", "force", "ru"],
        )

    def test_item10_xray_tracker_ip_rules_exact_relation_no_cartesian_product(self):
        pairs = [
            ("93.158.213.92", 1337),
            ("93.158.213.92", 6969),
            ("185.121.168.96", 1337),
            ("45.9.60.30", 443),
            ("198.51.100.10", 80),
            ("198.51.100.10", 443),
            ("2a01:4f8:c0c:1234::1", 6969),
        ]
        rules = rapply.xray_tracker_ip_rules(["socks-in"], pairs)
        self.assertTrue(all(r["outboundTag"] == "block" and r["inboundTag"] == ["socks-in"] for r in rules))
        # Exact mathematical equality of expanded (IP, port) pairs: zero missing, zero cross-product over-blocking!
        self.assertEqual(_expanded_pairs(rules), set(pairs))
        for ip_no_443 in ("93.158.213.92", "185.121.168.96", "2a01:4f8:c0c:1234::1"):
            self.assertNotIn((ip_no_443, 443), _expanded_pairs(rules))
            self.assertNotIn((ip_no_443, 80), _expanded_pairs(rules))

        # Also verify customized xray_rules path (when a custom priority rule exists) emits grouped tracker rules
        st = self.ru_state(save=True)
        register_dummies(("socks5", {"proto": "tcp", "default_port": 1080, "ifaces": [], "xray_inbound": SOCKS_IN}))
        with state.transaction() as cur:
            cur["gateway"]["inbounds"]["socks5"] = {"enabled": True, "port": 1080}
            for d in cur["gateway"]["devices"]:
                if "socks5" not in d["access"]:
                    d["access"].append("socks5")
        _stored()
        rules_ops.set_blocks(self.w.runner, torrent=True)
        rules_ops.add_priority_item(self.w.runner, name="GitHub", source_val="category:github", action="group:main")
        st_cust = state.load()
        self.assertTrue(priority.is_customized(st_cust))
        xcfg = xray.render(st_cust, secrets.load(), exits.pool(self.w.runner))
        byip = [r for r in xcfg["routing"]["rules"] if r.get("ip") and r.get("port") and r.get("outboundTag") == "block"]
        self.assertEqual(_expanded_pairs(byip), {
            ("45.9.60.30", 443),
            ("91.216.110.53", 451),
            ("93.158.213.92", 1337),
            ("185.121.168.96", 1337),
            ("2a01:4f8:c0c:1234::1", 6969),
        })


if __name__ == "__main__":
    unittest.main()
