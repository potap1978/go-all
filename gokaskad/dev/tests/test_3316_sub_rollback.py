"""3.3.7.16 Ф9, the rollback (the owner's rule 24.10; handoff/SPEC-R2-3316-2026-10-30.md §4 Ф9 «Откат», «Тесты»: «дерево
3.3.7.15 на state с рецептами отдаёт тело без рецепта»): the recipes of the subscription on the trees of the released
3.3.7.15 (5b20118c) and 3.3.7.13 (bc541e29) — each in a process of its own running ``tests/s16_old_side.py`` (the same
file in every tree):

| | 3.3.7.15 / 3.3.7.13 with recipes in state.json | this version |
|---|---|---|
| ``model.validate`` before and after a write | no problem | no problem |
| the body of the subscription | as without the recipes, byte for byte | by the recipe |
| ``templates``, ``ugroups``, ``users[].cfg``, ``devices[].cfg`` after ``gw user add`` | kept as written | kept |

No git or no commit (a tarball) — skipped."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV15, REV13 = "5b20118c", "bc541e29"
SIDE = "tests/s16_old_side.py"
_TMP = {}

DOC = {
    "templates": {"items": [
        {"id": "t-a1b2c3", "name": "Сначала WireGuard",
         "sections": {"sub": {"v": 1, "title": "Семья", "rows": [{"kind": "wg", "addr": "main"},
                                                                 {"kind": "awg2", "addr": "main"}]},
                      "filter": {"block": ["ads"]}}}]},
    "ugroups": {"items": [{"id": "ug-a1b2c3", "name": "Семья", "users": ["u-00000001"],
                           "cfg": {"sub": {"tpl": "t-a1b2c3"}}}]},
    "user": {"sub": {"own": {"v": 1, "title": "Мамина", "rows": [
        {"kind": "wg", "addr": "main"}, {"kind": "vless", "addr": "a2", "name": "{user}"},
        {"kind": "awg2", "addr": "main"}]}}},
    "device": {"sub": {"own": {"v": 1, "rows": [{"kind": "awg2", "addr": "main"}]}}},     # a later version (Сн7)
}


def tearDownModule():
    if _TMP.get("dir"):
        shutil.rmtree(_TMP["dir"], ignore_errors=True)


def _tmp():
    if not _TMP.get("dir"):
        _TMP["dir"] = tempfile.mkdtemp(prefix="k3-s16-")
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
    arc = subprocess.run(["git", "-C", REPO, "archive", rev, "lib", "tests", "install.sh"], capture_output=True,
                         timeout=120)
    if arc.returncode != 0:
        raise unittest.SkipTest("git archive %s: %s" % (rev, arc.stderr[-300:]))
    subprocess.run(["tar", "-x", "-C", d + ".part"], input=arc.stdout, check=True, timeout=120)
    shutil.copyfile(os.path.join(REPO, SIDE), os.path.join(d + ".part", SIDE))
    os.rename(d + ".part", d)
    return d


def side(where, out):
    io = os.path.join(_tmp(), "io-" + out)
    os.makedirs(io, exist_ok=True)
    with open(os.path.join(io, "in.json"), "w", encoding="utf-8") as f:
        json.dump(DOC, f, ensure_ascii=False)
    env = dict(os.environ)
    env.pop("KASKAD_ROOT", None)
    if where != REPO:
        env.pop("K3_TR_STRICT_LOG", None)          # the strictness of the old texts is not under test here
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), S16_IO=io, S16_OUT=out,
               KASKAD_LANG="ru")
    p = subprocess.run([sys.executable, "-m", "unittest", "tests.s16_old_side"], cwd=where, env=env,
                       capture_output=True, text=True, timeout=600)
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    if p.returncode != 0 or not ran or "skipped" in p.stderr.splitlines()[-1]:
        raise AssertionError("side %s in %s:\n%s" % (out, where, p.stderr[-6000:]))
    with open(os.path.join(io, out + ".json"), encoding="utf-8") as f:
        return json.load(f)


def names(links):
    return [urllib.parse.unquote(l.rpartition("#")[2]) for l in links]


def old_brand(links):
    """3.3.7.26 renamed the brand of the names in the apps (goKaskad PRO → goKaskad K-3, owner 15.11): an old tree
    gives the same lines with the old brand."""
    return [l.replace("goKaskad%20K-3", "goKaskad%20PRO") for l in links]


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.new = side(REPO, "new")
        cls.old = {rev: side(tree(rev), rev) for rev in (REV15, REV13)}

    def test_this_version_reads_the_recipe(self):
        got = self.new
        self.assertEqual((got["validate"], got["validate2"]), ([], []))
        self.assertEqual(names(got["sub0"]), ["goKaskad K-3 · AmneziaWG 2.0 · Телефон", "goKaskad K-3 · WireGuard · Телефон",
                                              "goKaskad K-3 · WireGuard · Ноутбук"])
        # the user's own recipe [wg, (vless of «a2» — a later version: skipped), awg2]; the device's own — not acting
        self.assertEqual(names(got["sub1"]), ["goKaskad K-3 · WireGuard · Телефон", "goKaskad K-3 · AmneziaWG 2.0 · Телефон",
                                              "goKaskad K-3 · WireGuard · Ноутбук"])
        self.assertEqual(got["sub2"], got["sub1"])
        self.assertEqual(got["kept"], DOC)

    def test_the_old_trees_give_the_body_without_the_recipe_and_keep_it(self):
        for rev, got in self.old.items():
            with self.subTest(rev=rev):
                self.assertEqual((got["validate"], got["validate2"]), ([], []))
                self.assertEqual(len(got["sub0"]), 3)
                self.assertEqual(got["sub1"], got["sub0"])                     # the recipe is not read
                self.assertEqual(got["sub2"], got["sub0"])
                self.assertEqual(got["kept"], DOC)                             # a write of the old tree keeps it
                self.assertEqual(got["sub0"], old_brand(self.new["sub0"]))     # the same body as here without one


if __name__ == "__main__":
    unittest.main()
