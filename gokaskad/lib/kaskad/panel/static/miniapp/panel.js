// Runs only in the embedded K3 document, before boot.js. The Telegram
// credential stays in the parent. No cookie, local storage or URL carries it.
"use strict";
(() => {
  let bridge;
  try { bridge = window.parent.attachK3Panel(window); } catch (_) {}
  if (!bridge) {
    // A bookmarked frame has no WebApp initData. Never show a password form.
    location.replace("../");
    return;
  }
  window.KaskadTelegram = bridge;
  // Lazy pages use fetch too. The parent accepts only this frame's own API
  // prefix and refuses redirects, including redirects to the admin panel.
  window.fetch = (url, init) => bridge.request(new URL(url, location.href).href, init);

  // EventSource cannot send a session header. Read the same named events
  // emitted by panel/sse.py. The panel owns retry/backoff and fallback polling.
  class TelegramEvents extends EventTarget {
    constructor(url) {
      super();
      this.readyState = 0;
      this.controller = new AbortController();
      this.onLeave = () => this.close();
      window.addEventListener("pagehide", this.onLeave, {once: true});
      this.read(url);
    }
    close() {
      this.readyState = 2;
      window.removeEventListener("pagehide", this.onLeave);
      this.controller.abort();
    }
    async read(url) {
      try {
        const res = await fetch(url, {headers: {Accept: "text/event-stream"}, signal: this.controller.signal});
        if (!res.ok || !res.headers.get("content-type")?.startsWith("text/event-stream")) throw Error();
        const reader = res.body.getReader(), decoder = new TextDecoder();
        if (this.readyState === 2) return;
        this.readyState = 1;
        this.onopen?.();
        let pending = "";
        while (this.readyState === 1) {
          const {done, value} = await reader.read();
          if (done || this.readyState !== 1) break;
          const parts = (pending + decoder.decode(value, {stream: true})).split("\n\n");
          pending = parts.pop();
          for (const part of parts) {
            const event = /^event: (live|state|alert|action)\ndata: ([\s\S]+)$/.exec(part);
            if (event) this.dispatchEvent(new MessageEvent(event[1], {data: event[2]}));
          }
        }
      } catch (_) { /* closed, network lost, or no streaming response support */ }
      if (this.readyState !== 2) {
        this.close();
        this.onerror?.();
      }
    }
  }
  window.EventSource = window.ReadableStream && window.TextDecoder ? TelegramEvents : null;
})();
