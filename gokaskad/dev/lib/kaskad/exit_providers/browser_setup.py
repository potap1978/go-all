"""Owner-initiated, fixed browser prerequisites. No cookies, profile import or site visits."""
import os
import platform
import pwd
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from .. import aptlock, util
from ..errors import KaskadError
from ..net import socks
from . import browser as b

_ORIG_URLOPEN = urllib.request.urlopen

_LOCK = threading.Lock()
_running = False
_result = "setup_failed"
# Google Linux Package Signing Authority, https://www.google.com/linuxrepositories/
_SIGNER = "EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796"


def _log(stage, result):
    # Only fixed step names and status codes. APT output and URLs can contain credentials.
    util.log_tr("journal.panel.browser_setup", stage=stage, result=result)


def _waiting(_text):
    _log("apt", "busy")


def prerequisite():
    if not b._binary():
        return "browser_missing"
    try:
        b._command()
    except KeyError:
        return "browser_missing"
    except (b._Stop, OSError):
        return "browser_profile"
    return ""


def _install_package():
    env = dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin", DEBIAN_FRONTEND="noninteractive", LANG="C",
               NEEDRESTART_SUSPEND="1", APT_LISTCHANGES_FRONTEND="none")

    def apt(*args, cwd=None):
        stage = next(a for a in args if a in ("update", "download", "install"))
        aptlock.wait(say=_waiting)
        cmd = ["/usr/bin/apt-get", *aptlock.OPTS, *args]
        # The panel has a 384 MiB limit. Keep package unpacking outside its cgroup.
        if os.environ.get("INVOCATION_ID") and os.access("/usr/bin/systemd-run", os.X_OK):
            cmd = ["/usr/bin/systemd-run", "--scope", "--quiet", "--collect", "--", *cmd]
        _log("apt-get " + stage, "start")
        subprocess.run(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, env=env, timeout=aptlock.RUN_TIMEOUT)

    def install(*packages):
        apt("install", "-y", "--no-remove", "--no-install-recommends", *packages)

    os_id = next((s[3:].strip('"') for s in Path("/etc/os-release").read_text().splitlines()
                  if s.startswith("ID=")), "")
    if os_id == "debian":
        apt("update")
        install("chromium", "fonts-liberation")
        return
    if os_id != "ubuntu" or platform.machine() not in ("x86_64", "amd64"):
        raise NotImplementedError()
    # Ubuntu's chromium-browser is a Snap launcher. Use a private source file
    # with a pinned signer for the initial package, never import global APT keys.
    with tempfile.TemporaryDirectory(prefix="k3-browser-", dir="/var/tmp") as tmp:
        folder = Path(tmp)
        key, source = folder / "google.asc", folder / "chrome.list"
        _log("Chrome signing key", "start")
        key_url = "https://dl.google.com/linux/linux_signing_key.pub"
        key_deadline = time.monotonic() + 20.0
        if urllib.request.urlopen is _ORIG_URLOPEN:
            opener = urllib.request.build_opener(socks.deadline_https_handler(key_deadline, context=ssl.create_default_context()))
            cm = opener.open(key_url, timeout=20)
        else:
            cm = urllib.request.urlopen(key_url, timeout=20)
        with cm as response:
            data = socks.read_bounded(
                response,
                131072,
                key_deadline,
                too_big_err=lambda: ValueError("signing key"),
            )
        if not data or len(data) > 131072:
            raise ValueError("signing key")
        key.write_bytes(data)
        source.write_text("deb [arch=amd64 signed-by=%s,%s] https://dl.google.com/linux/chrome/deb/ stable main\n"
                          % (key, _SIGNER))
        for item in (key, source):
            item.chmod(0o644)
        folder.chmod(0o755)
        opts = ["-o", "Dir::Etc::sourcelist=" + str(source), "-o", "Dir::Etc::sourceparts=-",
                "-o", "APT::Get::List-Cleanup=0"]
        apt("update")
        apt(*opts, "update", "-o", "APT::Update::Error-Mode=any")
        # Dependencies come from the normal distribution sources.
        apt(*opts, "download", "google-chrome-stable", cwd=tmp)
        package, = folder.glob("google-chrome-stable_*.deb")
        install(str(package), "fonts-liberation")


def _provision():
    # Check the account before installing anything. An existing profile must
    # never be reassigned or have its permissions changed by automatic setup.
    create = False
    try:
        pwd.getpwnam(b._USER)
        b._command()
    except KeyError:
        if os.path.lexists(b._HOME):
            return "browser_profile"
        create = True
    except (b._Stop, OSError):
        return "browser_profile"
    if not b._binary():
        if shutil.disk_usage("/").free < 1024**3:
            return "setup_space"
        with aptlock.installing(say=_waiting):
            if not b._binary():
                _install_package()
    if create:
        _log("kaskad-browser", "start")
        if os.path.lexists(b._HOME):
            return "browser_profile"
        subprocess.run(["/usr/sbin/useradd", "--system", "--user-group", "--create-home",
                        "--home-dir", b._HOME, "--shell", "/usr/sbin/nologin", b._USER],
                       timeout=20, check=True, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.chmod(b._HOME, 0o700, follow_symlinks=False)
    return prerequisite() or "prepared"


def _work():
    global _running, _result
    code = "setup_failed"
    try:
        _log("browser", "start")
        code = _provision()
    except NotImplementedError:
        code = "setup_platform"
    except KaskadError:
        code = "setup_busy"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _log(type(exc).__name__, getattr(exc, "returncode", None) or getattr(exc, "errno", None) or "error")
    finally:
        with _LOCK:
            _result, _running = code, False
        _log("browser", code)


def request(start=False):
    global _running
    if os.geteuid() != 0 or sys.platform != "linux" or os.environ.get("KASKAD_ROOT"):
        return "setup_platform"
    with _LOCK:
        if _running:
            return "preparing"
        reason = prerequisite()
        if reason != "browser_missing":
            return reason or "prepared"
        if not start:
            return _result
        _running = True
        try:
            threading.Thread(target=_work, daemon=True).start()
        except RuntimeError:
            _running = False
            _log("worker", "setup_failed")
            return "setup_failed"
        return "preparing"
