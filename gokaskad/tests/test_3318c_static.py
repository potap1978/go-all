"""3.3.7.18 часть В — страница панели в node (настоящие куски app.js и pages/exits-groups.js, tests/jsparts.py):

- В1: создание пользователя и устройства идёт с ``Idempotency-Key`` — новым на каждый вызов (повтор браузером того же
  запроса сервер узнаёт, panel.once.Replay); удаление, чтение — без ключа;
- В2: «Очистить» событий — окно подтверждения, уходит виденное (``before`` — время самого свежего), после — пусто,
  «Отмена» — ничего; события с сервера до отметки и пришедшие потоком — не строки; «Очистить» в другой вкладке или
  ``kaskadctl`` — «Обзор» перечитывается (часть «events» потока);
- В3: «Переименовать» группы выходов — новое имя в шапке карточки сразу, без сохранения состава: имя вне ``rev``, и
  форма с тем же ``rev`` держала прежнее; правки формы при этом остаются."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def read(name):
    with open(os.path.join(STATIC, name), encoding="utf-8") as f:
        return f.read()


def node(src):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(src + "\n")
        path = f.name
    try:
        res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    finally:
        os.unlink(path)
    out = res.stdout.decode("utf-8").strip().splitlines()
    if res.returncode != 0 or not out:
        raise AssertionError("node: %s" % res.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(out[-1])


def app_parts(consts, functions):
    js = read("app.js")
    return "\n".join([jsparts.const(js, n) for n in consts] + [jsparts.function(js, n) for n in functions])


@unittest.skipUnless(HAS_NODE, "нет node")
class IdempotencyKeyTest(unittest.TestCase):
    def test_creations_carry_a_new_key_every_call(self):
        js = read("app.js")
        parts = app_parts(("known", "isObj", "arr", "num", "API_TIMEOUT_MS", "APPLY_TIMEOUT_MS", "LONG_TIMEOUT_MS",
                           "CERT_TIMEOUT_MS", "DNS_TIMEOUT_MS", "SITE_TIMEOUT_MS", "SITE_DEPLOY_TIMEOUT_MS",
                           "SITE_CHECK_TIMEOUT_MS", "HOSTING_TIMEOUT_MS", "TIMEOUT_BY_ROUTE", "panelBase", "BASE", "apiUrl", "qs", "enc",
                           "ACT_TAG", "EXA_TAG", "EXH_TAG", "EXFP_TAG", "KS", "API"),
                          ("timeoutOf", "idemKey", "request"))
        out = node("""
const t = (k) => k; const LANG = "ru"; const location = { pathname: "/" }; const showLogin = () => {};
const MOCK = false; const SM = null;
%s
%s
const SENT = [];
const doFetch = (url, init) => { SENT.push([init.method, url, init.headers["Idempotency-Key"] || null]); return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve("{}"), headers: { get: () => null } }); };
(async () => {
  await API.devices.add({ user: "u-1", name: "Телефон" });
  await API.devices.add({ user: "u-1", name: "Телефон" });
  await API.users.add({ name: "Дача" });
  await API.devices.del("d-00000001");
  await API.people();
  console.log(JSON.stringify(SENT));
})();
""" % (jsparts.klass(js, "ApiError"), parts))
        keys = [k for _, _, k in out]
        self.assertTrue(all(k and len(k) == 32 and all(c in "0123456789abcdef" for c in k) for k in keys[:3]), keys)
        self.assertEqual(len(set(keys[:3])), 3)                       # a new call — a new key (not «the same request»)
        self.assertEqual(keys[3:], [None, None])                      # DELETE (missing_ok already) and GET — none


EV = """
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const S = { events: [], evCleared: 0 }; const KS = null;
let countryMap = {};
const document = { querySelectorAll: () => [] }, renderCountry = () => {};
let refreshed = 0; const scheduleRefresh = () => { refreshed += 1; };
let ASK = true; const DIALOGS = []; const confirmDialog = (o) => { DIALOGS.push(o); return Promise.resolve(ASK); };
const CALLS = [];
const API = { eventsClear: (b) => { CALLS.push(b); return Promise.resolve({ ok: true, cleared: b.before, hidden: 2 }); } };
const act = async (fn, o) => { CALLS.push(["act", o.ok, o.reload]); return fn(); };
"""


@unittest.skipUnless(HAS_NODE, "нет node")
class EventsClearTest(unittest.TestCase):
    def scope(self):
        return EV + app_parts(("known", "isObj", "arr", "num", "firstOf", "evKey", "running", "PART_RES", "EV_OUTAGE"),
                              ("evGoing", "setEvents", "oneAtATime", "evClear", "updateCountries", "normOverview"))

    def test_clear_asks_sends_the_newest_seen_and_empties_the_list(self):
        out = node(self.scope() + """
(async () => {
  const evs = [{ id: 1, ts: 1000, kind: "exit_dead", text: "a" }, { id: 2, ts: 1300, kind: "exit_degraded", text: "b" }, { id: 3, ts: 1200, kind: "x", text: "c" }];
  setEvents(evs);
  ASK = false; await evClear();
  const cancelled = { calls: CALLS.length, n: S.events.length };
  ASK = true; await evClear();
  const after = S.events.length;
  setEvents([{ id: 4, ts: 1250, kind: "x", text: "старое, пришло потоком" }], true);          // alert до отметки — не строка
  setEvents([{ id: 5, ts: 1400, kind: "x", text: "новое" }], true);
  const ov = normOverview({ events_cleared: 1300, events: [], server_countries: { k3: { code: "DE" } } });
  console.log(JSON.stringify({ cancelled, dlg: DIALOGS.map((d) => [d.title, d.okLabel, d.danger]), calls: CALLS, after,
    left: S.events.map((e) => e.id), cut: S.evCleared, ov: ov.evCleared, parts: PART_RES.events, country: countryMap.k3.code }));
})();
""")
        self.assertEqual(out["cancelled"], {"calls": 0, "n": 3})           # «Отмена» — ничего
        self.assertEqual(out["dlg"], [["ov.evClearQ", "ov.evClear", True]] * 2)
        self.assertEqual(out["calls"], [["act", "ov.evCleared", ["overview"]], {"before": 1300}])
        self.assertEqual((out["after"], out["left"], out["cut"], out["ov"]), (0, [5], 1300, 1300))
        self.assertEqual(out["country"], "DE")
        self.assertEqual(out["parts"], ["overview"])                       # «Очистить» в другой вкладке — «Обзор» заново

    def test_an_outage_going_on_stays_till_its_end(self):
        """REV-3318c З-2: the start of an outage with no end after it is «авария идёт» — «Очистить» keeps it (and does
        not count it for «before»); only it left — nothing to clear, no window; its end came — it is over."""
        out = node(self.scope() + """
(async () => {
  setEvents([{ id: 1, ts: 1500, kind: "node_offline", text: "без связи" }, { id: 2, ts: 1000, kind: "exit_dead", text: "a" },
             { id: 3, ts: 1300, kind: "exit_degraded", text: "b" }, { id: 4, ts: 900, kind: "node_ru_offline", text: "ru" }]);
  await evClear();
  const left = S.events.map((e) => e.id);
  await evClear();                                                         // only outages going on — nothing to ask
  setEvents([{ id: 5, ts: 1600, kind: "node_ru_online", text: "российские снова" }], true);
  console.log(JSON.stringify({ left, d: DIALOGS.length, calls: CALLS.filter((c) => !Array.isArray(c)), cut: S.evCleared,
    end: S.events.map((e) => e.id), off: evGoing({ kind: "node_offline", ts: 1500 }, S.events) }));
})();
""")
        self.assertEqual(out["left"], [1, 4])                              # 4 (900) — up to the mark, going on
        # «before» — the newest of what is over (1300), not the outage going on (1500)
        self.assertEqual((out["d"], out["calls"], out["cut"]), (1, [{"before": 1300}], 1300))
        self.assertEqual((out["end"], out["off"]), ([5, 1], True))          # node_ru_online closes node_ru_offline only

    def test_outage_pairs_as_the_server(self):
        from kaskad.gw import live
        out = node(app_parts(("EV_OUTAGE",), ()) + "\nconsole.log(JSON.stringify(EV_OUTAGE));")
        self.assertEqual(out, live.OUTAGE_PAIRS)

    def test_nothing_to_clear_asks_nothing(self):
        out = node(self.scope() + """
(async () => { await evClear(); console.log(JSON.stringify({ d: DIALOGS.length, c: CALLS.length })); })();
""")
        self.assertEqual(out, {"d": 0, "c": 0})

    def test_strings_ru_en(self):
        import re
        cyr = re.compile("[А-Яа-яЁё]")
        for k in ("ov.evClear", "ov.evClearAria", "ov.evClearQ", "ov.evClearText", "ov.evCleared"):
            ru = re.search(r'"%s": "([^"]+)"' % re.escape(k), read("i18n-ru.js"))
            en = re.search(r'"%s": "([^"]+)"' % re.escape(k), read("i18n-en.js"))
            self.assertTrue(ru and en, k)
            self.assertTrue(cyr.search(ru.group(1)), k)
            self.assertFalse(cyr.search(en.group(1)), k)
            self.assertNotIn("Люди", ru.group(1))


EG = """
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
let POL = null;
const pol = () => POL;
const Kit = { dirtyKeys, rebaseModel, changedWhat: () => "" };
"""


@unittest.skipUnless(HAS_NODE, "нет node")
class GroupRenameTest(unittest.TestCase):
    def scope(self):
        js, kit = read("pages/exits-groups.js"), read("kit.js")
        parts = [jsparts.const(kit, n) for n in ("same", "copy", "getAt", "membersOf")]
        parts = [p.replace("const same", "const kSame").replace("const copy", "const kCopy") for p in parts]
        kitf = [jsparts.function(kit, n).replace("same(", "kSame(").replace("copy(", "kCopy(")
                for n in ("setAt", "dirtyKeys", "reorder", "rebaseModel")]
        mine = [jsparts.const(js, n) for n in ("KEYS", "copy", "forms", "dirtyOf", "groupOf", "groupLabel",
                                               "NAME_KEYS")]
        mine += [jsparts.function(js, n) for n in ("formOf", "syncName", "syncForms", "rebase")]
        return "\n".join(parts + kitf) + EG + "\n".join(mine)

    def test_new_name_is_seen_at_once_and_edits_stay(self):
        out = node(self.scope() + """
const g = (name, fail) => ({ id: "g-a1b2c3", name, label: name, role: "abroad", fail: fail || "block", tiers: [{ id: "t1", name: "", exits: ["e-1"] }] });
POL = { rev: 7, policy: { groups: [g("Финляндия")] } };
formOf(POL.policy.groups[0], 7);
const before = groupLabel("g-a1b2c3");
POL = { rev: 7, policy: { groups: [g("Хельсинки")] } };                // «Переименовать»: rev тот же (имя вне rev)
syncForms();
const plain = { label: groupLabel("g-a1b2c3"), dirty: dirtyOf("g-a1b2c3") };
forms["g-a1b2c3"].draft.fail = "direct";                                // правка формы, не сохранена
POL = { rev: 7, policy: { groups: [g("Турку")] } };
syncForms();
const edited = { label: groupLabel("g-a1b2c3"), dirty: dirtyOf("g-a1b2c3"), fail: forms["g-a1b2c3"].draft.fail, base: forms["g-a1b2c3"].base.name };
console.log(JSON.stringify({ before, plain, edited }));
""")
        self.assertEqual(out["before"], "Финляндия")
        self.assertEqual(out["plain"], {"label": "Хельсинки", "dirty": False})   # без правки: «Финляндия» до «Сохранить»
        self.assertEqual(out["edited"], {"label": "Турку", "dirty": True, "fail": "direct", "base": "Турку"})


if __name__ == "__main__":
    unittest.main()
