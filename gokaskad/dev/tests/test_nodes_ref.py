"""REL-3.3.7.19 / fork adaptation: the branch of goInstaller and the products of an exit node without ``--ref``.
Upstream published the new series in the ``test`` branch of three private product repositories, so its Kaskad took
``test`` for every update branch but ``main``. The fork publishes the whole series in the public monorepo
``potap1978/go-all``: the gopack contracts are in ``main`` (root, goamnezia/, govless/), there is no ``test`` branch
and no ``*/test`` subdirectory. Therefore ``default_ref()`` is always ``main`` here, independently of the update
branch (``KASKAD_BRANCH=dev`` only selects ``gokaskad/dev/install.sh``). An explicit ``--ref`` still wins.
The branch is said on the screen and written to the journal (``GW exit-node pkg … ref=…``)."""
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


REPOS = ("potap1978/go-all",)


def _write_config(text):
    p = paths.config()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


class DefaultRef(unittest.TestCase):
    """flow.default_ref — every state of the settings file gives the monorepo's main."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="kref-")
        self.addCleanup(shutil.rmtree, self.base, True)
        env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base})
        env.start()
        self.addCleanup(env.stop)

    def test_no_settings_file_is_main(self):
        self.assertFalse(os.path.exists(paths.config()))
        self.assertEqual(flow.default_ref(), "main")

    def test_main_written_is_main(self):
        for text in ('KASKAD_BRANCH="main"\n', "KASKAD_BRANCH=main\n", 'KASKAD_BRANCH=" main "\n'):
            _write_config(text)
            self.assertEqual(flow.default_ref(), "main", text)

    def test_empty_branch_is_main(self):
        for text in ('KASKAD_BRANCH=""\n', "KASKAD_BRANCH=\n", 'BOT_TOKEN="x"\n', 'KASKAD_BRANCH="  "\n', "",
                     '# KASKAD_BRANCH="main"\n'):
            _write_config(text)
            self.assertEqual(flow.default_ref(), "main", repr(text))

    def test_test_dev_and_other_are_main(self):
        for text in ('KASKAD_BRANCH="test"\n', 'KASKAD_BRANCH="dev"\n', "KASKAD_BRANCH=dev\n",
                     'KASKAD_BRANCH="k3"\n', 'GITHUB_PAT="x"\nKASKAD_BRANCH="dev-19"\n'):
            _write_config(text)
            self.assertEqual(flow.default_ref(), "main", text)

    def test_help_of_the_flag(self):
        """The help of ``--ref`` (RU and EN) names the monorepo and its default; the flag itself as before."""
        for lang in ("ru", "en"):
            text = tr("gw_nodes.help.ref", lang)
            for word in ("main", "potap1978/go-all", "Kaskad", "--ref"):
                self.assertIn(word, text, lang)
            self.assertIn({"ru": "без флага — main", "en": "without the flag — main"}[lang], text)
            self.assertIn({"ru": "ветка обновлений goKaskad на продукты не влияет",
                           "en": "the update branch of goKaskad does not affect the products"}[lang], text)
        p = argparse.ArgumentParser()
        cli_nodes.register(p.add_subparsers())
        add = _sub(_sub(p).choices["exit-node"]).choices["add"]
        ref = next(a for a in add._actions if "--ref" in a.option_strings)
        self.assertEqual((ref.default, tuple(ref.choices), ref.help),
                         (None, ("main", "dev", "test"), tr("gw_nodes.help.ref")))
        self.assertIsNone(add.parse_args([]).ref)


class AddRef(FlowCase):
    """The whole ``add``: the commits of goInstaller and of the product are asked from the monorepo's main."""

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
        self.assertEqual(sorted(set(r for r, _b in got)), ["potap1978/go-all"])
        self.assertEqual(set(b for _r, b in got), {want})
        self.assertIn(tr("gw_nodes.ui.pkg", ref=want), ui.said)
        jr = self._journal()
        self.assertEqual(len(jr), 1)
        self.assertIn("ref=%s" % want, jr[0])
        self.assertIn("iid=%s" % res["iid"], jr[0])

    def test_no_settings_takes_main(self):
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("main", ui, res)

    def test_empty_branch_takes_main(self):
        _write_config('KASKAD_LANG="ru"\nKASKAD_BRANCH=""\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("main", ui, res)

    def test_dev_node_takes_main(self):
        _write_config('KASKAD_BRANCH="dev"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("main", ui, res)

    def test_test_node_takes_main(self):
        _write_config('KASKAD_BRANCH="test"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("main", ui, res)

    def test_main_node_takes_main(self):
        _write_config('KASKAD_BRANCH="main"\n')
        ui = nw.ui()
        res = flow.add(nw.opts(), ui, follow=False)
        self._check("main", ui, res)

    def test_web_button_takes_main(self):
        """The panel sends no ref (as upstream does) — the button takes the monorepo's main too."""
        from kaskad.gw.nodes import web
        button = web._opts({"host": nw.HOST, "port": 22, "auth": "password", "lang": "ru"})
        self.assertIsNone(button["ref"])
        ui = nw.ui()
        res = flow.add(dict(nw.opts(), ref=button["ref"]), ui, follow=False)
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
