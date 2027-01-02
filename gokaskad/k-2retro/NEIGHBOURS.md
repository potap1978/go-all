# Совместимость с соседями (goKaskad pro 2.x)

`goKaskad pro` (ветка `main`, линейка 2.x) управляет переадресацией портов (DNAT) через `iptables`, Telegram-ботом и мониторингом. Перед установкой проверяются ОС (`Ubuntu 22.04+` / `Debian 12+`) и архитектура (`x86_64` / `aarch64`), а перед созданием правила DNAT проверяется занятость порта по протоколу (`tcp` отдельно от `udp`) без остановки соседних служб (`goVLESS pro`, `goTelegram pro`, `goDNS pro`, `goWARP pro`, `goAmnezia pro`).

## Таблица портов

Три уровня по правилам `goInstaller`:
- `must` (обязателен) — без этого порта продукт не встанет;
- `soft` (замечание) — есть запасной вариант или компонент выключен по умолчанию, но предупредить оператора нужно;
- `info` (к сведению) — порт занимается только при выборе его оператором.

| Протокол | Адрес привязки и порт | Уровень | Служба / компонент | Поведение при занятости и примечания |
|---|---|---|---|---|
| `tcp` | `127.0.0.1:10808` | `soft` | `kaskad-egress.service` (xray) | Локальный SOCKS5-прокси «Прокси для API Telegram» (выключен по умолчанию; делит порт по умолчанию с `goVLESS pro` egress). |
| `tcp` | `127.0.0.1:10851` | `soft` | `kaskad-egress.service` (xray) | Внутренний API xray балансировщика «Прокси для API Telegram» (выключен по умолчанию). |
| `tcp` / `udp` | выбранный оператором входящий порт | `info` | `iptables` (`PREROUTING` DNAT `kaskad:<port>:<proto>`) | Выбирается оператором в меню или Telegram-боте. Перед добавлением DNAT проверяются локальные сокеты (`ss -H -lnt` / `ss -H -lnu`) и пробросы контейнеров Docker (`amnezia-awg*` и др.): занятый чужой службой порт отклоняется без остановки соседа. |

## Правила `iptables` и сосуществование с соседями

- При самой установке `goKaskad pro` не занимает ни одного публичного порта (`must`-портов нет).
- Все правила `iptables` маркируются комментариями `--comment kaskad:<port>:<proto>` и `--comment kaskad:masq`; при удалении или сбросе снимаются только правила с метками `kaskad:`, цепочки `DOCKER`, `UFW` и соседних продуктов не затрагиваются.
- Протоколы `tcp` и `udp` проверяются раздельно: занятый `443/tcp` (например, `nginx` или `xray` у `goVLESS pro` / `goTelegram pro`) не мешает переадресации `443/udp`, а занятый `443/udp` (контейнер `amnezia-awg*` у `goAmnezia pro`) не мешает `443/tcp`.

## Признаки установки и пути

- **Признак установки:** исполняемый `/usr/local/bin/gokaskad`, версия в начале файла (`KASKAD_VERSION="2.13.4"`).
- **Источник установки:** `/etc/kaskad/.install-source` (`branch=main`, `sha=...`, `repo=potap1978/go-all`) и `KASKAD_COMMIT` в `/etc/kaskad/config`.
- **Службы `systemd`:** `kaskad-bot.service`, `kaskad-monitor.service`, `kaskad-egress.service` (и таймер проб `kaskad-egress-probe.timer` с разовой службой `kaskad-egress-probe.service`, если включён «Прокси для API Telegram»). Полное удаление снимает все пять до удаления `/usr/local/bin/gokaskad` и вызывает `systemctl reset-failed`.
