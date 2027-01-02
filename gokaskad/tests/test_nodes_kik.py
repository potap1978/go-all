"""The key of the installation (SPEC-exit-node-install-key К2–К4, К15; §7.4 п. 1): the keys V1 and V2 are built from
the input data of the examples byte for byte, V3–V8 are taken apart with the codes of К15; the mediator's decoder
(lib/kaskad/gw/nodes/agent.py, standalone on the node) agrees with the gateway's on every example."""

import base64
import copy
import hashlib
import json
import os
import struct
import unittest

from kaskad.gw.nodes import agent, kik

VECTORS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "nodes", "vectors.json")


def _vectors():
    with open(VECTORS, encoding="utf-8") as f:
        return dict((v["name"], v) for v in json.load(f)["vectors"])


# ── the input data of the examples (the reference SPEC-…ref.py, the same values) ──

def test_pubkey():
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + hashlib.sha256(b"kaskad-test-vector").digest()
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


CREATED = 1794312000
EXPIRES = CREATED + 1800
IID, TAG = "7f3a9c21d4e85b60", "a1b2c3d4e5f60718293a4b5c6d7e8f90"
IID2, TAG2 = "2b9e4d7a1c6f3058", "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
COMP = [
    {"name": "goinstaller", "version": "1.3.0", "ref": "main", "commit": "1" * 40, "file": "goinstaller.tar.gz",
     "size": 262144, "sha256": _h("test:goinstaller.tar.gz")},
    {"name": "goamnezia", "version": "1.0.14", "ref": "main", "commit": "2" * 40, "file": "goamnezia.tar.gz",
     "size": 3145728, "sha256": _h("test:goamnezia.tar.gz")},
    {"name": "shield-lists", "version": "2026-11-10", "ref": "main", "commit": "3" * 40, "file": "shield-lists.tar.gz",
     "size": 524288, "sha256": _h("test:shield-lists.tar.gz")}]
COMP2 = COMP + [
    {"name": "govless", "version": "1.5.0", "ref": "main", "commit": "4" * 40, "file": "govless.tar.gz",
     "size": 2097152, "sha256": _h("test:govless.tar.gz")},
    {"name": "govless-xui", "version": "v3.11.0", "ref": "v3.11.0", "commit": "5" * 40, "file": "govless-xui.tar.gz",
     "size": 83886080, "sha256": _h("test:govless-xui.tar.gz")},
    {"name": "site-template", "version": "random", "ref": "main", "commit": "6" * 40, "file": "site-template.tar.gz",
     "size": 1048576, "sha256": _h("test:site-template.tar.gz")}]


def manifest(iid, comps):
    return {"contract": 1, "iid": iid, "created": CREATED, "arch": "amd64", "components": comps}


def base_min():
    return {
        "v": 1, "iid": IID, "created": CREATED, "lang": "ru",
        "node": {"addr4": "192.0.2.10", "addr6": None},
        "kaskad": {"pubkey": test_pubkey()},
        "bind": {"tag": TAG, "expires": EXPIRES},
        "pkg": {"manifest_sha256": hashlib.sha256(kik.canon(manifest(IID, COMP))).hexdigest()},
        "shield": {"scan": True, "vk": True, "allow": []},
        "products": [{
            "id": "goamnezia", "ref": "main", "version": "1.0.14", "mode": "lite", "domain": None, "site": None,
            "terms": {"accepted": True, "at": CREATED},
            "profiles": [{"profile": "awg2", "line": "2.0", "port": 443, "preset": "default"}],
            "dns": ["192.0.2.53", "198.51.100.53"],
            "users": [{"name": "k-7f3a9c21-awg2-v4", "profile": "awg2", "family": 4}]}]}


def full():
    return {
        "v": 1, "iid": IID2, "created": CREATED, "lang": "en",
        "node": {"addr4": "192.0.2.10", "addr6": "2001:db8:10::2"},
        "kaskad": {"pubkey": test_pubkey()},
        "bind": {"tag": TAG2, "expires": EXPIRES},
        "pkg": {"manifest_sha256": hashlib.sha256(kik.canon(manifest(IID2, COMP2))).hexdigest()},
        "shield": {"scan": True, "vk": True, "allow": ["198.51.100.7", "2001:db8:1::7"]},
        "products": [
            {"id": "goamnezia", "ref": "main", "version": "1.0.14", "mode": "lite", "domain": None, "site": None,
             "terms": {"accepted": True, "at": CREATED},
             "profiles": [{"profile": "awg2", "line": "2.0", "port": 443, "preset": "default"},
                          {"profile": "awg3", "line": "3.1", "port": 40443, "preset": "quic"}],
             "dns": ["192.0.2.53", "198.51.100.53"],
             "users": [{"name": "k-2b9e4d7a-awg2-v4", "profile": "awg2", "family": 4},
                       {"name": "k-2b9e4d7a-awg2-v6", "profile": "awg2", "family": 6},
                       {"name": "k-2b9e4d7a-awg3-v4", "profile": "awg3", "family": 4},
                       {"name": "k-2b9e4d7a-awg3-v6", "profile": "awg3", "family": 6}]},
            {"id": "govless", "ref": "main", "version": "1.5.0", "mode": "pro", "domain": "vpn.example.com",
             "site": {"template": "random"}, "sni": None, "terms": {"accepted": True, "at": CREATED},
             "transport": "tcp", "fp": "safari", "panel_port": 28443, "sub_port": 28444,
             "users": [{"name": "k-2b9e4d7a-vless-v4", "family": 4}, {"name": "k-2b9e4d7a-vless-v6", "family": 6}]}]}


def resign(text):
    """The key line with a right sum again (for a payload changed on purpose)."""
    head = text.rsplit(".", 1)[0]
    return head + "." + hashlib.sha256(head.encode("ascii")).hexdigest()[:16]


def raw_key(payload_bytes, ver=1):
    head = "KIK%d.%s" % (ver, base64.urlsafe_b64encode(payload_bytes).decode().rstrip("="))
    return resign(head + ".0")


class Vectors(unittest.TestCase):

    def setUp(self):
        self.v = _vectors()

    def test_v1_v2_built_byte_for_byte(self):
        self.assertEqual(kik.make(base_min()), self.v["V1-min-ok"]["key"])
        self.assertEqual(kik.make(full()), self.v["V2-full-ok"]["key"])

    def test_manifests_of_the_examples(self):
        for name, iid, comps in (("V1-min-ok", IID, COMP), ("V2-full-ok", IID2, COMP2)):
            self.assertEqual(self.v[name]["manifest"], manifest(iid, comps))
            obj, err = kik.check(self.v[name]["key"])
            self.assertIsNone(err)
            self.assertEqual(obj["pkg"]["manifest_sha256"],
                             hashlib.sha256(kik.canon(self.v[name]["manifest"])).hexdigest())

    def test_codes_of_k15(self):
        want = {"V3-unknown-field": ("E_KEY_FIELD_UNKNOWN", {"path": "products[0].colour"}),
                "V4-unknown-version": ("E_KEY_VERSION", {"got": 2, "supported": [1]}),
                "V6-bad-checksum": ("E_KEY_CHECKSUM", {})}
        for name, (code, detail) in want.items():
            _obj, err = kik.check(self.v[name]["key"])
            self.assertEqual(err, (code, detail), name)
            self.assertEqual(self.v[name]["result"]["code"], code)
            self.assertEqual(self.v[name]["result"]["detail"], detail)
        # V5, V7, V8: the key is right — the refusal is the node's (port, time, memory)
        for name in ("V5-port-busy", "V7-tag-expired", "V8-mem-low"):
            obj, err = kik.check(self.v[name]["key"])
            self.assertIsNone(err, name)

    def test_mediator_agrees(self):
        for name, v in sorted(self.v.items()):
            obj, err = kik.check(v["key"])
            a_obj, a_rest = agent.decode_key(v["key"].encode("ascii"))
            k_obj, k_err = kik.decode(v["key"])
            if k_err:
                self.assertEqual(a_rest, k_err, name)
            else:
                self.assertEqual(a_obj, k_obj, name)
                self.assertEqual(a_rest, v["key"], name)


class Decode(unittest.TestCase):
    """К4 п. 1–6 — the same answers from the gateway and the mediator."""

    def both(self, text, code):
        _o, err = kik.decode(text)
        self.assertEqual(err[0] if err else None, code, text[:60])
        _o, rest = agent.decode_key(text.encode("ascii") if isinstance(text, str) else text)
        self.assertEqual(rest[0] if isinstance(rest, tuple) else None, code, text[:60])

    def test_shapes(self):
        good = kik.make(base_min())
        self.both("  " + good + "\r\n", None)                          # a paste: the edges are dropped
        self.both(good + "x", "E_KEY_FORMAT")
        self.both("KIK1." + good.split(".", 1)[1].replace(".", ".."), "E_KEY_FORMAT")
        self.both("KIK0" + good[4:], "E_KEY_FORMAT")
        self.both("K" * 3073, "E_KEY_TOO_LONG")
        self.both(good[:-1] + ("0" if good[-1] != "0" else "1"), "E_KEY_CHECKSUM")

    def test_payload_rules(self):
        p = base_min()
        self.both(raw_key(kik.canon(p)), None)
        self.both(raw_key(b'{"v":1,"v":1}'), "E_KEY_FORMAT")                  # a repeat
        self.both(raw_key(b'{"v":1,"x":1.5}'), "E_KEY_FORMAT")                # a fraction
        self.both(raw_key(b'{"v":1,"x":"\x01"}'), "E_KEY_FORMAT")             # not 0x20-0x7E
        self.both(raw_key(b'[1]'), "E_KEY_FORMAT")
        self.both(raw_key(b'{"v":2}'), "E_KEY_FORMAT")                        # v is not N
        self.both(raw_key(b'{"v":true}'), "E_KEY_FORMAT")
        self.both(raw_key(b'{"v":1,"a":[[[[[[1]]]]]]}'), "E_KEY_FORMAT")      # nesting 7
        self.both(raw_key(b'{"v":1,"a":[[[[[1]]]]]}'), None)                  # nesting 6: the format is right


class Validate(unittest.TestCase):
    """К4 п. 7–11: unknown, then missing, then values, then the rules of К3.5 in their order, then the terms."""

    def code(self, p):
        r = kik.validate(p)
        return r[0] if r else None, (r[1] if r else None)

    def test_order(self):
        p = base_min()
        p["x"] = 1
        del p["lang"]
        p["created"] = -1
        self.assertEqual(self.code(p), ("E_KEY_FIELD_UNKNOWN", {"path": "x"}))
        del p["x"]
        self.assertEqual(self.code(p), ("E_KEY_FIELD_MISSING", {"path": "lang"}))
        p["lang"] = "de"
        self.assertEqual(self.code(p), ("E_KEY_FIELD_VALUE", {"path": "created"}))

    def test_values(self):
        for path, value in (("node.addr4", "10.0.0.1"), ("node.addr4", "192.0.2.010"), ("node.addr6", "fe80::1"),
                            ("shield.allow", ["0.0.0.0/0"]), ("kaskad.pubkey", "ssh-rsa AAAA"),
                            ("products[0].users[0].name", "a b"), ("products[0].dns", []),
                            ("bind.tag", "A" * 32), ("iid", "7F3A9C21D4E85B60")):
            p = base_min()
            node, keys = p, path.replace("[0]", ".0").split(".")
            for k in keys[:-1]:
                node = node[int(k)] if k.isdigit() else node[k]
            node[int(keys[-1]) if keys[-1].isdigit() else keys[-1]] = value
            code, detail = self.code(p)
            self.assertEqual(code, "E_KEY_FIELD_VALUE", path)

    def test_vless_api_port_reserved(self):
        for field in ("panel_port", "sub_port"):
            p = full()
            p["products"][1][field] = 62789
            self.assertEqual(self.code(p), ("E_KEY_COMBINATION", {"rule": "port_clash"}))

    def test_rules(self):
        p = base_min()
        p["bind"]["expires"] = p["created"]
        self.assertEqual(self.code(p), ("E_KEY_COMBINATION", {"rule": "bind_window"}))
        p = base_min()
        p["products"][0]["mode"] = "pro"
        self.assertEqual(self.code(p), ("E_KEY_COMBINATION", {"rule": "mode_domain"}))
        p = base_min()
        p["products"][0]["users"][0]["family"] = 6
        p["products"][0]["users"][0]["name"] = "k-7f3a9c21-awg2-v6"
        self.assertEqual(self.code(p), ("E_KEY_COMBINATION", {"rule": "family_addr"}))
        p = full()
        p["products"][1]["panel_port"] = 28444                    # = sub_port
        self.assertEqual(self.code(p), ("E_KEY_COMBINATION", {"rule": "port_clash"}))
        p = base_min()
        p["products"][0]["terms"]["accepted"] = False
        self.assertEqual(self.code(p), ("E_TERMS_REQUIRED", {"product": "goamnezia"}))

    def test_template_id_longer_than_64_is_refused(self):
        p = full()
        p["products"][1]["site"]["template"] = "a" * 64
        self.assertEqual(self.code(p)[0], None)
        p["products"][1]["site"]["template"] = "a" * 65
        self.assertEqual(self.code(p)[0], "E_KEY_FIELD_VALUE")

    def test_make_refuses_a_bad_payload(self):
        p = base_min()
        p["products"][0]["colour"] = "red"
        with self.assertRaises(kik.KeyDefect) as cm:
            kik.make(p)
        self.assertEqual(cm.exception.code, "E_KEY_FIELD_UNKNOWN")
        q = copy.deepcopy(base_min())
        q["created"] = 1.5
        with self.assertRaises(kik.KeyDefect):
            kik.make(q)


if __name__ == "__main__":
    unittest.main()
