"""Synthetic proxy imports through the local panel and fake node. No provider files, DNS or external services."""

import base64
import io
import json
import unittest
import zipfile
from unittest import mock

from kaskad import snapshot
from kaskad.gw import exits, exitsubs, ops, proxy_import as imp, subfetch
from kaskad.panel import server
from tests.fakes_gw import write_ru_pool
from tests.panel.panelcase import PanelCase


ADD = "/api/gw/exits/proxy"
PREVIEW = ADD + "/preview"
USER = "syntheticUser"
PASSWORD = "syntheticPassword"
RAW = "198.51.100.12:1080:%s:%s" % (USER, PASSWORD)
LINK = "socks5://%s:%s@198.51.100.12:1080?udp=0" % (USER, PASSWORD)
HTTP = "http://%s:%s@198.51.100.12:1080" % (USER, PASSWORD)
HEADER = "Proxy Details,IP,Protocol,is open UDP"
CSV = (HEADER + "\r\n" + RAW + ",198.51.100.12,HTTP / SOCKS5,yes\r\n"
       + "198.51.100.13:3128,198.51.100.13,HTTP,yes\r\n")


def upload(fmt, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return {"format": fmt, "file_b64": base64.b64encode(data).decode("ascii")}


def book(sheet=None, extra=()):
    """A tiny workbook. First sheet by relationship (sheet2.xml), shared / inline strings, and a sparse row."""
    content = io.BytesIO()
    with zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as f:
        f.writestr("xl/workbook.xml", '<workbook xmlns:r="urn:rels"><sheets><sheet r:id="r1"/></sheets></workbook>')
        f.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships><Relationship Id="r1" Target="/xl/worksheets/sheet2.xml"/></Relationships>')
        f.writestr("xl/sharedStrings.xml", '<sst xmlns="urn:spreadsheet">' +
                   ''.join('<si><t>%s</t></si>' % key for key in HEADER.split(",") + [RAW]) + '</sst>')
        f.writestr("xl/worksheets/sheet2.xml", sheet or (
            '<worksheet xmlns="urn:spreadsheet"><sheetData><row r="1">'
            + ''.join('<c t="s"><v>%d</v></c>' % i for i in range(4)) +
            '</row><row r="4"><c r="A4" t="s"><v>4</v></c>'
            '<c r="C4" t="inlineStr"><is><r><t>HTTP / </t></r><r><t>SOCKS5</t></r></is></c>'
            '<c r="D4" t="b"><v>1</v></c></row></sheetData></worksheet>'))
        for key, value in extra:
            f.writestr(key, value)
    return upload("xlsx", content.getvalue())


class ParseTest(unittest.TestCase):
    def test_roundtrip_raw_and_uri_formats(self):
        for line in (RAW, LINK, "%s:%s@198.51.100.12:1080" % (USER, PASSWORD), LINK.replace("socks5:", "socks:")):
            [(item, canonical)] = imp.rows({"key": line})
            self.assertEqual(canonical, LINK)
            self.assertFalse(item["udp"])
            self.assertNotIn(USER, str(item))
            self.assertNotIn(PASSWORD, str(item))
        body = {"key": "socks5://u%40x:%E2%98%83%20%3A@[2001:db8::10]:1080?udp=1#Office%202"}
        [(item, canonical)] = imp.rows(body)
        self.assertEqual((item["where"], item["name"], item["udp"]), ("[2001:db8::10]:1080", "Office 2", True))
        self.assertEqual(imp.parse_link(canonical), dict(proto="socks5", host="2001:db8::10", port=1080,
                                                        user="u@x", password="☃ :", udp=True, name="Office 2"))
        [(item, canonical)] = imp.rows({"key": "[2001:db8::2]:8080:a:b:c@%$?#/;", "proto": "http"})
        self.assertEqual(imp.parse_link(canonical)["password"], "b:c@%$?#/;")
        self.assertEqual(item["proto"], "http")
        self.assertFalse(subfetch._is_link(canonical))
        # The linked title of the exit is public in other views too.
        for secret in (USER, PASSWORD):
            [(item, line)] = imp.rows({"key": LINK + "#Label-" + secret})
            self.assertFalse(item["name"])
            self.assertFalse(imp.parse_link(line)["name"])
        [(item, line)] = imp.rows({"key": USER + ":123:part@198.51.100.1:8080"})
        self.assertNotIn(USER, str(item))
        self.assertFalse(line)

    def test_http_is_never_a_subscription_or_udp_exit(self):
        [(item, line)] = imp.rows({"key": HTTP, "proto": "socks5"})
        self.assertEqual(line, HTTP.replace("http:", "http-proxy:"))
        self.assertEqual((item["udp"], item["proto"]), (False, "http"))
        self.assertFalse(exits.is_subscription(line))
        for body in ({"key": RAW, "proto": "http", "udp": "on"}, {"key": HTTP + "?udp=1"}):
            [(item, line)] = imp.rows(body)
            self.assertIn("TCP", item["problem"])
            self.assertEqual(line, "")

    def test_csv_tab_txt_and_xlsx(self):
        for body in ({"key": "\ufeff" + CSV}, upload("csv", CSV.replace(",", ";")), upload("txt", CSV),
                     {"key": CSV.replace(",", "\t")}):
            [(a, line), (b, _)] = imp.rows(body)
            self.assertEqual((a["row"], a["proto"], a["udp"]), (2, "socks5", True))
            self.assertEqual((b["row"], b["proto"], b["udp"]), (3, "http", False))
            self.assertTrue(imp.parse_link(line)["udp"])
            self.assertEqual(imp.rows(dict(body, proto="http"))[0][0]["proto"], "http")
            self.assertFalse(imp.rows(dict(body, udp="off"))[0][0]["udp"])
        [(x, link)] = imp.rows(book())
        self.assertEqual((x["row"], x["udp"], x["proto"]), (4, True, "socks5"))
        self.assertEqual(link, LINK[:-1] + "1")
        [(a, link)] = imp.rows(upload("csv", 'IP,Port,Login,Password,Protocol,UDP\n2001:db8::2,88,uu,"a,b",SOCKS5,0'))
        self.assertEqual((a["where"], imp.parse_link(link)["password"]), ("[2001:db8::2]:88", "a,b"))
        self.assertEqual(imp.rows({"key": "# comment\n\n198.51.100.9:1080", "udp": "on"})[0][0]["row"], 3)

    def test_invalid_rows_and_unsafe_uri_are_secret_free(self):
        bad = ["http://%s:%%GG@198.51.100.5:80" % USER, "socks5://user:%FF@198.51.100.1:89",
               "http://user:%0D%0A@host:80", "http://u:pass@host:0", "http://host:65536",
               "socks5://[fe80::1%25eth0]:80", "socks5://user@host:1080", "http://user:pass@host:80/sub",
               "socks5://127.1:80", "socks5://127.0.0.1:80", "http://metadata.google.internal:80",
               "http://proxy.local:8080", "socks5://test.home.arpa:1080", "socks5://single:1080",
               "http://[::1]:8080", "socks5://[dead]:8080", "socks5://0x7f000001:80", "http://[::ffff:127.0.0.1]:80",
               "socks5://test:abc@host:1080?udp=2", "http://example.org/", "socks5://host:89#bad%0Alabel",
               "socks5://%s:%s@198.51.100.3:1080" % (USER, "q" * 256)]
        for line in bad:
            with self.assertRaises(ValueError) as error:
                imp.parse_link(line)
            self.assertNotIn(USER, str(error.exception))
        for item, link in imp.rows({"key": "\n".join(bad + ["/etc/passwd", RAW.replace(":1080", ":bad")])}):
            self.assertFalse(link)
            self.assertTrue(item["problem"])
            self.assertNotIn(PASSWORD, str(item))
            self.assertNotIn(USER, str(item))

    def test_bad_files_limits_and_xml_defences(self):
        bodies = [{}, {"key": "", "proto": []}, {"key": RAW, "udp": True}, {"key": " \n# none"},
                  {"key": RAW, **upload("txt", RAW)}, {"file_b64": "!!!", "format": "csv"},
                  upload("csv", b"\xff\x00"), upload("txt", b"X" * (imp.FILE_MAX + 1)),
                  upload("xlsx", b"PK..."), upload("txt", (RAW + "\n") * (imp.ROWS_MAX + 1)),
                  book("<!DOCTYPE x [<!ENTITY data 'x'>]><x>&data;</x>"),
                  book("<x>" + " " * (4 * 1024 * 1024) + "</x>"),
                  book("<worksheet><sheetData><row><c><f>1+1</f><v>2</v></c></row></sheetData></worksheet>"),
                  book("<worksheet><sheetData><row><c r='XFD3'/></row></sheetData></worksheet>"),
                  book(extra=[("unused%d" % i, "") for i in range(260)])]
        for i, body in enumerate(bodies):
            with self.subTest(index=i), self.assertRaises(imp.Invalid):
                imp.rows(body)


class ProxyPanelTest(PanelCase):
    def setUp(self):
        super().setUp()
        self.gateway()
        patch = mock.patch.object(server, "log")
        self.journal = patch.start()
        self.addCleanup(patch.stop)

    def no_secrets(self, *docs):
        argv = [call[0] for call in self.w.runner.calls]
        public = str(argv) + str(self.journal.call_args_list) + json.dumps(docs)
        try:
            public += self.read("/var/log/kaskad.log")
        except OSError:
            pass
        self.assertNotIn(USER, public)
        self.assertNotIn(PASSWORD, public)

    def test_mixed_import_and_duplicate_in_file_and_both_pools(self):
        write_ru_pool([LINK.replace(".12:", ".15:")])
        values = [RAW, LINK[:-1] + "1", RAW.replace(".12:", ".15:"), HTTP, "bad-" + PASSWORD,
                  "socks5://[2001:db8::3]:9090?udp=1"]
        body = {"key": "\n".join(values)}
        before = snapshot.generation()
        with mock.patch.object(subfetch, "expand", side_effect=AssertionError("no subscription fetch")):
            preview = self.ok("POST", PREVIEW, body)
            self.assertEqual(snapshot.generation(), before)
            items = preview["items"]
            self.assertEqual([x["row"] for x in items], list(range(1, 7)))
            self.assertEqual([x["in_pool"] for x in items], [False, True, True, False, False, False])
            self.assertTrue(items[4]["problem"])
            self.assertFalse(any(x.get("problem") for x in items[:4] + items[5:]))
            self.assertFalse(hasattr(self.w.script, "add_inputs"))
            result = self.ok("POST", ADD, body)
        self.assertEqual(len(result["added"]), 3)
        self.assertEqual([x["result"] for x in result["results"]],
                         ["added", "in_pool", "in_pool", "added", "not_added", "added"])
        self.assertEqual(len(self.w.script.add_inputs), 1)
        self.assertEqual(self.w.script.add_inputs[0].splitlines(), [LINK, HTTP.replace("http:", "http-proxy:"), values[-1]])
        self.assertGreater(snapshot.generation(), before)
        repeated = self.err(409, "POST", ADD, {"key": RAW})
        again = self.ok("POST", PREVIEW, body)
        self.assertTrue(again["items"][0]["in_pool"])
        self.no_secrets(preview, result, repeated, again, self.ok("GET", "/api/gw/exits"))

    def test_xlsx_import_with_udp_edit_and_recheck(self):
        body = book()
        preview = self.ok("POST", PREVIEW, body)
        result = self.ok("POST", ADD, body)
        self.assertEqual(len(result["added"]), 1)
        eid = result["added"][0]["id"]
        self.assertEqual(eid, preview["items"][0]["id"])
        endpoint = "/api/gw/exits/%s/edit" % eid
        rev = self.ok("GET", "/api/gw/exits")["rev"]
        self.err(400, "PUT", endpoint, {"rev": rev, "udp": "false"})
        self.err(400, "PUT", endpoint, {"rev": rev, "udp": None})
        updated = self.ok("PUT", endpoint, {"rev": rev, "udp": False})
        self.assertTrue(updated["changed"])
        self.assertIn(LINK, exits.pool_lines())
        self.assertNotIn(LINK[:-1] + "1", exits.pool_lines())
        self.no_secrets(preview, result, updated)

    def test_auth_csrf_and_invalid_input_skip_the_script(self):
        for endpoint in (PREVIEW, ADD):
            self.err(401, "POST", endpoint, {"key": RAW}, tunnel=False)
            self.err(403, "POST", endpoint, {"key": RAW}, csrf=False)
            for body in (upload("xlsx", RAW), {"key": RAW, "udp": 1}, {"key": RAW, "proto": "socks4"}):
                self.no_secrets(self.err(400, "POST", endpoint, body))
        self.no_secrets(self.err(400, "POST", ADD, {"key": HTTP, "udp": "on"}))
        self.assertFalse(hasattr(self.w.script, "add_inputs"))

    def test_script_diagnostics_do_not_leak(self):
        self.w.script.add_result = (1, "Ошибка %s %s\n" % (USER, PASSWORD), "")
        self.no_secrets(self.err(400, "POST", ADD, upload("txt", RAW)))
        self.w.script.add_result = (0, "⚠ %s %s\n" % (USER, PASSWORD), "")
        self.no_secrets(self.ok("POST", ADD, {"key": RAW}))

    def test_maximum_and_duplicate_rows_before_capacity(self):
        # Two existing exits in the fixture. Only one new row will fit.
        body = upload("csv", HEADER + "\n" + RAW + ",,HTTP / SOCKS5,1\n" + RAW + ",,SOCKS5,0\n" + HTTP + ",,HTTP,0")
        with mock.patch.object(exitsubs, "POOL_MAX", 3):
            preview = self.ok("POST", PREVIEW, body)
            self.assertTrue(preview["items"][1]["in_pool"])
            self.assertIn("3", preview["items"][2]["problem"])
            result = self.ok("POST", ADD, body)
            self.assertEqual([x["result"] for x in result["results"]], ["added", "in_pool", "not_added"])
            self.assertEqual(len(exits.pool_lines()), 3)
        self.no_secrets(preview, result)

    def test_unexpected_decoder_or_backend_failure_cannot_print_payload(self):
        for endpoint, fn in ((PREVIEW, "exit_preview"), (ADD, "exit_add")):
            with mock.patch.object(ops, fn, side_effect=RuntimeError(RAW)):
                self.no_secrets(self.err(500, "POST", endpoint, {"key": RAW}))

    def test_pending_domestic_group_then_import_to_its_pool(self):
        self.w.runner.on(["systemd-run"], lambda argv, inp: (0, "", ""))
        rev = self.ok("GET", "/api/gw/exits")["rev"]
        body = {"key": RAW + "\n" + HTTP}
        with mock.patch.object(exits, "RU_MAX", 1):
            pending = self.ok("POST", PREVIEW, dict(body, role="ru"))
            self.assertTrue(pending["items"][1]["problem"])
        self.err(400, "POST", ADD, dict(body, role="ru"))
        group = self.ok("POST", "/api/gw/groups", {"role": "ru", "name": "Home", "rev": rev})["id"]
        before = exits.pool_lines()
        added = self.ok("POST", ADD, dict(body, group=group))
        self.assertEqual(len(added["added"]), 2)
        self.assertEqual(exits.pool_lines(), before)
        self.assertEqual(exits.pool_lines("ru"), [LINK, HTTP.replace("http:", "http-proxy:")])
        self.no_secrets(added, pending)

    def test_large_preview_reports_every_row_without_committing(self):
        body = upload("txt", "\n".join("198.51.100.12:%d:%s:%s" % (3000 + n, USER, PASSWORD)
                                        for n in range(imp.ROWS_MAX)))
        before = exits.pool_lines()
        preview = self.ok("POST", PREVIEW, body)
        self.assertEqual(len(preview["items"]), imp.ROWS_MAX)
        ready = [item for item in preview["items"] if not item.get("problem") and not item["in_pool"]]
        self.assertEqual(len(ready), exitsubs.POOL_MAX - len(before))
        self.assertEqual(ready[-1]["row"], len(ready))
        self.assertEqual(exits.pool_lines(), before)
        self.no_secrets(preview)
