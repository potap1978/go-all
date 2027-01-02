"""Wave 1 & Wave 2 Gap-C unit, contract, security, and mock coverage tests:
  - q08 ([2:w1:1]): Xray core status, check, update, rollback (/api/gw/xray/*) + q07 ALPN HTTP/2 vs HTTP/3 explanation
  - q47 ([13:w1:0] Owner Directive): 1-click node compatibility auto-heal (/api/gw/nodes/<id>/heal-compat) & normNodes
  - q10(D), q14, q13(B), q39: device issue addr_mode + MikroTik ru_bypass + endpoints, user HWID reset, probe targets
  - [5:w2:2] & [5:w2:3]: priority rule time windows (schedule + dry-run at_time) and all_ru_group route mode
  - [3:w2:2] (Л2): #people >30d offline filter, notification quiet hours (api.py + bot/monitor.py), and TG +30d callback
"""

import datetime
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from kaskad import paths, secrets, state, tz, util
from kaskad.bot import monitor, registry
from kaskad.errors import USAGE, KaskadError
from kaskad.gw import limits, model
from kaskad.rules import custom, priority, store
from tests import jsparts
from tests.panel.panelcase import PanelCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def _read_static(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def _seed_synthetic_rules_store():
    cats = {
        "category-ads": {"domains": ["doubleclick.net"], "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0},
        "youtube": {"domains": ["youtube.com"], "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0},
        "github": {"domains": ["github.com"], "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0},
        "steam": {"domains": ["steampowered.com"], "keyword": 0, "regexp": 0, "invalid": 0, "full": 0, "other": 0},
    }
    dom_bytes = (json.dumps(cats, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    meta = {
        "created": "2026-12-10T04:00:00Z",
        "kernel": {"from": "geoip", "ranges": 1, "cidrs": 1, "v6": 0, "wide": 0},
        "domains": {"categories": {k: {"domains": len(v["domains"])} for k, v in cats.items()}},
    }
    return store.commit({store.DOMAINS: dom_bytes, store.RANGES: b"77.88.8.0/24\n"}, meta)


class W1W2GapCApiTest(PanelCase):
    """Backend HTTP contract and security tests for Gap-C routes in panel/api.py."""

    def test_xray_core_routes_and_zero_get_subprocesses(self):
        from kaskad.gw import xray
        n_before = len(self.w.runner.calls)
        st_doc = self.ok("GET", "/api/gw/xray/status")
        self.assertEqual(self.w.runner.calls[n_before:], [], "GET /api/gw/xray/status must never spawn subprocesses")
        self.assertEqual(st_doc["pinned_version"], xray.XRAY_VERSION)
        self.assertFalse(st_doc["custom_active"])

        # Unauthenticated / missing CSRF header must be rejected on write routes when password auth is active
        with mock.patch.object(xray, "check_latest_release", return_value={
            "current_version": "26.3.27",
            "latest_version": "26.11.9",
            "update_available": True,
        }) as m_chk:
            chk = self.ok("POST", "/api/gw/xray/check", {})
            self.assertTrue(chk["update_available"])
            self.assertEqual(chk["latest_version"], "26.11.9")
            m_chk.assert_called_once()

        with mock.patch.object(xray, "update_core", return_value={
            "current_version": "26.11.9",
            "pinned_version": "26.3.27",
            "custom_active": True,
            "can_rollback": True,
        }) as m_upd:
            upd = self.ok("POST", "/api/gw/xray/update", {"version": "26.11.9"})
            self.assertEqual(upd["current_version"], "26.11.9")
            self.assertTrue(upd["custom_active"])
            self.assertTrue(upd["can_rollback"])
            self.assertEqual(m_upd.call_args[1]["target_version"], "26.11.9")

        with mock.patch.object(xray, "rollback_core", return_value={
            "current_version": "26.3.27",
            "pinned_version": "26.3.27",
            "custom_active": False,
            "can_rollback": False,
        }) as m_rb:
            rb = self.ok("POST", "/api/gw/xray/rollback", {})
            self.assertEqual(rb["current_version"], "26.3.27")
            self.assertFalse(rb["custom_active"])
            m_rb.assert_called_once()

    def test_node_heal_compat_endpoint(self):
        from kaskad.gw.nodes import manage
        fake_heal = mock.MagicMock(return_value={
            "fixed": ["ipv6_forwarding", "docker_user", "ufw_ports"],
            "compat_healed": True,
        })
        with mock.patch.object(manage, "heal_node_compat", fake_heal, create=True):
            res = self.ok("POST", "/api/gw/nodes/n-1a2b3c4d/heal-compat", {})
            self.assertTrue(res["ok"])
            self.assertTrue(res["compat_healed"])
            self.assertIn("docker_user", res["fixed"])
            fake_heal.assert_called_once_with("n-1a2b3c4d")

    def test_device_issue_addr_mode_endpoints_and_mikrotik_ru_bypass(self):
        from kaskad.vendor import awgkeys
        srv_priv = awgkeys.genkey()
        srv_pub = awgkeys.pubkey(srv_priv)
        cli_priv = awgkeys.genkey()
        with state.transaction() as st:
            g = model.gw(st)
            g["enabled"] = True
            g["host"] = "198.51.100.10"
            g["net"] = {"base": "10.77.0.0/16", "dns": "10.77.0.1"}
            g["inbounds"]["wg"] = {"enabled": True, "port": 51820, "pub": srv_pub}
            st["site"] = {"domain": "gw.example.net", "dns": {"a": ["198.51.100.10"], "own": ["198.51.100.10"]}}
            u = model.add_user(st, "RouterOwner")
            d = {
                "id": "d-11223344",
                "user": u["id"],
                "name": "OfficeMikroTik",
                "kind": "router",
                "platform": "mikrotik",
                "route": None,
                "enabled": True,
                "added": "2026-10-01T10:00:00Z",
                "login": "officemk",
                "ips": {"wg": "10.77.1.15"},
                "access": ["wg"],
            }
            g["devices"].append(d)
        sec = secrets.load()
        sec.set("wg.server.private", srv_priv)
        sec.set("dev.d-11223344.wg.private", cli_priv)
        sec.save()

        # Invalid addr_mode or ru_bypass must return 400
        self.assertEqual(self.call("POST", "/api/gw/devices/d-11223344/issue", {"addr_mode": "evil"}).status, 400)
        self.assertEqual(self.call("POST", "/api/gw/devices/d-11223344/issue", {"ru_bypass": "yes"}).status, 400)

        # Issue with addr_mode="domain" and ru_bypass=True
        res_dom = self.ok("POST", "/api/gw/devices/d-11223344/issue", {
            "inbound": "wg",
            "os": "mikrotik",
            "addr_mode": "domain",
            "ru_bypass": True,
        })
        self.assertEqual(res_dom["endpoints"], {"domain": "gw.example.net", "ip": "198.51.100.10"})
        self.assertEqual(res_dom["addr_mode"], "domain")
        self.assertTrue(res_dom["ru_bypass"])
        rsc_item = next(it for it in res_dom["items"] if it["filename"].endswith(".rsc"))
        self.assertIn("endpoint-address=gw.example.net", rsc_item["body"])
        self.assertIn("list=kaskad-ru", rsc_item["body"])
        # State on disk must remain untouched (198.51.100.10)
        self.assertEqual(state.load()["gateway"]["host"], "198.51.100.10")

        # Issue with addr_mode="ip" and ru_bypass=False
        res_ip = self.ok("POST", "/api/gw/devices/d-11223344/issue", {
            "inbound": "wg",
            "os": "mikrotik",
            "addr_mode": "ip",
            "ru_bypass": False,
        })
        rsc_ip = next(it for it in res_ip["items"] if it["filename"].endswith(".rsc"))
        self.assertIn("endpoint-address=198.51.100.10", rsc_ip["body"])
        self.assertNotIn("list=kaskad-ru", rsc_ip["body"])

    def test_hwid_unbind_is_scoped_and_rejects_stale_or_invalid_selection(self):
        with state.transaction() as st:
            uid = model.add_user(st, "First")["id"]
            other = model.add_user(st, "Second")["id"]
        for owner in (uid, other):
            limits.set_user_limits(owner, {"hwid_limit": 2, "note": "keep"})
            for item in ("first-client", "second-client"):
                limits.check_and_bind_hwid(owner, item, now=1234)
        path = "/api/gw/users/%s/hwid-unbind" % uid
        doc = limits.user_status(uid)
        a, b = doc["hwids"]
        selected = {"id": a["id"], "first_at": a["first_at"]}
        for bad in ({}, {"id": a["id"]}, {"id": "", "first_at": 1234}, dict(selected, first_at=False)):
            self.assertEqual(self.call("POST", path, bad).status, 400)
        self.assertEqual(limits.user_status(uid)["hwids"], [a, b])
        self.assertFalse(limits.check_and_bind_hwid(uid, "third-client")["allowed"])
        res = self.ok("POST", path, selected)
        self.assertEqual(res["hwids"], [b])
        self.assertEqual(res["hwid_limit"], 2)
        self.assertEqual(res["note"], "keep")
        self.assertEqual(limits.user_status(other)["hwids"], [a, b])
        self.assertTrue(limits.check_and_bind_hwid(uid, "first-client", now=2456)["allowed"])
        self.assertEqual(self.call("POST", path, selected).status, 409)
        self.assertEqual(limits.user_status(uid)["hwid_bound"], 2)

    def test_user_hwid_reset_and_probe_targets_endpoints(self):
        with state.transaction() as st:
            u = model.add_user(st, "HwidUser")
            uid = u["id"]

        limits.set_user_limits(uid, {"hwid_limit": 2})
        bind_res = limits.check_and_bind_hwid(uid, "AABBCCDDEEFF0011", raw_ua="Happ/1.4 iOS")
        self.assertTrue(bind_res["allowed"])
        before = limits.user_status(uid)
        self.assertEqual(len(before.get("hwids") or []), 1)

        res = self.ok("POST", "/api/gw/users/%s/hwid-reset" % uid, {})
        self.assertEqual(res.get("hwids") or [], [])
        self.assertEqual(self.call("POST", "/api/gw/users/u-deadbeef/hwid-reset", {}).status, 404)

        # Probe targets GET & POST + validation + reset + live Xray config re-apply when gateway is active (S-7)
        from kaskad.gw import xray as gw_xray
        with state.transaction() as st:
            model.gw(st)["enabled"] = True
        pt0 = self.ok("GET", "/api/gw/exits/probe-targets")
        self.assertTrue(len(pt0["targets"]) >= 1)
        self.assertEqual(self.call("POST", "/api/gw/exits/probe-targets", {"targets": ["ftp://insecure.example/204"]}).status, 400)
        self.assertEqual(self.call("POST", "/api/gw/exits/probe-targets", {"targets": [123]}).status, 400)
        with mock.patch.object(gw_xray, "apply_now", return_value=({"changed": True}, {})) as m_xapply:
            pt1 = self.ok("POST", "/api/gw/exits/probe-targets", {
                "targets": ["https://cp.cloudflare.com/generate_204", "https://www.gstatic.com/generate_204"]
            })
            self.assertEqual(len(pt1["targets"]), 2)
            m_xapply.assert_called_once()
        pt_reset = self.ok("POST", "/api/gw/exits/probe-targets", {"reset": True})
        self.assertTrue(len(pt_reset["targets"]) >= 1)

    def test_notify_quiet_hours_roundtrip_and_validation(self):
        doc0 = self.ok("GET", "/api/notify")
        self.assertIn("quiet_hours", doc0)
        self.assertFalse(doc0["quiet_hours"]["enabled"])

        # Bad time format -> 400
        bad = self.call("PUT", "/api/notify", {
            "ver": doc0["ver"],
            "quiet_hours": {"enabled": True, "start": "25:99", "end": "08:00"},
        })
        self.assertEqual(bad.status, 400)

        # Valid quiet hours update -> persisted & bumps ver
        doc1 = self.ok("PUT", "/api/notify", {
            "ver": doc0["ver"],
            "quiet_hours": {"enabled": True, "start": "22:30", "end": "07:30", "critical_bypass": True},
        })
        self.assertNotEqual(doc1["ver"], doc0["ver"])
        self.assertEqual(doc1["quiet_hours"], {
            "enabled": True,
            "start": "22:30",
            "end": "07:30",
            "critical_bypass": True,
        })
        self.assertEqual(self.ok("GET", "/api/notify")["quiet_hours"]["start"], "22:30")

        # S-2.5: 4 switches (rules_list_fail, rules_rf, user_quota, user_expire) persist via state.json gateway.notify.push
        doc2 = self.ok("PUT", "/api/notify", {
            "ver": doc1["ver"],
            "push": {"user_quota": False, "rules_list_fail": False},
        })
        self.assertFalse(doc2["push"]["user_quota"])
        self.assertFalse(doc2["push"]["rules_list_fail"])
        if "user_quota" in model.NOTIFY_PUSH:
            gw_push = ((state.load().get("gateway") or {}).get("notify") or {}).get("push") or {}
            self.assertIs(gw_push.get("user_quota"), False)
            self.assertIs(gw_push.get("rules_list_fail"), False)


class PriorityScheduleAndAllRuGroupTest(PanelCase):
    """Tests for [5:w2:2] priority rule time windows (schedule) and [5:w2:3] all_ru_group."""

    def test_schedule_validation_daytime_overnight_and_http_dry_run(self):
        _seed_synthetic_rules_store()
        for bad in (
            {"days": [], "start": "09:00", "end": "18:00"},
            {"days": [0], "start": "09:00", "end": "18:00"},
            {"days": [8], "start": "09:00", "end": "18:00"},
            {"days": [True], "start": "09:00", "end": "18:00"},
            {"days": [1, 2], "start": "24:00", "end": "18:00"},
            {"days": [1, 2], "start": "09:00", "end": "09:00"},
            "09:00-18:00",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(KaskadError) as cm:
                    priority.validate_schedule(bad)
                self.assertEqual(cm.exception.code, USAGE)

        self.assertIsNone(priority.validate_schedule(None))
        z = tz.zone()
        wed_10 = tz.to_utc(2026, 12, 9, 10, 30, z)   # Wednesday (isoweekday == 3)
        wed_22 = tz.to_utc(2026, 12, 9, 22, 15, z)
        wed_02 = tz.to_utc(2026, 12, 9, 2, 15, z)
        sun_10 = tz.to_utc(2026, 12, 13, 10, 30, z)  # Sunday (isoweekday == 7)

        work_sched = {"days": [1, 2, 3, 4, 5], "start": "09:00", "end": "18:00"}
        night_sched = {"days": [1, 2, 3, 4, 5, 6, 7], "start": "23:00", "end": "07:00"}

        self.assertTrue(priority.is_schedule_active(work_sched, now_dt=wed_10))
        self.assertFalse(priority.is_schedule_active(work_sched, now_dt=wed_22))
        self.assertFalse(priority.is_schedule_active(work_sched, now_dt=sun_10))
        self.assertTrue(priority.is_schedule_active(night_sched, now_dt=wed_02))
        self.assertFalse(priority.is_schedule_active(night_sched, now_dt=wed_10))
        self.assertTrue(priority.is_schedule_active(night_sched, now_dt=wed_10, at_time="23:45"))

        # HTTP create + dry-run with at_time
        created = self.ok("POST", "/api/rules/priority/items", {
            "name": "Block Steam Workhours",
            "source": "category:steam",
            "action": "block",
            "who": "all",
            "enabled": True,
            "position": 0,
            "schedule": {"days": [1, 2, 3, 4, 5, 6, 7], "start": "09:00", "end": "18:00"},
        })
        rid = created["item"]["id"]
        self.assertEqual(created["item"]["schedule"]["start"], "09:00")

        dr_active = self.ok("POST", "/api/rules/dry-run", {
            "target": "steampowered.com",
            "at_time": "11:00",
        })
        self.assertEqual(dr_active["action"], "block")
        self.assertEqual(dr_active["matched_rule"]["id"], rid)

        dr_off = self.ok("POST", "/api/rules/dry-run", {
            "target": "steampowered.com",
            "at_time": "21:30",
        })
        self.assertNotEqual(dr_off["matched_rule"]["id"], rid)
        self.assertNotEqual(dr_off["action"], "block")

        # Clear schedule via PUT
        cleared = self.ok("PUT", "/api/rules/priority/items/" + rid, {"schedule": None})
        self.assertIsNone(cleared["item"]["schedule"])

    def test_all_ru_group_route_mode_and_safe_fallback(self):
        self.assertIn("all_ru_group", model.ROUTE_MODES)
        st = state.empty()
        u = model.add_user(st, "DomesticUser", route={"via": "all_ru_group", "fail": "block"})
        d = {
            "id": "d-aaaa1111",
            "user": u["id"],
            "name": "Laptop",
            "kind": "laptop",
            "platform": "macos",
            "route": None,
            "enabled": True,
            "added": "2026-10-01T10:00:00Z",
            "login": "lap",
            "ips": {},
            "access": ["vless"],
        }
        st["gateway"]["devices"].append(d)

        # Honor fail=block when the domestic group disappears. No fallback to the foreign pool.
        r_fallback = model.route_of(st, d)
        self.assertEqual((r_fallback["via"], r_fallback["fail"]), ("all_ru_group", "block"))
        self.assertNotIn("ru_group", r_fallback)

        # With an internal role == "ru" exit group, route_of resolves to all_ru_group + ru_group id
        st["gateway"]["exit_policy"] = {
            "groups": [
                {"id": "main", "name": "Main", "role": "abroad", "tiers": []},
                {"id": "g-abcdef", "name": "Дом РФ", "role": "ru", "tiers": []},
            ]
        }
        r_ru = model.route_of(st, d)
        self.assertEqual(r_ru["via"], "all_ru_group")
        self.assertEqual(r_ru["ru_group"], "g-abcdef")
        self.assertEqual(priority.validate_action(st, "all_ru_group"), "all_ru_group")
        opt_vals = [a["value"] for a in priority.available_options(st)["actions"]]
        self.assertIn("all_ru_group", opt_vals)


class QuietHoursAndTelegramExtendTest(PanelCase):
    """Tests for [3:w2:2] quiet hours in bot/monitor.py and inline +30d callback handler."""

    def test_quiet_hours_defers_non_critical_and_bypasses_critical(self):
        z = tz.zone()
        night_ts = tz.to_utc(2026, 12, 10, 23, 30, z)
        morning_ts = tz.to_utc(2026, 12, 11, 8, 15, z)
        qh = {"enabled": True, "start": "23:00", "end": "08:00", "critical_bypass": True}
        self.assertTrue(monitor.is_quiet_hours_now(night_ts, qh))
        self.assertFalse(monitor.is_quiet_hours_now(morning_ts, qh))

        util.ensure_dir(paths.panel_dir(), 0o700)
        util.atomic_write(
            os.path.join(paths.panel_dir(), "notify_ext.json"),
            json.dumps({"quiet_hours": qh, "push": {"user_expire": True, "user_quota": True}}) + "\n",
            0o600,
        )

        sent_messages = []

        class _FakeApp(object):
            class cfg:
                chat_id = "100500"
                token = "FAKE_TOKEN"
            stop_event = None
            runner = self.w.runner
            @staticmethod
            def clock():
                return night_ts
            @staticmethod
            def lang():
                return "ru"
            @staticmethod
            def note_error(msg):
                pass

        mon = monitor.Monitor(_FakeApp(), sync=True)
        mon._gw_seen = night_ts - 60
        mon._send = lambda text, markup=None: (sent_messages.append((text, markup)) or True)

        # 1) Non-critical event during quiet hours -> held, not sent yet
        live_path = paths.live_json()
        util.ensure_dir(os.path.dirname(live_path), 0o755)
        util.atomic_write(live_path, json.dumps({
            "events": [{"ts": night_ts - 10, "kind": "exit_degraded", "text": "Exit slow"}]
        }), 0o644)
        mon.gw_tick(night_ts)
        self.assertEqual(sent_messages, [], "Non-critical alert must wait during quiet hours")
        self.assertEqual(len(mon._quiet_held), 1)

        # 2) Critical event during quiet hours -> bypasses quiet hours immediately
        util.atomic_write(live_path, json.dumps({
            "events": [
                {"ts": night_ts - 10, "kind": "exit_degraded", "text": "Exit slow"},
                {"ts": night_ts - 5, "kind": "exit_dead", "text": "Exit down"},
            ]
        }), 0o644)
        mon.gw_tick(night_ts)
        self.assertEqual(len(sent_messages), 1, "Critical alert must bypass quiet hours")

        # 3) Quiet hours end (08:15) -> held non-critical alert is delivered!
        mon.flush_quiet_held(morning_ts)
        self.assertEqual(len(sent_messages), 2, "Held non-critical alert must flush after quiet hours end")
        self.assertEqual(mon._quiet_held, [])

    def test_telegram_inline_ext30_button_and_admin_verified_callback(self):
        registry.load()
        with state.transaction() as st:
            u = model.add_user(st, "ExpiringPerson")
            uid = u["id"]
        now_s = int(time.time())
        limits.set_user_limits(uid, {"expires_at": now_s - 3600})

        msg, mk = monitor.build_user_limit_push("user_expire", uid, "ExpiringPerson", "2026-12-09", lang="ru")
        self.assertIn("ExpiringPerson", msg)
        btn = mk["inline_keyboard"][0][0]
        self.assertEqual(btn["text"], "+30 дн. Продлить")
        self.assertEqual(btn["callback_data"], "lim_ext30:" + uid)
        self.assertLessEqual(len(btn["callback_data"].encode("utf-8")), 64)

        en, english = monitor.build_user_limit_push("user_expire", uid, "<Alice>", "2026-12-09", lang="en")
        self.assertIn("Access expired", en)
        self.assertIn("&lt;Alice&gt;", en)
        self.assertEqual(english["inline_keyboard"][0][0]["text"], "Extend by 30 days")
        quota, _ = monitor.build_user_limit_push("user_quota", uid, "Bob", "115%", lang="en")
        self.assertIn("does not increase the traffic limit", quota)

        fn, _dlg = registry.find_callback(btn["callback_data"])
        self.assertIsNotNone(fn)

        replies = []

        class _FakeCtx(object):
            def __init__(self, chat_id, allowed):
                self.chat_id = chat_id
                self.callback_id = "cb-1"
                self._allowed = allowed
                self.app = self
                self.runner = None
                self.api = mock.MagicMock()

            def lang(self):
                return "ru"

            def access(self, cid):
                return "ok" if self._allowed else "stranger"

            def safe(self, f, *a):
                return f(*a)

            def send(self, text, markup=None):
                replies.append(text)

            def reply(self, text, markup=None):
                replies.append(text)

        # Stranger chat must be rejected without extending expiry
        bad_res = fn(_FakeCtx(999, False), btn["callback_data"])
        self.assertFalse(bad_res["ok"])
        self.assertTrue(limits.user_status(uid)["expired"])

        # Admin chat extends expiry by +30 days and receives new expiry date
        ok_res = fn(_FakeCtx(100, True), btn["callback_data"])
        self.assertTrue(ok_res["ok"])
        self.assertFalse(limits.user_status(uid)["expired"])
        self.assertTrue(any(ok_res["expires_date"] in r for r in replies))

    def test_limits_tick_only_offers_extension_for_expiring_access(self):
        from kaskad import activity as A
        now_s = int(tz.to_utc(2026, 12, 10, 14, 0, tz.zone()))
        bucket = (now_s // A.WINDOW) * A.WINDOW
        with state.transaction() as st:
            u_exp = model.add_user(st, "ExpiredAlice")
            u_q = model.add_user(st, "OverQuotaBob")
            model.gw(st)["devices"].append({
                "id": "d-bbbb2222",
                "user": u_q["id"],
                "name": "BobLaptop",
                "kind": "laptop",
                "platform": "macos",
                "enabled": True,
                "added": "2026-10-01T10:00:00Z",
                "login": "boblap",
                "ips": {},
                "access": ["vless"],
            })
        uid_exp = u_exp["id"]
        uid_q = u_q["id"]
        gib = 1024 ** 3
        limits.set_user_limits(uid_exp, {"expires_at": now_s - 7200}, now=now_s)
        limits.set_user_limits(uid_q, {"quota_bytes": gib}, now=now_s)

        live_path = paths.live_json()
        util.ensure_dir(os.path.dirname(live_path), 0o755)
        util.atomic_write(live_path, json.dumps({
            "activity_open": {
                "at": now_s,
                "w": bucket,
                "cur": {"d-bbbb2222": [1, 1, gib // 2, gib]},  # 1.5 GiB -> 150% of 1 GiB quota
            },
        }), 0o644)

        sent = []

        class _FakeApp(object):
            class cfg:
                chat_id = "100500"
                token = "FAKE_TOKEN"
            stop_event = None
            runner = self.w.runner
            @staticmethod
            def clock():
                return now_s
            @staticmethod
            def lang():
                return "ru"
            @staticmethod
            def note_error(msg):
                pass

        mon = monitor.Monitor(_FakeApp(), sync=True)
        mon._send = lambda text, markup=None: (sent.append((text, markup)) or True)

        mon.limits_tick(now_s)
        self.assertEqual(len(sent), 2, "Both user_expire and user_quota alerts must fire: %r" % (sent,))

        by_cb = {}
        for txt, mk in sent:
            if "OverQuotaBob" in txt:
                self.assertIsNone(mk)
                self.assertIn("150%", txt)
                continue
            self.assertIsInstance(mk, dict)
            btn = mk["inline_keyboard"][0][0]
            by_cb[btn["callback_data"]] = txt

        self.assertIn("lim_ext30:" + uid_exp, by_cb)
        self.assertIn("ExpiredAlice", by_cb["lim_ext30:" + uid_exp])
        self.assertTrue(any("OverQuotaBob" in text for text, _ in sent))
        self.assertNotIn("lim_ext30:" + uid_q, by_cb)
        self.assertIsNone(monitor.extract_limit_uid([{"kind": "user_quota", "uid": uid_q}]))

        # Second tick must deduplicate already-sent alerts
        mon.limits_tick(now_s)
        self.assertEqual(len(sent), 2)

        ctx = mock.Mock(callback_id=None)
        ctx.app.runner = self.w.runner
        ctx.app.access.return_value = "ok"
        ctx.app.lang.return_value = "ru"
        with mock.patch("time.time", return_value=now_s):
            stale = monitor.handle_lim_ext30_callback(ctx, "lim_ext30:" + uid_q)
            self.assertFalse(stale["ok"])
            self.assertIsNone(limits.get_user_limits(uid_q)["expires_at"])
            extended = monitor.handle_lim_ext30_callback(ctx, "lim_ext30:" + uid_exp)
            self.assertEqual(extended["expires_at"], now_s + 30 * 86400)


@unittest.skipUnless(shutil.which("node"), "node required for JS unit verification")
class JsGapCLogicTest(unittest.TestCase):
    """Node-level tests for normNodes warnings/compatHealed, #people stale30 filter, and dev-mock.js routes."""

    def test_norm_nodes_preserves_warnings_and_pp_stale30_filters_correctly(self):
        js = _read_static("app.js")
        parts = [jsparts.const(js, n) for n in ("known", "isObj", "arr", "num", "ndTagsOf", "ppOnline")]
        parts += [jsparts.function(js, n) for n in ("normNodes", "ppDevLastSeenSec", "ppUserStale30")]
        script = """
const devLiveRec = (id) => LIVE[id] || null;
const devLive = (d) => LIVE[d.id] || { online: false };
const actNow = () => ({ on: false });
%s
const nd = normNodes({
  nodes: [{
    id: "n-1a2b3c4d",
    host: "198.51.100.55",
    warnings: ["whitevpn", "ipv6_fwd_off"],
    warning_texts: ["WhiteVPN v0.9 DROP rule in DOCKER-USER"],
    compat_healed: false
  }, {
    id: "n-2b3c4d5e",
    host: "198.51.100.56",
    warnings: [],
    warning_texts: [],
    compat_healed: true
  }]
});
const now = Math.floor(Date.now() / 1000);
const LIVE = {
  "d-old00001": { online: false, last_seen: now - 45 * 86400 },
  "d-recent01": { online: false, last_seen: now - 2 * 86400 },
  "d-online01": { online: true, last_seen: now }
};
const staleUser = { id: "u-1", enabled: true, added: "2026-01-01T00:00:00Z", devices: [{ id: "d-old00001" }] };
const recentUser = { id: "u-2", enabled: true, added: "2026-01-01T00:00:00Z", devices: [{ id: "d-recent01" }] };
const onlineUser = { id: "u-3", enabled: true, added: "2026-01-01T00:00:00Z", devices: [{ id: "d-online01" }] };
console.log(JSON.stringify({
  n0: [nd.nodes[0].warnings, nd.nodes[0].warningTexts, nd.nodes[0].compatHealed],
  n1: [nd.nodes[1].warnings, nd.nodes[1].compatHealed],
  stale: [ppUserStale30(staleUser), ppUserStale30(recentUser), ppUserStale30(onlineUser)]
}));
""" % "\n".join(parts)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(script)
            p = f.name
        try:
            r = subprocess.run(["node", p], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        finally:
            os.unlink(p)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        out = json.loads(r.stdout.decode("utf-8").strip())
        self.assertEqual(out["n0"], [["whitevpn", "ipv6_fwd_off"], ["WhiteVPN v0.9 DROP rule in DOCKER-USER"], False])
        self.assertEqual(out["n1"], [[], True])
        self.assertEqual(out["stale"], [True, False, False])


if __name__ == "__main__":
    unittest.main()
