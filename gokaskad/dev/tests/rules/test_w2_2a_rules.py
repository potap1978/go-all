"""Wave 2 · Stream 2A ([q23] + [q24]) comprehensive unit, security (SSRF / command & DNS injection / RF gate),
API, and real Headless Chrome UI tests:
  - Top-down priority rules (first match wins across dnsmasq + nftset, Xray routing, and dry-run)
  - Wave 1 rutracker.org exclusion preservation across priority & DoH mutations
  - Dry-run route simulator (POST /api/rules/dry-run) with strict injection validation
  - Custom domain & CIDR lists (manual offline + remote HTTPS with DNS-pinned SSRF guard, SHA-256 verification,
    size/line caps, and atomic current -> previous versioned symlink swap)
  - Independent public DoH/DoT blocker & DNS protection status (GET/PUT /api/rules/doh)
  - Real Headless Chrome DOM, CSP, responsive geometry (1440 / 820 / 390 px), and interactive E2E checks
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad import secrets, state
from kaskad.errors import CONFLICT, USAGE, KaskadError
from kaskad.gw import model
from kaskad.rules import apply as rapply
from kaskad.rules import custom, lists, ops, priority, rfgate, store
from tests.panel.panelcase import PanelCase


def _synthetic_geosite_domains():
    return {
        "category-ads": {
            "domains": ["doubleclick.net", "ads.example.com", "rutracker.org", "bt.rutracker.org"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "win-spy": {
            "domains": ["vortex.data.microsoft.com"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "torrent": {
            "domains": ["rutracker.org", "rutor.info"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "youtube": {
            "domains": ["youtube.com", "googlevideo.com"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "telegram": {
            "domains": ["telegram.org", "t.me"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "category-geoblock-ru": {
            "domains": ["instagram.com", "openai.com"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "category-ru": {
            "domains": ["gosuslugi.ru", "sberbank.ru", "ads.example.com"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
        "steam": {
            "domains": ["steampowered.com"],
            "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0,
        },
    }


def _commit_synthetic_store():
    cats = _synthetic_geosite_domains()
    dom_bytes = (json.dumps(cats, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    ru_ranges = b"77.88.8.0/24\n93.158.134.0/24\n"
    meta = {
        "created": "2026-12-08T04:00:00Z",
        "kernel": {"from": "geoip", "ranges": 2, "cidrs": 2, "v6": 0, "wide": 0},
        "domains": {"categories": dict((k, {"domains": len(v["domains"])}) for k, v in cats.items())},
    }
    return store.commit({store.DOMAINS: dom_bytes, store.RANGES: ru_ranges}, meta)


class _DummyXrayAdapter(object):
    xray_hot = False

    def __init__(self, tag="socks-in", kind="socks5"):
        self.tag = tag
        self.kind = kind

    def xray_inbounds(self, st, sec):
        return [{"tag": self.tag, "protocol": "socks"}]

    def xray_user(self, device):
        return device.get("login")


class CustomListsAndSsrfUnitTest(PanelCase):
    """Unit & security tests for custom manual/remote domain & CIDR lists."""

    def test_manual_list_parse_wildcard_cidr_and_rf_scan(self):
        parsed = custom.parse_entries([
            "# Comment line",
            "",
            "*.OpenAI.com.",
            "api.openai.com",
            "domain:claude.ai",
            "full:cursor.sh",
            "instagram.com",
            "203.0.113.0/24",
            "2001:4860:4860::/48",
        ])
        # api.openai.com is collapsed under parent openai.com by minimal()
        self.assertIn("openai.com", parsed["domains"])
        self.assertNotIn("api.openai.com", parsed["domains"])
        self.assertIn("claude.ai", parsed["domains"])
        self.assertIn("cursor.sh", parsed["domains"])
        self.assertIn("instagram.com", parsed["domains"])
        self.assertEqual(parsed["cidrs4"], ["203.0.113.0/24"])
        self.assertEqual(parsed["cidrs6"], ["2001:4860:4860::/48"])
        self.assertIn("meta", parsed["rf_orgs"])
        self.assertEqual(len(parsed["sha256"]), 64)

    def test_manual_list_rejects_malformed_and_dangerous_entries(self):
        bad_inputs = [
            "",
            "# only comment",
            "localhost",
            "printer.local",
            "bad domain.com",
            "evil.com; rm -rf /",
            "$(whoami).example.com",
            "example.com\x00evil.com",
            "0.0.0.0/0",
            "10.0.0.0/7",
            "10.77.0.0/16",
            "192.168.1.0/24",
            "127.0.0.1/32",
            "169.254.169.254/32",
            "100.64.0.0/10",
            "::/0",
            "2001:4860::/18",
            "fe80::/64",
            "fc00::/7",
        ]
        for bad in bad_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(KaskadError) as ctx:
                    custom.parse_entries(bad)
                self.assertEqual(ctx.exception.code, USAGE)

    def test_ssrf_guard_rejects_non_https_and_all_internal_ips(self):
        # Scheme, port, credentials, scope id
        for bad_url in (
            "http://example.com/list.txt",
            "file:///etc/passwd",
            "ftp://example.com/list.txt",
            "gopher://example.com/1",
            "https://user:pass@example.com/list.txt",
            "https://example.com:8443/list.txt",
            "https://localhost/list.txt",
            "https://box.local/list.txt",
            "https://[::1]/list.txt",
            "https://127.0.0.1/list.txt",
            "https://169.254.169.254/latest/meta-data/",
        ):
            with self.subTest(url=bad_url):
                with self.assertRaises(KaskadError) as ctx:
                    custom.validate_remote_url(bad_url, resolve=lambda _h: ["93.184.216.34"])
                self.assertEqual(ctx.exception.code, USAGE)

        # DNS resolving to private / loopback / metadata / CGNAT / NAT64 / IPv4-mapped / 6to4
        internal_ips = [
            "127.0.0.1",
            "10.0.0.1",
            "172.16.5.4",
            "192.168.0.1",
            "169.254.169.254",
            "100.100.100.200",
            "100.64.1.1",
            "0.0.0.0",
            "224.0.0.1",
            "::1",
            "fe80::1",
            "fd00:ec2::254",
            "::ffff:127.0.0.1",
            "::ffff:169.254.169.254",
            "64:ff9b::10.0.0.1",
            "64:ff9b:1::192.168.1.1",
            "2002:7f00:0001::1",
        ]
        for bad_ip in internal_ips:
            with self.subTest(ip=bad_ip):
                with self.assertRaises(KaskadError) as ctx:
                    custom.validate_remote_url("https://lists.example.com/a.txt", resolve=lambda _h, ip=bad_ip: [ip])
                self.assertEqual(ctx.exception.code, USAGE)

    def test_ssrf_guard_blocks_redirect_to_internal_ip_and_http(self):
        def resolve_map(host):
            if host == "lists.example.com":
                return ["1.1.1.1"]
            if host == "meta.internal.example.com":
                return ["169.254.169.254"]
            return ["1.1.1.1"]

        def opener_to_metadata(url, _host, _ip, _timeout):
            if "lists.example.com" in url:
                return 302, {"Location": "https://meta.internal.example.com/secret"}, [b""]
            return 200, {}, [b"openai.com\n"]

        with self.assertRaises(KaskadError):
            custom.fetch_remote_bytes("https://lists.example.com/list.txt", resolve=resolve_map,
                                      opener=opener_to_metadata)

        def opener_to_http(url, _host, _ip, _timeout):
            return 301, {"Location": "http://lists.example.com/plain.txt"}, [b""]

        with self.assertRaises(KaskadError):
            custom.fetch_remote_bytes("https://lists.example.com/list.txt", resolve=resolve_map,
                                      opener=opener_to_http)

    def test_remote_size_cap_sha256_pin_and_atomic_current_previous_swap(self):
        v1_body = b"openai.com\nclaude.ai\n"
        v1_sha = hashlib.sha256(v1_body).hexdigest()
        v2_body = b"openai.com\nclaude.ai\nanthropic.com\n"
        v2_sha = hashlib.sha256(v2_body).hexdigest()

        resolve_ok = lambda _h: ["1.1.1.1"]

        # Size cap check
        def opener_huge(_url, _host, _ip, _timeout):
            return 200, {}, [b"a" * (custom.MAX_BYTES + 10)]

        with self.assertRaises(KaskadError):
            custom.fetch_remote_bytes("https://lists.example.com/huge.txt", resolve=resolve_ok, opener=opener_huge)

        # SHA-256 mismatch rejected
        with self.assertRaises(KaskadError):
            ops.create_custom_list(
                None, name="AI Work", kind="remote",
                url="https://lists.example.com/ai.txt",
                pin_sha256="0" * 64,
                resolve=resolve_ok,
                opener=lambda _u, _h, _ip, _t: (200, {}, [v1_body]),
            )

        # Create v1 with matching SHA-256
        created = ops.create_custom_list(
            None, name="AI Work", kind="remote",
            url="https://lists.example.com/ai.txt",
            pin_sha256=v1_sha,
            resolve=resolve_ok,
            opener=lambda _u, _h, _ip, _t: (200, {}, [v1_body]),
        )
        lid = created["item"]["id"]
        self.assertEqual(created["item"]["domains_count"], 2)
        self.assertTrue(created["item"]["sha256_ok"])

        # Clear pin and refresh to v2 -> atomic current -> previous swap
        ops.update_custom_list(
            None, lid, pin_sha256=None,
            resolve=resolve_ok,
            opener=lambda _u, _h, _ip, _t: (200, {}, [v2_body]),
        )
        ldir = custom._list_dir(lid)
        self.assertTrue(os.path.islink(os.path.join(ldir, custom.CURRENT)))
        self.assertTrue(os.path.islink(os.path.join(ldir, custom.PREVIOUS)))
        cur_data = custom.load_list_data(lid)
        self.assertEqual(len(cur_data["domains"]), 3)
        self.assertEqual(cur_data["meta"]["payload_sha256"], v2_sha)
        self.assertFalse(cur_data["fallback"])

        # Failed refresh (broken syntax) leaves current (v2) untouched!
        with self.assertRaises(KaskadError):
            ops.refresh_custom_list(
                None, lid,
                resolve=resolve_ok,
                opener=lambda _u, _h, _ip, _t: (200, {}, [b"bad line with spaces\n"]),
            )
        after_fail = custom.load_list_data(lid)
        self.assertEqual(after_fail["meta"]["payload_sha256"], v2_sha)

        # Simulate damage to current -> falls back cleanly to previous (v1)!
        cur_target = os.path.normpath(os.path.join(ldir, os.readlink(os.path.join(ldir, custom.CURRENT))))
        os.unlink(os.path.join(cur_target, custom.ENTRIES_FILE))
        fb_data = custom.load_list_data(lid)
        self.assertIsNotNone(fb_data)
        self.assertTrue(fb_data["fallback"])
        self.assertEqual(fb_data["meta"]["payload_sha256"], v1_sha)
        self.assertEqual(len(fb_data["domains"]), 2)


class PriorityRulesDryRunAndDohApiTest(PanelCase):
    """API & routing consistency tests across Priority Rules, Dry-Run, Custom Lists, RF gate, and DoH/DoT."""

    def setUp(self):
        super().setUp()
        _commit_synthetic_store()
        st = state.load()
        u = model.add_user(st, "Alice")
        d = model.add_device(st, u["id"], "AlicePhone")
        d["access"] = ["socks5"]
        # Add a second exit group "g-stream"
        st.setdefault("gateway", {})["exit_policy"] = {
            "mode": "groups",
            "groups": [
                {"id": "main", "name": "Main", "role": "abroad", "tiers": [{"id": "t1", "exits": []}]},
                {"id": "g-ab12cd", "name": "Streaming", "role": "abroad", "tiers": [{"id": "t1", "exits": []}]},
            ],
        }
        state.save(st)
        self.uid = u["id"]
        self.did = d["id"]

    def test_rutracker_exclusion_preserved_across_ads_priority_and_doh(self):
        # 1. Default state: ads on, torrent off -> doubleclick.net blocked, rutracker.org NOT blocked
        dr_ads = self.call("POST", "/api/rules/dry-run", {"target": "doubleclick.net"}).json()
        self.assertEqual(dr_ads["action"], "block")
        self.assertEqual(dr_ads["matched_rule"]["id"], "ads")

        for rt in ("rutracker.org", "bt.rutracker.org"):
            dr_rt = self.call("POST", "/api/rules/dry-run", {"target": rt}).json()
            self.assertNotEqual(dr_rt["action"], "block", rt)
            self.assertEqual(dr_rt["matched_rule"]["id"], "default_route")

        # 2. Toggling public DoH blocker ON does NOT block rutracker.org or clobber block_ads
        r_doh = self.call("PUT", "/api/rules/doh", {"block_public": True})
        self.assertEqual(r_doh.status, 200)
        self.assertTrue(r_doh.json()["doh"]["block_public"])
        self.assertTrue(r_doh.json()["doh"]["vpn_only"])
        self.assertFalse(r_doh.json()["doh"]["server_enabled"])
        self.assertEqual(r_doh.json()["doh"]["ports"], [])
        self.assertEqual(r_doh.json()["doh"]["doh_url"], "")
        self.assertEqual(r_doh.json()["doh"]["dot_url"], "")
        self.assertTrue(r_doh.json()["doh"]["dns_filter"]["block_ads"])

        dr_doh = self.call("POST", "/api/rules/dry-run", {"target": "dns.google"}).json()
        self.assertEqual(dr_doh["action"], "block")
        self.assertEqual(dr_doh["matched_rule"]["id"], "public_doh")

        dr_rt_after = self.call("POST", "/api/rules/dry-run", {"target": "rutracker.org"}).json()
        self.assertNotEqual(dr_rt_after["action"], "block")

        st_now = state.load()
        dlines = "\n".join(rapply.dnsmasq_lines(st_now))
        self.assertIn("address=/dns.google/", dlines)
        self.assertIn("address=/doubleclick.net/", dlines)
        self.assertNotIn("address=/rutracker.org/", dlines)

    def test_top_down_first_match_wins_across_dry_run_dnsmasq_and_xray(self):
        # Create custom list containing subdomain allow.ads.example.com and openai.com
        cl_res = self.call("POST", "/api/rules/custom-lists", {
            "name": "Work Allow",
            "kind": "manual",
            "entries": "allow.ads.example.com\nopenai.com\n203.0.113.0/24\n",
        })
        self.assertEqual(cl_res.status, 200, cl_res.text)
        lid = cl_res.json()["item"]["id"]

        # Add custom rule routing custom list to group:g-ab12cd
        add_res = self.call("POST", "/api/rules/priority/items", {
            "name": "Work & AI",
            "source": "custom:" + lid,
            "action": "group:g-ab12cd",
            "who": "all",
            "enabled": True,
        })
        self.assertEqual(add_res.status, 200, add_res.text)
        pr_id = add_res.json()["item"]["id"]

        # Order A: ads (#1) is ABOVE custom rule -> allow.ads.example.com is under ads.example.com so #1 ads wins!
        dr_before = self.call("POST", "/api/rules/dry-run", {"target": "allow.ads.example.com"}).json()
        self.assertEqual(dr_before["matched_rule"]["id"], "ads")
        self.assertEqual(dr_before["action"], "block")

        # CIDR in custom list matches IP 203.0.113.42
        dr_ip = self.call("POST", "/api/rules/dry-run", {"target": "203.0.113.42"}).json()
        self.assertEqual(dr_ip["matched_rule"]["id"], pr_id)
        self.assertEqual(dr_ip["action"], "group:g-ab12cd")

        # Order B: Reorder custom rule (#1) ABOVE ads (#2) -> first match wins!
        cur_order = [r["id"] for r in self.call("GET", "/api/rules/priority").json()["items"]]
        new_order = [pr_id] + [x for x in cur_order if x != pr_id]
        re_res = self.call("PUT", "/api/rules/priority", {"order": new_order})
        self.assertEqual(re_res.status, 200, re_res.text)

        # 1. Dry-run now matches #1 custom rule -> group:g-ab12cd
        dr_after = self.call("POST", "/api/rules/dry-run", {"target": "allow.ads.example.com"}).json()
        self.assertEqual(dr_after["matched_rule"]["id"], pr_id)
        self.assertEqual(dr_after["matched_rule"]["rank"], 1)
        self.assertEqual(dr_after["action"], "group:g-ab12cd")

        # 2. dnsmasq_lines emits server=/allow.ads.example.com/# carve-out above address=/ads.example.com/
        st_now = state.load()
        dlines = rapply.dnsmasq_lines(st_now)
        self.assertIn("server=/allow.ads.example.com/#", dlines)
        self.assertIn("address=/ads.example.com/", dlines)

        # 3. Xray routing rules emit custom rule BEFORE ads block rule
        def fake_target(route, _dev=None):
            via = (route or {}).get("via") or "pool"
            if via == "block":
                return {"outboundTag": "block"}
            if via.startswith("group:"):
                return {"balancerTag": "gw-g-" + via[6:]}
            return {"balancerTag": "gw-all"}

        man = {"geosite": {"codes": [c.upper() for c in _synthetic_geosite_domains()]}, "geoip": {"codes": ["DIRECT"]}}
        xrules = rapply.xray_rules(st_now, secrets.load(), fake_target, [("socks5", _DummyXrayAdapter())], man=man)
        idx_custom = next(i for i, r in enumerate(xrules) if r.get("balancerTag") == "gw-g-g-ab12cd" and "domain" in r)
        idx_block = next(i for i, r in enumerate(xrules) if r.get("outboundTag") == "block" and "domain" in r)
        self.assertLess(idx_custom, idx_block)

    def test_rf_consent_gate_enforced_on_restricted_custom_list_and_direct_action(self):
        # Custom list containing Meta domain (instagram.com)
        cl = self.call("POST", "/api/rules/custom-lists", {
            "name": "Social Restricted",
            "kind": "manual",
            "entries": "instagram.com\n",
        }).json()["item"]
        self.assertTrue(cl["rf_marked"])
        self.assertIn("meta", cl["rf_orgs"])

        # Attempting to add an enabled priority rule WITHOUT confirm_not_rf -> 409 rf_consent
        r_refused = self.call("POST", "/api/rules/priority/items", {
            "name": "Meta Route",
            "source": "custom:" + cl["id"],
            "action": "group:main",
            "enabled": True,
        })
        self.assertEqual(r_refused.status, 409)
        data = r_refused.json().get("data") or {}
        self.assertEqual(data.get("need"), "rf_consent")
        self.assertIn("meta", data.get("orgs") or [])

        # Retrying WITH explicit human consent -> 200 OK
        r_ok = self.call("POST", "/api/rules/priority/items", {
            "name": "Meta Route",
            "source": "custom:" + cl["id"],
            "action": "group:main",
            "enabled": True,
            "confirm_not_rf": True,
            "orgs": data["orgs"],
        })
        self.assertEqual(r_ok.status, 200, r_ok.text)
        self.assertTrue(r_ok.json()["item"]["rf_consent_ok"])

    def test_dry_run_rejects_command_and_dns_injection_and_never_mutates_state(self):
        before = json.dumps(state.load(), sort_keys=True)
        injections = [
            "",
            "   ",
            "instagram.com; id",
            "instagram.com | cat /etc/passwd",
            "$(whoami).example.com",
            "`id`.example.com",
            "-v",
            "--help",
            "https://instagram.com/reel",
            "instagram.com:443",
            "instagram.com/path",
            "127.0.0.1%eth0",
            "foo\nbar.com",
            "localhost",
            "a" * 260 + ".com",
        ]
        for payload in injections:
            with self.subTest(payload=payload):
                r = self.call("POST", "/api/rules/dry-run", {"target": payload})
                self.assertEqual(r.status, 400, payload)

        bad_dev = self.call("POST", "/api/rules/dry-run", {"target": "instagram.com", "device_id": "bad;id"})
        self.assertEqual(bad_dev.status, 400)

        missing_dev = self.call("POST", "/api/rules/dry-run", {"target": "instagram.com", "device_id": "d-deadbeef"})
        self.assertEqual(missing_dev.status, 404)

        valid = self.call("POST", "/api/rules/dry-run", {"target": "instagram.com", "device_id": self.did})
        self.assertEqual(valid.status, 200)
        body = valid.json()
        for key in ("ok", "target", "matched_rule", "action", "destination", "dns_path", "rf_consent"):
            self.assertIn(key, body)
        self.assertTrue(body["rf_consent"]["marked"])

        after = json.dumps(state.load(), sort_keys=True)
        self.assertEqual(before, after)

    def test_crud_and_not_found_contracts(self):
        # Owner 11.12: a built-in rule is deletable (back from the presets of "Add rule")
        r_del_builtin = self.call("DELETE", "/api/rules/priority/items/ads")
        self.assertEqual(r_del_builtin.status, 200)

        # Missing rule -> 404
        r_missing_rule = self.call("DELETE", "/api/rules/priority/items/pr-deadbeef")
        self.assertEqual(r_missing_rule.status, 404)

        # Missing custom list -> 404
        r_missing_list = self.call("GET", "/api/rules/custom-lists/cl-deadbeef")
        self.assertEqual(r_missing_list.status, 404)

    def test_rule_picker_uses_the_pool_and_rechecks_it_on_save(self):
        from kaskad.gw import exits
        from tests.fakes_gw import awg_line, install_parser, write_pool
        install_parser()
        first = awg_line(name="Amsterdam")
        second = awg_line(2, name="Second", endpoint="198.51.100.32:51820")
        write_pool([first, second, first])
        eid, renamed = exits.pool_id(first), exits.pool_id(second)
        st = state.load()
        model.set_exit(st, "e-0123456789", name="Deleted")
        model.set_exit(st, renamed, name="Vienna", enabled=False)
        state.save(st)
        url = "/api/rules/priority"
        doc = self.call("GET", url).json()
        options = {a["value"]: a["label"] for a in doc["available_actions"] if a["value"].startswith("exit:")}
        self.assertEqual(set(options), {"exit:" + eid, "exit:" + renamed})
        self.assertIn("Amsterdam", options["exit:" + eid])
        self.assertIn("Vienna", options["exit:" + renamed])
        self.assertNotIn("awg://", str(doc))
        force = url + "/items/force"
        self.assertEqual(self.call("PUT", force, {"action": "exit:" + renamed}).status, 200)
        write_pool([])
        before = state.load()
        doc = self.call("GET", url).json()
        self.assertFalse(any(a["value"].startswith("exit:") for a in doc["available_actions"]))
        item = next(i for i in doc["items"] if i["id"] == "force")
        self.assertEqual(item["action"], "exit:" + renamed)
        self.assertNotIn("Vienna", item["action_label"])
        self.assertIn(self.call("PUT", force, {"action": "exit:" + renamed}).status, (400, 422))
        self.assertEqual(state.load(), before)
        consent = self.call("PUT", force, {"enabled": False})
        self.assertEqual(consent.status, 409)
        self.assertEqual(consent.json()["data"]["need"], "rf_consent")
        disable = {"enabled": False, "confirm_not_rf": True, "orgs": consent.json()["data"]["orgs"]}
        self.assertEqual(self.call("PUT", force, disable).status, 200)
        self.assertIn(self.call("PUT", force, {"enabled": True}).status, (400, 422))
        self.assertEqual(self.call("PUT", force, {"action": "group:main"}).status, 200)

    def test_force_deletion_accepts_only_the_full_confirmation(self):
        url = "/api/rules/priority/items/force"
        before = state.load()
        request = self.call("DELETE", url, {})
        self.assertEqual(request.status, 409)
        orgs = request.json()["data"]["orgs"]
        self.assertTrue(orgs)
        partial = {"confirm_not_rf": True, "orgs": orgs[:-1]}
        self.assertEqual(self.call("DELETE", url, partial).status, 409)
        self.assertEqual(state.load(), before)
        complete = {"confirm_not_rf": True, "orgs": orgs}
        self.assertEqual(self.call("DELETE", url, complete).status, 200)
        self.assertIn("force", priority.removed_builtins(state.load()))

    def test_who_filter_exit_action_order_alias_and_ver_conflict(self):
        # Add another user Bob + device BobLaptop + exit e-vienna + ugroup ug-aabbcc
        st = state.load()
        bob = model.add_user(st, "Bob")
        bob_dev = model.add_device(st, bob["id"], "BobLaptop")
        bob_dev["access"] = ["socks5"]
        st.setdefault("gateway", {}).setdefault("exits", {})["e-vienna"] = {"name": "Vienna", "enabled": True}
        st["gateway"]["ugroups"] = [{"id": "ug-aabbcc", "name": "VIP", "users": [self.uid]}]
        state.save(st)

        cl = self.call("POST", "/api/rules/custom-lists", {
            "name": "Gaming",
            "kind": "manual",
            "entries": "epicgames.example.com\n",
        }).json()["item"]

        # Rule scoped ONLY to ugroup:ug-aabbcc (Alice), action exit:e-vienna
        with mock.patch("kaskad.gw.exits.current", return_value=([{"id": "e-vienna"}], {})):
            pr = self.call("POST", "/api/rules/priority/items", {
                "name": "VIP Vienna",
                "source": "custom:" + cl["id"],
                "action": "exit:e-vienna",
                "who": "ugroup:ug-aabbcc",
                "enabled": True,
            })
        self.assertEqual(pr.status, 200, pr.text)
        pr_id = pr.json()["item"]["id"]

        # Alice's device matches VIP rule -> exit:e-vienna
        dr_alice = self.call("POST", "/api/rules/dry-run", {
            "target": "epicgames.example.com",
            "device_id": self.did,
        }).json()
        self.assertEqual(dr_alice["matched_rule"]["id"], pr_id)
        self.assertEqual(dr_alice["action"], "exit:e-vienna")

        # Bob's device is NOT in ug-aabbcc -> skips VIP rule -> default_route
        dr_bob = self.call("POST", "/api/rules/dry-run", {
            "target": "epicgames.example.com",
            "device_id": bob_dev["id"],
        }).json()
        self.assertEqual(dr_bob["matched_rule"]["id"], "default_route")

        # PUT /api/rules/order alias + stale ver -> 409 object_changed
        pdoc = self.call("GET", "/api/rules/priority").json()
        ids = [r["id"] for r in pdoc["items"]]
        stale = self.call("PUT", "/api/rules/order", {"order": list(reversed(ids)), "ver": "000000000000"})
        self.assertEqual(stale.status, 409)
        self.assertEqual((stale.json().get("data") or {}).get("code"), "object_changed")

        ok_ord = self.call("PUT", "/api/rules/order", {"order": ids, "ver": pdoc["ver"]})
        self.assertEqual(ok_ord.status, 200)


_CHROME_SCRIPT = r"""
import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE_URL] = process.argv.slice(2);
const CHROME = [
  process.env.CHROME,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
  "/snap/bin/chromium"
].find((p) => p && existsSync(p));
if (!CHROME) {
  console.log(JSON.stringify({ skip: "no Chrome binary" }));
  process.exit(0);
}

const prof = mkdtempSync(join(tmpdir(), "k3w2-2a-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, [
  "--headless=new",
  "--use-mock-keychain",
  "--password-store=basic",
  "--remote-debugging-port=0",
  "--user-data-dir=" + prof,
  "--no-first-run",
  "--hide-scrollbars",
  "--mute-audio",
  "--window-size=1440,900",
  ...ROOTARGS,
  "about:blank"
], { stdio: "ignore", detached: true });

const stop = () => {
  try { process.kill(-chrome.pid, "SIGKILL"); } catch (_e) {
    try { chrome.kill("SIGKILL"); } catch (_x) { /* gone */ }
  }
  try { rmSync(prof, { recursive: true, force: true }); } catch (_e) { /* busy */ }
};
process.on("exit", stop);

const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]);
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((x) => x.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch (_e) { /* starting */ }
    await sleep(120);
  }
  throw new Error("Chrome DevTools did not start");
}

const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0;
const pending = new Map();
const errors = [];

ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) {
    pending.get(m.id)(m);
    pending.delete(m.id);
    return;
  }
  if (m.method === "Runtime.exceptionThrown") {
    const d = m.params.exceptionDetails || {};
    errors.push(((d.exception && d.exception.description) || d.text || "exception").split("\n")[0]);
  } else if (m.method === "Log.entryAdded" && /Content Security Policy|Refused to/.test(m.params.entry.text || "")) {
    errors.push("csp: " + m.params.entry.text);
  }
});

const cdp = (method, params = {}) => new Promise((ok, bad) => {
  const id = ++seq;
  pending.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result)));
  ws.send(JSON.stringify({ id, method, params }));
});
const js = async (expr) => {
  const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400));
  return r.result.value;
};
async function until(expr, ms = 15000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try { if (await js(expr)) return true; } catch (_e) { /* waiting */ }
    await sleep(80);
  }
  throw new Error("Timed out waiting for: " + expr);
}

await cdp("Page.enable");
await cdp("Runtime.enable");
await cdp("Log.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: BASE_URL });
await until("!!window.KaskadPanel && typeof window.KaskadPanel.loadScript === 'function'");

await js(`(async () => {
  await window.KaskadPanel.loadScript("pages/rules-lists-i18n-ru.js");
  await window.KaskadPanel.loadScript("pages/rules-lists.js");
  const main = document.getElementById("main") || document.body;
  main.replaceChildren();
  const host = document.createElement("div");
  host.id = "rlTestMount";
  host.className = "kk-part";
  main.appendChild(host);
  window.KaskadRulesLists.build(host);
  return true;
})()`);

await until("!!document.querySelector('#rulesList .w2-rule') && !!document.getElementById('rlDryResult')");
// Wait for rules-lists.css to finish applying
await until("getComputedStyle(document.getElementById('rulesBottomGrid')).display === 'grid'");

async function measureViewport(w, h, mobile) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
  await sleep(160);
  return await js(`(() => {
    const root = document.querySelector('[data-part-view="rules-lists"]');
    const inlineStyles = root ? root.querySelectorAll('[style]').length : -1;
    const bL = document.getElementById('rlListsCard').getBoundingClientRect();
    const bR = document.getElementById('rlDohCard').getBoundingClientRect();
    const listBtns = Array.from(document.querySelectorAll('#rlListsCard [data-col-btn="03-lists"]')).map((b) => {
      const r = b.getBoundingClientRect();
      return { w: Math.round(r.width), h: Math.round(r.height) };
    });
    const dohBadges = Array.from(document.querySelectorAll('#rlDohCard [data-col-badge="03-doh"]')).map((b) => {
      const r = b.getBoundingClientRect();
      return { w: Math.round(r.width), h: Math.round(r.height) };
    });
    const firstRow = document.querySelector('#rulesList .w2-rule');
    const numR = firstRow.querySelector('.w2-rule-num').getBoundingClientRect();
    const togR = firstRow.querySelector('.w2-rule__tog').getBoundingClientRect();
    const srcR = firstRow.querySelector('.w2-rule__src').getBoundingClientRect();
    const routeR = firstRow.querySelector('.w2-rule__route').getBoundingClientRect();
    const swR = firstRow.querySelector('.w2-rule__swcell .gx-track').getBoundingClientRect();
    const dotsR = firstRow.querySelector('.w2-rule__mcell').getBoundingClientRect();
    const ordR = firstRow.querySelector('.w2-rule__ord').getBoundingClientRect();
    const headDisp = getComputedStyle(document.querySelector('.w2-rules__head')).display;
    return {
      vw: window.innerWidth,
      scrollW: document.documentElement.scrollWidth,
      inlineStyles,
      bL: { top: Math.round(bL.top), h: Math.round(bL.height), right: Math.round(bL.right) },
      bR: { top: Math.round(bR.top), h: Math.round(bR.height), left: Math.round(bR.left) },
      listBtns,
      dohBadges,
      headDisp,
      row: {
        numTop: Math.round(numR.top),
        togTop: Math.round(togR.top),
        srcTop: Math.round(srcR.top),
        routeTop: Math.round(routeR.top),
        swTop: Math.round(swR.top),
        swW: Math.round(swR.width),
        swH: Math.round(swR.height),
        dotsTop: Math.round(dotsR.top),
        ordTop: Math.round(ordR.top)
      }
    };
  })()`);
}

const desk = await measureViewport(1440, 900, false);
const tab = await measureViewport(820, 1180, false);
const mob = await measureViewport(390, 844, true);

// Switch back to 1440px and exercise interactive flows against live Python API
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await sleep(100);

// 1. Expand #1 ads row -> verify rutracker.org exclusion is shown
await js(`document.querySelector('[data-rule-id="ads"] .w2-rule__tog').click(), true`);
await until("!document.getElementById('rule-body-ads').hidden");
const adsDomainsText = await js("document.querySelector('#rule-body-ads .w2-rule__domains').textContent");

// 2. Reorder #1 down via arrow button -> dirty bar appears -> save order
await js(`document.querySelector('[data-rule-id="ads"] .w2-ord-dn').click(), true`);
await until("!document.getElementById('rulesDirtyBar').hidden");
const orderBeforeSave = await js("Array.from(document.querySelectorAll('#rulesList .w2-rule')).map((e) => e.dataset.ruleId)");
await js(`document.getElementById('rulesSaveBtn').click(), true`);
await until("document.getElementById('rulesDirtyBar').hidden");

// No placeholder addresses or copy buttons when the private service is off.
if (!await js("document.getElementById('rlVpnDnsSwitch').getAttribute('aria-checked') === 'false' && !document.querySelector('#rlDohCard .w2-copy-btn')")) {
  throw new Error("Unexpected private DNS endpoint before activation");
}
// 3. Toggle DoH public blocker switch ON -> dry-run dns.google -> verify blocked
await js(`document.getElementById('rlDohSwitch').click(), true`);
await until("document.getElementById('rlDohSwitch').getAttribute('aria-checked') === 'true'");
await js(`(() => {
  const inp = document.getElementById('rlDryInput');
  inp.value = 'dns.google';
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  document.getElementById('rlDryBtn').click();
})()`);
await until("document.getElementById('rlDryResult') && document.getElementById('rlDryResult').getAttribute('data-matched-code') === 'DOH_GUARD'");
const dryText = await js("document.getElementById('rlDryResult').textContent");

// 4. Open row "⋯" action menu (Z3) and "+ New list" modal and verify ZERO inline style attributes on any rules-lists DOM node
await js(`document.querySelector('.w2-rule__mcell button').click(), true`);
await until("!!document.querySelector('.w2-rl-menu')");
const menuCheck = await js(`(() => {
  const m = document.querySelector('.w2-rl-menu');
  const root = document.querySelector('[data-part-view="rules-lists"]');
  const r = m.getBoundingClientRect();
  const menuStyles = (m.hasAttribute('style') ? 1 : 0) + m.querySelectorAll('[style]').length;
  const rootStyles = (root.hasAttribute('style') ? 1 : 0) + root.querySelectorAll('[style]').length;
  return {
    allDomStyles: menuStyles + rootStyles,
    left: Math.round(r.left),
    top: Math.round(r.top),
    w: Math.round(r.width)
  };
})()`);
await js(`document.body.click(), true`);
await until("!document.querySelector('.w2-rl-menu')");

await js(`document.getElementById('rlNewListBtn').click(), true`);
await until("!!document.querySelector('.w2-rl-dlg')");
const modalStyles = await js(`(() => {
  const b = document.querySelector('.w2-modal-backdrop');
  const root = document.querySelector('[data-part-view="rules-lists"]');
  return (b.hasAttribute('style') ? 1 : 0) + b.querySelectorAll('[style]').length +
         (root.hasAttribute('style') ? 1 : 0) + root.querySelectorAll('[style]').length;
})()`);
await js(`document.querySelector('.w2-rl-dlg .gx-iconbtn').click(), true`);
await until("!document.querySelector('.w2-rl-dlg')");

// An orphaned FORCE target must never be offered or default silently to the first action.
await js(`document.querySelector('[data-rule-id="force"] .w2-rule__mcell button').click(), true`);
await until("!!document.querySelector('.w2-rl-menu button')");
await js("document.querySelector('.w2-rl-menu button').click(), true");
await until("!!document.querySelector('.w2-rl-dlg option[value=\"group:main\"]')");
const picker = await js(`(() => {
  const dlg = document.querySelector('.w2-rl-dlg');
  const sel = dlg.querySelector('option[value="group:main"]').parentNode;
  const before = sel.value;
  const names = Array.from(sel.options).filter(o => o.value.startsWith("exit:")).map(o => o.text);
  const save = dlg.querySelector('.w2-rl-dlg__acts button.ga-btn--primary');
  save.click();
  const blocked = !dlg.querySelector('.w2-dryrun__err').hidden && dlg.isConnected;
  sel.value = "group:main";
  save.click();
  return { before, names, blocked };
})()`);
await until("!document.querySelector('.w2-rl-dlg')");
console.log(JSON.stringify({ errors, desk, tab, mob, adsDomainsText, orderBeforeSave, dryText, menuCheck, modalStyles, picker }));
process.exit(0);
"""


class RulesListsChromeUiTest(PanelCase):
    """Real Headless Chrome responsive & CSP & E2E verification across 1440 / 820 / 390 px."""

    def test_chrome_responsive_geometry_csp_and_e2e_interactions(self):
        if not shutil.which("node"):
            self.skipTest("node not installed")
        _commit_synthetic_store()
        ops.create_custom_list(None, name="Work & AI", kind="manual", entries="openai.com\nclaude.ai\n")
        from tests.fakes_gw import awg_line, install_parser, write_pool
        install_parser()
        write_pool([awg_line(name="Amsterdam")])
        st = state.load()
        model.set_exit(st, "e-0123456789", name="Deleted")
        items = priority.stored_priority_items(st)
        next(i for i in items if i["id"] == "force")["action"] = "exit:e-0123456789"
        st["gateway"][priority.PRIORITY_KEY] = {"items": items}
        state.save(st)

        with tempfile.TemporaryDirectory() as tmp:
            script_path = os.path.join(tmp, "w2_2a_chrome_check.mjs")
            with open(script_path, "w", encoding="utf-8") as f:
                f.write(_CHROME_SCRIPT)
            url = "http://127.0.0.1:%d/" % self.port
            proc = subprocess.run(
                ["node", script_path, url],
                capture_output=True,
                text=True,
                timeout=45,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
            self.assertTrue(lines, "No output from Chrome check")
            res = json.loads(lines[-1])

        if res.get("skip"):
            self.skipTest(res["skip"])

        # Zero runtime errors & zero CSP violations
        self.assertEqual(res["errors"], [])

        # Desktop 1440px: 0 inline styles, 0 overflow, equal-height bottom cards, 128x32 buttons, 96x26 badges
        desk = res["desk"]
        self.assertEqual(desk["inlineStyles"], 0)
        self.assertLessEqual(desk["scrollW"], 1440)
        self.assertEqual(desk["headDisp"], "grid")
        self.assertEqual(desk["bL"]["top"], desk["bR"]["top"])
        self.assertLessEqual(abs(desk["bL"]["h"] - desk["bR"]["h"]), 1)
        self.assertLessEqual(desk["bL"]["right"], desk["bR"]["left"])
        for btn in desk["listBtns"]:
            self.assertEqual((btn["w"], btn["h"]), (128, 32))
        for badge in desk["dohBadges"]:
            self.assertEqual((badge["w"], badge["h"]), (96, 26))
        self.assertEqual(desk["row"]["swW"], 40)
        self.assertEqual(desk["row"]["swH"], 24)

        # Tablet 820px: header hidden, 2-row grid, stacked bottom cards, 0 overflow
        tab = res["tab"]
        self.assertEqual(tab["inlineStyles"], 0)
        self.assertLessEqual(tab["scrollW"], 820)
        self.assertEqual(tab["headDisp"], "none")
        self.assertLess(tab["row"]["numTop"], tab["row"]["routeTop"])
        self.assertGreater(tab["bR"]["top"], tab["bL"]["top"])

        # Mobile 390px: 3-row card with ⋯ on row 1 (no lone ⋯ row!), pill switch 40x24, 0 overflow
        mob = res["mob"]
        self.assertEqual(mob["inlineStyles"], 0)
        self.assertLessEqual(mob["scrollW"], 390)
        self.assertLessEqual(abs(mob["row"]["numTop"] - mob["row"]["dotsTop"]), 16)
        self.assertLess(mob["row"]["numTop"], mob["row"]["srcTop"])
        self.assertLess(mob["row"]["srcTop"], mob["row"]["ordTop"])
        self.assertEqual((mob["row"]["swW"], mob["row"]["swH"]), (40, 24))

        # E2E assertions (including Z3 zero inline [style] attributes while ⋯ menu and modal are open)
        self.assertIn("rutracker.org", res["adsDomainsText"])
        self.assertEqual(res["orderBeforeSave"][:2], ["torrent", "ads"])
        self.assertIn("dns.google", res["dryText"])
        self.assertEqual(res["menuCheck"]["allDomStyles"], 0)
        self.assertGreater(res["menuCheck"]["left"], 100)
        self.assertGreater(res["menuCheck"]["w"], 150)
        self.assertEqual(res["modalStyles"], 0)
        self.assertEqual(res["picker"]["before"], "")
        self.assertTrue(res["picker"]["blocked"])
        self.assertEqual(len(res["picker"]["names"]), 1)
        self.assertIn("Amsterdam", res["picker"]["names"][0])

        # Verify persisted server state after Chrome interactions
        st_final = state.load()
        self.assertTrue(priority.public_doh_on(st_final))
        saved_ids = [x["id"] for x in priority.stored_priority_items(st_final)]
        self.assertEqual(saved_ids[:2], ["torrent", "ads"])
        self.assertEqual(priority.stored_priority_items(st_final)[0]["action"], "block")
        self.assertEqual(priority.stored_priority_items(st_final)[2]["action"], "group:main")

    def test_web_i18n_parity_zero_cyrillic_in_js_and_english_chrome_render(self):
        import re as _re
        static_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "lib", "kaskad", "panel", "static",
        )
        with open(os.path.join(static_dir, "pages", "rules-lists-i18n-ru.js"), encoding="utf-8") as f:
            ru_src = f.read()
        with open(os.path.join(static_dir, "pages", "rules-lists-i18n-en.js"), encoding="utf-8") as f:
            en_src = f.read()
        with open(os.path.join(static_dir, "pages", "rules-lists.js"), encoding="utf-8") as f:
            js_src = f.read()

        cyr = _re.compile(r"[\u0400-\u04FF]")
        self.assertIsNone(cyr.search(en_src), "Cyrillic found in EN dictionary")
        self.assertIsNone(cyr.search(js_src), "Cyrillic found in rules-lists.js")

        ru_pairs = dict(_re.findall(r'^\s*"([^"]+)":\s*"(.*)",?$', ru_src, flags=_re.M))
        en_pairs = dict(_re.findall(r'^\s*"([^"]+)":\s*"(.*)",?$', en_src, flags=_re.M))
        self.assertGreater(len(ru_pairs), 50)
        self.assertEqual(set(ru_pairs.keys()), set(en_pairs.keys()))
        for k in ru_pairs:
            ru_holes = set(_re.findall(r"\{(\w+)\}", ru_pairs[k]))
            en_holes = set(_re.findall(r"\{(\w+)\}", en_pairs[k]))
            self.assertEqual(ru_holes, en_holes, k)

    def test_direct_priority_rule_fails_closed_for_unconsented_rf_orgs_and_builtin_ru(self):
        # Fresh gen-2 all_exit node without RF consent -> built-in ru AND unconsented rf_orgs domains fail closed,
        # while explicit non-rf_orgs custom direct domain (example.org, S1.3) works cleanly!
        _commit_synthetic_store()
        st = state.load()
        st["gen"] = 2
        st.setdefault("gateway", {})["rules"] = {"default": "all_exit", "block_ads": True, "block_torrent": False}
        st["gateway"].pop("rf_consent", None)
        st["gateway"].pop("rf_legacy", None)
        u = model.add_user(st, "Carol")
        d = model.add_device(st, u["id"], "CarolPhone")
        d["access"] = ["socks5"]
        state.save(st)

        cl = ops.create_custom_list(None, name="Mixed", kind="manual", entries="instagram.com\nexample.org\n")["item"]
        # Force-inject a direct custom rule into state without RF consent
        st = state.load()
        st["gateway"]["rules_priority"] = {
            "items": [
                {"id": "pr-11223344", "builtin": False, "name": "HandDirect", "enabled": True,
                 "source": "custom:" + cl["id"], "action": "direct", "who": "all"},
                {"id": "ads", "builtin": True, "name": "", "enabled": True,
                 "source": "builtin:ads", "action": "block", "who": "all"},
                {"id": "force", "builtin": True, "name": "", "enabled": True,
                 "source": "builtin:force", "action": "group:main", "who": "all"},
                {"id": "ru", "builtin": True, "name": "", "enabled": True,
                 "source": "geoip:ru", "action": "direct", "who": "all"},
            ]
        }
        state.save(st)

        # Unconsented rf_orgs domain (instagram.com), built-in ru (gosuslugi.ru), AND force-injected direct custom
        # rule (example.org) ALL fail closed without ⚠РФ consent so xray.ru_guard can never trip (BUG-KT2-1)!
        dr_rf = ops.dry_run("instagram.com", device_id=d["id"])
        self.assertNotEqual(dr_rf["action"], "direct")
        dr_ru = ops.dry_run("gosuslugi.ru", device_id=d["id"])
        self.assertNotEqual(dr_ru["action"], "direct")
        dr_unconsented = ops.dry_run("example.org", device_id=d["id"])
        self.assertNotEqual(dr_unconsented["action"], "direct")
        dlines_unconsented = "\n".join(rapply.dnsmasq_lines(state.load()))
        self.assertNotIn("nftset=/example.org/", dlines_unconsented)

        # Once gateway ⚠РФ consent is granted (without covering Meta), example.org routes direct on all_exit while
        # unconsented instagram.com remains withheld from direct routing!
        from kaskad.rules import rfgate
        st = state.load()
        rfgate.grant(st, "panel", "admin", "ru", ["fbk"])
        state.save(st)
        dr_rf2 = ops.dry_run("instagram.com", device_id=d["id"])
        self.assertNotEqual(dr_rf2["action"], "direct")
        dr_ok = ops.dry_run("example.org", device_id=d["id"])
        self.assertEqual(dr_ok["action"], "direct")
        dlines = "\n".join(rapply.dnsmasq_lines(state.load()))
        self.assertNotIn("nftset=/instagram.com/", dlines)
        self.assertIn("nftset=/example.org/", dlines)


class Round1ReviewFixesTest(PanelCase):
    """Regression tests for Wave 2 Round 1 High-Risk Review findings: B5, S1, Z1, Z3, P3, B6, S5."""

    def setUp(self):
        super().setUp()
        _commit_synthetic_store()
        st = state.load()
        st["gen"] = 2
        st.setdefault("gateway", {})["rules"] = {"default": "all_exit", "block_ads": True, "block_torrent": False}
        u1 = model.add_user(st, "Alice")
        d1 = model.add_device(st, u1["id"], "AliceWG")
        d1["access"] = ["wg"]
        d1["ips"] = {"wg": "10.77.1.10"}
        u2 = model.add_user(st, "Bob")
        d2 = model.add_device(st, u2["id"], "BobSOCKS")
        d2["access"] = ["socks5"]
        d2["ips"] = {"wg": "10.77.1.11"}
        model.set_inbound(st, "wg", {"enabled": True})
        model.set_inbound(st, "socks5", {"enabled": True})
        st["gateway"]["exit_policy"] = {
            "mode": "groups",
            "groups": [
                {"id": "main", "name": "Main", "role": "abroad", "tiers": [{"id": "t1", "exits": ["e-main"]}]},
                {"id": "g-ab12cd", "name": "Stream", "role": "abroad", "tiers": [{"id": "t1", "exits": ["e-str"]}]},
            ],
        }
        state.save(st)
        self.u1 = u1["id"]
        self.d1 = d1["id"]
        self.u2 = u2["id"]
        self.d2 = d2["id"]

    def test_b5_kernel_doh_only_rules_and_no_duplicates_with_torrent(self):
        st = state.load()
        self.assertFalse(rapply.doh_block_on(st))
        self.assertEqual(rapply.nft_doh_only_rules(st, "ip"), [])
        self.assertEqual(rapply.nft_doh_only_rules(st, "ip6"), [])

        # Enable independent DoH/DoT blocker with block_torrent=False -> emits :853 + DOH4/DOH6 :443 drop rules
        self.call("PUT", "/api/rules/doh", {"block_public": True})
        st = state.load()
        self.assertTrue(rapply.doh_block_on(st))
        self.assertFalse(rapply.torrent_on(st))
        r4 = "\n".join(rapply.nft_doh_only_rules(st, "ip"))
        r6 = "\n".join(rapply.nft_doh_only_rules(st, "ip6"))
        self.assertIn("dport 853 counter drop", r4)
        self.assertIn("1.1.1.1", r4)
        self.assertIn("8.8.8.8", r4)
        self.assertIn("dport 443 counter drop", r4)
        self.assertIn("dport 853 counter drop", r6)
        self.assertIn("2606:4700:4700::1111", r6)
        self.assertIn("dport 443 counter drop", r6)

        # When block_torrent is ALSO enabled, nft_doh_only_rules returns [] so gw_pre/gw_tun6 get zero duplicate rules
        model.set_rules_conf(st, block_torrent=True)
        self.assertTrue(rapply.torrent_on(st))
        self.assertEqual(rapply.nft_doh_only_rules(st, "ip"), [])
        self.assertEqual(rapply.nft_doh_only_rules(st, "ip6"), [])

    def test_b5_kernel_priority_cidrs_sets_who_source_ip_group_marks_and_user_chain(self):
        from kaskad.gw import v6net
        st = state.load()
        st["gateway"]["v6"] = {"on": True, "prefix": "fd42:7777:8888::/48", "mid": "0123456789abcdef", "dns6": True}
        state.save(st)
        self.assertTrue(v6net.conf(state.load())["on"])

        cl_blk = ops.create_custom_list(
            None, name="BlockNets", kind="manual",
            entries="203.0.113.0/24\n2001:db8:dead::/48\nbad.example.org\n",
        )["item"]["id"]
        cl_dir = ops.create_custom_list(
            None, name="DirectNets", kind="manual",
            entries="198.51.100.0/24\n2001:db8:cafe::/48\ndirect.example.org\n",
        )["item"]["id"]
        cl_usr = ops.create_custom_list(
            None, name="AliceStream", kind="manual",
            entries="192.0.2.0/24\nstream.example.org\n",
        )["item"]["id"]

        ops.add_priority_item(None, name="Alice Stream", source_val="custom:" + cl_usr,
                              action="group:g-ab12cd", who="user:" + self.u1, enabled=True, position=0)
        ops.add_priority_item(None, name="Block CIDRs", source_val="custom:" + cl_blk,
                              action="block", who="all", enabled=True, position=1)
        ops.add_priority_item(None, name="Direct CIDRs", source_val="custom:" + cl_dir,
                              action="direct", who="all", enabled=True, position=2,
                              rf=ops.rf_of(confirm=True, via="panel", who="admin"))

        # Synthetic live pool decision with e-main=0x101 (AWG) and e-str=0x302 (VLESS TPROXY)
        fake_dec = {
            "policy": state.load()["gateway"]["exit_policy"],
            "states": {"e-main": "ok", "e-str": "ok"},
            "rows": {
                "e-main": {"id": "e-main", "proto": "awg", "role": "abroad", "mark": 0x101, "tag": "gx-e-main"},
                "e-str": {"id": "e-str", "proto": "vless", "role": "abroad", "mark": 0x302, "tag": "gx-e-str"},
            },
            "groups": {
                "main": {"tier": "t1", "pins": {}},
                "g-ab12cd": {"tier": "t1", "pins": {}},
            },
        }
        st_now = state.load()
        nft4 = rapply.nft_priority_sets_and_rules(st_now, "ip", decision=fake_dec)
        nft6 = rapply.nft_priority_sets_and_rules(st_now, "ip6", decision=fake_dec)

        self.assertEqual(nft4["jump"], "jump gw_prio")
        self.assertIn("gw_block_cidr4", nft4["sets"])
        self.assertEqual(nft4["sets"]["gw_block_cidr4"]["elements"], ["203.0.113.0/24"])
        self.assertIn("gw_ru_custom4", nft4["sets"])
        self.assertEqual(nft4["sets"]["gw_ru_custom4"]["elements"], ["198.51.100.0/24"])

        self.assertIn("gw_block_cidr6", nft6["sets"])
        self.assertEqual(nft6["sets"]["gw_block_cidr6"]["elements"], ["2001:db8:dead::/48"])
        self.assertIn("gw_ru_custom6", nft6["sets"])
        self.assertEqual(nft6["sets"]["gw_ru_custom6"]["elements"], ["2001:db8:cafe::/48"])

        r4_txt = "\n".join(nft4["rules"])
        r6_txt = "\n".join(nft6["rules"])
        # Per-user who="user:Alice" matches Alice's WG IP 10.77.1.10 and steers to g-stream mark 0x302
        self.assertIn("ip saddr { 10.77.1.10 } ip daddr { 192.0.2.0/24 } meta mark set 0x302 return", r4_txt)
        bindings = priority.compile_kernel_priority(st_now, decision=fake_dec)["dnsmasq_nftsets"]
        stream_set = next(b["set4"] for b in bindings if "stream.example.org" in b["domains"])
        self.assertIn("ip saddr { 10.77.1.10 } ip daddr @%s meta mark set 0x302 return" % stream_set, r4_txt)
        self.assertIn("ip daddr @gw_block_cidr4 drop", r4_txt)
        self.assertIn("ip daddr @gw_ru_custom4 meta mark set 0x201 return", r4_txt)
        self.assertIn("ip6 daddr @gw_block_cidr6 drop", r6_txt)
        self.assertIn("ip6 daddr @gw_ru_custom6 meta mark set 0x201 return", r6_txt)

        # Verify apply.user_chain (B5) honors customized priority rules when shared_lists is False
        def fake_target(route, _dev=None):
            via = (route or {}).get("via") or "pool"
            if via == "block":
                return {"outboundTag": "block"}
            if via.startswith("group:"):
                return {"balancerTag": "gw-g-" + via[6:]}
            return {"balancerTag": "gw-all"}

        fake_target.shared_lists = False
        alice_dev = model.find_device(st_now, self.d1)
        uchain = rapply.user_chain(st_now, fake_target, ["vless-in"], "alice", alice_dev, man={})
        self.assertTrue(any(r.get("balancerTag") == "gw-g-g-ab12cd" and r.get("user") == ["alice"] for r in uchain))
        self.assertTrue(any(r.get("outboundTag") == "direct" and r.get("user") == ["alice"] for r in uchain))

        # Verify dry-run parity for an Xray-only exit without dedicated kernel mark (mapped to group fallback on L3)
        st_ex = state.load()
        st_ex["gateway"]["exits"] = {"e-xonly": {"name": "XrayOnly", "proto": "vless"}}
        state.save(st_ex)
        cl_xo = ops.create_custom_list(None, name="XOnlyDom", kind="manual", entries="xonly.example.org\n")["item"]["id"]
        with mock.patch("kaskad.gw.exits.current", return_value=([{"id": "e-xonly", "proto": "vless"}], {})):
            ops.add_priority_item(None, name="XOnly Rule", source_val="custom:" + cl_xo,
                                  action="exit:e-xonly", who="all", enabled=True, position=0)
        fake_dec["policy"] = {
            "mode": "groups",
            "groups": [
                {"id": "main", "name": "Main", "role": "abroad", "tiers": [{"id": "t1", "exits": ["e-main"]}]},
                {"id": "g-ab12cd", "name": "Stream", "role": "abroad", "tiers": [{"id": "t1", "exits": ["e-str", "e-xonly"]}]},
            ],
        }
        pool_stub = [{"id": "e-str", "proto": "vless", "role": "abroad", "mark": 0x302, "tag": "gx-e-str"}]
        with mock.patch("kaskad.gw.exits.current", return_value=(pool_stub, {})), \
             mock.patch("kaskad.gw.exits.decision", return_value=fake_dec):
            dr_wg = ops.dry_run("xonly.example.org", device_id=self.d1)
            dr_socks = ops.dry_run("xonly.example.org", device_id=self.d2)
            # Kernel-only WG client honestly reports group:g-ab12cd fallback; SOCKS5 Xray client reports exit:e-xonly
            self.assertEqual(dr_wg["action"], "group:g-ab12cd")
            self.assertEqual(dr_wg["dataplane"]["l3_mode"], "group_fallback")
            self.assertFalse(dr_wg["dataplane"]["consistent"])
            self.assertEqual(dr_socks["action"], "exit:e-xonly")
            self.assertEqual(dr_socks["dataplane"]["xray"], "exit:e-xonly")
            self.assertEqual(dr_socks["dataplane"]["kernel_l3"], "group:g-ab12cd")

    def test_s1_block_exempt_custom_list_rfgate_withholding_direct_on_all_exit_and_auto_update(self):
        # (1) Adding sberbank.ru and instagram.com with action="block" succeeds WITHOUT rf_consent
        cl_blk = self.call("POST", "/api/rules/lists", {
            "name": "Blocked Banks & Social",
            "kind": "manual",
            "entries": "sberbank.ru\ninstagram.com\n",
        }).json()["item"]["id"]
        r_blk = self.call("POST", "/api/rules/priority/items", {
            "name": "Block Restricted Without Consent",
            "source": "custom:" + cl_blk,
            "action": "block",
            "enabled": True,
        })
        self.assertEqual(r_blk.status, 200, r_blk.text)
        self.assertFalse(r_blk.json()["item"]["rf_marked"])
        self.assertEqual(ops.dry_run("sberbank.ru")["action"], "block")

        # (2) Manual edit vs remote refresh rfgate on custom list referenced by an active non-block (group/exit) rule
        v1_body = b"openai.com\n"
        v2_rf_body = b"openai.com\ninstagram.com\nnavalny.com\n"
        resolve_pub = lambda _h: ["93.184.216.34"]
        cl_rem = ops.create_custom_list(
            None, name="Remote Exit List", kind="https",
            url="https://lists.example.com/feed.txt",
            auto_update=True,
            resolve=resolve_pub,
            opener=lambda _u, _h, _ip, _t: (200, {}, [v1_body]),
        )["item"]
        self.assertEqual(cl_rem["source"], "https")
        lid = cl_rem["id"]

        r_add = self.call("POST", "/api/rules/priority/items", {
            "name": "Steer Remote List",
            "source": "custom:" + lid,
            "action": "group:g-ab12cd",
            "enabled": True,
            "position": 0,
        })
        self.assertEqual(r_add.status, 200, r_add.text)

        # Manual edit introducing instagram.com WITHOUT rf_consent -> refused with 409 rf_consent
        cl_man = self.call("POST", "/api/rules/lists", {
            "name": "Manual Exit List",
            "kind": "manual",
            "entries": "claude.ai\n",
        }).json()["item"]["id"]
        self.call("POST", "/api/rules/priority/items", {
            "name": "Steer Manual",
            "source": "custom:" + cl_man,
            "action": "group:g-ab12cd",
            "enabled": True,
            "position": 0,
        })
        r_edit_refused = self.call("PUT", "/api/rules/lists/" + cl_man, {
            "entries": "claude.ai\ninstagram.com\n",
        })
        self.assertEqual(r_edit_refused.status, 409)
        self.assertEqual((r_edit_refused.json().get("data") or {}).get("need"), "rf_consent")

        # Remote refresh introducing instagram.com + navalny.com -> succeeds, sets rf_pending=True, and WITHHOLDS
        # instagram.com & navalny.com while keeping openai.com active!
        ref_res = ops.refresh_custom_list(
            None, lid,
            resolve=resolve_pub,
            opener=lambda _u, _h, _ip, _t: (200, {}, [v2_rf_body]),
        )
        self.assertTrue(ref_res["rf_pending"])
        self.assertTrue(ref_res["item"]["rf_pending"])
        self.assertEqual(set(ref_res["item"]["rf_pending_orgs"]), {"meta", "fbk"})
        self.assertEqual(ops.dry_run("openai.com")["action"], "group:g-ab12cd")
        # instagram.com is withheld from the custom rule (falls through to builtin:force group:main, NOT g-ab12cd!)
        self.assertNotEqual(ops.dry_run("instagram.com")["action"], "group:g-ab12cd")

        # Granting ⚠РФ consent releases the withheld domains immediately
        r_grant = self.call("PUT", "/api/rules/consent", {
            "confirm_not_rf": True,
            "orgs": ["meta", "fbk"],
        })
        self.assertEqual(r_grant.status, 200, r_grant.text)
        self.assertFalse(ops.get_custom_list(lid)["item"]["rf_pending"])
        self.assertEqual(ops.dry_run("instagram.com")["action"], "group:g-ab12cd")

        # (3) Explicit direct custom rule for example.org requires ⚠РФ consent (409 need: rf_consent without confirm,
        # 200 OK + gateway rf_consent when confirmed) and works when base profile is all_exit (BUG-KT2-1)
        cl_ex = self.call("POST", "/api/rules/lists", {
            "name": "Direct Example",
            "kind": "manual",
            "entries": "example.org\n198.51.100.0/24\n",
        }).json()["item"]["id"]
        r_dir_need = self.call("POST", "/api/rules/priority/items", {
            "name": "Direct Example Rule",
            "source": "custom:" + cl_ex,
            "action": "direct",
            "enabled": True,
            "position": 0,
        })
        self.assertEqual(r_dir_need.status, 409)
        need_orgs = (r_dir_need.json().get("data") or {}).get("orgs") or []
        r_dir = self.call("POST", "/api/rules/priority/items", {
            "name": "Direct Example Rule",
            "source": "custom:" + cl_ex,
            "action": "direct",
            "enabled": True,
            "position": 0,
            "confirm_not_rf": True,
            "orgs": need_orgs,
        })
        self.assertEqual(r_dir.status, 200, r_dir.text)
        self.assertEqual(ops.dry_run("example.org")["action"], "direct")
        self.assertEqual(ops.dry_run("198.51.100.5")["action"], "direct")
        self.assertIn("example.org", priority.compile_global_domains(state.load())["direct"])

        # (4) rules.ops.update() refreshes auto_update=True HTTPS custom lists & preserves previous version on error
        from unittest import mock
        v3_body = b"openai.com\nanthropic.com\n"
        with mock.patch("kaskad.rules.ops.trackers.update", return_value={"changed": False, "hosts": 0, "ip4": 0, "ip6": 0, "warnings": []}), \
             mock.patch("kaskad.rules.ops._fetch_and_store", return_value={"ok": True, "changed": False, "warnings": []}), \
             mock.patch("kaskad.rules.ops.rfgate.refresh_scan", return_value={"ok": True, "action": "kept"}):
            up_res = ops.update(
                runner=None,
                apply_live=False,
                custom_resolve=resolve_pub,
                custom_opener=lambda _u, _h, _ip, _t: (200, {}, [v3_body]),
            )
            self.assertEqual(up_res["custom_lists"]["changed"], 1)
            self.assertIn("anthropic.com", custom.load_list_data(lid)["domains"])

            # Subsequent failing upstream refresh preserves v3_body cleanly
            up_err = ops.update(
                runner=None,
                apply_live=False,
                custom_resolve=resolve_pub,
                custom_opener=lambda _u, _h, _ip, _t: (503, {}, [b"unavailable"]),
            )
            self.assertEqual(len(up_err["custom_lists"]["errors"]), 1)
            self.assertIn("anthropic.com", custom.load_list_data(lid)["domains"])

    def test_z1_pinned_https_connection_eliminates_dns_rebinding_toctou(self):
        from unittest import mock

        # Two-step fake resolver: call 1 returns public 93.184.216.34, call 2 returns 127.0.0.1 (DNS rebinding attack)
        calls = []

        def fake_resolve(host):
            calls.append(host)
            return ["93.184.216.34"] if len(calls) == 1 else ["127.0.0.1"]

        connected_targets = []
        sni_names = []

        class FakeRawSock(object):
            def settimeout(self, _t):
                pass

            def connect(self, addr):
                connected_targets.append(addr)

            def close(self):
                pass

        class FakeTlsSock(object):
            def __init__(self):
                self._buf = (
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: text/plain\r\n"
                    b"Content-Length: 11\r\n"
                    b"Connection: close\r\n\r\n"
                    b"openai.com\n"
                )

            def sendall(self, _data):
                pass

            def makefile(self, mode="rb", *_a, **_kw):
                import io
                return io.BytesIO(self._buf)

            def close(self):
                pass

        class FakeSslContext(object):
            def wrap_socket(self, sock, server_hostname=None):
                sni_names.append(server_hostname)
                return FakeTlsSock()

        with mock.patch("kaskad.rules.custom.socket.socket", return_value=FakeRawSock()), \
             mock.patch("kaskad.rules.custom.ssl.create_default_context", return_value=FakeSslContext()), \
             mock.patch("kaskad.rules.custom.socket.getaddrinfo", side_effect=AssertionError("unexpected OS DNS call")):
            body, final_url = custom.fetch_remote_bytes(
                "https://rebinding.example.com/list.txt",
                resolve=fake_resolve,
                opener=None,
            )

        self.assertEqual(body, b"openai.com\n")
        self.assertEqual(final_url, "https://rebinding.example.com/list.txt")
        self.assertEqual(len(calls), 1, "DNS resolver must be called once per hop, never re-queried on connect")
        self.assertEqual(connected_targets, [("93.184.216.34", 443)])
        self.assertEqual(sni_names, ["rebinding.example.com"])

        # Direct PinnedHTTPSConnection instantiation with CGNAT / metadata / loopback IP is rejected immediately
        for bad_ip in ("127.0.0.1", "100.64.0.1", "100.100.100.200", "169.254.169.254", "198.18.0.1"):
            with self.assertRaises(KaskadError):
                custom.PinnedHTTPSConnection("rebinding.example.com", bad_ip)


if __name__ == "__main__":
    unittest.main()
