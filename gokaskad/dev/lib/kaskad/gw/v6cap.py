"""V0 — the IPv6 «capture» of OpenConnect and IKEv2 (k3/handoff/SPEC-V6T-2026-11-02.md §7.1, Р-13, Р-15, И-8).

Before V0 the two inbounds gave a device IPv4 only, so the device's own IPv6 (of its provider) went past the tunnel:
DoH of a browser, IPv6 literals and a DNS of another adapter reached the world without the server. Now, always (the
switch of V6T does not matter), ocserv gives every session one /128 of ``<P>:b00::/64`` and strongSwan an address of
``<P>:800::1:0/112`` with the selector ``::/0``: the device sends its IPv6 into the tunnel, and the node forwards none
of it (``gw_fwd6``: ``iifname "kgw-oc*" drop`` and, while IKEv2 is on, ``meta ipsec exists drop``; with
``forwarding=0`` the kernel itself) — a quiet refusal, Happy Eyeballs goes to IPv4 (a ULA source is the last choice of
RFC 6724 for a global destination anyway). L2TP, PPTP and SSTP keep ``ipv6=deny``: only an honest text (Р-15).

Not where the server has no IPv6: the kernel booted with ``ipv6.disable=1`` (or there is no /proc/sys/net/ipv6), or
``disable_ipv6=1`` on ``all``/``default`` (the tun device of a session would get no address). Then the files are as
before V0 and the issuance says the device's own IPv6 may bypass the server. A value that is not read is no reason:
the capture stays (closing the leak is the safe side; on a server /proc is always there).

    prefix(path=None)  -> "fdXX:XXXX:XXXX::/48": RFC 4193, the 40 bits of the global ID from an HMAC keyed by
                          /etc/machine-id (machine-id(5): the id itself goes nowhere), FALLBACK without one. Nothing is
                          written: the same server always gives the same prefix — V6T takes it as its default at the
                          first switch-on, so the addresses of the capture do not move then.
    oc_network()       -> "<P>:b00::/64"        ocserv ``ipv6-network`` (``ipv6-subnet-prefix = 128``)
    ikev2_pool()       -> "<P>:800::1:0/112"    swanctl pool ipsec.POOL6
    why_off()          -> None | "kernel_off" | "sys_off"
    on()               -> no reason against the capture
    notes()            -> [] | [the text «cap_off»] for the issuance of OpenConnect and IKEv2
    ppp_text()         -> the text «ppp»: the device's own IPv6 goes past the server (L2TP, PPTP, SSTP)
"""

import hashlib
import hmac
import ipaddress
import os

from kaskad import paths
from kaskad.bench import machine
from kaskad.i18n import tr

FALLBACK = "fd6b:6173:6b61::/48"
MSG = b"kaskad-v6cap"                   # the HMAC of machine-id(5) is per application: not the one of bench (mid)
OC_NET = 0xb00                          # the 4th group = the third octet of the IPv4 pool: 10.77.11 (ocserv) -> b00
IKEV2_NET = 0x800                       # 10.77.8 (IKEv2) -> 800
IPV6_DISABLE = "/sys/module/ipv6/parameters/disable"     # the same file as gw/net.ipv6_off (no ip6 table then)
PROC_NET = "/proc/sys/net"


def prefix(path=None):
    """The /48 of this server (RFC 4193: ``fd`` + 40 bits). ``path`` — another machine-id file (tests)."""
    raw = machine.machine_id(path)
    if not raw:
        return FALLBACK
    gid = hmac.new(raw.encode("ascii"), MSG, hashlib.sha256).digest()[:5]
    return str(ipaddress.IPv6Network((int.from_bytes(b"\xfd" + gid + bytes(10), "big"), 48)))


def _sub(net, plen, host=0):
    base = int(ipaddress.IPv6Network(prefix()).network_address)
    return str(ipaddress.IPv6Network((base | (net << 64) | host, plen)))


def oc_network():
    return _sub(OC_NET, 64)


def ikev2_pool():
    """``<P>:800::1:0/112`` — 65 534 addresses (strongSwan skips the first and the last of a subnet)."""
    return _sub(IKEV2_NET, 112, 1 << 16)


def _flag(path):
    """A flag of /proc/sys: True — not 0, False — 0, None — not read."""
    try:
        with open(path, "r", encoding="ascii", errors="replace") as f:
            return int(f.read(32).strip()) != 0
    except (OSError, ValueError):
        return None


def why_off():
    """Why the capture is not written: "kernel_off" — the kernel has no IPv6 (``ipv6.disable=1``, or /proc/sys/net
    without ipv6); "sys_off" — ``disable_ipv6=1`` on ``all`` or ``default``; None — nothing against it (a value
    not read is not a reason)."""
    try:
        with open(paths.P(IPV6_DISABLE), "r", encoding="ascii", errors="replace") as f:
            if f.read(8).strip() == "1":
                return "kernel_off"
    except OSError:
        pass
    net = paths.P(PROC_NET)
    if os.path.isdir(net) and not os.path.isdir(os.path.join(net, "ipv6")):
        return "kernel_off"
    for where in ("all", "default"):
        if _flag(os.path.join(net, "ipv6", "conf", where, "disable_ipv6")) is True:
            return "sys_off"
    return None


def on():
    return why_off() is None


def notes():
    """The note of the issuance of OpenConnect and IKEv2: only when the capture is off."""
    return [] if on() else [tr("gw_in_v6cap.cap_off")]


def ppp_text():
    return tr("gw_in_v6cap.ppp")
