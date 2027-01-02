"""TrustTunnel inbound, step В1 (handoff/SPEC-TT-2026-11-02.md §4.2–§4.6, §8 «В1»): the server configs (golden: domain,
self-signed, HTTP/3 on and off, ``[::]`` / ``0.0.0.0``), hosts.toml (domain / ``<label>.<domain>`` / ``t<hex>.invalid``,
never ``allowed_sni``), one port number for tcp and udp (``ops._choose_ports``), ``ports`` without HTTP/3, the owners and
modes of the files, the batched restart (``--collect``, ``reset-failed``, «already exists» is no error), ``ExecCondition=+``,
``cert-sync`` only for the lineage of the node's domain, the watchdog catching a new pair, ``down``.

gw/ttbin.py is step Х2: while it is not in the tree, a stand-in by its contract (tt.py docstring) takes its place; once it
is, the real ``toml_str`` / ``version`` / ``binary_path`` are used and only ``ensure`` (the network) is faked.
Golden files: tests/fixtures/gw/tt/ (``KASKAD_GOLDEN_UPDATE=1`` rewrites them — review the diff)."""

import importlib
import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import sys
import types
import unittest
from unittest import mock

from kaskad import paths, util
from kaskad.gw import ops, registry
from kaskad.gw.inbounds import base
from kaskad.gw.inbounds import tt as ttm
from kaskad.gw.inbounds.base import InboundError
from tests.gw.tunnel_case import device, gw_state
from tests.gw.tunnel_fakes import Node
from tests.helpers import RootCase

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "fixtures", "gw", "tt")
SITE = os.path.join(HERE, "fixtures", "site")
DOMAIN = "vpn.example.com"
GID = 991
UID = 991
VER = "1.1.0"


def _toml_str(value):
    """The contract of ``ttbin.toml_str`` (SPEC-TT §3.3): a basic string, \\ " and control characters escaped."""
    out = ['"']
    for ch in str(value):
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif ord(ch) < 0x20 or ord(ch) == 0x7f:
            out.append("\\u%04x" % ord(ch))
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def toml_doc(text):
    """Our TOML files -> dict: ``[a.b]``, ``[[a]]`` and ``key = value``, the value a basic string (its escapes are those of
    JSON: ``"``, ``\\``, ``\\uXXXX``), an integer or true/false. Anything else fails — a value that leaks out of its string
    (a password with ``"`` and a new line) makes a line this reader refuses. Python 3.8 has no TOML reader of its own."""
    doc = {}
    cur = doc
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        if line.startswith("[[") and line.endswith("]]"):
            cur = {}
            doc.setdefault(line[2:-2], []).append(cur)
            continue
        if line.startswith("[") and line.endswith("]"):
            cur = doc
            for part in line[1:-1].split("."):
                cur = cur.setdefault(part, {})
            continue
        key, sep, value = line.partition(" = ")
        if not sep or not key.replace("_", "").isalnum() or key in cur:
            raise AssertionError("line %d is not ours: %r" % (n, line))
        cur[key] = json.loads(value)
    return doc


class FakeTtbin(object):
    """``ensure`` of gw/ttbin.py without the network; the rest by the contract (or the real module's)."""

    def __init__(self):
        self.ensured = []
        self.forced = []           # ``force`` of each ``ensure`` (П-1 REV-3317-TT-X2: install — True, apply — False)
        self.fail = None
        self.real = importlib.util.find_spec("kaskad.gw.ttbin") is not None and "kaskad.gw.ttbin" not in sys.modules
        self.saved = sys.modules.get("kaskad.gw.ttbin")
        if self.real:
            self.mod = importlib.import_module("kaskad.gw.ttbin")
            self._patch = mock.patch.object(self.mod, "ensure", self.ensure)
            self._patch.start()
        else:
            mod = types.ModuleType("kaskad.gw.ttbin")
            mod.__spec__ = importlib.machinery.ModuleSpec("kaskad.gw.ttbin", None)
            mod.version = lambda which: VER
            mod.binary_path = lambda which: paths.P("/usr/lib/kaskad/tt/%s/trusttunnel_endpoint" % VER)
            mod.toml_str = _toml_str
            mod.ensure = self.ensure
            sys.modules["kaskad.gw.ttbin"] = mod
            self.mod = mod

    def ensure(self, runner, which, force=False):
        self.ensured.append(which)
        self.forced.append(force)
        if self.fail:
            raise InboundError(self.fail)
        return self.mod.binary_path(which)

    def stop(self):
        if self.real:
            self._patch.stop()
        elif self.saved is None:
            sys.modules.pop("kaskad.gw.ttbin", None)
        else:
            sys.modules["kaskad.gw.ttbin"] = self.saved


class Users(object):
    """pwd/grp of the machine: kaskad-tt appears after ``useradd``."""

    def __init__(self):
        self.users = {}
        self.groups = {}           # a group without its user (left behind by hand)

    def pw(self, name):
        if name not in self.users:
            raise KeyError(name)
        return types.SimpleNamespace(pw_uid=self.users[name])

    def gr(self, name):
        if name not in self.users and name not in self.groups:
            raise KeyError(name)
        return types.SimpleNamespace(gr_gid=self.users.get(name, self.groups.get(name)))

    def useradd(self, argv, input):
        self.users[argv[-1]] = UID
        return 0, "", ""

    def userdel(self, argv, input):
        self.users.pop(argv[-1], None)
        return 0, "", ""


def ttdev(dev_id, name, login=None, access=("tt",)):
    return device(dev_id, name, "android", list(access), login=login)


class TtCase(RootCase):
    maxDiff = None

    def setUp(self):
        super().setUp()
        self.bin = FakeTtbin()
        self.addCleanup(self.bin.stop)
        self.node = Node(ufw=True)
        self.runner = self.node.runner
        self.users = Users()
        self.chowns = []
        self.queued = []           # restarts systemd-run took (a pending one refuses a second)
        self.hups = []
        for p in (mock.patch.object(ttm, "_getpwnam", self.users.pw), mock.patch.object(ttm, "_getgrnam", self.users.gr),
                  mock.patch.object(ttm, "_chown", lambda path, u, g: self.chowns.append((self.prod(path), u, g)))):
            p.start()
            self.addCleanup(p.stop)
        h = self.runner._handlers
        h.insert(0, (["useradd"], self.users.useradd))
        h.insert(0, (["userdel"], self.users.userdel))
        h.insert(0, (["systemd-run"], self._systemd_run))
        h.insert(0, (["systemctl", "reset-failed"], (1, "", "Failed to reset failed state: Unit not loaded.\n")))
        h.insert(0, (["systemctl", "stop", ttm.RESTART_UNIT + ".timer"], self._cancel))
        h.insert(0, (["systemctl", "kill", "-s", "HUP"], lambda a, i: (self.hups.append(a[-1]), (0, "", ""))[1]))
        h.insert(0, (["systemctl", "stop", "kaskad-gw-ttc@*.service"], (0, "", "")))
        h.insert(0, (["ufw"], self._ufw))
        self.runner.binaries.add("ufw")
        self.rules = {}            # «24443/tcp» -> comment: what ``ufw status`` lists
        self.ad = registry.get("tt")
        self.sec = {}
        self.st = gw_state({"tt": {"enabled": True, "port": 24443, "h3": True, "on443": False, "cert": "auto"}},
                           [ttdev("d-a", "Телефон"), ttdev("d-b", "Ноутбук"), ttdev("d-w", "Только WG", access=["wg"])])
        self.ipv6(True)

    # ── helpers ──
    def _systemd_run(self, argv, input):
        if self.queued:
            return 1, "", "Failed to start transient timer unit: Unit %s.timer already exists.\n" % ttm.RESTART_UNIT
        self.queued.append(argv)
        return 0, "Running timer as unit: %s.timer\n" % ttm.RESTART_UNIT, ""

    def _ufw(self, argv, input):
        args = argv[1:]
        if args == ["status"]:
            return 0, "Status: active\n\n" + "".join("%s ALLOW Anywhere # %s\n" % (r, c)
                                                      for r, c in sorted(self.rules.items())), ""
        self.node.ufw.append(" ".join(args))
        if args[:1] == ["allow"]:
            self.rules[args[1]] = " ".join(args[3:])
        elif args[:2] == ["delete", "allow"]:
            self.rules.pop(args[2], None)
        return 0, "Rule added\n", ""

    def _cancel(self, argv, input):
        self.queued[:] = []
        return 0, "", ""

    def prod(self, text):
        return text.replace(self.root, "")

    def golden(self, name, text):
        p = os.path.join(GOLDEN, name)
        text = self.prod(text)
        if os.environ.get("KASKAD_GOLDEN_UPDATE"):
            os.makedirs(GOLDEN, exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
            return
        with open(p, encoding="utf-8") as f:
            self.assertEqual(text, f.read(), "golden %s differs (KASKAD_GOLDEN_UPDATE=1 rewrites it)" % name)

    def ipv6(self, on):
        self.write("/proc/sys/net/ipv6/conf/all/disable_ipv6", "0\n" if on else "1\n", 0o644)

    def rec(self):
        return self.st["gateway"]["inbounds"]["tt"]

    def shared443(self, on=True):
        """The shared 443 (gw/sni443.py) on or off — the joint: «на 443» is in effect only with it on."""
        self.write(ttm.SNI443_FILE, json.dumps({"on": on}), 0o644)

    def site(self, pair="le"):
        """The node has the domain with a certificate of Let's Encrypt: the site's copy is ``pair``."""
        self.st["site"] = {"domain": DOMAIN, "mode": "domain", "cert": "letsencrypt"}
        self.put_site(pair)

    def put_site(self, pair):
        d = self.path("/etc/kaskad/site/tls/current")
        os.makedirs(d, exist_ok=True)
        shutil.copy(os.path.join(SITE, pair + ".pem"), os.path.join(d, "fullchain.pem"))
        shutil.copy(os.path.join(SITE, pair + ".key"), os.path.join(d, "privkey.pem"))

    def apply(self):
        return self.ad.apply(self.st, self.sec, self.runner)

    def read(self, prod_path):
        with open(self.path(prod_path), encoding="utf-8") as f:
            return f.read()

    def mode(self, prod_path):
        return stat.S_IMODE(os.stat(self.path(prod_path)).st_mode)

    def tearDown(self):
        self.assertEqual(self.runner.unmatched, [])
        super().tearDown()


class RegistrationTest(unittest.TestCase):
    def test_module_and_port_fields(self):
        from kaskad.gw import inbounds
        self.assertIn("tt", inbounds.MODULES)
        self.assertIn("tt", inbounds.LOADED)
        self.assertIsInstance(registry.get("tt"), ttm.TtInbound)
        self.assertEqual(base.PORT_FIELDS["tt"], (("port", "tcp"), ("port", "udp")))
        self.assertEqual(registry.get("tt").port_fields(), [("port", "tcp"), ("port", "udp")])
        self.assertEqual(registry.title("tt"), "TrustTunnel")

    def test_bridge_port_meets_no_other_port(self):
        from kaskad.gw import collect, dns, exits, net, xray
        own = {xray.DNS_PORT, xray.METRICS_PORT, xray.STATS_PORT, xray.POOL_SOCKS_PORT, xray.EGRESS_API_PORT,
               collect.EGRESS_API_PORT, net.TPROXY_PORT, dns.PORT, dns.PORT_DIRECT}
        self.assertNotIn(ttm.TT_BRIDGE_PORT, own)
        self.assertFalse(exits.VLESS_PORT_BASE <= ttm.TT_BRIDGE_PORT <= ops.EXIT_SERVICE_PORTS[1])   # exits, probes
        self.assertFalse(13100 <= ttm.TT_BRIDGE_PORT < 13100 + 8)          # TTC_PORT_BASE + MAX_TT_EXITS (§3.3)
        self.assertFalse(ops.RANDOM_PORTS[0] <= ttm.TT_BRIDGE_PORT < ops.RANDOM_PORTS[1])
        self.assertLess(ttm.TT_BRIDGE_PORT, 32768)                         # below the ephemeral ports of Linux


class PortsTest(TtCase):
    def test_ports_follow_http3(self):
        self.assertEqual(self.ad.listen_ports(self.st), [("tcp", 24443), ("udp", 24443)])
        self.rec()["h3"] = False
        self.assertEqual(self.ad.listen_ports(self.st), [("tcp", 24443)])
        self.assertEqual(self.ad.ports_view(self.st), [("tcp", "24443")])           # people see what is listened on
        self.assertEqual(self.ad.ports(self.st), [("tcp", 24443), ("udp", 24443)])  # the number is held (З-1)
        self.rec()["port"] = "x"
        self.assertEqual((self.ad.ports(self.st), self.ad.listen_ports(self.st)), ([], []))

    def test_udp_number_held_without_http3(self):
        """REV-3317-TT-V1 З-1: with HTTP/3 off nothing listens on P/udp, yet no other inbound may take it — switching
        HTTP/3 on later must not move the port (nor the link of HTTP/2). The world after the joint С-3 (``tt`` known)."""
        from kaskad import conflicts
        from kaskad.gw import mip, model
        self.rec()["h3"] = False
        st = self.st
        st["gateway"]["inbounds"]["hy2"] = {"enabled": True, "port": 30005}
        draws = iter([24443, 30002])
        with mock.patch.object(model, "INBOUND_KINDS", model.INBOUND_KINDS), \
                mock.patch("kaskad.conflicts.check", lambda *a, **k: []), \
                mock.patch.object(ops, "_listeners", lambda runner: []), \
                mock.patch.object(ops, "_rng", types.SimpleNamespace(randrange=lambda lo, hi: next(draws))):
            found = ops.port_conflicts(st, self.runner, "hy2", "udp", 24443)
            self.assertEqual([c["kind"] for c in found], ["gateway"])
            self.assertIn("TrustTunnel", found[0]["detail"])
            self.assertEqual(ops.free_port(st, self.runner, ["udp"], skip_kind="hy2"), 30002)   # 24443 never drawn
            self.assertIn(("udp", 24443), conflicts.gateway_ports(st))
            self.assertIn(("udp", 24443, 24443), mip.inbound_ports(st, env={}))
        self.apply()
        self.assertIn("allow 24443/tcp comment kaskad-gw tt", self.node.ufw)
        self.assertNotIn("allow 24443/udp comment kaskad-gw tt", self.node.ufw)                   # UFW: listened only

    def test_one_number_for_tcp_and_udp(self):
        st = gw_state({}, [])
        st["forwards"] = [{"proto": "udp", "port": 30001, "to": "10.0.0.2", "to_port": 30001}]
        draws = iter([30001, 30002, 30003])
        with mock.patch("kaskad.conflicts.check", lambda *a, **k: []), \
                mock.patch.object(ops, "_rng", types.SimpleNamespace(randrange=lambda lo, hi: next(draws))):
            fields, notes, moved = ops._choose_ports(st, self.ad, "tt", None, False, self.runner)
        self.assertEqual(fields, {"port": 30002})        # 30001 is busy on udp only: still another number for both
        self.assertEqual((notes, moved), ([], []))

    def test_no_port_no_server(self):
        self.rec().pop("port")                            # a hand edit: the server would listen on «:0»
        with self.assertRaises(InboundError):
            self.apply()
        self.assertFalse(os.path.exists(self.path("/opt/kaskad/gw/tt/vpn.toml")))

    def test_ufw_tcp_and_udp_only_with_http3(self):
        self.apply()
        self.assertIn("allow 24443/tcp comment kaskad-gw tt", self.node.ufw)
        self.assertIn("allow 24443/udp comment kaskad-gw tt", self.node.ufw)
        self.node.ufw[:] = []
        self.rec()["h3"] = False
        self.apply()
        self.assertEqual(self.node.ufw, ["delete allow 24443/udp"])


class LinkMarkTest(TtCase):
    """The joint С-5 (SPEC-TT §4.5, §4.8): a change of the main host, «на 443» or the certificate marks every device of
    TrustTunnel hard with the reason ``link`` — and only an issue clears it (no sessions per device, like SOCKS5)."""

    def marks(self):
        from kaskad.gw import reissue
        return reissue.load().get("tt", {})

    def test_the_first_apply_only_writes_then_a_change_marks_hard(self):
        from kaskad.gw import reissue
        self.apply()
        ident = self.ad.path(ttm.IDENTITY)
        self.assertEqual(stat.S_IMODE(os.stat(ident).st_mode), 0o600)
        self.assertEqual(self.marks(), {})                                  # the first apply: nothing was issued yet
        self.assertEqual(set(self.bin.forced), {False})                     # apply waits a failure out (П-1 REV-Х2)
        self.apply()
        self.assertEqual(self.marks(), {})                                  # nothing of the links changed
        self.site()
        self.apply()                                                        # the domain came: another host, certificate
        got = self.marks()
        self.assertEqual(sorted(got), ["d-a", "d-b"])                       # the devices of TrustTunnel only
        self.assertEqual([(m["what"], m["hard"]) for m in got.values()], [(["link"], True)] * 2)
        self.assertNotIn(self.sec.get(ttm.SELF_KEY, "\x00"), util.read_text(ident))
        # no session clears it (the reason is no port), an issue does
        self.assertEqual(reissue.seen([{"kind": "tt", "device": "d-a", "since": 2 ** 31, "last": 2 ** 31}]), [])
        self.assertFalse(reissue.fresh("tt", {"device": "d-a", "last": 2 ** 31}, 1, 2 ** 31))
        self.assertTrue(reissue.issued("tt", "d-a", st=self.st))
        self.assertEqual(sorted(self.marks()), ["d-b"])

    def test_on443_in_effect_marks_the_tick_alone_does_not(self):
        self.site()
        self.apply()
        self.rec()["on443"] = True
        self.apply()
        self.assertEqual(self.marks(), {})                                  # the tick without the shared 443
        self.shared443()
        self.apply()
        self.assertEqual(sorted(self.marks()), ["d-a", "d-b"])

    def test_an_old_version_drops_the_reason_it_does_not_know(self):
        """Rollback (SPEC-TT §7): a 3.3.7.16 reads reissue.json softly — ``link`` it does not know is dropped."""
        from kaskad.gw import reissue
        self.apply()
        self.site()
        self.apply()
        self.assertEqual(sorted(reissue.load()["tt"]), ["d-a", "d-b"])
        with mock.patch.object(reissue, "WHATS", ("port", "mtu", "s4", "net")):
            self.assertEqual(reissue.load().get("tt", {}), {})             # not a hard «MTU» of the lists either


class ConfigTest(TtCase):
    def test_self_signed_dual_stack_h3(self):
        self.apply()
        host = self.rec()["self_host"]
        self.assertRegex(host, r"^t[0-9a-f]{10}\.invalid$")
        self.assertEqual(self.rec()["cert_mode"], "self")
        self.assertRegex(self.rec()["sni_label"], r"^[a-z0-9]{8}$")
        self.assertEqual(self.rec()["ver"], VER)
        self.assertEqual(len(self.rec()["self_fp"]), 64)
        self.golden("vpn-h3-v6.toml", self.read("/opt/kaskad/gw/tt/vpn.toml"))
        self.golden("hosts-self.toml", self.read("/opt/kaskad/gw/tt/hosts.toml").replace(host, "t0123456789.invalid"))
        self.assertIn("DNS.1 = %s" % host, self.node.ssl.configs[0])           # the name is in the certificate
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), self.sec[ttm.SELF_CRT])
        cfg = toml_doc(self.read("/opt/kaskad/gw/tt/vpn.toml"))
        self.assertEqual(cfg["forward_protocol"]["socks5"], {"address": "127.0.0.1:13090", "extended_auth": False})
        self.assertIn("quic", cfg["listen_protocols"])
        self.assertEqual(cfg["listen_address"], "[::]:24443")
        self.assertEqual(cfg["credentials_file"], "/run/credentials/kaskad-gw-tt.service/credentials.toml")

    def test_no_h3_ipv4_only(self):
        self.rec()["h3"] = False
        self.ipv6(False)
        self.apply()
        self.golden("vpn-h2-v4.toml", self.read("/opt/kaskad/gw/tt/vpn.toml"))
        self.assertNotIn("quic", toml_doc(self.read("/opt/kaskad/gw/tt/vpn.toml"))["listen_protocols"])
        os.unlink(self.path("/proc/sys/net/ipv6/conf/all/disable_ipv6"))      # no IPv6 module at all
        self.assertEqual(self.ad.listen_address(self.st), "0.0.0.0:24443")

    def test_domain_and_on443(self):
        self.site()
        self.apply()
        self.assertEqual(self.rec()["cert_mode"], "domain")
        self.golden("hosts-domain.toml", self.read("/opt/kaskad/gw/tt/hosts.toml"))
        with open(os.path.join(SITE, "le.pem"), encoding="utf-8") as f:
            self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), f.read())
        self.rec()["on443"] = True
        self.rec()["sni_label"] = "abcd1234"
        self.apply()
        hosts = toml_doc(self.read("/opt/kaskad/gw/tt/hosts.toml"))
        self.assertEqual([h["hostname"] for h in hosts["main_hosts"]], [DOMAIN])   # the tick without the shared 443
        self.shared443()
        self.apply()
        hosts = toml_doc(self.read("/opt/kaskad/gw/tt/hosts.toml"))
        self.assertEqual([h["hostname"] for h in hosts["main_hosts"]], ["abcd1234.%s" % DOMAIN])   # never the domain
        for name in ("hosts-domain.toml", "hosts-self.toml"):
            with open(os.path.join(GOLDEN, name), encoding="utf-8") as f:
                self.assertNotIn("allowed_sni", f.read())
        self.rec()["cert"] = "self"                         # the person keeps the self-signed one
        self.apply()
        self.assertEqual(toml_doc(self.read("/opt/kaskad/gw/tt/hosts.toml"))["main_hosts"][0]["hostname"],
                         self.rec()["self_host"])

    def test_three_hosts_never_meet_the_sni_account_branch(self):
        """1.1.0 takes ``a.b`` for the account ``a`` of the main host ``b`` (tls_demultiplexer.rs:276–343): the tail
        after the first dot of each name of ours is never a main host."""
        self.site()
        self.shared443()
        self.rec().update(sni_label="abcd1234", self_host="t0123456789.invalid")
        names = [self.ad.hostname(self.st)]
        self.rec()["cert_mode"] = "domain"
        self.rec()["on443"] = True
        names.append(self.ad.hostname(self.st))
        self.rec()["cert_mode"] = "self"
        names.append(self.ad.hostname(self.st))
        self.assertEqual(names[1:], ["abcd1234." + DOMAIN, "t0123456789.invalid"])
        for n in names[1:]:
            self.assertNotEqual(n.split(".", 1)[1], n)
            self.assertNotIn(n.split(".", 1)[1], names[1:])

    def test_link_identity_follows_name_and_certificate(self):
        """What «Ждут новых настроек» compares for the reason ``link`` (the joint С-5): the main host and the certificate."""
        self.apply()
        first = self.ad.link_identity(self.st)
        self.assertEqual(first, {"hostname": self.rec()["self_host"], "on443": False, "cert": "self:" + self.rec()["self_fp"]})
        self.apply()
        self.assertEqual(self.ad.link_identity(self.st), first)          # an apply changes nothing of the links
        self.site()
        self.apply()
        self.assertEqual(self.ad.link_identity(self.st), {"hostname": DOMAIN, "on443": False, "cert": "domain"})
        self.rec()["on443"] = True
        self.assertEqual(self.ad.link_identity(self.st)["on443"], False)  # the tick alone: the links of before
        self.shared443()
        self.assertEqual(self.ad.link_identity(self.st)["hostname"], "%s.%s" % (self.rec()["sni_label"], DOMAIN))
        self.assert_no_secret(json.dumps(self.ad.link_identity(self.st)))

    def assert_no_secret(self, text):
        for v in self.sec.values():
            self.assertNotIn(v.strip().splitlines()[1] if "-----" in v else v, text)

    def test_toml_injection_stays_one_string(self):
        self.sec[ttm.password_key("d-a")] = 'x"\n[listener.tun]\nkey = "v'
        self.ad.prepare(self.st, self.sec, self.runner)
        text = self.ad.credentials_text(self.st, self.sec)
        doc = toml_doc(text)
        self.assertEqual(list(doc), ["client"])
        self.assertEqual([c["username"] for c in doc["client"]], ["dev-a", "dev-b"])
        self.assertEqual(doc["client"][0]["password"], 'x"\n[listener.tun]\nkey = "v')
        self.assertEqual(len(self.sec[ttm.password_key("d-b")]), 24)
        self.assertNotIn("dev-w", text)

    def test_duplicate_and_bad_logins_are_left_out(self):
        self.st["gateway"]["devices"] += [ttdev("d-c", "Двойник", login="dev-a"), ttdev("d-x", "Плохой", login="a b")]
        self.ad.prepare(self.st, self.sec, self.runner)
        doc = toml_doc(self.ad.credentials_text(self.st, self.sec))
        self.assertEqual([c["username"] for c in doc["client"]], ["dev-a", "dev-b"])
        self.assertNotIn(ttm.password_key("d-c"), self.sec)


class FilesTest(TtCase):
    def test_owners_and_modes(self):
        self.apply()
        self.assertEqual(self.users.users, {"kaskad-tt": UID})
        for p, m in (("/etc/kaskad/gw/tt", 0o700), ("/etc/kaskad/gw/tt/credentials.toml", 0o600),
                     ("/opt/kaskad/gw/tt", 0o750), ("/opt/kaskad/gw/tt/vpn.toml", 0o640),
                     ("/opt/kaskad/gw/tt/hosts.toml", 0o640), ("/opt/kaskad/gw/tt/tls", 0o750),
                     ("/opt/kaskad/gw/tt/tls/cert.pem", 0o640), ("/opt/kaskad/gw/tt/tls/key.pem", 0o640)):
            self.assertEqual(self.mode(p), m, p)
        owned = set(p for p, u, g in self.chowns if (u, g) == (0, GID))
        self.assertEqual(owned, {"/opt/kaskad/gw/tt", "/opt/kaskad/gw/tt/vpn.toml", "/opt/kaskad/gw/tt/hosts.toml",
                                 "/opt/kaskad/gw/tt/tls", "/opt/kaskad/gw/tt/tls/cert.pem", "/opt/kaskad/gw/tt/tls/key.pem"})
        self.assertFalse([c for c in self.chowns if c[0].startswith("/etc/")])     # credentials stay root's alone
        self.assertEqual(self.bin.ensured, ["endpoint"])

    def test_units_golden(self):
        self.apply()
        self.golden("kaskad-gw-tt.service", self.read("/etc/systemd/system/kaskad-gw-tt.service"))
        self.golden("kaskad-gw-tt-watch.service", self.read("/etc/systemd/system/kaskad-gw-tt-watch.service"))
        self.golden("kaskad-gw-tt-watch.timer", self.read("/etc/systemd/system/kaskad-gw-tt-watch.timer"))
        unit = self.prod(self.read("/etc/systemd/system/kaskad-gw-tt.service"))
        self.assertIn("ExecCondition=+/opt/kaskad/bin/kaskadctl gw tt-ok\n", unit)
        self.assertIn("CapabilityBoundingSet=\n", unit)
        self.assertNotIn("AmbientCapabilities", unit)
        self.assertIn("enable --no-reload --now", self.node.sysd.verbs(ttm.WATCH_TIMER))
        self.rec()["port"] = 853                             # a low port asks for the one capability
        self.apply()
        unit = self.read("/etc/systemd/system/kaskad-gw-tt.service")
        self.assertIn("AmbientCapabilities=CAP_NET_BIND_SERVICE\nCapabilityBoundingSet=CAP_NET_BIND_SERVICE\n", unit)

    def test_binary_refused_nothing_runs(self):
        self.bin.fail = "sha256 mismatch"
        with self.assertRaises(InboundError):
            self.apply()
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-tt.service")))
        self.assertFalse(self.node.sysd.u(ttm.UNIT)["active"])


class RestartTest(TtCase):
    def test_accounts_restart_once_in_30s(self):
        self.assertEqual(self.apply()["action"], "started")
        self.assertEqual(self.apply()["action"], "unchanged")
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.assertEqual(self.apply()["action"], "queued")
        self.assertEqual(self.queued, [["systemd-run", "--collect", "--on-active=30", "--unit", "kaskad-gw-tt-restart",
                                        "systemctl", "restart", "kaskad-gw-tt.service"]])
        resets = self.runner.commands(["systemctl", "reset-failed"])
        self.assertEqual(resets[-1], ["systemctl", "reset-failed", "kaskad-gw-tt-restart.timer",
                                      "kaskad-gw-tt-restart.service"])
        self.st["gateway"]["devices"].append(ttdev("d-e", "Приставка"))
        self.assertEqual(self.apply()["action"], "queued")       # «already exists»: the queued restart takes it
        self.assertEqual(len(self.queued), 1)
        self.assertEqual(len(self.runner.commands(["systemd-run"])), 2)
        self.assertNotIn("restart", self.node.sysd.verbs(ttm.UNIT))    # nothing restarted at once

    def test_other_errors_of_systemd_run_surface(self):
        self.apply()
        self.runner._handlers.insert(0, (["systemd-run"], (1, "", "Failed to connect to bus\n")))
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        with self.assertRaises(InboundError):
            self.apply()

    def test_port_restarts_now_and_stop_cancels_the_queue(self):
        self.apply()
        self.rec()["port"] = 24444
        self.assertEqual(self.apply()["action"], "restarted")
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.apply()
        self.assertEqual(len(self.queued), 1)
        self.rec()["enabled"] = False
        self.assertEqual(self.apply()["action"], "stopped")
        self.assertEqual(self.queued, [])                          # a queued restart would start it again
        self.assertIn("delete allow 24444/tcp", self.node.ufw)
        self.assertFalse(os.path.exists(self.path("/etc/systemd/system/kaskad-gw-tt-watch.timer")))


class CertTest(TtCase):
    def test_hook_only_with_the_domain(self):
        hook = "/etc/letsencrypt/renewal-hooks/deploy/50-kaskad-tt"
        self.apply()
        self.assertFalse(os.path.exists(self.path(hook)))
        self.site()
        self.apply()
        self.golden("50-kaskad-tt", self.read(hook))
        self.assertEqual(self.mode(hook), 0o755)
        self.rec()["cert"] = "self"
        self.apply()
        self.assertFalse(os.path.exists(self.path(hook)))

    def test_cert_sync_only_for_the_lineage_of_the_domain(self):
        self.site()
        self.apply()
        other = self.path("/etc/letsencrypt/live/other.example.com")
        ours = self.path("/etc/letsencrypt/live/" + DOMAIN)
        for d, pair in ((other, "other"), (ours, "le2")):
            os.makedirs(d)
            shutil.copy(os.path.join(SITE, pair + ".pem"), os.path.join(d, "fullchain.pem"))
            shutil.copy(os.path.join(SITE, pair + ".key"), os.path.join(d, "privkey.pem"))
        got = self.ad.cert_sync(self.runner, self.st, lineage=other)
        self.assertEqual(got["skipped"], "lineage")
        self.assertEqual(self.hups, [])
        got = self.ad.cert_sync(self.runner, self.st, lineage=ours)
        self.assertEqual(got, {"ok": True, "action": "reloaded"})          # before the site's own hook copies it
        self.assertEqual(self.hups, ["kaskad-gw-tt.service"])
        with open(os.path.join(SITE, "le2.pem"), encoding="utf-8") as f:
            self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), f.read())
        self.assertEqual(self.ad.cert_sync(self.runner, self.st, lineage=ours)["action"], "same")

    def test_a_pair_of_another_name_is_refused(self):
        self.site()
        self.apply()
        d = self.path("/etc/letsencrypt/live/" + DOMAIN)
        os.makedirs(d)
        shutil.copy(os.path.join(SITE, "other.pem"), os.path.join(d, "fullchain.pem"))
        shutil.copy(os.path.join(SITE, "other.key"), os.path.join(d, "privkey.pem"))
        got = self.ad.cert_sync(self.runner, self.st, lineage=d)
        self.assertEqual((got["ok"], got["action"]), (False, "kept"))       # П-3: the hook fails loudly, no «same»
        self.assertIn(DOMAIN, got["error"])
        with open(os.path.join(SITE, "le.pem"), encoding="utf-8") as f:
            self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), f.read())      # the copy as it was
        self.assertEqual(self.hups, [])

    def other_site(self):
        """The site's copy is a pair of ANOTHER name (a hand pair, a failed issue, the window of a change of the domain)."""
        self.st["site"] = {"domain": DOMAIN, "mode": "domain", "cert": "letsencrypt"}
        self.put_site("other")

    def test_self_stays_self_with_a_pair_of_another_name(self):
        """REV-3317-TT-V1 З-2, P1: the running self-signed inbound never moves to «domain» on a pair that does not fit —
        before, hosts.toml named the domain while the self-signed copy was served: neither the old links nor new ones."""
        self.apply()
        before = self.ad.link_identity(self.st)
        self.other_site()
        self.assertEqual(self.apply()["action"], "unchanged")
        self.assertEqual(self.rec()["cert_mode"], "self")
        self.assertEqual(toml_doc(self.read("/opt/kaskad/gw/tt/hosts.toml"))["main_hosts"][0]["hostname"],
                         self.rec()["self_host"])
        self.assertEqual(self.ad.link_identity(self.st), before)
        self.assertFalse(os.path.exists(self.path(ttm.HOOK)))
        self.put_site("le")                                  # the pair fits now: the next apply takes the domain
        self.apply()
        self.assertEqual(self.rec()["cert_mode"], "domain")
        with open(os.path.join(SITE, "le.pem"), encoding="utf-8") as f:
            self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), f.read())

    def test_first_start_with_a_pair_of_another_name_runs_self_signed(self):
        """З-2, P2: before, the first apply failed («выписан не на …») — TrustTunnel could not be switched on at all."""
        self.other_site()
        self.assertEqual(self.apply()["action"], "started")
        self.assertEqual(self.rec()["cert_mode"], "self")
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), self.sec[ttm.SELF_CRT])

    def test_a_running_domain_keeps_its_copy_and_says_it_once(self):
        """The site's pair stops fitting while TT runs on the domain: the copy (the domain's, its key) serves on, the
        links stay; the watchdog answers «kept» (ok False) and the journal gets ONE line for three rounds (W1, П-3)."""
        self.site()
        self.apply()
        first = self.ad.link_identity(self.st)
        self.put_site("other")
        self.assertEqual(self.apply()["action"], "unchanged")
        self.assertEqual((self.rec()["cert_mode"], self.ad.link_identity(self.st)), ("domain", first))
        lines = []
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            got = [ttm.watch(self.runner, self.st) for _ in range(3)]
        self.assertEqual([(g["ok"], g["action"]) for g in got], [(False, "kept")] * 3)
        self.assertEqual(lines, [])                          # the apply above wrote the line already: none again
        self.assertEqual(self.mode("/etc/kaskad/gw/tt/tls-kept"), 0o600)
        self.put_site("le2")                                 # a fitting pair again: copied, the note goes
        self.assertEqual(ttm.watch(self.runner, self.st), {"ok": True, "action": "reloaded"})
        self.assertFalse(os.path.exists(self.path("/etc/kaskad/gw/tt/tls-kept")))
        self.put_site("other")
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            for _ in range(3):
                ttm.watch(self.runner, self.st)
        self.assertEqual(len(lines), 1)

    def test_the_self_signed_copy_never_stands_for_the_domain(self):
        """«domain» recorded, the copy is still the self-signed one (the site's pair changed between the choice and the
        copy): the copy is not kept under the name of the domain — the apply fails, the next one chooses again."""
        self.apply()
        self.other_site()
        self.rec()["cert_mode"] = "domain"
        with self.assertRaises(InboundError):
            self.ad.sync_tls(self.st, self.sec)
        self.assertEqual(self.ad.cert_sync(self.runner, self.st)["action"], "none")
        self.apply()
        self.assertEqual(self.rec()["cert_mode"], "self")

    def test_watch_catches_a_new_pair(self):
        """``certonly --deploy-hook`` passes the hook directory by: the minute watchdog compares the copy."""
        self.site()
        self.apply()
        self.assertEqual(ttm.watch(self.runner, self.st)["action"], "same")
        self.put_site("le2")
        self.assertEqual(ttm.watch(self.runner, self.st), {"ok": True, "action": "reloaded"})
        self.assertEqual(self.hups, ["kaskad-gw-tt.service"])
        self.assertEqual(ttm.watch(self.runner, self.st)["action"], "same")
        self.put_site("le")
        self.assertEqual(self.apply()["action"], "reloaded")              # every apply too: SIGHUP, no restart
        self.assertNotIn("restart", self.node.sysd.verbs(ttm.UNIT))

    def test_self_signed_never_changes_by_itself(self):
        self.apply()
        crt, host, fp = self.sec[ttm.SELF_CRT], self.rec()["self_host"], self.rec()["self_fp"]
        self.apply()
        self.assertEqual((self.sec[ttm.SELF_CRT], self.rec()["self_host"], self.rec()["self_fp"]), (crt, host, fp))
        self.assertEqual(self.node.ssl.calls.count("req"), 1)
        self.rec().pop("self_host")                 # a hand edit lost the name, the certificate has no name of ours:
        self.ad.prepare(self.st, self.sec, self.runner)          # a new pair once (its name is in its SAN) …
        self.assertEqual(self.node.ssl.calls.count("req"), 2)
        self.assertRegex(self.rec()["self_host"], r"^t[0-9a-f]{10}\.invalid$")
        self.assertNotEqual(self.rec()["self_host"], host)
        self.ad.prepare(self.st, self.sec, self.runner)          # … and never again by itself
        self.assertEqual(self.node.ssl.calls.count("req"), 2)


class LifecycleTest(TtCase):
    """REV-3317-TT-V1 З-4: install, uninstall, requirements, status, the timer of the shared 443, the name of the
    self-signed one from its CN; П-2, П-4."""

    def units(self):
        return sorted(n for n in os.listdir(self.path("/etc/systemd/system")) if n.startswith("kaskad-gw-tt"))

    def test_install(self):
        self.ad.install(self.runner)
        self.assertEqual(self.users.users, {"kaskad-tt": UID})
        self.assertIn("--user-group", self.runner.commands(["useradd"])[0])
        self.assertEqual(self.bin.ensured, ["endpoint"])
        self.assertEqual(self.bin.forced, [True])          # an action of a person: no waiting out a failure of before
        self.assertEqual(self.units(), ["kaskad-gw-tt.service"])
        self.assertEqual((self.mode("/etc/kaskad/gw/tt"), self.mode("/opt/kaskad/gw/tt")), (0o700, 0o750))
        self.assertIn(("/opt/kaskad/gw/tt", 0, GID), self.chowns)

    def test_a_group_left_behind_is_taken(self):
        """П-4: ``useradd --user-group`` refuses a name whose group is still there — the group is taken as it is."""
        self.users.groups["kaskad-tt"] = GID
        self.ad.install(self.runner)
        argv = self.runner.commands(["useradd"])[0]
        self.assertEqual(argv[argv.index("-g") + 1], "kaskad-tt")
        self.assertNotIn("--user-group", argv)

    def test_uninstall(self):
        self.site()
        self.apply()
        self.ad.uninstall(self.runner)
        self.assertEqual(self.units(), [])
        self.assertFalse(os.path.exists(self.path(ttm.HOOK)))
        for d in ("/etc/kaskad/gw/tt", "/opt/kaskad/gw/tt"):
            self.assertFalse(os.path.exists(self.path(d)), d)
        self.assertEqual(self.node.ufw[-2:], ["delete allow 24443/tcp", "delete allow 24443/udp"])
        self.assertEqual(self.users.users, {"kaskad-tt": UID})             # the user and the binary — till the purge

    def test_the_timer_stays_for_the_shared_443(self):
        self.write("/etc/kaskad/gw/sni443.json", json.dumps({"on": True}))
        self.apply()
        self.rec()["enabled"] = False
        self.assertEqual(self.apply()["action"], "stopped")
        self.assertIn("kaskad-gw-tt-watch.timer", self.units())
        self.ad.uninstall(self.runner)
        self.assertEqual(self.units(), ["kaskad-gw-tt-watch.service", "kaskad-gw-tt-watch.timer"])
        self.write("/etc/kaskad/gw/sni443.json", json.dumps({"on": False}))
        ttm.sync_watch(self.runner, ttm.sni443_on())
        self.assertEqual(self.units(), [])

    def test_requirements(self):
        req = self.ad.requirements(self.runner)
        self.assertEqual((req["supported"], req["why"], req["needs"]), (True, "", ["kaskad-gw-xray.service"]))
        with mock.patch.object(ttm, "has_loader", lambda: False):
            req = self.ad.requirements(self.runner)
        self.assertFalse(req["supported"])
        self.assertIn("TrustTunnel", req["why"])

    def test_requirements_refuse_a_bridge_port_held_by_another(self):
        """REV-3317-TT-V2 З-1 (the joint С-4): 127.0.0.1:13090 held by another program — xray would not start at all;
        held by the gateway xray (an apply of before) — no refusal."""
        rows = []
        self.runner.binaries.add("ss")
        self.runner._handlers.insert(0, (["ss", "-Hltnup"], lambda a, i: (0, "".join(rows), "")))
        self.assertTrue(self.ad.requirements(self.runner)["supported"])
        rows.append('udp   UNCONN 0      0          127.0.0.1:13090     0.0.0.0:*    users:(("xray",pid=700,fd=9))\n')
        rows.append('tcp   LISTEN 0      4096       127.0.0.1:13090     0.0.0.0:*    users:(("xray",pid=700,fd=8))\n')
        self.assertTrue(self.ad.requirements(self.runner)["supported"])                 # the bridge itself
        rows[1] = 'tcp   LISTEN 0      128          0.0.0.0:13090     0.0.0.0:*    users:(("nc",pid=4242,fd=3))\n'
        req = self.ad.requirements(self.runner)
        self.assertFalse(req["supported"])
        self.assertIn("13090", req["why"])
        self.assertIn("nc", req["why"])

    def test_status(self):
        self.assertEqual(self.ad.status(self.runner),
                         {"kind": "tt", "installed": False, "running": False, "idle": False, "port": None,
                          "sessions": [], "units": ["kaskad-gw-tt.service"]})          # idle: R-tt-empty (test_tt_empty)
        self.apply()
        got = self.ad.status(self.runner)
        self.assertEqual((got["installed"], got["running"], got["port"]), (True, True, 24443))

    def test_self_host_comes_back_from_the_cn(self):
        """A hand edit lost ``self_host``; the certificate is ours (CN ``t<10 hex>.invalid``): the name comes back from
        it — no new pair, the links given out keep working."""
        with open(os.path.join(GOLDEN, "self-cn.crt"), encoding="utf-8") as f:
            crt = f.read()
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = crt, "key of the test"
        self.ad.prepare(self.st, self.sec, self.runner)
        self.assertEqual(self.rec()["self_host"], "t0123456789.invalid")
        self.assertEqual(self.rec()["self_fp"], ttm.fingerprint(crt))
        self.assertEqual(self.sec[ttm.SELF_CRT], crt)
        self.assertNotIn("req", self.node.ssl.calls)

    def test_a_new_version_restarts(self):
        self.apply()
        with mock.patch.object(self.bin.mod, "version", lambda w: "1.1.1"), \
                mock.patch.object(self.bin.mod, "binary_path",
                                  lambda w: paths.P("/usr/lib/kaskad/tt/1.1.1/trusttunnel_endpoint")):
            self.assertEqual(self.apply()["action"], "restarted")
        self.assertEqual(self.rec()["ver"], "1.1.1")
        self.assertIn("/usr/lib/kaskad/tt/1.1.1/trusttunnel_endpoint ", self.read("/etc/systemd/system/" + ttm.UNIT))

    def test_the_domain_gone_goes_back_to_self_signed(self):
        self.site()
        self.apply()
        os.unlink(self.path("/etc/kaskad/site/tls/current/fullchain.pem"))
        self.assertEqual(self.apply()["action"], "restarted")
        self.assertEqual(self.rec()["cert_mode"], "self")
        self.assertRegex(toml_doc(self.read("/opt/kaskad/gw/tt/hosts.toml"))["main_hosts"][0]["hostname"],
                         r"^t[0-9a-f]{10}\.invalid$")
        self.assertFalse(os.path.exists(self.path(ttm.HOOK)))
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), self.sec[ttm.SELF_CRT])

    def test_switching_off_drops_a_queued_restart_of_a_stopped_server(self):
        """П-2: the unit not running (crashed, stopped by hand), a restart queued: switching off takes the restart away
        — ``tt-ok`` does not ask whether the inbound is on, the server would start again in 30 s."""
        self.apply()
        self.st["gateway"]["devices"].append(ttdev("d-c", "Планшет"))
        self.apply()
        self.assertEqual(len(self.queued), 1)
        self.node.sysd.u(ttm.UNIT).update(active=False, enabled=False)
        self.rec()["enabled"] = False
        self.assertEqual(self.apply()["action"], "off")
        self.assertEqual(self.queued, [])


class DownTest(TtCase):
    def test_down_and_purge(self):
        self.site()
        self.apply()
        sysd = self.path("/etc/systemd/system")
        with open(os.path.join(sysd, ttm.TTC_TEMPLATE), "w") as f:
            f.write("[Unit]\n")
        os.makedirs(os.path.join(sysd, "multi-user.target.wants"))
        os.symlink("../" + ttm.TTC_TEMPLATE, os.path.join(sysd, "multi-user.target.wants", "kaskad-gw-ttc@e-1.service"))
        res = ttm.down(self.runner)
        self.assertTrue(res["ok"], res)
        sni = ["sni443"] if importlib.util.find_spec("kaskad.gw.sni443") else []       # step С1 adds its own step
        self.assertEqual(res["done"], sni + ["restart", "server", "sidecars", "watch", "ufw", "hook"])
        for p in ("kaskad-gw-tt.service", "kaskad-gw-tt-watch.timer", "kaskad-gw-tt-watch.service", ttm.TTC_TEMPLATE,
                  "multi-user.target.wants/kaskad-gw-ttc@e-1.service"):
            self.assertFalse(os.path.lexists(os.path.join(sysd, p)), p)
        self.assertFalse(os.path.exists(self.path(ttm.HOOK)))
        self.assertIn(["systemctl", "stop", "kaskad-gw-ttc@*.service"], self.runner.commands(["systemctl", "stop"]))
        self.assertIn("delete allow 24443/udp", self.node.ufw)
        self.assertTrue(os.path.isdir(self.path("/opt/kaskad/gw/tt")))            # files stay without purge
        self.write("/etc/kaskad/gw/sni443.json", json.dumps({"on": False}))
        os.makedirs(self.path("/usr/lib/kaskad/tt/1.1.0"))
        res = ttm.down(self.runner, purge=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.users.users, {})
        self.assertEqual(self.runner.commands(["userdel"]), [["userdel", "kaskad-tt"]])   # the others never existed
        for d in ttm.PURGE_DIRS + (ttm.SNI443_FILE,):
            self.assertFalse(os.path.exists(self.path(d)), d)

    def test_a_failing_step_of_another_module_never_stops_the_rest(self):
        """П-1: «Never raises» — an error of any kind in ``sni443.off`` (another step's module) is a warning."""
        self.apply()
        mod = types.ModuleType("kaskad.gw.sni443")
        mod.__spec__ = importlib.machinery.ModuleSpec("kaskad.gw.sni443", None)

        def off(runner):
            raise RuntimeError("boom")
        mod.off = off
        with mock.patch.dict(sys.modules, {"kaskad.gw.sni443": mod}):
            res = ttm.down(self.runner)
        self.assertFalse(res["ok"])
        self.assertEqual(len(res["warnings"]), 1)
        self.assertIn("sni443", res["warnings"][0])
        self.assertEqual(res["done"], ["restart", "server", "sidecars", "watch", "ufw", "hook"])


if __name__ == "__main__":
    unittest.main()
