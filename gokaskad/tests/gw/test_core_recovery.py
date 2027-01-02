"""Exercise panel callbacks with a fake gateway, egress and release, without network."""
import json
import os
from pathlib import Path
import subprocess
from unittest import mock

from kaskad import paths, sysrun
from kaskad.errors import KaskadError, LockedError
from kaskad.gw import xray
from kaskad.panel import api, routes
from tests.gw.test_w1w2_gap_a import _build_xray_zip, _FakeResp
from tests.gwcase import GwCase


class CoreRecoveryTest(GwCase):
    def setUp(self):
        super().setUp()
        self.run_path = xray.install_binary(self.w.runner)
        self.base_sha = xray.file_sha256(self.run_path)
        data, sha = _build_xray_zip(b"#!/bin/sh\n# Xray 26.11.9\n")
        self.units = [xray.UNIT, xray.EGRESS_UNIT]
        for unit in self.units:
            self.w.sysd.units[unit] = {"active": True, "enabled": True, "packaged": True}
        self.fail_once = None
        self.restarts = []
        original = self.w.runner.run

        def run(argv, *args, **kwargs):
            if "/.xray-upd-" in argv[0]:
                return sysrun.Result(argv, 0, "Xray 26.11.9" if argv[1] == "version" else "OK", "")
            if argv[:2] == ["systemctl", "restart"] and argv[2] in self.units:
                self.restarts.append(argv[2])
                if self.fail_once == argv[2]:
                    self.fail_once = None
                    self.w.sysd.units[argv[2]]["active"] = False
                    return sysrun.Result(argv, 1, "", "failed to start")
            return original(argv, *args, **kwargs)

        def download(req, timeout):
            return _FakeResp(("SHA2-256= %s\n" % sha).encode() if req.full_url.endswith(".dgst") else data)

        for patch in (mock.patch.object(self.w.runner, "run", side_effect=run),
                      mock.patch.object(xray, "_default_urlopen", side_effect=download),
                      mock.patch.object(api, "runner", return_value=self.w.runner)):
            patch.start()
            self.addCleanup(patch.stop)

    def deferred(self):
        req = routes.Request("POST", "/api/gw/xray/update", listener="proxy", body=b'{"version":"26.11.9"}')
        doc = json.loads(api.gw_xray_update(req).body)
        self.assertTrue(doc["restart_pending"])
        self.assertEqual(len(req.after), 1)
        self.assertTrue(doc["sha256_verified"])
        self.assertEqual(doc["rollback_version"], xray.XRAY_VERSION)
        return doc, req.after[0]

    def test_recovery_after_response_even_if_egress_is_now_inactive(self):
        self.fail_once = xray.EGRESS_UNIT
        doc, callback = self.deferred()
        self.assertEqual(self.restarts, [])
        xray.finish_core_restart(self.w.runner, "stale")
        with self.assertRaises(LockedError):
            xray.rollback_core(self.w.runner)
        callback()
        callback()
        self.assertEqual(self.restarts, self.units * 2)
        status = xray.core_status(self.w.runner)
        self.assertEqual(status["restart_id"], doc["restart_id"])
        self.assertFalse(status["restart_pending"])
        self.assertTrue(status["restart_warning"])
        self.assertEqual(xray.core_activation()["state"], "restored")
        self.assertEqual(status["sha256"], self.base_sha)
        self.assertEqual(xray.file_sha256(self.run_path), self.base_sha)

    def test_gateway_failure_is_reported_and_recovered_on_local_request(self):
        self.fail_once = xray.UNIT
        with self.assertRaises(KaskadError):
            xray.update_core(self.w.runner, target_version="26.11.9")
        self.assertEqual(self.restarts, self.units * 2)
        self.assertEqual(xray.core_activation()["state"], "restored")

    def test_repeat_update_keeps_the_actual_rollback_target(self):
        first = xray.update_core(self.w.runner, "26.11.9")
        again, callback = self.deferred()
        callback()
        self.assertEqual(again["sha256"], first["sha256"])
        self.assertEqual(xray.file_sha256(xray.prev_binary_path()), self.base_sha)
        self.assertEqual(xray.load_custom_pin()["prev_sha256"], self.base_sha)
        self.assertEqual(xray.rollback_core(self.w.runner)["sha256"], self.base_sha)

    def test_duplicate_previous_binary_does_not_offer_a_rollback(self):
        xray.update_core(self.w.runner, "26.11.9")
        Path(xray.prev_binary_path()).write_bytes(Path(paths.egress_xray()).read_bytes())
        pin = xray.load_custom_pin()
        pin.update(prev_version=pin["version"], prev_sha256=pin["sha256"])
        Path(xray.custom_pin_path()).write_text(json.dumps(pin))
        self.assertFalse(xray.core_status(self.w.runner)["can_rollback"])
        with self.assertRaises(KaskadError):
            xray.rollback_core(self.w.runner)

    def _failed_rollback(self, deferred, unit):
        updated = xray.update_core(self.w.runner, "26.11.9")
        pin = xray.load_custom_pin()
        self.restarts.clear()
        self.fail_once = unit
        if deferred:
            req = routes.Request("POST", "/api/gw/xray/rollback", listener="proxy")
            doc = json.loads(api.gw_xray_rollback(req).body)
            self.assertTrue(doc["restart_pending"])
            self.assertEqual(self.restarts, [])
            self.assertEqual(xray.file_sha256(xray.prev_binary_path()), self.base_sha)
            req.after[0]()
            req.after[0]()
            self.assertEqual(xray.core_activation()["id"], doc["restart_id"])
        else:
            with self.assertRaises(KaskadError):
                xray.rollback_core(self.w.runner)
        self.assertEqual(self.restarts, self.units * 2)
        for name in self.units:
            self.assertTrue(self.w.sysd.units[name]["active"])
        self.assertEqual(xray.core_activation()["state"], "restored")
        status = xray.core_status(self.w.runner)
        self.assertIn("26.11.9", status["restart_warning"])
        self.assertEqual(status["sha256"], updated["sha256"])
        self.assertEqual(xray.file_sha256(self.run_path), updated["sha256"])
        self.assertEqual(xray.load_custom_pin(), pin)
        self.assertEqual(status["rollback_version"], xray.XRAY_VERSION)
        self.assertFalse(os.path.lexists(xray._rollback_source_path()))
        retry = xray.rollback_core(self.w.runner)
        self.assertEqual(retry["sha256"], self.base_sha)
        self.assertFalse(retry["can_rollback"])
        self.assertFalse(os.path.exists(xray.prev_binary_path()))
        self.assertFalse(os.path.lexists(xray._rollback_source_path()))

    def test_manual_rollback_recovers_after_gateway_failure(self):
        self._failed_rollback(False, xray.UNIT)

    def test_manual_rollback_recovers_after_deferred_egress_failure(self):
        self._failed_rollback(True, xray.EGRESS_UNIT)

    def test_changed_rollback_source_is_not_reactivated_by_callback(self):
        xray.update_core(self.w.runner, "26.11.9")
        doc = xray.rollback_core(self.w.runner, restart=False)
        self.fail_once = xray.UNIT
        self.restarts.clear()
        Path(xray._rollback_source_path()).write_bytes(b"changed")
        with self.assertRaises(KaskadError):
            xray.finish_core_restart(self.w.runner, doc["restart_id"])
        self.assertEqual(xray.core_activation()["state"], "failed")
        self.assertEqual(xray.file_sha256(paths.egress_xray()), self.base_sha)
        self.assertEqual(xray.file_sha256(self.run_path), self.base_sha)
        self.assertEqual(self.restarts, self.units)

    def test_failed_recovery_does_not_report_running_services(self):
        updated = xray.update_core(self.w.runner, "26.11.9")
        doc = xray.rollback_core(self.w.runner, restart=False)
        with mock.patch.object(xray, "_restart_xray_units", side_effect=KaskadError("offline")) as restart:
            with self.assertRaises(KaskadError):
                xray.finish_core_restart(self.w.runner, doc["restart_id"])
            self.assertEqual(restart.call_count, 2)
        status = xray.core_status(self.w.runner)
        self.assertEqual(xray.core_activation()["state"], "failed")
        self.assertTrue(status["restart_warning"])
        self.assertEqual(status["sha256"], updated["sha256"])
        self.assertEqual(status["rollback_version"], xray.XRAY_VERSION)

    def test_tampered_previous_digest_is_never_restored(self):
        self.fail_once = xray.UNIT
        doc, callback = self.deferred()
        Path(xray.prev_binary_path()).write_bytes(b"changed")
        callback()
        self.assertEqual(xray.core_activation()["state"], "failed")
        self.assertFalse(xray.core_status(self.w.runner)["can_rollback"])
        self.assertEqual(xray.file_sha256(paths.egress_xray()), doc["sha256"])

    def test_minimum_before_download(self):
        for v in ("v25.12.8", "26.3.26", "26.2.99"):
            with self.assertRaises(KaskadError):
                xray.update_core(self.w.runner, target_version=v)
        xray._default_urlopen.assert_not_called()

    def test_panel_approved_core_survives_shell_recheck_until_bytes_change(self):
        _, callback = self.deferred()
        callback()
        self.assertEqual(self.restarts, self.units)
        self.assertEqual(xray.core_activation()["state"], "ok")
        repo = Path(__file__).resolve().parents[2]
        root = Path(self.root) / "opt/kaskad/lib"
        root.mkdir(parents=True, exist_ok=True)
        (root / "current").symlink_to(repo / "lib")
        def approved():
            check = 'source "$1" --lib >/dev/null 2>&1 || exit 97; egress_xray_approved "$2"'
            return subprocess.run(["bash", "-c", check, "_", str(repo / "install.sh"), self.base_sha],
                                  env=dict(os.environ, K3_OPT=str(root.parent))).returncode
        self.assertEqual(approved(), 0)
        Path(paths.egress_xray()).write_bytes(b"changed")
        self.assertEqual(approved(), 1)
