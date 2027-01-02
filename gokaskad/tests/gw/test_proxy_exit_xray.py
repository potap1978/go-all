"""Optional local acceptance run with the pinned Xray, e.g.
K3_TEST_XRAY=/path/to/xray PYTHONPATH=lib python3 -m unittest tests.gw.test_proxy_exit_xray

All sockets bind to loopback. The proxy itself echoes the payload, and never
connects to a supplied destination. The full production config is tested with
-test only, then the run uses ephemeral loopback ports and no observatory.
"""

import base64
import copy
import json
import os
import socket
import socketserver
import struct
import subprocess
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from kaskad.gw import exits, proxy_exit, xray
from kaskad.gw.probe import fetch
from tests import realbin
from tests.gwcase import GwCase


XRAY = os.environ.get("K3_TEST_XRAY") or realbin.xray_path()
HOST = "127.0.0.1"
TEST4 = "192.0.2.41"
TEST6 = "2001:db8::41"
MESSAGE = b"sample TCP data"
USER, PASSWORD = b"local", b"fixture"


def port(proto=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, proto) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def answer_dns_h2(sock):
    """Serve one synthetic DoH POST over cleartext HTTP/2 on the local fixture.
    Never install a test CA or contact a real resolver.
    """
    def frame(kind, flags=0, stream=0, payload=b""):
        return len(payload).to_bytes(3, "big") + struct.pack("!BBI", kind, flags, stream) + payload

    if exits._recv_n(sock, 24) != b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n":
        return
    sock.sendall(frame(4))                           # SETTINGS
    for _ in range(12):
        head = exits._recv_n(sock, 9)
        kind, flags, stream = struct.unpack("!BBI", head[3:])
        body = exits._recv_n(sock, int.from_bytes(head[:3], "big"))
        if kind == 4 and not flags:
            sock.sendall(frame(4, 1))
        if kind != 0 or not body:
            continue
        # Echo the question without the optional EDNS extension, one synthetic A answer.
        end = body.index(b"\x00", 12) + 5
        answer = (body[:2] + struct.pack("!5H", 0x8180, 1, 1, 0, 0) + body[12:end] +
                  struct.pack("!HHHIH", 0xc00c, 1, 1, 60, 4) + socket.inet_aton(TEST4))
        sock.sendall(frame(1, 4, stream, b"\x88") + frame(0, 1, stream, answer))  # :status 200
        return


class Proxy(socketserver.BaseRequestHandler):
    """Minimal authenticated HTTP CONNECT and SOCKS5 relay for synthetic destinations."""

    def handle(self):
        sock = self.request
        sock.settimeout(3)

        def read(n):
            return exits._recv_n(sock, n)

        first = read(1)
        if first == b"C":
            head = first
            while b"\r\n\r\n" not in head and len(head) < 8192:
                head += read(1)
            auth = b"Basic " + base64.b64encode(USER + b":" + PASSWORD)
            if auth not in head or not head.startswith(b"CONNECT "):
                return
            self.server.seen.append(("http", head.split()[1].decode()))
            sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        elif first == b"\x05":
            if read(2) != b"\x01\x02":
                return
            sock.sendall(b"\x05\x02")
            if read(1) != b"\x01" or read(read(1)[0]) != USER or read(read(1)[0]) != PASSWORD:
                return
            sock.sendall(b"\x01\x00")
            _, cmd, _, atyp = read(4)
            af, n = {1: (socket.AF_INET, 4), 4: (socket.AF_INET6, 16)}[atyp]
            ip = socket.inet_ntop(af, read(n))
            dst = struct.unpack("!H", read(2))[0]
            if cmd == 3:
                self.server.seen.append(("associate", ip))
                with socket.socket(self.server.address_family, socket.SOCK_DGRAM) as relay:
                    relay.bind((self.server.server_address[0], 0))
                    relay.settimeout(3)
                    bound = (b"\x01" + socket.inet_aton(HOST) if self.server.address_family == socket.AF_INET else
                             b"\x04" + socket.inet_pton(socket.AF_INET6, "::1"))
                    sock.sendall(b"\x05\x00\x00" + bound + struct.pack("!H", relay.getsockname()[1]))
                    packet, sender = relay.recvfrom(4096)
                    self.server.seen.append(("udp", packet[4:8]))
                    answer = bytearray(packet)
                    answer[12] |= 0x80     # QR of the DNS packet after the SOCKS header
                    relay.sendto(answer, sender)
                    sock.recv(1)
                return
            if cmd != 1:
                return
            self.server.seen.append(("socks5", (ip, dst)))
            sock.sendall(b"\x05\x00\x00\x01" + b"\x00" * 6)
        else:
            return
        if self.server.resolver:
            answer_dns_h2(sock)
        else:
            sock.sendall(read(len(MESSAGE)))


class LocalProxy(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, v6):
        self.address_family = socket.AF_INET6 if v6 else socket.AF_INET
        self.resolver = False
        self.seen = []
        super().__init__(("::1" if v6 else HOST, 0), Proxy)


@contextmanager
def running(cfg):
    process = subprocess.Popen([XRAY, "run", "-c", "stdin:"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        process.stdin.write(json.dumps(cfg).encode())
        process.stdin.close()
        for _ in range(80):
            if process.poll() is not None:
                raise AssertionError("Local Xray failed to start")
            try:
                with socket.create_connection((HOST, cfg["inbounds"][0]["port"]), timeout=0.05):
                    break
            except OSError:
                time.sleep(0.025)
        else:
            raise AssertionError("Local Xray did not start in time")
        yield
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)
        process.stdout.close()


class ProxyUdpDeadline(unittest.TestCase):
    def test_slow_socks_association_still_returns_valid_dns(self):
        # The SOCKS negotiation plus the DNS round trip can exceed 1.5 s on a live proxy.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, ThreadPoolExecutor(1) as pool:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(3)
            targets = {"slow": (sock.getsockname()[1], "probe.invalid")}
            check = pool.submit(proxy_exit.check_udp, targets)
            query, addr = sock.recvfrom(4096)
            time.sleep(1.75)
            sock.sendto(query[:2] + bytes([query[2] | 0x80]) + query[3:], addr)
            self.assertEqual(check.result(timeout=4), {"slow": True})
            self.assertEqual(proxy_exit.check_udp(targets, timeout=0.05), {"slow": False})

    def test_udp_retries_an_unanswered_query_once(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock, ThreadPoolExecutor(1) as pool:
            sock.bind(("127.0.0.1", 0))
            sock.settimeout(1.2)
            targets = {"loss": (sock.getsockname()[1], "probe.invalid")}
            check = pool.submit(proxy_exit.check_udp, targets, timeout=0.8)
            first = sock.recvfrom(4096)
            query, addr = sock.recvfrom(4096)
            self.assertEqual((query, addr), first)
            sock.sendto(query[:2] + bytes([query[2] | 0x80]) + query[3:], addr)
            self.assertEqual(check.result(timeout=1), {"loss": True})


@unittest.skipUnless(XRAY, "set K3_TEST_XRAY for loopback integration")
class XrayTraffic(GwCase):
    def exercise(self, proto, udp, v6):
        st = self.scenario(save=False)
        with LocalProxy(v6) as upstream:
            thread = threading.Thread(target=upstream.serve_forever, daemon=True)
            thread.start()
            try:
                line = "%s://local:fixture@%s:%d%s" % ("http-proxy" if proto == "http" else proto,
                                                       "[" + TEST6 + "]" if v6 else TEST4,
                                                       upstream.server_address[1], "?udp=1" if udp else "")
                eid = exits.exit_id(line)
                tag = exits.tag(eid)
                e = {"id": eid, "tag": tag, "kind": "xray", "proto": proto, "index": 1, "udp": udp,
                     "role": "abroad", "mark": exits.VLESS_MARK_BASE + 1,
                     "outbound": proxy_exit.outbound(line, tag, exits.OUTBOUND_MSS)}
                config = xray.render(st, {}, [e], decision={"gw_all": tag})
                status = subprocess.run([XRAY, "run", "-test", "-c", "stdin:"], input=json.dumps(config).encode(),
                                        timeout=10, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(status.returncode, 0)
                # Bind the synthetic proxy to loopback explicitly. No production parser allows a loopback endpoint.
                out = next(o for o in config["outbounds"] if o["tag"] == tag)
                out["settings"]["servers"][0]["address"] = upstream.server_address[0]
                inbound = copy.deepcopy(next(i for i in config["inbounds"] if i["tag"] == xray.probe_tag(eid)))
                inbound["port"] = port()
                p = port(socket.SOCK_DGRAM)
                if udp:
                    dns = next(i for i in config["inbounds"] if i["tag"] == "probe-udp-" + eid)
                else:
                    dns = {"tag": exits.tproxy_tag(eid), "listen": HOST, "protocol": "dokodemo-door",
                           "settings": {"network": "udp", "address": TEST4, "port": 53}}
                dns.update(port=p)
                dns["settings"]["address"] = TEST4
                rules = [r for r in config["routing"]["rules"] if xray.probe_tag(eid) in r.get("inboundTag", ())]
                local = {"log": {"loglevel": "warning"}, "inbounds": [inbound, dns],
                         "outbounds": [{"protocol": "blackhole", "tag": "block"}, out],
                         "routing": {"rules": rules}}
                with running(local):
                    for ip in (TEST4, TEST6):
                        with fetch._socks(inbound["port"], ip, 443, 3) as s:
                            s.sendall(MESSAGE)
                            self.assertEqual(exits._recv_n(s, len(MESSAGE)), MESSAGE)
                    got = proxy_exit.check_udp({eid: (p, "probe.invalid")}, 2 if udp else 0.35)
                    self.assertEqual(got, {eid: udp})
                    self.assertEqual([item[0] for item in upstream.seen], [proto, proto] +
                                     (["associate", "udp"] if udp else []))
                    if udp:
                        self.assertEqual(upstream.seen[-1][1], socket.inet_aton(TEST4))
            finally:
                upstream.shutdown()
                thread.join(2)

    def test_dns_over_http_tunnel_with_udp_off(self):
        st = self.scenario(save=False)
        with LocalProxy(False) as upstream:
            upstream.resolver = True
            thread = threading.Thread(target=upstream.serve_forever, daemon=True)
            thread.start()
            try:
                line = "http-proxy://local:fixture@%s:%d" % (TEST4, upstream.server_address[1])
                eid = exits.exit_id(line)
                tag = exits.tag(eid)
                e = {"id": eid, "tag": tag, "kind": "xray", "index": 1, "proto": "http", "role": "abroad",
                     "mark": exits.VLESS_MARK_BASE + 1, "outbound": proxy_exit.outbound(line, tag)}
                cfg = xray.render(st, {}, [e], decision={"gw_all": tag})
                # Isolate DNS from all other services, replace leastPing with its single endpoint
                # and the TLS transport with h2c for the test resolver only.
                cfg["inbounds"] = [ib for ib in cfg["inbounds"] if ib["tag"] == "dns-in"]
                p = port()
                cfg["inbounds"][0]["port"] = p
                cfg["outbounds"] = [o for o in cfg["outbounds"] if o["tag"] in ("block", "proxy-dns", tag)]
                upstream_ob = next(o for o in cfg["outbounds"] if o["tag"] == tag)
                upstream_ob["settings"]["servers"][0]["address"] = HOST
                cfg["dns"]["servers"] = ["h2c://" + TEST4 + "/dns-query"]
                rules = [r for r in cfg["routing"]["rules"] if r.get("inboundTag") in
                         (["dns-in"], [xray.INT_DNS_TAG])]
                for rule in rules:
                    if rule.pop("balancerTag", None) == "gw-all":
                        rule["outboundTag"] = tag
                local = {"dns": cfg["dns"], "inbounds": cfg["inbounds"], "outbounds": cfg["outbounds"],
                         "routing": {"rules": rules}}
                with running(local):
                    query = exits.dns_query("probe.invalid", 0x2342)[2:]
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                        sock.settimeout(3)
                        sock.connect((HOST, p))
                        sock.send(query)
                        reply = sock.recv(4096)
                    self.assertEqual(reply[:2], query[:2])
                    self.assertTrue(reply[2] & 0x80)
                    self.assertEqual(reply[6:8], b"\x00\x01")
                    self.assertIn(socket.inet_aton(TEST4), reply[len(query):])
                    self.assertEqual(upstream.seen, [("http", TEST4 + ":443")])
            finally:
                upstream.shutdown()
                thread.join(2)

    def test_socks5_tcp_only(self):
        self.exercise("socks5", False, False)

    def test_socks5_udp(self):
        self.exercise("socks5", True, False)

    def test_socks5_udp_ipv6(self):
        self.exercise("socks5", True, True)

    def test_http_tcp_only(self):
        self.exercise("http", False, False)

    def test_http_ipv6(self):
        self.exercise("http", False, True)
