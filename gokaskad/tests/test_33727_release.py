"""goKaskad K-3 3.3.7.27 — conditional WAN IPv6 unicast-NDP check and automatic keepalive workaround + foreign VLESS
exits on AAAA-only domains (fix-27-ipv6-ndp), new goAmnezia pro exit nodes defaulting to AmneziaWG 3.1 (fix-27-awg31),
and Linux kernels 6.8.0-151 / 7.0.0-44+ nftables set & boot module support (fix-27-k151). One version (3.3.7.27 newer
than 3.3.7.26 for the update), «Что нового» RU / *In English.* tied to the catalogs and the code, «Как откатить»
3.3.7.27 → 3.3.7.26 by commit 1f5bfd93 with the post-install cleanup step, and disk footprint verification since
3.3.7.26."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import types
import unittest
from unittest import mock

import kaskad
from kaskad import units
from kaskad.gw import cli_nodes, collect, edgenet, exits, mip, ndp, net, v6net, xray
from kaskad.gw import ops as gw_ops
from kaskad.gw import sys as gsys
from kaskad.gw.nodes import flow, manage
from tests import test_33715_release as r15            # the modules, not their classes: the loader runs them once
from tests.test_3371_release import entry, text

_flat, _bullets, _item = r15._flat, r15._bullets, r15._item
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV26 = "1f5bfd93c34b82d6da513d6eb6025b95ff7a0283"        # goKaskad K-3 3.3.7.26 as released to test
CLEANUP = (
    "nft 'flush chain ip kaskad gw_edge' 2>/dev/null; "
    "nft 'delete set ip kaskad gw_edge' 2>/dev/null; "
    "nft 'delete set ip kaskad gw_edge_ru' 2>/dev/null; "
    "nft 'flush chain ip6 kaskad6 gw_edge6; delete set ip6 kaskad6 gw_edge6' 2>/dev/null; "
    "nft 'flush chain ip6 kaskad6 gw_tun6; delete set ip6 kaskad6 gw_ru6' 2>/dev/null; "
    "kaskadctl gw apply >/dev/null 2>&1; kaskadctl rules load >/dev/null 2>&1; "
    "systemctl disable --now kaskad-gw-ndp.service 2>/dev/null; "
    "jq -r 'if (type == \"object\") and ((.ifaces | type) == \"object\") then .ifaces | to_entries[] "
    "| select(.key | test(\"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$\")) | (.key | gsub(\"\\\\.\"; \"/\")) as $i "
    "| .value | select(type == \"object\") | (\"ucast_solicit\", \"mcast_solicit\") as $l "
    "| .[\"ours_\" + $l] as $o | .[\"orig_\" + $l] as $w "
    "| select(($o | type) == \"string\" and ($w | type) == \"string\" and ($o | test(\"^[0-9]+$\")) "
    "and ($w | test(\"^[0-9]+$\")) and $o != $w) | [\"net.ipv6.neigh.\\($i).\\($l)\", $o, $w] | @tsv else empty end' "
    "/etc/kaskad/gw/ndp.json 2>/dev/null | while IFS=$'\\t' read -r k o w; do "
    "[ \"$(sysctl -n \"$k\" 2>/dev/null)\" = \"$o\" ] && sysctl -q -w \"$k=$w\" 2>/dev/null || true; done; "
    "rm -f /etc/systemd/system/kaskad-gw-ndp.service /etc/sysctl.d/90-kaskad-gw-ndp.conf "
    "/etc/kaskad/gw/ndp.json /run/kaskad/gw/ndp.json; systemctl daemon-reload"
)


def _git(*args):
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO, ".git")) and \
            not os.path.isfile(os.path.join(REPO, ".git")):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


class _FakeNdpRunner(object):
    """Minimal fake runner tracking systemd unit state and sysctl keys for ndp.reconcile tests."""

    def __init__(self):
        self.active = set()
        self.enabled = set()
        self.sysctl = {
            "net.ipv6.neigh.eth0.ucast_solicit": "3",
            "net.ipv6.neigh.eth0.mcast_solicit": "3",
        }

    def which(self, name):
        return "/sbin/" + name

    def run(self, argv, **_kw):
        cmd = list(argv)
        if cmd[:2] == ["sysctl", "-n"] and len(cmd) == 3:
            val = self.sysctl.get(cmd[2])
            if val is None:
                return types.SimpleNamespace(ok=False, rc=1, out="", err="missing")
            return types.SimpleNamespace(ok=True, rc=0, out=val + "\n", err="")
        if cmd[:2] == ["sysctl", "-w"] and len(cmd) == 3 and "=" in cmd[2]:
            k, v = cmd[2].split("=", 1)
            self.sysctl[k] = v
            return types.SimpleNamespace(ok=True, rc=0, out="%s = %s\n" % (k, v), err="")
        if cmd[0] == "systemctl":
            sub = [c for c in cmd[1:] if not c.startswith("-")]
            if not sub:
                return types.SimpleNamespace(ok=True, rc=0, out="", err="")
            act = sub[0]
            unit = sub[1] if len(sub) > 1 else ""
            if unit and not unit.endswith(".service") and "." not in unit:
                unit += ".service"
            if act == "is-active":
                on = unit in self.active
                return types.SimpleNamespace(ok=on, rc=0 if on else 3, out="active\n" if on else "inactive\n", err="")
            if act == "is-enabled":
                on = unit in self.enabled
                return types.SimpleNamespace(ok=on, rc=0 if on else 1, out="enabled\n" if on else "disabled\n", err="")
            if act == "enable":
                self.enabled.add(unit)
                if "--now" in cmd:
                    self.active.add(unit)
            elif act in ("start", "restart"):
                self.active.add(unit)
            elif act == "stop":
                self.active.discard(unit)
            elif act == "disable":
                self.enabled.discard(unit)
                if "--now" in cmd:
                    self.active.discard(unit)
            return types.SimpleNamespace(ok=True, rc=0, out="", err="")
        return types.SimpleNamespace(ok=True, rc=0, out="", err="")


class Release33727Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.27")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.27")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(
            self.readme,
            r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)",
        )
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.28 — "), self.readme.index("**3.3.7.27 — "))
        self.assertLess(self.readme.index("**3.3.7.27 — "), self.readme.index("*In English.* **3.3.7.27 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.27 — "), self.readme.index("**3.3.7.26 — "))
        self.assertEqual(self.readme.count("**3.3.7.27 — "), 2)                  # one entry: RU and its *In English.*
        for w in ("Черновик", "черновик", "Draft", "draft", "номер ставит координатор", "TODO", "XXX"):
            self.assertNotIn(w, self.e, w)                                        # the draft marks are gone

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.26", "3.3.7.27", 0), ("3.3.7.25", "3.3.7.27", 0), ("3.3.7.27", "3.3.7.26", 1),
                         ("3.3.7.27", "3.3.7.27", 1), ("3.3.7.9", "3.3.7.27", 0), ("3.3.7.27", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_four_items_both_languages(self):
        heads = {
            "ru": (
                "Проверка IPv6 NDP шлюза и автоматический обход фильтра хостера:",
                "Зарубежный выход VLESS на домене только с IPv6 (`AAAA`):",
                "Новая нода выхода с goAmnezia pro по умолчанию ставит AmneziaWG 3.1:",
                "Ядра Linux `6.8.0-151` и `7.0.0-44` и новее (наборы `nftables` и модули при загрузке):",
            ),
            "en": (
                "Conditional gateway IPv6 NDP check and automatic workaround:",
                "A foreign VLESS exit on an IPv6-only (`AAAA`) domain:",
                "A new exit node with goAmnezia pro defaults to AmneziaWG 3.1:",
                "Linux kernels `6.8.0-151` and `7.0.0-44`+ (`nftables` sets and boot modules):",
            ),
        }
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 4, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:80]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"\w\.ru\b", self.e))                         # neutral domains only
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:                                                       # nothing promised for a later release
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))

    # ── the items said as the panel, the catalogs and the code say them ────────

    def test_conditional_ipv6_ndp_workaround(self):
        """fix-27-ipv6-ndp: healthy unicast NDP and unreachable upstream keep kaskad-gw-ndp.service and sysctl off;
        only filtered unicast + working multicast enables them, and healthy unicast disables & restores sysctl."""
        self.assertEqual(ndp.UNIT, "kaskad-gw-ndp.service")
        self.assertEqual(ndp.SYSCTL_CONF, "/etc/sysctl.d/90-kaskad-gw-ndp.conf")
        self.assertEqual((ndp.RECHECK_EVERY, collect.NDP_CHECK_EVERY), (720, 720))
        self.assertEqual((ndp.KEEPALIVE_MIN_S, ndp.KEEPALIVE_MAX_S), (2.5, 3.8))

        wan = {"iface": "eth0", "ifindex": 2, "gw": "fe80::1", "global": "2001:db8:1::10",
               "ll": "fe80::2", "mac": b"\x52\x54\x00\x12\x34\x56", "mac_str": "52:54:00:12:34:56"}
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"KASKAD_ROOT": tmp}):
                runner = _FakeNdpRunner()
                logs = []
                # Healthy unicast -> stays off
                r_ok = ndp.reconcile(runner, probe_fn=lambda: {
                    "outcome": "ok", "reason": "unicast_ok", "wan": wan,
                    "probe_a_ok": True, "probe_b_ok": None, "checked_at": "2026-12-04T00:00:00Z",
                }, log=logs.append)
                self.assertIsNone(r_ok["changed"])
                self.assertFalse(gsys.unit_active(runner, ndp.UNIT))
                self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
                self.assertEqual(runner.sysctl["net.ipv6.neigh.eth0.ucast_solicit"], "3")

                # Upstream completely down -> stays off
                r_down = ndp.reconcile(runner, probe_fn=lambda: {
                    "outcome": "upstream_down", "reason": "upstream_no_reply", "wan": wan,
                    "probe_a_ok": False, "probe_b_ok": False, "checked_at": "2026-12-04T00:01:00Z",
                }, log=logs.append)
                self.assertIsNone(r_down["changed"])
                self.assertFalse(gsys.unit_active(runner, ndp.UNIT))

                # Unicast filtered while multicast works -> turns on workaround & writes sysctl conf
                r_brk = ndp.reconcile(runner, probe_fn=lambda: {
                    "outcome": "broken", "reason": "unicast_filtered", "wan": wan,
                    "probe_a_ok": False, "probe_b_ok": True, "checked_at": "2026-12-04T00:02:00Z",
                }, log=logs.append)
                self.assertEqual(r_brk["changed"], "enabled")
                self.assertTrue(gsys.unit_active(runner, ndp.UNIT))
                self.assertTrue(os.path.exists(ndp.sysctl_conf_path()))
                self.assertEqual(runner.sysctl["net.ipv6.neigh.eth0.ucast_solicit"], "0")

                # Unicast healthy again -> stops service, removes sysctl conf, restores ucast_solicit=3
                r_rec = ndp.reconcile(runner, probe_fn=lambda: {
                    "outcome": "ok", "reason": "unicast_ok", "wan": wan,
                    "probe_a_ok": True, "probe_b_ok": None, "checked_at": "2026-12-04T00:14:00Z",
                }, log=logs.append)
                self.assertEqual(r_rec["changed"], "disabled")
                self.assertFalse(gsys.unit_active(runner, ndp.UNIT))
                self.assertFalse(os.path.exists(ndp.sysctl_conf_path()))
                self.assertEqual(runner.sysctl["net.ipv6.neigh.eth0.ucast_solicit"], "3")

        for lang in ("ru", "en"):
            cat = r15._cat(lang, "gw_ndp")
            w = r15._js(lang)
            it = self.item(lang, "Проверка IPv6 NDP шлюза", "Conditional gateway IPv6 NDP check")
            ok_txt = cat["gw_ndp.status.ok"].replace("{iface} -> {gw}", "…")
            warn_txt = cat["gw_ndp.panel.warning"].replace("{iface} -> {gw}", "…")
            self.assertIn("«%s»" % ok_txt, it, lang)
            self.assertIn("«%s»" % cat["gw_ndp.log.disabled_ok"], it, lang)
            self.assertIn("«%s»" % warn_txt, it, lang)
            self.assertIn(w["nav.overview"][:4], it, lang)
            for token in ("`kaskad-gw-ndp.service`", "`/etc/sysctl.d/90-kaskad-gw-ndp.conf`",
                          "`fe80::`", "`kaskadctl gw status`", "`kaskadctl gw check`", "ucast_solicit=0", "12"):
                self.assertIn(token, it, (lang, token))
            self.assertIn({"ru": "2,5–3,8 с", "en": "2.5–3.8 s"}[lang], it, lang)

    def test_vless_aaaa_only_domain(self):
        """fix-27-ipv6-ndp: foreign xray exit on an AAAA-only domain uses ForceIPv6; dual-stack or A-only keeps ForceIPv4."""
        base_exit = {
            "id": "e-aaaa000001",
            "kind": "xray",
            "role": "abroad",
            "proto": "vless",
            "enabled": True,
            "outbound": {
                "tag": "exit-e-aaaa000001",
                "protocol": "vless",
                "settings": {"vnext": [{"address": "v6only.example.com", "port": 443, "users": [{"id": "u"}]}]},
                "streamSettings": {"network": "tcp", "sockopt": {"domainStrategy": "ForceIPv4"}},
            },
        }
        with mock.patch.object(exits, "_HOST_FAM", {}), mock.patch.object(
            exits, "_resolve_host",
            lambda h: [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::9", 0, 0, 0))]
            if h == "v6only.example.com"
            else [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.9", 0)),
                  (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::9", 0, 0, 0))],
        ):
            self.assertEqual(exits.server_family("v6only.example.com"), 6)
            self.assertEqual(exits.server_family("dual.example.com"), 4)
            ob6 = xray._outbound_for(base_exit, None)
            self.assertEqual(ob6["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv6")
            dns6 = xray.dns_config([base_exit])
            self.assertEqual(dns6["servers"][0]["queryStrategy"], "UseIPv6")
            dual_exit = dict(base_exit, outbound={
                "tag": "exit-e-aaaa000001",
                "protocol": "vless",
                "settings": {"vnext": [{"address": "dual.example.com", "port": 443, "users": [{"id": "u"}]}]},
                "streamSettings": {"network": "tcp", "sockopt": {"domainStrategy": "ForceIPv4"}},
            })
            ob4 = xray._outbound_for(dual_exit, None)
            self.assertEqual(ob4["streamSettings"]["sockopt"]["domainStrategy"], "ForceIPv4")

        for lang in ("ru", "en"):
            it = self.item(lang, "Зарубежный выход VLESS на домене", "A foreign VLESS exit on an IPv6-only")
            for token in ("`AAAA`", "`A`", "`ForceIPv6`", "`ForceIPv4`", "VLESS", "xray"):
                self.assertIn(token, it, (lang, token))

    def test_new_exit_node_defaults_to_awg31(self):
        """fix-27-awg31: new goAmnezia pro exit node installs awg3:3.1 by default; standing nodes and --ga-profile stay."""
        self.assertEqual(flow.DEFAULT_GA_PROFILE, ("awg3", "3.1"))
        self.assertEqual(flow.default_ga_profile(443),
                         {"profile": "awg3", "line": "3.1", "port": 443, "preset": "default"})
        self.assertEqual(cli_nodes._profile("awg2:2.0:443"),
                         {"profile": "awg2", "line": "2.0", "port": 443, "preset": "default"})
        standing = {"iid": "0123456789abcdef", "addr4": "192.0.2.10", "addr6": None,
                    "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}],
                    "exits": [{"kind": "awg", "name": "k-01234567-awg2-v4", "family": 4, "line": "2.0"}]}
        self.assertEqual(manage.default_profile(standing, "goamnezia"), "awg2")

        for lang in ("ru", "en"):
            cat = r15._cat(lang, "gw_nodes")
            self.assertIn("AmneziaWG 3.1", cat["gw_nodes.help.ga_profile"], lang)
            self.assertIn("awg3:3.1", cat["gw_nodes.help.ga_profile"], lang)
            self.assertIn("awg3:3.1:443", cat["gw_nodes.err.bad_profile"], lang)
            it = self.item(lang, "Новая нода выхода с goAmnezia pro", "A new exit node with goAmnezia pro")
            for token in ("goAmnezia pro", "AmneziaWG 3.1", "`awg3:3.1`", "2.0", "`awg2:2.0`",
                          "`kaskadctl gw exit-node add`", "`--ga-profile`"):
                self.assertIn(token, it, (lang, token))

    def test_kernel_151_nftables_and_boot_modules(self):
        """fix-27-k151: plain gw_ru & gw_ru6 with auto-merge, per-protocol mip inbound rules, non-interval edgenet sets
        with scalar port-range counter rules, and boot/gateway kernel module preloads."""
        self.assertEqual(net.RU_FORM, "plain")
        self.assertEqual(net.RU_SPECS["plain"], "type ipv4_addr; flags interval; auto-merge;")
        sets6 = dict((n, spec) for n, _, spec in v6net.SETS6)
        self.assertEqual(sets6["gw_ru6"], "type ipv6_addr; flags interval; auto-merge;")

        mp = {"in": {"addrs": ["192.0.2.10"], "ports": [("tcp", 443, 443), ("udp", 443, 443), ("udp", 20000, 20099)]}}
        in_rs = mip.in_rules(mp)
        self.assertEqual(len(in_rs), 2)
        self.assertTrue(any("tcp dport { 443 }" in r for r in in_rs), in_rs)
        self.assertTrue(any("udp dport { 443, 20000-20099 }" in r for r in in_rs), in_rs)
        self.assertTrue(all("meta l4proto . th dport" not in r for r in in_rs), in_rs)

        for f in (4, 6):
            self.assertNotIn("interval", edgenet.SPECS[f])
        edge_rs = [txt for txt, _ in edgenet.rules(4, ru=True, form="plain",
                                                   ranges=[("192.0.2.10", "udp", 20000, 20099)])]
        self.assertTrue(any("udp dport 20000-20099 counter" in r for r in edge_rs), edge_rs)

        self.assertEqual(
            units.BOOT_MODULES,
            ("nft_fib_ipv4", "nft_fib_ipv6", "nft_fib_inet", "nft_tproxy", "nf_tproxy_ipv4", "nf_tproxy_ipv6"),
        )
        ut = units.unit_texts(types.SimpleNamespace(which=lambda n: "/sbin/" + n))[units.NET_UNIT]
        self.assertIn("ExecStartPre=-/sbin/modprobe -a -q " + " ".join(units.BOOT_MODULES), ut)
        for mod in ("nft_fib_ipv4", "nft_fib_ipv6", "nft_fib_inet", "nft_tproxy", "nf_tproxy_ipv4"):
            self.assertIn(mod, gw_ops.GW_MODULES, mod)

        for lang in ("ru", "en"):
            it = self.item(lang, "Ядра Linux `6.8.0-151`", "Linux kernels `6.8.0-151`")
            for token in ("`6.8.0-151`", "`7.0.0-44`", "`Operation not supported`", "`EOPNOTSUPP`", "`concat`",
                          "`flags interval`", "`nft_set_pipapo`", "`gw_ru`", "`gw_ru6`", "`auto-merge`",
                          "`gw_pre`", "`gw_pre6`", "`tcp`", "`udp`", "`gw_edge`", "`gw_edge6`",
                          "`kaskad-net.service`") + tuple("`%s`" % m for m in units.BOOT_MODULES):
                self.assertIn(token, it, (lang, token))

    # ── «Как откатить» 3.3.7.27 → 3.3.7.26 ─────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        # 3.3.7.28 on top (tests/test_33728_release.py): 3.3.7.28 -> 3.3.7.27 first, then this one
        self.assertLess(ru.index("**Откат с 3.3.7.28 на 3.3.7.27**"), ru.index("**Откат с 3.3.7.27 на 3.3.7.26**"))
        self.assertLess(ru.index("**Откат с 3.3.7.27 на 3.3.7.26**"), ru.index("**Откат с 3.3.7.26 на 3.3.7.25**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.28 to 3.3.7.27**"),
                        en.index("**Rolling back from 3.3.7.27 to 3.3.7.26**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.27 to 3.3.7.26**"),
                        en.index("**Rolling back from 3.3.7.26 to 3.3.7.25**"))

        ver26 = _git("show", REV26 + ":lib/kaskad/__init__.py")
        if ver26 is not None:
            self.assertIn('__version__ = "3.3.7.26"', ver26)

        for lang, raw, a, b, words in (
            ("ru", ru, "**Откат с 3.3.7.27", "**Откат с 3.3.7.26",
             ("`6.8.0-151`", "`7.0.0-44`", "откатываться на 3.3.7.26 нельзя", "данные и настройки те же",
              "AmneziaWG 3.1", "`ForceIPv4`", "`kaskadctl gw apply`", "`kaskad-gw-ndp.service`")),
            ("en", en, "**Rolling back from 3.3.7.27", "**Rolling back from 3.3.7.26",
             ("`6.8.0-151`", "`7.0.0-44`", "do not roll back to 3.3.7.26",
              "the data and the settings are the same", "AmneziaWG 3.1", "`ForceIPv4`",
              "`kaskadctl gw apply`", "`kaskad-gw-ndp.service`")),
        ):
            sec = raw[raw.index(a):raw.index(b)]
            p = _flat(sec)
            self.assertIn("kaskad-pro/%s/install.sh" % REV26, p, lang)
            self.assertIn("--proto-redir =https", p, lang)
            self.assertIn("3.3.7.27", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
            blocks = re.findall(r"```bash (.*?) ```", p)
            self.assertEqual(len(blocks), 2, lang)
            self.assertIn(REV26, blocks[0], lang)                                         # 1: install 3.3.7.26
            self.assertEqual(blocks[1], CLEANUP, lang)                                    # 2: post-install cleanup
            for raw_blk in re.findall(r"```bash\n(.*?)\n```", sec, re.S):
                rc = subprocess.run(["bash", "-n"], input=raw_blk, text=True, capture_output=True)
                self.assertEqual(rc.returncode, 0, (lang, rc.stderr))
            rc_flat = subprocess.run(["bash", "-n"], input=blocks[1], text=True, capture_output=True)
            self.assertEqual(rc_flat.returncode, 0, (lang, rc_flat.stderr))
            for w in words:
                self.assertIn(w, p, (lang, w))
        for tok in ("delete set ip kaskad gw_edge'", "delete set ip kaskad gw_edge_ru'",
                    "delete set ip6 kaskad6 gw_edge6'", "delete set ip6 kaskad6 gw_ru6'",
                    "kaskadctl gw apply", "kaskadctl rules load",
                    "kaskad-gw-ndp.service", "/etc/sysctl.d/90-kaskad-gw-ndp.conf",
                    "/etc/kaskad/gw/ndp.json", "/run/kaskad/gw/ndp.json",
                    "orig_", "ours_", "ucast_solicit", "mcast_solicit"):
            self.assertIn(tok, CLEANUP, tok)
        self.assertNotIn("nft flush chain", CLEANUP)
        self.assertNotIn("sysctl -w", CLEANUP)
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en[en.index("**Rolling back from 3.3.7.27"):en.index("**Rolling back from 3.3.7.26")]))

    def test_rollback_cleanup_deletes_edge_sets_and_restores_orig_sysctls(self):
        """REV-27-release #1 & #4: executing CLEANUP deletes non-interval gw_edge/gw_edge_ru/gw_edge6 + plain gw_ru6
        sets before gw apply, and restores recorded orig_* sysctls from ndp.json only when live value == ours_*."""
        if not shutil.which("jq"):
            self.skipTest("no jq")
        with tempfile.TemporaryDirectory() as tmp:
            for rel in ("etc/systemd/system", "etc/sysctl.d", "etc/kaskad/gw", "run/kaskad/gw", "bin"):
                os.makedirs(os.path.join(tmp, rel), exist_ok=True)
            for rel in ("etc/systemd/system/kaskad-gw-ndp.service", "etc/sysctl.d/90-kaskad-gw-ndp.conf",
                        "run/kaskad/gw/ndp.json"):
                with open(os.path.join(tmp, rel), "w", encoding="utf-8") as f:
                    f.write("x\n")
            with open(os.path.join(tmp, "etc/kaskad/gw/ndp.json"), "w", encoding="utf-8") as f:
                json.dump({
                    "v": 1,
                    "ifaces": {
                        "eth0": {
                            "orig_ucast_solicit": "5", "ours_ucast_solicit": "0",
                            "orig_mcast_solicit": None, "ours_mcast_solicit": None,
                        },
                        "eth0.10": {
                            "orig_ucast_solicit": "3", "ours_ucast_solicit": "0",
                            "orig_mcast_solicit": "1", "ours_mcast_solicit": "3",
                        },
                        "eth1": {
                            "orig_ucast_solicit": "3", "ours_ucast_solicit": "0",
                            "orig_mcast_solicit": None, "ours_mcast_solicit": None,
                        },
                    },
                }, f)
            calls_log = os.path.join(tmp, "calls.log")
            for cmd in ("nft", "kaskadctl", "systemctl"):
                p = os.path.join(tmp, "bin", cmd)
                with open(p, "w", encoding="utf-8") as f:
                    f.write("#!/usr/bin/env bash\nprintf '%s:%s\\n' '" + cmd + "' \"$*\" >> '" + calls_log + "'\n")
                os.chmod(p, 0o755)
            sys_p = os.path.join(tmp, "bin", "sysctl")
            with open(sys_p, "w", encoding="utf-8") as f:
                f.write(
                    "#!/usr/bin/env bash\n"
                    "if [ \"$1\" = -n ]; then\n"
                    "  case \"$2\" in\n"
                    "    net.ipv6.neigh.eth0.ucast_solicit) echo 0 ;;\n"
                    "    net.ipv6.neigh.eth0.mcast_solicit) echo 5 ;;\n"
                    "    net.ipv6.neigh.eth0/10.ucast_solicit) echo 0 ;;\n"
                    "    net.ipv6.neigh.eth0/10.mcast_solicit) echo 3 ;;\n"
                    "    net.ipv6.neigh.eth1.ucast_solicit) echo 9 ;;\n"
                    "  esac\n"
                    "else\n"
                    "  printf 'sysctl:%s\\n' \"$*\" >> '" + calls_log + "'\n"
                    "fi\n"
                )
            os.chmod(sys_p, 0o755)
            script = (CLEANUP
                      .replace("/etc/", tmp + "/etc/")
                      .replace("/run/", tmp + "/run/"))
            env = dict(os.environ, PATH=os.path.join(tmp, "bin") + ":" + os.environ["PATH"])
            r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open(calls_log, encoding="utf-8") as f:
                calls = f.read().splitlines()
            # 1. All 4 sets deleted before kaskadctl gw apply
            apply_idx = calls.index("kaskadctl:gw apply")
            for nft_call in (
                "nft:flush chain ip kaskad gw_edge",
                "nft:delete set ip kaskad gw_edge",
                "nft:delete set ip kaskad gw_edge_ru",
                "nft:flush chain ip6 kaskad6 gw_edge6; delete set ip6 kaskad6 gw_edge6",
                "nft:flush chain ip6 kaskad6 gw_tun6; delete set ip6 kaskad6 gw_ru6",
            ):
                self.assertIn(nft_call, calls)
                self.assertLess(calls.index(nft_call), apply_idx, nft_call)
            # 2. Restores recorded orig_* only when live == ours_* (eth0 mcast_solicit=5 & eth1=9 untouched)
            sys_writes = [c for c in calls if c.startswith("sysctl:")]
            self.assertEqual(sys_writes, [
                "sysctl:-q -w net.ipv6.neigh.eth0.ucast_solicit=5",
                "sysctl:-q -w net.ipv6.neigh.eth0/10.ucast_solicit=3",
                "sysctl:-q -w net.ipv6.neigh.eth0/10.mcast_solicit=1",
            ])
            for rel in ("etc/systemd/system/kaskad-gw-ndp.service", "etc/sysctl.d/90-kaskad-gw-ndp.conf",
                        "etc/kaskad/gw/ndp.json", "run/kaskad/gw/ndp.json"):
                self.assertFalse(os.path.exists(os.path.join(tmp, rel)), rel)

    # ── disk footprint since 3.3.7.26 ──────────────────────────────────────────

    def test_disk_footprint_since_33726(self):
        """Every new on-disk path/unit/set/write added since 3.3.7.26 comes strictly from gw/ndp.py or the plain
        gw_ru6 element lines in gw/v6net.py and rules/apply.py; zero new string keys in the state stores."""
        if kaskad.__version__ != "3.3.7.27":
            self.skipTest("a later release: its own test reads its diff")
        diff = _git("diff", REV26, "--", "lib/kaskad")
        if diff is None:
            self.skipTest("no git or no commit %s" % REV26[:8])
        new = re.compile(r"CREATE TABLE|ALTER TABLE|\b(add|create) (table|chain|set|map|counter|element)\b"
                         r"|^\s*[A-Z][A-Z0-9_]*\s*=\s*\"(gw_|kaskad-|/run/|/etc/|/var/)"
                         r"|\"[\w./-]+\.(json|db|nft|conf|service|timer|socket|pid)\"|atomic_write\(|write_text\("
                         r"|open\([^)]*['\"]w")
        hits = []
        cur_file = None
        for raw in diff.splitlines():
            if raw.startswith("+++ b/"):
                cur_file = raw[6:]
            elif raw.startswith("+") and not raw.startswith("+++"):
                ln = raw[1:].strip()
                if new.search(ln):
                    hits.append((cur_file, ln))
        self.assertEqual(hits, [
            ("lib/kaskad/gw/ndp.py", 'UNIT = "kaskad-gw-ndp.service"'),
            ("lib/kaskad/gw/ndp.py", 'SYSCTL_CONF = "/etc/sysctl.d/90-kaskad-gw-ndp.conf"'),
            ("lib/kaskad/gw/ndp.py", 'RECORD_FILE = "ndp.json"'),
            ("lib/kaskad/gw/ndp.py", 'RUNTIME_FILE = "ndp.json"'),
            ("lib/kaskad/gw/ndp.py", "util.atomic_write(runtime_path(), util.json_text(out), 0o644)"),
            ("lib/kaskad/gw/ndp.py", "util.atomic_write(record_path(), util.json_text(new_rec), 0o600)"),
            ("lib/kaskad/gw/ndp.py", 'util.atomic_write(record_path(), util.json_text({"v": 1, "ifaces": ifaces}), 0o600)'),
            ("lib/kaskad/gw/ndp.py", "util.atomic_write(sysctl_conf_path(), _sysctl_conf_text(iface, entry), 0o644)"),
            ("lib/kaskad/gw/v6net.py", 'return text + "add element ip6 %s %s { 2a00:1450::/32 }\\n" % (table, RU6) + \\'),
            ("lib/kaskad/rules/apply.py", 'out.append("add element %s %s { %s }" % (T, SET_RU6, ipaddress.IPv6Address(int(_MAPPED.network_address)'),
        ])
        for f in ("gw/assign.py", "gw/pins.py", "panel/auth.py", "setup/link.py", "ipcert/ops.py", "ipcert/store.py"):
            old = _git("show", REV26 + ":lib/kaskad/" + f) or ""
            d = _git("diff", REV26, "--", "lib/kaskad/" + f) or ""
            plus = "\n".join(ln for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++")
                             and not ln[1:].lstrip().startswith("#"))
            keys = set(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", plus)) - set(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", old))
            self.assertEqual(keys, set(), f)


if __name__ == "__main__":
    unittest.main()
