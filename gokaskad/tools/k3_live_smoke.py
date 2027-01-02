#!/usr/bin/env python3
"""k3_live_smoke.py — a fast LIVE smoke check of a real goKaskad K-3 server (owner 16.11: «помимо тестов в коде,
смотри потом на реальном сервере главные экраны, выходы и проверка ключей»). Not shipped in the payload.

    python3 tools/k3_live_smoke.py --ssh <wrapper> [--role hub] [--access-file <file>] [--no-e2e] [--out <dir>]

``<wrapper>`` — an executable called as ``<wrapper> <role> '<command>'`` that runs the command on the server as root
over SSH and passes stdin through (the stand's ``r.sh``). The server part (``tools/k3_live_smoke_node.py``) goes on
stdin to ``python3 -I -B -``: nothing is copied to or left on the server.

Checks (each one PASS / WARN / FAIL / SKIP):
  1. Node — version; the key units (derived from the installed unit files) active; ``systemctl --failed``;
     ``kaskadctl net check`` and ``gw check``; warnings of the Kaskad units in the journal; the last repair lines.
  2. Exits — state, RTT and group of every exit; a group whose active exits are all dead — FAIL; groups → exits sane.
  3. Keys — every device's settings per protocol render; every subscription body (the code of /p/<token>/sub) valid;
     the apps of the subscription (iOS/Android/Windows) in the catalog order (incy, then Karing). Read-only.
  4. End to end (``--no-e2e`` skips) — a temp user + WireGuard device in a temp netns on the node: a foreign site
     goes out via an exit, a Russian one direct under «Россия напрямую»; always cleaned up and verified.
  5. Main screens (only with ``--access-file``) — headless Chrome on this Mac logs in with the password from the file
     and opens Обзор, Пользователи, Выходы › Все выходы, Правила, Схема, Настройки and «Выдать настройки» › «Подписка»:
     console errors, brand, version, the key element, horizontal scroll at 1440 and 390, screenshots.

Output: one table, ``<out>/report.json`` and the screenshots (``ui-<page>-<width>.png``). No IP, domain, /p/ token, key or password is printed
or written: masked on the server and again here. Exit code: 0 — no FAIL (WARN allowed), 1 — a FAIL, 2 — the tool
could not run (arguments, SSH, the server part).
"""
import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import k3_live_smoke_node as N                                  # noqa: E402 — the shared helpers (masking, verdicts)

NODE_SCRIPT = os.path.join(HERE, "k3_live_smoke_node.py")
UI_SCRIPT = os.path.join(HERE, "k3_live_smoke_ui.mjs")
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PASS, WARN, FAIL, SKIP = N.PASS, N.WARN, N.FAIL, N.SKIP


def parse_access(text):
    """The access file → {"url", "login", "password"} (the same rules as ``parseAccess`` of the UI part). Read here
    only to know what to mask; never printed."""
    import re
    out = {"url": "", "login": "", "password": ""}
    for raw in (text or "").splitlines():
        m = re.match(r"^\s*([^:=]{1,40}?)\s*[:=]\s*(.*?)\s*$", raw)
        if not m:
            continue
        k, v = m.group(1).lower(), m.group(2)
        if not out["url"] and re.search(r"адрес|address|url|panel|панел", k) and re.match(r"^https?://", v, re.I):
            out["url"] = v
        elif not out["login"] and re.match(r"^(логин|login|user(name)?|пользователь)$", k):
            out["login"] = v
        elif not out["password"] and re.match(r"^(пароль|password|pass)$", k):
            out["password"] = v
    if not out["url"]:
        m = re.search(r"https?://[^\s\"'<>]+", text or "", re.I)
        if m:
            out["url"] = m.group(0)
    return out


def access_known(acc):
    """What of the access file must never show: the host, the path, the address and the password."""
    from urllib.parse import urlsplit
    known = []
    if acc.get("url"):
        try:
            u = urlsplit(acc["url"])
            known += [acc["url"], u.netloc, u.hostname or ""]
            if len(u.path or "") > 2:
                known.append(u.path)
        except ValueError:
            known.append(acc["url"])
    if len(acc.get("password") or "") >= 4:
        known.append(acc["password"])
    return [k for k in known if k]


def last_json(text):
    """The last line of ``text`` that is a JSON object (the server part prints one; a banner may come before)."""
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            if isinstance(doc, dict):
                return doc
    return None


KILL_AFTER = 60          # s the server part has after the outer timeout's TERM (it only stops at the next step and
                         # cleans up) before the KILL — the product's CLI it runs is in its own session: never hit
STOPPED_HERE = "stopped by Ctrl-C here"


def run_child(argv, stdin=None, timeout=60, grace=20):
    """Run a child → (rc, out, err, why). On our timeout or Ctrl-C the child gets TERM and ``grace`` seconds to close
    on its own (the UI part logs out, stops Chrome and removes its profile); SIGKILL only after that."""
    p = subprocess.Popen(argv, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    why, out, err = "", b"", b""
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        why = "timeout"
    except KeyboardInterrupt:
        why = "Ctrl-C"
    if why:
        try:
            p.terminate()
        except OSError:
            pass
        try:
            out, err = p.communicate(timeout=grace)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            p.kill()
            out, err = p.communicate()
    return p.returncode, out or b"", err or b"", why


def run_node(wrapper, role, e2e, timeout, deadline):
    """The server part over the wrapper → (doc | None, why). ``timeout --foreground``: the outer TERM goes to the
    server part only (it stops between steps and cleans up), not to the product's CLI it runs; KILL ``KILL_AFTER`` s
    later. ``--budget`` lets it fit the e2e part and its cleanup in that time."""
    cmd = "timeout --foreground -k %d %d python3 -I -B - %s--deadline %d --budget %d" % (
        KILL_AFTER, timeout, "--e2e " if e2e else "", deadline, timeout)
    wait = timeout + KILL_AFTER + 30
    try:
        with open(NODE_SCRIPT, "rb") as f:
            rc, out, err, why = run_child([wrapper, role, cmd], stdin=f, timeout=wait)
    except OSError as e:
        return None, "wrapper: %s" % e
    if why == "Ctrl-C":
        return None, STOPPED_HERE + ": the server part goes on to its end on the node and undoes its temp user " \
                                    "itself; the next --e2e run sweeps any leftover"
    if why:
        return None, "the server part did not answer in %d s" % wait
    doc = last_json(out.decode("utf-8", "replace"))
    if doc is None:
        lines = err.decode("utf-8", "replace").strip().splitlines()
        return None, "rc %d, no JSON from the server part: %s" % (rc, (lines[-1] if lines else "")[:200])
    return doc, ""


def run_ui(access_file, out, user, timeout=170, version=None):
    """The UI part (node + headless Chrome) → (doc | None, why). Its own timeout is 20 s shorter (it logs out and
    removes its Chrome profile itself); ours sends TERM first (``run_child``)."""
    node = shutil.which("node")
    if not node:
        return None, "node is not installed"
    if not os.path.exists(os.environ.get("K3_SMOKE_CHROME") or CHROME):
        return None, "Google Chrome is not installed"
    argv = [node, UI_SCRIPT, "--access-file", access_file, "--out", out]
    if os.environ.get("K3_SMOKE_CHROME"):
        argv += ["--chrome", os.environ["K3_SMOKE_CHROME"]]
    if user:
        argv += ["--user", user]
    if version:
        argv += ["--keep", version]
    argv += ["--timeout", str(max(10, timeout - 20))]
    try:
        rc, so, _, why = run_child(argv, timeout=timeout)
    except OSError as e:
        return None, "node: %s" % e
    doc = last_json(so.decode("utf-8", "replace"))
    if why == "Ctrl-C":
        return doc, STOPPED_HERE
    if doc is None:
        return None, ("the UI part did not finish in %d s" % timeout) if why else "rc %d, no JSON from the UI part" % rc
    return doc, ""


def pick_give_user(facts):
    """The user whose «Подписка» shows the most of the rule: links and AmneziaWG lines (incy, then Karing), else any."""
    users = (facts or {}).get("sub_users") or []
    for want in (lambda u: u.get("links") and u.get("confs"), lambda u: u.get("links"), lambda u: u.get("confs")):
        for u in users:
            if want(u):
                return u.get("name")
    return None


def ui_checks(doc, facts):
    """The checks of the UI part: login, one row per screen (both widths), the users count, the version."""
    C = N.check
    out = []
    if not doc.get("login") or not doc["login"].get("ok"):
        why = (doc.get("login") or {}).get("detail") or "; ".join(doc.get("errors") or []) or "login failed"
        return [C("ui.login", "Screens", "Panel login", FAIL, why)]
    out.append(C("ui.login", "Screens", "Panel login", PASS, "logged in; session closed" if doc.get("logout") == 200
                 else "logged in; logout answered %s" % doc.get("logout")))
    by = {}
    for p in doc.get("pages") or []:
        by.setdefault((p.get("id"), p.get("title")), []).append(p)
    for (pid, title), recs in by.items():
        st, bits, shots = PASS, [], []
        for r in recs:
            w = r.get("width")
            key = r.get("key") or {}
            if r.get("ready") is False:
                st = N.worst([st, FAIL])
                bits.append("%s: not loaded" % w)
            if not key.get("ok"):
                st = N.worst([st, FAIL])
                bits.append("%s: %s" % (w, key.get("detail") or "key element missing"))
            if w == 1440 and pid != "give-sub":
                if not r.get("brand"):
                    st = N.worst([st, FAIL])
                    bits.append("no brand «%s»" % N.BRAND)
                if not r.get("version"):
                    st = N.worst([st, FAIL])
                    bits.append("no version shown")
            if r.get("layout"):
                st = N.worst([st, WARN])
                bits.append("%s: layout %s (panel race, app.js renderShell)" % (w, r["layout"]))
            if r.get("hscroll"):
                st = N.worst([st, WARN])
                bits.append("%s: horizontal scroll %spx" % (w, r["hscroll"]))
            cons = r.get("console") or []
            if cons:
                st = N.worst([st, FAIL if any(c.startswith("exception") for c in cons) else WARN])
                bits.append("%s: %d console errors (%s)" % (w, len(cons), cons[0][:80]))
            if r.get("withheld"):
                st = N.worst([st, WARN])
                bits.append("%s: screenshot withheld (%s)" % (w, ", ".join(r["withheld"])))
            if r.get("error"):
                st = N.worst([st, FAIL])
                bits.append("%s: %s" % (w, r["error"][:100]))
            if r.get("shot"):
                shots.append(r["shot"])
        good = [(r.get("key") or {}).get("detail") for r in recs if (r.get("key") or {}).get("ok")]
        detail = "; ".join(bits) if bits else "%s; 1440+390 OK, no console errors" % (good[0] if good else "OK")
        out.append(C("ui.%s" % pid, "Screens", title, st, detail, shots=shots))
    if facts.get("users") is not None and doc.get("users_shown") is not None:
        same = facts["users"] == doc["users_shown"]
        out.append(C("ui.users", "Screens", "Users count panel = node", PASS if same else FAIL,
                     "%s shown, %s on the node" % (doc["users_shown"], facts["users"])))
    if facts.get("version") and doc.get("version"):
        same = facts["version"] == doc["version"]
        out.append(C("ui.version", "Screens", "Version panel = node", PASS if same else FAIL,
                     "%s shown, %s on the node" % (doc["version"], facts["version"])))
    for e in doc.get("errors") or []:
        out.append(C("ui.error", "Screens", "UI part", FAIL, e))
    return out


def exit_code(checks):
    return 1 if any(c.get("status") == FAIL for c in checks) else 0


def table(checks, width=118):
    """The summary: one line per check, the detail cut to the width; the counts at the end."""
    w_area, w_name = 7, 36
    w_det = max(20, width - 4 - w_area - w_name - 6)
    lines = ["%-4s  %-*s %-*s %s" % ("", w_area, "Area", w_name, "Check", "Detail"),
             "-" * min(width, 4 + 2 + w_area + 1 + w_name + 1 + w_det)]
    for c in checks:
        det = " ".join(str(c.get("detail") or "").split())
        if len(det) > w_det:
            det = det[:w_det - 1] + "…"
        name = str(c.get("name") or "")
        if len(name) > w_name:
            name = name[:w_name - 1] + "…"
        lines.append("%-4s  %-*s %-*s %s" % (c.get("status"), w_area, c.get("area") or "", w_name, name, det))
    n = dict((s, sum(1 for c in checks if c.get("status") == s)) for s in (PASS, WARN, FAIL, SKIP))
    lines.append("-" * min(width, 4 + 2 + w_area + 1 + w_name + 1 + w_det))
    lines.append("PASS %d · WARN %d · FAIL %d · SKIP %d" % (n[PASS], n[WARN], n[FAIL], n[SKIP]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="goKaskad K-3 live smoke check (node, exits, keys, e2e, screens)")
    ap.add_argument("--ssh", required=True, help="wrapper: <wrapper> <role> '<cmd>' runs cmd on the server as root")
    ap.add_argument("--role", default="hub", help="the server's role for the wrapper (default: hub)")
    ap.add_argument("--access-file", default=None, help="panel access file (address, login, password) → screens")
    ap.add_argument("--no-e2e", action="store_true", help="skip the temp-user end-to-end check")
    ap.add_argument("--out", default=None, help="folder for report.json and screenshots (default: <tmp>/k3-smoke-<time>)")
    ap.add_argument("--timeout", type=int, default=170, help="seconds for the server part (default 170)")
    a = ap.parse_args(argv)
    t0 = time.time()
    started = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    out = a.out or os.path.join(tempfile.gettempdir(), "k3-smoke-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    if not (os.path.isfile(a.ssh) and os.access(a.ssh, os.X_OK)):
        sys.stderr.write("k3_live_smoke: --ssh must be an executable wrapper\n")
        return 2
    known = []
    if a.access_file:
        try:
            with open(a.access_file, "r", encoding="utf-8") as f:
                known = access_known(parse_access(f.read()))
        except OSError:
            sys.stderr.write("k3_live_smoke: the access file is unreadable\n")
            return 2
    os.makedirs(out, mode=0o700, exist_ok=True)
    checks = []
    doc, why = run_node(a.ssh, a.role, not a.no_e2e, a.timeout, min(90, max(30, a.timeout - 80)))
    facts = {}
    if doc is None:
        checks.append(N.check("tool.node", "Tool", "Server part", FAIL, why))
    else:
        checks += doc.get("checks") or []
        facts = doc.get("facts") or {}
    t_node = time.time() - t0
    t_ui = 0.0
    ui = None
    if a.access_file and why.startswith(STOPPED_HERE):
        checks.append(N.check("ui.run", "Screens", "Main screens", SKIP, "stopped by Ctrl-C"))
    elif a.access_file:
        t1 = time.time()
        ui, why = run_ui(a.access_file, out, pick_give_user(facts), version=facts.get("version"))
        t_ui = time.time() - t1
        if ui is None:
            checks.append(N.check("ui.run", "Screens", "Main screens", SKIP if "not installed" in why else FAIL, why))
        else:
            checks += ui_checks(ui, facts)
            if why:
                checks.append(N.check("ui.run", "Screens", "Main screens", FAIL, why))
    else:
        checks.append(N.check("ui.run", "Screens", "Main screens", SKIP, "no --access-file"))
    keep = [facts.get("version")] if facts.get("version") else []
    checks = N.mask_all(checks, known, keep)
    code = exit_code(checks)
    secs = round(time.time() - t0, 1)
    report = {"tool": "k3_live_smoke", "started": started, "seconds": secs,
              "seconds_parts": {"server": round(t_node, 1), "screens": round(t_ui, 1)},
              "exit_code": code, "version": facts.get("version"), "facts": N.mask_all(facts, known, keep),
              "counts": dict((s, sum(1 for c in checks if c.get("status") == s)) for s in (PASS, WARN, FAIL, SKIP)),
              "checks": checks,
              "screens": N.mask_all([dict((k, v) for k, v in p.items() if k != "explore")
                                     for p in (ui or {}).get("pages") or []], known, keep)}
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=1)
    head = "goKaskad K-3 live smoke · %s · %s · %.0f s" % (facts.get("version") or "version ?", started, secs)
    sys.stdout.write(head + "\n" + table(checks) + "\nreport: %s\n" % os.path.join(out, "report.json"))
    return code


if __name__ == "__main__":
    sys.exit(main())
