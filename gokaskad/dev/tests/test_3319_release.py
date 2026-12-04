"""Kaskad 3.3.7.19 — one release: the exit nodes (NODE-K1, NODE-K2 — goAmnezia Pro / goVLESS on a server abroad over
SSH from Kaskad, CLI and the SSH menu, no panel window yet; the products come from the monorepo's main, REL-3.3.7.19),
IPv6 closed for the AmneziaWG exits (Н-36) and the panel fixes of dev-19 (R-3319-backlog,
REV-3319). One version (3.3.7.19 newer than 3.3.7.18 for the update) and «Что нового» RU / *In English.* tied to what
the code, the catalogs, the menu and MCP say; «Как откатить» 3.3.7.19 → 3.3.7.18 (the nodes, the copy, the IPv6 rules).
The 3.3.7.18 entry keeps its own words (dev-19 had widened them — the widening is 3.3.7.19's)."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import kaskad
from kaskad import backup, cli as kcli, paths
from kaskad.gw import cli_nodes
from kaskad.gw.nodes import flow
from tests import test_33715_release as r15            # the module, not its class: the loader runs it once
from tests.test_3371_release import entry, text

_flat, _bullets, _item, _sh, _cat, _js = r15._flat, r15._bullets, r15._item, r15._sh, r15._cat, r15._js
LANGS = r15.LANGS
# the steps of an installation 3.3.7.19 has (flow.RUNNING of 7ae0cc34); «удаляется с ноды» is 3.3.7.21's — its rollback
RUNNING_3319 = ("check", "transfer", "installing", "binding", "legs")
MCP = json.loads(text("lib/kaskad/mcp/actions.json"))


class Release3319Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.19")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.19")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.3.7.27")       # 3.3.7.21, 3.3.7.22, 3.3.7.23, 3.3.7.24, 3.3.7.25, 3.3.7.26, 3.3.7.27 on top (tests/test_33727_release.py)
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.17, 3\.3\.7\.18, 3\.3\.7\.19, 3\.3\.7\.21, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26 и 3\.3\.7\.27\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){2,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.3.7.27")
        self.assertLess(self.readme.index("**3.3.7.21 — "), self.readme.index("**3.3.7.19 — "))
        self.assertLess(self.readme.index("**3.3.7.19 — "), self.readme.index("*In English.* **3.3.7.19 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.19 — "), self.readme.index("**3.3.7.18 — "))

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.18", "3.3.7.19", 0), ("3.3.7.19", "3.3.7.18", 1), ("3.3.7.19", "3.3.7.19", 1),
                         ("3.3.7.9", "3.3.7.19", 0), ("3.3.7.19", "3.3.8", 0), ("3.3.3", "3.3.7.19", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_ten_items_both_languages(self):
        """The nodes first (what, how to sign in, the installation, managing them), then IPv6 of the AmneziaWG exits,
        then the panel fixes of dev-19."""
        heads = {"ru": ("Ноды выхода.", "Вход на ноду.", "Установка.", "Управление нодами:",
                        "IPv6 не уходит мимо выхода AmneziaWG.", "Итог действия — по свежему списку.",
                        "«Применилось ли» — у большего числа действий.", "Окно «Как подключить…»",
                        "«Настройки» протокола:", "Телефон:"),
                 "en": ("Exit nodes.", "Signing in to the exit node.", "The installation.", "Managing exit nodes:",
                        "IPv6 no longer goes past an AmneziaWG exit.", "The result of an action — by the fresh list.",
                        '"Was it applied" — for more actions.', 'The window "How to connect…"',
                        'The "Settings" of a protocol:', "Phone:")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 10, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw.split("**", 2)[2]), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"[Лл]юд|[Чч]еловек", self.ru_raw), "«Пользователи», not «люди»")
        self.assertIsNone(re.search(r"\b[Pp]eople|\bhumans?\b", self.en_raw), '"Users", not "people"')
        self.assertNotIn("'", self.en_raw)                                  # typographic apostrophes only
        plain = re.sub(r"\b3\.3\.7\.\d+\b|\b\d{2}\.04\b", "", self.e)       # versions are not addresses
        self.assertIsNone(re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|[0-9a-f]{1,4}::|\b[a-z0-9-]+\.(?:ru|com|net)\b",
                                    plain), "an address in the entry")
        # the term: «нода выхода» / "exit node", never a «сервер выхода»
        self.assertNotIn("сервер выхода", self.flat["ru"])
        self.assertNotIn("exit server", self.flat["en"])

    def test_every_command_parses(self):
        """Every command the entry quotes (`kaskadctl gw exit-node …`) and every flag next to it is one kaskadctl
        knows; the four commands and their flags are all named."""
        seen, flags = set(), set()
        for lang in ("ru", "en"):
            for span in re.findall(r"`([^`]+)`", self.raw[lang]):
                words = span.split()
                if words[0].startswith("--"):
                    flags.add(words[0])
                    continue
                if words[0] == "kaskadctl":
                    words = words[1:]
                if words[0] != "gw":
                    continue
                argv = [{"<нода>": "1", "<node>": "1"}.get(w, w) for w in words]
                seen.add(" ".join(words[:3]))
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        kcli.build_parser().parse_args(argv)
                    except SystemExit as e:
                        self.fail("%s: %r (%s)" % (lang, span, e))
        self.assertEqual(seen, {"gw exit-node add", "gw exit-node list", "gw exit-node show", "gw exit-node retry",
                                "gw exit-node del"})
        self.assertEqual(flags, {"--password-stdin", "--accept-terms", "--ref", "--group", "--no-wait", "--keep-exits"})
        sub = {"add": ["--password-stdin", "--accept-terms", "--ref", "test", "--group", "g"],
               "retry": ["1", "--no-wait"], "del": ["1", "--keep-exits"]}
        with contextlib.redirect_stderr(io.StringIO()):
            for cmd, rest in sub.items():
                kcli.build_parser().parse_args(["gw", "exit-node", cmd] + rest)

    # ── the exit nodes ─────────────────────────────────────────────────────────

    def test_what_an_exit_node_needs(self):
        """2 GB, amd64, Ubuntu 24.04 / Debian 12 — the refusals of the check say the same; the menu 17 → 3 has
        «Ноды выхода»; MCP has «gw exit-node add» only as a hidden refusal."""
        part = {"ru": _item(self.raw["ru"], "Нода выхода — ваш сервер"),
                "en": _item(self.raw["en"], "An exit node is your server")}
        need = {"ru": ("2 ГБ", "amd64", "Ubuntu 24.04", "Debian 12"), "en": ("2 GB", "amd64", "Ubuntu 24.04", "Debian 12")}
        for lang in ("ru", "en"):
            cat = _cat(lang, "gw_nodes")
            codes = cat["gw_nodes.code.E_MEM_LOW"] + cat["gw_nodes.code.E_ARCH_UNSUPPORTED"] + \
                cat["gw_nodes.code.E_OS_UNSUPPORTED"]
            for w in need[lang]:
                self.assertIn(w, part[lang], (lang, w))
                self.assertIn(w, codes, (lang, w))
            title = _sh(lang, "gwexit", "GWN_TITLE")
            self.assertIn("17 → 3 → %s" % (dict(LANGS)[lang] % title), part[lang])
            self.assertIn("MCP", part[lang])
        self.assertIn('nodes) echo -e " $((ch+1))) $(t GWX_M_NODES)"', text("install.sh"))
        self.assertIn("gw exit-node add", MCP["hidden"])
        self.assertNotIn("gw exit-node add", MCP["actions"])

    def test_signing_in(self):
        """The fingerprint before the password (asked against the hoster's), the key line for root — 60 minutes,
        removed by Kaskad; then the user kaskad."""
        for lang, words in (("ru", ("хостер", "60 минут", "уберёт её сам")),
                            ("en", ("hoster", "60 minutes", "removes it itself"))):
            cat = _cat(lang, "gw_nodes")
            part = _item(self.raw[lang], "--password-stdin")
            self.assertIn(words[0], cat["gw_nodes.ui.fp_q"])
            self.assertIn(words[1], cat["gw_nodes.ui.root_line"])
            self.assertIn(words[2], cat["gw_nodes.ui.root_line"])
            for w in words:
                self.assertIn(w, part, (lang, w))
            self.assertIn("kaskad", part)

    def test_the_branch_of_the_products(self):
        """The fork takes all products from the monorepo's main regardless of the Kaskad update branch;
        --ref still sets another one. flow.default_ref, the help and the line on the screen say the same."""
        base = tempfile.mkdtemp(prefix="k3319-")
        self.addCleanup(shutil.rmtree, base, True)
        with mock.patch.dict(os.environ, {"KASKAD_ROOT": base}):
            os.makedirs(os.path.dirname(paths.config()))
            for branch in ("main", "test", "dev", "", "k3"):
                with open(paths.config(), "w") as f:
                    f.write('KASKAD_BRANCH="%s"\n' % branch)
                self.assertEqual(flow.default_ref(), "main", branch)
        for lang, rule in (("ru", "goInstaller, goAmnezia и goVLESS всегда берутся из ветки `main` — ветка "
                                 "обновлений Kaskad (в том числе `dev`) на продукты не влияет; другую задаёт `--ref`"),
                           ("en", "goInstaller, goAmnezia and goVLESS always come from `main` — the update branch "
                                  "of Kaskad (including `dev`) does not affect the products; `--ref` sets another one")):
            self.assertIn(rule, self.flat[lang])
            cat = _cat(lang, "gw_nodes")
            self.assertIn("potap1978/go-all", cat["gw_nodes.help.ref"])
            self.assertIn("main", cat["gw_nodes.help.ref"])
            self.assertIn("{ref}", cat["gw_nodes.ui.pkg"])
        self.assertIn('ui.say(tr("gw_nodes.ui.pkg", ref=opts["ref"]))', text("lib/kaskad/gw/nodes/flow.py"))
        self.assertIn('log("pkg", node=nid, iid=iid, ref=opts["ref"])', text("lib/kaskad/gw/nodes/flow.py"))

    def test_managing_and_the_copy(self):
        """The service kaskad-exit-node@…, the copy of the settings carries the records, the key and the
        fingerprint (known_hosts) of each node; the panel entries — once, on the terminal only."""
        self.assertTrue(flow.UNIT.startswith("kaskad-exit-node@"))
        for name in ("key", "key.pub", "known_hosts"):
            self.assertTrue(backup._NODE_FILE.match("n-0123abcd/" + name))
        self.assertTrue(backup.F_NODES.startswith(backup.F_NODES_DIR))
        self.assertIn("printed once, on the terminal only", _flat(cli_nodes.__doc__))
        for lang in ("ru", "en"):
            part = _item(self.raw[lang], "--keep-exits")
            self.assertIn("kaskad-exit-node@…", part)
            self.assertIn(".kbk", part)

    def test_ipv6_of_the_amneziawg_exits(self):
        """Н-36: every leg's mark closed for IPv6 (unreachable), the working legs — by --k3-post-update, no restart."""
        sh = text("install.sh")
        self.assertRegex(sh, r'ip -6 rule add pref "\$\(\(4004 \+ mark - 256\)\)" fwmark "\$mark" unreachable')
        post = sh[sh.index("k3_post_update() {"):]
        self.assertIn("egress_legs_v6_close", post[:post.index("\n}\n")])
        for lang, words in (("ru", ("Выходы VLESS не затронуты", "без перезапуска xray")),
                            ("en", ("VLESS exits are not touched", "without a restart of xray"))):
            part = _item(self.raw[lang], "AmneziaWG")
            for w in words:
                self.assertIn(w, part, (lang, w))

    # ── the panel (dev-19) ─────────────────────────────────────────────────────

    def test_the_panel_words(self):
        for lang, q in LANGS:
            core, kit = _js(lang), _js(lang, "kit-i18n-%s.js")
            applied = kit["kit.appliedCut"].split(":")[0]
            self.assertIn(q % (applied + "…"), self.flat[lang])
            self.assertIn(q % core["pp.addDevice"], self.flat[lang])
            self.assertIn(q % core["ps.chg"], self.flat[lang])
            how = re.sub(r"\s*[«“].*$", "", core["qp.title"])           # «Как подключить «{name}»?» → the words
            self.assertIn(q % (how + "…"), self.flat[lang])
            self.assertIn(q % core["ps.title"].split(":")[0], self.flat[lang])

    def test_what_is_not_promised(self):
        """No later version named, no «в следующем выпуске»; the panel window of the nodes is said as «позже» only."""
        for w in ("3.3.7.20", "3.3.7.21", "3.3.8", "следующ"):
            self.assertNotIn(w, self.flat["ru"])
        for w in ("3.3.7.20", "3.3.7.21", "3.3.8", "next release"):
            self.assertNotIn(w, self.flat["en"])
        self.assertIn("окно в панели будет позже", self.flat["ru"])
        self.assertIn("a panel window comes later", self.flat["en"])

    def test_the_entry_of_3_3_7_18_keeps_its_words(self):
        """dev-19 widened the list of the actions the panel checks inside the 3.3.7.18 entry; 3.3.7.18 checks the
        deletion, the move and the addition of a key only — the rest is the 3.3.7.19 item «Применилось ли»."""
        prev = _flat(entry(self.readme, "3.3.7.18"))
        self.assertIn("перенос или добавление ключа прошло, она так и пишет", prev)
        self.assertIn("when deleting, moving or adding the key went through, it says so", prev)
        self.assertNotIn("добавление или удаление подписки", prev)
        self.assertNotIn("adding or deleting the subscription", prev)


class Rollback3319Test(unittest.TestCase):
    """«Как откатить» 3.3.7.19 → 3.3.7.18 — RU and English: the node in the middle of its installation (the states of
    the catalog), the nodes unseen by the older version, the copy with nodes refused (its own words), the IPv6 rules."""

    def setUp(self):
        readme = text("README.md")
        part = readme[readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.part = {"ru": _flat(ru[ru.index("**Откат с 3.3.7.19 на 3.3.7.18**"):ru.index("**Откат с 3.3.7.18")]),
                     "en": _flat(en[en.index("**Rolling back from 3.3.7.19 to 3.3.7.18**"):
                                    en.index("**Rolling back from 3.3.7.18")])}

    def test_the_steps(self):
        for lang, q in LANGS:
            p = self.part[lang]
            cat = _cat(lang, "gw_nodes")
            for st in RUNNING_3319:
                self.assertIn(q % cat["gw_nodes.state.%s" % st], p, (lang, st))
            self.assertIn("`kaskadctl gw exit-node del <%s> --keep-exits`" % {"ru": "нода", "en": "node"}[lang], p)
            refused = _cat(lang, "backup")["backup.err.foreign_file"].replace("{rel}", "…")
            self.assertIn(q % refused.rstrip("."), p, lang)
            for w in ("`ip -6 rule`", "`fwmark`", "`unreachable`", ".kbk"):
                self.assertIn(w, p, (lang, w))

    def test_the_copy_with_nodes_is_refused_by_3_3_7_18(self):
        """What the step says is what 3.3.7.18 does: a file of the nodes is not one it knows."""
        old = subprocess.run(["git", "show", "dev-19:lib/kaskad/backup.py"], capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        if old.returncode != 0:
            self.skipTest("no branch dev-19 here")
        self.assertNotIn("nodes", old.stdout.split("def _known(rel):", 1)[1].split("\ndef ", 1)[0])
        self.assertIn('raise KaskadError(tr("backup.err.foreign_file"', old.stdout)


if __name__ == "__main__":
    unittest.main()
