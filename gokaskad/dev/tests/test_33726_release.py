"""goKaskad K-3 3.3.7.26 — the new name (fix-26-name), a one-time link spent only by the button «Войти» (S-1), downloads
redirected to https only (U-2), the fence of the gateway's xray off the devices' networks, private ranges and the node's
own addresses (U-1, U1-a/b/c), HSTS on the domain (M-1), incy first in «Подписка» (fix-26-sub), the fixes of
«Выходы», the header, the user pages (fix-26-ui, fix-26-user), the 30-day strip, the journal, the IP certificate retry
timer, the CLI groups by name and the reserved DNS ports (fix-26-rest). One version (3.3.7.26 newer than 3.3.7.25 for
the update), «Что нового» RU / *In English.* tied to what the panel, the catalogs and the code say, and «Как откатить»
3.3.7.26 → 3.3.7.25 by the commit of 3.3.7.25 with no step: 3.3.7.26 writes no new name on disk (the diff is read), its
nft rules live in chains 3.3.7.25 flushes on the apply the installation runs, and the timer kaskad-ipcert.timer it may
set is read by the code of 3.3.7.25 itself (no git — those parts are skipped)."""
# k3-select: files=README.md,install.sh — the entry and the version line are read from the repository

import os
import re
import shutil
import subprocess
import types
import unittest
from unittest import mock

import kaskad
from kaskad.gw import install_apps, issue_os, net
from kaskad.gw import ops as gw_ops
from tests import test_33715_release as r15            # the modules, not their classes: the loader runs them once
from tests.test_3371_release import entry, text
from tests.test_selfupdate_proto_redir import sh_function

_flat, _bullets, _item = r15._flat, r15._bullets, r15._item
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV25 = "40df6156b82443afa46974774df2282da0916687"        # Kaskad 3.3.7.25 as released to test
NAME = "goKaskad K-3"


def _git(*args):
    if not shutil.which("git") or not os.path.isdir(os.path.join(REPO, ".git")) and \
            not os.path.isfile(os.path.join(REPO, ".git")):
        return None
    r = subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def _old(case, pkg, name):
    """lib/kaskad/<pkg>/<name>.py of 3.3.7.25 itself (git show), a module of the package kaskad.<pkg> (its own imports:
    the kaskad of now) — or the test skipped without git or the commit."""
    src = _git("show", REV25 + ":lib/kaskad/%s/%s.py" % (pkg, name))
    if src is None:
        case.skipTest("no git or no commit %s" % REV25[:8])
    case.assertIn('__version__ = "3.3.7.25"', _git("show", REV25 + ":lib/kaskad/__init__.py") or "")
    old = types.ModuleType("kaskad.%s._%s_33725" % (pkg, name))
    old.__package__, old.__file__ = "kaskad." + pkg, "%s.py@%s" % (name, REV25[:8])
    exec(compile(src, old.__file__, "exec"), old.__dict__)
    return old


def _words(lang):
    """The panel's words: app (i18n-<lang>.js) and «Выходы › Группы» (pages/exits-groups-i18n-<lang>.js)."""
    w = dict(r15._js(lang))
    w.update(r15._js(lang, "pages/exits-groups-i18n-%s.js"))
    return w


def _n(s):
    """A catalog text with its placeholder said as the README says it: «{n}» / «{min}» -> «N», «{ref}» -> «…»."""
    return re.sub(r"\{(?:n|min)\}", "N", s).replace("{ref}", "…").replace("“{ref}”", "“…”")


class Release33726Test(unittest.TestCase):
    def setUp(self):
        self.readme = text("README.md")
        self.e = entry(self.readme, "3.3.7.26")
        self.ru_raw, sep, self.en_raw = self.e.partition("*In English.*")
        self.assertTrue(sep, "no English part of 3.3.7.26")
        self.raw = {"ru": self.ru_raw, "en": self.en_raw}
        self.flat = {"ru": _flat(self.ru_raw), "en": _flat(self.en_raw)}

    def item(self, lang, ru, en):
        return _item(self.raw[lang], {"ru": ru, "en": en}[lang])

    # ── the version ────────────────────────────────────────────────────────────

    def test_one_version(self):
        self.assertEqual(kaskad.__version__, "3.5.12")
        m = re.search(r'(?m)^KASKAD_VERSION="([^"]+)"', text("install.sh")[:4096])
        self.assertEqual(m.group(1), kaskad.__version__)
        self.assertRegex(self.readme, r"(?m)^## goKaskad K-3 \(версии [^)]*, 3\.3\.7\.24, 3\.3\.7\.25, 3\.3\.7\.26, 3\.3\.7\.27, 3\.3\.7\.28, 3\.4, 3\.4\.1, 3\.4\.2, 3\.4\.3, 3\.4\.4, 3\.4\.5, 3\.4\.6, 3\.4\.7, 3\.4\.8, 3\.4\.9, 3\.4\.10, 3\.4\.11, 3\.5, 3\.5\.1, 3\.5\.2, 3\.5\.3, 3\.5\.4, 3\.5\.5, 3\.5\.6, 3\.5\.7, 3\.5\.8, 3\.5\.9, 3\.5\.10, 3\.5\.11 и 3\.5\.12\)")
        first = re.compile(r"(?m)^\*\*(\d+(?:\.\d+){1,3}) — ").search(self.readme, self.readme.index("### Что нового"))
        self.assertEqual(first.group(1), "3.5.12")
        self.assertLess(self.readme.index("*In English.* **3.3.7.27 — "), self.readme.index("**3.3.7.26 — "))
        self.assertLess(self.readme.index("**3.3.7.26 — "), self.readme.index("*In English.* **3.3.7.26 — "))
        self.assertLess(self.readme.index("*In English.* **3.3.7.26 — "), self.readme.index("**3.3.7.25 — "))
        self.assertEqual(self.readme.count("**3.3.7.26 — "), 2)                  # one entry: RU and its *In English.*
        for w in ("Черновик", "черновик", "Draft", "draft", "номер ставит координатор", "TODO", "XXX"):
            self.assertNotIn(w, self.e, w)                                        # the draft marks are gone

    def test_the_update_sees_it_newer(self):
        fn = re.search(r"(?m)^k3_ver_lt\(\) \{.*\}$", text("install.sh")).group(0)
        for a, b, lt in (("3.3.7.25", "3.3.7.26", 0), ("3.3.7.24", "3.3.7.26", 0), ("3.3.7.26", "3.3.7.25", 1),
                         ("3.3.7.26", "3.3.7.26", 1), ("3.3.7.9", "3.3.7.26", 0), ("3.3.7.26", "3.3.8", 0)):
            rc = subprocess.run(["bash", "-c", fn + '\nk3_ver_lt "$1" "$2"', "_", a, b], capture_output=True).returncode
            self.assertEqual(rc, lt, (a, b))

    # ── the entry as a whole ───────────────────────────────────────────────────

    def test_sixteen_items_both_languages(self):
        heads = {"ru": ("Новое имя — goKaskad K-3:", "Ссылка входа в панель и ссылка быстрой настройки",
                        "Обновление из меню 11 и скачивание с GitHub", "xray шлюза больше не открывает соединения",
                        "Панель на домене с действующим сертификатом", "Вкладка «Подписка»",
                        "«Выдать настройки» › «Подписка», блок «Как увидит приложение»:", "«Выходы › Все выходы»:", "Шапка:", "«Пользователи и устройства» и «Обзор»",
                        "«Скопировать» новой ссылки подписки", "«Обзор», полоса «30 дней»:", "Журнал:",
                        "Сертификат на IP-адрес сервера", "`kaskadctl gw`:", "Протоколу больше нельзя назначить порт"),
                 "en": ("The new name is goKaskad K-3:", "A sign-in link of the panel and a quick setup link",
                        "The update from menu 11 and the downloads from GitHub",
                        "The gateway's xray no longer opens connections", "The panel on a domain with a valid certificate",
                        "The tab «Subscription»", "«Issue settings» › «Subscription», the block «How the app will see it»:",
                        "«Exits › All exits»:", "The header:",
                        "«Users & devices» and «Overview»", "«Copy» of a new subscription link",
                        "«Overview», the strip «30 days»:", "The journal:", "The certificate of the server's IP address",
                        "`kaskadctl gw`:", "An inbound can no longer get a port")}
        for lang in ("ru", "en"):
            got = _bullets(self.raw[lang])
            self.assertEqual(len(got), 16, lang)
            for i, (b, h) in enumerate(zip(got, heads[lang])):
                self.assertTrue(b.startswith(h), (lang, i, b[:60]))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", self.en_raw), "Cyrillic in the English part")
        self.assertIsNone(re.search(r"\w\.ru\b", self.e))                         # neutral domains only
        for lang, words in (("ru", ("следующем выпуске", "следующей версии")), ("en", ("next release",))):
            for w in words:                                  # nothing promised for a later release
                self.assertNotIn(w, self.flat[lang].lower(), (lang, w))
        # the TrustTunnel IPv6 false alarm (REV-26-rest F1) came and went inside 3.3.7.26 — no fix of 3.3.7.25 to tell
        for lang in ("ru", "en"):
            self.assertNotIn("TrustTunnel", self.flat[lang], lang)

    # ── the items said as the panel, the catalogs and the code say them ────────

    def test_the_name(self):
        """issue_os.BRAND names the keys inside the apps and the subscription title; the Windows connections and the
        .conf files keep their names; the iOS profile keeps its identifier (so a new one replaces the old one)."""
        self.assertEqual(issue_os.BRAND, NAME)
        self.assertEqual(issue_os.CONF_BASE, "goKaskadPro")
        self.assertTrue(all(v.startswith("Kaskad ") for v in issue_os._CONN_NAME.values()), issue_os._CONN_NAME)
        self.assertIn('"%s · %s" % (issue_os.BRAND, ', text("lib/kaskad/panel/userpage.py"))   # profile-title
        native = text("lib/kaskad/gw/inbounds/native.py")
        ids = re.findall(r'"PayloadIdentifier": ("[^"]+")', native)
        self.assertEqual(len(ids), 3, ids)
        old = _git("show", REV25 + ":lib/kaskad/gw/inbounds/native.py")
        if old is not None:
            self.assertEqual(re.findall(r'"PayloadIdentifier": ("[^"]+")', old), ids)
        for lang in ("ru", "en"):
            it = self.item(lang, "Новое имя — goKaskad K-3:", "The new name is goKaskad K-3:")
            for w in ("«Kaskad»", "«Kaskad PRO»", "«goKaskad PRO»", "«Kaskad IKEv2»", ".conf", "IKEv2"):
                self.assertIn(w, it, (lang, w))
        # the VPN list of an iPhone or a Mac shows UserDefinedName = ikev2.NAME, kept too (REV-26-release 3)
        from kaskad.gw.inbounds import ikev2
        self.assertEqual(ikev2.NAME, "Kaskad IKEv2")
        self.assertIn('"UserDefinedName": name,', native)
        self.assertIn("iPhone и Mac («Kaskad IKEv2»)", self.item("ru", "Новое имя — goKaskad K-3:", ""))
        self.assertIn("on an iPhone and a Mac («Kaskad IKEv2»)", self.item("en", "", "The new name is goKaskad K-3:"))
        # REV-26-last: an old version keeps the old name in the backups and the migration (migrate.cli.edition_label),
        # a backup names its version «версия {v}» (the panel bk.version, the wizard imp.bakVersion, the SSH BAK_FROM)
        from kaskad import i18n
        from kaskad.migrate import cli as mcli
        for lang, ver in (("ru", "версия"), ("en", "version")):
            it = self.item(lang, "Новое имя — goKaskad K-3:", "The new name is goKaskad K-3:")
            with i18n.use_lang(lang):
                old, new = mcli.edition_label("k3", "3.2.13"), mcli.edition_label("k3", "3.3.7.26")
            self.assertEqual(old, "Kaskad 3.2.13")
            self.assertEqual(new, NAME + " v3.3.7.26")
            self.assertIn("«%s», " % old, it, lang)
            self.assertIn("«%s 3.2.13»" % NAME, it, lang)                      # said as what it is not
            v = "«%s»" % r15._js(lang)["bk.version"].replace("{v}", "3.3.2")
            self.assertEqual(v, "«%s 3.3.2»" % ver)
            self.assertIn(v, it, lang)
            self.assertEqual(r15._js(lang, "setup/setup-i18n-%s.js")["imp.bakVersion"], r15._js(lang)["bk.version"])
            self.assertIn("(%s %%s)" % ver, r15._sh(lang, "backup", "BAK_FROM"), lang)

    def test_how_the_app_will_see_it(self):
        """«Выдать настройки» › «Подписка»: «Как увидит приложение» shows the lines of every device of the user (A5-1,
        tests.test_33726_sub_all), this device's marked, the count of all lines."""
        self.assertIn("SR.app({ plan, dev: dev.id, closed: isPhone(), all: true })", text("lib/kaskad/panel/static/app.js"))
        for lang in ("ru", "en"):
            it = self.item(lang, "«Как увидит приложение»", "«How the app will see it»")
            sr, w = r15._js(lang, "pages/sub-recipe-i18n-%s.js"), r15._js(lang)
            self.assertTrue(it.startswith("«%s» › «%s», " % (w["pp.issue"], w["qp.sub"].split(" (")[0])), lang)
            for k in ("sr.app", "sr.thisDev"):
                self.assertIn("«%s»" % sr[k], it, (lang, k))
            self.assertIn("«%s»" % sr["sr.appN"].split("|")[0].replace("{n}", "1"), it, lang)

    def test_the_page_of_a_one_time_link(self):
        from kaskad.panel import auth, linkpage
        from kaskad.setup import link
        self.assertTrue(callable(auth.link_alive) and callable(link.check))   # the GET reads, only the POST spends
        self.assertEqual(linkpage.not_found().status, 404)
        self.assertTrue(linkpage.robot(types.SimpleNamespace(headers={"user-agent": "TelegramBot (like TwitterBot)"})))
        for lang in ("ru", "en"):
            cat = r15._cat(lang, "panel")
            it = self.item(lang, "Ссылка входа в панель", "A sign-in link of the panel")
            self.assertIn("«%s»" % cat["panel.linkpage.go"], it, lang)
            self.assertIn("«%s»" % cat["panel.linkpage.noscript"], it, lang)
            self.assertIn("404", it, lang)
            for k in ("panel.linkpage.title", "panel.linkpage.setupTitle"):
                self.assertIn(NAME, cat[k], (lang, k))

    def test_downloads_redirect_to_https_only(self):
        src = text("install.sh")
        for fn in ("_k3_su_fetch", "_k3_su_peek", "k3_branch_version", "kaskad_gh_curl", "egress_ensure_xray_now"):
            body = sh_function(src, fn).replace("\\\n", " ")
            calls = [ln for ln in body.split("\n")
                     if re.search(r"(^|[\s;|&(!])curl\s+-", ln) and not ln.strip().startswith("#")]
            self.assertTrue(calls, fn)
            for c in calls:
                self.assertIn("--proto-redir =https", c, (fn, c.strip()[:80]))
        self.assertIn("open_github", text("lib/kaskad/gw/nodes/pkg.py"))             # the files for exit nodes
        for lang in ("ru", "en"):
            it = self.item(lang, "Обновление из меню 11", "The update from menu 11")
            self.assertIn("https", it, lang)

    def test_the_fence_of_the_gateways_xray(self):
        """U-1: gw_out drops new tcp/udp of xray's user to the devices' networks, the private ranges and the node's own
        addresses (U1-c, no keep) but DNS; private IPv4 servers of xray exits (and ULA ones in gw_out6, U1-b) are kept."""
        v4 = net.xray_fence(990, keep=["10.9.0.5"])
        self.assertEqual(len(v4), 3)
        self.assertTrue(all(r.endswith("th dport != 53 drop") and r.startswith("meta skuid 990 ") for r in v4), v4)
        self.assertIn("ip daddr @gw_nets", v4[0])
        self.assertIn("ip daddr != { 10.9.0.5 }", v4[1])
        self.assertIn("fib daddr type local", v4[2])
        self.assertNotIn("10.9.0.5", v4[2])                                  # an exit on the node itself: no keep
        v6 = net.xray_fence6(990, keep=["fd00::5"])
        self.assertTrue(any("fc00::/7" in r and "fd00::5" in r for r in v6), v6)
        self.assertTrue(any("fib daddr type local" in r and "fd00::5" not in r for r in v6), v6)
        self.assertEqual(net.xray_fence(None), [])                         # no user of xray — no fence
        self.assertIn("169.254.0.0/16", net.PRIVATE)                        # the service addresses of a cloud
        self.assertIn("fc00::/7", net.PRIVATE6)
        for lang in ("ru", "en"):
            it = self.item(lang, "xray шлюза больше не открывает", "The gateway's xray no longer opens")
            unresolved = r15._cat(lang, "gw_net")["gw_net.log.xkeep_unresolved"]
            tail = unresolved.split({"ru": "; ", "en": "; "}[lang])[-1]
            self.assertIn("«… %s»" % tail, it, lang)
            for w in {"ru": ("порт 53", "fc00::/7", "IPv4", "адрес этого же сервера"),
                      "en": ("port 53", "fc00::/7", "IPv4", "the address of this very server")}[lang]:
                self.assertIn(w, it, (lang, w))

    def test_hsts_on_the_domain(self):
        from kaskad.panel import server
        self.assertEqual(server.HSTS_HOST, ("Strict-Transport-Security", "max-age=63072000"))
        self.assertEqual(server.HSTS[1], "max-age=63072000; includeSubDomains")
        self.assertEqual(63072000, 2 * 365 * 86400)                                # «на 2 года»
        self.assertIn('"%s" always;' % server.HSTS[1], text("lib/kaskad/site/nginx.py"))   # «как у сайта»
        for lang in ("ru", "en"):
            it = self.item(lang, "Панель на домене", "The panel on a domain")
            self.assertIn({"ru": "HSTS, на 2 года", "en": "HSTS, for 2 years"}[lang], it, lang)
            self.assertIn("«%s»" % {"ru": "домен", "en": "domain"}[lang], it, lang)

    def test_the_tab_subscription(self):
        """incy first and «рекомендуем», Karing second where it is; one caption above the first other app; a
        subscription with amneziawg:// lines alone — incy alone; the QR captions."""
        cat = install_apps.catalog()
        self.assertEqual(cat["subscription_first"], ["incy", "karing"])
        self.assertEqual(cat["subscription_conf"], ["incy"])
        for p, ids in cat["subscription"].items():
            b = install_apps.sub_block(p)
            if not b["supported"] or "incy" not in ids:
                continue
            got = [a["id"] for a in b["apps"]]
            self.assertEqual(got[0], "incy", p)
            self.assertTrue(b["apps"][0].get("recommended"), p)
            if "karing" in got:
                self.assertEqual(got[1], "karing", p)
            self.assertEqual(b["caption"]["before"], got[1], p)                 # under incy, above the rest
            only = install_apps.sub_block(p, {"confs": True})
            self.assertEqual([a["id"] for a in only["apps"]], ["incy"], p)
        old_ru = _git("show", REV25 + ":lib/kaskad/panel/static/i18n-ru.js") or ""
        old_en = _git("show", REV25 + ":lib/kaskad/panel/static/i18n-en.js") or ""
        for lang, old in (("ru", old_ru), ("en", old_en)):
            w = _words(lang)
            it = self.item(lang, "Вкладка «Подписка»", "The tab «Subscription»")
            self.assertTrue(it.startswith({"ru": "Вкладка «%s»", "en": "The tab «%s»"}[lang] % w["xs.tabSub"]), lang)
            self.assertIn("«%s»" % r15._give(lang)["recommended"], it, lang)
            self.assertIn("«%s»" % r15._cat(lang, "gw_issue")["gw_issue.sub.mayFail"], it, lang)
            self.assertIn("«%s»" % cat["apps"]["incy"]["note"]["ios"][lang], it, lang)
            for k in ("qr.forUrl", "qr.forPage"):
                self.assertIn("«%s»" % w[k], it, (lang, k))
            self.assertNotIn('"issue.qrInfo"', text("lib/kaskad/panel/static/i18n-%s.js" % lang))
            if old:
                was = dict(re.findall(r'(?m)^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', old))
                self.assertIn("(%s «%s»)" % ({"ru": "было", "en": "was"}[lang], was["qr.forUrl"]), it, lang)
                self.assertIn("«%s …»" % was["issue.qrInfo"].split(" {v}")[0], it, lang)

    def test_the_exits_table_the_header_the_phone(self):
        app = text("lib/kaskad/panel/static/app.js")
        self.assertIn("EX_NM_MAX = 20", app)
        for lang in ("ru", "en"):
            w = _words(lang)
            it = self.item(lang, "«Выходы › Все выходы»", "«Exits › All exits»")
            self.assertTrue(it.startswith("«%s › %s»" % (w["nav.exits"], w["ep.lay.allExits"])), lang)
            self.assertIn("«%s»" % w["ex.xt.cRtt"], it, lang)
            it = self.item(lang, "Шапка:", "The header:")
            self.assertIn("800–900", it, lang)
            self.assertIn({"ru": "до трёх строк", "en": "up to three lines"}[lang], it, lang)

    def test_the_users_pages_say_it_as_it_is(self):
        for lang in ("ru", "en"):
            w = _words(lang)
            it = self.item(lang, "«Пользователи и устройства» и «Обзор»", "«Users & devices» and «Overview»")
            self.assertTrue(it.startswith("«%s» %s «%s»" % (w["nav.people"], {"ru": "и", "en": "and"}[lang],
                                                             w["nav.overview"])), lang)
            self.assertIn("«%s»" % w["pp.noExitRu"], it, lang)
            forms = w["ov.noExitN"].split("|")
            self.assertIn("«%s»" % _n(forms[-1]), it, lang)
            self.assertIn("«%s»" % w["ov.noExitWhy"], it, lang)
            self.assertIn("«%sN " % w["ep.nowEmpty"].split("{n}")[0], it, lang)          # «нет выходов — N устройств …»
            since = {"ru": "недоступны с", "en": "down since"}[lang]
            self.assertIn(since + " {t}", w["pp.noExitWhy"], lang)
            self.assertIn("«%s …»" % since, it, lang)
            for k in ("pp.addUser", "pp.addDevice", "route.toExits"):
                self.assertIn("«%s»" % w[k], it, (lang, k))
            it = self.item(lang, "«Скопировать» новой ссылки подписки", "«Copy» of a new subscription link")
            self.assertTrue(it.startswith("«%s»" % w["c.copy"]), lang)
            give = text("lib/kaskad/panel/static/give-i18n-%s.js" % lang)
            for cmd in ("sudo wg-quick up ./{file}", "sudo awg-quick up ./{file}"):
                self.assertIn(cmd, give, (lang, cmd))
            self.assertIn("`sudo wg-quick up ./<%s>`" % {"ru": "файл", "en": "file"}[lang], it, lang)
            self.assertIn("`awg-quick`", it, lang)
            imp = {"ru": "Импорт туннелей из файла", "en": "Import tunnel(s) from file"}[lang]
            self.assertIn("windows: { wireguard: '%s'" % imp, give, lang)
            self.assertIn("«%s»" % imp, it, lang)

    def test_the_strip_of_30_days(self):
        from kaskad import score
        red = score.day_color({"hours": 24, "noexit_min": 5}, "up", [])
        self.assertEqual((red[0], red[2]["code"]), ("red", "no_exit"))
        self.assertNotEqual((score.day_color({"hours": 24, "noexit_min": 4}, "up", [])[2] or {}).get("code"), "no_exit")
        from kaskad.bench import hostscore
        self.assertEqual(hostscore._kind("gw_live.event.node_offline"), "node_offline")   # read under both keys
        for lang in ("ru", "en"):
            it = self.item(lang, "«Обзор», полоса «30 дней»", "«Overview», the strip «30 days»")
            d30 = r15._js(lang, "pages/ovb-i18n-%s.js")["ovb.d30"]
            self.assertTrue(it.startswith("«%s», %s «%s»" % (_words(lang)["nav.overview"],
                                                              {"ru": "полоса", "en": "the strip"}[lang], d30)), lang)
            self.assertIn("«%s»" % _n(r15._cat(lang, "score")["score.day.no_exit"]), it, lang)
            self.assertIn({"ru": "5 минут", "en": "5 minutes"}[lang], it, lang)
            self.assertIn("«%s»" % _words(lang)["ep.main"], it, lang)

    def test_the_journal(self):
        from kaskad.gw import assign, xray
        self.assertIn("group_block", xray.RESTART_WHY)
        self.assertIn("binary", xray.RESTART_WHY)
        self.assertTrue(callable(assign._told_last))
        for lang in ("ru", "en"):
            c = r15._cat(lang, "gw_xray")
            it = self.item(lang, "Журнал:", "The journal:")
            self.assertIn("«%s …»" % c["gw_xray.log.restart"].split("{why}")[0].rstrip(), it, lang)
            self.assertIn("«%s»" % _n(c["gw_xray.log.hot_exits_repl"].lstrip(", ")), it, lang)
            old = c["gw_xray.log.hot_exits"].lstrip(", ").replace("{ao}", "4").replace("{ro}", "4")
            self.assertIn("«%s»" % old, it, lang)                              # what it said before
            feed = r15._cat(lang, "gw_live")["gw_live.event.group_last_step"]
            self.assertIn("«%s»" % feed.split(": ", 1)[1].split(" — ")[0], it, lang)

    def test_the_ip_certificate_retry(self):
        from kaskad.ipcert import ops as ip_ops
        svc, timer = ip_ops.unit_texts()
        self.assertEqual(ip_ops.TIMER, "kaskad-ipcert.timer")
        self.assertIn("OnCalendar=*-*-* 00/12:00:00", timer)
        self.assertIn("RandomizedDelaySec=1h", timer)
        for lang in ("ru", "en"):
            self.assertIn("kaskad-ipcert.timer", r15._cat(lang, "ipcert")["ipcert.log.retry_armed"], lang)
            it = self.item(lang, "Сертификат на IP-адрес сервера", "The certificate of the server's IP address")
            self.assertIn("kaskad-ipcert.timer", it, lang)
            self.assertIn({"ru": "раз в 12 часов", "en": "every 12 hours"}[lang], it, lang)

    def test_the_cli_groups_by_name(self):
        from kaskad.gw import cli_policy
        self.assertTrue(callable(cli_policy.group_ref))
        src = text("lib/kaskad/gw/cli_policy.py")
        for cmd in ("policy", "exit-move", "group-del"):
            self.assertIn('add_parser("%s"' % cmd, src.replace("'", '"'), cmd)
        for lang in ("ru", "en"):
            c = r15._cat(lang, "gw_cli")
            it = self.item(lang, "`kaskadctl gw`:", "`kaskadctl gw`:")
            self.assertIn("«%s»" % _n(c["gw_cli.group.not_found"]), it, lang)
            for cmd in ("`gw policy`", "`gw exit-move`", "`gw group-del`", "`gw exit-add`"):
                self.assertIn(cmd, it, (lang, cmd))

    def test_the_reserved_dns_ports(self):
        ports = gw_ops._gw_dns_ports()
        self.assertEqual(sorted(ports), [5354, 5364, 5374, 5384, 5394, 5395])
        for p in ports:
            self.assertTrue(gw_ops._service_word("wg", p, panel=()), p)
        old = _git("show", REV25 + ":lib/kaskad/gw/ops.py")
        if old is not None:
            self.assertIn('dns.PORT: "gw_ops.port.svc.dnsmasq"', old)
            self.assertNotIn("_gw_dns_ports", old)                            # 5354 alone in 3.3.7.25
        for lang in ("ru", "en"):
            c = r15._cat(lang, "gw_ops")
            it = self.item(lang, "Протоколу больше нельзя", "An inbound can no longer get a port")
            said = c["gw_ops.port.by_service"].replace("{what}", c["gw_ops.port.svc.dnsmasq"])
            self.assertIn("«%s»" % said, it, lang)
            self.assertIn("5364, 5374, 5384, 5394 %s 5395 (5354" % {"ru": "и", "en": "and"}[lang], it, lang)

    # ── «Как откатить» 3.3.7.26 → 3.3.7.25 ─────────────────────────────────────

    def test_rollback(self):
        part = self.readme[self.readme.index("### Как откатить"):]
        part = part[:part.index("\n### ", 1)]
        ru, en = part.split("*In English.*", 1)
        # 3.3.7.27 on top (tests/test_33727_release.py): 3.3.7.27 -> 3.3.7.26 first, then this one
        self.assertLess(ru.index("**Откат с 3.3.7.27 на 3.3.7.26**"), ru.index("**Откат с 3.3.7.26 на 3.3.7.25**"))
        self.assertLess(ru.index("**Откат с 3.3.7.26 на 3.3.7.25**"), ru.index("**Откат с 3.3.7.25 на 3.3.7.24**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.27 to 3.3.7.26**"),
                        en.index("**Rolling back from 3.3.7.26 to 3.3.7.25**"))
        self.assertLess(en.index("**Rolling back from 3.3.7.26 to 3.3.7.25**"),
                        en.index("**Rolling back from 3.3.7.25 to 3.3.7.24**"))
        for lang, raw, a, b, words in (
                ("ru", ru, "**Откат с 3.3.7.26", "**Откат с 3.3.7.25",
                 ("шагов нет: данные и настройки те же", "`kaskadctl gw apply`", "kaskad-ipcert.timer",
                  "3.3.7.25 его знает", "до 2 лет", "«30 дней»", "роботом предпросмотра")),
                ("en", en, "**Rolling back from 3.3.7.26", "**Rolling back from 3.3.7.25",
                 ("no steps: the data and the settings are the same", "`kaskadctl gw apply`", "kaskad-ipcert.timer",
                  "3.3.7.25 knows it", "up to 2 years", "«30 days»", "by a preview robot"))):
            p = _flat(raw[raw.index(a):raw.index(b)])
            self.assertIn("kaskad-pro/%s/install.sh" % REV25, p, lang)
            self.assertIn("--proto-redir =https", p, lang)                                 # review 3.3.7.22 F5
            self.assertIn("3.3.7.26", p.split("```")[0][-80:], lang)                      # menu 11 offers it again
            blocks = re.findall(r"```bash (.*?) ```", p)
            self.assertEqual(len(blocks), 1, lang)                                        # the installation alone
            self.assertIn(REV25, blocks[0], lang)
            for w in words:
                self.assertIn(w, p, (lang, w))
        self.assertIsNone(re.search(r"[А-Яа-яЁё]", en[:en.index("**Rolling back from 3.3.7.25")]))

    # ── what 3.3.7.26 leaves, read by 3.3.7.25 ────────────────────────────────

    def test_the_old_code_keeps_and_runs_the_ip_certificate_timer(self):
        """The timer 3.3.7.26 sets with no certificate yet: the same unit names and texts in 3.3.7.25 (its ensure_units
        never rewrites them), its update (heal_timer) leaves it, and its tick tries the first issue — no cleanup."""
        from kaskad.ipcert import ops as ip_ops
        old = _old(self, "ipcert", "ops")
        self.assertEqual((old.UNIT, old.TIMER), (ip_ops.UNIT, ip_ops.TIMER))
        self.assertEqual(old.unit_texts(), ip_ops.unit_texts())
        store = types.SimpleNamespace(info=lambda: None, meta=lambda: {"last_try": {"ok": False, "reason": "limit"}},
                                      status=lambda ip: {"state": "none", "staging": False},
                                      note_try=lambda *a, **k: None)
        touched = []
        with mock.patch.object(old, "store", store), mock.patch.object(old, "needed", lambda: True), \
                mock.patch.object(old, "timer_state", lambda: "on"), \
                mock.patch.object(old, "ensure_units", lambda *a: touched.append("ensure")), \
                mock.patch.object(old, "remove", lambda *a, **k: touched.append("remove")):
            self.assertFalse(old.heal_timer(object()))                      # the update of 3.3.7.25 leaves it
        self.assertEqual(touched, [])
        calls = []
        with mock.patch.object(old, "store", store), mock.patch.object(old, "needed", lambda: True), \
                mock.patch.object(old, "public_ip", lambda runner: "203.0.113.5"), \
                mock.patch.object(old, "issue", lambda runner, ip=None, **k: calls.append(ip) or {"ok": True}):
            res = old.tick(object())
        self.assertEqual((res.get("action"), calls), ("renewed", ["203.0.113.5"]))

    def test_the_old_apply_redraws_the_fence_away(self):
        """The fence rules of 3.3.7.26 stand in gw_out and gw_out6; the full apply of 3.3.7.25 (the installation runs
        it) flushes both chains and fills them anew — they are gone without a step."""
        old = _git("show", REV25 + ":lib/kaskad/gw/net.py")
        if old is None:
            self.skipTest("no git or no commit %s" % REV25[:8])
        self.assertIn('CHAINS = ("gw_pre", "gw_fwd", "gw_out", "gw_post", "gw_dns")', old)
        self.assertIn('out.append("flush chain %s %s" % (T, chain))', old)
        self.assertIn('"flush chain %s %s" % (TABLE6, CHAIN6_OUT)', old)
        self.assertEqual((net.CHAIN6_OUT, "gw_out" in net.CHAINS), ("gw_out6", True))
        inst = _git("show", REV25 + ":install.sh") or ""
        self.assertIn('k3ctl gw apply >/dev/null 2>&1 || log_action "$(K3_LANG=$(k3_log_lang) t LOG_GW_APPLY_FAIL)"',
                      inst)

    def test_nothing_new_on_disk(self):
        """The new names on disk of 3.3.7.26, read from the diff from 3.3.7.25 while the tree is 3.3.7.26: none — no
        table of metrics.db, file, unit, nft set/chain/map or gw_* name. The keys the state files are read and written
        by (pins.json, the link stores, ipcert's meta) are the keys of 3.3.7.25."""
        if kaskad.__version__ != "3.3.7.26":
            self.skipTest("a later release: its own test reads its diff")
        diff = _git("diff", REV25, "--", "lib/kaskad")
        if diff is None:
            self.skipTest("no git or no commit %s" % REV25[:8])
        new = re.compile(r"CREATE TABLE|ALTER TABLE|\b(add|create) (table|chain|set|map|counter|element)\b"
                         r"|^\s*[A-Z][A-Z0-9_]*\s*=\s*\"(gw_|kaskad-|/run/|/etc/|/var/)"
                         r"|\"[\w./-]+\.(json|db|nft|conf|service|timer|socket|pid)\"|atomic_write\(|write_text\("
                         r"|open\([^)]*['\"]w")
        added = [ln[1:].strip() for ln in diff.splitlines() if ln.startswith("+") and not ln.startswith("+++")]
        removed = set(ln[1:].strip() for ln in diff.splitlines() if ln.startswith("-") and not ln.startswith("---"))

        def is_existing_ru6_plain(ln):
            if "add element" not in ln or ("RU6" not in ln and "SET_RU6" not in ln):
                return False
            return any(cand in removed for cand in (
                ln.replace("{ 2a00:1450::/32 }", "{ 2a00:1450::/32 . 0-255 }"),
                ln.replace("add element %s %s { %s }", "add element %s %s { %s . 0 }"),
            ))

        self.assertEqual([ln for ln in added if new.search(ln) and not is_existing_ru6_plain(ln)], [])
        for f in ("gw/assign.py", "gw/pins.py", "panel/auth.py", "setup/link.py", "ipcert/ops.py", "ipcert/store.py"):
            old = _git("show", REV25 + ":lib/kaskad/" + f) or ""
            d = _git("diff", REV25, "--", "lib/kaskad/" + f) or ""
            plus = "\n".join(ln for ln in d.splitlines() if ln.startswith("+") and not ln.startswith("+++")
                             and not ln[1:].lstrip().startswith("#"))
            keys = set(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", plus)) - set(re.findall(r"[\"']([a-z][a-z0-9_]*)[\"']", old))
            self.assertEqual(keys, set(), f)


if __name__ == "__main__":
    unittest.main()
