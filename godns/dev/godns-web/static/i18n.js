// Bilingual i18n runtime for goDNS pro web panel.
// Initial dictionary is injected inline by server.py (`window.__GODNS_I18N__` and `window.__GODNS_LANG__`)
// so the first paint needs zero network requests. Switching RU/EN dynamically loads `./lang/<code >.json`
// on demand and caches it in memory.

const INITIAL_LANG = (typeof window !== 'undefined' && window.__GODNS_LANG__ === 'en') ? 'en' : 'ru';
const INITIAL_DICT = (typeof window !== 'undefined' && window.__GODNS_I18N__) || {};

const CACHE = { [INITIAL_LANG]: INITIAL_DICT };
let activeLang = INITIAL_LANG;
let activeDict = INITIAL_DICT;
const listeners = new Set();

export const LANG = INITIAL_LANG;
export const getLang = () => activeLang;

export function t(key, ...args) {
  let s = Object.prototype.hasOwnProperty.call(activeDict, key)
    ? activeDict[key]
    : (Object.prototype.hasOwnProperty.call(INITIAL_DICT, key) ? INITIAL_DICT[key] : key);
  for (let i = 0; i < args.length; i += 1) {
    s = s.split('{' + i + '}').join(String(args[i] ?? ''));
  }
  return s;
}

export const tt = (...keys) => keys.map((k) => t(k));

export function onLangChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

async function fetchDict(code) {
  if (CACHE[code] && Object.keys(CACHE[code]).length > 0) return CACHE[code];
  try {
    const verMap = (typeof window !== 'undefined' && window.__GODNS_LANG_VER__) || {};
    const ver = typeof verMap[code] === 'string' ? verMap[code].trim() : '';
    const url = ver ? `./lang/${code}.json?v=${encodeURIComponent(ver)}` : `./lang/${code}.json`;
    const res = await fetch(url, { credentials: 'same-origin', cache: ver ? 'default' : 'no-cache' });
    if (res.ok) {
      const json = await res.json();
      if (json && typeof json === 'object') {
        CACHE[code] = json;
        return json;
      }
    }
  } catch (e) {
    // Offline or restricted mode: keep fallback dictionary
  }
  return CACHE[code] || INITIAL_DICT;
}

export async function setLang(next, persist = true) {
  const code = next === 'en' ? 'en' : 'ru';
  const dict = await fetchDict(code);
  activeLang = code;
  activeDict = dict;
  if (typeof document !== 'undefined') {
    document.documentElement.lang = code;
  }
  if (persist) {
    try { localStorage.setItem('godns-lang', code); } catch (e) { /* private mode */ }
  }
  listeners.forEach((fn) => {
    try { fn(code); } catch (e) { /* ignore listener failure */ }
  });
  return code;
}

export async function initI18n() {
  let saved = '';
  try { saved = localStorage.getItem('godns-lang') || ''; } catch (e) { saved = ''; }
  if ((saved === 'ru' || saved === 'en') && saved !== activeLang) {
    await setLang(saved, false);
  } else if (typeof document !== 'undefined') {
    document.documentElement.lang = activeLang;
  }
  return activeLang;
}
