"""The offline world of the exit-node tests: a node in a sandbox directory (its commands are stubs, its sshd — the fake
ssh of tests/fixtures/nodes/fake_ssh.py, its goInstaller — tests/fixtures/nodes/stub_goinstaller.py with the real
shapes of the results) and a fake GitHub serving the repositories of the series (``FakeNet``). Nothing goes to a
network; nothing outside the temporary directories is touched."""

import base64
import gzip
import hashlib
import io
import json
import os
import shlex
import stat
import struct
import sys
import tarfile
import time
from unittest import mock

from kaskad.gw.nodes import flow, kik, pkg, scripts, sshc, store

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures", "nodes")
STUB_GI = os.path.join(FIX, "stub_goinstaller.py")
FAKE_SSH = os.path.join(FIX, "fake_ssh.py")
USERS_STUB = os.path.join(FIX, "stub_users.py")
GH_KEY = "ghp_" + "T" * 36
PASSWORD = "Root-pass-1a2b3c"
HOST = "192.0.2.10"
ADDR6 = "2001:db8:10::2"
SYS_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
_AGENT_SOURCE = scripts.agent_source


def _q(s):
    return shlex.quote(s)


def _exe(path, text):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, 0o755)


# Н-122: ``docker image ls --format {{.Repository}}:{{.Tag}} <repository>`` and ``docker image rm <repository>:<tag>``
# as Docker answers them (the refusal of an image a container uses — its real words); any other call — rc 2. Every
# call goes to the calls file. %s — the images file, the calls file. As Docker, a name of Docker Hub is taken in any
# of its forms («docker.io/library/x», «library/x» — «x») and printed short; ``"shown"`` of an image — the name its
# lines print instead (REV-RC-33721 N5).
_DOCKER_STUB = r'''import json, sys
STATE, CALLS = %r, %r
a = sys.argv[1:]
with open(CALLS, "a") as f:
    f.write(json.dumps(a) + "\n")
with open(STATE) as f:
    im = json.load(f)
def short(n):
    for hub in ("docker.io/", "index.docker.io/"):
        if n.startswith(hub):
            n = n[len(hub):]
            break
    return n[len("library/"):] if n.startswith("library/") and n.count("/") == 1 else n
if a[:4] == ["image", "ls", "--format", "{{.Repository}}:{{.Tag}}"] and len(a) == 5:
    rec = im.get(short(a[4])) or {}
    for tag in rec.get("tags") or []:
        print("%%s:%%s" %% (rec.get("shown") or short(a[4]), tag))
    sys.exit(0)
if a[:2] == ["image", "rm"] and len(a) == 3 and not a[2].startswith("-"):
    repo, _, tag = a[2].rpartition(":")
    repo = short(repo)
    rec = im.get(repo)
    if rec is None or tag not in rec["tags"]:
        sys.stderr.write("Error response from daemon: No such image: %%s\n" %% a[2])
        sys.exit(1)
    if rec.get("used"):
        sys.stderr.write('Error response from daemon: conflict: unable to remove repository reference "%%s" (must '
                         'force) - container 3f2a1b9c0d4e is using its referenced image 9c1d2e3f4a5b\n' %% a[2])
        sys.exit(1)
    rec["tags"].remove(tag)
    if not rec["tags"]:
        del im[repo]
    with open(STATE, "w") as f:
        json.dump(im, f)
    print("Untagged: %%s" %% a[2])
    sys.exit(0)
sys.exit(2)
'''


def tgz(files, top="repo-1234567", comment=None):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        pax = {"comment": comment} if comment else None
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT, pax_headers=pax) as tf:
            for path, data in sorted(files.items()):
                ti = tarfile.TarInfo(top + "/" + path)
                ti.size = len(data)
                ti.mode = 0o755 if path.endswith(".sh") else 0o644
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def _sums(files):
    return "".join("%s  %s\n" % (hashlib.sha256(d).hexdigest(), p) for p, d in sorted(files.items())).encode()


SITE_HTML = (b"<html><head><link href=\"css/style.css\" rel=\"stylesheet\"></head><body><h1>Northwind Garden Studio</h1>"
             + b"<p>" + b"Gardens and landscapes for every season. " * 12 + b"</p></body></html>")


class FakeNet(object):
    """GitHub of the tests: the repositories of the series (by the GitHub key), the lists of the protection, 3X-UI and
    a site template (without a key)."""

    def __init__(self, scenario_path, versions=None, modes=None):
        v = dict({"goinstaller": "1.3.0", "goamnezia": "1.0.14", "govless": "1.5.0"}, **(versions or {}))
        gi = {"go-installer.sh": ("#!/bin/bash\nexec %s %s %s \"$@\"\n"
                                   % (_q(sys.executable), _q(STUB_GI), _q(scenario_path))).encode(),
              "gopack.json": json.dumps({"gopack": 1, "id": "goinstaller", "version": v["goinstaller"], "contract": [1],
                                         "entry": "go-installer.sh", "modes": [], "features": [], "terms": None,
                                         "deps": [{"name": "shield-lists", "repo": "C24Be/AS_Network_List",
                                                   "ref": "main", "path": "blacklists",
                                                   "files": ["blacklist-v4.txt", "blacklist-v6.txt"]}]}).encode()}
        self.xui = b"x-ui release " * 1000
        ga = {"bootstrap.sh": b"#!/bin/bash\necho ga\n", "lib/a.sh": b"echo a\n",
              "docs/terms.ru.txt": "Условия goAmnezia Pro.\n<b>жирно</b>\x1b[31m".encode(),
              "docs/terms.en.txt": b"Terms of goAmnezia Pro.\n",
              "templates_catalog.json": json.dumps({"categories": [{"id": "b", "templates": [
                  {"id": "gh_test_site", "repo_url": "https://github.com/example/site", "sparse_path": ""},
                  {"id": "x" * 70, "repo_url": "https://github.com/example/long", "sparse_path": ""}]}]}).encode(),
              "gopack.json": json.dumps({"gopack": 1, "id": "goamnezia", "version": v["goamnezia"], "contract": [1],
                                         "entry": "bootstrap.sh", "modes": (modes or {}).get("goamnezia",
                                                                                             ["lite", "lite_site", "pro"]),
                                         "features": ["family6"], "terms": {"ru": "docs/terms.ru.txt",
                                                                            "en": "docs/terms.en.txt"},
                                         "deps": []}).encode()}
        gv = {"bootstrap.sh": b"#!/bin/bash\necho gv\n",
              "templates_catalog.json": ga["templates_catalog.json"],
              "gopack.json": json.dumps({"gopack": 1, "id": "govless", "version": v["govless"], "contract": [1],
                                         "entry": "bootstrap.sh", "modes": ["pro", "lite"], "features": ["family6"],
                                         "terms": None,
                                         "deps": [{"name": "govless-xui", "repo": "MHSanaei/3x-ui", "tag": "v3.11.0",
                                                   "asset": "x-ui-linux-{arch}.tar.gz",
                                                   "sha256": {"amd64": hashlib.sha256(self.xui).hexdigest()}}]})
              .encode()}
        # монорепозиторий серии: продукт — подкаталог, ветка продукта — вложенный
        # подкаталог (goamnezia/dev). gopack.sha256 и gopack.json — внутри продукта.
        self.files = {}
        plain = {"goinstaller": gi, "goamnezia": ga, "govless": gv}
        listed = {"goinstaller": gi, "goamnezia": ga, "govless": gv}
        for sub in ("", "goamnezia", "govless", "goamnezia/dev", "goamnezia/test", "govless/dev", "govless/test"):
            name = sub.split("/")[0] or "goinstaller"
            files = dict(plain[name])
            files["gopack.sha256"] = _sums(listed[name])
            files["README.md"] = b"not in the component\n"              # not listed: never in the package
            pre = sub + "/" if sub else ""
            for p, data in files.items():
                self.files[pre + p] = data
        self.repos = {pkg.REPO: self.files}
        self.site = tgz({"index.html": SITE_HTML, "css/style.css": b"body{}", "README.md": b"readme",
                         "package.json": b"{}"}, "site-HEAD", comment="ab" * 20)
        self.urls = []
        self.key_ok = True

    def get(self, url, key=None, limit=pkg.REPO_MAX, accept=None):
        self.urls.append((url, bool(key)))
        if url.startswith("https://api.github.com/repos/%s/" % pkg.REPO):
            if key and not self.key_ok:                                # ключ, если он есть, публичному репо не нужен
                raise pkg.PkgError("E_GH_KEY", {"http": 401})
            if "/commits/" in url:
                return hashlib.sha1(url.encode()).hexdigest().encode()
            if "/tarball/" in url:
                return tgz(self.files, pkg.REPO.replace("/", "-") + "-abc1234")
        elif key:
            raise AssertionError("the GitHub key went to a foreign repository: %s" % url)
        for repo, files in self.repos.items():
            if url.startswith("https://api.github.com/repos/%s/commits/" % repo):
                return hashlib.sha1(repo.encode()).hexdigest().encode()
            if url.startswith("https://api.github.com/repos/%s/tarball/" % repo):
                return tgz(files, repo.replace("/", "-") + "-abc1234")
        if url.startswith("https://api.github.com/repos/C24Be/AS_Network_List/commits/") or \
                url.startswith("https://api.github.com/repos/MHSanaei/3x-ui/commits/"):
            return b"c" * 40
        if url.startswith("https://raw.githubusercontent.com/C24Be/AS_Network_List/"):
            return b"192.0.2.0/24\n"
        if url == "https://github.com/MHSanaei/3x-ui/releases/download/v3.11.0/x-ui-linux-amd64.tar.gz":
            return self.xui
        if url == "https://github.com/example/site/archive/HEAD.tar.gz":
            return self.site
        raise pkg.PkgError("E_PKG_FETCH", {"url": url})


class NodeWorld(object):
    """``base`` — a temporary directory; the node lives in ``base``/node."""

    def __init__(self, base, password=PASSWORD):
        self.base = base
        self.R = os.path.join(base, "node")
        self.stubs = os.path.join(base, "stubs")
        for d in (self.R, self.stubs, self.R + "/etc", self.R + "/root/.ssh", self.R + "/run", self.R + "/proc",
                  self.R + "/var/log", self.R + "/var/lib", self.R + "/opt", self.R + "/.units"):
            os.makedirs(d, exist_ok=True)
        self.path = self.stubs + ":" + SYS_PATH
        self.blob = base64.b64encode(struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) +
                                     hashlib.sha256(b"node-host-key").digest()).decode()
        self.calls = os.path.join(base, "ssh-calls.jsonl")
        self.plan = os.path.join(base, "plan.json")
        self.scenario = os.path.join(base, "scenario.json")
        self.gi_calls = os.path.join(base, "gi-calls.jsonl")
        self.world = os.path.join(base, "world.json")
        with open(self.world, "w") as f:
            json.dump({"root": self.R, "python": sys.executable, "host": HOST, "blob": self.blob,
                       "password": password, "plan": self.plan, "calls": self.calls, "path": self.path}, f)
        self.set_scenario()
        self.set_plan({})
        self.facts()
        self._stubs()
        _exe(os.path.join(base, "ssh"), "#!/bin/sh\nexec %s %s %s ssh \"$@\"\n"
             % (_q(sys.executable), _q(FAKE_SSH), _q(self.world)))
        _exe(os.path.join(base, "ssh-keyscan"), "#!/bin/sh\nexec %s %s %s keyscan \"$@\"\n"
             % (_q(sys.executable), _q(FAKE_SSH), _q(self.world)))
        self.fp = sshc.fingerprint(base64.b64decode(self.blob))
        self.net = FakeNet(self.scenario)

    @classmethod
    def attach(cls, base):
        """The world a test process made, seen from another process (the session process of the panel's window,
        NODE-W1: tests/fixtures/nodes/web_child.py) — nothing is written."""
        self = cls.__new__(cls)
        self.base = base
        self.R = os.path.join(base, "node")
        self.stubs = os.path.join(base, "stubs")
        self.path = self.stubs + ":" + SYS_PATH
        self.blob = base64.b64encode(struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) +
                                     hashlib.sha256(b"node-host-key").digest()).decode()
        self.calls = os.path.join(base, "ssh-calls.jsonl")
        self.plan = os.path.join(base, "plan.json")
        self.scenario = os.path.join(base, "scenario.json")
        self.gi_calls = os.path.join(base, "gi-calls.jsonl")
        self.world = os.path.join(base, "world.json")
        self.fp = sshc.fingerprint(base64.b64decode(self.blob))
        self.net = FakeNet(self.scenario)
        return self

    def set_scenario(self, **kw):
        doc = dict({"check": "ok", "apply": "ok", "replayed": False, "root": self.R, "calls": self.gi_calls}, **kw)
        with open(self.scenario, "w") as f:
            json.dump(doc, f)

    def goinstall(self, **scenario):
        """goInstaller 1.3.2 installed on the node (``/usr/local/bin/goinstall`` — the stub): ``installed`` — the products
        that stand ({id: {"version", "mode", "caps"}}), and the other keys of the stub's scenario (U1–U1.2)."""
        with open(self.scenario) as f:
            doc = json.load(f)
        doc.update(scenario)
        doc.setdefault("installed", {"goamnezia": {"version": "1.0.14", "mode": "lite"}})
        with open(self.scenario, "w") as f:
            json.dump(doc, f)
        os.makedirs(self.R + "/usr/local/bin", exist_ok=True)
        _exe(self.R + "/usr/local/bin/goinstall", "#!/bin/sh\nexec %s %s %s \"$@\"\n"
             % (_q(sys.executable), _q(STUB_GI), _q(self.scenario)))

    def docker(self, images):
        """Docker on the node (a stub of ``docker image ls|rm``, Н-122): ``images`` — {repository: {"tags": [tag, …],
        "used": a container uses it}}. Without this call the node has no docker at all. What it was asked —
        ``docker_calls()``, what it still holds — ``docker_images()``."""
        with open(self.R + "/.docker.json", "w") as f:
            json.dump(images, f)
        _exe(self.stubs + "/docker", "#!%s\n%s" % (sys.executable, _DOCKER_STUB % (self.R + "/.docker.json",
                                                                              self.R + "/.docker-calls.jsonl")))

    def docker_images(self):
        with open(self.R + "/.docker.json") as f:
            return json.load(f)

    def docker_calls(self):
        try:
            with open(self.R + "/.docker-calls.jsonl") as f:
                return [json.loads(x) for x in f.read().splitlines()]
        except OSError:
            return []

    def users(self):
        """The users the products on the node hold now (the stub): {id: {name: {"family", "addr"}}}."""
        try:
            with open(self.R + "/.gi-users.json") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def set_plan(self, plan):
        with open(self.plan, "w") as f:
            json.dump(plan, f)

    def facts(self, mem_kb=2015232, ss="", os_id="ubuntu", ver="24.04", addr6=True):
        # as on Ubuntu 24.04 and Debian 12: /etc/os-release is a link to ../usr/lib/os-release (stand Н-35)
        os.makedirs(self.R + "/usr/lib", exist_ok=True)
        with open(self.R + "/usr/lib/os-release", "w") as f:
            f.write('PRETTY_NAME="x"\nID=%s\nVERSION_ID="%s"\n' % (os_id, ver))
        if not os.path.islink(self.R + "/etc/os-release"):
            if os.path.exists(self.R + "/etc/os-release"):
                os.unlink(self.R + "/etc/os-release")
            os.symlink("../usr/lib/os-release", self.R + "/etc/os-release")
        with open(self.R + "/proc/meminfo", "w") as f:
            f.write("MemTotal:       %d kB\n" % mem_kb)
        with open(self.R + "/.ss", "w") as f:
            f.write(ss)
        addrs = [{"family": "inet", "local": HOST, "scope": "global"}]
        if addr6:
            addrs.append({"family": "inet6", "local": ADDR6, "scope": "global"})
        with open(self.R + "/.ip.json", "w") as f:
            json.dump([{"ifname": "eth0", "addr_info": addrs}], f)

    def _stubs(self):
        R, S = self.R, self.stubs
        py = sys.executable
        os.symlink(py, os.path.join(S, "python3"))
        _exe(S + "/id", '#!/bin/sh\n[ "$1" = -u ] && { echo 0; exit 0; }\n[ "$1" = kaskad ] && [ -f "%s/.user-kaskad" ] '
                        '&& exit 0\nexit 1\n' % R)
        # useradd/userdel (NODE-RETAKE): the user as ``useradd --system`` makes him — /etc/passwd and /etc/shadow of the
        # node hold his lines (scripts._WHO reads them); ``id kaskad`` — by the mark /.user-kaskad
        _exe(S + "/useradd", '#!/bin/sh\nexec %s %s %s add\n' % (_q(py), _q(USERS_STUB), _q(R)))
        _exe(S + "/userdel", '#!/bin/sh\nexec %s %s %s del\n' % (_q(py), _q(USERS_STUB), _q(R)))
        for n in ("passwd", "chown", "pkill", "sudo", "sleep"):
            _exe(S + "/" + n, "#!/bin/sh\nexit 0\n")
        _exe(S + "/visudo", '#!/bin/sh\n[ -f "$2" ] && grep -q "kaskad ALL=(root) NOPASSWD: /usr/local/sbin/kaskad-node'
                            ' --ssh" "$2"\n')
        _exe(S + "/install", "#!%s\nimport os,sys\na=sys.argv[1:]\nmode=0o755\nd=False\nps=[]\ni=0\n"
                             "while i<len(a):\n    x=a[i]\n    if x=='-d': d=True\n"
                             "    elif x=='-m': mode=int(a[i+1],8); i+=1\n    elif x in ('-o','-g'): i+=1\n"
                             "    else: ps.append(x)\n    i+=1\n"
                             "for p in ps:\n    os.makedirs(p,exist_ok=True); os.chmod(p,mode)\n" % py)
        _exe(S + "/sha256sum", "#!%s\nimport hashlib,sys\nprint(hashlib.sha256(sys.stdin.buffer.read()).hexdigest()+'  -')\n"
             % py)
        _exe(S + "/base64", "#!%s\nimport base64,sys\nd=sys.stdin.buffer.read()\n"
                            "sys.stdout.buffer.write(base64.b64decode(b''.join(d.split())) if '-d' in sys.argv "
                            "else base64.b64encode(d))\n" % py)
        _exe(S + "/systemctl", '#!/bin/sh\nif [ "$1" = is-active ]; then f="%s/.units/$2"; if [ -f "$f" ]; then '
                               'cat "$f"; exit 0; fi; echo inactive; exit 3; fi\nexit 0\n' % R)
        _exe(S + "/systemd-run", "#!%s\nimport json,subprocess,sys\na=sys.argv[1:]\nunit=None\ni=0\n"
                                 "while i<len(a) and a[i].startswith('-'):\n"
                                 "    if a[i].startswith('--unit='): unit=a[i][7:]\n"
                                 "    if a[i]=='-p': i+=1\n    i+=1\n"
                                 "open(%r,'a').write(json.dumps({'unit':unit,'argv':a})+'\\n')\n"
                                 "if any(x.startswith('--on-active') for x in a[:i]):\n"
                                 "    open(%r,'a').write(json.dumps(a[i:])+'\\n'); sys.exit(0)\n"
                                 "subprocess.run(a[i:])\n" % (py, R + "/.systemd-run.log", R + "/.timers"))
        _exe(S + "/ss", '#!/bin/sh\ncat "%s/.ss"\n' % R)
        _exe(S + "/ip", '#!/bin/sh\ncat "%s/.ip.json"\n' % R)
        _exe(S + "/dpkg", "#!/bin/sh\necho amd64\n")
        _exe(S + "/ufw", "#!/bin/sh\necho 'Status: inactive'\n")

    def package(self, iid, products=None, pubkey=None, tag="0" * 32, created=None, shield=None):
        """A real package (pkg.plan + pkg.build over FakeNet) and its key -> (key line, directory, manifest bytes)."""
        created = int(created or time.time())
        products = products or [ga(iid, created=created)]
        refs = dict((n, "main") for n in ["goinstaller"] + [p["id"] for p in products])
        pl = pkg.plan([p["id"] for p in products], refs, GH_KEY, self.net)
        for p in products:
            p["version"] = pl["versions"][p["id"]]
        shield = shield or {"scan": True, "vk": True, "allow": []}
        out = os.path.join(self.base, "gwpkg-" + iid)
        built = pkg.build(pl, products, shield, iid, created, refs, out, self.net)
        key = kik.make(flow.payload(iid, tag, created, "ru", {"addr4": HOST, "addr6": ADDR6}, pubkey or PUBKEY,
                                    built["manifest_sha256"], shield, products))
        with open(out + "/manifest.json", "rb") as f:
            return key, out, f.read()

    def agent_source(self):
        """The mediator as it goes to the node, with the sandbox of this world (tests only)."""
        src = _AGENT_SOURCE().decode()
        for old, new in (('ROOT = ""', "ROOT = %r" % self.R), ("OWNER_UID = 0", "OWNER_UID = %d" % os.getuid()),
                         ("    return os.geteuid() == 0", "    return True"),
                         ('"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"',
                          '"PATH": %r' % self.path)):
            assert src.count(old) == 1, old
            src = src.replace(old, new)
        return src.encode()

    def patches(self):
        """The gateway side pointed at this world."""
        hooks = FakeHooks()
        self.hooks = hooks
        real_ctl = store.ctl_dir

        def ctl_dir(nid):                     # the sockets of ssh near the world: sun_path ≤ 104 bytes on macOS
            real_ctl(nid)                     # (the checks of the id stay)
            return os.path.join(self.base, "ctl", nid)
        return [mock.patch.object(store, "ctl_dir", ctl_dir),
                mock.patch.object(sshc, "SSH", os.path.join(self.base, "ssh")),
                mock.patch.object(sshc, "KEYSCAN", os.path.join(self.base, "ssh-keyscan")),
                mock.patch.object(sshc, "_sleep", lambda s: None),
                mock.patch.object(flow, "_sleep", lambda s: None),
                mock.patch.object(scripts, "_ROOT", self.R),
                mock.patch.object(scripts, "_PATH", self.path),
                mock.patch.object(scripts, "agent_source", self.agent_source),
                mock.patch.object(flow, "gh_key", lambda: GH_KEY),
                mock.patch.object(flow, "own_allow", lambda: ["198.51.100.7"]),
                mock.patch.object(flow, "HOOKS", hooks),
                mock.patch.object(pkg, "Net", lambda: self.net)]

    def systemd_runs(self, unit_prefix="kaskad-node-install-"):
        try:
            with open(self.R + "/.systemd-run.log") as f:
                lines = f.read().splitlines()
        except OSError:
            return []
        return [json.loads(x) for x in lines if (json.loads(x).get("unit") or "").startswith(unit_prefix)]

    def fire_timers(self):
        """The commands systemd-run put off (``--on-active``): run them now, as the timer would."""
        import subprocess
        try:
            with open(self.R + "/.timers") as f:
                cmds = [json.loads(x) for x in f.read().splitlines()]
        except OSError:
            return 0
        os.unlink(self.R + "/.timers")
        for c in cmds:
            subprocess.run(c, env={"PATH": self.path}, check=False)
        return len(cmds)

    def kaskad_user(self, uid=998, home="/home/kaskad", shell="/bin/sh", password="!", ak=None):
        """A user kaskad on the node made before (NODE-RETAKE): as a Kaskad makes him by default; ``ak`` — the lines of
        his authorized_keys (None — no file)."""
        import subprocess
        subprocess.run([sys.executable, USERS_STUB, self.R, "add", str(uid), home, shell, password], check=True)
        if ak is not None:
            os.makedirs(self.R + "/home/kaskad/.ssh", exist_ok=True)
            os.chmod(self.R + "/home/kaskad/.ssh", 0o700)
            with open(self.R + "/home/kaskad/.ssh/authorized_keys", "w") as f:
                f.write("".join(x + "\n" for x in ak))
            os.chmod(self.R + "/home/kaskad/.ssh/authorized_keys", 0o600)

    def other_gateway(self, nid="n-ffffffff", node=True):
        """NODE-RETAKE: the management of another Kaskad on the node — node.json of its ``nid`` (``node`` False — gone,
        what is left after it), its mediator, policy, sudoers, the user kaskad of its profile with its key."""
        os.makedirs(self.R + "/etc/kaskad-node", exist_ok=True)
        if node:
            with open(self.R + "/etc/kaskad-node/node.json", "w") as f:
                f.write('{"enrolled":1,"iid":"00000000000000aa","nid":"%s","pubkey_fp":"old"}\n' % nid)
        with open(self.R + "/etc/kaskad-node/policy.json", "w") as f:
            f.write('{"actions":["version"],"contract":1}\n')
        for p, text in (("/usr/local/sbin/kaskad-node", "# the mediator of the Kaskad before\n"),
                        ("/etc/sudoers.d/kaskad-node", "kaskad ALL=(root) NOPASSWD: /old\n")):
            os.makedirs(os.path.dirname(self.R + p), exist_ok=True)
            with open(self.R + p, "w") as f:
                f.write(text)
        self.kaskad_user(ak=['restrict,command="sudo -n /usr/local/sbin/kaskad-node --ssh" %s kaskad-node:%s'
                             % (OTHER_PUBKEY, nid)])

    def leftovers(self):
        """What of the gateway is on the node (К6): [paths]."""
        out = []
        for p in ("/usr/local/sbin/kaskad-node", "/etc/kaskad-node", "/etc/sudoers.d/kaskad-node",
                  "/home/kaskad", "/var/lib/kaskad-node", "/.user-kaskad", "/var/lib/kaskad-node-prev"):
            if os.path.lexists(self.R + p):
                out.append(p)
        try:
            with open(self.R + "/root/.ssh/authorized_keys") as f:
                if any("kaskad-setup:" in x for x in f.read().splitlines()):
                    out.append("/root/.ssh/authorized_keys:kaskad-setup")
        except OSError:
            pass
        # k3-select: dirs=!* — the /run of the sandbox node (a temp root), no folder of the repository
        for n in os.listdir(self.R + "/run"):
            if n.startswith("kaskad-check."):
                out.append("/run/" + n)
        return out

    def calls_text(self):
        try:
            with open(self.calls) as f:
                return f.read()
        except OSError:
            return ""


class FakeHooks(flow.Hooks):
    """The pool of the tests: ``exit_add`` keeps the texts it got (never printed), ``legs`` answers ``alive``."""

    def __init__(self):
        self.added = []
        self.alive = True
        self.fail_add = False
        self.n = 0

    def runner(self):
        return None

    def exit_add(self, text, group):
        if self.fail_add:
            from kaskad.errors import KaskadError
            raise KaskadError("the pool is busy")
        self.n += 1
        self.added.append((text, group))
        return {"ok": True, "added": [{"id": "e-%010x" % self.n, "name": "x"}]}

    def coming(self, text):
        """The id the next ``exit_add`` gives (the preview of the pool says it before the pool changes)."""
        return ["e-%010x" % (self.n + 1)]

    def legs(self, ids):
        return dict((i, self.alive) for i in ids)


def ui(answers=None, password=PASSWORD):
    """A Ui answering the questions in order (default — the first option) and keeping what was said and shown."""

    class _Ui(flow.Ui):
        def __init__(self):
            self.said, self.shown, self.asked = [], [], []
            self.answers = list(answers or [])

        def say(self, line):
            self.said.append(line)

        def choose(self, question, options, default=1, flag=None):
            self.asked.append(question)
            return self.answers.pop(0) if self.answers else 1

        def password(self, prompt):
            return password

        def show_secret(self, lines):
            self.shown.extend(lines)

    return _Ui()


def _pub(seed):
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + hashlib.sha256(seed).digest()
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


PUBKEY = _pub(b"gateway-of-the-tests")
OTHER_PUBKEY = _pub(b"another-gateway")


def ga(iid, mode="lite", families=(4,), port=443, domain=None, created=0, profiles=None):
    p = {"id": "goamnezia", "ref": "main", "version": "1.0.14", "mode": mode, "domain": domain,
         "site": {"template": "random"} if domain else None, "terms": {"accepted": True, "at": created},
         "profiles": profiles or [{"profile": "awg2", "line": "2.0", "port": port, "preset": "default"}],
         "dns": ["1.1.1.1", "1.0.0.1"]}
    p["users"] = flow.users_of(iid, p, list(families))
    return flow._order(p)


def gv(iid, mode="pro", families=(4,), domain="vpn.example.com", created=0):
    p = {"id": "govless", "ref": "main", "version": "1.5.0", "mode": mode, "domain": domain if mode == "pro" else None,
         "site": {"template": "random"} if mode == "pro" else None, "terms": {"accepted": True, "at": created},
         "sni": None if mode == "pro" else "auto", "transport": "tcp", "fp": "chrome", "panel_port": 28443,
         "sub_port": 28444}
    p["users"] = flow.users_of(iid, p, list(families))
    return flow._order(p)


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def opts(**kw):
    o = {"host": HOST, "port": 22, "auth": "password", "fingerprint": None, "products": ["goamnezia"],
         "ga_mode": "lite", "families": [4], "shield": {"scan": True, "vk": True}, "lang": "ru",
         "accept_terms": True, "yes": True}
    o.update(kw)
    return o
