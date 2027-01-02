"""Editing and importing synthetic proxy keys alongside existing exits and subscriptions."""

import json
from unittest import mock

from kaskad import state
from kaskad.errors import KaskadError
from kaskad.gw import exits, exitsubs, model, ops, policy_ops, subfetch
from tests.fakes_gw import VLESS_A, VLESS_B, write_pool, write_ru_pool
from tests.test_335_rename import RenameCase
from tests.test_gw_exitsubs import IP_URL


LOGIN = "syntheticLogin"
PASS = "syntheticPassword"
SOCKS = "socks5://%s:%s@192.0.2.55:1080?udp=0" % (LOGIN, PASS)
HTTP = "http://%s:%s@192.0.2.46:8080" % (LOGIN, PASS)
INTERNAL = HTTP.replace("http:", "http-proxy:")


class IntegrityTest(RenameCase):
    def test_owned_proxy_edited_then_rotated_keeps_owner_id_route_and_udp(self):
        sid = self.add(IP_URL, SOCKS + "\n" + VLESS_B)["sub"]["id"]
        eid, other = self.ids()
        self.route_all(eid)
        before = self.routes()
        dry = policy_ops.exit_edit(self.w.runner, eid, udp=True, dry=True)
        self.assertEqual(self.pool()[0], SOCKS)
        result = policy_ops.exit_edit(self.w.runner, eid, udp=True)
        self.assertEqual(result["id"], eid)
        self.assertEqual(result["id"], dry["id"])
        self.assertEqual(exitsubs.owners()[eid]["sub"], sid)
        self.assertTrue(self.pool()[0].endswith("?udp=1"))
        fresh = SOCKS.replace(PASS, PASS + "New") + "#Rotated"
        self.feed.bodies[IP_URL] = fresh + "\n" + VLESS_B
        self.assertTrue(self.refresh()["ok"])
        self.assertEqual(self.pool(), [fresh.replace("?udp=0", "?udp=1"), VLESS_B])
        self.assertEqual(self.ids(), [eid, other])
        self.assertEqual(self.routes(), before)
        self.assertEqual(exitsubs.owners()[eid]["sub"], sid)
        for secret in (LOGIN, PASS):
            self.assertNotIn(secret, json.dumps(exitsubs.load()) + self.journal() + str(result))

    def test_competing_proxy_in_other_role_aborts_edit(self):
        write_pool([SOCKS, VLESS_A])
        eid = self.ids()[0]
        run = policy_ops.run
        def race(*args, **kwargs):
            result = run(*args, **kwargs)
            write_ru_pool([SOCKS.replace("1080", "1085").replace(PASS, "rotated")])
            return result
        with mock.patch.object(policy_ops, "run", side_effect=race), self.assertRaises(KaskadError):
            policy_ops.exit_edit(self.w.runner, eid, port=1085)
        self.assertEqual(self.pool(), [SOCKS, VLESS_A])

    def test_legacy_import_does_not_fetch_authenticated_http_proxy(self):
        self.assertTrue(ops.exit_preview(self.w.runner, IP_URL)["subscription"])
        self.assertTrue(ops.exit_preview(self.w.runner, "http://192.0.2.10:80")["subscription"])
        with mock.patch.object(subfetch, "expand", side_effect=AssertionError("proxy sent to downloader")):
            preview = ops.exit_preview(self.w.runner, HTTP)
            self.assertFalse(preview["subscription"])
            result = ops.exit_add(self.w.runner, HTTP)
        self.assertEqual(self.pool(), [INTERNAL])
        for secret in (LOGIN, PASS):
            self.assertNotIn(secret, str(preview) + str(result) + self.journal())

    def test_concurrent_add_has_its_own_destination(self):
        gid = policy_ops.group_add(self.w.runner, "Proxies")["id"]
        append = self.w.script.egress_add
        def concurrent(text):
            write_pool([VLESS_A])
            return append(text)
        with mock.patch.object(self.w.script, "egress_add", side_effect=concurrent):
            result = ops.exit_add(self.w.runner, SOCKS, group=gid)
        self.assertEqual([row["id"] for row in result["added"]], [exits.exit_id(SOCKS)])
        self.assertNotEqual(model.exit_pref(state.load(), exits.exit_id(VLESS_A)).get("group"), gid)

    def test_invalid_edit_host_does_not_echo_a_pasted_credential(self):
        for value in ("192.0.2.55:1080:%s:%s" % (LOGIN, PASS), HTTP, "%s:%s@host" % (LOGIN, PASS)):
            with self.assertRaises(KaskadError) as exc:
                exits.valid_exit_host(value)
            self.assertNotIn(PASS, str(exc.exception))
            self.assertNotIn(LOGIN, str(exc.exception))

    def test_owned_edit_failure_rolls_back_alias_and_mode(self):
        self.add(IP_URL, SOCKS)
        doc = exitsubs.load()
        self.w.script.replace_rc = 1
        with self.assertRaises(KaskadError):
            policy_ops.exit_edit(self.w.runner, self.ids()[0], udp=True)
        self.assertEqual(self.pool(), [SOCKS])
        self.assertEqual(exitsubs.load(), doc)

    def test_domestic_retry_never_writes_a_second_copy_of_same_account(self):
        gid = policy_ops.group_add(self.w.runner, "Domestic", role="ru")["id"]
        self.assertEqual(len(ops.exit_add(self.w.runner, SOCKS + "\n" + SOCKS.replace(PASS, "alt"),
                                          group=gid)["added"]), 1)
        self.assertEqual(exits.pool_lines("ru"), [SOCKS])

        def race(*args, **kwargs):
            write_ru_pool([SOCKS, INTERNAL.replace(PASS, "other")])
            return exitsubs.RC_POOL_CHANGED, [], []

        with mock.patch.object(exitsubs, "write_pool", side_effect=race) as writer, self.assertRaises(KaskadError):
            ops.exit_add(self.w.runner, INTERNAL, group=gid)
        self.assertEqual(writer.call_count, 1)
        self.assertEqual(exits.pool_lines("ru"), [SOCKS, INTERNAL.replace(PASS, "other")])
        self.assertEqual(self.pool(), [])

    def test_subscription_secret_never_becomes_a_proxy(self):
        secret_url = IP_URL + "?access_token=" + PASS
        self.assertTrue(ops.exit_preview(self.w.runner, secret_url)["subscription"])
        self.assertEqual(exitsubs.normalize(secret_url)[0], secret_url)
        with self.assertRaises(KaskadError):
            exitsubs.normalize(HTTP)
        self.assertFalse(self.feed.calls)
