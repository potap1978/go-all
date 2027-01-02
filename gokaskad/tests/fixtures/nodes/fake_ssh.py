"""A fake ``ssh`` / ``ssh-keyscan`` for the offline tests of exit nodes (SPEC-exit-node-install-key §7.4 п. 5, 6).

    python3 fake_ssh.py <world.json> ssh <ssh arguments…>
    python3 fake_ssh.py <world.json> keyscan <ssh-keyscan arguments…>

The world (JSON): {"root": <the node's sandbox>, "python": <sys.executable>, "host": <address>, "blob": <base64 of the
host key>, "password": <root's password> | null, "plan": <file of the failures to inject>, "calls": <file>}.

It checks what a real sshd would: the pinned host key in the given UserKnownHostsFile (else «Host key verification
failed», 255); root — the password asked through SSH_ASKPASS (the helper the gateway gave, run here) or the key of -i
listed in root's authorized_keys with «kaskad-setup:»; kaskad — the key of -i in /home/kaskad/.ssh/authorized_keys of
the sandbox, then the installed mediator with SSH_ORIGINAL_COMMAND (the forced command). Root's «bash -s» runs the
script of stdin with /bin/bash. The plan: {"<action or bash>": {"skip": K, "before": N, "after": M}} — K calls go as
usual, the next N fail before running (255, «Connection reset»), then M calls run and still fail (the answer is
lost). Every call (argv and
the names AND values of the environment) is appended to ``calls`` — the tests look for secrets there."""

import json
import os
import subprocess
import sys


def load(path):
    with open(path) as f:
        return json.load(f)


def save(path, doc):
    with open(path + ".tmp", "w") as f:
        json.dump(doc, f)
    os.rename(path + ".tmp", path)


def die(msg, rc=255):
    sys.stderr.write(msg + "\n")
    sys.exit(rc)


def keyscan(w, args):
    t = args[args.index("-t") + 1] if "-t" in args else "ed25519"
    host = args[-1]
    if t == "ed25519" and host == w["host"]:
        sys.stdout.write("%s ssh-ed25519 %s\n" % (host, w["blob"]))
    return 0


def parse(args):
    opts, i, flags = {}, 0, {}
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a in ("-o",):
            k, _, v = args[i + 1].partition("=")
            opts[k] = v
            i += 2
            continue
        if a in ("-p", "-l", "-i", "-F", "-O"):
            flags[a] = args[i + 1]
            i += 2
            continue
        break
    return opts, flags, args[i] if i < len(args) else None, args[i + 1:]


def pub_of(keyfile):
    with open(keyfile + ".pub") as f:
        return " ".join(f.read().split()[:2])


def listed(path, pub, mark=None):
    try:
        lines = open(path).read().splitlines()
    except OSError:
        return False
    return any(pub in x and (mark is None or mark in x) for x in lines)


def plan_hit(w, what):
    p = w.get("plan")
    if not p or not os.path.exists(p):
        return None
    doc = load(p)
    e = doc.get(what)
    if not e:
        return None
    if e.get("skip", 0) > 0:
        e["skip"] -= 1
        save(p, doc)
        return None
    if e.get("before", 0) > 0:
        e["before"] -= 1
        save(p, doc)
        return "before"
    if e.get("after", 0) > 0:
        e["after"] -= 1
        save(p, doc)
        return "after"
    return None


def ssh(w, args):
    opts, flags, host, words = parse(args)
    with open(w["calls"], "a") as f:
        f.write(json.dumps({"argv": args, "env": dict(os.environ)}) + "\n")
    if "-O" in flags:
        return 0
    R = w["root"]
    kh = opts.get("UserKnownHostsFile", "")
    try:
        pinned = open(kh).read()
    except OSError:
        pinned = ""
    if host != w["host"] or ("ssh-ed25519 " + w["blob"]) not in pinned or opts.get("StrictHostKeyChecking") != "yes":
        die("Host key verification failed.")
    user = flags.get("-l")
    if user == "root":
        if "-i" in flags:
            if not listed(R + "/root/.ssh/authorized_keys", pub_of(flags["-i"]), "kaskad-setup:"):
                die("root@%s: Permission denied (publickey)." % host)
        else:
            ask = os.environ.get("SSH_ASKPASS")
            if not ask or os.environ.get("SSH_ASKPASS_REQUIRE") != "force":
                die("root@%s: Permission denied (password)." % host)
            # ssh runs the helper itself: it must be executable, and /run is noexec on Ubuntu (stand Н-34); /tmp is not
            # checked — a clone of the repository may lie there (the scratch copies of a mutation check, CI)
            if not os.access(ask, os.X_OK) or "/run/" in ask:
                die("root@%s: Permission denied (password)." % host)
            p = subprocess.run([w["python"], ask], stdout=subprocess.PIPE, env=dict(os.environ))
            if p.returncode != 0 or p.stdout.decode().rstrip("\n") != w["password"]:
                die("root@%s: Permission denied (password)." % host)
        what = "bash" if words == ["bash", "-s"] else "root"
    elif user == "kaskad":
        if "-i" not in flags or not listed(R + "/home/kaskad/.ssh/authorized_keys", pub_of(flags["-i"])):
            die("kaskad@%s: Permission denied (publickey)." % host)
        what = words[0] if words else ""
    else:
        die("Permission denied")
    hit = plan_hit(w, what)
    if hit == "before":
        die("Connection reset by peer")
    data = sys.stdin.buffer.read()
    if user == "root":
        if words != ["bash", "-s"]:
            die("unexpected root command", 1)
        p = subprocess.run(["/bin/bash", "-s"], input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env={"PATH": w["path"], "LANG": "C"})
    else:
        env = {"PATH": w["path"], "SSH_ORIGINAL_COMMAND": " ".join(words), "SUDO_USER": "kaskad", "LANG": "C"}
        p = subprocess.run([w["python"], "-I", R + "/usr/local/sbin/kaskad-node", "--ssh"], input=data,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if hit == "after":
        die("Connection reset by peer")
    sys.stdout.buffer.write(p.stdout)
    sys.stderr.buffer.write(p.stderr[-2000:])
    return p.returncode


def main():
    w = load(sys.argv[1])
    kind, args = sys.argv[2], sys.argv[3:]
    return keyscan(w, args) if kind == "keyscan" else ssh(w, args)


if __name__ == "__main__":
    sys.exit(main())
