"""Тест 0 SPEC-V6T (V0, Б-1, И-8, Р-13, Р-15): the IPv6 capture of OpenConnect and IKEv2, the text of PPP.

* ocserv.conf has ``ipv6-network``/``ipv6-subnet-prefix = 128`` and swanctl.conf ``::/0`` in ``local_ts`` and the
  pool kaskad-ikev2-v6 — with ``gateway.v6`` missing, off or on (V0 does not read it);
* the kernel without IPv6 or ``disable_ipv6=1`` on all/default — none of these lines, the issuance says «cap_off»;
* updown: the verbs of the IPv6 pair come before ``up-*)``/``down-*)`` and call nothing (Зм-12) — run with /bin/sh;
* PPP: the text «ppp» in the warnings of the status and the last note of the fields of the issuance (not a row of
  them: a row has «Копировать» and hides in the stream mode — REV-3316-V0 З-1), RU and EN; the window of the issuance
  (give.js) shows the notes of the fields under them, the stream mode too;
* the prefix out of machine-id is stable, the fallback without one, the id itself is never in a file;
* «old data → new» and the rollback: the files of 3.3.7.15 (``git show``, the code of that release run as it was) are
  the files of now without the capture — byte for byte; the update changes only the lines of V0 and reloads (ocserv
  SIGHUP, swanctl --load-all): no restart, no session cut; the old code on the new files — the same, backwards.
"""

import difflib
import ipaddress
import os
import shutil
import subprocess
import time
import types
import unittest
import unittest.mock

from kaskad import i18n, paths
from tests.fakes_gw import norm_ru_plain
from tests.gw.ppp_case import INBOUNDS, PppCase, ike_sa
from tests.gw.tunnel_case import GwCase, device, gw_state
from tests.helpers import RootCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REL_3_3_7_15 = "5b20118c"       # ocserv.py, ipsec.py, accel.py, ikev2.py there = the base 4e099baf of V0, byte for byte
MID = "0123456789abcdef0123456789abcdef"
FALLBACK = "fd6b:6173:6b61::/48"
OC_LINES = ["ipv6-network = fd6b:6173:6b61:b00::/64", "ipv6-subnet-prefix = 128"]
CAP_OFF_RU = "Собственный IPv6 устройства может идти мимо сервера: IPv6 на сервере выключен."
PPP_RU = "Собственный IPv6 устройства идёт мимо сервера — отключите IPv6 на устройстве или выберите WireGuard."
PPP_EN = "The device’s own IPv6 bypasses the server — turn IPv6 off on the device or use WireGuard."
V6 = (None, {"on": False}, {"on": True, "prefix": "fd00:1:2::/48"})      # gateway.v6: missing, off, on (V6T)


def put(rel, text):
    p = paths.P(rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


HOW = (("kernel", "kernel_off"), ("noproc", "kernel_off"), ("all", "sys_off"), ("default", "sys_off"))


def ipv6_on():
    """IPv6 there, as on a usual server: every flag 0, one interface with disable_ipv6=1 (not all/default)."""
    for top in ("/proc", "/sys"):
        shutil.rmtree(paths.P(top), ignore_errors=True)
    put("/sys/module/ipv6/parameters/disable", "0\n")
    for where, v in (("all", "0"), ("default", "0"), ("eth1", "1")):
        put("/proc/sys/net/ipv6/conf/%s/disable_ipv6" % where, v + "\n")


def no_ipv6(how):
    """The server without IPv6 (from ``ipv6_on``): ``kernel`` — ipv6.disable=1, ``noproc`` — /proc/sys/net without
    ipv6, ``all``/``default`` — disable_ipv6=1 there."""
    ipv6_on()
    if how == "kernel":
        put("/sys/module/ipv6/parameters/disable", "1\n")
    elif how == "noproc":
        shutil.rmtree(paths.P("/proc/sys/net/ipv6"))
        os.makedirs(paths.P("/proc/sys/net/ipv4"), exist_ok=True)
    else:
        put("/proc/sys/net/ipv6/conf/%s/disable_ipv6" % how, "1\n")


def old_module(name, ref=REL_3_3_7_15):
    """``lib/kaskad/gw/inbounds/<name>.py`` of the release ``ref`` run against the modules of today (as tests/gw/
    oldcode.py for gw/); None — no git, no repository or no such commit (a copy without history): skipped."""
    try:
        res = subprocess.run(["git", "-C", ROOT, "show", "%s:lib/kaskad/gw/inbounds/%s.py" % (ref, name)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0 or not res.stdout:
        return None
    mod = types.ModuleType("kaskad.gw.inbounds._old_%s_%s" % (name, ref))
    mod.__package__ = "kaskad.gw.inbounds"
    mod.__file__ = "<%s:%s.py>" % (ref, name)
    exec(compile(res.stdout, mod.__file__, "exec"), mod.__dict__)
    return mod


def changes(old, new):
    """(removed, added) lines of ``old`` -> ``new``."""
    d = list(difflib.ndiff(old.splitlines(), new.splitlines()))
    return [ln[2:] for ln in d if ln.startswith("- ")], [ln[2:] for ln in d if ln.startswith("+ ")]


# ── the prefix ────────────────────────────────────────────────────────────────

class PrefixTest(GwCase):
    def setUp(self):
        super().setUp()
        from kaskad.gw import v6cap
        self.v6 = v6cap

    def test_fallback_without_machine_id(self):
        self.assertEqual(self.v6.prefix(), FALLBACK)                       # no /etc/machine-id in the test root
        for bad in ("", "uninitialized\n", MID[:-1] + "\n", MID.upper() + "\n"):
            put("/etc/machine-id", bad)
            self.assertEqual(self.v6.prefix(), FALLBACK, bad)
        self.assertEqual(self.v6.oc_network(), "fd6b:6173:6b61:b00::/64")
        self.assertEqual(self.v6.ikev2_pool(), "fd6b:6173:6b61:800::1:0/112")

    def test_derived_stable_rfc4193_and_the_id_hidden(self):
        put("/etc/machine-id", MID + "\n")
        p = self.v6.prefix()
        self.assertEqual(p, self.v6.prefix())                                 # stable: nothing random, nothing written
        net = ipaddress.IPv6Network(p)
        self.assertEqual(net.prefixlen, 48)
        self.assertTrue(net.subnet_of(ipaddress.IPv6Network("fd00::/8")))     # RFC 4193, L = 1
        self.assertNotEqual(p, FALLBACK)
        for part in (MID, MID[:8], MID[:4]):
            self.assertNotIn(part, p.replace(":", ""))
        put("/etc/machine-id", "f" * 32 + "\n")
        self.assertNotEqual(self.v6.prefix(), p)                              # another server — another prefix
        put("/etc/machine-id", MID + "\n")
        oc, pool = ipaddress.IPv6Network(self.v6.oc_network()), ipaddress.IPv6Network(self.v6.ikev2_pool())
        self.assertTrue(oc.subnet_of(net) and pool.subnet_of(net))
        self.assertEqual((oc.prefixlen, pool.prefixlen), (64, 112))
        self.assertFalse(oc.overlaps(pool))

    def test_why_off(self):
        self.assertIsNone(self.v6.why_off())                                  # nothing read: the capture stays
        ipv6_on()
        self.assertIsNone(self.v6.why_off())                                  # eth1 alone off: not a reason
        self.assertEqual(self.v6.notes(), [])
        for how, why in HOW:
            no_ipv6(how)
            self.assertEqual(self.v6.why_off(), why, how)
            self.assertFalse(self.v6.on())
            self.assertEqual(self.v6.notes(), [CAP_OFF_RU])


class SameFileAsNetTest(unittest.TestCase):
    def test_kernel_flag_is_the_one_of_gw_net(self):
        """No ip6 table (gw/net.ipv6_off) and no capture — one and the same file."""
        from kaskad.gw import net, v6cap
        self.assertEqual(v6cap.IPV6_DISABLE, net.IPV6_DISABLE)


# ── OpenConnect ───────────────────────────────────────────────────────────────

OC = {"ocserv": {"enabled": True, "port": 4443}}


class OcCase(GwCase):
    def setUp(self):
        super().setUp()
        self.st = gw_state(OC, [device("d-mac", "Макбук", "macos", ["ocserv"], kind="laptop"),
                                device("d-lin", "Linux", "linux", ["ocserv"], kind="pc")])
        self.oc = self.adapter("ocserv")

    def conf(self):
        self.oc.prepare(self.st, self.sec, self.runner)
        return self.oc.render(self.st, self.sec)[self.oc.path("ocserv.conf")][0]

    def issue_notes(self, dev_id="d-mac"):
        self.oc.prepare(self.st, self.sec, self.runner)
        d = [x for x in self.st["gateway"]["devices"] if x["id"] == dev_id][0]
        return self.oc.issue(self.st, self.sec, d, None)["notes"]


class OcCaptureTest(OcCase):
    def test_lines_whatever_gateway_v6(self):
        for v6 in V6:
            if v6 is None:
                self.st["gateway"].pop("v6", None)
            else:
                self.st["gateway"]["v6"] = v6
            lines = self.conf().splitlines()
            for want in OC_LINES:
                self.assertIn(want, lines, v6)
            self.assertIn("route = default", lines)                       # -> ::/0 to the device as well
            self.assertIn("device = kgw-oc", lines)                       # gw_fwd6 drops kgw-oc* (OcFwd6Test)
            self.assertLess(lines.index(OC_LINES[0]), lines.index("route = default"))
            self.assertNotIn(CAP_OFF_RU, self.issue_notes())

    def test_no_ipv6_on_the_server_no_lines_and_the_text(self):
        for how, _ in HOW:
            no_ipv6(how)
            text = self.conf()
            self.assertNotIn("ipv6", text, how)
            self.assertIn(CAP_OFF_RU, self.issue_notes(), how)
            with i18n.use_lang("en"):
                self.assertIn("The device’s own IPv6 may bypass the server: IPv6 is disabled on the server.",
                              self.issue_notes())
        self.st["gateway"]["host"] = "vpn.example.org"
        from kaskad.site import model as smodel
        with unittest.mock.patch.object(smodel, "use_for", lambda st, kind: "vpn.example.org"):
            self.assertIn(CAP_OFF_RU, self.issue_notes())                   # the issuance with the domain too
        ipv6_on()
        with unittest.mock.patch.object(smodel, "use_for", lambda st, kind: "vpn.example.org"):
            self.assertNotIn(CAP_OFF_RU, self.issue_notes())
        self.assertIn(OC_LINES[0], self.conf())                              # back: the capture again

    def test_machine_id_is_not_in_the_files(self):
        put("/etc/machine-id", MID + "\n")
        self.oc.prepare(self.st, self.sec, self.runner)
        files = self.oc.render(self.st, self.sec)
        self.assertNotIn(FALLBACK.split("::")[0], files[self.oc.path("ocserv.conf")][0])     # the derived prefix
        for text, _ in files.values():
            self.assertNotIn(MID, text)


class OcUpdateTest(OcCase):
    """«old data → new» (3.3.7.15 → V0) and the rollback, on the code of the release itself."""

    def old(self):
        mod = old_module("ocserv")
        if mod is None:
            self.skipTest("no git history: %s is not here" % REL_3_3_7_15)
        self.gw.registry.register(type(self.oc))                    # the old module registered its class: ours back
        return mod.OcservInbound()

    def test_old_render_is_ours_without_the_capture(self):
        old = self.old()
        self.oc.prepare(self.st, self.sec, self.runner)
        files = self.oc.render(self.st, self.sec)
        before = old.render(self.st, self.sec)
        self.assertEqual(sorted(files), sorted(before))
        for p in files:
            if p == self.oc.path("ocserv.conf"):
                self.assertEqual(changes(before[p][0], files[p][0]), ([], OC_LINES))      # only V0 is added
            else:
                self.assertEqual(files[p], before[p], p)
        no_ipv6("all")
        self.assertEqual(self.oc.render(self.st, self.sec), before)       # no IPv6: what 3.3.7.15 wrote, byte for byte

    def ready_with(self, ad):
        self.oc.install(self.runner)
        ad.apply(self.st, self.sec, self.runner)
        self.node.sysd.calls[:] = []
        self.runner.calls[:] = []

    def check_reload(self, res):
        self.assertEqual(res["action"], "reloaded")                                # SIGHUP: the sessions stay
        self.assertEqual(res["changed"], ["ocserv.conf"])                          # only the config, not the users
        self.assertEqual(self.node.sysd.verbs("kaskad-gw-ocserv.service"), ["is-active", "is-enabled", "reload"])
        self.assertEqual(self.node.disconnects, [])

    def test_update_reloads_rollback_reloads(self):
        old = self.old()
        self.ready_with(old)                                                       # a node of 3.3.7.15
        self.assertNotIn("ipv6", self.read("/etc/kaskad/gw/ocserv/ocserv.conf"))
        self.check_reload(self.oc.apply(self.st, self.sec, self.runner))           # the update
        self.assertIn(OC_LINES[0], self.read("/etc/kaskad/gw/ocserv/ocserv.conf"))
        self.node.sysd.calls[:] = []
        self.assertEqual(self.oc.apply(self.st, self.sec, self.runner)["action"], "unchanged")   # nothing flaps
        self.node.sysd.calls[:] = []
        self.check_reload(old.apply(self.st, self.sec, self.runner))               # the rollback: the old code
        self.assertNotIn("ipv6", self.read("/etc/kaskad/gw/ocserv/ocserv.conf"))


class OcFwd6Test(RootCase):
    """И-8, the other half: what the capture sends into kgw-oc* the node drops (gw_fwd6), with the real adapter.
    IPv6 out of IPsec (IKEv2) — ``meta ipsec exists drop``, tests/test_r15_ip6_ipsec.py."""

    def test_rules6_drop_the_interfaces_of_ocserv(self):
        from kaskad.gw import net, registry
        from kaskad.gw.inbounds import ocserv
        registry.load()
        registry.reset()
        self.addCleanup(registry.reset)
        self.assertIsInstance(registry.get("ocserv"), ocserv.OcservInbound)
        self.assertIn('iifname "kgw-oc*" reject with icmpv6 type admin-prohibited', net.rules6(gw_state(OC, [])))


# ── IKEv2 (strongSwan) ────────────────────────────────────────────────────────

class IpsecCase(PppCase):
    def setUp(self):
        super().setUp()
        self.ips = self.gw.ipsec
        self.st = gw_state({"ikev2": dict(INBOUNDS["ikev2"])},
                           [device("d-iphone", "Айфон", "ios", ["ikev2"], login="ayfon-1a2b"),
                            device("d-win", "Ноутбук", "windows", ["ikev2"], login="noutbuk-3c4d", kind="laptop")])
        self.sec.update({"dev.d-iphone.password": "IphonePass2345", "dev.d-win.password": "WinPass6789xyz"})
        self.ikev2 = self.adapter("ikev2")

    def conf(self):
        self.ips.prepare(self.st, self.sec, self.runner)
        return self.ips.render(self.st, self.sec)[self.ips.conf_file()][0]

    def notes(self, dev_id="d-iphone"):
        self.ips.prepare(self.st, self.sec, self.runner)
        d = [x for x in self.st["gateway"]["devices"] if x["id"] == dev_id][0]
        res = self.ikev2.issue(self.st, self.sec, d, None)
        return [n for it in res["items"] for n in it["notes"]]


class IkeCaptureTest(IpsecCase):
    def test_selector_and_pool_whatever_gateway_v6(self):
        for v6 in V6:
            if v6 is None:
                self.st["gateway"].pop("v6", None)
            else:
                self.st["gateway"]["v6"] = v6
            text = self.conf()
            self.assertIn("                local_ts = 0.0.0.0/0, ::/0\n", text, v6)
            self.assertIn("        pools = kaskad-ikev2, kaskad-ikev2-v6\n", text)
            self.assertIn("    kaskad-ikev2-v6 {\n        addrs = fd6b:6173:6b61:800::1:0/112\n    }\n", text)
            self.assertNotIn(CAP_OFF_RU, self.notes())

    def test_l2tp_alone_is_not_touched(self):
        self.st = gw_state({"l2tp": dict(INBOUNDS["l2tp"])}, [])
        self.sec["l2tp.psk"] = "PskOfTheNode23456789abcd"
        text = self.ips.render(self.st, self.sec)[self.ips.conf_file()][0]
        self.assertNotIn("::", text)
        self.assertNotIn("kaskad-ikev2", text)

    def test_no_ipv6_on_the_server_no_lines_and_the_text(self):
        for how, _ in HOW:
            no_ipv6(how)
            text = self.conf()
            self.assertNotIn("::", text, how)
            self.assertNotIn("kaskad-ikev2-v6", text, how)
            self.assertIn("        pools = kaskad-ikev2\n", text)
            for dev_id in ("d-iphone", "d-win"):
                self.assertIn(CAP_OFF_RU, self.notes(dev_id), (how, dev_id))

    def test_sessions_take_the_ipv4_address(self):
        """A device with the capture holds two addresses; the session is the one of its IPv4 (hooks and
        collect.sessions pair them by it) whatever the order swanctl prints."""
        sa = ike_sa(3, "kaskad-ikev2", eap="ayfon-1a2b", vip="fd6b:6173:6b61:800::1:1").replace(
            "      fd6b:6173:6b61:800::1:1\n", "      fd6b:6173:6b61:800::1:1\n      10.77.8.10\n")
        self.node.sas = sa + ike_sa(5, "kaskad-ikev2", eap="noutbuk-3c4d", vip="fd6b:6173:6b61:800::1:2")
        got = dict((s["login"], s["ip"]) for s in self.ips.ikev2_sessions(self.runner))
        self.assertEqual(got, {"ayfon-1a2b": "10.77.8.10", "noutbuk-3c4d": None})


class UpdownTest(IpsecCase):
    VERBS6 = ("up-client-v6", "down-client-v6", "up-host-v6", "down-host-v6")

    def test_v6_branches_first_and_empty(self):
        text = self.ips.updown_text()
        lines = text.splitlines()
        body = lines[lines.index('case "$PLUTO_VERB" in') + 1:lines.index("esac")]
        self.assertEqual(body[:2], ["    up-client-v6|up-host-v6) exit 0 ;;",
                                    "    down-client-v6|down-host-v6) exit 0 ;;"])
        self.assertTrue(body[2].startswith("    up-*) ") and body[3].startswith("    down-*) "))
        self.assertEqual(len(body), 4)

    def run_updown(self, verb, peer="ayfon-1a2b"):
        env = {"PLUTO_CONNECTION": "kaskad-ikev2", "PLUTO_VERB": verb, "PLUTO_PEER_ID": peer,
               "PLUTO_PEER_SOURCEIP4_1": "10.77.8.10", "PLUTO_PEER_SOURCEIP6_1": "fd6b:6173:6b61:800::1:1",
               "PLUTO_PEER_SOURCEIP": "10.77.8.10"}
        res = subprocess.run(["/bin/sh", self.script], env=env, timeout=30,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertEqual(res.returncode, 0, verb)

    def calls_until(self, line, wait=10.0):
        """The lines of the log once ``line`` is there (polled, at most ``wait`` s)."""
        end = time.time() + wait
        while True:
            got = open(self.log).read().splitlines() if os.path.exists(self.log) else []
            if line in got or time.time() > end:
                return got
            time.sleep(0.05)

    @unittest.skipUnless(os.path.exists("/bin/sh"), "no /bin/sh")
    def test_run_the_script(self):
        """The real script under /bin/sh with a kaskadctl that writes down its arguments: the IPv6 pair calls
        nothing, the IPv4 one goes on as before (down — in the background; up runs through ``timeout`` of
        coreutils, not on every system that runs the tests — the order of the branches is the test above)."""
        self.log = os.path.join(self.root, "kaskadctl.log")
        put("/opt/kaskad/bin/kaskadctl", '#!/bin/sh\necho "$*" >> %s\n' % self.log)
        os.chmod(paths.kaskadctl(), 0o755)
        self.script = os.path.join(self.root, "updown.sh")
        with open(self.script, "w") as f:
            f.write(self.ips.updown_text())
        for verb in self.VERBS6:
            self.run_updown(verb)                             # exit 0 before anything is started
        last = "gw hook ikev2 down last-one 10.77.8.10"
        self.run_updown("down-client", peer="last-one")       # started after them: written after theirs would be
        self.assertEqual(self.calls_until(last), [last])


class IkeUpdateTest(IpsecCase):
    """«old data → new» and the rollback of strongSwan on the code of 3.3.7.15: --load-all, no restart, no SA cut."""

    def old(self):
        mod = old_module("ipsec")
        if mod is None:
            self.skipTest("no git history: %s is not here" % REL_3_3_7_15)
        return mod

    def test_old_render_is_ours_without_the_capture(self):
        old = self.old()
        self.ips.prepare(self.st, self.sec, self.runner)
        files, before = self.ips.render(self.st, self.sec), old.render(self.st, self.sec)
        self.assertEqual(sorted(files), sorted(before))
        conf, updown = self.ips.conf_file(), self.ips.opath("updown.sh")
        for p in files:
            if p == conf:
                want = before[p][0]
                for old_line, new_line in (
                        ("        pools = kaskad-ikev2\n", "        pools = kaskad-ikev2, kaskad-ikev2-v6\n"),
                        ("                local_ts = 0.0.0.0/0\n", "                local_ts = 0.0.0.0/0, ::/0\n"),
                        ("        dns = 10.77.0.1\n    }\n", "        dns = 10.77.0.1\n    }\n    kaskad-ikev2-v6 {\n"
                                                         "        addrs = fd6b:6173:6b61:800::1:0/112\n    }\n")):
                    self.assertEqual(want.count(old_line), 1, old_line)
                    want = want.replace(old_line, new_line)
                self.assertEqual(files[p], (want, before[p][1]))                  # these three places, nothing else
            elif p == updown:
                self.assertEqual(changes(before[p][0], files[p][0]), (
                    [], ["    up-client-v6|up-host-v6) exit 0 ;;", "    down-client-v6|down-host-v6) exit 0 ;;"]))
            else:
                self.assertEqual(files[p], before[p], p)
        no_ipv6("default")
        now = self.ips.render(self.st, self.sec)
        self.assertEqual(now[conf], before[conf])                       # no IPv6: the config of 3.3.7.15
        self.assertEqual(old.render(self.st, self.sec)[conf], before[conf])

    def check_loaded(self, res):
        self.assertEqual(res["action"], "loaded")
        self.assertEqual(res["cut"], [])
        self.assertEqual(self.swanctl(), [["--load-all", "--noprompt"]])
        self.assertNotIn("restart", self.node.sysd.verbs("kaskad-gw-ipsec.service"))
        self.assertEqual(self.node.ike_terminated, [])

    def swanctl(self):
        return [a[1:] for a, _ in self.runner.calls if os.path.basename(a[0]) == "swanctl"
                and a[1:2] != ["--list-sas"]]

    def forget(self):
        self.runner.calls[:] = []
        self.node.sysd.calls[:] = []

    def test_update_loads_rollback_loads(self):
        old = self.old()
        self.installed("ikev2")
        old.apply(self.st, self.sec, self.runner)                           # a node of 3.3.7.15
        self.node.sas = (ike_sa(3, "kaskad-ikev2", eap="ayfon-1a2b", vip="10.77.8.10") +
                         ike_sa(5, "kaskad-ikev2", eap="noutbuk-3c4d", vip="10.77.8.11"))
        self.forget()
        self.check_loaded(self.ikev2.apply(self.st, self.sec, self.runner))   # the update: the SAs run on
        self.assertIn("::/0", self.read("/etc/swanctl/conf.d/kaskad.conf"))
        self.assertIn("up-client-v6", self.read("/etc/kaskad/gw/ipsec/updown.sh"))
        self.forget()
        self.check_loaded(old.apply(self.st, self.sec, self.runner))          # the rollback, the old code
        self.assertNotIn("::", self.read("/etc/swanctl/conf.d/kaskad.conf"))
        self.assertNotIn("-v6", self.read("/etc/kaskad/gw/ipsec/updown.sh"))


# ── PPP: the text (Р-15) ─────────────────────────────────────────────────────

class PppTextTest(PppCase):
    def setUp(self):
        super().setUp()
        self.st = gw_state(INBOUNDS, [device("d-win", "Ноутбук", "windows", ["l2tp", "pptp", "sstp"],
                                             login="noutbuk-3c4d", kind="laptop"),
                                      device("d-mt", "MikroTik", "mikrotik", ["l2tp", "pptp", "sstp"],
                                             login="mikrotik-7b7b", kind="router")])
        self.sec["l2tp.psk"] = "PskOfTheNode23456789abcd"
        for d in self.st["gateway"]["devices"]:
            self.sec["dev.%s.password" % d["id"]] = "Pass%sX7" % d["login"].split("-")[0].capitalize()
        self.ad = dict((k, self.adapter(k)) for k in ("l2tp", "pptp", "sstp"))
        for k in ("l2tp", "sstp"):
            self.ad[k].prepare(self.st, self.sec, self.runner)

    def fields(self, kind, dev_id):
        d = [x for x in self.st["gateway"]["devices"] if x["id"] == dev_id][0]
        res = self.ad[kind].issue(self.st, self.sec, d, None)
        return [it for it in res["items"] if it["format"] == "fields"][0]

    def test_notes_not_fields_and_status_ru_en(self):
        """REV-3316-V0 З-1: the text is the last note of the fields, not a row — a row is a value: «Копировать», hidden
        in the stream mode."""
        for lang, text in (("ru", PPP_RU), ("en", PPP_EN)):
            with i18n.use_lang(lang):
                for kind in ("l2tp", "pptp", "sstp"):
                    for dev_id in ("d-win", "d-mt"):
                        rec, at = self.fields(kind, dev_id), (lang, kind, dev_id)
                        self.assertEqual((rec["notes"][-1], rec["notes"].count(text)), (text, 1), at)
                        self.assertEqual([r for r in rec["body"] if text in r or r[0] == "IPv6"], [], at)
                        self.assertEqual(rec["body"][0][0], "Сервер" if lang == "ru" else "Server")   # the order kept
                        self.assertEqual(rec["body"][-1][0] if kind != "sstp" else rec["body"][2][0],
                                         "Пароль" if lang == "ru" else "Password", at)
                    self.assertIn(text, self.ad[kind].status(self.runner)["warnings"], (lang, kind))
        with i18n.use_lang("ru"):
            w = self.ad["pptp"].status(self.runner)["warnings"]
            self.assertEqual(len(w), 2)
            self.assertIn("слабое шифрование", w[0])                         # the own warning of PPTP stays first
            self.assertEqual(w[1], PPP_RU)

    def test_l2tp_plain_keeps_the_ipv6_text(self):
        """L2TP «без IPsec»: its own warning first, the IPv6 one stays on the card (l2tp.py replaced the list)."""
        os.makedirs(os.path.dirname(self.gw.accel.cpath("accel.json")), exist_ok=True)
        with open(self.gw.accel.cpath("accel.json"), "w") as f:
            f.write('{"kinds": ["l2tp"], "l2tp_ipsec": false, "l2tp_plain": true}\n')
        with i18n.use_lang("ru"):
            w = self.ad["l2tp"].status(self.runner)["warnings"]
            self.assertEqual((len(w), w[-1]), (2, PPP_RU))
            self.assertEqual(w[0], i18n.tr("gw_in_l2tp.plain_warning"))

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_window_shows_the_note_also_in_the_stream_mode(self):
        """The window of the issuance (give.js, not a router): the notes of the fields are paragraphs under them
        (``.gs-fields__note``, REV-3316-V0-give З-c) — no «Копировать», not masked in the stream mode; the values of
        the fields stay masked."""
        import json
        from tests import test_332f_give as give
        with i18n.use_lang("ru"):
            for kind in ("l2tp", "pptp", "sstp"):
                d = [x for x in self.st["gateway"]["devices"] if x["id"] == "d-win"][0]
                r = give.issuance(kind, "windows", server=(kind,), device=(kind,))
                r["items"] = self.ad[kind].issue(self.st, self.sec, d, None)["items"]
                pw = [row[1] for it in r["items"] if it["format"] == "fields" for row in it["body"] if row[0] == "Пароль"][0]
                for stream in (False, True):
                    js = give.prelude() + r"""
if (%s) { window.KaskadStream = { on: true, t: (k) => k, track() {}, untrack() {}, link: (a) => a,
  secret: () => { const s = document.createElement("span"); s.className = "ks-sv"; return { el: s, eye: document.createElement("button") }; } }; }
const g = G.mount({ viewer: "admin", lang: "ru", selectors: true, onPlatform: () => {}, onProto: () => {} });
document.body.appendChild(g.el); g.set(%s);
const as = g.el.querySelectorAll(".gs-fields__note").map((n) => n.textContent);
console.log(JSON.stringify({ as: as, text: g.el.textContent, masked: g.el.querySelectorAll(".ks-sv").length,
  rows: g.el.querySelectorAll(".gs-field").length }));
""" % ("true" if stream else "false", json.dumps(r))
                    got, at = give.run_node(js), (kind, stream)
                    self.assertIn(PPP_RU, got["as"], at)
                    self.assertEqual(got["text"].count(PPP_RU), 1, at)
                    self.assertGreaterEqual(got["rows"], 3, at)
                    self.assertTrue(got["masked"] >= got["rows"] if stream else got["masked"] == 0, (at, got["masked"]))
                    self.assertEqual(pw in got["text"], not stream, at)              # the password: masked in the stream

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_notes_start_at_the_fields_and_stand_apart(self):
        """REV-3316-V0-give З-c: the notes of the fields of a device are ``.gs-fields__note`` — from the left edge of
        the fields (not the 40px of the caption of a step: x 788 against 748 at 1440, 56 against 16 at 390) and apart
        (the three of PPTP were one grey block at 390); a router keeps its step 2 as it was (``.gs-step__as`` under
        fields that stand 40px in as well). The geometry itself — stand/logs/pull-3316-give (Chrome, 390 and 1440)."""
        import json
        import re
        from tests import test_332f_give as give
        css = give.read("give.css")

        def decl(sel):
            m = re.search(r"(?m)^" + re.escape(sel) + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(m, sel)
            return dict((k.strip(), v.strip()) for k, v in (d.split(":", 1) for d in m.group(1).split(";") if ":" in d))
        margin = decl(".gs-fields__note")["margin"].split()
        self.assertIn({1: margin[0], 2: margin[-1], 3: margin[1], 4: margin[-1]}[len(margin)], ("0", "0px"))  # left
        self.assertGreaterEqual(int(margin[0].rstrip("px")), 6)
        self.assertGreaterEqual(int(decl(".gs-fields__note + .gs-fields__note")["margin-top"].rstrip("px")), 6)
        self.assertEqual(decl(".gs-step__as")["margin"], "2px 0 0 40px")          # the caption of a step, the router
        self.st["gateway"]["devices"].append(device("d-kn", "Keenetic", "keenetic", ["l2tp"], login="keenetic-9c9c",
                                                    kind="router"))
        self.sec["dev.d-kn.password"] = "PassKeeneticX7"
        self.ad["l2tp"].prepare(self.st, self.sec, self.runner)
        with i18n.use_lang("ru"):
            for kind, dev_id, plat in (("pptp", "d-win", "windows"), ("l2tp", "d-kn", "keenetic")):
                d = [x for x in self.st["gateway"]["devices"] if x["id"] == dev_id][0]
                r = give.issuance(kind, plat, server=(kind,), device=(kind,))
                r["items"] = self.ad[kind].issue(self.st, self.sec, d, None)["items"]
                notes = [n for it in r["items"] if it["format"] == "fields" for n in it["notes"]]
                js = give.prelude() + r"""
const g = G.mount({ viewer: "admin", lang: "ru", selectors: true, onPlatform: () => {}, onProto: () => {} });
document.body.appendChild(g.el); g.set(%s);
console.log(JSON.stringify({ own: g.el.querySelectorAll(".gs-fields__note").map((n) => n.textContent),
  step: g.el.querySelectorAll(".gs-step__as").map((n) => n.textContent) }));
""" % json.dumps(r)
                got, at = give.run_node(js), (kind, plat)
                self.assertIn(PPP_RU, notes, at)
                if plat == "windows":
                    self.assertEqual((got["own"], [n for n in got["step"] if n in notes]), (notes, []), at)
                    self.assertEqual(len(notes), 3, at)                      # weak cipher, own login, IPv6
                else:
                    self.assertEqual(got["own"], [], at)
                    self.assertIn(PPP_RU, got["step"], at)

    def test_ppp_keeps_ipv6_deny(self):
        files = self.gw.accel.render(self.st, self.sec)
        conf = [t for p, (t, _) in files.items() if p.endswith("accel-ppp.conf")][0]
        self.assertIn("ipv6=deny", conf.splitlines())
        self.assertNotIn("ipv6-pool", conf)


# ── gw_cap6: the IPv6 of the capture to the node itself (decision of the coordinator 03.11) ──────────

from tests.gwcase import GwCase as NetCase                    # noqa: E402 — the real core + the fake nft
from tests.fakes_gw import register_dummies                   # noqa: E402
from tests.fakes_nft import F443                               # noqa: E402

CAP6 = ['iifname "lo" return',
        'ip6 saddr != fd6b:6173:6b61::/48 return',
        "icmpv6 type { echo-request, echo-reply, packet-too-big, nd-router-solicit, nd-neighbor-solicit, "
        "nd-neighbor-advert } return",
        "drop"]                 # V1 (BACKLOG «V0 — придирки»): no DNS — the gateway's DNS is IPv4 only (Р-9)
CAP6_OC = ['iifname "lo" return', 'iifname != "kgw-oc*" ip6 saddr != fd6b:6173:6b61::/48 return'] + CAP6[2:]


class Cap6Test(NetCase):
    """Only ping, PMTU and NDP of the node by the IPv6 of the capture — for every device of OpenConnect and
    IKEv2 (a «block» route included: not wider than its IPv4); the chain only while one of them captures."""

    def with_kinds(self, **kinds):
        st = self.scenario(save=False, forwards=[F443])
        specs = {"ikev2": ("ikev2", {"ifaces": [], "dynamic": True}), "ocserv": ("ocserv", {"ifaces": ["kgw-oc*"]})}
        register_dummies(*[specs[k] for k in kinds])
        for k, on in kinds.items():
            st["gateway"]["inbounds"][k] = {"enabled": on}
        from kaskad import state
        state.save(st)
        return state.load()

    def chain(self):
        from kaskad.gw import net
        t = self.w.nft.table("kaskad6", "ip6")
        return None if t is None or net.CHAIN6_CAP not in t["chains"] else self.w.nft.rules(net.CHAIN6_CAP, "kaskad6",
                                                                                            "ip6")

    def test_rules_ikev2_ocserv_and_none(self):
        from kaskad.gw import net
        self.assertEqual(net.cap6_rules(self.with_kinds(ikev2=True)), CAP6)
        self.assertEqual(net.cap6_rules(self.with_kinds(ocserv=True)), CAP6_OC)
        self.assertEqual(net.cap6_rules(self.with_kinds(ocserv=True, ikev2=True)), CAP6_OC)
        self.assertEqual(net.cap6_rules(self.with_kinds(ocserv=False, ikev2=False)), [])      # switched off
        self.assertEqual(net.cap6_rules(self.scenario(save=False)), [])                      # WG and AWG only
        st = self.with_kinds(ocserv=True, ikev2=True)
        for how, _ in HOW:
            no_ipv6(how)
            self.assertEqual(net.cap6_rules(st), [], how)                                  # no capture — no chain
        ipv6_on()
        self.assertEqual(net.cap6_rules(st), CAP6_OC)

    def test_boot_file_and_live_table(self):
        from kaskad import nft
        from kaskad.gw import net
        st = self.with_kinds(ikev2=True)
        text = nft.render_full(st)
        self.assertIn("\tchain gw_cap6 {\n\t\ttype filter hook input priority -4; policy accept;\n\t\t"
                      + "\n\t\t".join(CAP6) + "\n\t}\n}", text)
        nft.apply(st, self.w.runner)
        self.assertEqual(self.chain(), CAP6)
        self.assertEqual(self.w.nft.table("kaskad6", "ip6")["chains"]["gw_cap6"]["hook"]["hook"], "input")
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])
        nft.apply(st, self.w.runner)                                         # an apply again: the same, no doubles
        self.assertEqual(self.chain(), CAP6)
        self.w.nft.drop_rule("gw_cap6", 3, "kaskad6", "ip6")                 # the drop lost
        probs = net.ip6_problems(st, self.w.runner)
        self.assertEqual(len(probs), 1)
        self.assertIn("gw_cap6", probs[0])
        net.apply_ip6(self.w.runner, st)                                      # the repair of the watchdog
        self.assertEqual((self.chain(), net.ip6_problems(st, self.w.runner)), (CAP6, []))
        from kaskad import nft as knft
        fake = CAP6[:3] + ['iifname "lo" return']                             # four rules, the last is not the drop
        self.assertTrue(self.w.runner.run([knft.NFT, "-f", knft.STDIN], input=net._table6_text(
            net.TABLE6_NAME, net.rules6(st), net.rules6_out(net.xray_uid()), net.pre6_rules(st), fake)).ok)
        self.assertEqual(len(net.ip6_problems(st, self.w.runner)), 1)
        net.apply_ip6(self.w.runner, st)
        self.assertEqual(self.chain(), CAP6)
        st["gateway"]["inbounds"]["ikev2"]["enabled"] = False
        nft.apply(st, self.w.runner)                                          # nobody captures: the chain goes
        self.assertIsNone(self.chain())
        self.assertNotIn("gw_cap6", nft.render_full(st))
        self.assertEqual(net.ip6_problems(st, self.w.runner), [])

    def test_probe_checks_the_construct(self):
        from kaskad.gw import net
        ok, err = net.probe(self.w.runner)
        self.assertTrue(ok, err)
        self.assertIn("icmpv6 type { echo-request", self.w.nft.checked[-1])

    def test_without_the_capture_the_table_of_3_3_7_15_byte_for_byte(self):
        """No OpenConnect, no IKEv2 (or no IPv6 on the server): the boot text and the live script of ip6 kaskad6 —
        those of the release 3.3.7.15 (net.py of 5b20118c run against the modules of today)."""
        from tests.gw import oldcode
        from kaskad.gw import net
        old = oldcode.load("net", REL_3_3_7_15)
        if old is None:
            self.skipTest("no git history: %s is not here" % REL_3_3_7_15)
        for st in (self.scenario(save=False), self.with_kinds(ocserv=False, ikev2=False)):
            self.assertEqual(norm_ru_plain(net._Section().full_extra(st)), old._Section().full_extra(st))
            self.assertEqual(norm_ru_plain(net._Section().update_lines(st, None)), old._Section().update_lines(st, None))
        st = self.with_kinds(ocserv=True, ikev2=True)
        no_ipv6("default")
        self.assertEqual(norm_ru_plain(net._Section().full_extra(st)), old._Section().full_extra(st))
        ipv6_on()
        new, was = norm_ru_plain(net._Section().full_extra(st)), old._Section().full_extra(st)
        self.assertEqual(new.replace("\tchain gw_cap6 {\n\t\ttype filter hook input priority -4; policy accept;\n\t\t"
                                     + "\n\t\t".join(CAP6_OC) + "\n\t}\n", ""), was)     # the chain is all that is new
