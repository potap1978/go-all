"""REV-3377-stand-fix 1: a GET of the panel that runs commands on the node is marked ``runs`` and refused to a
foreign page as a change is (over the SSH tunnel an admin needs no cookie — any open page could make the node run
them). Every admin GET is asked here on the fake node with every program «installed»: the ones that ran a command
are exactly the marked ones; the marked ones answer 403 to a foreign page, the other reads — as before."""

import unittest

from kaskad.bench import sched_unit
from kaskad.panel import routes
from tests.panel.panelcase import PanelCase

# a path for each admin GET with parameters (a new one — add its path here)
SAMPLES = {
    r"/api/gw/ugroups/(?P<gid>ug-[a-z0-9-]{1,24})/limits": "/api/gw/ugroups/ug-000001/limits",
    r"/api/gw/templates/(?P<tid>t-[a-z0-9-]{1,24})/limits": "/api/gw/templates/t-000001/limits",
    r"/api/gw/devices/(?P<did>d-[0-9a-f]{6,12})/limits": "/api/gw/devices/d-00000001/limits",
    r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/page": "/api/gw/users/u-00000001/page",
    r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/sub": "/api/gw/users/u-00000001/sub",
    r"/api/gw/exits/(?P<id>e-[0-9a-f]{10})(?P<dup>-[0-9]{1,4})?/history": "/api/gw/exits/e-0123456789/history",
    r"/api/gw/exits/(?P<id>e-[0-9a-f]{10})(?P<dup>-[0-9]{1,4})?/transitions": "/api/gw/exits/e-0123456789/transitions",
    r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/log": "/api/gw/inbounds/vless/log",
    # круг 1 №14: порт окна «Установить …?» — ss и iptables (что держит порт)
    r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/port": "/api/gw/inbounds/wg/port?port=40000",
    # 3.3.7.15 F3: окно «Настройки протокола» — ss, когда рекомендованный порт протокола не его нынешний
    r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/settings": "/api/gw/inbounds/wg/settings",
    # 3.3.7.18 Г: «Своя сеть» окна «Настройки протокола» — ip route / ip addr (что держит сети сервера)
    r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/net": "/api/gw/inbounds/wg/net?net=10.77.42.0/24",
    r"/api/host/day/(?P<day>[^/]{1,32})": "/api/host/day/2026-10-24",
    r"/api/host/bench/(?P<rid>[^/]{1,64})": "/api/host/bench/0123456789",
    r"/api/gw/vless/ask": "/api/gw/vless/ask?do=tls",
    # 3.3.7.9 (SPEC-activity §5.2): reads of metrics.db only — never a command
    r"/api/gw/devices/(?P<id>d-[0-9a-f]{8})/activity": "/api/gw/devices/d-00000001/activity?range=7d",
    r"/api/gw/users/(?P<id>u-[0-9a-f]{8})/activity": "/api/gw/users/u-00000001/activity?range=30d",
    # 3.3.7.16 Ф1: группа пользователей — только state.json
    r"/api/gw/ugroups/(?P<gid>ug-[0-9a-f]{6})": "/api/gw/ugroups/ug-000001",
    r"/api/gw/ugroups/(?P<gid>ug-[0-9a-f]{6})/paths": "/api/gw/ugroups/ug-000001/paths",
    r"/api/gw/cfg/(?P<level>user|device|ugroup)/(?P<ref>u-[0-9a-f]{8}|d-[0-9a-f]{8}|ug-[0-9a-f]{6})":
        "/api/gw/cfg/user/u-00000001",
    # 3.3.7.16 Ф10 (А4): шаблон — state.json и записи в коде; «Как увидит приложение» — как выдача подписки (/sub)
    r"/api/gw/templates/(?P<tid>t-[0-9a-f]{6}|b-[a-z0-9-]{1,32})": "/api/gw/templates/b-exits",
    r"/api/gw/users/(?P<id>u-[0-9a-f]{8})/sub/plan": "/api/gw/users/u-00000001/sub/plan",
    # Wave 1 R1 (Ф9б / q15): per-device standalone subscription status & preview — files only, no commands
    r"/api/gw/devices/(?P<did>d-[0-9a-f]{8})/sub": "/api/gw/devices/d-00000001/sub",
    r"/api/gw/devices/(?P<id>d-[0-9a-f]{8})/sub/plan": "/api/gw/devices/d-00000001/sub/plan",
    # NODE-U1: «Добавить выход» — caps ноды выхода (ssh к ноде; здесь ноды нет — 404 без команд)
    r"/api/gw/nodes/(?P<id>n-[0-9a-f]{8})/caps": "/api/gw/nodes/n-00000001/caps",
    # Wave 1 R2 (S3 / q33): panel video clip & poster streaming from media.py cache — no commands
    r"/api/gw/media/(?P<key>[a-z0-9]{1,16}-[a-z]{2}-[a-z0-9]{1,8})": "/api/gw/media/q6-ru-hevc",
    # Wave 2 (2A & 2C): custom rule lists and per-user limits/traffic stats — JSON/SQLite files only, no commands
    r"/api/rules/lists/(?P<id>cl-[0-9a-f]{8})": "/api/rules/lists/cl-00000001",
    r"/api/rules/custom-lists/(?P<id>cl-[0-9a-f]{8})": "/api/rules/custom-lists/cl-00000001",
    r"/api/gw/limits/(?P<uid>u-[0-9a-f]{8})": "/api/gw/limits/u-00000001",
    r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/limits": "/api/gw/users/u-00000001/limits",
    r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/stats\.csv": "/api/gw/users/u-00000001/stats.csv",
    r"/api/gw/users/(?P<uid>u-[0-9a-f]{8})/stats": "/api/gw/users/u-00000001/stats",
}
# marked, but run commands only on a node with the protocol (the fake node here has no VLESS): T-3378 Н-2;
# «Настройки протокола» (F3) — у установленного протокола (здесь его нет)
WITH_PROTOCOL = {r"/api/gw/vless/ask", r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/settings",
                 r"/api/gw/tt"}     # 3.3.7.17 TT В4а: systemctl is-active — только когда TrustTunnel стоит
WITH_PROTOCOL |= {r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/net"}   # 3.3.7.18 Г: ip — только когда протокол стоит
WITH_PROTOCOL |= {r"/api/gw/nodes/(?P<id>n-[0-9a-f]{8})/caps"}       # NODE-U1: ssh — только когда нода есть
WITH_PROTOCOL |= {r"/api/gw/nodes"}     # REV-NODE-HDR: systemctl show — only for a node whose task went quiet (stalled)
WITH_PROTOCOL |= {r"/api/mcp", r"/api/site/categories", r"/api/site/templates",
                  r"/api/gw", r"/api/gw/inbounds", r"/api/gw/vless/masks",
                  r"/api/backup/ssh-migrate/status", r"/api/backup/ssh-migrate/logs", r"/api/migrate/dns-check"}
STREAMS = {"/api/events"}          # a stream (SSE): reads files of the node, no commands
# the GETs of the browser test (SPEC-browser-channel §4.2): without a lease of this session — 403 «lease», with the
# header of a foreign page or without it; they run nothing (the lease comes from POST start, refused to a foreign page)
LEASE_GETS = {r"/api/host/speed/ping", r"/api/host/speed/down"}


class _Every(set):
    """Every program is «installed» (FakeRunner.which): the paths behind ``which`` are asked too."""

    def __contains__(self, name):
        return True


def admin_gets():
    return [r for r in routes.ROUTES if r.method == "GET" and r.auth == "admin" and r.pattern not in STREAMS]


def path_of(r):
    if r.pattern in SAMPLES:
        return SAMPLES[r.pattern]
    return None if any(c in r.pattern for c in "([") else r.pattern.replace("\\.", ".")


class GetRunsTest(PanelCase):
    def setUp(self):
        super().setUp()
        sched_unit.RUNNER[0] = self.w.runner
        self.addCleanup(lambda: sched_unit.RUNNER.__setitem__(0, None))
        self.w.runner.binaries = _Every()

    def tearDown(self):
        self.w.runner.unmatched[:] = []           # every program «installed»: their commands are not mocked here
        super().tearDown()

    def test_a_get_that_runs_commands_is_marked(self):
        no_path = [r.pattern for r in admin_gets() if path_of(r) is None]
        self.assertEqual(no_path, [], "admin GET без пути в SAMPLES — добавьте путь")
        ran, marked = {}, set()
        for r in admin_gets():
            n = len(self.w.runner.calls)
            self.call("GET", path_of(r))
            argv = [a[:2] for a, _ in self.w.runner.calls[n:]]
            if argv:
                ran[r.pattern] = argv
            if r.runs:
                marked.add(r.pattern)
        self.assertEqual(set(ran) - marked, set(), "GET запускает команды без runs=True: %r" % (ran,))
        self.assertEqual(marked - set(ran) - WITH_PROTOCOL, set(), "runs=True, а команд нет — снять пометку")
        self.assertEqual(marked, {r"/api/site", r"/api/bot", r"/api/host/bench/price",
                                  r"/api/site/shared443",                    # 3.3.7.17 С3: nginx -V, systemctl, ss
                                  r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/log", r"/api/gw/vless/ask",
                                  r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/port",
                                  r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/settings",
                                  r"/api/gw/inbounds/(?P<kind>[a-z0-9]{2,8})/net",   # 3.3.7.18 Г: ip route / ip addr
                                  r"/api/gw/addresses",                      # 3.3.7.15 F10: ip, the echo (curl)
                                  r"/api/gw/net",                            # 3.3.7.15 F6: busy networks of the node
                                  r"/api/gw/tt",                             # 3.3.7.17 TT В4а: is-active сервера
                                  r"/api/gw/nodes/(?P<id>n-[0-9a-f]{8})/caps",    # NODE-U1: ssh к ноде (caps)
                                  r"/api/gw/nodes",                          # REV-NODE-HDR: systemctl show of a task gone quiet
                                  r"/api/mcp", r"/api/site/categories", r"/api/site/templates",
                                  r"/api/gw", r"/api/gw/inbounds", r"/api/gw/vless/masks",
                                  r"/api/backup/ssh-migrate/status", r"/api/backup/ssh-migrate/logs", r"/api/migrate/dns-check"})

    def test_a_foreign_page_gets_403_from_the_marked_ones_only(self):
        for r in admin_gets():
            n = len(self.w.runner.calls)
            resp = self.call("GET", path_of(r), headers={"Sec-Fetch-Site": "cross-site"})
            if r.runs:
                self.assertEqual(resp.status, 403, (r.pattern, resp))
                self.assertEqual(self.w.runner.calls[n:], [], r.pattern)      # refused before the handler
                self.assertEqual(self.call("GET", path_of(r), headers={"Sec-Fetch-Site": "same-site"}).status, 403)
                self.assertEqual(self.w.runner.calls[n:], [], r.pattern)
                self.assertEqual(self.call("GET", path_of(r), headers={"Origin": "https://evil.example"}).status, 403)
            elif r.pattern in LEASE_GETS:
                plain = self.call("GET", path_of(r))
                self.assertEqual((resp.status, resp.json().get("code")), (403, "lease"), r.pattern)
                self.assertEqual((plain.status, plain.json().get("code")), (403, "lease"), r.pattern)
            else:
                self.assertNotEqual(resp.status, 403, (r.pattern, resp))     # a read that runs nothing — as before

    def test_only_an_admin_get_is_marked(self):
        for method, auth in (("POST", "admin"), ("GET", "public"), ("GET", "page")):
            with self.assertRaises(ValueError):
                routes.route(method, r"/api/x-test", auth=auth, runs=True)


if __name__ == "__main__":
    unittest.main()
