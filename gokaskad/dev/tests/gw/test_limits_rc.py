"""K3 3.4 RC. Quota accounting, inherited limits, privacy, collector retries and the access editor."""
import csv
import datetime
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

from kaskad import paths, snapshot, state, tz
from kaskad.errors import ConflictError
from kaskad.gw import collect, hostprobe, limits, metrics, model, ops, policy_ops
from tests.helpers import RootCase


NOW = 1796913000
GB = 1024 ** 3
U, V = "u-00000001", "u-00000002"
A, B = "d-00000001", "d-00000002"
G, T = "ug-000001", "t-000001"


class LimitsRCTest(RootCase):
    def setUp(self):
        super().setUp()
        snapshot.forget()
        self.addCleanup(snapshot.forget)
        utc = mock.patch.object(tz, "zone", return_value=tz.load("UTC"))
        utc.start()
        self.addCleanup(utc.stop)
        st = state.empty()
        st["engine"] = "nft"
        model.gw(st).update(enabled=False, users=[dict(id=U, name="A", enabled=True)],
                            devices=[dict(id=A, name="mobile", user=U, enabled=True, access=[]),
                                     dict(id=B, name="office", user=U, enabled=True, access=[])],
                            ugroups=dict(items=[dict(id=G, name="Family", users=[U])]))
        state.save(st)
        self.write(NOW - 600, {A: [300, 120, 2 * GB, GB], B: [300, 120, 6 * GB, 0]})

    def write(self, at, rows):
        w = metrics.open_writer()
        try:
            self.assertTrue(w.write_dev(dict(ts=at, rounds=30, secs=300, rows=rows)))
        finally:
            w.close()

    def tick(self, now=NOW, **kw):
        kw.setdefault("notify_fn", lambda *args: None)
        return limits.evaluate_all(now=now, **kw)

    def edit(self, **fields):
        return limits.set_user_limits(U, fields, now=NOW)

    def test_stale_snapshot_cannot_prune_new_users_or_new_devices(self):
        old = state.load()
        with state.transaction() as st:
            model.gw(st)["users"].append(dict(id=V, name="B", enabled=True))
            d = model.add_device(st, V, "Third")
        limits.set_user_limits(V, {"quota_bytes": GB}, now=NOW)
        limits.set_device_limits(d["id"], {"quota_bytes": 2 * GB}, now=NOW)
        limits.set_device_limits(A, {"quota_bytes": GB}, now=NOW)
        self.assertEqual(self.tick(st=old)["paused_devices"], [A])
        self.assertEqual(limits.user_status(V, now=NOW)["quota_bytes"], GB)
        self.assertEqual(limits.get_device_limits(d["id"], now=NOW)["quota_bytes"], 2 * GB)

    def test_inherited_reset_and_hwid_edit(self):
        limits.set_group_limits(G, dict(quota_bytes=8 * GB, period="week", reset_day=1), now=NOW)
        self.assertEqual(self.tick()["paused"], [U])
        self.assertFalse(self.edit(hwid_limit=1)["resumed"])
        reset = limits.reset_quota(U, resume=True, now=NOW)
        self.assertEqual((reset["resumed"], reset["used_bytes"], reset["quota_exceeded"]), (True, 0, False))
        self.assertEqual(self.tick()["paused"], [])
        self.assertEqual(limits.user_stats(U, now=NOW)["total_bytes"], 9 * GB)

    def test_renewal_keeps_other_restrictions(self):
        self.edit(quota_bytes=8 * GB, expires_at=NOW-1)
        self.tick()
        result = limits.extend_expiry(U, resume=True, now=NOW)
        self.assertEqual((result["resumed"], result["paused_by"]), (False, "quota"))
        self.assertFalse(model.get_user(state.load(), U)["enabled"])

    def test_device_pause_keeps_template_and_blocks_sibling_until_weekly_reset(self):
        # Monday's traffic belongs to this week, but not this month.
        now = int(datetime.datetime(2026, 12, 1, 12, tzinfo=datetime.timezone.utc).timestamp())
        with state.transaction() as st:
            model.get_device(st, A)["cfg"] = {"path": {"tpl": T}}
        limits.set_template_limits(T, dict(quota_bytes=2 * GB, period="week", max_ips=1, hwid_limit=2), now=now)
        limits.set_device_limits(A, {"quota_bytes": GB}, now=now)
        self.write(now - 86400, {A: [300, 120, 3 * GB, 0]})
        events = []
        for i in range(6):
            result = self.tick(now + 60 * i)
            doc = result["users"][U]
            self.assertEqual((doc["period"], doc["quota_bytes"], doc["used_bytes"], doc["max_ips"], doc["hwid_limit"]),
                             ("week", 2 * GB, 3 * GB, 1, 2))
            self.assertEqual((result["paused"], result["paused_devices"]), ([U], [A]) if i == 0 else ([], []))
            self.assertEqual((result["resumed"], result["resumed_devices"]), ([], []))
            st = state.load()
            self.assertFalse(model.get_device(st, A)["enabled"])
            self.assertFalse(model.device_active(st, model.get_device(st, B)))
            events.extend((e["event"], e["data"].get("device_id")) for e in result["events"])
        self.assertCountEqual(events, [("quota.exceeded", None), ("quota.exceeded", A)])
        end = doc["period_end"]
        self.assertEqual(end, now + 6 * 86400 - 12 * 3600)
        self.assertFalse(self.tick(end - 1)["resumed"])
        resumed = self.tick(end)
        self.assertEqual((resumed["resumed"], resumed["resumed_devices"]), ([U], [A]))
        again = self.tick(end + 60)
        self.assertEqual((again["resumed"], again["resumed_devices"], again["events"]), ([], [], []))

    def test_manual_pause_of_already_paused_objects_survives_rollover(self):
        self.edit(quota_bytes=8 * GB)
        limits.set_device_limits(A, {"quota_bytes": GB}, now=NOW)
        end = self.tick()["users"][U]["period_end"]
        with mock.patch.object(limits.time, "time", return_value=NOW):
            for switch, ref in ((ops.user_enable, U), (ops.device_enable, A)):
                with self.assertRaises(ConflictError):
                    switch(None, ref, True)
                switch(None, ref, False)
                switch(None, ref, False)
                with self.assertRaises(ConflictError):
                    switch(None, ref, True)
        self.assertIsNone(limits.user_status(U, now=NOW)["paused_by"])
        self.assertFalse(limits.get_device_limits(A, now=NOW)["paused_by_limit"])
        self.assertFalse(self.tick(NOW + 60)["events"])
        result = self.tick(end + 5)
        self.assertEqual((result["resumed"], result["resumed_devices"]), ([], []))
        st = state.load()
        self.assertFalse(model.get_user(st, U)["enabled"])
        self.assertFalse(model.get_device(st, A)["enabled"])
        with mock.patch.object(limits.time, "time", return_value=end + 6):
            ops.user_enable(None, U, True)
            ops.device_enable(None, A, True)
        st = state.load()
        self.assertTrue(model.device_active(st, model.get_device(st, A)))

    def test_failed_manual_pause_preserves_auto_resume(self):
        self.edit(quota_bytes=8 * GB)
        limits.set_device_limits(A, {"quota_bytes": GB}, now=NOW)
        end = self.tick()["users"][U]["period_end"]
        with mock.patch.object(ops.rfgate, "check", side_effect=ConflictError("refused")):
            for switch, ref in ((ops.user_enable, U), (ops.device_enable, A)):
                with self.assertRaises(ConflictError):
                    switch(None, ref, False)
        result = self.tick(end + 1)
        self.assertEqual((result["resumed"], result["resumed_devices"]), ([U], [A]))

    def test_manual_resume_rechecks_expiration_ips_and_missing_traffic(self):
        with mock.patch.object(limits.time, "time", return_value=NOW):
            ops.user_enable(None, U, False)
            self.edit(expires_at=NOW - 1)
            with self.assertRaises(ConflictError):
                ops.user_enable(None, U, True)
            self.edit(expires_at=None, max_ips=1)
            clients = [dict(device=A, remote="192.0.2.1"), dict(device=B, remote="192.0.2.2")]
            with mock.patch.object(limits, "_read_sessions", return_value=clients):
                with self.assertRaises(ConflictError):
                    ops.user_enable(None, U, True)
                self.edit(ip_action="warn")
                ops.user_enable(None, U, True)
            self.edit(quota_bytes=8 * GB)
            limits.set_device_limits(A, {"quota_bytes": GB}, now=NOW)
            self.tick()
            with mock.patch.object(metrics, "_dev_conn", return_value=(None, "nodb")):
                for switch, ref in ((ops.user_enable, U), (ops.device_enable, A)):
                    with self.assertRaises(ConflictError):
                        switch(None, ref, True)

    def test_failed_resume_retries_and_does_not_block_device(self):
        self.edit(quota_bytes=8 * GB)
        limits.set_device_limits(B, {"quota_bytes": GB}, now=NOW)
        initial = self.tick()
        end = initial["users"][U]["period_end"]
        with mock.patch.object(limits, "_set_user_enabled", side_effect=RuntimeError("apply")):
            failed = self.tick(end + 10)
        self.assertEqual((failed["failed"], failed["resumed_devices"]), ([U], [B]))
        self.assertEqual(limits.user_status(U, now=end+20)["paused_by"], "quota")
        self.assertEqual(self.tick(end + 70)["resumed"], [U])
        self.assertEqual(self.tick(end + 130)["resumed"], [])

    def test_rollover_without_new_database_retries_both_failed_resumes(self):
        self.edit(quota_bytes=8 * GB)
        limits.set_device_limits(B, {"quota_bytes": GB}, now=NOW)
        end = self.tick()["users"][U]["period_end"]
        # Only remove the temporary test database. The previous period stamp is
        # what distinguishes this rollover from a missing current-period total.
        os.unlink(paths.metrics_db())
        with mock.patch.object(limits, "_set_user_enabled", side_effect=OSError("apply")), \
                mock.patch.object(limits, "_set_device_enabled", side_effect=OSError("apply")):
            failed = self.tick(end + 10)
        self.assertEqual(failed["failed"], [U, B])
        again = self.tick(end + 70)
        self.assertEqual((again["resumed"], again["resumed_devices"]), ([U], [B]))

    def test_failed_pause_and_failed_enqueue_do_not_consume_event(self):
        self.edit(quota_bytes=8 * GB)
        with mock.patch.object(limits, "_set_user_enabled", side_effect=OSError("apply")):
            self.assertEqual(self.tick()["events"], [])
        self.assertIsNone(limits.user_status(U, now=NOW)["paused_by"])
        self.assertEqual(self.tick(notify_fn=mock.Mock(side_effect=OSError("queue")))["events"], [])
        self.assertEqual([e["event"] for e in self.tick()["events"]], ["quota.exceeded"])
        self.assertEqual(self.tick()["events"], [])

    def test_partial_enqueue_keeps_the_event_pending(self):
        from kaskad.notify import webhooks
        self.edit(quota_bytes=8 * GB)
        targets = [{"id": "one"}, {"id": "two"}]
        with mock.patch.object(webhooks, "matching_webhooks", return_value=targets), \
                mock.patch.object(webhooks, "emit", side_effect=[["one"], ["one", "two"]]) as emit:
            self.assertFalse(self.tick(notify_fn=None)["events"])
            self.assertEqual([ev["event"] for ev in self.tick(notify_fn=None)["events"]], ["quota.exceeded"])
            self.assertFalse(self.tick(notify_fn=None)["events"])
            self.assertEqual(emit.call_count, 2)

    def test_history_off_keeps_only_charged_bytes_and_marks_short_series_unavailable(self):
        limits.set_device_limits(A, {"quota_bytes": 5 * GB}, now=NOW)
        policy_ops.activity_set(False)
        os.makedirs(paths.gw_run_dir(), exist_ok=True)
        w = metrics.open_writer()
        try:
            with mock.patch.object(collect, "_writer", return_value=w), mock.patch.object(collect.MEM, "act", None), \
                    mock.patch.object(hostprobe, "clock", return_value={"synced": True}), \
                    mock.patch.object(collect, "LIVE"):
                for dt in range(0, 700, 10):
                    collect._activity_round(state.load(), [dict(device=B, kind="wg", rx=1+dt, tx=0)], now=NOW+dt)
            for table in ("dev_m5", "dev_h1", "dev_node"):
                self.assertEqual(w.conn.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)
            self.assertEqual(w.conn.execute("SELECT dev,on_s,act_s,rx+tx FROM dev_d1").fetchall(),
                             [(A, 0, 0, 3 * GB)])
        finally:
            w.close()
        for rng in ("1d", "7d"):
            series = limits.user_stats(U, rng=rng, now=NOW+700)
            self.assertFalse(series["charts"])
            self.assertTrue(all(v is None for v in series["vals"]))
            rows = csv.DictReader(io.StringIO(limits.stats_csv(U, rng=rng, now=NOW+700)))
            self.assertFalse(any(r["total_bytes"] for r in rows))
        self.assertEqual(limits.get_device_limits(A, now=NOW+700)["used_bytes"], 3 * GB)

    def test_missing_db_and_partial_open_window_do_not_reopen(self):
        self.edit(quota_bytes=8 * GB)
        limits.set_device_limits(A, dict(quota_bytes=GB), now=NOW)
        self.tick()
        with mock.patch.object(metrics, "_dev_conn", return_value=(None, "nodb")), \
                mock.patch.object(limits, "open_window_bytes", return_value=(1000, 0)):
            result = self.tick()
            self.assertFalse(result["users"][U]["metrics_db"])
            self.assertEqual((result["resumed"], result["resumed_devices"]), ([], []))
            with self.assertRaises(ConflictError):
                limits.reset_quota(U, resume=True, now=NOW)
        self.assertEqual(self.tick()["resumed"], [])

    def test_wipe_keeps_charges_and_existing_reset(self):
        self.edit(quota_bytes=8 * GB)
        limits.set_device_limits(A, dict(quota_bytes=GB), now=NOW)
        self.tick()
        policy_ops.activity_wipe(now=NOW)
        self.assertEqual(self.tick()["resumed"], [])
        self.assertEqual(limits.user_status(U, now=NOW)["used_bytes"], 9 * GB)
        self.assertEqual(limits.get_device_limits(A, now=NOW)["used_bytes"], 3 * GB)
        limits.reset_quota(U, resume=True, now=NOW)
        policy_ops.activity_wipe(now=NOW)
        self.write(NOW+600, {A: [300, 100, 10 * GB, 0]})
        self.assertEqual(limits.user_status(U, now=NOW+901)["used_bytes"], 10 * GB)

    def test_device_deletion_keeps_charge_until_period_end(self):
        self.edit(quota_bytes=8 * GB)
        self.tick()
        with mock.patch.object(limits.time, "time", return_value=NOW):
            ops.device_del(None, B)
        after = self.tick()
        self.assertEqual(after["resumed"], [])
        self.assertEqual(after["users"][U]["used_bytes"], 9 * GB)
        self.assertEqual(self.tick(after["users"][U]["period_end"]+1)["resumed"], [U])

    def test_reset_then_delete_while_unlimited_still_counts_new_traffic(self):
        self.edit(quota_bytes=10 * GB)
        limits.reset_quota(U, resume=True, now=NOW)
        self.edit(quota_bytes=None, quota_unlimited=True)
        self.assertFalse(limits.has_active_quotas())
        with mock.patch.object(limits.time, "time", return_value=NOW):
            ops.device_del(None, B)
        self.tick()
        self.edit(quota_bytes=10 * GB)
        self.write(NOW + 60, {A: [300, 120, 4 * GB, GB]})
        doc = self.tick(NOW + 400)["users"][U]
        self.assertEqual((doc["used_bytes"], doc["remaining_bytes"]), (5 * GB, 5 * GB))
        self.assertEqual(limits.subscription_userinfo(U, now=NOW + 400, dev_id=A),
                         "upload=%d; download=%d; total=%d; expire=0" % (4 * GB, GB, 10 * GB))
        self.write(NOW + 660, {A: [300, 120, 5 * GB, 0]})
        self.assertEqual(self.tick(NOW + 1000)["paused"], [U])
        self.assertEqual(self.tick(doc["period_end"])["resumed"], [U])
        self.assertFalse(limits.load_store()["users"][U]["retired"])

    def test_temporary_unlimited_preserves_reset_of_inherited_week(self):
        limits.set_group_limits(G, dict(quota_bytes=10 * GB, period="week", reset_day=1), now=NOW)
        end = limits.reset_quota(U, resume=True, now=NOW)["period_end"]
        self.edit(quota_bytes=None, quota_unlimited=True)
        with mock.patch.object(limits.time, "time", return_value=NOW):
            ops.device_del(None, B)
        self.tick()
        self.edit(quota_bytes=None)
        self.write(NOW + 60, {A: [300, 120, 5 * GB, 0]})
        doc = self.tick(NOW + 400)["users"][U]
        self.assertEqual((doc["period"], doc["used_bytes"], doc["remaining_bytes"]), ("week", 5 * GB, 5 * GB))
        self.assertEqual(self.tick(end)["users"][U]["used_bytes"], 0)
        self.assertFalse(limits.load_store()["users"][U]["retired"])

    def test_sources_settings_version_and_group_summary(self):
        with state.transaction() as st:
            g = model.gw(st)
            g["users"][0]["cfg"] = {"route": {"tpl": T}}
            g["users"].append(dict(id=V, name="B", enabled=True))
            g["devices"][1]["user"] = V
            g["ugroups"]["items"][0]["users"].append(V)
        limits.set_group_limits(G, dict(quota_bytes=8 * GB), now=NOW)
        limits.set_template_limits(T, dict(max_ips=3), now=NOW)
        result = self.edit(expires_at=NOW+123)
        self.assertEqual((result["ugroup_id"], result["template_ids"]), (G, [T]))
        self.assertFalse(limits.group_traffic_summary(state.load(), G, now=NOW)["quota_exceeded"])
        self.assertEqual(self.edit(note="changed", access_ver=result["access_ver"])["expires_at"], NOW+123)
        with self.assertRaises(policy_ops.Refused):
            self.edit(note="stale", access_ver=result["access_ver"])
        self.assertEqual(self.edit(quota_bytes=None, quota_unlimited=True, max_ips=None,
                                   ips_unlimited=True)["inherited_fields"], {})
        back = self.edit(quota_bytes=None, max_ips=None)
        self.assertEqual(back["inherited_fields"], {"quota_bytes": "ugroup", "max_ips": "template"})

    def test_device_header_reports_most_restrictive_remaining_traffic(self):
        self.edit(quota_bytes=10 * GB)
        limits.set_device_limits(A, {"quota_bytes": 8 * GB}, now=NOW)
        info = limits.subscription_userinfo(U, now=NOW, dev_id=A)
        self.assertIn("total=%d;" % (4 * GB), info)

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_fractional_quota_badges_match_in_people_and_access(self):
        static = Path(__file__).resolve().parents[2] / "lib/kaskad/panel/static"
        script = r"""
const fs = require("fs"), assert = require("assert"), GB = 1024**3;
global.window = global;
eval(fs.readFileSync("pages/limits-api.js", "utf8"));
const app = fs.readFileSync("app.js", "utf8");
const fmt = app.slice(app.indexOf("function ppFmtGbNum("), app.indexOf("function ppQuotaMeta("));
for (const [LANG, sep, unit] of [["ru", ",", "ГБ"], ["en", ".", "GB"]]) {
  global.document = {documentElement:{getAttribute:()=>LANG}};
  eval(fs.readFileSync("pages/limits-api-i18n-"+LANG+".js", "utf8"));
  const people = eval(fmt+"; ppFmtGbNum");
  assert.strictEqual(people(0), "0");
  for (const [gb, label] of [[100,"100"],[84.5,"84.5"],[0.25,"0.25"],[0.01,"0.01"],[0.001,"0.001"],[1/GB,"<0.001"]]) {
    const quota_bytes = Math.round(gb*GB), expected = label.replace(".",sep);
    assert.strictEqual(people(quota_bytes), expected);
    const access = KaskadLimitsUI.computeUserLimitStatus({used_bytes:92*GB, quota_bytes});
    assert.ok(access.badgeText.includes("92 / "+expected+" "+unit), access.badgeText);
    const full = KaskadLimitsUI.computeUserLimitStatus({used_bytes:quota_bytes, quota_bytes});
    assert.strictEqual(full.remainingGb, 0);
    assert.strictEqual(full.pct, 100);
    const lastByte = KaskadLimitsUI.computeUserLimitStatus({used_bytes:quota_bytes-1, quota_bytes});
    assert.strictEqual(lastByte.remainingGb, 1/GB);
  }
}
"""
        subprocess.run([shutil.which("node"), "-e", script], cwd=str(static), check=True, timeout=15)

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_access_dialog_uses_original_user_response_and_sends_only_edited_fields(self):
        with state.transaction() as st:
            model.gw(st)["users"][0]["cfg"] = {"route": {"tpl": T}}
        limits.set_group_limits(G, dict(quota_bytes=8 * GB, period="week"), now=NOW)
        limits.set_template_limits(T, dict(max_ips=3), now=NOW)
        result = self.edit(expires_at=NOW + 123)
        sample = {"doc": result, "devices": model.devices(state.load())}
        static = Path(__file__).resolve().parents[2] / "lib/kaskad/panel/static"
        script = r"""
const fs = require("fs"), assert = require("assert");
const sample = JSON.parse(fs.readFileSync(0, "utf8"));
class Element {
  constructor(tag) {
    Object.assign(this, {tag, attrs:{}, children:[], dataset:{}, textContent:"", events:{}, className:"", isConnected:true,
      classList:{toggle(){}, add(){}}});
  }
  appendChild(c) {
    if (c.parentNode) c.parentNode.children = c.parentNode.children.filter(x => x !== c);
    c.parentNode = this; this.children.push(c); return c;
  }
  insertBefore(a,b) { this.appendChild(a); this.children.pop(); this.children.splice(this.children.indexOf(b), 0, a); }
  replaceChildren(...xs) { this.children = []; xs.forEach(x => this.appendChild(x)); }
  setAttribute(k,v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] || null; }
  addEventListener(k,f) { this.events[k] = f; }
  matches(s) { return s[0] === "." ? this.className.split(" ").includes(s.slice(1)) : this.tag === s; }
  closest(s) { return this.matches(s) ? this : this.parentNode.closest(s); }
  all() { return [this, ...this.children.flatMap(c => c.all())]; }
  querySelectorAll(s) { return this.all().filter(c => c.matches(s)); }
  querySelector(s) { return this.querySelectorAll(s)[0]; }
}
global.window = global;
global.document = {createElement:t=>new Element(t),createElementNS:(s,t)=>new Element(t),
                   createTextNode:()=>new Element("#text")};
global.KaskadPanel = {icon:()=>new Element("svg")};
eval(fs.readFileSync("pages/limits-api.js","utf8"));
const dlg = {box:new Element("div"),body:new Element("div"),setFoot(els){this.foot=els;}};
const host = new Element("div"), tabs = new Element("div");
let calls=[];
const opts = {dialog:dlg,tabs,fetch:(m,url,body)=>{
  calls.push(body);
  return Promise.resolve({...sample.doc,note:"trimmed",used_bytes:7*1024**3,access_ver:"next"});
}};
const editor=KaskadLimitsUI.renderUserInlineDrawer(host,{id:sample.doc.user.id,devices:sample.devices,limits:sample.doc},opts);
// A period change resubmits the quota. Keep even byte counts with no short decimal representation.
const GB = 1024**3, small = Math.round(0.01*GB);
for (const bytes of [small, Math.round(0.001*GB), 1, 123456789]) {
  const form = new Element("div"), dialog = {...dlg}, writes = [];
  const doc = {...sample.doc, quota_bytes:bytes, quota_default:small, inherited_fields:{}};
  const limits = KaskadLimitsUI.renderUserInlineDrawer(form, {id:doc.user.id, limits:doc}, {
    dialog, tabs:new Element("div"),
    fetch:(method, path, patch)=>{writes.push(patch);return Promise.resolve(doc);}
  });
  const input = form.all().find(n=>n.attrs.type==="number");
  if (bytes===small) assert.strictEqual(input.value, "0.01");
  assert.strictEqual(Math.round(Number(input.value)*GB), bytes);
  input.events.input();
  assert.strictEqual(limits.dirty(), false);
  const period = form.all().find(n=>n.tag==="select" && n.value==="week:1");
  period.value = "month:2"; period.events.change();
  dialog.foot[2].events.click();
  assert.strictEqual(writes[0].quota_bytes, bytes);
  setImmediate(()=>{
    assert.strictEqual(Math.round(Number(input.value)*GB), bytes);
    assert.strictEqual(limits.dirty(), false);
    form.all().find(n=>n.attrs["data-inherit-quota"]).events.click();
    assert.strictEqual(input.value, "0.01");
  });
}
const scope = KaskadLimitsUI.renderScopeQuotaBar("ugroup","ug-000001",{
  initialQuotaBytes:small, autoLoad:false, fetch:()=>Promise.resolve({own:{quota_bytes:Math.round(0.001*GB)}})
});
assert.strictEqual(scope.root.querySelector("input").value, "0.01");
scope.load();
setImmediate(()=>assert.strictEqual(scope.root.querySelector("input").value, "0.001"));
// Exercise the visible draft and its PUT, including stale subscriptions and repeated extensions.
for (const [expires, next] of [["2025-01-01","2028-02-29"], [null,"2028-02-29"],
                              ["2028-01-30","2028-02-29"], ["2028-02-20","2028-03-21"]]) {
  const form = new Element("div");
  const dialog = {...dlg}, writes = [];
  const doc = {...sample.doc, expires_at:null, expires_date:expires, quota_bytes:100*1024**3, used_bytes:0};
  const limits = KaskadLimitsUI.renderUserInlineDrawer(form, {id:doc.user.id, limits:doc}, {
    dialog, tabs:new Element("div"), nowDate:new Date(2028, 0, 30, 23, 30),
    fetch:(method, path, patch)=>{writes.push(patch);return Promise.resolve(doc);}
  });
  const extend = form.all().find(n=>n.attrs["data-expiry-action"]==="extend30");
  extend.events.click();
  assert.strictEqual(limits.draft.expiresIso, next);
  assert.strictEqual(form.all().find(n=>n.attrs.type==="date").value, next);
  assert.strictEqual(writes.length, 0);
  dialog.foot[2].events.click();
  assert.strictEqual(writes[0].expires_at, next);
  extend.events.click();
  if (next==="2028-02-29") assert.strictEqual(limits.draft.expiresIso, "2028-03-30");
}
const quota = usedGb => KaskadLimitsUI.computeUserLimitStatus({quotaGb:100, usedGb});
assert.strictEqual(quota(79.999).isHighQuota, false);
assert.strictEqual(quota(79.999).quotaTone, "");
assert.strictEqual(quota(80).quotaTone, "warn");
assert.strictEqual(quota(94.999).quotaTone, "warn");
assert.strictEqual(quota(95).quotaTone, "bad");
for (const n of [80, 84, 95, 99.999]) assert.strictEqual(quota(n).warning, "lim.quotaNearEnd");
for (const n of [100, 110]) assert.strictEqual(quota(n).warning, "lim.scopeReached");
assert.strictEqual(KaskadLimitsUI.computeUserLimitStatus({quotaGb:0, usedGb:999}).isHighQuota, false);
const targets=host.all().find(n=>n.attrs["data-scope-target"]);
assert.deepStrictEqual(targets.children.map(n=>n.value),["device:d-00000001","device:d-00000002",
                                                       "ugroup:ug-000001","template:t-000001"]);
const note=host.all().find(n=>n.tag==="input" && n.attrs.type==="text");
note.value="  trimmed  "; note.events.input(); dlg.foot[2].events.click();
assert.deepStrictEqual(calls[0], {note:note.value,access_ver:sample.doc.access_ver});
setImmediate(()=>{
  assert.strictEqual(note.value,"trimmed");
  assert.strictEqual(editor.draft.usedGb,7);
  assert.strictEqual(editor.dirty(),false);
  const button=host.all().find(n=>n.attrs["data-quota-preset"]==="0");
  button.events.click(); dlg.foot[2].events.click();
  assert.strictEqual(calls[1].quota_unlimited,true);
  assert.strictEqual(calls[1].access_ver,"next");
});
"""
        subprocess.run([shutil.which("node"), "-e", script], cwd=str(static), input=json.dumps(sample),
                       universal_newlines=True, check=True, timeout=15)

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_read_failure_disallows_blank_form_and_retries_fresh(self):
        static = Path(__file__).resolve().parents[2] / "lib/kaskad/panel/static"
        script = r"""
const fs = require("fs"), assert = require("assert");
const src = fs.readFileSync("app.js", "utf8");
const start=src.indexOf("function ppOpenUserLimits(uid)");
const code=src.slice(start,src.indexOf("function ppMenu(",start));
const user={id:"u-00000001",name:"test"},personOf=()=>user,t=k=>k,cssEsc=t,enc=t,personAv=t;
let retry, reads=0, mounts=0;
function el(){ return {isConnected:true,replaceChildren(){},classList:{add(){}},dataset:{},insertBefore(){}};}
const isObj=x=>x && typeof x==="object";
const U={skel(){},state(kind,msg,fn){retry=fn; return el();}};
function openDialog(){return {el:el(),box:el(),body:el()};}
const loadPage=()=>Promise.resolve();
const request=async (method,path)=>{
  assert.strictEqual(path,"/api/gw/users/"+user.id+"/limits");
  if (++reads===1) throw Error("read failed");
  if (reads===2) return {user};
  return {user,quota_bytes:123,period:"month",reset_day:1,max_ips:null,expires_at:null,note:"kept"};
};
global.window={KaskadLimitsUI:{renderUserInlineDrawer(h,u){assert.strictEqual(u.limits.note,"kept");mounts++;}}};
eval(code+"; ppOpenUserLimits(user.id);");
setImmediate(()=>{
  assert.strictEqual(mounts,0); retry();
  setImmediate(()=>{
    assert.strictEqual(mounts,0); retry();
    setImmediate(()=>assert.strictEqual(mounts,1));
  });
});
"""
        subprocess.run([shutil.which("node"), "-e", script], cwd=str(static), check=True, timeout=15)
