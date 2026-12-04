"""3.3.7.16 README «Как откатить» (RU and *In English.*): besides IPv6 for devices — TrustTunnel and the shared 443
(``kaskadctl site shared443 off`` → ``kaskadctl gw tt-down`` → the version, SPEC-TT §7.2) and what the accounting by
address (Ш8, ``gw/edgenet.py``) leaves in nft after a rollback to 3.3.7.15 and how to take it away. The names are those
of the code: the chains and sets of the accounting, the leftovers of ``tt-down`` (``tt.down`` without ``purge``), the
files of the guard, the replies of ``gw tt-down`` the README quotes; every command parses with kaskadctl."""

import contextlib
import io
import re
import unittest

from kaskad import cli, compat, paths, state
from kaskad.gw import edge, edgenet, exit_tt, exits, net, v6net, v6sys
from kaskad.gw.inbounds import tt
from kaskad.i18n import tr
from tests.test_33715_release import _js
from tests.test_3371_release import text


def _section():
    readme = text("README.md")
    part = readme[readme.index("### Как откатить"):]
    part = part[:part.index("\n### ", 1)]
    ru, en = part.split("*In English.*", 1)
    return ru, en


def _order(s, *words):
    at = [s.index(w) for w in words]
    return at == sorted(at)


def _flat(s):
    """The text in one line: a phrase the README wraps reads as one."""
    return re.sub(r"\s+", " ", s)


def _block(s, head):
    """The block of ``s`` from its bold heading ``head`` to the next bold heading (or the end), in one line."""
    at = s.index("**%s**" % head)
    nxt = s.find("\n**", at + 1)
    return _flat(s[at:] if nxt < 0 else s[at:nxt])


def _page(lang, name):
    return _js(lang, "pages/%s-i18n-%%s.js" % name)


HANDOUT = {"ru": "Выдача по нескольким IP, группы пользователей и шаблоны",
           "en": "The hand-out over several IPs, user groups and templates"}


class RollbackReadmeTest(unittest.TestCase):
    def setUp(self):
        self.ru, self.en = _section()

    def test_the_order(self):
        # REV-release-3316 П-6: the version goes back after tt-down, the accounting by address is taken away after it
        for lang, s, ver, edge_off in (("ru", self.ru, "откат версии", "снять учёт по адресам"),
                                       ("en", self.en, "the rollback of the version", "the accounting by address goes")):
            self.assertTrue(_order(s, "kaskadctl gw v6 off --yes", "kaskadctl site shared443 off",
                                   "kaskadctl gw tt-down", ver, edge_off), lang)
            self.assertIn("kaskadctl site shared443 status", s, lang)
        self.assertTrue(_order(self.ru[self.ru.index("Откат с 3.3.7.16 на 3.3.7.15"):],
                               "kaskadctl gw tt-down", "откат версии", "nft flush chain"))
        # П-4: the IPv6 step 1 sends to the steps of TrustTunnel and 443 before the version, not «straight to it»
        self.assertNotIn("обычный откат версии", self.ru)
        for s, w in ((self.ru, "Потом — шаги ниже про TrustTunnel и общий порт 443"),
                     (self.en, "Then — the steps below on TrustTunnel and the shared port")):
            self.assertLess(s.index("kaskadctl gw v6 off --yes`. "), s.index(w))
        # the IPv6 block keeps its place and words (tests/gw/test_v6_api.py reads the same section)
        self.assertIn("перед откатом на версию 3.3.7.15 или более раннюю, где его нет", self.ru)

    def test_the_commands_parse(self):
        for argv in (["site", "shared443", "off"], ["site", "shared443", "status"], ["gw", "tt-down"],
                     ["gw", "v6", "off", "--yes"]):
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    args = cli.build_parser().parse_args(argv)
            except SystemExit:
                self.fail("kaskadctl %s: %s" % (" ".join(argv), err.getvalue()[-300:]))
            self.assertTrue(callable(getattr(args, "func", None)), argv)

    def test_the_replies_of_tt_down_quoted(self):
        for lang, s, q in (("ru", self.ru, "«%s»"), ("en", self.en, '"%s"')):
            nxt = tr("gw_tt_cli.down.next", lang).split(".")[0]
            part = tr("gw_tt_cli.down.partial", lang).split(" — ")[0]
            self.assertIn(q % nxt, s, lang)
            self.assertIn(q % part, s, lang)

    def test_what_tt_down_leaves(self):
        left = [d for d in tt.PURGE_DIRS if not d.startswith("/run")]
        self.assertEqual(len(left), 5)
        for lang, s in (("ru", self.ru), ("en", self.en)):
            for w in left + [tt.USER, tt.TTC_USER, tt.SNI_USER]:
                self.assertIn("`%s`" % w, s, lang)

    def test_the_secrets_tt_down_leaves(self):
        """REV-release-3316 П-5: ``tt.down`` without ``purge`` keeps the passwords of the devices, the configs of the
        exits and the copy of the private key — the README names them and how to delete them."""
        etc = "/etc/kaskad/gw/" + tt.KIND
        self.assertIn(etc, tt.PURGE_DIRS)
        self.assertIn(exit_tt.CONF_DIR, tt.PURGE_DIRS)
        self.assertIn(tt.RUN_DIR, tt.PURGE_DIRS)
        files = ["%s/%s" % (etc, tt.CRED_NAME), "%s/*.toml" % exit_tt.CONF_DIR, "%s/tls/key.pem" % tt.RUN_DIR]
        rm = "rm -r %s %s %s" % (etc, exit_tt.CONF_DIR, tt.RUN_DIR)
        for lang, s in (("ru", self.ru), ("en", self.en)):
            for w in files + [rm]:
                self.assertIn("`%s`" % w, s, lang)

    def test_ipv6_for_devices_in_english(self):
        """REV-release-3316 З-3: the steps of IPv6 for devices are in English too — the names of the code that
        tests/gw/test_v6_api.py checks in the Russian part, and no «above, in Russian»."""
        self.assertNotIn("in Russian", self.en)
        need = ["kaskadctl gw v6 off --yes", "kaskadctl gw v6 show", "/etc/kaskad/gw/" + v6sys.RECORD, v6sys.SYSCTL_FILE,
                "%s/*.network.d/%s" % (v6sys.NETWORK_DIR, v6sys.DROPIN), v6sys.FORWARDING, "accept_ra",
                "Do not set `forwarding=0` blindly", "--comment " + compat.COMMENT + " ", compat.COMMENT_IN,
                "--mark 0x%08x/0x%08x" % (state.MARK, state.MARK_MASK), "fwmark 0x%x/0xff00 lookup %d" % (
                    exits.VLESS_MARK_BASE, net.ROUTE_TABLE), "lookup %d" % net.KILL_TABLE,
                "local ::/0 dev lo table %d" % net.ROUTE_TABLE, "unreachable default table %d" % net.KILL_TABLE, ".ovpn",
                '"%s"' % tr("gw_v6.cli.ovpn", "en", who="").split(" (")[0], "menu 15"]
        need += [u[:-len(".service")] for u in v6net.DNS6_UNITS] + list(v6net.DNS6_UNITS)
        self.assertEqual([n for n in need if n not in self.en], [])
        v6_en = self.en[self.en.index("**IPv6 for devices"):]
        self.assertLess(v6_en.index("gw v6 off --yes"), v6_en.index("sysctl -w"))
        self.assertIn("«%s»" % tr("gw_v6.cli.ovpn", "ru", who="").split(" (")[0], self.ru)

    def test_the_hand_out_groups_and_templates(self):
        """REV-release-3316 С-1 (SPEC-R4 §6.2, SPEC-R2 «Как откатить выпуск»): what a rollback to 3.3.7.15 changes in
        the subscriptions (IPv4 — the client address for all, IPv6 rows for all, the old order without the recipes),
        what stays and does not act (the roles stay, pins, «Как раздавать», the rotation, the guard, groups, templates,
        recipes), the path the same, and what the update back does (an edit of the old version — «своё»)."""
        for lang, s, q, act in (("ru", self.ru, "«%s»", "не действуют"), ("en", self.en, '"%s"', "do not act")):
            part = _block(s, HANDOUT[lang])
            adr, sr, core = _page(lang, "addresses"), _page(lang, "sub-recipe"), _js(lang)
            self.assertIn(sr["sr.a.host"].lower(), part.lower(), lang)                  # «адрес для клиентов»
            for w in (adr["adr.seg.accept_give"], adr["adr.seg.off"], adr["adr.how"], core["pth.addr.v6"],
                      core["pth.addr.pin"], sr["sr.name"], core["lv.src.own"]):
                self.assertIn(q % w, part, lang)
            for w in (act, "`--rotate`", "3.3.7.15", "3.3.7.16", "VLESS", "Hysteria2",
                      q % core["pth.addr.reAddr"].split(" — ")[-1]):                   # «выдайте заново»
                self.assertIn(w, part, lang)
        # the summary says these need no step before the rollback
        self.assertIn("шагов до отката не требуют", _flat(self.ru))
        self.assertIn("need no steps before the rollback", _flat(self.en))

    def test_the_accounting_by_address(self):
        T4, T6 = edgenet.TABLE, edgenet.TABLE6
        C4, C6 = edgenet.FAMS[4]["chain"], edgenet.FAMS[6]["chain"]
        sets4, sets6 = edgenet.FAMS[4]["sets"], edgenet.FAMS[6]["sets"]
        self.assertEqual(sets4, (edgenet.SET, edgenet.SET_RU))
        cmds = ["nft flush chain %s %s" % (T4, C4), "nft delete chain %s %s" % (T4, C4)]
        cmds += ["nft delete set %s %s" % (T4, n) for n in sets4]
        cmds += ["nft flush chain %s %s" % (T6, C6), "nft delete chain %s %s" % (T6, C6)]
        cmds += ["nft delete set %s %s" % (T6, n) for n in sets6]
        self.assertEqual([c for c in cmds if c not in self.ru], [])
        self.assertTrue(_order(self.ru, *cmds[:4]))                       # the chain before the sets it looks up
        self.assertTrue(_order(self.ru, *cmds[4:]))
        # «правило gw_edge ссылается на набор gw_ru»: the rule «из России» looks the source up in gw_ru
        self.assertIn("@" + net.RU, edgenet.rules(4, ru=True)[1][0])
        self.assertEqual(edgenet.EVERY, 120)                              # «раз в 2 мин» / "every 2 min"
        var = paths.gw_var_dir()[len(paths.root()):]          # the path of the machine, whatever KASKAD_ROOT a test left
        files = [var + "/" + edgenet.HIST_NAME, edgenet.DAY_NAME, edge.NAME]
        for lang, s in (("ru", self.ru), ("en", self.en)):
            for w in [C4, edgenet.SET_RU, C6, T4, T6, net.RU, "policy accept"] + files:
                self.assertIn(w, s, lang)
            self.assertIn("2 мин" if lang == "ru" else "2 min", s, lang)
        # REV-release-3316 П-2: the sets are seen too; the old version does not «refuse» — it recreates the table
        self.assertIn("nft list sets | grep gw_edge", self.ru)
        for s, w in ((self.ru, "может отказать"), (self.en, "may be refused")):
            self.assertNotIn(w, s)
        for s, w in ((self.ru, "пересоздаёт всю таблицу `%s`" % T4), (self.en, "creates the whole table `%s` anew" % T4)):
            self.assertIn(w, _flat(s))


if __name__ == "__main__":
    unittest.main()
