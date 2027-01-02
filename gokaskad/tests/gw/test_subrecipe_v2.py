"""Tests for subrecipe V=2: Сн7 (ugroup/device own recipes), Сн6 (row name templates),
q14 (clean_names, custom prefix, domain vs IP address choice), and v1 backward compatibility."""

import base64
import copy
import unittest
import urllib.parse
from unittest import mock

from kaskad import state
from kaskad.gw import cfg, give, model, policy_ops, subrecipe, templates, ugroups
from kaskad.panel import userpage
from tests.test_3316_sub_recipe import RecipeCase, name_of, rec, schemes
from tests.test_3317_give import cache, doc_public


class _Module:
    addCleanup = staticmethod(unittest.addModuleCleanup)


def setUpModule():
    doc_public(_Module)


class SubrecipeV2ValidateReadTest(unittest.TestCase):
    def refused(self, recipe, level="user", field="sub.rows"):
        with self.assertRaises(policy_ops.Refused) as cm:
            subrecipe.validate(recipe, level)
        e = cm.exception
        self.assertEqual((e.status, e.key, e.data["field"]), (400, "field", field), str(e))
        return e

    def test_v1_stays_byte_for_byte_compatible(self):
        v1_in = {"title": "Семья", "rows": [{"kind": "hy2"}, {"kind": "vless", "addr": "main"}]}
        cleaned = subrecipe.validate(v1_in, "user")
        self.assertEqual(cleaned, {"v": 1, "title": "Семья",
                                   "rows": [{"kind": "hy2", "addr": "main"}, {"kind": "vless", "addr": "main"}]})
        rd = subrecipe.read(cleaned)
        self.assertEqual(sorted(rd.keys()), ["ordered", "pairs", "rows", "skipped", "title"])
        self.assertEqual(rd["pairs"], [{"n": 1, "kind": "hy2", "addr": "main"},
                                       {"n": 2, "kind": "vless", "addr": "main"}])
        self.assertEqual(subrecipe.ADDRS, ("main", "host", "all", "v6"))

    def test_v2_version_validation(self):
        # Z4: pure v1 payload submitted with v=2 normalizes back to v=1 for 3.3.7.28 rollback editability
        got_user = subrecipe.validate({"v": 2, "rows": [{"kind": "vless", "addr": "main"}]}, "user")
        self.assertEqual(got_user["v"], 1)
        got_tpl = subrecipe.validate({"v": 2, "rows": [{"kind": "vless", "addr": "main"}]}, "template")
        self.assertEqual(got_tpl["v"], 1)
        # Any actual v2 feature (or ugroup/device level) writes v=2
        self.assertEqual(subrecipe.validate({"v": 2, "clean_names": True, "rows": []}, "user")["v"], 2)
        self.assertEqual(subrecipe.validate({"rows": [{"kind": "vless"}]}, "device")["v"], 2)
        for bad_v in (0, 3, 99, True, False, "2"):
            e = self.refused({"v": bad_v, "rows": [{"kind": "vless"}]}, field="sub")
            self.assertEqual(e.data["reason"], "version")

    def test_sn7_own_recipe_allowed_on_ugroup_and_device(self):
        self.assertEqual(subrecipe.OWN_LEVELS, ("template", "user", "ugroup", "device"))
        for level in ("ugroup", "device"):
            got = subrecipe.validate({"rows": [{"kind": "vless"}]}, level)
            self.assertEqual(got, {"v": 2, "rows": [{"kind": "vless", "addr": "main"}]})
            got2 = subrecipe.validate({"own": {"v": 2, "title": "Direct", "rows": [{"kind": "hy2"}]}}, level)
            self.assertEqual(got2["title"], "Direct")
        with self.assertRaises(ValueError):
            subrecipe.validate({"rows": [{"kind": "vless"}]}, "server")

    def test_sn6_row_name_sanitization_and_template_rendering(self):
        got = subrecipe.validate({
            "rows": [
                {"kind": "vless", "addr": "main", "name": "  Cafe\u0301  {device}  "},
                {"kind": "hy2", "addr": "domain", "name": "{protocol} - {user}"},
                {"kind": "awg2", "addr": "ip", "name": "   "},
            ]
        }, "user")
        self.assertEqual(got["v"], 2)
        self.assertEqual(got["rows"][0]["name"], "Caf\u00e9 {device}")
        self.assertEqual(got["rows"][1]["addr"], "domain")
        self.assertEqual(got["rows"][1]["name"], "{protocol} - {user}")
        self.assertEqual(got["rows"][2]["addr"], "ip")
        self.assertNotIn("name", got["rows"][2])

        # Reject bad row names
        for bad, reason in (("Bad\u202eName", "name_char"), ("Bad\x1bName", "name_char"),
                            ("a|b", "name_char"), ("x" * 65, "name_long"), (123, "name_type")):
            with self.subTest(bad=bad):
                e = self.refused({"rows": [{"kind": "vless", "name": bad}]})
                self.assertEqual(e.data["reason"], reason)

        # Safe rendering: no Python str.format injection, no double expansion, bounded to NAME_MAX (96)
        rendered = subrecipe.render_row_name("{device} {device.__class__} {0} {protocol}",
                                             device="{user}", user="SECRET", protocol="VLESS")
        self.assertEqual(rendered, "{user} {device.__class__} {0} VLESS")
        self.assertNotIn("SECRET", rendered)
        long_rendered = subrecipe.render_row_name("{device}-{protocol}", device="A" * 120, protocol="VLESS")
        self.assertLessEqual(len(long_rendered), subrecipe.NAME_MAX)

    def test_q14_clean_names_prefix_and_addr_mode_validation(self):
        got = subrecipe.validate({
            "clean_names": True,
            "prefix": "  HomeVPN  ",
            "addr_mode": "ip",
            "rows": [],
        }, "user")
        self.assertEqual(got, {"v": 2, "rows": [], "clean_names": True, "prefix": "HomeVPN", "addr_mode": "ip"})

        # S7: explicit addr_mode="auto" is preserved so child levels can override parent ip/domain back to auto
        got_auto = subrecipe.validate({"clean_names": True, "addr_mode": "auto", "rows": []}, "user")
        self.assertEqual(got_auto["addr_mode"], "auto")
        self.assertEqual(got_auto["v"], 2)
        only_auto = subrecipe.validate({"addr_mode": "auto"}, "device")
        self.assertEqual(only_auto, {"v": 2, "rows": [], "addr_mode": "auto"})
        self.assertEqual(subrecipe.read(only_auto)["addr_mode"], "auto")

        # Invalid v2 options refused
        self.refused({"clean_names": "yes", "rows": [{"kind": "vless"}]}, field="sub.clean_names")
        self.refused({"clean_names": 1, "rows": [{"kind": "vless"}]}, field="sub.clean_names")
        self.refused({"prefix": "Bad|Prefix", "rows": [{"kind": "vless"}]}, field="sub.prefix")
        self.refused({"prefix": "x" * 33, "rows": [{"kind": "vless"}]}, field="sub.prefix")
        self.refused({"addr_mode": "ipv9", "rows": [{"kind": "vless"}]}, field="sub.addr_mode")

        # Soft read ignores bad v2 fields without raising
        rd = subrecipe.read({"v": 2, "clean_names": "yes", "prefix": "a|b", "addr_mode": "bad",
                             "rows": [{"kind": "vless", "name": "a|b"}]})
        self.assertEqual(rd["rows"], ["vless"])
        self.assertNotIn("name", rd["pairs"][0])
        self.assertNotIn("clean_names", rd)
        self.assertNotIn("prefix", rd)
        self.assertNotIn("addr_mode", rd)


class Sn7InheritanceChainTest(unittest.TestCase):
    def setUp(self):
        self.st = state.empty()
        self.u = model.add_user(self.st, "Alice")
        self.d = model.add_device(self.st, self.u["id"], "Phone", access=("vless", "hy2", "wg"))
        self.g, _ = ugroups.add(self.st, "Family", [self.u["id"]])

    def test_own_recipe_inheritance_device_over_user_over_ugroup(self):
        # 1. Group own recipe acts for member device
        cfg.put(self.st, "ugroup", self.g["id"], "sub",
                value={"own": {"v": 2, "title": "GroupTitle", "clean_names": True,
                               "rows": [{"kind": "wg"}]}})
        eff = subrecipe.effective(self.st, model.get_device(self.st, self.d["id"]))
        self.assertEqual((eff["src"], eff["read"]["rows"], eff["from"][0]["level"]), ("own", ["wg"], "ugroup"))
        self.assertEqual(subrecipe.title(self.st, model.get_user(self.st, self.u["id"])), "GroupTitle")
        self.assertTrue(subrecipe.options(self.st, model.get_device(self.st, self.d["id"]))["clean_names"])

        # 2. User own recipe overrides group for rows, inherits clean_names
        cfg.put(self.st, "user", self.u["id"], "sub",
                value={"own": {"v": 2, "rows": [{"kind": "hy2"}]}})
        eff = subrecipe.effective(self.st, model.get_device(self.st, self.d["id"]))
        self.assertEqual((eff["src"], eff["read"]["rows"], eff["from"][0]["level"]), ("own", ["hy2"], "user"))
        self.assertEqual(subrecipe.title(self.st, model.get_user(self.st, self.u["id"])), "GroupTitle")
        self.assertTrue(subrecipe.options(self.st, model.get_device(self.st, self.d["id"]))["clean_names"])

        # 3. Device own recipe overrides user and group
        cfg.put(self.st, "device", self.d["id"], "sub",
                value={"own": {"v": 2, "title": "PhoneOnly", "prefix": "MyPhone",
                               "rows": [{"kind": "vless", "name": "Fast {device}"}]}})
        dev = model.get_device(self.st, self.d["id"])
        eff = subrecipe.effective(self.st, dev)
        self.assertEqual((eff["src"], eff["read"]["rows"], eff["from"][0]["level"]), ("own", ["vless"], "device"))
        self.assertEqual(eff["read"]["pairs"][0]["name"], "Fast {device}")
        self.assertEqual(subrecipe.title_for_device(self.st, dev), "PhoneOnly")
        self.assertEqual(subrecipe.options(self.st, dev)["prefix"], "MyPhone")

        # 4. cfg.effective card matches subrecipe.effective
        card = cfg.effective(self.st, "device", dev, pool={})["sub"]
        self.assertEqual((card["src"], card["from"][0]["level"]), ("own", "device"))

    def test_s7_child_clean_names_overrides_parent_prefix_and_auto_overrides_addr_mode(self):
        # Parent user sets prefix="Home" and addr_mode="ip"; child device overrides both with clean_names=True and auto
        cfg.put(self.st, "user", self.u["id"], "sub",
                value={"own": {"prefix": "Home", "addr_mode": "ip", "rows": [{"kind": "vless"}]}})
        cfg.put(self.st, "device", self.d["id"], "sub",
                value={"own": {"clean_names": True, "addr_mode": "auto"}})
        dev = model.get_device(self.st, self.d["id"])
        opts = subrecipe.options(self.st, dev)
        self.assertEqual(opts, {"clean_names": True, "prefix": None, "addr_mode": "auto"})
        # Rows still inherit from user while naming and addr_mode come from device
        eff = subrecipe.effective(self.st, dev)
        self.assertEqual((eff["read"]["rows"], eff["from"][0]["level"]), (["vless"], "user"))

        # Reverse direction: parent sets clean_names=True, child sets prefix="Work" -> child prefix wins
        cfg.put(self.st, "user", self.u["id"], "sub",
                value={"own": {"clean_names": True, "rows": [{"kind": "vless"}]}})
        cfg.put(self.st, "device", self.d["id"], "sub",
                value={"own": {"prefix": "Work"}})
        opts2 = subrecipe.options(self.st, model.get_device(self.st, self.d["id"]))
        self.assertEqual(opts2, {"clean_names": False, "prefix": "Work", "addr_mode": None})


class SubrecipeV2DeliveryTest(RecipeCase):
    def test_clean_names_prefix_and_custom_row_names_in_subscription(self):
        # Enable clean_names: drops "goKaskad K-3 · " from all keys and profile-title
        self.own({"v": 2, "clean_names": True, "rows": [{"kind": "vless"}, {"kind": "awg2"}]})
        doc = self.doc()
        names = [name_of(ln) for ln in doc["links"]]
        self.assertTrue(names)
        for nm in names:
            self.assertFalse(nm.startswith("goKaskad K-3"), nm)
        self.assertEqual(names[0], "VLESS \u00b7 \u0422\u0435\u043b\u0435\u0444\u043e\u043d")
        self.assertEqual(names[1], "AmneziaWG 2.0 \u00b7 \u0422\u0435\u043b\u0435\u0444\u043e\u043d")

        # Custom prefix replaces brand
        self.own({"v": 2, "prefix": "AntenVPN", "rows": [{"kind": "vless"}]})
        doc_p = self.doc()
        self.assertEqual(name_of(doc_p["links"][0]), "AntenVPN \u00b7 VLESS \u00b7 \u0422\u0435\u043b\u0435\u0444\u043e\u043d")

        # Custom row names with variables & duplicate deduplication (" · 2")
        self.own({"v": 2, "rows": [
            {"kind": "vless", "name": "{protocol} ({device})"},
            {"kind": "hy2", "name": "SameLabel"},
            {"kind": "awg2", "name": "SameLabel"},
        ]})
        doc_n = self.doc()
        dev1_names = [name_of(ln) for ln in doc_n["links"][:3]]
        self.assertEqual(dev1_names, ["VLESS (\u0422\u0435\u043b\u0435\u0444\u043e\u043d)", "SameLabel", "SameLabel \u00b7 2"])

    def test_device_own_recipe_and_standalone_dev_sub(self):
        # Device-level own recipe (Сн7) acts on device without template
        self.own(rec("hy2", "vless"))
        self.edit_state(lambda st: cfg.put(st, "device", self.dev, "sub", value={
            "own": {"v": 2, "title": "Phone Sub", "clean_names": True,
                    "rows": [{"kind": "wg", "name": "Home WG"}]}
        }))
        dev_doc = userpage.build_device_sub_doc(model.get_device(state.load(), self.dev), self.w.runner)
        self.assertEqual(dev_doc["title"], "Phone Sub")
        self.assertEqual(len(dev_doc["links"]), 1)
        self.assertEqual(schemes(dev_doc["links"]), ["amneziawg"])
        self.assertEqual(name_of(dev_doc["links"][0]), "Home WG")

    def test_domain_vs_ip_address_choice(self):
        ip_pub = "192.0.2.55"
        self.edit_state(lambda st: st["gateway"].update(
            host="vpn.example.com",
            addresses={"give": {"items": [{"ip": ip_pub, "n": 1}]},
                       "nums": {"next": 2, "items": [{"ip": ip_pub, "n": 1}]}},
        ))
        fake_cache = cache(v4=(ip_pub,), route=ip_pub)
        with mock.patch("kaskad.gw.addresses.load_cache", return_value=fake_cache):
            # Domain row emits vpn.example.com; IP row emits 192.0.2.55 (2 devices x 2 rows = 4 vless links)
            self.own({"v": 2, "rows": [
                {"kind": "vless", "addr": "domain", "name": "By Domain"},
                {"kind": "vless", "addr": "ip", "name": "By IP"},
            ]})
            doc = self.doc()
            vless_links = [ln for ln in doc["links"] if ln.startswith("vless://")]
            self.assertEqual(len(vless_links), 4)
            self.assertIn("@vpn.example.com:", vless_links[0])
            self.assertIn("@%s:" % ip_pub, vless_links[1])
            self.assertIn("@vpn.example.com:", vless_links[2])
            self.assertIn("@%s:" % ip_pub, vless_links[3])

            # Recipe-level addr_mode="ip" applies to default main rows
            self.own({"v": 2, "addr_mode": "ip", "rows": [{"kind": "vless"}]})
            doc_ip = self.doc()
            vless_ip = [ln for ln in doc_ip["links"] if ln.startswith("vless://")]
            self.assertEqual(len(vless_ip), 2)
            self.assertTrue(all("@%s:" % ip_pub in ln for ln in vless_ip))

            # Recipe-level addr_mode="domain" uses gateway domain host
            self.own({"v": 2, "addr_mode": "domain", "rows": [{"kind": "vless"}]})
            doc_dom = self.doc()
            vless_dom = [ln for ln in doc_dom["links"] if ln.startswith("vless://")]
            self.assertEqual(len(vless_dom), 2)
            self.assertTrue(all("@vpn.example.com:" in ln for ln in vless_dom))

            # S7 delivery (1): with addresses.give=[192.0.2.55], ADDR_MAIN resolves to 192.0.2.55;
            # parent forces prefix="Home" + addr_mode="domain", self.dev overrides with clean_names + auto
            self.own({"v": 2, "prefix": "Home", "addr_mode": "domain", "rows": [{"kind": "vless"}]})
            self.edit_state(lambda st: cfg.put(st, "device", self.dev, "sub",
                                               value={"own": {"clean_names": True, "addr_mode": "auto"}}))
            dev_doc = userpage.build_device_sub_doc(model.get_device(state.load(), self.dev), self.w.runner)
            self.assertEqual(len(dev_doc["links"]), 1)
            # addr_mode="auto" falls back to ADDR_MAIN (192.0.2.55 from give, overriding parent's "domain")
            self.assertIn("@%s:" % ip_pub, dev_doc["links"][0])
            # clean_names=True overrides parent's prefix="Home" (no "Home" and no "goKaskad K-3")
            nm = name_of(dev_doc["links"][0])
            self.assertFalse(nm.startswith("Home"), nm)
            self.assertFalse(nm.startswith("goKaskad K-3"), nm)
            self.assertEqual(nm, "VLESS \u00b7 \u0422\u0435\u043b\u0435\u0444\u043e\u043d")
            self.assertTrue(dev_doc["clean_names"])
            self.assertIsNone(dev_doc["prefix"])

            # Sibling device still inherits parent's prefix="Home" and addr_mode="domain"
            full_doc = self.doc()
            sib_links = [ln for ln in full_doc["links"] if name_of(ln).startswith("Home")]
            self.assertEqual(len(sib_links), 1)
            self.assertIn("@vpn.example.com:", sib_links[0])

            # S7 delivery (2): in mode="one", ADDR_MAIN resolves to host domain vpn.example.com while ip_pub is in pool;
            # parent forces addr_mode="ip" (emits 192.0.2.55), self.dev overrides back to "auto" (emits vpn.example.com)
            self.edit_state(lambda st: st["gateway"].update(
                addresses={"give": {"mode": "one", "items": [{"ip": ip_pub, "n": 1}]},
                           "nums": {"next": 2, "items": [{"ip": ip_pub, "n": 1}]}}))
            self.own({"v": 2, "prefix": "Home", "addr_mode": "ip", "rows": [{"kind": "vless"}]})
            dev_doc2 = userpage.build_device_sub_doc(model.get_device(state.load(), self.dev), self.w.runner)
            self.assertIn("@vpn.example.com:", dev_doc2["links"][0])
            full_doc2 = self.doc()
            sib_links2 = [ln for ln in full_doc2["links"] if name_of(ln).startswith("Home")]
            self.assertEqual(len(sib_links2), 1)
            self.assertIn("@%s:" % ip_pub, sib_links2[0])


if __name__ == "__main__":
    unittest.main()
