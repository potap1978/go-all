"""SOCKS5 client (RFC 1928) and a small HTTP(S) client on top of ``http.client`` — for the Telegram bot.

The bot reaches api.telegram.org directly or through «Прокси для API Telegram» — ``BOT_PROXY`` in
/etc/kaskad/config, as 2.x curl took it (``--proxy``):

    socks5h://127.0.0.1:10808   SOCKS5, the destination NAME goes to the proxy (what the egress writes)
    socks5://host:port          the same: the name is never resolved here either — on RU servers the local
                                resolver may answer api.telegram.org with a stub address
    http://host:port            an HTTP proxy, CONNECT tunnel (``http.client`` set_tunnel)

Only proxies without a password (no credentials in the URL: refused with a clear message). TLS is always
verified: ``ssl.create_default_context()`` (system CAs, hostname check, SNI = the API host, not the proxy).

    parse_proxy(url)                       -> Proxy or None; ValueError with a Russian text
    socks5_connect(ph, pp, host, port, t)  -> a connected socket (the proxy said «succeeded»)
    connection(scheme, host, port, proxy, timeout, context) -> http.client connection, direct or proxied
    request(url, method, body, headers, proxy, timeout, context) -> Response(status, reason, headers, body)
    multipart(fields, files)               -> (body bytes, content type) for uploads

Every network failure is an ``OSError`` (``ProxyError``/``NetError`` here, ``socket.timeout``, ``ssl.SSLError``),
so callers catch one family. Nothing here logs; messages never contain the URL (the bot token is in its path).
"""

import http.client
import io
import ipaddress
import socket
import ssl
import struct
import time
import urllib.request
import uuid
from urllib.parse import urlsplit

from ..i18n import tr

DEFAULT_PORT = 1080             # curl's default proxy port
MAX_BODY = 16 * 1024 * 1024     # a Telegram answer is far smaller; a broken proxy must not fill the memory
SCHEMES = ("socks5", "socks5h", "http")

# REP of a SOCKS5 answer -> the catalog key of its words (tr at the time of the failure: the language is not known
# at import)
REPLIES = dict((code, "net.socks.reply.%d" % code) for code in range(1, 9))


class NetError(OSError):
    """A network failure with a short Russian description (never the URL)."""


class ProxyError(NetError):
    """The proxy refused or broke the connection."""


class Proxy(object):
    __slots__ = ("scheme", "host", "port")

    def __init__(self, scheme, host, port):
        self.scheme = scheme
        self.host = host
        self.port = int(port)

    @property
    def socks(self):
        return self.scheme in ("socks5", "socks5h")

    def __eq__(self, other):
        return isinstance(other, Proxy) and (self.scheme, self.host, self.port) == (other.scheme, other.host, other.port)

    def __ne__(self, other):
        return not self.__eq__(other)

    def __hash__(self):
        return hash((self.scheme, self.host, self.port))

    def __repr__(self):
        host = "[%s]" % self.host if ":" in self.host else self.host
        return "%s://%s:%d" % (self.scheme, host, self.port)


def parse_proxy(url):
    """``BOT_PROXY`` -> Proxy, or None when it is empty. Raises ValueError (Russian text, without the URL:
    it could carry a password) for an unsupported scheme, credentials or a bad port."""
    s = str(url or "").strip()
    if not s:
        return None
    try:
        parts = urlsplit(s)
        scheme = (parts.scheme or "").lower()
        host = parts.hostname
        port = parts.port
    except ValueError:
        raise ValueError(tr("net.proxy.unparsed"))
    if scheme not in SCHEMES:
        raise ValueError(tr("net.proxy.scheme", scheme=scheme + "://" if scheme else tr("net.proxy.no_scheme")))
    if parts.username is not None or parts.password is not None:
        raise ValueError(tr("net.proxy.credentials"))
    if not host:
        raise ValueError(tr("net.proxy.no_host"))
    return Proxy(scheme, host, port or DEFAULT_PORT)


# ── deadline socket wrapper & bounded reader ──────────────────────────────

def _timeout_val(t, default=20.0):
    if isinstance(t, (int, float)) and not isinstance(t, bool) and t > 0:
        return float(t)
    return float(default)


class _DeadlineRawIO(io.RawIOBase):
    """RawIOBase backing ``_DeadlineSocket.makefile("rb")`` so header and body reads respect the wall-clock deadline."""

    def __init__(self, wrapper):
        self._w = wrapper

    def readable(self):
        return True

    def readinto(self, b):
        self._checkClosed()
        while True:
            try:
                return self._w.recv_into(b)
            except InterruptedError:
                continue

    def close(self):
        if self.closed:
            return
        super(_DeadlineRawIO, self).close()
        self._w._dec_ref()


class _DeadlineSocket(object):
    """Socket wrapper enforcing both per-op ``io_timeout`` and total monotonic ``deadline`` on every I/O syscall."""

    def __init__(self, sock, deadline, io_timeout=None):
        self._sock = sock
        self._deadline = float(deadline)
        self._io_timeout = _timeout_val(io_timeout, None) if isinstance(io_timeout, (int, float)) and not isinstance(io_timeout, bool) and io_timeout > 0 else None
        self._io_refs = 0
        self._closed = False

    def _left(self):
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        return left

    def _arm(self):
        left = self._left()
        t = min(self._io_timeout, left) if self._io_timeout is not None else left
        self._sock.settimeout(max(0.01, t))

    def recv(self, bufsize, flags=0):
        self._arm()
        return self._sock.recv(bufsize, flags) if flags else self._sock.recv(bufsize)

    def recv_into(self, buf, nbytes=0, flags=0):
        self._arm()
        if flags:
            return self._sock.recv_into(buf, nbytes, flags)
        return self._sock.recv_into(buf, nbytes) if nbytes else self._sock.recv_into(buf)

    def send(self, data, flags=0):
        self._arm()
        return self._sock.send(data, flags) if flags else self._sock.send(data)

    def sendall(self, data, flags=0):
        view = memoryview(data)
        total = 0
        length = len(view)
        while total < length:
            self._arm()
            n = self._sock.send(view[total:], flags) if flags else self._sock.send(view[total:])
            if n <= 0:
                raise OSError("socket connection broken")
            total += n

    def makefile(self, mode="r", buffering=None, *args, **kwargs):
        if mode in ("rb", "r") and not args and not kwargs:
            self._io_refs += 1
            raw = _DeadlineRawIO(self)
            if buffering == 0:
                return raw
            bufsize = io.DEFAULT_BUFFER_SIZE if buffering is None or buffering < 0 else buffering
            return io.BufferedReader(raw, buffer_size=bufsize)
        self._arm()
        return self._sock.makefile(mode, buffering, *args, **kwargs)

    def _dec_ref(self):
        self._io_refs = max(0, self._io_refs - 1)
        if self._closed and self._io_refs == 0:
            self._sock.close()

    def close(self):
        self._closed = True
        if self._io_refs <= 0:
            self._sock.close()

    def settimeout(self, timeout):
        if timeout is None or not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
            self._arm()
        else:
            self._sock.settimeout(max(0.01, min(float(timeout), self._left())))

    def __getattr__(self, name):
        return getattr(self._sock, name)


def _pick_read(resp):
    """Select ``read1`` only on real buffered I/O streams (HTTPResponse / addinfourl / BufferedIOBase), never mocks."""
    fp = getattr(resp, "fp", None)
    if (isinstance(resp, io.BufferedIOBase) or isinstance(fp, io.BufferedIOBase)
            or isinstance(getattr(fp, "fp", None), io.BufferedIOBase)):
        fn = getattr(resp, "read1", None)
        if callable(fn):
            return fn
    return resp.read


def read_bounded(resp, limit, deadline, too_big_err=None, slow_err=None):
    """Read up to ``limit`` bytes from ``resp`` within monotonic ``deadline``, raising if over size or deadline."""
    chunks = []
    size = 0
    read_fn = _pick_read(resp)
    while True:
        if time.monotonic() > deadline:
            if slow_err is not None:
                raise slow_err()
            raise socket.timeout("timed out")
        chunk = read_fn(min(65536, limit - size + 1))
        if not chunk:
            return b"".join(chunks)
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        size += len(chunk)
        if size > limit:
            if too_big_err is not None:
                raise too_big_err()
            raise NetError(tr("net.http.too_big"))
        chunks.append(chunk)


def read_prefix(resp, limit, deadline):
    """Read at most ``limit`` bytes from ``resp`` within monotonic ``deadline`` (truncating cleanly at ``limit``)."""
    chunks = []
    size = 0
    read_fn = _pick_read(resp)
    while size < limit:
        if time.monotonic() > deadline:
            raise socket.timeout("timed out")
        chunk = read_fn(min(65536, limit - size))
        if not chunk:
            break
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)[:limit]


# ── SOCKS5 ─────────────────────────────────────────────────────────────────

def _recv_exact(sock, n, deadline=None, io_timeout=None):
    buf = b""
    while len(buf) < n:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise socket.timeout("timed out")
            t = min(io_timeout, left) if io_timeout is not None else left
            sock.settimeout(max(0.01, t))
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ProxyError(tr("net.socks.closed"))
        buf += chunk
    return buf


def _address(host):
    """ATYP + DST.ADDR: an IP literal as is, anything else as a domain name (resolved by the proxy)."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and ip.version == 4:
        return b"\x01" + ip.packed
    if ip is not None:
        return b"\x04" + ip.packed
    try:
        name = host.encode("idna")
    except UnicodeError:
        raise ProxyError(tr("net.socks.bad_name"))
    if not name or len(name) > 255:
        raise ProxyError(tr("net.socks.bad_name"))
    return b"\x03" + bytes([len(name)]) + name


def socks5_connect(proxy_host, proxy_port, host, port, timeout=20.0, deadline=None):
    """A socket connected to ``host:port`` through the SOCKS5 proxy (RFC 1928, method «no authentication»,
    CMD CONNECT). ``host`` that is not an IP literal goes to the proxy as a domain name (ATYP 3). The socket
    keeps ``timeout``. Raises ProxyError (the proxy refused, wants a password, closed, is not SOCKS5) or
    another OSError (cannot reach the proxy, timeout)."""
    port = int(port)
    if not 0 < port < 65536:
        raise ProxyError(tr("net.socks.bad_port"))
    io_t = _timeout_val(timeout)
    end = float(deadline) if deadline is not None else (time.monotonic() + io_t)
    request = b"\x05\x01\x00" + _address(host) + struct.pack(">H", port)
    left = end - time.monotonic()
    if left <= 0:
        raise socket.timeout("timed out")
    try:
        sock = socket.create_connection((proxy_host, int(proxy_port)), timeout=max(0.01, min(io_t, left)))
    except OSError as e:
        raise ProxyError(tr("net.socks.unreachable", host=proxy_host, port=proxy_port, why=_why(e)))
    try:
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        sock.settimeout(max(0.01, min(io_t, left)))
        sock.sendall(b"\x05\x01\x00")
        ver, method = _recv_exact(sock, 2, end, io_t)
        if ver != 5:
            raise ProxyError(tr("net.socks.not_socks5"))
        if method == 0xFF:
            raise ProxyError(tr("net.socks.auth"))
        if method != 0:
            raise ProxyError(tr("net.socks.method", method=method))
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        sock.settimeout(max(0.01, min(io_t, left)))
        sock.sendall(request)
        head = _recv_exact(sock, 4, end, io_t)
        if head[0] != 5:
            raise ProxyError(tr("net.socks.protocol"))
        if head[1] != 0:
            why = tr(REPLIES[head[1]]) if head[1] in REPLIES else tr("net.socks.code", rc=head[1])
            raise ProxyError(tr("net.socks.refused", host=host, port=port, why=why))
        atyp = head[3]
        if atyp == 1:
            _recv_exact(sock, 4 + 2, end, io_t)
        elif atyp == 4:
            _recv_exact(sock, 16 + 2, end, io_t)
        elif atyp == 3:
            _recv_exact(sock, _recv_exact(sock, 1, end, io_t)[0] + 2, end, io_t)
        else:
            raise ProxyError(tr("net.socks.atyp"))
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        sock.settimeout(max(0.01, min(io_t, left)))
        return sock
    except BaseException:
        sock.close()
        raise


def _why(e):
    if isinstance(e, socket.timeout):
        return tr("net.socks.timeout")
    return e.strerror or type(e).__name__


# ── http.client connections ────────────────────────────────────────────────

class HTTPConnection(http.client.HTTPConnection):
    """Plain HTTP, directly or through a proxy (SOCKS5 or CONNECT of an HTTP proxy)."""

    def __init__(self, host, port=None, proxy=None, timeout=20.0, deadline=None):
        self._kaskad_proxy = proxy
        self._kaskad_dest = (host, port or 80)
        self._kaskad_deadline = float(deadline) if deadline is not None else None
        if proxy is not None and not proxy.socks:
            super(HTTPConnection, self).__init__(proxy.host, proxy.port, timeout=timeout)
            self.set_tunnel(host, port or 80)
        else:
            super(HTTPConnection, self).__init__(host, port, timeout=timeout)

    def connect(self):
        io_t = _timeout_val(self.timeout)
        end = self._kaskad_deadline if self._kaskad_deadline is not None else (time.monotonic() + io_t)
        p = self._kaskad_proxy
        if p is not None and p.socks:
            raw = socks5_connect(p.host, p.port, self._kaskad_dest[0], self._kaskad_dest[1], io_t, deadline=end)
            self.sock = _DeadlineSocket(raw, end, io_timeout=io_t)
            return
        left = end - time.monotonic()
        if left <= 0:
            raise socket.timeout("timed out")
        raw = self._create_connection((self.host, self.port), max(0.01, min(io_t, left)), self.source_address)
        self.sock = _DeadlineSocket(raw, end, io_timeout=io_t)
        if self._tunnel_host:
            try:
                self._tunnel()
            except BaseException:
                self.close()
                raise


class HTTPSConnection(http.client.HTTPSConnection):
    """HTTPS with certificate verification, directly or through a proxy. SNI and the hostname check are the
    destination's (api.telegram.org), never the proxy's."""

    def __init__(self, host, port=None, proxy=None, timeout=20.0, context=None, deadline=None):
        ctx = context if context is not None else ssl.create_default_context()
        self._kaskad_proxy = proxy
        self._kaskad_dest = (host, port or 443)
        self._kaskad_deadline = float(deadline) if deadline is not None else None
        if proxy is not None and not proxy.socks:
            super(HTTPSConnection, self).__init__(proxy.host, proxy.port, timeout=timeout, context=ctx)
            self.set_tunnel(host, port or 443)
        else:
            super(HTTPSConnection, self).__init__(host, port, timeout=timeout, context=ctx)

    def connect(self):
        io_t = _timeout_val(self.timeout)
        end = self._kaskad_deadline if self._kaskad_deadline is not None else (time.monotonic() + io_t)
        p = self._kaskad_proxy
        if p is not None and p.socks:
            raw = socks5_connect(p.host, p.port, self._kaskad_dest[0], self._kaskad_dest[1], io_t, deadline=end)
            sni = self._kaskad_dest[0]
        else:
            left = end - time.monotonic()
            if left <= 0:
                raise socket.timeout("timed out")
            raw = self._create_connection((self.host, self.port), max(0.01, min(io_t, left)), self.source_address)
            if self._tunnel_host:
                self.sock = _DeadlineSocket(raw, end, io_timeout=io_t)
                try:
                    self._tunnel()
                except BaseException:
                    self.close()
                    raise
                sni = self._tunnel_host
            else:
                sni = self.host
        try:
            left = end - time.monotonic()
            if left <= 0:
                raise socket.timeout("timed out")
            raw.settimeout(max(0.01, min(io_t, left)))
            ssl_sock = self._context.wrap_socket(raw, server_hostname=sni)
            self.sock = _DeadlineSocket(ssl_sock, end, io_timeout=io_t)
        except BaseException:
            raw.close()
            self.sock = None
            raise


class _DeadlineHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, deadline):
        super(_DeadlineHTTPHandler, self).__init__()
        self._deadline = float(deadline)

    def http_open(self, req):
        end = self._deadline
        return self.do_open(
            lambda host, **kw: HTTPConnection(host, timeout=kw.get("timeout", 20.0), deadline=end),
            req,
        )


class _DeadlineHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, deadline, context=None):
        super(_DeadlineHTTPSHandler, self).__init__(context=context)
        self._deadline = float(deadline)
        self._ssl_ctx = context

    def https_open(self, req):
        end, ctx = self._deadline, self._ssl_ctx
        return self.do_open(
            lambda host, **kw: HTTPSConnection(host, timeout=kw.get("timeout", 20.0), context=ctx, deadline=end),
            req,
        )


def deadline_http_handler(deadline):
    return _DeadlineHTTPHandler(deadline)


def deadline_https_handler(deadline, context=None):
    return _DeadlineHTTPSHandler(deadline, context=context)


def connection(scheme, host, port=None, proxy=None, timeout=20.0, context=None, deadline=None):
    if scheme == "https":
        return HTTPSConnection(host, port, proxy=proxy, timeout=timeout, context=context, deadline=deadline)
    if scheme == "http":
        return HTTPConnection(host, port, proxy=proxy, timeout=timeout, deadline=deadline)
    raise ValueError(tr("net.http.scheme", scheme=repr(scheme)))


class Response(object):
    __slots__ = ("status", "reason", "headers", "body")

    def __init__(self, status, reason, headers, body):
        self.status = status
        self.reason = reason
        self.headers = headers
        self.body = body

    def header(self, name, default=None):
        name = name.lower()
        for k, v in self.headers:
            if k.lower() == name:
                return v
        return default


def _read(resp, limit, deadline):
    return read_bounded(
        resp,
        limit,
        deadline,
        too_big_err=lambda: NetError(tr("net.http.too_big")),
        slow_err=lambda: NetError(tr("net.http.slow")),
    )


def request(url, method="GET", body=None, headers=None, proxy=None, timeout=20.0, context=None, limit=MAX_BODY):
    """One HTTP(S) exchange on a fresh connection (``Connection: close``). Every socket operation is bounded by
    ``timeout``, the whole answer by 2×``timeout``. Returns Response; raises OSError (NetError, ProxyError,
    socket.timeout, ssl.SSLError) — the message never contains ``url``."""
    parts = urlsplit(url)
    target = (parts.path or "/") + ("?" + parts.query if parts.query else "")
    deadline = time.monotonic() + 2 * _timeout_val(timeout)
    conn = connection(parts.scheme, parts.hostname, parts.port, proxy=proxy, timeout=timeout, context=context,
                      deadline=deadline)
    hdrs = {"Connection": "close", "User-Agent": "kaskad"}
    hdrs.update(headers or {})
    try:
        try:
            conn.request(method, target, body=body, headers=hdrs)
            resp = conn.getresponse()
            data = _read(resp, limit, deadline)
        except http.client.HTTPException as e:
            raise NetError(tr("net.http.not_http", error=type(e).__name__))
        return Response(resp.status, resp.reason, resp.getheaders(), data)
    finally:
        conn.close()


# ── multipart/form-data ────────────────────────────────────────────────────

def _quote(value):
    """A name or file name inside ``Content-Disposition`` quotes: no quotes, backslashes or line breaks."""
    out = []
    for ch in str(value):
        out.append("_" if ch in '"\\\r\n' or ord(ch) < 32 else ch)
    return "".join(out)


def multipart(fields, files):
    """``fields`` [(name, str)], ``files`` [(name, filename, bytes, content_type)] -> (body, content type)."""
    boundary = "kaskad-" + uuid.uuid4().hex
    b = boundary.encode("ascii")
    out = []
    for name, value in fields:
        out.append(b"--" + b + b"\r\n")
        out.append(('Content-Disposition: form-data; name="%s"\r\n\r\n' % _quote(name)).encode("utf-8"))
        out.append(str(value).encode("utf-8") + b"\r\n")
    for name, filename, data, ctype in files:
        out.append(b"--" + b + b"\r\n")
        out.append(('Content-Disposition: form-data; name="%s"; filename="%s"\r\nContent-Type: %s\r\n\r\n'
                    % (_quote(name), _quote(filename), ctype or "application/octet-stream")).encode("utf-8"))
        out.append(bytes(data) + b"\r\n")
    out.append(b"--" + b + b"--\r\n")
    return b"".join(out), "multipart/form-data; boundary=" + boundary
