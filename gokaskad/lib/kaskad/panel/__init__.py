"""Web panel of Kaskad 3 (docs/k3/SPEC-wave3.md §3, §5).

The server (``kaskad.panel.server``, WP-P1) imports every module of ``MODULES`` at start; each registers its HTTP
handlers with ``kaskad.panel.routes.route``. A module that is not written yet is skipped (ModuleNotFoundError of
that very module), a broken import inside an existing module is a real error.
"""

MODULES = (
    "kaskad.panel.api",        # WP-P1: overview, forwards, gateway, people, exits, appearance, events (SSE)
    "kaskad.panel.forwards_api",  # q05/q06: in-place port forward editing and IPv6 targets (PUT /api/forwards/<proto>/<port>)
    "kaskad.panel.scheme",     # WP-P3: scheme graph, layout, apply
    "kaskad.panel.userpage",   # WP-U:  the page of a person /p/<token>
    "kaskad.rules.panel",      # WP-R2: rules profiles and lists
    "kaskad.site.panel",       # 4.0-B: the domain, its DNS and the certificate of Let's Encrypt
    "kaskad.setup.web",        # the quick setup: /api/setup/* under the secret path /setup-<secret>/
    "kaskad.panel.ux",         # 3.3.3 UX: the bot, the keys of the AI agent, the journal and restart of a protocol
    "kaskad.panel.host",       # A7: the light health of the node and its history (SPEC-node-score §3.8)
    "kaskad.gw.inbounds.tt_panel",   # 3.3.7.17 TT В4: GET /api/gw/tt — the card of TrustTunnel (SPEC-TT §6.2)
    "kaskad.gw.v6_panel",      # V6T (3.3.7.17): «IPv6 для устройств» — GET/PUT /api/gw/v6 (SPEC-V6T §9)
    "kaskad.panel.nodes",      # NODE-W1: «Ноды выхода» and the window «Добавить ноду выхода» (/api/gw/nodes*)
    "kaskad.panel.apiv1",      # 3.4 2C: user limits, 90d stats, K1 webhooks, T1 Bearer REST (/api/v1/*, /api/gw/limits*)
    "kaskad.panel.migrate_api",  # 3.4 2D: SSH Auto-Migration wizard (/api/backup/ssh-migrate/*)
    "kaskad.panel.ai_api",     # 3.4 2E: AI Operator, OAuth 2.0, voice STT, and HTTP MCP (/api/gw/ai/*, /api/v1/mcp)
)
