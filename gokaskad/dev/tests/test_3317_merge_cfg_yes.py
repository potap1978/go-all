"""3.3.7.17, dev-17 после слияния Ш2 (полоса А) и Ш5 (полоса В): ``yes`` в ``PUT /api/gw/cfg/<уровень>/<id>``
доходит до настоящего ``ops.cfg_set`` (Ш5 ждал Ш2; в tests/test_3317_api_cli.py ``cfg_set`` подменён).

Режим «one» — все на A; закрепление ``n:2`` у «Телефона» уводит его файл на B (записи в issued.json нет — файл
на адресе для устройств): ``?dry=1`` говорит это в ``confirm``; без ``yes`` — 409 ``need: confirm``, ничего не
записано; ``yes: true`` — запись; ``yes: "да"`` — 400 (не булево)."""
import json
import re
from unittest import mock

from kaskad import state
from kaskad.gw import cfg, give, model
from kaskad.panel import api, routes
from tests.helpers import RootCase
from tests.test_3317_give import doc_public
from tests.test_3317_recipe_addr import node, pool_ab6


class CfgYesRouteTest(RootCase):
    def setUp(self):
        super().setUp()
        doc_public(self)                                    # 192.0.2.0/24, 2001:db8::/32 — public (as the module of Ш3)
        st, _, _, self.da, _, _ = node()
        st["gateway"]["addresses"]["give"]["mode"] = "one"
        state.save(st)
        p = mock.patch.object(give, "pool", pool_ab6)
        p.start()
        self.addCleanup(p.stop)

    def put(self, body, query=None):
        class Req:
            listener, local_ip, after = "local", None, []

            def json(self):
                return dict(body)
        Req.query = dict(query or {})
        Req.match = re.match(api._CFG, "/api/gw/cfg/device/" + self.da)
        with mock.patch.object(api, "runner", lambda: None), mock.patch.object(api, "_changed", lambda: None):
            return json.loads(api.gw_cfg_set(Req()).body)

    def ver(self):
        return cfg.ver(model.find_device(state.load(), self.da), "addr")

    def own(self):
        return model.find_device(state.load(), self.da).get("cfg")

    def test_yes_reaches_the_real_cfg_set(self):
        body = {"section": "addr", "value": {"pin": "n:2"}}
        dry = self.put(dict(body), query={"dry": "1"})
        self.assertTrue(dry["confirm"], dry)
        self.assertIsNone(self.own())
        with self.assertRaises(routes.HttpError) as cm:
            self.put(dict(body, ver=self.ver()))
        self.assertEqual((cm.exception.status, (cm.exception.data or {}).get("need")), (409, "confirm"))
        self.assertIsNone(self.own())                                              # nothing written
        with self.assertRaises(routes.HttpError) as cm:
            self.put(dict(body, ver=self.ver(), yes="да"))
        self.assertEqual(cm.exception.status, 400)
        self.assertIsNone(self.own())
        got = self.put(dict(body, ver=self.ver(), yes=True))
        self.assertEqual(self.own(), {"addr": {"pin": "n:2"}})
        self.assertEqual(got["addr"]["now"]["n"], 2)
