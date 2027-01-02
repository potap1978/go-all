"""WHMCS support pages in the isolated partner browser. No API credentials.

Only a ticket selected from the current account's list may be opened. Neither
the private ticket URLs nor the form and session tokens leave the worker.
"""
import contextlib
import datetime as dt
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import pwd
import re
import resource
import subprocess
import sys
from urllib.parse import urlencode
from urllib.request import Request

if __name__ != "__main__":
    from . import browser as b

_VIEW = re.compile(r"/?viewticket\.php\?tid=([a-zA-Z0-9-]{1,32})&c=([a-zA-Z0-9_-]{4,128})")
_LIST = "/supporttickets.php"
_ERRORS = ("layout_changed", "unavailable", "login_required", "captcha_required", "blocked", "busy",
           "unverified", "stale", "timeout", "invalid", "not_found", "unsupported")
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())


def _require(ok, code="layout_changed"):
    if not ok:
        raise ValueError(code)


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _timestamp(raw):
    value = " ".join(raw.split())
    # WHMCS emits the same day-first timestamp with different separators.
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4} .+", value):
        value = value.replace(".", "/")
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        for clock in (" %H:%M:%S", " %H:%M"):
            try:
                # The standard template prints the site's local time, without an offset.
                parsed = dt.datetime.strptime(value, fmt + clock)
                return int(parsed.replace(tzinfo=dt.timezone(dt.timedelta(hours=3))).timestamp())
            except ValueError:
                pass
    raise ValueError("layout_changed")


class _Page(HTMLParser):
    """Recognize only the WHMCS ticket table, conversation and matching reply form."""
    def __init__(self, body, provider, path):
        super().__init__()
        html = body.decode("utf-8")
        auth = b._Summary("session_check", provider)
        auth.feed(html)
        auth.close()
        _require(not auth.captcha, "captcha_required")
        _require(not auth.login, "login_required")
        _require(auth.logout)
        self.path = path
        self.tags = []
        self.table = self.row = self.reply = self.form = None
        self.has_table = self.has_body = False
        self.rows, self.links, self.messages, self.forms = [], {}, [], []
        self.feed(html)
        self.close()
        _require(not (self.row or self.reply or self.form))
        if path == _LIST:
            _require(self.has_table and self.has_body and not self.table)
        else:
            _require(self.messages)
            # WHMCS Six renders $descreplies newest first.
            self.messages.reverse()
            self.messages.sort(key=lambda x: x["created_at"])
            for i, msg in enumerate(self.messages):
                msg["id"] = _digest([i, msg])[:16]

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        depth = len(self.tags) + 1
        if tag not in _VOID:
            _require(depth <= 128)
            self.tags.append(tag)
        if self.path == _LIST:
            if tag == "table" and a.get("id") == "tableTicketsList":
                _require(not self.has_table)
                self.has_table, self.table = True, depth
            if self.table and tag == "tbody":
                self.has_body = True
            if self.table and tag == "tr" and "tbody" in self.tags:
                _require(self.row is None)
                self.row = {"depth": depth, "status": "", "subject": "", "unread": 0}
            r = self.row
            if r:
                if tag == "td" and "text-center" in classes:
                    r.update(capture=("time", depth), time="")
                if tag == "span" and "hidden" in classes and "time" in r:
                    r.update(capture=("stamp", depth), stamp="")
                if tag == "a" and _VIEW.fullmatch(a.get("href") or ""):
                    _require("link" not in r)
                    r["link"] = "/" + a["href"].lstrip("/")
                if tag == "span" and ("ticket-subject" in classes or "status" in classes):
                    r["capture"] = ("subject" if "ticket-subject" in classes else "status", depth)
                    if "ticket-subject" in classes:
                        r["unread"] = int("unread" in classes)
                    r["answered"] = "status-answered" in classes
                    r["closed"] = r.get("closed", False) or "status-closed" in classes
            return
        if self.reply:
            r = self.reply
            if tag == "div" and "date" in classes and not r.get("capture"):
                r["capture"] = ("date", depth)
            elif tag == "div" and "message" in classes and not r.get("body"):
                r["capture"], r["body"] = ("text", depth), True
            elif tag == "hr" or classes & {"rating", "rating-done", "attachments", "ticket-attachments"}:
                r.pop("capture", None)
            elif tag == "a" and (a.get("href") or "").startswith(("dl.php?", "/dl.php?")):
                r["files_count"] += 1
            elif tag == "br":
                self.handle_data("\n")
            return
        if tag == "div" and "ticket-reply" in classes:
            self.reply = {"author": "support" if "staff" in classes else "customer",
                          "date": "", "text": "", "depth": depth, "files_count": 0}
        if (tag == "form" and (a.get("method") or "").lower() == "post"
                and a.get("action") in (self.path + "&postreply=true", self.path[1:] + "&postreply=true")):
            _require(self.form is None)
            self.form = {"depth": depth}
        if self.form:
            if tag == "input" and a.get("type") == "hidden" and a.get("name") == "token":
                _require("token" not in self.form)
                self.form["token"] = a.get("value") or ""
            if tag == "textarea" and a.get("name") == "replymessage" and "disabled" not in a:
                self.form["reply"] = True

    def handle_data(self, data):
        row = self.row or self.reply
        if row and row.get("capture") and not {"script", "style"}.intersection(self.tags):
            row[row["capture"][0]] += data

    def handle_endtag(self, tag):
        if tag not in self.tags:
            return
        depth = len(self.tags) - self.tags[::-1].index(tag)
        row = self.row or self.reply
        if row and row.get("capture"):
            if row["capture"][1] >= depth:
                captured = row.pop("capture")
                if captured[0] == "stamp":
                    row["capture"] = ("time", depth - 1)
            elif tag in ("p", "li", "pre"):
                self.handle_data("\n")
        if self.row and depth == self.row["depth"] and tag == "tr":
            r, self.row = self.row, None
            link = r.get("link", "")
            match = _VIEW.fullmatch(link)
            subject = " ".join(r["subject"].split())
            state = r["status"].strip().lower()
            _require(match and subject and state and match[1] not in self.links)
            self.links[match[1]] = link
            closed = r.get("closed") or state in ("closed", "закрыт", "закрыто")  # i18n: skip — provider text
            if state in ("answered", "отвечен", "получен ответ"):  # i18n: skip — WHMCS
                r["answered"] = True
            updated = None
            for stamp in (r.get("stamp", ""), r.get("time", "")):
                if stamp:
                    with contextlib.suppress(ValueError):
                        updated = _timestamp(stamp)
                        break
            self.rows.append(dict(id=match[1], subject=subject, status="closed" if closed else "open",
                                  updated_at=updated, unread=r["unread"], support_reply=bool(r.get("answered"))))
        if self.table == depth and tag == "table":
            self.table = None
        if self.reply and depth == self.reply["depth"] and tag == "div":
            r, self.reply = self.reply, None
            _require(r.get("body") and (r["text"].strip() or r["files_count"]))
            self.messages.append(dict(text=r["text"].strip(), author=r["author"],
                                      files_count=r["files_count"], created_at=_timestamp(r["date"])))
        if self.form and depth == self.form["depth"] and tag == "form":
            self.forms.append(self.form)
            self.form = None
        del self.tags[depth - 1:]

    def token(self):
        if len(self.forms) == 1 and self.forms[0].get("reply"):
            value = self.forms[0].get("token", "")
            if re.fullmatch(r"[a-zA-Z0-9_-]{16,256}", value):
                return value
        return None


def _fetch(gate, path, fields=None):
    # Do not follow links, subresources, redirects or custom form actions from HTML.
    _require(path == _LIST or _VIEW.fullmatch(path), "blocked")
    url = gate.origin + path
    headers = {"Accept-Encoding": "identity", "Accept": "text/html"}
    cookie = Request(url)
    gate.cookies.add_cookie_header(cookie)
    _require(cookie.has_header("Cookie"), "login_required")
    headers["Cookie"] = cookie.get_header("Cookie")
    body = None
    if fields is not None:
        _require(path != _LIST and set(fields) == {"token", "replymessage", "save"}, "blocked")
        headers.update({"Origin": gate.origin, "Referer": url, "Content-Type": "application/x-www-form-urlencoded"})
        path += "&postreply=true"
        body = urlencode(fields).encode("ascii")
    with contextlib.closing(b._connect(8, gate.provider)) as conn:
        conn.request("GET" if body is None else "POST", path, body, headers)
        response = conn.getresponse()
        gate.cookies.extract_cookies(response, cookie)
        if fields is not None:
            _require(response.status in (200, 302, 303), "unverified")
            return None
        loc = response.getheader("Location", "")
        if response.status in (401, 403) or (300 <= response.status < 400 and
                loc in ("/login", "login", "login.php", "/login.php", gate.origin + "/login")):
            raise ValueError("login_required")
        _require(response.status == 200 and response.headers.get_content_type() == "text/html")
        data = response.read(2097153)
        _require(len(data) <= 2097152)
        return _Page(data, gate.provider, path)


def _identity(gate):
    # Keep a normal cookie expiry renewal separate from login as a different user.
    identity = sorted((c.name, c.value) for c in gate.cookies if gate.portable(c))
    _require(identity, "login_required")
    return _digest([gate.provider, gate.profile.name, identity])


def _operation(gate, req):
    owner = _identity(gate)
    op = req["op"]
    if op == "probe":
        return owner
    _require(req.get("owner") == owner, "stale")
    index = _fetch(gate, _LIST)
    if op == "list":
        return index.rows
    tid = req["ticket_id"]
    _require(tid in index.links, "not_found")
    path = index.links[tid]
    item = next(r for r in index.rows if r["id"] == tid)
    page = _fetch(gate, path)
    item["updated_at"] = page.messages[-1]["created_at"]
    thread = dict(ticket=item, messages=page.messages, can_reply=bool(page.token() and item["status"] == "open"))
    if op == "read":
        return thread
    _require(owner == _identity(gate), "stale")
    text = req["text"]
    _require(op == "send" and isinstance(text, str) and 3 <= len(text) <= 4096 and text.strip(), "invalid")
    _require(thread["can_reply"] and _digest([item["subject"], page.messages]) == req.get("snapshot"), "stale")
    try:
        _fetch(gate, path, {"token": page.token(), "replymessage": text, "save": "1"})
        updated = _fetch(gate, path).messages
        last = updated[-1]
        _require(updated[:-1] == page.messages and last["author"] == "customer"
                 and last["text"] == text.strip().replace("\r\n", "\n"), "unverified")
        return last
    except Exception:
        raise ValueError("unverified") from None


def _work(req):
    provider, account = req["provider"], req["account"]
    _require(os.geteuid() != 0 and provider in ("adminvps", "cloudvps") and account != "review_guest", "blocked")
    b._checked(provider, account, "session_check")
    home = pwd.getpwuid(os.geteuid()).pw_dir
    with b._locked(home, provider, account) as profile:
        gate = b._Gate(profile, "session_check", provider)
        _require(gate.verified(account), "login_required")
        try:
            result = _operation(gate, req)
            if req["op"] != "probe":
                gate._save()
                gate.mark_verified(account)
            return result
        except ValueError as exc:
            if exc.args and exc.args[0] == "login_required":
                gate.clear_verified()
            raise


def _rpc(**req):
    # stdin carries the trusted worker code followed by data. No ticket text
    # in arguments, environment, error strings, logs or temporary files.
    prefix = ("import types\nb=types.ModuleType('partner_browser')\nexec(%r,b.__dict__)\n" %
              Path(b.__file__).read_bytes()).encode()
    src = prefix + Path(__file__).read_bytes()
    failure = "unverified" if req["op"] == "send" else "unavailable"
    try:
        cmd = b._command()[:-1] + ["-c", "import sys;exec(sys.stdin.buffer.read(%d))" % len(src)]
        proc = subprocess.run(cmd, cwd="/", env={"LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"},
                              input=src + json.dumps(req).encode(), timeout=40, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=True)
        if proc.returncode or len(proc.stdout) > 2097152:
            raise ValueError
        doc = json.loads(proc.stdout)
        if "data" in doc:
            return doc["data"]
        failure = doc["code"] if doc["code"] in _ERRORS else failure
    except Exception:
        pass
    raise ValueError(failure)


class _Profile:
    def __init__(self, provider, account):
        self.profile = dict(provider=provider, account=account)
        self.owner_id = _rpc(op="probe", **self.profile)
        self.snapshot = None

    def list_tickets(self):
        return _rpc(op="list", owner=self.owner_id, **self.profile)

    def read_ticket(self, ticket_id):
        thread = _rpc(op="read", owner=self.owner_id, ticket_id=ticket_id, **self.profile)
        self.snapshot = (ticket_id, _digest([thread["ticket"]["subject"], thread["messages"]]))
        return thread

    def send_reply(self, ticket_id, text):
        snapshot, self.snapshot = self.snapshot, None
        _require(snapshot and snapshot[0] == ticket_id, "stale")
        return _rpc(op="send", owner=self.owner_id, ticket_id=ticket_id, text=text,
                    snapshot=snapshot[1], **self.profile)


@contextlib.contextmanager
def open_profile(provider, account_id):
    _require(provider in ("adminvps", "cloudvps"), "unsupported")
    yield _Profile(provider, account_id)


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        print(json.dumps({"data": _work(json.load(sys.stdin.buffer))}))
    except Exception as error:
        reason = error.args[0] if error.args else None
        print(json.dumps({"code": reason if reason in _ERRORS else "unavailable"}))
