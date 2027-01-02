"""Hosting browser installation without touching real users, packages or provider accounts."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from kaskad.exit_providers import browser_setup as setup


class BrowserSetupTest(unittest.TestCase):
    def setUp(self):
        log = mock.patch.object(setup.util, "log_tr")
        self.log = log.start()
        self.addCleanup(log.stop)

    def test_fresh_host_and_update_with_only_browser_installed(self):
        for installed in (False, True):
            with self.subTest(installed=installed), \
                    mock.patch.object(setup.pwd, "getpwnam", side_effect=KeyError), \
                    mock.patch.object(setup.os.path, "lexists", return_value=False), \
                    mock.patch.object(setup.shutil, "disk_usage", return_value=mock.Mock(free=2**31)), \
                    mock.patch.object(setup.aptlock, "installing"), \
                    mock.patch.object(setup.b, "_binary", side_effect=[True, True] if installed else [False, False, True]), \
                    mock.patch.object(setup.b, "_command", return_value=[]), \
                    mock.patch.object(setup, "_install_package") as install, \
                    mock.patch.object(setup.subprocess, "run") as run, mock.patch.object(setup.os, "chmod") as chmod:
                self.assertEqual(setup._provision(), "prepared")
                self.assertEqual(install.call_count, int(not installed))
                cmd = run.call_args[0][0]
                self.assertEqual((cmd[0], cmd[-1]), ("/usr/sbin/useradd", "kaskad-browser"))
                self.assertIn("/usr/sbin/nologin", cmd)
                chmod.assert_called_once_with(setup.b._HOME, 0o700, follow_symlinks=False)

    def test_bad_or_orphaned_profile_stops_before_package_changes(self):
        for exists in (True, False):
            with mock.patch.object(setup.pwd, "getpwnam", side_effect=None if exists else KeyError), \
                    mock.patch.object(setup.b, "_command", side_effect=setup.b._Stop("unavailable")), \
                    mock.patch.object(setup.b, "_binary", return_value=None), \
                    mock.patch.object(setup.os.path, "lexists", return_value=True), \
                    mock.patch.object(setup, "_install_package") as install, \
                    mock.patch.object(setup.subprocess, "run") as run:
                self.assertEqual(setup._provision(), "browser_profile")
                install.assert_not_called()
                run.assert_not_called()

    def test_one_install_across_tabs_and_no_reinstall_when_ready(self):
        with mock.patch.object(setup.sys, "platform", "linux"), mock.patch.object(setup.os, "geteuid", return_value=0), \
                mock.patch.dict(os.environ, KASKAD_ROOT=""), mock.patch.object(setup, "_running", False), \
                mock.patch.object(setup, "prerequisite", return_value="browser_missing") as check, \
                mock.patch.object(setup.threading, "Thread") as worker:
            self.assertEqual(setup.request(start=True), "preparing")
            self.assertEqual(setup.request(start=True), "preparing")
            self.assertEqual(setup.request(), "preparing")
            setup._running = False
            check.return_value = ""
            self.assertEqual(setup.request(start=True), "prepared")
            worker.return_value.start.assert_called_once_with()

    def test_ubuntu_and_debian_install_outside_panel_memory_limit(self):
        for distro in ("debian", "ubuntu"):
            with tempfile.TemporaryDirectory() as folder, mock.patch.object(Path, "read_text", return_value="ID=" + distro), \
                    mock.patch.object(setup.platform, "machine", return_value="x86_64"), \
                    mock.patch.dict(os.environ, INVOCATION_ID="example"), mock.patch.object(os, "access", return_value=True), \
                    mock.patch.object(setup.aptlock, "wait") as wait, \
                    mock.patch.object(setup.urllib.request, "urlopen", return_value=io.BytesIO(b"public-key")), \
                    mock.patch.object(setup.tempfile, "TemporaryDirectory") as directory, \
                    mock.patch.object(setup.subprocess, "run") as run:
                directory.return_value.__enter__.return_value = folder
                Path(folder, "google-chrome-stable_example.deb").touch()
                setup._install_package()
                cmds = [call[0][0] for call in run.call_args_list]
                self.assertEqual(wait.call_count, len(cmds))
                for cmd in cmds:
                    self.assertEqual(cmd[0], "/usr/bin/systemd-run")
                    self.assertIn("--scope", cmd)
                    self.assertIn("/usr/bin/apt-get", cmd)
                self.assertIn("--no-remove", cmds[-1])
                self.assertIn("fonts-liberation", cmds[-1])
                if distro == "ubuntu":
                    self.assertIn(setup._SIGNER, Path(folder, "chrome.list").read_bytes().decode())
                    self.assertIn("download", cmds[-2])
                    self.assertEqual(run.call_args_list[-2][1]["cwd"], folder)
                    self.assertIn(str(Path(folder, "google-chrome-stable_example.deb")), cmds[-1])
                else:
                    self.assertIn("chromium", cmds[-1])

    def test_busy_apt_does_not_leave_worker_stuck(self):
        with mock.patch.object(setup, "_provision", side_effect=setup.KaskadError("busy")), \
                mock.patch.object(setup, "_running", True), mock.patch.object(setup, "_result", ""):
            setup._work()
            self.assertEqual(setup._result, "setup_busy")
            self.assertFalse(setup._running)

    def test_failed_apt_is_logged_without_command_or_output_and_can_retry(self):
        err = subprocess.CalledProcessError(100, ["apt-get", "private-source"], stderr="private-detail")
        with mock.patch.object(setup, "_provision", side_effect=[err, "prepared"]), \
                mock.patch.object(setup, "_running", True), mock.patch.object(setup, "_result", ""):
            setup._work()
            self.assertEqual(setup._result, "setup_failed")
            self.assertFalse(setup._running)
            self.assertNotIn("private-", str(self.log.call_args_list))
            self.assertIn("100", str(self.log.call_args_list))
            setup._work()
            self.assertEqual(setup._result, "prepared")
