"""Kaskad 3.3.7.23 — the «Scheme» tells the truth (the cards of the exit groups, the levels, the traffic of each line,
the collector's moves seen at once, the labels between the columns, «no answer», the protocol over the exit, the
domestic exits), «с ЧЧ:ММ» of the last step outlives a restart (pins.json keeps ``last_since``), the full exit names in
«Exits › Groups», the node window and the wizard keep what is typed, the taller device row of «Users». One version
(3.3.7.23 newer than 3.3.7.22 for the update), «Что нового» RU / *In English.* tied to what the panel says, and «Как
откатить» 3.3.7.23 → 3.3.7.22 by the commit of 3.3.7.22: the pins.json 3.3.7.23 writes is read by the code of
3.3.7.22 itself (no git — that part is skipped)."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import json
import os
import re
import shutil
import subprocess
import types
import unittest

import kaskad
from kaskad.gw import collect, pins
from tests import test_33715_release as r15            # the module, not its class: the loader runs it once
from tests.test_3371_release import entry, text

_flat, _bullets, _item = r15._flat, r15._bullets, r15._item
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV22 = "8368714bbeaa3f278231ffba2e7a8af1a664d951"        # Kaskad 3.3.7.22 as released to test


def _git(*args):
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO, ".git")) and \
            not os.path.isfile(os.path.join(REPO, ".git")):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _graph(lang):
    """graph-i18n-<lang>.js: 'key': 'value' (single quotes, unlike the i18n of the pages)."""
    return dict(re.findall(r"(?m)^\s*'([^']+)':\s*'((?:[^'\\]|\\.)*)'", text("lib/kaskad/panel/static/graph-i18n-%s.js" % lang)))


def _fill(s, **kw):
    for k, v in kw.items():
        s = s.replace("{%s}" % k, str(v))
    return s


class Release33723Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.23")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.23")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.21, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.24 — "), self.readme.index("**3.3.7.23 — "))
        self.assertLess(self.readme.index("**3.3.7.23 — "), self.readme.index("*In English.* **3.3.7.23 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.23 — "), self.readme.index("**3.3.7.22 — "))
        for w in ("Черновик", "черновик", "Draft", "(draft)", "номер ставит координатор"):   # the draft marks are gone
            self.assertNotIn(w, self.e, w)

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.22", "3.3.7.23", 0), ("3.3.7.21", "3.3.7.23", 0), ("3.3.7.23", "3.3.7.22", 1),
                         ("3.3.7.23", "3.3.7.23", 1), ("3.3.7.9", "3.3.7.23", 0), ("3.3.7.23", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_eleven_items_both_languages(self):
        heads = {"ru": ("Группы выходов на «Схеме».", "Уровни в карточке группы.", "Трафик у линий и карточек.",
                        "Сборщик переставил устройство", "Схема читается с первого взгляда:",
                        "Выход ещё «работает», но последние проверки без ответа", "На телефоне путь устройства",
                        "Время «с ЧЧ:ММ» у группы на последнем шаге", "«Выходы › Группы»: имена выходов",
                        "Окно «Добавить ноду выхода» и мастер", "«Пользователи», вид «Средне»:"),
                 "en": ("Exit groups on the «Scheme».", "Levels in a group card.", "Traffic on lines and cards.",
                        "The collector moved a device", "The scheme reads at first sight:",
                        "An exit still «working» whose last checks got no answer", "On the phone the device path",
                        "«since HH:MM» of a group on its last step", "«Exits › Groups»: exit names",
                        "The «Add exit node» window and the wizard", "«Users», «Medium» view:")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 11, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:                                  # nothing promised for a later release
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))

    # ── each item said as the scheme says it ──────────────────────────────────

    def test_the_scheme_words(self):
        for lang in ("ru", "en"):
            g = _graph(lang)
            it = self.item(lang, "Группы выходов на «Схеме».", "Exit groups on the «Scheme».")
            self.assertIn(_fill(g["graph.pool.alive"], n="N", m="M"), it)                 # «работают N из M»
            it = self.item(lang, "Уровни в карточке группы.", "Levels in a group card.")
            self.assertIn("«%s»" % g["graph.group.nowLevel"], it)                        # «сейчас» / «now»
            it = self.item(lang, "Трафик у линий и карточек.", "Traffic on lines and cards.")
            self.assertIn("«%s»" % _fill(g["graph.edge.devsOn"], n=3, m=5), it)         # the bundle
            it = self.item(lang, "Схема читается с первого взгляда:", "The scheme reads at first sight:")
            self.assertIn("«%s»" % g["graph.layout"], it)                                # «Выровнять» / «Arrange»
            it = self.item(lang, "Выход ещё «работает»", "An exit still «working»")
            self.assertIn("«%s»" % _fill(g["graph.exit.noAnswer"], n=1, m=2), it)
            self.assertIn("«%s»" % _fill(g["graph.kpi.exitsRuOnly"], n=1, m=2).split(": ", 1)[1], it)
            for k in ("graph.exit.kind.xray", "graph.exit.kind.wg"):                      # «Выход · VLESS» … «WireGuard»
                self.assertIn(g[k].split(" · ")[1], it)
        self.assertIn("var READABLE = 0.62;", text("lib/kaskad/panel/static/graph.js"))   # «не мельче 62%»
        for lang, w in (("ru", "не мельче 62%"), ("en", "not below 62%")):
            self.assertIn(w, self.flat[lang])

    def test_device_hint_action_first(self):
        # review 3.3.7.23: the hint of a device row says what to do first (app.js psDevWait, tests/test_users_hint_rows.py)
        for lang in ("ru", "en"):
            it = self.item(lang, "«Пользователи», вид «Средне»:", "«Users», «Medium» view:")
            act = r15._js(lang)["ps.devAgainHard"]
            self.assertIn("«%s: WireGuard, AmneziaWG 2.0»" % act, it)
            # review 3.3.7.23 (f): the soft hint as the panel says it; the wide view does not promise the whole reason
            self.assertIn("«%s»" % r15._js(lang)["ps.waitSoft"], it)
            self.assertIn({"ru": "когда протоколов три, причина ещё может обрезаться — полный текст при наведении",
                           "en": "with three protocols the reason may still be cut — the full text is in the tooltip"}[lang], it)

    def test_last_step_since_kept(self):
        for lang in ("ru", "en"):
            self.item(lang, "Время «с ЧЧ:ММ» у группы на последнем шаге", "«since HH:MM» of a group on its last step")
        d = {"groups": {"g1": {"pins": {}, "tier_good_since": {}, "active_tier": None, "last_step": "direct",
                               "last_since": 1700000000, "told_tier": None},
                        "g2": {"pins": {}, "last_step": None, "last_since": 1700000000}}}
        doc = collect._pins_doc(d)
        self.assertEqual(doc["groups"]["g1"]["last_since"], 1700000000)       # the step and its time — kept
        self.assertNotIn("last_since", doc["groups"]["g2"])                     # no step — no time
        self.assertEqual(pins.normalize(doc, 1700000500)["groups"]["g1"]["last_since"], 1700000000)

    # ── «Как откатить» 3.3.7.23 → 3.3.7.22 ─────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.assertLess(ru.index("**Откат с 3.3.7.23 на 3.3.7.22**"), ru.index("**Откат с 3.3.7.22 на 3.3.7.21**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.23 to 3.3.7.22**"), en.index("**Rolling back from 3.3.7.22 to 3.3.7.21**"))
        for lang, raw, a, b, f in (("ru", ru, "**Откат с 3.3.7.23", "**Откат с 3.3.7.22", "файле закреплений"),
                                   ("en", en, "**Rolling back from 3.3.7.23", "**Rolling back from 3.3.7.22", "pins file")):
            p = _flat(raw[raw.index(a):raw.index(b)])
            self.assertIn("kaskad-pro/%s/install.sh" % REV22, p, lang)
            self.assertIn("--proto-redir =https", p, lang)                                 # review 3.3.7.22 F5
            self.assertIn("3.3.7.23", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
            self.assertIn(f, p, lang)

    def test_rollback_reads_the_pins_of_3_3_7_23(self):
        """«Новое поле времени шага в файле закреплений 3.3.7.22 просто не читает»: the pins.json 3.3.7.23 writes,
        read by the pins.py of 3.3.7.22 itself — no error, the same decision, ``last_since`` dropped; and the file
        3.3.7.22 writes back — read by 3.3.7.23 without ``last_since`` (the first tick takes its own time)."""
        src = _git("show", REV22 + ":lib/kaskad/gw/pins.py")
        if src is None:
            self.skipTest("no git or no commit %s" % REV22[:8])
        self.assertIn('__version__ = "3.3.7.22"', _git("show", REV22 + ":lib/kaskad/__init__.py") or "")
        old = types.ModuleType("kaskad.gw._pins_33722")
        old.__package__, old.__file__ = "kaskad.gw", "pins.py@" + REV22[:8]
        exec(compile(src, old.__file__, "exec"), old.__dict__)                 # its own imports: kaskad.paths, …
        self.assertEqual(old.VERSION, pins.VERSION)
        now = 1700000500
        d = {"groups": {"main": {"pins": {"d1": {"exit": "gx-a", "tier": "t1", "since": now - 100, "why": "failover"}},
                                 "tier_good_since": {"t1": now - 400}, "active_tier": "t1", "last_step": "direct",
                                 "last_since": now - 300, "told_tier": "t1"}},
             "gw_all": None}
        doc = json.loads(json.dumps(collect._pins_doc(d)))                     # what 3.3.7.23 writes, as on disk
        self.assertEqual(doc["groups"]["main"]["last_since"], now - 300)
        new22 = old.normalize(doc, now)
        new23 = pins.normalize(doc, now)
        self.assertNotIn("last_since", new22["groups"]["main"])
        self.assertEqual(new23["groups"]["main"]["last_since"], now - 300)
        self.assertEqual(old.decision_key(new22), pins.decision_key(new23))
        self.assertEqual(dict((k, v) for k, v in new23["groups"]["main"].items() if k != "last_since"),
                         new22["groups"]["main"])
        back = pins.normalize(json.loads(json.dumps(new22)), now)               # 3.3.7.22 wrote it, 3.3.7.23 reads it
        self.assertNotIn("last_since", back["groups"]["main"])
        self.assertEqual(pins.decision_key(back), pins.decision_key(new23))
        # nothing else 3.3.7.23 writes that 3.3.7.22 would not read: no new key of a node record or of metrics.db
        diff = _git("diff", REV22, "--", "lib/kaskad/gw/nodes/store.py", "lib/kaskad/gw/metrics.py") or ""
        self.assertNotRegex(diff, r"(?m)^\+.*(CREATE TABLE|ALTER TABLE|meta\.\w+\s*=|\"schema\":)")


if __name__ == "__main__":
    unittest.main()
