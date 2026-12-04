"""Owner 17.11 (3.3.7.27): a new exit node with goAmnezia Pro gets AmneziaWG 3.1 — one profile
{"profile": "awg3", "line": "3.1", "port": <443 or a free UDP>, "preset": "default"} — from the panel window, the wizard
and ``gw exit-node add`` without --ga-profile (was awg2 / 2.0). A profile named by the person stays as named; nodes that
stand keep their profiles (no migration)."""

import json
import os
import unittest

from kaskad.gw import cli_nodes
from kaskad.gw.nodes import flow, kik, manage, web

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IID = "0123456789abcdef"
NEW = {"profile": "awg3", "line": "3.1", "port": 443, "preset": "default"}


def info(*busy_udp):
    return {"listen": [{"proto": "udp", "port": p, "holder": "x"} for p in busy_udp], "reserved": []}


def ga_of(opts, nfo, families=(4,)):
    o = dict({"products": ["goamnezia"], "ref": "test"}, **opts)
    return [p for p in flow.wanted_products(o, nfo, IID, list(families)) if p["id"] == "goamnezia"][0]


class NewNodeDefault(unittest.TestCase):

    def test_cli_and_wizard_default_is_awg3_31_on_udp443(self):
        p = ga_of({}, info())
        self.assertEqual(p["profiles"], [NEW])
        self.assertEqual([u["name"] for u in p["users"]], ["k-01234567-awg3-v4"])
        self.assertEqual(set(u["profile"] for u in p["users"]), {"awg3"})

    def test_udp443_busy_takes_a_free_port_still_awg3(self):
        p = ga_of({}, info(443), families=(4, 6))
        (pr,) = p["profiles"]
        self.assertEqual((pr["profile"], pr["line"], pr["preset"]), ("awg3", "3.1", "default"))
        self.assertNotEqual(pr["port"], 443)
        self.assertTrue(20000 <= pr["port"] <= 60000)
        self.assertEqual([u["name"] for u in p["users"]], ["k-01234567-awg3-v4", "k-01234567-awg3-v6"])

    def test_a_named_profile_is_kept(self):
        """--ga-profile awg2:2.0:443 still installs 2.0: only the default changed."""
        named = [cli_nodes._profile("awg2:2.0:443")]
        self.assertEqual(ga_of({"ga_profiles": named}, info())["profiles"],
                         [{"profile": "awg2", "line": "2.0", "port": 443, "preset": "default"}])

    def test_panel_window_port_gives_awg3(self):
        value = {"products": ["goamnezia"], "ga_mode": "lite", "gv_mode": None, "domain": None, "families": None,
                 "group": None, "shield": {"scan": True, "vk": True}, "gv_panel_port": None, "gv_sub_port": None,
                 "ga_port": 51820, "ga_dns": None, "addr4": None, "addr6": None, "accept_terms": True}
        o = web.what_opts(value, {"v4": ["192.0.2.10"], "v6": [], "products": {}})
        self.assertEqual(o["ga_profiles"], [dict(NEW, port=51820)])
        o = web.what_opts(dict(value, ga_port=None), {"v4": ["192.0.2.10"], "v6": [], "products": {}})
        self.assertIsNone(o["ga_profiles"])                     # no port typed: flow.wanted_products picks it
        self.assertEqual(ga_of(o, info())["profiles"], [NEW])

    def test_the_default_passes_the_key_schema(self):
        """К3.4a: awg3 takes 2.0 or 3.1 — the default is a valid pair, and goAmnezia Pro (test) checks the same table."""
        self.assertIsNone(kik.check_fields("goamnezia", {"profiles": [flow.default_ga_profile(443)]}))
        self.assertEqual(flow.default_ga_profile(4443), dict(NEW, port=4443))


class StandingNodesUntouched(unittest.TestCase):

    def test_an_awg2_node_keeps_awg2_for_add_exit(self):
        """A node installed with 2.0 before: «Добавить выход» without a profile still takes awg2 (no migration)."""
        n = {"iid": IID, "addr4": "192.0.2.10", "addr6": None,
             "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}],
             "exits": [{"kind": "awg", "name": "k-01234567-awg2-v4", "family": 4, "line": "2.0"}]}
        self.assertEqual(manage.profiles_of(n), ["awg2"])
        self.assertEqual(manage.default_profile(n, "goamnezia"), "awg2")
        self.assertEqual(manage.name_of(n, "goamnezia", 4, "192.0.2.10"), "k-01234567-awg2-v4")


class Texts(unittest.TestCase):

    def test_help_names_the_31_default_ru_en(self):
        for lang in ("ru", "en"):
            with open(os.path.join(ROOT, "lib/kaskad/i18n/catalog", lang, "gw_nodes.json"), encoding="utf-8") as f:
                cat = json.load(f)
            self.assertIn("awg3:3.1:443", cat["gw_nodes.help.ga_profile"], lang)
            self.assertIn("AmneziaWG 3.1", cat["gw_nodes.help.ga_profile"], lang)
            self.assertNotIn("awg2:2.0", cat["gw_nodes.help.ga_profile"] + cat["gw_nodes.err.bad_profile"], lang)


if __name__ == "__main__":
    unittest.main()
