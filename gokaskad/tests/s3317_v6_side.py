"""V6T, test 13 (k3/handoff/SPEC-V6T-2026-11-02.md §10.2, §11): the side that runs in a tree of its own — the released
3.3.7.15 (5b20118c), the candidate 3.3.7.16 (dev-16 75229ee3) or this version (``tests/gw/test_v6_rollback.py`` copies
this file into the trees). ``S17V6_IO`` — the folder of the exchange, ``S17V6_OUT`` — the name of the answer.

The fake gateway of ``tests.gwcase`` (wg and awg2 as dummies), applied (``gw apply``); then every field V6T writes —
``gateway.v6`` with ``on``, ``prefix``, ``off``, ``sticky``, ``mid`` (of another server: this version reads it as
«restored», IPv6 off), ``dns6``, ``at``, and the files ``v6-exits.json``, ``leases6.json`` — and again: ``validate``,
``gw apply``, ``gw_fwd6`` of the table, ``hooks.leases_for`` with a lease of IPv4 and one of IPv6 of the same device.

Only what 3.3.7.15 has is used. Not a test of this tree: no ``test_`` in the name, skipped without ``S17V6_OUT``."""

import contextlib
import io
import ipaddress
import json
import os
import unittest

from kaskad import cli, paths, state
from kaskad.gw import addr, hooks, model
from tests.gwcase import GwCase

IO = os.environ.get("S17V6_IO", "")
OUT = os.environ.get("S17V6_OUT", "")
REC = {"on": True, "prefix": "fd12:3456:789a::/48", "off": ["ocserv"], "sticky": ["openvpn"],
       "mid": "0123456789abcdef", "dns6": True, "at": "2026-11-16T10:00:00Z"}
IP6 = "fd12:3456:789a:800::1:5"


def _put(rel, doc):
    p = paths.P(rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f)


class Side(GwCase):
    def run_cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                return cli.main(list(argv))
            except SystemExit as e:
                return e.code

    def fwd6(self):
        t = self.w.nft.table("kaskad6", "ip6") or {}
        ch = (t.get("chains") or {}).get("gw_fwd6") or {}
        return [r.get("text") for r in ch.get("rules") or []]

    def test_side(self):
        if not OUT:
            raise unittest.SkipTest("the side of tests/gw/test_v6_rollback.py")
        self.scenario()
        doc = {"apply0": self.run_cli("gw", "apply"), "fwd0": self.fwd6()}
        with state.locked():
            st = state.load()
            st["gateway"]["v6"] = json.loads(json.dumps(REC))
            state.save(st)
        _put("/var/lib/kaskad/gw/v6-exits.json", {self.vid: {"v6": True, "at": "2026-11-16T10:00:00Z"}})
        try:
            probs = model.validate(state.load())
            doc["validate"] = "; ".join(str(p) for p in probs or [])
        except Exception as e:                          # noqa: BLE001 — said, not raised: the answer is the test
            doc["validate"] = "%s: %s" % (type(e).__name__, e)
        doc["apply1"] = self.run_cli("gw", "apply")
        doc["fwd1"] = self.fwd6()
        doc["kept"] = state.load()["gateway"].get("v6")
        st = state.load()
        st["gateway"]["inbounds"]["ikev2"] = {"enabled": True}
        d = model.devices(st)[0]
        d["access"] = list(d.get("access") or []) + ["ikev2"]
        ip4 = str(ipaddress.IPv4Network(addr.subnet("ikev2", st)).network_address + 5)
        _put("/run/kaskad/gw/leases.json", {"ikev2": {ip4: {"device": d["id"], "at": "2026-11-16T10:00:00Z"}}})
        _put("/run/kaskad/gw/leases6.json", {"ikev2": {IP6: {"device": d["id"], "at": "2026-11-16T10:00:00Z"}}})
        doc["leases"] = [[ip, (dev or {}).get("id")] for ip, dev in hooks.leases_for(st)]
        doc["lease4"] = [ip4, d["id"]]
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, sort_keys=True, indent=1)


if __name__ == "__main__":
    unittest.main()
