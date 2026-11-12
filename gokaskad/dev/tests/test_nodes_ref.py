"""REL-3.3.7.19: the branch of goInstaller and the products of an exit node without ``--ref`` (the owner 11.11: the
series is published to the branches test, Kaskad takes the products from test). It follows the update branch of the
node — KASKAD_BRANCH of /etc/kaskad/config: «main» written → main, test / dev / any other → test; an explicit
``--ref`` wins. 3.3.7.21 (Н-98): none (no file, no line, an empty value) → test, never main — a clean install from test
had no line and its node took goInstaller of main (2.x, no gopack.sha256): E_PKG_CHECKSUM. The branch is said on the screen and written to the journal (``GW exit-node pkg … ref=…``)."""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import argparse
import os
import shutil
import tempfile
import unittest
from unittest import mock

from kaskad import paths, util
from kaskad.gw import cli_nodes
from kaskad.gw.nodes import flow
from kaskad.i18n import tr
from tests import nodes_world as nw
from tests.test_nodes_flow import FlowCase

def _sub(parser):
    return next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))


REPOS = ("anten-ka/goInstaller", "anten-ka/goamnezia_pro", "anten-ka/goVLESS")


def _write_config(text):
    p = paths.config()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


class DefaultRef(unittest.TestCase):
    """flow.default_ref — the three cases of the task and the edges of the settings file."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="kref-")
        self.addCleanup(shutil.rmtree, self.base, True)
        env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base})
        env.start()
        self.addCleanup(env.stop)

    def test_no_settings_file_is_test(self):
        """Н-98: no settings file — not main (Kaskad 3 is never on main without the line)."""
        self.assertFalse(os.path.exists(paths.config()))
        self.assertEqual(flow.default_ref(), "test")

    def test_main_written_is_main(self):
        for text in ('KASKAD_BRANCH="main"\n', "KASKAD_BRANCH=main\n", 'KASKAD_BRANCH=" main "\n'):
            _write_config(text)
            self.assertEqual(flow.default_ref(), "main", text)

    def test_none_is_test_never_main(self):
        """Н-98: the branch not written (no line, an empty value, other lines only) — test: the server of a clean install
        from test (install.sh of 3.3.7.21 wrote no line) builds the node from test, not from main (2.x)."""
        for text in ('KASKAD_BRANCH=""\n', "KASKAD_BRANCH=\n", 'BOT_TOKEN="x"\n', 'KASKAD_BRANCH="  "\n', "",
                     '# KASKAD_BRANCH="main"\n'):
            _write_config(text)
            self.assertEqual(flow.default_ref(), "test", repr(text))

    def test_test_dev_and_other_are_test(self):
        for text in ('KASKAD_BRANCH="test"\n', 'KASKAD_BRANCH="dev"\n', "KASKAD_BRANCH=dev\n",
                     'KASKAD_BRANCH="k3"\n', 'GITHUB_PAT="x"\nKASKAD_BRANCH="dev-19"\n'):
            _write_config(text)
            self.assertEqual(flow.default_ref(), "test", text)

    def test_help_of_the_flag(self):
        """The help of ``--ref`` (RU and EN) says the default by the update branch; the flag itself as before."""
        for lang in ("ru", "en"):
            text = tr("gw_nodes.help.ref", lang)
            for word in ("main → main", "test", "dev", "Kaskad"):
                self.assertIn(word, text, lang)
            self.assertIn({"ru": "не записана → test", "en": "none → test"}[lang], text)     # Н-98
        p = argparse.ArgumentParser()
        cli_nodes.register(p.add_subparsers())
        add = _sub(_sub(p).choices["exit-node"]).choices["add"]
        ref = next(a for a in add._actions if "--ref" in a.option_strings)
        self.assertEqual((ref.default, tuple(ref.choices), ref.help),
                         (None, ("main", "dev", "test"), tr("gw_nodes.help.ref")))
        self.assertIsNone(add.parse_args([]).ref)


class AddRef(FlowCase):
    """The whole ``add``: the commits of goInstaller and of the product are asked from the branch chosen."""

    def _commits(self):
        out = []
        for url, _k in self.w.net.urls:
            for repo in REPOS:
                pre = "https://api.github.com/repos/%s/commits/" % repo
                if url.startswith(pre):
                    out.append((repo, url[len(pre):]))
        return out

    def _journal(self):
        return [ln for ln in (util.read_text(paths.log()) or "").splitlines() if "GW exit-node pkg" in ln]

    def _check(self, want, ui, res):
        got = self._commits()
        self.assertEqual(sorted(set(r for r, _b in got)), ["anten-ka/goInstaller", "anten-ka/goamnezia_pro"])
        self.assertEqual(set(b for _r, b in got), {want})
        self.assertIn(tr("gw_nodes.ui.pkg", ref=want), ui.said)
        jr = self._journal()
        self.assertEqual(len(jr), 1)
        self.assertIn("ref=%s" % want, jr[0])
        self.assertIn("iid=%s" % res["iid"], jr[0])

    def test_no_settings_test(self):
        """Н-98: a clean install from test had no KASKAD_BRANCH — its node is built from test, not main."""
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("test", ui, res)

    def test_empty_branch_takes_test(self):
        _write_config('KASKAD_LANG="ru"\nKASKAD_BRANCH=""\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("test", ui, res)

    def test_dev_node_takes_test(self):
        _write_config('KASKAD_BRANCH="dev"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("test", ui, res)

    def test_test_node_takes_test(self):
        _write_config('KASKAD_BRANCH="test"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("test", ui, res)

    def test_main_node_takes_main(self):
        _write_config('KASKAD_BRANCH="main"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("main", ui, res)

    def test_explicit_ref_wins(self):
        _write_config('KASKAD_BRANCH="test"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(ref="main"), ui, follow=False)
        self._check("main", ui, res)

    def test_explicit_dev_on_a_main_node(self):
        _write_config('KASKAD_BRANCH=""\n')
        ui = nw.ui()
        res = flow.add(nw.opts(ref="dev"), ui, follow=False)
        self._check("dev", ui, res)


if __name__ == "__main__":
    unittest.main()
