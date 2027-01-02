"""Private Telegram Mini App. No panel session, panel prefix or bot token in the WebView."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from urllib.parse import parse_qsl

from ..ai import dispatcher, operations, ssh_sandbox, store, voice
from ..bot import config
from ..i18n import use_lang
from . import auth, mini_menu, mini_panel, sse  # noqa: F401 — register before the /p/ catch-all
from .mini_paths import SHELL
from .routes import HttpError, Response, json_response, route

_lock = threading.Lock()
_sessions = {}
_used = {}
_attempts = auth.RateLimit(20, 60)
_assets = {
    "": ("index.html", "text/html"),
    "app.js": ("app.js", "text/javascript"),
    "app.css": ("app.css", "text/css"),
    "ai-dictation.js": ("ai-dictation.js", "text/javascript"),
    "ai-mic-worklet.js": ("ai-mic-worklet.js", "text/javascript"),
}


@route("GET", SHELL, auth="public")
def mini_asset(req):
    name, mime = _assets[req.path.rsplit("/", 1)[1]]
    static = os.path.join(os.path.dirname(__file__), "static")
    directory = static if name in ("ai-dictation.js", "ai-mic-worklet.js") else os.path.join(static, "miniapp")
    with open(os.path.join(directory, name), "rb") as f:
        body = f.read()
    if name == "index.html":
        from . import server
        body = body.replace(b"<!-- k3-panel-template -->", mini_panel.panel_template(server.STATIC), 1)
        # Same local animation as the panel, without exposing its private prefix.
        with open(os.path.join(static, "strizh-40b-motion.svg"), "rb") as f:
            body = body.replace(b"<!-- k3-motion -->", f.read(), 1)
    return Response(200, body, {
        "Content-Type": mime + "; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Frame-Options": [],  # frame-ancestors permits only Telegram Web
        "Content-Security-Policy": "default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self'; "
                                   "img-src 'self' data:; font-src 'self'; "
                                   "frame-src 'self'; frame-ancestors https://web.telegram.org https://*.web.telegram.org; "
                                   "base-uri 'none'; form-action 'none'",
    })


def _login(raw, cfg):
    if not isinstance(raw, str) or not raw or len(raw) > 16384 or not cfg.token or not cfg.bound:
        return
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True, errors="strict", max_num_fields=32)
        values = dict(pairs)
        if len(values) != len(pairs) or any(not re.fullmatch("[a-zA-Z0-9_]+", k) or "\n" in v for k, v in pairs):
            return
        signature = values.pop("hash")
        check = "\n".join(k + "=" + values[k] for k in sorted(values))
        key = hmac.digest(b"WebAppData", cfg.token.encode(), "sha256")
        if not hmac.compare_digest(hmac.new(key, check.encode(), "sha256").hexdigest(), signature):
            return
        now = time.time()
        if not -20 <= now - int(values["auth_date"]) <= 300 or values.get("chat_type", "private") not in ("private", "sender"):
            return
        uid = json.loads(values["user"])["id"]
        if type(uid) is not int or uid <= 0 or not cfg.allowed(uid):
            return
    except (ValueError, KeyError, TypeError, RecursionError):
        return
    with _lock:
        for table in (_sessions, _used):
            for k, v in list(table.items()):
                if v[0] <= now:
                    table.pop(k)
        if signature in _used or len(_sessions) >= 512:
            return
        _used[signature] = (now + 325,)
        session = secrets.token_urlsafe(32)
        _sessions[session] = (now + 1800, uid, hashlib.sha256(cfg.token.encode()).digest(), mini_menu.Menu(), cfg.chat_id)
        return session


def _user(session, cfg):
    with _lock:
        row = _sessions.get(session)
        if row and row[0] > time.time() and row[4] == cfg.chat_id and cfg.bound and cfg.allowed(row[1]) and cfg.token and hmac.compare_digest(
                row[2], hashlib.sha256(cfg.token.encode()).digest()):
            return row[1]
        _sessions.pop(session, None)


def require_session(req):
    session = req.headers.get("x-k3-session", "")
    if not re.fullmatch("[A-Za-z0-9_-]{43}", session):
        raise HttpError(401, "Telegram")
    cfg = config.load()
    uid = _user(session, cfg)
    if not uid:
        raise HttpError(401, "Telegram")
    return session, cfg, uid


def logout(session):
    with _lock:
        _sessions.pop(session, None)
    sse.HUB.kick()
    return json_response({"ok": True})


@route("POST", r"/p/k3-ai/api", auth="public", csrf=True)
def mini_api(req):
    if req.scheme != "https":
        raise HttpError(403, "HTTPS")
    op = req.headers.get("x-k3-action", "")
    if op == "login":
        if len(req.body) > 20000 or not _attempts.begin(auth.bucket(req.client_ip))[0]:
            raise HttpError(429, "Retry later")
        session = _login(req.json().get("data"), config.load())
        if not session:
            raise HttpError(401, "Telegram")
        ai = store.load_config()
        caps = voice.stt_capabilities(ai)
        from . import api, lang as panel_lang
        return json_response(dict(ok=True, session=session, mode=ai["mode"], lang=panel_lang.server_lang(),
                                  appearance=api.appearance_read() or api.APPEARANCE_DEFAULTS,
                                  voice={k: caps[k] for k in ("available", "configured", "budget_exhausted")}))
    session, cfg, uid = require_session(req)
    if op == "logout":
        return logout(session)
    lang = "en" if req.headers.get("x-k3-lang") == "en" else "ru"
    channel = "telegram:%d" % uid
    if op == "progress":
        ref = _watch_id(session, req.json())
        if not ref:
            raise HttpError(400, "Request")
        view = operations.watch_view(ref, lang, "telegram")
        # Keep the stop button and the live-operation indicator active during a chat turn.
        cfg_ai = store.load_config()
        view["activity"] = dict(operations.public(lang), mode=cfg_ai["mode"], model=cfg_ai["model"])
        return json_response(view)
    if op in ("activity", "terminal"):
        ai = store.load_config()
        doc = operations.public(lang, console=op == "terminal")
        if op == "terminal" and req.body and req.json().get("targets") is True:
            doc["ssh_targets"] = ssh_sandbox.terminal_targets()
        return json_response(dict(doc, mode=ai["mode"], model=ai["model"]))
    if op == "overview":
        return json_response(mini_menu.overview())
    if op == "menu":
        with _lock:
            row = _sessions.get(session)
        if not row:
            raise HttpError(401, "Telegram")
        with use_lang(lang):
            return json_response(row[3].render(uid, cfg, req.json()))
    if op == "voice":
        mime = req.headers.get("content-type", "").split(";")[0].strip().lower()
        if mime not in ("audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/x-m4a", "audio/wav"):
            raise HttpError(415, "Audio")
        try:
            with use_lang(lang):
                result = voice.transcribe_audio(req.body, mime_type=mime, channel="telegram", draft=True)
            return json_response(dict(ok=True, text=result["text"]))
        except voice.VoiceError as e:
            return json_response(dict(ok=False, error=e.message), status=e.status)
    obj = req.json()
    ref = obj.get("id")
    if op in ("stop", "revoke") and isinstance(ref, str) and re.fullmatch("[0-9a-f]{20,24}", ref):
        return json_response(dict(ok=(operations.stop if op == "stop" else operations.revoke)(ref)))
    if op == "chat" and isinstance(obj.get("text"), str) and 0 < len(obj["text"].strip()) <= 8000:
        with operations.watch_request(_watch_id(session, obj)):
            result = dispatcher.chat_turn(obj["text"], source="voice" if obj.get("voice") is True else "text",
                                          channel=channel, lang=lang)
    elif (op == "confirm" and isinstance(ref, str) and re.fullmatch("cfm_[0-9a-f]{16}", ref)
          and type(obj.get("approve")) is bool and isinstance(obj.get("phrase", ""), str)):
        result = dispatcher.resolve_confirmation(ref, approve=obj["approve"], actor=channel, lang=lang,
                                                 phrase=obj.get("phrase"), remember=obj.get("remember", False))
    else:
        raise HttpError(400, "Request")
    # Keep credentials, tool arguments, attachments and the model context out of the WebView.
    public = {k: result[k] for k in ("ok", "error", "reply", "mode", "phrase_required", "ssh_targets",
                                     "ssh_target", "can_replace_ip", "swap_offer", "swap_offers", "briefs") if k in result}
    if result.get("confirm_card"):
        public["confirm_card"] = {k: v for k,v in result["confirm_card"].items()
                                  if k in ("cid", "summary", "can_remember", "once", "phrase", "block")}
    return json_response(public)


def _watch_id(session, obj):
    ref = obj.get("watch")
    if isinstance(ref, str) and re.fullmatch("[a-f0-9]{32}", ref):
        return hmac.new(session.encode(), ref.encode(), hashlib.sha256).hexdigest()[:32]
    return None
