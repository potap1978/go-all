"""The session process of the window «Добавить ноду выхода» in the tests (NODE-W1): the world of tests/nodes_world.py
(its fake ssh, node and GitHub) as the test process has it, the service of the node — a line in a file instead of
systemctl; then ``web.session_main`` — a process of its own, as the unit kaskad-exit-node-add runs it.

    web_child.py <config.json>     {"path": [sys.path of the test], "world": base of NodeWorld, "service": file,
                                    "idle": seconds or null}
Nothing secret on the command line or in the environment (the tests check both)."""

import json
import sys

with open(sys.argv[1]) as f:
    CFG = json.load(f)
sys.path[:0] = CFG["path"]

from unittest import mock  # noqa: E402

from kaskad.gw.nodes import flow, web  # noqa: E402
from tests import nodes_world as nw  # noqa: E402


def service_start(runner, iid):
    with open(CFG["service"], "a") as f:
        f.write(json.dumps({"iid": iid}) + "\n")


def main():
    w = nw.NodeWorld.attach(CFG["world"])
    patches = w.patches() + [mock.patch.object(flow, "service_start", service_start),
                             mock.patch.object(flow, "own_allow", lambda: ["198.51.100.7"])]
    if CFG.get("idle"):
        patches.append(mock.patch.object(web, "IDLE", CFG["idle"]))
    if CFG.get("slow_check"):                    # a step that takes a while: «Отмена» must stop it (Ctrl-C of the CLI)
        real = flow._check

        def slow(*a, **kw):
            import time
            time.sleep(CFG["slow_check"])
            return real(*a, **kw)
        patches.append(mock.patch.object(flow, "_check", slow))
    for p in patches:
        p.start()
    return web.session_main(runner=object())


if __name__ == "__main__":
    sys.exit(main())
