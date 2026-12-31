# goTelegram pro — порты, режимы и сосуществование с соседями

Актуально для `goTelegram pro` v2.10.68. Файл служит единым источником правды
по портам, режимам и правилам совместной работы с другими продуктами серии `go*`
(`goVLESS pro`, `goDNS pro`, `goKaskad pro`, `goWARP pro`, `goAmnezia pro`) и
установщиком `goInstaller`.

## Идентификация и контракт `goInstaller`

- **Каталог установки:** `/opt/gotelegram`
- **Конфиг продукта:** `/opt/gotelegram/config.json` (поле `mode`: `pro` или `lite`)
- **Признак «уже установлено»:** `[ -x /usr/local/bin/telemt ] && [ -f /opt/gotelegram/config.json ]`
- **Источник установки:** `/opt/gotelegram/.install-source` (`branch=`, `sha=` 40-hex, `repo=potap1978/go-all`)
- **CLI-команда:** `/usr/local/bin/gotelegram` — атомарная обёртка `0755` (`exec bash /opt/gotelegram/install.sh "$@"`), никогда не симлинк.
- **Системные юниты:** `telemt.service`, `gotelegram-bot.service`, `gotelegram-admin.service`, `gotelegram-stats.service`, `gotelegram-metrics.service`, `gotelegram-metrics.timer`, `gotelegram-logrotate.service`, `gotelegram-logrotate.timer`, `gotelegram-logbudget.service`, `gotelegram-logbudget.timer`, `gotelegram-backup.service`, `gotelegram-backup.timer`, `gotelegram-mekofix.service`, `gotelegram-mekofix-tune.service`, `gotelegram-mekofix-tune.timer`, `gotelegram-mekofix-v4.service`, `gotelegram-warp-egress.service`, `gotelegram-warp-watch.service`, `gotelegram-warp-watch.timer`, `wg-quick@gtwarp.service` (шаблон из `wireguard-tools`, включается вместе с WARP-egress).

## Таблица портов

Уровни критичности (как в `goInstaller`):

- **`must`** — обязательный порт: без него выбранный режим не встанет или сломает соседа.
- **`soft`** — есть запасной порт, выбор в мастере или порт нужен только при включении необязательного компонента.
- **`info`** — внутренний/ситуативный порт, который просто становится занят при активации соответствующей схемы.

Все сетевые слушатели `goTelegram pro` работают по **TCP**. Занятый TCP `443` не
конфликтует с UDP `443` (например, `goAmnezia pro` AmneziaWG).

| Порт | Протокол | Привязка | Режим `pro` | Режим `lite` | Назначение |
|---|---|---|---|---|---|
| `443` | `tcp` | `0.0.0.0:443`, `[::]:443` | **`must`** | **`soft`** | Внешний MTProxy (`telemt`); в `pro` жёстко `443` (или `nginx stream` при `shared-443` / отдельном имени WEB), в `lite` — порт по умолчанию, можно выбрать другой (`8443` и т.д.). |
| `80` | `tcp` | `0.0.0.0:80`, `[::]:80` | **`must`** | — | `nginx`: ACME HTTP-01 (`/.well-known/acme-challenge/` для Let's Encrypt) и редирект на HTTPS. |
| `8443` | `tcp` | `127.0.0.1:8443` | **`must`** | — | `nginx`: локальный сайт-маскировка за `telemt` (в `lite` не используется, если оператор сам не выбрал `8443` портом прокси). |
| `9090` | `tcp` | `127.0.0.1:9090` | **`must`** | **`must`** | `telemt`: локальные метрики Prometheus (`metrics_listen`). |
| `9091` | `tcp` | `127.0.0.1:9091` | **`must`** | **`must`** | `telemt`: локальный runtime HTTP API (`[server.api]`). |
| `1984` | `tcp` | `127.0.0.1:1984` | **`soft`** | **`soft`** | `gotelegram-admin.service`: локальная веб-панель управления (доступна по SSH-туннелю или через проксированный секретный путь в `nginx`; переопределяется `GOTELEGRAM_ADMIN_PORT`). |
| `18080` | `tcp` | `127.0.0.1:18080` | **`soft`** | — | `telemt`: внутренний слушатель WEB-транспорта (Telegram Desktop 7.1+, `telemt` >= 3.5.5, только если включён WEB; переопределяется `WEB_LISTEN_PORT`). |
| `8444` | `tcp` | `127.0.0.1:8444` | **`soft`** | — | `nginx`: внутренний HTTP decoy-vhost сайта-маскировки для WEB-транспорта (`WEB_DECOY_PORT`). `goDNS pro` 1.3.8+ избегает `8444` (использует `8453`), чтобы не пересекаться с этим портом. |
| `7443` | `tcp` | `127.0.0.1:7443` | **`info`** | **`info`** | `telemt`: внутренний слушатель за `nginx stream`, когда активен `shared-443` (`SHARED443_TELEMT_PORT`) или отдельное имя WEB (`WEB_FRONT_TELEMT_PORT`). |
| `8445` | `tcp` | `127.0.0.1:8445` | **`info`** | — | `nginx`: внутренний TLS-vhost для отдельного имени WEB (`WEB_FRONT_TLS_PORT`, файл `gotelegram-web-front.conf`). |

## Режимы работы (`pro` и `lite`)

- **`pro`** (`config.json`: `"mode": "pro"`):
  - Требует домен с A/AAAA-записью на сервер и свободные TCP `443`, `80`, `8443` (плюс loopback `9090`, `9091`).
  - Внешний `443` принимает и MTProxy, и обычный HTTPS (браузеры получают сайт-маскировку с `127.0.0.1:8443`).
  - Опционально поддерживает WEB-прокси (`18080`, `8444`, и при отдельном WEB-поддомене — `7443`, `8445`) и публикацию веб-панели (`1984`) по секретному пути на домене.
- **`lite`** (`config.json`: `"mode": "lite"`):
  - Работает без домена, без `nginx`, без `certbot` и без порта `80`.
  - Требует только порт прокси (`443` по умолчанию — `soft`, можно выбрать другой) и loopback `9090`, `9091` (плюс опционально `1984` для локальной веб-панели).

## Совместный TCP/443 (`shared-443`) и `gotelegram-web-front.conf`

Два независимых процесса не могут одновременно слушать `0.0.0.0:443`. В `goTelegram pro`
есть две схемы разводки на базе `nginx stream` (`ssl_preread`):

1. **`shared-443` (`/etc/nginx/stream-conf.d/gotelegram-shared443.conf`)** — для совместной работы с `3x-ui` / `Xray` (`goVLESS pro`) на одном TCP `443`:
   - `nginx stream` слушает `0.0.0.0:443` и маршрутизирует по SNI.
   - Домены Xray/3x-ui уходят на внутренний inbound Xray (например `127.0.0.1:9443`).
   - Весь остальной трафик уходит на `telemt` (`127.0.0.1:7443`), а обычный HTTPS-трафик домена `goTelegram pro` передаётся на сайт-маскировку (`127.0.0.1:8443`).
   - `goTelegram pro` никогда не останавливает и не переписывает конфиг `3x-ui` без явного действия оператора.
2. **Отдельное имя WEB (`/etc/nginx/stream-conf.d/gotelegram-web-front.conf`)** — для разведения обычного FakeTLS-домена и WEB-поддомена (например `www.example.com`):
   - `nginx stream` слушает `0.0.0.0:443`.
   - SNI WEB-поддомена уходит напрямую в `nginx` на `127.0.0.1:8445` (минуя главный FakeTLS-listener `telemt`), а затем в WEB-транспорт `127.0.0.1:18080` и decoy `127.0.0.1:8444`.
   - Остальной трафик уходит на `telemt` (`127.0.0.1:7443`) с `proxy_protocol`.
   - **Важно:** `gotelegram-web-front.conf` и `gotelegram-shared443.conf` взаимно исключают друг друга (оба занимают `0.0.0.0:443` в `stream`-блоке `nginx`).

## Сосуществование с `mtproto-proxy` v1 и бесплатным MTProxy

- **Контейнер `mtproto-proxy` (v1 / `mtg`):** `goTelegram pro` обнаруживает как запущенный, так и остановленный Docker-контейнер `mtproto-proxy`, предупреждает оператора перед остановкой и сохраняет прежний конфиг `/opt/gotelegram-bot/proxy.json` в `/opt/gotelegram/v1_backup_proxy.json`.
- **Бесплатный скрипт MTProxy (`potap1978/go-all`):** при каждом запуске он выполняет `cp "$0" /usr/local/bin/gotelegram`. В `goTelegram pro` команда `/usr/local/bin/gotelegram` создаётся как атомарная исполняемая обёртка (`0755`), а не симлинк на `/opt/gotelegram/install.sh` — поэтому запуск бесплатного скрипта не способен повредить `/opt/gotelegram/install.sh`, бота или веб-панель.

## Изоляция соседей

- **Общий `systemd-journald`:** при наличии установленных соседей `go*` (`goVLESS pro`, `goDNS pro`, `goKaskad pro`, `goWARP pro`, `goAmnezia pro`) `lib/logbudget.sh` не записывает глобальный `/etc/systemd/journald.conf.d/99-gotelegram.conf` и не вызывает глобальный `journalctl --vacuum-*` без `GOTELEGRAM_GLOBAL_JOURNAL=1` или явного подтверждения пользователя. Собственный `logrotate` (`/etc/logrotate.d/gotelegram`) и урезание `RUST_LOG` самого `telemt` работают всегда.
- **Сайт `nginx` по умолчанию:** перед отключением `/etc/nginx/sites-enabled/default` в режиме `pro` сохраняется резервная копия (цель симлинка или файл) в `/opt/gotelegram/backup/`. При удалении сайта / `remove_pro_mode` исходный `default` восстанавливается автоматически, только если порт `:80` свободен и никакой другой активный vhost `nginx` его не занимает.
- **WARP-egress:** при включении использует выделенный интерфейс `gtwarp` с `Table = off` и policy routing, не затрагивая интерфейс `warp` и порт `127.0.0.1:40000` продуктов `goWARP pro` и `goDNS pro`.
- **Чужие конфиги:** не модифицирует `/etc/letsencrypt/renewal/*.conf`, конфиги других сайтов в `/etc/nginx/sites-available/*` и базы данных `3x-ui`.
