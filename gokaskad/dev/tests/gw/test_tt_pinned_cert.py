"""TrustTunnel without a domain: the self-signed certificate the client holds as its only trust anchor (3.3.7.21, stand
T-doh-guard §5 — the console client 1.1.11: «unable to get local issuer certificate» with the certificate of the link
byte for byte the one served).

The client (TrustTunnelClient ``net/src/tls.cpp`` ``tls_verify_cert``: the ``certificate`` of the link in an X509_STORE,
``X509_verify_cert``, purpose sslserver, BoringSSL, no partial chains) takes a certificate for self-signed only when its
keyUsage is absent or has keyCertSign. ``pki.self_signed`` writes ``keyUsage = digitalSignature`` — refused;
``pki.self_pinned`` writes none — accepted, still ``CA:FALSE``. Checked here:

* the form: the openssl config of each profile (the others byte for byte as before), the pure Python readers
  ``key_usage`` / ``anchors_itself`` against real certificates, and with the REAL openssl — the extensions and
  ``openssl verify -CAfile <cert> <cert>``; where a verifier of the client's kind is on the machine (LibreSSL or
  OpenSSL ≤ 1.1.1: the same rule as BoringSSL) the old form is refused by it with the client's own words;
* the update: a node whose stored pair has the old form gets a new pair ONCE under the same name, the server takes the
  files (SIGHUP), every TrustTunnel device is marked hard (reason ``link``), the journal says why; nothing loops, a
  pair of the right form or an unreadable one is never replaced, a refused form is never stored.
"""

import os
import re
import shutil
import ssl
import stat
import tempfile
import unittest
from unittest import mock

from kaskad.gw import reissue
from kaskad.gw.inbounds import pki
from kaskad.gw.inbounds import tt as ttm
from kaskad.gw.inbounds.base import InboundError
from kaskad.sysrun import SystemRunner
from tests.gw.test_tt_inbound import DOMAIN, GOLDEN, TtCase
from tests.gw.tunnel_fakes import fixture

OPENSSL = shutil.which("openssl")
HOST = "t0123456789.invalid"
REFUSED = "unable to get local issuer certificate"       # the words of the client's log (stand T-doh-guard §5)


def old_cert():
    """A certificate as 3.3.7.17 … 3.3.7.20 made it (``pki.self_signed``): CN and SAN ``t0123456789.invalid``."""
    with open(os.path.join(GOLDEN, "self-old.crt"), encoding="utf-8") as f:
        return f.read()


class ProfileTest(unittest.TestCase):
    def test_the_pinned_leaf_has_no_key_usage_and_is_no_ca(self):
        cnf = pki._config(HOST, "pinned", HOST)
        self.assertEqual(cnf, "\n".join([
            "[ req ]", "distinguished_name = dn", "prompt = no", "", "[ dn ]", "CN = " + HOST, "", "[ ext ]",
            "basicConstraints = critical, CA:FALSE", "extendedKeyUsage = serverAuth", "subjectKeyIdentifier = hash",
            "subjectAltName = @alt", "", "[ alt ]", "DNS.1 = " + HOST, ""]))
        self.assertNotIn("keyUsage", cnf)
        self.assertNotIn("CA:TRUE", cnf)                           # never a CA: it vouches for nothing but itself

    def test_the_other_profiles_are_byte_for_byte_as_before(self):
        """Hysteria2, OpenConnect and the panel (``self``), the leaves of a CA and the CA itself keep their keyUsage."""
        head = ["[ req ]", "distinguished_name = dn", "prompt = no", "", "[ dn ]", "CN = 203.0.113.10", "", "[ ext ]"]
        alt = ["subjectAltName = @alt", "", "[ alt ]", "IP.1 = 203.0.113.10", ""]
        leaf = lambda ku, eku, akid: [                             # noqa: E731
            "basicConstraints = critical, CA:FALSE", "keyUsage = critical, " + ku, "extendedKeyUsage = " + eku,
            "subjectKeyIdentifier = hash"] + (["authorityKeyIdentifier = keyid"] if akid else [])
        want = {
            ("self", "ec"): leaf("digitalSignature", "serverAuth", False),
            ("self", "rsa"): leaf("digitalSignature, keyEncipherment", "serverAuth", False),
            ("server", "ec"): leaf("digitalSignature", "serverAuth", True),
            ("client", "ec"): leaf("digitalSignature", "clientAuth", True),
            ("ike", "rsa"): leaf("digitalSignature, keyEncipherment", "serverAuth, 1.3.6.1.5.5.8.2.2", True),
        }
        for (usage, key), ext in want.items():
            self.assertEqual(pki._config("203.0.113.10", usage, "203.0.113.10", key), "\n".join(head + ext + alt),
                             (usage, key))
        self.assertEqual(pki._config("203.0.113.10", "ca", None), "\n".join(head + [
            "basicConstraints = critical, CA:TRUE, pathlen:0", "keyUsage = critical, keyCertSign, cRLSign",
            "subjectKeyIdentifier = hash", ""]))

    def test_key_usage_of_real_certificates(self):
        for name, want in (("ocserv.crt", ["digitalSignature"]), ("server.crt", ["digitalSignature"]),
                           ("ca.crt", ["keyCertSign", "cRLSign"]), ("pinned.crt", None)):
            self.assertEqual(pki.key_usage(fixture(name)), want, name)
        self.assertEqual(pki.key_usage(old_cert()), ["digitalSignature"])
        self.assertFalse(pki.anchors_itself(old_cert()))           # the form the client refuses
        self.assertFalse(pki.anchors_itself(fixture("ocserv.crt")))
        self.assertTrue(pki.anchors_itself(fixture("pinned.crt")))
        self.assertTrue(pki.anchors_itself(fixture("ca.crt")))     # keyCertSign: self-signed for every verifier
        with self.assertRaises(ValueError):
            pki.key_usage("not a certificate")

    def test_every_bit_of_a_key_usage_is_read(self):
        """digitalSignature … decipherOnly: nine bits, the ninth in the second byte of the BIT STRING."""
        import base64
        tlv = lambda tag, body: bytes([tag, len(body)]) + body     # noqa: E731 — short forms only (< 128 bytes)

        def cert(bits):
            """A skeleton of a certificate (serial and five empty fields) with one extension: a critical keyUsage."""
            usage = tlv(0x30, tlv(0x06, bytes.fromhex("551d0f")) + tlv(0x01, b"\xff")
                        + tlv(0x04, tlv(0x03, bytes([7]) + bits)))
            tbs = tlv(0x30, tlv(0x02, b"\x01") + tlv(0x30, b"") * 5 + tlv(0xA3, tlv(0x30, usage)))
            der = tlv(0x30, tbs)
            return "-----BEGIN CERTIFICATE-----\n%s\n-----END CERTIFICATE-----\n" % base64.b64encode(der).decode()

        self.assertEqual(pki.key_usage(cert(bytes([0xFF, 0x80]))), list(pki.KEY_USAGES))
        self.assertEqual(pki.key_usage(cert(bytes([0x04, 0x00]))), ["keyCertSign"])
        self.assertEqual(pki.key_usage(cert(bytes([0x00, 0x80]))), ["decipherOnly"])
        self.assertTrue(pki.anchors_itself(cert(bytes([0x84, 0x00]))))


class UpdateTest(TtCase):
    """A node of 3.3.7.17 … 3.3.7.20 with TrustTunnel and no domain, then the update (``gw apply`` with this code)."""

    def old_node(self):
        """The node as the earlier version left it: its pair, the files served, identity.json, the unit running."""
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old_cert(), "key of 3.3.7.20"
        self.rec()["self_host"] = HOST
        with mock.patch.object(ttm, "_anchors_itself", lambda crt: True):      # that code knew no such check
            self.assertEqual(self.apply()["action"], "started")
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), old_cert())
        self.assertEqual(self.rec()["self_fp"], ttm.fingerprint(old_cert()))
        self.assertEqual(reissue.load().get("tt", {}), {})
        self.assertEqual(self.node.ssl.calls.count("req"), 0)
        return self.rec()["self_fp"]

    def marks(self):
        return reissue.load().get("tt", {})

    def test_a_new_node_gets_the_pinned_form(self):
        self.apply()
        cnf = self.node.ssl.configs[-1]
        self.assertNotIn("keyUsage", cnf)
        self.assertIn("basicConstraints = critical, CA:FALSE", cnf)
        self.assertIn("extendedKeyUsage = serverAuth", cnf)
        self.assertIn("DNS.1 = %s" % self.rec()["self_host"], cnf)
        self.assertTrue(pki.anchors_itself(self.sec[ttm.SELF_CRT]))
        self.assertEqual(self.marks(), {})

    def test_the_update_makes_the_pair_anew_once_and_marks_the_devices(self):
        fp0 = self.old_node()
        lines = []
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            got = self.apply()
        self.assertEqual(got["action"], "reloaded")                       # SIGHUP: the sessions of the domain's stay
        self.assertEqual(self.hups, [ttm.UNIT])
        self.assertNotIn("restart", self.node.sysd.verbs(ttm.UNIT))
        self.assertIn("tls", got["changed"])
        crt, key = self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY]
        self.assertEqual(crt, fixture("pinned.crt"))
        self.assertTrue(pki.anchors_itself(crt))
        self.assertNotEqual(key, "key of 3.3.7.20")                       # a pair, not the old key under a new form
        self.assertNotIn("keyUsage", self.node.ssl.configs[-1])
        self.assertIn("DNS.1 = " + HOST, self.node.ssl.configs[-1])       # the SAME name: hosts.toml and the SNI stay
        self.assertEqual(self.rec()["self_host"], HOST)
        self.assertEqual(self.rec()["cert_mode"], "self")
        self.assertNotEqual(self.rec()["self_fp"], fp0)
        self.assertEqual(self.rec()["self_fp"], ttm.fingerprint(crt))
        # the server holds the new pair, as closed as before
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), crt)
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/key.pem"), key)
        self.assertEqual(self.mode("/opt/kaskad/gw/tt/tls/key.pem"), 0o640)
        self.assertEqual(self.mode("/opt/kaskad/gw/tt/tls"), 0o750)
        self.assertEqual([n for n in os.listdir(self.ad.dir()) if n.startswith(".pki-")], [])
        # every link given out names the old certificate: «Ждут новых настроек», hard, reason link — the TT devices only
        got = self.marks()
        self.assertEqual(sorted(got), ["d-a", "d-b"])
        self.assertEqual([(m["what"], m["hard"]) for m in got.values()], [(["link"], True)] * 2)
        self.assertEqual(self.ad.link_fields(self.st, self.sec, "d-a")["certificate"], crt)   # a new issue carries it
        said = [ln for ln in lines if "unable to get local issuer certificate" in ln]
        self.assertEqual(len(said), 1, lines)
        self.assertNotIn("PRIVATE KEY", "".join(lines))
        # once: the next applies leave the pair, the server and the marks alone
        self.assertTrue(reissue.issued("tt", "d-a", st=self.st))
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            self.assertEqual(self.apply()["action"], "unchanged")
        self.assertEqual(self.node.ssl.calls.count("req"), 1)
        self.assertEqual(self.sec[ttm.SELF_CRT], crt)
        self.assertEqual(self.hups, [ttm.UNIT])
        self.assertEqual(sorted(self.marks()), ["d-b"])
        self.assertEqual(len([ln for ln in lines if "unable to get local issuer certificate" in ln]), 1)

    def test_with_the_domain_the_spare_pair_is_made_anew_and_nobody_is_marked(self):
        """The links of a node on its domain's certificate carry no certificate: the spare self-signed pair takes the
        right form, the server keeps serving the domain's, no device waits for settings."""
        self.site()
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old_cert(), "key of 3.3.7.20"
        self.rec()["self_host"] = HOST
        with mock.patch.object(ttm, "_anchors_itself", lambda crt: True):
            self.apply()
        served = self.read("/opt/kaskad/gw/tt/tls/cert.pem")
        lines = []
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            self.assertEqual(self.apply()["action"], "unchanged")
        self.assertEqual(self.sec[ttm.SELF_CRT], fixture("pinned.crt"))
        self.assertEqual((self.rec()["cert_mode"], self.rec()["self_host"]), ("domain", HOST))
        self.assertEqual(self.ad.link_host(self.st), DOMAIN)
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), served)
        self.assertEqual((self.hups, self.marks()), ([], {}))
        # no link carries the self-signed one: the journal does not send the owner to give the settings again
        self.assertEqual([ln for ln in lines if REFUSED in ln], [], lines)

    def test_a_stopped_inbound_is_marked_when_it_comes_back(self):
        """TrustTunnel switched off at the update: the pair is made anew, the marks wait for the apply that serves it."""
        self.old_node()
        self.rec()["enabled"] = False
        lines = []
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            self.assertEqual(self.apply()["action"], "stopped")
        self.assertEqual(self.sec[ttm.SELF_CRT], fixture("pinned.crt"))
        self.assertEqual(self.marks(), {})
        self.assertEqual([ln for ln in lines if REFUSED in ln], [], lines)          # nobody marked yet: no line yet
        self.rec()["enabled"] = True
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            self.apply()
        self.assertEqual(sorted(self.marks()), ["d-a", "d-b"])
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), fixture("pinned.crt"))
        self.assertEqual(len([ln for ln in lines if REFUSED in ln]), 1, lines)     # with the marks

    def test_no_device_of_trusttunnel_no_marks_and_no_line(self):
        """The pair is made anew all the same; no link was given out, so nobody waits and the journal is silent."""
        self.st["gateway"]["devices"] = [d for d in self.st["gateway"]["devices"] if d["id"] == "d-w"]   # WG only
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old_cert(), "key of 3.3.7.20"
        self.rec()["self_host"] = HOST
        with mock.patch.object(ttm, "_anchors_itself", lambda crt: True):
            self.apply()
        lines = []
        with mock.patch("kaskad.util.log_action", lambda text, *a, **k: lines.append(text)):
            self.apply()
        self.assertEqual(self.sec[ttm.SELF_CRT], fixture("pinned.crt"))
        self.assertEqual((self.marks(), [ln for ln in lines if REFUSED in ln]), ({}, []), lines)

    def test_the_line_is_said_only_for_a_self_signed_one_made_anew_under_the_same_name(self):
        s = lambda fp: "self:" + fp                                                # noqa: E731
        idn = lambda cert, host=HOST: {"hostname": host, "on443": False, "cert": cert}   # noqa: E731
        self.assertTrue(ttm._self_anew(idn(s("a1")), idn(s("b2"))))
        for was, now in ((idn(s("a1")), idn(s("a1"))), (idn("domain"), idn("domain")), (idn(s("a1")), idn("domain")),
                         (idn("domain"), idn(s("a1"))), (idn(s("a1")), idn(s("b2"), "t9999999999.invalid")),
                         (idn(s("")), idn(s("b2"))), ({}, idn(s("b2")))):
            self.assertFalse(ttm._self_anew(was, now), (was, now))

    def test_a_copy_of_the_settings_on_a_new_server_marks_the_devices_too(self):
        """State and secrets of an earlier version loaded onto a machine that never applied TrustTunnel: there is no
        identity.json, and ``mark_link`` alone would take the first apply for «nothing was given out yet» — while the
        links of the loaded devices name the certificate that is replaced. With the domain's certificate — nobody."""
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old_cert(), "key of 3.3.7.20"
        self.rec().update(self_host=HOST, self_fp=ttm.fingerprint(old_cert()), cert_mode="self")
        self.assertFalse(os.path.exists(self.ad.path(ttm.IDENTITY)))
        self.assertEqual(self.apply()["action"], "started")
        self.assertEqual(self.sec[ttm.SELF_CRT], fixture("pinned.crt"))
        got = self.marks()
        self.assertEqual(sorted(got), ["d-a", "d-b"])
        self.assertEqual([(m["what"], m["hard"]) for m in got.values()], [(["link"], True)] * 2)
        self.assertEqual(stat.S_IMODE(os.stat(self.ad.path(ttm.IDENTITY)).st_mode), 0o600)
        self.assertIn(self.rec()["self_fp"], self.read("/etc/kaskad/gw/tt/identity.json"))

    def test_a_copy_of_the_settings_with_the_domain_marks_nobody(self):
        self.site()
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old_cert(), "key of 3.3.7.20"
        self.rec().update(self_host=HOST, self_fp=ttm.fingerprint(old_cert()), cert_mode="domain")
        self.apply()
        self.assertEqual(self.sec[ttm.SELF_CRT], fixture("pinned.crt"))
        self.assertEqual((self.rec()["cert_mode"], self.marks()), ("domain", {}))

    def test_without_a_runner_the_old_pair_stays_until_the_apply(self):
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old_cert(), "key of 3.3.7.20"
        self.rec()["self_host"] = HOST
        self.assertEqual(self.ad._self_pair(self.st, self.sec, None), [])
        self.ad.prepare(self.st, self.sec, None)
        self.assertEqual((self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY]), (old_cert(), "key of 3.3.7.20"))
        self.assertEqual(self.rec()["self_fp"], ttm.fingerprint(old_cert()))
        self.assertNotIn("req", self.node.ssl.calls)
        self.assertFalse(os.path.exists(self.ad.path(ttm.IDENTITY)))       # nothing written on the way

    def test_a_pair_of_the_right_form_or_an_unreadable_one_is_never_replaced(self):
        with open(os.path.join(GOLDEN, "self-cn.crt"), encoding="utf-8") as f:
            fit = f.read()                                                 # no keyUsage: the apps take it as it is
        for crt in (fit, fixture("pinned.crt"), "-----BEGIN CERTIFICATE-----\nnot base64 at all\n", "garbage"):
            self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = crt, "key of the test"
            self.rec()["self_host"] = HOST
            self.ad.prepare(self.st, self.sec, self.runner)
            self.assertEqual((self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY]), (crt, "key of the test"), crt[:40])
        self.assertNotIn("req", self.node.ssl.calls)

    def test_a_refused_form_is_never_stored(self):
        """An openssl that writes a keyUsage by itself would make every apply issue one more pair and mark the devices
        again: the certificate is checked before it is stored — an error, the earlier pair and the links stay."""
        fp0 = self.old_node()
        self.node.ssl.pinned_cert = "ocserv.crt"                           # keyUsage = digitalSignature again
        for _ in range(2):
            with self.assertRaises(InboundError) as cm:
                self.apply()
            self.assertIn("keyUsage", str(cm.exception))
        self.assertEqual((self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY]), (old_cert(), "key of 3.3.7.20"))
        self.assertEqual((self.rec()["self_fp"], self.rec()["self_host"]), (fp0, HOST))
        self.assertEqual(self.read("/opt/kaskad/gw/tt/tls/cert.pem"), old_cert())
        self.assertEqual((self.hups, self.marks()), ([], {}))
        self.sec.clear()                                                   # a new node with such an openssl: no pair
        self.rec().pop("self_host")
        with self.assertRaises(InboundError):
            self.ad.prepare(self.st, self.sec, self.runner)
        self.assertNotIn(ttm.SELF_CRT, self.sec)

    def test_a_failed_openssl_keeps_the_old_pair(self):
        self.old_node()
        self.node.ssl.fail.add("req")
        with self.assertRaises(InboundError):
            self.apply()
        self.assertEqual((self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY]), (old_cert(), "key of 3.3.7.20"))
        self.assertEqual((self.hups, self.marks()), ([], {}))
        self.assertEqual([n for n in os.listdir(self.ad.dir()) if n.startswith(".pki-")], [])


@unittest.skipUnless(OPENSSL, "openssl is not installed")
class RealOpensslTest(TtCase):
    """The same with the REAL openssl: the certificate ``_self_pair`` stores is what the client accepts."""

    def setUp(self):
        super().setUp()
        self.real = SystemRunner()
        self.tmp = tempfile.mkdtemp(prefix="kaskad-ttpin-")
        os.chmod(self.tmp, 0o700)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def put(self, name, text):
        p = os.path.join(self.tmp, name)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(p, 0o600)
        return p

    def verifiers(self):
        """[(binary, of the client's kind)]: the openssl of PATH and the system one. LibreSSL and OpenSSL ≤ 1.1.1 keep
        the rule of BoringSSL (a certificate signs itself only with keyCertSign or without keyUsage); OpenSSL 3+
        accepts any self-issued leaf that is in the store."""
        out = []
        for b in dict.fromkeys(p for p in (OPENSSL, "/usr/bin/openssl") if p and os.path.exists(p)):
            ver = self.real.run([b, "version"]).out
            out.append((b, bool(re.match(r"LibreSSL|OpenSSL (0\.|1\.)", ver))))
        return out

    def verify(self, binary, cert):
        """``verify`` with ``cert`` as the whole trust store — the client's check (purpose sslserver)."""
        p = self.put("pin.pem", cert)
        res = self.real.run([binary, "verify", "-purpose", "sslserver", "-CAfile", p, p])
        return res.ok, res.out + res.err

    def ext(self, cert):
        res = self.real.run(["openssl", "x509", "-in", self.put("c.pem", cert), "-noout", "-text"])
        self.assertTrue(res.ok, res.err)
        return res.out

    def test_the_new_form_is_accepted_and_the_old_one_is_what_the_client_refuses(self):
        key, crt = pki.self_pinned(self.real, self.tmp, HOST, HOST)
        self.assertEqual(os.listdir(self.tmp), [])                 # the key and the config are gone with their directory
        text = self.ext(crt)
        self.assertNotIn("X509v3 Key Usage", text)
        self.assertRegex(text, r"X509v3 Basic Constraints: critical\s+CA:FALSE")
        self.assertRegex(text, r"X509v3 Extended Key Usage:\s+TLS Web Server Authentication")
        self.assertRegex(text, r"X509v3 Subject Alternative Name:\s+DNS:%s\s" % re.escape(HOST))
        self.assertRegex(text, r"Subject: CN ?= ?%s\s" % re.escape(HOST))
        self.assertIn("ASN1 OID: prime256v1", text)
        self.assertIsNone(pki.key_usage(crt))
        self.assertTrue(pki.anchors_itself(crt))
        _, old = pki.self_signed(self.real, self.tmp, HOST, HOST)
        self.assertEqual(pki.key_usage(old), ["digitalSignature"])
        self.assertRegex(self.ext(old), r"X509v3 Key Usage: critical\s+Digital Signature\s")     # unchanged for others
        self.assertFalse(pki.anchors_itself(old))
        for binary, client_kind in self.verifiers():
            ok, out = self.verify(binary, crt)
            self.assertTrue(ok, (binary, out))                     # the new form: every verifier
            ok, out = self.verify(binary, old)
            self.assertEqual(ok, not client_kind, (binary, out))   # the old form: refused by the client's kind …
            if client_kind:
                self.assertIn(REFUSED, out)                        # … with the words of the client's log
        # the pair is one: the key of this certificate (what the server loads)
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(self.put("c.pem", crt), self.put("k.pem", key))

    def test_the_update_with_the_real_openssl(self):
        okey, old = pki.self_signed(self.real, self.tmp, HOST, HOST)
        self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY] = old, okey
        self.rec()["self_host"] = HOST
        self.rec()["self_fp"] = ttm.fingerprint(old)
        made = self.ad._self_pair(self.st, self.sec, self.real)
        self.assertEqual(len(made), 1)
        crt, key = self.sec[ttm.SELF_CRT], self.sec[ttm.SELF_KEY]
        self.assertNotEqual((crt, key), (old, okey))
        self.assertEqual((pki.subject_cn(crt), self.rec()["self_host"]), (HOST, HOST))
        self.assertEqual(self.rec()["self_fp"], ttm.fingerprint(crt))
        self.assertTrue(pki.anchors_itself(crt))
        for binary, _ in self.verifiers():
            self.assertTrue(self.verify(binary, crt)[0], binary)
            # a link given out before names the old certificate: with it as the store the new one is not trusted
            p = self.put("old.pem", old)
            res = self.real.run([binary, "verify", "-purpose", "sslserver", "-CAfile", p, self.put("new.pem", crt)])
            self.assertFalse(res.ok, (binary, res.out))
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(self.put("c.pem", crt), self.put("k.pem", key))
        self.assertEqual([n for n in os.listdir(self.ad.dir()) if n.startswith(".pki-")], [])
        self.assertEqual(stat.S_IMODE(os.stat(self.ad.dir()).st_mode), 0o700)
        self.assertEqual(self.ad._self_pair(self.st, self.sec, self.real), [])       # once
        self.assertEqual(self.sec[ttm.SELF_CRT], crt)


if __name__ == "__main__":
    unittest.main()
