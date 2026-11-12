"""Exit nodes (SPEC-exit-node-install-key-2026-11-10): the gateway installs goAmnezia Pro / goVLESS on a person's
foreign server by an install key over SSH and takes its exits into the pool.

    kik      the install key (К2–К4): encode, decode, the checks of п. 1–11
    agent    the mediator ``kaskad-node`` that goes to the node (К13.2)
    scripts  the root scripts of Ш1, Ш4, Ш5 (probe, check, setup, tail, undo)
    sshc     the system ``ssh``: the pinned host key, one connection per session, the password through SSH_ASKPASS
    pkg      Ш2: the package (К5) built with the gateway's GitHub key
    result   the result К9.2 as foreign input: the schema, the size, the binding by the tag, cleaning for a screen
    store    /etc/kaskad/nodes: the nodes, their keys, the tasks
    flow     the steps Ш1–Ш11, the service ``kaskad-exit-node@<iid>``, list/show/retry/del"""
