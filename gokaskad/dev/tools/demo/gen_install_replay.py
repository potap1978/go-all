#!/usr/bin/env python3
"""The installer replay of the public demo (tools/build_demo.py): tools/demo/install-replay.json from the REAL strings
of install.sh — the catalog M_ru_* / M_en_* of its K3_I18N block — in the order a fresh install prints them
(language → time zone → steps 1–8 → nftables → hosting promo → Quick Start link → main menu).

    python3 tools/demo/gen_install_replay.py [install.sh] [out.json]      (defaults: the repository's)

Run it each release (build_demo.py says when the JSON is of another version). Needs qrencode for the QR rows.
Fake data only: server 203.0.113.10, port 43210, link secrets DEMO…, partner links are the real public ones (vk.cc).
The order of the screens is written here (build()); a key that left the catalog fails the run (KeyError).
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "install.sh")
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "install-replay.json")
IP4 = "203.0.113.10"
IFACE = "eth0"
PORT = "43210"
SETUP_URL = "https://%s:%s/setup-%s/?t=%s" % (IP4, PORT, "DEMO" + "0" * 28, "DEMO" + "0" * 16)
PANEL_MASK = "https://%s:%s/app-DEMO••••0000/" % (IP4, PORT)
UNTIL = {"ru": "15.11, 18:42", "en": "Nov 15, 18:42"}  # k3_date dt format; fake moment (+24 h TTL)
W = 79                                                # 80-column terminal: k3_gw_fold folds at cols-1

# ── catalog: M_<lang>_<KEY>='text' lines of the K3_I18N block; the version line ──
cat = {"ru": {}, "en": {}}
VER = None
HOST = {}                         # K3_HOST_URL_<ID>='https://…' — the owner's public partner links, one place
with open(SRC, encoding="utf-8", errors="replace") as f:
    for ln in f:
        ln = ln.rstrip("\n")
        if VER is None:
            m = re.match(r'^KASKAD_VERSION="([0-9.]+)"$', ln)
            if m:
                VER = m.group(1)
                continue
        m = re.match(r"^K3_HOST_URL_([A-Z0-9]+)='(https://[^']+)'$", ln)
        if m:
            HOST.setdefault(m.group(1), m.group(2))
            continue
        m = re.match(r"^M_(ru|en)_([A-Za-z0-9_]+)='(.*)'$", ln)
        if m:
            cat[m.group(1)].setdefault(m.group(2), m.group(3).replace("'\\''", "'"))
if not VER or len(cat["ru"]) < 100:
    sys.exit("gen_install_replay: no KASKAD_VERSION or no K3_I18N catalog in %s" % SRC)
for provider in ("ADMINVPS", "CLOUDVPS", "AEZA"):
    if provider not in HOST:
        sys.exit("gen_install_replay: no K3_HOST_URL_%s in %s" % (provider, SRC))


def t(lang, key):
    return cat[lang].get(key) or cat["ru"][key]


def tf(lang, key, *a):
    return t(lang, key) % a


def fold(text, w=W, add="  "):
    """k3_gw_fold1: greedy by words, «—» sticks to the word before it, continuation gets ``add``."""
    if len(text) <= w:
        return [text]
    lead = text[: len(text) - len(text.lstrip(" "))]
    words = []
    for wd in text.split():
        if words and wd in ("—", "–"):
            words[-1] += " " + wd
        else:
            words.append(wd)
    out, cur = [], ""
    for wd in words:
        if not cur:
            cur = lead + wd
        elif len(cur + " " + wd) > w:
            out.append(cur)
            cur = lead + add + wd
        else:
            cur += " " + wd
    if cur:
        out.append(cur)
    return out


def qr(url, margin=None):
    cmd = ["qrencode", "-t", "UTF8"] + (["-m", str(margin)] if margin is not None else []) + [url]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.rstrip("\n").split("\n")


def out(s):
    return {"k": "out", "s": s}


def wait(ms):
    return {"k": "wait", "ms": ms}


def step_ok(n, text):
    return out("  {cyan}[%d/8]{/}  {green}✓{/}   %s" % (n, text))


BOX = "═" * 62


def build(lang):
    L = lambda k: t(lang, k)            # noqa: E731
    ev = []
    ch = {
        "ru": ["Скачивание", "Язык и часовой пояс", "Проверки и пакеты", "Ядро goKaskad K-3 и сеть",
               "Промо хостинга", "Квик-старт в браузере", "Главное меню"],
        "en": ["Download", "Language and time zone", "Checks and packages", "goKaskad K-3 core and network",
               "Hosting promo", "Quick Start in the browser", "Main menu"],
    }[lang]

    # 1. Download: README one-liner; K3_G bootstrap copies the script to a temp file silently and re-runs it
    ev.append({"k": "chapter", "s": ch[0]})
    ev.append({"k": "cmd", "s": "KASKAD_BRANCH=main bash \\\n  "
                                 "<(curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/gokaskad/main/install.sh)"})
    ev.append(wait(1200))

    # 2. Language (k3_lang_first) and time zone (k3_tz_first)
    ev.append({"k": "chapter", "s": ch[1]})
    ev.append({"k": "clear"})
    ev.append(out(""))
    ev.append(out("{magenta}━━━ goKaskad K-3 v%s ━━━{/}" % VER))
    ev.append(out(""))
    ev.append(out("  Язык / Language"))
    ev.append(out("    1) Русский"))
    ev.append(out("    2) English"))
    dflt = "1" if lang == "ru" else "2"          # default by the terminal locale: ru* -> 1, else 2
    ev.append({"k": "ask", "s": "Выбор / Choice [%s]: " % dflt, "a": dflt})
    ev.append(out(""))
    for ln in fold(L("GWTZ_FIRST_Q")):
        ev.append(out(ln))
    for i, opt in enumerate([L("GWTZ_FIRST_MOSCOW"), L("GWTZ_OTHER"), "UTC"], 1):
        ev.append(out(" %d) %s" % (i, opt)))
    ev.append({"k": "ask", "s": tf(lang, "C_CHOICE_DEF", "1"), "a": ""})

    # 3. Checks and packages (run_startup steps 1-5)
    ev.append({"k": "chapter", "s": ch[2]})
    ev.append({"k": "clear"})
    ev.append(out(""))
    ttl = "goKaskad K-3 v%s — %s" % (VER, L("I_LOADING"))
    rpad = max(62 - 14 - len(ttl), 1)
    ev.append(out("{magenta}╔%s╗{/}" % BOX))
    ev.append(out("{magenta}║%s%s%s║{/}" % (" " * 14, ttl, " " * rpad)))
    ev.append(out("{magenta}╚%s╝{/}" % BOX))
    ev.append(out(""))
    ev.append(wait(400))
    ev.append(step_ok(1, L("I_S1_OK")))
    ev.append(wait(300))
    ev.append(step_ok(2, L("I_S2_OK")))
    ev.append(wait(300))
    ev.append(step_ok(3, L("I_S3_OK")))
    ev.append(wait(300))
    ev.append(step_ok(4, L("I_S4_OK")))
    ev.append({"k": "bar", "s": L("I_S5"), "ms": 4000})      # «⏳ Установка пакетов» + a dot every second
    ev.append(step_ok(5, L("I_S5_OK")))

    # 4. Kaskad 3 core and network (steps 6-8, nftables engine, ready)
    ev.append({"k": "chapter", "s": ch[3]})
    ev.append({"k": "bar", "s": L("I_S6"), "ms": 2500})      # «⏳ Ядро goKaskad K-3...»: unpack to /opt/kaskad
    ev.append(step_ok(6, L("I_S6_OK")))
    ev.append(wait(300))
    ev.append(step_ok(7, tf(lang, "I_S7_OK", IFACE)))
    ev.append(wait(500))
    ev.append(step_ok(8, "IP: " + IP4))
    ev.append(out("{yellow}[*] %s{/}" % L("I_ENG_ON")))
    ev.append(wait(1500))
    ev.append(out("{green}✓ %s{/}" % L("I_ENG_OK")))
    ev.append(out(""))
    ev.append(out("  {cyan}[{/}{green}%s{/}{cyan}]{/} {green}100%%{/}" % ("█" * 40)))
    ev.append(out(""))
    ev.append(out("  {green}✅  %s{/}" % tf(lang, "I_READY", VER)))
    ev.append(out(""))
    ev.append(wait(2000))

    # 5. Hosting promo (show_promo)
    ev.append({"k": "chapter", "s": ch[4]})
    ev.append({"k": "clear"})
    ev.append(out(""))
    pt = L("I_PROMO_TITLE")
    ev.append(out("{magenta}╔%s╗{/}" % BOX))
    ev.append(out("{magenta}║ %s%s║{/}" % (pt, " " * max(61 - len(pt), 0))))
    ev.append(out("{magenta}╚%s╝{/}" % BOX))
    ev.append(out(""))
    ev.append(out("{cyan}🌍 %s{/}" % L("I_PROMO_RUEU")))
    ev.append(out("{bold} >>> %s{/}" % HOST["ADMINVPS"]))
    for code, key in (("OFF60", "I_PROMO_OFF60"), ("antenka20", "I_PROMO_3M"), ("antenka6", "I_PROMO_6M"),
                      ("antenka12", "I_PROMO_12M")):
        ev.append(out(" {yellow}%-12s{/} : {bold}%s{/}" % (code, L(key))))
    ev.append(out(""))
    ev.append(out("{cyan}🇧🇾 %s{/}" % L("I_PROMO_BY")))
    ev.append(out("{bold} >>> %s{/}" % HOST["CLOUDVPS"]))
    ev.append(out(" {yellow}%-12s{/} : {bold}%s{/}" % ("OFF60", L("I_PROMO_OFF60"))))
    ev.append(out(""))
    ev.append(out("{cyan}%s{/}" % L("I_PROMO_AEZA")))
    ev.append(out("{bold} >>> %s{/}" % HOST["AEZA"]))
    ev.append(out(""))
    ev.append(out("{yellow}%s{/}" % L("I_PROMO_QR")))
    ev.append(wait(900))
    ev.append(out("3...2...1..."))
    ev.append(wait(2100))
    ev.append(out(""))
    ev.append(out(""))
    for ln in qr(HOST["ADMINVPS"]):
        ev.append(out(ln))
    ev.append(out(""))
    ev.append(wait(7000))  # the QR stays long enough to scan with a phone
    ev.append({"k": "ask", "s": L("C_ENTER"), "a": ""})

    # 6. Quick Start in the browser (k3_setup_offer_fresh + k3_setup_show start)
    ev.append({"k": "chapter", "s": ch[5]})
    ev.append({"k": "clear"})
    ev.append(out("{cyan}━━━ goKaskad K-3 v%s ━━━{/}" % VER))
    ev.append(out(""))
    ev.append(out(L("I_QS_Q")))
    ev.append(out(" 1) " + L("I_QS_WEB")))
    ev.append(out(" 2) " + L("I_QS_SSH")))
    ev.append({"k": "ask", "s": tf(lang, "C_CHOICE_DEF", "1"), "a": "1"})
    ev.append(out("{yellow}[*] %s{/}" % L("I_QS_WAIT")))
    ev.append(wait(3500))
    ev.append(out(""))
    ev.append(out(L("I_QS_OPEN")))
    ev.append(out("{bold}%s{/}" % SETUP_URL))
    for ln in qr(SETUP_URL, margin=1):
        ev.append(out(ln))
    ev.append(out(tf(lang, "I_QS_UNTIL_PORT", UNTIL[lang], PORT)))
    ev.append({"k": "ask", "s": L("C_ENTER"), "a": ""})

    # 7. Main menu (show_menu -> k3_menu_draw)
    ev.append({"k": "chapter", "s": ch[6]})
    ev.append({"k": "clear"})
    ev.append(out("{magenta}━━━ anten-ka · goKaskad K-3 v%s · github.com/potap1978/go-all ━━━{/}" % VER))
    ev.append(out("{bold}IP:{/} {green}%s{/} · %s (nftables)" % (IP4, L("MM_H_NOFWD"))))
    ev.append(out("{bold}%s{/} {cyan}%s{/} {dim}%s{/}" % (L("MM_H_PANEL"), PANEL_MASK, L("MM_H_REVEAL"))))
    ev.append(out("{bold}%s{/} %s {dim}%s{/}" % (L("MM_H_GW"), L("MM_ST_NOTSET"), L("MM_H_GW_HINT"))))
    ev.append(out("{green}✓{/} {dim}%s{/}" % L("MM_H_ALLOK")))
    ev.append(out("{dim}%s{/}" % ("─" * 76)))
    items = [("1", "AmneziaWG / WireGuard (UDP)", ""), ("2", "VLESS / XRay (TCP)", ""),
             ("3", "TProxy / MTProto (TCP)", ""), ("4", L("MM_I4"), ""), ("5", L("MM_I5"), ""),
             ("6", "Ping (live)", ""), ("7", L("MM_I7"), ""), ("8", "Telegram Bot", ""),
             ("9", L("MM_I9"), "red"), ("10", L("MM_I10"), "red"), ("11", L("MM_I11"), "yellow"),
             ("12", "PROMO", ""), ("13", L("MM_I13"), ""), ("14", L("MM_I14"), ""), ("15", L("MM_I15"), "red"),
             ("16", L("MM_I16"), ""), ("17", L("MM_I17"), ""), ("18", L("MM_I18"), ""), ("19", L("MM_I19"), ""),
             ("20", L("MM_I20"), ""), ("21", L("MM_I21"), ""), ("22", L("MM_I22"), ""), ("0", L("MM_I0"), "dim")]

    def cell(it):
        num, label, color = it
        plain = "%2s) %s" % (num, label)
        txt = "%2s) " % num + ("{%s}%s{/}" % (color, label) if color else label)
        return txt, len(plain)

    left, col = 11, 38
    rows = max(len(items) - left, left)
    for i in range(rows):
        line, pad = "", col
        if i < left:
            line, wl = cell(items[i])
            pad = col - wl
        j = i + left
        if j < len(items):
            c, _ = cell(items[j])
            line += " " * max(pad, 1) + c
        ev.append(out(line))
    ev.append(out(L("C_CHOICE")))
    ev.append(wait(4000))
    return ev


SOURCES = [
    {"chapter": "Download / Скачивание",
     "refs": ["README.md (one-liner, main)", "install.sh (K3_G bootstrap: temp copy + exec, prints nothing)"]},
    {"chapter": "Language and time zone / Язык и часовой пояс",
     "refs": ["install.sh k3_lang_first (bilingual screen, default by locale)",
              "install.sh k3_tz_first", "install.sh k3_choose", "install.sh k3_gw_fold1",
              "GWTZ_FIRST_Q", "GWTZ_FIRST_MOSCOW", "GWTZ_OTHER", "C_CHOICE_DEF"]},
    {"chapter": "Checks and packages / Проверки и пакеты",
     "refs": ["install.sh run_startup (banner, steps 1-5)", "I_LOADING", "I_S1_OK", "I_S2_OK",
              "I_S3_OK", "I_S4_OK", "I_S5", "I_S5_OK"]},
    {"chapter": "goKaskad K-3 core and network / Ядро goKaskad K-3 и сеть",
     "refs": ["install.sh run_startup (steps 6-8, 100% bar, ready)",
              "install.sh k3_startup_engine (fresh: silent switch to nftables)", "I_S6", "I_S6_OK",
              "I_S7_OK", "I_ENG_ON", "I_ENG_OK", "I_READY"]},
    {"chapter": "Hosting promo / Промо хостинга",
     "refs": ["install.sh show_promo", "install.sh K3_HOST_URL_* (read from install.sh: the owner's public partner links)",
              "I_PROMO_TITLE", "I_PROMO_RUEU", "I_PROMO_BY", "I_PROMO_OFF60", "I_PROMO_3M", "I_PROMO_6M",
              "I_PROMO_12M", "I_PROMO_AEZA", "I_PROMO_QR", "C_ENTER"]},
    {"chapter": "Quick Start in the browser / Квик-старт в браузере",
     "refs": ["install.sh k3_setup_offer_fresh", "install.sh k3_setup_show start",
              "install.sh k3_gw_offer_fresh (silent after Quick Start)", "install.sh k3_gw_pause",
              "lib/kaskad/setup/link.py (https://<IP>:<port>/setup-<32>/?t=<token>)",
              "lib/kaskad/panel/conf.py PUBLIC_PORTS 30000-60999", "I_QS_Q", "I_QS_WEB", "I_QS_SSH",
              "I_QS_WAIT", "I_QS_OPEN", "I_QS_UNTIL_PORT", "C_ENTER"]},
    {"chapter": "Main menu / Главное меню",
     "refs": ["install.sh show_menu", "install.sh k3_head_lines", "install.sh k3_menu_items",
              "install.sh k3_menu_draw", "lib/kaskad/summary.py _panel (masked URL)",
              "lib/kaskad/panel/conf.py mask_path", "MM_H_NOFWD", "MM_H_PANEL", "MM_H_REVEAL", "MM_H_GW",
              "MM_ST_NOTSET", "MM_H_GW_HINT", "MM_H_ALLOK", "MM_I4..MM_I22", "MM_I0", "C_CHOICE"]},
]

doc = {"version": VER, "sources": SOURCES, "ru": build("ru"), "en": build("en")}
for lang in ("ru", "en"):
    for e in doc[lang]:
        s = e.get("s", "")
        vis = re.sub(r"\{/?[a-z]*\}", "", s)
        assert "\t" not in s, s
        assert all(len(line) <= 100 for line in vis.splitlines()), vis
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(doc, f, ensure_ascii=False, indent=1)
    f.write("\n")
for lang in ("ru", "en"):
    kinds = {}
    for e in doc[lang]:
        kinds[e["k"]] = kinds.get(e["k"], 0) + 1
    print(lang, len(doc[lang]), kinds)
