"""3.3.7.16 Ф14 (handoff/SPEC-R2-3316-2026-10-30.md Ф14 «Бот», REV З-6) — the bot's ONE push «⛔ Путь трафика сломан»
by ``gateway.cfg_warn`` of the compile of the levels (CONTRACT-3316-cfg §6.4, §9 п. 1): a new broken line — one message
naming it (the source, the field, what is gone) with the button of the panel sign-in; the same lines — no repeat, also
after a restart of the bot (``cfg_sent`` in monitor.json, written after Telegram took it); fixed — nothing; fixed and
broken again — one more; the switch ``notify.push.cfg_broken`` off — silence, the lines remembered as said; names are
escaped. The compile itself gives the lines (a group of users whose path names a deleted group of exits).

On the code before В2 every test is red: no ``cfg_tick``, no texts ``bot.mon.cfg_*``, no switch ``cfg_broken``."""

import os
import unittest

from kaskad import state
from kaskad.bot import monitor
from kaskad.gw import cfg, model, ugroups
from tests.bot.fake_tg import OWNER
from tests.bot.test_monitor import IP, MonitorCase

GONE = "g-5f1a2b"


class CfgBotCase(MonitorCase):
    def setUp(self):
        super(CfgBotCase, self).setUp()
        os.unlink(self.path("/etc/kaskad/monitors/%s.conf" % IP))
        self.mon.forget()
        st = state.load()
        g = st.setdefault("gateway", {})
        g["inbounds"] = {"wg": {"port": 51820}}                       # the gateway is set up
        self.uid = model.add_user(st, "Мама")["id"]
        self.gid = ugroups.add(st, "<b>Семья</b>", [self.uid])[0]["id"]
        state.save(st)

    def warn(self, *lines):
        st = state.load()
        if lines:
            st["gateway"]["cfg_warn"] = [dict(src=s, field=f, why=w, ref=r, since="2026-11-01T10:00:00Z")
                                         for s, f, w, r in lines]
        else:
            st["gateway"].pop("cfg_warn", None)
        state.save(st)

    def switch(self, on):
        st = state.load()
        st["gateway"].setdefault("notify", {}).setdefault("push", {})["cfg_broken"] = on
        state.save(st)

    def texts(self):
        return [c for c in self.tg.sent("sendMessage", chat=OWNER) if "Путь трафика" in c.text or "traffic path" in c.text]


class PushTest(CfgBotCase):
    def test_once_with_the_panel_button_and_escaped_names(self):
        self.warn(("ug:" + self.gid, "route", "no_group", GONE))
        for _ in range(3):
            self.tick()
        (c,) = self.texts()
        self.assertTrue(c.text.startswith("⛔ <b>Путь трафика сломан</b>\n"), c.text)
        self.assertIn("• Группа «&lt;b&gt;Семья&lt;/b&gt;», «Куда»: группы %s больше нет — трафик в блоке." % GONE, c.text)
        self.assertNotIn("<b>Семья</b>", c.text)                        # a name is data: escaped
        self.assertTrue(c.text.endswith("Выберите путь заново в панели."), c.text)
        self.assertEqual([d for _, d in c.buttons()], ["gwl"])
        self.assertEqual(self.stored()["cfg_sent"], ["ug:%s|route|no_group|%s" % (self.gid, GONE)])
        self.app.monitor = self.mon = monitor.Monitor(self.app, sync=True)     # a new process: no repeat
        self.tick()
        self.assertEqual(len(self.texts()), 1)

    def test_new_line_fewer_fixed_and_broken_again(self):
        a = ("ug:" + self.gid, "route", "no_group", GONE)
        b = ("tpl:t-1a2b3c@ug:" + self.gid, "ru", "bad_ru", None)
        self.warn(a)
        self.tick()
        self.warn(a, b)                                                 # one more: one message, only the new line
        self.tick()
        self.assertEqual(len(self.texts()), 2)
        second = self.texts()[1].text
        self.assertIn("• Шаблон «t-1a2b3c» у группы «&lt;b&gt;Семья&lt;/b&gt;», «Российские сайты»: неверное значение "
                      "российских сайтов (—) — этот выбор не действует.", second)
        self.assertNotIn("«Куда»", second)
        self.warn(b)                                                    # fewer — silence
        self.tick()
        self.warn()                                                     # fixed — nothing
        self.tick()
        self.assertEqual(len(self.texts()), 2)
        self.assertEqual(self.stored()["cfg_sent"], [])
        self.warn(a)                                                    # broken again — news again
        self.tick()
        self.assertEqual(len(self.texts()), 3)

    def test_both_fields_of_one_source_are_one_line(self):
        self.warn(("tpl:t-0dead0@ug:" + self.gid, "route", "no_tpl", "t-0dead0"),
                  ("tpl:t-0dead0@ug:" + self.gid, "ru", "no_tpl", "t-0dead0"))
        self.tick()
        (c,) = self.texts()
        self.assertEqual(c.text.count("•"), 1, c.text)
        self.assertIn("• Шаблон «t-0dead0» у группы «&lt;b&gt;Семья&lt;/b&gt;»: шаблона t-0dead0 больше нет — трафик в блоке.",
                      c.text)

    def test_not_taken_is_said_again(self):
        self.warn(("ug:" + self.gid, "route", "no_group", GONE))
        self.tg.fail("sendMessage", 502, "Bad Gateway")
        self.tick()
        self.assertEqual(self.stored().get("cfg_sent", []), [])
        self.tick()
        self.assertEqual(len(self.stored()["cfg_sent"]), 1)

    def test_the_switch_off_silences_the_bot_only(self):
        self.switch(False)
        self.warn(("ug:" + self.gid, "route", "no_group", GONE))
        self.tick()
        self.assertEqual(self.texts(), [])
        self.assertEqual(len(self.stored()["cfg_sent"]), 1)              # remembered: turning it on is no news
        self.switch(True)
        self.tick()
        self.assertEqual(self.texts(), [])
        self.assertIs(model.NOTIFY_PUSH["cfg_broken"], True)             # the server knows the switch, on by default

    def test_many_lines_are_cut(self):
        self.warn(*[("ug:ug-%06x" % i, "route", "no_group", "g-%06x" % i) for i in range(12)])
        self.tick()
        (c,) = self.texts()
        self.assertEqual(c.text.count("•"), monitor.CFG_LINES_MAX + 1)
        self.assertIn("• и ещё 2", c.text)
        self.assertIn("Группа «ug-000000»", c.text)                     # a group gone too — its id

    def test_english(self):
        self.warn(("tpl:t-0dead0", "route", "no_tpl", "t-0dead0"))
        from kaskad.bot.lang import use_lang
        with use_lang("en"):
            self.tick()
        (c,) = self.texts()
        self.assertIn("⛔ <b>The traffic path is broken</b>", c.text)
        self.assertIn("• Template “t-0dead0”, “Where”: template t-0dead0 is gone — the traffic is blocked.", c.text)

    def test_nothing_without_the_gateway_or_lines(self):
        self.tick()
        self.assertEqual(self.texts(), [])
        self.assertEqual(self.stored().get("cfg_sent", []), [])
        self.assertEqual(monitor.cfg_news([]), ([], None))
        self.write("/etc/kaskad/state.json", "{}")
        self.assertEqual(monitor.cfg_news([]), (None, None))


class CompileTest(CfgBotCase):
    """SPEC Ф14 тест «бот»: the compile gave a block by a broken link — one message; a second compile — none; fixed and
    broken again — one more."""

    def put_path(self, via):
        st = state.load()
        for it in st["gateway"]["ugroups"]["items"]:
            if it["id"] == self.gid:
                it["path"] = {"route": {"via": via, "fail": "block"}, "rules": "all_exit", "ru_via": "direct"}
        cfg.compile(st)
        state.save(st)

    def test_compile_block_once_then_fixed_and_again(self):
        self.put_path("group:" + GONE)                                 # the group of exits is gone (a hand edit, a restore)
        self.assertEqual([(w["field"], w["why"], w["ref"]) for w in state.load()["gateway"]["cfg_warn"]],
                         [("route", "no_group", GONE)])
        self.assertEqual(model.find_user(state.load(), self.uid)["route"], {"via": "block", "fail": "block"})
        self.tick()
        self.assertEqual(len(self.texts()), 1)
        self.assertIn("«Куда»: группы %s больше нет — трафик в блоке." % GONE, self.texts()[0].text)
        st = state.load()
        cfg.compile(st)                                                 # a second compile: the same line, no message
        state.save(st)
        self.tick()
        self.assertEqual(len(self.texts()), 1)
        self.put_path("pool")                                           # fixed
        self.assertNotIn("cfg_warn", state.load()["gateway"])
        self.tick()
        self.put_path("group:" + GONE)                                  # broken again
        self.tick()
        self.assertEqual(len(self.texts()), 2)


class SwitchWordsTest(unittest.TestCase):
    """REV-3316-v2 П-2: the ⓘ of the switch «Путь сломан» says every case of ``cfg_warn`` — a template or a group of
    the path is gone OR no longer fits (a section gone, a bad row, a group of exits turned domestic), not only «gone»."""

    def test_the_info_says_gone_or_no_longer_fits(self):
        static = os.path.join(os.path.dirname(__file__), "..", "..", "lib", "kaskad", "panel", "static")
        for lang, words in (("ru", ("пропали", "больше не подходят")), ("en", ("is gone", "no longer fits"))):
            with open(os.path.join(static, "i18n-%s.js" % lang), encoding="utf-8") as f:
                line = next(x for x in f if '"nt.k.cfg_broken"' in x)
            for w in words:
                self.assertIn(w, line, lang)
