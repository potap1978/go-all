"""goKaskad K-3 3.4 through 3.5.12: app and installer versions, upgrade order, bilingual changelog and rollback."""

import re
import subprocess
import unittest

import kaskad
from kaskad import cli_update
from tests import test_33715_release as r15
from tests.test_3371_release import entry, text

_flat, _bullets = r15._flat, r15._bullets
REV28 = "5af47d0397e894375737798e1391e266141f6bcf"
REV3511 = "fd44f7ae15cbc97143a9413e868ef6d1ec3f068b"
REV3510 = "69bd456d6482c47f58457a47808d0c99faa93624"
REV359 = "2f2ebab52664ab42c42e992c412b45250568201f"
REV358 = "8de1d9d8559bc111c65440bdfb33aac92274565d"
REV357 = "a93356737d007c66c69bb2b3c28b24049889788f"
REV356 = "0be925765fd21705589dd9d066ea872803586514"
REV355 = "eb6698b6ff90f8abf3f7c79cf54e0d5f11223cf6"
REV354 = "b076aeee8c3f9745e922e6578dba43ed4633e02e"
REV353 = "81c173eec2f241a2166a3d2bfa3603178c56877c"
REV352 = "57798411271b215788fafc92193eaae24d62015b"
REV351 = "ef3f87cae463b6309ef02e97bb1cc1b6f6c4e5ed"
REV35 = "221cc1d79b9339179c2ad876d86b9b7198ccb9e7"
REV_FORK35 = "b32bce47630b6a3cdbd24135db3b101244ebe408"
REV_FORK351 = "13fb1216107a179f9c66da2d4a67fe3f8a434e64"
REV_FORK353 = "756ece7593bf0b023c74bea67d59424c1418ff41"
REV_FORK354 = "d7350a7f249d4cdbeb393ba59a64b28f2d649850"
REV_FORK355 = "20dcbaf97ab36d98835bf9e442c4e49371b0df67"
REV_FORK3510 = "6861573e79293bef56111c5740baa1e9cb4c3ef9"
REV_FORK357 = "02f614eac26bd2b028bf4052c4beace06782652b"
REV_FORK356 = "1348c9d660f5d47bbd0dcdc50d712d703a757751"
FORK3510_SUM = "59971a9bb690ce3473371be778bf22edc713abf525d34a1f861aeea7634e56ad"
FORK357_SUM = "749e95a6a466e03732ab09ea0ae2694c5f031564c8bb656c63b33c0306630934"
FORK356_SUM = "f0cfa048d2868b2a40aa295243a200a8eaab93ad77a8368a44ca3a6daadd09fe"
FORK355_SUM = "527bdefe645583415552b483abe67e54ce6114d01789a51d981520be1287079f"
FORK354_SUM = "31de7ec09d62da25fe70ad935bc3646fd97bb6737be247df969da11f6f63114e"
FORK353_SUM = "9a275fdbc07a99dd31c73ffc379695a0233826a4aec343e52f17aa3d561f93fb"
FORK351_SUM = "961498eb8151ff7f5e2ac1f2a06eec22226351ca4108a426bc882cc462a1a02a"
FORK35_SUM = "a31b12dbb1d93ce8587eaac13c2b879021c0894a862f7b64cb10b83755ae1f7e"
REV3411 = "f179611d7b47f0d502410cc3ed62c0b32d6e7a06"
REV_FORK3411 = "35a533a9c30914fa369615255a23dd5e76aca035"
REV3410 = "f264643e94a26c40d772143a5632f0db0bbcdb8f"
REV349 = "4dbe2d5a39932a997ffba286b905c002def991c1"
REV348 = "8a59504c5ac295a45d63f1e592787479d1fd1a87"
REV347 = "04be1033aaea1112ca2baacc93453ffbe069655e"
REV346 = "99e803f62f0ea11aac6c8141bc4728f53e053caf"
REV345 = "2722f13658016d882869a683a0deae5370cb37c3"
REV344 = "095d7efcaeb0b7b89d815d50131ea252633d366f"
REV343 = "2e0d2bea51039bfa98488c038d110e08c925e03c"
REV342 = "fa032b45bdac1a4f128884c46e1cbea3a8b50724"
REV341 = "fd36d4267763aaf94265a043a448c0d1fdc1fa59"
REV34 = "f8e34dac6ad929787ae764d724e388a50e91e50d"


class Release34Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.4")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.4")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def test_one_version_and_upgrade_order(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), "3.5.12")
        self.assertRegex(
            self.readme,
            r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)",
        )
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("**3.4.1 — "), self.readme.index("*In English.* **3.4.1 — "))
        self.assertLess(self.readme.index("*In English.* **3.4.1 — "), self.readme.index("**3.4 — "))
        self.assertEqual(self.readme.count("**3.4.1 — "), 2)
        self.assertLess(self.readme.index("**3.4 — "), self.readme.index("*In English.* **3.4 — "))
        self.assertLess(self.readme.index("*In English.* **3.4 — "), self.readme.index("**3.3.7.28 — "))
        self.assertEqual(self.readme.count("**3.4 — "), 2)

        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.28", "3.4", 0), ("3.3.7", "3.4", 0), ("3.4", "3.3.7.28", 1), ("3.4", "3.4", 1),
                         ("3.4", "3.4.1", 0), ("3.4.1", "3.4", 1), ("3.4.1", "3.4.1", 1),
                         ("3.4.1", "3.4.2", 0), ("3.4.2", "3.4.1", 1), ("3.4.2", "3.4.2", 1),
                         ("3.4.2", "3.4.3", 0), ("3.4.3", "3.4.2", 1), ("3.4.3", "3.4.3", 1),
                         ("3.4.3", "3.4.4", 0), ("3.4.4", "3.4.3", 1), ("3.4.4", "3.4.4", 1),
                         ("3.4.4", "3.4.5", 0), ("3.4.5", "3.4.4", 1), ("3.4.5", "3.4.5", 1),
                         ("3.4.5", "3.4.6", 0), ("3.4.6", "3.4.5", 1), ("3.4.6", "3.4.6", 1),
                         ("3.4.6", "3.4.7", 0), ("3.4.7", "3.4.6", 1), ("3.4.7", "3.4.7", 1),
                         ("3.4.7", "3.4.8", 0), ("3.4.8", "3.4.7", 1), ("3.4.8", "3.4.8", 1),
                         ("3.4.8", "3.4.9", 0), ("3.4.9", "3.4.8", 1), ("3.4.9", "3.4.9", 1),
                         ("3.4.9", "3.4.10", 0), ("3.4.10", "3.4.9", 1), ("3.4.10", "3.4.10", 1),
                         ("3.4.10", "3.4.11", 0), ("3.4.11", "3.4.10", 1), ("3.4.11", "3.4.11", 1),
                         ("3.4.11", "3.5", 0), ("3.5", "3.4.11", 1), ("3.5", "3.5", 1),
                         ("3.5", "3.5.1", 0), ("3.5.1", "3.5", 1), ("3.5.1", "3.5.1", 1),
                         ("3.5.1", "3.5.2", 0), ("3.5.2", "3.5.1", 1), ("3.5.2", "3.5.2", 1),
                         ("3.5.2", "3.5.3", 0), ("3.5.3", "3.5.2", 1), ("3.5.3", "3.5.3", 1),
                         ("3.5.3", "3.5.4", 0), ("3.5.4", "3.5.3", 1), ("3.5.4", "3.5.4", 1),
                         ("3.5.4", "3.5.5", 0), ("3.5.5", "3.5.4", 1), ("3.5.5", "3.5.5", 1),
                         ("3.5.5", "3.5.6", 0), ("3.5.6", "3.5.5", 1), ("3.5.6", "3.5.6", 1),
                         ("3.5.6", "3.5.7", 0), ("3.5.7", "3.5.6", 1), ("3.5.7", "3.5.7", 1),
                         ("3.5.7", "3.5.8", 0), ("3.5.8", "3.5.7", 1), ("3.5.8", "3.5.8", 1),
                         ("3.5.8", "3.5.9", 0), ("3.5.9", "3.5.8", 1), ("3.5.9", "3.5.9", 1),
                         ("3.5.9", "3.5.10", 0), ("3.5.10", "3.5.9", 1), ("3.5.10", "3.5.10", 1),
                         ("3.5.10", "3.5.11", 0), ("3.5.11", "3.5.10", 1), ("3.5.11", "3.5.11", 1),
                         ("3.5.11", "3.5.12", 0), ("3.5.12", "3.5.11", 1), ("3.5.12", "3.5.12", 1)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    def test_3512_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.12", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.12", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("MemoryHigh", info["items"][0])
            self.assertIn("/dev/kmsg", info["items"][1])
            self.assertIn("E_OOM_SVC", info["items"][2])
        e3512 = entry(self.readme, "3.5.12")
        ru3512, sep, en3512 = e3512.partition("*In English.*")
        self.assertTrue(sep)
        self.assertNotRegex(en3512, r"[А-Яа-яЁё]")
        for tok in ("MemorySwapMax=0", "--k3-post-update", "journalctl -k", "st_ino",
                    "E_HOST_OOM", "E_PARTNER_OOM", "E_SPEEDQ_LOST", "interactive.py"):
            self.assertIn(tok, ru3512)
            self.assertIn(tok, en3512)

    def test_3511_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.11", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.11", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("/usr/local/bin/kaskadctl", info["items"][0])
            self.assertIn("/etc/go-mcp.d/gokaskad.json", info["items"][0])
            self.assertIn("v2.13.4", info["items"][1])
            self.assertIn("UNSUPPORTED", info["items"][2])
        e3511 = entry(self.readme, "3.5.11")
        ru3511, sep, en3511 = e3511.partition("*In English.*")
        self.assertTrue(sep)
        self.assertNotRegex(en3511, r"[А-Яа-яЁё]")
        for tok in ("k3_return_to_2x", "/usr/local/bin/kaskad-mcp", "k3_download_213",
                    "v2.13.4", "goKaskad pro 2.13.4", "/opt/kaskad/bin/gokaskad"):
            self.assertIn(tok, ru3511)
            self.assertIn(tok, en3511)

    def test_3510_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.10", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.10", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("kaskad-node-compat.timer", info["items"][0])
            self.assertIn("RemainAfterExit", info["items"][0])
            self.assertIn("static", info["items"][1])
            self.assertIn("reset-failed", info["items"][2])
        e3510 = entry(self.readme, "3.5.10")
        ru3510, sep, en3510 = e3510.partition("*In English.*")
        self.assertTrue(sep)
        self.assertNotRegex(en3510, r"[А-Яа-яЁё]")
        for tok in ("kaskad-node-compat.service", "kaskad-node-docker-lock.service", "disable --now",
                    "kaskad-net-watch.service", "stop --no-block", "kaskad-gw-rules-load.service"):
            self.assertIn(tok, ru3510)
            self.assertIn(tok, en3510)

    def test_359_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.9", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.9", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("--expect-version", info["items"][0])
            self.assertIn("version_mismatch", info["items"][0])
            self.assertIn("application/vnd.github.sha", info["items"][1])
            self.assertIn("NEIGHBOURS.md", info["items"][2])
            self.assertIn("/etc/go-mcp.d/gokaskad.json", info["items"][2])
        e359 = entry(self.readme, "3.5.9")
        ru359, sep, en359 = e359.partition("*In English.*")
        self.assertTrue(sep)
        self.assertNotRegex(en359, r"[А-Яа-яЁё]")
        for tok in ("--branch", "KASKAD_COMMIT", ".install-source", "goAmnezia pro", "goVLESS pro"):
            self.assertIn(tok, ru359)
            self.assertIn(tok, en359)

    def test_358_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.8", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.8", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("E_LEGS_SOME", info["items"][0])
            self.assertIn("DOCKER-USER", info["items"][0])
            self.assertIn("[IPv6]:port", info["items"][1])
            self.assertIn("Reality", info["items"][1])
            self.assertIn("exit_add", info["items"][2])
            self.assertIn("install-ack", info["items"][2])
        e358 = entry(self.readme, "3.5.8")
        ru358, sep, en358 = e358.partition("*In English.*")
        self.assertTrue(sep)
        self.assertNotRegex(en358, r"[А-Яа-яЁё]")
        for tok in ("KASKAD-Q41", "NODE-STILL", "wait_change", "ssh-keyscan", "pkg-put", "scripts.probe", "E2BIG"):
            self.assertIn(tok, ru358)
            self.assertIn(tok, en358)

    def test_357_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.7", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.7", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("singleflight", info["items"][0])
            self.assertIn("choom", info["items"][1])
            self.assertIn("MAX_BATCH=20", info["items"][1])
            self.assertIn("429", info["items"][2])
            self.assertIn("512M", info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.5.7").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_356_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.6", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.6", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("killpg", info["items"][0])
            self.assertIn("AbortController", info["items"][0])
            self.assertIn("route_only", info["items"][1])
            self.assertIn("WhiteVPN", info["items"][2])
            self.assertIn(".kk-on2", info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.5.6").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_355_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.5", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.5", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("safari", info["items"][0])
            self.assertIn("PARSER_VER=31", info["items"][0])
            self.assertIn("--probe-filter", info["items"][1])
            self.assertIn("WhiteVPN", info["items"][1])
            self.assertIn("host_switch_hint", info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.5.5").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_354_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.4", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.4", lang))
            self.assertEqual(len(info["items"]), 2)
            self.assertIn("Hysteria2", info["items"][0])
            self.assertIn("512", info["items"][0])
            self.assertIn("500", info["items"][1])
        self.assertNotRegex(entry(self.readme, "3.5.4").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_353_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.3", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.3", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("needrestart", info["title"])
            self.assertIn("99-kaskad-node.conf", info["items"][0])
            self.assertIn("E_ROLLBACK_PENDING", info["items"][1])
            self.assertIn("E_INSTALL_LOCK", info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.5.3").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_352_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.2", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.2", lang))
            self.assertEqual(len(info["items"]), 2)
            self.assertIn("AmneziaWG", info["title"])
            self.assertIn("AmneziaWG", info["items"][0])
            self.assertIn("100%", info["items"][1])
        self.assertNotRegex(entry(self.readme, "3.5.2").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_351_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5.1", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5.1", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("26.12.22", info["items"][0])
            self.assertIn("MSS 1000", info["items"][1])
            self.assertIn("gw_out", info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.5.1").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_35_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.5", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.5", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("finalRules", info["items"][0])
            self.assertIn("MSS 1360", info["items"][1])
            self.assertIn("XUDP", info["items"][1])
            self.assertIn("AmneziaWG", info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.5").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_3411_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.11", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.11", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("Docker", info["items"][0])
            self.assertIn("goAmnezia", info["items"][1])
            self.assertIn("проверк" if lang == "ru" else "check", info["items"][2])

    def test_3410_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.10", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.10", lang))
            self.assertEqual(len(info["items"]), 2)
            self.assertIn("мониторинг" if lang == "ru" else "monitoring", info["title"])
            self.assertIn("ВУН" if lang == "ru" else "managed exit nodes", info["items"][1])
            self.assertIn("IPv6", info["items"][1])

    def test_349_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.9", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.9", lang))
            self.assertIn("Telegram", info["title"])
            self.assertEqual(len(info["items"]), 2)
            self.assertIn("ChatGPT", info["items"][0])
            self.assertIn("К3" if lang == "ru" else "K3", info["items"][1])

    def test_348_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.8", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.8", lang))
            self.assertEqual(len(info["items"]), 3)
            for term in ("SOCKS5", "HTTP", "Telegram"):
                self.assertIn(term, info["title"])
            self.assertIn("XLSX", info["items"][0])
            self.assertIn("768", info["items"][2])  # fork MEM_MIN=768

    def test_347_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.7", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.7", lang))
            self.assertEqual(len(info["items"]), 3)
            for term in ("HTTP", "TCP"):
                self.assertIn(term, info["title"])

    def test_346_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.6", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.6", lang))
            self.assertEqual(len(info["items"]), 3)
            for term in ("DoH", "DoT", "VPN"):
                self.assertIn(term, info["title"])

    def test_345_pre_update_changelog(self):
        for lang, dropped in (("ru", "пакет"), ("en", "packet")):
            info = cli_update.parse_whats_new(self.readme, version="3.4.5", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.5", lang))
            self.assertEqual(len(info["items"]), 3)
            self.assertIn("FORCE", info["items"][0])
            self.assertIn("Cloud VPS", info["items"][1])
            self.assertIn(dropped, info["items"][2])
        self.assertNotRegex(entry(self.readme, "3.4.5").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_344_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.4", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.4", lang))
            self.assertTrue(info["title"])
            self.assertIn("GitHub", str(info["items"]))
        self.assertNotRegex(entry(self.readme, "3.4.4").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_343_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.3", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.3", lang))
            self.assertIn("Telegram", info["title"])
            self.assertIn("iPhone", str(info["items"]))
        self.assertNotRegex(entry(self.readme, "3.4.3").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_342_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.2", lang=lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.2", lang))
            self.assertIn("AmneziaWG", info["title"])
            self.assertIn("gw_fwd", str(info["items"]))
        self.assertNotRegex(entry(self.readme, "3.4.2").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_341_pre_update_changelog(self):
        for lang in ("ru", "en"):
            info = cli_update.parse_whats_new(self.readme, version="3.4.1", lang=lang)
            self.assertIsNotNone(info, lang)
            self.assertEqual((info["version"], info["lang"]), ("3.4.1", lang))
            self.assertTrue(info["title"] and info["items"], lang)
        self.assertNotRegex(entry(self.readme, "3.4.1").partition("*In English.*")[2], r"[А-Яа-яЁё]")

    def test_four_items_and_clean_language(self):
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 4, lang)
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in English 3.4 entry")
        self.assertIsNone(re.search(r"\w\.ru\b", self.e))
        for forbidden in ("Черновик", "черновик", "Draft", "draft", "TODO", "XXX", "обход"):
            self.assertNotIn(forbidden, self.e)
        for token in ("`gw_prio`", "`gw_prio6`", "`POST /api/rules/dry-run`", "`kaskadctl site rollback`",
                      "`ksk_v1_`", "`/api/v1/*`", "`install.sh --migrate-target`", "`ai_memory.db`", "`/api/v1/mcp`"):
            self.assertIn(token, self.ru_raw)
            self.assertIn(token, self.en_raw)

    def test_rollback_3512_to_3511_to_3510_to_359_to_358_to_357_to_356_to_355_to_354_to_353_to_352_to_351_to_35_to_3411_to_3410_to_349_to_348_to_347_to_346_to_345_to_344_to_343_to_342_to_341_to_34_to_33728(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.assertTrue(ru[len("### Как откатить"):].lstrip().startswith("**Откат с 3.5.12 на 3.5.10**"))
        self.assertTrue(en.startswith(" **Rolling back from 3.5.12 to 3.5.10**"))
        ru3510 = ru.index("**Откат с 3.5.10 на 3.5.7**")
        en3510 = en.index("**Rolling back from 3.5.10 to 3.5.7**")
        for sec in (ru[:ru3510], en[:en3510]):
            self.assertIn("potap1978/go-all/%s/gokaskad/install.sh" % REV_FORK3510, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.10.sh" % FORK3510_SUM, sec)
            self.assertNotIn(REV_FORK357, sec)

        ru357 = ru.index("**Откат с 3.5.7 на 3.5.6**")
        en357 = en.index("**Rolling back from 3.5.7 to 3.5.6**")
        for sec in (ru[ru3510:ru357], en[en3510:en357]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK357, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.7.sh" % FORK357_SUM, sec)
        ru356 = ru.index("**Откат с 3.5.6 на 3.5.5**")
        en356 = en.index("**Rolling back from 3.5.6 to 3.5.5**")
        for sec in (ru[ru357:ru356], en[en357:en356]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK356, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.6.sh" % FORK356_SUM, sec)
        ru355 = ru.index("**Откат с 3.5.5 на 3.5.4**")
        en355 = en.index("**Rolling back from 3.5.5 to 3.5.4**")
        for sec in (ru[ru356:ru355], en[en356:en355]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK355, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.5.sh" % FORK355_SUM, sec)
        ru354 = ru.index("**Откат с 3.5.4 на 3.5.3**")
        en354 = en.index("**Rolling back from 3.5.4 to 3.5.3**")
        for sec in (ru[ru355:ru354], en[en355:en354]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK354, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.4.sh" % FORK354_SUM, sec)
        ru353 = ru.index("**Откат с 3.5.3 на 3.5.1**")
        en353 = en.index("**Rolling back from 3.5.3 to 3.5.1**")
        for sec in (ru[ru354:ru353], en[en354:en353]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK353, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.3.sh" % FORK353_SUM, sec)
        ru351 = ru.index("**Откат с 3.5.1 на 3.5**")
        en351 = en.index("**Rolling back from 3.5.1 to 3.5**")
        for sec in (ru[ru353:ru351], en[en353:en351]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK351, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.1.sh" % FORK351_SUM, sec)
        ru35 = ru.index("**Откат с 3.5 на 3.4.11**")
        en35 = en.index("**Rolling back from 3.5 to 3.4.11**")
        for sec in (ru[ru351:ru35], en[en351:en35]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK35, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("%s  installer-3.5.sh" % FORK35_SUM, sec)
        for sec in (ru[ru35:ru.index("**Откат с 3.4.11 на 3.4.10**")],
                    en[en35:en.index("**Rolling back from 3.4.11 to 3.4.10**")]):
            self.assertIn("potap1978/go-all/%s/gokaskad/dev/install.sh" % REV_FORK3411, sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("0cd07e7f0b04270461596b2437edeb4aaf9de15ca4a954bc9762befafce4e908  installer-3.4.11.sh", sec)
        self.assertNotIn("kaskad-pro/", part)
        self.assertNotIn("anten-ka", part)
        # Blocks that do exist in the fork README, with their fork checksums.
        for sec in (ru, en):
            for sha, name in (
                ("a16bda06323e637a688b17a0986ad05a18c7b5f13f81aa38cc3b3843d3f6f209", "installer-3.4.9.sh"),
                ("06096431eb7319e4caaf97deeeac3a1e3319a51772f365745c95c4fc5e47d5f3", "installer-3.4.8.sh"),
                ("5f5f906c22903bceec5dc8bcd4e369d7a008a36d9c86475e69e9a5e2743c0507", "installer-3.4.7.sh"),
                ("40b98f18c7d2b9b3ace933897fddc82545676326f804b48fa95ded63d100a9b1", "installer-3.4.6.sh"),
                ("f60c4e39bd2ff661ba9f4e97dc7e2acd8ee6ad2c58b68f2965a17ecacd17eb57", "installer-3.4.3.sh"),
            ):
                self.assertIn("%s  %s" % (sha, name), sec)
