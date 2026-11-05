"""3.3.7.16 Ф10, the rollback (the owner's rule 24.10; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф10 «Данные и откат»): a
state after the writes of «Выдать» / «Отвязать» of this version — a saved copy of a built-in template (``from_builtin``),
links of the path and the subscription at every level, a copy left by «Отвязать», the access given by ``grant`` — on
the trees of the released 3.3.7.15 (5b20118c) and 3.3.7.13 (bc541e29), each in a process of its own running
``tests/u16_old_side.py``:

| | 3.3.7.15 / 3.3.7.13 | this version |
|---|---|---|
| ``validate`` before and after the writes of the old tree | no problem | no problem |
| the path of each device (``route_of``, ``profile_of``, ``ru_via_of``) | the same as this version reads | — |
| ``templates`` (the copy with ``from_builtin``), ``cfg`` of the levels, the access after ``gw user add``, a pause, a route, ``gw user del`` | kept byte for byte | — |

No git or no commit (a tarball) — skipped."""

import unittest

from kaskad.gw import addr, cfg, model, templates, ugroups
from tests import test_3316_ugroups_rollback as R1
from tests.gw.test_3316_cfg import G, RU, T1, UG1, group, path, tpl, world


def tearDownModule():
    R1.tearDownModule()


def start():
    """П0 — a copy of «Россия напрямую» issued with ``grant: [vless]``; П1 and «Гость» — in «Дети», the group linked
    with T1 (the path and the subscription); П2 — T1 issued and then «Отвязать» (his own copy of the path), his own
    recipe; the device of П1 — linked with the subscription of T1 by itself."""
    st, u, d = world()
    guest = model.add_user(st, "Гость")["id"]
    st["gateway"]["rf_consent"] = {"at": "2026-11-01T00:00:00Z", "via": "panel", "orgs": ["meta", "fbk"]}
    tpl(st, T1, path(via="group:" + G, rules="ru_direct", ru_via=RU), name="Семья",
        sub={"v": 1, "title": "Семья", "rows": [{"kind": "hy2", "addr": "main"}, {"kind": "vless", "addr": "main"}]})
    group(st, UG1, [u[1], guest], name="Дети")
    st["gateway"]["inbounds"]["vless"] = {"enabled": True, "port": 443}           # grant — of what the node has
    with addr.using(st):
        copy_id = templates.copy_builtin(st, "b-ru-direct", "ru")["id"]
        cfg.issue(st, copy_id, [("user", u[0])], grant=["vless"])
        cfg.issue(st, T1, [("ugroup", UG1), ("user", u[2])])
        cfg.compile(st, [], {})
        cfg.unlink(st, "user", u[2], "path")
        cfg.unlink(st, "user", u[2], "sub")
        cfg.put(st, "device", d[1], "sub", tpl=T1)
        cfg.compile(st, [], {})
    assert model.find_device(st, d[0])["access"] == ["vless"]
    assert model.find_user(st, u[0])["cfg_src"]["route"]["src"] == "tpl:" + copy_id
    assert ugroups.find(st, UG1)["cfg"] == {"path": {"tpl": T1}, "sub": {"tpl": T1}}
    return {"state": st, "del": guest, "pause": u[0], "more": []}, u, d, copy_id


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, cls.uids, cls.dids, cls.copy_id = start()
        cls.new = R1.side(R1.REPO, "tpl-new", cls.doc)
        cls.old = {rev: R1.side(R1.tree(rev), "tpl-" + rev, cls.doc) for rev in (R1.REV15, R1.REV13)}

    def test_validate_everywhere(self):
        for rev, got in list(self.old.items()) + [("new", self.new)]:
            self.assertEqual((got["validate_in"], got["validate_out"]), ([], []), rev)

    def test_the_old_trees_read_the_same_path(self):
        for rev, got in self.old.items():
            self.assertEqual(got["paths_in"], self.new["paths_in"], rev)
        self.assertEqual(self.new["paths_in"][self.dids[0]], ["pool", "block", "ru_direct", "direct"])   # the copy
        self.assertEqual(self.new["paths_in"][self.dids[1]], ["group:" + G, "block", "ru_direct", RU])   # «Дети»
        self.assertEqual(self.new["paths_in"][self.dids[2]], ["group:" + G, "block", "ru_direct", RU])   # his own

    def test_the_old_trees_keep_what_the_issue_wrote(self):
        g0 = self.doc["state"]["gateway"]
        for rev, got in self.old.items():
            g = got["state"]["gateway"]
            self.assertEqual(g["templates"], g0["templates"], rev)
            self.assertEqual([t["from_builtin"] for t in g["templates"]["items"] if t["id"] == self.copy_id],
                             ["b-ru-direct"], rev)
            self.assertEqual(g["ugroups"], g0["ugroups"], rev)
            for i in range(3):                      # П0 — the copy of a built-in one with grant (REV-3316-a4 П-5)
                u, u0 = model.find_user(got["state"], self.uids[i]), model.find_user(self.doc["state"], self.uids[i])
                self.assertEqual((u.get("cfg"), u.get("cfg_src")), (u0.get("cfg"), u0.get("cfg_src")), (rev, i))
            for i in range(3):
                dv, d0 = model.find_device(got["state"], self.dids[i]), model.find_device(self.doc["state"], self.dids[i])
                self.assertEqual((dv.get("cfg"), dv.get("access")), (d0.get("cfg"), d0.get("access")), (rev, i))


if __name__ == "__main__":
    unittest.main()
