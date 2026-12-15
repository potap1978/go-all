"""goKaskad K-3 3.3.7.26 — one product name everywhere a person sees it (owner 15.11: «goKaskad K-3»).

Before: three names — «Kaskad» (panel title, sidebar), «Kaskad PRO» (wizard, SSH menu, bot), «goKaskad PRO» (the user
page /p/, the names of keys inside the apps, the subscription title). Now the texts a person reads say «goKaskad K-3»:
the pages (<title>), the web dictionaries (panel, wizard, user page, parts), the catalogs of the core, the SSH texts,
the names of issued keys. Only the values are checked — keys, comments and identifiers (kaskadctl, kaskad-*, /etc/kaskad,
X-Kaskad-Admin, lk.accKaskad) stay. The old products keep their own names: «Kaskad PRO 2.x», «Kaskad PRO 2.13»,
«Kaskad 2.x», «Kaskad free» (migration, the way back to 2.13)."""
# k3-select: dirs=lib/kaskad/panel/static,lib/kaskad/i18n/catalog,lib/kaskad/i18n/sh

import glob
import json
import os
import re
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "goKaskad K-3"
# «Kaskad PRO %s» with the 2.x version of the way back (install.sh: tf MIG_RET_* "$ver", LOG_CMD_IPT of the 2.x command)
OLD_PRO_KEYS = {"M_%s_%s" % (lang, k) for lang in ("ru", "en") for k in ("LOG_CMD_IPT", "MIG_RET_CMD", "MIG_RET_OK")}
# the edition the migration found (kaskad.migrate: «Установлено: Kaskad PRO 2.13», «из Kaskad PRO») — the 2.x product
OLD_PRO_KEYS |= {"migrate.edition.pro", "migrate.origin.pro"}
# a theme palette named like the RU «Каскад»; the name of 3.x before 3.3.7.26 in the list of backups (migrate cli)
BARE_OK_KEYS = {"lk.pKaskad", "migrate.edition.k3old"}
PRO = re.compile(r"(?<![A-Za-z])Kaskad (?i:PRO)(?! 2)")      # «Kaskad Pro» of the share frame too
JS_KV = re.compile(r'''^\s*(?:"([^"]+)"|'([^']+)'|([A-Za-z_$][\w$]*))\s*:\s*(["'])(.*)\4\s*,?\s*$''')
SH_KV = re.compile(r"^(M_[a-z]{2}_[A-Z0-9_]+)='(.*)'\s*$")


def texts(root):
    """[(place, key, value)] — every value a person reads: catalogs, SSH texts, web dictionaries, <title> of pages."""
    out = []
    for f in sorted(glob.glob(os.path.join(root, "lib/kaskad/i18n/catalog/*/*.json"))):
        with open(f, encoding="utf-8") as fh:
            for k, v in json.load(fh).items():
                if isinstance(v, str):
                    out.append((os.path.relpath(f, root), k, v))
    for f in sorted(glob.glob(os.path.join(root, "lib/kaskad/i18n/sh/*.sh"))):
        with open(f, encoding="utf-8") as fh:
            for ln in fh:
                m = SH_KV.match(ln)
                if m:
                    out.append((os.path.relpath(f, root), m.group(1), m.group(2)))
    static = os.path.join(root, "lib/kaskad/panel/static")
    for f in sorted(glob.glob(os.path.join(static, "**/*i18n*.js"), recursive=True)):
        with open(f, encoding="utf-8") as fh:
            for ln in fh:
                m = JS_KV.match(ln)
                if m:
                    out.append((os.path.relpath(f, root), m.group(1) or m.group(2) or m.group(3), m.group(5)))
    for f in sorted(glob.glob(os.path.join(static, "**/*.html"), recursive=True)):
        with open(f, encoding="utf-8") as fh:
            for t in re.findall(r"<title>([^<]*)</title>", fh.read()):
                out.append((os.path.relpath(f, root), "<title>", t))
    return out


def problems(root):
    """What still says an old name: «goKaskad PRO» anywhere, «Kaskad PRO» not of 2.x, a value that is just «Kaskad»,
    a page title other than goKaskad K-3."""
    bad = []
    for place, key, val in texts(root):
        if "goKaskad PRO" in val or NAME + " Pro" in val:
            bad.append((place, key, val))
        elif PRO.search(val) and key not in OLD_PRO_KEYS:
            bad.append((place, key, val))
        elif val.strip() in ("Kaskad", "Kaskad 3") and key not in BARE_OK_KEYS:
            bad.append((place, key, val))
        elif key == "<title>" and val != NAME:
            bad.append((place, key, val))
    return bad


def read(rel):
    with open(os.path.join(REPO, rel), encoding="utf-8") as f:
        return f.read()



# ── the rename touched texts only (owner 15.11): identifiers of 3.3.7.25 are all still here ─────────────────────────
REV25 = "40df6156"                                        # 3.3.7.25, the tree before the rename
UNIT = re.compile(r"(?<![\w@.-])([\w@-]*(?:kaskad|k3)[\w@.-]*\.(?:service|timer|socket|path|target|slice))\b")
PATH = re.compile(r"/(?:etc|var/lib|var/log|var/backups|opt|run|usr/local/bin|usr/local/lib)/(?:go)?kaskad[\w.@/-]*")
ROUTE = re.compile(r'@route\(\s*"([A-Z]+)",\s*r?"([^"]+)"')
STORE = re.compile(r'''["'`](kaskad[-.][\w.:-]*)["'`]''')       # localStorage / sessionStorage keys and the like
ENV = re.compile(r"(?<!\w)((?:KASKAD|K3)_[A-Z0-9_]*[A-Z0-9])(?![\w])")    # KASKAD_LANG, K3_LAYOUT … (env, sh vars)
HEADER = re.compile(r"\b([Xx]-[Kk]askad-[\w-]*\w)")                          # X-Kaskad-Admin, x-kaskad-lang
COOKIE = re.compile(r'''(?:\bCOOKIE\w*\s*=\s*["']|\$cookie_|\bdocument\.cookie\s*=\s*["'`])([\w-]+)''')
NFT = re.compile(r"\btable\s+(?:ip6?|inet)\s+((?:go)?kaskad[\w-]*|k3[\w-]*)"   # table ip kaskad, table ip6 kaskad6
                 r"|\b(?:chain|set|map)\s+([a-z][a-z0-9]*_\w*)\s*\{"          # chain gw_pre { … }, set gw_ru { … }
                 r'''|^[A-Z0-9_]*(?:TABLE|CHAIN)[A-Z0-9_]*\s*=\s*["']((?:go)?kaskad[\w-]*|k3[\w-]*|[a-z]+_[\w-]+)["']'''
                 r'''|^[A-Z][A-Z0-9_]*\s*=\s*["']((?:gw|fwd)_\w+)["']''', re.M)       # LIVE = "gw_live"
LABEL = re.compile(r'''--comment\s+["']?((?:go)?kaskad[^\s"']*)'''             # iptables -m comment --comment kaskad:masq
                   r'''|["']((?:go)?kaskad6?[:_-][^\s"'<>]*)["']''')          # "kaskad:%d:%s", "kaskad-xc", "kaskad_session"
PROFILE = (                                               # what an OS or an app matches a profile or a connection by
    ("lib/kaskad/gw/inbounds/native.py", re.compile(r'"(Payload(?:Identifier|Type))": ("[^"]+"(?: % \w+)?)|(_uuid\([^)]*\))')),
    ("lib/kaskad/gw/inbounds/ikev2.py", re.compile(r'^(NAME) = ("[^"]*")', re.M)),
    ("lib/kaskad/gw/issue_os.py", re.compile(r'^(CONF_BASE|_CONN_NAME) = ("[^"]*"|\{[^}]*\})', re.M)),
    ("lib/kaskad/panel/userpage.py", re.compile(r'"(profile-[a-z-]+)": ')),
)
# removed since 3.3.7.25 on purpose, not by the rename
GONE_OK = {("web keys", "lib/kaskad/panel/static/%s issue.qrInfo" % f) for f in ("i18n-ru.js", "i18n-en.js")}  # fix-26-user 931849f0: unused
# 3.4 removed a redundant password prompt, moved the day filter into the monitoring
# card, and made each day a History button on phones as well as on desktop.
REPLACED_WEB = (
    ("i18n-", "app.js", "login.text", ("login.password", "login.sessionFor", "login.sessionHint")),
    ("pages/diag-i18n-", "pages/diag.js", "dg.dayOnly", ("dg.mon.title", "dg.dayAll")),
    ("pages/ovb-i18n-", "pages/ovb.js", "ovb.d30go", ("ovb.d30aria", "ovb.d30day")),
)
# In 3.4 the address table changed, backup encryption became optional, rules and lists
# merged, and the placeholder cards for forthcoming features became working controls.
# test_panel_static checks these retired labels are no longer used. Keep the exception
# specific to the two original files per language, including the path in the match.
for _lang in ("ru", "en"):
    for _prefix, _retired in (
        ("i18n-", ("bk.expSub", "bk.expWarn", "bk.expWarnT", "bk.pw", "n2.ruLists", "n2.stage2", "n2.stage3",
                   "nt.s.expire", "nt.s.limit", "nt.s.listFail", "nt.s.rf", "st.soonChannels", "st.soonTokens")),
        ("pages/addresses-i18n-", ("adr.col.in", "adr.col.n", "adr.col.out", "adr.one")),
    ):
        GONE_OK.update(("web keys", "lib/kaskad/panel/static/%s%s.js %s" % (_prefix, _lang, k)) for k in _retired)


def _rd(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def identifiers(root):
    """{kind: set} — the names the code, the OS, the browser and the apps hold on to (not what a person reads).
    Each entry is «<file> <name>» except the SH names (global variables of install.sh), the routes (one URL space) and
    the MCP actions (one file): a name renamed in one file and kept in another — the code reads a new path, the
    installer writes the old one — is lost for that file (REV-26-last A2)."""
    out = {k: set() for k in ("catalog keys", "web keys", "sh names", "units", "paths", "routes", "storage", "mcp",
                              "profile", "env", "headers", "cookies", "nft", "labels")}
    per_file = (("units", UNIT), ("paths", PATH), ("env", ENV), ("headers", HEADER), ("cookies", COOKIE), ("nft", NFT),
                ("labels", LABEL))
    for f in glob.glob(os.path.join(root, "lib/kaskad/i18n/catalog/*/*.json")):
        out["catalog keys"].update("%s %s" % (os.path.relpath(f, root), k) for k in json.loads(_rd(f) or "{}"))
    static = os.path.join(root, "lib/kaskad/panel/static")
    for f in glob.glob(os.path.join(static, "**/*i18n*.js"), recursive=True):
        for ln in _rd(f).split("\n"):
            m = JS_KV.match(ln)
            if m:
                out["web keys"].add("%s %s" % (os.path.relpath(f, root), m.group(1) or m.group(2) or m.group(3)))
    for f in glob.glob(os.path.join(root, "lib/kaskad/i18n/sh/*.sh")):
        out["sh names"].update(m.group(1) for m in map(SH_KV.match, _rd(f).split("\n")) if m)
    src = [os.path.join(root, "install.sh")] + [p for p in glob.glob(os.path.join(root, "lib/**/*"), recursive=True)
                                               if p.endswith((".py", ".sh", ".json", ".js", ".service", ".timer", ".conf"))]
    for p in src:
        t, rel = _rd(p), os.path.relpath(p, root)
        if p.endswith("install.sh"):
            t = re.sub(r"(?s)\n# >>> K3_PAYLOAD.*?\n# <<< K3_PAYLOAD", "", t)
        for kind, rx in per_file:
            for m in rx.finditer(t):
                x = next(g for g in m.groups() if g) if rx.groups else m.group(0)     # the group that matched
                out[kind].add("%s %s" % (rel, x.rstrip(".-/") if kind == "paths" else x))
    for f in glob.glob(os.path.join(root, "lib/kaskad/panel/*.py")):
        out["routes"].update(" ".join(m) for m in ROUTE.findall(_rd(f)))
    for f in glob.glob(os.path.join(static, "**/*.js"), recursive=True):
        if "i18n" not in os.path.basename(f) and "mock" not in os.path.basename(f):
            out["storage"].update("%s %s" % (os.path.relpath(f, root), x) for x in STORE.findall(_rd(f)))
    acts = json.loads(_rd(os.path.join(root, "lib/kaskad/mcp/actions.json")) or "{}")
    out["mcp"] = ({"%s = %s" % (k, " ".join(v.get("cmd", []))) for k, v in acts.get("actions", {}).items()}
                  | set(acts.get("hidden", {})))
    for rel, rx in PROFILE:
        for m in rx.finditer(_rd(os.path.join(root, rel))):
            out["profile"].add("%s %s" % (rel, " ".join(g for g in m.groups() if g)))
    return out


def gone(old, new):
    """{kind: [identifiers of ``old`` missing in ``new``]} — renamed or removed; additions are free."""
    bad = {}
    replaced = set()
    for prefix, _, retired, replacements in REPLACED_WEB:
        for lang in ("ru", "en"):
            path = "lib/kaskad/panel/static/%s%s.js " % (prefix, lang)
            if all(path + key in new.get("web keys", set()) for key in replacements):
                replaced.add(("web keys", path + retired))
    for k, ids in old.items():
        lost = sorted(x for x in ids - new.get(k, set()) if (k, x) not in GONE_OK and (k, x) not in replaced)
        if lost:
            bad[k] = lost
    return bad


def old_tree(dst):
    """lib/ and install.sh of 3.3.7.25 into ``dst``; False without git or the commit (a copy of the code without .git)."""
    import io
    import subprocess
    import tarfile
    try:
        p = subprocess.run(["git", "-C", REPO, "archive", REV25, "lib", "install.sh"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    if p.returncode != 0 or not p.stdout:
        return False
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tf:
        tf.extractall(dst, filter="data")
    return True


class Name(unittest.TestCase):
    def test_replaced_web_labels(self):
        for prefix, script, retired, replacements in REPLACED_WEB:
            caller = read("lib/kaskad/panel/static/" + script)
            self.assertNotIn('t("%s"' % retired, caller)
            for key in replacements:
                self.assertIn('t("%s"' % key, caller)
            for lang in ("ru", "en"):
                path = "lib/kaskad/panel/static/%s%s.js " % (prefix, lang)
                old = {"web keys": {path + retired}}
                current = {path + key for key in replacements}
                self.assertEqual(gone(old, {"web keys": current}), {})
                for key in current:
                    self.assertEqual(gone(old, {"web keys": current - {key}}), {"web keys": [path + retired]})

    def test_no_old_names_in_texts(self):
        self.assertEqual(problems(REPO), [])

    def test_texts_are_read(self):
        # the scan sees every source: a broken pattern must not pass by reading nothing
        places = {p.split("/")[3] if p.startswith("lib/kaskad/i18n/") else p for p, _, _ in texts(REPO)}
        self.assertIn("catalog", places)
        self.assertIn("sh", places)
        keys = {(p, k): v for p, k, v in texts(REPO)}
        self.assertEqual(keys[("lib/kaskad/panel/static/i18n-ru.js", "app.name")], NAME)
        self.assertEqual(keys[("lib/kaskad/panel/static/i18n-en.js", "sh.product")], NAME)
        self.assertEqual(keys[("lib/kaskad/panel/static/user-i18n-en.js", "brand")], NAME)
        self.assertEqual(keys[("lib/kaskad/panel/static/setup/setup-i18n-ru.js", "c.docTitle")], "Быстрый старт · " + NAME)
        self.assertEqual(keys[("lib/kaskad/panel/static/index.html", "<title>")], NAME)
        self.assertIn("M_ru_MM_I15", {k for _, k, _ in texts(REPO)})

    def test_the_old_tree_is_caught(self):
        # the same scan over the lines of 3.3.7.25 finds each of the three old names; the allowed ones pass
        old = {
            "lib/kaskad/panel/static/i18n-ru.js": '  "app.name": "Kaskad",\n  "sh.product": "Kaskad",\n'
                                                  '  "lk.pKaskad": "Kaskad",\n  "lk.accKaskad": "Синий «Каскад»",\n',
            "lib/kaskad/panel/static/index.html": "<head>\n  <title>Kaskad</title>\n</head>\n",
            "lib/kaskad/panel/static/user-i18n-ru.js": "  brand: 'goKaskad PRO',\n",
            "lib/kaskad/panel/static/setup/setup-i18n-ru.js": '  "c.docTitle": "Быстрый старт · Kaskad PRO",\n',
            "lib/kaskad/i18n/sh/menu.ru.sh": "M_ru_MM_I15='Удалить Kaskad PRO'\n"
                                             "M_ru_MIG_RET_OK='[OK] Команда gokaskad — Kaskad PRO %s.'\n"
                                             "M_ru_MIG_RET_TITLE_FREE='Поставить Kaskad PRO 2.13'\n",
            "lib/kaskad/i18n/catalog/ru/bot.json": json.dumps({"bot.menu.main": "<b>Kaskad PRO v{version}</b>",
                                                               "migrate.edition.pro": "Kaskad PRO",
                                                               "dg.sh.fTitle": "Мой сервер · Kaskad Pro",
                                                               "header": "X-Kaskad-Admin: 1"}),
        }
        with tempfile.TemporaryDirectory() as root:
            for rel, body in old.items():
                os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
                with open(os.path.join(root, rel), "w", encoding="utf-8") as f:
                    f.write(body)
            found = {(os.path.basename(p), k) for p, k, _ in problems(root)}
        self.assertEqual(found, {("i18n-ru.js", "app.name"), ("i18n-ru.js", "sh.product"), ("index.html", "<title>"),
                                 ("user-i18n-ru.js", "brand"), ("setup-i18n-ru.js", "c.docTitle"),
                                 ("menu.ru.sh", "M_ru_MM_I15"), ("bot.json", "bot.menu.main"),
                                 ("bot.json", "dg.sh.fTitle")})

    def test_brand_of_issued_keys(self):
        # the name of a key inside the app (AmneziaVPN, Happ, v2rayN …) and the subscription title: one name
        from kaskad.gw import issue_os
        from kaskad.setup import product
        self.assertEqual(issue_os.BRAND, NAME)
        self.assertEqual(issue_os.app_label("VLESS", "iPhone"), NAME + " · VLESS · iPhone")
        self.assertEqual(product.NAME, NAME)
        self.assertIn("var BRAND = '%s';" % NAME, read("lib/kaskad/panel/static/give.js"))
        for lang in ("ru", "en"):
            self.assertIn('"fmt.srDefTitle": "%s · {name}"' % NAME,
                          read("lib/kaskad/panel/static/pages/sub-recipe-i18n-%s.js" % lang))
        self.assertIn('p.name || "%s"' % NAME, read("lib/kaskad/panel/static/setup/setup.js"))

    def test_brand_of_the_ios_profile(self):
        # iOS shows the organization and the description of a .mobileconfig in Settings; the identifier stays, so
        # the new profile replaces the old one instead of standing next to it
        import plistlib
        from kaskad.gw.inbounds import native
        pem = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"
        doc = plistlib.loads(native.mobileconfig_ikev2("Kaskad IKEv2", "203.0.113.5", "u", "p", pem, "CA", "d-1")
                             .encode("utf-8"))
        self.assertEqual(doc["PayloadOrganization"], NAME)
        self.assertEqual(doc["PayloadDescription"], "IKEv2 VPN of the %s gateway 203.0.113.5" % NAME)
        self.assertEqual(doc["PayloadIdentifier"], "net.kaskad.vpn.d-1")

    def test_the_page_of_a_one_time_link(self):
        # the page with «Войти» of a sign-in or quick-setup link (fix-26-sec, made after the rename started) names the
        # product in its <title> and heading; the scan above takes no sentence with «Kaskad» inside — so the whole
        # catalog of the panel's own pages is checked for the bare old word here
        bare = re.compile(r"(?<![A-Za-z/_.-])Kaskad(?![A-Za-z_-])")
        for lang in ("ru", "en"):
            cat = json.loads(read("lib/kaskad/i18n/catalog/%s/panel.json" % lang))
            for k in ("panel.linkpage.title", "panel.linkpage.setupTitle"):
                self.assertIn(NAME, cat[k], (lang, k))
            self.assertEqual([k for k, v in cat.items() if isinstance(v, str) and bare.search(v)], [], lang)

    def test_the_banners_of_the_ssh_menu(self):
        # the headers install.sh prints itself (outside the generated blocks): the loading line, the menu, the guide
        body, skip = [], False
        for ln in read("install.sh").split("\n"):
            if ln.startswith(("# >>> K3_I18N", "# >>> K3_PAYLOAD")):
                skip = True
            elif ln.startswith(("# <<< K3_I18N", "# <<< K3_PAYLOAD")):
                skip = False
            elif not skip and not ln.lstrip().startswith("#"):
                body.append(ln)
        body = "\n".join(body)
        self.assertEqual(re.findall(r"(?i)kaskad pro v\$\{KASKAD_VERSION\}", body), [])
        self.assertEqual(len(re.findall(r"goKaskad K-3 v\$\{KASKAD_VERSION\}", body)), 5)

    def test_the_cascade_is_a_concept_not_the_product(self):
        # REV-26-release 1: RU «классический Каскад» names the mode (port forwards), so EN says «cascade» — the rename
        # took the old EN word «Kaskad» of the concept for the product
        keys = {(p, k): v for p, k, v in texts(REPO)}
        self.assertEqual(keys[("lib/kaskad/panel/static/setup/setup-i18n-en.js", "mode.classic")], "Classic cascade")
        self.assertEqual(keys[("lib/kaskad/i18n/catalog/en/setup.json", "setup.steps.modeClassic")],
                         "Mode: classic cascade.")
        mock = read("lib/kaskad/panel/static/dev-mock-en.js")
        bad = [(p, k, v) for p, k, v in texts(REPO) if re.search(r"(?i)classic " + NAME, v)]
        self.assertEqual(bad + re.findall(r"(?i)classic " + NAME + r".{0,20}", mock), [])

    def test_the_bootstrap_of_install_sh(self):
        # REV-26-release 2: the lines before the payload print in RU and EN under one name, each line within 80
        # columns (the command to copy is the only longer one)
        head = read("install.sh").split("\nset -o pipefail\n", 1)[0]
        msgs = [m for m in re.findall(r'"([^"]*)"', head) if "$" not in m and not m.startswith("# ")
                and (re.search(r"[^\x00-\x7f]", m) or m.endswith((".", ",", ":")))]
        self.assertEqual(len(msgs), 9, msgs)                                  # 3 messages RU + EN, a hint of 1 line
        self.assertEqual([m for m in msgs if re.match(r"Kaskad:", m)], [])
        self.assertEqual(len([m for m in msgs if m.startswith(NAME + ": ")]), 6, msgs)
        self.assertEqual([m for m in msgs if len(m) > 80], [])

    def test_old_products_keep_their_names(self):
        # the way back to 2.13 and the editions found by the migration name the old products as they were called
        keys = {(p, k): v for p, k, v in texts(REPO)}
        sh, cat = "lib/kaskad/i18n/sh/", "lib/kaskad/i18n/catalog/en/migrate.json"
        self.assertIn("Kaskad PRO 2.13", keys[(sh + "migrate.ru.sh", "M_ru_MIG_RET_TITLE_FREE")])
        self.assertIn("Kaskad 2.13", keys[(sh + "migrate.en.sh", "M_en_MIG_RET_TITLE")])
        self.assertEqual(keys[(cat, "migrate.edition.free")], "Kaskad free")
        self.assertEqual(keys[(cat, "migrate.edition.pro")], "Kaskad PRO")
        self.assertEqual(keys[(cat, "migrate.edition.k3")], NAME)


    # ── the rename touched texts only: identifiers of 3.3.7.25 kept, no version glued to the name ──────────────────
    def test_identifiers_are_those_of_3_3_7_25(self):
        """Owner 15.11 (via the coordinator): the i18n keys of every catalog, web dictionary and SSH text, the systemd
        units, the paths of the server, the API routes, the storage keys of the panel, the MCP actions and what an OS
        or an app knows a profile by (PayloadIdentifier, PayloadUUID seeds, VPN connection names, .conf base, the
        headers of the subscription), the names of the environment, the X-Kaskad-* headers, the cookies, the nft tables,
        chains and sets, the iptables comments and other «kaskad…» labels — all of 3.3.7.25 are still here, each in the
        file it was in; new ones may come."""
        with tempfile.TemporaryDirectory() as old:
            if not old_tree(old):
                why = "no git or no commit %s: the tree of 3.3.7.25 is not at hand, the identifiers are NOT checked" % REV25
                sys.stderr.write("\nSKIP %s: %s\n" % (self.id(), why))       # seen in the output of a quiet run too
                self.skipTest(why)
            was, now = identifiers(old), identifiers(REPO)
        for kind, n in (("catalog keys", 15000), ("web keys", 12000), ("sh names", 4000), ("units", 140), ("paths", 380),
                        ("routes", 150), ("storage", 35), ("mcp", 150), ("profile", 8), ("env", 360), ("headers", 25),
                        ("cookies", 3), ("nft", 55), ("labels", 250)):
            self.assertGreaterEqual(len(now[kind]), n, kind)                  # a broken pattern must not pass empty
            self.assertGreaterEqual(len(was[kind]), n, kind)
        self.assertEqual(gone(was, now), {})

    def _gone(self, files):
        """gone() between two trees: side 0 and side 1 of {relpath: (body 0, body 1)}; a tree loses nothing to itself."""
        with tempfile.TemporaryDirectory() as root:
            got = {}
            for side in (0, 1):
                for rel, pair in files.items():
                    path = os.path.join(root, str(side), rel)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(pair[side])
                got[side] = identifiers(os.path.join(root, str(side)))
        self.assertEqual(gone(got[0], got[0]), {})
        return gone(got[0], got[1])

    def test_a_renamed_identifier_is_caught(self):
        # each guard above, on a tree where one identifier of its kind got the new name
        files = {
            "lib/kaskad/i18n/catalog/ru/bot.json": ('{"bot.menu.main": "x"}', '{"bot.menu.goKaskadK3": "x"}'),
            "lib/kaskad/panel/static/i18n-ru.js": ('  "app.name": "Kaskad",\n', '  "app.goKaskadK3": "goKaskad K-3",\n'),
            "lib/kaskad/i18n/sh/menu.ru.sh": ("M_ru_MM_I15='x'\n", "M_ru_MM_I15_K3='x'\n"),
            "install.sh": ("systemctl restart kaskad-panel.service; cat /etc/kaskad/gw.json\nexport KASKAD_LANG=ru\n"
                           "iptables -t nat -A POSTROUTING -m comment --comment kaskad:masq -j MASQUERADE\n"
                           "nft delete table ip kaskad\n",
                           "systemctl restart gokaskad-k3-panel.service; cat /etc/gokaskad-k3/gw.json\n"
                           "export GOKASKAD_K3_LANG=ru\n"
                           "iptables -t nat -A POSTROUTING -m comment --comment gokaskad-k3:masq -j MASQUERADE\n"
                           "nft delete table ip gokaskad_k3\n"),
            "lib/kaskad/panel/api.py": ('@route("GET", r"/api/session", auth="public")\n',
                                        '@route("GET", r"/api/k3/session", auth="public")\n'),
            "lib/kaskad/panel/auth.py": ('COOKIE = "kaskad_session"\nADMIN = "X-Kaskad-Admin"\n',
                                         'COOKIE = "gokaskad_k3_session"\nADMIN = "X-goKaskad-K3-Admin"\n'),
            "lib/kaskad/gw/net.py": ('CHAIN6 = "gw_fwd6"\n', 'CHAIN6 = "gokaskad_k3_fwd6"\n'),
            "lib/kaskad/panel/static/app.js": ('const KEY = "kaskad-tab3";\n', 'const KEY = "gokaskad-k3-tab3";\n'),
            "lib/kaskad/mcp/actions.json": ('{"actions": {"version": {"cmd": ["version"]}}}',
                                            '{"actions": {"k3_version": {"cmd": ["version"]}}}'),
            "lib/kaskad/gw/inbounds/native.py": ('"PayloadIdentifier": "net.kaskad.vpn.%s" % ident,\n',
                                                 '"PayloadIdentifier": "net.gokaskad-k3.vpn.%s" % ident,\n'),
        }
        self.assertEqual(self._gone(files), {
            "catalog keys": ["lib/kaskad/i18n/catalog/ru/bot.json bot.menu.main"],
            "web keys": ["lib/kaskad/panel/static/i18n-ru.js app.name"], "sh names": ["M_ru_MM_I15"],
            "units": ["install.sh kaskad-panel.service"], "paths": ["install.sh /etc/kaskad/gw.json"],
            "routes": ["GET /api/session"], "storage": ["lib/kaskad/panel/static/app.js kaskad-tab3"],
            "mcp": ["version = version"],
            "profile": ['lib/kaskad/gw/inbounds/native.py PayloadIdentifier "net.kaskad.vpn.%s" % ident'],
            "env": ["install.sh KASKAD_LANG"], "headers": ["lib/kaskad/panel/auth.py X-Kaskad-Admin"],
            "cookies": ["lib/kaskad/panel/auth.py kaskad_session"],
            "nft": ["install.sh kaskad", "lib/kaskad/gw/net.py gw_fwd6"],
            "labels": ["install.sh kaskad:masq", "lib/kaskad/panel/auth.py kaskad_session",
                       "lib/kaskad/panel/static/app.js kaskad-tab3"]})

    def test_a_name_renamed_in_one_file_only_is_caught(self):
        # REV-26-last A2: renamed in one file, kept in another — the code reads the new path, the installer writes the
        # old one. A pool of names per kind saw the old name still «somewhere» and passed; per file it is lost
        keep = ("systemctl restart kaskad-panel.service; cat /etc/kaskad/gw.json\nexport KASKAD_LANG=ru\n"
                "curl -H 'X-Kaskad-Admin: 1' -b kaskad_session=x\n"
                "iptables -A INPUT -m comment --comment kaskad:compat -j ACCEPT; nft list table ip kaskad\n")
        files = {
            "install.sh": (keep, keep),
            "lib/kaskad/paths.py": ('UNIT = "kaskad-panel.service"\nGW = "/etc/kaskad/gw.json"\n'
                                    'LANG = os.environ.get("KASKAD_LANG")\nADMIN = "X-Kaskad-Admin"\n'
                                    'COOKIE = "kaskad_session"\nCOMPAT_LABEL = "kaskad:compat"\nTABLE_NAME = "kaskad"\n',
                                    'UNIT = "gokaskad-k3-panel.service"\nGW = "/etc/gokaskad-k3/gw.json"\n'
                                    'LANG = os.environ.get("GOKASKAD_K3_LANG")\nADMIN = "X-goKaskad-K3-Admin"\n'
                                    'COOKIE = "gokaskad_k3_session"\nCOMPAT_LABEL = "gokaskad-k3:compat"\n'
                                    'TABLE_NAME = "gokaskad_k3"\n'),
            "lib/kaskad/panel/static/app.js": ('const KEY = "kaskad-tab3";\n', 'const KEY = "kaskad-tab3";\n'),
            "lib/kaskad/panel/static/pages/users.js": ('const KEY = "kaskad-tab3";\n', 'const KEY = "gokaskad-k3-tab3";\n'),
        }
        rel, js = "lib/kaskad/paths.py ", "lib/kaskad/panel/static/pages/users.js "
        self.assertEqual(self._gone(files), {
            "units": [rel + "kaskad-panel.service"], "paths": [rel + "/etc/kaskad/gw.json"], "storage": [js + "kaskad-tab3"],
            "env": [rel + "KASKAD_LANG"], "headers": [rel + "X-Kaskad-Admin"], "cookies": [rel + "kaskad_session"],
            "nft": [rel + "kaskad"],
            "labels": [js + "kaskad-tab3", rel + "kaskad-panel.service", rel + "kaskad:compat", rel + "kaskad_session"]})

    def test_no_version_glued_to_the_name(self):
        # «goKaskad K-3 3.2.13», «Ядро goKaskad K-3 3...», «goKaskad K-3 v3…» written out: the rename put the new name
        # before an old number (an old version keeps the old name, «Kaskad 3.1.0»). Templates with the running
        # version (v${KASKAD_VERSION}, {version}) are not text and pass
        glued = re.compile(r"K-3 v?\d")
        bad = [(p, k, v) for p, k, v in texts(REPO) if glued.search(v)]
        for p in [os.path.join(REPO, "install.sh")] + glob.glob(os.path.join(REPO, "lib/**/*"), recursive=True):
            if p.endswith((".py", ".sh", ".json", ".js", ".html")):
                t = _rd(p)
                if p.endswith("install.sh"):
                    t = re.sub(r"(?s)\n# >>> K3_PAYLOAD.*?\n# <<< K3_PAYLOAD", "", t)
                bad += [(os.path.relpath(p, REPO), m.group(0)) for m in re.finditer(r".{0,30}K-3 v?\d.{0,10}", t)]
        self.assertEqual(bad, [])

    def test_the_version_of_a_backup_in_the_wizard(self):
        # REV-26-last A1: the wizard's import of a backup read «… · goKaskad K-3 3.3.7.20» — the new name before the
        # version of a backup that may be old. The page names it as the panel does for the same backup: «версия {v}»
        # (bk.version); no page script glues the name to a value («goKaskad K-3 " + x», `goKaskad K-3 ${x}`)
        glue = re.compile(r"""K-3 (?:["'`]\s*\+|\$\{)""")
        static = os.path.join(REPO, "lib/kaskad/panel/static")
        bad = [os.path.relpath(p, REPO) for p in glob.glob(os.path.join(static, "**/*.js"), recursive=True)
               if glue.search(_rd(p))]
        self.assertEqual(bad, [])
        keys = {(p, k): v for p, k, v in texts(REPO)}
        for lang in ("ru", "en"):
            self.assertEqual(keys[("lib/kaskad/panel/static/setup/setup-i18n-%s.js" % lang, "imp.bakVersion")],
                             keys[("lib/kaskad/panel/static/i18n-%s.js" % lang, "bk.version")], lang)
        self.assertEqual(keys[("lib/kaskad/panel/static/setup/setup-i18n-ru.js", "imp.bakVersion")], "версия {v}")
        self.assertIn('b.version ? t("imp.bakVersion", { v: String(b.version) }) : ""',
                      read("lib/kaskad/panel/static/setup/setup.js"))

if __name__ == "__main__":
    unittest.main()
