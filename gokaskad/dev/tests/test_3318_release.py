"""Kaskad 3.3.7.18 — one release of the parts А (the keys, the subscription and the links by the site's domain, the
self-signed certificate of the links seen, the renewal of the certificate for the IP), Б (no VLESS Reality masking as
VK sites, TLS 1.2 for new SSTP and OpenConnect, HTTP/2 for a new VLESS TLS), В («Очистить» of the events, the name of an
exit group at once), Г (an own /24 of a protocol) and the fixes of the stand T-3318 (the panel answers before xray
restarts, a TrustTunnel device without a restart of xray, tt:// in «Ключи и подписки», port 80 after ``ipcert issue``,
the new text of the tick ⚠РФ): one version (3.3.7.18 newer than 3.3.7.17 for the update), and «Что
нового» of 3.3.7.18 for the admin, tied to what the core, the panel, the CLI, MCP, the menu and the bot say (the
features themselves — their own tests: test_3318a_*, test_3318_vless_vk, test_3318_tls12_h2, panel/test_3318c …). What
did not go into the release (IP part 2, IPv6 in the tunnel, the ALPN choice in the protocol settings) is not promised;
a device made twice is not promised away (REV-release-3318 З-2: what the stand showed, not more). «Как откатить»
3.3.7.18 → 3.3.7.17 (REV-release-3318 З-1, REV-3318-post-stand З-4): the own networks back to the standard ones first,
the copy of version 2, what changes after it. The hotfix 3.3.7.17 below it: typographic apostrophes in English, the
rule finished in 3.3.7.18."""
import contextlib
import io
import json
import re
import subprocess
import time
import unittest
from unittest import mock

import kaskad
from kaskad import backup, cli as kcli
from kaskad.gw import addr, live, model, ops, xray
from kaskad.gw.inbounds import tunnel, vless as vin, vless_lists
from kaskad.i18n import tr
from kaskad.ipcert import http01, ops as iops
from kaskad.panel import api, once
from kaskad.site import dns as sdns, model as smodel
from tests import test_33715_release as r15            # the module, not its class: the loader runs it once
from tests.test_3371_release import entry, text

_flat, _bullets, _item, _sh, _cat, _js = r15._flat, r15._bullets, r15._item, r15._sh, r15._cat, r15._js
LANGS = r15.LANGS
ACTIONS = json.loads(text("lib/kaskad/mcp/actions.json"))["actions"]
KEYS = "WireGuard, AmneziaWG, OpenVPN, L2TP, PPTP, SOCKS5 %s VLESS Reality"      # «и» / "and"
IP, DOM = "192.0.2.10", "vpn.example.com"



def _was(text):
    """3.3.7.26 renamed the product in the texts (goKaskad K-3, owner 15.11); the entry of an earlier release quotes
    the words of its day — «Kaskad»."""
    return text.replace("goKaskad K-3", "Kaskad")


def _f(s, **kw):
    """A text of the core with its placeholders as the entry writes them («через {hours} ч» → «через … ч»)."""
    return re.sub(r"\{(\w+)\}", lambda m: kw.get(m.group(1), "…"), s)


def _iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def _st(host=IP, auto=True, a=(IP,), aaaa=(), cloudflare=False, age=0):
    """A state of the node with the site's domain (tests/test_3318a_host.py builds the same)."""
    doc = {"state": "ok", "a": list(a), "aaaa": list(aaaa), "own": [IP], "cloudflare": cloudflare,
           "aaaa_foreign": False, "aaaa_unknown": False, "checked_at": _iso(time.time() - age)}
    return {"gateway": {"host": host, "host_auto": auto},
            "site": {"domain": DOM, "mode": "domain", "cert": "letsencrypt", "dns": doc}}


class Release3318Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.18")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.18")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}

    def _in(self, part, lang, *words, quoted=True):
        q = dict(LANGS)[lang]
        for w in words:
            self.assertIn(q % w if quoted else w, part, (lang, w))

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.17, 3\.3\.7\.18, 3\.3\.7\.19, 3\.3\.7\.21, 3\.3\.7\.22, 3\.3\.7\.23, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("**3.3.7.21 — "), self.readme.index("**3.3.7.19 — "))
        self.assertLess(self.readme.index("**3.3.7.19 — "), self.readme.index("**3.3.7.18 — "))
        self.assertLess(self.readme.index("**3.3.7.18 — "), self.readme.index("**3.3.7.17 — "))
        self.assertLess(self.readme.index("**3.3.7.17 — "), self.readme.index("**3.3.7.16 — "))

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.17", "3.3.7.18", 0), ("3.3.7.18", "3.3.7.17", 1), ("3.3.7.18", "3.3.7.18", 1),
                         ("3.3.7.9", "3.3.7.18", 0), ("3.3.7.18", "3.3.8", 0), ("3.3.3", "3.3.7.18", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_seventeen_items_both_languages(self):
        """The main first — what the owner of a server sees: the keys and the links by the domain, the certificates
        (port 80 after the certificate for the IP next to them); then VLESS (VK masking, TLS 1.2 and HTTP/2), the own
        network of a protocol, the tick ⚠РФ, then the panel (the answer before the restart of xray, TrustTunnel,
        tt://, the events, the name of a group)."""
        heads = {"ru": ("Ключи через домен сайта.", "Когда ключи остаются на IP.",
                        "Ссылки страниц и подписок пользователей (/p/)", "Самоподписанный сертификат на порту ссылок",
                        "Сертификат для IP:", "Порт 80 после сертификата для IP свободен сразу.",
                        "Маскировку VLESS Reality под сайты ВК больше не выбрать.",
                        "Работающий VLESS Reality с маской ВК", "TLS 1.2 по умолчанию у новых SSTP и OpenConnect:",
                        "HTTP/2 у нового VLESS TLS:", "Своя сеть протокола:", "Новый текст галочки ⚠РФ:",
                        "Ответ панели — до перезапуска xray.", "Устройство TrustTunnel — без перезапуска xray.",
                        "Ключ `tt://` на компьютере:", "«Очистить» в событиях:", "Имя группы выходов — сразу:"),
                 "en": ("Keys by the site’s domain.", "When the keys stay on the IP.",
                        "Users’ page and subscription links (/p/)", "A self-signed certificate on the port of the links",
                        "The certificate for the IP:", "Port 80 after the certificate for the IP is free at once.",
                        "VLESS Reality masking as VK sites can no longer be chosen.",
                        "A working VLESS Reality with a VK masking site", "TLS 1.2 by default for new SSTP and OpenConnect:",
                        "HTTP/2 for a new VLESS TLS:", "An own network of a protocol:", "A new text of the ⚠РФ tick:",
                        "The panel answers before xray restarts.", "A TrustTunnel device without a restart of xray.",
                        "A `tt://` key on a computer:", '"Clear" in the events:', "An exit group’s name at once:")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 17, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        en_body = self.en_raw.split("**", 2)[2].replace("⚠РФ", "")         # the mark ⚠РФ is a name, in English too
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en_body), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"[Лл]юд|[Чч]еловек", self.ru_raw), "«Пользователи», not «люди»")
        self.assertIsNone(re.search(r"\b[Pp]eople", self.en_raw), '"Users", not "people"')
        # no addresses at all — so no real ones (the rule of the examples: example.com, 192.0.2.x, 2001:db8::)
        plain = re.sub(r"\b3\.3\.7\.\d+\b", "", self.e)                  # the versions are not addresses
        self.assertIsNone(re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|[0-9a-f]{1,4}::|\b[a-z0-9-]+\.(?:ru|com|net)\b",
                                    plain), "an address in the entry")

    def test_typographic_apostrophes_in_english(self):
        """server’s, site’s, Let’s — not the ASCII apostrophe (3.3.7.18 and the hotfix 3.3.7.17 under it)."""
        hotfix = entry(self.readme, "3.3.7.17")
        for name, part in (("3.3.7.18", self.en_raw), ("3.3.7.17", hotfix.partition("*In English.*")[2])):
            self.assertTrue(part.strip(), name)
            self.assertNotIn("'", part, name)
        self.assertIn("the server’s domain", hotfix)
        self.assertIn("the site’s domain", hotfix)

    def test_the_hotfix_3_3_7_17_says_the_rule_is_finished(self):
        hotfix = entry(self.readme, "3.3.7.17")
        ru, sep, en = hotfix.partition("*In English.*")
        self.assertTrue(sep)
        self.assertIn("В 3.3.7.18 правило доделано (выше)", _flat(ru))
        self.assertIn("In 3.3.7.18 the rule is finished (above)", _flat(en))
        self.assertEqual(len(_bullets(ru)), 1)
        self.assertEqual(len(_bullets(en)), 1)

    def test_every_command_parses(self):
        """Every command the entry quotes (`kaskadctl …`, its short forms `gw …`, `site …`) is one kaskadctl knows."""
        need = {("gw", "vless", "mask"): ["auto"], ("site", "domain"): ["example.com"]}
        seen = set()
        for lang in ("ru", "en"):
            for span in re.findall(r"`([^`]+)`", self.raw[lang]):
                words = span.split()
                if words[0] == "kaskadctl":
                    words = words[1:]
                if words[0] not in ("gw", "site", "ipcert", "panel", "update"):
                    continue
                argv = [{"<IP>": IP, "<сайт>": "example.com", "<site>": "example.com"}.get(w, w) for w in words]
                argv += need.get(tuple(argv), [])
                seen.add(" ".join(words))
                with contextlib.redirect_stderr(io.StringIO()):
                    try:
                        kcli.build_parser().parse_args(argv)
                    except SystemExit as e:
                        self.fail("%s: %r (%s)" % (lang, span, e))
        for cmd in ("site status", "gw host <IP>", "site dns", "site domain", "panel status", "ipcert issue",
                    "site cert-installed", "gw vless mask", "gw vless mask <сайт>", "gw apply", "gw vless show",
                    "gw inbound list", "gw events clear"):
            self.assertIn(cmd, seen)
        for name in ("vless_mask", "vless_show"):
            self.assertIn(name, ACTIONS)
            self.assertIn("`%s`" % name, self.ru_raw)
            self.assertIn("`%s`" % name, self.en_raw)

    # ── the keys and the links by the domain (part А) ──────────────────────────

    def test_the_keys_by_the_domain(self):
        self.assertEqual(model.CLIENT_HOST_KINDS, ("wg", "awg1", "awg2", "awg3", "openvpn", "l2tp", "pptp", "socks5",
                                                   "vless"))                  # the protocols of the item, Reality only
        self.assertEqual(sdns.FRESH, 48 * 3600)                                # «DNS проверен меньше 48 ч назад»
        with mock.patch.object(smodel, "active", return_value={"names": [DOM]}):
            self.assertEqual(model.client_host(_st()), DOM)                        # every condition — the domain
            for why, s in (("set by hand", _st(auto=False)), ("two A records", _st(a=(IP, "192.0.2.11"))),
                           ("an AAAA, even its own", _st(aaaa=("2001:db8::10",))), ("Cloudflare", _st(cloudflare=True)),
                           ("an old check of DNS", _st(age=sdns.FRESH + 60))):
                with self.subTest(why):
                    self.assertEqual(model.client_host(s), IP)
            self.assertEqual(tunnel.host(_st()), IP)                               # IKEv2, the self-signed: the IP
        with mock.patch.object(smodel, "active", return_value=None):              # the certificate expired
            self.assertEqual(model.client_host(_st()), IP)
        for lang, q in LANGS:
            part = _item(self.raw[lang], "`kaskadctl site status`")
            and_ = {"ru": "и", "en": "and"}[lang]
            self._in(part, lang, KEYS % and_, "IKEv2", "SSTP, OpenConnect, Hysteria2", quoted=False)
            self.assertIn(KEYS % and_, _cat(lang, "site_cli")["site_cli.status.host_keys"], lang)
            self.assertIn("(SSTP, OpenConnect, Hysteria2)", _cat(lang, "site_cli")["site_cli.status.host_keys"], lang)
            self.assertIn(KEYS % and_, _js(lang)["st.gwKeysDom"], lang)
            self.assertIn({"ru": "48 ч", "en": "48 h"}[lang], part, lang)

    def test_when_the_keys_stay_on_the_ip(self):
        self.assertIn('"OnCalendar=*-*-* 04:40:00"', text("lib/kaskad/site/acme.py"))     # «раз в сутки, в 04:40»
        self.assertIn("dns_refresh(", text("lib/kaskad/site/ops.py"))
        self.assertIn("17 → 4", _cat("ru", "bot")["bot.site.host_keys"])               # SSH-меню 17 → 4
        self.assertEqual(_sh("ru", "gw", "GW_M_HOST"), _js("ru")["st.gwHost"])          # «Адрес для клиентов»
        for lang, q in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], "`kaskadctl site dns`")
            self._in(part, lang, "%s › %s" % (core["nav.settings"], core["st.gw"]), core["st.gwHost"], core["c.save"],
                     core["st.detect"], core["site.clear"])
            self._in(part, lang, "`kaskadctl gw host <IP>`", "17 → 4", "04:40", "3.3.7.16", quoted=False)
            # «DNS домена … изменился» — the event of the journal and the bot (site/ops.dns_refresh)
            said = _f(_cat(lang, "site")["site.ops.dns_keys_ip"]).split(":")[0]
            self.assertIn(q % said, part, lang)
            # the panel itself says how to keep the IP and how to bring the domain back (its own quotes)
            pq = {"ru": "«%s»", "en": "“%s”"}[lang]
            for w in (core["c.save"], core["st.detect"]):
                self.assertIn(pq % w, core["st.gwKeysDom"], (lang, w))

    def test_the_links_by_the_domain(self):
        import inspect
        from kaskad.site import ops as sops
        self.assertTrue(callable(sops.adopt))                     # a live certificate on the disk taken, no new issue
        self.assertIs(inspect.signature(sops.set_domain).parameters["keep_working"].default, True)  # the owner's own
        self.assertIn("adopt(", inspect.getsource(sops.set_domain))
        for lang, q in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], "(/p/)")
            self._in(part, lang, core["site.clear"])
            self._in(part, lang, "`kaskadctl site domain`", "Let’s Encrypt", quoted=False)
            moved = _cat(lang, "site")["site.ops.people_links_to_domain"]
            self.assertIn({"ru": "пользователей со ссылками", "en": "users with links"}[lang], moved, lang)
            self.assertIn({"ru": "подписку лучше добавить заново", "en": "better add the subscription again"}[lang],
                          moved, lang)
            self.assertIn({"ru": "пока у IP есть свой сертификат", "en": "while the IP has its own certificate"}[lang],
                          moved, lang)
            self.assertIn({"ru": "пока у IP есть свой сертификат", "en": "while the IP has its own certificate"}[lang],
                          part, lang)

    def test_the_self_signed_certificate_of_the_links(self):
        for f in ("lib/kaskad/panel/api.py", "lib/kaskad/panel/cli.py", "lib/kaskad/site/ops.py",
                  "lib/kaskad/summary.py"):                    # «Обзор», panel status, site status / the bot, the menu
            self.assertIn("links_cert_warning", text(f), f)
        self.assertIn("links_warning", text("lib/kaskad/site/cli.py"))
        self.assertIn("links_warning", text("lib/kaskad/bot/site.py"))
        for lang, q in LANGS:
            core, cat = _js(lang), _cat(lang, "panel")
            part = _item(self.raw[lang], "`kaskadctl site cert-installed`")
            domain = _cat(lang, "bot")["bot.menu.btn_domain"].split(" ", 1)[1]     # «🌐 Домен» → «Домен»
            self._in(part, lang, core["nav.overview"], domain)
            self._in(part, lang, "`kaskadctl panel status`", "`site status`", "`kaskadctl ipcert issue`", "TCP 80",
                     quoted=False)
            self.assertIn("kaskadctl ipcert issue", cat["panel.conf.linksFixIp"], lang)
            self.assertIn("TCP 80", cat["panel.conf.linksFixIp"], lang)
            self.assertIn("kaskadctl site cert-installed", cat["panel.conf.linksFixDomain"], lang)
            self.assertIn({"ru": "самоподписанный сертификат", "en": "a self-signed certificate"}[lang],
                          cat["panel.conf.linksSelfSigned"], lang)

    def test_the_certificate_for_the_ip(self):
        src = text("lib/kaskad/ipcert/ops.py")
        self.assertIn('timer_state() != "none"', src)             # only a missing timer is made; one switched off stays
        self.assertIn('cfg["public"]["on"]', src)                 # needed only while the panel listens from the internet
        # «таймер ставится сам, если его нет, а сертификат есть и нужен; выключенный вами — остаётся выключенным»
        for timer, need, made in (("none", True, True), ("off", True, False), ("none", False, False)):
            with self.subTest(timer=timer, need=need), mock.patch.object(iops.store, "info", return_value={}), \
                    mock.patch.object(iops, "timer_state", return_value=timer), \
                    mock.patch.object(iops, "needed", return_value=need), \
                    mock.patch.object(iops, "ensure_units") as eu, mock.patch.object(iops.util, "log_tr"):
                self.assertIs(iops.heal_timer(runner=object()), made)
                self.assertEqual(eu.called, made)
        for lang, q in LANGS:
            cat = _cat(lang, "gw_host")
            part = _item(self.raw[lang], "kaskad-ipcert.timer")
            what, _, no = _f(cat["gw_host.find.cert_ip.crit_noreason"]).partition(" — ")
            self._in(part, lang, what, no)                         # «Сертификат … через … ч» вместо «продление не идёт»
            self.assertIn("kaskad-ipcert.timer", cat["gw_host.find.cert_ip.crit_notimer"], lang)
            self.assertIn("kaskadctl ipcert issue", cat["gw_host.find.cert_ip.crit_notimer"], lang)
            self.assertIn({"ru": "порта 80", "en": "port 80"}[lang], cat["gw_host.reason.challenge"], lang)
            self.assertIn({"ru": "порт 80 занят", "en": "port 80 is taken"}[lang], cat["gw_host.reason.port80"], lang)
            self._in(part, lang, "`kaskadctl ipcert issue`", "Let’s Encrypt", quoted=False)

    # ── VLESS (part Б) ─────────────────────────────────────────────────────────

    def test_no_new_vk_masking(self):
        self.assertTrue(vless_lists.vk_group("vk.com"))
        self.assertEqual([d for d in vless_lists.RU + vless_lists.INT if vless_lists.vk_group(d)], [])
        with self.assertRaises(Exception) as cm:
            vin.refuse_vk("vk.com")
        self.assertEqual(cm.exception.data["kind"], "mask_vk")
        for lang, q in LANGS:
            core, cat = _js(lang), _cat(lang, "gw_in_vless")
            part = _item(self.raw[lang], "`vless_mask`")
            self._in(part, lang, core["vl.auto"], core["vl.mask.title"])
            self._in(part, lang, "`kaskadctl gw vless mask`", "goInstaller", quoted=False)
            self.assertIn(core["vl.auto"], cat["gw_in_vless.err.vk_how"], lang)
            scan = {"ru": "«Защита от сканеров»", "en": "“Scanner protection”"}[lang]
            self.assertIn(scan, cat["gw_in_vless.err.vk"], lang)
            self.assertIn(scan.replace("“", '"').replace("”", '"'), part, lang)

    def test_a_working_vk_masking_site(self):
        w = vin.vk_warn({"security": "reality", "sni": "vk.com", "dest": "vk.com:443"})
        self.assertEqual(w["group"], "vk.com")
        self.assertIsNone(vin.vk_warn({"security": "tls", "sni": "vk.com"}))      # on TLS the masking is not used
        app = text("lib/kaskad/panel/static/app.js")
        self.assertIn('isObj(rec.mask_vk) ? U.btn(t("vl.vkChange")', app)          # instead of «Оставить Reality»
        for lang, q in LANGS:
            core = _js(lang)
            setup = _js(lang, "setup/setup-i18n-%s.js")
            self.assertEqual(setup["dm.vl.vkChange"], core["vl.vkChange"], lang)   # the wizard says the same
            part = _item(self.raw[lang], "`vless_show`")
            self._in(part, lang, core["vl.maskBtn"], core["vl.vkChange"], core["vl.keepReality"],
                     core["vl.confirmReality"])
            self._in(part, lang, "`kaskadctl gw apply`", "`kaskadctl gw vless show`", "`gw inbound list`", ".kbk",
                     quoted=False)
            warn = _f(_cat(lang, "gw_in_vless")["gw_in_vless.vk.warn"]).split(". ")[0].split(":")[0]
            self.assertIn(q % warn, part, lang)                    # «Сайт маскировки … — из группы ВК»

    def test_tls_1_2_and_http2_of_new_inbounds(self):
        self.assertEqual((tunnel.TLS_NEW, tunnel.TLS_NEW_KINDS), ("1.2", ("sstp", "ocserv")))
        self.assertEqual(ops.fresh_fields("sstp"), {"tls": {"versions": "1.2"}})
        self.assertEqual(ops.fresh_fields("ocserv"), {"tls": {"versions": "1.2"}})
        self.assertEqual(tunnel.tls_versions({}), "1.2-1.3")                 # an installed one keeps its versions
        self.assertEqual(vin.ALPN_NEW, "h2,http/1.1")
        self.assertEqual(ops.fresh_fields("vless"), {"fp": "safari", "tls": {"alpn": "h2,http/1.1"}})
        self.assertEqual(vin.alpn_of({}), "http/1.1")                        # an installed VLESS TLS — as before
        rec = {"security": "reality"}
        self.assertTrue(vin.alpn_to_tls(rec))                                # Reality → TLS takes HTTP/2
        self.assertEqual(vin.alpn_of(rec), "h2,http/1.1")
        self.assertEqual(vin.server_alpn(rec), ["h2", "http/1.1"])            # on the server too
        with mock.patch.object(ops.model, "inbound", return_value={"security": "tls"}):
            self.assertEqual(ops.tls_choices({}, "vless"), ["1.2-1.3", "1.3"])     # VLESS: no «только 1.2»
            self.assertEqual(ops.tls_choices({}, "sstp"), ["1.2-1.3", "1.3", "1.2"])
        for lang, q in LANGS:
            core, cat = _js(lang), _cat(lang, "gw_ops")
            tls = _item(self.raw[lang], "SSTP and OpenConnect:" if lang == "en" else "SSTP и OpenConnect:")
            self._in(tls, lang, cat["gw_ops.settings.tls.only12"], cat["gw_ops.settings.tls.both"],
                     cat["gw_ops.settings.tls.only13"], core["nav.inbounds"], core["ps.tlsVer"])
            self.assertIn("(%s)" % cat["gw_ops.settings.tls_hint.only12"], _flat(tls), lang)
            h2 = _item(self.raw[lang], "HTTP/2 " + {"ru": "у нового", "en": "for a new"}[lang])
            self._in(h2, lang, cat["gw_ops.settings.tls.both"], cat["gw_ops.settings.tls.only13"], core["vl.details"])
            self._in(h2, lang, "h2", "http/1.1", "Vision", "`kaskadctl gw vless show`", quoted=False)
            self.assertNotIn(q % cat["gw_ops.settings.tls.only12"], h2, lang)       # VLESS has no «только 1.2»
            self.assertIn("Vision", cat["gw_ops.settings.tls_note.vless"], lang)

    # ── the panel (part В) ─────────────────────────────────────────────────────

    def test_the_answer_before_the_restart_and_a_device_made_once(self):
        """REV-release-3318 З-2: no «больше не создаётся дважды», no «браузер сам повторял» — what the stand showed (one
        device for a user made with a device) and why (the answer was lost with the restart of xray: now it comes
        before it); a repeat of the same request is answered, not run again; a failed restart after it is said."""
        self.assertTrue(hasattr(once, "Replay"))
        app = text("lib/kaskad/panel/static/app.js")
        self.assertIn('request("POST", "/api/gw/users", b, { idem: true })', app)
        self.assertIn('request("POST", "/api/gw/devices", b, { idem: true })', app)
        self.assertIn("with _PERSON:", text("lib/kaskad/setup/steps.py"))          # the wizard: the same device back
        for fn in (api.gw_inbound_option, api.gw_device_add, api.gw_device_del, api.gw_user_add):
            self.assertIs(getattr(fn, "answer_first", False), True, fn.__name__)
        for f in ("lib/kaskad/panel/api.py", "lib/kaskad/summary.py", "lib/kaskad/gw/ops.py", "lib/kaskad/bot/gateway.py"):
            self.assertIn("xray.after_failed_text()", text(f), f)                 # «Обзор», шапка SSH, gw status, бот
        for lang, q in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], {"ru": "до перезапуска xray.", "en": "before xray restarts."}[lang])
            self._in(part, lang, core["pp.addDevice"], core["pp.addUser"], core["nav.overview"],
                     core["err.net"].split(".")[0])
            self._in(part, lang, "SOCKS5 UDP", "`kaskadctl gw status`", "`kaskadctl gw apply`", quoted=False)
            self.assertIn({"ru": "На стенде при создании пользователя с устройством устройство теперь одно",
                           "en": "On the test stand creating a user with a device now gives one device"}[lang], part)
        for w in ("больше не создаётся дважды", "браузер сам повторял", "no longer created twice", "by itself, and a second"):
            self.assertNotIn(w, _flat(self.e), w)

    def test_a_trusttunnel_device_without_a_restart_of_xray(self):
        self.assertIn("gw-tt", xray.whole_tags())
        self.assertTrue(callable(xray.cut_whole_conns) and callable(xray._answer_later))
        for lang, q in LANGS:
            part = _item(self.raw[lang], {"ru": "Устройство TrustTunnel", "en": "A TrustTunnel device"}[lang])
            self._in(part, lang, "`ss`", quoted=False)
            self._in(part, lang, {"ru": "блок", "en": "block"}[lang])
            self.assertIn({"ru": "перезапускается только сервер TrustTunnel", "en": "only the TrustTunnel server restarts"}[lang],
                          part, lang)

    def test_tt_keys_on_a_computer(self):
        ux = text("lib/kaskad/panel/static/ux.js")
        self.assertIn("var KEY_SCHEMES = { vpn: 'awg', vless: 'vless', tt: 'tt', hysteria2: 'hy2', hy2: 'hy2', ss: 'ss', "
                      "trojan: 'trojan', vmess: 'vmess' };", ux)
        self.assertIn("function subLine(text)", ux)                                # REV-3318-post-stand П-3
        for lang, q in LANGS:
            core, uxs = _js(lang), _js(lang, "ux-i18n-%s.js")
            part = _item(self.raw[lang], "`tt://`")
            self._in(part, lang, core["nav.exits"], core["n2.exKeys"], uxs["ei.bad"].split(" — ")[0],
                     uxs["ei.oneSub"].split(" — ")[0])
            self._in(part, lang, "Hysteria2", "Shadowsocks", "Trojan", "VMess", "TOML", quoted=False)

    def test_port_80_after_the_certificate_for_the_ip(self):
        self.assertIn("socketserver.TCPServer.server_bind(self)", text("lib/kaskad/ipcert/http01.py"))
        self.assertTrue(http01._Server.allow_reuse_address)
        for lang, q in LANGS:
            part = _item(self.raw[lang], {"ru": "Порт 80 после", "en": "Port 80 after"}[lang])
            self._in(part, lang, _cat(lang, "ipcert")["ipcert.port80.other"].split(" — ")[0])
            self._in(part, lang, "`kaskadctl ipcert issue`", "`kaskadctl site cert issue`", quoted=False)

    def test_an_own_network_of_a_protocol(self):
        self.assertEqual({k: addr.KIND_SUBNET[k] for k in ("l2tp", "pptp", "sstp")}, dict.fromkeys(("l2tp", "pptp", "sstp"), "ppp"))
        self.assertTrue(callable(ops._fresh_pools) and callable(addr.pick_pool))
        self.assertEqual(backup.MAGIC2, "KASKAD-BACKUP 2")
        for argv in (["gw", "inbound", "set", "wg", "--net", "random", "--yes"], ["gw", "inbound", "show", "wg"],
                     ["gw", "inbound", "set", "openvpn", "--net", "default", "--net-proto", "tcp", "--yes"]):
            self.assertTrue(callable(getattr(kcli.build_parser().parse_args(argv), "func", None)), argv)
        for lang, q in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], {"ru": "Своя сеть протокола:", "en": "An own network of a protocol:"}[lang])
            self._in(part, lang, core["nav.inbounds"], core["ps.netT"], core["ps.netKept"], core["ps.netRnd"],
                     core["ps.netOwn"], core["ps.waitChip"], _sh(lang, "gwproto", "GWP_NET_ITEM"))
            self._in(part, lang, "17 → 1", "`kaskadctl gw inbound show <%s>`" % {"ru": "вид", "en": "kind"}[lang],
                     "--net <%s>|random|default" % {"ru": "сеть", "en": "network"}[lang], "3.3.7.18", quoted=False)
            self.assertIn({"ru": "L2TP, PPTP и SSTP делят одну сеть", "en": "L2TP, PPTP and SSTP share one network"}[lang],
                          part, lang)

    def test_the_new_text_of_the_rf_tick(self):
        old = {"ru": "Скрипт не используется на территории РФ", "en": "The script is not used in the Russian Federation"}
        for lang, q in LANGS:
            part = _item(self.raw[lang], "⚠РФ")
            self._in(part, lang, tr("rules.rf.consent", lang), old[lang])
            self.assertNotEqual(tr("rules.rf.consent", lang), old[lang])
            self.assertIn("MCP", part, lang)

    def test_clear_the_events(self):
        self.assertEqual(live.OUTAGE_PAIRS, {"node_offline": "node_online", "node_ru_offline": "node_ru_online"})
        for lang, q in LANGS:
            core = _js(lang)
            part = _item(self.raw[lang], "`kaskadctl gw events clear`")
            self._in(part, lang, core["ov.evClear"], core["ov.events"], core["ov.evAll"])
            self.assertIn(q.split("%s")[0] + core["nav.overview"], part, lang)        # «в «Обзоре»» / "in "Overview""
            # the outage going on stays — the words of the window «Очистить список событий?»
            going = {"ru": "Идущая авария (сервер без связи или не достаёт до российских адресов)",
                     "en": "An outage going on (the server offline or not reaching Russian addresses)"}[lang]
            self.assertIn(going, core["ov.evClearText"], lang)
            self.assertIn(going, part, lang)

    def test_the_name_of_an_exit_group(self):
        self.assertIn("function syncName(f, fresh)", text("lib/kaskad/panel/static/pages/exits-groups.js"))
        for lang, q in LANGS:
            core, kit = _js(lang), _js(lang, "kit-i18n-%s.js")
            part = _item(self.raw[lang], "⋯")
            self._in(part, lang, "%s › %s" % (core["nav.exits"], core["ex.tabGroups"]), kit["kit.rename"],
                     core["c.save"], "⋯")
            self.assertEqual(core["n2.exRu"], {"ru": "Внутренние группы", "en": "Domestic groups"}[lang])
            self.assertIn({"ru": "«Внутренних группах»", "en": '"Domestic groups"'}[lang], part, lang)

    # ── what is not in the release ─────────────────────────────────────────────

    def test_what_did_not_go_in_is_not_promised(self):
        """IP part 2, IPv6 in the tunnel (the plan of 3.3.7.18 — not this release), the ALPN choice in «Настройки
        протокола» (R-3318b: a new step), «в следующем выпуске»; no later version named. TrustTunnel is named by the
        fixes of the stand only (its device, tt:// in the window) — no new exit or inbound of it is promised."""
        ru, en = _flat(self.ru_raw), _flat(self.en_raw)
        for w in ("IPv6", "следующ", "3.3.7.19", "Ш1", "сторож", "выход TrustTunnel", "вход TrustTunnel"):
            self.assertNotIn(w, ru)
        for w in ("IPv6", "next release", "later release", "3.3.7.19", "watchdog", "ALPN choice", "TrustTunnel exit",
                  "TrustTunnel inbound"):
            self.assertNotIn(w, en)
        for lang in ("ru", "en"):
            tt = [b for b in _bullets(self.raw[lang]) if "TrustTunnel" in b]
            self.assertEqual(len(tt), 2, lang)                                     # the device and the window
        self.assertNotIn("3.3.7.19", self.e)                  # the entry of 3.3.7.18 names no later version
        # the HTTP/2 item promises no switch of an installed VLESS TLS (no ALPN field in «Настройки» of a protocol)
        for lang, q in LANGS:
            h2 = _item(self.raw[lang], "HTTP/2 " + {"ru": "у нового", "en": "for a new"}[lang])
            self.assertIn({"ru": "http/1.1, как было", "en": "keeps http/1.1, as before"}[lang], h2, lang)
            for w in ({"ru": "Настройки", "en": "Settings"}[lang], _js(lang)["c.save"]):
                self.assertNotIn(q % w, h2, (lang, w))



class Rollback3318Test(unittest.TestCase):
    """REV-release-3318 З-1, REV-3318-post-stand З-4: «Как откатить» 3.3.7.18 → 3.3.7.17 — RU and *In English.*: the
    own networks back first (every protocol installed on 3.3.7.18 has one), the copy of version 2, what changes."""

    def setUp(self):
        readme = text("README.md")
        part = readme[readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        self.part = {"ru": _flat(ru[ru.index("**Откат с 3.3.7.18 на 3.3.7.17**"):ru.index("Откат с 3.3.7.16 на 3.3.7.15")]),
                     "en": _flat(en[en.index("**Rolling back from 3.3.7.18 to 3.3.7.17**"):
                                    en.index("Rolling back from 3.3.7.16 to 3.3.7.15")])}
        self.readme = readme

    def test_one_line_each(self):
        self.assertEqual(len(re.findall(r"(?m)^.*(?:3\.3\.7\.18 на 3\.3\.7\.17|3\.3\.7\.18 to 3\.3\.7\.17).*$",
                                        self.readme)), 2)

    def test_the_networks_first(self):
        what = {"ru": ("вид", "Протокол, впервые поставленный на 3.3.7.18, получил случайную сеть /24",
                       "где её меняли", "не подключатся, пока им не выдать настройки заново"),
                "en": ("kind", "A protocol installed for the first time on 3.3.7.18 got a random /24 network",
                       "whose network was changed", "do not connect until they get their settings again")}
        for lang, q in LANGS:
            s, (kind, fresh, changed, broken) = self.part[lang], what[lang]
            for w in ("`kaskadctl gw inbound set <%s> --net default --yes`" % kind, "`--net-proto udp`",
                      "`--net-proto tcp`", "`kaskadctl gw inbound show <%s>`" % kind, fresh, changed, broken,
                      "WireGuard", "AmneziaWG", "L2TP, PPTP"):
                self.assertIn(w, s, (lang, w))
            own = tr("gw_cli.settings.net_own", lang, proto="", cur="…", std="…").strip()
            self.assertIn(q % own, s, lang)
            self.assertIn(q % _js(lang)["ps.waitChip"], s, lang)
            self.assertLess(s.index("--net default --yes"), s.index("KASKAD-BACKUP 2"), lang)
        for argv in (["gw", "inbound", "set", "wg", "--net", "default", "--yes"],
                     ["gw", "inbound", "set", "openvpn", "--net", "default", "--net-proto", "udp", "--yes"],
                     ["gw", "inbound", "show", "wg"], ["gw", "exit-add"]):
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    args = kcli.build_parser().parse_args(argv)
            except SystemExit:
                self.fail("kaskadctl %s: %s" % (" ".join(argv), err.getvalue()[-300:]))
            self.assertTrue(callable(getattr(args, "func", None)), argv)

    def test_the_copy(self):
        for lang, q in LANGS:
            s = self.part[lang]
            self.assertIn("`%s`" % backup.MAGIC2, s, lang)
            self.assertIn("`%s`" % backup.MAGIC, s, lang)
            self.assertIn(q % _was(tr("backup.err.newer", lang, version="2").split(" (")[0]), s, lang)

    def test_what_changes_after_it(self):
        """The five of REV-release-3318 З-1 and what the fixes of the stand bring back."""
        words = {"ru": ("правилу 3.3.7.17", "выдача по нескольким IP", "сертификат для IP", "HTTP/1.1", "h2 и http/1.1",
                        "ВК", "«Очистить»", "«только 1.2»", "⚠РФ", "TrustTunnel", "`tt://`", "`kaskadctl ipcert issue`",
                        "`kaskadctl gw exit-add`"),
                "en": ("rule of 3.3.7.17", "hand-out over several IPs", "certificate for the IP", "HTTP/1.1",
                       "h2 and http/1.1", "VK", '"Clear"', '"1.2 only"', "⚠РФ", "TrustTunnel", "`tt://`",
                       "`kaskadctl ipcert issue`", "`kaskadctl gw exit-add`")}
        for lang, q in LANGS:
            core, uxs = _js(lang), _js(lang, "ux-i18n-%s.js")
            for w in words[lang]:
                self.assertIn(w, self.part[lang], (lang, w))
            for w in (core["err.net"].split(".")[0], core["pp.addDevice"], uxs["ei.bad"].split(" — ")[0]):
                self.assertIn(q % w, self.part[lang], (lang, w))
            keys = {"ru": "«Ключах и подписках»", "en": q % core["n2.exKeys"]}[lang]     # RU: «в «Ключах и подписках»»
            self.assertEqual(core["n2.exKeys"], {"ru": "Ключи и подписки", "en": "Keys and subscriptions"}[lang])
            self.assertIn(keys, self.part[lang], lang)
            self.assertEqual(_cat(lang, "gw_ops")["gw_ops.settings.tls.only12"], {"ru": "только 1.2", "en": "1.2 only"}[lang])


if __name__ == "__main__":
    unittest.main()
