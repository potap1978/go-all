"""OpenVPN inbound (``openvpn``): OpenVPN 2.6 of the distribution, own CA, UDP and an optional TCP instance.

    UDP  kaskad-gw-ovpn-udp.service  dev kgw-ovpn-u  10.77.9.0/24   inbounds.openvpn.udp_port (1194; 0 = off)
    TCP  kaskad-gw-ovpn-tcp.service  dev kgw-ovpn-t  10.77.10.0/24  inbounds.openvpn.tcp_port (0 = off)

PKI with openssl (pki.py, EC P-256, no easy-rsa): CA ``ovpn.ca.key`` + ``ovpn.ca.crt``; server
``ovpn.server.key`` + ``.crt`` (CN kaskad-gw-openvpn, serverAuth); per device ``dev.<id>.ovpn.key`` + ``.crt``
(CN = device id, clientAuth); ``tls-crypt`` key from ``openvpn --genkey secret`` (``ovpn.tls_crypt``). The
CA key never leaves secrets.json.

Files in /etc/kaskad/gw/openvpn/ (0700 root, files 0600): udp.conf, tcp.conf, ca.crt, server.crt, server.key,
tc.key — read at start, as root. What the server reads AFTER it dropped to ``user nobody`` / ``group
nogroup`` lives in /etc/openvpn/kaskad/ (0755, files 0644 — nothing secret; /etc/kaskad is root-only):

    ccd-udp/<id>, ccd-tcp/<id>   ``ifconfig-push <ip> <mask>`` (a fixed address per device), read at every
                                 connect; ``ccd-exclusive``: a certificate without its ccd file (device removed,
                                 disabled, access revoked) is refused
    crl.pem                      the CRL of the CA (``crl-verify``): OpenVPN re-reads it at the next TLS
                                 handshake when it changed (2.4+) — no restart

The CRL (``openssl ca -gencrl``, pki.crl, valid as long as the CA) lists every certificate of a device that is
not its certificate any more: the device was deleted, lost OpenVPN or got a new one (``gw device reset``). The
book ``ovpn.crl.book`` (secrets: CA fingerprint, device -> serial of its certificate, revoked serials) notices
that at the next prepare; a new CA starts a new book. Without the CRL a reset device's old .ovpn would still
connect: its ccd file (the device id) is there. ``persist-key``/``persist-tun``: a soft restart (SIGUSR1)
neither re-reads the keys nor reopens the tun device; the status file and the management socket are opened
before the privileges go.

Server: ``server`` + ``topology subnet``, ``data-ciphers AES-256-GCM:CHACHA20-POLY1305``, ``tls-crypt``,
``dh none``; pushes ``redirect-gateway def1 ipv6`` (IPv6 into the tunnel) and the gateway DNS. ``block-ipv6`` is
in the client's .ovpn (it answers the IPv6 that came into the tunnel with «no route»): OpenVPN 2.6 clients
refuse it pushed («option 'block-ipv6' cannot be used in this context ([PUSH-OPTIONS])», stand 2026-10-04).
Status file and management socket in /run/kaskad-gw-ovpn-<udp|tcp>/.

apply(): devices added or removed → only ccd files change (read at connect time, no restart); a device
that lost its ccd file, got a new address or a new certificate while connected is cut through the management
socket (``kill <id>``) — the others stay; server config or certificates changed → restart of that instance
(clients reconnect by themselves); a new CRL — nothing (re-read at the next handshake).

Issuance: one .ovpn with inline ca/cert/key/tls-crypt; with TCP on — a second ``remote`` over TCP.

IPv6 of the devices (V6T, k3/handoff/SPEC-V6T-2026-11-02.md §7.2, Р-14, И-9): while gw/v6net.py gives it to OpenVPN
(``kinds_on``) the server has ``server-ipv6 P:900::/64`` (TCP ``P:a00::/64``) and the ccd file ``ifconfig-ipv6-push
P:900::H/64 P:900::1`` (the address of v6net.addr6 — the one gw_route6 knows); the first time it is written
``gateway.v6.sticky`` gets ``openvpn`` (``prepare``), and from then on ``server-ipv6`` stays — off, excluded, a broken
record — while the server has IPv6 at all (``v6cap.on``: else OpenVPN could not start): a .ovpn issued without
``block-ipv6`` lives on the device, and its IPv6 must keep going into the tunnel (to die at the node), never past it.
A .ovpn has no ``block-ipv6`` only while IPv6 is given now — ``kinds_on``, ``sticky`` already written, an address in
every instance; else ``block-ipv6`` as before. Only the push line of a ccd file changing cuts nobody (the session
keeps its IPv6 or none until it reconnects; gw_tun6 drops what is not the device's now); a device whose ccd file got
IPv6 gets the soft mark ``v6`` (gw/reissue.py: its .ovpn still has ``block-ipv6``). Off and never on — the files of
before V6T, byte for byte (И-5).
"""

import ipaddress
import json
import os
import shutil
import socket
import tempfile

from kaskad import paths, util
from kaskad.gw import issue_os, registry
from kaskad.gw.inbounds import pki, tunnel
from kaskad.gw.inbounds.base import Inbound, InboundError
from kaskad.gw.inbounds.texts import lazy_texts
from kaskad.i18n import retr, tr, trs

SERVER_CN = "kaskad-gw-openvpn"
CIPHERS = "AES-256-GCM:CHACHA20-POLY1305"
PUB_DIR = "/etc/openvpn/kaskad"         # what the server reads as nobody: ccd-udp/, ccd-tcp/, crl.pem
RUN_USER, RUN_GROUP = "nobody", "nogroup"
MH_MARK = b"MH/PKTINFO"                 # in the title of a build that answers from the address it was asked on
__getattr__ = lazy_texts(__name__, {"MH_WARNING": "gw_in_openvpn.mh_warning"})     # openvpn.MH_WARNING: of the moment
HINT_PLATFORMS = ("ios", "android", "windows", "macos", "linux", "asus", "openwrt", "mikrotik")  # gw_in_openvpn.hint.*
_mh_cache = {}


def multihome_supported(path):
    """The binary was built with IP_PKTINFO (``openvpn --version`` names it «[MH/PKTINFO]»): True | False, None — no
    binary. Read from the file itself (no command; the collector asks every round), cached by mtime and size."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _mh_cache:
        found = False
        try:
            with open(path, "rb") as f:
                tail = b""
                while True:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    if MH_MARK in tail + chunk:
                        found = True
                        break
                    tail = chunk[-len(MH_MARK):]
        except OSError:
            return None
        _mh_cache.clear()
        _mh_cache[key] = found
    return _mh_cache[key]
CRL = "ovpn.crl"
BOOK = "ovpn.crl.book"
CRL_REFRESH = 365 * 86400               # a CRL valid for 10 years is made again once a year anyway
# instance -> (interface, address kind of device["ips"], state key of the port, proto in the configs)
INSTANCES = (
    ("udp", "kgw-ovpn-u", "ovpn_u", "udp_port", "udp"),
    ("tcp", "kgw-ovpn-t", "ovpn_t", "tcp_port", "tcp-server"),
)
_INST = dict((i[0], i) for i in INSTANCES)


def management(sock_path, commands, timeout=3.0):
    """Send commands to an OpenVPN management socket (unix). -> reply line per command."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    buf = [b""]

    def readline():
        while b"\n" not in buf[0]:
            chunk = s.recv(4096)
            if not chunk:
                break
            buf[0] += chunk
        line, _, rest = buf[0].partition(b"\n")
        buf[0] = rest
        return line.decode("utf-8", "replace").strip()

    try:
        s.connect(sock_path)
        readline()                                   # >INFO:OpenVPN Management Interface ...
        out = []
        for cmd in commands:
            s.sendall((cmd + "\n").encode("utf-8"))
            line = readline()
            while line.startswith(">"):              # real-time notifications
                line = readline()
            out.append(line)
        s.sendall(b"quit\n")
        return out
    finally:
        s.close()


def parse_status(text):
    """status-version 2 file -> [{"device", "ip", "since", "rx", "tx"}] (columns by the HEADER line)."""
    limited = tunnel.ip_limited_devices()
    cols = None
    out = []
    for line in (text or "").splitlines():
        f = line.split(",")
        if f[0] == "HEADER" and len(f) > 2 and f[1] == "CLIENT_LIST":
            cols = f[2:]
        elif f[0] == "CLIENT_LIST" and cols:
            row = dict(zip(cols, f[1:]))

            def num(key):
                v = (row.get(key) or "").strip()
                return int(v) if v.isdigit() else 0
            out.append({"device": row.get("Common Name"), "ip": row.get("Virtual Address") or None,
                        "since": num("Connected Since (time_t)") or None,
                        "rx": num("Bytes Received"), "tx": num("Bytes Sent")})
            if out[-1]["device"] in limited and row.get("Real Address"):
                out[-1]["remote"] = row["Real Address"]
    return out


def _ccd6(text):
    """The IPv6 lines of a ccd file (V6T)."""
    return [ln for ln in (text or "").splitlines() if ln.startswith("ifconfig-ipv6-push")]


def _only6(old, new):
    """Only the IPv6 line of a ccd file differs (V6T): no cut — the address of IPv4 is the same."""
    if old is None:
        return False
    rest = [ln for ln in old.splitlines() if not ln.startswith("ifconfig-ipv6-push")]
    return _ccd6(old) != _ccd6(new) and rest == [ln for ln in new.splitlines() if not ln.startswith("ifconfig-ipv6-push")]


class OpenVpnInbound(Inbound):
    kind = "openvpn"
    engine = "openvpn"
    title = "OpenVPN"
    management = staticmethod(management)

    # ── names ──
    def dir(self):
        return tunnel.kind_dir("openvpn")

    def path(self, name):
        return os.path.join(self.dir(), name)

    def unit(self, inst):
        return "kaskad-gw-ovpn-%s.service" % inst

    def units(self):
        return [self.unit(i[0]) for i in INSTANCES]

    def run_dir(self, inst):
        return paths.P("/run/kaskad-gw-ovpn-%s" % inst)

    def conf_path(self, inst):
        return self.path("%s.conf" % inst)

    def pub_dir(self):
        return paths.P(PUB_DIR)

    def ccd_dir(self, inst):
        return os.path.join(self.pub_dir(), "ccd-%s" % inst)

    def old_ccd_dir(self, inst):
        """Where an earlier build kept the ccd files (root-only: unreadable for the server as nobody)."""
        return self.path("ccd-%s" % inst)

    def crl_path(self):
        return os.path.join(self.pub_dir(), "crl.pem")

    def default_port(self):
        return 1194

    def ifaces(self):
        return [i[1] for i in INSTANCES]

    # ── settings ──
    def cfg(self, st):
        return tunnel.require_cfg(st, self.kind, self.title)

    def port(self, st, inst):
        cfg = self.cfg(st)
        key = _INST[inst][3]
        if inst == "udp" and key not in cfg:
            return self.default_port()
        return tunnel.port_value(cfg, key, 0)

    def instances(self, st):
        return [i[0] for i in INSTANCES if self.port(st, i[0])]

    def addr_kinds(self, st=None):
        if st is None:
            return [i[2] for i in INSTANCES]
        return [_INST[i][2] for i in self.instances(st)]

    def network(self, inst):
        return ipaddress.ip_network(tunnel.subnet(None, _INST[inst][2]), strict=False)

    def openvpn_bin(self, runner):
        return tunnel.which(runner, "openvpn", "/usr/sbin/openvpn")

    def secret_prefixes(self, device_id):
        """The device's certificate and key live under ``dev.<id>.ovpn.`` (not ``.openvpn.``)."""
        return ["dev.%s.ovpn." % device_id]

    # ── IPv6 of the devices (V6T §7.2, Р-14) ──
    def v6_given(self, st):
        """The prefix of V6T while OpenVPN gives IPv6 to its devices now (gw/v6net.py ``kinds_on``), else None."""
        from kaskad.gw import v6net
        return v6net.prefix(st) if self.kind in v6net.kinds_on(st) else None

    def v6_server(self, st):
        """The prefix of ``server-ipv6``: IPv6 given now, or given once (``sticky``, Р-14 — off, excluded, a broken
        record) while the server has IPv6 at all (``v6cap.on``: without it OpenVPN could not set the address of its tun
        and would not start, IPv4 included). None — no line (after IPv6 was given — the cut, ``v6_cut``)."""
        from kaskad.gw import v6cap, v6net
        c = v6net.conf(st)
        if self.kind in v6net.kinds_on(st) or (self.kind in c["sticky"] and v6cap.on()):
            return c["prefix"]
        return None

    def v6_cut(self, st):
        """The prefix of the cut of OpenVPN itself (Р-14, REV-3317-V6T-V3 №2): IPv6 was given once (``sticky``) and the
        server has no IPv6 now, so there is no ``server-ipv6`` (``v6_server`` None) — a .ovpn issued without
        ``block-ipv6`` would send the device's IPv6 past the tunnel (С-1). None — no cut."""
        from kaskad.gw import v6net
        c = v6net.conf(st)
        return c["prefix"] if self.kind in c["sticky"] and self.v6_server(st) is None else None

    def server6_lines(self, st, inst):
        """``server-ipv6`` (``v6_server``); without it after IPv6 was given (``v6_cut``) — the cut: the server pushes
        an IPv6 of the tunnel (``P:NN00::2``, the node ``::1``; with ``redirect-gateway ipv6`` the device's IPv6 goes
        into the tunnel) and answers every IPv6 packet of a client «no route» itself (``block-ipv6`` of the server:
        no IPv6 of the kernel needed, the instance starts). [] — never given."""
        from kaskad.gw import v6net
        pool = _INST[inst][2]
        pfx = self.v6_server(st)
        if pfx:
            return ["server-ipv6 %s" % v6net.sub6(pool, pfx=pfx)]
        cut = self.v6_cut(st)
        if not cut:
            return []
        node = v6net.node6(pool, pfx=cut).split("/")[0]
        dev = ipaddress.IPv6Address(int(v6net.sub6(pool, pfx=cut).network_address) | 2)
        return ["ignore-unknown-option block-ipv6", "block-ipv6", 'push "ifconfig-ipv6 %s/64 %s"' % (dev, node)]

    @staticmethod
    def addr6(st, ip, pfx):
        if not pfx:
            return None
        from kaskad.gw import v6net
        return v6net.addr6(st, ip, pfx)

    def ccd6(self, st, inst, ip, pfx):
        """The IPv6 line of a ccd file ("" — none): the device's /64 address and the node of the instance."""
        a = self.addr6(st, ip, pfx)
        if not a:
            return ""
        from kaskad.gw import v6net
        return "ifconfig-ipv6-push %s/64 %s\n" % (a, v6net.node6(_INST[inst][2], pfx=pfx).split("/")[0])

    def v6_issued(self, st, dev):
        """IPv6 is given to this device now (И-9): OpenVPN carries it, ``sticky`` is written (the server keeps
        server-ipv6 from now on) and the device has its address in every instance. Only then its .ovpn goes without
        ``block-ipv6``."""
        from kaskad.gw import v6net
        pfx = self.v6_given(st)
        if not pfx or self.kind not in v6net.conf(st)["sticky"]:
            return False
        ips = [tunnel.device_ip(dev, _INST[inst][2]) for inst in self.instances(st)]
        return bool(ips) and all(ip and self.addr6(st, ip, pfx) for ip in ips)

    def file6(self, st, dev):
        """The prefix whose IPv6 a .ovpn of ``dev`` issued now lets in (no ``block-ipv6``: ``v6_issued``), None — the
        file blocks IPv6 (gw/issued.py ``v6``: the mark ``v6`` goes only to such files)."""
        return self.v6_given(st) if self.v6_issued(st, dev) else None

    def keep_sticky(self, st):
        """The first time IPv6 is given: ``gateway.v6.sticky`` += openvpn (the caller saves the state)."""
        if not self.v6_given(st):
            return
        rec = st["gateway"]["v6"]                       # given -> the record is a valid dict (v6net.conf)
        have = rec.get("sticky") if isinstance(rec.get("sticky"), list) else []
        if self.kind not in have:
            rec["sticky"] = sorted(set(have) | set([self.kind]))

    def devices(self, st):
        """Devices of the inbound whose id can be a certificate CN and a ccd file name as it is."""
        out, bad = [], []
        for d in tunnel.devices(st, self.kind):
            (out if tunnel.safe_id(d) else bad).append(d)
        if bad:
            tunnel.log_tr(self.kind, "gw_in_openvpn.log.skipped_id", devices=", ".join(str(d["id"]) for d in bad))
        return out

    # ── keys and certificates ──
    def prepare(self, st, sec, runner=None):
        """CA, server certificate, tls-crypt key; addresses and certificates of the devices. -> created."""
        cfg = self.cfg(st)
        done = []
        if "udp_port" not in cfg:
            cfg["udp_port"] = self.default_port()
        if "tcp_port" not in cfg:
            cfg["tcp_port"] = 0
        self.keep_sticky(st)                            # V6T (Р-14): server-ipv6 stays once IPv6 was given
        devices = self.devices(st)
        for d in devices:
            for ak in self.addr_kinds(st):
                _, new = tunnel.ensure_ip(st, d, ak)
                if new:
                    done.append(trs("gw_in_openvpn.made.addr", pool=ak, device=d["id"]))

        def need(*keys):
            return any(not tunnel.sget(sec, k) for k in keys)

        if runner is None and (need("ovpn.ca.key", "ovpn.ca.crt", "ovpn.server.key", "ovpn.server.crt",
                                    "ovpn.tls_crypt")
                               or any(need("dev.%s.ovpn.key" % d["id"], "dev.%s.ovpn.crt" % d["id"]) for d in devices)):
            raise InboundError(tr("gw_in_openvpn.err.certs_on_apply"))
        tunnel.ensure_dir(self.dir())
        new_ca = False
        if runner is None and self.crl_needed(sec, devices):
            raise InboundError(tr("gw_in_openvpn.err.crl_on_apply"))
        if need("ovpn.ca.key", "ovpn.ca.crt"):
            key, crt = pki.new_ca(runner, self.dir(), "Kaskad OpenVPN CA")
            tunnel.sput(sec, "ovpn.ca.key", key)
            tunnel.sput(sec, "ovpn.ca.crt", crt)
            new_ca = True
            done.append(trs("gw_in_openvpn.made.ca"))
        ca_key, ca_crt = tunnel.sget(sec, "ovpn.ca.key"), tunnel.sget(sec, "ovpn.ca.crt")
        if new_ca or need("ovpn.server.key", "ovpn.server.crt"):
            key, crt = pki.issue(runner, self.dir(), ca_key, ca_crt, SERVER_CN, "server")
            tunnel.sput(sec, "ovpn.server.key", key)
            tunnel.sput(sec, "ovpn.server.crt", crt)
            done.append(trs("gw_in.made.server_cert"))
        if need("ovpn.tls_crypt"):
            tunnel.sput(sec, "ovpn.tls_crypt", self.genkey_tls_crypt(runner))
            done.append(trs("gw_in_openvpn.made.tls_crypt"))
        for d in devices:
            if new_ca or need("dev.%s.ovpn.key" % d["id"], "dev.%s.ovpn.crt" % d["id"]):
                key, crt = pki.issue(runner, self.dir(), ca_key, ca_crt, d["id"], "client")
                tunnel.sput(sec, "dev.%s.ovpn.key" % d["id"], key)
                tunnel.sput(sec, "dev.%s.ovpn.crt" % d["id"], crt)
                done.append(trs("gw_in_openvpn.made.cert", device=d["id"]))
        done += self.ensure_crl(sec, runner, devices, fresh=new_ca)
        return done

    # ── the CRL ──
    @staticmethod
    def book(sec):
        """{"ca": CA fingerprint, "issued": {device id: serial}, "revoked": {serial: {"device", "at"}},
        "made": epoch of the CRL} from the secrets (a JSON string), {} if none or broken."""
        try:
            doc = json.loads(tunnel.sget(sec, BOOK) or "{}")
        except ValueError:
            doc = {}
        return doc if isinstance(doc, dict) else {}

    @staticmethod
    def _serial(crt):
        try:
            return pki.serial_hex(crt) if crt else None
        except (ValueError, IndexError, TypeError):
            return None

    def _next_book(self, sec, devices, fresh=False):
        """The book after this prepare: (book, revoked_changed). ``fresh`` — the CA was just made: a new book
        (the serials of the old CA mean nothing to it)."""
        ca_crt = tunnel.sget(sec, "ovpn.ca.crt")
        fp = pki.sha256_fingerprint(ca_crt) if ca_crt else ""
        old = self.book(sec)
        book = {"ca": fp, "issued": {}, "revoked": {}, "made": old.get("made") or 0}
        if old.get("ca") == fp and not fresh:
            book["issued"] = dict((k, v) for k, v in (old.get("issued") or {}).items() if isinstance(v, str))
            book["revoked"] = dict((k, v) for k, v in (old.get("revoked") or {}).items() if isinstance(v, dict))
        before = set(book["revoked"])
        now = int(tunnel.now())
        for dev_id, serial in sorted(book["issued"].items()):
            if self._serial(tunnel.sget(sec, "dev.%s.ovpn.crt" % dev_id)) != serial:
                book["revoked"][serial] = {"device": dev_id, "at": now}      # deleted, revoked or replaced
                del book["issued"][dev_id]
        for d in devices:
            serial = self._serial(tunnel.sget(sec, "dev.%s.ovpn.crt" % d["id"]))
            if serial:
                book["issued"][d["id"]] = serial
                book["revoked"].pop(serial, None)
        return book, set(book["revoked"]) != before or old.get("ca") != fp or fresh

    def crl_needed(self, sec, devices):
        if not tunnel.sget(sec, "ovpn.ca.crt"):
            return False
        book, changed = self._next_book(sec, devices)
        return changed or not tunnel.sget(sec, CRL) or int(tunnel.now()) - int(book.get("made") or 0) > CRL_REFRESH

    def ensure_crl(self, sec, runner, devices, fresh=False):
        """The book follows the certificates; the CRL is made again when a certificate was revoked, the CA is
        new, or it is a year old. -> created."""
        book, changed = self._next_book(sec, devices, fresh)
        done = []
        now = int(tunnel.now())
        if changed or not tunnel.sget(sec, CRL) or now - int(book.get("made") or 0) > CRL_REFRESH:
            revoked = [(s, int((r or {}).get("at") or now)) for s, r in sorted(book["revoked"].items())]
            crl = pki.crl(runner, self.dir(), tunnel.sget(sec, "ovpn.ca.key"), tunnel.sget(sec, "ovpn.ca.crt"), revoked)
            tunnel.sput(sec, CRL, crl)
            book["made"] = now
            done.append(trs("gw_in_openvpn.made.crl", n=len(revoked)))
        text = json.dumps(book, sort_keys=True)
        if text != (tunnel.sget(sec, BOOK) or ""):
            tunnel.sput(sec, BOOK, text)
        return done

    def genkey_tls_crypt(self, runner):
        d = tempfile.mkdtemp(prefix=".tc-", dir=self.dir())
        try:
            os.chmod(d, 0o700)
            p = os.path.join(d, "tc.key")
            res = runner.run([self.openvpn_bin(runner), "--genkey", "secret", p])
            text = util.read_text(p) or ""
            if not res.ok or "BEGIN OpenVPN Static key V1" not in text:
                raise InboundError("openvpn --genkey secret: %s" % (tunnel.cmd_error(res) if not res.ok else tr("gw_in_openvpn.no_key")))
            return text
        finally:
            shutil.rmtree(d, ignore_errors=True)

    # ── render ──
    def server_conf(self, st, inst):
        _, dev, _, _, proto = _INST[inst]
        net = self.network(inst)
        run = self.run_dir(inst)
        lines = [
            "# Kaskad 3 gateway: OpenVPN %s inbound (%s). Written by kaskadctl, edits are lost." % (inst.upper(), dev),
            "port %d" % self.port(st, inst),
            "proto %s" % proto,
            "dev %s" % dev,
            "dev-type tun",
            "topology subnet",
            "server %s %s" % (net.network_address, net.netmask),
        ] + self.server6_lines(st, inst) + [                     # V6T (Р-14): server-ipv6 or the cut
            "client-config-dir %s" % self.ccd_dir(inst),
            "ccd-exclusive",
            "ca %s" % self.path("ca.crt"),
            "cert %s" % self.path("server.crt"),
            "key %s" % self.path("server.key"),
            "dh none",
            "tls-crypt %s" % self.path("tc.key"),
            "crl-verify %s" % self.crl_path(),
            "tls-version-min 1.2",
            "data-ciphers %s" % CIPHERS,
            "keepalive 10 60",
            "user %s" % RUN_USER,
            "group %s" % RUN_GROUP,
            "persist-key",
            "persist-tun",
        ]
        if inst == "udp":
            # several addresses on the node (k3/SPEC-multi-ip.md §1.2): the answer goes from the address the client
            # wrote to (IP_PKTINFO), not from the one of the default route — else the client's NAT drops it
            lines += ["explicit-exit-notify 1", "multihome"]
        lines += [
            'push "redirect-gateway def1 ipv6"',
            'push "dhcp-option DNS %s"' % tunnel.dns(st),
            "status %s/status 10" % run,
            "status-version 2",
            "management %s/mgmt.sock unix" % run,
            "verb 3",
        ]
        return "\n".join(lines) + "\n"

    def render(self, st, sec):
        need = ("ovpn.ca.crt", "ovpn.server.crt", "ovpn.server.key", "ovpn.tls_crypt", CRL)
        if any(not tunnel.sget(sec, k) for k in need):
            raise InboundError(tr("gw_in_openvpn.err.no_certs"))
        files = {
            self.path("ca.crt"): (tunnel.sget(sec, "ovpn.ca.crt"), 0o600),
            self.path("server.crt"): (tunnel.sget(sec, "ovpn.server.crt"), 0o600),
            self.path("server.key"): (tunnel.sget(sec, "ovpn.server.key"), 0o600),
            self.path("tc.key"): (tunnel.sget(sec, "ovpn.tls_crypt"), 0o600),
            self.crl_path(): (tunnel.sget(sec, CRL), 0o644),            # public: read by the server as nobody
        }
        devices = [d for d in self.devices(st) if tunnel.sget(sec, "dev.%s.ovpn.crt" % d["id"])]
        pfx6 = self.v6_given(st)
        for inst in self.instances(st):
            files[self.conf_path(inst)] = (self.server_conf(st, inst), 0o600)
            ak = _INST[inst][2]
            mask = self.network(inst).netmask
            for d in devices:
                ip = tunnel.device_ip(d, ak)
                if ip:
                    files[os.path.join(self.ccd_dir(inst), d["id"])] = (
                        "ifconfig-push %s %s\n" % (ip, mask) + self.ccd6(st, inst, ip, pfx6), 0o644)   # V6T: + IPv6
        return files

    def unit_texts(self, runner):
        exe = self.openvpn_bin(runner)
        out = {}
        for inst, dev, _, _, _ in INSTANCES:
            out[self.unit(inst)] = "\n".join([
                "[Unit]",
                "Description=Kaskad 3 gateway: OpenVPN %s inbound (%s)" % (inst.upper(), dev),
                "After=network-online.target kaskad-net.service",
                "Wants=network-online.target",
                "",
                "[Service]",
                "Type=notify",
                "RuntimeDirectory=kaskad-gw-ovpn-%s" % inst,
                "RuntimeDirectoryMode=0700",
                "WorkingDirectory=%s" % self.dir(),
                "ExecStart=%s --suppress-timestamps --config %s" % (exe, self.conf_path(inst)),
                "Restart=on-failure",
                "RestartSec=5s",
                "CapabilityBoundingSet=CAP_IPC_LOCK CAP_NET_ADMIN CAP_NET_BIND_SERVICE CAP_NET_RAW CAP_SETGID "
                "CAP_SETUID CAP_SYS_CHROOT CAP_DAC_OVERRIDE CAP_AUDIT_WRITE",
                "LimitNPROC=10",
                "DeviceAllow=/dev/null rw",
                "DeviceAllow=/dev/net/tun rw",
                "ProtectSystem=true",
                "ProtectHome=true",
                "KillMode=process",
                "",
                "[Install]",
                "WantedBy=multi-user.target",
                "",
            ])
        return out

    # ── interface of §3 ──
    def requirements(self, runner):
        ok = tunnel.module_available(runner, "tun") or os.path.exists(paths.P("/dev/net/tun"))
        return {"kind": self.kind, "engine": self.engine, "packages": ["openvpn", "openssl"], "modules": ["tun"],
                "ports": [{"proto": "udp", "port": self.default_port()}], "supported": ok,
                "why": "" if ok else tr("gw_in.why.no_tun")}

    def install(self, runner):
        tunnel.install_packages(runner, ["openvpn", "openssl"], {"openvpn": ["openvpn.service"]})
        tunnel.modprobe(runner, ["tun"])
        tunnel.ensure_dir(self.dir())
        tunnel.install_units(runner, self.unit_texts(runner))
        tunnel.log_tr(self.kind, "gw_in.log.installed")

    def uninstall(self, runner):
        tunnel.remove_units(runner, self.units())
        tunnel.close_ufw(runner, self.dir(), self.kind)
        tunnel.remove_tree(self.dir())
        tunnel.remove_tree(self.pub_dir())
        tunnel.unmask_packages(runner, ["openvpn"])
        tunnel.log_tr(self.kind, "gw_in.log.removed_keys")

    def kick(self, inst, cns):
        """Cut connected clients of removed devices (best effort: the instance may be restarting)."""
        sock = os.path.join(self.run_dir(inst), "mgmt.sock")
        if not cns or not os.path.exists(sock):
            return []
        try:
            return self.management(sock, ["kill %s" % cn for cn in cns])
        except (OSError, socket.error) as e:
            tunnel.log_tr(self.kind, "gw_in_openvpn.log.kick_failed", devices=", ".join(cns), error=e)
            return []

    def public_dir(self, path):
        """A directory the server reads as nobody: 0755 (the parent /etc/openvpn too, if we make it)."""
        parent = os.path.dirname(path)
        if not os.path.isdir(parent):
            self.public_dir(parent)
        util.ensure_dir(path, 0o755)

    def apply(self, st, sec, runner):
        self.cfg(st)
        issued_before = dict(self.book(sec).get("issued") or {})
        prepared = self.prepare(st, sec, runner)
        issued_after = self.book(sec).get("issued") or {}
        rekeyed = sorted(dev for dev, serial in issued_before.items()       # a new certificate (gw device reset):
                         if issued_after.get(dev) not in (None, serial))     # the old one is in the CRL, kill it
        tunnel.ensure_dir(self.dir())
        self.public_dir(self.pub_dir())
        before = {}
        for inst, _, _, _, _ in INSTANCES:
            d = self.ccd_dir(inst)
            before[inst] = set(os.listdir(d)) if os.path.isdir(d) else set()
            tunnel.remove_tree(self.old_ccd_dir(inst))  # an earlier build's, root-only: the new config moves away
        for inst in self.instances(st):
            self.public_dir(self.ccd_dir(inst))         # openvpn refuses to start without it, even empty
        files = self.render(st, sec)
        ccds = [self.ccd_dir(i[0]) for i in INSTANCES]
        old_ccd = dict((p, util.read_text(p)) for p in files if os.path.dirname(p) in ccds)     # V6T: what changed in them
        changed = tunnel.write_files(files)
        units_changed = set(tunnel.refresh_units(runner, self.unit_texts(runner)))
        core = [self.path(n) for n in ("ca.crt", "server.crt", "server.key", "tc.key")]
        on = tunnel.wanted(st, self.kind)
        actions = {}
        for inst, _, _, _, proto in INSTANCES:
            unit = self.unit(inst)
            ccd = self.ccd_dir(inst)
            keep = [p for p in files if os.path.dirname(p) == ccd]
            removed = tunnel.prune(ccd, keep)
            if inst not in self.instances(st):
                actions[inst] = "stopped" if tunnel.stop_unit(runner, unit) else "off"
                if os.path.exists(self.conf_path(inst)):
                    os.unlink(self.conf_path(inst))
                tunnel.remove_tree(ccd)
                continue
            if not on:
                actions[inst] = "stopped" if tunnel.stop_unit(runner, unit) else "off"
                continue
            if tunnel.run_unit(runner, unit, self.title):
                actions[inst] = "started"
            elif unit in units_changed or self.conf_path(inst) in changed or any(p in changed for p in core):
                tunnel.systemctl(runner, "restart", unit)
                actions[inst] = "restarted"
            else:
                # V6T: only the push of IPv6 changed — nobody is cut (the session keeps what it has until it reconnects)
                moved = [os.path.basename(p) for p in changed
                         if os.path.dirname(p) == ccd and os.path.basename(p) in before[inst]
                         and not _only6(old_ccd.get(p), files[p][0])]
                cut = sorted(set(removed) | set(moved) | set(rekeyed))
                self.kick(inst, cut)
                actions[inst] = ("cut %s" % ",".join(cut)) if cut else "unchanged"
        got6 = sorted(set(os.path.basename(p) for p in changed if p in old_ccd and old_ccd[p] is not None
                          and not _ccd6(old_ccd[p]) and _ccd6(files[p][0])))
        lost6 = sorted(set(os.path.basename(p) for p in changed if p in old_ccd and old_ccd[p] is not None
                           and _ccd6(old_ccd[p]) and not _ccd6(files[p][0])))
        if got6 or lost6:                               # V6T: the soft mark — only a .ovpn still with block-ipv6
            from kaskad.gw import issued, reissue      # (REV-3317-V6T-V3 №3); the push gone — the mark too
            try:
                got6 = issued.without6(self.kind, got6)
                if got6:
                    reissue.mark(self.kind, got6, ["v6"], False, st=st)
                if lost6:
                    reissue.drop_what(self.kind, "v6", ids=lost6, st=st)
            except (OSError, ValueError) as e:
                util.log_tr("gw_ops.log.reissue_mark", err=e)
        want = []
        if on:
            for inst in self.instances(st):
                want.append((self.port(st, inst), "udp" if inst == "udp" else "tcp"))
        tunnel.sync_ufw(runner, self.dir(), self.kind, want)
        names = [os.path.relpath(p, self.pub_dir() if p.startswith(self.pub_dir() + os.sep) else self.dir())
                 for p in changed]
        if names or prepared or any(a not in ("unchanged", "off") for a in actions.values()):
            with util.journal_lang():
                tunnel.log(self.kind, tr("gw_in_openvpn.log.applied",
                                         actions=", ".join("%s %s" % (k, v) for k, v in sorted(actions.items())),
                                         files=", ".join(names) or tr("gw_in.log.no_changes"),
                                         created=tr("gw_in.log.created", items=", ".join(retr(prepared))) if prepared else ""))
        return {"action": actions, "changed": names, "prepared": prepared}

    def status(self, runner):
        inst_status = {}
        sessions = []
        for inst, _, _, _, _ in INSTANCES:
            unit = self.unit(inst)
            installed = tunnel.unit_installed(unit)
            running = installed and tunnel.is_active(runner, unit)
            port = None
            for line in (util.read_text(self.conf_path(inst)) or "").splitlines():
                f = line.split()
                if len(f) == 2 and f[0] == "port" and f[1].isdigit():
                    port = int(f[1])
            inst_status[inst] = {"running": running, "port": port, "unit": unit}
            if running:
                for s in parse_status(util.read_text(os.path.join(self.run_dir(inst), "status"))):
                    s["transport"] = inst
                    sessions.append(s)
        installed = any(tunnel.unit_installed(u) for u in self.units())
        main = inst_status["udp"] if inst_status["udp"]["port"] else inst_status["tcp"]
        out = {"kind": self.kind, "installed": installed,
               "running": any(v["running"] for v in inst_status.values()), "port": main["port"],
               "instances": inst_status, "sessions": sessions, "units": self.units()}
        if inst_status["udp"]["running"] and multihome_supported(paths.P("/usr/sbin/openvpn")) is False:
            out["warnings"] = [tr("gw_in_openvpn.mh_warning")]
        return out

    # ── issuance ──
    def issue(self, st, sec, device, os=None):
        dev = tunnel.find_device(st, device)
        p = issue_os.platform_of(dev, os)
        if dev.get("id") not in [d["id"] for d in self.devices(st)]:
            raise InboundError(tr("gw_in.err.not_user", device=tunnel.device_name(dev), title="OpenVPN"))
        blocks = {"ca": tunnel.sget(sec, "ovpn.ca.crt"), "cert": tunnel.sget(sec, "dev.%s.ovpn.crt" % dev["id"]),
                  "key": tunnel.sget(sec, "dev.%s.ovpn.key" % dev["id"]), "tls-crypt": tunnel.sget(sec, "ovpn.tls_crypt")}
        if not all(blocks.values()):
            raise InboundError(tr("gw_in_openvpn.err.no_device_cert", device=tunnel.device_name(dev)))
        host = tunnel.client_host(st)                 # R-3318a: verify-x509-name of a fixed CN — a name is fine
        remotes = ["remote %s %d %s" % (host, self.port(st, inst), "udp" if inst == "udp" else "tcp")
                   for inst in self.instances(st)]
        if not remotes:
            raise InboundError(tr("gw_in_openvpn.err.no_ports"))
        lines = ["# Kaskad · %s · OpenVPN" % tunnel.device_name(dev).replace("\n", " "),
                 "client", "dev tun", "nobind", "persist-key", "persist-tun", "resolv-retry infinite"]
        lines += remotes
        if len(remotes) > 1:
            lines.append("server-poll-timeout 10")
        lines += ["remote-cert-tls server", "verify-x509-name %s name" % SERVER_CN,
                  "ignore-unknown-option data-ciphers", "data-ciphers %s" % CIPHERS,
                  "tls-version-min 1.2"]
        if not self.v6_issued(st, dev):
            # IPv6 the server pushes into the tunnel (redirect-gateway ipv6) is answered here with «no
            # route»: no leak past the tunnel. OpenVPN 2.6 refuses it pushed — so it is the client's own.
            # V6T (Р-14, И-9): left out only while IPv6 is given to this device — server-ipv6 stays from then on
            lines += ["ignore-unknown-option block-ipv6", "block-ipv6"]
        lines.append("verb 3")
        if p == "windows":
            lines.append("block-outside-dns")
        for tag in ("ca", "cert", "key", "tls-crypt"):
            lines += ["<%s>" % tag, blocks[tag].strip(), "</%s>" % tag]
        hint = tr("gw_in_openvpn.hint." + p) if p in HINT_PLATFORMS else None
        notes = [hint] if hint else []
        if len(remotes) > 1:
            notes.append(tr("gw_in_openvpn.udp_then_tcp"))
        rec = tunnel.record("ovpn", tr("gw_in_openvpn.rec.ovpn"), "\n".join(lines) + "\n", "kaskad-openvpn.ovpn", notes)
        return tunnel.result(self.kind, [rec])


registry.register(OpenVpnInbound)
