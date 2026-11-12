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
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock

from kaskad.gw.nodes import agent, scripts
from tests import nodes_world as nw

IID = "7f3a9c21d4e85b60"


class AgentCase(unittest.TestCase):

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="kaskad-node-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.w = nw.NodeWorld(self.base)
        self.R = self.w.R
        for name, value in (("ROOT", self.R), ("OWNER_UID", os.getuid()), ("_is_root", lambda: True),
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
        self.assertEqual(self.code("install-start " + IID, self.key[:-1].encode() + b"0"), "E_KEY_CHECKSUM")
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


if __name__ == "__main__":
    unittest.main()
