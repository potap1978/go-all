"""3.3.7.17 Ш4 — тело подписки по адресам выдачи (k3/handoff/SPEC-R4-mip-2026-11-02.md §4.2–4.5, §4.7, §7 «Ш4»;
договор k3/handoff/briefs/CONTRACT-3317-give.md §3.2, §11).

Что проверяется (★ — падает без правки Ш4):
* без рецепта и новых полей — тело байт в байт как у ``build_sub_doc`` dev-16 (75229ee3, ``git show``) над теми же
  настоящими адаптерами: без IPv6, с IPv6 состояния 3.3.7.15 (двойники), с рецептом из строк «как выдача»;
* ★ микс A, B: «Мама» — B, «Папа» — A, имена прежние; Hysteria2 с маской и AmneziaWG «программа» — на адресе для
  клиентов (``route_only``, §3.8);
* ★ режим ``all``: вид × адрес по номерам, « · адрес N», адрес для клиентов — без добавки, IPv6 после;
* ★ рецепт [vless@n:2, wg@main] — порядок и имена; ★ B выключен — строка ``n:2`` на адресе по выдаче, ``addr_off``,
  журнал раз в сутки при двух заборах;
* ★ ``v6 = off`` у группы — у её пользователей двойников нет; ``on`` у устройства при ``off`` сервера — только у него;
* ★ VLESS TLS — двойника нет, причина ``tls_name`` (имена адресов — Ш6, вынесен);
* ★ закрепление IPv6 у устройства — строка IPv6 первой, IPv4 после, двойников нет;
* ★ повторы (REV З-1): [vless@main, vless@n:2] при B = адрес 2 — одна строка, у второй ``same_line``; двойники — один;
  ``amneziawg://`` одного .conf с разными именами — один;
* ★ ``lines_max``; ★ строка ``all`` при ``v6 = off`` — только IPv4; ★ one → all — имя строки адреса для клиентов то же;
* ★ счётчик: ``state.load`` и кэш адресов — не больше одного раза на сборку (3 устройства × ``all`` × 4 адреса);
* ★ ``sub_plan``: ``addr`` у строк, ``n``/``addr``/``same``/``notes`` у строк рецепта; ни ссылок, ни uuid, ни ключей;
* ★ ``sub_seen.json``: пишет забор по ссылке, не ``sub_plan``; 0600, без токена и адреса запроса; не чаще 10 мин;
  ``users_on``, ``stats`` («Забрали новое»); ★ «закреплён у N устройств» считает и строки рецептов ``n:N``;
* EN: « · address N» на языке сервера.

Адреса документации (192.0.2.0/24, 2001:db8::/32) — публичные подменой ``is_public4`` / ``is_public6``, как в
tests/test_3317_give.py."""

import ast
import base64
import json
import os
import re
import stat
import subprocess
import unittest
import urllib.parse
from unittest import mock

from kaskad import state
from kaskad.errors import KaskadError
from kaskad.gw import addresses as A
from kaskad.gw import cfg, give, mip, model, ops, registry, subseen, ugroups
from kaskad.panel import userpage
from tests.test_3316_sub_recipe import RecipeCase, rec
from tests.test_3317_give import HA, HB, HC, cache, doc_public
from tests.test_r15_addr6 import REPO
from tests.test_r15_sub6 import X6, conf_of, name_of
from tests.test_usersub import UID1, SubCase

REV16 = "75229ee3"                                   # dev-16, the candidate 3.3.7.16
Y6 = "2001:db8:10::7"
U1, U2 = "u-00000001", "u-00000002"                  # «Мама» — B by the mix, «Папа» — A (HRW over [HA, HB], checked)
OLD_FNS = ("build_sub_doc", "_usable", "_default_kinds", "_lines4", "_why_text", "_say_empty", "_sub_plan", "_links_of",
           "_six", "_pairs6", "_lines6", "_lines6_of", "_issue6", "_conf_lines", "_conf_line", "_conf_title",
           "amneziawg_link", "_sub_kinds_of", "_sub_conf_kinds_of", "_sub_devices")


def old_build_sub_doc():
    """``build_sub_doc`` of dev-16 with every helper it calls (``git show``) over this module's adapters, ``ops`` and
    ``state`` — the reference of «без новых полей — байт в байт». SkipTest without git or the commit."""
    try:
        src = subprocess.run(["git", "-C", REPO, "show", REV16 + ":lib/kaskad/panel/userpage.py"], capture_output=True,
                             text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if src.returncode != 0:
        raise unittest.SkipTest("no commit %s" % REV16)
    fns = [n for n in ast.parse(src.stdout).body if isinstance(n, ast.FunctionDef) and n.name in OLD_FNS]
    assert sorted(f.name for f in fns) == sorted(OLD_FNS), [f.name for f in fns]
    ns = dict(userpage.__dict__)
    exec(compile(ast.Module(body=fns, type_ignores=[]), "<3.3.7.16 userpage>", "exec"), ns)
    return ns["build_sub_doc"]


def where(line):
    """The address a line names: ``@<host>:`` of a link, ``Endpoint`` of the .conf of an ``amneziawg://``."""
    if line.startswith("amneziawg://"):
        return re.search(r"(?m)^Endpoint = (.+):\d+$", conf_of(line)[0]).group(1)
    return re.search(r"@([^@/?#]+):\d+", line).group(1)


def name(line):
    return conf_of(line)[1] if line.startswith("amneziawg://") else name_of(line)


def scheme(line):
    return line.split("://")[0]


class ReferenceTest(RecipeCase):
    """No new field — the body of dev-16 byte for byte (the real VLESS Reality, Hysteria2, WireGuard; AmneziaWG 2.0)."""

    def compare(self):
        old = old_build_sub_doc()
        user = self.user()
        now = userpage.build_sub_doc(user, self.w.runner)
        was = old(user, self.w.runner)
        self.assertEqual((now["links"], now["title"]), (was["links"], was["title"]))
        return now["links"]

    def test_no_ipv6_ipv6_of_3_3_7_15_and_a_recipe_of_main_rows(self):
        self.assertEqual(len(self.compare()), 6)
        rc, _, err = self.give6(X6, "--yes")                       # the state of 3.3.7.15: give.items [X6]
        self.assertEqual(rc, 0, err)
        self.assertIsNone(state.load()["gateway"]["addresses"].get("give", {}).get("mode"))
        links = self.compare()
        self.assertEqual(len([l for l in links if X6 in where(l)]), 6)            # a twin of every line
        self.own(rec("hy2", "vless", "wg"))                         # a recipe of 3.3.7.16: «как выдача» only
        links = self.compare()
        self.assertEqual([scheme(l) for l in links][:4], ["hysteria2", "vless", "amneziawg", "vless"])


class AddrCase(RecipeCase):
    """«Мама» (U1): «Телефон» (VLESS Reality, Hysteria2 with the mask, WireGuard, AmneziaWG 2.0 «программа») and
    «Ноутбук» (VLESS, WireGuard); «Папа» (U2): «Планшет» (VLESS, WireGuard). The address for devices A, B on eth0,
    X6 and Y6 (the source of the IPv6 route — X6); the give «mix» [A 1, B 2, X6 3]."""

    def setUp(self):
        super().setUp()
        doc_public(self)
        self.ok("gw", "user", "add", "Папа")
        rc, doc, err = self.run_json("gw", "device", "add", "Папа", "Планшет", "--platform", "android", "--access",
                                     "vless,wg")
        self.assertEqual(rc, 0, err)
        self.dev3 = doc["device"]["id"]
        self.ok("gw", "apply")

        def ids(st):
            new = {self.uid: U1}
            for u in st["gateway"]["users"]:
                if u["name"] == "Папа":
                    new[u["id"]] = U2
            for u in st["gateway"]["users"]:
                u["id"] = new.get(u["id"], u["id"])
            for d in st["gateway"]["devices"]:
                d["user"] = new.get(d["user"], d["user"])
            st["gateway"]["host"] = HA
            st["gateway"]["addresses"] = {
                "give": {"items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}, {"ip": X6, "n": 3}]},
                "nums": {"next": 5, "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}, {"ip": X6, "n": 3},
                                              {"ip": HC, "n": 4}]}}
        self.edit_state(ids)
        self.uid = U1
        m = cache(v4=(HA, HB, HC), v6=(X6, Y6), route=HA)
        m["route6"] = {"dev": "eth0", "src": X6}
        A.save_cache(m)
        p = give.pool(state.load(), A.load_cache())
        self.assertEqual([give.user4(p, "mix", u)["ip"] for u in (U1, U2)], [HB, HA])
        userpage._FALLBACK_SAID.clear()
        userpage._EMPTY_SAID.clear()

    def addr(self, **kw):
        self.edit_state(lambda st: st["gateway"]["addresses"].update(kw))

    def give_(self, **kw):
        self.edit_state(lambda st: st["gateway"]["addresses"]["give"].update(kw))

    def links(self, uid=U1):
        return userpage.build_sub_doc(model.find_user(state.load(), uid), self.w.runner)["links"]

    def plan(self, uid=U1):
        return userpage.sub_plan(uid, self.w.runner)

    def table(self, uid=U1):
        """[(scheme, address, name)] of the body."""
        return [(scheme(l), where(l), name(l)) for l in self.links(uid)]

    def base(self, uid=U1):
        """The names of the lines on the address for devices — mode «one» (the names of 3.3.7.16)."""
        keep = state.load()["gateway"]["addresses"]["give"].get("mode")
        self.give_(mode="one")
        out = [(s, n) for s, _w, n in self.table(uid) if "· IPv6" not in n]
        self.edit_state(lambda st: st["gateway"]["addresses"]["give"].pop("mode") if keep is None else
                        st["gateway"]["addresses"]["give"].update(mode=keep))
        return out


class MixTest(AddrCase):
    def test_each_user_on_his_address_the_names_as_before(self):
        base = self.base()
        t = self.table()
        ipv4 = [x for x in t if "· IPv6" not in x[2]]
        self.assertEqual([(s, n) for s, _w, n in ipv4], base)               # the names of 3.3.7.16, the order too
        self.assertEqual([(s, w) for s, w, _n in ipv4],
                         [("vless", HB), ("hysteria2", HA), ("vless", HB), ("amneziawg", HA), ("amneziawg", HB),
                          ("amneziawg", HB)])                               # Hy2 with the mask, AWG «программа» — A
        self.assertEqual([(s, w) for s, w, _n in self.table(U2)], [("vless", HA), ("amneziawg", HA),
                                                                   ("vless", "[%s]" % X6), ("amneziawg", "[%s]" % X6)])
        plan = self.plan()
        self.assertEqual([(l["addr"]["how"], l["addr"]["n"], l["addr"]["by"]) for l in plan["lines"]][:2],
                         [("main", 2, "mix"), ("main", 1, "host")])
        self.assertEqual(plan["lines"][1]["addr"]["why"], "route_only")    # it would be on B: the words say why
        self.assertEqual(plan["lines"][0]["addr"]["ip"], HB)
        self.assertEqual([l["addr"]["why"] for l in self.plan(U2)["lines"]], [None] * 4)   # on A anyway: no word


class AllTest(AddrCase):
    def test_every_address_by_number_then_ipv6(self):
        vless = [n for s, n in self.base() if s == "vless" and "Телефон" in n][0]
        self.give_(mode="all")
        t = self.table()
        tel = [x for x in t if "Телефон" in x[2]]
        self.assertEqual([(s, w) for s, w, _n in tel],
                         [("vless", HA), ("vless", HB), ("hysteria2", HA), ("amneziawg", HA), ("amneziawg", HA),
                          ("amneziawg", HB), ("vless", "[%s]" % X6), ("hysteria2", "[%s]" % X6),
                          ("amneziawg", "[%s]" % X6), ("amneziawg", "[%s]" % X6)])
        names = [n for _s, _w, n in tel]
        self.assertEqual(names[0], vless)                                   # the address for devices: no addition
        self.assertEqual(names[1], vless + " · адрес 2")
        self.assertEqual(names[6], vless + " · IPv6")
        self.assertEqual(len(set(names)), len(names))


class RecipeAddrTest(AddrCase):
    def test_the_order_and_the_names(self):
        base = dict(self.base(U2))
        self.edit_state(lambda st: model.find_user(st, U2).setdefault("cfg", {}).update(
            sub={"own": {"v": 1, "rows": [{"kind": "vless", "addr": "n:2"}, {"kind": "wg", "addr": "main"}]}}))
        t = self.table(U2)
        self.assertEqual([(s, w) for s, w, _n in t], [("vless", HB), ("amneziawg", HA), ("vless", "[%s]" % X6),
                                                      ("amneziawg", "[%s]" % X6)])
        self.assertEqual([n for _s, _w, n in t][:2], [base["vless"] + " · адрес 2", base["amneziawg"]])
        self.assertEqual([n for _s, _w, n in t][2], base["vless"] + " · IPv6")

    def test_an_address_not_given_the_given_one_and_the_journal_once_a_day(self):
        base = dict(self.base(U2))                                          # the names of 3.3.7.16
        self.edit_state(lambda st: model.find_user(st, U2).setdefault("cfg", {}).update(
            sub={"own": {"v": 1, "rows": [{"kind": "vless", "addr": "n:2"}]}}))
        self.addr(**{"in": {"*": [HA]}})                                    # B «не принимать»
        t = self.table(U2)
        self.assertEqual(t[0][:2], ("vless", HA))
        self.assertEqual(t[0][2], base["vless"])                            # on the given address: its name
        row = self.plan(U2)["devices"][0]["rows"][0]
        self.assertEqual((row["ok"], row["addr"], [x["why"] for x in row["notes"]]), (True, "n:2", ["addr_off"]))
        self.assertEqual(row["notes"][0]["text"], "адрес 2 не выдаётся — строка на адресе по выдаче")
        self.assertEqual(self.plan(U2)["lines"][0]["addr"]["why"], "addr_off")
        self.links(U2)
        self.links(U2)
        log = self.journal()
        self.assertEqual(log.count("строка 1 «VLESS · адрес 2» — адрес 2 не выдаётся"), 1, log[-2000:])


class EmptyHostTest(AddrCase):
    def test_no_address_for_devices_no_line_under_its_name(self):
        """REV-3317-Sh4 П-3: ``gateway.host`` empty, the mix gives «Мама» B — a row «vless host» gives no line on B under
        the words of the address for devices; the plan says why."""
        self.own({"v": 1, "rows": [{"kind": "vless", "addr": "host"}, {"kind": "wg", "addr": "main"}]})
        self.edit_state(lambda st: st["gateway"].update(host=""))
        plan = self.plan()
        rows = [r for x in plan["devices"] if x["id"] == self.dev for r in x["rows"]]
        self.assertEqual([(r["kind"], r["addr"], r["ok"]) for r in rows][0], ("vless", "host", False))
        self.assertTrue(rows[0]["why"])
        for line in plan["lines"]:
            if line["device"] == self.dev:
                self.assertNotEqual(line["addr"]["how"], "host", line)


class WhyTextsTest(unittest.TestCase):
    def test_every_reason_of_a_protocol_or_an_address_has_words(self):
        """REV-3317-Sh4 П-1: ``gw_sub.why.cert_host`` (and every reason of ``_PROTO_WHY`` / ``_N_WHY``) — words in RU
        and EN, not the key."""
        from kaskad.i18n import tr
        for why in sorted(set(userpage._PROTO_WHY + userpage._N_WHY)):
            for lang in ("ru", "en"):
                with self.subTest(why=why, lang=lang):
                    self.assertNotIn("gw_sub.why", tr("gw_sub.why." + why, lang, n=2))


class V6LevelsTest(AddrCase):
    def test_a_group_off_and_a_device_on_over_the_server_off(self):
        def grp(st):
            item, _ = ugroups.add(st, "Семья", users=[U1])
            cfg.put(st, "ugroup", item["id"], "addr", value={"v6": "off"})
        self.edit_state(grp)
        self.assertFalse([x for x in self.table(U1) if "[" in x[1]])        # the group: no twins
        self.assertTrue([x for x in self.table(U2) if "[" in x[1]])
        self.edit_state(lambda st: (st["gateway"]["addresses"]["give"].update(v6="off"),
                                    model.find_device(st, self.dev2).setdefault("cfg", {}).update(
                                        addr={"v6": "on"})))
        t = self.table(U1)
        six = [x for x in t if "[" in x[1]]
        self.assertTrue(six)
        self.assertTrue(all("Ноутбук" in n for _s, _w, n in six), six)     # only the device that says «on»
        self.assertFalse([x for x in self.table(U2) if "[" in x[1]])


class TlsTest(AddrCase):
    def test_vless_tls_no_twin_tls_name(self):
        vl = type(registry.get("vless"))
        seen = []
        real = ops.issue
        with mock.patch.object(vl, "security", lambda self_, st: "tls"), \
                mock.patch.object(vl, "domain", lambda self_, st: "example.com"), \
                mock.patch.object(ops, "issue", lambda *a, **kw: seen.append((kw.get("inbound"), kw.get("host")))
                                  or real(*a, **kw)):
            t = self.table(U1)
            plan = self.plan(U1)
            plan2 = self.plan(U2)
        # U1 would be on B: «VLESS TLS — только по имени» on its line; U2 is on A anyway — no word
        self.assertEqual([(l["addr"]["why"], l["addr"]["n"]) for l in plan["lines"] if l["kind"] == "vless"][:2],
                         [("tls_name", 1), ("tls_name", 1)])
        self.assertEqual([l["addr"]["why"] for l in plan2["lines"] if l["kind"] == "vless"], [None])
        self.assertFalse([x for x in t if x[0] == "vless" and "[" in x[1]])
        self.assertNotIn(("vless", X6), seen)
        self.assertEqual([x[1] for x in t if x[0] == "vless"], ["example.com", "example.com"])
        row = [r for r in plan["devices"][0]["rows"] if r["kind"] == "vless"][0]
        self.assertIn("tls_name", [x["why"] for x in row["notes"]])
        self.assertIn("VLESS TLS — только по имени: у адреса 3 нет имени в сертификате", [x["text"] for x in row["notes"]])


class Pin6Test(AddrCase):
    def test_the_pinned_ipv6_first_then_the_ipv4(self):
        self.edit_state(lambda st: model.find_device(st, self.dev).setdefault("cfg", {}).update(addr={"pin": "n:3"}))
        t = [x for x in self.table(U1) if "Телефон" in x[2]]
        self.assertEqual([(s, w) for s, w, _n in t],
                         [("vless", "[%s]" % X6), ("vless", HB), ("hysteria2", "[%s]" % X6), ("hysteria2", HA),
                          ("amneziawg", "[%s]" % X6), ("amneziawg", HA), ("amneziawg", "[%s]" % X6),
                          ("amneziawg", HB)])
        self.assertTrue(t[0][2].endswith(" · IPv6") and not t[1][2].endswith(" · IPv6"))
        lines = [l for l in self.plan(U1)["lines"] if l["device"] == self.dev]
        self.assertEqual([(l["addr"]["fam"], l["addr"]["by"]) for l in lines][:2], [(6, "pin"), (4, "mix")])


class RepeatTest(AddrCase):
    def test_one_line_one_twin_and_one_amneziawg(self):
        self.own({"v": 1, "rows": [{"kind": "vless"}, {"kind": "vless", "addr": "n:2"}, {"kind": "wg"},
                                   {"kind": "wg", "addr": "n:2"}]})          # U1 — B by the mix: B is address 2
        t = [x for x in self.table(U1) if "Телефон" in x[2]]
        self.assertEqual([(s, w) for s, w, _n in t], [("vless", HB), ("amneziawg", HB), ("vless", "[%s]" % X6),
                                                      ("amneziawg", "[%s]" % X6)])
        rows = self.plan(U1)["devices"][0]["rows"]
        self.assertEqual([(r["n"], r["addr"], r["ok"], r["why"], r["same"]) for r in rows],
                         [(1, "main", True, None, None), (2, "n:2", False, "same_line", 1),
                          (3, "main", True, None, None), (4, "n:2", False, "same_line", 3)])
        self.assertEqual(rows[1]["text"], "совпадает со строкой 1")

    def test_lines_max(self):
        self.give_(mode="all")
        with mock.patch.object(userpage, "LINES_MAX", 3):
            t = self.table(U1)
            plan = self.plan(U1)
        self.assertEqual(len([x for x in t if "Телефон" in x[2]]), 3)
        rows = plan["devices"][0]["rows"]
        self.assertTrue([r for r in rows if r["why"] == "lines_max"], rows)
        self.assertTrue([r for r in rows if "lines_max" in [x["why"] for x in r["notes"]]], rows)
        self.assertIn("у устройства больше 3 строк — остальные не вошли",
                      [x["text"] for r in rows for x in r["notes"]] + [r["text"] for r in rows])


class AllRowTest(AddrCase):
    def test_the_row_all_without_ipv6_when_off(self):
        self.own({"v": 1, "rows": [{"kind": "vless", "addr": "all"}]})
        t = [x for x in self.table(U1) if "Телефон" in x[2]]
        self.assertEqual([w for _s, w, _n in t], [HA, HB, "[%s]" % X6])
        self.assertTrue(t[2][2].endswith(" · адрес 3"))
        self.give_(v6="off")
        t = [x for x in self.table(U1) if "Телефон" in x[2]]
        self.assertEqual([w for _s, w, _n in t], [HA, HB])


class Ipv6RowTest(AddrCase):
    def test_a_row_of_an_ipv6_gets_no_twin(self):
        self.edit_state(lambda st: st["gateway"]["addresses"]["give"]["items"].append({"ip": Y6, "n": 5}))
        p = give.pool(state.load(), A.load_cache())
        mine = give.user6(p, U1)["ip"]
        other = Y6 if mine == X6 else X6
        n = give.num_of(state.load(), other)
        self.own({"v": 1, "rows": [{"kind": "vless", "addr": "n:%d" % n}]})
        t = [x for x in self.table(U1) if "Телефон" in x[2]]
        self.assertEqual([w for _s, w, _n in t], ["[%s]" % other])         # no twin on the user's own IPv6


class OneToAllTest(AddrCase):
    def test_the_line_of_the_address_for_devices_keeps_its_name(self):
        self.give_(mode="one")
        one = [l for l in self.links(U1) if l.startswith("vless://") and HA in l]
        self.give_(mode="all")
        both = [l for l in self.links(U1) if l.startswith("vless://")]
        self.assertTrue(set(one) <= set(both), (one, both))                 # the same line, byte for byte
        self.assertEqual([where(l) for l in both][:2], [HA, HB])


class CounterTest(AddrCase):
    def test_one_load_of_the_state_and_of_the_cache_a_build(self):
        for name_ in ("Ноутбук 2", "Ноутбук 3"):
            self.add_device(name=name_, platform="linux", access="vless,wg")
        self.ok("gw", "apply")
        self.edit_state(lambda st: st["gateway"]["addresses"]["give"].update(
            mode="all", items=[{"ip": HA, "n": 1}, {"ip": HB, "n": 2}, {"ip": HC, "n": 4}, {"ip": X6, "n": 3}]))
        user = model.find_user(state.load(), U1)
        loads = {"state": 0, "cache": 0}
        real_s, real_c = state.load, A.load_cache

        def cs(*a, **kw):
            loads["state"] += 1
            return real_s(*a, **kw)

        def cc(*a, **kw):
            loads["cache"] += 1
            return real_c(*a, **kw)
        with mock.patch.object(state, "load", cs), mock.patch.object(A, "load_cache", cc):
            links = userpage.build_sub_doc(user, self.w.runner)["links"]
        self.assertEqual(len([l for l in links if l.startswith("vless://")]), 4 * 4)       # 4 devices × A, B, C, X6
        self.assertLessEqual(loads["state"], 1, loads)
        self.assertLessEqual(loads["cache"], 1, loads)


class PlanTest(AddrCase):
    def test_addr_of_the_lines_and_no_secret(self):
        plan = self.plan(U1)
        text = json.dumps(plan, ensure_ascii=False)
        for bad in ("vless://", "hysteria2://", "amneziawg://", "PrivateKey", "[Interface]"):
            self.assertNotIn(bad, text)
        st = state.load()
        for line in self.links(U1):
            if line.startswith("vless://"):
                self.assertNotIn(line[len("vless://"):].split("@")[0], text)     # the uuid
        for l in plan["lines"]:
            self.assertEqual(sorted(l["addr"]), ["by", "fam", "host", "how", "ip", "n", "same", "why"])
        for d in plan["devices"]:
            for r in d["rows"]:
                self.assertTrue({"n", "addr", "same", "notes"} <= set(r), r)
        self.assertFalse(os.path.exists(subseen.path()))                    # a preview writes no fetch
        self.assertIsNone(model.find_user(st, U1).get("cfg"))

    def test_the_names_in_english(self):
        self.give_(mode="all")
        with mock.patch("kaskad.i18n.server_lang", return_value="en"):
            names = [name(l) for l in self.links(U1)]
        self.assertTrue([n for n in names if n.endswith(" · address 2")], names)


class SeenTest(AddrCase):
    def test_users_on_and_stats(self):
        st = state.load()
        sets = userpage.addr_sets(st, A.load_cache())
        self.assertEqual(sets[U1], {"n": [1, 2, 3], "host": True})          # B, X6; Hy2, AWG — the host (1)
        self.assertEqual(sets[U2], {"n": [1, 3], "host": True})
        for uid in (U1, U2):
            subseen.record(uid, sets[uid]["n"], sets[uid]["host"], now=1000)
        self.assertEqual(subseen.users_on(st, 2), [U1])
        self.assertEqual(subseen.users_on(st, 1), [U1, U2])                 # «host» — the address for devices is 1
        self.assertEqual(subseen.users_on(st, 9), [])
        got = subseen.stats(st, now=1000 + 3 * 86400)
        self.assertEqual((got["since"], got["fresh"], got["total"], got["stale"]), (1000, 2, 2, []))
        self.give_(mode="one")                                              # U1 moves from B to A
        got = subseen.stats(state.load(), now=1000 + 3 * 86400)
        self.assertEqual((got["fresh"], got["total"]), (1, 2))
        self.assertEqual(got["stale"], [{"id": U1, "name": "Мама", "days": 3}])
        self.assertEqual(give.block(state.load(), A.load_cache())["seen"]["total"], 2)
        mode = os.stat(subseen.path()).st_mode
        self.assertEqual(stat.S_IMODE(mode), 0o600)

    def seen_of(self, uid):
        doc = userpage.build_sub_doc(model.find_user(state.load(), uid), self.w.runner)
        return dict((k, v) for k, v in doc["seen"].items() if k != "users"), doc["links"]

    def test_a_recipe_left_without_rows_counts_the_default(self):
        """REV-3317-Sh4 С-1: a recipe of «Папа» of a protocol not granted (hy2), then of one off (awg1) — the body goes
        by the default (§2 п. 9: VLESS, WireGuard on A and the twin X6); ``addr_sets`` and the record of the fetch say
        so (as «Папа» without a recipe), the lock sees him on 1 and 3."""
        for kind in ("hy2", "awg1"):
            with self.subTest(kind=kind):
                self.edit_state(lambda st: model.find_user(st, U2).setdefault("cfg", {}).update(
                    sub={"own": {"v": 1, "rows": [{"kind": kind, "addr": "main"}]}}))
                st = state.load()
                self.assertIsNotNone(userpage._usable(st, model.get_device(st, self.dev3), kind))
                seen, links = self.seen_of(U2)
                self.assertEqual(sorted(set(where(l) for l in links)), sorted({HA, "[%s]" % X6}), links)
                self.assertEqual(userpage.addr_sets(st, A.load_cache())[U2], {"n": [1, 3], "host": True})
                self.assertEqual(seen, {"n": [1, 3], "host": True})
                subseen.record(U2, seen["n"], seen["host"], now=1000)
                self.assertIn(U2, subseen.users_on(state.load(), 1))
                self.assertIn(U2, subseen.users_on(state.load(), 3))

    def test_the_record_of_a_fetch_holds_the_addresses_of_the_body(self):
        """REV-3317-Sh4 С-1, the second way: the row of the recipe can be taken (VLESS «адрес 2») but its issue gives
        nothing — the body goes by the default on A; the record of the fetch holds A (1) as well."""
        self.edit_state(lambda st: model.find_user(st, U2).setdefault("cfg", {}).update(
            sub={"own": {"v": 1, "rows": [{"kind": "vless", "addr": "n:2"}]}}))
        real = ops.issue

        def issue(*a, **kw):
            if kw.get("inbound") == "vless":
                raise KaskadError("not ready")
            return real(*a, **kw)
        with mock.patch.object(ops, "issue", issue):
            seen, links = self.seen_of(U2)
        self.assertIn(HA, [where(l) for l in links])
        self.assertIn(1, seen["n"])
        self.assertTrue(seen["host"])
        subseen.record(U2, seen["n"], seen["host"], now=1000)
        self.assertIn(U2, subseen.users_on(state.load(), 1))

    def test_pinned_counts_the_rows_of_the_recipes(self):
        st = state.load()
        self.assertEqual(mip._pinned(st, A.load_cache(), 2), 0)
        self.own({"v": 1, "rows": [{"kind": "vless", "addr": "n:2"}]})
        self.edit_state(lambda st_: model.find_device(st_, self.dev).setdefault("cfg", {}).update(addr={"pin": "n:2"}))
        self.assertEqual(mip._pinned(state.load(), A.load_cache(), 2), 2)  # «Телефон» once (pin and row), «Ноутбук»


class SeenFetchTest(SubCase):
    """The fetch by the link writes ``sub_seen.json``; ``sub_plan`` does not; no token, no address of the request."""

    def test_the_fetch_writes_at_most_every_10_minutes(self):
        tok = self.sub_token()
        clock = [5000.0]
        with mock.patch.object(subseen.time, "time", lambda: clock[0]):
            self.links(self.sub(tok))
            raw = open(subseen.path(), encoding="utf-8").read()
            doc = json.loads(raw)
            self.assertEqual(doc, {UID1: {"at": 5000, "n": [], "host": True}})
            self.assertEqual(stat.S_IMODE(os.stat(subseen.path()).st_mode), 0o600)
            self.assertNotIn(tok, raw)
            self.assertNotIn("127.0.0.1", raw)
            clock[0] += 300
            self.links(self.sub(tok))
            self.assertEqual(json.loads(open(subseen.path(), encoding="utf-8").read())[UID1]["at"], 5000)
            clock[0] += 301
            self.links(self.sub(tok))
            self.assertEqual(json.loads(open(subseen.path(), encoding="utf-8").read())[UID1]["at"], 5601)
        os.unlink(subseen.path())
        userpage.sub_plan(UID1, self.w.runner)
        self.assertFalse(os.path.exists(subseen.path()))

    def test_gone_users_go_out_and_rubbish_is_skipped(self):
        os.makedirs(os.path.dirname(subseen.path()), exist_ok=True)
        with open(subseen.path(), "w", encoding="utf-8") as f:
            json.dump({"u-0000dead": {"at": 1, "n": [2], "host": False}, "x": {"at": 1}, UID1: "bad"}, f)
        self.assertEqual(subseen.load(), {"u-0000dead": {"at": 1, "n": [2], "host": False}})
        self.links(self.sub(self.sub_token()))
        self.assertEqual(sorted(json.loads(open(subseen.path(), encoding="utf-8").read())), [UID1])


if __name__ == "__main__":
    unittest.main()
