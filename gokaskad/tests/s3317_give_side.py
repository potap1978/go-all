"""3.3.7.17 Ш1, the rollback (the owner's rule 24.10; SPEC-R4 §6.2): the side that runs in a tree of its own — the
released 3.3.7.15 (5b20118c), the candidate 3.3.7.16 (dev-16 75229ee3) or this version (``tests/test_3317_give_rollback.py``
copies this file into the trees). ``S17_IO`` — the folder of the exchange, ``S17_OUT`` — the name of the answer.

The fake node of tests/test_mip_s34.Node (A — the address of the route, B — the second one of eth0; wg and awg2 as
dummies whose .conf names ``Endpoint = <gateway.host>:<port>``) with the IPv6 2001:db8:10::5 on eth0, applied:

* ``null`` — none of the new keys: the subscription;
* every key of 3.3.7.17 Ш1 written into state.json the way this version writes them (``give`` with ``mode``, ``v6``,
  IPv4 and IPv6 elements, ``nums``, ``cfg.addr`` of the users and the devices): ``model.validate``, ``gw apply``,
  ``gw addresses --json`` (the page), the subscription; then the writers of that version — ``gw addresses give6 off``
  and ``gw addresses in --all`` — and the keys left in state.json after them.

Only what 3.3.7.15 has is used. Not a test of this tree: no ``test_`` in the name, skipped without ``S17_OUT``."""

import ipaddress
import json
import os
import unittest
from unittest import mock

from kaskad import cli, state
from kaskad.gw import exits, model, registry
from kaskad.gw.inbounds import tunnel
from kaskad.gw.inbounds.base import DummyInbound
from tests.fakes_nft import F443
from tests.gwcase import GwCase
from tests.test_mip_s34 import A_IP, B_IP, leg_conf, two_addresses

IO = os.environ.get("S17_IO", "")
OUT = os.environ.get("S17_OUT", "")
X6 = "2001:db8:10::5"
IP6 = ("2: eth0    inet6 2001:db8:10::5/64 scope global \\       valid_lft forever preferred_lft forever\n")
ROUTE6 = "2606:4700:4700::1111 from :: via fe80::1 dev eth0 proto ra src 2001:db8:10::5 metric 1024 pref medium\n"
GIVE = {"mode": "mix", "v6": "on", "items": [{"ip": A_IP, "n": 1}, {"ip": B_IP, "n": 2}, {"ip": X6, "n": 3}],
        "rotate": {"every_d": 1, "since": 0, "base": 0}}            # Ш10: an old tree does not read it (§4.3 «Откат»)
NUMS = {"next": 4, "items": [{"ip": A_IP, "n": 1}, {"ip": B_IP, "n": 2}, {"ip": X6, "n": 3}]}


class EpDummy(DummyInbound):
    def issue(self, st, sec, device, os=None):
        port = (model.inbound(st, self.kind) or {}).get("port") or self._port or 51820
        body = "[Interface]\nPrivateKey = k-%s\n\n[Peer]\nPublicKey = SERVER-%s\nEndpoint = %s\n" % (
            device["id"], self.kind, tunnel.hostport(tunnel.host(st), port))
        rec = {"format": "conf", "title": self.title, "body": body, "filename": "%s.conf" % self.kind, "notes": []}
        return dict(rec, inbound=self.kind, items=[rec])


class Side(GwCase):
    def dummies(self):
        out = {}
        for kind, port in (("wg", 51820), ("awg2", 41023)):
            out[kind] = EpDummy(kind=kind, default_port=port, ifaces=["kgw-%s" % kind])
            registry.register(out[kind])
        return out

    def run_cli(self, *argv):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                rc = cli.main(list(argv))
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue()

    def sub(self):
        from kaskad.panel import userpage
        got = userpage.build_sub({"id": "u-00000001"}, self.w.runner)
        return got[1] if got else None

    def with_ipv6(self):
        ip = self.w.ip

        def answer(argv, input):
            if list(argv[1:]) == ["-o", "addr", "show"]:
                rc, out, err = ip(argv, input)
                return rc, out + IP6, err
            if list(argv[1:4]) == ["-6", "route", "get"]:
                return 0, ROUTE6, ""
            return ip(argv, input)
        self.w.runner._handlers.insert(0, (["ip"], answer))

    def public6(self):
        from kaskad.gw import addresses
        if not hasattr(addresses, "is_public6"):
            return
        doc = ipaddress.IPv6Network("2001:db8::/32")
        p = mock.patch.object(addresses, "is_public6",
                              lambda ip: addresses._v6(ip) is not None and (addresses._v6(ip).is_global or
                                                                            addresses._v6(ip) in doc))
        p.start()
        self.addCleanup(p.stop)

    def kept(self):
        g = state.load()["gateway"]
        a = g.get("addresses") or {}
        return {"give": a.get("give"), "nums": a.get("nums"),
                "cfg": [(o.get("id"), o.get("cfg")) for o in (g.get("users") or []) + (g.get("devices") or [])]}

    def test_side(self):
        if not OUT:
            raise unittest.SkipTest("the side of tests/test_3317_give_rollback.py")
        self.public6()
        two_addresses(self)
        self.scenario(forwards=[F443])
        self.w.leg(2)
        aid = [e for e in exits.pool(self.w.runner) if e.get("kind") == "awg"][0]
        leg_conf(aid["iface"])
        self.with_ipv6()
        doc = {"host": self.run_cli("gw", "host", A_IP)[0], "apply0": self.run_cli("gw", "apply")[0]}
        from kaskad.gw import addresses
        addresses.collect(self.w.runner, net=False)
        doc["null"] = self.sub()
        with state.locked():
            st = state.load()
            a = st["gateway"].setdefault("addresses", {})
            a["in"] = {"*": [A_IP, B_IP]}
            a["give"] = json.loads(json.dumps(GIVE))
            a["nums"] = json.loads(json.dumps(NUMS))
            for u in st["gateway"].get("users") or []:
                u["cfg"] = dict(u.get("cfg") or {}, addr={"pin": "n:2"})
            for d in st["gateway"].get("devices") or []:
                d["cfg"] = dict(d.get("cfg") or {}, addr={"v6": "off"})
            state.save(st)
        try:
            model.validate(state.load())
            doc["validate"] = ""
        except Exception as e:                          # noqa: BLE001 — said, not raised: the answer is the test
            doc["validate"] = "%s: %s" % (type(e).__name__, e)
        doc["apply1"] = self.run_cli("gw", "apply")[0]
        rc, out = self.run_cli("gw", "addresses", "--json")
        doc["page_rc"] = rc
        doc["page_ok"] = bool(rc == 0 and json.loads(out).get("addresses"))
        doc["sub1"] = self.sub()
        doc["kept0"] = self.kept()
        doc["give6_off"] = self.run_cli("gw", "addresses", "give6", "off", "--yes")[0]
        doc["kept1"] = self.kept()
        doc["in_all"] = self.run_cli("gw", "addresses", "in", "--all")[0]
        doc["kept2"] = self.kept()
        with open(os.path.join(IO, OUT + ".json"), "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, sort_keys=True, indent=1)


if __name__ == "__main__":
    unittest.main()
