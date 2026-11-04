"""The pinned programs of TrustTunnel (SPEC-TT §3.3, step Х2): ``trusttunnel_endpoint`` of the server (the inbound
gw/inbounds/tt.py) and ``trusttunnel_client`` of the client (the sidecars of the exits, gw/exit_tt.py) — the releases
of github.com/TrustTunnel (AdGuard, Apache-2.0), musl builds for x86_64 and aarch64.

Supply chain (someone else's binary on a server of the owner, run by systemd):
  * the version and the SHA-256 of the ARCHIVE per CPU are constants here (the release has no file of sums; GitHub API
    gives ``digest: sha256:…`` of each asset — that is where they come from); a new version is a release of Kaskad;
  * the download: ``curl --proto =https --proto-redir =https --max-redirs 3 --max-filesize`` from
    https://github.com/TrustTunnel/<repo>/releases/download/v<ver>/<file>; the host it ENDS on
    (``-w %{url_effective}``) — only release-assets.githubusercontent.com or objects.githubusercontent.com (GitHub
    sends the archives of releases there), anything else — refused, the file deleted (stricter than the downloader of
    xray, which does not watch its redirects; the main guard is still the SHA-256 and the signature);
  * the SHA-256 of the archive matches -> only the expected names are taken out of it, into an empty temporary
    directory: no links, no devices, no absolute paths, no «..», nothing outside the one top directory of the release;
  * the signature: ``gpgv --keyring <keys/adguard-release.gpg> <binary>.sig <binary>`` (the signatures ride inside
    the archives, VERIFY_RELEASES.md) — the key is a file of this product (its SHA-256 and its fingerprint are constants
    with a test), gpgv must say VALIDSIG of that fingerprint, an empty home of gpgv (no keyring of root is ever read);
  * then /usr/lib/kaskad/tt/<ver>/<binary> (root, 0755) with LICENSE beside it, and ``.ok-<which>`` (what was checked:
    the SHA-256 of the archive and of the binary). Two versions of each program stay (a rollback of Kaskad finds its
    own); anything that did not match — deleted, the reason in words, nothing is started.

The contract the inbound relies on (gw/inbounds/tt.py docstring): ``version(which)``, ``binary_path(which)`` (no I/O),
``ensure(runner, which)`` (downloads only when the binary is missing; KaskadError with the reason), ``toml_str(value)``.
``ensure`` waits for another download of the same machine (a lock in /run/kaskad/gw); a failure is remembered for
FETCH_RETRY seconds (``force`` — try at once): two steps of one operation never download twice. The collector never
downloads — it asks ``installed`` (gw/exit_tt.py).
"""

import fcntl
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
from urllib.parse import urlsplit

from .. import paths, util
from ..errors import KaskadError
from ..i18n import tr

ROOT = "/usr/lib/kaskad/tt"
SETS = {
    # which: the release (repo, version), the binary, the archive and its top directory, the SHA-256 of the archive
    # per CPU (GitHub API «digest» of the asset, 02.11.2026: server v1.1.0 of 01.09.2026, client v1.1.11 of 07.10.2026)
    "endpoint": {
        "repo": "TrustTunnel", "version": "1.1.0", "binary": "trusttunnel_endpoint",
        "archive": "trusttunnel-v{ver}-linux-{arch}.tar.gz", "top": "trusttunnel-v{ver}-linux-{arch}",
        "sha256": {"x86_64": "91c2ea3db7416a01b5258a4c047ec22890490bc55e1b194206031aa75144f0e7",
                   "aarch64": "c2aee17a1ced349283cba4775202e2baba053b8ea835d4cc23dc67d16c6b9686"},
        "size": {"x86_64": 10608905, "aarch64": 9614818},
    },
    "client": {
        "repo": "TrustTunnelClient", "version": "1.1.11", "binary": "trusttunnel_client",
        "archive": "trusttunnel_client-v{ver}-linux-{arch}.tar.gz", "top": "trusttunnel_client-v{ver}-linux-{arch}",
        "sha256": {"x86_64": "00e0546a6b35840dbb92b741dff3da6732a74bf2d6c581e044bb4567c0d96825",
                   "aarch64": "880e9c8afd5cce7ff38c53978f0ea530ff95e679bcfef69c5127b26b3692d110"},
        "size": {"x86_64": 4234196, "aarch64": 3921777},
    },
}
MIN_VERSION = (0, 9, 115)           # GHSA-hgr9-frvw-5r76 (0.9.114), GHSA-fqh7-r5gf-3r87 (0.9.115): never older
ARCHES = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}
URL = "https://github.com/TrustTunnel/{repo}/releases/download/v{ver}/{file}"
FINAL_HOSTS = ("release-assets.githubusercontent.com", "objects.githubusercontent.com")
MAX_REDIRS = 3
MAX_SIZE = 31457280                 # bytes of an archive (30 MiB; the server's is 10.6 MB)
MEMBER_MAX = 67108864               # bytes of one file taken out of an archive
FETCH_TIMEOUT = 300                 # s of curl
FETCH_RETRY = 30                    # s: a failure is told again without a new download (``force`` — at once)
LOCK_WAIT = FETCH_TIMEOUT + 60      # s ``ensure`` waits for a download of another process
KEEP = 2                            # versions of each program kept (the pinned one and the one before it)
KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys", "adguard-release.gpg")
KEY_SHA256 = "417f276735bb94f3eddb0a1414bfae1baa3927c5898d79bd8fae4051869a4b90"
KEY_FPR = "28645AC9776EC4C00BCE2AFC0FE641E7235E2EC6"     # AdGuard <devteam@adguard.com>, RSA 4096, 15.08.2022
LICENSE = "LICENSE"
_SHA = re.compile(r"^[0-9a-f]{64}$")
_VER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_BAD_STATUS = ("BADSIG", "ERRSIG", "EXPSIG", "EXPKEYSIG", "REVKEYSIG", "NO_PUBKEY")

_installed_cache = {}


def _set(which):
    s = SETS.get(which)
    if s is None:
        raise KaskadError(tr("gw_exit_tt.bin.err.which", which=str(which)[:40]))
    return s


def version(which):
    """The pinned version of ``which`` ("endpoint" | "client")."""
    return _set(which)["version"]


def root(*parts):
    return os.path.join(paths.P(ROOT), *parts)


def binary_path(which):
    """/usr/lib/kaskad/tt/<ver>/<binary> (no I/O)."""
    s = _set(which)
    return root(s["version"], s["binary"])


def stamp_path(which):
    return root(version(which), ".ok-%s" % which)


def arch(runner):
    """x86_64 / aarch64 of this machine (``uname -m``), None for any other CPU."""
    res = runner.run(["uname", "-m"])
    return ARCHES.get((res.out or "").strip()) if res.ok else None


def archive_name(which, cpu):
    s = _set(which)
    return s["archive"].format(ver=s["version"], arch=cpu)


def url(which, cpu):
    s = _set(which)
    return URL.format(repo=s["repo"], ver=s["version"], file=archive_name(which, cpu))


def final_host_ok(final):
    """The address curl ended on is a host of the archives of GitHub releases, by https on its port — else False."""
    try:
        u = urlsplit(str(final or "").strip())
        port = u.port
    except ValueError:
        return False
    return (u.scheme == "https" and (u.hostname or "").lower() in FINAL_HOSTS and u.username is None
            and u.password is None and port in (None, 443))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def key_ok():
    """The key of AdGuard shipped with Kaskad is the one pinned here (its SHA-256)."""
    try:
        return sha256_file(KEY_FILE) == KEY_SHA256
    except OSError:
        return False


def installed(which):
    """The pinned binary is in place and is the one that was checked (its SHA-256 = the stamp ``.ok-<which>``): a
    regular file of the owner of this process (root), not a link, executable, writable by nobody else. Cached by size,
    mtime and inode (the collector asks every round)."""
    p = binary_path(which)
    try:
        st = os.lstat(p)
    except OSError:
        return False
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode) or not st.st_mode & 0o100 or st.st_mode & 0o022 or st.st_uid != os.geteuid():
        return False
    key = (p, st.st_size, st.st_mtime_ns, st.st_ino)
    if _installed_cache.get(which) == key:
        return True
    try:
        with open(stamp_path(which), encoding="utf-8") as f:
            rec = json.load(f)
        ok = isinstance(rec, dict) and rec.get("version") == version(which) and rec.get("sha256") == sha256_file(p)
    except (OSError, ValueError):
        ok = False
    if ok:
        _installed_cache[which] = key
    else:
        _installed_cache.pop(which, None)
    return ok


def _fail_path(which):
    return os.path.join(paths.gw_run_dir(), "ttbin-%s.fail" % which)


def _lock_path():
    return os.path.join(paths.gw_run_dir(), "ttbin.lock")


class _Fail(KaskadError):
    """A failure of one download: the key of its text and the arguments (remembered for FETCH_RETRY)."""

    def __init__(self, key, **kw):
        self.key = key
        self.kw = dict((k, str(v)[:300]) for k, v in kw.items())
        super().__init__(tr(key, **self.kw))


def _remembered(which):
    """The failure of a download less than FETCH_RETRY ago, as KaskadError in the words of now; None — none."""
    try:
        with open(_fail_path(which), encoding="utf-8") as f:
            rec = json.load(f)
        age = time.time() - float(rec["at"])
        if 0 <= age < FETCH_RETRY and isinstance(rec.get("key"), str) and rec["key"].startswith("gw_exit_tt.bin.err."):
            return KaskadError(tr(rec["key"], **dict((str(k), str(v)) for k, v in (rec.get("kw") or {}).items())))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _remember(which, fail):
    try:
        util.atomic_write(_fail_path(which), json.dumps({"at": time.time(), "key": fail.key, "kw": fail.kw}), 0o600)
    except OSError:
        pass


def _forget(which):
    try:
        os.unlink(_fail_path(which))
    except OSError:
        pass


def _lock(wait):
    """The lock of the downloads of this machine (flock): -> its descriptor; None — another holds it longer than
    ``wait`` s."""
    util.ensure_dir(paths.gw_run_dir(), 0o700)
    fd = os.open(_lock_path(), os.O_RDWR | os.O_CREAT, 0o600)
    end = time.monotonic() + max(0.0, float(wait))
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if time.monotonic() >= end:
                os.close(fd)
                return None
            time.sleep(0.5)


def ensure(runner, which, force=False, wait=LOCK_WAIT):
    """The pinned binary of ``which`` present and checked -> its path. Downloaded only when it is missing (or is not the
    one that was checked); KaskadError with the reason otherwise — nothing is left of a download that did not match.
    ``force`` — a failure of a moment ago is not waited for; ``wait`` — seconds to wait for a download of another process
    (0: the collector — never waits)."""
    _set(which)
    path = binary_path(which)
    if installed(which):
        return path
    fd = _lock(wait)
    if fd is None:
        raise KaskadError(tr("gw_exit_tt.bin.err.busy", program=_set(which)["binary"]))
    try:
        if installed(which):                            # another process got it while we waited
            return path
        if not force:
            told = _remembered(which)
            if told is not None:
                raise told
        try:
            try:
                _fetch_install(runner, which)
            except (OSError, tarfile.TarError, EOFError) as e:      # the disk, a temp directory: in words too
                raise _Fail("gw_exit_tt.bin.err.install", program=_set(which)["binary"], error=str(e)[:200])
        except _Fail as e:
            _remember(which, e)
            util.log_tr("gw_exit_tt.bin.log.failed", program=_set(which)["binary"], version=version(which),
                        error=util.redact(str(e))[:300])
            raise
        _forget(which)
        prune()
        util.log_tr("gw_exit_tt.bin.log.installed", program=_set(which)["binary"], version=version(which), path=path)
        return path
    finally:
        os.close(fd)                                    # closing the descriptor drops the lock


def _fetch_install(runner, which):
    s = _set(which)
    ver = s["version"]
    if not _VER.match(ver) or tuple(int(x) for x in ver.split(".")) < MIN_VERSION:
        raise _Fail("gw_exit_tt.bin.err.old", program=s["binary"], version=ver)
    cpu = arch(runner)
    if cpu is None:
        raise _Fail("gw_exit_tt.bin.err.arch", program=s["binary"])
    want = s["sha256"].get(cpu) or ""
    if not _SHA.match(want):
        raise _Fail("gw_exit_tt.bin.err.no_sha", program=s["binary"], arch=cpu)
    gpgv = runner.which("gpgv")
    if not gpgv:
        raise _Fail("gw_exit_tt.bin.err.no_gpgv")
    if not key_ok():
        raise _Fail("gw_exit_tt.bin.err.key", path=KEY_FILE)
    base = root()
    _dirs(base)
    _drop_leftovers(base)
    tmp = tempfile.mkdtemp(prefix=".get-", dir=base)
    try:
        archive = os.path.join(tmp, archive_name(which, cpu))
        _fetch(runner, url(which, cpu), archive)
        got = sha256_file(archive)
        if got != want:
            raise _Fail("gw_exit_tt.bin.err.sha", program=s["binary"], got=got[:16], want=want[:16])
        out = os.path.join(tmp, "x")
        os.mkdir(out, 0o700)
        names = unpack(archive, which, cpu, out)
        verify(runner, gpgv, names[s["binary"] + ".sig"], names[s["binary"]], os.path.join(tmp, "gnupg"))
        _install(which, cpu, got, names)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _drop_leftovers(base):
    """The temporary directories of downloads that never finished (kill -9, a power cut; REV-Х2 П-3): only
    ``ensure`` downloads, under the lock of the machine — no other download runs now, every ``.get-*`` is a leftover."""
    try:
        names = os.listdir(base)
    except OSError:
        return
    for n in names:
        p = os.path.join(base, n)
        if n.startswith(".get-") and os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)


def _dirs(base):
    """/usr/lib/kaskad and /usr/lib/kaskad/tt: 0755 (the services read their programs there)."""
    for d in (os.path.dirname(base), base):
        if not os.path.isdir(d):
            os.makedirs(d, 0o755)
        os.chmod(d, 0o755)


def _fetch(runner, link, dst):
    res = runner.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--max-redirs", str(MAX_REDIRS),
                      "--max-filesize", str(MAX_SIZE), "--retry", "3", "--connect-timeout", "15",
                      "--max-time", str(FETCH_TIMEOUT), "-w", "%{url_effective}", "-o", dst, link],
                     timeout=FETCH_TIMEOUT + 30)
    final = (res.out or "").strip().splitlines()[-1:] or [""]
    if not res.ok:
        why = " ".join((res.err or "").split())[:200] or tr("gw_exit_tt.bin.rc", rc=res.rc)
        raise _Fail("gw_exit_tt.bin.err.download", url=link, error=util.redact(why))
    if not final_host_ok(final[0]):
        try:
            host = urlsplit(final[0]).hostname or final[0][:80]
        except ValueError:
            host = final[0][:80]
        raise _Fail("gw_exit_tt.bin.err.host", url=link, host=host or "?")
    try:
        size = os.lstat(dst).st_size
    except OSError:
        raise _Fail("gw_exit_tt.bin.err.download", url=link, error=tr("gw_exit_tt.bin.no_file"))
    if size > MAX_SIZE or not os.path.isfile(dst) or os.path.islink(dst):
        raise _Fail("gw_exit_tt.bin.err.size", url=link, size=size)


def unpack(archive, which, cpu, dst):
    """The expected files of the archive (the binary, its .sig, LICENSE — under the one top directory of the release)
    into the empty directory ``dst``: -> {name: path}. A link, a device, an absolute path, «..», a name outside the top
    directory, a file twice or too big — the whole archive is refused (_Fail); other files of the top directory
    (setup_wizard, a unit template) are not taken out."""
    s = _set(which)
    top = s["top"].format(ver=s["version"], arch=cpu)
    want = (s["binary"], s["binary"] + ".sig", LICENSE)
    got = {}
    try:
        tf = tarfile.open(archive, "r:gz")
    except (tarfile.TarError, OSError, EOFError) as e:
        raise _Fail("gw_exit_tt.bin.err.tar", error=str(e)[:120])
    with tf:
        try:
            members = tf.getmembers()
        except (tarfile.TarError, OSError, EOFError) as e:
            raise _Fail("gw_exit_tt.bin.err.tar", error=str(e)[:120])
        for m in members:
            name = m.name
            parts = name.rstrip("/").split("/")
            if name.startswith("/") or "\\" in name or any(p in ("", ".", "..") for p in parts) or parts[0] != top:
                raise _Fail("gw_exit_tt.bin.err.tar_path", name=name[:120])
            if not (m.isfile() or m.isdir()):
                raise _Fail("gw_exit_tt.bin.err.tar_link", name=name[:120])
            if m.isdir() or len(parts) != 2 or parts[1] not in want:
                continue
            if parts[1] in got or m.size > MEMBER_MAX:
                raise _Fail("gw_exit_tt.bin.err.tar_path", name=name[:120])
            path = os.path.join(dst, parts[1])
            src = tf.extractfile(m)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(src, out)
            got[parts[1]] = path
    missing = [n for n in want if n not in got]
    if missing:
        raise _Fail("gw_exit_tt.bin.err.tar_missing", names=", ".join(missing))
    return got


def verify(runner, gpgv, sig, data, home):
    """gpgv with the key of AdGuard only (an empty home of its own): good, and VALIDSIG of KEY_FPR — else _Fail."""
    os.mkdir(home, 0o700)
    res = runner.run([gpgv, "--homedir", home, "--status-fd", "1", "--keyring", KEY_FILE, sig, data], timeout=120)
    status = [ln.split() for ln in (res.out or "").splitlines() if ln.startswith("[GNUPG:] ")]
    bad = [x[1] for x in status if len(x) > 1 and x[1] in _BAD_STATUS]
    valid = [x for x in status if len(x) > 2 and x[1] == "VALIDSIG" and KEY_FPR in (x[2].upper(), x[-1].upper())]
    if not res.ok or bad or not valid:
        why = bad[0] if bad else " ".join((res.err or "").split())[:160] or tr("gw_exit_tt.bin.rc", rc=res.rc)
        raise _Fail("gw_exit_tt.bin.err.sig", program=os.path.basename(data), error=why)


def _install(which, cpu, archive_sha, names):
    """The checked binary and LICENSE into /usr/lib/kaskad/tt/<ver>/ (each through a temp name and a rename), then the
    stamp ``.ok-<which>``."""
    s = _set(which)
    d = root(s["version"])
    if not os.path.isdir(d):
        os.makedirs(d, 0o755)
    os.chmod(d, 0o755)
    for name, mode in ((s["binary"], 0o755), (LICENSE, 0o644)):
        tmp = os.path.join(d, ".%s.new" % name)
        try:
            os.unlink(tmp)
        except OSError:
            pass
        shutil.copyfile(names[name], tmp)
        os.chmod(tmp, mode)
        os.replace(tmp, os.path.join(d, name))
    rec = {"which": which, "version": s["version"], "arch": cpu, "archive_sha256": archive_sha,
           "sha256": sha256_file(os.path.join(d, s["binary"])), "key": KEY_FPR}
    util.atomic_write(stamp_path(which), json.dumps(rec, sort_keys=True) + "\n", 0o644)
    _installed_cache.pop(which, None)


def _ver_key(v):
    return tuple(int(x) for x in v.split("."))


def prune(keep=KEEP):
    """At most ``keep`` versions of each program: the pinned one and the newest before it (a rollback of Kaskad finds
    its binary); a directory that a pinned program still lives in is never removed; leftovers of downloads go."""
    base = root()
    try:
        names = os.listdir(base)
    except OSError:
        return []
    keepers = set(s["version"] for s in SETS.values())
    for which, s in SETS.items():
        have = sorted((n for n in names if _VER.match(n) and n != s["version"]
                       and os.path.isfile(os.path.join(base, n, s["binary"]))), key=_ver_key, reverse=True)
        keepers.update(have[:max(0, keep - 1)])
    gone = []
    for n in names:
        p = os.path.join(base, n)
        if n.startswith(".get-") or (_VER.match(n) and n not in keepers):
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p, ignore_errors=True)
                gone.append(n)
    return gone


def toml_str(value):
    """A TOML basic string of ``value``: ``"…"`` with ``\\``, ``"`` and the control characters (C0, DEL, C1) escaped
    (``\\uXXXX``) — nothing a value holds leaves its string or its line (a password ``x"\\n[listener.tun]`` stays one
    string). A lone surrogate (no Unicode scalar: TOML has none) — KaskadError."""
    s = value if isinstance(value, str) else str(value)
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif o < 0x20 or 0x7f <= o <= 0x9f:
            out.append("\\u%04x" % o)
        elif 0xd800 <= o <= 0xdfff:
            raise KaskadError(tr("gw_exit_tt.err.toml_char"))
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)
