"""3.3.7.16 Ф2 — the levels of the path (handoff/SPEC-R2-3316-2026-10-30.md §2 пп. 3–4, §4 Ф2 «Тесты»;
handoff/briefs/CONTRACT-3316-cfg.md §2–§6): ``gw/cfg.py`` (the compile by the table of transitions, ``cfg_warn``,
``effective``, ``ver``, ``paths``, ``diff.block``, ``put``), the setters that drop the marks, the writers of the path
(``group_delete``, ``reassign_ru_via``, ``hand_over``, ``exit_del``, ``exit_move``), ``ops.cfg_set`` and the API
``/api/gw/cfg/…``, ``/api/gw/ugroups/<id>/paths``. The numbers in the names — the tests of SPEC Ф2 (1)–(24). On the code
of A1 every test here is red (no compile, no such function or route)."""

import ast
import copy
import json
import os
import random
import shutil
import subprocess
import unittest
from unittest import mock

from kaskad import paths, snapshot, state
from kaskad.errors import KaskadError
from kaskad.gw import cfg, model, ops, policy, policy_ops, rev, ugroups
from kaskad.panel import api as _api                                      # noqa: F401 — the routes of the panel
from kaskad.panel import routes, scheme
from kaskad.panel.routes import HttpError, Request
from tests.helpers import RootCase
from tests.test_rules_rf_consent import RfCase

G, G2, RU, RU2 = "g-0a0a0a", "g-0c0c0c", "g-0b0b0b", "g-0d0d0d"
T1, T2 = "t-000001", "t-000002"
UG1, UG2 = "ug-000001", "ug-000002"


def path(via="group:" + G, fail="block", rules="all_exit", ru_via="direct"):
    return {"route": {"via": via, "fail": fail}, "rules": rules, "ru_via": ru_via}


def world(n=3):
    """Users «П0»…, one device each; the policy: «main», the foreign groups G, G2 and the Russian ones RU, RU2."""
    st = state.empty()
    uids, dids = [], []
    for i in range(n):
        u = model.add_user(st, "П%d" % i)
        uids.append(u["id"])
        dids.append(model.add_device(st, u["id"], "Телефон %d" % i)["id"])
    doc = policy.default_doc("standard")
    doc["groups"] += [policy.default_group(G, "abroad", name="Европа"), policy.default_group(G2, "abroad", name="Азия"),
                      policy.default_group(RU, "ru", name="Дом"), policy.default_group(RU2, "ru", name="Дача")]
    st["gateway"]["exit_policy"] = doc
    return st, uids, dids


def group(st, gid, users, p=None, tpl=None, name=None):
    doc = st["gateway"].setdefault("ugroups", {"items": []})
    it = {"id": gid, "name": name or gid, "users": list(users)}
    if p is not None:
        it["path"] = p
    if tpl is not None:
        it["cfg"] = {"path": {"tpl": tpl}}
    doc["items"].append(it)
    return it


def tpl(st, tid, p, name=None, **more):
    doc = st["gateway"].setdefault("templates", {"items": []})
    it = {"id": tid, "name": name or tid, "sections": dict({"path": p} if p is not None else {}, **more)}
    doc["items"].append(it)
    return it


def user(st, uid):
    return model.find_user(st, uid)


def dev(st, did):
    return model.find_device(st, did)


def compiled(st, pool=None):
    notes = []
    cfg.compile(st, notes, pool if pool is not None else {})
    return notes


def journal():
    try:
        with open(paths.log(), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


class TableTest(unittest.TestCase):
    """(11) One test per row of the table of transitions (SPEC Ф2, REV З-1), field ``route`` and the pair ``ru``."""

    def setUp(self):
        self.st, self.u, self.d = world()

    def test_row_1_an_own_field_is_never_written(self):
        """(8) row 1: no mark, the field there — «своё», whatever the source."""
        model.set_route(user(self.st, self.u[0]), "direct", "block", st=self.st)
        model.set_profile(user(self.st, self.u[0]), "ru_direct")
        group(self.st, UG1, [self.u[0]], path(rules="all_exit"))
        before = copy.deepcopy(user(self.st, self.u[0]))
        self.assertEqual(compiled(self.st), [])
        self.assertEqual(user(self.st, self.u[0]), before)

    def test_row_1_what_the_readers_do_not_read_is_not_own(self):
        """REV-3316-a2 П-1: a route ``{}`` / ``""`` / of a broken type and ``rules`` not of the profiles fall through
        at the read — «как выше», not «своё»: the member takes the path of his group with the mark."""
        for junk_route, junk_rules in (({}, "xxx"), ("", 5), ({"via": ""}, ["all_exit"]), (7, {})):
            st, uids, dids = world()
            u = user(st, uids[0])
            u["route"], u["rules"] = junk_route, junk_rules
            group(st, UG1, [uids[0]], path())
            compiled(st)
            r = model.route_of(st, dev(st, dids[0]))
            self.assertEqual((r["via"], r["from"]), ("group:" + G, "user"), junk_route)
            self.assertEqual(u["cfg_src"]["route"]["src"], "ug:" + UG1)
            self.assertEqual((u["rules"], u["ru_via"], u["cfg_src"]["ru"]["src"]), ("all_exit", "direct", "ug:" + UG1))

    def test_row_2_no_field_no_source_nothing(self):
        group(self.st, UG1, [self.u[0]])                    # a group without a path
        before = copy.deepcopy(self.st)
        self.assertEqual(compiled(self.st), [])
        self.assertEqual(self.st, before)

    def test_row_3_the_source_written_with_its_mark(self):
        """(1) a member of a group with the path ``group:G``, nothing of his own: the device takes the path of the
        group, ``cfg_src.route.src = "ug:…"``."""
        group(self.st, UG1, [self.u[0]], path())
        self.assertEqual(compiled(self.st), [])
        u = user(self.st, self.u[0])
        self.assertEqual(u["route"], {"via": "group:" + G, "fail": "block"})
        self.assertEqual((u["rules"], u["ru_via"]), ("all_exit", "direct"))
        self.assertEqual(u["cfg_src"]["route"], {"src": "ug:" + UG1, "h": cfg._h(u["route"])})
        self.assertEqual(u["cfg_src"]["ru"], {"src": "ug:" + UG1, "h": cfg._h({"rules": "all_exit", "ru_via": "direct"})})
        r = model.route_of(self.st, dev(self.st, self.d[0]))
        self.assertEqual((r["via"], r["from"]), ("group:" + G, "user"))
        self.assertNotIn("cfg_src", user(self.st, self.u[1]))

    def test_row_4_the_pool_not_read_is_said(self):
        """REV-3316-a2 П-3: an exit outside the policy and the pool not readable — «блок» as ever, the reason
        ``pool_unreadable`` (not «выхода больше нет»), in ``cfg_warn`` and the journal line."""
        group(self.st, UG1, [self.u[0]], path(via="exit:e-00000000a2"))

        def no_pool():
            raise OSError("upstream.txt")
        notes = []
        cfg.compile(self.st, notes, no_pool)
        self.assertEqual(user(self.st, self.u[0])["route"], cfg.SAFE_ROUTE)
        self.assertEqual([(w["why"], w["ref"]) for w in self.st["gateway"]["cfg_warn"]],
                         [("pool_unreadable", "e-00000000a2")])
        self.assertTrue(any("не прочитан" in kw.get("why", "") for _k, kw in notes), notes)
        compiled(self.st, {"abroad": [], "ru": []})                  # read and not there — gone
        self.assertEqual([w["why"] for w in self.st["gateway"]["cfg_warn"]], ["no_exit"])

    def test_row_4_a_broken_source_gives_the_safe_value_and_a_warning(self):
        group(self.st, UG1, [self.u[0]], path(via="group:g-999999", ru_via="g-888888"))
        clock = iter("2026-11-01T00:00:%02dZ" % i for i in range(60))
        with mock.patch("kaskad.util.now_iso", lambda: next(clock)):
            notes = compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual(u["route"], {"via": "block", "fail": "block"})       # no leak: never «напрямую»
        self.assertEqual((u["rules"], u["ru_via"]), ("all_exit", "direct"))
        warn = self.st["gateway"]["cfg_warn"]
        self.assertEqual([(w["src"], w["field"], w["why"], w["ref"]) for w in warn],
                         [("ug:" + UG1, "route", "no_group", "g-999999"), ("ug:" + UG1, "ru", "no_group", "g-888888")])
        self.assertEqual([k for k, _kw in notes], ["gw_cfg.log.broken_route", "gw_cfg.log.broken_ru"])
        since = [w["since"] for w in warn]
        with mock.patch("kaskad.util.now_iso", lambda: next(clock)):
            self.assertEqual(compiled(self.st), [])            # the same broken source: no new line, ``since`` kept
        self.assertEqual([w["since"] for w in self.st["gateway"]["cfg_warn"]], since)

    def test_row_5_a_new_source_recomputes_the_marked_field(self):
        g = group(self.st, UG1, [self.u[0]], path())
        compiled(self.st)
        g["path"] = path(via="pool", fail="direct")             # the path of the group changed
        self.assertEqual(compiled(self.st), [])
        self.assertEqual(user(self.st, self.u[0])["route"], {"via": "pool", "fail": "direct"})
        tpl(self.st, T1, path(via="direct"), name="Свободно")
        g["cfg"] = {"path": {"tpl": T1}}                       # the group linked to a template: the source changes
        notes = compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual((u["route"]["via"], u["cfg_src"]["route"]["src"]), ("direct", "tpl:%s@ug:%s" % (T1, UG1)))
        self.assertEqual([k for k, _ in notes], ["gw_cfg.log.src_moved"])
        self.assertEqual(notes[0][1]["n"], 2)                  # both fields

    def test_row_5_a_source_broken_later_blocks(self):
        group(self.st, UG1, [self.u[0]], path(via="group:" + G2))
        compiled(self.st)
        self.st["gateway"]["exit_policy"]["groups"] = [x for x in self.st["gateway"]["exit_policy"]["groups"]
                                                       if x["id"] != G2]       # G2 gone by a hand edit, no reassign
        notes = compiled(self.st)
        self.assertEqual(user(self.st, self.u[0])["route"], cfg.SAFE_ROUTE)
        self.assertEqual([k for k, _ in notes], ["gw_cfg.log.broken_route"])

    def test_row_6_the_source_gone_the_field_goes(self):
        g = group(self.st, UG1, [self.u[0], self.u[1]], path())
        model.set_route(user(self.st, self.u[1]), "pool", "direct", st=self.st)     # his own: stays
        compiled(self.st)
        g["users"] = [self.u[1]]                               # П0 left the group
        notes = compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertIsNone(u["route"])
        self.assertNotIn("rules", u)
        self.assertNotIn("ru_via", u)
        self.assertNotIn("cfg_src", u)
        self.assertEqual(user(self.st, self.u[1])["route"], {"via": "pool", "fail": "direct"})
        self.assertEqual(notes, [("gw_cfg.log.src_gone", {"n": 2, "src": cfg._src_text(self.st, "ug:" + UG1)})])

    def test_row_7_a_mass_writer_moved_both(self):
        g = group(self.st, UG1, [self.u[0]], path())
        compiled(self.st)
        g["path"]["route"] = {"via": "group:" + G2, "fail": "block"}
        user(self.st, self.u[0])["route"] = {"via": "group:" + G2, "fail": "block"}
        self.assertEqual(compiled(self.st), [])
        u = user(self.st, self.u[0])
        self.assertEqual(u["cfg_src"]["route"], {"src": "ug:" + UG1, "h": cfg._h(u["route"])})

    def test_row_8_written_past_the_compile_is_own(self):
        """(4) an old version (no setter of 3.3.7.16) changed the field: «своё» + a journal line."""
        group(self.st, UG1, [self.u[0]], path())
        compiled(self.st)
        user(self.st, self.u[0])["route"] = {"via": "block", "fail": "block"}
        notes = compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual(u["route"], {"via": "block", "fail": "block"})
        self.assertNotIn("route", u["cfg_src"])
        self.assertIn("ru", u["cfg_src"])
        self.assertEqual(notes, [("gw_cfg.log.bypass_route", {"name": "П0", "id": self.u[0]})])

    def test_row_9_cleared_past_the_compile_is_as_above_again(self):
        group(self.st, UG1, [self.u[0]], path())
        compiled(self.st)
        user(self.st, self.u[0])["route"] = None              # «Как по умолчанию» of an old version
        notes = compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual(u["route"], {"via": "group:" + G, "fail": "block"})
        self.assertEqual(u["cfg_src"]["route"]["src"], "ug:" + UG1)
        self.assertEqual([k for k, _ in notes], ["gw_cfg.log.removed_route"])
        self.assertEqual(compiled(self.st), [])

    def test_the_pair_never_splits(self):
        """(13) one mark for ``rules`` + ``ru_via``: an old ``reassign_ru_via`` of the person only — both «своё»."""
        tpl(self.st, T1, path(rules="ru_direct", ru_via=RU))
        user(self.st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
        compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual((u["rules"], u["ru_via"], u["cfg_src"]["ru"]["src"]), ("ru_direct", RU, "tpl:" + T1))
        u["ru_via"] = RU2                                       # the old version moved only the person
        compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual((u["rules"], u["ru_via"]), ("ru_direct", RU2))
        self.assertNotIn("ru", u["cfg_src"])                  # both «своё» — no half of the pair stays marked
        self.assertIn("route", u["cfg_src"])

    def test_the_pair_one_field_left_is_own_the_other_as_above(self):
        group(self.st, UG1, [self.u[0]], path(rules="ru_direct", ru_via=RU))
        compiled(self.st)
        model.peek(self.st)["users"][0].pop("ru_via")          # an old «inherit» of «Российские сайты» only
        compiled(self.st)
        u = user(self.st, self.u[0])
        self.assertEqual((u.get("rules"), u.get("ru_via")), ("ru_direct", None))
        self.assertNotIn("ru", u["cfg_src"])

    def test_a_device_compiles_only_its_own_template(self):
        tpl(self.st, T1, path(via="pool", fail="direct"))
        dev(self.st, self.d[1])["cfg"] = {"path": {"tpl": T1}}
        group(self.st, UG1, [self.u[1]], path())
        compiled(self.st)
        d = dev(self.st, self.d[1])
        self.assertEqual((d["route"], d["cfg_src"]["route"]["src"]), ({"via": "pool", "fail": "direct"}, "tpl:" + T1))
        self.assertNotIn("cfg_src", dev(self.st, self.d[0]))   # «как выше»: the device reads its user (route_of)
        self.assertEqual(user(self.st, self.u[1])["cfg_src"]["route"]["src"], "ug:" + UG1)

    def test_a_template_of_the_user_wins_over_his_group(self):
        tpl(self.st, T1, path(via="direct"))
        group(self.st, UG1, [self.u[0]], path())
        user(self.st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
        compiled(self.st)
        self.assertEqual(user(self.st, self.u[0])["cfg_src"]["route"]["src"], "tpl:" + T1)

    def test_broken_templates(self):
        """(17) ``exit:<нет такого>`` -> block + ``cfg_warn``; no template, a section of another type — both fields."""
        tpl(self.st, T1, path(via="exit:e-00000000ff"))
        tpl(self.st, T2, "строка")
        user(self.st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
        user(self.st, self.u[1])["cfg"] = {"path": {"tpl": T2}}
        user(self.st, self.u[2])["cfg"] = {"path": {"tpl": "t-00dead"}}
        compiled(self.st)
        for uid in self.u:
            self.assertEqual(user(self.st, uid)["route"], cfg.SAFE_ROUTE, uid)
        why = dict(((w["src"], w["field"]), w["why"]) for w in self.st["gateway"]["cfg_warn"])
        self.assertEqual(why, {("tpl:" + T1, "route"): "no_exit", ("tpl:" + T2, "route"): "bad_section",
                               ("tpl:" + T2, "ru"): "bad_section", ("tpl:t-00dead", "route"): "no_tpl",
                               ("tpl:t-00dead", "ru"): "no_tpl"})

    def test_routes_into_russia_are_broken(self):
        group(self.st, UG1, [self.u[0]], path(via="group:" + RU))
        compiled(self.st)
        self.assertEqual(self.st["gateway"]["cfg_warn"][0]["why"], "ru_group")
        st, u, _d = world()
        tpl(st, T1, path(via="exit:e-00000000ab"))
        user(st, u[0])["cfg"] = {"path": {"tpl": T1}}
        compiled(st, pool={"abroad": [], "ru": ["e-00000000ab"]})
        self.assertEqual((user(st, u[0])["route"], st["gateway"]["cfg_warn"][0]["why"]), (cfg.SAFE_ROUTE, "ru_exit"))

    def test_soft_read_of_unknown_sections(self):
        """(18) a template with ``limits`` and ``rules`` of a later version compiles as without them."""
        st2 = copy.deepcopy(self.st)
        tpl(self.st, T1, path(), limits={"gb": 5}, rules=[{"x": 1}], note="заметка")
        tpl(st2, T1, path())
        for s in (self.st, st2):
            user(s, self.u[0])["cfg"] = {"path": {"tpl": T1}}
            compiled(s)
        self.assertEqual(user(self.st, self.u[0]), user(st2, self.u[0]))
        self.assertEqual(self.st["gateway"]["templates"]["items"][0]["sections"]["limits"], {"gb": 5})

    def test_setters_drop_the_mark(self):
        group(self.st, UG1, [self.u[0]], path(rules="ru_direct", ru_via=RU))
        compiled(self.st)
        u = user(self.st, self.u[0])
        model.set_route(u, "pool", "direct", st=self.st)
        self.assertEqual(sorted(u["cfg_src"]), ["ru"])
        model.set_ru_via(self.st, u, "direct")
        self.assertNotIn("cfg_src", u)
        compiled(self.st)
        self.assertEqual((u["route"]["via"], u["ru_via"]), ("pool", "direct"))     # «своё» now
        group_u1 = user(self.st, self.u[1])
        model.set_profile(group_u1, "all_exit")                 # no mark — nothing to drop, no key added
        self.assertNotIn("cfg_src", group_u1)

    def test_inherit_of_a_member_is_as_above(self):
        """The old window «Как по умолчанию» of a member of a group = «как выше» (SPEC Ф2 «Видит»): the setter drops the
        mark, the next compile gives him the path of the group again — no journal line."""
        group(self.st, UG1, [self.u[0]], path())
        compiled(self.st)
        model.set_route(user(self.st, self.u[0]), "direct", "block", st=self.st)
        compiled(self.st)
        model.set_route(user(self.st, self.u[0]), "inherit", st=self.st)
        self.assertEqual(compiled(self.st), [])
        self.assertEqual(user(self.st, self.u[0])["route"]["via"], "group:" + G)

    def test_no_keys_of_the_levels_byte_for_byte(self):
        """(2) a state without the new keys: the compile returns at once — the state (so nft, xray, dnsmasq and the
        subscription, which read only it) byte for byte; no pool read."""
        st, _u, _d = world()
        model.set_route(user(st, _u[0]), "direct", "direct", st=st)
        text = json.dumps(st, sort_keys=True)
        with mock.patch.object(rev, "pool_ids", side_effect=AssertionError("pool read")):
            self.assertIsNone(cfg.compile(st, [], None))
        self.assertEqual(json.dumps(st, sort_keys=True), text)
        group(st, UG1, [_u[1]])                                 # groups without a path: nothing more either
        text = json.dumps(st, sort_keys=True)
        cfg.compile(st, [], None)
        self.assertEqual(json.dumps(st, sort_keys=True), text)


class RandomStatesTest(unittest.TestCase):
    """(12), (5) random states (broken types, dangling references, hand edits): the compile never raises, the old
    fields take only values 3.3.7.15 accepts (``validate`` empty, ``parse_route`` reads every route), a second compile
    changes nothing. The old trees — ``tests/test_3316_cfg_rollback.py``."""

    VIAS = ("pool", "direct", "block", "group:" + G, "group:" + RU, "group:g-999999", "exit:e-00000000ab",
            "exit:e-00000000cd", "bad", None, 5)

    def rand_path(self, rnd):
        if rnd.random() < 0.1:
            return rnd.choice(["x", 3, None, [1], {}])
        p = {}
        if rnd.random() < 0.9:
            p["route"] = rnd.choice([{"via": rnd.choice(self.VIAS), "fail": rnd.choice(["block", "direct", "x"])},
                                     "pool", None])
        if rnd.random() < 0.9:
            p["rules"] = rnd.choice(["all_exit", "ru_direct", "inherit", "x", None])
        if rnd.random() < 0.9:
            p["ru_via"] = rnd.choice(["direct", RU, G, "g-888888", "inherit", "", None, 7])
        return p

    def rand_state(self, rnd):
        st, u, d = world(4)
        for _ in range(rnd.randint(0, 3)):
            tpl(st, rnd.choice([T1, T2, "t-00000x", "b-exits"]), self.rand_path(rnd), name=rnd.choice(["А", 5, None]))
        if rnd.random() < 0.1:
            st["gateway"]["templates"] = rnd.choice([[], "x", {"items": "x"}])
        for gi, gid in enumerate((UG1, UG2)):
            if rnd.random() < 0.7:
                group(st, gid, rnd.sample(u + ["u-00000000"], rnd.randint(0, 4)),
                      self.rand_path(rnd) if rnd.random() < 0.7 else None,
                      tpl=rnd.choice([None, T1, T2, "t-dead00", 5]))
        for o in model.peek(st)["users"] + model.peek(st)["devices"]:
            if rnd.random() < 0.4:
                o["cfg"] = rnd.choice([{"path": {"tpl": rnd.choice([T1, T2, "x"])}}, "x", {"path": 5}, {}])
            if rnd.random() < 0.3:
                o["cfg_src"] = rnd.choice([{"route": {"src": "ug:" + UG1, "h": "00000000"}}, "x",
                                           {"ru": {"src": "tpl:" + T1, "h": 5}}, {"route": "x"}])
            if rnd.random() < 0.3:
                o["route"] = rnd.choice([{"via": "pool", "fail": "block"}, {"via": "direct", "fail": "direct"}])
            if rnd.random() < 0.2:
                o["rules"] = rnd.choice(["all_exit", "ru_direct", "inherit"])
            if rnd.random() < 0.2:
                o["ru_via"] = rnd.choice(["direct", RU])
        if rnd.random() < 0.2:
            st["gateway"]["cfg_warn"] = rnd.choice(["x", [1, {"src": 5}], []])
        return st

    def test_total_valid_idempotent(self):
        rnd = random.Random(3316)
        for i in range(400):
            st = self.rand_state(rnd)
            notes = []
            cfg.compile(st, notes, {"abroad": ["e-00000000cd"], "ru": ["e-00000000ab"]})
            self.assertNotIn("gw_cfg.log.compile_failed", [k for k, _ in notes], i)
            self.assertEqual(model.validate(st), [], i)
            for o in model.peek(st)["users"] + model.peek(st)["devices"]:
                if o.get("route") is not None and cfg.acting_label(o, "route"):
                    model.parse_route(o["route"]["via"], o["route"]["fail"])
                if cfg.acting_label(o, "ru"):
                    self.assertIn(o["rules"], model.DEFAULT_PROFILES, i)
            again = copy.deepcopy(st)
            notes2 = []
            cfg.compile(again, notes2, {"abroad": ["e-00000000cd"], "ru": ["e-00000000ab"]})
            self.assertEqual(again, st, i)
            self.assertEqual(notes2, [], i)
            for d in model.peek(st)["devices"]:
                cfg.effective(st, "device", d, {})               # the read never raises either
            for g in ugroups.load(st):
                cfg.effective(st, "ugroup", g, {})
                self.assertIsNotNone(cfg.paths(st, g["id"], {}))


class EffectiveTest(unittest.TestCase):
    """CONTRACT §6.1: the field with its origin — own / tpl / ugroup / default, ``from`` near to far."""

    def setUp(self):
        self.st, self.u, self.d = world()

    def test_origins(self):
        tpl(self.st, T1, path(via="pool", fail="direct"), name="Семья")
        group(self.st, UG1, [self.u[0]], tpl=T1, name="Семья")
        group(self.st, UG2, [self.u[1]], path(via="direct"), name="Дети")
        model.set_route(dev(self.st, self.d[2]), "block", "block", st=self.st)
        compiled(self.st)
        e0 = cfg.effective(self.st, "device", dev(self.st, self.d[0]))["path"]
        self.assertEqual((e0["route"]["value"], e0["route"]["src"], e0["route"]["tpl"]),
                         ({"via": "pool", "fail": "direct"}, "tpl", {"id": T1, "name": "Семья"}))
        self.assertEqual(e0["route"]["from"], [{"level": "user", "id": self.u[0], "name": "П0"},
                                               {"level": "ugroup", "id": UG1, "name": "Семья"}])
        self.assertIsNone(e0["route"]["broken"])
        e1 = cfg.effective(self.st, "user", user(self.st, self.u[1]))["path"]["route"]
        self.assertEqual((e1["src"], [f["level"] for f in e1["from"]]), ("ugroup", ["user", "ugroup"]))
        e2 = cfg.effective(self.st, "device", dev(self.st, self.d[2]))["path"]
        self.assertEqual((e2["route"]["src"], e2["route"]["from"][0]["level"]), ("own", "device"))
        self.assertEqual((e2["ru"]["src"], e2["ru"]["from"][0]["level"]), ("default", "server"))
        eg = cfg.effective(self.st, "ugroup", ugroups.find(self.st, UG2))["path"]["route"]
        self.assertEqual((eg["src"], eg["value"]["via"]), ("own", "direct"))
        eg = cfg.effective(self.st, "ugroup", ugroups.find(self.st, UG1))["path"]["route"]
        self.assertEqual((eg["src"], eg["tpl"]["name"]), ("tpl", "Семья"))

    def test_broken_is_said(self):
        group(self.st, UG1, [self.u[0]], path(via="group:g-999999"), name="Семья")
        compiled(self.st)
        e = cfg.effective(self.st, "device", dev(self.st, self.d[0]))["path"]["route"]
        self.assertEqual((e["value"], e["src"], e["broken"]), (cfg.SAFE_ROUTE, "ugroup",
                                                               {"why": "no_group", "ref": "g-999999"}))
        row = cfg.ugroup_row(self.st, ugroups.find(self.st, UG1))
        self.assertEqual(row, {"path": {"src": "own", "tpl": None, "broken": True},
                               "sub": {"src": "default", "tpl": None, "broken": False}})

    def test_the_row_says_a_broken_subscription(self):
        """REV-3316-pull Н1, Н4: the list of groups has no ``value`` of the subscription — the row says a link that stops
        the chain (the template gone, no section ``sub``) by ``sub.broken``; a live template — not broken."""
        tpl(self.st, T1, None, name="Дом", sub={"v": 1, "rows": [{"kind": "vless"}]})
        tpl(self.st, T2, path(), name="Без подписки")
        rows = {}
        for gid, tid in ((UG1, T1), (UG2, T2), ("ug-000003", "t-0dead0")):
            g = group(self.st, gid, [], name=gid)
            g["cfg"] = {"sub": {"tpl": tid}}
            rows[gid] = cfg.ugroup_row(self.st, ugroups.find(self.st, gid))["sub"]
        self.assertEqual(rows[UG1], {"src": "tpl", "tpl": {"id": T1, "name": "Дом"}, "broken": False})
        self.assertEqual((rows[UG2]["src"], rows[UG2]["broken"]), ("tpl", True))           # no section «sub»
        self.assertEqual((rows["ug-000003"]["src"], rows["ug-000003"]["broken"]), ("tpl", True))   # the template is gone

    def test_paths_map(self):
        """(23) the map of the path of a group: each device of the members — two fields with the origin, no secrets."""
        st = self.st
        model.add_device(st, self.u[0], "Ноутбук")
        group(st, UG1, [self.u[0], self.u[1]], path(), name="Семья")
        compiled(st)
        doc = cfg.paths(st, UG1)
        self.assertEqual(doc["ver"], ugroups.ver(ugroups.find(st, UG1)))
        self.assertEqual(len(doc["devices"]), 3)
        for row in doc["devices"]:
            self.assertEqual(sorted(row), ["device", "route", "ru", "user"])
            for f in ("route", "ru"):
                self.assertEqual(sorted(row[f]), ["broken", "from", "src", "tpl", "value"])
                self.assertEqual(row[f]["src"], "ugroup")
        text = json.dumps(doc)
        for secret in ("private", "psk", "password", "uuid", "login"):
            self.assertNotIn(secret, text)
        self.assertIsNone(cfg.paths(st, "ug-999999"))

    def test_ver(self):
        u = user(self.st, self.u[0])
        v0 = cfg.ver(u, "path")
        self.assertEqual(cfg.ver(u, "sub"), policy_ops.ver_of({"cfg_sub": None}))
        model.set_route(u, "direct", st=self.st)
        self.assertNotEqual(cfg.ver(u, "path"), v0)
        self.assertEqual(cfg.level_ver("ugroup", {"id": UG1, "name": "x", "users": []}, "path"),
                         ugroups.ver({"id": UG1, "name": "x", "users": []}))


class DiffTest(unittest.TestCase):
    def test_block_lists_the_new_ones_only(self):
        st, u, d = world()
        group(st, UG1, [u[0]], path(via="group:" + G2))
        compiled(st)
        new = copy.deepcopy(st)
        new["gateway"]["exit_policy"]["groups"] = [x for x in new["gateway"]["exit_policy"]["groups"]
                                                   if x["id"] != G2]
        compiled(new)
        ch = cfg.diff(st, new)
        self.assertEqual([(x["device"]["id"], x["field"], x["src"], x["why"]) for x in ch["block"]],
                         [(d[0], "route", "ug:" + UG1, "no_group")])
        self.assertEqual(cfg.diff(new, copy.deepcopy(new))["block"], [])


class _Passes(list):
    """A list of devices that counts the passes over it (``model.peek`` keeps the same object)."""
    passes = 0

    def __iter__(self):
        self.passes += 1
        return super().__iter__()


class SpeedTest(unittest.TestCase):
    """REV-3316-a2 З-1: ``diff`` (with ``block``), ``paths`` and ``blocked_by_exit`` go once over the devices — an index
    of the users, the devices of a member, the groups read once (10 000 devices: ``diff`` 20,7 s and ``paths`` 121,7 s
    under the lock before). Two locks: the scans of the users are counted (``find_user`` — a few, not one per device;
    ``ugroups.load`` — once), and the time of 5000 devices — under 2 s (quadratic ``paths`` took ~10 s here)."""

    N = 5000

    def world(self):
        st = state.empty()
        g = st["gateway"]
        uids = ["u-%08x" % i for i in range(self.N)]
        g["users"] = [{"id": u, "name": "U%d" % i, "route": None, "enabled": True} for i, u in enumerate(uids)]
        g["devices"] = [{"id": "d-%08x" % i, "user": u, "name": "D%d" % i, "route": None, "enabled": True,
                         "access": []} for i, u in enumerate(uids)]
        doc = policy.default_doc("standard")
        doc["groups"].append(policy.default_group(G, "abroad", name="E"))
        g["exit_policy"] = doc
        group(st, UG1, uids, path(via="group:" + G))
        compiled(st)
        self.assertEqual(model.route_of(st, g["devices"][-1])["via"], "group:" + G)
        return st

    def counted(self, fn, *args):
        import time
        with mock.patch.object(model, "find_user", wraps=model.find_user) as fu, \
                mock.patch.object(ugroups, "load", wraps=ugroups.load) as ul:
            t = time.time()
            out = fn(*args)
            took = time.time() - t
        self.assertLess(fu.call_count, 10, fn.__name__)
        self.assertLessEqual(ul.call_count, 3, fn.__name__)
        self.assertLess(took, 2.0, fn.__name__)
        return out

    def test_diff_and_paths_are_linear(self):
        st = self.world()
        old = copy.deepcopy(st)
        st["gateway"]["ugroups"]["items"][0]["path"]["route"]["via"] = "group:" + G2   # no such group: all blocked
        compiled(st)
        d = self.counted(cfg.diff, old, st)
        self.assertEqual((len(d["path"]), len(d["block"])), (self.N, self.N))
        devs = _Passes(st["gateway"]["devices"])        # the passes over the devices: one, not one per member
        st["gateway"]["devices"] = devs
        m = self.counted(cfg.paths, st, UG1, {})
        self.assertEqual(len(m["devices"]), self.N)
        self.assertLessEqual(devs.passes, 2)

    def test_blocked_by_exit_is_linear(self):
        st = self.world()
        eid = "e-00000000a2"
        st["gateway"]["ugroups"]["items"][0]["path"]["route"]["via"] = "exit:" + eid
        roles = {"abroad": [eid], "ru": []}
        compiled(st, roles)
        with mock.patch.object(rev, "pool_ids", return_value=roles):
            rows = self.counted(cfg.blocked_by_exit, st, eid, "no_exit")
        self.assertEqual(len(rows), self.N)


PATH_KEYS = ("route", "rules", "ru_via")                # the fields of the path of a person or a device
ROUTE_KEYS = ("via", "fail")                             # inside a route
MUTATORS = ("update", "pop", "setdefault", "clear", "popitem")


def _key(node):
    """The constant string key of a subscript ``x["k"]`` or None."""
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
        return node.slice.value
    return None


def _targets(node):
    if isinstance(node, (ast.Tuple, ast.List)):
        for e in node.elts:
            yield from _targets(e)
    elif isinstance(node, ast.Starred):
        yield from _targets(node.value)
    else:
        yield node


def path_writes(tree, rel, out=None, func=None):
    """{(file, qualified function): {kinds}} of every write of the path in ``tree`` (REV-3316-a2 З-2): an assignment
    or ``del`` of ``x["route"|"rules"|"ru_via"]`` (tuple targets too), of ``x["via"|"fail"]`` (any name — a route held
    in a variable: ``*.via``; under ``["route"]`` — ``route.via``), ``x.pop|setdefault("<key>")``,
    ``x.update({"<key>": …})`` / ``x.update(<key>=…)``, and ``x["route"].update|pop|setdefault|clear|popitem(…)``.
    The function is qualified by its outer ones (``group_delete.mutate``): two nested ``mutate`` are two places."""
    out = {} if out is None else out

    def add(kind):
        out.setdefault((rel, func or "<module>"), set()).add(kind)

    def target(t):
        k = _key(t)
        if k in PATH_KEYS:
            add(k)
        elif k in ROUTE_KEYS:
            add(("route." if _key(t.value) == "route" else "*.") + k)
    for child in ast.iter_child_nodes(tree):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            name = getattr(child, "name", "<lambda>")
            path_writes(child, rel, out, (func + "." + name) if func else name)
            continue
        if isinstance(child, (ast.Assign, ast.Delete)):
            for t in child.targets:
                for x in _targets(t):
                    target(x)
        elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
            target(child.target)
        elif isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute):
            how, on = child.func.attr, child.func.value
            if how in MUTATORS and _key(on) in PATH_KEYS:
                add(_key(on) + "." + how)
            if how in ("pop", "setdefault") and child.args and isinstance(child.args[0], ast.Constant) and \
                    child.args[0].value in PATH_KEYS + ROUTE_KEYS:
                add(how + ":" + child.args[0].value)
            if how == "update":
                keys = [k.value for a in child.args if isinstance(a, ast.Dict) for k in a.keys
                        if isinstance(k, ast.Constant)] + [kw.arg for kw in child.keywords]
                for k in keys:
                    if k in PATH_KEYS + ROUTE_KEYS:
                        add("update:" + k)
        path_writes(child, rel, out, func)
    return out


class GuardTest(unittest.TestCase):
    """(22) the writers of the path in ALL of ``lib/kaskad`` (REV-3316-a2 З-2: the CLI, MCP, the backup, the menu too)
    — only in the listed functions (``path_writes``: assignments, ``del``, ``pop``/``setdefault``/``update``, nested
    ``["route"]["via"]``, a route in any variable). A new place — red: it must either go through the setters (they drop
    the mark) or move the sources first (SPEC Ф2 «Писатели пути») and be listed here with why."""

    ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "lib",
                        "kaskad")
    ALLOWED = {
        ("gw/model.py", "set_route"): "the setter (drops the mark)",
        ("gw/model.py", "set_profile"): "the setter (drops the mark)",
        ("gw/model.py", "set_ru_via"): "the setter (drops the mark)",
        ("gw/model.py", "reassign_ru_via"): "the sources first (cfg.retarget_ru_via), the compile renews the marks",
        ("gw/model.py", "set_rules_conf"): "gateway.rules — the node, not a person",
        ("gw/policy_ops.py", "_group_out.mutate"): "group_delete: the sources first (cfg.retarget_route)",
        ("gw/ops.py", "hand_over.move"): "hand_over: the sources first (_routes_to)",
        ("gw/cfg.py", "_write"): "the compile",
        ("gw/cfg.py", "_clear_own"): "PUT cfg: own values go (the compile fills them)",
        ("gw/cfg.py", "retarget_route"): "a source",
        ("gw/cfg.py", "retarget_ru_via"): "a source",
        ("gw/cfg.py", "_clear"): "the compile, row 6",
        ("gw/cfg.py", "_path_of_person"): "a dict of the answer (effective), not a person",
        # not a person or a device — the same keys of other documents:
        ("gw/model.py", "pin_default"): "gateway.rules of the node",
        ("gw/cli.py", "cmd_user_list"): "a row of the list printed",
        ("gw/cli.py", "cmd_device_list"): "a row of the list printed",
        ("gw/health.py", "snapshot"): "the rules of the health check",
        ("gw/health.py", "from_snapshot"): "the rules of the health check",
        ("gw/health.py", "_rules"): "the hits of the rules of the health check",
        ("gw/hostmon.py", "_start"): "the rules of the monitor of the host",
        ("gw/net.py", "routing_status"): "a view of the routing rules of the kernel",
        ("gw/ops.py", "status"): "the status of the rules of RoscomVPN",
        ("gw/policy.py", "_norm_group"): "the rules of a group of the exit policy",
        ("gw/policy_ops.py", "group_add.mutate"): "«fail» of a new group of the exit policy",
        ("gw/policy_ops.py", "layout_save.change"): "the level rules of a layout template (3.3.7.21), not a route",
        ("gw/xray.py", "_strip"): "the routing rules of the config of xray",
        ("gw/trace.py", "trace.finish"): "«via» of a line of the answer of the trace",
        ("gw/hostping.py", "_learn"): "«via» of a probe of the host (dns / ping)",
        ("gw/hostping.py", "_to_dns"): "«via» of a probe of the host",
        ("gw/hostping.py", "series"): "«via» of a probe of the host",
        ("backup.py", "_apply_gateway"): "gateway.rules of the node from a backup",
        ("backup.py", "collect"): "gateway.rules of the node in a backup",
        ("bot/proxy.py", "path"): "«via» of the answer about the proxy of the bot",
        ("mcp/seen.py", "_clean"): "the counter «fail» of a scan of the MCP",
        ("mcp/seen.py", "_resolve"): "the counter «fail» of a scan of the MCP",
        ("migrate/scan.py", "to_dict"): "the rules found by the scan of a migration",
        ("nft.py", "parse_live"): "the rules of the nft ruleset read",
        ("panel/api.py", "_inbound_rows"): "«fail» of a row of an inbound",
        ("panel/host.py", "speed_budget"): "«via» of the speed test of the host",
        ("panel/host.py", "speed_start"): "«via» of the speed test of the host",
        ("setup/link.py", "redeem"): "«via» of the answer of a link of the setup",
        ("ai/providers.py", "chat_completion"): "«via» of the answer of an AI provider call",
    }

    def found(self):
        out = {}
        for dirpath, _dirs, files in os.walk(self.ROOT):
            for fn in files:
                if not fn.endswith(".py"):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, self.ROOT).replace(os.sep, "/")
                with open(full, encoding="utf-8") as f:
                    path_writes(ast.parse(f.read()), rel, out)
        return out

    def test_only_the_listed_writers(self):
        found = self.found()
        extra = sorted(k for k in found if k not in self.ALLOWED)
        self.assertEqual(extra, [], "a new writer of the path — through the setters or listed with why")
        stale = sorted(k for k in self.ALLOWED if k not in found)
        self.assertEqual(stale, [], "a listed writer is gone — take it off the list")

    def test_a_planted_writer_is_caught(self):
        """The mutations of REV-3316-a2 З-2: each line planted into a function of ``gw/model.py`` is a new place."""
        plants = {
            "pop": 'u.pop("route")',
            "nested": 'x["route"]["via"] = "direct"',
            "fail_var": 'rt["fail"] = "direct"',
            "del": 'del x["rules"]',
            "update_dict": 'x.update({"route": r})',
            "update_kw": 'x.update(ru_via="direct")',
            "setdefault": 'x.setdefault("ru_via", "direct")',
            "inplace": 'x["route"].update(via="direct")',
            "tuple": 'a["route"], b = r, 1',
            "aug": 'x["rules"] += ""',
        }
        for name, line in plants.items():
            tree = ast.parse("def add_user(st, u, x, rt, r, a):\n    def mutate(new):\n        %s\n" % line)
            got = path_writes(tree, "gw/model.py")
            self.assertEqual(list(got), [("gw/model.py", "add_user.mutate")], name)
            self.assertNotIn(("gw/model.py", "add_user.mutate"), self.ALLOWED)
        # reading is no write
        tree = ast.parse('def f(x):\n    return x["route"]["via"], x.get("rules"), dict(x, route=None)\n')
        self.assertEqual(path_writes(tree, "gw/model.py"), {})


class OpsCase(RootCase):
    """The writes through ``ops._change`` on a node with the gateway off (nothing applied, the state saved)."""

    def setUp(self):
        super().setUp()
        st, self.u, self.d = world()
        state.save(st)
        snapshot.forget()

    def st(self):
        return state.load()

    def edit(self, fn):
        st = state.load()
        fn(st)
        state.save(st)


class ChangeTest(OpsCase):
    def test_check_sees_the_state_after_the_steps_of_the_model(self):
        """REV-3316-a1 П-4 (M24): ``check`` of ``_change`` sees the compiled path (the window «мимо выходов» counts
        what will be saved)."""
        self.edit(lambda st: group(st, UG1, [self.u[0]], path(via="direct")))
        seen = {}

        def check(old, new):
            seen["via"] = user(new, self.u[0])["route"]["via"]
        ops._change(None, lambda new, sec: None, check=check)
        self.assertEqual(seen["via"], "direct")

    def test_the_pool_is_read_once_per_write(self):
        """(24) two sources with exits the policy does not hold — one read of the pool for the whole compile."""
        def put(st):
            tpl(st, T1, path(via="exit:e-00000000a1"))
            tpl(st, T2, path(via="exit:e-00000000a2"))
            user(st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
            user(st, self.u[1])["cfg"] = {"path": {"tpl": T2}}
        self.edit(put)
        with mock.patch.object(rev, "pool_ids", return_value={"abroad": ["e-00000000a1"], "ru": []}) as m:
            ops.user_add(None, "Новый")
        self.assertEqual(m.call_count, 1)
        st = self.st()
        self.assertEqual(user(st, self.u[0])["route"]["via"], "exit:e-00000000a1")
        self.assertEqual(user(st, self.u[1])["route"], cfg.SAFE_ROUTE)              # not in the pool: gone
        self.assertEqual([w["why"] for w in st["gateway"]["cfg_warn"]], ["no_exit"])
        self.assertIn("выхода e-00000000a2 больше нет", journal())

    def test_a_refused_write_says_nothing(self):
        self.edit(lambda st: group(st, UG1, [self.u[0]], path(via="group:g-999999")))

        def boom(new, sec):
            raise KaskadError("нет")
        with self.assertRaises(KaskadError):
            ops._change(None, boom)
        self.assertNotIn("битая ссылка", journal())
        self.assertNotIn("cfg_warn", self.st()["gateway"])

    def test_delete_of_a_group_takes_only_its_values(self):
        """A1 «Что осталось»: the group goes — its members lose the values with its mark; an own value stays."""
        g = ops.ugroup_add(None, "Семья", [self.u[0], self.u[1]])["ugroup"]
        self.edit(lambda st: ugroups._raw(st, g["id"])[1].update(path=path(via="pool", fail="direct")))
        ops.user_route(None, self.u[1], "group:" + G2)
        st = self.st()
        self.assertEqual(user(st, self.u[0])["route"]["via"], "pool")
        self.assertEqual(user(st, self.u[1])["route"]["via"], "group:" + G2)        # his own: no mark
        res = ops.ugroup_delete(None, g["id"], want_ver=ugroups.ver(ugroups.find(st, g["id"])))
        st = self.st()
        self.assertIsNone(user(st, self.u[0])["route"])
        self.assertNotIn("cfg_src", user(st, self.u[0]))
        self.assertEqual(user(st, self.u[1])["route"]["via"], "group:" + G2)
        self.assertEqual(res["changes"]["path"][0]["device"]["id"], self.d[0])


class CfgSetTest(OpsCase):
    def test_value_tpl_inherit_for_a_user(self):
        u0 = self.u[0]
        v = cfg.ver(user(self.st(), u0), "path")
        res = ops.cfg_set(None, "user", u0, "path", value=path(via="group:" + G2), want_ver=v)
        self.assertEqual(res["path"]["route"]["src"], "own")
        self.edit(lambda st: tpl(st, T1, path(via="group:" + G), name="Семья"))
        res = ops.cfg_set(None, "user", u0, "path", tpl=T1, want_ver=res["ver"])
        st = self.st()
        self.assertEqual((user(st, u0)["route"]["via"], user(st, u0)["cfg"], res["path"]["route"]["src"]),
                         ("group:" + G, {"path": {"tpl": T1}}, "tpl"))
        res = ops.cfg_set(None, "user", u0, "path", inherit=True, want_ver=res["ver"])
        st = self.st()
        self.assertEqual((user(st, u0)["route"], user(st, u0).get("cfg"), user(st, u0).get("cfg_src")),
                         (None, None, None))
        self.assertEqual(res["path"]["route"]["src"], "default")
        # REV-3316-a2 П-6: «how» of the journal lines — in the language of the journal, the template by its name
        log = journal()
        for said in ("— своё значение", "— шаблон «Семья»", "— как выше"):
            self.assertIn(said, log)
        self.assertNotIn("— tpl t-", log)

    def test_value_drops_the_link_and_marks(self):
        self.edit(lambda st: (tpl(st, T1, path()), user(st, self.u[0]).update(cfg={"path": {"tpl": T1}})))
        ops.user_add(None, "x")
        st = self.st()
        ops.cfg_set(None, "user", self.u[0], "path", value=path(via="block"), want_ver=cfg.ver(user(st, self.u[0]),
                                                                                                 "path"))
        u = user(self.st(), self.u[0])
        self.assertEqual((u["route"]["via"], u.get("cfg"), u.get("cfg_src")), ("block", None, None))

    def test_a_group_of_users(self):
        g = ops.ugroup_add(None, "Семья", [self.u[0]])["ugroup"]
        res = ops.cfg_set(None, "ugroup", g["id"], "path", value=path(), want_ver=ugroups.ver(g))
        st = self.st()
        self.assertEqual(user(st, self.u[0])["cfg_src"]["route"]["src"], "ug:" + g["id"])
        self.assertEqual(res["changes"]["path"][0]["after"]["via"], "group:" + G)
        self.edit(lambda s: tpl(s, T1, path(via="direct"), name="Свободно"))
        res = ops.cfg_set(None, "ugroup", g["id"], "path", tpl=T1, want_ver=res["ver"], direct_ok=True)
        raw = ugroups._raw(self.st(), g["id"])[1]
        self.assertEqual((raw.get("path"), raw["cfg"]), (None, {"path": {"tpl": T1}}))
        self.assertEqual(user(self.st(), self.u[0])["cfg_src"]["route"]["src"], "tpl:%s@ug:%s" % (T1, g["id"]))
        ops.cfg_set(None, "ugroup", g["id"], "path", inherit=True, want_ver=res["ver"])
        raw = ugroups._raw(self.st(), g["id"])[1]
        self.assertNotIn("cfg", raw)
        self.assertIsNone(user(self.st(), self.u[0])["route"])

    def test_refusals(self):
        u0 = self.u[0]
        v = cfg.ver(user(self.st(), u0), "path")
        cases = [
            (dict(level="x", ref=u0, section="path", inherit=True), "field"),
            (dict(level="user", ref=u0, section="x", inherit=True), "field"),
            (dict(level="user", ref=u0, section="path"), "field"),
            (dict(level="user", ref=u0, section="path", inherit=True, tpl=T1), "field"),
            (dict(level="user", ref=u0, section="path", tpl="b-exits"), "field"),
            (dict(level="user", ref=u0, section="path", tpl=T1), "field"),                  # no such template
            (dict(level="user", ref=u0, section="path", value={"route": {"via": "pool"}}), "field"),
            (dict(level="user", ref=u0, section="path", value=dict(path(), extra=1)), "field"),
            (dict(level="user", ref=u0, section="path", value=path(ru_via="inherit")), "field"),
            (dict(level="device", ref=self.d[0], section="sub", value={"own": []}), "field"),   # Сн7
            (dict(level="user", ref="u-00000000", section="path", inherit=True), "gone"),
        ]
        before = self.st()
        for kw, key in cases:
            level, ref, section = kw.pop("level"), kw.pop("ref"), kw.pop("section")
            with self.assertRaises(policy_ops.Refused, msg=repr((level, section, kw))) as cm:
                ops.cfg_set(None, level, ref, section, **kw)
            self.assertEqual(cm.exception.key, key, (level, section, kw))
        with self.assertRaises(KaskadError):                    # a group of the policy that is not there
            ops.cfg_set(None, "user", u0, "path", value=path(via="group:g-999999"), want_ver=v)
        self.assertEqual(self.st(), before)

    def test_two_writers_one_ver_and_the_old_route_window(self):
        """(19) two ``PUT cfg`` with one ``ver`` — the second 409, the state of the first; the old ``PUT …/route``
        with the ``route_ver`` read before ``PUT cfg`` — 409."""
        u0 = self.u[0]
        st = self.st()
        v = cfg.ver(user(st, u0), "path")
        old_route_ver = policy_ops.route_ver(user(st, u0))
        ops.cfg_set(None, "user", u0, "path", value=path(via="group:" + G2), want_ver=v)
        with self.assertRaises(policy_ops.Refused) as cm:
            ops.cfg_set(None, "user", u0, "path", value=path(via="block"), want_ver=v)
        self.assertEqual((cm.exception.key, cm.exception.status), ("object_changed", 409))
        self.assertEqual(user(self.st(), u0)["route"]["via"], "group:" + G2)
        with self.assertRaises(policy_ops.Refused) as cm:
            policy_ops.set_route(None, "user", u0, "block", want_ver=old_route_ver)
        self.assertEqual(cm.exception.key, "object_changed")
        # and back: the old window writes, the ver of PUT cfg read before it is stale
        v = cfg.ver(user(self.st(), u0), "path")
        policy_ops.set_route(None, "user", u0, "block", want_ver=policy_ops.route_ver(user(self.st(), u0)))
        with self.assertRaises(policy_ops.Refused):
            ops.cfg_set(None, "user", u0, "path", inherit=True, want_ver=v)

    def test_the_old_route_window_answers_the_ver_after_the_compile(self):
        """``PUT …/route`` «Как по умолчанию» of a member: his route is the group's at once — the answered ``ver`` and
        object are of the saved state (the next write with that ``ver`` passes)."""
        g = ops.ugroup_add(None, "Семья", [self.u[0]])["ugroup"]
        ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="pool"), want_ver=ugroups.ver(g))
        u = user(self.st(), self.u[0])
        res = policy_ops.set_route(None, "user", self.u[0], "direct", want_ver=policy_ops.route_ver(u), direct_ok=True)
        res = policy_ops.set_route(None, "user", self.u[0], "inherit", want_ver=res["ver"])
        self.assertEqual(res["user"]["route"]["via"], "pool")
        self.assertEqual(res["ver"], policy_ops.route_ver(user(self.st(), self.u[0])))
        policy_ops.set_route(None, "user", self.u[0], "block", want_ver=res["ver"])

    def test_rf_consent(self):
        """(6), (20) «Российские сайты: напрямую» from a group on a node without the consent ⚠РФ — 409 ``rf_consent``,
        nothing written; with the tick and ``orgs`` — written."""
        def node(st):
            model.set_rules_conf(st, default="all_exit")
            st["gateway"].pop("rf_consent", None)
        self.edit(node)
        g = ops.ugroup_add(None, "Семья", [self.u[0]])["ugroup"]
        before = self.st()
        with self.assertRaises(KaskadError) as cm:
            ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="pool", rules="ru_direct"), want_ver=ugroups.ver(g))
        self.assertEqual(cm.exception.data["need"], "rf_consent")
        self.assertEqual(self.st(), before)
        orgs = cm.exception.data["orgs"]
        ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="pool", rules="ru_direct"), want_ver=ugroups.ver(g),
                    rf={"confirm": True, "via": "panel", "orgs": orgs})
        st = self.st()
        self.assertEqual(user(st, self.u[0])["rules"], "ru_direct")
        self.assertTrue(st["gateway"].get("rf_consent"))

    def test_direct_ok(self):
        """(21) a path «напрямую» — 409 ``direct_ok`` with the list; with ``direct_ok`` — written; all direct already —
        no 409."""
        g = ops.ugroup_add(None, "Семья", [self.u[0], self.u[1]])["ugroup"]
        with self.assertRaises(policy_ops.Refused) as cm:
            ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="direct"), want_ver=ugroups.ver(g))
        self.assertEqual(sorted(x["device"]["id"] for x in cm.exception.data["direct"]), sorted(self.d[:2]))
        res = ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="direct"), want_ver=ugroups.ver(g),
                          direct_ok=True)
        res = ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="direct", fail="direct"),
                          want_ver=res["ver"])
        self.assertEqual(res["changes"]["direct"], [])

    def test_dry_writes_nothing(self):
        g = ops.ugroup_add(None, "Семья", [self.u[0]])["ugroup"]
        before = self.st()
        res = ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="direct"), dry=True)
        self.assertEqual((res["dry"], res["ver"], len(res["changes"]["direct"])), (True, ugroups.ver(g), 1))
        self.assertEqual(self.st(), before)


class WritersTest(OpsCase):
    def labeled(self, uid):
        u = user(self.st(), uid)
        return dict((f, (u["cfg_src"][f]["src"], u["cfg_src"][f]["h"] == cfg._h(cfg._stored(u, f))))
                    for f in u.get("cfg_src") or {})

    def test_group_delete_moves_the_sources_first(self):
        """(7) a group of the policy deleted with ``reassign``: the template and the group of users move to the target
        with the people; the marks renewed, nobody «своё»."""
        def put(st):
            tpl(st, T1, path(via="group:" + G2))
            user(st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
            group(st, UG1, [self.u[1]], path(via="group:" + G2, fail="direct"))
        self.edit(put)
        ops.user_add(None, "x")
        res = policy_ops.group_delete(None, G2, reassign=G)
        self.assertEqual(sorted(res["refs"]["users"]), sorted(self.u[:2]))
        st = self.st()
        self.assertEqual(cfg.template(st, T1)["sections"]["path"]["route"]["via"], "group:" + G)
        self.assertEqual(ugroups.find(st, UG1)["path"]["route"], {"via": "group:" + G, "fail": "direct"})
        for uid, src in ((self.u[0], "tpl:" + T1), (self.u[1], "ug:" + UG1)):
            self.assertEqual(user(st, uid)["route"]["via"], "group:" + G)
            self.assertEqual(self.labeled(uid), {"route": (src, True), "ru": (src, True)})
        self.assertNotIn("cfg_warn", st["gateway"])

    def test_a_group_only_a_template_points_at_needs_reassign(self):
        """(15)"""
        self.edit(lambda st: tpl(st, T1, path(via="group:" + G2)))
        with self.assertRaises(policy_ops.Refused) as cm:
            policy_ops.group_delete(None, G2)
        self.assertEqual((cm.exception.key, cm.exception.data["refs"]["templates"]), ("need", [T1]))
        dry = policy_ops.group_delete(None, G2, reassign="direct", dry=True)
        self.assertEqual(dry["refs"], {"users": [], "devices": []})
        policy_ops.group_delete(None, G2, reassign="direct")
        self.assertEqual(cfg.template(self.st(), T1)["sections"]["path"]["route"]["via"], "direct")

    def test_the_pair_follows_a_russian_group_deleted(self):
        """(13) the template ``ru_direct + ru_via=RU``; RU deleted with ``reassign`` direct -> both fields from the
        template (row 7), the source moved."""
        def put(st):
            model.set_rules_conf(st, default="ru_direct")
            tpl(st, T1, path(via="pool", rules="ru_direct", ru_via=RU))
            user(st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
            st["gateway"]["rf_consent"] = {"at": "2026-11-01T00:00:00Z", "via": "panel", "orgs": ["meta", "fbk"]}
        self.edit(put)
        ops.user_add(None, "x")
        self.assertEqual(user(self.st(), self.u[0])["ru_via"], RU)
        policy_ops.group_delete(None, RU, reassign=RU2)
        st = self.st()
        self.assertEqual(cfg.template(st, T1)["sections"]["path"]["ru_via"], RU2)
        self.assertEqual((user(st, self.u[0])["rules"], user(st, self.u[0])["ru_via"]), ("ru_direct", RU2))
        self.assertEqual(self.labeled(self.u[0])["ru"], ("tpl:" + T1, True))

    def hand_over_world(self):
        def put(st):
            tpl(st, T1, path(via="exit:e-00000000a1", fail="direct"))
            user(st, self.u[0])["cfg"] = {"path": {"tpl": T1}}
            group(st, UG1, [self.u[1]], path(via="exit:e-00000000a1"))
        self.edit(put)
        with mock.patch.object(rev, "pool_ids", return_value={"abroad": ["e-00000000a1", "e-00000000a2"], "ru": []}):
            ops.user_add(None, "x")
        self.assertEqual(user(self.st(), self.u[0])["route"]["via"], "exit:e-00000000a1")

    def test_hand_over_without_a_runner(self):
        """(14) install.sh: the sources move with the people, no compile; the marks are renewed by the next write."""
        self.hand_over_world()
        with mock.patch("kaskad.gw.exits.pool", return_value=[]):
            n = ops.hand_over({"e-00000000a1": "e-00000000a2"})
        self.assertEqual(n, 4)                                  # the template, the group, two people
        st = self.st()
        self.assertEqual(cfg.template(st, T1)["sections"]["path"]["route"]["via"], "exit:e-00000000a2")
        self.assertEqual(user(st, self.u[0])["route"], {"via": "exit:e-00000000a2", "fail": "direct"})
        with mock.patch.object(rev, "pool_ids", return_value={"abroad": ["e-00000000a2"], "ru": []}):
            ops.user_add(None, "y")
        self.assertEqual(self.labeled(self.u[0])["route"], ("tpl:" + T1, True))       # row 7, not «своё»
        self.assertEqual(self.labeled(self.u[1])["route"], ("ug:" + UG1, True))

    def test_hand_over_with_a_runner(self):
        self.hand_over_world()

        class R:
            pass
        with mock.patch("kaskad.gw.exits.pool", return_value=[]), \
                mock.patch.object(rev, "pool_ids", return_value={"abroad": ["e-00000000a2"], "ru": []}):
            ops.hand_over({"e-00000000a1": "e-00000000a2"}, runner=R())
        st = self.st()
        self.assertEqual(ugroups.find(st, UG1)["path"]["route"]["via"], "exit:e-00000000a2")
        self.assertEqual(self.labeled(self.u[0])["route"], ("tpl:" + T1, True))
        self.assertNotIn("cfg_warn", st["gateway"])

    def test_only_a_source_on_the_exit_still_moves(self):
        """``_routes_to`` counts the sources: one template on ``exit:A`` and nobody else — it moves too."""
        self.edit(lambda st: tpl(st, T1, path(via="exit:e-00000000a1")))
        with mock.patch("kaskad.gw.exits.pool", return_value=[]):
            self.assertEqual(ops.hand_over({"e-00000000a1": "e-00000000a2"}), 1)
        self.assertEqual(cfg.template(self.st(), T1)["sections"]["path"]["route"]["via"], "exit:e-00000000a2")


class ApiTest(OpsCase):
    def call(self, method, path_, body=None, query=None):
        snapshot.forget()
        r, m = routes.find(method, path_)
        self.assertIsInstance(r, routes.Route, path_)
        resp = r.handler(Request(method, path_, query=query or {},
                                 body=json.dumps(body).encode() if body is not None else b"", match=m))
        return json.loads(resp.body)

    def refused(self, method, path_, body=None, query=None):
        with self.assertRaises(HttpError) as cm:
            self.call(method, path_, body, query)
        return cm.exception

    def test_cfg_cycle(self):
        u0 = self.u[0]
        doc = self.call("GET", "/api/gw/cfg/user/" + u0)
        self.assertEqual((doc["level"], doc["id"], doc["name"]), ("user", u0, "П0"))
        self.assertEqual(sorted(doc["path"]), ["route", "ru", "ver"])
        self.assertEqual(doc["path"]["route"]["src"], "default")
        self.assertEqual(sorted(doc["sub"]), ["from", "skipped", "src", "title", "tpl", "value", "ver"])
        d = self.call("PUT", "/api/gw/cfg/user/" + u0, {"section": "path", "value": path(via="pool")},
                      {"dry": "1"})
        self.assertEqual((d["dry"], d["ver"]), (True, doc["path"]["ver"]))
        res = self.call("PUT", "/api/gw/cfg/user/" + u0, {"section": "path", "value": path(via="pool"),
                                                          "ver": doc["path"]["ver"]})
        self.assertEqual((res["path"]["route"]["src"], res["ver"]), ("own", res["path"]["ver"]))
        self.assertIn("warnings", res)
        e = self.refused("PUT", "/api/gw/cfg/user/" + u0, {"section": "path", "inherit": True,
                                                           "ver": doc["path"]["ver"]})
        self.assertEqual((e.status, e.code), (409, "object_changed"))
        e = self.refused("PUT", "/api/gw/cfg/user/" + u0, {"section": "path", "inherit": True})
        self.assertEqual((e.status, e.code), (400, "ver_required"))
        for body in ({"section": "path", "inherit": True, "ver": "x", "mode": 1}, {"section": "x", "ver": "x"},
                     {"section": "path", "inherit": False, "ver": "x"}, {"section": "path", "tpl": 5, "ver": "x"}):
            e = self.refused("PUT", "/api/gw/cfg/user/" + u0, body)
            self.assertEqual((e.status, e.code), (400, "field"), body)
        e = self.refused("GET", "/api/gw/cfg/user/u-00000000")
        self.assertEqual((e.status, e.code), (404, "gone"))
        e = self.refused("GET", "/api/gw/cfg/device/" + u0)
        self.assertEqual((e.status, e.code), (404, "gone"))
        dd = self.call("GET", "/api/gw/cfg/device/" + self.d[0])
        self.assertEqual(dd["path"]["route"]["from"][0]["level"], "user")

    def test_group_rows_and_the_map(self):
        g = self.call("POST", "/api/gw/ugroups", {"name": "Семья", "users": [self.u[0]]})["ugroup"]
        self.assertEqual((g["path"], g["sub"]), ({"src": "default", "tpl": None, "broken": False},
                                                {"src": "default", "tpl": None, "broken": False}))
        self.call("PUT", "/api/gw/cfg/ugroup/" + g["id"], {"section": "path", "value": path(via="pool"),
                                                            "ver": g["ver"]})
        row = self.call("GET", "/api/gw/ugroups")["items"][0]
        self.assertEqual(row["path"], {"src": "own", "tpl": None, "broken": False})
        m = self.call("GET", "/api/gw/ugroups/%s/paths" % g["id"])
        self.assertEqual(m["ver"], row["ver"])
        self.assertEqual([(x["device"]["id"], x["route"]["src"]) for x in m["devices"]], [(self.d[0], "ugroup")])
        e = self.refused("GET", "/api/gw/ugroups/ug-999999/paths")
        self.assertEqual((e.status, e.code), (404, "gone"))

    def test_the_consent_reaches_the_change(self):
        """REV-3316-a1 З-1: ``confirm_not_rf`` + ``orgs`` of the bodies of the groups and of ``PUT cfg`` reach
        ``ops._change`` as ``rf`` (a mutation dropping it in the API makes this red)."""
        g = self.call("POST", "/api/gw/ugroups", {"name": "Семья"})["ugroup"]
        tick = {"confirm_not_rf": True, "orgs": ["meta"]}
        with mock.patch.object(ops, "_change", wraps=ops._change) as ch:
            g = self.call("POST", "/api/gw/ugroups", dict(tick, name="Дети", users=[self.u[0]]))["ugroup"]
            g = self.call("PUT", "/api/gw/ugroups/" + g["id"], dict(tick, users=[self.u[1]], ver=g["ver"]))["ugroup"]
            g2 = self.call("GET", "/api/gw/ugroups")["items"][0]
            self.call("PUT", "/api/gw/cfg/ugroup/" + g2["id"], dict(tick, section="path", value=path(via="pool"),
                                                                     ver=g2["ver"]))
            self.call("DELETE", "/api/gw/ugroups/" + g["id"], dict(tick, ver=g["ver"]))
        self.assertEqual(ch.call_count, 4)
        for c in ch.call_args_list:
            rf = c.kwargs["rf"]
            self.assertIs(rf["confirm"], True)
            self.assertEqual(rf["orgs"], ["meta"])

    def test_members_limit(self):
        """REV-3316-a1 П-4: more than 10 000 users in one body — 400 ``field``."""
        e = self.refused("POST", "/api/gw/ugroups", {"name": "Все", "users": ["u-%08x" % i for i in range(10001)]})
        self.assertEqual((e.status, e.code), (400, "field"))


class NormalizeFirstTest(OpsCase):
    def test_a_hand_edited_state_leaves_one_group(self):
        """REV-3316-a1 П-1: A=[u], B=[u, b] (a ``.kbk``, a hand edit; u acts in A): «убрать u из A» leaves him in no
        group — not in B."""
        a, b, _c = self.u
        self.edit(lambda st: st["gateway"].update(ugroups={"items": [
            {"id": UG1, "name": "Семья", "users": [a]}, {"id": UG2, "name": "Дети", "users": [a, b]}]}))
        g = ugroups.find(self.st(), UG1)
        res = ops.ugroup_update(None, UG1, users=[], want_ver=ugroups.ver(g))
        self.assertEqual(res["removed"], [a])
        self.assertIsNone(ugroups.group_of_user(self.st(), a))
        self.assertEqual(ugroups.find(self.st(), UG2)["users"], [b])
        self.assertIn("оставлен в «Семья»", journal())



from tests.fakes_gw import VLESS_A, write_pool                       # noqa: E402 — the world of the pool below only
from tests.gw.test_s1_ru_pool_ops import HOME, RuCase                # noqa: E402


class ExitsTest(RuCase):
    """(16) ``exit_move`` of the exit of a template into a Russian group and ``exit_del`` of it: the dry run, the 409
    ``confirm_role`` and the answer list ``block``; after the write the people of the template are in «блок» with
    ``cfg_warn``."""

    def setUp(self):
        super().setUp()
        from kaskad.gw import exits
        write_pool([VLESS_A])
        self.eid = exits.exit_id(VLESS_A)
        with state.transaction() as st:
            tpl(st, T1, path(via="exit:" + self.eid))
            for d in st["gateway"]["devices"]:
                d["route"] = None
            st["gateway"]["users"][0]["cfg"] = {"path": {"tpl": T1}}
            self.uid = st["gateway"]["users"][0]["id"]
            self.dids = sorted(d["id"] for d in st["gateway"]["devices"] if d["user"] == self.uid)
        ops.user_add(self.w.runner, "Новый")                    # a write: the compile
        self.assertEqual(user(state.load(), self.uid)["route"]["via"], "exit:" + self.eid)
        self.assertTrue(self.dids)

    def blocked(self, rows):
        return sorted(x["device"]["id"] for x in rows)

    def test_exit_move_into_russia(self):
        with self.assertRaises(policy_ops.Refused) as cm:
            policy_ops.exit_move(self.w.runner, self.eid, HOME)
        self.assertEqual(cm.exception.key, "confirm_role")
        self.assertEqual(self.blocked(cm.exception.data["block"]), self.dids)
        self.assertEqual({x["why"] for x in cm.exception.data["block"]}, {"ru_exit"})
        dry = policy_ops.exit_move(self.w.runner, self.eid, HOME, confirm_role=True, dry=True)
        self.assertEqual(self.blocked(dry["block"]), self.dids)
        self.assertEqual(user(state.load(), self.uid)["route"]["via"], "exit:" + self.eid)
        res = policy_ops.exit_move(self.w.runner, self.eid, HOME, confirm_role=True)
        self.assertEqual(self.blocked(res["block"]), self.dids)
        st = state.load()
        self.assertEqual(user(st, self.uid)["route"], cfg.SAFE_ROUTE)
        self.assertEqual([(w["src"], w["why"]) for w in st["gateway"]["cfg_warn"]], [("tpl:" + T1, "ru_exit")])

    def test_exit_del_without_a_copy(self):
        dry = ops.exit_del(self.w.runner, self.eid, dry=True)
        self.assertEqual(self.blocked(dry["block"]), self.dids)
        res = ops.exit_del(self.w.runner, self.eid)
        self.assertEqual(self.blocked(res.get("block") or []), self.dids)
        st = state.load()
        self.assertEqual(user(st, self.uid)["route"], cfg.SAFE_ROUTE)
        self.assertEqual([w["why"] for w in st["gateway"]["cfg_warn"]], ["no_exit"])



class OldWindowTest(OpsCase):
    """REV-3316-a2 С-1: «Как по умолчанию» of the old route window (``policy_ops.set_route`` «inherit», ``PUT
    /api/gw/users/<id>/route``) of a member of a group of users is «как выше» — the path of his group, not of the node;
    past the exits — only with ``direct_ok`` (CONTRACT §3 п. 2), the panel is told what «как выше» gives
    (``route_inherit``). On d1da8636 the write went «напрямую» silently — every test here is red there."""

    def member_of_a_direct_group(self):
        u0 = self.u[0]
        policy_ops.set_route(None, "user", u0, "pool", "block")            # his own: through the exits
        g = ops.ugroup_add(None, "Семья", [u0])["ugroup"]
        ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="direct"), want_ver=ugroups.ver(g), direct_ok=True)
        self.assertEqual(user(self.st(), u0)["route"], {"via": "pool", "fail": "block"})   # row 1: his own stays
        return u0

    def raw(self):
        with open(paths.state(), "rb") as f:
            return f.read()

    def test_inherit_of_a_member_past_the_exits_needs_direct_ok(self):
        u0 = self.member_of_a_direct_group()
        before = self.raw()
        dry = policy_ops.set_route(None, "user", u0, "inherit", dry=True)
        self.assertEqual([x["device"]["id"] for x in dry["direct"]], [self.d[0]])
        self.assertEqual(self.raw(), before)
        with self.assertRaises(policy_ops.Refused) as cm:
            policy_ops.set_route(None, "user", u0, "inherit")
        e = cm.exception
        self.assertEqual((e.key, e.status, e.data["need"]), ("direct_ok", 409, "direct_ok"))
        self.assertEqual([x["device"]["id"] for x in e.data["direct"]], [self.d[0]])
        self.assertEqual(self.raw(), before)                                 # nothing written
        self.assertNotIn("мимо выходов, подтверждено", journal())
        res = policy_ops.set_route(None, "user", u0, "inherit", direct_ok=True)
        st = self.st()
        self.assertEqual(res["user"]["route"]["via"], "direct")
        self.assertEqual(model.route_of(st, dev(st, self.d[0]))["via"], "direct")
        self.assertEqual(cfg.acting_label(user(st, u0), "route")["src"], "ug:" + ugroups.load(st)[0]["id"])
        self.assertIn("«как выше» ведёт мимо выходов, подтверждено (устройств: 1)", journal())

    def test_a_device_by_its_template(self):
        """A device whose own template goes «напрямую»: «Как у пользователя» is the template — 409 as well."""
        def link(st):
            tpl(st, T1, path(via="direct"), name="Напрямую")
            d = dev(st, self.d[1])
            d["route"] = {"via": "pool", "fail": "block"}
            d["cfg"] = {"path": {"tpl": T1}}
        self.edit(link)
        ops.user_add(None, "Новый")                                         # a write: the compile (row 1: own)
        self.assertEqual(dev(self.st(), self.d[1])["route"]["via"], "pool")
        with self.assertRaises(policy_ops.Refused) as cm:
            policy_ops.set_route(None, "device", self.d[1], "inherit")
        self.assertEqual(cm.exception.key, "direct_ok")
        res = policy_ops.set_route(None, "device", self.d[1], "inherit", direct_ok=True)
        self.assertEqual(res["device"]["route"]["via"], "direct")

    def test_an_own_choice_past_the_exits_needs_direct_ok_too(self):
        """Стенд T-3316 (решение координатора 03.11): an explicit «напрямую» over his own «через выходы» — 409
        ``direct_ok`` in the old window too (one rule with the CLI, MCP and the bot; the window asks before and sends
        ``direct_ok`` itself), nothing written; with it — written, the mark goes. «inherit» that changes nothing
        (the node's «напрямую», he went so already) — no 409."""
        policy_ops.set_route(None, "default", None, "direct", direct_ok=True)          # the node: consent (03.11)
        res = policy_ops.set_route(None, "user", self.u[1], "inherit")
        self.assertIsNone(res["user"]["route"])
        u0 = self.member_of_a_direct_group()
        before = self.raw()
        with self.assertRaises(KaskadError) as cm:
            policy_ops.set_route(None, "user", u0, "direct")
        self.assertEqual((cm.exception.key, cm.exception.data["need"]), ("direct_ok", "direct_ok"))
        self.assertEqual([x["device"]["id"] for x in cm.exception.data["direct"]], [self.d[0]])
        self.assertEqual(self.raw(), before)
        dry = policy_ops.set_route(None, "user", u0, "direct", dry=True)
        self.assertEqual([x["device"]["id"] for x in dry["direct"]], [self.d[0]])
        policy_ops.set_route(None, "user", u0, "direct", direct_ok=True)
        self.assertIsNone(cfg.acting_label(user(self.st(), u0), "route"))
        self.assertIn("свой маршрут ведёт мимо выходов, подтверждено (устройств: 1)", journal())
        # a group «через выходы»: «как выше» takes it without a question
        g = ugroups.load(self.st())[0]
        ops.cfg_set(None, "ugroup", g["id"], "path", value=path(via="pool"), want_ver=ugroups.ver(g))
        res = policy_ops.set_route(None, "user", u0, "inherit")
        self.assertEqual(res["user"]["route"], {"via": "pool", "fail": "block"})

    def test_route_ver_follows_the_source(self):
        """``route_ver`` — of ``route`` alone without a mark (every old ``ver`` stays), with the mark — and of it."""
        st = self.st()
        u = user(st, self.u[2])
        self.assertEqual(policy_ops.route_ver(u), policy_ops.ver_of({"route": u.get("route")}))
        a = {"route": {"via": "pool", "fail": "block"}, "cfg_src": {"route": {"src": "ug:ug-000001", "h": "x"}}}
        b = {"route": {"via": "pool", "fail": "block"}, "cfg_src": {"route": {"src": "ug:ug-000002", "h": "x"}}}
        self.assertNotEqual(policy_ops.route_ver(a), policy_ops.route_ver(b))
        self.assertEqual(policy_ops.route_ver({"route": None, "cfg_src": {"ru": {"src": "x", "h": "y"}}}),
                         policy_ops.ver_of({"route": None}))

    call = ApiTest.call

    def test_api_route_and_people(self):
        u0 = self.member_of_a_direct_group()
        api = self
        people = api.call("GET", "/api/gw/people")
        row = next(x for x in people["users"] if x["id"] == u0)
        inh = row["route_inherit"]
        self.assertEqual((inh["via"], inh["from"], inh["src_name"]), ("direct", "ugroup", "Семья"))
        other = next(x for x in people["users"] if x["id"] == self.u[1])
        self.assertEqual(other["route_inherit"]["from"], "default")
        d0 = next(x for x in people["devices"] if x["id"] == self.d[0])
        self.assertEqual((d0["route_inherit"]["via"], d0["route_inherit"]["from"]), ("pool", "user"))
        body = {"via": "inherit", "ver": row["route_ver"]}
        with self.assertRaises(HttpError) as cm:
            api.call("PUT", "/api/gw/users/%s/route" % u0, body)
        self.assertEqual((cm.exception.status, cm.exception.code), (409, "direct_ok"))
        self.assertEqual([x["device"]["id"] for x in cm.exception.data["direct"]], [self.d[0]])
        res = api.call("PUT", "/api/gw/users/%s/route" % u0, dict(body, direct_ok=True))
        self.assertEqual(res["user"]["route"]["via"], "direct")
        with self.assertRaises(HttpError) as cm:
            api.call("PUT", "/api/gw/users/%s/route" % u0, dict(body, direct_ok="yes"))
        self.assertEqual(cm.exception.status, 400)

    def test_the_panel_takes_what_inherit_gives(self):
        """The front (static): the user's window and the device card take ``route_inherit`` (``userInhNow`` /
        ``devInhNow``), not the node's default, and repeat a 409 ``direct_ok`` with the list (``directAgain``)."""
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "..", "lib", "kaskad", "panel", "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        win = js[js.index("function openUserRoute("):js.index("function openAddDevice(")]
        self.assertIn("const inh = userInhNow(u);", win)
        self.assertIn("confirmRoute(u.name, before, rt, inh, \"user\")", win)
        self.assertNotIn("confirmRoute(u.name, before, rt, defaultRouteNow()", win)
        self.assertIn("inheritLabel: inheritDefaultLabel(u)", win)
        self.assertIn("directAgain(e, () => send(true))", win)
        self.assertIn("direct_ok: true", win)
        card = js[js.index("// маршрут — только по кнопке «Применить»"):js.index("// профиль правил")]
        self.assertIn("const inh = devInhNow(d);", card)
        self.assertIn("confirmRoute(d.name, d.routeEff, rt, inh, \"device\")", card)
        self.assertIn("directAgain(e, () => send(true))", card)
        self.assertIn("routeInh: normRoute(u.route_inherit)", js)
        self.assertIn("routeInh: normRoute(d.route_inherit)", js)

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_the_summary_names_the_group_and_asks_direct_ok(self):
        """``routeSummary`` (the real function of app.js): «как выше» from a group «напрямую» — «Станет: напрямую (как у
        группы «Семья»)», ``leaks`` (the write goes with ``direct_ok``); the same path — no ``leaks``."""
        from tests import jsparts
        here = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(here, "..", "..", "lib", "kaskad", "panel", "static", "app.js"), encoding="utf-8") as f:
            js = f.read()
        script = """
const DASH = "—";
const t = (key, vars) => key + (vars ? " " + JSON.stringify(vars) : "");
const exitName = (id) => "Вена";
const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
const R = { people: { loaded: true, data: { viaFails: {} } } };
%s
%s
%s
%s
%s
const grp = { via: "direct", fail: "block", from: "ugroup", srcName: "Семья" };
const own = { via: "pool", fail: "block", from: "user" };
const a = routeSummary(own, { via: "inherit" }, grp, "user");
const b = routeSummary(grp, { via: "inherit" }, grp, "user");
const c = routeSummary(own, { via: "inherit" }, { via: "pool", fail: "direct", from: "tpl", srcName: "Т" }, "user");
console.log(JSON.stringify({ a: [a.list, a.leaks], b: [b.leaks, b.same], c: [c.list, c.leaks] }));
""" % ("\n".join(jsparts.const(js, n) for n in ("routeGroups", "routeGroupOf", "routeGroupLabel")),
       jsparts.function(js, "routeThrough"), jsparts.function(js, "effFail"), jsparts.function(js, "routeText"),
       jsparts.function(js, "routeSummary"))
        res = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace"))
        o = json.loads(res.stdout.decode("utf-8"))
        self.assertIn('route.from.ugroup {\\"name\\":\\"Семья\\"}', o["a"][0][1])          # «как у группы «Семья»»
        self.assertTrue(o["a"][1])
        self.assertEqual(o["b"], [False, True])
        self.assertIn('route.from.tpl {\\"name\\":\\"Т\\"}', o["c"][0][1])
        self.assertTrue(o["c"][1])                                           # «при отказе — напрямую» — тоже


class SchemeLevelsTest(RfCase):
    """REV-3316-a2 С-1, the scheme: «как выше» of a member of a group of users in the dry run is the path of his group —
    ``changes``/``affected`` show the move «напрямую» with the warning, the words name the group; a pair
    «Россия напрямую» from the group needs the tick ⚠РФ (``need``) already in the dry run."""

    def setUp(self):
        super().setUp()
        self.node(enabled=False)
        with state.transaction() as st:
            u2 = model.find_user(st, "u-00000002")             # «Дача»: her own route exit:… (row 1 — stays)
            group(st, UG1, [u2["id"]], path(via="direct"), name="Дачники")
            cfg.compile(st, [], {})
        self.assertEqual(model.find_user(state.load(), "u-00000002")["route"]["via"][:5], "exit:")

    def test_inherit_shows_the_group_and_the_leak(self):
        before = self.raw()
        doc = scheme.apply({"dry_run": True, "intents": [{"type": "route", "user": "u-00000002", "via": "inherit"}]})
        self.assertEqual(self.raw(), before)
        r = doc["results"][0]
        self.assertIn("как у группы «Дачники»", r["text"])
        self.assertIn("напрямую", r["text"])
        self.assertTrue(r["warnings"], r)
        aff = [a for a in doc["affected"] if a.get("device") == "d-00000002"]
        self.assertEqual([a.get("leak") for a in aff], ["always"])
        self.assertTrue(any("Роутер на даче" in w for w in doc["warnings"]), doc["warnings"])

    def test_a_pair_of_the_group_needs_the_tick(self):
        with state.transaction() as st:
            g = st["gateway"]["ugroups"]["items"][0]
            g["path"] = path(via="pool", rules="ru_direct")
            u2 = model.find_user(st, "u-00000002")
            model.set_profile(u2, "all_exit")                   # her own pair: «всё через выход», no ru_via
            u2.pop("ru_via", None)
            cfg.compile(st, [], {})
            st["gateway"].pop("rf_consent", None)
        self.assertEqual(model.find_user(state.load(), "u-00000002")["rules"], "all_exit")
        doc = scheme.apply({"dry_run": True, "intents": [{"type": "rules", "user": "u-00000002", "profile": "inherit"}]})
        self.assertEqual((doc["need"] or {}).get("need"), "rf_consent")


if __name__ == "__main__":
    unittest.main()
