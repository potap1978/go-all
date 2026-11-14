"""TrustTunnel inbound, step В3 (handoff/SPEC-TT-2026-11-02.md §4.7, §4.9, §5.4, §8 «В3»): the issuance — the link
``tt://`` of version 1 (golden byte for byte: the domain, the self-signed one, the IPv6 twin, the mode «all», «на 443»
with ``custom_sni``, ``has_ipv6 = false`` written, 0x0D = DoH 1.1.1.1 and 8.8.8.8), the vector of DEEP_LINK.md, the
addresses by the contract of the giving (CONTRACT-3317-give: ``give.lines`` / ``give.twin``; HTTP/3 only the address
for devices), one QR, the file of the console program (golden; ``killswitch_enabled = true``, ``upstream_protocol`` a
string, an injected password stays one string), REV-3317-TT-V1 З-3 (the links never take ``hostname()``), the catalog
of the apps and ``issue_os``, ``/p/`` shows TrustTunnel while the body of the subscription stays as it was.

Addresses of the documentation (192.0.2.0/24, 2001:db8::/32) count as public (``doc_public`` of tests/test_3317_give.py).
Golden files: tests/fixtures/gw/tt/ (``KASKAD_GOLDEN_UPDATE=1`` rewrites them — review the diff)."""

import base64
import json
import os
import re
import unittest
from unittest import mock

from kaskad import qr as qrmod
from kaskad import secrets, state, util
from kaskad.gw import addresses as A
from kaskad.gw import install_apps, issue_os, model, registry, ttlink
from kaskad.gw.inbounds import tt as ttm
from kaskad.gw.inbounds.base import InboundError
from kaskad.i18n import tr, use_lang
from kaskad.panel import userpage
from tests.gw.test_tt_inbound import FakeTtbin, toml_doc
from tests.test_3317_give import HA, HB, HC, X6, Y6, cache, doc_public, items, st_of, user
from tests.userpage_case import PageCase

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(HERE, "fixtures", "gw", "tt")
SITE = os.path.join(HERE, "fixtures", "site")
DOMAIN = "vpn.example.com"
LABEL = "k7m2q9xa"
SELF_HOST = "t0123456789.invalid"
PORT = 24443
KNOWN = model.INBOUND_KINDS                    # «tt» — a known kind since the joint С-3
# 13.11: plain DNS over TCP to 1.1.1.1 right after its DoH (an exit that is a Kaskad with «Торрент-трекеры и раздачи» on
# drops DoH of the public resolvers, answers :53 by its dnsmasq)
DOH = ("https://1.1.1.1/dns-query", "tcp://1.1.1.1:53", "https://8.8.8.8/dns-query")


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def golden(case, name, text):
    p = os.path.join(GOLDEN, name)
    if os.environ.get("KASKAD_GOLDEN_UPDATE"):
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return
    case.assertEqual(text, _read(p), "golden %s differs (KASKAD_GOLDEN_UPDATE=1 rewrites it)" % name)


def raw_of(link):
    body = link[len("tt://?"):]
    return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))


def tlv(tag, value):
    """One entry with a short value — by hand, not by ttlink: the varint of RFC 9000 of its length is the byte itself
    below 64, two bytes «0b01» + 14 bits below 16384 (the DNS upstreams since 13.11: 69 bytes)."""
    value = value.encode("utf-8") if isinstance(value, str) else value
    assert len(value) < 16384, value
    n = bytes([len(value)]) if len(value) < 64 else bytes([0x40 | len(value) >> 8, len(value) & 0xFF])
    return bytes([tag]) + n + value


def ttdev(i, platform="android", name=None, access=("tt",), **kw):
    d = {"id": "d-%08x" % i, "user": "u-%08x" % (1 + (i > 2)), "name": name or "Телефон %d" % i,
         "access": list(access), "platform": platform, "login": "dev-%04d" % i, "enabled": True, "kind": "phone"}
    d.update(kw)
    return d


def tt_state(give_=None, devices=None, host=HA, **rec):
    st = st_of(host=host, give_=give_, users=[user(1), user(2)],
               devices=devices if devices is not None else [ttdev(1), ttdev(2, "windows", "Ноутбук"), ttdev(3, "ios")])
    st["gateway"]["enabled"] = True
    st["gateway"]["routes"] = {"default": {"via": "pool", "fail": "block"}}
    r = {"enabled": True, "port": PORT, "h3": True, "on443": False, "cert": "auto", "sni_label": LABEL,
         "self_host": SELF_HOST, "cert_mode": "self"}
    r.update(rec)
    st["gateway"]["inbounds"] = {"tt": r}
    return st


class IssueCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        doc_public(self)
        self.bin = FakeTtbin()
        self.addCleanup(self.bin.stop)
        self.v6 = True
        self.domain = ""
        self.shared = True                              # the shared 443 on: «на 443» of a record in effect (the joint)
        self.m = cache(v6=(X6,))
        self.crt = _read(os.path.join(GOLDEN, "self-cn.crt"))
        for p in (mock.patch.object(ttm, "ipv6_on", lambda: self.v6),
                  mock.patch.object(ttm, "domain_ready", lambda st: self.domain),
                  mock.patch.object(ttm, "sni443_on", lambda: self.shared),
                  mock.patch.object(A, "load_cache", lambda: self.m),
                  mock.patch.object(model, "INBOUND_KINDS", KNOWN)):
            p.start()
            self.addCleanup(p.stop)
        self.ad = registry.get("tt")
        self.st = tt_state()
        self.sec = {ttm.SELF_CRT: self.crt}
        for d in self.st["gateway"]["devices"]:
            self.sec[ttm.password_key(d["id"])] = "Tt-pw-%s-abcdefghijk" % d["id"][-4:]

    def dev(self, i=1):
        return self.st["gateway"]["devices"][i - 1]

    def rec(self):
        return self.st["gateway"]["inbounds"]["tt"]

    def use_domain(self, on443=False):
        self.domain = DOMAIN
        self.rec().update(cert_mode="domain", on443=on443)

    def fields(self, proto="http2", i=1):
        return self.ad.link_fields(self.st, self.sec, self.dev(i), proto, self.m)

    def link(self, proto="http2", i=1):
        return self.ad.link(self.st, self.sec, self.dev(i), proto, self.m)

    def issue(self, i=1, os_name=None):
        return self.ad.issue(self.st, self.sec, self.dev(i), os_name)


# ── the link: golden byte for byte ──────────────────────────────────────────

class LinkTest(IssueCase):
    def test_domain_byte_for_byte(self):
        """The link of version 1 with the domain, by hand: 00 version 1, 01 the domain, 05 login, 06 password, 02 the
        address, 0C the name of the settings, 0D DoH 1.1.1.1 and 8.8.8.8 — no certificate (the system CAs), no
        has_ipv6 (true is the default), no upstream_protocol (http2 is the default), base64url without «=»."""
        self.use_domain()
        link = self.link()
        name = issue_os.app_label("TrustTunnel", "Телефон 1")
        self.assertEqual(name, "goKaskad PRO · TrustTunnel · Телефон 1")
        dns = b"".join(bytes([len(x)]) + x.encode() for x in DOH)
        want = (tlv(0x00, b"\x01") + tlv(0x01, DOMAIN) + tlv(0x05, "dev-0001") + tlv(0x06, "Tt-pw-0001-abcdefghijk")
                + tlv(0x02, "192.0.2.10:%d" % PORT) + tlv(0x0C, name) + tlv(0x0D, dns))
        self.assertEqual(raw_of(link), want)
        self.assertTrue(link.startswith("tt://?") and "=" not in link and "+" not in link and "/" not in link[6:])

    def test_golden_links(self):
        """Every case of §8 «В3» against the golden file, and what each of them must say."""
        out = {}
        self.use_domain()
        out["domain"] = self.link()
        self.rec()["cert_mode"] = "self"
        self.domain = ""
        out["self"] = self.link()
        f = ttlink.decode(out["self"])
        self.assertEqual((f["hostname"], f["certificate"]), (SELF_HOST, ttlink.der_to_pem(ttlink.pem_to_der(self.crt))))
        self.st = tt_state(give_=dict(items((HA, 1), (HB, 2), (X6, 3)), mode="one"))
        out["twin"] = self.link()
        self.assertEqual(ttlink.decode(out["twin"])["addresses"], ["192.0.2.10:%d" % PORT, "[2001:db8:10::5]:%d" % PORT])
        self.st = tt_state(give_=dict(items((HA, 1), (HB, 2), (X6, 3)), mode="all"))
        out["all"] = self.link()
        self.assertEqual(ttlink.decode(out["all"])["addresses"],
                         ["192.0.2.10:%d" % PORT, "192.0.2.20:%d" % PORT, "[2001:db8:10::5]:%d" % PORT])
        self.use_domain(on443=True)
        out["on443"] = self.link()
        f = ttlink.decode(out["on443"])
        self.assertEqual((f["hostname"], f["custom_sni"], f["addresses"][0]),
                         (DOMAIN, "%s.%s" % (LABEL, DOMAIN), "192.0.2.10:443"))
        out["on443_h3"] = self.link("http3")
        f = ttlink.decode(out["on443_h3"])
        self.assertEqual((f["custom_sni"], f["addresses"], f["upstream_protocol"]),
                         ("%s.%s" % (LABEL, DOMAIN), ["192.0.2.10:%d" % PORT], "http3"))
        self.v6 = False
        out["no_ipv6"] = self.link()
        f = ttlink.decode(out["no_ipv6"])
        self.assertIs(f["has_ipv6"], False)
        self.assertEqual(f["addresses"], ["192.0.2.10:443", "192.0.2.20:443"])          # the twin needs [::]
        self.assertIn(b"\x04\x01\x00", raw_of(out["no_ipv6"]))                           # false is written
        for name, link in out.items():
            f = ttlink.decode(link)
            self.assertEqual(f["dns_upstreams"], list(DOH), name)
            self.assertEqual(raw_of(link)[:3], b"\x00\x01\x01", name)                    # version 1, first
            self.assertFalse(f["skip_verification"] or f["anti_dpi"] or f["client_random_prefix"], name)
            self.assertEqual(ttlink.encode(f), link, name)                               # the round
        golden(self, "links-v3.json", json.dumps(out, indent=1, sort_keys=True) + "\n")

    def test_deep_link_md_vector(self):
        """The example of DEEP_LINK.md (the server, §Example): its entries in the order of the document, with the
        defaults written (04 has_ipv6 = 01, 09 upstream_protocol = 01) and no version tag (version 0) — the fields are
        those of the example; our encoder writes the same fields in the order of the server 1.1.0, version 1, the
        defaults left out. The certificate «…» of the example is a real one of the fixtures."""
        der = ttlink.pem_to_der(_read(os.path.join(SITE, "le.pem")))
        doc = (tlv(0x01, "vpn.example.com") + tlv(0x02, "1.2.3.4:443") + tlv(0x03, "example.org")
               + bytes([0x04, 0x01, 0x01]) + tlv(0x05, "premium") + tlv(0x06, "s3cretPass")
               + bytes([0x08, 0x40 | (len(der) >> 8), len(der) & 0xFF]) + der + bytes([0x09, 0x01, 0x01]))
        uri = "tt://?" + base64.urlsafe_b64encode(doc).decode("ascii").rstrip("=")
        f = ttlink.decode(uri)
        self.assertEqual((f["hostname"], f["addresses"], f["custom_sni"], f["has_ipv6"], f["username"], f["password"],
                          f["skip_verification"], f["upstream_protocol"], f["anti_dpi"]),
                         ("vpn.example.com", ["1.2.3.4:443"], "example.org", True, "premium", "s3cretPass", False,
                          "http2", False))
        self.assertEqual(ttlink.pem_to_der(f["certificate"]), der)
        ours = raw_of(ttlink.encode(f))
        self.assertEqual(ours, b"\x00\x01\x01" + tlv(0x01, "vpn.example.com") + tlv(0x05, "premium")
                         + tlv(0x06, "s3cretPass") + tlv(0x02, "1.2.3.4:443") + tlv(0x03, "example.org")
                         + bytes([0x08, 0x40 | (len(der) >> 8), len(der) & 0xFF]) + der)
        self.assertEqual(ttlink.decode(ttlink.encode(f)), f)

    def test_one_qr(self):
        """One QR of the whole link (≤ 2 parts rule): ≈ 200 characters with the domain, ≈ 900 with the certificate."""
        for domain in (True, False):
            if domain:
                self.use_domain()
            else:
                self.rec()["cert_mode"] = "self"
                self.domain = ""
            got = self.issue()
            qr = [it for it in got["items"] if it["format"] == "qr"]
            links = [it["body"] for it in got["items"] if it["format"] == "link"]
            self.assertEqual([q["body"] for q in qr], [[link] for link in links])        # h2 and h3, one part each
            self.assertTrue(all(qrmod.scannable(q["body"][0]) for q in qr), domain)     # the real limit, not a length


# ── REV-3317-TT-V3 С-1: a long link, a QR a camera still takes ──────────────

LONG6 = "2001:db8:c012:abcd:1234:5678:9abc:def0"        # a full IPv6 twin (39 characters)
NAME40 = "Компьютер бабушки Тамары на старой даче!"     # the limit of names.check: 40 characters


class QrFitTest(IssueCase):
    """The self-signed link with every address and a long name exceeds one QR (version 22 > qr.MAX_VERSION): the QR
    takes the first address of each family, then the name of the protocol alone; the text link stays whole."""

    def big(self, n4=1, name=NAME40, platform="windows"):
        v4 = ["192.0.2.%d" % (10 + k) for k in range(n4)]
        self.m = cache(v4=v4, v6=(LONG6,))
        self.st = tt_state(give_=dict(items(*[(ip, k + 1) for k, ip in enumerate(v4)] + [(LONG6, 99)]), mode="all"),
                           devices=[ttdev(1, platform, name)])
        self.m["route6"] = {"dev": "eth0", "src": LONG6}                # HTTP/3 takes the twin too
        self.sec[ttm.password_key("d-00000001")] = "A" * ttm.PW_LEN
        return self.issue(1)

    def check(self, got, n4):
        full = ["192.0.2.%d:%d" % (10 + k, PORT) for k in range(n4)] + ["[%s]:%d" % (LONG6, PORT)]
        links = [it for it in got["items"] if it["format"] == "link"]
        qrs = [it for it in got["items"] if it["format"] == "qr"]
        self.assertEqual(ttlink.decode(links[0]["body"])["addresses"], full)            # the link stays whole
        self.assertEqual(len(qrs), 2)
        for link, q in zip(links, qrs):                                  # h2, then h3 (pc: link before its QR)
            self.assertEqual(len(q["body"]), 1)
            self.assertTrue(qrmod.scannable(q["body"][0]), len(q["body"][0]))
            f = ttlink.decode(q["body"][0])
            self.assertEqual(f["addresses"], ["192.0.2.10:%d" % PORT, "[%s]:%d" % (LONG6, PORT)])
            self.assertEqual((f["password"], f["certificate"]), ("A" * ttm.PW_LEN, self.crt.strip() + "\n"))
            with use_lang("ru"):
                self.assertEqual(tr("gw_in_tt.qr_cut") in q["notes"], q["body"][0] != link["body"])
        return links, qrs

    def test_twin_and_a_long_name(self):
        """host + the twin + 40 letters: 968 bytes, version 22 — the QR without the name of the device."""
        got = self.big()
        url = [it for it in got["items"] if it["format"] == "link"][0]["body"]
        self.assertFalse(qrmod.scannable(url))                           # the case of the review, not a weaker one
        links, qrs = self.check(got, 1)
        self.assertEqual(ttlink.decode(links[0]["body"])["name"], issue_os.app_label("TrustTunnel", NAME40))
        self.assertEqual([ttlink.decode(q["body"][0])["name"] for q in qrs],
                         [issue_os.app_label("TrustTunnel"), issue_os.app_label("TrustTunnel HTTP/3")])

    def test_eight_addresses_a_short_name(self):
        """ADDR_MAX addresses with the twin: the first IPv4 and the twin are enough, the name of the device stays."""
        got = self.big(n4=ttm.ADDR_MAX - 1, name="Ноутбук")
        self.assertFalse(qrmod.scannable([it for it in got["items"] if it["format"] == "link"][0]["body"]))
        _, qrs = self.check(got, ttm.ADDR_MAX - 1)
        self.assertEqual(ttlink.decode(qrs[0]["body"][0])["name"], issue_os.app_label("TrustTunnel", "Ноутбук"))

    def test_no_qr_when_nothing_fits(self):
        """A chain of certificates nothing fits with: no QR at all, the link says to copy it."""
        self.sec[ttm.SELF_CRT] = self.crt * 2
        got = self.big()
        self.assertEqual([it["format"] for it in got["items"]], ["link", "conf", "link"])
        with use_lang("ru"):
            for it in got["items"]:
                if it["format"] == "link":
                    self.assertIn(tr("gw_in_tt.qr_long"), it["notes"])


# ── REV-3317-TT-V1 З-3: «на 443» ─────────────────────────────────────────────

class On443Test(IssueCase):
    def test_links_never_take_the_main_host(self):
        """hosts.toml holds ``<label>.<domain>`` alone, the links check the certificate by the domain and send the
        label as SNI — h2 on 443, h3 on its own UDP; without the domain the self-signed name serves both."""
        self.use_domain(on443=True)
        main = "%s.%s" % (LABEL, DOMAIN)
        self.assertEqual(self.ad.hostname(self.st), main)
        self.assertIn('hostname = "%s"' % main, self.ad.hosts_text(self.st))
        for proto, port in (("http2", 443), ("http3", PORT)):
            f = self.fields(proto)
            self.assertEqual((f["hostname"], f["custom_sni"]), (DOMAIN, main), proto)
            self.assertTrue(all(a.endswith(":%d" % port) for a in f["addresses"]), (proto, f["addresses"]))
        self.rec()["on443"] = False
        self.assertEqual((self.fields()["hostname"], self.fields()["custom_sni"]), (DOMAIN, ""))
        self.rec().update(cert_mode="self", on443=True)
        self.domain = ""
        f = self.fields()
        self.assertEqual((f["hostname"], f["custom_sni"], f["addresses"]), (SELF_HOST, "", ["192.0.2.10:443"]))

    def test_the_tick_without_the_shared_443_keeps_the_own_port(self):
        """The joint (R-3317-TT-C3 §4 п. 4а): the router off — the tick «на 443» changes nothing of the links, the main
        host or the listener; never a link to a 443 that does not lead here."""
        self.use_domain(on443=True)
        on = (self.ad.hostname(self.st), self.fields()["custom_sni"], self.fields()["addresses"])
        self.shared = False
        f = self.fields()
        self.assertEqual((self.ad.hostname(self.st), f["hostname"], f["custom_sni"]), (DOMAIN, DOMAIN, ""))
        self.assertTrue(all(a.endswith(":%d" % PORT) for a in f["addresses"]), f["addresses"])
        self.assertNotEqual((self.ad.hostname(self.st), f["custom_sni"], f["addresses"]), on)
        self.rec()["on443"] = False
        self.assertEqual(self.fields(), f)                                 # as if never ticked

    def test_the_owner_label_never_moves_the_main_host(self):
        """``label`` of a record is the owner's label shown (gw/rename.py, «TrustTunnel — для ноутбуков»): the SNI
        label lives in ``sni_label`` — a rename changes neither ``<label>.<domain>`` nor the links; prepare keeps both."""
        from kaskad.gw import rename
        self.use_domain(on443=True)
        before = self.link()
        self.assertEqual(rename.inbound_shown(self.st, "tt"), "TrustTunnel")
        for owner in ("для ноутбуков", "phones12"):
            self.rec()["label"] = owner
            self.assertEqual(self.ad.hostname(self.st), "%s.%s" % (LABEL, DOMAIN))
            self.assertEqual(self.link(), before)
        with mock.patch.object(ttm, "has_loader", lambda: False):
            self.ad.prepare(self.st, self.sec)
        self.assertEqual((self.rec()["label"], self.rec()["sni_label"]), ("phones12", LABEL))

    def test_the_link_follows_what_the_config_says(self):
        """``cert_mode`` of the record (written by prepare) decides — the link and the config name one certificate."""
        self.domain = DOMAIN
        self.rec()["cert_mode"] = "self"
        f = self.fields()
        self.assertEqual(f["hostname"], SELF_HOST)
        self.assertTrue(f["certificate"])
        self.rec()["cert_mode"] = "domain"
        f = self.fields()
        self.assertEqual((f["hostname"], f["certificate"]), (DOMAIN, ""))


# ── the addresses (CONTRACT-3317-give) ───────────────────────────────────────

class AddressesTest(IssueCase):
    def addrs(self, proto="http2", i=1):
        return self.ad.link_addresses(self.st, self.dev(i), proto, self.m)

    def test_before_the_joint_only_the_address_for_devices(self):
        """Until С-3 «tt» is no known kind: give gives the address for devices only — never an address the table of
        the protocols has not passed."""
        self.st = tt_state(give_=dict(items((HA, 1), (HB, 2), (X6, 3)), mode="all"))
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in KNOWN if k != "tt")):
            self.assertEqual(self.addrs(), ["192.0.2.10:%d" % PORT])

    def test_pins_twins_and_http3(self):
        self.st = tt_state(give_=dict(items((HA, 1), (HB, 2), (X6, 3)), mode="one"))
        self.assertEqual(self.addrs(), ["192.0.2.10:%d" % PORT, "[2001:db8:10::5]:%d" % PORT])
        self.dev()["cfg"] = {"addr": {"pin": "n:2"}}
        self.assertEqual(self.addrs(), ["192.0.2.20:%d" % PORT, "[2001:db8:10::5]:%d" % PORT])   # the pin first
        self.dev()["cfg"] = {"addr": {"pin": "n:3"}}
        self.assertEqual(self.addrs(), ["[2001:db8:10::5]:%d" % PORT, "192.0.2.10:%d" % PORT])   # IPv6 and IPv4
        self.dev()["cfg"] = {"addr": {"pin": "n:2", "v6": "off"}}
        self.assertEqual(self.addrs(), ["192.0.2.20:%d" % PORT])
        self.dev()["cfg"] = {"addr": {"pin": "n:2"}}
        self.assertEqual(self.addrs("http3"), ["192.0.2.10:%d" % PORT])          # UDP: the address for devices only
        self.m = dict(self.m, route6={"dev": "eth0", "src": X6})
        self.assertEqual(self.addrs("http3"), ["192.0.2.10:%d" % PORT, "[2001:db8:10::5]:%d" % PORT])
        self.m["route6"] = {"dev": "eth0", "src": Y6}
        self.assertEqual(self.addrs("http3"), ["192.0.2.10:%d" % PORT])          # another source: no IPv6 for UDP

    def test_what_tt_takes_by_the_contract(self):
        """The joint С-1 (SPEC-TT §4.4): IPv4 — yes; IPv6 — while the server listens on [::], else ``v6_kind`` (the
        panel and «Что изменится» say it, not only the link that drops it)."""
        from kaskad.gw import give
        self.st = tt_state(give_=dict(items((HA, 1), (HB, 2), (X6, 3)), mode="all"))
        p = give.pool(self.st, self.m)
        el4 = next(e for e in p["v4"] if e["ip"] == HB)
        el6 = next(e for e in p["v6"] if e["ip"] == X6)
        self.assertEqual((give.takes(self.st, self.m, "tt", el4), give.takes(self.st, self.m, "tt", el6)), (None, None))
        self.v6 = False                                                     # 0.0.0.0:P — no IPv6 twin
        self.assertEqual(give.takes(self.st, self.m, "tt", el4), None)
        self.assertEqual(give.takes(self.st, self.m, "tt", el6), "v6_kind")
        self.assertEqual(give.takes(self.st, self.m, "socks5", el6), "v6_kind")       # the others as before
        self.assertEqual(give.takes(self.st, self.m, "vless", el6), None)

    def test_at_most_eight_and_the_twin_keeps_its_place(self):
        v4 = ["192.0.2.%d" % n for n in range(10, 18)]
        self.m = cache(v4=v4, v6=(X6,))
        self.st = tt_state(give_=dict(items(*[(ip, n + 1) for n, ip in enumerate(v4)] + [(X6, 9)]), mode="all"))
        got = self.addrs()
        self.assertEqual(len(got), ttm.ADDR_MAX)
        self.assertEqual(got[-1], "[2001:db8:10::5]:%d" % PORT)
        self.assertEqual(got[:-1], ["%s:%d" % (ip, PORT) for ip in v4[:7]])
        self.v6 = False
        self.assertEqual(self.addrs(), ["%s:%d" % (ip, PORT) for ip in v4])

    def test_a_domain_for_devices_and_no_address(self):
        self.st = tt_state(host="example.com")
        self.assertEqual(self.addrs(), ["example.com:%d" % PORT])
        self.st = tt_state(host="")
        with self.assertRaises(InboundError):
            self.addrs()


# ── the console program ─────────────────────────────────────────────────────

class ConsoleTest(IssueCase):
    def test_golden_and_what_it_says(self):
        self.st = tt_state(give_=items((HA, 1), (X6, 2)))
        self.use_domain(on443=True)
        text = self.ad.console_toml(self.fields())
        golden(self, "console-domain.toml", text)
        self.rec().update(cert_mode="self", on443=False)
        self.domain = ""
        self.v6 = False
        text = self.ad.console_toml(self.fields())
        golden(self, "console-self.toml", text)
        self.assertIn("has_ipv6 = false\n", text)
        doc = toml_doc(text)                                # the strict reader of В1: a leaked value fails
        self.assertIs(doc["killswitch_enabled"], True)
        self.assertEqual(doc["endpoint"]["upstream_protocol"], "http2")
        self.assertEqual(doc["endpoint"]["certificate"], self.crt)
        self.assertEqual(doc["endpoint"]["dns_upstreams"], list(DOH))
        self.assertEqual(doc["listener"]["tun"]["included_routes"], ["0.0.0.0/0", "2000::/3"])
        self.assertEqual(set(doc["endpoint"]), {"hostname", "addresses", "has_ipv6", "username", "password",
                                                "skip_verification", "certificate", "upstream_protocol",
                                                "dns_upstreams"})        # only the keys the CLI 1.1.11 knows

    def test_a_password_never_leaves_its_string(self):
        self.sec[ttm.password_key("d-00000001")] = 'x"\n[listener.tun]\nkillswitch_enabled = false'
        text = self.ad.console_toml(self.fields())
        self.assertEqual(text.count("\n[listener.tun]\n"), 1)
        self.assertEqual(len([ln for ln in text.splitlines() if ln.startswith("killswitch_enabled")]), 1)
        doc = toml_doc(text)
        self.assertEqual(doc["endpoint"]["password"], 'x"\n[listener.tun]\nkillswitch_enabled = false')
        self.assertIs(doc["killswitch_enabled"], True)


# ── what a person gets ──────────────────────────────────────────────────────

class IssueTest(IssueCase):
    def kinds(self, got):
        return [(it["format"], it["title"]) for it in got["items"]]

    def test_records_by_platform(self):
        with use_lang("ru"):
            phone = self.issue(1)
            pc = self.issue(2)
            self.rec()["h3"] = False
            pc_h2 = self.issue(2)
        self.assertEqual([f for f, _ in self.kinds(phone)], ["qr", "link", "qr", "link"])       # no file for a phone
        self.assertEqual([f for f, _ in self.kinds(pc)], ["link", "qr", "conf", "link", "qr"])
        self.assertEqual([f for f, _ in self.kinds(pc_h2)], ["link", "qr", "conf"])            # HTTP/3 off: one link
        self.st["gateway"]["devices"].append(ttdev(4, "androidtv", "Телевизор"))
        self.sec[ttm.password_key("d-00000004")] = "Tt-pw-0004-abcdefghijk"
        self.rec()["h3"] = True
        tv = self.issue(4)
        self.assertEqual([it["format"] for it in tv["items"]], ["link", "qr", "link", "qr"])  # З-2: no camera on a TV
        self.assertEqual(phone["inbound"], "tt")
        self.assertEqual(phone["format"], "qr")
        conf = pc["items"][2]
        self.assertEqual(conf["filename"], "trusttunnel-noutbuk.toml")
        self.assertTrue(userpage.FILE_NAME_RE.match(conf["filename"]))
        self.assertEqual(conf["body"], self.ad.console_toml(ttlink.decode(pc["items"][0]["body"])))
        self.assertEqual(ttlink.decode(pc["items"][3]["body"])["upstream_protocol"], "http3")
        with use_lang("ru"):
            notes = pc["items"][0]["notes"]
            self.assertEqual(notes[0], "Приложения: TrustTunnel CLI, FreeTunnel")
            self.assertIn(tr("gw_in_tt.not_in_sub"), notes)
            self.assertIn(tr("gw_in_tt.ping"), notes)
            self.assertIn(tr("gw_in_tt.self_note"), notes)
            self.assertIn(tr("gw_in_tt.udp_on"), notes)             # one route for all: UDP by the shared path
        self.assertEqual(len(phone["items"][0]["body"]), 1)

    def test_udp_note_follows_the_bridge(self):
        """The note says what the bridge does (udp_target): another route of one TT device — UDP closed for all."""
        self.dev(3)["route"] = {"via": "direct", "fail": "block"}
        with use_lang("ru"):
            notes = self.issue(2)["items"][0]["notes"]
            self.assertIn(tr("gw_in_tt.udp_mixed"), notes)
            self.assertNotIn(tr("gw_in_tt.udp_on"), notes)
        self.assertIsNone(self.ad.udp_target(self.st, self.sec))

    def test_refusals(self):
        self.st["gateway"]["devices"].append(ttdev(4, access=("wg",)))
        with self.assertRaises(InboundError):
            self.issue(4)                                       # no TrustTunnel: no password, no link
        self.sec.pop(ttm.password_key("d-00000001"))
        with self.assertRaises(InboundError):
            self.issue(1)                                       # not yet applied
        self.sec[ttm.password_key("d-00000001")] = "pw"
        self.sec.pop(ttm.SELF_CRT)
        with self.assertRaises(InboundError):
            self.issue(1)                                       # the self-signed pair is not made yet
        self.rec().pop("self_host")
        with self.assertRaises(InboundError):
            self.issue(1)

    def test_nothing_secret_in_the_journal(self):
        said = []
        with mock.patch.object(util, "log_action", lambda text, *a, **k: said.append(text)):
            got = self.issue(2)
        self.assertEqual(said, [])
        self.assertTrue(any("tt://" in str(it["body"]) for it in got["items"]))


# ── the catalog of the apps, issue_os ────────────────────────────────────────

class CatalogTest(unittest.TestCase):
    def setUp(self):
        install_apps._cache.pop("doc", None)
        self.doc = install_apps.catalog()

    def test_protocols_and_apps(self):
        self.assertEqual(self.doc["protocols"]["tt"], {
            "android": ["trusttunnel", "freetunnel"], "androidtv": ["freetunnel"], "ios": ["trusttunnel"],
            "macos": ["trusttunnel", "trusttunnel-cli", "freetunnel"], "windows": ["trusttunnel-cli", "freetunnel"],
            "linux": ["trusttunnel-cli", "freetunnel"]})
        apps = self.doc["apps"]
        self.assertNotIn("trusty", apps)                                   # archived
        self.assertNotIn("surge", apps)                                    # after a check on a device only
        official = {"trusttunnel": ("https://play.google.com/store/apps/details?id=com.adguard.trusttunnel",
                                    "https://apps.apple.com/app/id6755807890"),
                    "trusttunnel-cli": ("https://github.com/TrustTunnel/TrustTunnelClient/releases/latest",),
                    "freetunnel": ("https://github.com/dimmmmmmmer/freetunnel/releases",)}
        for i, ok in official.items():
            for plat, links in apps[i]["links"].items():
                for ln in links:
                    self.assertTrue(ln["url"].startswith(ok), (i, plat, ln))
        for p in ("android", "androidtv"):                                 # the APK lives in «android-<ver>», not latest
            self.assertEqual(apps["freetunnel"]["links"][p][0]["url"], "https://github.com/dimmmmmmmer/freetunnel/releases")
        with use_lang("ru"):
            for p in ("ios", "macos"):
                a = [x for x in install_apps.block("tt", p)["apps"] if x["id"] == "trusttunnel"][0]
                self.assertEqual(a["note"], "Нет в App Store России — нужен Apple ID другой страны")
            for p in ("windows", "macos", "linux"):
                a = [x for x in install_apps.block("tt", p)["apps"] if x["id"] == "freetunnel"][0]
                self.assertIn("Сторонняя программа", a["note"])
                self.assertIn("без подписи", a["note"])
                cli = [x for x in install_apps.block("tt", p)["apps"] if x["id"] == "trusttunnel-cli"][0]
                self.assertIn("setup_wizard --deeplink", cli["note"])
            for p in ("android", "androidtv"):
                a = [x for x in install_apps.block("tt", p)["apps"] if x["id"] == "freetunnel"][0]
                self.assertIn("Сторонняя программа", a["note"])
            a = [x for x in install_apps.block("tt", "android")["apps"] if x["id"] == "trusttunnel"][0]
            self.assertEqual((a["note"], bool(a["unverified"])), ("", True))      # no mark the owner did not decide
        with use_lang("en"):
            a = install_apps.block("tt", "ios")["apps"][0]
            self.assertEqual(a["note"], "Not in the Russian App Store — an Apple ID of another country is needed")

    def test_support_and_marks(self):
        for p in model.PLATFORMS:
            lv = install_apps.entry("tt", p)["level"]
            if p in ("ios", "macos", "android", "androidtv", "windows", "linux"):
                self.assertEqual(lv, "app", p)
                self.assertTrue(install_apps.entry("tt", p).get("unverified"), p)
                b = install_apps.block("tt", p)
                self.assertTrue(b["supported"] and all(a["unverified"] for a in b["apps"]), p)   # nothing checked yet
            else:
                self.assertEqual(lv, "none", p)
                self.assertFalse(install_apps.block("tt", p)["supported"], p)
        for p in ("ios", "macos"):                                           # the owner: «нет в App Store России»
            self.assertEqual(install_apps.entry("tt", p)["note"]["ru"], "Нет в App Store России — нужен Apple ID другой страны")
        self.assertNotIn("note", install_apps.entry("tt", "android"))

    def test_issue_os(self):
        self.assertEqual(issue_os.TITLES["tt"], "TrustTunnel")
        for p, rows in issue_os.MATRIX.items():
            kinds = [k for k, _, _ in rows]
            if p not in ("ios", "macos", "android", "androidtv", "windows", "linux", "other"):
                self.assertNotIn("tt", kinds, p)                             # routers: none
                continue
            before = "hy2" if "hy2" in kinds else "vless"
            self.assertEqual(kinds.index("tt"), kinds.index(before) + 1, p)  # after VLESS and Hysteria2
            self.assertEqual(dict((k, f) for k, f, _ in rows)["tt"], "link", p)
        for p, ids in self.doc["protocols"]["tt"].items():
            first = self.doc["apps"][ids[0]]["name"].split(" (")[0]
            self.assertEqual(issue_os.tt_apps(p)[0], first, p)               # the steps name the first app
        with mock.patch.object(model, "INBOUND_KINDS", tuple(k for k in KNOWN if k != "tt")):
            self.assertNotIn("tt", [o["inbound"] for o in issue_os.offers("ios")])  # a version without tt: hidden
        with mock.patch.object(model, "INBOUND_KINDS", KNOWN):
            ios = [o["inbound"] for o in issue_os.offers("ios")]
            self.assertEqual(ios[ios.index("hy2") + 1], "tt")
        self.assertEqual(issue_os.tt_apps("other"), [])
        self.assertEqual(issue_os.howto("mikrotik", "tt"), [])
        with use_lang("ru"):
            win = issue_os.howto("windows", "tt", where="panel")
            self.assertIn(".\\setup_wizard.exe --mode non-interactive --deeplink", win[2])
            self.assertIn("wintun.dll", win[0])
            self.assertIn("от имени администратора", win[3])
            self.assertIn("sudo", issue_os.howto("linux", "tt", where="page")[3])
            for p in ("linux", "macos", "windows"):                         # REV-3317-TT-V3 З-3: pasted as they are
                steps = issue_os.howto(p, "tt", where="panel")
                if p == "macos":
                    steps = [tr("gw_in_tt.howto.cli_wizard"), tr("gw_in_tt.howto.cli_run")]   # the steps of its CLI
                    self.assertNotIn("setup_wizard", " ".join(issue_os.howto(p, "tt", where="panel")))
                cmds = re.findall(r"(\S*(?:setup_wizard|trusttunnel_client)(?:\.exe)?) --", " ".join(steps))
                self.assertEqual(len(cmds), 2, (p, cmds))                    # the wizard and the run
                pre = ".\\" if p == "windows" else "./"
                self.assertTrue(all(c.startswith(pre) for c in cmds), (p, cmds))
            self.assertIn(".\\setup_wizard.exe --mode", win[2])
            self.assertIn(".\\trusttunnel_client.exe --config", win[3])
            ios = issue_os.howto("ios", "tt", where="panel")
            self.assertIn("в российском App Store его нет", ios[0])
            self.assertEqual(len(ios), 4)
            self.assertIn("FreeTunnel", issue_os.howto("androidtv", "tt", where="panel")[0])
        self.assertEqual(issue_os.tt_filename({"id": "d-0000ab12", "name": "Телефон мамы · Android"}),
                         "trusttunnel-telefon-mamy.toml")
        long = issue_os.tt_filename({"id": "d-0000ab12", "name": "Ноутбук" * 20})
        self.assertEqual(len(long), issue_os.TT_FILE_MAX)
        self.assertTrue(long.endswith("-12.toml") and userpage.FILE_NAME_RE.match(long))
        self.assertEqual(issue_os.tt_filename({"name": " · "}), "trusttunnel.toml")


# ── /p/ ─────────────────────────────────────────────────────────────────────

class PageTest(PageCase):
    """The person's page shows TrustTunnel — the link, its QR, the file of a computer — and the body of the
    subscription stays what it was: no «tt://» goes there (no app of subscriptions takes it)."""

    def setUp(self):
        super().setUp()
        self.bin = FakeTtbin()
        self.addCleanup(self.bin.stop)
        for p in (mock.patch.object(model, "INBOUND_KINDS", KNOWN), mock.patch.object(ttm, "ipv6_on", lambda: True)):
            p.start()
            self.addCleanup(p.stop)

    def add_tt(self):
        st = state.load()
        st["gateway"]["inbounds"]["tt"] = {"enabled": True, "port": PORT, "h3": True, "on443": False, "cert": "auto",
                                           "sni_label": LABEL, "self_host": SELF_HOST, "cert_mode": "self"}
        for d in st["gateway"]["devices"]:
            if d["id"] in ("d-00000001", "d-00000003"):
                d["access"].append("tt")
        state.save(st)
        sec = secrets.load()
        sec.set(ttm.SELF_CRT, _read(os.path.join(GOLDEN, "self-cn.crt")))
        for i in ("d-00000001", "d-00000003"):
            sec.set(ttm.password_key(i), "Tt-pw-%s-abcdefghijk" % i[-4:])
        sec.save()

    def test_the_page_shows_tt_and_the_subscription_stays(self):
        before = userpage.build_sub({"id": "u-00000001"}, self.w.runner)
        self.add_tt()
        got = self.keys_json(self.token())
        devs = dict((d["id"], d) for d in got["devices"])
        for dev_id, file_ in (("d-00000001", False), ("d-00000003", True)):
            inb = [i for i in devs[dev_id]["inbounds"] if i["kind"] == "tt"]
            self.assertEqual(len(inb), 1, dev_id)
            inb = inb[0]
            self.assertIsNone(inb["error"], inb)
            self.assertEqual(inb["title"], "TrustTunnel")
            fmts = [it["format"] for it in inb["items"]]
            self.assertIn("link", fmts)
            self.assertTrue(all(it["qr"] for it in inb["items"] if it["format"] == "qr"), dev_id)
            self.assertEqual(any(it["format"] == "conf" for it in inb["items"]), file_, dev_id)
            self.assertTrue(inb["howto"], dev_id)
        after = userpage.build_sub({"id": "u-00000001"}, self.w.runner)
        self.assertEqual(after, before)
        self.assertFalse(any("tt://" in link for link in after[1]))


if __name__ == "__main__":
    unittest.main()
