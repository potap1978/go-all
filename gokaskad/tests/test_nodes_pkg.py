"""The package of a node (SPEC-exit-node-install-key К5, К0 п. 1, 5): the components by their ``gopack.sha256``, the
GitHub key only for the repositories of the series, the site of the masquerade from the product's
``templates_catalog.json`` — cleaned, with ``.template-id``, ids longer than 64 never offered; the manifest is what
the mediator takes."""

import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest
from unittest import mock

from kaskad.gw.nodes import agent, kik, pkg
from tests import nodes_world as nw

IID = "2b9e4d7a1c6f3058"


def untar(data):
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for m in tf:
            out[m.name] = tf.extractfile(m).read() if m.isreg() else None
    return out


class PkgCase(unittest.TestCase):

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="kn-pkg-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.net = nw.FakeNet(os.path.join(self.base, "sc.json"))

    def plan(self, products=("goamnezia",)):
        refs = dict((n, "main") for n in ("goinstaller",) + tuple(products))
        return pkg.plan(list(products), refs, nw.GH_KEY, self.net), refs


class Components(PkgCase):

    def test_v2_like_package(self):
        pl, refs = self.plan(("goamnezia", "govless"))
        prods = [nw.ga(IID, families=(4, 6)), nw.gv(IID, families=(4, 6))]
        for p in prods:
            p["version"] = pl["versions"][p["id"]]
        shield = {"scan": True, "vk": True, "allow": ["198.51.100.7"]}
        out = os.path.join(self.base, "out")
        built = pkg.build(pl, prods, shield, IID, 1794312000, refs, out, self.net)
        with open(out + "/manifest.json", "rb") as f:
            raw = f.read()
        m = json.loads(raw)
        self.assertEqual(raw, kik.canon(m))
        self.assertEqual(built["manifest_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertTrue(agent.manifest_ok(m, IID))
        self.assertEqual([c["name"] for c in m["components"]],
                         ["goinstaller", "goamnezia", "govless", "govless-xui", "shield-lists", "site-template"])
        for c in m["components"]:
            with open(os.path.join(out, c["file"]), "rb") as f:
                data = f.read()
            self.assertEqual((len(data), hashlib.sha256(data).hexdigest()), (c["size"], c["sha256"]))
            files = untar(data)
            self.assertFalse([p for p in files if p.startswith("/") or ".." in p.split("/")])
            if c["name"] == "goamnezia":
                self.assertNotIn("README.md", files)                   # not listed in gopack.sha256
                self.assertIn("gopack.sha256", files)
        self.assertEqual(nw.mode_of(out), 0o700)
        self.assertEqual(nw.mode_of(out + "/manifest.json"), 0o600)
        # ключ, если он есть, идёт только в публичный монорепозиторий (FakeNet ругается на любой другой адрес)
        self.assertTrue(all(url.startswith("https://api.github.com/repos/%s/" % pkg.REPO) for url, k in self.net.urls if k))

    def test_tampered_file_refused(self):
        self.net.repos[pkg.REPO]["goamnezia/lib/a.sh"] = b"echo evil\n"
        pl, refs = self.plan()                                         # the sums are checked on the build
        with self.assertRaises(pkg.PkgError) as cm:
            pkg.sums_files(pl["trees"]["goamnezia"], "goamnezia")
        self.assertEqual(cm.exception.code, "E_PKG_CHECKSUM")

    def test_sums_list_with_dotdot_refused(self):
        tree = {"gopack.sha256": (("%s  ../x\n" % hashlib.sha256(b"x").hexdigest()).encode(), 0o644)}
        with self.assertRaises(pkg.PkgError):
            pkg.sums_files(tree, "goamnezia")

    def test_xui_sum(self):
        pl, refs = self.plan(("govless",))
        self.net.xui = b"another release"
        prods = [nw.gv(IID)]
        prods[0]["version"] = pl["versions"]["govless"]
        with self.assertRaises(pkg.PkgError) as cm:
            pkg.build(pl, prods, {"scan": False, "vk": False, "allow": []}, IID, 1, refs, self.base + "/o", self.net)
        self.assertEqual(cm.exception.code, "E_PKG_CHECKSUM")

    def test_public_repo_needs_no_key(self):
        """Ключ не нужен: монорепозиторий публичный, plan собирает пакет анонимно."""
        pl = pkg.plan(["goamnezia"], {"goamnezia": "main"}, "", self.net)
        self.assertEqual(pl["versions"]["goamnezia"], "1.0.14")
        self.assertTrue(all(not k for _u, k in self.net.urls))        # ни одного запроса с ключом
        self.assertIn("bootstrap.sh", pl["trees"]["goamnezia"])       # дерево взято из подкаталога продукта

    def test_refused_github_key_before_any_download(self):
        self.net.key_ok = False
        with self.assertRaises(pkg.PkgError) as cm:
            self.plan()
        self.assertEqual(cm.exception.code, "E_GH_KEY")
        self.assertEqual(len(self.net.urls), 1)

    def test_ref_without_gopack_is_unsupported(self):
        """Срез без gopack.json (пакета для узла нет) — E_UNSUPPORTED, а не отказ ключа."""
        del self.net.repos[pkg.REPO]["goamnezia/gopack.json"]
        with self.assertRaises(pkg.PkgError) as cm:
            self.plan()
        self.assertEqual((cm.exception.code, cm.exception.detail.get("what")), ("E_UNSUPPORTED", "gopack"))

    def test_supports(self):
        pl, _r = self.plan()
        g = pl["gopacks"]["goamnezia"]
        self.assertIsNone(pkg.supports(g, nw.ga(IID, families=(4, 6))))
        self.assertEqual(pkg.supports(dict(g, modes=["lite"]), nw.ga(IID, mode="pro", domain="vpn.example.com")),
                         "mode:pro")
        self.assertEqual(pkg.supports(dict(g, features=[]), nw.ga(IID, families=(4, 6))), "feature:family6")
        self.assertEqual(pkg.supports(dict(g, contract=[2]), None), "contract")

    def test_installer_script(self):
        pl, _r = self.plan()
        self.assertIn(b"stub_goinstaller.py", pkg.installer_script(pl))


def site_repo(files, top="site-HEAD"):
    return nw.tgz(files, top)


class Site(PkgCase):

    def catalog(self, templates):
        return {"templates_catalog.json": (json.dumps({"categories": [{"id": "x", "templates": templates}]}).encode(),
                                           0o644)}

    def test_catalog_offers_only_ids_of_k34(self):
        cat = pkg.catalog(self.catalog([
            {"id": "good_one", "repo_url": "https://github.com/example/site", "sparse_path": ""},
            {"id": "a" * 64, "repo_url": "https://github.com/example/s64", "sparse_path": "web"},
            {"id": "a" * 65, "repo_url": "https://github.com/example/s65", "sparse_path": ""},
            {"id": "Bad-Id", "repo_url": "https://github.com/example/x", "sparse_path": ""},
            {"id": "not_github", "repo_url": "https://gitlab.com/example/x", "sparse_path": ""},
            {"id": "http_github", "repo_url": "http://github.com/example/x", "sparse_path": ""},
            {"id": "dotdot", "repo_url": "https://github.com/example/x", "sparse_path": "a/../../b"},
            {"id": "with_git", "repo_url": "https://github.com/example/y.git", "sparse_path": "."}]))
        self.assertEqual([(t["id"], t["repo"], t["sparse"]) for t in cat],
                         [("good_one", "example/site", ""), ("a" * 64, "example/s64", "web"),
                          ("with_git", "example/y", "")])

    def test_chosen_template_cleaned_with_its_id(self):
        cat = [{"id": "gh_test_site", "repo": "example/site", "sparse": ""}]
        comp, tid = pkg.site_template(self.net, cat, "gh_test_site")
        self.assertEqual(tid, "gh_test_site")
        files = untar(comp["_data"])
        self.assertEqual(sorted(files), [".template-id", "css/style.css", "index.html"])   # README, package.json out
        self.assertEqual(files[".template-id"], b"gh_test_site\n")
        self.assertEqual(comp["commit"], "ab" * 20)                   # the commit of the archive (its pax comment)

    def test_page_in_a_subdirectory_goes_to_the_root(self):
        self.net.site = site_repo({"dist/index.html": nw.SITE_HTML, "dist/css/style.css": b"x",
                                   "src/index.html": b"<html></html>", "LICENSE": b"MIT"})
        comp, _tid = pkg.site_template(self.net, [{"id": "t1", "repo": "example/site", "sparse": ""}], "random")
        self.assertEqual(sorted(untar(comp["_data"])), [".template-id", "css/style.css", "index.html"])

    def test_broken_page_not_taken(self):
        broken = (b"<html><head><link href=\"css/a.css\" rel=\"stylesheet\"><script src=\"js/b.js\"></script></head>"
                  b"<body>" + b"text " * 100 + b"</body></html>")
        self.net.site = site_repo({"index.html": broken})
        with self.assertRaises(pkg.PkgError) as cm:
            pkg.site_template(self.net, [{"id": "t1", "repo": "example/site", "sparse": ""}], "t1")
        self.assertEqual(cm.exception.code, "E_PKG_FETCH")
        self.net.site = site_repo({"index.html": b"<html><body><div id=\"root\"></div>%PUBLIC_URL%</body></html>"})
        with self.assertRaises(pkg.PkgError):
            pkg.site_template(self.net, [{"id": "t1", "repo": "example/site", "sparse": ""}], "random")

    def test_random_takes_another_when_one_fails(self):
        good = self.net.site
        bad = site_repo({"README.md": b"nothing"})
        urls = []

        def get(url, key=None, limit=0, accept=None):
            urls.append(url)
            return bad if "bad" in url else good

        cat = [{"id": "t_bad", "repo": "example/bad", "sparse": ""}, {"id": "t_good", "repo": "example/good",
                                                                      "sparse": ""}]
        with mock.patch.object(pkg._rng, "shuffle", lambda x: None):
            comp, tid = pkg.site_template(mock.Mock(get=get), cat, "random")
        self.assertEqual(tid, "t_good")
        self.assertEqual(untar(comp["_data"])[".template-id"], b"t_good\n")
        self.assertEqual(len(urls), 2)

    def test_unknown_id_refused(self):
        with self.assertRaises(pkg.PkgError):
            pkg.site_template(self.net, [{"id": "t1", "repo": "example/site", "sparse": ""}], "t2")

    def test_links_in_a_template_are_dropped(self):
        buf = io.BytesIO()
        import gzip
        with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
            with tarfile.open(fileobj=gz, mode="w") as tf:
                for name, data in (("s/index.html", nw.SITE_HTML), ("s/css/style.css", b"x")):
                    ti = tarfile.TarInfo(name)
                    ti.size = len(data)
                    tf.addfile(ti, io.BytesIO(data))
                ln = tarfile.TarInfo("s/passwd")
                ln.type, ln.linkname = tarfile.SYMTYPE, "/etc/passwd"
                tf.addfile(ln)
                ev = tarfile.TarInfo("s/../../evil")
                ev.size = 1
                tf.addfile(ev, io.BytesIO(b"x"))
        self.net.site = buf.getvalue()
        comp, _tid = pkg.site_template(self.net, [{"id": "t1", "repo": "example/site", "sparse": ""}], "t1")
        self.assertEqual(sorted(untar(comp["_data"])), [".template-id", "css/style.css", "index.html"])


if __name__ == "__main__":
    unittest.main()
