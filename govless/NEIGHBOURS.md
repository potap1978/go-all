# Соседи по серверу (`goVLESS pro` v1.5.10)

Этот файл описывает сетевые порты, режимы работы, системные службы и правила сосуществования `goVLESS pro` с остальными продуктами серии (`goInstaller`, `goTelegram pro`, `goDNS pro`, `goKaskad pro`, `goWARP pro`, `goAmnezia pro`).

## 1. Режимы работы

У `goVLESS pro` два режима (записываются в `/opt/govless/config.json` в поле `"mode"`):

| Идентификатор | Протокол и маскировка | Что слушает снаружи |
|---|---|---|
| `pro` | VLESS + TLS со своим доменом, сертификатом Let's Encrypt и сайтом-маскировкой на `nginx` | `443/tcp` (`xray`), `80/tcp` (`nginx`), `<panel_port>/tcp` (`x-ui`), `<sub_port>/tcp` (`x-ui`) |
| `lite` | VLESS + Reality без своего домена (маскировка под внешний сайт с TLS 1.3 + H2) | `443/tcp` (`xray`), `<panel_port>/tcp` (`x-ui`), `<sub_port>/tcp` (`x-ui`); `80/tcp` — см. раздел 3 |

## 2. Таблица портов (три уровня `goInstaller`)

Уровни соответствуют контракту `goInstaller`:
- **`must` (обязателен)** — без этого порта продукт не встанет или сломает соседа.
- **`soft` (замечание)** — есть запасной вариант либо порт нужен необязательной подсистеме.
- **`info` (к сведению)** — порт станет занят или выбирается автоматически из свободного диапазона.

| Протокол | Порт | Привязка | Режим | Уровень | Роль (`/etc/go-ports.d/govless.json`) | Служба / процесс | Назначение и поведение при занятости |
|---|---:|---|---|---|---|---|---|
| `tcp` | `443` | `0.0.0.0`, `[::]` (public) | `pro`, `lite` | **`must`** | `vless` | `x-ui.service` (`xray`) | Основной VLESS inbound. На чистой установке `detect_443_conflict` отказывает при чужом TCP-слушателе; на шаге 8 запрашивает подтверждение перед `kill_port 443` (трогает **только TCP**, не затрагивая `goAmnezia pro` на `443/udp`). |
| `tcp` | `80` | `0.0.0.0`, `[::]` (public) | `pro` | **`must`** | `acme` | `nginx.service` | Сайт-маскировка (fallback из `xray:443`) и HTTP-01 проверка `certbot` (`/var/www/certbot`). |
| `tcp` | `80` | `0.0.0.0`, `[::]` (public) | `lite` (интерактивный) | **`soft`** | — | `acme.sh` (временно) | В интерактивном `lite` `nginx` на `80/tcp` не держится (`teardown_lite_nginx`). Порт кратковременно занимает `acme.sh` standalone для выпуска/продления ~6-дневного IP-сертификата панели; если `:80` занят соседом — панель откатывается на самоподписанный `CN=goVLESS-panel`. |
| `tcp` | `80` | `0.0.0.0`, `[::]` (public) | `lite` (`key-install`) | **`must`** | `site` | `nginx.service` | При автоматической установке по ключу (`--action=key-install`, контракт `К11.1` `goKaskad pro` и `goInstaller` `go-installer.sh:21677`) поднимается `nginx`-заглушка (`setup_lite_nginx`). См. раздел 3. |
| `tcp` | `<panel_port>` (`10000..65000`) | `0.0.0.0`, `[::]` или `127.0.0.1` | `pro`, `lite` | **`info`** (`must` в `key-install`) | `panel` | `x-ui.service` (`x-ui`) | Веб-панель 3X-UI. Выбирается случайно из `10000..65000` с проверкой `check_port` и исключением `10808`, `10851`, `62789`; пишется в `/etc/x-ui/x-ui.db` (`webPort`), `/root/.govless_credentials` и `/etc/go-ports.d/govless.json`. В `key-install` берётся из задания (`panel_port`). |
| `tcp` | `<sub_port>` (`20000..65000`) | `0.0.0.0`, `[::]` или `127.0.0.1` | `pro`, `lite` | **`info`** (`must` в `key-install`) | `sub` | `x-ui.service` (`x-ui`) | Сервер подписок 3X-UI. Выбирается случайно из `20000..65000` с проверкой `check_port` и исключением `<panel_port>`, `443`, `62789`; пишется в `/opt/govless/config.json` (`sub_port`), `/etc/x-ui/x-ui.db` (`subPort`) и `/etc/go-ports.d/govless.json`. |
| `tcp` | `62789` | `127.0.0.1` (loopback) | `pro`, `lite` | **`info`** (`must` в `key-install`) | `api` | `x-ui.service` (`xray`) | Внутренний API `xray` панели 3X-UI. В `key-install` (`cmd_xraytpl`) жёстко привязывается к `127.0.0.1:62789`, а метрики `127.0.0.1:11111` отключаются (`Н-3`). |
| `tcp` | `8443` | `127.0.0.1` (loopback) | `pro`, `lite` | **`soft`** | `webapp` | `webapp-frontend.service` | Веб-приложение Telegram Mini App (не ставится при `key-install` с `GOVLESS_PHASEA_CTL_ONLY=1`). В режиме `pro` у `goTelegram pro` порт `127.0.0.1:8443` занят его `nginx`-маской (оба продукта также конкурируют за `443/tcp`). |
| `tcp` | `10808` | `127.0.0.1` (loopback) | `pro`, `lite` (опц.) | **`soft`** | `egress-socks` | `govless-egress.service` | Локальный SOCKS5-прокси для исходящего трафика Telegram-бота к `api.telegram.org` (включается вручную). Совпадает с опциональным прокси Telegram API у `goKaskad pro`. |
| `tcp` | `10851` | `127.0.0.1` (loopback) | `pro`, `lite` (опц.) | **`soft`** | `egress-api` | `govless-egress.service` | Локальный `xray` API балансировщика/observatory прокси для API Telegram (включается вместе с `10808/tcp`). Совпадает с `10851/tcp` у `goKaskad pro`. |
| `tcp` | `18181` | `127.0.0.1` (loopback) | `lite` (опц.) | **`soft`** | — | `cloudflared-quick.service` | Метрики `cloudflared` Quick Tunnel для Mini App бота в интерактивном режиме `lite` (не ставится в `pro` и `key-install`). |

## 3. Намеренное различие `TCP/80` между интерактивным `lite` и `key-install` `lite` (контракт `К11.1`)

Это различие **является частью межпродуктового контракта** и не должно «выравниваться» удалением `80/tcp` из `lib/keyinstall.{sh,py}`:

1. **Интерактивная установка (`govless.sh`, v1.5.3+)**: в режиме `lite` вызывается `teardown_lite_nginx`, чтобы `goVLESS pro` не держал `80/tcp` постоянно и оставлял его свободным для соседей (например, выпуска сертификатов `goDNS pro`) и собственного кратковременного `acme.sh` standalone HTTP-01 при продлении ~6-дневного IP-сертификата панели.
2. **Установка по ключу (`--action=key-install`, выходная нода `goKaskad pro`)**: спецификация контракта v1 `К11.1` и `goInstaller` (`go-installer.sh:21677`) требуют обязательного присутствия публичного слушателя `("tcp", 80, "public")` с `role="site"` (`nginx`-заглушка `setup_lite_nginx`) и проверяют его на шаге `verify` (`lib/keyinstall.sh:736`, `lib/keyinstall.py:427`). Панель в `key-install` `lite` сразу получает самоподписанный сертификат (`GOVLESS_PANEL_CERT_SELFSIGNED=1`) без вызова `acme.sh`.

## 4. Совместимость с соседями и правила изоляции

- **TCP и UDP на порту 443 не мешают друг другу**: `goVLESS pro` слушает только `443/tcp` и совместим на одном сервере с `goAmnezia pro` (AmneziaWG в Docker-контейнерах на `443/udp`). Функция `kill_port` использует `fuser -k "${port}/tcp"`, `lsof -ti "TCP:${port}" -sTCP:LISTEN` и `ss -tlnp`, никогда не затрагивая UDP-слушатели.
- **Несовместимость по `443/tcp`**: `goVLESS pro` не может одновременно делить внешний `443/tcp` на одном IP с `goTelegram pro` в режиме `pro` (`telemt` на `443/tcp`). `goDNS pro` при обнаружении `goVLESS pro` автоматически уводит DoH с `443/tcp` на `4443/tcp` (`8453`, `9444`, `5443`, `7444`).
- **Чужие сертификаты Let's Encrypt неприкосновенны**: `_heal_certbot_webroot_renewal` в `lib/website.sh` проверяет, что домен совпадает с собственным доменом `goVLESS pro` (`/opt/govless/config.json`) и не принадлежит vhost-конфигам соседей (`godns`, `gotelegram`, `goamnezia`, `kaskad`), а перед первой правкой сохраняет резервную копию `/etc/letsencrypt/renewal/<domain>.conf.govless.bak`.
- **Признак установленного продукта (для `goInstaller` и соседей)**:
  - Бинарник панели `/usr/local/x-ui/x-ui` **и** конфиг `/opt/govless/config.json` (один пустой каталог `/opt/govless` или `/opt/govless-installer` признаком установленного продукта не является).
  - Метаданные источника кода и коммита: `/opt/govless-installer/.install-source` (`branch=<ветка>`, `sha=<40-hex>`, `repo=potap1978/go-all`) и `/opt/govless-installer/.gopack-ref`.
  - Незавершённая установка по ключу: `/var/lib/govless-keyinstall/state.json` со значением `"state": "installing"` или `"state": "rollback_failed"`.
  - Реестр занятых портов: `/etc/go-ports.d/govless.json`.

## 5. Принадлежащие `goVLESS pro` пути и systemd-юниты

- **Каталоги и файлы**: `/opt/govless-installer/`, `/opt/govless/`, `/etc/govless/`, `/var/lib/govless/`, `/var/lib/govless-keyinstall/`, `/run/govless/`, `/usr/local/bin/govless`, `/root/.govless_credentials`, `/etc/nginx/sites-available/govless`, `/etc/nginx/sites-enabled/govless`, `/etc/nginx/snippets/govless-webapp.conf`, `/etc/letsencrypt/renewal-hooks/deploy/govless-restart.sh`, `/etc/sysctl.d/99-govless-bbr.conf`, `/etc/go-ports.d/govless.json` (а также управляемая панель `/usr/local/x-ui/` и `/etc/x-ui/x-ui.db`).
- **Systemd-юниты**: `x-ui.service`, `govlessctl.service`, `govless-bot.service`, `webapp-frontend.service`, `cloudflared-quick.service`, `cloudflared-url.service`, `cloudflared-url.path`, `tunnel-health.service`, `tunnel-health.timer`, `govless-egress.service`, `govless-egress-probe.service`, `govless-egress-probe.timer`, `govless-awg-reconcile.service`, `govless-awg-reconcile.timer`, `govless-audit-prune.service`, `govless-audit-prune.timer`.
