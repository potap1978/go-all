"""The scripts the gateway runs as root on an exit node through ``ssh … root@<node> 'bash -s'`` (К13.1, раздел 3):

    probe(agent_src)                      Ш1: the facts of the node — the mediator's ``info`` run once without being
                                          installed (``"agent": null``); nothing is written
    check(iid, installer, key)            Ш4: ``go-installer.sh --install-key check`` from /run/kaskad-check.<iid> (0700),
                                          removed by the same script; the last line — the result К9.2
    setup(nid, iid, pubkey, agent_src)    Ш5: the user kaskad, the mediator, policy.json, node.json, sudoers (checked
                                          by ``visudo -cf`` before it is put in place), the key with the forced
                                          command; a failure removes what this run made
    tail(iid)                             Ш5, the end: the line ``kaskad-setup:<iid>`` out of root's authorized_keys
    undo(nid)                             Ш5 failed after the setup (the gateway could not sign in as kaskad): the same
                                          removal as ``unenroll``, while root is still open

Every value put into a script is ours and checked by an expression right here (К13.1: nothing of a key, of an answer
of the node or of a person goes into a command line); a file goes as base64 inside a quoted here-document. The last
line of each script is one JSON line ``{"ok", "code", "message"}`` (``check`` — the result К9.2 after the line
``KASKAD-RC <rc>``). ``root`` and ``path`` are for the tests only (a prefix of the paths and the PATH of their stub
commands); the gateway never passes them."""

import base64
import hashlib
import json
import re

from . import agent

PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
NID = re.compile(r"\An-[0-9a-f]{8}\Z")
IID = re.compile(r"\A[0-9a-f]{16}\Z")
PUBKEY = re.compile(r"\Assh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}\Z")
KEY = re.compile(r"\AKIK[0-9]{1,3}\.[A-Za-z0-9_-]+\.[0-9a-f]{16}\Z")
_SAFE = re.compile(r"\A[A-Za-z0-9/._:-]*\Z")
MARK = "# kaskad-node-script: %s"
_ROOT = ""                          # tests only (module variables, never the environment): a prefix of the paths …
_PATH = PATH                        # … and the PATH of their stub commands
EOF_MARK = "KASKAD_B64_END"


def _need(rx, value, what):
    if not isinstance(value, str) or not rx.match(value):
        raise ValueError("bad %s" % what)
    return value


def _head(kind, root, path):
    root = _ROOT if root is None else root
    path = _PATH if path is None else path
    _need(_SAFE, root, "root")
    _need(_SAFE, path, "path")
    return ["#!/bin/bash", MARK % kind, "set -u", "export PATH='%s' LANG=C.UTF-8" % path, "R='%s'" % root]


def _b64(data):
    text = base64.b64encode(data).decode("ascii")
    return "\n".join(text[i:i + 76] for i in range(0, len(text), 76))


def _heredoc(data):
    return "<<'%s'\n%s\n%s" % (EOF_MARK, _b64(data), EOF_MARK)


def _out(ok, code, message):
    return "printf '%%s\\n' '%s'" % json.dumps({"ok": ok, "code": code, "message": message}, sort_keys=True)


def agent_source():
    """The text of the mediator as it goes to the node (this very file of the package)."""
    with open(agent.__file__, "rb") as f:
        return f.read()


def policy_json():
    return json.dumps({"contract": 1, "actions": list(agent.ACTIONS)}, sort_keys=True, separators=(",", ":"))


def probe(agent_src, root=None, path=None):
    lines = _head("probe", root, path) + [
        "command -v python3 >/dev/null 2>&1 || { %s; exit 0; }" % _out(False, "E_OS_UNSUPPORTED", "no python3"),
        "SRC=$(base64 -d %s\n)" % _heredoc(agent_src),
        'exec python3 -I -c "$SRC" probe',
    ]
    return "\n".join(lines) + "\n"


def check(iid, installer, key, root=None, path=None):
    _need(IID, iid, "iid")
    _need(KEY, key, "key")
    lines = _head("check", root, path) + [
        "umask 077",
        'D="$R/run/kaskad-check.%s"' % iid,
        'rm -rf "$D"',
        'mkdir -m 0700 "$D" || { %s; exit 0; }' % _out(False, "E_SETUP_FAILED", "no temporary directory"),
        "trap 'rm -rf \"$D\"' EXIT",
        'base64 -d > "$D/go-installer.sh" %s' % _heredoc(installer),
        'base64 -d > "$D/key" %s' % _heredoc((key + "\n").encode("ascii")),          # data, never a word of a command
        'OUT=$(env -i PATH="$PATH" HOME=/root LANG=C.UTF-8 /bin/bash "$D/go-installer.sh" --install-key check '
        '--key-file "$D/key" --json 2>/dev/null </dev/null)',
        "RC=$?",
        'printf "KASKAD-RC %d\\n" "$RC"',
        "printf '%s\\n' \"$OUT\" | tail -n 1",
    ]
    return "\n".join(lines) + "\n"


def setup(nid, iid, pubkey, agent_src, fp, enrolled, root=None, path=None):
    """Ш5 (раздел 3.2). Repeated for the same node (``nid`` in node.json) it puts the files of К6 back as they must
    be; another gateway's node (another ``nid``) or a user ``kaskad`` that is not ours — a refusal, nothing touched."""
    _need(NID, nid, "nid")
    _need(IID, iid, "iid")
    _need(PUBKEY, pubkey, "pubkey")
    _need(re.compile(r"\ASHA256:[A-Za-z0-9+/]{43}\Z"), fp, "fingerprint")
    if not isinstance(enrolled, int) or isinstance(enrolled, bool) or enrolled < 0:
        raise ValueError("bad time")
    total = hashlib.sha256(agent_src).hexdigest()
    node = json.dumps({"nid": nid, "iid": iid, "pubkey_fp": fp, "enrolled": enrolled}, sort_keys=True,
                      separators=(",", ":"))
    ak = 'restrict,command="sudo -n /usr/local/sbin/kaskad-node --ssh" %s kaskad-node:%s' % (pubkey, nid)
    sudoers = ("# kaskad-node: the user kaskad may only run the mediator (Kaskad, exit node)\\n"
               "Defaults:kaskad !requiretty, env_reset, !lecture\\n"
               'Defaults:kaskad env_keep += \\"SSH_ORIGINAL_COMMAND\\"\\n'
               "kaskad ALL=(root) NOPASSWD: /usr/local/sbin/kaskad-node --ssh\\n")
    lines = _head("setup", root, path) + [
        "umask 022",
        "NID='%s'" % nid,
        "FRESH=1; MADE_USER=0",
        "undo() {",
        '    [ "$FRESH" = 1 ] || return 0',
        '    rm -f "$R/etc/sudoers.d/kaskad-node" "$R/etc/sudoers.d/.kaskad-node.tmp" "$R/usr/local/sbin/kaskad-node" '
        '"$R/usr/local/sbin/.kaskad-node.tmp"',
        '    rm -rf "$R/etc/kaskad-node" "$R/var/lib/kaskad-node"',
        '    [ "$MADE_USER" = 1 ] && userdel -r kaskad >/dev/null 2>&1',
        "    return 0",
        "}",
        "die() { undo; printf '{\"code\":\"E_SETUP_FAILED\",\"message\":\"%s\",\"ok\":false}\\n' \"$1\"; exit 0; }",
        '[ "$(id -u)" = 0 ] || die not_root',
        "for c in python3 sudo visudo useradd userdel passwd base64 sha256sum install; do",
        '    command -v "$c" >/dev/null 2>&1 || die "no_$c"',
        "done",
        'if [ -f "$R/etc/kaskad-node/node.json" ]; then',
        "    python3 -I -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get(\"nid\") == sys.argv[2] "
        "else 1)' \"$R/etc/kaskad-node/node.json\" \"$NID\" >/dev/null 2>&1 || die other_gateway",
        "    FRESH=0",
        "elif id kaskad >/dev/null 2>&1; then",
        "    die user_exists",
        "fi",
        # node.json first — before useradd: an undo after a drop anywhere below finds the mark of this nid and removes
        # the user kaskad it made (NODE-K1 «не закрыто»: a drop between useradd and node.json left him on the node)
        'install -d -m 0755 -o root -g root "$R/etc/kaskad-node" || die dirs',
        "( umask 077; printf '%%s\\n' '%s' > \"$R/etc/kaskad-node/.node.tmp\" ) && chmod 0600 "
        '"$R/etc/kaskad-node/.node.tmp" && mv -f "$R/etc/kaskad-node/.node.tmp" "$R/etc/kaskad-node/node.json" '
        "|| die node" % node,
        "if ! id kaskad >/dev/null 2>&1; then",
        "    useradd --system --create-home --home-dir /home/kaskad --shell /bin/sh kaskad >/dev/null 2>&1 "
        "|| die useradd",
        "    MADE_USER=1",
        "fi",
        "passwd -l kaskad >/dev/null 2>&1 || die passwd",
        'install -d -m 0755 -o root -g root "$R/etc/kaskad-node" "$R/usr/local/sbin" "$R/etc/sudoers.d" || die dirs',
        'install -d -m 0700 -o root -g root "$R/var/lib/kaskad-node" "$R/var/lib/kaskad-node/pkg" || die dirs',
        'T="$R/usr/local/sbin/.kaskad-node.tmp"',
        'base64 -d > "$T" %s' % _heredoc(agent_src),
        '[ "$(sha256sum < "$T" | cut -d" " -f1)" = "%s" ] || die agent_sum' % total,
        'chown root:root "$T" && chmod 0755 "$T" && mv -f "$T" "$R/usr/local/sbin/kaskad-node" || die agent',
        "printf '%%s\\n' '%s' > \"$R/etc/kaskad-node/.policy.tmp\" && chmod 0644 \"$R/etc/kaskad-node/.policy.tmp\" "
        '&& mv -f "$R/etc/kaskad-node/.policy.tmp" "$R/etc/kaskad-node/policy.json" || die policy' % policy_json(),
        'S="$R/etc/sudoers.d/.kaskad-node.tmp"',
        "printf '%s' > \"$S\" && chmod 0440 \"$S\" || die sudoers" % sudoers,
        'visudo -cf "$S" >/dev/null 2>&1 || { rm -f "$S"; die sudoers_check; }',
        'mv -f "$S" "$R/etc/sudoers.d/kaskad-node" || die sudoers',
        'install -d -m 0700 -o kaskad -g kaskad "$R/home/kaskad/.ssh" || die ssh_dir',
        'A="$R/home/kaskad/.ssh/.authorized_keys.tmp"',
        "( umask 077; printf '%%s\\n' '%s' > \"$A\" ) && chown kaskad:kaskad \"$A\" && chmod 0600 \"$A\" "
        '&& mv -f "$A" "$R/home/kaskad/.ssh/authorized_keys" || die authorized_keys' % ak,
        'V=$(python3 -I "$R/usr/local/sbin/kaskad-node" version 2>/dev/null </dev/null)',
        'case "$V" in *\'"ok": true\'*) ;; *) die agent_run ;; esac',
        _out(True, "OK", ""),
    ]
    return "\n".join(lines) + "\n"


def tail(iid, root=None, path=None):
    """Ш5, the end (раздел 3.2): the line of the temporary key of the gateway ``… kaskad-setup:<iid>`` goes from
    root's authorized_keys; the other lines stay as they are."""
    _need(IID, iid, "iid")
    code = ("import os,re,sys\n"
            "p=sys.argv[1]; tag=sys.argv[2]\n"
            "try:\n"
            "    st=os.lstat(p)\n"
            "except OSError:\n"
            "    sys.exit(0)\n"
            "lines=open(p,'rb').read().split(b'\\n')\n"
            "keep=[x for x in lines if not re.search(rb' kaskad-setup:'+tag.encode()+rb'\\s*$', x)]\n"
            "if keep!=lines:\n"
            "    t=p+'.kaskad-tmp'\n"
            "    fd=os.open(t,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)\n"
            "    os.write(fd,b'\\n'.join(keep)); os.close(fd)\n"
            "    os.chmod(t,st.st_mode&0o7777)\n"
            "    try:\n"
            "        os.chown(t,st.st_uid,st.st_gid)\n"
            "    except OSError:\n"
            "        pass\n"
            "    os.rename(t,p)\n")
    lines = _head("tail", root, path) + [
        "CODE=$(base64 -d %s\n)" % _heredoc(code.encode("ascii")),
        'python3 -I -c "$CODE" "$R/root/.ssh/authorized_keys" \'%s\' >/dev/null 2>&1 || { %s; exit 0; }'
        % (iid, _out(False, "E_SETUP_FAILED", "authorized_keys")),
        _out(True, "OK", ""),
    ]
    return "\n".join(lines) + "\n"


def undo(nid, root=None, path=None):
    """Ш5 could not be finished (no sign-in as kaskad, the answer of the setup lost): what the setup made goes while
    root is still open — only on the node of this ``nid`` (its node.json). No node.json — nothing of ours: nothing
    touched (a user kaskad of someone else stays), the answer ok."""
    _need(NID, nid, "nid")
    lines = _head("undo", root, path) + [
        'N="$R/etc/kaskad-node/node.json"',
        '[ -f "$N" ] || { %s; exit 0; }' % _out(True, "OK", ""),
        "python3 -I -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get(\"nid\") == sys.argv[2] "
        "else 1)' \"$N\" '%s' >/dev/null 2>&1 || { %s; exit 0; }" % (nid, _out(False, "E_SETUP_FAILED",
                                                                             "other_gateway")),
        'rm -f "$R/home/kaskad/.ssh/authorized_keys" "$R/etc/sudoers.d/kaskad-node" "$R/usr/local/sbin/kaskad-node"',
        'rm -rf "$R/etc/kaskad-node" "$R/var/lib/kaskad-node"',
        "if id kaskad >/dev/null 2>&1; then pkill -KILL -u kaskad >/dev/null 2>&1; sleep 1; "
        "userdel -r kaskad >/dev/null 2>&1; fi",
        _out(True, "OK", ""),
    ]
    return "\n".join(lines) + "\n"
