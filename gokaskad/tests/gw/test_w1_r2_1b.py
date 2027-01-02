"""Wave 1 · Round 2 · Stream 1B tests:
- Cluster 1: panel/api.py (mute_notify, PUT /api/gw/exits/<id>/edit with auth/CSRF/Origin & secret-free response,
  optional group on POST /api/gw/exits/<id>/move, checks.pace, F17 RU presets, least_conn, GET /api/gw/exits
  enrichment, GET /api/gw/media + media.schemes).
- Cluster 2: exits-groups.js + RU/EN i18n (q31 IPv4/IPv6 badge, o04 human statuses, q19 edit/tier move, q27 mute,
  q16/F17/q38 controls, q33 interactive SVG schemes with zero broken <video>).
- Cluster 3: install.sh SSH exits/groups menu RU/EN balancing hints (q33).
- Cluster 4: Z3 alignment across gw/ops.py (_pool_peers, _other_role_refuse) and install.sh (egress_parse.py
  peers --awg-dp, egress_add_key_now, egress_import_now) for 2+ AWG exits on the same domain with distinct ports.
"""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad import errors, ghkey, state
from kaskad.gw import exits, ops, policy as P
from kaskad.panel import auth, media
from tests import jsparts
from tests.fakes_gw import VLESS_A, VLESS_B, awg_line, write_pool, write_ru_pool
from tests.panel.test_panel_policy import PolicyCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INSTALL_SH = os.path.join(ROOT, "install.sh")
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def _awg_domain_line(endpoint, name="A", priv=None, pub=None):
    rec = {
        "name": name,
        "address": "10.8.0.2/32",
        "private_key": priv or "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        "peer": {
            "public_key": pub or "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=",
            "endpoint": endpoint,
            "allowed_ips": "0.0.0.0/0",
        },
        "awg": {"Jc": "4", "Jmin": "40", "Jmax": "70"},
    }
    return "awg://" + base64.b64encode(json.dumps(rec, separators=(",", ":")).encode("utf-8")).decode("ascii")


def _vless_v6_line():
    return "vless://22222222-2222-2222-2222-222222222222@[2001:db8::9]:443?encryption=none&security=none#V6Exit"


def _vless_domain_line(host="edge.example.com", port=443, uuid="33333333-3333-3333-3333-333333333333"):
    return "vless://%s@%s:%d?encryption=none&security=tls&sni=%s#DomExit" % (uuid, host, port, host)


def _awg_domain_conf(endpoint, priv=None, pub=None):
    return (
        "[Interface]\n"
        "Address = 10.8.0.2/32\n"
        "PrivateKey = %s\n"
        "Jc = 4\nJmin = 40\nJmax = 70\n"
        "[Peer]\n"
        "PublicKey = %s\n"
        "Endpoint = %s\n"
        "AllowedIPs = 0.0.0.0/0\n"
    ) % (priv or "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
         pub or "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB=",
         endpoint)


class PanelExitsR2ApiTest(PolicyCase):
    CLEAN_LAYOUT = False

    def test_mute_notify_in_exit_set_and_exits_get(self):
        url = "/api/gw/exits/%s" % self.aid
        rv = self.rev()
        self.assertEqual(self.err(400, "PUT", url, {"mute_notify": True})["code"], "rev_required")
        self.assertEqual(self.call("PUT", url, {"mute_notify": "yes", "rev": rv}).status, 400)
        dry = self.ok("PUT", url + "?dry=1", {"mute_notify": True})
        self.assertTrue(dry["dry"])
        self.assertEqual(dry["rev"], rv)
        # Dry run did not persist
        rows = {r["id"]: r for r in self.ok("GET", "/api/gw/exits")["exits"]}
        self.assertFalse(rows[self.aid]["mute_notify"])
        # Real write persists mute_notify=True
        res = self.ok("PUT", url, {"mute_notify": True, "rev": rv})
        self.assertTrue(res["pref"]["mute_notify"])
        self.assertEqual(res["rev"], rv + 1)
        rows = {r["id"]: r for r in self.ok("GET", "/api/gw/exits")["exits"]}
        self.assertTrue(rows[self.aid]["mute_notify"])
        self.assertFalse(rows[self.vid]["mute_notify"])
        # Toggle back to False
        res2 = self.ok("PUT", url, {"mute_notify": False, "rev": res["rev"]})
        self.assertFalse(res2["pref"]["mute_notify"])
        rows2 = {r["id"]: r for r in self.ok("GET", "/api/gw/exits")["exits"]}
        self.assertFalse(rows2[self.aid]["mute_notify"])

    def test_exit_edit_endpoint_auth_csrf_origin_and_secret_free(self):
        url = "/api/gw/exits/%s/edit" % self.aid
        rv = self.rev()
        # CSRF / Origin / Auth enforcement
        r_nocsrf = self.call("PUT", url, {"host": "new.example.com", "port": 51821, "rev": rv}, csrf=False)
        self.assertEqual(r_nocsrf.status, 403)
        r_origin = self.call("PUT", url, {"host": "new.example.com", "port": 51821, "rev": rv},
                             headers={"Origin": "https://evil.example.org"})
        self.assertEqual(r_origin.status, 403)
        r_cross = self.call("PUT", url, {"host": "new.example.com", "port": 51821, "rev": rv},
                            headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r_cross.status, 403)
        # Public listener without admin session -> 401
        r_unauth = self.call("PUT", url, {"host": "new.example.com", "port": 51821, "rev": rv}, tunnel=False)
        self.assertEqual(r_unauth.status, 401)

        # Validation errors
        self.assertEqual(self.err(400, "PUT", url, {})["code"], "field")
        self.assertEqual(self.err(400, "PUT", url, {"unknown": 1, "rev": rv})["code"], "field")
        self.assertEqual(self.err(400, "PUT", url, {"host": "new.example.com"})["code"], "rev_required")
        self.assertEqual(self.call("PUT", url, {"port": 0, "rev": rv}).status, 400)
        self.assertEqual(self.call("PUT", url, {"port": "", "rev": rv}).status, 400)
        self.assertEqual(self.call("PUT", url, {"port": True, "rev": rv}).status, 400)
        self.assertEqual(self.err(400, "PUT", url, {"host": "127.0.0.1", "rev": rv})["code"], "field")
        self.assertEqual(self.err(404, "PUT", "/api/gw/exits/e-0123456789/edit",
                                  {"host": "new.example.com", "rev": rv})["code"], "gone")

        # Dry run does not mutate pool
        before_lines = exits.pool_lines()
        dry = self.ok("PUT", url + "?dry=1", {"host": "edited.example.com", "port": 51829})
        self.assertTrue(dry["dry"])
        self.assertEqual(dry["host"], "edited.example.com:51829")
        self.assertEqual(exits.pool_lines(), before_lines)

        # Live host+port edit via exitsubs.write_pool
        def fake_wp(_runner, role, old_lines, new_lines, _drop):
            write_pool(new_lines)
            return 0, [], []

        with mock.patch("kaskad.gw.exitsubs.write_pool", side_effect=fake_wp) as m_wp:
            res = self.ok("PUT", url, {"host": "edited.example.com", "port": 51829, "rev": rv})
        self.assertEqual(m_wp.call_count, 1)
        self.assertTrue(res["changed"])
        self.assertEqual(res["host"], "edited.example.com:51829")
        self.assertEqual(res["old_id"], self.aid)
        self.assertEqual(res["group"], "main")
        self.assertEqual(res["tier"], "t1")
        new_id = res["id"]

        # Live raw_key edit must never leak secret material in response
        secret_uuid = "99998888-7777-6666-5555-444433332222"
        raw = _vless_domain_line("rekeyed.example.com", 8443, uuid=secret_uuid)
        with mock.patch("kaskad.gw.exitsubs.write_pool", side_effect=fake_wp):
            res2 = self.ok("PUT", "/api/gw/exits/%s/edit" % new_id, {"raw_key": raw, "rev": res["rev"]})
        raw_resp = json.dumps(res2)
        self.assertNotIn(secret_uuid, raw_resp)
        self.assertNotIn("vless://", raw_resp)
        self.assertEqual(res2["host"], "rekeyed.example.com:8443")

    def test_exit_move_optional_group_intra_group_tier_move(self):
        rv = self.rev()
        url = "/api/gw/exits/%s/move" % self.aid
        # Missing both group and tier -> 400
        self.assertEqual(self.call("POST", url, {"rev": rv}).status, 400)
        # Dry intra-group move to new tier (no group field)
        dry = self.ok("POST", url + "?dry=1", {"tier": "new"})
        self.assertTrue(dry["dry"])
        self.assertEqual((dry["group"], dry["tier"]), ("main", "t2"))
        # Real intra-group move to new tier
        res = self.ok("POST", url, {"tier": "new", "rev": rv})
        self.assertEqual((res["group"], res["tier"]), ("main", "t2"))
        rows = {r["id"]: r for r in self.ok("GET", "/api/gw/exits")["exits"]}
        self.assertEqual((rows[self.aid]["group"], rows[self.aid]["tier"]), ("main", "t2"))
        # Move back to tier 1 with explicit group=None and int tier=1
        res2 = self.ok("POST", url, {"group": None, "tier": 1, "rev": res["rev"]})
        self.assertEqual((res2["group"], res2["tier"]), ("main", "t1"))

    def test_group_pace_ru_presets_least_conn_and_exits_payload(self):
        # Write IPv4, IPv6, and domain exits to test family field
        v6 = _vless_v6_line()
        dom = _vless_domain_line()
        write_pool([VLESS_A, awg_line(2), v6, dom])
        from kaskad import snapshot
        snapshot.forget()

        ex = self.ok("GET", "/api/gw/exits")
        by_id = {r["id"]: r for r in ex["exits"]}
        self.assertEqual(by_id[self.vid]["family"], 4)
        self.assertEqual(by_id[exits.exit_id(v6)]["family"], 6)
        self.assertIsNone(by_id[exits.exit_id(dom)]["family"])
        self.assertEqual(by_id[self.vid]["checks"]["pace"], "smart")
        self.assertEqual(by_id[self.vid]["preset"], "standard")
        self.assertIn(by_id[self.vid]["balance"], P.ALL_METHODS)
        self.assertTrue(any(g["id"] == "main" and g["checks"]["pace"] == "smart" for g in ex["groups"]))

        # Set checks.pace = "eco" and tier method = "least_conn" via PUT /api/gw/policy
        pol_doc = self.policy()
        g0 = pol_doc["policy"]["groups"][0]
        self.assertEqual(g0["checks"]["pace"], "smart")
        g0["checks"]["pace"] = "eco"
        g0["tiers"][0]["method"] = "least_conn"
        self.ok("PUT", "/api/gw/policy", {"policy": pol_doc["policy"], "rev": pol_doc["rev"]})

        pol2 = self.policy()
        self.assertEqual(pol2["policy"]["groups"][0]["checks"]["pace"], "eco")
        self.assertEqual(pol2["policy"]["groups"][0]["tiers"][0]["method"], "least_conn")
        ex2 = self.ok("GET", "/api/gw/exits")
        by_id2 = {r["id"]: r for r in ex2["exits"]}
        self.assertEqual(by_id2[self.vid]["checks"]["pace"], "eco")
        self.assertEqual(by_id2[self.vid]["balance"], "least_conn")
        self.assertEqual(ex2["groups"][0]["balance"], "least_conn")

        # Invalid pace rejected with 400
        bad_pol = self.policy()
        bad_pol["policy"]["groups"][0]["checks"]["pace"] = "turbo"
        self.assertEqual(self.call("PUT", "/api/gw/policy",
                                   {"policy": bad_pol["policy"], "rev": bad_pol["rev"]}).status, 400)

        # F17 RU group presets via PUT /api/gw/policy and POST /api/gw/policy/reset
        ru_g = self.ok("POST", "/api/gw/groups", {"name": "Дом РФ", "role": "ru", "rev": self.rev()})
        ru_gid = ru_g["id"]
        # Switch to eco via PUT /api/gw/policy
        p_ru = self.policy()
        rg = [g for g in p_ru["policy"]["groups"] if g["id"] == ru_gid][0]
        rg["preset"] = "eco"
        self.ok("PUT", "/api/gw/policy", {"policy": p_ru["policy"], "rev": p_ru["rev"]})
        # On disk stored as custom for downgrade compatibility, reported as eco on GET
        stored_rg = P.group(P.load(state.load()), ru_gid)
        self.assertEqual(stored_rg["preset"], "custom")
        p_ru2 = self.policy()
        rg2 = [g for g in p_ru2["policy"]["groups"] if g["id"] == ru_gid][0]
        self.assertEqual(rg2["preset"], "eco")
        self.assertEqual(rg2["checks"]["pace"], "eco")
        # Switch to strict via POST /api/gw/policy/reset
        res_st = self.ok("POST", "/api/gw/policy/reset", {"preset": "strict", "group": ru_gid, "rev": self.rev()})
        self.assertEqual(res_st["preset"], "strict")
        p_ru3 = self.policy()
        rg3 = [g for g in p_ru3["policy"]["groups"] if g["id"] == ru_gid][0]
        self.assertEqual(rg3["preset"], "strict")
        self.assertEqual(rg3["checks"]["services"], [])
        self.assertEqual(rg3["checks"]["geo"]["every_h"], 24)
        # Switch back to standard via POST /api/gw/policy/reset
        res_std = self.ok("POST", "/api/gw/policy/reset", {"preset": "standard", "group": ru_gid, "rev": self.rev()})
        self.assertEqual(res_std["preset"], "ru_home")

    def test_ape_catalog_is_local_and_respects_panel_language(self):
        with mock.patch.object(media, "_ready", side_effect=AssertionError("network")), \
                mock.patch.object(media, "data", side_effect=AssertionError("download")):
            for lang in ("ru", "en"):
                rows = self.ok("GET", "/api/gw/media?stage=ape&lang=" + lang)["clips"]
                self.assertEqual([r["id"] for r in rows], ["q%d" % i for i in range(9, 58)])
                self.assertEqual(rows[-1]["stage"], "partners")
                self.assertEqual(len({r["stage"] for r in rows}), len(rows))
                for r in rows:
                    self.assertFalse(r["ready"])
                    self.assertTrue(r["title"])
                    self.assertIn("-" + lang + "-", r["sources"][0]["src"])
                    self.assertEqual(self.ok("GET", "/api/gw/media?check=0&lang=" + lang +
                                             "&stage=" + r["stage"])["clips"], [r])
        for args in ("stage=ape&lang=foo", "stage=welcome", "stage=protocols"):
            self.assertEqual(self.call("GET", "/api/gw/media?" + args).status, 400)

    def test_gw_media_endpoint_and_streaming_route(self):
        media.clear()
        self.addCleanup(media.clear)
        with mock.patch.object(ghkey, "current", return_value=("", None)):
            doc = self.ok("GET", "/api/gw/media?stage=exits")
            self.assertEqual(doc["stage"], "exits")
            self.assertEqual([s["id"] for s in doc["schemes"]], ["tiers", "balancer"])
            self.assertTrue(len(doc["clips"]) >= 1)
            self.assertTrue(all(not c["ready"] for c in doc["clips"]))
            self.assertTrue(doc["clips"][0]["sources"][0]["src"].startswith("api/gw/media/q6-ru-h264?v="))
            self.assertEqual(self.call("GET", "/api/gw/media?stage=bogus").status, 400)
            for stage, cid in (("mcp", "q9"), ("webhooks", "q10")):
                info = self.ok("GET", "/api/gw/media?check=0&stage=" + stage)
                self.assertEqual([clip["id"] for clip in info["clips"]], [cid])
                self.assertEqual(info["schemes"], [])
                self.assertFalse(info["clips"][0]["ready"])
            # S3: with q6-ru-h264 cached in media.CACHE, GET /api/gw/media returns ready=True and
            # GET /api/gw/media/q6-ru-h264 streams 200 / 206 video/mp4 bytes
            payload = b"\x00\x00\x00\x18ftypmp42" + b"KASKADMEDIA" * 8
            media.CACHE.put("q6-ru-h264", payload, poster=False)
            doc_ready = self.ok("GET", "/api/gw/media?stage=exits")
            q6 = [c for c in doc_ready["clips"] if c["id"] == "q6"][0]
            self.assertTrue(q6["ready"])
            self.assertTrue(q6["sources"][0]["src"].startswith("api/gw/media/q6-ru-h264?v="))
            self.assertTrue(q6["sources"][1]["src"].startswith("api/gw/media/q6-ru-hevc?v="))
            # check=0 skips availability check cleanly
            doc_nocheck = self.ok("GET", "/api/gw/media?stage=exits&check=0")
            self.assertTrue(all(not c["ready"] for c in doc_nocheck["clips"]))
            # Full 200 stream
            r200 = self.call("GET", "/api/gw/media/q6-ru-h264")
            self.assertEqual(r200.status, 200)
            self.assertEqual(r200.headers.get("content-type"), "video/mp4")
            self.assertEqual(r200.body, payload)
            # Partial 206 Range stream
            r206 = self.call("GET", "/api/gw/media/q6-ru-h264", headers={"Range": "bytes=0-15"})
            self.assertEqual(r206.status, 206)
            self.assertEqual(r206.headers.get("content-type"), "video/mp4")
            self.assertEqual(r206.headers.get("content-range"), "bytes 0-15/%d" % len(payload))
            self.assertEqual(r206.body, payload[:16])
            # Strict key validation: traversal & malformed keys rejected with 404
            for bad_path in ("/api/gw/media/../etc/passwd", "/api/gw/media/..%2Fetc%2Fpasswd",
                             "/api/gw/media/bad_key", "/api/gw/media/q99-ru-hevc"):
                rbad = self.call("GET", bad_path)
                self.assertIn(rbad.status, (400, 404), "%s -> %s" % (bad_path, rbad.status))
            # Admin auth enforced on public listener
            auth.set_password("StrongTestPass123!")
            r401 = self.call("GET", "/api/gw/media/q6-ru-h264", tunnel=False)
            self.assertEqual(r401.status, 401)
        ru_s = media.schemes("ru", "exits")
        en_s = media.schemes("en", "exits")
        self.assertEqual(len(ru_s), 2)
        self.assertEqual(len(en_s), 2)
        self.assertEqual(ru_s[0]["clip"], "q6")
        self.assertNotEqual(ru_s[0]["title"], en_s[0]["title"])


class Z3SameDomainAwgTest(unittest.TestCase):
    def _extract_parser(self, tmpdir):
        with open(INSTALL_SH, encoding="utf-8") as f:
            src = f.read()
        m = re.search(r"cat > \"\$tmp\" <<'PYEOF'\n(.*?)\nPYEOF", src, re.S)
        self.assertIsNotNone(m)
        p = os.path.join(tmpdir, "egress_parse.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(m.group(1) + "\n")
        return p

    def test_ops_pool_peers_stores_list_and_accepts_2plus_awg_same_domain_distinct_ports(self):
        l1 = _awg_domain_line("vpn.example.com:51820", "Dom1")
        l2 = _awg_domain_line("vpn.example.com:51821", "Dom2")
        c3 = _awg_domain_conf("vpn.example.com:51822")
        c_dup_port = _awg_domain_conf("VPN.EXAMPLE.COM:51821")
        c_ip = _awg_domain_conf("198.51.100.10:51823")

        with tempfile.TemporaryDirectory() as td:
            p_path = self._extract_parser(td)
            import importlib.util
            spec = importlib.util.spec_from_file_location("egress_parse_z3", p_path)
            parser = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(parser)

            with mock.patch.object(exits, "pool_lines", side_effect=lambda role="abroad": [l1, l2] if role == "abroad" else []), \
                    mock.patch.object(state, "load", return_value={}):
                peers = ops._pool_peers(parser, "abroad")
            pk = exits.peer_key(l1, parser)
            self.assertIn(pk, peers)
            self.assertIsInstance(peers[pk], list)
            self.assertEqual(len(peers[pk]), 2)

            # Preview accepts 3rd distinct port on same domain
            pool_ids = {exits.pool_id(l1), exits.pool_id(l2)}
            res_ok = exits.preview(parser, c3, pool_ids, peers)
            self.assertEqual(len(res_ok), 1)
            self.assertFalse(res_ok[0]["in_pool"])
            self.assertIsNone(res_ok[0].get("same_peer"))

            # Preview rejects duplicate port on same domain (matched against 2nd entry in list!)
            res_dup = exits.preview(parser, c_dup_port, pool_ids, peers)
            self.assertTrue(res_dup[0]["in_pool"])
            self.assertEqual(res_dup[0]["same_peer"], exits.pool_id(l2))

            # Preview rejects same keypair on an IP address
            res_ip = exits.preview(parser, c_ip, pool_ids, peers)
            self.assertTrue(res_ip[0]["in_pool"])
            self.assertIsNotNone(res_ip[0].get("same_peer"))

            # _other_role_refuse handles list values in _pool_peers properly
            with mock.patch.object(exits, "pool_lines", side_effect=lambda role="abroad": [l1, l2] if role == "ru" else []), \
                    mock.patch.object(state, "load", return_value={}):
                # Distinct port on same domain -> allowed
                ops._other_role_refuse(parser, c3, "abroad")
                # Same port on same domain -> ConflictError with exit id string (not tuple!)
                with self.assertRaises(errors.ConflictError) as ctx:
                    ops._other_role_refuse(parser, c_dup_port, "abroad")
                self.assertEqual(ctx.exception.data["code"], "key_in_other_role")
                self.assertEqual(ctx.exception.data["exit"], exits.pool_id(l2))
                # IP with same keypair -> ConflictError
                with self.assertRaises(errors.ConflictError):
                    ops._other_role_refuse(parser, c_ip, "abroad")

    def test_install_sh_egress_add_accepts_2plus_awg_same_domain_distinct_ports_end_to_end(self):
        l1 = _awg_domain_line("vpn.example.com:51820", "Dom1")
        l2 = _awg_domain_line("vpn.example.com:51821", "Dom2")
        l3 = _awg_domain_line("vpn.example.com:51822", "Dom3")
        l_dup = _awg_domain_line("VPN.EXAMPLE.COM:51821", "Dom2Dup")
        l_ip = _awg_domain_line("198.51.100.10:51823", "IpSame")
        l_other_dom = _awg_domain_line("other.example.com:51824", "OtherDom")

        with tempfile.TemporaryDirectory() as td:
            p_path = self._extract_parser(td)
            # Extract egress_drop_ru_keys + egress_import_now + egress_add_key_now from install.sh
            with open(INSTALL_SH, encoding="utf-8") as f:
                src = f.read()
            start = src.index("egress_drop_ru_keys() {")
            end = src.index("k3_awg_first_leg() {")
            funcs = src[start:end]
            harness = os.path.join(td, "run_z3.sh")
            with open(harness, "w", encoding="utf-8") as f:
                f.write("""#!/usr/bin/env bash
set -u
EGRESS_DIR="%s"
EGRESS_UP="$EGRESS_DIR/upstream.txt"
EGRESS_UP_RU="$EGRESS_DIR/upstream-ru.txt"
EGRESS_PARSE_PY="%s"
EGRESS_MAX=20
EGRESS_NO_TEST=1
EGRESS_BOT_OFF=1
EGRESS_SKIPPED=0; EGRESS_SKIP_WHY=""; EGRESS_SKIP_CODE=""
RED=""; GREEN=""; YELLOW=""; NC=""
MARKS=""
t() { printf '%%s' "$1"; }
tf() { printf '%%s:%%s' "$1" "${2:-}"; }
k3_fold_tty() { :; }
_egr_mark() { MARKS+="$1 "; }
egress_skip_report() { :; }
egress_pool_has_awg() { grep -q '^awg://' "$EGRESS_UP" 2>/dev/null; }
egress_rebuild() { return 0; }
egress_test() { return 0; }
k3_awg_first_leg() { :; }
_egr_count() { grep -c . "$EGRESS_UP" 2>/dev/null || echo 0; }
egress_collect_links() { printf '%%s\\n' "$1"; }
%s
run_add() {
    MARKS=""
    egress_add_key_now "$1" >/dev/null
    printf 'ADDED=%%s COUNT=%%s MARKS=%%s\\n' "$EGRESS_ADDED" "$(_egr_count)" "$MARKS"
}
run_add "$L1"
run_add "$L2"
run_add "$L3"
run_add "$L_DUP"
run_add "$L_IP"
run_add "$L_OTHER"
""" % (td, p_path, funcs))
            env = dict(os.environ, L1=l1, L2=l2, L3=l3, L_DUP=l_dup, L_IP=l_ip, L_OTHER=l_other_dom)
            proc = subprocess.run(["bash", harness], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
            self.assertEqual(len(lines), 6, lines)
            # 1..3 accepted cleanly with ZERO egress_same_peer marks
            self.assertEqual(lines[0], "ADDED=1 COUNT=1 MARKS=")
            self.assertEqual(lines[1], "ADDED=1 COUNT=2 MARKS=")
            self.assertEqual(lines[2], "ADDED=1 COUNT=3 MARKS=")
            # 4..6 rejected with egress_same_peer:1
            self.assertIn("ADDED=0 COUNT=3 MARKS=egress_same_peer:1", lines[3])
            self.assertIn("ADDED=0 COUNT=3 MARKS=egress_same_peer:1", lines[4])
            self.assertIn("ADDED=0 COUNT=3 MARKS=egress_same_peer:1", lines[5])

    def test_install_sh_egress_ru_shifted_detects_same_domain_distinct_ports(self):
        """Z4: egress_ru_shifted() must compare peers --awg-dp so removing slot 1 (vpn.example.com:51820)
        and shifting slot 2 (vpn.example.com:51821) into slot 1 reports 201 (and 202)."""
        l1 = _awg_domain_line("vpn.example.com:51820", "Ru1")
        l2 = _awg_domain_line("vpn.example.com:51821", "Ru2")
        with tempfile.TemporaryDirectory() as td:
            p_path = self._extract_parser(td)
            with open(INSTALL_SH, encoding="utf-8") as f:
                src = f.read()
            start = src.index("egress_ru_shifted() {")
            end = src.index("egress_ru_apply_now() {")
            fn = src[start:end]
            old_f = os.path.join(td, "upstream-ru.txt")
            new_f = os.path.join(td, "upstream-ru-new.txt")
            same_f = os.path.join(td, "upstream-ru-same.txt")
            with open(old_f, "w", encoding="utf-8") as f:
                f.write(l1 + "\n" + l2 + "\n")
            with open(new_f, "w", encoding="utf-8") as f:
                f.write(l2 + "\n")
            with open(same_f, "w", encoding="utf-8") as f:
                f.write(l1 + "\n" + l2 + "\n")
            harness = os.path.join(td, "run_z4.sh")
            with open(harness, "w", encoding="utf-8") as f:
                f.write("""#!/usr/bin/env bash
set -u
EGRESS_UP_RU="%s"
EGRESS_PARSE_PY="%s"
EGRESS_RU_BASE=200
EGRESS_RU_MAX=32
%s
echo "SHIFTED:$(egress_ru_shifted "%s" | tr '\\n' ',')"
echo "SAME:$(egress_ru_shifted "%s" | tr '\\n' ',')"
""" % (old_f, p_path, fn, new_f, same_f))
            proc = subprocess.run(["bash", harness], capture_output=True, text=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = dict(line.split(":", 1) for line in proc.stdout.strip().splitlines() if ":" in line)
            shifted = [x for x in out["SHIFTED"].split(",") if x]
            self.assertIn("201", shifted, out)
            self.assertEqual(shifted, ["201", "202"])
            self.assertEqual(out["SAME"], "")


class SshMenuHintsAndUiContractTest(unittest.TestCase):
    def test_install_sh_has_paired_ru_en_balancing_hints(self):
        with open(INSTALL_SH, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("M_ru_GWX_BALANCE_HINT=", src)
        self.assertIn("M_en_GWX_BALANCE_HINT=", src)
        self.assertGreaterEqual(src.count("$(t GWX_BALANCE_HINT)"), 2)

    def test_exits_groups_js_csp_and_features(self):
        with open(os.path.join(STATIC, "pages", "exits-groups.js"), encoding="utf-8") as f:
            js = f.read()
        with open(os.path.join(STATIC, "pages", "exits-groups-i18n-ru.js"), encoding="utf-8") as f:
            ru = f.read()
        with open(os.path.join(STATIC, "pages", "exits-groups-i18n-en.js"), encoding="utf-8") as f:
            en = f.read()
        # Strict CSP: zero inline style attributes
        self.assertNotIn('style="', js)
        # Required features wired
        for token in ("ipBadge", "rankStatus", "least_conn", "checks.pace", "editExitDialog",
                      "mute_notify", "openSchemeViewer", "tiersSchemeSvg", "balSchemeSvg", "RU_PRESET_FIELDS"):
            self.assertIn(token, js, token)
        # o04 human status labels in both languages
        for k, want_ru, want_en in (
            ("ep.ord.st.active", "в работе", "active"),
            ("ep.ord.st.standby", "в запасе", "standby"),
            ("ep.ord.st.down", "не отвечает", "not responding"),
            ("ep.muteNotify", "Не слать пуши по этому выходу", "Mute push alerts for this exit"),
            ("ep.method.least_conn", "По оценке нагрузки", "Estimated load"),
            ("ep.pace.eco", "Экономно", "Economy"),
            ("ep.pace.smart", "Умно", "Smart"),
            ("ep.pace.fast", "Быстро", "Fast"),
            ("ep.presetRu.standard", "Стандарт", "Standard"),
            ("ep.presetRu.eco", "Экономно", "Economy"),
            ("ep.presetRu.strict", "Строго", "Strict"),
            ("ep.editBadPort", "Порт должен быть от 1 до 65535", "Port must be between 1 and 65535"),
            ("ep.schemeHoldOk", "10 мин ок", "10 min ok"),
        ):
            self.assertIn('"%s": "%s"' % (k, want_ru), ru)
            self.assertIn('"%s": "%s"' % (k, want_en), en)

    @unittest.skipUnless(shutil.which("node") is not None, "node required")
    def test_js_s3_media_url_z3_k_req_z5_ru_svg_and_p2_port_validation(self):
        """Real Node.js verification of S3 mediaUrl, Z3 K.req delegation, Z5 RU SVG localization,
        and P2 editExitDialog out-of-range port hint."""
        with open(os.path.join(STATIC, "pages", "exits-groups.js"), encoding="utf-8") as f:
            js = f.read()
        with open(os.path.join(STATIC, "pages", "exits-groups-i18n-ru.js"), encoding="utf-8") as f:
            ru_dict = f.read()
        with open(os.path.join(STATIC, "pages", "exits-groups-i18n-en.js"), encoding="utf-8") as f:
            en_dict = f.read()
        parts = "\n".join([
            jsparts.const(js, "SVG_NS"),
            jsparts.function(js, "panelReq"),
            jsparts.function(js, "mediaUrl"),
            jsparts.function(js, "svgEl"),
            jsparts.function(js, "tiersSchemeSvg"),
            jsparts.function(js, "balSchemeSvg"),
            jsparts.function(js, "splitAddr"),
            jsparts.function(js, "editExitDialog"),
        ])
        script = r"""
globalThis.window = globalThis;
%s
const D_RU = globalThis.KASKAD_I18N_ADD["exits-groups"];
%s
const D_EN = Object.assign({}, D_RU, globalThis.KASKAD_I18N_ADD_EN["exits-groups"]);
let CUR = D_RU;
const t = (k, v) => {
  let s = CUR[k] !== undefined ? CUR[k] : k;
  if (v) Object.keys(v).forEach((p) => { s = s.replace("{" + p + "}", String(v[p])); });
  return s;
};
const mkNode = (tag, a, kids) => ({
  tag, a: a || {}, kids: kids.filter((x) => x !== null && x !== undefined && x !== false),
  value: (a && a.value) || "", hidden: !!(a && a.hidden), textContent: (a && a.text) || "",
  on: {},
  addEventListener(ev, fn) { this.on[ev] = fn; },
  setAttribute(k, v) { this.a[k] = v; },
  append(...ks) { this.kids.push(...ks.filter((x) => x !== null && x !== undefined && x !== false)); },
  replaceChildren(...ks) { this.kids = ks.filter((x) => x !== null && x !== undefined && x !== false); },
  focus() {},
});
const el = (tag, a, ...kids) => mkNode(tag, a, kids);
globalThis.document = {
  createElementNS: (_ns, tag) => mkNode(tag, {}, []),
  createTextNode: (txt) => ({ text: String(txt) }),
};
const K_CALLS = [];
const K = {
  base: "/",
  lang: "ru",
  req: async (m, p, b, o) => { K_CALLS.push([m, p, b, o]); return { ok: true, via: "K.req" }; },
  openDialog: () => ({ setFoot() {}, close() {} }),
  toast: () => {},
};
const SM = () => false;
const rowOf = () => ({ id: "e-1111111111", name: "Exit 1", addr: "203.0.113.10:51820", group: "main" });
const unsavedWhy = () => "";
const exUnsaved = () => "";
const readRev = () => 1;
const reread = () => Promise.resolve();
const impact = (x) => x;
const movedText = () => "";
const exitEditReq = () => Promise.resolve({ ok: true });
const sheet = null, exForm = null, actionsLive = new Set();
const track = (x) => x;
const INPUTS = [];
const FIELDS = [];
let LAST_CA = null;
const U = {
  input: (o) => { const n = mkNode("input", { value: (o && o.value) || "" }, []); INPUTS.push(n); return n; },
  field: (lbl, inp, o) => { const h = { textContent: (o && o.hint) || "" }; const f = { lbl, inp, _hint: h }; FIELDS.push(f); return f; },
  seg: (items) => mkNode("div", {}, items),
  btn: (label) => mkNode("button", { text: label }, []),
};
const Kit = {
  confirmAction: (cfg) => { LAST_CA = cfg; return { el: mkNode("div", {}, []), refresh() {} }; },
};
%s
const collectText = (n) => {
  if (n === null || n === undefined) return "";
  if (typeof n === "string") return n;
  if (typeof n.text === "string") return n.text;
  return (n.kids || []).map(collectText).join(" | ");
};
(async () => {
  // Z3: panelReq delegates to K.req
  const z3Res = await panelReq("GET", "/api/gw/media?stage=exits", undefined, { timeout: 5000 });
  // S3: mediaUrl resolves against root and reverse-proxy prefix, rejects external schemes
  K.base = "/";
  const uRoot = mediaUrl("api/gw/media/q6-ru-hevc?v=abc123");
  K.base = "/panel";
  const uPref = mediaUrl("api/gw/media/q6-ru-hevc?v=abc123");
  const uBad1 = mediaUrl("https://evil.example/a.mp4");
  const uBad2 = mediaUrl("//evil.example/a.mp4");
  // Z5: RU SVG mini-schemes contain zero English units/phrases
  CUR = D_RU;
  const ruSvgText = [0, 1, 2].map((s) => collectText(tiersSchemeSvg(s)))
    .concat(["best_rtt", "least_conn", "even", "capacity", "weights"].map((m) => collectText(balSchemeSvg(m))))
    .join("\n");
  // P2: editExitDialog out-of-range ports show specific 1-65535 error instead of editNeedField
  editExitDialog("e-1111111111");
  const hostIn = INPUTS[0], portIn = INPUTS[1], portField = FIELDS[0];
  portIn.value = "0"; portIn.on.input();
  const ruPort0 = { dis: LAST_CA.dis(), hint: portField._hint.textContent, inv: portIn.a["aria-invalid"] };
  portIn.value = "70000"; portIn.on.input();
  const ruPort70k = { dis: LAST_CA.dis(), hint: portField._hint.textContent, inv: portIn.a["aria-invalid"] };
  portIn.value = "51820"; portIn.on.input();
  const ruPortOk = { dis: LAST_CA.dis(), hint: portField._hint.textContent, inv: portIn.a["aria-invalid"] };
  hostIn.value = ""; portIn.value = ""; portIn.on.input();
  const ruEmpty = { dis: LAST_CA.dis(), hint: portField._hint.textContent };
  CUR = D_EN;
  portIn.value = "70000"; portIn.on.input();
  const enPort70k = { dis: LAST_CA.dis(), hint: portField._hint.textContent };
  console.log(JSON.stringify({ z3Res, kCalls: K_CALLS, uRoot, uPref, uBad1, uBad2, ruSvgText, ruPort0, ruPort70k, ruPortOk, ruEmpty, enPort70k }));
})();
""" % (ru_dict, en_dict, parts)
        proc = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, encoding="utf-8", timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        # Z3 assertions
        self.assertEqual(out["z3Res"], {"ok": True, "via": "K.req"})
        self.assertEqual(len(out["kCalls"]), 1)
        self.assertEqual(out["kCalls"][0][:2], ["GET", "/api/gw/media?stage=exits"])
        # S3 mediaUrl assertions
        self.assertEqual(out["uRoot"], "/api/gw/media/q6-ru-hevc?v=abc123")
        self.assertEqual(out["uPref"], "/panel/api/gw/media/q6-ru-hevc?v=abc123")
        self.assertIsNone(out["uBad1"])
        self.assertIsNone(out["uBad2"])
        # Z5 RU SVG assertions: ZERO English units/phrases
        ru_svg = out["ruSvgText"]
        self.assertNotIn("min ok", ru_svg)
        self.assertNotIn(" ms", ru_svg)
        self.assertNotIn("Mbps", ru_svg)
        self.assertIn("10 мин ок", ru_svg)
        self.assertIn("22 мс", ru_svg)
        self.assertIn("200 Мбит/с", ru_svg)
        # P2 port-range validation assertions
        self.assertEqual(out["ruPort0"]["dis"], "Порт должен быть от 1 до 65535")
        self.assertEqual(out["ruPort0"]["hint"], "Порт должен быть от 1 до 65535")
        self.assertEqual(out["ruPort0"]["inv"], "true")
        self.assertEqual(out["ruPort70k"]["dis"], "Порт должен быть от 1 до 65535")
        self.assertEqual(out["ruPort70k"]["hint"], "Порт должен быть от 1 до 65535")
        self.assertEqual(out["ruPortOk"]["dis"], "")
        self.assertEqual(out["ruPortOk"]["hint"], "")
        self.assertEqual(out["ruPortOk"]["inv"], "false")
        self.assertEqual(out["ruEmpty"]["dis"], "Укажите новый адрес, порт или ключ")
        self.assertEqual(out["enPort70k"]["dis"], "Port must be between 1 and 65535")


if __name__ == "__main__":
    unittest.main()
