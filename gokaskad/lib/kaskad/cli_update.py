"""``kaskadctl update ...`` — a new version of Kaskad, the way menu 11 does it (for the MCP server and the like).

    update check [--json]    is there a newer version: ``gokaskad --update-check`` (branch KASKAD_BRANCH, else main; on
                             main older than 3.x — test, on test older too — dev; the GitHub key of the settings). The
                             program does not change; a chain that came to dev writes KASKAD_BRANCH="dev" (``auto``,
                             ``remembered`` in the answer); a written k3 (frozen at 3.3.3) moves to dev once.
    update units [--quiet] [--json]
                             after an update: the units already on disk get this version's text (kaskad.unit_refresh;
                             a new caption — daemon-reload, no restart); --k3-post-update calls it
    update files [--quiet] [--json]
                             after an update: the files of 2.x a copy (.kbk) may have brought before 3.3.7.2 — the
                             monitors (bash of 2.x read them with ``source``) rewritten checked, bad ones removed; the
                             names of servers cleaned (REV-3371-2 Б-1/Б-2); --k3-post-update calls it
    update notes [--quiet] [--json]
                             after an update: what the node keeps as it is and the person should change (now: a
                             cover of the VK group under VLESS Reality) — a line in the journal each, nothing changed;
                             --k3-post-update calls it (hidden from MCP)
    update run [--json]      update now: ``gokaskad --self-update`` — menu 11 without questions (no GitHub key is asked
                             for; a bot that does not come up on the new version — the old one comes back)

Only install.sh downloads and replaces the program (its checks: syntax, «esac» at the end, no downgrade, the backup
gokaskad.bak, --k3-post-update of the new file, the restart of the bot and the monitor with a rollback). This module
runs it and tells the result: the version before and after, the script's own words. Exit codes — kaskad.errors
(4: the new version was rolled back).
"""

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

from . import errors, i18n, paths, sysrun, util
from .cli import add_json_flag, emit
from .errors import KaskadError
from .i18n import tr

CHECK_TIMEOUT = 5 * 60
RUN_TIMEOUT = 20 * 60
WHATS_NEW_TIMEOUT = 5.0
WHATS_NEW_MAX_BYTES = 262144        # 256 KiB: easily covers the top releases in README.md
WHATS_NEW_REPO = "potap1978/go-all/gokaskad"
WHATS_NEW_HOSTS = ("raw.githubusercontent.com", "objects.githubusercontent.com", "github.com")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}$")
_EXPECT_VER_RE = re.compile(r"^[0-9]+\.[0-9A-Za-z.-]{0,31}$")
_WHATS_NEW_HDR = re.compile(r"^#{2,3}\s+(?:Что нового|What['’]s new)\s*$", re.I)  # i18n: skip — README heading
_REL_EN_RE = re.compile(r"^\*In English\.\*\s+\*\*([0-9][0-9A-Za-z._-]*)(?:\s*[—-]\s*(.+?))?\*\*\s*$")
_REL_RU_RE = re.compile(r"^\*\*([0-9][0-9A-Za-z._-]*)(?:\s*[—-]\s*(.+?))?\*\*\s*$")
_BRANCH_KEY_RE = re.compile(r'^\s*(?:export\s+)?KASKAD_BRANCH\s*=\s*(.+?)\s*$')
_VERSION = re.compile(r'^KASKAD_VERSION="([^"]*)"')
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_ROLLED = "откат"                                                    # i18n: skip — разбор вывода install.sh
_NOTHING = ("Обновлять нечего", "уже последняя версия")              # i18n: skip — разбор вывода install.sh
# the line of install.sh 3.3.4+ (dev) and of the older ones (k3) — str.startswith takes both
_BRANCH_NOTE = ("Ветка обновлений: dev (тестовые сборки) — записана автоматически",  # i18n: skip — разбор вывода install.sh
                "Ветка обновлений: k3 (тестовые сборки) — записана автоматически")   # i18n: skip — разбор вывода install.sh


def _r():
    return sysrun.default_runner()


def _is_k3(path):
    v = file_version(path)
    return bool(re.match(r"^([3-9]|[1-9][0-9]+)\.", v))


def script():
    """A program of 3.x that knows --update-check/--self-update: the user's command (menu 11 replaces it), else the copy
    the services run. If the user's command exists and is not 3.x (e.g. rolled back to 2.x or free Kaskad), refuse
    instead of falling back to a leftover /opt/kaskad/bin/gokaskad copy."""
    cmd = paths.command()
    if os.path.isfile(cmd):
        if _is_k3(cmd):
            return cmd
        ver = file_version(cmd)
        raise KaskadError(
            tr("cli.update.old", version=ver or tr("cli.update.no_version")),
            code=errors.UNSUPPORTED,
            data={"reason": "requires_tty", "version": ver},
        )
    copy = paths.script_copy()
    if os.path.isfile(copy):
        if _is_k3(copy):
            return copy
        ver = file_version(copy)
        raise KaskadError(
            tr("cli.update.old", version=ver or tr("cli.update.no_version")),
            code=errors.UNSUPPORTED,
            data={"reason": "requires_tty", "version": ver},
        )
    raise KaskadError(tr("cli.update.not_found", command=cmd, copy=copy))


def _run(runner, argv, timeout, env=None):
    """The script in a process group of its own: a timeout stops it with curl and systemctl under it (sysrun's timeout
    stops bash alone). A fake runner of the tests — as it is. ``env`` — extra environment (K3_MARKS=1)."""
    import os
    import signal
    import subprocess
    if not isinstance(runner, sysrun.SystemRunner):
        return runner.run(argv, timeout=timeout, env=env)
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         universal_newlines=True, env=dict(runner.env, **(env or {})), start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
        return sysrun.Result(argv, p.returncode, out, err)
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
                p.wait(timeout=5)
                break
            except (OSError, subprocess.TimeoutExpired):
                continue
        return sysrun.Result(argv, 124, "", "timeout after %ss" % timeout)


def file_version(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for _ in range(40):
                line = f.readline()
                if not line:
                    break
                m = _VERSION.match(line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return ""


def _lines(res):
    text = _ANSI.sub("", "%s\n%s" % (res.out or "", res.err or ""))
    return [" ".join(ln.split()) for ln in text.replace("\r", "\n").splitlines() if ln.strip()]


def check(runner):
    # the refusal text (a network error, no key talk on update) comes from the script — in the language of the request (stand T-334)
    res = _run(runner, [script(), "--update-check"], CHECK_TIMEOUT, env={"KASKAD_LANG": i18n.get_lang()})
    doc = None
    for line in reversed((res.out or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                doc = json.loads(line)
            except ValueError:
                doc = None
            break
    if not isinstance(doc, dict):
        raise KaskadError(tr("cli.update.check_no_answer", rc=res.rc))
    if not doc.get("ok"):
        raise KaskadError(doc.get("text") or tr("cli.update.check_failed"), data={"reason": doc.get("reason")})
    return doc


MARK = "@K3:"
MARKS_ENV = {"K3_MARKS": "1"}                 # install.sh prints its machine lines «@K3:<code>[:param…]» (3.3.2, D)


def marks(lines):
    """[(code, [params])] of the lines «@K3:code:p1:p2» of install.sh (K3_MARKS=1), in order."""
    out = []
    for ln in lines:
        if ln.startswith(MARK):
            parts = ln[len(MARK):].strip().split(":")
            out.append((parts[0], parts[1:]))
    return out


def _human(lines):
    """The script's lines for a person (the language of the server): no machine lines, no progress «[*] …», no prompt
    of read -p (stdin is /dev/null: it returns at once, its prompt stays on the last line of stderr)."""
    return [util.redact(ln) for ln in lines if not ln.startswith((MARK, "[*]"))]


def _by_marks(mk, lines, before, after):
    """The result of --self-update by the machine lines of install.sh — never by its words."""
    codes = dict((c, p) for c, p in mk)                    # the last of a code wins
    said = _human(lines)
    errs = [ln[len("[ERROR]"):].strip() for ln in said if ln.startswith("[ERROR]")]
    notes = []
    if "update_branch_learned" in codes:
        notes.append(tr("cli.update.branch_note"))
    if "update_awg_restarted" in codes:
        notes.append(tr("cli.update.mark.awg_restarted"))
    if "update_rolled_back" in codes:
        raise KaskadError(tr("cli.update.rolled_back"), code=errors.ROLLED_BACK, data={"from": before, "to": after})
    if "update_done" in codes:
        p = codes["update_done"] + ["", ""]
        ver = p[0] if p[0] and p[0] != "?" else after
        warnings = [tr("cli.update.mark.warn." + w) if i18n.has("cli.update.mark.warn." + w) else w
                    for c, ps in mk if c == "update_warn" for w in ps[:1]]
        text = tr("cli.update.mark.done", version=ver, branch=p[1] or "?")
        if "update_restarted" in codes:
            text += " " + tr("cli.update.mark.restarted", services=", ".join(codes["update_restarted"]))
        out = {"ok": True, "updated": True, "from": before, "to": after or ver, "text": text, "notes": notes,
               "warnings": warnings, "partial": bool(warnings)}
        if warnings:
            out["text"] += " " + tr("cli.update.partial", warnings=" ".join(warnings))
        return out
    for code in ("update_latest", "update_nothing"):
        if code in codes:
            p = codes[code] + ["", ""]
            text = tr("cli.update.mark." + code[len("update_"):], version=p[0] or before, branch=p[1] or "?",
                      current=before or "?")
            if notes:
                text += " " + " ".join(notes)
            return {"ok": True, "updated": False, "from": before, "to": after or before, "text": text}
    if "update_version_mismatch" in codes:
        p = codes["update_version_mismatch"] + ["", "", ""]
        exp_v, act_v, br_s = p[0], p[1], p[2] or "main"
        raise KaskadError(
            tr("cli.update.version_mismatch", branch=br_s, actual=act_v or "?", expected=exp_v or "?"),
            data={
                "from": before,
                "reason": "version_mismatch",
                "code": "version_mismatch",
                "expected_version": exp_v,
                "actual_version": act_v,
                "branch": br_s,
            },
        )
    if "update_error" in codes or "update_fetch_failed" in codes:
        p = codes.get("update_error") or ["fetch"]
        kind = p[0] or "install"
        branch = (p[1] if len(p) > 1 else "") or (codes.get("update_fetch_failed") or [""])[0] or "main"
        if kind == "version_mismatch":
            exp_v = p[2] if len(p) > 2 else ""
            act_v = p[3] if len(p) > 3 else ""
            raise KaskadError(
                tr("cli.update.version_mismatch", branch=branch, actual=act_v or "?", expected=exp_v or "?"),
                data={
                    "from": before,
                    "reason": "version_mismatch",
                    "code": "version_mismatch",
                    "expected_version": exp_v,
                    "actual_version": act_v,
                    "branch": branch,
                },
            )
        if kind == "bad_branch":
            raise KaskadError(tr("cli.update.bad_branch", branch=branch), code=errors.USAGE,
                              data={"from": before, "reason": "bad_branch", "branch": branch})
        if kind == "bad_expect_version":
            raise KaskadError(tr("cli.update.bad_expect_version", version=branch), code=errors.USAGE,
                              data={"from": before, "reason": "bad_expect_version"})
        if kind == "network":
            raise KaskadError(tr("cli.update.network"), data={"from": before, "reason": "network"})
        if kind == "fetch" or ("update_fetch_failed" in codes and "update_error" not in codes):
            raise KaskadError(tr("cli.update.fetch", branch=branch), data={"from": before, "reason": "fetch"})
        text = errs[-1] if errs else tr("cli.update.failed", rc="?")
        raise KaskadError(text, data={"from": before, "reason": kind})
    return None


def _validate_run_opts(expect_version="", branch=""):
    ev = ""
    if expect_version is not None and str(expect_version).strip() != "":
        ev = str(expect_version).strip()
        if not _EXPECT_VER_RE.match(ev):
            raise KaskadError(tr("cli.update.bad_expect_version", version=ev), code=errors.USAGE,
                              data={"reason": "bad_expect_version", "expected_version": ev})
    br = ""
    if branch is not None and str(branch).strip() != "":
        raw_br = str(branch).strip()
        valid_br = _valid_branch(raw_br)
        if not valid_br:
            raise KaskadError(tr("cli.update.bad_branch", branch=raw_br), code=errors.USAGE,
                              data={"reason": "bad_branch", "branch": raw_br})
        br = valid_br
    return ev, br


def run(runner, expect_version="", branch=""):
    ev, br = _validate_run_opts(expect_version=expect_version, branch=branch)
    path = paths.command()
    before = file_version(path) or file_version(paths.script_copy())
    argv = [script(), "--self-update"]
    if ev:
        argv.extend(["--expect-version", ev])
    if br:
        argv.extend(["--branch", br])
    res = _run(runner, argv, RUN_TIMEOUT, env=MARKS_ENV)
    after = file_version(path) or file_version(paths.script_copy())
    lines = _lines(res)
    if res.rc == 124:
        raise KaskadError(tr("cli.update.timeout", minutes=RUN_TIMEOUT // 60))
    mk = marks(lines)
    if mk:
        out = _by_marks(mk, lines, before, after)
        if out is not None:
            return out
        said = _human(lines)
        raise KaskadError(said[-1] if said else tr("cli.update.failed", rc=res.rc), data={"from": before})
    return _legacy(res, lines, before, after)


def _legacy(res, lines, before, after):
    """gokaskad before 3.3.2 prints no machine lines: its Russian words, as before (it speaks only Russian)."""
    from .gw import ops as gwops
    said = [ln for ln in lines if re.search("[А-Яа-яЁё]", ln)  # i18n: skip — слова install.sh (русские строки вывода)
            and not ln.startswith(("[*]", "Нажмите", "Enter"))]  # i18n: skip — подсказка install.sh «Нажмите Enter»
    text = gwops._script_error(said, "")
    if any(_ROLLED in ln and "не поднялся" in ln for ln in lines):  # i18n: skip — разбор вывода install.sh
        raise KaskadError(text or tr("cli.update.rolled_back"), code=errors.ROLLED_BACK,
                          data={"from": before, "to": after})
    done = [ln for ln in lines if ln.startswith(("[OK] Обновлено", "Перезапущено:"))]  # i18n: skip — вывод install.sh
    if (after and before and after != before) or done:             # the same version, another file: a fix of a fix
        # «[!] Ядро Kaskad 3 новой версии не подготовилось — службы остаются на прежней копии» and the like: the file is
        # new, but not everything followed it — said, not lost (critic 3.2.22-mcp №3)
        warnings = [ln[3:].strip() for ln in lines if ln.startswith("[!]")]
        out = {"ok": True, "updated": True, "from": before, "to": after,
               "text": " ".join(ln.replace("[OK] ", "") for ln in done) or tr("cli.update.updated", version=after),
               "notes": [ln for ln in lines if "AmneziaWG" in ln or ln.startswith(_BRANCH_NOTE)], "warnings": warnings,
               "partial": bool(warnings)}
        if warnings:
            out["text"] += " " + tr("cli.update.partial", warnings=" ".join(warnings))
        return out
    nothing = [ln for ln in lines if any(n in ln for n in _NOTHING)]
    if nothing:
        text = nothing[-1]
        if any(ln.startswith(_BRANCH_NOTE) for ln in lines):
            text += " " + tr("cli.update.branch_note")
        return {"ok": True, "updated": False, "from": before, "to": after or before, "text": text}
    if any(ln.startswith("Не удалось скачать") or "Токен не подошёл" in ln for ln in lines):  # i18n: skip — install.sh
        # последние строки сценария — описание отказа загрузки; причина и ветка берутся из маркера ниже
        m = [re.search(r"\(ветка ([^)]+)\)", ln) for ln in lines]  # i18n: skip — разбор вывода install.sh
        branch = next((x.group(1) for x in m if x), "main")
        raise KaskadError(tr("cli.update.fetch", branch=branch), data={"from": before, "reason": "fetch"})
    raise KaskadError(text or tr("cli.update.failed", rc=res.rc), data={"from": before})


def branch_label(doc):
    """«dev» / «dev, выбрана сама» — the branch of an answer of --update-check (auto: not written in the settings)."""
    return tr("cli.update.branch_auto", branch=doc.get("branch")) if doc.get("auto") else "%s" % doc.get("branch")


def _valid_branch(branch):
    if not isinstance(branch, str):
        return None
    b = branch.strip()
    if not b or not _BRANCH_RE.match(b):
        return None
    if (".." in b or "//" in b or b.startswith(("/", "-")) or b.endswith(("/", "."))
            or b.endswith(".lock") or "/." in b or "/-" in b):
        return None
    return b


def _clean_token(raw):
    if not isinstance(raw, str):
        return ""
    s = raw.strip()
    m = re.match(r'^"([^"]*)"(?:\s*#.*)?$|^\'([^\']*)\'(?:\s*#.*)?$', s)
    if m:
        s = (m.group(1) if m.group(1) is not None else m.group(2)).strip()
    else:
        s = s.split("#", 1)[0].strip()
    if not s or any(ord(c) < 32 or ord(c) == 127 or c.isspace() for c in s):
        return ""
    return s


def _configured_branch():
    """Configured update branch (env KASKAD_BRANCH -> /etc/kaskad/config KASKAD_BRANCH -> 'main')."""
    env_b = _valid_branch(os.environ.get("KASKAD_BRANCH", ""))
    if env_b:
        return env_b
    try:
        with open(paths.P("/etc/kaskad/config"), encoding="utf-8", errors="replace") as f:
            for _ in range(256):
                ln = f.readline()
                if not ln:
                    break
                m = _BRANCH_KEY_RE.match(ln)
                if m:
                    b = _valid_branch(_clean_token(m.group(1)))
                    if b:
                        return b
    except OSError:
        pass
    return "main"


def _origin(parsed):
    """Return (scheme, hostname, port) for an HTTPS URL without userinfo, or None."""
    if parsed.scheme != "https":
        return None
    if "@" in (parsed.netloc or "") or parsed.username is not None or parsed.password is not None:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    try:
        port = parsed.port or 443
    except ValueError:
        return None
    return (parsed.scheme, host, port)


class _SafeHttpsRedirect(urllib.request.HTTPRedirectHandler):
    """Allow only HTTPS:443 redirects to WHATS_NEW_HOSTS (no userinfo); strip Authorization on origin change."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlparse(newurl)
        orig = _origin(parsed)
        if orig is None or orig[1] not in WHATS_NEW_HOSTS or orig[2] != 443:
            raise urllib.error.URLError("disallowed redirect")
        out = super(_SafeHttpsRedirect, self).redirect_request(req, fp, code, msg, headers, newurl)
        if out is None:
            return None
        req_orig = _origin(urllib.parse.urlparse(req.full_url))
        if req_orig is None or orig != req_orig:
            out.remove_header("Authorization")
            out.remove_header("authorization")
        return out


def _strip_md(text):
    s = re.sub(r"`([^`]*)`", r"\1", text or "")
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    return " ".join(s.split())


def _trim_item(text, max_chars):
    s = _strip_md(text)
    if max_chars and len(s) > max_chars:
        cut = s[:max_chars - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
        return (cut or s[:max_chars - 1]) + "…"
    return s


def parse_whats_new(text, version=None, lang=None, max_items=5, max_chars=220):
    """Parse a concise target-release block from README.md's «Что нового» section.

    Returns ``{"version", "title", "items", "lang"}`` or ``None`` if unavailable.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    want_lang = (lang or i18n.get_lang() or "ru").lower()[:2]
    want_ver = version.lstrip("vV").strip() if isinstance(version, str) and version.strip() else None
    lines = text.splitlines()
    start = None
    for idx, ln in enumerate(lines):
        if _WHATS_NEW_HDR.match(ln.strip()):
            start = idx + 1
            break
    if start is None:
        return None
    blocks = []
    cur = None
    cur_item = None

    def flush_item():
        nonlocal cur_item
        if cur is not None and cur_item is not None:
            s = _trim_item(cur_item, max_chars)
            if s:
                cur["items"].append(s)
        cur_item = None

    for ln in lines[start:]:
        s = ln.strip()
        if s.startswith("## ") or (s.startswith("### ") and not _WHATS_NEW_HDR.match(s)):
            break
        m_en = _REL_EN_RE.match(s)
        m_ru = None if m_en else _REL_RU_RE.match(s)
        if m_en or m_ru:
            flush_item()
            m = m_en or m_ru
            cur = {"version": m.group(1), "title": _strip_md(m.group(2) or ""), "items": [],
                   "lang": "en" if m_en else "ru"}
            blocks.append(cur)
            continue
        if cur is None:
            continue
        if re.match(r"^[-*]\s+", ln):
            flush_item()
            cur_item = re.sub(r"^[-*]\s+", "", ln).strip()
        elif cur_item is not None and (ln.startswith("  ") or ln.startswith("\t")) and s:
            cur_item += " " + s
        elif not s:
            flush_item()
    flush_item()
    if not blocks:
        return None

    def pick(ver, preferred):
        cand = [b for b in blocks if (ver is None or b["version"] == ver)]
        if not cand:
            return None
        for code in (preferred, "ru", "en"):
            for b in cand:
                if b["lang"] == code:
                    return dict(b, items=b["items"][:max_items])
        return dict(cand[0], items=cand[0]["items"][:max_items])

    return pick(want_ver, want_lang)


def _fetch_readme_http(branch, timeout=WHATS_NEW_TIMEOUT, max_bytes=WHATS_NEW_MAX_BYTES):
    b = _valid_branch(branch)
    if not b:
        return None
    from . import ghkey
    url = "https://raw.githubusercontent.com/%s/%s/README.md" % (WHATS_NEW_REPO, urllib.parse.quote(b, safe="/._-"))
    cands = [tok for tok, _src in ghkey.ordered_candidates()]
    attempts = cands if cands else [None]
    tried_404 = []
    for idx, tok in enumerate(attempts):
        headers = {"User-Agent": "goKaskad-K3", "Accept": "text/plain"}
        if tok:
            headers["Authorization"] = "token " + tok
        req = urllib.request.Request(url, headers=headers)
        try:
            with ghkey.open_github(req, timeout, connect_s=timeout) as resp:
                if getattr(resp, "status", 200) != 200:
                    continue
                raw = resp.read(max_bytes + 1)[:max_bytes]
                text = raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            code = e.code
            e.close()
            if tok and code in (401, 403):
                try:
                    ghkey.remember(tok, {"ok": False, "reason": "bad",
                                         "error": tr("ghkey.refused", code=code)})
                except OSError:
                    pass
                continue
            if tok and code == 404:
                tried_404.append(tok)
                continue
            return None
        except Exception:                           # noqa: BLE001 — offline/timeout/TLS errors fall back gracefully
            return None
        if tok:
            for bad_tok in tried_404:
                try:
                    ghkey.remember(bad_tok, {"ok": False, "reason": "bad",
                                             "error": tr("ghkey.no_repo", repo=ghkey.REPO)})
                except OSError:
                    pass
            if idx > 0 or (ghkey.valid(tok) and ghkey._bad_fps()):
                try:
                    ghkey.remember(tok, {"ok": True, "ref": b})
                except OSError:
                    pass
        return text
    return None


def _read_readme_local(local_paths=None, max_bytes=WHATS_NEW_MAX_BYTES):
    cands = local_paths if local_paths is not None else (paths.P("/etc/kaskad/README.md"),)
    for p in cands:
        if not p:
            continue
        try:
            with open(p, "rb") as f:
                return f.read(max_bytes).decode("utf-8", errors="replace")
        except OSError:
            continue
    return None


def fetch_whats_new(branch=None, version=None, lang=None, local_paths=None, timeout=WHATS_NEW_TIMEOUT,
                    max_bytes=WHATS_NEW_MAX_BYTES):
    """Fetch and parse a concise «Что нового» preview for ``version`` on ``branch``; falls back locally or None."""
    b = _valid_branch(branch) or _configured_branch()
    text = _fetch_readme_http(b, timeout=timeout, max_bytes=max_bytes)
    if text:
        parsed = parse_whats_new(text, version=version, lang=lang)
        if parsed is not None:
            return parsed
    local = _read_readme_local(local_paths=local_paths, max_bytes=max_bytes)
    if local:
        return parse_whats_new(local, version=version, lang=lang)
    return None


def format_whats_new(info, lang=None):
    """Render a parsed changelog preview (or a calm offline fallback) as plain terminal lines."""
    if not isinstance(info, dict) or not info.get("version"):
        return [tr("cli.update.whats_new_unavailable", lang)]
    lines = [tr("cli.update.whats_new_head", lang, version=info["version"])]
    if info.get("title"):
        lines.append("  " + info["title"])
    for item in info.get("items") or ():
        lines.append("  • " + item)
    return lines


def _is_interactive(inp=None):
    stream = sys.stdin if inp is None else inp
    try:
        return bool(stream.isatty())
    except Exception:                               # noqa: BLE001
        return False


def confirm_update(doc=None, whats_new=None, inp=None, out=None, lang=None):
    """Show the changelog preview and ask for numeric confirmation (1) Yes / 2) No — never y/n."""
    r = sys.stdin if inp is None else inp
    w = sys.stdout if out is None else out
    for ln in format_whats_new(whats_new, lang):
        w.write(ln + "\n")
    w.write("\n")
    if isinstance(doc, dict) and doc.get("latest"):
        w.write(tr("cli.update.confirm_version", lang, latest=doc.get("latest"),
                   current=doc.get("current") or "?", branch=branch_label(doc)) + "\n")
    else:
        w.write(tr("cli.update.confirm_generic", lang) + "\n")
    w.write("  1) %s\n" % tr("cli.update.confirm_yes", lang))
    w.write("  2) %s\n" % tr("cli.update.confirm_no", lang))
    for _ in range(3):
        w.write(tr("cli.update.confirm_prompt", lang) + " ")
        w.flush()
        try:
            ans = r.readline()
        except KeyboardInterrupt:
            return False
        if ans == "":
            return False
        choice = ans.strip()
        if choice in ("", "1"):
            return True
        if choice == "2":
            return False
        w.write(tr("cli.update.confirm_bad", lang) + "\n")
    return False


def cmd_check(args):
    doc = check(_r())
    br = branch_label(doc)
    if doc.get("available") and doc.get("same_file"):
        text = tr("cli.update.repair", current=doc.get("current"), branch=br)
    elif doc.get("available") and doc.get("latest") == doc.get("current"):
        text = tr("cli.update.same_version", current=doc.get("current"), branch=br)
    elif doc.get("available"):
        text = tr("cli.update.available", latest=doc.get("latest"), current=doc.get("current"), branch=br)
    else:
        text = tr("cli.update.nothing", current=doc.get("current"), branch=br)
    if doc.get("remembered"):
        text += " " + tr("cli.update.branch_note")
    emit(args, doc, text)
    return errors.OK


def cmd_run(args):
    ev, br_arg = _validate_run_opts(
        expect_version=getattr(args, "expect_version", ""),
        branch=getattr(args, "branch", ""),
    )
    if not getattr(args, "json", False) and not getattr(args, "yes", False) and _is_interactive():
        doc = None
        if not br_arg:
            try:
                doc = check(_r())
            except KaskadError:
                doc = None
        if isinstance(doc, dict) and not doc.get("available"):
            emit(args, doc, tr("cli.update.nothing", current=doc.get("current"), branch=branch_label(doc)))
            return errors.OK
        br = br_arg or (doc.get("branch") if isinstance(doc, dict) and doc.get("branch") else _configured_branch())
        wn = fetch_whats_new(branch=br, version=ev or (doc.get("latest") if isinstance(doc, dict) else None))
        if not confirm_update(doc=doc, whats_new=wn):
            emit(args, {"ok": True, "updated": False, "cancelled": True}, tr("cli.update.cancelled"))
            return errors.OK
    res = run(_r(), expect_version=ev, branch=br_arg)
    emit(args, res, res["text"])
    return errors.OK


def cmd_units(args):
    from . import unit_refresh
    res = unit_refresh.refresh(_r())
    try:                            # R-3318a п. 5: the IP certificate is there and needed, its timer is not on — on
        from .ipcert import ops as ipcert
        res["healed"] = [ipcert.TIMER] if ipcert.heal_timer(_r()) else []
    except Exception:               # noqa: BLE001 — an update never fails for it
        res["healed"] = []
    if getattr(args, "quiet", False) and not getattr(args, "json", False):
        return errors.OK
    lines = [tr("cli.update.units.done", units=", ".join(res["written"])) if res["written"]
             else tr("cli.update.units.none")]
    if res["left"]:
        lines.append(tr("cli.update.units.left", units=", ".join(res["left"])))
    emit(args, res, lines)
    return errors.OK


def cmd_files(args):
    from .bot import aliases, monitors
    res = monitors.clean_dir()
    res["aliases"] = aliases.clean_existing()
    if getattr(args, "quiet", False) and not getattr(args, "json", False):
        return errors.OK
    lines = []
    if res["rewritten"]:
        lines.append(tr("cli.update.files.rewritten", files=", ".join(res["rewritten"])))
    if res["dropped"]:
        lines.append(tr("cli.update.files.dropped", files=", ".join(res["dropped"])))
    if res["aliases"]:
        lines.append(tr("cli.update.files.aliases"))
    emit(args, res, lines or [tr("cli.update.files.none")])
    return errors.OK


def notes(st=None):
    """After an update of the code (k3_post_update, the new lib in place): what the node keeps as it is and the person
    should change — a line in the journal each, nothing changed. Now: a cover of the VK group under a working VLESS
    Reality (решение владельца 06.11 — working nodes are not switched silently). -> [lines] (in the language of the
    moment; the journal gets them in its own)."""
    from . import state
    from .gw import ops as gops
    try:
        vk = gops.vless_vk(state.load() if st is None else st)
    except Exception:                                   # noqa: BLE001 — a note after an update, never a failed update
        vk = None
    if not vk:
        return []
    util.log_tr("gw_in_vless.log.vk_update", site=vk["site"])
    return [tr("gw_in_vless.log.vk_update", site=vk["site"])]


def cmd_notes(args):
    lines = notes()
    if getattr(args, "quiet", False) and not getattr(args, "json", False):
        return errors.OK
    emit(args, {"ok": True, "notes": lines}, lines or [tr("cli.update.notes.none")])
    return errors.OK


def register(subparsers):
    p = subparsers.add_parser("update", help=tr("cli.update.help.group"))
    sub = p.add_subparsers(dest="update_cmd", metavar=tr("cli.metavar_command"))
    sub.required = True
    add_json_flag(sub.add_parser("check", help=tr("cli.update.help.check"))).set_defaults(func=cmd_check)
    pr = add_json_flag(sub.add_parser("run", help=tr("cli.update.help.run")))
    pr.add_argument("--yes", action="store_true", help=tr("cli.update.help.yes"))
    pr.add_argument("--expect-version", default="", help=tr("cli.update.help.expect_version"))
    pr.add_argument("--branch", default="", help=tr("cli.update.help.branch"))
    pr.set_defaults(func=cmd_run)
    pu = add_json_flag(sub.add_parser("units", help=tr("cli.update.help.units")))
    pu.add_argument("--quiet", action="store_true", help=tr("cli.update.help.units_quiet"))
    pu.set_defaults(func=cmd_units)
    pf = add_json_flag(sub.add_parser("files", help=tr("cli.update.help.files")))
    pf.add_argument("--quiet", action="store_true", help=tr("cli.update.help.units_quiet"))
    pf.set_defaults(func=cmd_files)
    pn = add_json_flag(sub.add_parser("notes", help=tr("cli.update.help.notes")))
    pn.add_argument("--quiet", action="store_true", help=tr("cli.update.help.units_quiet"))
    pn.set_defaults(func=cmd_notes)
