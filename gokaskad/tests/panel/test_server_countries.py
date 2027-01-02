import json
import time
from unittest.mock import patch

from kaskad import util
from kaskad.exit_providers import control
from kaskad.gw import ripe
from kaskad.gw.nodes import store
from tests.panel.panelcase import PanelCase

NODE = "n-1234abcd"
EXIT = "e-0123456789"
URL = "/api/gw/display-country"


class CountryTests(PanelCase):
    def test_specific_ripe_network_precedes_allocation_and_replaces_old_cache(self):
        ip = "193.0.6.139"
        net = dict(objectClassName="ip network", startAddress="193.0.6.0", endAddress="193.0.6.255", country="RU")
        util.atomic_write(ripe.cache_path(), json.dumps({"k3":dict(ip=ip,cc="GB",until=time.time()+3000)}))
        self.assertNotIn("k3",ripe.labels())
        with patch.object(ripe,"_inventory",return_value=({"k3":ip},{})), \
                patch.object(ripe.http.client,"HTTPSConnection") as conn:
            reply = conn.return_value.getresponse.return_value
            reply.status = 200
            reply.read.return_value = json.dumps(net).encode()
            ripe.refresh()
            ripe.refresh()
            self.assertEqual(ripe.labels()["k3"], {"code":"RU","source":"ripe"})
            self.assertEqual(conn.call_count, 1)
            self.assertEqual(conn.call_args[0][0], "rdap.db.ripe.net")
            self.assertEqual(conn.return_value.request.call_args[0][1], "/ip/" + ip)
            reply.read.return_value = json.dumps(dict(net,country="ZZ")).encode()
            self.assertEqual(ripe._lookup(ip), "")
            reply.status = 302
            self.assertEqual(ripe._lookup(ip), "")
            self.assertEqual(conn.call_count, 3)  # no redirect or fallback to a broader allocation
        for key, value in (("startAddress","193.0.6.140"), ("endAddress","193.0.6.138"),
                           ("startAddress","::1"), ("objectClassName","entity"), ("country",None)):
            self.assertFalse(ripe._rdap_country(dict(net,**{key:value}),ip))
        self.assertEqual(ripe._rdap_country(dict(net,startAddress="2001:67c:2e8::",
                                               endAddress="2001:67c:2e8::ff",country="NL"),"2001:67c:2e8::1"),"NL")

    def test_main_server_uses_machine_addresses_even_for_an_unrelated_domain(self):
        from kaskad.gw import addresses
        machine = {"addrs":[{"v":4,"ip":"193.0.6.139"},{"v":4,"ip":"10.0.0.5"}],
                   "route":{"src":"10.0.0.5"},"nat":[{"local":"10.0.0.5","ip":"193.0.6.140"}]}
        with patch.object(ripe.state,"load",return_value={"gateway":{"host":"panel.example.uk"}}), \
                patch.object(addresses,"load_cache",return_value=machine), patch.object(ripe.socket,"getaddrinfo") as dns:
            self.assertEqual(ripe._server_ip(),"193.0.6.140")
            machine["route"] = {}
            self.assertEqual(ripe._server_ip(),"")
            machine["nat"] = []
            self.assertEqual(ripe._server_ip(),"193.0.6.139")
            machine.clear()
            self.assertEqual(ripe._server_ip(),"")
            machine.update(addrs=[],addresses6=[{"ip":"2001:67c:2e8::1"}])
            self.assertEqual(ripe._server_ip(),"2001:67c:2e8::1")
            dns.assert_not_called()

    def test_ripe_only_for_matching_network_no_private_ips_or_guessing(self):
        for doc in (None, {}, {"objectClassName":"entity","country":"NL"},
                    {"data":{"located_resources":[dict(resource="193.0.0.0/19",location="GB")]}}):
            self.assertEqual(ripe._rdap_country(doc, "193.0.6.139"), "")
        with patch.object(ripe.http.client,"HTTPSConnection") as conn:
            for ip in ("127.0.0.1","10.11.22.33","::1","ff02::1","not-an-address"):
                self.assertEqual(ripe._lookup(ip),"")
            conn.assert_not_called()
        self.assertEqual(len(ripe.ISO),249)

    def test_display_override_and_restore_do_not_touch_routing(self):
        node={"id":NODE,"exits":[{"id":EXIT}]}
        inventory=({"k3":"193.0.6.139",NODE:"193.0.6.139"},{EXIT:NODE})
        with patch.object(store,"exists",return_value=True),patch.object(store,"load",return_value={"nodes":[node]}), \
                patch.object(ripe,"_inventory",return_value=inventory), \
                patch.object(ripe,"_lookup",return_value="NL") as lookup, \
                patch.object(ripe,"_provider_labels",return_value={NODE:"FI"}):
            ripe.refresh()
            ripe.refresh()
            lookup.assert_called_once()
            self.assertEqual(ripe.countries(),{"k3":"NL",NODE:"FI",EXIT:"FI"})
            body=dict(target=EXIT,code="IS")
            self.assertEqual(self.call("PATCH",URL,body,csrf=False).status,403)
            self.assertEqual(self.call("PATCH",URL,body,tunnel=False).status,401)
            result=self.call("PATCH",URL,body)
            self.assertEqual(result.status,200)
            self.assertNotIn("193.0.",result.text)
            self.assertEqual(result.json()["target"],NODE)
            self.assertEqual(ripe.countries()[NODE],"IS")
            self.assertEqual(ripe.labels()[EXIT]["source"],"manual")
            self.assertEqual(self.call("PATCH",URL,dict(target=NODE,code="")).status,200)
            self.assertEqual(ripe.labels()[EXIT]["source"],"provider")
            self.assertEqual(ripe.countries()[NODE],"FI")
            for value in ["ZZ","USA","de",False,[],None,{"country":"NL"}]:
                self.assertEqual(self.call("PATCH",URL,dict(target=NODE,code=value)).status,400)
            self.assertEqual(self.call("PATCH",URL,dict(target="n-ffffffff",code="GB")).status,400)
            self.assertEqual(self.call("PATCH",URL,dict(target="k3",code="GB")).status,200)
            self.assertEqual(ripe.countries()["k3"],"GB")

    def test_confirmation_beats_requested_region_and_ambiguous_orders_are_ignored(self):
        self.assertEqual(ripe._quote_country({"label":"Standard 2 GB RAM 50 GB SSD"}),"")
        self.assertEqual(ripe._quote_country({"label":"Promo Helsinki 2 GB"}),"FI")
        self.assertEqual(ripe._quote_country({"country_code":"IS","label":"Basic"}),"IS")
        with control._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS pilot (id TEXT PRIMARY KEY, doc TEXT NOT NULL)")
            for i,(label,approved,code) in enumerate([("Promo Helsinki",True,"linked"),
                                                     ("FI / NL",True,"linked"),("FI",False,"linked"),
                                                     ("NL",True,"failed"),("",True,"linked")]):
                doc = dict(node_id="n-%08d"%i,country="Germany",quote=dict(label=label),
                           _approved=approved,code=code)
                db.execute("INSERT INTO pilot VALUES(?,?)",(str(i),json.dumps(doc)))
        self.assertEqual(ripe._provider_labels(), {"n-00000000":"FI"})

    def test_manual_label_avoids_external_requests_until_auto_resumes(self):
        with patch.object(ripe, "_inventory", return_value=({"k3":"193.0.6.139"}, {})), \
                patch.object(ripe, "_lookup", return_value="NL") as lookup:
            ripe.set_label("k3", "IS")
            ripe.refresh()
            lookup.assert_not_called()
            self.assertEqual(ripe.labels()["k3"], {"code":"IS","source":"manual"})
            ripe.set_label("k3", "")
            ripe.refresh()
            lookup.assert_called_once()
            self.assertEqual(ripe.labels()["k3"], {"code":"NL","source":"ripe"})

    def test_expired_wrong_or_failed_lookup_gets_no_flag(self):
        util.atomic_write(ripe.cache_path(), json.dumps({"k3":dict(cc="FI",until=time.time()-2)}))
        self.assertNotIn("k3",ripe.countries())
        with patch.object(ripe,"_inventory",return_value=({"k3":"193.0.6.139"},{})), \
                patch.object(ripe,"_lookup",return_value="") as lookup:
            ripe.refresh()
            ripe.refresh()
            lookup.assert_called_once()
        self.assertEqual(ripe.labels(),{})

    def test_legacy_exit_reuses_unique_node_country_but_does_not_infer_ownership(self):
        from kaskad.gw import exits
        nodes = [{"id": NODE, "addr4": "193.0.6.139"}]
        with patch.object(store, "exists", return_value=True), patch.object(store, "load", return_value={"nodes":nodes}), \
                patch.object(exits, "pool", return_value=[{"id":EXIT, "host":"193.0.6.139:443"}]), \
                patch.object(exits, "all_line_ids", return_value=[(EXIT,1,"abroad")]), \
                patch.object(ripe.state, "load", return_value={}), patch.object(ripe, "_lookup", return_value="NL"):
            ripe.refresh()
            self.assertEqual(ripe.set_label(EXIT, "IS"), NODE)
            self.assertEqual(ripe.countries(), {NODE:"IS",EXIT:"IS"})
            self.assertEqual(store.owners(), {})
            nodes.append({"id":"n-abc12345","addr4":"193.0.6.139"})
            ripe.refresh()
            self.assertEqual(ripe.labels()[EXIT], {"code":"NL","source":"ripe"})
            self.assertEqual(ripe.set_label(EXIT, "DE"), EXIT)
            self.assertEqual(ripe.countries()[NODE], "IS")

    def test_first_timeout_is_retried_then_backed_off(self):
        clock = time.time()
        with patch.object(ripe, "_inventory", return_value=({"k3":"193.0.6.139"}, {})), \
                patch.object(ripe, "_lookup", side_effect=["", "", "NL"]) as lookup, \
                patch.object(ripe.time, "time", return_value=clock) as now:
            for delta in (0, ripe.INTERVAL, ripe.INTERVAL * 2):
                now.return_value = clock + delta
                ripe.refresh()
            self.assertEqual(lookup.call_count, 2)
            now.return_value = clock + ripe.RETRY + ripe.INTERVAL
            ripe.refresh()
            self.assertEqual(ripe.countries()["k3"], "NL")
