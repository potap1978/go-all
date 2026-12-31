# goTelegram pro

Установщик и панель управления Telegram MTProxy на ядре `telemt`. Ставит на VPS
прокси, сайт-маскировку, Telegram-бота, веб-панель, сбор статистики и бэкапы.

Снаружи сервер выглядит обычным HTTPS-сайтом, а Telegram-клиенты используют тот
же домен и порт для MTProxy. Управлять можно из SSH-меню, из Telegram-бота или
из веб-панели.

## Что входит

- ядро `telemt` с fake-TLS маскировкой;
- SSH-меню `gotelegram`;
- Lite-режим без домена и Pro-режим с доменом, сайтом и Let's Encrypt;
- каталог из 33 000+ проверенных шаблонов сайта-маскировки (свободные лицензии), выбор с поиском в SSH и боте;
- Telegram-бот: ключи, QR, экспорт, статус, трафик, логи, бэкапы, анти-DPI,
  WARP-egress, публикация панели;
- веб-панель на `127.0.0.1:1984` — через SSH-туннель или с домена по секретному
  адресу, вход по коду из бота;
- анти-DPI: пресеты ядра и внешний SYN-фикс (V3/V4);
- WARP-egress: выход к дата-центрам Telegram через Cloudflare с fail-open;
- WEB-прокси (Telegram Desktop 7.1+): MTProxy внутри обычного HTTPS с вашим доменом,
  вторая ссылка на каждый ключ тем же секретом; только Pro, ядро telemt 3.5.5+;
- бюджет логов — не более 300 МБ на компонент;
- ручные и запланированные бэкапы;
- shared-443 для совместной работы с 3x-ui/Xray.

## Установка

Под `root` на Ubuntu/Debian:

```bash
export GOTELEGRAM_PAT="YOUR_READ_ONLY_GITHUB_TOKEN"; bash <(curl -sL -H "Authorization: token $GOTELEGRAM_PAT" https://raw.githubusercontent.com/potap1978/go-all/main/gotelegram/bootstrap.sh)
```

`bootstrap.sh` скачает файлы в `/opt/gotelegram`, создаст
`/usr/local/bin/gotelegram` и откроет главное меню.

## Режимы

**Lite** работает сразу, без домена: клиент подключается к `IP:443`, прокси
имитирует TLS под чужой популярный домен.

**Pro** требует домен, указывающий на VPS. Telegram-клиенты и браузеры приходят
на один и тот же `443`: Telegram-трафик забирает `telemt`, остальное он отдаёт
на локальный `nginx`, который показывает сайт-маскировку.

## Панель

Два входа, оба ведут в одну и ту же панель.

**Через SSH-туннель** — работает всегда, не зависит ни от домена, ни от бота:

```bash
ssh -L 1984:127.0.0.1:1984 root@SERVER_IP
```

Затем откройте `http://127.0.0.1:1984/`. Токен лежит в
`/opt/gotelegram-admin/token`.

**С домена, в обычном браузере** — включается в меню: `Настройки → Панель →
Панель на домене`. nginx начинает отдавать панель по неугадываемому пути на
вашем домене; вход по коду, который приходит в Telegram-бота. Этот способ
требует привязанного бота с админами — код приходит именно туда.

Сессия живёт 15 минут, затем даётся минута на продление кодом.

## Ветки

- `main` — продакшен, из неё ставится `bootstrap.sh`;
- `dev` — рабочая ветка, сюда идут все изменения;
- `rc1` — кандидат в релиз.

Изменения попадают в `dev`, и только после проверки — в `main`.

## Проверки перед пушем

```bash
bash tests/run_static.sh
```

Прогоняет структуру меню, полноту словарей в обоих языках и модульные тесты.
Отдельно, если менялся синтаксис:

```bash
bash -n bootstrap.sh install.sh lib/*.sh
python3 -m py_compile gotelegram-bot/bot.py admin-web/server.py
node --check admin-web/static/app.js
git diff --check
```

Живые стенды (нужен установленный сервер) описаны в
[tests/README.md](tests/README.md).

## История изменений

### 2.10.68

- `admin_web_service_status` и `bot_service_status` в `install.sh` решают «не установлен» по выводу `systemctl list-unit-files --no-legend`, а не по коду возврата: при `0 unit files listed` он тоже `0`, и `not_installed` не возвращался никогда — меню не предлагало установить бота, а мини-апп и 2FA считали службы установленными.
- `logb_install_timer`: `gotelegram-logbudget.timer` взводится (`enable --now`) не только при смене файлов юнита, но и когда он выключен или остановлен.
- Снятие таймеров (`set_backup_schedule off`, `metrics_remove_timer`, `mekofix_remove`, `_warp_remove_units`, полное удаление): идущий запуск `gotelegram-backup.service`, `gotelegram-metrics.service` и `gotelegram-mekofix-tune.service` останавливается до удаления файла юнита, после `daemon-reload` — `systemctl reset-failed` по снятым юнитам, чтобы не оставались фантомы `not-found failed`.
- [NEIGHBOURS.md](NEIGHBOURS.md): список юнитов сверен с кодом — убран несуществующий `gotelegram-stats.timer`, добавлены `gotelegram-mekofix.service`, `gotelegram-mekofix-tune.{service,timer}` и `wg-quick@gtwarp.service`.

### 2.10.67

- `bootstrap.sh`: вместо симлинка `/usr/local/bin/gotelegram` атомарно создаётся исполняемая обёртка `0755` (`exec bash /opt/gotelegram/install.sh "$@"`), чтобы бесплатный MTProxy (`cp "$0" /usr/local/bin/gotelegram`) не перезаписывал `/opt/gotelegram/install.sh`; в `/opt/gotelegram/.install-source` атомарно сохраняется `sha=` установленного коммита вместе с `branch=` и `repo=`.
- Безопасный построчный разбор `/etc/os-release` (`awk`) в `install.sh`, `lib/common.sh` и `lib/warp_connector.sh` вместо `source`/`.` и устранение обхода проверки ОС на `;` в `preflight_os_gate`.
- `check_port` и `port_occupant`: точная проверка локального адреса `$4` в `ss -H -tlnp` через `awk` без `grep | head` и ложного `SIGPIPE` (`141`) под `pipefail`.
- Совместимость с соседями: добавлен [NEIGHBOURS.md](NEIGHBOURS.md); глобальные правки `/etc/systemd/journald.conf.d/99-gotelegram.conf` и `journalctl --vacuum-*` защищены при наличии соседних продуктов `go*` (`GOTELEGRAM_GLOBAL_JOURNAL=1` или явное подтверждение, собственный `logrotate` `goTelegram pro` сохраняется); `/etc/nginx/sites-enabled/default` сохраняется в `/opt/gotelegram/backup/` перед отключением и восстанавливается при удалении сайта, если порт `:80` свободен.
- Интерактивные запросы: отличие конца ввода (`EOF`, отмена с ненулевым кодом) от пустого Enter в `install.sh`, `lib/common.sh` и `lib/metrics.sh`.
- Команда установки в `README.md` переведена на `curl -K <(...)` (токен не попадает в `argv`), наименование продукта приведено к `goTelegram pro`.

## Документация

- **[NEIGHBOURS.md](NEIGHBOURS.md)** — таблица портов (`must`/`soft`/`info`), режимы `pro`/`lite`, `shared-443`, `gotelegram-web-front.conf` и сосуществование с соседями и `mtproto-proxy` v1.
- **[AUDIT.md](AUDIT.md)** — актуальное описание архитектуры и состояния.
  Начинать отсюда.
- [AUDIT_TASK.md](AUDIT_TASK.md) — задание на внешний аудит: границы, области
  проверки, что уже известно.
- [tests/README.md](tests/README.md) — что и чем проверяется.
- [tests/MENU_REVIEW.md](tests/MENU_REVIEW.md) — пошаговый обход меню по всем
  подсистемам.
- [gotelegram-bot/README.md](gotelegram-bot/README.md) — заметки по боту.
- [DOCS_HUMAN.md](DOCS_HUMAN.md), [DOCS_AI.md](DOCS_AI.md) — исторические, до
  2.6.0 и 2.7.0 соответственно. При расхождении верить коду и `AUDIT.md`.
