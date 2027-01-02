"""3.3.7.16 Ф9, the rollback (the owner's rule 24.10: «старые данные → новая» и откат в каждом выпуске): the side that
runs in a tree of its own — the RELEASED 3.3.7.15 / 3.3.7.13 (``tests/test_3316_sub_rollback.py`` copies this file into
the trees of 5b20118c and bc541e29) or this version (the same file, this tree). ``S16_IO`` — the folder of the exchange
(``in.json`` — the recipes to write), ``S16_OUT`` — the name of the answer.

The fake node of GwCase (WireGuard and AmneziaWG 2.0 as adapters whose .conf goes into the subscription; «Мама»:
«Телефон» with both, «Ноутбук» with WireGuard), then: the subscription before; the recipes written into state.json as
3.3.7.16 writes them (a template, the user's own recipe, a device's template, a group, a row and a section of a later
version); ``model.validate``; the subscription; ``gw user add``; the subscription again; the recipes as the state holds
them after the write. Only what 3.3.7.13 has is used. Not a test of this tree: no ``test_`` in the name, skipped without
``S16_OUT``."""

import json
import os
import unittest

from kaskad import state
from kaskad.gw import model, ops, registry
from kaskad.gw.inbounds.base import DummyInbound
from tests.gwcase import GwCase

IO = os.environ.get("S16_IO", "")
OUT = os.environ.get("S16_OUT", "")
UID = "u-00000001"


class ConfInbound(DummyInbound):
    """A dummy whose .conf has the form of the real one (``[Interface]`` … ``Endpoint``): its line goes into the
    subscription as ``amneziawg://`` in every version since 3.3.7.9."""

    def line(self, st):
        return "2.0" if self.kind == "awg2" else None

    def issue(self, st, sec, device, os=None):
        body = "[Interface]\nPrivateKey = k-%s-%s\n\n[Peer]\nEndpoint = 203.0.113.10:%d\n" % (
            device["id"], self.kind, 41023 if self.kind == "awg2" else 51820)
        rec = {"format": "conf", "title": self.title, "body": body, "filename": "%s.conf" % self.kind, "notes": []}
        return dict(rec, inbound=self.kind, items=[rec])


def keep(st):
    g = st["gateway"]
    return {"templates": g.get("templates"), "ugroups": g.get("ugroups"),
            "user": (model.find_user(st, UID) or {}).get("cfg"),
            "device": (model.find_device(st, "d-00000001") or {}).get("cfg")}


@unittest.skipUnless(OUT, "only as the side of tests/test_3316_sub_rollback.py")
class Side(GwCase):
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
            d = model.find_device(st, "d-00000001")
            d["access"], d["ips"] = ["wg", "awg2"], {"wg": "10.77.1.10", "awg2": "10.77.3.11"}
            state.save(st)
        out = {"sub0": self.sub()}
        with state.locked():
            st = state.load()
            g = st["gateway"]
            g["templates"] = doc["templates"]
            g["ugroups"] = doc["ugroups"]
            model.find_user(st, UID)["cfg"] = doc["user"]
            model.find_device(st, "d-00000001")["cfg"] = doc["device"]
            state.save(st)
        out["validate"] = model.validate(state.load())
        out["sub1"] = self.sub()
        ops.user_add(self.w.runner, "Новый")
        out["sub2"] = self.sub()
        out["kept"] = keep(state.load())
        out["validate2"] = model.validate(state.load())
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
