"""The mediator of the node kaskad-node (SPEC-exit-node-install-key К13.2, К6, раздел 9 п. 1; §7.4 п. 2): offline, in
a sandbox directory, with the stub of goInstaller (real shapes of its answers). Every action; a word not by the rules
— E_BAD_REQUEST; an action outside the list — E_NOT_ALLOWED; pkg-put at a wrong offset — E_PKG_OFFSET; a repeated
chunk does not spoil the file; a foreign key — E_KEY_NOT_OURS; an archive with «..» or a link out is not unpacked;
stdin never reaches the journal."""
# k3-select: files=!* — the files of the sandbox node and of the fakes (a temp root), none of the repository

import gzip
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from kaskad.gw.nodes import agent, scripts
from tests import nodes_world as nw

IID = "7f3a9c21d4e85b60"


class DockerJournal(unittest.TestCase):
    def test_legacy_marker_from_this_attempt_only(self):
        res = dict(iid=IID, code="E_INSTALL_FAILED", status="failed", detail=dict(product="goamnezia", step="docker"))
        for entry, category in (("Обнаружен podman вместо Docker", "podman"),
                                ("Failed to install Docker (apt-get install docker.io containerd)", "package"),
                                ("Служба Docker не запущена", "service"),
                                ("Failed to create the Docker network amnezia-dns-net", "network"),
                                ("Could not get lock /var/lib/dpkg/lock\nНе удалось установить Docker", "lock"),
                                ("Temporary failure resolving host\nНе удалось установить Docker", "dns"),
                                ("No space left on device\nНе удалось установить Docker", "space"),
                                ("unrecognized error", None)):
            with mock.patch.object(agent, "run", return_value=(0, entry + " PRIVATE", "")) as run:
                self.assertEqual(agent._docker_failure(IID, res), category)
                self.assertIn("_SYSTEMD_UNIT=kaskad-node-install-" + IID + ".service", run.call_args[0][0])
                self.assertLessEqual(run.call_args[1]["timeout"], 4)
        with mock.patch.object(agent, "run", return_value=(124, "", "timeout")) as run:
            for changed in (dict(iid="0" * 16), dict(status="ok"), dict(code="E_ROLLBACK_FAILED"),
                            dict(detail={"product": "govless", "step": "docker"}),
                            dict(detail={"product": "goamnezia", "step": "docker:api"})):
                self.assertIsNone(agent._docker_failure(IID, dict(res, **changed)))
            run.assert_not_called()
            self.assertIsNone(agent._docker_failure(IID, res))


class AgentCase(unittest.TestCase):

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="kaskad-node-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.w = nw.NodeWorld(self.base)
        self.R = self.w.R
        for name, value in (("ROOT", self.R), ("OWNER_UID", os.getuid()), ("_is_root", lambda: True),
                            ("_disk_free_mb", self.w.disk_free_mb),
                            ("ENV", {"PATH": self.w.path, "HOME": "/root", "LANG": "C.UTF-8"})):
            p = mock.patch.object(agent, name, value)
            p.start()
            self.addCleanup(p.stop)
        os.makedirs(self.R + "/etc/kaskad-node", 0o755)
        with open(self.R + agent.POLICY, "w") as f:
            f.write(scripts.policy_json())
        os.chmod(self.R + agent.POLICY, 0o644)
        os.makedirs(self.R + "/home/kaskad/.ssh", 0o700)
        with open(self.R + agent.AK, "w") as f:
            f.write('restrict,command="sudo -n /usr/local/sbin/kaskad-node --ssh" %s kaskad-node:n1\n' % nw.PUBKEY)

    def call(self, cmd, stdin=b"", ssh=True, env=None):
        out = io.StringIO()
        environ = dict(env) if env is not None else ({"SSH_ORIGINAL_COMMAND": cmd, "SUDO_USER": "kaskad"}
                                                     if ssh else {})
        with mock.patch.dict(os.environ):
            rc = agent.main(["--ssh"] if ssh else cmd.split(), environ, io.BytesIO(stdin), out)
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, "one line of JSON")
        doc = json.loads(lines[0])
        self.assertEqual(rc, 0 if doc["ok"] else 1)
        return doc

    def code(self, cmd, stdin=b"", **kw):
        return self.call(cmd, stdin, **kw)["code"]

    def journal(self):
        try:
            with open(self.R + agent.LOG, "rb") as f:
                return f.read()
        except OSError:
            return b""

    def send(self, key, d, chunk=None):
        """pkg-begin + pkg-put of every file of the package ``d`` (by chunks of ``chunk``)."""
        with open(d + "/manifest.json", "rb") as f:
            doc = self.call("pkg-begin " + IID, f.read())
        self.assertTrue(doc["ok"], doc)
        for item in doc["files"]:
            with open(os.path.join(d, item["file"]), "rb") as f:
                data = f.read()
            off = item["have"]
            step = chunk or agent.CHUNK
            while off < len(data):
                r = self.call("pkg-put %s %s %d" % (IID, item["file"], off), data[off:off + step])
                self.assertTrue(r["ok"], r)
                off = r["have"]
        return doc


class Words(AgentCase):

    def test_package_transaction_rechecks_exact_plan_before_commit(self):
        import hashlib
        import contextlib
        import types
        version = types.SimpleNamespace(version="2.1.1", architecture="amd64", downloadable=True,
                                        origins=[types.SimpleNamespace(trusted=True)], record={"SHA256":"a"*64})
        pkg = types.SimpleNamespace(name="tree", is_installed=False, marked_install=True, marked_delete=False,
                                    marked_upgrade=True, candidate=version, installed=version, mark_install=mock.Mock())
        cache = mock.MagicMock(broken_count=0)
        cache.__contains__.return_value = True
        cache.__getitem__.return_value = pkg
        cache.get_changes.return_value = [pkg]
        cache.commit.return_value = True
        modules = {"apt": types.SimpleNamespace(Cache=lambda **kw: cache),
                   "apt_pkg": types.SimpleNamespace(SystemLock=contextlib.nullcontext)}

        def run_plan(**req):
            out = io.StringIO()
            with mock.patch.dict(sys.modules, modules), mock.patch.object(sys, "stdin", io.StringIO(json.dumps(req))), \
                    contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                exec(agent._APT_PROGRAM, {})
            return json.loads(out.getvalue())

        items = run_plan(name="tree")["packages"]
        digest = hashlib.sha256(json.dumps(items,separators=(",",":")).encode("ascii")).hexdigest()
        version.record["SHA256"] = "b"*64
        self.assertEqual(run_plan(name="tree", digest=digest)["error"], "plan_changed")
        version.record["SHA256"] = "a"*64
        version.origins[0].trusted = False
        self.assertEqual(run_plan(name="tree", digest=digest)["error"], "untrusted_repository")
        version.origins[0].trusted = True
        pkg.marked_delete = True
        self.assertEqual(run_plan(name="tree", digest=digest)["error"], "existing_package_change")
        cache.commit.assert_not_called()
        pkg.marked_delete = False
        self.assertEqual(run_plan(name="tree", digest=digest)["installed"], "2.1.1")
        cache.commit.assert_called_once_with(allow_unauthenticated=False)

    def test_tool_input_only_on_stdin_no_auto_fallback(self):
        data = {"name": "example-tool", "argv": ["--version", "hidden-input"]}
        with mock.patch.object(agent, "maintenance", return_value={"status": 0}) as maintenance:
            result = self.call("tool-run", json.dumps(data).encode())
            self.assertEqual(result["answer"], {"status": 0})
            maintenance.assert_called_once_with("tool-run", data)
            self.assertNotIn(b"hidden-input", self.journal())
            for cmd, args in (("package-install", {"name": "tree"}), ("package-plan", {"name": "../tree"}),
                              ("tool-run", dict(data, argv=["a\x00"])), ("tool-run", dict(data, name="/bin/x"))):
                self.assertEqual(self.code(cmd, json.dumps(args).encode()), "E_BAD_REQUEST")
            self.assertEqual(self.code("tool-run", b"x" * 8193), "E_BAD_REQUEST")
            self.assertEqual(maintenance.call_count, 1)
        tmp = tempfile.TemporaryDirectory
        with mock.patch.object(agent, "ROOT", ""), mock.patch.object(agent, "run", return_value=(1,"","")) as run, \
                mock.patch.object(tempfile, "TemporaryDirectory", side_effect=lambda **kw: tmp(dir=self.R)):
            self.assertEqual(agent.maintenance("tool-run", data), {"error":"sandbox_unavailable"})
            run.assert_called_once()
            self.assertNotIn("hidden-input", str(run.call_args.args))

    def test_fixed_maintenance_policy_and_no_arguments(self):
        with mock.patch.object(agent, "diagnostics", return_value={"cpus": 2}) as probe, \
                mock.patch.object(agent, "rotate_journal", return_value=True) as rotate:
            self.assertEqual(self.call("diagnostics")["snapshot"], {"cpus": 2})
            self.assertEqual(self.code("diagnostics more"), "E_BAD_REQUEST")
            self.assertEqual(self.code("journal-rotate more"), "E_BAD_REQUEST")
            self.assertTrue(self.call("journal-rotate")["rotated"])
            with mock.patch.object(agent, "_policy", return_value={"info"}):
                self.assertEqual(self.code("journal-rotate"), "E_NOT_ALLOWED")
                self.assertEqual(self.code("diagnostics"), "E_NOT_ALLOWED")
            rotate.assert_called_once_with()
            probe.assert_called_once_with()
            self.assertIn(b"journal-rotate", self.journal())

    def test_version_and_info(self):
        v = self.call("version")
        self.assertEqual((v["ok"], v["contract"], v["root_setup"]), (True, [1], False))
        i = self.call("kaskad-node info")
        self.assertTrue(i["ok"])
        self.assertEqual(i["node"]["os"], "ubuntu-24.04")
        self.assertEqual(i["node"]["mem_mb"], 1968)
        self.assertIn({"family": 4, "addr": nw.HOST}, [dict((k, a[k]) for k in ("family", "addr")) for a in i["addrs"]])

    def test_bad_words(self):
        for cmd in ("Version", "version x", "pkg-begin 7F3A9C21D4E85B60", "pkg-put %s ../x.tar.gz 0" % IID,
                    "pkg-put %s goinstaller.tar.gz -1" % IID, "info; reboot", "info $(id)", "info\nversion", "",
                    "x" * 300, "pkg-put %s goinstaller.tar.gz 0 1" % IID):
            self.assertEqual(self.code(cmd), "E_BAD_REQUEST", repr(cmd))
        self.assertEqual(self.code("x", ssh=False, env={}), "E_BAD_REQUEST")

    def test_outside_the_list(self):
        for cmd in ("shell", "rm", "reboot", "probe", "install-apply " + IID):
            self.assertEqual(self.code(cmd), "E_NOT_ALLOWED", cmd)

    def test_policy_narrows_the_list(self):
        with open(self.R + agent.POLICY, "w") as f:
            json.dump({"actions": ["version"]}, f)
        self.assertEqual(self.code("version"), "OK")
        self.assertEqual(self.code("info"), "E_NOT_ALLOWED")

    def test_policy_must_be_roots_and_closed(self):
        os.chmod(self.R + agent.POLICY, 0o666)
        self.assertEqual(self.code("version"), "E_POLICY")
        os.chmod(self.R + agent.POLICY, 0o644)
        with mock.patch.object(agent, "OWNER_UID", os.getuid() + 1):
            self.assertEqual(self.code("version"), "E_POLICY")
        os.unlink(self.R + agent.POLICY)
        self.assertEqual(self.code("version"), "E_POLICY")

    def test_direct_call_of_kaskad_refused(self):
        # sudo kaskad-node <action> by the user kaskad (not through the forced command) is not a door
        self.assertEqual(self.code("version", ssh=False, env={"SUDO_USER": "kaskad"}), "E_NOT_ALLOWED")
        self.assertEqual(self.code("probe", ssh=False, env={"SUDO_USER": "kaskad"}), "E_NOT_ALLOWED")
        with mock.patch.object(agent, "_is_root", lambda: False):
            self.assertEqual(self.code("version"), "E_NOT_ALLOWED")

    def test_direct_call_refused_with_the_real_environment(self):
        """main() as the node runs it (no ``environ``): SUDO_USER of the process is read before the environment is
        cleared — a direct «sudo kaskad-node version» by the user kaskad stays refused."""
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"SUDO_USER": "kaskad"}):
            os.environ.pop("SSH_ORIGINAL_COMMAND", None)
            rc = agent.main(["version"], None, io.BytesIO(b""), out)
        self.assertEqual((rc, json.loads(out.getvalue())["code"]), (1, "E_NOT_ALLOWED"))

    def test_journal_has_words_not_stdin(self):
        self.call("version")
        self.assertIn(b"caller=kaskad version code=OK rc=0", self.journal())
        self.call("pkg-begin " + IID, b'{"secret-in-stdin": "Pw-7"}')
        self.assertNotIn(b"Pw-7", self.journal())
        self.assertEqual(nw.mode_of(self.R + agent.LOG), 0o600)


class Package(AgentCase):

    def setUp(self):
        super().setUp()
        self.key, self.d, self.manifest = self.w.package(IID)

    def test_whole_installation(self):
        doc = self.send(self.key, self.d, chunk=50000)
        self.assertEqual(sorted(x["file"] for x in doc["files"]),
                         ["goamnezia.tar.gz", "goinstaller.tar.gz", "shield-lists.tar.gz"])
        self.assertEqual(self.code("install-start " + IID, self.key.encode()), "E_NOT_READY")   # not verified yet
        self.assertEqual(self.code("pkg-verify " + IID), "OK")
        st = self.call("install-start " + IID, self.key.encode() + b"\n")
        self.assertEqual((st["ok"], st["state"]), (True, "running"))
        self.assertEqual(len(self.w.systemd_runs()), 1)
        run = self.w.systemd_runs()[0]["argv"]
        self.assertIn("RuntimeMaxSec=3600", run)
        i = run.index("/usr/bin/env")
        self.assertEqual(run[i:i + 6], ["/usr/bin/env", "-i", "PATH=" + self.w.path, "HOME=/root", "LANG=C.UTF-8",
                                        "/bin/bash"])
        self.assertNotIn(self.key, " ".join(run))                     # the key goes by a file, never by the argv
        # the environment goInstaller got is exactly the short list
        with open(self.w.gi_calls) as f:
            env = set(json.loads(f.readline())["env"]) - {"PWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING"}  # the shell's
        self.assertEqual(env, {"HOME", "LANG", "PATH"})
        s = self.call("install-status " + IID)
        self.assertEqual((s["state"], s["progress"]["state"]), ("done", "done"))
        again = self.call("install-start " + IID, self.key.encode())
        self.assertEqual((again["ok"], again["state"]), (True, "done"))
        self.assertEqual(len(self.w.systemd_runs()), 1)                # no second run
        r = self.call("install-result " + IID)
        self.assertEqual(r["result"]["status"], "ok")
        self.assertEqual(r["result"]["products"][0]["exits"][0]["name"], "k-7f3a9c21-awg2-v4")
        self.assertEqual(nw.mode_of(self.d.replace(self.d, self.R + agent.PKG + "/" + IID) + "/result.json"), 0o600)
        self.assertNotIn(b"PrivateKey", self.journal())
        self.assertNotIn(self.key.encode(), self.journal())
        self.assertEqual(self.code("install-ack " + IID), "OK")
        self.assertFalse(os.path.exists(self.R + agent.PKG + "/" + IID))
        self.assertEqual(self.code("install-result " + IID), "E_NO_SUCH")
        self.assertEqual(self.code("install-ack " + IID), "OK")       # again: nothing to do

    def test_offset_and_repeated_chunk(self):
        self.call("pkg-begin " + IID, self.manifest)
        with open(self.d + "/goinstaller.tar.gz", "rb") as f:
            data = f.read()
        self.assertEqual(self.code("pkg-put %s goinstaller.tar.gz 5" % IID, data[5:100]), "E_PKG_OFFSET")
        self.assertTrue(self.call("pkg-put %s goinstaller.tar.gz 0" % IID, data[:100])["ok"])
        r = self.call("pkg-put %s goinstaller.tar.gz 0" % IID, data[:100])            # the same chunk again
        self.assertEqual((r["code"], r["have"]), ("E_PKG_OFFSET", 100))
        r = self.call("pkg-put %s goinstaller.tar.gz 0" % IID, b"X" * 100)             # or another one at 0
        self.assertEqual(r["code"], "E_PKG_OFFSET")
        self.assertTrue(self.call("pkg-put %s goinstaller.tar.gz 100" % IID, data[100:])["ok"])
        with open(self.R + agent.PKG + "/" + IID + "/goinstaller.tar.gz", "rb") as f:
            self.assertEqual(f.read(), data)
        # more than the manifest says
        self.assertEqual(self.code("pkg-put %s goinstaller.tar.gz %d" % (IID, len(data)), b"x"), "E_PKG_SIZE")
        # pkg-begin again tells what is there (the resume after a drop)
        have = dict((x["file"], x["have"]) for x in self.call("pkg-begin " + IID, self.manifest)["files"])
        self.assertEqual(have["goinstaller.tar.gz"], len(data))
        self.assertEqual(have["goamnezia.tar.gz"], 0)

    def test_a_spoiled_file_is_sent_again(self):
        self.call("pkg-begin " + IID, self.manifest)
        for name in ("goinstaller.tar.gz", "goamnezia.tar.gz", "shield-lists.tar.gz"):
            with open(os.path.join(self.d, name), "rb") as f:
                data = f.read()
            if name == "goamnezia.tar.gz":
                data = data[:-1] + bytes([data[-1] ^ 1])
            self.call("pkg-put %s %s 0" % (IID, name), data)
        r = self.call("pkg-verify " + IID)
        self.assertEqual((r["code"], r["file"]), ("E_PKG_CHECKSUM", "goamnezia.tar.gz"))
        have = dict((x["file"], x["have"]) for x in self.call("pkg-begin " + IID, self.manifest)["files"])
        self.assertEqual(have["goamnezia.tar.gz"], 0)                # dropped: it goes again from the start

    def test_foreign_key(self):
        self.send(self.key, self.d)
        self.call("pkg-verify " + IID)
        foreign, _d, _m = self.w.package(IID, pubkey=nw.OTHER_PUBKEY)
        self.assertEqual(self.code("install-start " + IID, foreign.encode()), "E_KEY_NOT_OURS")
        self.assertEqual(self.w.systemd_runs(), [])
        # the key of another installation, a broken key, an empty stdin
        other, _d, _m = self.w.package("0123456789abcdef")
        self.assertEqual(self.code("install-start " + IID, other.encode()), "E_BAD_REQUEST")
        # the last hex digit of the sum changed (it may be «0» itself: then «1» — never the same key, 1 run in 16)
        bad = self.key[:-1] + ("1" if self.key.endswith("0") else "0")
        self.assertEqual(self.code("install-start " + IID, bad.encode()), "E_KEY_CHECKSUM")
        self.assertEqual(self.code("install-start " + IID, b""), "E_KEY_FORMAT")
        self.assertEqual(self.w.systemd_runs(), [])

    def test_manifest_of_the_key(self):
        """The key names the manifest by its sum: a package swapped under the same iid does not start."""
        self.send(self.key, self.d)
        self.call("pkg-verify " + IID)
        key2, _d, _m = self.w.package(IID, created=1794312000)
        self.assertEqual(self.code("install-start " + IID, key2.encode()), "E_PKG_CHECKSUM")

    def test_dead_run_needs_rollback(self):
        self.w.set_scenario(apply="die")
        self.send(self.key, self.d)
        self.call("pkg-verify " + IID)
        self.assertEqual(self.call("install-start " + IID, self.key.encode())["state"], "running")
        self.assertEqual(self.call("install-status " + IID)["state"], "dead")
        self.assertEqual(self.code("install-result " + IID), "E_NOT_READY")
        self.assertEqual(self.code("install-start " + IID, self.key.encode()), "E_NOT_READY")
        rb = self.call("install-rollback " + IID)
        self.assertEqual(rb["result"]["status"], "ok")
        self.assertEqual(len(self.w.systemd_runs()), 1)

    def test_busy_while_running(self):
        self.send(self.key, self.d)
        self.call("pkg-verify " + IID)
        with open(self.R + "/.units/" + agent.unit(IID) + ".service", "w") as f:
            f.write("active\n")
        os.makedirs(self.R + agent.PKG + "/" + IID, exist_ok=True)
        with open(self.R + agent.PKG + "/" + IID + "/.started", "w") as f:
            f.write("1")
        self.assertEqual(self.call("install-status " + IID)["state"], "running")
        self.assertEqual(self.code("install-ack " + IID), "E_BUSY")
        self.assertEqual(self.code("install-rollback " + IID), "E_BUSY")
        self.assertEqual(self.call("install-start " + IID, self.key.encode())["state"], "running")
        self.assertEqual(self.w.systemd_runs(), [])


def _evil(kind):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tf:
            ok = tarfile.TarInfo("go-installer.sh")
            ok.size = 2
            tf.addfile(ok, io.BytesIO(b"x\n"))
            ti = tarfile.TarInfo({"dotdot": "../../escaped", "abs": "/tmp/kaskad-escaped-abs", "link": "out",
                                  "hardlink": "hard", "dev": "dev", "fifo": "fifo",
                                  "under_link": "out/escaped"}[kind])
            if kind == "link":
                ti.type, ti.linkname = tarfile.SYMTYPE, "/"
            elif kind == "hardlink":
                ti.type, ti.linkname = tarfile.LNKTYPE, "/etc/passwd"
            elif kind == "dev":
                ti.type, ti.devmajor, ti.devminor = tarfile.CHRTYPE, 1, 3
            elif kind == "fifo":
                ti.type = tarfile.FIFOTYPE
            elif kind == "under_link":
                ln = tarfile.TarInfo("out")
                ln.type, ln.linkname = tarfile.SYMTYPE, "/"
                tf.addfile(ln)
            data = b"escaped\n" if ti.type == tarfile.REGTYPE else b""
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data) if data else None)
    return buf.getvalue()


class Unpack(AgentCase):

    def test_unsafe_archives_are_not_unpacked(self):
        for kind in ("dotdot", "abs", "link", "hardlink", "dev", "fifo", "under_link"):
            arc = os.path.join(self.base, kind + ".tar.gz")
            with open(arc, "wb") as f:
                f.write(_evil(kind))
            dest = os.path.join(self.base, "u", "x", "dest-" + kind)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with self.assertRaises(ValueError, msg=kind):
                agent.unpack(arc, dest)
            self.assertFalse(os.path.lexists(dest), kind)                   # nothing left behind
            self.assertFalse(os.path.lexists(os.path.join(self.base, "u", "escaped")), kind)
        self.assertFalse(os.path.lexists("/tmp/kaskad-escaped-abs"))

    def test_unsafe_archive_through_the_door(self):
        """The same through pkg-verify: the file of the manifest with «..» inside — E_PKG_CHECKSUM, dropped."""
        import hashlib
        data = _evil("dotdot")
        m = {"arch": "amd64", "contract": 1, "created": 1, "iid": IID,
             "components": [{"commit": "1" * 40, "file": "goinstaller.tar.gz", "name": "goinstaller", "ref": "main",
                             "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "version": "1.3.0"}]}
        self.call("pkg-begin " + IID, json.dumps(m).encode())
        self.call("pkg-put %s goinstaller.tar.gz 0" % IID, data)
        r = self.call("pkg-verify " + IID)
        self.assertEqual((r["code"], r["file"]), ("E_PKG_CHECKSUM", "goinstaller.tar.gz"))
        self.assertFalse(os.path.lexists(self.R + "/var/lib/escaped"))
        self.assertFalse(os.path.lexists(self.R + agent.PKG + "/" + IID + "/goinstaller"))

    def test_bad_manifests(self):
        good = json.loads(self.w.package(IID)[2])
        for change in (lambda m: m.update(iid="0123456789abcdef"),
                       lambda m: m["components"][0].update(file="../x.tar.gz"),
                       lambda m: m["components"][0].update(name="evil", file="evil.tar.gz"),
                       lambda m: m["components"][0].update(size=agent.FILE_MAX + 1),
                       lambda m: m.update(extra=1),
                       lambda m: m["components"].append(dict(m["components"][0]))):
            m = json.loads(json.dumps(good))
            change(m)
            self.assertEqual(self.code("pkg-begin " + IID, json.dumps(m).encode()), "E_BAD_REQUEST")
        self.assertEqual(self.code("pkg-begin " + IID, b"not json"), "E_BAD_REQUEST")


class Unenroll(AgentCase):

    def test_unenroll_leaves_nothing_of_the_gateway(self):
        with open(self.R + "/.user-kaskad", "w"):
            pass
        os.makedirs(self.R + "/etc/sudoers.d", exist_ok=True)
        os.makedirs(self.R + "/usr/local/sbin", exist_ok=True)
        for p in ("/etc/sudoers.d/kaskad-node", agent.NODE, agent.SELF):
            with open(self.R + p, "w") as f:
                f.write("x\n")
        os.makedirs(self.R + agent.PKG + "/" + IID)
        with open(self.R + agent.ROOT_AK, "w") as f:
            f.write("ssh-ed25519 AAAAmine me@laptop\nrestrict ssh-ed25519 AAAAx kaskad-setup:%s\n" % IID)
        self.assertEqual(self.code("unenroll", b"{}"), "E_BAD_REQUEST")             # no confirmation
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertEqual(self.w.leftovers(), ["/usr/local/sbin/kaskad-node", "/home/kaskad", "/.user-kaskad"])
        self.assertEqual(self.w.fire_timers(), 1)                       # the user and the program go a moment later
        self.assertEqual(self.w.leftovers(), [])
        with open(self.R + agent.ROOT_AK) as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAAmine me@laptop\n")      # the person's own keys stay
        self.assertFalse(os.path.exists(self.R + agent.POLICY))
        self.assertFalse(os.path.exists(self.R + agent.LOG))

    def test_unenroll_never_removes_through_a_link(self):
        """REV-NODE-RETAKE N2: /home/kaskad/.ssh is kaskad's — a link of his to /root/.ssh: root's authorized_keys
        stays (the file goes by its name in .ssh opened without following a link)."""
        victim = self.R + "/root/.ssh"
        os.makedirs(victim, exist_ok=True)
        with open(victim + "/authorized_keys", "w") as f:
            f.write("ssh-ed25519 AAAAmine me@laptop\n")
        shutil.rmtree(self.R + "/home/kaskad/.ssh")
        os.symlink(victim, self.R + "/home/kaskad/.ssh")
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        with open(victim + "/authorized_keys") as f:
            self.assertEqual(f.read(), "ssh-ed25519 AAAAmine me@laptop\n")

    def test_unenroll_waits_for_a_running_installation(self):
        os.makedirs(self.R + agent.PKG + "/" + IID)
        with open(self.R + "/.units/" + agent.unit(IID) + ".service", "w") as f:
            f.write("active\n")
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "E_BUSY")
        self.assertTrue(os.path.exists(self.R + agent.AK))


class OsRelease(AgentCase):
    """Н-35: /etc/os-release is a link (../usr/lib/os-release) on Ubuntu 24.04 and Debian 12 — the fact is read
    through it; the files the mediator writes and the package are still read without following a link."""

    def os_of(self):
        return self.call("info")["node"]["os"]

    def test_link_followed(self):
        self.assertTrue(os.path.islink(self.R + "/etc/os-release"))     # the world has the real form
        self.assertEqual(self.os_of(), "ubuntu-24.04")
        self.w.facts(os_id="debian", ver="12")
        self.assertEqual(self.os_of(), "debian-12")
        # /etc/os-release wins over /usr/lib/os-release (os-release(5)) — through its link, wherever it points
        with open(self.R + "/usr/lib/os-release.d12", "w") as f:
            f.write('ID=debian\nVERSION_ID="13"\n')
        os.unlink(self.R + "/etc/os-release")
        os.symlink("../usr/lib/os-release.d12", self.R + "/etc/os-release")
        self.assertEqual(self.os_of(), "debian-13")

    def test_usr_lib_when_etc_is_missing(self):
        os.unlink(self.R + "/etc/os-release")
        self.assertEqual(self.os_of(), "ubuntu-24.04")

    def test_no_id_or_version_is_unknown(self):
        for text in ("", "PRETTY_NAME=x\n", "ID=ubuntu\n", 'VERSION_ID="24.04"\n'):
            with open(self.R + "/usr/lib/os-release", "w") as f:
                f.write(text)
            self.assertEqual(self.os_of(), "unknown", repr(text))
        os.unlink(self.R + "/usr/lib/os-release")
        os.makedirs(self.R + "/usr/lib/os-release")                     # a link to a directory: not a file
        self.assertEqual(self.os_of(), "unknown")

    def test_written_files_never_through_a_link(self):
        os.symlink(self.R + "/usr/lib/os-release", self.R + "/x-link")
        self.assertIsNone(agent._read(self.R + "/x-link", 1 << 16))
        self.assertIsNotNone(agent._read(self.R + "/x-link", 1 << 16, follow=True))
        self.assertIsNone(agent._json_file(self.R + "/x-link"))


class SetupDrop(AgentCase):
    """NODE-K1 «не закрыто»: the connection drops right after ``useradd`` of the setup — node.json of this nid is
    already there, so the undo of the gateway removes the user kaskad it made (no foreign user is touched: З-3б)."""

    NID = "n-0123abcd"

    def test_drop_after_useradd_undone(self):
        os.unlink(self.R + agent.AK)
        shutil.rmtree(self.R + "/etc/kaskad-node")                       # a clean node (NODE-RETAKE: what was there stays)
        nw._exe(self.w.stubs + "/passwd", "#!/bin/sh\nkill -9 $PPID\n")      # the session dies after useradd
        src = self.w.agent_source()
        text = scripts.setup(self.NID, IID, nw.PUBKEY, src, "SHA256:" + "A" * 43, 1794312600, root=self.R,
                             path=self.w.path)
        p = subprocess.run(["/bin/bash", "-s"], input=text.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env={"PATH": self.w.path, "LANG": "C"})
        self.assertNotEqual(p.returncode, 0)
        self.assertTrue(os.path.exists(self.R + "/.user-kaskad"))       # the user made, the session gone
        with open(self.R + agent.NODE) as f:
            self.assertEqual(json.load(f)["nid"], self.NID)
        nw._exe(self.w.stubs + "/passwd", "#!/bin/sh\nexit 0\n")
        p = subprocess.run(["/bin/bash", "-s"], input=scripts.undo(self.NID, root=self.R, path=self.w.path).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"PATH": self.w.path, "LANG": "C"})
        self.assertTrue(json.loads(p.stdout.decode().strip().splitlines()[-1])["ok"])
        self.assertEqual(self.w.leftovers(), [])

    def test_node_json_before_useradd(self):
        text = scripts.setup(self.NID, IID, nw.PUBKEY, b"x", "SHA256:" + "A" * 43, 1794312600)
        self.assertLess(text.index('etc/kaskad-node/node.json" || die node'), text.index("useradd --system"))


class Undo(AgentCase):
    """The undo of Ш5 (the answer of the setup lost, the gateway gives up) touches only the node of this gateway: its
    node.json with this nid. A user kaskad of someone else stays as it is."""

    NID = "n-0123abcd"

    def undo(self):
        p = subprocess.run(["/bin/bash", "-s"], input=scripts.undo(self.NID, root=self.R, path=self.w.path).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"PATH": self.w.path, "LANG": "C"})
        return json.loads(p.stdout.decode().strip().splitlines()[-1])

    def setUp(self):
        super().setUp()
        with open(self.R + "/.user-kaskad", "w"):
            pass
        os.makedirs(self.R + "/usr/local/sbin", exist_ok=True)
        with open(self.R + agent.SELF, "w") as f:
            f.write("x\n")

    def test_no_node_json_nothing_touched(self):
        before = self.w.leftovers()
        self.assertIn("/.user-kaskad", before)
        self.assertTrue(self.undo()["ok"])
        self.assertEqual(self.w.leftovers(), before)                    # userdel not called, the files stay
        self.assertTrue(os.path.exists(self.R + agent.AK))

    def test_other_gateway_refused(self):
        with open(self.R + agent.NODE, "w") as f:
            json.dump({"nid": "n-ffffffff"}, f)
        before = self.w.leftovers()
        self.assertEqual(self.undo()["code"], "E_SETUP_FAILED")
        self.assertEqual(self.w.leftovers(), before)

    def test_our_node_undone(self):
        with open(self.R + agent.NODE, "w") as f:
            json.dump({"nid": self.NID}, f)
        self.assertTrue(self.undo()["ok"])
        self.assertEqual(self.w.leftovers(), [])


class Retake(AgentCase):
    """NODE-RETAKE (owner 13.11: a node of a reinstalled Kaskad could not be added — «user_exists», a dead end). The
    setup refuses another gateway's node (node.json of another nid) and what one left (the user kaskad of the profile,
    no node.json) without touching a byte; ``take`` — the person agreed — swaps node.json, the mediator, policy,
    sudoers and authorized_keys (the old key gone, the old sessions killed), the user kept; a failure anywhere (in the
    script or after it — the gateway's undo) puts the management of the Kaskad before back byte for byte."""

    NID, OLD = "n-0123abcd", "n-ffffffff"
    OLD_AK = 'restrict,command="sudo -n /usr/local/sbin/kaskad-node --ssh" %s kaskad-node:n-ffffffff' % nw._pub(b"old")
    FP = "SHA256:" + "A" * 43

    def setUp(self):
        super().setUp()
        shutil.rmtree(self.R + "/etc/kaskad-node")                        # AgentCase's own files: a clean node first
        shutil.rmtree(self.R + "/home/kaskad")
        self.src = self.w.agent_source()
        self.pk = self.w.stubs + "/pkill"
        nw._exe(self.pk, '#!/bin/sh\necho "$*" >> "%s/.pkill"\n' % self.R)

    def other(self, node=True, user=True, **profile):
        """The management of another Kaskad on the node: node.json of its nid, its mediator, policy, sudoers, the user
        kaskad (``profile`` — what differs from a Kaskad's) with its key."""
        os.makedirs(self.R + "/etc/kaskad-node", 0o755)
        if node:
            with open(self.R + agent.NODE, "w") as f:
                f.write('{"enrolled":1,"iid":"00000000000000aa","nid":"%s","pubkey_fp":"old"}\n' % self.OLD)
            os.chmod(self.R + agent.NODE, 0o600)
        with open(self.R + agent.POLICY, "w") as f:
            f.write('{"actions":["version"],"contract":1}\n')
        for p, text, mode in ((agent.SELF, b"# the mediator of the Kaskad before\n", 0o755),
                              ("/etc/sudoers.d/kaskad-node", b"kaskad ALL=(root) NOPASSWD: /old\n", 0o440)):
            os.makedirs(os.path.dirname(self.R + p), exist_ok=True)
            if os.path.lexists(self.R + p):
                os.unlink(self.R + p)                                   # 0440: written anew, not over
            with open(self.R + p, "wb") as f:
                f.write(text)
            os.chmod(self.R + p, mode)
        for d in (self.R + "/var/lib/kaskad-node", self.R + agent.PKG, self.R + agent.PKG + "/00000000000000aa"):
            os.makedirs(d, exist_ok=True)
            os.chmod(d, 0o700)                                          # as the setup of the Kaskad before made them
        os.chmod(self.R + "/etc/sudoers.d", 0o755)
        if user:
            self.w.kaskad_user(ak=[self.OLD_AK], **profile)

    def files(self):
        """Every file and directory of the node that the setup may touch: {path: (kind, mode, bytes)}."""
        out = {}
        # k3-select: dirs=!* — the tree of the sandbox node (a temp root), no folder of the repository
        for top in ("/etc", "/usr/local/sbin", "/home", "/var/lib", "/.user-kaskad"):
            base = self.R + top
            if os.path.isfile(base):
                with open(base, "rb") as f:
                    out[top] = ("f", 0, f.read())
                continue
            for dp, dn, fn in os.walk(base):
                for n in dn + fn:
                    p = os.path.join(dp, n)
                    st = os.lstat(p)
                    rel = p[len(self.R):]
                    if os.path.islink(p):
                        out[rel] = ("l", 0, os.readlink(p).encode())
                    elif os.path.isdir(p):
                        out[rel] = ("d", st.st_mode & 0o7777, b"")
                    else:
                        with open(p, "rb") as f:
                            out[rel] = ("f", st.st_mode & 0o7777, f.read())
        return out

    def run_script(self, text):
        p = subprocess.run(["/bin/bash", "-s"], input=text.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env={"PATH": self.w.path, "LANG": "C"}, timeout=60)
        return json.loads(p.stdout.decode().strip().splitlines()[-1])

    def setup_(self, take=False, src=None):
        return self.run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src if src is None else src, self.FP,
                                             1794312600, take=take, root=self.R, path=self.w.path))

    def read(self, p):
        with open(self.R + p, "rb") as f:
            return f.read()

    def test_other_gateway_refused_byte_identical(self):
        """BUG 1: «other_gateway» ran with FRESH=1 — undo removed the other gateway's node.json, mediator and sudoers
        (the next try then hit «user_exists»). Now nothing of the node changes."""
        self.other()
        before = self.files()
        self.assertEqual(self.setup_(), {"code": "E_SETUP_FAILED", "message": "other_gateway", "ok": False})
        self.assertEqual(self.files(), before)
        self.assertFalse(os.path.exists(self.R + "/.pkill"))

    def test_left_user_refused_byte_identical(self):
        """What a Kaskad left (the user kaskad of its profile, its key; no node.json) — «user_exists», untouched."""
        self.other(node=False)
        os.unlink(self.R + agent.SELF)
        before = self.files()
        self.assertEqual(self.setup_()["message"], "user_exists")
        self.assertEqual(self.files(), before)

    def test_refusal_before_any_write_on_our_own_node(self):
        """A command missing on a node of this nid: refused before a write — the files stay (FRESH=1 removed them)."""
        self.other()
        with open(self.R + agent.NODE, "w") as f:
            f.write('{"nid":"%s"}\n' % self.NID)
        os.unlink(self.w.stubs + "/useradd")
        before = self.files()
        self.assertEqual(self.setup_()["message"], "no_useradd")
        self.assertEqual(self.files(), before)

    def test_foreign_user_refused_even_with_consent(self):
        """A user kaskad Kaskad did not make — refused with or without ``take``, nothing touched."""
        cases = {"shell": dict(shell="/bin/bash"), "uid": dict(uid=1001), "home": dict(home="/srv/kaskad"),
                 "password": dict(password="$6$salt$hash")}
        for why, profile in sorted(cases.items()):
            for take in (False, True):
                with self.subTest(why=why, take=take):
                    self.tearDown_world()
                    self.other(**profile)
                    before = self.files()
                    self.assertEqual(self.setup_(take=take)["message"], "user_foreign")
                    self.assertEqual(self.files(), before)
        for why in ("ssh_link", "not_in_passwd"):
            with self.subTest(why=why):
                self.tearDown_world()
                self.other()
                if why == "ssh_link":                                  # root would write through it
                    shutil.rmtree(self.R + "/home/kaskad/.ssh")
                    os.symlink(self.R + "/etc", self.R + "/home/kaskad/.ssh")
                else:                                                  # ``id kaskad`` knows him, /etc/passwd does not
                    with open(self.R + "/etc/passwd", "w"):
                        pass
                before = self.files()
                self.assertEqual(self.setup_(take=True)["message"], "user_foreign")
                self.assertEqual(self.files(), before)

    def tearDown_world(self):
        for p in ("/etc/kaskad-node", "/home/kaskad", "/var/lib/kaskad-node", scripts.PREV):
            if os.path.islink(self.R + p):
                os.unlink(self.R + p)
            shutil.rmtree(self.R + p, ignore_errors=True)
        subprocess.run([sys.executable, nw.USERS_STUB, self.R, "del"], check=True)

    def test_take_over_swaps_the_management(self):
        self.other()
        uid_line = [x for x in self.read("/etc/passwd").decode().splitlines() if x.startswith("kaskad:")]
        self.assertEqual(self.setup_(take=True), {"code": "OK", "message": "", "ok": True})
        self.assertEqual(json.loads(self.read(agent.NODE))["nid"], self.NID)
        self.assertEqual(self.read(agent.AK).decode().splitlines(),
                         ['restrict,command="sudo -n /usr/local/sbin/kaskad-node --ssh" %s kaskad-node:%s'
                          % (nw.PUBKEY, self.NID)])                     # the old gateway's line is gone: no double control
        self.assertEqual(self.read(agent.SELF), self.src)
        self.assertEqual(self.read(agent.POLICY).decode().strip(), scripts.policy_json())
        self.assertIn(b"NOPASSWD: /usr/local/sbin/kaskad-node --ssh", self.read("/etc/sudoers.d/kaskad-node"))
        self.assertEqual([x for x in self.read("/etc/passwd").decode().splitlines() if x.startswith("kaskad:")],
                         uid_line)                                      # the same user, not made again
        self.assertIn("-KILL -u kaskad", self.read("/.pkill").decode())   # the sessions of the Kaskad before end
        self.assertEqual(self.read(scripts.PREV + "/by").decode().strip(), self.NID)   # kept until the sign-in
        self.assertEqual(self.run_script(scripts.commit(self.NID, root=self.R, path=self.w.path))["ok"], True)
        self.assertFalse(os.path.lexists(self.R + scripts.PREV))
        self.assertEqual(json.loads(self.read(agent.NODE))["nid"], self.NID)

    def test_take_over_of_what_was_left(self):
        """The owner's case: no node.json, the user kaskad of a Kaskad with its key — taken with consent."""
        self.other(node=False)
        self.assertTrue(self.setup_(take=True)["ok"])
        self.assertEqual(json.loads(self.read(agent.NODE))["nid"], self.NID)
        self.assertNotIn("n-ffffffff", self.read(agent.AK).decode())

    def test_failed_take_over_puts_the_management_back(self):
        """A failure inside the setup (visudo refuses; the new mediator does not run — after authorized_keys was
        swapped): every file of the Kaskad before back byte for byte, modes too; PREV gone."""
        for fail in ("sudoers_check", "agent_run"):
            with self.subTest(fail=fail):
                self.tearDown_world()
                self.other()
                before = self.files()
                src = None
                if fail == "sudoers_check":
                    nw._exe(self.w.stubs + "/visudo", "#!/bin/sh\nexit 1\n")
                else:
                    src = b"import sys\n"                               # no «ok»: the version is not answered
                self.assertEqual(self.setup_(take=True, src=src)["message"], fail)
                self.assertEqual(self.files(), before)
                nw._exe(self.w.stubs + "/visudo", '#!/bin/sh\n[ -f "$2" ] && grep -q "kaskad ALL=(root) NOPASSWD: '
                                                  '/usr/local/sbin/kaskad-node --ssh" "$2"\n')

    def test_gateway_undo_after_take_over_puts_it_back(self):
        """The setup went through, the gateway could not sign in as kaskad (``undo`` of this nid before ``commit``): the
        management of the Kaskad before is back, byte for byte."""
        self.other()
        before = self.files()
        self.assertTrue(self.setup_(take=True)["ok"])
        self.assertNotEqual(self.files(), before)
        self.assertTrue(self.run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        self.assertEqual(self.files(), before)
        # another gateway's undo never takes this PREV
        self.assertTrue(self.setup_(take=True)["ok"])
        self.assertEqual(self.run_script(scripts.undo("n-99999999", root=self.R, path=self.w.path))["message"],
                         "other_gateway")
        self.assertTrue(os.path.isdir(self.R + scripts.PREV))

    def test_fresh_setup_leaves_no_prev(self):
        self.assertTrue(self.setup_()["ok"])
        self.assertFalse(os.path.lexists(self.R + scripts.PREV))
        self.assertTrue(self.run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        self.assertEqual(self.w.leftovers(), [])

    def test_the_flag_is_a_fixed_word(self):
        for bad in ("1", 1, None, "yes"):
            with self.assertRaises(ValueError):
                scripts.setup(self.NID, IID, nw.PUBKEY, b"x", self.FP, 1, take=bad)
        for take, word in ((False, "TAKE=0"), (True, "TAKE=1")):
            text = scripts.setup(self.NID, IID, nw.PUBKEY, b"x", self.FP, 1, take=take)
            self.assertEqual([x for x in text.splitlines() if x.startswith("TAKE=")], [word])

    def test_probe_says_who_holds_the_node(self):
        def who():
            p = subprocess.run(["/bin/bash", "-s"], input=scripts.probe(self.src, root=self.R, path=self.w.path).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"PATH": self.w.path, "LANG": "C"},
                               timeout=60)
            return [x for x in p.stdout.decode().splitlines() if x.startswith("KASKAD-WHO ")]
        self.assertEqual(who(), ["KASKAD-WHO none - none"])
        self.other()
        self.assertEqual(who(), ["KASKAD-WHO here n-ffffffff left"])
        with open(self.R + agent.NODE, "w") as f:
            f.write('{"nid": "n-ffffffff; rm -rf /"}')                   # a nid not of the form — «-»
        self.assertEqual(who(), ["KASKAD-WHO here - left"])
        self.tearDown_world()
        self.other(node=False, shell="/bin/bash")
        self.assertEqual(who(), ["KASKAD-WHO none - foreign"])

    # ── REV-NODE-RETAKE: the fixes of the review ──────────────────────────────

    def who(self):
        p = subprocess.run(["/bin/bash", "-s"], input=scripts.probe(self.src, root=self.R, path=self.w.path).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"PATH": self.w.path, "LANG": "C"},
                           timeout=60)
        return [x for x in p.stdout.decode().splitlines() if x.startswith("KASKAD-WHO ")]

    def test_snapshot_cut_short_touches_nothing(self):
        """S1: ``cp`` fails half-way (a full disk) — the partial copy was put over the live file of the Kaskad before
        (authorized_keys 0600 with its key -> 0644 and empty; node.json with the whole directory). Now a copy goes to
        «.part», «done» marks it whole, and a PREV without «done» is only removed: the node byte for byte."""
        for what in ("*authorized_keys", "*etc/kaskad-node", "*sbin/kaskad-node", "*sudoers.d/kaskad-node"):
            with self.subTest(what=what):
                self.tearDown_world()
                self.other()
                before = self.files()
                nw._exe(self.w.stubs + "/cp", '#!/bin/sh\ncase "$2" in %s) : > "$3"; exit 1;; esac\nexec /bin/cp "$@"\n'
                        % what)
                self.assertEqual(self.setup_(take=True)["message"], "snapshot")
                os.unlink(self.w.stubs + "/cp")
                self.assertEqual(self.files(), before)
                self.assertFalse(os.path.lexists(self.R + scripts.PREV))

    def test_session_killed_during_the_snapshot_then_undo(self):
        """S1: the session dies while ``cp`` copies (a partial «.part» left, no «done»); the gateway's undo of this nid
        only removes PREV — the files of the Kaskad before are as they were."""
        self.other()
        before = self.files()
        inodes = dict((p, os.stat(self.R + p).st_ino) for p in (agent.NODE, agent.SELF, "/etc/sudoers.d/kaskad-node"))
        nw._exe(self.w.stubs + "/cp", '#!/bin/sh\ncase "$2" in *authorized_keys) : > "$3"; kill -9 $PPID; exit 1;; '
                                     'esac\nexec /bin/cp "$@"\n')
        subprocess.run(["/bin/bash", "-s"], input=scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                                take=True, root=self.R, path=self.w.path).encode(),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={"PATH": self.w.path, "LANG": "C"},
                       timeout=60)
        os.unlink(self.w.stubs + "/cp")
        self.assertTrue(os.path.isdir(self.R + scripts.PREV))
        self.assertFalse(os.path.exists(self.R + scripts.PREV + "/done"))
        self.assertTrue(os.path.exists(self.R + scripts.PREV + "/h.part"))           # never under the name of a copy
        self.assertFalse(os.path.lexists(self.R + scripts.PREV + "/h"))
        self.assertTrue(self.run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        self.assertEqual(self.files(), before)
        self.assertFalse(os.path.lexists(self.R + scripts.PREV))
        self.assertEqual(dict((p, os.stat(self.R + p).st_ino) for p in inodes), inodes)   # not even put back anew

    def test_profile_of_the_user_kaskad(self):
        """N1: a user kaskad with more than Kaskad gives him — the group root (gid 0) or another primary group, a
        member of sudo/docker (root-equivalent), a group with his gid, a crontab, an at job, lingering systemd — is
        «foreign» (refused even with consent), never reused. A user as ``useradd --system`` makes him, on a node with
        the usual groups, is still «left»."""
        groups = "root:x:0:\nadm:x:4:syslog,ubuntu\nsudo:x:27:ubuntu\ndocker:x:999:\n"
        gshadow = "root:*::\nsudo:*::ubuntu\nkaskad:!::\n"

        def world(group=None, gshadow_=None, passwd=None, path=None, uid=998):
            self.tearDown_world()
            for p in ("/var/spool", "/var/lib/systemd", "/etc/group", "/etc/gshadow"):
                if os.path.isdir(self.R + p):
                    shutil.rmtree(self.R + p)
                elif os.path.lexists(self.R + p):
                    os.unlink(self.R + p)
            with open(self.R + "/etc/group", "w") as f:
                f.write(groups)
            self.other(node=False, uid=uid)
            if group is not None:
                with open(self.R + "/etc/group") as f:
                    text = f.read()
                with open(self.R + "/etc/group", "w") as f:
                    f.write(group(text))
            with open(self.R + "/etc/gshadow", "w") as f:
                f.write(gshadow_ or gshadow)
            if passwd is not None:
                with open(self.R + "/etc/passwd") as f:
                    text = f.read()
                with open(self.R + "/etc/passwd", "w") as f:
                    f.write(passwd(text))
            if path is not None:
                os.makedirs(os.path.dirname(self.R + path), exist_ok=True)
                with open(self.R + path, "w") as f:
                    f.write("* * * * * /home/kaskad/x\n")

        world()
        self.assertEqual(self.who(), ["KASKAD-WHO none - left"])         # the plain user of useradd --system
        self.assertTrue(self.setup_(take=True)["ok"])
        foreign = {
            "gid_0": dict(passwd=lambda t: t.replace("kaskad:x:998:998:", "kaskad:x:998:0:")),
            "primary_not_kaskad": dict(passwd=lambda t: t.replace("kaskad:x:998:998:", "kaskad:x:998:27:")),
            "no_group_kaskad": dict(group=lambda t: t.replace("kaskad:x:998:\n", "")),
            "group_kaskad_gid_0": dict(group=lambda t: t.replace("kaskad:x:998:", "kaskad:x:0:"),
                                       passwd=lambda t: t.replace("kaskad:x:998:998:", "kaskad:x:998:0:")),
            "gid_shared": dict(group=lambda t: t + "wheel:x:998:\n"),
            "in_sudo": dict(group=lambda t: t.replace("sudo:x:27:ubuntu", "sudo:x:27:ubuntu,kaskad")),
            "in_docker": dict(group=lambda t: t.replace("docker:x:999:", "docker:x:999:kaskad")),
            "in_own_group": dict(group=lambda t: t.replace("kaskad:x:998:", "kaskad:x:998:kaskad")),
            "gshadow_member": dict(gshadow_="root:*::\nsudo:*::ubuntu,kaskad\nkaskad:!::\n"),
            "gshadow_admin": dict(gshadow_="root:*::\nsudo:*:kaskad:ubuntu\nkaskad:!::\n"),
            "crontab": dict(path="/var/spool/cron/crontabs/kaskad"),
            "crontab_rhel": dict(path="/var/spool/cron/kaskad"),
            "linger": dict(path="/var/lib/systemd/linger/kaskad"),
        }
        if 0 < os.getuid() < 1000:                                        # a file owned by «kaskad»: the runner's uid
            foreign["at_job"] = dict(path="/var/spool/cron/atjobs/a0001401b2c3d4", uid=os.getuid())
        for why, kw in sorted(foreign.items()):
            with self.subTest(why=why):
                world(**kw)
                self.assertEqual(self.who(), ["KASKAD-WHO none - foreign"])
                before = self.files()
                self.assertEqual(self.setup_(take=True)["message"], "user_foreign")
                self.assertEqual(self.files(), before)
        if 0 < os.getuid() < 1000:
            world(uid=os.getuid())                                        # the same uid, no job of his: «left»
            os.makedirs(self.R + "/var/spool/cron/atjobs")
            self.assertEqual(self.who(), ["KASKAD-WHO none - left"])

    def test_restore_and_undo_never_go_through_a_link_of_the_home(self):
        """N2: between the setup and the gateway's undo /home/kaskad/.ssh became a link (the home is kaskad's) to
        /root/.ssh. ``restore`` put the old key line over root's authorized_keys; the undo by node.json removed it.
        Now nothing is written or removed through the link; PREV stays (the copy not put back is not lost)."""
        for take in (True, False):
            with self.subTest(take=take):
                self.tearDown_world()
                if take:
                    self.other()
                victim = self.R + "/root/.ssh"
                os.makedirs(victim, exist_ok=True)
                with open(victim + "/authorized_keys", "w") as f:
                    f.write("ssh-ed25519 OWNER\n")
                self.assertTrue(self.setup_(take=take)["ok"])
                shutil.rmtree(self.R + "/home/kaskad/.ssh")
                os.symlink(victim, self.R + "/home/kaskad/.ssh")
                self.assertTrue(self.run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
                with open(victim + "/authorized_keys") as f:
                    self.assertEqual(f.read(), "ssh-ed25519 OWNER\n")
                self.assertEqual(sorted(os.listdir(victim)), ["authorized_keys"])
                if take:                                                  # the rest of the management is back
                    self.assertEqual(json.loads(self.read(agent.NODE))["nid"], self.OLD)
                    self.assertTrue(os.path.exists(self.R + scripts.PREV + "/h"))

    def test_setup_writes_nothing_through_a_link_made_after_the_check(self):
        """N2: .ssh turned into a link after ``_WHO`` looked (a process of kaskad; here — the stub of ``passwd``, which
        runs after the check and before .ssh is written): ``install -d`` chmod/chown-ed its target and the key went
        into it. Now the setup refuses «ssh_link» right before .ssh and puts the rest back."""
        self.other()
        victim = self.R + "/root/.ssh"
        os.makedirs(victim, exist_ok=True)
        os.chmod(victim, 0o755)
        with open(victim + "/authorized_keys", "w") as f:
            f.write("ssh-ed25519 OWNER\n")
        nw._exe(self.w.stubs + "/passwd", '#!/bin/sh\nrm -rf "%s/home/kaskad/.ssh"\nln -s "%s" "%s/home/kaskad/.ssh"\n'
                % (self.R, victim, self.R))
        self.assertEqual(self.setup_(take=True)["message"], "ssh_link")
        self.assertEqual(os.stat(victim).st_mode & 0o7777, 0o755)
        self.assertEqual(sorted(os.listdir(victim)), ["authorized_keys"])
        with open(victim + "/authorized_keys") as f:
            self.assertEqual(f.read(), "ssh-ed25519 OWNER\n")
        self.assertEqual(json.loads(self.read(agent.NODE))["nid"], self.OLD)
        self.assertEqual(self.read("/usr/local/sbin/kaskad-node"), b"# the mediator of the Kaskad before\n")

    def test_take_over_stops_the_old_kaskad_before_the_first_write(self):
        """N2, nit 7: in a take-over the processes of kaskad end before anything is written (none of them can put a
        link where root writes next) and the «unenroll» the Kaskad before put off is stopped; the sessions it opened
        meanwhile end again after its key is gone from authorized_keys."""
        log = self.R + "/.pkill"
        nw._exe(self.pk, '#!/bin/sh\n{ printf "%%s|" "$*"; cat "%s%s"; } >> "%s"\n' % (self.R, agent.NODE, log))
        nw._exe(self.w.stubs + "/systemctl", '#!/bin/sh\n{ printf "systemctl %%s|" "$*"; cat "%s%s"; } >> "%s"\n'
                % (self.R, agent.NODE, log))
        self.other()
        self.assertTrue(self.setup_(take=True)["ok"])
        calls = [x.split("|")[0] for x in self.read("/.pkill").decode().splitlines() if "|" in x]
        nids = re.findall(r'"nid":"(n-[0-9a-f]{8})"', self.read("/.pkill").decode())
        self.assertEqual(calls, ["systemctl stop kaskad-node-unenroll.timer kaskad-node-unenroll.service",
                                 "-KILL -u kaskad", "-KILL -u kaskad"])
        self.assertEqual(nids, [self.OLD, self.OLD, self.NID])           # before the first write; after the swap

    def test_a_copy_not_put_back_stays(self):
        """Nit 1: a ``mv`` of ``restore`` fails (the copy of node.json's directory): PREV is not removed — the only
        copy of the management before is not lost."""
        self.other()
        self.assertTrue(self.setup_(take=True)["ok"])
        nw._exe(self.w.stubs + "/mv", '#!/bin/sh\ncase "$2" in */kaskad-node-prev/k) exit 1;; esac\nexec /bin/mv "$@"\n')
        self.assertTrue(self.run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        os.unlink(self.w.stubs + "/mv")
        self.assertTrue(os.path.isdir(self.R + scripts.PREV + "/k"))
        self.assertEqual(self.read(scripts.PREV + "/k/node.json").decode().count(self.OLD), 1)
        self.assertEqual(self.read(agent.SELF), b"# the mediator of the Kaskad before\n")   # the rest went back

    def test_unenroll_removes_a_copy_left(self):
        """Nit 6: a take-over whose commit was not answered leaves PREV; ``unenroll`` (delete, «Удалить всё с ноды»)
        removes it with the rest."""
        self.other()
        self.assertTrue(self.setup_(take=True)["ok"])
        self.assertTrue(os.path.isdir(self.R + scripts.PREV))
        os.makedirs(self.R + "/root/.ssh", exist_ok=True)
        with open(self.R + agent.ROOT_AK, "w") as f:
            f.write("ssh-ed25519 AAAAmine me@laptop\n")
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertFalse(os.path.lexists(self.R + scripts.PREV))
        self.w.fire_timers()
        self.assertEqual(self.w.leftovers(), [])


class NeedrestartAndRecovery(AgentCase):
    """Regression tests for Ubuntu 24.04 unattended-upgrades/needrestart incident chain."""

    NID = "n-0123abcd"
    OLD = "n-ffffffff"
    FP = "SHA256:" + "B" * 43

    def setUp(self):
        super().setUp()
        self.src = self.w.agent_source()
        nw._exe(self.w.stubs + "/visudo", "#!/bin/sh\nexit 0\n")
        nw._exe(self.w.stubs + "/chown", "#!/bin/sh\nexit 0\n")
        nw._exe(self.w.stubs + "/useradd", '#!/bin/sh\n: > "%s/.user-kaskad"\n' % self.R)
        nw._exe(self.w.stubs + "/passwd", "#!/bin/sh\nexit 0\n")
        nw._exe(self.w.stubs + "/userdel", '#!/bin/sh\nrm -rf "%s/home/kaskad" "%s/.user-kaskad"\n' % (self.R, self.R))
        nw._exe(self.w.stubs + "/pkill", "#!/bin/sh\nexit 0\n")
        nw._exe(self.w.stubs + "/id", '#!/bin/sh\nif [ "$1" = -u ]; then echo 0; exit 0; fi\n'
                                     '[ -f "%s/.user-kaskad" ]\n' % self.R)

    def _run_script(self, script):
        p = subprocess.run(["/bin/bash", "-s"], input=script.encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env={"PATH": self.w.path, "LANG": "C"}, timeout=60)
        lines = p.stdout.decode().strip().splitlines()
        self.assertTrue(lines, p.stderr.decode())
        return json.loads(lines[-1])

    def test_needrestart_conf_perl_syntax_and_regex(self):
        perl = shutil.which("perl")
        if not perl:
            self.skipTest("perl not available")
        code = ("use strict; use warnings; our %nrconf = (override_rc => { qr(^dbus) => 0 });\n"
                + agent.NEEDRESTART_TEXT
                + "my @m = grep { 'kaskad-node-install-7f3a9c21d4e85b60' =~ $_ } keys %{$nrconf{override_rc}};\n"
                "my @m2 = grep { 'kaskad-node-install-7f3a9c21d4e85b60.service' =~ $_ } keys %{$nrconf{override_rc}};\n"
                "my @m3 = grep { 'kaskad-node-unenroll' =~ $_ } keys %{$nrconf{override_rc}};\n"
                "my @no = grep { 'ssh.service' =~ $_ } keys %{$nrconf{override_rc}};\n"
                "die 'install' unless @m && @m2 && @m3;\n"
                "die 'ssh' if @no;\n"
                "die 'dbus lost' unless exists $nrconf{override_rc}{qr(^dbus)};\n"
                "die 'value' unless $nrconf{override_rc}{qr(^kaskad-node-)} == 0;\n")
        p = subprocess.run([perl, "-e", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr.decode())

    def test_setup_writes_and_undo_removes_owned_needrestart_conf(self):
        confd = self.R + agent.NEEDRESTART_CONFD
        conf = self.R + agent.NEEDRESTART_CONF
        # No /etc/needrestart -> nothing created.
        self.assertTrue(self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       root=self.R, path=self.w.path))["ok"])
        self.assertFalse(os.path.lexists(self.R + agent.NEEDRESTART_DIR))

        # Only needrestart.conf exists -> conf.d created, owned drop-in written; undo removes both.
        os.makedirs(self.R + agent.NEEDRESTART_DIR, exist_ok=True)
        with open(self.R + agent.NEEDRESTART_MAIN, "w") as f:
            f.write("# main\n")
        self.assertTrue(self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       take=False, root=self.R, path=self.w.path))["ok"])
        self.assertTrue(os.path.isfile(conf))
        self.assertEqual(os.stat(conf).st_mode & 0o777, 0o644)
        with open(conf) as f:
            self.assertEqual(f.read(), agent.NEEDRESTART_TEXT)
        # Simulate failure before commit -> undo via node.json removes owned drop-in (conf.d itself stays).
        self.assertTrue(self._run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        self.assertFalse(os.path.lexists(conf))

        # Take-over over existing owned drop-in: restoring after replacing it with a foreign file leaves foreign untouched.
        os.makedirs(confd, exist_ok=True)
        self.w.kaskad_user()
        with open(conf, "w") as f:
            f.write(agent.NEEDRESTART_TEXT)
        self.assertTrue(self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       take=True, root=self.R, path=self.w.path))["ok"])
        other_nid = "n-eeeeeeee"
        self.assertTrue(self._run_script(scripts.setup(other_nid, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       take=True, root=self.R, path=self.w.path))["ok"])
        admin_override = "# admin override\n$nrconf{override_rc}{qr(^bar)} = 0;\n"
        with open(conf, "w") as f:
            f.write(admin_override)
        self.assertTrue(self._run_script(scripts.undo(other_nid, root=self.R, path=self.w.path))["ok"])
        with open(conf) as f:
            self.assertEqual(f.read(), admin_override)
        # Re-establish owned drop-in and verify take-over undo restores previous owned copy cleanly.
        os.makedirs(confd, exist_ok=True)
        self.w.kaskad_user()
        with open(conf, "w") as f:
            f.write(agent.NEEDRESTART_TEXT)
        third_nid = "n-dddddddd"
        self.assertTrue(self._run_script(scripts.setup(third_nid, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       take=True, root=self.R, path=self.w.path))["ok"])
        self.assertTrue(self._run_script(scripts.undo(third_nid, root=self.R, path=self.w.path))["ok"])
        with open(conf) as f:
            self.assertEqual(f.read(), agent.NEEDRESTART_TEXT)
        os.unlink(conf)
        shutil.rmtree(self.R + scripts.PREV, ignore_errors=True)
        shutil.rmtree(self.R + "/etc/kaskad-node", ignore_errors=True)
        for p in ("/etc/passwd", "/etc/shadow", "/etc/group", "/.user-kaskad"):
            try:
                os.unlink(self.R + p)
            except OSError:
                pass
        shutil.rmtree(self.R + "/home/kaskad", ignore_errors=True)

        # Concurrent conf.d creation between snapshot and write does not abort setup and does not drop conf.d.
        shutil.rmtree(confd)
        nw._exe(self.w.stubs + "/passwd", '#!/bin/sh\nmkdir -p "%s"\nexit 0\n' % confd)
        self.assertTrue(self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       root=self.R, path=self.w.path))["ok"])
        self.assertTrue(os.path.isfile(conf))
        self.assertTrue(os.path.isdir(confd))
        nw._exe(self.w.stubs + "/passwd", "#!/bin/sh\nexit 0\n")
        self.assertTrue(self._run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        self.assertTrue(os.path.isdir(confd))
        self.assertFalse(os.path.lexists(conf))

        # Failure mid-setup restores/cleans up conf.d created by setup.
        shutil.rmtree(confd, ignore_errors=True)
        nw._exe(self.w.stubs + "/passwd", "#!/bin/sh\nexit 1\n")
        res = self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                             root=self.R, path=self.w.path))
        self.assertFalse(res["ok"])
        self.assertFalse(os.path.lexists(conf))
        self.assertFalse(os.path.lexists(confd))
        nw._exe(self.w.stubs + "/passwd", "#!/bin/sh\nexit 0\n")

        # Foreign 99-kaskad-node.conf (no marker) is never overwritten or removed.
        os.makedirs(confd, exist_ok=True)
        foreign = "# custom admin override\n$nrconf{override_rc}{qr(^foo)} = 0;\n"
        with open(conf, "w") as f:
            f.write(foreign)
        self.assertTrue(self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       root=self.R, path=self.w.path))["ok"])
        with open(conf) as f:
            self.assertEqual(f.read(), foreign)
        self.assertTrue(self._run_script(scripts.undo(self.NID, root=self.R, path=self.w.path))["ok"])
        with open(conf) as f:
            self.assertEqual(f.read(), foreign)

        # Symlinked conf.d is never followed.
        shutil.rmtree(confd)
        victim = self.R + "/tmp/nr-victim"
        os.makedirs(victim, exist_ok=True)
        os.symlink(victim, confd)
        self.assertTrue(self._run_script(scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600,
                                                       root=self.R, path=self.w.path))["ok"])
        self.assertEqual(os.listdir(victim), [])

    def test_setup_bash_syntax(self):
        for s in (scripts.setup(self.NID, IID, nw.PUBKEY, self.src, self.FP, 1794312600, root=self.R, path=self.w.path),
                  scripts.undo(self.NID, root=self.R, path=self.w.path)):
            p = subprocess.run(["/bin/bash", "-n"], input=s.encode(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 0, p.stderr.decode())

    def test_unenroll_needrestart_ownership_and_symlinks(self):
        confd = self.R + agent.NEEDRESTART_CONFD
        conf = self.R + agent.NEEDRESTART_CONF
        os.makedirs(confd, exist_ok=True)
        with open(conf, "w") as f:
            f.write(agent.NEEDRESTART_TEXT)
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertFalse(os.path.lexists(conf))

        # Restore policy.json (removed by previous unenroll) before testing foreign/symlink cases.
        def _restore_policy():
            os.makedirs(self.R + "/etc/kaskad-node", exist_ok=True)
            with open(self.R + agent.POLICY, "w") as pf:
                pf.write(scripts.policy_json())
            os.chmod(self.R + agent.POLICY, 0o644)

        # Foreign file stays.
        _restore_policy()
        with open(conf, "w") as f:
            f.write("# foreign\n")
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertTrue(os.path.isfile(conf))

        # Symlinked file stays and target is untouched.
        _restore_policy()
        os.unlink(conf)
        target = self.R + "/tmp/keep-me"
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w") as f:
            f.write(agent.NEEDRESTART_TEXT)
        os.symlink(target, conf)
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertTrue(os.path.isfile(target))
        self.assertTrue(os.path.islink(conf))

        # FIFO in place of drop-in does not block unenroll and is left untouched.
        _restore_policy()
        os.unlink(conf)
        os.mkfifo(conf)
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertTrue(os.path.exists(conf))
        os.unlink(conf)

        # Symlinked /etc/needrestart/conf.d is ignored.
        _restore_policy()
        shutil.rmtree(confd)
        nr_tgt = self.R + "/tmp/nr-dir-keep"
        os.makedirs(nr_tgt, exist_ok=True)
        with open(nr_tgt + "/99-kaskad-node.conf", "w") as f:
            f.write(agent.NEEDRESTART_TEXT)
        os.symlink(nr_tgt, confd)
        self.assertEqual(self.code("unenroll", b'{"confirm": "unenroll"}'), "OK")
        self.assertTrue(os.path.isfile(nr_tgt + "/99-kaskad-node.conf"))

    def test_install_start_guard_prevents_second_exec_on_restart(self):
        key, d, _m = self.w.package(IID, created=1794312600)
        self.send(key, d)
        self.call("pkg-verify " + IID)
        self.w.set_scenario(apply="die")
        self.assertEqual(self.call("install-start " + IID, key.encode())["state"], "running")
        runs = self.w.systemd_runs()
        self.assertEqual(len(runs), 1)
        argv = runs[0]["argv"]
        exec_guard = agent._pkg(IID) + "/.exec-started"
        self.assertIn("Restart=no", argv)
        self.assertIn("ConditionPathExists=!" + exec_guard, argv)
        self.assertTrue(os.path.isfile(exec_guard))
        # Simulate external systemctl restart bypassing ConditionPathExists: re-run ExecStart command directly.
        idx = argv.index(sys.executable) if sys.executable in argv else argv.index("/usr/bin/python3")
        calls_file = self.w.gi_calls
        if os.path.exists(calls_file):
            with open(calls_file) as f:
                before = f.read()
        else:
            before = ""
        p = subprocess.run(argv[idx:], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        if os.path.exists(calls_file):
            with open(calls_file) as f:
                after = f.read()
        else:
            after = ""
        self.assertEqual(after, before)
        self.assertFalse(os.path.exists(agent._pkg(IID) + "/result.json"))
        self.assertEqual(self.call("install-status " + IID)["state"], "dead")

    def test_install_start_timeout_preserves_exec_guard(self):
        key, d, _m = self.w.package(IID, created=1794312600)
        self.send(key, d)
        self.call("pkg-verify " + IID)
        guard = agent._pkg(IID) + "/.exec-started"
        def timeout_run(argv, **kw):
            open(guard, "w").close()
            return 124, "", "timeout"
        with mock.patch.object(agent, "run", side_effect=timeout_run):
            self.assertEqual(self.code("install-start " + IID, key.encode()), "E_INTERNAL")
        self.assertTrue(os.path.exists(guard))
        self.assertTrue(os.path.exists(agent._pkg(IID) + "/.started"))
        self.assertEqual(self.code("install-start " + IID, key.encode()), "E_NOT_READY")

    def test_exec_once_guard_positive_first_run(self):
        guard = self.R + "/tmp/exec-guard"
        os.makedirs(os.path.dirname(guard), exist_ok=True)
        marker = self.R + "/tmp/exec-ran"
        p = subprocess.run([sys.executable, "-I", "-c", agent._EXEC_ONCE_GUARD, guard,
                            sys.executable, "-c", "open(%r, 'w').write('ok')" % marker],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr.decode())
        self.assertTrue(os.path.isfile(guard))
        self.assertEqual(os.stat(guard).st_mode & 0o777, 0o600)
        self.assertTrue(os.path.isfile(marker))
        os.unlink(marker)
        p2 = subprocess.run([sys.executable, "-I", "-c", agent._EXEC_ONCE_GUARD, guard,
                             sys.executable, "-c", "open(%r, 'w').write('bad')" % marker],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(p2.returncode, 0, p2.stderr.decode())
        self.assertFalse(os.path.exists(marker))

    def test_install_start_refuses_existing_exec_guard_and_cleans_on_failure(self):
        key, d, _m = self.w.package(IID, created=1794312600)
        self.send(key, d)
        self.call("pkg-verify " + IID)
        guard = agent._pkg(IID) + "/.exec-started"
        open(guard, "w").close()
        self.assertEqual(self.code("install-start " + IID, key.encode()), "E_NOT_READY")
        os.unlink(guard)
        nw._exe(self.w.stubs + "/systemd-run", "#!/bin/sh\nexit 1\n")
        self.assertEqual(self.code("install-start " + IID, key.encode()), "E_INTERNAL")
        self.assertFalse(os.path.exists(guard))
        self.assertFalse(os.path.exists(agent._pkg(IID) + "/.started"))

    def test_probe_pending_rollback_and_partial_products(self):
        # Clean node.
        p0 = self.call("probe", ssh=False, env={})
        self.assertIsNone(p0["pending_rollback"])
        self.assertEqual(p0["partial_products"], [])

        # Unfinished journal.json without done.json.
        ik = self.R + agent.INSTALL_KEY_DIR + "/" + IID
        os.makedirs(ik, exist_ok=True)
        with open(ik + "/journal.json", "w") as f:
            f.write("{}")
        p1 = self.call("probe", ssh=False, env={})
        self.assertEqual(p1["pending_rollback"], IID)

        # Completed done.json clears it.
        with open(ik + "/done.json", "w") as f:
            json.dump({"status": "ok", "rolled_back": False}, f)
        self.assertIsNone(self.call("probe", ssh=False, env={})["pending_rollback"])

        # Failed + rolled_back=False flags pending again; corrupt/incomplete done.json falls back to journal.json.
        for done_doc, want in (
            ({"status": "failed", "rolled_back": False}, IID),
            ({}, IID),
            ({"status": "failed"}, IID),
            ({"status": "partial"}, IID),
            ({"status": "failed", "rolled_back": None}, IID),
            ({"status": "ok", "rolled_back": False}, None),
            ({"status": "failed", "rolled_back": True}, None),
            ({"status": "refused", "rolled_back": False}, IID),
            ({"status": "refused", "rolled_back": True}, None),
        ):
            with open(ik + "/done.json", "w") as f:
                json.dump(done_doc, f)
            self.assertEqual(self.call("probe", ssh=False, env={})["pending_rollback"], want, done_doc)

        # Symlinked journal.json is ignored.
        shutil.rmtree(ik)
        os.makedirs(ik, exist_ok=True)
        tgt = self.R + "/tmp/fake-journal"
        os.makedirs(os.path.dirname(tgt), exist_ok=True)
        open(tgt, "w").close()
        os.symlink(tgt, ik + "/journal.json")
        self.assertIsNone(self.call("probe", ssh=False, env={})["pending_rollback"])

        # Additive pending_rollback from goInstaller caps JSON.
        shutil.rmtree(self.R + agent.INSTALL_KEY_DIR)
        self.w.goinstall()
        with mock.patch.object(agent, "_probe_caps",
                               return_value=({"goinstaller": "ok", "products": {}}, IID)):
            self.assertEqual(self.call("probe", ssh=False, env={})["pending_rollback"], IID)
        self.assertEqual(agent._pending_from_caps({"pending_rollback": {"iid": IID}}), IID)
        self.assertEqual(agent._pending_from_caps({"pending_rollback": [IID]}), IID)
        self.assertIsNone(agent._pending_from_caps({"pending_rollback": "not-an-iid"}))

        # Interrupted goamnezia install traces.
        ga = self.R + "/opt/goamnezia"
        os.makedirs(ga, exist_ok=True)
        with open(ga + "/config.json", "w") as f:
            json.dump({"installed": False}, f)
        self.assertEqual(self.call("probe", ssh=False, env={})["partial_products"], ["goamnezia"])
        with open(ga + "/config.json", "w") as f:
            json.dump({"installed": True}, f)
        self.assertEqual(self.call("probe", ssh=False, env={})["partial_products"], [])
        with open(ga + "/.key-install.json", "w") as f:
            json.dump({"state": "installing"}, f)
        self.assertEqual(self.call("probe", ssh=False, env={})["partial_products"], ["goamnezia"])
        with open(ga + "/.key-install.json", "w") as f:
            json.dump({"state": "installed"}, f)
        self.assertEqual(self.call("probe", ssh=False, env={})["partial_products"], [])

    def test_install_failure_lock_and_space_beyond_docker(self):
        # Ubuntu 24.04 frontend lock on docker step.
        docker_res = dict(iid=IID, code="E_INSTALL_FAILED", status="failed",
                          detail=dict(product="goamnezia", step="docker"))
        with mock.patch.object(agent, "run",
                               return_value=(0, "Unable to acquire the dpkg frontend lock\n"
                                                "Failed to install Docker (apt-get install docker.io)", "")):
            self.assertEqual(agent._docker_failure(IID, docker_res), "lock")

        # Non-docker steps (cert, nginx, site) on goamnezia and govless.
        for prod, step in (("goamnezia", "cert"), ("goamnezia", "nginx"), ("govless", "site")):
            res = dict(iid=IID, code="E_INSTALL_FAILED", status="failed",
                       detail=dict(product=prod, step=step), products=[])
            for entry, want in (("Unable to acquire the dpkg frontend lock (/var/lib/dpkg/lock-frontend) PRIVATE", "lock"),
                                ("Could not get lock /var/lib/apt/lists/lock PRIVATE", "lock"),
                                ("No space left on device PRIVATE", "space"),
                                ("unrelated certbot timeout", None)):
                with mock.patch.object(agent, "run", return_value=(0, entry, "")) as run:
                    self.assertEqual(agent._install_failure(IID, res), want, (prod, step, entry))
                    self.assertIn("_SYSTEMD_UNIT=kaskad-node-install-" + IID + ".service", run.call_args[0][0])
                    self.assertLessEqual(run.call_args[1]["timeout"], 4)

        # Structured detail.reason accepted only from allowlist; non-allowlisted reason must NOT fall back to journal grep.
        res_struct = dict(iid=IID, code="E_INSTALL_FAILED", status="failed",
                          detail=dict(product="goamnezia", step="cert", reason="dpkg_lock"), products=[])
        with mock.patch.object(agent, "run") as run:
            self.assertEqual(agent._install_failure(IID, res_struct), "lock")
            run.assert_not_called()
        res_bad = dict(iid=IID, code="E_INSTALL_FAILED", status="failed",
                       detail=dict(product="govless", step="cert", reason="dns_timeout"), products=[])
        with mock.patch.object(agent, "run",
                               return_value=(0, "Could not get lock /var/lib/dpkg/lock-frontend", "")) as run:
            self.assertIsNone(agent._install_failure(IID, res_bad))
            run.assert_not_called()

        # Non-fatal apt retry line ("Waiting for cache lock...") is ignored; unfiltered tail is bounded (-n 20, no --grep).
        res_cert = dict(iid=IID, code="E_INSTALL_FAILED", status="failed",
                        detail=dict(product="govless", step="cert"), products=[])
        with mock.patch.object(agent, "run",
                               return_value=(0, "Waiting for cache lock: Could not get lock /var/lib/dpkg/lock-frontend\n"
                                                "certbot timeout", "")) as run:
            self.assertIsNone(agent._install_failure(IID, res_cert))
            self.assertFalse(any(str(a).startswith("--grep=") for a in run.call_args[0][0]))
            self.assertIn("-n", run.call_args[0][0])

        # act_install_result returns install_failure for cert lock without leaking journal text.
        d = agent._pkg(IID)
        os.makedirs(d, exist_ok=True)
        open(d + "/.started", "w").close()
        with open(d + "/result.json", "w") as f:
            json.dump(dict(iid=IID, code="E_INSTALL_FAILED", status="failed",
                           detail=dict(product="goamnezia", step="cert"), products=[]), f)
        with mock.patch.object(agent, "run",
                               return_value=(0, "E: Unable to acquire the dpkg frontend lock SECRET", "")):
            out = self.call("install-result " + IID)
        self.assertEqual(out["install_failure"], "lock")
        self.assertNotIn("SECRET", json.dumps(out))


if __name__ == "__main__":
    unittest.main()
