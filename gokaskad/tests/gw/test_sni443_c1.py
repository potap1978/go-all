"""3.3.7.17, the shared TCP 443, step С1 (SPEC-TT §5.1–5.2, §8 С1) — no network, no nginx, no systemd (FakeRunner):

* ``plan``: the layouts (a) xray TLS on 443, (b) Reality on 443, (c) the site on 443 — ``site_on_443``, (d) 443 free; the
  name of TrustTunnel «на 443» from its inbound (a stand-in under the kind ``tt``); a domain that is not a plain DNS
  name never reaches the map; nginx without the stream module — ``no_stream``;
* ``render`` — references (a), (b), (d): ``error_log stderr``, the map, PROXY to every backend, the relay of TrustTunnel
  that reads it, «closed», the timeouts and the limits; ``unit_text`` — a reference (``-e stderr``, ``PartOf`` xray,
  ``ExecCondition=+``);
* ``patch_xray``: the VLESS inbound of 443 on ``…/tls.sock,0660`` (``reality.sock`` in (b)) with
  ``acceptProxyProtocol``, the port and everything else untouched, the input never changed; OFF — the very same list,
  the config of xray byte for byte (the gateway of a node of 3.3.7.16 with VLESS TLS on 443);
* the directory of the sockets (tmpfiles ``2750 kaskad-xray kaskad-sni``), the user, the stream module (``nginx -V``,
  the package only when its file is missing), ``nft_rules`` (only on and with TrustTunnel on 443), ``off``.
"""

import contextlib
import json
import os
import unittest
from unittest import mock

from kaskad import paths, secrets, state, util
from kaskad.errors import KaskadError
from kaskad.gw import registry, sni443, ttnet, xray
from kaskad.gw.inbounds import base, vless as vin
from kaskad.sysrun import FakeRunner
from tests.helpers import RootCase

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "fixtures", "gw", "sni")
DOMAIN = "example.com"
LABEL_HOST = "k7m2q9xa.example.com"


def golden(name):
    with open(os.path.join(GOLDEN, name), encoding="utf-8") as f:
        return f.read()


class FakeTT(base.Inbound):
    """The inbound TrustTunnel as gw/sni443.py asks it (``on443``, ``hostname``, ``port``); since the joint «tt» is a
    known kind — the rest of an adapter (apply, xray_routing…) is the base one: nothing installed, nothing to run."""
    kind = "tt"
    title = "TrustTunnel"

    def __init__(self, host=LABEL_HOST, port=24443, on443=True):
        self.host, self.p, self.on = host, port, on443

    def on443(self, st):
        return self.on

    def hostname(self, st):
        return self.host

    def port(self, st):
        return self.p


def node(scheme, tt=False):
    """The state of a node of the layout ``scheme``: (a) VLESS TLS on 443 with the site; (b) Reality on 443, no site;
    (c) the site on 443, Reality on 8443; (d) no VLESS."""
    inbounds = {}
    site = {}
    if scheme == "a":
        inbounds["vless"] = {"port": 443, "security": "tls", "want": "tls"}
        site = {"domain": DOMAIN, "mode": "site", "cert": "letsencrypt"}
    elif scheme == "b":
        inbounds["vless"] = {"port": 443, "security": "reality"}
    elif scheme == "c":
        inbounds["vless"] = {"port": 8443, "security": "reality"}
        site = {"domain": DOMAIN, "mode": "site", "cert": "letsencrypt"}
    if tt:
        inbounds["tt"] = {"port": 24443, "on443": True, "sni_label": "k7m2q9xa"}
    return {"gateway": {"enabled": True, "inbounds": inbounds}, "site": site}


class SniCase(RootCase):
    def setUp(self):
        super().setUp()
        for path in ("/etc/kaskad/site/tls/current/fullchain.pem", "/etc/kaskad/site/tls/current/privkey.pem"):
            self.write(path, "PEM\n")                    # the copy of the certificate: front.tls_wanted
        self.write("/proc/net/if_inet6", "00000000000000000000000000000001 01 80 10 80       lo\n", 0o644)
        self.addCleanup(registry.reset)

    def tt(self, ad=None):
        registry.register(ad or FakeTT())

    def on(self, doc=None):
        self.write(sni443.STATE, json.dumps({"on": True} if doc is None else doc))

    def text(self, s):
        return s.replace(self.root, "")

    def owners(self, got=None):
        """The users of a node by their names (REV-C1 З-6: a mock of any name hid the owner kaskad-sni for kaskad-xray):
        kaskad-xray uid 990 gid 991, kaskad-sni uid 993 gid 994; ``got`` — the chown calls."""
        uids, gids = {"kaskad-xray": 990, "kaskad-sni": 993}, {"kaskad-xray": 991, "kaskad-sni": 994}
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(sni443, "_getpwnam", lambda n: mock.Mock(pw_uid=uids[n])))
        stack.enter_context(mock.patch.object(sni443, "_getgrnam", lambda n: mock.Mock(gr_gid=gids[n])))
        stack.enter_context(mock.patch.object(sni443, "_chown", lambda p, u, g: (got if got is not None else []).append(
            (p, u, g))))
        return stack


class PlanTest(SniCase):
    def test_layouts(self):
        p = sni443.plan(node("a"))
        self.assertEqual((p["ok"], p["scheme"], p["routes"], p["default"]), (True, "a", [(DOMAIN, "tls")], "tls"))
        p = sni443.plan(node("b"))
        self.assertEqual((p["ok"], p["scheme"], p["routes"], p["default"]), (True, "b", [], "reality"))
        p = sni443.plan(node("c"))
        self.assertEqual((p["ok"], p["scheme"], p["why"]), (False, "c", "site_on_443"))
        self.assertIn("VLESS", sni443.why_text(p))
        p = sni443.plan(node("d"))                       # П-5 REV-C2 (С3): no TrustTunnel — nothing to share
        self.assertEqual((p["ok"], p["scheme"], p["why"], p["routes"]), (False, "d", "nothing", []))
        self.assertIn("443", sni443.why_text(p))
        self.tt(FakeTT(on443=False))                    # TrustTunnel on, «на 443» not ticked yet: its tick needs the router
        p = sni443.plan(node("d", tt=True))
        self.assertEqual((p["ok"], p["scheme"], p["routes"], p["default"]), (True, "d", [], "close"))
        st = node("a")
        os.unlink(self.path("/etc/kaskad/site/tls/current/privkey.pem"))       # no copy of the pair: Reality then
        self.assertEqual(sni443.plan(st)["scheme"], "c")
        st["gateway"]["inbounds"]["vless"]["enabled"] = False
        self.assertEqual(sni443.plan(st)["scheme"], "c")

    def test_trusttunnel_on_443(self):
        self.tt()
        for scheme, routes in (("a", [(DOMAIN, "tls"), (LABEL_HOST, "tt")]), ("b", [(LABEL_HOST, "tt")]),
                               ("d", [(LABEL_HOST, "tt")])):
            p = sni443.plan(node(scheme, tt=True))
            self.assertEqual(p["routes"], routes, scheme)
            self.assertEqual(p["tt"], {"host": LABEL_HOST, "port": 24443})
        self.assertIsNone(sni443.plan(node("a"))["tt"])                     # the inbound not installed
        st = node("b", tt=True)
        st["gateway"]["inbounds"]["tt"]["enabled"] = False
        self.assertIsNone(sni443.plan(st)["tt"])
        for bad in (FakeTT(on443=False), FakeTT(host="x; include /etc/shadow"), FakeTT(host="a b.example.com"),
                    FakeTT(host="nodot"), FakeTT(port=443), FakeTT(port=True), FakeTT(port=70000)):
            registry.register(bad)
            self.assertIsNone(sni443.plan(node("d", tt=True))["tt"], vars(bad))
        boom = FakeTT()
        boom.hostname = mock.Mock(side_effect=RuntimeError("another step"))
        registry.register(boom)
        self.assertTrue(sni443.plan(node("b", tt=True))["ok"])
        registry.register(FakeTT(host="t0123456789.invalid"))               # without a domain: the self-signed name
        self.assertEqual(sni443.plan(node("b", tt=True))["routes"], [("t0123456789.invalid", "tt")])

    def test_only_names_of_ours_reach_the_map(self):
        """SPEC-TT §7.3: a domain of the state that is not a plain DNS name (an edited state.json) — no map at all."""
        for bad in ("example.com;\n}", "example.com default kaskad_tt", "*.example.com", "exa mple.com", "-a.example.com",
                    "a" * 64 + ".com"):
            st = node("a")
            st["site"]["domain"] = bad
            p = sni443.plan(st)
            self.assertEqual((p["ok"], p["why"]), (False, "bad_name"), bad)
            with self.assertRaises(KaskadError):
                sni443.render(st, p)
        st = node("a")
        st["site"]["domain"] = "Example.COM"
        self.assertEqual(sni443.plan(st)["routes"], [(DOMAIN, "tls")])

    def test_stream_missing(self):
        p = sni443.plan(node("a"), stream={"ok": False, "module": None, "why": "no_stream"})
        self.assertEqual((p["ok"], p["why"]), (False, "no_stream"))
        self.assertTrue(sni443.why_text(p))
        p = sni443.plan(node("a"), stream={"ok": True, "module": None, "why": ""})          # built in: no load_module
        self.assertNotIn("load_module", sni443.render(node("a"), p))

    def test_ipv6_as_before(self):
        """[::]:443 exactly when 443 was open by IPv6 before the router: TLS — the machine has IPv6; Reality — an IPv6
        given to the devices as well."""
        self.assertTrue(sni443.plan(node("a"))["six"])
        self.tt()
        self.assertTrue(sni443.plan(node("d", tt=True))["six"])
        with mock.patch("kaskad.gw.addresses.give6_of", lambda st: None):
            self.assertFalse(sni443.plan(node("b"))["six"])
        with mock.patch("kaskad.gw.addresses.give6_of", lambda st: "2001:db8::5"):
            self.assertTrue(sni443.plan(node("b"))["six"])
        os.unlink(self.path("/proc/net/if_inet6"))
        self.assertFalse(sni443.plan(node("a"))["six"])


class RenderTest(SniCase):
    def test_references(self):
        self.tt()
        with mock.patch("kaskad.gw.addresses.give6_of", lambda st: None):
            got = dict((s, self.text(sni443.render(node(s, tt=True)))) for s in ("a", "b", "d"))
        for s in ("a", "b", "d"):
            self.assertEqual(got[s], golden("nginx-%s.conf" % s), s)
            for line in ("error_log stderr warn;", "user kaskad-sni;", "worker_rlimit_nofile 65536;",
                         "worker_connections 16384;", "preread_timeout 10s;", "proxy_timeout 6h;",
                         "proxy_connect_timeout 5s;", "ssl_preread on;", "proxy_protocol on;",
                         "load_module /usr/lib/nginx/modules/ngx_stream_module.so;"):
                self.assertIn(line, got[s], (s, line))
        self.assertIn("listen 443;\n        listen [::]:443;", got["a"])
        self.assertNotIn("[::]", got["b"])
        # TrustTunnel takes no PROXY: only the relay reads it, and the relay proxies without it
        relay = got["a"].split("listen unix:/run/kaskad-gw-sni/tt.sock proxy_protocol;")[1].split("}")[0]
        self.assertIn("proxy_pass 127.0.0.1:24443;", relay)
        self.assertNotIn("proxy_protocol on", relay)
        self.assertNotIn("kaskad_close", got["a"])                         # (a): everything else — xray TLS
        self.assertIn("default kaskad_close;", got["d"])
        self.assertIn('return "";', got["d"])
        self.assertEqual(sni443.render(node("a", tt=True)), sni443.render(node("a", tt=True)))     # deterministic

    def test_without_trusttunnel_no_relay(self):
        text = sni443.render(node("a"))
        self.assertNotIn("kaskad_tt", text)
        self.assertNotIn("tt.sock", text)

    def test_unit_reference(self):
        text = self.text(sni443.unit_text())
        self.assertEqual(text, golden("kaskad-gw-sni.service"))
        for line in ("ExecStart=/usr/sbin/nginx -c /etc/kaskad/gw/sni/nginx.conf -e stderr -g 'daemon off;'",
                     "PartOf=kaskad-gw-xray.service", "ExecCondition=+/opt/kaskad/bin/kaskadctl gw tt-ok",
                     "LimitNOFILE=65536", "RuntimeDirectory=kaskad-gw-sni"):
            self.assertIn(line, text.splitlines())
        self.assertTrue(sni443.UNIT.startswith("kaskad-gw-") and sni443.UNIT.endswith(".service"))   # gw purge glob


class PatchXrayTest(SniCase):
    def tls_inbounds(self):
        return [{"tag": "gw-vless", "listen": "::", "port": 443, "protocol": "vless",
                 "settings": {"clients": [{"id": "u", "email": "m", "flow": "xtls-rprx-vision"}], "decryption": "none",
                              "fallbacks": [{"dest": "/run/kaskad-vless/site.sock", "xver": 1}]},
                 "streamSettings": {"network": "tcp", "security": "tls",
                                    "tlsSettings": {"serverName": DOMAIN, "rejectUnknownSni": True}}},
                {"tag": "gw-socks", "listen": "0.0.0.0", "port": 1080, "protocol": "socks", "settings": {}}]

    def test_off_is_the_same_list(self):
        ibs = self.tls_inbounds()
        self.assertIs(sni443.patch_xray(node("a"), ibs), ibs)
        self.on({"on": False})
        self.assertIs(sni443.patch_xray(node("a"), ibs), ibs)
        self.on({"on": "yes"})
        self.assertIs(sni443.patch_xray(node("a"), ibs), ibs)
        self.write(sni443.STATE, "not json")
        self.assertIs(sni443.patch_xray(node("a"), ibs), ibs)
        self.on()
        self.assertIs(sni443.patch_xray(node("c"), ibs), ibs)              # the site on 443: nothing to share

    def test_tls_behind_the_router(self):
        self.on()
        ibs = self.tls_inbounds()
        before = json.dumps(ibs, sort_keys=True)
        got = sni443.patch_xray(node("a"), ibs)
        self.assertEqual(json.dumps(ibs, sort_keys=True), before)          # the input untouched
        ib = got[0]
        self.assertEqual(self.text(ib["listen"]), "/run/kaskad-sni/tls.sock,0660")
        self.assertEqual(ib["streamSettings"]["sockopt"], {"acceptProxyProtocol": True})
        want = json.loads(before)
        want[0]["listen"] = ib["listen"]
        want[0]["streamSettings"]["sockopt"] = {"acceptProxyProtocol": True}
        self.assertEqual(got, want)                                         # the port 443 and all the rest as they were
        self.assertEqual(got[0]["port"], 443)
        # another port, another tag, another protocol on 443 — not the inbound of VLESS on 443: untouched
        for change in ({"port": 8443}, {"tag": "gw-other"}, {"protocol": "trojan"}):
            other = [dict(ibs[0], **change)]
            self.assertEqual(sni443.patch_xray(node("a"), other), other, change)
            self.assertIs(sni443.patch_xray(node("a"), other)[0], other[0], change)

    def test_reality_behind_the_router(self):
        self.on()
        ibs = [{"tag": "gw-vless", "listen": "0.0.0.0", "port": 443, "protocol": "vless", "settings": {},
                "streamSettings": {"network": "tcp", "security": "reality", "sockopt": {"tcpFastOpen": True},
                                   "realitySettings": {"dest": "www.example.org:443", "xver": 0}}}]
        got = sni443.patch_xray(node("b"), ibs)
        self.assertEqual(self.text(got[0]["listen"]), "/run/kaskad-sni/reality.sock,0660")
        self.assertEqual(got[0]["streamSettings"]["sockopt"], {"tcpFastOpen": True, "acceptProxyProtocol": True})
        self.assertIs(sni443.patch_xray(node("a"), ibs)[0], ibs[0])          # Reality in a TLS layout: not ours
        self.assertEqual(sni443.VLESS_TAG, vin.TAG)


class SocketsUserStreamTest(SniCase):
    def test_sock_dir(self):
        got = []
        with self.owners(got):
            sni443.ensure_sock_dir()
        self.assertEqual(got, [(sni443.sock_dir(), 990, 994)])               # kaskad-xray : group kaskad-sni
        self.assertEqual(os.stat(sni443.sock_dir()).st_mode & 0o7777, 0o2750)
        self.assertEqual(util.read_text(sni443.tmpfiles_path()),
                         "# Kaskad 3: the sockets of xray behind the shared 443 (gw/sni443.py)\n"
                         "d /run/kaskad-sni 2750 kaskad-xray kaskad-sni -\n")
        sni443.drop_sock_dir()
        self.assertFalse(os.path.exists(sni443.sock_dir()) or os.path.exists(sni443.tmpfiles_path()))
        # the site's own socket directory and its tmpfiles line are never this module's
        self.assertNotEqual(sni443.SOCK_DIR, "/run/kaskad-vless")
        self.assertNotIn("kaskad-vless", sni443.tmpfiles_text())

    def test_user(self):
        made = {}

        def useradd(argv, _input):
            made[argv[-1]] = 993
            return 0, "", ""

        def getpwnam(name):
            if name not in made:
                raise KeyError(name)
            return mock.Mock(pw_uid=made[name])
        r = FakeRunner()
        r.on(["useradd"], useradd)
        with mock.patch.object(sni443, "_getpwnam", getpwnam), mock.patch.object(util, "log_tr"):
            self.assertEqual(sni443.ensure_user(r), 993)
            self.assertEqual(sni443.ensure_user(r), 993)
        cmd = r.commands(["useradd"])
        self.assertEqual(len(cmd), 1)
        self.assertEqual(cmd[0][:5], ["useradd", "--system", "--user-group", "--no-create-home", "--home-dir"])
        self.assertEqual(cmd[0][-1], "kaskad-sni")
        r2 = FakeRunner()
        r2.on(["useradd"], lambda a, i: (9, "", "useradd: cannot lock /etc/passwd"))
        with mock.patch.object(sni443, "_getpwnam", mock.Mock(side_effect=KeyError("x"))), \
                self.assertRaises(KaskadError) as cm:
            sni443.ensure_user(r2)
        self.assertIn("cannot lock", str(cm.exception))

    def nginx_v(self, args):
        r = FakeRunner()
        r.on([sni443.NGINX, "-V"], lambda a, i: (0, "", "nginx version: nginx/1.22.1\nbuilt with OpenSSL 3.0.11\n"
                                                         "configure arguments: %s\n" % args))
        return r

    def test_stream_info(self):
        deb = "--prefix=/usr/share/nginx --with-stream=dynamic --with-stream_ssl_module --with-stream_ssl_preread_module"
        self.assertEqual(sni443.stream_info(self.nginx_v(deb)), {"ok": False, "module": None, "why": "no_module"})
        self.write(sni443.MODULE_PATHS[0], "ELF")
        self.assertEqual(sni443.stream_info(self.nginx_v(deb)),
                         {"ok": True, "module": sni443.MODULE_PATHS[0], "why": ""})
        self.assertEqual(sni443.stream_info(self.nginx_v("--with-stream --with-stream_ssl_preread_module")),
                         {"ok": True, "module": None, "why": ""})
        for args in ("--with-stream=dynamic --with-stream_ssl_module", "--with-http_ssl_module",
                     "--with-stream_ssl_preread_module"):
            self.assertEqual(sni443.stream_info(self.nginx_v(args))["why"], "no_stream", args)
        r = FakeRunner()
        r.on([sni443.NGINX], lambda a, i: (127, "", "not found"))
        self.assertEqual(sni443.stream_info(r)["why"], "no_nginx")

    def test_ensure_stream_installs_only_the_missing_package(self):
        deb = "--with-stream=dynamic --with-stream_ssl_preread_module"
        r = self.nginx_v(deb)
        got = []

        def apt(runner, pkgs, mask=(), timeout=None):
            got.append(list(pkgs))
            self.write(sni443.MODULE_PATHS[0], "ELF")
            return list(pkgs)
        with mock.patch("kaskad.gw.sys.apt_install", apt), mock.patch.object(util, "log_tr"):
            self.assertTrue(sni443.ensure_stream(r)["ok"])
            self.assertTrue(sni443.ensure_stream(r)["ok"])                 # there: no second install
        self.assertEqual(got, [["libnginx-mod-stream"]])
        with mock.patch("kaskad.gw.sys.apt_install", side_effect=AssertionError("apt")):
            self.assertEqual(sni443.ensure_stream(self.nginx_v("--with-http_ssl_module"))["why"], "no_stream")
        os.unlink(self.path(sni443.MODULE_PATHS[0]))
        with mock.patch("kaskad.gw.sys.apt_install", side_effect=KaskadError("E: Unable to locate package")), \
                self.assertRaises(KaskadError) as cm:
            sni443.ensure_stream(r)
        self.assertIn("libnginx-mod-stream", str(cm.exception))


class NftOffTest(SniCase):
    def test_nft_rules_only_on_with_trusttunnel_on_443(self):
        self.tt()
        empty = {"before": [], "out": [], "out6": []}
        self.assertEqual(sni443.nft_rules(node("a", tt=True)), empty)        # off
        self.on()
        self.assertEqual(sni443.nft_rules(node("a")), empty)                  # no TrustTunnel on 443
        self.assertEqual(sni443.nft_rules(node("c", tt=True)), empty)         # the site on 443
        with mock.patch.object(sni443, "uid", lambda: 992):
            got = sni443.nft_rules(node("a", tt=True))
        # the joint (П-2 REV-C1): every address of the node — with HTTP/3 the server listens on [::]:P
        fence = "fib daddr type local tcp dport 24443 meta skuid != { 0, 992 } reject"
        self.assertEqual(got, dict(empty, out=[fence], out6=[fence]))
        self.assertEqual(sni443.nft_rules(node("d", tt=True))["out"],
                         ["fib daddr type local tcp dport 24443 meta skuid != 0 reject"])
        with mock.patch.object(sni443, "uid", lambda: 992), mock.patch.object(ttnet, "_module", lambda n: (
                sni443 if n == "kaskad.gw.sni443" else None)):
            self.assertEqual(ttnet.rules(node("a", tt=True))["out"], got["out"])   # gw/ttnet.py takes it as it is
            self.assertEqual(ttnet.rules(node("a", tt=True))["out6"], got["out6"])

    def test_off_with_nothing_there_runs_nothing(self):
        r = FakeRunner()
        self.assertEqual(sni443.off(r), {"ok": True, "done": [], "errors": []})
        self.assertEqual(r.calls, [])
        self.write(sni443.STATE, '{"x": 1, "on": false}')                  # already off: its file as it was
        with mock.patch.object(util, "log_tr"):
            self.assertTrue(sni443.off(r)["ok"])
        self.assertEqual(util.read_text(sni443.state_path()), '{"x": 1, "on": false}')
        self.assertEqual(r.calls, [])

    def test_off_takes_away_what_is_there(self):
        r = FakeRunner()
        r.on(["systemctl", "show", "-p", "ActiveState"], "inactive\n")
        r.on(["systemctl"], lambda a, i: (0, "", ""))
        self.on({"on": True, "was": {"scheme": "a"}})
        self.write("/etc/systemd/system/" + sni443.UNIT, sni443.unit_text(), 0o644)
        self.write(sni443.CONF, "stream {}\n")
        with self.owners():
            sni443.ensure_sock_dir()
        with mock.patch.object(util, "log_tr"):
            res = sni443.off(r)
        self.assertEqual(res, {"ok": True, "done": ["state", "unit", "files"], "errors": []})
        self.assertFalse(sni443.enabled())
        self.assertEqual(json.loads(util.read_text(sni443.state_path())), {"on": False, "was": {"scheme": "a"}})
        self.assertEqual(os.stat(sni443.state_path()).st_mode & 0o777, 0o600)
        for p in (paths.P("/etc/systemd/system/" + sni443.UNIT), paths.P(sni443.CONF_DIR), sni443.sock_dir(),
                  sni443.tmpfiles_path()):
            self.assertFalse(os.path.lexists(p), p)
        self.assertIn(["systemctl", "disable", "--now", sni443.UNIT], r.commands(["systemctl", "disable"]))
        self.assertEqual(r.unmatched, [])

    def test_contract_of_the_inbound(self):
        """gw/inbounds/tt.py ``down`` (dev-17tv) calls ``sni443.off(runner)`` when the module is there, and reads
        /etc/kaskad/gw/sni443.json ``on`` itself (``sni443_on``)."""
        import inspect
        self.assertEqual(list(inspect.signature(sni443.off).parameters), ["runner"])
        self.assertEqual(sni443.STATE, "/etc/kaskad/gw/sni443.json")
        self.assertEqual(sni443.USER, "kaskad-sni")


class XrayByteForByteTest(SniCase):
    """The gateway's own render: off — the inbounds of the adapters exactly (one call in gw/xray.py); on — only the VLESS
    inbound of 443 moved behind the router."""

    def test_adapter_inbounds(self):
        st = node("a")
        ibs = [{"tag": "gw-vless", "port": 443, "protocol": "vless", "listen": "::",
                "streamSettings": {"security": "tls"}}]
        ad = mock.Mock(xray_inbounds=lambda st, sec: ibs)
        with mock.patch.object(xray, "_adapters", lambda st: iter([("vless", ad)])):
            off = xray.adapter_inbounds(st, {})
            self.assertEqual(off, ibs)
            self.assertIsNot(off[0], ibs[0])                                 # the deep copy of before
            self.on()
            on = xray.adapter_inbounds(st, {})
        self.assertEqual(self.text(on[0]["listen"]), "/run/kaskad-sni/tls.sock,0660")
        self.assertEqual(ibs[0]["listen"], "::")



from tests.test_gw_vless_front import FrontCase                            # noqa: E402 — a node of 3.3.7.16
from kaskad.site import ops as site_ops                                    # noqa: E402


class XrayOfANodeTest(FrontCase):
    """A node with its site and VLESS + TLS on 443 (3.3.7.16): the router off — the render of xray is the one of before
    byte for byte; on — only the VLESS inbound moves to the socket with PROXY (the fallback to the site, the port, the
    users stay)."""

    def test_render_off_and_on(self):
        site_ops.mode(self.w.runner, "site", yes=True)
        st, sec = state.load(), secrets.load()
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("tls", 443))
        with mock.patch.object(sni443, "patch_xray", lambda st, ibs: ibs):
            before = json.dumps(xray.render(st, sec, []), sort_keys=True)
        self.assertEqual(json.dumps(xray.render(st, sec, []), sort_keys=True), before)
        with open(paths.P(sni443.STATE), "w") as f:
            f.write('{"on": true}')
        on = xray.render(st, sec, [])
        want = json.loads(before)
        ib = [i for i in want["inbounds"] if i["tag"] == "gw-vless"][0]
        ib["listen"] = sni443.sock_path("tls") + ",0660"
        ib["streamSettings"]["sockopt"] = {"acceptProxyProtocol": True}
        self.assertEqual(on, want)
        # the router reads only the SNI (ssl_preread): the ALPN and both fallbacks of a new inbound stay xray's
        self.assertEqual(ib["settings"]["fallbacks"], [{"dest": paths.P("/run/kaskad-vless/site.sock"), "xver": 1},
                                                       {"alpn": "h2", "dest": paths.P("/run/kaskad-vless/site-h2.sock"),
                                                        "xver": 1}])
        self.assertEqual(ib["streamSettings"]["tlsSettings"]["alpn"], ["h2", "http/1.1"])


from kaskad import nft                                                     # noqa: E402
from kaskad.gw import net                                                  # noqa: E402
from tests.gwcase import GwCase                                            # noqa: E402


class TableTest(GwCase):
    """The table through the emulator of nft (tests/fakes_nft.py): the rule of the router loads, ``verify`` counts it and
    reads its port (REV-Х2 З-2: a port of TrustTunnel that changed without a full apply is seen); off — the text of
    before, byte for byte."""

    def test_rule_loads_and_verify_reads_its_port(self):
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        self.addCleanup(registry.reset)
        registry.register(FakeTT())
        st["gateway"]["inbounds"]["tt"] = {"port": 24443, "on443": True}
        plain = nft.render_full(st)                                        # since the joint: the rules of TT itself
        self.assertNotIn("dport 24443 meta skuid", plain)                  # the router off: no fence of it
        os.makedirs(os.path.dirname(paths.P(sni443.STATE)), exist_ok=True)
        with open(paths.P(sni443.STATE), "w") as f:
            f.write('{"on": true}')
        self.assertEqual(sni443.plan(st)["scheme"], "d")
        with mock.patch.object(sni443, "uid", lambda: 992):
            text = nft.render_full(st)
            fence = "fib daddr type local tcp dport 24443 meta skuid != { 0, 992 } reject"
            self.assertEqual(text.count(fence), 2, text)                   # gw_out and gw_out6 (П-2 REV-C1)
            self.assertEqual(self.w.nft.run_script(text, True)[0], 0, text)
            self.assertEqual(net.verify(st, nft.read_live(self.w.runner)), [])
            registry.register(FakeTT(port=24444))                          # the port moved without a full apply
            probs = net.verify(st, nft.read_live(self.w.runner))
        self.assertEqual(len(probs), 1, probs)
        self.assertIn("24443", probs[0])
        self.assertIn("24444", probs[0])


class ContractOfTheInboundTest(SniCase):
    """REV-3317-TT-C1 С-1, С-2: what gw/inbounds/tt.py of dev-17tv calls (``watch_round`` -> ``check(runner)``,
    ``down`` -> ``off(runner)`` and only exceptions caught)."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(util, "log_tr")
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def watch_round(runner):
        """The lines of ``tt.watch_round`` (dev-17tv tt.py:1182-1189): a failure of the check is trouble."""
        import importlib
        try:
            sni = importlib.import_module("kaskad.gw.sni443").check(runner)
        except Exception as e:                          # noqa: BLE001
            sni = {"ok": False, "action": "none", "error": str(e)}
        return sni, isinstance(sni, dict) and sni.get("ok") is False

    @staticmethod
    def down_step(runner):
        """The step of ``tt.down`` (dev-17tv tt.py:1353-1361): an exception is a warning, a return value is not read."""
        try:
            sni443.off(runner)
        except Exception as e:                          # noqa: BLE001
            return str(e)
        return ""

    def test_check_off_is_ok_and_runs_nothing(self):
        r = FakeRunner()
        sni, trouble = self.watch_round(r)
        self.assertEqual(sni, {"ok": True, "action": "none"})
        self.assertFalse(trouble)
        self.assertEqual(r.calls, [])
        self.write(sni443.STATE, '{"on": false}')
        self.assertEqual(self.watch_round(r), ({"ok": True, "action": "none"}, False))
        self.assertEqual(r.calls, [])

    def on_with_unit(self, r, stopped="inactive"):
        r.on(["systemctl", "show", "-p", "ActiveState"], stopped + "\n")
        r.on(["systemctl"], lambda a, i: (0, "", ""))
        self.on({"on": True, "scheme": "a"})
        self.write("/etc/systemd/system/" + sni443.UNIT, sni443.unit_text(), 0o644)
        self.write(sni443.CONF, "stream {}\n")

    def test_state_not_written_keeps_the_router_and_says_so(self):
        """A full disk: the state cannot say off and cannot go — the unit stays (443 keeps its owner), tt.down warns."""
        r = FakeRunner()
        self.on_with_unit(r)
        with mock.patch.object(util, "atomic_write", side_effect=OSError(28, "No space left on device")), \
                mock.patch.object(sni443.os, "unlink", side_effect=OSError(30, "Read-only file system")):
            warn = self.down_step(r)
        self.assertIn("No space left on device", warn)
        self.assertTrue(sni443.enabled())
        self.assertEqual(r.commands(["systemctl", "disable"]), [])
        self.assertTrue(os.path.exists(paths.P("/etc/systemd/system/" + sni443.UNIT)))

    def test_state_not_written_but_removed_is_off(self):
        r = FakeRunner()
        self.on_with_unit(r)
        with mock.patch.object(util, "atomic_write", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.down_step(r), "")
        self.assertFalse(os.path.exists(sni443.state_path()))
        self.assertFalse(sni443.enabled())
        self.assertIn(["systemctl", "disable", "--now", sni443.UNIT], r.commands(["systemctl", "disable"]))

    def test_unit_still_active_is_a_failure_and_xray_stays_behind_it(self):
        r = FakeRunner()
        self.on_with_unit(r, stopped="active")
        warn = self.down_step(r)
        self.assertIn(sni443.UNIT, warn)
        self.assertTrue(sni443.enabled())                                   # xray stays on its socket
        self.assertTrue(os.path.exists(sni443.conf_path()))                 # the router keeps its config
        self.assertTrue(os.path.exists(paths.P("/etc/systemd/system/" + sni443.UNIT)))

    def test_disable_refused_is_a_failure(self):
        """``disable`` refused: a failure said; the unit stopped all the same — the state stays off (443 free for xray
        drawn back on it), and REV-C2 З-1: its file and its ``*.wants`` link go (daemon-reload) — no router with xray
        at the next boot."""
        r = FakeRunner()
        r.on(["systemctl", "disable"], (1, "", "Failed to disable unit: Access denied"))
        self.on_with_unit(r)
        link = paths.P("/etc/systemd/system/kaskad-gw-xray.service.wants/" + sni443.UNIT)
        os.makedirs(os.path.dirname(link))
        os.symlink(paths.P("/etc/systemd/system/" + sni443.UNIT), link)
        warn = self.down_step(r)
        self.assertIn("Access denied", warn)
        self.assertIn("systemctl disable", warn)                           # said as a failure of disable, not of a stop
        self.assertFalse(sni443.enabled())
        self.assertFalse(os.path.lexists(paths.P("/etc/systemd/system/" + sni443.UNIT)))
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(r.commands(["systemctl", "daemon-reload"]))

    def test_names_of_the_steps_in_the_language_of_the_journal(self):
        from kaskad.i18n import tr
        for step in ("state", "unit", "files"):
            self.assertNotEqual(tr("gw_sni443.step." + step), "gw_sni443.step." + step)


class FakeOcserv(object):
    """An inbound of another kind that holds TCP 443 by its record (ocserv, SSTP)."""
    kind = "ocserv"
    title = "OpenConnect"

    def ports(self, st):
        return [("tcp", 443), ("udp", 443)]


class ReviewNotableTest(SniCase):
    """REV-3317-TT-C1 З-1…З-6 (each test fails without its change)."""

    def test_router_comes_back_with_xray(self):
        """З-1: PartOf passes no start — WantedBy xray brings the router up with ``gw enable``; REV-C2 С-2: xray alone
        (no multi-user.target — the gateway off never brings the router up at a boot)."""
        lines = sni443.unit_text().splitlines()
        self.assertIn("WantedBy=kaskad-gw-xray.service", lines)
        self.assertEqual([ln for ln in lines if "multi-user.target" in ln], [])
        self.assertIn("PartOf=kaskad-gw-xray.service", lines)

    def test_owner_of_the_sockets_not_set_is_a_refusal(self):
        """З-2: no user kaskad-xray (or chown refused) — KaskadError, no directory of root's alone left to xray."""
        def nobody(name):
            raise KeyError(name)
        with mock.patch.object(sni443, "_getpwnam", nobody), self.assertRaises(KaskadError) as cm:
            sni443.ensure_sock_dir()
        self.assertIn("kaskad-xray:kaskad-sni", str(cm.exception))
        self.assertFalse(os.path.exists(sni443.tmpfiles_path()))
        with self.owners(), mock.patch.object(sni443, "_chown", side_effect=PermissionError(1, "Operation not permitted")), \
                self.assertRaises(KaskadError):
            sni443.ensure_sock_dir()

    def test_another_inbound_on_443_is_busy(self):
        """З-3: ocserv (any other inbound) holding TCP 443 — ``busy_443`` with its name; on or off."""
        registry.register(FakeOcserv())
        st = node("b")
        st["gateway"]["inbounds"]["ocserv"] = {"port": 443, "enabled": False}
        p = sni443.plan(st)
        self.assertEqual((p["ok"], p["why"], p["busy"]), (False, "busy_443", ["OpenConnect"]))
        self.assertIn("OpenConnect", sni443.why_text(p))
        st["gateway"]["inbounds"]["ocserv"]["port"] = 4443
        with mock.patch.object(FakeOcserv, "ports", lambda self, st: [("tcp", 4443)]):
            self.assertTrue(sni443.plan(st)["ok"])

    def test_vless_without_a_port_is_on_443(self):
        """З-3: a record without ``port`` — the adapter's default 443 (Reality on 443), layout (b), not (d)."""
        st = node("b")
        del st["gateway"]["inbounds"]["vless"]["port"]
        self.assertEqual(vin.VlessInbound().port(st), 443)
        self.assertEqual(sni443.plan(st)["scheme"], "b")

    def test_no_nginx_is_installed_not_refused(self):
        """З-4: a node of Reality without nginx — nginx and the module are put by the switching on; only a build of
        nginx without ssl_preread is ``no_stream``."""
        p = sni443.plan(node("b"), stream={"ok": False, "module": None, "why": "no_nginx"})
        self.assertEqual((p["ok"], p["why"], p["install"]), (True, "", ["nginx", "libnginx-mod-stream"]))
        p = sni443.plan(node("b"), stream={"ok": False, "module": None, "why": "no_module"})
        self.assertEqual((p["ok"], p["install"]), (True, ["libnginx-mod-stream"]))
        p = sni443.plan(node("b"), stream={"ok": False, "module": None, "why": "no_stream"})
        self.assertEqual((p["ok"], p["why"]), (False, "no_stream"))

    def test_ensure_stream_puts_nginx_without_its_service(self):
        r = FakeRunner()
        have = {"nginx": False}
        dynamic = ("nginx version: nginx/1.22.1\nconfigure arguments: --with-stream=dynamic "
                   "--with-stream_ssl_preread_module\n")
        r.on(["/usr/sbin/nginx", "-V"], lambda a, i: (0, "", dynamic) if have["nginx"] else (127, "", "not found"))
        r.on(["systemctl", "disable", "nginx"], (0, "", ""))

        def apt(runner, pkgs, *a, **kw):
            if "nginx" in pkgs:
                have["nginx"] = True
            if sni443.PACKAGE in pkgs:
                self.write(sni443.MODULE_PATHS[0], "")
            return list(pkgs)
        with mock.patch("kaskad.gw.sys.apt_install", side_effect=apt) as m, mock.patch.object(util, "log_tr"), \
                mock.patch("kaskad.site.model.add_pkgs") as noted:
            info = sni443.ensure_stream(r)
        self.assertEqual(info, {"ok": True, "module": sni443.MODULE_PATHS[0], "why": ""})
        self.assertEqual([c.args[1] for c in m.call_args_list], [["nginx"], ["libnginx-mod-stream"]])
        noted.assert_called_once_with(["nginx"])                            # the removal of the site takes it away
        self.assertEqual(r.commands(["systemctl"]), [["systemctl", "disable", "nginx"]])
        self.assertEqual(r.unmatched, [])

    def test_what_the_full_removal_must_take(self):
        """З-5: the paths of this module for tt.py PURGE_DIRS and the bash fallback (dev-17tv, В4)."""
        self.assertEqual(set(sni443.PURGE_PATHS), {"/etc/kaskad/gw/sni", "/etc/kaskad/gw/sni443.json",
                                                   "/run/kaskad-sni", "/etc/tmpfiles.d/kaskad-sni.conf"})

    def test_trusttunnel_answering_for_the_domain_is_no_silent_drop(self):
        """З-6: TrustTunnel «на 443» whose main host is the domain itself — ``bad_name``, not a map without TT."""
        self.tt(FakeTT(host=DOMAIN))
        p = sni443.plan(node("a", tt=True))
        self.assertEqual((p["ok"], p["why"]), (False, "bad_name"))
        self.tt(FakeTT())
        self.assertTrue(sni443.plan(node("a", tt=True))["ok"])

    def test_verify_never_judges_a_rule_not_of_trusttunnel(self):
        """З-6: a rule of another module with another port in the live chain is not a problem of TrustTunnel."""
        self.tt()
        self.on()
        st = node("d", tt=True)
        with mock.patch.object(sni443, "uid", lambda: 992), mock.patch.object(ttnet, "_module", lambda n: (
                sni443 if n == "kaskad.gw.sni443" else None)):
            mine = ttnet.rules(st)["out"][0]
            other = "tcp dport 8080 accept"

            def live(port_tt, port_other):
                def rule(port):
                    return [{"match": {"op": "==", "left": {"payload": {"protocol": "tcp", "field": "dport"}},
                                       "right": port}}]
                return {"rules": {"gw_out": [rule(port_tt), rule(port_other)]}}
            drawn = [("gw_out", [mine, other])]
            self.assertEqual(ttnet.verify(st, live(24443, 9090), drawn), [])
            self.assertEqual(len(ttnet.verify(st, live(24444, 8080), drawn)), 1)


if __name__ == "__main__":
    unittest.main()
