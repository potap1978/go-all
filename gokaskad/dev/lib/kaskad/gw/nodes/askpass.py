#!/usr/bin/python3 -I
"""Kaskad: SSH_ASKPASS of an exit node (sshc.Session with a root password) — the password asked from the socket of the
gateway task (``KASKAD_ASKPASS_SOCK``: a 0700 directory of root under /run, the peer checked there) and printed for
ssh. A file of the delivery, run by ssh directly: 0755 (tools/build_payload.py EXEC, the unpacking of install.sh keeps
it), in /opt/kaskad/lib — never written at run time and never under /run or /tmp (noexec there, Н-34). No secret in it.
Standard library only, no import of Kaskad."""

import os
import socket
import sys


def main():
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(10)
    data = b""
    try:
        s.connect(os.environ.get("KASKAD_ASKPASS_SOCK", ""))
        while len(data) < 4096:
            c = s.recv(4096)
            if not c:
                break
            data += c
    except OSError:
        return 1
    finally:
        s.close()
    if not data:
        return 1
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
