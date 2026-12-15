// Both chat composers own their authentication and Send button. This module only writes drafts.
"use strict";
(() => {
  const script = document.currentScript?.src;
  const FRAMES_PER_SECOND = 50, LIMIT = 60 * FRAMES_PER_SECOND;
  // Telegram's API reads at most 1 MiB, even if a slow provider leaves a long backlog.
  const MAX_PART = 30 * FRAMES_PER_SECOND;

  function wav(frames) {
    const length = frames.length * 640;
    const header = new DataView(new ArrayBuffer(44));
    header.setUint32(0, 0x52494646);
    header.setUint32(4, 36 + length, true);
    header.setUint32(8, 0x57415645);
    header.setUint32(12, 0x666d7420);
    header.setUint32(16, 16, true);
    header.setUint16(20, 1, true);
    header.setUint16(22, 1, true);
    header.setUint32(24, 16000, true);
    header.setUint32(28, 32000, true);
    header.setUint16(32, 2, true);
    header.setUint16(34, 16, true);
    header.setUint32(36, 0x64617461);
    header.setUint32(40, length, true);
    return new Blob([header, ...frames], {type:"audio/wav"});
  }

  window.KaskadDictation = function ({field, lang, browserConsent, transcribe, onText, onStatus, onEnd}) {
    let ended = false, stopping = false, started, timer, request, stream, rec, ctx, node, speech;
    let mode = "starting", from = 0, heard = 0, sent = 0, preview = null;
    let elapsed = 0, sentAt = 0, firstVoice = 0, emptyThrough = 0, written = false;
    const frames = [], energy = [];
    const original = field.value;
    let rendered = original, draft = original;
    // Keep manual edits to the original draft on Discard. Only a still-untouched interim
    // result may be replaced. Once edited, it becomes the user's version of that audio.
    function edited() {
      const value = field.value;
      if (value === rendered) return;
      let start = 0, tail = 0;
      while (start < value.length && value[start] === rendered[start]) ++start;
      while (tail < Math.min(value.length, rendered.length) - start &&
             value[value.length - 1 - tail] === rendered[rendered.length - 1 - tail]) ++tail;
      if (start < draft.length || rendered.length === draft.length) {
        draft = value.slice(0, value.length - tail) + draft.slice(rendered.length - tail);
      }
      if (preview && !value.endsWith(preview.suffix)) {
        from = preview.end;
        preview = null;
      }
      rendered = value;
    }
    field.addEventListener("input", edited);

    function write(text, interimEnd) {
      edited();
      const start = field.value.length - (preview?.suffix.length || 0);
      const prefix = field.value.slice(0, start);
      const suffix = (prefix && !/\s$/.test(prefix) ? " " : "") + text.trim();
      if (field.maxLength > 0 && start + suffix.length > field.maxLength) {
        finish("full");
        return;
      }
      const atEnd = field.selectionStart === field.value.length;
      field.setRangeText(suffix, start, field.value.length, atEnd ? "end" : "preserve");
      rendered = field.value;
      preview = interimEnd ? {end:interimEnd, suffix} : null;
      written = true;
      onText();
      if (atEnd) field.scrollTop = field.scrollHeight;
    }

    function release() {
      clearTimeout(timer);
      if (node) {
        node.port.onmessage = null;
        node.disconnect();
        node = null;
      }
      if (ctx) {
        ctx.close().catch(() => {});
        ctx = null;
      }
      stream?.getTracks().forEach(track => track.stop());
      stream = null;
    }

    function finish(reason = "", message = "", discard = false) {
      if (ended) return;
      ended = true;
      field.removeEventListener("input", edited);
      if (discard) {
        edited();
        field.value = draft;
      }
      request?.abort();
      if (speech) {
        try { speech.abort(); } catch (_) { /* already stopped */ }
      }
      if (rec?.state === "recording") rec.stop();
      release();
      frames.length = 0;
      onEnd(reason, message, discard);
    }

    function clock(next) {
      mode = next;
      started = Date.now();
      const tick = () => {
        if (ended || stopping) return;
        const sec = Math.floor((Date.now() - started) / 1000);
        if (sec >= 60) return stop();
        onStatus(mode, sec);
        timer = setTimeout(tick, 1000);
      };
      tick();
    }

    async function upload(blob, end, provisional = false) {
      const first = from;
      const ctrl = new AbortController();
      request = ctrl;
      const timeout = setTimeout(() => ctrl.abort(), 50000);
      try {
        const text = await transcribe(blob, ctrl.signal);
        if (ended) return;
        if (typeof text !== "string" || !text.trim()) throw Object.assign(Error(), {status:422});
        edited();
        if (from !== first) {
          // A correction landed during refinement. Request just the remaining speech.
          sent = from;
        } else {
          write(text, provisional ? end : 0);
          if (!provisional) from = end;
        }
      } catch (error) {
        if (ended) return;
        const code = error.status;
        if (code === 422) {
          // A short first preview may need more context. Never keep resubmitting
          // increasingly large spans of noise when the provider hears no words.
          emptyThrough = end;
          if (!provisional || stopping) {
            from = end;
            preview = null;
          }
        } else if (!stopping && (!code || code >= 500)) {
          mode = "after";
          onStatus(mode, Math.floor((Date.now() - started) / 1000));
        } else {
          finish(code ? "failed" : "network", code ? error.message : "");
        }
      } finally {
        clearTimeout(timeout);
        request = null;
        if (!ended) pump();
      }
    }

    // No parallel uploads or repeat pass over the full recording. The first 1.2 s preview
    // may be refined once with the rest of that phrase. Later uploads are disjoint.
    function pump() {
      if (ended || request) return;
      if (stopping && (!heard || heard <= (preview?.end || from) || heard <= emptyThrough)) {
        finish(written ? "" : "empty");
        return;
      }
      const count = frames.length;
      const pause = count - heard >= 16;
      if (!stopping) {
        if (pause && preview && heard <= preview.end) {
          from = preview.end;
          preview = null;
        }
        if (mode !== "live" || heard <= sent || elapsed - sentAt < (sent ? 120 : 30)) return;
        if (!pause && (sent ? count - from < 200 : count - firstVoice < 60)) return;
      }
      let end = Math.min(count, from + MAX_PART);
      const provisional = !sent && !stopping && !pause;
      if (!provisional && (!stopping && !pause || end < count)) {
        // Prefer the quietest boundary in the last 400 ms of uninterrupted speech.
        const boundary = end;
        for (let i = boundary - 20; i < boundary; ++i) {
          if (energy[i] < energy[end - 1]) end = i + 1;
        }
      }
      sent = end;
      sentAt = elapsed;
      upload(wav(frames.slice(from, end)), end, provisional);
    }

    function capture(frame) {
      if (ended || stopping) return;
      ++elapsed;
      let power = 0;
      for (let i = 0; i < frame.length; ++i) power += frame[i] * frame[i];
      // The wall clock includes pauses. Keep up to 400 ms of quiet between phrases.
      const voiced = power > frame.length * 130 * 130;
      if (voiced || frames.length - heard < 20) {
        frames.push(frame);
        energy.push(power);
        if (voiced) {
          if (!heard) firstVoice = frames.length - 1;
          heard = frames.length;
        }
      }
      if (elapsed >= LIMIT) stop();
      else pump();
    }

    async function live() {
      const Audio = window.AudioContext || window.webkitAudioContext;
      if (!Audio || !window.AudioWorkletNode || !script) return false;
      let deadline;
      try {
        ctx = new Audio();
        if (!ctx.audioWorklet || ctx.sampleRate < 16000) throw Error();
        const url = new URL("ai-mic-worklet.js", script);
        url.search = new URL(script).search;
        // Some WebViews keep resume() pending even after granting microphone access.
        await Promise.race([
          Promise.all([ctx.resume(), ctx.audioWorklet.addModule(url.href)]),
          new Promise((_, reject) => { deadline = setTimeout(reject, 3000); })
        ]);
        if (ended) return false;
        // Do not treat frames from an older, native-rate processor as 16 kHz PCM.
        node = new AudioWorkletNode(ctx, "kaskad-mic-16k-v2");
        node.port.onmessage = ev => capture(ev.data);
        node.onprocessorerror = () => finish("unsupported");
        ctx.createMediaStreamSource(stream).connect(node).connect(ctx.destination);
        return true;
      } catch (_) {
        if (node) node.disconnect();
        node = null;
        if (ctx) ctx.close().catch(() => {});
        ctx = null;
        return false;
      } finally {
        clearTimeout(deadline);
      }
    }

    function afterRecording() {
      if (!window.MediaRecorder) return finish("unsupported");
      const mime = ["audio/webm;codecs=opus","audio/ogg;codecs=opus","audio/webm","audio/mp4"]
        .find(type => MediaRecorder.isTypeSupported?.(type));
      rec = new MediaRecorder(stream, {audioBitsPerSecond:24000, ...(mime ? {mimeType:mime} : {})});
      const parts = [];
      rec.ondataavailable = ev => { if (!ended && ev.data.size) parts.push(ev.data); };
      rec.onerror = () => finish("empty");
      rec.onstop = () => {
        if (ended) return;
        if (!stopping) stop();
        if (!parts.length) return finish("empty");
        heard = 1;
        upload(new Blob(parts, {type:parts[0].type || rec.mimeType || "audio/webm"}), 1);
      };
      rec.start();
      clock("after");
    }

    function browser(Speech) {
      if (!window.confirm(browserConsent)) return finish();
      speech = new Speech();
      speech.lang = lang === "en" ? "en-US" : "ru-RU";
      speech.interimResults = true;
      speech.continuous = true;
      speech.onresult = ev => {
        if (ended) return;
        edited();
        const stable = [], provisional = [];
        for (let i = from; i < ev.results.length; ++i) {
          const result = ev.results[i];
          (result.isFinal ? stable : provisional).push(result[0].transcript.trim());
        }
        if (stable.join("").trim()) {
          write(stable.join(" "));
          from += stable.length;
          heard = 1;
        }
        if (!ended && provisional.join("").trim()) {
          write(provisional.join(" "), ev.results.length);
          heard = 1;
        }
      };
      speech.onerror = ev => finish(/not-allowed/.test(ev.error) ? "denied" :
        ev.error === "network" ? "network" : "empty");
      speech.onend = () => finish(heard ? "" : "empty");
      speech.start();
      clock("browser");
    }

    function stop() {
      if (ended || stopping || mode === "starting") return;
      stopping = true;
      clearTimeout(timer);
      onStatus("finishing");
      if (speech) {
        timer = setTimeout(() => finish(heard ? "" : "empty"), 4000);
        try { speech.stop(); } catch (_) { finish(heard ? "" : "empty"); }
        return;
      }
      if (rec?.state === "recording") rec.stop();
      release();
      if (!rec) pump();
    }

    async function start(cap) {
      if (ended) return;
      try {
        if (!cap) return finish("network");
        if (cap.budget_exhausted) return finish("limit");
        if (!cap.available) {
          const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
          if (Speech && cap.configured === false) return browser(Speech);
          return finish("unsupported");
        }
        if (!navigator.mediaDevices?.getUserMedia) return finish("unsupported");
        const audio = await navigator.mediaDevices.getUserMedia({audio:true});
        if (ended) return audio.getTracks().forEach(track => track.stop());
        stream = audio;
        stream.getAudioTracks().forEach(track => track.addEventListener("ended", () => {
          if (mode === "starting") finish("empty");
          else stop();
        }));
        const ok = await live();
        if (ended) return;
        if (ok) clock("live");
        else afterRecording();
      } catch (e) {
        finish(/NotAllowedError|SecurityError/.test(e.name) ? "denied" : "unsupported");
      }
    }
    return {start, stop, cancel:(discard = false) => finish("", "", discard)};
  };
})();
