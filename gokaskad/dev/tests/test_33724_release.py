"""Kaskad 3.3.7.24 — «Блок» cuts the connections already open (LV8: conntrack after the new table; the gateway's xray
restarted when a change of the owner leaves a device of VLESS, SOCKS5 or Hysteria2 without an exit; TrustTunnel as
before) and the small fixes of the backlog («Схема», the refusal «нода уже добавлена» by name, the eye of «Адрес», the
node mark of the header, the wizard on a phone, «Exit exit»). One version (3.3.7.24 newer than 3.3.7.23 for the
update), «Что нового» RU / *In English.* tied to what the panel says, and «Как откатить» 3.3.7.24 → 3.3.7.23 by the
commit of 3.3.7.23: what 3.3.7.24 writes — pins.json, xmarks.json (now freed by the collector too), the refusal of a
node with its name — is read by the code of 3.3.7.23 itself; no new file, table, nft object or field (no git — those
parts are skipped)."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import json
import os
import re
import shutil
import subprocess
import types
import unittest
from unittest import mock

import kaskad
from kaskad.gw import collect, pins, xcount
from tests import test_33715_release as r15            # the modules, not their classes: the loader runs them once
from tests import test_33723_release as r23
from tests.gw import test_xcount_slots as xs
from tests.test_3371_release import entry, text

_flat, _bullets, _item = r15._flat, r15._bullets, r15._item
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV23 = "3096b743430c63a38c5c95acee1ef88672f51cb0"        # Kaskad 3.3.7.23 as released to test
NID = "n-c9a5bfac"


def _git(*args):
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO, ".git")) and \
            not os.path.isfile(os.path.join(REPO, ".git")):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _old(case, name):
    """lib/kaskad/gw/<name>.py of 3.3.7.23 itself (git show), a module of the package kaskad.gw (its own imports: the
    kaskad of now) — or the test skipped without git or the commit."""
    src = _git("show", REV23 + ":lib/kaskad/gw/%s.py" % name)
    if src is None:
        case.skipTest("no git or no commit %s" % REV23[:8])
    case.assertIn('__version__ = "3.3.7.23"', _git("show", REV23 + ":lib/kaskad/__init__.py") or "")
    old = types.ModuleType("kaskad.gw._%s_33723" % name)
    old.__package__, old.__file__ = "kaskad.gw", "%s.py@%s" % (name, REV23[:8])
    exec(compile(src, old.__file__, "exec"), old.__dict__)
    return old


class Release33724Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.24")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.24")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.25 — "), self.readme.index("**3.3.7.24 — "))
        self.assertLess(self.readme.index("**3.3.7.24 — "), self.readme.index("*In English.* **3.3.7.24 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.24 — "), self.readme.index("**3.3.7.23 — "))
        self.assertEqual(self.readme.count("**3.3.7.24 — "), 2)                  # one entry: RU and its *In English.*
        for w in ("Черновик", "черновик", "Draft", "draft", "номер ставит координатор", "TODO", "XXX"):
            self.assertNotIn(w, self.e, w)                                        # the draft marks are gone

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.23", "3.3.7.24", 0), ("3.3.7.22", "3.3.7.24", 0), ("3.3.7.24", "3.3.7.23", 1),
                         ("3.3.7.24", "3.3.7.24", 1), ("3.3.7.9", "3.3.7.24", 0), ("3.3.7.24", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_ten_items_both_languages(self):
        heads = {"ru": ("Устройство или пользователь ушли в «Блок»", "VLESS, SOCKS5 и Hysteria2:",
                        "TrustTunnel — исключение", "«Схема»: скорость чуть меньше 1 Мбит/с",
                        "«Схема»: маршрут в удалённый выход или группу", "Отказ «нода выхода уже добавлена»",
                        "«Выходы › Все выходы» в режиме стрима:", "Метка ноды выхода в шапке",
                        "Мастер, «Готово» на телефоне:", "Английские тексты добавления ноды выхода:"),
                 "en": ("A device or user put to «Block»", "VLESS, SOCKS5 and Hysteria2:",
                        "TrustTunnel is an exception", "«Scheme»: a rate just under 1 Mbit/s",
                        "«Scheme»: a route to a deleted exit or group", "The refusal «exit node already added»",
                        "«Exits › All exits» in stream mode:", "The exit node mark in the header",
                        "The wizard, «Done» on a phone:", "English texts of adding an exit node:")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 10, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:                                  # nothing promised for a later release
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))

    # ── the items said as the panel says them ─────────────────────────────────

    def test_the_panel_words(self):
        for lang in ("ru", "en"):
            g = r23._graph(lang)
            it = self.item(lang, "«Схема»: маршрут в удалённый выход", "«Scheme»: a route to a deleted exit")
            self.assertIn("«%s» («%s»)" % (g["graph.exitGone"], g["graph.groupGone"]), it)
            # the device card (app.js pp.noExitXray) and the answer of a restart (gw_xray.cut_note_group)
            card = r15._js(lang)["pp.noExitXray"]
            note = r15._cat(lang, "gw_xray")["gw_xray.cut_note_group"]
            it = self.item(lang, "VLESS, SOCKS5 и Hysteria2:", "VLESS, SOCKS5 and Hysteria2:")
            for w in {"ru": ("могут дожить до переподключения", "на пару секунд"),
                      "en": ("may live on until the app reconnects", "for a couple of seconds")}[lang]:
                self.assertIn(w, it, (lang, w))
                self.assertIn(w, card if w.startswith(("могут", "may")) else note, (lang, w))
            self.assertIn("VLESS, SOCKS5", note)
        # the refusal names the node: no «({node})» left in its words but the CLI's command
        for lang in ("ru", "en"):
            cat = r15._cat(lang, "gw_nodes")
            for k in ("gw_nodes.code.E_NODE_PRESENT", "gw_nodes.code.E_NODE_PRESENT.same"):
                self.assertIn("{name}", cat[k], (lang, k))
                self.assertNotIn("{node}", cat[k], (lang, k))

    # ── «Как откатить» 3.3.7.24 → 3.3.7.23 ─────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        # 3.3.7.25 on top (tests/test_33725_release.py): 3.3.7.25 -> 3.3.7.24 first, then this one
        self.assertLess(ru.index("**Откат с 3.3.7.25 на 3.3.7.24**"), ru.index("**Откат с 3.3.7.24 на 3.3.7.23**"))
        self.assertLess(ru.index("**Откат с 3.3.7.24 на 3.3.7.23**"), ru.index("**Откат с 3.3.7.23 на 3.3.7.22**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.25 to 3.3.7.24**"),
                        en.index("**Rolling back from 3.3.7.24 to 3.3.7.23**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.24 to 3.3.7.23**"),
                        en.index("**Rolling back from 3.3.7.23 to 3.3.7.22**"))
        for lang, raw, a, b, words in (
                ("ru", ru, "**Откат с 3.3.7.24", "**Откат с 3.3.7.23",
                 ("шагов нет", "данные и настройки те же", "«Блок» снова не обрывает уже открытые соединения",
                  "мелкие правки")),
                ("en", en, "**Rolling back from 3.3.7.24", "**Rolling back from 3.3.7.23",
                 ("no steps", "the data and the settings are the same",
                  "«Block» no longer cuts the connections already open", "small fixes"))):
            p = _flat(raw[raw.index(a):raw.index(b)])
            self.assertIn("kaskad-pro/%s/install.sh" % REV23, p, lang)
            self.assertIn("--proto-redir =https", p, lang)                                 # review 3.3.7.22 F5
            self.assertIn("3.3.7.24", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
            self.assertEqual(p.count("```bash"), 1, lang)
            for w in words:
                self.assertIn(w, p, (lang, w))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en[:en.index("**Rolling back from 3.3.7.23")]))

    # ── what 3.3.7.24 writes, read by 3.3.7.23 ────────────────────────────────

    def test_rollback_reads_the_pins_of_3_3_7_24(self):
        """pins.json (and traffic.json, of the same module): the file 3.3.7.24 writes, read by the pins.py of 3.3.7.23
        itself — the same document, the same decision."""
        old = _old(self, "pins")
        self.assertEqual(old.VERSION, pins.VERSION)
        now = 1700000500
        d = {"groups": {"main": {"pins": {"d1": {"exit": "gx-a", "tier": "t1", "since": now - 100, "why": "failover"}},
                                 "tier_good_since": {"t1": now - 400}, "active_tier": "t1", "last_step": "direct",
                                 "last_since": now - 300, "told_tier": "t1"}},
             "gw_all": None}
        doc = json.loads(json.dumps(collect._pins_doc(d)))                     # what 3.3.7.24 writes, as on disk
        self.assertEqual(old.normalize(doc, now), pins.normalize(doc, now))
        self.assertEqual(old.decision_key(old.normalize(doc, now)), pins.decision_key(pins.normalize(doc, now)))

    def test_rollback_reads_the_node_refusal_of_3_3_7_24(self):
        """The refusal «нода уже добавлена» 3.3.7.24 records carries the node's name now; the words of 3.3.7.23 take
        {host} and {node} from it — both still there (none said «?»)."""
        cats = dict((lang, _git("show", REV23 + ":lib/kaskad/i18n/catalog/%s/gw_nodes.json" % lang))
                    for lang in ("ru", "en"))
        if None in cats.values():
            self.skipTest("no git or no commit %s" % REV23[:8])
        from kaskad.gw.nodes import flow, store
        rec = {"id": NID, "host": "192.0.2.10", "name": "Вена", "state": "ready", "enrolled": True,
               "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}]}
        details = []
        with mock.patch.object(store, "load", lambda: {"nodes": [dict(rec)]}):
            with self.assertRaises(flow.NodeError) as cm:
                flow._same_host("192.0.2.10", ["govless"])
            details.append(cm.exception.detail)
            with self.assertRaises(flow.NodeError) as cm:
                flow._holder({}, {"who": {"nid": NID}}, None, "n-00000000", "iid", "192.0.2.11")
            details.append(cm.exception.detail)
        for d in details:
            self.assertEqual(d.get("name"), "Вена")
        for lang, raw in cats.items():
            cat = json.loads(raw)
            keys = [k for k in cat if k.startswith("gw_nodes.code.E_NODE_PRESENT")]
            self.assertTrue(keys, lang)
            for k in keys:
                for d in details:
                    need = set(re.findall(r"\{([a-z_]+)\}", cat[k]))
                    self.assertLessEqual(need, set(d), (lang, k))

    def test_nothing_else_new_on_disk(self):
        """No new file, table of metrics.db, nft table, chain, set, map or counter of the gateway, no new name of
        gw_*: the only new write is the xmarks.json of ``xcount.free_gone`` (its format — ``_slots_doc`` of
        ``assign``, read by 3.3.7.23 below). The diff from 3.3.7.23 is read while the tree is 3.3.7.24."""
        if kaskad.__version__ != "3.3.7.24":
            self.skipTest("a later release: its own test reads its diff")
        diff = _git("diff", REV23, "--", "lib/kaskad")
        if diff is None:
            self.skipTest("no git or no commit %s" % REV23[:8])
        new = re.compile(r"CREATE TABLE|ALTER TABLE|\b(add|create) (table|chain|set|map|counter)\b"
                         r"|^\s*[A-Z_]+\s*=\s*\"gw_|\"[\w.-]+\.(json|db|nft|conf)\"|atomic_write\(|open\([^)]*['\"]w")
        added = [ln[1:].strip() for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
        self.assertEqual([ln for ln in added if new.search(ln)],
                         ["util.atomic_write(slots_path(), util.json_text(_slots_doc(slots, held)), 0o600)"])


class RollbackXmarksTest(xs.SlotsCase):
    """xmarks.json: 3.3.7.24's collector frees the held marks of an xray gone every round (``free_gone``) and writes
    the file; 3.3.7.23 reads it as its own — the same slots and held marks, and writes it back the same."""

    def test_rollback_reads_the_xmarks_of_3_3_7_24(self):
        old = _old(self, "xcount")
        self.assertEqual((old.SLOTS_NAME, old.SLOTS_V), (xcount.SLOTS_NAME, xcount.SLOTS_V))
        m = self.assign(xs.A, xs.B, xs.C)
        self.assign(xs.B, xs.C)                                             # A deleted while xray runs: held
        self.restart()
        d = self.assign(xs.B, xs.C, xs.D, runner=None)[xs.D]                # the panel saw D first, no runner
        self.assign(xs.B, xs.D)                                             # C deleted while the new xray runs: held
        self.assertEqual(sorted(self.doc()["held"]), sorted("0x%03x" % m[i] for i in (xs.A, xs.C)))
        self.assertEqual(xcount.free_gone(self.r, xcount.Mem(), 1000.0), [m[xs.A]])  # 3.3.7.24 wrote the file
        on_disk = self.doc()
        self.assertEqual(list(on_disk["held"]), ["0x%03x" % m[xs.C]])        # the xray that holds it still runs
        self.assertEqual(on_disk["slots"], {xs.B: m[xs.B], xs.D: d})
        got23, got24 = old._load_slots(), xcount._load_slots()
        self.assertEqual(got23, got24)
        self.assertFalse(got23[2])                                          # not «lost»: a file of its own
        self.assertEqual(json.loads(json.dumps(old._slots_doc(got23[0], got23[1]))), on_disk)


if __name__ == "__main__":
    unittest.main()
