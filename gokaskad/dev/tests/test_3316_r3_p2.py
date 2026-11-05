"""3.3.7.16 r3 п. 2 (на решение владельца) — как на доске, своим коммитом и своим файлом тестов: откат — git revert
одного коммита (REV-3316-pull-r3 Н3), этот файл уходит вместе с ним."""

import unittest

from tests.test_3316_pull_r3 import APP, HAS_NODE, jsparts, read, run_node, window_with


class OwnerChoice2Test(unittest.TestCase):
    @unittest.skipUnless(HAS_NODE, "no node")
    def test_r3_2_one_groups_section_with_the_group_list(self):
        """п. 2: один раздел «Группы» — фильтры групп (Семья · Гости · Без группы), затем «Список групп» (страница
        «Группы пользователей» — её заголовок не меняется) и «Шаблоны»; групп нет — «Список групп · 0» и «Шаблоны»."""
        parts = [jsparts.const(APP, n) for n in ("missing", "fill", "raw", "t", "pluralIdx", "tn", "N2", "n2Soon", "PP_SHOW", "PP_ADDR", "PP_GROUP", "ppAddrOf")]
        parts += [jsparts.function(APP, n) for n in ("n2Spec", "ppSpec")]
        out = run_node(window_with("ru", ["i18n-ru.js"]) + r"""
const fmtInt = (n) => String(n);
let DICT = window.KASKAD_I18N, n2Go = "";
const arr = (x) => (Array.isArray(x) ? x : []), navOf = () => ({ label: "nav.people" }), ppShow = () => {};
const ugLetters = (n) => Array.from(n).slice(0, 2).join("").toUpperCase();
let GROUPS = [{ id: "ug-5a6b7c", name: "Семья" }, { id: "ug-8d9e0f", name: "Гости" }];
const ugList = () => GROUPS;
const R = { ugroups: { loaded: true, missing: false }, templates: { loaded: true, missing: false, data: { items: [{}] } } };
%s
const shape = (spec) => spec.groups.map((g) => [g.label, g.items.map((it) => it.label + (it.n === null || it.n === undefined ? "" : " " + it.n))]);
const c = { all: 4, online: 3, offline: 0, off: 1, noexit: 1, wait: 0, groups: [{ id: "ug-5a6b7c", name: "Семья", n: 2 }, { id: "ug-8d9e0f", name: "Гости", n: 1 }], nogroup: 1 };
const two = shape(ppSpec("all", c));
GROUPS = [];
const none = shape(ppSpec("all", Object.assign({}, c, { groups: [], nogroup: 4 })));
console.log(JSON.stringify({ two, none, title: t("n2.ppGroups") }));
""" % "\n".join(parts))
        self.assertEqual([g[0] for g in out["two"]], ["Показать", "Группы"])
        self.assertEqual(out["two"][1][1], ["Семья 2", "Гости 1", "Без группы 1", "Список групп 2", "Шаблоны 1"])
        self.assertEqual(out["none"][1][1], ["Список групп 0", "Шаблоны 1"])
        self.assertEqual(out["title"], "Группы пользователей")
        self.assertNotIn("@media (max-width: 1439.98px) { .gx-subnav__i[data-part=\"pgroups\"] .gx-subnav__n", read("levels.css"))


if __name__ == "__main__":
    unittest.main()
