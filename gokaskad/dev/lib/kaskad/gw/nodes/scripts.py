"""The scripts the gateway runs as root on an exit node through ``ssh … root@<node> 'bash -s'`` (К13.1, раздел 3):

    probe(agent_src)                      Ш1: the facts of the node — the mediator's ``info`` run once without being
                                          installed (``"agent": null``); nothing is written. Before it — the line
                                          ``KASKAD-WHO <here|none> <nid|-> <none|left|foreign>`` (NODE-RETAKE: who
                                          holds the node, by the rule ``_WHO`` the setup uses too)
    check(iid, installer, key)            Ш4: ``go-installer.sh --install-key check`` from /run/kaskad-check.<iid> (0700),
                                          removed by the same script; the last line — the result К9.2
    setup(nid, iid, pubkey, agent_src)    Ш5: the user kaskad, the mediator, policy.json, node.json, sudoers (checked
                                          by ``visudo -cf`` before it is put in place), the key with the forced
                                          command. A refusal touches nothing; before the first write the files of the
                                          node go into PREV, a failure puts them back as they were (NODE-RETAKE).
                                          ``take`` — the person agreed to take the node of another Kaskad over
    tail(iid)                             Ш5, the end: the line ``kaskad-setup:<iid>`` out of root's authorized_keys
    commit(nid)                           the last step of a take-over (all else done: the sign-in as kaskad, root's
                                          line gone, «Взять выходы»): PREV goes
    undo(nid)                             Ш5 failed after the setup (the gateway could not sign in as kaskad): PREV of
                                          this nid — the files put back as they were (a take-over: the management of
                                          the Kaskad before); else the same removal as ``unenroll``, while root is
                                          still open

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
PREV = agent.PREV                   # NODE-RETAKE: the files of the node as they were before the setup (root, 0700)
NR_DIR = agent.NEEDRESTART_DIR
NR_CONFD = agent.NEEDRESTART_CONFD
NR_MAIN = agent.NEEDRESTART_MAIN
NR_CONF = agent.NEEDRESTART_CONF
NR_MARK = agent.NEEDRESTART_MARK
NR_TEXT = agent.NEEDRESTART_TEXT
# what a setup replaces and its undo puts back: <name in PREV>:<path> (a directory goes whole)
KEPT = ("k:etc/kaskad-node", "a:usr/local/sbin/kaskad-node", "s:etc/sudoers.d/kaskad-node",
        "h:home/kaskad/.ssh/authorized_keys")

# NODE-RETAKE: who holds the node — one rule for the probe (the question «Забрать ноду?» before the choice) and the
# setup (its refusals). argv: the prefix of the paths, "1" when ``id kaskad`` knows the user. -> one line of fixed words
# «<here|none> <nid of node.json|-> <none|left|foreign>»: «here» — node.json is there (a nid not of the form — «-»);
# «left» — the user kaskad as a Kaskad makes him (useradd --system, the home /home/kaskad, the shell /bin/sh, the password
# locked) and no link where root writes in his home; REV-NODE-RETAKE N1: his primary group is the group kaskad (a system
# gid no other group has), he is a member of no group (/etc/group, /etc/gshadow), no crontab, at job or lingering systemd
# of his — nothing gives him more than Kaskad did, nothing of his runs later. Any other user kaskad (or one /etc/passwd
# does not hold) — «foreign»
_WHO = r"""import json,os,re,stat,sys
R=sys.argv[1]; known=sys.argv[2]=='1'
def kind(p,want):
    try:
        m=os.lstat(p).st_mode
    except OSError:
        return 'none'
    return 'ok' if want(m) else 'bad'
def rows(p):
    try:
        data=open(p,encoding='utf-8',errors='replace').read(1<<22)
    except OSError:
        return None
    return [x.split(':') for x in data.splitlines()]
def entry(t):
    for f in t or []:
        if f[0]=='kaskad':
            return f
    return None
def sysid(v):
    return v if re.match(r'\A[0-9]{1,9}\Z',v) is not None and 0<int(v)<1000 else None
def member(t,cols):
    return any('kaskad' in f[c].split(',') for f in t or [] for c in cols if c<len(f))
def owns(d,uid):
    try:
        return any(e.stat(follow_symlinks=False).st_uid==uid for e in os.scandir(d))
    except OSError:
        return False
n=R+'/etc/kaskad-node/node.json'
node,nid=kind(n,stat.S_ISREG),'-'
if node=='ok':
    try:
        v=json.loads(open(n,'rb').read(1<<16)).get('nid')
    except Exception:
        v=None
    nid=v if isinstance(v,str) and re.match(r'\An-[0-9a-f]{8}\Z',v) else '-'
pw,sh=entry(rows(R+'/etc/passwd')),entry(rows(R+'/etc/shadow'))
grs=rows(R+'/etc/group')
gr=entry(grs)
if pw is None:
    user='foreign' if known else 'none'
else:
    uid=sysid(pw[2]) if len(pw)==7 else None
    gid=sysid(gr[2]) if gr is not None and len(gr)==4 else None
    ok=(uid is not None and gid is not None and pw[3]==gid
        and [f for f in grs if len(f)>2 and f[2]==gid]==[gr]
        and not member(grs,(3,)) and not member(rows(R+'/etc/gshadow'),(2,3))
        and not any(os.path.lexists(R+p) for p in ('/var/spool/cron/crontabs/kaskad','/var/spool/cron/kaskad',
                                                   '/var/lib/systemd/linger/kaskad'))
        and not any(owns(R+d,int(uid)) for d in ('/var/spool/cron/atjobs','/var/spool/at'))
        and pw[5]=='/home/kaskad' and pw[6]=='/bin/sh' and sh is not None and len(sh)>1
        and (sh[1][:1]=='!' or sh[1]=='*') and kind(R+'/home/kaskad',stat.S_ISDIR)!='bad'
        and kind(R+'/home/kaskad/.ssh',stat.S_ISDIR)!='bad'
        and kind(R+'/home/kaskad/.ssh/authorized_keys',stat.S_ISREG)!='bad')
    user='left' if ok else 'foreign'
print('here' if node!='none' else 'none',nid,user)
"""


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


def _who():
    """Bash: ``W`` — the line of ``_WHO`` on this node."""
    return ["E=0; id kaskad >/dev/null 2>&1 && E=1",
            "WHO=$(base64 -d %s\n)" % _heredoc(_WHO.encode("ascii")),
            'W=$(python3 -I -c "$WHO" "$R" "$E" 2>/dev/null </dev/null)']


def _prev():
    """Bash: ``B`` — PREV; ``BY`` — the nid of the run that made it (read without a command: a word of the node never
    runs), empty — none."""
    return ['B="$R%s"' % PREV, 'BY=; [ -f "$B/by" ] && IFS= read -r BY < "$B/by"']


def _linked():
    """Bash: true when the home of kaskad or its .ssh is a link — his own (the home is his): root writes and removes
    nothing through it (REV-NODE-RETAKE N2)."""
    return '{ [ -L "$R/home/kaskad" ] || [ -L "$R/home/kaskad/.ssh" ]; }'


def _needrestart_vars():
    return ['NR_DIR="$R%s"' % NR_DIR, 'NR_CONFD="$R%s"' % NR_CONFD, 'NR_MAIN="$R%s"' % NR_MAIN,
            'NR="$R%s"' % NR_CONF, "NR_MARK='%s'" % NR_MARK,
            'nr_owned() { [ -f "$1" ] && [ ! -L "$1" ] && { IFS= read -r _nr_l < "$1" && [ "$_nr_l" = "$NR_MARK" ]; }; }']


def _restore():
    """Bash: ``restore`` — the files of PREV back where they were (``<name>.none`` — there was none: what this run put
    there goes), what this run made (the home's .ssh, /var/lib/kaskad-node, the user kaskad) goes, PREV goes. Nothing
    of PREV (no ``by``) — nothing touched. A copy cut short (no ``done``: the run stopped while it copied, nothing
    outside PREV written yet) — only PREV goes (REV-NODE-RETAKE S1). The home or its .ssh a link — nothing of it is
    touched (N2). A file that could not be put back — PREV stays, the only copy is not lost (nit 1)."""
    return _needrestart_vars() + [
        "restore() {",
        '    [ -f "$B/done" ] || { rm -rf "$B"; return 0; }',
        "    K=0; L=0; %s && L=1" % _linked(),
        "    for i in %s; do" % " ".join(KEPT),
        '        p="$R/${i#*:}"; n="$B/${i%%:*}"',
        '        if [ "$L" = 1 ] && [ "${i%%:*}" = h ]; then K=1; continue; fi',
        '        if [ -e "$n" ] || [ -L "$n" ]; then rm -rf "$p"; mv -f "$n" "$p" || K=1',
        '        elif [ -f "$n.none" ]; then rm -rf "$p"; fi',
        "    done",
        '    rm -f "$R/etc/sudoers.d/.kaskad-node.tmp" "$R/usr/local/sbin/.kaskad-node.tmp"',
        '    if [ ! -L "$NR_DIR" ] && [ -d "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ]; then',
        '        rm -f "$NR_CONFD/.99-kaskad-node.conf.tmp"',
        '        if [ -f "$B/n" ]; then',
        '            if { [ ! -e "$NR" ] && [ ! -L "$NR" ]; } || nr_owned "$NR"; then mv -f "$B/n" "$NR" || K=1; else K=1; fi',
        '        elif [ -f "$B/nr.none" ] && nr_owned "$NR"; then',
        '            rm -f "$NR" || K=1',
        "        fi",
        '        [ -f "$B/nr.dir.made" ] && rmdir "$NR_CONFD" >/dev/null 2>&1',
        "    fi",
        '    if [ "$L" = 0 ]; then',
        '        rm -f "$R/home/kaskad/.ssh/.authorized_keys.tmp"',
        '        [ -f "$B/ssh.made" ] && rm -rf "$R/home/kaskad/.ssh"',
        "    fi",
        '    [ -f "$B/lib.made" ] && rm -rf "$R/var/lib/kaskad-node"',
        '    if [ -f "$B/user.made" ] && id kaskad >/dev/null 2>&1; then',
        "        pkill -KILL -u kaskad >/dev/null 2>&1; sleep 1; userdel -r kaskad >/dev/null 2>&1",
        "    fi",
        '    [ "$K" = 1 ] || rm -rf "$B"',
        "    return 0",
        "}",
    ]


def agent_source():
    """The text of the mediator as it goes to the node (this very file of the package)."""
    with open(agent.__file__, "rb") as f:
        return f.read()


def policy_json():
    return json.dumps({"contract": 1, "actions": list(agent.ACTIONS)}, sort_keys=True, separators=(",", ":"))


def probe(agent_src, root=None, path=None):
    lines = _head("probe", root, path) + [
        "command -v python3 >/dev/null 2>&1 || { %s; exit 0; }" % _out(False, "E_OS_UNSUPPORTED", "no python3"),
    ] + _who() + [
        "printf 'KASKAD-WHO %s\\n' \"$W\"",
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


def setup(nid, iid, pubkey, agent_src, fp, enrolled, take=False, root=None, path=None):
    """Ш5 (раздел 3.2). Repeated for the same node (``nid`` in node.json) it puts the files of К6 back as they must
    be. NODE-RETAKE: another gateway's node (node.json of another ``nid``) or what one left (the user kaskad of the
    profile ``_WHO`` «left», no node.json) — a refusal unless ``take`` (the person agreed: the fixed word ``TAKE=1``,
    never a value of the node or of a person); a user kaskad not of that profile — a refusal always. A refusal comes
    before anything is written: nothing touched. Then the files of KEPT go into PREV; a failure puts them back as they
    were and removes what this run made (``restore``). PREV stays after a take-over until ``commit`` (its last step) —
    ``undo`` of this nid puts the management of the Kaskad before back."""
    _need(NID, nid, "nid")
    _need(IID, iid, "iid")
    _need(PUBKEY, pubkey, "pubkey")
    _need(re.compile(r"\ASHA256:[A-Za-z0-9+/]{43}\Z"), fp, "fingerprint")
    if not isinstance(enrolled, int) or isinstance(enrolled, bool) or enrolled < 0:
        raise ValueError("bad time")
    if take is not True and take is not False:
        raise ValueError("bad take")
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
        "TAKE=%d" % (1 if take else 0),
    ] + _prev() + _restore() + [
        "SNAP=0; MODE=fresh",
        # a refusal (nothing of PREV yet) touches nothing: ``restore`` only after this run began to write
        "die() { [ \"$SNAP\" = 1 ] && restore; printf '{\"code\":\"E_SETUP_FAILED\",\"message\":\"%s\",\"ok\":false}\\n' "
        "\"$1\"; exit 0; }",
        '[ "$(id -u)" = 0 ] || die not_root',
        "for c in python3 sudo visudo useradd userdel passwd base64 sha256sum install cp; do",
        '    command -v "$c" >/dev/null 2>&1 || die "no_$c"',
        "done",
    ] + _who() + [
        'case "$W" in',
        '    "here $NID "*) MODE=same ;;',
        '    *" foreign") die user_foreign ;;',
        '    "here "*) [ "$TAKE" = 1 ] || die other_gateway; MODE=take ;;',
        '    "none - left") [ "$TAKE" = 1 ] || die user_exists; MODE=take ;;',
        '    "none - none") ;;',
        "    *) die who ;;",
        "esac",
        # PREV: the files as they are now, before the first write (a PREV left by another run — dropped). Each copy goes
        # to «.part» and gets its name whole; «done» — the copy is whole: nothing outside PREV is written before it, and
        # ``restore`` puts back only a copy with «done» (REV-NODE-RETAKE S1: a copy cut short is never put over a file)
        'rm -rf "$B" && install -d -m 0700 -o root -g root "$B" || die snapshot',
        "SNAP=1",
        'printf \'%s\\n\' "$NID" > "$B/by" || die snapshot',
        "for i in %s; do" % " ".join(KEPT),
        '    p="$R/${i#*:}"; n="$B/${i%%:*}"',
        '    if [ -e "$p" ] || [ -L "$p" ]; then cp -a "$p" "$n.part" && mv -f "$n.part" "$n" || die snapshot',
        '    else : > "$n.none" || die snapshot; fi',
        "done",
        '[ -e "$R/home/kaskad/.ssh" ] || [ -L "$R/home/kaskad/.ssh" ] || : > "$B/ssh.made" || die snapshot',
        '[ -e "$R/var/lib/kaskad-node" ] || [ -L "$R/var/lib/kaskad-node" ] || : > "$B/lib.made" || die snapshot',
        'if [ -d "$NR_DIR" ] && [ ! -L "$NR_DIR" ]; then',
        '    if [ -d "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ]; then',
        '        if nr_owned "$NR"; then cp -a "$NR" "$B/n.part" && mv -f "$B/n.part" "$B/n" || die snapshot',
        '        elif [ ! -e "$NR" ] && [ ! -L "$NR" ]; then : > "$B/nr.none" || die snapshot; fi',
        '    elif [ ! -e "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ] && [ -f "$NR_MAIN" ] && [ ! -L "$NR_MAIN" ]; then',
        '        : > "$B/nr.none" || die snapshot',
        '        : > "$B/nr.dir.made" || die snapshot',
        "    fi",
        "fi",
        ': > "$B/done" || die snapshot',
        # a take-over (REV-NODE-RETAKE N2, nit 7): before the first write nothing of the Kaskad before runs as kaskad —
        # its sessions and processes end (none can put a link where root writes next), its «unenroll» put off for a
        # moment (it would remove the user and the mediator under this setup) is stopped
        'if [ "$MODE" = take ]; then',
        "    systemctl stop kaskad-node-unenroll.timer kaskad-node-unenroll.service >/dev/null 2>&1",
        "    pkill -KILL -u kaskad >/dev/null 2>&1",
        "fi",
        # node.json first — before useradd: an undo after a drop anywhere below finds the mark of this nid (and PREV
        # with «user.made») and removes the user kaskad it made (NODE-K1 «не закрыто»)
        'install -d -m 0755 -o root -g root "$R/etc/kaskad-node" || die dirs',
        "( umask 077; printf '%%s\\n' '%s' > \"$R/etc/kaskad-node/.node.tmp\" ) && chmod 0600 "
        '"$R/etc/kaskad-node/.node.tmp" && mv -f "$R/etc/kaskad-node/.node.tmp" "$R/etc/kaskad-node/node.json" '
        "|| die node" % node,
        "if ! id kaskad >/dev/null 2>&1; then",
        '    : > "$B/user.made" || die snapshot',          # said before: a drop right after useradd still finds it
        "    useradd --system --create-home --home-dir /home/kaskad --shell /bin/sh kaskad >/dev/null 2>&1 "
        "|| die useradd",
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
        # Protect kaskad-node-* transient units from Ubuntu/Debian needrestart restarts (owned marker drop-in only).
        'if [ -f "$B/n" ] || [ -f "$B/nr.none" ]; then',
        '    if [ -f "$B/nr.dir.made" ]; then',
        '        if [ -d "$NR_DIR" ] && [ ! -L "$NR_DIR" ] && [ -d "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ]; then rm -f "$B/nr.dir.made"',
        '        elif [ -d "$NR_DIR" ] && [ ! -L "$NR_DIR" ] && [ ! -e "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ]; then '
        'install -d -m 0755 -o root -g root "$NR_CONFD" || die needrestart',
        '        else die needrestart; fi',
        "    fi",
        '    if [ -d "$NR_DIR" ] && [ ! -L "$NR_DIR" ] && [ -d "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ] '
        '&& { { [ ! -e "$NR" ] && [ ! -L "$NR" ]; } || nr_owned "$NR"; }; then',
        '        NT="$NR_CONFD/.99-kaskad-node.conf.tmp"; rm -f "$NT"',
        '        ( set -C; base64 -d > "$NT" %s\n        ) && chown root:root "$NT" && chmod 0644 "$NT" && mv -f "$NT" "$NR" '
        '|| { rm -f "$NT"; die needrestart; }' % _heredoc(NR_TEXT.encode("ascii")),
        "    fi",
        "fi",
        # the home and its .ssh are kaskad's: a link there (made since the check of ``_WHO``) — root writes nothing
        # through it (``install -d`` would chown its target)
        "{ %s || [ -L \"$R/home/kaskad/.ssh/authorized_keys\" ]; } && die ssh_link" % _linked(),
        'install -d -m 0700 -o kaskad -g kaskad "$R/home/kaskad/.ssh" || die ssh_dir',
        'A="$R/home/kaskad/.ssh/.authorized_keys.tmp"; rm -f "$A"',
        "( umask 077; printf '%%s\\n' '%s' > \"$A\" ) && chown kaskad:kaskad \"$A\" && chmod 0600 \"$A\" "
        '&& mv -f "$A" "$R/home/kaskad/.ssh/authorized_keys" || die authorized_keys' % ak,
        # a take-over: the sessions the Kaskad before opened since the first pkill end too (its key is gone from the file
        # now; no quiet second control through a connection kept open). This gateway has not signed in as kaskad yet
        '[ "$MODE" = take ] && pkill -KILL -u kaskad >/dev/null 2>&1',
        'V=$(python3 -I "$R/usr/local/sbin/kaskad-node" version 2>/dev/null </dev/null)',
        'case "$V" in *\'"ok": true\'*) ;; *) die agent_run ;; esac',
        # a take-over: PREV stays for ``undo`` until its last step (``commit``); else it goes now
        '[ "$MODE" = take ] || rm -rf "$B"',
        _out(True, "OK", ""),
    ]
    return "\n".join(lines) + "\n"


def commit(nid, root=None, path=None):
    """NODE-RETAKE, the last step of a take-over (flow._commit: after the sign-in as kaskad, root's line gone and
    «Взять выходы» or right after Ш5 of an installation): PREV of this ``nid`` goes — the management of the Kaskad before
    is not put back any more. PREV of another nid or none — nothing."""
    _need(NID, nid, "nid")
    lines = _head("commit", root, path) + ["NID='%s'" % nid] + _prev() + [
        '[ "$BY" = "$NID" ] && { rm -rf "$B" || { %s; exit 0; }; }' % _out(False, "E_SETUP_FAILED", "retake"),
        _out(True, "OK", ""),
    ]
    return "\n".join(lines) + "\n"


def tail(iid, root=None, path=None):
    """Ш5, the end (раздел 3.2): the line of the temporary key of the gateway ``… kaskad-setup:<iid>`` goes from
    root's authorized_keys; the other lines stay as they are. The line goes with its own newline only: pasted last
    without one, it leaves the newline of the line before it — the file is as it was before the line (Н-118)."""
    _need(IID, iid, "iid")
    code = ("import os,re,sys\n"
            "p=sys.argv[1]; tag=sys.argv[2]\n"
            "try:\n"
            "    st=os.lstat(p)\n"
            "except OSError:\n"
            "    sys.exit(0)\n"
            "d=open(p,'rb').read().split(b'\\n')\n"
            "lines=[x+b'\\n' for x in d[:-1]]+([d[-1]] if d[-1] else [])\n"
            "keep=[x for x in lines if not re.search(rb' kaskad-setup:'+tag.encode()+rb'\\s*$', x)]\n"
            "if keep!=lines:\n"
            "    t=p+'.kaskad-tmp'\n"
            "    fd=os.open(t,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)\n"
            "    os.write(fd,b''.join(keep)); os.close(fd)\n"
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
    root is still open — only on the node of this ``nid``. PREV of this nid (NODE-RETAKE: a take-over not committed, a
    setup cut off) — the files of the node put back as they were before the setup (the management of the Kaskad before
    included); else by node.json of this nid — the same removal as ``unenroll``. No node.json — nothing of ours:
    nothing touched (a user kaskad of someone else stays), the answer ok."""
    _need(NID, nid, "nid")
    lines = _head("undo", root, path) + ["NID='%s'" % nid] + _prev() + _restore() + [
        '[ "$BY" = "$NID" ] && { restore; %s; exit 0; }' % _out(True, "OK", ""),
        'N="$R/etc/kaskad-node/node.json"',
        '[ -f "$N" ] || { %s; exit 0; }' % _out(True, "OK", ""),
        "python3 -I -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get(\"nid\") == sys.argv[2] "
        "else 1)' \"$N\" \"$NID\" >/dev/null 2>&1 || { %s; exit 0; }" % _out(False, "E_SETUP_FAILED", "other_gateway"),
        # the home or its .ssh a link (kaskad's own): nothing removed through it — userdel -r takes the home (N2)
        '%s || rm -f "$R/home/kaskad/.ssh/authorized_keys"' % _linked(),
        'if [ ! -L "$NR_DIR" ] && [ -d "$NR_CONFD" ] && [ ! -L "$NR_CONFD" ]; then nr_owned "$NR" && rm -f "$NR"; fi',
        'rm -f "$R/etc/sudoers.d/kaskad-node" "$R/usr/local/sbin/kaskad-node"',
        'rm -rf "$R/etc/kaskad-node" "$R/var/lib/kaskad-node"',
        "if id kaskad >/dev/null 2>&1; then pkill -KILL -u kaskad >/dev/null 2>&1; sleep 1; "
        "userdel -r kaskad >/dev/null 2>&1; fi",
        _out(True, "OK", ""),
    ]
    return "\n".join(lines) + "\n"
