"""Kaskad 3.3.7.21 — one release for the branch test (3.3.7.20 was in dev only, never in test: the users of test go
3.3.7.19 → 3.3.7.21, so there is no entry, header version or rollback of 3.3.7.20). Its steps: the panel window
«Добавить ноду выхода», the node the first way in the panel and the wizard (NODE-W1, NODE-WZ, NODE-PRIMARY); giving
and deleting an exit of a node with its AmneziaWG profile, deleting a node two ways with the honest end, taking every
profile of a product already there (NODE-U1, Н-75 … Н-78, Н-87, Н-92); the node as a tree of «Все выходы» with its
name and tags (NODE-W5); the false alarms gone — the certificates, the TCP retransmits, the clock, xray without devices
(ALERT-1); the activity of SOCKS5 (Н-85); «Торрент-трекеры и раздачи» (TORRENT-1: the switch blocks the protocol too —
tests/test_torrent_block.py; TORRENT-2: Kaskad's own tracker list — tests/test_torrent_trackers.py); «Обзор» in
English (Н-89 — tests/test_n89_lang_switch.py). One version (3.3.7.21 newer than 3.3.7.19 and 3.3.7.20 for the
update) and «Что нового» RU / *In English.* tied to what the panel, the catalogs, kaskadctl, the rules of the health
and MCP say; «Как откатить» 3.3.7.21 → 3.3.7.19 checked against the code of 3.3.7.19 itself (7ae0cc34 in a process of
its own: the records of 3.3.7.21 read and kept, the copy of the settings loaded). The 3.3.7.19 entry keeps its own
words (NODE-U1 had widened them — the widening is 3.3.7.21's).
No git or no commit (a tarball) — the check on the code of 3.3.7.19 is skipped."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import kaskad
from kaskad import backup, cli as kcli
from kaskad.errors import KaskadError
from kaskad.gw import collect, hostmon, hostprobe, issue_os, live
from kaskad.gw.nodes import agent, flow, manage, store, web
from kaskad.i18n import tr
from tests import test_33715_release as r15            # the module, not its class: the loader runs it once
from tests.test_3371_release import entry, text

_flat, _bullets, _item, _cat, _js = r15._flat, r15._bullets, r15._item, r15._cat, r15._js
LANGS = r15.LANGS
MCP = json.loads(text("lib/kaskad/mcp/actions.json"))
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV19 = "7ae0cc34"                                       # Kaskad 3.3.7.19 as released (dev-20-nodes)
NODE = {"ru": "нода", "en": "node"}



def _was(text):
    """3.3.7.26 renamed the product in the texts (goKaskad K-3, owner 15.11); the entry of an earlier release quotes
    the words of its day — «Kaskad»."""
    return text.replace("goKaskad K-3", "Kaskad")


def _nodes_js(lang):
    return _js(lang, "pages/nodes-i18n-%s.js")


class Release33721Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.21")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.21")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.18, 3\.3\.7\.19, 3\.3\.7\.21, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.22 — "), self.readme.index("**3.3.7.21 — "))
        self.assertLess(self.readme.index("**3.3.7.21 — "), self.readme.index("*In English.* **3.3.7.21 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.21 — "), self.readme.index("**3.3.7.19 — "))
        # 3.3.7.20 never reached the branch test: no entry, no version in the header, no rollback of its own
        head = re.search(r"(?m)^## goKaskad K-3 \(версии ([^)]*)\)", self.readme).group(1)
        self.assertNotIn("3.3.7.20", head)
        for w in ("**3.3.7.20 — ", "Откат с 3.3.7.20", "from 3.3.7.20"):
            self.assertNotIn(w, self.readme)

    def test_the_update_sees_it_newer(self):
        """From 3.3.7.19 (the branch test) and from 3.3.7.20 (the branch dev) alike."""
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.19", "3.3.7.21", 0), ("3.3.7.20", "3.3.7.21", 0), ("3.3.7.21", "3.3.7.19", 1),
                         ("3.3.7.21", "3.3.7.20", 1), ("3.3.7.21", "3.3.7.21", 1), ("3.3.7.9", "3.3.7.21", 0),
                         ("3.3.7.21", "3.3.8", 0), ("3.3.3", "3.3.7.21", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_sixteen_items_both_languages(self):
        """The exit nodes first (the window, the course in the header, the tree with its name and tags, the exits, the
        deletion, the take), then the alarms, then SOCKS5, the torrents, «Обзор» in English and the exit layout of the
        groups (NODE-HDR and GROUP-LAYOUTS each added one item — 15 after the merge of the two branches), and the
        video hints of the Quick Start — the 16th."""
        heads = {"ru": ("Окно «Добавить ноду выхода».", "Ход ноды — в шапке любого раздела.", "Нода — дерево в «Все выходы», как в «Пользователях».",
                        "Выдать и удалить выход ноды.",
                        "Удалить ноду — двумя путями.", "Взять выходы уже стоящего продукта.",
                        "Тревоги о сертификатах — только по делу.", "Тексты о сертификатах.", "Повторы TCP — с 10%.",
                        "Часы сервера — от 30 секунд.", "xray без устройств — не сбой.", "Активность SOCKS5.",
                        "Торрент-трекеры и раздачи.", "«Обзор» на английском.", "Расстановка выходов в группах.",
                        "Видео-подсказки в мастере «Быстрый старт»."),
                 "en": ('The window "Add exit node".', "An exit node’s course — in the header of every section.", 'An exit node is a tree in "All exits", as in "Users".',
                        "Give and delete an exit of an exit node.", "Delete an exit node — two ways.",
                        "Take the exits of a product already there.", "Certificate alarms — only when they matter.",
                        "The certificate texts.", "TCP retransmits — from 10%.", "The server clock — from 30 seconds.",
                        "xray without devices is no fault.", "SOCKS5 activity.", "Torrent trackers and transfers.",
                        '"Overview" in English.', "Exit layout in groups.", "Video hints in the Quick Start wizard.")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 16, lang)
            self.assertEqual(len(heads[lang]), 16, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw.split("**", 2)[2]), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"[Лл]юд|[Чч]еловек", self.ru_raw), "«Пользователи», not «люди»")
        self.assertIsNone(re.search(r"\b[Pp]eople|\bhumans?\b", self.en_raw), '"Users", not "people"')
        self.assertNotIn("'", self.e)                                       # typographic apostrophes only
        plain = re.sub(r"\b3\.3\.7\.\d+\b|\b\d{2}\.04\b", "", self.e)       # versions are not addresses
        self.assertIsNone(re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|[0-9a-f]{1,4}::|\b[a-z0-9-]+\.(?:ru|com|net)\b",
                                    plain), "an address in the entry")
        self.assertNotIn("сервер выхода", self.flat["ru"])                 # the term: «нода выхода» / "exit node"
        self.assertNotIn("exit server", self.flat["en"])

    def test_every_command_parses(self):
        """Every command the entry quotes is one kaskadctl knows, every flag — one of the command it stands at."""
        seen, flags = set(), set()
        for lang in ("ru", "en"):
            for span in re.findall(r"`([^`]+)`", self.raw[lang]):
                words = span.split()
                if words[0].startswith("--"):
                    flags.add(words[0])
                    continue
                if words[0] == "kaskadctl":
                    words = words[1:]
                elif words[0] != "gw":
                    continue
                argv = [{"<нода>": "1", "<node>": "1", "<название>": "Хельсинки", "<name>": "Helsinki",
                         "<теги>": "FI,Aeza", "<tags>": "FI,Aeza", "<выход>": "1", "<exit>": "1"}.get(w, w)
                        for w in words]
                seen.add(" ".join(w for w in words if not w.startswith("<")))
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        kcli.build_parser().parse_args(argv)
                    except SystemExit as e:
                        self.fail("%s: %r (%s)" % (lang, span, e))
        self.assertEqual(seen, {"gw exit-node exit-add", "gw exit-node exit-del", "gw exit-node del",
                                "gw exit-node add --take", "gw exit-node add --retake", "gw exit-node rename",
                                "gw exit-node tag --set",
                                "ipcert status", "site status", "panel status", "panel public on", "gw status",
                                "rules block torrent on", "gw policy", "gw exit-speedtest"})
        self.assertEqual(flags, {"--product", "--addr", "--profile", "--local", "--keep-exits", "--purge", "--yes"})
        with contextlib.redirect_stderr(io.StringIO()):
            for argv in (["exit-add", "1", "--product", "govless", "--addr", "192.0.2.10"], ["exit-del", "1", "--local"],
                         ["exit-add", "1", "--product", "goamnezia", "--profile", "awg3"],
                         ["del", "1", "--keep-exits", "--yes"], ["del", "1", "--purge", "--yes"]):
                kcli.build_parser().parse_args(["gw", "exit-node"] + argv)
            for prof in ("awg3", "awg2", "awg1"):                       # the profiles the entry names: 3.1, 2.0, 1.5
                kcli.build_parser().parse_args(["gw", "exit-node", "exit-add", "1", "--profile", prof])

    # ── the exit nodes in the panel (NODE-W1) ──────────────────────────────────

    def test_the_window(self):
        """The path to the window, its three steps, the five stages of the ring, «Совпадает», «Другой способ»,
        «Настроить», «Отменить то добавление», «Показать доступ»; the password after «Совпадает» only; 30 minutes."""
        for lang, q in LANGS:
            core, nw = _js(lang), _nodes_js(lang)
            part = self.item(lang, "Окно «Добавить ноду выхода».", 'The window "Add exit node".')
            path = " → ".join(q % w for w in (core["nav.exits"], core["n2.exKeys"], core["nd.add"]))
            self.assertIn(path, part)
            self.assertEqual(core["nd.add"], nw["nw.title"])
            steps = [nw["nw.s%d" % i] for i in (1, 2, 3)]
            ring = [nw["nw.st%d" % i] for i in range(1, 6)]
            self.assertNotIn("nw.st6", nw)
            self.assertIn(", ".join(q % w for w in ring) + ".", part)
            for w in steps + [nw["nw.fpYes"], nw["nw.other"], nw["nw.tune"], nw["nw.cancelOther"], nw["nw.finish"],
                              core["nd.access"]]:
                self.assertIn(q % w, part, (lang, w))
            self.assertIn(nw["nw.fpYes"], _cat(lang, "gw_nodes")["gw_nodes.web.err.password_first"])
            self.assertIn({"ru": "30 минут", "en": "30 minutes"}[lang], part)
            # NODE-WZ: the same window from the wizard's stage «Выходы»; the node is the first way (owner 12.11) — the key
            # below, in «Уже есть ключ или подписка?»; the first button of «Ключи и подписки» and «Все выходы»
            wiz = _js(lang, "setup/setup-i18n-%s.js")
            for w in (wiz["rail.caption"], wiz["d.sExits"], wiz["ex.nodeGo"], wiz["ex.keysT"], core["n2.exList"]):
                self.assertIn(q % w, part, (lang, w))
            self.assertLess(part.index(q % wiz["ex.nodeGo"]), part.index(q % wiz["ex.keysT"]), lang)
            # NODE-PRIMARY (2323dc11): on a phone the green «+» of «Выходы» opens the window
            self.assertIn({"ru": "зелёный «+» раздела «%s»", "en": 'green "+" of "%s"'}[lang] % core["nav.exits"], part)
        self.assertEqual(web.IDLE, 30 * 60)
        self.assertIn('{ act: { label: t("nd.add"), icon: "plus", on: () => openNodeAdd()',
                      text("lib/kaskad/panel/static/app.js"))

    def test_the_row_of_a_node(self):
        """«Все выходы»: the node one row of the tree, its state by its exits (the words of the row), the menu «⋯»."""
        for lang, q in LANGS:
            core = _js(lang)
            part = self.item(lang, "Нода — дерево в «Все выходы»", 'An exit node is a tree in "All exits"')
            self.assertIn(q % core["n2.exList"], part)
            for w in (core["nd.up"], core["nd.someUp"].replace("{a}", "2").replace("{n}", "3"), core["nd.noneUp"],
                      core["nd.exitAdd"], core["nd.retry"], core["nd.del"]):
                self.assertIn(q % w, part, (lang, w))

    def test_the_name_and_the_tags(self):
        """NODE-W5: the tree «как в «Пользователях»», the limits of the store and of names.check, the words of the menu
        «⋯», of «Свернуть все» and where the name shows; MCP only reads (both commands hidden as for humans)."""
        from kaskad import names
        self.assertEqual((names.MAX, store.TAGS_MAX, store.TAG_MAX), (40, 5, 20))
        for lang, q in LANGS:
            core = _js(lang)
            part = self.item(lang, "Нода — дерево в «Все выходы»", 'An exit node is a tree in "All exits"')
            for w in (core["n2.exList"], core["n2.exKeys"], core["nd.rename"], core["nd.tags"], core["ex.xt.nodesOpen"],
                      core["ex.xt.nodesFold"]):
                self.assertIn(q % w, part, (lang, w))
            for w in ({"ru": "до 40 знаков", "en": "up to 40 characters"}[lang], {"ru": "до 5", "en": "up to 5"}[lang],
                      {"ru": "до 20 знаков", "en": "up to 20 characters"}[lang]):
                self.assertIn(w, part, (lang, w))
            self.assertIn({"ru": "как в «Пользователях»", "en": 'as in "Users"'}[lang], part)
            self.assertIn({"ru": "страна, хостинг, назначение", "en": "a country, a hosting provider, a purpose"}[lang], part)
            self.assertIn({"ru": "MCP название и теги не меняет", "en": "MCP does not change the name or the tags"}[lang], part)
        for cmd in ("gw exit-node rename", "gw exit-node tag"):
            self.assertIn(cmd, MCP["hidden"])

    # ── the exits and the deletion of a node (NODE-U1) ─────────────────────────

    def test_give_and_delete_an_exit(self):
        """«Добавить выход» / the trash; «Убрать только из Kaskad» (the panel and the CLI say the same); MCP refuses
        both as for humans only; a node of 3.3.7.19 (the mediator 1.0.0: no such action) — E_NODE_OLD «добавьте заново»."""
        for lang, q in LANGS:
            core, cat = _js(lang), _cat(lang, "gw_nodes")
            part = self.item(lang, "Выдать и удалить выход ноды.", "Give and delete an exit of an exit node.")
            self.assertIn(q % core["nd.exitAdd"], part)
            self.assertEqual(core["nd.exitLocalGo"], cat["gw_nodes.ui.exit_local_yes"])
            self.assertIn(q % _was(core["nd.exitLocalGo"]), part)
            self.assertIn("MCP", part)
            old = {"ru": ("добавьте её заново", "добавить её заново"), "en": ("add it again", "add it again")}[lang]
            self.assertIn(old[0], cat["gw_nodes.code.E_NODE_OLD"])
            self.assertIn(old[1], part)
            self.assertIn("3.3.7.19", part)
            # Н-76, Н-92: «Удалить выход» of a node's exit; the AmneziaWG profile among those of the node, --profile
            self.assertIn(q % core["nd.exitDel"], part)
            self.assertIn(core["nd.exitProfile"].lower(), part.lower())
            self.assertIn("3.1, 2.0 %s 1.5" % {"ru": "или", "en": "or"}[lang], part)
            self.assertIn("`--profile`", part)
        self.assertEqual(manage.PROFILES, ("awg3", "awg2", "awg1"))
        self.assertEqual([issue_os.AWG_LINES[p] for p in manage.PROFILES], ["3.1", "2.0", "1.5"])
        for cmd in ("gw exit-node exit-add", "gw exit-node exit-del"):
            self.assertIn(cmd, MCP["hidden"])
            self.assertNotIn(cmd, MCP["actions"])
        with mock.patch.object(flow, "agent_call", return_value={"ok": False, "code": "E_NOT_ALLOWED"}):
            with self.assertRaises(flow.NodeError) as c:
                manage._call(None, "user-add", ["govless"])
        self.assertEqual(c.exception.ncode, "E_NODE_OLD")

    def test_delete_two_ways(self):
        """«Убрать из Kaskad» / «Оставить выходы ключами» / «Удалить всё с ноды» — the words of the panel; the state
        «удаляется с ноды» is one of the running steps (no second action meanwhile); the CLI asks with «Отмена» last
        (its default). The honest end (Н-77, Н-78, Н-87): what is removed and what is left — a window the panel shows by
        itself (every answer of the node list arms the next look); a failed rollback keeps the row with «Проверить
        снова»; the shared packages are named as the panel names them."""
        for lang, q in LANGS:
            core, cat = _js(lang), _cat(lang, "gw_nodes")
            part = self.item(lang, "Удалить ноду — двумя путями.", "Delete an exit node — two ways.")
            for w in (core["nd.del"], core["nd.delKaskad"], core["nd.delKeep"], core["nd.delPurge"],
                      cat["gw_nodes.state.purging"], cat["gw_nodes.ui.cancel"], core["nd.retry"]):
                self.assertIn(q % _was(w), part, (lang, w))
            self.assertIn("`gw exit-node del <%s>`" % NODE[lang], part)
            for w in ("Docker", "nginx", "certbot"):
                self.assertIn(w, part, (lang, w))
                self.assertIn(w, core["nd.delPurgeD"], (lang, w))
                self.assertIn(w, cat["gw_nodes.ui.del_purge"], (lang, w))
            self.assertIn({"ru": "без обновления страницы", "en": "without reloading the page"}[lang], part)
        self.assertIn("purging", flow.RUNNING)
        src = text("lib/kaskad/gw/cli_nodes.py")
        self.assertIn('ways.append((None, tr("gw_nodes.ui.cancel")))', src)
        self.assertIn("default=len(ways)", src)
        self.assertIn('after: (d) => { ndPurgeSeen(d); ndPoll(d); ndHdrSync(d); }', text("lib/kaskad/panel/static/app.js"))

    def test_take_the_exits_and_no_purge_of_them(self):
        """«Взять выходы с установленного» / `add --take`; a node taken so has no «Удалить всё с ноды» — the core
        refuses it with its own words. Н-92: every profile of goAmnezia pro that is on is taken, a refused one is named
        with its reason (the words of the catalog)."""
        for lang, q in LANGS:
            part = self.item(lang, "Взять выходы уже стоящего продукта.", "Take the exits of a product already there.")
            self.assertIn(q % _nodes_js(lang)["nw.take"], part)
            self.assertIn(q % _js(lang)["nd.delPurge"], part)
            self.assertIn("(3.1, 2.0, 1.5)", part)
            self.assertIn("{profile}", _cat(lang, "gw_nodes")["gw_nodes.ui.take_skipped"])
            self.assertIn("{text}", _cat(lang, "gw_nodes")["gw_nodes.ui.take_skipped"])
        self.assertIn("for prof in (PROFILES if p == \"goamnezia\" else (None,)):", text("lib/kaskad/gw/nodes/manage.py"))
        base = tempfile.mkdtemp(prefix="k33721-")
        self.addCleanup(shutil.rmtree, base, True)
        with mock.patch.dict(os.environ, {"KASKAD_ROOT": base}):
            store.add_node({"id": "n-0123abcd", "host": "192.0.2.10", "port": 22, "state": "ready", "iid": "0" * 16,
                            "enrolled": True, "bound": True, "exits": [], "products": [],
                            "installed_by_kaskad": False})
            with self.assertRaises(KaskadError) as c:
                flow.delete("n-0123abcd", purge=True)
            self.assertIn(tr("gw_nodes.err.purge_taken"), str(c.exception))
            self.assertIsNotNone(store.get(store.load(), "n-0123abcd"))         # nothing done

    # ── the alarms (ALERT-1) ───────────────────────────────────────────────────

    def test_certificate_alarms(self):
        """The IP certificate is out of the check while the domain's serves; a renewal is read in the round after it
        (the collector — every 10 s), «снова в норме» of a certificate at once."""
        for lang in ("ru", "en"):
            part = self.item(lang, "Тревоги о сертификатах", "Certificate alarms")
            for w in ({"ru": ("пунктах 21 и 22", "10 секунд"), "en": ("items 21 and 22", "10 seconds")}[lang]):
                self.assertIn(w, part)
            self.assertIn("`kaskadctl ipcert status`", part)
        self.assertEqual(collect.INTERVAL, 10)
        self.assertFalse(hostmon.RULES["cert"]["quiet_down"])
        with mock.patch("kaskad.panel.conf.site_cert", return_value={"domain": "example.com"}):
            self.assertTrue(hostprobe._domain_serves())
        with mock.patch("kaskad.panel.conf.site_cert", return_value=None):
            self.assertFalse(hostprobe._domain_serves())

    def test_certificate_texts(self):
        for lang, q in LANGS:
            cat = lambda name: _cat(lang, name)                                      # noqa: E731
            part = self.item(lang, "Тексты о сертификатах.", "The certificate texts.")
            since = {"ru": "продление не запускалось после выпуска этого сертификата",
                     "en": "no renewal was tried since this certificate was issued"}[lang]
            self.assertIn(since, cat("gw_host")["gw_host.find.cert_ip.crit_since"])
            self.assertIn(since, part)
            self.assertIn(q % cat("summary")["summary.advice.host_cert"], part)
            where = {"ru": "«Настройки → Домен и сайт»", "en": "“Settings → Domain and site”"}[lang]
            self.assertIn(where, cat("gw_host")["gw_host.advice.cert"])
            self.assertIn(q % where.strip("«»“”"), part)
            stuck = cat("ipcert")["ipcert.cli.state.stuck"].split(" (")[0]
            self.assertIn(q % stuck, part)
            gone = {"ru": "работаем на своём сертификате", "en": "keeps its own certificate"}[lang]
            self.assertIn(gone, part)
            for k, v in cat("ipcert").items():
                self.assertNotIn(gone, v.lower(), k)
            for k in ("site_cli.status.panel_ip", "site_cli.status.panel_node", "site_cli.status.node_left"):
                self.assertIn(k, cat("site_cli"))
            self.assertIn("panel.cli.ipCert", cat("panel"))

    def test_tcp_retransmits(self):
        self.assertEqual(hostmon.RETRANS_WARN, [10, 7.5])
        self.assertEqual(hostmon.RULES["retrans"]["warn"], hostmon.RETRANS_WARN)
        for lang, q in LANGS:
            gh = _cat(lang, "gw_host")
            part = self.item(lang, "Повторы TCP —", "TCP retransmits —")
            for w in ({"ru": ("10%", "7,5%", "было с 2%"), "en": ("10%", "7.5%", "from 2%")}[lang]):
                self.assertIn(w, part)
            self.assertIn(q % gh["gw_host.check.retrans"], part)
            self.assertIn(q % gh["gw_host.light.crit"], part)
        self.assertIn('"Server health"', _item(self.raw["en"], "TCP retransmits —"))

    def test_the_clock(self):
        self.assertEqual(hostmon.CLOCK_WARN, [30.0, 20.0])
        self.assertEqual(hostmon.RULES["clock"]["warn"], hostmon.CLOCK_WARN)
        for lang, q in LANGS:
            gh = _cat(lang, "gw_host")
            part = self.item(lang, "Часы сервера —", "The server clock —")
            for w in ({"ru": ("30 с", "20 с", "0,05 с", "2 минут"), "en": ("30 s", "20 s", "0.05 s", "2 minutes")}[lang]):
                self.assertIn(w, part)
            for w in ("Shadowsocks 2022", "VMess"):
                self.assertIn(w, gh["gw_host.advice.clock"])
                self.assertIn(w, part)
            self.assertIn(q % gh["gw_host.find.clock.warn"], part)

    def test_xray_without_devices(self):
        for lang, q in LANGS:
            part = self.item(lang, "xray без устройств", "xray without devices")
            down = _cat(lang, "gw_live")["gw_live.xray_down"].replace("{unit}", "…").split(":")[0]
            self.assertIn(q % (down + "…"), part)
            self.assertIn(q % ("xray: " + _cat(lang, "gw_cli")["gw_cli.state.not_needed"]), part)
        self.assertIn('tr("gw_cli.state.not_needed") if doc["xray"].get("needed") is False',
                      text("lib/kaskad/gw/cli.py"))
        self.assertTrue(callable(live._xray_needed))

    def test_torrent_trackers_and_transfers(self):
        """TORRENT-1: the item names the switch as the panel, the CLI, the SSH menu and the scheme do; what it blocks and
        what it does not — as the hint of the panel."""
        from kaskad.rules import apply as rapply
        for lang, q in LANGS:
            part = self.item(lang, "Торрент-трекеры и раздачи.", "Torrent trackers and transfers.")
            name = _js(lang)["ru.torrent"]
            self.assertEqual(name, {"ru": "Торрент-трекеры и раздачи", "en": "Torrent trackers and transfers"}[lang])
            self.assertIn(q % name, part)
            self.assertEqual(_cat(lang, "rules")["rules.cli.block.torrent"], name)
            self.assertEqual(_cat(lang, "panel")["panel.scheme.rowTorrent"], name)
            self.assertIn(q % _js(lang)["ru.blockTitle"], part)
            for w in ("DHT", "BitTorrent", "DoT", "DoH", "WireGuard", "IKEv2", "SOCKS5", "Hysteria2",
                      "`kaskadctl rules block torrent on`"):
                self.assertIn(w, part, (lang, w))
            hint = _js(lang)["ru.torrentD"]
            for w in ("DHT", "BitTorrent", "DoT", "DoH", {"ru": "шифрованному", "en": "encrypted"}[lang]):
                self.assertIn(w, hint, (lang, w))
            # TORRENT-2: Kaskad's own tracker list, the public list, the announce over HTTP; what still passes — honestly
            for w in ("t-ru.org", "rutor", "nnm-club", "kinozal", "The Pirate Bay", "1337x", "ngosang/trackerslist",
                      "`GET /announce?info_hash=`", "HTTPS", {"ru": "до включения", "en": "before the switch"}[lang]):
                self.assertIn(w, part, (lang, w))
            for w in ("RoscomVPN", "Kaskad", "rutracker", "HTTPS", {"ru": "до включения", "en": "before the switch"}[lang],
                      {"ru": "по адресу", "en": "by address"}[lang]):
                self.assertIn(w, hint, (lang, w))
            # what still passes — the same as the hint says: private trackers, and on the xray inbounds DHT and UDP
            # trackers through a VLESS exit and the device's own DNS (the DNS / DoT / DoH guard is the kernel paths')
            for w in ({"ru": "частные трекеры с ключом в адресе", "en": "private trackers with a key in the address"}[lang],
                      {"ru": "через VLESS-выход", "en": "through a VLESS exit"}[lang],
                      {"ru": "свой DNS устройства", "en": "the device’s own DNS"}[lang]):
                self.assertIn(w, part, (lang, w))
                self.assertIn(w, hint, (lang, w))
            self.assertIn({"ru": "IKEv2 (DNS их устройств идёт только через шлюз",
                           "en": "IKEv2 (the DNS of their devices goes only through the gateway"}[lang], part)
        self.assertTrue(rapply.nft_bt_rules() and rapply.xray_bt_rule(["x"])["protocol"] == ["bittorrent"])
        from kaskad.rules import trackers
        for n in ("t-ru.org", "rutor.info", "nnm-club.me", "kinozal.tv", "thepiratebay.org", "1337x.to"):
            self.assertIn(n, trackers.BUNDLED)

    def test_the_hint_of_the_closed_doh(self):
        """Stand T-doh-guard (14.11): the hint under the switch says what to do and nothing the switch's own text says
        already (no bold «DoH и DoT закрыты»), names the other Kaskad as Kaskad (the machine with Kaskad is a server,
        «нода» / "node" is an exit node only), and is as wide as the switch rows above it. The entry says the same."""
        app = text("lib/kaskad/panel/static/app.js")
        css = text("lib/kaskad/panel/static/components.css")
        for lang, q in LANGS:
            d = _js(lang)
            hint, desc = d["ru.torrentDns"], d["ru.torrentD"]
            self.assertNotIn("ru.torrentDnsT", d)
            closed = {"ru": "DoT и DoH публичных DNS закрыты", "en": "DoT and DoH of public DNS are closed"}[lang]
            self.assertIn(closed, desc)                                     # said once — by the switch itself
            self.assertIsNone(re.search(r"закрыт|closed|blocked", hint), hint)
            self.assertIsNone(re.search(r"\bнод|\bnodes?\b", hint, re.I), hint)
            tail = {"ru": "это касается и пользователей того goKaskad K-3", "en": "the same goes for that goKaskad K-3’s users"}[lang]
            self.assertIn(tail, hint)
            part = self.item(lang, "Торрент-трекеры и раздачи.", "Torrent trackers and transfers.")
            self.assertIn(_was(tail), part)
            self.assertIsNone(re.search(r"той ноды|that node’s|Нода, у которой|A node whose", part))
        self.assertNotIn("torrentDnsT", app)
        self.assertIn('U.al("accent", "", t("ru.torrentDns"))', app)
        self.assertIn('n.classList.add("gx-al--sw")', app)
        row = re.search(r"(?m)^\.gx-sw \{[^}]*\bmax-width: (\d+px);", css).group(1)
        self.assertEqual(re.search(r"(?m)^\.gx-al--sw \{ max-width: (\d+px); \}", css).group(1), row)

    def test_probe_history_and_trusttunnel_without_a_domain(self):
        """Folded into the item of the torrents (the count stays 15): the results of the speed, services and country
        checks reach the history again (tests/gw/test_probe_history.py); TrustTunnel without a domain connects from
        the official apps — the certificate is issued anew at the update and the devices wait for new settings
        (tests/gw/test_tt_pinned_cert.py). The words are the product's own."""
        from kaskad.gw import reissue
        from kaskad.gw.inbounds import pki
        from kaskad.gw.inbounds import tt as ttm
        for lang, q in LANGS:
            part = self.item(lang, "Торрент-трекеры и раздачи.", "Torrent trackers and transfers.")
            for w in ({"ru": "снова попадают в историю", "en": "reach the history again"}[lang],
                      {"ru": "`kaskadctl gw exit-speedtest <выход>` отвечает за секунды",
                       "en": "`kaskadctl gw exit-speedtest <exit>` answers within seconds"}[lang],
                      {"ru": "TrustTunnel без домена теперь подключается из приложений TrustTunnel и консольной программы",
                       "en": "TrustTunnel without a domain now connects from the TrustTunnel apps and the console client"}[lang],
                      "unable to get local issuer certificate",
                      q % {"ru": "Ждут новых настроек", "en": "Waiting for new settings"}[lang],
                      {"ru": "прежние ссылки без домена не подключатся", "en": "the earlier links without a domain will not connect"}[lang],
                      {"ru": "Ключ такого сервера в пуле выходов другого Kaskad тоже добавьте заново.",
                       "en": "Add such a server’s key to another Kaskad’s exit pool again too."}[lang],
                      {"ru": "С доменом ничего не меняется.", "en": "With a domain nothing changes."}[lang], "`.toml`"):
                self.assertIn(w, part, (lang, w))
            self.assertIn("unable to get local issuer certificate", _cat(lang, "gw_in_tt")["gw_in_tt.log.self_reissued"])
            self.assertIn({"ru": "сертификат", "en": "certificate"}[lang], _js(lang)["ps.whyLink"])   # the reason shown
        self.assertIn("link", reissue.HARD_WHAT)
        self.assertTrue(callable(pki.self_pinned) and callable(ttm.TtInbound._self_pair))
        # the key of a TrustTunnel exit carries the certificate too: the client of the exit checks the same way
        self.assertIn('"certificate = %s" % q(fields.get("certificate") or "")', text("lib/kaskad/gw/exit_tt.py"))
        # the rollback: 3.3.7.19 keeps a pair it finds (it makes one only when there is none)
        for lang, w in (("ru", "3.3.7.19 его не\nменяет"), ("en", "3.3.7.19 does not change it")):
            self.assertIn(w, self.readme, lang)

    # ── SOCKS5 (Н-85), «Обзор» in English (Н-89) ──────────────────────────────

    def test_socks5_activity(self):
        """SOCKS5 reads xray's per-user counters as VLESS does (one reading, tests/gw/test_socks5.py SessionsTest);
        TCP only — UDP of SOCKS5 reaches xray without the user."""
        from kaskad.gw.inbounds.socks5 import Socks5Inbound
        from kaskad.gw.inbounds.vless import VlessInbound
        for lang in ("ru", "en"):
            part = self.item(lang, "Активность SOCKS5.", "SOCKS5 activity.")
            for w in ("VLESS", "Hysteria2", "TCP", "UDP"):
                self.assertIn(w, part, (lang, w))
        self.assertIs(Socks5Inbound.xray_stats, True)
        self.assertIs(Socks5Inbound.counters, VlessInbound.counters)
        self.assertIs(Socks5Inbound.traffic, VlessInbound.traffic)

    def test_overview_in_english(self):
        """Н-89: the section is named as the panel names it; the check itself is tests/test_n89_lang_switch.py."""
        for lang, q in LANGS:
            part = self.item(lang, "«Обзор» на английском.", '"Overview" in English.')
            self.assertTrue(part.startswith(q % _js(lang)["nav.overview"]), (lang, part[:40]))
            self.assertIn("English", part)
        self.assertTrue(os.path.isfile(os.path.join(REPO, "tests", "test_n89_lang_switch.py")))

    def test_exit_layouts(self):
        """GROUP-LAYOUTS: the item names what the panel and the catalogs name — the place, the block, every built-in
        template, «Применить» / «Вернуть как было», «Свой шаблон», the level «Остальные» (S1: a group is
        not left without exits), the limits of the code, «Своя расстановка», the line of ``kaskadctl gw policy``."""
        from kaskad.gw import layouts as L
        for lang, q in LANGS:
            part = self.item(lang, "Расстановка выходов в группах.", "Exit layout in groups.")
            js, ep = _js(lang), _js(lang, "pages/exits-groups-i18n-%s.js")
            words = [js["ex.tabGroups"], ep["ep.lay.title"], ep["ep.lay.apply"], ep["ep.lay.undo"], ep["ep.lay.add"],
                     tr("gw_layouts.rest", lang), js["ex.groupMain"]]
            words += [tr("gw_layouts.name." + i, lang) for i in L.BUILTIN_IDS]
            for w in words:
                self.assertIn(q % w, part, (lang, w))
            self.assertIn(ep["ep.lay.ownArr"].split(":")[0], part)
            for w in ("12", "10", "IPv4", "`kaskadctl gw policy`"):
                self.assertIn(w, part, (lang, w))
        self.assertEqual((L.MAX_LAYOUTS, L.MAX_RULES), (12, 10))
        for lang in ("ru", "en"):   # the raw template (tr() without {name} raises under K3_TR_STRICT of k3_test.sh)
            self.assertIn("{name}", _cat(lang, "gw_cli")["gw_cli.pol.nt.layout"], lang)

    # ── what is not promised; the entry of 3.3.7.19 ────────────────────────────

    def test_what_is_not_promised(self):
        """No later version named; and no 3.3.7.20 either — it never reached the branch test."""
        for w in ("3.3.7.20", "3.3.7.22", "3.3.8", "следующ", "позже"):
            self.assertNotIn(w, self.flat["ru"])
        for w in ("3.3.7.20", "3.3.7.22", "3.3.8", "next release", "later"):
            self.assertNotIn(w, self.flat["en"])

    def test_the_entry_of_3_3_7_19_keeps_its_words(self):
        """NODE-U1 had written the commands of 3.3.7.21 into the 3.3.7.19 entry; 3.3.7.19 had none of them and no
        panel window — that entry says so again, the new commands are 3.3.7.21's."""
        prev = entry(self.readme, "3.3.7.19")
        self.assertIn("окно в панели будет позже", _flat(prev))
        self.assertIn("a panel window comes later", _flat(prev))
        for w in ("exit-add", "exit-del", "--purge", "--take", "--local", "Удалить всё с ноды"):
            self.assertNotIn(w, prev)
            self.assertIn(w, self.e)


class Rollback33721Test(unittest.TestCase):
    """«Как откатить» 3.3.7.21 → 3.3.7.19 — RU and English, and what it says checked on the code of 3.3.7.19."""

    def setUp(self):
        readme = text("README.md")
        part = readme[readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.part = {"ru": _flat(ru[ru.index("**Откат с 3.3.7.21 на 3.3.7.19**"):ru.index("**Откат с 3.3.7.19")]),
                     "en": _flat(en[en.index("**Rolling back from 3.3.7.21 to 3.3.7.19**"):
                                    en.index("**Rolling back from 3.3.7.19")])}
        self.assertLess(ru.index("**Откат с 3.3.7.21"), ru.index("**Откат с 3.3.7.19"))

    def test_the_steps(self):
        for lang, q in LANGS:
            p, cat, core = self.part[lang], _cat(lang, "gw_nodes"), _js(lang)
            for w in (cat["gw_nodes.state.purging"], cat["gw_nodes.state.failed"], _nodes_js(lang)["nw.title"],
                      core["n2.exList"], core["nd.delPurge"]):
                self.assertIn(q % w, p, (lang, w))
            self.assertIn("`kaskadctl gw exit-node del <%s>`" % NODE[lang], p)
            for w in ("`kaskadctl gw exit-node list`", "17 → 3", ".kbk", "2%",
                      {"ru": "0,05 с", "en": "0.05 s"}[lang],
                      {"ru": "название и теги ноды", "en": "the name and the tags of an exit node"}[lang],  # NODE-W5
                      {"ru": "адрес и профиль выхода", "en": "the address and the profile of an exit"}[lang]):  # Н-92
                self.assertIn(w, p, (lang, w))

    def test_how_to_roll_back(self):
        """Н-97 (круг 13): the section says HOW — the install.sh of 3.3.7.19 by the commit of its release, run over this
        one, the branch unchanged (menu 11 offers 3.3.7.21 again); the commit is that release (its version line)."""
        try:
            p = subprocess.run(["git", "-C", REPO, "rev-parse", REV19 + "^{commit}"], capture_output=True, timeout=60)
            v = subprocess.run(["git", "-C", REPO, "show", "%s:install.sh" % REV19], capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            raise unittest.SkipTest("no git")
        if p.returncode != 0 or v.returncode != 0:
            raise unittest.SkipTest("no commit %s" % REV19)
        sha = p.stdout.decode().strip()
        self.assertIn('\nKASKAD_VERSION="3.3.7.19"\n', v.stdout.decode("utf-8"))
        url = "https://raw.githubusercontent.com/potap1978/go-all/%s/gokaskad/dev/install.sh" % sha
        for lang, _q in LANGS:
            p = self.part[lang]
            for w in (url, "-o install.sh && chmod +x install.sh && ./install.sh", "`KASKAD_BRANCH`", "GH_TOKEN",
                      {"ru": "меню 11 потом снова предложит 3.3.7.21", "en": "menu 11 offers 3.3.7.21 again"}[lang]):
                self.assertIn(w, p, (lang, w))

    def test_exit_layouts(self):
        """GROUP-LAYOUTS: «Расстановка выходов» needs no step; what 3.3.7.19 does with it — checked on its code
        (LayoutsOnTheCodeOf3319Test)."""
        from kaskad.i18n import tr as _tr
        for lang, q in LANGS:
            p, ep = self.part[lang], _js(lang, "pages/exits-groups-i18n-%s.js")
            for w in (ep["ep.lay.title"], _tr("gw_layouts.name.v4-only", lang), ep["ep.lay.apply"]):
                self.assertIn(q % w, p, (lang, w))
            self.assertIn({"ru": "обычно в последний уровень группы", "en": "usually into the last level of the group"}[lang], p)

    def test_the_torrents_and_socks5(self):
        """The switch and the SOCKS5 counters need no step: the update path of 3.3.7.19 runs gw apply with its own code
        (the table deleted and drawn whole, xray.json, DNS) — the rules of 3.3.7.21 go; the switch off draws nothing of
        them (tests/test_torrent_block.py KernelTest.test_off_draws_nothing_new, …_off_as_before); the downloaded list
        stays where the entry says; xray restarts when its base changes (test_a_switch_restarts_xray)."""
        from kaskad import paths
        from kaskad.rules import trackers
        for lang, q in LANGS:
            p = self.part[lang]
            for w in (_js(lang)["ru.torrent"], "RoscomVPN", "SOCKS5", "xray", "DHT",
                      "`/var/lib/kaskad/rules/trackers/`", {"ru": "не больше одного раза", "en": "once at the most"}[lang],
                      {"ru": "при обновлении на 3.3.7.21", "en": "on the update to 3.3.7.21"}[lang]):
                self.assertIn(q % w if w == _js(lang)["ru.torrent"] else w, p, (lang, w))
        self.assertEqual(trackers.path("x"), os.path.join(paths.rules_dir(), "trackers", "x"))
        with mock.patch.dict(os.environ):
            os.environ.pop("KASKAD_ROOT", None)
            self.assertEqual(paths.rules_dir(), "/var/lib/kaskad/rules")
        def old(rel):
            try:
                p = subprocess.run(["git", "-C", REPO, "show", "%s:%s" % (REV19, rel)], capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                raise unittest.SkipTest("no git")
            if p.returncode != 0:
                raise unittest.SkipTest("no commit %s" % REV19)
            return p.stdout.decode("utf-8")
        # the update path of 3.3.7.19 applies the gateway with its own code, which deletes its table and draws it whole
        self.assertIn('k3ctl gw apply >/dev/null 2>&1 || log_action "$(K3_LANG=$(k3_log_lang) t LOG_GW_APPLY_FAIL)"',
                      old("install.sh"))
        self.assertIn('"delete table " + t', old("lib/kaskad/gw/net.py"))


# ── the code of 3.3.7.19 on the files of 3.3.7.21 ──────────────────────────────

OLD_SIDE = r'''
import json, os, sys
import kaskad
from kaskad import backup
from kaskad.gw.nodes import agent, flow, store
io_dir = sys.argv[1]
with open(os.path.join(io_dir, "in.json"), encoding="utf-8") as f:
    inp = json.load(f)
co = flow.delete.__code__
out = {"version": kaskad.__version__, "running": list(flow.RUNNING), "actions": list(agent.ACTIONS),
       "arity": dict(agent.ARITY), "delete_args": list(co.co_varnames[:co.co_argcount])}
doc = store.load()
out["ids"] = [n["id"] for n in doc["nodes"]]
out["public"] = [flow.public(n) for n in doc["nodes"]]
for nid in out["ids"]:
    store.update_node(nid, state="ready")             # a write of 3.3.7.19: what 3.3.7.21 wrote stays
out["kept"] = store.load()["nodes"]
out["known"] = dict((rel, bool(backup._known(rel))) for rel in inp["files"])
os.environ["KASKAD_ROOT"] = inp["root2"]
out["imported"] = backup._nodes_import(inp["files"])
out["after"] = store.load()["nodes"]
out["after_files"] = sorted(os.listdir(store.node_dir(out["ids"][0])))
with open(os.path.join(io_dir, "out.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False)
'''


def _old_tree(dest):
    """lib/kaskad of 3.3.7.19 (no static of the panel) in ``dest``. SkipTest without git or the commit."""
    try:
        ok = subprocess.run(["git", "-C", REPO, "cat-file", "-e", REV19 + "^{commit}"], capture_output=True,
                            timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if ok.returncode != 0:
        raise unittest.SkipTest("no commit %s" % REV19)
    arc = subprocess.run(["git", "-C", REPO, "archive", REV19, "lib/kaskad", ":(exclude)lib/kaskad/panel/static"],
                         capture_output=True, timeout=120)
    if arc.returncode != 0:
        raise unittest.SkipTest("git archive %s: %s" % (REV19, arc.stderr[-300:]))
    subprocess.run(["tar", "-x", "-C", dest], input=arc.stdout, check=True, timeout=120)


LAYOUT_SIDE = r'''
import json, os, sys
import kaskad
from kaskad.gw import policy as P
io_dir = sys.argv[1]
with open(os.path.join(io_dir, "in.json"), encoding="utf-8") as f:
    inp = json.load(f)
doc = P.normalize(inp["policy"])
out = {"version": kaskad.__version__, "errors": P.validate(P.normalize(inp["policy"]), inp["pool"])[0]}
P.place_new(doc, inp["pool"])
out["tiers"] = dict((g["id"], [t["exits"] for t in g["tiers"]]) for g in doc["groups"])
st = {"gen": 2, "gateway": {"exit_policy": inp["policy"]}}
P.save(st, doc)
saved = st["gateway"]["exit_policy"]
out["layout"] = dict((g["id"], g.get("layout")) for g in saved["groups"])
out["layouts"] = saved.get("layouts")
with open(os.path.join(io_dir, "out.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False)
'''


class LayoutsOnTheCodeOf3319Test(unittest.TestCase):
    """«Как откатить», «Расстановка выходов»: the policy of 3.3.7.21 with the person's templates, a group of «Только
    IPv4» that left an IPv6 exit out and a group on «Остальные» of the left-out ones (S1, ``fallback``) — on the code of
    3.3.7.19 in a process of its own: no error; the left-out exit goes onto a level as a new exit (the last level of
    the group of its key — here «Основная»); the templates and the template of each group kept."""

    def test_rollback(self):
        from kaskad.gw import layouts as L, policy as P
        tmp = tempfile.mkdtemp(prefix="k33721-lay-")
        self.addCleanup(shutil.rmtree, tmp, True)
        old = os.path.join(tmp, "old")
        os.makedirs(old)
        _old_tree(old)
        v4, v6, v6b = "e-0000000a01", "e-0000000a02", "e-0000000a03"
        facts = {"exits": {v4: {"fam": "v4", "cls": "awg31", "node": "n1"}, v6: {"fam": "v6", "cls": "awg31", "node": "n1"},
                           v6b: {"fam": "v6", "cls": "awg31", "node": "n2"}}, "nodes": ["n1", "n2"], "labels": {}}
        doc = P.default_doc("standard")
        doc["layouts"] = [{"id": "l-0a0b0c", "name": "Мой", "rules": [L.rule("v6", ["awg31"])]}]
        doc["groups"][0]["tiers"][0]["exits"] = [v4, v6]
        L.apply(doc, doc["groups"][0], "v4-only", facts, "ru")
        g2 = P.default_group("g-0a0b0c", "abroad", "standard", name="Стриминг", exits=[v6b])
        doc["groups"].append(g2)
        L.apply(doc, g2, "v4-only", facts, "ru")
        self.assertEqual((doc["groups"][0]["layout"]["out"], g2["layout"].get("fallback")), ([v6], True))
        pool = [{"id": e, "role": "abroad", "kind": "awg", "version": "3.1"} for e in (v4, v6, v6b)]
        io_dir = os.path.join(tmp, "io")
        os.makedirs(io_dir)
        with open(os.path.join(io_dir, "in.json"), "w", encoding="utf-8") as f:
            json.dump({"policy": doc, "pool": pool}, f, ensure_ascii=False)
        env = dict(os.environ, KASKAD_ROOT=os.path.join(tmp, "root"), KASKAD_LANG="ru",
                   PYTHONPATH=os.path.join(old, "lib"))
        env.pop("K3_TR_STRICT_LOG", None)
        p = subprocess.run([sys.executable, "-c", LAYOUT_SIDE, io_dir], cwd=old, env=env, capture_output=True,
                           text=True, timeout=300)
        self.assertEqual(p.returncode, 0, p.stderr[-4000:])
        with open(os.path.join(io_dir, "out.json"), encoding="utf-8") as f:
            res = json.load(f)
        self.assertEqual(res["version"], "3.3.7.19")
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["tiers"], {"main": [[v4, v6]], "g-0a0b0c": [[v6b]]})   # back on the last level
        self.assertEqual(res["layout"]["main"]["id"], "v4-only")                   # kept as it was
        self.assertIs(res["layout"]["g-0a0b0c"]["fallback"], True)
        self.assertEqual([x["id"] for x in res["layouts"]], ["l-0a0b0c"])


class OnTheCodeOf3319Test(unittest.TestCase):
    """The records of the exit nodes as 3.3.7.21 writes them (a node Kaskad installed with an exit of «Добавить выход»
    and the cause it cannot sign in; a node taken from a product already there) and the copy of the settings 3.3.7.21
    makes — read by 3.3.7.19 in a process of its own."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="k33721-old-")
        old = os.path.join(cls.tmp, "old")
        os.makedirs(old)
        try:
            _old_tree(old)
        except unittest.SkipTest:
            shutil.rmtree(cls.tmp, True)
            raise
        root, root2, io_dir = (os.path.join(cls.tmp, x) for x in ("root", "root2", "io"))
        for d in (root, root2, io_dir):
            os.makedirs(d)
        with mock.patch.dict(os.environ, {"KASKAD_ROOT": root}):
            cls.new = cls._write_nodes()
            cls.files = backup._nodes_export()
            cls.new_known = dict((rel, bool(backup._known(rel))) for rel in cls.files)
        with open(os.path.join(io_dir, "in.json"), "w", encoding="utf-8") as f:
            json.dump({"files": cls.files, "root2": root2}, f, ensure_ascii=False)
        env = dict(os.environ, KASKAD_ROOT=root, KASKAD_LANG="ru", PYTHONPATH=os.path.join(old, "lib"))
        env.pop("K3_TR_STRICT_LOG", None)          # the strictness of the old texts is not under test here
        p = subprocess.run([sys.executable, "-c", OLD_SIDE, io_dir], cwd=old, env=env, capture_output=True,
                           text=True, timeout=300)
        if p.returncode != 0:
            raise AssertionError("3.3.7.19 side:\n" + p.stderr[-6000:])
        with open(os.path.join(io_dir, "out.json"), encoding="utf-8") as f:
            cls.old = json.load(f)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    @staticmethod
    def _write_nodes():
        """Two nodes through the store of 3.3.7.21 (its writes: add_node, update_node, add_exit, node_op)."""
        base = {"port": 22, "fp": "SHA256:x", "key_type": "ssh-ed25519", "created": 1, "updated": 1, "code": None,
                "detail": {}, "enrolled": True, "bound": True, "group": None, "facts": {}, "addr4": None, "addr6": None,
                "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite", "domain": None,
                              "replayed": False, "ports": []}]}
        a = dict(base, id="n-0a0a0a0a", host="192.0.2.10", iid="0a0a0a0a0a0a0a0a", state="ready",
                 addr4="192.0.2.10", addr6="2001:db8::10",
                 exits=[{"name": "k-0a0a0a0a-awg2-v4", "id": "e-0a0a0a01", "family": 4, "kind": "awg"}])
        b = dict(base, id="n-0b0b0b0b", host="192.0.2.11", iid="0b0b0b0b0b0b0b0b", state="ready", addr4="192.0.2.11",
                 installed_by_kaskad=False,                                # flow._take
                 exits=[{"name": "k-0b0b0b0b-awg2-v4", "id": "e-0b0b0b01", "family": 4, "kind": "awg"}])
        for n in (a, b):
            store.add_node(n)
            store._mkdir(store.node_dir(n["id"]))
            for name in ("key", "key.pub", "known_hosts"):
                with open(os.path.join(store.node_dir(n["id"]), name), "w") as f:
                    f.write("%s of %s\n" % (name, n["id"]))
            with store.node_op(n["id"], manage._busy):                 # leaves its lock file .op in the directory
                pass
        store.add_exit(a["id"], manage._record({"name": "k-0a0a0a0a-awg2-v6", "family": 6, "kind": "awg",
                                                "addr": "2001:db8::10", "profile": "awg2"}, "e-0a0a0a02"))
        store.update_node(a["id"], addrs=[{"family": 4, "addr": "192.0.2.10"}, {"family": 6, "addr": "2001:db8::10"}],
                          reach="E_SSH_HOSTKEY")                           # manage.check, Н-67
        store.set_label(a["id"], name="Хельсинки · основная", tags=["FI", "Aeza"])   # NODE-W5: PATCH / gw exit-node rename, tag
        return dict((n["id"], n) for n in store.load()["nodes"])

    def test_it_is_3_3_7_19(self):
        self.assertEqual(self.old["version"], "3.3.7.19")

    def test_the_steps_it_does_not_know(self):
        """Step 1: «удаляется с ноды» and «Удалить всё с ноды» are not 3.3.7.19's; step 2: neither are the actions of
        the exits (user-add / user-del) — its del takes the exits out of the pool only."""
        self.assertNotIn("purging", self.old["running"])
        self.assertNotIn("purge", self.old["delete_args"])
        self.assertNotIn("user-add", self.old["actions"])
        self.assertNotIn("user-del", self.old["actions"])

    def test_it_understands_the_mediator_of_3_3_7_21(self):
        """The mediator 1.1.0 keeps every action of 1.0.0 with its arity and the contract 1 3.3.7.19 checks."""
        self.assertIn(1, agent.CONTRACT)
        for a in self.old["actions"]:
            self.assertIn(a, agent.ACTIONS)
            self.assertEqual(agent.ARITY[a], self.old["arity"][a], a)

    def test_it_reads_and_keeps_the_records(self):
        self.assertEqual(self.old["ids"], list(self.new))
        for pub in self.old["public"]:
            self.assertEqual([e["name"] for e in pub["exits"]], [e["name"] for e in self.new[pub["id"]]["exits"]])
            self.assertFalse(pub["text"].startswith("gw_nodes."), pub["text"])
        kept = dict((n["id"], n) for n in self.old["kept"])
        for nid, n in self.new.items():
            for k in ("installed_by_kaskad", "reach", "addrs", "exits", "name", "tags"):
                self.assertEqual(kept[nid].get(k), n.get(k), (nid, k))
        self.assertEqual((kept["n-0a0a0a0a"]["name"], kept["n-0a0a0a0a"]["tags"]), ("Хельсинки · основная", ["FI", "Aeza"]))
        self.assertEqual([p["host"] for p in self.old["public"]], ["192.0.2.10", "192.0.2.11"])   # its rows: the address
        self.assertIs(kept["n-0b0b0b0b"]["installed_by_kaskad"], False)   # back on 3.3.7.21: still no «purge» of it
        self.assertEqual(kept["n-0a0a0a0a"]["exits"][1]["addr"], "2001:db8::10")

    def test_the_copy_of_the_settings_goes_both_ways(self):
        self.assertTrue(self.files)
        self.assertFalse([r for r in self.files if r.endswith("/.op")], "the lock of a node is not in the copy")
        self.assertTrue(all(self.new_known.values()), self.new_known)
        self.assertTrue(all(self.old["known"].values()), self.old["known"])
        self.assertEqual(self.old["imported"], 2)
        after = dict((n["id"], n) for n in self.old["after"])
        for nid, n in self.new.items():
            self.assertEqual(after[nid], n)
        self.assertEqual(self.old["after_files"], ["key", "key.pub", "known_hosts"])

    def test_this_version_reads_a_record_of_3_3_7_19(self):
        """«и наоборот»: a record without the fields of 3.3.7.21 — installed by Kaskad, its exits without an address."""
        n = {"id": "n-0c0c0c0c", "host": "192.0.2.12", "port": 22, "state": "ready", "exits": [
            {"name": "k-0c0c0c0c-awg2-v4", "id": "e-0c0c0c01", "family": 4, "kind": "awg"}]}
        base = tempfile.mkdtemp(prefix="k33721-")
        self.addCleanup(shutil.rmtree, base, True)
        with mock.patch.dict(os.environ, {"KASKAD_ROOT": base}):
            pub = flow.public(n, snap={})
        self.assertTrue(pub["installed_by_kaskad"])
        self.assertEqual([e["name"] for e in pub["exits"]], ["k-0c0c0c0c-awg2-v4"])


class LayoutDetectorWaitsForTheWidthTest(unittest.TestCase):
    """REV-RC-33721 (full run 13.11, «overview?tab=schedule 390 light ru: cut … Тёмная тема 379…419 в 72…378»): the
    layout detector measured a view before the page handled its «resize» (Chrome dispatches it with the next frame) —
    the desktop frame at 390. ``view`` now waits two frames and the panel's device of the width; its media query is the
    panel's own PHONE_MQ (a change of the breakpoint changes both)."""

    def test_view_waits_and_the_phone_query_is_the_panels(self):
        src = text("tools/k3_layout_check.mjs")
        view = src[src.index("const view = async (w, h = 900) => {"):]
        view = view[:view.index("\n};\n")]
        self.assertIn("await js(VIEW_FRAMES)", view)
        self.assertIn("await until(VIEW_DEVICE, 3000)", view)
        self.assertIn("requestAnimationFrame(() => requestAnimationFrame(", src)
        phone = re.search(r'const PHONE_MQ = "([^"]+)";', text("lib/kaskad/panel/static/app.js")).group(1)
        self.assertIn('matchMedia("%s").matches ? "phone" : "desktop"' % phone, src)


if __name__ == "__main__":
    unittest.main()
