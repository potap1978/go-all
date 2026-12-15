"""Unit and Node VM tests for W1/W2 Gap-B (3.4):
1. q13(B) / [3:w2:0..2] (L1/L2): Device HWID lock (1..32 devices, SHA-256 hashed, 0o600, rate-limited last_at,
   stripping X-HWID cannot bypass a full lock, reset_user_hwids), template -> ugroup -> user limit inheritance,
   per-device quota & Subscription-Userinfo, /p/<subtoken>/sub & /p/d/<token>/sub HTTP 403 enforcement, and
   KaskadLimitsUI.renderUserInlineDrawer HWID controls.
2. q10(D) / [2:w1:3] & q14 / [3:w1:0]: MikroTik .rsc local RU-bypass (wg + accel body_ru_bypass & ru_bypass=True,
   give.js strict-ES5 checkbox) + inline Address in key (Auto | Domain | IP) segmented control in give.js.
3. q15(B) / [3:w1:1]: subrecipe client_exit_choice (v2 schema, sub-recipe.js switch), /p/<token>/keys exit_choice,
   POST /p/<token>/route constant-time auth + single-use route_nonce + soft apply, active exit in profile-title,
   and strict-ES5 Country / Exit pill selector in user.js.
"""

import base64
import json
import os
import re
import shutil
import stat
import subprocess
import unittest
from unittest import mock

from kaskad import state
from kaskad.errors import KaskadError
from kaskad.gw import limits, model, registry, subrecipe, tls
from kaskad.gw.inbounds import ipsec
from kaskad.gw.inbounds.l2tp import L2tpInbound
from kaskad.gw.inbounds.pptp import PptpInbound
from kaskad.gw.inbounds.sstp import SstpInbound
from kaskad.gw.inbounds.wg import WgInbound
from kaskad.i18n import check as i18n_check, tr
from kaskad.panel import userpage
from tests.fakes_nft import make_state
from tests.gwcase import GwCase
from tests.test_i18n_web import CYR, OWN_NAME, dictionary, holes, literals
from tests.userpage_case import HOST, UID1, UID2, PageCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))

OWNED_JS = (
    "pages/limits-api.js",
    "pages/limits-api-i18n-ru.js",
    "pages/limits-api-i18n-en.js",
    "pages/sub-recipe.js",
    "pages/sub-recipe-i18n-ru.js",
    "pages/sub-recipe-i18n-en.js",
    "give.js",
    "give-i18n-ru.js",
    "give-i18n-en.js",
    "user.js",
    "user-i18n-ru.js",
    "user-i18n-en.js",
)

OWNED_I18N_PAIRS = (
    ("pages/limits-api-i18n-ru.js", "pages/limits-api-i18n-en.js"),
    ("pages/sub-recipe-i18n-ru.js", "pages/sub-recipe-i18n-en.js"),
    ("give-i18n-ru.js", "give-i18n-en.js"),
    ("user-i18n-ru.js", "user-i18n-en.js"),
)

OWNED_PY = (
    "lib/kaskad/gw/limits.py",
    "lib/kaskad/panel/userpage.py",
    "lib/kaskad/gw/subrecipe.py",
    "lib/kaskad/gw/inbounds/wg.py",
    "lib/kaskad/gw/inbounds/accel.py",
)


def _read_static(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


def _strip_js_comments_and_strings(src):
    """Replace JS comments and string literals with spaces to check top-level syntax tokens (ES5 gate)."""
    out, i, n, prev = [], 0, len(src), ""
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
            continue
        if src.startswith("/*", i):
            end = src.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            continue
        if c == "`":
            # Keep backticks visible so ES5 gate catches template literals!
            out.append("`")
            i += 1
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append('""')
            i, prev = j + 1, "a"
            continue
        if c == "/" and prev in "(,=:[!&|?{};+-*%<>~^":
            j, klass = i + 1, False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    klass = True
                elif src[j] == "]":
                    klass = False
                elif src[j] == "/" and not klass:
                    break
                j += 1
            out.append("/r/")
            i, prev = j + 1, "a"
            continue
        out.append(c)
        if not c.isspace():
            prev = "a" if (c.isalnum() or c in "_$") else c
        i += 1
    return "".join(out)


class HwidLockAndInheritanceTest(GwCase):
    """Task 1 backend: HWID binding/lock, sanitization, SHA-256 storage, inheritance, and device quotas."""

    def setUp(self):
        super().setUp()
        st = make_state()
        st["gateway"] = {
            "enabled": True,
            "host": HOST,
            "users": [
                {"id": "u-00000001", "name": "Alice", "enabled": True},
                {"id": "u-00000002", "name": "Bob", "enabled": True},
                {"id": "u-00000003", "name": "Carol", "enabled": True},
            ],
            "devices": [
                {"id": "d-00000001", "user": "u-00000001", "name": "Phone", "tpl": "t-000001", "enabled": True,
                 "ips": {"wg": "10.77.1.2"}},
                {"id": "d-00000002", "user": "u-00000002", "name": "Laptop", "tpl": "t-000001", "enabled": True,
                 "ips": {"wg": "10.77.1.3"}},
                {"id": "d-00000003", "user": "u-00000003", "name": "Tablet", "enabled": True,
                 "ips": {"wg": "10.77.1.4"}},
            ],
            "ugroups": {
                "items": [
                    {"id": "ug-000001", "name": "Family", "users": ["u-00000001", "u-00000003"]},
                ],
            },
            "templates": [
                {"id": "t-000001", "name": "Starter"},
            ],
        }
        state.save(st)

    def test_hwid_sanitization_sha256_hashing_and_ua_hints(self):
        self.assertEqual(limits.sanitize_hwid("  AB-12\r\n\x00\x1fCD  "), "AB-12CD")
        self.assertIsNone(limits.sanitize_hwid(""))
        self.assertEqual(limits.sanitize_hwid("X" * 128), "X" * 128)
        self.assertIsNone(limits.sanitize_hwid("X" * 200))
        self.assertEqual(limits.build_ua_hint("Happ/1.9.2 (iPhone; iOS 17.5)"), "Happ · iOS")
        self.assertEqual(limits.build_ua_hint("v2RayTun/3.1 (Android 14)"), "v2RayTun · Android")
        self.assertEqual(limits.build_ua_hint("Karing/1.0 (Macintosh; macOS)"), "Karing · macOS")
        self.assertEqual(limits.build_ua_hint("HiddifyNext/2.0 (Windows NT 10.0)"), "Hiddify · Windows")
        self.assertEqual(limits.build_ua_hint("Incy/1.2 (iOS)"), "Incy · iOS")
        self.assertEqual(limits.build_ua_hint("v2rayNG/1.8.19"), "v2rayNG")
        self.assertEqual(limits.build_ua_hint("v2rayN/6.42"), "v2rayN")
        self.assertEqual(limits.build_ua_hint("Streisand/1.4"), "Streisand")
        self.assertEqual(limits.build_ua_hint("Shadowrocket/2.2.48"), "Shadowrocket")
        self.assertEqual(limits.build_ua_hint("FlClash/0.8 (Linux)"), "FlClash · Linux")
        self.assertEqual(limits.build_ua_hint("CustomEvilUA/<script>alert(1)</script>"), "Client")

        raw_secret_hwid = "RAW-SECRET-DEVICE-UUID-9988776655"
        raw_evil_ua = "Happ/2.0 SECRET_UA_TOKEN_XYZ (iOS)"
        limits.set_user_limits("u-00000001", {"hwid_limit": 2}, now=1000)
        res = limits.check_and_bind_hwid("u-00000001", raw_secret_hwid, raw_ua=raw_evil_ua, now=1010)
        self.assertEqual(res, {"allowed": True, "bound": 1, "limit": 2})

        p = limits.limits_path()
        mode = stat.S_IMODE(os.stat(p).st_mode)
        self.assertEqual(mode, 0o600)
        with open(p, encoding="utf-8") as f:
            disk_raw = f.read()
        self.assertNotIn(raw_secret_hwid, disk_raw)
        self.assertNotIn("SECRET_UA_TOKEN_XYZ", disk_raw)
        doc = json.loads(disk_raw)
        hwids = doc["users"]["u-00000001"]["hwids"]
        self.assertEqual(len(hwids), 1)
        self.assertEqual(len(hwids[0]["id"]), 24)
        self.assertRegex(hwids[0]["id"], r"^[0-9a-f]{24}$")
        self.assertEqual(hwids[0]["hint"], "Happ · iOS")
        self.assertEqual(hwids[0]["masked"], "RAWS…655")

    def test_check_and_bind_hwid_off_vs_enforced_rate_limit_and_reset(self):
        # Unlimited / off (0 or None): never blocks
        r0 = limits.check_and_bind_hwid("u-00000001", "DEV-ONE-1111", raw_ua="Happ/1.0", now=1000)
        self.assertEqual(r0, {"allowed": True, "bound": 0, "limit": 0})

        limits.set_user_limits("u-00000001", {"hwid_limit": 2}, now=1000)
        # Missing X-HWID while slots are still open (< limit): allowed without binding garbage
        r_empty_open = limits.check_and_bind_hwid("u-00000001", "", raw_ua="Happ/1.0", now=1005)
        self.assertEqual(r_empty_open, {"allowed": True, "bound": 0, "limit": 2})

        # Bind device 1
        r1 = limits.check_and_bind_hwid("u-00000001", "DEV-ALPHA-111111", raw_ua="Happ/1.0 (iOS)", now=1010)
        self.assertEqual(r1, {"allowed": True, "bound": 1, "limit": 2})

        # Repeat device 1 within 300s -> allowed without disk rewrite
        with mock.patch.object(limits, "_save_store_direct") as save_spy:
            r1_fast = limits.check_and_bind_hwid("u-00000001", "DEV-ALPHA-111111", raw_ua="Happ/1.0 (iOS)", now=1150)
            self.assertEqual(r1_fast, {"allowed": True, "bound": 1, "limit": 2})
            save_spy.assert_not_called()

        # Repeat device 1 after >300s -> updates last_at on disk
        r1_later = limits.check_and_bind_hwid("u-00000001", "DEV-ALPHA-111111", raw_ua="Happ/1.0 (iOS)", now=1400)
        self.assertEqual(r1_later, {"allowed": True, "bound": 1, "limit": 2})
        info = limits.get_user_limits("u-00000001", now=1400)
        self.assertEqual(info["hwids"][0]["last_at"], 1400)

        # Bind device 2 (reaches limit=2)
        r2 = limits.check_and_bind_hwid("u-00000001", "DEV-BRAVO-222222", raw_ua="v2RayTun/3.0 (Android)", now=1410)
        self.assertEqual(r2, {"allowed": True, "bound": 2, "limit": 2})

        # Device 3 -> rejected!
        r3 = limits.check_and_bind_hwid("u-00000001", "DEV-CHARLIE-3333", raw_ua="Karing/1.0", now=1420)
        self.assertEqual(r3, {"allowed": False, "reason": "hwid_limit", "bound": 2, "limit": 2})

        # Stripping X-HWID when bound >= limit MUST ALSO be rejected (no header-strip bypass!)
        r_strip = limits.check_and_bind_hwid("u-00000001", "", raw_ua="curl/8.0", now=1425)
        self.assertEqual(r_strip, {"allowed": False, "reason": "hwid_limit", "bound": 2, "limit": 2})

        # Reset clears bound HWIDs and unblocks Device 3
        after_reset = limits.reset_user_hwids("u-00000001", now=1430)
        self.assertEqual(after_reset["hwids"], [])
        self.assertEqual(after_reset["hwid_bound"], 0)
        r3_ok = limits.check_and_bind_hwid("u-00000001", "DEV-CHARLIE-3333", raw_ua="Karing/1.0", now=1440)
        self.assertEqual(r3_ok, {"allowed": True, "bound": 1, "limit": 2})

    def test_template_ugroup_user_inheritance_device_quota_and_group_summary(self):
        st = state.load()
        gib = 1024 ** 3
        limits.set_template_limits("t-000001", {
            "quota_bytes": 50 * gib,
            "period": "week",
            "max_ips": 2,
            "hwid_limit": 1,
        }, now=2000)
        limits.set_group_limits("ug-000001", {
            "quota_bytes": 120 * gib,
            "hwid_limit": 3,
        }, now=2000)

        # Alice (u-00000001) is in ug-000001 and has device from t-000001:
        # ugroup overrides template for quota_bytes & hwid_limit; max_ips falls back to template!
        u1 = limits.get_user_limits("u-00000001", st=st, now=2000)
        self.assertEqual(u1["quota_bytes"], 120 * gib)
        self.assertEqual(u1["hwid_limit"], 3)
        self.assertEqual(u1["max_ips"], 2)
        self.assertEqual(u1["inherited_from"], "ugroup")

        # Bob (u-00000002) has no ugroup, device from t-000001 -> inherits from template
        u2 = limits.get_user_limits("u-00000002", st=st, now=2000)
        self.assertEqual(u2["quota_bytes"], 50 * gib)
        self.assertEqual(u2["hwid_limit"], 1)
        self.assertEqual(u2["max_ips"], 2)
        self.assertEqual(u2["inherited_from"], "template")

        # Inherited hwid_limit=1 on Bob is enforced without explicit user record!
        self.assertTrue(limits.check_and_bind_hwid("u-00000002", "BOB-PHONE-001", now=2010)["allowed"])
        self.assertFalse(limits.check_and_bind_hwid("u-00000002", "BOB-PAD-002", now=2015)["allowed"])

        # Explicit user limit overrides group/template
        limits.set_user_limits("u-00000001", {
            "quota_bytes": 200 * gib,
            "max_ips": 5,
            "hwid_limit": 2,
        }, now=2020)
        u1_own = limits.get_user_limits("u-00000001", st=st, now=2020)
        self.assertEqual(u1_own["quota_bytes"], 200 * gib)
        self.assertEqual(u1_own["max_ips"], 5)
        self.assertEqual(u1_own["hwid_limit"], 2)
        self.assertIsNone(u1_own["inherited_from"])

        # Per-device quota & Subscription-Userinfo
        limits.set_device_limits("d-00000001", {"quota_bytes": 15 * gib}, now=2025)
        d1 = limits.get_device_limits("d-00000001")
        self.assertEqual(d1["quota_bytes"], 15 * gib)
        uinfo_dev = limits.subscription_userinfo("u-00000001", st=st, now=2030, dev_id="d-00000001")
        self.assertIn("total=%d" % (15 * gib), uinfo_dev)

        # Group traffic summary
        gsum = limits.group_traffic_summary(st, "ug-000001", now=2030)
        self.assertEqual(gsum["group"]["id"], "ug-000001")
        self.assertEqual(gsum["group"]["user_count"], 2)
        self.assertEqual(gsum["quota_bytes"], 120 * gib)
        self.assertEqual(len(gsum["members"]), 2)


class UserpageHwidAndExitChoiceTest(PageCase):
    """Tasks 1 & 3 HTTP routes on /p/: HWID 403 enforcement, subrecipe client_exit_choice, and /p/<token>/route."""

    def test_sub_and_dev_sub_enforce_hwid_403_and_preserve_404_for_unknown_or_bot(self):
        userpage.sub_enable(UID1)
        sub_tok = userpage._stored_sub_tokens()[UID1]
        userpage.dev_sub_enable("d-00000001")
        dev_tok = userpage._stored_dev_sub_tokens()["d-00000001"]
        limits.set_user_limits(UID1, {"hwid_limit": 1}, now=3000)

        # Unknown token -> 404 (never leaks 403 or timing)
        bad_tok = "A" * 43
        r_unknown = self.call("GET", "/p/%s/sub" % bad_tok, headers={"x-hwid": "DEV-1", "user-agent": "Happ/1.9"})
        self.assertEqual(r_unknown.status, 404)

        # Link preview bot -> 404 without binding HWID
        r_bot = self.call("GET", "/p/%s/sub" % sub_tok, headers={
            "x-hwid": "BOT-HWID-999",
            "user-agent": "TelegramBot (like TwitterBot)",
        })
        self.assertEqual(r_bot.status, 404)
        self.assertEqual(limits.get_user_limits(UID1)["hwid_bound"], 0)

        # First real client binds HWID and receives 200
        r_ok1 = self.call("GET", "/p/%s/sub" % sub_tok, headers={
            "x-hwid": "IPHONE-HWID-0001",
            "user-agent": "Happ/1.9.2 (iOS)",
        })
        self.assertEqual(r_ok1.status, 200)
        self.assertEqual(limits.get_user_limits(UID1)["hwid_bound"], 1)

        # Same client refreshes -> 200
        r_ok1_again = self.call("GET", "/p/%s/sub" % sub_tok, headers={
            "x-hwid": "IPHONE-HWID-0001",
            "user-agent": "Happ/1.9.2 (iOS)",
        })
        self.assertEqual(r_ok1_again.status, 200)

        # Second distinct device -> 403 Forbidden with empty body, x-hwid-limit, and announce
        r_lock = self.call("GET", "/p/%s/sub" % sub_tok, headers={
            "x-hwid": "IPAD-HWID-0002",
            "user-agent": "v2RayTun/3.0 (iOS)",
        })
        self.assertEqual(r_lock.status, 403)
        self.assertEqual(r_lock.body, b"")
        self.assertEqual(r_lock.headers.get("x-hwid-limit"), "1")
        ann = r_lock.headers.get("announce", "")
        self.assertTrue(ann.startswith("base64:"))
        self.assertEqual(base64.b64decode(ann[len("base64:"):]).decode("utf-8"), tr("panel.api.hwidLimitReached"))

        # Missing X-HWID header when full -> 403 (cannot bypass by stripping header)
        r_strip = self.call("GET", "/p/%s/sub" % sub_tok, headers={"user-agent": "Happ/1.9.2 (iOS)"})
        self.assertEqual(r_strip.status, 403)

        # Per-device subscription (/p/d/<token>/sub) honours the same HWID binding (including X-Device-ID fallback)
        r_dev_ok = self.call("GET", "/p/d/%s/sub" % dev_tok, headers={
            "x-device-id": "IPHONE-HWID-0001",
            "user-agent": "Happ/1.9.2 (iOS)",
        })
        self.assertEqual(r_dev_ok.status, 200)
        r_dev_lock = self.call("GET", "/p/d/%s/sub" % dev_tok, headers={
            "x-device-id": "ANDROID-HWID-0003",
            "user-agent": "v2RayTun/3.0 (Android)",
        })
        self.assertEqual(r_dev_lock.status, 403)
        self.assertEqual(r_dev_lock.headers.get("x-hwid-limit"), "1")

    def test_subrecipe_client_exit_choice_validation_and_soft_read(self):
        v1 = subrecipe.validate({"rows": [{"kind": "wg"}], "client_exit_choice": False}, "user")
        self.assertEqual(v1["v"], 1)
        self.assertNotIn("client_exit_choice", v1)
        self.assertEqual(sorted(subrecipe.read(v1).keys()), ["ordered", "pairs", "rows", "skipped", "title"])

        v2 = subrecipe.validate({"rows": [{"kind": "wg"}], "client_exit_choice": True}, "user")
        self.assertEqual(v2["v"], 2)
        self.assertIs(v2["client_exit_choice"], True)
        self.assertIs(subrecipe.read(v2)["client_exit_choice"], True)

        for bad in ("true", 1, [], {}):
            with self.assertRaises(KaskadError) as ctx:
                subrecipe.validate({"rows": [{"kind": "wg"}], "client_exit_choice": bad}, "user")
            self.assertEqual(ctx.exception.data.get("field"), "client_exit_choice")

    def test_userpage_keys_exit_choice_route_switch_and_sub_profile_title(self):
        tok = self.token(UID1)
        userpage.sub_enable(UID1)
        sub_tok = userpage._stored_sub_tokens()[UID1]

        # Configure exit groups (two active foreign groups + one internal role="ru" group)
        st = state.load()
        st["gateway"]["exit_policy"] = {
            "default_group": "g-f10001",
            "groups": [
                {"id": "g-f10001", "name": "Finland", "exits": ["e-1111111111"]},
                {"id": "g-de0002", "name": "Germany", "exits": ["e-2222222222"]},
                {"id": "g-ab0003", "name": "RU Internal", "role": "ru", "exits": []},
            ],
        }
        state.save(st)

        # Disabled by default: no exit_choice in /keys, and /route refuses with 403
        doc_off = self.keys_json(tok)
        self.assertNotIn("exit_choice", doc_off)

        # Enable client_exit_choice on user's subscription recipe
        st = state.load()
        u = model.find_user(st, UID1)
        u.setdefault("cfg", {})["sub"] = {"own": subrecipe.validate({
            "title": "Alice VPN",
            "rows": [{"kind": "wg"}],
            "client_exit_choice": True,
        }, "user")}
        state.save(st)

        doc_on = self.keys_json(tok, headers={"x-kaskad-lang": "en"})
        self.assertIn("exit_choice", doc_on)
        ec = doc_on["exit_choice"]
        self.assertIs(ec["enabled"], True)
        self.assertEqual(ec["current"], "inherit")
        opt_ids = [o["id"] for o in ec["options"]]
        self.assertIn("g-f10001", opt_ids)
        self.assertIn("g-de0002", opt_ids)
        self.assertEqual(opt_ids[0], "inherit")
        self.assertNotIn("g-ab0003", opt_ids)

        # Wrong nonce -> 409
        r_bad_nonce = self.call("POST", "/p/%s/route" % tok, body={
            "target": "g-de0002",
            "route_nonce": "0" * 32,
        })
        self.assertEqual(r_bad_nonce.status, 409)

        # Internal RU group or unknown target -> 400 + rotated route_nonce
        r_bad_target = self.call("POST", "/p/%s/route" % tok, body={
            "target": "g-ab0003",
            "route_nonce": ec["route_nonce"],
        })
        self.assertEqual(r_bad_target.status, 400)
        next_nonce = json.loads(r_bad_target.body.decode("utf-8"))["route_nonce"]

        # Switch to Germany (g-de0002) -> 200, updates user route in state, returns fresh route_nonce
        r_sw = self.call("POST", "/p/%s/route" % tok, body={
            "target": "g-de0002",
            "route_nonce": next_nonce,
        })
        self.assertEqual(r_sw.status, 200, r_sw.body)
        sw_js = json.loads(r_sw.body.decode("utf-8"))
        self.assertEqual(sw_js["current"], "g-de0002")
        self.assertTrue(sw_js["route_nonce"])
        self.assertNotEqual(sw_js["route_nonce"], next_nonce)

        st_after = state.load()
        u_after = model.find_user(st_after, UID1)
        self.assertEqual((u_after.get("route") or {}).get("via"), "group:g-de0002")

        # Replaying spent nonce -> 409
        r_replay = self.call("POST", "/p/%s/route" % tok, body={
            "target": "inherit",
            "route_nonce": next_nonce,
        })
        self.assertEqual(r_replay.status, 409)

        # GET /p/<subtoken>/sub appends active exit group title ("Germany") to profile-title
        r_sub = self.call("GET", "/p/%s/sub" % sub_tok, headers={"user-agent": "Happ/1.9.2 (iOS)"})
        self.assertEqual(r_sub.status, 200)
        pt_hdr = r_sub.headers.get("profile-title", "")
        self.assertTrue(pt_hdr.startswith("base64:"))
        pt_decoded = base64.b64decode(pt_hdr[len("base64:"):]).decode("utf-8")
        self.assertEqual(pt_decoded, "Alice VPN · Germany")

        # Switch back to inherit ("Auto") -> 200
        r_inh = self.call("POST", "/p/%s/route" % tok, body={
            "target": "inherit",
            "route_nonce": sw_js["route_nonce"],
        })
        self.assertEqual(r_inh.status, 200)
        u_inh = model.find_user(state.load(), UID1)
        self.assertIn(u_inh.get("route"), (None, "inherit"))


class MikrotikRuBypassInboundTest(GwCase):
    """Task 2 backend: wg.py and accel.py attach body_ru_bypass on MikroTik .rsc and accept ru_bypass=True."""

    def test_wg_and_accel_mikrotik_rsc_include_body_ru_bypass_and_ru_bypass_flag(self):
        wg = WgInbound()
        dev = {
            "id": "d-00000010",
            "user": "u-00000001",
            "name": "MikroTik Home",
            "platform": "mikrotik",
            "enabled": True,
            "login": "mikrotik-home",
            "ips": {"wg": "10.77.1.10", "ppp": "10.77.4.10"},
            "access": ["wg", "l2tp", "sstp", "pptp"],
        }
        st = {
            "gateway": {
                "enabled": True,
                "host": "203.0.113.10",
                "net": {"base": "10.77.0.0/16", "dns": "10.77.0.1"},
                "users": [{"id": "u-00000001", "name": "Alice", "enabled": True}],
                "devices": [dev],
                "inbounds": {
                    "wg": {
                        "enabled": True,
                        "port": 51820,
                        "subnet": "10.77.1.0/24",
                        "pub": "SERVERPUBKEY12345678901234567890123456789012=",
                    },
                    "l2tp": {"enabled": True, "subnet": "10.77.4.0/24"},
                    "sstp": {"enabled": True, "port": 4443, "subnet": "10.77.6.0/24"},
                    "pptp": {"enabled": True, "subnet": "10.77.5.0/24"},
                },
            }
        }
        sec = {
            "wg.server.private": "SERVERPRIVKEY1234567890123456789012345678901=",
            "dev.d-00000010.wg.private": "CLIENTPRIVKEY1234567890123456789012345678901=",
            "dev.d-00000010.wg.psk": "CLIENTPSKKEY12345678901234567890123456789012=",
            "dev.d-00000010.password": "Passw0rd123456",
            "dev.d-00000010.pptp.password": "PptpPass123456",
            ipsec.PSK: "IPSECPSK1234567890",
            tls.CRT: "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n",
        }

        wg_out = wg.issue(st, sec, dev, os="mikrotik")
        wg_rsc = next(it for it in wg_out["items"] if (it.get("filename") or "").endswith(".rsc"))
        self.assertIn("body_ru_bypass", wg_rsc)
        self.assertNotEqual(wg_rsc["body"], wg_rsc["body_ru_bypass"])
        self.assertIn("address-list", wg_rsc["body_ru_bypass"])

        wg_direct_ru = wg.issue(st, sec, dev, os="mikrotik", ru_bypass=True)
        wg_rsc_on = next(it for it in wg_direct_ru["items"] if (it.get("filename") or "").endswith(".rsc"))
        self.assertEqual(wg_rsc_on["body"], wg_rsc["body_ru_bypass"])

        for cls in (L2tpInbound, SstpInbound, PptpInbound):
            ad = cls()
            out = ad.issue(st, sec, dev, os="mikrotik")
            rsc = next(it for it in out["items"] if (it.get("filename") or "").endswith(".rsc"))
            self.assertIn("body_ru_bypass", rsc, ad.kind)
            self.assertNotEqual(rsc["body"], rsc["body_ru_bypass"], ad.kind)
            self.assertIn("address-list", rsc["body_ru_bypass"], ad.kind)
            rsc_on = ad.routeros(st, dev, {
                "device": dev["id"],
                "host": "203.0.113.10", "port": 4443 if ad.kind == "sstp" else 0,
                "login": "mikrotik-home-pptp" if ad.kind == "pptp" else "mikrotik-home",
                "password": "PptpPass123456" if ad.kind == "pptp" else "Passw0rd123456",
                "psk": "IPSECPSK1234567890" if ad.kind == "l2tp" else "",
                "dns": "10.77.0.1",
            }, ru_bypass=True)
            self.assertEqual(rsc_on["body"], rsc["body_ru_bypass"], ad.kind)


class StaticQualityAndNodeVmTest(unittest.TestCase):
    """Static CSP / ES5 / i18n parity gates + Node VM tests for give.js, limits-api.js, sub-recipe.js, and user.js."""

    def test_static_csp_es5_i18n_parity_and_no_cyrillic_gates(self):
        # 1. Zero raw Cyrillic in owned Python files
        for rel in OWNED_PY:
            full = os.path.join(ROOT, rel)
            hits = i18n_check.cyrillic_strings(full)
            self.assertEqual(hits, [], "%s has raw Cyrillic literals: %r" % (rel, hits))

        # 2. CSP & forbidden DOM patterns across all 12 owned JS files
        for rel in OWNED_JS:
            src = _read_static(rel)
            self.assertNotIn("innerHTML", src, rel)
            self.assertNotIn("outerHTML", src, rel)
            self.assertNotIn("insertAdjacentHTML", src, rel)
            self.assertIsNone(re.search(r"<style\b", src, re.I), rel)
            self.assertIsNone(re.search(r"\bstyle\s*=", src, re.I), rel)
        for strict_no_cssom in ("pages/limits-api.js", "user.js"):
            self.assertNotIn(".style.", _read_static(strict_no_cssom), strict_no_cssom)

        # 3. Strict ES5 check on give.js and user.js + node --check on all 12 files
        for es5_rel in ("give.js", "user.js"):
            stripped = _strip_js_comments_and_strings(_read_static(es5_rel))
            self.assertIsNone(re.search(r"\b(?:const|let)\b", stripped), "%s uses const/let" % es5_rel)
            self.assertNotIn("=>", stripped, "%s uses arrow function" % es5_rel)
            self.assertNotIn("`", stripped, "%s uses template literal" % es5_rel)

        if HAS_NODE:
            for rel in OWNED_JS:
                proc = subprocess.run(
                    ["node", "--check", os.path.join(STATIC, rel)],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, "%s failed node --check: %s" % (rel, proc.stderr))

        # 4. Zero Cyrillic string literals in non-RU JS files (allowing pre-existing PLATFORM_SUFFIX regex in give.js)
        for code_rel in ("pages/limits-api.js", "pages/sub-recipe.js", "give.js", "user.js"):
            bad = [
                (ln, lit) for ln, lit in literals(_read_static(code_rel))
                if CYR.search(lit) and not (code_rel == "give.js" and "iPhone и iPad" in lit)
            ]
            self.assertEqual(bad, [], "%s contains Cyrillic literals: %r" % (code_rel, bad))

        # 5. 100% RU/EN dictionary key & {placeholder} parity + zero Cyrillic in EN values
        for ru_rel, en_rel in OWNED_I18N_PAIRS:
            ru_dict = dictionary(ru_rel)
            en_dict = dictionary(en_rel)
            self.assertEqual(sorted(set(ru_dict) - set(en_dict)), [], "missing in %s" % en_rel)
            self.assertEqual(sorted(set(en_dict) - set(ru_dict)), [], "extra in %s" % en_rel)
            for k, ru_val in ru_dict.items():
                en_val = en_dict[k]
                self.assertEqual(holes(ru_val), holes(en_val), "%s key %s placeholder mismatch" % (en_rel, k))
                if k not in OWN_NAME:
                    self.assertIsNone(CYR.search(en_val), "%s key %s has Cyrillic: %r" % (en_rel, k, en_val))

    @unittest.skipUnless(HAS_NODE, "node is required for JS VM execution")
    def test_give_js_mikrotik_ru_bypass_and_inline_addr_mode_in_node(self):
        script = r"""
const fs = require("fs");
const path = require("path");
const STATIC = process.env.STATIC_DIR;

class Node_ {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = {};
    this.on = {};
    this.hidden = false;
    this._text = "";
    this.className = "";
    this.style = {};
    this.checked = false;
    this.disabled = false;
  }
  get classList() {
    const n = this;
    return {
      contains: (c) => (" " + n.className + " ").indexOf(" " + c + " ") >= 0,
      toggle: (c, on) => {
        const has = (" " + n.className + " ").indexOf(" " + c + " ") >= 0;
        if (on && !has) n.className = (n.className + " " + c).trim();
        if (!on && has) n.className = (" " + n.className + " ").replace(" " + c + " ", " ").trim();
      },
      add: (c) => { if (!this.contains(c)) n.className = (n.className + " " + c).trim(); }
    };
  }
  appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; }
  get firstChild() { return this.children[0] || null; }
  setAttribute(k, v) { if (k === "class") this.className = String(v); else this.attrs[k] = String(v); }
  getAttribute(k) { return k === "class" ? this.className : (k in this.attrs ? this.attrs[k] : null); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(ev, fn) { (this.on[ev] = this.on[ev] || []).push(fn); }
  removeEventListener() {}
  select() {}
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      if (sel.startsWith('[data-gk="')) {
        const val = sel.slice(10, -2);
        return n.getAttribute && n.getAttribute("data-gk") === val;
      }
      if (sel.startsWith('[data-gk^="')) {
        const val = sel.slice(11, -2);
        const g = n.getAttribute && n.getAttribute("data-gk");
        return typeof g === "string" && g.startsWith(val);
      }
      return false;
    };
    const walk = (n) => { for (const c of n.children || []) { if (match(c)) out.push(c); walk(c); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  click() {
    if (this.tagName === "INPUT" && this.getAttribute("type") === "checkbox") {
      this.checked = !this.checked;
      for (const fn of (this.on.change || [])) fn({ target: this, stopPropagation() {}, preventDefault() {} });
      return;
    }
    for (const fn of (this.on.click || [])) fn({ target: this, stopPropagation() {}, preventDefault() {} });
  }
}

let copied = [];
const doc = new Node_("document");
doc.body = new Node_("body");
doc.documentElement = new Node_("html");
doc.createElement = (t) => new Node_(t);
doc.createElementNS = (ns, t) => new Node_(t);
doc.createTextNode = (s) => { const n = new Node_("#text"); n._text = String(s); return n; };
doc.execCommand = () => true;

global.window = global;
global.document = doc;
Object.defineProperty(global, "navigator", {
  value: { clipboard: { writeText: (txt) => { copied.push(txt); return Promise.resolve(); } } },
  configurable: true,
});
global.URL = { createObjectURL: () => "blob:1", revokeObjectURL: () => {} };
global.Blob = function(parts) { this.parts = parts; };

eval(fs.readFileSync(path.join(STATIC, "give-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "give-i18n-en.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "give.js"), "utf8"));

// 1) MikroTik .rsc RU-bypass checkbox test
let ruToggled = [];
const g1 = window.KaskadGive.mount({
  viewer: "admin",
  lang: "ru",
  onRuBypass: (on) => ruToggled.push(on),
});
g1.set({
  kind: "wg",
  os: "mikrotik",
  available: ["wg"],
  items: [
    {
      format: "conf",
      title: "rsc",
      filename: "kaskad-wg.rsc",
      body: "/interface wireguard add name=wg0 # DEFAULT",
      body_ru_bypass: "/interface wireguard add name=wg0\n/ip firewall address-list add list=ru_direct address=77.88.0.0/18",
      notes: []
    }
  ],
  install: { supported: true, builtin: true, apps: [] },
  support: { level: "native", levels: { wg: "native" } },
  alternatives: []
});
const cb = g1.el.querySelector('[data-gk="rubypass"]');
if (!cb) throw new Error("Missing MikroTik rubypass checkbox");
g1.el.querySelector('[data-gk="cmd"]').click();
if (!copied[copied.length - 1].includes("# DEFAULT")) throw new Error("Expected default .rsc before toggle");

cb.click(); // toggle ON
const cbAfterOn = g1.el.querySelector('[data-gk="rubypass"]');
if (!cbAfterOn || !cbAfterOn.checked) throw new Error("Expected rubypass checkbox to stay checked");
g1.el.querySelector('[data-gk="cmd"]').click();
if (!copied[copied.length - 1].includes("ru_direct")) throw new Error("Expected body_ru_bypass after toggle ON");
if (JSON.stringify(ruToggled) !== "[true]") throw new Error("Expected onRuBypass(true)");

// 2) Inline Address in key: Auto | Domain | IP test
let addrModes = [];
const g2 = window.KaskadGive.mount({
  viewer: "person",
  lang: "en",
  onAddrMode: (m) => addrModes.push(m),
});
g2.set({
  kind: "vless",
  os: "ios",
  available: ["vless"],
  endpoints: { domain: "vpn.example.com", ip: "203.0.113.77" },
  items: [
    {
      format: "link",
      title: "link",
      body: "vless://11111111-2222-3333-4444-555555555555@vpn.example.com:443?security=reality&sni=example.com#Test",
      filename: "",
      notes: []
    }
  ],
  install: { supported: true, builtin: false, apps: [{ id: "happ", name: "Happ", formats: ["link"], urls: [] }] },
  support: { level: "native", levels: { vless: "native" } },
  alternatives: []
});
const ipBtn = g2.el.querySelector('[data-gk="amode:ip"]');
if (!ipBtn) throw new Error("Missing amode:ip chip");
ipBtn.click();
const copyVlessBtn = g2.el.querySelector('[data-gk="copykey"]') || g2.el.querySelector('[data-gk="item:link"]');
if (!copyVlessBtn) throw new Error("Missing vless copy button");
copyVlessBtn.click();
const lastCopy = copied[copied.length - 1];
if (!lastCopy.includes("@203.0.113.77:443?security=reality&sni=example.com")) {
  throw new Error("Expected host rewritten to IP while keeping SNI intact, got: " + lastCopy);
}
if (JSON.stringify(addrModes) !== '["ip"]') throw new Error("Expected onAddrMode('ip')");
console.log("GIVE_OK");
"""
        env = dict(os.environ, STATIC_DIR=STATIC)
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, env=env, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("GIVE_OK", proc.stdout)

    @unittest.skipUnless(HAS_NODE, "node is required for JS VM execution")
    def test_limits_drawer_subrecipe_switch_and_user_exit_pills_in_node(self):
        script = r"""
const fs = require("fs");
const path = require("path");
const STATIC = process.env.STATIC_DIR;

class Node_ {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = {};
    this.on = {};
    this.hidden = false;
    this._text = "";
    this.className = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
  }
  get classList() {
    const n = this;
    return {
      contains: (c) => (" " + n.className + " ").indexOf(" " + c + " ") >= 0,
      toggle: (c, on) => {
        const has = (" " + n.className + " ").indexOf(" " + c + " ") >= 0;
        const want = on === undefined ? !has : !!on;
        if (want && !has) n.className = (n.className + " " + c).trim();
        if (!want && has) n.className = (" " + n.className + " ").replace(" " + c + " ", " ").trim();
      },
      add: (c) => { if ((" " + n.className + " ").indexOf(" " + c + " ") < 0) n.className = (n.className + " " + c).trim(); },
      remove: (c) => { n.className = (" " + n.className + " ").replace(" " + c + " ", " ").trim(); }
    };
  }
  appendChild(c) { if (!c) return c; if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; }
  get firstChild() { return this.children[0] || null; }
  setAttribute(k, v) { if (k === "class") this.className = String(v); else this.attrs[k] = String(v); }
  getAttribute(k) { return k === "class" ? this.className : (k in this.attrs ? this.attrs[k] : null); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(ev, fn) { (this.on[ev] = this.on[ev] || []).push(fn); }
  focus() {}
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      const mAttrVal = sel.match(/^\[([a-z0-9_-]+)="([^"]+)"\]$/i);
      if (mAttrVal) return n.getAttribute && n.getAttribute(mAttrVal[1]) === mAttrVal[2];
      const mAttr = sel.match(/^\[([a-z0-9_-]+)\]$/i);
      if (mAttr) return n.getAttribute && n.getAttribute(mAttr[1]) !== null;
      if (sel.startsWith(".")) return n.classList && n.classList.contains(sel.slice(1));
      return false;
    };
    const walk = (n) => { for (const c of n.children || []) { if (match(c)) out.push(c); walk(c); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  click() {
    if (this.tagName === "INPUT" && this.getAttribute("type") === "checkbox") {
      this.checked = !this.checked;
      for (const fn of (this.on.change || [])) fn({ target: this, isTrusted: true });
      return;
    }
    for (const fn of (this.on.click || [])) fn({ target: this, isTrusted: true, preventDefault() {}, stopPropagation() {} });
  }
}

const byId = {};
const doc = new Node_("document");
doc.documentElement = new Node_("html");
doc.documentElement.setAttribute("lang", "ru");
doc.createElement = (t) => new Node_(t);
doc.createElementNS = (ns, t) => new Node_(t);
doc.createTextNode = (s) => { const n = new Node_("#text"); n._text = String(s); return n; };
doc.getElementById = (id) => byId[id] || null;
doc.querySelector = (sel) => {
  if (sel === 'meta[name="kaskad-nonce"]') { const m = new Node_("meta"); m.setAttribute("content", "N".repeat(32)); return m; }
  if (sel === 'meta[name="kaskad-os"]') { const m = new Node_("meta"); m.setAttribute("content", "ios"); return m; }
  if (sel === 'meta[name="kaskad-state"]') { const m = new Node_("meta"); m.setAttribute("content", "ok"); return m; }
  return doc.documentElement.querySelector(sel);
};
doc.querySelectorAll = (sel) => doc.documentElement.querySelectorAll(sel);

global.window = global;
global.document = doc;
global.navigator = { maxTouchPoints: 0 };
global.location = { pathname: "/p/" + "T".repeat(43), protocol: "https:", origin: "https://vpn.example.com" };
global.DOMParser = function() {};

// A) Test KaskadLimitsUI.renderUserInlineDrawer HWID selector + Reset HWID API call
eval(fs.readFileSync(path.join(STATIC, "pages/limits-api-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "pages/limits-api.js"), "utf8"));
const limDict = window.KASKAD_I18N_ADD["limits-api"];
const apiCalls = [];
const drawerHost = new Node_("div");
window.KaskadLimitsUI.renderUserInlineDrawer(drawerHost, {
  id: "u-00000001",
  name: "Alice",
  used_bytes: 1073741824,
  quota_bytes: 0,
  hwid_limit: 1,
  inherited_from: "ugroup",
  hwids: [{ id: "abcdef0123456789abcdef01", hint: "Happ · iOS", masked: "A1B2…9F" }]
}, {
  t: (k, v) => {
    let s = limDict[k] || k;
    if (v) Object.keys(v).forEach((p) => { s = s.replace("{" + p + "}", v[p]); });
    return s;
  },
  fetch: (method, url, body) => {
    apiCalls.push({ method, url, body });
    return Promise.resolve({ ok: true, hwids: [] });
  }
});
if (!drawerHost.textContent.includes("Happ · A1B2…9F")) throw new Error("Expected HWID client badge in drawer, got: " + drawerHost.textContent);
if (!drawerHost.textContent.includes(limDict["lim.inhGroup"])) throw new Error("Expected group inheritance badge");
const resetBtn = drawerHost.querySelector('[data-hwid-reset="1"]');
if (!resetBtn) throw new Error("Missing HWID reset button");
resetBtn.click();
if (!apiCalls.some((c) => c.method === "POST" && c.url === "/api/gw/users/u-00000001/hwid-reset")) {
  throw new Error("Expected POST /api/gw/users/u-00000001/hwid-reset, got: " + JSON.stringify(apiCalls));
}

// B) Test sub-recipe.js editor client_exit_choice switch
eval(fs.readFileSync(path.join(STATIC, "pages/sub-recipe-i18n-ru.js"), "utf8"));
const srParts = {};
const mkEl = (tag, attrs, ...kids) => {
  const n = new Node_(tag);
  n.style = {};
  n.replaceChildren = (...cs) => { n.children = []; cs.forEach((c) => { if (c != null && c !== false) n.appendChild(typeof c === "string" ? doc.createTextNode(c) : c); }); };
  if (attrs) Object.keys(attrs).forEach((k) => {
    const v = attrs[k];
    if (v == null || v === false) return;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "hidden") n.hidden = !!v;
    else if (k === "disabled") n.disabled = !!v;
    else if (k === "value") n.value = String(v);
    else n.setAttribute(k, v === true ? "" : String(v));
  });
  const add = (arr) => arr.forEach((c) => {
    if (c == null || c === false) return;
    if (Array.isArray(c)) add(c);
    else n.appendChild(typeof c === "string" ? doc.createTextNode(c) : c);
  });
  add(kids);
  return n;
};
window.KaskadPanel = {
  t: (k) => (window.KASKAD_I18N_ADD["sub-recipe"] || {})[k] || k,
  tn: (g, k) => k,
  fmtInt: (n) => String(n),
  el: mkEl,
  icon: () => mkEl("svg"),
  isPhone: () => false,
  R: { inbounds: { loaded: true, data: [{ kind: "vless", title: "VLESS Reality", installed: true, enabled: true }] }, people: { loaded: false } },
  API: {},
  U: {
    input: (o) => { const i = mkEl("input", { value: o && o.value || "" }); if (o && o.onInput) i.addEventListener("input", () => o.onInput(i.value)); return i; },
    select: (opts, cur, onChg) => { const s = mkEl("select", { value: cur }); if (onChg) s.addEventListener("change", () => onChg(s.value)); return s; },
    btn: (lbl, _v, onClick) => { const b = mkEl("button", { type: "button", text: lbl }); if (onClick) b.addEventListener("click", (ev) => onClick(ev, b)); return b; },
    al: (_k, title, sub) => mkEl("div", { text: (title || "") + " " + (sub || "") }),
  },
  part: (name, obj) => { srParts[name] = obj; },
};
eval(fs.readFileSync(path.join(STATIC, "pages/sub-recipe.js"), "utf8"));
const ed = srParts["sub-recipe"].editor({
  recipe: { rows: [{ kind: "vless" }], client_exit_choice: false },
});
const exitSw = ed.el.querySelector('[data-sr-exit-choice="1"]');
if (!exitSw) throw new Error("Missing data-sr-exit-choice switch in sub-recipe.js");
exitSw.click();
const val = ed.get();
if (val.client_exit_choice !== true || val.v !== 2) throw new Error("Expected v=2 & client_exit_choice=true after toggle, got: " + JSON.stringify(val));

// C) Test user.js strict-ES5 1-tap exit pill selector
eval(fs.readFileSync(path.join(STATIC, "user-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "give-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "give.js"), "utf8"));

byId["up-gate"] = new Node_("div");
byId["up-reveal"] = new Node_("button");
byId["up-status"] = new Node_("p");
byId["up-out"] = new Node_("div");
doc.documentElement.appendChild(byId["up-gate"]);
doc.documentElement.appendChild(byId["up-reveal"]);
doc.documentElement.appendChild(byId["up-status"]);
doc.documentElement.appendChild(byId["up-out"]);

const fetchCalls = [];
global.fetch = (url, opts) => {
  fetchCalls.push({ url, opts });
  if (url.endsWith("/keys")) {
    return Promise.resolve({
      status: 200,
      text: () => Promise.resolve(JSON.stringify({
        ok: true,
        nonce: "N2".repeat(16),
        user: { id: "u-00000001", name: "Alice" },
        gateway: { enabled: true, host: "vpn.example.com" },
        exit_choice: {
          enabled: true,
          current: "inherit",
          route_nonce: "R1".repeat(16),
          options: [
            { id: "inherit", title: "Auto" },
            { id: "g-f10001", title: "Finland" },
            { id: "g-de0002", title: "Germany" }
          ]
        },
        devices: []
      }))
    });
  }
  if (url.endsWith("/route")) {
    const parsed = JSON.parse(opts.body);
    return Promise.resolve({
      status: 200,
      text: () => Promise.resolve(JSON.stringify({
        ok: true,
        current: parsed.target,
        route_nonce: "R2".repeat(16)
      }))
    });
  }
  throw new Error("Unexpected fetch: " + url);
};

eval(fs.readFileSync(path.join(STATIC, "user.js"), "utf8"));
(async () => {
  byId["up-reveal"].click();
  await new Promise((r) => setTimeout(r, 20));
  const ecBox = byId["up-out"].querySelector('[data-exit-choice="1"]');
  if (!ecBox) throw new Error("Missing data-exit-choice pill box on /p/");
  const dePill = ecBox.querySelector('[data-exit-id="g-de0002"]');
  if (!dePill) throw new Error("Missing g-de0002 pill");
  dePill.click();
  await new Promise((r) => setTimeout(r, 20));
  if (!dePill.classList.contains("is-on") || dePill.getAttribute("aria-checked") !== "true") {
    throw new Error("Expected g-de0002 pill active after click");
  }
  const routeCall = fetchCalls.find((c) => c.url.endsWith("/route"));
  if (!routeCall) throw new Error("Expected POST /route call");
  const sent = JSON.parse(routeCall.opts.body);
  if (sent.target !== "g-de0002" || sent.route_nonce !== "R1".repeat(16)) {
    throw new Error("Unexpected /route payload: " + routeCall.opts.body);
  }
  console.log("ALL_UI_OK");
})().catch((e) => { console.error(e); process.exit(1); });
"""
        env = dict(os.environ, STATIC_DIR=STATIC)
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, env=env, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("ALL_UI_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
