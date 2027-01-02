"""B6-1 (3.3.7.25, stand 3.3.7.24): a hot apply that replaces the whole routing (``plan["routing"]``) logged «GW xray:
без перезапуска — клиентов +0 −0, правил +0 −0» — read as «nothing applied». Now the line says the routing was
replaced (and how many rules it has); exits put or taken without a restart add their counts. RU and EN — the journal
in the language of the server; numbers 1, 2, 5, 21 read the same in both (no plural forms)."""

import unittest
from unittest import mock

from kaskad.gw import xray
from tests.serverlang import server


def run(plan, lang):
    logs, calls = [], []
    with server(lang), mock.patch.object(xray.util, "log_action", side_effect=logs.append):
        ok = xray._hot_calls(plan, "--server=x", lambda doc: "/f", lambda a: calls.append(a) or True)
    return ok, logs


def rules(n):
    return [{"ruleTag": "r%d" % i, "outboundTag": "direct"} for i in range(n)]


class HotLogTest(unittest.TestCase):
    def test_whole_routing_says_replaced(self):
        for lang, want in (("ru", "маршрутизация заменена целиком (правил: 5), клиентов +0 −0"),
                           ("en", "no restart — routing replaced in full (rules: 5), clients +0 −0")):
            with self.subTest(lang=lang):
                ok, logs = run({"routing": {"rules": rules(5), "balancers": []}}, lang)
                self.assertTrue(ok)
                self.assertEqual(len(logs), 1, logs)
                self.assertIn(want, logs[0])
                self.assertNotIn("+0 −0, ", logs[0].split("(")[0])            # not the «nothing applied» line
                self.assertNotIn("правил +0" if lang == "ru" else "rules +0", logs[0])

    def test_numbers_1_2_21_no_plural_forms(self):
        for n in (1, 2, 21):
            for lang, want in (("ru", "(правил: %d)" % n), ("en", "(rules: %d)" % n)):
                _, logs = run({"routing": {"rules": rules(n)}}, lang)
                self.assertIn(want, logs[0])

    def test_rules_and_clients_line_unchanged(self):
        plan = {"add_rules": rules(2), "rm_rules": ["old"], "add_users": [], "rm_users": []}
        _, logs = run(plan, "ru")
        self.assertEqual(logs, ["GW xray: без перезапуска — клиентов +0 −0, правил +2 −1"])

    def test_exits_counted(self):
        """A key of a VLESS exit replaced: the same tag in add and rm, no rule changed — not «+0 −0» only.
        3.3.7.26: and not «+1 −1» either — a tag taken and put back is one exit replaced."""
        ob = {"tag": "ex-e-0123456789", "protocol": "vless"}
        plan = {"add_outbounds": [ob], "rm_outbounds": ["ex-e-0123456789"]}
        for lang, want in (("ru", "клиентов +0 −0, правил +0 −0, выходов заменено 1"),
                           ("en", "clients +0 −0, rules +0 −0, exits replaced 1")):
            _, logs = run(plan, lang)
            self.assertTrue(logs[0].endswith(want), logs)
        _, logs = run({"routing": {"rules": rules(3)}, "add_outbounds": [ob]}, "ru")
        self.assertTrue(logs[0].endswith("(правил: 3), клиентов +0 −0, выходов +1 −0"), logs)

    def test_leg_swap_four_replaced_not_removed(self):
        """Stand 3.3.7.25: a live leg swap logged «выходов +4 −4» — read as «four exits removed». Four tags taken and
        put back: «выходов заменено 4»; a pure add or removal in the same apply keeps its own counts."""
        tags = ["ex-e-%d" % i for i in range(4)]
        plan = {"add_outbounds": [{"tag": t, "protocol": "vless"} for t in tags], "rm_outbounds": list(tags)}
        for lang, want, bad in (("ru", "выходов заменено 4", "+4 −4"), ("en", "exits replaced 4", "+4 −4")):
            _, logs = run(plan, lang)
            self.assertTrue(logs[0].endswith(want), logs)
            self.assertNotIn(bad, logs[0])
        mixed = {"add_outbounds": [{"tag": t} for t in tags + ["ex-new"]], "rm_outbounds": tags + ["ex-old", "ex-old2"]}
        for lang, want in (("ru", "выходов +1 −2, заменено 4"), ("en", "exits +1 −2, replaced 4")):
            _, logs = run(mixed, lang)
            self.assertTrue(logs[0].endswith(want), logs)


if __name__ == "__main__":
    unittest.main()
