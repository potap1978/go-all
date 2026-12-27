"""Aeza API v2 transport and standalone root credential administration.

Schema: https://my.aeza.net/api/v2/docs (AccountResponseDto, ServicesListResponseDto).
Only a local operator can change profiles. No credentials in the queue or command line.
"""
import contextlib
from decimal import Decimal, ROUND_HALF_UP
import getpass
import io
import json
import os
from pathlib import Path
import re
import resource
import socket
import stat
import sys
import tempfile
import time
import warnings


ACTIONS = ("session_check", "services", "balance")
_ROUTES = {"session_check": "/api/v2/accounts/me", "balance": "/api/v2/accounts/me",
           "services": "/api/v2/services?limit=1"}
_PRODUCTS = "/api/v2/services/products?type=vps"
_SERVICES = "/api/v2/services?limit=50"
_OS = "/api/v2/services/operating-systems"
_BILLING_READ = ("/api/v2/account/payment-methods", "/api/v2/billing/payment-methods",
                 "/api/v2/billing/recurrent-payments/config")
_LIMITS = "/api/v2/services/limits"
_TERMS = ("hour", "half_day", "day", "week", "month", "quarter_year", "half_year", "year", "eternal")
_MAX_INTEGER = 2**53 - 1  # Exact JSON integers for the browser and provider.
_CURRENCY = re.compile(r"[A-Z]{3}")
_PRICE_PATH = re.compile(
    r"/api/v2/services/orders/price\?productId=[1-9][0-9]{0,14}&paymentTerm=(?:"
    + "|".join(_TERMS) + r")&termCount=([1-9][0-9]{0,15})")
_SERVICE_PATH = re.compile(r"/api/v2/services/[1-9][0-9]{0,14}(?:/networks/ipv4(?:/price)?|/prices)?")
_PAGE_PATH = re.compile(
    r"/api/v2/(?:services|domains(?:/[1-9][0-9]{0,14}/records)?)\?limit=50(?:&offset=[1-9][0-9]{0,4})?")
_ROOT = Path("/var/lib/kaskad-partner-keys")
_UID = 0
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")
_KEY = re.compile(rb"[!-~]{8,1024}")
_MAX_REPLY = 512 * 1024


class _Stop(Exception):
    pass


def _valid(account):
    return isinstance(account, str) and _NAME.fullmatch(account) and account != "review_guest"


def _directory(create=False):
    if os.geteuid() != _UID:
        raise _Stop("unavailable")
    directory = _ROOT / "aeza"
    for path in (_ROOT, directory):
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        st = path.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != _UID or stat.S_IMODE(st.st_mode) != 0o700:
            raise _Stop("blocked")
    return directory


def _regular(st):
    return (stat.S_ISREG(st.st_mode) and st.st_uid == _UID and st.st_nlink == 1
            and stat.S_IMODE(st.st_mode) == 0o600 and 8 <= st.st_size <= 1024)


def profiles():
    """Explicitly connected profiles. Inventory does not read keys or contact Aeza."""
    out = []
    try:
        for path in _directory().iterdir():
            if path.suffix == ".key" and _valid(path.stem) and _regular(path.lstat()):
                out.append({"provider": "aeza", "account_id": path.stem})
    except (OSError, _Stop):
        pass
    return sorted(out, key=lambda row: row["account_id"])


def _read(account):
    if not _valid(account):
        raise _Stop("blocked")
    try:
        path = _directory() / (account + ".key")
        if not _regular(path.lstat()):
            raise _Stop("blocked")
        fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise _Stop("login_required")
    with os.fdopen(fd, "rb") as f:
        if not _regular(os.fstat(fd)):
            raise _Stop("blocked")
        key = f.read(1025)
    if not _KEY.fullmatch(key):
        raise _Stop("blocked")
    return key


def _change(operation, account, stream):
    if operation not in ("connect", "disconnect") or not _valid(account) or os.geteuid() != _UID:
        raise _Stop("blocked")
    if operation == "connect":
        if stream.isatty():
            # Fail closed on terminals where hidden input is unavailable.
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                value = getpass.getpass("Aeza API key: ").encode("ascii")
        else:
            value = stream.read(1027)
            if value.endswith(b"\r\n"):
                value = value[:-2]
            elif value.endswith(b"\n"):
                value = value[:-1]
        if not _KEY.fullmatch(value):
            raise _Stop("blocked")
    try:
        directory = _directory(create=operation == "connect")
        path = directory / (account + ".key")
        if path.is_symlink() or path.exists() and not _regular(path.lstat()):
            raise _Stop("blocked")
        if operation == "disconnect":
            path.unlink()
            return "disconnected"
    except FileNotFoundError:
        if operation == "disconnect":
            return "disconnected"
        raise
    fd, name = tempfile.mkstemp(dir=str(directory))
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(fd, 0o600)
            f.write(value)
            f.flush()
            os.fsync(fd)
        os.replace(name, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name)
    return "connected"


def _connect():
    # The isolated CLI never imports K3. The service uses its existing pinned,
    # public-IP-only TLS transport, with no cookies, proxy or browser session.
    from . import browser
    try:
        return browser._connect(7, "aeza")
    except browser._Stop:
        raise _Stop("blocked")


def _fetch(action, key):
    if action not in _ROUTES:
        raise _Stop("blocked")
    return _get(_ROUTES[action], key)


def _unique_fields(pairs):
    # Refuse ambiguous currency, amount or resource IDs instead of taking the last value.
    result = dict(pairs)
    if len(result) != len(pairs):
        raise _Stop("layout_changed")
    return result


def _invalid_constant(_):
    raise _Stop("layout_changed")


def _headers(key):
    if not isinstance(key, bytes) or not _KEY.fullmatch(key):
        raise _Stop("blocked")
    return {"x-api-key": key, "Accept": "application/json", "Accept-Encoding": "identity"}


def _get(path, key):
    # Enforce the origin-form allowlist here as well as at each call site.
    # No URL, generic command endpoint or caller-supplied query can reach the transport.
    headers = _headers(key)
    price_path = _PRICE_PATH.fullmatch(path) if isinstance(path, str) else None
    if not isinstance(path, str) or not (
            path in _ROUTES.values() or path in (_PRODUCTS, _LIMITS, _OS) or path in _BILLING_READ
            or _PAGE_PATH.fullmatch(path)
            or (price_path and int(price_path[1]) <= _MAX_INTEGER) or _SERVICE_PATH.fullmatch(path)):
        raise _Stop("blocked")
    limit = 4 * 1024 * 1024 if path == _PRODUCTS or _PAGE_PATH.fullmatch(path) else _MAX_REPLY
    with contextlib.closing(_connect()) as conn:
        conn.request("GET", path, headers=headers)
        return _response(conn, limit)


def _order_body(product_id, count, name, term):
    # No arbitrary URLs, invoice methods, SSH keys, optional add-ons or renewal flags.
    if (type(product_id) is not int or not 0 < product_id < 10**15
            or type(count) is not int or not 1 <= count <= _MAX_INTEGER
            or not isinstance(name, str) or not re.fullmatch(r"k3-[a-f0-9]{16}", name)
            or term not in _TERMS):
        raise _Stop("blocked")
    return {"method": "balance", "orders": [
        {"productId": product_id, "count": count, "name": name, "term": term,
         "termCount": 1, "autoProlong": False, "parameters": {}}]}


def _post_order(key, product_id, count, name, term, *, exit_node=False):
    """Exactly one POST. Any network failure has an unknown financial outcome."""
    headers = _headers(key)
    headers["Content-Type"] = "application/json"
    order = _order_body(product_id, count, name, term)
    if exit_node:
        # Dedicated panel approval includes ongoing hourly charges and a fixed image.
        if exit_node is not True or count != 1 or term != "hour":
            raise _Stop("blocked")
        order["orders"][0].update(autoProlong=True, parameters={"os": "ubuntu_2404"})
    body = json.dumps(order, separators=(",", ":")).encode()
    with contextlib.closing(_connect()) as conn:
        conn.request("POST", "/api/v2/services/orders", body=body, headers=headers)
        return _response(conn, 4 * 1024 * 1024)


def _response(conn, limit, expected=200):
    deadline = getattr(conn, "_kaskad_deadline", None)
    if type(deadline) not in (int, float):
        deadline = time.monotonic() + 14.0
    resp = conn.getresponse()
    if resp.status in (401, 403):
        raise _Stop("login_required")
    if 300 <= resp.status < 400:
        raise _Stop("blocked")
    if resp.status != expected:
        raise _Stop("unavailable")
    if resp.headers.get_content_type() != "application/json":
        raise _Stop("layout_changed")
    fp = getattr(resp, "fp", None)
    use_stream = (
        isinstance(resp, io.BufferedIOBase) or isinstance(fp, io.BufferedIOBase)
        or isinstance(getattr(fp, "fp", None), io.BufferedIOBase)
    ) and callable(getattr(resp, "read1", None))
    if use_stream:
        chunks, total = [], 0
        read_fn = resp.read1
        while True:
            if time.monotonic() > deadline:
                raise socket.timeout("timed out")
            chunk = read_fn(min(65536, limit - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise _Stop("blocked")
            chunks.append(chunk)
        raw = b"".join(chunks)
    else:
        if time.monotonic() > deadline:
            raise socket.timeout("timed out")
        raw = resp.read(limit + 1)
        if len(raw) > limit:
            raise _Stop("blocked")
    try:
        return json.loads(raw, parse_float=Decimal, parse_constant=_invalid_constant,
                          object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        raise _Stop("layout_changed")


def _aggregate(action, data):
    if not isinstance(data, dict) or "error" in data:
        raise _Stop("layout_changed")
    out = {"ok": True, "available": True, "authenticated": True, "code": "ok"}
    if action == "services":
        items, total = data.get("items"), data.get("total")
        if (type(total) is not int or not 0 <= total <= 100000 or not isinstance(items, list)
                or len(items) != min(total, 1) or any(not isinstance(item, dict)
                or type(item.get("id")) is not int or item["id"] <= 0 for item in items)):
            raise _Stop("layout_changed")
        out["services_count"] = total
        return out
    if type(data.get("id")) is not int or data["id"] <= 0 or data.get("status") not in ("active", "blocked", "deactivated"):
        raise _Stop("layout_changed")
    if data["status"] != "active":
        raise _Stop("blocked")
    if action == "balance":
        amount, currency = data.get("balance"), data.get("currency")
        if (type(amount) not in (int, Decimal) or not isinstance(currency, str)
                or not _CURRENCY.fullmatch(currency)
                or not Decimal(amount).is_finite() or not -10**16 < amount < 10**16):
            raise _Stop("layout_changed")
        rounded = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if abs(rounded) >= 10**16:
            raise _Stop("layout_changed")
        out.update(balance=format(rounded, ".2f"), currency=currency)
    return out


def run(account_id, action, *, observe=None):
    def emit(step, code="pending"):
        if callable(observe):
            with contextlib.suppress(Exception):
                observe({"step": step, "engine": "api", "code": code,
                         "view": "profile" if step == "session" else ("services" if action == "services" else "dashboard")})

    try:
        if not _valid(account_id) or not isinstance(action, str) or action not in ACTIONS:
            raise _Stop("blocked")
        emit("session")
        key = _read(account_id)
        emit("request")
        data = _fetch(action, key)
        emit("inspect")
        result = _aggregate(action, data)
        emit("result", "ok")
        return result
    except _Stop as exc:
        code = exc.args[0]
    except (TimeoutError, socket.timeout):
        code = "timeout"
    except Exception:
        # Never expose client exceptions, response fragments, headers or key paths.
        code = "unavailable"
    emit("result", code)
    error = {"ok": False, "available": code != "unavailable", "code": code}
    if code == "login_required":
        error["authenticated"] = False
    return error


def _main(args):
    try:
        if len(args) != 2:
            raise _Stop("blocked")
        code = _change(args[0], args[1], sys.stdin.buffer)
    except _Stop as exc:
        code = exc.args[0]
    except Exception:
        code = "unavailable"
    success = code in ("connected", "disconnected")
    print(json.dumps({"ok": success, "code": code}))
    return 0 if success else 1


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    sys.exit(_main(sys.argv[1:]))
