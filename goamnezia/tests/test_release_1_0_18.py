# -*- coding: utf-8 -*-
"""Focused offline regression tests for goAmnezia pro 1.0.18 (systemd unit teardown order, B-GA-05 .. B-GA-09).

Every shell test runs the real code with GOAMNEZIA_DRY_RUN=0 against a mock `systemctl` placed first in PATH that
appends its argv to a log; all unit/site/backup paths point into a temporary directory, nothing touches the host.

  - B-GA-05: full wipe (install.sh `_wipe_everything`) disables backup/logbudget/logrotate timers before their
             services and runs `systemctl reset-failed 'goamnezia-*'` after the final daemon-reload.
  - B-GA-06: `website_wipe` and the certbot.timer de-duplication in `website_setup_auto_renew` disable
             goamnezia-cert-renew.timer first, stop the service, remove both files, daemon-reload, reset-failed.
  - B-GA-07: `set_backup_schedule off` — same pattern for goamnezia-backup.
  - B-GA-08: `ga_upd_units_restore` (update rollback) drops timers before services and resets failed units.
  - B-GA-09: the admin panel checks goamnezia-isolation in `_services_collect` and shows it on the overview.
  - Release: 1.0.18 everywhere (common.sh, gopack.json, changelog.json, README, upd_l1 ru/en).
"""

import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASH = os.environ.get("BASH5") or ("/opt/homebrew/bin/bash" if os.path.exists("/opt/homebrew/bin/bash") else "bash")
VERSION = "1.0.18"

MOCK_SYSTEMCTL = """#!/bin/sh
printf '%s\\n' "$*" >>"$SYSTEMCTL_LOG"
case "$1" in
    is-active) echo inactive; exit 3 ;;
    cat) exit 1 ;;
esac
exit 0
"""

PRELUDE = (
    'set -u\n'
    'export GOAMNEZIA_DRY_RUN=0\n'
    'source "$GA_ROOT/lib/common.sh"\n'
    'source "$GA_ROOT/lib/i18n.sh"\n'
    'load_language en >/dev/null 2>&1\n'
)


class _MockSystemctlCase(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="ga-1018-"))
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        mock = self.bin / "systemctl"
        mock.write_text(MOCK_SYSTEMCTL, encoding="utf-8")
        mock.chmod(0o755)
        self.log = self.tmp / "systemctl.log"
        self.sdir = self.tmp / "systemd"
        self.sdir.mkdir()
        self.gdir = self.tmp / "goamnezia"
        self.gdir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_bash(self, body, extra_env=None):
        env = {
            "PATH": "%s:%s" % (self.bin, os.environ.get("PATH", "/usr/bin:/bin")),
            "HOME": str(self.tmp),
            "LANG": "C.UTF-8",
            "GA_ROOT": str(ROOT),
            "SYSTEMCTL_LOG": str(self.log),
            "GOAMNEZIA_DIR": str(self.gdir),
            "GOAMNEZIA_SYSTEMD_DIR": str(self.sdir),
            "TMPDIR": str(self.tmp),
        }
        env.update(extra_env or {})
        proc = subprocess.run([BASH, "-c", PRELUDE + body], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, "rc=%s\nstdout=%s\nstderr=%s" % (proc.returncode, proc.stdout, proc.stderr))
        return self.calls()

    def calls(self):
        if not self.log.exists():
            return []
        return [ln for ln in self.log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def idx(self, calls, call):
        self.assertIn(call, calls, "missing systemctl call %r in %r" % (call, calls))
        return calls.index(call)

    def last_idx(self, calls, call):
        self.assertIn(call, calls, "missing systemctl call %r in %r" % (call, calls))
        return len(calls) - 1 - calls[::-1].index(call)

    def touch_units(self, *names):
        for n in names:
            (self.sdir / n).write_text("[Unit]\n", encoding="utf-8")

    def assert_order(self, calls, *seq):
        positions = [self.idx(calls, c) for c in seq]
        self.assertEqual(positions, sorted(positions), "wrong order, expected %r in %r" % (seq, calls))


class WipeEverythingUnitsTests(_MockSystemctlCase):
    """B-GA-05: the units tail of install.sh _wipe_everything, executed verbatim."""

    START = "type timers_remove >/dev/null 2>&1 && timers_remove >/dev/null 2>&1"
    END = "logb_remove_logrotate"

    def snippet(self):
        text = (ROOT / "install.sh").read_text(encoding="utf-8")
        fstart = text.index("\n_wipe_everything() {")
        fend = text.index("\n}\n", fstart)
        body = text[fstart:fend]
        s = body.index(self.START)
        e = body.index(self.END, s)
        snippet = body[s:e]
        # Drop the trailing comment block that precedes logb_remove_logrotate.
        lines = snippet.splitlines()
        while lines and (not lines[-1].strip() or lines[-1].lstrip().startswith("#") or self.END in lines[-1]):
            lines.pop()
        return "\n".join(lines) + "\n"

    def test_timers_before_services_and_reset_failed_last(self):
        names = ["goamnezia-%s.%s" % (n, k) for n in ("backup", "logbudget", "logrotate") for k in ("timer", "service")]
        self.touch_units(*names)
        body = (
            'timers_remove() { systemctl reset-failed "goamnezia-*"; }\n'
            'wipe_tail() {\n' + self.snippet() + '}\n'
            'wipe_tail\n'
        )
        calls = self.run_bash(body)
        for n in names:
            self.assertFalse((self.sdir / n).exists(), n)
        disables = [i for i, c in enumerate(calls) if c.startswith("disable --now goamnezia-")]
        timer_pos = [i for i in disables if calls[i].endswith(".timer")]
        svc_pos = [i for i in disables if calls[i].endswith(".service")]
        self.assertEqual(len(timer_pos), 3, calls)
        self.assertEqual(len(svc_pos), 3, calls)
        self.assertLess(max(timer_pos), min(svc_pos), "timers must be disabled before services: %r" % calls)
        reload_i = self.last_idx(calls, "daemon-reload")
        reset_i = self.last_idx(calls, "reset-failed goamnezia-*")
        self.assertGreater(reload_i, max(disables), calls)
        self.assertGreater(reset_i, reload_i, "reset-failed must follow the final daemon-reload: %r" % calls)


class WebsiteCertRenewTests(_MockSystemctlCase):
    """B-GA-06: goamnezia-cert-renew teardown in website_wipe and the certbot.timer de-duplication."""

    SEQ = (
        "disable --now goamnezia-cert-renew.timer",
        "stop goamnezia-cert-renew.service",
        "daemon-reload",
        "reset-failed goamnezia-cert-renew.service goamnezia-cert-renew.timer",
    )

    def site_env(self):
        return {
            "GOAMNEZIA_LE_DIR": str(self.tmp / "le"),
            "GOAMNEZIA_SITE_ROOT": str(self.tmp / "www" / "site"),
            "GOAMNEZIA_ACME_ROOT": str(self.tmp / "www" / "acme"),
            "GOAMNEZIA_NGINX_DIR": str(self.tmp / "nginx"),
        }

    def test_website_wipe_order(self):
        self.touch_units("goamnezia-cert-renew.timer", "goamnezia-cert-renew.service")
        (self.tmp / "www" / "site").mkdir(parents=True)
        (self.tmp / "www" / "acme").mkdir(parents=True)
        body = (
            'source "$GA_ROOT/lib/website.sh"\n'
            '_website_remove_vhost_locked() { :; }\n'
            '_subs_mode_off_locked() { :; }\n'
            '_pages_mode_off_locked() { :; }\n'
            'website_wipe\n'
        )
        calls = self.run_bash(body, self.site_env())
        self.assert_order(calls, *self.SEQ)
        self.assertFalse((self.sdir / "goamnezia-cert-renew.timer").exists())
        self.assertFalse((self.sdir / "goamnezia-cert-renew.service").exists())
        self.assertFalse((self.tmp / "www" / "site").exists())

    def test_certbot_timer_dedup_order(self):
        self.touch_units("goamnezia-cert-renew.timer", "goamnezia-cert-renew.service")
        body = (
            'source "$GA_ROOT/lib/website.sh"\n'
            'ga_site_unit_exists() { [ "$1" = certbot.timer ]; }\n'
            'website_setup_auto_renew\n'
        )
        calls = self.run_bash(body, self.site_env())
        self.assertIn("enable --now certbot.timer", calls)
        self.assert_order(calls, *self.SEQ)
        self.assertFalse((self.sdir / "goamnezia-cert-renew.timer").exists())
        self.assertFalse((self.sdir / "goamnezia-cert-renew.service").exists())


class BackupScheduleOffTests(_MockSystemctlCase):
    """B-GA-07: set_backup_schedule off."""

    def test_off_order(self):
        self.touch_units("goamnezia-backup.timer", "goamnezia-backup.service")
        body = (
            'source "$GA_ROOT/lib/backup.sh"\n'
            'out=$(set_backup_schedule off)\n'
            '[ "$out" = off ] || { echo "out=$out" >&2; exit 9; }\n'
        )
        calls = self.run_bash(body, {"BACKUP_DIR": str(self.tmp / "backups")})
        self.assert_order(
            calls,
            "disable --now goamnezia-backup.timer",
            "stop goamnezia-backup.service",
            "daemon-reload",
            "reset-failed goamnezia-backup.service goamnezia-backup.timer",
        )
        self.assertFalse((self.sdir / "goamnezia-backup.timer").exists())
        self.assertFalse((self.sdir / "goamnezia-backup.service").exists())


class UpdateUnitsRestoreTests(_MockSystemctlCase):
    """B-GA-08: ga_upd_units_restore during an update rollback."""

    def test_timers_before_services_and_reset_failed(self):
        prev = self.gdir / ".prev_code"
        (prev / "units").mkdir(parents=True)
        (prev / "units" / "goamnezia-admin.service").write_text("[Unit]\nold\n", encoding="utf-8")
        (prev / "units.list").write_text("goamnezia-admin.service\n", encoding="utf-8")
        self.touch_units("goamnezia-admin.service", "goamnezia-new.service", "goamnezia-new.timer",
                         "goamnezia-zzz.service")
        body = (
            'source "$GA_ROOT/lib/update.sh"\n'
            'n=$(ga_upd_units_restore)\n'
            '[ "$n" = 4 ] || { echo "n=$n" >&2; exit 9; }\n'
        )
        calls = self.run_bash(body)
        t = self.idx(calls, "disable --now goamnezia-new.timer")
        s1 = self.idx(calls, "disable --now goamnezia-new.service")
        s2 = self.idx(calls, "disable --now goamnezia-zzz.service")
        self.assertLess(t, min(s1, s2), "timers must be disabled before services: %r" % calls)
        reload_i = self.last_idx(calls, "daemon-reload")
        self.assertGreater(reload_i, max(t, s1, s2))
        self.assertGreater(self.last_idx(calls, "reset-failed goamnezia-*"), reload_i, calls)
        self.assertEqual((self.sdir / "goamnezia-admin.service").read_text(encoding="utf-8"), "[Unit]\nold\n")
        for n in ("goamnezia-new.service", "goamnezia-new.timer", "goamnezia-zzz.service"):
            self.assertFalse((self.sdir / n).exists(), n)

    def test_nothing_to_restore_touches_nothing(self):
        prev = self.gdir / ".prev_code"
        (prev / "units").mkdir(parents=True)
        (prev / "units.list").write_text("", encoding="utf-8")
        calls = self.run_bash('source "$GA_ROOT/lib/update.sh"\n'
                              'n=$(ga_upd_units_restore)\n[ "$n" = 0 ] || exit 9\n')
        self.assertEqual(calls, [])


class PanelIsolationServiceTests(unittest.TestCase):
    """B-GA-09: goamnezia-isolation in the panel's service health."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="ga-1018-admin-")
        for k in ("GOAMNEZIA_DIR", "GOAMNEZIA_ADMIN_DIR", "GOAMNEZIA_BOT_DIR"):
            d = os.path.join(cls.tmp, k.lower())
            os.makedirs(d)
            os.environ.setdefault(k, d)
        spec = importlib.util.spec_from_file_location("ga_admin_server_1018", ROOT / "admin-web" / "server.py")
        cls.server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.server)  # type: ignore[union-attr]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def collect(self, existing, states):
        srv = self.server
        orig = (srv.unit_exists, srv.service_state)
        srv.unit_exists = lambda u: u in existing
        srv.service_state = lambda u: states.get(u, "inactive")
        try:
            with srv._SERVICES_LOCK:
                srv._SERVICES_CACHE.update({"at": 0.0, "data": {}, "mode": None})
            return srv._services_collect("lite", 1.0)
        finally:
            srv.unit_exists, srv.service_state = orig

    def test_isolation_reported_when_unit_exists(self):
        data = self.collect({"goamnezia-isolation", "goamnezia-bot"}, {"goamnezia-isolation": "failed"})
        self.assertEqual(data.get("goamnezia-isolation"), "failed")
        data = self.collect({"goamnezia-isolation"}, {"goamnezia-isolation": "active"})
        self.assertEqual(data.get("goamnezia-isolation"), "active")

    def test_isolation_absent_without_unit(self):
        data = self.collect(set(), {})
        self.assertNotIn("goamnezia-isolation", data)

    def test_overview_shows_isolation_with_labels(self):
        js = (ROOT / "admin-web" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertRegex(js, r'\["ovSvcIsolation", "goamnezia-isolation", 1\]')
        self.assertIn('ovSvcIsolation: "Изоляция клиентов"', js)
        self.assertIn('ovSvcIsolation: "Client isolation"', js)


class ReleaseVersionTests(unittest.TestCase):
    """1.0.18 is stamped consistently and the changelog/upgrade notes describe it."""

    def test_version_everywhere(self):
        common = (ROOT / "lib" / "common.sh").read_text(encoding="utf-8")
        m = re.search(r'^GOAMNEZIA_VERSION="([^"]*)"', common, re.M)
        self.assertEqual(m.group(1) if m else None, VERSION)
        gopack = json.loads((ROOT / "gopack.json").read_text(encoding="utf-8"))
        self.assertEqual(gopack["version"], VERSION)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        m = re.search(r"Версия \*\*`([^`]*)`\*\*", readme)
        self.assertEqual(m.group(1) if m else None, VERSION)

    def test_changelog_entry(self):
        cl = json.loads((ROOT / "changelog.json").read_text(encoding="utf-8"))
        self.assertEqual(cl["latest_version"], VERSION)
        rel = cl["releases"][0]
        self.assertEqual(rel["version"], VERSION)
        self.assertEqual(rel["prev_version"], "1.0.17")
        self.assertEqual(set(rel), set(cl["releases"][1]))
        for key in ("title", "summary"):
            self.assertTrue(rel[key]["ru"] and rel[key]["en"])
        self.assertTrue(rel["highlights"]["fixed"])
        for item in sum(rel["highlights"].values(), []):
            self.assertEqual(set(item), {"en", "ru"})
        text = json.dumps(rel, ensure_ascii=False)
        self.assertIn("reset-failed", text)
        self.assertIn("goamnezia-isolation", text)

    def test_upgrade_note_lines(self):
        for lang in ("ru", "en"):
            menu = (ROOT / "lib" / "lang" / ("%s.d" % lang) / "menu.sh").read_text(encoding="utf-8")
            m = re.search(r'^I18N\[upd_l1\]="([^"]*)"', menu, re.M)
            self.assertIsNotNone(m, lang)
            self.assertIn("goAmnezia pro %s —" % VERSION, m.group(1))
            self.assertIsNone(re.search(r"goAmnezia Pro\b", m.group(1)))
            self.assertIn("1.0.17:", menu)

    def test_gopack_sha256_is_fresh(self):
        proc = subprocess.run(["python3", str(ROOT / "tools" / "gopack.py"), "--check"], cwd=str(ROOT),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
