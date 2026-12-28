# Занятое соседями — обязательство goDNS Pro

Снято с трёх живых серверов 2026-08-27. Это не рекомендация, а список того,
что goDNS Pro **не имеет права** занимать, читать на запись или переименовывать.

## Соседи, которые встречаются на одной машине

| Продукт | Каталоги | Службы | nginx |
|---|---|---|---|
| goVLESS | `/opt/govless`, `/opt/govless-installer`, `/etc/x-ui` | `x-ui` | `sites-enabled/govless*` |
| goTelegram | `/opt/gotelegram*`, `/etc/telemt` | `gotelegram-*`, `telemt` | `sites-enabled/gotelegram*`, `stream-conf.d/gotelegram-web-front.conf` |
| goAmnezia Pro | `/opt/goamnezia`, `/opt/goamnezia-admin` | `goamnezia-*`, `awg-quick@*` | `sites-enabled/goamnezia*` |
| goKaskad (2.x & 3.x) | `/opt/kaskad*`, `/opt/gokaskad*`, `/etc/kaskad` | `kaskad*`, `gokaskad*`, `ocserv` | `sites-enabled/kaskad*` |
| goWARP | `/etc/warp-manager`, `/usr/local/bin/gowarp` | `warp-svc`, `warp-bot`, `wireproxy`, `gowarp-*` | — |
| **goCDN** | `/opt/gocdn`, `/root/goCDN` | `gocdn-*` (8 шт.) | `conf.d/gocdn-dumplog.conf`, `conf.d/gocdn-ws.conf` |

**gocdn обнаружен при описи и раньше в расчёт не входил.** На сервере с goVLESS
он занимает порты и свой файл в `conf.d` — том самом каталоге, который goDNS Pro
считал безраздельно своим.

## Порты, занятые хотя бы на одном сервере

```
22 53 68 80 443 853 1984 4443 5199 8443 9090 9091 11111
38850 38997 39002 40894 62789
```

Из них наши: 4443 и 853 (DoH/DoT), 5199 (консоль dnsdist). Остальные чужие.

Панель 3X-UI и sub-сервер берут **случайные** порты при установке — статического
списка не существует, проверять надо `ss` в момент выбора, а не по этой таблице.

## Правила именования

Всё наше начинается с `godns-`: службы, таймеры, файлы в `conf.d`, каталоги
состояния, записи в журнале. Проверено, что таких имён у соседей нет.

Совпадений по смыслу не бояться: у goTelegram есть `gotelegram-stats` и
`gotelegram-logrotate`, у нас `godns-stats` и `godns-logrotate` — разные имена,
разные файлы, конфликта нет.

## Что запрещено безусловно

- Писать в `/etc/letsencrypt/renewal/*.conf` и вызывать `acme.sh --install-cert`.
- Трогать `sites-available/govless`, `sites-available/gotelegram` — они
  переписываются соседями целиком из heredoc.
- Занимать 443: у goVLESS Pro его держит xray и установка Pro **убивает** любой
  не-xray слушатель; у goTelegram Pro — telemt или SNI-диспетчер nginx.
- Удалять что-либо в `conf.d`, кроме своего файла: там живёт gocdn.
- Фильтровать crontab по подстроке — только по своему маркеру.

## Соседство на нескольких IP (`bind_ip` / `bind_ip6`) и порядок установки

- На VPS с несколькими публичными адресами (`IP1`, `IP2`, `IPv6`) goDNS Pro
  умеет привязываться строго к свободному адресу (`bind_ip = IP2`, при
  необходимости `bind_ip6`), оставляя `IP1:443` соседу (`goVLESS Pro`,
  `goTelegram Pro`, `goAmnezia Pro`, `goKaskad`).
- При выпуске собственного сертификата (доменного через `certbot standalone`
  или IP-сертификата через `lib/ipcert.py`) проверка занятости `:80` и
  слушатель ACME HTTP-01 привязываются адресно к выбранному `bind_ip` (если
  адрес локальный), поэтому `IP1:80` соседа (`goKaskad` / `goVLESS`) не мешает
  выпуску сертификата на свободном `IP2:80`.
- Для **goKaskad K-3 (`3.x`)** goDNS Pro читает `/etc/kaskad/panel/config.json`
  (чтобы обходить случайный порт панели `30000–60999`) и `state.json`
  (`gateway`, `site.domain`, `site.secondary_domain`), а при поиске готовых
  сертификатов умеет read-only подключать копию `/etc/kaskad/site/tls/current/`
  (и `/opt/goamnezia/tls/site.{crt,key}`) с наблюдением через `systemd .path`
  без записи в конфиги соседа.
- Правила UFW для конкретного IP создаются адресно (`ufw allow to <IP2> port 443 proto tcp`),
  а при удалении или смене порта снимаются только свои правила — глобальное
  `443/tcp` соседа никогда не удаляется.
- **Важно про обратный порядок установки `goVLESS Pro`**: если `goDNS Pro`
  уже поднят на `IP2:443`, а *после* него запускается первичная установка
  `goVLESS Pro`, установщик `goVLESS Pro` по умолчанию освобождает порт
  вызовом `fuser -k 443/tcp` по всей машине и поднимает `xray` на `0.0.0.0:443`.
  Рекомендуемый порядок — сначала устанавливать `goVLESS Pro` (привязав его
  вход к `IP1`), затем `goDNS Pro` на `IP2:443`; если `goVLESS Pro` ставится
  вторым — привязать вход `xray` к `IP1` (либо перевести DoH `goDNS Pro` на
  `:4443`) и выполнить `systemctl start dnsdist`.
- **Логи и `journald.conf.d`**: `systemd-journald` применяет drop-in файлы в
  `/etc/systemd/journald.conf.d/*.conf` в лексикографическом порядке имён
  (последний файл перекрывает глобальный `SystemMaxUse=`). Чтобы не делить
  общий лимит журнала с соседями и не затирать их настройки, `goDNS Pro`
  уводит поток `dnsdist` в собственный `/var/log/godns/dnsdist.log` с
  изолированным бюджетом и не пишет свои файлы в `journald.conf.d`.

## Как это проверяется

`test_structure.sh` содержит страж имён: ни один файл проекта не имеет права
создавать systemd-юнит, файл nginx или каталог с чужим префиксом.
