"""The choice of an exit for a device and the pins (SPEC-stage1-exits §4.4–4.5, §2.2, §2.6; SPEC-exit-groups §2.7;
T2). A pure function: no command, no file, no clock.

    assign(devices_by_group, states, policy, pins, metrics, node, now) -> Decision
    pick_new(device_id, gid, states, policy, metrics) -> exit id | None   the same rule for processes outside the
                                                                          collector (hooks, ops._apply, the panel)

``devices_by_group`` {gid: [{"id": device id, "fail": route.fail, "exit": E (a route «exit:E» whose E is unfit)}]} —
the active devices whose route resolves into the group (``pool``/``group:G``; ``exit:E`` when E of G is unfit);
``states``  {eid: "ok"|"degraded"|"standby"|"off"|"unknown"} or {eid: ExitHealth};
``policy``  the effective exit policy (``policy.load``);
``pins``    the document of ``pins.json`` ({"version", "groups": {gid: {pins, tier_good_since, active_tier,
            last_step}}, "gw_all"}) or None;
``metrics`` {eid: {"kind": "awg"|"xray", "rtt": ms, "x_norm": rtt / norm, "speed_mbps", "load": 0..1,
            "quota": bool, "conns": observed inbound sessions or pin count when unavailable}};
``node``    {"offline": bool, "ru_offline": bool, "local": ("YYYY-MM-DD", "HH:MM") — the time of the node (§3.7) for
            the night rebalance, "regroup": {gid} — «Разложить заново» of these groups this round (F14),
            "connections": {device id: observed inbound sessions} or None before a fresh sample};
``now``     wall seconds (``since``, ``tier_good_since`` — clamped to ≤ now on read, §3.4).

Decision::

    {"version": 1, "groups": {gid: {"pins": {dev: {"exit", "tier", "since", "why"}}, "active_tier": tid | None,
                                    "tier_good_since": {tid: ts}, "last_step": None | "direct" | "block",
                                    "last_since": ts | None, "night_on": date | None, "told_tier": tid | None,
                                    "steps": {dev: "exit" | "last_direct" | "last_block"},
                                    "ranks": {tid: rows(tier)}}},
     "states": {eid: state}, "moves": [{"device", "group", "from", "to", "why"}],
     "gw_all": "gx-<id>" | "direct" | "block" | None, "gw_all_exit": eid | None, "dns_via": "main" | gid | "direct"
     | "none", "events": [...]}

Inside a group: the active tier — the first tier with a good («ok») exit; none — the first with a degraded one; then
one «в запасе»; nothing — the last step of the group (``fail``: block | direct). «Снят» is never used. The hash of
«even» is the one of 3.3.3 (``exits.hrw``): with the weights 1 the first choice after the update is that of 3.3.3.
"""

import copy
import hashlib
import math

from . import exits, latency, policy as P

CLASSES = ("ok", "degraded", "standby")        # B2: good -> degraded -> in reserve
NIGHT_WINDOW_MIN = 15                           # the night rebalance runs once in [at, at + 15 min) of the node
# q16: relative inter-exit smart balancing inside the active tier with hysteresis (anti-flap)
SMART_RTT_RATIO = 1.5                           # peer must be >= 1.5x faster RTT (cur >= 1.5 * cand)
SMART_RTT_MIN_DIFF_MS = 30.0                    # ...and >= 30 ms absolute improvement
SMART_LOSS_DIFF_PCT = 10.0                      # peer has >= 10 percentage points lower loss
SMART_LOSS_WORSE_MAX = 2.0                      # never switch to a peer with > 2 pp higher loss
SMART_SPEED_RATIO = 2.0                         # peer has >= 2x higher speed (when speed measured on both)
SMART_HOLD_S = 60                               # sustained duration (s) before switching pinned clients
SMART_HOLD_ROUNDS = 3                           # sustained rounds before switching pinned clients
_CLASS_RANK = {"ok": 0, "degraded": 1, "standby": 2, "unknown": 3, "off": 4}


def _state(states, eid):
    s = (states or {}).get(eid)
    if isinstance(s, dict):
        s = s.get("state")
    return s if s in ("ok", "degraded", "standby", "off", "unknown") else "off"


def _seen(states, eid):
    """The state an exit counts as for what it already has (§4.2): «unknown» — as its last known state (``shown`` of
    ExitHealth; a bare «unknown» or one never known — «unknown»); the rest — itself. New devices go by ``_state``:
    an «unknown» exit never gets them."""
    s = _state(states, eid)
    if s == "unknown":
        rec = (states or {}).get(eid)
        shown = rec.get("shown") if isinstance(rec, dict) else None
        if shown in ("ok", "degraded", "standby", "off"):
            return shown
    return s


def _score(device_id, eid, w):
    """−w / ln(h) with h = (x + 1) / (2^64 + 1) of the hash of 3.3.3 — strictly inside (0, 1)."""
    x = int(hashlib.sha1(("%s|%s" % (device_id, eid)).encode("utf-8")).hexdigest()[:16], 16)
    h = (x + 1) / float(2 ** 64 + 1)
    return -float(w) / math.log(h)


def hrw(key, ids, weights=None):
    """The weighted rendezvous choice among ``ids`` for ``key`` (ties — the smaller id, as ``exits.hrw``)."""
    best = None
    for eid in sorted(ids):
        w = (weights or {}).get(eid, 1)
        s = _score(key, eid, w if w and w > 0 else 1)
        if best is None or s > best[0]:
            best = (s, eid)
    return best[1] if best else None


def _tiers(grp):
    return [t for t in (grp or {}).get("tiers") or [] if isinstance(t, dict)]


def _klass(states, grp, seen=False):
    """(index of the active tier, its class) — the first tier with an exit of the best class; (None, None) —
    nothing usable in the group (the last step). ``seen`` — «unknown» as its last known state (``_seen``): what the
    group stands on; without — what a new device can get."""
    tiers = _tiers(grp)
    of = _seen if seen else _state
    for k in CLASSES:
        for i, t in enumerate(tiers):
            if any(of(states, e) == k for e in t.get("exits") or []):
                return i, k
    return None, None


def _cands(states, grp, i, k):
    if i is None:
        return []
    return [e for e in _tiers(grp)[i].get("exits") or [] if _state(states, e) == k]


def spread_cands(states, grp):
    """«по соединениям» (§4.5): the exits a new connection of the group may take now — those of the best class in the
    first tier that has it (``_klass`` without ``seen``: never an «unknown» one). One answer for the kernel
    (``net.spread_marks``) and for xray (``xray._vless_live``): both on the same tier (КТ1 Н7)."""
    i, k = _klass(states, grp) if grp else (None, None)
    return _cands(states, grp, i, k) if grp else []


def _kind(metrics, eid):
    k = ((metrics or {}).get(eid) or {}).get("kind")
    return "xray" if k in ("xray", "vless") else (k or "awg")


def _num(v):
    """A finite number (NaN or infinity of a measure — none: the rows below always end)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _conns(metrics, eid):
    """Active connection count of ``eid`` for ``least_conn`` mode (F17), or None."""
    m = (metrics or {}).get(eid) or {}
    for k in ("conns", "connections", "active_conns"):
        v = m.get(k)
        if _num(v) and v >= 0:
            return float(v)
    return None


def _loss(metrics, eid):
    """Recent probe loss percent (0..100) of ``eid``, or None."""
    v = ((metrics or {}).get(eid) or {}).get("loss")
    return float(v) if _num(v) and 0 <= v <= 100 else None


def _group_metrics(grp, states, metrics):
    """Use one source across the group's best-response tiers, including smart moves and previews.
    Keep the independent TCP series for other consumers (rules, proxy and plain TCP groups)."""
    # The domestic probe set explicitly omits HTTP.
    if not metrics or ((grp.get("checks") or {}).get("targets") or grp.get("role")) == "ru":
        return metrics
    # gw-all ranks the node's own requests even when devices use even / per-connection distribution.
    # The device methods themselves never read latency in those modes.
    _, selected = latency.comparable(metrics, [e for e in P.exits_of(grp) if _state(states, e) in CLASSES])
    return selected


def _rtt_mode(ids, metrics):
    """Tagged candidates need fresh readings from a single source. Legacy pure API keeps its units."""
    ms = [(metrics or {}).get(e) or {} for e in ids]
    if any("rtt_kind" in m for m in ms):
        src = ms[0].get("rtt_kind")
        if src not in ("tcp", "http") or any(m.get("rtt_kind") != src or not latency.valid(m.get("rtt")) for m in ms):
            return None
        if src == "tcp" and any(m.get("kind") == "awg" or m.get("udp") for m in ms):
            return None
        return "rtt"
    return "rtt" if len({_kind(metrics, e) for e in ids}) == 1 else "x_norm"


def relative_better(cur, cand, states, tier, metrics):
    """True iff ``cand`` in the same tier is meaningfully better than pinned exit ``cur`` (q16):
    compares exits relative to each other by state class, packet loss, RTT/x_norm ratio with hysteresis,
    and speed ratio — never recommending a switch toward worse state or higher loss."""
    if not cur or not cand or cur == cand:
        return False
    s_cur, s_cand = _seen(states, cur), _state(states, cand)
    r_cur, r_cand = _CLASS_RANK.get(s_cur, 4), _CLASS_RANK.get(s_cand, 4)
    if r_cand > r_cur:
        return False
    if r_cand < r_cur:
        return True
    l_cur, l_cand = _loss(metrics, cur), _loss(metrics, cand)
    if l_cur is not None and l_cand is not None:
        if l_cand > l_cur + SMART_LOSS_WORSE_MAX:
            return False
        if l_cur - l_cand >= SMART_LOSS_DIFF_PCT:
            return True
    m_cur = (metrics or {}).get(cur) or {}
    m_cand = (metrics or {}).get(cand) or {}
    tol_ms = max(float((tier or {}).get("tolerance_ms", 30) or 0), SMART_RTT_MIN_DIFF_MS)
    tol_pct = max(0.0, float((tier or {}).get("tolerance_pct", 20) or 0) / 100.0)
    ratio = max(1.0 + tol_pct, SMART_RTT_RATIO)
    compare = _rtt_mode((cur, cand), metrics)
    sat = s_cur == "ok" and latency.saturated(m_cur, l_cur)
    if compare == "rtt" and not sat:
        c_rtt, n_rtt = m_cur.get("rtt"), m_cand.get("rtt")
        if _num(c_rtt) and _num(n_rtt) and n_rtt > 0:
            if c_rtt >= n_rtt * ratio and (c_rtt - n_rtt) >= tol_ms:
                return True
    elif compare == "x_norm" and not sat:
        c_xn, n_xn = m_cur.get("x_norm"), m_cand.get("x_norm")
        if _num(c_xn) and _num(n_xn) and n_xn > 0:
            if c_xn >= n_xn * ratio:
                return True
    c_sp, n_sp = m_cur.get("speed_mbps"), m_cand.get("speed_mbps")
    if not sat and _num(c_sp) and _num(n_sp) and c_sp > 0 and n_sp >= c_sp * SMART_SPEED_RATIO:
        if compare == "rtt":
            c_rtt, n_rtt = m_cur.get("rtt"), m_cand.get("rtt")
            if _num(c_rtt) and _num(n_rtt) and (n_rtt > c_rtt + tol_ms or (c_rtt > 0 and n_rtt > c_rtt * 1.25)):
                return False
        elif compare == "x_norm":
            c_xn, n_xn = m_cur.get("x_norm"), m_cand.get("x_norm")
            if _num(c_xn) and _num(n_xn) and c_xn > 0 and n_xn > c_xn * 1.25:
                return False
        return True
    return False


def smart_pick(dev, cur, cands, states, tier, metrics):
    """Best peer exit in ``cands`` that meaningfully beats ``cur`` (``relative_better``), chosen deterministically
    via HRW among top qualifying peers; None when ``cur`` stays within hysteresis margin."""
    better = [e for e in cands if e != cur and relative_better(cur, e, states, tier, metrics)]
    if not better:
        return None
    r = _ranked(better, tier, metrics)
    top = [x["id"] for x in r["rows"][0]] if r["rows"] else better
    # If multiple peers tie on RTT in Row 1, narrow to the fastest speed peers when speed is known
    sp = dict((e, float(((metrics or {}).get(e) or {}).get("speed_mbps"))) for e in top
              if _num(((metrics or {}).get(e) or {}).get("speed_mbps")) and ((metrics or {}).get(e) or {})["speed_mbps"] > 0)
    if len(sp) == len(top) and len(top) > 1:
        best_sp = max(sp.values())
        fast = [e for e in top if sp[e] >= best_sp / SMART_SPEED_RATIO]
        if fast:
            top = fast
    return hrw(dev, top)


def _tol(best, tier, use):
    """The tolerance of «equal» responses from ``best``: max(tolerance_ms, tolerance_pct of it) by ``rtt``; pct only by
    ``x_norm`` (a tier of both kinds)."""
    tol_pct = best * float(tier.get("tolerance_pct", 20) or 0) / 100.0
    return max(float(tier.get("tolerance_ms", 30) or 0), tol_pct) if use == "rtt" else tol_pct


def _capacity_w(cands, metrics):
    out = {}
    for e in cands:
        m = (metrics or {}).get(e) or {}
        sp, ld = m.get("speed_mbps"), m.get("load")
        if isinstance(sp, (int, float)) and sp > 0:
            ld = ld if isinstance(ld, (int, float)) and 0 <= ld <= 1 else 0
            out[e] = max(sp * (1 - ld), 1e-6)
    return out


def _mean(w):
    """The mean of the weights of the measured exits (``_capacity_w``) — the weight of one without a test; none — 1."""
    return sum(w.values()) / float(len(w)) if w else 1


def manual(tier):
    """«По порядку (вручную)» (PLAN-order §3): the tier's ``order`` is «manual» — new devices go to the first exit of
    the list among those of the best class; ``method`` (and its weights, tolerance) stays for the way back."""
    return isinstance(tier, dict) and tier.get("order") == "manual"


def _row(ids, v=None, share=None):
    return [{"id": e, "v": (v or {}).get(e), "share": (share or {}).get(e, 0.0)} for e in ids]


def _ranked(cands, tier, metrics, per_conn=False):
    """The rows of «strength» of ``cands`` (the exits of one class, in the order of the tier) — ONE computation for
    what the panel shows and what ``_choose`` picks (PLAN-order §2):

    * ``by``: «even» | «rtt» | «x_norm» | «weights» | «capacity» | «least_conn» | «manual» | «per_connection»;
    * ``queue``: True — only the first row gets new devices (best_rtt, manual); False — shares over every row;
    * ``rows``: [[{"id", "v", "share"}…]…] — equal exits in one row, in the order of the tier inside a row;
    * ``nometric``: ids without the measure the method needs (best_rtt: never chosen while another has one);
    * ``nodata``: the method needs measures and none has them — one row, chosen as «even» (as before).

    best_rtt — row 1: the least response and all within ``_tol`` of it (``equal`` of 3.3.7.13), row 2: the same among
    the rest from their least, … (the queue if row 1 drops out); weights — by the weight (``hrw``: not above 0 — 1),
    equal weights one row; capacity — by speed × (1 − load), within tolerance_pct of the leader of the row one row;
    the exits without a speed test — ``v`` None, ``wait`` True («ждёт теста скорости»), the weight and the share of the
    MEAN of the measured ones (owner 03.11: weight 1 against Mbit/s gave a new exit ≈ 1 % — every new device went to
    the measured ones until its first test) and their place in the rows — that of the mean too: the row of the measured
    near it, not a tail of rows below them (BRIEF-fix-groups-exits п. 5; «в очереди» / «меряю…» of «Измерить скорость
    всех» are such exits — ``collect._metrics_of``)."""
    ids = []
    for e in cands:
        if e not in ids:
            ids.append(e)
    tier = tier if isinstance(tier, dict) else {}
    res = {"by": "even", "queue": False, "rows": [], "nometric": [], "nodata": False}
    if not ids:
        return res
    n = float(len(ids))
    even = dict((e, 1 / n) for e in ids)
    if per_conn:
        return dict(res, by="per_connection", rows=[_row(ids, share=even)])
    if manual(tier):
        return dict(res, by="manual", queue=True,
                    rows=[_row([e], {e: i + 1}, {e: 1.0 if i == 0 else 0.0}) for i, e in enumerate(ids)])
    m = tier.get("method", "even")
    pos = dict((e, i) for i, e in enumerate(ids))
    if m == "best_rtt":
        use = _rtt_mode(ids, metrics)
        if not use:
            return dict(res, by="rtt", queue=True, nodata=True, rows=[_row(ids, share=even)])
        vals = dict((e, ((metrics or {}).get(e) or {}).get(use)) for e in ids)
        vals = dict((e, v) for e, v in vals.items() if _num(v))
        if not vals:
            return dict(res, by=use, queue=True, nodata=True, rows=[_row(ids, share=even)])
        losses = dict((e, _loss(metrics, e)) for e in vals)
        known_l = [v for v in losses.values() if v is not None]
        if len(known_l) >= 2 and max(known_l) - min(known_l) >= SMART_LOSS_DIFF_PCT:
            min_l = min(known_l)
            low_l = [e for e in vals if losses[e] is None or losses[e] < min_l + SMART_LOSS_DIFF_PCT]
            high_l = [e for e in vals if e not in low_l]
            groups = [low_l, high_l] if low_l and high_l else [list(vals)]
        else:
            groups = [list(vals)]
        rows = []
        for grp_ids in groups:
            rest = sorted(grp_ids, key=lambda e: (vals[e], pos[e]))
            while rest:
                best = vals[rest[0]]
                tol = _tol(best, tier, use)
                row = rest[:1] + [e for e in rest[1:] if vals[e] <= best + tol]
                rest = [e for e in rest if e not in row]
                row.sort(key=lambda e: pos[e])
                share = dict((e, 1.0 / len(row)) for e in row) if not rows else {}
                rows.append(_row(row, vals, share))
        return dict(res, by=use, queue=True, rows=rows, nometric=[e for e in ids if e not in vals])
    if m == "least_conn":
        vals = dict((e, _conns(metrics, e)) for e in ids)
        vals = dict((e, v) for e, v in vals.items() if v is not None)
        if not vals:
            return dict(res, by="least_conn", queue=True, nodata=True, rows=[_row(ids, share=even)])
        # Equal session counts tie. RTT/speed tolerance does not apply to discrete connections.
        buckets = {}
        for e, v in vals.items():
            buckets.setdefault(v, []).append(e)
        rows = []
        for v in sorted(buckets):
            row = buckets[v]
            share = dict((e, 1.0 / len(row)) for e in row) if not rows else {}
            rows.append(_row(row, vals, share))
        return dict(res, by="least_conn", queue=True, rows=rows, nometric=[e for e in ids if e not in vals])
    if m == "weights":
        ws = tier.get("weights") or {}
        ws = ws if isinstance(ws, dict) else {}
        w = dict((e, ws.get(e, 1)) for e in ids)
        w = dict((e, v if _num(v) and v > 0 else 1) for e, v in w.items())
        tot = float(sum(w.values()))
        rows = []
        for v in sorted(set(w.values()), reverse=True):
            rows.append(_row([e for e in ids if w[e] == v], w, dict((e, w[e] / tot) for e in ids)))
        return dict(res, by="weights", rows=rows)
    if m == "capacity":
        cw = _capacity_w(ids, metrics)
        if not cw:
            return dict(res, by="capacity", nodata=True, rows=[_row(ids, share=even)])
        w = dict((e, cw.get(e, _mean(cw))) for e in ids)
        tot = float(sum(w.values()))
        share = dict((e, w[e] / tot) for e in ids)
        pct = float(tier.get("tolerance_pct", 20) or 0) / 100.0
        rest = sorted(ids, key=lambda e: (-w[e], pos[e]))     # an exit without a test stands at the mean
        rows = []
        while rest:
            lead = w[rest[0]]
            row = rest[:1] + [e for e in rest[1:] if w[e] >= lead * (1 - pct)]
            rest = [e for e in rest if e not in row]
            row.sort(key=lambda e: pos[e])
            rows.append([x if x["id"] in cw else dict(x, wait=True) for x in _row(row, cw, share)])
        return dict(res, by="capacity", rows=rows)
    return dict(res, rows=[_row(ids, share=even)])


def _pick(key, r, tier):
    """The exit for ``key`` by the rows ``r`` of ``_ranked``: manual — the first; a queue — HRW over the first row;
    shares — HRW over every row with the weights of the method (the hash and weights of 3.3.7.13)."""
    rows = r["rows"]
    if not rows:
        return None
    if r["by"] == "manual":
        return rows[0][0]["id"]
    if r["queue"]:
        return hrw(key, [x["id"] for x in rows[0]])
    ids = [x["id"] for row in rows for x in row]
    if r["by"] == "weights":
        return hrw(key, ids, tier.get("weights") or {})
    if r["by"] == "capacity" and not r["nodata"]:
        got = dict((x["id"], x["v"]) for row in rows for x in row if x["v"] is not None)
        mean = _mean(got)                               # «ждёт теста скорости»: as the mean of the measured (_ranked)
        return hrw(key, ids, dict((x["id"], x["v"] if x["v"] is not None else mean) for row in rows for x in row))
    return hrw(key, ids)


def _best_rtt(key, cands, tier, metrics):
    """The exits of one kind with the least response, those within max(tolerance_ms, tolerance_pct) of it equal ->
    HRW among them; a tier of both kinds — by x_norm (pct only). No data — HRW among all."""
    t = dict(tier or {}, method="best_rtt")
    t.pop("order", None)
    return _pick(key, _ranked(cands, t, metrics), t)


def _choose(key, cands, tier, metrics):
    if not cands:
        return None
    return _pick(key, _ranked(cands, tier, metrics), tier)


def rows(tier, states, metrics, per_conn=False, *, selected=False):
    """The rows of «strength» of a tier for the panel, the CLI and MCP (PLAN-order §2.1) — the same ``_ranked`` the
    choice goes by. Taking part — the exits of the best class present in the tier («ok», else «degraded», else «в
    запасе»; for the active tier — exactly the candidates of ``_cands``); the others — ``out`` with the reason: their
    state, or «nometric» (no measure while the method needs one). ``per_conn`` — «по соединениям» (one row, the flag
    of the order is not looked at). -> {"by", "queue", "order": "auto"|"manual", "klass", "rows", "out", "nodata"}."""
    tier = tier if isinstance(tier, dict) else {}
    ex = []
    for e in tier.get("exits") or []:
        if isinstance(e, str) and e not in ex:
            ex.append(e)
    k = next((c for c in CLASSES if any(_state(states, e) == c for e in ex)), None)
    cands = [e for e in ex if _state(states, e) == k] if k else []
    # Standalone rows() also supports a single mixed tier. Full decisions already selected the group source.
    if not selected and not per_conn and tier.get("method") == "best_rtt":
        metrics = _group_metrics({"tiers": [tier]}, states, metrics)
    r = _ranked(cands, tier, metrics, per_conn)
    out = []
    for e in ex:
        if e not in cands:
            out.append({"id": e, "why": _state(states, e)})
        elif e in r["nometric"]:
            out.append({"id": e, "why": "nometric"})
    view = {"by": r["by"], "queue": r["queue"], "order": "manual" if manual(tier) and not per_conn else "auto",
            "klass": k, "rows": r["rows"], "out": out, "nodata": r["nodata"]}
    if r["by"] == "rtt" and any("rtt_kind" in ((metrics or {}).get(e) or {}) for e in cands):
        view["rtt_kind"] = "http" if all((metrics.get(e) or {}).get("rtt_kind") == "http" for e in cands) else "tcp"
    return view


def pick_new(device_id, gid, states, policy, metrics=None, prefer=None):
    """The exit a new device of the group ``gid`` gets now: the method of the active tier over its exits of the
    active class; ``prefer`` — the exit of a route «exit:E» (kept when it is one of them, П4). None — the last step."""
    grp = P.group(policy, gid)
    if grp is None:
        return None
    i, k = _klass(states, grp)
    cands = _cands(states, grp, i, k)
    if prefer in cands:
        return prefer
    return _choose(device_id, cands, _tiers(grp)[i], _group_metrics(grp, states, metrics)) if cands else None


def _tier_index(grp, eid):
    for i, t in enumerate(_tiers(grp)):
        if eid in (t.get("exits") or []):
            return i
    return None


def _down_since(grp, states, now):
    """The moment the group lost its last usable exit: the latest ``since`` of its exits' states (the panel's rule for
    «все выходы недоступны с …», exits-groups.js nowLine), not later than ``now``; no time known — ``now``."""
    ts = [s.get("since") for e in _exits_of(grp) for s in [(states or {}).get(e)]
          if isinstance(s, dict) and isinstance(s.get("since"), (int, float)) and not isinstance(s.get("since"), bool)
          and s.get("since") > 0]
    return min(max(ts), now) if ts else now


def _exits_of(grp):
    return [e for t in _tiers(grp) for e in t.get("exits") or []]


def _last_step(grp, fail):
    return "last_direct" if (grp or {}).get("fail") == "direct" or fail == "direct" else "last_block"


def _empty_group():
    return {"pins": {}, "active_tier": None, "tier_good_since": {}, "last_step": None, "last_since": None,
            "night_on": None, "told_tier": None, "steps": {}}


def _clamp_group(gp, now):
    gp = copy.deepcopy(gp) if isinstance(gp, dict) else {}
    out = _empty_group()
    out.update(dict((k, v) for k, v in gp.items() if k in out))
    if "told_tier" not in gp:                       # a file before T-3379 З-1: the feed said the tier it stood on
        out["told_tier"] = out["active_tier"]
    for k in ("pins", "tier_good_since", "steps"):
        if not isinstance(out[k], dict):
            out[k] = {}
    out["tier_good_since"] = dict((t, min(v, now)) for t, v in out["tier_good_since"].items()
                                  if isinstance(v, (int, float)))
    for dev, p in list(out["pins"].items()):
        if not isinstance(p, dict) or not p.get("exit"):
            del out["pins"][dev]
            continue
        if isinstance(p.get("since"), (int, float)):
            p["since"] = min(p["since"], now)
    sb = gp.get("smart_better")
    if isinstance(sb, dict):
        clean_sb = {}
        for dev, rec in sb.items():
            if isinstance(dev, str) and isinstance(rec, dict) and isinstance(rec.get("to"), str) and rec["to"] and \
                    _num(rec.get("since")) and isinstance(rec.get("rounds"), int) and not isinstance(rec.get("rounds"), bool):
                clean_sb[dev] = {"to": rec["to"], "since": min(rec["since"], now), "rounds": max(1, rec["rounds"])}
                if rec.get("source") == "http":
                    clean_sb[dev]["source"] = "http"
                samples = rec.get("samples")
                if isinstance(samples, list) and len(samples) == 2 and all(_num(t) for t in samples):
                    clean_sb[dev]["samples"] = samples
        if clean_sb:
            out["smart_better"] = clean_sb
    return out


def _told_last(gp):
    """HUNT-code 15.11 F1: the previous decision is a pins.json on the last step without ``last_since`` at all — a file
    of an earlier version (it kept none; its collector told the feed the step) or one written while the step had no
    devices (then a restart: the devices that come are not told — the exits' own events said they went down). The
    collector's memory and a Decision always carry the key (``collect._prev_decision``, ``_empty_group``)."""
    return isinstance(gp, dict) and gp.get("last_step") in ("block", "direct") and "last_since" not in gp


def _night(grp, gp, node):
    nr = grp.get("night_rebalance") or {}
    loc = (node or {}).get("local")
    if not nr.get("enabled") or not loc or len(loc) != 2:
        return False
    day, hm = loc
    at = nr.get("at") or "04:00"
    try:
        cur = int(hm[:2]) * 60 + int(hm[3:5])
        want = int(at[:2]) * 60 + int(at[3:5])
    except (TypeError, ValueError):
        return False
    if not 0 <= cur - want < NIGHT_WINDOW_MIN or gp.get("night_on") == day:
        return False
    gp["night_on"] = day
    return True


def _group(gid, grp, devs, states, metrics, gp, node, now, moves, events, told=False):
    """``told`` — the group came on its last step from a pins.json without ``last_since`` (``_told_last``)."""
    tiers = _tiers(grp)
    si, sk = _klass(states, grp, seen=True)           # what the group stands on («unknown» as it was, §4.2)
    i, k = _klass(states, grp)                         # what a new device gets (never an «unknown» exit)
    if i is None and si is not None:
        i, k = si, sk                                  # only «unknown» there: the tier stays, no candidates
    tid = tiers[si]["id"] if si is not None else None
    good = set(e for t in tiers for e in t.get("exits") or [] if _seen(states, e) == "ok")
    for t in tiers:                                 # tier_good_since: continuously with an «ok» exit
        if any(e in good for e in t.get("exits") or []):
            gp["tier_good_since"].setdefault(t["id"], now)
        else:
            gp["tier_good_since"].pop(t["id"], None)
    for t in list(gp["tier_good_since"]):
        if t not in [x["id"] for x in tiers]:
            del gp["tier_good_since"][t]
    was_tier, was_last = gp.get("active_tier"), gp.get("last_step")
    cands = _cands(states, grp, i, k)
    rtp = grp.get("return_to_primary") or {}
    hold_s = 60 * int(rtp.get("hold_min") or 10)
    # F14 «Разложить заново» (SPEC-R1 §1 решения 2–4): the night rebalance now for this group — the same rule, without
    # ``night_rebalance.enabled`` and without ``night_on`` (the real night goes as usual)
    night = _night(grp, gp, node) or gid in ((node or {}).get("regroup") or ())
    per_conn = bool(grp.get("per_connection")) and gid == P.MAIN
    old_pins = gp["pins"]
    prev_smart = gp.pop("smart_better", None) or {}
    next_smart = {}
    tier_metrics = metrics
    # Do not churn healthy pins during a cold start or a gap on a mixed tier. Explicit regroup stays available.
    wait_rtt = bool(cands and tiers[i].get("method") == "best_rtt" and not manual(tiers[i])
                    and not _rtt_mode(cands, metrics))
    http = bool(cands and ((metrics or {}).get(cands[0]) or {}).get("rtt_kind") == "http")
    least = bool(cands and not per_conn and not manual(tiers[i]) and tiers[i].get("method") == "least_conn")
    if least:
        # Private projection for this batch. Do not mutate the measured ranks, other groups or gw-all.
        sessions = node.get("connections")
        counts = {e: _conns(metrics, e) for e in cands}
        if not any(v is not None for v in counts.values()):
            counts = dict.fromkeys(cands, 0)
            for did, op in old_pins.items():
                if op["exit"] in counts:
                    counts[op["exit"]] += sessions.get(did, 0) if sessions is not None else 1
        tier_metrics = {e: {"conns": v} for e, v in counts.items() if v is not None}

        def reserve(did, before, after):
            if before == after:
                return
            n = sessions.get(did, 0) if sessions is not None else 1
            if before in tier_metrics:
                tier_metrics[before]["conns"] = max(0, tier_metrics[before]["conns"] - n)
            if after in tier_metrics:
                # New profiles may not have connected yet. Reserve one place until the next sample.
                tier_metrics[after]["conns"] += max(1, n)

        # Account for explicit routes before assigning automatic ones, regardless of device order.
        for d in devs:
            if d.get("exit") in cands:
                reserve(d["id"], (old_pins.get(d["id"]) or {}).get("exit"), d["exit"])
    pins, steps, back_moved = {}, {}, 0
    for d in devs:
        dev = d["id"]
        own = d.get("exit")
        p = old_pins.get(dev)
        on_own = bool(p and p.get("exit") == own)
        if own and _tier_index(grp, own) is not None and not per_conn and \
                (_seen if on_own else _state)(states, own) in ("ok", "degraded"):
            if not on_own:
                p_new = {"exit": own, "tier": tiers[_tier_index(grp, own)]["id"], "since": now, "why": "new"}
                if p:                               # «exit:E» on E again (E is back, the route changed): a move
                    moves.append({"device": dev, "group": gid, "from": p.get("exit"), "to": own, "why": "new"})
                p = p_new
            pins[dev] = p
            steps[dev] = "exit"
            continue
        if si is None:
            steps[dev] = _last_step(grp, d.get("fail"))
            if dev in old_pins:
                moves.append({"device": dev, "group": gid, "from": old_pins[dev]["exit"], "to": None,
                              "why": "evict"})
            continue
        steps[dev] = "exit"
        if per_conn:
            continue                                # «по соединениям»: no pins, the tier decides (§4.5)
        why = None
        smart_target = None
        if p:
            e = p["exit"]
            st = _seen(states, e)
            ti = _tier_index(grp, e)
            if ti is None or st == "off":
                why = "evict"                       # out of the group (the pool, a move) or «снят»
            elif st == "standby" and sk != "standby":
                why = "evict"                       # in reserve while the group has better ones
            elif st == "degraded" and grp.get("evict_degraded", True) and good:
                why = "evict"
            elif rtp.get("enabled", True) and ti > si and i == si and sk == "ok" and st in ("ok", "degraded") and \
                    gp["tier_good_since"].get(tid) is not None and now - gp["tier_good_since"][tid] >= hold_s:
                why = "return"                      # the primary tier good for hold_min (a fall below — at once, п. 1);
                                                    # only onto the tier it stands on (not «unknown» there: REV-s1-t2-2 Н1)
            elif night and ti == si == i and st == "ok" and (not wait_rtt or gid in (node.get("regroup") or ())):
                home = _choose(dev, cands, tiers[i], tier_metrics)
                # A move on regroup must reduce the imbalance. Never swap equally loaded exits.
                if least and home and e in tier_metrics:
                    n = sessions.get(dev, 0) if sessions is not None else 1
                    if not n or tier_metrics[e]["conns"] - tier_metrics[home]["conns"] <= n:
                        home = e
                if home and home != e:
                    why = "rebalance"               # the night: back to its «home» exit inside the tier
            elif not night and not own and ti == si == i and st == "ok" and \
                    tiers[i].get("method") == "best_rtt" and not manual(tiers[i]):
                sc = None if http and wait_rtt else smart_pick(dev, e, cands, states, tiers[i], tier_metrics)
                if sc:
                    sb = prev_smart.get(dev)
                    if sb and (sb.get("source") == "http") != http:
                        sb = None
                    # A 5 s tick can read one sample many times. Both peers must advance before we
                    # count another round. The watermark is memory-only and never survives a restart.
                    pair = [(tier_metrics or {}).get(x) or {} for x in (e, sc)]
                    times = [m.get("rtt_ts") for m in pair]
                    samples = times if all(_num(ts) for ts in times) else None
                    old_samples = sb.get("samples") if sb else None
                    ttls = [latency.http_ttl(m) if http else 2 * latency.PERIOD for m in pair]
                    continuous = samples and old_samples and all(latency.fresh(a, b, ttl)
                                                                for a, b, ttl in zip(old_samples, samples, ttls))
                    if sb and sb.get("to") == sc and _num(sb.get("since")) and (
                            (samples is None and old_samples is None) or continuous):
                        fresh_pair = not samples or all(b > a for a, b in zip(old_samples, samples))
                        rounds = sb["rounds"] + int(fresh_pair)
                        since = min(sb["since"], now)
                        if not fresh_pair:
                            samples = old_samples
                    else:
                        rounds = 1
                        since = now
                    if rounds >= SMART_HOLD_ROUNDS and (now - since) >= SMART_HOLD_S:
                        why = "rebalance"           # q16: sustained relative superiority inside active tier
                        smart_target = sc
                    else:
                        next_smart[dev] = {"to": sc, "since": since, "rounds": rounds}
                        if http:
                            next_smart[dev]["source"] = "http"
                        if samples is not None:
                            next_smart[dev]["samples"] = samples
            if why is None:
                if p.get("tier") != tiers[ti]["id"]:
                    p = dict(p, tier=tiers[ti]["id"])   # keep pin tier synced after intra-group tier move (#137511)
                pins[dev] = p                       # stays: never moves inside a tier while its exit is good
                continue
        target = smart_target
        if target is None and own in cands:
            target = own                            # «exit:E» in reserve: E itself before another reserve (П4)
        if target is None:
            target = _choose(dev, cands, tiers[i], tier_metrics)
        if target is None:
            if p and why in ("return", "rebalance"):
                pins[dev] = p                       # nowhere better to go now (only «unknown» there): stays
                continue
            steps[dev] = _last_step(grp, d.get("fail"))
            if p:
                moves.append({"device": dev, "group": gid, "from": p.get("exit"), "to": None, "why": why or "evict"})
            continue
        if p and p.get("exit") == target:
            pins[dev] = p                           # the same exit (a «return» while its tier is «unknown»): stays
            continue
        if why is None and own and target != own:
            why = "evict"                           # «exit:E», E unfit: another exit of its group (§2.2)
        if least and own not in cands:
            reserve(dev, (p or {}).get("exit"), target)
        pins[dev] = {"exit": target, "tier": tiers[i]["id"], "since": now, "why": why or "new"}
        if p and p.get("exit") != target:
            moves.append({"device": dev, "group": gid, "from": p.get("exit"), "to": target, "why": why or "new"})
            if why == "return":
                back_moved += 1
    gp["pins"] = pins
    gp["steps"] = steps
    gp["active_tier"] = tid
    if next_smart:
        gp["smart_better"] = next_smart
    if si is None:
        step = "direct" if grp.get("fail") == "direct" else "block"
        n = len([s for s in steps.values() if s.startswith("last_")])
        ev = {"kind": "group_last_step", "group": gid, "role": grp.get("role", "abroad"), "step": step,
              "devices": n, "direct": len([s for s in steps.values() if s == "last_direct"])}
        if gp.get("last_since") is None and n:      # told once there are devices on it (none — nothing to tell)
            # 2h (stand 3.3.7.23): already on the last step with no time — a pins.json of an earlier version (it kept
            # none) or a step that had no devices: since when its last exit went down, as the panel says («все выходы
            # недоступны с …»), not the moment of this tick (the update). Once set it stays (idempotent)
            gp["last_since"] = _down_since(grp, states, now) if was_last in ("block", "direct") else now
            if not told:                            # a new step, or devices came on a step that had none
                events.append(ev)
            elif was_last != step:
                # HUNT-code 15.11 F1: a pins.json of an earlier version (an update): its collector told the feed (and
                # the bot's 🚫) this step already — nothing again, unless «при отказе» changed meanwhile (as below)
                ev["why"] = "fail_changed"
                events.append(ev)
        elif n and was_last in ("block", "direct") and was_last != step:
            # already on the last step, the owner changed «при отказе» (block <-> direct): the feed tells the step now
            # (KT3-3, К2-6 З-2) — the last line never says «нет интернета» while the devices go out directly
            ev["why"] = "fail_changed"
            events.append(ev)
        gp["last_step"] = step
    else:
        if was_last is not None and gp.get("last_since") is not None:
            since = gp.get("last_since")
            events.append({"kind": "group_restored", "group": gid, "role": grp.get("role", "abroad"),
                           "exit": cands[0] if cands else None,
                           "after_s": int(now - since) if isinstance(since, (int, float)) else None})
        gp["last_step"] = None
        gp["last_since"] = None
    _failover_events(gid, grp, tiers, gp, was_tier, tid, moves, back_moved, hold_s, now, events, per_conn)
    if gid in ((node or {}).get("regroup") or ()):
        events.append(regrouped(gid, grp, len([m for m in moves if m["group"] == gid and m["why"] == "rebalance"])))


def regrouped(gid, grp, moved, frozen=None, late=False):
    """F14: the event ``group_regrouped`` of the feed — the result of «Разложить заново» (``moved`` — the devices
    taken back to their «home» exits this round); ``frozen`` — «offline» | «ru_offline»: the group was frozen at the
    round, nothing moved; ``late`` — the request waited over ``collect.REGROUP_MAX_AGE`` s (the collector stood) and was
    dropped (П-4)."""
    ev = {"kind": "group_regrouped", "group": gid, "role": (grp or {}).get("role", "abroad"), "moved": int(moved)}
    if frozen:
        ev["frozen"] = frozen
    if late:
        ev["late"] = True
    return ev


def _failover_events(gid, grp, tiers, gp, was_tier, tid, moves, back_moved, hold_s, now, events, per_conn=False):
    """``exit_failover`` against the tier the feed last SAID (``told_tier``), not against ``active_tier`` — the tier
    the group stands on by health this round (T-3379 З-1). The primary tier good again goes back to ``active_tier`` at
    once, while the devices wait for ``return_to_primary.hold_min``: compared with ``active_tier``, a flap of the
    primary inside the hold told the same «t1 → t2» again with nobody moved (and a group without devices never heard
    of its return). Now:

    * down — a tier below the told one (from the told one), or devices moved down from ``active_tier`` this round
      (a new device on the primary while the others still wait below);
    * back — the devices moved back (``back_moved``, as before); or nobody below this tier is left to come back and the
      tier has been good for the hold (``moved`` 0: «снова основной уровень», a group without devices);
    * the last step (no tier) forgets the told tier: ``group_last_step`` / ``group_restored`` say it;
    * «по соединениям» (``per_conn``: no pins, the tier IS the route, §4.5) — as before: down against ``active_tier``
      of the last round, no return of its own (the traffic is back at once)."""
    order = [t["id"] for t in tiers]
    if per_conn:
        gp["told_tier"] = told = tid if tid in order else None
        if told is not None and was_tier in order and order.index(tid) > order.index(was_tier):
            events.append(dict({"kind": "exit_failover", "group": gid, "role": grp.get("role", "abroad"),
                                "from_tier": was_tier, "to_tier": tid, "back": False,
                                "moved": len([m for m in moves if m["group"] == gid])},
                               **_tier_said(tiers, was_tier, "from_"), **_tier_said(tiers, tid, "to_")))
        return
    told = gp.get("told_tier")
    if told not in order:
        told = was_tier if was_tier in order else None  # a level the owner removed: as before, from the active one
    if tid is None or tid not in order:
        gp["told_tier"] = None
        return
    if told is None:
        gp["told_tier"] = tid                       # first sight, or back from the last step (group_restored)
        return
    ti, role = order.index(tid), grp.get("role", "abroad")
    moved = len([m for m in moves if m["group"] == gid])
    down = told if ti > order.index(told) else \
        was_tier if was_tier in order and ti > order.index(was_tier) and moved else None
    if down is not None:
        events.append(dict({"kind": "exit_failover", "group": gid, "role": role, "from_tier": down, "to_tier": tid,
                            "back": False, "moved": moved},
                           **_tier_said(tiers, down, "from_"), **_tier_said(tiers, tid, "to_")))
        told = tid
    if back_moved:
        events.append(dict({"kind": "exit_failover", "group": gid, "role": role, "from_tier": None, "to_tier": tid,
                            "back": True, "moved": back_moved}, **_tier_said(tiers, tid, "to_")))
        told = tid
    elif down is None and ti < order.index(told):
        below = any(p.get("tier") in order and order.index(p["tier"]) > ti for p in (gp.get("pins") or {}).values())
        good = gp["tier_good_since"].get(tid)
        if not below and good is not None and now - good >= hold_s:
            events.append(dict({"kind": "exit_failover", "group": gid, "role": role, "from_tier": None,
                                "to_tier": tid, "back": True, "moved": 0}, **_tier_said(tiers, tid, "to_")))
            told = tid
    gp["told_tier"] = told


def _tier_said(tiers, tid, side):
    """T15 Q5: the words of a level for the push of ``exit_failover`` — the owner's name of the level (``<side>label``)
    and its exits (``<side>exits``, ids: the layer of events names them), so a push never says the id «t2» (in a
    Russian group each key is its own level, the push names the key)."""
    i = next((k for k, x in enumerate(tiers or []) if isinstance(x, dict) and x.get("id") == tid), None)
    t = tiers[i] if i is not None else {}
    # ``<side>n`` — the place of the level (1…), «Уровень N» of a level without a name (Н-136, round 16)
    return dict({side + "label": str(t.get("name") or "").strip(), side + "exits": [e for e in t.get("exits") or [] if e]},
                **({side + "n": i + 1} if i is not None else {}))


def _best_of(grp, states, metrics, skip_quota=False, previous=None, rehome=False):
    """The best exit of the active tier of a group for the node itself (``gw-all``): its method; «even» — the least
    response of its kind with the tolerance (§2.6, §4.4)."""
    i, k = _klass(states, grp)
    cands = _cands(states, grp, i, k)
    if skip_quota:
        cands = [e for e in cands if not ((metrics or {}).get(e) or {}).get("quota")]
    if not cands:
        return None
    t = _tiers(grp)[i]
    metrics = _group_metrics(grp, states, metrics)
    if previous in cands and not manual(t) and t.get("method", "even") in ("even", "best_rtt"):
        mode = _rtt_mode(cands, metrics)
        if not mode:
            return previous
        if not rehome and _num(((metrics or {}).get(previous) or {}).get(mode)):
            eff_t = dict(t, method="best_rtt") if t.get("method", "even") == "even" else t
            better = smart_pick("node", previous, cands, states, eff_t, metrics)
            return better if better else previous
    if t.get("method", "even") == "even" and not manual(t):
        return _best_rtt("node", cands, t, metrics)
    return _choose("node", cands, t, metrics)


def gw_all(policy, states, metrics=None, prev=None, rehome=False):
    """(target, exit, dns_via) of ``gw-all`` (§2.6, С4): the best of «main»; «main» on its last step — «direct» when
    its fail is direct, else the best of another foreign group (in the order of the list, no exit with a quota), else
    «block». ``prev`` — the ``gw_all`` of the last decision: its exit of «main» that is «unknown» now and was usable
    is kept (§4.2: «unknown» as its last state — no block for the tick the observatory is silent after a restart)."""
    main = P.group(policy, P.MAIN)
    gx = exits.ABROAD_PREFIX
    pe = prev[len(gx):] if isinstance(prev, str) and prev.startswith(gx) else None
    e = _best_of(main, states, metrics, previous=pe, rehome=rehome) if main else None
    if e:
        return exits.tag(e, "abroad"), e, P.MAIN
    if pe and main and _tier_index(main, pe) is not None and _state(states, pe) == "unknown" and \
            _seen(states, pe) in ("ok", "degraded"):
        return prev, pe, P.MAIN
    if (main or {}).get("fail") == "direct":
        return "direct", None, "direct"
    for g in (policy or {}).get("groups") or []:
        if not isinstance(g, dict) or g.get("id") == P.MAIN or g.get("role", "abroad") != "abroad":
            continue
        e = _best_of(g, states, metrics, skip_quota=True, previous=pe)
        if e:
            return exits.tag(e, "abroad"), e, g["id"]
    return "block", None, "none"


def assign(devices_by_group, states, policy, pins, metrics, node, now):
    """One decision for every group (§4.4). ``node.offline`` — the pins and ``gw_all`` as they were in every group;
    ``node.ru_offline`` — in the Russian groups."""
    node = node or {}
    pins = pins if isinstance(pins, dict) else {}
    old_groups = pins.get("groups") if isinstance(pins.get("groups"), dict) else {}
    out = {"version": 1, "groups": {}, "states": dict((e, _state(states, e)) for e in (states or {})), "moves": [],
           "gw_all": pins.get("gw_all"), "gw_all_exit": None, "dns_via": None, "events": []}
    for grp in (policy or {}).get("groups") or []:
        if not isinstance(grp, dict):
            continue
        gid = grp.get("id")
        gp = _clamp_group(old_groups.get(gid), now)
        selection = _group_metrics(grp, states, metrics)
        frozen = node.get("offline") or (node.get("ru_offline") and grp.get("role") == "ru")
        if frozen and gid in (node.get("regroup") or ()):
            out["events"].append(regrouped(gid, grp, 0, "offline" if node.get("offline") else "ru_offline"))
        if frozen:
            # SEC-s1-q2 С-3: frozen — the pins as they were, but never one on an exit that is no longer in this group
            # (moved to another group meanwhile: a Russian one is somebody else's home router)
            for dev, p in list(gp["pins"].items()):
                if _tier_index(grp, p.get("exit")) is None:
                    del gp["pins"][dev]
                    gp["steps"].pop(dev, None)
        else:
            devs = [d if isinstance(d, dict) else {"id": d} for d in (devices_by_group or {}).get(gid) or []]
            _group(gid, grp, devs, states, selection, gp, node, now, out["moves"], out["events"],
                   _told_last(old_groups.get(gid)))
        # the rows of «strength» of each tier (PLAN-order Ш2): in memory only — live.json shows them (``_clamp_group``
        # never carries them over, pins.json never keeps them: ``collect._pins_doc``, ``pins.normalize``)
        per_conn = bool(grp.get("per_connection")) and gid == P.MAIN
        gp["ranks"] = dict((t["id"], rows(t, states, selection, per_conn, selected=True)) for t in _tiers(grp)
                           if isinstance(t.get("id"), str))
        out["groups"][gid] = gp
    if not node.get("offline"):
        old_main = old_groups.get(P.MAIN) if isinstance(old_groups.get(P.MAIN), dict) else {}
        new_main = out["groups"].get(P.MAIN) or {}
        rehomed = (new_main.get("night_on") and new_main.get("night_on") != old_main.get("night_on")) \
            or P.MAIN in (node.get("regroup") or ())
        tgt, e, via = gw_all(policy, states, metrics, pins.get("gw_all"), rehome=bool(rehomed))
        out["gw_all"], out["gw_all_exit"], out["dns_via"] = tgt, e, via
        for ev in out["events"]:
            if ev["kind"] == "group_last_step" and ev["group"] == P.MAIN:
                ev["dns_via"] = via if via != P.MAIN else "none"
    return out
