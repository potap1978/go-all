# goAmnezia pro 1.0.16 — выпуск 24.12.2026: единый пакет `apt` в `key-install`, защита от `unattended-upgrades` без `fuser`, коды этапов `deps`/`nginx`/`cert` и `SIGTERM` → `key-rollback`

Короткая сводка для человека и для ИИ: что вошло, где это в коде, как проверялось и как откатить.
**При расхождении с кодом верить коду.**

| | |
|---|---|
| Ветки | `main` = `dev` = 1.0.16 (метка `v1.0.16`, выпуск 24.12.2026 по решению владельца от `v1.0.15` `3413a2f`) |
| Учёт | `docs/FINDINGS_TRACKER.md`: точка продолжения 24.12.2026 (1.0.16) |

---

## 0. Сводка

Исправлены боевые сбои установки узла выхода `goKaskad K-3` → `goInstaller` → `goAmnezia pro --action=key-install` на свежем VPS Ubuntu 24.04 во время работы `unattended-upgrades` и `needrestart`:

1. **Единый стартовый пакет `apt-get` в `key-install`.** Вместо 4–5 отдельных вызовов `apt-get` (`core` → `docker.io` → `qrencode` → `nginx` → `certbot`), между которыми `unattended-upgrades` перехватывал `/var/lib/dpkg/lock-frontend`, `_gk_deps()` заранее вычисляет недостающие пакеты для выбранного режима (`lite`: `core docker qr`; `lite_site` / `pro`: `core docker qr web tls`) и ставит их за один проход (`1 apt-get update` + `1 apt-get install`) сразу после `_gk_files` и `_gk_snapshot before`.
   - При наличии `podman` профиль `docker` исключается из пакета, чтобы `_gk_docker` по-прежнему отдавал `docker:podman`.
   - Если опциональный `qrencode` отсутствует в зеркале (`GA_DEPS_QR_UNAVAILABLE=1`), выполняется один повтор без `qr` (без повторов на `lock`/`space`/`dns` и сбоях критичных пакетов).
   - `bootstrap.sh` при `GOAMNEZIA_BS_LAYOUT_ONLY=1` и `ga_amn_ensure_qr_dep` при `GA_KEY_DEPS_BATCHED=1` не запускают лишних вызовов `apt-get`; уже установленные пакеты пропускаются; снимок `pkgs_before` и учёт `W_LEFT` сохранены полностью.
2. **Укреплённое ожидание блокировок `apt/dpkg` без зависимости от `fuser`.** В `lib/common.sh` добавлена `apt_lock_busy()`:
   - читает `/proc/locks` через `python3 -I` (детектирует `POSIX` `fcntl(F_SETLK)`, `FLOCK` и `OFD`, игнорирует строки ожидания `->`) — работает на минимальных образах Debian/Ubuntu без `psmisc`/`fuser`;
   - при недоступности `/proc/locks` или `python3` откатывается на `fuser`;
   - проверяет процессы `dpkg`, `apt`, `apt-get`, `unattended-upgrade` (включая `/usr/bin/python3 /usr/bin/unattended-upgrade`, исключая демон `unattended-upgrade-shutdown`) и `apt.systemd.daily`.
   - В `lib/deps.sh` `deps_install_missing()` немедленно завершается с `GA_DEPS_FAIL_KIND=lock` при таймауте `apt_lock_wait` (без цепочки `DPkg::Lock::Timeout=120`), ограничивает `DPkg::Lock::Timeout` ≤ 30 с по остатку бюджета, сразу выходит на `lock`/`space`, форсирует `LC_ALL=C` на всех вызовах `apt-get` и нормализует ведущие нули (`10#`) в таймаутах.
3. **Безопасные диагностические подшаги по контракту K9.1 (`94694d7`).** В `lib/keyinstall.sh` `_gk_deps()` и `_gk_cert()` передают `detail.step` по `^[a-z0-9:_-]{1,32}$`: `deps:{lock,dns,space,package}`, `nginx:{lock,dns,space,package}`, `cert:{lock,dns,space,package}` — без утечки сырого вывода APT в JSON.
4. **Чистая обработка `SIGTERM` и откат прерванной установки.** В `ga_key_main()` добавлены ловушки `TERM`/`INT`/`HUP` (`_gk_signal`), мгновенно затирающие временный рабочий каталог `GK_W` и выходящие с кодом сигнала (`143`/`130`/`129`). Подтверждён и покрыт тестами сценарий прерывания сразу после старта `amnezia-awg3` (`installed: false`, `state: installing`, живой симлинк `/usr/local/bin/goamnezia`) → `key-rollback --json` чисто останавливает и удаляет контейнер, сеть `amnezia-dns-net`, `/opt/goamnezia`, симлинк и каталог замков.

---

## 1. Где это в коде и тестах

- `lib/common.sh` — `GOAMNEZIA_VERSION="1.0.16"`, `apt_lock_busy()` (`/proc/locks` + `fuser` fallback + `pgrep`), укреплённый `apt_lock_wait()`.
- `lib/deps.sh` — `_deps_classify_err()`, `_deps_apt_step_tmo()`, fail-fast `deps_install_missing()`, `LC_ALL=C`, `GA_DEPS_QR_UNAVAILABLE`.
- `lib/keyinstall.sh` — `_gk_deps()`, `_gk_cert()` с пробросом `GA_DEPS_FAIL_KIND`, `_gk_signal()` (`TERM`/`INT`/`HUP`), `GA_KEY_DEPS_BATCHED=1`.
- `bootstrap.sh` — пропуск `apt-get` при `GOAMNEZIA_BS_LAYOUT_ONLY=1`.
- `lib/amnezia.sh` — пропуск повторной проверки `qr` в `ga_amn_ensure_qr_dep()` при `GA_KEY_DEPS_BATCHED=1`.
- `lib/lang/{ru,en}.d/menu.sh` — «Что нового» 1.0.16 (`upd_l1`…`upd_l12`, ровно 12 строк).
- `gopack.json`, `gopack.sha256` — версия `1.0.16` и свежие суммы компонента (`tools/gopack.py --write`).
- Быстрый путь панели `lib/core_read.py` не затронут (`python3 tests/check_core_read.py` — 156 мест без изменений).
- Тесты: `tests/test_apt_batch_and_diag.sh` (новый, 38 проверок), `tests/test_key_install_dryrun.sh` (H11, H12), `tests/test_dupline_dryrun.sh` (§9).

---

## 2. Как проверялось

- Однократное ревью высокого риска (`reviewer`) — закрыты все серьёзные и заметные находки (фолбэк при отсутствии опционального `qrencode`, `LC_ALL=C` на вызовах `apt-get`, защита от восьмеричного разбора `08`/`008`, усиление тестов без `curl`/`jq`/`tar` и `shellcheck`).
- Локальные проверки: `test_apt_batch_and_diag.sh` (38/38), `test_key_install_dryrun.sh` (429/429), `test_node_docker.sh` (14/14), `test_dependencies.py` (10/10), `test_release_security.py` + `test_bootstrap_archive.py` (19/19), `check_i18n_ssh.py`, `check_bootstrap_files.py`, `check_core_read.py`, `check_actions.py`, `tools/gopack.py --check`, `shasum -a 256 -c gopack.sha256`, `bash -n`, `shellcheck`, секция 9 `test_dupline_dryrun.sh`.
- **Живой прогон на свежем VPS Ubuntu 24.04 (`HELs-1`, 24.12.2026) — 21/21 OK:**
  1. Реальный POSIX-лок `fcntl(F_SETLK)` на `/var/lib/dpkg/lock-frontend` при убранном `/usr/bin/fuser` → `apt_lock_busy` стабильно ловит блокировку; на работающем `unattended-upgrade-shutdown` ложных срабатываний нет; `key-install` падает за 12 с с `deps:lock`, `rc=4`, `changed: false`, 0 вызовов `apt-get`, 0 следов.
  2. Свежая установка `pro` (`awg2` 2.0 :443/udp + `awg3` 3.1 :40443/udp, IPv4+IPv6, сайт, Let's Encrypt, панель): 84 с, `rc=0`; в `/var/log/apt/history.log` ровно **один** `apt-get install ... docker.io qrencode nginx certbot`; HTTPS-сайт и панель (HTTP 200) отвечают; повтор вернул `replayed: true, changed: false, access: []`; `key-rollback` чисто всё снял с точным `W_LEFT`.
  3. Частичный пакет `lite_site` при уже стоящих `docker.io` и `qrencode`: 1 вызов `apt-get install ... nginx certbot`, пропуск стоящих, чистый откат.
  4. Живые `cert:lock` и `nginx:lock` под POSIX-локом за 4 с.
  5. Живой `SIGTERM` сразу после старта `amnezia-awg3` → выход `143`, мгновенная чистка `.gk.*`, состояние `installing`/`installed: false`, `E_ROLLBACK_PENDING` на повторе, чистый `key-rollback` (контейнер, `amnezia-dns-net`, `/opt/goamnezia`, симлинк, `/run/goamnezia`) и последующая чистая установка `lite`.
  6. Тестовый сервер и DNS-запись удалены после проверки.

---

## 3. Как откатить

`git revert` коммитов выпуска 1.0.16 (или возврат на тег `v1.0.15` `3413a2f`). Формат конфигов, ключей, реестра портов и контейнеров не менялся.
