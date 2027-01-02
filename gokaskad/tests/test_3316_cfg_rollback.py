"""3.3.7.16 Ф2, the rollback (the owner's rule 24.10; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф2 «Откат», «Тесты» (3),
(4), (12)): a state with the levels of the path (``templates``, ``ugroups[].path``/``cfg``, ``users[]/devices[].cfg``,
``cfg_src``, ``cfg_warn``) compiled by this version, on the trees of the released 3.3.7.15 (5b20118c) and 3.3.7.13
(bc541e29) — each in a process of its own running ``tests/u16_old_side.py``:

| | 3.3.7.15 / 3.3.7.13 | this version |
|---|---|---|
| ``validate`` before and after the writes; of 60 random compiled states | no problem | no problem |
| the path of each device (``route_of``, ``profile_of``, ``ru_via_of``) | the same as this version reads | — |
| the keys of the levels after ``gw user add``, a pause, a route, ``gw user del`` | kept byte for byte | — |
| the route an old tree set for a user of a template, read back here | — | «своё» + a journal line |

No git or no commit (a tarball) — skipped."""

import copy
import random
import unittest

from kaskad import paths, state
from kaskad.gw import cfg, model, ops
from tests import test_3316_ugroups_rollback as R1
from tests.gw import test_3316_cfg as C
from tests.gw.test_3316_cfg import G, RU, T1, UG1, group, path, tpl, world
from tests.helpers import RootCase


def tearDownModule():
    R1.tearDownModule()


def start():
    """П0 — a template (``ru_direct`` + RU), П1 — a group of users with its path, П2 — a broken template (block +
    ``cfg_warn``); «Гость» (a member without devices) will be deleted by the side, П0 paused and given the route
    «block» by it."""
    st, u, d = world()
    guest = model.add_user(st, "Гость")["id"]
    st["gateway"]["rf_consent"] = {"at": "2026-11-01T00:00:00Z", "via": "panel", "orgs": ["meta", "fbk"]}
    model.set_rules_conf(st, default="ru_direct")
    tpl(st, T1, path(via="pool", fail="block", rules="ru_direct", ru_via=RU), name="Семья", limits={"gb": 5})
    tpl(st, "t-000003", path(via="group:g-999999"), name="Битый")
    model.find_user(st, u[0])["cfg"] = {"path": {"tpl": T1}, "sub": {"tpl": T1}}
    group(st, UG1, [u[1], guest], path(via="group:" + G), name="Дети")
    model.find_user(st, u[2])["cfg"] = {"path": {"tpl": "t-000003"}}
    cfg.compile(st, [], {})
    assert st["gateway"]["cfg_warn"] and model.find_user(st, u[0])["cfg_src"]
    rnd = random.Random(1316)
    gen = C.RandomStatesTest("test_total_valid_idempotent")     # the module, not the class: not run twice
    more = []
    for _ in range(60):
        s = gen.rand_state(rnd)
        cfg.compile(s, [], {"abroad": ["e-00000000cd"], "ru": ["e-00000000ab"]})
        more.append(s)
    return {"state": st, "del": guest, "pause": u[0], "more": more}, u, d


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, cls.uids, cls.dids = start()
        cls.new = R1.side(R1.REPO, "cfg-new", cls.doc)
        cls.old = {rev: R1.side(R1.tree(rev), "cfg-" + rev, cls.doc) for rev in (R1.REV15, R1.REV13)}

    def test_validate_everywhere(self):
        for rev, got in list(self.old.items()) + [("new", self.new)]:
            self.assertEqual((got["validate_in"], got["validate_out"]), ([], []), rev)
            self.assertEqual(got["validate_more"], [[]] * len(self.doc["more"]), rev)

    def test_the_old_trees_read_the_same_path(self):
        """(3) ``route_of``/``profile_of``/``ru_via_of`` of every device — the same on 3.3.7.15, 3.3.7.13 and here."""
        for rev, got in self.old.items():
            self.assertEqual(got["paths_in"], self.new["paths_in"], rev)
        p0 = self.new["paths_in"][self.dids[0]]
        self.assertEqual(p0, ["pool", "block", "ru_direct", RU])
        self.assertEqual(self.new["paths_in"][self.dids[2]][:2], ["block", "block"])        # the broken template

    def test_the_old_trees_keep_the_levels(self):
        g0 = self.doc["state"]["gateway"]
        for rev, got in self.old.items():
            g = got["state"]["gateway"]
            for key in ("templates", "cfg_warn"):
                self.assertEqual(g[key], g0[key], (rev, key))
            self.assertEqual(g["ugroups"], g0["ugroups"], rev)        # the uid of the deleted «Гость» left in it too
            for uid in (self.uids[0], self.uids[2]):
                u, u0 = model.find_user(got["state"], uid), model.find_user(self.doc["state"], uid)
                self.assertEqual((u["cfg"], u["cfg_src"]), (u0["cfg"], u0["cfg_src"]), (rev, uid))

    def test_a_route_set_by_an_old_tree_is_own_here(self):
        """(4) the old tree gave П0 (a user of the template) the route «block»: read back here — «своё», the pair still
        of the template, a journal line; a second write changes nothing more."""
        for rev, got in self.old.items():
            with self.subTest(rev=rev):
                case = _Again("write")
                case.st = copy.deepcopy(got["state"])
                case.uid = self.uids[0]
                res = unittest.TestResult()
                case.run(res)
                self.assertEqual(res.failures + res.errors, [], rev)


class _Again(RootCase):
    st = None
    uid = None

    def write(self):                        # not «test_…»: run only from RollbackTest, never by the loader
        state.save(self.st)
        ops.user_add(None, "Ещё один")
        st = state.load()
        u = model.find_user(st, self.uid)
        self.assertEqual(u["route"], {"via": "block", "fail": "block"})
        self.assertNotIn("route", u["cfg_src"])
        self.assertEqual(u["cfg_src"]["ru"]["src"], "tpl:" + T1)
        with open(paths.log(), encoding="utf-8") as f:
            self.assertIn("изменено в обход уровней — теперь своё", f.read())
        ops.user_add(None, "И ещё")
        again = state.load()
        self.assertEqual(model.find_user(again, self.uid), u)
        self.assertEqual(again["gateway"]["templates"], st["gateway"]["templates"])


if __name__ == "__main__":
    unittest.main()
