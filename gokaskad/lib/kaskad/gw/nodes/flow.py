"""An exit node installed by the gateway over SSH (SPEC-exit-node-install-key-2026-11-10, К12, раздел 3, 7.2).

The person's part runs in the command (``add``): Ш1 the host key shown and confirmed BEFORE the password leaves the
gateway, the probe; the choice (products, modes, ports) checked against what the node has; Ш2 the package; Ш3 the key
(checked by К4 п. 1–11 — ``kik.make``) and the record «ждёт привязки» (the task file); Ш4 ``--install-key check`` from
/run (a refusal — nothing on the node); Ш5 the user kaskad and the mediator, the sign-in as kaskad checked, the line
``kaskad-setup:<iid>`` gone, root closed, the password forgotten. The rest runs as the service
``kaskad-exit-node@<iid>`` (``run``) that a reboot of the gateway restarts from the step in the task file: Ш6 the
package (resumed from ``have``), Ш7 the start (a lost answer never starts a second one), Ш9 waiting (a failed poll is
no failure), Ш10 the binding by the tag (3.5) and the exits into the pool through ``ops.exit_add`` (the key on stdin),
the legs checked; Ш11 the cleaning (``install-rollback`` if anything changed, ``unenroll`` if the node was not ours).

Secrets: the root password — only in the memory of ``add`` (sshc); the exits — from the result straight to
``exit_add``; the entries of panels (``access``) — never stored on the gateway: shown once to the person waiting (the
node keeps result.json 0600 until ``install-ack``; nobody looked within ACCESS_WAIT — acknowledged, the person is told
how to get a new password). The task file and the journal hold codes, the iid, the node id, the first 8 signs of the
tag — never a key of an exit, an access, a password or the GitHub key."""

import contextlib
import ipaddress
import json
import os
import re
import socket
import ssl
import time

from ... import ghkey, paths, util
from ...errors import ConflictError, KaskadError, USAGE
from ...i18n import tr, trn
from . import agent, kik, pkg, result, scripts, sshc, store

TAG_TTL = 30 * 60                   # 3.5: the tag lives 30 minutes from the key
CLOCK_SKEW = 300                    # 3.1
MEM_MIN = 768                       # Match goInstaller IK_MIN_MEM, MemTotal in MiB, before the product picker.
DISK_MIN = 2048
WAIT_TOTAL = 75 * 60                # 3.4
POLL = 5
POLL_FAST = (1.5, 2.5, 5.0)         # adaptive fast-start polling for real wait() / legs_each() runs
_PKG_CHUNK_MIN = 1 << 20            # 1 MiB default (compatible with all older deployed kaskad-node agents)
_PKG_CHUNK_MAX = 4 << 20            # 4 MiB max when negotiated via pkg-begin response
CALL_FAILS_MAX = 120                # Ш6/Ш9: failed calls in a row before the step gives up (each call: 4 tries)
ACCESS_WAIT = 30 * 60
PUT_TRIES = 3                       # 3.3: a file whose sum does not match goes again at most three times
UNIT = "kaskad-exit-node@%s.service"
SYSTEMD_UNIT = "kaskad-exit-node@.service"
TIMEOUTS = {"tool-run": 40, "package-plan": 40, "package-install": 260, "swap-enable": 300,
            "version": 30, "protection": 60, "info": 30, "diagnostics": 25, "journal-rotate": 30,
            "pkg-begin": 30, "pkg-put": 90, "pkg-verify": 300, "install-start": 60,
            "install-status": 30, "install-result": 60, "install-ack": 30, "install-rollback": 990, "unenroll": 60,
            "caps": 130, "user-add": 130, "user-del": 130, "docker-user-lock": 60,
            "heal-compat": 300, "compat-restore": 60}     # kaskad-node 1.1.0 waits for goInstaller ≤ 120 s
# (install-rollback: the mediator gives the rollback ≤ 900 s, then — 1.2.0, Н-122 — the images ≤ 60 s more)
DEFAULT_DNS = ["1.1.1.1", "1.0.0.1"]   # the default of goAmnezia (lib/export.sh GA_EXPORT_DNS_DEFAULT)
# Owner 17.11: a new goAmnezia pro exit node gets AmneziaWG 3.1 (was awg2 / 2.0) — the panel window, the wizard and
# ``gw exit-node add`` without --ga-profile. Only the choice of a new installation: nodes that stand keep their profiles
# (their exits are in the pool already; «Добавить выход» / «Взять выходы» ask the node what it has, manage.PROFILES).
DEFAULT_GA_PROFILE = ("awg3", "3.1")


def default_ga_profile(port):
    """The one profile of goAmnezia pro a new node gets when the person named none (К3.4a: awg3 with line 3.1)."""
    return {"profile": DEFAULT_GA_PROFILE[0], "line": DEFAULT_GA_PROFILE[1], "port": port, "preset": "default"}
OS_OK = {"ubuntu": (24, 4), "debian": (12, 0)}

OPS = ("user-add", "user-del")      # Н-75: the actions on a product that stands (``detail.op`` of their refusals)

_now = time.time                    # tests replace these
_sleep = time.sleep


class NodeError(KaskadError):
    """A step refused or failed: ``ncode`` — the code of К10 (of the node, the installer, the mediator or the gateway),
    ``detail`` — its detail (foreign values already cleaned)."""

    def __init__(self, ncode, detail=None, message=None):
        self.ncode, self.detail = ncode, dict(detail or {})
        self.record = None              # the id of Kaskad's own node record that refused (_same_host), never a node's word
        super().__init__(message or text(ncode, self.detail), data={"code": ncode, "detail": self.detail})


def _hex(n):
    return os.urandom(n).hex()


def new_nid():
    return "n-" + _hex(4)


def new_iid():
    return _hex(8)


REC_PLACES = ("panel", "cli")


_DOCKER_CAUSES = ("podman", "package", "lock", "space", "dns", "service", "api", "network", "overlap", "firewall")
_INSTALL_CAUSES = ("lock", "space")
_REASON_CAUSES = {
    "lock": "lock",
    "apt_lock": "lock",
    "dpkg_lock": "lock",
    "space": "space",
    "disk_full": "space",
    "no_space": "space",
}


def docker_code(code, detail):
    """Keep the installer contract code. Only our known substeps can become support codes."""
    if code != "E_INSTALL_FAILED" or not isinstance(detail, dict) or detail.get("product") != "goamnezia":
        return None
    step = detail.get("step")
    if not isinstance(step, str) or step.partition(":")[0] != "docker":
        return None
    cause = step.partition(":")[2]
    return "E_DOCKER_" + cause.upper() if cause in _DOCKER_CAUSES else "E_DOCKER"


def install_code(code, detail):
    """Classify non-docker E_INSTALL_FAILED substeps (<step>:lock or <step>:space) into fixed support codes."""
    if code != "E_INSTALL_FAILED" or not isinstance(detail, dict):
        return None
    step = detail.get("step")
    if not isinstance(step, str) or ":" not in step:
        return None
    base, _, cause = step.partition(":")
    if not base or (detail.get("product") == "goamnezia" and base == "docker") \
            or not result._TOKEN.match(base) or cause not in _INSTALL_CAUSES:
        return None
    return "E_INSTALL_" + cause.upper()


def text(code, detail=None, message=None, rec=None):
    """The words of a code for a person, in the language of the moment (раздел 7.2 п. 8): our own text by ``code``;
    the node's ``message`` — only a cleaned detail after it; a step of the product for E_INSTALL_FAILED (К0 п. 11).
    ``rec`` — the refusal is by Kaskad's own record of the address (_same_host: NodeError.record; never a key of the
    detail — a node's answer may carry any) and where it is said: "panel" (the window offers «Удалить ноду»), "cli"
    (the command); True — the words name neither (the wizard)."""
    diagnostic = docker_code(code, detail)
    if diagnostic:
        return tr("gw_nodes.code." + diagnostic)
    ic = install_code(code, detail)
    if ic:
        base_step = detail["step"].partition(":")[0]
        prod = _title(detail["product"]) if detail.get("product") in kik.PRODUCTS else "goAmnezia pro / goVLESS"
        return tr("gw_nodes.code." + ic, product=prod, step=result.clean(base_step, 32))
    d = dict((k, result.clean(v, 80) if isinstance(v, str) else v) for k, v in (detail or {}).items()
             if not isinstance(v, (dict, list)))
    if isinstance(d.get("product"), str):
        d["product"] = _title(d["product"])
    if code == "E_NODE_PRESENT" and not d.get("name"):
        d["name"] = d.get("host") or "?"           # a refusal recorded by 3.3.7.23 (no name yet): its address
    if code == "E_MEM_LOW":
        d.setdefault("min_mb", MEM_MIN)
        target = ((d.get("name") if isinstance(d.get("name"), str) else "").strip()
                  or (d.get("host") if isinstance(d.get("host"), str) else "").strip())
        if target:
            d["target"] = target
    if isinstance(d.get("rule"), str) and re.match(r"\A[a-z_]{1,32}\Z", d["rule"]):
        from ...i18n import has as _has
        if _has("gw_nodes.rule." + d["rule"]):
            d["rule"] = tr("gw_nodes.rule." + d["rule"])
    key = "gw_nodes.code.%s" % code
    from ...i18n import has, lookup
    var = _variant(code, d)
    op = d.get("op") if d.get("op") in OPS else None
    # U1.2: our words by ``what`` / ``field`` / ``reason`` of a refusal; Н-75: a refusal of giving or removing an exit
    # (``op``) is not «не поставился» of an installation
    # review 3.3.7.23 (b, e): the words of a refusal by the record — by the place, never by the detail
    recs = (([key + ".rec_" + rec] if rec in REC_PLACES else []) + [key + ".rec"]) if rec else []
    for k in recs + ([key + "." + var] if var else []) + ([key + "." + op.replace("-", "_")] if op else []):
        if has(k):
            key = k
            break
    if has(key):
        words = tr(key, **dict((n, d.get(n, "?")) for n in re.findall(r"\{([a-z_]+)\}", lookup(key) or "")))
    else:
        words = tr("gw_nodes.code.other", code=result.clean(code, 40))
    if code == "E_INSTALL_FAILED" and d.get("step") and d.get("step") != op:
        words += " " + tr("gw_nodes.code.step", step=d["step"])
    m = result.clean(message, 200) if message else ""
    return words + (" " + tr("gw_nodes.code.detail", text=m) if m else "")


def _variant(code, d):
    """The part of the detail that changes the words of a code (U1.2: E_UNSUPPORTED ``what``, E_KEY_FIELD_VALUE
    ``field`` without ``path``, E_NOT_ALLOWED ``reason``) -> a key suffix [a-z0-9_] or None."""
    v = None
    if code == "E_UNSUPPORTED" and isinstance(d.get("what"), str):
        v = d["what"]
        if v.startswith("feature:profile-"):
            d["profile"] = v[len("feature:profile-"):][:16]
            v = "feature:profile-x"
    elif code == "E_KEY_FIELD_VALUE" and "path" not in d and isinstance(d.get("field"), str):
        v = "field_" + d["field"]
    elif code == "E_NOT_ALLOWED" and isinstance(d.get("reason"), str):
        v = d["reason"]
    elif code == "E_CAPS_OLD" and str(d.get("product") or "").lower() == "goinstaller":
        v = "goinstaller"                           # Н-75: goInstaller itself cannot (or is not there) — not «{product}»
    elif code == "E_ROLLBACK_PENDING" and isinstance(d.get("iid"), str) and kik.IID(d["iid"]):
        v = "rolled_back" if d.get("rolled_back") is True else "iid"
    elif code == "E_NODE_PRESENT" and d.get("why") == "same":
        v = "same"                                  # NODE-RETAKE: this very node, in the list under another address
    elif code == "E_PRODUCT_PRESENT" and d.get("take") == "no":
        v = "notake"                                # review 3.3.7.23 (d): its exits cannot be taken (take_why)
    elif code == "E_MEM_LOW" and isinstance(d.get("target"), str) and d["target"]:
        v = "named"
    elif code == "E_ADDR6" and d.get("required") is True:
        v = "required"
    elif code == "E_DNS_NO_RECORD" and str(d.get("type") or "").upper() == "AAAA":
        v = "aaaa"
    elif code == "E_SETUP_FAILED" and isinstance(d.get("step"), str):
        # NODE-RETAKE: the words of the step of Ш5 (the setup's refusals and failures, the gateway's own steps); a step
        # with no words of its own (a node's word) — the general text with the step cleaned
        v = d["step"]
        m = re.match(r"\Ano_([a-z0-9]{1,16})\Z", v)
        if m:
            d["cmd"], v = m.group(1), "no_cmd"
        elif v.startswith("kaskad_") and v != "kaskad_version":
            v = "kaskad_ssh"
    if v is None:
        return None
    v = re.sub(r"[^a-z0-9]+", "_", v.lower()).strip("_")
    return v[:40] or None


def log(event, **kw):
    """The journal of the gateway (раздел 9 п. 7): an event with the iid, the node and the code; the tag — 8 signs."""
    parts = ["GW exit-node %s" % event] + ["%s=%s" % (k, v) for k, v in sorted(kw.items()) if v is not None]
    util.log_action(" ".join(parts))


# ── the person's side ─────────────────────────────────────────────────────

class Ui(object):
    """What ``add`` asks and says (the CLI gives the terminal; the tests — their answers). ``choose`` — numbered
    choices only (the owner's rule: «1) Да  2) Нет  Выбор [1]:»)."""

    def say(self, line):
        pass

    def choose(self, question, options, default=1, flag=None):
        return default

    def password(self, prompt):
        raise KaskadError(tr("gw_nodes.err.no_password"), code=USAGE)

    def show_secret(self, lines):
        pass

    def seen(self, kind, data):
        """What the window of the panel shows beside the next question (NODE-W1): ``"hostkey"`` — {"fp", "type"};
        ``"setup"`` — Ш5 begins (the window may cancel no more). The CLI says it in words (``say``) and ignores this."""

    def what(self, opts, info):
        """The window of the panel (NODE-W1, SPEC-exit-node-web-manual W2 п. 4): the choice of the products, modes,
        families and protection — asked AFTER the sign-in and the probe (``info``), written into ``opts``. -> True when
        ``opts`` changed (``add`` checks the typed values again). The CLI has its answers before ``add``: False."""
        return False


def host_ok(host):
    """The address of a node a person typed (раздел 9 п. 1): a public IPv4/IPv6 or a domain by К3.4."""
    if kik.v4_pub(host) or kik.v6_pub(host):
        return True
    return kik.domain_ok(host)


def _ssh_key(nid):
    """The gateway's key for the node (ed25519, no passphrase; 0600) -> «ssh-ed25519 <blob>»."""
    d = store.node_dir(nid)
    os.makedirs(d, 0o700, exist_ok=True)
    os.chmod(d, 0o700)
    path = store.key_file(nid)
    if not os.path.exists(path):
        import subprocess
        p = subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "kaskad-node:" + nid, "-f", path],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        if p.returncode != 0:
            raise NodeError("E_SETUP_FAILED", {"step": "keygen"})
        os.chmod(path, 0o600)
        os.chmod(path + ".pub", 0o600)
    with open(path + ".pub", encoding="ascii") as f:
        parts = f.read().split()
    pub = " ".join(parts[:2])
    if not kik.PUBKEY(pub):
        raise NodeError("E_SETUP_FAILED", {"step": "keygen"})
    return pub


def pub_fp(pub):
    import base64
    return sshc.fingerprint(base64.b64decode(pub.split()[1]))


def check_facts(info, now, host=None):
    """Ш1: what the probe says — the clock, the memory, the system — before anything is built (the installer checks
    it again: К4 п. 14–15)."""
    if abs(info["time"] - int(now)) > CLOCK_SKEW:
        raise NodeError("E_CLOCK_SKEW", {"skew": abs(info["time"] - int(now))})
    nd = info["node"]
    if nd["mem_mb"] < MEM_MIN:
        d = {"mem_mb": nd["mem_mb"], "min_mb": MEM_MIN}
        if host:
            d["host"] = result.clean(host, 80)
        raise NodeError("E_MEM_LOW", d)
    if nd["arch"] != "amd64":
        raise NodeError("E_ARCH_UNSUPPORTED", {"arch": nd["arch"]})
    m = re.match(r"\A(ubuntu|debian)-([0-9]+)(?:\.([0-9]+))?\Z", nd["os"])
    if not m or (int(m.group(2)), int(m.group(3) or 0)) < OS_OK[m.group(1)]:
        raise NodeError("E_OS_UNSUPPORTED", {"os": nd["os"]})
    if nd["disk_free_mb"] < DISK_MIN:
        raise NodeError("E_DISK_LOW", {"free_mb": nd["disk_free_mb"], "min_mb": DISK_MIN})


CONFLICT_WARNS = ("whitevpn", "hostguard", "whitevpn_hostguard", "docker_user_drop", "ipv6_forwarding")


def parse_conflicts(raw):
    """Strict validator for ``conflicts`` from a node's ``info`` / ``probe`` (foreign input).
    Returns {"whitevpn", "hostguard", "docker_user_drop", "ipv6_forwarding"} or None when omitted/invalid."""
    if not isinstance(raw, dict):
        return None
    v6 = raw.get("ipv6_forwarding")
    return {
        "whitevpn": raw.get("whitevpn") is True,
        "hostguard": raw.get("hostguard") is True,
        "docker_user_drop": raw.get("docker_user_drop") is True,
        "ipv6_forwarding": v6 if isinstance(v6, bool) else None,
    }


def conflict_warnings(conflicts, has_v6=False):
    """Allow-listed warning codes for detected WhiteVPN / HostGuard / DOCKER-USER / IPv6-forwarding conflicts."""
    c = parse_conflicts(conflicts)
    if not c:
        return []
    out = []
    if c["whitevpn"] and c["hostguard"]:
        out.append("whitevpn_hostguard")
    elif c["whitevpn"]:
        out.append("whitevpn")
    elif c["hostguard"]:
        out.append("hostguard")
    if c["docker_user_drop"]:
        out.append("docker_user_drop")
    if has_v6 and c["ipv6_forwarding"] is False:
        out.append("ipv6_forwarding")
    return out


def conflict_texts(warnings):
    """Localized actionable warning lines for allow-listed conflict warning codes."""
    return [tr("gw_nodes.ui.conflict_" + code) for code in (warnings or []) if code in CONFLICT_WARNS]


def busy_ports(info):
    """{(proto, port): holder} of what listens on the node and what its registry reserves (7.2 п. 9, П п. 6)."""
    out = {}
    for p in info["listen"]:
        out.setdefault((p["proto"], p["port"]), p["holder"])
    for p in info["reserved"]:
        out.setdefault((p["proto"], p["port"]), p["owner"] or "unknown")
    return out


def check_ports(products, info):
    busy = busy_ports(info)
    for p in products:
        for proto, port, _b in kik.product_ports(p):
            if (proto, port) in busy:
                raise NodeError("E_PORT_BUSY", {"product": p["id"], "proto": proto, "port": port,
                                                "holder": busy[(proto, port)]})


def pilot_domain_ok(domain):
    """Canonical public DNS name only. No resolver search suffixes or special-use zones."""
    if type(domain) is not str or not 3 <= len(domain) <= 253 or not kik.domain_ok(domain):
        return False
    parts = domain.split(".")
    if any(len(label) > 63 for label in parts) or parts[-1] in {
            "localhost", "local", "lan", "home", "internal", "arpa", "onion", "alt", "test", "example", "invalid"}:
        return False
    try:
        for label in parts:
            if label.startswith("xn--"):
                label.encode("ascii").decode("idna")
    except UnicodeError:
        return False
    return bool(re.fullmatch(r"[a-z]{2,63}|xn--[a-z0-9-]{1,59}", parts[-1]))


def pilot_dns_ok(domain, host):
    """Both queries must succeed. In particular a timeout does not prove absence of AAAA."""
    if not pilot_domain_ok(domain) or not kik.v4_pub(host) or not ipaddress.IPv4Address(host).is_global:
        return False
    try:
        return (HOOKS.dns_query(domain, 1) == ("ok", [host]) and HOOKS.dns_query(domain, 28) == ("ok", [])
                and HOOKS.dns_query(domain, 5) == ("ok", []))
    except Exception:
        return False


def pilot_certificate_ok(domain, host):
    """Check trust, expiry and SNI at the actual VPS, including for AWG where UDP alone cannot prove TLS."""
    if not pilot_domain_ok(domain) or not kik.v4_pub(host) or not ipaddress.IPv4Address(host).is_global:
        return False
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=6) as connection:
            with context.wrap_socket(connection, server_hostname=domain) as channel:
                return bool(channel.getpeercert())
    except (OSError, ValueError):
        return False


def pilot_product_ok(products, pin):
    if not isinstance(products, list) or len(products) != 1 or not isinstance(pin, dict):
        return False
    p, domain = products[0], pin.get("domain")
    if "domain" in pin and not pilot_domain_ok(domain):
        return False
    return (isinstance(p, dict) and pin.get("product") in ("govless", "goamnezia") and p.get("id") == pin["product"]
            and p.get("mode") == ("pro" if domain else "lite") and p.get("domain") == domain)


def pilot_tls_ok(outbound, host, domain):
    """Only a single TCP VLESS endpoint using certificate verification for this exact domain."""
    if not pilot_domain_ok(domain) or not isinstance(outbound, dict) or outbound.get("protocol") != "vless":
        return False
    stream = outbound.get("streamSettings") or {}
    tls = stream.get("tlsSettings") or {}
    settings = outbound.get("settings") if isinstance(outbound.get("settings"), dict) else {}
    if "vnext" in settings:
        servers = settings.get("vnext") or []
        ep_ok = len(servers) == 1 and isinstance(servers[0], dict) \
            and servers[0].get("address") in (host, domain) and servers[0].get("port") == 443
    else:
        ep_ok = settings.get("address") in (host, domain) and settings.get("port") == 443
    return (ep_ok
            and stream.get("network") in ("tcp", "raw") and stream.get("security") == "tls"
            and tls.get("serverName") == domain and tls.get("allowInsecure", False) is False
            and tls.get("verifyPeerCertByName", domain) == domain and not tls.get("pinnedPeerCertSha256"))


def _pilot_before_publish(res, pin):
    if res.get("status") != "ok" or not pilot_product_ok(res.get("products"), pin):
        raise NodeError("E_RESULT_INVALID")
    product = res["products"][0]
    legs = product["exits"]
    if (len(legs) != 1 or legs[0]["host"] != pin["host"] or legs[0]["family"] != 4
            or legs[0]["port"] != 443 or legs[0]["kind"] != ("vless" if pin["product"] == "govless" else "awg")):
        raise NodeError("E_RESULT_INVALID")
    if "domain" not in pin:
        return
    if not pilot_dns_ok(pin["domain"], pin["host"]):
        raise NodeError("E_DNS_MISMATCH")
    if not pilot_certificate_ok(pin["domain"], pin["host"]):
        raise NodeError("E_TLS_UNVERIFIED")
    if pin["product"] == "govless":
        from .. import exits
        try:
            outbound = exits.load_parser().xray_outbound(legs[0]["key"], "pilot", exits.OUTBOUND_MSS)
            if pilot_tls_ok(outbound, pin["host"], pin["domain"]):
                return
        except Exception:
            pass
        raise NodeError("E_RESULT_INVALID")


def check_domain_dns(domain, addr4, addr6=None, query=None):
    """[q18] Validate DNS records for an exit node domain before onboarding.
    - Always requires a valid A record matching ``addr4``.
    - When ``addr6`` is empty/None (IPv4-only exit node): NEVER requires an AAAA record (missing AAAA passes cleanly;
      an unexpected foreign AAAA is reported as ``aaaa_foreign: True`` without failing).
    - When ``addr6`` is explicitly present (IPv6 enabled): validates that an AAAA record exists and matches ``addr6``.
    Returns {"ok", "skipped", "a", "aaaa", "v6_checked", "aaaa_foreign"} or raises NodeError(E_DNS_*)."""
    if not kik.domain_ok(domain):
        raise NodeError("E_KEY_FIELD_VALUE", {"path": "domain"})
    if not kik.v4_pub(addr4):
        raise NodeError("E_ADDR4", {})
    want6 = None
    if addr6:
        if not kik.v6_pub(addr6):
            raise NodeError("E_ADDR6", {})
        want6 = str(ipaddress.IPv6Address(addr6))
    q = query if query is not None else HOOKS.dns_query
    a_res = q(domain, 1)
    if a_res is None:
        return {"ok": True, "skipped": True, "a": [], "aaaa": [], "v6_checked": bool(want6), "aaaa_foreign": False}
    a_st, a_ips = a_res
    if a_st == "fail":
        return {"ok": True, "skipped": True, "a": [], "aaaa": [], "v6_checked": bool(want6), "aaaa_foreign": False}
    a_norm = []
    for ip in a_ips or []:
        try:
            a_norm.append(str(ipaddress.IPv4Address(ip)))
        except ValueError:
            pass
    if a_st == "nxdomain" or not a_norm:
        raise NodeError("E_DNS_NO_RECORD", {"domain": domain, "type": "A", "want": addr4})
    if str(ipaddress.IPv4Address(addr4)) not in a_norm:
        raise NodeError("E_DNS_MISMATCH", {"domain": domain, "type": "A", "want": addr4, "got": a_norm[0]})
    v6_res = q(domain, 28)
    v6_norm = []
    v6_st = "fail"
    if v6_res is not None:
        v6_st, v6_raw = v6_res
        for ip in v6_raw or []:
            try:
                v6_norm.append(str(ipaddress.IPv6Address(ip)))
            except ValueError:
                pass
    if not want6:
        # IPv4-only exit node: missing AAAA is valid; a foreign AAAA is flagged non-fatally.
        return {"ok": True, "skipped": False, "a": a_norm, "aaaa": v6_norm, "v6_checked": False,
                "aaaa_foreign": bool(v6_st == "ok" and v6_norm)}
    if v6_res is not None and v6_st != "fail":
        if v6_st == "nxdomain" or not v6_norm:
            raise NodeError("E_DNS_NO_RECORD", {"domain": domain, "type": "AAAA", "want": want6})
        if want6 not in v6_norm:
            raise NodeError("E_DNS_MISMATCH", {"domain": domain, "type": "AAAA", "want": want6, "got": v6_norm[0]})
    return {"ok": True, "skipped": False, "a": a_norm, "aaaa": v6_norm, "v6_checked": True, "aaaa_foreign": False}


def free_port(info, taken, lo=20000, hi=60000, proto="tcp"):
    import random
    busy = set(busy_ports(info)) | set(taken)
    rng = random.SystemRandom()
    for _ in range(500):
        p = rng.randint(lo, hi)
        if (proto, p) not in busy:
            return p
    raise NodeError("E_PORT_BUSY", {"proto": proto, "port": 0, "holder": "unknown", "product": "?"})


def _say_no_v6(ui, opts, fams):
    """Owner 14.11: IPv6 exits of the node are about to be made while this server itself has no IPv6 out — they never
    answer and the devices quietly go by IPv4. Said before «Поставить?» in the CLI and the SSH menu (the window of the
    panel says it at «Что ставим» itself, ``facts.kaskad_v6``); never a refusal — IPv6 switched on at the hoster later
    makes them work. The families were not said and a terminal is here (``opts["ask_family"]``, the CLI) — asked
    «1) IPv4 и IPv6 2) Только IPv4», as «Только IPv4» of the window. -> the families to make."""
    if 6 not in fams or opts.get("by") == "panel":
        return fams
    try:
        ok = HOOKS.kaskad_v6()
    except Exception:                               # noqa: BLE001 — a warning is never the reason of a refusal
        ok = None
    if ok is not False:
        return fams
    ui.say(tr("gw_nodes.ui.kaskad_no_v6"))
    if opts.get("ask_family") and 4 in fams and ui.choose(
            tr("gw_nodes.ui.kaskad_no_v6_q"), [tr("gw_nodes.ui.fam_46"), tr("gw_nodes.ui.fam_4")],
            default=1, flag="--family") == 2:
        return [4]
    return fams


def users_of(iid, product, families):
    """One exit per profile (goAmnezia) or one (goVLESS), per family: «k-<iid8>-<profile|vless>-v<4|6>» (К15)."""
    out = []
    if product["id"] == "goamnezia":
        for pr in product["profiles"]:
            for fam in families:
                out.append({"name": "k-%s-%s-v%d" % (iid[:8], pr["profile"], fam), "profile": pr["profile"],
                            "family": fam})
    else:
        for fam in families:
            out.append({"name": "k-%s-vless-v%d" % (iid[:8], fam), "family": fam})
    return out


def own_allow():
    """The gateway's own public addresses for ``shield.allow`` (7.2 п. 1: the protection of the node must not cut the
    gateway itself): «Адреса сервера» of this server, those К3.3 takes."""
    try:
        from .. import addresses
        from ... import state
        st = state.load() if state.exists() else {}
        doc = addresses.cached(st)
        if doc is None or (not addresses.known_list(doc) and not (doc or {}).get("v6")):
            runner = HOOKS.runner()
            if runner is not None:
                doc = addresses.collect(runner, st, net=False)
        ips = list(addresses.known_list(doc)) + [x for x in (doc or {}).get("v6") or [] if isinstance(x, str)]
    except Exception:
        return []
    out = []
    for ip in ips:
        if kik.allow_item(ip) and ip not in out:
            out.append(ip)
    return out[:16]


def payload(iid, tag, created, lang, node, pubkey, manifest_sha, shield, products):
    """Ш3: the payload of the key (К3) of what the person chose. ``products`` — the objects of К3.4 in their order."""
    return {"v": kik.VERSION, "iid": iid, "created": int(created), "lang": lang,
            "node": {"addr4": node["addr4"], "addr6": node.get("addr6")}, "kaskad": {"pubkey": pubkey},
            "bind": {"tag": tag, "expires": int(created) + TAG_TTL},
            "pkg": {"manifest_sha256": manifest_sha} if manifest_sha else None,
            "shield": {"scan": bool(shield["scan"]), "vk": bool(shield["vk"]), "allow": list(shield["allow"])},
            "products": products}


# ── the calls of the mediator ─────────────────────────────────────────────

def agent_call(sess, action, words=(), stdin=b"", tries=None):
    """``ssh kaskad@node <action> <words>`` -> the answer (dict). The words are ours (checked again here); a broken
    answer — NodeError(E_RESULT_INVALID)."""
    if action not in TIMEOUTS:
        raise ValueError(action)
    for w in words:
        if not re.match(r"\A[a-z0-9._-]{1,64}\Z", w):
            raise ValueError("word")
    rc, out = sess.call([action] + list(words), stdin=stdin, timeout=TIMEOUTS[action], tries=tries)
    line = (out or b"").strip().splitlines()[-1:] or [b""]
    try:
        doc = json.loads(line[0].decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise NodeError("E_RESULT_INVALID", {"action": action})
    if not isinstance(doc, dict) or not isinstance(doc.get("ok"), bool) or not isinstance(doc.get("code"), str):
        raise NodeError("E_RESULT_INVALID", {"action": action})
    return doc


def _agent_fail(doc):
    d = dict((k, v) for k, v in doc.items() if k not in ("ok", "code", "message", "result"))
    code = doc["code"] if re.match(r"\A[A-Z][A-Z0-9_]{1,40}\Z", doc["code"]) else "E_INTERNAL"
    if isinstance(doc.get("detail"), dict):
        d.update(doc["detail"])
        d.pop("detail", None)
    return NodeError(code, d, message=None)


def kaskad_session(node, iid=None):
    return sshc.Session(node["host"], node["port"], "kaskad", store.known_hosts(node["id"]), node["key_type"],
                        store.ctl_dir(node["id"]), key_file=store.key_file(node["id"]))


# ── the service: Ш6 … Ш11 ─────────────────────────────────────────────────

class Hooks(object):
    """What the service does in the gateway itself (tests replace it): the exits into the pool and their legs."""

    def runner(self):
        from ... import sysrun
        return sysrun.default_runner()

    def kaskad_v6(self):
        """Owner 14.11: this server goes out by IPv6 (``addresses.out6_now`` — its own kernel is asked: no packet, no
        cache); None — not asked."""
        from .. import addresses
        r = self.runner()
        return addresses.out6_now(r) if r is not None else None

    def dns_query(self, name, qtype):
        """[q18] Query DNS records (A=1, AAAA=28) via kaskad.site.dns; returns None when runner is None (offline tests)."""
        if self.runner() is None:
            return None
        from ...site import dns
        return dns.query(name, qtype)

    def exit_add(self, text, group):
        from .. import ops
        return ops.exit_add(self.runner(), text, group=group, by="cli")

    def coming(self, text):
        """The pool ids the keys of ``text`` will get — the parser's preview, before the pool changes (Н-104, круг 14:
        the record of the node names its exit before the line is in the pool, so «Все выходы» never shows it without
        its node); [] — not known (no parser, the key is refused: exit_add says why)."""
        from .. import exits, ops
        try:
            found = ops._found(self.runner(), text)
            before = set(i for i, _ in exits.line_ids())    # as ops.exit_add: a line there already is not coming
        except (KaskadError, OSError, ValueError):
            return []
        return [x["id"] for x in found or [] if isinstance(x, dict) and isinstance(x.get("id"), str) and x["id"]
                and x["id"] not in before]

    def replace(self, ids):
        """REV-GROUP-LAYOUTS N3: the exits ``ids`` went into the pool before the record of the node named them — placed
        again by the template of their group now that their node is known (``policy_ops.layout_replace``). Never
        stops the installation: a failure is a line in the journal (the exit stays where it is, it works)."""
        from .. import policy_ops
        try:
            return policy_ops.layout_replace(ids)
        except Exception as e:                          # noqa: BLE001 — the placing is no step of the installation
            log("replace_failed", why=type(e).__name__)
            return False

    def legs(self, ids):
        """{id: True | False | None} — does the leg of each exit answer (None — not known yet)."""
        from .. import exits
        r = self.runner()
        pool = [e for e in exits.pool(r) if e["id"] in ids]
        try:
            res = exits.probe(r, pool, active=True)
        except KaskadError:
            return dict((i, None) for i in ids)
        return dict((i, (res.get(i) or {}).get("alive")) for i in ids)


HOOKS = Hooks()
RUNNING = ("check", "transfer", "installing", "binding", "legs", "purging")   # a step is being done now: no «delete»


def _step(iid, step, **fields):
    t = store.update_task(iid, step=step, **fields)
    return t


def _node_state(nid, state, code=None, detail=None, **fields):
    store.update_node(nid, state=state, code=code, detail=dict(detail or {}), **fields)


class _Sent(object):
    """How much of the package is on the node (Ш6) — ``sent`` [bytes, of bytes] of the task file, for the ring of the
    panel's window (NODE-W1): numbers only, written at most once a second."""

    def __init__(self, iid, total):
        self.iid, self.total, self.have, self.at = iid, int(total), {}, 0.0

    def file(self, name, have):
        self.have[name] = have
        if _now() - self.at >= 1.0:
            self._write()

    def end(self):
        self.have = {"": self.total}
        self._write()

    def _write(self):
        self.at = _now()
        store.update_task(self.iid, sent=[min(sum(self.have.values()), self.total), self.total])


def _poll_delay(attempt):
    """Fast-start adaptive sleep (1.5 -> 2.5 -> 5.0 s) on real runs; POLL when tests replace _sleep."""
    if _sleep is not time.sleep:
        return POLL
    return POLL_FAST[attempt] if attempt < len(POLL_FAST) else POLL


def transfer(sess, task):
    """Ш6 (3.3): pkg-begin → pkg-put (1–4 MiB negotiated with mediator) from the ``have`` the node says → pkg-verify.
    A break — on from ``have``; a sum that does not match — the file again, at most PUT_TRIES times."""
    iid = task["iid"]
    pdir = store.pkg_dir(iid)
    with open(os.path.join(pdir, "manifest.json"), "rb") as f:
        manifest = f.read()
    ours = dict((c["file"], c["size"]) for c in json.loads(manifest.decode("utf-8"))["components"])
    sums_failed = {}
    fails = 0
    sent = _Sent(iid, sum(ours.values()))
    while True:
        try:
            doc = agent_call(sess, "pkg-begin", [iid], manifest)
            if not doc["ok"]:
                raise _agent_fail(doc)
            raw_chunk = doc.get("chunk")
            chunk_size = raw_chunk if (isinstance(raw_chunk, int) and not isinstance(raw_chunk, bool)
                                       and _PKG_CHUNK_MIN <= raw_chunk <= _PKG_CHUNK_MAX) else _PKG_CHUNK_MIN
            for f in doc.get("files") or []:
                # К13.1: the name of a word is ours (of our manifest), never the node's string
                name = next((n for n in ours if n == f.get("file")), None)
                size, have = (ours[name] if name else None), f.get("have")
                if name is None or f.get("size") != size or not (isinstance(have, int) and not isinstance(have, bool)
                                                                 and 0 <= have <= size):
                    raise NodeError("E_RESULT_INVALID", {"action": "pkg-begin"})
                path = os.path.join(pdir, name)
                sent.file(name, have)
                with open(path, "rb") as fh:
                    while have < size:
                        fh.seek(have)
                        chunk = fh.read(chunk_size)
                        r = agent_call(sess, "pkg-put", [iid, name, str(have)], chunk)
                        if r["code"] == "E_PKG_OFFSET" and isinstance(r.get("have"), int):
                            have = r["have"]
                            continue
                        if not r["ok"]:
                            raise _agent_fail(r)
                        if not isinstance(r.get("have"), int) or r["have"] <= have:
                            raise NodeError("E_RESULT_INVALID", {"action": "pkg-put"})
                        have = r["have"]
                        sent.file(name, have)
                        fails = 0
            v = agent_call(sess, "pkg-verify", [iid])
            if v["ok"]:
                sent.end()
                return
            if v["code"] in ("E_PKG_CHECKSUM", "E_PKG_SIZE") and isinstance(v.get("file"), str):
                n = sums_failed[v["file"]] = sums_failed.get(v["file"], 0) + 1
                if n >= PUT_TRIES:
                    raise NodeError("E_PKG_CHECKSUM", {"name": v["file"]})
                continue
            raise _agent_fail(v)
        except sshc.SshError as e:
            if e.code != "E_SSH_CONNECT":
                raise NodeError(e.code)
            fails += 1
            if fails >= CALL_FAILS_MAX:
                raise NodeError("E_SSH_CONNECT")
            _sleep(POLL)


def start(sess, task):
    """Ш7: install-start with the key on stdin; the mediator never starts a second run (``running``/``done``)."""
    doc = agent_call(sess, "install-start", [task["iid"]], (task["key"] + "\n").encode("ascii"))
    if not doc["ok"]:
        raise _agent_fail(doc)
    if doc.get("state") not in ("running", "done"):
        raise NodeError("E_RESULT_INVALID", {"action": "install-start"})


def wait(sess, task):
    """Ш9 (3.4): install-status with fast-start polling (1.5 → 2.5 → POLL s); a failed poll is no failure;
    WAIT_TOTAL in all. -> "done" | "dead"."""
    since = task.get("wait_since") or int(_now())
    if not task.get("wait_since"):
        store.update_task(task["iid"], wait_since=since)
    fails = 0
    last = None
    attempt = 0
    while _now() - since < WAIT_TOTAL:
        try:
            doc = agent_call(sess, "install-status", [task["iid"]], tries=())
            fails = 0
        except (sshc.SshError, NodeError) as e:
            if isinstance(e, sshc.SshError) and e.code != "E_SSH_CONNECT":
                raise NodeError(e.code)
            fails += 1
            if fails >= CALL_FAILS_MAX * 4:
                raise NodeError("E_SSH_CONNECT")
            _sleep(POLL)
            continue
        st = doc.get("state") if doc.get("ok") else None
        if st in ("done", "dead"):
            return st
        if st == "none":
            return "dead"
        prog = doc.get("progress")
        if isinstance(prog, dict) and isinstance(prog.get("step"), str):
            step = result.clean(prog["step"], 40)
            if step != last:
                last = step
                store.update_task(task["iid"], progress={"step": step, "index": prog.get("index")
                                                         if isinstance(prog.get("index"), int) else None,
                                                         "total": prog.get("total")
                                                         if isinstance(prog.get("total"), int) else None})
        _sleep(_poll_delay(attempt))
        attempt += 1
    return "dead"


def fetch_result(sess, task):
    doc = agent_call(sess, "install-result", [task["iid"]])
    if not doc["ok"]:
        raise _agent_fail(doc)
    res = doc.get("result")
    try:
        parsed = result.parse(res)
    except result.ResultError as e:
        raise NodeError(e.code)
    # A legacy product can only say "docker". Never replace a specific product
    # step, or take any journal text from the agent into the task.
    reason = doc.get("docker_failure")
    if (reason in _DOCKER_CAUSES and parsed["detail"].get("step") == "docker"
            and docker_code(parsed["code"], parsed["detail"]) and parsed["status"] == "failed"):
        return dict(parsed, detail=dict(parsed["detail"], step="docker:" + reason))
    if parsed["status"] == "failed" and parsed["code"] == "E_INSTALL_FAILED":
        cause = doc.get("install_failure")
        d = dict(parsed["detail"])
        step_of = d.get("step")
        prod_of = d.get("product")
        fp = next((p for p in parsed["products"]
                   if isinstance(p, dict) and p.get("status") == "failed"
                   and isinstance(p.get("detail"), dict)
                   and (not prod_of or p.get("id") == prod_of)), None)
        if fp:
            step_of = step_of or fp["detail"].get("step")
            prod_of = prod_of or fp.get("id")
        if cause not in _INSTALL_CAUSES:
            for src in (d, fp["detail"] if fp else {}):
                raw_reason = src.get("reason")
                if isinstance(raw_reason, str) and raw_reason.lower() in _REASON_CAUSES:
                    cause = _REASON_CAUSES[raw_reason.lower()]
                    break
        if (cause in _INSTALL_CAUSES and isinstance(step_of, str) and ":" not in step_of
                and not (prod_of == "goamnezia" and step_of == "docker") and result._TOKEN.match(step_of)):
            d["step"] = step_of + ":" + cause
            if prod_of in kik.PRODUCTS:
                d.setdefault("product", prod_of)
            return dict(parsed, detail=d)
    return parsed


def _verify_result(res, task):
    key, _err = kik.check(task["key"])
    mismatch = result.match(res, key) if key is not None else "match"
    if mismatch == "vless_tls":
        raise NodeError("E_TLS_UNVERIFIED")
    if mismatch:
        raise NodeError("E_RESULT_INVALID", {"why": "match"})


def bind(sess, task):
    """Ш10, 3.5: the result accepted only for the record «ждёт привязки» it started, with its tag, once."""
    res = fetch_result(sess, task)
    why = result.bind_check(res, task)
    if why not in ("used", None):
        raise NodeError(why)
    _verify_result(res, task)
    if why == "used":
        return res, False
    with store.locked():
        t = store.load_task(task["iid"])
        if t.get("tag_used"):
            return res, False
        t["tag_used"] = True
        store.save_task(t)
    log("bound", iid=task["iid"], node=task["nid"], tag=task["tag"][:8], code=res["code"])
    return res, True


def add_exits(res, task):
    """The exits of an «ok» result into the pool (``exit_add``: the key on its stdin, the group the person chose); the
    ones added before (a retry) are skipped. -> [{"name", "id"}]. Н-104 (круг 14): the record of the node names each
    exit from the moment its line is in the pool — its coming id first (``HOOKS.coming``), then the one the pool gave;
    a refusal leaves only those that went in. The coming id not told (or another one given): the exit was placed
    without its node — ``HOOKS.replace`` places it again by the template of its group (REV-GROUP-LAYOUTS N3)."""
    done = dict((e["name"], e.get("id")) for e in task.get("exits") or [])
    out = list(task.get("exits") or [])
    for p in res["products"]:
        for e in p["exits"]:
            if e["name"] in done:
                continue
            rec = {"name": e["name"], "id": None, "family": e["family"], "kind": e["kind"], "where": exit_where(e)}
            pend = HOOKS.coming(e["key"])[:1]
            if pend:
                store.update_node(task["nid"], exits=out + [dict(rec, id=pend[0])])
            try:
                r = HOOKS.exit_add(e["key"], task.get("group"))
                ids = [a["id"] for a in r.get("added") or [] if isinstance(a, dict)]
            except ConflictError:
                ids = []                                     # the very key is in the pool already: nothing new
            except KaskadError as err:
                store.update_task(task["iid"], exits=out)
                store.update_node(task["nid"], exits=out)
                raise NodeError("E_EXIT_ADD", {"name": e["name"]}, message=None) from err
            out.append(dict(rec, id=ids[0] if ids else None))
            store.update_task(task["iid"], exits=out)
            store.update_node(task["nid"], exits=out)
            if ids[:1] and ids[:1] != pend:
                HOOKS.replace(ids[:1])                  # N3: its node known only now — its template places it again
    return out


def legs_each(exits, rounds=6):
    """{pool id: True | False | None} of the legs of ``exits`` (``HOOKS.legs``): probed up to ``rounds`` looks
    with fast-start polling (1.5 → 2.5 → POLL s), breaking early only when every leg is True or (from the third look)
    every leg is known."""
    ids = [e["id"] for e in exits if isinstance(e, dict) and e.get("id")]
    if not ids:
        return {}
    st = {}
    for i in range(rounds):
        st = HOOKS.legs(ids) or {}
        if all(st.get(x) is True for x in ids) or (i >= 2 and all(st.get(x) is not None for x in ids)):
            break
        if i + 1 < rounds:
            _sleep(_poll_delay(i))
    return dict((x, st.get(x)) for x in ids)


def check_legs(exits, rounds=6):
    """True iff every exit with a pool id answers (single-exit callers: pilot node_install, manage.exit_add)."""
    st = legs_each(exits, rounds=rounds)
    return all(v is True for v in st.values())


def legs_verdict(exits, rounds=6):
    """Classify the legs of ``exits`` -> (state, code, detail, legs_ok):
    - no pool ids or all True -> ("ready", None, {}, True)
    - some True, some not True -> ("ready", "E_LEGS_SOME", {"down": down, "total": total}, "some")
    - zero True -> ("leg_down", "E_LEG_DOWN", {}, False)."""
    st = legs_each(exits, rounds=rounds)
    if not st:
        return "ready", None, {}, True
    down = [i for i, v in st.items() if v is not True]
    if not down:
        return "ready", None, {}, True
    if len(down) < len(st):
        return "ready", "E_LEGS_SOME", {"down": len(down), "total": len(st)}, "some"
    return "leg_down", "E_LEG_DOWN", {}, False


def cleanup(sess, task):
    """Ш11: install-rollback when the installation started (the installer undoes what it did), then unenroll when
    the node was not ours before. -> None (all undone) or the strings «left» of a rollback that could not finish: then
    no unenroll — the gateway keeps its way in, «Проверить снова» repeats the rollback (a full one: result ok or
    none — and only then unenroll)."""
    if task.get("started"):
        # Н-122: «Удалить всё с ноды» asks the mediator to take the images of the installation off too (a mediator of
        # 1.1.0 reads no stdin here and says nothing of them: they stay named). A failed installation keeps them —
        # the next try does not build them again
        doc = agent_call(sess, "install-rollback", [task["iid"]], agent.IMAGES_ASK if task.get("purge") else b"")
        if not doc["ok"] and doc["code"] != "E_NO_SUCH":
            raise _agent_fail(doc)
        r = doc.get("result")
        if r is not None and not (isinstance(r, dict) and r.get("status") == "ok"):
            d = r.get("detail") if isinstance(r, dict) and isinstance(r.get("detail"), dict) else {}
            left = d.get("left") if isinstance(d.get("left"), list) else []
            left = [result.clean(x, 80) for x in left if isinstance(x, str)][:32]
            _keep(task, r, left)                         # W_LEFT of this rollback (Н-41), without what is in «left»
            return left
        # a full rollback: its W_LEFT, an empty one too (Н-44); the images the mediator took off are not in it
        _keep(task, r, images=result.images(doc.get("images")))
        if isinstance(r, dict) and r.get("status") == "ok":
            store.update_task(task["iid"], rollback_ok=True)
    if not task.get("enrolled_before"):
        try:
            doc = agent_call(sess, "unenroll", [], b'{"confirm":"unenroll"}')
        except sshc.SshError as e:
            if e.code == "E_SSH_AUTH" and task.get("unenroll_sent"):
                return None                                  # 3.2 К13.2: after unenroll the sign-in is closed
            raise
        store.update_task(task["iid"], unenroll_sent=True)
        if not doc["ok"]:
            raise _agent_fail(doc)
    return None


def run(iid, stop=None):
    """The service ``kaskad-exit-node@<iid>`` (and the tests): the task from its step to the end (or to the step
    ``stop``). -> the task (None — it was deleted meanwhile)."""
    task = store.load_task(iid)
    if task is None:
        raise KaskadError(tr("gw_nodes.err.no_task", iid=iid), code=USAGE)
    nodes = store.load()
    node = next((n for n in nodes["nodes"] if n["id"] == task["nid"]), None)
    if node is None:
        store.update_task(iid, step="failed", code="E_INTERNAL")
        return store.load_task(iid)
    sess = kaskad_session(node)
    try:
        return _drive(sess, iid, stop)
    finally:
        sess.close()


def pilot_protection(sess, task):
    """Require both the install receipt and an independent live check over pinned SSH."""
    try:
        doc = agent_call(sess, "protection", tries=())
    except (NodeError, sshc.SshError):
        return False, False
    installed = task.get("installer_reported") is True and doc.get("ok") is True and doc.get("goinstall_ok") is True
    protected = installed and task.get("shield_applied") is True and doc.get("shield_ok") is True
    return installed, protected


def _drive(sess, iid, stop=None):
    while True:
        task = store.load_task(iid)
        if task is None:                                 # the node was deleted while the service slept
            return None
        step = task["step"]
        if stop is not None and step == stop:
            return task
        nid = task["nid"]
        try:
            if step == "transfer":
                _node_state(nid, "transfer")
                transfer(sess, task)
                store.drop_pkg(iid)                         # the node has it, checked: the gateway's copy goes
                _step(iid, "start")
            elif step == "start":
                if task.get("domain_tls") and (task.get("ufw_active") or task.get("ufw_enable")) \
                        and task.get("auto_compat", True) is not False:
                    from . import manage
                    try:
                        manage.heal_node_compat(nid, sess=sess, ufw_enable=False, domain_tls=True,
                                                need_v6=bool(task.get("need_v6", True)), strict_clear=False)
                    except (NodeError, sshc.SshError, KaskadError) as err:
                        log("compat_pre_ufw_failed", iid=iid, node=nid,
                            code=getattr(err, "ncode", None) or getattr(err, "code", "E_INTERNAL"))
                store.update_task(iid, started=True)
                task["started"] = True
                start(sess, task)
                log("started", iid=iid, node=nid)
                _step(iid, "wait", started=True)
                _node_state(nid, "installing")
            elif step == "wait":
                st = wait(sess, task)
                if st == "done":
                    _step(iid, "bind")
                else:
                    log("dead", iid=iid, node=nid)
                    _step(iid, "cleanup", code="E_INSTALL_DEAD", detail={})
            elif step == "bind":
                res, _new = bind(sess, task)
                _keep(task, res)                             # W_LEFT of the installation (Н-41)
                if res["status"] != "ok":
                    d = dict((k, v) for k, v in res["detail"].items())
                    step_of = next((p["detail"].get("step") for p in res["products"]
                                    if isinstance(p.get("detail"), dict) and p["detail"].get("step")), None)
                    if res["code"] == "E_INSTALL_FAILED" and step_of and "step" not in d:
                        d["step"] = step_of
                    diagnostic = docker_code(res["code"], d) or install_code(res["code"], d)
                    msg = "" if diagnostic else result.clean(res["message"], 200)
                    log("refused" if res["status"] == "refused" else "failed", iid=iid, node=nid,
                        code=res["code"], diagnostic=diagnostic)
                    # An involuntary unit restart (e.g. needrestart) can make the second run refuse with
                    # E_ROLLBACK_PENDING pointing at our own iid — that run already touched the node, so roll it back.
                    self_pending = (res["code"] == "E_ROLLBACK_PENDING" and d.get("iid") == iid
                                    and not res["rolled_back"])
                    if res["code"] == "E_ROLLBACK_PENDING" and d.get("iid") == iid and res["rolled_back"]:
                        d["rolled_back"] = True
                    _step(iid, "cleanup", code=res["code"], detail=d, message=msg,
                          started=self_pending or (res["status"] == "failed" and not res["rolled_back"]))
                    continue
                if task.get("pilot") and not pilot_product_ok(res["products"], task["pilot"]):
                    raise NodeError("E_RESULT_INVALID")
                facts = res["node"] or {}
                prods = [{"id": p["id"], "version": p["version"], "mode": p["mode"], "domain": p["domain"],
                          "replayed": p["replayed"], "ports": p["ports"]} for p in res["products"]]
                access = sum(len(p["access"]) for p in res["products"])
                # К0 п. 10: a repeat (``replayed``) gives no entry of a panel the product keeps only as a hash
                lost = not access and any(p["replayed"] and p["mode"] in kik.DOMAIN_MODES[p["id"]]
                                          for p in res["products"])
                xui = result.xui_access(res)
                node_upd = {"products": prods, "bound": True, "facts": facts}
                if xui:
                    store.set_xui_access(nid, xui)
                    node_upd["has_xui_access"] = True
                    node_upd["xui_panel_port"] = xui.get("panel_port")
                _node_state(nid, "binding", **node_upd)
                evidence = {}
                if task.get("pilot"):
                    shield = res.get("shield") or {}
                    evidence["shield_applied"] = shield.get("scan") is True and shield.get("vk") is True
                    evidence["installer_reported"] = bool(res["installer"]["version"])
                _step(iid, "exits", access_n=access, access_lost=lost, **evidence)
            elif step == "exits":
                res = fetch_result(sess, task)
                if result.bind_check(res, task) not in ("used", None):
                    raise NodeError("E_TAG_MISMATCH")
                if res["status"] != "ok":
                    raise NodeError("E_RESULT_INVALID")
                _verify_result(res, task)
                if task.get("pilot"):
                    _pilot_before_publish(res, task["pilot"])
                    # Do not even publish a route into the pool until protection is live.
                    installed, protected = pilot_protection(sess, task)
                    if not protected:
                        store.update_task(iid, installer_verified=installed)
                        raise NodeError("E_SHIELD_FAILED")
                ex = add_exits(res, task)
                _node_state(nid, "legs", exits=ex, group=task.get("group"))
                if task.get("docker_user_lock") is True:
                    from . import manage
                    try:
                        manage.set_docker_user_lock(nid, True, sess=sess, allow_running=True)
                    except (NodeError, sshc.SshError, KaskadError) as err:
                        log("docker_user_optin_failed", iid=iid, node=nid,
                            code=getattr(err, "ncode", None) or getattr(err, "code", "E_INTERNAL"))
                want_heal = (
                    (task.get("auto_compat", True) is not False and (
                        task.get("had_conflicts") or task.get("ufw_active") or task.get("auto_compat_explicit")
                    ))
                    or task.get("ufw_enable") is True
                )
                if want_heal:
                    from . import manage
                    try:
                        manage.heal_node_compat(
                            nid, sess=sess, ufw_enable=task.get("ufw_enable") is True,
                            domain_tls=task.get("domain_tls") is True,
                            need_v6=bool(task.get("need_v6", True)), strict_clear=False,
                        )
                    except (NodeError, sshc.SshError, KaskadError) as err:
                        log("compat_heal_failed", iid=iid, node=nid,
                            code=getattr(err, "ncode", None) or getattr(err, "code", "E_INTERNAL"))
                nstate, ncode, ndetail, lok = legs_verdict(ex)
                if nstate == "leg_down":
                    log("leg_down", iid=iid, node=nid)
                elif lok == "some":
                    log("legs_some", iid=iid, node=nid, down=ndetail.get("down"), total=ndetail.get("total"))
                _node_state(nid, nstate, code=ncode, detail=ndetail, exits=ex)
                extra = {"access_until": int(_now()) + ACCESS_WAIT} if task.get("access_n") else {}
                _step(iid, "access" if task.get("access_n") else "ack", legs_ok=lok,
                      legs_detail=ndetail if lok == "some" else {}, **extra)
            elif step == "access":
                if _now() < (task.get("access_until") or 0):
                    _sleep(min(30, max(1, int(task["access_until"] - _now()))))
                    continue
                with store.locked():
                    t = store.load_task(iid)
                    if t is None or t["step"] != "access":
                        continue
                    t["step"], t["access_lost"] = "ack", True
                    store.save_task(t)
            elif step == "access-show":
                if _now() < (task.get("access_until") or 0) + 300:
                    _sleep(5)
                    continue
                with store.locked():
                    t = store.load_task(iid)
                    if t is None or t["step"] != "access-show":
                        continue
                    t["step"], t["access_lost"] = "ack", True
                    store.save_task(t)
            elif step == "ack":
                doc = agent_call(sess, "install-ack", [iid])
                if not doc["ok"]:
                    raise _agent_fail(doc)
                t = _step(iid, "done") or store.load_task(iid) or task
                log("done", iid=iid, node=nid, code="OK")
                lok = t.get("legs_ok")
                if lok is True or lok is None:
                    _node_state(nid, "ready", code=None)
                elif lok == "some":
                    ld = t.get("legs_detail")
                    if isinstance(ld, dict) and ld:
                        _node_state(nid, "ready", code="E_LEGS_SOME", detail=ld)
                    else:
                        store.update_node(nid, state="ready")
                else:
                    cur_n = store.get(store.load(), nid)
                    if cur_n is None or cur_n.get("state") != "leg_down":
                        _node_state(nid, "leg_down", code="E_LEG_DOWN", detail={})
                return store.load_task(iid)
            elif step == "cleanup":
                left = cleanup(sess, task)
                if left is not None:                         # the rollback did not finish: a person is needed
                    log("stuck", iid=iid, node=nid, code="E_ROLLBACK_FAILED")
                    _node_state(nid, "stuck", code="E_ROLLBACK_FAILED", detail=task.get("detail") or {}, left=left)
                    _step(iid, "cleanup", cleanup_code="E_ROLLBACK_FAILED")
                    return store.load_task(iid)
                if task.get("purge"):                        # «Удалить всё с ноды» (U2): rolled back, unenrolled
                    log("purged", iid=iid, node=nid)
                    _note_purged(nid)                        # Н-78: what went and what stayed — said after the record
                    store.drop_task(iid)
                    store.drop_node(nid)
                    return None
                code = task.get("code") or "E_INTERNAL"
                detail = dict(task.get("detail") or {})
                if code == "E_ROLLBACK_PENDING" and detail.get("iid") == iid \
                        and (store.load_task(iid) or {}).get("rollback_ok") is True:
                    detail["rolled_back"] = True
                _node_state(nid, "failed", code=code, detail=detail, message=task.get("message"),
                            enrolled=bool(task.get("enrolled_before")), left=left)
                _step(iid, "failed")
                log("cleaned", iid=iid, node=nid, code=code)
                if not task.get("enrolled_before"):
                    _forget_keys(nid)
                return store.load_task(iid)
            else:                                            # done, failed, stuck: nothing to do
                return task
        except (NodeError, sshc.SshError) as e:
            code = getattr(e, "ncode", None) or getattr(e, "code", "E_INTERNAL")
            detail = getattr(e, "detail", {}) if isinstance(getattr(e, "detail", None), dict) else {}
            if step in ("exits",) and code == "E_EXIT_ADD":
                _node_state(nid, "exit_add_failed", code=code, detail=detail)
                _step(iid, "exits", code=code, halt=code)
                return store.load_task(iid)
            if step == "cleanup":
                log("stuck", iid=iid, node=nid, code=code)
                _node_state(nid, "stuck", code=task.get("code") or code, detail=task.get("detail") or detail)
                _step(iid, "cleanup", cleanup_code=code)
                return store.load_task(iid)
            if step in ("exits", "ack", "access") or (step == "bind" and code in ("E_SSH_CONNECT",)):
                _node_state(nid, "check_again", code=code, detail=detail)
                store.update_task(iid, halt=code)        # the service stops here: «Проверить снова» goes on
                return store.load_task(iid)
            log("failed", iid=iid, node=nid, code=code)
            extra = {"started": True} if step == "start" else {}
            _step(iid, "cleanup", code=code, detail=detail, **extra)


def _keep(task, r, left=(), images=None):
    """Н-41, Н-44: what the installer left on the node by design (``W_LEFT`` of its LAST result — it speaks for every
    try of the iid) — the record of the node (``kept``, cleaned, ≤ 32); an empty one clears it. Nothing of ``left``
    (a rollback that did not finish) is said twice. ``show`` and ``--json`` say it. ``images`` — Н-122, result.kept."""
    n = next((x for x in store.load()["nodes"] if x["id"] == task["nid"]), None)
    if n is None:
        return
    new = [x for x in result.kept(r, images) if x not in (left or ())][:result.KEPT_MAX]
    if new != (n.get("kept") or []):
        store.update_node(n["id"], kept=new)


def _note_purged(nid):
    """Н-78: «Удалить всё с ноды» ended — its products, its address and W_LEFT of the rollback (``kept``: what
    goInstaller left by design, maybe used by other programs — Kaskad removes nothing more) into store.note_purged."""
    n = store.get(store.load(), nid)
    if n is None:
        return
    store.note_purged({"id": nid, "host": n["host"],
                       "products": [p["id"] for p in n.get("products") or [] if p.get("id") in kik.PRODUCTS],
                       "kept": [result.clean(x, 80) for x in n.get("kept") or [] if isinstance(x, str)][:result.KEPT_MAX]})


KEPT_KINDS = {"pkg": "pkg", "package": "pkg", "img": "img", "image": "img", "dir": "dir", "file": "file",
              "image-used": "img_used", "image-failed": "img_failed"}       # Н-122: an image that stayed, and why
KEPT_ORDER = ("pkg", "img", "img_used", "img_failed", "dir", "file")
KEPT_EACH = 6
KEPT_TRIED = ("image-used", "image-failed")      # REV-RC-33721 N2: the images Kaskad tried — a sentence of their own


def kept_short(kept, each=KEPT_EACH, cut=None):
    """Н-78: W_LEFT («pkg:docker.io», «image:…», «dir:/…») for a person, briefly: by kind, the first ``each`` of a kind
    and how many more; a string of an unknown kind — as it is. Н-122: «пакеты a, b и ещё 26 пакетов, а также образы
    Docker x; папки /y». A list cut at KEPT_MAX lost packages only (result.kept), so their count is «не меньше»; no
    more packages to say it of — the end says the list may be incomplete. ``cut`` — whether the whole list was cut
    (a part of it given: ``purge_lines``); none — by the length of ``kept``."""
    groups, other = {}, []
    for x in kept:
        k, _, v = x.partition(":")
        if v and k in KEPT_KINDS:
            groups.setdefault(KEPT_KINDS[k], []).append(v)
        else:
            other.append(x)
    cut = len(kept) >= result.KEPT_MAX if cut is None else cut
    said = []                                        # the cut is said once, by the packages

    def few(names, kind=None):
        s, more = ", ".join(names[:each]), len(names) - each
        if more <= 0:
            return s
        if kind != "pkg":
            return s + " " + tr("gw_nodes.kept.more", n=more)
        said.append(cut)
        return s + " " + trn("gw_nodes.kept.more_pkg_cut" if cut else "gw_nodes.kept.more_pkg", more)
    parts = [tr("gw_nodes.kept." + k, list=few(groups[k], k)) for k in KEPT_ORDER if groups.get(k)]
    if other:
        parts.append(few(other))
    out = parts[0] if parts else ""
    if len(parts) > 1:
        out = tr("gw_nodes.kept.also", first=parts[0], rest="; ".join(parts[1:]))
    return out + (" " + tr("gw_nodes.kept.etc") if cut and not any(said) else "")


def purge_lines(note, here=False):
    """Н-78: the honest end of «Удалить всё с ноды» (a note of store.note_purged): what went — the products with their
    users, the user kaskad and the mediator — and what stayed on the node by design (W_LEFT), briefly. ``here`` — the
    panel's window, whose title names the node (Н-123, круг 15: by its name, the address under it and none in the stream
    mode — so the first line has no address). REV-RC-33721 N2: the images Kaskad tried to remove and could not
    («image-used:», «image-failed:») are not of «Kaskad это не трогает» — a line of their own."""
    prods = ", ".join(_title(p) for p in note.get("products") or []) or "—"
    kept = [x for x in note.get("kept") or [] if isinstance(x, str)]
    tried = {}
    for x in kept:
        k, _, v = x.partition(":")
        if v and k in KEPT_TRIED:
            tried.setdefault(k, []).append(v)
    rest = [x for x in kept if not (x.partition(":")[2] and x.partition(":")[0] in KEPT_TRIED)]
    out = [tr("gw_nodes.purge.gone_here", products=prods) if here else
           tr("gw_nodes.purge.gone", host=note.get("host") or "?", products=prods)]
    if rest or not tried:
        out.append(tr("gw_nodes.purge.kept", what=kept_short(rest, cut=len(kept) >= result.KEPT_MAX)) if rest else
                   tr("gw_nodes.purge.kept_none"))
    if tried:
        def few(names):
            more = len(names) - KEPT_EACH
            return ", ".join(names[:KEPT_EACH]) + (" " + tr("gw_nodes.kept.more", n=more) if more > 0 else "")
        what = [tr("gw_nodes.purge.img_used", list=few(tried["image-used"]))] if tried.get("image-used") else []
        what += [few(tried["image-failed"])] if tried.get("image-failed") else []
        out.append(tr("gw_nodes.purge.images", what="; ".join(what)))
    return out


def purged_pub(note):
    """A note of a purge for the panel: the words of its end, no more."""
    return {"id": note["id"], "host": note.get("host"), "at": note.get("at"), "lines": purge_lines(note, here=True),
            "kept": len(note.get("kept") or [])}


def _forget_keys(nid):
    """After unenroll the gateway's key of the node is of no use: it goes (the record of the node stays)."""
    for name in ("key", "key.pub"):
        try:
            os.unlink(os.path.join(store.node_dir(nid), name))
        except OSError:
            pass


# ── the unit of the service ───────────────────────────────────────────────

def unit_text():
    return ("[Unit]\n"
            "Description=Kaskad: installation of an exit node %i\n"
            "After=network-online.target\n"
            "Wants=network-online.target\n\n"
            "[Service]\n"
            "Type=simple\n"
            "ExecStart=" + paths.kaskadctl() + " gw exit-node run %i\n"
            "Restart=no\n\n"
            "[Install]\n"
            "WantedBy=multi-user.target\n")


def service_start(runner, iid):
    """The task as a service that a reboot restarts (enabled until it ends)."""
    if not store.IID.match(iid):
        raise ValueError("iid")
    path = os.path.join(paths.systemd_dir(), SYSTEMD_UNIT)
    if util.read_text(path) != unit_text():
        os.makedirs(os.path.dirname(path), 0o755, exist_ok=True)
        util.atomic_write(path, unit_text(), 0o644)
        runner.run(["systemctl", "daemon-reload"], timeout=60)
    res = runner.run(["systemctl", "enable", "--now", UNIT % iid], timeout=60)
    if not res.ok:
        raise NodeError("E_SERVICE", {})


def service_end(runner, iid):
    runner.run(["systemctl", "disable", UNIT % iid], timeout=60)


# ── the command ``add``: Ш1 … Ш5 ──────────────────────────────────────────

def gh_key():
    key, _src = ghkey.current()
    return key


_ORIG_GH_KEY = gh_key


def _gh_candidates():
    if gh_key is not _ORIG_GH_KEY:
        k = gh_key()
        return [k] if k else [""]
    cands = [k for k, _src in ghkey.ordered_candidates()]
    # B+ monorepo: potap1978/go-all is public, so anonymous access is always the final fallback
    # even if an obsolete/revoked PAT is stored in the settings.
    return cands + [""] if cands else [""]


def default_ref():
    """The branch of goInstaller and the products when ``add`` has no ``--ref`` — the web button sends no ref too.
    The fork publishes the whole series in one public monorepo ``potap1978/go-all``: the gopack contracts of
    goInstaller, goAmnezia and goVLESS live in its ``main`` (the root, goamnezia/, govless/); there is no ``test``
    branch and no ``*/test`` subdirectory. So the products always come from ``main`` here, independently of the
    update branch of Kaskad (``KASKAD_BRANCH=dev`` only selects ``gokaskad/dev/install.sh`` for the self-update).
    Upstream's original rule «dev → test» belonged to three private product repositories, where the new series was
    published in ``test``; in the monorepo it would ask for a branch that does not exist (E_PKG_FETCH).
    An explicit ``--ref`` still wins."""
    return "main"


def _package_refs(opts):
    """Map each product to its ref — ``main`` for everything in the monorepo,
    unless ``--ref`` overrides it. Always includes ``goinstaller`` so that
    ``refs["goinstaller"]`` in ``add()`` never raises ``KeyError``."""
    ref = opts.get("ref") or default_ref()
    result = {pid: ref for pid in opts.get("products", [])}
    result["goinstaller"] = ref
    return result


def wanted_products(opts, info, iid, families, refs=None):
    """The objects of К3.4 of the person's choice (``opts`` — the parsed options of ``add``)."""
    refs = refs or _package_refs(opts)
    out = []
    taken = set()
    for pid in opts["products"]:
        common = {"id": pid, "ref": refs[pid], "version": "0.0",
                  "terms": {"accepted": False, "at": 0}}
        if pid == "goamnezia":
            mode = opts.get("ga_mode") or "lite"
            profiles = opts.get("ga_profiles") or []
            if not profiles:
                port = 443 if ("udp", 443) not in busy_ports(info) else free_port(info, taken, proto="udp")
                profiles = [default_ga_profile(port)]
            for pr in profiles:
                taken.add(("udp", pr["port"]))
            p = dict(common, mode=mode, profiles=profiles, dns=opts.get("ga_dns") or list(DEFAULT_DNS))
        else:
            mode = opts.get("gv_mode") or ("pro" if opts.get("domain") else "lite")
            pp = opts.get("gv_panel_port") or free_port(info, taken)
            taken.add(("tcp", pp))
            sp = opts.get("gv_sub_port") or free_port(info, taken)
            taken.add(("tcp", sp))
            p = dict(common, mode=mode, transport=opts.get("gv_transport") or "tcp", fp=opts.get("gv_fp") or "safari",
                     panel_port=pp, sub_port=sp, sni=(opts.get("gv_sni") or "auto") if mode == "lite" else None)
        with_domain = p["mode"] in kik.DOMAIN_MODES[pid]
        p["domain"] = opts.get("domain") if with_domain else None
        p["site"] = {"template": opts.get("site") or "random"} if with_domain else None
        p["users"] = users_of(iid, p, families)
        out.append(p)
    return out


def _order(p):
    """A product object of К3.4 with exactly its fields (no extra one ever goes to a key)."""
    keys = ["id", "ref", "version", "mode", "domain", "site", "terms", "users"]
    keys += ["profiles", "dns"] if p["id"] == "goamnezia" else ["sni", "transport", "fp", "panel_port", "sub_port"]
    return dict((k, p[k]) for k in keys)


def add(opts, ui, runner=None, net=None, follow=True):
    """The whole ``add``. ``opts`` — {"host", "port", "auth": "password"|"key", "fingerprint" (or None — ask),
    "products", modes and ports, "domain", "site", "families", "addr4", "addr6", "shield", "allow", "ref", "group",
    "lang", "accept_terms", "yes", "ask_family"}. -> {"node": id, "iid", "state", "code", "text"} (never a secret)."""
    host, port = opts["host"], int(opts.get("port") or 22)
    if not host_ok(host) or not 0 < port < 65536:
        raise KaskadError(tr("gw_nodes.err.bad_host"), code=USAGE)
    check_choice(opts)                               # Н-39: what the person typed — before any ssh and the password
    refs = _package_refs(opts)
    if opts.get("auth") != "key" and not sshc.askpass_ok():
        raise NodeError("E_ASKPASS")                 # the password could not reach ssh: said before it is asked
    new_only = opts.get("new_only") is True
    _same_host(host, opts["products"], new_only=new_only)
    nid, iid = new_nid(), new_iid()
    tag = _hex(16)
    lang = opts.get("lang") or "ru"
    created = int(_now())
    # Ш1: the host key without signing in; the person compares it before any password leaves
    key = sshc.scan(host, port)
    ui.say(tr("gw_nodes.ui.fp", fp=key["fp"], type=key["type"]))
    ui.seen("hostkey", {"fp": key["fp"], "type": key["type"]})
    if opts.get("fingerprint"):
        if opts["fingerprint"] != key["fp"]:
            raise NodeError("E_SSH_HOSTKEY", {"why": "fingerprint"}, message=tr("gw_nodes.err.fp_mismatch"))
    # by the way of signing in (stand 3.3.7.22 §5): with the key no password goes anywhere — the line for root comes next
    elif ui.choose(tr("gw_nodes.ui.fp_q_key") if opts.get("auth") == "key" else tr("gw_nodes.ui.fp_q"),
                   [tr("gw_nodes.ui.fp_yes"), tr("gw_nodes.ui.fp_no")], default=2, flag="--fingerprint") != 1:
        raise KaskadError(tr("gw_nodes.ui.cancelled"), code=USAGE)
    if not new_only:
        pub = _ssh_key(nid)
        sshc.pin(store.known_hosts(nid), host, port, key)
    node = {"id": nid, "host": host, "port": port, "fp": key["fp"], "key_type": key["type"], "created": created,
            "updated": created, "state": "check", "code": None, "detail": {}, "iid": iid, "enrolled": False,
            "bound": False, "products": [], "exits": [], "group": opts.get("group"), "facts": {}}
    store.add_node(node, new_only=new_only)
    log("add", node=nid, iid=iid, host=host)
    root = None
    password = None
    try:
        if new_only:  # reserve a fresh record under the store lock before creating any keys
            pub = _ssh_key(nid)
            sshc.pin(store.known_hosts(nid), host, port, key)
        if opts.get("auth") == "key":
            exp = time.strftime("%Y%m%d%H%M%S", time.gmtime(created + 3600))
            ui.say(tr("gw_nodes.ui.root_line"))
            ui.show_secret(['restrict,expiry-time="%sZ" %s kaskad-setup:%s' % (exp, pub, iid)])
            if ui.choose(tr("gw_nodes.ui.root_line_q"), [tr("gw_nodes.ui.root_line_yes"), tr("gw_nodes.ui.cancel")]) != 1:
                raise KaskadError(tr("gw_nodes.ui.cancelled"), code=USAGE)
            root = sshc.Session(host, port, "root", store.known_hosts(nid), key["type"], store.ctl_dir(nid),
                                key_file=store.key_file(nid))
        else:
            password = opts.get("password") or ui.password(tr("gw_nodes.ui.password", host=host))
            root = sshc.Session(host, port, "root", store.known_hosts(nid), key["type"], store.ctl_dir(nid),
                                password=password)
            password = None
            opts.pop("password", None)
        info = _probe(root)
        check_facts(info, _now(), host=host)
        store.update_node(nid, facts=dict(info["node"]), state="check")
        _holder(opts, info, ui, nid, iid, host)      # NODE-RETAKE: the node of another Kaskad — taken only by consent
        if info.get("pending_rollback"):
            raise NodeError("E_ROLLBACK_PENDING", {"iid": info["pending_rollback"]})
        if ui.what(opts, info):                      # the window of the panel: the choice after the probe (NODE-W1)
            check_choice(opts)
        partial = [p for p in opts["products"] if p in (info.get("partial_products") or ())]
        if partial and not opts.get("take"):
            raise NodeError("E_PARTIAL_INSTALL", {"product": partial[0]})
        present = [p for p in opts["products"] if info["products"].get(p)]
        if present and not opts.get("take"):         # U2, Н-65: a product there — its exits may be taken instead
            why = take_why(info, present)
            if why is not None:                      # Н-75: they cannot be — the reason, not a question
                if why[0] in ("E_ROLLBACK_PENDING", "E_PARTIAL_INSTALL"):
                    raise NodeError(*why)
                ui.say(text(*why))
            if why is not None or ui.choose(
                    tr("gw_nodes.ui.take_q", product=_title(present[0]), version=info["products"][present[0]]),
                    [tr("gw_nodes.ui.take_yes"), tr("gw_nodes.ui.take_no")], default=2, flag="--take") != 1:
                # review 3.3.7.23 (d): the exits cannot be taken — the words do not advise taking them
                d = {"product": present[0], "version": info["products"][present[0]], "mode": "?"}
                if why is not None:
                    d["take"] = "no"
                raise NodeError("E_PRODUCT_PRESENT", d)
            opts["take"] = True
        if opts.get("take"):
            _take(root, nid, iid, pub, created, opts, info, ui, host)
            root.close()
            root = None
            return {"node": nid, "iid": iid, "taken": True}
        addr4, addr6 = _addrs(opts, info, host)
        fams = _say_no_v6(ui, opts, [f for f in opts.get("families") or [4, 6] if f == 4 or addr6])
        # [q18] Keep node.addr6 for dual-stack VPS (future IPv6 exits), but omit addr6 from the install key & DNS AAAA
        # check whenever IPv6 is absent or not selected in families (IPv4-only onboarding never requires AAAA).
        key_addr6 = addr6 if (6 in fams and addr6) else None
        prods = wanted_products(opts, info, iid, fams, refs)
        store.update_node(nid, addr4=addr4, addr6=addr6)
        shield = {"scan": opts.get("shield", {}).get("scan", True), "vk": opts.get("shield", {}).get("vk", True),
                  "allow": []}
        if new_only:  # Only the supervised exit installer uses this path.
            shield.update(scan=True, vk=True)
        if shield["scan"] or shield["vk"]:
            allow = list(opts.get("allow") or []) + own_allow()
            shield["allow"] = [a for i, a in enumerate(allow) if kik.allow_item(a) and a not in allow[:i]][:16]
        draft = payload(iid, tag, created, lang, {"addr4": addr4, "addr6": key_addr6}, pub, "0" * 64, shield,
                        [_order(dict(p, version="1.0", terms={"accepted": True, "at": created})) for p in prods])
        bad = kik.validate(draft)                        # the choice itself (К3.5) — said before anything is built
        if bad:
            raise NodeError(bad[0], bad[1])
        if any(p["domain"] for p in prods) and info["ufw"]["active"]:
            ui.say(tr("gw_nodes.ui.ufw_domain"))                        # К0 п. 10
        if info["ufw"]["limit22"]:
            ui.say(tr("gw_nodes.ui.ufw_limit22"))
        warns = conflict_warnings(info.get("conflicts"), has_v6=bool(6 in fams and addr6))
        for line in conflict_texts(warns):
            ui.say(line)
        if warns:
            store.update_node(nid, warnings=warns)
            log("conflicts", node=nid, iid=iid, kinds=",".join(warns))
        check_ports(prods, info)
        for dom in sorted(set(p["domain"] for p in prods if p.get("domain"))):
            if new_only:
                if not pilot_dns_ok(dom, addr4):
                    raise NodeError("E_DNS_MISMATCH")
                continue
            dns_res = check_domain_dns(dom, addr4, addr6=key_addr6)
            if dns_res.get("aaaa_foreign"):
                ui.say(tr("gw_nodes.ui.dns_aaaa_foreign", domain=dom))
        # Ш2: the package — the GitHub key checked for every repository first (with 401/403 candidate fallback)
        base_ref = refs["goinstaller"]
        ga_ref = refs.get("goamnezia", base_ref)
        ui.say(tr("gw_nodes.ui.pkg_mixed", ref=base_ref, ga=ga_ref) if ga_ref != base_ref
               else tr("gw_nodes.ui.pkg", ref=base_ref))
        log("pkg", node=nid, iid=iid, ref=base_ref, goamnezia_ref=ga_ref if ga_ref != base_ref else None)
        cands = _gh_candidates()
        if not cands:
            raise NodeError("E_GH_KEY", {})
        pl, last_err = None, None
        tried_404 = []
        for idx, tok in enumerate(cands):
            try:
                pl = pkg.plan(opts["products"], refs, tok, net)
                for bad_tok in tried_404:
                    try:
                        ghkey.remember(bad_tok, {"ok": False, "reason": "bad",
                                                 "error": tr("ghkey.no_repo", repo=ghkey.REPO)})
                    except OSError:
                        pass
                if tok and (idx > 0 or (gh_key is _ORIG_GH_KEY and ghkey.valid(tok) and ghkey._bad_fps())):
                    try:
                        ghkey.remember(tok, {"ok": True, "ref": base_ref})
                    except OSError:
                        pass
                break
            except pkg.PkgError as e:
                last_err = e
                code_http = (e.detail or {}).get("http") if isinstance(e.detail, dict) else None
                if e.code == "E_GH_KEY" and code_http in (401, 403):
                    try:
                        ghkey.remember(tok, {"ok": False, "reason": "bad",
                                             "error": tr("ghkey.refused", code=code_http)})
                    except OSError:
                        pass
                    continue
                if e.code == "E_GH_KEY" and code_http == 404 and idx + 1 < len(cands):
                    tried_404.append(tok)
                    continue
                raise NodeError(e.code, e.detail)
        if pl is None:
            raise NodeError(last_err.code, last_err.detail)
        for p in prods:
            p["version"] = pl["versions"][p["id"]]
            why = pkg.supports(pl["gopacks"][p["id"]], p)
            if why:
                raise NodeError("E_UNSUPPORTED", {"product": p["id"], "what": why})
        for p in prods:                                  # the terms of the product, accepted by the person here
            terms = (pl["terms"].get(p["id"]) or {}).get(lang) or ""
            if terms:
                ui.show_secret([result.clean(x, 400) for x in terms.splitlines()[:60]])
            if not opts.get("accept_terms") and ui.choose(
                    tr("gw_nodes.ui.terms_q", product=_title(p["id"])),
                    [tr("gw_nodes.ui.terms_yes"), tr("gw_nodes.ui.terms_no")], default=2, flag="--accept-terms") != 1:
                raise NodeError("E_TERMS_REQUIRED", {"product": p["id"]})
            p["terms"] = {"accepted": True, "at": int(_now())}
            log("terms", node=nid, iid=iid, product=p["id"], by=opts.get("by") or "cli")
        prods = [_order(p) for p in prods]
        built_at = int(_now())                         # 3.5: the tag lives TAG_TTL from the key — built now, after
        built = pkg.build(pl, prods, shield, iid, built_at, refs, store.pkg_dir(iid), net)   # the person's answers
        node_addr = {"addr4": addr4, "addr6": key_addr6}
        # Ш3: the key, checked by К4 п. 1–11 before it leaves; the record «ждёт привязки»
        line = kik.make(payload(iid, tag, built_at, lang, node_addr, pub, built["manifest_sha256"], shield, prods))
        task = {"schema": 1, "iid": iid, "nid": nid, "key": line, "tag": tag, "expires": built_at + TAG_TTL,
                "created": built_at, "step": "check", "code": None, "detail": {}, "group": opts.get("group"),
                "enrolled_before": False, "started": False, "tag_used": False, "exits": [],
                "docker_user_lock": opts.get("docker_user_lock") is True,
                "ufw_enable": opts.get("ufw_enable") is True,
                "ufw_active": bool((info.get("ufw") or {}).get("active")),
                "auto_compat": opts.get("auto_compat") is not False,
                "auto_compat_explicit": opts.get("auto_compat") is True,
                "had_conflicts": bool(warns),
                "domain_tls": bool(any(p.get("domain") for p in prods)),
                "need_v6": bool(6 in fams and addr6),
                # Н-128 (round 16): the exits this installation sets up (one per profile and family) — the head «Ставим N
                # выходов» of the window opened from the header mark (it knows no choice); a task of before — none
                "plan": sum(len(p.get("users") or ()) for p in prods)}
        if new_only:
            task["pilot"] = dict(host=host, port=port, fp=key["fp"], product=prods[0]["id"])
            if prods[0]["mode"] == "pro":
                task["pilot"]["domain"] = prods[0]["domain"]
        with store.locked():
            store.save_task(task)
        # Ш4: the check of goInstaller from /run, removed by the same script
        ui.say(tr("gw_nodes.ui.check"))
        res = _check(root, iid, pkg.installer_script(pl), line)
        if res["status"] != "ok":
            d = dict(res["detail"])
            if key_addr6 is None and res["code"] == "E_DNS_NO_RECORD" and str(d.get("type") or "").upper() == "AAAA":
                log("dns_aaaa_ignored", node=nid, iid=iid)
            else:
                if res["code"] == "E_MEM_LOW" and not d.get("host"):
                    d["host"] = result.clean(host, 80)
                raise NodeError(res["code"], d, message=None)
        if not opts.get("yes") and ui.choose(tr("gw_nodes.ui.go_q", n=sum(len(p["users"]) for p in prods),
                                                group=opts.get("group") or tr("gw_nodes.ui.group_default")),
                                             [tr("gw_nodes.ui.go_yes"), tr("gw_nodes.ui.cancel")], flag="--yes") != 1:
            raise KaskadError(tr("gw_nodes.ui.cancelled"), code=USAGE)
        # Ш5: the user kaskad and the mediator; root closed after the sign-in as kaskad works
        ui.seen("setup", {})                         # the window: no «Отмена» from here on (NODE-W1)
        ui.say(tr("gw_nodes.ui.setup"))
        _setup(root, nid, iid, pub, created, opts.get("auth") == "key", take=opts.get("retake") is True)
        _commit(root, nid, iid, opts.get("retake"))  # NODE-RETAKE: the installation goes on as this gateway's node
        root.close()
        root = None
        store.update_node(nid, enrolled=True, state="transfer")
        store.update_task(iid, step="transfer")
        log("setup", node=nid, iid=iid)
    except (NodeError, sshc.SshError, kik.KeyDefect, pkg.PkgError) as e:
        code = getattr(e, "ncode", None) or getattr(e, "code", "E_INTERNAL")
        detail = getattr(e, "detail", {}) if isinstance(getattr(e, "detail", None), dict) else {}
        _abort(root, nid, iid, opts.get("auth") == "key")
        words = None
        if code == "E_NODE_PRESENT":                 # NODE-RETAKE: the same node under another address — it is in the
            store.drop_node(nid)                     # list already: no second record (as _same_host, before a record)
            words = str(e) if isinstance(e, NodeError) else None     # _holder's words of the CLI (review 3.3.7.24, 1)
        else:
            store.update_node(nid, state="refused" if refusal(code, detail) else "failed", code=code, detail=detail)
        log("refused", node=nid, iid=iid, code=code)
        raise NodeError(code, detail, message=words)
    except BaseException as e:
        _abort(root, nid, iid, opts.get("auth") == "key")
        if isinstance(e, KeyboardInterrupt) or (isinstance(e, KaskadError) and e.code == USAGE):
            store.drop_node(nid)                       # the person said «нет» (or could not answer): no record left
            log("cancelled", node=nid, iid=iid)
        else:
            store.update_node(nid, state="failed", code="E_INTERNAL")
        raise
    finally:
        password = None
        if root is not None:
            root.close()
    if runner is not None:
        try:
            service_start(runner, iid)
        except NodeError:                            # the node is ready for Ш6: «Проверить снова» starts it again
            store.update_node(nid, state="check_again", code="E_SERVICE", detail={})
            log("service", node=nid, iid=iid, code="E_SERVICE")
            raise
    elif follow:
        run(iid)
    return {"node": nid, "iid": iid}


SETUP_REFUSALS = ("not_root", "who", "other_gateway", "user_exists", "user_foreign")


def refusal(code, detail):
    """A refusal (the record «refused»: nothing on the node changed, «Повторить» would not help) or a failure
    («failed»). E_SETUP_FAILED is a refusal only for the steps the setup says before any write (REV-NODE-RETAKE nit 5):
    not root, a command missing (``no_<cmd>``), who holds the node, another Kaskad's node, what one left, a foreign user
    kaskad; the rest of Ш5 wrote and was put back — a failure."""
    if code != "E_SETUP_FAILED":
        return True
    step = (detail or {}).get("step") if isinstance(detail, dict) else None
    return isinstance(step, str) and (step in SETUP_REFUSALS or re.match(r"\Ano_[a-z0-9]{1,16}\Z", step) is not None)


_CHOICE_FLAGS = {"panel_port": "--gv-panel-port", "sub_port": "--gv-sub-port"}


def check_choice(opts):
    """Н-39: the values the person typed for the products (the ports of goVLESS, the profiles and DNS of goAmnezia
    Pro) — by the schema of the key (kik) before any ssh: a wrong one is said before the root password, with the code
    the later check of the draft gives (E_KEY_FIELD_VALUE, the same ``path``)."""
    for i, pid in enumerate(opts.get("products") or []):
        if pid == "goamnezia":
            f = {"profiles": opts.get("ga_profiles"), "dns": opts.get("ga_dns")}
        else:
            f = {"panel_port": opts.get("gv_panel_port"), "sub_port": opts.get("gv_sub_port")}
        f = dict((k, v) for k, v in f.items() if v)
        bad = kik.check_fields(pid, f)
        if not bad:
            continue
        top = re.split(r"[.\[]", bad)[0]
        if top in _CHOICE_FLAGS:
            msg = tr("gw_nodes.err.bad_port", flag=_CHOICE_FLAGS[top], value=result.clean(f[top], 12))
        elif top == "profiles":
            m = re.match(r"profiles\[(\d+)\]", bad)
            pr = f["profiles"][int(m.group(1))] if m and int(m.group(1)) < len(f["profiles"]) else {}
            v = ":".join(str(pr.get(k, "")) for k in ("profile", "line", "port", "preset")) if isinstance(pr, dict) \
                else ""
            msg = tr("gw_nodes.err.bad_profile", value=result.clean(v or bad, 40))
        else:
            msg = tr("gw_nodes.err.bad_dns")
        raise NodeError("E_KEY_FIELD_VALUE", {"path": "products[%d].%s" % (i, bad)}, message=msg)


def _take(root, nid, iid, pub, created, opts, info, ui, host):
    """U2 «Нода с уже стоящим продуктом» (Н-65: a node removed «из Kaskad» keeps its product): Ш5 as for an
    installation (the mediator, the user kaskad, root's line gone), then manage.take — ``caps`` and ``user-add`` of an
    exit per family on the main address; no package, no key of installation, nothing installed. A refusal undoes Ш5
    (the caller's ``_abort``); the pool refused a key — the node stays, its exits that went in recorded («Добавить
    выход» gives the missing one the same name, so the same key)."""
    from . import manage
    prods = [p for p in kik.PRODUCTS if p in opts["products"] and info["products"].get(p)]
    if not prods:
        raise NodeError("E_PRODUCT_MISSING", {"product": (opts["products"] or ["?"])[0]})
    why = take_why(info, prods)
    if why is not None:                              # Н-75: said before Ш5 — nothing on the node changes
        raise NodeError(*why)
    addr4, addr6 = _addrs(opts, info, host)
    fams = _say_no_v6(ui, opts, [f for f in opts.get("families") or [4, 6] if f == 4 or addr6])
    warns = conflict_warnings(info.get("conflicts"), has_v6=bool(6 in fams and addr6))
    for line in conflict_texts(warns):
        ui.say(line)
    node_upd = {"addr4": addr4, "addr6": addr6, "installed_by_kaskad": False,
                "products": [{"id": p, "version": info["products"][p], "mode": "?", "domain": None,
                              "replayed": False, "ports": []} for p in prods]}
    if warns:
        node_upd["warnings"] = warns
        log("conflicts", node=nid, iid=iid, kinds=",".join(warns))
    store.update_node(nid, **node_upd)
    with store.locked():
        store.save_task({"schema": 1, "iid": iid, "nid": nid, "key": "", "tag": "", "expires": 0, "created": created,
                         "step": "take", "code": None, "detail": {}, "group": opts.get("group"), "take": True,
                         "enrolled_before": False, "started": False, "tag_used": True, "exits": []})
    # Н-92: goAmnezia pro gives an exit per profile switched on — how many, the node says only when they are taken
    if not opts.get("yes") and ui.choose(tr("gw_nodes.ui.take_go_q_all" if "goamnezia" in prods else "gw_nodes.ui.take_go_q",
                                            n=len(prods) * len(fams),
                                            group=opts.get("group") or tr("gw_nodes.ui.group_default")),
                                         [tr("gw_nodes.ui.go_yes"), tr("gw_nodes.ui.cancel")], flag="--yes") != 1:
        raise KaskadError(tr("gw_nodes.ui.cancelled"), code=USAGE)
    ui.seen("setup", {})                             # the window: no «Отмена» from here on
    ui.say(tr("gw_nodes.ui.setup"))
    _setup(root, nid, iid, pub, created, opts.get("auth") == "key", take=opts.get("retake") is True)
    try:
        ex = manage.take(root, store.must(store.load(), nid), prods, fams, iid, ui)
    except NodeError as e:
        if e.ncode != "E_EXIT_ADD":
            raise                                    # NODE-RETAKE: not committed — _abort puts the management back
        _commit(root, nid, iid, opts.get("retake"))  # the node stays this gateway's (its exits that went in)
        store.update_node(nid, enrolled=True, bound=True, state="exit_add_failed", code=e.ncode, detail=e.detail)
        store.update_task(iid, step="done")
        log("taken", node=nid, iid=iid, code=e.ncode)
        return
    _commit(root, nid, iid, opts.get("retake"))      # NODE-RETAKE: the last step that may fail is behind
    store.update_node(nid, enrolled=True, bound=True, state="legs", group=opts.get("group"))
    if (opts.get("auto_compat") is not False and (
            warns or bool((info.get("ufw") or {}).get("active")) or opts.get("auto_compat") is True
    )) or opts.get("ufw_enable") is True:
        try:
            manage.heal_node_compat(
                nid, ufw_enable=opts.get("ufw_enable") is True,
                need_v6=bool(6 in fams and addr6), strict_clear=False,
            )
        except (NodeError, sshc.SshError, KaskadError) as err:
            log("compat_heal_take_failed", iid=iid, node=nid,
                code=getattr(err, "ncode", None) or getattr(err, "code", "E_INTERNAL"))
    nstate, ncode, ndetail, lok = legs_verdict(ex)
    _node_state(nid, nstate, code=ncode, detail=ndetail)
    store.update_task(iid, step="done", exits=ex, legs_ok=lok, legs_detail=ndetail if lok == "some" else {})
    log("taken", node=nid, iid=iid, code=ncode or "OK")


TAKE_CAPS = ("key-user-add", "key-user-del")


def take_why(info, prods):
    """Н-75: can the exits of ``prods`` (on the node already) be taken — by what the probe asked of goInstaller
    (result.info ``caps``) before Kaskad changes anything. -> None (they can, or the probe could not tell: the refusal
    of ``caps`` comes after Ш5, as before) or (code, detail) of the reason, for the choice and for the refusal."""
    pend = info.get("pending_rollback")
    if isinstance(pend, str) and kik.IID(pend):
        return "E_ROLLBACK_PENDING", {"iid": pend}
    partial = info.get("partial_products") or ()
    for p in prods:
        if p in partial:
            return "E_PARTIAL_INSTALL", {"product": p}
    c = info.get("caps")
    if not isinstance(c, dict):
        return None
    if c["goinstaller"] != "ok":                     # none, or one that knows no caps: goInstaller is what gives exits
        return "E_CAPS_OLD", {"product": "goinstaller"}
    for p in prods:
        if not set(TAKE_CAPS) <= set(c["products"].get(p) or []):
            return "E_CAPS_OLD", {"product": p}
    return None


def _same_host(host, products, *, new_only=False):
    """A node of this address already here: refused or failed — its record goes (the person adds it again); else the
    product the person asks for and the node has — E_PRODUCT_PRESENT before any password (7.4 п. 8), another product —
    E_NODE_PRESENT «уже добавлена» (a second product on a node — later, «на вырост»)."""
    for n in store.load()["nodes"]:
        if n.get("host") != host:
            continue
        if not new_only and n.get("state") in ("refused", "failed") and not n.get("enrolled"):
            store.drop_node(n["id"])                 # with its directory (keys, known_hosts)
            continue
        have = next((p for p in n.get("products") or [] if p.get("id") in products), None)
        if have is not None:
            # review 3.3.7.23 (e): the words name the node as the panel does (its name, else its address), not its id
            code, d = "E_PRODUCT_PRESENT", {"product": have["id"], "version": have.get("version") or "?",
                                            "mode": have.get("mode") or "?", "node": n["id"],
                                            "name": result.clean(n.get("name") or host, 40)}
        else:                                        # Н-37: a code as other refusals; backlog 3.3.7.24: named as above
            code, d = "E_NODE_PRESENT", {"host": host, "node": n["id"], "name": result.clean(n.get("name") or host, 40)}
        # stand 3.3.7.23 §5e: the refusal is by this record of Kaskad — an attribute, not a key of the detail: a node's
        # own refusal carries a detail of its making, and the window offers «Удалить ноду» only for this. The message —
        # the words of the CLI (the command that deletes the node); the panel's come from the record (web.public)
        err = NodeError(code, d, message=text(code, d, rec="cli"))
        err.record = n["id"]
        raise err


def _title(pid):
    return {"goamnezia": "goAmnezia pro", "govless": "goVLESS", "goinstaller": "goInstaller"}.get(pid, pid)


def _addrs(opts, info, host):
    v4 = [a["addr"] for a in info["addrs"] if a["family"] == 4 and kik.v4_pub(a["addr"])]
    v6 = [a["addr"] for a in info["addrs"] if a["family"] == 6 and kik.v6_pub(a["addr"])]
    addr4 = opts.get("addr4") or (host if kik.v4_pub(host) else (v4[0] if len(v4) == 1 else None))
    if not addr4 or not kik.v4_pub(addr4) or (v4 and addr4 not in v4 and not opts.get("addr4")):
        raise NodeError("E_ADDR4", {})
    if opts.get("addr6") == "none":
        addr6 = None
    else:
        addr6 = opts.get("addr6") or (host if kik.v6_pub(host) else (v6[0] if len(v6) == 1 else None))
        if addr6 is not None and not kik.v6_pub(addr6):
            raise NodeError("E_ADDR6", {})
    # With --family 6 a missing or ambiguous IPv6 would leave both add and take with zero users.
    requested = opts.get("families") or ()
    if not addr6 and 6 in requested and 4 not in requested:
        raise NodeError("E_ADDR6", {"required": True})
    return addr4, addr6


def _probe(sess):
    rc, out = sess.call(["bash", "-s"], stdin=scripts.probe(scripts.agent_source()).encode("ascii"), timeout=75)
    doc = _last(out)
    if isinstance(doc, dict) and doc.get("ok") is False and doc.get("code") == "E_OS_UNSUPPORTED":
        raise NodeError("E_OS_UNSUPPORTED", {"os": "?"})
    info = result.info(doc)
    if info is None:
        raise NodeError("E_RESULT_INVALID", {"action": "probe"})
    info["who"] = who(out)
    info["conflicts"] = parse_conflicts(doc.get("conflicts"))
    return info


WHO_LINE = re.compile(r"\AKASKAD-WHO (none|here) (-|n-[0-9a-f]{8}) (none|left|foreign)\Z")


def who(out):
    """NODE-RETAKE: who holds the node, by the probe's line «KASKAD-WHO …» (scripts._WHO) -> {"node": "here"|"none",
    "nid": the nid of its node.json or None, "user": "none"|"left"|"foreign"}. Only these fixed words are taken (an
    answer of the node is foreign: a word off the list — the line is not there); no line — nothing known (the setup
    refuses by the same rule on the node itself)."""
    for x in (out or b"").decode("utf-8", "replace").splitlines():
        m = WHO_LINE.match(x.strip())
        if m:
            return {"node": m.group(1), "nid": None if m.group(2) == "-" else m.group(2), "user": m.group(3)}
    return {"node": "none", "nid": None, "user": "none"}


def _holder(opts, info, ui, nid, iid, host):
    """NODE-RETAKE, after the probe and before the choice: the node holds node.json of another Kaskad, or what one left
    (the user kaskad of the profile «left») — the person is asked «Забрать её?» (the CLI: ``--retake``); «да» — the
    setup runs with ``take`` (scripts.setup), the consent goes into the record of the node and the journal (who, when;
    no secret); «нет» — cancelled, nothing on the node changed. A user kaskad not of that profile — a refusal now, the
    node untouched. node.json of a node of this gateway (another address of it) — «уже добавлена»."""
    w = info.get("who") or {}
    mine = w.get("nid") and next((n for n in store.load()["nodes"] if n["id"] == w["nid"]), None)
    if mine:                                         # its own words (nit 4): not «второй продукт»
        d = {"host": result.clean(mine.get("host"), 80), "node": mine["id"],
             "name": result.clean(mine.get("name") or mine.get("host"), 40), "why": "same"}
        # review 3.3.7.24 (1): the CLI's words name the command that deletes that node (by its id — the name is not a
        # NODE of the command); the panel's words stay by the code and the detail (web.public -> text)
        raise NodeError("E_NODE_PRESENT", d, message=tr("gw_nodes.code.E_NODE_PRESENT.same_cli", name=d["name"],
                                                        node=d["node"]))
    if w.get("user") == "foreign":
        raise NodeError("E_SETUP_FAILED", {"step": "user_foreign"})
    if w.get("node") != "here" and w.get("user") != "left":
        opts["retake"] = False                       # nobody holds it: --retake given before takes nothing over
        return
    # «other» — node.json of another Kaskad; «left» — only what one left (nit 2: «осталась от прежнего Kaskad»)
    was = "other" if w.get("node") == "here" else "left"
    ui.seen("retake", {"was": was})                  # the window draws the words of this case
    if opts.get("retake") is not True and ui.choose(
            tr("gw_nodes.ui.retake_q" if was == "other" else "gw_nodes.ui.retake_left_q"),
            [tr("gw_nodes.ui.retake_yes"), tr("gw_nodes.ui.cancel")], default=2, flag="--retake") != 1:
        raise KaskadError(tr("gw_nodes.ui.cancelled"), code=USAGE)
    opts["retake"] = True
    by = opts.get("by") if opts.get("by") in ("cli", "panel") else "cli"
    store.update_node(nid, retake={"by": by, "at": int(_now()), "was": was})
    log("retake", node=nid, iid=iid, by=by, was=was)


def _last(out):
    lines = [x for x in (out or b"").decode("utf-8", "replace").strip().splitlines() if x.strip()]
    try:
        return json.loads(lines[-1]) if lines else None
    except ValueError:
        return None


def _check(sess, iid, installer, line):
    rc, out = sess.call(["bash", "-s"], stdin=scripts.check(iid, installer, line).encode("ascii"), timeout=120)
    doc = _last(out)
    if isinstance(doc, dict) and doc.get("ok") is False and "status" not in doc:
        raise NodeError(doc.get("code") if doc.get("code") in ("E_SETUP_FAILED",) else "E_RESULT_INVALID")
    try:
        return result.parse(doc)
    except result.ResultError as e:
        raise NodeError(e.code)


def _setup(root, nid, iid, pub, created, key_auth, take=False):
    """Ш5. ``take`` (NODE-RETAKE: the person agreed to take the node of another Kaskad over) — the fixed flag of the
    setup; the copy of the management before stays until ``_commit``, the caller's last step (until then any failure —
    ``_abort`` → ``undo`` puts it back)."""
    src = scripts.agent_source()
    store.update_task(iid, setup_sent=True)          # its answer may be lost: _abort undoes by this mark
    rc, out = root.call(["bash", "-s"], stdin=scripts.setup(nid, iid, pub, src, pub_fp(pub), int(created),
                                                            take=take is True).encode("ascii"), timeout=120)
    doc = _last(out)
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        why = result.clean((doc or {}).get("message"), 40) if isinstance(doc, dict) else "answer"
        raise NodeError("E_SETUP_FAILED", {"step": why or "setup"})
    store.update_task(iid, setup_done=True)
    node = next(n for n in store.load()["nodes"] if n["id"] == nid)
    ks = kaskad_session(node)
    try:
        try:
            v = agent_call(ks, "version")
        except sshc.SshError as e:
            raise NodeError("E_SETUP_FAILED", {"step": "kaskad_" + e.code.lower()})
        if not v.get("ok") or 1 not in (v.get("contract") or []):
            raise NodeError("E_SETUP_FAILED", {"step": "kaskad_version"})
    finally:
        ks.close()
    rc, out = root.call(["bash", "-s"], stdin=scripts.tail(iid).encode("ascii"), timeout=30)
    doc = _last(out)
    if not isinstance(doc, dict) or doc.get("ok") is not True:
        raise NodeError("E_SETUP_FAILED", {"step": "tail"})


def _commit(root, nid, iid, take):
    """NODE-RETAKE, the very last step of a take-over (``take`` — the setup ran with it; REV-NODE-RETAKE S2): the copy
    of the management before (PREV) goes only when all else is done — after «Взять выходы» (manage.take, its E_EXIT_ADD
    too) or right after Ш5 of an installation; any failure before it — ``_abort`` → ``undo`` puts that management back.
    ``commit_sent`` goes into the task first: from here on ``_abort`` never undoes (PREV may be gone already, and the
    undo by node.json would remove the management and the user kaskad of the Kaskad before) and keeps the key. A failure
    or a lost answer of the commit itself takes nothing back: the node is this gateway's and works; the copy, if it
    stayed, is inert (only ``undo`` of this nid restores it, and none comes after this add) — the next setup on the
    node or ``unenroll`` removes it; the journal says it."""
    if take is not True:
        return
    store.update_task(iid, commit_sent=True)
    try:
        rc, out = root.call(["bash", "-s"], stdin=scripts.commit(nid).encode("ascii"), timeout=30)
        doc = _last(out)
        done = isinstance(doc, dict) and doc.get("ok") is True
    except (sshc.SshError, KaskadError):
        done = False
    # a warning, not a failure: the node is this gateway's and works (REV-LAYOUT-2LEVELS, scope C nit — E_SETUP_FAILED
    # read as a failed take-over in the journal)
    log("retaken", node=nid, iid=iid, code=None if done else "W_RETAKE_UNCONFIRMED", step=None if done else "retake")


def _abort(root, nid, iid, key_auth):
    """A refusal or a failure before the service: the node keeps nothing of the gateway (К12 «до изменений»): the
    setup undone (if it ran), the line kaskad-setup gone; the task and the package of the gateway removed. A take-over
    past its commit (``commit_sent``) is not undone and the key of the node stays: the node is this gateway's now, the
    management before is gone for good (REV-NODE-RETAKE S2)."""
    t = None
    try:
        t = store.load_task(iid)
    except KaskadError:
        pass
    taken = bool(t is not None and t.get("commit_sent"))
    if root is not None:
        try:
            if t is not None and (t.get("setup_sent") or t.get("setup_done")) and not taken:   # only a node of this nid
                root.call(["bash", "-s"], stdin=scripts.undo(nid).encode("ascii"), timeout=60)
            if key_auth:
                root.call(["bash", "-s"], stdin=scripts.tail(iid).encode("ascii"), timeout=30)
        except (sshc.SshError, KaskadError):
            pass
    store.drop_task(iid)
    if not taken:
        _forget_keys(nid)


# ── list, show, retry, del ────────────────────────────────────────────────

def exit_where(e):
    """«AmneziaWG 2.0 · 192.0.2.10:51820», «VLESS · [2001:db8::1]:443» — the name the pool gives a line of a node that has
    no name of its own (exits.set_where), by the node's answer (``kind``, ``line``, ``host``, ``port``, checked by
    result.py): kept in the record from the moment the exit is made (Н-112, Н-123, круг 15: until the pool row came, and
    again while «Удалить всё с ноды» took the rows away, the panel and the wizard showed the inner name «k-<iid8>-awg2-v4»).
    Without the line or the port (a record of an older version) — the kind and the address only."""
    from .. import exits as gx
    kind, line = e.get("kind"), e.get("line")
    title = (gx.key_title("awg", line if line in ("1.0", "1.5", "2.0", "3.1") else "") if kind == "awg"
             else gx.proto_title("vless") if kind == "vless" else "")
    host, port = e.get("host"), e.get("port")
    host = host if isinstance(host, str) else ""
    if host and isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536:
        host = gx.host_port("%s:%d" % (host, port))
    return result.clean(" · ".join(x for x in (title, host) if x), 120)


def _exit_pub(n, e):
    fam = e.get("family") if e.get("family") in (4, 6) else None
    addr = e.get("addr") or ((n.get("addr4") if fam == 4 else n.get("addr6")) if fam else None)
    where = e.get("where") if isinstance(e.get("where"), str) and e.get("where") else exit_where({"kind": e.get("kind"), "host": addr})
    return {"name": e["name"], "id": e.get("id"), "family": fam, "kind": e.get("kind"), "addr": addr,
            "profile": e.get("profile") if isinstance(e.get("profile"), str) else None, "where": where}


def public(n, snap=None, xui_ids=None):
    """A node for the CLI and the menu: no key, no access; foreign strings cleaned; ``name`` and ``tags`` — the labels
    of the person (store.label_of: None and [] — none). ``live`` — its exits by the
    existing health of the pool (Н-64: «работает» is what its exits do, not a word kept since the installation);
    ``reach`` — the way in failed at the last «Проверить снова» (Н-67), its words in ``reach_text``."""
    from . import manage
    lv = live_of(n, snap)
    name, tags = store.label_of(n)                  # NODE-W5: the labels of the person (none — the address is shown)
    warns = [x for x in n.get("warnings") or [] if isinstance(x, str) and x in CONFLICT_WARNS]
    return {"id": n["id"], "host": n["host"], "port": n["port"], "name": name, "tags": tags,
            "state": n.get("state"), "code": n.get("code"),
            "text": state_text(n, lv), "products": [{"id": p["id"], "version": result.clean(p.get("version"), 32),
                                                     "mode": result.clean(p.get("mode"), 32),
                                                     "domain": p.get("domain")} for p in n.get("products") or []],
            "exits": [_exit_pub(n, e) for e in n.get("exits") or [] if isinstance(e, dict) and e.get("name")],
            "fp": n.get("fp"), "key_type": n.get("key_type"), "iid": n.get("iid"), "left": n.get("left") or [],
            "kept": [result.clean(x, 80) for x in n.get("kept") or [] if isinstance(x, str)][:result.KEPT_MAX],
            "installed_by_kaskad": n.get("installed_by_kaskad") is not False, "managed": manage.managed(n),
            "addrs": manage.addrs_of(n), "live": lv, "reach": n.get("reach"),
            "reach_text": text(n["reach"]) if n.get("reach") else None,
            "warnings": warns, "warning_texts": conflict_texts(warns),
            "has_xui_access": bool(n.get("has_xui_access") and (
                n["id"] in xui_ids if xui_ids is not None else store.has_xui_access(n["id"]))),
            "xui_panel_port": n.get("xui_panel_port") if isinstance(n.get("xui_panel_port"), int)
            and not isinstance(n.get("xui_panel_port"), bool) else None,
            "docker_user_lock": n.get("docker_user_lock") is True,
            "docker_user_ports": [p for p in n.get("docker_user_ports") or []
                                  if isinstance(p, int) and not isinstance(p, bool) and 0 < p < 65536][:32]}


def health_snapshot():
    """The snapshot of the collector for a list of nodes (one read for every row); {} — none or unreadable."""
    try:
        from .. import exits as gx
        return gx.load_snapshot() or {}
    except Exception:                                # noqa: BLE001 — words of a list only: never stops it
        return {}


def live_of(n, snap=None):
    """{"alive", "bad", "total"} of the exits of the node in the pool by the health of the collector (exits.usable_rec;
    «bad» — ``off``; not measured yet — neither), or None (no exit in the pool)."""
    ids = [e["id"] for e in n.get("exits") or [] if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"]]
    if not ids:
        return None
    try:
        from .. import exits as gx
        snap = gx.load_snapshot() if snap is None else snap
        recs = snap.get("exits") or {}
        alive = sum(1 for i in ids if isinstance(recs.get(i), dict) and gx.usable_rec(recs[i]))
        bad = sum(1 for i in ids if isinstance(recs.get(i), dict) and gx.health_of(recs[i])[0] == "off")
    except Exception:                                # noqa: BLE001 — words of a list only: never stops it
        return None
    return {"alive": alive, "bad": bad, "total": len(ids)}


def state_text(n, live=None):
    st = n.get("state") or "check"
    if n.get("code") and st in ("refused", "failed", "stuck", "leg_down", "exit_add_failed", "check_again"):
        d = dict(n.get("detail") or {})
        d.setdefault("want", n.get("addr4") or "?")
        if n["code"] == "E_MEM_LOW":
            if n.get("name"):
                d.setdefault("name", n["name"])
            if n.get("host"):
                d.setdefault("host", n["host"])
        return tr("gw_nodes.state.%s" % st) + ": " + text(n["code"], d, n.get("message"))
    if st == "ready":
        if live and live["bad"]:
            if live["alive"] == 0:
                return tr("gw_nodes.state.none_up", n=live["total"])
            return tr("gw_nodes.state.some_up", a=live["alive"], n=live["total"])
        if n.get("code") == "E_LEGS_SOME" and not (live and live.get("total") and live.get("alive") == live.get("total")):
            d = n.get("detail") if isinstance(n.get("detail"), dict) else {}
            tot = d.get("total")
            down = d.get("down")
            if isinstance(tot, int) and not isinstance(tot, bool) and tot > 0 \
                    and isinstance(down, int) and not isinstance(down, bool) and 0 <= down <= tot:
                return tr("gw_nodes.state.some_up", a=max(0, tot - down), n=tot)
            return text("E_LEGS_SOME", d)
    return tr("gw_nodes.state.%s" % st)


def show_access(iid, ui):
    """The entries of the panels — once, to the person who looks now; then install-ack. -> True | False (none)."""
    with store.locked():
        t = store.load_task(iid)
        if t is None or t["step"] != "access":
            return False
        t["step"] = "access-show"
        store.save_task(t)
    node = next((n for n in store.load()["nodes"] if n["id"] == t["nid"]), None)
    if node is None:
        with store.locked():
            cur_t = store.load_task(iid)
            if cur_t is not None and cur_t.get("step") == "access-show":
                cur_t["step"] = "access"
                store.save_task(cur_t)
        return False
    sess = kaskad_session(node)
    shown = False
    try:
        res = fetch_result(sess, t)
        xui = result.xui_access(res)
        if xui and not store.has_xui_access(t["nid"]):
            store.set_xui_access(t["nid"], xui)
            store.update_node(t["nid"], has_xui_access=True, xui_panel_port=xui.get("panel_port"))
        lines = []
        for p in res["products"]:
            for a in p["access"]:
                lines.append(tr("gw_nodes.ui.access", product=_title(p["id"]), url=a["url"], login=a["login"],
                                password=a["password"]))
        ui.show_secret(lines)
        shown = True
        doc = agent_call(sess, "install-ack", [iid])
        if not doc["ok"]:
            raise _agent_fail(doc)
        t = _step(iid, "done", access_shown=True) or store.load_task(iid) or t
        lok = t.get("legs_ok")
        if lok is True or lok is None:
            _node_state(t["nid"], "ready", code=None)
        elif lok == "some":
            ld = t.get("legs_detail")
            if isinstance(ld, dict) and ld:
                _node_state(t["nid"], "ready", code="E_LEGS_SOME", detail=ld)
            else:
                store.update_node(t["nid"], state="ready")
        else:
            cur_n = store.get(store.load(), t["nid"])
            if cur_n is None or cur_n.get("state") != "leg_down":
                _node_state(t["nid"], "leg_down", code="E_LEG_DOWN", detail={})
    except BaseException:
        with store.locked():
            cur_t = store.load_task(iid)
            if cur_t is not None and cur_t.get("step") == "access-show":
                if shown:
                    cur_t["step"] = "ack"
                    cur_t["access_shown"] = True
                else:
                    cur_t["step"] = "access"
                store.save_task(cur_t)
        raise
    finally:
        sess.close()
    return True


def halted(task):
    """The service stopped and waits for the person (``stuck``, ``check_again``, ``exit_add_failed``): the marks a
    waiting command reads — the task of a halted service never moves by itself."""
    return bool(task.get("halt") or (task.get("step") == "cleanup" and task.get("cleanup_code")))


STALL_S = 15 * 60                   # REV-NODE-HDR: a task not written this long — systemd is asked if its service lives


def _quiet(task, runner):
    """The half of ``stalled`` that asks nobody: the task is not ended, not halted and not written for STALL_S — only
    then systemd is worth asking (``delete`` refuses a node whose service works at once, without a mark, Н-121)."""
    if runner is None or not isinstance(task, dict) or halted(task) or task.get("step") in ("done", "failed"):
        return False
    up, iid = task.get("updated"), task.get("iid") or ""
    return isinstance(up, (int, float)) and not isinstance(up, bool) and _now() - up >= STALL_S \
        and bool(store.IID.match(iid))


def stalled(task, runner):
    """REV-NODE-HDR: the service of a task killed hard (SIGKILL, OOM; ``kaskad-exit-node@.service`` has Restart=no)
    leaves the task at a working step and the node «ставится» («удаляется») for ever. Stalled: the task is not ended,
    not halted, not written for STALL_S, and its unit is enabled (``service_start``; an install of ``add --foreground``
    runs in its own process, no unit — never stalled) but neither active nor starting. A live long step keeps its unit
    active — never misjudged; the age keeps ``systemctl`` off the usual list. No runner, no answer — not stalled."""
    if not _quiet(task, runner):
        return False
    iid = task["iid"]
    try:
        res = runner.run(["systemctl", "show", "-p", "ActiveState", "-p", "UnitFileState", UNIT % iid], timeout=10)
    except Exception:                                # noqa: BLE001 — a word of a list: never stops it
        return False
    props = dict(line.split("=", 1) for line in str(getattr(res, "out", "") or "").splitlines() if "=" in line)
    return props.get("UnitFileState") == "enabled" and props.get("ActiveState") in ("inactive", "failed")


def retry(ref, runner=None):
    """«Проверить снова»: the step of the node's last installation goes on (a cleaning, the exits, the legs). The
    marks of the halt are cleared BEFORE the service starts (Н-40): a command waiting for the service (``retry``
    without ``--no-wait``) never takes the previous halt for the answer of this try."""
    doc = store.load()
    n = store.must(doc, ref)
    if deleting(n):
        raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
    t = store.load_task(n.get("iid") or "") if store.IID.match(n.get("iid") or "") else None
    if t is None or t["step"] in ("done", "failed") or (t["step"] in ("access", "access-show") and not halted(t)):
        if n.get("state") in ("refused", "failed"):
            raise KaskadError(tr("gw_nodes.err.add_again"), code=USAGE)
        if n.get("bound") and n.get("state") not in RUNNING:
            from . import manage                     # Н-64: a node that was added — checked for real, the cause named
            return manage.check(n)
        return n
    marks = {"halt": t.get("halt"), "cleanup_code": t.get("cleanup_code")}
    store.update_task(t["iid"], halt=None, cleanup_code=None)
    if runner is not None:
        try:
            service_start(runner, t["iid"])
        except NodeError:                            # nothing started: the halt is as it was
            store.update_task(t["iid"], **marks)
            raise
    else:
        run(t["iid"])
    m = store.get(store.load(), n["id"])         # «Удалить всё с ноды» repeated to its end: the record is gone
    return m if m is not None else dict(n, state="purged", exits=[])


def manual_text(code, users=None):
    """Н-67: what stayed on a node Kaskad could not clean, by the cause — the key of the server changed (a new system
    or a forged server: nothing to clean — and no password to type), the sign-in of Kaskad refused (the commands for
    root), no answer (the same commands, later); ``users`` — the users of Kaskad left in a product."""
    words = []
    if code == "E_SSH_HOSTKEY":
        words.append(tr("gw_nodes.manual_hostkey"))
    elif code == "E_SSH_CONNECT":
        words.append(tr("gw_nodes.manual_connect"))
    elif code:
        words.append(tr("gw_nodes.manual_auth") if code == "E_SSH_AUTH" else tr("gw_nodes.manual"))
    if users:
        words.append(tr("gw_nodes.manual_users", names=", ".join(users[:10])))
    return " ".join(words) or None


DELETING_TTL = 30 * 60              # Н-110: a mark «удаляется» older than this is not believed


@contextlib.contextmanager
def _deleting(nid, marked=None):
    """Н-110 (круг 14): the record of the node says it is being deleted while ``delete`` takes its exits off (tens of
    seconds) — every page and every tab of the panel shows «удаляется», not «работает». The mark names the process doing
    it; it goes when the deletion ends — the record gone, «purging» written, or a failure (never left «удаляется»).
    Н-121 (круг 15): the mark is the first thing a deletion does, before anything that takes time (systemd, the node,
    the pool); ``marked()`` — the caller is told at once (the panel wakes its pages: the other tabs re-read the nodes
    now, not at their next look); it failing is a failure of the deletion like any other — the mark goes."""
    store.update_node(nid, deleting={"pid": os.getpid(), "at": int(time.time())})
    try:
        if marked is not None:
            marked()
        yield
    finally:
        store.update_node(nid, deleting=None)       # the record gone (deleted): nothing to do


def deleting(n):
    """Н-110: is the node being deleted now — the mark of ``_deleting`` of a process still alive, not older than
    DELETING_TTL (a process killed hard leaves no node «удаляется» for ever); a record without it (older Kaskad) — no."""
    d = n.get("deleting") if isinstance(n, dict) else None
    if not isinstance(d, dict):
        return False
    pid, at = d.get("pid"), d.get("at")
    if not all(isinstance(x, int) and not isinstance(x, bool) for x in (pid, at)) or pid <= 0:
        return False
    if not 0 <= time.time() - at < DELETING_TTL:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:                                  # alive, another user's
        pass
    return True


def delete(ref, keep_exits=False, runner=None, purge=False, marked=None):
    """The node out of the gateway (U2, one question with two ways; ``marked`` — see ``_deleting``):

    «Убрать из Kaskad» (default): its exits out of the pool and their users off the products of the node
    (``user-del`` of our names), the mediator and the user kaskad off the node (unenroll); the products stay. With
    ``keep_exits`` the exits stay in the pool as ordinary keys and their users on the node. What could not be cleaned is
    said by its cause (Н-67: ``manual_text``).

    «Удалить всё с ноды» (``purge``; only a node Kaskad installed): the exits out of the pool, then the service rolls the
    installation back (``install-rollback``) and unenrolls (the step «cleanup» of the task, as Ш11); the record goes when
    both are done; a rollback that did not finish — «не убрано» (stuck), «Проверить снова» repeats it."""
    from . import manage
    doc = store.load()
    n = store.must(doc, ref)
    if deleting(n):
        raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
    t = store.load_task(n.get("iid") or "") if store.IID.match(n.get("iid") or "") else None
    # a step of the node is being done: «delete» only when its service is dead (stalled). A task written lately — the
    # service works: refused at once, no mark; a quiet one — systemd is asked (seconds) under the mark (Н-121)
    working = t is not None and t["step"] not in ("done", "failed") and n.get("state") in RUNNING
    if working and not _quiet(t, runner):
        raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
    if purge:
        return _purge(n, t, runner, working, marked)
    with store.node_op(n["id"], manage._busy):
        n = store.must(store.load(), n["id"])
        t = store.load_task(n.get("iid") or "") if store.IID.match(n.get("iid") or "") else None
        working = t is not None and t["step"] not in ("done", "failed") and n.get("state") in RUNNING
        if working and not _quiet(t, runner):
            raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
        with _deleting(n["id"], marked):
            if working and not stalled(t, runner):
                raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))   # a dead service (stalled) — delete goes on
            if runner is not None and t is not None:
                runner.run(["systemctl", "disable", "--now", UNIT % t["iid"]], timeout=60)     # a service waiting (access)
            removed, left_users, reach = [], [], None
            if not keep_exits:
                reach = manage.users_off(n)                  # the names are of the record: before it changes
                if reach:
                    left_users = [e["name"] for e in n.get("exits") or [] if isinstance(e, dict) and e.get("name")]
                from .. import ops
                r = HOOKS.runner()
                for e in n.get("exits") or []:
                    if e.get("id"):
                        try:
                            ops.exit_del(r, e["id"])
                            removed.append(e["id"])
                        except KaskadError:
                            pass
            manual = None
            if reach in ("E_SSH_HOSTKEY", "E_SSH_CONNECT", "E_SSH_AUTH"):
                manual = manual_text(reach, left_users)     # no way in: unenroll would fail the same way
            elif n.get("enrolled") and os.path.exists(store.key_file(n["id"])):
                sess = kaskad_session(n)
                try:
                    d = agent_call(sess, "unenroll", [], b'{"confirm":"unenroll"}')
                    if not d["ok"]:
                        manual = manual_text("E_UNENROLL", left_users)
                    elif left_users:
                        manual = manual_text(None, left_users)
                except sshc.SshError as e:
                    manual = manual_text(e.code, left_users)
                except NodeError:
                    manual = manual_text("E_UNENROLL", left_users)
                finally:
                    sess.close()
            elif left_users:
                manual = manual_text(None, left_users)
            if t is not None:
                store.drop_task(t["iid"])
            store.drop_node(n["id"])
    log("deleted", node=n["id"], code=reach)
    return {"node": n["id"], "exits_removed": removed, "manual": manual, "purging": False}


def _purge(n, t, runner, working=False, marked=None):
    from . import manage
    if n.get("installed_by_kaskad") is False:
        raise KaskadError(tr("gw_nodes.err.purge_taken"), code=USAGE)
    if t is None or t.get("take") or not manage.managed(n):
        raise KaskadError(tr("gw_nodes.err.purge_no_way"), code=USAGE)
    with store.node_op(n["id"], manage._busy):
        n = store.must(store.load(), n["id"])
        t = store.load_task(n.get("iid") or "") if store.IID.match(n.get("iid") or "") else None
        if n.get("installed_by_kaskad") is False:
            raise KaskadError(tr("gw_nodes.err.purge_taken"), code=USAGE)
        if t is None or t.get("take") or not manage.managed(n):
            raise KaskadError(tr("gw_nodes.err.purge_no_way"), code=USAGE)
        working = t["step"] not in ("done", "failed") and n.get("state") in RUNNING
        if working and not _quiet(t, runner):
            raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))
        with _deleting(n["id"], marked):
            if working and not stalled(t, runner):
                raise ConflictError(tr("gw_nodes.err.busy", node=n["id"]))   # as in ``delete``: asked under the mark
            if runner is not None:
                runner.run(["systemctl", "disable", "--now", UNIT % t["iid"]], timeout=60)     # a service waiting (access)
            from .. import ops
            r = HOOKS.runner()
            removed = []
            for e in n.get("exits") or []:
                if e.get("id"):
                    try:
                        ops.exit_del(r, e["id"])
                        removed.append(e["id"])
                    except KaskadError:
                        pass
            store.update_node(n["id"], exits=[], state="purging", code=None, detail={}, reach=None)
            store.update_task(t["iid"], step="cleanup", started=True, enrolled_before=False, purge=True, code=None,
                              detail={}, halt=None, cleanup_code=None)
            log("purge", node=n["id"], iid=t["iid"])
    if runner is not None:
        try:
            service_start(runner, t["iid"])
        except NodeError:                            # «Проверить снова» starts it again
            store.update_node(n["id"], state="stuck", code="E_SERVICE", detail={})
            store.update_task(t["iid"], cleanup_code="E_SERVICE")
            raise
    else:
        run(t["iid"])
    return {"node": n["id"], "exits_removed": removed, "manual": None, "purging": True, "iid": t["iid"]}
