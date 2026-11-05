"""3.3.7.17, the shared TCP 443, step С2 (SPEC-TT §5.3, §8 С2) — the transitions on a node of 3.3.7.16 (the world of
tests/test_gw_vless_front.py: the site, VLESS, xray and nginx under a fake systemd, ``ss`` by what runs):

* OFF — the decisions of site/front.py (``plan``, ``reason``, ``sync``, who holds 443, the vhost, the commands) for the
  layouts (a)–(d) byte for byte the references written by the code of before (2c5b6230, ``K3_WRITE_GOLDEN=1``);
* ON — the snapshot, xray behind the router, ``wait_443_free`` with xray counted, the router up, 443 its alone, the
  certificate of the domain through it; every failure after the snapshot — back by it (xray on 443 again, the unit
  gone, the reason in sni443.json); (c) — ``site_on_443``; without ``yes`` — the price, nothing written;
* the third layout of site/front.py: ``_holders`` tells the router (its cgroup) from nginx of the site; the map follows
  TLS ↔ Reality (``refresh``); a layout that cannot be shared — the router lets 443 go (``give_way``) before nginx or
  xray take it; ``port_conflicts`` shares 443 only while on (``sni443.shares``, the joint С-4);
* the watchdog ``check``: the unit down — restarted, the map not the node's — re-read; the timer of the watchdog only
  with TrustTunnel or the router; gw/health.py stays without a runner.
"""

import contextlib
import importlib.machinery
import json
import os
import sys
import types
import unittest
from unittest import mock

from kaskad import paths, state, util
from kaskad.errors import ConflictError, KaskadError
from kaskad.gw import sni443, xray
from kaskad.site import front, nginx
from kaskad.site import ops as site_ops
from kaskad.sysrun import FakeRunner
from tests.site.sitecase import DOMAIN
from tests.test_gw_vless_front import FrontCase

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "fixtures", "gw", "sni", "front-off.json")
ROUTER_PID = 5151
FOREIGN = 'tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*    users:(("haproxy",pid=777,fd=6))\n'
PICK = {"sni": "www.example.org", "dest": "www.example.org:443", "mask": "list", "mask_check": None}


def owners():
    """kaskad-xray uid 990 gid 991, kaskad-sni uid 993 gid 994 — by their names; chown recorded nowhere."""
    uids, gids = {"kaskad-xray": 990, "kaskad-sni": 993}, {"kaskad-xray": 991, "kaskad-sni": 994}
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(sni443, "_getpwnam", lambda n: mock.Mock(pw_uid=uids[n])))
    stack.enter_context(mock.patch.object(sni443, "_getgrnam", lambda n: mock.Mock(gr_gid=gids[n])))
    stack.enter_context(mock.patch.object(sni443, "_chown", lambda p, u, g: None))
    return stack


class RouterCase(FrontCase):
    """The node of FrontCase + the router: ``nginx -V`` of a Debian build (the dynamic module in place), ``nginx -t``,
    ``openssl s_client`` answering with the certificate of the site through 443 (only to ``-servername`` the
    domain), ``ss`` by what runs — xray on its inbounds that are not on a socket (while ``xray_listens``), the router
    (pid 5151, its cgroup) while its unit is active and ``listens``, ``self.extra`` — other listeners."""

    def setUp(self):
        super().setUp()
        self.extra = ""
        self.listens = True
        self.xray_listens = True
        self.now = 0.0
        r = self.w.runner
        r._handlers.insert(0, (["ss"], self.ss))
        r.binaries.update(("ss", "openssl"))
        r.on(["/usr/sbin/nginx", "-V"], (0, "", "nginx version: nginx/1.22.1\nconfigure arguments: "
                                         "--with-stream=dynamic --with-stream_ssl_preread_module\n"))
        r.on(["/usr/sbin/nginx", "-t"], (0, "", "nginx: configuration file test is successful\n"))
        r.on(["openssl", "s_client"], self.s_client)
        self.write(sni443.MODULE_PATHS[0], "")
        self.write("/proc/%d/cgroup" % ROUTER_PID, "0::/system.slice/kaskad-gw-sni.service\n")
        self.write("/proc/812/cgroup", "0::/system.slice/nginx.service\n")
        for p in (owners(), mock.patch.object(sni443, "uid", lambda: 993),
                  mock.patch.object(front, "_clock", lambda: self.now),
                  mock.patch.object(front, "_sleep", self.sleep)):
            p.__enter__() if isinstance(p, contextlib.ExitStack) else p.start()
            self.addCleanup(p.__exit__ if isinstance(p, contextlib.ExitStack) else p.stop,
                            *((None, None, None) if isinstance(p, contextlib.ExitStack) else ()))

    def sleep(self, s):
        self.now += s

    def router_active(self):
        return bool((self.w.sysd.units.get(sni443.UNIT) or {}).get("active"))

    def ss(self, argv, inp):
        out = self.w.ss + self.extra
        if (self.w.sysd.units.get(xray.UNIT) or {}).get("active") and self.xray_listens:
            for ib in self.cfg().get("inbounds") or []:
                listen = str(ib.get("listen") or "")
                if listen in ("127.0.0.1", "::1") or listen.startswith("/") or not isinstance(ib.get("port"), int) \
                        or ib.get("protocol") == "hysteria":
                    continue
                addr = "[::]" if listen == "::" else "0.0.0.0"
                out += ('tcp   LISTEN 0      4096   %s:%d    %s:*    users:(("xray",pid=%d,fd=7))\n'
                        % (addr, ib["port"], addr, self.w.XRAY_PID))
        if self.router_active() and self.listens:
            out += 'tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*    users:(("nginx",pid=%d,fd=6))\n' % ROUTER_PID
        return 0, self.w._ss_kind(argv, out), ""

    def s_client(self, argv, inp):
        if argv[argv.index("-servername") + 1:][:1] != [DOMAIN]:     # another name: rejectUnknownSni closes it
            return 1, "CONNECTED(00000003)\n", "alert unrecognized name\n"
        return 0, "CONNECTED(00000003)\n---\nServer certificate\n%s---\n" % (
            util.read_text(paths.P("/etc/kaskad/site/tls/current/fullchain.pem")) or ""), ""

    def tls_node(self):
        site_ops.mode(self.w.runner, "site", yes=True)
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("tls", 443))
        self.assertTrue(front.nginx_behind())

    def on(self):
        with mock.patch.object(util, "log_tr"):
            return sni443.on(self.w.runner, yes=True)

    def router_cmds(self, verb):
        return [a for a in self.w.sysd.calls if a[1:2] == [verb] and sni443.UNIT in a]


# ── off: byte for byte ──────────────────────────────────────────────────────

def record(case):
    """The decisions of site/front.py on the node now — what the references compare (paths without the test root)."""
    r = case.w.runner
    st = state.load()
    pick = lambda _st: dict(PICK)                       # noqa: E731 — no network: one cover
    p = front.plan(st, r, pick=pick)
    out = {"plan": dict((k, p.get(k)) for k in ("security", "port", "fields", "reason", "want", "explicit", "auto")),
           "reason": front.reason(st, r), "fronts": front.xray_fronts(r), "holds": front.xray_holds_443(r),
           "behind": front.nginx_behind(), "holders": front._holders(r)}
    n0 = len(r.calls)
    got = front.sync(r, pick=pick)
    out["sync"] = dict((k, got.get(k)) for k in ("ok", "changed", "security", "old", "port", "reason", "error"))
    out["after"] = front.after_xray(r)
    out["commands"] = [a for a, _ in r.calls[n0:] if a[:1] in (["systemctl"], ["nginx"], ["ss"])]
    ib = [i for i in case.cfg().get("inbounds") or [] if i.get("tag") == "gw-vless"]
    out["vless"] = dict((k, (ib[0] if ib else {}).get(k)) for k in ("port", "listen")) if ib else None
    if ib:
        out["vless"]["security"] = (ib[0].get("streamSettings") or {}).get("security")
        out["vless"]["sockopt"] = (ib[0].get("streamSettings") or {}).get("sockopt")
    out["vhost"] = [ln.strip() for ln in (util.read_text(nginx.vhost_path()) or "").splitlines() if "listen" in ln]
    return json.loads(json.dumps(out).replace(case.root, ""))


def layout(case, scheme):
    if scheme == "a":
        site_ops.mode(case.w.runner, "site", yes=True)
    elif scheme == "c":
        case.site_next_to_reality()
    elif scheme == "d":
        case.ok("gw", "inbound", "uninstall", "vless")


class OffByteForByteTest(FrontCase):
    """SPEC-TT §5.3 «Выключен — байт в байт»: no sni443.json — every decision of site/front.py as the code of before."""

    def check(self, scheme):
        layout(self, scheme)
        got = record(self)
        if os.environ.get("K3_WRITE_GOLDEN"):
            doc = {}
            if os.path.exists(GOLDEN):
                with open(GOLDEN, encoding="utf-8") as f:
                    doc = json.load(f)
            doc[scheme] = got
            with open(GOLDEN, "w", encoding="utf-8") as f:
                f.write(json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
            return
        with open(GOLDEN, encoding="utf-8") as f:
            want = json.load(f)[scheme]
        self.assertEqual(json.dumps(got, sort_keys=True, ensure_ascii=False),
                         json.dumps(want, sort_keys=True, ensure_ascii=False))
        self.assertFalse(sni443.enabled())

    def test_a_tls_on_443(self):
        self.check("a")

    def test_b_reality_on_443(self):
        self.check("b")

    def test_c_site_on_443(self):
        self.check("c")

    def test_d_no_vless(self):
        self.check("d")


# ── on, back by the snapshot, off ──────────────────────────────────────────

class OnOffTest(RouterCase):
    def test_on_in_layout_a_and_off_again(self):
        self.tls_node()
        before = json.dumps(self.vless_ib(), sort_keys=True)
        got = self.on()
        self.assertTrue(got["ok"] and got["changed"], got)
        self.assertEqual(got["scheme"], "a")
        self.assertTrue(sni443.enabled())
        doc = json.loads(util.read_text(sni443.state_path()))
        self.assertEqual((doc["scheme"], doc["owner"], doc["vless"]), ("a", ["xray"], {"port": 443, "security": "tls"}))
        self.assertEqual(os.stat(sni443.state_path()).st_mode & 0o777, 0o600)
        ib = self.vless_ib()
        self.assertEqual(ib["listen"], sni443.sock_path("tls") + ",0660")
        self.assertEqual(ib["streamSettings"]["sockopt"], {"acceptProxyProtocol": True})
        self.assertTrue(self.router_active())
        self.assertTrue(self.w.sysd.units[sni443.UNIT]["enabled"])
        self.assertTrue(front.nginx_behind())                                  # the site stays behind xray TLS
        self.assertEqual(front._holders(self.w.runner), [])                    # the router is no holder of 443
        self.assertIn("example", util.read_text(sni443.conf_path()))
        self.assertTrue(self.w.runner.commands(["openssl", "s_client"]))
        with mock.patch.object(util, "log_tr"):
            left = sni443.leave(self.w.runner)
        self.assertTrue(left["ok"], left)
        self.assertFalse(sni443.enabled())
        self.assertEqual(json.dumps(self.vless_ib(), sort_keys=True), before)  # xray on 443 itself, as before
        self.assertFalse(os.path.exists(paths.P("/etc/systemd/system/" + sni443.UNIT)))
        self.assertFalse(self.router_active())
        self.assertTrue(front.nginx_behind())
        self.assertEqual(self.w.runner.unmatched, [])

    def test_without_yes_the_price_and_nothing_written(self):
        self.tls_node()
        with self.assertRaises(ConflictError) as cm:
            sni443.on(self.w.runner)
        self.assertEqual(cm.exception.data["need"], "confirm")
        self.assertIn("ссылки VLESS не меняются", str(cm.exception))
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(sni443._present(), [])

    def test_site_on_443_is_refused(self):
        self.site_next_to_reality()
        with self.assertRaises(ConflictError) as cm:
            sni443.on(self.w.runner, yes=True)
        self.assertEqual(cm.exception.data["need"], "site_on_443")
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(sni443._present(), [])

    def test_443_never_freed_goes_back_by_the_snapshot(self):
        """Another program holds 443 (xray moved to its socket, ``wait_443_free`` with xray counted never sees it free):
        the router never starts, xray back on 443, the unit and its files gone, the reason kept."""
        self.tls_node()
        before = json.dumps(self.vless_ib(), sort_keys=True)
        self.extra = FOREIGN
        with self.assertRaises(KaskadError) as cm:
            self.on()
        self.assertIn("haproxy (pid 777)", str(cm.exception))
        self.assertIs(cm.exception.data["restored"], True)        # the way back went well: xray and haproxy as before
        self.assertEqual(self.router_cmds("enable"), [])                      # never started
        self.assertFalse(sni443.enabled())
        doc = json.loads(util.read_text(sni443.state_path()))
        self.assertIn("haproxy", doc["failed"]["why"])
        self.assertEqual(json.dumps(self.vless_ib(), sort_keys=True), before)
        self.assertEqual(sni443._present(), [])
        self.assertTrue(front.nginx_behind())

    def test_xray_still_on_443_is_waited_for_and_goes_back(self):
        """xray of the gateway itself still on TCP 443 after its new config (a hot change that did not take): the wait
        counts xray too (``xray_too``) — the router never starts beside it."""
        self.tls_node()
        self.w.sysd.units[xray.UNIT] = dict(self.w.sysd.units[xray.UNIT], pid=self.w.XRAY_PID)
        self.extra = 'tcp   LISTEN 0      4096   0.0.0.0:443    0.0.0.0:*    users:(("xray",pid=%d,fd=7))\n' % (
            self.w.XRAY_PID)
        with self.assertRaises(KaskadError) as cm:
            self.on()
        self.assertIn("xray (pid %d)" % self.w.XRAY_PID, str(cm.exception))
        self.assertEqual(self.router_cmds("enable"), [])
        self.assertFalse(sni443.enabled())

    def test_router_not_listening_goes_back(self):
        self.tls_node()
        before = json.dumps(self.vless_ib(), sort_keys=True)
        self.listens = False
        with self.assertRaises(KaskadError) as cm:
            self.on()
        self.assertIn("journalctl -u kaskad-gw-sni", str(cm.exception))
        self.assertTrue(cm.exception.data["restored"])
        self.assertFalse(sni443.enabled())
        self.assertFalse(self.router_active())
        self.assertEqual(json.dumps(self.vless_ib(), sort_keys=True), before)

    def test_wrong_certificate_goes_back(self):
        self.tls_node()
        self.w.runner._handlers.insert(0, (["openssl", "s_client"], (0, "-----BEGIN CERTIFICATE-----\nAAAA\n"
                                                                     "-----END CERTIFICATE-----\n", "")))
        with self.assertRaises(KaskadError) as cm:
            self.on()
        self.assertIn("сертификатом сайта", str(cm.exception))
        self.assertFalse(sni443.enabled())

    def test_owner_of_the_sockets_not_set_writes_nothing(self):
        """REV-C1 З-2: chown refused — the switching on stops before the snapshot (no sni443.json, xray untouched)."""
        self.tls_node()
        before = json.dumps(self.cfg(), sort_keys=True)
        with mock.patch.object(sni443, "_chown", side_effect=PermissionError(1, "Operation not permitted")), \
                self.assertRaises(KaskadError):
            self.on()
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(json.dumps(self.cfg(), sort_keys=True), before)

    def test_reality_on_443_layout_b(self):
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("reality", 443))
        got = self.on()
        self.assertEqual(got["scheme"], "b")
        self.assertEqual(self.vless_ib()["listen"], sni443.sock_path("reality") + ",0660")
        self.assertEqual(self.w.runner.commands(["openssl"]), [])               # Reality: no certificate of ours
        self.assertIn("default kaskad_reality;", util.read_text(sni443.conf_path()))


# ── the third layout of site/front.py ──────────────────────────────────────

class ThirdLayoutTest(RouterCase):
    def test_holders_tell_the_router_from_nginx_of_the_site(self):
        self.w.sysd.units[xray.UNIT] = dict(self.w.sysd.units.get(xray.UNIT) or {}, active=False)
        self.w.sysd.units[sni443.UNIT] = {"enabled": True, "active": True}
        self.assertEqual(front._holders(self.w.runner), [(("nginx",), (ROUTER_PID,))])     # off: a holder as any
        self.write(sni443.STATE, '{"on": true}')
        self.assertEqual(front._holders(self.w.runner), [])
        self.extra = 'tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*    users:(("nginx",pid=812,fd=6))\n'
        self.assertEqual(front._holders(self.w.runner), [(("nginx",), (812,))])            # nginx of the site is

    def test_xray_too_counts_xray(self):
        self.w.sysd.units[xray.UNIT] = dict(self.w.sysd.units.get(xray.UNIT) or {}, active=True, pid=self.w.XRAY_PID)
        self.assertEqual(front._holders(self.w.runner), [])
        self.assertEqual(front._holders(self.w.runner, xray_too=True), [(("xray",), (self.w.XRAY_PID,))])

    def test_the_map_follows_tls_to_reality(self):
        self.tls_node()
        self.on()
        self.assertIn("kaskad_tls", util.read_text(sni443.conf_path()))
        with mock.patch.object(util, "log_tr"):
            site_ops.mode(self.w.runner, "domain", yes=True, vless_site="www.example.org")
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("reality", 443))
        self.assertTrue(sni443.enabled())
        text = util.read_text(sni443.conf_path())
        self.assertIn("default kaskad_reality;", text)
        self.assertNotIn("kaskad_tls", text)
        self.assertTrue(self.router_cmds("reload"))
        self.assertEqual(self.vless_ib()["listen"], sni443.sock_path("reality") + ",0660")

    def test_site_never_on_is_refused_while_the_router_holds_443(self):
        """(b) on, the site never on here: ``site mode site`` is refused, nothing moves — the router stays; the words
        name the shared 443 and its command (С-9 REV-C2, step С3)."""
        self.on()
        with self.assertRaises(site_ops.Refusal) as cm:
            self.site_next_to_reality()
        self.assertEqual(cm.exception.doc["reason"], "shared443")
        self.assertIn("kaskadctl site shared443 off", cm.exception.doc["text"])
        self.assertTrue(sni443.enabled())
        self.assertTrue(self.router_active())
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("reality", 443))

    def test_a_layout_that_cannot_be_shared_is_refused_with_words(self):
        """С-9 REV-C2 (step С3; was «lets 443 go first» with words in the warnings, REV-C2 З-2): (a) on, the site off (→
        (b), the map follows), then the site on again with Reality chosen — VLESS would step aside and the site take
        443 itself. ``site mode site`` is refused before anything moves: no template, no ``step_aside``, nginx never
        tried 443; the router stays and VLESS stays behind it. Kaskad's own nginx (the site was on before) is no excuse:
        the router is nginx too, never taken for the site's."""
        self.tls_node()
        self.on()
        with mock.patch.object(util, "log_tr"):
            site_ops.mode(self.w.runner, "domain", yes=True, vless_site="www.example.org")
        self.assertTrue(self.router_active())
        from kaskad.site import model as site_model
        site_model.add_pkgs(["nginx"])
        seen = []
        with mock.patch.object(site_ops, "_site_on", lambda *a, **kw: seen.append("site_on")), \
                mock.patch.object(site_ops, "_deploy_template", lambda *a, **kw: seen.append("template")), \
                mock.patch.object(front, "step_aside", lambda runner: seen.append("aside")), \
                mock.patch.object(util, "log_tr") as logged:
            with self.assertRaises(site_ops.Refusal) as cm:
                self.site_next_to_reality()
        self.assertEqual((cm.exception.doc["reason"], cm.exception.code), ("shared443", 3))
        self.assertIn("kaskadctl site shared443 off", cm.exception.doc["text"])
        self.assertEqual(seen, [])
        self.assertTrue(sni443.enabled())
        self.assertTrue(self.router_active())
        self.assertNotIn("gw_sni443.log.gave_way", [c.args[0] for c in logged.call_args_list])
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("reality", 443))
        self.assertEqual(self.vless_ib()["listen"], sni443.sock_path("reality") + ",0660")

    def test_the_router_is_never_nginx_of_the_site(self):
        """С-9: ``port443`` — the router listening on 443 is a conflict of a site that would hold 443 itself even when
        nginx is Kaskad's own; VLESS going in front of the site (``for_vless``) carries it — no conflict then."""
        self.on()
        from kaskad.site import model as site_model
        site_model.add_pkgs(["nginx"])
        st = state.load()
        listeners = lambda got: [c["pids"] for c in got["conflicts"] if c["kind"] == "listener"]    # noqa: E731
        got = site_ops.port443(st, self.w.runner)
        self.assertFalse(got["free"])
        self.assertEqual(listeners(got), [[ROUTER_PID]])
        self.assertTrue(site_ops.port443(st, self.w.runner, for_vless=True)["free"])
        os.unlink(sni443.state_path())                  # off: the nginx of Kaskad on 443 forgiven as before
        self.assertEqual(listeners(site_ops.port443(st, self.w.runner)), [])

    def test_xray_about_to_take_443_itself_lets_the_router_go(self):
        self.write(sni443.STATE, '{"on": true}')
        r = FakeRunner()
        gave = []
        with mock.patch.object(sni443, "give_way", lambda runner, why: gave.append(why) or ""):
            front.before_xray(r, {"inbounds": [{"port": 443, "protocol": "vless", "listen": sni443.sock_path("tls")
                                                + ",0660", "streamSettings": {"security": "tls"}}]})
            self.assertEqual(gave, [])
            front.before_xray(r, {"inbounds": [{"port": 443, "protocol": "vless", "listen": "::"}]})
        self.assertEqual(len(gave), 1)
        os.unlink(sni443.state_path())
        with mock.patch.object(sni443, "give_way", lambda runner, why: gave.append(why) or ""):
            front.before_xray(r, {"inbounds": [{"port": 443, "protocol": "vless", "listen": "::"}]})
        self.assertEqual(len(gave), 1)                                         # off: as before

    def test_nginx_never_back_on_443_while_the_router_stays(self):
        self.tls_node()
        self.on()
        with mock.patch.object(front, "xray_fronts", lambda runner=None: False), \
                mock.patch.object(front, "xray_holds_443", lambda runner=None: False), \
                mock.patch.object(front, "_rewrite") as rw:
            front.after_xray(self.w.runner)
        rw.assert_not_called()


def record_vhost():
    return [ln.strip() for ln in (util.read_text(nginx.vhost_path()) or "").splitlines() if "listen" in ln]


# ── port_conflicts (the joint С-4), gw/health.py ───────────────────────────

class SharesTest(RouterCase):
    def test_443_shared_only_while_on(self):
        router = {"kind": "listener", "detail": "nginx (pid 5151)", "procs": ["nginx"], "pids": [ROUTER_PID]}
        site = {"kind": "listener", "detail": "nginx (pid 812)", "procs": ["nginx"], "pids": [812]}
        st = state.load()
        self.assertFalse(sni443.shares(st, "vless", "tcp", 443, router))      # off
        self.write(sni443.STATE, '{"on": true}')
        self.assertTrue(sni443.shares(st, "vless", "tcp", 443, router))
        self.assertTrue(sni443.shares(st, "tt", "tcp", 443, router))
        self.assertFalse(sni443.shares(st, "vless", "tcp", 443, site))        # nginx of the site is not the router
        self.assertFalse(sni443.shares(st, "ocserv", "tcp", 443, router))     # another protocol is no guest of it
        self.assertFalse(sni443.shares(st, "vless", "udp", 443, router))
        self.assertFalse(sni443.shares(st, "vless", "tcp", 8443, router))

    def test_health_stays_without_a_runner(self):
        import inspect
        from kaskad.gw import health
        src = inspect.getsource(health)
        self.assertNotIn("runner", src)
        self.assertNotIn("sni443", src)


# ── the watchdog ───────────────────────────────────────────────────────────

class CheckTest(RouterCase):
    def test_unit_down_restarted_map_wrong_reread(self):
        self.tls_node()
        self.on()
        r = self.w.runner
        self.assertEqual(sni443.check(r), {"ok": True, "action": "none"})
        self.w.sysd.units[sni443.UNIT]["active"] = False
        with mock.patch.object(util, "log_tr") as logged:
            got = sni443.check(r)
        self.assertEqual((got["ok"], got["action"]), (True, "restarted"), got)
        self.assertIn("gw_sni443.log.restarted", [c.args[0] for c in logged.call_args_list])
        self.assertTrue(self.router_active())
        self.assertTrue(self.router_cmds("reset-failed") and self.router_cmds("restart"))
        util.atomic_write(sni443.conf_path(), "stream { }\n", 0o644)
        n = len(self.router_cmds("reload"))
        with mock.patch.object(util, "log_tr"):
            got = sni443.check(r)
        self.assertEqual((got["ok"], got["action"]), (True, "reloaded"), got)
        self.assertEqual(len(self.router_cmds("reload")), n + 1)
        self.assertEqual(util.read_text(sni443.conf_path()), sni443.render(state.load()))

    def test_without_repair_only_says(self):
        self.tls_node()
        self.on()
        self.w.sysd.units[sni443.UNIT]["active"] = False
        n = len(self.w.sysd.calls)
        got = sni443.check(self.w.runner, repair=False)
        self.assertEqual((got["ok"], got["action"], got["problems"]), (False, "none", ["unit"]))
        self.assertEqual([a for a in self.w.sysd.calls[n:] if a[1] not in ("is-active",)], [])

    @staticmethod
    def xray_up():
        """A runner where only xray of the gateway answers «active» (the watchdog looks at it first, REV-C2 С-2)."""
        r = FakeRunner()
        r.on(["systemctl", "is-active", xray.UNIT], (0, "active\n", ""))
        return r

    def test_a_layout_not_shared_is_an_error_not_a_repair(self):
        self.write(sni443.STATE, '{"on": true}')
        r = self.xray_up()
        with mock.patch.object(sni443, "plan", lambda st, stream=None: {"ok": False, "why": "bad_name"}):
            got = sni443.check(r)
        self.assertFalse(got["ok"])
        self.assertIn("домен", got["error"])
        self.assertEqual([a for a, _ in r.calls], [["systemctl", "is-active", xray.UNIT]])

    def test_never_raises(self):
        self.write(sni443.STATE, '{"on": true}')
        with mock.patch.object(sni443, "plan", side_effect=RuntimeError("boom")):
            self.assertEqual(sni443.check(self.xray_up()), {"ok": False, "action": "none", "error": "boom"})


class WatchTimerTest(RouterCase):
    """§8 С2: the timer of the watchdog only while TrustTunnel or the router runs (``tt.sync_watch``, dev-17tv)."""

    def fake_tt(self, wanted):
        mod = types.ModuleType("kaskad.gw.inbounds.tt")
        mod.__spec__ = importlib.machinery.ModuleSpec("kaskad.gw.inbounds.tt", None)
        calls = []
        mod.sync_watch = lambda runner, want: calls.append(want) or ("started" if want else "removed")
        p = mock.patch.dict(sys.modules, {"kaskad.gw.inbounds.tt": mod})
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch("kaskad.gw.inbounds.tunnel.wanted", lambda st, kind: wanted if kind == "tt" else
                       (st.get("gateway") or {}).get("enabled", True) and kind in st["gateway"]["inbounds"])
        q.start()
        self.addCleanup(q.stop)
        return calls

    def test_router_alone_keeps_the_timer_while_on(self):
        calls = self.fake_tt(wanted=False)
        self.on()
        self.assertEqual(calls, [True])
        with mock.patch.object(util, "log_tr"):
            sni443.leave(self.w.runner)
        self.assertEqual(calls[-1], False)

    def test_trusttunnel_keeps_the_timer_after_the_router(self):
        calls = self.fake_tt(wanted=True)
        self.on()
        with mock.patch.object(util, "log_tr"):
            sni443.leave(self.w.runner)
        self.assertEqual(calls[-1], True)

    def test_no_module_nothing(self):
        import importlib.util
        real = importlib.util.find_spec
        with mock.patch.object(importlib.util, "find_spec", lambda n, *a: None if n == "kaskad.gw.inbounds.tt" else
                               real(n, *a)):
            self.assertIsNone(sni443._sync_watch(FakeRunner()))         # a build without gw/inbounds/tt.py


class EdgesTest(RouterCase):
    def test_config_refused_by_nginx_leaves_nothing(self):
        self.tls_node()
        before = json.dumps(self.cfg(), sort_keys=True)
        self.w.runner._handlers.insert(0, (["/usr/sbin/nginx", "-t"], (1, "", "nginx: [emerg] unknown directive")))
        with self.assertRaises(KaskadError) as cm:
            self.on()
        self.assertIn("unknown directive", str(cm.exception))
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(sni443._present(), [])
        self.assertEqual(json.dumps(self.cfg(), sort_keys=True), before)

    def test_off_with_the_gateway_off_does_not_ask_xray(self):
        self.tls_node()
        self.on()
        with mock.patch("kaskad.gw.model.enabled", lambda st: False), \
                mock.patch("kaskad.gw.ops.apply_all", side_effect=AssertionError("no apply")), \
                mock.patch.object(util, "log_tr"):
            left = sni443.leave(self.w.runner)
        self.assertTrue(left["ok"], left)
        self.assertFalse(sni443.enabled())
        self.assertEqual(sni443._present(), [])

    def test_another_program_next_to_the_router_is_said_not_restarted(self):
        self.tls_node()
        self.on()
        self.extra = 'tcp   LISTEN 0      511    127.0.0.1:443    0.0.0.0:*    users:(("haproxy",pid=777,fd=6))\n'
        n = len(self.router_cmds("restart"))
        got = sni443.check(self.w.runner)
        self.assertFalse(got["ok"])
        self.assertIn("haproxy (pid 777)", got["error"])
        self.assertEqual(len(self.router_cmds("restart")), n)

    def test_the_site_that_tried_443_is_reread_once_the_router_gave_way(self):
        self.write(sni443.STATE, '{"on": true}')
        r = FakeRunner()
        with mock.patch.object(sni443, "plan", lambda st, stream=None: {"ok": False, "why": "site_on_443"}), \
                mock.patch.object(sni443, "give_way", lambda runner, why: "gave") as gw, \
                mock.patch("kaskad.site.model.peek", lambda st: {"mode": "site"}), \
                mock.patch.object(nginx, "vhost_on_443", lambda: True), \
                mock.patch.object(nginx, "reload") as rl, \
                mock.patch.object(front, "xray_fronts", lambda runner=None: False), \
                mock.patch.object(front, "nginx_behind", lambda: False):
            self.assertEqual(front.after_xray(r), "gave")
        rl.assert_called_once_with(r, start=False)


class AfterXrayRobustTest(RouterCase):
    def test_a_failure_of_the_router_part_still_puts_nginx_behind(self):
        """The map could not be written (a full disk): said, and nginx still follows xray TLS behind it."""
        self.write(sni443.STATE, '{"on": true}')
        r = FakeRunner()
        with mock.patch.object(sni443, "plan", lambda st, stream=None: {"ok": True}), \
                mock.patch.object(sni443, "refresh", side_effect=OSError(28, "No space left on device")), \
                mock.patch.object(front, "xray_fronts", lambda runner=None: True), \
                mock.patch.object(front, "nginx_behind", lambda: False), \
                mock.patch.object(front, "_rewrite") as rw, mock.patch.object(util, "log_tr"):
            got = front.after_xray(r)
        rw.assert_called_once_with(r, True)
        self.assertIn("No space left on device", got)


# ── REV-3317-TT-C2: С-1…С-5, З-1, З-2 (each test fails without its change) ──────────────────────────

@contextlib.contextmanager
def held_lock():
    """The lock of the transitions held by «another process» (a descriptor of its own: flock never passes it)."""
    import fcntl
    util.ensure_run_dir(os.path.dirname(sni443.lock_path()))
    fd = os.open(sni443.lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class RunDirTest(RouterCase):
    """С-1: /run/kaskad-gw-sni is there when ``nginx -t`` runs (its pid file, its relays), gone when nothing runs."""

    def test_made_before_the_test_of_nginx_and_gone_after(self):
        self.tls_node()
        seen = []

        def nginx_t(argv, inp):
            d = sni443.run_dir()
            seen.append((os.path.isdir(d), os.stat(d).st_mode & 0o7777 if os.path.isdir(d) else None))
            return 0, "", "nginx: configuration file test is successful\n"
        self.w.runner._handlers.insert(0, (["/usr/sbin/nginx", "-t"], nginx_t))
        self.on()
        self.assertEqual(seen, [(True, 0o750)])
        with mock.patch.object(util, "log_tr"):
            sni443.leave(self.w.runner)
        self.assertFalse(os.path.lexists(sni443.run_dir()))                 # the router stopped: nothing of it

    def test_a_refused_switching_on_leaves_no_directory(self):
        self.tls_node()
        self.extra = FOREIGN                                                # never started: the test's pid file only
        with self.assertRaises(KaskadError):
            self.on()
        self.assertFalse(os.path.lexists(sni443.run_dir()))
        self.extra = ""
        self.w.runner._handlers.insert(0, (["/usr/sbin/nginx", "-t"], (1, "", "nginx: [emerg] unknown directive")))
        with self.assertRaises(KaskadError):
            self.on()
        self.assertFalse(os.path.lexists(sni443.run_dir()))                 # ``_unprepare``

    def test_a_running_router_keeps_its_directory(self):
        """The directory of a running router is systemd's (its relays): never taken from under it."""
        self.on()
        sni443.ensure_run_dir()
        sni443.drop_run_dir(self.w.runner)
        self.assertTrue(os.path.isdir(sni443.run_dir()))
        self.w.sysd.units[sni443.UNIT]["active"] = False
        sni443.drop_run_dir(self.w.runner)
        self.assertFalse(os.path.lexists(sni443.run_dir()))


class GatewayOffTest(RouterCase):
    """С-2: the gateway off or xray not running — the watchdog brings nothing up."""

    def test_gateway_off_nothing_brought_up(self):
        self.on()                                                           # (b) Reality on 443
        conf = util.read_text(sni443.conf_path())
        self.ok("gw", "disable")
        self.w.sysd.units[sni443.UNIT]["active"] = False                    # PartOf: stopped with xray
        self.w.sysd.units[xray.UNIT]["active"] = True                       # even with xray left running
        n = len(self.w.sysd.calls)
        with mock.patch.object(util, "log_tr"):
            self.assertEqual(sni443.check(self.w.runner), {"ok": True, "action": "none"})
        self.assertEqual([a for a in self.w.sysd.calls[n:] if sni443.UNIT in a], [])
        self.assertEqual(util.read_text(sni443.conf_path()), conf)          # the map not drawn as «closed»

    def test_xray_down_nothing_brought_up(self):
        self.on()
        self.w.sysd.units[sni443.UNIT]["active"] = False
        self.w.sysd.units[xray.UNIT]["active"] = False
        n = len(self.w.sysd.calls)
        self.assertEqual(sni443.check(self.w.runner), {"ok": True, "action": "none"})
        self.assertEqual([a for a in self.w.sysd.calls[n:] if sni443.UNIT in a], [])


class ForeignHolderTest(RouterCase):
    """С-3: another program on 443 and the unit not running — never restarted; its own retries stopped."""

    def test_unit_down_next_to_another_program(self):
        self.on()
        self.w.sysd.units[sni443.UNIT]["active"] = False
        self.extra = FOREIGN
        n = len(self.w.sysd.calls)
        got = sni443.check(self.w.runner, repair=False)
        self.assertEqual((got["ok"], got["action"], "stopped" in got), (False, "none", False))
        self.assertEqual([a for a in self.w.sysd.calls[n:] if sni443.UNIT in a and a[1] != "is-active"], [])
        got = sni443.check(self.w.runner)
        self.assertEqual((got["ok"], got["action"], got.get("stopped")), (False, "none", True), got)
        self.assertIn("other", got["problems"])
        self.assertIn("haproxy (pid 777)", got["error"])
        cmds = [a[1] for a in self.w.sysd.calls[n:] if sni443.UNIT in a and a[1] != "is-active"]
        self.assertEqual(cmds, ["stop"])                                    # no reset-failed, enable, restart
        self.extra = ""                                                     # the program went: the next round
        with mock.patch.object(util, "log_tr"):
            self.assertEqual(sni443.check(self.w.runner)["action"], "restarted")


class LockTest(RouterCase):
    """С-4: one lock for the watchdog, ``on``, ``off`` and ``give_way``."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(util, "log_tr")
        p.start()
        self.addCleanup(p.stop)

    def test_a_round_is_skipped_while_another_holds_the_lock(self):
        self.on()
        self.w.sysd.units[sni443.UNIT]["active"] = False
        n = len(self.w.sysd.calls)
        with held_lock():
            self.assertEqual(sni443.check(self.w.runner), {"ok": True, "action": "none", "busy": True})
        self.assertEqual(self.w.sysd.calls[n:], [])                         # not one command
        self.assertEqual(sni443.check(self.w.runner)["action"], "restarted")

    def test_on_and_off_refuse_while_another_holds_it(self):
        self.tls_node()
        with mock.patch.object(sni443, "LOCK_WAIT_S", 0.2), held_lock():
            with self.assertRaises(KaskadError) as cm:
                sni443.on(self.w.runner, yes=True)
            self.assertIn("повторите через минуту", str(cm.exception))
            self.assertFalse(os.path.lexists(sni443.state_path()))
        self.on()
        with mock.patch.object(sni443, "LOCK_WAIT_S", 0.2), held_lock():
            with self.assertRaises(KaskadError):
                sni443.off(self.w.runner)
            self.assertTrue(sni443.enabled() and self.router_active())     # nothing done

    def race(self, other):
        """The order of REV-C2 С-4: a round of the watchdog has read «on» and found the unit down; ``other`` (``off``
        or ``give_way``) comes in another thread right then — it must wait for the round, never run inside it."""
        import threading
        self.on()
        self.w.sysd.units[sni443.UNIT]["active"] = False
        entered, go, asks = threading.Event(), threading.Event(), threading.Event()
        real, real_fd = sni443._check, sni443._lock_fd

        def paused(runner, repair):
            entered.set()
            go.wait(5)
            return real(runner, repair)

        def lock_fd(wait):
            if wait:                                                        # ``other`` asks for the lock
                asks.set()
            return real_fd(wait)
        res = {}
        with mock.patch.object(sni443, "_check", paused), mock.patch.object(sni443, "_lock_fd", lock_fd):
            w = threading.Thread(target=lambda: res.setdefault("check", sni443.check(self.w.runner)))
            w.start()
            self.assertTrue(entered.wait(5))
            o = threading.Thread(target=lambda: res.setdefault("other", other()))
            o.start()
            asked = asks.wait(5)
            o.join(0.3)                                 # it must still wait: the round holds the lock (no result due)
            stopped_early = [a for a in self.w.sysd.calls if a[1:2] == ["disable"] and sni443.UNIT in a]
            alive = o.is_alive()
            go.set()
            w.join(10)
            o.join(10)
        self.assertTrue(asked)                                              # ``other`` takes the lock of the round
        self.assertEqual(stopped_early, [])                                 # off did not run inside the round
        self.assertTrue(alive)
        self.assertEqual(res["check"]["action"], "restarted")
        verbs = [a[1] for a in self.w.sysd.calls if sni443.UNIT in a and a[1] in ("restart", "disable")]
        self.assertEqual(verbs[-2:], ["restart", "disable"])                # the round first, then off
        self.assertFalse(self.router_active())                              # no router left holding 443
        self.assertFalse(os.path.lexists(gsys_unit()))
        self.assertFalse(sni443.enabled())

    def test_off_waits_for_the_round(self):
        self.race(lambda: sni443.off(self.w.runner))

    def test_give_way_waits_for_the_round(self):
        self.race(lambda: sni443.give_way(self.w.runner, "test"))

    def test_a_round_inside_the_switching_on_is_skipped(self):
        """``on``: from the router up to its check under the lock — a round there does nothing."""
        self.tls_node()
        import threading
        got = []
        real = front.wait_443_free

        def wait(runner, limit=None, xray_too=False):
            n = len(self.w.sysd.calls)
            t = threading.Thread(target=lambda: got.append(sni443.check(self.w.runner)))
            t.start()
            t.join(10)
            got.append(self.w.sysd.calls[n:])
            return real(runner, limit=limit, xray_too=xray_too)
        with mock.patch.object(front, "wait_443_free", wait):
            self.assertTrue(sni443.on(self.w.runner, yes=True)["changed"])
        self.assertEqual(got, [{"ok": True, "action": "none", "busy": True}, []])


def gsys_unit():
    from kaskad.gw import sys as gsys
    return gsys.unit_path(sni443.UNIT)


class CheckRepairsTest(RouterCase):
    """С-5: what the watchdog checks and repairs, each by its own test (the mutations of REV-C2)."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(util, "log_tr")
        p.start()
        self.addCleanup(p.stop)

    def test_running_but_not_on_443_is_restarted_and_checked_after(self):
        self.on()
        self.listens = False
        n = len(self.router_cmds("restart"))
        got = sni443.check(self.w.runner)
        self.assertEqual((got["ok"], got["action"], got["problems"]), (False, "restarted", ["443"]), got)
        self.assertIn("journalctl -u kaskad-gw-sni", got["error"])          # ``_wait_router`` after the restart
        self.assertEqual(len(self.router_cmds("restart")), n + 1)

    def test_a_restart_that_fails_is_said(self):
        self.on()
        self.w.sysd.units[sni443.UNIT]["active"] = False
        self.w.sysd.fail_units[sni443.UNIT] = "Job for kaskad-gw-sni.service failed.\n"
        got = sni443.check(self.w.runner)
        self.assertEqual((got["ok"], got["action"]), (False, "restarted"), got)
        self.assertIn("Не удалось запустить kaskad-gw-sni.service", got["error"])
        self.assertIn("Job for kaskad-gw-sni.service failed", got["error"])

    def test_the_unit_file_drawn_again_without_a_restart(self):
        """П-7: only the file differs — written and daemon-reload; the connections stay (no restart)."""
        self.on()
        util.atomic_write(gsys_unit(), "[Unit]\nDescription=old\n", 0o644)
        n, reloads = len(self.router_cmds("restart")), self.w.sysd.reloads
        got = sni443.check(self.w.runner)
        self.assertEqual((got["ok"], got["action"], got["problems"]), (True, "none", ["unit_file"]), got)
        self.assertEqual(util.read_text(gsys_unit()), sni443.unit_text())
        self.assertEqual(self.w.sysd.reloads, reloads + 1)
        self.assertEqual(len(self.router_cmds("restart")), n)
        self.assertEqual(sni443.check(self.w.runner), {"ok": True, "action": "none"})


class OnRefusalsTest(RouterCase):
    """С-5: the refusals of ``on`` and the second ``on``."""

    def test_a_second_on_keeps_the_snapshot(self):
        self.tls_node()
        self.on()
        doc = util.read_text(sni443.state_path())
        n = len(self.router_cmds("enable"))
        got = self.on()
        self.assertEqual((got["ok"], got["changed"]), (True, False))
        self.assertEqual(util.read_text(sni443.state_path()), doc)          # the owner stays xray, not the router
        self.assertEqual(len(self.router_cmds("enable")), n)

    def test_the_gateway_off_is_refused(self):
        self.ok("gw", "disable")
        with self.assertRaises(KaskadError) as cm:
            self.on()
        self.assertNotIsInstance(cm.exception, ConflictError)
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(sni443._present(), [])

    def test_the_stream_module_still_missing_after_its_install_is_refused(self):
        self.tls_node()
        os.unlink(paths.P(sni443.MODULE_PATHS[0]))                          # the plan: install the module
        before = json.dumps(self.cfg(), sort_keys=True)
        with mock.patch.object(sni443, "ensure_stream",
                               lambda runner: {"ok": False, "module": None, "why": "no_module"}):
            with self.assertRaises(KaskadError):
                self.on()
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(sni443._present(), [])
        self.assertEqual(json.dumps(self.cfg(), sort_keys=True), before)


class WayBackTest(RouterCase):
    """С-5: ``leave`` — the former owner checked; nothing to do is no change (П-3)."""

    def test_the_former_owner_not_back_on_443_is_said(self):
        self.tls_node()
        self.on()
        self.xray_listens = False                                           # xray drawn back, but not on 443
        with mock.patch.object(util, "log_tr"):
            left = sni443.leave(self.w.runner)
        self.assertFalse(left["ok"])
        self.assertIn("xray", " ".join(left["errors"]))
        self.assertFalse(sni443.enabled())

    def test_nothing_on_is_no_change(self):
        n = len(self.w.runner.calls)
        self.assertEqual(sni443.leave(self.w.runner), {"ok": True, "changed": False, "errors": [], "text": ""})
        self.assertEqual(self.w.runner.calls[n:], [])
        self.tls_node()
        self.extra = FOREIGN
        with self.assertRaises(KaskadError):
            self.on()                                                       # failed: the state says off + why
        self.assertIn("failed", json.loads(util.read_text(sni443.state_path())))
        n = len(self.w.runner.calls)
        self.assertFalse(sni443.leave(self.w.runner)["changed"])            # П-3
        self.assertEqual(self.w.runner.calls[n:], [])


class InRouterTest(RouterCase):
    def test_only_the_system_unit_itself(self):
        """П-1: the cgroup of the system unit itself (v2 and v1) — not a longer name, not a user's service."""
        for pid, line, want in ((6001, "0::/system.slice/kaskad-gw-sni.service.x", False),
                                (6002, "0::/user.slice/user-1000.slice/user@1000.service/app.slice/kaskad-gw-sni.service",
                                 False),
                                (6003, "1:name=systemd:/system.slice/kaskad-gw-sni.service", True),
                                (6004, "0::/system.slice/kaskad-gw-sni.service", True),
                                (6005, "0::/system.slice/kaskad-gw-sni.service/sub", False)):
            self.write("/proc/%d/cgroup" % pid, line + "\n")
            self.assertEqual(sni443.in_router(pid), want, line)


class GiveWayFirstTest(RouterCase):
    """З-2, С-5: the router lets 443 go as the last step before VLESS moves; its words reach the answer; ``before_xray``
    never swallows a router that would not stop."""

    def order(self):
        from kaskad.gw import ops as gops
        from kaskad.gw.inbounds import vless as vin
        seen = []
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(sni443, "give_way", lambda runner, why: seen.append("gave") or "СЛОВА"))
        stack.enter_context(mock.patch.object(gops, "free_port_for",
                                              lambda st, runner, kind, ports: seen.append("port") or 8443))
        stack.enter_context(mock.patch.object(gops, "_change", lambda runner, mutate: seen.append("change")))
        stack.enter_context(mock.patch.object(vin, "pick_mask", lambda st: dict(PICK)))
        stack.enter_context(mock.patch.object(util, "log_tr"))
        return seen, stack

    def test_make_room(self):
        self.write(sni443.STATE, '{"on": true}')
        seen, stack = self.order()
        with stack:
            got = front.make_room(self.w.runner, "nginx refused")
        self.assertEqual(seen, ["port", "gave", "change"])
        self.assertEqual(got["gave"], "СЛОВА")

    def test_step_aside(self):
        self.write(sni443.STATE, '{"on": true}')
        seen, stack = self.order()
        with stack:
            got = front.step_aside(self.w.runner)
        self.assertEqual(seen, ["port", "gave", "change"])
        self.assertEqual(got, {"port": 443, "gave": "СЛОВА"})

    def test_the_change_failing_after_the_router_went_draws_xray_again(self):
        from kaskad.gw import ops as gops
        self.write(sni443.STATE, '{"on": true}')
        applied = []
        with mock.patch.object(sni443, "give_way", lambda runner, why: "СЛОВА"), \
                mock.patch.object(gops, "_change", side_effect=KaskadError("xray refused")), \
                mock.patch.object(gops, "apply_all", lambda runner: applied.append(1) or {}):
            with self.assertRaises(KaskadError):
                front.step_aside(self.w.runner)
        self.assertEqual(applied, [1])

    def test_make_room_words_reach_the_answer_of_the_site(self):
        """site/ops: nginx refused to sit behind xray — ``make_room``; the words of the router that gave way are in the
        warnings of ``site mode site`` (the rest of that path — its own tests)."""
        def site_on(runner, s, d, deployed, behind=False):
            if behind:
                raise site_ops.Refusal("nginx_test", "nginx refused the socket")
            return {"ok": True}
        with mock.patch.object(site_ops, "_site_on", site_on), \
                mock.patch.object(front, "will_front", lambda st, runner, want=None: True), \
                mock.patch.object(site_ops, "site_checks", lambda st, runner, for_vless: None), \
                mock.patch.object(front, "make_room", lambda runner, why: {"error": "E", "gave": "СЛОВА"}), \
                mock.patch.object(site_ops, "_reissue_warning", lambda out, moved: None), \
                mock.patch.object(util, "log_tr"):
            out = site_ops.mode(self.w.runner, "site", yes=True, vless=False)
        self.assertEqual(out["warnings"], ["E", "СЛОВА"])

    def test_step_back_puts_back_the_port_only(self):
        from kaskad.gw import ops as gops
        got = {}

        def change(runner, mutate):
            r = {"port": 8443}
            mutate({"gateway": {"inbounds": {"vless": r}}}, {})
            got.update(r)
        with mock.patch.object(gops, "_change", change), \
                mock.patch("kaskad.gw.model.inbound", lambda st, kind: st["gateway"]["inbounds"][kind]):
            front.step_back(self.w.runner, {"port": 443, "gave": "СЛОВА"})
        self.assertEqual(got, {"port": 443})

    def test_before_xray_never_swallows_the_router_staying(self):
        self.write(sni443.STATE, '{"on": true}')
        with mock.patch.object(sni443, "give_way", side_effect=KaskadError("kaskad-gw-sni.service did not stop")):
            with self.assertRaises(KaskadError):
                front.before_xray(FakeRunner(), {"inbounds": [{"port": 443, "protocol": "vless", "listen": "::"}]})


class CheckReadsOnAgainTest(RouterCase):
    def test_switched_off_before_the_lock_is_nothing(self):
        """С-4: «on» read before the lock, off by the time it is taken — the round does nothing."""
        r = FakeRunner()
        with mock.patch.object(sni443, "enabled", side_effect=[True, False]):
            self.assertEqual(sni443.check(r), {"ok": True, "action": "none"})
        self.assertEqual(r.calls, [])


class SnapshotFailTest(RouterCase):
    def test_the_snapshot_not_written_leaves_nothing(self):
        """П-6: the snapshot cannot be taken or written — nothing of the router is left (config, sockets, unit)."""
        self.tls_node()
        with mock.patch.object(sni443, "_snapshot", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                self.on()
        self.assertFalse(os.path.lexists(sni443.state_path()))
        self.assertEqual(sni443._present(), [])


class StatusTest(RouterCase):
    """С-5: ``status`` for С3 — the line «Перед откатом версии» while on, 443 the router's alone."""

    def test_off_and_on(self):
        got = sni443.status(self.w.runner)
        self.assertEqual((got["on"], got["before_rollback"], got["unit"], got["holds"]), (False, "", None, None))
        self.on()
        got = sni443.status(self.w.runner)
        self.assertEqual((got["on"], got["unit"], got["holds"], got["map_ok"]), (True, True, True, True))
        self.assertIn("kaskadctl site shared443 off", got["before_rollback"])
        self.assertEqual(got["snapshot"]["scheme"], "b")
        self.extra = FOREIGN
        self.assertFalse(sni443.status(self.w.runner)["holds"])             # another program next to it
        self.extra = ""
        self.listens = False
        self.assertFalse(sni443.status(self.w.runner)["holds"])             # nobody on 443


if __name__ == "__main__":
    unittest.main()
