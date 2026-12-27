"""DNS for an approved, paid Pro exit. Only create a vacant subdomain, never edit a zone."""
import contextlib
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time

from ..gw.nodes import flow
from ..site import dns
from . import browser, interactive


def _state(domain, host=None):
    if not flow.pilot_domain_ok(domain) or domain.count(".") < 2:
        raise browser._Stop("invalid")
    a = dns.query(domain, dns.A)
    aaaa = dns.query(domain, dns.AAAA)
    if a[0] == "fail" or aaaa[0] == "fail":
        raise browser._Stop("dns_unavailable")
    if a == aaaa == ("nxdomain", []):
        return "free"
    if host and a == ("ok", [host]) and aaaa == ("ok", []) and dns.query(domain, dns.CNAME) == ("ok", []):
        return "ready"
    # NODATA can mean an existing TXT, MX or a delegated name. No implicit takeover.
    raise browser._Stop("dns_conflict")


def preflight(domain):
    """Reject an occupied name before paying for a server."""
    _state(domain)


def _aeza(j, claim):
    from . import aeza, aeza_adapter, aeza_options as api
    domain, host = j["domain"], j["host"]
    label, parent = domain.split(".", 1)
    try:
        key, get, _ = aeza_adapter._account(j["account_id"])
        zone, rows = api._records(get, parent)
        if any(api._owner(row, parent) in (domain, "*." + parent) for row in rows):
            raise browser._Stop("dns_conflict")
        body = dict(type="A", name=label, content=api._ip(host), ttl=3600, isEnabled=True)
        path = "/api/v2/domains/%d/records" % zone
        aeza_adapter._enabled(j["account_id"])
        claim()
        reply = api._send(key, "POST", path, body, 201)
        api._verify_dns(dict(target=parent, domain=domain, ipv4=host), get, dict(zone=zone, ttl=3600),
                        reply, "POST", path)
    except aeza._Stop as exc:
        raise browser._Stop("dns_pending" if exc.args == ("not_available",) else "dns_unavailable") from None


def _source():
    # Only installed sources are executed. The untrusted label and address travel as JSON on stdin.
    return (b"__name__='dns_window'\n" + interactive._source() + b"\n" +
            Path(__file__).with_name("pilot_dns_browser.py").read_bytes() + b"\nmain()\n")


def _admin(j, claim):
    code = _source()
    cmd = interactive._worker_command(len(code), j["provider"], j["account_id"], workspace=True)
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          cwd="/", env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                          start_new_session=True) as proc:
        try:
            proc.stdin.write(code + json.dumps([j["domain"], j["host"]]).encode("ascii") + b"\n")
            proc.stdin.flush()
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout, selectors.EVENT_READ)
                if not sel.select(100):
                    raise browser._Stop("dns_unavailable")
                result = proc.stdout.readline(40)
                if result == b"conflict\n":
                    raise browser._Stop("dns_conflict")
                if result == b"exists\n":
                    return
                if result != b"ready\n":
                    raise browser._Stop("dns_unavailable")
                claim()
                proc.stdin.write(b"create\n")
                proc.stdin.flush()
                if not sel.select(50) or proc.stdout.readline(40) != b"created\n":
                    raise browser._Stop("dns_pending")
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    with contextlib.suppress(OSError):
                        proc.kill()
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    proc.wait(timeout=5)


def ensure(j, claim):
    domain, host = j["domain"], j["host"]
    if not flow.kik.v4_pub(host) or j.get("_dns_consent") != domain or j.get("mode") != "pro":
        raise browser._Stop("blocked")
    if _state(domain, host) == "ready":
        return
    if j.get("_dns_claimed"):
        raise browser._Stop("dns_pending")
    writer = _admin if j["provider"] == "adminvps" else _aeza if j["provider"] == "aeza" and j.get("api_exit") else None
    if not writer:
        raise browser._Stop("dns_pending")

    def guard():
        preflight(domain)
        claim()
    try:
        writer(j, guard)
    except browser._Stop:
        raise
    except Exception:
        raise browser._Stop("dns_unavailable") from None
    # Let the negative cache expire without keeping Chromium alive.
    deadline = time.monotonic() + 210
    while True:
        if _state(domain, host) == "ready":
            return
        if time.monotonic() >= deadline:
            raise browser._Stop("dns_pending")
        time.sleep(6)
