"""Telegram Admin AI Operator: Free-Text, .ogg Voice, Inline Confirmations & Autopilot Rollback.

Security & UX Contract (SPEC-AI-MCP §6.2):
- Strictly restricted to ``BOT_CHAT_ID`` / ``BOT_ADMINS``: any message or callback from a
  non-admin UID/chat is silently ignored with zero execution and zero state leakage.
- ``.ogg`` voice notes are downloaded over ``BOT_PROXY`` (``kaskad.net.socks``), transcribed
  via ``kaskad.ai.voice``, echoed first in italics (``🎤 Распознано: «…»``), and then passed
  to ``dispatcher.chat_turn(..., source="voice")`` where ``voice_scope`` is strictly enforced.
- Destructive / risky actions pause and attach inline ``[✅ Подтвердить]`` / ``[✖ Отмена]``
  buttons tied to single-use HMAC tickets.
- Autopilot repairs push incident reports with a 1-click ``[↩ Откатить действие]`` button.
"""

import base64
import re
import secrets
import sqlite3
import threading
import time

from ..ai import autopilot, dispatcher, store, voice
from ..i18n import tr as core_tr
from ..net import socks
from . import config as bot_config
from .lang import server_lang
from .registry import callback, command, state as dialog_state
from .telegram import Api, ApiError, NetworkError, h, inline


def _ctx_lang(ctx):
    app = getattr(ctx, "app", None)
    if app is not None and callable(getattr(app, "lang", None)):
        try:
            return app.lang()
        except Exception:  # noqa: BLE001
            pass
    try:
        return server_lang()
    except Exception:  # noqa: BLE001
        return "ru"


def _ctx_cfg(ctx):
    app = getattr(ctx, "app", None)
    cfg = getattr(app, "cfg", None) if app is not None else None
    if cfg is not None:
        return cfg
    return bot_config.load()


def is_bot_admin(uid_or_ctx, chat_id=None, cfg=None):
    """Return True ONLY if user/chat belongs to ``BOT_CHAT_ID`` / ``BOT_ADMINS``."""
    if hasattr(uid_or_ctx, "chat_id"):
        ctx = uid_or_ctx
        cfg = cfg or _ctx_cfg(ctx)
        c_id = getattr(ctx, "chat_id", None)
        u_id = getattr(ctx, "user_id", None)
    else:
        cfg = cfg or bot_config.load()
        u_id = uid_or_ctx
        c_id = chat_id

    if cfg is None or not getattr(cfg, "bound", False):
        return False

    allowed_fn = getattr(cfg, "allowed", None)
    allowed_set = set()
    if getattr(cfg, "chat_id", None) is not None:
        allowed_set.add(int(cfg.chat_id))
    for adm in getattr(cfg, "admins", ()) or ():
        if adm is not None:
            allowed_set.add(int(adm))

    def _ok_id(val):
        if not isinstance(val, int) or isinstance(val, bool):
            return False
        if callable(allowed_fn):
            return bool(allowed_fn(val))
        return val in allowed_set

    if u_id is not None and not _ok_id(u_id):
        return False
    if c_id is not None and not _ok_id(c_id):
        return False
    return (u_id is not None) or (c_id is not None)


def _telegram_file_size(record):
    size = record.get("file_size")
    if size is None:
        return 0
    if isinstance(size, str) and re.fullmatch("[0-9]{1,20}", size):
        return int(size)
    if type(size) is not int or size < 0:
        raise voice.VoiceError(core_tr("ai.err.stt_failed"), status=502)
    return size


def _audio_header(raw):
    # Telegram also serves audio as application/octet-stream. Require a container
    # signature so an error page cannot reach a paid STT endpoint as a voice note.
    return (len(raw) >= voice.MIN_AUDIO_BYTES and (
        raw.startswith((b"OggS", b"ID3", b"fLaC", b"\x1a\x45\xdf\xa3"))  # Ogg, MP3, FLAC, WebM
        or (raw.startswith(b"RIFF") and raw[8:12] == b"WAVE")
        or raw[4:8] == b"ftyp"  # MP4 / M4A
        or (raw[0] == 0xff and raw[1] & 0xe0 == 0xe0)  # MPEG audio frame or AAC
    ))


def download_telegram_file(api, file_id, max_bytes=voice.MAX_AUDIO_BYTES):
    """Download a Telegram voice/file by ``file_id`` over ``api.proxy`` without leaking token."""
    fid = str(file_id or "").strip()
    if not fid:
        raise voice.VoiceError("Missing Telegram file_id", status=400)
    meta = api.call("getFile", {"file_id": fid}, timeout=20)
    if not isinstance(meta, dict) or not meta.get("file_path"):
        raise voice.VoiceError("Telegram getFile returned no file_path", status=502)
    fsize = _telegram_file_size(meta)
    if fsize > max_bytes:
        raise voice.VoiceError(core_tr("ai.err.audio_too_large", max_mb=8), status=413)

    fpath = str(meta["file_path"]).lstrip("/")
    url = "%s/file/bot%s/%s" % (api.base, api.token, fpath)
    try:
        resp = socks.request(url, "GET", proxy=api.proxy, timeout=45.0, context=api.context, limit=max_bytes)
    except OSError as exc:
        raise NetworkError("getFileDownload", api.clean(str(exc)))
    if resp.status != 200:
        raise voice.VoiceError(core_tr("ai.err.stt_failed"), status=502)
    raw = bytes(resp.body or b"")
    if len(raw) > max_bytes:
        raise voice.VoiceError(core_tr("ai.err.audio_too_large", max_mb=8), status=413)
    mime = resp.header("Content-Type", "").split(";", 1)[0].strip().lower()
    if (mime.startswith("text/") or mime in ("application/json", "application/xml")
            or (fsize and len(raw) != fsize) or not _audio_header(raw)):
        raise voice.VoiceError(core_tr("ai.err.stt_failed"), status=502)
    return raw


def _confirm_markup(cid, lang, remember=False, once=False):
    rows = [
        [
            (core_tr("ai.ops.once" if once else "ai.confirm.btn_ok", lang), "ai_ok:%s" % cid),
            (core_tr("ai.confirm.btn_cancel", lang), "ai_no:%s" % cid),
        ]
    ]
    if remember:
        rows.append([(core_tr("ai.ops.always", lang), "ai_always:" + cid)])
    return inline(rows)


def _rollback_markup(rollback_id, lang):
    return inline([
        [(core_tr("ai.autopilot.rollback_btn", lang), "ai_rb:%s" % rollback_id)]
    ])


def _send_ai_result(ctx, res, lang):
    """Deliver AI Operator reply, QR PNG photos, and optional confirmation card to Telegram."""
    cfg = store.load_config()
    mode_name = core_tr("ai.mode.%s" % (res.get("mode") or cfg.get("mode") or "operator"), lang)
    head = core_tr("ai.tg.ai_head", lang, mode=h(mode_name))

    if not res.get("ok"):
        err_txt = h(res.get("error") or "AI Error")
        ctx.send("%s\n❌ %s" % (head, err_txt), preview=False)
        return res

    reply_txt = h(res.get("reply") or "")
    trace = res.get("trace") or []
    trace_line = ""
    if trace:
        labels = ", ".join(h(t.get("label") or t.get("tool") or "") for t in trace[:4])
        if len(trace) > 4:
            labels += " (+%d)" % (len(trace) - 4)
        trace_line = "\n\n<i>⚡ %s</i>" % labels

    card = res.get("confirm_card")
    markup = None
    extra_card = ""
    if isinstance(card, dict) and card.get("cid"):
        extra_card = "\n\n" + core_tr("ai.tg.confirm_prompt", lang, action="<code>%s</code>" % h(card.get("summary") or card.get("tool")))
        if card.get("phrase"):
            extra_card += "\n\n" + h(card["block"]) + "\n<code>" + h(card["phrase"]) + "</code>"
        if card.get("can_remember"):
            extra_card += "\n" + h(core_tr("ai.ops.repeat_notice", lang))
        markup = _confirm_markup(card["cid"], lang, card.get("can_remember"), card.get("once"))

    task = res.get("exit_task")
    if isinstance(task, str) and re.fullmatch(_JOB_ID, task) and _provider_admin(ctx):
        markup = markup or inline([])
        markup["inline_keyboard"].extend(inline([[
            (core_tr("ai.tg.exit.open", lang), "prov:exit:" + task)
        ]])["inline_keyboard"])

    offers = res.get("swap_offers") or ([res["swap_offer"]] if res.get("swap_offer") else [])
    if offers and not card:
        extra_card += "\n\n" + core_tr("ai.ssh.swap_tg", lang)
        for offer in offers:
            extra_card += "\n<code>/ssh %s swap %d</code>" % (h(offer["target"]), offer["size_gib"])
    full_html = "%s\n%s%s%s" % (head, reply_txt, trace_line, extra_card)
    ctx.send(full_html, markup=markup, preview=False)

    for img in res.get("images") or []:
        if isinstance(img, dict) and img.get("data"):
            try:
                png_bytes = base64.b64decode(img["data"])
                ctx.api.send_photo(ctx.chat_id, png_bytes, filename="qr.png")
            except Exception:  # noqa: BLE001
                pass
    return res


# ---------------------------------------------------------------------------
# Public Handlers (Text, .ogg Voice, Commands, and Inline Callbacks)
# ---------------------------------------------------------------------------

def handle_text(ctx, text):
    """Handle free-form admin text in Telegram; silently ignore non-admins."""
    if not is_bot_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    clean = str(text or "").strip()
    if not clean:
        return None
    res = dispatcher.chat_turn(clean, source="text", channel=_ai_channel(ctx), lang=lang)
    return _send_ai_result(ctx, res, lang)


def handle_voice(ctx, voice_obj, downloader=None):
    """Handle Telegram ``.ogg`` voice notes: download -> transcribe -> italic echo -> AI turn."""
    if not is_bot_admin(ctx):
        return None
    if not isinstance(voice_obj, dict) or not voice_obj.get("file_id"):
        return None
    lang = _ctx_lang(ctx)
    cfg = store.load_config()
    if not store.is_ai_configured(cfg) and not voice.resolve_stt_backend(cfg):
        return None
    bstat = store.budget_status(cfg)
    if bstat["exhausted"]:
        err_txt = store.budget_error(bstat, lang)
        ctx.send("❌ " + h(err_txt), preview=False)
        return {"ok": False, "error": err_txt, "budget_exhausted": True}
    if not voice.resolve_stt_backend(cfg):
        err_txt = core_tr("ai.err.stt_not_configured", lang)
        ctx.send("❌ " + h(err_txt), preview=False)
        return {"ok": False, "error": err_txt}
    dl_fn = downloader or download_telegram_file
    try:
        if _telegram_file_size(voice_obj) > voice.MAX_AUDIO_BYTES:
            ctx.send("❌ " + h(core_tr("ai.err.audio_too_large", lang, max_mb=8)), preview=False)
            return {"ok": False, "error": "audio_too_large"}
        audio_bytes = dl_fn(ctx.api, voice_obj["file_id"])
        mime = str(voice_obj.get("mime_type") or "audio/ogg")
        vres = voice.transcribe_audio(audio_bytes, mime_type=mime, channel="telegram",
                                      draft=not _provider_admin(ctx))
    except (voice.VoiceError, ApiError, NetworkError) as exc:
        ctx.send("❌ " + h(str(exc)), preview=False)
        return {"ok": False, "error": str(exc)}

    transcript = str(vres.get("text") or "").strip()
    if not transcript:
        ctx.send("❌ " + h(core_tr("ai.err.audio_empty", lang)), preview=False)
        return {"ok": False, "error": "empty_transcript"}

    # Always echo the transcribed phrase in italics BEFORE running the AI turn
    ctx.send(core_tr("ai.tg.voice_echo", lang, text=h(transcript)), preview=False)

    res = dispatcher.chat_turn(transcript, source="voice", channel=_ai_channel(ctx), lang=lang)
    return _send_ai_result(ctx, res, lang)


def handle_message_update(ctx, message):
    """Unified update entrypoint for ``bot/app.py`` routing ``voice`` or free-form ``text``."""
    if not is_bot_admin(ctx) or not isinstance(message, dict):
        return None
    v_obj = message.get("voice") or message.get("audio")
    if isinstance(v_obj, dict) and v_obj.get("file_id"):
        return handle_voice(ctx, v_obj)
    txt = message.get("text")
    if isinstance(txt, str) and txt.strip():
        return handle_text(ctx, txt)
    return None


@command("/ssh")
def cmd_ssh(ctx, text=""):
    if not _provider_admin(ctx):
        return None
    parts = str(text).split(None, 1)
    return handle_text(ctx, "/ssh" + (" " + parts[1] if len(parts) == 2 else ""))


def _mini_button(ctx, lang):
    if not _provider_admin(ctx):
        return
    return mini_button(lang)


def mini_button(lang):
    from ..panel import conf
    try:
        doc = conf.access_doc(conf.load())
        if doc["public"] and doc["scheme"] == "https" and doc["host"]:
            host = conf.host_for_url(doc["host"])
            port = ":%d" % doc["port"] if doc["port"] != 443 else ""
            return {"text": core_tr("ai.ops.web", lang),
                    "web_app": {"url": "https://%s%s/p/k3-ai/" % (host, port)}}
    except Exception:
        return


@command("/web")
def cmd_web(ctx, text=""):
    if not _provider_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    button = _mini_button(ctx, lang)
    ctx.send(h(core_tr("ai.ops.web_hint" if button else "ai.ops.web_off", lang)),
             markup={"inline_keyboard": [[button]]} if button else None, preview=False)
    return {"ok": bool(button)}


@command("/ai")
def cmd_ai(ctx, text=""):
    if not is_bot_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    parts = str(text or "").strip().split(None, 1)
    arg = parts[1].strip() if len(parts) > 1 else ""
    if arg:
        return handle_text(ctx, arg)
    cfg = store.load_config()
    mode_lbl = core_tr("ai.mode.%s" % cfg["mode"], lang)
    vs_lbl = core_tr("ai.voice_scope.%s" % cfg["voice_scope"], lang)
    if hasattr(ctx, "set_state"):
        ctx.set_state("ai_chat", {})
    markup = inline([
        [
            (core_tr("ai.mode.helper", lang), "ai_mode:helper"),
            (core_tr("ai.mode.operator", lang), "ai_mode:operator"),
            (core_tr("ai.mode.autopilot", lang), "ai_mode:autopilot"),
        ]
    ])
    button = _mini_button(ctx, lang)
    if button:
        button["text"] = core_tr("ai.ops.open_chat", lang)
        button["web_app"]["url"] += "?view=ai"
        markup["inline_keyboard"].insert(0, [button])
    ctx.send(core_tr("ai.tg.help", lang, mode=h(mode_lbl), voice_scope=h(vs_lbl)), markup=markup, preview=False)
    return {"ok": True}


@command("/autopilot", "/operator", "/helper")
def cmd_switch_mode(ctx, text=""):
    if not is_bot_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    cmd = str(text or "").strip().split()[0].lstrip("/").split("@")[0].lower()
    if cmd not in store.MODES:
        return None
    return _request_mode(ctx, cmd, lang)


@dialog_state("ai_chat")
def state_ai_chat(ctx, text, _data=None):
    return handle_text(ctx, text)


@callback("ai_mode:", prefix=True)
def cb_ai_mode(ctx, data):
    if not is_bot_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    target = str(data or "").split(":", 1)[1].strip().lower()
    if target not in store.MODES:
        return None
    return _request_mode(ctx, target, lang)


def _ai_channel(ctx):
    return "telegram:%s" % ctx.chat_id if _provider_admin(ctx) else "telegram_group"


def _request_mode(ctx, target, lang):
    if not _provider_admin(ctx):
        return ctx.reply(h(core_tr("ai.tg.private_only", lang)), preview=False)
    result = dispatcher.request_mode(target, channel=_ai_channel(ctx), lang=lang)
    return _send_ai_result(ctx, result, lang)


@callback("ai_ok:", prefix=True)
def cb_ai_confirm(ctx, data):
    if not is_bot_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    cid = str(data or "").split(":", 1)[1].strip()
    return _approve(ctx, cid, lang)


@callback("ai_always:", prefix=True)
def cb_ai_always(ctx, data):
    if _provider_admin(ctx):
        return _approve(ctx, data.split(":", 1)[1], _ctx_lang(ctx), remember=True)


@dialog_state("ai_phrase")
def state_ai_phrase(ctx, text, data):
    if not _provider_admin(ctx) or not isinstance(data, dict) or not data.get("cid"):
        return None
    ctx.clear_state()
    return _approve(ctx, data["cid"], _ctx_lang(ctx), phrase=text)


def _approve(ctx, cid, lang, phrase=None, remember=False):
    if not _provider_admin(ctx):
        return None
    res = dispatcher.resolve_confirmation(cid, approve=True, actor=_ai_channel(ctx), lang=lang, phrase=phrase,
                                          **({"remember": True} if remember else {}))
    if res.get("phrase_required"):
        ctx.set_state("ai_phrase", {"cid": cid})
        txt = "%s\n\n%s\n<code>%s</code>" % (h(res["block"]), h(res["error"]), h(res["phrase"]))
        ctx.reply(txt, markup=inline([[(core_tr("ai.confirm.btn_cancel", lang), "ai_no:" + cid)]]), preview=False)
        return res
    txt = h(res.get("reply") or res.get("error") or "")
    ctx.reply("🤖 " + txt, markup=None, preview=False)
    for attachment in res.get("deliveries") or []:
        try:
            ctx.api.send_document(ctx.chat_id, attachment["name"], attachment["body"].encode("utf-8"))
        except (ApiError, NetworkError):
            ctx.send(h(core_tr("ai.tg.delivery_failed", lang)), preview=False)
    for img in res.get("images") or []:
        if isinstance(img, dict) and img.get("data"):
            try:
                ctx.api.send_photo(ctx.chat_id, base64.b64decode(img["data"]), filename="qr.png")
            except Exception:  # noqa: BLE001
                pass
    return res


@callback("ai_no:", prefix=True)
def cb_ai_cancel(ctx, data):
    if not is_bot_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    cid = str(data or "").split(":", 1)[1].strip()
    if not _provider_admin(ctx):
        return None
    res = dispatcher.resolve_confirmation(cid, approve=False, actor=_ai_channel(ctx), lang=lang)
    if res.get("ok") and hasattr(ctx, "clear_state"):
        ctx.clear_state()
    txt = h(res.get("reply") or res.get("error") or "")
    ctx.reply("🤖 " + txt, markup=None, preview=False)
    return res


@callback("ai_rb:", prefix=True)
def cb_ai_rollback(ctx, data):
    if not _provider_admin(ctx):
        return None
    lang = _ctx_lang(ctx)
    rid = str(data or "").split(":", 1)[1].strip() or None
    res = autopilot.rollback_action(rollback_id=rid, actor="telegram", lang=lang)
    prefix = "↩ " if res.get("ok") else "❌ "
    txt = h(res.get("reply") or res.get("error") or "")
    ctx.reply(prefix + txt, markup=None, preview=False)
    return res


def send_autopilot_report(result, api=None, cfg=None, lang=None):
    """Push an Autopilot repair notification with ``[↩ Откатить действие]`` to admin chats."""
    if not isinstance(result, dict) or not (result.get("acted") or result.get("provider_proposal")):
        return False
    cfg = cfg or bot_config.load()
    if not getattr(cfg, "token", "") or not getattr(cfg, "bound", False):
        return False
    tlang = lang or server_lang()
    if api is None:
        px = socks.parse_proxy(cfg.proxy) if getattr(cfg, "proxy", "") else None
        api = Api(cfg.token, proxy=px)

    actions = ", ".join(a.get("label") or a.get("tool") or "" for a in (result.get("actions") or []))
    text = "🤖 <b>%s</b>\n%s" % (h(core_tr("ai.mode.autopilot", tlang)), h(result.get("report") or ""))
    if actions:
        text += "\n\n<i>⚡ %s</i>" % h(actions)
    rid = result.get("rollback_id")
    markup = _rollback_markup(rid, tlang) if rid else None

    targets = []
    if getattr(cfg, "chat_id", None):
        targets.append(int(cfg.chat_id))
    for adm in getattr(cfg, "admins", ()) or ():
        if adm and int(adm) not in targets:
            targets.append(int(adm))

    sent = False
    for chat_id in targets:
        # Reports can quote private context even when no replacement was proposed.
        if chat_id <= 0 or not is_bot_admin(chat_id, chat_id, cfg):
            continue
        try:
            api.send_message(chat_id, text, markup=markup, preview=False)
            sent = True
        except (ApiError, NetworkError):
            pass
    return sent


# Hosting decisions never enter the model, conversation history, MCP, or AI confirmation tickets.
_PROVIDER_REVIEWS = {}
_PROVIDER_LOCK = threading.Lock()
_JOB_ID = r"[0-9a-f]{16}"


def _provider_admin(ctx):
    return (is_bot_admin(ctx) and type(ctx.chat_id) is int and ctx.chat_id > 0
            and ctx.chat_id == getattr(ctx, "user_id", None))


def _provider_text(lang, key, **args):
    return core_tr("ai.tg.providers." + key, lang, **args)


def _provider_price(job):
    from ..exit_providers import control
    price, currency = job.get("price"), job.get("currency")
    if job.get("provider") == "aeza":
        return price + " " + currency if control._money(job) else ""
    if (isinstance(price, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,8})\.[0-9]{2}", price)
            and currency in ("RUB", "BYN", "USD", "EUR")):
        return price + " " + currency
    return ""


def _provider_profile(job):
    from ..exit_providers.sessions import valid_profile
    return valid_profile(job.get("provider"), job.get("account_id", "default"))


def _provider_ready(job):
    return (_provider_profile(job) and job.get("state") == "awaiting" and job.get("action") in ("order", "change_ip", "delete", "add_ipv4", "dns_a")
            and type(job.get("expires_at")) is int and job["expires_at"] > time.time())


def _provider_complete(job):
    from ..exit_providers import aeza, control
    target = job.get("target")
    order = job.get("action") == "order"
    if not (job.get("can_approve") is True and isinstance(job.get("approval_id"), str)
            and re.fullmatch(r"[0-9a-f]{64}", job["approval_id"]) and _provider_price(job)
            and _provider_profile(job) and control._valid_write(job)):
        return False
    label = job.get("label")
    if job.get("action") in control.OPTIONS:
        return bool(isinstance(label, str) and label.strip() and label.isprintable() and len(label) <= 512)
    if order and job["provider"] == "aeza":
        return bool(control._PRODUCT.fullmatch(target) and job.get("term") in aeza._TERMS
                    and isinstance(label, str) and label.strip() and label.isprintable())
    return True


def _aeza_draft(job):
    return job.get("provider") == "aeza" and job.get("action") in ("order", "add_ipv4", "dns_a")


def _provider_state(job, lang):
    if _aeza_draft(job) and job.get("state") == "done" and job.get("code") in ("ordered", "ipv4_added", "dns_updated"):
        return _provider_text(lang, job["code"])
    return _provider_text(lang, "state." + job["state"])


def _aeza_details(job, lang):
    from ..exit_providers import aeza
    if job.get("action") in ("add_ipv4", "dns_a"):
        action = job["action"]
        text = _provider_text(lang, "option_details", action=_provider_text(lang, "action." + action),
                              state=_provider_state(job, lang), jid=h(job["job_id"]), account=h(job.get("account_id")),
                              label=h(job.get("label") or "—"), target=h(job.get("target") or "—"),
                              domain=h(job.get("domain") or "—"), ipv4=h(job.get("ipv4") or "—"))
        if action == "add_ipv4":
            text += "\n" + _provider_text(lang, "charge", price=_provider_price(job) or "—")
        if job.get("state") == "review":
            text += "\n\n" + _provider_text(lang, "option_uncertain")
        elif job.get("code") == "quote_changed":
            text += "\n\n" + _provider_text(lang, "option_changed")
        return text
    term = job.get("term")
    period = _provider_text(lang, "term." + term) if term in aeza._TERMS else "—"
    text = _provider_text(lang, "aeza_details", state=_provider_state(job, lang), jid=h(job["job_id"]),
                          account=h(job.get("account_id")), label=h(job.get("label") or "—"),
                          target=h(job.get("target") or "—"), count=h(job.get("count")), period=period,
                          price=_provider_price(job) or "—")
    if term == "hour":
        text += "\n\n" + _provider_text(lang, "hour_warning")
    if job.get("code") == "ordered" and job.get("state") == "done":
        text += "\n\n" + _provider_text(lang, "ordered_setup")
    elif job.get("state") == "review":
        text += "\n\n" + _provider_text(lang, "aeza_uncertain")
    elif job.get("code") == "quote_changed":
        text += "\n\n" + _provider_text(lang, "aeza_changed")
    return text


def _provider_page(ctx, jobs, browser, page):
    lang = _ctx_lang(ctx)
    page = min(max(0, (len(jobs) - 1) // 6), page)
    info = _provider_text(lang, "available" if browser.get("available") is True else "unavailable")
    text = _provider_text(lang, "header", count=len(jobs), browser=info)
    rows = []
    for job in jobs[page * 6:(page + 1) * 6]:
        action = _provider_text(lang, "action." + job["action"])
        state = _provider_state(job, lang)
        label = "%s · %s · %s · %s" % (job["provider"], job.get("account_id", "default"), action, state)
        rows.append([(label, "prov:show:" + job["job_id"])])
    nav = []
    if page:
        nav.append(("‹", "prov:list:%d" % (page - 1)))
    nav.append((_provider_text(lang, "refresh"), "prov:list:%d" % page))
    if (page + 1) * 6 < len(jobs):
        nav.append(("›", "prov:list:%d" % (page + 1)))
    rows.append([(core_tr("ai.tg.exit.current", lang), "prov:exit")])
    rows.append([(_provider_text(lang, "profiles"), "prov:profiles:0"),
                 (_provider_text(lang, "tickets"), "prov:tickets")])
    return ctx.reply(text, markup=inline(rows + [nav]), preview=False)


def _profiles_page(ctx, profiles, page):
    """Show cached checks only, without running an AI or browser request."""
    lang = _ctx_lang(ctx)
    page = min(max(0, (len(profiles) - 1) // 8), page)
    lines = ["<b>" + _provider_text(lang, "profiles") + "</b>"]
    for item in profiles[page * 8:(page + 1) * 8]:
        stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(item["checked_at"])) if item["checked_at"] else "—"
        label = _provider_text(lang, "profile_" + item["status"])
        if not item["enabled"]:
            label += " · " + _provider_text(lang, "profile_off")
        lines.append("<b>%s</b> · <code>%s</code>\n%s · %s" % (
            h(item["provider"]), h(item["account_id"]), label, stamp))
    if not profiles:
        lines.append(_provider_text(lang, "profile_empty"))
    nav = []
    if page:
        nav.append(("‹", "prov:profiles:%d" % (page - 1)))
    nav.append((_provider_text(lang, "refresh"), "prov:profiles:%d" % page))
    if (page + 1) * 8 < len(profiles):
        nav.append(("›", "prov:profiles:%d" % (page + 1)))
    return ctx.reply("\n\n".join(lines), markup=inline([nav, [(_provider_text(lang, "back"), "prov:list:0")]]),
                     preview=False)


def _send_provider_message(text, markup, api, cfg):
    """Source IDs from bot configuration (strings on disk). Never deliver to a group."""
    cfg = cfg or bot_config.load()
    if not getattr(cfg, "bound", False) or not getattr(cfg, "token", ""):
        return False
    if api is None:
        px = socks.parse_proxy(cfg.proxy) if getattr(cfg, "proxy", "") else None
        api = Api(cfg.token, proxy=px)
    targets = list(getattr(cfg, "admins", ()) or ()) + [getattr(cfg, "chat_id", None)]
    sent = False
    for chat_id in {int(x) for x in targets if re.fullmatch(r"[1-9][0-9]{0,19}", str(x))}:
        if not is_bot_admin(chat_id, chat_id, cfg):
            continue
        try:
            api.send_message(chat_id, text, markup=markup, preview=False)
            sent = True
        except (ApiError, NetworkError):
            continue
    return sent


def send_provider_notice(job, api=None, cfg=None, lang=None):
    """Send a link to review a provider job only to configured private admin chats."""
    if not _provider_profile(job) or not re.fullmatch(_JOB_ID, str(job.get("job_id"))):
        return False
    tlang = lang or server_lang()
    state = "payment" if job["code"] == "payment_required" else "state." + job["state"]
    text = " · ".join((h(job["provider"]), h(job.get("account_id", "default")),
                       _provider_text(tlang, "action." + job["action"]), _provider_text(tlang, state)))
    if _aeza_draft(job):
        text = _aeza_details(job, tlang)
        if state == "payment":
            text += "\n" + _provider_text(tlang, "payment")
    markup = inline([[(_provider_text(tlang, "open"), "prov:show:" + job["job_id"])]])
    return _send_provider_message(text, markup, api, cfg)


def send_hourly_offer(label, monthly, thirty_days, currency, api=None, cfg=None, lang=None):
    """An informational offer only, with no callback authorizing charges."""
    text = _provider_text(lang or server_lang(), "hourly_offer", label=h(label), monthly=h(monthly),
                          thirty=h(thirty_days), currency=h(currency))
    return _send_provider_message(text, None, api, cfg)


def send_provider_ticket_notice(provider, account_id, ticket_id, api=None, cfg=None, lang=None):
    """Notify private administrators only. No support text or single-use proof leaves the worker."""
    from ..exit_providers import sessions, tickets, tickets_aeza
    if (not sessions.valid_profile(provider, account_id) or account_id == "review_guest"
            or not isinstance(ticket_id, str) or not tickets._ID.fullmatch(ticket_id)
            or (provider == "aeza" and not tickets_aeza.valid_id(ticket_id))
            or not tickets.capabilities(provider)["read"]):
        return False
    tlang = lang or server_lang()
    text = _provider_text(tlang, "ticket_notice", provider=h(provider), account=h(account_id), ticket=h(ticket_id))
    markup = inline([[(_provider_text(tlang, "tickets"), "prov:tickets")]])
    return _send_provider_message(text, markup, api, cfg)


def send_provider_session_notice(provider, account_id, status, api=None, cfg=None, lang=None):
    """A session warning is informational. There is no credential or approval flow in the chat."""
    from ..exit_providers.sessions import valid_profile
    if status not in ("expired", "captcha") or not valid_profile(provider, account_id):
        return False
    key = "api_expired" if provider == "aeza" and status == "expired" else "session_" + status
    text = _provider_text(lang or server_lang(), key, provider=h(provider), account=h(account_id))
    return _send_provider_message(text, None, api, cfg)


def _provider_details(ctx, job, review=False, notice=""):
    lang, jid = _ctx_lang(ctx), job["job_id"]
    price = _provider_price(job)
    if _aeza_draft(job):
        text = _aeza_details(job, lang)
    else:
        text = _provider_text(lang, "details", jid=jid, provider=h(job.get("provider")), account=h(job.get("account_id")),
                              action=_provider_text(lang, "action." + job["action"]), target=h(job.get("target") or "—"),
                              count=h(job.get("count")), price=price or "—", state=_provider_state(job, lang))
    if job.get("code") == "payment_required":
        text += "\n" + _provider_text(lang, "payment")
    elif job.get("code") in ("login_required", "captcha_required", "unavailable", "adapter_required"):
        key = "api_login" if job.get("provider") == "aeza" and job["code"] == "login_required" else job["code"]
        text += "\n" + _provider_text(lang, key)
    result = job.get("result") or {}
    if isinstance(result, dict):
        for key in ("balance", "services_count", "invoices_count", "unpaid_count"):
            value = str(result.get(key))
            aeza_balance = key == "balance" and job.get("provider") == "aeza"
            number = r"-?[0-9]{1,16}(?:\.[0-9]{1,8})?" if aeza_balance else r"-?[0-9]{1,12}(?:\.[0-9]{1,2})?"
            if re.fullmatch(number, value):
                currency = result.get("currency")
                if key == "balance" and (currency in ("RUB", "BYN", "USD", "EUR") or (
                        aeza_balance and isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency))):
                    value += " " + currency
                text += "\n" + _provider_text(lang, key, value=value)
    rows = []
    if _provider_ready(job):
        expires = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(job["expires_at"]))
        text += "\n" + _provider_text(lang, "expires", expires=expires)
        if not _provider_complete(job):
            text += "\n" + _provider_text(lang, "incomplete")
        elif review or _aeza_draft(job):
            key = {"dns_a": "dns_review", "add_ipv4": "ipv4_review"}.get(job["action"])
            text += "\n\n" + _provider_text(lang, key or ("aeza_review" if _aeza_draft(job) else "review_notice"))
            nonce = secrets.token_hex(12)
            key = (ctx.chat_id, ctx.message_id)
            with _PROVIDER_LOCK:
                if len(_PROVIDER_REVIEWS) >= 128:
                    _PROVIDER_REVIEWS.pop(next(iter(_PROVIDER_REVIEWS)))
                _PROVIDER_REVIEWS[key] = (nonce, dict(job), time.monotonic() + 120)
            button = (_provider_text(lang, "approve_dns") if job["action"] == "dns_a"
                      else _provider_text(lang, "approve", price=price))
            rows.append([(button, "prov:yes:%s:%s" % (jid, nonce))])
        else:
            rows.append([(_provider_text(lang, "review"), "prov:review:" + jid)])
        rows.append([(core_tr("ai.confirm.btn_cancel", lang), "prov:no:" + jid)])
    rows.append([(_provider_text(lang, "refresh"), "prov:show:" + jid), (_provider_text(lang, "back"), "prov:list:0")])
    if notice:
        text = notice + "\n\n" + text
    return ctx.reply(text, markup=inline(rows), preview=False)


@command("/providers")
def cmd_providers(ctx, text=""):
    if _provider_admin(ctx):
        if hasattr(ctx, "clear_state"):
            ctx.clear_state()
        return _provider_route(ctx, "list", "0")


@dialog_state("provider_ticket_reply")
def state_provider_ticket_reply(ctx, text, data=None):
    if _provider_admin(ctx):
        from . import provider_tickets
        return provider_tickets.preview(ctx, text, data)


@callback("prov:", prefix=True)
def cb_providers(ctx, data):
    if not _provider_admin(ctx) or type(getattr(ctx, "message_id", None)) is not int:
        return None
    from . import exit_tasks
    if isinstance(data, str) and (data == "prov:exit" or data.startswith("prov:exit:")):
        with _PROVIDER_LOCK:
            _PROVIDER_REVIEWS.pop((ctx.chat_id, ctx.message_id), None)
        return exit_tasks.route(ctx, data)
    exit_tasks.forget(ctx)
    if data == "prov:tickets" or re.fullmatch(r"prov:ticket:[0-9a-f]{24}", str(data)):
        from . import provider_tickets
        return provider_tickets.route(ctx, data)
    match = re.fullmatch(r"prov:(list|profiles|show|review|yes|no):([0-9a-f]+)(?::([0-9a-f]{24}))?", str(data))
    if not match:
        return None
    action, ref, nonce = match.groups()
    if not re.fullmatch(r"[0-9]{1,5}" if action in ("list", "profiles") else _JOB_ID, ref) or bool(nonce) != (action == "yes"):
        return None
    return _provider_route(ctx, action, ref, nonce)


def _provider_route(ctx, action, ref, nonce=None):
    lang = _ctx_lang(ctx)
    with _PROVIDER_LOCK:
        review = _PROVIDER_REVIEWS.pop((ctx.chat_id, getattr(ctx, "message_id", None)), None)
    try:
        from ..exit_providers import control, sessions
        if action == "profiles":
            return _profiles_page(ctx, sessions.list_status(), int(ref))
        overview = control.overview()
        jobs = [j for j in overview["jobs"] if isinstance(j, dict) and _provider_profile(j)
                and re.fullmatch(_JOB_ID, str(j.get("job_id")))]
    except (ImportError, OSError, KeyError, TypeError, ValueError, RuntimeError, sqlite3.Error):
        return ctx.reply(_provider_text(lang, "failed"), preview=False)
    if action == "list":
        return _provider_page(ctx, jobs, overview.get("browser") or {}, int(ref))
    job = next((j for j in jobs if j["job_id"] == ref), None)
    if not job:
        return ctx.reply(_provider_text(lang, "stale"), preview=False)
    if action in ("show", "review"):
        return _provider_details(ctx, job, review=action == "review")
    approve = action == "yes"
    if not _provider_ready(job) or (approve and not (
            review and secrets.compare_digest(review[0], nonce) and review[1] == job
            and review[2] > time.monotonic() and _provider_complete(job))):
        return _provider_details(ctx, job, notice=_provider_text(lang, "stale"))
    try:
        proof = {"approval_id": review[1]["approval_id"]} if approve else {}
        response = control.decide(ref, approve=approve, actor="telegram", **proof)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError, sqlite3.Error):
        response = {}
    if not response.get("ok") or not isinstance(response.get("job"), dict):
        return ctx.reply(_provider_text(lang, "failed"), preview=False)
    return _provider_details(ctx, response["job"])
