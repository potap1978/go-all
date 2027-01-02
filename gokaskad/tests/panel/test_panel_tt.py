"""3.3.7.17 TrustTunnel, шаг В4б — панель по доске Claude Design «Kaskad TrustTunnel и IPv6 r2» (SPEC-TT §6, §10;
решения координатора stand/logs/D-3317-tt-r1.md, -r2.md).

- часть ``pages/tt.js`` в node поверх настоящих ``el``/``U``/``t`` ядра: поля раскрытой строки, предупреждения,
  выбор окна «Настройки» и его запись (только изменённые поля), имена устройств — только текстом;
- хуки ядра ``app.js`` (стык С-8): ресурс ``R.tt`` — GET /api/gw/tt, h3/on443 в ``psBody``, значки строки — 14;
- окно выдачи ``give.js`` для TrustTunnel: QR основной ссылки — её пары (у телефона QR раньше ссылки), сокращённая
  ссылка в QR и слишком длинная (без QR), компьютер и телевизор — без QR, вторая ссылка HTTP/3 блоком, шаги
  консольной программы командами, ``.toml`` карточкой, шага 3 нет;
- тексты — копии каталога сервера (``tt-i18n``, ``give-i18n``) равны ему; RU и EN — одинаковые ключи;
- сервер: ``tt.show`` отдаёт ``host443`` (имя узла для «На 443»), порядок шагов консольной программы, на который
  опирается ``give.js``.
"""

import json
import os
import re
import shutil
import unittest

from tests import jsparts
from tests.test_panel_f0 import APP
from tests.test_panel_rf_js import run

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CATALOG = os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog")
HAS_NODE = shutil.which("node") is not None


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def catalog(lang, mod):
    with open(os.path.join(CATALOG, lang, mod + ".json"), encoding="utf-8") as f:
        return json.load(f)


U_CONST = ("known", "isObj", "arr", "txt", "AL_GLYPH", "U", "rfNeedOf", "rfTick", "rsName")
U_FN = ("el", "icon", "append", "findAt", "rfBox", "routeThrough")


def part_scope(lang="ru"):
    """Часть pages/tt.js поверх настоящих t/U ядра; K — только то, что часть берёт (el, t, icon, U, R.gw, fmtInt,
    goNav, part)."""
    dicts = [read("i18n-ru.js"), read("pages/tt-i18n-ru.js")]
    if lang == "en":
        dicts += [read("i18n-en.js"), read("pages/tt-i18n-en.js")]
    parts = [jsparts.const(APP, n) for n in ("missing", "fill", "raw", "t", "pluralIdx", "tn")]
    parts += [jsparts.const(APP, n) for n in U_CONST] + [jsparts.function(APP, n) for n in U_FN]
    return "\n".join(dicts) + r"""
const LANG = %s;
const PART_D = Object.assign({}, (window.KASKAD_I18N_ADD || {}).tt || {}, LANG === "en" ? ((window.KASKAD_I18N_ADD_EN || {}).tt || {}) : {});
let DICT = Object.assign({}, PART_D, window.KASKAD_I18N, LANG === "en" ? window.KASKAD_I18N_EN : {});
const fmtInt = (n) => String(n), DASH = "—";
const isPhone = () => false, SM = () => false, KS = null, mq = () => false, kindOf = () => "", layerStack = [];
const routeText = () => "", routeGroups = () => [], routeGroupLabel = () => "";
""" % json.dumps(lang) + "\n".join(parts) + r"""
FakeNode.prototype.replaceWith = function (...xs) {           // переключатель окна пересобирается на месте (swi)
  const p = this.parentNode; if (!p) return;
  const i = p.childNodes.indexOf(this); p.childNodes.splice(i, 1); this.parentNode = null;
  xs.forEach((x, j) => { if (x.parentNode) x.parentNode.removeChild(x); x.parentNode = p; p.childNodes.splice(i + j, 0, x); });
};
const GO = [], PARTS = {};
window.KaskadPanel = { el, t, tn, icon, U, fmtInt, R: { gw: { data: { host: "203.0.113.5" } } }, goNav: (id, o) => GO.push([id, o]),
  part: (id, def) => { PARTS[id] = def; return true; } };
""" + read("pages/tt.js") + "\nconst P = PARTS.tt;\n"


DOMAIN = {"ok": True, "kind": "tt", "installed": True, "enabled": True, "running": True, "port": 47213, "h3": True,
          "on443": False, "ports_view": [{"proto": "tcp", "port": "47213"}, {"proto": "udp", "port": "47213"}],
          "cert": {"mode": "domain", "pref": "auto", "domain": "example.com", "fp": "", "until": "2027-01-16T10:00:00Z",
                   "days_left": 74, "kept": ""},
          "devices": 3, "udp": "shared", "shared443": False, "host443": "k7m2x9qa.example.com", "warnings": [], "notes": []}
SELF = dict(DOMAIN, cert={"mode": "self", "pref": "auto", "domain": "", "fp": "9c41", "until": "2036-11-01T08:12:00Z",
                          "days_left": 3650, "kept": ""}, udp="closed", host443="")


@unittest.skipUnless(HAS_NODE, "no node")
class PartTest(unittest.TestCase):
    def test_shared443_draws_no_warning(self):
        # REV-3317-TT-V4b №1: ответ сервера при включённом общем 443 (warnings пустые) — ни ⚠ у имени, ни жёлтой заметки
        # в раскрытой строке: панель не выводит предупреждение из поля shared443
        on = dict(DOMAIN, shared443=True, on443=True)
        out = run(part_scope(), r"""
const s = %s;
const info = P.info({ kind: "tt" }, s);
console.log(JSON.stringify({ flags: P.flags(s), warn: info.filter((n) => /gx-pnote--warning/.test(n.className || "")).length,
  text: info.map((n) => n.textContent).join(" ") }));
""" % json.dumps(on))
        self.assertEqual(out["flags"], [])
        self.assertEqual(out["warn"], 0)
        self.assertNotIn("kaskadctl", out["text"])

    def test_rows_domain_and_self(self):
        out = run(part_scope(), r"""
const d = %s, s = %s;
console.log(JSON.stringify({ d: P.rows(d), s: P.rows(s), flagsD: P.flags(d), flagsS: P.flags(s),
  flagsW: P.flags(Object.assign({}, s, { warnings: ["сертификат домена не принят"] })), none: P.rows({}) }));
""" % (json.dumps(DOMAIN), json.dumps(SELF)))
        d = {r["k"]: r for r in out["d"]}
        self.assertEqual(list(d), ["Порт", "HTTP/3", "Сертификат", "На 443", "UDP"])   # набор одинаков — колонки не прыгают
        self.assertEqual(d["Порт"]["v"], "47213/tcp · 47213/udp")
        self.assertTrue(d["Порт"]["mono"])
        self.assertEqual(d["HTTP/3"]["v"], "включён")
        self.assertEqual(d["Сертификат"]["v"], "домен example.com · Let’s Encrypt до 16.01.2027")
        self.assertEqual((d["На 443"]["v"], d["На 443"]["link"]), ("выключен — нужен", "«Общий порт 443»"))
        self.assertIn("общим путём", d["UDP"]["v"])
        s = {r["k"]: r for r in out["s"]}
        self.assertEqual(s["Сертификат"]["v"], "самоподписанный до 01.11.2036")
        self.assertTrue(s["UDP"]["warn"])
        self.assertEqual(s["UDP"]["tip"], catalog("ru", "gw_in_tt")["gw_in_tt.udp_mixed"])
        # «UDP закрыт» — полем со значком, отдельной строкой-предупреждением не повторяется (доска t1-self)
        self.assertEqual(out["flagsS"], [])
        self.assertEqual(out["flagsD"], [])
        self.assertEqual(out["flagsW"], ["сертификат домена не принят"])
        self.assertEqual(len(out["none"]), 5)

    def test_on443_shared_and_on(self):
        out = run(part_scope(), r"""
const a = P.rows(Object.assign({}, %s, { shared443: true })), b = P.rows(Object.assign({}, %s, { shared443: true, on443: true }));
console.log(JSON.stringify({ a: a[3], b: b[3] }));
""" % (json.dumps(DOMAIN), json.dumps(DOMAIN)))
        self.assertEqual(out["a"]["v"], "выключен")
        self.assertNotIn("link", out["a"])
        self.assertEqual(out["b"]["v"], "включён")

    def test_select_and_body_only_changes(self):
        out = run(part_scope(), r"""
const st = P.sel(%s);
const same = P.body(st);
st.h3.sel = false;
const h3 = P.body(st);
st.h3.sel = true; st.on443.sel = true;
console.log(JSON.stringify({ st0: P.sel(%s), same, h3, on: P.body(st) }));
""" % (json.dumps(DOMAIN), json.dumps(DOMAIN)))
        self.assertEqual(out["st0"], {"h3": {"cur": True, "sel": True}, "on443": {"cur": False, "sel": False}})
        self.assertEqual(out["same"], {})
        self.assertEqual(out["h3"], {"h3": False})
        self.assertEqual(out["on"], {"on443": True})

    def test_settings_blocks_switches_and_text_only_names(self):
        out = run(part_scope(), r"""
const st = {}; let n = 0;
const bl = P.psBlocks(%s, st, () => { n += 1; });
const sws = bl.map((b) => b.querySelectorAll(".gx-sw")).reduce((a, x) => a.concat(x), []);
const h3sw = sws[0], sw443 = sws[1];
h3sw.click();
const afterH3 = { body: P.body(st.tt), n, ln: bl[0].querySelectorAll(".kk-tt-ln.is-off").length, now: bl[0].querySelector(".gx-pblk__now").textContent };
const dis = sw443.disabled || sw443.querySelector("[disabled]") !== null || /is-dis|disabled/.test(sw443.className);
const go = bl[2].querySelectorAll("button").filter((b) => /Домен и сайт/.test(b.textContent))[0];
go.click();
const lead = P.lead([{ name: "<b>Злой</b>", on: true }, { name: "Телевизор", on: false }]);
const self = P.psBlocks(%s, {}, () => {});
console.log(JSON.stringify({ blocks: bl.length, afterH3, dis, go: GO, lb: lead[0].querySelectorAll("b").length, lt: lead[0].textContent,
  dots: lead[0].querySelectorAll(".kk-tt-dot.is-on").length, selfCert: self[1].textContent, selfNow: self[1].querySelector(".gx-pblk__now").textContent,
  mini: bl[2].querySelector(".kk-tt-mini").textContent, icons: bl.map((b) => b.querySelectorAll("svg").map((s) => s.getAttribute("width"))) }));
""" % (json.dumps(DOMAIN), json.dumps(SELF)))
        self.assertEqual(out["blocks"], 3)
        self.assertEqual(out["afterH3"]["body"], {"h3": False})
        self.assertEqual(out["afterH3"]["n"], 1)
        self.assertEqual(out["afterH3"]["ln"], 1)                       # вторая ссылка UDP погасла
        self.assertEqual(out["afterH3"]["now"], "включён")              # шапка — текущее состояние (решение r1 п. 7)
        self.assertTrue(out["dis"], "без «Общего порта 443» переключатель «На 443» недоступен")
        self.assertEqual(out["go"], [["settings", {"tab": "site", "focus": "settings.site"}]])
        self.assertEqual(out["lb"], 0)
        self.assertIn("<b>Злой</b>", out["lt"])
        self.assertEqual(out["dots"], 1)
        self.assertIn("203.0.113.5", out["selfCert"])
        # шапка блока — коротко, дата — один раз, в плитке (детектор DUP на t2-self, REV-3317-TT-V4b №5)
        self.assertEqual(out["selfNow"], "самоподписанный")
        self.assertEqual(out["selfCert"].count("самоподписанный до 01.11.2036"), 1)
        self.assertIn("k7m2x9qa.example.com", out["mini"])
        for ws in out["icons"]:
            for w in ws:
                self.assertIn(w, (None, "14", "16", "20", "24"))

    def test_english(self):
        out = run(part_scope("en"), r"""
console.log(JSON.stringify(P.rows(%s).map((r) => [r.k, r.v, r.link || ""])));
""" % json.dumps(DOMAIN))
        self.assertEqual(out[0][0], "Port")
        self.assertEqual(out[3][2], "“Shared port 443”")
        self.assertFalse([r for r in out if re.search("[А-Яа-яЁё]", r[0] + r[1] + r[2])], out)


class TextsTest(unittest.TestCase):
    """Тексты части и окна выдачи: RU и EN — одни ключи; копии слов сервера — равны каталогу (сервер меняет текст —
    тест падает, копия не расходится молча)."""

    def part_keys(self, name):
        src = read(name)
        return dict((k, v.replace('\\"', '"')) for k, v in re.findall(r'^\s*"(tt\.[\w]+)":\s*"((?:\\.|[^"\\])*)",?\s*$', src, re.M))

    def test_tt_part_keys_parity_and_copies(self):
        ru, en = self.part_keys("pages/tt-i18n-ru.js"), self.part_keys("pages/tt-i18n-en.js")
        self.assertTrue(ru)
        self.assertEqual(sorted(ru), sorted(en))
        for k, ck in (("tt.udpOnT", "udp_on"), ("tt.udpMixedT", "udp_mixed"), ("tt.ping", "ping"), ("tt.self", "self_note")):
            for lang, d in (("ru", ru), ("en", en)):
                self.assertEqual(d[k], catalog(lang, "gw_in_tt")["gw_in_tt." + ck], (lang, k))

    def give_keys(self, name):
        src = read(name)
        return dict((k, v.replace("\\'", "'").replace("\\\\", "\\"))
                    for k, v in re.findall(r"^  (copyLink|tt\w+): '((?:\\.|[^'\\])*)',\s*$", src, re.M))

    def test_give_keys_parity_and_copies(self):
        ru, en = self.give_keys("give-i18n-ru.js"), self.give_keys("give-i18n-en.js")
        self.assertEqual(sorted(ru), sorted(en))
        self.assertEqual(sorted(ru), sorted(["copyLink", "ttH3", "ttQrBtn", "ttNoSub", "ttPrivate", "ttH3Note", "ttH3Qr", "ttQrCut",
                                             "ttQrLong", "ttTvPaste", "ttFromTv"]))
        copies = {"ttNoSub": "not_in_sub", "ttPrivate": "link_private", "ttH3Note": "h3_note", "ttH3Qr": "rec.qr_h3", "ttQrCut": "qr_cut",
                  "ttQrLong": "qr_long", "ttTvPaste": "offer.tv", "ttFromTv": "from.freetunnel_tv"}
        for k, ck in copies.items():
            for lang, d in (("ru", ru), ("en", en)):
                self.assertEqual(d[k], catalog(lang, "gw_in_tt")["gw_in_tt." + ck], (lang, k))

    def test_core_titles(self):
        for name in ("i18n-ru.js", "i18n-en.js"):
            src = read(name)
            for k in ("ibt.tt", "ibs.tt", "ibd.tt"):
                self.assertIn('"%s":' % k, src, (name, k))


class HooksTest(unittest.TestCase):
    """Хуки ядра (стык С-8) и правки основы доски: ресурс R.tt, поля окна «Настройки», значки строк — 14."""

    def test_app_hooks(self):
        self.assertIn('show: () => request("GET", "/api/gw/tt"),', APP)
        self.assertIn('defRes("tt", API.tt.show, normTt, { optional: true });', APP)
        self.assertRegex(APP, r'PART_NAMES = \[[^\]]*"tt"')
        self.assertIn('if (r.kind === "tt") status.append(...ttInfo(r));', APP)
        body = jsparts.function(APP, "psBody")
        self.assertIn("st.tt", body)
        self.assertIn("h3", body)
        self.assertIn("on443", body)
        # ресурс «Пользователей» для имён плашек — тихо и один раз, только когда строка TrustTunnel есть
        self.assertIn('if (!ttPeopleAsked && !R.people.run) { ttPeopleAsked = true; loadQuiet("people")', APP)
        # сорвалась загрузка «Пользователей» — повтор при следующем обновлении, без круга запросов (REV-3317-TT-V4b, придирка)
        self.assertIn('.then(() => { if (R.people.loaded) scheduleRefresh(); else ttPeopleAsked = false; });', APP)

    def test_icons_scale(self):
        ux = read("ux.js")
        self.assertIn("tt: 'route'", ux)
        give = read("give.js")
        self.assertIn("ic('file-text', 16)", give)
        self.assertIn("ic('arrow-right-from-square', 20)", give)
        user = read("user.js")
        self.assertIn("I.svg(name, size || 16)", user)
        # the joint: the scale of 3.3.7.16 r3 (REV-3316-pull-r3, released) kept at the merge — the lock 14, the row 20
        self.assertIn("icon('lock', 14)", user)
        self.assertIn("icon(th === 'light' ? 'sun' : 'moon', 20)", user)
        self.assertIn(".up-theme > svg.up-theme__ic { width: 20px; height: 20px; fill: currentColor; stroke: none; }", read("user.css"))
        # «Можно установить»: значок строки в плитке 36 — 20 по шкале 3.3.7.16 r3 (у V4b №4 было 16; при слиянии взята
        # выпущенная шкала)
        self.assertIn('el("span", { class: "kk-irow__ic" }, icon(IB_ICON[r.kind] || "plug-connection", 20))', read("app.js"))

    def test_no_markup_strings(self):
        for name in ("pages/tt.js",):
            src = read(name)
            self.assertNotIn("innerHTML", src)
            self.assertNotIn("`", src)
            self.assertNotIn("style=", src)


def tt_issuance(p, lang="ru", h3=True, qr="ok"):
    """Записи tt.issue (порядок pair(): телефон — [QR, ссылка], прочие — [ссылка, QR]; между парами — .toml консоли)
    и ответ окна выдачи как у ops.issue (каталог и шаги — настоящие)."""
    from kaskad import i18n
    from kaskad.gw import install_apps, issue_os
    phone = p in ("ios", "android")
    link, link3 = "tt://?" + "A" * 196, "tt://?" + "B" * 200

    def pair(url):
        ln = {"format": "link", "title": "link", "body": url, "filename": "", "notes": ["n"]}
        if qr == "long":
            return [ln]
        q = {"format": "qr", "title": "qr", "body": [url[:120] if qr == "cut" else url], "filename": "", "notes": ["q"]}
        return [q, ln] if phone else [ln, q]
    items = pair(link)
    if p in ("windows", "macos", "linux"):
        items.append({"format": "conf", "title": "toml", "body": "[endpoint]\n", "filename": "trusttunnel-noutbuk.toml", "notes": ["t"]})
    if h3:
        items += pair(link3)
    with i18n.use_lang(lang):
        return {"kind": "tt", "os": p, "items": items, "available": ["tt"], "howto": issue_os.howto(p, "tt", where="panel"),
                "install": install_apps.block("tt", p), "support": install_apps.support("tt", p, [], where="panel"), "alternatives": []}


@unittest.skipUnless(HAS_NODE, "no node")
class GiveModelTest(unittest.TestCase):
    def model(self, r, **o):
        from tests.test_332f_give import prelude, run_node
        o.setdefault("lang", "ru")
        return run_node(prelude(o["lang"]) + "console.log(JSON.stringify(G.model(%s, %s)));" % (json.dumps(r), json.dumps(o)))

    def test_phone_qr_of_the_main_pair(self):
        vm = self.model(tt_issuance("ios"))
        self.assertEqual(vm["key"]["copy"], "tt://?" + "A" * 196)
        self.assertEqual(vm["key"]["qr"]["body"], ["tt://?" + "A" * 196])
        self.assertIsNone(vm["key"]["file"])
        self.assertEqual(vm["tt"]["h3"]["link"], "tt://?" + "B" * 200)
        self.assertTrue(vm["tt"]["h3"]["qr"])
        self.assertFalse(vm["tt"]["cut"] or vm["tt"]["long"])
        self.assertIsNone(vm["path"])                                   # шага 3 нет
        self.assertEqual(vm["pathText"], "")

    def test_long_main_link_does_not_take_the_second_qr(self):
        # у телефона без QR первой ссылки общий bundles() взял бы QR второй — ключу показан чужой код
        r = tt_issuance("android", qr="long")
        r["items"] = r["items"][:1] + [{"format": "qr", "title": "qr", "body": ["tt://?" + "B" * 200], "filename": "", "notes": []},
                                       {"format": "link", "title": "link", "body": "tt://?" + "B" * 200, "filename": "", "notes": []}]
        vm = self.model(r)
        self.assertIsNone(vm["key"]["qr"])
        self.assertTrue(vm["tt"]["long"])
        self.assertTrue(vm["tt"]["h3"]["qr"])

    def test_cut_qr_note(self):
        vm = self.model(tt_issuance("android", qr="cut"))
        self.assertTrue(vm["tt"]["cut"])
        self.assertTrue(vm["tt"]["h3"]["cut"])

    def test_computer_cli_steps_and_toml(self):
        vm = self.model(tt_issuance("windows"))
        self.assertEqual(vm["app"]["id"], "trusttunnel-cli")
        self.assertIsNone(vm["key"]["qr"])                              # у компьютера QR нет (доска t3-win)
        self.assertFalse(vm["tt"]["long"])
        steps = vm["tt"]["steps"]
        self.assertEqual(len(steps), 3)                                 # «скопируйте ссылку» — кнопкой, не строкой
        self.assertEqual(steps[0]["cmd"], "")
        self.assertIn("github.com/TrustTunnel", steps[0]["text"])
        self.assertTrue(steps[1]["cmd"].startswith(".\\setup_wizard.exe --mode non-interactive"))
        self.assertTrue(steps[1]["tail"].startswith("(или сохраните файл .toml"))
        self.assertEqual(steps[2]["cmd"], ".\\trusttunnel_client.exe --config trusttunnel_client.toml")
        self.assertEqual(vm["tt"]["file"]["name"], "trusttunnel-noutbuk.toml")
        self.assertIsNone(vm["tt"]["h3"]["qr"])
        free = self.model(tt_issuance("windows"), app="freetunnel")
        self.assertIsNone(free["tt"]["steps"])
        self.assertIsNone(free["tt"]["file"])

    def test_tv_no_qr(self):
        vm = self.model(tt_issuance("androidtv"))
        self.assertIsNone(vm["key"]["qr"])
        self.assertTrue(vm["tt"]["tv"])
        self.assertFalse(vm["tt"]["long"])
        self.assertIsNone(vm["tt"]["steps"])

    def test_other_kinds_untouched(self):
        from tests.test_332f_give import issuance
        vm = self.model(issuance("vless", "ios"))
        self.assertNotIn("tt", vm)


@unittest.skipUnless(HAS_NODE, "no node")
class GiveViewTest(unittest.TestCase):
    def view(self, r, lang="ru", script=""):
        from tests.test_332f_give import prelude, run_node
        return run_node(prelude(lang) + r"""
const g = G.mount({ viewer: "admin", lang: %s, selectors: true, device: { name: "Ноутбук Папы" }, onPlatform: () => {}, onProto: () => {},
  drawQr: () => document.createElement("i"), drawLinkQr: () => document.createElement("b") });
document.body.appendChild(g.el);
g.set(%s);
const root = g.el, out = {};
const txt = (s) => root.querySelectorAll(s).map((n) => n.textContent);
const inside = (n, cls) => { for (let x = n.parentNode; x; x = x.parentNode) if (x.classList && x.classList.contains(cls)) return true; return false; };
out.nosub = root.querySelectorAll(".gs-nosub").filter((n) => inside(n, "gs-sel")).map((n) => n.textContent);
out.keyp = txt(".gs-keyp"); out.h3 = txt(".gs-h3__h");
out.steps = root.all((n) => n.tagName === "LI" && n.parentNode && n.parentNode.classList && n.parentNode.classList.contains("gs-steps")).length;
out.cmds = root.querySelectorAll(".gs-cmd").map((n) => n.textContent); out.step3 = root.querySelectorAll(".gs-step3").length;
out.showText = root.querySelectorAll('[data-gk="showtext"]').length;
out.copy = txt('[data-gk="copykey"]'); out.qrs = root.querySelectorAll(".gs-qr").length;
out.file = root.querySelectorAll(".gs-file__tx").map((n) => n.textContent);
%s
console.log(JSON.stringify(out));
""" % (json.dumps(lang), json.dumps(r), script))

    def test_phone_window(self):
        out = self.view(tt_issuance("ios"), script=r"""
const b = root.querySelector('[data-gk="h3qr"]'); out.h3qrBtn = !!b;
fire(b, "click");                                                  // QR второй ссылки — по нажатию
out.qrsAfter = root.querySelectorAll(".gs-qr").length; out.h3expanded = root.querySelector('[data-gk="h3qr"]').getAttribute("aria-expanded");
""")
        self.assertEqual(out["nosub"], [catalog("ru", "gw_in_tt")["gw_in_tt.not_in_sub"]])
        self.assertEqual(out["keyp"], [catalog("ru", "gw_in_tt")["gw_in_tt.link_private"]])
        self.assertEqual(out["copy"], ["Скопировать ссылку"])
        self.assertEqual(out["showText"], 0)                            # ссылка с паролем текстом не раскрывается
        self.assertEqual(out["step3"], 0)
        self.assertEqual(out["qrs"], 1)                                 # QR второй ссылки — по нажатию
        self.assertTrue(out["h3qrBtn"])
        self.assertEqual((out["qrsAfter"], out["h3expanded"]), (2, "true"))
        self.assertEqual(len(out["h3"]), 1)

    def test_stream_qr_of_each_link_opens_alone(self):
        # REV-3317-TT-V4b №2: в стриме «Показать QR» второй ссылки (HTTP/3) раскрывает только её код, у каждого QR своё
        # «Скрыть QR»; основной QR, показанный первым, не снимает обложку со второго
        out = self.view(tt_issuance("ios"), script=r"""
window.KaskadStream = { on: true, t: (k) => k, track() {}, untrack() {}, link: (a) => a,
  secret: () => ({ el: document.createElement("span"), eye: document.createElement("button") }),
  qrCover: (onShow) => { const c = document.createElement("div"); c.className = "ks-qrc"; const b = document.createElement("button");
    b.setAttribute("data-gk", "sqrshow"); b.addEventListener("click", () => onShow()); c.appendChild(b); return c; } };
const q = (k) => root.querySelector('[data-gk="' + k + '"]');
const st = () => { const qr = root.querySelectorAll(".gs-qr"), cov = root.querySelectorAll(".ks-qrc");
  return { qrH3: qr.filter((n) => inside(n, "gs-h3")).length, qrMain: qr.filter((n) => !inside(n, "gs-h3")).length,
    covH3: cov.filter((n) => inside(n, "gs-h3")).length, covMain: cov.filter((n) => !inside(n, "gs-h3")).length,
    hideH3: !!q("h3qrhide"), hideMain: !!q("sqrhide") }; };
g.set(%s);
fire(q("h3qr"), "click");
out.s0 = st();
fire(q("h3qrshow"), "click");
out.s1 = st();
fire(q("sqrshow"), "click");
out.s2 = st();
fire(q("h3qrhide"), "click");
out.s3 = st();
fire(q("sqrhide"), "click");
fire(q("h3qr"), "click"); fire(q("h3qr"), "click");                 // закрыть и снова открыть QR второй ссылки
fire(q("sqrshow"), "click");
out.s4 = st();
""" % json.dumps(tt_issuance("ios")))
        self.assertEqual(out["s0"], {"qrH3": 0, "qrMain": 0, "covH3": 1, "covMain": 1, "hideH3": False, "hideMain": False})
        self.assertEqual(out["s1"], {"qrH3": 1, "qrMain": 0, "covH3": 0, "covMain": 1, "hideH3": True, "hideMain": False})
        self.assertEqual(out["s2"], {"qrH3": 1, "qrMain": 1, "covH3": 0, "covMain": 0, "hideH3": True, "hideMain": True})
        self.assertEqual(out["s3"], {"qrH3": 0, "qrMain": 1, "covH3": 1, "covMain": 0, "hideH3": False, "hideMain": True})
        self.assertEqual(out["s4"], {"qrH3": 0, "qrMain": 1, "covH3": 1, "covMain": 0, "hideH3": False, "hideMain": True})

    def test_app_notes_are_said_once(self):
        # REV-3317-TT-V4b №3: пометка пары, которую уже говорит карточка выбранного приложения, под «Установите приложение»
        # не повторяется — остаётся в карточке (доска t3, t3-win, p-page); iPhone, Windows, /p/ EN
        for p, lang in (("ios", "ru"), ("windows", "ru"), ("ios", "en")):
            r = tt_issuance(p, lang)
            sup, app = r["support"], r["install"]["apps"][0]
            said = [x for x in (app.get("note"), app.get("unverified")) if x]
            dup = [x for x in (sup.get("note"), sup.get("unverified")) if x and x in said]
            self.assertTrue(dup, "%s %s: в каталоге нет повтора — тест ничего не проверяет" % (p, lang))
            out = self.view(r, lang, script=r"""
out.pair = root.querySelectorAll(".gs-pair__p").map((n) => n.textContent);
out.card = root.querySelectorAll(".gs-app__nt-t").map((n) => n.textContent).join(" · ");
""")
            for x in dup:
                self.assertNotIn(x, out["pair"], (p, lang))
                self.assertIn(x, out["card"], (p, lang))

    def test_windows_window(self):
        out = self.view(tt_issuance("windows"))
        self.assertEqual(out["qrs"], 0)
        self.assertEqual(out["steps"], 3)
        self.assertEqual(len(out["cmds"]), 2)
        self.assertEqual(len(out["file"]), 1)
        self.assertEqual(out["file"][0], "trusttunnel-noutbuk.toml" + "t")       # подпись — заметка записи сервера (toml_note)

    def test_wizard_command_is_copied_with_the_link(self):
        # на экране — заглушка «"<ссылка>"», в буфер — команда с настоящей ссылкой ключа (REV-3317-TT-V4b, придирка t3-win)
        for lang, ph in (("ru", '"<ссылка>"'), ("en", '"<link>"')):
            out = self.view(tt_issuance("windows", lang), lang, script=r"""
fire(root.querySelector('[data-gk="cmd1"]'), "click");                // шаг 2 «В папке архива выполните» (шаг 1 — без команды)
out.put = COPIED[COPIED.length - 1] || "";
out.shown = (root.all((n) => n.tagName === "CODE" && inside(n, "gs-cmd"))[0] || {}).textContent || "";
""")
            self.assertIn(ph, out["shown"])
            self.assertNotIn(ph, out["put"])
            self.assertIn('--deeplink "tt://?' + "A" * 196 + '"', out["put"])
            self.assertEqual(out["put"].replace('"tt://?' + "A" * 196 + '"', ph), out["shown"])

    def test_tv_window_english(self):
        out = self.view(tt_issuance("androidtv", lang="en"), lang="en")
        self.assertEqual(out["keyp"], [catalog("en", "gw_in_tt")["gw_in_tt.offer.tv"], catalog("en", "gw_in_tt")["gw_in_tt.link_private"]])
        self.assertEqual(out["copy"], ["Copy the link"])
        self.assertEqual(out["qrs"], 0)


class ServerTest(unittest.TestCase):
    """На что опирается панель на стороне сервера."""

    def test_cli_steps_order(self):
        # give.js ttModel: шаги консольной программы = howto[0], [2], [3]; [1] — «скопируйте ссылку» (кнопка над шагами)
        from kaskad import i18n
        from kaskad.gw import issue_os
        for p in ("windows", "linux"):
            with i18n.use_lang("ru"):
                how = issue_os.howto(p, "tt", where="panel")
                cat = catalog("ru", "gw_in_tt")
            self.assertEqual(len(how), 4, p)
            self.assertIn("tt://", how[1])
            self.assertEqual(how[2], cat["gw_in_tt.howto.cli_wizard_windows" if p == "windows" else "gw_in_tt.howto.cli_wizard"])
        give = read("give.js")
        self.assertIn("how.length === 4 ? [how[0], how[2], how[3]].map(ttCmd) : null", give)
        self.assertIn("var TT_PHONE = { ios: 1, android: 1 };", give)

    # host443 и «общий 443 — не предупреждение» проверяет сам tt.show: tests/gw/test_tt_surfaces.py (ShowTest)


if __name__ == "__main__":
    unittest.main()
