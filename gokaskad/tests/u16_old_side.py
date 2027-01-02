"""3.3.7.16 Ф1, the rollback (the owner's rule 24.10: «старые данные → новая» и откат в каждом выпуске): the side that
runs in a tree of its own — the RELEASED 3.3.7.15 / 3.3.7.13 (``tests/test_3316_ugroups_rollback.py`` copies this file
into the trees of 5b20118c and bc541e29) or this version (the same file, this tree). ``U16_IO`` — the folder of the
exchange (``in.json`` — the state to start from), ``U16_OUT`` — the name of the answer.

The state (with ``gateway.ugroups`` of 3.3.7.16) saved into the fake root, then through the writes of that version:
``model.validate``; ``gw user add``; ``gw user del`` of a member of a group; the pause of another member; his route.
Written: the state after all of it and what ``validate`` said before and after. Only what 3.3.7.13 has is used. Not a
test of this tree: no ``test_`` in the name, skipped without ``U16_OUT``.

3.3.7.16 Ф2 (``tests/test_3316_cfg_rollback.py``): also the path of every device as this version reads it before and
after the writes (``route_of``, ``profile_of``, ``ru_via_of``) and ``validate`` of each state of ``more`` (random
states compiled by 3.3.7.16)."""

import json
import os
import unittest

from kaskad import state
from kaskad.gw import model, ops
from tests.helpers import RootCase

IO = os.environ.get("U16_IO", "")
OUT = os.environ.get("U16_OUT", "")


@unittest.skipUnless(OUT, "only as the side of tests/test_3316_ugroups_rollback.py")
class Side(RootCase):
    def test_side(self):
        with open(os.path.join(IO, "in.json"), encoding="utf-8") as f:
            doc = json.load(f)
        state.save(doc["state"])
        out = {"validate_in": model.validate(state.load()), "paths_in": paths(state.load()),
               "validate_more": [model.validate(st) for st in doc.get("more") or []]}
        ops.user_add(None, "Новый")
        ops.user_del(None, doc["del"])
        ops.user_enable(None, doc["pause"], on=False)
        ops.user_route(None, doc["pause"], "block")
        st = state.load()
        out["validate_out"] = model.validate(st)
        out["paths_out"] = paths(st)
        out["state"] = st
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False)


def paths(st):
    """{device id: [via, fail, profile, ru_via]} — the path of each device as the readers of this tree take it."""
    out = {}
    for d in st["gateway"]["devices"]:
        r = model.route_of(st, d)
        out[d["id"]] = [r["via"], r["fail"], model.profile_of(st, d)["profile"], model.ru_via_of(st, d)["via"]]
    return out
