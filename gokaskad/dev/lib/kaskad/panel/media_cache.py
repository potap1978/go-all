"""Small optional on-demand cache of verified lessons. Everything here is disposable."""
import hashlib
import os
import re
import shutil
import stat
import threading

from .. import paths, util

LIMIT = 160 * 1024**2
RESERVE = 1024**3
_lock = threading.Lock()


def _directory(create=False):
    root = paths.P("/var/cache/kaskad-media")
    if create:
        os.makedirs(root, mode=0o700, exist_ok=True)
    info = os.lstat(root)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError("unsafe media cache")
    return root


def _regular(name):
    info = os.lstat(name)
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and info.st_nlink == 1


def locate(f):
    if f.codec in ("h264", "poster") and os.environ.get("K3_MEDIA_DISK_CACHE") != "0":
        try:
            path = os.path.join(_directory(), f.sha256)
            if _regular(path):
                return path
        except OSError:
            pass
    return None


def read(f, path):
    try:
        with open(path, "rb") as source:
            data = source.read(f.bytes + 1)
        if len(data) == f.bytes and hashlib.sha256(data).hexdigest() == f.sha256:
            return data
        # A later successful download will replace the damaged copy atomically.
    except OSError:
        pass
    return None


def save(f, data):
    """Called only after manifest verification. Disk failures never block playback."""
    if f.codec not in ("h264", "poster") or os.environ.get("K3_MEDIA_DISK_CACHE") == "0" or f.bytes > LIMIT:
        return
    try:
        with _lock:
            root = _directory(create=True)
            if shutil.disk_usage(root).free < RESERVE + f.bytes:
                return
            destination = os.path.join(root, f.sha256)
            if os.path.lexists(destination) and not _regular(destination):
                return
            entries = []
            with os.scandir(root) as files:
                for entry in files:
                    if re.fullmatch("[0-9a-f]{64}", entry.name) and _regular(entry.path):
                        info = entry.stat(follow_symlinks=False)
                        entries.append((info.st_mtime, entry.path, info.st_size))
            total = sum(size for _, name, size in entries if name != destination) + f.bytes
            for _, name, size in sorted(entries):
                if total <= LIMIT:
                    break
                if name != destination:
                    os.unlink(name)
                    total -= size
            util.atomic_write(destination, data)
    except OSError:
        pass
