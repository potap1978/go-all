"""Н-34 (stand T-exit-node-key 6.Б2): the SSH_ASKPASS helper of exit nodes is a file of the delivery run by ssh
directly — 0755 in the payload of install.sh and after its unpacking (k3_ensure_lib), never written at run time under
/run or /tmp (noexec on Ubuntu: rc 126, the password never left the gateway); no secret in it; run as ssh runs it, it
prints what the socket of the gateway task gives."""

import base64
import hashlib
import importlib.util
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import unittest

from kaskad.gw.nodes import sshc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = "kaskad/gw/nodes/askpass.py"


def _builder():
    spec = importlib.util.spec_from_file_location("k3_build_payload_askpass",
                                                  os.path.join(ROOT, "tools", "build_payload.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _unpacker():
    """The Python of k3_ensure_lib that unpacks the payload (install.sh, between «<<'PY'» and «PY»)."""
    with open(os.path.join(ROOT, "install.sh"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    start = next(i for i, x in enumerate(lines) if x.strip().startswith('python3 -I - "$tmpb" "$lib" "$K3_LIB_SHA"'))
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == "PY")
    return "\n".join(lines[start + 1:end]) + "\n"


class Delivery(unittest.TestCase):

    def test_the_helper_of_the_session(self):
        self.assertEqual(os.path.realpath(sshc.ASKPASS), os.path.join(ROOT, "lib", *HELPER.split("/")))
        self.assertTrue(sshc.askpass_ok())
        # a file of the delivery next to sshc.py — not one written at run time (where the clone lies does not matter)
        self.assertEqual(os.path.realpath(sshc.ASKPASS),
                         os.path.join(os.path.dirname(os.path.realpath(sshc.__file__)), "askpass.py"))
        with open(sshc.ASKPASS) as f:
            text = f.read()
        self.assertTrue(text.startswith("#!/usr/bin/python3 -I\n"))
        self.assertNotIn("import kaskad", text)                        # standard library only, no secret, no path

    def test_payload_mode(self):
        mod = _builder()
        self.assertIn(HELPER, mod.EXEC)
        files = mod.collect(os.path.join(ROOT, "lib"))
        self.assertIn(HELPER, dict(files))
        modes = mod.archive_modes(mod.build_archive(files))
        self.assertEqual(modes[HELPER], 0o755)
        self.assertEqual(set(m for n, m in modes.items() if n not in mod.EXEC), {0o644})

    def test_unpacked_mode(self):
        """The unpacking of install.sh keeps 0755 of the helper (and 0644 of the rest)."""
        mod = _builder()
        archive = mod.build_archive([("kaskad/__init__.py", b""), (HELPER, b"#!/bin/sh\nexit 0\n"),
                                     ("kaskad/gw/nodes/sshc.py", b"x = 1\n")])
        d = tempfile.mkdtemp(prefix="k3ap-")
        self.addCleanup(shutil.rmtree, d, True)
        src = os.path.join(d, "payload.b64")
        with open(src, "wb") as f:
            f.write(base64.b64encode(archive))
        lib = os.path.join(d, "lib")
        os.makedirs(lib)
        sha = hashlib.sha256(archive).hexdigest()
        p = subprocess.run(["python3", "-I", "-", src, lib, sha], input=_unpacker().encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        self.assertEqual(p.returncode, 0, p.stderr)
        top = os.path.join(lib, sha[:12])
        mode = lambda rel: stat.S_IMODE(os.stat(os.path.join(top, *rel.split("/"))).st_mode)  # noqa: E731
        self.assertEqual(mode(HELPER), 0o755)
        self.assertEqual(mode("kaskad/gw/nodes/sshc.py"), 0o644)
        self.assertTrue(os.access(os.path.join(top, *HELPER.split("/")), os.X_OK))

    @unittest.skipUnless(os.access("/usr/bin/python3", os.X_OK), "no /usr/bin/python3")
    def test_run_as_ssh_runs_it(self):
        d = tempfile.mkdtemp(prefix="k3ap-", dir="/tmp" if len(tempfile.gettempdir()) > 30 else None)
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "ask.sock")
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(1)
        self.addCleanup(srv.close)

        def answer():
            conn, _ = srv.accept()
            conn.sendall(b"Pw-of-the-test")
            conn.close()
        t = threading.Thread(target=answer)
        t.start()
        p = subprocess.run([sshc.ASKPASS, "root@192.0.2.10's password: "], stdout=subprocess.PIPE,
                           env={"PATH": "/usr/bin:/bin", "KASKAD_ASKPASS_SOCK": path}, timeout=30)
        t.join(5)
        self.assertEqual((p.returncode, p.stdout), (0, b"Pw-of-the-test\n"))
        p = subprocess.run([sshc.ASKPASS, "x"], stdout=subprocess.PIPE, env={"PATH": "/usr/bin:/bin",
                                                                            "KASKAD_ASKPASS_SOCK": path + ".none"})
        self.assertEqual((p.returncode, p.stdout), (1, b""))


if __name__ == "__main__":
    unittest.main()
