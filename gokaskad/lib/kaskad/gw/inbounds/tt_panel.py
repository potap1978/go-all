"""``GET /api/gw/tt`` — the card of TrustTunnel in the panel (SPEC-TT §6.2, step В4): exactly the shape of
``kaskadctl gw tt show --json`` (gw/inbounds/tt.py ``show``), no secret — no link, no password, no key, no file of the
server. The view of the card is step В4б (pages/tt.js). Switching on, the port and the settings — the shared routes of
the inbounds (``/api/gw/inbounds/<kind>/…``); the shared 443 — site/panel.py (step С3).

Registered by ``kaskad.panel.MODULES``. ``runs``: the card asks systemd whether the unit runs (``systemctl
is-active``) — a GET of a foreign page is refused as a change is (panel/routes.py)."""

from kaskad.errors import KaskadError
from kaskad.panel import routes
from kaskad.panel.routes import json_response, route


@route("GET", r"/api/gw/tt", runs=True)
def gw_tt(req):
    from kaskad.gw.inbounds import tt
    from kaskad.panel import api
    try:
        return json_response(tt.show(api.runner()))
    except KaskadError as e:
        raise routes.core_error(e)
