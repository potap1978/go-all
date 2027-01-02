"""V6T, step V4 — xray of the gateway and IPv6 of the devices (k3/handoff/SPEC-V6T-2026-11-02.md §5, С-4, И-1, И-2).

``patch(cfg, st)`` takes the config ``xray.render`` drew and, only while IPv6 of the devices is on (``v6net.on``) and
the loopback has IPv6 (``lo_ok``: ``[::1]`` there to listen on), adds:

* next to every inbound ``tproxy-<id>`` of an xray exit — its twin ``tproxy6-<id>``: ``listen "::1"``, the same port
  and settings (gw_tun6 sends the IPv6 of a device with the mark 0x300+N to ``[::1]:<port of tproxy-<id>>``; never
  ``::`` — the port would be open to everyone on the node's addresses). ``tproxy-in`` (0x200, «по соединениям») has
  none: IPv6 is closed there (Р-4). A twin for every exit, open or not: whether IPv6 goes through it is gw_open6's
  (the probe, §8) — the config does not follow the probes, no restart and no call of the API when one changes;
* the twin's tag in every rule whose ``inboundTag`` has ``tproxy-<id>`` — the rules ``px-<id>-…`` of the exit (its
  blocked destinations, ``localhost``, the exit itself); the rule of the blocked destinations gets ``EXTRA_BLOCK6``
  as well (6to4, NAT64 of a local network, the documentation range — gw_priv6 has them, ``blocked_ips`` not). An exit
  without its own rules gets no twin: an inbound no rule names goes to the first outbound of xray;
* the tags of the rules ``px-<id>-…`` anew (their hash is of their content, ``xray._rule_tags``): a hot plan sees new
  rules, not old tags with another content.

The tag is ``tproxy6-<id>``, not ``tproxy-<id>-6``: ``exits._xray_tproxy_ports`` and ``xray._pool_in`` read
``tproxy-*`` as the TPROXY of an exit; the twin is a pool inbound of its own (``xray._pool_in`` knows it) — it comes and
goes through the API with its exit in the same ``adi``/``rmi`` (``hot_plan``), never in ``_base``.

``direct`` (``UseIPv4``) and the DNS of xray stay: no IPv6 of a device reaches ``direct`` of xray — «directly» by IPv6
is the kernel's (gw_fwd6, NAT66). Off — the config comes back as it came (the same object, И-5).
"""

import copy
import re

from .. import paths

TWIN = "tproxy6-"
V4 = "tproxy-"
LISTEN6 = "::1"
EXTRA_BLOCK6 = ("64:ff9b:1::/48", "2002::/16", "2001:db8::/32")
LO_FLAG = "/proc/sys/net/ipv6/conf/lo/disable_ipv6"


def twin_tag(tag):
    """``tproxy-<id>`` -> ``tproxy6-<id>``; None for ``tproxy-in`` and anything else."""
    t = str(tag or "")
    if not t.startswith(V4) or t == "tproxy-in" or len(t) == len(V4):
        return None
    return TWIN + t[len(V4):]


def lo_ok():
    """The loopback has IPv6 (``disable_ipv6`` of ``lo`` is not 1): without ``[::1]`` a twin could not listen and
    xray would not start at all — IPv4 of everyone with it."""
    try:
        with open(paths.P(LO_FLAG), "r", encoding="ascii", errors="replace") as f:
            return f.read(32).strip() != "1"
    except OSError:
        return True


def wanted(st):
    from . import v6net
    return v6net.on(st) and lo_ok()


def ports(st, pool_exits=None):
    """{(proto, port)} the twins listen on at ``[::1]`` — the TPROXY ports of the xray exits while the twins are drawn
    (``wanted``): another program there takes the port away from a twin and xray does not start at all, IPv4 of
    everyone with it (``xray.port_conflicts`` checks ``::1`` for these, REV-3317-V6T-V4 З-1). An exit without rules
    of its own has no twin: its port is counted anyway (a refusal too many is no harm). Never raises."""
    from ..errors import KaskadError
    try:
        if st is None:
            from .. import state
            st = state.load()
        if not wanted(st):
            return set()
        from . import exits
        pool_exits = exits.pool(roles=exits.ROLES) if pool_exits is None else pool_exits
        return set((pr, exits.tproxy_port(e)) for e in exits.xray_exits(st, pool_exits) for pr in ("tcp", "udp"))
    except (KaskadError, OSError, ValueError, KeyError, TypeError):
        return set()


def twin(ib):
    """The twin of the inbound ``tproxy-<id>``: the same, on ``[::1]``."""
    out = copy.deepcopy(ib)
    out["tag"] = twin_tag(ib.get("tag"))
    out["listen"] = LISTEN6
    return out


def _px(eid):
    from . import xray
    return re.compile(r"^%s%s-[0-9a-f]{10}-\d+$" % (re.escape(xray.PX_PREFIX), re.escape(eid)))


def twins(cfg):
    """[twin inbound] of the exits of ``cfg`` that have their own rules (``px-<id>-…`` naming ``tproxy-<id>``)."""
    rules = (cfg.get("routing") or {}).get("rules") or []
    out = []
    for ib in cfg.get("inbounds") or []:
        tag = ib.get("tag") if isinstance(ib, dict) else None
        if not twin_tag(tag):
            continue
        own = _px(tag[len(V4):])
        if any(isinstance(r, dict) and own.match(str(r.get("ruleTag") or "")) and tag in (r.get("inboundTag") or [])
               for r in rules):
            out.append(twin(ib))
    return out


def patch(cfg, st):
    """``cfg`` with the twins of IPv6 (above) while IPv6 of the devices is on; else ``cfg`` itself."""
    if not isinstance(cfg, dict) or not wanted(st):
        return cfg
    tw = twins(cfg)
    if not tw:
        return cfg
    from . import xray
    out = copy.deepcopy(cfg)
    names = set(t["tag"] for t in tw)
    by_v4 = dict((x["tag"][len(TWIN):], x) for x in tw)
    inbounds = []
    for ib in out.get("inbounds") or []:
        inbounds.append(ib)
        t = twin_tag(ib.get("tag")) if isinstance(ib, dict) else None
        if t in names:
            inbounds.append(by_v4[t[len(TWIN):]])
    out["inbounds"] = inbounds
    rules = (out.get("routing") or {}).get("rules") or []
    for r in rules:
        tags = r.get("inboundTag") if isinstance(r, dict) else None
        if not isinstance(tags, list) or not any(twin_tag(t) in names for t in tags):
            continue
        new = []
        for t in tags:
            new.append(t)
            if twin_tag(t) in names and twin_tag(t) not in tags:
                new.append(twin_tag(t))
        r["inboundTag"] = new
        if r.get("outboundTag") == "block" and isinstance(r.get("ip"), list):
            r["ip"] = r["ip"] + [x for x in EXTRA_BLOCK6 if x not in r["ip"]]
    for t in sorted(names):                     # the tags of the rules of each exit anew (a hot plan by tags)
        eid = t[len(TWIN):]
        own = _px(eid)
        mine = [r for r in rules if isinstance(r, dict) and own.match(str(r.get("ruleTag") or ""))]
        bare = [dict((k, v) for k, v in r.items() if k != "ruleTag") for r in mine]
        for r, tag in zip(mine, xray._rule_tags(xray.PX_PREFIX, eid, bare)):
            r["ruleTag"] = tag
    return out
