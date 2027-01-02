"""3.3.7.17 TrustTunnel, the joint (SPEC-TT §8 «стык», §9.2 С-1…С-9; R-3317-TT-C3 §4): the lines the steps of the
inbound (dev-17tv) and of the exit and 443 (dev-17tx) left to the files of other steps, together:
* С-6 — a key tt:// of the pool is an xray exit through its sidecar (``exit_tt.outbound``, the mark of an xray exit),
  ``tt_eps`` for «IP выхода»; beyond MAX_TT_EXITS — ``tt_slots``; ``tt-down`` — no exit, no sidecar, no rule of nft
  (``pool``, ``ensure_legs`` and a round of the collector);
* С-2 — «IP выхода» of a TrustTunnel exit: SNAT of its connections to the addresses of the key, never ``sendThrough``;
* С-4 — ``gw purge`` takes TrustTunnel away (``tt.down(purge=True)``): the sidecars, the timer, the hook, the users;
  «Настройки протокола» of TrustTunnel: HTTP/3 and «на 443» (409 without the shared 443, the marks ``link``, the map
  of the router re-read);
* R-3317-TT-C3 §4 п. 4а — the shared 443 switched off: the tick «на 443» goes, the devices of TrustTunnel get ``link``;
* the consistency of the constants both sides keep (exits ↔ exit_tt ↔ mip)."""

import json
import os
import unittest
from unittest import mock

from kaskad import paths, state, util
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import exit_tt, exits, exitsubs, mip, ops, reissue, sni443, ttbin, ttnet
from kaskad.gw.inbounds import tt as ttm
from tests.gw.test_tt_inbound import TtCase
from tests.gw.test_tt_x2 import FakeSystemd
from tests.fakes_gw import install_parser
from tests.helpers import RootCase
from tests.test_334_xray import parser
from tests.test_tt_x1 import VLESS, link_of
from tests.gwcase import GwCase
from tests.gw.test_s1_ru_pool_ops import HOME, RuCase
from tests.test_mip_s34 import B_IP, Node
from tests.test_tt_join_rollback import RECORD as TT_RECORD
from kaskad.gw import give, model

DEV = "d-00000001"


def write_pool(lines, ru=()):
    for path, got in ((paths.egress_up(), lines), (paths.egress_up_ru(), ru)):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(l + "\n" for l in got))


class ConstantsTest(unittest.TestCase):
    def test_both_sides_keep_one_value(self):
        self.assertEqual(exits.TT_PROTO, exit_tt.PROTO)
        self.assertEqual(mip.TT_PROTO, exits.TT_PROTO)
        self.assertEqual(set(exits.TT_CODES), set(exit_tt.CODES))
        self.assertGreaterEqual(exits.PARSER_MIN, 29)


# ── С-6: the pool ───────────────────────────────────────────────────────────

class PoolTest(RootCase):
    def setUp(self):
        super().setUp()
        self.p = parser()

    def tt(self, pool):
        return [e for e in pool if exit_tt.is_tt_line(e.get("line"))]

    def test_a_key_tt_is_an_xray_exit_through_its_sidecar(self):
        line = link_of("own_domain_le")
        write_pool([VLESS, line])
        e = self.tt(exits.pool(parser=self.p))[0]
        self.assertNotIn("problem", e)
        self.assertEqual((e["kind"], e["proto"], e["index"]), (exits.XRAY, exit_tt.PROTO, 2))
        self.assertEqual(e["mark"], exits.VLESS_MARK_BASE + 2)                 # the route mark of an xray exit
        ob = e["outbound"]
        self.assertEqual(ob, exit_tt.outbound(e))
        srv = ob["settings"]["servers"][0]
        self.assertEqual((ob["protocol"], srv["address"], srv["port"]), ("socks", "127.0.0.1", exit_tt.port_of(2)))
        self.assertEqual(ob["streamSettings"]["sockopt"]["mark"], exit_tt.TT_MARK)
        fields = self.p.tt_fields(line)
        self.assertEqual([h for h, _ in e["tt_eps"]], [a.rpartition(":")[0].strip("[]") for a in fields["addresses"]])
        self.assertNotIn("tt://", json.dumps(exits.public(e), ensure_ascii=False))
        self.assertNotIn(fields["password"], json.dumps(exits.public(e), ensure_ascii=False))
        self.assertEqual(exits.proto_title(e["proto"]), "TrustTunnel")

    def test_nine_keys_eight_exits(self):
        found = [link_of(n) for n in ("own_domain_le", "own_h3", "own_ipv6", "own_selfsigned", "own_selfsigned_chain2",
                                       "own_version2", "own_no_version", "own_skip_verification_false", "up_minimal")]
        self.assertEqual(len(set(found)), 9)
        write_pool(found)
        tt = self.tt(exits.pool(parser=self.p))
        ok = [e for e in tt if "problem" not in e]
        bad = [e for e in tt if "problem" in e]
        self.assertEqual(len(ok), exit_tt.MAX_TT_EXITS)
        self.assertEqual([e["problem_code"] for e in bad], ["problem.tt.tt_slots"])
        self.assertIn(str(exit_tt.MAX_TT_EXITS), bad[0]["problem"])

    def test_tt_down_no_exit(self):
        write_pool([VLESS, link_of("own_domain_le")])
        st = state.load()
        st.setdefault("gateway", {})["tt_down"] = {"at": 1}
        state.save(st)
        e = self.tt(exits.pool(parser=self.p))[0]
        self.assertEqual(e["problem_code"], "problem.tt.tt_down")
        self.assertIsNone(e.get("outbound"))
        self.assertIn("tt-down", e["problem"])

    def test_a_bad_key_says_trusttunnel(self):
        write_pool([link_of("own_private")])
        e = self.tt(exits.pool(parser=self.p))[0]
        self.assertEqual(e["problem_code"], "problem.tt.bad_addr")
        self.assertIn("TrustTunnel", e["problem"])

    def test_preview_reads_tt_and_the_old_parser_does_not(self):
        got = exits.preview(self.p, link_of("own_domain_le") + "\n" + VLESS)
        rows = got["rows"] if isinstance(got, dict) else got
        self.assertTrue(any("TrustTunnel" in json.dumps(r, ensure_ascii=False) for r in rows), rows)
        self.assertEqual(exits.report_kw(self.p, paste=True), {"tt": True, "paste": True})
        with mock.patch.object(self.p, "PARSER_VERSION", 28):
            self.assertEqual(exits.report_kw(self.p, paste=True), {})            # a parser before 29: no new keyword


# ── С-6: tt-down through ensure_legs and the collector ──────────────────────

class DownTest(RootCase):
    def setUp(self):
        super().setUp()
        self.sd = FakeSystemd(self)
        self.sd.users[exit_tt.USER] = 991
        self.p = parser()
        install_parser()                                                      # ensure reads the pool itself
        for x in (mock.patch.object(exit_tt, "_getpwnam", self.getpwnam), mock.patch.object(ttbin, "installed",
                                                                                              lambda which: True)):
            x.start()
            self.addCleanup(x.stop)
        exits._TT_TOLD.clear()

    def getpwnam(self, name):
        if name not in self.sd.users:
            raise KeyError(name)
        return mock.Mock(pw_uid=self.sd.users[name])

    def test_tt_down_takes_the_sidecars_and_the_rules_away_and_keeps_them_away(self):
        write_pool([VLESS, link_of("own_domain_le"), link_of("own_h3")])
        st = state.load()
        pool = exits.pool(parser=self.p)
        out = exits.ensure_legs(self.sd.r, pool, st=st)
        self.assertEqual(len(self.sd.cmds("enable")), 2, out)
        self.assertEqual(len(exit_tt.ports()), 2)
        self.assertTrue(ttnet.rules(st)["out"])
        st.setdefault("gateway", {})["tt_down"] = {"at": 1}
        state.save(st)
        pool = exits.pool(parser=self.p)                                      # the apply after tt-down
        self.assertFalse([e for e in pool if e.get("outbound") and exit_tt.is_tt_line(e.get("line"))])
        exits.ensure_legs(self.sd.r, pool, st=st)
        self.assertEqual(len(self.sd.cmds("disable")), 2)
        self.assertEqual(exit_tt.present(), set())
        got = ttnet.rules(st)
        # no exception of TT_MARK and no port of a sidecar; the fence of the uid kaskad-ttc stays (it only forbids)
        self.assertEqual(got.get("before") or [], [])
        self.assertFalse([r for r in got["out"] + got.get("out6", []) if "0x2f1" in r or "tcp dport {" in r], got)
        self.assertTrue(all(r.endswith("drop") and "meta skuid 991" in r for r in got["out"]), got)
        before = len(self.sd.cmds("enable"))
        exits.ensure_legs(self.sd.r, exits.pool(parser=self.p), st=state.load())   # a round of the collector
        self.assertEqual(len(self.sd.cmds("enable")), before)                 # nothing came back
        st = state.load()
        self.assertTrue(ttm.lift_down_ban(st))                                # the exit switched on (exit_set)
        state.save(st)
        exits.ensure_legs(self.sd.r, exits.pool(parser=self.p), st=state.load())
        self.assertEqual(len(self.sd.cmds("enable")), before + 2)

    def test_a_key_or_an_exit_of_tt_lifts_the_ban(self):
        """SPEC-TT §3.6 (the joint С-6): a key of TrustTunnel added (the rows of the preview) or an exit of TrustTunnel
        switched on (``exit_set``) ends «tt-down»; a bad key, a key already in the pool, another protocol — not."""
        line = link_of("own_domain_le")

        def ban():
            st = state.load()
            st.setdefault("gateway", {})["tt_down"] = {"at": 1}
            state.save(st)

        def banned():
            return ttm.down_banned(state.load())
        ban()
        for text in (link_of("own_private"), VLESS):
            ops._tt_lift(exits.preview(self.p, text))
            self.assertTrue(banned(), text)
        ops._tt_lift([dict(r, in_pool=True) for r in exits.preview(self.p, line)])
        self.assertTrue(banned())
        ops._tt_lift(exits.preview(self.p, line))
        self.assertFalse(banned())
        write_pool([VLESS, line])
        eid = exits.exit_id(line)
        self.assertTrue(ops._is_tt_exit(eid))
        self.assertFalse(ops._is_tt_exit(exits.exit_id(VLESS)))
        self.assertFalse(ops._is_tt_exit("x-unknown"))


class AddKeepsBanTest(RuCase):
    """REV-3317-TT-join З-2: a key of TrustTunnel lifts «tt-down» only by entering the pool — the script refused it
    (rc ≠ 0), failed, took only the other keys, or the Russian file was not written: the ban back, with its time."""

    AT = 1700000000

    def setUp(self):
        super().setUp()
        self.line = link_of("own_domain_le")
        self.tid = exits.exit_id(self.line)
        write_pool([VLESS])

    def ban(self):
        with state.transaction() as st:
            ttm.set_down_ban(st, now=self.AT)

    def ban_of(self):
        return state.load()["gateway"].get("tt_down")

    def test_the_foreign_pool(self):
        from tests.fakes_gw import VLESS_B
        for rc, out, err in ((1, "Не удалось разобрать ключи.\n", KaskadError),
                             (4, "Новых ключей не добавлено (дубликаты или пусто).\n", ConflictError),
                             (5, "Достигнут предел 100 ключей.\n", ConflictError)):
            self.ban()
            self.w.script.add_result = (rc, out, "")
            with self.assertRaises(err):
                ops.exit_add(self.w.runner, self.line)
            self.assertEqual(self.ban_of(), {"at": self.AT}, rc)
        self.w.script.add_result = None
        with mock.patch.object(self.w.script, "egress_add", side_effect=OSError(5, "eio")):
            with self.assertRaises(OSError):
                ops.exit_add(self.w.runner, self.line)
        self.assertEqual(self.ban_of(), {"at": self.AT})

        def only_vless(text):                                                # rc 0, the key of TrustTunnel left out
            write_pool([VLESS, VLESS_B])
            return 0, "Добавлено ключей: 1.\n", ""
        with mock.patch.object(self.w.script, "egress_add", side_effect=only_vless):
            res = ops.exit_add(self.w.runner, self.line + "\n" + VLESS_B)
        self.assertEqual([a["id"] for a in res["added"]], [exits.exit_id(VLESS_B)])
        self.assertEqual(self.ban_of(), {"at": self.AT})
        res = ops.exit_add(self.w.runner, self.line)                         # it entered the pool: TrustTunnel is on
        self.assertEqual([a["id"] for a in res["added"]], [self.tid])
        self.assertIsNone(self.ban_of())

    def test_the_russian_pool(self):
        self.ban()
        self.w.script.ru_rc = 1
        with self.assertRaises(KaskadError):
            ops.exit_add(self.w.runner, self.line, group=HOME)
        self.assertEqual(self.ban_of(), {"at": self.AT})
        self.w.script.ru_rc = None
        with mock.patch.object(exitsubs, "write_pool", side_effect=OSError(5, "eio")):
            with self.assertRaises(OSError):
                ops.exit_add(self.w.runner, self.line, group=HOME)
        self.assertEqual(self.ban_of(), {"at": self.AT})
        res = ops.exit_add(self.w.runner, self.line, group=HOME)
        self.assertEqual([a["id"] for a in res["added"]], [self.tid])
        self.assertIsNone(self.ban_of())
        self.ban()
        with self.assertRaises(ConflictError):                               # in the file already: nothing lifted
            ops.exit_add(self.w.runner, self.line, group=HOME)
        self.assertEqual(self.ban_of(), {"at": self.AT})

    def test_no_ban_no_ban_after(self):
        self.w.script.add_result = (1, "Не удалось разобрать ключи.\n", "")             # TrustTunnel was not down
        with self.assertRaises(KaskadError):
            ops.exit_add(self.w.runner, self.line)
        self.assertIsNone(self.ban_of())

# ── С-2: «IP выхода» ────────────────────────────────────────────────────────

class SrcTest(unittest.TestCase):
    def e(self, eps):
        return {"id": "x-tt1", "kind": exits.XRAY, "proto": exit_tt.PROTO, "index": 1, "tt_eps": eps,
                "outbound": {"protocol": "socks", "tag": "out-x-tt1"}}

    def test_snat_by_the_address_of_the_key_never_send_through(self):
        e = self.e([("203.0.113.5", 443), ("2001:db8::5", 443), ("tt.example.com", 8443)])
        with mock.patch.object(mip, "_tt_ips", side_effect=lambda h: {"203.0.113.5": ["203.0.113.5"],
                                                                     "tt.example.com": ["198.51.100.9"]}.get(h, [])):
            rules = mip.post_rules({"tt": [("203.0.113.5", 443, "85.143.0.10", e["id"]),
                                           ("198.51.100.9", 8443, "85.143.0.10", e["id"])]})
        self.assertEqual(rules[:2], ["ip daddr 198.51.100.9 meta l4proto { tcp, udp } th dport 8443 snat to 85.143.0.10",
                                     "ip daddr 203.0.113.5 meta l4proto { tcp, udp } th dport 443 snat to 85.143.0.10"])
        ob = mip.xray_outbound(e, {"xsrc": {e["id"]: "85.143.0.10"}})
        self.assertNotIn("sendThrough", ob)                                    # the socket to the server is the sidecar's
        vl = dict(e, proto="vless", id="x-vl")
        self.assertEqual(mip.xray_outbound(vl, {"xsrc": {"x-vl": "85.143.0.10"}})["sendThrough"], "85.143.0.10")

    def test_tt_ips(self):
        mip._TT_DNS.clear()
        self.assertEqual(mip._tt_ips("203.0.113.5"), ["203.0.113.5"])
        self.assertEqual(mip._tt_ips("2001:db8::5"), [])                       # gw_post is IPv4
        self.assertEqual(mip._tt_ips("bad name;"), [])
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("198.51.100.9", 0))]) as gai:
            self.assertEqual(mip._tt_ips("tt.example.com"), ["198.51.100.9"])
            self.assertEqual(mip._tt_ips("tt.example.com"), ["198.51.100.9"])
        self.assertEqual(gai.call_count, 1)                                    # kept TT_DNS_TTL seconds

    def test_the_fingerprint_of_a_node_without_tt_as_before(self):
        plain = {"legs": [("198.51.100.31", 51820, "85.143.0.10", "x-a")], "xsrc": {}}
        before = mip.fingerprint(plain)
        self.assertEqual(mip.fingerprint(dict(plain, tt=[])), before)
        self.assertNotEqual(mip.fingerprint(dict(plain, tt=[("203.0.113.5", 443, "85.143.0.10", "x-tt1")])), before)


class SrcV6Test(Node):
    """REV-3317-TT-join З-3: «IP выхода» (an IPv4 of the machine) of a TrustTunnel exit is decided by every address of
    its server (``tt_eps``), not by the first one (``host``) nor by the outbound (the bridge 127.0.0.1): IPv6 only —
    refused as any exit over IPv6 (F11 ``src_family``; the SNAT is IPv4); IPv4 and IPv6 — taken, with a warning
    about the IPv6 ones (``set_src`` and the spread alike), whichever of them comes first."""

    def tt(self, eps, eid="e-0000000009"):
        h, p = eps[0] if eps else ("", 0)
        host = ("[%s]:%d" % (h, p) if ":" in h else "%s:%d" % (h, p)) if eps else ""       # as exits.pool: the first
        return {"id": eid, "kind": exits.XRAY, "proto": exit_tt.PROTO, "index": 9, "tt_eps": eps, "name": "TT",
                "host": host,
                "outbound": {"protocol": "socks", "tag": exits.tag(eid),                  # the bridge of its sidecar
                             "settings": {"servers": [{"address": "127.0.0.1", "port": exit_tt.port_of(9)}]}}}

    def test_exit_v6_by_the_addresses_of_the_server(self):
        self.assertEqual(mip.exit_v6(self.tt([("2001:DB8::10", 443), ("2001:db8::11", 8443)])), "2001:db8::10")
        self.assertIsNone(mip.exit_v6(self.tt([("203.0.113.20", 443), ("2001:db8::10", 443)])))
        self.assertIsNone(mip.exit_v6(self.tt([("2001:db8::10", 443), ("203.0.113.20", 443)])))   # not by the first
        self.assertIsNone(mip.exit_v6(self.tt([("tt.example.com", 443)])))
        self.assertIsNone(mip.exit_v6(self.tt([])))
        self.assertEqual(mip.tt_v6(self.tt([("203.0.113.20", 443), ("2001:db8::10", 443)])), ["2001:db8::10"])
        self.assertEqual(mip.tt_v6({"id": "x", "kind": exits.XRAY, "proto": "vless", "tt_eps": [("2001:db8::1", 1)]}),
                         [])

    def test_an_ipv6_key_of_the_pool_is_refused(self):
        """A real line of the pool (the parser's ``host`` and ``tt_eps``): refused — before the fix too (by ``host``),
        kept so."""
        write_pool(exits.pool_lines() + [link_of("own_ipv6")])
        tid = exits.exit_id(link_of("own_ipv6"))
        e = [x for x in exits.pool(self.w.runner, roles=exits.ROLES) if x["id"] == tid][0]
        self.assertEqual((e.get("proto"), e.get("problem")), (exit_tt.PROTO, None))
        before = self.read("/etc/kaskad/state.json")
        with self.assertRaises(ConflictError) as cm:
            mip.set_src(self.w.runner, [tid], B_IP)
        self.assertEqual(cm.exception.data["reason"], "src_family")
        self.assertIn("2001:db8::10", str(cm.exception))
        self.assertEqual(self.read("/etc/kaskad/state.json"), before)                         # nothing written

    def test_mixed_addresses_are_taken_with_a_warning(self):
        from kaskad.i18n import use_lang
        real = mip._pool
        for eps, warned in (([("203.0.113.20", 443), ("2001:db8::10", 443)], True),
                            ([("2001:db8::10", 443), ("203.0.113.20", 443)], True), ([("203.0.113.20", 443)], False)):
            with mock.patch.object(mip, "_pool", lambda r, eps=eps: real(r) + [self.tt(eps)]), use_lang("ru"):
                res = mip.set_src(self.w.runner, ["e-0000000009"], B_IP)
            self.assertEqual(res["src"], B_IP)
            got = [w for w in res["warnings"] if "TrustTunnel" in w]
            self.assertEqual(len(got), int(warned), res["warnings"])
            if warned:
                self.assertIn("2001:db8::10", got[0])
                self.assertIn(B_IP, got[0])

    def test_the_spread_alike(self):
        from kaskad.gw import mip_spread
        real = mip._pool
        pool = lambda r: real(r) + [self.tt([("2001:db8::10", 443)], "e-0000000006"),             # noqa: E731
                                    self.tt([("203.0.113.20", 443), ("2001:db8::11", 443)], "e-0000000007")]
        with mock.patch.object(mip, "_pool", pool):
            res = mip_spread.spread_exits(self.w.runner, dry=True)
        self.assertIn({"id": "e-0000000006", "why": "family"}, res["skipped"])
        self.assertIn("e-0000000007", [m["id"] for m in res["moves"]])
        self.assertNotIn("e-0000000006", [m["id"] for m in res["moves"]])
        got = [w for w in res["warnings"] if "TrustTunnel" in w]
        self.assertEqual(len(got), 1, res["warnings"])
        self.assertIn("2001:db8::11", got[0])

# ── С-4: gw purge ───────────────────────────────────────────────────────────

class PurgeTest(TtCase):
    def test_purge_takes_trusttunnel_away(self):
        self.apply()
        sysd = paths.systemd_dir()
        os.makedirs(os.path.join(sysd, "multi-user.target.wants"), exist_ok=True)
        open(os.path.join(sysd, ttm.TTC_TEMPLATE), "w").close()
        os.symlink(os.path.join(sysd, ttm.TTC_TEMPLATE),
                   os.path.join(sysd, "multi-user.target.wants", "kaskad-gw-ttc@x-1.service"))
        for d in ttm.PURGE_DIRS:
            os.makedirs(paths.P(d), exist_ok=True)
        ttm.sync_hook(True)
        for u in (ttm.TTC_USER, ttm.SNI_USER):
            self.users.users[u] = 900 + len(self.users.users)
        res = {"ok": True, "warnings": []}
        with mock.patch.object(ops, "_warn", lambda r, w: r["warnings"].append(w)):
            done = ops._tt_purge(self.runner, res)
        self.assertEqual(res["warnings"], [])
        self.assertIn("sidecars", done)
        self.assertIn(["systemctl", "stop", "kaskad-gw-ttc@*.service"], self.runner.commands(["systemctl", "stop"]))
        self.assertFalse(os.path.lexists(os.path.join(sysd, "multi-user.target.wants", "kaskad-gw-ttc@x-1.service")))
        self.assertFalse(os.path.lexists(os.path.join(sysd, ttm.TTC_TEMPLATE)))
        self.assertFalse(os.path.lexists(ttm.hook_path()))
        for d in ttm.PURGE_DIRS:
            self.assertFalse(os.path.lexists(paths.P(d)), d)
        self.assertEqual(sorted(a[-1] for a in self.runner.commands(["userdel"])),
                         sorted([ttm.USER, ttm.TTC_USER, ttm.SNI_USER]))

    def test_the_step_is_in_purge(self):
        import inspect
        src = inspect.getsource(ops.purge)
        self.assertIn('_step(res, "TrustTunnel", lambda: _tt_purge(runner, res))', src)
        self.assertLess(src.index("_tt_purge"), src.index("_remove_units(runner)"))   # before the units of the core

    def test_its_failed_steps_are_warnings_without_secrets(self):
        link = link_of("own_domain_le")
        got = {"done": ["server"], "warnings": ["userdel kaskad-ttc: busy", "left in the pool: " + link]}
        res = {"ok": True}
        with mock.patch.object(ttm, "down", lambda runner, purge=False: got if purge else None):
            self.assertEqual(ops._tt_purge(self.runner, res), ["server"])
        self.assertEqual(len(res["warnings"]), 2, res)
        self.assertEqual(res["warnings"][0], "userdel kaskad-ttc: busy")
        self.assertNotIn(link.split("://", 1)[1][:24], json.dumps(res, ensure_ascii=False))   # secrets not in a result


# ── С-4: «Настройки протокола» of TrustTunnel ───────────────────────────────

class SettingsTest(TtCase):
    def setUp(self):
        super().setUp()
        self.st["gateway"]["enabled"] = False                                 # no apply: the state and the marks
        state.save(self.st)
        self.refreshed = []
        p = mock.patch.object(sni443, "refresh", lambda runner: self.refreshed.append(1) or "none")
        p.start()
        self.addCleanup(p.stop)

    def marks(self):
        return dict((i, (m["what"], m["hard"])) for i, m in reissue.load().get("tt", {}).items())

    def shared(self, on=True):
        self.write(sni443.STATE, json.dumps({"on": on}), 0o644)

    def test_on443_needs_the_shared_443(self):
        before = util.read_text(paths.state())
        with self.assertRaises(ConflictError) as cm:
            ops.inbound_settings(self.runner, "tt", on443=True, yes=True)
        self.assertEqual(cm.exception.data, {"need": "shared443"})
        self.assertIn("Общий порт 443", str(cm.exception))
        self.assertEqual(util.read_text(paths.state()), before)
        self.assertEqual((self.marks(), self.refreshed), ({}, []))

    def test_on443_marks_link_hard_and_reads_the_map_again(self):
        self.shared()
        got = ops.inbound_settings(self.runner, "tt", on443=True, yes=True)
        self.assertIs(state.load()["gateway"]["inbounds"]["tt"]["on443"], True)
        self.assertEqual(self.marks(), {"d-a": (["link"], True), "d-b": (["link"], True)})
        self.assertEqual(self.refreshed, [1])
        self.assertEqual(got["changed"], {"on443": {"old": False, "new": True}})
        self.assertFalse(os.path.exists(ops.settings_last_path()))                   # no «Вернуть прежние»
        got = ops.inbound_settings(self.runner, "tt", on443=False, yes=True)            # off: no shared 443 needed
        self.assertIs(state.load()["gateway"]["inbounds"]["tt"]["on443"], False)
        self.assertEqual(self.refreshed, [1, 1])

    def test_h3_off_hard_on_soft(self):
        ops.inbound_settings(self.runner, "tt", h3=False, yes=True)
        self.assertEqual(self.marks(), {"d-a": (["link"], True), "d-b": (["link"], True)})
        self.assertEqual(self.refreshed, [])                                  # not «на 443»: the map is not touched
        os.remove(reissue.path())
        ops.inbound_settings(self.runner, "tt", h3=True, yes=True)
        self.assertEqual(self.marks(), {"d-a": (["link"], False), "d-b": (["link"], False)})
        plan = ops.inbound_settings(self.runner, "tt", h3=False, dry=True)["plan"]
        self.assertEqual(plan["changed"], {"h3": {"old": True, "new": False}})
        self.assertIn("HTTP/3", ops.settings_changed_text(plan["changed"]))

    def test_the_switches_of_another_protocol_and_not_a_bool(self):
        with self.assertRaises(KaskadError):
            ops._flag_request(state.load(), "socks5", None, {"h3": True})
        with self.assertRaises(KaskadError):
            ops._flag_request(state.load(), "tt", self.ad, {"h3": "yes"})
        self.assertEqual(ops._flag_request(state.load(), "tt", self.ad, {"h3": True, "on443": None}), {})   # as now


# ── R-3317-TT-C3 §4 п. 4а: the shared 443 switched off ──────────────────────

class LeaveTest(TtCase):
    def test_leave_takes_the_tick_and_the_devices_get_link(self):
        self.write(sni443.STATE, json.dumps({"on": True}), 0o644)
        self.st["gateway"]["inbounds"]["tt"]["on443"] = True
        state.save(self.st)
        self.st = state.load()
        self.apply()                                                          # identity: «на 443» in effect
        self.assertTrue(self.ad.on443(self.st))
        applied = []

        def apply_all(runner):                                                # the gateway on: gw apply
            applied.append(1)
            return self.ad.apply(state.load(), self.sec, runner)
        with mock.patch.object(ops, "apply_all", apply_all), mock.patch.object(util, "log_tr"):
            res = {"ok": True}
            self.assertTrue(sni443._tt_leave(self.runner, res))              # it was «на 443»
        self.assertEqual((res, applied), ({"ok": True}, [1]))
        self.assertIs(state.load()["gateway"]["inbounds"]["tt"].get("on443"), False)
        self.assertEqual(sorted(reissue.load().get("tt", {})), ["d-a", "d-b"])
        self.assertEqual([(m["what"], m["hard"]) for m in reissue.load()["tt"].values()], [(["link"], True)] * 2)
        with mock.patch.object(ops, "apply_all", apply_all):
            self.assertFalse(sni443._tt_leave(self.runner, {"ok": True}))   # not «на 443» any more: nothing
        self.assertEqual(applied, [1])

    def test_a_failed_apply_is_a_line_not_a_failure_of_leave(self):
        self.st["gateway"]["inbounds"]["tt"]["on443"] = True
        state.save(self.st)
        res = {"ok": True}
        with mock.patch.object(ops, "apply_all", side_effect=KaskadError("boom")):
            self.assertTrue(sni443._tt_leave(self.runner, res))
        self.assertFalse(res["ok"])
        self.assertIn("boom", res["errors"][0])
        self.assertIs(state.load()["gateway"]["inbounds"]["tt"].get("on443"), False)


    def test_a_failed_way_back_of_tt_is_said_never_all_is_back(self):
        """REV-3317-TT-join З-1: the shared 443 went away, TrustTunnel did not come back to its port — ``leave`` answers
        not ok with words of that (the CLI and the panel raise ``text``), never «Всё возвращено как было»; an exception
        that is not KaskadError is words too, not a trace (the router is already away)."""
        from kaskad.i18n import tr, use_lang
        state.save(self.st)
        for lang, all_back, tt_back in (("ru", "Всё возвращено", "TrustTunnel не вернулся на свой порт"),
                                        ("en", "Everything is back", "TrustTunnel did not go back to its own port")):
            for err in (KaskadError("boom"), OSError(5, "eio")):
                for back_ok in (True, False):
                    st = state.load()
                    st["gateway"]["inbounds"]["tt"]["on443"] = True
                    state.save(st)
                    with use_lang(lang):
                        back = {"ok": back_ok, "errors": [] if back_ok else ["x"],
                                "text": tr("gw_sni443.back.ok") if back_ok else tr("gw_sni443.back.failed", errors="x")}
                        with mock.patch.object(sni443, "enabled", lambda: True), \
                                mock.patch.object(sni443, "_back", lambda r, why, b=back: dict(b)), \
                                mock.patch.object(ops, "apply_all", side_effect=err), mock.patch.object(util, "log_tr"):
                            res = sni443.leave(self.runner)
                    case = (lang, err, back_ok, res)
                    self.assertFalse(res["ok"], case)
                    self.assertIs(res["tt"], True, case)
                    self.assertNotIn(all_back, res["text"], case)
                    self.assertIn(tt_back, res["text"], case)
                    self.assertIn(str(err), res["text"], case)
                    self.assertEqual(res["errors"][-1].count(tt_back), 1, case)
                    if not back_ok:
                        self.assertTrue(res["text"].startswith(back["text"]), case)   # what 443 did not get back first
                    self.assertIs(state.load()["gateway"]["inbounds"]["tt"].get("on443"), False)

# ── the remaining lines of the joint, one test each (the mutations of R-3317-TT-join) ───────────────────────

class PlanTest(unittest.TestCase):
    """С-2: ``mip.plan`` — a TrustTunnel exit with «IP выхода» goes to ``tt`` (SNAT), never to ``xsrc``; one server of
    two exits with two addresses — neither (the rule of the legs)."""

    def plan(self, pool, src="85.143.0.10"):
        with mock.patch.object(mip, "exit_src", lambda st, eid: src if eid != "x-none" else None), \
                mock.patch.object(mip, "local_of", lambda st, v, ip: ip), \
                mock.patch.object(mip, "direct_plan", lambda st, v: {"snat": None, "why": None, "ip": None}), \
                mock.patch.object(mip, "in_plan", lambda st, v, env: None), \
                mock.patch.object(mip, "_gone_give", lambda st, m, v: None), mock.patch.object(mip, "view", lambda m: {}):
            return mip.plan({}, pool, m={})

    def test_tt_by_snat(self):
        tt = {"id": "x-tt1", "kind": exits.XRAY, "proto": exit_tt.PROTO, "tt_eps": [("203.0.113.5", 443),
                                                                                   ("2001:db8::5", 443)]}
        vl = {"id": "x-vl", "kind": exits.XRAY, "proto": "vless"}
        p = self.plan([tt, vl])
        self.assertEqual(p["tt"], [("203.0.113.5", 443, "85.143.0.10", "x-tt1")])
        self.assertEqual(p["xsrc"], {"x-vl": "85.143.0.10"})
        self.assertNotIn("tt", self.plan([vl]))                                 # a node without TT: the plan of before
        two = [dict(tt, id="x-tt2")]
        with mock.patch.object(mip, "exit_src", lambda st, eid: {"x-tt1": "85.143.0.10", "x-tt2": "85.143.0.20"}[eid]), \
                mock.patch.object(mip, "local_of", lambda st, v, ip: ip), \
                mock.patch.object(mip, "direct_plan", lambda st, v: {"snat": None, "why": None, "ip": None}), \
                mock.patch.object(mip, "in_plan", lambda st, v, env: None), \
                mock.patch.object(mip, "_gone_give", lambda st, m, v: None), mock.patch.object(mip, "view", lambda m: {}):
            self.assertNotIn("tt", mip.plan({}, [tt] + two, m={}))             # one E:P, two addresses: neither


class PortsTest(TtCase):
    """С-4 (REV-3317-TT-V2 З-1): the ports of TrustTunnel on 127.0.0.1 an inbound on every address cannot take."""

    def test_the_bridge_and_the_sidecars(self):
        st = self.st
        self.assertTrue(ops._tt_word(st, "socks5", ttm.TT_BRIDGE_PORT))       # TrustTunnel installed: its bridge
        # З-5 (REV-3317-TT-join): the bridge is xray's socket, never a port of TrustTunnel itself — installed or not
        self.assertTrue(ops._tt_word(st, "tt", ttm.TT_BRIDGE_PORT))
        self.assertEqual(ops._tt_word(st, "tt", ttm.TT_BRIDGE_PORT + 1), "")
        del st["gateway"]["inbounds"]["tt"]
        self.assertEqual(ops._tt_word(st, "socks5", ttm.TT_BRIDGE_PORT), "")     # a node without TT: as before
        self.assertTrue(ops._tt_word(st, "tt", ttm.TT_BRIDGE_PORT))              # TrustTunnel being installed
        self.assertTrue(ops._tt_word(st, "socks5", ttm.TT_BRIDGE_PORT, reserve=True))   # never suggested
        self.assertEqual(ops._tt_word(st, "socks5", exit_tt.port_of(1)), "")
        self.assertTrue(ops._tt_word(st, "socks5", exit_tt.port_of(1), reserve=True))
        with mock.patch.object(exit_tt, "ports", lambda *a, **k: [exit_tt.port_of(1)]):
            self.assertTrue(ops._tt_word(st, "socks5", exit_tt.port_of(1)))     # a sidecar holds it
            self.assertEqual(ops._tt_word(st, "socks5", exit_tt.port_of(2)), "")
        got = ops._port_conflicts(self.st, self.runner, "socks5", "tcp", exit_tt.port_of(1))
        self.assertEqual(got, [])
        with mock.patch.object(exit_tt, "ports", lambda *a, **k: [exit_tt.port_of(1)]):
            got = ops._port_conflicts(self.st, self.runner, "socks5", "tcp", exit_tt.port_of(1))
        self.assertEqual([c["kind"] for c in got], ["service"])                  # the sidecar, said by its words

    def test_the_bridge_is_a_conflict_while_trusttunnel_is_installed(self):
        got = ops._port_conflicts(self.st, self.runner, "socks5", "tcp", ttm.TT_BRIDGE_PORT)
        self.assertEqual([c["kind"] for c in got], ["service"])
        self.assertIn("TrustTunnel", got[0]["detail"])                            # the bridge of xray for TrustTunnel

    def test_trusttunnel_never_takes_its_bridge(self):
        """З-5: the port of TrustTunnel 13090 (TCP, and UDP of HTTP/3) is refused — chosen by hand, installed or not —
        and never suggested."""
        for proto in ("tcp", "udp"):
            got = ops.port_conflicts(self.st, self.runner, "tt", proto, ttm.TT_BRIDGE_PORT)
            self.assertEqual([c["kind"] for c in got], ["service"], proto)
            self.assertIn("TrustTunnel", got[0]["detail"])
        import copy
        st = copy.deepcopy(self.st)
        del st["gateway"]["inbounds"]["tt"]
        self.assertTrue(ops.port_conflicts(st, self.runner, "tt", "tcp", ttm.TT_BRIDGE_PORT))
        self.assertEqual(ops.port_conflicts(st, self.runner, "tt", "tcp", ttm.TT_BRIDGE_PORT + 7), [])
        self.assertIn(ttm.TT_BRIDGE_PORT, ops._busy_many(st, self.runner, "tt", ("tcp",), [ttm.TT_BRIDGE_PORT]))

    def test_443_shared_only_while_the_router_is_on(self):
        """С-4 (SPEC-TT §5.3): ``port_conflicts`` itself — the router listening on TCP 443 is no conflict of VLESS or
        TrustTunnel while the shared 443 is on; off — the same answer as before the joint."""
        router = {"kind": "listener", "detail": "nginx (pid 5151)", "procs": ["nginx"], "pids": [5151]}
        with mock.patch.object(ops, "_port_conflicts", lambda *a: [dict(router)]), \
                mock.patch.object(sni443, "in_router", lambda pid: True):
            with mock.patch.object(sni443, "enabled", lambda: False):
                self.assertEqual(ops.port_conflicts(self.st, self.runner, "tt", "tcp", 443), [router])
            with mock.patch.object(sni443, "enabled", lambda: True):
                self.assertEqual(ops.port_conflicts(self.st, self.runner, "tt", "tcp", 443), [])
                self.assertEqual(ops.port_conflicts(self.st, self.runner, "tt", "udp", 443), [router])
                self.assertEqual(ops.port_conflicts(self.st, self.runner, "socks5", "tcp", 443), [router])

    def test_restart_and_flags_of_the_settings(self):
        self.assertEqual(ops.SETTINGS_RESTART["tt"], {"port": "tt", "h3": "tt", "tls": "tt", "on443": "tt"})
        self.assertEqual(ops.SETTINGS_FLAGS, {"tt": ("h3", "on443")})


class ScriptWordsTest(unittest.TestCase):
    """С-6: a key of TrustTunnel the script left out — its words, not «xray такой ключ не примет»."""

    def test_skipped_tt(self):
        self.assertEqual(set(ops.TT_SKIP_CODES), set(exits.TT_CODES) - set(ops.SKIP_CODES))
        with mock.patch.object(ttbin, "version", lambda which: "1.1.11"):
            w = ops._warn_text(["K3W skipped tt_auth_key 2"], 0, ["skipped", "tt_auth_key", "2"])
            f = ops._coded_fail("skipped", ["skipped", "tt_insecure"])
        self.assertIn("TrustTunnel", w)
        self.assertIn("1.1.11", w)
        self.assertIn("2", w)
        self.assertIn("проверку сертификата", f)


class ExitSetTest(RootCase):
    def test_switching_a_tt_exit_on_lifts_the_ban(self):
        line = link_of("own_domain_le")
        write_pool([VLESS, line])
        st = state.load()
        st["gateway"] = {"enabled": False, "tt_down": {"at": 1}, "exits": {}}
        state.save(st)
        with mock.patch.object(util, "log_tr"):
            ops.exit_set(mock.Mock(), exits.exit_id(VLESS), on=True)
        self.assertTrue(ttm.down_banned(state.load()))                       # another protocol: the ban stays
        with mock.patch.object(util, "log_tr"):
            ops.exit_set(mock.Mock(), exits.exit_id(line), on=False)
        self.assertTrue(ttm.down_banned(state.load()))                       # switched off: stays
        with mock.patch.object(util, "log_tr"):
            ops.exit_set(mock.Mock(), exits.exit_id(line), on=True)
        self.assertFalse(ttm.down_banned(state.load()))


class PeerTest(unittest.TestCase):
    def test_one_account_one_key(self):
        p = parser()
        a = link_of("own_domain_le")
        self.assertTrue(exits.peer_key(a, p).startswith("tt|"))
        self.assertEqual(exits.peer_key(a, p), exits.peer_key(a, None))       # the parser and gw/ttlink.py agree
        self.assertNotEqual(exits.peer_key(a, p), exits.peer_key(link_of("own_h3"), p))
        self.assertEqual(exits.peer_key(a, p), p.tt_peer(a))

    def test_the_address_of_a_key(self):
        p = parser()
        a = link_of("own_domain_le")
        got = exits.key_address(a, p)
        self.assertTrue(got and ":" in got, got)
        self.assertEqual(got, p.tt_peer(a).split("|")[2])
        self.assertEqual(exits.key_address(a, None), got)                         # without the parser: gw/ttlink.py
        self.assertEqual(exits.same_how(a, a, p), "text")


class ReissueHardTest(unittest.TestCase):
    def test_link_is_hard_after_a_port_proved(self):
        """С-5: a mark «port + link» whose port a session proved keeps «link» — still hard (no connection without the
        new settings), as «s4» and «net»."""
        self.assertTrue(reissue._hard_of(["link"]))
        self.assertTrue(reissue._hard_of(["mtu", "link"]))
        self.assertFalse(reissue._hard_of(["mtu"]))


class ApiTest(unittest.TestCase):
    def test_h3_and_on443_reach_the_core(self):
        from kaskad.panel import api
        got = {}

        def fake(runner, kind, **kw):
            got.update(kw, kind=kind)
            return {"ok": True, "plan": {}}
        req = mock.Mock(client_ip="198.51.100.1", query={})
        req.json.return_value = {"h3": False, "on443": True, "dry": True}
        req.match.group.return_value = "tt"
        with mock.patch.object(api.ops, "inbound_settings", fake), mock.patch.object(api, "runner", lambda: None), \
                mock.patch.object(api, "_changed", lambda: None):
            api.gw_inbound_settings(req)
        self.assertEqual((got["kind"], got["h3"], got["on443"]), ("tt", False, True))
        self.assertIn("h3", api.SETTINGS_FORM)
        self.assertIn("on443", api.SETTINGS_FORM)


class LeaveCallTest(unittest.TestCase):
    def test_leave_asks_trusttunnel(self):
        import inspect
        self.assertIn('res["tt"] = _tt_leave(runner, res)', inspect.getsource(sni443.leave))


class IssueOwnAddrTest(unittest.TestCase):
    def test_tt_picks_its_addresses_itself(self):
        import inspect
        self.assertEqual(ops.OWN_ADDR_KINDS, ("tt",))
        self.assertIn('view = st if el["host"] or kind in OWN_ADDR_KINDS else _issue_host(st, el["ip"])',
                      inspect.getsource(ops.issue))


class IssueAlternativesTest(GwCase):
    """REV-3317-TT-join С-1 (decision №1 of the coordinator): the issuance window (the panel, /p/, the bot, SSH — all
    through ``ops.issue``) names TrustTunnel among the other protocols of the platform only once it is installed; a
    node without it says what it said before the joint — neither a «не включён на сервере» item nor a hint line."""

    def issue(self, kind, os_name):
        got = ops.issue(self.w.runner, DEV, kind, os_name=os_name, mark=False)
        return got, [(a["proto"], a["state"]) for a in got["alternatives"]]

    def test_trusttunnel_only_where_it_is_installed(self):
        from tests.fakes_gw import register_dummies
        self.scenario()
        register_dummies(("pptp", {"proto": "tcp", "default_port": 1723}))
        with state.locked():
            st = state.load()
            st["gateway"]["inbounds"]["pptp"] = {"enabled": True, "port": 1723}
            model.find_device(st, DEV)["access"] = ["wg", "pptp"]
            state.save(st)
        got, alts = self.issue("pptp", "ios")                  # iOS takes no PPTP: «Подойдёт:» and the protocols
        self.assertEqual(got["support"]["level"], "none")
        self.assertIn(("wg", "ready"), alts)                    # the others are still offered
        self.assertNotIn("tt", [k for k, _ in alts])
        self.assertTrue([h for h in got["support"]["hints"] if h.startswith("• ")], got["support"]["hints"])
        self.assertFalse([h for h in got["support"]["hints"] if "TrustTunnel" in h], got["support"]["hints"])
        self.assertNotIn("tt", [k for k, _ in self.issue("wg", "android")[1]])
        with state.locked():                                    # installed, switched off: «Включить на сервере»
            st = state.load()
            st["gateway"]["inbounds"]["tt"] = dict(TT_RECORD, enabled=False)
            state.save(st)
        got, alts = self.issue("pptp", "ios")
        self.assertIn(("tt", "server_off"), alts)
        self.assertTrue([h for h in got["support"]["hints"] if "TrustTunnel" in h], got["support"]["hints"])
        self.assertIn(("tt", "server_off"), self.issue("wg", "android")[1])


class _Stop(Exception):
    pass


class PreviewOwnAddrTest(GwCase):
    """С-4 (R-3317-TT-V3): «Скачать мои новые настройки» of TrustTunnel — ``issue_preview`` leaves the addresses to it
    (``OWN_ADDR_KINDS``), not ``_issue_host`` of the pinned address; another protocol — as before."""

    def preview(self, kind):
        seen, hosts = [], []
        real = ops._issue_host

        def spy(st, ip):
            hosts.append(ip)
            return real(st, ip)

        def issue(view, sec, d, os_name):
            seen.append(model.public_host(view))
            raise _Stop()
        with mock.patch.object(ops, "_issue_host", spy), \
                mock.patch.object(ops, "adapter", lambda k: mock.Mock(issue=issue)), \
                mock.patch.object(give, "endpoint", lambda st, m, d, k, p: {"host": "", "ip": "198.51.100.77"}):
            with self.assertRaises(_Stop):
                ops.issue_preview(self.w.runner, DEV, kind, {})
        return hosts, seen

    def test_tt_keeps_its_addresses(self):
        self.scenario()
        with state.locked():
            st = state.load()
            st["gateway"]["inbounds"]["tt"] = dict(TT_RECORD)
            model.find_device(st, DEV)["access"] = ["wg", "tt"]
            state.save(st)
        host = model.public_host(state.load())
        self.assertEqual(self.preview("tt"), ([], [host]))
        self.assertEqual(self.preview("wg"), (["198.51.100.77"], ["198.51.100.77"]))


class SiteUseStatusTest(GwCase):
    """R-3317-TT-C3 §4 п. 7: the answer of /api/site (``site.ops.status``) itself — «use.tt» only with TrustTunnel."""

    def test_use_tt_in_the_answer(self):
        from kaskad.site import ops as site_ops
        self.scenario()
        self.assertNotIn("tt", site_ops.status(self.w.runner)["use"])            # no TrustTunnel: as before
        with state.locked():
            st = state.load()
            st["gateway"]["inbounds"]["tt"] = dict(TT_RECORD)
            state.save(st)
        self.assertIs(site_ops.status(self.w.runner)["use"]["tt"], False)        # self-signed
        with mock.patch.object(ttm.TtInbound, "cert_mode", lambda self, st: "domain"):
            self.assertIs(site_ops.status(self.w.runner)["use"]["tt"], True)


class PanelConstTest(unittest.TestCase):
    """С-8: the lists of app.js the core reads TrustTunnel and the shared 443 by."""

    def test_the_lists_and_the_warnings_of_the_card(self):
        import re
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lib",
                            "kaskad", "panel", "static")
        with open(os.path.join(root, "app.js"), encoding="utf-8") as f:
            js = f.read()

        def arr(name):
            return re.findall(r'"([a-z0-9-]+)"', re.search(r"const %s = \[([^\]]*)\]" % name, js).group(1))
        self.assertIn("tt", arr("KINDS"))
        self.assertEqual(arr("PROTO_CANON").index("tt"), arr("PROTO_CANON").index("hy2") + 1)
        self.assertTrue({"tt", "sni443"} <= set(arr("PART_NAMES")), arr("PART_NAMES"))
        self.assertRegex(js, r'const EXIT_PROTO = \{[^}]*trusttunnel: "TrustTunnel"')
        self.assertIn('if (r.kind === "tt") warns.push(...ttFlags());', js)


class PanelWhyTest(unittest.TestCase):
    def test_the_reason_link_in_words(self):
        from tests import jsparts
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lib",
                            "kaskad", "panel", "static")
        with open(os.path.join(root, "app.js"), encoding="utf-8") as f:
            body = jsparts.function(f.read(), "psWhy")
        self.assertIn('has("link") ? t("ps.whyLink")', body)
        for lang in ("ru", "en"):
            with open(os.path.join(root, "i18n-%s.js" % lang), encoding="utf-8") as f:
                self.assertIn('"ps.whyLink":', f.read())


class BashTest(unittest.TestCase):
    """install.sh outside the payload (С-6): the panel's ``--egress-add`` goes through the core — the parser takes tt://
    (``--tt``) and a pasted TOML (``--paste``); the SSH menu and the bot keep them out; ``egress_replace_now`` and
    ``egress_ru_apply_now`` (a copy brought over, the RU pool) take a line tt:// of the pool."""

    from tests.gw import test_tg_proxy as _tg
    setUp = _tg.BashBotConfigTest.setUp
    run_sh = _tg.BashBotConfigTest.run_sh
    STUBS = ("egress_ensure_xray() { return 0; }; egress_tofu_snap() { :; }; egress_awg_sync() { :; }; "
             "egress_write_service() { :; }; egress_set_bot_proxy() { :; }; egress_bot_off() { echo BOT_OFF; }; "
             "systemctl() { :; }; k3_gw_pool_changed() { :; }; _egr_sha256() { :; }; egress_xray_bin() { return 1; }; ")

    def keys(self, *lines):
        src = os.path.join(self.d, "keys.txt")
        with open(src, "w") as f:
            f.write("".join(l + "\n" for l in lines))
        return src

    def test_the_core_keeps_tt_the_menu_does_not(self):
        src = self.keys(link_of("own_domain_le"), VLESS)
        script = 'got=$(egress_collect_links "%s"); printf "%%s\\n" "$got" | grep -c "^tt://"; echo END' % src
        rc, out = self.run_sh("EGRESS_FROM_CORE=1; " + self.STUBS + script)
        self.assertIn("1\nEND", out, out)
        rc, out = self.run_sh(self.STUBS + script)                                       # the menu: not taken
        self.assertIn("0\nEND", out, out)
        self.assertNotIn(link_of("own_domain_le").split("?", 1)[1][:30], out)            # never the key in a line

    def test_the_panel_add_sets_the_core(self):
        import re
        # k3-select: files=install.sh
        with open(self._tg.INSTALL_SH, encoding="utf-8") as f:
            text = f.read()
        body = re.search(r"\negress_panel_add\(\) \{\n(.*?)\n\}", text, re.S).group(1)
        self.assertIn("EGRESS_MARKS=1; EGRESS_FROM_CORE=1", body)

    def test_replace_and_the_ru_pool_take_a_line_tt(self):
        line = link_of("own_domain_le")
        new = self.keys(VLESS, line)
        rc, out = self.run_sh("EGRESS_MARKS=1; " + self.STUBS + "egress_rebuild() { echo REBUILT; return 0; }; "
                              'egress_replace_now "$(egress_pool_hash)" "$(cat "%s")"; echo RC=$?' % new)
        self.assertIn("RC=0", out, out)
        with open(os.path.join(self.eg, "upstream.txt")) as f:
            self.assertIn(line, f.read())
        rc, out = self.run_sh("EGRESS_MARKS=1; " + self.STUBS + "egress_rebuild() { :; }; k3_gw() { :; }; "
                              'egress_ru_apply_now "$(egress_pool_hash "$EGRESS_UP_RU")" "$(cat "%s")"; echo RC=$?' % new)
        self.assertNotIn("egress_fail:bad_line", out, out)
        self.assertIn("RC=", out)
        self.assertIn("RC=0", out, out)
        with open(os.path.join(self.eg, "upstream-ru.txt")) as f:
            self.assertIn(line, f.read())

if __name__ == "__main__":
    unittest.main()
