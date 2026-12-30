# Соседи, порты и правила сосуществования — goDNS Pro v1.3.6

Это обязательство `goDNS Pro` перед остальными продуктами серии `go` и
системными службами на том же VPS. Всё перечисленное ниже проверяется
автоматически стражами `test_structure.sh` и тестами сосуществования.

---

## 1. Собственный след `goDNS Pro` (v1.3.6)

### Systemd-юниты, таймеры и файлы

| Компонент | Systemd-юниты / файлы | Примечание |
|---|---|---|
| Движок DNS (`dnsdist`) | `dnsdist.service`, drop-in `/etc/systemd/system/dnsdist.service.d/godns.conf` | Собственный журнал `/var/log/godns/dnsdist.log`, `journald.conf.d` не трогается |
| Zero-MITM SNI Proxy (`:443`) | `godns-sni.service`, `/opt/godns/sni/`, `/etc/godns/sni-config.json`, `/etc/godns/sni-domains.list`, `/run/godns-sni/` | Выключен по умолчанию; работает только при DoH на `:443` |
| Веб-панель и Quick-Setup | `godns-web.service`, `/opt/godns/web/`, `/etc/godns/webui/` | HTTPS `:9445` + loopback `:8642` (SSH-туннель) |
| Telegram-бот управления | `godns-bot.service`, `godns-botd.service`, `/opt/godns/bot/` | Привилегированный демон по UNIX-сокету, бот под отдельным пользователем |
| Автопродление IP-TLS | `godns-ipcert.timer`, `godns-ipcert.service`, `/etc/godns/tls/ip/current/` | Let's Encrypt short-lived IP-сертификат (~6 дней), тик каждые 12 ч |
| Автообновление фильтров | `godns-filters-sync.timer`, `godns-filters-sync.service`, `/var/lib/godns/filters/` | Блокировка рекламы/трекеров (`RPZ`/`dnsdist`) |
| Статистика, бэкапы, логи | `godns-stats.timer`, `godns-backup.timer`, `godns-logrotate.timer`, `godns-log-sweep.timer`, `godns-cert-reload.path` | Полностью аддитивные, снимаются при удалении `goDNS Pro` |
| ACME HTTP-01 при занятом `:80` | `/etc/nginx/conf.d/godns-acme.conf` | Аддитивный vhost только на выделенном `IP2:80` (IPv4-only), если `0.0.0.0:80` занят `nginx` соседа |
| Интеграция Cloudflare WARP | `/etc/rsyslog.d/99-godns-warp-silence.conf`, `/etc/apt/keyrings/godns-cloudflare-warp.gpg`, `/etc/apt/sources.list.d/godns-cloudflare-warp.list` | Сосуществует с `goWARP PRO` (`/etc/warp-manager/config`, `/usr/local/bin/gowarp`), не перезаписывает чужую регистрацию |

### Таблица портов `goDNS Pro` (уровни `goInstaller`)

| Протокол | Порт | Привязка | Уровень | Назначение и запасные варианты |
|---|---|---|---|---|
| `tcp` | `443` | `bind_ip` (или свободный `IP2` на 2+ IP VPS) | `info` | DoH и опциональный **Zero-MITM SNI Proxy** (`godns-sni.service`). На VPS с 2+ публичными IPv4 берёт чистый `IP2:443` даже если `IP1:443` занят соседом; на 1 IP с занятым `:443` уходит на `4443` |
| `tcp` | `4443` | `bind_ip` / `*` | `soft` | DoH-порт по умолчанию, когда `:443` занят (далее `8444`, `9444`, `5443`, `7444`, `8453`; порт `8444` пропускается при наличии `goVLESS`/`goTelegram`) |
| `tcp` | `853` | `bind_ip` / `*` | `soft` | DoT (выключен по умолчанию; запасные `8853`, `9853`, `1853`) |
| `tcp` | `9445` | `webui_bind_ip` / `*` | `soft` | HTTPS веб-панель `godns-web.service` (кандидаты `9446`, `9447`, `8446`, `8447`, `8448`, `8449`) |
| `tcp` | `8642` | `127.0.0.1` | `info` | Loopback HTTP веб-панели для SSH-туннеля (кандидаты `8643–8646`) |
| `tcp` | `10443` | `127.0.0.1` | `info` | Loopback внутренний DoH (`godns-sni.service` → `dnsdist` с PROXY protocol v2, только при включённом SNI Proxy) |
| `tcp` | `5199` | `127.0.0.1` | `must` | Loopback управляющая консоль `dnsdist` |
| `tcp`/`udp` | `53` | `127.0.0.1` (или `127.0.0.2`) | `info` | **Только loopback** (`plain_listen`). Снаружи `:53` никогда не открывается. Используется локальными VPN-соседями (`3X-UI`/`goVLESS`, `goAmnezia Pro`, `goKaskad K-3`) для единой фильтрации и SNI Proxy; при занятости `127.0.0.1:53` переходит на `127.0.0.2:53` |
| `tcp` | `80` | `bind_ip` | `info` | Нужен **только** во время выпуска/продления собственного доменного или IP-сертификата (адресный standalone на `IP2:80` либо аддитивный `/etc/nginx/conf.d/godns-acme.conf` при активном `nginx` на `0.0.0.0:80`) |
| `tcp` | `40000` | `127.0.0.1` | `info` | Loopback SOCKS5-шлюз Cloudflare WARP (`warp-svc`, разделяемый с `goWARP PRO`; при наличии `/etc/warp-manager/config` подхватывает его `SOCKS_PORT`) |

---

## 2. Матрица 6 соседей серии `go` (1 IP против 2+ IP)

| Сосед | Каталоги и юниты | Файлы `nginx` | На 1 IP (общий адрес) | На 2+ IP (`IP1` сосед, `IP2` goDNS) |
|---|---|---|---|---|
| **goVLESS** (`Pro` / `Lite`) | `/opt/govless*`, `/etc/x-ui`, `x-ui`, `xray` | `sites-enabled/govless*` | `xray` держит `:443` (Pro убивает чужой `:443` через `fuser -k`). `goDNS` берёт DoH `:4443` + DoT `:853`, читает сертификат соседа read-only. Xray может ходить в локальный DNS `127.0.0.1:53`. | Привяжите `goVLESS` к `IP1:443` → `goDNS` встаёт на чистый `IP2:443` с DoH + **SNI Proxy** и своим IP/доменным TLS (на `IP2:80` через `godns-acme.conf` при `nginx` на `0.0.0.0:80`). **Порядок установки:** сначала `goVLESS Pro`, затем `goDNS Pro`. |
| **goTelegram** (`Pro` / `Lite`) | `/opt/gotelegram*`, `/etc/telemt`, `telemt`, `gotelegram-*` | `sites-enabled/gotelegram*`, `stream-conf.d/gotelegram-web-front.conf` | В `Pro` `telemt` держит `:443` + `:80`. `goDNS` уходит на DoH `:4443` + DoT `:853` и переиспользует сертификат соседа read-only; в `Lite` возможен чистый `:443`, если `telemt` на другом порту. | `goTelegram` на `IP1:443`, `goDNS` на `IP2:443` (+ SNI Proxy). Файлы `stream-conf.d` и `sites-enabled/gotelegram*` не трогаются. |
| **goAmnezia Pro** (`Pro` / `Lite`) | `/opt/goamnezia*`, `goamnezia-*`, `awg-quick@*`, Docker `amnezia-awg*` | `sites-enabled/goamnezia*` | В `Pro` `nginx` занимает TCP `:443`/`:80`, AmneziaWG — UDP `:443`. В `Lite` TCP `:443` свободен — `goDNS` берёт `:443` + SNI Proxy. Сертификат `/opt/goamnezia/tls/site.{crt,key}` доступен read-only. | `goAmnezia Pro` на `IP1` (TCP/UDP `:443`), `goDNS` на `IP2:443` (+ SNI Proxy). Клиентам Amnezia можно выдать локальный резолвер `127.0.0.1:53`. |
| **goKaskad** (`2.x` & `K-3 3.x`) | `/opt/kaskad*`, `/opt/gokaskad*`, `/etc/kaskad`, `kaskad*`, `gokaskad*`, `ocserv` | `sites-enabled/kaskad*` | `goDNS` читает read-only `/etc/kaskad/panel/config.json` (обход случайного порта `30000–60999`), `state.json` и `/etc/kaskad/site/tls/current/`. Порты DNAT каскада не должны пересекаться с портами `goDNS`. | `goKaskad K-3` на `IP1`, `goDNS` на `IP2:443` (+ SNI Proxy и адресный выпуск TLS на `IP2:80`). Узел K-3 может использовать `127.0.0.1:53` как локальный резолвер. |
| **goWARP PRO** | `/etc/warp-manager`, `/usr/local/bin/gowarp`, `warp-svc`, `warp-bot`, `wireproxy`, `gowarp-*` | — | **Синергия в 1 клик:** `goDNS` читает `/etc/warp-manager/config` построчно (read-only, без `source`), подхватывает `SOCKS_PORT` (по умолчанию `40000`), никогда не перезаписывает регистрацию WARP и подключает шлюз как выход `exit_mode=warp` для SNI Proxy. | То же самое на 2+ IP; WARP работает строго в `mode proxy` (loopback SOCKS5, таблица маршрутизации хоста и SSH не затрагиваются). |
| **goCDN** | `/opt/gocdn`, `/root/goCDN`, `gocdn-*` (8 юнитов) | `conf.d/gocdn-dumplog.conf`, `conf.d/gocdn-ws.conf` | `goDNS` обнаруживает домены/сертификаты `goCDN` read-only и никогда не трогает чужие файлы в `/etc/nginx/conf.d/`. | На 2+ IP `goDNS` добавляет только собственный `/etc/nginx/conf.d/godns-acme.conf` с `listen <IP2>:80;` (IPv4-only, без `[::]:80`), не мешая `goCDN`. |

> **Примечание о случайных портах:** панели 3X-UI, sub-серверы и `goKaskad K-3`
> выбирают случайные порты при установке — `goDNS Pro` всегда проверяет
> актуальных слушателей через `ss` и `lib/ipmap.py` перед выбором любого порта.

---

## 3. Синергия локального DNS (`127.0.0.1:53`) и WARP (`127.0.0.1:40000`)

- **Локальный DNS для VPN:** `dnsdist` слушает loopback `plain_listen`
  (`127.0.0.1:53` или `127.0.0.2:53`). Локальные `goVLESS / 3X-UI`,
  `goAmnezia Pro` и `goKaskad K-3` могут отправлять DNS-запросы в этот адрес
  и получать общую фильтрацию рекламы и единый Zero-MITM SNI Proxy без
  открытия `:53` наружу.
- **Zero-MITM SNI Proxy + Cloudflare WARP:** `godns-sni.service` принимает TLS
  ClientHello на `:443`, отправляет DoH-запросы на `127.0.0.1:10443` с PROXY
  protocol v2 (сохраняя реальный IP клиента в логах и ACL), а трафик выбранных
  пресетов (Gemini, OpenAI, Claude, Dev AI, Media) может выпускать напрямую
  (`direct`), через `127.0.0.1:40000` (`warp`) или произвольный SOCKS5 с
  опциональной аутентификацией (`socks5_user`/`socks5_pass`).

---

## 4. Безусловные запреты

- Запрещено писать в `/etc/letsencrypt/renewal/*.conf` и вызывать `acme.sh --install-cert`.
- Запрещено править чужие `sites-available/*`, `sites-enabled/*`, `stream-conf.d/*` и удалять чужие файлы в `/etc/nginx/conf.d/`.
- Запрещено убивать чужих слушателей на `:443` или `:80` без явного согласия оператора; `goDNS Pro` переезжает на свободный IP или запасной порт.
- Запрещено писать файлы в `/etc/systemd/journald.conf.d/`: журнал `dnsdist` изолирован в `/var/log/godns/dnsdist.log`.
- Запрещено фильтровать `crontab` по подстроке без маркера `# goDNS`.
- Запрещено переключать `warp-cli` в полнотуннельный режим (только `mode proxy` с жёсткой проверкой до `connect`).
- Запрещено создавать юниты, таймеры, конфиги `nginx`/`logrotate`/`tmpfiles`/`apt`/`rsyslog` без префикса `godns`.

Все правила имён и границ проверяются автоматически в `test_structure.sh`.
