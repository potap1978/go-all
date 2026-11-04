# Go-All: контекст переноса (ФИНАЛ)

**Дата:** 2026-11-02
**Статус:** ✅ ЗАВЕРШЕНО. Все три фикса запушены, установка AWG без ключа работает.
**Репозиторий:** https://github.com/potap1978/go-all
**Ветка:** main (HEAD = e153225)

---

## 0. Что было сделано (итог)

Перенос anten-ka → potap1978/go-all по схеме **B+ (подкаталоги в main)**: `main` + `dev` для gotelegram, godns, gokaskad, goamnezia. govless и gowarp — только main.

Затем — три фикса, чтобы AmneziaWG (1.5 / 2.0 / 3.0 / 3.1) ставился без GitHub-ключа.

---

## 1. Токены (отозвать в GitHub!)

### Токен A — anten-ka
~~~
github_pat_***REDACTED***
~~~

### Токен B — potap1978 (актуальный)
~~~
github_pat_***REDACTED***
~~~

Хранится: `.secrets/github_token`, `.secrets/curl_cfg_b`. Askpass: `.secrets/askpass.cmd`.

---

## 2. Коммиты в potap1978/go-all@main

| SHA | Что | Payload sha256 |
|---|---|---|
| `c1583c6` | CLI-фикс `install.sh`: `egress_awg_fetch` dev→main + анонимный fallback | — |
| `63bc285` | Панель: `ghkey.py` (REPO/REFS/core_path) + `awg.py` (needs_key→False, fetch_core anonymous) | `998e4d398dca` |
| `e3b926d` | `awg.requirements()`: убрано `needs_key=True` при отсутствии токена | `28ebe7ca29c9` |
| `cba4f60` | main (2.x): то же для main — install.sh, ghkey.py, awg.py, i18n LF | `2497f86fd9e3` |
| `59128de` | products dev: gotelegram/goamnezia dev без ключа | — |
| `6e1fc25` | godns/dev: устаревшие тексты про закрытый репо | — |
| `e153225` | update: goInstaller 1.2.6, gotelegram 2.10.61, gokaskad dev 3.3.7.16 | `a553feaa75a0` (dev) |

HEAD origin/main = **e153225**.

---

## 3. Три слоя фикса (что было сломано)

### Слой 1 — CLI (`gokaskad/dev/install.sh`)

**Было:** `egress_awg_fetch` перебирал `for ref in main test` (без dev), URL без подкаталога, требовал токен.
**Стало:** `for ref in dev main`, `k3_awg_bin_url` с подкаталогом, fallback на анонимную загрузку.

### Слой 2 — Python-панель (`lib/kaskad/ghkey.py`, `lib/kaskad/gw/inbounds/awg.py`)

**`ghkey.py`:**
- `REPO`: `anten-ka/kaskad-pro` → `potap1978/go-all`
- `REFS`: `(main, test)` → `(dev, main)`
- Helper `core_path(ref)` → `(branch, subdir)`:
  - `dev` → `(main, gokaskad/dev/)`
  - `main` → `(main, gokaskad/)`
  - `test` → `(main, gokaskad/test/)`
- `check()` использует `core_path()`

**`awg.py`:**
- `needs_key()` → `return False`
- `fetch_core()`: сначала анонимно, потом с ключом; `core_path()` в URL

### Слой 3 — `awg.requirements()` (последний баг!)

**Было:** при отсутствии ядра и токена → `needs_key=True, supported=False, why="no core"`.
**Стало:** `needs_core=True, warning="will fetch"` — ключ не нужен.

Это была **последняя причина**, почему панель всё равно показывала диалог ключа после первых двух фиксов.

### Слой 4 — main (2.x), коммит `cba4f60`

То же самое применено к main: `install.sh` (egress_awg_fetch, k3_awg_bin_url), `ghkey.py` (REPO/REFS/core_path), `awg.py` (needs_key/fetch_core/requirements). Плюс 64 файла `lib/kaskad/i18n/sh/*.sh` переведены в LF — иначе `build_payload.py` на Windows не мог их распарсить (`не строка M_ru_<КЛЮЧ>=...`).

---

## 4. Как теперь устроено

### B+ структура
~~~
potap1978/go-all@main
├── go-installer.sh
├── govless/           (только main)
├── gotelegram/
│   ├── ...            (main)
│   └── dev/           (dev-копия)
├── godns/
│   ├── ...            (main)
│   └── dev/
├── gokaskad/
│   ├── install.sh     (main, 2.x)
│   ├── bin/           (ядра AWG 2.x)
│   └── dev/
│       ├── install.sh (3.3.7.15, payload внутри)
│       ├── bin/       (ядра AWG 3.1)
│       └── lib/kaskad/ (Python-код панели)
├── gowarp/            (только main)
└── goamnezia/
    ├── ...            (main)
    └── dev/
~~~

### Ключевая особенность gokaskad

Python-код панели **встроен в `install.sh` как base64-payload** (в обеих ветках: dev и main). При обновлении gokaskad новый `install.sh` распаковывает payload в `/opt/kaskad/lib/<sha12>/` и переключает `current`.

**Если меняете `lib/kaskad/**` — обязательно:**
~~~
cd gokaskad/dev
python3 tools/build_payload.py --script install.sh --lib lib
python3 tools/build_payload.py --check --script install.sh --lib lib
bash -n install.sh
~~~

---

## 4.5. Аудит всех продуктов на GitHub-ключи (2026-11-02)

Проверены все 6 продуктов в `_go-all-check/`: govless, gotelegram, godns, gokaskad, gowarp, goamnezia (main + dev где есть).

| Продукт | main | dev | Что исправлено |
|---|---|---|---|
| govless | ✅ | — | чисто |
| gotelegram | ✅ | ⚠️→✅ `59128de` | убрано жёсткое `GOTELEGRAM_PAT`; `auth_header` с пустым PAT не шлёт заголовок |
| godns | ✅ | ⚠️→✅ `6e1fc25` | только текст ошибки и шапка (не критично, но исправлено) |
| gokaskad | ✅ `cba4f60` | ✅ `e3b926d` | полный набор (needs_key/requirements/fetch_core/ghkey) |
| gowarp | ✅ | — | чисто |
| goamnezia | ✅ | ⚠️→✅ `59128de` | `self_update` без PAT, `_site_ensure_catalog` анонимно, `github_curl` guard |

**Итог:** все продукты (main + dev) работают без GitHub-ключа. PAT/токен принимается только как опция для закрытого форка или обхода rate limit.

## 4.6. Обновление версий из оригинала (2026-11-04)

Подтянуты новые версии из `anten-ka`:

| Продукт | Было | Стало |
|---|---|---|
| goInstaller | 1.0.12 | **1.2.6** |
| gotelegram main | 2.10.50 | **2.10.61** |
| gotelegram dev | 2.10.50 | **2.10.61** |
| gokaskad dev | 3.3.7.15 | **3.3.7.16** |
| gokaskad main | 2.13.2 | 2.13.2 (без изменений) |

**Наши фиксы перенесены на новые версии:**
- goInstaller 1.2.6: `prod_entry`/`prod_dir` ref-aware, `prod_refs` статический, `--key` без аргумента → «Ключ не нужен», `prod_repo` → potap1978/go-all
- gokaskad dev 3.3.7.16: полный набор AWG-фиксов (`k3_awg_bin_url`, `egress_awg_fetch` dev→main + аноним, `needs_key=False`, `requirements` без no_key, `ghkey` potap1978/go-all + `(dev,main)` + `core_path`)
- gotelegram 2.10.61: PAT без ключа (main+dev)

**Payload gokaskad/dev:** sha256 `a553feaa75a0`, 719 файлов.

**Осталось `anten-ka` в goInstaller (19):** все — не наш репозиторий:
- `GOVLESS_LITE_REPO="anten-ka/govless-lite-version"` — отдельный репо бесплатной Lite-версии
- Boosty-ссылки, тексты про «anten-ka club», благодарность автору, копирайт

## 5. Установка на сервере (проверено, работает)

**Сервер:** 87.58.220.138, root. SSH с моей машины **не проходит** — сервер зависает после баннера (видимо fail2ban).

**Обновление gokaskad:**
~~~
gokaskad          # → меню 11 (обновление)
readlink /opt/kaskad/lib/current    # должно быть 28ebe7ca29c9
systemctl restart kaskad-panel
~~~

**Итог:** кнопка «Установить» в панели для AmneziaWG 1.5 / 2.0 / 3.0 / 3.1 работает **без ключа** — и для dev (3.x, payload `28ebe7ca29c9`), и для main (2.x, payload `2497f86fd9e3`).

---

## 6. Рабочие пути

| Путь | Назначение |
|---|---|
| `C:\DeepSeek\work` | workspace |
| `_go-all-check/` | git-клон potap1978/go-all |
| `_go-all-check/gokaskad/dev/` | dev-копия kaskad (7 MB install.sh + payload) |
| `_go-all-check/gokaskad/dev/tools/build_payload.py` | пересборка payload |
| `orig/` | скачанные tarball'ы anten-ka |
| `.secrets/` | токены, curl-конфиги, askpass |
| `C:\Ai\Go-All_promt\Go-All_CONTEXT_TRANSFER_2.md` | целевая копия |

---

## 7. Особенности dubridge (грабли)

- **`edit_file` не работает >256 KB** → Python-скрипт через `write_file` + `run_command python`.
- **`read_file` обрезает на 256 KB** → большие файлы через Python (`open(P,'rb').read()`).
- **Python в cmd.exe: UnicodeEncodeError** при печати русского → писать результат в UTF-8-файл, читать через `read_file`.
- **cmd.exe ломает Python-однострочники** с кавычками → писать `.py`-файл.
- **`git commit -m` с многострочным текстом** ломается → `-F <файл>` с абсолютным путём `C:/DeepSeek/work/...`.
- **`git push` требует `-c credential.helper=`** (иначе GCM перехватывает): `git -C _go-all-check -c credential.helper= push origin main`.
- **CRLF!** `core.autocrlf=true` → в рабочей копии CRLF, `bash -n` падает. Перед проверкой — конвертировать в LF (`d.replace(b'\r\n', b'\n')`).
- **`build_payload.py` требует LF** в install.sh — иначе маркеры `# >>> K3_PAYLOAD` не находятся.
- **В `tool_call` нельзя тройные бэктики** в JSON-строке → использовать `~~~`.
- **Лимит 30 раундов** на сессию dubridge — счётчик накопительный, не сбрасывается между «продолжай». При исчерпании — новая сессия или увеличить `DUB_MAX_REPEAT_CALLS`.

---

## 8. Git-настройки в `_go-all-check`

~~~
core.autocrlf = true
core.askPass = C:/DeepSeek/work/.secrets/askpass.cmd
user.name = potap1978
user.email = potap1978@users.noreply.github.com
~~~

В `~/.gitconfig` есть глобальный `credential.helper=manager` — он перехватывает. Обход: `git -c credential.helper=` при push.

---

## 9. Что осталось / на будущее

- **Токены A и B** — отозвать в GitHub (уже засветились).
- **SSH на сервер** — если понадобится, проверить fail2ban: `fail2ban-client status sshd`.
- **Ветки k3/test/rc1** — сознательно не переносили (установщик их не предлагает).
- **Временные файлы** в workspace (`.probe_*.py`, `.tree_*.json`, `orig/` и т.д.) — можно почистить, но не обязательно.

---

## 10. Как продолжить в новом чате

1. Прочитать этот файл.
2. Открыть dubridge с `C:\DeepSeek\work`.
3. Проверить: `git -C _go-all-check log --oneline -3` → HEAD должен быть `e3b926d` или новее.
4. Если меняете `lib/kaskad/**` — не забыть `build_payload.py` (см. §4).
5. Если меняете `install.sh` (bash) — перевести в LF перед `build_payload.py`.

*Финальная версия. Работа завершена.*
