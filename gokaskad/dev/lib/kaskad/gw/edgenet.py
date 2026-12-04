"""Учёт по адресам (3.3.7.17 Ш8; handoff/SPEC-IP2-2026-11-03.md §4.1, Р-29, Р-30, Р-36).

Счётчики «адрес × протокол × порт» на пакеты установленных соединений, которые начала другая сторона (не клиентский
интерфейс ``kgw-*``): раз в 120 с сборщик (``collect._edge_round``) читает их, считает приросты, суммы по адресу —
``edge_ips.csv`` (сторож Ш9 ``edge.round`` судит по ним) и сутки по часам — ``edge_day.json`` (страница «Адреса»,
``gw addresses --json``, MCP ``gateway_addresses``).

Объекты — свои базовые цепочки и наборы **отдельной транзакцией** (Р-36), основной скрипт шлюза, ``update_lines`` и
``kaskad.nft`` их не знают (байт в байт прежние на любом узле)::

    table ip kaskad {
        set gw_edge    { type ipv4_addr . inet_proto . inet_service; flags interval; counter; }
        set gw_edge_ru { type ipv4_addr . inet_proto . inet_service; flags interval; counter; }
        chain gw_edge  { type filter hook prerouting priority -149; policy accept;
            iifname != "kgw-*" ct direction original ct state established ip daddr . ip protocol . th dport @gw_edge
            iifname != "kgw-*" ct direction original ct state established ip saddr . ip protocol @gw_ru \
                ip daddr . ip protocol . th dport @gw_edge_ru        # только при списках России (Р-26, REV П-1)
        }
    }
    table ip6 kaskad6 { set gw_edge6 { type ipv6_addr . …; }  chain gw_edge6 { … ip6 daddr … @gw_edge6 } }

* семейство — только при ≥ 2 принимающих адресах этого семейства на машине (Р-29): узел 1×IPv4 + 1×IPv6 объектов не
  получает и ни одной команды nft учёта не выполняет;
* элементы — принимающие адреса (IPv4 — локальный: облачный NAT считается по частному, пишется публичный) × порты
  входов (``mip.inbound_ports``: диапазон прыжков Hysteria2 — один элемент; порт 80, SSH и переадресации — никогда);
  счётчик элемента растёт при поиске в наборе — правило «из России» сначала ищет источник в ``gw_ru``, потом адрес;
* −149 — после ``gw_pre`` (−150): пакет, который отбросило правило «Приём» (Ш3), сюда не доходит;
* ``ensure`` правит только разницу с живым (``add/delete element``, ``flush chain`` — только когда правила другие,
  **никогда** ``flush set`` — счётчики живут в элементах); ничего не изменилось — ни одного ``nft -f``; стало < 2 —
  ``flush chain``, ``delete chain``, затем ``delete set``; транзакция — своя у каждого семейства (отказ IPv6 не держит
  IPv4); отказ nft — строка журнала ``gw_edge.log.nft`` раз в час, основные правила и круг сборщика не тронуты;
* у правила — комментарий ``kaskad-edge <хеш текста>``: правило другой версии (иной HEAD, маска клиентских
  интерфейсов) с теми же наборами переписывается (``flush chain`` + ``add rule``); элементы без счётчиков —
  строка ``gw_edge.log.count`` раз в час;
* чтение — только свои объекты (``nft -j list chain|set``), никогда ``list ruleset``/``list table`` (там 15 тыс.
  диапазонов ``gw_ru``);
* полное применение шлюза удаляет таблицу (``nft.py`` «delete table») — ``ensure`` вернёт объекты за ≤ 120 с;
  такой тик (и тик позже 3 × 120 с, и первый тик процесса) — разрыв наблюдения (``gap``), не тишина.

Договор с Ш9 (``edge.round(st, m, sums, now)``): ``sums = {ip: {"fam": 4|6, "pk", "by", "pk_ru": int | None, "gap":
bool}}`` — приросты пакетов и байт за тик по публичному адресу; ``pk_ru`` — «из России» (IPv4 при списках, правило
стояло весь тик), иначе None; ``gap`` — перед тиком разрыв наблюдения. В ``sums`` — каждый принимающий адрес
семейства, у которого есть элементы (и молчащий: нули). Строки ``edge_ips.csv`` пишутся с тем же ``now``, что уходит в
``edge.round`` (REV-Ш9 П-5): история процесса и файла совпадают.

Машинные файлы ``paths.gw_var_dir()`` (в копию не идут; 0600; без перехода по ссылке):

* ``edge_ips.csv`` — ``timestamp,ip,fam,packets,bytes,packets_ru`` (Р-30); дописывание раз в 120 с; строка
  ``ts,ip,fam,,,`` — разрыв перед следующей строкой адреса; срез строк старше 15 суток — когда самой старой больше 16
  суток (не чаще раза в сутки);
* ``edge_day.json`` — ``{"v": 1, "at": ts, "hour": ts // 3600, "ips": {ip: {"fam", "ru": bool, "at": ts, "in":
  {"tcp:443" | "udp:20000-30000": [24 числа байт]}}}}`` — матрица «адрес × вход» по часам за сутки (последний — текущий
  час); ``at`` адреса — последний тик, который его посчитал: не считался дольше 3 кругов — ``day_view`` его не отдаёт
  («нет данных», не нули).

Метка ``/run/kaskad/gw/edge4.on``/``edge6.on`` — «объекты семейства могут стоять в ядре»: после перезапуска сборщика
узел, где адресов стало < 2, снимает их; без метки и без двух адресов учёт не выполняет ни одной команды.

Откат на 3.3.7.15: её полное применение удаляет ``ip kaskad`` (и пересоздаёт ``ip6 kaskad6``) — объекты уходят; до
него цепочки только считают (``policy accept``); файлы 3.3.7.15 не читает."""

import errno
import hashlib
import ipaddress
import json
import os
import re
import socket
import stat
import tempfile

from .. import nft, paths, util
from . import model, net

TABLE = nft.TABLE                       # ip kaskad
TABLE6 = net.TABLE6                     # ip6 kaskad6
CHAIN = "gw_edge"
SET = "gw_edge"
SET_RU = "gw_edge_ru"
CHAIN6 = "gw_edge6"
SET6 = "gw_edge6"
HOOK = "type filter hook prerouting priority -149; policy accept;"
HOOK_KEY = ("filter", "prerouting", -149)      # as ``nft -j`` prints the chain (type, hook, prio)
TYPES = {4: ["ipv4_addr", "inet_proto", "inet_service"], 6: ["ipv6_addr", "inet_proto", "inet_service"]}
SPECS = dict((f, "type %s; counter;" % " . ".join(t)) for f, t in TYPES.items())
HEAD = 'iifname != "%s" ct direction original ct state established' % net.CLIENT_IFACES
FAMS = {4: {"key": "v4", "table": TABLE, "chain": CHAIN, "sets": (SET, SET_RU), "daddr": "ip daddr"},
        6: {"key": "v6", "table": TABLE6, "chain": CHAIN6, "sets": (SET6,), "daddr": "ip6 daddr"}}
# A set key cannot use ``meta l4proto`` on every kernel (6.8.0-151 refuses it in a concatenation);
# the payload expression of the family is accepted everywhere and means the same here.
PROTOS = {4: "ip protocol", 6: "ip6 nexthdr"}
EVERY = 120                             # s: one round of the accounting (= edge.TICK, collect.EDGE_EVERY)
GAP_TICKS = 3                           # a round later than 3 × EVERY after the last one — a break of the observation
KEEP_DAYS = 15                          # = edge.RETENTION_DAYS
DAY = 86400
HOURS = 24
HIST_NAME = "edge_ips.csv"              # = edge.HIST_NAME (a test compares them)
HEADER = "timestamp,ip,fam,packets,bytes,packets_ru"
DAY_NAME = "edge_day.json"
LOG_EVERY = 3600                        # s: one line of the journal per kind at most
NFT_TIMEOUT = 15


def hist_path():
    return os.path.join(paths.gw_var_dir(), HIST_NAME)


def day_path():
    return os.path.join(paths.gw_var_dir(), DAY_NAME)


def marker(f):
    return os.path.join(paths.gw_run_dir(), "edge%d.on" % f)


# ── what is counted (Р-29) ──────────────────────────────────────────────────

def _pairs4(st, v):
    """[(public, local)] of the IPv4 that take connections and are on the machine now: ``addresses.in`` (Ш3) or, without
    a choice, every public one (an interface, a NAT pair, one added by hand with its local address); one local — one
    public (the first). Sorted by the local address."""
    from . import addresses, mip
    if v is None:
        return []
    lst = mip.in_list(st)
    cand = lst if lst is not None else list(v.get("pub") or {}) + [e["ip"] for e in addresses.manual_list(st)]
    out, seen = [], set()
    for ip in cand:
        loc = mip.local_of(st, v, ip)
        if loc and loc not in seen:
            seen.add(loc)
            out.append((ip, loc))
    return sorted(out, key=lambda x: ipaddress.IPv4Address(x[1]))


def _list6(st, m):
    """[IPv6] that take connections and are on the machine now (``addresses.in6`` or, without a choice, every global one
    of the cache), sorted."""
    from . import addresses
    out = []
    rows6 = m.get("addresses6") if isinstance(m, dict) else None
    for a in rows6 if isinstance(rows6, list) else []:
        ip = addresses.canon6(a.get("ip")) if isinstance(a, dict) and isinstance(a.get("ip"), str) else None
        if ip and addresses.is_public6(ip) and ip not in out:
            out.append(ip)
    lst = addresses.in6_list(st)
    if lst is not None:
        out = [ip for ip in out if ip in lst]
    return sorted(out, key=ipaddress.IPv6Address)


def wanted(st, m):
    """{"v4": bool, "v6": bool} — the accounting of a family is on: the gateway is on and ≥ 2 addresses of that family
    take connections on the machine (Р-29); IPv6 — not with IPv6 off in the kernel. ``m`` — the cache of «Адреса
    сервера» (None: nothing known — nothing counted)."""
    from . import mip
    if not model.enabled(st or {}):
        return {"v4": False, "v6": False}
    return {"v4": len(_pairs4(st, mip.view(m))) >= 2, "v6": len(_list6(st, m)) >= 2 and not net.ipv6_off()}


def _ports(st):
    """[(proto, lo, hi)] of the inbounds (``mip.inbound_ports`` without the environment of a session: the collector and a
    CLI in SSH draw the same set); port 80, SSH and the forwards never."""
    from . import mip
    return mip.inbound_ports(st, env={})


def elements(st, v):
    """[(local, proto, lo, hi)] of ``gw_edge``: the local IPv4 that take connections × the ports of the inbounds."""
    ps = _ports(st)
    return [(loc, p, lo, hi) for _, loc in _pairs4(st, v) for p, lo, hi in ps]


def elements6(st, m):
    """[(ip, proto, lo, hi)] of ``gw_edge6``."""
    ps = _ports(st)
    return [(ip, p, lo, hi) for ip in _list6(st, m) for p, lo, hi in ps]


def elem_text(k):
    ip, proto, lo, hi = k
    return "%s . %s . %d" % (ip, proto, lo) if lo == hi else "%s . %s . %d-%d" % (ip, proto, lo, hi)


def in_key(k):
    """The inbound of an element in ``edge_day.json``: "tcp:443", "udp:20000-30000"."""
    return "%s:%d" % (k[1], k[2]) if k[2] == k[3] else "%s:%d-%d" % (k[1], k[2], k[3])


def _with_form(body):
    """The text of a rule with its comment — the form of the text (REV П-2: ``nft -j`` of a rule of another HEAD or
    mask of the client interfaces differs from ours only there; the signature compares the sets alone)."""
    return '%s comment "kaskad-edge %s"' % (body, hashlib.sha1(body.encode("utf-8")).hexdigest()[:12])


def form_of(text):
    """The comment of ``_with_form`` in the text of a rule (None — none)."""
    m = re.search(r' comment "([^"]*)"$', text or "")
    return m.group(1) if m else None


def rules(f, ru=False, form=None, ranges=()):
    """[(text, signature)] of the chain of family ``f``: the count of every packet (exact ports via set lookup, port
    ranges via scalar counter rules — avoiding concat+interval ``nft_set_pipapo``); with the lists of Russia (IPv4 only)
    the count «из России» — the source looked up in gw_ru FIRST (an element counts at the lookup, REV П-1)."""
    d = FAMS[f]
    main = d["sets"][0]
    out = [(_with_form("%s %s . %s . th dport @%s" % (HEAD, d["daddr"], PROTOS[f], main)), ((main, "concat"),))]
    plain = (form or net.ru_form()) == "plain"
    src = ("ip saddr @%s" % net.RU) if plain else ("ip saddr . %s @%s" % (PROTOS[4], net.RU))
    if f == 4 and ru:
        out.append((_with_form("%s %s ip daddr . %s . th dport @%s" % (HEAD, src, PROTOS[4], SET_RU)),
                    ((net.RU, "plain" if plain else "concat"), (SET_RU, "concat"))))
    for ip, proto, lo, hi in sorted(ranges):
        out.append((_with_form("%s %s %s %s dport %d-%d counter" % (HEAD, d["daddr"], ip, proto, lo, hi)),
                    (("range", ip, proto, lo, hi),)))
        if f == 4 and ru:
            out.append((_with_form("%s %s %s %s %s dport %d-%d counter" % (HEAD, src, d["daddr"], ip, proto, lo, hi)),
                        ((net.RU, "plain" if plain else "concat"), ("range_ru", ip, proto, lo, hi))))
    return out


# ── reading (only our own objects) ─────────────────────────────────────────

def _absent(res):
    return res.rc not in (0, 127) and "No such file or directory" in ((res.err or "") + (res.out or ""))


def _items(doc):
    items = doc.get("nftables") if isinstance(doc, dict) else None
    return [it for it in items if isinstance(it, dict)] if isinstance(items, list) else []


def _range_from_expr(exprs, f=None):
    """Extract (ip, proto, lo, hi), (packets, bytes), ru_sig_or_None from a scalar port-range counter rule."""
    if not isinstance(exprs, list):
        return None
    ip, proto, lo, hi, pk, by, ru_ref = None, None, None, None, None, None, None
    has_cnt = False
    for e in exprs:
        if not isinstance(e, dict):
            continue
        cnt = e.get("counter")
        if isinstance(cnt, dict):
            has_cnt = True
            pk, by = _cnt(cnt.get("packets")), _cnt(cnt.get("bytes"))
            continue
        mt = e.get("match")
        if not isinstance(mt, dict):
            continue
        left, right, op = mt.get("left"), mt.get("right"), mt.get("op")
        if isinstance(right, str) and right.startswith("@"):
            if right[1:] == net.RU:
                ru_ref = (net.RU, "concat" if isinstance(left, dict) and "concat" in left else "plain")
            else:
                return None
            continue
        if isinstance(left, dict) and (left.get("meta") or {}).get("key") == "l4proto" and right in ("tcp", "udp"):
            proto = right
            continue
        pl = left.get("payload") if isinstance(left, dict) else None
        if not isinstance(pl, dict):
            continue
        fld, ppl = pl.get("field"), pl.get("protocol")
        if fld == "daddr" and op == "==" and ppl in ("ip", "ip6"):
            fam = f or (4 if ppl == "ip" else 6)
            if (fam == 4 and ppl == "ip") or (fam == 6 and ppl == "ip6"):
                ip = _addr(right, fam)
        elif fld == "dport" and ppl in ("tcp", "udp", "th"):
            p_name = ppl if ppl in ("tcp", "udp") else proto
            if op == "==" and isinstance(right, dict) and isinstance(right.get("range"), list) and len(right["range"]) == 2:
                lo = _port1(right["range"][0], p_name)
                hi = _port1(right["range"][1], p_name)
                proto = p_name
            elif op == ">=":
                lo = _port1(right, p_name)
                proto = p_name
            elif op == "<=":
                hi = _port1(right, p_name)
                proto = p_name
    if ip is None or proto not in ("tcp", "udp") or lo is None or hi is None or lo >= hi:
        return None
    if not has_cnt or pk is None or by is None:
        return (ip, proto, lo, hi), (None, None), ru_ref
    return (ip, proto, lo, hi), (pk, by), ru_ref


def _sig(exprs):
    out = []
    for e in exprs if isinstance(exprs, list) else []:
        mt = e.get("match") if isinstance(e, dict) else None
        right = mt.get("right") if isinstance(mt, dict) else None
        if isinstance(right, str) and right.startswith("@"):
            left = mt.get("left")
            out.append((right[1:], "concat" if isinstance(left, dict) and "concat" in left else "plain"))
    if any(n in (SET, SET_RU, SET6) for n, _ in out):
        return tuple(out)
    rng = _range_from_expr(exprs)
    if rng is not None:
        key, _, ru_ref = rng
        return (ru_ref, ("range_ru",) + key) if ru_ref else (("range",) + key,)
    return tuple(out)


def _chain_ranges(doc, name, f):
    main, ru, counted = {}, {}, True
    for it in _items(doc):
        r = it.get("rule")
        if isinstance(r, dict) and r.get("chain") == name:
            got = _range_from_expr(r.get("expr"), f)
            if got is None:
                continue
            key, (pk, by), ru_ref = got
            if pk is None or by is None:
                counted = False
            if ru_ref:
                ru[key] = (pk, by)
            else:
                main[key] = (pk, by)
    return {"main": main, "ru": ru, "counted": counted}


def chain_of(doc, name):
    """``nft -j list chain`` -> {"hook": (type, hook, prio), "rules": [signature], "forms": [comment | None]} | None (no
    such chain)."""
    hook, rs, forms = None, [], []
    for it in _items(doc):
        ch, r = it.get("chain"), it.get("rule")
        if isinstance(ch, dict) and ch.get("name") == name:
            hook = (ch.get("type"), ch.get("hook"), ch.get("prio"))
        elif isinstance(r, dict) and r.get("chain") == name:
            rs.append(_sig(r.get("expr")))
            forms.append(r.get("comment") if isinstance(r.get("comment"), str) else None)
    return None if hook is None else {"hook": hook, "rules": rs, "forms": forms}


def _addr(x, f):
    if isinstance(x, dict) and isinstance(x.get("range"), list) and len(x["range"]) == 2 and x["range"][0] == \
            x["range"][1]:
        x = x["range"][0]
    if isinstance(x, dict) and isinstance(x.get("prefix"), dict) and x["prefix"].get("len") == (32 if f == 4 else 128):
        x = x["prefix"].get("addr")
    if not isinstance(x, str):
        return None
    try:
        a = ipaddress.ip_address(x.strip())
    except ValueError:
        return None
    return str(a) if a.version == f else None


_PROTOS = {6: "tcp", 17: "udp", "tcp": "tcp", "udp": "udp"}


def _port1(x, proto):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x if 0 < x < 65536 else None
    if isinstance(x, str):
        s = x.strip()
        if s.isdigit():
            return _port1(int(s), proto)
        try:
            return socket.getservbyname(s, proto)      # a name, if a version of nft prints one
        except (OSError, TypeError):
            return None
    return None


def _key(val, f):
    """An element of ``nft -j`` (``{"concat": [ip, proto, port | {"range": [lo, hi]}]}``) -> (ip, proto, lo, hi) | None."""
    c = val.get("concat") if isinstance(val, dict) else None
    if not isinstance(c, list) or len(c) != 3:
        return None
    ip = _addr(c[0], f)
    proto = _PROTOS.get(c[1]) if isinstance(c[1], (int, str)) and not isinstance(c[1], bool) else None
    if ip is None or proto is None:
        return None
    if isinstance(c[2], dict) and isinstance(c[2].get("range"), list) and len(c[2]["range"]) == 2:
        lo, hi = _port1(c[2]["range"][0], proto), _port1(c[2]["range"][1], proto)
    else:
        lo = hi = _port1(c[2], proto)
    if lo is None or hi is None or lo > hi:
        return None
    return (ip, proto, lo, hi)


def _cnt(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def set_of(doc, name, f):
    """``nft -j list set`` -> {"type", "flags", "elems": {(ip, proto, lo, hi): (packets, bytes)}, "counted": bool} |
    None (no such set). An element without a counter — (None, None) and ``counted`` False; one that does not read
    (another form, rubbish) — left out."""
    for it in _items(doc):
        s = it.get("set")
        if not isinstance(s, dict) or s.get("name") != name:
            continue
        elems, counted = {}, True
        raw = s.get("elem")
        for x in raw if isinstance(raw, list) else []:
            val, c = x, None
            if isinstance(x, dict) and isinstance(x.get("elem"), dict):
                val, c = x["elem"].get("val"), x["elem"].get("counter")
            k = _key(val, f)
            if k is None:
                continue
            pk = _cnt(c.get("packets")) if isinstance(c, dict) else None
            by = _cnt(c.get("bytes")) if isinstance(c, dict) else None
            if pk is None or by is None:
                pk = by = None
                counted = False
            elems[k] = (pk, by)
        return {"type": s.get("type"), "flags": s.get("flags"), "elems": elems, "counted": counted}
    return None


def _json(runner, argv):
    """-> (doc | None, error | None): no such object — (None, None)."""
    res = runner.run(argv, timeout=NFT_TIMEOUT)
    if res.ok:
        try:
            return json.loads(res.out or "{}"), None
        except ValueError:
            return None, "nft -j: not JSON"
    if _absent(res):
        return None, None
    return None, ((res.err or res.out or "").strip().splitlines() or ["rc %d" % res.rc])[0][:300]


def read(runner, fams=(4, 6)):
    """The live objects of the accounting of ``fams``: {4: {"chain": chain_of | None, "sets": {name: set_of | None}},
    6: {…}, "err": None | the first error of nft}. Only ``nft -j list chain|set`` of our own objects. The first error
    ends the reading (REV П-1: a hung nft costs the round one timeout, not five; the round ends on it anyway)."""
    out = {"err": None}
    for f in fams:
        d = FAMS[f]
        fam, tname = d["table"].split()
        doc, err = _json(runner, [nft.NFT, "-j", "list", "chain", fam, tname, d["chain"]])
        if err:
            out["err"] = err
            return out
        live = {"chain": chain_of(doc, d["chain"]) if doc is not None else None, "sets": {}}
        if doc is not None:
            rng = _chain_ranges(doc, d["chain"], f)
            if rng["main"] or rng["ru"]:
                live["ranges"] = rng
        for name in d["sets"]:
            doc, err = _json(runner, [nft.NFT, "-j", "list", "set", fam, tname, name])
            if err:
                out["err"] = err
                return out
            live["sets"][name] = set_of(doc, name, f) if doc is not None else None
        out[f] = live
    return out


def rows(got):
    """The flat rows of ``read``: [{"local", "fam", "proto", "lo", "hi", "pk", "by", "ru"}] — ``ru`` the packets of the
    element in gw_edge_ru (None: no such element, IPv6)."""
    out = []
    for f in (4, 6):
        live = got.get(f) if isinstance(got, dict) else None
        if not live:
            continue
        sets = live["sets"]
        rng = live.get("ranges") or {}
        main = dict((sets.get(FAMS[f]["sets"][0]) or {"elems": {}})["elems"])
        main.update(rng.get("main") or {})
        rus = dict(((sets.get(SET_RU) or {"elems": {}})["elems"]) if f == 4 else {})
        if f == 4:
            rus.update(rng.get("ru") or {})
        for k in sorted(main):
            pk, by = main[k]
            out.append({"local": k[0], "fam": f, "proto": k[1], "lo": k[2], "hi": k[3], "pk": pk, "by": by,
                        "ru": rus[k][0] if k in rus else None})
    return out


# ── the transaction of the accounting (Р-36) ───────────────────────────────

def _type_ok(info, f):
    t = (info or {}).get("type")
    if isinstance(t, list):
        return [str(x) for x in t] == TYPES[f]
    if isinstance(t, str):
        return " ".join(t.split()) == " . ".join(TYPES[f])
    return True                                         # a form we do not know: never deleted on a guess


def _flags_ok(info):
    fl = (info or {}).get("flags")
    return "interval" not in fl if isinstance(fl, list) else True


def _fam_plan(f, want, live, els, rs):
    """-> (lines, fresh): ``fresh`` — the main set is made by the script (its counters start at 0)."""
    d = FAMS[f]
    T, C = d["table"], d["chain"]
    ch, sets = live["chain"], live["sets"]
    out = []
    if not want:                                        # < 2 addresses (REV П-3): the chain first, then its sets
        if ch is not None:
            out += ["flush chain %s %s" % (T, C), "delete chain %s %s" % (T, C)]
        out += ["delete set %s %s" % (T, n) for n in d["sets"] if sets.get(n) is not None]
        return out, False
    if ch is not None and tuple(ch["hook"]) != HOOK_KEY:
        return ["flush chain %s %s" % (T, C), "delete chain %s %s" % (T, C)], False   # made anew next round
    bad = [n for n in d["sets"] if sets.get(n) is not None and not (_type_ok(sets[n], f) and _flags_ok(sets[n]))]
    if bad:                                             # a set of another type: its rules let go of it, it goes
        return ((["flush chain %s %s" % (T, C)] if ch is not None else []) +
                ["delete set %s %s" % (T, n) for n in bad]), False
    if ch is None or any(sets.get(n) is None for n in d["sets"]):
        out += ["add table %s" % T, "add chain %s %s { %s }" % (T, C, HOOK)]
        out += ["add set %s %s { %s }" % (T, n, SPECS[f]) for n in d["sets"]]
    keys = [k for k in els if k[2] == k[3]]
    wantset = set(keys)
    for n in d["sets"]:
        cur = (sets.get(n) or {}).get("elems") or {}
        gone = sorted(k for k in cur if k not in wantset)
        new = [k for k in keys if k not in cur]
        if gone:
            out.append("delete element %s %s { %s }" % (T, n, ", ".join(elem_text(k) for k in gone)))
        if new:
            out.append("add element %s %s { %s }" % (T, n, ", ".join(elem_text(k) for k in new)))
    if ch is None or list(ch["rules"]) != [s for _, s in rs] or \
            list(ch.get("forms") or []) != [form_of(text) for text, _ in rs]:
        if ch is not None:
            out.append("flush chain %s %s" % (T, C))
        out += ["add rule %s %s %s" % (T, C, text) for text, _ in rs]
    return out, sets.get(d["sets"][0]) is None


def _ru_on():
    try:
        return net.ru_wanted() != 0
    except Exception:                                   # noqa: BLE001 — no lists readable: no count «из России»
        return False


def plan(st, m, live, form=None, ru=None):
    """{"lines": [nft lines], "by": {f: [its lines]}, "fresh": {f: bool}} for the families ``live`` holds
    (``read``). ``ru`` — the lists of Russia are loaded (None: ``net.ru_wanted() != 0``), ``form`` — of gw_ru (None:
    ``net.ru_form()``)."""
    from . import mip
    want = wanted(st, m)
    ru = _ru_on() if ru is None else ru
    res = {"lines": [], "by": {}, "fresh": {}}
    for f in (4, 6):
        if f not in live or (f == 6 and net.ipv6_off()):
            continue
        els = elements(st, mip.view(m)) if f == 4 else elements6(st, m)
        rs = rules(f, ru=ru, form=form, ranges=[k for k in els if k[2] != k[3]])
        lines, fresh = _fam_plan(f, want[FAMS[f]["key"]], live[f], els, rs)
        res["lines"] += lines
        res["by"][f] = lines
        res["fresh"][f] = fresh
    return res


def script(st, m, live, form=None, ru=None):
    """The one transaction of the accounting (Р-36) — "" when the live objects are already as wanted."""
    lines = plan(st, m, live, form, ru)["lines"]
    return "\n".join(lines) + "\n" if lines else ""


def ensure(runner, st, m, got, form=None, ru=None):
    """By the answer of ``read``: ``plan`` → ``nft -f -`` apart from ``nft.apply`` (the main table is never part of it:
    a refused transaction changes nothing), one transaction per family (REV П-3: a family the kernel refuses never holds
    the other back). -> {"ok": every family done, "err": the first error, "script", "fresh", "done": {f: its
    transaction went through (or nothing to do)}}."""
    p = plan(st, m, got, form, ru)
    text = "\n".join(p["lines"]) + "\n" if p["lines"] else ""
    out = dict(p, ok=True, err=None, script=text, done={})
    for f in (4, 6):
        if f not in p["by"]:
            continue
        out["done"][f] = True
        if not p["by"][f]:
            continue
        res = runner.run([nft.NFT, "-f", nft.STDIN], input="\n".join(p["by"][f]) + "\n", timeout=NFT_TIMEOUT)
        if not res.ok:
            out["ok"] = out["done"][f] = False
            out["err"] = out["err"] or ((res.err or res.out or "").strip().splitlines() or ["rc %d" % res.rc])[0][:300]
    return out


# ── the memory of the collector process ────────────────────────────────────

def _main_live(f, live):
    ch = (live or {}).get("chain")
    s = ((live or {}).get("sets") or {}).get(FAMS[f]["sets"][0])
    return bool(ch and tuple(ch["hook"]) == HOOK_KEY and rules(f)[0][1] in ch["rules"] and s is not None)


def _ru_live(live):
    ch = (live or {}).get("chain")
    if not (ch and any(sig and sig[-1] == (SET_RU, "concat") for sig in ch["rules"])
            and ((live or {}).get("sets") or {}).get(SET_RU) is not None):
        return False
    rng = live.get("ranges") or {}
    return set(rng.get("main") or ()) <= set(rng.get("ru") or ())


def _delta(cur, prev):
    """The growth of a counter: a new element — all of it; less than before (the element made again) — the current
    value (REV П-2: a reset after which the value is ≥ the old one undercounts one tick)."""
    if prev is None or cur < prev:
        return cur
    return cur - prev


class Mem(object):
    """What the collector keeps between rounds of the accounting (``collect.MEM.edge``)."""

    def __init__(self):
        self.prev = {4: None, 6: None}      # {key: (pk, by, ru)} read last; {} — made by us since; None — not known
        self.gap = {4: True, 6: True}       # the next tick of the family follows a break of the observation
        self.at = {4: None, 6: None}        # mono of the last read of the family
        self.have = {4: None, 6: None}      # objects may stand in the kernel (None: the marker of /run is asked)
        self.told = {}                      # kind -> mono of the last line of the journal

    def maybe(self, f):
        if self.have[f] is None:
            self.have[f] = os.path.exists(marker(f))
        return self.have[f]

    def tell(self, kind, mono, key, **kw):
        if self.told.get(kind) is not None and mono - self.told[kind] < LOG_EVERY:
            return
        self.told[kind] = mono
        util.log_tr(key, **kw)


def measure(mem, st, m, got, want, mono):
    """The read counters -> (sums, per_in): ``sums`` of the Ш8 contract, ``per_in`` {ip: {in_key: bytes}} of the tick.
    A family counts only when the last read of it is known (``mem.prev``; {} — made by the last ensure) and its rule
    stands now: our objects are written by our transaction alone, right after a read — a rule standing now stood the
    whole tick (a rule that went with the full apply took its set along). Else the next tick of it is a break
    (``gap``); «из России» — only when its rule stands too."""
    from . import mip
    v = mip.view(m)
    acc = {4: dict((loc, pub) for pub, loc in _pairs4(st, v)),   # REV З-1: the public of the pair the element is of
           6: dict((ip, ip) for ip in _list6(st, m))}
    sums, per_in = {}, {}
    for f in (4, 6):
        if f not in got:
            continue
        live = got[f]
        main = live["sets"].get(FAMS[f]["sets"][0])
        rus = dict(((live["sets"].get(SET_RU) or {"elems": {}})["elems"]) if f == 4 else {})
        rng = live.get("ranges") or {}
        if f == 4:
            rus.update(rng.get("ru") or {})
        cur = {}
        for k, (pk, by) in ((main or {}).get("elems") or {}).items():
            cur[k] = (pk, by, rus[k][0] if k in rus else None)
        for k, (pk, by) in (rng.get("main") or {}).items():
            cur[k] = (pk, by, rus[k][0] if k in rus else None)
        counted = main is not None and main["counted"] and rng.get("counted", True)
        if want[FAMS[f]["key"]]:                        # REV З-2: no counters read — said, not silence
            for name in FAMS[f]["sets"]:
                s = live["sets"].get(name)
                if s is not None and not s["counted"]:
                    mem.tell("count", mono, "gw_edge.log.count", set="%s %s" % (FAMS[f]["table"], name))
                    break
            else:
                if not rng.get("counted", True):
                    mem.tell("count", mono, "gw_edge.log.count", set="%s %s" % (FAMS[f]["table"], FAMS[f]["chain"]))
        ok = want[FAMS[f]["key"]] and counted and _main_live(f, live) and mem.prev[f] is not None
        if ok:
            gap = mem.gap[f] or mem.at[f] is None or mono - mem.at[f] > GAP_TICKS * EVERY
            ru_ok = f == 4 and _ru_live(live)
            noru = set()
            for k in sorted(cur):
                pub = acc[f].get(k[0])
                if pub is None:
                    continue                            # an element going away this round: no longer taken
                pk, by, ru = cur[k]
                p0 = mem.prev[f].get(k)
                s = sums.setdefault(pub, {"fam": f, "pk": 0, "by": 0, "pk_ru": 0 if ru_ok else None, "gap": gap})
                s["pk"] += _delta(pk, p0[0] if p0 else None)
                b = _delta(by, p0[1] if p0 else None)
                s["by"] += b
                if ru_ok and ru is not None and pub not in noru:
                    s["pk_ru"] += _delta(ru, p0[2] if p0 and p0[2] is not None else None)
                elif ru_ok:
                    noru.add(pub)                       # an element missing in gw_edge_ru: «из России» not known
                    s["pk_ru"] = None
                per_in.setdefault(pub, {})
                per_in[pub][in_key(k)] = per_in[pub].get(in_key(k), 0) + b
            mem.gap[f] = False
        else:
            mem.gap[f] = True
        mem.prev[f] = cur if counted else None
        mem.at[f] = mono
    return sums, per_in


def _after(mem, res, got):
    """A set made by the transaction of its family counts from 0; a flushed chain resets scalar port-range rule
    counters to 0 while keeping exact-port set counters; a refused transaction changed nothing (what was read
    stands)."""
    for f in (4, 6):
        if f not in got or not res["done"].get(f):
            continue
        if res["fresh"].get(f):
            mem.prev[f] = {}
        elif isinstance(mem.prev[f], dict) and \
                ("flush chain %s %s" % (FAMS[f]["table"], FAMS[f]["chain"])) in res["by"].get(f, ()):
            mem.prev[f] = dict((k, v) for k, v in mem.prev[f].items() if k[2] == k[3])


def _mark(f, on):
    p = marker(f)
    try:
        if on:
            if not os.path.exists(p):
                util.atomic_write(p, "", 0o600)
        elif os.path.lexists(p):
            os.unlink(p)
    except OSError:
        pass


# ── the files ──────────────────────────────────────────────────────────────

def _dir(p):
    d = os.path.dirname(p)
    if not os.path.isdir(d):
        os.makedirs(d, 0o700, exist_ok=True)


NB = getattr(os, "O_NONBLOCK", 0)                 # a FIFO in place of a file never hangs the collector


def _open_ro(p):
    """A regular file read, never through a link; anything else (none, a link, a FIFO, a directory) — None."""
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | NB)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return os.fdopen(fd, "r", encoding="utf-8", errors="replace")


def hist_lines(sums, now):
    """The lines of ``edge_ips.csv`` of one tick (the same ``now`` as ``edge.round``): a break — ``ts,ip,fam,,,`` before
    the line of its address."""
    out = []
    for ip in sorted(sums, key=lambda x: (":" in x, ipaddress.ip_address(x))):
        s = sums[ip]
        if s.get("gap"):
            out.append("%d,%s,%d,,," % (now, ip, s["fam"]))
        out.append("%d,%s,%d,%d,%d,%s" % (now, ip, s["fam"], s["pk"], s["by"],
                                          "" if s.get("pk_ru") is None else "%d" % s["pk_ru"]))
    return out


def _ts_of(line):
    head = line.split(",", 1)[0].strip()
    return int(head) if head.isdigit() else None


def trim_hist(now, p=None):
    """The lines older than KEEP_DAYS days go when the oldest is older than KEEP_DAYS + 1 (so at most once a day); a
    file of another format (its first line is not HEADER) starts anew. -> True:
    rewritten. A link instead of the file is never followed."""
    p = hist_path() if p is None else p
    f = _open_ro(p)
    if f is None:
        return False                                    # none, or a link (``append_hist`` refuses it at the open)
    cut = now - KEEP_DAYS * DAY
    with f:
        first = f.readline().rstrip("\r\n")
        if first == HEADER:
            line = f.readline()
            if not line:
                return False                            # the header alone
            ts = _ts_of(line)
            if ts is not None and ts >= now - (KEEP_DAYS + 1) * DAY:
                return False                            # a broken first line (REV П-4) — rewritten: else never cut
        _dir(p)
        fd, tmp = tempfile.mkstemp(prefix=".tmp.", dir=os.path.dirname(p))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                out.write(HEADER + "\n")
                if first == HEADER:
                    for line in f:
                        ts = _ts_of(line)
                        if ts is not None and ts >= cut and line.endswith("\n"):
                            out.write(line)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(tmp, 0o600)
            os.rename(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return True


def append_hist(sums, now, p=None):
    """The lines of a tick appended to ``edge_ips.csv`` (0600, the header in a new file; a link or not a regular file —
    OSError, nothing written). -> the lines written."""
    p = hist_path() if p is None else p
    lines = hist_lines(sums, now)
    if not lines:
        return 0
    trim_hist(now, p)
    _dir(p)
    fd = os.open(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | NB, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode):
            raise OSError(errno.EINVAL, "%s is not a regular file" % HIST_NAME)
        if s.st_mode & 0o777 != 0o600:
            os.fchmod(fd, 0o600)
        data = (("" if s.st_size else HEADER + "\n") + "".join(x + "\n" for x in lines)).encode("utf-8")
        while data:
            n = os.write(fd, data)
            data = data[n:]
    finally:
        os.close(fd)
    return len(lines)


def _hours(v):
    if not isinstance(v, list) or len(v) != HOURS:
        return None
    if not all(isinstance(x, int) and not isinstance(x, bool) and x >= 0 for x in v):
        return None
    return list(v)


def _ipc(x):
    try:
        return str(ipaddress.ip_address(x)) if isinstance(x, str) else None
    except ValueError:
        return None


def _ts(x):
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else None


def load_day(p=None):
    """``edge_day.json`` read softly: {"at", "hour", "ips": {ip: {"fam", "ru", "at", "in": {key: [24]}}}} | None (none,
    a link, broken). ``at`` of an address — the last tick that counted it (none in the file — the ``at`` of the day)."""
    f = _open_ro(day_path() if p is None else p)
    if f is None:
        return None
    try:
        with f:
            doc = json.loads(f.read(1 << 22) or "{}")
    except (ValueError, OSError):
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("hour"), int) or not isinstance(doc.get("at"), int):
        return None
    ips = {}
    for ip, e in (doc.get("ips") or {}).items() if isinstance(doc.get("ips"), dict) else ():
        if _ipc(ip) != ip or not isinstance(e, dict) or e.get("fam") not in (4, 6):
            continue
        ins = dict((k, _hours(a)) for k, a in (e.get("in") or {}).items()
                   if isinstance(k, str) and isinstance(e.get("in"), dict))
        ips[ip] = {"fam": e["fam"], "ru": e.get("ru") is True, "at": _ts(e.get("at")) or doc["at"],
                   "in": dict((k, a) for k, a in ins.items() if a)}
    return {"at": doc["at"], "hour": doc["hour"], "ips": ips}


def _shift(a, k):
    return a[k:] + [0] * k if k < HOURS else [0] * HOURS


def update_day(doc, sums, per_in, now, fams=(4, 6)):
    """The day with one tick in it (pure): the hours moved to ``now`` (the last one is the current hour), the bytes of
    the tick added to the current hour by address × inbound; the addresses of a family no longer counted (``fams`` —
    those counted) go; an address not counted and with nothing left in its day goes. ``at`` of an address — ``now``
    when the tick counted it, else as it was (REV З-3: ``day_view`` tells «no data» from silence by it)."""
    hour = now // 3600
    out = {"v": 1, "at": now, "hour": hour, "ips": {}}
    if doc:
        k = hour - doc["hour"] if hour > doc["hour"] else 0
        for ip, e in doc["ips"].items():
            if e["fam"] not in fams:
                continue
            ins = dict((key, _shift(a, k)) for key, a in e["in"].items())
            ins = dict((key, a) for key, a in ins.items() if any(a) or key in per_in.get(ip, {}))
            if ins or ip in sums:
                out["ips"][ip] = {"fam": e["fam"], "ru": e["ru"], "at": e.get("at") or doc["at"], "in": ins}
    for ip, s in sums.items():
        e = out["ips"].setdefault(ip, {"fam": s["fam"], "ru": False, "in": {}})
        e["at"] = now
        e["ru"] = s.get("pk_ru") is not None
        for key, b in per_in.get(ip, {}).items():
            a = e["in"].setdefault(key, [0] * HOURS)
            a[-1] += b
    return out


def write_day(doc, p=None):
    p = day_path() if p is None else p
    if not doc["ips"]:
        if os.path.lexists(p):
            os.unlink(p)
        return
    util.atomic_write(p, json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n", 0o600)


def day_view(now=None, p=None):
    """{ip: {"day": bytes, "hours": [24 numbers of bytes, the last — the current hour], "ru": bool}} of the page
    «Адреса» and ``gw addresses --json`` (SPEC-IP2 §4.1): the day of ``edge_day.json`` moved to ``now``; ``ru`` — the
    address was counted «из России» at the last tick. No file, a day older than a day — {}; an address not counted for
    more than GAP_TICKS rounds (the collector stopped, nft refuses, its family is not counted) — left out: «нет
    данных», not hours of zeros up to ``now`` (REV З-3)."""
    import time
    now = int(time.time() if now is None else now)
    doc = load_day(p)
    if doc is None or now - doc["at"] >= DAY:
        return {}
    k = now // 3600 - doc["hour"] if now // 3600 > doc["hour"] else 0
    out = {}
    for ip, e in doc["ips"].items():
        if now - e["at"] > GAP_TICKS * EVERY:
            continue
        hours = [0] * HOURS
        for a in e["in"].values():
            hours = [x + y for x, y in zip(hours, _shift(a, k))]
        out[ip] = {"day": sum(hours), "hours": hours, "ru": e["ru"]}
    return out


# ── one round of the collector ─────────────────────────────────────────────

def tick(runner, st, now, mono, mem):
    """One round of the accounting (``collect._edge_round``, every EVERY s): read our objects → the growth of the tick
    → ``ensure`` by the same reading → ``edge_ips.csv`` and ``edge_day.json``. -> {"m": the cache, "sums": the Ш8
    contract (may be {}), "now": the time of the lines}. A node with < 2 addresses of each family and no marker — not
    one command. The errors of nft and of the files are lines of the journal (hourly); never raises for them."""
    from . import addresses
    m = addresses.load_cache()
    want = wanted(st, m)
    out = {"m": m, "sums": {}, "now": now}
    if mem.have[6] is not False and net.ipv6_off() and mem.maybe(6):
        _mark(6, False)                                 # no IPv6 in the kernel: no ip6 table, nothing can stand
        mem.have[6] = False
    fams = [f for f in (4, 6) if (want[FAMS[f]["key"]] or mem.maybe(f)) and not (f == 6 and net.ipv6_off())]
    if not fams:
        return out
    got = read(runner, fams)
    if got["err"]:
        for f in fams:
            mem.gap[f], mem.prev[f] = True, None
        mem.tell("nft", mono, "gw_edge.log.nft", err=util.redact(got["err"]))
        return out
    sums, per_in = measure(mem, st, m, got, want, mono)
    for f in fams:
        if want[FAMS[f]["key"]]:
            _mark(f, True)                              # before the objects: a restart finds what it must take down
            mem.have[f] = True
    res = ensure(runner, st, m, got)
    _after(mem, res, got)
    if not res["ok"]:
        mem.tell("nft", mono, "gw_edge.log.nft", err=util.redact(res["err"]))
    for f in fams:
        if not want[FAMS[f]["key"]] and res["done"].get(f):
            _mark(f, False)
            mem.have[f] = False
    try:                                                # the history of the guard and the day — each on its own
        if sums:
            append_hist(sums, now)
    except OSError as e:
        mem.tell("file", mono, "gw_edge.log.file", err=util.redact(e))
    try:
        on = tuple(f for f in (4, 6) if want[FAMS[f]["key"]])
        day = load_day()
        if sums or (day is not None and any(e["fam"] not in on for e in day["ips"].values())):
            write_day(update_day(day, sums, per_in, now, on))
    except OSError as e:
        mem.tell("file", mono, "gw_edge.log.file", err=util.redact(e))
    out["sums"] = sums
    return out
