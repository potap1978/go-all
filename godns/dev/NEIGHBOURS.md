# Соседи, порты и правила сосуществования — goDNS pro v1.3.14

Это обязательство `goDNS pro` перед остальными продуктами серии `go` и
системными службами на том же VPS. Всё перечисленное ниже проверяется
автоматически стражами `test_structure.sh` и тестами сосуществования.

---

## 1. Собственный след `goDNS pro` (v1.3.14)

### Systemd-юниты, таймеры и файлы

| Компонент | Systemd-юниты / файлы | Примечание |
|---|---|---|
| Движок DNS (`dnsdist`) | `dnsdist.service`, drop-in `/etc/systemd/system/dnsdist.service.d/10-godns.conf` | Собственный журнал `/var/log/godns/dnsdist.log`, `journald.conf.d` не трогается |
| Zero-MITM SNI Proxy (`:443`) | `godns-sni.service`, `/opt/godns/sni/`, `/etc/godns/sni-config.json`, `/etc/godns/sni-domains.list`, `/run/godns-sni/` | Выключен по умолчанию; работает только при DoH на `:443` |
| Веб-панель и Quick-Setup | `godns-web.service`, `/opt/godns/web/`, `/etc/godns/webui/` | HTTPS `:9445` + loopback `:8642` (SSH-туннель) |
| Telegram-бот управления | `godns-bot.service`, `godns-botd.service`, `/opt/godns/bot/` | Привилегированный демон по UNIX-сокету, бот под отдельным пользователем |
| Автопродление IP-TLS | `godns-ipcert.timer`, `godns-ipcert.service`, `/etc/godns/tls/ip/current/` | Let's Encrypt short-lived IP-сертификат (~6 дней), тик каждые 12 ч |
| Автообновление фильтров | `godns-filters-update.timer`, `godns-filters-update.service`, `/var/lib/godns/filters/` | Блокировка рекламы/трекеров (`RPZ`/`dnsdist`) |
| Статистика, бэкапы, логи | `godns-stats.timer`, `godns-backup.timer`, `godns-logrotate.timer`, `godns-logbudget.timer`, `godns-cert-reload.path` | Полностью аддитивные, снимаются при удалении `goDNS pro` |
| ACME HTTP-01 при занятом `:80` | `/etc/nginx/conf.d/godns-acme.conf` | Аддитивный vhost только на выделенном `IP2:80` (IPv4-only), если `0.0.0.0:80` занят `nginx` соседа |
| Интеграция Cloudflare WARP | `/etc/rsyslog.d/99-godns-warp-silence.conf`, `/etc/apt/keyrings/godns-cloudflare-warp.gpg`, `/etc/apt/sources.list.d/godns-cloudflare-warp.list` | Сосуществует с `goWARP pro` (`/etc/warp-manager/config`, `/usr/local/bin/gowarp`), не перезаписывает чужую регистрацию и не создаёт чужой `/usr/local/bin/gowarp`; для полноценного `goWARP pro` используйте `goinstall` |

### Таблица портов `goDNS pro` (уровни `goInstaller`)

| Протокол | Порт | Привязка | Уровень | Назначение и запасные варианты |
|---|---|---|---|---|
| `tcp` | `443` | `bind_ip` (или свободный `IP2` на 2+ IP VPS) | `info` | DoH и опциональный **Zero-MITM SNI Proxy** (`godns-sni.service`). На VPS с 2+ публичными IPv4 берёт чистый `IP2:443` даже если `IP1:443` занят соседом; на 1 IP с занятым `:443` уходит на `4443` |
| `tcp` | `4443` | `bind_ip` / `*` | `soft` | DoH-порт по умолчанию, когда `:443` занят (далее `8453`, `9444`, `5443`, `7444`; порт `8444` пропускается при наличии `goVLESS pro`/`goTelegram pro`) |
| `tcp` | `853` | `bind_ip` / `*` | `soft` | DoT (выключен по умолчанию; запасные `8853`, `9853`, `1853`) |
| `tcp` | `9445` | `webui_bind_ip` / `*` | `soft` | HTTPS веб-панель `godns-web.service` (кандидаты `9446`, `9447`, `8446`, `8447`, `8448`, `8449`) |
| `tcp` | `8642` | `127.0.0.1` | `info` | Loopback HTTP веб-панели для SSH-туннеля (кандидаты `8643–8646`) |
| `tcp` | `10443` | `127.0.0.1` | `info` | Loopback внутренний DoH (`godns-sni.service` → `dnsdist` с PROXY protocol v2, только при включённом SNI Proxy) |
| `tcp` | `5199` | `127.0.0.1` | `must` | Loopback управляющая консоль `dnsdist` |
| `tcp`/`udp` | `53` | `127.0.0.1` (или `127.0.0.2`) | `info` | **Только loopback** (`plain_listen`). Снаружи `:53` никогда не открывается. Используется локальными VPN-соседями (`3X-UI`/`goVLESS pro`, `goAmnezia pro`, `goKaskad pro`) для единой фильтрации и SNI Proxy; при занятости `127.0.0.1:53` переходит на `127.0.0.2:53` |
| `tcp` | `80` | `bind_ip` | `info` | Нужен **только** во время выпуска/продления собственного доменного или IP-сертификата (адресный standalone на `IP2:80` либо аддитивный `/etc/nginx/conf.d/godns-acme.conf` при активном `nginx` на `0.0.0.0:80`) |
| `tcp` | `40000` | `127.0.0.1` | `info` | Loopback SOCKS5-шлюз Cloudflare WARP (`warp-svc`, разделяемый с `goWARP pro`; при наличии `/etc/warp-manager/config` подхватывает его `SOCKS_PORT`) |

---

## 2. Матрица 6 соседей серии `go` (1 IP против 2+ IP)

| Сосед | Каталоги и юниты | Файлы `nginx` | На 1 IP (общий адрес) | На 2+ IP (`IP1` сосед, `IP2` goDNS pro) |
|---|---|---|---|---|
| **goVLESS pro** (`pro` / `lite`) | `/opt/govless*`, `/etc/x-ui`, `x-ui`, `xray` | `sites-enabled/govless*` | `xray` держит `:443` (в режиме `pro` при установке запрашивает подтверждение перед освобождением `:443`). `goDNS pro` берёт DoH `:4443` + DoT `:853`, читает сертификат соседа read-only. Xray может ходить в локальный DNS `127.0.0.1:53`. | Привяжите `goVLESS pro` к `IP1:443` → `goDNS pro` встаёт на чистый `IP2:443` с DoH + **SNI Proxy** и своим IP/доменным TLS (на `IP2:80` через `godns-acme.conf` при `nginx` на `0.0.0.0:80`). **Порядок установки:** сначала `goVLESS pro`, затем `goDNS pro`. |
| **goTelegram pro** (`pro` / `lite`) | `/opt/gotelegram*`, `/etc/telemt`, `telemt`, `gotelegram-*` | `sites-enabled/gotelegram*`, `stream-conf.d/gotelegram-web-front.conf` | В режиме `pro` `telemt` держит `:443` + `:80`. `goDNS pro` уходит на DoH `:4443` + DoT `:853` и переиспользует сертификат соседа read-only; в `lite` возможен чистый `:443`, если `telemt` на другом порту. | `goTelegram pro` на `IP1:443`, `goDNS pro` на `IP2:443` (+ SNI Proxy). Файлы `stream-conf.d` и `sites-enabled/gotelegram*` не трогаются. |
| **goAmnezia pro** (`pro` / `lite`) | `/opt/goamnezia*`, `goamnezia-*`, `awg-quick@*`, Docker `amnezia-awg*` | `sites-enabled/goamnezia*` | В режиме `pro` `nginx` занимает TCP `:443`/`:80`, AmneziaWG — UDP `:443`. В `lite` TCP `:443` свободен — `goDNS pro` берёт `:443` + SNI Proxy. Сертификат `/opt/goamnezia/tls/site.{crt,key}` доступен read-only. | `goAmnezia pro` на `IP1` (TCP/UDP `:443`), `goDNS pro` на `IP2:443` (+ SNI Proxy). Клиентам Amnezia можно выдать локальный резолвер `127.0.0.1:53`. |
| **goKaskad pro** (`2.x` & `K-3 3.x`) | `/opt/kaskad*`, `/opt/gokaskad*`, `/etc/kaskad`, `kaskad*`, `gokaskad*`, `ocserv` | `sites-enabled/kaskad*` | `goDNS pro` читает read-only `/etc/kaskad/panel/config.json` (обход случайного порта `30000–60999`), `state.json` и `/etc/kaskad/site/tls/current/`. Порты DNAT каскада не должны пересекаться с портами `goDNS pro`. | `goKaskad pro` (K-3) на `IP1`, `goDNS pro` на `IP2:443` (+ SNI Proxy и адресный выпуск TLS на `IP2:80`). Узел K-3 может использовать `127.0.0.1:53` как локальный резолвер. |
| **goWARP pro** | `/etc/warp-manager`, `/usr/local/bin/gowarp`, `warp-svc`, `warp-bot`, `wireproxy`, `gowarp-*` | — | **Синергия в 1 клик:** `goDNS pro` читает `/etc/warp-manager/config` построчно (read-only, без `source`), подхватывает `SOCKS_PORT` (по умолчанию `40000`), никогда не перезаписывает регистрацию WARP и подключает шлюз как выход `exit_mode=warp` для SNI Proxy. | То же самое на 2+ IP; WARP работает строго в `mode proxy` (loopback SOCKS5, таблица маршрутизации хоста и SSH не затрагиваются). |
| **goCDN** | `/opt/gocdn`, `/root/goCDN`, `gocdn-*` (8 юнитов) | `conf.d/gocdn-dumplog.conf`, `conf.d/gocdn-ws.conf` | `goDNS pro` обнаруживает домены/сертификаты `goCDN` read-only и никогда не трогает чужие файлы в `/etc/nginx/conf.d/`. | На 2+ IP `goDNS pro` добавляет только собственный `/etc/nginx/conf.d/godns-acme.conf` с `listen <IP2>:80;` (IPv4-only, без `[::]:80`), не мешая `goCDN`. |

> **Примечание о случайных портах:** панели 3X-UI, sub-серверы и `goKaskad pro` (K-3)
> выбирают случайные порты при установке — `goDNS pro` всегда проверяет
> актуальных слушателей через `ss` и `lib/ipmap.py` перед выбором любого порта.

---

## 3. Синергия локального DNS (`127.0.0.1:53`) и WARP (`127.0.0.1:40000`)

- **Локальный DNS для VPN:** `dnsdist` слушает loopback `plain_listen`
  (`127.0.0.1:53` или `127.0.0.2:53`). Локальные `goVLESS pro / 3X-UI`,
  `goAmnezia pro` и `goKaskad pro` могут отправлять DNS-запросы в этот адрес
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
- Запрещено убивать чужих слушателей на `:443` или `:80` без явного согласия оператора; `goDNS pro` переезжает на свободный IP или запасной порт.
- Запрещено писать файлы в `/etc/systemd/journald.conf.d/`: журнал `dnsdist` изолирован в `/var/log/godns/dnsdist.log`.
- Запрещено фильтровать `crontab` по подстроке без маркера `# goDNS`.
- Запрещено переключать `warp-cli` в полнотуннельный режим (только `mode proxy` с жёсткой проверкой до `connect`).
- Запрещено создавать юниты, таймеры, конфиги `nginx`/`logrotate`/`tmpfiles`/`apt`/`rsyslog` без префикса `godns` и ставить чужие бинарники (`/usr/local/bin/gowarp`).

Все правила имён и границ проверяются автоматически в `test_structure.sh`.
