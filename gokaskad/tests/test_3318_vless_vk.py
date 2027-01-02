"""3.3.7.18, часть Б (решение владельца 06.11): маскировка VLESS Reality под сайты группы ВК запрещена — «Защита от
сканеров» goInstaller режет узлу связь с сетями ВК (vk4/vk6), и Reality с такой маской перестаёт работать.

    - один список доменов (vless_lists.VK_GROUP), проверка по суффиксу: регистр, точка в конце, адрес с путём и IDN
      не мешают; соседние имена (notvk.com, book.ru) — не ВК;
    - в списках предложений (RU, INT, ``gw vless masks``, «Подобрать автоматически») сайтов ВК нет;
    - новый выбор сайта ВК — отказ с причиной (CLI, ядро ``vless_mask``/``vless_mode``, сайт выключается с названным
      сайтом, вопрос панели ``vless_ask``), и «без проверки» тоже; другие сайты — как раньше;
    - маска ВК у работающего Reality не меняется (prepare, sync) — предупреждение: ``gw vless show``, ``gw inbound
      list``, карточка панели (vless_view), бот; при обновлении — строка в журнал; импорт копии — как есть и заметка;
    - у TLS прежняя маска ВК не возвращается с Reality (kept_mask) и не попадает в текст рисков.
"""

import random
from unittest import mock

from kaskad import backup, errors, i18n, paths, state, util
from kaskad import cli_update
from kaskad.gw import model
from kaskad.gw import ops as gops
from kaskad.gw.inbounds import base
from kaskad.gw.inbounds import vless as vin
from kaskad.gw.inbounds import vless_lists
from kaskad.site import front
from kaskad.site import ops as site_ops
from tests import test_gw_vless_front as F
from tests.test_gw_vless import VlessCase
from tests.test_vless_mode import _Case, raw


class ListTest(VlessCase):
    def test_the_group_by_suffix(self):
        for name, group in (("vk.com", "vk.com"), ("M.VK.com.", "vk.com"), ("https://ok.ru/feed?x=1", "ok.ru"),
                            ("dzen.ru:443", "dzen.ru"), ("sun9-1.userapi.com", "userapi.com"),
                            ("почта.mail.ru", "mail.ru"), ("xn--80a1acny.mail.ru", "mail.ru"),
                            ("st.mycdn.me", "mycdn.me"), ("www.my.com", "my.com"), ("VKontakte.RU", "vkontakte.ru"),
                            # REV-3318b З-2: in the networks of VK too (AS47541/AS47764)
                            ("vk.team", "vk.team"), ("www.vk.team", "vk.team"), ("vk.video", "vk.video"),
                            ("vk.design", "vk.design"), ("vk-apps.com", "vk-apps.com"), ("ok.me", "ok.me"),
                            ("odkl.ru", "odkl.ru"), ("tarantool.io", "tarantool.io")):
            self.assertEqual(vless_lists.vk_group(name), group, name)
        for name in ("notvk.com", "vk.com.example.org", "book.ru", "army.com", "ya.ru", "www.microsoft.com", "",
                     None, "vk", "okru"):
            self.assertEqual(vless_lists.vk_group(name), "", name)

    def test_the_owners_list_is_there_and_no_list_offers_it(self):
        for d in ("vk.com", "vk.ru", "vkontakte.ru", "userapi.com", "vk.me", "vkuser.net", "mail.ru", "ok.ru",
                  "odnoklassniki.ru", "my.com", "dzen.ru", "vk-portal.net", "mycdn.me"):
            self.assertIn(d, vless_lists.VK_GROUP)
        self.assertEqual(len(set(vless_lists.VK_GROUP)), len(vless_lists.VK_GROUP))
        self.assertEqual([h for h in vless_lists.RU + vless_lists.INT if vless_lists.vk_group(h)], [])
        self.assertGreater(len(vless_lists.RU), 80)                 # the Russian list is still a list

    def test_masks_and_auto_never_give_one_even_from_an_older_list(self):
        self.country = {"code": "RU", "source": "ipinfo"}
        self.enabled_world()
        self.ok("gw", "inbound", "install", "vless")
        st = state.load()
        old = ("vk.com", "ok.ru", "mail.ru") + vless_lists.RU
        with mock.patch.object(vless_lists, "RU", old):
            self.assertEqual([r["sni"] for r in vin.masks(st) if vless_lists.vk_group(r["sni"])], [])
            self.assertEqual(vin.masks(st)[0]["sni"], "ya.ru")
            for seed in range(20):
                with mock.patch.object(vin, "_rng", random.Random(seed)):
                    self.assertEqual(vless_lists.vk_group(vin.pick_mask(st)["sni"]), "", seed)
        rc, doc, err = self.run_json("gw", "vless", "masks")
        self.assertEqual(rc, 0, err)
        self.assertEqual((doc["list"], [m["sni"] for m in doc["masks"] if vless_lists.vk_group(m["sni"])]), ("ru", []))


class RefusalTest(VlessCase):
    def setUp(self):
        super().setUp()
        self.enabled_world()
        self.ok("gw", "inbound", "install", "vless")

    def test_the_core_refuses_a_site_of_the_group_with_or_without_the_check(self):
        st = state.load()
        for v in ("vk.com", "M.VK.COM.", "https://ok.ru/x", "cdn.userapi.com"):
            for check in (True, False):
                with self.assertRaises(base.InboundError, msg=v) as cm:
                    vin.mask_fields(st, v, check=check)
                self.assertEqual(cm.exception.data["kind"], "mask_vk")
                self.assertIn("группы ВК", str(cm.exception))
                self.assertIn("Подобрать автоматически", str(cm.exception))
        with self.assertRaises(base.InboundError):
            vin.mask_fields(st, "vk.com", check=False, for_mode=True)
        # the name said back: in punycode, never what was typed raw (control characters, spaces)
        for v, shown in (("почта.vk.com", "xn--80a1acny.vk.com"), ("\x1b[31m.vk.com", "vk.com"), ("a b.ok.ru", "ok.ru")):
            with self.assertRaises(base.InboundError) as cm:
                vin.mask_fields(st, v, check=False)
            self.assertEqual(cm.exception.data["site"], shown, v)
            self.assertNotIn("\x1b", str(cm.exception))
        # other sites: as before — a site of the list, a custom one
        self.assertEqual(vin.mask_fields(st, "dl.google.com")["mask"], "list")
        self.assertEqual(vin.mask_fields(st, "cdn.example.org")["mask"], "custom")

    def test_cli_refuses_and_nothing_changes(self):
        before = self.rec()
        for extra in ([], ["--no-check"]):
            rc, doc, _ = self.run_json("gw", "vless", "mask", "VK.com", *extra)
            self.assertEqual(rc, errors.USAGE)
            self.assertEqual(doc["data"]["kind"], "mask_vk")
            self.assertIn("«Защита от сканеров» goInstaller", doc["error"])
        self.assertEqual(self.rec(), before)
        rc, doc, _ = self.run_json("gw", "vless", "mode", "reality", "--site", "mail.ru")     # no domain: the cover
        self.assertEqual((rc, doc["data"]["kind"]), (errors.USAGE, "mask_vk"))
        self.assertEqual(self.rec()["sni"], before["sni"])

    def test_english(self):
        with i18n.use_lang("en"):
            with self.assertRaises(base.InboundError) as cm:
                vin.mask_fields(state.load(), "vk.com")
            self.assertIn("kaskadctl gw vless mask auto", vin.vk_refusal("vk.com", "vk.com", cli=True))
        self.assertIn("VK group", str(cm.exception))
        self.assertIn("Pick automatically", str(cm.exception))

    def test_the_group_said_once_and_the_terminal_gets_the_commands(self):
        """REV-3318b придирки 3, 4: «vk.com — сайт группы ВК» без «(vk.com)»; поддомен — с группой в скобках; человек
        в терминале получает команды CLI вместо «Подобрать автоматически» (JSON, панель и меню SSH — как были)."""
        st = state.load()
        for v, head in (("vk.com", "vk.com — сайт группы ВК:"), ("m.vk.com", "m.vk.com (vk.com) — сайт группы ВК:")):
            with self.assertRaises(base.InboundError) as cm:
                vin.mask_fields(st, v, check=False)
            self.assertTrue(str(cm.exception).startswith(head), str(cm.exception))
        self.assertNotIn("(vk.com)", str(vin.vk_refusal("vk.com", "vk.com")))
        rc, out, err = self.run_cli("gw", "vless", "mask", "vk.com", "--no-check")
        self.assertEqual(rc, errors.USAGE)
        self.assertIn("kaskadctl gw vless mask auto", err)
        self.assertIn("kaskadctl gw vless masks --check", err)
        self.assertNotIn("Подобрать автоматически", err)
        self.assertIn("vk.com — сайт группы ВК:", err)
        rc, doc, _ = self.run_json("gw", "vless", "mask", "vk.com")
        self.assertIn("«Подобрать автоматически»", doc["error"])                  # the panel and the menu: their button
        self.assertNotIn("kaskadctl", doc["error"])


class ExistingTest(VlessCase):
    """A cover of the VK group set before 3.3.7.18: kept as it is, warned about everywhere."""

    def setUp(self):
        super().setUp()
        self.enabled_world()
        self.ok("gw", "inbound", "install", "vless")
        st = state.load()
        model.inbound(st, "vless").update(sni="vk.com", dest="vk.com:443", mask="list")
        state.save(st)

    def test_kept_by_apply_and_sync(self):
        self.ok("gw", "apply")
        self.ok("gw", "vless", "sync")
        rec = self.rec()
        self.assertEqual((rec["sni"], rec["dest"], rec["mask"]), ("vk.com", "vk.com:443", "list"))
        rs = [i for i in self.cfg()["inbounds"] if i["tag"] == "gw-vless"][0]["streamSettings"]["realitySettings"]
        self.assertEqual((rs["dest"], rs["serverNames"]), ("vk.com:443", ["vk.com"]))

    def test_warned_in_show_list_and_the_card(self):
        rc, doc, err = self.run_json("gw", "vless", "show")
        self.assertEqual(rc, 0, err)
        self.assertEqual((doc["mask_vk"]["site"], doc["mask_vk"]["group"]), ("vk.com", "vk.com"))
        self.assertIn("из группы ВК", doc["mask_vk"]["text"])
        rc, out, err = self.run_cli("gw", "vless", "show")
        self.assertEqual(rc, 0, err)
        self.assertIn("⚠ Сайт маскировки vk.com — из группы ВК", out)
        self.assertIn("kaskadctl gw vless mask <сайт>", out)
        rc, doc, err = self.run_json("gw", "inbound", "list")
        row = [r for r in doc["inbounds"] if r["kind"] == "vless"][0]
        self.assertEqual(row["mask_vk"]["site"], "vk.com")
        rc, out, err = self.run_cli("gw", "inbound", "list")
        self.assertIn("⚠ Сайт маскировки vk.com", out)
        self.assertEqual(gops.vless_view(state.load())["mask_vk"]["site"], "vk.com")      # the panel's card
        rc, doc, _ = self.run_json("gw", "vless", "masks")
        self.assertEqual(doc["current"], "vk.com")                       # the current one named, not offered
        self.assertNotIn("vk.com", [m["sni"] for m in doc["masks"]])

    def test_no_warning_for_another_cover_or_tls(self):
        st = state.load()
        model.inbound(st, "vless").update(sni="dl.google.com", dest="dl.google.com:443")
        self.assertIsNone(gops.vless_view(st)["mask_vk"])
        self.assertIsNone(gops.vless_vk(st))
        model.inbound(st, "vless").update(dest="sun1.userapi.com:443")         # the site xray connects to is VK
        self.assertEqual(gops.vless_vk(st)["site"], "sun1.userapi.com")
        self.assertIsNone(vin.vk_warn(dict(model.inbound(st, "vless"), mask="own")))
        st = state.load()
        self.assertIsNone(gops.vless_vk(st, "tls"))                      # TLS: the cover is not used
        rc, out, _ = self.run_cli("gw", "inbound", "list")
        self.assertIn("⚠ Сайт маскировки vk.com", out)                  # (the state on disk still has it)

    def test_no_warning_while_vless_is_off(self):
        """REV-3318b придирка 7: VLESS выключен — через него ничего не идёт, предупреждать не о чем."""
        st = state.load()
        model.inbound(st, "vless")["enabled"] = False
        self.assertIsNone(gops.vless_vk(st))
        model.inbound(st, "vless")["enabled"] = True
        self.assertEqual(gops.vless_vk(st)["site"], "vk.com")

    def test_a_reinstall_brings_it_back_and_says_so(self):
        """REV-3318b придирка 8: повторная установка возвращает прежнюю запись с маской ВК — с заметкой."""
        self.ok("gw", "inbound", "uninstall", "vless")
        rc, doc, err = self.run_json("gw", "inbound", "install", "vless")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.rec()["sni"], "vk.com")
        self.assertTrue(any("из группы ВК" in n for n in doc["notes"]), doc["notes"])

    def test_bot_warns(self):
        from kaskad.bot import site as bsite
        lines = bsite.vless_lines(state.load())
        self.assertTrue(any("из группы ВК" in x and "меню SSH" in x for x in lines), lines)

    def test_update_writes_the_journal_once_per_call_and_changes_nothing(self):
        before = raw_state()
        rc, out, err = self.run_cli("update", "notes")
        self.assertEqual(rc, 0, err)
        self.assertIn("vk.com", out)
        self.assertEqual(raw_state(), before)
        log = util.read_text(paths.log()) or ""
        self.assertEqual(log.count("VLESS: сайт маскировки vk.com — из группы ВК"), 1)
        st = state.load()
        model.inbound(st, "vless").update(sni="dl.google.com", dest="dl.google.com:443")
        state.save(st)
        self.assertEqual(cli_update.notes(), [])
        rc, out, _ = self.run_cli("update", "notes")
        self.assertIn("Замечаний после обновления нет", out)

    def test_the_import_of_a_copy_keeps_it_and_says_so(self):
        c = mock.Mock()
        c.state, c.notes, c.parts, c.exact = {"site": {}}, [], backup.PARTS, False
        rec = dict(self.rec())
        got = backup._vless_import(rec, c)
        self.assertEqual(got["sni"], "vk.com")                           # the links of the devices name it
        self.assertIsNotNone(backup._vless_vk(got))
        self.assertIsNone(backup._vless_vk(dict(got, security="tls")))
        self.assertIsNone(backup._vless_vk(None))
        self.assertIn("vk.com", i18n.tr("backup.note.vless_vk", site="vk.com"))


def raw_state():
    with open(paths.state(), "rb") as f:
        return f.read()


class DomainTest(_Case):
    """With a domain: the choice of Reality and the site going off name no site of the VK group."""

    def test_reality_with_a_vk_site_is_refused_before_the_risks(self):
        site_ops.mode(self.w.runner, "site", yes=True)                          # TLS
        before = raw()
        rc, doc, _ = self.run_json("gw", "vless", "mode", "reality", "--site", "vk.com", "--no-check")
        self.assertEqual((rc, doc["data"].get("kind"), doc["data"].get("need")), (errors.USAGE, "mask_vk", None))
        self.assertEqual(raw(), before)
        self.assertEqual(gops.vless_ask(self.w.runner, "reality", site="vk.com")["need"], None)

    def test_a_kept_vk_cover_does_not_come_back_with_reality(self):
        site_ops.mode(self.w.runner, "site", yes=True)                          # TLS
        self.put(mask="list", sni="vk.com", dest="vk.com:443")                  # the cover of Reality from before
        st = state.load()
        rec = model.inbound(st, "vless")
        self.assertFalse(front.kept_mask(rec))
        self.assertFalse(gops.vless_view(st)["mask_kept"])
        self.assertIsNone(gops.vless_view(st)["mask_vk"])                       # TLS: nothing to warn about
        self.assertNotEqual(front.risks_data(st)["site"], "vk.com")
        # the site off: Reality comes back — not with the VK cover, one must be named (as with no cover kept)
        with self.assertRaises(errors.ConflictError) as cm:
            site_ops.mode(self.w.runner, "domain", yes=True)
        self.assertTrue(cm.exception.data["need_pick"])
        self.assertNotIn("vk.com", cm.exception.data["text"])
        self.put(sni="dl.google.com", dest="dl.google.com:443")
        self.assertTrue(front.kept_mask(model.inbound(state.load(), "vless")))       # another one: kept as before

    def test_the_site_off_with_a_vk_cover_is_refused_before_the_price(self):
        site_ops.mode(self.w.runner, "site", yes=True)
        self.put(mask="own", sni=F.DOMAIN)                                      # no cover kept: one must be named
        before = raw()
        for call in (lambda: site_ops.mode(self.w.runner, "domain", yes=True, vless_site="ok.ru"),
                     lambda: site_ops.clear(self.w.runner, yes=True, vless_site="m.vk.com")):
            with self.assertRaises(errors.KaskadError) as cm:
                call()
            self.assertEqual((cm.exception.code, cm.exception.data["kind"]), (errors.USAGE, "mask_vk"))
        self.assertEqual(raw(), before)
        self.assertEqual(gops.vless_ask(self.w.runner, "site_off", site="ok.ru")["need"], None)
        with mock.patch("kaskad.gw.inbounds.vless.checked", return_value={"ok": True, "why": ""}):
            site_ops.mode(self.w.runner, "domain", yes=True, vless_site="dl.google.com")
        self.assertEqual(self.rec()["sni"], "dl.google.com")


class ImportCopyVkTest(_Case):
    """The real ``backup.preview`` and ``backup.apply``: a copy whose working Reality has a VK cover — taken as it is
    (the links of the devices name it), said before (preview) and after (notes)."""

    def setUp(self):
        super().setUp()
        from tests.test_backup import FakeOpenssl
        self.w.runner.binaries.add("openssl")
        self.w.runner.on(["openssl"], FakeOpenssl(self.w.runner))
        for p in (mock.patch.object(backup, "ITER", 100000),
                  mock.patch.object(backup, "_here_ip", lambda runner: state.load()["gateway"].get("host") or "")):
            p.start()
            self.addCleanup(p.stop)

    def test_the_cover_comes_as_it_is_with_a_note(self):
        from tests.test_backup import PW
        self.put(sni="vk.com", dest="vk.com:443", mask="list")
        doc = backup.unseal(self.w.runner, backup.export(self.w.runner, PW)["text"], PW)
        self.put(sni="dl.google.com", dest="dl.google.com:443")
        pv = backup.preview(self.w.runner, doc, parts=["gateway"])
        self.assertTrue(any("vk.com" in w and "группы ВК" in w for w in pv["warnings"]), pv["warnings"])
        res = backup.apply(self.w.runner, doc, parts=["gateway"])
        self.assertEqual((self.rec()["sni"], self.rec()["dest"]), ("vk.com", "vk.com:443"))
        self.assertTrue(any("vk.com" in n and "группы ВК" in n for n in res["notes"]), res["notes"])
        pv = backup.preview(self.w.runner, backup.unseal(self.w.runner, backup.export(self.w.runner, PW)["text"], PW),
                            parts=["forwards"])
        self.assertFalse(any("группы ВК" in w for w in pv["warnings"]))         # the gateway not taken: nothing said


if __name__ == "__main__":                                  # pragma: no cover
    import unittest
    unittest.main()
