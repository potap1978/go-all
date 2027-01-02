"""«Схема»: the card of a plain WireGuard exit says «Выход · WireGuard» (3.3.7.23, stand T-release-33723 2c, LV5).

``gw/exits.py`` marks a pool line of a WireGuard key without AmneziaWG parameters ``wg``; ``scheme.pool_exits`` kept
only the keys of ``_PUBLIC_EXIT`` and dropped it, so ``/api/scheme`` never had it and graph.js ``exitKindText`` said
«Выход · AmneziaWG». Here the pool line goes through the real parser, ``pool_exits`` and ``scheme.build``; the data of
the card is fed to the real ``exitKindText`` of graph.js."""

import json
import shutil
import unittest

from kaskad import state
from kaskad.gw import exits
from kaskad.panel import scheme
from tests.panel import test_scheme_live_bits as LB
from tests.test_gw_exits import conf_of
from tests.test_panel_scheme import SchemeCase


class WireGuardCardTest(SchemeCase):
    def setUp(self):
        super().setUp()
        from tests.fakes_gw import install_parser
        install_parser()

    def card(self):
        from tests.fakes_gw import VLESS_A, awg_line, write_pool
        parser = exits.load_parser()
        (wg,) = parser.extract(conf_of("wg"))
        awg = awg_line(2)
        st = self.scenario()
        write_pool([VLESS_A, wg, awg])
        wid, aid = exits.exit_id(wg), exits.exit_id(awg)
        st["gateway"]["users"][1]["route"] = {"via": "exit:" + wid, "fail": "block"}
        state.save(st)
        scheme._pool_cache.clear()
        g = self.graph()
        return self.node(g, "exit:" + wid)["data"], self.node(g, "exit:" + aid)["data"]

    def test_the_pool_of_the_scheme_keeps_the_wireguard_mark(self):
        wg, awg = self.card()
        self.assertEqual((wg["kind"], wg.get("wg")), ("awg", True))
        self.assertFalse(awg.get("wg"))

    @unittest.skipUnless(shutil.which("node"), "нет node: функции graph.js не запустить")
    def test_the_card_says_wireguard(self):
        wg, awg = self.card()
        out = LB.run("console.log(JSON.stringify([exitKindText(%s), exitKindText(%s)]));"
                     % (json.dumps(wg), json.dumps(awg)))
        self.assertEqual(out, ["graph.exit.kind.wg", "graph.exit.kind.awg"])


if __name__ == "__main__":
    unittest.main()
