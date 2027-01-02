"""3.3.7.16 Ф1 — groups of users (handoff/SPEC-R2-3316-2026-10-30.md §4 Ф1; handoff/briefs/CONTRACT-3316-cfg.md):
``gw/ugroups.py`` (the soft read, ``normalize``, the writers), ``model.del_user``, ``ops._change`` (the model steps and
``check``), ``ops.ugroup_*``, ``cfg.diff``/``need_direct_ok`` and the API ``/api/gw/ugroups``. On the code of
3.3.7.15 every test is red (no such module, no such route)."""

import copy
import json
import os
import random
import unittest

from kaskad import paths, snapshot, state
from kaskad.errors import KaskadError
from kaskad.gw import cfg, model, ops, policy_ops, ugroups
from kaskad.panel import api as _api                                      # noqa: F401 — the routes of the panel
from kaskad.panel import routes
from kaskad.panel.routes import HttpError, Request
from tests.helpers import RootCase


def people(n=3):
    st = state.empty()
    us = [model.add_user(st, "Пользователь %d" % i) for i in range(n)]
    return st, [u["id"] for u in us]


def journal():
    try:
        with open(paths.log(), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


class SoftReadTest(unittest.TestCase):
    def test_a_user_added_to_a_second_group_leaves_the_first(self):
        st, (a, b, _c) = people()
        g1, _ = ugroups.add(st, "Семья", [a, b])
        g2, moved = ugroups.add(st, "Дети", [a])
        self.assertEqual(moved, [{"user": a, "from": {"id": g1["id"], "name": "Семья"}}])
        self.assertEqual(ugroups.find(st, g1["id"])["users"], [b])
        self.assertEqual(ugroups.group_of_user(st, a)["id"], g2["id"])
        res = ugroups.set_members(st, g1["id"], [b, a])
        self.assertEqual((res["added"], res["removed"]), ([a], []))
        self.assertEqual(res["moved"], [{"user": a, "from": {"id": g2["id"], "name": "Дети"}}])
        self.assertEqual(ugroups.find(st, g2["id"])["users"], [])

    def test_moving_into_a_later_group_wins_over_the_order(self):
        """The first group by the order keeps a user only in a state written by hand: a move takes him out of every
        other group, so he ends up in the later one."""
        st, (a, _b, _c) = people()
        g1, _ = ugroups.add(st, "Первая", [a])
        g2, _ = ugroups.add(st, "Вторая", [])
        ugroups.set_members(st, g2["id"], [a])
        self.assertEqual(ugroups.group_of_user(st, a)["id"], g2["id"])
        self.assertEqual(ugroups.find(st, g1["id"])["users"], [])

    def test_a_dangling_uid_is_dropped(self):
        st, (a, _b, _c) = people()
        g, _ = ugroups.add(st, "Семья", [a])
        st["gateway"]["ugroups"]["items"][0]["users"].append("u-00000000")
        self.assertEqual(ugroups.find(st, g["id"])["users"], [a])
        notes = []
        self.assertTrue(ugroups.normalize(st, notes))
        self.assertEqual(st["gateway"]["ugroups"]["items"][0]["users"], [a])
        self.assertEqual(notes, [("gw_cfg.log.ugroup_dangling", {"n": 1})])

    def test_a_uid_in_two_groups_stays_in_the_first(self):
        st, (a, b, _c) = people()
        st["gateway"]["ugroups"] = {"items": [{"id": "ug-000001", "name": "Первая", "users": [a]},
                                              {"id": "ug-000002", "name": "Вторая", "users": [a, b]}]}
        self.assertEqual(ugroups.group_of_user(st, a)["id"], "ug-000001")
        self.assertEqual(ugroups.find(st, "ug-000002")["users"], [b])
        notes = []
        ugroups.normalize(st, notes)
        self.assertEqual([it["users"] for it in st["gateway"]["ugroups"]["items"]], [[a], [b]])
        self.assertEqual(notes, [("gw_cfg.log.ugroup_twice", {"user": a, "kept": "Первая", "kept_id": "ug-000001",
                                                              "dropped": "Вторая"})])

    def test_items_that_do_not_act_lie_as_they_are(self):
        st, (a, _b, _c) = people()
        junk = ["строка", {"id": "g-123456", "users": [a]}, {"id": "ug-000001", "name": "Повтор"}]
        st["gateway"]["ugroups"] = {"items": [{"id": "ug-000001", "name": "Семья", "users": [a]}] + copy.deepcopy(junk),
                                    "v": 7}
        self.assertEqual([g["id"] for g in ugroups.load(st)], ["ug-000001"])
        before = copy.deepcopy(st)
        self.assertFalse(ugroups.normalize(st, []))
        self.assertEqual(st, before)

    def test_fields_of_a_later_version_are_kept_and_act_on_nothing(self):
        """``paused``/``held`` of a later version (SPEC-R2 §5): kept by every writer, the members stay enabled."""
        st, (a, b, _c) = people()
        st["gateway"]["ugroups"] = {"items": [{"id": "ug-000001", "name": "Семья", "users": [a, b], "paused": True,
                                               "held": [a], "note": "заметка"}]}
        ugroups.normalize(st, [])
        ugroups.rename(st, "ug-000001", "Дом")
        ugroups.set_members(st, "ug-000001", [b])
        it = st["gateway"]["ugroups"]["items"][0]
        self.assertEqual((it["paused"], it["held"], it["note"], it["name"], it["users"]), (True, [a], "заметка", "Дом", [b]))
        self.assertTrue(all(model.find_user(st, u).get("enabled") is True for u in (a, b)))

    def test_no_key_no_key(self):
        st, (a, _b, _c) = people()
        before = copy.deepcopy(st)
        self.assertEqual(ugroups.load(st), [])
        self.assertFalse(ugroups.normalize(st, []))
        ugroups.drop_user(st, a)
        model.del_user(st, a)
        self.assertNotIn("ugroups", st["gateway"])
        self.assertNotIn("ugroups", before["gateway"])

    def test_del_user_leaves_the_group(self):
        st, (a, b, _c) = people()
        g, _ = ugroups.add(st, "Семья", [a, b])
        model.del_user(st, a)
        self.assertEqual(st["gateway"]["ugroups"]["items"][0]["users"], [b])
        self.assertEqual(ugroups.find(st, g["id"])["users"], [b])

    def test_names(self):
        st, (a, _b, _c) = people()
        for bad in ("Семья‮", "Се\x1bмья", "", " ", "x" * 41, None, 5):
            with self.assertRaises(KaskadError, msg=repr(bad)):
                ugroups.add(st, bad, [a])
        g, _ = ugroups.add(st, "  Семья  ", [])
        self.assertEqual(g["name"], "Семья")
        with self.assertRaises(policy_ops.Refused) as cm:
            ugroups.add(st, "СЕМЬЯ", [])
        self.assertEqual(cm.exception.key, "ugroup_name_taken")
        ugroups.rename(st, g["id"], "семья")                      # its own name in another case — not a duplicate
        with self.assertRaises(KaskadError):
            ugroups.rename(st, g["id"], "Дом‮")

    def test_members_are_checked(self):
        st, (a, _b, _c) = people()
        for bad in (["u-00000000"], ["Пользователь 0"], [5], "u-00000000"):
            with self.assertRaises(policy_ops.Refused, msg=repr(bad)):
                ugroups.add(st, "Семья", bad)
        g, _ = ugroups.add(st, "Семья", [a, a])
        self.assertEqual(g["users"], [a])

    def test_at_most_50_groups(self):
        st, _uids = people(1)
        for i in range(ugroups.MAX):
            ugroups.add(st, "Группа %d" % i, [])
        with self.assertRaises(policy_ops.Refused) as cm:
            ugroups.add(st, "Ещё одна", [])
        self.assertEqual(cm.exception.key, "ugroup_limit")

    def test_ver_is_of_the_group_as_it_acts(self):
        st, (a, b, _c) = people()
        g, _ = ugroups.add(st, "Семья", [a, b])
        v = ugroups.ver(ugroups.find(st, g["id"]))
        st["gateway"]["users"] = [u for u in st["gateway"]["users"] if u["id"] != b]   # an old del_user: uid left behind
        self.assertNotEqual(ugroups.ver(ugroups.find(st, g["id"])), v)                 # b is gone from what it shows
        w = ugroups.ver(ugroups.find(st, g["id"]))
        ugroups.normalize(st, [])
        self.assertEqual(ugroups.ver(ugroups.find(st, g["id"])), w)                    # the clean-up changes nothing shown


class RandomStatesTest(unittest.TestCase):
    """The soft read and ``normalize`` are full functions: any state — no exception; ``normalize`` twice — the second
    changes nothing; after it every user is in at most one acting group and every uid is a user."""

    VALUES = (None, 1, "x", "ug-000001", "ug-000002", "u-00000001", [], {}, True, "ug-zzzzzz")

    def junk(self, rnd, uids):
        def val():
            return rnd.choice(self.VALUES + tuple(uids))
        items = []
        for _ in range(rnd.randint(0, 6)):
            k = rnd.random()
            if k < 0.15:
                items.append(val())
                continue
            it = {"id": rnd.choice(("ug-000001", "ug-000002", "ug-000003", "g-000001", None, 7)),
                  "users": [val() for _ in range(rnd.randint(0, 5))] if rnd.random() < 0.8 else val()}
            if rnd.random() < 0.7:
                it["name"] = rnd.choice(("Семья", None, 3, ""))
            if rnd.random() < 0.2:
                it["paused"] = True
            items.append(it)
        return rnd.choice(({"items": items}, {"items": val()}, val(), {"items": items, "ver": 3}))

    def test_random(self):
        rnd = random.Random(16)
        for _ in range(400):
            st, uids = people(rnd.randint(0, 3))
            st["gateway"]["ugroups"] = self.junk(rnd, uids)
            ugroups.load(st)
            notes = []
            ugroups.normalize(st, notes)
            # REV-3316-a1 П-4: ``normalize`` swallows any exception — the check «does not raise» is that its line of a
            # failure is not there
            self.assertNotIn("gw_cfg.log.ugroup_normalize_failed", [k for k, _kw in notes])
            once = copy.deepcopy(st)
            self.assertFalse(ugroups.normalize(st, []), json.dumps(once["gateway"]["ugroups"]))
            self.assertEqual(st, once)
            seen = []
            for g in ugroups.load(st):
                for u in g["users"]:
                    self.assertIn(u, uids)
                    self.assertNotIn(u, seen)
                    seen.append(u)
            self.assertEqual(model.validate(st), [])


class OpsCase(RootCase):
    """The writes through ``ops._change`` on a node with the gateway off (nothing applied, the state saved)."""

    def setUp(self):
        super().setUp()
        st, self.uids = people()
        state.save(st)
        snapshot.forget()

    def items(self):
        return state.load()["gateway"].get("ugroups", {}).get("items")


class OpsTest(OpsCase):
    def test_a_write_of_anything_makes_one_group_per_user(self):
        a, b, _c = self.uids
        st = state.load()
        st["gateway"]["ugroups"] = {"items": [{"id": "ug-000001", "name": "Первая", "users": [a]},
                                              {"id": "ug-000002", "name": "Вторая", "users": [a, b, "u-00000000"]}]}
        state.save(st)
        ops.user_add(None, "Новый")                                 # any write of the product
        self.assertEqual([it["users"] for it in self.items()], [[a], [b]])
        text = journal()
        self.assertIn("оставлен в «Первая» (ug-000001)", text)
        self.assertIn("которых уже нет (1)", text)

    def test_a_write_without_groups_adds_no_key(self):
        ops.user_add(None, "Новый")                                 # the first write pins «rules» (pin_default)
        before = state.load()
        ops.user_enable(None, "Новый", on=False)
        after = state.load()
        self.assertNotIn("ugroups", after["gateway"])
        self.assertEqual(set(after["gateway"]), set(before["gateway"]))

    def test_user_del_leaves_the_group(self):
        a, b, _c = self.uids
        g = ops.ugroup_add(None, "Семья", [a, b])["ugroup"]
        ops.user_del(None, a)
        self.assertEqual(self.items(), [{"id": g["id"], "name": "Семья", "users": [b]}])

    def test_add_update_delete(self):
        a, b, c = self.uids
        res = ops.ugroup_add(None, "Семья", [a, b])
        g = res["ugroup"]
        self.assertEqual((g["users"], res["moved"], res["changes"]), ([a, b], [], {"path": [], "direct": [], "block": [], "sub": []}))
        res2 = ops.ugroup_add(None, "Дети", [b, c])
        self.assertEqual(res2["moved"], [{"user": b, "from": {"id": g["id"], "name": "Семья"}}])
        v = ugroups.ver(ugroups.find(state.load(), g["id"]))
        up = ops.ugroup_update(None, g["id"], name="Дом", users=[a, c], want_ver=v)
        self.assertEqual((up["ugroup"]["name"], up["added"], up["removed"]), ("Дом", [c], []))
        self.assertEqual(up["ver"], ugroups.ver(ugroups.find(state.load(), g["id"])))
        self.assertEqual(ugroups.find(state.load(), res2["ugroup"]["id"])["users"], [b])
        dl = ops.ugroup_delete(None, g["id"], want_ver=up["ver"])
        self.assertEqual((dl["ugroup"], dl["users"]), ({"id": g["id"], "name": "Дом"}, [a, c]))
        self.assertEqual([it["id"] for it in self.items()], [res2["ugroup"]["id"]])
        text = journal()
        for word in ("GW ugroup add: «Семья»", "GW ugroup rename: «Семья» → «Дом»", "GW ugroup members: «Дом»",
                     "GW ugroup del: «Дом»"):
            self.assertIn(word, text)

    def test_the_same_members_say_nothing(self):
        a, _b, _c = self.uids
        g = ops.ugroup_add(None, "Семья", [a])["ugroup"]
        up = ops.ugroup_update(None, g["id"], users=[a], want_ver=ugroups.ver(g))
        self.assertEqual((up["added"], up["removed"], up["moved"], up["ver"]), ([], [], [], ugroups.ver(g)))
        self.assertNotIn("GW ugroup members", journal())

    def test_two_writers_409(self):
        a, b, _c = self.uids
        g = ops.ugroup_add(None, "Семья", [a])["ugroup"]
        v = ugroups.ver(g)
        ops.ugroup_update(None, g["id"], users=[a, b], want_ver=v)
        after_first = state.load()
        with self.assertRaises(policy_ops.Refused) as cm:
            ops.ugroup_update(None, g["id"], users=[], want_ver=v)
        self.assertEqual((cm.exception.key, cm.exception.status), ("object_changed", 409))
        with self.assertRaises(policy_ops.Refused):
            ops.ugroup_delete(None, g["id"], want_ver=v)
        self.assertEqual(state.load(), after_first)

    def test_gone_before_ver(self):
        with self.assertRaises(policy_ops.Refused) as cm:
            ops.ugroup_update(None, "ug-abcdef", name="Дом", want_ver="0" * 12)
        self.assertEqual((cm.exception.key, cm.exception.status, cm.exception.data["ugroup"]),
                         ("gone", 404, "ug-abcdef"))

    def test_dry_writes_nothing(self):
        a, b, _c = self.uids
        g = ops.ugroup_add(None, "Семья", [a])["ugroup"]
        before = state.load()
        d = ops.ugroup_add(None, "Дети", [a, b], dry=True)
        self.assertEqual(d["moved"], [{"user": a, "from": {"id": g["id"], "name": "Семья"}}])
        self.assertTrue(d["dry"])
        d2 = ops.ugroup_update(None, g["id"], users=[b], dry=True, want_ver="stale")
        self.assertEqual((d2["ver"], d2["added"], d2["removed"]), (ugroups.ver(g), [b], [a]))
        d3 = ops.ugroup_delete(None, g["id"], dry=True)
        self.assertEqual(d3["users"], [a])
        self.assertEqual(state.load(), before)

    def test_a_refused_write_says_nothing_in_the_journal(self):
        a, _b, _c = self.uids
        st = state.load()
        st["gateway"]["ugroups"] = {"items": [{"id": "ug-000001", "name": "Первая", "users": [a]},
                                              {"id": "ug-000002", "name": "Вторая", "users": [a]}]}
        state.save(st)
        with self.assertRaises(KaskadError):
            ops.ugroup_add(None, "Первая", [])                       # the name is taken: refused
        self.assertNotIn("оставлен в", journal())
        self.assertEqual(len(state.load()["gateway"]["ugroups"]["items"][1]["users"]), 1)

    def test_deleting_a_group_leaves_the_own_path_of_its_users(self):
        """Ф1 «удаление группы … своё не трогает»: the own ``route``/``rules``/``ru_via`` of the members stay (the
        values with the mark of the group — Ф2, step A2)."""
        a, b, _c = self.uids
        st = state.load()
        u = model.find_user(st, a)
        u["route"] = {"via": "block", "fail": "block"}
        u["rules"] = "all_exit"
        u["ru_via"] = "direct"
        state.save(st)
        g = ops.ugroup_add(None, "Семья", [a, b])["ugroup"]
        ops.ugroup_delete(None, g["id"], want_ver=ugroups.ver(g))
        u2 = model.find_user(state.load(), a)
        self.assertEqual((u2["route"], u2["rules"], u2["ru_via"]), ({"via": "block", "fail": "block"}, "all_exit",
                                                                    "direct"))


class DirectOkTest(OpsCase):
    """«Мимо выходов» (SPEC-R2 Ф2 «Договор записи», REV С-5): a write after which a device goes past the exits more
    than before — 409 ``direct_ok`` with the list, nothing written; with ``direct_ok`` — written; those already going
    so — no window."""

    def setUp(self):
        super().setUp()
        st = state.load()
        self.dev = model.add_device(st, self.uids[0], "Телефон", access=("wg",))["id"]
        state.save(st)

    def to(self, via, fail="block"):
        def mutate(new, is_dry):
            model.set_route(model.get_user(new, self.uids[0]), via, fail, st=new)
            return {}
        return mutate

    def test_leak_levels(self):
        self.assertEqual([cfg.leak(p) for p in ({"via": "pool", "fail": "block"}, {"via": "pool", "fail": "direct"},
                                                 {"via": "direct", "fail": "block"}, {"via": "block", "fail": "direct"},
                                                 None)], [0, 1, 2, 0, 0])

    def test_refused_without_direct_ok(self):
        before = state.load()
        with self.assertRaises(policy_ops.Refused) as cm:
            ops._ugroup_write(None, self.to("direct"), False, None, False)
        e = cm.exception
        self.assertEqual((e.key, e.status, e.data["need"]), ("direct_ok", 409, "direct_ok"))
        self.assertEqual([(x["device"]["id"], x["user"]["id"], x["via"]) for x in e.data["direct"]],
                         [(self.dev, self.uids[0], "direct")])
        self.assertIn("1 устройство пойдёт мимо выходов", str(e))
        self.assertEqual(state.load(), before)
        out, _after, _res = ops._ugroup_write(None, self.to("direct"), False, None, True)
        self.assertEqual(len(out["changes"]["direct"]), 1)
        self.assertEqual(model.find_user(state.load(), self.uids[0])["route"]["via"], "direct")

    def test_fail_direct_counts_and_already_direct_does_not(self):
        out, _a, _r = ops._ugroup_write(None, self.to("pool", "direct"), True, None, False)
        self.assertEqual([x["fail"] for x in out["changes"]["direct"]], ["direct"])          # the dry run lists it
        ops._ugroup_write(None, self.to("pool", "direct"), False, None, True)
        out, _a, _r = ops._ugroup_write(None, self.to("direct"), True, None, False)
        self.assertEqual(len(out["changes"]["direct"]), 1)                                  # «при отказе» -> всегда
        ops._ugroup_write(None, self.to("direct"), False, None, True)
        out, _a, _r = ops._ugroup_write(None, self.to("direct", "direct"), False, None, False)   # already direct
        self.assertEqual(out["changes"]["direct"], [])
        self.assertEqual(len(out["changes"]["path"]), 1)                                    # fail changed: a change

    def test_diff_path(self):
        old = state.load()
        new = copy.deepcopy(old)
        model.set_profile(model.find_user(new, self.uids[0]), "all_exit")
        ch = cfg.diff(old, new)
        self.assertEqual([(x["device"]["id"], x["before"]["rules"], x["after"]["rules"]) for x in ch["path"]],
                         [(self.dev, model.rules_conf(old)["default"], "all_exit")] if
                         model.rules_conf(old)["default"] != "all_exit" else [])
        self.assertEqual(cfg.diff(old, copy.deepcopy(old)), {"path": [], "direct": [], "block": []})


class ApiTest(OpsCase):
    def call(self, method, path, body=None, query=None):
        snapshot.forget()
        r, m = routes.find(method, path)
        self.assertIsInstance(r, routes.Route, path)
        resp = r.handler(Request(method, path, query=query or {},
                                 body=json.dumps(body).encode() if body is not None else b"", match=m))
        return json.loads(resp.body)

    def refused(self, method, path, body=None, query=None):
        with self.assertRaises(HttpError) as cm:
            self.call(method, path, body, query)
        return cm.exception

    def test_the_cycle(self):
        a, b, c = self.uids
        self.assertEqual(self.call("GET", "/api/gw/ugroups"), {"items": [], "max": 50})
        d = self.call("POST", "/api/gw/ugroups", {"name": "Семья", "users": [a, b]}, {"dry": "1"})
        self.assertEqual((d["dry"], d["moved"], d["changes"]["direct"]), (True, [], []))
        self.assertNotIn("ugroups", state.load()["gateway"])
        g = self.call("POST", "/api/gw/ugroups", {"name": "Семья", "users": [a, b]})["ugroup"]
        self.assertEqual(sorted(g), ["id", "name", "path", "sub", "users", "ver"])
        listed = self.call("GET", "/api/gw/ugroups")["items"]
        self.assertEqual(listed, [g])
        self.assertEqual(self.call("GET", "/api/gw/ugroups/" + g["id"]), g)
        up = self.call("PUT", "/api/gw/ugroups/" + g["id"], {"users": [a, c], "ver": g["ver"]})
        self.assertEqual((up["added"], up["removed"], up["ugroup"]["users"]), ([c], [b], [a, c]))
        self.assertEqual(up["ver"], up["ugroup"]["ver"])
        e = self.refused("PUT", "/api/gw/ugroups/" + g["id"], {"name": "Дом", "ver": g["ver"]})
        self.assertEqual((e.status, e.code, e.data), (409, "object_changed", {"ver": up["ver"]}))
        dd = self.call("DELETE", "/api/gw/ugroups/" + g["id"], None, {"dry": "1"})
        self.assertEqual((dd["users"], dd["ver"]), ([a, c], up["ver"]))
        gone = self.call("DELETE", "/api/gw/ugroups/" + g["id"], {"ver": up["ver"]})
        self.assertEqual(gone["users"], [a, c])
        e = self.refused("DELETE", "/api/gw/ugroups/" + g["id"], {"ver": up["ver"]})
        self.assertEqual((e.status, e.code), (404, "gone"))
        e = self.refused("GET", "/api/gw/ugroups/" + g["id"])
        self.assertEqual((e.status, e.code), (404, "gone"))

    def test_refusals(self):
        a, _b, _c = self.uids
        g = self.call("POST", "/api/gw/ugroups", {"name": "Семья", "users": [a]})["ugroup"]
        cases = [("POST", "/api/gw/ugroups", {"name": "Дом", "paused": True}, None, (400, "field")),
                 ("POST", "/api/gw/ugroups", {"name": "Дом", "users": "u-1"}, None, (400, "field")),
                 ("POST", "/api/gw/ugroups", {"name": "Дом‮"}, None, (400, None)),
                 ("POST", "/api/gw/ugroups", {"name": "семья"}, None, (400, "ugroup_name_taken")),
                 ("POST", "/api/gw/ugroups", {"name": "Дом", "users": ["u-00000000"]}, None, (400, "ugroup_no_user")),
                 ("POST", "/api/gw/ugroups", {"name": "Дом", "confirm_not_rf": True}, None, (400, None)),
                 ("POST", "/api/gw/ugroups", {"name": "Дом", "direct_ok": "yes"}, None, (400, None)),
                 ("PUT", "/api/gw/ugroups/" + g["id"], {"name": "Дом"}, None, (400, "ver_required")),
                 ("PUT", "/api/gw/ugroups/" + g["id"], {"ver": g["ver"]}, None, (400, None)),
                 ("PUT", "/api/gw/ugroups/" + g["id"], {"ver": g["ver"], "note": "x"}, None, (400, "field")),
                 ("DELETE", "/api/gw/ugroups/" + g["id"], None, None, (400, "ver_required"))]
        for method, path, body, query, want in cases:
            e = self.refused(method, path, body, query)
            got = (e.status, e.code if want[1] is not None else None)
            self.assertEqual(got, want, (method, body))
        self.assertEqual([x["name"] for x in self.call("GET", "/api/gw/ugroups")["items"]], ["Семья"])

    def test_the_consent_and_direct_ok_are_taken(self):
        """The fields of the contract are taken (``rf`` reaches ``ops._change``; ``direct_ok`` is a bool)."""
        a, _b, _c = self.uids
        got = self.call("POST", "/api/gw/ugroups", {"name": "Семья", "users": [a], "confirm_not_rf": True,
                                                     "orgs": ["Meta"], "direct_ok": True})
        self.assertEqual(got["ugroup"]["users"], [a])
        self.assertEqual(got["warnings"], [])


if __name__ == "__main__":
    unittest.main()
