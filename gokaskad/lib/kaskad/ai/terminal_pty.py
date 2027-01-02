"""One foreground terminal for a supervised panel task. No listener or node agent changes."""
import base64
import contextlib
import errno
import os
import re
import secrets
import select
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import termios
import time

from .. import paths
from ..gw.nodes import sshc
from . import ssh_sandbox as ssh


class TerminalError(Exception):
    pass


def identity(target):
    """Optional, separately provisioned login key. Never use the forced-command key."""
    if not ssh.nodes.NID.fullmatch(target):
        return None
    folder = paths.P("/root/.ssh/kaskad-terminal")
    key = os.path.join(folder, target)
    try:
        for path in (os.path.dirname(folder), folder, key):
            info = os.lstat(path)
            if (info.st_uid or info.st_mode & (0o077 if path == key else 0o022)
                    or not (stat.S_ISREG if path == key else stat.S_ISDIR)(info.st_mode)):
                return None
        return key
    except OSError:
        return None


def _pin(n, directory):
    with open(ssh.nodes.known_hosts(n["id"]), encoding="ascii") as fh:
        line = fh.read(8193)
    if len(line) > 8192 or len(line.splitlines()) != 1:
        raise TerminalError("pin")
    try:
        host, kind, encoded = line.split()
        fp = sshc.fingerprint(base64.b64decode(encoded, validate=True))
    except ValueError:
        raise TerminalError("pin") from None
    if (host != sshc._known_host(n["host"], n["port"]) or kind not in sshc.KEY_TYPES
            or kind != n["key_type"] or fp != n["fp"]):
        raise TerminalError("pin")
    pin = os.path.join(directory, "known_hosts")
    with open(pin, "x", encoding="ascii") as out:
        out.write(line)
    return pin


# Run after exec, never preexec_fn in the multi-threaded web server.
_TTY = """import fcntl,os,sys,termios
fcntl.ioctl(0,termios.TIOCSCTTY,0)
os.execv(sys.argv[1],sys.argv[1:])
"""


class Terminal:
    """Use the system's PTY locally and OpenSSH's own PTY on exits. One Bash per task."""

    def __init__(self):
        self.stack = contextlib.ExitStack()
        self.proc = None
        self.local = False
        self.marker = "K3_" + secrets.token_hex(16)
        self.prompt = re.compile(re.escape(self.marker.encode()) + rb"([0-9]{1,3})>")
        self.pending = b""
        self.busy = True
        self.closed = False

    def connect(self, target, binding, user, password, checkpoint):
        if paths.root():
            raise TerminalError("unavailable")
        self.local = target == "k3"
        command = ["/bin/bash", "--noprofile", "--norc", "--noediting", "-i"]
        env = dict(TERM="dumb", LANG="C.UTF-8", HISTFILE="/dev/null", PS2="... ", PS1=self.marker+"$?>")
        checkpoint()
        if self.local:
            master, slave = os.openpty()
            self.stack.callback(os.close, master)
            try:
                settings = termios.tcgetattr(slave)
                settings[3] &= ~termios.ECHO
                termios.tcsetattr(slave, termios.TCSANOW, settings)
                self.proc = subprocess.Popen([sys.executable, "-I", "-c", _TTY]+command, stdin=slave,
                                             stdout=slave, stderr=slave, start_new_session=True, cwd="/",
                                             env=sshc._env(env))
            finally:
                os.close(slave)
            self.reader = self.writer = master
        else:
            n = ssh._target(target)
            if ssh._binding(n) != binding or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user):
                raise TerminalError("changed")
            os.makedirs(sshc.run_dir(), mode=0o700, exist_ok=True)
            tmp = self.stack.enter_context(tempfile.TemporaryDirectory(prefix="tty-", dir=sshc.run_dir()))
            key = None if password else identity(target)
            if not (password or key):
                raise TerminalError("login")
            sess = sshc.Session(n["host"], n["port"], user, _pin(n, tmp), n["key_type"], tmp,
                                key_file=key, password=password or None)
            self.stack.callback(sess.forget)
            # No control socket, forwarding, escape commands or connection reuse.
            opts = sess._opts()
            argv = [sshc.SSH, "-tt", "-e", "none", "-o", "ControlMaster=no", "-o", "ControlPath=none",
                    "-o", "ControlPersist=no"] + opts
            remote = "stty -echo && exec env " + " ".join(
                shlex.quote(w) for w in [k+"="+v for k,v in env.items()] + command)
            checkpoint()
            self.proc = subprocess.Popen(argv+["--", n["host"], remote], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
                                         env=sess._env())
            self.stack.callback(self.proc.stdin.close)
            self.stack.callback(self.proc.stdout.close)
            self.reader, self.writer = self.proc.stdout.fileno(), self.proc.stdin.fileno()
        os.set_blocking(self.reader, False)
        # No pre-login prompts, SSH banners or credentials in terminal output.
        try:
            if self.read(checkpoint, lambda _: None, timeout=20) != 0:
                raise TerminalError("login")
        except TerminalError as exc:
            if not self.local and str(exc) == "disconnect":
                raise TerminalError("login") from None
            raise
        if not self.local:
            sess.forget()

    def read(self, checkpoint, emit, timeout=15):
        until = time.monotonic()+timeout
        while self.busy:
            checkpoint()
            remaining = until - time.monotonic()
            if remaining <= 0:
                return None
            if not select.select([self.reader], [], [], min(remaining, 0.12))[0]:
                continue
            try:
                chunk = os.read(self.reader, 8192)
            except BlockingIOError:
                continue
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                chunk = b""
            if not chunk:
                raise TerminalError("disconnect")
            self.pending += chunk
            match = self.prompt.search(self.pending)
            if match:
                emit(self.pending[:match.start()])
                self.pending = self.pending[match.end():]
                self.busy = False
                return int(match[1])
            # Keep any split prompt token out of the stream.
            pos = self.pending.rfind(b"K", max(0, len(self.pending)-len(self.marker)-4))
            if pos < 0 or not (self.marker.encode().startswith(self.pending[pos:]) or
                               self.pending[pos:].startswith(self.marker.encode())):
                pos = len(self.pending)
            if pos:
                emit(self.pending[:pos])
                self.pending = self.pending[pos:]

    def send(self, text, checkpoint):
        if not isinstance(text, str) or len(text.encode()) > 4094 or re.search(r"[\x00-\x1f\x7f]", text):
            raise TerminalError("input")
        checkpoint()
        raw = text.encode()+b"\n"
        if os.write(self.writer, raw) != len(raw):
            raise TerminalError("input")
        self.busy = True

    def close(self):
        if self.closed:
            return
        self.closed = True
        p = self.proc
        try:
            if not p or p.poll() is not None:
                return
            # Deliver Ctrl-C to the actual foreground process on the remote PTY
            # before dropping the connection. EOF closes an idle interactive shell.
            if self.busy:
                with contextlib.suppress(OSError):
                    os.write(self.writer, b"\x03")
                if self.local:
                    with contextlib.suppress(OSError):
                        fg = os.tcgetpgrp(self.reader)
                        if fg > 1 and fg not in (os.getpgrp(),p.pid):
                            os.killpg(fg, signal.SIGTERM)
                time.sleep(.12)
            with contextlib.suppress(OSError):
                os.write(self.writer, b"\x04" if self.busy else b"exit\n")
            # An exiting shell can block until the PTY's remaining output has
            # been drained. Never forward teardown data to the transcript.
            until = time.monotonic()+1.5
            while p.poll() is None and time.monotonic() < until:
                try:
                    if select.select([self.reader], [], [], .05)[0] and not os.read(self.reader, 8192):
                        break
                except OSError:
                    break
            try:
                p.wait(timeout=.25)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(OSError):
                    p.send_signal(signal.SIGHUP)
                try:
                    p.wait(timeout=.5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=2)
        finally:
            self.stack.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
