"""3.3.7.16 Ф1, the rollback (the owner's rule 24.10; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф1 «Откат», «Тесты»):
``gateway.ugroups`` on the trees of the released 3.3.7.15 (5b20118c) and 3.3.7.13 (bc541e29) — each in a process of
its own running ``tests/u16_old_side.py`` (the same file in every tree):

| | 3.3.7.15 / 3.3.7.13 with ``ugroups`` in state.json | this version |
|---|---|---|
| ``model.validate`` before and after the writes | no problem | no problem |
| ``ugroups`` after ``gw user add``, a pause, a route, ``gw user del`` | kept as it was, the deleted uid left in it | kept, the uid gone |
| the fields of a later version (``paused``, ``held``, ``note``) | kept | kept |
| the state of the old tree read back here | ``ugroups.load`` drops the uid; the next write of any kind writes it so | — |

No git or no commit (a tarball) — skipped."""

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from kaskad import state
from kaskad.gw import model, ops, ugroups
from tests.helpers import RootCase

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV15, REV13 = "5b20118c", "bc541e29"
SIDE = "tests/u16_old_side.py"
_TMP = {}


def tearDownModule():
    if _TMP.get("dir"):
        shutil.rmtree(_TMP["dir"], ignore_errors=True)


def _tmp():
    if not _TMP.get("dir"):
        _TMP["dir"] = tempfile.mkdtemp(prefix="k3-u16-")
    return _TMP["dir"]


def tree(rev):
    """lib/ and tests/ of ``rev`` with the side copied in. SkipTest without git or the commit."""
    d = os.path.join(_tmp(), rev)
    if os.path.isdir(d):
        return d
    try:
        ok = subprocess.run(["git", "-C", REPO, "cat-file", "-e", rev + "^{commit}"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if ok.returncode != 0:
        raise unittest.SkipTest("no commit %s" % rev)
    os.makedirs(d + ".part")
    arc = subprocess.run(["git", "-C", REPO, "archive", rev, "lib", "tests"], capture_output=True, timeout=120)
    if arc.returncode != 0:
        raise unittest.SkipTest("git archive %s: %s" % (rev, arc.stderr[-300:]))
    subprocess.run(["tar", "-x", "-C", d + ".part"], input=arc.stdout, check=True, timeout=120)
    shutil.copyfile(os.path.join(REPO, SIDE), os.path.join(d + ".part", SIDE))
    os.rename(d + ".part", d)
    return d


def side(where, out, doc):
    io = os.path.join(_tmp(), "io-" + out)
    os.makedirs(io, exist_ok=True)
    with open(os.path.join(io, "in.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    env = dict(os.environ)
    env.pop("KASKAD_ROOT", None)
    if where != REPO:
        env.pop("K3_TR_STRICT_LOG", None)          # the strictness of the old texts is not under test here
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), U16_IO=io, U16_OUT=out,
               KASKAD_LANG="ru")
    p = subprocess.run([sys.executable, "-m", "unittest", "tests.u16_old_side"], cwd=where, env=env,
                       capture_output=True, text=True, timeout=600)
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    if p.returncode != 0 or not ran or "skipped" in p.stderr.splitlines()[-1]:
        raise AssertionError("side %s in %s:\n%s" % (out, where, p.stderr[-6000:]))
    with open(os.path.join(io, out + ".json"), encoding="utf-8") as f:
        return json.load(f)


def start():
    """A state of 3.3.7.16: three users in two groups (one item with the fields of a later version)."""
    st = state.empty()
    a, b, c = (model.add_user(st, n)["id"] for n in ("Мама", "Папа", "Сын"))
    model.add_device(st, c, "Телефон", access=("wg",))
    g1, _ = ugroups.add(st, "Семья", [a, b])
    g2, _ = ugroups.add(st, "Дети", [c])
    g = st["gateway"]["ugroups"]["items"][1]
    g.update(paused=True, held=[c], note="заметка")
    return {"state": st, "del": a, "pause": c}, (a, b, c), (g1["id"], g2["id"])


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc, cls.uids, cls.gids = start()
        cls.new = side(REPO, "new", cls.doc)
        cls.old = {rev: side(tree(rev), rev, cls.doc) for rev in (REV15, REV13)}

    def test_this_version(self):
        a, b, c = self.uids
        st = self.new["state"]
        self.assertEqual((self.new["validate_in"], self.new["validate_out"]), ([], []))
        items = st["gateway"]["ugroups"]["items"]
        self.assertEqual([it["users"] for it in items], [[b], [c]])
        self.assertEqual({k: items[1][k] for k in ("paused", "held", "note")},
                         {"paused": True, "held": [c], "note": "заметка"})
        self.assertIs(model.find_user(st, c)["enabled"], False)          # the pause of one user — as before

    def test_the_old_trees_keep_the_groups(self):
        a, b, c = self.uids
        for rev, got in self.old.items():
            st = got["state"]
            self.assertEqual((got["validate_in"], got["validate_out"]), ([], []), rev)
            self.assertEqual(st["gateway"]["ugroups"], self.doc["state"]["gateway"]["ugroups"], rev)   # as it was
            self.assertIsNone(model.find_user(st, a), rev)
            self.assertEqual(model.find_user(st, c)["route"]["via"], "block", rev)

    def test_the_state_of_an_old_tree_read_back(self):
        a, b, c = self.uids
        for rev, got in self.old.items():
            st = got["state"]
            self.assertEqual([g["users"] for g in ugroups.load(st)], [[b], [c]], rev)      # the uid left: dropped
            self.assertEqual(model.validate(st), [], rev)
            with self.subTest(rev=rev):
                case = _Again("write")
                case.st = copy.deepcopy(st)
                res = unittest.TestResult()
                case.run(res)
                self.assertEqual(res.failures + res.errors, [], rev)


class _Again(RootCase):
    """The state an old tree left, written once by this version: the uid of the deleted user goes from the file."""
    st = None

    def write(self):                        # not «test_…»: run only from RollbackTest, never by the loader
        state.save(self.st)
        ops.user_add(None, "Ещё один")
        items = state.load()["gateway"]["ugroups"]["items"]
        self.assertEqual([len(it["users"]) for it in items], [1, 1])
        self.assertTrue(items[1]["paused"])


if __name__ == "__main__":
    unittest.main()
