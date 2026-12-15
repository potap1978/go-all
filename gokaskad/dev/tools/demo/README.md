# Public demo of goKaskad K-3 (repository k-3-demo, GitHub Pages)

Static site: landing → installer replay → Quick Start wizard → panel, on made-up data. Only the front end of the
panel goes in (minified); no server code, installer, core, licensing or Python.

## Build (each release)

    python3 tools/demo/gen_install_replay.py           # installer strings of this release → install-replay.json (needs qrencode)
    python3 tools/build_demo.py --out ../../k-3-demo   # --media ../wt-media by default (worktree of the branch media)
    python3 tools/build_demo.py --scan ../../k-3-demo  # privacy scan only

`--repo-url` / `--guide-url` (https only) turn the «скоро / soon» chips of the landing page into links.
The build empties `--out` (only a folder it built itself: file `.k3-demo-build`), keeps `.git`, `CNAME`, `README.md`.
It ends with the privacy scan (IPv4/IPv6 outside documentation and private ranges, e-mails, GitHub/SSH/bot keys,
`/p/` tokens, local paths) and fails when the scan finds anything.

## Local preview

    demo_dir="$(mktemp -d)"
    python3 tools/build_demo.py --out "$demo_dir" --no-media --no-minify
    python3 -m http.server 8765 --bind 127.0.0.1 --directory "$demo_dir"

Open [the preview](http://127.0.0.1:8765/). The demo needs no query flags. The build reads the checked-in
replay and writes only to the output directory. Regenerating the replay is a separate release step.

## How the fake backend is wired

- `app/` — `lib/kaskad/panel/static` with `PATCHES` of `build_demo.py` (each must match exactly once, or the build
  fails): `MOCK = true` in `app.js` and `setup/setup.js` (the dev mocks `dev-mock*.js` answer every API call in
  memory), no developer bar of the wizard, no debug handle, «Finish» of the wizard opens the panel with its tour.
  If either mock fails to load, the demo offers a retry and makes no API call. The build excludes the live-node
  recording, the developer's component page, the user page and the Telegram Mini App. App icons are copied
  to `app/static/apps/` — the path the server gives them under.
- `demo/pre.js` — first script of every page: language (`?lang=` → localStorage → browser) on `<html lang>` before
  `boot.js`; the theme key of the panel; hooks on the mock objects (`KASKAD_SETUP_MOCK`, `KASKAD_MOCK`): the clips of
  the wizard from `demo/data.js`, the panel address in wizard answers, the version of the release instead of
  `3.3.0-mock`; the panel opens with the mock scene `nodes=1&tt=1`; AmneziaWG 1.5, which the mock stops on purpose,
  runs (the dead exit «Tokyo» stays: it shows failover).
- `demo/bar.js` + `demo/demo.css` — the strip «Демо: данные выдуманы, подключиться нельзя», pages, RU/EN, theme.
- `index.html`, `install/index.html` — from `tools/demo/site/`; the replay plays `install-replay.json`.
- Every page carries the CSP of the panel (`server.py`, without `frame-ancestors`) as `<meta>`.

Tests: `tests/test_build_demo.py`.
