# Совместимость с соседями (goKaskad pro 3.x / K-3)

`goKaskad pro` (ветка `dev`, линейка 3.x / K-3) проверяет занятость портов перед привязкой, строго различает `tcp` и `udp`, не останавливает и не убивает чужие процессы и не перезаписывает конфигурации соседей серии (`goVLESS pro`, `goTelegram pro`, `goDNS pro`, `goWARP pro`, `goAmnezia pro`).

## Таблица портов

Три уровня по правилам `goInstaller`:
- `must` (обязателен) — без этого порта продукт не встанет;
- `soft` (замечание) — есть запасной вариант или компонент выключен по умолчанию, но предупредить оператора нужно;
- `info` (к сведению) — порт занимается только при включении соответствующей функции в меню, веб-панели или через `kaskadctl`.

| Протокол | Адрес привязки и порт | Уровень | Служба / компонент | Поведение при занятости и примечания |
|---|---|---|---|---|
| `tcp` | `127.0.0.1:10808` | `soft` | `kaskad-egress.service` (xray) | Локальный SOCKS5-прокси «Прокси для API Telegram» (выключен по умолчанию; делит порт по умолчанию с `goVLESS pro` egress). |
| `tcp` | `127.0.0.1:10851` | `soft` | `kaskad-egress.service` (xray) | Внутренний API xray балансировщика «Прокси для API Telegram» (выключен по умолчанию). |
| `tcp` | `127.0.0.1:1980` | `info` | `kaskad-panel.service` | Веб-панель администрирования и локальный HTTP MCP (`http://127.0.0.1:1980/api/v1/mcp`). При открытии панели наружу выбирается свободный HTTPS-порт. |
| `tcp` | `0.0.0.0:443`, `[::]:443` | `info` | `kaskad-gw-xray.service` / `nginx` (`sites-enabled/kaskad`) / `kaskad-gw-sni.service` | Вход VLESS шлюза (Reality / TLS) и сайт-маска на домене (если включить). Если `443/tcp` занят соседом (`goVLESS pro`, `goTelegram pro`, `goAmnezia pro`), VLESS шлюза автоматически уходит на `8443/tcp`, а сайт на `443/tcp` не встаёт без освобождения порта. |
| `tcp` | `0.0.0.0:8443`, `[::]:8443` | `info` | `kaskad-gw-xray.service` / `nginx` | Запасной порт VLESS шлюза при занятом `443/tcp` (или внутренний порт сайта-маски за SNI-маршрутизатором). |
| `tcp` | `0.0.0.0:80`, `[::]:80` | `info` | `nginx` (`sites-enabled/kaskad`, `sites-enabled/kaskad-acme`) | HTTP-01 проверка Let's Encrypt (доменный сертификат или IP-сертификат быстрой настройки) и редирект на HTTPS. |
| `udp` | `0.0.0.0:443`, `[::]:443` | `info` | `kaskad-gw-xray.service` / Hysteria2 | Вход Hysteria2 шлюза по умолчанию (если включить). Пересекается с `goAmnezia pro` в режиме `pro` (`443/udp`); при занятости выбирает `8443/udp` или другой свободный UDP-порт (при включённом port-hopping — проверенный диапазон UDP-портов). |
| `udp` | `0.0.0.0:8443`, `[::]:8443` | `info` | `kaskad-gw-xray.service` / Hysteria2 | Запасной порт Hysteria2 шлюза, когда `443/udp` занят. |
| `tcp` | `127.0.0.1:13090` | `info` | `kaskad-gw-tt.service` | Локальный вход и SOCKS-мост TrustTunnel за `nginx` (если включить; также `127.0.0.1:13090/udp` на loopback). |
| `tcp` | `127.0.0.1:10854` | `info` | `kaskad-gw-xray.service` | Внутренний StatsService API xray шлюза (если шлюз включён). |
| `udp` | `127.0.0.1:10853` | `info` | `kaskad-dns.service` | Локальный DNS-резолвер шлюза для xray (плюс `127.0.0.1:10855/udp`, если шлюз включён). |
| `udp` | `0.0.0.0:51820`, `[::]:51820` | `info` | WireGuard (`kgw*`) | Вход WireGuard шлюза по умолчанию (если включить; при занятости выбирает другой свободный UDP-порт). |
| `udp` | случайный свободный порт | `info` | AmneziaWG (`kawg*`) | Вход AmneziaWG 1.5 / 2.0 / 3.1 шлюза — выбирается из свободных проверенных UDP-портов и записывается в `state.json`. |
| `tcp`, `udp` | `0.0.0.0:4443`, `[::]:4443` | `info` | `ocserv` | Вход OpenConnect (Cisco AnyConnect) по умолчанию (если включить; при занятости — другой свободный порт). |
| `udp` | `0.0.0.0:1194`, `[::]:1194` | `info` | `openvpn` | Вход OpenVPN по умолчанию (если включить; при занятости — другой свободный порт). |
| `tcp`, `udp` | `0.0.0.0:1080`, `[::]:1080` | `info` | `kaskad-gw-xray.service` | Вход SOCKS5 шлюза по умолчанию (если включить; при занятости — другой свободный порт). |
| `tcp` | `0.0.0.0:4433`, `[::]:4433` | `info` | `accel-ppp` | Вход SSTP по умолчанию (если включить; при занятости — другой свободный порт). |
| `udp` | `0.0.0.0:500`, `0.0.0.0:4500` | `info` | `strongswan` | Постоянные порты IKEv2 и L2TP/IPsec (только если включить соответствующие протоколы). |
| `udp` | `0.0.0.0:1701` | `info` | `accel-ppp` / `xl2tpd` | Постоянный порт L2TP (только если включить L2TP). |
| `tcp` | `0.0.0.0:1723` | `info` | `accel-ppp` | Постоянный порт PPTP (только если включить PPTP). |
| `udp`, `tcp` | `10.77.0.1:5354..5395`, `10.77.0.1:15354..25395` | `info` | `kaskad-dns.service`, `kaskad-gw-encrypted-dns.service` | Внутренний DNS и DoH/DoT внутри туннельной подсети шлюза (`kgw0`), наружу и на `127.0.0.1` не выставляются. |

## Пробросы DNAT (классический каскад)

- При самой установке `goKaskad pro` ни одного публичного порта не перехватывает (`must`-портов нет).
- При добавлении проброса (`kaskadctl fwd add`, веб-панель, SSH-меню, Telegram-бот) порт проверяется по протоколу (`tcp` отдельно от `udp`): учитываются локальные сокеты (`ss`), правила соседей и пробросы контейнеров Docker (включая `amnezia-awg*` при `userland-proxy: false`). Занятый соседом порт отклоняется с кодом конфликта (`CONFLICT = 3`) без остановки чужой службы.
- Правила `nftables` изолированы в собственных таблицах `table ip kaskad` и `table ip6 kaskad6` (на старом движке `iptables` — строго с метками `--comment kaskad:<port>:<proto>` и `--comment kaskad:masq`). Правила `DOCKER`, `UFW` и соседних продуктов не затираются.

## Признаки установки, пути и интеграция с `goInstaller`

- **Признак установки:** исполняемый `/usr/local/bin/gokaskad` (и `/opt/kaskad/bin/kaskadctl` для ядра 3.x), версия в начале `/usr/local/bin/gokaskad` (`KASKAD_VERSION="3.x.y"`).
- **Источник установки:** `/etc/kaskad/.install-source` (`branch=...`, `sha=...`, `repo=anten-ka/kaskad-pro`) и `KASKAD_COMMIT` / `KASKAD_BRANCH` в `/etc/kaskad/config`.
- **Безголовое обновление:** `kaskadctl update run --yes --json --expect-version <ver> [--branch <branch>]`.
- **Описание MCP для федерации `goinstall-mcp`:** `/etc/go-mcp.d/gokaskad.json` (`0644`, без секретов; `owner: "gokaskad"`, `stdio_bin: "/usr/local/bin/kaskad-mcp"`, `http_url: "http://127.0.0.1:1980/api/v1/mcp"`), удаляется при полном удалении продукта.
- **Свои файлы в `nginx`:** `/etc/nginx/sites-available/kaskad` (`sites-enabled/kaskad`) и `/etc/nginx/sites-available/kaskad-acme` (`sites-enabled/kaskad-acme`); конфиги соседей (`govless`, `gotelegram`, `goamnezia`, `godns`) не изменяются.
