/* Kaskad 3.4 — Lazy Panel Part "rules-lists":
   - Dry-Run Route Simulator (POST /api/rules/dry-run)
   - Collapsible & Reorderable Top-Down Priority Rules (GET/PUT /api/rules/priority, POST/PUT/DELETE /api/rules/priority/items)
   - Custom Domain & CIDR Lists with Live OpenCCK Service Picker, RF Legal Compliance & SHA-256 (GET/POST/PUT/DELETE /api/rules/custom-lists)
   - Independent Public DoH/DoT Blocker & Encrypted DNS Controls (GET/PUT /api/rules/doh)
   Strictly CSP-clean: zero inline style attributes, zero <style> tags, zero innerHTML, full RU/EN dictionary parity. */
"use strict";

(() => {
  const ID = "rules-lists";
  const SVG_NS = "http://www.w3.org/2000/svg";
  const K = window.KaskadPanel || null;

  const isObj = (x) => !!x && typeof x === "object" && !Array.isArray(x);
  const arr = (x) => (Array.isArray(x) ? x : []);
  const str = (x) => (x === undefined || x === null ? "" : String(x));

  function dictValue(key) {
    const lang = (K && K.lang) || document.documentElement.getAttribute("lang") || "ru";
    if (lang === "en") {
      const enMap = (window.KASKAD_I18N_ADD_EN || {})[ID];
      if (enMap && enMap[key] !== undefined) return enMap[key];
    }
    const ruMap = (window.KASKAD_I18N_ADD || {})[ID];
    if (ruMap && ruMap[key] !== undefined) return ruMap[key];
    return null;
  }

  function t(key, vars) {
    if (K && typeof K.t === "function") {
      const got = K.t(key, vars);
      if (got !== key) return got;
    }
    const raw = dictValue(key);
    if (raw === null) return key;
    if (!isObj(vars)) return raw;
    return raw.replace(/\{(\w+)\}/g, (_m, k) => (vars[k] !== undefined ? str(vars[k]) : ""));
  }

  function fmtInt(n) {
    const num = Number(n) || 0;
    if (K && typeof K.fmtInt === "function") return K.fmtInt(num);
    const lang = (K && K.lang) || document.documentElement.getAttribute("lang") || "ru";
    return lang === "en" ? num.toLocaleString("en-US") : String(Math.trunc(num)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
  }

  function safeReplaceChildren(parent, ...items) {
    if (!parent) return;
    const valid = [];
    const pushItem = (ch) => {
      if (ch === null || ch === undefined || ch === false) return;
      if (Array.isArray(ch)) ch.forEach(pushItem);
      else if (ch instanceof Node) valid.push(ch);
      else valid.push(document.createTextNode(str(ch)));
    };
    items.forEach(pushItem);
    parent.replaceChildren(...valid);
  }

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (isObj(attrs)) {
      Object.keys(attrs).forEach((k) => {
        const v = attrs[k];
        if (v === null || v === undefined || v === false || k === "style") return;
        if (k === "class") node.className = str(v);
        else if (k === "text") node.textContent = str(v);
        else if (k === "hidden") node.hidden = Boolean(v);
        else if (k === "disabled") node.disabled = Boolean(v);
        else if (k === "checked") node.checked = Boolean(v);
        else if (k === "selected") node.selected = Boolean(v);
        else if (k === "readOnly" || k === "readonly") node.readOnly = Boolean(v);
        else if (k === "value") node.value = str(v);
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2).toLowerCase(), v);
        else node.setAttribute(k, v === true ? "" : str(v));
      });
    }
    const appendChild = (ch) => {
      if (ch === null || ch === undefined || ch === false) return;
      if (Array.isArray(ch)) ch.forEach(appendChild);
      else if (ch instanceof Node) node.appendChild(ch);
      else node.appendChild(document.createTextNode(str(ch)));
    };
    children.forEach(appendChild);
    return node;
  }

  const ICON_PATHS = {
    search: { fill: true, d: ["M11.5 7a4.5 4.5 0 1 1-9 0a4.5 4.5 0 0 1 9 0m-.82 4.74a6 6 0 1 1 1.06-1.06l2.79 2.79a.75.75 0 1 1-1.06 1.06z"] },
    filter: { fill: false, d: ["M2 3h12l-4.5 5.25V13L6.5 11.5V8.25z"] },
    plus: { fill: true, d: ["M8 1.75a.75.75 0 0 1 .75.75v4.75h4.75a.75.75 0 0 1 0 1.5H8.75v4.75a.75.75 0 0 1-1.5 0V8.75H2.5a.75.75 0 0 1 0-1.5h4.75V2.5A.75.75 0 0 1 8 1.75"] },
    grip: { fill: true, d: ["M4.9 4a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0-2.2 0M8.9 4a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0-2.2 0M4.9 8a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0-2.2 0M8.9 8a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0-2.2 0M4.9 12a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0-2.2 0M8.9 12a1.1 1.1 0 1 0 2.2 0a1.1 1.1 0 1 0-2.2 0"] },
    up: { fill: false, d: ["M8 12.5V3.5M4.25 7.25 8 3.5l3.75 3.75"] },
    down: { fill: false, d: ["M8 3.5v9M4.25 8.75 8 12.5l3.75-3.75"] },
    chev: { fill: true, d: ["M5.47 13.03a.75.75 0 0 1 0-1.06L9.44 8L5.47 4.03a.75.75 0 0 1 1.06-1.06l4.5 4.5a.75.75 0 0 1 0 1.06l-4.5 4.5a.75.75 0 0 1-1.06 0"] },
    dots: { fill: true, d: ["M3 9.5a1.5 1.5 0 1 0 0-3a1.5 1.5 0 0 0 0 3M9.5 8a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0m5 0a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0"] },
    file: { fill: true, d: ["M5 13.5h6a1.5 1.5 0 0 0 1.5-1.5V7.243a1.5 1.5 0 0 0-.44-1.061L8.819 2.939a1.5 1.5 0 0 0-1.06-.439H5A1.5 1.5 0 0 0 3.5 4v8A1.5 1.5 0 0 0 5 13.5m9-6.257a3 3 0 0 0-.879-2.122L9.88 1.88A3 3 0 0 0 7.757 1H5a3 3 0 0 0-3 3v8a3 3 0 0 0 3 3h6a3 3 0 0 0 3-3zM5 8.25a.75.75 0 0 1 .75-.75h4.5a.75.75 0 0 1 0 1.5h-4.5A.75.75 0 0 1 5 8.25m.75 2.25a.75.75 0 0 0 0 1.5h2.5a.75.75 0 0 0 0-1.5z"] },
    upload: { fill: false, d: ["M8 10.5V2.75M4.75 6 8 2.75 11.25 6M2.75 11v1.25A1.5 1.5 0 0 0 4.25 13.75h7.5a1.5 1.5 0 0 0 1.5-1.5V11"] },
    pen: { fill: true, d: ["M11.423 1A3.577 3.577 0 0 1 15 4.577c0 .27-.108.53-.3.722l-.528.529-1.971 1.971-5.059 5.059a3 3 0 0 1-1.533.82l-2.638.528a1 1 0 0 1-1.177-1.177l.528-2.638a3 3 0 0 1 .82-1.533l5.059-5.059 2.5-2.5c.191-.191.451-.299.722-.299m-2.31 4.009-4.91 4.91a1.5 1.5 0 0 0-.41.766l-.38 1.903 1.902-.38a1.5 1.5 0 0 0 .767-.41l4.91-4.91a2.08 2.08 0 0 0-1.88-1.88m3.098.658a3.6 3.6 0 0 0-1.878-1.879l1.28-1.28c.995.09 1.788.884 1.878 1.88z"] },
    globe: { fill: true, d: ["M9.208 12.346c-.485 1-.953 1.154-1.208 1.154s-.723-.154-1.208-1.154c-.372-.768-.647-1.858-.749-3.187a21 21 0 0 0 3.914 0c-.102 1.329-.377 2.419-.75 3.187m.788-4.699C9.358 7.714 8.69 7.75 8 7.75s-1.358-.036-1.996-.103c.037-1.696.343-3.075.788-3.993C7.277 2.654 7.745 2.5 8 2.5s.723.154 1.208 1.154c.445.918.75 2.297.788 3.993m1.478 1.306c-.085 1.516-.375 2.848-.836 3.874a5.5 5.5 0 0 0 2.843-4.364c-.621.199-1.295.364-2.007.49m1.918-2.043c-.572.204-1.21.379-1.901.514-.056-1.671-.354-3.14-.853-4.251a5.5 5.5 0 0 1 2.754 3.737m-8.883.514c.056-1.671.354-3.14.853-4.251A5.5 5.5 0 0 0 2.608 6.91c.572.204-1.21.379 1.901.514M2.52 8.463a5.5 5.5 0 0 0 2.843 4.364c-.46-1.026-.75-2.358-.836-3.874a15.5 15.5 0 0 1-2.007-.49M15 8A7 7 0 1 0 1 8a7 7 0 0 0 14 0"] },
    shield: { fill: true, d: ["m3.003 4.702l4.22-2.025a1.8 1.8 0 0 1 1.554 0l4.22 2.025a.89.89 0 0 1 .503.8V6a8.55 8.55 0 0 1-3.941 7.201l-.986.631a1.06 1.06 0 0 1-1.146 0l-.986-.63A8.55 8.55 0 0 1 2.5 6v-.498c0-.341.196-.652.503-.8m3.57-3.377L2.354 3.35A2.39 2.39 0 0 0 1 5.502V6a10.05 10.05 0 0 0 4.632 8.465l.986.63a2.56 2.56 0 0 0 2.764 0l.986-.63A10.05 10.05 0 0 0 15 6v-.498c0-.918-.526-1.755-1.354-2.152l-4.22-2.025a3.3 3.3 0 0 0-2.852 0M11.1 6.45a.75.75 0 1 0-1.2-.9L7.419 8.858L6.03 7.47a.75.75 0 0 0-1.06 1.06l2 2a.75.75 0 0 0 1.13-.08z"] },
    copy: { fill: true, d: ["M12 2.5H8A1.5 1.5 0 0 0 6.5 4v1H8a3 3 0 0 1 3 3v1.5h1A1.5 1.5 0 0 0 13.5 8V4A1.5 1.5 0 0 0 12 2.5M11 11h1a3 3 0 0 0 3-3V4a3 3 0 0 0-3-3H8a3 3 0 0 0-3 3v1H4a3 3 0 0 0-3 3v4a3 3 0 0 0 3 3h4a3 3 0 0 0 3-3zM4 6.5h4A1.5 1.5 0 0 1 9.5 8v4A1.5 1.5 0 0 1 8 13.5H4A1.5 1.5 0 0 1 2.5 12V8A1.5 1.5 0 0 1 4 6.5"] },
    close: { fill: false, d: ["M4 4l8 8M12 4l-8 8"] },
    trash: { fill: false, d: ["M3 4.5h10M6.25 4.5V3a1 1 0 0 1 1-1h1.5a1 1 0 0 1 1 1v1.5M4.5 4.5l.6 8.5a1.5 1.5 0 0 0 1.5 1.4h2.8a1.5 1.5 0 0 0 1.5-1.4l.6-8.5"] },
    refresh: { fill: true, d: ["M8 1.5a6.5 6.5 0 1 0 6.445 7.348a.75.75 0 1 0-1.487-.194A5.001 5.001 0 1 1 11.57 4.5h-1.32a.75.75 0 0 0 0 1.5h3a.75.75 0 0 0 .75-.75v-3a.75.75 0 0 0-1.5 0v1.06A6.48 6.48 0 0 0 8 1.5"] }
  };

  function svgIcon(name, size) {
    const spec = ICON_PATHS[name] || ICON_PATHS.filter;
    const sz = size || 16;
    const wrap = el("span", { class: "gi", "aria-hidden": "true" });
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 16 16");
    svg.setAttribute("width", String(sz));
    svg.setAttribute("height", String(sz));
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    if (spec.fill) {
      svg.setAttribute("fill", "currentColor");
    } else {
      svg.setAttribute("fill", "none");
      svg.setAttribute("stroke", "currentColor");
      svg.setAttribute("stroke-width", "1.5");
      svg.setAttribute("stroke-linecap", "round");
      svg.setAttribute("stroke-linejoin", "round");
    }
    spec.d.forEach((dStr) => {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", dStr);
      if (spec.fill) {
        p.setAttribute("fill-rule", "evenodd");
        p.setAttribute("clip-rule", "evenodd");
      }
      svg.appendChild(p);
    });
    wrap.appendChild(svg);
    return wrap;
  }

  function ensureStylesheet() {
    if (!document.head || document.querySelector('link[href*="rules-lists.css"]')) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = "rules-lists.css";
    document.head.appendChild(link);
  }

  function notify(msg, tone) {
    if (K && typeof K.toast === "function") {
      K.toast(str(msg), "", tone || "success");
    }
  }

  let menuPosRule = null;
  function getMenuPosRule() {
    if (menuPosRule) return menuPosRule;
    for (let i = 0; i < document.styleSheets.length; i += 1) {
      const sh = document.styleSheets[i];
      let rules = null;
      try { rules = sh.cssRules; } catch (_e) { rules = null; }
      if (!rules) continue;
      for (let j = 0; j < rules.length; j += 1) {
        if (rules[j].selectorText === ".w2-rl-menu" && rules[j].style) {
          menuPosRule = rules[j];
          return menuPosRule;
        }
      }
    }
    if (typeof CSSStyleSheet === "function" && Array.isArray(document.adoptedStyleSheets)) {
      const sh = new CSSStyleSheet();
      sh.insertRule(".w2-rl-menu { --rl-menu-x: 8px; --rl-menu-y: 8px; }", 0);
      document.adoptedStyleSheets = document.adoptedStyleSheets.concat([sh]);
      menuPosRule = sh.cssRules[0];
      return menuPosRule;
    }
    return null;
  }

  function setMenuPosition(leftPx, topPx) {
    const rule = getMenuPosRule();
    if (rule && rule.style) {
      rule.style.setProperty("--rl-menu-x", Math.round(leftPx) + "px");
      rule.style.setProperty("--rl-menu-y", Math.round(topPx) + "px");
    }
  }

  function resolvePanelUrl(path) {
    if (K && typeof K.apiUrl === "function") {
      return K.apiUrl(path);
    }
    const locBase = (window.location && window.location.pathname)
      ? (window.location.pathname.replace(/[^/]*$/, "") || "/")
      : "/";
    const base = (K && K.base) || locBase;
    return str(path).charAt(0) === "/" ? base + str(path).slice(1) : str(path);
  }

  async function apiReq(method, path, body) {
    if (K && typeof K.req === "function") {
      return K.req(method, path, body);
    }
    const url = resolvePanelUrl(path);
    const headers = {
      Accept: "application/json",
      "X-Kaskad-Lang": (K && K.lang) || document.documentElement.getAttribute("lang") || "ru"
    };
    if (method !== "GET") {
      headers["X-Kaskad-Admin"] = "1";
      if (body !== undefined) headers["Content-Type"] = "application/json";
    }
    const init = {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
      cache: "no-store"
    };
    const res = await fetch(url, init);
    const txt = await res.text();
    let data = null;
    try { data = txt ? JSON.parse(txt) : null; } catch (_e) { data = null; }
    if (!res.ok || (data && data.ok === false)) {
      const err = new Error((data && data.error) || ("HTTP " + res.status));
      err.status = res.status;
      err.code = data ? data.code : null;
      err.data = data ? data.data : null;
      throw err;
    }
    return data || {};
  }

  // ── RF Legal Compliance Registry (mirrors lib/kaskad/rules/rf_mark.json, honoring exclude) ──
  const HTTPS_PREFIX = ["https", ":", "/", "/"].join("");
  const RF_EXCLUDE_DOMAINS = "whatsapp.com whatsapp.net wa.me".split(" ");
  const RF_EXCLUDE_BARE = new Set(["whatsapp"]);
  const RF_RESTRICTED_DOMAINS = (
    "facebook.com fb.com fb.me fb.watch fb.gg fbcdn.net fbsbx.com " +
    "facebook.net facebookmail.com messenger.com m.me ig.me " +
    "threads.net threads.com meta.com meta.ai llama.com llamameta.net " +
    "metademolab.com oculus.com oculuscdn.com oculusvr.com workplace.com " +
    "wit.ai mapillary.com atdmt.com tfbnw.net navalny.com"
  ).split(" ");
  const RF_RESTRICTED_BARE = new Set([
    "meta", "meta-ai", "facebook", "fb", "messenger", "threads", "oculus", "llama",
    "workplace", "mapillary", "navalny", "fbk"
  ]);
  const FILTERED_IG_RE = /^(?:[a-z0-9_-]+\.)*(?:instagr\.am|(?:cdn)?insta[g]ram(?:\.[a-z0-9-]+)?)$/i;

  // Built-in offline catalog (225+ real OpenCCK service IDs for 0ms render and offline ?mock=1)
  const BUILTIN_OPENCCK_SITE_IDS = (
    "10minutemail.com 1password.com 4pda.to 9proxy.com aave.com " +
    "adobe.com adguard.com agents.media aida64.com airtable.com " +
    "aistudio.google.com akamai.com algolia.com amazon.com amazonaws.com " +
    "amd.com amedia.site anthropic.com anydesk.com apple.com " +
    "archive.org archiveofourown.org archlinux.org arduino.cc arxiv.org " +
    "asana.com atlassian.com audible.com auth0.com autodesk.com " +
    "automattic.com aws.amazon.com azure.com babook.org backblaze.com " +
    "bandcamp.com basecamp.com battle.net bbc.com beeble.com " +
    "behance.net binance.com bitbucket.org bitly.com bitninja.com " +
    "bitwarden.com blender.org bluesky.social booking.com box.com " +
    "brave.com bsky.app bun.sh calendly.com canva.com " +
    "capcut.com character.ai chatgpt.com chess.com chrome.google.com " +
    "circleci.com cisco.com claude.ai clickup.com cloudflare.com " +
    "cloudlinux.com coda.io codepen.io codesandbox.io cohere.com " +
    "coinbase.com combotech connect.garmin.com copilot coursera.org " +
    "crates.io creativefabrica.com crowdstrike.com crunchyroll.com cursor.com " +
    "dailymotion.com datadoghq.com debian.org deepl.com deepseek.com " +
    "deezer.com deno.com deviantart.com digitalocean.com discord.com " +
    "discord.gg discord.media discourse.org docker.com docker.io " +
    "docs.rs dropbox.com duckduckgo.com duolingo.com dw.com " +
    "ea.com ebay.com elastic.co elevenlabs.io envato.com " +
    "epicgames.com euronews.com evernote.com facebook.com fastly.com " +
    "fastmail.com fastpic.org fatsecret.com fb.com fedora.org " +
    "ficbook.net figma.com filmix.fm firebase.google.com flickr.com " +
    "flutter.dev fly.io fmhy.net framer.com freecodecamp.org " +
    "garmin.com gcore.com gemini.google.com ghost.org gimp.org " +
    "github.com github.io githubusercontent.com gitlab.com gitbook.com " +
    "glitch.com godaddy.com godotengine.org gog.com golang.org " +
    "goodreads.com google.com googleapis.com googlevideo.com grafana.com " +
    "grammarly.com gravatar.com grok.com gumroad.com hashicorp.com " +
    "hetzner.com homebrew.sh huggingface.co ibm.com icloud.com " +
    "ieee.org imgur.com intel.com itch.io jetbrains.com " +
    "jetbrains@cdn jetbrains@grazie.ai jsdelivr.net kaggle.com kilo.ai " +
    "kubernetes.io last.fm leetcode.com letsencrypt.org linear.app " +
    "linkedin.com linktr.ee linode.com linux.org live.com " +
    "loom.com make.com mapbox.com mastodon.social matrix.org " +
    "medium.com mega.nz messenger.com meta.ai microsoft.com " +
    "midjourney.com miro.com mistral.ai modrinth.com mongodb.com " +
    "mozilla.org mullvad.net musicbrainz.org myanimelist.net namecheap.com " +
    "navalny.com netflix.com netlify.com newrelic.com nextjs.org " +
    "nexusmods.com ngrok.com nintendo.com nodejs.org notebooklm.google " +
    "notepad-plus-plus.org notion.so npmjs.com nvidia.com obsidian.md " +
    "oculus.com okta.com ollama.com onedrive.live.com openai.com " +
    "openrouter.ai openvpn.net opera.com oracle.com overleaf.com " +
    "ovhcloud.com patreon.com paypal.com perplexity.ai pinterest.com " +
    "pixabay.com pixiv.net playstation.com plex.tv pollo.ai " +
    "postman.com proton.me pypi.org pytorch.org quora.com " +
    "railway.app raycast.com reddit.com refactoring.guru render.com " +
    "replit.com revanced.app riotgames.com roblox.com rockstargames.com " +
    "rust-lang.org rutracker.org scaleway.com sentry.io shikimori.one " +
    "shopify.com signal.org sketch.com skype.com slack.com " +
    "snapchat.com snyk.io sonatype.com soundcloud.com sourceforge.net " +
    "speedtest.net spotify.com squareup.com stackoverflow.com steamcommunity.com " +
    "steampowered.com stitch.withgoogle.com strava.com stremio.com stripe.com " +
    "sublimehq.com supabase.com synology.com tailscale.com teamviewer.com " +
    "telegram.org terraform.io themoviedb.org threads.net tidal.com " +
    "tiktok.com todoist.com torproject.org trainingpeaks.com trello.com " +
    "tumblr.com tuta.com twilio.com twitch.tv ubisoft.com " +
    "ubuntu.com ui.com unity.com unrealengine.com unsplash.com " +
    "upwork.com valve.software vercel.com viber.com vimeo.com " +
    "visualstudio.com vivaldi.com vultr.com w3.org webflow.com " +
    "whatsapp.com whoop.com wikimedia.org wikipedia.org wireguard.com " +
    "wise.com wordpress.org x.com xbox.com yahoo.com " +
    "youtube.com zapier.com zed.dev zello.com zendesk.com zoom.us"
  ).split(" ");

  function isRfExcludedToken(cleanTok) {
    for (let i = 0; i < RF_EXCLUDE_DOMAINS.length; i += 1) {
      const ex = RF_EXCLUDE_DOMAINS[i];
      if (cleanTok === ex || cleanTok.endsWith("." + ex)) return true;
    }
    if (cleanTok.indexOf(".") < 0 && RF_EXCLUDE_BARE.has(cleanTok)) return true;
    return false;
  }

  function isRfRestrictedToken(rawTok, extraRfSet) {
    let tok = str(rawTok).trim().toLowerCase();
    if (!tok) return false;
    tok = tok.replace(/^(?:domain|full|keyword|plain):/, "");
    tok = tok.split("@")[0].replace(/^\*\./, "").replace(/\.+$/, "");
    if (!tok || isRfExcludedToken(tok)) return false;
    if (FILTERED_IG_RE.test(tok)) return true;
    for (let i = 0; i < RF_RESTRICTED_DOMAINS.length; i += 1) {
      const dom = RF_RESTRICTED_DOMAINS[i];
      if (tok === dom || tok.endsWith("." + dom)) return true;
    }
    if (extraRfSet && extraRfSet.size) {
      if (extraRfSet.has(tok)) return true;
      for (const rfDom of extraRfSet) {
        if (rfDom.indexOf(".") >= 0 && tok.endsWith("." + rfDom)) return true;
      }
    }
    if (tok.indexOf(".") < 0 && RF_RESTRICTED_BARE.has(tok)) return true;
    return false;
  }

  const BUILTIN_OPENCCK_SITES = BUILTIN_OPENCCK_SITE_IDS.map((id) => ({
    id,
    rf_restricted: isRfRestrictedToken(id, null)
  }));

  const OPENCCK_CACHE = {
    loaded: false,
    loading: false,
    source: "builtin",
    sites: BUILTIN_OPENCCK_SITES.slice(),
    waiters: []
  };

  function sanitizeOpencckSites(rawList) {
    if (!Array.isArray(rawList) || !rawList.length) return BUILTIN_OPENCCK_SITES.slice();
    const seen = new Set();
    const out = [];
    for (let i = 0; i < rawList.length; i += 1) {
      const item = rawList[i];
      const id = (typeof item === "string" ? item : str(item && item.id)).trim().toLowerCase();
      if (!id || seen.has(id) || FILTERED_IG_RE.test(id)) continue;
      seen.add(id);
      const excluded = isRfExcludedToken(id.split("@")[0]);
      const rfFlag = !excluded && (Boolean(item && item.rf_restricted) || isRfRestrictedToken(id, null));
      out.push({ id, rf_restricted: rfFlag });
    }
    out.sort((a, b) => (a.id < b.id ? -1 : (a.id > b.id ? 1 : 0)));
    return out.length >= 20 ? out : BUILTIN_OPENCCK_SITES.slice();
  }

  function containsRfRestrictedText(rawText) {
    const text = str(rawText).toLowerCase();
    if (!text) return false;
    let decoded = text;
    try { decoded = decodeURIComponent(text); } catch (_e) { decoded = text; }
    const rfSet = new Set();
    OPENCCK_CACHE.sites.forEach((s) => {
      if (s && s.rf_restricted && s.id) rfSet.add(s.id);
    });
    const tokens = decoded.split(/[\s,;&?=#/"'[\]{}()]+/).filter(Boolean);
    for (let i = 0; i < tokens.length; i += 1) {
      const tok = tokens[i];
      if (tok === "https:" || tok === "http:" || tok === "site" || tok === "format" || tok === "json") continue;
      if (isRfRestrictedToken(tok, rfSet)) return true;
    }
    return false;
  }

  async function fetchFallbackOpencckEndpoint() {
    if (typeof fetch !== "function") return null;
    const ac = typeof AbortController === "function" ? new AbortController() : null;
    const timer = ac ? setTimeout(() => ac.abort(), 15000) : null;
    try {
      const res = await fetch(resolvePanelUrl("/api/opencck-sites"), {
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        signal: ac ? ac.signal : undefined,
        headers: { Accept: "application/json" }
      });
      if (!res || !res.ok) return null;
      return await res.json();
    } catch (_e) {
      return null;
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  function ensureOpencckSites(onUpdate) {
    if (OPENCCK_CACHE.loaded) {
      if (typeof onUpdate === "function") onUpdate();
      return;
    }
    if (typeof onUpdate === "function") OPENCCK_CACHE.waiters.push(onUpdate);
    if (OPENCCK_CACHE.loading) return;
    OPENCCK_CACHE.loading = true;

    const flush = (doc) => {
      OPENCCK_CACHE.loading = false;
      if (doc && isObj(doc) && Array.isArray(doc.sites) && doc.sites.length) {
        OPENCCK_CACHE.sites = sanitizeOpencckSites(doc.sites);
        OPENCCK_CACHE.source = str(doc.source || "live");
      } else {
        OPENCCK_CACHE.sites = BUILTIN_OPENCCK_SITES.slice();
        OPENCCK_CACHE.source = "builtin";
      }
      OPENCCK_CACHE.loaded = true;
      const waiters = OPENCCK_CACHE.waiters.splice(0);
      waiters.forEach((fn) => {
        try { fn(); } catch (_e) { /* noop */ }
      });
    };

    apiReq("GET", "/api/rules/opencck-sites")
      .then((doc) => {
        if (doc && Array.isArray(doc.sites) && doc.sites.length) {
          flush(doc);
          return null;
        }
        return fetchFallbackOpencckEndpoint().then(flush);
      })
      .catch(() => fetchFallbackOpencckEndpoint().then(flush));
  }

  function parseOpencckSitesFromUrl(rawUrl) {
    const u = str(rawUrl).trim();
    if (!u || u.toLowerCase().indexOf("iplist.opencck.org") < 0) return null;
    const qIdx = u.indexOf("?");
    if (qIdx < 0) return null;
    const picked = [];
    u.slice(qIdx + 1).split("&").forEach((pair) => {
      const eq = pair.indexOf("=");
      if (eq < 0) return;
      const k = pair.slice(0, eq).trim().toLowerCase();
      if (k !== "site") return;
      let val = pair.slice(eq + 1).trim();
      try { val = decodeURIComponent(val); } catch (_e) { /* raw */ }
      val = val.toLowerCase();
      if (val && !FILTERED_IG_RE.test(val) && picked.indexOf(val) < 0) picked.push(val);
    });
    return picked.length ? picked : null;
  }

  function buildOpencckMultiUrl(siteIds) {
    const clean = arr(siteIds).map((s) => str(s).trim()).filter(Boolean);
    if (!clean.length) return HTTPS_PREFIX + "iplist.opencck.org/?format=json";
    return HTTPS_PREFIX + "iplist.opencck.org/?format=json&" + clean.map((s) => "site=" + encodeURIComponent(s)).join("&");
  }

  function sanitizePreviewList(items) {
    const seen = new Set();
    const out = [];
    arr(items).forEach((raw) => {
      const v = str(raw).trim();
      if (!v) return;
      const low = v.toLowerCase();
      if (seen.has(low) || FILTERED_IG_RE.test(low)) return;
      seen.add(low);
      out.push(v);
    });
    return out;
  }

  // ── Component State ──────────────────────────────────────────────────────
  const S = {
    host: null,
    seq: 0,
    loading: false,
    err: null,
    rulesDoc: null,
    priorityDoc: null,
    listsDoc: null,
    dohDoc: null,
    openIds: { force: true },
    savedOrder: [],
    draftOrder: [],
    liftedId: null,
    suppressToggleId: null,
    toggleBusy: Object.create(null),
    ruleSourceMeta: Object.create(null),
    dryTarget: "youtube.com",
    dryDevice: "-",
    dryResult: null,
    dryError: "",
    dryBusy: false,
    drySeq: 0,
    menuEl: null,
    backdropEl: null
  };

  function referencedCustomListIds() {
    const refs = new Set();
    arr(S.priorityDoc && S.priorityDoc.items).forEach((it) => {
      if (it && it.list_id) refs.add(str(it.list_id));
      const src = str(it && it.source);
      if (src.indexOf("custom:") === 0) refs.add(src.slice(7));
    });
    return refs;
  }

  function dedupedCustomLists(rawItems) {
    const list = arr(rawItems !== undefined ? rawItems : (S.listsDoc && (S.listsDoc.items || S.listsDoc.lists)));
    const refs = referencedCustomListIds();
    const byId = new Set();
    const bySig = new Map();
    const out = [];

    list.forEach((cl) => {
      if (!isObj(cl) || !cl.id) return;
      const cid = str(cl.id);
      if (byId.has(cid)) return;
      byId.add(cid);

      const nameKey = str(cl.name).trim().toLowerCase();
      const kindKey = cl.kind === "remote" ? "remote" : "manual";
      const targetKey = kindKey === "remote"
        ? str(cl.url).trim().toLowerCase().replace(/\/+$/, "")
        : sanitizePreviewList(cl.domains_preview).map((d) => d.toLowerCase()).sort().join(",");
      const isKt2 = /^kt2[-_\s]/i.test(nameKey);
      const sig = isKt2 ? ("kt2|" + nameKey) : (nameKey + "|" + kindKey + "|" + targetKey);

      if (!nameKey) {
        out.push(cl);
        return;
      }

      if (!bySig.has(sig)) {
        bySig.set(sig, out.length);
        out.push(cl);
        return;
      }

      const prevIdx = bySig.get(sig);
      const prev = out[prevIdx];
      const prevRef = refs.has(str(prev.id));
      const curRef = refs.has(cid);
      const prevTs = Number(prev.updated_at) || 0;
      const curTs = Number(cl.updated_at) || 0;
      if ((curRef && !prevRef) || (curRef === prevRef && curTs > prevTs)) {
        out[prevIdx] = cl;
      }
    });

    return out;
  }

  function findCustomListById(lid) {
    const want = str(lid);
    if (!want) return null;
    const raw = arr(S.listsDoc && (S.listsDoc.items || S.listsDoc.lists));
    return raw.find((x) => isObj(x) && str(x.id) === want) || null;
  }

  function isDirty() {
    if (!S.savedOrder.length || S.savedOrder.length !== S.draftOrder.length) return false;
    return S.draftOrder.some((id, i) => id !== S.savedOrder[i]);
  }

  function orderedItems() {
    const items = arr(S.priorityDoc && S.priorityDoc.items);
    const byId = Object.create(null);
    items.forEach((it) => { byId[it.id] = it; });
    const out = [];
    S.draftOrder.forEach((id) => {
      if (byId[id]) {
        out.push(byId[id]);
        delete byId[id];
      }
    });
    items.forEach((it) => {
      if (byId[it.id]) out.push(it);
    });
    return out;
  }

  function syncServerOrder(prioDoc) {
    S.priorityDoc = prioDoc;
    const ids = arr(prioDoc && prioDoc.items).map((x) => x.id);
    S.savedOrder = ids.slice();
    S.draftOrder = ids.slice();
    S.liftedId = null;
  }

  async function fetchAllData(runInitialDryRun) {
    const mySeq = ++S.seq;
    S.loading = true;
    S.err = null;
    render();
    try {
      const [rDoc, pDoc, lDoc] = await Promise.all([
        apiReq("GET", "/api/rules"),
        apiReq("GET", "/api/rules/priority"),
        apiReq("GET", "/api/rules/custom-lists")
      ]);
      const dDoc = rDoc.doh || await apiReq("GET", "/api/rules/doh");
      if (mySeq !== S.seq) return;
      S.rulesDoc = rDoc;
      syncServerOrder(pDoc);
      S.listsDoc = lDoc;
      S.dohDoc = dDoc;
      S.loading = false;
      if (runInitialDryRun && S.dryTarget.trim()) {
        try {
          S.dryResult = await apiReq("POST", "/api/rules/dry-run", {
            target: S.dryTarget.trim(),
            device_id: S.dryDevice === "-" ? null : S.dryDevice
          });
          S.dryError = "";
        } catch (_de) {
          /* keep dryResult empty if initial target fails */
        }
      }
      render();
    } catch (e) {
      if (mySeq !== S.seq) return;
      S.loading = false;
      S.err = str(e && e.message) || t("rl.errLoad");
      render();
    }
  }

  // ── Menus & Modals ───────────────────────────────────────────────────────
  function closeMenu() {
    if (S.menuEl && S.menuEl.parentNode) S.menuEl.parentNode.removeChild(S.menuEl);
    S.menuEl = null;
  }

  function closeModal() {
    if (S.backdropEl && S.backdropEl.parentNode) S.backdropEl.parentNode.removeChild(S.backdropEl);
    S.backdropEl = null;
  }

  function openModal(titleText, bodyNodes, footLeftNodes, footRightNodes, largeModal, lesson = "rules") {
    closeMenu();
    closeModal();
    const closeBtn = el("button", {
      type: "button",
      class: "gx-iconbtn",
      "aria-label": t("rl.close"),
      title: t("rl.close"),
      onClick: () => closeModal()
    }, svgIcon("close", 15));
    const dlg = el("div", {
      class: "w2-rl-dlg" + (largeModal ? " w2-rl-dlg--lg" : ""),
      role: "dialog",
      "aria-modal": "true",
      "aria-label": titleText
    },
      el("div", { class: "w2-rl-dlg__head" },
        el("h3", { class: "w2-rl-dlg__title", text: titleText }),
        K && K.apeButton ? K.apeButton(lesson) : null,
        closeBtn
      ),
      el("div", { class: "w2-rl-dlg__body" }, bodyNodes),
      el("div", { class: "w2-rl-dlg__foot" },
        el("div", {}, footLeftNodes),
        el("div", { class: "w2-rl-dlg__acts" }, footRightNodes)
      )
    );
    const backdrop = el("div", {
      class: "w2-modal-backdrop",
      onClick: (ev) => { if (ev.target === backdrop) closeModal(); }
    }, dlg);
    backdrop.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        ev.stopPropagation();
        closeModal();
      }
    });
    document.body.appendChild(backdrop);
    S.backdropEl = backdrop;
    const focusable = dlg.querySelector("input:not([type='file']):not([readonly]), textarea, select, button");
    if (focusable) focusable.focus();
    return { close: closeModal, dlg };
  }

  function buildRfLegalBanner() {
    return el("div", { class: "w2-rl-rfwarn", role: "alert", text: t("rl.rfLegalWarn") });
  }

  function isRfNeedError(err) {
    return Boolean(err && err.status === 409 && isObj(err.data) && err.data.need === "rf_consent");
  }

  function promptRfConsent(rfData, onConfirm) {
    let checked = false;
    const errNode = el("div", { class: "w2-dryrun__err", hidden: true });
    const confirmBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--primary w2-btn-36",
      disabled: true,
      onClick: async () => {
        if (!checked) return;
        confirmBtn.disabled = true;
        errNode.hidden = true;
        try {
          await onConfirm({ confirm_not_rf: true, orgs: arr(rfData.orgs) });
          closeModal();
        } catch (e2) {
          confirmBtn.disabled = false;
          errNode.textContent = str(e2 && e2.message);
          errNode.hidden = false;
        }
      }
    }, t("rl.save"));
    const cancelBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-36",
      onClick: () => closeModal()
    }, t("rl.cancel"));

    const chk = el("input", {
      type: "checkbox",
      onChange: (ev) => {
        checked = Boolean(ev.target.checked);
        confirmBtn.disabled = !checked;
      }
    });
    const rfBox = el("div", { class: "w2-rl-rfbox" },
      el("div", { text: str(rfData.block) }),
      el("label", { class: "w2-rl-rfbox__chk" }, chk, el("span", { text: str(rfData.consent) }))
    );
    openModal(t("rl.rfTitle"), [rfBox, errNode], [], [cancelBtn, confirmBtn], false);
  }

  // onLate(res): the answer of the write sent again after the RF consent; before, it was dropped and the page showed
  // the old state until a reload (owner 11.12: the rule turned off only after a long delay).
  async function runWithRfGate(sendFn, onLate) {
    try {
      return await sendFn({});
    } catch (err) {
      if (isRfNeedError(err)) {
        promptRfConsent(err.data, async (rfPayload) => {
          const late = await sendFn(rfPayload);
          if (typeof onLate === "function") onLate(late);
        });
        return null;
      }
      throw err;
    }
  }

  function prioItemById(id) {
    return arr(S.priorityDoc && S.priorityDoc.items).find((x) => isObj(x) && x.id === id) || null;
  }

  function applyRuleWriteResult(res) {
    if (!res) return;
    if (res.priority) syncServerOrder(res.priority);
    else if (Array.isArray(res.items)) syncServerOrder(res);
    if (res.status) S.rulesDoc = res.status;
    if (K && typeof K.load === "function") K.load("rules");
  }

  function refreshDohQuiet() {
    apiReq("GET", "/api/rules/doh").then((d) => { S.dohDoc = d; render(); }).catch(() => {});
  }

  async function deleteRule(item, onDone, onErr) {
    const send = (rfExtra) => apiReq("DELETE", "/api/rules/priority/items/" + encodeURIComponent(item.id),
      Object.keys(rfExtra).length ? rfExtra : undefined);
    const fin = (res) => {
      applyRuleWriteResult(res);
      refreshDohQuiet();
      if (onDone) onDone();
      notify(t(item.builtin ? "rl.builtinDeleted" : "rl.ruleDeleted"), "success");
      render();
      runDryRunQuiet();
    };
    try {
      const res = await runWithRfGate(send, fin);
      if (res) fin(res);
    } catch (err) {
      if (onErr) onErr(err);
      else notify(str(err && err.message), "danger");
    }
  }

  // "Add rule" presets = the built-ins with their original settings: one in the list is turned on and shown,
  // a deleted one comes back (PUT /api/rules/priority/items/<id>) — never a duplicate.
  const RULE_PRESETS = [["ads", "rl.presetAds"], ["ru", "rl.presetRu"], ["force", "rl.presetForce"], ["torrent", "rl.presetTorrent"]];

  function buildRulePresets() {
    const btns = RULE_PRESETS.map(([id, key]) => {
      const cur = prioItemById(id);
      const on = Boolean(cur && cur.enabled);
      return el("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary ga-btn--sm w2-rl-preset",
        "data-rule-preset": id,
        "aria-pressed": String(on),
        title: on ? t("rl.presetOnTip") : t("rl.presetAddTip"),
        onClick: () => applyRulePreset(id, key)
      }, el("span", { text: t(key) }), on ? el("span", { class: "w2-rl-preset__on", text: t("rl.presetOn") }) : null);
    });
    return el("div", { class: "gx-field w2-rl-presets" },
      el("span", { class: "gx-field__l", text: t("rl.presetsTitle") }),
      el("div", { class: "w2-rl-presets__row" }, btns));
  }

  async function applyRulePreset(id, key) {
    const cur = prioItemById(id);
    closeModal();
    if (cur && cur.enabled) {
      focusRule(id);
      notify(t("rl.presetAlready", { name: t(key) }), "success");
      return;
    }
    const fin = (res) => {
      applyRuleWriteResult(res);
      refreshDohQuiet();
      focusRule(id);
      runDryRunQuiet();
      notify(t("rl.presetDone", { name: t(key) }), "success");
    };
    try {
      const res = await runWithRfGate((rfExtra) =>
        apiReq("PUT", "/api/rules/priority/items/" + encodeURIComponent(id), Object.assign({ enabled: true }, rfExtra)), fin);
      if (res) fin(res);
    } catch (err) {
      notify(str(err && err.message), "danger");
    }
  }

  function focusRule(id) {
    S.openIds[id] = true;
    render();
    const row = S.host && S.host.querySelector('[data-rule-id="' + id + '"]');
    if (row && typeof row.scrollIntoView === "function") row.scrollIntoView({ block: "nearest" });
  }

  // ── Rule Create / Edit Modal (preserves exact srcType: catalog | custom | url) ──
  function openRuleModal(existingRule) {
    const isEdit = Boolean(existingRule);
    const isLockedBuiltin = Boolean(isEdit && existingRule.builtin);
    const rawSources = arr(S.priorityDoc && S.priorityDoc.available_sources);
    const actions = arr(S.priorityDoc && S.priorityDoc.available_actions);
    const whos = arr(S.priorityDoc && S.priorityDoc.available_who);
    const customLists = dedupedCustomLists();

    const catalogOpts = rawSources.filter(
      (s) => isObj(s) && str(s.value).indexOf("custom:") !== 0 && (!isEdit || existingRule.builtin || s.value !== "builtin:torrent")
    );
    if (isEdit && existingRule.source && str(existingRule.source).indexOf("custom:") !== 0) {
      if (!catalogOpts.some((s) => s.value === existingRule.source)) {
        catalogOpts.unshift({
          value: existingRule.source,
          label: existingRule.source_label || existingRule.source
        });
      }
    }
    if (!catalogOpts.length) {
      catalogOpts.push({ value: "category:youtube", label: "geosite:youtube" });
    }

    const customOpts = customLists.map((cl) => ({
      value: "custom:" + cl.id,
      listId: str(cl.id),
      label: str(cl.name) + (cl.kind === "remote" ? " (HTTPS)" : "")
    }));
    if (isEdit && existingRule.source && str(existingRule.source).indexOf("custom:") === 0) {
      if (!customOpts.some((o) => o.value === existingRule.source)) {
        customOpts.unshift({
          value: existingRule.source,
          listId: existingRule.source.slice(7),
          label: existingRule.source_label || existingRule.source
        });
      }
    }

    // Determine exact preserved srcType ("catalog" | "custom" | "url")
    let initialSrcType = "catalog";
    let initialUrl = "";
    const existingListId = isEdit
      ? (str(existingRule.list_id) || (str(existingRule.source).indexOf("custom:") === 0 ? str(existingRule.source).slice(7) : ""))
      : "";
    const linkedList = existingListId ? findCustomListById(existingListId) : null;
    const savedMeta = isEdit && existingRule.id ? S.ruleSourceMeta[existingRule.id] : null;

    if (isEdit) {
      if (savedMeta && savedMeta.srcType === "url" && linkedList && linkedList.kind === "remote") {
        initialSrcType = "url";
        initialUrl = str(linkedList.url || savedMeta.url || "");
      } else if (existingListId || str(existingRule.source).indexOf("custom:") === 0) {
        initialSrcType = "custom";
        if (linkedList && linkedList.kind === "remote" && linkedList.url) {
          initialUrl = str(linkedList.url);
        }
      } else {
        initialSrcType = "catalog";
      }
    }

    let srcType = initialSrcType;

    const nameIn = el("input", {
      type: "text",
      class: "gx-input",
      maxlength: "80",
      placeholder: t("rl.fldRuleNamePh"),
      value: isEdit ? str(existingRule.raw_name || existingRule.name) : "",
      disabled: isLockedBuiltin
    });

    const catalogSel = el("select", {
      class: "gx-input",
      disabled: isLockedBuiltin
    }, catalogOpts.map((o) => el("option", {
      value: o.value,
      selected: isEdit && initialSrcType === "catalog" ? o.value === existingRule.source : false,
      text: o.label
    })));

    const selectedCustomVal = (isEdit && str(existingRule.source).indexOf("custom:") === 0)
      ? existingRule.source
      : (customOpts[0] ? customOpts[0].value : "");
    const customSel = el("select", {
      class: "gx-input",
      disabled: isLockedBuiltin || !customOpts.length
    }, customOpts.length
      ? customOpts.map((o) => el("option", {
          value: o.value,
          selected: o.value === selectedCustomVal,
          text: o.label
        }))
      : [el("option", { value: "", text: t("rl.ruleCustomEmpty") })]
    );

    const ruleUrlWarnHost = el("div", {});
    const updateRuleUrlWarn = (val) => {
      if (containsRfRestrictedText(val)) {
        safeReplaceChildren(ruleUrlWarnHost, buildRfLegalBanner());
      } else {
        safeReplaceChildren(ruleUrlWarnHost);
      }
    };

    const ruleUrlIn = el("input", {
      type: "text",
      inputmode: "url",
      class: "gx-input gx-input--mono",
      placeholder: t("fmt.rlRuleUrlPh"),
      value: initialUrl,
      disabled: isLockedBuiltin,
      onInput: (ev) => updateRuleUrlWarn(ev.target.value)
    });
    updateRuleUrlWarn(initialUrl);

    const mkSrcCard = (key, titleKey, subKey) => el("button", {
      type: "button",
      class: "w2-choice-card" + (srcType === key ? " is-on" : ""),
      "data-rule-srctype": key,
      disabled: isLockedBuiltin,
      onClick: () => {
        if (isLockedBuiltin) return;
        srcType = key;
        syncSrcTypeUi();
      }
    },
      el("div", { class: "w2-choice-card__t", text: t(titleKey) }),
      el("div", { class: "w2-choice-card__s", text: t(subKey) })
    );

    const cardCatalog = mkSrcCard("catalog", "rl.ruleSrcCatalogT", "rl.ruleSrcCatalogS");
    const cardCustom = mkSrcCard("custom", "rl.ruleSrcCustomT", "rl.ruleSrcCustomS");
    const cardUrl = mkSrcCard("url", "rl.ruleSrcUrlT", "rl.ruleSrcUrlS");

    const catalogWrap = el("label", { class: "gx-field" },
      el("span", { class: "gx-field__l", text: t("rl.fldSource") }),
      catalogSel
    );
    const customWrap = el("label", { class: "gx-field" },
      el("span", { class: "gx-field__l", text: t("rl.ruleSrcCustomT") }),
      customSel
    );
    const urlWrap = el("div", { class: "w2-rl-form-stack" },
      el("label", { class: "gx-field" },
        el("span", { class: "gx-field__l", text: t("rl.ruleUrlLbl") }),
        ruleUrlIn
      ),
      ruleUrlWarnHost
    );

    function isBuiltinTorrentPick() {
      return !isEdit && !isLockedBuiltin && srcType === "catalog" && catalogSel.value === "builtin:torrent";
    }

    function syncSrcTypeUi() {
      cardCatalog.classList.toggle("is-on", srcType === "catalog");
      cardCustom.classList.toggle("is-on", srcType === "custom");
      cardUrl.classList.toggle("is-on", srcType === "url");
      catalogWrap.hidden = srcType !== "catalog";
      customWrap.hidden = srcType !== "custom";
      urlWrap.hidden = srcType !== "url";
      syncBuiltinCatalogLock();
    }

    const actOpts = actions.slice();
    if (!actOpts.some((a) => a.value === "all_ru_group")) {
      actOpts.push({ value: "all_ru_group", label: t("rl.actAllRu") });
    }
    if (isEdit && existingRule.action && !actOpts.some((a) => a.value === existingRule.action)) {
      // Keep a missing target visible without offering it or silently picking the first route.
      if (existingRule.action.startsWith("exit:")) {
        actOpts.unshift({ value: "", label: t("rl.exitMissing"), missing: true });
      } else {
        actOpts.unshift({ value: existingRule.action, label: existingRule.action_label || existingRule.action });
      }
    }
    const actSel = el("select", {
      class: "gx-input",
      disabled: isEdit && existingRule.builtin && existingRule.id !== "force"
    }, actOpts.map((o) => el("option", {
      value: o.value,
      disabled: o.missing,
      selected: o.missing || (isEdit ? o.value === existingRule.action : o.value === "group:main"),
      text: o.label
    })));

    const whoSel = el("select", {
      class: "gx-input",
      disabled: isLockedBuiltin
    }, whos.map((o) => el("option", {
      value: o.value,
      selected: isEdit ? o.value === existingRule.who : o.value === "all",
      text: o.label
    })));

    function syncBuiltinCatalogLock() {
      if (isLockedBuiltin) return;
      if (isBuiltinTorrentPick()) {
        actSel.value = "block";
        actSel.disabled = true;
        whoSel.value = "all";
        whoSel.disabled = true;
        nameIn.disabled = true;
        nameIn.placeholder = t("rl.presetTorrent");
      } else {
        actSel.disabled = isEdit && existingRule.builtin && existingRule.id !== "force";
        whoSel.disabled = false;
        nameIn.disabled = false;
        nameIn.placeholder = t("rl.fldRuleNamePh");
      }
    }
    catalogSel.addEventListener("change", () => syncBuiltinCatalogLock());
    syncSrcTypeUi();

    let enabledVal = isEdit ? Boolean(existingRule.enabled) : true;
    const swBtn = el("button", {
      type: "button",
      role: "switch",
      "aria-checked": String(enabledVal),
      "aria-label": t("rl.fldEnabled"),
      class: "gx-track" + (enabledVal ? " is-on" : ""),
      onClick: () => {
        enabledVal = !enabledVal;
        swBtn.setAttribute("aria-checked", String(enabledVal));
        swBtn.classList.toggle("is-on", enabledVal);
      }
    });

    const initSched = isEdit && isObj(existingRule.schedule) && existingRule.schedule.start && existingRule.schedule.end
      ? existingRule.schedule
      : null;
    let schedOn = Boolean(initSched);
    const schedDays = new Set(initSched && Array.isArray(initSched.days) && initSched.days.length
      ? initSched.days.map(Number).filter((d) => d >= 1 && d <= 7)
      : [1, 2, 3, 4, 5, 6, 7]);
    const schedFromIn = el("input", {
      type: "time",
      class: "gx-input gx-input--mono",
      value: initSched ? str(initSched.start) : "09:00",
      "aria-label": t("rl.schedFrom")
    });
    const schedToIn = el("input", {
      type: "time",
      class: "gx-input gx-input--mono",
      value: initSched ? str(initSched.end) : "18:00",
      "aria-label": t("rl.schedTo")
    });
    const dayBtns = SCHED_DAYS.map(([dNum, dKey]) => {
      const btn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--sm " + (schedDays.has(dNum) ? "ga-btn--primary" : "ga-btn--tertiary"),
        "aria-pressed": String(schedDays.has(dNum)),
        "data-sched-day": String(dNum),
        onClick: () => {
          if (schedDays.has(dNum)) schedDays.delete(dNum);
          else schedDays.add(dNum);
          const on = schedDays.has(dNum);
          btn.setAttribute("aria-pressed", String(on));
          btn.className = "ga-btn ga-btn--sm " + (on ? "ga-btn--primary" : "ga-btn--tertiary");
        }
      }, t(dKey));
      return btn;
    });
    const schedWrap = el("div", { class: "w2-rl-form-stack", hidden: !schedOn },
      el("div", { class: "gx-field__row" },
        el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.schedFrom") }), schedFromIn),
        el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.schedTo") }), schedToIn)
      ),
      el("div", { class: "gx-field" },
        el("span", { class: "gx-field__l", text: t("rl.schedDays") }),
        el("div", { class: "gx-field__row", role: "group", "aria-label": t("rl.schedDays") }, ...dayBtns)
      )
    );
    const schedSwBtn = el("button", {
      type: "button",
      role: "switch",
      "aria-checked": String(schedOn),
      "aria-label": t("rl.schedToggle"),
      class: "gx-track" + (schedOn ? " is-on" : ""),
      onClick: () => {
        schedOn = !schedOn;
        schedSwBtn.setAttribute("aria-checked", String(schedOn));
        schedSwBtn.classList.toggle("is-on", schedOn);
        schedWrap.hidden = !schedOn;
      }
    });

    const errBox = el("div", { class: "w2-dryrun__err", hidden: true });
    let rfState = null;
    const rfMount = el("div", {});

    const saveBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--primary w2-btn-36",
      onClick: async () => {
        errBox.hidden = true;
        saveBtn.disabled = true;

        let resolvedSource = catalogSel.value;
        let usedUrl = "";

        try {
          if (!actSel.value) throw new Error(t("rl.exitMissing"));
          if (!isLockedBuiltin && srcType === "custom") {
            if (!customSel.value) {
              throw new Error(t("rl.ruleCustomEmpty"));
            }
            resolvedSource = customSel.value;
          } else if (!isLockedBuiltin && srcType === "url") {
            usedUrl = ruleUrlIn.value.trim();
            if (!usedUrl || !/^https?:\/\//i.test(usedUrl)) {
              throw new Error(t("rl.ruleUrlReqErr"));
            }
            const normWant = usedUrl.toLowerCase().replace(/\/+$/, "");
            let matchCl = dedupedCustomLists().find(
              (c) => c.kind === "remote" && str(c.url).trim().toLowerCase().replace(/\/+$/, "") === normWant
            );
            if (!matchCl && linkedList && linkedList.kind === "remote" && initialSrcType === "url") {
              const updRes = await apiReq("PUT", "/api/rules/custom-lists/" + encodeURIComponent(linkedList.id), {
                name: nameIn.value.trim() || linkedList.name,
                kind: "remote",
                url: usedUrl,
                auto_update: true
              });
              if (updRes && (updRes.items || updRes.lists)) {
                S.listsDoc = { ok: true, items: updRes.items || updRes.lists };
              }
              matchCl = (updRes && (updRes.item || updRes.list)) || linkedList;
            } else if (!matchCl) {
              const createdRes = await apiReq("POST", "/api/rules/custom-lists", {
                name: nameIn.value.trim() || t("rl.cckDefaultName"),
                kind: "remote",
                url: usedUrl,
                auto_update: true
              });
              if (createdRes && (createdRes.items || createdRes.lists)) {
                S.listsDoc = { ok: true, items: createdRes.items || createdRes.lists };
              }
              matchCl = createdRes && (createdRes.item || createdRes.list);
            }
            if (!matchCl || !matchCl.id) {
              throw new Error(t("rl.ruleUrlReqErr"));
            }
            resolvedSource = "custom:" + matchCl.id;
          } else if (isLockedBuiltin) {
            resolvedSource = existingRule.source;
          }

          let schedPayload = null;
          if (schedOn) {
            const sVal = str(schedFromIn.value).trim();
            const eVal = str(schedToIn.value).trim();
            const dArr = Array.from(schedDays).sort((a, b) => a - b);
            if (!dArr.length || !/^\d{2}:\d{2}$/.test(sVal) || !/^\d{2}:\d{2}$/.test(eVal) || sVal === eVal) {
              throw new Error(t("rl.schedErr"));
            }
            schedPayload = { days: dArr, start: sVal, end: eVal };
          }

          const payload = {
            name: nameIn.value.trim(),
            source: resolvedSource,
            action: actSel.value,
            who: whoSel.value,
            enabled: enabledVal,
            schedule: schedPayload
          };
          if (rfState && rfState.checked) {
            payload.confirm_not_rf = true;
            payload.orgs = rfState.orgs;
          }

          const res = isEdit
            ? await apiReq("PUT", "/api/rules/priority/items/" + encodeURIComponent(existingRule.id), payload)
            : await apiReq("POST", "/api/rules/priority/items", payload);
          const savedId = (res && res.item && res.item.id) || (isEdit ? existingRule.id : "");
          if (savedId) {
            S.ruleSourceMeta[savedId] = { srcType, source: resolvedSource, url: usedUrl };
          }
          if (res) applyRuleWriteResult(res);
          refreshDohQuiet();
          closeModal();
          notify(t("rl.ruleSaved"), "success");
          if (!isEdit && resolvedSource === "builtin:torrent" && savedId === "torrent") focusRule("torrent");
          else render();
          runDryRunQuiet();
        } catch (err) {
          saveBtn.disabled = false;
          if (isRfNeedError(err)) {
            rfState = { checked: false, orgs: arr(err.data.orgs) };
            saveBtn.disabled = true;
            const chk = el("input", {
              type: "checkbox",
              onChange: (ev) => {
                rfState.checked = Boolean(ev.target.checked);
                saveBtn.disabled = !rfState.checked;
              }
            });
            safeReplaceChildren(
              rfMount,
              el("div", { class: "w2-rl-rfbox" },
                el("div", { text: str(err.data.block) }),
                el("label", { class: "w2-rl-rfbox__chk" }, chk, el("span", { text: str(err.data.consent) }))
              )
            );
            return;
          }
          errBox.textContent = str(err && err.message);
          errBox.hidden = false;
        }
      }
    }, t("rl.save"));

    const cancelBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-36",
      onClick: () => closeModal()
    }, t("rl.cancel"));

    const leftBtns = [];
    if (isEdit && existingRule.deletable) {
      leftBtns.push(el("button", {
        type: "button",
        class: "ga-btn ga-btn--danger w2-btn-36",
        onClick: () => deleteRule(existingRule, () => closeModal(), (err) => {
          errBox.textContent = str(err && err.message);
          errBox.hidden = false;
        })
      }, svgIcon("trash", 14), el("span", { text: t("rl.delRule") })));
    }

    openModal(
      isEdit ? t("rl.dlgRuleEdit") : t("rl.dlgRuleNew"),
      [
        !isEdit ? buildRulePresets() : null,
        el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.fldRuleName") }), nameIn),
        !isLockedBuiltin ? el("div", { class: "w2-choice-cards" }, cardCatalog, cardCustom, cardUrl) : null,
        catalogWrap,
        customWrap,
        urlWrap,
        el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.fldAction") }), actSel),
        el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.fldWho") }), whoSel),
        el("div", { class: "w2-rl-swrow" }, el("span", { class: "gx-field__l", text: t("rl.fldEnabled") }), swBtn),
        el("div", { class: "w2-rl-swrow" }, el("span", { class: "gx-field__l", text: t("rl.schedToggle") }), schedSwBtn),
        schedWrap,
        rfMount,
        errBox
      ],
      leftBtns,
      [cancelBtn, saveBtn],
      !isLockedBuiltin
    );
  }

  // ── Custom List Create / Edit Modal (3 Priority Cards + Live OpenCCK Picker + RF Warning) ──
  async function openCustomListModal(listId, importedName, importedText, initialMode) {
    let existing = null;
    if (listId) {
      try {
        const got = await apiReq("GET", "/api/rules/custom-lists/" + encodeURIComponent(listId));
        existing = got && (got.item || got.list) ? (got.item || got.list) : null;
      } catch (err) {
        notify(str(err && err.message), "danger");
        return;
      }
    }
    const isEdit = Boolean(existing);

    const parsedExistingCck = isEdit && existing.kind === "remote" ? parseOpencckSitesFromUrl(existing.url) : null;
    let mode = "url"; // "url" | "file" | "manual"
    let urlSubMode = "opencck"; // "opencck" | "direct"

    if (isEdit) {
      if (existing.kind === "remote") {
        mode = "url";
        urlSubMode = parsedExistingCck ? "opencck" : "direct";
      } else {
        mode = "manual";
      }
    } else if (initialMode === "file" || (importedText && initialMode !== "remote")) {
      mode = "file";
    } else if (initialMode === "manual") {
      mode = "manual";
    } else {
      mode = "url";
      urlSubMode = "opencck";
    }

    let autoUpdate = isEdit ? (existing.auto_update !== false) : true;
    let searchQuery = "";
    let showFootnoteForced = false;
    let pickedFileName = importedName ? str(importedName) : "";
    let pickedFileContent = importedText ? str(importedText) : "";

    const selectedSites = new Set(
      parsedExistingCck || (!isEdit ? ["youtube.com", "chatgpt.com", "claude.ai"] : [])
    );

    const nameIn = el("input", {
      type: "text",
      class: "gx-input",
      maxlength: "64",
      placeholder: t("rl.fldListNamePh"),
      value: isEdit ? str(existing.name) : str(importedName || "")
    });

    const nameError = el("span", { class: "w2-dryrun__err", id: "rl-name-error", role: "alert", hidden: true });
    nameIn.setAttribute("aria-describedby", nameError.id);
    nameIn.addEventListener("input", () => {
      nameIn.removeAttribute("aria-invalid");
      nameError.hidden = true;
    });

    // Safe category presets: strictly zero RF-restricted domains & zero prohibited tokens
    const SAFE_PRESETS = [
      { labelKey: "rl.preAiLabel", titleKey: "rl.preAiTitle", tokens: ["chatgpt", "claude", "cursor", "github"] },
      { labelKey: "rl.preVideoLabel", titleKey: "rl.preVideoTitle", tokens: ["youtube", "twitch", "netflix", "spotify"] },
      { labelKey: "rl.preGameLabel", titleKey: "rl.preGameTitle", tokens: ["discord", "steam", "roblox"] }
    ];

    function resolveSafePresetToken(tok) {
      const sites = OPENCCK_CACHE.sites;
      const exact = sites.find((s) => !s.rf_restricted && s.id.toLowerCase() === tok);
      if (exact) return exact.id;
      const pref = sites.find((s) => !s.rf_restricted && (
        s.id.toLowerCase().indexOf(tok + ".") === 0 ||
        (tok === "steam" && s.id.toLowerCase().indexOf("steampowered.") === 0)
      ));
      return pref ? pref.id : null;
    }

    function hasSelectedRfSite() {
      const rfIds = new Set();
      OPENCCK_CACHE.sites.forEach((s) => {
        if (s && s.rf_restricted && s.id) rfIds.add(s.id);
      });
      for (const sid of selectedSites) {
        if (rfIds.has(sid) || isRfRestrictedToken(sid, rfIds)) return true;
      }
      return false;
    }

    // 3 Equal-Height Priority Source Cards
    const mkModeCard = (key, titleKey, subKey) => el("button", {
      type: "button",
      class: "w2-choice-card" + (mode === key ? " is-on" : ""),
      "data-list-mode": key,
      onClick: () => {
        mode = key;
        syncModeVisibility();
      }
    },
      el("div", { class: "w2-choice-card__t", text: t(titleKey) }),
      el("div", { class: "w2-choice-card__s", text: t(subKey) })
    );

    const cardUrlMode = mkModeCard("url", "rl.srcCard1T", "rl.srcCard1S");
    const cardFileMode = mkModeCard("file", "rl.srcCard2T", "rl.srcCard2S");
    const cardManualMode = mkModeCard("manual", "rl.srcCard3T", "rl.srcCard3S");
    const priorityCardsRow = el("div", { class: "w2-choice-cards" }, cardUrlMode, cardFileMode, cardManualMode);

    // Inside 1. By URL: Segmented Mode Switcher (OpenCCK Interactive | Direct URL)
    const segOpencckBtn = el("button", {
      type: "button",
      class: "w2-seg__btn" + (urlSubMode === "opencck" ? " is-on" : ""),
      "data-url-submode": "opencck",
      onClick: () => {
        urlSubMode = "opencck";
        syncModeVisibility();
      }
    }, t("rl.segOpencck"));

    const segDirectBtn = el("button", {
      type: "button",
      class: "w2-seg__btn" + (urlSubMode === "direct" ? " is-on" : ""),
      "data-url-submode": "direct",
      onClick: () => {
        urlSubMode = "direct";
        syncModeVisibility();
      }
    }, t("rl.segDirect"));

    const cckCountBadge = el("span", {
      class: "w2-cck-badge",
      text: t("rl.cckBadge", { n: fmtInt(OPENCCK_CACHE.sites.length) })
    });

    const urlSubBar = el("div", { class: "w2-cck-bar" },
      el("div", { class: "w2-seg", role: "tablist" }, segOpencckBtn, segDirectBtn),
      cckCountBadge
    );

    // OpenCCK Interactive Picker elements (kept mounted so searchInput focus is NEVER lost!)
    const presetRow = el("div", { class: "w2-cck-presets" },
      SAFE_PRESETS.map((pr) => el("button", {
        type: "button",
        class: "w2-cck-preset",
        onClick: () => {
          selectedSites.clear();
          pr.tokens.forEach((tk) => {
            const resolved = resolveSafePresetToken(tk);
            if (resolved) selectedSites.add(resolved);
          });
          if (!isEdit) nameIn.value = t(pr.titleKey);
          showFootnoteForced = false;
          renderOpencckChipsAndUrl();
        }
      }, t(pr.labelKey)))
    );

    const cckSearchIn = el("input", {
      type: "search",
      class: "gx-input",
      "aria-label": t("rl.cckSearchAria"),
      placeholder: t("rl.cckSearchPh"),
      autocomplete: "off",
      spellcheck: "false",
      onInput: (ev) => {
        searchQuery = ev.target.value;
        renderOpencckChipsAndUrl();
      }
    });

    const cckCountsEl = el("span", {});
    const cckClearBtn = el("button", {
      type: "button",
      class: "w2-cck-smbtn",
      onClick: () => {
        selectedSites.clear();
        showFootnoteForced = false;
        renderOpencckChipsAndUrl();
      }
    }, t("rl.cckClear"));

    const cckGrid = el("div", {
      class: "w2-cck-grid",
      role: "group",
      "aria-label": t("rl.cckGridAria")
    });
    const cckRfWarnHost = el("div", {});
    const liveOpencckUrlIn = el("input", {
      type: "text",
      class: "gx-input gx-input--mono",
      readOnly: true,
      value: buildOpencckMultiUrl(Array.from(selectedSites))
    });
    const copyLiveUrlBtn = el("button", {
      type: "button",
      class: "w2-cck-smbtn",
      onClick: () => copyEndpoint(copyLiveUrlBtn, liveOpencckUrlIn.value)
    }, t("rl.cckCopyUrl"));

    function renderCckRfSection() {
      if (hasSelectedRfSite() || showFootnoteForced) {
        safeReplaceChildren(cckRfWarnHost, buildRfLegalBanner());
      } else {
        safeReplaceChildren(
          cckRfWarnHost,
          el("div", { class: "w2-rl-rfhint" },
            el("span", { text: t("rl.rfFootnoteHint") }),
            el("button", {
              type: "button",
              class: "w2-cck-smbtn",
              onClick: () => {
                showFootnoteForced = true;
                renderCckRfSection();
              }
            }, t("rl.rfShowFootnote"))
          )
        );
      }
    }

    function renderOpencckChipsAndUrl() {
      cckCountBadge.textContent = t("rl.cckBadge", { n: fmtInt(OPENCCK_CACHE.sites.length) });
      const ql = searchQuery.trim().toLowerCase();
      const filtered = OPENCCK_CACHE.sites.filter((s) => !ql || s.id.toLowerCase().indexOf(ql) >= 0);
      const selCnt = fmtInt(selectedSites.size);
      const shownCnt = fmtInt(filtered.length);
      cckCountsEl.textContent = t("rl.cckCounts", { sel: selCnt, shown: shownCnt });

      if (!filtered.length) {
        safeReplaceChildren(cckGrid, el("div", { class: "w2-cck-empty", text: t("rl.cckEmpty") }));
      } else {
        const chipNodes = filtered.map((site) => {
          const isOn = selectedSites.has(site.id);
          const cls = "w2-cck-chip" + (isOn ? " is-on" : "") + (site.rf_restricted ? " is-rf" : "");
          return el("button", {
            type: "button",
            class: cls,
            "data-cck-site": site.id,
            "aria-pressed": isOn ? "true" : "false",
            title: site.rf_restricted ? t("rl.rfLegalWarn") : site.id,
            onClick: () => {
              if (selectedSites.has(site.id)) selectedSites.delete(site.id);
              else selectedSites.add(site.id);
              if (site.rf_restricted && selectedSites.has(site.id)) showFootnoteForced = false;
              renderOpencckChipsAndUrl();
            }
          },
            el("span", { text: site.id }),
            site.rf_restricted ? el("span", { class: "w2-cck-chip__mark", text: "* ⚠" }) : null
          );
        });
        safeReplaceChildren(cckGrid, chipNodes);
      }

      liveOpencckUrlIn.value = buildOpencckMultiUrl(Array.from(selectedSites));
      renderCckRfSection();
    }

    const opencckPane = el("div", { class: "w2-rl-form-stack" },
      presetRow,
      el("div", { class: "w2-cck-searchrow" },
        el("div", { class: "w2-cck-searchwrap" }, cckSearchIn),
        el("div", { class: "w2-cck-meta" }, cckCountsEl, cckClearBtn)
      ),
      cckGrid,
      cckRfWarnHost,
      el("div", { class: "gx-field" },
        el("div", { class: "w2-cck-urlhead" },
          el("span", { class: "gx-field__l", text: t("rl.cckLiveUrl") }),
          copyLiveUrlBtn
        ),
        liveOpencckUrlIn
      )
    );

    // Direct URL pane (inside 1. By URL)
    const directWarnHost = el("div", {});
    const updateDirectWarn = (val) => {
      if (containsRfRestrictedText(val)) safeReplaceChildren(directWarnHost, buildRfLegalBanner());
      else safeReplaceChildren(directWarnHost);
    };

    const directUrlIn = el("input", {
      type: "text",
      inputmode: "url",
      class: "gx-input gx-input--mono",
      placeholder: t("fmt.rlUrlPh"),
      value: isEdit && existing.url && !parsedExistingCck ? str(existing.url) : "",
      onInput: (ev) => updateDirectWarn(ev.target.value)
    });
    updateDirectWarn(directUrlIn.value);

    const directUrlPane = el("div", { class: "w2-rl-form-stack" },
      el("label", { class: "gx-field" },
        el("span", { class: "gx-field__l", text: t("rl.fldUrl") }),
        directUrlIn,
        el("span", { class: "gx-small", text: t("rl.urlHint") })
      ),
      directWarnHost
    );

    const shaIn = el("input", {
      type: "text",
      class: "gx-input gx-input--mono",
      placeholder: t("fmt.rlShaPh"),
      value: isEdit && existing.pin_sha256 ? str(existing.pin_sha256) : ""
    });
    const autoSw = el("button", {
      type: "button",
      role: "switch",
      "aria-checked": String(autoUpdate),
      class: "gx-track" + (autoUpdate ? " is-on" : ""),
      onClick: () => {
        autoUpdate = !autoUpdate;
        autoSw.setAttribute("aria-checked", String(autoUpdate));
        autoSw.classList.toggle("is-on", autoUpdate);
      }
    });

    const remoteModeWrap = el("div", { class: "w2-rl-form-stack" },
      urlSubBar,
      opencckPane,
      directUrlPane,
      el("div", { class: "w2-rl-swrow" },
        el("span", { class: "gx-field__l", text: t("rl.fldAutoUpdate") }),
        autoSw
      ),
      el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.fldSha") }), shaIn)
    );

    // 2. From File pane
    const fileWarnHost = el("div", {});
    const fileTitleEl = el("div", { class: "w2-file-drop__t" });
    const updateFileUi = () => {
      const lineCount = pickedFileContent
        ? pickedFileContent.split(/\r?\n/).map((s) => s.trim()).filter(Boolean).length
        : 0;
      fileTitleEl.textContent = pickedFileName
        ? t("rl.filePickedTitle", { name: pickedFileName, n: fmtInt(lineCount) })
        : t("rl.fileDropTitle");
      if (containsRfRestrictedText(pickedFileContent)) {
        safeReplaceChildren(fileWarnHost, buildRfLegalBanner());
      } else {
        safeReplaceChildren(fileWarnHost);
      }
    };

    const modalFileInput = el("input", {
      type: "file",
      accept: ".txt,.json,.lst,.conf,.list",
      class: "w2-rl-file-hidden",
      onChange: (ev) => {
        const file = ev.target.files && ev.target.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
          pickedFileName = str(file.name);
          pickedFileContent = str(reader.result || "");
          if (!nameIn.value.trim()) {
            nameIn.value = pickedFileName.replace(/\.[A-Za-z0-9]+$/, "").slice(0, 64);
          }
          updateFileUi();
        };
        reader.readAsText(file, "utf-8");
        ev.target.value = "";
      }
    });
    updateFileUi();

    const fileModeWrap = el("div", { class: "w2-rl-form-stack" },
      modalFileInput,
      el("div", {
        class: "w2-file-drop",
        role: "button",
        tabindex: "0",
        onClick: () => modalFileInput.click(),
        onKeydown: (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            modalFileInput.click();
          }
        }
      },
        svgIcon("upload", 20),
        fileTitleEl,
        el("div", { class: "gx-small", text: t("rl.fileDropHint") }),
        el("span", { class: "ga-btn ga-btn--tertiary w2-btn-32", text: t("rl.filePickBtn") })
      ),
      fileWarnHost
    );

    // 3. Manual pane
    const manualWarnHost = el("div", {});
    const updateManualWarn = (val) => {
      if (containsRfRestrictedText(val)) safeReplaceChildren(manualWarnHost, buildRfLegalBanner());
      else safeReplaceChildren(manualWarnHost);
    };

    const entriesTa = el("textarea", {
      class: "gx-input gx-input--mono w2-rl-textarea",
      placeholder: t("fmt.rlEntriesPh"),
      onInput: (ev) => updateManualWarn(ev.target.value)
    });
    entriesTa.value = isEdit ? str(existing.entries || existing.raw_text || "") : str(importedText || "");
    updateManualWarn(entriesTa.value);

    const manualModeWrap = el("div", { class: "w2-rl-form-stack" },
      el("label", { class: "gx-field" },
        el("span", { class: "gx-field__l", text: t("rl.fldEntries") }),
        entriesTa
      ),
      manualWarnHost
    );

    function syncModeVisibility() {
      cardUrlMode.classList.toggle("is-on", mode === "url");
      cardFileMode.classList.toggle("is-on", mode === "file");
      cardManualMode.classList.toggle("is-on", mode === "manual");
      remoteModeWrap.hidden = mode !== "url";
      fileModeWrap.hidden = mode !== "file";
      manualModeWrap.hidden = mode !== "manual";

      segOpencckBtn.classList.toggle("is-on", urlSubMode === "opencck");
      segDirectBtn.classList.toggle("is-on", urlSubMode === "direct");
      cckCountBadge.hidden = urlSubMode !== "opencck";
      opencckPane.hidden = urlSubMode !== "opencck";
      directUrlPane.hidden = urlSubMode !== "direct";
    }

    renderOpencckChipsAndUrl();
    syncModeVisibility();

    const errBox = el("div", { class: "w2-dryrun__err", role: "alert", hidden: true });
    const showError = () => {
      errBox.hidden = false;
      errBox.scrollIntoView({ block: "center" });
    };
    const saveBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--primary w2-btn-36",
      onClick: async () => {
        errBox.hidden = true;
        const autoName = mode === "url" && urlSubMode === "opencck";
        if (!autoName && !nameIn.value.trim()) {
          nameError.textContent = t("rl.nameRequired");
          nameError.hidden = false;
          nameIn.setAttribute("aria-invalid", "true");
          nameIn.focus();
          nameIn.scrollIntoView({ block: "center" });
          return;
        }
        if (autoName && selectedSites.size === 0) {
          errBox.textContent = t("rl.cckPickErr");
          showError();
          return;
        }
        if (mode === "file" && !pickedFileContent.trim()) {
          errBox.textContent = t("rl.fileEmptyErr");
          showError();
          return;
        }

        saveBtn.disabled = true;
        const isRemote = mode === "url";
        const finalName = nameIn.value.trim() || (autoName ? t("rl.cckDefaultName") : "");
        const payload = {
          name: finalName,
          kind: isRemote ? "remote" : "manual"
        };

        if (isRemote) {
          payload.url = urlSubMode === "opencck"
            ? buildOpencckMultiUrl(Array.from(selectedSites))
            : directUrlIn.value.trim();
          payload.auto_update = Boolean(autoUpdate);
          payload.pin_sha256 = shaIn.value.trim() || null;
        } else if (mode === "file") {
          payload.entries = pickedFileContent;
        } else {
          payload.entries = entriesTa.value;
        }

        try {
          // Deduplicate on create when an identical (name + kind + url) list already exists
          let dupExisting = null;
          if (!isEdit && finalName) {
            const wantLow = finalName.toLowerCase();
            const wantUrl = str(payload.url || "").trim().toLowerCase().replace(/\/+$/, "");
            dupExisting = dedupedCustomLists().find((c) => {
              if (str(c.name).trim().toLowerCase() !== wantLow || c.kind !== payload.kind) return false;
              if (payload.kind === "remote") {
                return str(c.url).trim().toLowerCase().replace(/\/+$/, "") === wantUrl;
              }
              return true;
            }) || null;
          }

          const targetId = isEdit ? existing.id : (dupExisting ? dupExisting.id : null);
          const res = targetId
            ? await runWithRfGate((rfExtra) =>
                apiReq("PUT", "/api/rules/custom-lists/" + encodeURIComponent(targetId),
                       Object.assign({}, payload, rfExtra))
              )
            : await apiReq("POST", "/api/rules/custom-lists", payload);
          if (!res) {
            saveBtn.disabled = false;
            return;
          }
          if (res && (res.items || res.lists)) S.listsDoc = { ok: true, items: res.items || res.lists };
          const pDoc = await apiReq("GET", "/api/rules/priority");
          syncServerOrder(pDoc);
          closeModal();
          notify(t("rl.listSaved"), "success");
          render();
          runDryRunQuiet();
        } catch (err) {
          saveBtn.disabled = false;
          errBox.textContent = str(err && err.message);
          showError();
        }
      }
    }, t("rl.save"));

    const cancelBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-36",
      onClick: () => closeModal()
    }, t("rl.cancel"));

    const leftBtns = [];
    if (isEdit) {
      leftBtns.push(el("button", {
        type: "button",
        class: "ga-btn ga-btn--danger w2-btn-36",
        onClick: async () => {
          try {
            const res = await apiReq("DELETE", "/api/rules/custom-lists/" + encodeURIComponent(existing.id));
            if (res && (res.items || res.lists)) S.listsDoc = { ok: true, items: res.items || res.lists };
            const pDoc = await apiReq("GET", "/api/rules/priority");
            syncServerOrder(pDoc);
            closeModal();
            notify(t("rl.listDeleted"), "success");
            render();
            runDryRunQuiet();
          } catch (err) {
            errBox.textContent = str(err && err.message);
            errBox.hidden = false;
          }
        }
      }, svgIcon("trash", 14), el("span", { text: t("rl.delList") })));

      if (existing.kind === "remote") {
        leftBtns.push(el("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-36",
          onClick: async () => {
            errBox.hidden = true;
            try {
              const res = await apiReq("POST", "/api/rules/custom-lists/" + encodeURIComponent(existing.id) + "/refresh", {});
              if (res && (res.items || res.lists)) S.listsDoc = { ok: true, items: res.items || res.lists };
              const pDoc = await apiReq("GET", "/api/rules/priority");
              syncServerOrder(pDoc);
              closeModal();
              notify(t("rl.listRefreshed"), "success");
              render();
              runDryRunQuiet();
            } catch (err) {
              errBox.textContent = str(err && err.message);
              errBox.hidden = false;
            }
          }
        }, svgIcon("refresh", 14), el("span", { text: t("rl.refreshBtn") })));
      }
    }

    const modalRef = openModal(
      isEdit ? t("rl.dlgListEdit", { name: existing.name }) : t("rl.dlgListNew"),
      [
        priorityCardsRow,
        el("label", { class: "gx-field" }, el("span", { class: "gx-field__l", text: t("rl.fldListName") }), nameIn, nameError),
        remoteModeWrap,
        fileModeWrap,
        manualModeWrap,
        errBox
      ],
      leftBtns,
      [cancelBtn, saveBtn],
      true, "lists"
    );

    // Fetch live OpenCCK catalog asynchronously and update chips & counter IN PLACE (never losing input focus!)
    ensureOpencckSites(() => {
      if (!modalRef || !modalRef.dlg || !document.body.contains(modalRef.dlg)) return;
      renderOpencckChipsAndUrl();
    });
  }

  function openMobileDnsSetupModal() {
    const doh = S.dohDoc || {};
    const ip = str(doh.bootstrap_ip || "—");
    const host = str(doh.domain || "—");
    const active = doh.vpn_only === true && (doh.doh_active || doh.dot_active);
    const closeBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--primary w2-btn-36",
      onClick: () => closeModal()
    }, t("rl.close"));
    openModal(
      t("rl.dlgSetupTitle"),
      [
        el("p", { class: "gx-desc", text: t("rl.dlgSetupVpn", { ip }) }),
        el("p", { class: "gx-desc", text: active
          ? t("rl.dlgSetupTls", { host, ip }) : t("rl.dlgSetupOff") }),
        el("p", { class: "gx-desc", text: t("rl.dlgSetupGlobal") })
      ],
      [],
      [closeBtn],
      false, "dns"
    );
  }

  // ── Row Actions Popover Menu (⋯) ─────────────────────────────────────────
  function openRowMenu(anchorBtn, item, idx, total, minIdx, maxIdx) {
    closeMenu();
    const lo = typeof minIdx === "number" ? minIdx : 0;
    const hi = typeof maxIdx === "number" ? maxIdx : total - 1;
    const menu = el("div", { class: "w2-rl-menu", role: "menu" });
    const addItem = (label, iconName, danger, onClick) => {
      menu.appendChild(el("button", {
        type: "button",
        role: "menuitem",
        class: "w2-rl-menu__item" + (danger ? " w2-rl-menu__item--danger" : ""),
        onClick: () => {
          closeMenu();
          onClick();
        }
      }, svgIcon(iconName, 14), el("span", { text: label })));
    };

    addItem(t("rl.editRule"), "pen", false, () => openRuleModal(item));
    if (item.list_id) {
      addItem(t("rl.editList"), "file", false, () => openCustomListModal(item.list_id));
    }
    if (idx > lo) {
      addItem(t("rl.upTip"), "up", false, () => moveRule(idx, -1));
    }
    if (idx < hi) {
      addItem(t("rl.dnTip"), "down", false, () => moveRule(idx, 1));
    }
    if (item.deletable) {
      menu.appendChild(el("div", { class: "w2-rl-menu__sep" }));
      addItem(t("rl.delRule"), "trash", true, () => deleteRule(item));
    }

    document.body.appendChild(menu);
    const rect = anchorBtn.getBoundingClientRect();
    const mw = menu.offsetWidth || 200;
    const mh = menu.offsetHeight || 160;
    const left = Math.max(8, Math.min(window.innerWidth - mw - 8, rect.right - mw));
    const top = (rect.bottom + mh + 8 <= window.innerHeight) ? (rect.bottom + 4) : Math.max(8, rect.top - mh - 4);
    setMenuPosition(left, top);
    S.menuEl = menu;
  }

  // ── Priority Reorder & Save Actions ──────────────────────────────────────
  function isGlobalBlockRule(it) {
    return Boolean(it && it.action === "block" && (!it.who || it.who === "all"));
  }

  function isOrderValid(list) {
    const tIdx = list.findIndex((x) => x && x.id === "torrent");
    if (tIdx < 0) return true;
    const tor = list[tIdx];
    for (let i = 0; i < tIdx; i += 1) {
      const prev = list[i];
      if (!prev) continue;
      if (prev.id === "force" || prev.id === "ru") return false;
      if (tor.enabled && !isGlobalBlockRule(prev)) return false;
    }
    return true;
  }

  function canMoveRuleTo(list, fromIdx, toIdx) {
    if (fromIdx < 0 || toIdx < 0 || fromIdx >= list.length || toIdx >= list.length) return false;
    if (fromIdx === toIdx) return true;
    const copy = list.slice();
    const [moved] = copy.splice(fromIdx, 1);
    copy.splice(toIdx, 0, moved);
    return isOrderValid(copy);
  }

  function ruleOrderBounds(list, fromIdx) {
    let minIdx = fromIdx;
    while (minIdx > 0 && canMoveRuleTo(list, fromIdx, minIdx - 1)) minIdx -= 1;
    let maxIdx = fromIdx;
    while (maxIdx < list.length - 1 && canMoveRuleTo(list, fromIdx, maxIdx + 1)) maxIdx += 1;
    return [minIdx, maxIdx];
  }

  function moveRule(fromIdx, delta) {
    const toIdx = fromIdx + delta;
    if (fromIdx < 0 || toIdx < 0 || fromIdx >= S.draftOrder.length || toIdx >= S.draftOrder.length) return;
    if (!canMoveRuleTo(orderedItems(), fromIdx, toIdx)) return;
    const next = S.draftOrder.slice();
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    S.draftOrder = next;
    render();
  }

  async function savePriorityOrder() {
    if (!isDirty()) return true;
    const ver = S.priorityDoc ? S.priorityDoc.ver : undefined;
    try {
      const res = await runWithRfGate((rfExtra) =>
        apiReq("PUT", "/api/rules/priority", Object.assign({ order: S.draftOrder.slice(), ver }, rfExtra))
      );
      if (!res) return false;
      applyRuleWriteResult(res);
      notify(t("rl.orderSaved"), "success");
      render();
      runDryRunQuiet();
      return true;
    } catch (err) {
      notify(str(err && err.message), "danger");
      return false;
    }
  }

  function cancelPriorityOrder() {
    S.draftOrder = S.savedOrder.slice();
    S.liftedId = null;
    render();
  }

  // Optimistic: the switch moves at once, the apply (xray -test, the restart after the answer) runs on the server; a
  // refusal or an open RF consent question puts it back. One write per rule at a time (aria-busy).
  async function toggleRuleEnabled(item) {
    const id = item.id;
    if (S.toggleBusy[id]) return;
    const row = prioItemById(id) || item;
    const was = Boolean(row.enabled);
    const want = !was;
    const putBack = () => {
      const cur = prioItemById(id);
      if (cur) cur.enabled = was;
    };
    const done = (res) => {
      applyRuleWriteResult(res);
      render();
      refreshDohQuiet();
      runDryRunQuiet();
    };
    S.toggleBusy[id] = true;
    row.enabled = want;
    render();
    let res = null;
    let failed = null;
    try {
      res = await runWithRfGate((rfExtra) =>
        apiReq("PUT", "/api/rules/priority/items/" + encodeURIComponent(id), Object.assign({ enabled: want }, rfExtra)), done);
    } catch (err) {
      failed = err;
    }
    delete S.toggleBusy[id];
    if (failed || !res) {
      putBack();
      if (failed) notify(str(failed && failed.message), "danger");
      render();
      return;
    }
    done(res);
  }

  // ── Dry-Run Actions ──────────────────────────────────────────────────────
  async function runDryRun() {
    const q = S.dryTarget.trim();
    if (!q) {
      S.dryError = t("rl.dryEmptyErr");
      render();
      return;
    }
    const reqSeq = ++S.drySeq;
    S.dryBusy = true;
    S.dryError = "";
    render();
    try {
      const res = await apiReq("POST", "/api/rules/dry-run", {
        target: q,
        device_id: S.dryDevice === "-" ? null : S.dryDevice
      });
      if (reqSeq !== S.drySeq) return;
      S.dryResult = res;
      S.dryError = "";
    } catch (err) {
      if (reqSeq !== S.drySeq) return;
      S.dryError = str(err && err.message);
    } finally {
      if (reqSeq === S.drySeq) {
        S.dryBusy = false;
        render();
      }
    }
  }

  async function runDryRunQuiet() {
    const q = S.dryTarget.trim();
    if (!q) return;
    const reqSeq = ++S.drySeq;
    try {
      const res = await apiReq("POST", "/api/rules/dry-run", {
        target: q,
        device_id: S.dryDevice === "-" ? null : S.dryDevice
      });
      if (reqSeq !== S.drySeq) return;
      S.dryResult = res;
      S.dryError = "";
      render();
    } catch (_e) {
      /* ignore quiet dry-run error */
    }
  }

  // ── Clipboard Helper ─────────────────────────────────────────────────────
  function copyEndpoint(btn, value) {
    const done = () => {
      if (btn && btn.classList) {
        btn.classList.add("is-copied");
        setTimeout(() => btn.classList.remove("is-copied"), 1400);
      }
      notify(t("rl.copied"), "success");
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      navigator.clipboard.writeText(value).then(done, () => fallbackCopy(value, done));
    } else {
      fallbackCopy(value, done);
    }
  }

  function fallbackCopy(value, done) {
    const ta = el("textarea", { class: "w2-rl-file-hidden", value });
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand("copy"); } catch (_e) { /* noop */ }
    document.body.removeChild(ta);
    done();
  }

  // ── Card 1: Dry-Run Route Simulator ──────────────────────────────────────
  function buildDryRunCard() {
    const devices = arr(S.rulesDoc && S.rulesDoc.devices);
    const devOpts = [{ value: "-", label: t("rl.dryDevDef") }].concat(
      devices.filter((d) => isObj(d) && d.id).map((d) => ({
        value: str(d.id),
        label: str(d.name || d.id) + " (" + str(d.applied || d.profile || "") + ")"
      }))
    );
    if (!devOpts.some((o) => o.value === S.dryDevice)) S.dryDevice = "-";

    const inputEl = el("input", {
      type: "text",
      class: "gx-input gx-input--mono w2-dryrun__in",
      id: "rlDryInput",
      "aria-label": t("rl.dryInputAria"),
      placeholder: t("rl.dryInputPh"),
      value: S.dryTarget,
      onInput: (ev) => {
        S.dryTarget = ev.target.value;
        if (S.dryError) {
          S.dryError = "";
          errEl.hidden = true;
        }
      },
      onKeydown: (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          runDryRun();
        }
      }
    });

    const selectEl = el("select", {
      class: "gx-input w2-dryrun__sel",
      id: "rlDryDevice",
      "aria-label": t("rl.dryDevAria"),
      onChange: (ev) => {
        S.dryDevice = ev.target.value;
        runDryRunQuiet();
      }
    }, devOpts.map((o) => el("option", { value: o.value, selected: o.value === S.dryDevice, text: o.label })));

    const checkBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--primary",
      id: "rlDryBtn",
      disabled: S.dryBusy,
      onClick: () => runDryRun()
    }, svgIcon("search", 15), el("span", { text: t("rl.dryBtn") }));

    const errEl = el("div", {
      class: "w2-dryrun__err",
      id: "rlDryError",
      role: "alert",
      hidden: !S.dryError,
      text: S.dryError
    });

    let resultBox = null;
    if (S.dryResult && isObj(S.dryResult)) {
      const dr = S.dryResult;
      const mr = isObj(dr.matched_rule) ? dr.matched_rule : {};
      const ruleText = mr.rank
        ? t("rl.dryRulePill", { rank: mr.rank, code: str(mr.code || mr.id).toUpperCase() })
        : t("rl.dryRuleDef", { name: str(mr.name || mr.code || "—") });

      const destChipCls = dr.action === "block"
        ? "gx-chip gx-chip--danger"
        : "gx-chip gx-chip--success";

      const rf = isObj(dr.rf_consent) ? dr.rf_consent : {};
      const rfPill = rf.marked
        ? el("span", {
            class: "w2-mono-pill w2-mono-pill--warn",
            text: rf.allowed ? t("rl.dryRfOk") : t("rl.dryRfNeed")
          })
        : null;

      resultBox = el("div", { class: "w2-dryrun", id: "rlDryResult", "data-matched-code": str(mr.code || mr.id || "") },
        el("span", { class: "gx-mono w2-dryrun__target", text: str(dr.target) }),
        el("span", { class: "w2-dryrun__arrow", text: "→" }),
        el("span", { class: "w2-mono-pill w2-mono-pill--accent", text: ruleText }),
        el("span", { class: "w2-dryrun__arrow", text: "→" }),
        el("span", { class: destChipCls, text: str(dr.destination) }),
        rfPill,
        el("span", { class: "gx-small w2-dryrun__dns", text: str(dr.dns_path) })
      );
    }

    return el("div", { class: "gx-card w2-card-compact", id: "rlDryCard" },
      el("div", { class: "gx-card__head" },
        el("div", { class: "gx-card__lead" },
          el("div", { class: "gx-card__ic" }, svgIcon("search", 20)),
          el("div", { class: "gx-card__tt" },
            el("div", { class: "gx-card__titlerow" }, el("h2", { class: "gx-card__title", text: t("rl.dryTitle") })),
            el("div", { class: "gx-desc", text: t("rl.dryDesc") })
          )
        )
      ),
      el("div", { class: "gx-field__row" }, inputEl, selectEl, checkBtn),
      errEl,
      resultBox
    );
  }

  const SCHED_DAYS = [
    [1, "rl.day1"],
    [2, "rl.day2"],
    [3, "rl.day3"],
    [4, "rl.day4"],
    [5, "rl.day5"],
    [6, "rl.day6"],
    [7, "rl.day7"]
  ];

  function formatRuleScheduleTitle(sched) {
    if (!isObj(sched) || !sched.start || !sched.end) return "";
    const ds = Array.isArray(sched.days) && sched.days.length ? sched.days : [1, 2, 3, 4, 5, 6, 7];
    const dayText = SCHED_DAYS.filter(([n]) => ds.indexOf(n) >= 0).map(([, k]) => t(k)).join(", ");
    return t("rl.schedTitle", { days: dayText, start: str(sched.start), end: str(sched.end) });
  }

  // ── Card 2: Collapsible & Reorderable Priority Rules ─────────────────────
  function routeChipClass(action) {
    if (action === "block") return "gx-chip w2-rule__route gx-chip--danger";
    if (action === "direct") return "gx-chip w2-rule__route gx-chip--success";
    if (action === "group:main") return "gx-chip w2-rule__route gx-chip--accent";
    return "gx-chip w2-rule__route w2-route-pill--stream";
  }

  function reducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  // FLIP after the drop: the row starts where the pointer left it and slides into its slot (--rl-dy back to 0).
  function settleRow(itemId, fromTop) {
    if (reducedMotion()) return;
    const row = S.host && S.host.querySelector('#rulesList > .w2-rule[data-rule-id="' + str(itemId) + '"]');
    if (!row) return;
    const delta = Math.round(fromTop - row.getBoundingClientRect().top);
    if (!delta) return;
    row.classList.add("is-settle", "is-settling");
    row.style.setProperty("--rl-dy", delta + "px");
    void row.offsetHeight;                            // the start position is laid out before the transition
    row.classList.remove("is-settling");
    row.style.removeProperty("--rl-dy");
    setTimeout(() => {
      row.classList.remove("is-settle");
      if (!row.style.length) row.removeAttribute("style");     // no empty style="" left on the row
    }, 220);
  }

  function startRulePointerDrag(ev, itemId, fromRowHeader) {
    if (ev.button !== undefined && ev.button !== 0) return;
    if (fromRowHeader && ev.target && ev.target.closest(".gx-grip, .w2-ord-up, .w2-ord-dn, .gx-track, .gx-menu-btn, a, input, select, textarea")) {
      return;
    }
    const listEl = S.host && S.host.querySelector("#rulesList");
    if (!listEl) return;
    const rowsAll = Array.from(listEl.children).filter((n) => n.classList && n.classList.contains("w2-rule"));
    const rowEl = rowsAll.find((n) => n.getAttribute("data-rule-id") === str(itemId)) || null;
    if (!rowEl) return;

    const gripEl = rowEl.querySelector(".gx-grip");
    const captureTarget = !fromRowHeader && gripEl ? gripEl : rowEl;
    const pointerId = ev.pointerId;
    const startY = ev.clientY;
    const preOrder = S.draftOrder.slice();
    const threshold = fromRowHeader ? 6 : 3;
    let dragging = false;
    let captured = false;

    if (!fromRowHeader) {
      ev.preventDefault();
      if (pointerId !== undefined && typeof captureTarget.setPointerCapture === "function") {
        try {
          captureTarget.setPointerCapture(pointerId);
          captured = true;
        } catch (_e) { /* synthetic pointer event without active id */ }
      }
    }

    // Smooth reorder (owner 11.12: rows jumped at once): no DOM move while dragging — the lifted row follows
    // the pointer (--rl-dy), the rows it passes slide by one slot (--rl-shift, CSS transition on transform) to open
    // the gap; the drop commits the order (one render), the lifted row then settles into its slot (FLIP).
    let rows = [];
    let fromIdx = -1;
    let targetIdx = -1;
    let dragMinIdx = 0;
    let dragMaxIdx = 0;
    let centers = [];
    let slot = 0;
    let minDy = 0;
    let maxDy = 0;

    const engageDrag = () => {
      if (dragging) return;
      dragging = true;
      S.liftedId = itemId;
      S.suppressToggleId = itemId;
      rows = Array.from(listEl.children).filter((n) => n.classList && n.classList.contains("w2-rule"));
      fromIdx = rows.indexOf(rowEl);
      targetIdx = fromIdx;
      const bounds = fromIdx >= 0 ? ruleOrderBounds(orderedItems(), fromIdx) : [0, Math.max(0, rows.length - 1)];
      dragMinIdx = bounds[0];
      dragMaxIdx = bounds[1];
      const boxes = rows.map((r) => r.getBoundingClientRect());
      centers = boxes.map((b) => b.top + b.height / 2);
      const me = boxes[fromIdx];
      const next = boxes[fromIdx + 1] || null;
      const prev = boxes[fromIdx - 1] || null;
      const gap = next ? Math.max(0, next.top - me.bottom) : (prev ? Math.max(0, me.top - prev.bottom) : 0);
      slot = me.height + gap;
      minDy = boxes.length ? boxes[dragMinIdx].top - me.top : 0;
      maxDy = boxes.length ? boxes[dragMaxIdx].bottom - me.bottom : 0;
      listEl.classList.add("is-dragging");
      rowEl.classList.add("is-lifted");
      if (gripEl) gripEl.setAttribute("aria-pressed", "true");
      if (!captured && pointerId !== undefined && typeof captureTarget.setPointerCapture === "function") {
        try {
          captureTarget.setPointerCapture(pointerId);
          captured = true;
        } catch (_e) { /* noop */ }
      }
    };

    const liveOrder = () => {
      const ids = rows.map((r) => str(r.getAttribute("data-rule-id")));
      const [moved] = ids.splice(fromIdx, 1);
      ids.splice(targetIdx, 0, moved);
      return ids;
    };

    const onMove = (mev) => {
      if (!dragging) {
        if (Math.abs(mev.clientY - startY) < threshold) return;
        engageDrag();
      }
      if (mev.cancelable) mev.preventDefault();
      if (fromIdx < 0) return;
      const dy = Math.max(minDy, Math.min(maxDy, mev.clientY - startY));
      rowEl.style.setProperty("--rl-dy", Math.round(dy) + "px");
      const myCenter = centers[fromIdx] + dy;
      let ti = fromIdx;
      while (ti > dragMinIdx && myCenter < centers[ti - 1]) ti -= 1;
      while (ti < dragMaxIdx && myCenter > centers[ti + 1]) ti += 1;
      if (ti === targetIdx) return;
      targetIdx = ti;
      rows.forEach((r, i) => {
        if (i === fromIdx) return;
        let shift = 0;
        if (fromIdx < i && i <= targetIdx) shift = -slot;
        else if (targetIdx <= i && i < fromIdx) shift = slot;
        if (shift) r.style.setProperty("--rl-shift", shift + "px");
        else r.style.removeProperty("--rl-shift");
      });
      S.draftOrder = liveOrder();
      const dirtyBarEl = S.host && S.host.querySelector("#rulesDirtyBar");
      if (dirtyBarEl) dirtyBarEl.hidden = !isDirty();
    };

    const finishDrag = (cancelled) => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
      window.removeEventListener("keydown", onEsc, true);
      if (captured && pointerId !== undefined && typeof captureTarget.releasePointerCapture === "function") {
        try { captureTarget.releasePointerCapture(pointerId); } catch (_e) { /* noop */ }
      }
      const fromTop = rowEl.getBoundingClientRect().top;
      rows.forEach((r) => {
        r.style.removeProperty("--rl-shift");
        r.style.removeProperty("--rl-dy");
      });
      listEl.classList.remove("is-dragging");
      rowEl.classList.remove("is-lifted");
      if (gripEl) gripEl.setAttribute("aria-pressed", "false");
      if (dragging) {
        S.draftOrder = cancelled ? preOrder : (fromIdx >= 0 ? liveOrder() : S.draftOrder);
        S.liftedId = null;
        setTimeout(() => {
          if (S.suppressToggleId === itemId) S.suppressToggleId = null;
        }, 0);
        render();
        settleRow(itemId, fromTop);
      }
    };

    const onUp = () => finishDrag(false);
    const onCancel = () => finishDrag(false);
    const onEsc = (kev) => {
      if (kev.key === "Escape" && dragging) {
        kev.preventDefault();
        kev.stopPropagation();
        finishDrag(true);
      }
    };

    window.addEventListener("pointermove", onMove, { passive: false });
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    window.addEventListener("keydown", onEsc, true);
  }

  function buildOrderGrip(item, idx, minIdx, maxIdx) {
    const lo = typeof minIdx === "number" ? minIdx : 0;
    const hi = typeof maxIdx === "number" ? maxIdx : S.draftOrder.length - 1;
    const pressed = S.liftedId === item.id;
    let grip = null;
    if (window.Kit && typeof window.Kit.orderGrip === "function") {
      try {
        grip = window.Kit.orderGrip({ key: item.id, name: item.name, pressed });
      } catch (_e) {
        grip = null;
      }
    }
    if (!grip) {
      const tip = t("rl.gripTip", { name: item.name });
      grip = el("button", {
        type: "button",
        class: "gx-grip",
        "data-ord-grip": item.id,
        "aria-label": tip,
        "aria-pressed": pressed ? "true" : "false",
        title: tip
      }, svgIcon("grip", 14));
    }
    grip.draggable = false;

    grip.addEventListener("keydown", (ev) => {
      if (ev.key === " " || ev.key === "Enter") {
        ev.preventDefault();
        S.liftedId = (S.liftedId === item.id) ? null : item.id;
        render();
        const nextGrip = S.host && S.host.querySelector('[data-ord-grip="' + item.id + '"]');
        if (nextGrip) nextGrip.focus();
        return;
      }
      if (S.liftedId !== item.id) return;
      if (ev.key === "Escape") {
        ev.preventDefault();
        S.liftedId = null;
        render();
        return;
      }
      if (ev.key === "ArrowUp" && idx > lo) {
        ev.preventDefault();
        moveRule(idx, -1);
        const nextGrip = S.host && S.host.querySelector('[data-ord-grip="' + item.id + '"]');
        if (nextGrip) nextGrip.focus();
      } else if (ev.key === "ArrowDown" && idx < hi) {
        ev.preventDefault();
        moveRule(idx, 1);
        const nextGrip = S.host && S.host.querySelector('[data-ord-grip="' + item.id + '"]');
        if (nextGrip) nextGrip.focus();
      }
    });

    grip.addEventListener("pointerdown", (ev) => startRulePointerDrag(ev, item.id, false));

    return grip;
  }

  function resolveRuleDomainsPreview(item) {
    let items = sanitizePreviewList(arr(item.domains_preview).concat(arr(item.cidrs_preview)));
    if (!items.length && item.list_id) {
      const cl = findCustomListById(item.list_id);
      if (cl) {
        items = sanitizePreviewList(arr(cl.domains_preview).concat(arr(cl.cidrs_preview)));
        if (!items.length && cl.url) {
          const cckSites = parseOpencckSitesFromUrl(cl.url);
          items = cckSites ? cckSites : [str(cl.url)];
        }
      }
    }
    const previewList = items.length ? items.join(", ") : str(item.source_label || t("rl.noDomainsPreview"));
    const exclList = sanitizePreviewList(item.excluded).join(", ");
    return exclList ? (previewList + " · " + t("rl.exclNote", { list: exclList })) : previewList;
  }

  function buildPriorityCard() {
    const items = orderedItems();
    const dirty = isDirty();

    const dirtyBar = el("div", { class: "w2-dirty-bar", id: "rulesDirtyBar", hidden: !dirty },
      el("span", { class: "gx-dirty", text: t("rl.dirtyText") }),
      el("div", { class: "w2-dirty-bar__acts" },
        el("button", {
          type: "button",
          class: "ga-btn ga-btn--primary w2-btn-32",
          id: "rulesSaveBtn",
          onClick: () => savePriorityOrder()
        }, t("rl.saveOrder")),
        el("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-32",
          id: "rulesCancelBtn",
          onClick: () => cancelPriorityOrder()
        }, t("rl.cancelOrder"))
      )
    );

    const headRow = el("div", { class: "w2-rules__head", "aria-hidden": "true" },
      el("span", { text: t("rl.colOrder") }),
      el("span", { text: t("fmt.rlColNum") }),
      el("span", { text: t("rl.colRule") }),
      el("span", { text: t("rl.colSource") }),
      el("span", { text: t("rl.colAction") }),
      el("span", { text: t("rl.colOn") }),
      el("span", {})
    );

    const ruleNodes = items.map((item, idx) => {
      const open = Boolean(S.openIds[item.id]);
      const rowDirty = dirty && S.savedOrder[idx] !== item.id;
      const lifted = S.liftedId === item.id;
      const bodyId = "rule-body-" + item.id;

      const toggleExpand = () => {
        if (S.suppressToggleId === item.id) {
          S.suppressToggleId = null;
          return;
        }
        S.openIds[item.id] = !open;
        render();
      };

      const [minIdx, maxIdx] = ruleOrderBounds(items, idx);

      const upBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--ghost ga-btn--sm ga-btn--icon w2-ord-up",
        "aria-label": t("rl.upAria"),
        title: t("rl.upTip"),
        disabled: idx <= minIdx,
        onClick: (ev) => {
          ev.stopPropagation();
          moveRule(idx, -1);
        }
      }, svgIcon("up", 13));

      const dnLockedByTorrent = idx >= maxIdx && item.id === "torrent" && idx < items.length - 1;
      const dnBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--ghost ga-btn--sm ga-btn--icon w2-ord-dn",
        "aria-label": t("rl.dnAria"),
        title: dnLockedByTorrent ? t("rl.torrentTopTip") : t("rl.dnTip"),
        disabled: idx >= maxIdx,
        onClick: (ev) => {
          ev.stopPropagation();
          moveRule(idx, 1);
        }
      }, svgIcon("down", 13));

      const schedTip = isObj(item.schedule) && item.schedule.start && item.schedule.end
        ? formatRuleScheduleTitle(item.schedule)
        : "";
      const schedChip = schedTip
        ? el("span", {
            class: "w2-mono-pill",
            "data-rule-sched": str(item.schedule.start) + "-" + str(item.schedule.end),
            title: schedTip,
            text: str(item.schedule.start) + "–" + str(item.schedule.end)
          })
        : null;

      const togBtn = el("button", {
        type: "button",
        class: "w2-rule__tog",
        "aria-expanded": String(open),
        "aria-controls": bodyId,
        onClick: (ev) => {
          ev.stopPropagation();
          toggleExpand();
        }
      },
        el("span", { class: "w2-rule__chev" }, svgIcon("chev", 14)),
        el("span", { class: "w2-rule__title", title: item.name, text: item.name }),
        schedChip
      );

      const swBtn = el("button", {
        type: "button",
        role: "switch",
        "aria-checked": String(Boolean(item.enabled)),
        "aria-label": t("rl.swAria", { name: item.name }),
        class: "gx-track" + (item.enabled ? " is-on" : ""),
        "aria-busy": S.toggleBusy[item.id] ? "true" : null,
        onClick: (ev) => {
          ev.stopPropagation();
          toggleRuleEnabled(item);
        }
      });

      const moreBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--ghost ga-btn--sm ga-btn--icon gx-menu-btn",
        "aria-label": t("rl.moreAria", { name: item.name }),
        title: t("rl.moreTip"),
        onClick: (ev) => {
          ev.stopPropagation();
          openRowMenu(moreBtn, item, idx, items.length, minIdx, maxIdx);
        }
      }, svgIcon("dots", 15));

      const domainsLine = resolveRuleDomainsPreview(item);

      const tags = [];
      if (item.source === "geoip:ru") {
        tags.push(el("span", {
          class: "w2-mono-pill",
          text: t("rl.ruCounts", { cidrs: fmtInt(item.cidrs_count || item.count), domains: fmtInt(item.domains_count || 0) })
        }));
      } else if (item.list_id && item.sha256_ok) {
        tags.push(el("span", { class: "w2-mono-pill", text: t("rl.domainsSha", { n: fmtInt(item.count) }) }));
      } else {
        tags.push(el("span", { class: "w2-mono-pill", text: t("rl.domainsCount", { n: fmtInt(item.count) }) }));
      }

      if (item.rf_marked) {
        tags.push(el("span", {
          class: "w2-mono-pill w2-mono-pill--warn",
          text: item.rf_consent_ok ? t("rl.rfConfirmed") : t("rl.rfRequired")
        }));
      }
      if (schedTip) {
        tags.push(el("span", {
          class: "w2-mono-pill",
          text: schedTip
        }));
      }

      const bodyBtn = el("button", {
        type: "button",
        class: "ga-btn ga-btn--tertiary w2-btn-148",
        onClick: () => {
          if (item.list_id && !(S.ruleSourceMeta[item.id] && S.ruleSourceMeta[item.id].srcType === "url")) {
            openCustomListModal(item.list_id);
          } else {
            openRuleModal(item);
          }
        }
      }, item.list_id ? t("rl.editList") : t("rl.editRule"));

      const cls = "w2-rule"
        + (open ? " is-open" : "")
        + (rowDirty ? " is-dirty" : "")
        + (lifted ? " is-lifted" : "")
        + (!item.enabled ? " is-off" : "");

      return el("div", { class: cls, "data-rule-id": item.id, "data-ord-row": item.id },
        el("div", {
          class: "w2-rule__h",
          onPointerdown: (ev) => startRulePointerDrag(ev, item.id, true),
          onClick: (ev) => {
            if (ev.target && ev.target.closest(".w2-rule__ord, .gx-track, .gx-menu-btn, button, a, input, select, textarea")) {
              return;
            }
            toggleExpand();
          }
        },
          el("div", { class: "w2-rule__ord" }, buildOrderGrip(item, idx, minIdx, maxIdx), upBtn, dnBtn),
          el("span", { class: "w2-rule-num", text: "#" + (idx + 1) }),
          togBtn,
          el("span", { class: "w2-rule__src", "data-rule-col": "source" },
            el("span", { text: item.source_label, title: item.source_label }),
            el("b", { text: fmtInt(item.count) })
          ),
          el("span", { class: routeChipClass(item.action), "data-rule-col": "route", text: item.action_label }),
          el("div", { class: "w2-rule__swcell" }, swBtn),
          el("div", { class: "w2-rule__mcell" }, moreBtn)
        ),
        el("div", { class: "w2-rule__body", id: bodyId, hidden: !open },
          el("div", { class: "w2-rule__meta" },
            el("div", { class: "w2-rule__domains", text: domainsLine }),
            el("div", { class: "w2-rule__tags" }, tags)
          ),
          bodyBtn
        )
      );
    });

    return el("div", { class: "gx-card w2-card-compact", id: "rlPriorityCard" },
      el("div", { class: "gx-card__head" },
        el("div", { class: "gx-card__lead" },
          el("div", { class: "gx-card__ic" }, svgIcon("filter", 20)),
          el("div", { class: "gx-card__tt" },
            el("div", { class: "gx-card__titlerow" }, el("h2", { class: "gx-card__title", text: t("rl.prioTitle") })),
            el("div", { class: "gx-desc", text: t("rl.prioDesc") })
          )
        ),
        el("div", { class: "gx-card__acts" },
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-168-34",
            id: "rlAddRuleBtn",
            onClick: () => openRuleModal(null)
          }, svgIcon("plus", 14), el("span", { text: t("rl.addRule") }))
        )
      ),
      dirtyBar,
      el("div", { class: "w2-rules-wrap" },
        headRow,
        el("div", { class: "w2-rules", id: "rulesList" }, ruleNodes)
      )
    );
  }

  // ── Card 3 (Bottom-Left): Custom Domain Lists (deduplicated) ─────────────
  function buildCustomListsCard() {
    const customItems = dedupedCustomLists();
    const fileInput = el("input", {
      type: "file",
      accept: ".txt,.json,.lst,.conf,.list",
      class: "w2-rl-file-hidden",
      onChange: (ev) => {
        const file = ev.target.files && ev.target.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
          const baseName = str(file.name).replace(/\.[A-Za-z0-9]+$/, "").slice(0, 64);
          openCustomListModal(null, baseName, str(reader.result || ""), "file");
        };
        reader.readAsText(file, "utf-8");
        ev.target.value = "";
      }
    });

    const rows = customItems.map((cl) => {
      const isRemote = cl.kind === "remote";
      const total = Number(cl.entries_count || (Number(cl.domains_count || 0) + Number(cl.cidrs_count || 0)));
      const metaText = isRemote
        ? t("rl.metaRemote", { n: fmtInt(total) })
        : t("rl.metaManual", { n: fmtInt(total) });

      return el("div", { class: "gx-list__i", "data-custom-list-id": cl.id },
        el("div", { class: "gx-list__ic" + (isRemote ? " gx-list__ic--accent" : "") },
          svgIcon(isRemote ? "file" : "pen", 16)
        ),
        el("div", { class: "gx-list__b" },
          el("div", { class: "gx-list__t" },
            el("span", { class: "gx-list__title", title: cl.name, text: cl.name }),
            cl.sha256_ok ? el("span", { class: "w2-mono-pill w2-mono-pill--ok", text: t("fmt.rlShaOk") }) : null
          ),
          el("div", { class: "gx-list__meta", title: metaText, text: metaText })
        ),
        el("div", { class: "gx-list__btns" },
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-128",
            "data-col-btn": "03-lists",
            onClick: () => openCustomListModal(cl.id)
          }, t("rl.editBtn"))
        )
      );
    });

    // Built-in RoscomVPN auto catalog row
    const groups = isObj(S.rulesDoc && S.rulesDoc.groups) ? S.rulesDoc.groups : null;
    const roscomReady = Boolean(S.rulesDoc && S.rulesDoc.lists);
    const roscomCount = groups ? (Number(groups.block || 0) + Number(groups.force || 0) + Number(groups.direct || 0)) : 0;
    const roscomMeta = t("rl.roscomMeta", { n: fmtInt(roscomCount) });

    const roscomBtn = el("button", {
      type: "button",
      class: "ga-btn ga-btn--tertiary w2-btn-128",
      "data-col-btn": "03-lists",
      onClick: async () => {
        roscomBtn.disabled = true;
        try {
          await apiReq("POST", "/api/rules/update", { force: false });
          notify(t("rl.listRefreshed"), "success");
          await fetchAllData(false);
        } catch (err) {
          roscomBtn.disabled = false;
          notify(str(err && err.message), "danger");
        }
      }
    }, t("rl.refreshBtn"));

    rows.push(
      el("div", { class: "gx-list__i", "data-builtin-list": "roscomvpn" },
        el("div", { class: "gx-list__ic" }, svgIcon("globe", 16)),
        el("div", { class: "gx-list__b" },
          el("div", { class: "gx-list__t" },
            el("span", { class: "gx-list__title", title: t("rl.roscomTitle"), text: t("rl.roscomTitle") }),
            el("span", {
              class: "w2-mono-pill " + (roscomReady ? "w2-mono-pill--ok" : "w2-mono-pill--warn"),
              text: roscomReady ? t("rl.roscomOk") : t("rl.roscomWait")
            })
          ),
          el("div", { class: "gx-list__meta", title: roscomMeta, text: roscomMeta })
        ),
        el("div", { class: "gx-list__btns" }, roscomBtn)
      )
    );

    return el("div", { class: "gx-card w2-card-compact", "data-pair": "b-l", id: "rlListsCard" },
      el("div", { class: "gx-card__head w2-nowrap-head w2-head-eq" },
        el("div", { class: "gx-card__lead" },
          el("div", { class: "gx-card__ic" }, svgIcon("file", 20)),
          el("div", { class: "gx-card__tt" },
            el("div", { class: "gx-card__titlerow" }, el("h2", { class: "gx-card__title", text: t("rl.listsTitle") })),
            el("div", { class: "gx-desc", title: t("rl.listsDesc"), text: t("rl.listsDesc") })
          )
        ),
        el("div", { class: "gx-card__acts" },
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-128",
            id: "rlNewListBtn",
            "data-col-btn": "03-lists",
            onClick: () => openCustomListModal(null)
          }, svgIcon("plus", 13), el("span", { text: t("rl.newList") }))
        )
      ),
      el("div", { class: "gx-list w2-col-list" }, rows),
      el("div", { class: "w2-card__foot" },
        fileInput,
        el("div", { class: "w2-foot-btns" },
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-min168-34",
            id: "rlImportFileBtn",
            onClick: () => fileInput.click()
          }, t("rl.importFile")),
          el("button", {
            type: "button",
            class: "ga-btn ga-btn--tertiary w2-btn-min168-34",
            id: "rlImportUrlBtn",
            onClick: () => openCustomListModal(null, "", "", "remote")
          }, svgIcon("globe", 14), el("span", { text: t("rl.importUrl") }))
        ),
        el("span", { class: "gx-small w2-foot-note", text: t("rl.listsFoot") })
      )
    );
  }

  // ── Card 4 (Bottom-Right): Public DoH/DoT & DNS Protection ───────────────
  function buildDohCard() {
    const doh = S.dohDoc || {};
    const guardOn = Boolean(doh.block_public);
    const supported = doh.vpn_only === true;
    const enabled = supported && doh.server_enabled === true;
    const locked = !supported || (!enabled && Boolean(doh.server_error));
    const reason = { gateway: "rl.vpnDnsGateway", certificate: "rl.vpnDnsCert",
      unavailable: "rl.vpnDnsError" }[doh.server_error];
    const hint = !supported ? t("rl.vpnDnsUpdate") : reason ? t(reason) : t("rl.dohFoot");
    const df = isObj(doh.dns_filter) ? doh.dns_filter : {};
    const adsOn = df.block_ads === true;
    const adsEff = df.ads_effective !== undefined ? df.ads_effective === true : adsOn;
    const torOn = df.block_torrent !== undefined
      ? df.block_torrent === true
      : Boolean(S.rulesDoc && S.rulesDoc.block_torrent === true);
    const torEff = df.torrent_effective !== undefined ? df.torrent_effective === true : torOn;
    const blockedCount = fmtInt(df.blocked_domains_count || 0);

    const change = async (vpn, want) => {
      dohSw.disabled = vpnSw.disabled = true;
      try {
        const res = await apiReq("PUT", "/api/rules/doh", vpn ? { server_enabled: want } : { block_public: want });
        if (res && res.doh) S.dohDoc = res.doh;
        else if (res && res.block_public !== undefined) S.dohDoc = res;
        if (res && res.status) S.rulesDoc = res.status;
        if (vpn && want && !(S.dohDoc && S.dohDoc.doh_active && S.dohDoc.dot_active)) {
          notify(t("rl.vpnDnsError"), "danger");
        } else {
          const key = vpn ? (want ? "rl.vpnDnsOn" : "rl.vpnDnsOff")
            : (want ? "rl.dohToggledOn" : "rl.dohToggledOff");
          notify(t(key), "success");
        }
        render();
        runDryRunQuiet();
      } catch (err) {
        dohSw.disabled = false;
        vpnSw.disabled = locked;
        notify(str(err && err.message), "danger");
      }
    };
    const dohSw = el("button", {
      type: "button", role: "switch", id: "rlDohSwitch",
      "aria-checked": String(guardOn), "aria-label": t("rl.dohSwAria"),
      class: "gx-track" + (guardOn ? " is-on" : ""),
      onClick: () => change(false, !guardOn)
    });
    const vpnSw = el("button", {
      type: "button", role: "switch", id: "rlVpnDnsSwitch", disabled: locked,
      "aria-checked": String(enabled), "aria-label": t("rl.vpnDns"), title: hint,
      class: "gx-track" + (enabled ? " is-on" : ""),
      onClick: () => change(true, !enabled)
    });
    function endpoint(proto, label, copyKey) {
      const url = str(doh[proto + "_url"] || "");
      const up = enabled && doh[proto + "_active"] === true && Boolean(url);
      const copy = up && el("button", {
        type: "button", class: "w2-copy-btn", "aria-label": t(copyKey), title: t(copyKey),
        onClick: () => copyEndpoint(copy, url)
      }, svgIcon("copy", 13));
      return el("div", { class: "gx-kv__row" },
        el("div", { class: "gx-kv__k", text: t(label) }),
        el("div", { class: "gx-kv__v gx-kv__v--mono" },
          el("div", { class: "w2-mono-row" },
            el("span", { class: "w2-mono-line", title: up ? url : hint,
              text: up ? str(doh[proto + "_display"] || url) : "—" }), copy)),
        el("div", { class: "gx-kv__end" },
          el("span", { class: "gx-chip " + (up ? "gx-chip--success" : "gx-chip--tag") + " w2-badge-96",
            "data-col-badge": "03-doh", text: t(up ? "rl.stActive" : "rl.vpnDnsNoAnswer") })));
    }

    const filterSubText = !adsOn
      ? t("rl.dnsFilterOff")
      : (adsEff ? t("rl.dnsFilterSubOn", { n: blockedCount }) : t("rl.dnsFilterSchedOff"));
    const torSubText = !torOn
      ? t("rl.torrentFilterOff")
      : (torEff ? t("rl.torrentFilterSubOn") : t("rl.torrentFilterSchedOff"));

    return el("div", { class: "gx-card w2-card-compact", "data-pair": "b-r", id: "rlDohCard" },
      el("div", { class: "gx-card__head w2-nowrap-head w2-head-eq" },
        el("div", { class: "gx-card__lead" },
          el("div", { class: "gx-card__ic" }, svgIcon("shield", 20)),
          el("div", { class: "gx-card__tt" },
            el("div", { class: "gx-card__titlerow" }, el("h2", { class: "gx-card__title", text: t("rl.dohTitle") })),
            el("div", { class: "gx-desc", title: t("rl.dohDesc"), text: t("rl.dohDesc") })
          )
        ),
        el("div", { class: "gx-card__acts" }, dohSw)
      ),
      el("div", { class: "gx-kv w2-kv-doh" },
        el("div", { class: "gx-kv__row" },
          el("div", { class: "gx-kv__k", text: t("rl.vpnDns") }),
          el("div", { class: "gx-kv__v gx-kv__v--mono", text: str(doh.bootstrap_ip || "—") }),
          el("div", { class: "gx-kv__end" }, vpnSw)
        ),
        enabled && endpoint("doh", "fmt.rlDoh", "rl.copyDoh"),
        enabled && endpoint("dot", "fmt.rlDot", "rl.copyDot"),
        el("div", { class: "gx-kv__row" },
          el("div", { class: "gx-kv__k", text: t("rl.dnsFilterK") }),
          el("div", { class: "gx-kv__v" },
            el("div", { class: "gx-kv__text" },
              document.createTextNode(t("rl.dnsFilterMain")),
              el("small", { text: filterSubText })
            )
          ),
          el("div", { class: "gx-kv__end" },
            el("span", { class: "gx-chip gx-chip--tag w2-badge-96", "data-col-badge": "03-doh", text: t(adsOn && adsEff ? "rl.stActive" : "rl.vpnDnsDisabled") })
          )
        ),
        el("div", { class: "gx-kv__row", "data-doh-filter": "torrent" },
          el("div", { class: "gx-kv__k", text: t("rl.torrentFilterK") }),
          el("div", { class: "gx-kv__v" },
            el("div", { class: "gx-kv__text" },
              document.createTextNode(t("rl.torrentFilterMain")),
              el("small", { text: torSubText })
            )
          ),
          el("div", { class: "gx-kv__end" },
            el("span", { class: "gx-chip gx-chip--tag w2-badge-96", "data-col-badge": "03-doh", text: t(torOn && torEff ? "rl.stActive" : "rl.vpnDnsDisabled") })
          )
        )
      ),
      el("div", { class: "w2-card__foot" },
        el("button", {
          type: "button",
          class: "ga-btn ga-btn--tertiary w2-btn-min168-34",
          id: "rlMobileDnsBtn",
          onClick: () => openMobileDnsSetupModal()
        }, t("rl.mobileSetup")),
        el("span", { class: "gx-small w2-foot-note", title: hint, text: hint })
      )
    );
  }

  // ── Top-Level Render & Part Lifecycle ────────────────────────────────────
  function render() {
    if (!S.host) return;
    closeMenu();
    if (S.loading && !S.priorityDoc) {
      safeReplaceChildren(
        S.host,
        el("div", { class: "w2-rl-stack", "data-part-view": ID },
          el("div", { class: "gx-card w2-card-compact" },
            el("div", { class: "gx-desc", text: t("rl.loading") })
          )
        )
      );
      return;
    }
    if (S.err && !S.priorityDoc) {
      safeReplaceChildren(
        S.host,
        el("div", { class: "w2-rl-stack", "data-part-view": ID },
          el("div", { class: "gx-card w2-card-compact" },
            el("div", { class: "w2-dryrun__err", text: S.err }),
            el("button", {
              type: "button",
              class: "ga-btn ga-btn--tertiary w2-btn-36",
              onClick: () => fetchAllData(true)
            }, t("rl.retry"))
          )
        )
      );
      return;
    }
    const root = el("div", { class: "w2-rl-stack", "data-part-view": ID },
      buildDryRunCard(),
      buildPriorityCard(),
      el("div", { class: "w2-grid2-eq", id: "rulesBottomGrid" },
        buildCustomListsCard(),
        buildDohCard()
      )
    );
    safeReplaceChildren(S.host, root);
  }

  function mount(box) {
    ensureStylesheet();
    S.host = box;
    fetchAllData(true);
  }

  document.addEventListener("click", (ev) => {
    if (S.menuEl && !S.menuEl.contains(ev.target)) closeMenu();
  });

  const partDef = {
    build: (box) => mount(box),
    mount: (box) => mount(box),
    refresh: () => fetchAllData(false),
    phone: (box) => mount(box),
    head: () => ({ crumb: [t("rl.backRules")], title: t("rl.pageTitle") }),
    phoneHead: () => ({
      back: { label: t("rl.backRules"), go: () => { if (K && K.goNav) K.goNav("rules", {}); } },
      title: t("rl.pageTitle")
    }),
    dirty: () => isDirty(),
    save: () => savePriorityOrder(),
    discard: () => cancelPriorityOrder(),
    pure: {
      isRfRestrictedToken,
      containsRfRestrictedText,
      buildOpencckMultiUrl,
      parseOpencckSitesFromUrl,
      dedupedCustomLists
    },
    leave: () => {
      S.seq += 1;
      closeMenu();
      closeModal();
      S.host = null;
    }
  };

  window.KaskadRulesLists = partDef;
  if (K) {
    if (typeof K.registerPart === "function") K.registerPart(ID, partDef);
    else if (typeof K.part === "function") K.part(ID, partDef);
  }
})();
