"""3.3.7.17 Ш1, the rollback (the owner's rule 24.10; SPEC-R4 §6.2 «Тесты на деревьях»): every key of the give by
addresses (``give.mode``, ``give.v6``, IPv4 and IPv6 elements, ``nums``, ``cfg.addr`` of the levels) on the trees of
the candidate 3.3.7.16 (dev-16 75229ee3) and the released 3.3.7.15 (5b20118c) — each in a process of its own running
``tests/s3317_give_side.py`` (the same file in every tree):

| | 3.3.7.15 / 3.3.7.16 with the keys | this version |
|---|---|---|
| ``model.validate``, ``gw apply``, ``gw addresses --json`` | no error | no error |
| the subscription | as without the keys + the IPv6 line, no line on B | the same as 3.3.7.16 (the body is Ш4's) |
| ``gw addresses give6 off``, ``in --all`` of that version | the IPv4 elements, ``mode``, ``v6``, ``nums``, ``cfg.addr`` kept | — |

No git or no commit (a tarball) — skipped."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV16, REV15 = "75229ee3", "5b20118c"
SIDE = "tests/s3317_give_side.py"
A_IP, B_IP, X6 = "85.143.0.20", "85.143.0.10", "2001:db8:10::5"
_TMP = {}


def tearDownModule():
    if _TMP.get("dir"):
        shutil.rmtree(_TMP["dir"], ignore_errors=True)


def _tmp():
    if not _TMP.get("dir"):
        _TMP["dir"] = tempfile.mkdtemp(prefix="k3-3317-give-")
    return _TMP["dir"]


def tree(rev):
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
    io = os.path.join(_tmp(), "io")
    os.makedirs(io, exist_ok=True)
    env = dict(os.environ)
    env.pop("KASKAD_ROOT", None)
    if where != REPO:
        env.pop("K3_TR_STRICT_LOG", None)
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), S17_IO=io, S17_OUT=out,
               KASKAD_LANG="ru")
    p = subprocess.run([sys.executable, "-m", "unittest", "tests.s3317_give_side"], cwd=where, env=env,
                       capture_output=True, text=True, timeout=900)
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    if p.returncode != 0 or not ran or "skipped" in p.stderr.splitlines()[-1]:
        raise AssertionError("side %s in %s:\n%s" % (out, where, p.stderr[-6000:]))
    with open(os.path.join(io, out + ".json"), encoding="utf-8") as f:
        return json.load(f)


def on(links, ip):
    """The lines of ``links`` that name ``ip`` (a link ``@ip:`` / ``@[ip]:``, a .conf ``Endpoint = ip:``)."""
    import base64
    out = []
    for line in links or []:
        body = line
        if line.startswith("amneziawg://"):
            tok = line[len("amneziawg://"):].partition("#")[0]
            body = base64.urlsafe_b64decode(tok + "=" * (-len(tok) % 4)).decode("utf-8", "replace")
        if ("%s:" % ip) in body or ("[%s]" % ip) in body:
            out.append(line)
    return out


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.new = side(REPO, "new")
        cls.old = {rev: side(tree(rev), rev) for rev in (REV16, REV15)}

    def test_every_tree_reads_the_keys_without_an_error(self):
        for rev, d in list(self.old.items()) + [("new", self.new)]:
            with self.subTest(rev):
                self.assertEqual((d["host"], d["apply0"], d["apply1"], d["validate"], d["page_rc"], d["page_ok"]),
                                 (0, 0, 0, "", 0, True))
                self.assertTrue(d["null"])
                if rev == "new":                                                # Ш4: the pin n:2 — B, «v6 off»
                    self.assertTrue(on(d["sub1"], B_IP))
                    self.assertEqual(on(d["sub1"], X6), [])
                    continue
                self.assertEqual(on(d["sub1"], B_IP), [])                       # an old tree: never a line on B
                self.assertTrue(on(d["sub1"], X6))                              # the IPv6 line of 3.3.7.15

    def test_this_version_gives_the_body_of_3_3_7_16(self):
        """Without the keys — the body of 3.3.7.16 byte for byte. With them (Ш4, SPEC-R4 §4.2–4.3): every IPv4 line of
        3.3.7.16 on B (the pin n:2 of the users), the IPv6 lines gone (``v6 = off`` of the devices)."""
        # 3.3.7.26: the brand of the names in the apps is goKaskad K-3 (was goKaskad PRO) — the rest byte for byte
        self.assertEqual([l.replace("goKaskad%20K-3", "goKaskad%20PRO") for l in self.new["null"]], self.old[REV16]["null"])
        old4 = [l for l in self.old[REV16]["sub1"] if not on([l], X6)]
        self.assertEqual(len(self.new["sub1"]), len(old4))
        self.assertEqual(on(self.new["sub1"], B_IP), self.new["sub1"])

    def test_the_old_writers_keep_the_keys(self):
        for rev, d in self.old.items():
            with self.subTest(rev):
                k0, k1, k2 = d["kept0"], d["kept1"], d["kept2"]
                self.assertEqual(k0["give"]["mode"], "mix")
                self.assertEqual((k1["give"]["mode"], k1["give"]["v6"]), ("mix", "on"))   # give6 off: kept
                self.assertEqual(k1["give"]["items"], [{"ip": A_IP, "n": 1}, {"ip": B_IP, "n": 2}])
                self.assertEqual((k1["nums"], k1["cfg"]), (k0["nums"], k0["cfg"]))
                self.assertTrue([c for _id, c in k0["cfg"] if c and "addr" in c])
                self.assertEqual((k2["give"], k2["nums"], k2["cfg"]), (k1["give"], k1["nums"], k1["cfg"]))
                self.assertEqual((d["give6_off"], d["in_all"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
