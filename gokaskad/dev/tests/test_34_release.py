"""goKaskad K-3 3.4 through 3.4.11: app and installer versions, upgrade order, bilingual changelog and rollback."""

import re
import subprocess
import unittest

import kaskad
from kaskad import cli_update
from tests import test_33715_release as r15
from tests.test_3371_release import entry, text

_flat, _bullets = r15._flat, r15._bullets
REV28 = "5af47d0397e894375737798e1391e266141f6bcf"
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
        self.assertEqual(kaskad.__version__, "3.4.11")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), "3.4.11")
        self.assertRegex(
            self.readme,
            r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10 и 3\.4\.11\)",
        )
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.4.11")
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
                         ("3.4.10", "3.4.11", 0), ("3.4.11", "3.4.10", 1), ("3.4.11", "3.4.11", 1)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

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
            self.assertIn("1800", info["items"][2])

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

    def test_rollback_3411_to_3410_to_349_to_348_to_347_to_346_to_345_to_344_to_343_to_342_to_341_to_34_to_33728(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.assertTrue(ru[len("### Как откатить"):].lstrip().startswith("**Откат с 3.4.11 на 3.4.10**"))
        self.assertTrue(en.startswith(" **Rolling back from 3.4.11 to 3.4.10**"))
        ru3410 = ru.index("**Откат с 3.4.10 на 3.4.9**")
        en3410 = en.index("**Rolling back from 3.4.10 to 3.4.9**")
        for sec in (ru[:ru3410], en[:en3410]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("bca56c734cff5516e1ca39bd72ab63c712f497a4c01ad46a0700c3a67491dac7  installer-3.4.10.sh", sec)
        ru347 = ru.index("**Откат с 3.4.7 на 3.4.6**")
        en347 = en.index("**Rolling back from 3.4.7 to 3.4.6**")
        ru348 = ru.index("**Откат с 3.4.8 на 3.4.7**")
        en348 = en.index("**Rolling back from 3.4.8 to 3.4.7**")
        ru349 = ru.index("**Откат с 3.4.9 на 3.4.8**")
        en349 = en.index("**Rolling back from 3.4.9 to 3.4.8**")
        for sec in (ru[ru3410:ru349], en[en3410:en349]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("ed2d190fc66ab3f814bf9dd5531aff2ea00504766f745a1790a9a580b44a337a  installer-3.4.9.sh", sec)
        for sec in (ru[ru349:ru348], en[en349:en348]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("bfdb67871f5fa6635e0d7ded729ece8a99d01889832a3571dceee43bffef66a8  installer-3.4.8.sh", sec)
        for sec in (ru[ru348:ru347], en[en348:en347]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("61267610e0817ca252669349de18af4aec999248d8faed51fbc0d55d09d52bca  installer-3.4.7.sh", sec)
        ru346 = ru.index("**Откат с 3.4.6 на 3.4.5**")
        en346 = en.index("**Rolling back from 3.4.6 to 3.4.5**")
        for sec in (ru[ru347:ru346], en[en347:en346]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("50488492239a5e23822b60af1be7dfe59837c777dfe13879f9285c3c9a4fcca6  installer-3.4.6.sh", sec)
        ru345 = ru.index("**Откат с 3.4.5 на 3.4.4**")
        en345 = en.index("**Rolling back from 3.4.5 to 3.4.4**")
        for sec in (ru[ru346:ru345], en[en346:en345]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("904c7e3759af97024e49eb1c460ef66b18c7ca63a6757df556aa6a5821d1ce54  installer-3.4.5.sh", sec)
            self.assertIn("DoH / DoT", sec)
        ru344 = ru.index("**Откат с 3.4.4 на 3.4.3**")
        en344 = en.index("**Rolling back from 3.4.4 to 3.4.3**")
        for sec in (ru[ru345:ru344], en[en345:en344]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
            self.assertIn("4d488bc1ef5ca41c7a18827deb80f12c875ade03589d1f6ccfe683f8f3f7498b  installer-3.4.4.sh", sec)
        ru343 = ru.index("**Откат с 3.4.3 на 3.4.2**")
        en343 = en.index("**Rolling back from 3.4.3 to 3.4.2**")
        for sec in (ru[ru344:ru343], en[en344:en343]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
        ru342 = ru.index("**Откат с 3.4.2 на 3.4.1**")
        en342 = en.index("**Rolling back from 3.4.2 to 3.4.1**")
        for sec in (ru[ru343:ru342], en[en343:en342]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
        ru341 = ru.index("**Откат с 3.4.1 на 3.4**")
        en341 = en.index("**Rolling back from 3.4.1 to 3.4**")
        for sec in (ru[ru342:ru341], en[en342:en341]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("sha256sum -c -", sec)
        ru34 = ru.index("**Откат с 3.4 на 3.3.7.28**")
        en34 = en.index("**Rolling back from 3.4 to 3.3.7.28**")
        for sec in (ru[ru341:ru34], en[en341:en34]):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
        self.assertNotRegex(en[:en34], r"[А-Яа-яЁё]")
        ru_sec = ru[ru34:ru.index("**Откат с 3.3.7.28")]
        en_sec = en[en34:en.index("**Rolling back from 3.3.7.28")]
        for sec in (ru_sec, en_sec):
            self.assertIn("potap1978/go-all/main/gokaskad/dev/install.sh", sec)
            self.assertIn("--proto-redir =https", sec)
            self.assertIn("kaskadctl fwd del", sec)
            self.assertIn("jq 'del(.forwards[] | select(.to | contains(\":\")))'", sec)
            self.assertIn("kaskad_fwd6", sec)
            self.assertIn("enabled: false", sec)
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en_sec))


if __name__ == "__main__":
    unittest.main()
