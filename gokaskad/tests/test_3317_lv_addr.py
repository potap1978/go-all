"""3.3.7.17 «Несколько IP», Ш7б (SPEC-R4 §4.1, §4.5, §4.6, §5.6, §8.1; доска kaskad-mip r2, решения D-3317-mip-r2):
вид рецепта и уровней — столбец «Адрес» в редакторе рецепта (повтор протокола с другим адресом), «Как увидит
приложение» с адресом строки, раздел «Адрес» у устройства, пользователя и группы, строка адреса в окне «Как
подключить…», причина «адрес в настройках сменился» в «Выдать заново», служебные токены рецепта в режиме стрима.

Без Chrome: части — в node поверх настоящего U из app.js (как tests/test_3316_pull_ab.py), stream.js — в vm. Вид —
пары снимков мока и доски r2 и детектор (stand/logs/R-3317-Sh7b.md)."""

import json
import os
import re
import shutil
import subprocess
import unittest

from tests.test_332f_give import STATIC as STATIC_DIR

HAS_NODE = bool(shutil.which("node"))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

STREAM_JS = r"""
const fs = require("fs"), vm = require("vm");
const box = { console, Promise, setInterval, clearInterval }; box.globalThis = box;
vm.runInNewContext(fs.readFileSync(process.env.STREAM, "utf8"), box, { filename: "stream.js" });
const K = box.KaskadStream;
JSON.parse(process.env.DOCS).forEach((d) => K.harvest(d));
process.stdout.write(JSON.stringify(JSON.parse(process.env.LINES).map((s) => K.scrub(s))));
"""


def scrub(docs, lines):
    env = dict(os.environ, STREAM=os.path.join(STATIC_DIR, "stream.js"), DOCS=json.dumps(docs), LINES=json.dumps(lines))
    r = subprocess.run(["node", "-e", STREAM_JS], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env)
    if r.returncode != 0:
        raise AssertionError(r.stderr.decode("utf-8", "replace")[-600:])
    return json.loads(r.stdout.decode("utf-8"))


@unittest.skipUnless(HAS_NODE, "нет node: режим стрима не проверен")
class StreamTokensTest(unittest.TestCase):
    """SPEC-R4 §5.6 (REV-3317-Sh3 З4, REV-3317-Sh4 З-1): токены строки рецепта под ключом addr — не адреса. Без правки
    «Main» (группа выходов в EN) и «host» прятались в любом тексте панели после чтения sub/plan. Адрес строки плана
    (lines[].addr.ip / .host) и имя адреса для устройств — под маской."""

    def test_recipe_tokens_are_words_addresses_are_masked(self):
        plan = {"lines": [{"device": "d-00000001", "kind": "vless", "name": "goKaskad K-3 · VLESS · Phone",
                           "addr": {"how": "main", "n": 2, "fam": 4, "ip": "192.0.2.20", "host": None, "by": "mix"}},
                          {"device": "d-00000001", "kind": "wg", "name": "goKaskad K-3 · WireGuard · Phone",
                           "addr": {"how": "host", "n": None, "fam": 4, "ip": None, "host": "vpn.example.com", "by": "host"}}],
                "devices": [{"id": "d-00000001", "rows": [{"n": 1, "kind": "vless", "addr": "main"}, {"n": 2, "kind": "wg", "addr": "host"},
                                                          {"n": 3, "kind": "hy2", "addr": "all"}, {"n": 4, "kind": "awg3", "addr": "v6"},
                                                          {"n": 5, "kind": "awg2", "addr": "n:12"}]}]}
        tpl = {"sections": {"sub": {"v": 1, "rows": [{"kind": "vless", "addr": "main"}, {"kind": "wg", "addr": "host"}]}}}
        got = scrub([plan, tpl], ["Group “Main” · the host answers", "Main", "192.0.2.20 · vpn.example.com", "row n:12"])
        self.assertEqual(got[0], "Group “Main” · the host answers")
        self.assertEqual(got[1], "Main")
        self.assertNotIn("192.0.2.20", got[2])
        self.assertNotIn("vpn.example.com", got[2])
        self.assertEqual(got[3], "row n:12")

    def test_the_guard_takes_no_recipe_token(self):
        """Страж показа tools/k3_stream_check.mjs (fromBodies): «n:12» строки рецепта — не адрес (иначе в набор «утечек»
        попало бы «n»)."""
        src = open(os.path.join(ROOT, "tools", "k3_stream_check.mjs"), encoding="utf-8").read()
        a, b = src.index("const PRIV = "), src.index("const S = new Set(LIT);")
        bodies = [{"devices": [{"rows": [{"addr": "main"}, {"addr": "host"}, {"addr": "n:12"}, {"addr": "n:3"}]}]},
                  {"devices": [{"addr": "203.0.113.7"}]}]
        p = subprocess.run(["node", "-e", src[a:b] + "\nconsole.log(JSON.stringify(fromBodies(%s, 'here.example.org')));"
                            % json.dumps([json.dumps(x) for x in bodies])], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace")[-400:])
        self.assertEqual(sorted(json.loads(p.stdout.decode("utf-8"))), ["203.0.113.7", "here.example.org"])


def _cat(lang, name):
    with open(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", lang, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def _js_dict(name):
    """Словарь панели из файла i18n (одна строка — один ключ)."""
    out = {}
    with open(os.path.join(STATIC_DIR, name), encoding="utf-8") as f:
        for line in f:
            m = re.match(r'^\s*"([^"]+)": (".*"),?\s*$', line)
            if m:
                out[m.group(1)] = json.loads(m.group(2))
    return out


# слова выдачи, которых нет в панели (ZADANIE-mip-r2 п. 3): EN панели — hand out / handed out / hand-out
EN_BAD = re.compile(r"take and give|take only|all as a list|give out|How to give|not given|as given|is given|are given|"
                    r"isn’t given|server gives|can’t be given|can be given|a given one|are given|the given address|"
                    r"The give changes|the giving|Giving:|do not take|don’t take|given out|giving out|giving it", re.I)
# слова роли и выдачи адреса, которые ни в одном серверном каталоге не значат другого (REV-3317-Sh7b З-1): «given out»
# у ключей и ссылок («the links given out») — выдача ключа, не роль адреса, — его ловит только EN_BAD в файлах адресов
ROLE_BAD = re.compile(r"take and give|take only|all as a list|The give changes|the giving|Giving:|How to give|"
                      r"giv(?:e|en|ing) out (?:the |an? )?(?:IPv[46] )?(?:address|IPv[46])", re.I)
ADDR_CATS = ("gw_mip", "gw_mip_spread", "gw_addr", "gw_addresses")


class TextsTest(unittest.TestCase):
    """Тексты шага: решение 8 (EN сервера — словами панели), adr.lead / adr.resetH (Ш7а, «Что осталось»), подпись
    переключателя «Путь сломан» — он глушит и пуш «закреплённый адрес не выдаётся» (R-3317-Sh2, отступление 5)."""

    def test_server_english_says_the_panel_words(self):
        keys = []
        for name, pick in (("gw_give", lambda k: True), ("gw_cli", lambda k: k.startswith(("gw_cli.addr.", "gw_cli.help.addresses_")) or k == "gw_cli.help.cfg_sub_rows"),
                           ("gw_sub", lambda k: k.startswith(("gw_sub.addr.", "gw_sub.why."))), ("gw_cfg", lambda k: k.startswith("gw_cfg.addr.")),
                           ("bot", lambda k: k.startswith("bot.mon.addr_"))):
            for k, v in _cat("en", name).items():
                if pick(k):
                    keys.append(k)
                    self.assertNotRegex(v, EN_BAD, k)
        self.assertGreater(len(keys), 60)
        # REV-3317-Sh7b З-1: файлы адресов — целиком (gw_mip писал «can’t be given out», «isn’t given out now»)
        for name in ADDR_CATS:
            for k, v in _cat("en", name).items():
                self.assertNotRegex(v, EN_BAD, k)
        # все серверные каталоги EN — без слов роли выдачи, которых нет в панели
        cats = sorted(f[:-5] for f in os.listdir(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", "en")) if f.endswith(".json"))
        self.assertGreater(len(cats), 80)
        for name in cats:
            for k, v in _cat("en", name).items():
                if isinstance(v, str):
                    self.assertNotRegex(v, ROLE_BAD, k)
        en = _cat("en", "gw_give")
        self.assertEqual((en["gw_give.log.role.give"], en["gw_give.log.role.reserve"], en["gw_give.log.role.off"]),
                         ("accept and hand out", "accept only", "don’t accept"))
        self.assertEqual([en["gw_give.mode." + m] for m in ("one", "mix", "all")], ["one address", "mix by users", "all listed"])
        adr = _js_dict("pages/addresses-i18n-en.js")
        self.assertEqual([adr["adr.inS." + r] for r in ("accept_give", "reserve", "off")], [en["gw_give.log.role." + r] for r in ("give", "reserve", "off")])
        with open(os.path.join(ROOT, "lib", "kaskad", "mcp", "actions.json"), encoding="utf-8") as f:
            act = json.load(f)
        self.assertEqual(act["param_types"]["addr_role"]["description"]["en"], "give — accept and hand out, reserve — accept only, off — don’t accept")

    def test_lead_reset_and_the_switch(self):
        for lang, ip6, pin in (("ru", "адрес IPv6", "закреплён"), ("en", "IPv6 address", "pinned")):
            core = _js_dict("i18n-%s.js" % lang)
            self.assertNotIn(ip6, core["adr.lead"], lang)                          # the subscription has many addresses now
            self.assertIn(pin, core["nt.k.cfg_broken"].split(" — ", 1)[1], lang)    # in the ⓘ, the name stays short
            self.assertLessEqual(len(core["nt.k.cfg_broken"].split(" — ", 1)[0]), 16, lang)
        ru = _js_dict("pages/addresses-i18n-ru.js")["adr.resetH"]
        self.assertTrue(ru.startswith("снимает «для выхода», «напрямую» и строку IPv6;"))   # README 3.3.7.15 quotes it
        self.assertIn("закрепления", ru)
        self.assertIn("pinned", _js_dict("pages/addresses-i18n-en.js")["adr.resetH"])


# ── мок (dev-mock-cfg.js, сцена adr=give): раздел addr, строки плана с адресом, addr выдачи, пометка host ─────────────
MOCK_JS = r"""
globalThis.window = globalThis;
globalThis.location = new URL("http://127.0.0.1/index.html?mock=1&lat=0" + process.env.QS);
require(process.argv[2]);
if (process.argv[4]) require(process.argv[4]);            // dev-mock-en.js: ответы — объекты без clone()
require(process.argv[3]);
const f = async (m, p, b) => { const r = await window.KASKAD_MOCK.fetch(p, { method: m, headers: { "X-Kaskad-Admin": "1", "Content-Type": "application/json" }, body: b ? JSON.stringify(b) : undefined }); return [r.status, await r.json()]; };
(async () => {
  const out = {};
  out.papa = (await f("GET", "/api/gw/cfg/user/u-5e6f7a8b"))[1].addr;
  out.phone = (await f("GET", "/api/gw/cfg/device/d-7ae67ae0"))[1].addr;
  out.plan = (await f("GET", "/api/gw/users/u-1a2b3c4d/sub/plan"))[1];
  const v = out.phone.ver;
  out.v6user = await f("PUT", "/api/gw/cfg/user/u-1a2b3c4d", { section: "addr", value: { pin: "n:4" }, ver: (await f("GET", "/api/gw/cfg/user/u-1a2b3c4d"))[1].addr.ver });
  out.none = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0", { section: "addr", value: { pin: "n:5" }, ver: v });
  out.bad = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0", { section: "addr", value: { pin: "192.0.2.20" }, ver: v });
  out.dry = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0?dry=1", { section: "addr", value: { pin: "n:4" } });
  out.noYes = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0", { section: "addr", value: { pin: "n:4" }, ver: v });
  out.yes = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0", { section: "addr", value: { pin: "n:4" }, ver: v, yes: true });
  out.after = (await f("GET", "/api/gw/cfg/device/d-7ae67ae0"))[1].addr;
  out.back = await f("PUT", "/api/gw/cfg/device/d-7ae67ae0", { section: "addr", value: { pin: null }, ver: out.after.ver });
  out.issue = (await f("POST", "/api/gw/devices/d-7ae67ae0/issue", { inbound: "awg3" }))[1].addr;
  out.re = (await f("GET", "/api/gw/reissue"))[1].reissue;
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e && e.stack || e); process.exit(1); });
"""


def mock_run(qs, en=False):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        script = os.path.join(d, "mock_addr.js")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(MOCK_JS)
        r = subprocess.run(["node", script, os.path.join(STATIC_DIR, "dev-mock.js"), os.path.join(STATIC_DIR, "dev-mock-cfg.js")]
                           + ([os.path.join(STATIC_DIR, "dev-mock-en.js")] if en else []),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=dict(os.environ, QS=qs))
    if r.returncode != 0:
        raise AssertionError(r.stderr.decode("utf-8", "replace")[-800:])
    return json.loads(r.stdout.decode("utf-8"))


@unittest.skipUnless(HAS_NODE, "нет node: мок не проверен")
class MockAddrTest(unittest.TestCase):
    """Мок ветки отвечает по договору (CONTRACT-3317-give §5, SPEC-R4 §4.1–§4.6): без него пары снимков Р1, Р2, К1, К2
    не снять — у мока 3.3.7.16 не было ни раздела addr, ни адресов строк."""

    @classmethod
    def setUpClass(cls):
        cls.g = mock_run("&adr=give")
        cls.one = mock_run("")

    def test_the_card_of_a_level(self):
        papa, phone = self.g["papa"], self.g["phone"]
        self.assertEqual((papa["pin"]["value"], papa["pin"]["src"]), (None, "default"))
        self.assertEqual(papa["pin"]["broken"], {"why": "pin_off", "level": "user", "id": "u-5e6f7a8b", "n": 5})
        self.assertEqual(phone["now"], {"n": 2, "fam": 4, "by": "mix"})
        self.assertEqual(phone["v6"]["value"], "on")
        self.assertTrue(phone["ver"])
        self.assertEqual(self.one["phone"]["now"]["by"], "host")          # без сцены — один адрес для клиентов

    def test_the_rows_and_lines_of_the_plan(self):
        dev = [x for x in self.g["plan"]["devices"] if x["id"] == "d-7ae67ae0"][0]
        rows = [(r["n"], r["kind"], r["addr"], r["ok"], r["why"], r["same"]) for r in dev["rows"]]
        self.assertEqual(rows, [(1, "vless", "main", True, None, None), (2, "vless", "n:2", False, "same_line", 1),
                                (3, "awg3", "main", True, None, None), (4, "hy2", "all", True, None, None)])
        self.assertEqual(dev["rows"][1]["text"], "совпадает со строкой 1")
        lines = [(x["kind"], x["addr"]["how"], x["addr"]["ip"]) for x in self.g["plan"]["lines"] if x["device"] == "d-7ae67ae0"]
        self.assertEqual(lines, [("vless", "main", "192.0.2.20"), ("awg3", "main", "192.0.2.20"), ("hy2", "all", "192.0.2.10"),
                                 ("hy2", "all", "192.0.2.20"), ("hy2", "all", "192.0.2.30"), ("hy2", "all", "2001:db8:10::5"),
                                 ("vless", "twin", "2001:db8:10::5"), ("awg3", "twin", "2001:db8:10::5")])

    def test_the_writes(self):
        g = self.g
        self.assertEqual((g["v6user"][0], g["v6user"][1]["data"]["reason"]), (400, "pin6_level"))
        self.assertEqual((g["none"][0], g["none"][1]["data"]["reason"]), (400, "pin_none"))
        self.assertEqual((g["bad"][0], g["bad"][1]["data"]["field"]), (400, "pin"))
        self.assertEqual(g["dry"][0], 200)
        self.assertTrue(g["dry"][1]["confirm"])
        self.assertEqual([x["after"] for x in g["dry"][1]["changes"]["addr"]], [{"n": 4, "fam": 6}])
        self.assertEqual((g["noYes"][0], g["noYes"][1]["data"]["need"]), (409, "confirm"))
        self.assertEqual(g["yes"][0], 200)
        self.assertEqual((g["after"]["pin"]["value"], g["after"]["now"]), ("n:4", {"n": 4, "fam": 6, "by": "pin"}))
        self.assertEqual(g["back"][0], 200)

    def test_the_issue_and_the_reissue_mark(self):
        self.assertEqual(self.g["issue"], {"n": 2, "fam": 4, "by": "mix"})
        soft = [x for x in self.g["re"]["awg3"]["soft"] if x["id"] == "d-7ae67ae0"]
        self.assertEqual([x["what"] for x in soft], [["host"]])
        self.assertFalse(any(x.get("what") == ["host"] for k in self.one["re"].values() for x in k.get("soft", [])))

    def test_the_english_demo(self):
        """EN мока (dev-mock-en.js) отдаёт ответы объектом без clone(): без правки окно «Как подключить» на EN падало
        «Не удалось получить настройки» (снимок p-k2)."""
        en = mock_run("&adr=give&lang=en", en=True)
        self.assertEqual(en["issue"], {"n": 2, "fam": 4, "by": "mix"})
        self.assertEqual([x["what"] for x in en["re"]["awg3"]["soft"] if x["id"] == "d-7ae67ae0"], [["host"]])


# ── части в node (как tests/test_3316_pull_ab.py): редактор и «Как увидит приложение» (pages/sub-recipe.js), раздел
# «Адрес» уровней, причина «адрес в настройках сменился» и строка адреса окна «Как подключить» (app.js) ─────────────
GIVE = {"give": {"items": [{"n": 1, "fam": 4, "ip": "192.0.2.10"}, {"n": 2, "fam": 4, "ip": "192.0.2.20"}, {"n": 3, "fam": 4, "ip": "192.0.2.30", "acts": False},
                           {"n": 4, "fam": 6, "ip": "2001:db8:10::5"}]},
        "nums": {"items": [{"ip": "192.0.2.10", "n": 1}, {"ip": "192.0.2.20", "n": 2}, {"ip": "192.0.2.30", "n": 3}, {"ip": "2001:db8:10::5", "n": 4}, {"ip": "192.0.2.40", "n": 5}]}}


def _sr(script):
    from tests.test_3316_pull_ab import run, sr_scope
    return run(sr_scope(), "API.addresses = api(\"addresses\", [\"get\"]);\nANSWERS[\"addresses.get\"] = %s;\n(async () => {\n%s\n})();" % (json.dumps(GIVE), script))


@unittest.skipUnless(HAS_NODE, "нет node: части не проверены")
class RecipeAddrTest(unittest.TestCase):
    """Р1 доски r2 (SPEC-R4 §4.1, §4.5): столбец «Адрес» — выбор из «как выдача», «адрес для клиентов», выдаваемых номеров,
    «все», «IPv6»; протокол повторяется с другим адресом, пара «протокол × адрес» — одна; get() отдаёт адрес строки."""

    def test_the_address_column(self):
        out = _sr(r"""
const ed = PART.editor({ recipe: { rows: [{ kind: "vless" }, { kind: "vless", addr: "n:2" }, { kind: "vless", addr: "n:2" }, { kind: "awg3", addr: "n:9" }] } });
await settle();
const root = ed.el, o = {};
const sels = () => root.querySelectorAll("select.lv-rcp__as");
o.vals = sels().map((s) => s.value);
o.opts = sels()[0].querySelectorAll("option").map((x) => x.textContent);
o.gone = sels()[2].querySelectorAll("option").map((x) => x.textContent);
o.head = root.querySelector(".lv-rcp__h").hidden;
o.aria = root.querySelectorAll(".lv-rcp__x").map((b) => b.getAttribute("aria-label"));
btn(root, "Протокол").click();
o.menu = MENUS[0].items.map((x) => [x.label, !!x.dis]).slice(0, 1);
MENUS[0].items[0].on();
o.added = sels().map((s) => s.value);
const s3 = sels()[2];
s3.value = "all";
s3.dispatch("change");
o.get = ed.get().rows;
o.changes = ed.changes();
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["vals"], ["main", "n:2", "n:9"])                       # повтор пары — нет (как subrecipe.read)
        self.assertEqual(out["opts"], ["Как выдача пользователя", "Адрес для клиентов", "Домен", "IP-адрес", "Адрес 1", "Адрес 2", "Адрес 4 · IPv6", "Все адреса", "IPv6"])
        self.assertIn("адрес «n:9» — нет", out["gone"])                            # значение строки остаётся в выборе
        self.assertFalse(out["head"])
        self.assertEqual(out["aria"][:2], ["Убрать строку «VLESS»", "Убрать строку «VLESS · адрес 2»"])
        self.assertEqual(out["menu"], [["VLESS", False]])
        self.assertEqual(out["added"], ["main", "n:2", "n:9", "host"])              # первый свободный адрес протокола
        self.assertEqual(out["get"], [{"kind": "vless", "addr": "main"}, {"kind": "vless", "addr": "n:2"}, {"kind": "awg3", "addr": "all"},
                                      {"kind": "vless", "addr": "host"}])
        self.assertEqual(out["changes"], 1)                                          # строки рецепта сменились (название — нет)

    def test_the_app_view_says_the_address_of_each_line(self):
        plan = mock_run("&adr=give")["plan"]
        out = _sr("const PLAN = %s;\n" % json.dumps(plan, ensure_ascii=False) + r"""
const a = PART.app({ plan: PLAN, dev: "d-7ae67ae0" });
const rows = a.el.querySelectorAll(".lv-app__l").map((l) => [l.querySelector(".lv-app__n").textContent, (l.querySelector(".lv-app__a") || { textContent: "" }).textContent,
  (l.querySelector(".lv-app__why") || { textContent: "" }).textContent, l.className.indexOf("is-skip") >= 0]);
console.log(JSON.stringify({ rows }));
""")
        P, D = "goKaskad K-3 · ", " · Телефон Мамы"
        self.assertEqual(out["rows"], [
            [P + "VLESS" + D, "192.0.2.20", "", False],
            ["VLESS · адрес 2", "", "совпадает со строкой 1", True],
            [P + "AmneziaWG 3.1" + D, "192.0.2.20", "", False],
            [P + "Hysteria2" + D, "192.0.2.10", "", False],
            [P + "Hysteria2" + D + " · адрес 2", "192.0.2.20", "", False],
            [P + "Hysteria2" + D + " · адрес 3", "192.0.2.30", "", False],
            [P + "Hysteria2" + D + " · адрес 4", "[2001:db8:10::5]", "", False],
            [P + "VLESS" + D + " · IPv6", "[2001:db8:10::5]", "двойник строки 1", False],
            [P + "AmneziaWG 3.1" + D + " · IPv6", "[2001:db8:10::5]", "двойник строки 2", False]])

    def test_a_note_without_its_line_and_an_old_server(self):
        plan = {"user": {"id": "u-1", "name": "Мама"}, "title": "", "recipe": None,
                "lines": [{"device": "d-00000001", "kind": "vless", "name": "VLESS · Телефон", "addr": {"how": "n", "n": 1, "fam": 4, "ip": "192.0.2.10", "by": "mix", "why": "addr_off"}},
                          {"device": "d-00000001", "kind": "wg", "name": "WireGuard · Телефон", "ipv6": False},
                          {"device": "d-00000001", "kind": "wg", "name": "WireGuard · Телефон · IPv6", "ipv6": True}],
                "devices": [{"id": "d-00000001", "name": "Телефон", "src": "own", "from": [{"level": "user"}], "fallback": False, "skipped": [],
                             "rows": [{"n": 1, "kind": "vless", "addr": "n:7", "ok": True, "why": None, "same": None, "text": "",
                                       "notes": [{"why": "addr_off", "n": 7, "text": "адрес 7 не выдаётся — строка на адресе по выдаче"},
                                                 {"why": "no_v6", "n": None, "text": "IPv6 не выдаётся — строки IPv6 нет"}]},
                                      {"kind": "wg", "ok": True, "why": None, "text": ""}]}]}
        out = _sr("const PLAN = %s;\n" % json.dumps(plan, ensure_ascii=False) + r"""
const a = PART.app({ plan: PLAN, dev: "d-00000001" });
console.log(JSON.stringify(a.el.querySelectorAll(".lv-app__l").map((l) => [l.querySelector(".lv-app__n").textContent, (l.querySelector(".lv-app__why") || { textContent: "" }).textContent])));
""")
        self.assertEqual(out, [["VLESS · Телефон", "адрес 7 не выдаётся — строка на адресе по выдаче"], ["VLESS · IPv6", "IPv6 не выдаётся — строки IPv6 нет"],
                               ["WireGuard · Телефон", ""], ["WireGuard · Телефон · IPv6", "двойник строки 2"]])   # сервер старше: без addr

    def _repeat(self, note=None):
        """Окно рецепта «Мамы» (сцена adr=give): огоньки строк рецепта, «Как увидит приложение» и число предупреждений.
        ``note`` — заметка сервера строке same_line (запасной путь на основной адрес совпал со строкой 1)."""
        g = mock_run("&adr=give")
        for d in g["plan"]["devices"]:
            for r in d["rows"]:
                if note and r.get("why") == "same_line":
                    r["notes"] = [note]
        cfg = {"level": "user", "id": "u-1a2b3c4d", "sub": {"value": {"v": 1, "title": "Семья", "rows": [{"kind": "vless", "addr": "main"}, {"kind": "vless", "addr": "n:2"},
               {"kind": "awg3", "addr": "main"}, {"kind": "hy2", "addr": "all"}]}, "src": "own", "tpl": None, "from": [{"level": "user", "id": "u-1a2b3c4d", "name": "Мама"}],
               "ver": "v1", "skipped": [], "title": {"value": "Семья", "src": "own", "from": [{"level": "user", "id": "u-1a2b3c4d", "name": "Мама"}], "tpl": None}}}
        return _sr("ANSWERS['sub.plan'] = %s;\nANSWERS['cfg.get'] = %s;\n" % (json.dumps(g["plan"], ensure_ascii=False), json.dumps(cfg, ensure_ascii=False)) + r"""
R.people.data.users.push({ id: "u-1a2b3c4d", name: "Мама", devices: [{ id: "d-7ae67ae0", name: "Телефон Мамы" }] });
R.people.data.devices.push({ id: "d-7ae67ae0", user: "u-1a2b3c4d", name: "Телефон Мамы", platform: "ios", access: ["vless", "awg3", "hy2"] });
R.inbounds.data.find((x) => x.kind === "hy2").enabled = true;
window.KaskadIcons = { svg: (n, px) => el("svg", { "data-px": String(px) }) };    // размер значка — как его просили
PART.openUser("u-1a2b3c4d", {});
await settle();
const d = DLG[0];
const px = (bs) => bs.map((b) => [b.className.indexOf("ga-btn--sm") >= 0 ? "sm" : "md", b.querySelector("svg").getAttribute("data-px")]);
const kids = (sel) => d.box.querySelectorAll(sel).reduce((m, r) => m.concat(r.children.filter((b) => b.tagName === "BUTTON" && b.className.indexOf("ga-btn--xs") >= 0)), []);
console.log(JSON.stringify({ btns: px(kids(".lv-rcp__r")), add: px(d.box.querySelector(".lv-rcp__add").querySelectorAll("button")), warn: texts(d.box, ".gx-al--warning"), dots: d.box.querySelectorAll(".lv-rcp__r").map((r) => r.querySelector(".gx-dot")).map((i) => [i.className, i.getAttribute("title")]),
  app: d.box.querySelectorAll(".lv-app__l").map((l) => [l.querySelector(".gx-dot").className, l.querySelector(".lv-app__n").textContent, (l.querySelector(".lv-app__why") || { textContent: "" }).textContent]) }));
""")

    def test_a_repeat_is_not_a_loss(self):
        """Р1 доски r2: строка «VLESS · адрес 2», совпавшая со строкой 1 (same_line), — огонёк зелёный (причина —
        подсказкой), в счёт «… приложение не получит» не входит: без правки над рецептом стояло «1 строку рецепта
        приложение не получит», огонёк серый."""
        out = self._repeat()
        self.assertEqual(out["warn"], [])
        self.assertEqual(out["dots"][1], ["gx-dot gx-dot--on", "совпадает со строкой 1"])
        self.assertEqual([x[0] for x in out["dots"]], ["gx-dot gx-dot--on"] * 4)

    def test_the_icons_of_the_buttons(self):
        """REV-3317-Sh7b З-2 (решение координатора): кнопки-значки строки рецепта (↑, ↓, ×) — значок 16, «+ Протокол» —
        обычная кнопка (40) со значком 16, как на доске r2; без правки — 14 и малая кнопка 32."""
        out = self._repeat()
        self.assertEqual(len(out["btns"]), 12)
        self.assertEqual({tuple(x) for x in out["btns"]}, {("sm", "16")})        # 28×32 — размер ga-btn--xs (levels.css)
        self.assertEqual(out["add"], [["md", "16"]])

    def test_a_repeat_on_an_address_not_handed_out_is_a_loss(self):
        """REV-3317-Sh7b С-1: повтор строки, потому что её адрес не выдаётся (заметка addr_off — запасной путь на
        основной адрес совпал со строкой 1), — не зелёный: огонёк и текст по заметке, как в «Как увидит приложение»
        того же окна, и в счёте «… приложение не получит». Без правки: огонёк зелёный, предупреждений 0."""
        why = "адрес 2 не выдаётся — строка на адресе по выдаче"
        out = self._repeat({"why": "addr_off", "n": 2, "text": why})
        self.assertEqual(out["dots"][1], ["gx-dot lv-dot--warn", why])
        self.assertEqual([x[0] for x in out["dots"]], ["gx-dot gx-dot--on", "gx-dot lv-dot--warn", "gx-dot gx-dot--on", "gx-dot gx-dot--on"])
        self.assertIn(["gx-dot lv-dot--warn", "VLESS · адрес 2", why], out["app"])   # «Как увидит приложение» — тот же ответ
        self.assertEqual(len(out["warn"]), 1)
        self.assertIn("1 строку", out["warn"][0])
        # заметка без «внимания» (нет IPv6 у двойника — серым) — не потеря: в счёт не входит
        out = self._repeat({"why": "no_v6", "n": None, "text": "у сервера нет IPv6"})
        self.assertEqual(out["warn"], [])
        self.assertEqual(out["dots"][1], ["gx-dot lv-dot--mute", "у сервера нет IPv6"])

LV_CONST = ("LVA", "lvaFam", "lvaN", "lvaWord", "lvaTok", "lvaSrc", "lvAt", "c0", "LV_SRC_ICON", "lvFields", "ISS_CERT")
LV_FN = ("lvaLoad", "lvaNowWhat", "lvaOwn", "lvaOffText", "lvaAsk", "lvaWrite", "lvAddrPick", "lvAddrSec", "lvFld", "psWhy", "issueAddr")


def _lv(script, lang="ru"):
    from tests.test_3316_pull_ab import run, scope
    return run(scope(lang, LV_CONST, LV_FN), r"""
const P0 = Object.getPrototypeOf(el("div"));
if (!P0.insertBefore) P0.insertBefore = function (n, ref) { if (n.parentNode) n.parentNode.removeChild(n); const i = this.childNodes.indexOf(ref); n.parentNode = this; this.childNodes.splice(i < 0 ? this.childNodes.length : i, 0, n); return n; };
API.addresses = api("addresses", ["get"]);
ANSWERS["addresses.get"] = %s;
R.ugroups = { loaded: true, data: { items: [{ id: "ug-1a2b3c", name: "Семья" }] } };
R.reissue = { loaded: true, data: { devs: {} } };
// заглушки app.js вне частей — на globalThis: функции частей стоят выше скрипта и его const не видят
const ERR = [];
Object.assign(globalThis, { cfgFromText: (f) => "откуда:" + f.src, findUser: (id) => (id === "u-5e6f7a8b" ? { id, name: "Папа" } : null),
  showError: (e) => ERR.push(e.message), lvStale: () => false,
  act: async (fn, o) => { try { return await fn(); } catch (e) { if (o && o.onError && o.onError(e)) return null; ERR.push(e.message); return null; } } });
(async () => {
%s
})();""" % (json.dumps(GIVE), script))


@unittest.skipUnless(HAS_NODE, "нет node: части не проверены")
class LevelAddrTest(unittest.TestCase):
    """Р2, К1 доски r2 (SPEC-R4 §4.4, §4.6; CONTRACT-3317-give §5): раздел «Адрес» уровня — свёрнут строкой «как выше ·
    сейчас: …», pin_off — красной строкой; выбор «Закрепить адрес» (IPv6 — только у устройства) пишет PUT cfg addr
    прогоном, окно — по confirm сервера, запись — с yes; К2 — строка адреса и «выдать заново» в окне «Как подключить»."""

    @classmethod
    def setUpClass(cls):
        g = mock_run("&adr=give")
        cls.phone, cls.papa = g["phone"], g["papa"]

    def test_the_device_section(self):
        out = _lv("const A = %s;\n" % json.dumps(self.phone) + r"""
const L = { cfg: { addr: A }, reloads: 0, reload() { L.reloads += 1; }, bump() {} };
const sec = lvAddrSec("device", { id: "d-7ae67ae0", name: "Телефон Мамы" }, L);
await settle();
const o = {};
o.head = sec.querySelector(".lv-arow__t").textContent;
o.closed = sec.querySelectorAll('[data-lv-fld="pin"]').map((r) => r.hidden);
sec.querySelector(".lv-atog").click();
o.open = [L.addrOpen, sec.querySelector('[data-lv-fld="pin"]').hidden, sec.querySelector(".lv-atog").getAttribute("aria-expanded")];
const rows = lvAddrPick("device", { id: "d-7ae67ae0", name: "Телефон Мамы" }, L);
o.opts = rows[0].querySelector("select").querySelectorAll("option").map((x) => x.textContent);
o.src = rows[0].querySelector(".lv-src__t").textContent;
o.v6 = rows[1].querySelector(".lv-src__t").textContent;
ANSWERS["cfg.put"] = (level, id, b, dry) => (dry ? { ok: true, dry: true, confirm: ["Устройство без IPv6 не подключится"], changes: { addr: [], reissue: [] } } : { ok: true });
const sel = rows[0].querySelector("select");
sel.value = "n:4";
sel.dispatch("change");
await settle();
o.dlg = [DLG.length, DLG[0].o.title, DLG[0].body.textContent];
btn(DLG[0].foot, "Закрепить").click();
await settle();
o.puts = CALLS.filter((c) => c.name === "cfg.put").map((c) => [c.args[0], c.args[2], !!c.args[3]]);
o.reloads = L.reloads;
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["head"], "Адрескак выше· сейчас: адрес 2 · по миксу")
        self.assertEqual(out["closed"], [True])
        self.assertEqual(out["open"], [True, False, "true"])
        self.assertEqual(out["opts"], ["как выше", "адрес для клиентов", "адрес 1", "адрес 2", "адрес 4 · IPv6"])   # 3 не выдаётся
        self.assertEqual(out["src"], "сейчас: адрес 2 · по миксу")
        self.assertEqual(out["v6"], "откуда:default · сейчас: да · у всех")
        self.assertEqual(out["dlg"], [1, "Закрепить IPv6 за «Телефон Мамы»?", "Устройство без IPv6 не подключится."])
        self.assertEqual(out["puts"], [["device", {"section": "addr", "value": {"pin": "n:4"}, "ver": self.phone["ver"]}, True],
                                       ["device", {"section": "addr", "value": {"pin": "n:4"}, "ver": self.phone["ver"], "yes": True}, False]])
        self.assertGreaterEqual(out["reloads"], 1)

    def test_the_user_whose_pin_is_not_handed_out(self):
        out = _lv("const A = %s;\n" % json.dumps(self.papa) + r"""
const L = { cfg: { addr: A }, reload() {}, bump() {} };
const sec = lvAddrSec("user", { id: "u-5e6f7a8b", name: "Папа" }, L);
await settle();
const rows = lvAddrPick("user", { id: "u-5e6f7a8b", name: "Папа" }, L);
const sel = rows[0].querySelector("select");
console.log(JSON.stringify({ off: sec.querySelector(".lv-src--bad").textContent, head: sec.querySelector(".lv-arow__t").textContent,
  val: sel.value, opts: sel.querySelectorAll("option").map((x) => x.textContent), bad: rows[0].className,
  red: rows[0].querySelectorAll(".lv-src--bad").map((x) => x.textContent), hint: sec.querySelector(".gx-hint").textContent }));
""")
        self.assertEqual(out["off"], "закреплённый адрес 5 не выдаётся")
        self.assertEqual(out["head"], "Адресадрес 5· сейчас: как выдача сервера")
        self.assertEqual(out["val"], "n:5")
        self.assertEqual(out["opts"], ["как выше", "адрес для клиентов", "адрес 1", "адрес 2", "адрес 5 — не выдаётся"])   # IPv6 — у устройства
        self.assertIn("is-bad", out["bad"])
        self.assertEqual(out["red"], ["закреплённый адрес 5 не выдаётся — по общему правилу"])
        self.assertEqual(out["hint"], "IPv6 закрепляется только у устройства.")

    def test_an_old_server_has_no_section(self):
        out = _lv(r"""console.log(JSON.stringify([lvAddrSec("device", { id: "d-1" }, { cfg: { path: {}, sub: {} } }), lvAddrPick("user", { id: "u-1" }, { cfg: {} }).length]));""")
        self.assertEqual(out, [None, 0])

    def test_the_icons_of_the_buttons(self):
        """REV-3317-Sh7b З-2: стрелка «Адреса» (lv-atog) — значок 16, как на доске r2; без правки — 14."""
        out = _lv("const A = %s;\n" % json.dumps(self.phone) + r"""
window.KaskadIcons = { svg: (n, px) => el("svg", { "data-px": String(px) }) };
const sec = lvAddrSec("device", { id: "d-7ae67ae0", name: "Телефон Мамы" }, { cfg: { addr: A }, reload() {}, bump() {} });
console.log(JSON.stringify(sec.querySelectorAll(".lv-atog").map((x) => x.querySelector("svg").getAttribute("data-px"))));
""")
        self.assertEqual(out, ["16"])

    def test_the_reissue_reason_and_the_issue_row(self):
        out = _lv(r"""
const o = {};
o.why = [psWhy([["host"]]), psWhy([["port"], ["host"]]), psWhy([["mtu"]])];
lvaLoad(); await settle();
const root = el("div", {}, el("div", { class: "gs-sel" }), el("div", { class: "gs-key" }));
R.reissue.data.devs["d-1"] = [{ kind: "awg3", hard: false, what: ["host"] }];
issueAddr({ el: root }, { kind: "awg3", addr: { n: 2, fam: 4, by: "mix" } }, { id: "d-1" });
issueAddr({ el: root }, { kind: "awg3", addr: { n: 2, fam: 4, by: "mix" } }, { id: "d-1" });
o.row = root.querySelectorAll(".lv-gaddr").map((x) => x.textContent);
o.re = root.querySelectorAll(".lv-re2").map((x) => x.textContent);
o.order = root.childNodes.map((x) => x.className);
issueAddr({ el: root }, { kind: "ikev2", addr: { n: 1, fam: 4, by: "host" } }, { id: "d-1" });
o.cert = root.querySelectorAll(".lv-gaddr").map((x) => x.textContent);
o.re2 = root.querySelectorAll(".lv-re2").length;
// REV-3317-Sh7b С-2: у домена адрес для клиентов без номера (give.py _host) — строка есть, на сервере несколько адресов
issueAddr({ el: root }, { kind: "awg3", addr: { n: null, fam: 4, by: "host" } }, { id: "d-1" });
o.dom = root.querySelectorAll(".lv-gaddr").map((x) => [x.textContent, x.querySelectorAll("code").length]);
issueAddr({ el: root }, { kind: "ikev2", addr: { n: null, fam: 4, by: "host" } }, { id: "d-1" });
o.domCert = root.querySelectorAll(".lv-gaddr").map((x) => x.textContent);
issueAddr({ el: root }, { kind: "awg3", addr: { n: null, fam: 4, by: "mix" } }, { id: "d-1" });   // микс выдал домен
o.domMix = root.querySelectorAll(".lv-gaddr").map((x) => x.textContent);
// один IPv4 на сервере (адрес для клиентов; IPv6 рядом не в счёт) — строки нет, с номером или без
LVA.list = null; ANSWERS["addresses.get"] = { give: { items: [{ n: 1, fam: 4, ip: "192.0.2.10", client: true }, { n: 2, fam: 6, ip: "2001:db8:10::5" }, { n: 3, fam: 4, ip: "192.0.2.30", acts: false }] } };
lvaLoad(); await settle();
o.one = [{ n: null, fam: 4, by: "host" }, { n: 1, fam: 4, by: "mix" }, { n: null, fam: 4, by: "host", k: "ikev2" }].map((a) => {
  issueAddr({ el: root }, { kind: a.k || "awg3", addr: a }, { id: "d-1" }); return root.querySelectorAll(".lv-gaddr").length; });
issueAddr({ el: root }, { kind: "awg3", addr: { n: 2, fam: 6, by: "pin" } }, { id: "d-1" });      // закреплённый IPv6 — строка есть
o.pin6 = root.querySelectorAll(".lv-gaddr").map((x) => x.textContent);
LVA.list = null;                                                                    // адреса не прочитаны — строки нет
issueAddr({ el: root }, { kind: "awg3", addr: { n: 2, fam: 4, by: "mix" } }, { id: "d-1" });
o.unread = root.querySelectorAll(".lv-gaddr").length;
console.log(JSON.stringify(o));
""")
        self.assertEqual(out["why"], ["адрес в настройках сменился", "сменился порт, адрес в настройках сменился", "сменился MTU"])
        self.assertEqual(out["row"], ["Адресв настройках: адрес 2 · по миксу192.0.2.20"])
        self.assertEqual(out["re"], ["выдать зановоадрес в настройках сменился — выдайте заново"])
        self.assertEqual(out["order"], ["gs-sel", "lv-re2", "gs-key"])
        self.assertEqual(out["cert"], ["Адресв настройках: адрес для клиентов — IKEv2 выдаётся на адрес для клиентов"])
        self.assertEqual(out["re2"], 0)
        self.assertEqual(out["dom"], [["Адресв настройках: адрес для клиентов", 0]])
        self.assertEqual(out["domCert"], ["Адресв настройках: адрес для клиентов — IKEv2 выдаётся на адрес для клиентов"])
        self.assertEqual(out["domMix"], ["Адресв настройках: адрес для клиентов"])
        self.assertEqual(out["one"], [0, 0, 0])
        self.assertEqual(out["pin6"], ["Адресв настройках: адрес 2 · IPv6 · закреплён[2001:db8:10::5]"])
        self.assertEqual(out["unread"], 0)



class ViewRulesTest(unittest.TestCase):
    """Правила вида шага (бриф Ш7б; D-3317-mip-r2 решения 2, 3): шкала значков 14 / 16 / 20 / 24 (замок — 14 везде,
    плитка уровня — 14 у обеих, вкладки окна выдачи — 20), колонка действий строки уровня — с одного x (36 / 56 px),
    имена — только textContent (в новых функциях нет innerHTML)."""

    def setUp(self):
        from tests import jsparts
        self.jsparts = jsparts
        with open(os.path.join(STATIC_DIR, "app.js"), encoding="utf-8") as f:
            self.app = f.read()

    def test_the_icon_scale(self):
        sizes = set(re.findall(r'icon\("lock", (\d+)\)', self.app))
        for name in ("pages/addresses.js", "pages/sub-recipe.js", "pages/ugroups.js"):
            with open(os.path.join(STATIC_DIR, name), encoding="utf-8") as f:
                sizes |= set(re.findall(r'icon\("lock", (\d+)\)', f.read()))
        self.assertEqual(sizes, {"14"})
        # вкладки окна «Как подключить…» — 16 по шкале r3 (решение координатора 03.11; доска r2 Р5 предлагала 20)
        self.assertIn('class: "kk-ktab__ic" }, icon(ic, 16))', self.app)
        self.assertIn('el("span", { class: "lv-v__i" }, icon(ico, 14))', self.app)
        # REV-3317-Sh7b З-3: малая плитка пути (лист устройства, карточка группы) — тоже 14, как на доске r2
        self.assertIn('el("span", { class: "lv-v__i" }, icon(ic, 14))', self.jsparts.function(self.app, "cfgVal"))
        self.assertFalse(re.search(r'lv-v__i" \}, icon\([^)]*\b12\b', self.app))
        # З-2: «⋯» строки уровня — значок 16 (U.btn o.isz)
        self.assertRegex(self.jsparts.function(self.app, "lvPathMenu"), r'icon: "ellipsis", isz: 16,')
        for n in ("lvAddrSec", "lvAddrPick", "issueAddr", "lvaAsk"):
            body = self.jsparts.function(self.app, n)
            self.assertFalse(set(re.findall(r'icon\([^,()]+, (\d+)\)', body)) - {"14", "16", "20", "24"}, n)
            self.assertNotIn("innerHTML", body, n)

    def test_the_column_of_the_actions(self):
        with open(os.path.join(STATIC_DIR, "levels.css"), encoding="utf-8") as f:
            css = f.read()
        self.assertRegex(css, r"\.lv-fld__a \{ box-sizing: border-box; min-width: 36px; \}")
        self.assertRegex(css, r'\[data-device="phone"\] \.lv-fld__a \{ min-width: 56px; \}')
        self.assertIn(".lv-fld[hidden]", css)                     # .lv-fld — display: contents: hidden иначе не прячет


if __name__ == "__main__":
    unittest.main()
