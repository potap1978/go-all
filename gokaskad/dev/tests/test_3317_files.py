"""3.3.7.17 Ш2 — файлы и QR на адресе выдачи (k3/handoff/SPEC-R4-mip-2026-11-02.md §4.6, §5.5, §6.3, §7 «Ш2»;
договор k3/handoff/briefs/CONTRACT-3317-give.md §5, §7, §8).

Что проверяется:
* ``ops.issue`` на адресе выдачи (``give.endpoint``): микс, пользователь на B — WG/AWG ``Endpoint = B:порт``, OpenVPN
  ``remote B``, L2TP, SOCKS5 — B, IKEv2 — A (сертификат на адресе для клиентов); ответ ``addr``; копия состояния не
  пишется и переданный ``st`` не меняется; явный ``host=`` — только адрес выдачи и только без ``mark``;
* ``issued.json``: пишет выдача с ``mark`` и бот (``mark=False`` + ``mark_given``), забор подписки — нет; 0600;
  удалённые устройства и виды без доступа уходят при записи;
* пометки ``host`` считаются при чтении (REV С-2): B «не принимать» при файле на B — жёсткая, обратно — нет без новой
  выдачи; резерв — мягкая; one → mix → one — пусто; ``reissue.seen`` жёсткую не снимает; выдача снимает; хранимая
  ``port`` + ``host`` → ``what = ["port", "host"]``, ``hard`` = ∨; ``reissue.mark(…, "host")`` — ValueError;
  ``reissue.json`` без ``host``, его читает ``reissue.py`` дерева dev-16 и не теряет ``port`` / ``mtu``;
* настоящие адаптеры (VLESS Reality, Hysteria2, WireGuard): ``give = null`` — каждая выдача байт в байт как у
  ``ops.issue`` dev-16; закрепление IPv6 у устройства — 409 без ``yes`` (REV-3317-Sh1 З-5), «Что изменится» в ``dry``
  (``changes.addr`` / ``changes.reissue``), с ``yes`` — запись, ``Endpoint = [IPv6]:порт``, MikroTik без скобок;
* копия на другой сервер: ``give``, ``nums``, ``cfg.addr.pin`` сняты, строки ``n:<N>`` рецептов → ``main``, строка
  журнала ``backup.log.recipe_addr``; тот же сервер — всё осталось (REV З-3);
* пуш бота «закреплённый адрес не выдаётся» (§5.5): один раз, без повтора, починили — тихо, переключатель
  ``cfg_broken`` (своего нет — решение координатора);
* ``site.model.parse_domain`` — метка с концевым ``\\n`` не проходит (``_LABEL.fullmatch``, REV С-4).

Адреса документации (192.0.2.0/24, 2001:db8::/32) — публичные подменой ``is_public4`` / ``is_public6``, как в
tests/test_3317_give.py."""

import ast
import json
import os
import stat
import subprocess
import types
import unittest
from unittest import mock

from kaskad import backup, paths, state
from kaskad.bot import gateway as bot_gw
from kaskad.bot import monitor
from kaskad.errors import CONFLICT, ConflictError, KaskadError
from kaskad.gw import addresses as A
from kaskad.gw import give, issued, model, ops, registry, reissue
from kaskad.gw.inbounds import tunnel
from kaskad.gw.inbounds.base import DummyInbound
from kaskad.panel import userpage
from kaskad.site import model as smodel
from tests.bot.botcase import BotMixin
from tests.bot.fake_tg import OWNER
from tests.bot.test_monitor import IP, MonitorCase
from tests.gwcase import GwCase
from tests.test_3317_give import HA, HB, cache, doc_public
from tests.test_backup import PW, BackupCase
from tests.test_r15_sub6 import X6, Sub6Case

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REV16 = "75229ee3"                                   # dev-16, the candidate 3.3.7.16
KINDS = ("wg", "awg2", "openvpn", "l2tp", "socks5", "ikev2")
PORTS = {"wg": 51820, "awg2": 41023, "openvpn": 1194, "l2tp": 1701, "socks5": 1080, "ikev2": 500}
ON_B, ON_A = "d-00000001", "d-00000002"              # «Мама» (u-00000001) — B by the mix, «Дача» — A (HRW, checked)


def git_show(path):
    try:
        got = subprocess.run(["git", "-C", REPO, "show", "%s:%s" % (REV16, path)], capture_output=True, text=True,
                             timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise unittest.SkipTest("no git")
    if got.returncode != 0:
        raise unittest.SkipTest("no commit %s" % REV16)
    return got.stdout


def old_issue():
    """``ops.issue`` of dev-16 (``git show``) over this module's adapters and helpers — the reference of «give = null:
    every issue byte for byte»."""
    fns = [n for n in ast.parse(git_show("lib/kaskad/gw/ops.py")).body if isinstance(n, ast.FunctionDef)
           and n.name == "issue"]
    ns = dict(ops.__dict__)
    # the kinds dev-16 knew (its model.py): its window named no protocol of a later version among the alternatives
    # (REV-3317-TT-join С-1: TrustTunnel of 3.3.7.17 there leaked through this module's model, not through dev-16)
    kinds16 = [ast.literal_eval(n.value) for n in ast.parse(git_show("lib/kaskad/gw/model.py")).body
               if isinstance(n, ast.Assign) and [getattr(t, "id", None) for t in n.targets] == ["INBOUND_KINDS"]]
    model16 = types.ModuleType("kaskad.gw._model16")
    model16.__dict__.update(model.__dict__)
    model16.INBOUND_KINDS = tuple(kinds16[0])
    ns["model"] = model16
    exec(compile(ast.Module(body=fns, type_ignores=[]), "<3.3.7.16 ops>", "exec"), ns)
    return ns["issue"]


def old_reissue():
    """``gw/reissue.py`` of dev-16 as a module of this package (its ``from .. import paths`` — this tree's)."""
    mod = types.ModuleType("kaskad.gw._reissue16")
    mod.__package__ = "kaskad.gw"
    exec(compile(git_show("lib/kaskad/gw/reissue.py"), "<3.3.7.16 reissue>", "exec"), mod.__dict__)
    return mod


class EchoInbound(DummyInbound):
    """An adapter whose settings name ``gateway.host`` of the state it is given as the real one does (``tunnel.host``,
    ``tunnel.hostport``: an IPv6 in brackets in «host:port»)."""

    def issue(self, st, sec, device, os=None):
        h, port = tunnel.host(st), PORTS[self.kind]
        if self.kind in ("wg", "awg2"):
            body, fmt = "[Interface]\nPrivateKey = k-%s\n\n[Peer]\nPublicKey = S\nEndpoint = %s\n" % (
                device["id"], tunnel.hostport(h, port)), "conf"
        elif self.kind == "openvpn":
            body, fmt = "client\nremote %s %d udp\n" % (h, port), "ovpn"
        elif self.kind == "socks5":
            body, fmt = "socks5://u:p@%s\n" % tunnel.hostport(h, port), "link"
        else:
            body, fmt = "server=%s\n" % h, "text"
        rec = {"format": fmt, "title": self.title, "body": body, "filename": "%s.%s" % (self.kind, fmt), "notes": []}
        return dict(rec, inbound=self.kind, items=[rec])


class FilesCase(GwCase):
    """Six protocols (``EchoInbound``) on A (the address for devices) and B; the give «mix» [A 1, B 2]; the scenario's
    devices with access to all of them: «Мама» (Телефон, Ноутбук) is on B, «Дача» (Роутер) on A."""

    def dummies(self):
        out = {}
        for k in KINDS:
            out[k] = EchoInbound(kind=k, default_port=PORTS[k])
            registry.register(out[k])
        return out

    def setUp(self):
        super().setUp()
        doc_public(self)
        st = self.scenario(enabled=False, save=False)
        g = st["gateway"]
        g["host"] = HA
        for k in KINDS:
            g["inbounds"].setdefault(k, {"enabled": True, "port": PORTS[k]})
        for d in g["devices"]:
            d["access"] = list(KINDS)
        g["addresses"] = {"give": {"mode": "mix", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]}}
        state.save(st)
        A.save_cache(cache(v4=(HA, HB), route=HA))
        p = give.pool(state.load(), A.load_cache())
        self.assertEqual([give.user4(p, "mix", u)["ip"] for u in ("u-00000001", "u-00000002")], [HB, HA])

    def issue(self, dev, kind, mark=False, **kw):
        return ops.issue(self.w.runner, dev, inbound=kind, mark=mark, **kw)

    def body(self, dev, kind, **kw):
        return self.issue(dev, kind, **kw)["items"][0]["body"]

    def edit(self, fn):
        with state.locked():
            st = state.load()
            fn(st["gateway"])
            state.save(st)

    def addr(self, **kw):
        def f(g):
            a = g["addresses"]
            for k, v in kw.items():
                if v is None:
                    a.pop(k, None)
                else:
                    a[k] = v
        self.edit(f)

    def file(self):
        if not os.path.exists(issued.path()):
            return None
        with open(issued.path(), encoding="utf-8") as f:
            return json.loads(f.read())

    def waiting(self, dev=ON_B):
        return dict((k, r) for k, rows in reissue.waiting(state.load()).items() for r in rows if r["id"] == dev)


class MixFilesTest(FilesCase):
    def test_every_file_on_the_address_of_the_giving(self):
        before = json.dumps(state.load(), sort_keys=True)
        self.assertEqual(self.body(ON_B, "wg"), "[Interface]\nPrivateKey = k-%s\n\n[Peer]\nPublicKey = S\n"
                                                "Endpoint = %s:51820\n" % (ON_B, HB))
        self.assertIn("Endpoint = %s:41023\n" % HA, self.body(ON_B, "awg2"))       # «программа»: the host (§3.8)
        self.assertIn("remote %s 1194 udp" % HB, self.body(ON_B, "openvpn"))
        self.assertEqual(self.body(ON_B, "l2tp"), "server=%s\n" % HB)
        self.assertEqual(self.body(ON_B, "socks5"), "socks5://u:p@%s:1080\n" % HB)
        self.assertEqual(self.body(ON_B, "ikev2"), "server=%s\n" % HA)              # the certificate: the host's
        self.assertEqual(self.issue(ON_B, "awg2")["addr"], {"n": 1, "fam": 4, "by": "host"})
        for kind in KINDS:
            self.assertIn(HA, self.body(ON_A, kind))
            self.assertNotIn(HB, self.body(ON_A, kind))
        self.assertEqual(self.issue(ON_B, "wg")["addr"], {"n": 2, "fam": 4, "by": "mix"})
        self.assertEqual(self.issue(ON_B, "ikev2")["addr"], {"n": 1, "fam": 4, "by": "host"})
        self.assertEqual(self.issue(ON_A, "wg")["addr"], {"n": 1, "fam": 4, "by": "mix"})
        self.assertEqual(json.dumps(state.load(), sort_keys=True), before)        # the copy is never written
        st = state.load()
        mine = json.dumps(st, sort_keys=True)
        got = self.issue(ON_B, "wg", st=st, m=A.load_cache())
        self.assertIn("Endpoint = %s:51820" % HB, got["items"][0]["body"])
        self.assertEqual(json.dumps(st, sort_keys=True), mine)                    # the caller's state as it was

    def test_the_mode_one_and_a_pin(self):
        self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})
        self.assertIn("Endpoint = %s:51820" % HA, self.body(ON_B, "wg"))
        self.edit(lambda g: g["devices"][0].update(cfg={"addr": {"pin": "n:2"}}))           # Телефон of «Мама»
        self.assertIn("Endpoint = %s:51820" % HB, self.body(ON_B, "wg"))
        self.assertEqual(self.issue(ON_B, "wg")["addr"], {"n": 2, "fam": 4, "by": "pin"})
        self.assertIn("Endpoint = %s:51820" % HA, self.body("d-00000003", "wg"))     # Ноутбук: no pin, «one»

    def test_an_explicit_host_only_of_the_giving_and_never_a_file(self):
        for host, mark in ((HB, True), ("192.0.2.99", False), ("192.0.2.020", False), ("example.com", False)):
            with self.subTest(host=host, mark=mark):
                with self.assertRaises(KaskadError):
                    self.issue(ON_A, "wg", mark=mark, host=host)
        self.assertIn("Endpoint = %s:51820" % HB, self.body(ON_A, "wg", host=HB))
        self.assertEqual(self.issue(ON_A, "wg", host=HB)["addr"], {"n": 2, "fam": 4, "by": None})
        self.assertEqual(self.issue(ON_B, "wg", host=HA)["addr"], {"n": 1, "fam": 4, "by": "host"})
        self.assertIsNone(self.file())                                            # mark=False: nothing written


class IssuedTest(FilesCase):
    def test_the_bot_and_an_issue_write_a_fetch_does_not(self):
        self.issue(ON_B, "wg")                                                     # the bot asks with mark=False
        self.assertIsNone(self.file())
        ops.mark_given("wg", ON_B)                                                # … and says it once shown
        doc = self.file()
        self.assertEqual(sorted(doc), [ON_B])
        self.assertEqual({k: v for k, v in doc[ON_B]["wg"].items() if k != "at"}, {"ip": HB, "n": 2})
        self.assertIsInstance(doc[ON_B]["wg"]["at"], int)
        self.assertEqual(stat.S_IMODE(os.stat(issued.path()).st_mode), 0o600)
        self.issue(ON_B, "ikev2", mark=True)
        self.assertEqual({k: v for k, v in self.file()[ON_B]["ikev2"].items() if k != "at"}, {"ip": HA, "n": 1})
        st = state.load()
        user = model.find_user(st, "u-00000001")
        before = self.file()
        userpage.build_sub(user, self.w.runner)                                   # a fetch of the subscription
        self.assertEqual(self.file(), before)

    def test_removed_devices_and_kinds_go_with_a_write(self):
        self.issue(ON_B, "wg", mark=True)
        self.issue(ON_B, "l2tp", mark=True)

        def f(g):
            g["devices"][0]["access"] = ["wg"]
        self.edit(f)
        self.issue(ON_A, "wg", mark=True)
        self.assertEqual(sorted(self.file()[ON_B]), ["wg"])
        self.edit(lambda g: g.update(devices=[d for d in g["devices"] if d["id"] != ON_B]))
        self.issue(ON_A, "socks5", mark=True)
        self.assertEqual(sorted(self.file()), [ON_A])
        self.assertIsNone(issued.record(state.load(), ON_B, "wg"))               # no such device: nothing


class PreviewTest(FilesCase):
    """REV-3317-Sh2 №4: «Скачать мои новые настройки» (F7, ``ops.issue_preview``) — the address of ``give.endpoint``
    as the files; ``issued.json`` and the state untouched (the settings are not given yet)."""

    def preview(self, dev, kind):
        return ops.issue_preview(self.w.runner, dev, kind, {}, mutate=lambda st, kind, changes: None)

    @staticmethod
    def saved():
        """The state file as it is: its text (``updated`` too) and the file itself (a save is a new one, even within
        the same second: REV-3317-IP2-Sh10 П1)."""
        f = os.stat(paths.state())
        with open(paths.state(), encoding="utf-8") as fh:
            return fh.read(), (f.st_ino, f.st_mtime_ns)

    def test_the_preview_on_the_address_of_the_giving(self):
        before = self.saved()
        self.assertIn("Endpoint = %s:51820\n" % HB, self.preview(ON_B, "wg")["items"][0]["body"])     # «Мама» — B
        self.assertIn("Endpoint = %s:51820\n" % HA, self.preview(ON_A, "wg")["items"][0]["body"])
        self.assertEqual(self.preview(ON_B, "ikev2")["items"][0]["body"], "server=%s\n" % HA)   # the cert: the host
        self.assertEqual(self.saved(), before)                                    # the previews wrote nothing
        self.edit(lambda g: g["devices"][0].update(cfg={"addr": {"pin": "n:1"}}))               # a pin of the device
        edited = self.saved()
        self.assertIn("Endpoint = %s:51820\n" % HA, self.preview(ON_B, "wg")["items"][0]["body"])
        self.assertIsNone(self.file())                                            # no «выдали» of a preview
        self.assertEqual(self.saved(), edited)
        st, now = json.loads(before[0]), json.loads(edited[0])
        st["gateway"]["devices"][0]["cfg"] = {"addr": {"pin": "n:1"}}
        self.assertNotEqual(now.pop("updated"), None)                             # ``edit`` saved: its own time
        st.pop("updated")
        self.assertEqual(json.dumps(now, sort_keys=True), json.dumps(st, sort_keys=True))     # the pin, nothing else


class BotGivenTest(BotMixin, FilesCase):
    """REV-3317-Sh2 №5: the bot's «выдали» (``mark_given`` after the records went) writes to ``issued.json`` the address
    the records carry — the pool changing while they go does not make it lie."""

    def setUp(self):
        super().setUp()
        self.runner = self.w.runner
        self.bot_setup()
        self.make_app()

    def test_the_address_of_the_records_not_of_the_moment_of_the_mark(self):
        real = bot_gw.send_item

        def send_then_b_off(ctx, it, kind):
            self.addr(**{"in": {"*": [HA]}})                                       # B stops taking while it goes
            return real(ctx, it, kind)
        with mock.patch.object(bot_gw, "send_item", send_then_b_off):
            self.press("gwis:%s:wg" % ON_B)
        self.assertTrue(self.tg.sent("sendDocument"))                             # the .conf on B went to the chat
        self.assertEqual(give.endpoint(state.load(), A.load_cache(), model.get_device(state.load(), ON_B),
                                       "wg")["ip"], HA)                            # now: A
        self.assertEqual({k: v for k, v in self.file()[ON_B]["wg"].items() if k != "at"}, {"ip": HB, "n": 2})


class HostMarksTest(FilesCase):
    def setUp(self):
        super().setUp()
        self.edit(lambda g: [d.update(access=["wg"]) for d in g["devices"]])       # one protocol: its marks alone

    def test_off_is_hard_back_is_none_without_an_issue(self):
        self.issue(ON_B, "wg", mark=True)
        self.assertEqual(self.waiting(), {})
        self.addr(**{"in": {"*": [HA]}})                                           # B «не принимать»
        self.assertEqual(self.waiting()["wg"]["what"], ["host"])
        self.assertIs(self.waiting()["wg"]["hard"], True)
        got = issued.host_marks(state.load(), A.load_cache())["wg"][ON_B]
        self.assertEqual(got, {"hard": True, "was": {"n": 2, "fam": 4}, "now": {"n": 1, "fam": 4}})
        self.assertIn(ON_B, [r["id"] for r in reissue.view(state.load())["wg"]["hard"]])
        self.addr(**{"in": None})                                                  # back: «выдавать»
        self.assertEqual(self.waiting().get("wg"), None)

    def test_reserve_is_soft(self):
        self.issue(ON_B, "wg", mark=True)
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}]}, nums={"next": 3, "items": [
            {"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})                              # B «только принимать»
        self.assertEqual(self.waiting()["wg"], {"id": ON_B, "name": "Телефон (Мама)", "what": ["host"], "hard": False})

    def test_one_mix_one_leaves_no_mark(self):
        self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})
        for dev in (ON_B, ON_A):
            self.issue(dev, "wg", mark=True)
        self.addr(give={"mode": "mix", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})
        self.assertEqual(self.waiting()["wg"]["hard"], False)                     # the file on A: still taken
        self.assertEqual(self.waiting(ON_A), {})
        self.addr(give={"mode": "one", "items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]})
        self.assertEqual(self.waiting(), {})

    def test_a_session_on_the_old_file_keeps_it_an_issue_takes_it(self):
        self.issue(ON_B, "wg", mark=True)
        self.addr(**{"in": {"*": [HA]}})
        reissue.seen([{"kind": "wg", "device": ON_B, "since": 2 ** 40}], now=2 ** 40, st=state.load())
        self.assertIs(self.waiting()["wg"]["hard"], True)
        self.issue(ON_B, "wg", mark=True)                                          # the settings on A now
        self.assertEqual(self.waiting(), {})

    def test_stored_and_counted_marks_merge(self):
        self.issue(ON_B, "wg", mark=True)
        reissue.mark("wg", [ON_B], ["mtu"], False, st=state.load())
        self.assertEqual(self.waiting()["wg"], {"id": ON_B, "name": "Телефон (Мама)", "what": ["mtu"], "hard": False})
        self.addr(**{"in": {"*": [HA]}})
        self.assertEqual((self.waiting()["wg"]["what"], self.waiting()["wg"]["hard"]), (["mtu", "host"], True))
        self.addr(**{"in": None, "give": {"mode": "mix", "items": [{"ip": HA, "n": 1}]}})     # B: reserve, soft
        reissue.mark("wg", [ON_B], ["port"], True, st=state.load())
        self.assertEqual((self.waiting()["wg"]["what"], self.waiting()["wg"]["hard"]), (["port", "mtu", "host"], True))
        for what in (["host"], ["port", "host"]):
            with self.assertRaises(ValueError):
                reissue.mark("wg", [ON_B], what, True, st=state.load())
        text = open(reissue.path(), encoding="utf-8").read()
        self.assertNotIn("host", text)                                             # never stored (Р-20)
        old = old_reissue()
        self.assertEqual(old.load(), reissue.load())                              # dev-16 reads it, port/mtu kept
        self.assertEqual(old.load()["wg"][ON_B]["what"], ["port", "mtu"])


class GiveNullTest(Sub6Case):
    def test_every_issue_byte_for_byte_as_dev16(self):
        """Every protocol of the adapters × every platform (REV-3317-Sh2 №8): the installed ones byte for byte, the
        rest — the same refusal as dev-16."""
        old = old_issue()
        kinds = [k for k in model.INBOUND_KINDS if registry.get(k) is not None]
        self.assertEqual(set(kinds), set(model.INBOUND_KINDS))                    # an adapter for every protocol
        same = set()
        for kind in kinds:
            for os_name in model.PLATFORMS:
                with self.subTest(kind=kind, os=os_name):
                    try:
                        ref = old(self.w.runner, self.dev, inbound=kind, os_name=os_name, mark=False)
                    except KaskadError as e:
                        with self.assertRaises(KaskadError) as cm:
                            ops.issue(self.w.runner, self.dev, inbound=kind, os_name=os_name, mark=False)
                        self.assertEqual(str(cm.exception), str(e))
                        continue
                    now = ops.issue(self.w.runner, self.dev, inbound=kind, os_name=os_name, mark=False)
                    self.assertEqual(now.pop("addr"), {"n": None, "fam": 4, "by": "mix"})     # the default mode
                    self.assertEqual(now, ref)
                    same.add(kind)
        self.assertEqual(same, {"vless", "hy2", "wg", "awg2"})                    # not a refusal everywhere


class Pin6Test(Sub6Case):
    def test_an_ipv6_pinned_to_a_device(self):
        host = state.load()["gateway"]["host"]
        rc, _, err = self.give6(X6, "--yes")
        self.assertEqual(rc, 0, err)
        n6 = give.num_of(state.load(), X6)
        ops.issue(self.w.runner, self.dev, inbound="wg", mark=True)               # its file on the host
        tok = "n:%d" % n6
        with self.assertRaises(ConflictError) as cm:
            ops.cfg_set(self.w.runner, "device", self.dev, "addr", value={"pin": tok})
        data = cm.exception.data
        self.assertEqual((cm.exception.code, data["need"]), (CONFLICT, "confirm"))
        self.assertIn("Устройство без IPv6 не подключится", data["consequences"])
        self.assertTrue([c for c in data["consequences"] if c.startswith("Выдача сменится")], data)
        self.assertIsNone(model.get_device(state.load(), self.dev).get("cfg"))     # nothing written
        dry = ops.cfg_set(self.w.runner, "device", self.dev, "addr", value={"pin": tok}, dry=True)
        self.assertEqual(dry["confirm"], data["consequences"])
        self.assertEqual([(r["device"]["id"], r["before"]["fam"], r["after"]) for r in dry["changes"]["addr"]],
                         [(self.dev, 4, {"n": n6, "fam": 6})])
        (re_,) = dry["changes"]["reissue"]
        self.assertEqual((re_["device"]["id"], re_["hard"]), (self.dev, False))
        self.assertIn("wg", re_["kinds"])
        self.assertIsNone(model.get_device(state.load(), self.dev).get("cfg"))     # the dry run writes nothing
        ver = ops.cfg_set(self.w.runner, "device", self.dev, "addr", value={"pin": tok}, dry=True)["ver"]
        got = ops.cfg_set(self.w.runner, "device", self.dev, "addr", value={"pin": tok}, yes=True, want_ver=ver)
        self.assertEqual(model.get_device(state.load(), self.dev)["cfg"]["addr"], {"pin": tok})
        self.assertEqual([r["device"]["id"] for r in got["changes"]["addr"]], [self.dev])
        res = ops.issue(self.w.runner, self.dev, inbound="wg", mark=True)
        conf = [i for i in res["items"] if i["format"] == "conf"][0]["body"]
        self.assertIn("Endpoint = [%s]:51820" % X6, conf)
        self.assertEqual(res["addr"], {"n": n6, "fam": 6, "by": "pin"})
        rec = issued.load()[self.dev]["wg"]
        self.assertEqual((rec["ip"], rec["n"]), (X6, n6))
        ros = [ln for i in ops.issue(self.w.runner, self.dev, inbound="wg", os_name="mikrotik", mark=False)["items"]
               for ln in i["body"].splitlines() if ln.startswith("/interface wireguard peers add")]
        self.assertEqual(len(ros), 1, ros)
        self.assertIn(" endpoint-address=%s endpoint-port=51820 " % X6, ros[0])     # RouterOS: no brackets
        self.assertEqual(reissue.waiting(state.load()).get("wg"), None)           # the file on the pin: no mark
        self.assertEqual(state.load()["gateway"]["host"], host)                    # the copy is never written


class CopyTest(BackupCase):
    def put_levels(self):
        with state.locked():
            st = state.load()
            g = st["gateway"]
            g.setdefault("addresses", {})["give"] = {"mode": "mix", "items": [{"ip": "93.184.216.34", "n": 1},
                                                                             {"ip": "93.184.216.35", "n": 2}]}
            g["addresses"]["nums"] = {"next": 3, "items": [{"ip": "93.184.216.34", "n": 1},
                                                           {"ip": "93.184.216.35", "n": 2}]}
            u = g["users"][0]
            u["cfg"] = {"addr": {"pin": "n:2", "v6": "off"},
                        "sub": {"own": {"v": 1, "rows": [{"kind": "wg", "addr": "n:2"}, {"kind": "wg", "addr": "main"},
                                                         {"kind": "awg1", "addr": "n:3"},
                                                         {"kind": "awg1", "addr": "host"}]}}}
            g["devices"][0]["cfg"] = {"addr": {"pin": "host"}}
            g["ugroups"] = {"items": [{"id": "ug-1a2b3c", "name": "Семья", "users": [u["id"]],
                                       "cfg": {"addr": {"pin": "n:2"}}}]}
            g["templates"] = {"items": [{"id": "t-1a2b3c", "name": "Дом",
                                         "sections": {"sub": {"v": 1, "rows": [{"kind": "wg", "addr": "n:2"},
                                                                               {"kind": "awg1", "addr": "all"}]}}}]}
            state.save(st)
        return json.loads(json.dumps(state.load()["gateway"]))

    def test_another_server_drops_the_numbers_the_same_keeps_them(self):
        self.old_node()
        before = self.put_levels()
        text = backup.export(self.w.runner, PW)["text"]
        self.new_node()
        self.here_ip = "151.101.1.69"
        with mock.patch("kaskad.gw.net.detect_host", lambda runner: ("151.101.1.69", "route")):
            backup.apply(self.w.runner, backup.unseal(self.w.runner, text, PW))
        g = state.load()["gateway"]
        self.assertNotIn("give", g.get("addresses") or {})
        self.assertNotIn("nums", g.get("addresses") or {})
        u = g["users"][0]
        self.assertEqual(u["cfg"]["addr"], {"v6": "off"})                         # v6 is no number: it stays
        self.assertEqual(u["cfg"]["sub"]["own"]["rows"], [{"kind": "wg", "addr": "main"},
                                                         {"kind": "awg1", "addr": "main"},
                                                         {"kind": "awg1", "addr": "host"}])
        self.assertEqual(g["devices"][0]["cfg"], {"addr": {"pin": "host"}})      # «host» — no number: stays (REV №3)
        self.assertNotIn("cfg", g["ugroups"]["items"][0])                          # «n:2» of the group — gone
        self.assertEqual(g["templates"]["items"][0]["sections"]["sub"]["rows"],
                         [{"kind": "wg", "addr": "main"}, {"kind": "awg1", "addr": "all"}])
        lines = [ln for ln in self.log().splitlines() if "номера адресов другого сервера" in ln]
        self.assertEqual(len(lines), 3, self.log()[-2000:])
        self.assertIn("рецепт «Мама»: строка 1 «адрес 2» снята — повторила бы «как выдача пользователя»", lines[0])
        self.assertIn("рецепт «Мама»: строка 3 «адрес 3» → «как выдача пользователя»", lines[1])   # REV №6
        self.assertIn("рецепт «Дом»: строка 1 «адрес 2»", lines[2])
        self.new_node()
        self.here_ip = "93.184.216.34"
        backup.apply(self.w.runner, backup.unseal(self.w.runner, text, PW), same_node=True)    # this very server
        g = state.load()["gateway"]
        self.assertEqual(g["addresses"]["give"], before["addresses"]["give"])
        self.assertEqual(g["addresses"]["nums"], before["addresses"]["nums"])
        self.assertEqual(g["users"][0]["cfg"], before["users"][0]["cfg"])
        self.assertEqual(g["devices"][0]["cfg"], before["devices"][0]["cfg"])
        self.assertEqual(g["templates"], before["templates"])


class AddrPushTest(MonitorCase):
    def setUp(self):
        super().setUp()
        os.unlink(self.path("/etc/kaskad/monitors/%s.conf" % IP))
        self.mon.forget()
        doc_public(self)
        st = state.load()
        g = st.setdefault("gateway", {})
        g["host"] = HA
        g["inbounds"] = {"wg": {"port": 51820}}
        uid = model.add_user(st, "<b>Мама</b>")["id"]
        g.setdefault("devices", []).append({"id": "d-3317aaaa", "user": uid, "name": "Телефон", "access": ["wg"]})
        g["addresses"] = {"give": {"items": [{"ip": HA, "n": 1}, {"ip": HB, "n": 2}]}}
        u = model.find_user(st, uid)
        u["cfg"] = {"addr": {"pin": "n:2"}}
        state.save(st)
        A.save_cache(cache(v4=(HA, HB), route=HA))

    def accept(self, ips):
        st = state.load()
        if ips is None:
            st["gateway"]["addresses"].pop("in", None)
        else:
            st["gateway"]["addresses"]["in"] = {"*": list(ips)}
        state.save(st)

    def texts(self):
        return [c.text for c in self.tg.sent("sendMessage", chat=OWNER) if "адрес" in c.text.lower()]

    def test_once_no_repeat_fixed_is_silent_and_the_switch(self):
        self.tick()
        self.assertEqual(self.texts(), [])                                         # B is given: the pin acts
        self.accept([HA])                                                          # B off: the pin does not act
        for _ in range(3):
            self.tick()
        (text,) = self.texts()
        self.assertTrue(text.startswith("📍 <b>Закреплённый адрес не выдаётся</b>\n"), text)
        self.assertIn("• Адрес 2 не выдаётся: 1 устройство на общем правиле — Телефон (&lt;b&gt;Мама&lt;/b&gt;)", text)
        self.assertEqual(self.stored()["addr_sent"], ["d-3317aaaa:2"])
        self.app.monitor = self.mon = monitor.Monitor(self.app, sync=True)      # a new process: no repeat
        self.tick()
        self.accept(None)                                                          # fixed: nothing
        self.tick()
        self.assertEqual(len(self.texts()), 1)
        self.assertEqual(self.stored()["addr_sent"], [])
        self.push(addr_fallback=False)            # a key of its own (a build before REV-3317-Sh2 №2) — not read
        self.accept([HA])
        self.tick()
        self.assertEqual(len(self.texts()), 2)                                     # a new break: news again
        self.accept(None)
        self.tick()
        self.push(cfg_broken=False)                # the push goes by the switch «Путь трафика сломан» (the coordinator)
        self.accept([HA])
        self.tick()
        self.assertEqual(len(self.texts()), 2)                                     # the switch off: silence
        self.assertEqual(self.stored()["addr_sent"], ["d-3317aaaa:2"])             # remembered as said
        self.assertNotIn("addr_fallback", model.NOTIFY_PUSH)                       # no switch of its own, no card row

    def test_the_line_says_where_the_giving_went(self):
        """REV-3317-Sh2 №7: the pin of the device not given, the pin of its user acts — «на закреплении
        пользователя», not «на общем правиле»."""
        st = state.load()
        st["gateway"]["devices"][0]["cfg"] = {"addr": {"pin": "n:3"}}             # no address 3 given
        state.save(st)
        self.tick()
        (text,) = self.texts()
        self.assertIn("• Адрес 3 не выдаётся: 1 устройство на закреплении пользователя — Телефон", text)
        self.assertNotIn("общем", text)
        self.assertEqual(self.stored()["addr_sent"], ["d-3317aaaa:3"])

    def push(self, **sw):
        st = state.load()
        st["gateway"].setdefault("notify", {}).setdefault("push", {}).update(sw)
        state.save(st)


class LabelTest(unittest.TestCase):
    def test_a_label_ending_in_a_newline_is_refused(self):
        for bad in ("a\n.example.com", "a.b\n.example.com", "a.example\n.com"):
            with self.subTest(bad=bad):
                with self.assertRaises(KaskadError):
                    smodel.parse_domain(bad)
        self.assertEqual(smodel.parse_domain("A.Example.com\n"), "a.example.com")       # the whole value is stripped
        self.assertEqual(smodel.parse_domain("bücher.example"), "xn--bcher-kva.example")


if __name__ == "__main__":
    unittest.main()
