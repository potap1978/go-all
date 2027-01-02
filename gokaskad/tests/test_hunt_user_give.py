"""HUNT-user 15.11 U-9 / U-19 (k3/handoff/HUNT-user-2026-11-15.md): «Выдать настройки» and the page /p/ (one give.js)
told a Linux laptop «Включите VPN в WireGuard: + › Создать из QR-кода › Сохранить» — wg-quick has no QR and no «+».
WireGuard and AmneziaWG on a computer take the key as a file: Linux — the command of the terminal with the name of the
file of the key (wg-quick / awg-quick), Windows and macOS — their «Импорт туннелей из файла»; a phone keeps its QR."""

import json
import unittest

from tests.test_332f_give import HAS_NODE, issuance, prelude, run_node


@unittest.skipUnless(HAS_NODE, "нет node")
class ComputerPathTest(unittest.TestCase):
    def model(self, r, **o):
        o.setdefault("lang", "ru")
        return run_node(prelude(o["lang"]) + "console.log(JSON.stringify(G.model(%s, %s)));" % (json.dumps(r), json.dumps(o)))

    def test_linux_wireguard_is_a_command(self):
        vm = self.model(issuance("wg", "linux"))
        name = vm["key"]["file"]["name"]
        self.assertEqual((vm["app"]["id"], vm["path"]), ("wireguard", None))
        # REV-26-user З-3: every client .conf has «DNS =» — wg-quick calls resolvconf, a stock Ubuntu has none
        self.assertEqual(vm["pathText"], "Откройте терминал в папке с файлом и выполните: sudo wg-quick up ./%s "
                                         "(выключить — sudo wg-quick down ./%s). Ошибка «resolvconf: command not found» "
                                         "— сначала: sudo apt install openresolv" % (name, name))
        en = self.model(issuance("wg", "linux", lang="en"), lang="en")
        self.assertTrue(en["pathText"].startswith("Open a terminal in the folder of the file and run: sudo wg-quick up ./"),
                        en["pathText"])
        self.assertTrue(en["pathText"].endswith("“resolvconf: command not found” — first: sudo apt install openresolv"),
                        en["pathText"])

    def test_linux_amneziawg_tools(self):
        vm = self.model(issuance("awg3", "linux"))
        self.assertEqual(vm["app"]["id"], "amneziawg-tools")
        self.assertIn("sudo awg-quick up ./" + vm["key"]["file"]["name"], vm["pathText"])
        self.assertIn("sudo apt install openresolv", vm["pathText"])              # awg-quick calls resolvconf too
        en = self.model(issuance("awg3", "linux", lang="en"), lang="en")
        self.assertIn("sudo apt install openresolv", en["pathText"])
        self.assertIsNone(vm["path"])
        gui = self.model(issuance("awg3", "linux"), app="amneziavpn")       # AmneziaVPN has its window: its paste
        self.assertEqual(gui["path"], ["+", "Вставить из буфера", "Продолжить"])

    def test_windows_and_macos_import_the_file(self):
        self.assertEqual(self.model(issuance("wg", "windows"))["path"], ["Импорт туннелей из файла"])
        self.assertEqual(self.model(issuance("wg", "macos"))["path"], ["+", "Импорт туннелей из файла…"])
        self.assertEqual(self.model(issuance("awg3", "windows"), app="amneziawg")["path"], ["Импорт туннелей из файла"])
        en = self.model(issuance("wg", "windows", lang="en"), lang="en")
        self.assertEqual(en["path"], ["Import tunnel(s) from file"])

    def test_a_phone_keeps_its_qr(self):
        self.assertEqual(self.model(issuance("wg", "android"))["path"], ["+", "Создать из QR-кода", "Сохранить"])
        self.assertEqual(self.model(issuance("awg3", "android"), app="amneziawg")["path"],
                         ["+", "Создать из QR-кода", "Сохранить"])

    def test_the_window_shows_the_command(self):
        """Rendered: step 3 of Linux is the line of the command, no «Создать из QR-кода» anywhere."""
        r = issuance("wg", "linux")
        js = prelude() + r"""
const g = G.mount({ viewer: "person", lang: "ru", drawQr: () => document.createElement("i"), drawLinkQr: () => document.createElement("b") });
document.body.appendChild(g.el);
g.set(%s);
const s3 = g.el.querySelector(".gs-step3");
console.log(JSON.stringify({ s3: s3 ? s3.textContent : null, all: g.el.textContent }));
""" % json.dumps(r)
        got = run_node(js)
        self.assertIn("sudo wg-quick up ./", got["s3"] or "")
        self.assertNotIn("QR-кода", got["all"])
