"""Kaskad 3.3.7.25 — «Россия напрямую» opens the Russian sites of the list with every foreign exit down (B1-a: a fifth
dnsmasq kaskad-gw-dnsru by person, its twin kaskad-gw-dnsru6, the gate gw_dnsru), the AmneziaWG legs of the gateway's
xray never ask the node's resolver (T-25), and the small fixes of fix-25-ui («Все выходы» kept across polls, the hidden
captions, the journal line of a hot routing, the time of the last step, a port or MTU set back by hand). One version
(3.3.7.25 newer than 3.3.7.24 for the update), «Что нового» RU / *In English.* tied to what the panel, the catalogs and
the code say, and «Как откатить» 3.3.7.25 → 3.3.7.24 by the commit of 3.3.7.24 with the removal of kaskad-gw-dnsru: what
3.3.7.25 writes — reissue.json with ``had`` — is read by the code of 3.3.7.24 itself; the new names on disk are listed
exactly (no git — those parts are skipped)."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import fnmatch
import json
import os
import re
import shutil
import subprocess
import tempfile
import types
import unittest
from unittest import mock

import kaskad
from kaskad import paths
from kaskad.gw import dns, model, reissue
from kaskad.gw import sys as gsys
from tests import test_33715_release as r15            # the modules, not their classes: the loader runs them once
from tests.test_3371_release import entry, text

_flat, _bullets, _item = r15._flat, r15._bullets, r15._item
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV24 = "e7209998e6f6ed8a2b56e791dd54e0c613be9169"        # Kaskad 3.3.7.24 as released to test
# the names of the inbounds as the README says them
NAMES = {"wg": "WireGuard", "awg1": "AmneziaWG", "awg2": "AmneziaWG", "awg3": "AmneziaWG", "l2tp": "L2TP",
         "pptp": "PPTP", "sstp": "SSTP", "ikev2": "IKEv2", "openvpn": "OpenVPN", "ocserv": "OpenConnect",
         "socks5": "SOCKS5", "vless": "VLESS", "hy2": "Hysteria2", "tt": "TrustTunnel"}
CLEANUP = ("for u in kaskad-gw-dnsru kaskad-gw-dnsru6; do systemctl disable --now $u 2>/dev/null; done; "
           "rm -f /etc/systemd/system/kaskad-gw-dnsru*.service "
           "/etc/kaskad/gw/dnsmasq-ru*.conf; systemctl daemon-reload")


def _git(*args):
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO, ".git")) and \
            not os.path.isfile(os.path.join(REPO, ".git")):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _old(case, name):
    """lib/kaskad/gw/<name>.py of 3.3.7.24 itself (git show), a module of the package kaskad.gw (its own imports: the
    kaskad of now) — or the test skipped without git or the commit."""
    src = _git("show", REV24 + ":lib/kaskad/gw/%s.py" % name)
    if src is None:
        case.skipTest("no git or no commit %s" % REV24[:8])
    case.assertIn('__version__ = "3.3.7.24"', _git("show", REV24 + ":lib/kaskad/__init__.py") or "")
    old = types.ModuleType("kaskad.gw._%s_33724" % name)
    old.__package__, old.__file__ = "kaskad.gw", "%s.py@%s" % (name, REV24[:8])
    exec(compile(src, old.__file__, "exec"), old.__dict__)
    return old


def _words(lang):
    """The panel's words: app (i18n-<lang>.js) and «Выходы › Группы» (pages/exits-groups-i18n-<lang>.js)."""
    w = dict(r15._js(lang))
    w.update(r15._js(lang, "pages/exits-groups-i18n-%s.js"))
    return w


class Release33725Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.25")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.25")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.26 — "), self.readme.index("**3.3.7.25 — "))
        self.assertLess(self.readme.index("**3.3.7.25 — "), self.readme.index("*In English.* **3.3.7.25 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.25 — "), self.readme.index("**3.3.7.24 — "))
        self.assertEqual(self.readme.count("**3.3.7.25 — "), 2)                  # one entry: RU and its *In English.*
        for w in ("Черновик", "черновик", "Draft", "draft", "номер ставит координатор", "TODO", "XXX"):
            self.assertNotIn(w, self.e, w)                                        # the draft marks are gone

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.24", "3.3.7.25", 0), ("3.3.7.23", "3.3.7.25", 0), ("3.3.7.25", "3.3.7.24", 1),
                         ("3.3.7.25", "3.3.7.25", 1), ("3.3.7.9", "3.3.7.25", 0), ("3.3.7.25", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_eleven_items_both_languages(self):
        heads = {"ru": ("«Россия напрямую» без рабочих выходов:", "Адреса сайтов из этого списка у таких пользователей",
                        "«Выходы › Группы», карточки «Основной» и внутренних групп:",
                        "Выход AmneziaWG у устройств на VLESS, SOCKS5, Hysteria2 и TrustTunnel:",
                        "«Выходы › Все выходы» больше не перестраиваются", "Порт или MTU, возвращённые руками",
                        "«Не подключится — выдайте заново» и «лучше выдать заново»", "Панель и мастер:",
                        "Группа, которая уже стояла на последнем шаге", "Журнал: когда xray шлюза меняет маршрутизацию",
                        "Журнал: починка одной службы DNS шлюза"),
                 "en": ("«Russian sites direct» with no working exits:",
                        "For these users the server now always looks up",
                        "«Exits › Groups», the cards of «Main» and of domestic groups:",
                        "An AmneziaWG exit for devices on VLESS, SOCKS5, Hysteria2 and TrustTunnel:",
                        "«Exits › All exits» is no longer rebuilt", "A port or MTU set back by hand",
                        "«Won’t connect — issue again» and «better to issue again»", "The panel and the wizard:",
                        "A group already on its last step", "The journal: when the gateway's xray changes its routing",
                        "The journal: a repair of one gateway DNS service")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 11, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"\w\.ru\b", self.e))                         # neutral domains only
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:                                  # nothing promised for a later release
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))

    # ── the items said as the panel, the catalogs and the code say them ────────

    def test_the_dns_of_russian_sites_direct(self):
        """B1-a: the protocols named are the kernel path (``dns.ru_wanted`` — the devices of ``rules.apply
        .kernel_clients``: every inbound but xray's and its bridge), those «as before» — the xray ones; the service
        is named as the panel names it; the panel's words of the profiles and the list."""
        kernel = [k for k in model.INBOUND_KINDS if k not in model.XRAY_KINDS + model.XRAY_BRIDGED]
        xray = [k for k in model.INBOUND_KINDS if k in model.XRAY_KINDS + model.XRAY_BRIDGED]
        self.assertEqual(sorted(xray), ["hy2", "socks5", "tt", "vless"])
        for lang in ("ru", "en"):
            w = _words(lang)
            it = self.item(lang, "«Россия напрямую» без рабочих выходов:",
                           "«Russian sites direct» with no working exits:")
            named, _, before = it.partition({"ru": "Остальные сайты", "en": "Other sites"}[lang])
            self.assertTrue(before, lang)
            for k in kernel:
                self.assertIn(NAMES[k], named, (lang, k))
                self.assertNotIn(NAMES[k], before, (lang, k))
            for k in xray:
                self.assertIn(NAMES[k], before, (lang, k))
                self.assertNotIn(NAMES[k], named, (lang, k))
            for k in ("pp.rulesRu", "ru.gDirect", "pp.rulesAll", "ep.failBlock"):
                self.assertIn("«%s»" % w[k], it, (lang, k))
            self.assertIn("«%s»" % w["ep.main"], it.replace("«Основной»", "«Основная»"), lang)
            it = self.item(lang, "Адреса сайтов из этого списка", "For these users the server now always")
            unit = r15._cat(lang, "gw_ops")["gw_ops.unit.dns_ru"]
            self.assertIn("«%s»" % unit, it, lang)
            self.assertIn("3.3.7.24", it, lang)                        # what it falls back to: the DNS of 3.3.7.24
            # the card: shorter, one line with «Подробнее»; the delay of VLESS-like protocols as the card says it
            it = self.item(lang, "«Выходы › Группы»", "«Exits › Groups»")
            self.assertTrue(it.startswith("«%s › %s»" % (w["nav.exits"], w["ex.tabGroups"])), lang)
            self.assertIn("«%s»" % w["ep.details"], it, lang)
            delay = {"ru": "15–20 секунд", "en": "15–20 seconds"}[lang]
            self.assertIn(delay, it, lang)
            for k in ("ep.dnsMainBlock", "ep.dnsRuGroup"):
                self.assertIn(delay, w[k], (lang, k))

    def test_the_leg_of_an_amneziawg_exit(self):
        """T-25: every freedom of the gateway's xray but «direct» is ForceIPv4 (``xray.seal_legs``) — a failed lookup
        fails, never the node's resolver; a name with AAAA only does not open through such a leg (said)."""
        from kaskad.gw import xray
        self.assertTrue(callable(getattr(xray, "seal_legs", None)))
        for lang in ("ru", "en"):
            it = self.item(lang, "Выход AmneziaWG у устройств", "An AmneziaWG exit for devices")
            for w in {"ru": ("DNS хостера", "не уходит мимо выхода", "только адрес IPv6"),
                      "en": ("the hoster's DNS", "does not go past the exit", "only an IPv6 address")}[lang]:
                self.assertIn(w, it, (lang, w))

    def test_the_marks_set_back_by_hand(self):
        for lang in ("ru", "en"):
            w = _words(lang)
            it = self.item(lang, "Порт или MTU, возвращённые руками", "A port or MTU set back by hand")
            self.assertIn("«%s › … ›" % w["nav.inbounds"], it, lang)
            self.assertIn("kaskadctl gw inbound set", it, lang)
            for k in ("ps.waitChip", "ps.chg"):
                self.assertIn("«%s»" % w[k], it, (lang, k))
            self.assertIn("«%s»" % r15._user(lang)["reveal"], it, lang)               # /p/: «Показать настройки»
            self.assertIn({"ru": "по подписке", "en": "by subscription"}[lang], it, lang)
            it = self.item(lang, "«Не подключится", "«Won’t connect")
            hard, soft = w["ps.waitHard"], w["ps.waitSoft"]
            self.assertIn("«%s»" % (hard[0].upper() + hard[1:]), it, lang)
            self.assertIn("«%s»" % soft, it, lang)
            self.assertIn("Hysteria2", it, lang)

    def test_the_small_fixes(self):
        for lang in ("ru", "en"):
            w = _words(lang)
            it = self.item(lang, "«Выходы › Все выходы»", "«Exits › All exits»")
            self.assertTrue(it.startswith("«%s › %s»" % (w["nav.exits"], w["ep.lay.allExits"])), lang)
            self.assertIn("2", it, lang)
            # the last step: the panel's words, the CLI's line with the date
            it = self.item(lang, "Группа, которая уже стояла", "A group already on its last step")
            for k in ("ep.failDirect", "ep.failBlock"):
                self.assertIn("«%s»" % w[k], it, (lang, k))
            since = re.sub(r"^(сейчас|now): ", "", w["ep.nowDirectSince"]).split("{t}")[0].strip()
            self.assertIn("«%s …»" % since, it, lang)
            cli = r15._cat(lang, "gw_cli")["gw_cli.groups.now_last_at"]
            self.assertIn("«%s»" % cli.replace("{time}", {"ru": "14.11, 11:39", "en": "Nov 14, 11:39"}[lang]), it, lang)
            self.assertIn("kaskadctl gw groups", it, lang)
            # the journal line of a hot routing: the new words, and the old «+0 −0» it replaces
            it = self.item(lang, "Журнал: когда xray", "The journal: when the gateway's xray")
            new = r15._cat(lang, "gw_xray")["gw_xray.log.hot_routing"]
            self.assertIn(new.split(" — ", 1)[1].split("{n}")[0], it, lang)
            self.assertIn({"ru": "клиентов +0 −0, правил +0 −0", "en": "clients +0 −0, rules +0 −0"}[lang], it, lang)

    # ── «Как откатить» 3.3.7.25 → 3.3.7.24 ─────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        # 3.3.7.26 on top (tests/test_33726_release.py): 3.3.7.26 -> 3.3.7.25 first, then this one
        self.assertLess(ru.index("**Откат с 3.3.7.26 на 3.3.7.25**"), ru.index("**Откат с 3.3.7.25 на 3.3.7.24**"))
        self.assertLess(ru.index("**Откат с 3.3.7.25 на 3.3.7.24**"), ru.index("**Откат с 3.3.7.24 на 3.3.7.23**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.26 to 3.3.7.25**"),
                        en.index("**Rolling back from 3.3.7.25 to 3.3.7.24**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.25 to 3.3.7.24**"),
                        en.index("**Rolling back from 3.3.7.24 to 3.3.7.23**"))
        for lang, raw, a, b, words in (
                ("ru", ru, "**Откат с 3.3.7.25", "**Откат с 3.3.7.24",
                 ("данные и настройки те же", "один шаг", "`kaskadctl gw apply`", "снова называет всех",
                  "После установки уберите службу DNS «Россия напрямую»")),
                ("en", en, "**Rolling back from 3.3.7.25", "**Rolling back from 3.3.7.24",
                 ("the data and the settings are the same", "one step", "`kaskadctl gw apply`",
                  "names everyone again", "After the installation remove the DNS service of «Russian sites direct»"))):
            p = _flat(raw[raw.index(a):raw.index(b)])
            self.assertIn("kaskad-pro/%s/install.sh" % REV24, p, lang)
            self.assertIn("--proto-redir =https", p, lang)                                 # review 3.3.7.22 F5
            self.assertIn("3.3.7.25", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
            blocks = re.findall(r"```bash (.*?) ```", p)
            self.assertEqual(len(blocks), 2, lang)
            self.assertIn(REV24, blocks[0], lang)                                         # the installation first,
            self.assertEqual(blocks[1], CLEANUP, lang)                                    # then the removal
            for w in words:
                self.assertIn(w, p, (lang, w))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en[:en.index("**Rolling back from 3.3.7.24")]))

    def test_the_removal_takes_kaskad_gw_dnsru_only(self):
        """The commands of the rollback stop and remove the two units of 3.3.7.25 and their configs — and their globs
        match no other unit or config the code writes (kaskad-dns, kaskad-gw-dns6, kaskad-gw-dnsdirect…)."""
        units = [u[:-len(".service")] for u in (dns.UNIT_RU, dns.UNIT_RU6)]
        # one unit per call: on a node without IPv6 for the devices kaskad-gw-dnsru6 does not exist, and one
        # systemctl call naming a missing unit may leave the existing one running
        self.assertIn("for u in %s; do systemctl disable --now $u 2>/dev/null; done;" % " ".join(units), CLEANUP)
        globs = [g.rstrip(";") for g in CLEANUP.split() if "*" in g]
        self.assertEqual(globs, ["/etc/systemd/system/kaskad-gw-dnsru*.service", "/etc/kaskad/gw/dnsmasq-ru*.conf"])
        # where the code puts them (paths under KASKAD_ROOT in the tests): the units, the configs
        self.assertTrue(paths.systemd_dir().endswith("/etc/systemd/system"), paths.systemd_dir())
        self.assertTrue(paths.gw_dir().endswith("/etc/kaskad/gw"), paths.gw_dir())
        ours = [gsys.unit_path(dns.UNIT_RU), gsys.unit_path(dns.UNIT_RU6), dns.conf_path_ru(False), dns.conf_path_ru(True)]
        for p, g in zip(ours, globs[:1] * 2 + globs[1:] * 2):
            self.assertEqual(os.path.dirname(p)[-len(os.path.dirname(g)):], os.path.dirname(g), p)
            self.assertTrue(fnmatch.fnmatch(os.path.basename(p), os.path.basename(g)), (p, g))
        names = set()
        for top, _, files in os.walk(os.path.join(REPO, "lib", "kaskad")):
            for f in files:
                if f.endswith((".py", ".sh")):
                    names.update(re.findall(r"[\w.-]+\.(?:service|timer|conf)\b", text(os.path.join(top, f))))
        hit = sorted(n for n in names for g in globs if fnmatch.fnmatch(n, os.path.basename(g)))
        self.assertEqual(hit, ["dnsmasq-ru.conf", "dnsmasq-ru6.conf", "kaskad-gw-dnsru.service",
                               "kaskad-gw-dnsru6.service"])

    # ── what 3.3.7.25 writes, read by 3.3.7.24 ────────────────────────────────

    def test_rollback_reads_the_marks_of_3_3_7_25(self):
        """reissue.json: a mark of 3.3.7.25 carries ``had`` (and its ``was`` may); the reissue.py of 3.3.7.24 reads the
        same marks without it — «3.3.7.24 does not read the earlier port or MTU kept in the marks»."""
        old = _old(self, "reissue")
        self.assertEqual((old.WHY, old.WHATS), (reissue.WHY, reissue.WHATS))
        mark = {"what": ["port", "mtu"], "hard": True, "at": {"port": 1700000000, "mtu": 1700000100},
                "had": {"port": 51820, "mtu": 1420}, "by": "a-1",
                "was": {"what": ["port"], "hard": True, "at": {"port": 1699999000}, "had": {"port": 51000}}}
        ovpn = {"what": ["port"], "hard": True, "at": {"port": 1700000000}, "inst": ["udp"],
                "had": {"udp_port": 1194, "tcp_port": 443}}
        doc = {"why": {"awg2": {"d1": mark}, "openvpn": {"d2": ovpn}}}

        def strip(m):
            m = dict((k, v) for k, v in m.items() if k != "had")
            if "was" in m:
                m["was"] = strip(m["was"])
            return m

        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "reissue.json")
            with open(f, "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
            with mock.patch.object(old, "path", lambda: f), mock.patch.object(reissue, "path", lambda: f):
                got24, got25 = old.load(), reissue.load()
        self.assertEqual(got25["awg2"]["d1"]["had"], {"port": 51820, "mtu": 1420})
        self.assertEqual(got25["openvpn"]["d2"]["had"], {"udp_port": 1194, "tcp_port": 443})
        self.assertEqual(got24, dict((k, dict((i, strip(m)) for i, m in v.items())) for k, v in got25.items()))

    def test_nothing_else_new_on_disk(self):
        """The new names on disk of 3.3.7.25, read from the diff from 3.3.7.24 while the tree is 3.3.7.25 — exactly:
        the two units kaskad-gw-dnsru(6).service with their pid files and configs dnsmasq-ru(6).conf (B1-a), the set
        gw_dnsru of the table «ip kaskad» and its element, the keys of watch.json of the DNS watchdog (gw_dns_ru,
        gw_dns6, gw_dns_ru6 — gw_dns is the key of 3.3.7.24, now LOG_STALE), and the field ``had`` of reissue.json
        (E-a: inside a mark and its ``was``, with the setting names of the inbounds). No table of metrics.db, no other
        file, unit, nft object or gw_* name."""
        if kaskad.__version__ != "3.3.7.25":
            self.skipTest("a later release: its own test reads its diff")
        diff = _git("diff", REV24, "--", "lib/kaskad")
        if diff is None:
            self.skipTest("no git or no commit %s" % REV24[:8])
        new = re.compile(r"CREATE TABLE|ALTER TABLE|\b(add|create) (table|chain|set|map|counter|element)\b"
                         r"|^\s*[A-Z][A-Z0-9_]*\s*=\s*\"(gw_|kaskad-|/run/|/etc/|/var/)"
                         r"|\"[\w./-]+\.(json|db|nft|conf|service|timer|socket|pid)\"|atomic_write\(|write_text\("
                         r"|open\([^)]*['\"]w")
        added = [ln[1:].strip() for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
        self.assertEqual([ln for ln in added if new.search(ln)], [
            'UNIT_RU = "kaskad-gw-dnsru.service"',
            'PID_FILE_RU = "/run/kaskad-gw-dnsru.pid"',
            'UNIT_RU6 = "kaskad-gw-dnsru6.service"',
            'PID_FILE_RU6 = "/run/kaskad-gw-dnsru6.pid"',
            'LOG_STALE = "gw_dns"',
            'LOG_RU = "gw_dns_ru"',
            'LOG_6 = "gw_dns6"',
            'LOG_RU6 = "gw_dns_ru6"',
            'return os.path.join(paths.gw_dir(), "dnsmasq-ru6.conf" if aaaa else "dnsmasq-ru.conf")',
            'DNSRU = "gw_dnsru"',
            'out.append("add element %s %s { %s }" % (T, DNSRU, ", ".join(elems)))',
            'out.append("add set %s %s { %s }" % (T, DNSRU, DNSRU_SPEC))'])
        # watch.json: 3.3.7.24 logged every repair of the DNS watchdog under gw_dns alone
        old_dns = _git("show", REV24 + ":lib/kaskad/gw/dns.py") or ""
        self.assertIn('log("gw_dns", ', old_dns)
        self.assertEqual((dns.LOG_STALE, dns.LOG_RU, dns.LOG_6, dns.LOG_RU6), ("gw_dns", "gw_dns_ru", "gw_dns6", "gw_dns_ru6"))
        r = subprocess.run(["git", "-C", REPO, "grep", "-l", "-E", '"gw_dns(_ru|6|_ru6)"', REV24, "--", "lib/kaskad"],
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (1, ""))                       # none of the three in 3.3.7.24
        # reissue.json: the only new field is «had»; its keys are the setting names of the inbounds of 3.3.7.24
        old_re = _git("show", REV24 + ":lib/kaskad/gw/reissue.py") or ""
        rdiff = _git("diff", REV24, "--", "lib/kaskad/gw/reissue.py") or ""
        keys = set(re.findall(r'"([a-z_]+)"', "\n".join(ln for ln in rdiff.splitlines()
                                                         if ln.startswith("+") and not ln.startswith("+++"))))
        self.assertEqual(keys - set(re.findall(r'"([a-z_]+)"', old_re)) - set(reissue.HAD_FIELDS), {"had"})
        base = _git("show", REV24 + ":lib/kaskad/gw/inbounds/base.py") or ""
        for f in reissue.HAD_FIELDS:
            self.assertIn('"%s"' % f, old_re + base, f)


if __name__ == "__main__":
    unittest.main()
