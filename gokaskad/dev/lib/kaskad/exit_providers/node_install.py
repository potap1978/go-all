"""Private continuation of one *already approved, paid and verified new* VPS order.

The order worker verifies ownership, the receipt → service → address binding, one-shot
claim and consent to the selected product’s terms before calling this module. Never expose
this function as an endpoint or a free-form AI tool. No billing or account data enters
the node installer. Only a trusted provider fingerprint or explicit human comparison
can release the password to the ordinary, pinned SSH session.
"""

import ipaddress
import re
import time

from .. import state, sysrun
from ..errors import ConflictError
from ..gw import exits as pool, xray
from ..gw.probe import fetch
from ..gw.nodes import flow, sshc, store

_FP = re.compile(r"SHA256:[A-Za-z0-9+/]{43}")
_ERRORS = {
    "E_DNS_MISMATCH": "dns_mismatch", "E_DNS_NO_RECORD": "dns_mismatch",
    "E_SSH_HOSTKEY": "host_key_mismatch", "E_SSH_CONNECT": "ssh_failed", "E_SSH_AUTH": "ssh_failed",
    "E_MEM_LOW": "node_memory", "E_NODE_PRESENT": "conflict", "E_PRODUCT_PRESENT": "conflict", "E_PORT_BUSY": "conflict",
}


def _result(code, nid="", count=0, traffic=False, installed=False, protected=False):
    return {"ok": code == "linked", "code": code, "node_id": nid, "exits_count": count,
            "traffic_ok": traffic, "goinstall_ok": installed, "shield_ok": protected}


def _wipe(secret):
    if type(secret) is bytearray:
        secret[:] = b"\0" * len(secret)


class _Fresh(flow.Ui):
    def __init__(self, secret, fp, observe):
        self.secret = secret
        self.fp = fp
        self.observe = observe
        self.verified = False

    def seen(self, kind, data):
        if kind == "hostkey":
            if self.fp != data.get("fp"):
                raise flow.NodeError("E_SSH_HOSTKEY")
            self.verified = True
        elif kind == "setup":
            self.observe("install")
        else:
            raise ConflictError("conflict")

    def choose(self, *args, **kwargs):
        # In particular: no retake, existing products, terms prompts or implicit defaults.
        raise ConflictError("conflict")

    def password(self, prompt):
        if not self.verified:
            raise ConflictError("conflict")
        self.verified = False
        try:
            return self.secret.decode("utf-8")
        finally:
            _wipe(self.secret)

    def what(self, opts, info):
        fixed = (("tcp", 80), ("tcp", 443), ("tcp", 62789)) if opts.get("products") == ["govless"] else (("udp", 443),)
        if opts.get("domain") and opts.get("products") == ["goamnezia"]:
            fixed += (("tcp", 80), ("tcp", 443), ("tcp", 1985))
        if (info.get("who") != {"node": "none", "nid": None, "user": "none"}
                or any(info["products"].values()) or info["reserved"]
                or info["ufw"]["active"] or info["ufw"]["limit22"]
                or not info.get("conflicts") or flow.conflict_warnings(info["conflicts"])
                or not flow.busy_ports(info).keys().isdisjoint(fixed)
                or not any(a["family"] == 4 and a["addr"] == opts["host"] for a in info["addrs"])):
            raise ConflictError("conflict")
        return False


def reality_leg(leg, host):
    """The pool row must describe a Reality outbound to this VPS, not a different proxy or TLS."""
    outbound = leg.get("outbound") or {}
    stream = outbound.get("streamSettings") or {}
    return (not leg.get("dup_of") and pool.is_xray(leg) and pool.proto_of(leg) == "vless"
            and outbound.get("protocol") == "vless" and stream.get("security") == "reality"
            and stream.get("network") in ("raw", "tcp") and pool.outbound_server(outbound) == (host, 443))


def _socks_bound(leg, port, host, domain):
    """Reject an old Xray configuration after an exit was moved to another pool index."""
    cfg = xray._read_config(xray.config_path()) or {}
    tag = xray.probe_tag(leg["id"])
    local = [e for e in cfg.get("inbounds", []) if e.get("port") == port and e.get("listen") == "127.0.0.1"]
    if len(local) != 1 or local[0].get("protocol") != "socks" or local[0].get("tag") != tag:
        return False
    active = [o for o in cfg.get("outbounds", []) if o.get("tag") == leg["tag"]]
    if (len(active) != 1 or active[0].get("protocol") != "vless"
            or xray.adapt_outbound(active[0], flat=False).get("settings")
            != xray.adapt_outbound(leg["outbound"], flat=False).get("settings")
            or (domain and not flow.pilot_tls_ok(active[0], host, domain))
            or (not domain and (active[0].get("streamSettings") or {}).get("security") != "reality")):
        return False
    routes = [r for r in cfg.get("routing", {}).get("rules", []) if tag in r.get("inboundTag", [])
              and r.get("outboundTag") != "block"]
    return len(routes) == 1 and routes[0].get("outboundTag") == leg["tag"] == pool.tag(leg["id"])


def probe_leg(leg, host, product, domain=""):
    """Only the given pool row, with no direct or default-route fallback."""
    if domain != "" and not (flow.pilot_dns_ok(domain, host) and flow.pilot_certificate_ok(domain, host)):
        return False
    if leg.get("dup_of") or leg.get("role", "abroad") != "abroad":
        return False
    if product == "goamnezia":
        endpoints = (host, host + ":443") + ((domain, domain + ":443") if domain else ())
        mark = leg.get("mark")
        if (leg.get("kind") != "awg" or not pool.is_leg_mark(mark)
                or ("index" in leg and mark != pool.AWG_MARK_BASE + leg["index"])
                or (("host" in leg or domain) and leg.get("host") not in endpoints)):
            return False
        rtt = pool.http_probe([mark], url=pool.primary_probe_url(), timeout=5).get(mark)
        return type(rtt) in (int, float) and rtt >= 0
    if product != "govless" or not pool.is_xray(leg) or pool.proto_of(leg) != "vless":
        return False
    if domain:
        if not flow.pilot_tls_ok(leg.get("outbound"), host, domain):
            return False
    elif not reality_leg(leg, host):
        return False
    via = fetch.via_of(leg)
    if not via or via.kind != "xray" or not _socks_bound(leg, via.port, host, domain):
        return False
    guard = fetch.guard_for(state.load(), sysrun.default_runner(), [leg])
    urls = pool.get_probe_targets().get("targets") or ()
    url = next((u for u in urls if isinstance(u, str) and u.startswith("https://")),
               "https://www.gstatic.com/generate_204")
    reply = fetch.safe_get(url, via, fetch.limits(max_mb=.01, max_s=2), guard=guard,
                           deadline=time.monotonic() + 8)
    return 200 <= reply["status"] < 300 and reply["rx"] > 0


def _pin(host, port, fp, product, domain):
    pin = dict(host=host, port=port, fp=fp, product=product)
    if domain:
        pin["domain"] = domain
    return pin


def _matches(node, pin):
    return (flow.pilot_product_ok(node.get("products"), pin)
            and pin == _pin(node["host"], node["port"], node["fp"], pin["product"], pin.get("domain")))


def probe_node(nid, host):
    """Read-only repeat check of the one installed IPv4 exit. Never SSH or reinstall."""
    try:
        if not isinstance(nid, str) or not store.NID.fullmatch(nid) or type(host) is not str:
            return False
        ip = ipaddress.IPv4Address(host)
        if str(ip) != host or not ip.is_global or ip.is_multicast or ip.is_reserved:
            return False
        node = store.get(store.load(), nid)
        if (not node or node["id"] != nid or node.get("host") != host or node.get("addr4") != host
                or node.get("bound") is not True or node.get("enrolled") is not True
                or node.get("state") not in ("ready", "leg_down")):
            return False
        products, legs = node["products"], node["exits"]
        task = store.load_task(node["iid"])
        if (not task or task.get("nid") != nid or task.get("iid") != node["iid"] or legs != task.get("exits")
                or not _matches(node, task.get("pilot")) or len(legs) != 1):
            return False
        product = products[0]["id"]
        if (legs[0].get("kind") != {"goamnezia": "awg", "govless": "vless"}.get(product)
                or legs[0].get("family") != 4 or legs[0].get("addr", host) != host or not legs[0].get("id")):
            return False
        found = [e for e in pool.pool() if e["id"] == legs[0]["id"]]
        domain = task["pilot"].get("domain", "")
        if len(found) != 1 or not found[0].get("host") or not probe_leg(found[0], host, product, domain):
            return False
        current = store.get(store.load(), nid)
        return bool(current and current.get("bound") is True and current.get("host") == host
                    and current.get("iid") == node.get("iid") and current.get("exits") == legs
                    and _matches(current, task["pilot"]))
    except Exception:
        return False


def _verify(node, task, *, initial):
    nid, host = node["id"], node["host"]
    exits = node.get("exits") or []
    product = (task.get("pilot") or {}).get("product")
    kind = {"goamnezia": "awg", "govless": "vless"}.get(product)
    if (not kind or not _matches(node, task.get("pilot"))
            or task.get("nid") != nid or task.get("iid") != node["iid"] or node.get("addr4") != host
            or task.get("step") not in ("access", "access-show", "ack", "done") or flow.halted(task)
            or node.get("bound") is not True or node.get("enrolled") is not True
            or node.get("state") not in ("ready", "leg_down")
            or task.get("tag_used") is not True or task.get("plan") != 1
            or len(exits) != 1 or exits != task.get("exits")
            or not exits[0].get("id") or exits[0].get("family") != 4 or exits[0].get("kind") != kind
            or exits[0].get("addr", host) != host):
        return _result("link_failed", nid)
    try:
        sess = flow.kaskad_session(node)
        try:
            installed, protected = flow.pilot_protection(sess, task)
        finally:
            sess.close()
    except Exception:
        installed = protected = False
    try:
        traffic = (not initial or (node["state"] == "ready" and task.get("legs_ok") is True))
        traffic = traffic and flow.check_legs(exits) and probe_node(nid, host)
    except Exception:
        traffic = False
    code = "protection_failed" if not protected else "linked" if traffic else "check_failed"
    return _result(code, nid, int(code == "linked"), traffic, installed, protected)


def recheck(nid, host):
    """Only a still-bound pilot installation, using its existing pinned kaskad session."""
    try:
        ip = ipaddress.IPv4Address(host)
        if str(ip) != host or not ip.is_global or ip.is_multicast or ip.is_reserved or not store.NID.fullmatch(nid):
            return _result("invalid_target")
        node = store.get(store.load(), nid)
        if not node or node["host"] != host or node["id"] != nid or not store.IID.fullmatch(node["iid"]):
            return _result("link_failed")
        task = store.load_task(node["iid"])
        if task and task.get("step") == "exits" and task.get("halt") in ("E_SHIELD_FAILED", "E_DNS_MISMATCH", "E_TLS_UNVERIFIED"):
            return _resume_protected(node, task)
        return _verify(node, task, initial=False)
    except Exception:
        return _result("link_failed")


def _resume_protected(node, task):
    """Continue only the stopped pre-publication check on this exact installation."""
    nid, iid = node["id"], node["iid"]
    product = (task.get("pilot") or {}).get("product")
    pin = task.get("pilot")
    if (not _matches(node, pin) or task["nid"] != nid or task["iid"] != iid
            or task.get("tag_used") is not True or node.get("addr4") != pin["host"]
            or not node.get("enrolled") or not node.get("bound") or node["state"] != "check_again"
            or task.get("purge") or task.get("cleanup_code") or task.get("exits")):
        return _result("link_failed", nid)
    domain = pin.get("domain", "")
    if domain and not flow.pilot_dns_ok(domain, pin["host"]):
        return _result("dns_mismatch", nid)
    stopped = task["halt"]
    with store.locked():
        if store.load_task(iid) != task or store.get(store.load(), nid) != node:
            return _result("protection_failed", nid)
        task["halt"] = None
        store.save_task(task)
    try:
        flow.service_start(sysrun.default_runner(), iid)
    except Exception:
        with store.locked():
            if store.load_task(iid) == task:
                task["halt"] = stopped
                store.save_task(task)
        return _result("protection_failed", nid)
    return _wait(nid, iid, node["host"], node["port"], node["fp"], lambda step: None, product, domain)


def _wait(nid, iid, host, port, fp, observe, product="goamnezia", domain=""):
    """Follow the systemd job, leaving the ordinary access/ack window to the owner."""
    deadline = time.monotonic() + flow.WAIT_TOTAL
    binding = False
    while time.monotonic() < deadline:
        task = store.load_task(iid)
        node = store.get(store.load(), nid)
        if (not task or not node or task.get("nid") != nid or node.get("iid") != iid
                or node.get("id") != nid or node.get("host") != host or node.get("addr4") != host
                or node.get("port") != port or node.get("fp") != fp):
            return _result("link_failed")
        step = task.get("step")
        if task.get("pilot") != _pin(host, port, fp, product, domain):
            return _result("link_failed", nid)
        if step == "exits" and task.get("halt") == "E_DNS_MISMATCH":
            return _result("dns_mismatch", nid)
        if step == "exits" and task.get("halt") == "E_TLS_UNVERIFIED":
            return _result("check_failed", nid)
        if step == "exits" and task.get("halt") == "E_SHIELD_FAILED":
            return _result("protection_failed", nid, installed=task.get("installer_verified") is True)
        if flow.halted(task) or step in ("cleanup", "failed"):
            return _result("install_failed", nid)
        if not binding and step in ("bind", "exits", "access", "access-show", "ack", "done"):
            binding = True
            observe("bind")
        if step in ("access", "access-show", "ack", "done"):
            observe("check")
            return _verify(node, task, initial=True)
        time.sleep(flow.POLL)
    return _result("timeout", nid)


def install(host, password, observe, *, port=22, host_key="", trust=None, product="goamnezia", domain=""):
    """Only the pre-authentication public key check may wait for initial boot."""
    try:
        if type(product) is not str or product not in ("goamnezia", "govless"):
            return _result("invalid_target")
        if type(host) is not str or type(port) is not int or not 0 < port <= 65535:
            return _result("invalid_target")
        try:
            ip = ipaddress.IPv4Address(host)
        except ValueError:
            return _result("invalid_target")
        if str(ip) != host or not ip.is_global or ip.is_multicast or ip.is_reserved:
            return _result("invalid_target")
        if domain != "" and not flow.pilot_domain_ok(domain):
            return _result("invalid_target")
        if (type(password) is not bytearray or not 0 < len(password) <= 1024
                or any(c in password for c in (0, 10, 13))):
            return _result("credentials_required")
        if any(host in (n.get("host"), n.get("addr4")) for n in store.load()["nodes"]):
            return _result("conflict")
        if domain and not flow.pilot_dns_ok(domain, host):
            return _result("dns_mismatch")
        observe("ssh")
        if host_key == "" and callable(trust):
            # No store or queue lock held. flow.add scans again and pins this exact key.
            # "Active" at the provider can precede sshd readiness. Repeat only
            # the public handshake, never an authentication or an installation.
            for attempt in range(5):
                try:
                    host_key = sshc.scan(host, port)["fp"]
                    break
                except sshc.SshError as exc:
                    if exc.code != "E_SSH_CONNECT" or attempt == 4:
                        raise
                    time.sleep(20)
                    if any(host in (n.get("host"), n.get("addr4")) for n in store.load()["nodes"]):
                        return _result("conflict")
                    observe("ssh")
            if not _FP.fullmatch(host_key) or trust(host, host_key) is not True:
                return _result("host_key_required")
        if type(host_key) is not str or not _FP.fullmatch(host_key):
            return _result("host_key_required")
        opts = dict(host=host, port=port, auth="password", fingerprint=host_key, new_only=True,
                    products=[product], shield={"scan": True, "vk": True}, families=[4], addr6="none",
                    auto_compat=False, yes=True, accept_terms=True, by="panel")
        mode = "pro" if domain else "lite"
        if domain:
            opts["domain"] = domain
        if product == "govless":
            opts.update(gv_mode=mode, gv_transport="tcp", gv_sni=None if domain else "auto")
        else:
            opts.update(ga_mode=mode)
        added = flow.add(opts, _Fresh(password, host_key, observe), runner=sysrun.default_runner(), follow=False)
        nid, iid = added["node"], added["iid"]
        if not store.NID.fullmatch(nid) or not store.IID.fullmatch(iid) or added.get("taken"):
            return _result("link_failed")
        return _wait(nid, iid, host, port, host_key, observe, product, domain)
    except ConflictError:
        return _result("conflict")
    except (sshc.SshError, flow.NodeError) as exc:
        return _result(_ERRORS.get(getattr(exc, "ncode", exc.code), "install_failed"))
    except Exception:
        # Neither SSH errors nor callback exceptions belong in public jobs or logs.
        return _result("install_failed")
    finally:
        _wipe(password)
