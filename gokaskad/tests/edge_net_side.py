"""3.3.7.17 Ш8, test 1 (SPEC-IP2 §4.1, Р-36): what THIS tree renders as the main script of the gateway and its boot file
for three nodes — one IPv4; one IPv4 + one IPv6 given (``give6``); two IPv4 — ``nft.render_update(st, None)`` (the
script of an apply: ``update_lines``) and ``nft.render_full(st)`` (kaskad.nft: ``_table_lines``, ``_table6_text``).
``tests/test_3317_edge_net.py`` runs it in this tree and in the tree of 1b0a4f6d (``git archive``) and compares: the
accounting by address is a transaction of its own — the main script never knows it.

Not a test of this tree (no ``test_`` in the name): ``python3 tests/edge_net_side.py OUT.json`` with ``PYTHONPATH`` of
the tree. Only what 1b0a4f6d has is used."""

import ipaddress
import json
import os
import sys
import tempfile
from unittest import mock

DOC4 = ipaddress.IPv4Network("192.0.2.0/24")
DOC6 = ipaddress.IPv6Network("2001:db8::/32")
HA, HB, X6 = "192.0.2.10", "192.0.2.20", "2001:db8:10::5"
CASES = {"one4": ((HA,), (), False), "one4_one6_give6": ((HA,), (X6,), True), "two4": ((HA, HB), (), False)}


def cache(v4, v6):
    r = {"dev": "eth0", "via": "192.0.2.1", "src": v4[0]}
    return {"at": 1, "route": r, "addrs": [{"ip": ip, "prefix": 24, "iface": "eth0", "v": 4} for ip in v4],
            "nat": [], "ways": dict((ip, dict(r)) for ip in v4),
            "addresses6": [{"ip": ip, "iface": "eth0", "prefix": 64, "route_ok6": True, "echo6": ip} for ip in v6]}


def render(v4, v6, give6):
    os.environ["KASKAD_ROOT"] = tempfile.mkdtemp(prefix="k3-edge-side-")
    from kaskad import nft, state
    from kaskad.gw import addresses, registry
    from tests.fakes_gw import register_dummies, scenario_state
    registry.reset()
    register_dummies(("wg", {"ifaces": ["kgw-wg"]}), ("awg2", {"default_port": 41023, "ifaces": ["kgw-awg2"]}))
    st, _, _ = scenario_state()
    st["gateway"]["host"] = v4[0]
    if give6:
        st["gateway"]["addresses"] = {"give": {"items": [{"ip": v6[0]}]}}
    state.save(st)
    addresses.save_cache(cache(v4, v6))
    st = state.load()
    return {"update": nft.render_update(st, None), "full": nft.render_full(st)}


def main(out):
    from kaskad.gw import addresses
    real4, real6 = addresses.is_public4, addresses.is_public6

    def pub4(ip):
        a = addresses._v4(ip)
        return a is not None and (a in DOC4 or real4(ip))

    def pub6(ip):
        a = addresses._v6(ip)
        return a is not None and (a.is_global or a in DOC6)
    res = {}
    with mock.patch.object(addresses, "is_public4", pub4), mock.patch.object(addresses, "is_public6", pub6):
        for name, (v4, v6, give6) in sorted(CASES.items()):
            res[name] = render(v4, v6, give6)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1])
