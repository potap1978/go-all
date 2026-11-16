"""Backlog 3.3.7.24, «Схема» (graph.js): the real functions run in node (tests/jsparts.py).

1. A rate just under 1 Mbit/s was «1 000 кбит/с» (the unit was picked before rounding) — now «1,0 Мбит/с»; the same
   at 100 Mbit/s («100,0» -> «100»).
2. A route to a deleted exit read «выход «exit:e-…»» (its service id) — now «выход удалён» (RU/EN), as the users page;
   a deleted group — «группа удалена»."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from tests import jsparts

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                      "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def run(funcs, script, prelude=""):
    with open(os.path.join(STATIC, "graph.js"), encoding="utf-8") as f:
        js = f.read()
    src = prelude + "\n" + "\n".join(jsparts.function(js, n) for n in funcs) + "\n" + script
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(src)
        path = f.name
    try:
        res = subprocess.run(["node", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    finally:
        os.unlink(path)
    if res.returncode != 0:
        raise AssertionError("node: %s" % res.stderr.decode("utf-8", "replace")[-2000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


@unittest.skipUnless(HAS_NODE, "no node: graph.js not run")
class RateFormatTest(unittest.TestCase):
    PRE = r"""
var nf0 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
var nf1 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1, minimumFractionDigits: 1 });
var W = { 'graph.unit.kbit': '{v} кбит/с', 'graph.unit.mbit': '{v} Мбит/с' };
function t(key, a) { return W[key].replace('{v}', a.v); }
"""

    def test_the_unit_follows_the_rounded_value(self):
        got = run(["fmtRate"], "console.log(JSON.stringify([999400, 999500, 999999, 1e6, 1049999, 99949999, 99950000, 1.5e8, 400, null]"
                  ".map(fmtRate)));", self.PRE)
        sp = " "                                     # ru-RU groups thousands with a no-break space
        self.assertEqual(got, ["999 кбит/с", "1,0 Мбит/с", "1,0 Мбит/с", "1,0 Мбит/с", "1,0 Мбит/с", "99,9 Мбит/с",
                               "100 Мбит/с", "150 Мбит/с", "0 кбит/с", "—"])
        self.assertFalse(any(("1" + sp + "000") in s for s in got))


@unittest.skipUnless(HAS_NODE, "no node: graph.js not run")
class GoneTargetTest(unittest.TestCase):
    PRE = r"""
var S = { idx: { node: {
  'exit:e-aa00000001': { type: 'exit', data: { id: 'e-aa00000001', name: 'Finland' } },
  'exit:e-bb00000002': { type: 'exit', data: { id: 'e-bb00000002', name: 'e-bb00000002', kind: 'missing', missing: true } },
  'exit:e-cc00000003': { type: 'exit', data: { id: 'e-cc00000003', name: 'Vienna', kind: 'missing', missing: true } },
  'group:g-abcdef': { type: 'group', data: { name: 'Home' } } } } };
var W = { ru: { 'graph.exitNamed': 'выход «{name}»', 'graph.groupNamed': 'группа «{name}»', 'graph.pool': 'Пул', 'graph.direct': 'Напрямую',
  'graph.block': 'Блок' }, en: { 'graph.exitNamed': 'exit “{name}”', 'graph.groupNamed': 'group “{name}”', 'graph.pool': 'Pool',
  'graph.direct': 'Direct', 'graph.block': 'Block' } };
var LANG = 'ru';
function dictOf(l) {
  var src = require('fs').readFileSync(require('path').join(STATIC, 'graph-i18n-' + l + '.js'), 'utf8'), out = {};
  var re = /'(graph\.(?:exitGone|exitGoneNamed|groupGone))': '([^']*)'/g, m;
  while ((m = re.exec(src))) out[m[1]] = m[2];
  return out;
}
function t(key, a) {
  var s = W[LANG][key] || dictOf(LANG)[key] || key;
  return a ? s.replace('{name}', a.name) : s;
}
"""

    def test_a_deleted_target_in_words(self):
        pre = "var STATIC = %s;\n" % json.dumps(STATIC) + self.PRE
        got = run(["nodeTitle", "viaTitle", "exitNoName", "exitTitle"], """
var vias = ['exit:e-aa00000001', 'exit:e-bb00000002', 'exit:e-cc00000003', 'exit:e-dd00000004', 'group:g-abcdef', 'group:g-000000', 'pool'];
var out = {};
['ru', 'en'].forEach(function (l) { LANG = l; out[l] = vias.map(viaTitle).concat([nodeTitle('exit:e-dd00000004'), nodeTitle('group:g-000000')]); });
console.log(JSON.stringify(out));""", pre)
        self.assertEqual(got["ru"], ["выход «Finland»", "выход удалён", "выход «Vienna» удалён", "выход удалён", "группа «Home»",
                                     "группа удалена", "Пул", "выход удалён", "группа удалена"])
        self.assertEqual(got["en"], ["exit “Finland”", "exit deleted", "exit “Vienna” deleted", "exit deleted", "group “Home”",
                                     "group deleted", "Pool", "exit deleted", "group deleted"])
        for row in got.values():
            self.assertFalse(any("exit:" in s or "group:" in s or "e-bb" in s for s in row), row)

    def test_a_ghost_without_a_name_of_its_own(self):
        """Review 3.3.7.24 (2): the ghost of a deleted exit (scheme.py: its id as the name) — «выход удалён» in a group
        card row (nodeTitle), the list of targets, the ghost's own card and the list of exits (exitTitle); a ghost
        with its name and a live exit keep their names."""
        pre = "var STATIC = %s;\n" % json.dumps(STATIC) + self.PRE + r"""
W.ru['graph.exit.missing'] = 'нет в пуле'; W.en['graph.exit.missing'] = 'not in pool';
S.idx.groups = [];
S.idx.exits = ['exit:e-aa00000001', 'exit:e-bb00000002', 'exit:e-cc00000003'].map(function (k) { return { id: k, data: S.idx.node[k].data }; });
function dupExit() { return false; }
"""
        got = run(["nodeTitle", "exitNoName", "exitTitle", "targetsList"], """
var out = {};
['ru', 'en'].forEach(function (l) {
  LANG = l;
  out[l] = ['exit:e-aa00000001', 'exit:e-bb00000002', 'exit:e-cc00000003'].map(nodeTitle)
    .concat(targetsList().slice(1, 4).map(function (o) { return o.label; }))
    .concat(S.idx.exits.map(function (n) { return exitTitle(n.data); }));
});
console.log(JSON.stringify(out));""", pre)
        self.assertEqual(got["ru"], ["Finland", "выход удалён", "Vienna",
                                     "выход «Finland»", "выход удалён — нет в пуле", "выход «Vienna» — нет в пуле",
                                     "Finland", "выход удалён", "Vienna"])
        self.assertEqual(got["en"], ["Finland", "exit deleted", "Vienna",
                                     "exit “Finland”", "exit deleted — not in pool", "exit “Vienna” — not in pool",
                                     "Finland", "exit deleted", "Vienna"])
        for row in got.values():
            self.assertFalse(any("e-bb" in s for s in row), row)
        src = open(os.path.join(STATIC, "graph.js"), encoding="utf-8").read()
        # the ghost's own card and the list of exits name it by exitTitle, never «name || id» of the row
        self.assertNotRegex(jsparts.function(src, "buildNode"), r"\be\.name \|\| e\.id\b")
        self.assertNotRegex(src, r"text: n\.data\.name \|\| n\.data\.id\b")


if __name__ == "__main__":
    unittest.main()
