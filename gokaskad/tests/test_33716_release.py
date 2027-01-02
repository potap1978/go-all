"""Kaskad 3.3.7.16 — one release of everything since 3.3.7.15 (the owner 03.11): IPv6 for devices and the IPv6 leak of
OpenConnect/IKEv2 closed, TrustTunnel (inbound and exit) and the shared port 443, user groups and templates (the
subscription by a recipe), the hand-out over several IPs with the guard «замолчал» and the rotation, the screens
«Группы» and «Все выходы», «мимо выходов» only with consent everywhere (the command line, MCP, the panel, «Схема», the SSH
menu), VLESS exits kept while the observatory of the gateway is silent, the TrustTunnel inbound waiting for its first
device: one version (3.3.7.16 newer than 3.3.7.15 for the update), and «Что нового» of 3.3.7.16 for the admin, tied to
what the panel, the core, the CLI, MCP, the menu and the bot say (the features themselves — their own tests). What did
not go into the release (IP part 2 Ш11–Ш13 with the view of the guard and its «Вернуть» on «Адреса», TrustTunnel В5 and
on, the app icons and the sessions of TrustTunnel) is not promised; no text of the admin names a version that will not
be released (3.3.7.17)."""
import contextlib
import glob
import io
import json
import os
import re
import subprocess
import unittest

import kaskad
from kaskad import cli as kcli, errors
from kaskad.gw import collect, edge, exit_tt, exits, give, model, subrecipe, templates, ugroups, v6net
from kaskad.gw.probe import speed
from kaskad.gw.inbounds import tt
from tests import test_33715_release as r15            # the module, not its class: the loader runs it once
from tests.test_3371_release import entry, text

_flat, _bullets, _item, _sh, _cat, _js = r15._flat, r15._bullets, r15._item, r15._sh, r15._cat, r15._js
LANGS = r15.LANGS
ACTIONS = json.loads(text("lib/kaskad/mcp/actions.json"))["actions"]


def _f(s, **kw):
    """A text of the panel with its placeholders as the entry writes them («Адрес {n}» → «Адрес N»; default «…»)."""
    return re.sub(r"\{(\w+)\}", lambda m: kw.get(m.group(1), "…"), s)


def _bot_head(s):
    """The first line of a bot message without its tags («⛔ <b>Путь трафика сломан</b>» → «⛔ Путь трафика сломан»)."""
    return re.sub(r"<[^>]+>", "", s).split("\n")[0]


def _how(core):
    """«Как подключить…» / "How to connect…" — the window of the user (``qp.title`` without the name)."""
    return re.split(r" [«“]", core["qp.title"])[0] + "…"


def _page(lang, name):
    return _js(lang, "pages/%s-i18n-%%s.js" % name)


def _menu_yes_no(lang, area, key):
    """«1) <yes> 2) <no>» of a question of the SSH menu (``M_<lang>_<KEY>_YES`` / ``_NO`` of i18n/sh/<area>)."""
    return "1) %s 2) %s" % (_sh(lang, area, key + "_YES"), _sh(lang, area, key + "_NO"))


class Release33716Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.16")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.16")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}

    def words(self, lang):
        """The texts of every place of the panel the entry quotes, in ``lang``."""
        return (_js(lang), _js(lang, "pages/exits-groups-i18n-%s.js"), _js(lang, "kit-i18n-%s.js"))

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.16, 3\.3\.7\.17, 3\.3\.7\.18, 3\.3\.7\.19, 3\.3\.7\.21, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("**3.3.7.19 — "), self.readme.index("**3.3.7.18 — "))
        self.assertLess(self.readme.index("**3.3.7.18 — "), self.readme.index("**3.3.7.17 — "))
        self.assertLess(self.readme.index("**3.3.7.17 — "), self.readme.index("**3.3.7.16 — "))
        self.assertLess(self.readme.index("**3.3.7.16 — "), self.readme.index("**3.3.7.15 — "))

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.15", "3.3.7.16", 0), ("3.3.7.16", "3.3.7.15", 1), ("3.3.7.16", "3.3.7.16", 1),
                         ("3.3.7.9", "3.3.7.16", 0), ("3.3.7.16", "3.3.8", 0), ("3.3.3", "3.3.7.16", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    def test_nineteen_items_both_languages(self):
        """Everything since 3.3.7.15, the main first: IPv6, TrustTunnel and 443, groups and templates, several IPs, the
        screens; then «мимо выходов» and the VLESS exits. The idle TrustTunnel inbound stands right after the inbound."""
        self.assertEqual(len(_bullets(self.ru_raw)), 19)
        self.assertEqual(len(_bullets(self.en_raw)), 19)
        heads = {"ru": ("IPv6 для устройств:", "Утечка IPv6 у OpenConnect", "Новый протокол TrustTunnel",
                        "Вход TrustTunnel без устройств", "Выход TrustTunnel:", "Общий порт 443:", "Группы пользователей:",
                        "Шаблоны:", "Выдача по нескольким IP", "Сторож «замолчал»:", "«Выходы › Группы»",
                        "«Измерить скорость всех»", "«Выходы › Все выходы»", "Командная строка:", "Согласие нужно",
                        "Маршрут узла", "Группа выходов", "Меню SSH", "VLESS-выходы"),
                 "en": ("IPv6 for devices:", "The IPv6 leak of OpenConnect", "A new protocol, TrustTunnel",
                        "The TrustTunnel inbound without devices", "A TrustTunnel exit:", "The shared port 443:",
                        "User groups:", "Templates:", "Hand-out over several IPs", 'The watchdog "went silent":',
                        '"Exits › Groups"', '"Measure all speeds"', '"Exits › All exits"', "Command line:",
                        "The consent is needed", "The node's default route", "An exit group", "The SSH menu",
                        "VLESS exits")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw.split("**", 2)[2]), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"[Лл]юд|[Чч]еловек", self.ru_raw), "«Пользователи», not «люди»")
        # no addresses at all — so no real ones (the rule of the examples: example.com, 192.0.2.x, 2001:db8::)
        plain = re.sub(r"\b3\.3\.7\.\d+\b", "", self.e)                  # the versions are not addresses
        self.assertIsNone(re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|[0-9a-f]{1,4}::|\b[a-z0-9-]+\.(?:ru|com|net)\b",
                                    plain), "an address in the entry")

    def test_what_did_not_go_in_is_not_promised(self):
        """Ш11–Ш13 (IP part 2: «напрямую» по пользователям, the words, the view), TrustTunnel В5 and on, the icons of
        the TrustTunnel apps — not in the release; nothing of «в следующем выпуске»."""
        ru, en = _flat(self.ru_raw), _flat(self.en_raw)
        for w in ("значк", "иконк", "Ш1", "В5", "следующем выпуске", "следующих выпусках", "3.3.7.17", "сесси",
                  "Адрес для устройств", "Убирать замолчавшие", "Менять адрес"):
            self.assertNotIn(w, ru)
        for w in ("icon", "badge", "next release", "later release", "3.3.7.17", "session"):
            self.assertNotIn(w, en)
        # the guard «замолчал» has no view in this release (Ш13): no «Вернуть» on «Адреса» — the command line returns
        for lang, q in LANGS:
            part = _item(self.raw[lang], "`kaskadctl gw addresses back <IP>`")
            self.assertNotIn(q % _page(lang, "exits-groups")["ep.restore"], part, lang)
            self.assertNotIn("PUT /api", part, lang)

    def test_the_command_line_asks_for_the_consent(self):
        self.assertEqual(errors.CONFLICT, 3)                       # «отказывают с кодом 3»: the code of the refusal
        mcp = json.loads(text("lib/kaskad/mcp/actions.json"))["actions"]
        for lang, q in LANGS:
            core, _, _ = self.words(lang)
            part = _item(self.raw[lang], "`kaskadctl gw user route … direct`")
            self.assertIn(q % core["route.directTitle"], part, lang)
            self.assertIn({"ru": "с кодом 3", "en": "with code 3"}[lang], part, lang)
            for w in ("`gw device route … direct`", "`--fail direct`", "`inherit`", "`--direct-ok`",
                      "`gw user add … --route direct`", "`gw device add … --route direct`", "`direct_ok=true`"):
                self.assertIn(w, part, lang)
            for name in ("user_route", "device_route", "user_add", "device_add"):
                self.assertIn("`%s`" % name, part, lang)
                self.assertIn("direct_ok", json.dumps(mcp[name]), name)
        cli = text("lib/kaskad/gw/cli.py")
        for fn in ("ops.user_route", "ops.device_route", "ops.user_add", "ops.default_route"):
            self.assertRegex(cli, r"direct_gated\(%s, .*direct_ok=args\.direct_ok\)" % re.escape(fn))
        self.assertIn('"--direct-ok", dest="direct_ok"', cli)
        self.assertIn('"inherit"', text("lib/kaskad/gw/model.py"))

    def test_a_user_without_devices_a_group_of_users_a_template(self):
        for lang, q in LANGS:
            _, _, kit = self.words(lang)
            part = _item(self.raw[lang], {"ru": "Согласие нужно и для пользователя без устройств",
                                          "en": "The consent is needed for a user without devices too"}[lang])
            self.assertIn(q % kit["kit.what"], part, lang)
            for w in ("`gw user route … direct`", "`gw template issue`", "`--yes`", "`--direct-ok`"):
                self.assertIn(w, part, lang)
        self.assertIn('tsub.add_parser("issue"', text("lib/kaskad/gw/cli_cfg.py"))
        self.assertIn("def need_direct_ok_users(", text("lib/kaskad/gw/cfg.py"))

    def test_the_default_route_of_the_node(self):
        mcp = json.loads(text("lib/kaskad/mcp/actions.json"))["actions"]
        self.assertIn("direct_ok", json.dumps(mcp["default_route_set"]))
        steps = text("lib/kaskad/setup/steps.py")
        self.assertIn("**_direct_consent()", steps)
        self.assertIn('"nobody_ok": _wizard_active()', steps)
        self.assertIn('return model.load().get("status") == "active"', steps)   # …only while it is open
        for lang, q in LANGS:
            core, _, _ = self.words(lang)
            wizard = _js(lang, "setup/setup-i18n-%s.js")
            part = _item(self.raw[lang], "`default_route_set`")
            for w in (core["route.directTitle"], core["nav.scheme"], wizard["ex.rDirect"]):
                self.assertIn(q % w, part, lang)
            for w in ("`gw route direct`", "`--fail direct`", "`--direct-ok`", "`kaskadctl setup step route`"):
                self.assertIn(w, part, lang)

    def test_an_exit_group_direct_when_all_exits_are_down(self):
        mcp = json.loads(text("lib/kaskad/mcp/actions.json"))["actions"]
        pol = text("lib/kaskad/gw/cli_policy.py")
        for cmd in ('"exit-move"', '"group-del"'):
            self.assertIn("sub.add_parser(%s" % cmd, pol)
        for lang, q in LANGS:
            core, eg, kit = self.words(lang)
            part = _item(self.raw[lang], "`gw exit-move`")
            self.assertIn("%s → %s" % (q % eg["ep.failLabel"], q % eg["ep.failDirect"]), part, lang)
            for w in (core["route.directTitle"], kit["kit.what"], core["c.save"]):
                self.assertIn(q % w, part, lang)
            for name in ("exit_move", "exit_move_role", "group_delete"):
                self.assertIn("`%s`" % name, part, lang)
                self.assertIn("direct_ok", json.dumps(mcp[name]), name)
            self.assertIn("`gw group-del`", part, lang)
            self.assertIn({"ru": "с кодом 3", "en": "with code 3"}[lang], part, lang)

    def test_the_ssh_menu_asks_with_numbers(self):
        menu = text("install.sh")
        self.assertIn('k3_gw_direct_ok "$(tf GWU_DIRECT_OK_Q "${name}")" "$(t GWU_DIRECT_OK_YES)" '
                      '"$(t GWU_DIRECT_OK_NO)"', menu)
        self.assertIn('k3_gw_direct_ok "$(t GWX_DIRECT_OK_Q)" "$(t GWX_DIRECT_OK_YES)" "$(t GWX_DIRECT_OK_NO)"', menu)
        for lang, q in LANGS:
            part = _item(self.raw[lang], q % _menu_yes_no(lang, "gwppl", "GWU_DIRECT_OK"))
            self.assertIn(q % _menu_yes_no(lang, "gwexit", "GWX_DIRECT_OK"), part, lang)
            kept = _sh(lang, "gwppl", "GWU_DIRECT_OK_KEPT").rstrip(".") % "…"
            self.assertIn(q % kept, part, lang)
            self.assertIn(q % _sh(lang, "gwppl", "GWU_DIRECT_OK_NO"), part, lang)   # «Нет» — не ошибка

    def test_vless_exits_while_the_observatory_is_silent(self):
        self.assertEqual(exits.UNKNOWN_MAX - collect.RECHECK_LEAD, 40)       # «после 40 с без новых проверок»
        self.assertEqual(exits.UNKNOWN_MAX, 60)                              # «не отвечает минуту»
        for lang, q in LANGS:
            _, eg, _ = self.words(lang)
            part = _item(self.raw[lang], "observatory")
            for w in (eg["ep.freq.rare"], eg["ep.freq.lazy"], eg["ep.freq.custom"], eg["ep.unstable"].split(" · ")[0]):
                self.assertIn(q % w, part, lang)
            for w in ("40 s" if lang == "en" else "40 с", "70 s" if lang == "en" else "70 с", "xray"):
                self.assertIn(w, part, lang)

    def test_the_trusttunnel_inbound_waits_for_its_first_device(self):
        self.assertEqual(tt.START_LIMIT, (60, 10))                           # «не больше 10 раз в минуту»
        for lang, q in LANGS:
            core, _, _ = self.words(lang)
            graph = dict(re.findall(r"(?m)^\s*'([^']+)':\s*'((?:[^'\\]|\\.)*)'",
                                    text("lib/kaskad/panel/static/graph-i18n-%s.js" % lang)))
            gw_cli, tt_cli, bot = _cat(lang, "gw_cli"), _cat(lang, "gw_tt_cli"), _cat(lang, "bot")
            wait = core["ib.waitDevice"]
            # one word on every surface: the panel, «Схема», the SSH menu, the CLI, `tt show`, the bot
            for w in (graph["graph.inbound.waitDevice"], _sh(lang, "gw", "GW_IB_IDLE"), gw_cli["gw_cli.state.idle"]):
                self.assertEqual(w, wait, lang)
            self.assertTrue(tt_cli["gw_tt_cli.show.idle"].endswith(wait), lang)
            part = _item(self.raw[lang], q % wait)
            for w in (wait, bot["bot.gw.ib_idle"], core["nav.overview"], gw_cli["gw_cli.state.down"]):
                self.assertIn(q % w, part, lang)
            # RU declines the names of the sections: «в „Протоколах“ панели», «на „Схеме“»
            for w in (core["nav.inbounds"], core["nav.scheme"]):
                self.assertIn(q % w if lang == "en" else "«" + w[:-1], part, lang)
            for w in ("`kaskadctl gw inbound list`", "`gw status`", "`gw tt show`", "`kaskadctl gw check`", "10"):
                self.assertIn(w, part, lang)
        self.assertTrue(bot["bot.gw.ib_idle"].endswith(wait))

    def _in(self, part, lang, *words, quoted=True):
        q = dict(LANGS)[lang]
        for w in words:
            self.assertIn(q % w if quoted else w, part, (lang, w))

    def test_ipv6_for_devices(self):
        self.assertEqual(v6net.KINDS, ("wg", "awg1", "awg2", "awg3", "openvpn", "ocserv", "ikev2"))
        self.assertEqual(v6net.PPP_KINDS, ("l2tp", "pptp", "sstp"))                # «L2TP, PPTP и SSTP IPv6 не получают»
        self.assertEqual(v6net.STICKY_KINDS, ("openvpn",))                         # «OpenVPN перезапустится один раз»
        cli = text("lib/kaskad/gw/cli_v6.py")
        for cmd in ('vsub.add_parser("show"', 'vsub.add_parser("off"'):
            self.assertIn(cmd, cli)
        for name in ("gateway_v6_show", "gateway_v6_off"):
            self.assertIn(name, ACTIONS)
        for lang, _ in LANGS:
            core, v6, eg = _js(lang), _page(lang, "v6"), _page(lang, "exits-groups")
            part = _item(self.raw[lang], "`kaskadctl gw v6 show`")
            self._in(part, lang, "%s › %s" % (core["nav.settings"], core["st.gw"]), v6["v6.title"], v6["v6.btn"],
                     core["ps.chg"], core["c.apply"], core["ps.waitChip"], core["ps.whyV6"],
                     eg["ep.key.per_connection"])
            self._in(part, lang, "WireGuard", "AmneziaWG", "OpenVPN", "OpenConnect", "IKEv2", "L2TP", "PPTP", "SSTP",
                     "`gw v6 off --yes`", "`gateway_v6_show`", "`gateway_v6_off`", quoted=False)

    def test_the_ipv6_leak_of_openconnect_and_ikev2(self):
        self.assertIn('"warnings": [v6cap.ppp_text()]', text("lib/kaskad/gw/inbounds/accel.py"))   # the card of L2TP…
        self.assertIn("v6cap.ppp_text()", text("lib/kaskad/gw/inbounds/accel.py").split("def v6_note", 1)[1][:400])
        self.assertIn("v6cap.notes()", text("lib/kaskad/gw/inbounds/ocserv.py"))  # «выдача … так и пишет»
        for lang, _ in LANGS:
            cap = _cat(lang, "gw_in_v6cap")
            part = _item(self.raw[lang], {"ru": "Утечка IPv6 у OpenConnect и IKEv2", "en": "The IPv6 leak of OpenConnect"}[lang])
            self._in(part, lang, _page(lang, "v6")["v6.title"], cap["gw_in_v6cap.ppp"].rstrip("."))

    def test_the_trusttunnel_inbound(self):
        self.assertIn('return {"h3": True, "on443": False, "cert": "auto"}', text("lib/kaskad/gw/inbounds/tt.py"))
        self.assertIn("tt", model.INBOUND_KINDS)
        self.assertNotIn("tt", model.SUB_KINDS)                                     # «в подписку не входит»
        self.assertIn('isub.add_parser("install"', text("lib/kaskad/gw/cli.py"))
        self.assertIn('tsub.add_parser("show"', text("lib/kaskad/gw/cli_tt.py"))
        self.assertIn("gateway_tt_show", ACTIONS)
        apps = json.loads(text("lib/kaskad/gw/install_apps.json"))
        tt_apps = apps["protocols"]["tt"]
        for plat in ("android", "ios", "macos"):                                    # TrustTunnel (Android, iPhone, Mac)
            self.assertIn("trusttunnel", tt_apps[plat], plat)
        for plat in ("windows", "linux", "macos"):                                  # TrustTunnel CLI (Windows, Linux, Mac)
            self.assertIn("trusttunnel-cli", tt_apps[plat], plat)
            self.assertIn("freetunnel", tt_apps[plat], plat)
        self.assertTrue(apps["apps"]["trusttunnel-cli"]["name"].startswith("TrustTunnel CLI"))
        for lang, q in LANGS:
            core, ttw, bot = _js(lang), _page(lang, "tt"), _cat(lang, "bot")
            part = _item(self.raw[lang], "`kaskadctl gw inbound install tt`")
            self._in(part, lang, core["nav.inbounds"], core["ib.install"], ttw["tt.h3"], core["pp.issue"], _how(core))
            self.assertIn(q % core["pp.issue"], bot["bot.gw.tt_elsewhere"])         # the bot sends there too
            for plat in ("ios", "macos"):
                self._in(part, lang, apps["apps"]["trusttunnel"]["note"][plat][lang])
            free = apps["apps"]["freetunnel"]["note"]["windows"][lang]
            self._in(part, lang, free.split(",")[0] + "…")
            arch = _cat(lang, "gw_in_tt")["gw_in_tt.why.arch"]
            for w in ("x86_64", "aarch64"):
                self.assertIn(w, arch)
            self._in(part, lang, "`tt://`", "QR", "`.toml`", "`/p/`", "SOCKS5", "x86_64", "aarch64", "`gw tt show`",
                     "`gateway_tt_show`", "FreeTunnel", "TrustTunnel CLI", quoted=False)

    def test_a_trusttunnel_exit(self):
        self.assertEqual(exit_tt.MAX_TT_EXITS, 8)
        self.assertIn('sub.add_parser("exit-add"', text("lib/kaskad/gw/cli.py"))
        self.assertIn("exit_add", ACTIONS)
        inst = text("install.sh")
        self.assertIn("toml_unsupported", inst)                                    # TOML only from a paste → tt://
        self.assertIn("TrustTunnel only in a paste", inst)
        for lang, _ in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], "`kaskadctl gw exit-add`")
            self._in(part, lang, core["nav.exits"], core["ex.add"])
            self._in(part, lang, "`tt://`", "TOML", "`exit_add`", "VLESS", {"ru": "До 8", "en": "Up to 8"}[lang],
                     quoted=False)

    def test_the_shared_port_443(self):
        site = text("lib/kaskad/site/cli.py")
        for cmd in ('sub.add_parser("shared443"', 'pss.add_parser("status"', 'pss.add_parser("off"'):
            self.assertIn(cmd, site)
        self.assertIn('sub.add_parser("tt-down"', text("lib/kaskad/gw/cli_tt.py"))
        for name in ("site_shared443_status", "site_shared443_off"):
            self.assertIn(name, ACTIONS)
        self.assertIn('reissue.mark(self.kind, ids, ["link"], True', text("lib/kaskad/gw/inbounds/tt.py"))
        for lang, _ in LANGS:
            core, sni, ttw = _js(lang), _page(lang, "sni443"), _page(lang, "tt")
            part = _item(self.raw[lang], "`kaskadctl site shared443 off`")
            self._in(part, lang, "%s › %s" % (core["nav.settings"], core["site.title"]), sni["sni.title"],
                     sni["sni.confT"], ttw["tt.on443Sw"], core["ps.waitChip"])
            minute = {"ru": "в течение минуты", "en": "within a minute"}[lang]
            self.assertIn(minute, sni["sni.unitDown"])
            self.assertIn("kaskadctl site shared443 off", _cat(lang, "gw_sni443")["gw_sni443.before_rollback"])
            self._in(part, lang, minute, "UDP 443", "Hysteria2", "Reality", "VLESS TLS", "`kaskadctl gw tt-down`",
                     "`kaskadctl site shared443 status`", "`site_shared443_status`", "`site_shared443_off`",
                     quoted=False)

    def test_user_groups(self):
        self.assertEqual(ugroups.MAX, 50)
        cli = text("lib/kaskad/gw/cli_cfg.py")
        for cmd in ('sub.add_parser("ugroup"', 'gsub.add_parser("list"', 'gsub.add_parser("show"'):
            self.assertIn(cmd, cli)
        self.assertIn("ugroups_list", ACTIONS)
        for lang, q in LANGS:
            core, ug, bot = _js(lang), _page(lang, "ugroups"), _cat(lang, "bot")
            part = _item(self.raw[lang], "`kaskadctl gw ugroup list`")
            self._in(part, lang, core["nav.people"], core["n2.gGroups"], core["n2.ppGroupList"], core["pth.route"],
                     core["lv.re.exit"], core["lv.re.direct"], core["lv.re.block"], core["lv.re.fail"], core["pth.ru"],
                     core["pp.k1.routeGroup"], ug["ug.pathSub"], _bot_head(bot["bot.mon.cfg_broken"]))
            self.assertIn(q % core["nt.title"] if lang == "en" else "«" + core["nt.title"][:-1], part, lang)
            one = {"ru": "не больше чем в одной группе", "en": "in one group at most"}[lang]
            self.assertIn(one, ug["ug.lead"])
            self._in(part, lang, one, "50", "`gw ugroup show`", "`ugroups_list`", quoted=False)

    def test_templates(self):
        self.assertEqual(templates.MAX, 50)
        self.assertEqual(subrecipe.MAX_ROWS, 12)                                   # «Строки по порядку» (до 12)
        cli = text("lib/kaskad/gw/cli_cfg.py")
        for cmd in ("list", "show", "issue", "unlink"):
            self.assertIn('tsub.add_parser("%s"' % cmd, cli)
        self.assertIn('csub.add_parser("show"', cli)
        for name in ("templates_list", "template_show", "template_issue", "template_unlink", "cfg_show"):
            self.assertIn(name, ACTIONS)
        for lang, _ in LANGS:
            core, tp, sr, sub = _js(lang), _page(lang, "templates"), _page(lang, "sub-recipe"), _cat(lang, "gw_sub")
            part = _item(self.raw[lang], "`kaskadctl gw template list | show | issue | unlink`")
            self._in(part, lang, core["nav.people"], core["n2.gGroups"], core["n2.ppTpl"], tp["tp.sec.path"],
                     tp["tp.sec.sub"], core["pth.unlink"], _f(tp["tp.giveT"]), tp["tp.whom"], core["ps.chg"],
                     tp["tp.grant"], sr["sr.name"], sr["sr.rows"], _how(core))
            for k in ("exits", "ru_direct", "sub_vless_awg"):
                self._in(part, lang, sub["gw_sub.tpl.builtin." + k])
            for k in ("own", "tpl", "ugroup", "default"):
                self._in(part, lang, _f(core["lv.src." + k]))
            self._in(part, lang, "12", "`gw cfg show`", "`cfg_show`", quoted=False)

    def test_the_hand_out_over_several_ips(self):
        self.assertEqual(give.ROLES, ("give", "reserve", "off"))
        self.assertEqual(give.mode({}), "mix")                                     # «Микс по пользователям» по умолчанию
        self.assertEqual(give.CERT_KINDS, ("sstp", "ikev2"))                        # always on the client address
        cli = text("lib/kaskad/gw/cli_addr.py")
        for cmd in ("role", "give", "pin", "v6", "direct", "out", "spread", "reset"):
            self.assertIn('asub.add_parser("%s"' % cmd, cli)
        for name in ("gateway_addresses_role", "gateway_addresses_give", "gateway_addresses_pin", "gateway_addresses_v6",
                     "gateway_direct", "gateway_out", "gateway_spread", "gateway_addresses_reset", "sub_recipe_set"):
            self.assertIn(name, ACTIONS)
        for lang, _ in LANGS:
            core, adr, sr, bot = _js(lang), _page(lang, "addresses"), _page(lang, "sub-recipe"), _cat(lang, "bot")
            part = _item(self.raw[lang], "`kaskadctl gw addresses role`")
            self._in(part, lang, adr["adr.seg.accept_give"], adr["adr.seg.reserve"], adr["adr.seg.off"],
                     adr["adr.lane.give"], adr["adr.how"], adr["adr.mode.one"], adr["adr.mode.mix"], adr["adr.mode.all"],
                     core["pth.addr"], core["pth.addr.pin"], core["pth.addr.v6"], sr["sr.a.main"], sr["sr.a.host"],
                     _f(sr["sr.a.n"], n="N"), sr["sr.a.all"], sr["sr.a.v6"], core["pth.addr.reAddr"],
                     _bot_head(bot["bot.mon.addr_fallback"]))
            for w in ("`gateway_addresses_role`", "`sub_recipe_set`", "`direct`", "`reset`", "VLESS TLS", "SSTP", "IKEv2"):
                self.assertIn(w, part, lang)

    def test_the_guard_went_silent_and_the_rotation(self):
        self.assertEqual(edge.STRIKES * edge.TICK, 20 * 60)                        # «20 мин тишины»
        self.assertEqual((edge.MIN_DEVS, edge.LEARN_DAYS), (2, 7))
        self.assertEqual((give.ROTATE_MIN, give.ROTATE_MAX), (1, 90))
        self.assertIn(">= 2", text("lib/kaskad/gw/edgenet.py").split("def wanted", 1)[1][:600])   # two addresses
        self.assertIn('"drop_dark": True', text("lib/kaskad/gw/give.py"))           # on by default
        cli = text("lib/kaskad/gw/cli_addr.py")
        for w in ('asub.add_parser("back"', '"--drop-dark"', '"--rotate"'):
            self.assertIn(w, cli)
        self.assertIn("gateway_addresses_back", ACTIONS)
        for w in ("rotate", "drop_dark"):
            self.assertIn(w, json.dumps(ACTIONS["gateway_addresses_give"]))
        for lang, q in LANGS:
            part = _item(self.raw[lang], "`kaskadctl gw addresses back <IP>`")
            dark = _cat(lang, "gw_edge")["gw_edge.event.dark"]
            head = dark.split(" {num}")[0]                                           # «Замолчал» / "Went silent:"
            self.assertIn(q % (head + " …"), part, lang)
            for w in ("`gateway_addresses_back`", "`kaskadctl gw addresses give --drop-dark off`",
                      "`kaskadctl gw addresses give --rotate N`", "`rotate`", "20 min" if lang == "en" else "20 мин",
                      "90"):
                self.assertIn(w, part, lang)
            # REV-release-3316 З-1: «off» keeps judging and telling (edge.py ``kept``; the bot sends addr_dark always) —
            # the watchdog is not «turned off», it only stops taking addresses out
            self.assertIn("only to report" if lang == "en" else "только сообщал", part, lang)
            self.assertIn("--drop-dark on", _cat(lang, "gw_edge")["gw_edge.event.dark_kept"], lang)
        self.assertIn("kept = not drop_on(st)", text("lib/kaskad/gw/edge.py"))
        self.assertNotIn("выключить сторож", self.ru_raw)
        self.assertNotIn("turn the watchdog off", self.en_raw)

    def test_the_refusal_of_give6_for_an_ipv4_names_the_role(self):
        """REV-release-3316 З-2: ``gw addresses give6 <IPv4>`` promised IPv4 «в следующем выпуске» — it is here: the
        role «Принимать и выдавать» (``gw addresses role <IP> give``)."""
        with contextlib.redirect_stderr(io.StringIO()):
            args = kcli.build_parser().parse_args(["gw", "addresses", "role", "192.0.2.7", "give"])
        self.assertTrue(callable(getattr(args, "func", None)))
        for lang, q in (("ru", "«%s»"), ("en", "“%s”")):
            msg = _cat(lang, "gw_mip")["gw_mip.err.give4_later"]
            self.assertIn("kaskadctl gw addresses role <IP> give", msg, lang)
            self.assertIn(q % _page(lang, "addresses")["adr.seg.accept_give"], msg, lang)

    def test_no_text_promises_the_next_release(self):
        """REV-release-3316 П-1 (one version, the owner 03.11): no new text promises «в следующем выпуске» / "the next
        release"; left — the issue of a certificate (``site.ops.email_later``); ``gw_ops.settings.no_net`` went in
        3.3.7.18 Г (the network of a protocol is here)."""
        left = {"ru": {"site.ops.email_later"}, "en": set()}
        for lang, w in (("ru", "следующем выпуске"), ("en", "next release")):
            got = set()
            # k3-select: dirs=lib/kaskad/i18n — every catalog of the language (R-3318a: the scan of k3_select placed)
            for f in glob.glob(os.path.join(kaskad.__path__[0], "i18n", "catalog", lang, "*.json")):
                with open(f, encoding="utf-8") as fh:
                    got.update(k for k, v in json.load(fh).items() if isinstance(v, str) and w in v)
            self.assertEqual(got, left[lang], lang)

    def test_the_screen_groups(self):
        eg_js = text("lib/kaskad/panel/static/pages/exits-groups.js")
        self.assertIn("const USUAL_PCT = 20;", eg_js)                               # «хуже обычного больше чем на 20 %»
        self.assertIn("const EXFP_MS = 10000;", text("lib/kaskad/panel/static/app.js"))   # «раз в 10 с»
        self.assertEqual(speed.PLAN_UP, 0.25)                                       # «не больше четверти загрузки»
        for lang, q in LANGS:
            core, eg = _js(lang), _page(lang, "exits-groups")
            part = _item(self.raw[lang], q % ("%s › %s" % (core["nav.exits"], core["ex.tabGroups"])))
            self._in(part, lang, _f(eg["ep.ord.usual"]), eg["ep.method.capacity"], _f(eg["ep.ord.spd"]),
                     eg["ep.ord.spdWait"], eg["ep.ord.spdNone"], eg["ep.ord.spdOn"],
                     eg["ep.ord.newOrder"] + " " + eg["ep.ord.show"], _f(eg["ep.ord.taken"], n="N"), eg["ep.restore"])
            rows = "R1 → R2 → R3" if lang == "en" else "Р1 → Р2 → Р3"                # historical 3.3.7.16 release note wording (ep.ord.R replaced in W1 o04)
            self._in(part, lang, rows, "10 s" if lang == "en" else "10 с", "20%", quoted=False)

    def test_measure_all_speeds(self):
        self.assertIn("const SQ_MS = 2000", text("lib/kaskad/panel/static/pages/exits-groups.js"))   # «раз в 2 с»
        pol = text("lib/kaskad/gw/cli_policy.py")
        for cmd in ("speedtest-all", "speedtest-status", "speedtest-stop"):
            self.assertIn('sub.add_parser("%s"' % cmd, pol)
        for name in ("speedtest_all", "speedtest_status", "speedtest_stop"):
            self.assertIn(name, ACTIONS)
        for lang, _ in LANGS:
            eg = _page(lang, "exits-groups")
            part = _item(self.raw[lang], "`gw speedtest-status`")
            self._in(part, lang, eg["ep.ord.runAll"], eg["ep.method.capacity"], _f(eg["ep.ord.runQ"], n="N"),
                     _f(eg["ep.ord.runNow"]), _f(eg["ep.ord.runFail"]), _f(eg["ep.ord.runN"], a="N", b="M"),
                     eg["ep.ord.runStop"], eg["ep.ord.budgetGo"])
            self._in(part, lang, "2 s" if lang == "en" else "2 с", "`speedtest_all`", quoted=False)

    def test_the_screen_all_exits(self):
        app = text("lib/kaskad/panel/static/app.js")
        self.assertIn('const EX_FK = "kaskad-exits-filter";', app)                  # the choice is remembered
        at = app.index('const head = [{ t: "" }, { t: t("ex.xt.cExit")')
        head = app[at:app.index("];", at)]
        order = [m.group(1) for m in re.finditer(r't\("ex\.xt\.(\w+)"\)', head)]      # REV-release-3316 П-3: all 8
        self.assertEqual(order, ["cExit", "addr", "cIp", "cState", "cType", "cGroup", "cRtt", "cAct"])
        for lang, q in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], q % ("%s › %s" % (core["nav.exits"], core["n2.exList"])))
            self._in(part, lang, " · ".join(core["ex.xt." + k] for k in order),
                     " · ".join(core["ex.xt." + k] for k in ("fAll", "fOk", "fBad")), core["ex.xt.fV4"],
                     core["ex.xt.fV6"], core["ex.xt.ipName"])

    def test_no_text_of_the_admin_names_3_3_7_17(self):
        """One release (the owner 03.11): IPv6 for devices, the roles of the addresses and the rest come in 3.3.7.16 —
        «Как откатить» rolls back to 3.3.7.15 and before, the guide of the MCP agent says «3.3.7.16»."""
        part = self.readme[self.readme.index("### Как откатить"):]
        self.assertIn("перед откатом на версию 3.3.7.15 или более раннюю, где его нет", part)
        # 3.3.7.18 (REV-release-3318 З-1): its own rollback to 3.3.7.17 comes first, RU and EN — the rest of the
        # section (the rollback of 3.3.7.16) still names no 3.3.7.17
        for head, nxt in (("**Откат с 3.3.7.18 на 3.3.7.17**", "Откат с 3.3.7.16 на 3.3.7.15"),
                          ("**Rolling back from 3.3.7.18 to 3.3.7.17**", "Rolling back from 3.3.7.16 to 3.3.7.15")):
            at = part.index(head)
            part = part[:at] + part[part.index(nxt, at):]
        self.assertNotIn("3.3.7.17", part)            # the hotfix 3.3.7.17 is in «Что нового» only
        guide = text("lib/kaskad/mcp/AGENT_GUIDE.md")
        self.assertNotIn("3.3.7.17", guide)
        self.assertIn("IPv6 для устройств (3.3.7.16)", guide)


if __name__ == "__main__":
    unittest.main()
