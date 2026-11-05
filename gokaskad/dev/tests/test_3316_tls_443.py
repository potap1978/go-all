"""3.3.7.16 (T-3315 R.2): VLESS Reality -> TLS with the own domain refused on a node with its site — «TLS не включился:
xray шлюза не принял настройки», in the journal of xray ``listen tcp 0.0.0.0:443: bind: address already in use`` a
moment after «SITE: nginx за xray». ``systemctl reload nginx`` only sends SIGHUP: the old workers of nginx keep 443 a
moment longer, and ``site.front.before_xray`` started xray at once. Now xray starts only once nobody else listens on
TCP/443 (``front.wait_443_free``: by the fact of ``ss``, not a pause); still held after WAIT_443_S — a refusal that
names the holder, undone as before (Reality as it was, nginx back on 443).

The double of nginx (``SlowNginx``) lets 443 go ``delay`` s of the test clock after the reload that took it away; xray
started while nginx holds 443 dies at once. Every way in: CLI, the wizard, the panel, the automatic switch."""

from unittest import mock

from kaskad import state, util
from kaskad.errors import KaskadError
from kaskad.gw import ops as gops
from kaskad.gw import xray
from kaskad.site import front, nginx
from tests.test_gw_vless_front import FrontCase

NGINX_PIDS = (812, 813)


class SlowNginx(object):
    """nginx under systemd as on the node. ``serving443`` — the vhost nginx runs (read at its start / reload) listens on
    TCP/443; a reload that takes 443 away returns at once and the old workers hold 443 till ``release_at`` of the test
    clock (``delay`` None — never). xray of the gateway (re)started while 443 is held dies at once: the unit inactive,
    ``bind_failed`` counts it."""

    def __init__(self, case, delay):
        self.case = case
        self.w = case.w
        self.delay = delay
        self.now = 0.0
        self.release_at = None
        self.bind_failed = 0
        self.serving443 = self._file443() and self._active()
        r = self.w.runner
        r._handlers.insert(0, (["systemctl"], self.systemctl))
        r._handlers.insert(0, (["ss"], self.ss))
        for p in (mock.patch.object(front, "_clock", lambda: self.now),
                  mock.patch.object(front, "_sleep", self.sleep)):
            p.start()
            case.addCleanup(p.stop)

    def sleep(self, s):
        self.now += s

    @staticmethod
    def _file443():
        return "listen 443" in (util.read_text(nginx.vhost_path()) or "")

    def _active(self):
        return bool((self.w.sysd.units.get("nginx") or {}).get("active"))

    def holds(self):
        if self.serving443:
            return True
        return self.release_at is not None and self.now < self.release_at

    def ss(self, argv, inp):
        rc, out, err = self.w.ss_with_xray(argv, inp)
        if self.holds():
            users = ",".join('("nginx",pid=%d,fd=6)' % p for p in NGINX_PIDS)
            rows = ("tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*    users:(%s)\n"
                    "tcp   LISTEN 0      511       [::]:443       [::]:*    users:(%s)\n" % (users, users))
            out += self.w._ss_kind(argv, rows)
        return rc, out, err

    def systemctl(self, argv, inp):
        args = list(argv[1:])
        verb = args[0] if args else ""
        names = [a for a in args[1:] if not a.startswith("-")]
        was = self._active()
        rc, out, err = self.w.sysd(argv, inp)
        if "nginx" in names and rc == 0:
            if verb in ("stop", "kill") or (verb == "disable" and "--now" in args):
                self.serving443, self.release_at = False, None           # a stop waits for the processes to exit
            elif verb in ("reload", "restart") or (not was and self._active()):
                now443 = self._file443()
                if self.serving443 and not now443 and verb == "reload":
                    self.release_at = float("inf") if self.delay is None else self.now + self.delay
                self.serving443 = now443
        if xray.UNIT in names and rc == 0 and verb in ("start", "restart", "try-restart") and self.holds() \
                and self._xray443():
            self.w.sysd.units[xray.UNIT]["active"] = False               # «bind: address already in use»
            self.bind_failed += 1
        return rc, out, err

    @staticmethod
    def _xray443():
        import json
        try:
            with open(xray.config_path(), encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            return False
        return any(ib.get("port") == front.TLS_PORT and ib.get("listen") not in ("127.0.0.1", "::1")
                   for ib in cfg.get("inbounds") or [])


class TlsWaitsForNginxTest(FrontCase):
    def slow(self, delay):
        self.site_next_to_reality()                     # nginx in front on 443, VLESS Reality next to it on 8443
        self.assertIn("listen 443 ssl", self.vhost())
        return SlowNginx(self, delay)

    def assert_tls(self, slow, got=None):
        rec = self.rec()
        self.assertEqual((rec["security"], rec["port"]), ("tls", 443), got)
        self.assertTrue(front.xray_fronts(self.w.runner))
        self.assertIn("listen unix:", self.vhost())
        self.assertEqual(slow.bind_failed, 0)
        self.assertGreaterEqual(slow.now, 1.5)          # waited by the fact: as long as nginx held 443, not a pause
        self.assertLess(slow.now, 1.5 + 2 * front.WAIT_443_STEP_S)
        self.assertNotIn("mode_pending", rec)

    def test_cli_waits_until_nginx_lets_443_go(self):
        """The stand: ``kaskadctl gw vless mode tls --yes`` on a node with its site — TLS on 443."""
        slow = self.slow(1.5)
        rc, doc, err = self.run_json("gw", "vless", "mode", "tls", "--yes")
        self.assertEqual(rc, 0, (doc, err))
        self.assert_tls(slow, doc)
        u, q, _ = self.link(self.dev["id"])
        self.assertEqual((u.port, q["security"]), (443, "tls"))

    def test_without_the_wait_the_stand_failure_comes_back(self):
        """The double reproduces the stand: xray started at once after the reload — «TLS не включился», Reality."""
        slow = self.slow(1.5)
        before = self.link(self.dev["id"])
        with mock.patch.object(front, "wait_443_free", lambda runner, limit=None: 0.0):
            rc, doc, err = self.run_json("gw", "vless", "mode", "tls", "--yes")
        self.assertNotEqual(rc, 0)
        self.assertIn("TLS не включился", (doc or {}).get("error") or err)
        self.assertGreaterEqual(slow.bind_failed, 1)
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("reality", 8443))
        self.assertEqual(self.link(self.dev["id"]), before)

    def test_the_wizard_waits_too(self):
        """The card «Сайт и панель на домене» of the wizard: the step ``vless-mode`` {mode: tls}."""
        from kaskad.setup import model as smodel, steps
        smodel.update(lambda d: d.update(password_set=True))
        slow = self.slow(1.5)
        got = steps.run("vless-mode", {"mode": "tls", "yes": True}, self.w.runner)
        self.assertEqual(got["state"], "ok", got)
        self.assert_tls(slow, got)

    def test_the_panel_waits_too(self):
        """POST /api/gw/vless/mode is ``gw.ops.vless_mode`` with ``via`` «panel»."""
        slow = self.slow(1.5)
        got = gops.vless_mode(self.w.runner, "tls", via="panel", who="admin", yes=True)
        self.assertTrue(got["ok"], got)
        self.assert_tls(slow, got)

    def test_the_site_switched_on_again_waits_too(self):
        """``site mode site`` on a node with its site (the bot, the panel's switch of the site, SSH): the same way."""
        from kaskad.site import ops as site_ops
        slow = self.slow(1.5)
        got = site_ops.mode(self.w.runner, "site", yes=True)
        self.assertEqual((got.get("vless") or {}).get("security"), "tls", got)
        self.assert_tls(slow, got)

    def test_the_automatic_switch_waits_too(self):
        """``gw vless sync`` / the watchdog: a record that wants TLS goes there by itself (``vless_to_tls`` «auto») when
        nobody has to be given links again (§3.3) — the device goes first."""
        slow = self.slow(1.5)
        self.ok("gw", "device", "del", self.dev["id"])
        got = front.sync(self.w.runner)
        self.assertTrue(got["ok"], got)
        self.assert_tls(slow, got)

    def test_443_never_freed_refuses_in_words_and_undoes(self):
        """Something keeps 443 (nginx stuck, another listener): after WAIT_443_S a refusal naming it; xray never
        started on 443, VLESS on Reality as it was, nginx back on 443, no transition left behind."""
        slow = self.slow(None)
        before = self.link(self.dev["id"])
        rc, doc, err = self.run_json("gw", "vless", "mode", "tls", "--yes")
        self.assertNotEqual(rc, 0)
        text = (doc or {}).get("error") or err
        self.assertIn("TLS не включился", text)
        self.assertIn("TCP/443 не освободился за 10 с", text)
        self.assertIn("nginx (pid 812, 813). Повторите через минуту. Работает прежний конфиг.", text)   # П-2
        self.assertEqual(slow.bind_failed, 0)
        self.assertGreaterEqual(slow.now, front.WAIT_443_S)
        rec = self.rec()
        self.assertEqual((rec["security"], rec["port"]), ("reality", 8443))
        self.assertNotIn("mode_pending", rec)
        self.assertEqual(self.link(self.dev["id"]), before)
        self.assertIn("listen 443 ssl", self.vhost())
        self.assertNotIn("listen unix:", self.vhost())
        self.assertFalse(front.xray_fronts(self.w.runner))

    def tls_then_nginx_in_front(self, slow):
        """TLS on 443 (the CLI), then xray of the gateway stopped and nginx back in front on 443 — the record still on
        TLS, the config of xray on the disk the same."""
        rc, doc, err = self.run_json("gw", "vless", "mode", "tls", "--yes")
        self.assertEqual(rc, 0, (doc, err))
        self.w.sysd.units[xray.UNIT]["active"] = False
        self.assertTrue(front._rewrite(self.w.runner, False))
        self.assertIn("listen 443 ssl", self.vhost())
        self.assertTrue(slow.holds())
        self.assertEqual((self.rec()["security"], self.rec()["port"]), ("tls", 443))

    def test_the_vhost_written_behind_waits_where_443_is_let_go(self):
        """REV-3316-tls П-1: ``site mode site`` with the record on TLS (``_site_on`` with ``behind``) writes the vhost
        behind at once, and xray started right after it found nginx behind — ``before_xray`` did not wait. The wait
        is in ``site.ops._write_site`` now, where nginx lets 443 go (no one command reaches ``_site_on`` with nginx on
        443 — the reviewer did not find one either: the write itself is tested, then ``gw apply`` at once)."""
        from kaskad.panel import conf
        from kaskad.site import model as site_model
        from kaskad.site import ops as site_ops
        slow = self.slow(1.5)
        self.tls_then_nginx_in_front(slow)
        at = slow.now
        site_ops._write_site(self.w.runner, site_model.peek(state.load())["domain"], conf.load()["proxy"]["path"],
                             behind=True)
        self.assertIn("listen unix:", self.vhost())
        self.assertGreaterEqual(slow.now - at, 1.5)    # waited by the fact, in the write
        self.assertLess(slow.now - at, 1.5 + 2 * front.WAIT_443_STEP_S)
        res = gops.apply_all(self.w.runner)
        self.assertNotIn("xray_error", res)
        self.assertEqual(slow.bind_failed, 0)
        self.assertTrue(front.xray_fronts(self.w.runner))

    def test_the_vhost_written_behind_goes_back_on_443_if_it_is_never_freed(self):
        """443 never freed after the write behind: the vhost back on 443 (nginx serves the site as before, no node left
        with nobody on 443) and the refusal of the wait for the caller (``_site_on`` undoes as for nginx refusing)."""
        from kaskad.panel import conf
        from kaskad.site import model as site_model
        from kaskad.site import ops as site_ops
        slow = self.slow(1.5)
        self.tls_then_nginx_in_front(slow)
        slow.delay = None                               # the next reload off 443 never lets it go
        with self.assertRaises(KaskadError) as cm:
            site_ops._write_site(self.w.runner, site_model.peek(state.load())["domain"],
                                 conf.load()["proxy"]["path"], behind=True)
        self.assertIn("TCP/443 не освободился за 10 с", str(cm.exception))
        self.assertIn("listen 443 ssl", self.vhost())
        self.assertNotIn("listen unix:", self.vhost())
        self.assertTrue(slow.holds())

    def test_a_vhost_already_behind_is_not_waited_for(self):
        """The vhost written behind again (a new panel path while xray fronts): it was not on 443 — no look at ss."""
        from kaskad.panel import conf
        from kaskad.site import model as site_model
        from kaskad.site import ops as site_ops
        self.slow(1.5)
        rc, doc, err = self.run_json("gw", "vless", "mode", "tls", "--yes")
        self.assertEqual(rc, 0, (doc, err))
        with mock.patch.object(front, "wait_443_free", lambda runner, limit=None: self.fail("waited")):
            site_ops._write_site(self.w.runner, site_model.peek(state.load())["domain"],
                                 conf.load()["proxy"]["path"], behind=True)
        self.assertIn("listen unix:", self.vhost())

    def test_the_same_config_refused_in_the_same_words(self):
        """REV-3316-tls П-2: xray (re)started with the config already on the disk (``_apply_locked``, the second call
        of ``before_xray``) and 443 never freed — «сайт не ушёл за xray …» as for a new config, not the bare words of
        the wait."""
        slow = self.slow(1.5)
        self.tls_then_nginx_in_front(slow)
        slow.delay = None                               # the next reload off 443 never lets it go
        res = gops.apply_all(self.w.runner)
        why = res.get("xray_error") or ""
        self.assertTrue(why.startswith("сайт не ушёл за xray (VLESS + TLS на 443): TCP/443 не освободился за 10 с"),
                        res)
        self.assertIn("Повторите через минуту.", why)
        self.assertEqual(slow.bind_failed, 0)
        self.assertIn("listen 443 ssl", self.vhost())  # ``after_xray``: nginx back on 443


class TlsPrefixSpellsANeighbourTest(TlsWaitsForNginxTest):
    """REV-3316-v2 З-2 — the rare failure of this module: the random panel prefix («app-» + base64url) held «x-ui» in
    some case, our own vhost was taken for nginx of 3x-ui and TLS refused «на 443 настроен nginx соседа (3x-ui)». Every
    way in of ``TlsWaitsForNginxTest`` again, with a prefix that spells it."""

    WORD = "X-Ui"

    def setUp(self):
        from kaskad.panel import conf
        real = conf.new_proxy_path

        def spelled():
            p = real()
            return p[:44] + self.WORD + p[44 + len(self.WORD):]
        p = mock.patch.object(conf, "new_proxy_path", spelled)
        p.start()
        self.addCleanup(p.stop)
        super().setUp()

    def slow(self, delay):
        slow = TlsWaitsForNginxTest.slow(self, delay)
        self.assertIn(self.WORD, self.vhost())          # the prefix in our vhost does spell the name
        return slow


class Wait443WordsTest(FrontCase):
    """REV-3316-tls П-2, П-3, П-4: the words of the wait and the looks that fail."""

    def setUp(self):
        super().setUp()
        self.w.sysd.units[xray.UNIT] = dict(self.w.sysd.units.get(xray.UNIT) or {}, active=False)

    def fake_clock(self):
        now = [0.0]

        def sleep(s):
            now[0] += s
        for p in (mock.patch.object(front, "_clock", lambda: now[0]), mock.patch.object(front, "_sleep", sleep)):
            p.start()
            self.addCleanup(p.stop)
        return now

    def journal(self):
        return util.read_text(self.root + "/var/log/kaskad.log") or ""

    def test_twenty_pids_three_in_the_text_all_in_the_journal(self):
        self.fake_clock()
        users = ",".join('("nginx",pid=%d,fd=6)' % p for p in range(800, 820))
        self.w.ss = "tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*    users:(%s)\n" % users
        with self.assertRaises(KaskadError) as cm:
            front.wait_443_free(self.w.runner, limit=1)
        text = str(cm.exception)
        self.assertIn("его держит nginx (pid 800, 801, 802, …). Повторите через минуту.", text)
        self.assertNotIn("803", text)
        self.assertIn("pid %s)" % ", ".join(str(p) for p in range(800, 820)), self.journal())

    def test_the_journal_names_the_holder_not_nginx(self):
        """П-3: «nginx отпустил TCP/443» was written whoever held it."""
        self.fake_clock()
        self.w.ss = 'tcp   LISTEN 0      128    0.0.0.0:443    0.0.0.0:*    users:(("foo",pid=1,fd=3))\n'
        looks = []
        real = front._holders

        def holders(runner):
            looks.append(1)
            if len(looks) > 2:
                self.w.ss = ""
            return real(runner)
        with mock.patch.object(front, "_holders", holders):
            front.wait_443_free(self.w.runner)
        line = [l for l in self.journal().splitlines() if "TCP/443" in l][-1]
        self.assertIn("TCP/443 освободился через", line)
        self.assertIn("foo (pid 1)", line)
        self.assertNotIn("nginx", line)

    def test_ss_failing_mid_wait_is_no_free_port(self):
        """П-4: ``ss`` failed after a holder was seen — not «free»: the wait goes on till the port is free, and a port
        never seen free again is a refusal naming the last holder."""
        now = self.fake_clock()
        held = [(("nginx",), (812,))]
        seq = iter([held, None, None, held, None, []])
        with mock.patch.object(front, "_holders", lambda runner: next(seq)):
            waited = front.wait_443_free(self.w.runner)
        self.assertAlmostEqual(waited, 5 * front.WAIT_443_STEP_S)
        now[0] = 0.0
        seq = iter([held] + [None] * 1000)
        with mock.patch.object(front, "_holders", lambda runner: next(seq)):
            with self.assertRaises(KaskadError) as cm:
                front.wait_443_free(self.w.runner, limit=1)
        self.assertIn("nginx (pid 812)", str(cm.exception))


def holders_443(runner):
    """What ``wait_443_free`` sees: ``_holders`` in words ("nginx (pid 812)"); "" — the port is free; None — not known.
    (REV-3316-b1 П-3: the wrapper of front only the tests called is gone; the tests go through the very ``_holders``
    and ``_whos`` of the wait.)"""
    rows = front._holders(runner)
    return None if rows is None else front._whos(rows)


class Holders443Test(FrontCase):
    def no_xray(self):
        self.w.sysd.units[xray.UNIT] = dict(self.w.sysd.units.get(xray.UNIT) or {}, active=False)

    def test_xray_of_the_gateway_itself_is_no_holder(self):
        """xray of the gateway on 443 (its MainPID) does not make the wait: it restarts itself."""
        self.w.sysd.units[xray.UNIT] = dict(self.w.sysd.units.get(xray.UNIT) or {}, active=True, pid=4242)
        self.w.ss = ('tcp   LISTEN 0      4096   0.0.0.0:443    0.0.0.0:*    users:(("xray",pid=4242,fd=7))\n'
                     'tcp   LISTEN 0      4096   127.0.0.1:443  0.0.0.0:*    users:(("xray",pid=999,fd=7))\n')
        self.assertEqual(holders_443(self.w.runner), "xray (pid 999)")     # another xray is a holder
        self.w.ss = 'tcp   LISTEN 0      4096   0.0.0.0:443    0.0.0.0:*    users:(("xray",pid=4242,fd=7))\n'
        slept = []
        with mock.patch.object(front, "_sleep", slept.append):
            self.assertEqual(holders_443(self.w.runner), "")
            front.wait_443_free(self.w.runner)
        self.assertEqual(slept, [])

    def test_no_ss_no_wait(self):
        self.w.runner.binaries.discard("ss")
        slept = []
        with mock.patch.object(front, "_sleep", slept.append):
            self.assertIsNone(holders_443(self.w.runner))
            front.wait_443_free(self.w.runner)
        self.assertEqual(slept, [])

    def test_only_ipv6_is_a_holder_too(self):
        self.no_xray()
        self.w.ss = 'tcp   LISTEN 0      511       [::]:443       [::]:*    users:(("nginx",pid=812,fd=6))\n'
        self.assertEqual(holders_443(self.w.runner), "nginx (pid 812)")

    def test_ss_failed_is_not_known(self):
        self.no_xray()
        self.w.ss = 'tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*    users:(("nginx",pid=812,fd=6))\n'
        self.w.runner._handlers.insert(0, (["ss"], lambda argv, inp: (1, "", "Cannot open netlink socket")))
        self.assertIsNone(holders_443(self.w.runner))

    def test_a_listener_without_its_program(self):
        self.no_xray()
        self.w.ss = "tcp   LISTEN 0      511    0.0.0.0:443    0.0.0.0:*\n"
        self.assertEqual(holders_443(self.w.runner), "неизвестная программа")

    def test_nginx_not_ours_is_not_touched_and_not_waited_for(self):
        """No vhost of ours (domain mode: nginx of the node runs, or no nginx at all — ``nginx.ours()`` is the mark of
        our vhost, so both are this one case): ``before_xray`` rewrites nothing and asks nobody about 443."""
        cfg = {"inbounds": [{"protocol": "vless", "port": 443, "streamSettings": {"security": "tls"}}]}
        self.assertFalse(nginx.ours())
        n = len(self.w.runner.calls)
        with mock.patch.object(front, "_sleep", lambda s: self.fail("waited")):
            self.assertFalse(front.before_xray(self.w.runner, cfg))
        self.assertEqual(self.w.runner.calls[n:], [])             # no ss, no reload: nothing asked or done
