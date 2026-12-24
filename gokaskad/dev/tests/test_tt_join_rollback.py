"""3.3.7.16 TrustTunnel, the joint — the rollback on two trees (SPEC-TT §7, §8 «стык»; the owner's rule 24.10): dev-16
at 75229ee3 (the tree of the lane before the one release; its version is still 3.3.7.15) and the released 3.3.7.15
(5b20118c), each in a process of its own running
``tests/tt_old_side.py``, on a node this version left with TrustTunnel (the inbound, a device with access «tt»,
``tt_down``, a key tt:// in the pool, a mark ``link``, ``identity.json``):

| | the old tree |
|---|---|
| ``model.validate`` before and after a write | no problem |
| the key tt:// in the pool (its parser 28; the parser 29 left on the disk) | ``unparsed``, no outbound, the rest as is |
| ``gw apply`` | passes; nothing of TrustTunnel in xray.json, nft, systemd |
| the subscription, an issue of WireGuard | as usual, no tt:// |
| «Ждут новых настроек» | no TrustTunnel (``link`` unknown, not a hard «MTU» of the lists either) |
| a write (``gw user add``) | the record, ``tt_down``, ``access``, the exit kept |
| the copy (``backup.collect``) | holds the record; the password only in secrets.json |

No git or no commit (a tarball) — skipped."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.fakes_gw import (norm_ru_plain, parser_source, strip_pipe_buffer_text, strip_xcount_marks,
                            strip_xray_fence, unseal_legs, unseal_legs_text,
                            unstage_outbound_mss_text, unstage_vless_mux_text)
from tests.test_tt_x1 import link_of

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REVS = ("75229ee3", "5b20118c")         # dev-16 (its version 3.3.7.15), the released 3.3.7.15
SIDE = "tests/tt_old_side.py"
_TMP = {}
RECORD = {"enabled": True, "port": 24443, "h3": True, "on443": False, "cert": "auto", "cert_mode": "self",
          "sni_label": "k7m2q9xa", "self_host": "t0123456789.invalid", "self_fp": "ab" * 32, "ver": "1.1.0"}


def tearDownModule():
    if _TMP.get("dir"):
        shutil.rmtree(_TMP["dir"], ignore_errors=True)


def _tmp():
    if not _TMP.get("dir"):
        _TMP["dir"] = tempfile.mkdtemp(prefix="k3-ttjoin-")
    return _TMP["dir"]


def tree(rev):
    """lib/, tests/ and install.sh of ``rev`` with the side copied in. SkipTest without git or the commit."""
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


def reissue_doc():
    """reissue.json as THIS version writes a mark ``link`` of TrustTunnel (gw/reissue.py, the joint С-5) — in a root of
    its own."""
    from unittest import mock
    from kaskad.gw import reissue
    root = os.path.join(_tmp(), "reissue-root")
    st = {"gateway": {"users": [{"id": "u-00000001", "name": "Мама"}],
                      "devices": [{"id": "d-00000001", "user": "u-00000001", "access": ["wg", "tt"]}]}}
    with mock.patch.dict(os.environ, {"KASKAD_ROOT": root}), mock.patch.object(reissue, "_now", lambda: 1700000000):
        reissue.mark("tt", ["d-00000001"], ["link"], True, st=st)
        with open(reissue.path(), encoding="utf-8") as f:
            return f.read()


def side(where, out, mode=""):
    io = os.path.join(_tmp(), "io-" + out)
    os.makedirs(io, exist_ok=True)
    with open(os.path.join(io, "in.json"), "w", encoding="utf-8") as f:
        json.dump({"link": link_of("own_domain_le"), "record": RECORD, "reissue": reissue_doc()}, f,
                  ensure_ascii=False)
    with open(os.path.join(io, "parser.py"), "w", encoding="utf-8") as f:
        f.write(parser_source())                                       # the parser 29 of this version
    env = dict(os.environ)
    env.pop("KASKAD_ROOT", None)
    env.pop("K3_TR_STRICT_LOG", None)                  # the strictness of the old texts is not under test here
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), TT_IO=io, TT_OUT=out,
               KASKAD_LANG="ru", TT_MODE=mode)
    p = subprocess.run([sys.executable, "-m", "unittest", "tests.tt_old_side"], cwd=where, env=env,
                       capture_output=True, text=True, timeout=600)
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    if p.returncode != 0 or not ran or "skipped" in p.stderr.splitlines()[-1]:
        raise AssertionError("side %s in %s:\n%s" % (out, where, p.stderr[-6000:]))
    with open(os.path.join(io, out + ".json"), encoding="utf-8") as f:
        return json.load(f)


class RollbackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = {rev: side(tree(rev), rev) for rev in REVS}

    def test_the_old_trees_live_with_what_trusttunnel_left(self):
        for rev, got in self.old.items():
            with self.subTest(rev=rev):
                self.assertEqual((got["validate"], got["validate2"]), ([], []))
                self.assertNotIn("tt", got["installed"])                   # the inbound is not seen
                for view in ("pool_own", "pool_29"):
                    tt = [r for r in got[view] if r[1] is not None]
                    # the key — refused as «unparsed» (its words in the pool: «неизвестный формат ключа»)
                    self.assertEqual(tt, [["bad", "неизвестный формат ключа", False]], (view, got[view]))
                    self.assertEqual(len(got[view]), 3, got[view])                          # VLESS, AmneziaWG, it
                    self.assertFalse(any(r[2] for r in got[view]), got[view])               # never in an outbound
                self.assertEqual((got["xray_tt"], got["nft_tt"], got["units_tt"]), ([], [], []))
                self.assertEqual((got["sub_ok"], got["sub_tt"], got["issue_ok"]), (True, False, True))
                self.assertEqual(got["reissue_tt"], [])
                self.assertEqual(got["kept"]["record"], RECORD)
                self.assertEqual((got["kept"]["tt_down"], got["kept"]["access"]), ({"at": 1700000000}, ["wg", "tt"]))
                self.assertEqual(got["kept"]["exit"], {"enabled": True, "name": "Рига TT"})
                self.assertEqual((got["export_tt"], got["export_secret"], got["identity_kept"]), (True, False, True))



class PlainByteForByteTest(unittest.TestCase):
    """A working node without TrustTunnel and without the shared 443 (SPEC-TT §8 «стык»: «байт в байт»): after the
    joint it is made of the same nft, xray.json and units, gives the same subscription and issue, the same status of
    the site — as at the base of the joint (4f629125: dev-17 with V6T and IP-2, both off)."""

    BASE = "4f629125"

    def test_the_same_node(self):
        new = side(REPO, "plain-new", "plain")
        old = side(tree(self.BASE), "plain-" + self.BASE, "plain")
        self.assertNotIn("tt", new["kinds"])
        self.assertTrue(new["nft"] and new["xray"] and new["units"] and new["issue"], new)     # a real node compared
        # the issuance window offers no TrustTunnel on a node without it (REV-3317-TT-join С-1, decision №1 of the
        # coordinator): its alternatives and hints are those of the base; only ``support.levels`` — the table of the
        # platform the window reads by the kind given (user.js), never shown as a protocol — knows the kind «tt»
        doc = json.loads(new["issue"])
        self.assertTrue(doc["alternatives"], doc)                                         # alternatives compared
        doc["support"]["levels"].pop("tt", None)
        new["issue"] = json.dumps(doc, sort_keys=True, ensure_ascii=False)
        old["issue"] = json.dumps(json.loads(old["issue"]), sort_keys=True, ensure_ascii=False)
        new["xray"], n = strip_xcount_marks(new["xray"])  # 3.3.7.23: the mark of the VLESS outbound with Vision (2e)
        self.assertEqual(n, 1)
        new["xray"], n = unstage_outbound_mss_text(new["xray"])  # 3.4.12: OUTBOUND_MSS = 1360
        self.assertEqual(n, 1)
        new["xray"], n = unstage_vless_mux_text(new["xray"])     # 3.4.12: VLESS XUDP mux
        self.assertEqual(n, 1)
        new["xray"], n = strip_pipe_buffer_text(new["xray"])  # 3.4.12: policy.levels["0"].bufferSize = 512
        self.assertEqual(n, 1)
        legs = unseal_legs(json.loads(new["xray"]))
        new["xray"], n = unseal_legs_text(new["xray"])    # 3.3.7.25 T-25: the AmneziaWG legs ForceIPv4 (seal_legs)
        self.assertEqual((n, legs >= 1), (legs, True))
        new["nft"], n = strip_xray_fence(new["nft"])      # 3.3.7.26 REV-26 U-1: the fence of xray's user (gw_out three
        self.assertEqual((n, strip_xray_fence(old["nft"])[1]), (5 * len(new["nft"]), 0))   # rules, gw_out6 two)
        new["nft"] = norm_ru_plain(new["nft"], singleton_leg=True)
        for k in sorted(set(new) | set(old)):
            self.assertEqual(new.get(k), old.get(k), k)


if __name__ == "__main__":
    unittest.main()
