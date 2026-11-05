"""3.3.7.17 Ш3 — the recipe with addresses and the section ``addr`` of the levels (handoff/SPEC-R4-mip-2026-11-02.md
§3.7, §4.1, §5.1–5.2, §6.2, §7 «Ш3»; handoff/briefs/CONTRACT-3317-give.md §2, §5, §8, §11):

* ``subrecipe.validate`` — five addresses of a row (``main``, ``host``, ``all``, ``v6``, ``n:<N>`` by ``fullmatch``,
  the number in the register of the server where it is written — a template too); a protocol again on another
  address — yes, the same pair — ``dup``; ``subrecipe.read`` — the soft read: ``pairs``, a token of a later version —
  ``next_version``, a repeated pair — ``duplicate``; a recipe of 3.3.7.16 reads and writes as before;
* ``cfg.put(…, "addr")`` of a device, a user, a group: ``value`` merged by the fields, null takes a field off,
  ``inherit`` both, ``tpl`` — 400, an empty section not kept; the pin checked by ``give.check_pin`` (lane А);
* ``cfg.effective`` / ``show`` — ``pin`` and ``v6`` each with its origin (own / group / server), ``pin_off`` of a pin
  that does not act, ``now`` of a device by ``give.endpoint``; ``ver``; ``addr_diff`` = ``give.changes``;
* ``changes.sub`` sees a row moving to another address; a template has no section ``addr``.

The giving is the real one of lane А (``kaskad.gw.give``); the documentation addresses (192.0.2.0/24, 2001:db8::/32)
count as public by the stand-in of ``tests.test_3317_give`` (``doc_public``) for the whole module; where a test
needs a pool or an answer of ``give`` of its own, it patches it with what the contract says ``give`` gives. On the
code of 3.3.7.16 every ★ here is red (no address but ``main``, no section ``addr``)."""

import copy
import unittest
from unittest import mock

from kaskad import state
from kaskad.errors import KaskadError
from kaskad.gw import cfg, give, issued, model, ops, policy_ops, subrecipe, templates, ugroups
from tests.helpers import RootCase
from tests.test_3317_give import doc_public

A, B, V6 = "192.0.2.10", "192.0.2.20", "2001:db8:10::5"


class _Module:
    """``doc_public`` takes a case: its cleanup here is the one of the module."""
    addCleanup = staticmethod(unittest.addModuleCleanup)


def setUpModule():
    doc_public(_Module)


def el(n, ip, host=False):
    """An element of the pool by CONTRACT-3317-give §3."""
    return {"n": n, "fam": 6 if ":" in ip else 4, "ip": ip, "name": None, "id": ip, "host": host, "acts": True,
            "why": None}


def pool_ab6(st, m):
    """The pool of a machine giving A (the client address, 1), B (2) and the IPv6 (3)."""
    return {"host": el(1, A, True), "v4": [el(1, A, True), el(2, B)], "v6": [el(3, V6)], "warn": []}


def pool_a(st, m):
    return {"host": el(1, A, True), "v4": [el(1, A, True)], "v6": [], "warn": []}


def rec(*rows, **kw):
    """A recipe of rows «kind» or «kind@addr»."""
    out = {"v": 1, "rows": [{"kind": r.partition("@")[0], "addr": r.partition("@")[2] or "main"} for r in rows]}
    out.update(kw)
    return out


def node():
    """«Мама» (the group «Семья») with «Телефон», «Папа» with «Ноутбук»; the host A; the register: A 1, B 2, the IPv6 3,
    a gone address 100 (a number stays in the register for ever, SPEC-R4 §3.3); B and the IPv6 given."""
    st = state.empty()
    st["gateway"]["host"] = A
    a, b = (model.add_user(st, n)["id"] for n in ("Мама", "Папа"))
    da = model.add_device(st, a, "Телефон", access=("wg",))["id"]
    db = model.add_device(st, b, "Ноутбук", access=("wg",))["id"]
    g, _ = ugroups.add(st, "Семья", [a])
    st["gateway"]["addresses"] = {
        "give": {"items": [{"ip": A, "n": 1}, {"ip": B, "n": 2}, {"ip": V6, "n": 3}]},
        "nums": {"next": 101, "items": [{"ip": A, "n": 1}, {"ip": B, "n": 2}, {"ip": V6, "n": 3},
                                        {"ip": "192.0.2.99", "n": 100}]}}
    return st, a, b, da, db, g["id"]


def refused(test, fn, field, reason=None):
    with test.assertRaises(policy_ops.Refused) as cm:
        fn()
    e = cm.exception
    test.assertEqual((e.status, e.key, (e.data or {}).get("field")), (400, "field", field), str(e))
    if reason is not None:
        test.assertEqual(e.data.get("reason"), reason, str(e))
    return e


class ValidateTest(unittest.TestCase):
    """★ The write is strict (§4.1): the five addresses, the number in the register, the pair once."""

    def setUp(self):
        self.st = node()[0]

    def ok(self, recipe, level="user", st=None):
        return subrecipe.validate(recipe, level, self.st if st is None else st)

    def bad(self, recipe, reason="addr", level="user", st=None):
        return refused(self, lambda: self.ok(recipe, level, st), "sub.rows", reason)

    def test_one_protocol_on_two_addresses(self):
        self.assertEqual(self.ok(rec("vless", "vless@n:2"))["rows"],
                         [{"kind": "vless", "addr": "main"}, {"kind": "vless", "addr": "n:2"}])

    def test_every_address_of_the_five(self):
        got = self.ok(rec("vless@host", "vless@all", "vless@v6", "vless@n:3", "hy2@main", "awg3"))
        self.assertEqual([r["addr"] for r in got["rows"]], ["host", "all", "v6", "n:3", "main", "main"])

    def test_a_repeated_pair_is_refused(self):
        e = self.bad(rec("vless@n:2", "hy2", "vless@n:2"), reason="dup")
        self.assertEqual(e.data["row"], 3)
        self.assertIn("VLESS (адрес 2) уже есть в рецепте", str(e))
        e = self.bad(rec("vless", "vless@main"), reason="dup")              # «main» given and not given — one pair
        self.assertEqual(str(e), "Строка 2 рецепта: протокол VLESS уже есть в рецепте.")   # the words of 3.3.7.16

    def test_bad_tokens(self):
        for addr in ("n:0", "n:9x", "a2", "n:2\n", "n:10000", "n:02", "N:2", "n:-1", "n: 2", " main", "MAIN", "",
                     "n:", "n:2 ", 2, None, True, ["n:2"], {"n": 2}):
            with self.subTest(addr=addr):
                e = self.bad({"v": 1, "rows": [{"kind": "vless", "addr": addr}]})
                self.assertEqual(e.data["row"], 1)
                self.assertNotIn("\n", str(e))                               # foreign input said back without it

    def test_the_number_must_be_in_the_register(self):
        self.bad(rec("vless@n:9"))
        self.assertIn("адрес «n:9» — такого нет", str(self.bad(rec("vless@n:9"))))
        self.assertEqual(self.ok(rec("vless@n:100"))["rows"][0]["addr"], "n:100")    # gone, yet in the register
        self.bad(rec("vless@n:2"), st=state.empty())                               # another server: no number 2
        refused(self, lambda: subrecipe.validate(rec("vless@n:2"), "user"), "sub.rows", "addr")   # no state: none

    def test_the_register_of_3_3_7_15_without_nums(self):
        """§3.3: no ``nums`` — the numbers of ``give.items[].n`` (CONTRACT §2, ``give.nums``)."""
        st = state.empty()
        st["gateway"]["addresses"] = {"give": {"items": [{"ip": V6, "n": 1}]}}
        self.assertEqual(self.ok(rec("vless@n:1"), st=st)["rows"][0]["addr"], "n:1")
        self.bad(rec("vless@n:2"), st=st)

    def test_the_numbers_come_from_the_contract(self):
        with mock.patch.object(give, "nums", return_value={"next": 8, "items": [{"ip": B, "n": 7}]}) as nums:
            self.assertEqual(self.ok(rec("vless@n:7"))["rows"][0]["addr"], "n:7")
            self.bad(rec("vless@n:2"))
        self.assertEqual(nums.call_args[0][0], self.st)
        with mock.patch.object(give, "nums", side_effect=AssertionError("asked")):
            self.ok(rec("vless", "hy2@host", "wg@all"))                     # no «n:» — the register is not asked

    def test_twelve_rows_as_before(self):
        rows = ["%s@%s" % (k, a) for k in ("vless", "hy2", "wg") for a in ("main", "host", "all", "v6")]
        self.assertEqual(len(self.ok(rec(*rows))["rows"]), 12)
        self.assertEqual(self.bad(rec(*(rows + ["awg3"])), reason="max").data["field"], "sub.rows")

    def test_a_template_is_checked_by_this_server(self):
        doc = {"name": "Два адреса", "sections": {"sub": rec("vless@n:2", "vless")}}
        clean = templates.validate_write(self.st, doc)
        self.assertEqual(clean["sections"]["sub"]["rows"][0]["addr"], "n:2")
        refused(self, lambda: templates.validate_write(state.empty(), copy.deepcopy(doc)), "sub.rows", "addr")

    def test_english(self):
        from kaskad.i18n import tr
        self.assertEqual(tr("gw_sub.err.addr", "en", n=2, addr="n:9"),
                         "Recipe row 2: the address “n:9” does not exist — pick one from the list.")
        self.assertEqual(subrecipe.addr_label("n:2", "en"), "address 2")
        self.assertEqual([subrecipe.addr_label(t, "en") for t in subrecipe.ADDRS],
                         ["as the user’s hand-out", "client address", "all addresses", "IPv6"])

    def test_a_recipe_of_3_3_7_16_is_written_as_before(self):
        old = {"v": 1, "title": "Семья", "rows": [{"kind": "hy2", "addr": "main"}, {"kind": "vless"}]}
        self.assertEqual(self.ok(old), {"v": 1, "title": "Семья", "rows": [{"kind": "hy2", "addr": "main"},
                                                                          {"kind": "vless", "addr": "main"}]})


class ReadTest(unittest.TestCase):
    """★ The read is soft (§4.1): what acts — in ``pairs``; ``rows`` — the protocols once, for the readers of 3.3.7.16."""

    def test_pairs_and_rows(self):
        got = subrecipe.read(rec("vless@n:2", "hy2", "vless", "vless@n:2", "wg@v6", "hy2@all"))
        self.assertEqual([(p["n"], p["kind"], p["addr"]) for p in got["pairs"]],
                         [(1, "vless", "n:2"), (2, "hy2", "main"), (3, "vless", "main"), (5, "wg", "v6"),
                          (6, "hy2", "all")])
        self.assertEqual(got["rows"], ["vless", "hy2", "wg"])
        self.assertEqual(got["skipped"], [{"n": 4, "kind": "vless", "why": "duplicate"}])
        self.assertTrue(got["ordered"])

    def test_a_token_of_a_later_version(self):
        got = subrecipe.read({"rows": [{"kind": "vless", "addr": "name:a.example.com"}, {"kind": "hy2", "addr": "n:2\n"},
                                       {"kind": "wg", "addr": 7}, {"kind": "awg3", "addr": "n:0"}]})
        self.assertEqual((got["pairs"], got["rows"], got["ordered"]), ([], [], False))
        self.assertEqual([s["why"] for s in got["skipped"]], ["next_version"] * 4)

    def test_a_number_not_in_the_register_acts_when_read(self):
        """§4.4: «n:9» of a copy from another server — the row stays; the body puts it on the address by the giving."""
        self.assertEqual(subrecipe.read(rec("vless@n:9"))["pairs"], [{"n": 1, "kind": "vless", "addr": "n:9"}])

    def test_the_limit_counts_rows_not_protocols(self):
        rows = ["%s@%s" % (k, a) for k in ("vless", "hy2", "wg", "awg3") for a in ("main", "host", "all", "v6")]
        got = subrecipe.read(rec(*rows))
        self.assertEqual(len(got["pairs"]), subrecipe.MAX_ROWS)
        self.assertEqual([s["why"] for s in got["skipped"]], ["limit"] * 4)

    def test_a_recipe_of_3_3_7_16_reads_as_before(self):
        old = {"v": 1, "title": "Семья", "rows": [{"kind": "hy2", "addr": "main"}, {"kind": "vless"},
                                                {"kind": "hy2"}]}
        got = subrecipe.read(old)
        self.assertEqual((got["title"], got["rows"], got["ordered"]), ("Семья", ["hy2", "vless"], True))
        self.assertEqual(got["skipped"], [{"n": 3, "kind": "hy2", "why": "duplicate"}])

    def test_never_raises(self):
        for bad in ({"rows": [None, 1, "x", [], {"kind": None, "addr": {}}, {"addr": "n:2"}]}, {"rows": "x"},
                    {"rows": [{"kind": "vless", "addr": "n:" + "9" * 5000}]}):
            with self.subTest(bad=str(bad)[:40]):
                self.assertEqual(subrecipe.read(bad)["pairs"], [])


class SubDiffTest(unittest.TestCase):
    def test_a_row_moving_to_another_address_changes_the_subscription(self):
        """★ ``changes.sub`` by the pairs: [vless@main] -> [vless@n:2] is a change (3.3.7.16 compared protocols)."""
        st, a, _b, da, _db, _g = node()
        cfg.put(st, "user", a, "sub", value={"own": rec("vless")})
        new = copy.deepcopy(st)
        cfg.put(new, "user", a, "sub", value={"own": rec("vless@n:2")})
        self.assertEqual([x["device"]["id"] for x in cfg.sub_diff(st, new)], [da])
        same = copy.deepcopy(new)
        self.assertEqual(cfg.sub_diff(new, same), [])


class PutTest(unittest.TestCase):
    """★ ``cfg.put(…, "addr")`` (§3.7): the fields merged, null and ``inherit``, the checks by the contract."""

    def setUp(self):
        self.st, self.a, self.b, self.da, self.db, self.g = node()
        p = mock.patch.object(give, "pool", pool_ab6)
        p.start()
        self.addCleanup(p.stop)

    def put(self, level, ref, value=None, **kw):
        return cfg.put(self.st, level, ref, "addr", value=value, **kw)

    def stored(self, level, ref):
        obj = cfg._obj_of(self.st, level, ref)
        return (obj.get("cfg") or {}).get("addr")

    def test_own_at_a_device_a_user_a_group(self):
        self.put("device", self.da, {"pin": "n:2"})
        self.put("user", self.a, {"v6": "off"})
        self.put("ugroup", self.g, {"pin": "host", "v6": "on"})
        self.assertEqual((self.stored("device", self.da), self.stored("user", self.a), self.stored("ugroup", self.g)),
                         ({"pin": "n:2"}, {"v6": "off"}, {"pin": "host", "v6": "on"}))
        self.assertEqual(self.st["gateway"]["ugroups"]["items"][0]["cfg"]["addr"], {"pin": "host", "v6": "on"})

    def test_the_fields_merge(self):
        """Придирка 6: {pin}, then {v6} -> both; {pin: null} -> pin off, v6 stays; inherit -> both off."""
        self.put("device", self.da, {"pin": "n:2"})
        self.put("device", self.da, {"v6": "off"})
        self.assertEqual(self.stored("device", self.da), {"pin": "n:2", "v6": "off"})
        self.put("device", self.da, {"pin": None})
        self.assertEqual(self.stored("device", self.da), {"v6": "off"})
        self.put("device", self.da, {"pin": "host"})
        cfg.put(self.st, "device", self.da, "addr", inherit=True)
        self.assertNotIn("cfg", model.find_device(self.st, self.da))        # an empty section is not kept, nor cfg
        self.put("device", self.da, {"v6": "on"})
        self.put("device", self.da, {"v6": None})
        self.assertNotIn("cfg", model.find_device(self.st, self.da))

    def test_null_on_nothing_writes_nothing(self):
        before = copy.deepcopy(self.st)
        self.put("user", self.b, {"pin": None, "v6": None})
        self.assertEqual(self.st, before)

    def test_other_sections_stay(self):
        cfg.put(self.st, "user", self.a, "sub", value={"own": rec("vless")})
        self.put("user", self.a, {"pin": "n:2"})
        cfg.put(self.st, "user", self.a, "addr", inherit=True)
        self.assertEqual(model.find_user(self.st, self.a)["cfg"], {"sub": {"own": rec("vless")}})

    def test_a_field_of_a_later_version_lies_as_it_is(self):
        model.find_user(self.st, self.a)["cfg"] = {"addr": {"pin": "n:2", "direct": True}}
        self.put("user", self.a, {"v6": "off"})
        self.assertEqual(self.stored("user", self.a), {"pin": "n:2", "direct": True, "v6": "off"})
        cfg.put(self.st, "user", self.a, "addr", inherit=True)
        self.assertNotIn("cfg", model.find_user(self.st, self.a))

    def test_bad_values(self):
        for value, field in (({}, "value"), ([], "value"), ("n:2", "value"), ({"pin": "n:0"}, "pin"),
                             ({"pin": "n:2\n"}, "pin"), ({"pin": "N:2"}, "pin"), ({"pin": 2}, "pin"),
                             ({"pin": "host "}, "pin"), ({"pin": "main"}, "pin"), ({"v6": "auto"}, "v6"),
                             ({"v6": True}, "v6"), ({"v6": "ON"}, "v6"), ({"direct": "on"}, "direct"),
                             ({"pin": "n:2", "weight": 2}, "weight"), ({"a\x1b[2Jb": 1}, "a?[2Jb")):
            with self.subTest(value=value):
                before = copy.deepcopy(self.st)
                e = refused(self, lambda: self.put("device", self.da, value), field)
                self.assertNotIn("\n", str(e))
                self.assertEqual(self.st, before)

    def test_a_template_has_no_section_addr(self):
        """Р-7: ``tpl`` — «в следующих выпусках»; the template store and «Выдать» know no ``addr``."""
        e = refused(self, lambda: cfg.put(self.st, "user", self.a, "addr", tpl="t-000001"), "tpl")
        self.assertIn("в следующих выпусках", str(e))
        self.assertEqual(cfg.TPL_SECTIONS, ("path", "sub"))
        self.assertEqual(cfg.tpl_sections({"sections": {"addr": {"pin": "host"}, "sub": rec("vless")}}), ["sub"])
        refused(self, lambda: templates.validate_write(self.st, {"name": "x", "sections": {"addr": {"pin": "host"}}}),
                "sections.addr")
        refused(self, lambda: cfg.unlink(self.st, "user", self.a, "addr"), "section")

    def test_unlink_of_addr_touches_nothing(self):
        """REV-3317-Sh3 З2: ``cfg.addr.tpl`` can come from a later version only; «Отвязать» ``addr`` — 400 «в
        следующих выпусках» at every level, ``path`` / ``cfg.path`` / ``cfg.addr`` stay (it went the way of
        ``path`` before)."""
        raw = [it for _i, it in ugroups._acting(self.st) if it["id"] == self.g][0]
        raw["cfg"] = {"addr": {"tpl": "t-000009"}}
        for obj in (model.find_user(self.st, self.a), model.find_device(self.st, self.da)):
            obj["cfg"] = {"addr": {"tpl": "t-000009"}, "path": {"tpl": "t-000001"}}
        before = copy.deepcopy(self.st)
        for level, ref in (("ugroup", self.g), ("user", self.a), ("device", self.da)):
            with self.subTest(level=level):
                e = refused(self, lambda: cfg.unlink(self.st, level, ref, "addr"), "section")
                self.assertIn("в следующих выпусках", str(e))
                self.assertEqual(self.st, before)

    def test_the_pin_is_checked_by_the_giving(self):
        """CONTRACT-3317-give §5: ``give.check_pin(st, m, level, tok)``; its refusal stops the write; what it asks to
        confirm is for ``ops.cfg_set`` (Ш2) — ``put`` writes."""
        calls = []

        def check(st, m, level, tok):
            calls.append((level, tok))
            if tok == "n:9":
                raise KaskadError("pin_none", code=2, data={"field": "pin", "reason": "pin_none"})
            return ["confirm"] if tok == "n:3" else []
        with mock.patch.object(give, "check_pin", side_effect=check):
            before = copy.deepcopy(self.st)
            with self.assertRaises(KaskadError) as cm:
                self.put("user", self.a, {"pin": "n:9"})
            self.assertEqual(cm.exception.data["reason"], "pin_none")
            self.assertEqual(self.st, before)
            self.put("device", self.da, {"pin": "n:3"})
            self.put("device", self.da, {"v6": "off"})                       # no pin given — not asked
            self.put("device", self.da, {"pin": None})                       # taking it off — not asked
        self.assertEqual(calls, [("user", "n:9"), ("device", "n:3")])
        self.assertEqual(self.stored("device", self.da), {"v6": "off"})

    def test_the_pin_rules_by_the_contract(self):
        """The stitch with the real rule (the stand-in before Ш1): a number not given — ``pin_none``; an IPv6 at a user
        or a group — ``pin6_level``; at a device — written, the confirmation is said by ``check_pin``."""
        for level, ref, tok, reason in (("user", self.a, "n:9", "pin_none"), ("device", self.da, "n:100", "pin_none"),
                                        ("user", self.a, "n:3", "pin6_level"), ("ugroup", self.g, "n:3", "pin6_level")):
            with self.subTest(level=level, tok=tok):
                with self.assertRaises(KaskadError) as cm:
                    self.put(level, ref, {"pin": tok})
                self.assertEqual((cm.exception.data["field"], cm.exception.data["reason"]), ("pin", reason))
        self.assertTrue(give.check_pin(self.st, None, "device", "n:3"))
        self.put("device", self.da, {"pin": "n:3"})
        self.put("user", self.a, {"pin": "n:2"})
        self.assertEqual(give.check_pin(self.st, None, "user", "host"), [])


class CardTest(unittest.TestCase):
    """★ The fields with their origin (§3.7, CONTRACT-3316-cfg §6.1): ``pin`` and ``v6`` each on its own."""

    def setUp(self):
        self.st, self.a, self.b, self.da, self.db, self.g = node()
        self.pool = mock.patch.object(give, "pool", pool_ab6)
        self.pool.start()
        self.addCleanup(self.pool.stop)

    def card(self, level, ref):
        return cfg.show(self.st, level, cfg.find_level(self.st, level, ref), m=None)["addr"]

    def origin(self, f):
        return (f["value"], f["src"], [x["level"] for x in f["from"]], f["broken"])

    def test_nothing_set_is_the_server(self):
        c = self.card("device", self.db)
        self.assertEqual(self.origin(c["pin"]), (None, "default", ["server"], None))
        self.assertEqual(self.origin(c["v6"]), ("on", "default", ["server"], None))     # Р-6: an IPv6 is given
        self.assertEqual(set(c), {"pin", "v6", "now", "ver"})
        self.assertEqual(set(self.card("user", self.b)), {"pin", "v6", "ver"})        # «now» — of a device only

    def test_each_field_from_its_own_level(self):
        cfg.put(self.st, "ugroup", self.g, "addr", value={"pin": "n:2", "v6": "off"})
        c = self.card("device", self.da)
        self.assertEqual(self.origin(c["pin"]), ("n:2", "ugroup", ["ugroup"], None))
        self.assertEqual(self.origin(c["v6"]), ("off", "ugroup", ["ugroup"], None))
        cfg.put(self.st, "user", self.a, "addr", value={"v6": "on"})
        c = self.card("device", self.da)
        self.assertEqual(self.origin(c["pin"]), ("n:2", "ugroup", ["ugroup"], None))
        self.assertEqual(self.origin(c["v6"]), ("on", "own", ["user"], None))
        cfg.put(self.st, "device", self.da, "addr", value={"pin": "host"})
        c = self.card("device", self.da)
        self.assertEqual(self.origin(c["pin"]), ("host", "own", ["device"], None))
        self.assertEqual(self.origin(c["v6"]), ("on", "own", ["user"], None))
        self.assertEqual(self.origin(self.card("ugroup", self.g)["pin"]), ("n:2", "own", ["ugroup"], None))
        self.assertEqual(self.origin(self.card("user", self.a)["pin"]), ("n:2", "ugroup", ["ugroup"], None))

    def test_a_pin_that_does_not_act(self):
        """§3.7 «Чтение pin»: the address 2 not given now — the level above acts; ``pin_off`` is said."""
        cfg.put(self.st, "user", self.a, "addr", value={"pin": "host"})
        cfg.put(self.st, "device", self.da, "addr", value={"pin": "n:2"})
        with mock.patch.object(give, "pool", pool_a):
            c = self.card("device", self.da)
            self.assertEqual(c["pin"]["value"], "host")
            self.assertEqual(c["pin"]["broken"], {"why": "pin_off", "level": "device", "id": self.da, "n": 2})
            model.find_user(self.st, self.a).pop("cfg")
            c = self.card("device", self.da)
            self.assertEqual(self.origin(c["pin"])[:3], (None, "default", ["server"]))
            self.assertEqual(c["pin"]["broken"]["why"], "pin_off")
        model.find_device(self.st, self.da)["cfg"]["addr"]["pin"] = "n:2\n"    # a token of a later version: as none
        self.assertEqual(self.origin(self.card("device", self.da)["pin"]), (None, "default", ["server"], None))

    def test_now_of_a_device_is_the_giving(self):
        cfg.put(self.st, "device", self.da, "addr", value={"pin": "n:2"})
        self.assertEqual(self.card("device", self.da)["now"], {"n": 2, "fam": 4, "by": "pin"})
        seen = []

        def endpoint(st, m, device, kind, pool=None):
            seen.append((device["id"], kind, pool is not None))
            return dict(el(3, V6), by="pin", why=None)
        with mock.patch.object(give, "endpoint", side_effect=endpoint):
            self.assertEqual(self.card("device", self.da)["now"], {"n": 3, "fam": 6, "by": "pin"})
        self.assertEqual(seen, [(self.da, None, True)])

    def test_the_card_and_the_giving_agree(self):
        """The chain of the card is the one of ``give.pin_of`` / ``give.v6_of`` (lane А) for every device."""
        cfg.put(self.st, "ugroup", self.g, "addr", value={"pin": "n:2", "v6": "off"})
        cfg.put(self.st, "user", self.b, "addr", value={"pin": "host"})
        for did in (self.da, self.db):
            d = model.find_device(self.st, did)
            c = self.card("device", did)
            pin = give.pin_of(self.st, None, d, pool_ab6(self.st, None))
            self.assertEqual((c["pin"]["value"], c["pin"]["from"][0]["level"]), (pin["tok"], pin["level"]))
            v6 = give.v6_of(self.st, d)
            self.assertEqual((c["v6"]["value"], c["v6"]["from"][0]["level"]), (v6["value"], v6["level"]))

    def test_an_ipv6_pinned_above_the_device_does_not_act(self):
        """REV-3317-Sh3 З1: an IPv6 (3) pinned at a user or a group (by hand or by another version — ``put`` refuses
        it) never acts in ``give.pin_of``; the card says ``pin_off`` and the field of the level above, as the giving."""
        for level in ("user", "ugroup"):
            with self.subTest(level=level):
                st, a, _b, da, _db, g = node()
                ref = a if level == "user" else g
                if level == "ugroup":
                    cfg.put(st, "user", a, "addr", value={"v6": "on"})         # the user has a section, no pin
                    cfg.put(st, "ugroup", g, "addr", value={"pin": "n:2"})
                    raw = [it for _i, it in ugroups._acting(st) if it["id"] == g][0]
                    raw["cfg"]["addr"]["pin"] = "n:3"                          # by hand: put would refuse it
                else:
                    model.find_user(st, a)["cfg"] = {"addr": {"pin": "n:3"}}
                d = model.find_device(st, da)
                said = give.pin_of(st, None, d, pool_ab6(st, None))
                self.assertEqual((said["el"], said["why"]), (None, "pin_off"))
                for lv, oid in ((level, ref), ("device", da)):
                    c = cfg.show(st, lv, cfg.find_level(st, lv, oid), m=None)["addr"]
                    self.assertEqual(self.origin(c["pin"])[:3], (None, "default", ["server"]), lv)
                    self.assertEqual(c["pin"]["broken"], {"why": "pin_off", "level": level, "id": ref, "n": 3}, lv)
                e = give.endpoint(st, None, d, None)
                self.assertEqual((c["now"], e["by"]), ({"n": e["n"], "fam": 4, "by": e["by"]}, "mix"))

    def test_no_address_in_the_card(self):
        cfg.put(self.st, "device", self.da, "addr", value={"pin": "n:2"})
        text = repr(self.card("device", self.da))
        for ip in (A, B, V6):
            self.assertNotIn(ip, text)

    def test_ver_of_the_section(self):
        obj = model.find_device(self.st, self.da)
        v0 = cfg.ver(obj, "addr")
        cfg.put(self.st, "device", self.da, "sub", tpl=None, inherit=True)
        self.assertEqual(cfg.ver(obj, "addr"), v0)                          # another section — the same ver
        cfg.put(self.st, "device", self.da, "addr", value={"v6": "off"})
        self.assertNotEqual(cfg.ver(obj, "addr"), v0)
        self.assertNotEqual(cfg.ver(obj, "addr"), cfg.ver(obj, "path"))
        g = ugroups.find(self.st, self.g)
        v1 = cfg.level_ver("ugroup", g, "addr")
        cfg.put(self.st, "ugroup", self.g, "addr", value={"v6": "off"})
        self.assertNotEqual(cfg.level_ver("ugroup", ugroups.find(self.st, self.g), "addr"), v1)


class AddrDiffTest(unittest.TestCase):
    """★ ``cfg.addr_diff`` — the form of CONTRACT-3317-give §8, by ``give.changes`` on the states before and after."""

    def test_the_changes_of_the_giving(self):
        st, a, _b, da, _db, _g = node()
        st["gateway"]["addresses"]["give"]["mode"] = "one"                 # before: the client address for all
        new = copy.deepcopy(st)
        with mock.patch.object(give, "pool", pool_ab6), mock.patch.object(issued, "load", return_value={}):
            cfg.put(new, "device", da, "addr", value={"pin": "n:2"})
            got = cfg.addr_diff(st, new)
        self.assertEqual([(x["device"]["id"], x["after"]) for x in got["addr"]], [(da, {"n": 2, "fam": 4})])
        # §8: no record of the file — it is on the address for devices (A, 1); after the write the giving is B (2):
        # the file is to be issued again, soft — A is still accepted.
        self.assertEqual(got["reissue"], [{"device": {"id": da, "name": "Телефон"}, "user": {"id": a, "name": "Мама"},
                                           "kinds": ["wg"], "hard": False}])
        said = {"addr": [{"device": {"id": da, "name": "Телефон"}, "user": {"id": a, "name": "Мама"},
                          "before": {"n": 1, "fam": 4}, "after": {"n": 2, "fam": 4}}],
                "reissue": [{"device": {"id": da, "name": "Телефон"}, "user": {"id": a, "name": "Мама"},
                             "kinds": ["wg"], "hard": False}]}
        with mock.patch.object(give, "changes", return_value=copy.deepcopy(said)) as ch:
            self.assertEqual(cfg.addr_diff(st, new, m={"addrs": []}), said)
        self.assertEqual(ch.call_args[0], (st, new, {"addrs": []}))
        with mock.patch.object(give, "changes", return_value={}):
            self.assertEqual(cfg.addr_diff(st, new), {"addr": [], "reissue": []})


class OpsTest(RootCase):
    """★ ``ops.cfg_set(…, "addr")`` — the ``ver`` of the section under the lock, the answer, the journal; the dry run
    writes nothing. (``yes`` and ``changes.addr`` / ``reissue`` in its answer — lane А, Ш2.)"""

    def setUp(self):
        super().setUp()
        st, self.a, self.b, self.da, self.db, self.g = node()
        state.save(st)
        p = mock.patch.object(give, "pool", pool_ab6)
        p.start()
        self.addCleanup(p.stop)

    def test_ver_dry_and_the_answer(self):
        dry = ops.cfg_set(None, "device", self.da, "addr", value={"pin": "n:2"}, dry=True)
        self.assertEqual(model.find_device(state.load(), self.da).get("cfg"), None)
        # Ш2: a move of the address of a device with files asks «Выдача сменится» (yes) — whether it moves depends on
        # the mix (HRW of the random ids): every write here says yes, the confirmation is the test of Ш2
        res = ops.cfg_set(None, "device", self.da, "addr", value={"pin": "n:2"}, want_ver=dry["ver"], yes=True)
        self.assertEqual((res["addr"]["pin"]["value"], res["addr"]["now"]["n"]), ("n:2", 2))
        self.assertEqual(res["ver"], res["addr"]["ver"])
        self.assertEqual(model.find_device(state.load(), self.da)["cfg"], {"addr": {"pin": "n:2"}})
        with self.assertRaises(policy_ops.Refused) as cm:
            ops.cfg_set(None, "device", self.da, "addr", value={"v6": "off"}, want_ver=dry["ver"], yes=True)
        self.assertEqual((cm.exception.status, cm.exception.key), (409, "object_changed"))
        res = ops.cfg_set(None, "ugroup", self.g, "addr", value={"v6": "off"}, yes=True,
                          want_ver=cfg.level_ver("ugroup", ugroups.find(state.load(), self.g), "addr"))
        self.assertEqual(res["addr"]["v6"]["value"], "off")
        res = ops.cfg_set(None, "device", self.da, "addr", inherit=True, yes=True, want_ver=cfg.ver(
            model.find_device(state.load(), self.da), "addr"))
        self.assertEqual(res["addr"]["pin"]["src"], "default")
        self.assertNotIn("cfg", model.find_device(state.load(), self.da))
        from tests.gw.test_3316_cfg import journal
        log = journal()
        self.assertIn("GW cfg addr: device «Телефон» (%s) — своё значение" % self.da, log)
        self.assertIn("GW cfg addr: device «Телефон» (%s) — как выше" % self.da, log)

    def test_without_yes_a_moved_giving_is_refused(self):
        """REV-3317-Sh2 №1: the mode «one» — everyone on A; the pin n:2 moves the file of «Телефон» (no record in
        issued.json — on the address for devices) to B: without ``yes`` — 409 ``need: confirm``, nothing written; the
        dry run says it in ``confirm``; with ``yes`` — written."""
        with state.locked():
            st = state.load()
            st["gateway"]["addresses"]["give"]["mode"] = "one"
            state.save(st)
        ver = cfg.ver(model.find_device(state.load(), self.da), "addr")
        dry = ops.cfg_set(None, "device", self.da, "addr", value={"pin": "n:2"}, dry=True)
        self.assertTrue(dry["confirm"], dry)
        with self.assertRaises(KaskadError) as cm:
            ops.cfg_set(None, "device", self.da, "addr", value={"pin": "n:2"}, want_ver=ver)
        self.assertEqual((cm.exception.data or {}).get("need"), "confirm")
        self.assertIsNone(model.find_device(state.load(), self.da).get("cfg"))
        ops.cfg_set(None, "device", self.da, "addr", value={"pin": "n:2"}, want_ver=ver, yes=True)
        self.assertEqual(model.find_device(state.load(), self.da)["cfg"], {"addr": {"pin": "n:2"}})

    def test_the_get_has_the_section(self):
        import json
        from kaskad import snapshot
        from kaskad.panel import api as _api                                # noqa: F401 — the routes of the panel
        from kaskad.panel import routes
        from kaskad.panel.routes import Request
        st = state.load()
        cfg.put(st, "user", self.a, "addr", value={"pin": "host"})
        state.save(st)
        snapshot.forget()
        path_ = "/api/gw/cfg/user/" + self.a
        r, m = routes.find("GET", path_)
        doc = json.loads(r.handler(Request("GET", path_, query={}, body=b"", match=m)).body)
        self.assertEqual((doc["addr"]["pin"]["value"], doc["addr"]["pin"]["src"]), ("host", "own"))
        self.assertEqual(doc["addr"]["ver"], cfg.ver(model.find_user(state.load(), self.a), "addr"))


# ── the rollback (§6.2): the trees of dev-16 (3.3.7.16) and of the released 3.3.7.15 ─────────────────────────────

REV16, REV15 = "75229ee3", "5b20118c"
SIDES = ("tests/s17_recipe_side.py", "tests/s16_old_side.py")
_TMP = {}


def _rows(*rows):
    return {"v": 1, "rows": [{"kind": r.partition("@")[0], "addr": r.partition("@")[2] or "main"} for r in rows]}


DOC = {
    "templates": {"items": [{"id": "t-a1b2c3", "name": "Два адреса",
                             "sections": {"sub": dict(_rows("wg@n:2", "awg2"), title="Семья")}}]},
    "ugroups": {"items": [{"id": "ug-a1b2c3", "name": "Семья", "users": ["u-00000001"],
                           "cfg": {"sub": {"tpl": "t-a1b2c3"}, "addr": {"pin": "n:2", "v6": "off"}}}]},
    "user": {"sub": {"own": _rows("wg", "awg2@host", "wg@all", "awg2@v6")}, "addr": {"pin": "host"}},
    "device": {"sub": {"tpl": "t-a1b2c3"}, "addr": {"pin": "n:3", "v6": "on"}},
}


def _main_only(doc):
    """``doc`` as 3.3.7.16 would act on it: the rows of an address but ``main`` and every ``cfg.addr`` gone."""
    out = copy.deepcopy(doc)
    for rec_ in [t["sections"]["sub"] for t in out["templates"]["items"]] + [out["user"]["sub"]["own"]]:
        rec_["rows"] = [r for r in rec_["rows"] if r["addr"] == "main"]
    for c in [g["cfg"] for g in out["ugroups"]["items"]] + [out["user"], out["device"]]:
        c.pop("addr", None)
    return out


def tearDownModule():
    import shutil
    if _TMP.get("dir"):
        shutil.rmtree(_TMP["dir"], ignore_errors=True)


def _tree(rev):
    """lib/ and tests/ of ``rev`` with the sides copied in (``tests/test_3316_sub_rollback.tree``). SkipTest without
    git or the commit."""
    import os
    import shutil
    import subprocess
    import tempfile
    from tests.test_r15_addr6 import REPO
    if not _TMP.get("dir"):
        _TMP["dir"] = tempfile.mkdtemp(prefix="k3-s17-")
    d = os.path.join(_TMP["dir"], rev)
    if os.path.isdir(d):
        return d
    try:
        ok = subprocess.run(["git", "-C", REPO, "cat-file", "-e", rev + "^{commit}"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if ok.returncode != 0:
        raise unittest.SkipTest("no commit %s" % rev)
    os.makedirs(d + ".part")
    arc = subprocess.run(["git", "-C", REPO, "archive", rev, "lib", "tests", "install.sh"], capture_output=True,
                         timeout=120)
    if arc.returncode != 0:
        raise unittest.SkipTest("git archive %s: %s" % (rev, arc.stderr[-300:]))
    subprocess.run(["tar", "-x", "-C", d + ".part"], input=arc.stdout, check=True, timeout=120)
    for side_ in SIDES:
        shutil.copyfile(os.path.join(REPO, side_), os.path.join(d + ".part", side_))
    os.rename(d + ".part", d)
    return d


def _side(where, out, doc):
    import json
    import os
    import re
    import subprocess
    import sys
    from tests.test_r15_addr6 import REPO
    io = os.path.join(_TMP.get("dir") or _tree_dir(), "io-" + out)
    os.makedirs(io, exist_ok=True)
    with open(os.path.join(io, "in.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    env = dict(os.environ)
    env.pop("KASKAD_ROOT", None)
    if where != REPO:
        env.pop("K3_TR_STRICT_LOG", None)          # the strictness of the old texts is not under test here
    env.update(PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), S17_IO=io, S17_OUT=out,
               KASKAD_LANG="ru")
    p = subprocess.run([sys.executable, "-m", "unittest", "tests.s17_recipe_side"], cwd=where, env=env,
                       capture_output=True, text=True, timeout=600)
    ran = re.search(r"^Ran (\d+) test", p.stderr, re.M)
    if p.returncode != 0 or not ran or "skipped" in p.stderr.splitlines()[-1]:
        raise AssertionError("side %s in %s:\n%s" % (out, where, p.stderr[-6000:]))
    with open(os.path.join(io, out + ".json"), encoding="utf-8") as f:
        return json.load(f)


def _tree_dir():
    import tempfile
    _TMP["dir"] = tempfile.mkdtemp(prefix="k3-s17-")
    return _TMP["dir"]


class RollbackTest(unittest.TestCase):
    """★ §6.2: on the trees of 3.3.7.16 and 3.3.7.15 the rows of an address and the sections ``addr`` act on nothing —
    the body is the one of the recipe of ``main`` rows only (3.3.7.15: without a recipe) — and the writes of those
    versions (``gw user add``; 3.3.7.16 — ``PUT cfg`` of the path of a device and of a group) keep them as written."""

    @classmethod
    def setUpClass(cls):
        from tests.test_r15_addr6 import REPO
        cls.new = _side(REPO, "new", DOC)
        cls.old = dict((rev, (_side(_tree(rev), rev, DOC), _side(_tree(rev), rev + "-main", _main_only(DOC))))
                       for rev in (REV16, REV15))

    def test_this_version_keeps_what_it_wrote(self):
        self.assertEqual((self.new["validate"], self.new["validate2"]), ([], []))
        self.assertTrue(self.new["cfg_set"])
        self.assertEqual(self.new["kept"], dict(DOC, addresses=None))

    def test_the_old_trees_act_on_main_rows_only_and_keep_the_rest(self):
        for rev, (got, main) in self.old.items():
            with self.subTest(rev=rev):
                self.assertEqual((got["validate"], got["validate2"]), ([], []))
                self.assertEqual(got["cfg_set"], rev == REV16)
                self.assertEqual(got["sub1"], main["sub1"])                # as if the rows of an address were not
                self.assertEqual(got["sub2"], main["sub2"])
                self.assertEqual(got["kept"], dict(DOC, addresses=None))    # a write of the old tree keeps them
                if rev == REV15:
                    self.assertEqual(got["sub1"], got["sub0"])             # 3.3.7.15 reads no recipe
                else:
                    self.assertNotEqual(got["sub1"], got["sub0"])          # 3.3.7.16 — the recipe of main rows


if __name__ == "__main__":
    unittest.main()
