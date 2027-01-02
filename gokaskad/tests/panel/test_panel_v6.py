"""3.3.7.17 V6T V6 (SPEC-V6T §13, строка V6): вид «IPv6 для устройств» — часть pages/v6.js по доске Claude Design «TrustTunnel
и IPv6» r2 (кадры v1, v2, v2-na, v3) и решениям D-3317-tt-r2 «по r2».

Без Chrome: решения части — в node над ответом GET (part.pure с заглушками el/t/U), тексты — против каталога сервера,
точки подключения в app.js и index.html — по исходнику. Вёрстка на 8 ширинах — tools/k3_layout_check.mjs (виды pset:v6,
pset:v6-na, pset:v6wg), снимки и сверка с доской — stand/logs/R-3317-V6T-V6.md."""

import ipaddress
import json
import os
import re
import shutil
import subprocess
import unittest

from tests.test_332f_give import STATIC, read

HAS_NODE = bool(shutil.which("node"))
V6_JS = os.path.join(STATIC, "pages", "v6.js")
CATALOG = os.path.join(STATIC, "..", "..", "i18n", "catalog")

# заглушки окружения части: el — дерево, t — ключ и параметры JSON, K.part — забирает определение части
HARNESS = r"""
const fs = require("fs");
function mk(tag, a, ...kids) { return { tag, a: a || {}, kids }; }
const t = (k, p) => (p ? k + JSON.stringify(p) : k);
const U = new Proxy({}, { get: () => () => mk("u", {}) });
let part = null;
global.window = { KaskadPanel: { el: mk, t, U, icon: (n, s) => mk("svg", { n, s }), inboundTitle: (k) => "T:" + k, R: {},
  part(n, d) { if (n === "v6") part = d; return true; } } };
global.crypto = require("crypto").webcrypto;
eval(fs.readFileSync(process.env.V6_JS, "utf8"));
const P = part.pure;
const doc = P.norm(JSON.parse(process.env.DOC || "{}"));
const out = (function () { %s })();
Promise.resolve(out).then((v) => process.stdout.write(JSON.stringify(v === undefined ? null : v)));
"""

BOARD_KINDS = {"wg": {"on": False, "net6": ["fd00:db8:77:100::/64"], "net4": ["10.77.1.0/24"], "why": "off"},
               "awg3": {"on": False, "net6": ["fd00:db8:77:400::/64"], "net4": ["10.77.4.0/24"], "why": "off"},
               "openvpn": {"on": False, "net6": ["fd00:db8:77:900::/64", "fd00:db8:77:a00::/64"], "net4": ["10.77.9.0/24", "10.77.10.0/24"], "why": "off"},
               "ocserv": {"on": False, "net6": ["fd00:db8:77:600::/64"], "net4": ["10.77.6.0/24"], "why": "off"},
               "ikev2": {"on": False, "net6": ["fd00:db8:77:800::/64"], "net4": ["10.77.8.0/24"], "why": "off"},
               "l2tp": {"on": False, "net6": [], "net4": ["10.77.5.0/24"], "why": "ppp"},
               "sstp": {"on": False, "net6": [], "net4": ["10.77.5.0/24"], "why": "ppp"}}


def board_doc(**over):
    """Сцена доски r2 (кадр v2): IPv6 выключен, сеть fd00:db8:77::/48, «напрямую» 2001:db8::5, «Хельсинки» с IPv6, «Вена» без."""
    d = {"on": False, "want": False, "prefix": "fd00:db8:77::/48", "off": [], "sticky": [], "avail": {"ok": True},
         "direct": {"ok": True, "addr6": "2001:db8::5"}, "kinds": json.loads(json.dumps(BOARD_KINDS)),
         "exits": [{"id": "hel", "name": "Хельсинки", "v6": True, "addr6": "2001:db8:20::7"}, {"id": "vie", "name": "Вена", "v6": False}],
         "closed": {}, "devices": {"open": 0, "closed": 0}, "ver": "v-1"}
    d.update(over)
    return d


def board_changes(**over):
    """changes прогона «включить» (v6net.changes): OpenVPN — перезапуск, WG/AWG/IKEv2 — live, OpenConnect — reload."""
    c = {"on": [False, True], "prefix": ["fd00:db8:77::/48"] * 2, "restart": ["openvpn"], "reload": ["ocserv"],
         "live": ["awg3", "ikev2", "wg"], "soft": {"wg": 2, "openvpn": 1}, "dns": "start", "xray": "hot", "probe": True,
         "devices": {"open": 5, "closed": 2}, "closed": {}}
    c.update(over)
    return c


@unittest.skipUnless(HAS_NODE, "нужен node")
class PureTest(unittest.TestCase):
    def run_js(self, body, doc=None):
        env = dict(os.environ, V6_JS=V6_JS, DOC=json.dumps(doc if doc is not None else board_doc()))
        r = subprocess.run(["node", "-e", HARNESS % body], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-1500:])
        return json.loads(r.stdout.decode())

    def test_random_network_is_a_canonical_48_inside_fd00_8(self):
        """«Новая случайная»: своя сеть (RFC 4193), та же в прогоне и записи; текст — как его вернёт parse_prefix сервера."""
        fixed = self.run_js("return [[0x12,3,0x45,0,7],[0,0,0,0,0],[0xab,0,0,0x12,0x34],[0xff,0xff,0xff,0xff,0xff]].map((b) => P.randPrefix(b));")
        self.assertEqual(fixed, ["fd12:345:7::/48", "fd00::/48", "fdab:0:1234::/48", "fdff:ffff:ffff::/48"])
        many = self.run_js("return Array.from({ length: 300 }, () => P.randPrefix());")
        self.assertGreater(len(set(many)), 290)
        for p in many:
            n = ipaddress.IPv6Network(p)            # strict: без битов хоста
            self.assertEqual((n.prefixlen, str(n)), (48, p), p)
            self.assertTrue(n.subnet_of(ipaddress.IPv6Network("fd00::/8")), p)

    def test_switch_lock_and_reason(self):
        """Серый выключатель — ядро, система, lo, нет machine-id, шлюз выключен (кадр v2-na); restored и bad — не серый:
        «включите заново» иначе было бы не выполнить (включают только в панели)."""
        r = self.run_js("""const D = (o) => P.norm(Object.assign({}, JSON.parse(process.env.DOC), o));
          return [P.lockOf(D({ avail: { ok: false, why: "kernel_off" } }), false), P.lockOf(D({ avail: { ok: false, why: "sys_off" } }), false),
            P.lockOf(D({ why: "restored", want: true }), false), P.whyOf(D({ why: "restored", want: true }), false),
            P.whyOf(D({ why: "bad" }), false), P.lockOf(doc, true), P.whyOf(doc, false)];""")
        self.assertEqual(r, ["kernel_off", "sys_off", "", "restored", "bad", "gw_off", ""])

    def test_switch_off_always_on_only_when_free(self):
        """Решение координатора 03.11 п. 5: запись включена, а ядро / система / шлюз не дают IPv6 — выключатель стоит
        включённым и доступен (выключить запись можно всегда), серым остаётся только включение. restored — выключен
        (совет «включите заново»). Запись выключения — {on: false}, хотя «работает сейчас» (on) уже false."""
        r = self.run_js("""const D = (o) => P.norm(Object.assign({}, JSON.parse(process.env.DOC), o));
          const kon = D({ want: true, why: "kernel_off", avail: { ok: false, why: "kernel_off" } });
          const koff = D({ avail: { ok: false, why: "kernel_off" } });
          const nomid = D({ want: true, why: "no_mid", avail: { ok: false, why: "no_mid" } });
          const rest = D({ want: true, why: "restored" });
          const gwon = D({ on: true, want: true });
          return [P.baseOn(kon, false), P.baseOn(koff, false), P.baseOn(nomid, false), P.baseOn(rest, false), P.baseOn(doc, false),
            P.baseOn(gwon, true), P.baseOn(D({ want: true }), true),
            P.body(kon, { on: false, pfx: "keep" }, P.baseOn(kon, false)), P.body(kon, { on: true, pfx: "keep" }, P.baseOn(kon, false)),
            P.body(rest, { on: true, pfx: "keep" }, P.baseOn(rest, false))];""")
        self.assertEqual(r[:7], [True, False, True, False, False, True, True])
        self.assertEqual(r[7:], [{"b": {"on": False}, "empty": False}, {"b": None, "empty": False}, {"b": {"on": True}, "empty": False}])

    def test_body_only_what_changed(self):
        r = self.run_js("""return [P.body(doc, { on: false, pfx: "keep" }), P.body(doc, { on: true, pfx: "keep" }),
          P.body(doc, { on: false, pfx: "own", own: "  " }), P.body(doc, { on: true, pfx: "own", own: " fd00:db8:78::/48 " }),
          P.body(doc, { on: false, pfx: "rnd", rnd: "fd12:345:7::/48" }),
          P.body(P.norm(Object.assign(JSON.parse(process.env.DOC), { on: false, want: true, why: "restored" })), { on: true, pfx: "keep" })];""")
        self.assertEqual(r, [{"b": None, "empty": False}, {"b": {"on": True}, "empty": False}, {"b": None, "empty": True},
                             {"b": {"on": True, "prefix": "fd00:db8:78::/48"}, "empty": False},
                             {"b": {"prefix": "fd12:345:7::/48"}, "empty": False}, {"b": {"on": True}, "empty": False}])

    def test_restored_or_bad_and_a_new_network_send_off(self):
        """REV-3317-V6T-V6 С-1: restored / bad — запись включена, выключатель выключен; «Новая случайная» или «Своя…» без
        щелчка — тело с on: false (без него сервер записал бы сеть поверх «включено»; сервер сам тоже не включает —
        tests/gw/test_v6_api.py test_a_write_without_on_never_switches_on). Запись включена и выключатель включён
        (ядро без IPv6) — только prefix; без записи — только prefix."""
        r = self.run_js("""const D = (o) => P.norm(Object.assign({}, JSON.parse(process.env.DOC), o));
          const F = (on, pfx) => ({ on, pfx, rnd: "fd12:345:7::/48", own: "fd00:db8:79::/48" });
          const rest = D({ want: true, why: "restored" }), bad = D({ want: true, why: "bad" });
          const kon = D({ want: true, why: "kernel_off", avail: { ok: false, why: "kernel_off" } });
          return [P.body(rest, F(false, "rnd"), P.baseOn(rest, false)), P.body(bad, F(false, "own"), P.baseOn(bad, false)),
            P.body(rest, F(true, "rnd"), P.baseOn(rest, false)), P.body(kon, F(true, "rnd"), P.baseOn(kon, false)),
            P.body(doc, F(false, "rnd"), P.baseOn(doc, false)), P.body(rest, F(false, "keep"), P.baseOn(rest, false))];""")
        self.assertEqual([x["b"] for x in r], [{"on": False, "prefix": "fd12:345:7::/48"}, {"on": False, "prefix": "fd00:db8:79::/48"},
                                              {"on": True, "prefix": "fd12:345:7::/48"}, {"prefix": "fd12:345:7::/48"},
                                              {"prefix": "fd12:345:7::/48"}, {"on": False}])

    def test_one_state_for_the_row_the_subtitle_and_the_protocol_block(self):
        """REV-3317-V6T-V6 З-1: запись включена, IPv6 не работает — «Включено · не работает: причина» (ядро, machine-id,
        шлюз: выключатель окна включён) или «Не работает: причина» (restored, bad: выключатель выключен); блок «Сеть» окна
        протокола — то же, а не «IPv6 выключен на шлюзе»."""
        r = self.run_js("""const D = (o) => P.norm(Object.assign({}, JSON.parse(process.env.DOC), o));
          const kon = D({ want: true, why: "kernel_off", avail: { ok: false, why: "kernel_off" } }), rest = D({ want: true, why: "restored" });
          const S = [P.stateOf(kon, false), P.stateOf(rest, false), P.stateOf(D({ on: true, want: true }), false), P.stateOf(doc, false),
            P.stateOf(D({ want: true }), true)];
          return [S, S.map(P.stText), P.psRow(kon, "wg"), P.psRow(doc, "wg").mode];""")
        st, text, ps, off = r
        self.assertEqual(st, [{"st": "broken", "why": "kernel_off", "rec": True}, {"st": "broken", "why": "restored", "rec": False},
                              {"st": "on"}, {"st": "off"}, {"st": "broken", "why": "gw_off", "rec": True}])
        self.assertEqual(text, ['v6.broken{"why":"v6.why.kernel_off"}', 'v6.brokenRec{"why":"v6.why.restored"}', "v6.on", "v6.off",
                                'v6.broken{"why":"v6.why.gw_off"}'])
        self.assertEqual((ps["mode"], ps["state"]), ("broken", st[0]))
        self.assertEqual(off, "gwoff")
        self.assertEqual(self.TEXTS["v6.broken"], "Включено · не работает: {why}")

    TEXTS = None

    def test_a_new_network_is_a_change_and_an_empty_own_is_a_hint(self):
        """REV-3317-V6T-V6 З-2: (а) IPv6 выключен, новая сеть — у сервера ни перезапусков, ни live, а изменение есть: строка
        «Сеть IPv6 шлюза: было → станет»; (б) «Своя…» без сети — подсказка, а не «менять нечего»."""
        ch = board_changes(on=[False, False], prefix=["fd00:db8:77::/48", "fd12:345:7::/48"], restart=[], reload=[], live=[], soft={},
                           dns=None, xray=None, probe=False)
        r = self.run_js("""const C = JSON.parse('%s'); const L = P.items(C, doc);
          return [L, P.chgView({ b: null, empty: true }, null, "", []), P.chgView({ b: null, empty: false }, null, "", []),
            P.chgView({ b: { prefix: "x" }, empty: false }, null, "сбой", []), P.chgView({ b: { prefix: "x" }, empty: false }, null, "", []),
            P.chgView({ b: { prefix: "x" }, empty: false }, {}, "", L), P.chgView({ b: { prefix: "x" }, empty: false }, {}, "", [])];""" % json.dumps(ch))
        self.assertEqual(r[0], [{"ico": "arrow-right-arrow-left", "text": 'v6.netChg{"from":"fd00:db8:77::/48","to":"fd12:345:7::/48"}'}])
        self.assertEqual(r[1:], ["hint", "none", "err", "wait", "list", "none"])

    def test_openvpn_once_only_before_it_gave_ipv6(self):
        """REV-3317-V6T-V6 З-3: «один раз, при первом включении» — пока OpenVPN IPv6 не выдавал (sticky пуст); после — его
        перезапуск (смена сети) обычной строкой «перезапустится OpenVPN — его устройства переподключатся»."""
        ch = board_changes(on=[True, True], prefix=["fd00:db8:77::/48", "fd12:345:7::/48"], xray=None, soft={}, live=[], reload=[])
        r = self.run_js("const C = JSON.parse('%s'); const D = P.norm(Object.assign(JSON.parse(process.env.DOC), { on: true, sticky: ['openvpn'] }));"
                        "return [P.items(C, doc).map((x) => x.text), P.items(C, D).map((x) => x.text), D.sticky];" % json.dumps(ch))
        self.assertEqual(r[0][1], "v6.rsOvpn")
        self.assertEqual(r[1][1], 'v6.restart{"what":"T:openvpn"}')
        self.assertEqual(r[2], ["openvpn"])

    def test_the_write_request_and_its_refusals(self):
        """REV-3317-V6T-V6 З-5: тело «Применить» — изменённое + ver чтения; yes — когда перезапуск уже в «Что изменится»
        (confirm прогона) или подтверждён окном; разбор отказа: вход, подтверждение (только без yes), «обновите», срок или
        обрыв (перечитать), текст сервера."""
        r = self.run_js("""const F = { on: true, pfx: "keep" };
          const E = (status, code, data) => ({ status, code, data, message: "m" });
          return [P.reqOf(doc, F, false, { confirm: ["перезапуск"] }), P.reqOf(doc, F, false, { confirm: [] }), P.reqOf(doc, F, false, null, true),
            P.reqOf(doc, { on: false, pfx: "keep" }, false, { confirm: ["x"] }),
            [null, E(401, "auth"), E(409, "confirm", { need: "confirm", consequences: ["a", 2] }), E(409, "object_changed"),
              E(0, "timeout"), E(0, "net"), E(409, "v6_step", { step: "nft" })].map((e) => P.errOf(e, false)),
            P.errOf(E(409, "confirm", { need: "confirm", consequences: ["a"] }), true)];""")
        self.assertEqual(r[0], {"on": True, "ver": "v-1", "yes": True})
        self.assertEqual(r[1], {"on": True, "ver": "v-1"})
        self.assertEqual(r[2], {"on": True, "ver": "v-1", "yes": True})
        self.assertIsNone(r[3])
        self.assertEqual(r[4], [{"k": "auth"}, {"k": "auth"}, {"k": "confirm", "list": ["a", "2"]}, {"k": "changed"}, {"k": "lost"},
                                {"k": "lost"}, {"k": "text"}])
        self.assertEqual(r[5], {"k": "text"})                                  # подтверждённое уже не спрашивает снова

    def test_a_failed_read_is_not_repeated_on_every_paint(self):
        """REV-3317-V6T-V6 П-3: ошибка GET /api/gw/v6 — тоже на FRESH_MS: перерисовка карточки «Шлюз» не шлёт новый GET
        (view на сервере запускает команды); срок вышел — повтор."""
        r = self.run_js("""let n = 0; window.KaskadPanel.API = { gw: { v6: () => { n += 1; return Promise.reject(new Error("down")); } } };
          const io = part.io;
          return io.ensure(false).then(() => io.ensure(false)).then(() => { const a = n; io.S.at = 0; return io.ensure(false).then(() => [a, n, !!io.S.err]); });""")
        self.assertEqual(r, [1, 2, True])

    def test_what_changes_follows_the_server_and_merges_no_drop(self):
        """«Что изменится» (решения r2 п. 1–3, координатора 03.11 п. 1): перезапуски — только из changes (OpenVPN), xray
        «hot» — «подхватит без перезапуска», «без обрыва» — одной строкой, «выдать заново» с чипами, выход без IPv6. Нет
        xray в ответе — нет и строки."""
        r = self.run_js("const C = JSON.parse(process.env.CH); return [P.items(C, doc), P.items(Object.assign({}, C, { xray: null, restart: [] }), doc)];".replace(
            "process.env.CH", "'" + json.dumps(board_changes()) + "'"))
        full, calm = r
        self.assertEqual([x["text"].split("{")[0] for x in full], ["v6.rsOvpn", "v6.hotXray", "v6.noDrop", "v6.soft", "v6.exitNo"])
        self.assertEqual((full[1]["ico"], full[1].get("tone")), ("circle-info", "soft"))
        self.assertIn('"what":"T:wg, T:awg3, T:ocserv, T:ikev2"', full[2]["text"])
        self.assertEqual(full[3]["chips"], ["T:wg · 2", "T:openvpn · 1"])
        self.assertIn('"exit":"Вена"', full[4]["text"])
        self.assertEqual([x["text"].split("{")[0] for x in calm], ["v6.noDrop", "v6.soft", "v6.exitNo"])
        self.assertEqual(calm[0], full[2])

    def test_what_changes_when_turning_off_or_closing_one_protocol(self):
        off = board_changes(on=[True, False], restart=[], soft={}, dns="stop", probe=False)
        r = self.run_js("const C = JSON.parse('%s'); const D = P.norm(Object.assign(JSON.parse(process.env.DOC), { on: true }));"
                        "return [P.items(C, D), P.items(JSON.parse('%s'), D, ['wg'])];" % (
                            json.dumps(off), json.dumps(board_changes(on=[True, True], restart=[], reload=[], live=["wg"], soft={}, xray=None))))
        self.assertEqual([x["text"].split("{")[0] for x in r[0]], ["v6.hotXrayOff", "v6.noDropOff"])
        self.assertEqual([x["text"].split("{")[0] for x in r[1]], ["v6.noDropOff"])          # исключение WireGuard: IPv6 закроется

    def test_xray_restart_line_only_on_restart(self):
        """Решение координатора 03.11 п. 1: строка перезапуска xray — только при xray: "restart"; "hot" — без перезапуска
        (включение — «подхватит», выключение — «уберёт»); null и незнакомое — без строки."""
        cases = [("restart", [True, True]), ("hot", [False, True]), ("hot", [True, False]), (None, [False, True]), ("later", [False, True])]
        r = self.run_js("return JSON.parse('%s').map(([x, on]) => P.items({ on, xray: x }, doc).map((i) => [i.ico, i.tone || '', i.text]));"
                        % json.dumps(cases), doc=board_doc(exits=[]))
        self.assertEqual(r, [[["arrow-rotate-right", "", "v6.rsXray"]], [["circle-info", "soft", "v6.hotXray"]],
                             [["circle-info", "soft", "v6.hotXrayOff"]], [], []])

    def test_turning_off_a_record_that_does_not_work(self):
        """П. 5: выключение записи при ядре без IPv6 — changes у сервера пустые (on [false, false]); вместо «менять нечего» —
        строка «выключится только запись» первой; без recOff — как было."""
        ch = board_changes(on=[False, False], restart=[], reload=[], live=[], soft={}, dns=None, xray=None, probe=False)
        r = self.run_js("const C = JSON.parse('%s'); return [P.items(C, doc, null, true), P.items(C, doc)];" % json.dumps(ch))
        self.assertEqual(r, [[{"ico": "circle-info", "tone": "soft", "text": "v6.recOff"}], []])

    def test_protocol_rows_after_apply(self):
        """Протоколы окна (кадр v2): после «Применить» — «IPv6 будет» / «есть»; исключение — «у протокола выключен»; MTU —
        причина; L2TP/PPTP/SSTP — одна строка с текстом сервера ppp (решение r2 п. 5)."""
        d = board_doc(off=["ocserv"])
        d["kinds"]["awg3"]["why"] = "mtu"
        d["kinds"]["awg3"]["mtu"] = 1216
        r = self.run_js("return [P.protos(doc, true), P.protos(doc, false)];", d)
        on, off = r
        self.assertEqual([x["name"] for x in on], ["T:wg", "T:awg3", "T:openvpn", "T:ocserv", "T:ikev2", "T:l2tp, T:sstp"])
        self.assertEqual([x["text"].split("{")[0] for x in on], ["v6.will", "v6.why.mtu", "v6.will", "v6.why.kind_off", "v6.will", "v6.why.ppp"])
        self.assertEqual(on[2]["net"], "fd00:db8:77:900::/64, fd00:db8:77:a00::/64")
        self.assertEqual([x["text"].split("{")[0] for x in off][0], "v6.no")

    def test_paths_map(self):
        d = board_doc(direct={"ok": False, "why": "node_no_v6"},
                      exits=[{"id": "e%d" % i, "name": "x%d" % i, "v6": [True, False, None][i % 3]} for i in range(9)])
        r = self.run_js("return P.paths(doc, true);", d)
        self.assertEqual(r[0], {"n": "v6.direct", "ok": False, "s": "v6.why.node_no_v6"})
        self.assertEqual([p["ok"] for p in r[1:6]], [True, False, False, True, False])
        self.assertTrue(r[3]["s"].startswith("v6.why.exit_unknown"))
        self.assertEqual(r[6]["n"], 'v6.more{"n":4}')
        self.assertEqual(r[7], {"n": "v6.awg", "ok": False, "s": "v6.why.leg"})

    def test_protocol_settings_block(self):
        """Блок «Сеть» окна протокола (кадр v3 и варианты): нет блока у протоколов без сети устройств; выключен на шлюзе;
        MTU; ppp; включено — сеть IPv6 и выключатель, исключение — выключатель выключен."""
        r = self.run_js("""const on = P.norm(Object.assign(JSON.parse(process.env.DOC), { on: true, off: ["ikev2"] }));
          on.kinds.awg3.why = "mtu"; on.kinds.awg3.mtu = 1216;
          return [P.psRow(doc, "vless"), P.psRow(doc, "awg1"), P.psRow(doc, "wg"), P.psRow(doc, "l2tp"), P.psRow(on, "awg3"),
            P.psRow(on, "wg"), P.psRow(on, "ikev2"), P.offWith(on, "wg", false), P.offWith(on, "ikev2", true)];""")
        self.assertEqual(r[:2], [None, None])
        self.assertEqual(r[2], {"mode": "gwoff", "net4": ["10.77.1.0/24"]})
        self.assertEqual(r[3]["mode"], "ppp")
        self.assertEqual(r[4], {"mode": "mtu", "net4": ["10.77.4.0/24"], "mtu": 1216})
        self.assertEqual(r[5], {"mode": "net", "net4": ["10.77.1.0/24"], "net6": ["fd00:db8:77:100::/64"], "on": True})
        self.assertFalse(r[6]["on"])
        self.assertEqual((r[7], r[8]), (["wg", "ikev2"], []))


def keys_of(path, var):
    src = open(path, encoding="utf-8").read()
    body = src[src.index(var):]
    return dict(re.findall(r'^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)",?$', body, re.M))


class TextsTest(unittest.TestCase):
    RU = keys_of(os.path.join(STATIC, "pages", "v6-i18n-ru.js"), "KASKAD_I18N_ADD.v6")
    EN = keys_of(os.path.join(STATIC, "pages", "v6-i18n-en.js"), "KASKAD_I18N_ADD_EN.v6")

    def server(self, lang, name):
        with open(os.path.join(CATALOG, lang, name + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def test_ru_and_en_have_the_same_keys(self):
        self.assertGreater(len(self.RU), 50)
        self.assertEqual(sorted(self.RU), sorted(self.EN))

    def test_every_key_the_part_asks_exists(self):
        src = read(os.path.join("pages", "v6.js"))
        used = set(re.findall(r'"(v6\.[A-Za-z0-9_.]+)"', src))
        used |= {"v6.why." + c for c in ("exit_no_v6", "exit_unknown", "node_no_v6", "leg", "kernel_off", "sys_off", "lo_off", "no_mid",
                                         "restored", "bad", "gw_off", "prefix_bad", "kind_off", "ppp", "mtu")}
        self.assertEqual(sorted(k for k in used if k not in self.RU and not k.endswith(".")), [])

    def test_reasons_are_the_server_texts(self):
        """Причины — копии каталога сервера (gw_v6.*), L2TP/PPTP/SSTP — gw_in_v6cap.ppp (решение r2 п. 5). Исключения: MTU —
        текст доски ps.v6Mtu («MTU сервера»), «шлюз выключен» — gw_v6.err.gw_off."""
        for lang, mine in (("ru", self.RU), ("en", self.EN)):
            cat = self.server(lang, "gw_v6")
            for code in ("exit_no_v6", "exit_unknown", "node_no_v6", "leg", "kind_off", "kernel_off", "sys_off", "lo_off", "no_mid",
                         "restored", "bad", "prefix_bad"):
                self.assertEqual(mine["v6.why." + code], cat["gw_v6." + code], (lang, code))
            self.assertEqual(mine["v6.why.gw_off"], cat["gw_v6.err.gw_off"], lang)
            self.assertEqual(mine["v6.why.ppp"], self.server(lang, "gw_in_v6cap")["gw_in_v6cap.ppp"], lang)
            self.assertEqual(mine["v6.restart"], cat["gw_v6.chg.restart"], lang)

    def test_board_texts_and_decisions(self):
        """Тексты доски r2 и решение координатора r2 п. 3 (одна строка «Без обрыва: …»); «Пользователи», не «Люди»."""
        self.assertEqual(self.RU["v6.noDrop"], "Без обрыва: {what} — IPv6 у устройств после переподключения")
        self.assertEqual(self.RU["v6.pend"], "Включится после «Применить»")
        self.assertEqual(self.RU["v6.rsXray"], "xray шлюза перезапустится — сессии VLESS и соединения через выходы оборвутся на секунды")
        self.assertEqual(self.RU["v6.hotXray"], "xray шлюза подхватит IPv6 без перезапуска")          # координатор 03.11 п. 1
        for k, v in list(self.RU.items()) + list(self.EN.items()):
            self.assertNotRegex(v, r"Люди|люд[еи]|\.ru\b", k)
        for k, v in self.EN.items():
            self.assertNotIn("'", v, k)                                    # типографский апостроф


PureTest.TEXTS = TextsTest.RU


class HooksTest(unittest.TestCase):
    """Точки подключения — только строки вызова (стык С-V5, отдельный коммит)."""

    def test_app_js_lines(self):
        src = read("app.js")
        self.assertRegex(src, r'const PART_NAMES = \[[^\]]*"v6"\]')                                       # PART_NAMES
        self.assertIn('v6: () => request("GET", "/api/gw/v6")', src)
        self.assertIn('v6Put: (b, dry) => request("PUT", "/api/gw/v6" + (dry ? "?dry=1" : ""), b', src)
        self.assertIn('out.push(v6Host((pt, h) => pt.row(h), "div"));', src)            # строка «Шлюза» — под «Сетью шлюза»
        # 3.3.7.18 Г: the block «Сеть» takes the IPv4 field of the window (netEd); without the part — its own block netBlk
        self.assertIn('const v6Blk = v6Host((pt, h) => pt.ps(h, kind, netEd), "section");', src)
        self.assertIn('if (netEd) netEd._home = netBlk;', src)
        self.assertIn('portBlk, mtuBlk, tlsBlk, ...vlExtraBlks, ...ttBlks, netBlk, v6Blk), chg)', src)
        self.assertIn('loadScript("dev-mock-v6.js")', src)

    def test_search_record_and_the_paths_list(self):
        """П-1: запись поиска «IPv6 для устройств» (синонимы ipv6, ula, fd00) ведёт на «Настроить…» строки «Шлюза»; П-2: пути
        схемы — списком (role list / listitem), не картинкой с одной подписью."""
        src = read("app.js")
        self.assertIn('{ id: "settings.gwV6", kind: "action", group: "st.gw", label: "find.gwV6", syn: "find.gwV6Syn", need: "gw", '
                      'at: { tab: "gateway", focus: "settings.gwV6" } }', src)
        js = read(os.path.join("pages", "v6.js"))
        self.assertIn('U.btn(t("v6.btn"), "tertiary", () => open(), { find: "settings.gwV6" })', js)
        for name in ("i18n-ru.js", "i18n-en.js"):
            keys = dict(re.findall(r'^\s*"(find\.gwV6\w*)":\s*"([^"]*)"', read(name), re.M))
            self.assertEqual(sorted(keys), ["find.gwV6", "find.gwV6Syn"], name)
            self.assertTrue({"ipv6", "ula", "fd00"} <= set(w.strip() for w in keys["find.gwV6Syn"].split(",")), name)
        self.assertIn('role: "list", "aria-label": t("v6.paths")', js)
        self.assertIn('role: "listitem"', js)
        self.assertNotIn('role: "img"', js)

    def test_css_and_part(self):
        self.assertIn('<link rel="stylesheet" href="v6.css?v=__KASKAD_V__">', read("index.html"))
        css = read("v6.css")
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b")                                   # только токены
        js = read(os.path.join("pages", "v6.js"))
        self.assertEqual(sorted(set(re.findall(r'icon\("[a-z-]+", (\d+)\)', js))), ["14", "16"])   # шкала 14/16/20/24
        self.assertNotIn("style=", js)
        self.assertNotIn("innerHTML", js)


if __name__ == "__main__":
    unittest.main()
