"""useradd / userdel of the fake node (tests/nodes_world.py, NODE-RETAKE): ``<root> add [uid home shell password]`` —
the user kaskad into <root>/etc/passwd, <root>/etc/shadow and his group kaskad into <root>/etc/group (as ``useradd
--system --create-home --home-dir /home/kaskad --shell /bin/sh`` makes him: a system uid, the primary group of his name,
the password locked «!»), his home, the mark /.user-kaskad the stub ``id`` reads; ``<root> del`` — all of it away. Whatever useradd/userdel are given beyond it is ignored."""

import os
import shutil
import sys


def _drop(path):
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except OSError:
        return
    with open(path, "w") as f:
        f.write("".join(x + "\n" for x in lines if x.split(":")[0] != "kaskad"))


def main():
    root, op = sys.argv[1], sys.argv[2]
    _drop(root + "/etc/passwd")
    _drop(root + "/etc/shadow")
    _drop(root + "/etc/group")
    if op == "del":
        for p in ("/.user-kaskad",):
            try:
                os.unlink(root + p)
            except OSError:
                pass
        shutil.rmtree(root + "/home/kaskad", ignore_errors=True)
        return 0
    uid, home, shell, pw = (sys.argv[3:7] if len(sys.argv) >= 7 and sys.argv[3].isdigit()
                            else ("998", "/home/kaskad", "/bin/sh", "!"))
    os.makedirs(root + "/etc", exist_ok=True)
    with open(root + "/etc/passwd", "a") as f:
        f.write("kaskad:x:%s:%s::%s:%s\n" % (uid, uid, home, shell))
    with open(root + "/etc/shadow", "a") as f:
        f.write("kaskad:%s:20000:0:99999:7:::\n" % pw)
    with open(root + "/etc/group", "a") as f:
        f.write("kaskad:x:%s:\n" % uid)
    open(root + "/.user-kaskad", "w").close()
    os.makedirs(root + "/home/kaskad", exist_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
