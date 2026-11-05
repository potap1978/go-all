"""The case of the tests of V6T (k3/handoff/SPEC-V6T-2026-11-02.md, gw/v6net.py): the gateway of ``tests.gwcase`` (the
real core, the fake nft) on a server with IPv6 — machine-id, /proc of IPv6, «Адреса сервера» with an IPv6 out — and
the switch ``gateway.v6`` written the way V5 will write it (with ``mid`` of this server)."""

import json
import os

from kaskad import paths, state
from tests.gw.test_v6cap import MID, ipv6_on, put
from tests.gwcase import GwCase

OUT6 = "2a01:4f8:c0c:1234::2"           # the stable global IPv6 of the server (the source of its default route)
OUT6_TMP = "2a01:4f8:c0c:1234:aaaa:bbbb:cccc:1"   # another one of the same /64, dynamic (SLAAC)


def write_json(rel, doc):
    p = paths.P(rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f)


class V6Case(GwCase):
    """``self.scenario()`` of tests.gwcase: wg (10.77.1.10, .11, .12) and awg2 (10.77.3.10); the VLESS exit (0x301,
    TPROXY 12401) and the leg of AmneziaWG (0x102)."""

    def setUp(self):
        super().setUp()
        from kaskad.gw import v6net
        v6net.forget()
        v6net._SAVED.clear()
        put("/etc/machine-id", MID + "\n")
        ipv6_on()
        self.addresses()

    def addresses(self, src=OUT6, rows=None):
        """The cache of «Адреса сервера»: the default IPv6 route from ``src`` and its addresses (None — no IPv6 out)."""
        if rows is None:
            rows = [{"ip": OUT6, "iface": "eth0", "prefix": 64, "deprecated": False, "dynamic": False,
                     "valid_lft": None, "route_ok6": True},
                    {"ip": OUT6_TMP, "iface": "eth0", "prefix": 64, "deprecated": False, "dynamic": True,
                     "valid_lft": 86000, "route_ok6": True}]
        route6 = {"dev": "eth0", "via": "fe80::1", "src": src} if src else None
        write_json("/var/lib/kaskad/gw/addresses.json", {"v": 1, "at": 0, "addrs": [], "addresses6": rows,
                                                         "route6": route6, "route": {"dev": "eth0", "via": "", "src": ""}})

    def probes(self, recs):
        write_json("/var/lib/kaskad/gw/v6-exits.json", recs)

    def fresh(self, eid, v6=True, age=60):
        import time
        return {eid: {"v6": v6, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - age))}}

    def v6_on(self, st=None, save=True, **kw):
        """``gateway.v6`` switched on (the mid of this server) — ``kw`` over it; saved and read back."""
        from kaskad.gw import v6net
        st = self.scenario(save=False) if st is None else st
        rec = {"on": True, "mid": v6net.mid_here()}
        rec.update(kw)
        st["gateway"]["v6"] = rec
        if not save:
            return st
        state.save(st)
        return state.load()
