"""T-3318 §2 (stand, «заметно»): «Порт 80/tcp занят другой программой» right after ``kaskadctl ipcert issue`` —
the next ``ipcert issue`` and certbot of ``site cert issue`` (``Could not bind TCP port 80 because it is already in
use``) while nobody listened on 80.

Why: the http-01 listener of ipcert (``http01._Server``) closes its connections first — they stay TIME_WAIT on :80
for ≈ 60 s — and its own ``server_bind`` skipped SO_REUSEADDR of ``socketserver.TCPServer``; Linux lets a new socket
bind a port with TIME_WAIT connections only when both carry the flag, so even certbot (which sets it) was refused.
Now the listener sets it: right after the check the port binds again — ours and a socket of certbot alike; a program
that LISTENS on the port is still a refusal ``port80``."""

import socket
import urllib.request

from kaskad.ipcert import http01
from kaskad.ipcert.http01 import Refusal
from tests.ipcert.test_ipcert import IpCase


def fetch(port, token):
    with urllib.request.urlopen("http://127.0.0.1:%d%s%s" % (port, http01.PREFIX, token), timeout=5) as r:
        return r.read().decode("ascii")


def certbot_bind(port):
    """What certbot standalone does (``http.server.HTTPServer``: allow_reuse_address)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(1)
    finally:
        s.close()


class Port80AgainTest(IpCase):
    def test_the_listener_sets_so_reuseaddr(self):
        r = http01.Standalone(self.runner, port=0, host="127.0.0.1").start()
        try:
            self.assertNotEqual(r.srv.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), 0)
        finally:
            r.stop()

    def test_the_port_binds_again_right_after_the_check(self):
        r = http01.Standalone(self.runner, port=0, host="127.0.0.1").start()
        port = r.port
        r.put("tok", "tok.key")
        for _ in range(3):                                   # Let's Encrypt asks from several places
            self.assertEqual(fetch(port, "tok"), "tok.key")  # the server closes first: TIME_WAIT on its port
        r.stop()
        again = http01.Standalone(self.runner, port=port, host="127.0.0.1").start()   # the next ``ipcert issue``
        again.put("t2", "t2.key")
        self.assertEqual(fetch(port, "t2"), "t2.key")
        again.stop()
        certbot_bind(port)                                   # certbot of ``site cert issue`` right after

    def test_a_program_listening_on_the_port_is_still_a_refusal(self):
        hold = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            hold.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            hold.bind(("127.0.0.1", 0))
            hold.listen(1)
            with self.assertRaises(Refusal) as cm:
                http01.Standalone(self.runner, port=hold.getsockname()[1], host="127.0.0.1").start()
            self.assertEqual(cm.exception.reason, "port80")
        finally:
            hold.close()
