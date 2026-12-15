"""3.3.7.17, TrustTunnel exit, step Х1 (SPEC-TT §3.2, §3.5, §8 Х1): egress_parse.py of install.sh reads tt:// (the codes of
a key refused alone, word for word — tools/fixtures/tt/links.tsv), a TOML config of TrustTunnel only in a paste of a person
(tools/fixtures/tt/toml.tsv; the same link as gw/ttlink.encode), the parser works without the TOML module of Python 3.11 (TOML — toml_unsupported,
every other scheme as before), a subscription never reads TOML; the round ttlink.encode ↔ tt_fields; util.redact and
egress_redact of install.sh hide tt:// whole and the password of TOML in every form, in a paste mixed with vless:// too.
The bash side — tools/egress_parser_selftest.sh, section 7."""

import base64
import os
import random
import ssl
import subprocess
import sys
import unittest
from unittest import mock

from kaskad import util
from kaskad.errors import KaskadError
from kaskad.gw import exitsubs, ttlink
from kaskad.i18n import use_lang
from tests.test_334_xray import Quiet, parser
from tests.test_util_redact_s1 import bash_redact

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FX = os.path.join(ROOT, "tools", "fixtures", "tt")
CODES = {"bad_link", "tt_version", "tt_sub_only", "tt_auth_key", "tt_insecure", "bad_addr", "self_ep"}
# the module names are split: tools/k3_py_compat.py refuses the name of the 3.11 module in tests/ (the parser imports it
# only inside the branch of TOML)
TOML_MODS = ("toml" "lib", "tomli")
VLESS = ("vless://99999999-8888-7777-6666-555555555555@203.0.113.40:443?type=tcp&security=tls&sni=v.example.com"
         "#Vless-name")


def links():
    out = []
    with open(os.path.join(FX, "links.tsv"), encoding="utf-8") as f:
        for ln in f:
            if ln.strip() and not ln.startswith("#"):
                out.append(tuple(ln.rstrip("\n").split("\t")))
    return out


def tomls():
    out = []
    with open(os.path.join(FX, "toml.tsv"), encoding="utf-8") as f:
        for ln in f:
            if ln.strip() and not ln.startswith("#"):
                name, want = ln.rstrip("\n").split("\t")
                with open(os.path.join(FX, name), encoding="utf-8") as g:
                    out.append((name, want, g.read()))
    return out


def link_of(name):
    return dict((n, l) for n, _, l in links())[name]


def have_toml():
    for n in TOML_MODS:
        try:
            __import__(n)
            return True
        except ImportError:
            continue
    return False


class NoToml:
    """Neither module of TOML importable (Python 3.9/3.10 of Debian 11, Ubuntu 22.04)."""

    def __enter__(self):
        self.saved = dict((n, sys.modules.get(n, False)) for n in TOML_MODS)
        for n in TOML_MODS:
            sys.modules[n] = None                   # «import n» raises ImportError
        return self

    def __exit__(self, *a):
        for n, m in self.saved.items():
            if m is False:
                sys.modules.pop(n, None)
            else:
                sys.modules[n] = m


FIELDS = [
    {"hostname": "vpn.example.com", "addresses": ["203.0.113.5:443"], "custom_sni": "", "has_ipv6": True,
     "username": "alice", "password": "secret123", "skip_verification": False, "certificate": "",
     "upstream_protocol": "http2", "anti_dpi": False, "client_random_prefix": "", "name": "", "dns_upstreams": []},
    {"hostname": "t0a1b2c3d.invalid", "addresses": ["203.0.113.6:8443", "[2001:db8::6]:8443"],
     "custom_sni": "tt0a1b.example.com", "has_ipv6": False, "username": "dev-7", "password": 'p@ss"#=\\[listener]\'',
     "skip_verification": False, "certificate": ssl.DER_cert_to_PEM_cert(b"\x30\x82\x00\x05abcde")
     + ssl.DER_cert_to_PEM_cert(b"\x30\x82\x01\x00" + bytes(range(256))), "upstream_protocol": "http3",
     "anti_dpi": True, "client_random_prefix": "aabb/ff00", "name": "goKaskad K-3 · Аня 📱",
     "dns_upstreams": ["https://1.1.1.1/dns-query", "https://8.8.8.8/dns-query"]},
]


class FixturesTest(Quiet):
    """Every fixture of §3.2 — its code word for word; a key that goes has its fields, one refused — none."""

    def test_codes_word_for_word(self):
        p = parser()
        seen = set()
        for name, want, line in links():
            got = p.link_problem(line) or "ok"
            self.assertEqual(got, want, name)
            seen.add(got)
            self.assertEqual(p.tt_fields(line) is not None, want == "ok", name)
            self.assertEqual(p.pool_problem(line) or "ok", want, name)        # the «problems» of the pool — the same
        self.assertEqual(seen, CODES | {"ok"})                                  # every code has a fixture

    def test_report_of_a_paste(self):
        """extract_report: the keys that go — pool lines (the scheme in lower case), the rest — skipped with the code
        and a name without a secret."""
        p = parser()
        rows = links()
        good, skipped = p.extract_report("\n".join(l for _, _, l in rows), tt=True)
        want_ok = [p._lower_scheme(l) for _, w, l in rows if w == "ok"]
        self.assertEqual(good, want_ok)
        by_line = dict((x["line"], x) for x in skipped)
        for name, want, line in rows:
            if want == "ok":
                continue
            self.assertEqual(by_line[line]["code"], want, name)
            self.assertNotIn("secret", by_line[line]["name"], name)

    def test_no_xray_outbound(self):
        """The outbound is the sidecar's (exit_tt): xray_outbound None, a config of the bot's proxy leaves it out."""
        p = parser()
        line = link_of("own_domain_le")
        self.assertIsNone(p.xray_outbound(line, "out_1"))
        cfg, n = p.build_config([line, VLESS], 10808, "http://cp.cloudflare.com/generate_204", "leastPing", "10s",
                                100, 10851, 0)
        self.assertEqual(n, 1)
        self.assertEqual([o["tag"] for o in cfg["outbounds"]], ["out_2", "direct", "block"])

    def test_measure_only_unambiguous_tcp_targets(self):
        p = parser()
        one = link_of("up_name_dns")
        many = ttlink.encode(dict(p.tt_fields(one), addresses=["203.0.113.10:443", "203.0.113.99:443"]))
        h3 = "vless://00000000-0000-0000-0000-000000000000@example.org:443?type=xhttp&security=tls&alpn=h3"
        lines = [one, many, h3, h3.replace("h3", "h2")]
        for args, expected in [(["--measure"], ["h2", "?", "h3", "xhttp"]), ([], ["h2", "h2", "xhttp", "xhttp"])]:
            output = subprocess.run([sys.executable, p.__file__, "list"] + args, input="\n".join(lines),
                                    stdout=subprocess.PIPE, universal_newlines=True, check=True)
            self.assertEqual([row.split("\t")[-1] for row in output.stdout.splitlines()], expected)

    def test_label_peer_endpoint(self):
        p = parser()
        line = link_of("up_name_dns")
        self.assertEqual(p.link_proto(line), "trusttunnel")
        self.assertEqual(p.PROTO_TITLES["trusttunnel"], "TrustTunnel")
        self.assertEqual(p.scheme_title(line), "TrustTunnel")                 # the preview of a core before С-6
        self.assertEqual(p.pool_label(line), {"name": "My Server", "host": "203.0.113.10:443", "sec": "tt", "net": "h2"})
        self.assertEqual(p.pool_label(link_of("own_h3"))["net"], "h3")
        self.assertEqual(p.pool_label(link_of("own_domain_le"))["name"], "TrustTunnel · tt.example.com")
        self.assertEqual(p.peer_key(line), "tt|vpn.example.com|203.0.113.10:443|alice")
        self.assertEqual(p.peer_key(link_of("own_ipv6")), "tt|vpn.example.com|[2001:db8::10]:443|alice")
        # the same account by another text (another name, other addresses after the first) — the same key
        f = dict(p.tt_fields(line), name="Другое", addresses=["203.0.113.10:443", "203.0.113.99:443"])
        self.assertEqual(p.peer_key(ttlink.encode(f)), p.peer_key(line))
        self.assertEqual(p.endpoint(line), ("203.0.113.10", 443))
        self.assertEqual(p.endpoint(link_of("own_ipv6")), ("2001:db8::10", 443))
        self.assertEqual(p.pool_label("tt://?AAAA"), {"name": "TrustTunnel", "host": "?", "sec": "tt", "net": "?"})
        self.assertIsNone(p.endpoint("tt://?AAAA"))

    def test_name_of_a_key_never_reaches_a_terminal_raw(self):
        """The name of tag 0x0C — through _term (control bytes, bidi, tags out), cut; empty after that — the default."""
        p = parser()
        f = dict(FIELDS[0], name="\x1b[31mRed‮\U000e0041")
        self.assertEqual(p.pool_label(ttlink.encode(f))["name"], "[31mRed")
        f = dict(FIELDS[0], name="​⁦")
        self.assertEqual(p.pool_label(ttlink.encode(f))["name"], "TrustTunnel · vpn.example.com")
        self.assertEqual(p._skip_name(ttlink.encode(dict(FIELDS[0], name="a\\b\nc"))), "a b c")

    def test_pem_as_ssl(self):
        p = parser()
        f = p.tt_fields(link_of("own_selfsigned_chain2"))
        body = link_of("own_selfsigned_chain2")[6:]
        der = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        self.assertTrue(f["certificate"].startswith("-----BEGIN CERTIFICATE-----\n"))
        self.assertEqual(f["certificate"].count("-----BEGIN CERTIFICATE-----"), 2)
        first = ssl.PEM_cert_to_DER_cert(f["certificate"].split("-----END CERTIFICATE-----\n")[0]
                                         + "-----END CERTIFICATE-----\n")
        self.assertIn(first, der)
        self.assertEqual(ssl.DER_cert_to_PEM_cert(first), f["certificate"][:len(ssl.DER_cert_to_PEM_cert(first))])


class FuzzTest(Quiet):
    """A broken key of someone else never raises: every byte of a fixture changed, cut, doubled — a known code or ""."""

    def test_mutations(self):
        p = parser()
        rnd = random.Random(29)
        seeds = [l for _, w, l in links() if w == "ok"]
        for i in range(1500):
            s = rnd.choice(seeds)
            k = rnd.randrange(6, len(s))
            op = i % 4
            if op == 0:
                m = s[:k] + rnd.choice("AZaz09-_+/=?#%") + s[k + 1:]
            elif op == 1:
                m = s[:k]
            elif op == 2:
                m = s[:k] + s[k:k + 8] + s[k:]
            else:
                raw = bytearray(base64.urlsafe_b64decode(s.split("://", 1)[1].lstrip("?") + "=="))
                raw[rnd.randrange(len(raw))] = rnd.randrange(256)
                m = "tt://?" + base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
            code = p.link_problem(m)
            self.assertIn(code, CODES | {""}, m)
            f = p.tt_fields(m)
            self.assertEqual(f is None, code != "", m)
            p.pool_label(m)
            p.peer_key(m)
            p.endpoint(m)


class TomlTest(Quiet):
    """A TOML config — only in a paste (paste=True): the same link as ttlink.encode of its fields."""

    def setUp(self):
        super().setUp()
        if not have_toml():
            self.skipTest("no module of TOML in this Python")

    def test_fixtures(self):
        p = parser()
        for name, want, text in tomls():
            good, skipped = p.extract_report(text, paste=True, tt=True)
            if want.startswith("tt://"):
                self.assertEqual(good, [want], name)
                self.assertEqual(skipped, [], name)
                self.assertEqual(ttlink.encode(p.tt_fields(want)), want, name)      # the parser's encoder = ttlink
                self.assertEqual(p.tt_fields(want), ttlink.decode(want), name)
            else:
                self.assertEqual(good, [], name)
                self.assertEqual([x["code"] for x in skipped], [want], name)
                x = skipped[0]
                if want == "tt_insecure":                    # a line came of it: refused by the checks of a link
                    self.assertTrue(x["line"].startswith("tt://?") and not x.get("toml"), name)
                    self.assertEqual(x["name"], "Example VPN")
                else:                                        # none came: «tt-toml:<code>», never the text of the TOML
                    self.assertEqual((x["line"], x["name"], x["toml"]), ("tt-toml:" + want, "TrustTunnel (TOML)", True))

    def test_bash_cli_codes(self):
        """«extract --paste»: the line on stdout, the code on stderr as K3SKIP (never the TOML)."""
        import subprocess
        p = parser()
        path = os.path.abspath(p.__file__)
        text = dict((n, t) for n, _, t in tomls())
        def run(*a, stdin=""):
            r = subprocess.run([sys.executable, path, "extract"] + list(a), input=stdin, capture_output=True, text=True,
                               timeout=60)
            return r.stdout, r.stderr
        want = dict((n, w) for n, w, _ in tomls())["client.toml"]
        self.assertEqual(run("--tt", "--paste", stdin=text["client.toml"]), (want + "\n", ""))
        self.assertEqual(run("--tt", "--paste", stdin=text["two_endpoints.toml"]),
                         ("", "K3SKIP\tbad_link\tTrustTunnel (TOML)\n"))
        self.assertEqual(run("--tt", stdin=text["client.toml"]), ("", ""))     # not a paste: no TOML
        # without --tt (the bash of the menu keeps no tt:// in the pool: egress_replace_now) — «not taken», as before
        # 29, whatever the key; the rest of the paste goes in
        self.assertEqual(run("--paste", stdin=text["client.toml"] + "\n" + VLESS + "\n"),
                         (VLESS + "\n", "K3SKIP\tunsupported_scheme\tTrustTunnel\n"))
        self.assertEqual(run(stdin=link_of("own_version3") + "\n" + link_of("own_h3")),
                         ("", "K3SKIP\tunsupported_scheme\tTrustTunnel\n" * 2))

    def test_same_link_as_ttlink(self):
        p = parser()
        for f in FIELDS:
            self.assertEqual(p._tt_encode(f), ttlink.encode(f))
        text = dict((n, t) for n, _, t in tomls())["client.toml"]
        want = ttlink.encode({"hostname": "vpn.example.com", "addresses": ["203.0.113.30:443", "[2001:db8::30]:443"],
                              "username": "myuser", "password": 'my"literal\\pass', "client_random_prefix": "aabbcc",
                              "anti_dpi": True, "upstream_protocol": "http3", "name": "Example VPN",
                              "dns_upstreams": ["tls://1.1.1.1"]})
        self.assertEqual(p.extract(text, paste=True, tt=True), [want])

    def test_mixed_paste(self):
        """TOML, vless:// and tt:// in one paste — three keys; the vless line is no part of the TOML."""
        p = parser()
        text = dict((n, t) for n, _, t in tomls())["export.toml"]
        tt = link_of("own_h3")
        got = p.extract("%s\n%s\n%s\n" % (VLESS, text, tt), paste=True, tt=True)
        self.assertEqual(sorted(got), sorted([VLESS, tt, dict((n, w) for n, w, _ in tomls())["export.toml"]]))

    def test_subscription_never_reads_toml(self):
        """A subscription of exits (exitsubs.keys_of — extract_report without paste) takes no TOML; the update too."""
        p = parser()
        text = dict((n, t) for n, _, t in tomls())["client.toml"]
        self.assertEqual(p.extract(text, tt=True), [])
        self.assertEqual(p.extract_report(text, tt=True), ([], []))
        with self.assertRaises(KaskadError):
            exitsubs.keys_of(text, p)
        tt = link_of("own_domain_le")
        self.assertEqual(p.extract_report(text + "\n" + tt + "\n", tt=True), ([tt], []))  # tt:// of a subscription
        # — taken by a caller that keeps it (the core after the joint С-6 of SPEC-TT §9.2 passes tt=True)


class NoTomlModuleTest(Quiet):
    """Without the TOML module of Python 3.11 (and tomli): the parser loads, vless:// and tt:// are read, a TOML — toml_unsupported."""

    def test_without_the_module(self):
        p = parser()
        text = tomls()[0][2]
        with NoToml():
            self.assertIsNone(p._toml_mod())
            good, skipped = p.extract_report("%s\n%s\n%s" % (VLESS, link_of("own_domain_le"), text), paste=True,
                                             tt=True)
            self.assertEqual(good, [VLESS, link_of("own_domain_le")])
            self.assertEqual([x["code"] for x in skipped], ["toml_unsupported"])
            self.assertEqual(p.extract(VLESS), [VLESS])

    def test_the_module_loads_without_it(self):
        import importlib.util
        with NoToml():
            spec = importlib.util.spec_from_file_location("ep_x1_notoml", parser().__file__)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            self.assertEqual(m.link_problem(link_of("own_domain_le")), "")
            self.assertEqual(m.tt_from_toml(tomls()[0][2]), (None, "toml_unsupported"))


class RoundTest(unittest.TestCase):
    """ttlink.encode ↔ tt_fields of the parser, ttlink.decode; version 1, the tags in the order of the server 1.1.0."""

    def test_round(self):
        p = parser()
        for f in FIELDS:
            line = ttlink.encode(f)
            self.assertEqual(p.link_problem(line), "")
            self.assertEqual(p.tt_fields(line), f)
            self.assertEqual(ttlink.decode(line), f)
            self.assertEqual(ttlink.encode(p.tt_fields(line)), line)

    def test_version_one_and_the_order_of_the_server(self):
        line = ttlink.encode(FIELDS[0])
        raw = base64.urlsafe_b64decode(line[6:] + "=" * (-len(line[6:]) % 4))
        # DEEP_LINK.md, python_compat.rs (the minimal config): 00 01 01, 01 hostname, 05 username, 06 password, 02 address
        self.assertEqual(raw, b"\x00\x01\x01" + b"\x01\x0fvpn.example.com" + b"\x05\x05alice" + b"\x06\x09secret123"
                         + b"\x02\x0f203.0.113.5:443")
        self.assertTrue(line.startswith("tt://?") and "=" not in line)

    def test_encode_refuses_what_is_no_key(self):
        for bad in ({}, dict(FIELDS[0], addresses=[]), dict(FIELDS[0], password=""), dict(FIELDS[0], has_ipv6="no"),
                    dict(FIELDS[0], upstream_protocol="quic"), dict(FIELDS[0], certificate="not a pem"),
                    dict(FIELDS[0], dns_upstreams="1.1.1.1")):
            with self.assertRaises(ValueError):
                ttlink.encode(bad)

    def test_decode_refuses(self):
        for name in ("own_version3", "own_sub_only", "own_auth_key", "own_padding", "own_std_base64", "own_trailing_bits",
                     "own_cut_tlv", "own_varint_9_bytes", "own_tag_over_255", "own_65_entries", "own_no_password",
                     "own_bad_bool", "own_bad_protocol", "own_too_long"):
            with self.assertRaises(ValueError, msg=name):
                ttlink.decode(link_of(name))


SECRET_TOML = [
    ('password = "s3cr3t-basic\\"q"', "s3cr3t-basic"),
    ("password = 's3cr3t-literal'", "s3cr3t-literal"),
    ('password = """s3cr3t-multi\nline-two-s3cr3t"""', ("s3cr3t-multi", "line-two-s3cr3t")),
    ("password = '''s3cr3t-lit-multi\nlit-two-s3cr3t'''", ("s3cr3t-lit-multi", "lit-two-s3cr3t")),
    ('password="s3cr3t-nospace"', "s3cr3t-nospace"),
    ('password = "s3cr3t-unclosed', "s3cr3t-unclosed"),
    ('endpoint.password = "s3cr3t-dotted"', "s3cr3t-dotted"),
    ('endpoint = { hostname = "h.example.com", password = "s3cr3t-inline" }', "s3cr3t-inline"),
    ('"password" = "s3cr3t-quoted-key"', "s3cr3t-quoted-key"),
    ('client_random_auth_key = "s3cr3t-authkey"', "s3cr3t-authkey"),
    ('subscription_url = "https://u:s3cr3t-sub@s.example.com/x"', "s3cr3t-sub"),
]


class RedactTest(unittest.TestCase):
    """util.redact (python) and egress_redact (bash): tt:// whole, the password of TOML in every form, a mixed paste."""

    def setUp(self):
        use_lang("ru")
        self.addCleanup(use_lang, "ru")

    def secrets(self):
        out = []
        for _, _, line in links():
            body = line.split("://", 1)[1].lstrip("?")
            if len(body) >= 8:
                out.append(body[:24])
        return out

    def mixed(self):
        toml = dict((n, t) for n, _, t in tomls())["client.toml"]
        return "%s\n%s\n%s\nhostname = \"vpn.example.com\"\n" % (VLESS, toml, link_of("up_name_dns"))

    def check(self, out, src):
        for s in self.secrets():
            self.assertNotIn(s, out)
        for _, s in SECRET_TOML:
            for x in (s if isinstance(s, tuple) else (s,)):
                self.assertNotIn(x, out)
        self.assertNotIn('literal\\pass', out)                                 # client.toml
        if VLESS in src:
            self.assertNotIn("99999999-8888", out)                              # the uuid of the vless key
            self.assertIn("#Vless-name", out)                                   # the name of an exit stays
        if 'hostname = "vpn.example.com"' in src:
            self.assertIn('hostname = "vpn.example.com"', out)                 # no secret

    def test_python(self):
        for _, _, line in links():
            if len(line) < 12:
                continue                                                        # «tt://?» — nothing to hide
            out = util.redact("ключ %s в пуле" % line)
            self.assertTrue(out.startswith("ключ tt://<скрыт>") or out.startswith("ключ TT://<скрыт>"), out)
            self.assertTrue(out.endswith(" в пуле"), out)
        for text, _ in SECRET_TOML:
            out = util.redact(text)
            self.check(out, text)
            self.assertIn("<скрыт>", out)
        text = self.mixed() + "\n".join(t for t, _ in SECRET_TOML)
        self.check(util.redact(text), text)
        self.assertEqual(util.redact('username = "alice"\npassword_hint = 1'), 'username = "alice"\npassword_hint = 1')

    def test_bash(self):
        text = "\n".join("skip %s" % l for _, _, l in links()) + "\n"
        out = bash_redact(text)
        self.assertEqual(len(out.splitlines()), len(links()))
        for s in self.secrets():
            self.assertNotIn(s, out)
        for text, _ in SECRET_TOML:
            out = bash_redact(text + "\n")
            self.check(out, text)
            self.assertIn("<скрыт>", out)
        text = self.mixed() + "\n".join(t for t, _ in SECRET_TOML) + "\nafter = 1\n"
        out = bash_redact(text)
        self.check(out, text)
        self.assertIn("after = 1", out)                                         # a multi-line value closed — the rest stays
        self.assertEqual(bash_redact('username = "alice"\n'), 'username = "alice"\n')


class RevX1Test(Quiet):
    """REV-3317-TT-X1: З-1 — a key of TrustTunnel in a subscription of the core before the joint С-6 is told, never lost
    silently and never with the words of AmneziaWG (extract_report without ``tt``); П-2 — a paste of TOML with a BOM,
    words before it, a config of AmneziaWG next to it; П-3 — no DNS for keys that are not taken, a limit with ``tt``;
    П-4 — a varint longer than it needs (fixtures own_varint_long_*: test_codes_word_for_word)."""

    def test_subscription_tells_tt(self):
        """Since the joint (SPEC-TT §3.2: ``extract`` takes the lines tt:// of the pool and of the subscriptions of the
        exits) a subscription brings the keys of TrustTunnel; a bad one is left out with the words of TrustTunnel."""
        p = parser()
        tt = [link_of("own_domain_le"), link_of("own_h3")]
        skipped = []
        self.assertEqual(exitsubs.keys_of("%s\n%s\n%s\n" % (tt[0], VLESS, tt[1]), p, skipped), [tt[0], VLESS, tt[1]])
        self.assertEqual(skipped, [])
        self.assertEqual(exitsubs.keys_of("\n".join(tt) + "\n", p), tt)       # only tt:// — the keys, not «no keys»
        skipped = []                                                          # a bad key of TrustTunnel: not AmneziaWG
        self.assertEqual(exitsubs.keys_of("%s\n%s\n" % (link_of("up_crp_private"), VLESS), p, skipped), [VLESS])
        self.assertEqual(skipped, ["tt:bad_addr"])
        with use_lang("ru"):
            self.assertIn("TrustTunnel", exitsubs.skip_why(skipped))
            self.assertNotIn("AmneziaWG", exitsubs.skip_why(skipped))
        with mock.patch.object(p, "PARSER_VERSION", 28):                    # a parser before 29 on disk: as before
            skipped = []
            self.assertEqual(exitsubs.keys_of("%s\n%s\n" % (tt[0], VLESS), p, skipped), [VLESS])
            self.assertEqual(skipped, ["unsupported_scheme:TrustTunnel"])

    def test_report_without_tt(self):
        p = parser()
        good, skipped = p.extract_report("%s\n%s\n%s\n" % (link_of("own_domain_le"), VLESS, link_of("own_version3")))
        self.assertEqual(good, [VLESS])
        self.assertEqual([(x["code"], x["name"]) for x in skipped], [("unsupported_scheme", "TrustTunnel")] * 2)
        self.assertEqual(p.extract(link_of("own_domain_le")), [])
        if have_toml():                                                       # a pasted TOML: the same
            text = dict((n, t) for n, _, t in tomls())["client.toml"]
            good, skipped = p.extract_report(text, paste=True)
            self.assertEqual((good, [(x["code"], x["name"]) for x in skipped]),
                             ([], [("unsupported_scheme", "TrustTunnel")]))

    def test_toml_next_to_awg(self):
        if not have_toml():
            self.skipTest("no module of TOML in this Python")
        from tests.fakes_gw import awg_conf
        p = parser()
        text = dict((n, t) for n, _, t in tomls())["client.toml"]
        want = dict((n, w) for n, w, _ in tomls())["client.toml"]
        for paste in (text + "\n" + awg_conf(3), awg_conf(3) + "\n" + text):
            good, skipped = p.extract_report(paste, paste=True, tt=True)
            self.assertEqual(skipped, [])
            self.assertEqual(sorted(l[:6] for l in good), ["awg://", "tt://?"])
            self.assertIn(want, good)

    def test_no_dns_for_keys_not_taken(self):
        import socket
        p = parser()
        keys = []
        for k in range(9):                                                    # 9 keys × 8 names = 72 names
            f = dict(FIELDS[0], addresses=["a%d-%d.example.com:443" % (k, i) for i in range(8)], username="u%d" % k)
            keys.append(ttlink.encode(f))
        asked = []
        real = socket.getaddrinfo

        def fake(host, *a, **kw):
            asked.append(host)
            return [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", ("203.0.113.77", 0))]
        text = "\n".join(keys) + "\n"
        try:
            socket.getaddrinfo = fake
            p._dns_cache.clear()
            good, skipped = p.extract_report(text)
            self.assertEqual((good, len(skipped)), ([], 9))
            self.assertEqual([h for h in asked if h.endswith(".example.com")], [])
            p._dns_cache.clear()
            good, skipped = p.extract_report(text, tt=True)
            self.assertEqual((len(good), skipped), (9, []))
            names = [h for h in asked if h.endswith(".example.com")]
            self.assertEqual(len(names), p.TT_DNS_NAMES)                      # one batch, no name asked alone after it
            self.assertEqual(len(set(names)), len(names))
        finally:
            socket.getaddrinfo = real
            p._dns_cache.clear()


if __name__ == "__main__":
    unittest.main()
