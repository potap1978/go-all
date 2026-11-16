"""The server side of the findings of stand round 15 (k3/stand/logs/T-exit-node-key-2026-11-11.md, «Round 15»), offline,
in the sandbox node of tests/nodes_world.py with the real mediator:

    Н-118  the line ``kaskad-setup:<iid>`` pasted last without its newline goes without taking the newline of the line
           before it — both removers (the mediator's ``unenroll`` and the script ``tail`` run as root at Ш5)
    Н-121  «удаляется» is the first thing a deletion does: before systemd, the node and the pool; the caller is told at
           once (the panel wakes its pages); every failure takes the mark away
    Н-122  «Удалить всё с ноды» takes the Docker images of the installation off the node (by the installer's own word
           of them, never with force, never another image); what stayed is named with its cause; a long list of
           packages no longer pushes the images out of what is said; the words read as a sentence, RU and EN"""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import base64
import json
import os
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

from kaskad.errors import ConflictError
from kaskad.gw.nodes import agent, flow, result, scripts, store
from kaskad.i18n import use_lang
from tests.test_nodes_agent import AgentCase, IID
from tests.test_nodes_u import UCase

MINE = "ssh-ed25519 AAAAmine me@laptop"
SETUP = "restrict ssh-ed25519 AAAAx kaskad-setup:%s" % IID
# what the file held -> what must stay (None — the file is not written at all)
SETUP_CASES = (
    (MINE + "\n" + SETUP, MINE + "\n"),                         # Н-118: pasted last, no Enter after it
    (MINE + "\n" + SETUP + "\n", MINE + "\n"),                  # with its newline: as before the line was added
    (MINE + "\n" + SETUP + "  \r\n", MINE + "\n"),              # a paste from Windows
    (SETUP + "\n" + MINE, MINE),                                # put first: the last line never had a newline — nor now
    (MINE + "\r\n" + SETUP + "\nssh-rsa AAAAother b@c\n", MINE + "\r\nssh-rsa AAAAother b@c\n"),
    (SETUP, ""),                                                # nothing but the line
    (SETUP + "\n", ""),
    (MINE + "\n\n# note\n", None),                              # no line of ours: untouched
    (MINE, None),
    ("", None),
)


class SetupLine(AgentCase):
    """Н-118: «orig\\nKEYLINE» -> «orig\\n», not «orig» (a later ``echo key >>`` would glue two keys into one line)."""

    def write(self, text):
        os.makedirs(self.R + "/root/.ssh", exist_ok=True)
        with open(self.R + agent.ROOT_AK, "wb") as f:
            f.write(text.encode())
        os.chmod(self.R + agent.ROOT_AK, 0o600)
        return os.stat(self.R + agent.ROOT_AK).st_ino

    def read(self):
        with open(self.R + agent.ROOT_AK, "rb") as f:
            return f.read().decode()

    def check(self, drop):
        for before, after in SETUP_CASES:
            ino = self.write(before)
            drop()
            self.assertEqual(self.read(), before if after is None else after, repr(before))
            if after is None:
                self.assertEqual(os.stat(self.R + agent.ROOT_AK).st_ino, ino, "written though nothing changed")
            self.assertEqual(os.stat(self.R + agent.ROOT_AK).st_mode & 0o777, 0o600)

    def test_the_mediator(self):
        self.check(agent._drop_root_setup)

    def test_the_script_of_step_5(self):
        """scripts.tail: the code it runs on the node (as it goes there, out of the script) run on a file."""
        text = scripts.tail(IID, root=self.R, path=self.w.path)
        m = re.search(r"CODE=\$\(base64 -d <<'%s'\n(.*?)\n%s\n\)" % (scripts.EOF_MARK, scripts.EOF_MARK), text, re.S)
        self.assertIsNotNone(m, text)
        code = base64.b64decode(m.group(1)).decode("ascii")
        self.assertIn('python3 -I -c "$CODE" "$R/root/.ssh/authorized_keys" \'%s\'' % IID, text)

        def drop():
            p = subprocess.run([sys.executable, "-I", "-c", code, self.R + agent.ROOT_AK, IID],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual((p.returncode, p.stderr), (0, b""))
        self.check(drop)
        self.write(MINE + "\nrestrict ssh-ed25519 AAAAx kaskad-setup:%s" % ("0" * 16))     # another installation's
        drop()
        self.assertEqual(self.read(), MINE + "\nrestrict ssh-ed25519 AAAAx kaskad-setup:%s" % ("0" * 16))


class Runner(object):
    """A runner that writes down what it was asked and what the record of the node said at that moment."""

    def __init__(self, test, nid, show="ActiveState=active\nUnitFileState=enabled\n"):
        self.test, self.nid, self.show, self.seen = test, nid, show, []

    def run(self, argv, input=None, check=False, timeout=60, env=None):
        n = store.get(store.load(), self.nid)
        self.seen.append((" ".join(argv[:3]), n is not None and flow.deleting(n)))
        return mock.Mock(ok=True, rc=0, out=self.show if argv[:2] == ["systemctl", "show"] else "", err="")


class DeletingFirst(UCase):
    """Н-121: the mark «удаляется» — before anything of a deletion that takes time, and gone after any failure."""

    def events(self, n, **kw):
        """flow.delete of ``n`` -> what happened, in order: (what, did the record say «удаляется» then)."""
        ev = []
        r = Runner(self, n["id"])
        r.seen = ev

        def said(what):
            m = store.get(store.load(), n["id"])
            ev.append((what, m is not None and flow.deleting(m)))
        with mock.patch("kaskad.gw.ops.exit_del", side_effect=lambda *_a: said("exit_del")), \
                mock.patch.object(flow, "run", lambda iid: said("service")):
            flow.delete(n["id"], runner=r, marked=lambda: said("marked"), **kw)
        return ev

    def test_out_of_kaskad(self):
        n, _ui = self.ready()
        self.seed(*n["exits"])
        ev = self.events(n)
        self.assertEqual(ev[0], ("marked", True), ev)                    # told at once, the record says it already
        self.assertEqual([x for x in ev if not x[1]], [], ev)            # … and all the way: systemd, the pool
        self.assertIn(("systemctl disable --now", True), ev)
        self.assertIn(("exit_del", True), ev)
        self.assertIsNone(store.get(store.load(), n["id"]))

    def test_everything_off_the_node(self):
        n, _ui = self.ready()
        ev = self.events(n, purge=True)
        self.assertEqual(ev[:3], [("marked", True), ("systemctl disable --now", True), ("exit_del", True)], ev)
        m = store.get(store.load(), n["id"])
        self.assertEqual((m["state"], flow.deleting(m)), ("purging", False))     # «удаляется с ноды» says it from here

    def working(self, quiet):
        """A node whose installation is at a working step; ``quiet`` — its task not written for STALL_S."""
        n, _ui = self.ready()
        store.update_node(n["id"], state="installing")
        store.update_task(n["iid"], step="wait", halt=None)
        if quiet:
            self.clock[0] = time.time() + flow.STALL_S + 60
        return store.get(store.load(), n["id"])

    def test_systemd_is_asked_under_the_mark_and_a_live_service_takes_it_away(self):
        """A task gone quiet: systemd is asked whether its service lives (seconds on a busy server) — the record says
        «удаляется» meanwhile; the service lives — refused, and nothing says «удаляется» after."""
        n = self.working(quiet=True)
        for purge in (False, True):
            r = Runner(self, n["id"])
            told = []
            with self.assertRaises(ConflictError):
                flow.delete(n["id"], runner=r, purge=purge, marked=lambda: told.append(1))
            self.assertEqual((r.seen, told), ([("systemctl show -p", True)], [1]), purge)
            m = store.get(store.load(), n["id"])
            self.assertEqual((m["state"], flow.deleting(m), m.get("deleting")), ("installing", False, None))

    def test_a_dead_service_lets_the_deletion_go_on(self):
        n = self.working(quiet=True)
        r = Runner(self, n["id"], show="ActiveState=failed\nUnitFileState=enabled\n")
        with mock.patch("kaskad.gw.ops.exit_del"):
            flow.delete(n["id"], runner=r)
        self.assertEqual(r.seen[:2], [("systemctl show -p", True), ("systemctl disable --now", True)])
        self.assertIsNone(store.get(store.load(), n["id"]))

    def test_a_working_node_is_refused_without_a_mark(self):
        """The service wrote its task lately — it works: «delete» is refused at once; nobody is asked, the record never
        says «удаляется» (not for a moment: another tab would show it)."""
        n = self.working(quiet=False)
        r = Runner(self, n["id"])
        marks = []
        real = store.update_node

        def spy(nid, **fields):
            marks.append(fields)
            return real(nid, **fields)
        for purge in (False, True):
            with mock.patch.object(store, "update_node", spy), self.assertRaises(ConflictError):
                flow.delete(n["id"], runner=r, purge=purge, marked=lambda: marks.append("told"))
        self.assertEqual((marks, r.seen), ([], []))

    def test_every_failure_takes_the_mark_away(self):
        """A failure anywhere after the mark — the caller's own (``marked``), systemd, the pool, the store — and the
        record stays without «удаляется»."""
        from kaskad.panel import nodes as pnodes
        n, _ui = self.ready()

        def boom(*_a, **_kw):
            raise RuntimeError("boom")
        ways = (
            dict(marked=boom),
            dict(runner=mock.Mock(run=boom)),
            dict(purge=True, runner=mock.Mock(run=boom)),
            dict(patch=("kaskad.gw.ops.exit_del", boom)),
            dict(purge=True, patch=("kaskad.gw.nodes.store.update_task", boom)),
        )
        for way in ways:
            way = dict(way)
            target = way.pop("patch", ("kaskad.gw.ops.exit_del", lambda *_a: None))
            with mock.patch(target[0], side_effect=target[1]), self.assertRaises(RuntimeError):
                flow.delete(n["id"], **way)
            m = store.get(store.load(), n["id"])
            self.assertIsNotNone(m, way)
            self.assertEqual((flow.deleting(m), m.get("deleting"), pnodes._row(m)["deleting"]),
                             (False, None, False), way)

    def test_the_panel_wakes_its_pages_when_the_mark_is_written(self):
        """The route: ``api._changed`` (the streams of the panel look now) — first when the record says «удаляется»,
        before the first exit leaves the pool; then at the end, as every write."""
        from kaskad.panel import api, nodes as pnodes
        n, _ui = self.ready()
        ev = []

        def said(what):
            m = store.get(store.load(), n["id"])
            ev.append((what, m is not None and flow.deleting(m)))
        req = mock.Mock(query={"mode": "purge"}, listener="local", after=[])
        req.match.group.return_value = n["id"]
        with mock.patch.object(api, "_changed", lambda: said("changed")), \
                mock.patch.object(api, "runner", lambda: None), \
                mock.patch("kaskad.gw.ops.exit_del", side_effect=lambda *_a: said("exit_del")):
            pnodes.node_del(req)
        self.assertEqual(ev, [("changed", True), ("exit_del", True), ("changed", False)])


IMAGES = {"amnezia-awg2": {"tags": ["latest"]},                                  # built by the product
          "amneziavpn/amneziawg-go": {"tags": ["1.0", "latest"]},                # pulled by it
          "busy/one": {"tags": ["latest"], "used": True},                        # a container uses it
          "digest/only": {"tags": ["<none>"]},                                   # no tag to name it by
          "postgres": {"tags": ["16"]}, "amnezia-awg": {"tags": ["latest"]}}     # not of the installation
W_LEFT = ["pkg:docker.io", "image:amnezia-awg2", "image:amneziavpn/amneziawg-go", "img:busy/one", "image:digest/only",
          "image:gone/already", "image:-f", "image:--force", "image:Bad Name", "image:a:b", "image:x;reboot",
          "image:$(id)", "image:../etc", "image:postgres@sha256:" + "a" * 64, "image:"]


class ImagesOffTheNode(AgentCase):
    """Н-122, the mediator: ``install-rollback`` with the word of «Удалить всё с ноды»."""

    def rollback(self, stdin=b"", docker=True, **gi):
        self.w.goinstall(**dict({"kept": W_LEFT}, **gi))
        if docker:
            self.w.docker(json.loads(json.dumps(IMAGES)))
        return self.call("install-rollback " + IID, stdin)

    def test_only_the_images_of_the_installation_and_never_by_force(self):
        r = self.rollback(agent.IMAGES_ASK)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["images"], {"gone": ["amnezia-awg2", "amneziavpn/amneziawg-go", "gone/already"],
                                       "left": {"busy/one": "in_use", "digest/only": "failed"}})
        self.assertEqual(sorted(self.w.docker_images()), ["amnezia-awg", "busy/one", "digest/only", "postgres"])
        calls = self.w.docker_calls()
        self.assertEqual([c[2] for c in calls if c[:2] == ["image", "rm"]],
                         ["amnezia-awg2:latest", "amneziavpn/amneziawg-go:1.0", "amneziavpn/amneziawg-go:latest",
                          "busy/one:latest"])
        asked = set(c[-1].rpartition(":")[0] if c[1] == "rm" else c[-1] for c in calls)
        self.assertEqual(asked, {"amnezia-awg2", "amneziavpn/amneziawg-go", "busy/one", "digest/only", "gone/already"})
        for c in calls:                              # no force, no prune, no shell: «image ls» and «image rm» of a name
            self.assertIn(c[:2], (["image", "ls"], ["image", "rm"]), c)
            self.assertFalse([w for w in c[2:] if w.startswith("-") and w != "--format"], c)
        self.assertEqual(r["result"]["status"], "ok")                           # the answer of the installer as it was
        self.assertIn(b"install-rollback %s code=OK rc=0 result=images-gone-3-left-2" % IID.encode(), self.journal())
        self.assertNotIn(b"amnezia", self.journal())

    def test_not_asked_nothing_is_touched(self):
        """A failed installation (no word on stdin, as the gateway of 3.3.7.19–3.3.7.20 and every cleaning but
        «Удалить всё с ноды»): the images stay — the next try does not build them again."""
        r = self.rollback()
        self.assertTrue(r["ok"], r)
        self.assertNotIn("images", r)
        self.assertEqual((self.w.docker_calls(), self.w.docker_images()), ([], IMAGES))

    def test_an_unfinished_rollback_touches_nothing(self):
        r = self.rollback(agent.IMAGES_ASK, rollback="left")
        self.assertTrue(r["ok"], r)
        self.assertNotEqual(r["result"]["status"], "ok")
        self.assertNotIn("images", r)
        self.assertEqual(self.w.docker_calls(), [])

    def test_another_word_is_refused_before_anything_runs(self):
        for bad in (b'{"images":"remove","force":true}', b'{"images": "prune"}', b"remove", b"x" * 65):
            self.assertEqual(self.rollback(bad)["code"], "E_BAD_REQUEST", bad)
        self.assertEqual(self.w.docker_calls(), [])
        self.assertFalse(os.path.exists(self.w.gi_calls), "the installer was run")

    def test_n5_a_name_of_docker_hub_in_full(self):
        """REV-RC-33721 N5: ``docker image ls docker.io/library/x`` prints «x:…» — no tag was found and the image was
        said gone while it stayed. The names of Docker Hub are compared as Docker prints them (and removed); a name
        Docker prints otherwise still — «failed», never «gone»."""
        self.w.goinstall(kept=["image:docker.io/library/nginx", "image:library/redis",
                               "image:docker.io/amneziavpn/amneziawg-go", "image:odd/name"])
        self.w.docker({"nginx": {"tags": ["1.27"]}, "redis": {"tags": ["7"]}, "amneziavpn/amneziawg-go": {"tags": ["latest"]},
                       "odd/name": {"tags": ["latest"], "shown": "other/name"}, "postgres": {"tags": ["16"]}})
        r = self.call("install-rollback " + IID, agent.IMAGES_ASK)
        self.assertEqual(r["images"], {"gone": ["docker.io/library/nginx", "library/redis",
                                                "docker.io/amneziavpn/amneziawg-go"], "left": {"odd/name": "failed"}})
        self.assertEqual(sorted(self.w.docker_images()), ["odd/name", "postgres"])
        self.assertEqual([c[2] for c in self.w.docker_calls() if c[:2] == ["image", "rm"]],
                         ["docker.io/library/nginx:1.27", "library/redis:7", "docker.io/amneziavpn/amneziawg-go:latest"])

    def test_no_docker_says_failed(self):
        r = self.rollback(agent.IMAGES_ASK, docker=False, kept=["image:amnezia-awg2"])
        self.assertEqual(r["images"], {"gone": [], "left": {"amnezia-awg2": "failed"}})

    def test_at_most_so_many_and_within_the_time(self):
        names = ["image:r%02d" % i for i in range(agent.IMAGES_MAX + 4)]
        self.w.goinstall(kept=names)
        self.w.docker(dict(("r%02d" % i, {"tags": ["latest"]}) for i in range(agent.IMAGES_MAX + 4)))
        r = self.call("install-rollback " + IID, agent.IMAGES_ASK)
        self.assertEqual(len(r["images"]["gone"]), agent.IMAGES_MAX)
        self.assertEqual(sorted(self.w.docker_images()),
                         ["r%02d" % i for i in range(agent.IMAGES_MAX, agent.IMAGES_MAX + 4)])
        self.w.docker({"r00": {"tags": ["latest"]}})
        with mock.patch.object(agent, "IMAGES_TIMEOUT", -1):                 # the time is out before the first one
            r = self.call("install-rollback " + IID, agent.IMAGES_ASK)
        self.assertEqual(r["images"]["left"].get("r00"), "failed")
        self.assertEqual(self.w.docker_images(), {"r00": {"tags": ["latest"]}})


class WhatStayed(UCase):
    """Н-122, the gateway: «Удалить всё с ноды» to its end — what is said of what stayed."""

    PKGS = ["pkg:p%02d" % i for i in range(40)]

    def purge(self, kept, docker=None, old_mediator=False):
        n, _ui = self.ready(kept=kept)
        if docker is not None:
            self.w.docker(docker)
        real = flow.agent_call

        def call(sess, action, words=(), stdin=b"", tries=None):
            if old_mediator and action == "install-rollback":
                stdin = b""                          # 1.1.0 reads no stdin of install-rollback: as if none was sent
            return real(sess, action, words, stdin, tries)
        with mock.patch("kaskad.gw.ops.exit_del"), mock.patch.object(flow, "agent_call", call):
            flow.delete(n["id"], purge=True)
        self.assertEqual(store.load()["nodes"], [])
        return store.purged(n["id"])

    def test_the_images_of_the_installation_go_and_the_rest_is_named(self):
        note = self.purge(self.PKGS + ["image:amnezia-awg2", "image:amneziavpn/amneziawg-go", "image:busy/one"],
                          docker=json.loads(json.dumps(IMAGES)))
        self.assertEqual(sorted(self.w.docker_images()), ["amnezia-awg", "busy/one", "digest/only", "postgres"])
        self.assertEqual(note["kept"], self.PKGS[:31] + ["image-used:busy/one"])
        # REV-RC-33721 N2: an image Kaskad tried is not of «Kaskad это не трогает» — a sentence of its own
        self.assertEqual(flow.purge_lines(note)[1:],
                         ["На ноде осталось то, чем могут пользоваться и другие программы, — goKaskad K-3 это не трогает; "
                          "удалите сами, если не нужно: пакеты p00, p01, p02, p03, p04, p05 и ещё не меньше 25 "
                          "пакетов.",
                          "Образы Docker этой установки goKaskad K-3 удалить не смог — удалите сами, если не нужны: "
                          "busy/one (заняты контейнером на ноде)."])
        with use_lang("en"):
            self.assertEqual(flow.purge_lines(note)[1:],
                             ["Left on the exit node what other programs may use too — goKaskad K-3 doesn’t touch it; "
                              "remove it yourself if not needed: packages p00, p01, p02, p03, p04, p05 and at least 25 "
                              "more packages.",
                              "goKaskad K-3 could not remove the installation’s Docker images — remove them yourself if not "
                              "needed: busy/one (in use by a container on the exit node)."])

    def test_a_mediator_of_1_1_0_leaves_them_named(self):
        """A node added by an earlier Kaskad keeps its mediator: nothing is removed — and the images are named even
        after 40 packages (round 15: «…и ещё 26 и другое», not a word of the two images)."""
        note = self.purge(self.PKGS + ["image:amnezia-awg2", "image:amneziavpn/amneziawg-go"],
                          docker=json.loads(json.dumps(IMAGES)), old_mediator=True)
        self.assertEqual((self.w.docker_calls(), self.w.docker_images()), ([], IMAGES))
        self.assertEqual(note["kept"], self.PKGS[:30] + ["image:amnezia-awg2", "image:amneziavpn/amneziawg-go"])
        self.assertTrue(flow.purge_lines(note)[1].endswith(
            "пакеты p00, p01, p02, p03, p04, p05 и ещё не меньше 24 пакетов, а также образы Docker amnezia-awg2, "
            "amneziavpn/amneziawg-go."), flow.purge_lines(note)[1])

    def test_n2_the_images_kaskad_tried_are_a_sentence_of_their_own(self):
        """REV-RC-33721 N2: «…Kaskad это не трогает…: пакеты docker.io, а также образы Docker x (заняты…); образы
        Docker y (удалить не удалось)» said «не трогает» of what Kaskad tried, and «образы Docker» twice. Now the
        images it tried (in use, refused) — a line of their own, «образы Docker» once; an image of a 1.1.0 mediator
        (not tried) stays with what Kaskad does not touch; only tried images — no «не трогает» line at all."""
        kept = ["pkg:docker.io", "image-used:amneziavpn/amneziawg-go", "image-failed:amnezia-awg2", "image:old/x",
                "dir:/opt/x"]
        note = {"host": "192.0.2.9", "products": ["goamnezia"], "kept": kept}
        self.assertEqual(flow.purge_lines(note)[1:], [
            "На ноде осталось то, чем могут пользоваться и другие программы, — goKaskad K-3 это не трогает; удалите сами, "
            "если не нужно: пакеты docker.io, а также образы Docker old/x; папки /opt/x.",
            "Образы Docker этой установки goKaskad K-3 удалить не смог — удалите сами, если не нужны: amneziavpn/amneziawg-go "
            "(заняты контейнером на ноде); amnezia-awg2."])
        with use_lang("en"):
            self.assertEqual(flow.purge_lines(note)[1:], [
                "Left on the exit node what other programs may use too — goKaskad K-3 doesn’t touch it; remove it yourself "
                "if not needed: packages docker.io, and also Docker images old/x; folders /opt/x.",
                "goKaskad K-3 could not remove the installation’s Docker images — remove them yourself if not needed: "
                "amneziavpn/amneziawg-go (in use by a container on the exit node); amnezia-awg2."])
        only = flow.purge_lines(dict(note, kept=["image-failed:a%d" % i for i in range(8)]))
        self.assertEqual(only[1:], ["Образы Docker этой установки goKaskad K-3 удалить не смог — удалите сами, если не "
                                    "нужны: a0, a1, a2, a3, a4, a5 и ещё 2."])
        probe = dict(note, kept=["pkg:docker.io", "pkg:nginx", "image-used:amneziavpn/amneziawg-go",
                                 "image-failed:amnezia-awg2"])           # the review's probe: «образы Docker» once
        for lang in ("ru", "en"):
            with use_lang(lang):
                said = " ".join(flow.purge_lines(probe))
                self.assertNotIn("удалить не удалось" if lang == "ru" else "could not be removed", said)
                self.assertEqual(said.lower().count("образы docker" if lang == "ru" else "docker images"), 1, said)

    def test_all_gone_nothing_of_them_is_said(self):
        note = self.purge(["pkg:docker.io", "image:amnezia-awg2"], docker={"amnezia-awg2": {"tags": ["latest"]}})
        self.assertEqual((note["kept"], self.w.docker_images()), (["pkg:docker.io"], {}))
        self.assertTrue(flow.purge_lines(note)[1].endswith("удалите сами, если не нужно: пакеты docker.io."))


class Words(unittest.TestCase):
    """Н-122: the list of what stayed reads as a sentence («…и ещё 26 и другое» did not)."""

    def test_russian(self):
        s = flow.kept_short
        self.assertEqual(s(["pkg:a"]), "пакеты a")
        self.assertEqual(s(["pkg:%d" % i for i in range(7)]), "пакеты 0, 1, 2, 3, 4, 5 и ещё 1 пакет")
        self.assertEqual(s(["pkg:%d" % i for i in range(8)]), "пакеты 0, 1, 2, 3, 4, 5 и ещё 2 пакета")
        self.assertEqual(s(["pkg:%d" % i for i in range(11)]), "пакеты 0, 1, 2, 3, 4, 5 и ещё 5 пакетов")
        self.assertEqual(s(["pkg:%d" % i for i in range(17)]), "пакеты 0, 1, 2, 3, 4, 5 и ещё 11 пакетов")
        self.assertEqual(s(["pkg:%d" % i for i in range(27)] + ["image:x", "dir:/d", "file:/f", "odd"]),
                         "пакеты 0, 1, 2, 3, 4, 5 и ещё 21 пакет, а также образы Docker x; папки /d; файлы /f; odd")
        self.assertEqual(s(["pkg:%d" % i for i in range(27)] + ["image-failed:x", "image-used:y", "img:z", "dir:/d",
                            "o"]),
                         "пакеты 0, 1, 2, 3, 4, 5 и ещё не меньше 21 пакета, а также образы Docker z; образы Docker y "
                         "(заняты контейнером на ноде); образы Docker x (удалить не удалось); папки /d; o")
        self.assertEqual(s(["dir:/%d" % i for i in range(8)]), "папки /0, /1, /2, /3, /4, /5 и ещё 2")
        many = ["dir:/%d" % i for i in range(3)]                     # the cut said by the packages: 1, 2, 5 of them
        for n, words in ((1, "не меньше 1 пакета"), (2, "не меньше 2 пакетов"), (5, "не меньше 5 пакетов")):
            got = s(["pkg:%d" % i for i in range(6 + n)] + many + ["x%d" % i for i in range(result.KEPT_MAX)])
            self.assertTrue(got.startswith("пакеты 0, 1, 2, 3, 4, 5 и ещё %s, а также папки /0, /1, /2; x0" % words),
                            got)
            self.assertFalse(got.endswith("неполным"), got)
        # cut, and no package to say it of: the end says so (true also when the list had exactly KEPT_MAX lines)
        self.assertEqual(s(["dir:/%d" % i for i in range(result.KEPT_MAX)]),
                         "папки /0, /1, /2, /3, /4, /5 и ещё 26 — список может быть неполным")
        self.assertEqual(s([]), "")

    def test_english(self):
        with use_lang("en"):
            s = flow.kept_short
            self.assertEqual(s(["pkg:%d" % i for i in range(7)] + ["image:x"]),
                             "packages 0, 1, 2, 3, 4, 5 and 1 more package, and also Docker images x")
            self.assertEqual(s(["pkg:%d" % i for i in range(32)]),
                             "packages 0, 1, 2, 3, 4, 5 and at least 26 more packages")
            self.assertEqual(s(["pkg:%d" % i for i in range(8)]), "packages 0, 1, 2, 3, 4, 5 and 2 more packages")
            self.assertEqual(s(["pkg:%d" % i for i in range(27)]), "packages 0, 1, 2, 3, 4, 5 and 21 more packages")
            got = s(["pkg:%d" % i for i in range(7)] + ["x%d" % i for i in range(result.KEPT_MAX)])
            self.assertTrue(got.startswith("packages 0, 1, 2, 3, 4, 5 and at least 1 more package, and also x0"), got)
            self.assertEqual(s(["dir:/%d" % i for i in range(result.KEPT_MAX)]),
                             "folders /0, /1, /2, /3, /4, /5 and 26 more — the list may be incomplete")
            self.assertEqual(s(["image-used:x", "image-failed:y"]),
                             "Docker images x (in use by a container on the exit node), and also Docker images y "
                             "(could not be removed)")

    def test_a_long_list_never_cuts_what_is_not_a_package(self):
        left = ["pkg:%02d" % i for i in range(50)] + ["image:a", "dir:/b", "pkg:zz", "file:/c"]
        r = {"warnings": [{"code": "W_LEFT", "detail": {"left": left}}]}
        got = result.kept(r)
        self.assertEqual(got, left[:29] + ["image:a", "dir:/b", "file:/c"])
        self.assertEqual(len(got), result.KEPT_MAX)
        self.assertEqual(result.kept({"warnings": [{"code": "W_LEFT", "detail": {"left": left[:20] + left[50:]}}]}),
                         left[:20] + left[50:])                                # a short one — as it came

    def test_the_word_of_the_mediator_is_foreign_input(self):
        for bad in (None, [], "x", {"gone": []}, {"left": {}}, {"gone": {}, "left": {}}, {"gone": [], "left": []}):
            self.assertIsNone(result.images(bad), bad)
        got = result.images({"gone": ["a/b", "-f", "A", "x y", 7, None, "a:b", "c"],
                             "left": {"d": "in_use", "e": "failed", "f": "because", "g": ["in_use"], "-x": "failed"}})
        self.assertEqual(got, {"gone": {"a/b", "c"}, "left": {"d": "in_use", "e": "failed"}})
        left = ["image:c", "img:d", "image:e", "image:other", "pkg:p"]
        r = {"warnings": [{"code": "W_LEFT", "detail": {"left": left}}]}
        self.assertEqual(result.kept(r, got), ["image-used:d", "image-failed:e", "image:other", "pkg:p"])
        self.assertEqual(result.kept(r), left)


if __name__ == "__main__":
    unittest.main()
