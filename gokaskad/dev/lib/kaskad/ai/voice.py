"""Unified Voice Transcription Pipeline for Web Panel (MediaRecorder) & Telegram (.ogg).

Supports:
- Google Gemini native inline audio understanding (``.ogg`` / ``.webm`` -> ``generateContent``)
- Groq ``whisper-large-v3-turbo`` multipart STT
- ChatGPT dictation with OAuth, or OpenAI ``whisper-1`` / ``gpt-4o-mini-transcribe`` multipart STT
- Custom Whisper-compatible endpoint (``stt_url``) for local Ollama setups
"""

import time

from ..i18n import tr
from . import providers, store

MAX_AUDIO_BYTES = 8 * 1024 * 1024  # 8 MB hard cap
MIN_AUDIO_BYTES = 32


class VoiceError(RuntimeError):
    """Sanitized voice transcription error."""

    def __init__(self, message, status=400):
        clean = store.scrub_secrets(str(message or "Voice transcription failed"))
        super(VoiceError, self).__init__(clean)
        self.message = clean
        self.status = int(status or 400)


def _chatgpt_dictation(cfg):
    # Status must never start a refresh request. Resolve credentials again when audio is submitted.
    from . import oauth
    if store.effective_auth_mode("openai", cfg) == "oauth":
        return True
    return oauth._is_openai_chatgpt_jwt("openai", store.get_api_key("openai"))[0]


def resolve_stt_backend(cfg=None):
    """Choose the best configured STT provider without requiring a second key when possible."""
    cfg = cfg or store.load_config()
    explicit = str(cfg.get("stt_provider") or "auto").strip().lower()
    # An explicit choice must never fall through to a different account.
    if explicit == "custom":
        return explicit if str(cfg.get("stt_url") or "").strip() else ""
    if explicit in ("gemini", "groq", "openai"):
        return explicit if store.has_provider_credentials(explicit, cfg) else ""

    active = str(cfg.get("provider") or "gemini").strip().lower()
    if active in ("gemini", "groq", "openai") and store.has_provider_credentials(active, cfg):
        return active

    for candidate in ("gemini", "groq", "openai"):
        if store.has_provider_credentials(candidate, cfg):
            return candidate

    if cfg.get("stt_url"):
        return "custom"
    return ""


def stt_capabilities(cfg=None):
    cfg = cfg or store.load_config()
    bstat = store.budget_status(cfg)
    backend = resolve_stt_backend(cfg)
    return {
        "available": bool(backend) and not bstat["exhausted"],
        "configured": bool(backend),
        "budget_exhausted": bool(bstat["exhausted"]),
        "backend": backend or "none",
        "chatgpt_dictation": backend == "openai" and _chatgpt_dictation(cfg),
        "voice_scope": cfg.get("voice_scope") or "safe",
        "max_bytes": MAX_AUDIO_BYTES,
    }


def transcribe_audio(audio_bytes, mime_type="audio/ogg", channel="web", cfg=None, draft=False):
    """Validate and transcribe spoken audio bytes, updating token meter & last_voice."""
    if not isinstance(audio_bytes, (bytes, bytearray)):
        raise VoiceError("Audio payload must be binary bytes", status=400)
    raw = bytes(audio_bytes)
    if len(raw) < MIN_AUDIO_BYTES:
        raise VoiceError("Audio clip is empty or too short", status=400)
    if len(raw) > MAX_AUDIO_BYTES:
        raise VoiceError("Audio clip exceeds 8 MB limit", status=413)

    clean_mime = str(mime_type or "audio/ogg").split(";")[0].strip().lower() or "audio/ogg"
    if clean_mime not in providers._AUDIO_FORMATS:
        raise VoiceError(tr("ai.err.stt_format"), status=415)

    cfg = cfg or store.load_config()
    bstat = store.budget_status(cfg)
    if bstat["exhausted"]:
        raise VoiceError(
            store.budget_error(bstat),
            status=429,
        )
    backend = resolve_stt_backend(cfg)
    if not backend:
        raise VoiceError(tr("ai.err.stt_not_configured"), status=400)

    try:
        with store.billing_slot() as status:
            if status["exhausted"]:
                raise VoiceError(store.budget_error(status), status=429)
            if backend == "gemini":
                res = providers.transcribe_gemini_inline(raw, mime_type=clean_mime, cfg=cfg)
            else:
                res = providers.transcribe_whisper_compat(raw, mime_type=clean_mime, provider=backend, cfg=cfg)
            tokens = int(res.get("tokens") or 0)
            store.add_tokens(tokens)
    except store.BillingBusyError:
        raise VoiceError(tr("ai.err.busy"), status=503)
    except providers.ProviderError as exc:
        raise VoiceError(exc.message, status=exc.status or 502)

    transcript = store.scrub_secrets(str(res.get("text") or "").strip())
    now_ts = int(time.time())
    last_voice = {
        "ts": now_ts,
        "channel": str(channel or "web"),
        "provider": str(res.get("provider") or backend),
        "text": transcript[:240],
    }
    if not draft and cfg.get("memory_enabled", True):
        store.save_config({"last_voice": last_voice})
    return {
        "ok": True,
        "text": transcript,
        "provider": str(res.get("provider") or backend),
        "model": str(res.get("model") or ""),
        "tokens": tokens,
        "voice_scope": cfg.get("voice_scope") or "safe",
    }
