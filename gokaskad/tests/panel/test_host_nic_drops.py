"""q28: PUT /api/host/nic-drops, GET /api/host/health nic_drops preset, and diag.js UI selector."""

import unittest

from kaskad import paths, state
from kaskad.gw import hostmon
from tests.panel.test_panel_host import BOT, HostPanelCase
from tests.test_panel_diag_now import go
from tests.test_panel_diag_screen import HAS_NODE


class HostNicDropsApiTest(HostPanelCase):
    def state_bytes(self):
        p = paths.state()
        try:
            with open(p, "rb") as f:
                return f.read()
        except OSError:
            return None

    def test_auth_csrf_method_guards(self):
        before = self.state_bytes()
        self.assertEqual(self.call("PUT", "/api/host/nic-drops", {"preset": "5"}, tunnel=False).status, 401)
        self.assertEqual(self.call("PUT", "/api/host/nic-drops", {"preset": "5"}, csrf=False).status, 403)
        self.assertEqual(
            self.call("PUT", "/api/host/nic-drops", {"preset": "5"},
                      headers={"Origin": "https://evil.example.com"}).status,
            403,
        )
        for method in ("GET", "POST", "DELETE"):
            self.assertEqual(self.call(method, "/api/host/nic-drops", {"preset": "5"}).status, 405, method)
        self.assertEqual(self.state_bytes(), before)

    def test_put_presets_persists_and_updates_health_limits(self):
        h0 = dict(BOT, by="collector", instant=False, level="ok", top=[],
                  checks={"drops": {"level": "ok", "value": 3.2, "shown": "ok"}})
        self.live_json(h0)
        doc0 = self.health()
        self.assertEqual(doc0["nic_drops"], "15")
        self.assertEqual(doc0["health"]["checks"]["drops"]["warn_at"], 15.0)

        for preset, warn in (("5", [5.0, 2.5]), ("15", [15.0, 7.5]), ("off", None), ("10", [10.0, 5.0])):
            res = self.ok("PUT", "/api/host/nic-drops", {"preset": preset})
            self.assertEqual(res["ok"], True)
            self.assertEqual(res["preset"], preset)
            self.assertEqual(res["presets"], ["5", "10", "15", "off"])
            self.assertEqual(res["warn"], warn)
            self.assertEqual(res["changed"], True)
            # Same value again -> changed: False
            res2 = self.ok("PUT", "/api/host/nic-drops", {"preset": preset})
            self.assertEqual(res2["changed"], False)
            # Persisted in state.json and picked up by hostmon without passing cfg["nic_drops"]
            self.assertEqual(state.load()["gateway"]["hostmon"]["nic_drops"], preset)
            self.assertEqual(hostmon.nic_drops_preset(), preset)
            self.assertEqual(hostmon.nic_drops_warn(), warn)
            # GET /api/host/health reflects preset and drops warn_at
            h = self.health()
            self.assertEqual(h["nic_drops"], preset)
            self.assertEqual(h["health"]["checks"]["drops"]["warn_at"], warn[0] if warn else None)

    def test_bad_bodies_are_400_and_oversized_is_413(self):
        self.ok("PUT", "/api/host/nic-drops", {"preset": "5"})
        before = self.state_bytes()
        bad_bodies = [
            b"", b"{", b"\xff", b"null", b"[]", b"{}",
            b'{"preset": "5", "extra": 1}', b'{"preset": 5}', b'{"preset": true}',
            b'{"preset": false}', b'{"preset": null}', b'{"preset": "2"}',
            b'{"preset": "20"}', b'{"preset": "on"}', b'{"Preset": "5"}',
        ]
        for body in bad_bodies:
            r = self.call("PUT", "/api/host/nic-drops", raw_body=body, headers={"Content-Type": "application/json"})
            self.assertEqual(r.status, 400, (body, r))
            doc = r.json()
            self.assertEqual((doc["ok"], doc["data"]), (False, {"field": "preset"}), body)
        self.assertEqual(self.state_bytes(), before)
        r_big = self.call("PUT", "/api/host/nic-drops", raw_body=b'{"preset": "5"}' + b" " * 300,
                          headers={"Content-Type": "application/json"})
        self.assertEqual(r_big.status, 413)
        self.assertEqual(self.state_bytes(), before)
        r_en = self.call("PUT", "/api/host/nic-drops", {"preset": "bad"}, headers={"X-Kaskad-Lang": "en"})
        self.assertEqual(r_en.status, 400)
        self.assertIn("NIC drops", r_en.json()["error"])

    def test_health_conntrack_crit_at_dynamic_on_tiny_table(self):
        h0 = dict(BOT, by="collector", instant=False, level="ok", top=[],
                  checks={"conntrack": {"level": "ok", "value": 42.0, "shown": "ok"}})
        self.live_json(h0)
        self.write("/proc/sys/net/netfilter/nf_conntrack_max", "4096\n")
        self.assertEqual(self.health()["health"]["checks"]["conntrack"]["crit_at"], 98)
        self.write("/proc/sys/net/netfilter/nf_conntrack_max", "1000\n")
        self.assertEqual(self.health()["health"]["checks"]["conntrack"]["crit_at"], 98)
        self.write("/proc/sys/net/netfilter/nf_conntrack_max", "65536\n")
        self.assertEqual(self.health()["health"]["checks"]["conntrack"]["crit_at"], 95)


@unittest.skipUnless(HAS_NODE, "no node")
class DiagNicDropsUiTest(unittest.TestCase):
    def test_preset_selector_only_in_schedule_saves_disables_while_saving_and_keeps_counter_when_off(self):
        r = go("""
const SENT = [];
let resolveSave = null;
U.slide = (items, o) => el("div", { "data-slide": "", "aria-label": (o && o.aria) || "" }, items.map((it) => {
  const b = el("button", { type: "button", "aria-pressed": String(!!it.on) }, it.label);
  b.addEventListener("click", () => it.pick && it.pick());
  return b;
}));
K0.API.host.health = () => Promise.resolve({
  ok: true, nic_drops: "5",
  health: { level: "ok", checks: { drops: { level: "ok", value: 3.4, warn_at: 5 } } }
});
K0.API.host.nicDrops = (b) => {
  SENT.push(b);
  return new Promise((res) => { resolveSave = () => res({ ok: true, preset: b.preset }); });
};
SCORE = { ok: true, charts: false };
// Z6: overview/now must NOT contain duplicate editable NIC drops card
await mount([], { tab: "now" });
await wait();
const inNow = SEC.querySelector(".gx-nicd") !== null;
// Z6: canonical editable card lives in schedule (Settings > Server Check)
await mount([], { tab: "schedule" });
await wait();
const card = () => SEC.querySelector(".gx-nicd");
const slide = () => card().querySelector("[data-slide]");
const labels = card().querySelectorAll("button").map((b) => b.textContent);
const before = { preset: card().getAttribute("data-nic-drops"), text: card().textContent, labels };
// Click "Выкл." (4th button) -> stays in flight; buttons must be disabled & aria-busy="true"
card().querySelectorAll("button")[3].ls.click[0]();
const during = {
  busy: slide().getAttribute("aria-busy"),
  allDisabled: card().querySelectorAll("button").every((b) => b.disabled === true),
};
// Second click while saving must be ignored
card().querySelectorAll("button")[1].ls.click[0]();
resolveSave();
await wait();
const after = {
  preset: card().getAttribute("data-nic-drops"),
  text: card().textContent,
  sent: SENT,
  busyAfter: slide().getAttribute("aria-busy"),
  anyDisabledAfter: card().querySelectorAll("button").some((b) => b.disabled === true),
};
console.log(JSON.stringify({ inNow, before, during, after }));
""")
        self.assertFalse(r["inNow"])
        self.assertEqual(r["before"]["preset"], "5")
        self.assertEqual(r["before"]["labels"], ["5%", "10%", "15%", "Выкл."])
        self.assertIn("3,4%", r["before"]["text"])
        self.assertEqual(r["during"]["busy"], "true")
        self.assertTrue(r["during"]["allDisabled"])
        self.assertEqual(r["after"]["preset"], "off")
        self.assertEqual(r["after"]["sent"], [{"preset": "off"}])
        self.assertIsNone(r["after"]["busyAfter"])
        self.assertFalse(r["after"]["anyDisabledAfter"])
        self.assertIn("3,4%", r["after"]["text"])
