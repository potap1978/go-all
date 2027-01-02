"""Stand-in of kaskad/gw/model.py (WP4): devices of an inbound and the route of a device (SPEC §2)."""

XRAY_KINDS = ("socks5", "vless")       # kaskad.rules.apply reads it at import (VLESS: the per-user chains of wave 3)
XRAY_BRIDGED = ("tt",)                 # the same (SOCKS_KINDS: TrustTunnel — the bridge gw-tt, SPEC-TT §6.1)
# issue_os.offers reads it: the kinds the gateway knows (the real model.INBOUND_KINDS, «tt» since the joint С-3)
INBOUND_KINDS = ("wg", "awg1", "awg2", "awg3", "l2tp", "pptp", "sstp", "ikev2", "openvpn", "ocserv", "socks5",
                 "vless", "hy2", "tt")


def devices_for(st, kind):
    return [d for d in (st.get("gateway") or {}).get("devices") or [] if kind in (d.get("access") or [])]


def route_of(st, device):
    gw = st.get("gateway") or {}
    route = device.get("route")
    if not route:
        for u in gw.get("users") or []:
            if u.get("id") == device.get("user"):
                route = u.get("route")
    if not route:
        route = (gw.get("routes") or {}).get("default") or {"via": "pool", "fail": "block"}
    if isinstance(route, str):
        route = {"via": route, "fail": "block"}
    return route


def client_host(st):
    """The name of the settings (R-3318a, ``model.client_host``): no site in these tests — ``gateway.host`` as set."""
    return str((st.get("gateway") or {}).get("host") or "")
