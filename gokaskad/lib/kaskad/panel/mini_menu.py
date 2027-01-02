"""Render the private bot menu without using Telegram's transport or chat state."""
import html
import re
import secrets
import threading
import time
from types import SimpleNamespace

from .. import sysrun
from ..bot import data, menus, probe, registry
from ..bot.app import Context
from ..bot.lang import server_lang
from ..gw import model
from .routes import HttpError


def overview():
    state, live = data.state_doc(), data.live_doc()
    ts = live.get("ts")
    fresh = isinstance(ts, (int, float)) and -30 <= time.time() - ts <= 120
    devices, exits = live.get("devices"), live.get("exits")
    stats = {"users": len(model.users(state)) if state else None, "fresh": fresh}
    if fresh and isinstance(devices, dict):
        stats["online"] = sum(1 for d in devices.values() if isinstance(d, dict) and d.get("online"))
    if fresh and isinstance(exits, dict):
        rows = [e for e in exits.values() if isinstance(e, dict) and e.get("enabled", True)]
        stats.update(exits=len(rows), usable=sum(1 for e in rows if e.get("state") in ("ok", "alive")
                                                or (not e.get("state") and e.get("alive"))))
    return stats


def _plain(text):
    # Strip Telegram formatting BEFORE unescaping user-supplied names. The client uses textContent.
    return html.unescape(re.sub(r"<[^>]*>", "", str(text))).strip()


class _Context(Context):
    def send(self, text, markup=None, preview=True, protect=False):
        if protect:
            raise HttpError(403, "Telegram only")
        self.app.output.append((_plain(text), markup or {}))

    def edit(self, message_id, text, markup=None, preview=True):
        self.send(text, markup, preview)

    def job(self, name, fn):
        fn()
        return True


class Menu:
    """One-use button references, scoped to this login and this screen. No callback strings from clients."""
    def __init__(self):
        self.lock = threading.Lock()
        self.choices = {}
        self.dialog = (None, None, False)
        self.deadline = 0

    def set(self, chat, state, data=None):
        self.dialog = (state, data or {}, False)

    def get(self, chat):
        return self.dialog

    def clear(self, chat):
        self.dialog = (None, None, False)

    def choice(self, value):
        ref = secrets.token_urlsafe(16)
        self.choices[ref] = value
        return ref

    def home(self):
        self.clear(None)
        items = {v for row in menus.main_inline() for _, v in row} - {"sw_reply"}
        items.update(("gwp", "gwx", "gwt:-"))
        return dict(home=True, choices={v: self.choice(v) for v in sorted(items)}, stats=overview())

    def render(self, uid, cfg, obj):
        if not self.lock.acquire(blocking=False):
            raise HttpError(409, "Busy")
        try:
            ref = obj.get("id")
            if ref is not None and (not isinstance(ref, str) or ref not in self.choices
                                    or time.monotonic() > self.deadline):
                raise HttpError(409, "Expired")
            value = self.choices.get(ref, "m")
            self.choices.clear()
            self.deadline = time.monotonic() + 600
            if value == "m":
                return self.home()
            return self._dispatch(uid, cfg, value, obj.get("text"))
        finally:
            self.lock.release()

    def _dispatch(self, uid, cfg, value, text):
        registry.load()
        # Links that sign into the full panel, profile/QR delivery and bot settings belong in the private chat.
        if value in ("gwl", "shr", "sdps", "sdpr", "lang") or value.startswith(("gwi:", "gwis:", "p60:")):
            self.clear(uid)
            return {"private_chat": True, "command": "/lang" if value == "lang" else "/menu"}
        runner = sysrun.default_runner()
        stop = threading.Event()
        app = SimpleNamespace(cfg=cfg, runner=runner, output=[], dialogs=self, clock=time.time, monitor=None,
                              stop_event=stop, sleep=stop.wait, prober=probe.Prober(runner),
                              lang=lambda: server_lang(cfg), my_ip=model.public_host(data.state_doc()))
        ctx = _Context(app, uid, user_id=uid)
        if value == "@input":
            state, args, _ = self.dialog
            fn = registry.STATES.get(state)
            if not fn or not isinstance(text, str) or not 0 < len(text.strip()) <= 4096:
                raise HttpError(400, "Input")
            fn(ctx, text.strip(), args)
        else:
            value = value[:-4] if value.endswith("_new") else value
            fn, keep = registry.find_callback(value)
            if not fn:
                raise HttpError(409, "Expired")
            if not keep:
                self.clear(uid)
            fn(ctx, value)
        buttons = []
        for _, markup in app.output:
            for row in markup.get("inline_keyboard", ()):
                for item in row:
                    cb = item.get("callback_data")
                    if not cb or cb == "noop" or (cb == "m" and len(row) == 1 and item["text"] == menus.back_row()[0][0]):
                        continue
                    buttons.append({"label": item["text"], "id": self.choice(cb), "cancel": cb == "m"})
        return dict(text="\n\n".join(msg for msg, _ in app.output), buttons=buttons,
                    input=self.choice("@input") if self.dialog[0] else None)
