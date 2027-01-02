"""3.3.7.17, the shared TCP 443, step С3 (SPEC-TT §5.3–§5.4, §6.2–§6.3, §8 С3) — the surfaces on the node of С2
(tests/gw/test_sni443_c2.py RouterCase: the site, VLESS, xray, nginx and the router under a fake systemd):

* ``GET/PUT /api/site/shared443``: the price before the action (409 ``confirm``, nothing written), the refusals of the
  plan (409 ``site_on_443``, ``no_stream``, ``no_client_ip``, ``nothing``), ``busy``, a stale ``ver``, a failure after
  the snapshot (500, ``data.restored``), on and off for real;
* ``kaskadctl site shared443 status|off``: the line «Перед откатом версии» while on; switching on — the panel only;
* П-5 REV-C2: layout (d) without TrustTunnel — «nothing to share»; TrustTunnel on and not yet «на 443» — the router may
  go on (its tick needs it), the map follows the tick, TrustTunnel away — the router lets 443 go by itself;
* П-2 REV-C1: the port of TrustTunnel fenced on ::1 too (``nft_rules`` out6).
"""

import json
import os
import unittest
from unittest import mock

from kaskad import errors, state, util
from kaskad.gw import registry, sni443
from kaskad.site import front
from kaskad.site import model as site_model
from tests.gw.test_sni443_c1 import FakeTT
from tests.gw.test_sni443_c2 import ROUTER_PID, RouterCase

LABEL = "k7m2q9xa." + "example.com"


class ApiCase(RouterCase):
    def call(self, method, path, body=None):
        import kaskad.panel.api  # noqa: F401 — registers the routes
        import kaskad.site.panel  # noqa: F401
        from kaskad.panel import api, routes
        from kaskad.panel.routes import HttpError, Request
        r, m = routes.find(method, path)
        self.assertNotIn(r, (None, "method"), path)
        req = Request(method, path, body=json.dumps(body).encode("utf-8") if body is not None else b"", match=m,
                      session={"admin": True}, client_ip="127.0.0.1")
        with mock.patch.object(api, "RUNNER", self.w.runner), mock.patch.object(util, "log_tr"):
            try:
                resp = r.handler(req)
            except HttpError as e:
                resp = routes.error_response(e)
        return resp.status, json.loads(resp.body.decode("utf-8"))

    def get(self):
        status, doc = self.call("GET", "/api/site/shared443")
        self.assertEqual(status, 200, doc)
        return doc

    def put(self, on, yes=None, ver=None):
        body = {"on": on, "ver": self.get()["ver"] if ver is None else ver}
        if yes is not None:
            body["yes"] = yes
        return self.call("PUT", "/api/site/shared443", body)


class RoutesTest(ApiCase):
    def test_the_admins_with_csrf(self):
        import kaskad.site.panel  # noqa: F401
        from kaskad.panel import routes
        r, _ = routes.find("PUT", "/api/site/shared443")
        self.assertEqual((r.auth, r.csrf), ("admin", True))
        r, _ = routes.find("GET", "/api/site/shared443")
        self.assertEqual((r.auth, r.runs), ("admin", True))

    def test_off_the_price_first_and_nothing_written(self):
        doc = self.get()
        self.assertEqual((doc["on"], doc["plan"]["ok"], doc["plan"]["scheme"], doc["before_rollback"]),
                         (False, True, "b", ""))
        self.assertTrue(doc["price"])
        self.assertEqual(doc["udp"], [])
        status, got = self.put(True)
        self.assertEqual((status, got["data"]["need"]), (409, "confirm"))
        self.assertEqual(got["error"], doc["price"])                      # the same words before and at the click
        self.assertEqual(got["data"]["plan"]["scheme"], "b")
        self.assertFalse(os.path.exists(sni443.state_path()))
        self.assertFalse(self.router_active())
        self.assertEqual(self.vless_ib()["port"], 443)
        self.assertEqual(self.vless_ib()["listen"], "0.0.0.0")                # VLESS on 443 itself again

    def test_on_and_off_for_real(self):
        status, got = self.put(True, yes=True)
        self.assertEqual(status, 200, got)
        self.assertEqual((got["changed"], got["status"]["on"], got["status"]["holds"]), (True, True, True))
        self.assertIn("kaskadctl site shared443 off", got["status"]["before_rollback"])
        self.assertEqual(got["status"]["snapshot"]["via"], "panel")
        self.assertEqual(self.vless_ib()["listen"], sni443.sock_path("reality") + ",0660")
        doc = self.get()
        self.assertEqual((doc["on"], doc["price"]), (True, ""))
        status, got = self.put(True, yes=True)                            # on again: no change
        self.assertEqual((status, got["changed"]), (200, False))
        status, got = self.put(False)
        self.assertEqual(status, 200, got)
        self.assertEqual((got["changed"], got["status"]["on"], got["status"]["before_rollback"]), (True, False, ""))
        self.assertFalse(self.router_active())
        self.assertEqual(self.vless_ib()["listen"], "0.0.0.0")                # VLESS on 443 itself again
        status, got = self.put(False)                                      # off again: nothing
        self.assertEqual((status, got["changed"]), (200, False))

    def test_the_panel_rereads_after_a_change_and_not_after_a_refusal(self):
        """The snapshot of the panel (``snapshot.bump``) moves after on and off — the node map changed (VLESS on the
        socket, then on 443 again); the price (409 confirm) changes nothing and leaves it."""
        from kaskad import snapshot
        with mock.patch.object(snapshot, "bump") as bump:
            status, _ = self.put(True)
            self.assertEqual((status, bump.call_count), (409, 0))
            status, _ = self.put(True, yes=True)
            self.assertEqual((status, bump.call_count), (200, 1))
            status, _ = self.put(False)
            self.assertEqual((status, bump.call_count), (200, 2))

    def test_a_stale_ver_changes_nothing(self):
        old = self.get()["ver"]
        self.assertEqual(self.put(True, yes=True)[0], 200)
        status, got = self.put(False, ver=old)
        self.assertEqual((status, got["data"]["need"]), (409, "stale"))
        self.assertEqual(got["data"]["ver"], self.get()["ver"])
        self.assertTrue(sni443.enabled())
        self.assertTrue(self.router_active())

    def test_a_bad_body_is_400(self):
        ver = self.get()["ver"]
        for body in ({"ver": ver}, {"on": "yes", "ver": ver}, {"on": True}, {"on": True, "ver": ""},
                     {"on": True, "ver": ver, "force": True}, {"on": True, "ver": ver, "yes": "1"}, [True]):
            status, got = self.call("PUT", "/api/site/shared443", body)
            self.assertEqual(status, 400, body)
        self.assertFalse(os.path.exists(sni443.state_path()))

    def test_site_on_443_is_409(self):
        self.site_next_to_reality()
        self.assertEqual(self.get()["plan"]["why"], "site_on_443")
        status, got = self.put(True, yes=True)
        self.assertEqual((status, got["data"]["need"]), (409, "site_on_443"))
        self.assertIn("VLESS", got["error"])
        self.assertFalse(os.path.exists(sni443.state_path()))

    def test_no_stream_is_known_before_the_click_and_409(self):
        self.w.runner._handlers.insert(0, (["/usr/sbin/nginx", "-V"], lambda argv, inp: (
            0, "", "nginx version: nginx/1.22.1\nconfigure arguments: --with-http_ssl_module\n")))
        doc = self.get()
        self.assertEqual((doc["plan"]["ok"], doc["plan"]["why"], doc["price"]), (False, "no_stream", ""))
        self.assertTrue(doc["plan"]["text"])
        status, got = self.put(True, yes=True)
        self.assertEqual((status, got["data"]["need"]), (409, "no_stream"))
        self.assertFalse(os.path.exists(sni443.state_path()))

    def test_the_packages_to_install_are_in_the_price(self):
        os.unlink(self.path(sni443.MODULE_PATHS[0]))                     # the dynamic module not installed yet
        doc = self.get()
        self.assertEqual(doc["plan"]["install"], [sni443.PACKAGE])
        self.assertIn(sni443.PACKAGE, doc["price"])

    def test_no_client_ip_is_409_in_layout_a(self):
        self.tls_node()
        with mock.patch.object(sni443, "CLIENT_IP_SEEN", False):
            self.assertEqual(self.get()["plan"]["why"], "no_client_ip")
            status, got = self.put(True, yes=True)
        self.assertEqual((status, got["data"]["need"]), (409, "no_client_ip"))
        self.assertIn("VLESS", got["error"])
        self.assertFalse(os.path.exists(sni443.state_path()))
        self.assertTrue(sni443.plan(state.load())["ok"])                    # the stand saw the address: (a) goes on

    def test_nothing_to_share_is_409(self):
        self.ok("gw", "inbound", "disable", "vless")
        doc = self.get()
        self.assertEqual((doc["plan"]["scheme"], doc["plan"]["why"]), ("d", "nothing"))
        status, got = self.put(True, yes=True)
        self.assertEqual((status, got["data"]["need"]), (409, "nothing"))

    def test_busy_is_409(self):
        import contextlib

        @contextlib.contextmanager
        def held(wait=None):
            yield False
        with mock.patch.object(sni443, "_locked", held):
            status, got = self.put(True, yes=True)
        self.assertEqual((status, got["data"]["need"], got["code"]), (409, "busy", errors.LOCKED))
        self.assertFalse(sni443.enabled())

    def test_a_failure_after_the_snapshot_goes_back_and_says_so(self):
        self.listens = False                                              # the router never binds 443
        status, got = self.put(True, yes=True)
        self.assertEqual((status, got["data"]["need"], got["data"]["restored"]), (500, "failed", True))
        self.assertFalse(sni443.enabled())
        self.assertFalse(self.router_active())
        self.assertEqual(self.vless_ib()["listen"], "0.0.0.0")                # VLESS on 443 itself again
        doc = self.get()
        self.assertTrue(doc["snapshot"]["failed"]["why"])

    def test_off_that_does_not_come_back_is_an_error(self):
        self.assertEqual(self.put(True, yes=True)[0], 200)
        with mock.patch.object(sni443, "_back", lambda runner, why: {"ok": False, "errors": ["E"], "text": "НЕ ВЕРНУЛОСЬ"}):
            status, got = self.put(False)
        self.assertEqual((status, got["error"], got["data"]["need"]), (500, "НЕ ВЕРНУЛОСЬ", "failed"))


class CliTest(RouterCase):
    def test_status_off_on_and_off(self):
        rc, out, err = self.run_cli("site", "shared443", "status")
        self.assertEqual(rc, 0, err)
        self.assertIn("Общий 443: выкл.", out)
        self.assertIn("Включается в панели", out)
        self.assertNotIn("Перед откатом версии", out)
        self.on()
        rc, out, err = self.run_cli("site", "shared443", "status")
        self.assertEqual(rc, 0, err)
        self.assertIn("Общий 443: вкл. (схема b).", out)
        self.assertIn("всё прочее — VLESS · Reality", out)
        self.assertIn("Перед откатом версии: kaskadctl site shared443 off", out)
        rc, doc, err = self.run_json("site", "shared443", "status")
        self.assertEqual((rc, doc["on"], doc["holds"]), (0, True, True))
        self.listens = False
        rc, out, err = self.run_cli("site", "shared443", "status")
        self.assertIn("443 держит не только разборщик", out)
        self.listens = True
        with mock.patch.object(util, "log_tr"):
            rc, out, err = self.run_cli("site", "shared443", "off")
        self.assertEqual(rc, 0, err)
        self.assertIn("Всё возвращено как было", out)
        self.assertFalse(sni443.enabled())
        self.assertFalse(self.router_active())
        rc, out, err = self.run_cli("site", "shared443", "off")
        self.assertEqual((rc, out.strip()), (0, "Общий 443 и так выключен — ничего не менялось."))

    def test_status_says_why_it_cannot(self):
        self.site_next_to_reality()
        rc, out, err = self.run_cli("site", "shared443", "status")
        self.assertIn("Здесь не включить: Общий 443 работает, когда 443 держит VLESS", out)

    def test_switching_on_is_not_a_command(self):
        rc, out, err = self.run_cli("site", "shared443", "on")
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(sni443.state_path()))

    def test_off_that_fails_is_rc_1(self):
        self.on()
        with mock.patch.object(sni443, "_back", lambda runner, why: {"ok": False, "errors": ["E"], "text": "НЕ ВЕРНУЛОСЬ"}), \
                mock.patch.object(util, "log_tr"):
            rc, out, err = self.run_cli("site", "shared443", "off")
        self.assertEqual(rc, errors.ERROR)
        self.assertIn("НЕ ВЕРНУЛОСЬ", err)


class BusyTest(RouterCase):
    def test_status_busy_while_a_transition_holds_the_lock(self):
        """С-1 REV-C3: the card on the domain polls ``status`` after its request was cut by the restart of xray — the
        end state is the one with the lock free; a transition of another thread (the PUT of the panel) holds it."""
        import threading
        self.assertFalse(sni443.status(self.w.runner)["busy"])
        held, release = threading.Event(), threading.Event()

        def hold():
            with sni443._locked() as got:
                self.assertTrue(got)
                held.set()
                release.wait(10)
        th = threading.Thread(target=hold)
        th.start()
        try:
            self.assertTrue(held.wait(10))
            self.assertTrue(sni443.busy())
            self.assertTrue(sni443.status(self.w.runner)["busy"])
        finally:
            release.set()
            th.join(10)
        self.assertFalse(sni443.busy())
        with sni443._locked():                                              # the transition itself asks: held
            self.assertTrue(sni443.busy())


class OffPriceTest(ApiCase):
    """З-2 REV-C3: switching off while TrustTunnel answers «на 443» through the router — its links change: the price
    first (409 confirm, ``data.off``), the same PUT with ``yes`` switches off."""

    def setUp(self):
        super().setUp()
        self.addCleanup(registry.reset)
        registry.register(FakeTT(host=LABEL, on443=True))
        st = state.load()
        st["gateway"]["inbounds"]["tt"] = {"port": 24443, "on443": True, "sni_label": "k7m2q9xa"}
        state.save(st)

    def test_off_with_trusttunnel_on_443_asks_first(self):
        status, got = self.put(True, yes=True)
        self.assertEqual(status, 200, got)
        self.assertTrue(got["status"]["tt"]["on443"])
        status, got = self.put(False)
        self.assertEqual((status, got["data"]["need"], got["data"]["off"]), (409, "confirm", True), got)
        self.assertIn("TrustTunnel", got["error"])
        self.assertTrue(sni443.enabled())                                   # nothing changed
        status, got = self.put(False, yes=True)
        self.assertEqual((status, got["changed"], got["status"]["on"]), (200, True, False), got)

    def test_cli_off_needs_no_price(self):
        """The way back before a rollback (and with the panel broken) never asks."""
        self.assertEqual(self.put(True, yes=True)[0], 200)
        res = sni443.leave(self.w.runner, via="cli")
        self.assertEqual((res["ok"], res["changed"]), (True, True))
        self.assertEqual(sni443.off_price(state.load()), "")


class TrustTunnelOn443Test(RouterCase):
    """П-5 REV-C2 with «TrustTunnel на 443» of С3 (gw/inbounds/tt.py is of dev-17tv: FakeTT, the contract of С1)."""

    def setUp(self):
        super().setUp()
        self.addCleanup(registry.reset)

    def tt(self, on443):
        registry.register(FakeTT(host=LABEL, on443=on443))
        st = state.load()
        st["gateway"]["inbounds"]["tt"] = {"port": 24443, "on443": on443, "sni_label": "k7m2q9xa"}
        state.save(st)

    def test_layout_d_with_trusttunnel_not_yet_on_443_may_go_on_and_follows_the_tick(self):
        self.ok("gw", "inbound", "disable", "vless")
        self.assertEqual(sni443.plan(state.load())["why"], "nothing")
        self.tt(False)
        doc = sni443.status(self.w.runner)
        self.assertEqual((doc["plan"]["ok"], doc["plan"]["scheme"], doc["tt"]), (True, "d", {"host": "", "on443": False}))
        self.assertIn("TrustTunnel", doc["price"])
        self.on()
        self.assertIn("default kaskad_close;", util.read_text(sni443.conf_path()))
        self.assertNotIn(LABEL, util.read_text(sni443.conf_path()))
        self.tt(True)                                                       # the tick in the settings of TrustTunnel
        with mock.patch.object(util, "log_tr"):
            self.assertEqual(sni443.refresh(self.w.runner), "reloaded")
        self.assertIn(LABEL, util.read_text(sni443.conf_path()))
        self.assertEqual(sni443.status(self.w.runner)["tt"], {"host": LABEL, "on443": True})
        self.tt(False)                                                      # the tick away: the router stays, closing
        with mock.patch.object(util, "log_tr"):
            self.assertEqual(sni443.refresh(self.w.runner), "reloaded")
        self.assertTrue(sni443.enabled())
        self.assertNotIn(LABEL, util.read_text(sni443.conf_path()))

    def test_trusttunnel_not_installed_or_off_is_nothing_to_share(self):
        """П-5: this build has TrustTunnel (the adapter is there), but the inbound is not installed or switched off —
        layout (d) is «nothing to share», and the card has no TrustTunnel line."""
        self.ok("gw", "inbound", "disable", "vless")
        registry.register(FakeTT(host=LABEL, on443=False))
        self.assertEqual(sni443.plan(state.load())["why"], "nothing")                  # not installed
        st = state.load()
        st["gateway"]["inbounds"]["tt"] = {"port": 24443, "on443": False, "sni_label": "k7m2q9xa", "enabled": False}
        state.save(st)
        self.assertEqual(sni443.plan(state.load())["why"], "nothing")                  # installed, switched off
        self.assertIsNone(sni443.status(self.w.runner)["tt"])

    def test_the_name_on_443_is_shown_before_the_tick(self):
        """t5-on of the board: «TrustTunnel k7m2x9qa.<домен> · не включён» — the name from ``label`` of the inbound
        (gw/inbounds/tt.py) and the domain; a label that is no name is not shown."""
        class Labelled(FakeTT):
            lb = "k7m2q9xa"

            def label(self, st):
                return self.lb
        self.ok("gw", "inbound", "disable", "vless")
        self.tt(False)
        registry.reset()
        ad = Labelled(host=LABEL, on443=False)
        registry.register(ad)
        doc = sni443.status(self.w.runner)
        self.assertTrue(doc["domain"])
        self.assertEqual(doc["tt"], {"host": "k7m2q9xa." + doc["domain"], "on443": False})
        ad.lb = "bad label"
        self.assertEqual(sni443.status(self.w.runner)["tt"], {"host": "", "on443": False})
        ad.lb = None
        self.assertEqual(sni443.status(self.w.runner)["tt"], {"host": "", "on443": False})

    def test_trusttunnel_away_in_layout_d_lets_443_go(self):
        self.ok("gw", "inbound", "disable", "vless")
        self.tt(True)
        self.on()
        st = state.load()                                                   # the inbound gone (removed, or down):
        st["gateway"]["inbounds"].pop("tt")                                 # since the joint gw/inbounds/tt.py is in
        state.save(st)                                                      # the build — gone from state
        with mock.patch.object(util, "log_tr") as logged:
            got = front.after_xray(self.w.runner)
        self.assertFalse(sni443.enabled())
        self.assertFalse(self.router_active())
        self.assertIn("нечего делить", got)
        self.assertIn("gw_sni443.log.gave_way", [c.args[0] for c in logged.call_args_list])

    def test_the_site_card_says_the_router_holds_443_not_move_the_service(self):
        """З-3 REV-C3: layout (d), the router on — ``port443`` of the site status carries the words of the refusal
        ``shared443`` (the command to switch it off), not «move that service to another port»."""
        from kaskad.site import ops as site_ops
        st = state.load()
        st["gateway"]["inbounds"].pop("vless")                              # (d): no VLESS on this server at all
        state.save(st)
        self.tt(True)
        self.on()
        site_model.add_pkgs(["nginx"])
        got = site_ops.port443(state.load(), self.w.runner)
        self.assertFalse(got["free"])
        self.assertIn("kaskadctl site shared443 off", got["shared443"])
        self.assertEqual(site_ops.port443_text(got), got["shared443"])
        self.assertEqual(site_ops.status(self.w.runner)["site"]["port443"]["shared443"], got["shared443"])
        self.assertEqual(site_ops.port443(state.load(), self.w.runner, for_vless=True)["shared443"], "")   # it carries VLESS
        os.unlink(sni443.state_path())                                      # off: no words of the router
        self.assertEqual(site_ops.port443(state.load(), self.w.runner)["shared443"], "")

    def test_the_port_of_trusttunnel_fenced_on_every_local_address(self):
        """The joint (П-2 REV-C1): with HTTP/3 the server listens on [::]:P — the fence is on every address of the node,
        not on the loopbacks alone."""
        self.tt(True)
        self.on()
        with mock.patch.object(sni443, "uid", lambda: 993):
            got = sni443.nft_rules(state.load())
        fence = "fib daddr type local tcp dport 24443 meta skuid != { 0, 993 } reject"
        self.assertEqual((got["out"], got["out6"]), ([fence], [fence]))


class SiteRefusalTest(RouterCase):
    def test_words_only_while_on_and_not_behind(self):
        self.assertEqual(sni443.site_refusal(False), "")
        self.write(sni443.STATE, '{"on": true}')
        self.assertEqual(sni443.site_refusal(True), "")
        self.assertIn("kaskadctl site shared443 off", sni443.site_refusal(False))

    def test_router_listener_by_its_cgroup_only_while_on(self):
        router = {"kind": "listener", "detail": "nginx", "procs": ["nginx"], "pids": [ROUTER_PID]}
        site = {"kind": "listener", "detail": "nginx", "procs": ["nginx"], "pids": [812]}
        self.assertFalse(sni443.router_listener(router))
        self.write(sni443.STATE, '{"on": true}')
        self.assertTrue(sni443.router_listener(router))
        self.assertFalse(sni443.router_listener(site))
        self.assertFalse(sni443.router_listener(dict(router, pids=[ROUTER_PID, 812])))
        self.assertFalse(sni443.router_listener(dict(router, kind="gateway")))
        self.assertFalse(sni443.router_listener(dict(router, pids=[])))


if __name__ == "__main__":
    unittest.main()
