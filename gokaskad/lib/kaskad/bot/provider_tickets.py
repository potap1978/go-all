"""Private support inbox. Callbacks carry random handles, never account data or reply proofs."""

import secrets
import threading
import time

from ..exit_providers import sessions, tickets
from ..i18n import tr
from .handlers_ai import _ctx_lang, _provider_admin, _provider_text
from .telegram import h, inline


_LOCK = threading.Lock()
_HANDLES = {}


def _keep(ctx, op, params, *, message_id, token=None):
    token = token or secrets.token_hex(12)
    now = time.monotonic()
    with _LOCK:
        for key, (deadline, chat, _, action, _) in list(_HANDLES.items()):
            if deadline <= now or (chat == ctx.chat_id and op == action and op in ("input", "confirm")):
                del _HANDLES[key]
        if len(_HANDLES) >= 1024:
            _HANDLES.pop(next(iter(_HANDLES)))
        _HANDLES[token] = (now + 300, ctx.chat_id, message_id, op, params)
    return token


def _take(ctx, token):
    """Consume the entire keyboard together, including the sibling Send/Cancel button."""
    with _LOCK:
        row = _HANDLES.get(token)
        if not row or row[1:3] != (ctx.chat_id, ctx.message_id):
            return None
        for key, item in list(_HANDLES.items()):
            if item[1:3] == row[1:3]:
                del _HANDLES[key]
    return row[3:] if row[0] > time.monotonic() else None


def _button(ctx, label, op, **params):
    return (label, "prov:ticket:" + _keep(ctx, op, params, message_id=ctx.message_id))


def _back(lang):
    return [(_provider_text(lang, "tickets"), "prov:tickets"), (_provider_text(lang, "back"), "prov:list:0")]


def _notice(ctx, key):
    lang = _ctx_lang(ctx)
    return ctx.reply(_provider_text(lang, key), markup=inline([_back(lang)]), preview=False)


def _error(ctx, code):
    key = {
        "expired": "ticket_stale", "stale": "ticket_stale", "unverified": "ticket_uncertain",
        "invalid": "ticket_invalid", "blocked": "ticket_blocked", "disabled": "ticket_disabled",
        "login_required": "ticket_login", "captcha_required": "captcha_required",
        "unsupported": "ticket_unavailable", "layout_changed": "ticket_unavailable",
    }.get(code, "ticket_failed")
    return _notice(ctx, key)


def _profiles():
    return [(row["provider"], row["account_id"]) for row in sessions.list_status()
            if row.get("enabled") and row.get("account_id") != "review_guest"
            and sessions.valid_profile(row.get("provider"), row.get("account_id"))
            and tickets.capabilities(row["provider"])["list"]]


def _accounts(ctx, page=0):
    lang, items = _ctx_lang(ctx), _profiles()
    rows = [[_button(ctx, p + " · " + account, "list", provider=p, account_id=account, page=1)]
            for p, account in items[page * 8:page * 8 + 8]]
    nav = []
    if page:
        nav.append(_button(ctx, "‹", "accounts", page=page - 1))
    if len(items) > page * 8 + 8:
        nav.append(_button(ctx, "›", "accounts", page=page + 1))
    if nav:
        rows.append(nav)
    rows.append([(_provider_text(lang, "back"), "prov:list:0")])
    return ctx.reply(_provider_text(lang, "ticket_profiles" if items else "ticket_empty_profiles"),
                     markup=inline(rows), preview=False)


def _list(ctx, provider, account_id, page):
    lang = _ctx_lang(ctx)
    result = tickets.list_tickets(provider, account_id, page=page)
    if not result.get("ok"):
        return _error(ctx, result.get("code"))
    profile = dict(provider=provider, account_id=account_id)
    rows = []
    for row in result["items"]:
        status = _provider_text(lang, "ticket_" + row["status"])
        line = "%s#%s · %s · %s" % ("● " if row["unread"] else "", row["id"], status,
                                     " ".join(row["subject"].split())[:48])
        rows.append([_button(ctx, line, "read", **profile, ticket_id=row["id"], page=page)])
    title = _provider_text(lang, "ticket_index" if rows else "ticket_empty", provider=h(provider), account=h(account_id))
    if rows and provider != "aeza":
        title += "\n" + _provider_text(lang, "ticket_mark")
    nav = []
    if page > 1:
        nav.append(_button(ctx, "‹", "list", **profile, page=page - 1))
    nav.append(_button(ctx, _provider_text(lang, "refresh"), "list", **profile, page=page))
    if result.get("next_page"):
        nav.append(_button(ctx, "›", "list", **profile, page=result["next_page"]))
    return ctx.reply(title, markup=inline(rows + [nav, _back(lang)]), preview=False)


def _pieces(text, budget=2900):
    # fit() counts HTML source, Telegram also counts UTF-16 units. Never cut an entity or a character.
    piece, size = [], 0
    for char in text:
        escaped = h(char)
        width = max(len(escaped), 2 if ord(char) > 65535 else 1)
        if size + width > budget:
            yield "".join(piece)
            piece, size = [], 0
        piece.append(escaped)
        size += width
    if piece:
        yield "".join(piece)


def _read(ctx, provider, account_id, ticket_id, page, part=-1, revision=None):
    lang = _ctx_lang(ctx)
    result = tickets.read_ticket(provider, account_id, ticket_id)
    if not result.get("ok"):
        return _error(ctx, result.get("code"))
    ticket = result["ticket"]
    params = dict(provider=provider, account_id=account_id, ticket_id=ticket_id, revision=result["revision"])
    title = "<b>%s · %s · #%s</b>\n%s · %s" % (
        h(provider), h(account_id), h(ticket_id), _provider_text(lang, "ticket_" + ticket["status"]),
        h(" ".join(ticket["subject"].split())[:90]))
    if result.get("truncated"):
        title += "\n" + _provider_text(lang, "ticket_partial")
    parts = []
    for msg in result["messages"]:
        author = _provider_text(lang, "ticket_" + msg["author"])
        stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(msg["created_at"]))
        info = "<b>%s</b> · %s" % (author, stamp)
        if msg.get("files_count"):
            info += " · " + _provider_text(lang, "ticket_files", count=msg["files_count"])
        for piece in _pieces(msg["text"] or "—"):
            parts.append(info + "\n<pre>" + piece + "</pre>")
    if not parts:
        parts = [_provider_text(lang, "ticket_no_messages")]
    if part < 0 or revision != result["revision"]:
        part = len(parts) - 1
    nav, rows = [], []
    if part:
        nav.append(_button(ctx, "‹", "read", **params, page=page, part=part - 1))
    nav.append(_button(ctx, "↻ %d/%d" % (part + 1, len(parts)), "read", **params, page=page))
    if part + 1 < len(parts):
        nav.append(_button(ctx, "›", "read", **params, page=page, part=part + 1))
    if (part == len(parts) - 1 and result.get("can_reply") and not result.get("truncated")
            and tickets.capabilities(provider)["reply"]):
        rows.append([_button(ctx, _provider_text(lang, "ticket_reply"), "compose", **params)])
    rows.extend([nav, [_button(ctx, _provider_text(lang, "tickets"), "list", provider=provider,
                               account_id=account_id, page=page)]])
    return ctx.reply(title + "\n\n" + parts[part], markup=inline(rows), preview=False)


def _compose(ctx, provider, account_id, ticket_id, revision):
    lang = _ctx_lang(ctx)
    params = dict(provider=provider, account_id=account_id, ticket_id=ticket_id, revision=revision)
    token = _keep(ctx, "input", params, message_id=None)
    ctx.set_state("provider_ticket_reply", {"nonce": token})
    text = _provider_text(lang, "ticket_compose", provider=h(provider), account=h(account_id), ticket=h(ticket_id))
    return ctx.reply(text, markup=inline([[(tr("ai.confirm.btn_cancel", lang), "prov:tickets")]]), preview=False)


def _preview(ctx, text, provider, account_id, ticket_id, revision):
    lang = _ctx_lang(ctx)
    params = dict(provider=provider, account_id=account_id, ticket_id=ticket_id, revision=revision, text=text)
    draft = tickets.prepare_reply(**params, actor="telegram", principal=str(ctx.chat_id))
    if not draft.get("ok"):
        return _error(ctx, draft.get("code"))
    if (any(draft.get(k) != v for k, v in params.items()) or not tickets._matches(tickets._DRAFT, draft.get("draft_id"))
            or not tickets._matches(tickets._HASH, draft.get("approval_id")) or draft.get("expires_at", 0) <= time.time()):
        return _error(ctx, "stale")
    params.update(draft_id=draft["draft_id"], approval_id=draft["approval_id"], expires_at=draft["expires_at"])
    who = dict(provider=h(provider), account=h(account_id), ticket=h(ticket_id))
    parts = list(_pieces(text))
    for index, part in enumerate(parts, start=1):
        header = _provider_text(lang, "ticket_preview", **who, part=index, total=len(parts))
        sent = ctx.send(header + "\n<pre>" + part + "</pre>", preview=False, protect=True)
        if not isinstance(sent, dict) or type(sent.get("message_id")) is not int:
            return _error(ctx, "stale")
    if not _provider_admin(ctx) or draft["expires_at"] <= time.time():
        return _error(ctx, "stale")
    yes, no = secrets.token_hex(12), secrets.token_hex(12)
    keyboard = inline([[(_provider_text(lang, "ticket_send"), "prov:ticket:" + yes),
                        (tr("ai.confirm.btn_cancel", lang), "prov:ticket:" + no)]])
    expires = time.strftime("%H:%M UTC", time.gmtime(draft["expires_at"]))
    prompt = _provider_text(lang, "ticket_confirm", **who, total=len(parts), expires=expires)
    sent = ctx.send(prompt, markup=keyboard, preview=False, protect=True)
    if isinstance(sent, dict) and type(sent.get("message_id")) is int:
        _keep(ctx, "confirm", params, message_id=sent["message_id"], token=yes)
        _keep(ctx, "cancel", {}, message_id=sent["message_id"], token=no)
    return sent


def _confirm(ctx, expires_at, **params):
    if expires_at <= time.time():
        return _error(ctx, "expired")
    result = tickets.confirm_reply(**params, actor="telegram", principal=str(ctx.chat_id))
    if not result.get("ok"):
        return _error(ctx, result.get("code"))
    return _notice(ctx, "ticket_sent")


def _run(ctx, action, params):
    if not _provider_admin(ctx):
        return None
    if (params["provider"], params["account_id"]) not in _profiles():
        return _error(ctx, "disabled")
    return {"list": _list, "read": _read, "preview": _preview, "confirm": _confirm,
            "compose": _compose}[action](ctx, **params)


def _schedule(ctx, action, params):
    if action != "compose" and hasattr(ctx, "job"):
        return ctx.job(_provider_text(_ctx_lang(ctx), "tickets"), lambda: _run(ctx, action, params))
    return _run(ctx, action, params)


def route(ctx, data):
    if not _provider_admin(ctx):
        return None
    if data == "prov:tickets":
        return _accounts(ctx)
    item = _take(ctx, data.split(":")[-1])
    if not item:
        return _error(ctx, "stale")
    action, params = item
    if action == "accounts":
        return _accounts(ctx, **params)
    if action == "cancel":
        return _notice(ctx, "ticket_cancelled")
    return _schedule(ctx, action, params)


def preview(ctx, text, data):
    if not _provider_admin(ctx):
        return None
    ctx.clear_state()
    token = (data or {}).get("nonce")
    item = _take(ctx, token) if isinstance(token, str) else None
    if not item or item[0] != "input":
        return _error(ctx, "stale")
    return _schedule(ctx, "preview", dict(item[1], text=text))
