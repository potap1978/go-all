"""Owner 11.12: uTLS Safari by default for a NEW VLESS inbound and a new goVLESS exit node, the full fingerprint list of
the pinned Xray 26.3.27 (Random / Randomized warn in the panel), and more Xray core options: the version picker of the
last releases and the weekly check switch (0600 prefs, one bot message per new version)."""

import io
import json
import os
import re
import stat
import unittest
from unittest import mock
from urllib.parse import parse_qsl, urlparse

from kaskad import secrets as ksecrets, state
from kaskad.errors import KaskadError
from kaskad.gw import model, ops, xray
from kaskad.gw.inbounds import vless as vin
from kaskad.gw.nodes import kik
from kaskad.sysrun import FakeRunner
from tests.gw.test_vless_fp_alpn import _call_route
from tests.helpers import RootCase
from kaskad.panel import api

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


class FpConstantsTest(unittest.TestCase):
    def test_new_inbound_gets_safari_old_record_keeps_chrome(self):
        self.assertEqual(vin.FINGERPRINT_NEW, "safari")
        self.assertEqual(ops.fresh_fields("vless")["fp"], "safari")
        self.assertEqual(vin.fp_of({}), "chrome")                 # a record of an older version: links never change
        self.assertEqual(vin.fp_of({"fp": "chrome"}), "chrome")

    def test_full_xray_list_accepted_and_bad_rejected(self):
        for fp in ("safari", "chrome", "firefox", "ios", "android", "edge", "360", "qq", "random", "randomized",
                   "randomizednoalpn"):
            self.assertEqual(vin.validate_fp(fp.upper()), fp)
        self.assertEqual(set(vin.FP_RANDOM), {"random", "randomized", "randomizednoalpn"})
        for bad in ("unsafe", "opera", "randomized\n", "safari&x=1", "hellochrome_120", ""):
            with self.assertRaises(KaskadError):
                vin.validate_fp(bad)

    def test_exit_node_default_safari_and_enum(self):
        src = open(os.path.join(ROOT, "lib", "kaskad", "gw", "nodes", "flow.py"), encoding="utf-8").read()
        self.assertIn('fp=opts.get("gv_fp") or "safari"', src)
        self.assertNotIn('or "chrome"', src)
        self.assertTrue(kik._PROD_GV["fp"])                       # goVLESS's own list stays (safari, randomized in it)


class FpLinksTest(RootCase):
    def setUp(self):
        super().setUp()
        self.runner = FakeRunner()
        p = mock.patch.object(api, "runner", return_value=self.runner)
        p.start()
        self.addCleanup(p.stop)
        st = state.empty()
        st["engine"] = "nft"
        st["gateway"]["enabled"] = True
        st["gateway"]["host"] = "198.51.100.10"
        u = model.add_user(st, "Alice")
        d = model.add_device(st, u["id"], "Phone", access=("vless",))
        st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 8443, "security": "reality",
                                              "sni": "www.example.com", "dest": "www.example.com:443", "mask": "list"}
        sec = ksecrets.load()
        vin.VlessInbound().prepare(st, sec, self.runner)
        state.save(st)
        sec.save()
        self.did = d["id"]

    def link_fp(self):
        doc = ops.issue(self.runner, self.did, inbound="vless", mark=False)
        link = next(it["body"] for it in doc["items"] if it["format"] == "link")
        return dict(parse_qsl(urlparse(link).query))["fp"]

    def test_legacy_record_prepare_keeps_chrome(self):
        self.assertEqual(model.inbound(state.load(), "vless")["fp"], "chrome")
        self.assertEqual(self.link_fp(), "chrome")

    def test_randomized_written_and_emitted_in_link(self):
        for fp in ("randomized", "randomizednoalpn", "360"):
            st = state.load()
            st["gateway"]["inbounds"]["vless"]["fp"] = vin.validate_fp(fp)
            state.save(st)
            self.assertEqual(self.link_fp(), fp)

    def test_settings_view_offers_default_and_random(self):
        status, view = _call_route("GET", "/api/gw/inbounds/vless/settings")
        self.assertEqual(status, 200)
        self.assertEqual(view["fp_default"], "safari")
        self.assertEqual(view["fp_random"], ["random", "randomized", "randomizednoalpn"])
        self.assertIn("randomized", view["fp_choices"])
        with self.assertRaises(Exception):
            _call_route("PUT", "/api/gw/inbounds/vless/settings", {"fp": "unsafe", "dry": True})


def _resp(doc):
    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    return R(json.dumps(doc).encode("utf-8"))


def _rel(ver, pre=False, assets=True):
    names = [xray.XRAY_RELEASE_ASSETS[xray.arch()], xray.XRAY_RELEASE_ASSETS[xray.arch()] + ".dgst"] if assets else []
    return {"tag_name": "v" + ver, "prerelease": pre, "draft": False, "published_at": "2026-01-01T00:00:00Z",
            "assets": [{"name": n, "browser_download_url": xray.GITHUB_DOWNLOAD_PREFIX + "v%s/%s" % (ver, n)}
                       for n in names]}


@unittest.skipUnless(xray.XRAY_RELEASE_ASSETS.get(xray.arch()), "no Xray asset for this arch")
class CoreOptionsTest(RootCase):
    def test_recent_releases_filters_and_limits(self):
        doc = [_rel("26.12.1", pre=True), _rel("26.11.9"), _rel("26.10.2", assets=False)] + \
              [_rel("26.%d.1" % m) for m in (9, 8, 7, 6, 5, 4)]
        got = xray.recent_releases(urlopen=lambda req, timeout=0: _resp(doc))
        self.assertEqual([r["version"] for r in got], ["26.11.9", "26.9.1", "26.8.1", "26.7.1", "26.6.1"])
        self.assertEqual(xray.recent_releases(urlopen=mock.Mock(side_effect=OSError("down"))), [])

    def test_prefs_0600_and_weekly_news_once(self):
        self.assertEqual(xray.weekly_news(now=10 ** 9, urlopen=mock.Mock(side_effect=AssertionError)), (None, None))
        xray.save_prefs(auto_check=True)
        self.assertEqual(stat.S_IMODE(os.stat(xray.prefs_path()).st_mode), 0o600)
        latest = {"ok": True, "latest_version": "26.11.9", "current_version": "26.3.27", "update_available": True}
        with mock.patch.object(xray, "check_latest_release", return_value=latest) as chk:
            self.assertEqual(xray.weekly_news(now=10 ** 9), ("26.11.9", "26.3.27"))
            self.assertEqual(xray.weekly_news(now=10 ** 9 + 3600), (None, None))      # the week is claimed
            xray.mark_notified("26.11.9")
            self.assertEqual(xray.weekly_news(now=10 ** 9 + xray.WEEK + 1), (None, None))  # said once
            self.assertEqual(chk.call_count, 2)
        self.assertEqual(xray.load_prefs()["latest"], "26.11.9")

    def test_prefs_route_and_status_chip(self):
        status, doc = _call_route("PUT", "/api/gw/xray/prefs", {"auto_check": True})
        self.assertEqual((status, doc["auto_check"]), (200, True))
        with self.assertRaises(Exception):
            _call_route("PUT", "/api/gw/xray/prefs", {"auto_check": "yes"})
        xray.save_prefs(latest="99.1.1")
        status, st = _call_route("GET", "/api/gw/xray/status")
        self.assertEqual((st["auto_check"], st["latest_seen"]), (True, "99.1.1"))

    def test_monitor_says_a_new_core_once(self):
        from kaskad.bot import monitor
        sent = []
        stub = mock.Mock(sync=True, _send=lambda text, markup=None: sent.append(text) or True)
        monitor.Monitor.xray_tick(stub)                          # switch off: nothing, no network
        self.assertEqual(sent, [])
        xray.save_prefs(auto_check=True)
        with mock.patch.object(xray, "weekly_news", return_value=("26.11.9", "26.3.27")):
            monitor.Monitor.xray_tick(stub)
        self.assertEqual(len(sent), 1)
        self.assertIn("26.11.9", sent[0])
        self.assertEqual(xray.load_prefs()["notified"], "26.11.9")

    def test_check_route_returns_releases(self):
        latest = {"ok": True, "latest_version": "26.11.9", "current_version": "26.3.27", "update_available": True,
                  "releases": [{"version": "26.11.9", "published_at": ""}]}
        with mock.patch.object(xray, "check_latest_release", return_value=latest) as chk:
            status, doc = _call_route("POST", "/api/gw/xray/check", {})
        chk.assert_called_once_with(with_releases=True)
        self.assertEqual(doc["releases"][0]["version"], "26.11.9")
        self.assertEqual(xray.load_prefs()["latest"], "26.11.9")


class PanelFpUiContractTest(unittest.TestCase):
    def test_app_and_i18n(self):
        app = open(os.path.join(STATIC, "app.js"), encoding="utf-8").read()
        self.assertIn('"data-ps-fp-warn"', app)
        self.assertRegex(app, r'fpRnd\.indexOf\(st\.fpSel\) >= 0 \? U\.al\("warning", null, t\("ps\.fpRandomW"\)\)')
        self.assertIn('setAttribute("data-xray-target"', app)
        self.assertIn('prefs: (b) => request("PUT", "/api/gw/xray/prefs", b)', app)
        keys = ("ps.fpRec", "ps.fpMore", "ps.fpRandomD", "ps.fpRandomizedD", "ps.fpRandomW", "xr.target", "xr.tLatest",
                "xr.tPin", "xr.installBtn", "xr.auto", "xr.autoD", "xr.autoOn", "xr.autoOff")
        for lang in ("ru", "en"):
            src = open(os.path.join(STATIC, "i18n-%s.js" % lang), encoding="utf-8").read()
            for k in keys:
                self.assertIn('"%s":' % k, src, (lang, k))
        en = open(os.path.join(STATIC, "i18n-en.js"), encoding="utf-8").read()
        line = re.search(r'"ps\.fpRandomW": "([^"]*)"', en).group(1)
        self.assertFalse(re.search("[А-Яа-яЁё]", line))


if __name__ == "__main__":
    unittest.main()
