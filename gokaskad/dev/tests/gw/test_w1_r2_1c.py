"""Wave 1 Round 2 Stream 1C unit tests: [q08] pinned Xray verification, [q10] routers package,
and Cluster 1 (sub-recipe V=2 / per-device sub / VLESS uTLS+ALPN / addresses UI)."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad.gw import install_apps, issue_os, xray
from kaskad.i18n import use_lang

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


class XrayPinMetadataTest(unittest.TestCase):
    def test_parse_version_variants(self):
        self.assertEqual(xray.parse_version("26.3.27"), (26, 3, 27))
        self.assertEqual(xray.parse_version("v26.11.9"), (26, 11, 9))
        self.assertEqual(
            xray.parse_version("Xray 26.3.27 (Xray, Penetrates Everything.)\nA unified platform."),
            (26, 3, 27),
        )
        self.assertIsNone(xray.parse_version(""))
        self.assertIsNone(xray.parse_version("unknown"))
        self.assertIsNone(xray.parse_version(None))
        self.assertIsNone(xray.parse_version(123))

    def test_verify_pins_valid_and_pinned_26_3_27(self):
        res = xray.verify_pins()
        self.assertTrue(res["ok"])
        self.assertEqual(res["version"], "26.3.27")
        self.assertEqual(res["version_tuple"], (26, 3, 27))
        self.assertEqual(res["missing"], [])
        self.assertEqual(res["invalid"], {})
        self.assertEqual(set(res["arches"]), {"x86_64", "aarch64", "armv7l"})

    def test_verify_pins_detects_bad_digest_or_missing_arch(self):
        with mock.patch.dict(xray.XRAY_SHA256, {"x86_64": "not-a-sha256"}):
            res = xray.verify_pins()
            self.assertFalse(res["ok"])
            self.assertIn("x86_64", res["invalid"])
        with mock.patch.dict(xray.XRAY_SHA256, {"x86_64": ("a" * 64) + "\n"}):
            res = xray.verify_pins()
            self.assertFalse(res["ok"])
            self.assertIn("x86_64", res["invalid"])
        trimmed = dict(xray.XRAY_SHA256)
        trimmed.pop("armv7l")
        with mock.patch.object(xray, "XRAY_SHA256", trimmed):
            res = xray.verify_pins()
            self.assertFalse(res["ok"])
            self.assertEqual(res["missing"], ["armv7l"])

    def test_pin_info_present_match_mismatch_and_missing(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "xray")
            missing = xray.pin_info(p)
            self.assertFalse(missing["present"])
            self.assertFalse(missing["pinned"])
            self.assertFalse(missing["mismatch"])
            self.assertEqual(missing["sha256"], "")

            payload = b"fake-xray-binary-bytes"
            with open(p, "wb") as f:
                f.write(payload)
            digest = hashlib.sha256(payload).hexdigest()

            with mock.patch.object(xray, "arch", lambda: "x86_64"):
                mismatch = xray.pin_info(p)
                self.assertTrue(mismatch["present"])
                self.assertFalse(mismatch["pinned"])
                self.assertTrue(mismatch["mismatch"])
                self.assertEqual(mismatch["sha256"], digest)

                with mock.patch.dict(xray.XRAY_SHA256, {"x86_64": digest}):
                    matched = xray.pin_info(p)
                    self.assertTrue(matched["present"])
                    self.assertTrue(matched["pinned"])
                    self.assertFalse(matched["mismatch"])
                    self.assertTrue(xray.is_pinned(p))

            with mock.patch.object(xray, "arch", lambda: "riscv64"):
                unsup = xray.pin_info(p)
                self.assertFalse(unsup["supported"])
                self.assertFalse(unsup["pinned"])
                self.assertFalse(unsup["mismatch"])


class RoutersPackageTest(unittest.TestCase):
    def setUp(self):
        install_apps._cache.pop("doc", None)

    def test_keenetic_52_native_awg3_and_howto(self):
        entry = install_apps.entry("awg3", "keenetic")
        self.assertEqual(entry["level"], "native")
        self.assertIn("5.2+", entry["min"]["ru"])
        self.assertIn("5.2+", entry["min"]["en"])
        self.assertIn("5.2+", entry["note"]["ru"])
        self.assertIn("5.2+", entry["note"]["en"])
        self.assertIn("1412", entry["note"]["ru"])
        self.assertIn("1280", entry["note"]["en"])

        with use_lang("ru"):
            steps_ru = issue_os.howto("keenetic", "awg3")
            self.assertEqual(len(steps_ru), 3)
            self.assertIn("KeeneticOS 5.2+", steps_ru[1])
            self.assertTrue(any("5.2+" in n for n in issue_os.NOTES["keenetic"]))
            self.assertTrue(any("1412" in n and "1280" in n and "1420" in n for n in issue_os.NOTES["keenetic"]))
        with use_lang("en"):
            steps_en = issue_os.howto("keenetic", "awg3")
            self.assertEqual(len(steps_en), 3)
            self.assertIn("KeeneticOS 5.2+", steps_en[1])
            self.assertTrue(any("5.2+" in n for n in issue_os.NOTES["keenetic"]))

    def test_openwrt_hy2_and_awg3_podkop_and_amneziawg(self):
        hy2_entry = install_apps.entry("hy2", "openwrt")
        self.assertEqual(hy2_entry["level"], "package")
        self.assertTrue(hy2_entry.get("unverified"))
        self.assertIn("Podkop", hy2_entry["note"]["ru"])
        self.assertIn("Podkop", hy2_entry["note"]["en"])

        blk = install_apps.block("hy2", "openwrt")
        self.assertTrue(blk["supported"])
        self.assertEqual(blk["apps"][0]["id"], "podkop")
        self.assertTrue(blk["apps"][0]["unverified"])

        awg3_entry = install_apps.entry("awg3", "openwrt")
        self.assertEqual(awg3_entry["level"], "package")
        self.assertIn("amneziawg", awg3_entry["note"]["ru"])
        self.assertIn("amneziawg", awg3_entry["note"]["en"])

        offers = [o["inbound"] for o in issue_os.offers("openwrt")]
        self.assertIn("hy2", offers)
        self.assertIn("awg3", offers)
        for lang in ("ru", "en"):
            with use_lang(lang):
                steps = issue_os.howto("openwrt", "hy2")
                self.assertEqual(len(steps), 3)
                self.assertTrue(any("Podkop" in s for s in steps))
                self.assertTrue(any("hysteria2://" in s for s in steps))
                self.assertTrue(all(len(s) <= 240 for s in steps))

    def test_mikrotik_ru_bypass_rsc_and_injection_defense(self):
        base_rsc = (
            "# Kaskad: WireGuard for MikroTik RouterOS 7, device d-1\n"
            '/interface wireguard add name=kaskad-wg mtu=1420 private-key="abc" comment="Kaskad"\n'
            '/routing rule add dst-address=192.168.88.0/24 action=lookup-only-in-table table=main comment="Kaskad"\n'
            '/routing rule add src-address=192.168.88.0/24 action=lookup-only-in-table table=kaskad comment="Kaskad"\n'
        )
        # Default ru_bypass=False adds PPPoE hint only, no bypass rules
        plain = issue_os.mikrotik_rsc_with_options(base_rsc, ru_bypass=False)
        self.assertIn("PPPoE MTU: 1412", plain)
        self.assertNotIn("address-list add", plain)

        # ru_bypass=True injects validated address-list and routing rules BEFORE table=kaskad catch-all
        enriched = issue_os.mikrotik_rsc_with_options(
            base_rsc, ru_bypass=True, subnets=["77.88.0.1/18", "77.88.0.0/18", "195.208.0.0/16"],
        )
        self.assertIn('/ip firewall address-list add list=kaskad-ru address=77.88.0.0/18 comment="Kaskad RU bypass"', enriched)
        self.assertEqual(enriched.count("list=kaskad-ru address=77.88.0.0/18"), 1)  # deduplicated
        self.assertEqual(enriched.count("dst-address=77.88.0.0/18"), 1)
        bypass_pos = enriched.index("dst-address=77.88.0.0/18 action=lookup-only-in-table table=main")
        kaskad_pos = enriched.index("src-address=192.168.88.0/24 action=lookup-only-in-table table=kaskad")
        self.assertLess(bypass_pos, kaskad_pos)

        # Injection & unsafe CIDR rejection (S4: trailing newlines and RFC1918 private ranges)
        for bad_cidr in (
            "0.0.0.0/0", "10.0.0.0/8", "172.16.0.0/12", "192.168.1.0/24",
            "127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "77.88.0.0/18\n",
            "240.0.0.0/4", "not-a-cidr", "1.1.1.1/32; /user add name=evil", "2001:db8::/32",
        ):
            with self.assertRaises(ValueError, msg=bad_cidr):
                issue_os.mikrotik_ru_bypass_rsc(subnets=[bad_cidr])
        for bad_cmt in ('bad"quote', "bad;cmd", "bad$var", "bad[exec]", "bad\nline", "ok\n", "ok\r", "кириллица", ""):
            with self.assertRaises(ValueError, msg=bad_cmt):
                issue_os.mikrotik_ru_bypass_rsc(comment=bad_cmt)
        for bad_list in ("bad list", "bad;list", "kaskad-ru\n", "kaskad-ru\r", "", "a" * 33):
            with self.assertRaises(ValueError, msg=bad_list):
                issue_os.mikrotik_ru_bypass_rsc(list_name=bad_list)

    def test_real_mikrotik_wg_and_ppp_scripts_include_pppoe_hint_and_optional_ru_bypass(self):
        from kaskad.gw.inbounds import native, wg

        wg_in = wg.WgInbound()
        wg_data = {
            "mtu": 1420, "priv": "PRIVKEY=", "server_pub": "PUBKEY=", "psk": "",
            "host": "203.0.113.10", "port": 51820, "ip": "10.77.1.10", "dns": "10.77.0.1",
        }
        wg_rsc = wg_in.routeros_script({"id": "d-mt1"}, wg_data)
        self.assertIn("# PPPoE MTU: 1412 (AWG) / 1420 (WG) / 1280 (safe)", wg_rsc)
        self.assertNotIn("list=kaskad-ru", wg_rsc)
        wg_bypass = wg_in.routeros_script({"id": "d-mt1"}, wg_data, ru_bypass=True, ru_subnets=["77.88.0.0/18"])
        self.assertIn("list=kaskad-ru address=77.88.0.0/18", wg_bypass)

        ppp_data = {
            "host": "203.0.113.10", "port": 1701, "login": "mt1", "password": "secret",
            "dns": "10.77.0.1", "device": "d-mt1", "psk": "psk123",
        }
        ppp_rsc = native.routeros_ppp("l2tp", ppp_data)
        self.assertIn("# PPPoE MTU: 1412 (AWG) / 1420 (WG) / 1280 (safe)", ppp_rsc)
        ppp_bypass = native.routeros_ppp("l2tp", ppp_data, ru_bypass=True, ru_subnets=["77.88.0.0/18"])
        self.assertIn("list=kaskad-ru address=77.88.0.0/18", ppp_bypass)

    def test_pppoe_mtu_dns_visibility_for_routers(self):
        with use_lang("ru"):
            hint_awg = issue_os.router_pppoe_hint("keenetic", "awg3")
            self.assertEqual(hint_awg["mtu"]["choices"], [1280, 1412, 1420])
            self.assertEqual(hint_awg["mtu"]["recommended"], 1412)
            self.assertIn("DNS", hint_awg["dns"])
            self.assertIn("1412", hint_awg["text"])
            self.assertIn("1280", hint_awg["text"])
            self.assertIn("1420", hint_awg["text"])

            hint_wg = issue_os.router_pppoe_hint("mikrotik", "wg")
            self.assertEqual(hint_wg["mtu"]["recommended"], 1420)

            sup_router = install_apps.support("awg3", "keenetic", [])
            self.assertIn("pppoe", sup_router)
            self.assertEqual(sup_router["pppoe"]["mtu"]["choices"], [1280, 1412, 1420])
            sup_phone = install_apps.support("awg3", "ios", [])
            self.assertNotIn("pppoe", sup_phone)


@unittest.skipUnless(HAS_NODE, "no node")
class Cluster1SubRecipeUiTest(unittest.TestCase):
    def test_v2_fields_row_name_preview_and_v1_compat(self):
        from tests.test_3316_pull_ab import sr_scope
        from tests.test_panel_rf_js import run

        out = run(sr_scope(), r"""
// 1. Pure v1 recipe stays v=1 without v2 fields
const ed1 = PART.editor({ recipe: { title: "Семья", rows: [{ kind: "vless", addr: "main" }] } });
const v1 = ed1.get();

// 2. V=2 editor fields: clean_names, prefix, addr_mode, row addr=domain/ip, row name template
const ed2 = PART.editor({
  recipe: {
    v: 2, title: "Офис", clean_names: true, prefix: "Home", addr_mode: "domain",
    rows: [{ kind: "vless", addr: "domain", name: "{brand} | {user} · {device} ({protocol})" }, { kind: "awg3", addr: "ip" }],
  },
  sample: { device: "iPhone", user: "Мама", brand: "K-3" },
});
const v2Init = ed2.get();
const rendered = PART.renderRowName("{device} · {protocol} · {user} · {brand}\x00|<tag>", {
  device: "iPhone", user: "Мама", protocol: "VLESS", brand: "K-3",
});

// Toggle clean_names switch off, change prefix, change addr_mode to ip
const sw = ed2.el.querySelector("[data-sr-clean]");
sw.click();
const pref = ed2.el.querySelector("[data-sr-prefix]");
pref.value = "EU"; pref.dispatch("input");
const ipBtn = ed2.el.querySelectorAll("[data-sr-amode]").find((b) => b.getAttribute("data-sr-amode") === "ip");
ipBtn.click();
const v2Edited = ed2.get();

// showError on sub.prefix and sub.addr_mode
ed2.showError({ status: 400, message: "Префикс слишком длинный", data: { field: "sub.prefix" } });
const prefErr = ed2.el.querySelector("[data-sr-prefix-err]").textContent;
ed2.showError({ status: 400, message: "Неверный режим адреса", data: { field: "sub.addr_mode" } });
const amErr = ed2.el.querySelector("[data-sr-amode-err]").textContent;

console.log(JSON.stringify({ v1, v2Init, rendered, v2Edited, prefErr, amErr,
  selectCount: ed2.el.querySelectorAll("select").length }));
""")
        self.assertEqual(out["v1"], {"v": 1, "title": "Семья", "rows": [{"kind": "vless", "addr": "main"}]})
        self.assertEqual(out["v2Init"]["v"], 2)
        self.assertTrue(out["v2Init"]["clean_names"])
        self.assertEqual(out["v2Init"]["prefix"], "Home")
        self.assertEqual(out["v2Init"]["addr_mode"], "domain")
        self.assertEqual(out["v2Init"]["rows"][0]["addr"], "domain")
        self.assertEqual(out["v2Init"]["rows"][0]["name"], "{brand} | {user} · {device} ({protocol})")
        self.assertEqual(out["v2Init"]["rows"][1]["addr"], "ip")
        self.assertNotIn("\x00", out["rendered"])
        self.assertNotIn("|", out["rendered"])
        self.assertIn("iPhone · VLESS · Мама · K-3", out["rendered"])
        self.assertEqual(out["v2Edited"]["v"], 2)
        self.assertFalse(out["v2Edited"]["clean_names"])
        self.assertEqual(out["v2Edited"]["prefix"], "EU")
        self.assertEqual(out["v2Edited"]["addr_mode"], "ip")
        self.assertEqual(out["prefErr"], "Префикс слишком длинный")
        self.assertEqual(out["amErr"], "Неверный режим адреса")
        # addr_mode uses gx-seg buttons, so only the 2 row address selects exist
        self.assertEqual(out["selectCount"], 2)

    def test_open_group_and_open_device_with_standalone_sub(self):
        from tests.test_3316_pull_ab import sr_scope
        from tests.test_panel_rf_js import run

        out = run(sr_scope() + r"""
const REQS = [];
let devSubOn = false, devSubSeq = 1;
window.KaskadPanel.req = async (method, path, body) => {
  REQS.push({ method, path, body: body || null });
  if (method === "GET" && path === "/api/gw/devices/d-00000001/sub") {
    return { ok: true, enabled: devSubOn, url: devSubOn ? "https://demo.test/s/d/tok-" + devSubSeq : null,
      path: devSubOn ? "/s/d/tok-" + devSubSeq : null, devices: 1, carries: ["vless", "awg3"], empty_note: "" };
  }
  if (method === "POST" && path === "/api/gw/devices/d-00000001/sub") {
    if (body && body.action === "enable") { devSubOn = true; }
    else if (body && body.action === "rotate") { devSubOn = true; devSubSeq += 1; }
    else if (body && body.action === "disable") { devSubOn = false; }
    return { ok: true, enabled: devSubOn, url: devSubOn ? "https://demo.test/s/d/tok-" + devSubSeq : null,
      path: devSubOn ? "/s/d/tok-" + devSubSeq : null, devices: 1, carries: ["vless", "awg3"], empty_note: "" };
  }
  if (method === "GET" && path === "/api/gw/devices/d-00000001/sub/plan") {
    return { ok: true, device: { id: "d-00000001", name: "Телефон Мамы", enabled: true },
      user: { id: "u-00000001", name: "Мама", enabled: true }, title: "Телефон Мамы", recipe: null,
      lines: [{ device: "d-00000001", kind: "vless", name: "Home · VLESS · Телефон Мамы", ipv6: false }],
      devices: [{ id: "d-00000001", name: "Телефон Мамы", src: "own", tpl: null, from: [], fallback: false, skipped: [],
        rows: [{ kind: "vless", ok: true, why: null, text: "" }] }] };
  }
  return {};
};
ANSWERS["cfg.get"] = (level, id) => ({
  level, id, name: level === "ugroup" ? "Семья" : "Телефон Мамы",
  sub: { src: "own", ver: "v-1", value: { v: 2, clean_names: true, rows: [{ kind: "vless", addr: "main" }] },
    from: [{ level, id, name: "x" }], tpl: null, skipped: [], title: { value: null, src: "default", from: [], tpl: null } },
});
ANSWERS["cfg.put"] = () => ({ ok: true, ver: "v-2" });
""", r"""
// Open group recipe and save with prefix
PART.openGroup("ug-112233", { group: { id: "ug-112233", name: "Семья" } });
await settle();
const gDlg = DLG[DLG.length - 1];
const gPref = gDlg.body.querySelector("[data-sr-prefix]");
gPref.value = "Fam"; gPref.dispatch("input");
btn(gDlg.foot, t("c.save")).click();
await settle();

// Open device recipe + standalone per-device subscription
PART.openDevice("d-00000001", { device: { id: "d-00000001", name: "Телефон Мамы" } });
await settle();
const dDlg = DLG[DLG.length - 1];
const beforeText = dDlg.body.querySelector("[data-sr-devsub]").textContent;
dDlg.body.querySelector("[data-sr-devsub-on]").click();
await settle();
const urlAfterEn = dDlg.body.querySelector("[data-sr-devsub-url]").querySelector(".gx-code__text").textContent;
dDlg.body.querySelector("[data-sr-devsub-rot]").click();
await settle();
const urlAfterRot = dDlg.body.querySelector("[data-sr-devsub-url]").querySelector(".gx-code__text").textContent;
dDlg.body.querySelector("[data-sr-devsub-off]").click();
await settle();
const afterDisUrl = dDlg.body.querySelector("[data-sr-devsub-url]");

// Save own device recipe with clean_names toggled
dDlg.body.querySelector("[data-sr-clean]").click();
btn(dDlg.foot, t("c.save")).click();
await settle();

console.log(JSON.stringify({
  groupPut: CALLS.filter((c) => c.name === "cfg.put" && c.args[0] === "ugroup"),
  devicePut: CALLS.filter((c) => c.name === "cfg.put" && c.args[0] === "device"),
  reqs: REQS,
  beforeText, urlAfterEn, urlAfterRot, hasUrlAfterDis: !!afterDisUrl,
}));
""")
        self.assertEqual(len(out["groupPut"]), 1)
        self.assertEqual(out["groupPut"][0]["args"][2]["value"]["own"]["prefix"], "Fam")
        self.assertEqual(out["groupPut"][0]["args"][2]["value"]["own"]["v"], 2)
        self.assertEqual(len(out["devicePut"]), 1)
        self.assertEqual(out["devicePut"][0]["args"][1], "d-00000001")
        self.assertEqual(out["urlAfterEn"], "https://demo.test/s/d/tok-1")
        self.assertEqual(out["urlAfterRot"], "https://demo.test/s/d/tok-2")
        self.assertFalse(out["hasUrlAfterDis"])
        paths = [(r["method"], r["path"]) for r in out["reqs"]]
        self.assertIn(("GET", "/api/gw/devices/d-00000001/sub"), paths)
        self.assertIn(("GET", "/api/gw/devices/d-00000001/sub/plan"), paths)
        self.assertIn(("POST", "/api/gw/devices/d-00000001/sub"), paths)

    def test_dev_sub_stream_mode_masks_bearer_url(self):
        # S5: when KaskadStream.on = true, raw /s/d/<token> is absent from DOM text and input values
        from tests.test_3316_pull_ab import sr_scope
        from tests.test_panel_rf_js import run

        stream_override = sr_scope().replace(
            "const isPhone = () => false, SM = () => false, KS = null,",
            """window.KaskadStream = {
  on: true,
  secret(text, o) {
    const s = el("span", { class: "ks-sec", text: "••••••••" });
    const eye = el("button", { type: "button", class: "ks-eye", "aria-label": (o && o.what) || "secret" });
    return { el: s, eye };
  },
};
const isPhone = () => false, SM = () => Boolean(window.KaskadStream && window.KaskadStream.on), KS = window.KaskadStream,""",
        )
        out = run(stream_override + r"""
let COPIED = "";
const copyText = async (txt) => { COPIED = String(txt); return true; };
window.KaskadPanel.req = async (method, path) => {
  if (method === "GET" && path === "/api/gw/devices/d-00000001/sub") {
    return { ok: true, enabled: true, url: "https://demo.test/s/d/secret-bearer-token-999",
      path: "/s/d/secret-bearer-token-999", devices: 1, carries: ["vless"], empty_note: "" };
  }
  return {};
};
""", r"""
const p = PART.devSubPanel("d-00000001", {});
await settle();
const allText = p.el.textContent;
const inputVals = p.el.querySelectorAll("input").map((i) => String(i.value || ""));
const copyBtn = p.el.querySelector(".ga-btn--copy") || p.el.querySelectorAll("button").find((b) => /Скопировать|Copy/.test(b.textContent));
if (copyBtn) copyBtn.click();
await settle();
console.log(JSON.stringify({ allText, inputVals, hasMask: !!p.el.querySelector(".ks-sec"), copied: COPIED }));
""")
        self.assertTrue(out["hasMask"])
        self.assertNotIn("/s/d/secret-bearer-token-999", out["allText"])
        self.assertNotIn("secret-bearer-token-999", out["allText"])
        for v in out["inputVals"]:
            self.assertNotIn("secret-bearer-token-999", v)
        self.assertEqual(out["copied"], "https://demo.test/s/d/secret-bearer-token-999")


@unittest.skipUnless(HAS_NODE, "no node")
class Cluster1UgroupsHooksTest(unittest.TestCase):
    def test_ugroups_exposes_group_own_recipe_and_device_sub_hooks(self):
        from tests.test_3316_levels_ui import ug_scope
        from tests.test_panel_rf_js import run

        out = run(ug_scope() + r"""
const OPENED = [];
ANSWERS["ugroups.paths"] = () => ({ ver: "vp-1", devices: [
  { device: { id: "d-00000001", name: "Телефон Папы" }, user: { id: "u-00000001", name: "Папа" },
    route: { src: "ugroup", value: { via: "pool", fail: "block" }, from: [{ level: "ugroup", id: "ug-1a2b3c", name: "Семья" }], tpl: null, broken: null },
    ru: { src: "default", value: { rules: "all_exit", ru_via: "direct" }, from: [{ level: "server" }], tpl: null, broken: null } },
] });
ANSWERS["cfg.get"] = () => ({ level: "ugroup", id: "ug-1a2b3c", name: "Семья",
  path: { ver: "vp-1", route: { src: "own", value: { via: "pool", fail: "block" }, from: [{ level: "ugroup", id: "ug-1a2b3c" }], tpl: null, broken: null },
    ru: { src: "default", value: { rules: "all_exit", ru_via: "direct" }, from: [{ level: "server" }], tpl: null, broken: null } },
  sub: { ver: "vs-1", src: "default", value: null, from: [{ level: "server" }], tpl: null, skipped: [], title: { value: null, src: "default", from: [], tpl: null } },
});
window.KaskadPanel.loadPart = (name) => Promise.resolve(name === "sub-recipe" ? {
  openGroup: (gid, o) => { OPENED.push({ fn: "openGroup", gid, name: o && o.group && o.group.name }); },
  openDevice: (did, o) => { OPENED.push({ fn: "openDevice", did, name: o && o.device && o.device.name }); },
} : {});
""", r"""
PT.build(ROOT, { focus: "ug-1a2b3c" });
await settle();
const ownBtn = ROOT.querySelector("[data-ug-subown]");
const devBtn = ROOT.querySelector("[data-ug-devsub]");
if (ownBtn) ownBtn.click();
if (devBtn) devBtn.click();
await settle();
console.log(JSON.stringify({ hasOwnBtn: !!ownBtn, hasDevBtn: !!devBtn, opened: OPENED }));
""")
        self.assertTrue(out["hasOwnBtn"])
        self.assertTrue(out["hasDevBtn"])
        self.assertEqual([x["fn"] for x in out["opened"]], ["openGroup", "openDevice"])
        self.assertEqual(out["opened"][0]["gid"], "ug-1a2b3c")
        self.assertEqual(out["opened"][1]["did"], "d-00000001")


@unittest.skipUnless(HAS_NODE, "no node")
class Cluster1MockCfgTest(unittest.TestCase):
    def test_mock_cfg_v2_own_recipes_and_device_sub_routes(self):
        script = r"""
const fs = require("fs");
global.window = global;
global.document = { documentElement: { lang: "ru" } };
global.location = { href: "http://127.0.0.1/?mock=1", search: "?mock=1" };
eval(fs.readFileSync(process.argv[2], "utf8"));
eval(fs.readFileSync(process.argv[3], "utf8"));
const M = window.KASKAD_MOCK;
async function req(method, path, body) {
  const init = { method, headers: { Accept: "application/json" } };
  if (body !== undefined) init.body = JSON.stringify(body);
  const r = await M.fetch("http://127.0.0.1" + path, init);
  return [r.status, await r.json()];
}
(async () => {
  const g0 = await req("GET", "/api/gw/cfg/ugroup/ug-5a6b7c");
  const gPut = await req("PUT", "/api/gw/cfg/ugroup/ug-5a6b7c", {
    section: "sub", ver: g0[1].sub.ver,
    value: { own: { v: 2, title: "Семья", prefix: "Fam", addr_mode: "domain",
      rows: [{ kind: "vless", addr: "domain", name: "{device} · {protocol}" }] } },
  });
  const d0 = await req("GET", "/api/gw/cfg/device/d-7ae67ae0");
  const dEmpty = await req("PUT", "/api/gw/cfg/device/d-7ae67ae0?dry=1", { section: "sub", value: { own: { rows: [] } } });
  const dPut = await req("PUT", "/api/gw/cfg/device/d-7ae67ae0", {
    section: "sub", ver: d0[1].sub.ver,
    value: { own: { v: 2, clean_names: true, rows: [{ kind: "vless", addr: "ip", name: "{device} · {protocol}" }] } },
  });
  const ds0 = await req("GET", "/api/gw/devices/d-7ae67ae0/sub");
  const ds1 = await req("POST", "/api/gw/devices/d-7ae67ae0/sub", { action: "enable" });
  const ds2 = await req("POST", "/api/gw/devices/d-7ae67ae0/sub", { action: "rotate" });
  const ds3 = await req("POST", "/api/gw/devices/d-7ae67ae0/sub", { action: "disable" });
  const dp = await req("GET", "/api/gw/devices/d-7ae67ae0/sub/plan");
  console.log(JSON.stringify({ gPut, dEmpty, dPut, ds0, ds1, ds2, ds3, dp }));
})();
"""
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "mock_c1.js")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(script)
            r = subprocess.run(
                ["node", p, os.path.join(STATIC, "dev-mock.js"), os.path.join(STATIC, "dev-mock-cfg.js")],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
            )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        out = json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(out["gPut"][0], 200)
        self.assertEqual(out["gPut"][1]["sub"]["src"], "own")
        self.assertEqual(out["dEmpty"][0], 400)
        self.assertEqual(out["dPut"][0], 200)
        self.assertEqual(out["dPut"][1]["sub"]["src"], "own")
        self.assertFalse(out["ds0"][1]["enabled"])
        self.assertTrue(out["ds1"][1]["enabled"])
        self.assertTrue(out["ds2"][1]["enabled"])
        self.assertNotEqual(out["ds1"][1]["url"], out["ds2"][1]["url"])
        self.assertFalse(out["ds3"][1]["enabled"])
        self.assertEqual(out["dp"][0], 200)
        self.assertEqual(out["dp"][1]["device"]["id"], "d-7ae67ae0")
        self.assertTrue(any("VLESS" in line["name"] for line in out["dp"][1]["lines"]))
        self.assertNotIn("/s/d/", json.dumps(out["dp"][1]))


@unittest.skipUnless(HAS_NODE, "no node")
class Cluster1AddressesVlessTest(unittest.TestCase):
    def test_sub_preview_v6_entry_hint_and_vless_tls_card(self):
        from tests.test_3317_adr_view import ADR_JS, S6, base_doc

        harness = r"""
const fs = require("fs");
function mk(tag, a, ...kids) {
  const listeners = {};
  const o = { tag, a: Object.assign({}, a || {}), kids: [], style: {}, dataset: {}, value: "",
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    fire(ev) { (listeners[ev] || []).forEach((fn) => fn({ target: o })); },
    click() { if (o._onClick) o._onClick(); o.fire("click"); },
    setAttribute(k, v) { o.a[k] = v; },
    append(...c) { c.forEach(push); }, appendChild(c) { push(c); return c; },
    replaceChildren(...c) { o.kids = []; c.forEach(push); },
    classList: { add() {}, remove() {}, toggle() {} },
    querySelectorAll(sel) {
      const out = [];
      const walk = (n) => {
        if (!n || typeof n !== "object") return;
        const m = /^\[([^\]]+)\]$/.exec(sel);
        if (m && n.a && n.a[m[1]] !== undefined) out.push(n);
        else if (sel.startsWith(".") && String(n.a.class || "").split(/\s+/).indexOf(sel.slice(1)) >= 0) out.push(n);
        else if (n.tag === sel) out.push(n);
        (n.kids || []).forEach(walk);
      };
      walk(o); return out;
    },
    querySelector(sel) { return o.querySelectorAll(sel)[0] || null; },
  };
  function push(k) { if (k === null || k === undefined || k === false) return; if (Array.isArray(k)) { k.forEach(push); return; } o.kids.push(k); }
  if (o.a.text !== undefined && o.a.text !== null) o.kids.push(String(o.a.text));
  kids.forEach(push);
  return o;
}
const t = (k, p) => (p ? k + JSON.stringify(p) : k);
const U = {
  btn: (label, kind, onClick, o) => { const b = mk("button", { disabled: o && o.disabled ? true : null }, label); b._onClick = onClick; return b; },
  al: (tone, head, body) => mk("div", { class: "gx-al" }, head, body),
};
const CALLS = [], TOASTS = [], DLGS = [];
let part = null, putMode = "ok", srvFp = "chrome", srvAlpn = "http/1.1", srvVer = "v-1";
global.window = { KaskadPanel: {
  el: mk, t, U, tn: (k, n) => k + ":" + n,
  icon: (n, s) => mk("svg", { "data-ic": n, "data-s": String(s) }),
  isPhone: () => false, R: {},
  toast: (a, b, c) => { TOASTS.push([a, b, c]); },
  openDialog: (o) => {
    const d = { box: mk("div"), foot: [], setFoot(bs) { d.foot = bs; }, close(v) { if (o.onClose) o.onClose(v); } };
    DLGS.push({ o, d });
    return d;
  },
  req: async (method, path, body) => {
    CALLS.push({ method, path, body: body || null });
    if (method === "GET") return { ok: true, fp: srvFp, fp_choices: ["chrome", "firefox", "safari", "ios", "android", "edge", "random"],
      alpn: srvAlpn, alpn_choices: ["http/1.1", "h2", "h2,http/1.1"], ver: srvVer };
    if (method === "PUT" && putMode === "confirm" && !(body && body.yes)) {
      const e = new Error("Need confirm"); e.status = 409; e.data = { need: "yes", consequences: ["reissue"] };
      throw e;
    }
    srvFp = body.fp; srvAlpn = body.alpn; srvVer = "v-2";
    return { ok: true, fp: srvFp, alpn: srvAlpn, ver: srvVer, text: "Saved VLESS" };
  },
  part(n, d) { part = d; },
} };
eval(fs.readFileSync(process.env.ADR_JS, "utf8"));
const txt = (o) => (typeof o === "string" ? o : o && o.kids ? o.kids.map(txt).join(" ") : "");
const DOC = JSON.parse(process.env.DOC);

(async () => {
  // 1. giveBlock preview + static IPv6 entry hint
  const g1 = part.pure.withDoc(DOC, (P) => {
    const gb = P.giveBlock();
    return {
      hasPrev: !!gb.querySelector("[data-adr-sub-prev]"),
      prevText: txt(gb.querySelector("[data-adr-sub-prev]")),
      lgText: gb.querySelectorAll(".kk-mip-ub__lg").map(txt),
      fullText: txt(gb),
    };
  });
  // 2. IPv6 entry hint states: dynamic SLAAC, kernel off, no IPv6
  const docDyn = JSON.parse(JSON.stringify(DOC));
  docDyn.addresses6[0].dynamic = true;
  const hDyn = part.pure.withDoc(docDyn, (P) => txt(P.v6EntryHintBlock(docDyn.give, [docDyn.give.items[3]])));
  const docOff = JSON.parse(JSON.stringify(DOC));
  docOff.page.v6 = []; docOff.addresses6 = []; docOff.ipv6_off = true;
  const hOff = part.pure.withDoc(docOff, (P) => txt(P.v6EntryHintBlock(docOff.give, [])));
  const docNone = JSON.parse(JSON.stringify(DOC));
  docNone.page.v6 = []; docNone.addresses6 = []; docNone.ipv6_off = false;
  const hNone = part.pure.withDoc(docNone, (P) => txt(P.v6EntryHintBlock(docNone.give, [])));

  // 3. VLESS uTLS/ALPN card + 409 need: "yes" confirm flow
  putMode = "confirm";
  const vRes = await part.pure.withDoc(DOC, async (P) => {
    await P.loadVless();
    const card = P.vlessTlsCard();
    const fpSel = card.querySelector("[data-adr-vless-fp]");
    const alpnSel = card.querySelector("[data-adr-vless-alpn]");
    const fpOpts = fpSel.kids.map((o) => o.a.value);
    const alpnOpts = alpnSel.kids.map((o) => o.a.value);
    fpSel.value = "firefox"; fpSel.fire("change");
    alpnSel.value = "h2,http/1.1"; alpnSel.fire("change");
    const p = P.saveVless();
    await new Promise((r) => setTimeout(r, 10));
    // Confirm dialog opened on 409 need: "yes" -> click confirm button
    const confirmBtn = DLGS[0] && DLGS[0].d.foot[1];
    if (confirmBtn) confirmBtn.click();
    const saved = await p;
    return { fpOpts, alpnOpts, saved, fpNow: P.S.vless.fp, alpnNow: P.S.vless.alpn, dlgs: DLGS.length };
  });
  // 4. Random / Randomized / Randomized no ALPN: the warning plashka under the selects; a browser preset: none
  const fpWarn = await part.pure.withDoc(DOC, async (P) => {
    await P.loadVless();
    const out = {};
    ["randomized", "random", "randomizednoalpn", "safari", "chrome"].forEach((fp) => {
      P.S.vless.fp = fp;
      const w = P.vlessTlsCard().querySelector("[data-adr-vless-fpwarn]");
      out[fp] = w ? txt(w) : "";
    });
    return out;
  });
  console.log(JSON.stringify({ g1, hDyn, hOff, hNone, vRes, fpWarn, calls: CALLS, toasts: TOASTS }));
})();
"""
        env = dict(os.environ, ADR_JS=ADR_JS, DOC=json.dumps(base_doc()))
        r = subprocess.run(["node", "-e", harness], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        out = json.loads(r.stdout.decode("utf-8"))
        self.assertTrue(out["g1"]["hasPrev"])
        self.assertIn("adr.subPrev.cap", out["g1"]["prevText"])
        self.assertIn("adr.v6Entry.readyStatic", out["g1"]["fullText"])
        self.assertIn(S6, out["g1"]["fullText"])
        # Ensure kk-mip-ub__lg still has NO user count numbers
        for lg in out["g1"]["lgText"]:
            for n in ("17", "29", "31", "77"):
                self.assertNotIn(n, lg)
        self.assertIn("adr.v6Entry.readyDyn", out["hDyn"])
        self.assertIn("adr.v6Entry.kernelOff", out["hOff"])
        self.assertIn("adr.v6Entry.none", out["hNone"])
        self.assertEqual(out["vRes"]["fpOpts"], ["chrome", "firefox", "safari", "ios", "android", "edge", "random"])
        self.assertEqual(out["vRes"]["alpnOpts"], ["http/1.1", "h2", "h2,http/1.1"])
        for fp in ("randomized", "random", "randomizednoalpn"):
            self.assertIn("adr.vless.fpRandomW", out["fpWarn"][fp], fp)
        self.assertEqual((out["fpWarn"]["safari"], out["fpWarn"]["chrome"]), ("", ""))
        self.assertEqual(out["vRes"]["dlgs"], 1)
        self.assertTrue(out["vRes"]["saved"])
        self.assertEqual(out["vRes"]["fpNow"], "firefox")
        self.assertEqual(out["vRes"]["alpnNow"], "h2,http/1.1")
        puts = [c for c in out["calls"] if c["method"] == "PUT"]
        self.assertEqual(len(puts), 2)
        self.assertEqual(puts[0]["body"], {"fp": "firefox", "alpn": "h2,http/1.1", "ver": "v-1"})
        self.assertEqual(puts[1]["body"], {"fp": "firefox", "alpn": "h2,http/1.1", "ver": "v-1", "yes": True})

    def test_dev_mock_adr_vless_settings_routes(self):
        script = r"""
const fs = require("fs");
global.window = global;
global.document = { documentElement: { lang: "en" } };
global.location = { href: "http://127.0.0.1/?mock=1", search: "?mock=1" };
window.KASKAD_MOCK = { fetch: async () => new Response("{}", { status: 404 }) };
eval(fs.readFileSync(process.argv[2], "utf8"));
const M = window.KASKAD_MOCK;
async function req(method, path, body) {
  const init = { method, headers: { Accept: "application/json" } };
  if (body !== undefined) init.body = JSON.stringify(body);
  const r = await M.fetch("http://127.0.0.1" + path, init);
  return [r.status, await r.json()];
}
(async () => {
  const g0 = await req("GET", "/api/gw/inbounds/vless/settings");
  const settings = "/api/gw/inbounds/vless/settings";
  const preview = await req("PUT", settings, { fp: "safari", alpn: "h2", dry: true });
  const query = await req("PUT", settings + "?dry=1", { alpn: "h2", ver: g0[1].ver });
  const invalid = await req("PUT", settings, { fp: "invalid", dry: true });
  const missing = await req("PUT", settings, { fp: "safari" });
  const afterDry = await req("GET", settings);
  const badFp = await req("PUT", "/api/gw/inbounds/vless/settings", { fp: "invalid", ver: g0[1].ver });
  const badAlpn = await req("PUT", "/api/gw/inbounds/vless/settings", { alpn: "h3", ver: g0[1].ver });
  const okPut = await req("PUT", "/api/gw/inbounds/vless/settings", { fp: "safari", alpn: "h2", ver: g0[1].ver });
  const stale = await req("PUT", "/api/gw/inbounds/vless/settings", { fp: "ios", ver: g0[1].ver });
  const g1 = await req("GET", "/api/gw/inbounds/vless/settings");
  // Also verify merging into a live 200 base response (preserving port/ports/front/ver) and delegating port PUT
  const baseCalls = [];
  window.KASKAD_MOCK = {
    fetch: async (u, init) => {
      const m = (init && init.method) || "GET";
      baseCalls.push([m, init && init.body ? JSON.parse(init.body) : null]);
      if (m === "GET") return new Response(JSON.stringify({ ok: true, kind: "vless", port: 8443, ports: ["8443/tcp"], front: true, ver: "mockver-vless-1" }), { status: 200 });
      return new Response(JSON.stringify({ ok: true, kind: "vless", port: 9443, ver: "mockver-vless-2" }), { status: 200 });
    }
  };
  eval(fs.readFileSync(process.argv[2], "utf8"));
  const M2 = window.KASKAD_MOCK;
  async function req2(method, path, body) {
    const init = { method, headers: { Accept: "application/json" } };
    if (body !== undefined) init.body = JSON.stringify(body);
    const r = await M2.fetch("http://127.0.0.1" + path, init);
    return [r.status, await r.json()];
  }
  const mg0 = await req2("GET", "/api/gw/inbounds/vless/settings");
  const mpPort = await req2("PUT", "/api/gw/inbounds/vless/settings", { port: 9443, ver: mg0[1].ver });
  const mpFp = await req2("PUT", "/api/gw/inbounds/vless/settings", { fp: "firefox", ver: mpPort[1].ver });
  console.log(JSON.stringify({ g0, preview, query, invalid, missing, afterDry, badFp, badAlpn, okPut, stale, g1, mg0, mpPort, mpFp, baseCalls }));
})();
"""
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "mock_adr_vless.js")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(script)
            r = subprocess.run(
                ["node", p, os.path.join(STATIC, "dev-mock-adr.js")],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
            )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        out = json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(out["g0"][0], 200)
        self.assertEqual(out["afterDry"], out["g0"])
        for key in ("preview", "query"):
            self.assertEqual(out[key][0], 200)
            self.assertTrue(out[key][1]["dry"])
            self.assertEqual(out[key][1]["plan"]["changed"]["alpn"], {"old": "http/1.1", "new": "h2"})
        self.assertEqual(out["preview"][1]["changed"]["fp"], {"old": "chrome", "new": "safari"})
        self.assertNotIn("fp", out["query"][1]["changed"])
        self.assertEqual(out["invalid"][0], 400)
        self.assertEqual(out["invalid"][1]["data"]["field"], "fp")
        self.assertEqual(out["missing"][0], 400)
        self.assertEqual(out["missing"][1]["code"], "ver_required")
        self.assertEqual(out["g0"][1]["fp"], "chrome")
        self.assertEqual(out["g0"][1]["alpn"], "http/1.1")
        self.assertEqual(out["badFp"][0], 400)
        self.assertEqual(out["badAlpn"][0], 400)
        self.assertEqual(out["okPut"][0], 200)
        self.assertEqual(out["stale"][0], 409)
        self.assertEqual(out["stale"][1]["code"], "object_changed")
        self.assertEqual(out["g1"][1]["fp"], "safari")
        self.assertEqual(out["g1"][1]["alpn"], "h2")
        self.assertEqual(out["mg0"][0], 200)
        self.assertEqual(out["mg0"][1]["port"], 8443)
        self.assertEqual(out["mg0"][1]["ports"], ["8443/tcp"])
        self.assertTrue(out["mg0"][1]["front"])
        self.assertEqual(out["mg0"][1]["ver"], "mockver-vless-1")
        self.assertEqual(out["mg0"][1]["fp"], "chrome")
        self.assertEqual(out["mpPort"][0], 200)
        self.assertEqual(out["mpPort"][1]["port"], 9443)
        self.assertEqual(out["mpPort"][1]["fp"], "chrome")
        self.assertEqual(out["mpFp"][0], 200)
        self.assertEqual(out["mpFp"][1]["fp"], "firefox")
        self.assertEqual([c[0] for c in out["baseCalls"]], ["GET", "PUT"])

    def test_vless_card_title_is_mode_neutral(self):
        # P3: VLESS uTLS/ALPN card title must not claim "Reality" unconditionally (applies in TLS mode too)
        for fname in ("pages/addresses-i18n-ru.js", "pages/addresses-i18n-en.js"):
            with open(os.path.join(STATIC, fname), encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn('"adr.vless.title": "VLESS · uTLS', txt, fname)
            self.assertNotIn('"adr.vless.title": "VLESS Reality', txt, fname)


if __name__ == "__main__":
    unittest.main()
