"""REV-338 З-1 (решение координатора 19.10): поведение не меняем — без выходов и при «напрямую» у кого-то на узле
``fail-block`` людей «всё через выход» стоит выше их правил, поэтому у них с «Россия напрямую» российские сайты закрыты
и по имени, и по адресу. Тексты говорят это правдиво: строка панели ``ep.dnsMainBlock`` — «российские сайты не
откроются» без «по имени» и без слов про DNS; Р-Г9 и «Что нового» следующего выпуска (RU и EN) — о случае целиком."""
# k3-select: files=README.md,docs/k3/SPEC-stage1-exit-groups.md,lib/kaskad/panel/static/pages/exits-groups-i18n-*.js
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def text(*name):
    with open(os.path.join(ROOT, *name), encoding="utf-8") as f:
        return f.read()


def flat(s):
    return re.sub(r"\s+", " ", s)


def panel_line(lang, key):
    src = text("lib", "kaskad", "panel", "static", "pages", "exits-groups-i18n-%s.js" % lang)
    return json.loads('"%s"' % re.search(r'^  "%s": "((?:[^"\\]|\\.)*)"' % re.escape(key), src, re.M).group(1))


class DnsMainBlockLineTest(unittest.TestCase):
    def test_no_by_name_no_dns(self):
        ru, en = panel_line("ru", "ep.dnsMainBlock"), panel_line("en", "ep.dnsMainBlock")
        # 3.3.7.25 (B1-a, variant В): the kernel devices of «Россия напрямую» get the names of the list «напрямую»
        # from kaskad-gw-dnsru; the xray devices (one DNS of xray for all) still do not — the line says both
        self.assertIn("откроются только российские сайты из списка «Сайты России — напрямую» — у пользователей с "
                      "«Россия напрямую»", ru)
        self.assertIn("only Russian sites from the “Russian sites — direct” list will open — for users with "
                      "“Russian sites direct”", en)
        # T-25 (С-1 of the stand): «direct» keeps UseIPv4 — on VLESS and the like the sites of the list open after two
        # failed lookups of xray through the pool (≈ 15 s); the AmneziaWG legs are ForceIPv4 (no name past the pool)
        self.assertIn("На VLESS и похожих протоколах они открываются с задержкой — 15–20 секунд", ru)
        self.assertIn("On VLESS and similar protocols they open with a delay of 15–20 seconds", en)
        # REV-25 Z3: the router's exception is of the VLESS-like devices only (§4.4), never of the whole group — as in
        # ep.dnsRuGroup
        self.assertIn("Исключение — устройства на VLESS и похожих протоколах во внутренней группе", ru)
        self.assertIn("The exception is devices on VLESS and similar protocols in a domestic group", en)
        for line in (panel_line("ru", "ep.dnsRuGroup"), panel_line("en", "ep.dnsRuGroup")):
            self.assertTrue("Исключение — устройства на VLESS" in line or "The exception is devices on VLESS" in line)
        self.assertNotIn("по имени", ru)
        self.assertNotIn("by name", en)
        for line in (ru, en):
            self.assertNotIn("DNS", line)

    def test_ru_group_line_says_the_same(self):
        # REV-338-2 П-1: «по имени» is not the whole truth — with no exit drawn the fail-block closes them altogether
        ru, en = panel_line("ru", "ep.dnsRuGroup"), panel_line("en", "ep.dnsRuGroup")
        # 3.3.7.25: only while their Russian traffic goes from the node (gw_rx 0x201), never through the group's exit
        self.assertIn("у пользователей этой группы откроются только российские сайты из списка «Сайты России — "
                      "напрямую» и только пока их российский трафик идёт с сервера напрямую, а не через выход группы", ru)
        self.assertIn("users of this group get only Russian sites from the “Russian sites — direct” list, and only "
                      "while their Russian traffic goes directly from the server, not through the group’s exit", en)
        self.assertIn("На VLESS и похожих протоколах они открываются с задержкой — 15–20 секунд", ru)
        self.assertIn("On VLESS and similar protocols they open with a delay of 15–20 seconds", en)
        self.assertNotIn("по имени", ru)
        self.assertNotIn("by name", en)

    def test_no_untrue_vless_line(self):
        # T-25: «не откроются и они» was untrue (С-1 of the stand); the lines are shorter than they were (599/541 RU,
        # 667/615 EN characters before T-25)
        for key, most in (("ep.dnsMainBlock", (599, 667)), ("ep.dnsRuGroup", (541, 615))):
            ru, en = panel_line("ru", key), panel_line("en", key)
            self.assertNotIn("не откроются и они", ru)
            self.assertNotIn("won’t open either", en)
            self.assertLess(len(ru), most[0], key)
            self.assertLess(len(en), most[1], key)


class NotesTest(unittest.TestCase):
    def test_rg9_says_the_case(self):
        row = next(ln for ln in text("docs", "k3", "SPEC-stage1-exit-groups.md").splitlines()
                   if ln.startswith("| Р-Г9."))
        for words in ("ни одного включённого выхода (нет, выключены владельцем или сняты квотой",
                      "лежащие выходы сюда не относятся", "а у кого-то на узле маршрут «напрямую»", "«Россия напрямую»",
                      "закрыты и по имени, и по адресу", "мимо выхода", "fail-block"):
            self.assertIn(words, row)

    def test_whats_new_of_the_next_release(self):
        readme = text("README.md")
        i = readme.index("### Что нового")
        m = re.compile(r"(?m)^\*\*(3\.3\.7\.1) — ").search(readme, i)    # 3.3.7.1 (3.3.7.2 is above it now)
        self.assertIsNotNone(m)
        nxt = re.compile(r"(?m)^\*\*\d+(?:\.\d+){2,3} — ").search(readme, m.end())
        ru, sep, en = readme[m.start():nxt.start()].partition("*In English.*")
        self.assertTrue(sep)
        ru, en = flat(ru), flat(en)
        # REV-338-2 З-1: the case is «no exit turned on», not «exits down»; the leak (names past the exit) is said
        self.assertIn("Ни одного включённого выхода** (не добавлены, выключены или сняты квотой)", ru)
        self.assertIn("у кого-то на сервере маршрут «напрямую»", ru)
        self.assertIn("адреса сайтов остальных людей мимо выхода", ru)
        self.assertIn("«Россия напрямую»", ru)
        # REV-3371 З-1: «раньше открывались» — только о VLESS и SOCKS5 (Hysteria2 в 3.3.7 не было); Hysteria2 — без
        # «UDP у хостера не проверено» (такого предупреждения нет), с мобильными сетями РФ, запасным VLESS и роутерами
        self.assertIn("ни по имени, ни по адресу — на VLESS и SOCKS5 раньше открывались, на новом Hysteria2 так же закрыты", ru)
        self.assertNotIn("у хостера", ru)
        self.assertIn("Блокировки UDP в мобильных сетях РФ не проверены — если не подключается, VLESS (TCP)", ru)
        self.assertIn("Роутеры Hysteria2 не поддерживают", ru)
        self.assertIn("Если выходы есть, но не работают, всё как раньше", ru)
        self.assertNotIn("Нет работающих выходов", ru)
        self.assertIn("No exit is turned on** (none added, all turned off or taken out by the quota)", en)
        self.assertIn("someone on the server has the route “Direct”", en)
        self.assertIn("addresses of the sites of everyone else past the exit", en)
        self.assertIn("“Russian sites direct”", en)
        self.assertIn("neither by name nor by address (on VLESS and SOCKS5 they opened before; on the new Hysteria2 they "
                      "are closed the same way)", en)
        self.assertNotIn("through the host", en)
        self.assertIn("Blocking of UDP in Russian mobile networks has not been checked", en)
        self.assertIn("Routers don’t support Hysteria2", en)
        self.assertNotIn("No working exit", en)
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en))
        for part in (ru, en):
            self.assertNotIn("DNS", part)


if __name__ == "__main__":
    unittest.main()
