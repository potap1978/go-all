# SSH menu texts of Kaskad: area gwtt — the TrustTunnel line in “Protocols” (state only; set up in the panel,
# kaskadctl and MCP: SPEC-TT §6.5, Р-13). Format — as in core.en.sh. Keys — GWTT_…
M_en_GWTT_NOT_INST='TrustTunnel is not installed. Turn it on in the panel (“Protocols”).'
M_en_GWTT_LINE='TrustTunnel — %s, port %s, devices: %s, certificate: %s'
M_en_GWTT_ON='on'
M_en_GWTT_OFF='off'
M_en_GWTT_CERT_DOMAIN='domain'
M_en_GWTT_CERT_SELF='self-signed (it is inside the link; a domain is safer)'
M_en_GWTT_SHARED443='Shared 443: on — before rolling the version back: kaskadctl site shared443 off'
M_en_GWTT_DOWN='TrustTunnel was taken down with kaskadctl gw tt-down: the TrustTunnel exits stay down until the protocol (“Protocols”) or a TrustTunnel exit is turned on in the panel.'
M_en_GWTT_WHERE='It is set up in the panel (“Protocols” → TrustTunnel) or with kaskadctl gw tt show, gw inbound port | enable | disable tt; the link, the QR code and the file come from the panel or the user’s page /p/.'
M_en_GWTT_BAD='Only 0 here — back.'
