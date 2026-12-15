"""Tests for [q05] in-place forward edit/comment and [q06] IPv6 port forward support:
state.py, forwards.py, nft.py, and panel/forwards_api.py."""

import ipaddress
import json
import os
import re
from unittest import mock

from kaskad import cli_net, compat, forwards, netcheck, nft, state
from kaskad.errors import ERROR, USAGE, ConflictError, KaskadError, StateError, UnsupportedError
from kaskad.gw import collect as gw_collect, net as gw_net, v6sys
from kaskad.i18n import use_lang
from kaskad.panel import api as panel_api
from kaskad.panel import forwards_api, routes
from kaskad.sysrun import FakeRunner
from tests.helpers import RootCase


_R_DNAT46 = re.compile(
    r'^(tcp|udp) dport (\d+) ct mark set ct mark or 0x4b000000 '
    r'dnat to (?:\[([0-9a-fA-F:]+)\]|(\d+\.\d+\.\d+\.\d+)):(\d+) comment "([^"]*)"$'
)
_R_COUNT = re.compile(
    r'^meta l4proto (tcp|udp) ct original proto-dst (\d+) ct status dnat '
    r'ct mark set ct mark or 0x4b000000 counter name "(\w+)" return$'
)


class DualStackNft(object):
    """Minimal stateful dual-stack (ip kaskad + ip6 kaskad_fwd6) nft emulator for q05/q06 tests."""

    def __init__(self):
        self.tables = {}
        self.fail_check = None
        self.fail_apply = None
        self.scripts = []

    def _tbl(self, fam, name, create=False):
        key = (fam, name)
        if key not in self.tables and create:
            self.tables[key] = {"chains": {}, "counters": {}}
        return self.tables.get(key)

    def run_nft(self, argv, stdin=""):
        args = argv[1:]
        if args[:3] == ["-j", "list", "table"] and len(args) == 5:
            fam, name = args[3], args[4]
            tbl = self._tbl(fam, name)
            if tbl is None:
                return 1, "", "Error: Could not process rule: No such file or directory\n"
            return 0, json.dumps(self._to_json(fam, name, tbl)), ""
        if args == ["-c", "-f", "-"]:
            if self.fail_check:
                return 1, "", self.fail_check
            try:
                self._exec(stdin, commit=False)
            except ValueError as e:
                return 1, "", "Error: %s\n" % e
            return 0, "", ""
        if args == ["-f", "-"]:
            if self.fail_apply:
                return 1, "", self.fail_apply
            try:
                self._exec(stdin, commit=True)
            except ValueError as e:
                return 1, "", "Error: %s\n" % e
            self.scripts.append(stdin)
            return 0, "", ""
        if args[:2] == ["delete", "table"] and len(args) == 4:
            key = (args[2], args[3])
            if key not in self.tables:
                return 1, "", "Error: Could not process rule: No such file or directory\n"
            del self.tables[key]
            return 0, "", ""
        return 1, "", "unexpected nft args: %r\n" % (args,)

    def _exec(self, script, commit):
        snap = json.loads(json.dumps({
            "%s:%s" % k: v for k, v in self.tables.items()
        }))
        tables = {tuple(k.split(":", 1)): v for k, v in snap.items()}
        for raw in (script or "").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^add table (ip|ip6) (\w+)$", line)
            if m:
                tables.setdefault((m.group(1), m.group(2)), {"chains": {}, "counters": {}})
                continue
            m = re.match(r"^delete table (ip|ip6) (\w+)$", line)
            if m:
                tables.pop((m.group(1), m.group(2)), None)
                continue
            m = re.match(r"^add chain (ip|ip6) (\w+) (\w+)(?:\s*\{.*\})?$", line)
            if m:
                tbl = tables.get((m.group(1), m.group(2)))
                if tbl is None:
                    raise ValueError("missing table")
                tbl["chains"].setdefault(m.group(3), [])
                continue
            m = re.match(r"^flush chain (ip|ip6) (\w+) (\w+)$", line)
            if m:
                tbl = tables.get((m.group(1), m.group(2)))
                if tbl is None or m.group(3) not in tbl["chains"]:
                    raise ValueError("missing chain %s" % m.group(3))
                tbl["chains"][m.group(3)] = []
                continue
            m = re.match(r"^delete chain (ip|ip6) (\w+) (\w+)$", line)
            if m:
                tbl = tables.get((m.group(1), m.group(2)))
                if tbl is None or m.group(3) not in tbl["chains"]:
                    raise ValueError("missing chain %s" % m.group(3))
                if tbl["chains"][m.group(3)]:
                    raise ValueError("chain busy %s" % m.group(3))
                del tbl["chains"][m.group(3)]
                continue
            m = re.match(r"^add counter (ip|ip6) (\w+) (\w+)$", line)
            if m:
                tbl = tables.get((m.group(1), m.group(2)))
                if tbl is None:
                    raise ValueError("missing table")
                tbl["counters"].setdefault(m.group(3), {"packets": 0, "bytes": 0})
                continue
            m = re.match(r"^delete counter (ip|ip6) (\w+) (\w+)$", line)
            if m:
                tbl = tables.get((m.group(1), m.group(2)))
                if tbl is None or m.group(3) not in tbl["counters"]:
                    raise ValueError("missing counter %s" % m.group(3))
                del tbl["counters"][m.group(3)]
                continue
            m = re.match(r"^add rule (ip|ip6) (\w+) (\w+) (.+)$", line)
            if m:
                fam, tname, ch, body = m.group(1), m.group(2), m.group(3), m.group(4)
                tbl = tables.get((fam, tname))
                if tbl is None or ch not in tbl["chains"]:
                    raise ValueError("missing chain %s" % ch)
                if ch == "fwd_dnat":
                    dm = _R_DNAT46.match(body)
                    if not dm:
                        raise ValueError("bad dnat rule: %s" % body)
                    if fam == "ip6" and not dm.group(3):
                        raise ValueError("ip6 dnat must use bracketed IPv6: %s" % body)
                    if fam == "ip" and not dm.group(4):
                        raise ValueError("ip4 dnat must use IPv4: %s" % body)
                tbl["chains"][ch].append(body)
                continue
            raise ValueError("unsupported nft line: %s" % line)
        if commit:
            self.tables = tables

    def _to_json(self, fam, name, tbl):
        items = [{"table": {"family": fam, "name": name}}]
        for cn, vals in tbl["counters"].items():
            items.append({"counter": {"family": fam, "table": name, "name": cn,
                                      "packets": vals["packets"], "bytes": vals["bytes"]}})
        for ch, rules in tbl["chains"].items():
            items.append({"chain": {"family": fam, "table": name, "name": ch}})
            for idx, body in enumerate(rules, 1):
                if ch == "fwd_pre" and "jump fwd_dnat" in body:
                    items.append({"rule": {"family": fam, "table": name, "chain": ch, "handle": idx,
                                           "expr": [{"jump": {"target": "fwd_dnat"}}]}})
                elif ch == "fwd_dnat":
                    dm = _R_DNAT46.match(body)
                    addr = dm.group(3) or dm.group(4)
                    items.append({"rule": {
                        "family": fam, "table": name, "chain": ch, "handle": idx,
                        "comment": dm.group(6),
                        "expr": [
                            {"match": {"op": "==", "left": {"payload": {"protocol": dm.group(1), "field": "dport"}},
                                       "right": int(dm.group(2))}},
                            {"dnat": {"addr": addr, "port": int(dm.group(5))}},
                        ],
                    }})
                elif ch == "fwd_count":
                    cm = _R_COUNT.match(body)
                    items.append({"rule": {"family": fam, "table": name, "chain": ch, "handle": idx,
                                           "expr": [{"counter": cm.group(3)}]}})
                elif ch == "fwd_post" and "masquerade" in body:
                    items.append({"rule": {"family": fam, "table": name, "chain": ch, "handle": idx,
                                           "expr": [{"masquerade": None}]}})
                else:
                    items.append({"rule": {"family": fam, "table": name, "chain": ch, "handle": idx, "expr": []}})
        return {"nftables": items}


def make_runner():
    fake = DualStackNft()
    runner = FakeRunner(binaries=("nft", "sysctl"))
    runner.on(["nft"], lambda argv, stdin: fake.run_nft(argv, stdin))
    runner.on(["sysctl"], lambda argv, stdin: (0, "1\n", "") if "-n" in argv else (0, "", ""))
    runner.on(["ss"], lambda argv, stdin: (0, "", ""))
    return runner, fake


def init_nft_state(fwds=None):
    st = state.empty()
    st["engine"] = "nft"
    if fwds:
        st["forwards"] = [state.normalize_forward(f, stamp=True) for f in fwds]
    state.save(st)
    return st


class StateIpv6ForwardsTest(RootCase):
    def test_ipv4_records_stay_byte_identical_without_family_key(self):
        rec = state.normalize_forward({
            "proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443, "name": "Vienna",
        }, stamp=False)
        self.assertEqual(set(rec.keys()), {"proto", "port", "to", "to_port", "name", "origin", "added"})
        self.assertNotIn("family", rec)
        self.assertEqual(state.forward_family(rec), 4)
        # Explicit family=4 also omits redundant family key for backward compatibility
        rec4 = state.normalize_forward({
            "proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443, "family": 4,
        }, stamp=False)
        self.assertNotIn("family", rec4)
        self.assertEqual(state.forward_family(rec4), 4)

    def test_valid_ipv6_gua_and_ula_accepted_and_canonicalized(self):
        for raw, expect in (
            ("2001:0db8:0000:0000::0001", "2001:db8::1"),
            ("[2001:db8::2]", "2001:db8::2"),
            ("2606:4700:4700::1111", "2606:4700:4700::1111"),
            ("fd12:3456:789a::1", "fd12:3456:789a::1"),
            ("fc00::42", "fc00::42"),
        ):
            self.assertEqual(state.parse_target_ip(raw), expect, raw)
            rec = state.normalize_forward({"proto": "tcp", "port": 8443, "to": raw, "to_port": 443})
            self.assertEqual(rec["to"], expect)
            self.assertEqual(rec["family"], 6)
            self.assertEqual(state.forward_family(rec), 6)

    def test_blocked_ipv6_prefixes_and_malformed_rejected(self):
        blocked = (
            "::1", "::", "[::1]", "fe80::1", "fe80::1%eth0", "2001:db8::1%eth0",
            "ff02::1", "ff0e::1", "64:ff9b::192.0.2.1", "64:ff9b:1::1",
            "::ffff:192.0.2.1", "::ffff:0:192.0.2.1", "100::1", "fec0::1",
            "[2001:db8::1", "2001:db8::1]", "[[2001:db8::1]]", "[203.0.113.5]",
        )
        for bad in blocked:
            with self.assertRaises(StateError, msg=bad):
                state.parse_target_ip(bad)

    def test_family_mismatch_and_invalid_family_rejected(self):
        with self.assertRaises(StateError):
            state.normalize_forward({"proto": "tcp", "port": 443, "to": "2001:db8::1", "to_port": 443, "family": 4})
        with self.assertRaises(StateError):
            state.normalize_forward({"proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443, "family": 6})
        with self.assertRaises(StateError):
            state.normalize_forward({"proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443, "family": True})
        with self.assertRaises(StateError):
            state.normalize_forward({"proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443, "family": 5})

    def test_state_load_save_roundtrip_mixed_v4_v6(self):
        init_nft_state([
            {"proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443, "name": "V4"},
            {"proto": "udp", "port": 51820, "to": "2001:db8::10", "to_port": 51820, "name": "V6"},
        ])
        loaded = state.load()
        self.assertEqual(len(loaded["forwards"]), 2)
        f4, f6 = loaded["forwards"]
        self.assertNotIn("family", f4)
        self.assertEqual(f6["family"], 6)
        self.assertEqual(f6["to"], "2001:db8::10")


class NftIpv6ForwardsTest(RootCase):
    def test_render_full_and_update_separate_v4_and_v6_tables(self):
        st = state.empty()
        st["engine"] = "nft"
        st["forwards"] = [
            state.normalize_forward({"proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443}),
            state.normalize_forward({"proto": "tcp", "port": 8443, "to": "2001:db8::5", "to_port": 443}),
        ]
        full = nft.render_full(st)
        self.assertIn("table ip kaskad {", full)
        self.assertIn("dnat to 203.0.113.5:443", full)
        self.assertIn("table ip6 kaskad_fwd6 {", full)
        self.assertIn("dnat to [2001:db8::5]:443", full)
        self.assertEqual(full.count("delete table ip6 kaskad_fwd6"), 1)

        upd = nft.render_update(st, None)
        self.assertIn("add rule ip kaskad fwd_dnat tcp dport 443", upd)
        self.assertIn("add table ip6 kaskad_fwd6", upd)
        self.assertIn("add rule ip6 kaskad_fwd6 fwd_dnat tcp dport 8443", upd)
        self.assertIn("dnat to [2001:db8::5]:443", upd)

    def test_render_full_does_not_leak_v4_counters_into_v6(self):
        st = state.empty()
        st["engine"] = "nft"
        st["forwards"] = [state.normalize_forward({"proto": "tcp", "port": 443, "to": "2001:db8::5", "to_port": 443})]
        full = nft.render_full(st, counters={"fwd_tcp_443": {"packets": 99, "bytes": 99}})
        v6_part = full[full.index("table ip6 kaskad_fwd6 {"):]
        self.assertIn("packets 0 bytes 0", v6_part)
        self.assertNotIn("packets 99 bytes 99", v6_part)

    def test_kaskad_fwd6_is_decoupled_from_gateway_kaskad6(self):
        # B4 + Z6: gateway teardown/apply_ip6 only touch table ip6 kaskad6, never ip6 kaskad_fwd6
        st = state.empty()
        st["engine"] = "nft"
        st["forwards"] = [state.normalize_forward({"proto": "tcp", "port": 8443, "to": "2001:db8::9", "to_port": 443})]
        teardown = gw_net.teardown_script(None)
        self.assertNotIn("kaskad_fwd6", teardown)
        runner, fake = make_runner()
        nft.apply(st, runner)
        self.assertIn(("ip6", "kaskad_fwd6"), fake.tables)
        # Running gw_net.apply_ip6(runner, st) emits only table ip6 kaskad6, leaving ip6 kaskad_fwd6 intact
        gw_scripts = []
        gw_runner = FakeRunner(binaries=("nft",))

        def capture_nft(argv, stdin=""):
            if argv[1:] == ["-f", "-"]:
                gw_scripts.append(stdin)
                return 0, "", ""
            return fake.run_nft(argv, stdin)

        gw_runner.on(["nft"], capture_nft)
        with mock.patch.object(gw_net, "ipv6_off", lambda: False):
            gw_net.apply_ip6(gw_runner, st)
        self.assertEqual(len(gw_scripts), 1)
        self.assertIn("table ip6 kaskad6", gw_scripts[0])
        self.assertNotIn("kaskad_fwd6", gw_scripts[0])
        self.assertIn(("ip6", "kaskad_fwd6"), fake.tables)
        self.assertEqual(nft.read_live6(runner)["forwards"], {("tcp", 8443): ("2001:db8::9", 443)})

    def test_removing_last_v6_forward_deletes_standalone_fwd6_table(self):
        live6 = {
            "chains": ["fwd_pre", "fwd_dnat", "fwd_count", "fwd_post"],
            "counters": {"fwd_tcp_8443": {"packets": 10, "bytes": 200}},
            "forwards": {("tcp", 8443): ("2001:db8::9", 443)},
        }
        lines = nft._update_lines6([], live6)
        self.assertEqual(lines, ["add table ip6 kaskad_fwd6", "delete table ip6 kaskad_fwd6"])

    def test_verify_detects_missing_v6_table_with_dedicated_message_and_wrong_target(self):
        st = state.empty()
        st["engine"] = "nft"
        st["forwards"] = [state.normalize_forward({"proto": "tcp", "port": 8443, "to": "2001:db8::1", "to_port": 443})]
        live4 = {"forwards": {}, "counters": {}, "has_jump": True, "has_masquerade": True, "anomalies": []}
        with use_lang("ru"):
            probs_ru = nft.verify(st, live4, live6=None)
            self.assertEqual(probs_ru, ["таблицы ip6 kaskad_fwd6 нет"])
        with use_lang("en"):
            probs_en = nft.verify(st, live4, live6=None)
            self.assertEqual(probs_en, ["table ip6 kaskad_fwd6 is missing"])
        bad6 = {"forwards": {("tcp", 8443): ("2001:db8::2", 443)}, "counters": {"fwd_tcp_8443": {"packets": 0, "bytes": 0}},
                "has_jump": True, "has_masquerade": True, "anomalies": []}
        probs = nft.verify(st, live4, live6=bad6)
        self.assertTrue(any("2001:db8::2" in p for p in probs), probs)

    def test_ensure_ip6_forward_sets_accept_ra_before_forwarding_via_v6sys(self):
        # B2: SLAAC/RA VPS with eth0 accept_ra=1 and proto ra default route
        writes = []
        vals = {"net.ipv6.conf.all.forwarding": "0", "net.ipv6.conf.eth0.accept_ra": "1"}
        runner = FakeRunner(binaries=("sysctl", "ip"))

        def run_sysctl(argv, stdin):
            if len(argv) >= 3 and argv[1] == "-n":
                return 0, vals.get(argv[2], "0") + "\n", ""
            if len(argv) >= 3 and argv[1] == "-w":
                k, _, v = argv[2].partition("=")
                writes.append((k, v))
                vals[k] = v
                return 0, "", ""
            return 1, "", "bad sysctl"

        def run_ip(argv, stdin):
            if argv[:4] == ["ip", "-6", "-o", "route"]:
                return 0, "default via fe80::1 dev eth0 proto ra metric 100 pref medium\n", ""
            if argv[:4] == ["ip", "-6", "-o", "addr"]:
                return 0, "2: eth0 inet6 2001:db8::10/64 scope global dynamic valid_lft 86000sec\n", ""
            return 0, "", ""

        runner.on(["sysctl"], run_sysctl)
        runner.on(["ip"], run_ip)
        changed, warn = nft.ensure_ip6_forward(runner)
        self.assertTrue(changed)
        self.assertEqual(warn, "")
        self.assertEqual(
            writes,
            [("net.ipv6.conf.eth0.accept_ra", "2"), ("net.ipv6.conf.all.forwarding", "1")],
        )
        self.assertTrue(os.path.exists(self.path(v6sys.SYSCTL_FILE)))
        self.assertFalse(os.path.exists(self.path("/etc/sysctl.d/91-kaskad-v6.conf")))
        sysctl_body = self.read(v6sys.SYSCTL_FILE)
        self.assertLess(
            sysctl_body.index("net.ipv6.conf.eth0.accept_ra = 2"),
            sysctl_body.index("net.ipv6.conf.all.forwarding = 1"),
        )


class ForwardsEditAndIpv6Test(RootCase):
    def setUp(self):
        super().setUp()
        self.runner, self.fake = make_runner()
        init_nft_state()

    def test_add_ipv6_describe_legacy_line_and_list_traffic(self):
        res = forwards.add_forward("tcp", 8443, "[2001:db8::1]", 443, name="IPv6 Exit", runner=self.runner)
        self.assertTrue(res["ok"])
        f = res["forward"]
        self.assertEqual(f["to"], "2001:db8::1")
        self.assertEqual(f["family"], 6)
        self.assertEqual(forwards.describe(f), "tcp: :8443 -> [2001:db8::1]:443")
        self.assertEqual(forwards.legacy_line(f), "tcp|8443|[2001:db8::1]:443")
        self.fake.tables[("ip6", "kaskad_fwd6")]["counters"]["fwd_tcp_8443"] = {"packets": 7, "bytes": 1400}
        rows = forwards.list_forwards(state.load(), self.runner, traffic=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["packets"], rows[0]["bytes"], rows[0]["live"]), (7, 1400, True))
        self.assertTrue(os.path.exists(self.path("/etc/kaskad/net/kaskad.nft")))
        self.assertIn("dnat to [2001:db8::1]:443", self.read("/etc/kaskad/net/kaskad.nft"))

    def test_edit_in_place_preserves_added_and_origin_and_logs(self):
        st = state.load()
        st["forwards"] = [state.normalize_forward({
            "proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443,
            "name": "Old", "origin": "pro", "added": "2026-01-15T10:20:30Z",
        }, stamp=False)]
        state.save(st)
        nft.apply(st, self.runner)

        res = forwards.edit(self.runner, "tcp", 443, to="203.0.113.9", to_port=8443, name="Updated")
        self.assertTrue(res["ok"])
        self.assertEqual(res["forward"]["origin"], "pro")
        self.assertEqual(res["forward"]["added"], "2026-01-15T10:20:30Z")
        self.assertEqual(res["forward"]["to"], "203.0.113.9")
        self.assertEqual(res["forward"]["to_port"], 8443)
        self.assertEqual(res["forward"]["name"], "Updated")
        self.assertEqual(res["changed"], ["to", "to_port", "name"])
        self.assertNotIn("family", res["forward"])
        log = self.read("/var/log/kaskad.log")
        self.assertIn("EDIT rule: tcp :443 -> 203.0.113.9:8443 (Updated)", log)

        # Clear name and switch IPv4 -> IPv6 atomically
        res2 = forwards.edit(self.runner, "tcp", 443, to="2001:db8::42", name="", family=6)
        self.assertEqual(res2["forward"]["family"], 6)
        self.assertEqual(res2["forward"]["name"], "")
        self.assertEqual(res2["forward"]["added"], "2026-01-15T10:20:30Z")
        self.assertEqual(res2["forward"]["origin"], "pro")
        self.assertIn("EDIT rule: tcp :443 -> [2001:db8::42]:8443", self.read("/var/log/kaskad.log"))
        # IPv4 table must no longer have tcp:443, IPv6 table must have it
        self.assertEqual(nft.read_live(self.runner)["forwards"], {})
        self.assertEqual(nft.read_live6(self.runner)["forwards"], {("tcp", 443): ("2001:db8::42", 8443)})

        # Switch back IPv6 -> IPv4: deletes standalone ip6 kaskad_fwd6 table
        res3 = forwards.edit(self.runner, "tcp", 443, to="198.51.100.7", to_port=443)
        self.assertNotIn("family", res3["forward"])
        self.assertEqual(nft.read_live(self.runner)["forwards"], {("tcp", 443): ("198.51.100.7", 443)})
        self.assertIsNone(nft.read_live6(self.runner))

    def test_edit_rollback_safe_on_nft_failure(self):
        forwards.add_forward("tcp", 443, "203.0.113.5", 443, name="Keep", runner=self.runner)
        before_text = self.read("/etc/kaskad/state.json")
        self.fake.fail_check = "Error: synthetic check failure\n"
        with self.assertRaises(KaskadError):
            forwards.edit(self.runner, "tcp", 443, to="203.0.113.99", name="Broken")
        self.assertEqual(self.read("/etc/kaskad/state.json"), before_text)

        self.fake.fail_check = None
        self.fake.fail_apply = "Error: synthetic apply failure\n"
        with self.assertRaises(KaskadError):
            forwards.edit(self.runner, "tcp", 443, to="2001:db8::99")
        self.assertEqual(self.read("/etc/kaskad/state.json"), before_text)

    def test_edit_error_paths(self):
        with self.assertRaises(KaskadError) as ctx:
            forwards.edit(self.runner, "tcp", 443)
        self.assertEqual(ctx.exception.code, USAGE)

        with self.assertRaises(KaskadError) as ctx:
            forwards.edit(self.runner, "tcp", 9999, to="203.0.113.5")
        self.assertEqual(ctx.exception.code, ERROR)
        self.assertTrue((ctx.exception.data or {}).get("gone"))

        st = state.load()
        st["engine"] = "legacy"
        state.save(st)
        with self.assertRaises(UnsupportedError):
            forwards.edit(self.runner, "tcp", 443, name="X")

    def test_add_ipv6_ensures_ip6tables_compat6_rule(self):
        # B4: adding an IPv6 forward calls compat.ensure6(runner)
        fake = DualStackNft()
        ip6_rules = []
        runner = FakeRunner(binaries=("nft", "sysctl", "iptables", "ip6tables"))
        runner.on(["nft"], lambda argv, stdin: fake.run_nft(argv, stdin))
        runner.on(["sysctl"], lambda argv, stdin: (0, "1\n", "") if "-n" in argv else (0, "", ""))
        runner.on(["ss"], lambda argv, stdin: (0, "", ""))
        runner.on(["iptables"], lambda argv, stdin: (0, "", ""))

        def run_ip6t(argv, stdin):
            if "-C" in argv:
                return (0, "", "") if ip6_rules else (1, "", "no rule")
            if "-I" in argv:
                ip6_rules.append(argv)
                return 0, "", ""
            return 0, "", ""

        runner.on(["ip6tables"], run_ip6t)
        res = forwards.add_forward("tcp", 443, "2001:db8::5", 443, runner=runner)
        self.assertTrue(res["ok"])
        self.assertEqual(len(ip6_rules), 1)
        self.assertIn("kaskad:compat", ip6_rules[0])

    def test_edit_duplicate_name_requires_allow_duplicate(self):
        # Z1: duplicate name on edit raises 409 confirm_duplicate unless allow_duplicate=True
        forwards.add_forward("tcp", 443, "203.0.113.5", 443, name="Alpha", runner=self.runner)
        forwards.add_forward("tcp", 8443, "203.0.113.6", 8443, name="Beta", runner=self.runner)
        with self.assertRaises(ConflictError) as ctx:
            forwards.edit(self.runner, "tcp", 8443, name="Alpha")
        self.assertEqual((ctx.exception.data or {}).get("need"), "confirm_duplicate")
        self.assertEqual((ctx.exception.data or {}).get("duplicates"), ["tcp:443"])

        res = forwards.edit(self.runner, "tcp", 8443, name="Alpha", allow_duplicate=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["forward"]["name"], "Alpha")


class NetcheckAndCollectIpv6Test(RootCase):
    def _dual_runner(self, has_ip6_compat=True):
        fake = DualStackNft()
        ip6_compat = {"present": has_ip6_compat, "inserts": 0}
        runner = FakeRunner(binaries=("nft", "sysctl", "iptables", "ip6tables"))
        runner.on(["nft"], lambda argv, stdin: fake.run_nft(argv, stdin))
        runner.on(["sysctl"], lambda argv, stdin: (0, "1\n", "") if "-n" in argv else (0, "", ""))
        runner.on(["ss"], lambda argv, stdin: (0, "", ""))
        runner.on(["iptables"], lambda argv, stdin: (0, "", ""))

        def run_ip6t(argv, stdin):
            if "-C" in argv:
                return (0, "", "") if ip6_compat["present"] else (1, "", "missing")
            if "-I" in argv:
                ip6_compat["present"] = True
                ip6_compat["inserts"] += 1
                return 0, "", ""
            return 0, "", ""

        runner.on(["ip6tables"], run_ip6t)
        return runner, fake, ip6_compat

    def test_netcheck_healthy_dual_stack_has_no_problems_and_no_apply(self):
        # B3: netcheck(repair=False) with 1 IPv6 forward passes with 0 problems and 0 nft -f - calls
        runner, fake, _ = self._dual_runner(has_ip6_compat=True)
        init_nft_state([{"proto": "tcp", "port": 8443, "to": "2001:db8::5", "to_port": 443}])
        nft.apply(state.load(), runner)
        before_scripts = len(fake.scripts)
        with mock.patch.object(netcheck, "command_problem", lambda: None):
            res = netcheck.check(runner, repair=False)
        self.assertEqual(res["problems"], [])
        self.assertEqual(len(fake.scripts), before_scripts)

    def test_netcheck_repair_restores_missing_ip6tables_compat_rule(self):
        # B4: netcheck(repair=True) restores missing ip6tables kaskad:compat rule
        runner, _, ip6_compat = self._dual_runner(has_ip6_compat=False)
        init_nft_state([{"proto": "tcp", "port": 8443, "to": "2001:db8::5", "to_port": 443}])
        nft.apply(state.load(), runner)
        with mock.patch.object(netcheck, "command_problem", lambda: None):
            res = netcheck.check(runner, repair=True)
        kinds = [p["kind"] for p in res["problems"]]
        self.assertIn("compat6_missing", kinds)
        self.assertTrue(ip6_compat["present"])
        self.assertEqual(ip6_compat["inserts"], 1)
        self.assertTrue(all(p["repaired"] for p in res["problems"]))

    def test_collect_merges_ipv6_forward_counters(self):
        # Z2: gw/collect.py merges table ip6 kaskad_fwd6 counters into out["counters"]
        runner, fake, _ = self._dual_runner(has_ip6_compat=True)
        st = init_nft_state([
            {"proto": "tcp", "port": 443, "to": "203.0.113.5", "to_port": 443},
            {"proto": "tcp", "port": 8443, "to": "2001:db8::5", "to_port": 443},
        ])
        nft.apply(st, runner)
        fake.tables[("ip", "kaskad")]["counters"]["fwd_tcp_443"] = {"packets": 11, "bytes": 2200}
        fake.tables[("ip6", "kaskad_fwd6")]["counters"]["fwd_tcp_8443"] = {"packets": 33, "bytes": 6600}
        live4 = nft.read_live(runner)
        live4["set_info"] = {gw_net.XPORTS: {"elem": []}}
        pr = {"pool": [], "probed": {}, "legs": {}, "node": {}, "counters": {}, "error": "skip_exits"}
        with mock.patch.object(gw_collect.peek, "read", lambda r, sets=(): live4), \
             mock.patch.object(gw_collect.net, "part_present", lambda lv: True), \
             mock.patch.object(gw_collect.net, "update_map", lambda *a, **kw: None), \
             mock.patch.object(gw_collect, "_mip_round", lambda *a, **kw: ""):
            res = gw_collect.exits_tick(st, runner, legs=False, probed=pr)
        self.assertEqual(res["counters"]["fwd_tcp_443"], {"packets": 11, "bytes": 2200})
        self.assertEqual(res["counters"]["fwd_tcp_8443"], {"packets": 33, "bytes": 6600})

    def test_cli_net_render_and_status_include_v6_table(self):
        # B3: cli_net status/render/dry-run/restore read live6 cleanly
        import argparse
        import io
        from contextlib import redirect_stdout
        from kaskad import units

        runner, fake, _ = self._dual_runner(has_ip6_compat=True)
        st = init_nft_state([{"proto": "tcp", "port": 8443, "to": "2001:db8::5", "to_port": 443}])
        nft.apply(st, runner)
        fake.tables[("ip6", "kaskad_fwd6")]["counters"]["fwd_tcp_8443"] = {"packets": 5, "bytes": 500}
        unit_stub = dict((u, {"enabled": False, "active": False}) for u in units.UNITS)

        with mock.patch.object(cli_net.sysrun, "default_runner", lambda: runner), \
             mock.patch.object(cli_net.nft, "probe_support", lambda r: {"supported": True, "nft": "1.0.9", "kernel": "6.8", "backend": "nf_tables", "os": {"pretty": "Ubuntu"}}), \
             mock.patch.object(cli_net.units, "status", lambda r: unit_stub):
            buf = io.StringIO()
            with redirect_stdout(buf):
                cli_net.cmd_status(argparse.Namespace(json=True))
            doc = json.loads(buf.getvalue())
            self.assertTrue(doc["table"]["in_sync"])
            self.assertEqual(doc["table"]["forwards"], 1)

            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                cli_net.cmd_render(argparse.Namespace(full=True, json=True))
            rdoc = json.loads(buf2.getvalue())
            self.assertIn("table ip6 kaskad_fwd6 {", rdoc["script"])
            self.assertIn("packets 5 bytes 500", rdoc["script"])


class PanelForwardsApiTest(RootCase):
    def setUp(self):
        super().setUp()
        self.runner, self.fake = make_runner()
        init_nft_state()
        forwards.add_forward("tcp", 443, "203.0.113.5", 443, name="Init", runner=self.runner)

    def _call(self, method, path, body):
        route, match = routes.find(method, path)
        self.assertIsNotNone(route, (method, path))
        req = routes.Request(method, path, body=json.dumps(body).encode("utf-8"), match=match,
                             session={"user": "admin"})
        with mock.patch.object(panel_api, "runner", lambda: self.runner):
            return route, route.handler(req)

    def test_put_route_registered_with_admin_auth_and_csrf(self):
        route, _ = routes.find("PUT", "/api/forwards/tcp/443")
        self.assertIsNotNone(route)
        self.assertIs(route.handler, forwards_api.forwards_edit)
        self.assertEqual(route.auth, "admin")
        self.assertTrue(route.csrf)

    def test_put_edit_ipv4_ipv6_comment_and_errors(self):
        _, resp = self._call("PUT", "/api/forwards/tcp/443", {
            "to": "2001:db8::77", "to_port": 8443, "name": "V6 Node", "family": 6,
        })
        self.assertEqual(resp.status, 200)
        doc = json.loads(resp.body.decode("utf-8"))
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["forward"]["to"], "2001:db8::77")
        self.assertEqual(doc["forward"]["family"], 6)
        self.assertEqual(doc["forward"]["name"], "V6 Node")

        # Clear comment via empty string
        _, resp2 = self._call("PUT", "/api/forwards/tcp/443", {"name": ""})
        self.assertEqual(json.loads(resp2.body.decode("utf-8"))["forward"]["name"], "")

        # Missing forward -> 404 gone
        with self.assertRaises(routes.HttpError) as ctx:
            self._call("PUT", "/api/forwards/udp/9999", {"to": "203.0.113.5"})
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(ctx.exception.code, "gone")

        # Unknown field / bad family / bool port / blocked IPv6 -> 400
        for bad in (
            {"extra": 1},
            {"family": 5},
            {"family": True},
            {"to_port": True},
            {"to_port": 70000},
            {"to_port": "443\n"},
            {"allow_duplicate": "yes"},
            {"to": "::1"},
            {"to": "fe80::1"},
            {"to": "64:ff9b::192.0.2.1"},
            {},
        ):
            with self.assertRaises(routes.HttpError, msg=bad) as ctx:
                self._call("PUT", "/api/forwards/tcp/443", bad)
            self.assertEqual(ctx.exception.status, 400, bad)

        # Z1: duplicate name via API returns 409 confirm_duplicate unless allow_duplicate: True
        forwards.add_forward("tcp", 8443, "203.0.113.6", 8443, name="DupTarget", runner=self.runner)
        with self.assertRaises(routes.HttpError) as ctx:
            self._call("PUT", "/api/forwards/tcp/443", {"name": "DupTarget"})
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual((ctx.exception.data or {}).get("need"), "confirm_duplicate")
        _, resp_ok = self._call("PUT", "/api/forwards/tcp/443", {"name": "DupTarget", "allow_duplicate": True})
        self.assertEqual(resp_ok.status, 200)
        self.assertEqual(json.loads(resp_ok.body.decode("utf-8"))["forward"]["name"], "DupTarget")

    def test_post_never_overwrites_a_forward_even_when_forcing_a_listener(self):
        _, created = self._call("POST", "/api/forwards", {
            "proto": "tcp", "port": 28080, "to": "2001:db8::99", "to_port": 80, "name": "Keep",
        })
        original = json.loads(created.body)["forward"]
        before = list(self.fake.scripts)
        for force in (False, True):
            for target in ("203.0.113.5", "2001:db8::100"):
                with self.assertRaises(routes.HttpError) as exc:
                    self._call("POST", "/api/forwards", {
                        "proto": "tcp", "port": 28080, "to": target, "to_port": 81, "force": force,
                    })
                self.assertEqual(exc.exception.status, 409)
                self.assertEqual(exc.exception.data["exists"], original)
                self.assertEqual(state.find_forward(state.load(), "tcp", 28080), original)
                self.assertEqual(self.fake.scripts, before)
        self.assertEqual(nft.read_live6(self.runner)["forwards"], {("tcp", 28080): ("2001:db8::99", 80)})
        _, other = self._call("POST", "/api/forwards", {
            "proto": "udp", "port": 28080, "to": "203.0.113.6", "to_port": 82,
        })
        self.assertEqual(other.status, 200)
        _, edited = self._call("PUT", "/api/forwards/tcp/28080", {"to": "203.0.113.5", "to_port": 81})
        doc = json.loads(edited.body)
        self.assertEqual(doc["previous"], original)
        self.assertEqual(doc["forward"]["name"], "Keep")
        self.assertEqual(nft.read_live(self.runner)["forwards"][("tcp", 28080)], ("203.0.113.5", 81))
        self.assertIsNone(nft.read_live6(self.runner))

    def test_put_stale_confirmation_cannot_overwrite_another_admin(self):
        path = "/api/forwards/tcp/28080"
        original = {"to": "2001:db8::99", "to_port": 80, "name": "Keep"}
        self._call("POST", "/api/forwards", dict(original, proto="tcp", port=28080))
        _, edited = self._call("PUT", path, {"to": "203.0.113.5", "expected": original})
        current = json.loads(edited.body)["forward"]
        before = list(self.fake.scripts)
        for expected, status in ((None, 400), ({}, 400), (dict(original, name=None), 400),
                                 (original, 409), (dict(original, to="203.0.113.5", name="Old"), 409)):
            with self.assertRaises(routes.HttpError) as exc:
                self._call("PUT", path, {"expected": expected, "to_port": 81, "force": True})
            self.assertEqual(exc.exception.status, status)
            if status == 409:
                self.assertTrue(exc.exception.data["stale"])
            self.assertEqual(state.find_forward(state.load(), "tcp", 28080), current)
            self.assertEqual(self.fake.scripts, before)
        _, saved = self._call("PUT", path, {"expected": dict(original, to="203.0.113.5"), "to_port": 81})
        self.assertEqual(json.loads(saved.body)["forward"]["to_port"], 81)

    def test_post_forwards_accepts_ipv6_seamlessly(self):
        _, resp = self._call("POST", "/api/forwards", {
            "proto": "udp", "port": "51820", "to": "fd00::12", "to_port": "51820", "name": "AWG6",
        })
        self.assertEqual(resp.status, 200)
        doc = json.loads(resp.body.decode("utf-8"))
        self.assertEqual(doc["forward"]["to"], "fd00::12")
        self.assertEqual(doc["forward"]["family"], 6)


class Kt1B1V6ForwardsPersistenceTest(RootCase):
    """KT1-B1 regression: standalone IPv6 port forwards (with V6T off) survive v6route.check(), netcheck,
    ensure_routing(), gw disable / release_networkd(), V6T toggle-off, and clean up v6sys + compat6 on last delete."""

    def setUp(self):
        super().setUp()
        from tests.fakes_nft import FakeIptables, FakeSysctl
        from tests.gw.v6route_case import ADDR_DYN, FakeIp6, RA_ROUTE
        from tests.fakes_gw import FakeIp
        from kaskad import paths

        self.nft_emu = DualStackNft()
        self.ip4 = FakeIp()
        self.ip6 = FakeIp6(self.ip4)
        self.ip6.routes["main"] = [RA_ROUTE]
        self.ip6.addrs = {"eth0": [ADDR_DYN]}
        self.ipt4 = FakeIptables()
        self.ipt6 = FakeIptables()
        self.sysctl = FakeSysctl()
        self.sysctl.values.update({
            "net.ipv4.ip_forward": "1",
            "net.ipv6.conf.all.forwarding": "0",
            "net.ipv6.conf.eth0.accept_ra": "1",
        })

        def run_sysctl(argv, inp):
            res = self.sysctl(argv, inp)
            if argv[1:2] == ["-w"] and argv[2] == "net.ipv6.conf.all.forwarding=1" and res[0] == 0:
                self.ip6.purge_ra(lambda dev: self.sysctl.values.get("net.ipv6.conf.%s.accept_ra" % dev))
            return res

        self.runner = FakeRunner(binaries=("nft", "iptables", "ip6tables", "sysctl", "ip", "systemctl", "ss", "uname"))
        self.runner.on(["nft"], self.nft_emu.run_nft)
        self.runner.on(["iptables"], self.ipt4)
        self.runner.on(["ip6tables"], self.ipt6)
        self.runner.on(["sysctl"], run_sysctl)
        self.runner.on(["ip", "-6"], self.ip6)
        self.runner.on(["ip"], self.ip4)
        self.runner.on(["systemctl"], (0, "", ""))

        os.makedirs(paths.P("/sys/class/net/eth0"), exist_ok=True)
        with open(paths.P("/sys/class/net/eth0/ifindex"), "w") as f:
            f.write("2\n")
        self.write("/opt/kaskad/bin/gokaskad", '#!/bin/bash\n# Kaskad PRO 3\nKASKAD_VERSION="3.3.7.28"\nmain() { :; }\ncase "$1" in *) main ;; esac\n', 0o755)
        self.write("/usr/local/bin/gokaskad", '#!/bin/bash\n# Kaskad PRO 3\nKASKAD_VERSION="3.3.7.28"\nmain() { :; }\ncase "$1" in *) main ;; esac\n', 0o755)

        st = state.empty()
        st["engine"] = "nft"
        state.save(st)

    def test_explicit_add_replacement_restores_ipv6_only_after_last_forward(self):
        for proto in ("tcp", "udp"):
            forwards.add_forward(proto, 28080, "2001:db8::99", 80, runner=self.runner)
        for proto, keep in (("tcp", True), ("udp", False)):
            changed = forwards.add_forward(proto, 28080, "203.0.113.5", 81, runner=self.runner)
            self.assertEqual(changed["replaced"]["family"], 6)
            self.assertEqual(v6sys.recorded(), keep)
            self.assertEqual(compat.present6(self.runner), keep)
            self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1" if keep else "0")
            self.assertEqual(self.sysctl.values["net.ipv6.conf.eth0.accept_ra"], "2" if keep else "1")
            problems = netcheck.check(self.runner, repair=False)["problems"]
            self.assertNotIn("gw_ip6_left", [p["kind"] for p in problems])

    def test_v6_forwards_preserved_across_v6route_check_netcheck_and_release_networkd_and_cleaned_on_delete(self):
        from kaskad.gw import v6net, v6route
        from tests.gw.v6route_case import RA_ROUTE

        # Add standalone IPv6 port forward while V6T (v6net.on(st)) is False
        forwards.add_forward("tcp", 28080, "2001:db8::99", 28080, name="KT1-V6", runner=self.runner)
        st = state.load()
        self.assertFalse(v6net.on(st))
        self.assertTrue(nft.has_v6_forwards(st))
        self.assertTrue(v6sys.recorded())
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1")
        self.assertEqual(self.sysctl.values["net.ipv6.conf.eth0.accept_ra"], "2")
        self.assertIn(RA_ROUTE, self.ip6.routes["main"])
        self.assertTrue(compat.present6(self.runner))

        # (a) v6route.check + netcheck (repair=False and repair=True) + ensure have 0 gw_ip6_left problems
        for repair in (False, True):
            self.assertEqual(v6route.check(st, self.runner, repair=repair), [])
            res = netcheck.check(self.runner, repair=repair)
            gw_ip6_probs = [p for p in res["problems"] if p["kind"].startswith("gw_ip6_")]
            self.assertEqual(gw_ip6_probs, [], res)
            self.assertTrue(v6sys.recorded())
            self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1")
            self.assertEqual(self.sysctl.values["net.ipv6.conf.eth0.accept_ra"], "2")
            self.assertTrue(compat.present6(self.runner))

        self.assertEqual(v6route.ensure(self.runner, st), [])
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1")
        self.assertTrue(compat.present6(self.runner))

        # (b) netcheck repairs net.ipv6.conf.all.forwarding=0 back to 1 when IPv6 forward exists
        self.sysctl.values["net.ipv6.conf.all.forwarding"] = "0"
        rep_report = netcheck.check(self.runner, repair=False)
        self.assertIn("ip6_forward", [p["kind"] for p in rep_report["problems"]])
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "0")
        rep_fix = netcheck.check(self.runner, repair=True)
        ip6_probs = [p for p in rep_fix["problems"] if p["kind"] == "ip6_forward"]
        self.assertEqual(len(ip6_probs), 1)
        self.assertTrue(ip6_probs[0]["repaired"])
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1")

        # (c) gw/net.remove_routing() and release_networkd() preserve v6sys and compat6 while IPv6 forward exists
        gw_net.remove_routing(self.runner)
        gw_net.release_networkd(self.runner)
        self.assertTrue(v6sys.recorded())
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1")
        self.assertEqual(self.sysctl.values["net.ipv6.conf.eth0.accept_ra"], "2")
        self.assertTrue(compat.present6(self.runner))

        # Simulate V6T previously having recorded a prefix + rules + compat-in6, then turned off while forward stays
        v6sys.record(self.runner, "fd12:3456:789a::/48")
        compat.ensure_in6(self.runner)
        self.runner.run(["ip", "-6", "rule", "add", "pref", "4001", "to", "fd12:3456:789a::/48", "lookup", "main"])
        chk = v6route.check(state.load(), self.runner, repair=True)
        self.assertEqual([(p["kind"], p["repaired"]) for p in chk], [("gw_ip6_left", True)])
        # V6T rule & compat-in6 removed, while v6sys forwarding=1 + accept_ra=2 + compat6 stay intact!
        self.assertFalse(compat.present_in6(self.runner))
        self.assertEqual([r for r in self.ip6.rules if r[0] == 4001], [])
        self.assertEqual(v6sys.load()["prefixes"], [])
        self.assertTrue(v6sys.recorded())
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "1")
        self.assertTrue(compat.present6(self.runner))
        # Next minute watchdog sees 0 gw_ip6_left problems
        self.assertEqual(v6route.check(state.load(), self.runner, repair=True), [])

        # Deleting the LAST IPv6 forward cleanly restores v6sys (forwarding=0, accept_ra=1) and removes compat6!
        forwards.delete_forward("tcp", 28080, runner=self.runner)
        self.assertFalse(nft.has_v6_forwards(state.load()))
        self.assertFalse(v6sys.recorded())
        self.assertEqual(self.sysctl.values["net.ipv6.conf.all.forwarding"], "0")
        self.assertEqual(self.sysctl.values["net.ipv6.conf.eth0.accept_ra"], "1")
        self.assertFalse(compat.present6(self.runner))


if __name__ == "__main__":
    unittest.main()
