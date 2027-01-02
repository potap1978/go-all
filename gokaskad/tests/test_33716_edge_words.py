"""3.3.7.16: the words of the guard «замолчал» lead to what is there. Its view in the panel («Вернуть» on «Адреса» and
the switch «Убирать замолчавшие») went with Ш13 and is not in this release; the SSH menu and the bot have no item for
it either — the way is the command line (``kaskadctl gw addresses back <IP>``, ``gw addresses give --drop-dark on``)
and MCP (``gateway_addresses_back``, ``gateway_addresses_give``).

* while the panel has no view of the guard, no text about it (``gw_edge.*`` and any text of a catalog that names the
  guard) names a place of the panel: a button, a switch, a page;
* every ``kaskadctl …`` of the words of the guard is parsed by the real parser of kaskadctl into the command it means;
  «вернуть» names ``gw addresses back`` with the address of the event, «выключено» — ``give --drop-dark on``;
* «SSH-меню 17 → 4» of «адрес для клиентов замолчал» is the item «Адрес для клиентов» of the menu."""

import contextlib
import io
import json
import os
import re
import unittest

from kaskad import cli
from kaskad.gw import cli_addr, edge
from tests.test_3371_release import ROOT, text

LANGS = ("ru", "en")
CATALOG = os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog")
# a place of the panel in the words (RU and EN): the labels of the cut view and the words for a button, a switch, a page
PANEL = re.compile(r"«Вернуть»|“Return”|«Адреса»|“Addresses”|страниц|переключател|кнопк|\bpage\b|\bbutton\b|\bswitch\b",
                   re.I)
GUARD = re.compile(r"замолч|went silent|“went silent”", re.I)
_TOKEN = r"(?:--?[a-z0-9-]+|[a-z0-9-]+|\{\w+\}|<[^>]+>)"
CMD = re.compile(r"kaskadctl (%s(?: %s)*)" % (_TOKEN, _TOKEN))
SAMPLE = "192.0.2.7"                                    # an address of the documentation for {ip} and <адрес>
BACK = ("gw_edge.event.dark", "gw_edge.event.dark_again", "gw_edge.event.back_traffic")
DROP_ON = ("gw_edge.event.dark_kept", "gw_edge.event.dark_again_kept")


def _cat(lang, name):
    with open(os.path.join(CATALOG, lang, name), encoding="utf-8") as f:
        return json.load(f)


def _guard_texts(lang):
    """{key: text} of every catalog of ``lang`` that is about the guard: all of gw_edge and any text naming it."""
    out = {}
    for name in sorted(os.listdir(os.path.join(CATALOG, lang))):
        if not name.endswith(".json"):
            continue
        for k, v in _cat(lang, name).items():
            if isinstance(v, str) and (k.startswith("gw_edge.") or GUARD.search(v)):
                out[k] = v
    return out


def _view():
    """The panel draws the guard: its client calls «Вернуть» or the page of the addresses sends ``drop_dark``."""
    app = text("lib", "kaskad", "panel", "static", "app.js")
    page = text("lib", "kaskad", "panel", "static", "pages", "addresses.js")
    return "/api/gw/addresses/back" in app or "drop_dark" in app or "drop_dark" in page


def _parse(cmd):
    """``kaskadctl <cmd>`` through the parser kaskadctl builds: the placeholders as a real address. -> args."""
    argv = [SAMPLE if re.fullmatch(r"\{\w+\}|<[^>]+>", w) else w for w in cmd.split()]
    err = io.StringIO()
    try:
        with contextlib.redirect_stderr(err):
            return cli.build_parser().parse_args(argv)
    except SystemExit:
        raise AssertionError("kaskadctl %s: %s" % (cmd, err.getvalue().strip()[-300:]))


class EdgeWordsTest(unittest.TestCase):
    def test_no_place_of_the_panel_while_it_has_no_view(self):
        if _view():
            self.skipTest("the view of the guard is in the panel (Ш13): its labels may be named — check them")
        for lang in LANGS:
            texts = _guard_texts(lang)
            self.assertIn("gw_edge.event.dark", texts, lang)
            bad = {k: v for k, v in texts.items() if PANEL.search(v)}
            self.assertEqual(bad, {}, lang)

    def test_the_commands_of_the_words_are_real(self):
        for lang in LANGS:
            cat = _cat(lang, "gw_edge.json")
            seen = 0
            for k, v in cat.items():
                for cmd in CMD.findall(v):
                    args = _parse(cmd)
                    self.assertTrue(callable(getattr(args, "func", None)), (lang, k, cmd))
                    seen += 1
            self.assertGreaterEqual(seen, len(BACK) + len(DROP_ON) + 1, lang)       # + «gw host <адрес>»
            for k in BACK:
                cmds = CMD.findall(cat[k])
                self.assertIn("gw addresses back {ip}", cmds, (lang, k))
                self.assertIs(_parse("gw addresses back {ip}").func, cli_addr.cmd_back)
            for k in DROP_ON:
                cmds = CMD.findall(cat[k])
                self.assertIn("gw addresses give --drop-dark on", cmds, (lang, k))
                args = _parse("gw addresses give --drop-dark on")
                self.assertEqual((args.func, args.drop_dark), (cli_addr.cmd_give, "on"))

    def test_the_words_said_name_the_address_of_the_event(self):
        a = {"n": 2, "ip": "192.0.2.12", "fam": 4, "devs": 2, "files": 0, "since": 1, "min": 20}
        for lang in LANGS:
            for extra, cmd in (({}, "back"), ({"reminder": True}, "back"), ({"kept": True}, "--drop-dark on"),
                               ({"kept": True, "reminder": True}, "--drop-dark on")):
                said = edge.said("addr_dark", dict(a, **extra), lang)
                self.assertIn(cmd, said, (lang, extra))
                if cmd == "back":
                    self.assertIn("kaskadctl gw addresses back 192.0.2.12", said, (lang, extra))
            said = edge.said("addr_back", dict(a, by="traffic"), lang)
            self.assertIn("kaskadctl gw addresses back 192.0.2.12", said, lang)
            self.assertNotIn("kaskadctl", edge.said("addr_back", dict(a, by="button"), lang), lang)

    def test_the_ssh_menu_item_of_the_client_address(self):
        sh = text("install.sh")
        self.assertIn("            4) k3_gw_host_menu ;;", sh)
        self.assertIn("# «Адрес для клиентов» (17 → 4).", sh)
        for lang, w in (("ru", "SSH-меню 17 → 4"), ("en", "SSH menu 17 → 4")):
            self.assertIn(w, _cat(lang, "gw_edge.json")["gw_edge.event.dark_host"], lang)


if __name__ == "__main__":
    unittest.main()
