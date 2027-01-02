"""3.3.7.17 Ш3, the rollback (handoff/SPEC-R4-mip-2026-11-02.md §6.2, §7 «Ш3»: «дерево 3.3.7.16 со строками n:2 и
cfg.addr — тело без этих строк, cfg.addr после её записи на месте»): the side that runs in a tree of its own — dev-16
(3.3.7.16) and the released 3.3.7.15 (``tests/test_3317_recipe_addr.RollbackTest`` copies this file and
``tests/s16_old_side.py`` into their trees) or this version (the same file, this tree). ``S17_IO`` — the folder of
the exchange (``in.json`` — what to write), ``S17_OUT`` — the name of the answer.

The node of ``s16_old_side`` (WireGuard and AmneziaWG 2.0 whose .conf goes into the subscription), then: the
subscription before; the recipes and the sections ``addr`` written into state.json as 3.3.7.17 writes them;
``model.validate``; the subscription; the writes of that version — ``gw user add`` and, where it is (3.3.7.16), ``PUT
cfg`` of the path of a device and of a group (``ops.cfg_set`` … ``inherit``, the ``ver`` from its dry run); the
subscription again; what the state holds then. Not a test of this tree: no ``test_`` in the name, skipped without
``S17_OUT``."""

import json
import os
import unittest

from kaskad import state
from kaskad.gw import model, ops, registry
from tests.gwcase import GwCase
from tests.s16_old_side import UID, ConfInbound, keep

IO = os.environ.get("S17_IO", "")
OUT = os.environ.get("S17_OUT", "")
DEV = "d-00000001"


def keep17(st):
    out = keep(st)
    out["addresses"] = st["gateway"].get("addresses")
    return out


@unittest.skipUnless(OUT, "only as the side of tests/test_3317_recipe_addr.RollbackTest")
class Side17(GwCase):
    def dummies(self):
        out = {}
        for kind, title, port in (("wg", "WireGuard", 51820), ("awg2", "AmneziaWG 2.0", 41023)):
            ad = ConfInbound(kind=kind, title=title, default_port=port, ifaces=["kgw-" + kind])
            registry.register(ad)
            out[kind] = ad
        return out

    def sub(self):
        from kaskad.panel import userpage
        got = userpage.build_sub({"id": UID}, self.w.runner)
        return got[1] if got else None

    def test_side(self):
        with open(os.path.join(IO, "in.json"), encoding="utf-8") as f:
            doc = json.load(f)
        self.scenario()
        with state.locked():
            st = state.load()
            d = model.find_device(st, DEV)
            d["access"], d["ips"] = ["wg", "awg2"], {"wg": "10.77.1.10", "awg2": "10.77.3.11"}
            state.save(st)
        out = {"sub0": self.sub()}
        with state.locked():
            st = state.load()
            g = st["gateway"]
            g["templates"] = doc["templates"]
            g["ugroups"] = doc["ugroups"]
            if doc.get("addresses") is not None:
                g["addresses"] = doc["addresses"]
            model.find_user(st, UID)["cfg"] = doc["user"]
            model.find_device(st, DEV)["cfg"] = doc["device"]
            state.save(st)
        out["validate"] = model.validate(state.load())
        out["sub1"] = self.sub()
        ops.user_add(self.w.runner, "Новый")
        out["cfg_set"] = hasattr(ops, "cfg_set")
        if out["cfg_set"]:                                             # 3.3.7.16: PUT cfg of that version
            gid = doc["ugroups"]["items"][0]["id"]
            for level, ref in (("device", DEV), ("ugroup", gid)):
                ver = ops.cfg_set(self.w.runner, level, ref, "path", inherit=True, dry=True)["ver"]
                ops.cfg_set(self.w.runner, level, ref, "path", inherit=True, want_ver=ver)
        out["sub2"] = self.sub()
        out["kept"] = keep17(state.load())
        out["validate2"] = model.validate(state.load())
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
