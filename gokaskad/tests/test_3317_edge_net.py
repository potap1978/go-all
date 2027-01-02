"""3.3.7.17 Ш8 — учёт по адресам (k3/handoff/SPEC-IP2-2026-11-03.md §4.1, Р-29, Р-30, Р-36; тесты 1–9 ТЗ).

Что проверяется:
1. основной скрипт шлюза и файл загрузки (``nft.render_update``/``render_full``: ``update_lines``, ``_table_lines``,
   ``_table6_text``) — байт в байт с 1b0a4f6d при одном IPv4, при 1 IPv4 + 1 IPv6 (``give6``) и при двух IPv4
   (``tests/edge_net_side.py`` в обоих деревьях); ``edgenet.script`` при 1 + 1 — пусто, и круг не выполняет ни одной
   команды nft;
2. 2 IPv4 → ``gw_edge`` с ``counter``, без ``gw_edge6``; 1 IPv4 + 2 IPv6 → только ``gw_edge6``; диапазон прыжков —
   один элемент; выбор «Приём» и облачный NAT;
3. ``script`` по живому — только ``add/delete element``, нет ``flush set``; ничего не изменилось — ни одного ``nft -f``;
   2 → 1 — ``flush chain``, ``delete chain``, ``delete set``; после перезапуска сборщика (метка в /run) — тоже;
4. разбор ``nft -j`` — образцы (concat, interval, без ``counter``, пустой набор, мусор) → строки;
5. приросты: первый тик процесса — только база, следующий — разрыв; сброс счётчика; тик позже 3 × 120 с; полное
   применение (таблица пересоздана) — объекты вернулись, разрыв; облачный NAT: считаем по локальному, пишем публичный;
   «из России» — только когда правило стояло весь тик;
6. ``edge_ips.csv``: дописывание, срез > 15 суток не чаще раза в сутки, 0600, ссылка вместо файла — отказ; время строк
   = ``now`` ``edge.round`` (REV-Ш9 П-5) и история ``load_history`` = история круга; ``edge_day.json`` → ``page`` и
   ``gw addresses --json``;
7. правило «из России» — порядок выражений (REV П-1), обе формы ``gw_ru``, без списков — правила нет;
8. ``teardown_script`` с ``gw_edge``, ``gw_edge_ru``, цепочкой ``gw_edge`` и ``gw_dsnat`` (map) — их строки, цепочка до
   наборов; остальное (V6T, TT, основное) — прежнее;
9. отказ ``nft -f`` у ``ensure`` → строка журнала раз в час, круг без ошибки, основная таблица не тронута.

Адреса документации (192.0.2.0/24, 2001:db8::/32) публичные подменой ``is_public4``/``is_public6``."""

import collections
import contextlib
import copy
import ipaddress
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from kaskad import nft, paths, state, sysrun
from kaskad.gw import addresses as A
from kaskad.gw import collect, edge, edgenet, mip, net, registry
from kaskad.gw.inbounds.base import DummyInbound
from tests import test_mip_s34 as s34
from tests.fakes_gw import norm_ru_plain
from tests.fakes_nft import make_state
from tests.helpers import RootCase
from tests.test_3317_give import HA, HB, HC, X6, Y6, Z6, cache, doc_public

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV = "1b0a4f6d"                                     # dev-17 before IP-2 (SPEC-IP2 §3, REV П-6)
SIDE = "tests/edge_net_side.py"
NAT_LOCAL, NAT_PUB = "10.0.0.5", "192.0.2.40"
HOP = (20000, 20010)
T0 = 20000 * 86400 + 12 * 3600 + 7                   # a wall clock of the tests (noon UTC + 7 s)


# ── a small nft of the objects of the accounting ──────────────────────────────────────────────────────────────

class NftError(Exception):
    pass


_EL = re.compile(r"^(\S+) \. (tcp|udp) \. (\d+)(?:-(\d+))?$")
_LOOKUP = re.compile(r"((?:ip6? (?:saddr|daddr)|meta l4proto|th dport)(?: \. (?:ip6? (?:saddr|daddr)|meta l4proto|"
                     r"th dport))*) @(\w+)")
_RNG_RULE = re.compile(r"(ip6?) daddr (\S+) (tcp|udp) dport (\d+)-(\d+) counter")


class EdgeNft(object):
    """The statements ``gw/edgenet.py`` emits, as nft 1.0.6 takes them: a script is all-or-nothing; ``add`` of an
    existing table/chain/set with the same spec is a no-op (another spec — EEXIST); a set a rule looks up cannot be
    deleted (EBUSY), a chain with rules cannot be deleted (EBUSY, stricter than the kernel: flush first); a missing
    object or element — ENOENT; elements of one address and protocol must not overlap; ``flush set`` is refused (the
    accounting never flushes a set: the counters live in the elements). ``-j list chain|set`` print what nft prints:
    the chain with (type, hook, prio) and its rules, the set with ``elem`` [{"elem": {"val": {"concat": […]},
    "counter": {…}}}] (no ``counter`` in the spec — bare values)."""

    def __init__(self):
        self.t = collections.OrderedDict()           # "ip kaskad" -> {"chains": {}, "sets": {}}
        self.scripts = []                            # every ``nft -f`` (refused ones too)
        self.lists = []
        self.fail = None                             # the error of the next ``nft -f`` (it changes nothing)
        self.late = None                             # the error of the next ``nft -f`` that DID apply (killed late)
        self.refuse = None                           # every ``nft -f`` holding this text is refused (REV П-3)
        self.forbid_pipapo = False                   # True simulates Ubuntu 6.8.0-151 / 7.0.0-44 (no concat+interval)
        self._h = 0

    def __call__(self, argv, input):
        a = list(argv[1:])
        if a[:2] == ["-j", "list"] and len(a) == 6 and a[2] in ("chain", "set"):
            self.lists.append(" ".join(a[2:]))
            t = self.t.get("%s %s" % (a[3], a[4]))
            obj = (t or {}).get("chains" if a[2] == "chain" else "sets", {}).get(a[5])
            if obj is None:
                return 1, "", "Error: No such file or directory\nlist %s\n" % " ".join(a[2:])
            return 0, json.dumps(self._json(a[2], a[3], a[4], a[5], obj)), ""
        if a == ["-f", "-"]:
            self.scripts.append(input)
            if self.fail:
                err, self.fail = self.fail, None
                return 1, "", err
            if self.refuse and self.refuse in (input or ""):
                return 1, "", "/dev/stdin: Error: Could not process rule: Operation not supported\n"
            work = copy.deepcopy(self.t)
            try:
                for line in (input or "").splitlines():
                    if line.strip():
                        self._line(work, line.strip())
            except NftError as e:
                return 1, "", "/dev/stdin: Error: %s\n" % e
            self.t = work
            if self.late:
                err, self.late = self.late, None
                return 124, "", err
            return 0, "", ""
        return 1, "", "Error: syntax error: %r\n" % (argv,)

    # the objects
    def _table(self, work, ft, create=False):
        if ft not in work:
            if not create:
                raise NftError("No such file or directory: table %s" % ft)
            work[ft] = {"chains": collections.OrderedDict(), "sets": collections.OrderedDict()}
        return work[ft]

    def _hid(self):
        self._h += 1
        return self._h

    def _refs(self, t, name):
        return sum(1 for c in t["chains"].values() for r in c["rules"] if re.search(r"@%s\b" % re.escape(name), r))

    def _elem(self, s, text):
        m = _EL.match(text)
        if not m:
            raise NftError("syntax error in element %r" % text)
        ip = ipaddress.ip_address(m.group(1))
        if ("ipv6_addr" in s["spec"]) != (ip.version == 6):
            raise NftError("datatype mismatch: %s" % text)
        lo, hi = int(m.group(3)), int(m.group(4) or m.group(3))
        if lo > hi:
            raise NftError("bad range %s" % text)
        return (str(ip), m.group(2), lo, hi)

    def _line(self, work, line):
        m = re.match(r"^add table (ip6?) (\w+)$", line)
        if m:
            self._table(work, "%s %s" % m.groups(), True)
            return
        m = re.match(r"^add chain (ip6?) (\w+) (\w+) \{ (.+) \}$", line)
        if m:
            t = self._table(work, "%s %s" % m.groups()[:2])
            c = t["chains"].get(m.group(3))
            if c is not None and c["hook"] != m.group(4):
                raise NftError("File exists: chain %s" % m.group(3))
            if c is None:
                t["chains"][m.group(3)] = {"hook": m.group(4), "rules": [], "rcounters": {}, "handle": self._hid()}
            return
        m = re.match(r"^add set (ip6?) (\w+) (\w+) \{ (.+) \}$", line)
        if m:
            if self.forbid_pipapo and " . " in m.group(4) and "flags interval" in m.group(4):
                raise NftError("Could not process rule: Operation not supported")
            t = self._table(work, "%s %s" % m.groups()[:2])
            s = t["sets"].get(m.group(3))
            if s is not None and s["spec"] != m.group(4):
                raise NftError("File exists: set %s" % m.group(3))
            if s is None:
                t["sets"][m.group(3)] = {"spec": m.group(4), "elems": collections.OrderedDict(), "handle": self._hid()}
            return
        m = re.match(r"^(flush|delete) chain (ip6?) (\w+) (\w+)$", line)
        if m:
            t = self._table(work, "%s %s" % m.groups()[1:3])
            if m.group(4) not in t["chains"]:
                raise NftError("No such file or directory: chain %s" % m.group(4))
            if m.group(1) == "flush":
                t["chains"][m.group(4)]["rules"] = []
                t["chains"][m.group(4)]["rcounters"] = {}
            elif t["chains"][m.group(4)]["rules"]:
                raise NftError("Device or resource busy: chain %s has rules" % m.group(4))
            else:
                del t["chains"][m.group(4)]
            return
        m = re.match(r"^delete set (ip6?) (\w+) (\w+)$", line)
        if m:
            t = self._table(work, "%s %s" % m.groups()[:2])
            if m.group(3) not in t["sets"]:
                raise NftError("No such file or directory: set %s" % m.group(3))
            if self._refs(t, m.group(3)):
                raise NftError("Device or resource busy: set %s is used" % m.group(3))
            del t["sets"][m.group(3)]
            return
        m = re.match(r"^(add|delete) element (ip6?) (\w+) (\w+) \{ (.+) \}$", line)
        if m:
            t = self._table(work, "%s %s" % m.groups()[1:3])
            s = t["sets"].get(m.group(4))
            if s is None:
                raise NftError("No such file or directory: set %s" % m.group(4))
            for text in m.group(5).split(", "):
                k = self._elem(s, text)
                if m.group(1) == "delete":
                    if k not in s["elems"]:
                        raise NftError("No such file or directory: element %s" % text)
                    del s["elems"][k]
                elif k not in s["elems"]:
                    for o in s["elems"]:
                        if o[:2] == k[:2] and not (o[3] < k[2] or k[3] < o[2]):
                            raise NftError("File exists: conflicting intervals %s" % text)
                    s["elems"][k] = [0, 0]
            return
        m = re.match(r"^add rule (ip6?) (\w+) (\w+) (.+)$", line)
        if m:
            t = self._table(work, "%s %s" % m.groups()[:2])
            c = t["chains"].get(m.group(3))
            if c is None:
                raise NftError("No such file or directory: chain %s" % m.group(3))
            for _, name in _LOOKUP.findall(m.group(4)):
                if name not in t["sets"]:
                    raise NftError("No such file or directory: set %s" % name)
            idx = len(c["rules"])
            c["rules"].append(m.group(4))
            if _RNG_RULE.search(m.group(4)):
                c.setdefault("rcounters", {})[idx] = [0, 0]
            return
        raise NftError("syntax error, unexpected %r" % line)

    # the JSON of nft 1.0.6
    def _json(self, kind, fam, table, name, obj):
        meta = {"metainfo": {"version": "1.0.6", "release_name": "Lester Gooch #5", "json_schema_version": 1}}
        if kind == "chain":
            mh = re.match(r"^type (\w+) hook (\w+) priority (-?\d+); policy (\w+);$", obj["hook"])
            items = [meta, {"chain": {"family": fam, "table": table, "name": name, "handle": obj["handle"],
                                      "type": mh.group(1), "hook": mh.group(2), "prio": int(mh.group(3)),
                                      "policy": mh.group(4)}}]
            for i, r in enumerate(obj["rules"]):
                cnt = (obj.get("rcounters") or {}).get(i)
                rule = {"family": fam, "table": table, "chain": name, "handle": 100 + i, "expr": self._expr(r, cnt)}
                mc = re.search(r' comment "([^"]*)"$', r)
                if mc:
                    rule["comment"] = mc.group(1)          # libnftables-json(5): RULE … "comment": STRING
                items.append({"rule": rule})
            return {"nftables": items}
        spec = obj["spec"]
        typ = re.match(r"^type ([^;]+);", spec).group(1).split(" . ")
        d = {"family": fam, "name": name, "table": table, "type": typ if len(typ) > 1 else typ[0],
             "handle": obj["handle"]}
        if "flags interval" in spec:
            d["flags"] = ["interval"]
        els = []
        for (ip, proto, lo, hi), (pk, by) in obj["elems"].items():
            val = {"concat": [ip, proto, lo if lo == hi else {"range": [lo, hi]}]}
            els.append({"elem": {"val": val, "counter": {"packets": pk, "bytes": by}}} if "counter;" in spec else val)
        if els:
            d["elem"] = els
        return {"nftables": [meta, {"set": d}]}

    @staticmethod
    def _expr(text, cnt=None):
        out = []
        if 'iifname != "kgw-*"' in text:
            out.append({"match": {"op": "!=", "left": {"meta": {"key": "iifname"}}, "right": "kgw-*"}})
        if "ct direction original" in text:
            out.append({"match": {"op": "==", "left": {"ct": {"key": "direction"}}, "right": "original"}})
        if "ct state established" in text:
            out.append({"match": {"op": "in", "left": {"ct": {"key": "state"}}, "right": "established"}})
        for left, name in _LOOKUP.findall(text):
            parts = [{"payload": {"protocol": p.split()[0], "field": p.split()[1]}} if not p.startswith("meta")
                     else {"meta": {"key": "l4proto"}} for p in left.split(" . ")]
            out.append({"match": {"op": "==", "left": {"concat": parts} if len(parts) > 1 else parts[0],
                                  "right": "@" + name}})
        rm = _RNG_RULE.search(text)
        if rm:
            fam_p, ip, proto, lo, hi = rm.groups()
            out.append({"match": {"op": "==", "left": {"payload": {"protocol": fam_p, "field": "daddr"}}, "right": ip}})
            out.append({"match": {"op": "==", "left": {"meta": {"key": "l4proto"}}, "right": proto}})
            out.append({"match": {"op": "==", "left": {"payload": {"protocol": proto, "field": "dport"}},
                                  "right": {"range": [int(lo), int(hi)]}}})
            if cnt is not None:
                out.append({"counter": {"packets": cnt[0], "bytes": cnt[1]}})
        return out

    # what a test does to the kernel
    def bump(self, ft, name, ip, proto, lo, pk, by=None, hi=None):
        hi_v = lo if hi is None else hi
        if hi_v != lo:
            ch_name = "gw_edge6" if ft == "ip6 kaskad6" else "gw_edge"
            ch = self.t[ft]["chains"][ch_name]
            is_ru = name == edgenet.SET_RU
            needle = " %s %s dport %d-%d counter" % (ip, proto, lo, hi_v)
            for idx, r in enumerate(ch["rules"]):
                if needle in r and (("@gw_ru" in r) == is_ru):
                    c = ch["rcounters"][idx]
                    c[0] += pk
                    c[1] += pk * 100 if by is None else by
                    return
            raise AssertionError("no range rule for %r in %s" % ((name, ip, proto, lo, hi_v), ft))
        s = self.t[ft]["sets"][name]
        k = (ip, proto, lo, lo)
        s["elems"][k][0] += pk
        s["elems"][k][1] += pk * 100 if by is None else by

    def chain_rules(self, ft, name):
        return list(self.t[ft]["chains"][name]["rules"])

    def elems(self, ft, name):
        return dict(self.t[ft]["sets"][name]["elems"])

    def with_ru(self, form="plain"):
        """gw_ru of the main table (net.set_spec of ``form``) — the rule «из России» looks it up."""
        t = self._table(self.t, "ip kaskad", True)
        t["sets"]["gw_ru"] = {"spec": net.RU_SPECS[form], "elems": collections.OrderedDict(), "handle": self._hid()}


# ── the node of the tests ─────────────────────────────────────────────────────────────────────────────────────

def node(v4=(HA, HB), v6=(), enabled=True, in4=None, in6=None, nat=()):
    """state.json and the cache of «Адреса сервера»: wg (udp 51820), vless (tcp 443), hy2 (udp 8443 and the hop range
    20000–20010)."""
    g = {"enabled": enabled, "host": v4[0] if v4 else HA, "users": [], "devices": [],
         "inbounds": {"wg": {"enabled": True, "port": 51820}, "vless": {"enabled": True, "port": 443},
                      "hy2": {"enabled": True, "port": 8443}}}
    a = {}
    if in4 is not None:
        a["in"] = {"*": list(in4)}
    if in6 is not None:
        a["in6"] = {"*": list(in6)}
    if a:
        g["addresses"] = a
    st = make_state(())
    st["gateway"] = g
    state.save(st)
    m = cache(v4=v4, v6=v6, route=v4[0] if v4 else HA)
    for loc, pub in nat:
        m["addrs"].append({"ip": loc, "prefix": 24, "iface": "eth0", "v": 4})
        m["nat"].append({"local": loc, "ip": pub})
        m["ways"][loc] = dict(m["route"])
    A.save_cache(m)
    return state.load(), A.load_cache()


class EdgeCase(RootCase):
    def setUp(self):
        super().setUp()
        doc_public(self)
        registry.reset()
        for ad in (DummyInbound(kind="wg", proto="udp", default_port=51820),
                   DummyInbound(kind="vless", proto="tcp", default_port=443),
                   DummyInbound(kind="hy2", proto="udp", default_port=8443,
                                fixed_ports=[("udp", p) for p in range(HOP[0], HOP[1] + 1)])):
            registry.register(ad)
        self.addCleanup(registry.reset)
        self.nft = EdgeNft()
        self.r = sysrun.FakeRunner()
        self.r.on(["nft"], self.nft)
        self.mem = edgenet.Mem()
        self.mono = 1000.0
        self.now = T0
        p = mock.patch.object(net, "ru_wanted", lambda: self.ru)
        p.start()
        self.addCleanup(p.stop)
        self.ru = 0

    def tick(self, st=None, m_unused=None, step=120):
        """One round of the accounting ``step`` s after the last one."""
        self.mono += step
        self.now += step
        return edgenet.tick(self.r, st or state.load(), self.now, self.mono, self.mem)

    def log(self):
        p = paths.log()
        if not os.path.exists(p):
            return ""
        with open(p, encoding="utf-8") as f:
            return f.read()


def els_of(ips, hop=True):
    out = []
    for ip in ips:
        out += [(ip, "tcp", 443, 443), (ip, "udp", 8443, 8443)]
        if hop:
            out.append((ip, "udp", HOP[0], HOP[1]))
        out.append((ip, "udp", 51820, 51820))
    return sorted(out)


# ── 1. the main script knows nothing of the accounting ────────────────────────────────────────────────────────

_TMP = {}


def tearDownModule():
    if _TMP.get("dir"):
        shutil.rmtree(_TMP["dir"], ignore_errors=True)


def _tree(rev):
    """lib/kaskad, tests/*.py and install.sh of ``rev`` with the side copied in. SkipTest without git or the commit."""
    if not _TMP.get("dir"):
        _TMP["dir"] = tempfile.mkdtemp(prefix="k3-edge-net-")
    d = os.path.join(_TMP["dir"], rev)
    if os.path.isdir(d):
        return d
    try:
        ok = subprocess.run(["git", "-C", REPO, "cat-file", "-e", rev + "^{commit}"], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if ok.returncode != 0:
        raise unittest.SkipTest("no commit %s" % rev)
    arc = subprocess.run(["git", "-C", REPO, "archive", rev, "lib/kaskad", "tests/*.py", "install.sh"],
                         capture_output=True, timeout=120)
    if arc.returncode != 0:
        raise unittest.SkipTest("git archive %s: %s" % (rev, arc.stderr[-300:]))
    os.makedirs(d + ".part")
    subprocess.run(["tar", "-x", "-C", d + ".part"], input=arc.stdout, check=True, timeout=120)
    shutil.copyfile(os.path.join(REPO, SIDE), os.path.join(d + ".part", SIDE))
    os.rename(d + ".part", d)
    return d


def _side(where):
    out = os.path.join(_TMP["dir"] if _TMP.get("dir") else tempfile.mkdtemp(), "side-%s.json" % os.path.basename(where))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([os.path.join(where, "lib"), where]), KASKAD_LANG="ru")
    env.pop("KASKAD_ROOT", None)
    if where != REPO:
        env.pop("K3_TR_STRICT_LOG", None)
    p = subprocess.run([sys.executable, SIDE, out], cwd=where, env=env, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        raise AssertionError("side in %s:\n%s" % (where, p.stderr[-4000:]))
    with open(out, encoding="utf-8") as f:
        return json.load(f)


class MainScriptTest(unittest.TestCase):
    def test_the_main_script_and_the_boot_file_are_those_of_1b0a4f6d(self):
        """Тест 1 (Р-36, REV С-3, П-6): one IPv4, one IPv4 + one IPv6 given, two IPv4 — the script of an apply and
        kaskad.nft of this tree are those of 1b0a4f6d byte for byte (and hold nothing of the accounting, modulo plain gw_ru)."""
        old, new = _side(_tree(REV)), _side(REPO)
        self.assertEqual(sorted(new), ["one4", "one4_one6_give6", "two4"])
        for case in sorted(new):
            for part in ("update", "full"):
                self.assertIn("table ip6 kaskad6", new[case][part])            # really rendered, both tables
                self.assertNotIn("gw_edge", new[case][part], (case, part))
                self.assertEqual(norm_ru_plain(new[case][part]), old[case][part], (case, part))


class OneOfEachTest(EdgeCase):
    def test_one_ipv4_and_one_ipv6_nothing_at_all(self):
        """Тест 1 (Р-29, REV С-3): 1 × IPv4 + 1 × IPv6 (give6 of 3.3.7.15) — no objects, not one command of nft, no
        file; ``script`` on the empty live — ''."""
        st, m = node(v4=(HA,), v6=(X6,))
        self.assertEqual(edgenet.wanted(st, m), {"v4": False, "v6": False})
        self.assertEqual(edgenet.script(st, m, {4: {"chain": None, "sets": {"gw_edge": None, "gw_edge_ru": None}},
                                                6: {"chain": None, "sets": {"gw_edge6": None}}}), "")
        for _ in range(3):
            self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(self.r.calls, [])
        self.assertFalse(os.path.exists(edgenet.hist_path()) or os.path.exists(edgenet.day_path()))

    def test_the_gateway_off_counts_nothing(self):
        st, m = node(enabled=False)
        self.assertEqual(edgenet.wanted(st, m), {"v4": False, "v6": False})
        self.tick()
        self.assertEqual(self.r.calls, [])


# ── 2. by family ──────────────────────────────────────────────────────────────────────────────────────────────

class FamiliesTest(EdgeCase):
    def test_two_ipv4_gw_edge_with_counters_no_gw_edge6(self):
        st, m = node(v4=(HA, HB), v6=(X6,))
        self.assertEqual(edgenet.wanted(st, m), {"v4": True, "v6": False})
        self.tick()
        self.assertEqual(self.nft.lists, ["chain ip kaskad gw_edge", "set ip kaskad gw_edge", "set ip kaskad gw_edge_ru"])
        text = self.nft.scripts[0]
        self.assertIn("add chain ip kaskad gw_edge { type filter hook prerouting priority -149; policy accept; }", text)
        for name in ("gw_edge", "gw_edge_ru"):
            self.assertIn("add set ip kaskad %s { type ipv4_addr . inet_proto . inet_service; "
                          "counter; }" % name, text)
            self.assertNotIn("flags interval", text)
            self.assertEqual(sorted(self.nft.elems("ip kaskad", name)), els_of((HA, HB), hop=False))
        self.assertEqual(len(self.nft.chain_rules("ip kaskad", "gw_edge")), 3)
        self.assertNotIn("kaskad6", text)
        self.assertNotIn("ip6 kaskad6", self.nft.t)

    def test_one_ipv4_two_ipv6_only_gw_edge6(self):
        st, m = node(v4=(HA,), v6=(X6, Y6))
        self.assertEqual(edgenet.wanted(st, m), {"v4": False, "v6": True})
        self.tick()
        self.assertEqual(self.nft.lists, ["chain ip6 kaskad6 gw_edge6", "set ip6 kaskad6 gw_edge6"])
        text = self.nft.scripts[0]
        self.assertIn("add chain ip6 kaskad6 gw_edge6 { type filter hook prerouting priority -149; policy accept; }",
                      text)
        self.assertIn("add set ip6 kaskad6 gw_edge6 { type ipv6_addr . inet_proto . inet_service; "
                      "counter; }", text)
        self.assertNotIn("flags interval", text)
        self.assertEqual(RuRuleTest.bodies((r, None) for r in self.nft.chain_rules("ip6 kaskad6", "gw_edge6")),
                         ['iifname != "kgw-*" ct direction original ct state established ip6 daddr . meta l4proto . '
                          'th dport @gw_edge6',
                          'iifname != "kgw-*" ct direction original ct state established ip6 daddr %s udp dport %d-%d counter'
                          % (X6, HOP[0], HOP[1]),
                          'iifname != "kgw-*" ct direction original ct state established ip6 daddr %s udp dport %d-%d counter'
                          % (Y6, HOP[0], HOP[1])])
        self.assertEqual(sorted(self.nft.elems("ip6 kaskad6", "gw_edge6")), els_of((X6, Y6), hop=False))
        self.assertNotIn("ip kaskad", self.nft.t)
        self.assertNotIn("gw_edge_ru", text)

    def test_the_hop_range_is_one_element(self):
        st, m = node()
        els = edgenet.elements(st, mip.view(m))
        hop = [e for e in els if e[0] == HA and e[1] == "udp" and e[2] != e[3]]
        self.assertEqual(hop, [(HA, "udp", HOP[0], HOP[1])])
        self.tick()
        self.assertIn("ip daddr %s udp dport %d-%d counter" % (HA, HOP[0], HOP[1]), self.nft.scripts[0])
        self.assertNotIn("flags interval", self.nft.scripts[0])

    def test_never_port_80_ssh_or_a_forward(self):
        for kind, port in (("ocserv", 80), ("sstp", 22), ("socks5", 2222)):
            registry.register(DummyInbound(kind=kind, proto="tcp", default_port=port))
        st, m = node()
        for kind, port in (("ocserv", 80), ("sstp", 22), ("socks5", 2222)):
            st["gateway"]["inbounds"][kind] = {"enabled": True, "port": port}
        st["forwards"] = [{"proto": "udp", "port": 8443, "to": "198.51.100.7", "to_port": 8443}]
        state.save(st)
        with mock.patch.dict(os.environ, {"SSH_CONNECTION": "198.51.100.9 50000 %s 2222" % HA}):
            ports = set((p, lo) for _, p, lo, _ in edgenet.elements(state.load(), mip.view(m)))
            self.assertNotIn(("tcp", 2222), set((p, lo) for p, lo, _ in mip.inbound_ports(state.load())))
        self.assertNotIn(("tcp", 80), ports)                # Let's Encrypt (mip.NEVER)
        self.assertNotIn(("tcp", 22), ports)                # sshd
        self.assertNotIn(("udp", 8443), ports)              # a forward
        self.assertIn(("tcp", 2222), ports)                 # the session of a CLI does not change the set

    def test_the_choice_of_in_and_the_nat_pair(self):
        """«Приём» (Ш3): only the chosen addresses, by their local address; a NAT pair — the private one."""
        st, m = node(v4=(HA, HB, HC), in4=(HA, NAT_PUB), nat=((NAT_LOCAL, NAT_PUB),))
        self.assertEqual(edgenet._pairs4(st, mip.view(m)), [(NAT_PUB, NAT_LOCAL), (HA, HA)])
        self.assertEqual(sorted(set(e[0] for e in edgenet.elements(st, mip.view(m)))), [NAT_LOCAL, HA])
        st, m = node(v4=(HA, HB, HC), in4=(HA,))
        self.assertEqual(edgenet.wanted(st, m)["v4"], False)            # one taking connections — nothing to judge

    def test_ipv6_of_in6_and_ipv6_off(self):
        st, m = node(v4=(HA,), v6=(X6, Y6, Z6), in6=(X6,))
        self.assertFalse(edgenet.wanted(st, m)["v6"])
        st, m = node(v4=(HA,), v6=(X6, Y6, Z6), in6=(X6, Z6))
        self.assertEqual(sorted(set(e[0] for e in edgenet.elements6(st, m))), sorted([X6, Z6]))
        self.write(net.IPV6_DISABLE, "1\n")
        self.assertFalse(edgenet.wanted(st, m)["v6"])
        self.assertEqual(edgenet.script(st, m, {6: {"chain": {"hook": edgenet.HOOK_KEY, "rules": []},
                                                    "sets": {"gw_edge6": None}}}), "")
        self.write(edgenet.marker(6)[len(self.root):], "")      # left by a boot with IPv6: nothing can stand now
        self.tick()
        self.assertEqual(self.r.calls, [])
        self.assertFalse(os.path.exists(edgenet.marker(6)))


# ── 3. the transaction ────────────────────────────────────────────────────────────────────────────────────────

class ScriptTest(EdgeCase):
    def test_only_the_difference_never_flush_set(self):
        st, m = node()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 7)
        self.nft.bump("ip kaskad", "gw_edge", HB, "udp", 51820, 5)
        n = len(self.nft.scripts)
        self.tick()
        self.assertEqual(len(self.nft.scripts), n)              # nothing changed — not one ``nft -f``
        st["gateway"]["inbounds"]["wg"]["port"] = 51821          # one port goes, another comes
        state.save(st)
        self.tick()
        text = self.nft.scripts[-1]
        self.assertNotIn("flush set", text)
        self.assertNotIn("flush chain", text)                    # the rules are the same
        self.assertEqual(text.splitlines(), [
            "delete element ip kaskad gw_edge { %s . udp . 51820, %s . udp . 51820 }" % (HA, HB),
            "add element ip kaskad gw_edge { %s . udp . 51821, %s . udp . 51821 }" % (HA, HB),
            "delete element ip kaskad gw_edge_ru { %s . udp . 51820, %s . udp . 51820 }" % (HA, HB),
            "add element ip kaskad gw_edge_ru { %s . udp . 51821, %s . udp . 51821 }" % (HA, HB)])
        self.assertEqual(self.nft.elems("ip kaskad", "gw_edge")[(HA, "tcp", 443, 443)], [7, 700])   # kept

    def test_two_to_one_the_chain_then_the_sets(self):
        """REV П-3: the hot 2 → 1 leaves no empty chain: flush, delete chain, then the sets; the marker of /run goes."""
        st, m = node()
        self.tick()
        self.assertTrue(os.path.exists(edgenet.marker(4)))
        node(v4=(HA,))
        self.tick()
        self.assertEqual(self.nft.scripts[-1].splitlines(), [
            "flush chain ip kaskad gw_edge", "delete chain ip kaskad gw_edge",
            "delete set ip kaskad gw_edge", "delete set ip kaskad gw_edge_ru"])
        self.assertEqual(self.nft.t["ip kaskad"], {"chains": {}, "sets": {}})
        self.assertFalse(os.path.exists(edgenet.marker(4)))
        calls = len(self.r.calls)
        self.tick()
        self.assertEqual(len(self.r.calls), calls)               # gone and known gone — no command any more

    def test_after_a_restart_the_marker_takes_them_down(self):
        """The collector restarted (a new process: its memory empty) on a node that has one address now — the marker
        of /run says the objects may stand: they go; without the marker nothing is asked."""
        st, m = node()
        self.tick()
        node(v4=(HA,))
        self.mem = edgenet.Mem()
        self.tick()
        self.assertEqual(self.nft.scripts[-1].splitlines()[:2],
                         ["flush chain ip kaskad gw_edge", "delete chain ip kaskad gw_edge"])
        self.mem = edgenet.Mem()
        n = len(self.r.calls)
        self.tick()
        self.assertEqual(len(self.r.calls), n)

    def test_another_hook_or_type_is_made_anew(self):
        st, m = node()
        self.nft("nft -f -".split(), "add table ip kaskad\nadd chain ip kaskad gw_edge { type filter hook prerouting "
                                     "priority 0; policy accept; }\nadd set ip kaskad gw_edge { type ipv4_addr; }\n")
        self.tick()
        self.assertEqual(self.nft.scripts[-1].splitlines(),
                         ["flush chain ip kaskad gw_edge", "delete chain ip kaskad gw_edge"])
        self.tick()
        self.assertEqual(self.nft.scripts[-1].splitlines(), ["delete set ip kaskad gw_edge"])
        self.tick()
        self.assertEqual(self.nft.t["ip kaskad"]["chains"]["gw_edge"]["hook"], edgenet.HOOK)
        self.assertEqual(sorted(self.nft.elems("ip kaskad", "gw_edge")), els_of((HA, HB), hop=False))

    def test_migration_from_interval_edge_sets_and_151_safe(self):
        """An upgraded node holding old ``flags interval`` gw_edge* sets drops them cleanly via _flags_ok and
        recreates non-interval hash-concat sets + range rules acceptable to a -151 kernel (forbid_pipapo=True)."""
        st, m = node(v4=(HA, HB), v6=(X6, Y6))
        self.nft("nft -f -".split(),
                 "add table ip kaskad\n"
                 "add chain ip kaskad gw_edge { type filter hook prerouting priority -149; policy accept; }\n"
                 "add set ip kaskad gw_edge { type ipv4_addr . inet_proto . inet_service; flags interval; counter; }\n"
                 "add set ip kaskad gw_edge_ru { type ipv4_addr . inet_proto . inet_service; flags interval; counter; }\n"
                 "add rule ip kaskad gw_edge iifname != \"kgw-*\" ip daddr . meta l4proto . th dport @gw_edge\n"
                 "add table ip6 kaskad6\n"
                 "add chain ip6 kaskad6 gw_edge6 { type filter hook prerouting priority -149; policy accept; }\n"
                 "add set ip6 kaskad6 gw_edge6 { type ipv6_addr . inet_proto . inet_service; flags interval; counter; }\n"
                 "add rule ip6 kaskad6 gw_edge6 iifname != \"kgw-*\" ip6 daddr . meta l4proto . th dport @gw_edge6\n")
        self.nft.forbid_pipapo = True
        self.tick()
        self.assertNotIn("gw_edge", self.nft.t["ip kaskad"]["sets"])
        self.assertNotIn("gw_edge_ru", self.nft.t["ip kaskad"]["sets"])
        self.assertNotIn("gw_edge6", self.nft.t["ip6 kaskad6"]["sets"])
        self.tick()
        self.assertEqual(sorted(self.nft.elems("ip kaskad", "gw_edge")), els_of((HA, HB), hop=False))
        self.assertEqual(sorted(self.nft.elems("ip6 kaskad6", "gw_edge6")), els_of((X6, Y6), hop=False))
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 3, hi=HOP[1])
        self.nft.bump("ip6 kaskad6", "gw_edge6", X6, "udp", HOP[0], 5, hi=HOP[1])
        sums = self.tick()["sums"]
        self.assertEqual((sums[HA]["pk"], sums[X6]["pk"]), (3, 5))

    def test_p2_a_rule_of_another_head_is_written_anew(self):
        """REV П-2: a rule left by a version with another HEAD (here another mask of the client interfaces) looks up
        the same sets — its comment (the form of the text) tells it apart: ``flush chain`` + ``add rule`` once, the
        elements and their counters stay; the same form — not one ``nft -f``."""
        node()
        with mock.patch.object(edgenet, "HEAD", 'iifname != "kgx-*" ct direction original ct state established'):
            self.tick()
        self.assertIn('"kgx-*"', self.nft.chain_rules("ip kaskad", "gw_edge")[0])
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 5)
        self.tick()
        lines = self.nft.scripts[-1].splitlines()
        self.assertEqual(lines[0], "flush chain ip kaskad gw_edge")
        want_rules = edgenet.rules(4, ranges=[(HA, "udp", HOP[0], HOP[1]), (HB, "udp", HOP[0], HOP[1])])
        self.assertEqual(lines[1:], ["add rule ip kaskad gw_edge %s" % t for t, _ in want_rules])
        self.assertIn(edgenet.HEAD + " ip daddr", self.nft.chain_rules("ip kaskad", "gw_edge")[0])
        self.assertEqual(self.nft.elems("ip kaskad", "gw_edge")[(HA, "tcp", 443, 443)], [5, 500])
        n = len(self.nft.scripts)
        self.tick()
        self.assertEqual(len(self.nft.scripts), n)


# ── 4. the reading ────────────────────────────────────────────────────────────────────────────────────────────

def _set_doc(name, elem=None, typ=("ipv4_addr", "inet_proto", "inet_service"), flags=("interval",)):
    s = {"family": "ip", "name": name, "table": "kaskad", "type": list(typ), "handle": 4}
    if flags is not None:
        s["flags"] = list(flags)
    if elem is not None:
        s["elem"] = elem
    return {"nftables": [{"metainfo": {"version": "1.0.6"}}, {"set": s}]}


def _c(val, pk, by):
    return {"elem": {"val": val, "counter": {"packets": pk, "bytes": by}}}


class ParseTest(unittest.TestCase):
    def test_the_samples_of_nft(self):
        """Тест 4: concat, a range of ports (interval), numbers and names of protocols and ports, a /32 prefix, an
        element without a counter, an empty set, rubbish."""
        doc = _set_doc("gw_edge", [
            _c({"concat": ["192.0.2.10", "tcp", 443]}, 12, 3400),
            _c({"concat": ["192.0.2.10", "udp", {"range": [20000, 20010]}]}, 5, 600),
            _c({"concat": [{"prefix": {"addr": "192.0.2.20", "len": 32}}, 17, "51820"]}, 0, 0),
            _c({"concat": [{"range": ["192.0.2.20", "192.0.2.20"]}, "tcp", "https"]}, 1, 2),
            _c({"concat": ["192.0.2.30", "icmp", 0]}, 1, 1),                      # not tcp/udp
            _c({"concat": ["192.0.2.30", "tcp"]}, 1, 1),                          # two parts
            _c({"concat": ["2001:db8::1", "tcp", 443]}, 1, 1),                    # another family
            _c({"concat": ["192.0.2.30", "tcp", {"range": [9, 3]}]}, 1, 1),       # a range upside down
            _c("192.0.2.30", 1, 1), "rubbish", 7, None,
            {"elem": {"val": {"concat": ["192.0.2.31", "tcp", 443]}, "counter": {"packets": -1, "bytes": 0}}},
        ])
        s = edgenet.set_of(doc, "gw_edge", 4)
        self.assertEqual(s["elems"], {("192.0.2.10", "tcp", 443, 443): (12, 3400),
                                      ("192.0.2.10", "udp", 20000, 20010): (5, 600),
                                      ("192.0.2.20", "udp", 51820, 51820): (0, 0),
                                      ("192.0.2.20", "tcp", 443, 443): (1, 2),
                                      ("192.0.2.31", "tcp", 443, 443): (None, None)})
        self.assertFalse(s["counted"])                         # one element without a (valid) counter
        rows = edgenet.rows({4: {"chain": None, "sets": {"gw_edge": s, "gw_edge_ru": {"elems": {
            ("192.0.2.10", "tcp", 443, 443): (3, 300)}}}}})
        self.assertEqual(rows[0], {"local": "192.0.2.10", "fam": 4, "proto": "tcp", "lo": 443, "hi": 443, "pk": 12,
                                   "by": 3400, "ru": 3})
        self.assertEqual(rows[1]["ru"], None)
        self.assertEqual(len(rows), 5)

    def test_no_counter_empty_rubbish(self):
        bare = edgenet.set_of(_set_doc("gw_edge", [{"concat": ["192.0.2.10", "tcp", 443]}]), "gw_edge", 4)
        self.assertEqual((bare["elems"], bare["counted"]), ({("192.0.2.10", "tcp", 443, 443): (None, None)}, False))
        empty = edgenet.set_of(_set_doc("gw_edge"), "gw_edge", 4)
        self.assertEqual((empty["elems"], empty["counted"]), ({}, True))
        for junk in (None, {}, {"nftables": "x"}, {"nftables": [1, "x", {"set": "x"}, {"set": {"name": "other"}}]}):
            self.assertIsNone(edgenet.set_of(junk, "gw_edge", 4))
        v6 = edgenet.set_of(_set_doc("gw_edge6", [_c({"concat": ["2001:0db8:0:0::1", "udp", 443]}, 2, 3)],
                                     typ=("ipv6_addr", "inet_proto", "inet_service")), "gw_edge6", 6)
        self.assertEqual(v6["elems"], {("2001:db8::1", "udp", 443, 443): (2, 3)})

    def test_the_chain_and_its_rules(self):
        nf = EdgeNft()
        nf(["nft", "-f", "-"], "add table ip kaskad\nadd set ip kaskad gw_ru { type ipv4_addr . inet_proto; flags "
                               "interval; }\n")
        with node_free() as (st, m):
            text = edgenet.script(st, m, {4: {"chain": None, "sets": {"gw_edge": None, "gw_edge_ru": None}}},
                                  form="concat", ru=True)
        self.assertEqual(nf(["nft", "-f", "-"], text), (0, "", ""))
        rc, out, _ = nf(["nft", "-j", "list", "chain", "ip", "kaskad", "gw_edge"], None)
        ch = edgenet.chain_of(json.loads(out), "gw_edge")
        forms = [edgenet.form_of(t) for t, _ in edgenet.rules(4, ru=True, form="concat")]
        self.assertEqual(ch, {"hook": ("filter", "prerouting", -149),
                              "rules": [(("gw_edge", "concat"),), (("gw_ru", "concat"), ("gw_edge_ru", "concat"))],
                              "forms": forms})
        self.assertTrue(all(f and f.startswith("kaskad-edge ") for f in forms) and forms[0] != forms[1], forms)
        self.assertIsNone(edgenet.chain_of({"nftables": [{"rule": {"chain": "gw_edge"}}]}, "gw_edge"))

    def test_a_failure_of_reading_is_not_absence(self):
        r = sysrun.FakeRunner()
        r.on(["nft"], (1, "", "Error: Operation not permitted\n"))
        got = edgenet.read(r, (4,))
        self.assertIn("Operation not permitted", got["err"])
        r = sysrun.FakeRunner()
        r.on(["nft"], (1, "", "Error: No such file or directory\n"))
        got = edgenet.read(r, (4, 6))
        self.assertIsNone(got["err"])
        self.assertEqual(got[6], {"chain": None, "sets": {"gw_edge6": None}})

    def test_p1_the_first_error_stops_the_reading(self):
        """REV П-1: a hung nft costs one timeout of the round, not five (the round ends on the error anyway)."""
        r = sysrun.FakeRunner()
        r.on(["nft"], (124, "", "timeout after 15 s\n"))
        got = edgenet.read(r, (4, 6))
        self.assertIn("timeout after 15 s", got["err"])
        self.assertEqual(len(r.commands(["nft"])), 1)


@contextlib.contextmanager
def node_free():
    """A state and a cache of two IPv4 for the pure functions (no files): every IPv4 public, one port."""
    with mock.patch.object(A, "is_public4", lambda ip: A._v4(ip) is not None), \
            mock.patch.object(mip, "inbound_ports", lambda st, env=None: [("tcp", 443, 443)]):
        yield {"engine": "nft", "gateway": {"enabled": True, "host": HA, "inbounds": {}}}, cache(v4=(HA, HB), route=HA)


# ── 5. the growth ─────────────────────────────────────────────────────────────────────────────────────────────

class GrowthTest(EdgeCase):
    def test_base_then_a_break_then_counted(self):
        node()
        self.assertEqual(self.tick()["sums"], {})                # the first round: the objects made (counters 0)
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 10)
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 4, hi=HOP[1])
        got = self.tick()["sums"]
        self.assertEqual(got, {HA: {"fam": 4, "pk": 14, "by": 1400, "pk_ru": None, "gap": True},
                               HB: {"fam": 4, "pk": 0, "by": 0, "pk_ru": None, "gap": True}})
        self.nft.bump("ip kaskad", "gw_edge", HB, "tcp", 443, 3)
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HB]["pk"], got[HA]["gap"], got[HB]["gap"]), (0, 3, False, False))

    def test_a_process_with_the_objects_standing_takes_a_base_first(self):
        node()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 500)          # counted before this process
        self.mem = edgenet.Mem()
        self.assertEqual(self.tick()["sums"], {})
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 2)
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HA]["gap"]), (2, True))

    def test_counters_not_read_once_a_base_again(self):
        """A read whose elements carry no counter (an odd nft) counts nothing; the next one is a base, not a growth from
        an unknown value."""
        node()
        self.tick()
        self.tick()
        real = edgenet.set_of

        def bare(doc, name, f):
            s = real(doc, name, f)
            return dict(s, elems=dict((k, (None, None)) for k in s["elems"]), counted=False) if s else s
        with mock.patch.object(edgenet, "set_of", bare):
            self.assertEqual(self.tick()["sums"], {})
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 40)
        self.assertEqual(self.tick()["sums"], {})                # a base: the 40 are of an unknown span
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 1)
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HA]["gap"]), (1, True))

    def test_a_reset_counts_the_current_value(self):
        node()
        self.tick()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 50)
        self.tick()
        self.nft.t["ip kaskad"]["sets"]["gw_edge"]["elems"][(HA, "tcp", 443, 443)] = [6, 600]   # made again
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HA]["by"], got[HA]["gap"]), (6, 600, False))

    def test_a_late_round_is_a_break(self):
        node()
        self.tick()
        self.tick()
        self.assertFalse(self.tick(step=360)["sums"][HA]["gap"])           # 3 × 120 — still a tick
        self.assertTrue(self.tick(step=361)["sums"][HA]["gap"])

    def test_a_full_apply_the_objects_come_back_a_break(self):
        """Р-36: the full apply recreated ip kaskad — that round counts nothing and makes the objects again, the next is
        a break; the counters of the new elements are counted from 0."""
        node()
        self.tick()
        self.tick()
        self.nft.t.pop("ip kaskad")
        self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(sorted(self.nft.elems("ip kaskad", "gw_edge")), els_of((HA, HB), hop=False))
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 9)
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HA]["gap"]), (9, True))
        self.assertFalse(self.tick()["sums"][HA]["gap"])

    def test_the_chain_gone_alone_is_no_silence(self):
        """The rules gone (someone flushed the chain) — the counters stood still: not a tick of silence, a break."""
        node()
        self.tick()
        self.tick()
        self.nft("nft -f -".split(), "flush chain ip kaskad gw_edge\n")
        self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(len(self.nft.chain_rules("ip kaskad", "gw_edge")), 3)
        self.assertTrue(self.tick()["sums"][HA]["gap"])

    def test_z1_the_key_is_the_public_the_pair_took(self):
        """REV З-1: two publics name one local — a NAT pair NAT_PUB → NAT_LOCAL and X added by hand with the same local
        — and connections are taken on X only («Приём»): the growth of NAT_LOCAL is X's (the pair ``_pairs4`` took for
        the element), never NAT_PUB's (the first of ``mip.public_of``) — else the guard never sees X."""
        x = "192.0.2.50"
        node(v4=(HA,), nat=((NAT_LOCAL, NAT_PUB),), in4=(HA, x))
        st = state.load()
        st["gateway"]["addresses"]["manual"] = [{"ip": x, "local": NAT_LOCAL}]
        state.save(st)
        self.tick()
        self.assertIn((NAT_LOCAL, "tcp", 443, 443), self.nft.elems("ip kaskad", "gw_edge"))
        self.nft.bump("ip kaskad", "gw_edge", NAT_LOCAL, "tcp", 443, 4)
        got = self.tick()["sums"]
        self.assertEqual(sorted(got), [HA, x])
        self.assertEqual(got[x]["pk"], 4)

    def test_z2_counters_not_read_a_line_in_the_journal(self):
        """REV З-2: the elements of a set read without counters (``counter`` not kept by nft or the kernel) — nothing is
        counted, and the journal says why (once an hour) instead of silence."""
        node()
        self.tick()
        self.tick()
        real = edgenet.set_of

        def bare(doc, name, f):
            s = real(doc, name, f)
            return dict(s, elems=dict((k, (None, None)) for k in s["elems"]), counted=False) if s else s
        with mock.patch.object(edgenet, "set_of", bare):
            self.assertEqual(self.tick()["sums"], {})
            self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(self.log().count("Учёт по адресам: набор ip kaskad gw_edge читается без счётчиков"), 1)
        self.assertEqual(self.log().count("Учёт по адресам"), 1)              # once an hour

    def test_nat_counted_by_the_local_written_as_the_public(self):
        node(v4=(HA,), nat=((NAT_LOCAL, NAT_PUB),))
        self.tick()
        self.assertIn((NAT_LOCAL, "tcp", 443, 443), self.nft.elems("ip kaskad", "gw_edge"))
        self.nft.bump("ip kaskad", "gw_edge", NAT_LOCAL, "tcp", 443, 4)
        got = self.tick()["sums"]
        self.assertEqual(sorted(got), [HA, NAT_PUB])
        self.assertEqual(got[NAT_PUB]["pk"], 4)

    def test_from_russia_only_when_the_rule_stood_the_whole_tick(self):
        node()
        self.nft.with_ru()
        self.tick()
        self.tick()
        self.ru = 7                                             # the lists loaded: the rule comes this round
        got = self.tick()["sums"]
        self.assertIsNone(got[HA]["pk_ru"])
        self.assertEqual(len(self.nft.chain_rules("ip kaskad", "gw_edge")), 6)
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 10)
        self.nft.bump("ip kaskad", "gw_edge_ru", HA, "tcp", 443, 3)
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 4, hi=HOP[1])
        self.nft.bump("ip kaskad", "gw_edge_ru", HA, "udp", HOP[0], 2, hi=HOP[1])
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HA]["pk_ru"], got[HB]["pk_ru"]), (14, 5, 0))
        self.ru = 0                                             # the lists gone: the rule goes
        self.tick()
        self.assertEqual(len(self.nft.chain_rules("ip kaskad", "gw_edge")), 3)
        self.assertIsNone(self.tick()["sums"][HA]["pk_ru"])

    def test_ipv6_counted_as_ipv4(self):
        node(v4=(HA,), v6=(X6, Y6))
        self.tick()
        self.nft.bump("ip6 kaskad6", "gw_edge6", Y6, "udp", 51820, 8)
        got = self.tick()["sums"]
        self.assertEqual(got, {X6: {"fam": 6, "pk": 0, "by": 0, "pk_ru": None, "gap": True},
                               Y6: {"fam": 6, "pk": 8, "by": 800, "pk_ru": None, "gap": True}})

    def test_chain_flush_without_fresh_set_resets_range_baseline_only(self):
        """Flushing gw_edge (RU toggle or 3rd IP added) resets scalar range counters to 0 while keeping set counters;
        _after clears only range baselines in mem.prev so growth is never undercounted or pk_ru > pk."""
        node()
        self.nft.with_ru()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 5)
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 10, hi=HOP[1])
        self.tick()
        self.ru = 7                                             # flush chain (fresh=False) resets range rule to 0
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 3)            # set counter preserved: +3 -> 8 total
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 25, hi=HOP[1])
        self.nft.bump("ip kaskad", "gw_edge_ru", HA, "udp", HOP[0], 25, hi=HOP[1])
        got = self.tick()["sums"]
        self.assertEqual((got[HA]["pk"], got[HA]["by"], got[HA]["pk_ru"], got[HA]["gap"]), (28, 2800, 25, False))
        # Now RU is already on: adding a 3rd address flushes chain again (fresh=False), resetting both main & RU ranges
        node(v4=(HA, HB, HC))
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 30, hi=HOP[1])
        self.nft.bump("ip kaskad", "gw_edge_ru", HA, "udp", HOP[0], 30, hi=HOP[1])
        got2 = self.tick()["sums"]
        self.assertEqual((got2[HA]["pk"], got2[HA]["by"], got2[HA]["pk_ru"]), (30, 3000, 30))

    def test_range_rule_without_counter_logs_journal(self):
        node()
        self.tick()
        self.tick()
        real = edgenet._chain_ranges

        def bare(doc, name, f):
            s = real(doc, name, f)
            return dict(s, counted=False)
        with mock.patch.object(edgenet, "_chain_ranges", bare):
            self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(self.log().count("Учёт по адресам: набор ip kaskad gw_edge читается без счётчиков"), 1)


# ── 6. the files ──────────────────────────────────────────────────────────────────────────────────────────────

class FilesTest(EdgeCase):
    def lines(self):
        with open(edgenet.hist_path(), encoding="utf-8") as f:
            return f.read().splitlines()

    def test_appended_0600_the_break_line(self):
        node()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 2)
        self.tick()
        t1 = self.now
        self.tick()
        self.assertEqual(self.lines(), [edgenet.HEADER,
                                        "%d,%s,4,,," % (t1, HA), "%d,%s,4,2,200," % (t1, HA),
                                        "%d,%s,4,,," % (t1, HB), "%d,%s,4,0,0," % (t1, HB),
                                        "%d,%s,4,0,0," % (self.now, HA), "%d,%s,4,0,0," % (self.now, HB)])
        self.assertEqual(stat.S_IMODE(os.stat(edgenet.hist_path()).st_mode), 0o600)
        os.chmod(edgenet.hist_path(), 0o644)
        self.tick()
        self.assertEqual(stat.S_IMODE(os.stat(edgenet.hist_path()).st_mode), 0o600)
        self.assertEqual((edgenet.HIST_NAME, edgenet.HEADER, edgenet.EVERY, edgenet.KEEP_DAYS),
                         (edge.HIST_NAME, edge.HEADER, edge.TICK, edge.RETENTION_DAYS))     # the Ш9 contract

    def test_the_cut_at_most_once_a_day(self):
        p = edgenet.hist_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        old = [edgenet.HEADER] + ["%d,%s,4,1,1," % (self.now - d * 86400, HA) for d in (15.5, 15.2, 3)]
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join(old) + "\n")
        os.chmod(p, 0o600)
        self.assertFalse(edgenet.trim_hist(int(self.now), p))           # the oldest 15.5 days: not yet
        with open(p, encoding="utf-8") as f:
            self.assertEqual(len(f.read().splitlines()), 4)
        now = int(self.now + 0.6 * 86400)                               # the oldest 16.1 days now
        self.assertTrue(edgenet.trim_hist(now, p))
        with open(p, encoding="utf-8") as f:
            got = f.read().splitlines()
        self.assertEqual(got, [edgenet.HEADER, "%d,%s,4,1,1," % (int(self.now - 3 * 86400), HA)])
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertFalse(edgenet.trim_hist(now + 3600, p))              # the oldest 3 days: nothing for a day

    def test_a_link_instead_of_the_file_is_refused(self):
        p = edgenet.hist_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        target = os.path.join(self.root, "victim")
        with open(target, "w", encoding="utf-8") as f:
            f.write("keep\n")
        os.symlink(target, p)
        node()
        self.tick()
        self.tick()                                              # sums: a break, the file refused
        with open(target, encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep\n")
        self.assertTrue(os.path.islink(p))
        self.assertIn("Учёт по адресам: файл учёта не записан", self.log())
        with self.assertRaises(OSError):
            edgenet.append_hist({HA: {"fam": 4, "pk": 1, "by": 1, "pk_ru": None, "gap": False}}, int(self.now), p)

    def test_a_fifo_instead_of_the_files_never_hangs(self):
        """A FIFO with no reader in place of ``edge_ips.csv`` and ``edge_day.json``: the round does not wait on it — the
        history refused (a line of the journal), the day not read; the FIFO is left alone."""
        p, d = edgenet.hist_path(), edgenet.day_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        os.mkfifo(p)
        os.mkfifo(d + ".fifo")
        node()
        self.tick()
        self.tick()
        self.assertTrue(stat.S_ISFIFO(os.lstat(p).st_mode))
        self.assertIn("Учёт по адресам: файл учёта не записан", self.log())
        self.assertIsNone(edgenet.load_day(d + ".fifo"))
        self.assertFalse(edgenet.trim_hist(int(self.now) + 40 * 86400, p))

    def test_another_format_starts_anew(self):
        p = edgenet.hist_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write("timestamp,ip,proto,port,packets\n1,192.0.2.10,tcp,443,5\n")
        edgenet.append_hist({HA: {"fam": 4, "pk": 1, "by": 2, "pk_ru": 0, "gap": False}}, 1000, p)
        self.assertEqual(self.lines(), [edgenet.HEADER, "1000,%s,4,1,2,0" % HA])

    def test_the_history_of_the_file_is_the_one_of_the_round(self):
        """REV-Ш9 П-5: the lines carry the ``now`` the guard got; ``edge.load_history`` of a new process reads the same
        ticks, values and breaks the guard keeps in its memory."""
        edge.MEM.reset()
        self.addCleanup(edge.MEM.reset)
        node()
        seen = []
        real = edge.round

        def spy(st, m, sums, now):
            seen.append(now)
            return real(st, m, sums, now)
        with mock.patch.object(edge, "round", spy), mock.patch.object(collect, "_mono", lambda: self.mono), \
                mock.patch.object(collect, "_now", lambda: self.now):
            for k in range(6):
                self.mono += 120
                self.now += 120
                if k == 3:
                    self.nft.t.pop("ip kaskad")                    # a full apply: a break
                if "ip kaskad" in self.nft.t:
                    self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, k + 1)
                collect.MEM.edge_at = None
                collect._edge_round(state.load(), self.r, {})
        collect.MEM.reset()
        ts = sorted(set(int(x.split(",")[0]) for x in self.lines()[1:]))
        self.assertEqual(ts, seen)
        mem = dict((ip, (list(h.ts), list(h.val), list(h.brk))) for ip, h in edge.MEM.hist.items())
        edge.load_history(edgenet.hist_path(), int(self.now))
        self.assertEqual(dict((ip, (list(h.ts), list(h.val), list(h.brk))) for ip, h in edge.MEM.hist.items()), mem)
        self.assertEqual(sorted(mem), [HA, HB])
        self.assertEqual(mem[HA][2], [1, 0, 1, 0])               # two breaks: the start, the full apply

    def test_the_day_on_the_page_and_in_the_cli(self):
        node()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 3, by=3000)
        self.nft.bump("ip kaskad", "gw_edge", HA, "udp", HOP[0], 1, by=500, hi=HOP[1])
        self.tick()
        self.tick(step=3600)
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 1, by=200)
        self.tick()
        doc = edgenet.load_day()
        self.assertEqual(stat.S_IMODE(os.stat(edgenet.day_path()).st_mode), 0o600)
        self.assertEqual(sorted(doc["ips"][HA]["in"]), ["tcp:443", "udp:20000-20010", "udp:51820", "udp:8443"])
        self.assertEqual(doc["ips"][HA]["in"]["tcp:443"][-2:], [3000, 200])
        view = edgenet.day_view(self.now)
        self.assertEqual((view[HA]["day"], view[HA]["hours"][-2:], len(view[HA]["hours"]), view[HA]["ru"]),
                         (3700, [3500, 200], 24, False))
        self.assertEqual(view[HB]["day"], 0)                      # counted and silent: zeros, not «no data»
        self.assertEqual(edgenet.day_view(self.now + 86400), {})  # a day old: nothing to show
        with mock.patch.object(A, "machine", lambda runner, refresh=False, net=True: A.load_cache()), \
                mock.patch("time.time", lambda: self.now):
            d = A.collect(None, state.load())
        self.assertEqual(d["edge"][HA]["day"], 3700)
        page = A.page(state.load(), d)
        rows = dict((r["ip"], r) for r in page["v4"])
        self.assertEqual(rows[HA]["edge"], {"day": 3700, "hours": view[HA]["hours"], "ru": False})
        self.assertEqual(rows[HB]["edge"]["day"], 0)
        self.assertNotIn("edge", A.page(state.load(), dict(d, edge={}))["v4"][0])   # no day — no key

    def test_the_hours_move_with_the_clock(self):
        """The last tick at 12:59, the page at 13:01: the hours moved by one (the current hour — 0 so far)."""
        h = (int(self.now) // 3600 + 1) * 3600
        edgenet.write_day({"v": 1, "at": h - 60, "hour": h // 3600 - 1,
                           "ips": {HA: {"fam": 4, "ru": False, "in": {"tcp:443": [7] + [0] * 22 + [5]}}}})
        self.assertEqual(edgenet.day_view(h - 10)[HA]["hours"][-1:], [5])
        got = edgenet.day_view(h + 60)[HA]
        self.assertEqual((got["hours"][-2:], got["day"]), ([5, 0], 5))       # 7 is older than 24 hours now

    def test_z3_no_data_not_zeros_after_the_accounting_stopped(self):
        """REV З-3: the accounting stopped (the collector down, nft refusing again and again) — after 3 rounds the page,
        the CLI and MCP get no ``edge`` of the address («нет данных»), not hours of zeros up to now."""
        node()
        self.tick()
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 3, by=3000)
        self.tick()
        at = int(self.now)
        self.assertEqual(edgenet.day_view(at + 3 * 120)[HA]["day"], 3000)
        self.assertEqual(edgenet.day_view(at + 3 * 120 + 1), {})
        self.assertEqual(edgenet.day_view(at + 3600), {})
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 1, by=10)
        self.tick(step=3600)                                     # counted again: the day comes back
        self.assertEqual(edgenet.day_view(self.now)[HA]["day"], 3010)

    def test_z3_a_family_not_counted_is_no_data_too(self):
        """REV З-3: IPv6 not counted (its set read without counters) while IPv4 is — its addresses go from the view
        after 3 rounds, IPv4 stays."""
        node(v4=(HA, HB), v6=(X6, Y6))
        self.tick()
        self.nft.bump("ip6 kaskad6", "gw_edge6", X6, "tcp", 443, 1, by=50)
        self.tick()
        self.assertEqual(edgenet.day_view(self.now)[X6]["day"], 50)
        real = edgenet.set_of

        def bare(doc, name, f):
            s = real(doc, name, f)
            return dict(s, elems=dict((k, (None, None)) for k in s["elems"]), counted=False) if s and f == 6 else s
        with mock.patch.object(edgenet, "set_of", bare):
            for _ in range(4):
                self.tick()
        view = edgenet.day_view(self.now)
        self.assertEqual(sorted(view), [HA, HB])

    def test_p4_a_broken_first_line_never_stops_the_cut(self):
        """REV П-4: the first line of data broken (torn at the first write) — the cut still happens (the broken line
        goes with the old ones), else the file grows for good."""
        p = edgenet.hist_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        now = int(self.now)
        with open(p, "w", encoding="utf-8") as f:
            f.write("\n".join([edgenet.HEADER, "\x00\x00\x00,4,,"] +
                              ["%d,%s,4,1,1," % (now - 20 * 86400 + k, HA) for k in range(3)]) + "\n")
        edgenet.append_hist({HA: {"fam": 4, "pk": 1, "by": 2, "pk_ru": None, "gap": False}}, now, p)
        self.assertEqual(self.lines(), [edgenet.HEADER, "%d,%s,4,1,2," % (now, HA)])
        with open(p, "w", encoding="utf-8") as f:
            f.write(edgenet.HEADER + "\n")
        self.assertFalse(edgenet.trim_hist(now, p))             # the header alone: nothing to cut, not rewritten

    def test_the_family_off_leaves_the_day(self):
        node()
        self.tick()
        self.tick()
        self.assertTrue(os.path.exists(edgenet.day_path()))
        node(v4=(HA,))
        self.tick()
        self.assertFalse(os.path.exists(edgenet.day_path()))


class PageTest(EdgeCase):
    def test_no_file_no_key(self):
        st, m = node(v4=(HA, HB), v6=(X6,))
        with mock.patch.object(A, "machine", lambda runner, refresh=False, net=True: A.load_cache()):
            d = A.collect(None, st)
        self.assertNotIn("edge", d)
        page = A.page(st, d)
        self.assertFalse(any("edge" in r for r in page["v4"] + page["v6"]))

    def test_ipv6_rows_too(self):
        st, m = node(v4=(HA,), v6=(X6, Y6))
        self.tick()
        self.nft.bump("ip6 kaskad6", "gw_edge6", X6, "tcp", 443, 1, by=77)
        self.tick()
        with mock.patch.object(A, "machine", lambda runner, refresh=False, net=True: A.load_cache()), \
                mock.patch("time.time", lambda: self.now):
            d = A.collect(None, st)
        rows = dict((r["ip"], r) for r in A.page(st, d)["v6"])
        self.assertEqual((rows[X6]["edge"]["day"], rows[Y6]["edge"]["day"]), (77, 0))
        self.assertNotIn("edge", A.page(st, d)["v4"][0])


# ── 7. the rule «из России» ───────────────────────────────────────────────────────────────────────────────────

class RuRuleTest(unittest.TestCase):
    HEAD = 'iifname != "kgw-*" ct direction original ct state established'

    @staticmethod
    def bodies(rs):
        """The texts without the comment of their form (REV П-2), which must end each of them."""
        out = []
        for t, _ in rs:
            f = edgenet.form_of(t)
            assert f and t.endswith(' comment "%s"' % f), t
            out.append(t[:-len(' comment "%s"' % f)])
        return out

    def test_the_text_of_both_forms_and_without_lists(self):
        self.assertEqual(self.bodies(edgenet.rules(4)),
                         [self.HEAD + " ip daddr . meta l4proto . th dport @gw_edge"])
        concat = self.bodies(edgenet.rules(4, ru=True, form="concat"))
        plain = self.bodies(edgenet.rules(4, ru=True, form="plain"))
        self.assertEqual(concat[1], self.HEAD + " ip saddr . meta l4proto @gw_ru ip daddr . meta l4proto . th dport "
                                                "@gw_edge_ru")
        self.assertEqual(plain[1], self.HEAD + " ip saddr @gw_ru ip daddr . meta l4proto . th dport @gw_edge_ru")
        for text in (concat[1], plain[1]):                   # REV П-1: the source first — the element counts at lookup
            self.assertLess(text.index("@gw_ru"), text.index("@gw_edge_ru"))
        self.assertEqual(len(edgenet.rules(6, ru=True)), 1)  # IPv6: gw_ru is of IPv4

    def test_the_rule_in_the_script_follows_the_lists(self):
        live = {4: {"chain": None, "sets": {"gw_edge": None, "gw_edge_ru": None}}}
        with node_free() as (st, m):
            self.assertIn("@gw_edge", edgenet.script(st, m, live, ru=False))
            self.assertNotIn("@gw_ru", edgenet.script(st, m, live, ru=False))
            self.assertIn("ip saddr @gw_ru ip daddr", edgenet.script(st, m, live, ru=True, form="plain"))
            self.assertIn("ip saddr . meta l4proto @gw_ru ip daddr", edgenet.script(st, m, live, ru=True,
                                                                                     form="concat"))


# ── 8. gw disable ─────────────────────────────────────────────────────────────────────────────────────────────

class TeardownTest(unittest.TestCase):
    def live(self, edge_=True):
        chains = list(net.CHAINS) + (["gw_edge"] if edge_ else [])
        info = dict((n, {"kind": "set"}) for n in net.SETS + ("gw_aaaa",))
        info["gw_route"] = {"kind": "map"}
        if edge_:
            info.update({"gw_edge": {"kind": "set"}, "gw_edge_ru": {"kind": "set"}, "gw_dsnat": {"kind": "map"}})
        return {"chains": chains + ["fwd_pre"], "set_info": info}

    def test_the_objects_of_the_accounting_and_of_dsnat(self):
        lines = net.teardown_script(self.live()).splitlines()
        for x in ("flush chain ip kaskad gw_edge", "delete chain ip kaskad gw_edge", "delete set ip kaskad gw_edge",
                  "delete set ip kaskad gw_edge_ru", "delete map ip kaskad gw_dsnat", "delete table ip6 kaskad6"):
            self.assertIn(x, lines)
        i = lines.index("delete chain ip kaskad gw_edge")
        self.assertLess(lines.index("flush chain ip kaskad gw_edge"), i)
        for s in ("delete set ip kaskad gw_ru", "delete set ip kaskad gw_edge", "delete set ip kaskad gw_edge_ru"):
            self.assertLess(i, lines.index(s))               # its rule looks gw_ru up: the chain first

    def test_the_rest_is_as_before(self):
        """V6T (gw_aaaa), TT (its rules live in the gw_* chains) and the main part: without the objects of the
        accounting the script is the one before; with them — the same lines plus theirs."""
        before = net.teardown_script(self.live(False)).splitlines()
        self.assertFalse([x for x in before if "gw_edge" in x or "gw_dsnat" in x])
        self.assertIn("delete set ip kaskad gw_aaaa", before)
        with_ = net.teardown_script(self.live()).splitlines()
        self.assertEqual([x for x in with_ if "gw_edge" not in x and "gw_dsnat" not in x], before)
        self.assertNotIn("fwd_pre", " ".join(with_))
        self.assertEqual(net.teardown_script(None), "add table ip6 kaskad6\ndelete table ip6 kaskad6\n")


# ── 9. a refusal of nft ───────────────────────────────────────────────────────────────────────────────────────

class RefusalTest(EdgeCase):
    def test_refused_a_line_an_hour_no_error_nothing_changed(self):
        node()
        self.nft.fail = "Error: Could not process rule: Operation not supported\n"
        self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(self.nft.t, {})
        self.assertEqual(self.log().count("Учёт по адресам: nft — Error: Could not process rule: Operation not "
                                          "supported. Основные правила шлюза не тронуты"), 1)
        self.nft.fail = "Error: again\n"
        self.tick()
        self.assertEqual(self.log().count("Учёт по адресам: nft"), 1)            # once an hour
        self.assertEqual(self.tick()["sums"], {})                                 # made now — a base, no tick
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 2)
        self.assertEqual(self.tick()["sums"][HA]["pk"], 2)                        # counted from the making

    def test_an_unknown_end_is_a_base_not_a_count_from_0(self):
        """nft killed by the timeout after its commit: the set stands, yet the script «failed» — what it holds is of an
        unknown span; the next tick is a base, not a growth from 0."""
        node()
        self.nft.late = "timeout after 15 s\n"
        self.assertEqual(self.tick()["sums"], {})
        self.assertIn("ip kaskad", self.nft.t)
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 7)
        self.assertEqual(self.tick()["sums"], {})                                 # a base
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 1)
        self.assertEqual(self.tick()["sums"][HA]["pk"], 1)

    def test_p3_a_family_refused_never_holds_the_other_back(self):
        """REV П-3: the kernel refuses the objects of IPv6 (``kaskad6`` in a state of its own) every round — IPv4 is
        made and counted all the same (a transaction per family); the refusal — a line of the journal, its marker
        stays."""
        node(v4=(HA, HB), v6=(X6, Y6))
        self.nft.refuse = "ip6 kaskad6"
        self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(sorted(self.nft.elems("ip kaskad", "gw_edge")), els_of((HA, HB), hop=False))
        self.assertNotIn("ip6 kaskad6", self.nft.t)
        self.assertIn("Учёт по адресам: nft — /dev/stdin: Error: Could not process rule", self.log())
        self.nft.bump("ip kaskad", "gw_edge", HA, "tcp", 443, 2)
        got = self.tick()["sums"]
        self.assertEqual((sorted(got), got[HA]["pk"]), ([HA, HB], 2))
        self.assertTrue(os.path.exists(edgenet.marker(4)) and os.path.exists(edgenet.marker(6)))
        self.nft.refuse = None
        self.tick()
        self.assertEqual(sorted(self.nft.elems("ip6 kaskad6", "gw_edge6")), els_of((X6, Y6), hop=False))

    def test_reading_refused_nothing_written(self):
        node()
        self.r = sysrun.FakeRunner()
        self.r.on(["nft"], (1, "", "Error: Operation not permitted\n"))
        self.assertEqual(self.tick()["sums"], {})
        self.assertEqual(len(self.r.commands(["nft", "-f"])), 0)
        self.assertIn("Operation not permitted", self.log())


class EdgeRoundTest(EdgeCase):
    """``collect._edge_round``: every EDGE_EVERY s, the events of the guard into the feed, no guard — the files only,
    a failure — a line of the journal (the round goes on)."""

    def setUp(self):
        super().setUp()
        collect.MEM.reset()
        self.addCleanup(collect.MEM.reset)
        for p in (mock.patch.object(collect, "_mono", lambda: self.mono),
                  mock.patch.object(collect, "_now", lambda: self.now),
                  mock.patch.dict(collect._live_errors, clear=True)):       # «hourly» of other tests of the process
            p.start()
            self.addCleanup(p.stop)

    def round(self, step=120):
        self.mono += step
        self.now += step
        res = {"events": [{"kind": "other"}]}
        collect._edge_round(state.load(), self.r, res)
        return res

    def test_every_120_s_and_the_events_into_the_feed(self):
        node()
        got = []
        with mock.patch.object(edge, "round", lambda st, m, sums, now: got.append((sorted(sums), now)) or
                               [{"kind": "addr_dark", "ip": HB}]):
            self.round()                                     # the objects made: no sums, no guard
            res = self.round()
            self.assertEqual(res["events"], [{"kind": "other"}, {"kind": "addr_dark", "ip": HB}])
            self.assertEqual(got, [([HA, HB], self.now)])
            n = len(self.r.calls)
            self.assertEqual(self.round(step=119)["events"], [{"kind": "other"}])     # not yet
            self.assertEqual(len(self.r.calls), n)
            self.round(step=1)
            self.assertEqual(len(got), 2)

    def test_p5_the_ts_of_the_lines_is_the_now_of_the_round(self):
        """REV-Ш9 П-5: the lines of ``edge_ips.csv`` of a round carry the very ``now`` ``edge.round`` gets — the guard
        reads its history back by ``ts``."""
        node()
        got = []
        with mock.patch.object(edge, "round", lambda st, m, sums, now: got.append(now) or []):
            self.round()
            self.round()
            self.round(step=133)
        with open(edgenet.hist_path(), encoding="utf-8") as f:
            ts = sorted(set(int(line.split(",")[0]) for line in f.read().splitlines()[1:]))
        self.assertEqual(ts, got)
        self.assertEqual(len(got), 2)

    def test_no_guard_in_the_tree_the_files_only(self):
        import kaskad.gw as pkg
        node()
        with mock.patch.dict(sys.modules, {"kaskad.gw.edge": None}):
            delattr(pkg, "edge")                             # «from . import edge» — ImportError, as without the file
            try:
                with self.assertRaises(ImportError):
                    from kaskad.gw import edge as _  # noqa: F401
                self.round()
                res = self.round()
            finally:
                pkg.edge = edge
        self.assertEqual(res["events"], [{"kind": "other"}])
        self.assertTrue(os.path.exists(edgenet.hist_path()) and os.path.exists(edgenet.day_path()))

    def test_a_failure_never_stops_the_round(self):
        node()
        with mock.patch.object(edgenet, "tick", mock.Mock(side_effect=RuntimeError("boom"))):
            res = self.round()
        self.assertEqual(res["events"], [{"kind": "other"}])
        self.assertIn("GW collect: edge — RuntimeError: boom", self.log())
        with mock.patch.object(edge, "round", mock.Mock(side_effect=RuntimeError("bang"))):
            self.round()
            self.round()
        self.assertIn("GW collect: edge", self.log())


class CollectorRoundTest(s34.Node):
    """Тест 9 at the collector: the node of tests/test_mip_s34 (two addresses on eth0, the gateway applied by the fake
    nft of the main table). That nft takes none of our statements — the refusal of a real one: the main table is
    the same before and after the round of the accounting, the round goes on, a line in the journal."""

    def test_the_main_table_untouched(self):
        st, m = state.load(), A.load_cache()
        self.assertTrue(edgenet.wanted(st, m)["v4"], m)
        w = self.w
        before = (w.nft.json_table("kaskad", "ip"), copy.deepcopy(w.nft.tables6))
        collect.MEM.edge_at = None
        res = {}
        w.runner.calls = []
        collect._edge_round(st, w.runner, res)
        self.assertEqual((w.nft.json_table("kaskad", "ip"), w.nft.tables6), before)
        self.assertEqual(res, {})
        lists = [" ".join(a[3:]) for a in w.runner.commands(["nft", "-j", "list"])]
        self.assertEqual(lists, ["chain ip kaskad gw_edge", "set ip kaskad gw_edge", "set ip kaskad gw_edge_ru"])
        self.assertEqual(len(w.runner.commands(["nft", "-f"])), 1)
        self.assertIn("Учёт по адресам: nft", self.log())
        out = collect.tick(w.runner)
        self.assertTrue(out.get("enabled"))
        self.assertNotIn("error", out)

    def test_the_round_of_the_collector_runs_it(self):
        collect.MEM.edge_at = None
        self.w.runner.calls = []
        out = collect.tick(self.w.runner)
        self.assertTrue(out.get("enabled"))
        self.assertIn(["nft", "-j", "list", "chain", "ip", "kaskad", "gw_edge"], self.w.runner.commands(["nft"]))
        self.assertTrue([i for a, i in self.w.runner.calls if a[:2] == ["nft", "-f"] and "gw_edge" in (i or "")])
        self.assertNotIn(["nft", "-j", "list", "ruleset"], self.w.runner.commands(["nft"]))


if __name__ == "__main__":
    unittest.main()
