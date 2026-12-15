"""Minimal Aeza v2 support client. No read receipt, attachment, tip, archive or arbitrary API method."""
import contextlib
import datetime
import json
import re
import secrets

from . import aeza

_BASE = "/api/v2/support/tickets"
_STATES = ("open", "solved", "closed")


def _check(ok):
    if not ok:
        raise aeza._Stop("layout_changed")


def _number(value):
    _check(type(value) is int and 1 <= value <= aeza._MAX_INTEGER)
    return str(value)


def valid_id(value):
    return isinstance(value, str) and bool(re.fullmatch("[1-9][0-9]{0,15}", value)) and int(value) <= aeza._MAX_INTEGER


def _time(value):
    _check(isinstance(value, str))
    try:
        stamp = datetime.datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        _check(stamp.tzinfo is not None)
        return int(stamp.timestamp())
    except (ValueError, OverflowError, OSError):
        raise aeza._Stop("layout_changed") from None


def _message(item):
    _check(isinstance(item, dict) and item.get("role") in ("client", "support"))
    _check(isinstance(item.get("body"), str) and isinstance(item.get("files"), list))
    author = item.get("author")
    _check(isinstance(author, dict) and isinstance(author.get("name"), str))
    sender = _number(author["id"]) if "id" in author else None
    _check(all(isinstance(f, dict) for f in item["files"]))
    # Bind the reviewed authorship and attachments, ignoring expiring links and avatar URLs.
    guard = (sender, author["name"], [_number(f.get("id")) for f in item["files"]])
    return dict(id=_number(item.get("id")), text=item["body"], created_at=_time(item.get("createdAt")),
                author="support" if item["role"] == "support" else "customer", files_count=len(item["files"]),
                guard=guard)


def _summary(item, status):
    _check(isinstance(item, dict) and status in _STATES)
    return dict(id=_number(item.get("id")), subject=item.get("name"), status=status, updated_at=None)


class _Profile:
    def __init__(self, account_id):
        self._account_id = account_id
        self._key = aeza._read(account_id)
        account = aeza._get(aeza._ROUTES["session_check"], self._key)
        aeza._aggregate("session_check", account)
        self.owner_id = _number(account.get("id"))

    def _request(self, ticket_id=None, *, messages=False, text=None):
        path = _BASE
        if ticket_id is not None:
            if not valid_id(ticket_id):
                raise aeza._Stop("invalid")
            path += "/" + ticket_id
            if messages:
                path += "/messages"
        if not secrets.compare_digest(self._key, aeza._read(self._account_id)):
            raise aeza._Stop("stale")
        headers = aeza._headers(self._key)
        body = None
        if text is not None:
            if not ticket_id or not messages:
                raise aeza._Stop("blocked")
            headers["Content-Type"] = "application/json"
            body = json.dumps({"body": text}, ensure_ascii=False).encode("utf-8")
        with contextlib.closing(aeza._connect()) as conn:
            conn.request("GET" if body is None else "POST", path, headers=headers, body=body)
            doc = aeza._response(conn, 4 * 1024 * 1024, expected=200 if body is None else 201)
        _check(isinstance(doc, dict) and "error" not in doc)
        return doc

    def list_tickets(self):
        doc = self._request()
        items = []
        # The optional gpt field is a separate AI conversation, never a support thread.
        for status in _STATES:
            _check(isinstance(doc.get(status), list))
            for row in doc[status]:
                ticket = _summary(row, status)
                ticket["unread"] = row.get("unreadCount")
                items.append(ticket)
        return items

    def read_ticket(self, ticket_id):
        info = self._request(ticket_id)
        ticket = _summary(info, info.get("status"))
        _check(ticket["id"] == ticket_id)
        doc = self._request(ticket_id, messages=True)
        _check(isinstance(doc.get("items"), list) and type(doc.get("total")) is int
               and len(doc["items"]) <= doc["total"])
        return dict(ticket=ticket, messages=[_message(item) for item in doc["items"]],
                    can_reply=ticket["status"] == "open", truncated=len(doc["items"]) != doc["total"])

    def send_reply(self, ticket_id, text):
        return _message(self._request(ticket_id, messages=True, text=text))


@contextlib.contextmanager
def open_profile(provider, account_id):
    if provider != "aeza":
        raise aeza._Stop("unsupported")
    yield _Profile(account_id)
