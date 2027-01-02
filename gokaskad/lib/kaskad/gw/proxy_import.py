"""Local SOCKS5 / HTTP proxy import. Never fetch a URL or open a path supplied by the client.

Only the *second* element of each (preview row, pool line) pair returned by rows() contains secrets.
The HTTP pool scheme is deliberately distinct from the scheme of a subscription.
"""

import base64
import csv
import io
import ipaddress
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

from ..i18n import tr


FILE_MAX = 700 * 1024             # base64 + JSON fits inside the panel's normal 1 MiB limit
ROWS_MAX = 500
COLS_MAX = 128
LINE_MAX = 4096
_URI = {"socks5": "socks5", "socks": "socks5", "http": "http", "http-proxy": "http"}
_ENDPOINT = r"(\[[0-9a-fA-F.]*:[0-9a-fA-F:.]*\]|[^:@/?#\[\]\s]+):([0-9]{1,5})"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TRUE = ("1", "true", "yes", "y", "on", "open", "да", "открыт", "+")      # i18n: skip — table data
_FALSE = ("0", "false", "no", "n", "off", "closed", "нет", "закрыт", "-")  # i18n: skip — table data


class Invalid(ValueError):
    """Only a fixed catalog key can reach an error, never the exception of a decoder."""

    def __init__(self, code="bad_row"):
        super().__init__(tr("gw_proxy_import." + code, kb=FILE_MAX // 1024, rows=ROWS_MAX))


def _flag(value):
    flag = value.strip().lower()
    if flag in _TRUE:
        return True
    if flag in _FALSE:
        return False
    raise Invalid("bad_udp")


def _host(raw):
    if "%" in raw:
        raise Invalid()
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        name = (raw[:-1] if raw.endswith(".") else raw).lower()
        parts = name.split(".")
        if (len(name) > 253 or len(parts) < 2 or not all(_LABEL.fullmatch(p) for p in parts)
                or not re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]{2,59}", parts[-1])
                or name in ("localhost.localdomain", "home.arpa")
                or name.endswith((".localhost", ".localhost.localdomain", ".internal", ".local", ".home.arpa"))):
            raise Invalid() from None
        return name
    if (ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved
            or (ip.version == 4 and not ip.packed[0]) or (ip.version == 6 and ip.ipv4_mapped)):
        raise Invalid()
    return str(ip)


def _record(proto, host, port, user="", password="", udp=False, name=""):
    if (not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535
            or bool(user) != bool(password) or (proto == "http" and ":" in user)):
        raise Invalid()
    for value in (user, password, name):
        if len(value.encode()) > 255 or not value.isprintable():
            raise Invalid()
    if udp and proto == "http":
        raise Invalid("http_udp")
    # Labels are public throughout the panel. Some exports duplicate their login or password in the fragment.
    if user and (user in name or password in name):
        name = ""
    return dict(proto=proto, host=_host(host), port=int(port), user=user, password=password, udp=udp, name=name)


def _decode(value):
    if re.search("%(?![a-fA-F0-9]{2})", value):
        raise Invalid()
    return urllib.parse.unquote(value, errors="strict")


def _uri(line, udp):
    scheme, sep, rest = line.partition("://")
    proto = _URI.get(scheme.lower())
    if not sep or not proto or len(line) > LINE_MAX or not line.isprintable() or " " in line:
        raise Invalid()
    rest, _, name = rest.partition("#")
    rest, sep, query = rest.partition("?")
    if "@" in name or "#" in name or (sep and not query.lower().startswith("udp=")):
        raise Invalid()
    declared = _flag(query[4:]) if sep else False
    auth, at, endpoint = rest.rpartition("@")
    user, colon, password = auth.partition(":")
    match = re.fullmatch(_ENDPOINT + "/?", endpoint)
    if (not match or (at and not (user and colon and password)) or "@" in auth or "/" in auth):
        raise Invalid()
    return _record(proto, match[1].strip("[]"), match[2], _decode(user), _decode(password),
                   udp=declared if udp is None else udp, name=_decode(name))


def parse_link(line):
    """Parse one URI into fields for the gateway. A malformed URI always raises a secret-free ValueError."""
    try:
        if isinstance(line, str):
            return _uri(line, None)
    except Invalid:
        raise
    except ValueError:
        pass
    raise Invalid()


def _endpoint(rec):
    host = rec["host"]
    return ("[%s]:%s" if ":" in host else "%s:%s") % (host, rec["port"])


def to_link(rec):
    def quote(key):
        return urllib.parse.quote(rec[key], safe="")
    auth = "%s:%s@" % (quote("user"), quote("password")) if rec["user"] else ""
    uri = ("http-proxy://" if rec["proto"] == "http" else "socks5://") + auth + _endpoint(rec)
    if rec["proto"] == "socks5":
        uri += "?udp=%d" % rec["udp"]
    return uri + ("#" + quote("name") if rec["name"] else "")


def _protocol(value, fallback):
    options = {p.strip() for p in re.split(r"[/,|+]", value.lower())}
    if options in ({""}, {"http", "socks5"}):
        return "socks5" if fallback == "auto" else fallback
    if not options <= {"socks5", "http"}:
        raise Invalid("protocol")
    return "socks5" if "socks5" in options else "http"


def _proxy(fields, proto, udp):
    value = fields.get("details", "").strip()
    force = None if udp == "auto" else udp == "on"
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
        rec = _uri(value, force)
        if (rec["proto"] == "socks5" and force is None and "?" not in value.split("#")[0] and fields.get("udp")):
            rec["udp"] = _flag(fields["udp"])
        return rec
    proto = _protocol(fields.get("protocol", ""), proto)
    if force is None:
        force = bool(proto == "socks5" and fields.get("udp") and _flag(fields["udp"]))
    user, password = fields.get("user", ""), fields.get("password", "")
    if not value:
        host, port = fields.get("host", "").strip(), fields.get("port", "").strip()
        if ":" in host and host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        return _record(proto, host, port, user, password, force)
    # Bind the address first for host:port:login:password. Everything after login is literal, including @ and :.
    match = re.fullmatch(_ENDPOINT + r":([^:]+):(.+)", value)
    if match:
        # Ambiguous login:123:...@host:port could expose the login as a host. Require URL encoding here.
        if "@" in value and re.fullmatch(_ENDPOINT, value.rpartition("@")[2]):
            raise Invalid()
        user, password = match[3], match[4]
    elif "@" in value:
        auth, _, endpoint = value.rpartition("@")
        user, _, password = auth.partition(":")
        match = re.fullmatch(_ENDPOINT, endpoint)
        if not user or not password:
            raise Invalid()
    else:
        match = re.fullmatch(_ENDPOINT, value)
    if not match:
        raise Invalid()
    return _record(proto, match[1].strip("[]"), match[2], user, password, force)


# The first worksheet and, when present, its shared strings. No extraction to disk, external links, macros or
# formula evaluation. Bound the *expanded* XML, the number of elements and the values referenced by sparse cells.
def _xml(book, path):
    part = book.getinfo(path)
    if (part.file_size > 4 * 1024 * 1024 or part.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
            or part.flag_bits & 1):
        raise Invalid("xlsx")
    data = book.read(part).decode("utf-8-sig")
    if "<!" in data or "\x00" in data or data.count("<") > 140000:
        raise Invalid("xlsx")
    return ET.fromstring(data)


def _rich_text(node):
    return "".join(t.text or "" for t in node.iter() if t.tag.rsplit("}", 1)[-1] == "t")


def _sheet(book):
    # Most files use sheet1.xml. A renamed or re-ordered worksheet is identified by its workbook relationship.
    if "xl/workbook.xml" not in book.namelist():
        return "xl/worksheets/sheet1.xml"
    sheet = _xml(book, "xl/workbook.xml").find("{*}sheets/{*}sheet")
    rid = next(v for k, v in sheet.attrib.items() if k.endswith("}id"))
    for link in _xml(book, "xl/_rels/workbook.xml.rels"):
        if link.get("Id") == rid and link.get("TargetMode") != "External":
            target = link.get("Target", "")
            if re.fullmatch(r"(/?xl/)?worksheets/[A-Za-z0-9_.-]+\.xml", target):
                return "xl/worksheets/" + target.split("/")[-1]
    raise Invalid("xlsx")


def _xlsx(raw):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as book:
            names = book.namelist()
            if len(names) > 256 or len(names) != len(set(names)):
                raise Invalid("xlsx")
            strings = []
            if "xl/sharedStrings.xml" in names:
                strings = [_rich_text(si) for si in _xml(book, "xl/sharedStrings.xml").findall("{*}si")]
            root = _xml(book, _sheet(book))
        size = 0
        for pos, row in enumerate(root.findall("{*}sheetData/{*}row"), 1):
            values = []
            for cell in row.findall("{*}c"):
                if cell.get("r"):
                    letters = re.fullmatch(r"([A-Z]{1,3})[0-9]{1,7}", cell.get("r"))[1]
                    col = 0
                    for letter in letters:
                        col = col * 26 + ord(letter) - 64
                    if col <= len(values) or col > COLS_MAX:
                        raise Invalid("xlsx")
                    values.extend([""] * (col - 1 - len(values)))
                if len(values) >= COLS_MAX or cell.find("{*}f") is not None:
                    raise Invalid("xlsx")
                value = cell.findtext("{*}v", "")
                if cell.get("t") == "s":
                    if not re.fullmatch("[0-9]{1,6}", value):
                        raise Invalid("xlsx")
                    value = strings[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = _rich_text(cell)
                size += len(value)
                if size > FILE_MAX:
                    raise Invalid("too_big")
                values.append(value)
            num = row.get("r", str(pos))
            if not re.fullmatch("[1-9][0-9]{0,6}", num):
                raise Invalid("xlsx")
            yield int(num), values
    except Invalid:
        raise
    except Exception:    # zipfile / XML / codec errors may include file names, values or XML fragments
        raise Invalid("xlsx") from None


_COLUMNS = {
    "details": ("proxydetails", "proxy", "прокси"),          # i18n: skip — table headers
    "host": ("ip", "host", "address", "ipaddress", "адрес"),  # i18n: skip — table headers
    "port": ("port", "порт"),                                 # i18n: skip — table headers
    "user": ("login", "username", "user", "логин"),            # i18n: skip — table headers
    "password": ("password", "pass", "pwd", "пароль"),         # i18n: skip — table headers
    "protocol": ("protocol", "scheme", "proto", "протокол"),   # i18n: skip — table headers
    "udp": ("udp", "isopenudp", "udpopen", "udpactive", "udpsupport"),
}


def _header(cells):
    names = [re.sub(r"[\s_-]+", "", s.lower()) for s in cells]
    cols = {key: names.index(alias) for key, aliases in _COLUMNS.items() for alias in aliases if alias in names}
    return cols if "details" in cols or ("host" in cols and "port" in cols) else {}


def _text(text, csv_file):
    if "\x00" in text or "\ufffd" in text:
        raise Invalid("bad_file")
    # A comma or semicolon may be part of a password. For pasted text, split only a table headed by known
    # columns, an unambiguous host,port row, or a tab-separated spreadsheet.
    sample = next((s for s in io.StringIO(text, newline=None) if s.strip() and not s.lstrip().startswith("#")), "")
    delim = None
    for sep in ("\t", ";", ","):
        if sep not in sample:
            continue
        first = next(csv.reader([sample], delimiter=sep))
        if (_header(first) or sep == "\t" or (len(first) > 1 and re.fullmatch(r"[0-9]{1,5}", first[1].strip())
                                               and ":" not in first[0].strip("[]"))):
            delim = sep
            break
    if not delim and csv_file:
        delim = ";" if sample.count(";") > sample.count(",") else ","
    if not delim:
        for pos, line in enumerate(io.StringIO(text, newline=None), 1):
            yield pos, [line.rstrip("\r\n")]
    else:
        try:
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
            for row in reader:
                yield reader.line_num, row
        except csv.Error:
            raise Invalid("bad_file") from None


def _table(body):
    key = body.get("key")
    if "key" in body and isinstance(key, str) and "file_b64" not in body:
        if len(key.encode()) > FILE_MAX:
            raise Invalid("too_big")
        return _text(key.lstrip("\ufeff"), False)
    fmt, data = body.get("format"), body.get("file_b64")
    if "key" in body or fmt not in ("txt", "csv", "xlsx") or not isinstance(data, str):
        raise Invalid("bad_file")
    if len(data) > 4 * ((FILE_MAX + 2) // 3):
        raise Invalid("too_big")
    raw = base64.b64decode(data, validate=True)
    if len(raw) > FILE_MAX:
        raise Invalid("too_big")
    if fmt == "xlsx":
        return _xlsx(raw)
    return _text(raw.decode("utf-8-sig"), fmt == "csv")


def _fields(cells, columns):
    if columns:
        return {key: cells[i] for key, i in columns.items() if i < len(cells)}
    if len(cells) == 1:
        return {"details": cells[0]}
    if len(cells) in (2, 4, 5, 6):
        return dict(zip(("host", "port", "user", "password", "protocol", "udp"), cells))
    raise Invalid()


def rows(body):
    """Return (public preview row, secret pool line) pairs. Invalid lines have only a number and a safe reason."""
    proto, udp = body.get("proto", "auto"), body.get("udp", "auto")
    if proto not in ("auto", "http", "socks5") or udp not in ("auto", "on", "off"):
        raise Invalid("options")
    out, columns = [], None
    try:
        for pos, cells in _table(body):
            if len(cells) > COLS_MAX:
                raise Invalid("bad_file")
            if not any(s.strip() for s in cells):
                continue
            if columns is None:
                header = _header(cells)
                if header:
                    columns = header
                    continue
            if cells[0].lstrip().startswith("#"):
                continue
            if columns is None:
                columns = {}
            if len(out) >= ROWS_MAX:
                raise Invalid("too_big")
            item = dict(row=pos, kind="bad", name="", title="", where="", proto="", udp=False, in_pool=False)
            line = ""
            try:
                if any(len(s) > LINE_MAX for s in cells):
                    raise Invalid()
                rec = _proxy(_fields(cells, columns), proto, udp)
                line = to_link(rec)
                item.update(kind="xray", title=rec["proto"].upper(), proto=rec["proto"], where=_endpoint(rec),
                            udp=rec["udp"], name=rec["name"])
            except Invalid as err:
                item["problem"] = str(err)
            except ValueError:                       # malformed UTF-8 in percent-encoded userinfo
                item["problem"] = str(Invalid())
            out.append((item, line))
    except Invalid:
        raise
    except (ValueError, csv.Error):
        raise Invalid("bad_file") from None
    if not out:
        raise Invalid("empty")
    return out
