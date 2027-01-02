"""V6T, step V2 — the system part of IPv6 of the devices (k3/handoff/SPEC-V6T-2026-11-02.md §4 «Система», Р-12, §10.2,
§10.3, С-5): ``net.ipv6.conf.all.forwarding = 1`` and, before it, ``accept_ra = 2`` where the server's own IPv6 comes
from router advertisements; a drop-in of systemd-networkd for the next re-up of its network; the values that were there
before, written down first and given back by ``restore``.

Why accept_ra (Р-12, the blocker if forgotten). With forwarding on, the kernel ignores RA on an interface with
``accept_ra = 1`` — and the write of ``all.forwarding = 1`` itself removes every default and prefix route learned from
RA there (``addrconf_fixup_forwarding`` -> ``rt6_purge_dflt_routers``: the routes with RTF_DEFAULT|RTF_ADDRCONF of an
interface whose accept_ra is not 2). On a VPS with SLAAC the address then expires and the node loses IPv6, the
inbounds by IPv6 too. So ``accept_ra = 2`` goes first on every interface where the default route is ``proto ra`` OR
a global address is ``dynamic`` / has a finite ``valid_lft`` (С-6) — and where the kernel processes RA now
(``accept_ra = 1``). ``accept_ra = 0`` there means RA is taken by a program (systemd-networkd, NetworkManager): the
kernel takes none, forwarding does not touch the routes such a program put (they carry no RTF_ADDRCONF), and switching
the kernel's own processing on would add a second set of addresses and routes — left alone. systemd-networkd stops
taking RA once forwarding is on at its next configuration of the link: for an interface it manages (its state file
``/run/systemd/netif/links/<ifindex>`` names a ``NETWORK_FILE``) a drop-in ``IPv6AcceptRA=yes`` is written —
WITHOUT applying it: no restart, no ``networkctl reload``/``reconfigure`` (Зм-7: a re-up may cut SSH); it acts from
the next re-up of the network. Writing ``forwarding = 1`` when it is 1 already is not done (the purge above again).

    record(runner, prefix) -> the record    BEFORE any change: forwarding as it is, accept_ra of the interfaces that
                                            will get 2, the .network files that get a drop-in, the prefix of the rules
                                            (``v6route.remove`` finds its rules by it); merged with an older record —
                                            a value written once is never written again (it is the one before us)
    apply(runner, rec)                      /etc/sysctl.d/90-kaskad-v6.conf (0644), the drop-ins (0644), accept_ra = 2,
                                            then forwarding = 1 — only what differs
    problems(runner)                        the watchdog: forwarding, accept_ra = 1 under forwarding, the files
    unforward(runner, rec)                  forwarding and accept_ra back — only where the value is still ours
    restore(runner)                         unforward, both kinds of files go, and only then v6-sys.json (С-5)
    recorded()                              v6-sys.json is there: something of V6T may be on this node

``/etc/kaskad/gw/v6-sys.json`` (0600) = {"forwarding": "0", "accept_ra": {"eth0": "1"}, "networkd":
["10-netplan-eth0.network"], "made": [a drop-in directory this module created], "prefixes": ["fd…::/48"]}. It is
never in a copy (.kbk takes listed files only): another server never gets these values. Not one command runs while
IPv6 of the devices is off and there is no record (И-5, ``v6route.ensure``/``remove``).
"""

import glob
import ipaddress
import json
import os
import re

from .. import paths, util
from ..errors import KaskadError
from ..i18n import tr
from . import addresses, v6net
from . import sys as gsys

RECORD = "v6-sys.json"                              # in /etc/kaskad/gw
SYSCTL_FILE = "/etc/sysctl.d/90-kaskad-v6.conf"
NETWORK_DIR = "/etc/systemd/network"
DROPIN = "90-kaskad-v6.conf"                        # /etc/systemd/network/<file>.network.d/90-kaskad-v6.conf
LINKS_DIR = "/run/systemd/netif/links"              # systemd-networkd's state of each link, by ifindex
FORWARDING = "net.ipv6.conf.all.forwarding"
PROC_FORWARDING = "/proc/sys/net/ipv6/conf/all/forwarding"
RA_ON = "2"                                         # accept RA while forwarding
SYSCTL_HEAD = (
    "# Kaskad 3, IPv6 устройств шлюза: пересылка IPv6 (forwarding = 1) и приём RA при ней (accept_ra = 2) на\n"  # i18n: skip — sysctl file on disk, compared byte for byte (problems)
    "# интерфейсах, где адрес или маршрут IPv6 сервера получен из RA: иначе с forwarding = 1 ядро перестаёт\n"  # i18n: skip — sysctl file on disk
    "# принимать RA, и адрес SLAAC истечёт. accept_ra — раньше forwarding. Файл пишет kaskadctl, убирает\n"  # i18n: skip — sysctl file on disk
    "# выключение IPv6 устройств или удаление шлюза (прежние значения — в /etc/kaskad/gw/v6-sys.json).\n")  # i18n: skip — sysctl file on disk
DROPIN_TEXT = (
    "# Kaskad: приём RA при пересылке IPv6 (IPv6 устройств шлюза). Без этого systemd-networkd при следующем\n"  # i18n: skip — a system file, compared byte for byte (problems)
    "# переподъёме сети перестанет принимать RA, и адрес IPv6 сервера истечёт. Сеть сейчас не перезапускается:\n"  # i18n: skip — a system file
    "# файл действует со следующего переподъёма. Удаляется вместе с IPv6 устройств.\n"  # i18n: skip — a system file
    "[Network]\n"
    "IPv6AcceptRA=yes\n")
_IFNAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")         # a name usable in a key of sysctl
_NETFILE = re.compile(r"^[A-Za-z0-9@_.:-]{1,200}\.network$")
_MADE = re.compile(r"^/etc/systemd/network/[A-Za-z0-9@_.:-]{1,200}\.network\.d$")
_VAL = ("0", "1", "2")


def record_path():
    return os.path.join(paths.gw_dir(), RECORD)


def recorded():
    return os.path.lexists(record_path())


def key(iface, leaf):
    """``net.ipv6.conf.<iface>.<leaf>``; a dot of a name (``eth0.100``) is a slash in the key (sysctl and sysctl.d swap
    them when the first separator is a dot)."""
    return "net.ipv6.conf.%s.%s" % (iface.replace(".", "/"), leaf)


def ula48(text):
    """A /48 inside fd00::/8 in its canonical text, None — anything else (a rule or a record of someone else)."""
    try:
        n = ipaddress.IPv6Network(str(text))  # strict by default: host bits refused
    except ValueError:
        return None
    return str(n) if n.prefixlen == v6net.PREFIX_LEN and n.subnet_of(v6net.ULA) else None


def load():
    """The record, field by field (what does not read is left out); {} — none or not read."""
    try:
        with open(record_path(), "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    out = {"accept_ra": {}, "networkd": [], "made": [], "prefixes": []}
    if doc.get("forwarding") in ("0", "1"):
        out["forwarding"] = doc["forwarding"]
    ra = doc.get("accept_ra")
    if isinstance(ra, dict):
        out["accept_ra"] = dict((k, v) for k, v in ra.items() if isinstance(k, str) and _IFNAME.match(k) and v in _VAL)
    for name, rx in (("networkd", _NETFILE), ("made", _MADE)):
        v = doc.get(name)
        if isinstance(v, list):
            out[name] = [x for x in v if isinstance(x, str) and rx.match(x)]
    v = doc.get("prefixes")
    if isinstance(v, list):
        out["prefixes"] = [p for p in (ula48(x) for x in v if isinstance(x, str)) if p]
    return out


def _save(rec):
    try:
        os.makedirs(paths.gw_dir(), exist_ok=True)
        util.atomic_write(record_path(), util.json_text(rec), 0o600)
    except OSError as e:
        raise KaskadError(tr("gw_v6sys.write", file=record_path(), error=e))


def _get(runner, k):
    return gsys.sysctl_get(runner, k)


def _set(runner, k, value):
    res = runner.run(["sysctl", "-w", "%s=%s" % (k, value)])
    if not res.ok:
        raise KaskadError(tr("gw_v6sys.refused", name=k, value=value,
                             error=(res.err or res.out or "").strip()[:200] or "rc %s" % res.rc))
    return "%s=%s" % (k, value)


# ── where the IPv6 of the server comes from RA (Р-12, С-6) ─────────────────

def _dev(name):
    return (name or "").rstrip(":").split("@", 1)[0]


def ra_ifaces(runner):
    """(names, bad): the interfaces of the server where the default IPv6 route is ``proto ra`` or a global IPv6 is
    ``dynamic`` / has a finite ``valid_lft`` — not the loopback, not ours (kgw*, kawg*, ppp), not a container's
    (``addresses.skip_iface``); ``bad`` — such interfaces with a name a key of sysctl cannot carry."""
    found = set()
    res = runner.run(["ip", "-6", "-o", "route", "show", "default"])
    for ln in (res.out if res.ok else "").splitlines():
        tok = ln.replace("\\", " ").split()
        if "proto" in tok[:-1] and tok[tok.index("proto") + 1] == "ra":
            found.update(tok[i + 1] for i, t in enumerate(tok[:-1]) if t == "dev")
    res = runner.run(["ip", "-6", "-o", "addr", "show", "scope", "global"])
    for ln in (res.out if res.ok else "").splitlines():
        tok = ln.replace("\\", " ").split()
        if len(tok) < 4 or tok[2] != "inet6":
            continue
        lft = tok[tok.index("valid_lft") + 1] if "valid_lft" in tok[:-1] else "forever"
        if "dynamic" in tok or lft != "forever":
            found.add(_dev(tok[1]))
    names = set(d for d in found if d and not addresses.skip_iface(d))
    good = set(d for d in names if _IFNAME.match(d))
    return good, names - good


def networkd_file(iface):
    """The .network file systemd-networkd configured ``iface`` with (its base name), None — networkd is not installed
    or does not manage it. Files only: ``/sys/class/net/<iface>/ifindex`` and networkd's state of that link."""
    if not gsys.networkd_installed():
        return None
    try:
        idx = int((util.read_text(paths.P("/sys/class/net/%s/ifindex" % iface)) or "").strip())
    except ValueError:
        return None
    vals = {}
    for ln in (util.read_text(paths.P(os.path.join(LINKS_DIR, str(idx)))) or "").splitlines():
        k, sep, v = ln.partition("=")
        if sep:
            vals[k.strip()] = v.strip()
    if vals.get("ADMIN_STATE") in (None, "", "unmanaged", "linger") or not vals.get("NETWORK_FILE"):
        return None
    base = os.path.basename(vals["NETWORK_FILE"])
    return base if _NETFILE.match(base) else None


def dropin_dir(netfile):
    return "%s/%s.d" % (NETWORK_DIR, netfile)


def dropin_path(netfile):
    return "%s/%s" % (dropin_dir(netfile), DROPIN)


# ── the switch-on ──────────────────────────────────────────────────────────

def record(runner, prefix=None):
    """Read what ``apply`` will change and write it down (0600) BEFORE any change; an older record is kept: only a
    value not written yet is added (the one there is the value before us). Raises KaskadError: the file cannot be
    written, or an interface depends on RA with a name sysctl cannot carry (forwarding would cost the node its IPv6)."""
    old = load() if recorded() else {}
    rec = {"accept_ra": dict(old.get("accept_ra") or {}), "networkd": list(old.get("networkd") or []),
           "made": list(old.get("made") or []), "prefixes": list(old.get("prefixes") or [])}
    if "forwarding" in old:
        rec["forwarding"] = old["forwarding"]
    else:
        v = _get(runner, FORWARDING)
        if v not in ("0", "1"):                     # unknown before us: a later read would take our own 1 for it
            raise KaskadError(tr("gw_v6sys.unread", name=FORWARDING))
        rec["forwarding"] = v
    good, bad = ra_ifaces(runner)
    if bad:
        raise KaskadError(tr("gw_v6sys.ifname", ifaces=", ".join(sorted(bad))))
    for iface in sorted(good):
        if iface not in rec["accept_ra"] and _get(runner, key(iface, "accept_ra")) == "1":
            rec["accept_ra"][iface] = "1"
        f = networkd_file(iface)
        if f and f not in rec["networkd"]:
            rec["networkd"].append(f)
    p = ula48(prefix) if prefix else None
    if p and p not in rec["prefixes"]:
        rec["prefixes"].append(p)
    if not recorded() or rec != old:
        _save(rec)
    return rec


def sysctl_text(rec):
    lines = ["%s = %s" % (key(i, "accept_ra"), RA_ON) for i in sorted(rec.get("accept_ra") or {})]
    return SYSCTL_HEAD + "\n".join(lines + ["%s = 1" % FORWARDING]) + "\n"


def _write(rel, text, done):
    p = paths.P(rel)
    if util.read_text(p) == text:
        return
    try:
        util.atomic_write(p, text, 0o644)
    except OSError as e:
        raise KaskadError(tr("gw_v6sys.write", file=rel, error=e))
    done.append(tr("gw_net.done.written", file=rel))


def apply(runner, rec):
    """The files, then accept_ra = 2 where it is 1 on a recorded interface, then forwarding = 1 (only what differs).
    Returns the list of changes; raises KaskadError (the caller left the kill switch in place before)."""
    done = []
    _write(SYSCTL_FILE, sysctl_text(rec), done)
    for f in rec.get("networkd") or []:
        d = dropin_dir(f)
        if not os.path.isdir(paths.P(d)):
            if d not in rec["made"]:
                rec["made"].append(d)
                _save(rec)                                  # written down before the directory is made
            try:
                os.makedirs(paths.P(d), exist_ok=True)
                os.chmod(paths.P(d), 0o755)
            except OSError as e:
                raise KaskadError(tr("gw_v6sys.write", file=d, error=e))
        _write(dropin_path(f), DROPIN_TEXT, done)
    done.extend(_ra_on(runner, rec))
    if _get(runner, FORWARDING) != "1":
        done.append(_set(runner, FORWARDING, "1"))
    return done


def _ra_on(runner, rec):
    done = []
    for iface in sorted(rec.get("accept_ra") or {}):
        if _get(runner, key(iface, "accept_ra")) == "1":
            done.append(_set(runner, key(iface, "accept_ra"), RA_ON))
    return done


def transit_closed():
    """REV-V2 З-2: forwarding of IPv6 was not 1 before V6T (the record; before the record — the value now: the switch-on
    applies nft first) — gw_fwd6 forwards only the devices and their answers, the rest is dropped (transit between the
    outer interfaces, the capture of V0 from outside). Before us 1 (Docker, a VPN of the administrator): the forward
    stays as it was — V6T opens nothing that was closed and closes nothing that was open (the transit open is not
    ours). A record without the value — closed."""
    if recorded():
        return load().get("forwarding") != "1"
    return (util.read_text(paths.P(PROC_FORWARDING)) or "").strip() != "1"


def keep_ra(runner):
    """Р-12 on its own, first in ``ensure``: forwarding is 1 already (ifupdown re-upped an interface with its
    accept_ra 1) — 1 → 2 on the recorded interfaces now, so a step of ensure that fails afterwards (ip -6 rule,
    ip6tables, a new interface name) does not cost the node its IPv6. No record or forwarding not 1 — nothing."""
    if not recorded() or _get(runner, FORWARDING) != "1":
        return []
    return _ra_on(runner, load())


def problems(runner, rec=None):
    """The watchdog: forwarding off, accept_ra = 1 (RA ignored under forwarding) on a recorded interface or on one that
    depends on RA, the sysctl file or a drop-in not as written."""
    rec = load() if rec is None else rec
    out = []
    got = _get(runner, FORWARDING)
    if got != "1":
        out.append(tr("gw_v6sys.forwarding", got=got if got is not None else "—"))
    good, _ = ra_ifaces(runner)
    for iface in sorted(set(rec.get("accept_ra") or {}) | good):
        if _get(runner, key(iface, "accept_ra")) == "1":
            out.append(tr("gw_v6sys.accept_ra", iface=iface))
    if util.read_text(paths.P(SYSCTL_FILE)) != sysctl_text(rec):
        out.append(tr("gw_v6sys.file", file=SYSCTL_FILE))
    for f in rec.get("networkd") or []:
        if util.read_text(paths.P(dropin_path(f))) != DROPIN_TEXT:
            out.append(tr("gw_v6sys.file", file=dropin_path(f)))
    return out


# ── the way back (gw v6 off, gw disable, purge — С-5; rollback by hand §10.2) ─

def unforward(runner, rec):
    """forwarding and accept_ra back to the recorded values — only where the value is still ours (1, 2): a value
    someone changed meanwhile stays his. Forwarding first (its write of 0 purges nothing). Returns (changes, errors —
    the texts of the refusals); never raises."""
    done, errors = [], []
    steps = [(FORWARDING, "1", rec.get("forwarding"))]
    steps += [(key(i, "accept_ra"), RA_ON, v) for i, v in sorted((rec.get("accept_ra") or {}).items())]
    for k, ours, was in steps:
        if was is None or was == ours or _get(runner, k) != ours:
            continue
        try:
            done.append(_set(runner, k, was))
        except KaskadError as e:
            errors.append(str(e))
    return done, errors


def restore(runner, log=None):
    """Everything of ``apply`` back (gw v6 off, gw disable, purge, the leftovers of a switch-off by the watchdog):
    forwarding and accept_ra, then /etc/sysctl.d/90-kaskad-v6.conf and the drop-ins (with a directory this module
    made, when empty), and only then v6-sys.json. A step refused — the record stays (the watchdog tries again).
    Nothing without the record. Returns the list of changes; never raises. ``log`` — where a refusal is told (the
    watchdog passes its own: once an hour, not every minute)."""
    if not recorded():
        return []
    rec = load()
    done, errors = unforward(runner, rec)
    files = [SYSCTL_FILE]                               # + every drop-in of ours (§10.2: the same glob by hand)
    root = paths.root()
    for p in sorted(glob.glob(paths.P("%s/*.network.d/%s" % (NETWORK_DIR, DROPIN)))):
        rel = p[len(root):] if root and p.startswith(root) else p
        if rel not in files:
            files.append(rel)
    for rel in files:
        try:
            os.unlink(paths.P(rel))
            done.append(tr("gw_v6sys.removed", file=rel))
        except FileNotFoundError:
            pass
        except OSError as e:
            errors.append(tr("gw_v6sys.write", file=rel, error=e))
    for d in rec.get("made") or []:
        try:
            os.rmdir(paths.P(d))                        # only an empty one: someone's file there stays with it
        except OSError:
            pass
    if errors:
        with util.journal_lang():
            line = tr("gw_v6sys.restore_failed", errors="; ".join(errors))
        (log or util.log_action)(line)
        return done
    try:
        os.unlink(record_path())
    except FileNotFoundError:
        pass
    except OSError:
        return done
    return done
