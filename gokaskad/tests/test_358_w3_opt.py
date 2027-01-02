"""Wave 3 speed & latency optimization tests + Wave 2 Nitpick #3 closure.

Covers:
1. web.Session.save strict monotonic ``updated`` (eliminating 2-6s same-second wait_change freezes),
   50ms wait_change/wait_end polling, and wall-clock setup_at in web.stage(session=...).
2. sshc.scan single combined ``-t ed25519,ecdsa,rsa`` invocation, priority selection, blob validation,
   zero-fallback on timeout/network errors, and clean fallback for legacy/stubbed ssh-keyscan.
3. pkg._tar fast gzip (compresslevel=1 default, compresslevel=0 for pre-compressed xui archives),
   parallel pkg.plan / pkg.build / pkg.shield_lists / pkg.xui fetches with bad-key 1-request fail-fast
   and deterministic manifest ordering; agent/flow 4 MiB chunk negotiation via pkg-begin with 1 MiB
   backward compatibility for older agents and adversarial chunk-size rejection.
4. Adaptive fast-start polling: flow.wait & flow.legs_each (1.5 -> 2.5 -> 5.0s on real runs, POLL when
   tests mock _sleep) and pages/nodes.js pollNode (1200ms while actively installing, 2000ms settling).
5. Wave 2 Nitpick #3 (#49): app.js mobile node row onClick handlers resolve live node from nodesData()
   under panel STILL (main node row + bottom-sheet actions, held node row, and keys-tab nodeSheet row).
6. STAND-B2 regression: scripts.probe() pipes base64-decoded agent.py into ``python3 -I - probe`` so
   Linux MAX_ARG_STRLEN (131,072 B) E2BIG can never recur; verified with < 64 KiB argv-enforcing python3
   wrapper across real agent_source (>138 KiB), padded >290 KiB payload, and all scripts.py generators.
"""

import base64
import gzip
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

from kaskad.gw.nodes import agent, flow, kik, pkg, scripts, sshc, store, web
from tests import jsparts, nodes_world as nw
from tests.test_nodes_agent import AgentCase
from tests.test_nodes_flow import FlowCase

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = shutil.which("node") is not None


def _make_key_blob(key_type, seed):
    raw_t = key_type.encode("ascii")
    payload = hashlib.sha256(seed).digest()
    raw = struct.pack(">I", len(raw_t)) + raw_t + struct.pack(">I", len(payload)) + payload
    return base64.b64encode(raw).decode("ascii")


def _run_node(script):
    r = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if r.returncode != 0:
        raise AssertionError("node exited %d:\n%s\n%s" % (
            r.returncode, r.stdout.decode("utf-8", "replace")[-1000:], r.stderr.decode("utf-8", "replace")[-1000:]))
    lines = [ln for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
    return json.loads(lines[-1])


class WebMonotonicUpdatedTest(unittest.TestCase):
    """Item 1: Eliminate 2-6s integer-second wait_change freezes in web.py."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="k3-w3-web-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self._env = mock.patch.dict(os.environ, {"KASKAD_ROOT": self.base})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_session_save_strictly_monotonic_within_same_second(self):
        sid = "a" * 64
        fixed_now = 1700000000.25
        with mock.patch.object(web, "_now", lambda: fixed_now):
            st0 = {"schema": 1, "sid": web._hash(sid), "pid": os.getpid(), "step": "starting",
                   "phase": "fp", "waiting": False, "created": int(fixed_now), "updated": int(fixed_now),
                   "lines": [], "opts": {"host": nw.HOST, "port": 22, "auth": "password", "lang": "en"}}
            web._write(st0)
            sess = web.Session(dict(st0))
            seen = [st0["updated"]]
            for step in ("scan", "fp", "working", "password", "what"):
                sess.save(step=step)
                u = sess.st["updated"]
                self.assertIsInstance(u, int)
                self.assertNotIsInstance(u, bool)
                self.assertGreater(u, seen[-1])
                seen.append(u)
            self.assertEqual(seen, [1700000000, 1700000001, 1700000002, 1700000003, 1700000004, 1700000005])

            # wait_change immediately sees the transition even inside the exact same integer second
            since = sess.st["updated"]

            def transition():
                time.sleep(0.06)
                sess.save(step="working")

            t = threading.Thread(target=transition)
            t.start()
            t0 = time.monotonic()
            got = web.wait_change(sid, since, 4.0)
            dt = time.monotonic() - t0
            t.join(5)
            self.assertEqual(got["step"], "working")
            self.assertEqual(got["updated"], since + 1)
            self.assertLess(dt, 0.8, "wait_change froze for %.3fs instead of waking immediately" % dt)

    def test_wait_end_wakes_quickly_on_terminal_step(self):
        sid = "b" * 64
        st0 = {"schema": 1, "sid": web._hash(sid), "pid": os.getpid(), "step": "fp",
               "phase": "fp", "waiting": True, "created": int(time.time()), "updated": int(time.time()),
               "lines": [], "opts": {"host": nw.HOST, "port": 22, "auth": "password", "lang": "en"}}
        web._write(st0)
        sess = web.Session(dict(st0))

        def finish():
            time.sleep(0.06)
            sess.save(step="cancelled", waiting=False)

        t = threading.Thread(target=finish)
        t.start()
        t0 = time.monotonic()
        got = web.wait_end(5.0)
        dt = time.monotonic() - t0
        t.join(5)
        self.assertEqual(got["step"], "cancelled")
        self.assertLess(dt, 0.8)

    def test_stage_since_uses_wall_clock_setup_at_when_updated_advances(self):
        sid = "c" * 64
        fixed_now = 1700000100.0
        with mock.patch.object(web, "_now", lambda: fixed_now):
            st0 = {"schema": 1, "sid": web._hash(sid), "pid": os.getpid(), "step": "starting",
                   "phase": "fp", "waiting": False, "created": 1700000100, "updated": 1700000100,
                   "lines": [], "opts": {"host": nw.HOST, "port": 22, "auth": "password", "lang": "en"}}
            sess = web.Session(dict(st0))
            for _ in range(10):
                sess.save(step="working")
            ui = web.WebUi(sess)
            ui.seen("setup", {})
            self.assertGreater(sess.st["updated"], 1700000110)
            self.assertEqual(web.stage(session=sess.st)["since"], 1700000100)
            # Callers without setup_at still fall back to updated
            self.assertEqual(web.stage(session={"phase": "setup", "step": "working", "updated": 12345})["since"], 12345)


class SshcScanOptimizationTest(unittest.TestCase):
    """Item 2: Single combined ssh-keyscan call, priority selection, timeout no-fallback, legacy/stub fallback."""

    def setUp(self):
        self.ed = _make_key_blob("ssh-ed25519", b"ed")
        self.ec = _make_key_blob("ecdsa-sha2-nistp256", b"ec")
        self.rsa = _make_key_blob("ssh-rsa", b"rsa")

    def test_single_combined_call_selects_highest_priority_and_validates_blobs(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append(list(argv))
            # Return rsa first, ecdsa second, ed25519 third -> must still pick ed25519 in 1 call
            out = (
                "192.0.2.10 ssh-rsa %s\n"
                "192.0.2.10 ecdsa-sha2-nistp256 %s\n"
                "192.0.2.10 ssh-ed25519 %s\n"
            ) % (self.rsa, self.ec, self.ed)
            return subprocess.CompletedProcess(argv, 0, out.encode("ascii"), b"# 192.0.2.10:22 SSH-2.0-OpenSSH\n")

        with mock.patch.object(sshc.subprocess, "run", side_effect=fake_run):
            got = sshc.scan("192.0.2.10", 22, timeout=10)
        self.assertEqual(len(calls), 1)
        self.assertIn("ed25519,ecdsa,rsa", calls[0])
        self.assertEqual((got["type"], got["blob"]), ("ssh-ed25519", self.ed))

        # Only rsa + ecdsa with a spoofed ed25519 blob (wrong internal type) -> skips spoof, picks ecdsa in 1 call
        calls.clear()
        spoof_ed = _make_key_blob("ssh-rsa", b"spoof")

        def fake_run_ecdsa(argv, **kw):
            calls.append(list(argv))
            out = (
                "192.0.2.10 ssh-ed25519 %s\n"
                "192.0.2.10 ssh-rsa %s\n"
                "192.0.2.10 ecdsa-sha2-nistp256 %s\n"
            ) % (spoof_ed, self.rsa, self.ec)
            return subprocess.CompletedProcess(argv, 0, out.encode("ascii"), b"")

        with mock.patch.object(sshc.subprocess, "run", side_effect=fake_run_ecdsa):
            got2 = sshc.scan("192.0.2.10", 2222, timeout=10)
        self.assertEqual(len(calls), 1)
        self.assertEqual((got2["type"], got2["blob"]), ("ecdsa-sha2-nistp256", self.ec))
        self.assertTrue(got2["line"].startswith("[192.0.2.10]:2222 ecdsa-sha2-nistp256 "))

    def test_unreachable_timeout_or_network_error_does_not_fallback(self):
        # 1) subprocess.TimeoutExpired -> 1 call only
        calls = []

        def fake_timeout(argv, **kw):
            calls.append(list(argv))
            raise subprocess.TimeoutExpired(argv, 20)

        with mock.patch.object(sshc.subprocess, "run", side_effect=fake_timeout):
            with self.assertRaises(sshc.SshError) as cm:
                sshc.scan("192.0.2.99", 22, timeout=10)
        self.assertEqual((cm.exception.code, len(calls)), ("E_SSH_CONNECT", 1))

        # 2) ssh-keyscan internal timeout (elapsed >= 0.75 * timeout, even with rc=0) -> 1 call only
        calls.clear()
        ticks = iter([100.0, 110.1])

        def fake_slow_empty(argv, **kw):
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        with mock.patch.object(sshc, "_mono", side_effect=lambda: next(ticks)), \
                mock.patch.object(sshc.subprocess, "run", side_effect=fake_slow_empty):
            with self.assertRaises(sshc.SshError):
                sshc.scan("192.0.2.99", 22, timeout=10)
        self.assertEqual(len(calls), 1)

        # 3) Connection refused / Broken pipe (rc=1, network stderr) -> 1 call only
        calls.clear()

        def fake_refused(argv, **kw):
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 1, b"", b"write (192.0.2.99): Connection refused\n")

        with mock.patch.object(sshc.subprocess, "run", side_effect=fake_refused):
            with self.assertRaises(sshc.SshError):
                sshc.scan("192.0.2.99", 22, timeout=10)
        self.assertEqual(len(calls), 1)

    def test_fallback_works_for_stub_and_legacy_keyscan(self):
        # 1) Stub like fake_ssh.py: returns rc=0, empty stdout/stderr fast for comma-separated -t
        calls = []

        def fake_stub(argv, **kw):
            calls.append(list(argv))
            t = argv[argv.index("-t") + 1]
            if t == "ed25519":
                return subprocess.CompletedProcess(argv, 0, ("192.0.2.10 ssh-ed25519 %s\n" % self.ed).encode(), b"")
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        with mock.patch.object(sshc.subprocess, "run", side_effect=fake_stub):
            got = sshc.scan("192.0.2.10", 22, timeout=10)
        self.assertEqual((got["type"], len(calls)), ("ssh-ed25519", 2))

        # 2) Legacy ssh-keyscan rejecting comma-separated -t with stderr "unknown key type" -> falls back to rsa
        calls.clear()

        def fake_legacy(argv, **kw):
            calls.append(list(argv))
            t = argv[argv.index("-t") + 1]
            if "," in t:
                return subprocess.CompletedProcess(argv, 1, b"", b"Unknown key type ed25519,ecdsa,rsa\n")
            if t == "rsa":
                return subprocess.CompletedProcess(argv, 0, ("192.0.2.10 ssh-rsa %s\n" % self.rsa).encode(), b"")
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        with mock.patch.object(sshc.subprocess, "run", side_effect=fake_legacy):
            got2 = sshc.scan("192.0.2.10", 22, timeout=10)
        self.assertEqual((got2["type"], len(calls)), ("ssh-rsa", 4))


class PkgOptimizationTest(unittest.TestCase):
    """Item 3b: pkg._tar fast compression, xui store-level gzip, and parallel plan/build."""

    def setUp(self):
        self.base = tempfile.mkdtemp(prefix="k3-w3-pkg-")
        self.addCleanup(shutil.rmtree, self.base, True)
        self.net = nw.FakeNet(os.path.join(self.base, "sc.json"))

    def test_tar_metadata_invariants_and_xui_precompressed_level_0(self):
        data = pkg._tar({"b.txt": (b"hello", 0o644), "a.sh": (b"#!/bin/sh\n", 0o755)})
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            members = tf.getmembers()
            self.assertEqual([m.name for m in members], ["a.sh", "b.txt"])
            for m in members:
                self.assertEqual((m.uid, m.gid, m.uname, m.gname, m.mtime), (0, 0, "root", "root", 0))
            self.assertEqual([m.mode for m in members], [0o755, 0o644])

        # Verify xui() calls _tar with compresslevel=0 for .tar.gz assets and agent.unpack handles it cleanly
        pl = pkg.plan(["govless"], {"goinstaller": "main", "govless": "main"}, nw.GH_KEY, self.net)
        levels = []
        orig_tar = pkg._tar

        def spy_tar(files, compresslevel=1):
            levels.append((sorted(files), compresslevel))
            return orig_tar(files, compresslevel=compresslevel)

        with mock.patch.object(pkg, "_tar", side_effect=spy_tar):
            comp = pkg.xui(self.net, pl["gopacks"]["govless"])
        self.assertEqual(levels, [(["x-ui-linux-amd64.tar.gz"], 0)])
        arc = os.path.join(self.base, "xui.tar.gz")
        with open(arc, "wb") as f:
            f.write(comp["_data"])
        dest = os.path.join(self.base, "unpacked")
        agent.unpack(arc, dest)
        with open(os.path.join(dest, "x-ui-linux-amd64.tar.gz"), "rb") as f:
            self.assertEqual(f.read(), self.net.xui)

    def test_plan_and_build_parallelize_independent_fetches_and_keep_order(self):
        class SlowNet(object):
            def __init__(self, inner, delay=0.08):
                self.inner = inner
                self.delay = delay
                self.lock = threading.Lock()
                self.in_flight = 0
                self.max_in_flight = 0

            def get(self, url, key=None, limit=pkg.REPO_MAX, accept=None):
                with self.lock:
                    self.in_flight += 1
                    if self.in_flight > self.max_in_flight:
                        self.max_in_flight = self.in_flight
                try:
                    time.sleep(self.delay)
                    return self.inner.get(url, key, limit, accept)
                finally:
                    with self.lock:
                        self.in_flight -= 1

        snet = SlowNet(self.net, delay=0.08)
        refs = {"goinstaller": "main", "goamnezia": "main", "govless": "main"}
        t0 = time.monotonic()
        pl = pkg.plan(["goamnezia", "govless"], refs, nw.GH_KEY, snet)
        dt_plan = time.monotonic() - t0
        # 6 HTTP calls (3 commits + 3 tarballs) in 3 parallel phases (~0.24s) vs 6 sequential (~0.48s)
        self.assertGreaterEqual(snet.max_in_flight, 2)
        self.assertLess(dt_plan, 0.42)

        # Build with both products + shield + site -> parallel deps + deterministic manifest component order
        snet.max_in_flight = 0
        prods = [nw.ga("2b9e4d7a1c6f3058", families=(4, 6)), nw.gv("2b9e4d7a1c6f3058", families=(4, 6))]
        for p in prods:
            p["version"] = pl["versions"][p["id"]]
        out = os.path.join(self.base, "pkg-out")
        t1 = time.monotonic()
        pkg.build(pl, prods, {"scan": True, "vk": True, "allow": []}, "2b9e4d7a1c6f3058", 1794312000, refs, out, snet)
        dt_build = time.monotonic() - t1
        # 6 HTTP calls (xui commit + xui asset, shield commit + 2 files, site tarball) overlap in parallel
        self.assertGreaterEqual(snet.max_in_flight, 3)
        self.assertLess(dt_build, 0.42)
        with open(os.path.join(out, "manifest.json"), "rb") as f:
            m = json.loads(f.read().decode("utf-8"))
        self.assertEqual([c["name"] for c in m["components"]],
                         ["goinstaller", "goamnezia", "govless", "govless-xui", "shield-lists", "site-template"])

    def test_build_validates_before_any_dep_download(self):
        pl = pkg.plan(["govless"], {"goinstaller": "main", "govless": "main"}, nw.GH_KEY, self.net)
        self.net.urls.clear()
        prods = [nw.gv("2b9e4d7a1c6f3058")]
        prods[0]["version"] = "9.9.9"  # mismatched version -> must fail before downloading xui/shield/site
        with self.assertRaises(pkg.PkgError) as cm:
            pkg.build(pl, prods, {"scan": True, "vk": True, "allow": []}, "2b9e4d7a1c6f3058", 1,
                      {"goinstaller": "main", "govless": "main"}, self.base + "/bad", self.net)
        self.assertEqual(cm.exception.code, "E_PKG_CHECKSUM")
        self.assertEqual(self.net.urls, [])


class TransferChunkNegotiationTest(AgentCase):
    """Item 3a: 4 MiB chunk negotiation with 1 MiB backward compatibility for older agents."""

    IID = "7f3a9c21d4e85b60"

    def test_agent_advertises_4mib_chunk_and_accepts_4mib_put(self):
        self.assertEqual(agent.AGENT_VERSION, "1.7.0")
        self.assertEqual(agent.CHUNK, 4 << 20)
        blob = b"A" * ((4 << 20) + 12345)
        m = {"arch": "amd64", "contract": 1, "created": 1, "iid": self.IID,
             "components": [{"commit": "1" * 40, "file": "govless-xui.tar.gz", "name": "govless-xui",
                             "ref": "main", "sha256": hashlib.sha256(blob).hexdigest(),
                             "size": len(blob), "version": "1.0"}]}
        doc = self.call("pkg-begin " + self.IID, json.dumps(m).encode("ascii"))
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["chunk"], 4 << 20)
        # Rejects > 4 MiB
        self.assertEqual(self.code("pkg-put %s govless-xui.tar.gz 0" % self.IID, b"x" * ((4 << 20) + 1)),
                         "E_BAD_REQUEST")
        # Accepts exact 4 MiB + remainder
        r1 = self.call("pkg-put %s govless-xui.tar.gz 0" % self.IID, blob[:4 << 20])
        self.assertEqual((r1["ok"], r1["have"]), (True, 4 << 20))
        r2 = self.call("pkg-put %s govless-xui.tar.gz %d" % (self.IID, 4 << 20), blob[4 << 20:])
        self.assertEqual((r2["ok"], r2["have"]), (True, len(blob)))
        with open(self.R + agent.PKG + "/" + self.IID + "/govless-xui.tar.gz", "rb") as f:
            self.assertEqual(f.read(), blob)


class FlowTransferAndAdaptivePollTest(FlowCase):
    """Items 3a & 4a: flow.transfer chunk negotiation + flow.wait/legs_each fast-start adaptive polling."""

    def _run_transfer_with_begin_chunk(self, advertised_chunk, file_size=(5 << 20)):
        iid = "1122334455667788"
        pdir = store.pkg_dir(iid)
        os.makedirs(pdir, 0o700, exist_ok=True)
        blob = b"Z" * file_size
        with open(os.path.join(pdir, "govless-xui.tar.gz"), "wb") as f:
            f.write(blob)
        manifest = {"arch": "amd64", "contract": 1, "created": 1, "iid": iid,
                    "components": [{"commit": "1" * 40, "file": "govless-xui.tar.gz", "name": "govless-xui",
                                    "ref": "main", "sha256": hashlib.sha256(blob).hexdigest(),
                                    "size": file_size, "version": "1.0"}]}
        with open(os.path.join(pdir, "manifest.json"), "wb") as f:
            f.write(kik.canon(manifest))
        store.save_task({"schema": 1, "iid": iid, "nid": "n-11223344", "step": "transfer", "created": 1})

        put_sizes = []
        have = [0]

        def fake_call(sess, action, args=(), stdin=b"", **kw):
            if action == "pkg-begin":
                res = {"ok": True, "code": "OK",
                       "files": [{"file": "govless-xui.tar.gz", "size": file_size, "have": have[0]}]}
                if advertised_chunk is not None:
                    res["chunk"] = advertised_chunk
                return res
            if action == "pkg-put":
                put_sizes.append(len(stdin))
                have[0] += len(stdin)
                return {"ok": True, "code": "OK", "have": have[0]}
            if action == "pkg-verify":
                return {"ok": True, "code": "OK"}
            raise AssertionError("unexpected action %s" % action)

        with mock.patch.object(flow, "agent_call", side_effect=fake_call):
            flow.transfer(object(), {"iid": iid})
        return put_sizes

    def test_transfer_uses_4mib_when_negotiated_and_1mib_for_legacy_or_bad_values(self):
        # Fresh agent advertising 4 MiB -> 2 chunks (4 MiB + 1 MiB)
        self.assertEqual(self._run_transfer_with_begin_chunk(4 << 20), [4 << 20, 1 << 20])
        # Legacy agent omitting chunk -> 5 chunks of 1 MiB
        self.assertEqual(self._run_transfer_with_begin_chunk(None), [1 << 20] * 5)
        # Mid-size advertised 2 MiB -> 2 MiB + 2 MiB + 1 MiB
        self.assertEqual(self._run_transfer_with_begin_chunk(2 << 20), [2 << 20, 2 << 20, 1 << 20])
        # Adversarial / invalid values safely clamp to 1 MiB default
        for bad in (0, -1, 1, 512, True, False, "4194304", 1 << 30):
            self.assertEqual(self._run_transfer_with_begin_chunk(bad, file_size=2 << 20),
                             [1 << 20, 1 << 20], "bad=%r" % (bad,))

    def test_adaptive_fast_start_polling_for_real_sleep_and_preserved_for_mocked_sleep(self):
        # 1) Real run (_sleep is time.sleep): wait() sleeps 1.5 -> 2.5 -> 5.0 -> 5.0 (and POLL on SSH error)
        slept = []
        states = iter([
            {"ok": True, "state": "running"},
            {"ok": True, "state": "running"},
            sshc.SshError("E_SSH_CONNECT"),
            {"ok": True, "state": "running"},
            {"ok": True, "state": "running"},
            {"ok": True, "state": "done"},
        ])

        def fake_status(sess, action, args=(), **kw):
            v = next(states)
            if isinstance(v, Exception):
                raise v
            return v

        def spy_sleep(s):
            slept.append(s)

        task = {"iid": "1122334455667788", "wait_since": int(self.clock[0])}
        with mock.patch("time.sleep", spy_sleep), mock.patch.object(flow, "_sleep", spy_sleep), \
                mock.patch.object(flow, "agent_call", side_effect=fake_status):
            self.assertEqual(flow.wait(object(), task), "done")
        # 2 running polls (1.5, 2.5), 1 SSH error (5), 2 running polls (5.0, 5.0)
        self.assertEqual(slept, [1.5, 2.5, flow.POLL, 5.0, flow.POLL])

        # 2) Real run (_sleep is time.sleep): legs_each() sleeps 1.5 -> 2.5 -> 5.0 -> 5.0 -> 5.0 across 6 rounds
        slept.clear()
        with mock.patch("time.sleep", spy_sleep), mock.patch.object(flow, "_sleep", spy_sleep), \
                mock.patch.object(flow.HOOKS, "legs", return_value={"e1": None}):
            flow.legs_each([{"id": "e1"}], rounds=6)
        self.assertEqual(slept, [1.5, 2.5, 5.0, flow.POLL, flow.POLL])

        # 3) Mocked _sleep (_sleep is NOT time.sleep, as in existing tests): preserves flow.POLL everywhere
        slept.clear()
        with mock.patch.object(flow, "_sleep", spy_sleep), \
                mock.patch.object(flow.HOOKS, "legs", return_value={"e1": None}):
            flow.legs_each([{"id": "e1"}], rounds=4)
        self.assertEqual(slept, [flow.POLL, flow.POLL, flow.POLL])


@unittest.skipUnless(HAS_NODE, "node is required")
class FrontendOptimizationAndNitpickTest(unittest.TestCase):
    """Items 4b & 5: adaptive pollNode (1200ms/2000ms) + mobile node rows live lookup under STILL."""

    def test_poll_node_uses_1200ms_while_running_and_2000ms_when_settling_or_errored(self):
        with open(os.path.join(STATIC, "pages", "nodes.js"), encoding="utf-8") as f:
            src = f.read()
        fn = jsparts.function(src, "pollNode")
        script = r"""
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const t = (k) => k;
const NODE_SETTLE_MS = 180000;
const delays = [];
globalThis.setTimeout = (fn, ms) => { delays.push(ms); setImmediate(fn); return delays.length; };
const draw = () => {};
const exitsOf = () => [{ id: "e1", up: false, st: "check" }];
const stillChecking = () => true;
const H = { loadExits: () => Promise.resolve() };
let step = 0;
const responses = [
  { nodes: [{ id: "n-1", step: "transfer", state: "transfer", running: true, exits: [], products: [], ring: { stage: 2, stage_part: 0.5, error: false, fact: "" } }] },
  { nodes: [{ id: "n-1", step: "wait", state: "installing", running: true, exits: [], products: [], ring: { stage: 3, stage_part: 0.5, error: false, fact: "" } }] },
  { nodes: [{ id: "n-1", step: "done", state: "ready", running: false, exits: [{ id: "e1" }], products: [], ring: { stage: 5, stage_part: 1, error: false, fact: "" } }] },
  new Error("net"),
];
const N = {
  list: () => {
    const r = responses[step++];
    if (!r) { W.d.box.isConnected = false; return Promise.resolve({ nodes: [] }); }
    return r instanceof Error ? Promise.reject(r) : Promise.resolve(r);
  },
};
const W = { seq: 1, nodeId: "n-1", host: "192.0.2.10", st: { step: "started", node: "n-1" }, d: { box: { isConnected: true } } };
%s
(async () => {
  await pollNode(W);
  console.log(JSON.stringify(delays));
})();
""" % fn
        self.assertEqual(_run_node(script), [1200, 1200, 2000, 2000])

    def test_app_js_mobile_node_rows_resolve_live_node_under_still(self):
        """Wave 2 Nitpick #3 (#49): Mobile node row onClick handlers resolve live node from nodesData()."""
        with open(os.path.join(STATIC, "app.js"), encoding="utf-8") as f:
            app = f.read()
        # Extract exitsMobileSection block (or surrounding mobile node rows block)
        m = re.search(
            r"        // W4 урезанный: выходы ноды — одной строкой ноды.*?      if \(part === \"keys\" && v\.subs\.length\)",
            app,
            re.S,
        )
        self.assertIsNotNone(m, "mobile node row block not found in app.js")
        block = m.group(0).rsplit('      if (part === "keys" && v.subs.length)', 1)[0]
        # Run the extracted snippet inside a matching outer if-block
        runner_js = r"""
const el = (tag, attrs, ...kids) => ({ tag, attrs, kids });
const txt = (s) => ({ txt: s });
const t = (k) => k, tn = (k, n) => k + ":" + n;
const U = {
  chip: (x) => ({ chip: x, classList: { add() {} } }),
  btn: (label, kind, fn) => ({ btn: label, fn }),
  btns: (xs) => ({ btns: xs.filter(Boolean) }),
  empty: () => ({}),
};
const K = {
  mrow: (o) => o,
  mlist: (xs) => xs,
  msec: (title, list) => ({ title, list }),
  mst: (w, tone) => ({ w, tone }),
};
const countryBadge = () => null;
const exM = (r) => r;
const exNodeSt = () => ({ dot: "on", w: "ok", full: "all ok" });
const exHeldSt = () => ({ dot: "", w: "go", full: "going" });
const ndShown = (n) => n.name || n.host;
const ndTagsShown = (n) => n.tags || [];
const ndTitle = (id) => id;
const ndBad = () => false;
const ndGoing = () => false;
const ndDeleting = () => false;
const ndCanProbe = () => true;
const ndCanAdd = () => true;
const ndLabelable = () => true;
const ndOp = () => "install";
const exTagNow = () => "";
const ruRow = null;
const out = [];
let DATA = {
  nodes: [
    { id: "n-1", host: "192.0.2.1", name: "OldName", tags: ["old"], running: false, products: [], text: "ready" },
    { id: "n-2", host: "192.0.2.2", name: "HeldOld", tags: [], running: true, products: [], text: "installing" },
  ],
};
const nodesData = () => DATA;
const exHeldShown = () => [DATA.nodes[1]];
const calls = [];
let lastBottom = null;
const openBottom = (cfg) => { lastBottom = cfg; return { close() {} }; };
const ndIpCheck = (n) => calls.push(["ip", n.name]);
const ndExitAdd = (n) => calls.push(["add", n.name]);
const ndRename = (n) => calls.push(["rename", n.name]);
const ndTags = (n) => calls.push(["tags", n.name]);
const ndRetry = (n) => calls.push(["retry", n.name]);
const ndDel = (n) => calls.push(["del", n.name]);
const ndHdrOpen = (o) => calls.push(["hdr", o.n.name]);
const nodeSheet = (n) => calls.push(["sheet", n.name]);

const rows = [{ id: "e-1", node: { id: "n-1", host: "192.0.2.1", name: "OldName", tags: ["old"] } }];
const v = { rows, q: "", subs: [] };
const part = "keys";
if (true) {
%s
// Now simulate STILL: rows stay rendered with old closures while nodesData() refreshes to v2!
DATA = {
  nodes: [
    { id: "n-1", host: "192.0.2.1", name: "FreshName", tags: ["fresh"], running: false, products: [], text: "ready" },
    { id: "n-2", host: "192.0.2.2", name: "HeldFresh", tags: [], running: true, products: [], text: "installing" },
  ],
};
const mainSec = out[0];
const keysSec = out[out.length - 1];
// 1) Click main mobile node row -> bottom sheet opens with FreshName
mainSec.list[0].onClick();
const sheetTitle = lastBottom.title;
const sheetSub = lastBottom.sub;
// Update again while bottom sheet is open -> action buttons resolve v3!
DATA.nodes[0] = { id: "n-1", host: "192.0.2.1", name: "LiveV3", tags: ["v3"], running: false, products: [], text: "ready" };
for (const btn of lastBottom.blocks[1].btns) btn.fn();
// 2) Click held mobile node row -> ndHdrOpen gets HeldFresh
mainSec.list[1].onClick();
// 3) Click keys-tab mobile node row -> nodeSheet gets LiveV3
keysSec.list[0].onClick();
console.log(JSON.stringify({ sheetTitle, sheetSub, calls }));
""" % block
        res = _run_node(runner_js)
        self.assertEqual(res["sheetTitle"], "FreshName")
        self.assertIn("fresh", res["sheetSub"])
        self.assertEqual(res["calls"], [
            ["ip", "LiveV3"],
            ["add", "LiveV3"],
            ["rename", "LiveV3"],
            ["tags", "LiveV3"],
            ["retry", "LiveV3"],
            ["del", "LiveV3"],
            ["hdr", "HeldFresh"],
            ["sheet", "LiveV3"],
        ])


class ScriptsArgvLimitRegressionTest(AgentCase):
    """STAND-B2: Enforce Linux MAX_ARG_STRLEN (128 KiB) headroom (< 64 KiB per argv) across scripts.py."""

    ARG_LIMIT = 65536
    NID = "n-0123abcd"
    IID = "7f3a9c21d4e85b60"
    FP = "SHA256:" + "A" * 43

    def _make_python3_argcap_path(self):
        """Return (wrapped_path, calls_jsonl_path) where ``python3`` asserts every argv element is < 64 KiB."""
        wrap_dir = tempfile.mkdtemp(prefix="k3-argcap-")
        self.addCleanup(shutil.rmtree, wrap_dir, True)
        log_path = os.path.join(wrap_dir, "py-calls.jsonl")
        checker_path = os.path.join(wrap_dir, "check_argv.py")
        checker_src = (
            "import json, os, sys\n"
            "real_py = %r\n"
            "log_path = %r\n"
            "limit = %d\n"
            "args = sys.argv[1:]\n"
            "lens = [len(a.encode('utf-8')) for a in [real_py] + args]\n"
            "max_len = max(lens) if lens else 0\n"
            "with open(log_path, 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps({'argv_head': [a[:64] for a in args], 'max_len': max_len}) + '\\n')\n"
            "if max_len >= limit:\n"
            "    sys.stderr.write('E2BIG_GUARD: arg length %%d >= %%d\\n' %% (max_len, limit))\n"
            "    sys.exit(126)\n"
            "os.execv(real_py, [real_py] + args)\n"
        ) % (sys.executable, log_path, self.ARG_LIMIT)
        with open(checker_path, "w", encoding="utf-8") as f:
            f.write(checker_src)
        wrapper_path = os.path.join(wrap_dir, "python3")
        nw._exe(
            wrapper_path,
            "#!/bin/sh\nexec %s %s \"$@\"\n" % (shlex.quote(sys.executable), shlex.quote(checker_path)),
        )
        return wrap_dir + ":" + self.w.path, log_path

    def _read_calls(self, log_path):
        if not os.path.exists(log_path):
            return []
        with open(log_path, encoding="utf-8") as f:
            return [json.loads(ln) for ln in f.read().splitlines() if ln.strip()]

    def test_argcap_wrapper_rejects_oversized_argv(self):
        """Sanity check: the python3 wrapper itself fails with exit 126 when any arg >= 64 KiB."""
        wrapped_path, _log_path = self._make_python3_argcap_path()
        p = subprocess.run(
            ["/bin/bash", "-c", 'python3 -I -c "$1"', "_", "# " + ("x" * self.ARG_LIMIT)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": wrapped_path, "LANG": "C"},
            timeout=30,
        )
        self.assertEqual(p.returncode, 126)
        self.assertIn("E2BIG_GUARD", p.stderr.decode("utf-8", "replace"))

    def test_probe_streams_agent_via_stdin_for_real_and_padded_sources(self):
        """scripts.probe() runs full >138 KiB agent_source() and >290 KiB padded source with < 64 KiB argv."""
        real_src = scripts.agent_source()
        sandbox_src = self.w.agent_source()
        self.assertGreater(len(real_src), 131072, "agent.py is already > Linux MAX_ARG_STRLEN")
        self.assertGreater(len(sandbox_src), 131072)

        padded_sandbox_src = sandbox_src + b"\n# " + (b"x" * 160000)
        padded_real_src = real_src + b"\n# " + (b"x" * 160000)
        self.assertGreater(len(padded_sandbox_src), 290000)
        self.assertGreater(len(padded_real_src), 290000)

        # Clean node state for sandbox probe
        shutil.rmtree(self.R + "/etc/kaskad-node", ignore_errors=True)
        shutil.rmtree(self.R + "/home/kaskad", ignore_errors=True)

        for label, src, expect_ok in (
            ("sandbox_agent_source", sandbox_src, True),
            ("sandbox_agent_source_290k", padded_sandbox_src, True),
            ("real_agent_source", real_src, os.geteuid() == 0),
            ("real_agent_source_290k", padded_real_src, os.geteuid() == 0),
        ):
            with self.subTest(label=label, size=len(src)):
                wrapped_path, log_path = self._make_python3_argcap_path()
                script_text = scripts.probe(src, root=self.R, path=wrapped_path)
                # Must stay pure ASCII, pass bash -n, and stream via heredoc pipe (not -c "$SRC")
                script_bytes = script_text.encode("ascii")
                chk = subprocess.run(["/bin/bash", "-n"], input=script_bytes,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
                self.assertEqual(chk.returncode, 0, chk.stderr.decode("utf-8", "replace"))
                self.assertNotIn('python3 -I -c "$SRC"', script_text)
                self.assertIn("base64 -d <<'%s' | python3 -I - probe\n" % scripts.EOF_MARK, script_text)
                self.assertTrue(script_text.endswith("\n%s\n" % scripts.EOF_MARK))

                p = subprocess.run(
                    ["/bin/bash", "-s"],
                    input=script_bytes,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env={"PATH": wrapped_path, "LANG": "C"},
                    timeout=60,
                )
                stderr_txt = p.stderr.decode("utf-8", "replace")
                self.assertNotIn("Argument list too long", stderr_txt)
                self.assertNotIn("E2BIG_GUARD", stderr_txt)

                lines = [ln for ln in p.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
                self.assertGreaterEqual(len(lines), 2, "stdout=%r stderr=%r" % (lines, stderr_txt))
                self.assertTrue(lines[0].startswith("KASKAD-WHO "), lines[0])
                doc = json.loads(lines[-1])
                if expect_ok:
                    self.assertEqual(p.returncode, 0, stderr_txt)
                    self.assertEqual((doc["ok"], doc["code"]), (True, "OK"))
                    self.assertIsNone(doc["agent"])
                    if label.startswith("sandbox_agent_source"):
                        self.assertEqual(doc["node"]["os"], "ubuntu-24.04")
                    else:
                        self.assertIsInstance(doc["node"]["os"], str)
                        self.assertTrue(bool(doc["node"]["os"]))
                else:
                    self.assertEqual((doc["ok"], doc["code"]), (False, "E_NOT_ALLOWED"))

                calls = self._read_calls(log_path)
                self.assertGreaterEqual(len(calls), 2, "expected _who and probe python3 calls")
                self.assertIn(["-I", "-", "probe"], [c["argv_head"] for c in calls])
                for c in calls:
                    self.assertLess(c["max_len"], self.ARG_LIMIT, c)

    def test_all_scripts_generators_stay_well_below_linux_arg_limit(self):
        """Audit every scripts.py generator (probe, check, setup, tail, commit, undo) statically & at runtime."""
        full_src = self.w.agent_source()
        self.assertGreater(len(full_src), 131072)
        large_installer = (
            "#!/bin/bash\n"
            "# " + ("y" * 160000) + "\n"
            'printf \'{"code":"OK","ok":true}\\n\'\n'
        ).encode("ascii")
        sample_key = "KIK1.eyJ0IjoxfQ.0123456789abcdef"

        # Clean node state before running setup -> commit -> tail -> undo
        shutil.rmtree(self.R + "/etc/kaskad-node", ignore_errors=True)
        shutil.rmtree(self.R + "/home/kaskad", ignore_errors=True)
        os.makedirs(self.R + "/root/.ssh", exist_ok=True)
        with open(self.R + "/root/.ssh/authorized_keys", "w", encoding="utf-8") as f:
            f.write("ssh-ed25519 AAAAmine me@laptop\nrestrict %s kaskad-setup:%s\n" % (nw.PUBKEY, self.IID))

        wrapped_path, log_path = self._make_python3_argcap_path()
        generated = [
            ("probe", scripts.probe(full_src, root=self.R, path=wrapped_path)),
            ("check", scripts.check(self.IID, large_installer, sample_key, root=self.R, path=wrapped_path)),
            ("setup", scripts.setup(self.NID, self.IID, nw.PUBKEY, full_src, self.FP, 1794312600,
                                    take=False, root=self.R, path=wrapped_path)),
            ("tail", scripts.tail(self.IID, root=self.R, path=wrapped_path)),
            ("commit", scripts.commit(self.NID, root=self.R, path=wrapped_path)),
            ("undo", scripts.undo(self.NID, root=self.R, path=wrapped_path)),
        ]

        # Static audit: bash -n syntax and no command-substitution base64 heredoc >= 64 KiB
        sub_b64_re = re.compile(
            r"\$\(base64 -d <<'%s'\n(.*?)\n%s\n\)" % (re.escape(scripts.EOF_MARK), re.escape(scripts.EOF_MARK)),
            re.S,
        )
        for name, text in generated:
            with self.subTest(static=name):
                chk = subprocess.run(["/bin/bash", "-n"], input=text.encode("ascii"),
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
                self.assertEqual(chk.returncode, 0, chk.stderr.decode("utf-8", "replace"))
                for m in sub_b64_re.finditer(text):
                    decoded = base64.b64decode("".join(m.group(1).split()))
                    self.assertLess(len(decoded), self.ARG_LIMIT,
                                    "%s decodes %d B into a shell variable" % (name, len(decoded)))
                for line in text.splitlines():
                    if "python3" in line and " -c " in line:
                        self.assertLess(len(line.encode("utf-8")), self.ARG_LIMIT, name)

        # Runtime audit: execute every generator through /bin/bash -s under the <64 KiB python3 wrapper
        for name, text in generated:
            with self.subTest(runtime=name):
                p = subprocess.run(
                    ["/bin/bash", "-s"],
                    input=text.encode("ascii"),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env={"PATH": wrapped_path, "LANG": "C"},
                    timeout=60,
                )
                stderr_txt = p.stderr.decode("utf-8", "replace")
                self.assertEqual(p.returncode, 0, "%s failed: %s" % (name, stderr_txt))
                self.assertNotIn("E2BIG_GUARD", stderr_txt)
                lines = [ln for ln in p.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
                self.assertTrue(lines, "%s produced no stdout" % name)
                doc = json.loads(lines[-1])
                self.assertEqual((doc["ok"], doc["code"]), (True, "OK"), "%s: %r" % (name, doc))

        calls = self._read_calls(log_path)
        self.assertGreaterEqual(len(calls), 5, "expected python3 invocations from probe/setup/tail/undo")
        for c in calls:
            self.assertLess(c["max_len"], self.ARG_LIMIT, c)


if __name__ == "__main__":
    unittest.main()
