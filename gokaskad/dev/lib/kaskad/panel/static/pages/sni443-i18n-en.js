/* Kaskad 3.3.7.17 — English texts of «Domain and site › Shared port 443» (pages/sni443.js, step С3). Same keys as
   sni443-i18n-ru.js; laid over the Russian one (a missing key stays Russian). */
window.KASKAD_I18N_ADD_EN = window.KASKAD_I18N_ADD_EN || {};
window.KASKAD_I18N_ADD_EN.sni443 = {
  "sni.title": "Shared port 443",
  "sni.lead": "Several protocols on one port, sorted by the server name",
  "sni.cost": "All traffic on 443 will go through the router: a little more CPU load. Links already given stay the same",
  "sni.cost.brief": "Routing traffic on port 443 adds a small CPU cost and keeps existing links valid.",
  "sni.rollback": "Before rolling back the version:",
  "sni.node": "sorted by name",
  "sni.rest": "everything else",
  "sni.now": "as now",
  "sni.site": "the site behind it",
  "sni.nginx": "site (nginx)",
  "sni.ttOn": "TrustTunnel on 443 is turned on in the TrustTunnel settings",
  "sni.ttLink": "TrustTunnel settings",
  "sni.ttOff": "not on",
  "sni.confT": "Turn on shared port 443?",
  "sni.offT": "Turn off shared port 443?",
  "sni.on": "on",
  "sni.off": "off",
  "sni.free": "free",
  "sni.closed": "closed",
  "sni.install": "First we install: {packages}",
  "sni.dClose": "Apart from TrustTunnel “on 443”, connections to 443 are closed: port 443 has no other holder here",
  "sni.busyOn": "Turning shared port 443 on…",
  "sni.busyOff": "Turning shared port 443 off…",
  "sni.onDone": "Shared port 443 is on",
  "sni.offDone": "Shared port 443 is off",
  "sni.failed": "The last switching on failed: {why}",
  "sni.unitDown": "The router is not running — the watchdog restarts it within a minute.",
  "sni.notAlone": "Not only the router holds 443 — see ss -ltnp 'sport = :443'.",
  "sni.mapOld": "The map of the router is behind the server’s settings — the watchdog re-reads it within a minute."
};
