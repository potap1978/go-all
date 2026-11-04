"""Every rule of TrustTunnel in the nft of the gateway (SPEC-TT §3.4, step Х2) — the one place gw/net.py asks:

    before_loopback(st, p)  gw_out, BEFORE the loopback guard of xray (``meta skuid <xray> ip daddr 127.0.0.0/8 … drop``):
                            the exceptions of TT_MARK (gw/exit_tt.py) — xray reaches the sidecars and their UDP relays
    out_rules(st, p)        gw_out, after the guard and the ports of root (``root_only_rules``)
    out6_rules(st, p)       gw_out6, after the guard of IPv6
    verify(st, live, drawn) the TCP ports of those rules in the live table by their content (net.verify; the
                            count of the rules alone misses a key that came or went, REV-Х2 З-2)

The modules: gw/exit_tt.py (the exits; always here), gw/inbounds/tt.py (the inbound, step В1–В2: ``nft_rules(st, p)`` ->
{"out", "out6"}) and gw/sni443.py (the shared 443, step С1) — each only when it is in this build. A module that fails
or gives a rule that is not one line of plain text is left out (its key: «gw_exit_tt.log.nft_module», once per
module and process): the table — the wave-1 forwards live in it too — never depends on the code of a step. Without
TrustTunnel on the node every list is empty: the table is the one of 3.3.7.16 byte for byte.
"""

import importlib
import importlib.util
import re

from .. import util
from ..i18n import tr

MODULES = ("kaskad.gw.exit_tt", "kaskad.gw.inbounds.tt", "kaskad.gw.sni443")
KEYS = ("before", "out", "out6")
_RULE = re.compile(r"^[A-Za-z0-9 _.,:/{}!=<>*@\"-]{1,8192}\Z")     # one rule of nft, nothing that ends it or adds one
# (8192: the UDP exception lists the node's own ports one by one — a low ip_local_port_range, REV-Х2 П-5)
_told = set()


def _module(name):
    try:
        if importlib.util.find_spec(name) is None:
            return None
    except (ImportError, ValueError):
        return None
    return importlib.import_module(name)


def _tell(name, error):
    if name in _told:
        return
    _told.add(name)
    try:
        util.log_tr("gw_exit_tt.log.nft_module", module=name, error=util.redact(str(error))[:200])
    except Exception:                                   # noqa: BLE001 — the journal never stops the table
        pass


def rules(st, p=None):
    """{"before": [...], "out": [...], "out6": [...]} of every module of TrustTunnel present (see the module notes)."""
    out = dict((k, []) for k in KEYS)
    for name in MODULES:
        try:
            mod = _module(name)
            fn = getattr(mod, "nft_rules", None) if mod is not None else None
            got = fn(st, p) if callable(fn) else None
        except Exception as e:                          # noqa: BLE001 — another step's module
            _tell(name, e)
            continue
        if not isinstance(got, dict):
            continue
        take = {}
        for k in KEYS:
            items = got.get(k) or []
            bad = [r for r in items if not isinstance(r, str) or not _RULE.match(r)] if isinstance(items, list) else [items]
            if bad:
                _tell(name, "%s: %r" % (k, bad[0]))
                take = None
                break
            take[k] = items
        if take is None:                                # REV-Х2 З-1: the whole module, never one key of it — an allow
            continue                                    # («before») must not stay without its fence («out»)
        for k in KEYS:
            out[k].extend(take[k])
    return out


# ── the live table: the TCP ports of the rules of TrustTunnel by their content (REV-Х2 З-2) ──────────────────────────

_DPORT = re.compile(r"\btcp dport (!= )?(\{ [0-9, -]+ \}|[0-9]+(?:-[0-9]+)?)(?![0-9])")
_TCP_DPORT = {"payload": {"protocol": "tcp", "field": "dport"}}


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v if 0 <= v < 65536 else None
    if isinstance(v, str) and v.isdigit():
        return _num(int(v))
    return None


def _merged(pairs):
    out = []
    for lo, hi in sorted(pairs):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return tuple(out)


def _text_ports(rule):
    """[(negated, merged spans)] of every «tcp dport» of a rule text — what the table must hold."""
    out = []
    for neg, val in _DPORT.findall(rule):
        pairs = []
        for item in val.strip("{} ").split(","):
            a, _, b = item.strip().partition("-")
            pairs.append((int(a), int(b or a)))
        out.append((bool(neg), _merged(pairs)))
    return out


def _live_value(right):
    """The ports of the right side of a match of ``nft -j``: a number, a range, an anonymous set of them; None — a form
    not known here (a named set, anything else)."""
    if isinstance(right, dict) and "set" in right:
        items = right["set"] if isinstance(right["set"], list) else [right["set"]]
    else:
        items = [right]
    pairs = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("range"), list) and len(it["range"]) == 2:
            a, b = _num(it["range"][0]), _num(it["range"][1])
        else:
            a = b = _num(it)
        if a is None or b is None or a > b:
            return None
        pairs.append((a, b))
    return _merged(pairs) if pairs else None


def _live_ports(exprs):
    """The same of a rule of the live table (its expression list); None — it cannot be judged here."""
    out = []
    for e in exprs or []:
        m = e.get("match") if isinstance(e, dict) else None
        if not isinstance(m, dict) or m.get("left") != _TCP_DPORT:
            continue
        op = m.get("op", "==")
        val = _live_value(m.get("right"))
        if op not in ("==", "in", "!=") or val is None:
            return None
        out.append((op == "!=", val))
    return out


def _shown(ports):
    return "; ".join(("!= " if neg else "") + ", ".join(str(a) if a == b else "%d-%d" % (a, b) for a, b in spans)
                     for neg, spans in ports)


def verify(st, live, drawn, p=None):
    """Differences of the TCP ports of the rules of TrustTunnel in the live table from the wanted ones (REV-Х2 З-2): the
    count of the rules of a chain (``net.verify``) stays the same when a key of the pool came or went without a full
    apply — a new sidecar would be refused to xray, a removed port would stay open to it. ``drawn`` — ``net.rules(st,
    p)`` (the same call: the rules of TrustTunnel are found among them by their text, at their place in the chain).
    A chain whose count differs is ``net.verify``'s problem already; a rule of a form not known here is not judged (no
    repair every round for a printing of nft). Only TCP ports: they follow the pool and the state alone (the UDP
    exception holds the ports of xray of the moment — a full apply draws them anew anyway). No TrustTunnel — []."""
    mine = set()
    for rs in rules(st, p).values():
        mine.update(rs)
    if not mine:
        return []
    have = (live or {}).get("rules") or {}
    probs = []
    for chain, rs in drawn or []:
        lv = have.get(chain) or []
        if len(lv) != len(rs):
            continue
        for text, exprs in zip(rs, lv):
            want = _text_ports(text) if text in mine else []
            if not want:
                continue
            got = _live_ports(exprs if isinstance(exprs, list) else [])
            if got is not None and got != want:
                probs.append(tr("gw_exit_tt.verify.ports", chain=chain, got=_shown(got) or "-",
                                     want=_shown(want)))
    return probs


def before_loopback(st, p):
    return rules(st, p)["before"]


def out_rules(st, p):
    return rules(st, p)["out"]


def out6_rules(st, p):
    return rules(st, p)["out6"]
