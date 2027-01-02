"""Kaskad 3.3.7.22 — the bug fixes of 3.3.7.21 and five more video hints of the wizard (owner 14.11: one release —
the fixes and the videos Q4–Q8). Two branches: dev-22-ui (the exit node installs goAmnezia pro and goVLESS by default, the warning when the
Kaskad server has no IPv6, the leftover DNS records the wizard names; review 22a: the CLI domain choice, the CLI
«Только IPv4» question, the phone warning) and dev-22-core (the GitHub key never follows a redirect to another
origin or to http — ghkey and the four keyed curls of install.sh; the probe traffic counted once across a rollback; a
schema error of metrics.db skipped instead of retried every round). One version (3.3.7.22 newer than 3.3.7.21 for the
update), «Что нового» RU / *In English.* tied to what the code, the catalogs and the panel say, and «Как откатить»
3.3.7.22 → 3.3.7.21 by the commit of 3.3.7.21 (no git — that part is skipped). The entry of 3.3.7.21 keeps the words
it was released with (its 16 items: tests/test_33721_release.py)."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import os
import re
import shutil
import sqlite3
import subprocess
import unittest

import kaskad
from kaskad import ghkey
from kaskad.gw import collect, metrics
from kaskad.i18n import tr
from tests import test_33715_release as r15            # the module, not its class: the loader runs it once
from tests.test_3371_release import entry, text

_flat, _bullets, _item, _cat, _js = r15._flat, r15._bullets, r15._item, r15._cat, r15._js
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV21 = "faeb14471ad436f13ca54cd47180e2db2c13fb23"        # Kaskad 3.3.7.21 as released to test


def _git(*args):
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO, ".git")) and \
            not os.path.isfile(os.path.join(REPO, ".git")):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


class Release33722Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.22")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.22")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.19, 3\.3\.7\.21, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.23 — "), self.readme.index("**3.3.7.22 — "))
        self.assertLess(self.readme.index("**3.3.7.22 — "), self.readme.index("*In English.* **3.3.7.22 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.22 — "), self.readme.index("**3.3.7.21 — "))

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.21", "3.3.7.22", 0), ("3.3.7.19", "3.3.7.22", 0), ("3.3.7.22", "3.3.7.21", 1),
                         ("3.3.7.22", "3.3.7.22", 1), ("3.3.7.9", "3.3.7.22", 0), ("3.3.7.22", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_seven_items_both_languages(self):
        heads = {"ru": ("Нода выхода — сразу два продукта.", "У сервера Kaskad нет IPv6.",
                        "Мастер, «Домен и сайт»: лишняя запись DNS названа сразу.", "Ключ GitHub — надёжнее.",
                        "Трафик проверок выходов — без двойного счёта.", "Ошибки базы статистики не повторяются без конца.",
                        "Ещё пять видео-подсказок в мастере «Быстрый старт»"),
                 "en": ("An exit node gets two products at once.", "The Kaskad server without IPv6.",
                        'The wizard, "Domain and site": a leftover DNS record is named at once.', "The GitHub key — safer.",
                        "The probe traffic of the exits — counted once.", "Database errors are not retried forever.",
                        "Five more video hints in the Quick Start wizard")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 7, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:                                  # nothing promised for a later release
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))

    def test_video_hints(self):
        # the titles and the stages are the ones of the manifest and of the wizard; the «Готово» of the node only
        from kaskad.panel import media
        from kaskad.setup import product
        m = media.load()
        new = [c for c in m.clips if c.id in ("q4", "q5", "q6", "q7", "q8")]
        self.assertEqual([(c.id, c.stage, c.modes) for c in new],
                         [("q4", "domain", ()), ("q5", "forward", ()), ("q6", "exits", ()), ("q7", "extras", ()),
                          ("q8", "done", ("node",))])
        for lang in ("ru", "en"):
            it = self.item(lang, "Ещё пять видео-подсказок", "Five more video hints")
            q = "«%s» — «%s»" if lang == "ru" else '"%s" — "%s"'
            for c in new:
                self.assertIn(q % (tr(product.STAGES[c.stage][0], lang), c.title[lang]), it)
            # плашки вместо кнопки «▶ Видео» (владелец 14.11), красные «как на YouTube» по сетке карточек этапа;
            # телефон и планшет — во весь экран (vid.js openGeo)
            for w in (("плашка под заголовком", "YouTube", "по сетке карточек этапа", "во весь экран") if lang == "ru" else
                      ("a plaque under the title", "YouTube", "the grid of the stage cards", "full screen")):
                self.assertIn(w, it)
            self.assertNotIn("vid.watch", _js(lang, "setup/setup-i18n-%s.js"))

    # ── each item said as the product says it ─────────────────────────────────

    def test_two_products(self):
        for lang in ("ru", "en"):
            it = self.item(lang, "Нода выхода — сразу два продукта.", "An exit node gets two products at once.")
            nw = _js(lang, "pages/nodes-i18n-%s.js")
            self.assertIn(nw["nw.noDomain"], it)
            self.assertIn(tr("gw_nodes.ui.product_q", lang), it)
            self.assertIn(tr("gw_nodes.ui.product_both", lang).split(":")[0], it)        # «Оба» / "Both"
            self.assertIn("1) %s 2) %s" % (tr("gw_nodes.ui.no_domain_enter", lang),
                                           tr("gw_nodes.ui.no_domain_gv", lang).split(" — ")[0]), it)
            self.assertIn(nw["nw.gvLiteNow"].split(", ", 1)[1], it)       # why Reality is the fallback, the same words
            self.assertIn("kaskadctl gw exit-node add", it)
        # the window chooses both (freePick of an empty node), the CLI by Enter too (tests/test_22a_ui.py)
        nodes = text("lib/kaskad/panel/static/pages/nodes.js")
        self.assertIn("choice: { products: freeProducts({})", nodes)

    def test_no_ipv6(self):
        for lang in ("ru", "en"):
            it = self.item(lang, "У сервера Kaskad нет IPv6.", "The Kaskad server without IPv6.")
            self.assertIn(_js(lang, "pages/nodes-i18n-%s.js")["nw.k6Only4"], it)
            self.assertIn("1) %s 2) %s" % (tr("gw_nodes.ui.fam_46", lang).split(" — ")[0], tr("gw_nodes.ui.fam_4", lang)), it)
        self.assertNotIn("--family", tr("gw_nodes.ui.kaskad_no_v6", "ru"))

    def test_dns(self):
        for lang in ("ru", "en"):
            it = self.item(lang, "Мастер, «Домен и сайт»", 'The wizard, "Domain and site"')   # the video item names it too
            qs = _js(lang, "setup/setup-i18n-%s.js")
            self.assertIn(qs["dm.waitT"].rstrip("."), it)
            self.assertNotIn({"ru": "измен", "en": "change it"}[lang], it)        # review 22a п. 6: delete only
            self.assertNotIn({"ru": "измените", "en": "change it"}[lang], qs["dm.partialB"])

    def test_github_key(self):
        for lang in ("ru", "en"):
            self.item(lang, "Ключ GitHub — надёжнее.", "The GitHub key — safer.")
        self.assertIsNone(ghkey._origin("https://evil.example@raw.githubusercontent.com/x"))
        self.assertNotEqual(ghkey._origin("http://raw.githubusercontent.com/x"), ghkey._origin("https://raw.githubusercontent.com/x"))
        self.assertNotEqual(ghkey._origin("https://raw.githubusercontent.com:8443/x"), ghkey._origin("https://raw.githubusercontent.com/x"))
        # «Так же — установщик и меню 11»: every curl that sends the key follows redirects only to https
        sh = text("install.sh")
        keyed = [ln for ln in sh.splitlines() if re.search(r"^\s*(?:\w+=\$\()?curl\b.*--config", ln)]
        self.assertEqual(len(keyed), 4, keyed)
        for ln in keyed:
            self.assertIn("--proto-redir =https", ln)
        # review 3.3.7.22 F5: the README / DOCS commands that send the key (install, rollback) — the same
        readme = [ln for f in ("README.md", "DOCS.md") for ln in text(f).splitlines() if re.search(r"\bcurl -\w+ .*Authorization: token .*https://", ln)]
        self.assertGreaterEqual(len(readme), 8, readme)
        for ln in readme:
            self.assertIn("--proto-redir =https", ln)

    def test_probe_traffic_and_database(self):
        for lang in ("ru", "en"):
            self.item(lang, "Трафик проверок выходов — без двойного счёта.", "The probe traffic of the exits — counted once.")
            self.item(lang, "Ошибки базы статистики не повторяются без конца.", "Database errors are not retried forever.")
        self.assertIn("seen = _probe_seen(w, new)", text("lib/kaskad/gw/collect.py"))       # used by _probe_history
        self.assertTrue(callable(collect._probe_seen))
        self.assertTrue(metrics._schema_failure(sqlite3.OperationalError("no such table: speed")))
        self.assertFalse(metrics._schema_failure(sqlite3.OperationalError("database is locked")))
        self.assertTrue(os.path.isfile(os.path.join(REPO, "tests", "gw", "test_probe_history_migrate.py")))  # old -> new

    # ── «Как откатить» 3.3.7.22 → 3.3.7.21 ─────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.assertLess(ru.index("**Откат с 3.3.7.22 на 3.3.7.21**"), ru.index("**Откат с 3.3.7.21 на 3.3.7.19**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.22 to 3.3.7.21**"), en.index("**Rolling back from 3.3.7.21 to 3.3.7.19**"))
        for lang, raw, a, b in (("ru", ru, "**Откат с 3.3.7.22", "**Откат с 3.3.7.21"),
                                ("en", en, "**Rolling back from 3.3.7.22", "**Rolling back from 3.3.7.21")):
            p = _flat(raw[raw.index(a):raw.index(b)])
            self.assertIn("kaskad-pro/%s/install.sh" % REV21, p, lang)
            self.assertIn("3.3.7.22", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
        # the claims on the code of 3.3.7.21 itself: its version, one product in the window, no «no IPv6» question
        ver = _git("show", REV21 + ":lib/kaskad/__init__.py")
        if ver is None:
            self.skipTest("no git or no commit %s" % REV21[:8])
        self.assertIn('__version__ = "3.3.7.21"', ver)
        self.assertIn('choice: { products: ["goamnezia"]', _git("show", REV21 + ":lib/kaskad/panel/static/pages/nodes.js") or "")
        flow21 = _git("show", REV21 + ":lib/kaskad/gw/nodes/flow.py") or ""
        self.assertNotIn("kaskad_no_v6", flow21)
        # nothing 3.3.7.22 writes that 3.3.7.21 would not read: no new key of a node record, a task or the meta of
        # metrics.db between the two (the rollback has no steps)
        diff = _git("diff", REV21, "--", "lib/kaskad/gw/nodes/store.py", "lib/kaskad/gw/metrics.py") or ""
        self.assertNotRegex(diff, r"(?m)^\+.*(CREATE TABLE|ALTER TABLE|meta\.\w+\s*=|\"schema\":)")


if __name__ == "__main__":
    unittest.main()
