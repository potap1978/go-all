"""V6T, test 13 (k3/handoff/SPEC-V6T-2026-11-02.md §10.2, §11; as SPEC-R4 §6.2 «Тесты на деревьях»): every field of V6T
(``gateway.v6`` whole, ``v6-exits.json``, ``leases6.json``) on the trees of the candidate 3.3.7.16 (dev-16 75229ee3)
and of the released 3.3.7.15 (5b20118c) — each in a process of its own running ``tests/s3317_v6_side.py``:

| | 3.3.7.15 / 3.3.7.16 / this version (``mid`` of another server) |
|---|---|
| ``model.validate``, ``gw apply`` with the fields | no problem, code 0 |
| ``gw_fwd6`` of the table | the same as before the fields (IPv6 of the tunnels still dropped) |
| ``gateway.v6`` after ``gw apply`` | kept as written (the old tree does not read it, nor drops it) |
| ``hooks.leases_for`` with ``leases6.json`` | the lease of IPv4 only — no session twice (Зм-4) |

No git or no commit (a tarball) — skipped."""

import unittest

from tests import test_3317_give_rollback as G

REV16, REV15 = G.REV16, G.REV15
SIDE = "tests/s3317_v6_side.py"


def side(where, out):
    import json
    import os
    import re
    import subprocess
    import sys
    io = os.path.join(G._tmp(), "io-v6")
    os.makedirs(io, exist_ok=True)
    env = dict(os.environ)
    env.pop("KASKAD_ROOT", None)
    if where != G.REPO:
        env.pop("K3_TR_STRICT_LOG", None)
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), S17V6_IO=io, S17V6_OUT=out,
               KASKAD_LANG="ru")
    p = subprocess.run([sys.executable, "-m", "unittest", "tests.s3317_v6_side"], cwd=where, env=env,
                       capture_output=True, text=True, timeout=600)
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    if p.returncode != 0 or not ran or "skipped" in p.stderr.splitlines()[-1]:
        raise AssertionError("side %s in %s:\n%s" % (out, where, p.stderr[-6000:]))
    with open(os.path.join(io, out + ".json"), encoding="utf-8") as f:
        return json.load(f)


def tree(rev):
    import os
    import shutil
    d = G.tree(rev)                                     # lib/, tests/, install.sh of ``rev`` (and the side of Ш1)
    shutil.copyfile(os.path.join(G.REPO, SIDE), os.path.join(d, SIDE))
    return d


def tearDownModule():
    G.tearDownModule()


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.got = {"new": side(G.REPO, "v6-new")}
        for rev in (REV16, REV15):
            cls.got[rev] = side(tree(rev), "v6-" + rev)

    def test_every_tree_reads_the_fields_without_an_error(self):
        from tests.s3317_v6_side import REC
        for rev, d in self.got.items():
            with self.subTest(rev):
                self.assertEqual((d["apply0"], d["apply1"], d["validate"]), (0, 0, ""))
                self.assertTrue(d["fwd0"])
                self.assertEqual(d["fwd1"], d["fwd0"])                       # IPv6 of the tunnels dropped as before
                self.assertEqual(d["kept"], REC)
                self.assertEqual(d["leases"], [d["lease4"]])                  # leases6.json is not a session


if __name__ == "__main__":
    unittest.main()
