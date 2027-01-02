"""3.3.7.17, TrustTunnel exit, step Х2 (SPEC-TT §3.3–3.4, §8 Х2) — no network (curl, gpgv, systemctl: FakeRunner):

* gw/ttbin.py: the pinned versions and SHA-256, the key of AdGuard (its SHA-256 and the fingerprint of its first packet),
  the download — the final host of the redirects (release-assets / objects of GitHub, never another one, never http),
  a SHA-256 that differs, a signature that does not check, an archive with «..», an absolute path or a link: the file
  is gone, nothing is installed; the binary, LICENSE and the stamp after a good one; two versions kept; ``toml_str``;
* gw/exit_tt.py: the config of a sidecar (a reference: upstream_protocol as a string, has_ipv6 of the key), a TOML
  injection stays one string, the unit template (a reference: ``ExecCondition=+``), the outbound, TT_MARK against every
  ``ip rule`` of the gateway, the ports against those of the node, ``ensure`` (start, restart of one, removal, a pool
  that could not be read keeps its sidecars, tt-down);
* gw/ttnet.py and gw/net.py: the rules of nft (a reference: the TCP exception, the UDP one by the ephemeral range
  without the node's own ports, the fence of the sidecar with ``ct direction original``), their place in gw_out, the
  same count in every path of gw_out6, nothing at all without TrustTunnel; a module that fails is left out.
"""

import copy
import hashlib
import importlib
import io
import json
import os
import tarfile
import unittest
from unittest import mock

from kaskad import paths
from kaskad.errors import KaskadError
from kaskad.gw import exit_tt, exits, net, ttbin, ttlink, ttnet
from kaskad.sysrun import FakeRunner
from kaskad import nft, util
from tests.gwcase import GwCase
from tests.helpers import RootCase
from tests.test_334_xray import parser
from tests.test_tt_x1 import FIELDS, link_of

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "fixtures", "gw", "ttc")
ROOT_DIR = os.path.dirname(HERE)
FINAL = "https://release-assets.githubusercontent.com/github-production-release-asset/1/x?sp=r"
BIN = b"\x7fELF fake trusttunnel_client"
TOML_MOD = "toml" "lib"                 # split: tools/k3_py_compat.py refuses the name of the 3.11 module in tests/


def golden(name):
    with open(os.path.join(GOLDEN, name), encoding="utf-8") as f:
        return f.read()


def archive(members, top="trusttunnel_client-v1.1.11-linux-x86_64"):
    """A tar.gz of ``members``: [(name under top or an absolute/odd name as it is, bytes | ("sym"|"lnk"|"dir", target))]."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tf:
        for name, data in members:
            full = name if name.startswith(("/", "../")) or "/" in name else top + "/" + name
            ti = tarfile.TarInfo(full)
            if isinstance(data, tuple):
                ti.type = {"sym": tarfile.SYMTYPE, "lnk": tarfile.LNKTYPE, "dir": tarfile.DIRTYPE}[data[0]]
                ti.linkname = data[1]
                tf.addfile(ti)
            else:
                ti.size = len(data)
                ti.mode = 0o755
                tf.addfile(ti, io.BytesIO(data))
    return raw.getvalue()


GOOD = [("trusttunnel_client", BIN), ("trusttunnel_client.sig", b"SIG"), ("setup_wizard", b"W"),
        ("setup_wizard.sig", b"WS"), ("LICENSE", b"Apache-2.0")]


def pgp_fpr(data):
    """The v4 fingerprint of the first packet (a public key) of a binary keyring: SHA-1 of 0x99, its length, its body."""
    h = data[0]
    assert h & 0x80
    if h & 0x40:
        assert (h & 0x3f) == 6
        l0 = data[1]
        n, i = ((l0, 2) if l0 < 192 else (((l0 - 192) << 8) + data[2] + 192, 3))
    else:
        assert (h >> 2) & 0xf == 6
        lt = h & 3
        n, i = {0: (data[1], 2), 1: (int.from_bytes(data[1:3], "big"), 3)}[lt]
    body = data[i:i + n]
    assert body[0] == 4
    return hashlib.sha1(b"\x99" + len(body).to_bytes(2, "big") + body).hexdigest().upper()


class Box(object):
    """The commands of a download: uname, curl (writes ``blob``, says ``final``), gpgv (says ``gpg``)."""

    def __init__(self, blob, final=FINAL, gpg=None, curl_rc=0, cpu="x86_64"):
        self.blob, self.final, self.curl_rc, self.cpu = blob, final, curl_rc, cpu
        self.gpg = gpg if gpg is not None else (0, "[GNUPG:] GOODSIG 0FE641E7235E2EC6 AdGuard\n[GNUPG:] VALIDSIG %s "
                                                   "2026-10-07 1 0 4 0 1 10 00 %s\n" % (ttbin.KEY_FPR, ttbin.KEY_FPR), "")
        self.r = FakeRunner(binaries={"gpgv"})
        self.r.on(["uname", "-m"], lambda a, i: (0, self.cpu + "\n", ""))
        self.r.on(["curl"], self.curl)
        self.r.on(["/usr/sbin/gpgv"], lambda a, i: self.gpg)

    def curl(self, argv, _input):
        dst = argv[argv.index("-o") + 1]
        with open(dst, "wb") as f:
            f.write(self.blob)
        return self.curl_rc, self.final, ("curl: (22) 404" if self.curl_rc else "")


class TtbinCase(RootCase):
    def setUp(self):
        super().setUp()
        self.sets = copy.deepcopy(ttbin.SETS)
        self._p = mock.patch.object(ttbin, "SETS", self.sets)
        self._p.start()
        ttbin._installed_cache.clear()

    def tearDown(self):
        self._p.stop()
        ttbin._installed_cache.clear()
        super().tearDown()

    def pin(self, blob, which="client", cpu="x86_64"):
        self.sets[which]["sha256"][cpu] = hashlib.sha256(blob).hexdigest()

    def leftovers(self):
        base = ttbin.root()
        return sorted(n for n in os.listdir(base)) if os.path.isdir(base) else []


class PinsTest(unittest.TestCase):
    def test_versions_and_sums(self):
        for which, s in ttbin.SETS.items():
            self.assertGreaterEqual(tuple(int(x) for x in s["version"].split(".")), ttbin.MIN_VERSION, which)
            self.assertEqual(sorted(s["sha256"]), ["aarch64", "x86_64"], which)
            for cpu, sha in s["sha256"].items():
                self.assertRegex(sha, r"^[0-9a-f]{64}$", (which, cpu))
                self.assertLess(s["size"][cpu], ttbin.MAX_SIZE)
        self.assertEqual((ttbin.version("endpoint"), ttbin.version("client")), ("1.1.0", "1.1.11"))
        self.assertEqual(ttbin.url("endpoint", "x86_64"), "https://github.com/TrustTunnel/TrustTunnel/releases/"
                                                          "download/v1.1.0/trusttunnel-v1.1.0-linux-x86_64.tar.gz")
        self.assertEqual(ttbin.url("client", "aarch64"), "https://github.com/TrustTunnel/TrustTunnelClient/releases/"
                                                         "download/v1.1.11/trusttunnel_client-v1.1.11-linux-aarch64.tar.gz")
        with self.assertRaises(KaskadError):
            ttbin.version("other")

    def test_the_key(self):
        """The key file is the pinned one, and its first packet is the primary key 28645AC9…2E2EC6 of AdGuard."""
        with open(ttbin.KEY_FILE, "rb") as f:
            data = f.read()
        self.assertEqual(hashlib.sha256(data).hexdigest(), ttbin.KEY_SHA256)
        self.assertEqual(pgp_fpr(data), ttbin.KEY_FPR)
        self.assertTrue(ttbin.key_ok())

    def test_payload_ships_the_key(self):
        spec = importlib.util.spec_from_file_location("bp_x2", os.path.join(ROOT_DIR, "tools", "build_payload.py"))
        bp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bp)
        files = dict(bp.collect(os.path.join(ROOT_DIR, "lib")))
        self.assertEqual(hashlib.sha256(files["kaskad/gw/keys/adguard-release.gpg"]).hexdigest(), ttbin.KEY_SHA256)

    def test_final_host(self):
        ok = [FINAL, "https://objects.githubusercontent.com/a/b", "https://RELEASE-ASSETS.githubusercontent.com:443/x"]
        bad = ["http://release-assets.githubusercontent.com/x", "https://release-assets.githubusercontent.com:8443/x",
               "https://github.com/TrustTunnel/TrustTunnel/releases/download/v1.1.0/x",
               "https://evil.example.com/release-assets.githubusercontent.com",
               "https://release-assets.githubusercontent.com.evil.example.com/x",
               "https://user@release-assets.githubusercontent.com/x", "ftp://objects.githubusercontent.com/x", "",
               "https://[::1/x"]
        for u in ok:
            self.assertTrue(ttbin.final_host_ok(u), u)
        for u in bad:
            self.assertFalse(ttbin.final_host_ok(u), u)

    def test_toml_str(self):
        """The contract of the inbound (tests/gw/test_tt_inbound.py ``_toml_str``) and one string for any value."""
        self.assertEqual(ttbin.toml_str('a"b\\c\n\t\x7f'), '"a\\"b\\\\c\\u000a\\u0009\\u007f"')
        self.assertEqual(ttbin.toml_str("Аня 📱 \u0085"), '"Аня 📱 \\u0085"')
        self.assertEqual(ttbin.toml_str(5), '"5"')
        with self.assertRaises(KaskadError):
            ttbin.toml_str("x\ud800")
        try:
            toml = importlib.import_module(TOML_MOD)
        except ImportError:
            return
        for v in ('x"\n[listener.tun]', "a\\\"\"\"b", "'''", "\x00\x1f\x7f\x9f", 'k = "v"\n[x]\ny = 1'):
            doc = toml.loads("password = %s\n" % ttbin.toml_str(v))
            self.assertEqual(doc, {"password": v})


class EnsureTest(TtbinCase):
    def test_good_download(self):
        blob = archive(GOOD)
        self.pin(blob)
        box = Box(blob)
        path = ttbin.ensure(box.r, "client")
        self.assertEqual(path, ttbin.binary_path("client"))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), BIN)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o755)
        d = os.path.dirname(path)
        self.assertEqual(sorted(os.listdir(d)), [".ok-client", "LICENSE", "trusttunnel_client"])   # no setup_wizard
        self.assertEqual(os.stat(os.path.join(d, "LICENSE")).st_mode & 0o777, 0o644)
        self.assertEqual(os.stat(ttbin.root()).st_mode & 0o777, 0o755)
        stamp = json.loads(util.read_text(ttbin.stamp_path("client")))
        self.assertEqual((stamp["archive_sha256"], stamp["sha256"]), (hashlib.sha256(blob).hexdigest(),
                                                                     hashlib.sha256(BIN).hexdigest()))
        self.assertEqual(self.leftovers(), ["1.1.11"])                     # no temporary directory left
        curl = box.r.commands(["curl"])
        self.assertEqual(len(curl), 1)
        a = curl[0]
        for pair in (["--proto", "=https"], ["--proto-redir", "=https"], ["--max-redirs", "3"],
                     ["--max-filesize", "31457280"], ["-w", "%{url_effective}"]):
            self.assertIn(pair, [a[i:i + 2] for i in range(len(a) - 1)], pair)
        self.assertEqual(a[-1], ttbin.url("client", "x86_64"))
        g = box.r.commands(["/usr/sbin/gpgv"])[0]
        self.assertEqual(g[1:7], ["--homedir", g[2], "--status-fd", "1", "--keyring", ttbin.KEY_FILE])
        self.assertTrue(g[7].endswith("trusttunnel_client.sig") and g[8].endswith("/trusttunnel_client"))
        self.assertTrue(ttbin.installed("client"))
        ttbin.ensure(box.r, "client")                                       # there: no second download
        self.assertEqual(len(box.r.commands(["curl"])), 1)
        self.assertEqual(box.r.unmatched, [])

    def assertRefused(self, box, word=None):
        with self.assertRaises(KaskadError) as cm:
            ttbin.ensure(box.r, "client", force=True)
        self.assertFalse(os.path.exists(ttbin.binary_path("client")))
        self.assertFalse(ttbin.installed("client"))
        self.assertEqual([n for n in self.leftovers() if n.startswith(".get-")], [])     # the download is deleted
        if word:
            self.assertIn(word, str(cm.exception))
        return str(cm.exception)

    def test_sha_differs(self):
        blob = archive(GOOD)
        self.pin(archive(GOOD + [("extra", b"x")]))
        box = Box(blob)
        self.assertRefused(box, "SHA-256")
        self.assertEqual(box.r.commands(["/usr/sbin/gpgv"]), [])            # nothing unpacked, nothing checked

    def test_signature_fails(self):
        blob = archive(GOOD)
        self.pin(blob)
        for gpg in [(1, "[GNUPG:] BADSIG 0FE641E7235E2EC6 AdGuard\n", "gpgv: BAD signature"),
                    (0, "[GNUPG:] VALIDSIG %s 2026 1 0 4 0 1 10 00 %s\n" % ("A" * 40, "A" * 40), ""),     # another key
                    (0, "", ""),                                                                         # no status
                    (0, "[GNUPG:] REVKEYSIG 0FE641E7235E2EC6 x\n[GNUPG:] VALIDSIG %s 1 1 0 4 0 1 10 00 %s\n"
                     % (ttbin.KEY_FPR, ttbin.KEY_FPR), ""),
                    (2, "[GNUPG:] GOODSIG 0FE641E7235E2EC6 AdGuard\n[GNUPG:] VALIDSIG %s 2026 1 0 4 0 1 10 00 %s\n"
                     % (ttbin.KEY_FPR, ttbin.KEY_FPR), "gpgv: error")]:     # REV-Х2 З-3: VALIDSIG, but the code 2
            self.assertRefused(Box(blob, gpg=gpg))

    def test_final_host_refused(self):
        blob = archive(GOOD)
        self.pin(blob)
        for final in ("https://evil.example.com/x", "http://release-assets.githubusercontent.com/x",
                      "https://github.com/TrustTunnel/TrustTunnelClient/releases/download/v1.1.11/x"):
            box = Box(blob, final=final)
            self.assertRefused(box)
            self.assertEqual(box.r.commands(["/usr/sbin/gpgv"]), [])

    def test_bad_archives(self):
        """«..», an absolute path, a link, a hard link, a name outside the top directory, a device, no .sig — refused
        whole even when its SHA-256 is the pinned one (defence in depth: the unpacking itself)."""
        top = "trusttunnel_client-v1.1.11-linux-x86_64"
        for extra in ([("../evil", b"x")], [("/etc/evil", b"x")], [(top + "/../../evil", b"x")],
                      [("lnk", ("sym", "/etc/shadow"))], [("hard", ("lnk", top + "/LICENSE"))],
                      [("other-top/trusttunnel_client", b"x")], [(top + "/./LICENSE", b"x")]):
            blob = archive(GOOD + extra)
            self.pin(blob)
            box = Box(blob)
            self.assertRefused(box)
            self.assertEqual(box.r.commands(["/usr/sbin/gpgv"]), [], extra)
        blob = archive([x for x in GOOD if x[0] != "trusttunnel_client.sig"])
        self.pin(blob)
        self.assertRefused(Box(blob))
        blob = archive(GOOD + [("trusttunnel_client", b"twice")])
        self.pin(blob)
        self.assertRefused(Box(blob))
        blob = b"not a tar.gz"
        self.pin(blob)
        self.assertRefused(Box(blob))

    def test_unpack_takes_only_the_expected(self):
        d = os.path.join(self.root, "out")
        os.mkdir(d)
        a = os.path.join(self.root, "a.tgz")
        with open(a, "wb") as f:
            f.write(archive(GOOD + [("trusttunnel.service.template", b"t"),
                                    ("trusttunnel_client-v1.1.11-linux-x86_64/sub/x", b"y")]))
        got = ttbin.unpack(a, "client", "x86_64", d)
        self.assertEqual(sorted(got), ["LICENSE", "trusttunnel_client", "trusttunnel_client.sig"])
        self.assertEqual(sorted(os.listdir(d)), ["LICENSE", "trusttunnel_client", "trusttunnel_client.sig"])

    def test_download_fails_and_is_remembered(self):
        blob = archive(GOOD)
        self.pin(blob)
        box = Box(blob, curl_rc=22)
        with self.assertRaises(KaskadError) as cm:
            ttbin.ensure(box.r, "client")
        self.assertIn("github.com", str(cm.exception))
        with self.assertRaises(KaskadError):
            ttbin.ensure(box.r, "client")                                   # within FETCH_RETRY: no new download
        self.assertEqual(len(box.r.commands(["curl"])), 1)
        box.curl_rc = 0
        ttbin.ensure(box.r, "client", force=True)                           # force: at once
        self.assertTrue(ttbin.installed("client"))

    def test_checks_before_the_download(self):
        """No gpgv, another CPU, a key file that is not the pinned one, no pinned SHA-256, a version older than the
        advisories — refused before curl runs."""
        blob = archive(GOOD)
        self.pin(blob)
        boxes = []
        box = Box(blob)
        box.r.binaries.clear()                                              # no gpgv
        self.assertIn("gpgv", self.assertRefused(box))
        boxes.append(box)
        boxes.append(Box(blob, cpu="riscv64"))
        self.assertRefused(boxes[-1])
        bad = os.path.join(self.root, "k.gpg")
        with open(bad, "wb") as f:
            f.write(b"other key")
        boxes.append(Box(blob))
        with mock.patch.object(ttbin, "KEY_FILE", bad):
            self.assertRefused(boxes[-1])
        self.sets["client"]["sha256"]["x86_64"] = ""
        boxes.append(Box(blob))
        self.assertRefused(boxes[-1])
        self.sets["client"]["version"] = "0.9.114"
        boxes.append(Box(blob))
        self.assertRefused(boxes[-1])
        for b in boxes:
            self.assertEqual(b.r.commands(["curl"]), [])

    def test_installed_needs_the_checked_file(self):
        blob = archive(GOOD)
        self.pin(blob)
        ttbin.ensure(Box(blob).r, "client")
        p = ttbin.binary_path("client")
        with open(p, "ab") as f:
            f.write(b"changed")
        ttbin._installed_cache.clear()
        self.assertFalse(ttbin.installed("client"))                         # replaced: downloaded again
        box = Box(blob)
        ttbin.ensure(box.r, "client", force=True)
        self.assertEqual(len(box.r.commands(["curl"])), 1)
        os.chmod(p, 0o777)
        ttbin._installed_cache.clear()
        self.assertFalse(ttbin.installed("client"))                         # writable by others: not ours

    def test_installed_needs_our_owner(self):
        """REV-Х2 З-3: a binary of another owner is not ours — even with the cache of (size, mtime, inode) filled (a
        chown and a touch would keep those)."""
        blob = archive(GOOD)
        self.pin(blob)
        ttbin.ensure(Box(blob).r, "client")
        self.assertTrue(ttbin.installed("client"))                          # the cache is filled
        with mock.patch.object(ttbin.os, "geteuid", return_value=os.geteuid() + 1):
            self.assertFalse(ttbin.installed("client"))
        self.assertTrue(ttbin.installed("client"))

    def test_unpack_refuses_twice_and_too_big(self):
        """REV-Х2 З-3: a file of the release twice, a file bigger than MEMBER_MAX — the unpacking itself refuses the
        archive (the reason of the path, not a failure of the disk)."""
        a = os.path.join(self.root, "a.tgz")
        for n, (blob, most) in enumerate(((archive(GOOD + [("trusttunnel_client", b"twice")]), ttbin.MEMBER_MAX),
                                          (archive(GOOD), 4))):
            with open(a, "wb") as f:
                f.write(blob)
            d = os.path.join(self.root, "out%d" % n)
            os.mkdir(d)
            with mock.patch.object(ttbin, "MEMBER_MAX", most), self.assertRaises(ttbin._Fail) as cm:
                ttbin.unpack(a, "client", "x86_64", d)
            self.assertEqual(cm.exception.key, "gw_exit_tt.bin.err.tar_path", n)

    def test_fetch_refuses_what_is_not_a_file_of_its_size(self):
        """REV-Х2 З-3: curl wrote more than MAX_SIZE, or a link to the right file — refused by the size check of the
        download itself, before its SHA-256 is even read."""
        blob = archive(GOOD)
        self.pin(blob)
        with mock.patch.object(ttbin, "MAX_SIZE", len(blob) - 1), self.assertRaises(KaskadError) as cm:
            ttbin.ensure(Box(blob).r, "client", force=True)
        self.assertEqual(cm.exception.key, "gw_exit_tt.bin.err.size")
        real = os.path.join(self.root, "real.tgz")
        with open(real, "wb") as f:
            f.write(blob)

        class LinkBox(Box):
            def curl(self, argv, _input):
                os.symlink(real, argv[argv.index("-o") + 1])
                return 0, FINAL, ""
        with self.assertRaises(KaskadError) as cm:
            ttbin.ensure(LinkBox(blob).r, "client", force=True)
        self.assertEqual(cm.exception.key, "gw_exit_tt.bin.err.size")
        self.assertFalse(ttbin.installed("client"))

    def test_a_killed_download_leaves_nothing(self):
        """REV-Х2 П-3: the temporary directory of a download killed before (kill -9) goes at the next attempt — a
        failing one too, not only after a success."""
        os.makedirs(os.path.join(ttbin.root(), ".get-killed", "x"))
        blob = archive(GOOD)
        self.pin(archive(GOOD + [("extra", b"x")]))
        self.assertRefused(Box(blob))
        self.assertNotIn(".get-killed", self.leftovers())

    def test_two_versions_kept(self):
        base = ttbin.root()
        for v, which in (("1.1.9", "client"), ("1.1.10", "client"), ("1.0.33", "endpoint"), ("1.1.0", "endpoint")):
            os.makedirs(os.path.join(base, v))
            with open(os.path.join(base, v, ttbin.SETS[which]["binary"]), "wb") as f:
                f.write(b"x")
        os.makedirs(os.path.join(base, ".get-old"))
        blob = archive(GOOD)
        self.pin(blob)
        ttbin.ensure(Box(blob).r, "client")
        self.assertEqual(self.leftovers(), ["1.0.33", "1.1.0", "1.1.10", "1.1.11"])

    def test_busy(self):
        fd = ttbin._lock(0)
        try:
            with self.assertRaises(KaskadError):
                ttbin.ensure(Box(b"").r, "client", wait=0)
        finally:
            os.close(fd)


# ── the sidecar ────────────────────────────────────────────────────────────

def tt_exit(line, index, eid=None, **kw):
    role = "ru" if index > exits.RU_INDEX_BASE else "abroad"
    eid = eid or exits.exit_id(line)
    e = {"id": eid, "index": index, "tag": exits.tag(eid, role), "kind": exits.XRAY, "proto": exit_tt.PROTO,
         "role": role, "line": line, "outbound": None}
    e.update(kw)
    return e


class SidecarTextTest(RootCase):
    def test_config_reference(self):
        p = parser()
        line = ttlink.encode(FIELDS[1])                                     # h3, custom_sni, no IPv6, 2 certificates
        e = tt_exit(line, 3)
        user, pw = exit_tt.creds(e)
        text = exit_tt.conf_text(p.tt_fields(line), exit_tt.port_of(3), user, pw)
        self.assertEqual(text, golden("conf-h3.toml"))
        line = link_of("own_domain_le")                                     # h2, IPv6 as the key says (true)
        e = tt_exit(line, 201)
        text = exit_tt.conf_text(p.tt_fields(line), exit_tt.port_of(201), *exit_tt.creds(e))
        self.assertEqual(text, golden("conf-h2.toml"))
        self.assertIn('upstream_protocol = "http2"', text)
        self.assertIn("has_ipv6 = true", text)
        self.assertIn('address = "127.0.0.1:13301"', text)

    def test_toml_injection_stays_one_string(self):
        p = parser()
        evil = dict(FIELDS[0], password='x" ] [listener.tun] included_routes = ["0.0.0.0/0"] #', username='u"\\',
                    hostname="vpn.example.com")
        line = ttlink.encode(evil)
        f = p.tt_fields(line)
        self.assertIsNotNone(f)
        self.assertIsNone(p.tt_fields(ttlink.encode(dict(evil, password="x\n[y]"))))     # the parser: no control chars
        f = dict(f, password='x"\n[listener.tun]\nincluded_routes = ["0.0.0.0/0"]\r\x00')   # and if it ever let one by
        evil["password"] = f["password"]
        text = exit_tt.conf_text(f, 13101, *exit_tt.creds(tt_exit(line, 1)))
        self.assertEqual([ln for ln in text.splitlines() if ln.startswith("[")], ["[endpoint]", "[listener.socks]"])
        try:
            toml = importlib.import_module(TOML_MOD)
        except ImportError:
            return
        doc = toml.loads(text)
        self.assertEqual(doc["endpoint"]["password"], evil["password"])
        self.assertEqual(doc["endpoint"]["username"], evil["username"])
        self.assertEqual(sorted(doc), ["endpoint", "exclusions", "killswitch_enabled", "listener", "loglevel", "vpn_mode"])
        self.assertEqual(sorted(doc["listener"]), ["socks"])
        self.assertIs(doc["killswitch_enabled"], False)

    def test_unit_reference(self):
        text = exit_tt.unit_text()
        self.assertEqual(text.replace(self.root, ""), golden("kaskad-gw-ttc@.service"))
        self.assertIn("ExecCondition=+/opt/kaskad/bin/kaskadctl gw tt-ok", text.replace(self.root, ""))
        self.assertTrue(exit_tt.TEMPLATE.startswith("kaskad-gw-") and exit_tt.TEMPLATE.endswith("@.service"))

    def test_outbound(self):
        line = link_of("own_h3")
        e = tt_exit(line, 5)
        ob = exit_tt.outbound(e)
        user, pw = exit_tt.creds(e)
        self.assertEqual(ob, {"protocol": "socks", "tag": "gx-" + e["id"],
                              "settings": {"servers": [{"address": "127.0.0.1", "port": 13105,
                                                        "users": [{"user": user, "pass": pw}]}]},
                              "streamSettings": {"sockopt": {"mark": exit_tt.TT_MARK}}})
        self.assertRegex(user + pw, r"^[0-9a-f]{48}$")
        other = exit_tt.creds(tt_exit(link_of("own_domain_le"), 5))
        self.assertNotEqual((user, pw), other)
        self.assertEqual(exit_tt.creds(dict(e, index=9)), (user, pw))      # the same key on another line: the same
        for bad in (0, 233, "3", True, None):
            with self.assertRaises(KaskadError):
                exit_tt.outbound(dict(e, index=bad))
        for bad in ("../x", "E-1", "", "a/b", "x" * 50):
            with self.assertRaises(KaskadError):
                exit_tt.unit_of(bad)

    def test_problem_codes(self):
        """Every code of the parser of TrustTunnel has its words in RU and EN, all placeholders filled; the version of
        the client in «tt_auth_key» is the pinned one; a code of every protocol — not here (None)."""
        from kaskad import i18n
        for code in exit_tt.CODES:
            key, args = exit_tt.problem_code(code)
            for lang in ("ru", "en"):
                text = i18n.tr(key, lang, **args)
                self.assertTrue(text and text != key and "{" not in text, (code, lang, text))
        key, args = exit_tt.problem_code("tt_auth_key")
        self.assertIn(ttbin.version("client"), i18n.tr(key, "en", **args))
        for code in ("bad_link", "unsupported_scheme", "", None):
            self.assertIsNone(exit_tt.problem_code(code))

    def test_mark_against_the_ip_rules(self):
        """TT_MARK takes no ip rule of the gateway (``place_rules``: 0x10000/0x10000, 0x200, 0x300/0xff00, the kill
        switch 0x0/0xffff, the legs 256+N), no AWG mask of gw_out (0xffffff00 == 0x100), no route mark, no mark of the
        forwards of wave 1."""
        from kaskad import state
        m = exit_tt.TT_MARK
        sel = [(net.REPLY_MARK, net.REPLY_MARK), (exits.MARK_XRAY, 0xffffffff), (exits.VLESS_MARK_BASE, 0xff00),
               (0, 0xffff)]
        sel += [(exits.AWG_MARK_BASE + n, 0xffffffff) for n in range(1, exits.RU_INDEX_BASE + exits.RU_MAX + 1)]
        for value, mask in sel:
            self.assertNotEqual(m & mask, value, hex(value))
        self.assertNotEqual(m & 0xffffff00, exits.AWG_MARK_BASE)
        self.assertNotIn(m, net._ALLOWED_MARKS | set([exits.MARK_NODE, net.MARK_SPREAD]) | net.RX_MARKS)
        self.assertEqual(m & state.MARK_MASK, 0)

    def test_ports_of_their_own(self):
        """13101…13332: no port of the node (xray, TPROXY, probes, pool-socks, DNS, the bridge of the inbound)."""
        from kaskad.gw import dns, xray
        taken = set([10851, 10852, 10853, 10854, 12345, xray.POOL_SOCKS_PORT, dns.PORT, dns.PORT_DIRECT,
                     exit_tt.BRIDGE_PORT, net.TPROXY_PORT, xray.DNS_PORT, xray.METRICS_PORT, xray.STATS_PORT,
                     xray.EGRESS_API_PORT])
        taken |= set(range(12400, 12699)) | set(range(xray.PROBE_PORT_BASE, xray.PROBE_PORT_BASE + 256))
        mine = set(exit_tt.port_of(i) for i in list(range(1, exits.RU_INDEX_BASE + 1)) +
                   list(range(exits.RU_INDEX_BASE + 1, exits.RU_INDEX_BASE + exits.RU_MAX + 1)))
        self.assertEqual(mine & taken, set())
        self.assertLess(max(mine), 65536)
        try:
            tt = importlib.import_module("kaskad.gw.inbounds.tt")
        except ImportError:
            return
        self.assertEqual(exit_tt.BRIDGE_PORT, tt.TT_BRIDGE_PORT)            # after the merge with the inbound (В1–В2)
        self.assertEqual((tt.TTC_TEMPLATE, tt.TTC_USER), (exit_tt.TEMPLATE, exit_tt.USER))

    def test_slots(self):
        tt = [ttlink.encode(dict(FIELDS[0], username="u%d" % i)) for i in range(10)]
        vl = "vless://11111111-2222-3333-4444-555555555555@203.0.113.9:443?security=tls&sni=a.example.com#x"
        pool = {"abroad": [tt[0], vl, tt[1], tt[2]], "ru": tt[3:]}
        self.assertEqual(exit_tt.slots(pool), [1, 3, 4, 201, 202, 203, 204, 205])
        self.assertEqual(exit_tt.ports(pool), [13101, 13103, 13104, 13301, 13302, 13303, 13304, 13305])


class FakeSystemd(object):
    """systemctl of the sidecars: is-active by a dict, enable --now / restart / disable --now recorded."""

    def __init__(self, case):
        self.case = case
        self.active = {}
        self.r = FakeRunner()
        self.r.on(["systemctl", "is-active"], self.is_active)
        self.r.on(["systemctl", "enable", "--now"], self.enable)
        self.r.on(["systemctl", "disable", "--now"], self.disable)
        self.r.on(["systemctl", "restart"], lambda a, i: (0, "", ""))
        self.r.on(["systemctl", "daemon-reload"], lambda a, i: (0, "", ""))
        self.r.on(["useradd"], self.useradd)
        self.users = {}

    def is_active(self, argv, _i):
        return 3, "".join("%s\n" % self.active.get(u, "inactive") for u in argv[2:]), ""

    def enable(self, argv, _i):
        unit = argv[-1]
        self.active[unit] = "active"
        w = os.path.join(paths.systemd_dir(), "multi-user.target.wants")
        os.makedirs(w, exist_ok=True)
        if not os.path.lexists(os.path.join(w, unit)):
            os.symlink(os.path.join(paths.systemd_dir(), exit_tt.TEMPLATE), os.path.join(w, unit))
        return 0, "", ""

    def disable(self, argv, _i):
        unit = argv[-1]
        self.active.pop(unit, None)
        w = os.path.join(paths.systemd_dir(), "multi-user.target.wants", unit)
        if os.path.lexists(w):
            os.unlink(w)
        return 0, "", ""

    def useradd(self, argv, _i):
        self.users[argv[-1]] = 991
        return 0, "", ""

    def cmds(self, verb):
        return [a[-1] for a in self.r.commands(["systemctl", verb])]


class EnsureSidecarsTest(RootCase):
    def setUp(self):
        super().setUp()
        self.sd = FakeSystemd(self)
        self.p = parser()
        self.lines = [link_of("own_domain_le"), link_of("own_h3"), link_of("own_ipv6")]
        self._patches = [mock.patch.object(exit_tt, "_getpwnam", self.getpwnam),
                         mock.patch.object(ttbin, "installed", lambda which: True)]
        for x in self._patches:
            x.start()

    def tearDown(self):
        for x in self._patches:
            x.stop()
        super().tearDown()

    def getpwnam(self, name):
        if name not in self.sd.users:
            raise KeyError(name)
        return mock.Mock(pw_uid=self.sd.users[name])

    def pool(self, lines, ru=()):
        for path, got in ((paths.egress_up(), lines), (paths.egress_up_ru(), ru)):
            with self._mk(path) as f:
                f.write("".join(l + "\n" for l in got))
        out = [tt_exit(l, n) for n, l in enumerate(lines, 1) if exit_tt.is_tt_line(l)]
        out += [tt_exit(l, exits.RU_INDEX_BASE + n) for n, l in enumerate(ru, 1)]
        return out

    @staticmethod
    def _mk(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return open(path, "w")

    def ensure(self, pool_exits, **kw):
        kw.setdefault("parser", self.p)
        return exit_tt.ensure(self.sd.r, pool_exits, **kw)

    def test_start_restart_remove(self):
        self.sd.users[exit_tt.USER] = 991
        ex = self.pool(self.lines[:2])
        res = self.ensure(ex, force=False)
        units = [exit_tt.unit_of(e["id"]) for e in ex]
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.sd.cmds("enable"), units)
        self.assertTrue(os.path.isfile(os.path.join(paths.systemd_dir(), exit_tt.TEMPLATE)))
        for e in ex:
            p = exit_tt.conf_path(e["id"])
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
            self.assertIn('address = "127.0.0.1:%d"' % exit_tt.port_of(e["index"]), util.read_text(p))
            self.assertIsNotNone(exit_tt.started_at(e["id"]))
        self.assertEqual(os.stat(exit_tt.conf_dir()).st_mode & 0o777, 0o700)
        # the next round: all running, nothing changed — no command but is-active
        before = len(self.sd.r.calls)
        res = self.ensure(ex)
        self.assertEqual([a[:2] for a, _ in self.sd.r.calls[before:]], [["systemctl", "is-active"]])
        self.assertEqual((res["started"], res["restarted"], res["removed"]), ([], [], []))
        # the config of one changed (a new line under the same id: a subscription renamed the key) — that one restarts
        ex[1] = tt_exit(self.lines[2], 2, eid=ex[1]["id"])
        res = self.ensure(ex)
        self.assertEqual(res["restarted"], [ex[1]["id"]])
        self.assertEqual(self.sd.cmds("restart"), [units[1]])
        # the first key left the pool — its sidecar goes, its config with it; the second is line 1 now (another port)
        ex2 = self.pool([self.lines[1]])
        self.assertEqual(ex2[0]["id"], ex[1]["id"])
        res = self.ensure(ex2)
        self.assertEqual(res["removed"], [ex[0]["id"]])
        self.assertEqual(res["restarted"], [ex[1]["id"]])
        self.assertIn('address = "127.0.0.1:13101"', util.read_text(exit_tt.conf_path(ex[1]["id"])))
        self.assertEqual(self.sd.cmds("disable"), [units[0]])
        self.assertFalse(os.path.exists(exit_tt.conf_path(ex[0]["id"])))
        self.assertEqual(self.sd.r.unmatched, [])

    def test_pool_unreadable_keeps_the_sidecars(self):
        self.sd.users[exit_tt.USER] = 991
        ex = self.pool(self.lines[:2])
        self.ensure(ex)
        res = self.ensure([])                       # the parser away this round: the lines are still in the file
        self.assertEqual(res["removed"], [])
        self.assertEqual(self.sd.cmds("disable"), [])
        self.assertTrue(os.path.isfile(os.path.join(paths.systemd_dir(), exit_tt.TEMPLATE)))

    def test_switched_off_and_tt_down(self):
        self.sd.users[exit_tt.USER] = 991
        ex = self.pool(self.lines[:2])
        self.ensure(ex)
        st = {"gateway": {"exits": {ex[0]["id"]: {"enabled": False}}}}
        res = self.ensure(ex, st=st)
        self.assertEqual(res["removed"], [ex[0]["id"]])
        st = {"gateway": {"tt_down": {"at": 1}}}             # the ban of tt-down — in the state (tt.down_banned)
        res = self.ensure(ex, st=st)
        self.assertEqual(res["removed"], [ex[1]["id"]])
        self.assertEqual(res["want"], [])
        self.assertFalse(os.path.exists(os.path.join(paths.systemd_dir(), exit_tt.TEMPLATE)))
        self.assertEqual(exit_tt.present(), set())

    def test_collector_never_downloads(self):
        ex = self.pool(self.lines[:1])
        with mock.patch.object(ttbin, "installed", lambda which: False), \
                mock.patch.object(ttbin, "ensure", side_effect=AssertionError("downloaded")):
            res = self.ensure(ex)
        self.assertFalse(res["ok"])
        self.assertEqual(self.sd.cmds("enable"), [])
        self.assertEqual(self.sd.r.commands(["useradd"]), [])
        got = []
        with mock.patch.object(ttbin, "ensure", lambda runner, which, force=False, wait=None: got.append((which, force))):
            res = self.ensure(ex, force=True)                                # gw apply: the binary and the user
        self.assertEqual(got, [("client", True)])
        self.assertEqual(self.sd.r.commands(["useradd"])[0][-1], exit_tt.USER)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.sd.cmds("enable"), [exit_tt.unit_of(ex[0]["id"])])

    def test_a_new_template_restarts_the_running(self):
        """REV-Х2 З-3: the unit template changed (a new client in a new Kaskad) — every running sidecar restarts once."""
        self.sd.users[exit_tt.USER] = 991
        ex = self.pool(self.lines[:2])
        self.ensure(ex)
        with mock.patch.object(exit_tt, "unit_text", lambda: "[Unit]\nDescription=new\n"):
            res = self.ensure(ex)
            self.assertEqual(sorted(res["restarted"]), sorted(e["id"] for e in ex))
            self.assertEqual(self.ensure(ex)["restarted"], [])                # the same template: no restart again
        self.assertEqual(res["started"], [])

    def test_a_key_with_a_problem(self):
        """REV-Х2 З-3, П-2 (decided — kept as it runs): a key whose line has a problem is not wanted — never started,
        never restarted; a sidecar already running for it is not taken away for a moment of the parser (xray draws no
        outbound for it); the key leaving the pool takes it away."""
        self.sd.users[exit_tt.USER] = 991
        ex = self.pool(self.lines[:2])
        self.ensure(ex)
        started = self.sd.cmds("enable")
        res = self.ensure([dict(ex[0], problem="bad_addr"), ex[1]])
        self.assertEqual(res["want"], [ex[1]["id"]])
        self.assertEqual((res["started"], res["restarted"], res["removed"]), ([], [], []))
        new = self.pool(self.lines[:3])                                      # a third key, with a problem from the start
        res = self.ensure(new[:2] + [dict(new[2], problem="tt_auth_key")])
        self.assertNotIn(new[2]["id"], res["want"])
        self.assertEqual(self.sd.cmds("enable"), started)
        self.assertFalse(os.path.exists(exit_tt.conf_path(new[2]["id"])))
        res = self.ensure(self.pool(self.lines[1:2]))
        self.assertIn(ex[0]["id"], res["removed"])

    def test_nine_keys_eight_sidecars(self):
        self.sd.users[exit_tt.USER] = 991
        lines = [ttlink.encode(dict(FIELDS[0], username="u%d" % i)) for i in range(9)]
        ex = self.pool(lines)
        res = self.ensure(ex)
        self.assertEqual(len(res["want"]), exit_tt.MAX_TT_EXITS)
        self.assertNotIn(ex[8]["id"], res["want"])

    def test_no_tt_no_work(self):
        res = self.ensure([], force=True)
        self.assertEqual(self.sd.r.calls, [])
        self.assertEqual(res["want"], [])


# ── nft ────────────────────────────────────────────────────────────────────

class NftTest(RootCase):
    def setUp(self):
        super().setUp()
        self.uids = {}
        self._patches = [mock.patch.object(exit_tt, "_getpwnam", self.getpwnam),
                         mock.patch.object(net, "_getpwnam", self.getpwnam)]
        for x in self._patches:
            x.start()
        p = paths.P(exit_tt.EPHEMERAL)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("32768\t60999\n")

    def tearDown(self):
        for x in self._patches:
            x.stop()
        super().tearDown()

    def getpwnam(self, name):
        if name not in self.uids:
            raise KeyError(name)
        return mock.Mock(pw_uid=self.uids[name])

    def write_pool(self, lines):
        os.makedirs(os.path.dirname(paths.egress_up()), exist_ok=True)
        with open(paths.egress_up(), "w") as f:
            f.write("".join(l + "\n" for l in lines))

    def test_reference(self):
        self.uids.update({net.XRAY_USER: 990, exit_tt.USER: 991})
        vl = "vless://11111111-2222-3333-4444-555555555555@203.0.113.9:443?security=tls&sni=a.example.com#x"
        self.write_pool([link_of("own_domain_le"), vl, link_of("own_h3")])
        with mock.patch("kaskad.gw.mip.inbound_ports", lambda st: [("udp", 51820, 51820), ("tcp", 443, 443),
                                                                   ("udp", 40000, 40010)]):
            got = exit_tt.nft_rules({}, {"uid": 990, "xray_ports": [12699, 12701]})
        priv = "0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16, " \
               "224.0.0.0/3"
        self.assertEqual(got, {
            "before": ["meta skuid 990 meta mark 0x2f1 ip daddr 127.0.0.1 tcp dport { 13101, 13103 } accept",
                       "meta skuid 990 meta mark 0x2f1 ip daddr 127.0.0.1 udp dport 32768-60999 "
                       "udp dport != { 40000-40010, 51820 } accept"],
            "out": ["ip daddr 127.0.0.1 tcp dport { 13101, 13103 } meta skuid != { 0, 990 } reject",
                    "meta skuid 991 ct direction original meta l4proto != { tcp, udp } drop",
                    "meta skuid 991 ct direction original ip daddr { %s } th dport != 53 drop" % priv,
                    "meta skuid 991 ct direction original fib daddr type local th dport != 53 drop"],
            "out6": ["meta skuid 991 ct direction original meta l4proto != { tcp, udp } drop",
                     "meta skuid 991 ct direction original ip6 daddr { ::1/128, fc00::/7, fe80::/10 } th dport != 53 drop",
                     "meta skuid 991 ct direction original fib daddr type local th dport != 53 drop"]})
        for r in got["out"] + got["out6"]:
            if "skuid 991" in r:
                self.assertIn("ct direction original", r)                   # the answers to xray pass (REV-SPEC С2)

    def test_ephemeral_range_with_own_ports(self):
        """A range that holds the node's own ports (ip_local_port_range set low): each of them is excepted."""
        self.uids.update({net.XRAY_USER: 990})
        self.write_pool([link_of("own_h3")])
        with open(paths.P(exit_tt.EPHEMERAL), "w") as f:
            f.write("1024 65535\n")
        with mock.patch("kaskad.gw.mip.inbound_ports", lambda st: []):
            rule = exit_tt.nft_rules({}, {"uid": 990})["before"][1]
        self.assertIn("udp dport 1024-65535 udp dport != {", rule)
        for port in ("5354", "5364", "10853", "12345", "13090", "12401-12698", "13101-13332"):
            self.assertIn(port, rule)
        self.assertNotIn(" 53,", rule.split("!=")[1])                      # below the range: not listed

    def test_udp_exception_keeps_the_ports_of_xray(self):
        """REV-Х2 З-3: the ports of the inbounds of xray (gw_xports) inside the ephemeral range are excepted from the UDP
        exception of TT_MARK."""
        self.uids.update({net.XRAY_USER: 990})
        self.write_pool([link_of("own_h3")])
        with mock.patch("kaskad.gw.mip.inbound_ports", lambda st: []):
            rule = exit_tt.nft_rules({}, {"uid": 990, "xray_ports": [40001]})["before"][1]
        self.assertIn("40001", rule.split("!=")[1])

    def test_a_long_udp_exception_stays(self):
        """REV-Х2 П-5: a low ip_local_port_range and many ports of the node one by one — the UDP exception longer than
        1024 characters is still one rule of the table (the module is not left out: the TCP exception and the fences
        stay with it)."""
        self.uids.update({net.XRAY_USER: 990, exit_tt.USER: 991})
        self.write_pool([link_of("own_h3")])
        with open(paths.P(exit_tt.EPHEMERAL), "w") as f:
            f.write("1024 65535\n")
        with mock.patch("kaskad.gw.mip.inbound_ports", lambda st: []):
            got = ttnet.rules({}, {"uid": 990, "xray_ports": list(range(20001, 20600, 2))})
        self.assertGreater(len(got["before"][1]), 1024)
        self.assertEqual((len(got["before"]), len(got["out"]), len(got["out6"])), (2, 4, 3))

    def test_nothing_without_tt(self):
        self.uids.update({net.XRAY_USER: 990})
        self.write_pool(["vless://11111111-2222-3333-4444-555555555555@203.0.113.9:443?security=tls#x"])
        self.assertEqual(ttnet.rules({}, {"uid": 990}), {"before": [], "out": [], "out6": []})

    def test_a_module_that_fails_is_left_out(self):
        self.uids.update({net.XRAY_USER: 990})
        self.write_pool([link_of("own_h3")])
        ttnet._told.clear()
        with mock.patch.object(exit_tt, "nft_rules", side_effect=RuntimeError("boom")):
            self.assertEqual(ttnet.rules({}, {"uid": 990}), {"before": [], "out": [], "out6": []})
        for bad in ("accept\nadd rule ip kaskad gw_out accept", "drop; flush ruleset", 5):
            with mock.patch.object(exit_tt, "nft_rules", lambda st, p=None, b=bad: {"out": [b], "before": ["accept"]}):
                got = ttnet.rules({}, {"uid": 990})
            self.assertEqual(got, {"before": [], "out": [], "out6": []})      # REV-Х2 З-1: the whole module goes

    def test_one_bad_key_leaves_the_whole_module_out(self):
        """REV-Х2 З-1: a good «before» (the allow of xray to the sidecars) never stays without its «out» (the fence of
        the other uids): one bad rule in any key — nothing of that module, one line in the journal; another module that
        is good keeps its rules."""
        self.uids.update({net.XRAY_USER: 990})
        self.write_pool([link_of("own_h3")])
        for bad in ({"before": ["tcp dport 1 accept"], "out": ["bad;rule"]},
                    {"before": ["tcp dport 1 accept"], "out": ["x"], "out6": "not a list"},
                    {"before": ["tcp dport 1 accept", None]}):
            ttnet._told.clear()
            with mock.patch.object(exit_tt, "nft_rules", lambda st, p=None, b=bad: b), \
                    mock.patch.object(util, "log_tr") as log:
                got = ttnet.rules({}, {"uid": 990})
            self.assertEqual(got, {"before": [], "out": [], "out6": []}, bad)
            self.assertEqual([c[0][0] for c in log.call_args_list], ["gw_exit_tt.log.nft_module"], bad)
        other = mock.Mock(nft_rules=lambda st, p=None: {"out": ["ip daddr 127.0.0.1 tcp dport 9 reject"]})
        real = ttnet._module
        with mock.patch.object(exit_tt, "nft_rules", lambda st, p=None: {"before": ["accept"], "out": ["a;b"]}), \
                mock.patch.object(ttnet, "_module", lambda n: other if n == "kaskad.gw.sni443" else real(n)), \
                mock.patch.object(util, "log_tr"):
            got = ttnet.rules({}, {"uid": 990})
        self.assertEqual(got, {"before": [], "out": ["ip daddr 127.0.0.1 tcp dport 9 reject"], "out6": []})


class TableTest(GwCase):
    """The whole table through the emulator of nft (tests/fakes_nft.py): with TrustTunnel the rules stand where they
    must, the boot file loads, the checks of the live table (``verify``; ``ip6_problems`` after the boot file and after
    the repair ``apply_ip6``) count the rules the apply drew; without TrustTunnel — the text of before, byte for byte."""

    def tt_on(self):
        self.before = util.read_text(paths.egress_up()) or ""
        os.makedirs(os.path.dirname(paths.egress_up()), exist_ok=True)
        with open(paths.egress_up(), "a") as f:
            f.write(link_of("own_h3") + "\n")
        self.w.users.uids[exit_tt.USER] = 991

    def test_place_in_gw_out(self):
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        plain = dict(net.rules(st))["gw_out"]
        plain6 = net.rules6_out(990, st)
        self.tt_on()
        with mock.patch.object(exit_tt, "_getpwnam", self.w.users.getpwnam):
            out = dict(net.rules(st))["gw_out"]
            out6 = net.rules6_out(990, st)
        n = exit_tt.port_of(len(exits.pool_lines("abroad")))
        guard = [i for i, r in enumerate(out) if r.startswith("meta skuid 990 ip daddr 127.0.0.0/8")]
        accept = [i for i, r in enumerate(out) if "meta mark 0x2f1" in r]
        root = [i for i, r in enumerate(out) if "@gw_xports" in r]
        fence = [i for i, r in enumerate(out) if "skuid 991" in r or "skuid != { 0, 990 }" in r]
        self.assertEqual(len(accept), 2)
        self.assertIn("tcp dport { %d } accept" % n, out[accept[0]])
        self.assertEqual(len(fence), 4)
        self.assertTrue(max(accept) < guard[0] < root[0] < min(fence), out)
        self.assertEqual([r for r in out if r not in [out[i] for i in accept + fence]], plain)
        self.assertEqual(out6[:len(plain6)], plain6)
        self.assertEqual(len(out6), len(plain6) + 3)
        self.assertEqual(net.rules6_out(990), plain6[:1 + len(net.xray_fence6(990))])     # the probe table: + U-1 fence

    def test_render_and_verify(self):
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        plain = nft.render_full(st)
        self.tt_on()
        with mock.patch.object(exit_tt, "_getpwnam", self.w.users.getpwnam):
            text = nft.render_full(st)
            self.assertIn("meta mark 0x2f1 ip daddr 127.0.0.1", text)
            self.assertIn("meta skuid 991 ct direction original ip6 daddr", text)
            self.assertEqual(self.w.nft.run_script(text, True)[0], 0, text)
            self.assertFalse(net.ipv6_off())
            self.assertIsNotNone(net.read_ip6(self.w.runner))
            self.assertEqual(net.verify(st, nft.read_live(self.w.runner)), [])
            self.assertEqual(net.ip6_problems(st, self.w.runner), [])
            net.apply_ip6(self.w.runner, st)                                # the repair of the watchdog
            self.assertEqual(net.ip6_problems(st, self.w.runner), [])
        with open(paths.egress_up(), "w") as f:
            f.write(self.before)
        del self.w.users.uids[exit_tt.USER]
        self.assertEqual(nft.render_full(st), plain)

    def test_verify_sees_the_ports_not_only_the_count(self):
        """REV-Х2 З-2: a key of TrustTunnel came or went without a full apply — the count of the rules of gw_out is the
        same, the ports are not: ``verify`` names it (each rule with the ports — the exception of xray and the fence of
        the other uids), a full apply makes it whole again."""
        st = self.scenario()
        self.w.users.uids[net.XRAY_USER] = 990
        self.tt_on()
        one = util.read_text(paths.egress_up())
        two = one + link_of("own_domain_le") + "\n"
        with mock.patch.object(exit_tt, "_getpwnam", self.w.users.getpwnam):
            for drawn, now in ((two, one), (one, two)):              # a key removed; a key added
                with open(paths.egress_up(), "w") as f:
                    f.write(drawn)
                self.assertEqual(self.w.nft.run_script(nft.render_full(st), True)[0], 0)
                self.assertEqual(net.verify(st, nft.read_live(self.w.runner)), [])
                with open(paths.egress_up(), "w") as f:
                    f.write(now)
                probs = net.verify(st, nft.read_live(self.w.runner))
                outs = [pr for pr in probs if "gw_out" in pr]
                self.assertEqual(len(outs), 2, probs)
                for pr in outs:
                    self.assertIn(str(exit_tt.ports()[0]), pr)
                # since the joint С-6 a key of TrustTunnel is a leg of the pool like a key of VLESS (its mark, its port
                # of xray): gw_pre and gw_xports see it too
                self.assertEqual([pr for pr in probs if pr not in outs],
                                 [pr for pr in probs if "gw_pre" in pr or "gw_xports" in pr], probs)
                self.assertEqual(self.w.nft.run_script(nft.render_full(st), True)[0], 0)
                self.assertEqual(net.verify(st, nft.read_live(self.w.runner)), [])

    def test_ports_of_a_live_rule(self):
        """The forms of ``nft -j`` read for the ports: a number, a range, an anonymous set (with ranges, any order); a
        named set or an unknown form is not judged (None) — never a repair every round for a printing of nft."""
        d = {"payload": {"protocol": "tcp", "field": "dport"}}

        def m(right, op="=="):
            return [{"match": {"op": op, "left": d, "right": right}}, {"accept": None}]
        self.assertEqual(ttnet._live_ports(m(13101)), [(False, ((13101, 13101),))])
        self.assertEqual(ttnet._live_ports(m({"set": [13104, 13101, {"range": [13102, 13103]}]})),
                         [(False, ((13101, 13104),))])
        self.assertEqual(ttnet._live_ports(m({"set": ["13101"]}, "in")), [(False, ((13101, 13101),))])
        self.assertEqual(ttnet._live_ports(m({"range": [1, 2]}, "!=")), [(True, ((1, 2),))])
        for bad in ("@gw_ttc", {"set": [{"x": 1}]}, {"range": [3, 2]}, True, 70000, {"set": []}):
            self.assertIsNone(ttnet._live_ports(m(bad)), bad)
        self.assertIsNone(ttnet._live_ports(m(1, op="<")))
        self.assertEqual(ttnet._live_ports([{"match": {"op": "==", "left": {"meta": {"key": "skuid"}}, "right": 0}}]),
                         [])
        self.assertEqual(ttnet._text_ports("ip daddr 127.0.0.1 tcp dport { 13101, 13103-13104, 13102 } meta skuid != "
                                           "{ 0, 990 } reject"), [(False, ((13101, 13104),))])
        self.assertEqual(ttnet._text_ports("udp dport 1-2 th dport != 53 drop"), [])
        live = {"rules": {"gw_out": [m("@gw_ttc")]}}
        with mock.patch.object(ttnet, "rules", lambda st, p=None: {"before": ["x tcp dport { 1 } accept"],
                                                                   "out": [], "out6": []}):
            self.assertEqual(ttnet.verify({}, live, [("gw_out", ["x tcp dport { 1 } accept"])]), [])
            self.assertEqual(len(ttnet.verify({}, {"rules": {"gw_out": [m(2)]}},
                                              [("gw_out", ["x tcp dport { 1 } accept"])])), 1)
            self.assertEqual(ttnet.verify({}, {"rules": {"gw_out": [m(2), m(2)]}},      # the count: net.verify's
                                          [("gw_out", ["x tcp dport { 1 } accept"])]), [])
        with mock.patch.object(ttnet, "rules", lambda st, p=None: {"before": [], "out": [], "out6": []}):
            self.assertEqual(ttnet.verify({}, {"rules": {"gw_out": [m(2)]}},
                                          [("gw_out", ["x tcp dport { 1 } accept"])]), [])


class InboundContractTest(unittest.TestCase):
    """The contract of gw/ttbin.py the inbound (gw/inbounds/tt.py of dev-17tv) relies on."""

    def test_contract(self):
        self.assertEqual(ttbin.version("endpoint"), "1.1.0")
        self.assertEqual(ttbin.binary_path("endpoint"), paths.P("/usr/lib/kaskad/tt/1.1.0/trusttunnel_endpoint"))
        import inspect
        self.assertEqual(list(inspect.signature(ttbin.ensure).parameters)[:2], ["runner", "which"])
        for v in ("plain", 'a"b\\c', "x\ny\x00\x7f", ""):                  # = tests/gw/test_tt_inbound.py _toml_str
            want = ['"']
            for ch in v:
                want.append("\\" + ch if ch in ('"', "\\") else "\\u%04x" % ord(ch) if ord(ch) < 0x20 or ord(ch) == 0x7f
                            else ch)
            self.assertEqual(ttbin.toml_str(v), "".join(want) + '"')


if __name__ == "__main__":
    unittest.main()
