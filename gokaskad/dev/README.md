# Kaskad PRO 3

**Каскадный менеджер VPN / Proxy с Telegram-ботом, мониторингом, GeoIP и live ping.**

**Не разбираетесь в серверах и терминале?** → [ИНСТРУКЦИЯ_ДЛЯ_ПОЛЬЗОВАТЕЛЯ.md](ИНСТРУКЦИЯ_ДЛЯ_ПОЛЬЗОВАТЕЛЯ.md) — пошагово простыми словами.

---

## Телефон и роутер через этот сервер (меню 17)

С версии 3.1.0 к серверу можно подключить телефон, компьютер или роутер: они выйдут в интернет через ваш
зарубежный VPN (или прямо с адреса сервера — тогда заблокированное в России не откроется).

1. После первой установки Kaskad спросит: «Хотите подключить к этому серверу телефоны и роутеры? (Y/n)» —
   нажмите Enter. Пропустили — `gokaskad` → **17**.
2. Мастер проведёт по шагам: проверка сервера → протоколы (WireGuard, AmneziaWG, L2TP/IPsec уже отмечены — Enter)
   → порты (Enter) → выход в интернет → установка → первое устройство.
3. Шаг «выход»: выберите «через зарубежный VPN» и вставьте ключ вашего VPN — `vless://…` или `vpn://…`.
   Kaskad проверит его и скажет «✓ выход работает».
4. Заведите пользователя (например, «Мама») и устройство (например, Android) — Kaskad сразу покажет настройки:
   сначала четыре шага (откуда поставить приложение, что скопировать, как отправить себе, что нажать), затем
   ссылку `vpn://`. Окно маленькое — экран идёт частями, «Enter — дальше».
5. Скопируйте ссылку, отправьте её себе — например, в «Избранное» Telegram, на телефоне в AmneziaVPN:
   «+» → «Вставить» → «Подключить».

Дальше:

- ещё одно устройство — **17 → 2 → 2**; настройки снова — **17 → 2 → 1**;
- файлы на компьютер — в выдаче «1) Сохранить в файлы»: Kaskad покажет готовую команду
  `scp -r root@<IP сервера>:/root/kaskad-issue/<устройство> .` (или WinSCP / Termius);
- всё ли работает — **17 → 5** «Состояние»: протоколы, выходы (ключи VPN) и проблемы; выход «не работает: сервер выхода
  не отвечает» — не работает ваш зарубежный VPN, добавьте другой ключ: **17 → 3** →
  «Добавить ключ выхода» (пункт 3; при маршруте «напрямую» или «блок» — 2);
- роутеры: Keenetic и OpenWrt — файл `.conf`; TP-Link, Huawei, Xiaomi, ASUS — L2TP (в меню роутера должен быть
  раздел «VPN-клиент», иначе роутер не подойдёт).

---

## MCP-сервер — управление узлом из Claude

`kaskad-mcp` даёт ИИ-агенту (Claude Code, Claude Desktop, Cursor) готовые инструменты: «добавь Маму с телефоном и
пришли QR», «добавь этот ключ выхода и проверь», «куда пойдёт трафик роутера до youtube.com». Агент делает то же,
что SSH-меню, бот и панель, теми же командами и с теми же проверками. Портов сервер не открывает: он работает через
ваш SSH, пока агент подключён. Ставится вместе с Kaskad; проверка на сервере — `kaskad-mcp --check`.

**Claude Code — одной командой** (на своём компьютере, где уже работает `ssh root@HOST`):

```bash
claude mcp add kaskad -- ssh root@HOST kaskad-mcp
```

**Claude Desktop** — в файл `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
Windows: `%APPDATA%\Claude\`), затем перезапустить Claude Desktop:

```json
{
  "mcpServers": {
    "kaskad": {"command": "ssh", "args": ["-o", "BatchMode=yes", "root@HOST", "kaskad-mcp"]}
  }
}
```

Пароль SSH здесь не подойдёт — нужен вход по ключу. **Лучше отдельный ключ для агента**: им можно запустить только
MCP-сервер — ни командной строки, ни туннелей, даже если ваш компьютер взломают.

1. На своём компьютере: `ssh-keygen -t ed25519 -f ~/.ssh/kaskad_agent -N ""`.
2. На сервере: `gokaskad` → **18** (Веб-панель) → **«Ключи ИИ-агентов (MCP)»** → **1** и вставьте строку из файла
   `~/.ssh/kaskad_agent.pub`. Kaskad проверит ключ и допишет его в `/root/.ssh/authorized_keys` с запретами; там же —
   список ключей, удаление и готовые команды подключения (пункт 3). То же командой:
   `kaskadctl mcp key add < kaskad_agent.pub`.
3. Подключить: `claude mcp add kaskad -- ssh -i ~/.ssh/kaskad_agent -o IdentitiesOnly=yes -o BatchMode=yes root@HOST kaskad-mcp`.

Что важно знать:

- всё необратимое (удалить, переустановить, сбросить ключи, сменить порт или адрес в выданных настройках,
  обновить Kaskad) агент делает только с параметром `confirm` — повтором того, что удаляет или меняет. Это защита от
  ошибки модели, а **не ваше согласие**: согласие даёте вы, когда Claude спрашивает разрешение на вызов инструмента.
  Не включайте для kaskad «разрешать всегда» на такие инструменты;
- пароли и ссылки входа в панель, ключи агентов, переезд движка и удаление Kaskad агенту недоступны — это делаете вы;
- каждый вызов записан в `/var/log/kaskad-mcp.log`, а каждое изменение — ещё и в `/var/log/kaskad.log`; если журнал
  не пишется, изменения через агента запрещены;
- ключи устройств агент получает, только когда просит настройки устройства (инструмент `device_issue`);
  QR-коды приходят картинками;
- долгие действия (установка протокола, первый ключ AmneziaWG, смена движка, сертификат, обновление) идут минутами.
  Claude Code по умолчанию ждёт ответа инструмента недолго — поднимите предел:
  `MCP_TOOL_TIMEOUT=3600000 claude` (в миллисекундах). Оборвал ожидание клиент — на сервере действие всё равно
  доделается; агент проверит результат чтением;
- сервер общается через stdin/stdout SSH: если `~/.bashrc` или `~/.profile` root печатает что-то при входе (приветствие,
  `echo`, `neofetch`), это ломает соединение — уберите вывод или оберните его в `if [ -t 1 ]; then … fi`;
- в Claude Code готовые сценарии — команды `/mcp__kaskad__onboard_person`, `/mcp__kaskad__add_exit`,
  `/mcp__kaskad__where_traffic`. Подробно — [docs/k3/SPEC-mcp.md](docs/k3/SPEC-mcp.md).

---

## Kaskad 3 (версии 3.0.1, 3.1.0, 3.3.0, 3.3.1, 3.3.2, 3.3.3, 3.3.4, 3.3.5, 3.3.5.1, 3.3.6, 3.3.7, 3.3.7.1, 3.3.7.2, 3.3.7.3, 3.3.7.4, 3.3.7.5, 3.3.7.6, 3.3.7.7, 3.3.7.8, 3.3.7.9, 3.3.7.10, 3.3.7.11, 3.3.7.12, 3.3.7.13, 3.3.7.14, 3.3.7.15, 3.3.7.16, 3.3.7.17, 3.3.7.18, 3.3.7.19 и 3.3.7.21)

Kaskad 3 выходит в ветке `dev` (до 3.3.3 — `k3`, она заморожена); в `main` пока Kaskad PRO 2.13.

### Что нового

**3.3.7.21 — ноды выхода в панели и мастере: окно добавления, дерево с названием и тегами, выдать и удалить выход, удалить ноду двумя путями, взять выходы уже стоящего продукта; без ложных тревог; активность SOCKS5; торренты закрыты и по протоколу; шаблоны расстановки выходов в группах**

- Окно «Добавить ноду выхода». «Выходы» → «Ключи и подписки» → «Добавить ноду выхода» — три шага: «Подключение»
  (адрес, отпечаток ключа ноды — «Совпадает», потом пароль root; «Другой способ» — порт SSH и вход ключом), «Что
  ставим» (продукты, «Настроить», согласие с условиями; отказ проверки ноды — с причиной) и «Установка» — кольцо из
  пяти этапов: «Подключение», «Передача», «Установка», «Выходы», «Проверка связи». Пароль root отправляется только
  после «Совпадает» и не попадает ни в аргументы команд, ни в журнал, ни на диск. Окно можно закрыть — установка
  продолжится; 30 минут без ответа до начала установки — то же, что «Отмена». Добавление на сервере идёт одно: другое
  окно предложит «Отменить то добавление». На «Готово» — «Показать доступ» (вход в панели продуктов, один раз).
  Нода выхода — первый путь: в мастере «Быстрый старт», этап «Выходы», — «Поставить выход на свой сервер» (ключ —
  ниже, в «Уже есть ключ или подписка?»); в «Ключи и подписки» и «Все выходы» первая — «Добавить ноду выхода», на
  телефоне — зелёный «+» раздела «Выходы». Файлы ноды (goInstaller и продукты) — с ветки `test`, если ветка
  обновлений Kaskad `test`, `dev` или не записана; с `main` — только если записана `main`. Установка из `test` сама
  записывает `KASKAD_BRANCH="test"`, а сервер из `test` без этой строки записывает её при обновлении (меню 11). Отказ
  ноды в мастере — с причиной, кодом и «Проверить снова» (окно на тот же адрес); под кольцом — «шаг продукта N из M».
- Ход ноды — в шапке любого раздела. Пока нода ставится, подключается («Взять выходы»), удаляется или ей добавляют
  выход, рядом с меткой связи — метка с кольцом этапов: «Нода «Стокгольм» · ставится · 3 из 5»; нод несколько —
  «Ноды: 2 в работе» и список по нажатию. Нажатие открывает окно ноды на её этапе. Кончилось — «готово» на несколько
  секунд; поломка — «нужна помощь», пока окно ноды не открыли (и после перезагрузки страницы, и в другой вкладке, и
  если вкладку закрыли во время установки). Слов в метке столько, сколько помещается: заголовок раздела она не
  сжимает, поле поиска сужает только ради «3 из 5» и не до значка — тогда «ставится · 3 из 5», «3 из 5» или одно
  кольцо (в узкой шапке кольцу уступают место «A A A» и кнопка темы — они есть в «Виде»); на телефоне — кольцо и
  число нод в строке под заголовком; в режиме стрима адреса нет. Установка, чью службу на сервере Kaskad убили
  (нехватка памяти, kill -9), больше не «ставится» вечно: нода «прервано» с «Проверить снова» и «Удалить ноду».
- Нода — дерево в «Все выходы», как в «Пользователях». В строке ноды — её название (до 40 знаков; без названия —
  адрес ноды) и теги (до 5, каждый до 20 знаков: например страна, хостинг, назначение), под ней — её выходы.
  Состояние — по выходам: «работает», «работают 2 из 3» или «не отвечает»; так же считает и «Проверить снова». В меню
  «⋯» ноды — «Добавить выход», «Проверить снова», «Переименовать», «Теги», «Удалить ноду»; в kaskadctl —
  `kaskadctl gw exit-node rename <нода> <название>` и `kaskadctl gw exit-node tag <нода> --set <теги>`. Название и
  теги видны в «Все выходы», «Ключи и подписки» и в выборе выхода маршрута; поиск находит ноду по названию, тегу и
  адресу, тег — фильтром. Ноды свёрнуты, раскрытые помнятся в браузере; нод больше трёх — «Развернуть все» и
  «Свернуть все». На телефоне строка ноды открывает нижний лист с её выходами. MCP название и теги не меняет.
- Выдать и удалить выход ноды. «Добавить выход» (`kaskadctl gw exit-node exit-add <нода>`, `--product`, `--addr`,
  `--profile`) — продукт, адрес ноды и у goAmnezia Pro профиль AmneziaWG (3.1, 2.0 или 1.5 — из тех, что есть на
  ноде) на выбор, ключ сразу в пул; на адресе — один выход продукта и профиля: если он уже есть на ноде, Kaskad берёт
  его ключ снова, а не заводит второй; отказ продукта — с причиной. «Удалить выход» (корзина,
  `gw exit-node exit-del <нода>`) удаляет выход и его пользователя в продукте на ноде; нода не ответила — «Убрать
  только из Kaskad» (`--local`). MCP выходы нод не выдаёт и не удаляет: только панель и kaskadctl. Нода, добавленная
  на 3.3.7.19, этого не умеет (на ней старый посредник Kaskad): Kaskad так и пишет и просит удалить ноду и добавить
  её заново.
- Удалить ноду — двумя путями. «Удалить ноду» (`gw exit-node del <нода>`): «Убрать из Kaskad» — выходы уходят из
  пула, их пользователи — из продукта, продукт остаётся на ноде («Оставить выходы ключами», `--keep-exits` — выходы
  остаются обычными ключами); «Удалить всё с ноды» (`--purge`) — Kaskad откатывает свою установку и убирает свой
  вход, только у ноды, которую ставил Kaskad. Пока идёт откат, нода — «удаляется с ноды», потом её запись уходит, а
  панель сама, без обновления страницы, показывает окном, что удалено и что осталось на ноде (образы Docker, которые
  собрала установка продукта, у нод, добавленных начиная с 3.3.7.21, тоже удаляются; у нод, добавленных раньше, они названы среди того, что удалить самому; общие пакеты — Docker, nginx, certbot и другие — Kaskad не трогает). Откат не удался — строка ноды остаётся с причиной и «Проверить
  снова». До подтверждения Kaskad называет, чьи маршруты идут через выходы ноды. В kaskadctl по умолчанию — «Отмена»,
  для скриптов — `--yes`. Войти на ноду нельзя (сменился ключ сервера, отказ входа) — Kaskad называет причину и что
  убрать на ноде руками, пароль не спрашивает.
- Взять выходы уже стоящего продукта. На ноде уже стоит goAmnezia Pro или goVLESS (например, после «Убрать из
  Kaskad») — окно предлагает «Взять выходы с установленного», kaskadctl — `gw exit-node add --take`: Kaskad заводит в
  продукте своих пользователей и кладёт их ключи в пул, ничего не ставя; настройки продукта не меняются. У goAmnezia
  Pro берётся каждый включённый профиль AmneziaWG (3.1, 2.0, 1.5); профиль, от которого продукт отказался, Kaskad
  называет с причиной, остальные берёт. Продукт на ноде этого не умеет — вариант недоступен, с причиной. «Удалить
  всё с ноды» у такой ноды нет. Нода подключена к другому Kaskad (или осталась от переустановленного) — окно
  спрашивает «Забрать её?», kaskadctl — `gw exit-node add --retake`: прежний Kaskad теряет управление, продукты и
  выходы остаются.
- Тревоги о сертификатах — только по делу. Пока сертификат домена годен, о сертификате IP-адреса тревоги нет: ни в
  «Обзоре», ни в шапке SSH-меню, ни в пунктах 21 и 22, ни в сообщениях бота (`kaskadctl ipcert status` по-прежнему
  показывает его срок и попытки). После продления сертификата IP или домена предупреждение уходит в том же круге
  проверки, до 10 секунд (бот при выключенном шлюзе — за минуту), а «снова в норме» приходит сразу.
- Тексты о сертификатах. Если продление пробовали раньше выпуска этого сертификата, проверка так и пишет:
  «продление не запускалось после выпуска этого сертификата (последняя попытка — N ч назад)». Совет в шапке SSH-меню —
  «Причина и что делать — kaskadctl ipcert status или пункт 22.», к сертификату сайта — «Настройки → Домен и сайт»
  (раздела «Сайт» в панели нет). `kaskadctl ipcert status` пишет «не продлевается — последняя попытка не удалась»
  и что панель по адресу отдаёт сейчас; из отказов Let’s Encrypt убрано неверное «работаем на своём сертификате».
  Без домена `kaskadctl site status`, `kaskadctl panel status`, `kaskadctl panel public on` и «Настройки → Домен и
  сайт» называют сертификат, которым панель отвечает на самом деле: Let’s Encrypt для IP-адреса или самоподписанный
  сертификат узла.
- Повторы TCP — с 10%. Предупреждение «Повторы TCP» — с 10% повторно отправленных сегментов (было с 2%),
  снимается ниже 7,5%. Ниже 10% нет ни предупреждения, ни события, ни «Требует внимания», ни жёлтого «Здоровья
  сервера»; цифра в проверке видна, как раньше. Оценка сервера 0–1000 не меняется.
- Часы сервера — от 30 секунд. Тревога о сбитых часах — с расхождения 30 с (было 0,05 с), снимается ниже 20 с: с
  30 с отказывают выходы Shadowsocks 2022, с 2 минут — VMess. «Часы сервера не синхронизированы» — тревога, как
  раньше.
- xray без устройств — не сбой. Когда через xray шлюза ничего не идёт (например, удалено последнее устройство SOCKS5),
  Kaskad его останавливает, и проверка шлюза больше не пишет «xray шлюза (…) не работает…»; `kaskadctl gw status` —
  «xray: остановлен — не нужен: через него сейчас ничего не идёт». Нужен и упал — тревога, как раньше.
- Активность SOCKS5. Трафик устройств SOCKS5 попадает в активность пользователя, как у VLESS и Hysteria2: видно, в
  сети ли устройство, когда было и сколько передало (раньше там был ноль, даже когда трафик шёл). Считается TCP: UDP
  через SOCKS5 xray пользователю не приписывает.
- Торрент-трекеры и раздачи. Переключатель «Торренты» («Правила» → «Блокировка», SSH-меню,
  `kaskadctl rules block torrent on`) называется «Торрент-трекеры и раздачи» и закрывает не только трекеры и сайты
  из списка: шлюз отбрасывает поиск раздач по DHT, UDP-трекеры и открытое рукопожатие BitTorrent у WireGuard,
  AmneziaWG, L2TP, SSTP, OpenConnect и IKEv2 (DNS их устройств идёт только через шлюз, DoT и DoH публичных DNS
  закрыты), xray — рукопожатие у SOCKS5, VLESS, TrustTunnel и Hysteria2. К списку RoscomVPN добавлен свой список
  Kaskad: rutracker с адресами анонса t-ru.org, rutor, nnm-club, kinozal, The Pirate Bay, 1337x, зеркала RARBG, YTS,
  TorrentGalaxy, nyaa, EZTV и открытые трекеры. Он действует и без скачанных списков, а при обновлении правил к нему
  добавляется публичный список ngosang/trackerslist — его трекеры закрыты и по имени, и по адресу с портом. Анонс
  HTTP-трекера (`GET /announce?info_hash=`) тоже отбрасывается. Не блокируются: раздачи, начатые до включения, —
  обмен с уже найденными пирами по шифрованному каналу; трекеры по HTTPS и частные трекеры с ключом в адресе, которых
  нет в списках; у SOCKS5, VLESS, TrustTunnel и Hysteria2 — ещё DHT и UDP-трекеры через VLESS-выход и свой DNS
  устройства. Выключен — всё как раньше.
- «Обзор» на английском. После переключения панели на English «Обзор» иногда показывал служебные ключи вместо
  текста — теперь текст на месте.
- Расстановка выходов в группах. «Выходы» → «Группы» → группа → «Расстановка выходов» — шаблоны, которые сами
  раскладывают выходы по уровням, и новые тоже: «IPv6, затем IPv4» (рекомендуем; два уровня — все выходы по IPv6, затем
  все по IPv4; при чистой установке — у группы «Основная»), «По протоколам» (IPv6, затем IPv4, в каждом свой уровень на
  AWG 3.1, AWG 2.0 и VLESS), «Только IPv4» (один уровень), «Скрытность», «Скорость», «По нодам», «Равномерно». Нажатие
  на шаблон открывает предпросмотр: уровни с выходами, что останется вне уровней, сколько устройств переедет, — и
  «Применить»; после — «Вернуть как было». Поведение и проверки группы, правило «если все выходы недоступны» и адреса
  выходов шаблон не меняет. «Свой шаблон» — свои правила уровней (до 12 шаблонов, до 10 правил, названия не
  повторяются). Правка уровней вручную снимает шаблон — «Своя расстановка». Выход с доменом вместо IP-адреса шаблон
  считает IPv4. Группа не остаётся без выходов: если ни один выход не подошёл к уровням шаблона, те, что он оставляет
  вне уровней, встают на уровень «Остальные», и группа об этом пишет. После обновления уровни групп остаются как были —
  шаблон выбираете сами. У внутренних групп шаблонов нет. `kaskadctl gw policy` называет шаблон группы в строке о новых
  выходах.

*In English.* **3.3.7.21 — exit nodes in the panel and the wizard: the add window, a tree with names and tags, give and delete an exit, delete an exit node two ways, take the exits of a product already there; no false alarms; SOCKS5 activity; torrents closed by protocol too; exit layout templates in groups**

- The window "Add exit node". "Exits" → "Keys and subscriptions" → "Add exit node" — three steps: "Connect" (the
  address, the fingerprint of the exit node key — "Matches", then the root password; "Another way" — the SSH port and
  signing in with a key), "What to install" (the products, "Customize", accepting the terms; a refusal of the exit
  node check comes with its reason) and "Install" — a ring of five stages: "Connect", "Transfer", "Install", "Exits",
  "Connection check". The root password is sent only after "Matches" and never goes into command arguments, the
  journal or the disk. The window may be closed — the installation goes on; 30 minutes without an answer before the
  installation starts are the same as "Cancel". One add at a time on the server: another window offers "Cancel that
  one". On "Done" — "Show access" (the sign-in of the product panels, once).
  The exit node is the first way: in the wizard "Quick Start", the stage "Exits" — "Install an exit on my server"
  (a key — below, in "Already have a key or a subscription?"); in "Keys and subscriptions" and "All exits" the
  first button is "Add exit node", on a phone — the green "+" of "Exits". The files of an exit node (goInstaller and
  the products) come from the branch `test` when the update branch of Kaskad is `test`, `dev` or not written; from
  `main` — only when `main` is written. An install from `test` writes `KASKAD_BRANCH="test"` itself, and a server from
  `test` without that line writes it on update (menu 11). A refused exit node in the wizard shows its reason, its code
  and "Check again" (the window on the same address); under the ring — "product step N of M".
- An exit node’s course — in the header of every section. While an exit node installs, connects ("Take the exits"),
  is removed or gets a new exit, a mark with the ring of stages stands next to the connection mark: "Exit node
  “Stockholm” · installing · 3 of 5"; several exit nodes — "Exit nodes in progress: 2" and a list on a click. A click
  opens the window of the exit node at its stage. Finished — "done" for a few seconds; a failure — "needs attention"
  until the window of the exit node is opened (after a page reload, in another tab, and when the tab was closed during
  the installation). The mark has as many words as fit: it never squeezes the section title and narrows the search
  field only for "3 of 5", never to an icon — then "installing · 3 of 5", "3 of 5" or the ring alone (in a narrow
  header "A A A" and the theme button give way to the ring — they are in "Appearance"); on a phone — the ring and
  the number of exit nodes in the line
  under the title; no address in stream mode. An installation whose service on the Kaskad server was killed (out of
  memory, kill -9) no longer shows "installing" for ever: the exit node is "interrupted" with "Check again" and
  "Delete exit node".
- An exit node is a tree in "All exits", as in "Users". Its row has its name (up to 40 characters; without a name —
  the address of the exit node) and its tags (up to 5, each up to 20 characters: for example a country, a hosting
  provider, a purpose), under it — its exits. The state is by its exits: "working", "2 of 3 work" or "not responding";
  "Check again" counts the same way. The menu "⋯" of the exit node — "Add an exit", "Check again", "Rename", "Tags",
  "Delete exit node"; in kaskadctl — `kaskadctl gw exit-node rename <node> <name>` and
  `kaskadctl gw exit-node tag <node> --set <tags>`. The name and the tags show in "All exits", "Keys and
  subscriptions" and the exit choice of a route; the search finds an exit node by its name, tag and address, a tag
  is a filter. Exit nodes are collapsed, the opened ones are remembered in the browser; more than three exit nodes —
  "Expand all" and "Collapse all". On a phone the row of an exit node opens a bottom sheet with its exits. MCP does
  not change the name or the tags.
- Give and delete an exit of an exit node. "Add an exit" (`kaskadctl gw exit-node exit-add <node>`, `--product`,
  `--addr`, `--profile`) — the product, an address of the exit node and for goAmnezia Pro the AmneziaWG profile (3.1,
  2.0 or 1.5 — of those the exit node has) to choose, the key goes straight to the pool; one exit of a product and a
  profile per address: if it is on the exit node already, Kaskad takes its key again instead of creating a second
  one; a refusal of the product comes with its reason. "Delete exit" (the trash, `gw exit-node exit-del <node>`)
  deletes the exit and its user in the product on the exit node; the exit node did not answer — "Remove from Kaskad
  only" (`--local`). MCP neither gives nor deletes exits of exit nodes: only the panel and kaskadctl do. An exit
  node added on 3.3.7.19 cannot do it (it has an old Kaskad helper): Kaskad says so and asks to delete the exit node
  and add it again.
- Delete an exit node — two ways. "Delete exit node" (`gw exit-node del <node>`): "Remove from Kaskad" — the exits
  leave the pool, their users leave the product, the product stays on the exit node ("Keep exits as keys",
  `--keep-exits` — the exits stay as ordinary keys); "Delete everything from the exit node" (`--purge`) — Kaskad rolls
  back its installation and removes its way in, only for an exit node Kaskad installed. While the rollback runs the
  exit node is "being removed from the exit node", then its record goes, and the panel itself, without reloading
  the page, shows in a window what was removed and what is left on the exit node (the Docker images the product’s
  installation built go too for exit nodes added since 3.3.7.21; for exit nodes added earlier they are named among what to remove yourself; shared packages — Docker, nginx, certbot and others — Kaskad does not touch). The rollback failed — the row of the exit node stays with the cause
  and "Check again". Before you confirm Kaskad says whose routes go through the exits of the exit node. In kaskadctl
  the default is "Cancel", for scripts — `--yes`. No way to sign in to the exit node (the server key changed, the
  sign-in refused) — Kaskad names the cause and what to remove on the exit node by hand, and asks for no password.
- Take the exits of a product already there. goAmnezia Pro or goVLESS is on the exit node already (for example, after
  "Remove from Kaskad") — the window offers "Take exits from the installed product", kaskadctl —
  `gw exit-node add --take`: Kaskad creates its users in the product and puts their keys into the pool, installing
  nothing; the settings of the product do not change. Of goAmnezia Pro every AmneziaWG profile that is on (3.1, 2.0,
  1.5) is taken; a profile the product refuses Kaskad names with its reason and takes the others. The product
  on the exit node cannot do it — the choice is unavailable, with the reason. Such an exit node has no "Delete
  everything from the exit node". The exit node is connected to another Kaskad (or left by a reinstalled one) — the
  window asks "Take it?", kaskadctl — `gw exit-node add --retake`: the former Kaskad loses the control, products
  and exits stay.
- Certificate alarms — only when they matter. While the domain certificate is valid there is no alarm about the IP
  address certificate: not in "Overview", the header of the SSH menu, items 21 and 22 or the messages of the bot
  (`kaskadctl ipcert status` still shows its term and tries). After the IP or domain certificate is renewed the
  warning goes within the same round of the check, up to 10 seconds (the bot with the gateway off — within a minute),
  and "back to normal" comes at once.
- The certificate texts. When a renewal was tried before this certificate was issued, the check says so: "no renewal
  was tried since this certificate was issued (the last try was N h ago)". The tip in the header of the SSH menu is
  "Cause and what to do — kaskadctl ipcert status or item 22.", for the site certificate — "Settings → Domain and
  site" (the panel has no section "Site"). `kaskadctl ipcert status` says "not renewing — the last try failed" and
  what the panel serves on the address now; the wrong "Kaskad keeps its own certificate" is gone from the refusals of
  Let’s Encrypt. Without a domain `kaskadctl site status`, `kaskadctl panel status`, `kaskadctl panel public on` and
  "Settings → Domain and site" name the certificate the panel really serves: Let’s Encrypt for the IP address or the
  self-signed certificate of the node.
- TCP retransmits — from 10%. The warning "TCP retransmits" comes from 10% of segments sent again (before — from
  2%) and goes below 7.5%. Below 10% there is no warning, no event, no "Needs attention" and no yellow "Server
  health"; the number is shown in the check as before. The server score 0–1000 does not change.
- The server clock — from 30 seconds. The alarm about a clock that is off comes from 30 s (before — 0.05 s) and goes
  below 20 s: from 30 s Shadowsocks 2022 exits refuse, from 2 minutes — VMess. "The server clock is not synchronised"
  is an alarm as before.
- xray without devices is no fault. When nothing goes through the gateway xray (for example, the last SOCKS5 device
  was deleted), Kaskad stops it, and the check of the gateway no longer says "Gateway xray (…) is down…";
  `kaskadctl gw status` — "xray: stopped — not needed: nothing goes through it now". Needed and down — an alarm as
  before.
- SOCKS5 activity. The traffic of SOCKS5 devices goes into the activity of a user, as with VLESS and Hysteria2: it
  shows whether a device is online, when it was and how much it sent (before — zero, even while traffic went). TCP
  is counted: xray does not tie UDP over SOCKS5 to a user.
- Torrent trackers and transfers. The switch "Torrents" ("Routing rules" → "Blocking", the SSH menu,
  `kaskadctl rules block torrent on`) is now "Torrent trackers and transfers" and closes more than the trackers and
  sites from the list: the gateway drops finding peers over DHT, UDP trackers and the plain BitTorrent handshake of
  WireGuard, AmneziaWG, L2TP, SSTP, OpenConnect and IKEv2 (the DNS of their devices goes only through the gateway, DoT
  and DoH of public DNS are closed), xray — the handshake of SOCKS5, VLESS, TrustTunnel and Hysteria2. Kaskad adds a
  list of its own to that of RoscomVPN: rutracker with its announce hosts t-ru.org, rutor, nnm-club, kinozal,
  The Pirate Bay, 1337x, RARBG mirrors, YTS, TorrentGalaxy, nyaa, EZTV and open trackers. It works without downloaded
  lists too, and an update of the rules adds the public list ngosang/trackerslist — its trackers are closed by name
  and by address with the port. The announce of an HTTP tracker (`GET /announce?info_hash=`) is dropped as well. Not
  blocked: transfers started before the switch — exchange with peers already found over an encrypted connection;
  HTTPS trackers and private trackers with a key in the address that are not on the lists; for SOCKS5, VLESS,
  TrustTunnel and Hysteria2 also DHT and UDP trackers through a VLESS exit and the device’s own DNS. Off — everything
  as before.
- "Overview" in English. After the panel was switched to English, "Overview" sometimes showed service keys instead of
  the text — now the text is in place.
- Exit layout in groups. "Exits" → "Groups" → a group → "Exit layout" — templates that lay the exits out on the levels
  by themselves, new ones too: "IPv6, then IPv4" (recommended; two levels — every IPv6 exit, then every IPv4 one; on a
  clean install — for the group "Main"), "By protocol" (IPv6, then IPv4, a level per AWG 3.1, AWG 2.0 and VLESS in
  each), "IPv4 only" (one level), "Stealth", "Speed", "By exit node", "Even". A click on a template opens a preview: the
  levels with their exits, what stays out of the levels, how many devices move — and "Apply"; after it — "Put it back".
  The template does not change the group’s behaviour and checks, the "all exits down" rule or the exits’ addresses. "Own
  template" — your own level rules (up to 12 templates, up to 10 rules, no two of one name). Editing the levels by hand
  turns the template off — "Own arrangement". An exit with a domain instead of an IP address counts as IPv4. A group is
  not left without exits: when no exit fits the levels of the template, the ones it leaves out stand on the level
  "Others", and the group says so. After the update the levels of the groups stay as they were — you choose a template
  yourself. Domestic groups have no templates. `kaskadctl gw policy` names the template of a group in the line about
  new exits.

**3.3.7.19 — ноды выхода: goAmnezia Pro и goVLESS на ваш зарубежный сервер из Kaskad, IPv6 не уходит мимо выхода AmneziaWG, исправления панели**

- Ноды выхода. Нода выхода — ваш сервер за рубежом (от 2 ГБ памяти, amd64, Ubuntu 24.04 или Debian 12 и новее).
  Kaskad сам входит на неё по SSH, ставит через goInstaller goAmnezia Pro, goVLESS или оба и кладёт их выходы в пул —
  копировать ключи руками не нужно. Пока — из SSH: меню 17 → 3 → «Ноды выхода» или `kaskadctl gw exit-node add`;
  окно в панели будет позже. MCP ноды не добавляет: вход на сервер по SSH — только из SSH-меню или kaskadctl.
- Вход на ноду. До пароля Kaskad показывает отпечаток ключа ноды и спрашивает, совпадает ли он с тем, что показывает
  хостер. Пароль root вводится скрыто (для скриптов — одной строкой из stdin, `--password-stdin`) и не попадает ни в
  аргументы команд, ни в журнал, ни на диск. Вместо пароля можно добавить на ноде строку ключа для root: она действует
  60 минут, Kaskad уберёт её сам. Дальше Kaskad ходит на ноду под своим пользователем kaskad с узким списком команд.
- Установка. Условия продуктов показываются и принимаются до установки (`--accept-terms` — для скриптов).
  Установочные файлы собираются на этом сервере из публичного монорепозитория `potap1978/go-all`; ключ GitHub из
  настроек опционален и на ноду не уходит. goInstaller, goAmnezia и goVLESS всегда берутся из ветки `main` — ветка
  обновлений Kaskad (в том числе `dev`) на продукты не влияет; другую задаёт `--ref`. С какой ветки собраны файлы,
  видно на экране и в журнале. Вход в панели продуктов
  показывается один раз и только в терминале. Выходы ноды попадают в группу на выбор (`--group`).
- Управление нодами: `kaskadctl gw exit-node list` — ноды и их состояние, `gw exit-node show <нода>` — подробно,
  `gw exit-node retry <нода>` — «Проверить снова» (продолжить прерванную установку, добавить выходы, проверить ноги;
  ждёт итога, `--no-wait` — вернуться сразу), `gw exit-node del <нода>` — убрать ноду (`--keep-exits` — её выходы
  остаются обычными ключами). Установка идёт службой kaskad-exit-node@… и после перезапуска сервера продолжается с
  того же шага. Отказ или сбой — Kaskad убирает с ноды то, что поставил, а что осталось, пишет в `show`. Копия
  настроек (.kbk) переносит ноды: записи, ключ входа и отпечаток каждой ноды.
- IPv6 не уходит мимо выхода AmneziaWG. Выход AmneziaWG несёт только IPv4, и раньше сайт, у которого есть только
  адрес IPv6, открывался с IPv6 самого сервера Kaskad — мимо выхода. Теперь IPv6 закрыт для каждого выхода AmneziaWG:
  такой сайт через него не открывается, IPv4 идёт через выход, как шёл. Выходы VLESS не затронуты. Работающим выходам
  правило ставится при обновлении, без перезапуска xray и выходов.
- Итог действия — по свежему списку. Сообщения об удалении ключа и группы, переносе ключа, новой группе, удалении и
  обновлении подписок появляются после того, как панель перечитала список (раньше удалённая плитка ещё была на
  экране).
- «Применилось ли» — у большего числа действий. Если связь с панелью оборвалась на перезапуске шлюза, панель сама
  проверяет свежий список и пишет «Изменение применилось…» теперь и при удалении группы, удалении ключа в карточке
  выхода, добавлении и удалении подписки, а не просит повторить.
- Окно «Как подключить…» сразу после «Добавить устройство» считает и новое устройство (раньше — «2 устройства» при
  трёх).
- «Настройки» протокола: окно подтверждения «Что изменится» открывается до записи изменения — без ошибки 409 в консоли
  браузера.
- Телефон: в «Настройках» протокола метка «сейчас» больше не растягивается на всю ширину, подпись S4 на полосе MTU
  видна целиком.

*In English.* **3.3.7.19 — exit nodes: goAmnezia Pro and goVLESS on your server abroad from Kaskad, IPv6 no longer goes past an AmneziaWG exit, panel fixes**

- Exit nodes. An exit node is your server abroad (2 GB of memory or more, amd64, Ubuntu 24.04 or Debian 12 or newer).
  Kaskad signs in to it over SSH itself, installs goAmnezia Pro, goVLESS or both through goInstaller and puts their
  exits into the pool — no keys to copy by hand. For now — from SSH: menu 17 → 3 → "Exit nodes" or
  `kaskadctl gw exit-node add`; a panel window comes later. MCP adds no exit nodes: signing in to a server over SSH is
  for the SSH menu or kaskadctl only.
- Signing in to the exit node. Before the password Kaskad shows the fingerprint of the exit node key and asks whether
  it matches the one your hoster shows. The root password is typed hidden (for scripts — one line of stdin,
  `--password-stdin`) and never goes into command arguments, the journal or the disk. Instead of the password you can
  add a key line for root on the exit node: it is valid 60 minutes, Kaskad removes it itself. After that Kaskad signs
  in to the exit node as its own user kaskad with a narrow list of commands.
- The installation. The terms of the products are shown and accepted before the installation (`--accept-terms` — for
  scripts). The installation files are built on this server from the public monorepo `potap1978/go-all`; the GitHub
  key of the settings is optional and does not go to the exit node. goInstaller, goAmnezia and goVLESS always come
  from `main` — the update branch of Kaskad (including `dev`) does not affect the products; `--ref` sets another one.
  The branch the files came from is shown on the screen and in the journal. The sign-in of the product panels is shown
  once and only in the terminal. The exits of
  the exit node go to the group you choose (`--group`).
- Managing exit nodes: `kaskadctl gw exit-node list` — the exit nodes and their state, `gw exit-node show <node>` — in
  detail, `gw exit-node retry <node>` — "Check again" (continue a stopped installation, add the exits, check the legs;
  waits for the result, `--no-wait` — return at once), `gw exit-node del <node>` — remove the exit node
  (`--keep-exits` — its exits stay as ordinary keys). The installation runs as the service kaskad-exit-node@… and
  goes on from the same step after a restart of the server. On a refusal or a failure Kaskad removes from the exit
  node what it installed and says in `show` what is left. The copy of the settings (.kbk) carries the exit nodes: the
  records, the sign-in key and the fingerprint of each.
- IPv6 no longer goes past an AmneziaWG exit. An AmneziaWG exit carries IPv4 only, and before a site with an IPv6
  address only was opened from the IPv6 of the Kaskad server itself — past the exit. Now IPv6 is closed for every
  AmneziaWG exit: such a site does not open through it, IPv4 goes through the exit as before. VLESS exits are not
  touched. The working exits get the rule on the update, without a restart of xray or the exits.
- The result of an action — by the fresh list. The messages about deleting a key and a group, moving a key, a new
  group, deleting and refreshing subscriptions come after the panel has read the list again (before, the deleted tile
  was still on the screen).
- "Was it applied" — for more actions. When the connection to the panel dropped while the gateway restarted, the
  panel checks the fresh list itself and says "The change was applied…" now also for deleting a group, deleting a key
  in the exit card, adding and deleting a subscription, instead of asking to try again.
- The window "How to connect…" right after "Add device" counts the new device too (before — "2 devices" with three).
- The "Settings" of a protocol: the confirmation "What will change" opens before the change is written — without an
  error 409 in the browser console.
- Phone: in the "Settings" of a protocol the mark "now" no longer stretches across the whole width, the label S4 on
  the MTU bar is seen whole.

**3.3.7.18 — ключи, подписка и ссылки через домен сайта, предупреждение о самоподписанном сертификате ссылок, продление сертификата для IP, маскировка VLESS Reality без сайтов ВК, TLS 1.2 и HTTP/2 у новых SSTP, OpenConnect и VLESS TLS, своя сеть протокола, исправления панели**

- Ключи через домен сайта. Если адрес для клиентов определился сам, а у домена сайта одна A-запись — этот IP,
  AAAA-записи нет, домен не за Cloudflare, DNS проверен меньше 48 ч назад и сертификат домена действует, — в ключи, QR
  и подписку WireGuard, AmneziaWG, OpenVPN, L2TP, PPTP, SOCKS5 и VLESS Reality идёт домен. IKEv2 и протоколы на
  самоподписанном сертификате (SSTP, OpenConnect, Hysteria2) остаются на IP: их сертификат выпущен на IP. Выданные
  раньше ключи с IP работают, как работали. Что идёт на домен, а что на IP, — в `kaskadctl site status`.
- Когда ключи остаются на IP. Не выполнено хоть одно условие (несколько A-записей, есть AAAA, домен за Cloudflare,
  сертификат истёк, DNS давно не проверяли) — ключи на IP, как в 3.3.7.16. DNS домена проверяется раз в сутки, в 04:40;
  сразу — `kaskadctl site dns`. После обновления ключи могут быть на IP до этой проверки. Домен перенесли на другой
  сервер или за Cloudflare — новые ключи и подписка снова на IP; журнал и бот скажут «DNS домена … изменился» и
  назовут устройства, которым выдать ключи заново. «Убрать домен» и смена домена тоже их называют. Оставить ключи
  на IP: «Настройки › Шлюз» → «Адрес для клиентов» → «Сохранить» (адрес станет заданным вручную; вернуть домен —
  «Определить сам»), `kaskadctl gw host <IP>` или SSH-меню 17 → 4. Адрес, заданный вручную, не меняется.
- Ссылки страниц и подписок пользователей (/p/) — на домене, пока у панели действует сертификат домена, иначе на IP.
  Задали домен (в панели, мастере или `kaskadctl site domain`), а на сервере уже лежит действующий сертификат
  Let’s Encrypt этого домена и DNS ведёт сюда, — сертификат берётся сразу, без нового выпуска, и панель со ссылками
  переходит на домен. Так бывает после «Убрать домен» и того же домена снова. Ответ скажет, что ссылки пользователей
  теперь на домене и у скольких они есть: старые ссылки на IP открываются, пока у IP есть свой сертификат, а в
  приложениях подписку лучше добавить заново.
- Самоподписанный сертификат на порту ссылок теперь виден. Если ссылкам подписок и страниц достаётся самоподписанный
  сертификат (нет ни сертификата домена, ни сертификата для IP), приложения подписки ему не доверяют и подписку не
  обновляют, а страница открывается с предупреждением. Об этом говорят «Обзор», `kaskadctl panel status` и
  `site status`, шапка SSH-меню и бот (экран «Домен»), и сразу — что сделать: `kaskadctl ipcert issue` — сертификат
  Let’s Encrypt на IP (нужен открытый снаружи TCP 80; старые ссылки снова заработают) или, если на сервере лежит
  действующий сертификат домена, `kaskadctl site cert-installed` (ссылки перейдут на домен, подписку в приложениях нужно
  добавить заново).
- Сертификат для IP: продление и причина. Предупреждение «Сертификат для IP-адреса кончается через … ч» вместо
  «продление не идёт» называет причину: таймер kaskad-ipcert.timer выключен (включит `kaskadctl ipcert issue`),
  продление ни разу не запускалось, Let’s Encrypt не достучался до порта 80 или порт 80 занят (что открыть или
  освободить), а после неудачной попытки — её собственный текст. После обновления таймер продления ставится сам, если
  его нет, а сертификат для IP есть и нужен; выключенный вами таймер остаётся выключенным. Панель не открыта из
  интернета — сертификат для IP не нужен, и тревоги о нём больше нет.
- Порт 80 после сертификата для IP свободен сразу. Раньше сразу после `kaskadctl ipcert issue` новый выпуск
  сертификата для IP или сертификата домена (`kaskadctl site cert issue`) мог получить отказ «Порт 80/tcp занят другой
  программой», хотя порт 80 никто не слушал: после проверки Let’s Encrypt порт оставался занятым ещё около минуты.
- Маскировку VLESS Reality под сайты ВК больше не выбрать. «Защита от сканеров» goInstaller закрывает узлу связь с
  сетями ВК, и Reality с такой маской перестаёт работать. Новый выбор сайта ВК — отказ с причиной и тем, что выбрать
  вместо: другой сайт из списка или «Подобрать автоматически» (окно «Маскировка VLESS», мастер, меню SSH,
  `kaskadctl gw vless mask`, MCP `vless_mask`). В списках сайтов и в «Подобрать автоматически» сайтов ВК нет.
- Работающий VLESS Reality с маской ВК сам не переключается: обновление и `kaskadctl gw apply` маску не трогают, при
  обновлении в журнал пишется одна строка. Предупреждение «Сайт маскировки … — из группы ВК» видно в карточке VLESS в
  панели, в `kaskadctl gw vless show` и `gw inbound list`, в меню SSH, в боте и в MCP `vless_show`. Сменить —
  «Маскировка…» в карточке VLESS или `kaskadctl gw vless mask <сайт>`; где панель и мастер предлагали «Оставить
  Reality» или «Подтвердить Reality», теперь — «Сменить сайт маскировки…». После смены ссылки VLESS устройствам нужно
  выдать заново. Копия настроек (.kbk) переносит маску как есть, с тем же предупреждением.
- TLS 1.2 по умолчанию у новых SSTP и OpenConnect: «Версии TLS» — «только 1.2» (рекомендуем: работает стабильнее,
  фильтры режут реже). У уже стоящих версии не меняются. «1.2 и 1.3» и «только 1.3» выбираются, как прежде:
  «Протоколы» → у протокола «Настройки» → «Версии TLS».
- HTTP/2 у нового VLESS TLS: ALPN h2 и http/1.1 в ссылках и на сервере, сайт и панель на домене отвечают и по HTTP/2.
  VLESS, который переходит с Reality на TLS, тоже получает HTTP/2 — ссылки при этом переходе всё равно выдаются заново.
  У уже стоящего VLESS TLS — http/1.1, как было. ALPN видно в `kaskadctl gw vless show` и в «Подробнее» карточки VLESS.
  Версии TLS у VLESS — «1.2 и 1.3» или «только 1.3»: подключения VLESS идут только по TLS 1.3 (так устроен Vision).
- Своя сеть протокола: «Протоколы» → у протокола «Настройки» → «Сеть» — «Прежняя», «Случайная свободная» или «Своя»
  (третье число сети /24 внутри сети шлюза). Сеть, занятую другим протоколом, DNS шлюза, сетями сервера или адресом
  ключа выхода, не выбрать. Устройства сохраняют свой номер в новой сети; устройства WireGuard и AmneziaWG получают
  метку «ждёт настроек» — им настройки нужно выдать заново, остальные протоколы переподключаются сами. Из SSH — меню
  17 → 1 → протокол → «Сменить сеть» или `kaskadctl gw inbound set <вид> --net <сеть>|random|default`; что сейчас —
  `kaskadctl gw inbound show <вид>`. Протокол, впервые поставленный на 3.3.7.18, сразу получает случайную свободную
  сеть /24; у поставленных раньше сеть прежняя (L2TP, PPTP и SSTP делят одну сеть). Копия настроек переносит свои сети;
  перед откатом на 3.3.7.17 — шаг из «Как откатить».
- Новый текст галочки ⚠РФ: «Обязуюсь не посещать экстремистские и террористические сайты, в том числе сайты компании
  Meta» вместо «Скрипт не используется на территории РФ» — в панели, мастере, меню SSH, боте и MCP. Что галочка
  разрешает, не изменилось; данное раньше согласие остаётся в силе.
- Ответ панели — до перезапуска xray. Пользователи и устройства (добавить, удалить, доступ к протоколам, маршрут,
  пауза), группы, шаблоны, выходы и их подписки, схема, правила и переключатели протокола (SOCKS5 UDP и другие) сначала
  отвечают, а xray шлюза перезапускается сразу после ответа. Раньше, если панель открыта через домен на 443 (VLESS TLS
  перед сайтом), перезапуск обрывал ответ: панель писала «Нет связи с панелью», хотя изменение прошло, и устройство
  добавляли ещё раз. На стенде при создании пользователя с устройством устройство теперь одно. Повтор того же запроса
  «Добавить устройство» или «Добавить пользователя» сервер второй раз не выполняет — отвечает ответом первого, мастер
  на повторе возвращает уже созданное устройство. Не удался перезапуск после ответа — об этом говорят «Обзор», шапка
  SSH-меню, `kaskadctl gw status` и бот, пока xray не примет настройки (сборщик повторит сам; сразу —
  `kaskadctl gw apply`). Исключение — изменения, после которых строка пула ведёт к другому выходу: удаление ключа, за
  которым в пуле есть другие ключи (их номера сдвигаются), замена пула подпиской, перенос ключа между российской и
  зарубежной группами, удаление группы вместе с её ключами, новый ключ, пока не прошёл перезапуск после прошлого
  изменения, и изменение российских ключей, чьи туннели ждут применения. Тогда xray перезапускается в запросе, чтобы
  трафик не ушёл в другой выход; связь с панелью на миг рвётся, и панель сама проверяет свежий список: если удаление,
  перенос или добавление ключа прошло, она так и пишет («Изменение применилось…»), а не просит повторить.
- Устройство TrustTunnel — без перезапуска xray. Добавить или удалить устройство TrustTunnel, включить или снять у него
  TrustTunnel — xray шлюза берёт изменение на ходу, перезапускается только сервер TrustTunnel; у снятого устройства
  открытые соединения рвутся сразу. Если оборвать их не удалось (на сервере нет `ss` или ядро этого не умеет), xray
  перезапускается, как раньше, но после ответа панели. Перевод устройства TrustTunnel в «блок» по-прежнему
  перезапускает xray.
- Ключ `tt://` на компьютере: «Выходы» → «Ключи и подписки» больше не отбраковывает ключ по началу («Не узнали
  формат», «Добавить» не нажать). Ключи `tt://`, Hysteria2, Shadowsocks, Trojan, VMess и конфиг TOML TrustTunnel
  уходят на проверку сервера: годится ли ключ, говорит сервер — своей причиной. Текст, в котором сервер нашёл ссылку
  подписки (отдельной строкой или в строке с подписью: «Ссылка подписки: https://…»), добавляется как эта ссылка; две
  ссылки или ссылка рядом с ключом — «Вставьте одну ссылку подписки».
- «Очистить» в событиях: в «Обзоре» — у карточки «События» (рядом с «Все события») и в части «События». Показанные
  события уходят из списка во всех вкладках и на всех устройствах, новые появляются, как придут. Идущая авария (сервер
  без связи или не достаёт до российских адресов) остаётся в списке до её конца. События сервера и журнал не удаляются,
  бот работает как прежде. Из SSH — `kaskadctl gw events clear`.
- Имя группы выходов — сразу: «Выходы › Группы» → «⋯» → «Переименовать» — новое имя в шапке карточки сразу, без
  «Сохранить» (раньше там оставалось старое до сохранения состава); несохранённые правки остаются на месте. То же во
  «Внутренних группах».

*In English.* **3.3.7.18 — keys, the subscription and links by the site’s domain, a warning about a self-signed certificate of the links, renewal of the certificate for the IP, VLESS Reality masking without VK sites, TLS 1.2 and HTTP/2 for new SSTP, OpenConnect and VLESS TLS, an own network of a protocol, panel fixes**

- Keys by the site’s domain. When the client address was found by itself, the site’s domain has one A record — this
  IP, no AAAA record, the domain is not behind Cloudflare, DNS was checked less than 48 h ago and the domain’s
  certificate is valid, the keys, QR codes and the subscription of WireGuard, AmneziaWG, OpenVPN, L2TP, PPTP, SOCKS5
  and VLESS Reality carry the domain. IKEv2 and the protocols on a self-signed certificate (SSTP, OpenConnect,
  Hysteria2) stay on the IP: their certificate is issued for the IP. Keys given earlier with the IP work as they did.
  What goes on the domain and what on the IP — `kaskadctl site status`.
- When the keys stay on the IP. Any condition not met (several A records, an AAAA record, the domain behind
  Cloudflare, the certificate expired, DNS not checked for long) — the keys are on the IP, as in 3.3.7.16. The DNS of
  the domain is checked once a day, at 04:40; at once — `kaskadctl site dns`. After the update the keys may stay on
  the IP until that check. The domain moved to another server or behind Cloudflare — new keys and the subscription
  are on the IP again; the journal and the bot say "The DNS of … changed" and name the devices to give the keys to
  again. "Remove domain" and a change of the domain name them too. To keep the keys on the IP: "Settings › Gateway" →
  "Client address" → "Save" (the address becomes set manually; "Detect automatically" brings the domain back),
  `kaskadctl gw host <IP>` or the SSH menu 17 → 4. An address set manually does not change.
- Users’ page and subscription links (/p/) are on the domain while the panel has a valid certificate of the domain,
  otherwise on the IP. When a domain is set (in the panel, the wizard or `kaskadctl site domain`) and a valid
  Let’s Encrypt certificate of this domain is already on the server and DNS leads here, the certificate is taken at
  once, with no new issue, and the panel with the links moves to the domain. That happens after "Remove domain" and the
  same domain again. The reply says that the users’ links are now on the domain and how many users have them: old
  links on the IP open while the IP has its own certificate, and in the apps the subscription had better be added
  again.
- A self-signed certificate on the port of the links is now visible. When subscription and page links get a
  self-signed certificate (neither a certificate of the domain nor one for the IP), subscription apps do not trust it
  and do not update the subscription, and the page opens with a warning. "Overview", `kaskadctl panel status` and
  `site status`, the head of the SSH menu and the bot (the "Domain" screen) say so, with what to do:
  `kaskadctl ipcert issue` — a Let’s Encrypt certificate for the IP (TCP 80 must be open from outside; the old links
  work again) or, when a valid certificate of the domain is on the server, `kaskadctl site cert-installed` (the links
  move to the domain, the subscription has to be added again in the apps).
- The certificate for the IP: renewal and the reason. The warning "The IP address certificate expires in … h" now
  names the reason instead of "it is not being renewed": the timer kaskad-ipcert.timer is off
  (`kaskadctl ipcert issue` switches it on), no renewal was ever tried, Let’s Encrypt could not reach port 80 or port 80
  is taken (what to open or free), and after a failed try — its own text. After the update the renewal timer is set
  up by itself when it is missing while the certificate for the IP is there and needed; a timer you switched off stays
  off. The panel not open from the internet — the certificate for the IP is not needed, and there is no alarm about it
  any more.
- Port 80 after the certificate for the IP is free at once. Before, right after `kaskadctl ipcert issue` a new issue
  of a certificate for the IP or of the domain’s certificate (`kaskadctl site cert issue`) could be refused with "Port
  80/tcp is taken by another program" while nobody listened on port 80: after the check of Let’s Encrypt the port
  stayed taken for about a minute.
- VLESS Reality masking as VK sites can no longer be chosen. goInstaller’s "Scanner protection" cuts the node off from
  VK networks, and Reality with such a masking site stops working. A new choice of a VK site is refused with the reason
  and what to choose instead: another site of the list or "Pick automatically" (the "VLESS masking" window, the wizard,
  the SSH menu, `kaskadctl gw vless mask`, MCP `vless_mask`). The lists of sites and "Pick automatically" have no VK
  sites.
- A working VLESS Reality with a VK masking site is not switched by itself: the update and `kaskadctl gw apply` leave
  the masking site as it is, the update writes one line to the journal. The warning "The masking site … belongs to the
  VK group" shows on the VLESS card in the panel, in `kaskadctl gw vless show` and `gw inbound list`, in the SSH menu,
  in the bot and in MCP `vless_show`. To change it — "Masking…" on the VLESS card or `kaskadctl gw vless mask <site>`;
  where the panel and the wizard offered "Keep Reality" or "Confirm Reality", there is now "Change the masking site…".
  After the change the devices need their VLESS links again. A copy of the settings (.kbk) carries the masking site as
  it is, with the same warning.
- TLS 1.2 by default for new SSTP and OpenConnect: "TLS versions" — "1.2 only" (recommended: more stable; filtered
  less often). Installed ones keep their versions. "1.2 and 1.3" and "1.3 only" are chosen as before: "Protocols" →
  "Settings" of a protocol → "TLS versions".
- HTTP/2 for a new VLESS TLS: ALPN h2 and http/1.1 in the links and on the server, the site and the panel on the domain
  answer over HTTP/2 too. VLESS switching from Reality to TLS gets HTTP/2 as well — the links are given again at that
  switch anyway. An installed VLESS TLS keeps http/1.1, as before. ALPN shows in `kaskadctl gw vless show` and in
  "Details" of the VLESS card. TLS versions of VLESS are "1.2 and 1.3" or "1.3 only": VLESS connections use TLS 1.3
  only (this is how Vision works).
- An own network of a protocol: "Protocols" → "Settings" of a protocol → "Network" — "Previous", "Random free" or
  "Your own" (the third number of a /24 network inside the gateway network). A network taken by another protocol, the
  gateway DNS, the server’s networks or the address of an exit key cannot be chosen. Devices keep their number in the
  new network; WireGuard and AmneziaWG devices get the mark "waits for settings" and need their settings again, the
  other protocols reconnect by themselves. From SSH — the menu 17 → 1 → a protocol → "Change network" or
  `kaskadctl gw inbound set <kind> --net <network>|random|default`; what it is now — `kaskadctl gw inbound show <kind>`.
  A protocol installed for the first time on 3.3.7.18 gets a random free /24 network at once; installed earlier ones
  keep theirs (L2TP, PPTP and SSTP share one network). A copy of the settings carries the own networks; before a
  rollback to 3.3.7.17 — the step of "How to roll back".
- A new text of the ⚠РФ tick: "I undertake not to visit extremist and terrorist sites, including the sites of the Meta
  company" instead of "The script is not used in the Russian Federation" — in the panel, the wizard, the SSH menu, the
  bot and MCP. What the tick allows has not changed; a consent given earlier stays valid.
- The panel answers before xray restarts. Users and devices (add, delete, access to protocols, route, pause), groups,
  templates, exits and their subscriptions, the scheme, the rules and the switches of a protocol (SOCKS5 UDP and
  others) answer first, and the gateway xray restarts right after the answer. Before, when the panel is open by the
  domain on 443 (VLESS TLS in front of the site), the restart cut the answer: the panel said "No connection to the
  panel" while the change went through, and the device was added once more. On the test stand creating a user with a
  device now gives one device. A repeat of the same request "Add device" or "Add user" is not run by the server a
  second time — it answers with the reply of the first one, and the wizard on a repeat returns the device already
  made. A restart after the answer that failed is said by "Overview", the head of the SSH menu,
  `kaskadctl gw status` and the bot until xray takes the settings (the collector retries by itself; at once —
  `kaskadctl gw apply`). The exception is a change after which a line of the pool leads to another exit: deleting an
  exit key with other keys after it in the pool (their numbers shift), replacing the pool by a subscription, moving a
  key between a Russian and a foreign group, deleting a group with its keys, a new key while the restart of the
  previous change has not come yet, and a change of the Russian keys whose tunnels wait to be applied. Then xray
  restarts inside the request so that no traffic goes to another exit; the connection to the panel drops for a moment,
  and the panel checks the fresh list itself: when deleting, moving or adding the key went through, it says so ("The
  change was applied…") instead of asking to try again.
- A TrustTunnel device without a restart of xray. Adding or deleting a TrustTunnel device, switching TrustTunnel on or
  off for it — the gateway xray takes the change on the fly, only the TrustTunnel server restarts; the open
  connections of a device taken off go at once. When they could not be cut (no `ss` on the server or the kernel
  cannot do it), xray restarts as before, but after the panel’s answer. Moving a TrustTunnel device to "block" still
  restarts xray.
- A `tt://` key on a computer: "Exits" → "Keys and subscriptions" no longer refuses a key by its beginning ("Format not
  recognised", "Add" off). `tt://` keys, Hysteria2, Shadowsocks, Trojan, VMess and the TOML config of TrustTunnel go
  to the server’s check: whether the key fits, the server says — with its own reason. A text in which the server found
  a subscription link (on a line of its own or in a line with words: "Subscription link: https://…") is added as that
  link; two links or a link next to a key — "Paste one subscription link".
- "Clear" in the events: in "Overview" — on the "Events" card (next to "All events") and in the "Events" part. The
  shown events leave the list in all tabs and on all devices, new ones appear as they come. An outage going on (the
  server offline or not reaching Russian addresses) stays in the list until it ends. The server’s events and the
  journal are not deleted, the bot works as before. From SSH — `kaskadctl gw events clear`.
- An exit group’s name at once: "Exits › Groups" → "⋯" → "Rename" — the new name in the head of the card at once,
  without "Save" (the old one stayed there until the members were saved); unsaved edits stay in place. The same in
  "Domestic groups".

**3.3.7.17 — исправление: в ключах и подписке — домен сервера, а не IP**

- Если адрес для клиентов определился сам и это IP, на который указывает домен сайта с действующим сертификатом, ключи, QR и подписка теперь отдают домен. Адрес, заданный вручную (`kaskadctl gw host`), не меняется. В 3.3.7.18 правило доделано (выше): домен доходит до самих ключей, а там, где нужен IP узла (выдача по нескольким IP, свои адреса узла, сертификат для IP), снова IP, а не домен.

*In English.* **3.3.7.17 — fix: the keys and the subscription carry the server’s domain, not the IP**

- When the address for clients was found by itself and it is an IP the site’s domain with a valid certificate points to, the keys, QR codes and the subscription now give the domain. An address set by hand (`kaskadctl gw host`) stays. In 3.3.7.18 the rule is finished (above): the domain reaches the keys themselves, and where the node’s IP is needed (the hand-out over several IPs, the node’s own addresses, the certificate for the IP) it is the IP again, not the domain.

**3.3.7.16 — IPv6 для устройств, TrustTunnel (вход и выход) и общий порт 443, группы пользователей и шаблоны, выдача по нескольким IP, «Группы» и «Все выходы» в мс и Мбит/с, «мимо выходов» только с согласием**

- IPv6 для устройств: «Настройки › Шлюз» → «IPv6 для устройств» → «Настроить…» (по умолчанию выключено). Устройства
  WireGuard, AmneziaWG, OpenVPN, OpenConnect и IKEv2 получают адрес IPv6 внутри туннеля — открываются и сайты только с
  IPv6. IPv6 идёт тем же путём, что IPv4: напрямую — с IPv6 сервера, через выход — только когда проба IPv6 через этот
  выход прошла. Где у пути IPv6 нет (выход без IPv6, ключи AmneziaWG, группа «по соединениям»), он закрыт: устройство
  сразу берёт IPv4, утечки нет. До «Применить» — «Что изменится»; OpenVPN перезапустится один раз, при первом
  включении. Устройствам WireGuard, AmneziaWG и OpenVPN желательно выдать настройки заново (метка «ждёт настроек»
  пунктиром, «для IPv6»): прежние работают по IPv4. L2TP, PPTP и SSTP IPv6 не получают. Командная строка —
  `kaskadctl gw v6 show` и `gw v6 off --yes`, MCP — `gateway_v6_show` и `gateway_v6_off`; включают в панели.
- Утечка IPv6 у OpenConnect и IKEv2 закрыта всегда, и при выключенном «IPv6 для устройств»: оба протокола дают
  устройству адрес IPv6 и забирают весь его IPv6 в туннель, а сервер этот IPv6 никуда не пересылает — собственный IPv6
  устройства (от его провайдера) больше не идёт мимо сервера. Устройствам достаточно переподключиться. У L2TP, PPTP и
  SSTP в карточке протокола и при выдаче — «Собственный IPv6 устройства идёт мимо сервера — отключите IPv6 на
  устройстве или выберите WireGuard». На сервере с выключенным IPv6 защиты нет — выдача OpenConnect и IKEv2 так и пишет.
- Новый протокол TrustTunnel (от AdGuard): «Протоколы» → TrustTunnel → «Установить». TLS поверх TCP на своём порту, с
  «HTTP/3» (включён по умолчанию) — вторая ссылка по UDP на том же номере. Устройству — ссылка `tt://` и QR,
  компьютеру — ещё файл `.toml` для консольной программы; в подписку TrustTunnel не входит: ссылку дают «Выдать
  настройки» в панели и страница пользователя `/p/`. В окне «Как подключить…» — TrustTunnel (Android, iPhone, Mac; у
  iPhone и Mac — «Нет в App Store России — нужен Apple ID другой страны»), TrustTunnel CLI (Windows, Linux, Mac) и
  FreeTunnel («Сторонняя программа (не AdGuard)…»). Сертификат — копия сертификата домена, без домена —
  самоподписанный, он в самой ссылке. Маршруты устройств, правила и выходы — как у SOCKS5. Программу сервера Kaskad
  скачивает при установке и проверяет её подпись; серверы x86_64 и aarch64. Командная строка —
  `kaskadctl gw inbound install tt` и `gw tt show`, MCP — `gateway_tt_show`.
- Вход TrustTunnel без устройств не запускается и поломкой не считается. Пока у него нет ни одного устройства,
  служба стоит, а в «Протоколах» панели, на «Схеме», в меню SSH, в `kaskadctl gw inbound list`, `gw status` и
  `gw tt show` — «ждёт первого устройства», в боте — «⏳ ждёт первого устройства»; «Обзор» и `kaskadctl gw check`
  проблемы не показывают. Первое устройство запускает службу, отзыв последнего снова её останавливает, и после
  перезагрузки она не стартует. Вход с устройствами не поднялся — «НЕ работает», как у других протоколов; служба,
  которая падает при каждом запуске, перезапускается не больше 10 раз в минуту.
- Выход TrustTunnel: ключ `tt://` или конфиг TOML клиента TrustTunnel — вставкой в «Выходы» → «Добавить ключ», в
  `kaskadctl gw exit-add` или в MCP `exit_add` (TOML превращается в `tt://`; из подписки выходов берутся только ключи
  `tt://`). На каждый ключ на сервере работает своя программа-клиент, а в группах, балансировке и проверках такой
  выход — как VLESS. До 8 выходов TrustTunnel на сервер.
- Общий порт 443: «Настройки › Домен и сайт» → «Общий порт 443» — несколько протоколов на одном TCP 443, разбор по
  имени сервера: имя домена — к VLESS TLS и сайту за ним, как сейчас, имя TrustTunnel — к TrustTunnel, остальное — к
  прежнему хозяину 443 (VLESS TLS или Reality). UDP 443 остаётся у Hysteria2. Включается только в панели, после окна
  «Включить общий порт 443?»; выданные ссылки не меняются. Потом в настройках TrustTunnel — «TrustTunnel на 443»
  (устройства TrustTunnel получат метку «ждёт настроек» — выдайте им настройки заново). Если 443 держит сам сайт —
  отказ словами; упавший разборщик сторож перезапускает в течение минуты. Перед откатом версии —
  `kaskadctl site shared443 off`, затем `kaskadctl gw tt-down`; состояние — `kaskadctl site shared443 status`, MCP —
  `site_shared443_status` и `site_shared443_off`.
- Группы пользователей: «Пользователи и устройства» → «Группы» → «Список групп». У группы — свой путь трафика («Куда»:
  «Через выходы», «Напрямую» или «Блок», «Если выходы недоступны», «Российские сайты») и подписка из шаблона; у
  пользователя в маршруте — «как у группы», у имени — метка группы. Пользователь — не больше чем в одной группе, своё у
  пользователя и устройства сильнее; до 50 групп. «Путь и подписка» группы — карта пути по устройствам участников.
  Пропал шаблон или группа из пути — «Куда» становится блоком, бот присылает «⛔ Путь трафика сломан» (выключается в
  «Уведомлениях»). Просмотр из командной строки — `kaskadctl gw ugroup list` и `gw ugroup show`, MCP — `ugroups_list`.
- Шаблоны: «Пользователи и устройства» → «Группы» → «Шаблоны». Шаблон хранит разделы «Путь трафика» и (или) «Подписка»
  и выдаётся группе, пользователю или устройству связью: правка шаблона доходит до всех, кому он выдан, «Отвязать»
  оставляет значения своими. Встроенные — «Всё через выходы», «Россия напрямую», «Подписка: VLESS, затем AmneziaWG» —
  выдаются копией. В окне «Выдать шаблон «…»» — «Кому выдать», «Что изменится» по устройствам и «Выдать доступ к
  протоколам (один раз)». Подписка шаблона — «Название подписки» и «Строки по порядку» (до 12); у пользователя её
  правят в окне «Как подключить…». Везде видно, откуда значение: «своё», «из шаблона «…»», «через группу «…»», «как по
  умолчанию». Командная строка — `kaskadctl gw template list | show | issue | unlink` и `gw cfg show`, MCP —
  `templates_list`, `template_show`, `template_issue`, `template_unlink`, `cfg_show`.
- Выдача по нескольким IP («Настройки › Сервер › Адреса»): у IPv4, как у IPv6, — «Принимать и выдавать», «Только
  принимать» и «Не принимать», у адресов — постоянные номера, строка «Выдача». «Как раздавать»: «Один адрес», «Микс по
  пользователям» (по умолчанию: каждому пользователю — свой адрес из выдаваемых, его файлы и подписка — на нём) или
  «Все списком». После обновления остальные IPv4 — «Только принимать»: никто не переезжает. Адрес закрепляется у
  устройства, пользователя и группы («Адрес» → «Закрепить адрес», там же «Строки IPv6»); строка подписки — протокол и
  адрес: «Как выдача пользователя», «Адрес для клиентов», «Адрес N», «Все адреса», «IPv6», протокол можно повторить с
  другим адресом. Строки IPv6 — у любого протокола подписки. Файлы и QR — на адресе пользователя; разошлись — «адрес
  в настройках сменился — выдайте заново». VLESS TLS, SSTP, IKEv2, а Hysteria2 и OpenConnect с доменом — всегда на
  адресе для клиентов. Бот — «📍 Закреплённый адрес не выдаётся». Командная строка — `kaskadctl gw addresses role`,
  `give`, `pin`, `v6` и команды блока «Выход» — `direct`, `out`, `spread`, `reset`; MCP — `gateway_addresses_role`,
  `gateway_addresses_give`, `gateway_addresses_pin`, `gateway_addresses_v6`, `gateway_direct`, `gateway_out`,
  `gateway_spread`, `gateway_addresses_reset`, `sub_recipe_set`.
- Сторож «замолчал»: когда подключения принимают хотя бы два адреса одного семейства, Kaskad считает соединения по
  адресам. Адрес, на котором трафик пропал в то время суток, когда он обычно занят (20 мин тишины, на адресе не меньше
  2 устройств, учёт не меньше 7 дней), убирается из выдачи (подписки возьмут другой адрес при обновлении) — в ленте
  событий и в боте «Замолчал …». Адрес для клиентов и последний выдаваемый IPv6 сторож не убирает. Включён по
  умолчанию; вернуть адрес — `kaskadctl gw addresses back <IP>` (MCP `gateway_addresses_back`); чтобы сторож не
  убирал адреса из выдачи, а только сообщал, — `kaskadctl gw addresses give --drop-dark off`. И смена адреса подписки
  раз в N дней (от 1 до 90): `kaskadctl gw addresses give --rotate N` (`off` — выключить), в MCP — поле `rotate`:
  подписки сами берут новый адрес, файлы и QR не меняются.
- «Выходы › Группы» — в единицах: отклик в мс, мелко «обычно … мс», если сейчас хуже обычного больше чем на 20%; у
  способа «По скорости» — приём и отдача, «↓ … · ↑ … Мбит/с». Тест скорости меряет теперь и отдачу, в том же бюджете
  трафика (плановый — не больше четверти загрузки). Выход без замера до первого теста считается средним по измеренным
  («ждёт теста скорости»); без замеров совсем — «скорость ещё не измерялась — до теста поровну», а при выключенном
  тесте — ещё «Включить тест скорости». Строки уровня — всегда по рядам Р1 → Р2 → Р3; экран сам обновляется раз в
  10 с, строки плавно переезжают, раскрытое и фокус остаются, во время правки — «Порядок обновился · показать». Снятые
  сторожем — «Сняты сторожем · N» с причиной и временем и кнопкой «Вернуть».
- «Измерить скорость всех» — у уровня со способом «По скорости», когда замеров нет или они устарели: сервер меряет
  выходы по очереди, по одному. В строках — «в очереди · N», «меряю… ↓ … Мбит/с» живой цифрой, итог или «не удалось —
  …», сверху — «Измерено N из M» и «Остановить». Можно уйти со страницы — замеры идут на сервере; во время замера строки
  обновляются раз в 2 с. Сверх дневного бюджета тестов — предупреждение и «Измерить всё равно». Командная строка —
  `kaskadctl gw speedtest-all <группа>`, `gw speedtest-status` и `gw speedtest-stop`, MCP — `speedtest_all`,
  `speedtest_status`, `speedtest_stop`.
- «Выходы › Все выходы»: столбцы «Выход · Адрес · IP · Состояние · Тип · Группа · Отклик · Активность». Адрес —
  своим столбцом, из имени он убран (автоимя AmneziaWG — без адреса, имя, заданное вами, — как есть); «IP» — IPv4 или
  IPv6 по адресу выхода, у имени-домена — по тому, куда оно указывает, иначе «имя». Над таблицей рядом с «Все ·
  Работают · С проблемой» — «IPv4» и «IPv6» с числами (ничего не выбрано — видны все); выбор помнится в этом
  браузере. На телефоне адрес и IP — второй строкой под именем.
- Командная строка: маршрут мимо выходов — только с согласием. `kaskadctl gw user route … direct`,
  `gw device route … direct`, `--fail direct` и `inherit`, который ведёт мимо выходов, теперь без `--direct-ok`
  отказывают с кодом 3: команда показывает, какие устройства пойдут мимо выходов, и ничего не записывает. То же при
  создании: `gw user add … --route direct` и `gw device add … --route direct` (или `--fail direct`) — только с
  `--direct-ok`. В MCP — параметр `direct_ok=true` у `user_route`, `device_route`, `user_add`, `device_add`; в панели
  спрашивает окно «Пускать напрямую?». Скрипты, которые так пишут маршрут, — добавьте `--direct-ok`.
- Согласие нужно и для пользователя без устройств. `gw user route … direct` (и `--fail direct`, и `inherit`) для
  пользователя, у которого нет устройств или у каждого свой маршрут, тоже без `--direct-ok` отказывает с кодом 3 —
  его новые устройства без своего маршрута пошли бы мимо выходов. То же для группы пользователей: путь «напрямую» или
  участники без устройств в группе с таким путём — только с согласием. И для шаблона: сохранение или выдача шаблона с
  таким путём пользователю без устройств — тоже только с согласием; «Что изменится» и `gw template issue` без `--yes`
  сразу называют таких пользователей.
- Маршрут узла по умолчанию мимо выходов — тоже только с согласием: `gw route direct` и `--fail direct` — с
  `--direct-ok`, в MCP `default_route_set` — `direct_ok=true`, в панели и на «Схеме» спрашивает окно «Пускать
  напрямую?» (раньше «Схема» только предупреждала). Мастер установки не спрашивает: выбор «Напрямую» на его экране —
  и есть согласие (только пока мастер открыт: `kaskadctl setup step route` после его конца отказывает).
- Группа выходов с «Если все выходы недоступны» → «С сервера напрямую» — тоже только с согласием. Маршрут в такую
  группу, перенос выхода в неё (`gw exit-move`) и удаление группы с переводом пользователей «напрямую» или в такую
  группу (`gw group-del`) без `--direct-ok` отказывают с кодом 3 и называют, кто пойдёт мимо выходов; в MCP —
  `direct_ok=true` у `exit_move`, `exit_move_role`, `group_delete`. В панели сохранение такой группы, перенос и
  удаление спрашивают окно «Пускать напрямую?», а полоса «Что изменится» называет их ещё до «Сохранить».
- Меню SSH спрашивает согласие цифрами. Маршрут пользователя или устройства «напрямую»: меню показывает, кто пойдёт
  мимо выходов, и спрашивает «1) Да, пускать напрямую 2) Нет»; «Нет» — не ошибка: «Маршрут «…» не изменён». Маршрут
  узла по умолчанию — так же: «1) Да, мимо выходов 2) Нет, не менять».
- VLESS-выходы больше не снимаются, когда observatory шлюза замолкает (после перезапуска xray, при частоте «Редко»,
  «Лениво» или «Свой интервал»): после 40 с без новых проверок выход проверяет своя проба через тот же выход.
  Отвечает — выход работает и не помечается «нестабилен»; не отвечает минуту — снимается сразу (не позже чем через
  70 с при любой частоте). xray, который падает после каждого запуска, снимает свои выходы примерно за минуту.

*In English.* **3.3.7.16 — IPv6 for devices, TrustTunnel (inbound and exit) and the shared port 443, user groups and templates, hand-out over several IPs, "Groups" and "All exits" in ms and Mbps, "past the exits" only with consent**

- IPv6 for devices: "Settings › Gateway" → "IPv6 for devices" → "Set up…" (off by default). Devices of WireGuard,
  AmneziaWG, OpenVPN, OpenConnect and IKEv2 get an IPv6 address inside the tunnel — sites with IPv6 only open too.
  IPv6 takes the same path as IPv4: direct — from the server’s IPv6, through an exit — only once an IPv6 probe through
  that exit has passed. Where a path has no IPv6 (an exit without IPv6, AmneziaWG keys, a group "per connection"), it
  is closed: the device takes IPv4 at once, nothing leaks. Before "Apply" — "What will change"; OpenVPN restarts once,
  at the first switch-on. WireGuard, AmneziaWG and OpenVPN devices had better get their settings again (the dashed
  mark "waits for settings", "for IPv6"): the old ones work over IPv4. L2TP, PPTP and SSTP get no IPv6. Command line —
  `kaskadctl gw v6 show` and `gw v6 off --yes`, MCP — `gateway_v6_show` and `gateway_v6_off`; it is turned on in the
  panel.
- The IPv6 leak of OpenConnect and IKEv2 is closed always, with "IPv6 for devices" off as well: both protocols give
  the device an IPv6 address and take all its IPv6 into the tunnel, and the server forwards none of it — the device’s
  own IPv6 (of its provider) no longer goes past the server. Reconnecting the devices is enough. L2TP, PPTP and SSTP
  say in the protocol card and on issue: "The device’s own IPv6 bypasses the server — turn IPv6 off on the device or
  use WireGuard". On a server with IPv6 disabled there is no protection — the issue of OpenConnect and IKEv2 says so.
- A new protocol, TrustTunnel (by AdGuard): "Protocols" → TrustTunnel → "Install". TLS over TCP on its own port; with
  "HTTP/3" (on by default) — a second link over UDP on the same number. A device gets a `tt://` link and a QR, a
  computer also a `.toml` file for the command-line program; TrustTunnel is not in the subscription: the link comes
  from "Issue settings" in the panel and from the user’s page `/p/`. The window "How to connect…" offers TrustTunnel
  (Android, iPhone, Mac; for iPhone and Mac — "Not in the Russian App Store — an Apple ID of another country is
  needed"), TrustTunnel CLI (Windows, Linux, Mac) and FreeTunnel ("Third-party app (not by AdGuard)…"). The
  certificate is a copy of the domain’s one, without a domain — self-signed, inside the link itself. Device routes,
  rules and exits — as with SOCKS5. Kaskad downloads the server program on install and checks its signature; x86_64
  and aarch64 servers. Command line — `kaskadctl gw inbound install tt` and `gw tt show`, MCP — `gateway_tt_show`.
- The TrustTunnel inbound without devices is not started and is not counted as a breakage. While it has no device,
  the service stays stopped, and "Protocols" of the panel, the "Diagram", the SSH menu, `kaskadctl gw inbound list`,
  `gw status` and `gw tt show` say "waiting for the first device", the bot — "⏳ waiting for the first device";
  "Overview" and `kaskadctl gw check` show no problem. The first device starts the service, revoking the last one
  stops it again, and it does not start after a reboot. An inbound with devices that did not come up is "NOT
  running", as with other protocols; a service that crashes on every start restarts at most 10 times a minute.
- A TrustTunnel exit: a `tt://` key or a TOML config of the TrustTunnel client — pasted into "Exits" → "Add key", into
  `kaskadctl gw exit-add` or MCP `exit_add` (TOML turns into `tt://`; an exits subscription gives `tt://` keys only).
  Each key runs its own client program on the server, and in groups, balancing and checks such an exit is like VLESS.
  Up to 8 TrustTunnel exits per server.
- The shared port 443: "Settings › Domain and site" → "Shared port 443" — several protocols on one TCP 443, sorted by
  the server name: the domain name — to VLESS TLS and the site behind it, as now, the TrustTunnel name — to
  TrustTunnel, the rest — to the previous owner of 443 (VLESS TLS or Reality). UDP 443 stays with Hysteria2. It is
  turned on in the panel only, after the window "Turn on shared port 443?"; links already given stay the same. Then the
  settings of TrustTunnel have "TrustTunnel on 443" (TrustTunnel devices get the mark "waits for settings" — issue
  their settings again). If the site itself holds 443 — a refusal in words; a router that went down is restarted by the
  watchdog within a minute. Before rolling back the version — `kaskadctl site shared443 off`, then
  `kaskadctl gw tt-down`; the state — `kaskadctl site shared443 status`, MCP — `site_shared443_status` and
  `site_shared443_off`.
- User groups: "Users & devices" → "Groups" → "Group list". A group has its own traffic path ("Where": "Through
  exits", "Direct" or "Block", "If exits are down", "Russian sites") and a subscription from a template; a user’s route
  says "same as group", the name has the mark of the group. A user is in one group at most, a user’s or a device’s own
  setting is stronger; up to 50 groups. "Path and subscription" of a group — the map of the path over the members’
  devices. A template or a group of the path is gone — "Where" becomes a block, the bot sends "⛔ The traffic path is
  broken" (turned off in "Notifications"). Viewing from the command line — `kaskadctl gw ugroup list` and
  `gw ugroup show`, MCP — `ugroups_list`.
- Templates: "Users & devices" → "Groups" → "Templates". A template keeps the sections "Traffic path" and/or
  "Subscription" and is given to a group, a user or a device as a link: an edit of the template reaches everyone it is
  given to, "Unlink" keeps the values as their own. The built-in ones — "All through exits", "Russian sites direct", "VLESS,
  then AmneziaWG" — are given as a copy. The window "Give the template “…”" has "Give to", "What will change" by
  device and "Give access to protocols (once)". The subscription of a template — "Subscription name" and "Lines in
  order" (up to 12); for a user it is edited in the window "How to connect…". Everywhere you see where a value comes
  from: "own", "from the template “…”", "through the group “…”", "as by default". Command line —
  `kaskadctl gw template list | show | issue | unlink` and `gw cfg show`, MCP — `templates_list`, `template_show`,
  `template_issue`, `template_unlink`, `cfg_show`.
- Hand-out over several IPs ("Settings › Server › Addresses"): IPv4, like IPv6, has "Accept and hand out", "Accept
  only" and "Don’t accept", the addresses have permanent numbers, the row "Hand-out". "How to hand out": "One
  address", "Mix by users" (the default: each user gets an own address of the handed-out ones, the user’s files and
  subscription are on it) or "All listed". After the update the other IPv4 are "Accept only": nobody moves. An address
  is pinned to a device, a user and a group ("Address" → "Pin an address", there also "IPv6 rows"); a line of the
  subscription is a protocol and an address: "As the user’s hand-out", "Client address", "Address N", "All
  addresses", "IPv6", a protocol can repeat with another address. IPv6 lines — for any protocol of the subscription.
  Files and QR — on the user’s address; if they differ — "the address in the settings changed — issue again". VLESS
  TLS, SSTP, IKEv2, and Hysteria2 and OpenConnect with a domain are always on the client address. The bot — "📍 A
  pinned address isn’t handed out". Command line — `kaskadctl gw addresses role`, `give`, `pin`, `v6` and the
  commands of the block "Exit" — `direct`, `out`, `spread`, `reset`; MCP — `gateway_addresses_role`,
  `gateway_addresses_give`, `gateway_addresses_pin`, `gateway_addresses_v6`, `gateway_direct`, `gateway_out`,
  `gateway_spread`, `gateway_addresses_reset`, `sub_recipe_set`.
- The watchdog "went silent": when at least two addresses of one family take connections, Kaskad counts the
  connections by address. An address whose traffic is gone at a time of day when it is usually busy (20 min of quiet,
  at least 2 devices on it, at least 7 days of counting) is taken out of the hand-out (subscriptions take another
  address on refresh) — the event feed and the bot say "Went silent: …". The client address and the last handed-out
  IPv6 are never taken out. On by default; to give an address again — `kaskadctl gw addresses back <IP>` (MCP
  `gateway_addresses_back`); for the watchdog only to report and not to take addresses out of the hand-out —
  `kaskadctl gw addresses give --drop-dark off`. And a change of the subscription address every N days (1 to 90):
  `kaskadctl gw addresses give --rotate N` (`off` turns it off), MCP — the field `rotate`: subscriptions take the new
  address themselves, files and QR stay.
- "Exits › Groups" in units: latency in ms, small "usually … ms" when it is now worse than usual by more than 20%;
  the method "By speed" — download and upload, "↓ … · ↑ … Mbps". The speed test now measures upload too, in the same
  traffic budget (a planned one uploads at most a quarter of its download). An exit without a measurement counts as
  the mean of the measured ones until its first test ("awaiting a speed test"); with no measurements at all — "speed
  not measured yet — equal shares until the test", and with the test off also "Turn on the speed test". The rows of a
  level are always in the order R1 → R2 → R3; the screen refreshes by itself every 10 s, rows move smoothly, what is
  open and the focus stay, during an edit — "Order updated · show". Taken out by the watchdog — "Taken out by checks ·
  N" with the reason and time and the button "Return".
- "Measure all speeds" — at a level with the method "By speed" when there are no measurements or they are old: the
  server measures the exits one by one. The rows show "queued · N", "measuring… ↓ … Mbps" live, the result or
  "failed — …", the top — "Measured N of M" and "Stop". You can leave the page — measuring runs on the server; while it
  runs the rows refresh every 2 s. Over the daily test budget — a warning and "Measure anyway". Command line —
  `kaskadctl gw speedtest-all <group>`, `gw speedtest-status` and `gw speedtest-stop`, MCP — `speedtest_all`,
  `speedtest_status`, `speedtest_stop`.
- "Exits › All exits": the columns "Exit · Address · IP · State · Type · Group · Latency · Activity". The address
  has its own column and is out of the name (an automatic AmneziaWG name — without the address, a name you gave — as
  is); "IP" — IPv4 or IPv6 by the exit’s address, for a name (domain) — by where it points, otherwise "name". Above
  the table next to "All · Working · With problems" — "IPv4" and "IPv6" with counts (nothing chosen — all are shown);
  the choice is remembered in this browser. On a phone the address and IP are a second line under the name.
- Command line: a route past the exits only with consent. `kaskadctl gw user route … direct`,
  `gw device route … direct`, `--fail direct` and an `inherit` that goes past the exits now refuse with code 3 without
  `--direct-ok`: the command lists the devices that would go past the exits and writes nothing. The same on creation:
  `gw user add … --route direct` and `gw device add … --route direct` (or `--fail direct`) need `--direct-ok`. MCP —
  `direct_ok=true` of `user_route`, `device_route`, `user_add`, `device_add`; the panel asks in the window "Go direct?".
  Scripts that write such routes — add `--direct-ok`.
- The consent is needed for a user without devices too. `gw user route … direct` (and `--fail direct`, and `inherit`)
  of a user with no devices, or with each on its own route, refuses with code 3 without `--direct-ok` too — the
  user's new devices without an own route would go past the exits. The same for a group of users: a path "direct", or
  members without devices in a group with such a path — only with consent. And for a template: saving or issuing a
  template with such a path to a user without devices — only with consent too; "What will change" and
  `gw template issue` without `--yes` name such users at once.
- The node's default route past the exits — only with consent as well: `gw route direct` and `--fail direct` need
  `--direct-ok`, MCP `default_route_set` — `direct_ok=true`, the panel and the "Diagram" ask in the window "Go
  direct?" (the "Diagram" only warned before). The setup wizard does not ask: choosing "Direct" on its screen is the
  consent (only while the wizard is open: `kaskadctl setup step route` after it refuses).
- An exit group with "If all exits are down" → "Directly from the server" — only with consent as well. A route into
  such a group, moving an exit into it (`gw exit-move`) and deleting a group with its users moved "direct" or into
  such a group (`gw group-del`) refuse with code 3 without `--direct-ok` and name who would go past the exits; MCP —
  `direct_ok=true` of `exit_move`, `exit_move_role`, `group_delete`. In the panel saving such a group, a move and a
  deletion ask in the window "Go direct?", and the strip "What will change" names them before "Save".
- The SSH menu asks for the consent with numbers. A user's or a device's route "direct": the menu shows who goes past
  the exits and asks "1) Yes, send it directly 2) No"; "No" is not an error: "The route of “…” is not changed". The
  node's default route — the same way: "1) Yes, past the exits 2) No, keep it".
- VLESS exits are no longer taken down when the gateway's observatory goes silent (after an xray restart, at "Rare",
  "Lazy" or "Custom interval"): after 40 s with no new checks the exit is checked by its own probe through the same
  exit. It answers — the exit works and is not marked "unstable"; no answer for a minute — taken down at once (within
  70 s at any frequency). An xray that crashes after every start takes its exits down in about a minute.

**3.3.7.15 — настройки протокола одним окном (порт, MTU, TLS), безопасное применение с откатом через 2 мин, «ждут новых настроек» у всех протоколов, сеть шлюза, «Адреса сервера» с IPv6, «Разложить заново»**

- «Протоколы» → у протокола «Настройки»: порт, «MTU клиента» (WireGuard и AmneziaWG) и «Версии TLS» (VLESS TLS, SSTP,
  OpenConnect) — в одном окне и одним применением. До «Применить» — «Что изменится»: что перезапустится, какие
  устройства не подключатся до новой выдачи настроек, кому их желательно выдать заново, предупреждения. После — «Вернуть
  прежние»: всё последнее применение одним действием; если возврат оборвёт другие подключения (перезапуск общей службы)
  или ваше собственное — сначала спросит. MTU — от 1280 до предела сервера (MTU его сетевой карты, но не
  больше 1400, минус 80 байт заголовков и S4), меняется на ходу, без перезапуска; выше предела — отказ словами. Версии
  TLS: «1.2 и 1.3», «только 1.3», «только 1.2» (у VLESS — первые две); у SSTP на «только 1.3» — предупреждение «Windows
  10 и MikroTik могут не подключиться». Ссылки и файлы устройств от версии TLS не меняются. Сменили порт, а за 10 мин
  после выдачи никто не подключился — строка протокола спросит «порт закрыт у хостера?».
- Безопасное применение. Вы открыли панель или SSH через протокол, который меняете (WireGuard, AmneziaWG, OpenVPN и
  другие, где устройство получает адрес в туннеле), — подтверждение предупредит: «Вы подключены через WireGuard: после
  применения связь может оборваться», а рядом будет «Скачать мои новые настройки». У VLESS, SOCKS5 и Hysteria2 сервер
  этого не видит, поэтому при смене порта или TLS — строка «Если вы открыли панель через VLESS, SOCKS5 или Hysteria2
  этого сервера, связь может оборваться» и кнопка «Применить с откатом через 2 мин». Пока сервер ждёт, над разделами
  панели — полоса с остатком времени, «Подтвердить» и «Вернуть прежние»; из SSH — `kaskadctl gw pending confirm`. Не
  подтвердили за 2 мин — настройки возвращаются сами, в ленте событий и в боте: «Настройки WireGuard возвращены:
  подтверждения за 2 мин не было». Перезагрузка сервера в эти 2 мин ожидание не теряет. Так же меняется и сеть шлюза.
- «Ждут новых настроек» — у всех протоколов: после смены порта, MTU, сети шлюза или S4. В «Пользователях» у устройства —
  метка «ждёт настроек»: заливкой — «не подключится — выдайте заново», пунктиром — «желательно выдать заново», с
  причиной («сменился порт», «сменился MTU», «сменилась сеть шлюза»); фильтр «Ждут настроек». На «Обзоре» — «WireGuard:
  2 устройства ждут новых настроек» с именами и ссылкой в «Пользователи», в боте — «⏳ SSTP: ждут новых настроек — …»:
  там только те, кто не подключится. Метку снимает новая выдача настроек: «Выдать настройки» в панели, «Скачать .conf»
  (или другой файл настроек) на странице пользователя или свои новые настройки, скачанные перед применением;
  «Показать настройки» на странице и обновление подписки выдачей не считаются. «Сменился порт» снимает и первое подключение устройства на новом порту; у
  WireGuard и SOCKS5 — только новая выдача (подключённое устройство WireGuard само переходит на новый порт, а в его
  сохранённых настройках остаётся прежний). Прежний порт возвращайте кнопкой «Вернуть прежние»: после нового
  применения со старым портом метка у WireGuard и SOCKS5 остаётся.
- Сеть шлюза меняется в панели: «Настройки › Шлюз» → «Сеть шлюза» → «Сменить». В окне «Сменить сеть шлюза» — любая
  10.X.0.0/16, 172.16–31.X.0.0/16 или 192.168.0.0/16 (с предупреждением: она совпадёт с домашними сетями многих
  клиентов); сети, занятые на сервере (Docker, другой VPN), отмечены и не выбираются. «Что изменится»: WireGuard и
  AmneziaWG не подключатся до новой выдачи настроек, у MikroTik на SSTP, L2TP и PPTP до неё пропадёт DNS через туннель,
  остальные устройства переподключатся сами, переадресации на устройства сдвинутся вместе с их адресами. После —
  «Вернуть прежнюю сеть». Ключ выхода WireGuard или AmneziaWG с той же сетью, что у шлюза, по-прежнему не добавляется,
  но теперь рядом кнопка «Сменить сеть шлюза на 10.78.0.0/16». Из командной строки сеть при устройствах больше не
  меняется — Kaskad отправляет в панель; сеть вне 10.0.0.0/8, 172.16.0.0/12 и 192.168.0.0/16 не принимается.
- «Настройки › Сервер › Адреса» — страница «Адреса сервера»: IPv4 и IPv6 сервера и их роли — сначала полосой, столбец на
  адрес, затем списком. У IPv6 видно «авто · может смениться», «устаревает: хостер сменил префикс», «IPv6 есть, маршрута
  наружу нет», «наружу виден как …», «в AAAA-записи»; «Проверить заново» — проверка сейчас. «Приём» — у каждого адреса:
  у IPv4 «Принимать» или «Не принимать» (это прежний «Приём подключений»), у IPv6 — «Принимать и выдавать», «Только
  принимать» (по умолчанию, как раньше) или «Не принимать»: раньше IPv6 не ограничивался. SSH, порт 80 и пробросы
  открыты на всех адресах. Адреса из записей домена панели и своего сайта и из AAAA-записи домена, который получают
  устройства, закрываются только после подтверждения со списком «Что изменится»; адрес для клиентов — только после
  выбора другого. Хостер сменил префикс IPv6 — в ленте событий и в боте «Префикс IPv6 сменился: … → …», на странице —
  «Перенести роль на …».
- Там же блок «Выход» (только IPv4). «Сайты видят:» — с какого адреса уходит трафик устройств «напрямую», мимо выходов;
  «Напрямую — с адреса» — выбрать его, один на все протоколы. У каждого IPv4 — «Для выхода»: да или нет, можно ли с него
  ходить «напрямую» и к выходам. Снять «для выхода» с адреса маршрута можно с подтверждением — «напрямую» и выходы
  переедут на другой адрес; другого нет — отказ словами. «Разнести выходы по адресам»: выходам без своего адреса —
  адреса «для выхода» поровну; выходы со своим адресом не двигаются, нужно хотя бы два таких адреса. Вернуть выход на
  прежний путь — «по маршруту системы». «Сбросить выбор» снимает «для выхода», «напрямую» и строку IPv6, приём не
  меняет. Собственный трафик сервера (обновления, бот) идёт с адреса маршрута.
- IPv6 строкой в подписке: у IPv6 «Принимать и выдавать» — после всех строк IPv4 подписка получает такие же строки на
  этот IPv6, с « · IPv6» в конце имени: у VLESS Reality, Hysteria2 и `amneziawg://` для WireGuard и AmneziaWG. Файлы и
  QR — по IPv4, строки IPv4 — первыми, как раньше. Выдаётся только IPv6, у которого есть путь наружу и который снаружи
  виден самим собой. Включение и выключение перезапускают xray: VLESS Reality начинает или перестаёт слушать IPv6.
  Hysteria2 с маскировкой и AmneziaWG на движке «программа» получают строку, только если этот IPv6 — адрес маршрута
  IPv6.
- «Разложить заново» — в строке «Уровни» группы («Выходы › Группы» и «Выходы › Внутренние группы»): устройства группы
  раскладываются по выходам сейчас, как при «Ночной перебалансировке», не дожидаясь ночи. До нажатия — «сейчас» и
  «после» по выходам и кто переедет; «Открытые соединения доживут; у переехавших сайты увидят другой адрес — банки и
  почта могут попросить войти заново». Итог — в ленте событий: «устройства разложены заново — …». Нет связи у сервера —
  «Раскладка заморожена…»; в группе «по соединениям» раскладывать нечего.
- SSH-меню 17 → 1 → протокол → «Сменить порт»: сначала «Что изменится», затем «1) Применить 2) Отмена», у VLESS и SOCKS5
  — ещё «Применить с откатом через 2 мин». После смены в карточке протокола — «Вернуть прежние настройки». Если сервер
  ждёт подтверждения — «1) Оставить новые настройки 2) Вернуть прежние сейчас» без выбора по умолчанию, с отсчётом
  («Выбор (осталось 1:59):»); не ответили — настройки вернутся сами. MTU и TLS — в панели. Бот пишет «ждут новых
  настроек» по всем протоколам и сам присылает, что настройки вернулись или не вернулись и что сменился префикс IPv6.
  Новое в этом выпуске настраивается в панели: новых инструментов MCP нет, прежние `inbound_port`, `gateway_addresses` и
  `gateway_addresses_in` работают, как раньше; адрес из A-записи домена `gateway_addresses_in` не закрывает — это
  подтверждают в панели или `kaskadctl gw addresses in … --yes`.
- Защита IPv6: пока включён IKEv2, сервер не пересылает IPv6, пришедший из IPsec, — закрыта возможная утечка IPv6
  клиентов IKEv2 мимо выхода. `kaskadctl gw check` следит и за этим правилом.

*In English.* **3.3.7.15 — protocol settings in one window (port, MTU, TLS), safe apply with a rollback in 2 min, "waiting for new settings" for every protocol, the gateway network, "Server addresses" with IPv6, "Regroup"**

- "Protocols" → "Settings" of a protocol: the port, the "Client MTU" (WireGuard and AmneziaWG) and the "TLS versions"
  (VLESS TLS, SSTP, OpenConnect) — in one window and one apply. Before "Apply" — "What will change": what restarts,
  which devices won’t connect until their settings are issued again, which had better get them again, warnings. After it
  — "Restore previous": the whole last apply in one action; if the restore cuts other connections (a restart of a
  shared service) or your own, it asks first. MTU is from 1280 up to the server’s limit (the MTU of its
  network card, at most 1400, minus 80 bytes of headers and S4) and changes on the fly, without a restart; above the
  limit — a refusal in words. TLS versions: "1.2 and 1.3", "1.3 only", "1.2 only" (VLESS has the first two); SSTP on
  "1.3 only" warns "Windows 10 and MikroTik may fail to connect". Device links and files don’t depend on the TLS
  version. The port changed and nothing connected within 10 min of the issue — the protocol row asks "is the port closed
  at the hoster?".
- Safe apply. When you opened the panel or SSH through the protocol you change (WireGuard, AmneziaWG, OpenVPN and the
  others where a device gets an address in the tunnel), the confirmation warns: "You are connected through WireGuard:
  the link may drop after the change", with "Download my new settings" next to it. With VLESS, SOCKS5 and Hysteria2 the
  server can’t see it, so a change of the port or TLS gets the line "If you opened the panel through VLESS, SOCKS5 or
  Hysteria2 of this server, the connection may drop" and the button "Apply with a rollback in 2 min". While the server
  waits, a bar over the panel sections shows the time left, "Confirm" and "Restore previous"; from SSH —
  `kaskadctl gw pending confirm`. No confirmation within 2 min — the settings go back by themselves, in the event feed
  and the bot: "The WireGuard settings were reverted: no confirmation within 2 min". A reboot of the server within those
  2 min does not lose the wait. The gateway network is changed the same way.
- "Waiting for new settings" for every protocol: after a change of the port, the MTU, the gateway network or S4. In
  "Users" a device gets the mark "waits for settings": filled — "won’t connect — issue again", dashed — "better to issue
  again", with the reason ("the port changed", "the MTU changed", "the gateway network changed"); the filter "Waiting
  for settings". The "Overview" says "WireGuard: 2 devices wait for new settings" with the names and a link to "Users",
  the bot — "⏳ SSTP: waiting for new settings — …": only the ones that won’t connect. A new issue of the settings takes
  the mark off: "Issue settings" in the panel, "Download .conf" (or another settings file) on the user’s page or your
  new settings downloaded before applying; "Show settings" on the page and a refresh of the subscription are not an issue. "The port changed"
  also goes with the first connection of the device on the new port; for WireGuard and SOCKS5 — only a new issue (a
  connected WireGuard device moves to the new port by itself, while its saved settings keep the old one). Bring the
  old port back with "Restore previous": after a new application with it the mark stays on WireGuard and SOCKS5.
- The gateway network is changed in the panel: "Settings › Gateway" → "Gateway network" → "Change". The window "Change
  the gateway network" takes any 10.X.0.0/16, 172.16–31.X.0.0/16 or 192.168.0.0/16 (with a warning: it matches many
  clients’ home networks); networks taken on the server (Docker, another VPN) are marked and can’t be chosen. "What will
  change": WireGuard and AmneziaWG won’t connect until their settings are given again, MikroTik on SSTP, L2TP and PPTP
  loses DNS through the tunnel until then, the other devices reconnect by themselves, port forwards to devices move with
  their addresses. After it — "Restore the previous network". A WireGuard or AmneziaWG exit key with the same network as
  the gateway is still not added, but now there is the button "Change the gateway network to 10.78.0.0/16" next to it.
  From the command line the network no longer changes while there are devices — Kaskad sends you to the panel; a network
  outside 10.0.0.0/8, 172.16.0.0/12 and 192.168.0.0/16 is not taken.
- "Settings › Server › Addresses" — the page "Server addresses": the IPv4 and IPv6 addresses of the server and their
  roles — first as a bar, a column per address, then as a list. An IPv6 shows "auto · may change", "deprecated: the
  hoster changed the prefix", "IPv6 is here, no route out", "seen outside as …", "in the AAAA record"; "Check again"
  checks now. "Accepting" for each address: an IPv4 — "Accept" or "Don’t accept" (the former "Taking connections"), an
  IPv6 — "Accept and hand out", "Accept only" (the default, as before) or "Don’t accept": before, IPv6 was not limited.
  SSH, port 80 and port forwards stay open on every address. The addresses in the records of the domain of the panel and
  of the own site and in the AAAA record of the domain the devices get are closed only after a confirmation with the
  list "What changes"; the client address — only after another one is chosen. The hoster changed the IPv6 prefix — the
  event feed and the bot say "The IPv6 prefix changed: … → …", the page offers "Move the role to …".
- There, too, the block "Exit" (IPv4 only). "Sites see:" — the address the "direct" traffic of devices leaves from, past
  the exits; "Direct — from" chooses it, one for every protocol. Each IPv4 has "For exits": yes or no, whether "direct"
  traffic and the exits may go from it. "For exits" comes off the route address with a confirmation — "direct" and the
  exits move to another address; with no other one — a refusal in words. "Spread exits over addresses": the exits
  without their own address get the addresses "for exits" evenly; the exits with their own address never move, at least
  two such addresses are needed. An exit goes back to the old way with "by the system’s route". "Reset the choice" takes
  off "for exits", "direct" and the IPv6 line and leaves accepting as it is. The server’s own traffic (updates, the bot)
  goes from the route address.
- An IPv6 line in the subscription: for an IPv6 on "Accept and hand out", after all the IPv4 lines the subscription gets
  the same lines on that IPv6 with " · IPv6" at the end of the name: VLESS Reality, Hysteria2 and `amneziawg://` for
  WireGuard and AmneziaWG. Files and QR stay on IPv4, the IPv4 lines come first, as before. Only an IPv6 with a way out
  that is seen outside as itself is handed out. Turning it on or off restarts xray: VLESS Reality starts or stops
  listening on IPv6. Hysteria2 with the mask and AmneziaWG on the userspace engine get the line only when this IPv6 is
  the source of the IPv6 route.
- "Regroup" in the "Levels" row of a group ("Exits › Groups" and "Exits › Domestic groups"): the devices of the group
  are laid out over its exits now, as by "Night rebalancing", without waiting for the night. Before it — "now" and
  "after" by exits and who moves; "Open connections stay up; for the devices that move, sites will see another address —
  banks and mail may ask to sign in again". The result is in the event feed: "devices regrouped — …". The server is
  offline — "The layout is frozen…"; a "per connection" group has nothing to regroup.
- SSH menu 17 → 1 → a protocol → "Change port": first "What will change", then "1) Apply 2) Cancel", VLESS and SOCKS5
  also have "Apply with a rollback in 2 min". After the change the protocol card has "Return the previous settings".
  When the server waits for a confirmation — "1) Keep the new settings 2) Return the previous ones now" with no default
  choice and a countdown ("Choice (1:59 left):"); no answer — the settings return by themselves. MTU and TLS are in the
  panel. The bot says "waiting for new settings" for every protocol and tells by itself that settings went back or
  failed to, and that the IPv6 prefix changed. The new things of this release are set in the panel: there are no new MCP
  tools, the former `inbound_port`, `gateway_addresses` and `gateway_addresses_in` work as before;
  `gateway_addresses_in` does not close an address of a domain’s A record — that is confirmed in the panel or with
  `kaskadctl gw addresses in … --yes`.
- IPv6 protection: while IKEv2 is on, the server does not forward IPv6 that came out of IPsec — a possible leak of the
  IPv6 of IKEv2 clients past the exit is closed. `kaskadctl gw check` watches this rule too.

**3.3.7.14 — сетка на графиках и исправления после 3.3.7.13: чужие маршруты при удалении ключа AmneziaWG, ключ с доменом этого сервера, порядок в `gw groups`, понятные отказы**

- Графики — с сеткой: линии делений с числами слева, отметки времени — на круглых часах, в полночь или по датам, над
  колонкой чисел — единица («МБ за час», «мс»), у правого края — «сейчас». Шкала одна во всех окнах: «График»
  пользователя и устройства, «Графики» выхода, «Трафик сервера», замер скорости. «Графики» выхода за «90 сут»
  размечены 1-ми числами месяцев («1 окт.»); у молодого выхода, где таких чисел на оси меньше двух, — понедельниками
  или днями.
  Вид панели: «Знакомство с панелью» на телефонах ниже 680 px (360×640, 375×667) — карточка плотнее, над ней видно
  раздел; «Все выходы» на «Крупнее» — «Добавить ключ», которому не хватило места, стоит справа под переключателем вида.
- Удаление ключа AmneziaWG и удаление Kaskad больше не стирают чужие маршруты. Раньше таблица ноги (256 + номер)
  очищалась целиком (`ip route flush`) — вместе с маршрутами администратора, если он настроил в ней маршрутизацию по
  источнику для второго адреса сервера; у второго адреса пропадала исходящая связь. Теперь убираются только маршруты
  Kaskad.
- Ключ VLESS, Hysteria2, Shadowsocks, Trojan или VMess, у которого адрес сервера — домен этого же сервера, не
  добавляется: «адрес сервера в ключе указывает на этот сервер», как у AmneziaWG. Раньше так проверялся только
  IP-адрес. Ключ из подписки, который уже есть в выходах, остаётся.
- `kaskadctl gw groups` печатает выходы в порядке очереди, как «Уровни» в панели: в ручном уровне — по списку
  и с местом («место 1»), в автоматическом — по рядам («ряд 1», «ряд 2») и с откликом, по которому выбирает сервер.
  Раньше при ручном порядке сверху мог стоять не первый выход очереди.
- SSH-меню 17 → 4 → «Приём подключений» → «Несколько адресов»: неверный список (`abc`, `1,2`) получает понятный отказ
  — «abc — не внешний IPv4-адрес…» или «Адреса … на сервере сейчас нет…», как в `kaskadctl gw addresses in`. Раньше
  отвечало «Нет такого пункта».
- Шапка панели на ширине 1100–1199: пока полю поиска не хватает места, оно значком, как на узком экране. Раньше
  подсказка «⌘K» вылезала из поля на «Онлайн» в «Пользователях и устройствах».
- Копия настроек (`.kbk`): адрес для клиентов из копии проверяется при импорте так же, как `kaskadctl gw host`;
  негодный не переносится — сервер определит адрес сам. API панели отвечает 400 на NaN, Infinity и числа за
  пределами ±10^18 вместо внутренней ошибки; лимит квоты выхода — от 0,1 до 1 000 000 ГБ.

*In English.* **3.3.7.14 — a grid on the charts and fixes after 3.3.7.13: foreign routes on removing an AmneziaWG key, a key with the domain of this server, the order of `gw groups`, clear refusals**

- Charts have a grid: tick lines with numbers on the left, time marks on round hours, midnights or dates, the unit over
  the column of numbers ("MB per hour", "ms"), "now" at the right edge. One scale in every window: the "Chart" of a
  user and of a device, the "Charts" of an exit, "Server traffic", the speed test. The "Charts" of an exit over
  "90 days" are marked on the 1st of each month ("Oct 1"); for a young exit with fewer than two of them on the axis —
  on Mondays or days. The panel view: the "Panel tour" on phones lower than 680 px (360×640, 375×667) has a denser card,
  the section shows above it; "All exits" with "Larger" text: "Add key" that does not fit stands on the right under the
  view switch.
- Removing an AmneziaWG key and removing Kaskad no longer wipe foreign routes. The table of a leg (256 + its number)
  was flushed whole (`ip route flush`) — together with the admin's routes when they had set up source routing for a
  second address of the server in it; the second address lost its outgoing traffic. Now only Kaskad's routes go.
- A VLESS, Hysteria2, Shadowsocks, Trojan or VMess key whose server address is a domain of this very server is not
  added: "the server address in the key points to this server", as with AmneziaWG. Before, only an IP address was
  checked. A key of a subscription that is already among the exits stays.
- `kaskadctl gw groups` lists the exits in the order of the queue, as "Levels" in the panel: in a manual level — by its
  list and with the place ("place 1"), in an automatic one — by rows ("row 1", "row 2") and with the response the
  server chooses by. Before, with the manual order the top line could be not the first exit of the queue.
- SSH menu 17 → 4 → "Taking connections" → "Several addresses": a wrong list (`abc`, `1,2`) gets a clear refusal —
  "abc isn’t an external IPv4 address…" or "The address … is not on the server now…", as in
  `kaskadctl gw addresses in`. Before, it said "No such item".
- The panel header at 1100–1199 wide: while the search field has no room, it is an icon, as on a narrow screen.
  Before, the "⌘K" hint stuck out of the field onto "Live" in "Users & devices".
- A copy of the settings (`.kbk`): the client address of the copy is checked on import the way `kaskadctl gw host`
  checks it; a bad one does not come — the server finds its address itself. The panel API answers 400 to NaN, Infinity
  and numbers beyond ±10^18 instead of an internal error; the quota limit of an exit is 0.1 to 1,000,000 GB.

**3.3.7.13 — несколько IP на одном сервере, слабое звено балла и отдача из России, «Внутренние группы», порядок выходов в группах, UDP через SOCKS5, режим стрима в панели, поля чисел в условиях групп и в квоте выхода снова видны**

- В «Выходы › Группы» форма условия снова показывает поля чисел: порог проверки и «держится» (сколько замеров подряд
  или минут). В окне выхода («Выходы › Все выходы») в «Квота и проверки выхода» снова есть «Лимит, ГБ», «День сброса»
  и «Предупредить при, %». В 3.3.7.12 этих полей на экране не было: порог условия и квоту выхода в панели было не
  задать. Условия и квоты, сохранённые до 3.3.7.12, всё это время работали. Если же в 3.3.7.12 вы добавляли проверку
  («+ условие») или меняли в ней «Что проверять», её порог мог молча сохраниться нулём, а квота, включённая
  в 3.3.7.12, — с невидимыми 100 ГБ и предупреждением при 80%. Проверьте условия и квоты, заданные в 3.3.7.12.
- Форма условия — ровными колонками: подписи «Если», «держится», «то», «Вернуть, когда», «Для выходов» — слева одна
  под другой, поля и проверки начинаются с одной линии. В узком окне строки идут фразой, проверка — в две строки.
  «Только вручную» — в строке «Вернуть, когда», «Сообщить в бот» — в строке «Для выходов».
- Условие пересказано один раз: фраза — в строке над формой, она меняется сразу при правке; под формой — только сроки
  («… до ухода», «… до возврата»). У каждой проверки есть «×» («Убрать проверку»); у единственной он неактивен — нужно
  от 1 до 5 проверок.
- «Обзор › Сводка» → «Балл сервера»: слабое звено — только то, чей балл ниже среднего по звеньям этой проверки больше
  чем на 30%; такого звена нет — нет и предела «слабое + 350». Слабое звено видно на радаре: его вершина и подпись
  выделены, под значением — «слабое звено». «Почему итог не выше» — одна строка и только когда предел держит итог:
  «Слабое звено — отдача 77: итог не выше 346, без предела было бы 790». Итог прошлых проверок пересчитан по новому
  правилу: он меняется (растёт) только там, где предел держал его без такого провала звена.
- Сервер в России: полная проверка теперь сама замеряет отдачу — до серверов замера скорости российских провайдеров
  (iperf3; выбранная точка, а если она недоступна — следующая по списку, видит адрес сервера). Из тех же потоков —
  «Повторная отправка под нагрузкой» и «Рост отклика под нагрузкой». Выключить можно перед запуском: галочка в окне
  «Проверить сервер», вопрос в SSH-меню, `kaskadctl host bench --full --no-upload-ru` (в MCP — `no_upload_ru`); тогда в
  «Истории» у отдачи — «выключено при запуске», а не «не измерено». Быстрая проверка и проверки по расписанию отдачу
  из России по-прежнему не замеряют. Для замера нужна программа iperf3 — её предложат только для полной проверки
  с замером отдачи.
- «Под нагрузкой» на быстром сервере: раньше, если отдача доходила до предела трафика проверки быстрее 5 с (полная —
  при отдаче выше ≈ 3,2 Гбит/с), обе строки были «не измерено». Теперь они считаются по тому отрезку, который был:
  от первой четверти секунды до упора в предел, если он не короче 1 с; в «Истории» подсказка у значения говорит, что
  отрезок короткий и число менее надёжно. Короче 1 с — по-прежнему «не измерено». Скорость отдачи не меняется.
- В том же окне в «Как считается балл» больше нет списка эталонных серверов (хостер, тариф, процессор, город):
  остаётся, какие звенья выверены по эталонам, а какие пока предварительные. Сервер этот список панели больше не
  отдаёт.
- `kaskadctl gw policy` показывает у каждой группы ещё две строки — теми же словами, что панель: «Новые и
  перенесённые выходы» (у внутренней группы — «ключи»: куда они встают) и «Ночная перебалансировка» (нет или да и во
  сколько).
- «Выходы › Маршрут по умолчанию» и квота выхода: если их успели изменить в другом окне, пока вы правили, после
  «Сохранить» сразу появляется «… изменили, пока вы правили» со списком ваших правок и «Применить снова» — без
  лишнего пересчёта и без ожидания следующего обновления.
- Страница пользователя (`/p/…`) больше не просит у сервера значок сайта: в консоли браузера нет ошибки 404.
- На только что установленном сервере проверка сервера больше не обрывается ошибкой, когда несколько проверок
  начинаются одновременно.
- «Российские группы» теперь называются «Внутренние группы», а российские выходы и ключи — внутренними: в панели
  («Выходы › Внутренние группы»), в SSH-меню, в боте, в `kaskadctl` и в описаниях MCP. «Российские сайты»,
  «Россия напрямую» и пометка ⚠РФ называются как раньше; команды и настройки не изменились.
- Порядок выходов в группе («Выходы › Группы»). Строки уровня стоят так, как сервер раздаёт новые устройства:
  по силе, весу или скорости — по способу уровня; у строки — полоска «Сила» и число. Выходы, которые сейчас новых не
  получают, — внизу, в «Не участвуют», с причиной. Выход можно переставить: за ручку мышью или пальцем, стрелками ↑ ↓
  в строке или с клавиатуры (пробел, стрелки, пробел; Esc — отменить). Так же выход переносится в другой уровень, а
  уровни меняются местами. Переставили выходы внутри уровня — его способ становится «По порядку (вручную)»: автовыбор
  выключен, новые устройства идут на первый рабочий выход сверху, подключённые остаются на своих. Прежний способ
  сохранён, «Вернуть автовыбор» включает его снова. Мимо уровней выход не бросить — строка «Сюда нельзя». Правки
  копятся до «Сохранить», у переставленных видно «было: …», итог — в «Что изменится». `kaskadctl gw policy` пишет
  способ каждого уровня и строку про автовыбор, в MCP `exit_groups_list` — `method` и `order`.
- «Выходы › Внутренние группы»: ключи стоят по шагам, стрелками ↑ ↓ или перетаскиванием шаги меняются местами. Два
  ключа в одном шаге — только явно: ключ бросают на ключ другого шага, подпись «в один шаг с «…»» и строка в «Что
  изменится». У внутренней группы, её выходов и ключей вместо метки «РФ» теперь значок роутера — в карточке группы, в
  «Выходы · час» на «Обзоре», в окнах «Новая группа» и «Перенести … в другую группу», в окне выхода, на «Схеме».
  Экранный диктор читает его «Внутренняя группа».
  Пометка ⚠РФ у ресурсов, запрещённых в России, — как раньше.
- Несколько IP на одном сервере. `kaskadctl gw addresses` и SSH-меню («Шлюз › Адрес для клиентов») показывают адреса
  сервера: найденные на интерфейсах, внешние адреса облака с NAT и добавленные вручную (`kaskadctl gw addresses add`);
  у каждого — основной ли он, адрес ли для клиентов, A-запись домена. Адрес для клиентов в меню выбирается цифрой.
  IPv4 для клиентов должен быть адресом сервера, иначе — отказ с подсказкой. Если адрес пропал или сервер выходит в
  интернет с другого, видна жёлтая строка; сам Kaskad ничего не переключает. В MCP — `gateway_addresses`.
- «Приём подключений» (`kaskadctl gw addresses in A,B`, в MCP — `gateway_addresses_in`): протоколы и свой сайт
  принимают подключения только на выбранных адресах, на остальных их порты закрыты. SSH, пробросы и порт 80 открыты
  везде, IPv6 не ограничивается, панель в открытом режиме слушает только выбранные адреса. `--all` — снова на всех.
  Kaskad откажет, если без выбранных адресов останутся устройства, панель и подписки или вы сами, открывшие панель
  через другой адрес; адрес для клиентов вне выбранных он тоже не задаст. Пропали все выбранные адреса — подключения
  принимаются на всех. Hysteria2 с маскировкой и AmneziaWG на движке «программа» пока отвечают только с основного
  адреса — это сказано строкой.
- «IP выхода» (`kaskadctl gw addresses exit <выход> <адрес>`, `--group` — всем выходам группы, `main` — по маршруту
  системы; в MCP — `gateway_exit_src`): выход подключается к своему серверу с выбранного адреса. Пропал адрес —
  выход временно подключается с основного и возвращается сам. «Прокси для API Telegram» подключается к выходам
  VLESS, Hysteria2, Shadowsocks, Trojan и VMess всегда с основного адреса. Проверка сервера меряет канал основного
  адреса. Копия, восстановленная на другом сервере, выбор адресов не переносит.
- Нога выхода AmneziaWG не поднимается, если её таблицей маршрутизации уже пользуется не Kaskad: чужие маршруты
  Kaskad не трогает, трафик этой ноги закрыт и мимо выхода не уходит, в журнале службы — просьба сменить номер своей
  таблицы.
- SOCKS5: UDP пользователей теперь идёт по их маршруту, а не отбрасывается. Если у пользователей SOCKS5 разные
  маршруты, UDP закрыт, и выдача настроек говорит об этом. Открытый UDP идёт без правил «Россия напрямую» и списков
  пользователя — об этом тоже строка в выдаче.
- «Режим стрима» — для записи экрана и трансляций: «Настройки › Вид» или кнопка-глаз в шапке панели. Панель прячет
  адреса серверов, ключи, QR-коды, токены, логины, адрес панели и новый пароль панели: вместо значения — точки.
  Показать — щелчком на 10 секунд, скопировать — не показывая; QR рисуется только по «Показать QR». Сверху — полоса
  «Режим стрима включён» со «Скрыть показанное» и «Выключить»; выключение — с подтверждением. Галочка «И имена
  пользователей и устройств» заменяет их на «Пользователь 1», «Устройство 3». Режим действует только в этом браузере:
  телефон и другие компьютеры остаются обычными. Адресную строку браузера он не закрывает — «Скопировать команду» даёт
  команду окна без неё; что ещё остаётся видно, сказано в «Чего режим не закрывает».

*In English.* **3.3.7.13 — several IPs on one server, the weak link of the score and the upload from Russia, "Domestic groups", the order of exits in groups, UDP through SOCKS5, stream mode in the panel, the number fields in group conditions and in an exit's quota are back**

- In "Exits › Groups" the condition form shows its number fields again: the threshold of a check and "holds" (how
  many checks in a row or minutes). In an exit's window ("Exits › All exits") "The exit’s quota and checks" has
  "Limit, GB", "Reset day" and "Warn at, %" again. In 3.3.7.12 these fields were not on the screen: a condition's
  threshold and an exit's quota could not be set in the panel. The conditions and quotas saved before 3.3.7.12 kept
  working. But if in 3.3.7.12 you added a check ("+ condition") or changed "What to check" in it, its threshold could
  be saved as 0 without a word, and a quota turned on in 3.3.7.12 — with an unseen 100 GB and a warning at 80%. Check
  the conditions and quotas set in 3.3.7.12.
- The condition form is in even columns: the labels "If", "holds", "then", "Return when", "For exits" are on the left
  one under another, the fields and the checks start at one line. In a narrow window the rows read as a phrase, a
  check takes two lines. "Only by hand" is in the "Return when" row, "Tell the bot" is in the "For exits" row.
- A condition is told once: the phrase is in the row above the form and changes at once while you edit; under the
  form there are only the times ("… to leave", "… to return"). Every check has "×" ("Remove the check"); with a
  single check it is inactive — from 1 to 5 checks are needed.
- "Overview › Summary" → "Server score": the weak link is only the one whose score is more than 30% below the mean of
  the links of this check; with no such link there is no "weak + 350" limit. The weak link is seen on the radar: its
  vertex and label stand out, with "weak link" under the value. "Why the total is not higher" is one line and only when
  the limit holds the total: "Weak link — upload 77: the total is at most 346, without the limit 790". The total of past
  checks is recalculated by the new rule: it changes (grows) only where the limit held it without such a drop of a
  link.
- A server in Russia: a full check now measures the upload by itself — to the speed test servers of Russian providers
  (iperf3; the chosen point, and when it does not answer the next one of the list, sees the address of the server).
  The same streams give "resent under load" and "delay rise under load". It can be turned off before the start: the
  tick in the "Check the server" window, the question of the SSH menu, `kaskadctl host bench --full --no-upload-ru`
  (`no_upload_ru` in MCP); then "History" says "turned off at the start" for the upload, not "not measured". A quick
  check and the scheduled checks still do not measure the upload from Russia. The measurement needs iperf3 — it is offered
  only for a full check that measures the upload.
- "Under load" on a fast server: before, when the upload reached the traffic limit of the check in under 5 s (a full
  check — above ≈ 3.2 Gbit/s), both rows were "not measured". Now they are counted over the stretch there was: from the
  first quarter of a second to the limit, if it is 1 s or longer; in "History" the hint of the value says the stretch
  was short and the number is less reliable. Shorter than 1 s — still "not measured". The upload speed does not change.
- In the same window "How the score is counted" no longer lists the reference servers (hoster, plan, processor,
  city): it still says which links are checked against them and which are provisional for now. The server no longer
  sends this list to the panel.
- `kaskadctl gw policy` shows two more lines for each group, in the words of the panel: "New and moved exits" ("keys"
  for a domestic group: where they go) and "Night rebalancing" (no, or yes and at what time).
- "Exits › Default route" and an exit's quota: if they were changed in another window while you were editing, "Save"
  shows at once "… changed while you were editing" with the list of your edits and "Apply again" — with no extra
  recount and no wait for the next refresh.
- The user page (`/p/…`) no longer asks the server for a site icon: no 404 error in the browser console.
- On a freshly installed server a server check no longer stops with an error when several checks start at the same
  moment.
- "Russian groups" are now called "Domestic groups", and Russian exits and keys are now domestic: in the panel
  ("Exits › Domestic groups"), the SSH menu, the bot, `kaskadctl` and the MCP descriptions. "Russian sites",
  "Russian sites direct" and the ⚠RU mark keep their names; commands and settings did not change.
- The order of exits in a group ("Exits › Groups"). The rows of a tier stand the way the server hands out new
  devices: by strength, weight or speed — by the tier's way; each row has a "Strength" bar and a number. Exits that
  get no new devices now are at the bottom, in "Not taking part", with the reason. An exit can be moved: by its handle
  with the mouse or a finger, with the ↑ ↓ arrows in the row, or from the keyboard (Space, arrows, Space; Esc
  cancels). The same way an exit goes to another tier, and tiers swap places. Exits moved within a tier turn its way
  into "In order (manual)": automatic choice is off, new devices go to the first working exit from the top, connected
  ones stay where they are. The old way is kept, and "Turn automatic choice back on" brings it back. An exit cannot be
  dropped outside the tiers — the line says "Can’t drop here". Changes wait for "Save", moved rows show "was: …", the
  sum is in "What will change". `kaskadctl gw policy` shows the way of each tier and a line about automatic choice;
  in MCP `exit_groups_list` has `method` and `order`.
- "Exits › Domestic groups": keys stand by steps; the ↑ ↓ arrows or dragging swap the steps. Two keys in one step only
  on purpose: a key is dropped on a key of another step, with the label "one step with “…”" and a line in "What will
  change". A domestic group, its exits and keys now carry a router icon instead of the "RU" mark — on the group card,
  in "Exits · hour" on "Overview", in the "New group" and "Move … to another group" windows, in the exit window, on
  "Diagram". A screen reader reads it as "Domestic group". The ⚠RU mark of resources banned in Russia stays as before.
- Several IPs on one server. `kaskadctl gw addresses` and the SSH menu ("Gateway › Client address") show the server
  addresses: found on the interfaces, the external addresses of a NAT cloud and the ones added by hand
  (`kaskadctl gw addresses add`); for each — whether it is the primary one, the client address, the domain's A record.
  The client address is chosen in the menu by its number. An IPv4 client address must be an address of the server,
  else it is refused with a hint. If the address is gone or the server goes online from another one, a yellow line
  says so; Kaskad switches nothing by itself. In MCP — `gateway_addresses`.
- "Taking connections" (`kaskadctl gw addresses in A,B`, in MCP — `gateway_addresses_in`): the protocols and the own
  site take connections only on the chosen addresses, their ports are closed on the others. SSH, port forwards and
  port 80 stay open everywhere, IPv6 is not limited, the panel in the open mode listens only on the chosen addresses.
  `--all` — on every address again. Kaskad refuses when devices, the panel and the subscriptions, or you yourself
  with the panel opened through another address would be left without the chosen addresses; nor does it set a client
  address outside the chosen ones. When all the chosen addresses are gone, connections are taken on every one.
  Hysteria2 with the mask and AmneziaWG on the userspace engine answer only from the main address for now — a line
  says so.
- "Exit IP" (`kaskadctl gw addresses exit <exit> <address>`, `--group` — every exit of a group, `main` — by the
  system route; in MCP — `gateway_exit_src`): an exit connects to its server from the chosen address. The address is
  gone — the exit connects from the main one meanwhile and comes back by itself. The "Telegram API proxy" always
  connects to the VLESS, Hysteria2, Shadowsocks, Trojan and VMess exits from the main address. The server check
  measures the channel of the main address. A backup restored on another server does not carry the choice of
  addresses.
- An AmneziaWG exit leg does not come up when its routing table is already used by something other than Kaskad:
  Kaskad leaves foreign routes alone, the traffic of the leg is closed and does not go past the exit, and the service
  log asks to renumber your own table.
- SOCKS5: the UDP of the users now follows their route instead of being dropped. If the SOCKS5 users have different
  routes, UDP is closed and the issued settings say so. Open UDP skips the "Russian sites direct" rules and the user's
  lists — a line of the issued settings says that too.
- "Stream mode" is for screen recording and live streams: "Settings › Appearance" or the eye button in the panel
  header. The panel hides server addresses, keys, QR codes, tokens, logins, the panel address and a new panel
  password: dots stand instead of the value. A click reveals a value for 10 seconds, copying works without revealing;
  a QR code is drawn only after "Show QR". A bar on top says "Stream mode is on" with "Hide revealed" and "Turn off";
  turning it off asks first. The tick "Also user and device names" turns them into "User 1", "Device 3". The mode
  applies to this browser only: your phone and other computers stay as they are. It does not cover the browser address
  bar — "Copy command" gives the command of a window without it; what else stays visible is listed in "What it doesn’t
  cover".

**3.3.7.12 — новый «Обзор» с баллом сервера, «Пользователи» таблицей, «Выдать настройки» одним окном, порт при установке протокола, российские группы в общей карточке**

*Пользователи*

- Список «Пользователи» — таблицей со столбцами «Активность · сутки», «В сети», «Протоколы» и «Маршрут». Состояние
  пользователя — меткой у имени, кто в сети — точками. Линия активности длиннее, подписи объёма у неё больше нет.
- Столбцы «Активность · сутки», «Протоколы» и «Маршрут» сворачиваются нажатием на заголовок, а на узком окне — сами
  (сначала «Маршрут», потом «Протоколы»). Выбор запоминается в этом браузере.
- В строке пользователя — QR-код, добавление устройства и «⋯» (удаление — там), пауза — переключателем слева. Вместо
  «Выключен» теперь «На паузе» — в метке, в меню и в фильтре.
- Размер текста: «A A A» в шапке панели (на телефоне — «Aa») — мельче, обычный, крупнее. Меняется вся панель, выбор
  запоминается в этом браузере и на сервер не уходит. Тот же выбор — «Размер текста» в «Настройки › Вид».
- «График активности» в режиме «30 дней» делит время на сутки по часовому поясу сервера, а не браузера.

*Выдать настройки*

- «Выдать настройки» — одно окно с вкладками «Подписка (обновляется сама)» и «Статический ключ». Устройство выбирается
  сверху и не сбрасывается при смене вкладки. В подписке — ряд «Платформа» и приложения из каталога панели,
  «рекомендуем» — первым. Адреса подписки на экране нет, пока не нажать «QR-код» или «Скопировать»; при следующем
  открытии окна он снова скрыт. Выключенная подписка включается здесь же.
- Окно «Ссылка для приложений» показывает приложения тем же списком, адрес — только по нажатию.
- У приложений больше нет треугольников — ни в «Статическом ключе», ни на странице пользователя, ни в быстрой
  настройке. Пометки приложения (бесплатное ли, есть ли в российском App Store, проверено ли) — серой строкой под его
  именем, предупреждение о подделках в магазине — одной строкой над списком. Пометка пары «платформа и протокол» —
  серым под заголовком «Установите приложение», там же ссылка на инструкцию. Пометки, которые повторяли друг друга,
  убраны.

*Протоколы*

- Над списком «Протоколы» — схема «Устройства → Сервер → Выходы». Каждый протокол — строкой: точки устройств и сколько
  из них на связи, порт и «Для чего». Нажатие раскрывает строку: описание и кнопки действий, без «⋯»; удаление и
  перезапуск спрашивают подтверждение тут же, в строке.
- Окно установки протокола сразу предлагает свободный порт. Варианты: «Рекомендуемый», «Прежний» (порт и ключи
  с прошлой установки — выданные настройки продолжат работать), «Ближайший свободный», «Случайный свободный» и «Свой
  порт»; на кнопке — какой порт будет занят, например «Установить на 1195». Свой порт проверяется, пока вы его
  вводите: «свободен на сервере» или чем он занят. Если прежний порт занят, окно скажет, что устройствам этого
  протокола придётся выдать настройки заново.
- Служебные порты Kaskad теперь считаются занятыми — при установке, при смене порта и в быстрой настройке; раньше они
  выглядели свободными, а протокол на них работать не мог. Про порт выключенного протокола так и сказано: его держит
  протокол, который сейчас выключен.
- Новый протокол встаёт в конец списка, установленные не меняют мест (порядок помнит браузер).

*Обзор и проверка сервера*

- «Обзор» собран заново. «Сводка»: состояние сервера — паутинка звеньев, слова («Работает нормально», «Работает, есть
  предупреждения», «Требует внимания», при выключенном шлюзе — «Шлюз выключен») и балл сервера; справа — «30 дней»;
  ниже — трафик сервера за сутки и за 7 дней, «Выходы · час», здоровье сервера и события. Числа замечаний больше нет:
  остаются только строки о сбоях и о том, что ждёт вашего действия.
- «Балл сервера» — от 0 до 1000. Нажатие на него открывает окно: паутинка «обычно» и «свежие», что изменилось к
  прошлой проверке, итог по проверкам, «Почему итог не выше» и «Как считается балл». Балл есть только в панели.
- Первые 12 часов нового сервера итог помечен «предварительно»: сеть и потери пакетов ещё измеряются и в итог не
  входят; сколько часов набрано — в «Почему итог не выше». У звеньев, для которых ещё нет эталонных серверов, на большой
  паутинке стоит «≈»; в «Как считается балл» — какие звенья выверены и по каким эталонам.
- «Здоровье сервера»: у каждой метрики — ряд за сутки с порогом, число и что сделать.
- «Расписание проверок» и общий тест скорости (он был в «Выходы › Группы») — теперь в «Настройки › Проверка сервера»;
  старые ссылки ведут туда. В «Обзор › Проверка сервера» остались «Сейчас» и «История».
- «Звенья»: у звена без значения вместо «—» — короткая причина («ждём проб», «не измерялось», «под нагрузкой» и
  другие), полный текст — в подсказке. Пока истории мало, видны точки замеров и когда появится «обычно».
- «Отклик» и «Дрожание» на «Сейчас» больше не пишут «ждём проб», когда пробы идут; кривая отклика и «обычно» по ним
  тоже появились — и для уже накопленной истории.
- DNS-тест проверки сервера там, где шлюзом никто не пользуется (нет включённых протоколов), идёт через обычный DNS
  сервера и больше не пишет каждый раз ошибку.

*Выходы и российские группы*

- «Все выходы»: столбцы «Тип», «Отклик», «Группа» и «Активность» сворачиваются так же, как в «Пользователях»;
  «Отклик» у работающего выхода — последний измеренный, а не «—». В «Выходы · час» имя выхода видно целиком.
- Российский выход везде назван своим именем, а не служебным номером — в «Российских группах», в окне ключа и в
  `kaskadctl`.
- «Группы»: «Удалить группу» — в «⋯» шапки карточки, и её можно нажать, даже если есть несохранённые правки (окно
  предупредит, что они пропадут). В «⋯» выхода — «Убрать из группы». Редкие переключатели — ночная перебалансировка,
  обрыв соединений, «По соединениям», «Новые и перенесённые выходы» — под «Ещё»; «Ещё» раскрыт сам, если что-то из
  них включено.
- «Российские группы» — та же карточка, что у зарубежных групп: значок «РФ», что работает сейчас, своя кнопка добавления
  ключа и блок «О группе». «Ночная перебалансировка» у российской группы на виду: если в уровне два ключа и меняется
  способ выбора, подсказка скажет, что новые устройства раскладываются сразу, а подключённые перейдут ночью (или
  останутся на своём ключе, если ночная выключена). В «Группах» российских групп больше нет — там строка-ссылка
  «Российские группы».
- Последнюю российскую группу с ключами можно удалить вместе с ключами: «Удалить группу и ключи» в панели,
  `kaskadctl gw group-del … --with-keys` и MCP. Раньше это заканчивалось отказом.
- На «Сводке» в «Выходы · час» видны и российские выходы — с серым значком «РФ».

*Прочее*

- «Адрес для клиентов» — только в «Настройки › Шлюз» (в «Домен и сайт» — ссылка на него). Если устройства подключаются
  по домену, там же есть «Вернуть на IP»: окно перечислит устройства, которым нужны новые настройки, и скажет, какие
  протоколы и дальше идут по домену. Если сервер видит только частный адрес, домен остаётся.
- «Домен и сайт»: «Проверка сайта» запускается сама — при открытии страницы и после смены шаблона.
- «Настройки › Хранение данных» → «Удалить историю активности»: с подтверждением и тем, сколько места освободится;
  хранение остаётся включённым, запись начинается заново.
- «Настройки › Проверка сервера» при выключенном расписании — без пустых строк, в пояснениях нет команд.
- Слова состояния — те же, что в панели: `kaskadctl host health` и бот говорят «Всё в норме», «Есть предупреждения»,
  «Требует внимания», как «Здоровье сервера»; шапка SSH-меню — словами «Сводки» и «Здоровья сервера».
- Поле поиска в шапке — «Поиск по панели».

*In English.* **3.3.7.12 — a new "Overview" with the server score, "Users" as a table, "Issue settings" in one window, the port when installing a protocol, Russian groups in the common card**

*Users*

- The "Users" list is a table with the columns "Activity · day", "Online", "Protocols" and "Route". The state of a
  user is a label at the name, who is online — dots. The activity line is longer and has no traffic label.
- The columns "Activity · day", "Protocols" and "Route" fold with a click on the heading, and by themselves in a narrow
  window ("Route" first, then "Protocols"). The choice is kept in this browser.
- A user's row has the QR code, adding a device and "⋯" (deleting is there), the pause is a switch on the left. "Off"
  is now "Paused" — in the label, in the menu and in the filter.
- Text size: "A A A" in the panel header ("Aa" on a phone) — smaller, normal, larger. The whole panel changes, the
  choice is kept in this browser and does not go to the server. The same choice is "Text size" in "Settings ›
  Appearance".
- The "Activity chart" in "30 days" splits the time into days by the time zone of the server, not of the browser.

*Issue settings*

- "Issue settings" is one window with the tabs "Subscription (updates itself)" and "Static key". The device is chosen
  at the top and stays when the tab changes. The subscription has a "Platform" row and the apps from the panel's
  catalog, the recommended one first. The subscription address is not on the screen until you press "QR code" or
  "Copy"; the next time the window opens it is hidden again. A subscription that is off is turned on right there.
- The "Link for apps" window shows the apps in the same list, the address only on a press.
- The apps have no triangles any more — neither in "Static key", nor on the user's page, nor in the quick setup. The
  notes of an app (is it free, is it in the Russian App Store, is it checked) are a grey line under its name, the
  warning about fakes in the store is one line above the list. The note of a pair "platform and protocol" is grey
  under the heading "Install the app", together with the link to the guide. Notes that repeated each other are gone.

*Protocols*

- Above the "Protocols" list there is a diagram "Devices → Server → Exits". Each protocol is a row: the dots of the
  devices and how many of them are online, the port and "Used for". A click opens the row: a description and the
  action buttons, no "⋯"; deleting and restarting ask for a confirmation right there, in the row.
- The protocol install window offers a free port at once. The options: "Recommended", "Previous" (the port and the
  keys of the last install — the settings given out keep working), "Nearest free", "Random free" and "Your own port";
  the button says which port will be taken, for example "Install on 1195". Your own port is checked as you type it:
  "free on the server" or what holds it. If the previous port is taken, the window says that the devices of this
  protocol will need new settings.
- The service ports of Kaskad now count as taken — when installing, when changing a port and in the quick setup; they
  used to look free, but a protocol could not work on them. The port of a protocol that is off says so: a protocol that
  is off now holds it.
- A new protocol goes to the end of the list, the installed ones keep their places (the browser remembers the order).

*Overview and server check*

- "Overview" is built anew. "Summary": the state of the server — a web of the links, words ("Working normally",
  "Working, with warnings", "Needs attention", with the gateway off — "Gateway is off") and the server score; on the
  right — "30 days"; below — the server traffic for the day and for 7 days, "Exits · hour", the server health and the
  events. There is no count of remarks any more: only the lines about failures and about what waits for your action
  stay.
- The "Server score" goes from 0 to 1000. A click on it opens a window: a web of "usual" and "fresh", what changed
  since the previous check, the total by checks, "Why the total is not higher" and "How the score is counted". The
  score is in the panel only.
- In the first 12 hours of a new server the total is marked "provisional": the network and the packet loss are still
  being measured and are left out of the total; how many hours there are is in "Why the total is not higher". The
  links with no reference servers yet have "≈" on the big web; "How the score is counted" says which links are checked
  and against which references.
- "Server health": every metric has a row for the day with its threshold, a number and what to do.
- "Check schedule" and the common speed test (it was in "Exits › Groups") are now in "Settings › Server check"; the
  old links lead there. "Overview › Server check" keeps "Now" and "History".
- "Links": a link with no value has a short reason instead of "—" ("awaiting probes", "not measured yet", "under load"
  and others), the full text is in the tooltip. While the history is short, the dots of the measurements show and
  when "usual" will appear.
- "Latency" and "Jitter" on "Now" no longer say "awaiting probes" while the probes run; the latency curve and "usual"
  for them are there too — for the history already collected as well.
- The DNS test of the server check, where nobody uses the gateway (no protocol is on), goes through the server's usual
  DNS and no longer writes an error every time.

*Exits and Russian groups*

- "All exits": the columns "Type", "Latency", "Group" and "Activity" fold the same way as in "Users"; the "Latency" of
  a working exit is the last one measured, not "—". In "Exits · hour" the name of an exit is seen in full.
- A Russian exit is called by its name everywhere, not by a service number — in "Russian groups", in the key window
  and in `kaskadctl`.
- "Groups": "Delete group" is in the "⋯" of the card header, and it can be pressed even with unsaved edits (the window
  warns that they will be lost). The "⋯" of an exit has "Remove from the group". The rare switches — night
  rebalancing, cutting the connections, "Per connection", "New and moved exits" — are under "More"; "More" opens by
  itself if one of them is on.
- "Russian groups" have the same card as the foreign groups: the "RU" badge, what works now, a button of their own to
  add a key and the block "About the group". "Night rebalancing" of a Russian group is in sight: with two keys in a tier
  and a new way of choosing, a hint says that new devices are spread at once and the connected ones move at night (or
  stay on their key if the night one is off). "Groups" no longer has the Russian groups — there is a link row "Russian
  groups" there.
- The last Russian group with keys can be deleted together with its keys: "Delete group and keys" in the panel,
  `kaskadctl gw group-del … --with-keys` and MCP. It used to end with a refusal.
- In "Exits · hour" of the "Summary" the Russian exits are seen too — with a grey "RU" badge.

*Other*

- "Client address" is only in "Settings › Gateway" ("Domain and site" has a link to it). If the devices connect by
  the domain, there is "Back to IP" there too: the window lists the devices that need new settings and says which
  protocols keep going by the domain. If the server sees only a private address, the domain stays.
- "Domain and site": "Site check" runs by itself — when the page opens and after the template changes.
- "Settings › Data storage" → "Delete activity history": with a confirmation and how much space is freed; the storage
  stays on, the recording starts anew.
- "Settings › Server check" with the schedule off has no empty lines, and its texts have no commands.
- The words of the state are those of the panel: `kaskadctl host health` and the bot say "All normal", "There are
  warnings", "Needs attention", like "Server health"; the header of the SSH menu uses the words of "Summary" and "Server
  health".
- The search field in the header is "Search the panel".

**3.3.7.11 — «Пользователи» и «Выходы» раз в 5 секунд, «Вернуть как было» с доменом и сертификатом, перенос в российскую группу без ошибки, «График активности» в часах**

- Разделы «Пользователи» и «Выходы» обновляются сами, пока вкладка панели открыта: кто в сети, линия активности, объём
  за сутки и линии выходов — не реже раза в 5 секунд (без открытой панели сервер собирает данные в прежнем темпе).
  Состояние выхода, как и раньше, проверяется раз в 10 секунд. История активности не зависит от того, открыта ли
  панель. Перезагружать страницу не нужно.
- «Вернуть как было» в «Настройках» (и `kaskadctl backup undo`) после загрузки копии с другим доменом возвращает и домен
  этого сервера: сертификат, который остался на диске, снова в работе, сайт на домене включается, если был, VLESS снова
  идёт через TLS (или через Reality, если так было до загрузки), SSTP и OpenConnect снова на сертификате домена, если
  копия загружена уже на этой версии. Новый сертификат при этом не запрашивается; если на диске его больше нет или он
  истёк, заметка скажет выпустить его заново. Просьба выдать устройствам настройки заново из-за VLESS или Hysteria2
  появляется, только если их настройки и правда изменились. То же — когда загрузка копии не удалась и сервер сам
  возвращает прежние настройки. Копия с другого сервера, как и раньше, сама ничего не переключает. Загрузка копии
  и «Вернуть как было» больше не сбрасывают выбор движка AmneziaWG этого сервера (модуль ядра или программа).
- Перенос выхода в российскую группу больше не обрывается ошибкой «Неверный id выхода». Если один и тот же ключ лежит и
  среди зарубежных, и среди российских выходов, его двойник не попадает в группы и графики и не мешает сохранять
  группы; двойник, оставшийся от прошлых версий, убирается сам. Пока идёт перенос (или «Вернуть как было»), в ленте
  больше не появляется ложное «Выход «…» выключен».
- `kaskadctl gw exits` показывает и российские выходы — отдельным блоком «Российские выходы»; список зарубежных
  выходов прежний.
- «Российские сайты» → «Выбрать пользователей…»: если выбор того же пользователя успели изменить в другом окне или
  командой `kaskadctl rules ru-via`, сохранение ничего не затирает — панель скажет об этом и покажет текущий выбор.
- Лента и бот говорят о переключении уровней выходов без лишних повторов: пока устройства ждут возврата на основной
  уровень, новый короткий сбой не даёт второго «Переход с уровня …», а у группы без устройств возврат тоже сказан —
  «Снова основной уровень». В ленте у событий выхода стоит его имя, а не служебный номер.
- После добавления выхода AmneziaWG в ленте больше не появляется «Маршрутизация шлюза … восстановлена»: маршрут нового
  выхода сразу встаёт на своё место.
- Бот не присылает сообщение о сбое связи короче минуты (раньше приходило «… (0 мин)»); в ленте такой сбой виден, как и
  раньше.
- «График активности» (пункт в «⋯» у пользователя или устройства или нажатие на линию): в режиме «7 дней» подписан
  каждый день подряд, в режиме «Сутки» подписи идут ровно через 4 часа; время на связи — в часах («423 ч 5 мин», а не
  «17 д 15 ч»), в строке устройства — часы без минут, без обрезки. Нажатие на линию выхода в «Выходах» открывает окно
  выхода сразу на части «Графики».
- В окне «Поделиться» размер ролика указан пределом — «до 0,4 МБ», а не примерно. Карточка «От вашего устройства до
  сервера», если в это время идёт проверка сервера, отвечает прямо: «Идёт проверка сервера — замер подождёт её».
- Если когда-нибудь вернуться на эту версию с более новой, события новой версии в ленте и в боте будут словами, а не
  служебным ключом.

*In English.* **3.3.7.11 — "Users" and "Exits" every 5 seconds, "Undo" brings back the domain and the certificate, a move into a Russian group without an error, the "Activity chart" in hours**

- The "Users" and "Exits" sections update by themselves while the panel tab is open: who is online, the activity line,
  the day's traffic and the lines of the exits at least every 5 seconds (with no panel open the server collects at the
  usual pace). The state of an exit is still checked every 10 seconds. The activity history is the same whether the
  panel is open or not. There is no need to reload the page.
- "Undo" in "Settings" (and `kaskadctl backup undo`) after uploading a backup with another domain brings back this
  server's domain too: the certificate still on the disk is in use again, the site on the domain is turned on if it was
  there, VLESS goes through TLS again (or through Reality, if so it was before the upload), SSTP and OpenConnect are on
  the domain certificate again if the backup was uploaded on this version already. No new certificate is requested; if
  it is no longer on the disk or has expired, a note says to issue it again. The request to give the devices new
  settings because of VLESS or Hysteria2 shows up only if their settings really changed. The same goes when an upload
  fails and the server brings back the previous settings by itself. A backup of another server, as before, switches
  nothing by itself. Uploading a backup and "Undo" no longer reset this server's choice of the AmneziaWG engine (the
  kernel module or the program).
- Moving an exit into a Russian group no longer ends with the error "Wrong exit id". If the same key is both among the
  foreign and among the Russian exits, its double gets into no group and no chart and does not stop the groups from
  being saved; a double left by earlier versions goes away by itself. While a move (or "Undo") is under way, the feed
  no longer shows a false "Exit “…” is turned off".
- `kaskadctl gw exits` shows the Russian exits too — in a block of their own, "Russian exits"; the list of the foreign
  exits is as before.
- "Russian sites" → "Choose users…": if the choice of the same user was changed in another window or by
  `kaskadctl rules ru-via`, saving overwrites nothing — the panel says so and shows the current choice.
- The feed and the bot speak of switching the levels of exits without extra repeats: while the devices wait to return to
  the primary level, a new short failure does not give a second "Switched from level …", and for a group with no
  devices the return is said too — "Back on the primary level". In the feed the events of an exit have its name, not a
  service number.
- After an AmneziaWG exit is added, the feed no longer shows "Gateway routing … restored": the route of the new exit
  takes its place at once.
- The bot does not send a message about a connection failure shorter than a minute (it used to say "… (0 min)"); the
  feed shows such a failure as before.
- "Activity chart" (an item in "⋯" of a user or a device, or a tap on the line): in "7 days" every day in a row has its
  label, in "Day" the labels go exactly every 4 hours; the time online is in hours ("423 h 5 min", not "17 d 15 h"),
  in a device's row hours without minutes, never cut off. A tap on the line of an exit in "Exits" opens the exit's
  window right at "Charts".
- In the "Share" window the size of the clip is given as a bound — "up to 0.4 MB", not an estimate. The card "From
  your device to the server", while a server check is running, says it plainly: "A server check is running — the test
  will wait for it".
- If you ever go back to this version from a newer one, the events of the newer version in the feed and in the bot are
  words, not a service key.

**3.3.7.10 — «Пользователи», подписка со всеми протоколами, выбор при QR, российские сайты через свой роутер, «Поделиться», замер от устройства до сервера**

- «Люди» теперь «Пользователи»: раздел панели называется «Пользователи и устройства», а слово «пользователь» стоит во
  всех текстах панели, SSH-меню, бота и командной строки, на русском и английском. Команды и адреса не менялись.
- Подписка пользователя отдаёт все протоколы сервера: к VLESS и Hysteria2 добавились AmneziaWG и WireGuard. Ссылка та
  же — приложение получит новые ключи при следующем обновлении, добавлять подписку заново не нужно. VLESS и Hysteria2
  берут v2RayTun, Hiddify, v2rayN, Streisand и incy, AmneziaWG и WireGuard — incy на телефоне; приложение, которое
  какой-то протокол не знает, просто пропускает его строки.
- В подписке — ключи всех устройств пользователя, в имени каждой записи есть устройство, например «goKaskad PRO ·
  AmneziaWG 2.0 · Телефон». Ключ AmneziaWG или WireGuard работает на одном устройстве — на телефоне выбирайте запись
  своего телефона.
- Кнопка QR у пользователя и у устройства открывает выбор: «Подписка (обновляется сама)» — сменятся ключи или
  настройки, приложение подтянет новые само; «Статический ключ» — QR или файл, добавить один раз. Если подписке нечего
  отдать (например, у устройства только SOCKS5 или L2TP), сразу открывается статический ключ.
- Когда приложение само обновляет подписку, это не считается выдачей настроек: пометка «ждут новых настроек» остаётся
  до настоящей выдачи, а протокол не подозревается в закрытом порте зря.
- Разделы «Пользователи» и «Выходы» обновляются сами, пока вкладка панели открыта: линия активности и объём за сутки —
  примерно раз в 10 секунд, линии выходов — раз в минуту. Перезагружать страницу не нужно.
- Новые строки списка «Пользователи»: устройства — ветками под пользователем, у имени пользователя — число его
  устройств, система устройства — под его именем. На телефоне устройства раскрываются под пользователем по нажатию на
  «N из M»; раскрытое не сворачивается, когда список обновляется.
- Российские сайты выбранных пользователей могут идти через ваш роутер или сервер в России, а не напрямую с этого
  сервера. Российская группа выходов создаётся в «Выходы › Российские группы»: каждый ключ — свой шаг по порядку, а
  если ни один не отвечает — напрямую с сервера. Кому через какую группу, выбирается в «Правилах», блок «Российские
  сайты» → «Выбрать пользователей…»; выбор действует у пользователей с профилем «Россия напрямую», остальным —
  напрямую с сервера, как раньше. Эти соединения увидит интернет-провайдер роутера или сервера в России. В SSH-меню
  выбор виден в карточке пользователя, задать его можно и командой `kaskadctl rules ru-via`.
- Бот ходит в Telegram через выходы группы — так он работает и там, где Telegram закрыт, например на сервере в России.
  Группа выбирается в «Настройки › Бот и ИИ-агент» → «Как бот ходит в Telegram», там же можно выбрать «Напрямую»; по
  умолчанию, как и раньше, — «Основная». Если выходы группы не отвечают, а напрямую Telegram открывается, бот временно
  ходит напрямую и сам возвращается к выходам. Как бот ходит сейчас, сказано словами в панели, в SSH-меню бота и
  командой `kaskadctl bot proxy`.
- Когда бот спрашивает согласия на шаг, после которого устройствам понадобятся новые настройки, «Да» относится именно
  к названным устройствам: если с тех пор устройства поменялись, кнопка ничего не делает и бот спрашивает заново.
- «Поделиться» заработало. В «Обзор › Проверка сервера › Сейчас» кнопка открывает окно, где собирается ролик на 15
  секунд (GIF) или картинка (PNG) с цифрами последней проверки: квадрат или пост, тёмная или светлая тема, русский или
  английский. IP, домен и имя сервера в кадр не попадают; тариф, страну и модель процессора можно добавить галочками.
  Рядом с датой — время проверки по UTC и по Москве; под скачиванием и отдачей видно, до какой точки мерили, под
  откликом и потерями — до каких DNS сервер отправлял пинг. В боте — кнопка «📤 Поделиться проверкой» на экране
  «💻 Система» и команда `/share`: бот присылает ссылку, которая открывает это окно в панели. Если проверка показала,
  что сервер заметно хуже, чем обычно, бот об этом пишет.
- В «Обзор › Проверка сервера › Сейчас» появилась карточка «От вашего устройства до сервера»: кнопка «Проверить» за
  ≈ 20 секунд меряет отклик, скачивание и отдачу между вашим браузером и сервером и показывает, насколько растёт
  отклик под нагрузкой. Это замер пути, а не оценка самого сервера. Сколько трафика уйдёт, написано у кнопки, в
  мобильной сети панель спросит ещё раз; число проверок за час и за сутки ограничено, история хранится только на этом
  устройстве. Замер работает, когда панель открыта и по IP, и по домену.

*In English.* **3.3.7.10 — "Users", a subscription with every protocol, a choice at the QR button, Russian sites through your own router, "Share", a test from your device to the server**

- "People" are "Users" now: the panel section is called "Users & devices", and the word "user" is used in every text of
  the panel, the SSH menu, the bot and the command line, in Russian and in English. Commands and addresses did not
  change.
- A user's subscription gives every protocol of the server: AmneziaWG and WireGuard joined VLESS and Hysteria2. The link
  is the same — the app gets the new keys on its next refresh, there is no need to add the subscription again. VLESS
  and Hysteria2 are taken by v2RayTun, Hiddify, v2rayN, Streisand and incy, AmneziaWG and WireGuard by incy on a phone;
  an app that does not know a protocol just skips its lines.
- The subscription holds the keys of all the user's devices, and the name of each entry has its device, for example
  "goKaskad PRO · AmneziaWG 2.0 · Phone". An AmneziaWG or WireGuard key works on one device — on a phone pick the entry
  of that phone.
- The QR button of a user and of a device opens a choice: "Subscription (updates itself)" — if keys or settings change,
  the app picks up the new ones by itself; "Static key" — a QR code or a file, added once. If the subscription has
  nothing to give (for example, the device has only SOCKS5 or L2TP), the static key opens at once.
- When an app refreshes the subscription by itself, it does not count as giving out the settings: the mark "waiting for
  new settings" stays until they are really given out, and the protocol is not suspected of a closed port for nothing.
- The "Users" and "Exits" sections update by themselves while the panel tab is open: the activity line and the day's
  traffic about every 10 seconds, the lines of the exits once a minute. There is no need to reload the page.
- New rows of the "Users" list: devices are branches under their user, the user's name shows the number of devices, the
  device's system is under its name. On a phone the devices open under the user with a tap on "N of M"; what is open
  stays open when the list updates.
- The Russian sites of selected users can go through your own router or a server in Russia instead of straight from
  this server. A Russian group of exits is made in "Exits › Russian groups": each key is its own step in order, and if
  none answers — directly from the server. Who goes through which group is chosen in "Routing rules", the "Russian
  sites" block → "Choose users…"; the choice works for users with the "Russian sites direct" profile, the others go directly
  from the server as before. The internet provider of the router or of the server in Russia sees these connections. In
  the SSH menu the choice is shown in the user's card, and the command `kaskadctl rules ru-via` can set it too.
- The bot reaches Telegram through the exits of a group, so it works where Telegram is blocked too, for example on a
  server in Russia. The group is chosen in "Settings › Bot and AI agent" → "How the bot reaches Telegram", where you
  can also pick "Directly"; by default, as before, it is "Main". If the exits of the group do not answer while
  Telegram opens directly, the bot goes directly for a while and returns to the exits by itself. How the bot goes now
  is said in words in the panel, in the bot's SSH menu and by `kaskadctl bot proxy`.
- When the bot asks for a yes to a step after which devices will need new settings, "Yes" is about exactly the devices
  it named: if the devices have changed since, the button does nothing and the bot asks again.
- "Share" works now. In "Overview › Server check › Now" the button opens a window that makes a 15-second clip (GIF) or
  a picture (PNG) with the numbers of the latest check: square or post, dark or light theme, Russian or English. The
  IP, the domain and the name of the server never get into the frame; the tariff, the country and the processor model
  can be added with switches. Next to the date is the time of the check in UTC and in Moscow time; under download and
  upload you see which point was measured, under latency and loss — which DNS the server pinged. In the bot — the
  button "📤 Share the check" on the "💻 System" screen and the command `/share`: the bot sends a link that opens this
  window in the panel. If a check shows that the server is clearly worse than usual, the bot says so.
- "Overview › Server check › Now" has a new card "From your device to the server": the button "Run test" measures in
  about 20 seconds the latency, download and upload between your browser and the server and shows how much the latency
  grows under load. It measures the path, not the server itself. How much traffic it takes is written next to the
  button, on a mobile network the panel asks once more; the number of tests per hour and per day is limited, and the
  history is kept only on this device. The test works with the panel open both by IP and by domain.

**3.3.7.9 — история активности людей, российские выходы, окна VLESS по макету**

- Линия активности в «Людях» теперь рисуется по настоящим данным. Сервер сам копит историю: когда устройство было на
  связи и сколько трафика прошло — по 5 минут за сутки, по часу за 30 дней, итоги по дням за 400 дней. Адреса, сайты и
  отдельные соединения не записываются. История видна только администратору, страница человека её не показывает.
  Выключить и стереть — «Настройки › Хранение данных», «Хранить историю активности». Посмотреть из командной строки:
  `kaskadctl gw activity <человек|устройство>`.
- После обновления история начинается с нуля. Прежние графики выходов и «Проверка сервера» остаются как были.
- Российские выходы проверяются без частых обращений к сайтам — по времени соединения. Сообщения бота о них называют
  ключи по именам, а короткие пропадания собираются в одну сводку. О долгом сбое российской сети сервера бот пишет один
  раз. Выбор российской группы для людей появится в следующих версиях.
- Если выход AWG с именем хоста перестал отвечать, Kaskad сам заново узнаёт его адрес — не чаще раза в 5 минут.
- Окна VLESS — как в макете: имена устройств видны сразу, окна сайта короче. «Убрать домен» и «Выключить сайт» —
  красной кнопкой, как и без VLESS. На телефоне в списке протоколов виден режим VLESS.

*In English.* **3.3.7.9 — the history of people's activity, Russian exits, VLESS windows as designed**

- The activity line in "People" now shows real data. The server keeps the history itself: when a device was connected
  and how much traffic went through — every 5 minutes for a day, every hour for 30 days, daily totals for 400 days.
  Addresses, sites and single connections are not written. Only the admin sees the history, the person's page does not
  show it. To turn it off and erase it — "Settings › Data storage", "Keep activity history". To view it from the
  command line: `kaskadctl gw activity <person|device>`.
- After the update the history starts from zero. The exits' charts and "Server check" stay as they were.
- Russian exits are checked without frequent requests to sites — by the time of the connection. The bot's messages about
  them name the keys, and short outages come as one summary. About a long outage of the server's Russian network the bot
  writes once. Choosing a Russian group for people comes in the next versions.
- If an AWG exit with a host name stops answering, Kaskad looks up its address again by itself — not more than once in
  5 minutes.
- The VLESS windows are as designed: device names are seen at once, the site windows are shorter. "Remove the domain"
  and "Turn off the site" have a red button, as without VLESS. On a phone the protocols list shows the VLESS mode.

**3.3.7.8 — VLESS: свой сертификат (TLS) по умолчанию**

- Новая установка VLESS на сервере с доменом и сертификатом сама включает сайт на домене: VLESS работает в TLS со
  своим доменом на 443. Без домена — Reality, а когда домен и сертификат появятся и ссылок ещё никто не получал, VLESS
  перейдёт на TLS сам. Если ссылки уже выданы, Kaskad только рекомендует переход: называет устройства и говорит, как
  перейти, а цена предупреждает, что сайт на домене включится вместе с переходом.
- «Маскировка VLESS» в SSH-меню (17 → 1 → VLESS) вместо «Сменить сайт маскировки» и «Режим по сайту узла»:
  «1) Свой сертификат (TLS) — рекомендуем» и «2) Reality». По умолчанию предлагается текущий режим. Если TLS сейчас
  нельзя, пункт 1 называет причину и что исправить.
- В панели — окно «Маскировка VLESS» (Протоколы → VLESS → «Маскировка…»): свой сертификат первым, ниже Reality,
  цена — до нажатия. Режим — в имени карточки («VLESS · TLS» / «VLESS · Reality»), причина Reality — строкой под
  ним, в раскрытой — кнопка, которая устраняет причину, или рекомендация перейти на TLS с ценой. «Режим по сайту
  узла» убран.
- Мастер установки на шаге «Домен» включает сайт по «Дальше» — VLESS переходит на TLS; «Не включать сайт»
  оставляет Reality с согласием. Есть устройства VLESS — сначала цена: кому выдать ссылки заново.
- Reality при возможном TLS — сознательный выбор: сначала сайт маскировки, затем текст рисков и «Понимаю риски».
  Согласие записывается. Бот согласия не даёт: он показывает режим, причину и рекомендацию, а переключать — в панели
  или SSH-меню.
- Включение и выключение сайта, «Убрать домен» (в панели, боте и SSH-меню), переход между TLS и Reality, шаг
  мастера «сайт» сначала называют цену: кому придётся выдать ссылки VLESS заново. Без согласия ничего не меняется.
- Если смена домена не удалась и откат не вернул VLESS на прежние ссылки, Kaskad так и говорит и называет, кому выдать
  ссылки заново.
- Серверы после обновления работают как раньше: режим VLESS не меняется, пока вы его не выберете.

*In English.* **3.3.7.8 — VLESS: own certificate (TLS) by default**

- A new install of VLESS on a server with a domain and its certificate turns on the site on the domain by itself:
  VLESS works in TLS with its own domain on 443. Without a domain — Reality; when the domain and the certificate come
  and nobody has got links yet, VLESS goes to TLS by itself. If links are given out already, Kaskad only recommends the
  switch: it names the devices and says how to switch, and the price warns that the site on the domain goes on with
  the switch.
- “VLESS masking” in the SSH menu (17 → 1 → VLESS) instead of “Change masking site” and “Match the mode to the
  server’s site”: “1) Own certificate (TLS) — recommended” and “2) Reality”. The current mode is the default. If TLS
  isn’t possible now, item 1 names the reason and what to fix.
- In the panel — the “VLESS masking” window (Protocols → VLESS → “Masking…”): own certificate first, Reality below,
  the price before you press. The mode is in the card’s name (“VLESS · TLS” / “VLESS · Reality”), the reason for
  Reality is a line under it; the open card has a button that removes the reason or the recommendation to switch to
  TLS with its price. “Match the mode to the server’s site” is gone.
- The setup wizard turns the site on at the “Domain” step on “Next” — VLESS moves to TLS; “Don’t turn on the site”
  keeps Reality with the consent. With VLESS devices the price comes first: whom to give the links again.
- Reality while TLS is possible is a choice made on purpose: the masking site first, then the text of the risks and
  “I understand the risks”. The consent is recorded. The bot gives no consent: it shows the mode, the reason and the
  recommendation, and the switch is in the panel or the SSH menu.
- Switching the site on or off, “Remove the domain” (in the panel, the bot and the SSH menu), moving
  between TLS and Reality, the wizard step “site” name the price first: who will need the VLESS links again. Without a
  yes nothing changes.
- If a change of the domain fails and the undo does not bring VLESS back to its old links, Kaskad says so and names
  whom to give the links again.
- Servers work as before after the update: the VLESS mode does not change until you choose it.

**3.3.7.7 — новый вид панели и проверка сервера**

- Панель в новом виде: у каждого раздела своё меню второго уровня. «Обзор» собирает главное на одном экране.
  «Настройки» разложены по частям.
- «Люди» и «Все выходы» — плотные таблицы: свёрнутая строка, раскрытие по нажатию. В строке — линия активности за сутки.
  Можно выбрать плотность и показать только работающие или только с проблемой. «Группы» тоже показаны строками.
- Пометка ⚠РФ показана один раз — в «Списках».
- Новое — проверка сервера: процессор, память, диск, канал и сеть. Быстрая или полная проверка запускается кнопкой
  «Проверить сейчас» в «Обзор › Проверка сервера», в SSH-меню (пункт 22 «Нагрузка и сеть сервера» → «Проверить
  сервер»), командой `kaskadctl host bench` и из MCP (`host_bench`).
  - Каждое звено сравнивается с тем, как обычно работает этот же сервер: «в целом 100 от обычного» — значит, как
    всегда. Сравнение появляется, когда накопятся 3 дня истории. Порог отметок ▲/▼ задаётся в «Настройки › Проверка
    сервера».
  - Проверки можно поставить в расписание по дням и времени: в панели, в SSH-меню («Расписание проверок») и командой
    `kaskadctl host bench schedule`. В «Истории проверок» — каждая проверка подробно, сравнение двух и выгрузка.
  - Бот сообщает, когда проверка закончилась и когда проверки по расписанию пропущены, потому что сервер был занят.
  - Для тестов процессора, памяти и диска нужны программы sysbench и fio, для замера отдачи до точек провайдеров —
    iperf3. Если их нет, Kaskad спросит, ставить ли их; без согласия ничего не ставит. Проверка по расписанию
    программы не устанавливает.
  - Кнопка «Поделиться» заработает в версии 3.3.7.10.
- Сборка модуля ядра AmneziaWG при нехватке памяти теперь честно об этом говорит и сохраняет журнал сборки. Мы рекомендуем
  сервер от 2 ГБ памяти.
- Старые ссылки на разделы панели ведут на новые места.

*In English.* **3.3.7.7 — a new panel look and the server check**

- The panel has a new look: each section has its own second-level menu. "Overview" puts the main things on one screen.
  "Settings" are split into parts.
- "People" and "All exits" are dense tables: a collapsed row that opens on a tap, with a one-day activity line in the
  row. You can pick the density and show only the working ones or only the ones with a problem. "Groups" are shown as
  rows too.
- The ⚠RU mark is shown once, in "Lists".
- New: the server check — processor, memory, disk, channel and network. A quick or a full check starts with "Check
  now" in "Overview › Server check", in the SSH menu (item 22 "Server load & network" → "Check the server"), with
  `kaskadctl host bench` and from MCP (`host_bench`).
  - Each link is compared with how this same server usually works: "overall 100 of usual" means as always. The
    comparison appears after 3 days of history. The ▲/▼ mark threshold is set in "Settings › Server check".
  - Checks can be put on a schedule by days and time: in the panel, in the SSH menu ("Check schedule") and with
    `kaskadctl host bench schedule`. "Check history" shows each check in detail, compares two checks and exports
    them.
  - The bot tells you when a check has ended and when scheduled checks were skipped because the server was busy.
  - The processor, memory and disk tests need the programs sysbench and fio, the upload test to the points of the
    providers needs iperf3. If they are missing, Kaskad asks whether to install them; without a yes it installs
    nothing. A scheduled check never installs programs.
  - The "Share" button starts working in version 3.3.7.10.
- When there is not enough memory to build the AmneziaWG kernel module, Kaskad now says so plainly and keeps the build
  log. We recommend a server with 2 GB of memory or more.
- Old links to panel sections lead to their new places.

**3.3.7.6 — быстрая настройка снова с оформлением**

- В 3.3.7.5 мастер быстрой настройки на новых серверах открывался без оформления: не загружались шрифты, цвета и
  часть кнопок. Мастер брал общие файлы панели с корня порта, а 3.3.7.5 закрыл корень от сканеров. Теперь, пока мастер
  открыт, сервер отдаёт ему только эти файлы. Сама панель и всё остальное на корне порта по-прежнему не открываются.
- Если мастер уже открылся без оформления — обновите Kaskad и откройте быструю настройку заново из меню `gokaskad`.

*In English.* **3.3.7.6 — the quick setup has its look again**

- In 3.3.7.5 the quick setup wizard on new servers opened without its look: fonts, colors and some buttons did not
  load. The wizard took the shared files of the panel from the root of the port, and 3.3.7.5 closed the root to
  scanners. Now, while the wizard is open, the server gives it only these files. The panel itself and everything else
  at the root of the port still do not open.
- If the wizard has already opened without its look, update Kaskad and open the quick setup again from the `gokaskad`
  menu.

**3.3.7.5 — адрес панели с секретным путём**

Доступ к панели из интернета по порту теперь тоже открывается только по секретному адресу — так же, как панель на
домене: `https://адрес:порт/app-…/`. По прежнему адресу без пути — корень порта, страница входа, файлы панели —
отвечает обычная страница «не найдено», и по ней не видно, что там панель. Если доступ из интернета был включён, после
обновления старый адрес без пути сразу перестаёт открываться; новый — в меню сервера (пункт 18 и шапка главного меню:
F1 или «п» — показать целиком) и в `kaskadctl panel status --show`. Войти в панель после обновления нужно заново.
Страницы людей и выданные им ссылки работают как раньше.

- Ссылки людей — страницы, подписки для приложений, QR-коды, ссылки в боте и в меню — с сайтом на домене теперь
  строятся на домене. Уже выданные ссылки с портом открываются, пока включён запасной вход по порту; «Выключить
  запасной вход» предупреждает, что они перестанут открываться. Без домена панель и ссылки людей — по порту, на
  сертификате Let’s Encrypt для IP-адреса, если он выпущен; иначе — на самоподписанном.
- «Сменить домен» и «Убрать домен» предупреждают, что ссылки людей на домене перестанут открываться и людям нужно
  выдать новые. Если вход по порту выключен, «Убрать домен» сначала включает его — иначе у панели и у людей не
  останется адреса.
- На новой установке вход по порту выключается сам — после первого входа администратора в панель через домен и только
  если ни одной ссылки людей с портом ещё не выдавалось. Иначе он остаётся, а «Адрес панели» подсказывает, что его
  можно выключить. На обновлённых серверах он остаётся как был.

- У панели один секретный адрес. С сайтом на домене главный адрес — на домене, а вход по порту — запасной, по тому же
  секрету; «Сменить секретный адрес» меняет оба.
- В «Настройках» адрес панели показывает одна карточка «Адрес панели» (раздел «Доступ к панели»): маска, «Показать
  полностью», «Скопировать», «Сменить секретный адрес» и строка о запасном входе с кнопкой «Выключить запасной вход».
  Блок «Новый адрес панели» из карточки сертификата домена убран.
- Переключатели «на сертификате домена» для SSTP и OpenConnect есть и в карточках этих протоколов, в «Подробнее»: это
  та же настройка, что в «Настройках», с тем же предупреждением о настройках устройств.

*In English.* **3.3.7.5 — the panel address with a secret path**

Access to the panel from the internet by the port now also opens only at a secret address — just like the panel on the
domain: `https://address:port/app-…/`. The old address without the path — the root of the port, the login page, the
panel files — answers with an ordinary “not found” page that does not show a panel is there. If access from the
internet was on, the old address without the path stops opening right after the update; the new one is in the server
menu (item 18 and the head of the main menu: F1 or p shows it in full) and in `kaskadctl panel status --show`. Sign in
to the panel again after the update. People’s pages and the links given to them work as before.

- People’s links — pages, subscriptions for apps, QR codes, links in the bot and in the menu — are now built on the
  domain when the site on the domain is on. Links with the port given earlier keep opening while the backup entry by
  port is on; “Turn off the backup entry” warns that they stop opening. Without a domain the panel and people’s links
  are on the port, with a Let’s Encrypt certificate for the IP address if it was issued; otherwise a self-signed one.
- “Change domain” and “Remove domain” warn that people’s links on the domain stop opening and people need new ones.
  If the entry by the port is off, “Remove domain” switches it on first — otherwise neither the panel nor people keep
  an address.
- On a new install the entry by the port goes off by itself — after the admin’s first sign-in to the panel through the
  domain, and only if no people’s link with the port has been given yet. Otherwise it stays, and “Panel address”
  hints that it can be turned off. On updated servers it stays as it was.

- The panel has one secret address. With the site on the domain the main address is on the domain, and the entry by
  the port is a backup one under the same secret; “Change secret address” changes both.
- In “Settings” one card, “Panel address” (the “Panel access” section), shows the panel address: masked, “Show in
  full”, “Copy”, “Change secret address” and a line about the backup entry with “Turn off the backup entry”. The
  “New panel address” block is gone from the domain certificate card.
- The “on the domain certificate” switches for SSTP and OpenConnect are in the cards of these protocols too, under
  “Details”: the same setting as in “Settings”, with the same warning about device settings.

**3.3.7.4 — основа российских групп**

Внутри Kaskad готова основа российских групп. Включить их пока нельзя: выбор российской группы для человека или
устройства появится в следующих версиях, а в панели пункт «Российская» помечен «Появится в следующем обновлении». У
тех, кто обновляется, люди, группы, маршруты и ⚠РФ остаются как были.

Когда выбор появится:
- российские сайты человека или устройства пойдут через его российскую группу — выход в России или свой ключ,
  например домашний роутер; остальное — по его зарубежному маршруту;
- резерв — второй и третий ключ по уровням; если не отвечают все, российские сайты откроются напрямую с адреса
  сервера или закроются — как выбрано у группы;
- российский выход проверяется по российским адресам, без зарубежных;
- смена роутера закроет только открытые соединения xray через прежний роутер, сам xray не перезапускается;
- частота проверок группы — «Часто» или «Лениво»; у группы «Дом» по умолчанию «Часто», и пропавший домашний роутер
  заметен примерно за минуту.

*In English.* **3.3.7.4 — the groundwork of Russian groups**

The groundwork of Russian groups is inside Kaskad. They cannot be turned on yet: choosing a Russian group for a person
or a device comes in the next versions, and the “Russian” item in the panel is marked “Comes in the next update”. On
update, people, groups, routes and the ⚠RU marks stay as they were.

When the choice arrives:
- the Russian sites of a person or a device will go through their Russian group — an exit in Russia or your own key,
  for example a home router; the rest follows their foreign route;
- reserve — a second and a third key by tiers; if none answers, Russian sites open directly from the server’s address
  or are closed, as the group is set;
- a Russian exit is checked by Russian addresses, without foreign ones;
- changing the router closes only the open xray connections through the old router, xray itself does not restart;
- the group’s check frequency is “Often” or “Lazy”; a “Home” group defaults to “Often”, and a lost home router is
  noticed in about a minute.

**3.3.7.3 — панель: вёрстка, приложения incy и Karing, выход и отзыв доступа, карточки протоколов**

- Вёрстка панели по замечаниям. Подробности входа VLESS и Hysteria2 свёрнуты в «Подробнее»; строка журнала в
  карточке «не работает» — без служебных символов и не длиннее двух строк. Убраны пустоты в карточках «Протоколов»
  и в окне выдачи, «Настройки» — в одну колонку. На телефоне кнопки окон
  подписаны целиком, длинные имена в списках переносятся на вторую строку. Смена раздела закрывает открытые боковые
  панели.
- В списке приложений для подключения — incy и Karing там, где у них есть официальные сборки: VLESS на Android,
  Android TV, Windows, macOS и Linux, Hysteria2 на iOS, macOS, Android, Windows и Linux.
- «Выйти» закрывает сеанс на сервере, и только после ответа сервера панель показывает вход. Если ответа нет —
  панель говорит «Выход не подтверждён». После выхода на странице не остаётся данных сервера.
- Отзыв доступа доходит до уже открытых вкладок. Это срабатывает, когда вы:
  - выключили доступ из интернета;
  - включили «Пароль и в SSH-туннеле»;
  - задали первый пароль или сменили его в SSH-меню;
  - вышли в другой вкладке;
  - закрыли мастер быстрой установки;
  - сменили секретный путь или домен панели за nginx.

  Вкладка с доступом по старым правилам сразу перестаёт получать живые данные, а её запросы больше не выполняются.
- Карточки протоколов точнее называют причину. Если порт 443/udp занят чужой программой, карточка Hysteria2 говорит
  об этом, а VLESS и SOCKS5 больше не пишут «порт 443/tcp занят». Если у Hysteria2 нет файла сертификата, он не
  читается, к нему не подходит ключ или вышел срок, карточка показывает «не работает» — и на «Обзоре» тоже — и
  предлагает кнопку «Применить настройки»: сервер запишет сертификат заново и перезапустит Xray шлюза. Если сертификат
  остался тем же, ключи устройств прежние; если сменился — панель покажет, кому выдать ключи заново.
  Если сертификат домена и это не помогло — продлите его в «Настройки → Домен и сайт».

*In English.* **3.3.7.3 — the panel: layout, the incy and Karing apps, sign-out and revoked access, protocol cards**

- The panel layout after the review. The details of the VLESS and Hysteria2 inbounds are folded under “Details”; the log
  line on a “not working” card has no control characters and takes at most two lines. The empty gaps in the Protocols
  cards and in the issue window are gone, and Settings is one column. On a phone the
  dialog buttons show their whole labels, and long names in lists wrap to a second line. Switching sections closes
  the side panels that are open.
- The list of apps to connect with has incy and Karing where they have official builds: VLESS on Android,
  Android TV, Windows, macOS and Linux, Hysteria2 on iOS, macOS, Android, Windows and Linux.
- “Sign out” ends the session on the server, and the panel shows the login only after the server answers. With no
  answer, the panel says “Sign-out not confirmed”. After signing out, no server data stays on the page.
- Revoked access reaches tabs that are already open. This works when you:
  - turn the access from the internet off;
  - turn on “Password in SSH tunnel too”;
  - set the first password or change it in the SSH menu;
  - sign out in another tab;
  - close the quick setup wizard;
  - change the secret path or the domain of the panel behind nginx.

  A tab whose access came from the old rules stops getting live data at once, and its requests are no longer carried
  out.
- Protocol cards name the cause more precisely. When port 443/udp is taken by another program, the Hysteria2 card
  says so, and VLESS and SOCKS5 no longer say “port 443/tcp is taken”. When Hysteria2 has no certificate file, cannot
  read it, the key does not fit it or it has expired, the card shows “not working” (and so does the Overview) and
  offers an “Apply settings” button: the server writes the certificate again and restarts the gateway’s Xray. If the
  certificate stayed the same, the devices keep their keys; if it changed, the panel shows whom to give new keys. With
  the domain certificate, if that does not help, renew it in Settings → Domain and site.

**3.3.7.2 — исправление безопасности: копия настроек и DNS устройств**

- Копия настроек (`.kbk`) больше не может выполнить команды на сервере. Файлы мониторинга из копии раньше
  восстанавливались как есть, а SSH-меню и служба мониторинга читали их как скрипт. Теперь Kaskad берёт из них только
  адрес сервера и числа (интервал, порог, пауза между уведомлениями) и записывает своим форматом; файл без них не
  переносится — Kaskad говорит об этом при восстановлении. Файлы, которые уже лежат на сервере, проверяются при
  обновлении: лишние строки убираются, негодные файлы удаляются, всё записывается в журнал `/var/log/kaskad.log`.
- Восстановление копии с испорченным текстом больше не обрывается на полпути: вся копия проверяется до того, как
  что-то меняется, а любой сбой по дороге возвращает сервер как было — из копии на нём ничего не остаётся.
- Ключи ИИ-агентов из копии больше не переносятся сами: агент с таким ключом управляет сервером по SSH. Перенести их
  можно только явно — отметкой в окне «Загрузить копию» панели, ответом «2» на вопрос SSH-меню или флагом
  `kaskadctl backup import … --agents`; делайте это только со своей копией. «Вернуть как было» возвращает ключи точно.
- Имена и заметки серверов из копии и из прежних версий больше не обрезаются до 64 знаков. Файл имён, который копия
  привезла в 3.3.5–3.3.7, при обновлении очищается от служебных символов терминала.
- DNS устройств WireGuard, AmneziaWG, IKEv2, L2TP и других протоколов шлюза больше не уходит мимо выхода из-за того,
  что у кого-то другого маршрут «напрямую». Раньше общий DNS шлюза в этом случае мог спрашивать имена у 1.1.1.1 прямо
  с сервера для всех устройств. Теперь у устройств, которые сейчас идут напрямую, свой DNS (служба
  `kaskad-gw-dnsdirect`), а остальные спрашивают имена только через выход; нет живого выхода — их DNS молчит.
  Устройствам «напрямую» имена отдают DNS-серверы самого сервера (те же, что у хостинга), 1.1.1.1 — запасом: у
  сервера в России 1.1.1.1 бывает недоступен. Порты этих служб устройствам напрямую закрыты.
- Режим «Только Россия» (все выходы лежат, у человека «Россия напрямую»): у устройств WireGuard, AmneziaWG и других
  протоколов шлюза российские сайты открываются по адресу и из кэша, а по новому имени — нет. Раньше имена в этом
  режиме иногда разрешались через 1.1.1.1 мимо выхода — это и была закрытая утечка.
- Справка SSH-меню называет верный номер пункта «Добавить ключ выхода»: 17 → 3 → 3, а при маршруте «напрямую» или
  «блок» — 17 → 3 → 2.
- `kaskadctl gw exit … --enable --name … --json`: если имя не принято уже после включения, ответ — один JSON.

*In English.* **3.3.7.2 — a security fix: the settings copy and the DNS of devices**

- A settings copy (`.kbk`) can no longer run commands on the server. The monitoring files of a copy used to be restored
  as they were, and the SSH menu and the monitoring service read them as a script. Now Kaskad takes only the server
  address and the numbers (interval, threshold, pause between alerts) from them and writes them in its own format; a
  file without them is not moved, and Kaskad says so during the restore. The files already on the server are checked
  on the update: extra lines are removed, bad files are deleted, all of it goes to the log `/var/log/kaskad.log`.
- Restoring a copy with damaged text no longer stops half-way: the whole copy is checked before anything changes, and
  any failure on the way brings the server back as it was — nothing of the copy stays on it.
- The AI agent keys of a copy are no longer brought over by themselves: an agent with such a key runs the server over
  SSH. They come only when asked for — a tick in the panel’s “Load a copy” window, the answer “2” in the SSH menu, or
  `kaskadctl backup import … --agents`; do it only with your own copy. “Undo” brings the keys back exactly.
- Server names and notes from a copy and from earlier versions are no longer cut to 64 characters. The names file a
  copy brought in 3.3.5–3.3.7 is cleaned of terminal control characters on the update.
- The DNS of WireGuard, AmneziaWG, IKEv2, L2TP and the other gateway protocols no longer goes past the exit because
  someone else has the route “direct”. Before, the shared gateway DNS could then ask 1.1.1.1 for names straight from
  the server for every device. Now the devices going directly at the moment have their own DNS (the service
  `kaskad-gw-dnsdirect`), and the others ask for names only through the exit; with no live exit their DNS is silent.
  The devices going directly get names from the server’s own DNS servers (the hosting’s), with 1.1.1.1 as a reserve:
  a server in Russia may not reach 1.1.1.1 at all. The ports of these services are closed to the devices.
- The “Russia only” mode (every exit down, the person has “Russia directly”): for WireGuard, AmneziaWG and the other
  gateway protocols Russian sites open by address and from the cache, not by a new name. Before, names in this mode
  sometimes resolved through 1.1.1.1 past the exit — that was the leak now closed.
- The SSH menu guide gives the right number of “Add an exit key”: 17 → 3 → 3, and 17 → 3 → 2 with the route “direct”
  or “block”.
- `kaskadctl gw exit … --enable --name … --json`: when the name is refused after the switch, the answer is one JSON.

**3.3.7.1 — исправления 3.3.7, вход Hysteria2, группы выходов в kaskadctl и SSH-меню, переименование**

- **Ни одного включённого выхода** (не добавлены, выключены или сняты квотой), а у кого-то на сервере маршрут
  «напрямую». Раньше сервер сам узнавал адреса сайтов остальных людей мимо выхода — их имена видел провайдер
  сервера. Теперь их трафик блокируется: у людей с «Россия напрямую» российские сайты не открываются ни по имени, ни
  по адресу — на VLESS и SOCKS5 раньше открывались, на новом Hysteria2 так же закрыты. Если выходы есть, но не
  работают, всё как раньше.
- **«Россия напрямую» при повреждённом списке организаций ⚠РФ.** Если список не читается, согласие не записывается
  ни при установке, ни в SSH-меню, панели, боте или у ИИ-агентов: Kaskad пишет, что не прочитал список организаций
  ⚠РФ, и советует обновиться. Путь к файлу — в журнале.
- **Лента событий групп.** «Весь трафик идёт напрямую» больше не теряется, если за минуты до этого был сказан блок.
  Итог окна называет верный шаг, число устройств и название группы — и после перезапуска сборщика.
- **Здоровье сервера:** серьёзный уровень везде одними словами — «Есть серьёзные неполадки» (было «Серверу плохо»);
  «Повторов TCP» на тихом сервере не мигает: при малом числе повторов уровень не поднимается, а предупреждение
  держится, пока доля не опустится ниже 1,5%.
- **Новый вход Hysteria2 (UDP).** Устройства подключаются по Hysteria2: ссылка `hysteria2://`, QR-код и подписка, как
  у VLESS. С доменом — его сертификат, без домена — свой сертификат с отпечатком в ссылке. Маскировка Salamander и
  смена портов (диапазон до 100 портов) — в карточке входа; там же предупреждение, если домена нет. Блокировки UDP
  в мобильных сетях РФ не проверены — если не подключается, VLESS (TCP). Роутеры Hysteria2 не поддерживают — для них
  AmneziaWG или WireGuard. Добавление устройства не перезапускает остальные подключения.
- **Группы выходов — в kaskadctl, SSH-меню и для ИИ-агентов.** `kaskadctl gw groups` показывает группы, уровни и
  устройства без интернета; выход можно увести в запас, вернуть, поставить на обслуживание, задать ему квоту, перенести
  в другую группу; группу можно удалить. Перед необратимым Kaskad показывает, что изменится, и спрашивает цифрами.
  Маршрут человека или устройства можно направить на группу. В SSH-меню «Выходы» — пункт «Состояние и группы»
  (просмотр), «если выходы недоступны — как у группы». Настройка групп по-прежнему в панели.
- **Часовой пояс.** По умолчанию — Москва; сменить можно в мастере первой установки, в SSH-меню (11 → «Часовой пояс»),
  в `kaskadctl tz set` и у ИИ-агентов. По нему сбрасываются дневные квоты, считается трафик за день и время в
  уведомлениях; системный пояс сервера не меняется.
- **Ключ выхода с непроверенным сертификатом.** `kaskadctl gw exit-preview --tofu` показывает отпечаток сертификата;
  `kaskadctl gw exit-add --pin-tofu <отпечаток>` добавляет ключ, только если отпечаток тот же. ИИ-агентам — только с
  подтверждением человека.
- **Переименование.** Людей, устройства, выходы, подписи протоколов, подписки выходов, пробросы и серверы мониторинга
  можно переименовать в панели, SSH-меню, `kaskadctl` и у ИИ-агентов. Меняется только имя: ключи, ссылки подписок и
  маршруты работают как прежде, выданные раньше настройки остаются со старым именем. Имя — до 40 знаков.
- **SSH-меню** печатает старые имена с управляющими знаками безопасно — эти знаки показываются пробелом.

*In English.* **3.3.7.1 — fixes of 3.3.7, the Hysteria2 inbound, exit groups in kaskadctl and the SSH menu, renaming**

- **No exit is turned on** (none added, all turned off or taken out by the quota), and someone on the server has the
  route “Direct”. Before, the server itself looked up the addresses of the sites of everyone else past the exit — the
  provider of the server saw their names. Now their traffic is blocked: for people with “Russian sites direct” Russian
  sites don’t open — neither by name nor by address (on VLESS and SOCKS5 they opened before; on the new Hysteria2 they
  are closed the same way). If there are exits but they are down, nothing changes.
- **“Russian sites direct” with a damaged list of the ⚠RU organisations.** If the list can’t be read, the consent is
  not saved — neither at the install nor in the SSH menu, the panel, the bot or by AI agents: Kaskad says it could not
  read the list of the ⚠RU organisations and suggests updating. The path of the file is in the log.
- **The feed of group events.** “All traffic goes direct” is no longer lost when a block was told minutes before. The
  summary of the window names the right step, the number of devices and the group name — after a restart of the
  collector too.
- **Server health:** the serious level is said the same way everywhere — “Serious problems”; “TCP retransmits” no
  longer flickers on a quiet server: with few retransmits the level does not rise, and a warning stays until the share
  drops below 1.5%.
- **The new Hysteria2 inbound (UDP).** Devices connect over Hysteria2: a `hysteria2://` link, a QR code and the
  subscription, as with VLESS. With a domain — its certificate; without one — the server’s own certificate with its
  fingerprint in the link. Salamander obfuscation and port hopping (a range of up to 100 ports) are on the inbound card,
  with a warning when there is no domain. Blocking of UDP in Russian mobile networks has not been checked — if it does
  not connect, VLESS (TCP). Routers don’t support Hysteria2 — use AmneziaWG or WireGuard for them. Adding a device does not
  restart the other connections.
- **Exit groups — in kaskadctl, the SSH menu and for AI agents.** `kaskadctl gw groups` shows the groups, the tiers and
  the devices without internet; an exit can be put on standby, restored, put into maintenance, given a quota, moved to
  another group; a group can be deleted. Before an irreversible change Kaskad shows what changes and asks with numbers.
  The route of a person or a device can point to a group. The SSH menu “Exits” has “State and groups” (view only) and
  “if the exits are down — as its group”. Groups are still set up in the panel.
- **Time zone.** Moscow by default; change it in the first-install wizard, in the SSH menu (11 → “Time zone”), with
  `kaskadctl tz set` or by AI agents. It sets when day quotas reset, the traffic of the day and the time in
  notifications; the system zone of the server stays.
- **An exit key with an unverified certificate.** `kaskadctl gw exit-preview --tofu` shows the fingerprint of the
  certificate; `kaskadctl gw exit-add --pin-tofu <fingerprint>` adds the key only if the fingerprint is the same. AI
  agents — only with the person’s confirmation.
- **Renaming.** People, devices, exits, protocol labels, exit subscriptions, port forwards and monitored servers can be
  renamed in the panel, the SSH menu, `kaskadctl` and by AI agents. Only the name changes: keys, subscription links and
  routes keep working, settings issued before keep the old name. A name is up to 40 characters.
- **The SSH menu** prints old names with control characters safely — those characters are shown as spaces.

**3.3.7 — проверка и группы выходов, пометка ⚠РФ, здоровье сервера**

- **Внутри — всё из 3.3.6:** мобильная версия панели, поиск по всем настройкам, «Внешний вид» как у goAmnezia Pro и
  исправление безопасности 3.3.5.1 (подробнее — в записях ниже).
- **Проверка выходов.** Kaskad постоянно проверяет каждый выход: отклик и потери, по желанию — скорость и то,
  открываются ли сайты (например, YouTube). По итогам выход «годен», «ухудшен», «в запасе» или «снят». Когда выход
  считать ухудшенным, уводить в запас или снимать, задают условия; у каждого — порог возврата и сколько минут выход
  должен продержаться в норме, чтобы вернуться. В наборах «Экономно», «Стандарт» и «Строго» нестабильный выход (3
  падения за 15 минут) уходит в запас на 15 минут, если есть другие выходы. У выхода можно задать квоту трафика: когда
  она исчерпана, выход снимается, уходит в запас или Kaskad только сообщает. В подробностях выхода — графики. Бот
  сообщает, когда выход ухудшился, ушёл в запас, снят или снова годен и когда устройства переехали на другой выход;
  что присылать — в «Настройки → Уведомления». Kaskad следит и за страной выхода: сменилась — сообщает. Проверки шлют
  меньше лишних пакетов, а сколько трафика уйдёт на них в сутки, видно в карточке группы.
- **Новые ключи выхода: Hysteria2, Shadowsocks, Trojan и VMess** — ссылкой (`hysteria2://`, `ss://`, `trojan://`,
  `vmess://`) или в подписке, как VLESS. Адрес сервера в ключе проверяется так же строго, как у VLESS и AmneziaWG в
  3.3.6: ключ, который указывает на этот сервер или служебные адреса хостера, не добавляется.
- **Группы выходов** — вкладка «Выходы → Группы». В группе выходы стоят по уровням: устройства идут на первый уровень,
  где есть годный выход, следующий уровень — запасной; когда первый снова годен 10 минут подряд (срок можно изменить),
  устройства возвращаются. Способ выбора на уровне — поровну, лучший отклик, по весам или по скорости. В карточке
  группы — наборы проверок «Экономно», «Стандарт» и «Строго» (или свой) и условия; в подробностях выхода — его
  состояние, квота и графики. Маршрут человека и устройства можно направить на группу, а не только на один выход; в
  карточке «Маршрут по умолчанию» кнопка «Что изменится» до сохранения показывает, какие устройства переедут. Новый
  сервер сразу работает по набору «Стандарт». Обновлённый — «как раньше» (без условий), с плашкой «Включить
  «Стандарт»?». Для группы «Основная» есть режим «по соединениям» (по умолчанию выключен): каждое соединение выбирает
  выход отдельно, и сайты могут видеть разные IP. Вкладка «Группы», наборы, условия и плашка «Включить «Стандарт»?»
  пока только на компьютере — на телефоне они появятся следующим выпуском.
- **Пометка ⚠РФ.** Ресурсы Meta (кроме WhatsApp) и ФБК во встроенном списке «всегда через выход» помечены ⚠РФ — ресурс
  признан экстремистским в РФ. Пометка видна в «Правилах», на схеме, в «Куда пойдёт трафик?», в SSH-меню, в MCP и в
  мастере установки, а бот присылает сообщение о ⚠РФ. «Россия напрямую» включается только с галочкой «Скрипт не
  используется на территории РФ»; галочка относится к показанным организациям — появится новая, Kaskad попросит
  подтвердить снова. Без галочки весь трафик идёт по маршруту, как при «всё через выход». На сервере, где «Россия
  напрямую» уже работала, всё остаётся как раньше: панель и SSH-меню показывают плашку с просьбой подтвердить, бот
  присылает одно сообщение.
- **Здоровье сервера.** На «Обзоре» (и на телефоне) — светофор «Сервер»: процессор, память, диск, сеть, службы шлюза,
  сертификаты, часы. В боте экран «💻 Система» начинается с того же светофора, и бот присылает сообщения о проблемах
  сервера. Лёгкие пробы сети (раз в ≈ 30 с по 3 пакета ping к трём точкам) показывают потери и отклик сети хостера: на
  новой установке они включены, на обновлённом сервере выключены — Kaskad подскажет в итоге обновления, как включить:
  пункт 22 SSH-меню «Нагрузка и сеть сервера» или `kaskadctl host set --probes on`. Сводка — `kaskadctl host health` и
  в MCP.
- **Что важно при обновлении:** всё работает как раньше, делать ничего не нужно. Если «Россия напрямую» включена,
  подтвердите галочку по плашке. Пробы сети включаются вручную (см. выше), набор «Стандарт» — кнопкой в «Выходы →
  Группы» на компьютере. Одно отличие: если выключены или сняты все выходы, имена сайтов больше не разрешаются мимо
  них — российские сайты по имени тогда не откроются и у людей с «Россия напрямую» (раньше открывались через VPN
  SOCKS5 и VLESS).
- **Следующим выпуском:** российские группы выходов, группы выходов на телефоне, переименование людей и устройств
  (выходы, группы и уровни переименовываются уже сейчас), вход Hysteria2 на этом сервере, «Настройки → Время», тест
  сервера с баллом и звездой, расписание его проверок и «Поделиться» результатом.

*In English.* **3.3.7 — exit checks and exit groups, the ⚠RU mark, server health**

- **Includes everything of 3.3.6:** the mobile version of the panel, search across every setting, Appearance as in
  goAmnezia Pro and the security fix of 3.3.5.1 (see the entries below).
- **Exit checks.** Kaskad keeps checking every exit: response time and losses, and if you like, speed and whether
  sites open (YouTube, for example). As a result an exit is “healthy”, “degraded”, “standby” or “out”. Conditions set
  when an exit counts as degraded, goes to standby or is taken out; each has a return threshold and the minutes the
  exit has to stay fine to come back. In the “Economy”, “Standard” and “Strict” sets an unstable exit (3 failures in
  15 minutes) goes to standby for 15 minutes if there are other exits. An exit can have a traffic quota: when it is
  used up, the exit is taken out, goes to standby, or Kaskad only notifies. The details of an exit show charts. The
  bot tells you when an exit got degraded, went to standby, was taken out or is healthy again, and when devices moved
  to another exit; what it sends is set in Settings → Notifications. Kaskad also watches the country of an exit and
  tells you when it changes. The checks send fewer needless packets, and the card of a group shows how much traffic
  they take a day.
- **New exit keys: Hysteria2, Shadowsocks, Trojan and VMess** — as a link (`hysteria2://`, `ss://`, `trojan://`,
  `vmess://`) or in a subscription, like VLESS. The server address in the key is checked as strictly as for VLESS and
  AmneziaWG in 3.3.6: a key pointing to this server or to the hoster’s service addresses is not added.
- **Exit groups** — the Exits → Groups tab. In a group, exits stand on levels: devices go to the first level with a
  healthy exit, the next level is the backup one; when the first is healthy for 10 minutes in a row (the time can be
  changed), devices come back. The way of picking on a level is evenly, best response, by weight or by speed. The card
  of a group has the check sets “Economy”, “Standard” and “Strict” (or a custom one) and conditions; the details of an
  exit show its state, quota and charts. The route of a person and of a device can point to a group, not only to one
  exit; in the “Default route” card, “What will change” shows which devices will move before you save. A new server
  works with the “Standard” set at once. An updated one works “as before” (no conditions), with the banner “Turn on
  “Standard”?”. The “Main” group has the “Per connection” mode (off by default): each connection picks an exit on its
  own, and sites may see different IPs. The Groups tab, the sets, the conditions and the “Turn on “Standard”?” banner
  are on a computer only for now — on a phone they come in the next release.
- **The ⚠RU mark.** Meta resources (except WhatsApp) and FBK in the built-in “always via an exit” list are marked ⚠RU
  — recognised as extremist in Russia. The mark is shown in the routing rules, on the scheme, in “Where will the
  traffic go?”, in the SSH menu, in MCP and in the setup wizard, and the bot sends a message about ⚠RU. “Russian sites
  direct” turns on only with the tick “The script is not used in the Russian Federation”; the tick covers the
  organizations shown — when a new one appears, Kaskad asks to confirm again. Without the tick all traffic follows the
  route, as with “everything via an exit”. On a server where “Russian sites direct” already worked, everything stays
  as before: the panel and the SSH menu show a banner asking to confirm, and the bot sends one message.
- **Server health.** The Overview (on a phone too) has the “Server” light: CPU, memory, disk, network, the gateway
  services, certificates, the clock. In the bot the “💻 System” screen starts with the same light, and the bot sends
  messages about server problems. Light network probes (every ≈ 30 s, 3 ping packets to three points) show the losses
  and response time of the hoster’s network: on a new install they are on, on an updated server they are off — the
  summary of the update tells you how to turn them on: item 22 of the SSH menu “Server load & network” or `kaskadctl
  host set --probes on`. The summary is in `kaskadctl host health` and in MCP.
- **What matters when updating:** everything works as before, nothing needs to be done. If “Russian sites direct” is
  on, confirm the tick from the banner. Network probes are turned on by hand (see above), the “Standard” set — by the
  button in Exits → Groups on a computer. One difference: when all exits are off or removed, site names are no longer
  resolved around them — Russian sites by name then don’t open even for people with “Russian sites direct” (they used
  to open over SOCKS5 and VLESS).
- **In the next release:** Russian exit groups, exit groups on a phone, renaming people and devices (exits, groups and
  levels can be renamed already), a Hysteria2 inbound on this server, Settings → Time, the server test with a score
  and a star, a schedule of its checks and sharing its result.

**3.3.6 — панель на телефоне, поиск по всем настройкам, «Внешний вид» как у goAmnezia Pro**

- **Уже содержит исправление безопасности 3.3.5.1:** адрес и порт ключа в «Прокси для API Telegram» всегда
  проверяются, имена ключей в SSH-меню — без служебных символов терминала (подробнее — в записи 3.3.5.1 ниже).
  Перезагружать сервер после обновления на 3.3.6 не нужно — даже если после обновления с 3.3.5 или раньше его так и
  не перезагрузили: подключения AmneziaWG, поднятые прежней версией, Kaskad сам пересобирает по новым правилам.
- **Ключи AmneziaWG проверяются строже.** Адрес клиента в ключе (Address) — только из частных сетей (10.x,
  172.16–172.31.x, 192.168.x, 100.64–100.127.x, fc…/fd…) и не из сетей, маршрутов и DNS этого сервера и его шлюза.
  Адрес сервера (Endpoint) — не сам этот сервер: имя из ключа Kaskad проверяет сам и подключается по найденному IP.
  Такой ключ не добавляется: меню, панель и подписка говорят «ключ не подходит, попросите новый». Если он уже был
  в пуле, после обновления его подключение снимается. Ключ WARP с двумя строками Address (IPv4 и IPv6) теперь берёт
  адрес IPv4 и встаёт и там, где уже работает WARP goTelegram или goWARP. Ключ WARP, добавленный в 3.3.5 и снятый
  после обновления, — добавьте тот же файл .conf заново: новая версия возьмёт из него адрес IPv4. Ключ устройства
  другого сервера Kaskad годится как выход, если шлюзы двух серверов на разных сетях. По умолчанию оба берут
  10.77.0.0/16 — тогда Kaskad говорит «адрес клиента 10.77.0.10 попадает в сеть шлюза этого сервера 10.77.0.0/16»:
  переведите шлюз одного из серверов на другую сеть (в панели: Настройки › Шлюз › Сеть шлюза — там видна
  свободная сеть, например 10.78.0.0/16; устройства этого шлюза получат новые адреса, их ключи придётся выдать
  заново — выбирайте сервер, где устройств меньше). Имя сервера из ключа Kaskad
  разрешает, когда поднимает подключение (и при каждом его перезапуске): не разрешилось — подключение закрыто, трафик
  этого выхода не идёт мимо него; Kaskad пробует снова (первый час — раз в минуту, потом раз в 10 минут) и, когда DNS
  ответит, поднимает подключение сам (и на сервере, где включён только бот). Адрес сервера VLESS и Endpoint
  AmneziaWG тоже не могут указывать на этот сервер или служебные адреса хостера: 127.0.0.1, localhost, адрес
  метаданных 169.254.169.254, имя без точки (например, `vpn`), имена в зонах `.internal` и `.localhost.localdomain` —
  в том числе с точкой в конце (`localhost.`). Такой ключ, уже лежавший в пуле, после обновления снимается.
- **Новая мобильная версия панели.** На телефоне панель теперь своя, а не уменьшенная компьютерная: вкладки внизу
  экрана, остальные разделы — на странице «Ещё», списки людей, выходов и пробросов — строками, подробности — во весь
  экран, меню «⋯» и действия — листом снизу. Кнопка «Поделиться» у человека собирает в одном месте его страницу,
  подписку и QR или файл для устройства. На планшете в «Людях» список и подробности стоят рядом.
- **Поиск по всей панели.** Поле поиска — в шапке (на телефоне — под заголовком), открывается и с клавиатуры: ⌘K на
  Mac, Ctrl+K на Windows и Linux, «/» вне полей ввода. Ищет не только разделы, а каждую настройку и действие —
  по названию, подсказке и похожим словам на русском и английском («пароль» → «Настройки → Доступ к панели →
  Пароль панели»), а также людей, устройства, выходы, протоколы и пробросы («порт 443»). У каждого результата виден
  путь; выбор открывает нужное место и на пару секунд подсвечивает его. Последние выборы — в «Недавних».
- **«Внешний вид» — как у goAmnezia Pro.** Готовые темы, акцент, тема, оттенок фона, карточки, кнопки, скругление,
  меню, размер текста, подробность, яркие статусы, анимации и язык — в том же порядке, что у goAmnezia Pro, и
  одинаково в шторке, на телефоне и в «Настройках». Акцент «Каскад» — мятный в тёмной теме и фиолетовый в светлой;
  лишний двойной кружок в тёмной теме убран.
- **Мелкие исправления:**
  - на телефоне касание корзины другого выхода, пока открыт вопрос «Удалить?», открывает его вопрос с первого раза, и
    список под пальцем не прыгает;
  - после Esc, Enter или удаления курсор клавиатуры остаётся рядом — на кнопке или строке, а не в начале страницы;
  - подсветка найденного видна и в тёмной теме;
  - «Только этот выход выбран в маршруте: устройства «a», «b»» — имена одной строкой, без повтора слова;
  - в «Прокси для API Telegram» ключ назван своей подписью («Мой выход»), а не именем из строки подписки
    («3 GB left»);
  - удаление выхода в SSH-меню записывается в журнал, как в панели;
  - ключ, добавленный дважды: если при удалении копии маршруты не перешли из-за сбоя шлюза, Kaskad больше не советует
    «повторите», а говорит, что повтор не поможет, и предлагает сначала проверить шлюз.

*In English.* **3.3.6 — the panel on a phone, search across every setting, Appearance as in goAmnezia Pro**

- **Includes the security fix of 3.3.5.1:** the address and port of a key in “Telegram API proxy” are always
  checked, and key names in the SSH menu come without terminal control characters (see 3.3.5.1 below). No reboot
  is needed after updating to 3.3.6, even if the server was never rebooted after updating from 3.3.5 or earlier:
  Kaskad itself rebuilds the AmneziaWG connections brought up by the previous version under the new rules.
- **AmneziaWG keys are checked more strictly.** The client address in a key (Address) must be in a private network
  (10.x, 172.16–172.31.x, 192.168.x, 100.64–100.127.x, fc…/fd…) and outside the networks, routes and DNS servers of
  this server and its gateway. The server address (Endpoint) must not be this server itself: Kaskad checks the name
  from the key itself and connects to the IP it found. Such a key is not added: the menu, the panel and the
  subscription say “the key won’t do, ask for a new one”. If it was already in the pool, its connection is removed
  after the update. A WARP key with two Address lines (IPv4 and IPv6) now takes the IPv4 address and works even where
  the WARP of goTelegram or goWARP already runs. A WARP key added in 3.3.5 and removed after the update: add the same
  .conf file again — the new version takes its IPv4 address. A key of a device of another Kaskad server works as an
  exit when the gateways of the two servers are on different networks. By default both take 10.77.0.0/16 — then
  Kaskad says “the client address 10.77.0.10 falls within the gateway network of this server 10.77.0.0/16”: move
  the gateway of one of the servers to another network (in the panel: Settings › Gateway › Gateway network — it
  shows a free network, for example 10.78.0.0/16; the devices of that gateway get new addresses and their keys
  have to be issued again — pick the server with fewer devices). Kaskad resolves the server name
  from the key when it brings the connection up (and on each of its restarts): if the name does not resolve, the
  connection stays closed, and the traffic of this exit does not go around it; Kaskad tries again (the first hour once
  a minute, then once every 10 minutes) and brings the connection up by itself when DNS answers (on a server with
  only the bot too). The address of a VLESS server and an AmneziaWG Endpoint cannot point to this server or to the
  hoster’s service addresses either: 127.0.0.1, localhost, the metadata address 169.254.169.254, a name without a dot
  (for example, `vpn`), names in the `.internal` and `.localhost.localdomain` zones — with a trailing dot too
  (`localhost.`). Such a key already in the pool is removed after the update.
- **A new mobile version of the panel.** On a phone the panel has its own layout instead of a shrunk desktop one:
  tabs at the bottom, the other sections on the “More” page, people, exits and forwards as rows, details full
  screen, “⋯” menus and actions as a bottom sheet. “Share” on a person gathers their page, the subscription and a QR
  code or file for one device in one place. On a tablet, People shows the list and the details side by side.
- **Search across the whole panel.** The search field is in the header (on a phone — under the title); from the
  keyboard: ⌘K on a Mac, Ctrl+K on Windows and Linux, “/” outside text fields. It finds not only sections but every
  setting and action — by name, hint and similar words in English and Russian (“password” → “Settings → Panel
  access → Panel password”) — and people, devices, exits, protocols and forwards (“port 443”). Every result shows its
  path; picking one opens the place and highlights it for a couple of seconds. Recent picks are under “Recent”.
- **Appearance as in goAmnezia Pro.** Preset themes, accent, theme, background tint, cards, buttons, corner radius,
  menu, text size, detail, vivid statuses, animations and language — in the same order as in goAmnezia Pro, and the
  same in the drawer, on a phone and in Settings. The “Kaskad” accent is mint in the dark theme and violet in the
  light one; the extra double swatch of the dark theme is gone.
- **Small fixes:**
  - on a phone, tapping the trash button of another exit while “Delete?” is open opens its question on the first tap,
    and the list under the finger does not jump;
  - after Esc, Enter or a delete, the keyboard focus stays close — on the button or the row, not at the top of the page;
  - the highlight of a search result is visible in the dark theme too;
  - “This is the only exit in the route for: …” — the names in one line, without repeating the word;
  - in “Telegram API proxy” a key is called by its own label (“My exit”), not by the name from the subscription line
    (“3 GB left”);
  - deleting an exit in the SSH menu is written to the log, as in the panel;
  - a key added twice: when deleting the copy fails because the gateway could not move the routes, Kaskad no longer
    says “try again” — it says a retry will not help and suggests checking the gateway first.

**3.3.5.1 — исправление безопасности: всем, у кого 3.3.5, — обновиться**

- Исправлена проверка адреса ключа в меню «Прокси для API Telegram» (17 → 3): адрес и порт ключа теперь всегда
  проверяются. Ключ, у которого адрес или порт сервера не разобран, не добавляется — меню, панель и подписка так и
  говорят. Если такой ключ уже есть в пуле, он не работает и помечен — удалите его и добавьте ссылку заново.
- Имена ключей в SSH-меню показываются без служебных символов терминала.
- После обновления перезагрузите сервер (`reboot`): так уже поднятые подключения AmneziaWG пересоберутся по новым правилам.

*In English.* **3.3.5.1 — a security fix: everyone on 3.3.5 should update**

- Fixed the check of a key’s address in the “Telegram API proxy” menu (17 → 3): the address and port of a key are now
  always checked. A key whose server address or port can’t be read is not added — the menu, the panel and the
  subscription say so. If such a key is already in the pool, it doesn’t work and is marked — remove it and add the
  link again.
- Key names in the SSH menu are shown without terminal control characters.
- After the update, reboot the server (`reboot`) so that running AmneziaWG connections are rebuilt under the new rules.

**3.3.5 — смена имени ключа в подписке больше не отвязывает устройства, выход не «мигает» в «Событиях»**

- **Выход сохраняется, когда подписка переименовала ключ:** многие провайдеры пишут остаток трафика или срок в имя
  ключа («10GB left» → «9GB left»), и раньше каждое обновление подписки создавало новый выход: устройства и люди с
  маршрутом на прежний выход оставались без связи, пока маршрут не перепривязывали руками. Теперь ключ узнаётся по
  серверу и учётной записи (у VLESS — uuid, адрес и порт; у AmneziaWG — ключ сервера и ключ клиента): новая
  строка встаёт на место старой, id выхода, маршруты устройств и людей, подпись и выключатель выхода остаются
  прежними, а имя показывается новое — из подписки. Итог обновления: «обновлено 1 … маршруты устройств
  сохранены». Если у ключа другой uuid или другой сервер — это новый выход, как раньше. Id уже существующих
  выходов при обновлении до 3.3.5 не меняются. Ключ, удалённый руками, подписка не возвращает и под новым именем,
  если его удалили после первого обновления этой подписки на 3.3.5; удалённый раньше не возвращается, пока подписка
  отдаёт его той же строкой (с тем же именем и адресом).
- **Выход больше не «мигает» в «Событиях»:** выход считается упавшим, только если за последние 2 минуты не прошли
  не меньше половины проверок (минимум 4 проверки) — одинаково для VLESS и AmneziaWG. Одна потерянная проба или
  короткая серия больше не отрезает закреплённые устройства на 10–25 секунд. В окне — одна проверка на 10 секунд:
  перепроверка через 5 секунд заменяет результат, а проба VLESS считается один раз, сколько бы раз её ни прочитали.
  Полный отказ AmneziaWG замечается примерно за минуту, VLESS — за 1–1,5 минуты. Выход возвращается после двух удачных проверок подряд. Если xray узла
  молчит минуту или минуту не проверяет выход заново, выход «не работает» сразу. Пока проверок меньше четырёх, а не
  прошла половина из них, выход «проверяется», а не «работает». В журнале у VLESS теперь видна причина от xray
  (задержка и ошибка пробы). В ленте и в боте повторы одного вида на выход глушатся на 15 минут; если к концу этого
  окна состояние не то, что в ленте, приходит текущее — со счётчиком («не работает (обрывов за 15 мин: 3)»).
  Перезапуск сборщика и перезагрузка узла это не сбивают: если лента говорит не то, что сейчас, сразу приходит текущее
  состояние. Состояние в «Выходах» и `gw exits` показывается без задержки.
- **Предупреждения — только о своих ключах:** `gw exit-add` говорит о добавленных ключах, `gw exit-del` и
  обновление подписки — о своих. Остальные ключи пула с предупреждениями — одной строкой «Ещё в пуле ключей с
  предупреждениями: N — подробности в списке выходов».
- **Один ключ AmneziaWG — один выход, по любому адресу:** ключ узнаётся по ключу сервера и ключу клиента, без
  адреса. Тот же ключ по IP и по домену больше не добавляется второй раз (два подключения с одним ключом мешали друг
  другу: потери 25–100 %) — ни вручную, ни подпиской, ни импортом с заменой пула. Kaskad отвечает «этот ключ уже
  есть как e-… («имя»), по другому адресу». И наоборот: ключи разных людей одного сервера теперь — разные выходы
  (раньше второй считался дублем). Подписка, которая сменила адрес ключа (IP → домен), сохраняет выход и его
  маршруты. Сервер, восстановленный из резервной копии другого (с теми же ключами), Kaskad тоже считает тем же
  ключом — об этом говорит причина отказа.
- **Ключ, добавленный дважды до 3.3.5** (по IP и по домену): `gw exits`, панель и «Поиск неполадок» (пункт 21) говорят «Ключ «…»
  добавлен дважды: по IP и по домену. Работать будет только один — удалите лишний, маршруты перейдут на оставшийся».
  Kaskad сам ничего не удаляет: обновление подписки оставляет обе копии с их id и маршрутами. Когда вы удаляете лишнюю
  (панель, меню, мастер, `gw exit-del`, MCP), подтверждение называет оставшуюся, маршруты устройств и людей переходят
  на неё, а подписка удалённую копию больше не возвращает. Не удалось перевести маршруты (или оставшаяся копия
  выключена для шлюза) — удаление отменяется, Kaskad говорит почему.
- **Дубли подписки названы:** если ключ подписки уже есть в пуле другой строкой (такой же ключ goAmnezia добавлен
  руками или пришёл другой подпиской — по IP вместо домена; или подписка сама отдаёт его дважды), итог говорит
  «Пропущено дублей: N — этот ключ уже есть как e-… («имя»), по другому адресу» (или «записан иначе»), строка
  подписки — «пропущено дублей: N». Раньше было только «добавлено 1» без причины.
- **Меню 11:** после обновления шапка открытого меню говорит «обновлено до … — откройте меню заново», а не «есть …:
  11»; если новая версия сама сменила ветку, журнал пишет «Самообновление -> v… (test → dev, …)». Это работает
  начиная с обновления с 3.3.5 на следующие версии: обновление на 3.3.5 ещё проводит прежняя версия меню, поэтому
  после него шапка может показать «есть 3.3.5: 11» — просто откройте меню заново.
- Резервная копия переносит сохранённые id выходов вместе с подписками. Копия 3.3.5 открывается в 3.3.4, но
  переименованные подпиской ключи там получат новые id — маршруты на них придётся перепривязать.

**3.3.4 — сборки Kaskad 3 переехали в ветку `dev`, поддомен в мастере необязателен, xray закреплён на проверенной версии**

- **Ветка обновлений — `dev`:** ветка `k3` заморожена на 3.3.3, новые сборки выходят в `dev`. Сервер, у которого
  записана `KASKAD_BRANCH="k3"`, один раз сам переходит на `dev` — при обновлении или при первом запуске меню — и
  пишет «Ветка обновлений: k3 → dev». Старая команда `KASKAD_BRANCH=k3 ./install.sh` теперь тоже записывает `dev`.
  Меню 11 без записанной ветки идёт `main` → `test` → `dev`.
- **Поддомен в мастере необязателен:** поле подписано «Поддомен (необязательно)». Пусто — адресом станет сам домен,
  A-запись — «@». Мастер предупредит: если на самом домене уже работает сайт, он перестанет открываться — тогда
  лучше вписать поддомен.
- **xray закреплён на версии 26.3.27:** архив сверяется по sha256. Kaskad больше не скачивает «последнюю» версию и
  не берёт чужой xray с сервера (3x-ui, x-ui). При обновлении старый xray меняется только после проверки текущих
  настроек, прежний остаётся рядом для отката.
- **Ключи VLESS с `allowInsecure` больше не ломают добавление:** ключ с отпечатком сертификата (`pcs`) работает, без
  отпечатка — пропускается один, с понятной причиной; остальные ключи и подписка применяются («добавлено N,
  пропущено M»).
- **Выходы с самоподписанным сертификатом продолжают работать:** отпечаток закрепляется автоматически при
  обновлении. Для ключей с `allowInsecure`, которые уже были в пуле, Kaskad один раз проверяет сертификат их
  сервера. Настоящий сертификат (например, Let's Encrypt) — дальше обычная проверка, продление его не ломает;
  если он выписан на другое имя (ключ по IP, сертификат на домен), проверка идёт по имени из сертификата.
  Самоподписанный или другой, который не проходит проверку, — закрепляется его отпечаток. Это строже прежнего:
  раньше подходил любой сертификат; если закреплённый сертификат на сервере потом сменят, ключ нужно выдать
  заново, с отпечатком (`pcs`). Если сервер в момент обновления не ответил, ключ остаётся в пуле с
  предупреждением, но выход пока не работает; Kaskad сам пробует снова примерно раз в час. Через 7 дней без
  ответа повторы прекращаются — ключ нужно выдать заново, с отпечатком (`pcs`).
  Резервная копия: ключи с `allowInsecure` без отпечатка из копии старой версии на уже работающем узле 3.3.4
  принимаются, только если этот узел уже запомнил сертификат их сервера; остальные нужно выдать заново: с
  отпечатком (`pcs`) или, если у сервера настоящий сертификат, без `allowInsecure`. Ключ, который ещё ждёт
  ответа сервера, на другом узле из копии тоже не заработает. Копия 3.3.4, в которой Kaskad запомнил
  сертификаты серверов (отпечатки или отметки «сертификат настоящий»), в 3.3.3 не открывается; остальные копии
  3.3.4 открываются. Для отката на 3.3.3 держите копию, снятую до обновления.
- **Keenetic:** в подсказках L2TP/IPsec стоит выше IKEv2; IKEv2 помечен «не проверено» — нужен сертификат центра
  Kaskad.

**3.3.3 — мастер и панель проще и понятнее новичку, QR AmneziaWG 3.1 снова сканируется**

- **Домен в мастере — 4 шага с автопроверкой:** номер шага сам становится галочкой, когда имя записано верно и DNS
  отвечает; сертификат выпускается кнопкой, когда DNS готов. «Купить домен» ведёт на AdminVPS с подсказкой, где
  раздел «Домены»; если Let's Encrypt отказал — «Дальше без домена». В примерах и подсказках — просто «домен» и example.com, без зоны .ru.
- **Выходы — одно поле** для ключа и для подписки, видно сразу, с подсказкой форматов: вставили — мастер узнаёт ключ
  («ключ VLESS · имя») или подписку, «Добавить», строка в «Добавлено», × удаляет. Тот же ключ второй раз не добавится.
  Отдельной карточки «Автообновление подписки» больше нет. Нет своего сервера за рубежом — строка «Нет сервера за
  рубежом?» с хостингами AdminVPS (РФ и Европа) и Cloud VPS (Беларусь); так же в панели, в разделе «Выходы».
- **Порты для хостера — в итоге мастера:** «Откройте порты у хостера» с настоящими портами сервера и «Скопировать
  списком». Порт протокола занят — мастер говорит, какой порт и чем занят, даёт команду для SSH, «Установить снова» и
  «Не ставить».
- **Карточки «Протоколы» в панели:** одной высоты в ряду; у неработающего протокола — причина («служба остановлена»…),
  «Перезапустить» и «Журнал» (последние строки службы, «Скопировать»). Если служба общая с другими протоколами,
  панель предупредит, что их подключения тоже оборвутся на несколько секунд.
- **Telegram-бот и ключ ИИ-агента — по шагам**, одинаково в мастере (этап 5) и в панели («Настройки → Бот и
  ИИ-агент»): токен бота проверяется сам, «Отправить тест»; для агента — одна команда на своём компьютере, вставить
  строку, подключить Claude Code, Claude Desktop или Cursor; статус меняется сам, когда агент подключился.
- **«Поделиться ▾» у человека:** страница, ссылка для приложений (подписка) и «Выдать настройки» — ссылка сразу в меню
  с «Скопировать».
- **Вёрстка панели на телефоне и ноутбуке:** «Настройки», «Пробросы», шапка с длинным адресом, подписи схемы — без
  наездов и обрезок; тур по панели не уезжает за край экрана.
- **QR ключа AmneziaWG 3.1 — не больше 2 частей** (как ждёт приложение Amnezia), рамка крупнее, части сменяются раз
  в 2 секунды. На ноутбуке код помещается на экран целиком. Где ключ в один QR не влезает (`.conf` 3.1), окно даёт
  файл и QR страницы человека. Имя ключа — без платформы: «goKaskad PRO · AmneziaWG 3.1 · Мой телефон».
- **English без русских строк:** ход установки протоколов в мастере, лента событий «Overview» и всплывающие
  уведомления панели (в том числе события, случившиеся до смены языка) — по-английски.

**3.3.2 — новое окно «Выдать настройки» для 14 платформ, русский и английский везде, тёмная тема, мастер короче**

- **Два языка во всём:** установщик, SSH-меню, `kaskadctl`, мастер быстрого старта, веб-панель, страница человека,
  Telegram-бот и его меню команд — по-русски и по-английски полностью. Язык выбирается первым экраном при первой
  установке (цифрами; `KASKAD_LANG=ru|en` в окружении — без вопроса) и запоминается в `/etc/kaskad/config`. Сменить —
  в любой момент: меню 11 «Обновить · Язык», «Настройки» панели, переключатель в шапке мастера, «Язык / Language» в
  боте, `kaskadctl lang set ru|en` — меняется сразу везде. Страница человека `/p/…` — по умолчанию на языке сервера,
  у посетителя свой переключатель. Журнал `/var/log/kaskad.log` — на языке сервера.
- **Тёмная тема по умолчанию** в мастере, панели и на странице человека; светлая — кнопкой.
- **Мастер короче:** на каждом этапе — вопрос, выбор и «Дальше»; подробности — в «Подробнее» и видеоинструкциях.
  Раскладка не прыгает после загрузки списков; у L2TP/IPsec в итоге — его порты; почту для Let's Encrypt можно задать
  на этапе домена.
- **Новое окно «Выдать настройки»** — одно и то же в панели, на странице человека и в шаге 6 мастера: шаг 1
  «Установите приложение» (логотипы, «рекомендуем», ссылка в магазин и «QR · установить»), шаг 2 «Добавьте ключ»,
  шаг 3 «Включите VPN». На экране всегда один QR: QR магазина открывается карточкой, ключ на это время закрыт.
  Формат ключа задаёт выбранное приложение (`vpn://`, `.conf`, `vless://`). Ключ AmneziaWG 3.1 — частями в одной
  рамке, части сменяются сами раз в 2 секунды. Условия и ограничения — оранжевым треугольником с подсказкой и
  ссылками на документацию. На телефоне QR свёрнут, сверху «Открыть в магазине» и «Скопировать ключ».
- **14 платформ × 12 протоколов:** iPhone и iPad, Android, Android TV, Windows, macOS, Linux, роутеры Keenetic,
  MikroTik, OpenWrt, TP-Link, Huawei, Xiaomi, ASUS и «Другое». Для каждой пары — что ставить, с какой версии
  прошивки и где инструкция. Если штатно нельзя — окно подсказывает обходной путь (например, MikroTik + VLESS или
  AmneziaWG через контейнер) или протоколы, которые подойдут, с кнопками «Добавить устройству» и «Включить на
  сервере»; человеку на его странице — «Попросите администратора…». Каталог приложений проверен по российским
  App Store и Google Play: прямые ссылки, предупреждение о подделках.
- **Имена ключей:** в приложении — «goKaskad PRO · AmneziaWG 3.1 · Телефон мамы», у VLESS — после `#`; файлы —
  `goKaskadPro-<имя>.conf`, на Android и Linux — `gKP-<имя>` (не длиннее 15 знаков). Выданные раньше ключи не меняются.
- **Плашки протоколов у устройства** открывают выдачу сразу с этим протоколом; «Как у человека» показывает имя
  человека и действующий маршрут.
- **Знакомство с панелью при первом входе:** короткий тур поверх настоящей панели и схема пути трафика (из мастера их
  убрали).
- **Домен в шапке панели**, если он привязан (IP — подсказкой), крошки «домен › раздел».
- **SSH-меню:** явная `KASKAD_BRANCH=…` в команде установки записывает ветку обновлений; пункты 18 → 3 и 18 → 4
  спрашивают подтверждение цифрами и говорят «Не изменено», если отказались.
- **Обмен меню ↔ ядро — машинный:** меню, мастер и бот решают по кодам и полям `--json` и меткам `@K3:…`
  (`K3_MARKS=1`), а не по словам ответа — поэтому работают одинаково на любом языке.

**3.3.1 — доводка быстрого старта после живой проверки**

- **Смена домена в мастере:** после переключения мастер показывает плашку «Внимание» — выданные раньше ссылки VLESS
  (и настройки протоколов на сертификате домена) не подключатся. Кнопка «Выдать заново» ведёт на этап «Готово» и сразу
  выдаёт новые настройки устройству мастера тем же входом; остальные устройства — панель → «Люди и устройства».
  Плашка держится и после переезда мастера на новый домен.
- Предупреждения, которые сервер возвращал молча, теперь видны и на других шагах: сайт-маскировка, домен без
  сертификата, файл AmneziaWG, ключ выхода (предел ключей, «AWG-ядро недоступно»).
- **Неудачная проверка нового имени** больше не подменяет рабочий домен: после перезагрузки в поле — рабочий домен,
  а попытка — подсказкой «Последняя проверка: … — нет A-записи» с кнопкой «Проверить снова».
- **`backup undo`:** журнал пишет «BACKUP undo: возвращено — …» и только то, что вернулось (как «Возвращаю: …» в
  консоли); итог в панели — «Возвращено: …», а не «Перенесено: … бот, ключи агентов, пробросы».

**3.3.0 — быстрый старт в браузере, VLESS Reality, подписки выходов, копия настроек, новый вид панели**

- **Быстрая настройка в браузере** (пункт 20 и выбор после первой установки): одноразовая ссылка и QR, сертификат
  Let's Encrypt прямо на IP сервера (если свободен порт 80), шаги «пароль → перенос → протоколы → выходы → домен →
  дополнительно → первое устройство». Описание — [docs/k3/SPEC-setup.md](docs/k3/SPEC-setup.md). В этой сборке —
  ядро мастера и API (`/api/setup/*`); страница мастера по дизайну приходит отдельной веткой (`k3-qsui`).
- **Шапка главного SSH-меню** — что с сервером: IP и пробросы, домен и сертификат, адрес панели (маской, F1 —
  целиком на 5 минут), входы шлюза значками, живые выходы, первая неполадка. Пункт 21 «Поиск неполадок» — все неполадки
  с советом и переходом цифрой. [docs/k3/SPEC-ssh-menu.md](docs/k3/SPEC-ssh-menu.md).
- **Вход VLESS Reality** (меню 17 → Протоколы, панель, бот, MCP): ссылки `vless://` для v2RayTun, Hiddify,
  Streisand; сайт маскировки из списка или свой, проверка TLS 1.3 с узла, новые ключи узла.
  [docs/k3/SPEC-vless-inbound.md](docs/k3/SPEC-vless-inbound.md).
- **Подписки выходов** (17 → 3 → «Подписки выходов», панель → «Выходы»): ключи пула по ссылке VPN-сервиса,
  обновление раз в сутки; меняются только ключи подписки, ручные не трогаются. Понимает `amneziawg://`.
- **Копия настроек файлом** (16 «Движок и перенос» → 6, панель → «Настройки»): зашифрованный паролем файл `.kbk`
  со шлюзом, выходами, пробросами, доменом и ботом — перенос на другой сервер и «Вернуть как было».
  [docs/k3/SPEC-subs-backup.md](docs/k3/SPEC-subs-backup.md).
- **Новый вид веб-панели** — дизайн-система серии go: шрифты Onest, Rubik и JetBrains Mono (свои файлы, без
  внешних адресов), одна система цветов для тёмной и светлой темы, текст на акценте подбирается по контрасту.
- Кнопки по ролям (основная — одна на карточку, опасные действия — мягкой красной кнопкой со словом действия),
  статусы — точкой в своей колонке, информационные сообщения — нейтральные, таблицы «подпись — значение» одной
  сеткой с копированием значком, «Опасная зона» у карточек. «Выходы» — ровные плитки с действиями в одну строку,
  «Вид» в «Настройках» — с предпросмотром. Описание — [docs/k3/DESIGN-SYSTEM.md](docs/k3/DESIGN-SYSTEM.md).

**3.0.1 — пробросы на nftables**

- Таблица nftables `kaskad` вместо россыпи правил iptables. Проброс срабатывает только для адресов самого сервера: транзитный трафик (Docker, клиенты шлюза) он не перехватывает.
- У каждого проброса виден трафик (меню 5 «Правила»). Занятый порт (SSH, служба сервера, Docker) — предупреждение и вопрос.
- Переезд с бесплатного Kaskad и Kaskad PRO 2.x: предпросмотр, резервная копия в `/var/backups/kaskad`, проверка после переключения, автоматический откат.
- Сторож раз в минуту возвращает таблицу, если правила сбросили (`iptables -F`, `nft flush ruleset`, `ufw reload`).
- Меню 16 «Движок и перенос»: перевести на nftables, вернуть iptables, резервные копии, копия настроек файлом (перенос на другой сервер), вернуться на Kaskad 2.13.
- Службы запускают копию программы в `/opt/kaskad` (бесплатный скрипт поверх их не ломает); обновление идёт по ветке и не понижает версию; `iptables-persistent` на Debian 12+ и Ubuntu 24.04+ не ставится (он удаляет ufw); `ip_forward` и BBR — в `/etc/sysctl.d/90-kaskad-tuning.conf`.

**3.1.0 — шлюз (меню 17)**

Шлюз — переводчик протоколов: телефон, компьютер или роутер подключается к вашему серверу по привычному протоколу, а в интернет выходит через выходы пула «Прокси для API Telegram» (ключи VLESS и AmneziaWG) или напрямую.

- 11 входов: WireGuard, AmneziaWG 1.5 / 2.0 / 3.1, L2TP/IPsec, IKEv2, SSTP, PPTP, OpenVPN, OpenConnect, SOCKS5. Ставятся по выбору; мастер первой настройки отмечает WireGuard, AmneziaWG и L2TP/IPsec.
- Пользователи и устройства; настройки выдаются под систему устройства: QR, ссылка `vpn://`, файлы `.conf` и `.ovpn`, профиль `.mobileconfig`, скрипт PowerShell, поля для ручного ввода.
- Маршруты для всех, пользователя или устройства: пул выходов, один выход, напрямую, блок. Нет живого выхода — интернета нет, а не «напрямую».
- Клиенты шлюза не видят друг друга и частные сети сервера; IPv6 внутрь не пропускается; если правила шлюза пропали, трафик клиентов не уходит напрямую.
- Также: на свежем сервере Kaskad ждёт, пока система закончит обновления (apt занят), и говорит об этом; выходы AmneziaWG переживают перезапуск systemd-networkd.

### Системы

- **Debian 12 и 13, Ubuntu 24.04 и 26.04 (и новее)** — движок nftables и шлюз.
- Остальные системы (старее Debian 12 и Ubuntu 24.04, CentOS, Fedora) — как в 2.13: пробросы на iptables, шлюза нет.

### Требования к серверу

**Типовой случай — каскад на 10–15 устройств** (узел в России → выход за рубежом):

| | Узел в России (Kaskad) | Выход за рубежом |
|---|---|---|
| Процессор | 2 vCPU | 1 vCPU |
| Память | 2 ГБ (4 ГБ — если своих списков сайтов много) | 1 ГБ |
| Диск | 20 ГБ | — |
| Канал | 500 Мбит/с – 1 Гбит/с | не меньше, чем у узла |

В пике 10–15 устройств дают примерно 100–300 Мбит/с — это 5–28 % процессора узла с 2 vCPU.

- **Минимум (оценка, не замер):** 1 vCPU и 1 ГБ памяти (лучше 2 ГБ) — должно хватить, но без запаса: для
  нескольких устройств, AmneziaWG — модулем ядра (он экономнее программы).
- **Много устройств** (десятки, общий поток до ~1 Гбит/с): 2 vCPU, 2–4 ГБ. AmneziaWG в виде модуля ядра на одном
  ядре пропускает 1,2–1,6 Гбит/с, в каскаде — около 0,9 Гбит/с.
- **Виртуализация — KVM** (или выделенный сервер). OpenVZ и LXC не подходят: шлюзу нужны свои модули ядра и
  nftables.
- **Система:** Debian 12 или 13, Ubuntu 24.04 или 26.04 (см. «Системы» выше).
- **Трафик считается дважды:** каждый байт устройства проходит через узел два раза — от устройства к узлу и от узла
  к выходу (ответ — так же обратно). Если хостер считает весь трафик сервера, на устройства остаётся половина тарифа
  узла.

Сколько занимает Kaskad (замер на 2 vCPU AMD Ryzen 9 9950X, 4 ГБ, Ubuntu 24.04): в простое с 12 входами и панелью
система и Kaskad занимают около 580 МБ памяти, процессор — около 3 % от двух ядер, на диске — около 130 МБ. Поток
100 Мбит/с через узел — 4–13 % процессора: дороже всего AmneziaWG, дешевле — VLESS.

### Как обновиться

- **Уже Kaskad 3:** меню 11 «Обновить скрипт». Пока в `main` лежит 2.13, меню само берёт ветку `test`, а если и там версия старше вашей — `dev`; версию не понижает. Перед загрузкой меню пишет, какая ветка и откуда. Ветку можно закрепить: строка `KASKAD_BRANCH="test"` в `/etc/kaskad/config`. Сервер без этой строки, обновившись из `test`, записывает её сам (с 3.3.7.21).
- **Выпуски Kaskad 3 (ветка `test`):** команда установки с адресом `.../kaskad-pro/test/install.sh` сама записывает в `/etc/kaskad/config` строку `KASKAD_BRANCH="test"` и пишет «Ветка обновлений: test (выпуски Kaskad 3) — записана автоматически» (версия файла та же, что в `test`, и новее `main`). Дальше меню 11 и ноды выхода берут файлы из `test`.
- **Тестовые сборки Kaskad 3 (ветка `dev`):** команда установки с адресом `.../kaskad-pro/dev/install.sh` сама записывает в `/etc/kaskad/config` строку `KASKAD_BRANCH="dev"` и пишет «Ветка обновлений: dev (тестовые сборки) — записана автоматически». Дальше меню 11 и каталог шаблонов сайта берут файлы из `dev`. Ветку можно передать и явно: `KASKAD_BRANCH=dev ./install.sh` — явная переменная перебивает записанную строку и при запуске поверх установленного (строка «Ветка обновлений: … — записана из команды установки»); без переменной записанная ветка не меняется. Сервер, поставленный раньше без этой строки, запишет её сам при первом обновлении из меню 11. Сервер с записанной `k3` (до 3.3.4) один раз переходит на `dev` сам.
- **Вернуться на стабильную ветку:** в `/etc/kaskad/config` замените строку на `KASKAD_BRANCH="test"` (или `"main"`, когда там выйдет 3.x). Версия при этом не понижается: обновление придёт, когда на выбранной ветке появится версия новее вашей.
- **Бесплатный Kaskad и Kaskad PRO 2.x:** обновление 2.x из меню берёт только `main` (там 2.13), поэтому 3.x ставится командой с веткой `test`:

  ```bash
  curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/main/gokaskad/test/install.sh -o install.sh && chmod +x install.sh && ./install.sh
  ```

  Репозиторий публичный: ключ GitHub не нужен. При первом запуске Kaskad покажет, что перенесёт на nftables, и
  спросит согласие.
- **Вернуться на 2.13:** меню 16 → 4 «Вернуться на Kaskad 2.13».

### Как откатить

**Откат с 3.3.7.21 на 3.3.7.19** — без нод выхода шагов нет; пороги тревог и тексты о сертификатах вернутся
прежними (снова тревога о повторах TCP с 2%, о часах — с 0,05 с, о сертификате IP — и при годном домене). Если ноды
выхода добавлены:

1. Нода «удаляется с ноды» (в `kaskadctl gw exit-node list`) или открыто окно «Добавить ноду выхода» — дождитесь
   итога. «Удалить всё с ноды» 3.3.7.19 не знает: служба доведёт откат установки, но запись ноды останется с «не
   поставилась» — уберите её `kaskadctl gw exit-node del <нода>`.
2. Записи нод 3.3.7.21 версия 3.3.7.19 читает; их новые поля (адрес и профиль выхода, нода, взятая с уже стоящего
   продукта, причина, по которой Kaskad не может войти, название и теги ноды) она пропускает и не стирает — после
   нового обновления они на месте.
   Посредника Kaskad, которого ставит 3.3.7.21, 3.3.7.19 понимает. Окна добавления и строки ноды в «Все выходы» в
   3.3.7.19 нет — ноды ведутся из SSH-меню 17 → 3 и `kaskadctl gw exit-node`. Выдать и удалить выход ноды, «Удалить
   всё с ноды» и «Взять выходы» 3.3.7.19 не умеет, а её `kaskadctl gw exit-node del <нода>` убирает выходы только из
   пула — их пользователи остаются в продукте на ноде. Снять их или удалить всё с ноды — до отката.
3. Копия настроек (.kbk) 3.3.7.21 загружается в 3.3.7.19 и наоборот: файлы нод те же (записи, ключ входа и отпечаток
   каждой ноды), новые поля записей переходят как есть.

«Торрент-трекеры и раздачи» и активность SOCKS5 шагов не требуют: при откате шлюз заново собирает таблицу, xray и DNS
кодом 3.3.7.19. Отброс DHT, UDP-трекеров, рукопожатия и анонса BitTorrent, трекеры по адресу, свой список Kaskad и DNS
устройств только через шлюз уходят — переключатель снова закрывает трекеры и сайты из списков RoscomVPN, как в
3.3.7.19 (выключенный переключатель снимает эти правила и без отката). Скачанный список трекеров остаётся в
`/var/lib/kaskad/rules/trackers/`, 3.3.7.19 его не читает. Трафик SOCKS5 в активность 3.3.7.19 снова не считает.
xray шлюза перезапускается не больше одного раза — если меняются его настройки (переключатель включён или есть
устройства SOCKS5); так же — при обновлении на 3.3.7.21. Подключения через xray на мгновение рвутся, устройства
переподключаются сами.

«Расстановка выходов» шагов не требует: 3.3.7.19 шаблонов не знает, уровни групп остаются как есть, а свои шаблоны
и шаблон каждой группы она хранит и не стирает. Выходы, которые шаблон оставил вне уровней (например, IPv6 у «Только
IPv4»), 3.3.7.19 снова ставит на уровни — как новые выходы, обычно в последний уровень группы. После нового
обновления шаблон группы на месте; чтобы снова убрать эти выходы из уровней — «Применить» его в группе.

Сам откат — 3.3.7.19 поверх: скачайте её `install.sh` по коммиту выпуска и запустите (репозиторий публичный, ключ GitHub не нужен).
Пользователи, устройства, выходы, записи нод и настройки остаются. Ветку обновлений не меняйте: без `KASKAD_BRANCH` в
команде записанная ветка та же, и меню 11 потом снова предложит 3.3.7.21.

```bash
curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/7ae0cc34baed39d5ae747d77f03c49c830a3cb8a/gokaskad/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Откат с 3.3.7.19 на 3.3.7.18** — без нод выхода шагов нет. Если ноды выхода добавлены:

1. Нода в середине установки (в `kaskadctl gw exit-node list` — «проверка», «передача файлов», «установка», «приём
   результата» или «проверка выходов») — дождитесь итога: службу установки ноды 3.3.7.18 не знает.
2. Ноды 3.3.7.18 не видит и не ведёт; их выходы остаются в пуле и работают как обычные ключи. Убрать ноду вместе с
   пользователем kaskad на ней — до отката: `kaskadctl gw exit-node del <нода> --keep-exits` (выходы останутся
   обычными ключами, продукты на ноде — тоже).
3. Копия настроек (.kbk), сделанная на 3.3.7.19 с нодами выхода, на 3.3.7.18 не загрузится: в ней файлы нод, которых
   старая версия не знает («В копии чужой файл (…) — не загружаю»). Копия без нод — сделанная до их добавления или после
   `del` — загружается, как раньше.

После отката правила, которыми 3.3.7.19 закрыла IPv6 выходов AmneziaWG (`ip -6 rule` … `fwmark` … `unreachable`),
остаются до перезагрузки сервера и ничего не ломают; после перезагрузки 3.3.7.18 их не ставит, и IPv6 снова может уйти
мимо выхода AmneziaWG, как до 3.3.7.19.

**Откат с 3.3.7.18 на 3.3.7.17** — до отката два шага: своя сеть протоколов и копия настроек. Остальное шагов не
требует: ключи повтора запросов панель держит только в памяти, новые файлы 3.3.7.18 (скрытые события, сокет HTTP/2
сайта) старая версия не читает, таймер kaskad-ipcert.timer есть и в 3.3.7.17.

1. Своя сеть протоколов. Протокол, впервые поставленный на 3.3.7.18, получил случайную сеть /24, а своя сеть есть и у
   каждого протокола, где её меняли (у протокола «Настройки» → «Сеть», меню 17 → 1 → «Сменить сеть»,
   `kaskadctl gw inbound set … --net`). 3.3.7.17 своих сетей не знает: она поднимет протоколы на стандартных сетях, и
   устройства WireGuard и AmneziaWG не подключатся, пока им не выдать настройки заново. Поэтому до отката посмотрите
   `kaskadctl gw inbound show <вид>` у каждого протокола (строка «сеть: … (своя; стандартная — …)») и у каждого со
   своей сетью верните стандартную: `kaskadctl gw inbound set <вид> --net default --yes`; у OpenVPN — для каждого
   экземпляра, с `--net-proto udp` или `--net-proto tcp`. L2TP, PPTP и SSTP делят одну сеть — хватит команды для
   одного из них. Команда откажет, если стандартную сеть занял своей сетью другой протокол, — сначала верните
   стандартную ему. Затем выдайте заново настройки устройствам WireGuard и AmneziaWG с меткой «ждёт настроек»: их
   адреса в стандартной сети 3.3.7.17 оставит.
2. Копия настроек. Копию, где у протоколов своя сеть (первая строка файла — `KASKAD-BACKUP 2`), 3.3.7.17 и более
   ранние не примут: «Копия сделана более новой версией Kaskad». Снимите новую копию после шага 1 — у неё первая
   строка `KASKAD-BACKUP 1`.

После отката на 3.3.7.17:
- домен в ключах — снова по правилу 3.3.7.17: он попадает и туда, где нужен IP узла (выдача по нескольким IP, свои
  адреса узла, сертификат для IP);
- сайт и панель на домене отвечают только по HTTP/1.1; ссылки VLESS TLS с ALPN h2 и http/1.1 продолжают работать;
- предупреждения о маске VLESS Reality из группы ВК пропадают, и сайты ВК снова можно выбрать;
- события, скрытые кнопкой «Очистить», снова видны;
- SSTP и OpenConnect, поставленные на 3.3.7.18, остаются на «только 1.2»;
- у галочки ⚠РФ — прежний текст, данное согласие действует;
- записи панели снова перезапускают xray до ответа: через домен на 443 панель может написать «Нет связи с панелью» —
  прежде чем повторять, обновите страницу; повтор «Добавить устройство» снова может создать второе устройство, а
  устройство TrustTunnel снова перезапускает xray;
- `tt://` в «Ключах и подписках» на компьютере — снова «Не узнали формат» (добавить ключ — `kaskadctl gw exit-add`,
  ключ — на вход команды);
- сразу после `kaskadctl ipcert issue` порт 80 снова может около минуты считаться занятым — повторите через минуту.

Откат с 3.3.7.16 на 3.3.7.15 или более раннюю — по порядку: `kaskadctl gw v6 off --yes` (если включали IPv6 для
устройств), `kaskadctl site shared443 off` и `kaskadctl gw tt-down` (если включали общий порт 443 или TrustTunnel),
откат версии, затем — снять учёт по адресам (если у сервера два адреса одного семейства и больше). Выдача по
нескольким IP, группы пользователей и шаблоны шагов до отката не требуют — что после него меняется, тоже ниже.

**IPv6 для устройств (IPv6 в туннеле)** — перед откатом на версию 3.3.7.15 или более раннюю, где его нет:

1. Сначала выключите IPv6 устройств: `kaskadctl gw v6 off --yes`. Команда снимает всё и возвращает прежние
   значения `sysctl` из `/etc/kaskad/gw/v6-sys.json`. Потом — шаги ниже про TrustTunnel и общий порт 443 (если
   включали), затем откат версии.
2. Список устройств с файлами `.ovpn`, где уже есть IPv6, — в `kaskadctl gw v6 show` («Файлы .ovpn с IPv6»). Посмотрите
   его до отката: после отката выдайте этим устройствам `.ovpn` заново. Старая версия убирает IPv6 из OpenVPN, и у
   таких файлов IPv6 может пойти мимо туннеля.
3. Если выключить забыли, утечки нет, но на сервере остаются правила, службы и значения `sysctl`. Снимите их руками:
   - службы DNS с IPv6: `systemctl disable --now kaskad-gw-dns6 kaskad-gw-dnsdirect6`, затем удалите их файлы
     `kaskad-gw-dns6.service` и `kaskad-gw-dnsdirect6.service` из `/etc/systemd/system`;
   - `sysctl` — значения из `/etc/kaskad/gw/v6-sys.json`, как были до включения: `forwarding` →
     `sysctl -w net.ipv6.conf.all.forwarding=<значение>`, каждое из `accept_ra` →
     `sysctl -w net.ipv6.conf.<интерфейс>.accept_ra=<значение>`. Не ставьте вслепую `forwarding=0`: это может
     сломать Docker или соседний VPN;
   - файлы: `rm /etc/sysctl.d/90-kaskad-v6.conf /etc/systemd/network/*.network.d/90-kaskad-v6.conf`. Drop-in
     подействует при следующем подъёме сети, сеть сейчас не перезапускайте;
   - правила `ip -6 rule` Kaskad: `to <префикс> lookup main`, `fwmark 0x300/0xff00 lookup 200` и
     `from <префикс> fwmark 0/0xffff lookup 199` (обычно номера 4001, 4003, 4004, но могут быть другими; префикс — из
     `prefixes` в `v6-sys.json`). Снимите каждое: `ip -6 rule del pref <номер>`. Маршруты:
     `ip -6 route del local ::/0 dev lo table 200` и `ip -6 route del unreachable default table 199`;
   - ip6tables: `ip6tables -D FORWARD -m connmark --mark 0x4b000000/0xff000000 -m comment --comment kaskad:compat -j ACCEPT`
     и то же для `INPUT` с `kaskad:compat-in`;
   - в конце — `rm /etc/kaskad/gw/v6-sys.json`.
4. Удаление Kaskad (меню 15) при включённом IPv6 устройств снимает всё это само и возвращает прежние `sysctl` — и
   тогда, когда `kaskadctl` не отвечает.

**TrustTunnel и общий порт 443** — перед откатом на 3.3.7.15 или более раннюю, где их нет (если включали вход или
выходы TrustTunnel или «Общий порт 443»):

1. `kaskadctl site shared443 off` — TCP 443 возвращается прежнему хозяину (VLESS TLS или Reality и сайт за ним),
   выданные ссылки не меняются. Если общий 443 не снять до отката, xray старой версии может уйти на запасной порт, и
   VLESS по `домен:443` не откроется до следующего применения настроек. Проверить — `kaskadctl site shared443 status`.
2. `kaskadctl gw tt-down` — снимает с машины сервер TrustTunnel, программы-клиенты выходов TrustTunnel, сторожевой
   таймер TrustTunnel, его правила UFW и хук продления сертификата; записи TrustTunnel в настройках остаются.
   Откатывайте версию, только когда команда ответила «Теперь можно вернуть прежнюю версию»; «Снято не всё» —
   исправьте причину из ответа и повторите команду.
3. Выходы TrustTunnel старая версия не знает: в группах работают остальные выходы, а устройствам с маршрутом прямо на
   выход TrustTunnel до отката задайте другой выход. Устройства TrustTunnel после отката не подключаются.
4. Остаются, но старой версией не читаются и не запускаются: пользователи `kaskad-tt`, `kaskad-ttc`, `kaskad-sni` и
   каталоги `/usr/lib/kaskad/tt`, `/opt/kaskad/gw/tt`, `/etc/kaskad/gw/tt`, `/etc/kaskad/gw/ttc`, `/etc/kaskad/gw/sni`.
   Вернулись на 3.3.7.16 — включите в панели протокол TrustTunnel («Протоколы») или выход TrustTunnel, общий порт
   443 — снова в «Настройки › Домен и сайт».
5. Среди оставшегося — секреты, их читает только root (копию ключа — ещё группа `kaskad-tt`): пароли устройств
   TrustTunnel — `/etc/kaskad/gw/tt/credentials.toml`, ключи выходов TrustTunnel — `/etc/kaskad/gw/ttc/*.toml`, копия
   закрытого ключа сертификата — `/opt/kaskad/gw/tt/tls/key.pem`. TrustTunnel больше не нужен — удалите их вместе с
   каталогами: `rm -r /etc/kaskad/gw/tt /etc/kaskad/gw/ttc /opt/kaskad/gw/tt`.

**Учёт по адресам (сторож «замолчал»)** — у сервера с двумя адресами одного семейства и больше 3.3.7.16 ставит свои
цепочки и наборы nft: `gw_edge` и `gw_edge_ru` в таблице `ip kaskad`, `gw_edge6` в `ip6 kaskad6`. До отката снимать их
бесполезно — сборщик ставит их снова раз в 2 мин. После отката на 3.3.7.15 они остаются в ядре до перезагрузки
сервера. Они только считают пакеты (`policy accept`, ничего не режут), но при списках «Россия напрямую» правило
`gw_edge` ссылается на набор `gw_ru`: пока правило стоит, выключение шлюза в старой версии не может снять этот набор
отдельно и пересоздаёт всю таблицу `ip kaskad`. Снимите их сразу после отката — сначала цепочку, потом наборы (ответ
«No such file or directory» — такого объекта нет):

```bash
nft list chains | grep gw_edge; nft list sets | grep gw_edge
nft flush chain ip kaskad gw_edge; nft delete chain ip kaskad gw_edge
nft delete set ip kaskad gw_edge; nft delete set ip kaskad gw_edge_ru
nft flush chain ip6 kaskad6 gw_edge6; nft delete chain ip6 kaskad6 gw_edge6; nft delete set ip6 kaskad6 gw_edge6
```

Файлы учёта и сторожа — `/var/lib/kaskad/gw/edge_ips.csv`, `edge_day.json` и `edge.json` — старая версия не читает;
адреса, которые сторож убрал из выдачи, она выдаёт снова.

**Выдача по нескольким IP, группы пользователей и шаблоны** — до отката шагов нет; после отката на 3.3.7.15:

1. Подписки при обновлении в приложении: IPv4 — у всех адрес для клиентов (пользователи, которым выдавался другой
   адрес, переедут на него; если «Принимать и выдавать» был только адрес для клиентов, ничего не меняется), IPv6 —
   у всех строки одного из выдаваемых IPv6: «Строки IPv6» уровней и сервера не действуют. Порядок строк — прежний
   (VLESS и Hysteria2 первыми), рецепты подписки и «Название подписки» не действуют: приложение может выбрать другой
   сервер.
2. Роли адресов остаются: «Не принимать» по-прежнему не принимает, файлы и QR на других адресах работают, пока адрес
   принимает подключения. «Закрепить адрес», «Как раздавать», смена адреса раз в N дней (`--rotate`) и сторож не
   действуют.
3. Путь трафика пользователей и устройств — тот же, что в 3.3.7.16: группы и шаблоны уже вписаны в их поля. Сами
   группы, шаблоны и рецепты остаются в настройках и не действуют.
4. Вернулись на 3.3.7.16 — всё снова действует, подписки возьмут адреса выдачи при обновлении. Путь, который вы
   поменяли в старой версии, — «своё»: метка шаблона или группы снимается, в журнале — запись. Выдачи старой
   версии не записаны: какие файлы на каком адресе — по последней записи 3.3.7.16, возможна лишняя пометка «выдайте
   заново».

*In English.* **Rolling back from 3.3.7.21 to 3.3.7.19** — no steps without exit nodes; the thresholds of the alarms
and the certificate texts come back as they were (again an alarm about TCP retransmits from 2%, about the clock from
0.05 s, about the IP certificate even with a valid domain). When exit nodes were added:

1. An exit node "being removed from the exit node" (in `kaskadctl gw exit-node list`) or the window "Add exit node"
   open — wait for the result. 3.3.7.19 does not know "Delete everything from the exit node": the service finishes the
   rollback of the installation, but the record of the exit node stays as "not installed" — remove it with
   `kaskadctl gw exit-node del <node>`.
2. 3.3.7.19 reads the records of the exit nodes of 3.3.7.21; their new fields (the address and the profile of an
   exit, an exit node taken from a product already there, the cause Kaskad cannot sign in, the name and the tags of
   an exit node) it skips and does not erase — after the next update they are in place. 3.3.7.19 understands the
   Kaskad helper 3.3.7.21 installs. 3.3.7.19 has no add window and no exit node row in "All exits" — the exit nodes
   are managed from the SSH menu 17 → 3 and `kaskadctl gw exit-node`. 3.3.7.19 cannot give or delete an exit of an
   exit node, "Delete everything from the exit node" or "Take exits", and its `kaskadctl gw exit-node del <node>`
   removes the exits from the pool only — their users stay in the product on the exit node. Remove them or
   everything from the exit node before the rollback.
3. A copy of the settings (.kbk) of 3.3.7.21 loads into 3.3.7.19 and back: the files of the exit nodes are the same
   (the records, the sign-in key and the fingerprint of each), the new fields of the records go as they are.

"Torrent trackers and transfers" and the SOCKS5 activity need no steps: on the rollback the gateway builds its table,
xray and DNS again with the code of 3.3.7.19. Dropping DHT, UDP trackers, the BitTorrent handshake and announce,
trackers by address, Kaskad’s own list and the DNS of devices only through the gateway go — the switch again closes
the trackers and sites from the lists of RoscomVPN, as in 3.3.7.19 (a switch turned off removes these rules without a
rollback too). The downloaded tracker list stays in `/var/lib/kaskad/rules/trackers/`, 3.3.7.19 does not read it.
3.3.7.19 again does not count SOCKS5 traffic in the activity. The gateway xray restarts once at the most — when its
settings change (the switch is on or there are SOCKS5 devices); the same on the update to 3.3.7.21. Connections
through xray drop for a moment, devices reconnect by themselves.

"Exit layout" needs no step: 3.3.7.19 does not know the templates, the levels of the groups stay as they are, and it
keeps your templates and the template of each group without erasing them. The exits a template left out of the
levels (for example IPv6 ones of "IPv4 only") 3.3.7.19 puts on the levels again — as new exits, usually into the
last level of the group. After the next update the template of the group is in place; to take these exits out of the
levels again — "Apply" it in the group.

The rollback itself is 3.3.7.19 installed over it: download its `install.sh` by the commit of the release and run it
(no GitHub key is needed (the repository is public)). The users, devices, exits, records of the exit nodes and settings stay. Do not
change the update branch: without `KASKAD_BRANCH` in the command the written branch stays, and menu 11 offers
3.3.7.21 again later.

```bash
curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/7ae0cc34baed39d5ae747d77f03c49c830a3cb8a/gokaskad/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Rolling back from 3.3.7.19 to 3.3.7.18** — no steps without exit nodes. When exit nodes were added:

1. An exit node in the middle of its installation (in `kaskadctl gw exit-node list` — "checking", "sending files",
   "installing", "taking the result" or "checking the exits") — wait for the result: 3.3.7.18 does not know the
   installation service of an exit node.
2. 3.3.7.18 does not see or manage exit nodes; their exits stay in the pool and work as ordinary keys. To remove an
   exit node with the user kaskad on it — before the rollback: `kaskadctl gw exit-node del <node> --keep-exits` (the
   exits stay as ordinary keys, the products on the exit node too).
3. A copy of the settings (.kbk) made on 3.3.7.19 with exit nodes is not loaded by 3.3.7.18: it has the files of the
   exit nodes the older version does not know ("The backup contains an unknown file (…) — not loading it"). A copy without exit
   nodes — made before they were added or after `del` — loads as before.

After the rollback the rules with which 3.3.7.19 closed IPv6 of the AmneziaWG exits (`ip -6 rule` … `fwmark` …
`unreachable`) stay until the server reboots and break nothing; after a reboot 3.3.7.18 does not set them, and IPv6
may go past an AmneziaWG exit again, as before 3.3.7.19.

**Rolling back from 3.3.7.18 to 3.3.7.17** — two steps before it: the own networks of the protocols
and the copy of the settings. Nothing else needs a step: the panel keeps the keys of repeated requests in memory only,
the new files of 3.3.7.18 (the hidden events, the HTTP/2 socket of the site) are not read by the older version, the
timer kaskad-ipcert.timer is in 3.3.7.17 too.

1. The own networks of the protocols. A protocol installed for the first time on 3.3.7.18 got a random /24 network,
   and every protocol whose network was changed has its own one too ("Settings" of a protocol → "Network", the menu
   17 → 1 → "Change network", `kaskadctl gw inbound set … --net`). 3.3.7.17 does not know own networks: it brings the
   protocols up on the standard networks, and WireGuard and AmneziaWG devices do not connect until they get their
   settings again. So before the rollback look at `kaskadctl gw inbound show <kind>` of every protocol (the line
   "network: … (own; the standard one is …)") and give each one with its own network the standard one back:
   `kaskadctl gw inbound set <kind> --net default --yes`; for OpenVPN — for each instance, with `--net-proto udp` or
   `--net-proto tcp`. L2TP, PPTP and SSTP share one network — the command for one of them is enough. The command
   refuses when another protocol took the standard network with its own one — give the standard one back to that
   protocol first. Then give the settings again to the WireGuard and AmneziaWG devices marked "waits for settings":
   3.3.7.17 keeps their addresses in the standard network.
2. The copy of the settings. A copy where the protocols have own networks (the first line of the file is
   `KASKAD-BACKUP 2`) is not taken by 3.3.7.17 and earlier: "The backup was made by a newer Kaskad". Make a new copy
   after step 1 — its first line is `KASKAD-BACKUP 1`.

After the rollback to 3.3.7.17:
- the domain in the keys follows the rule of 3.3.7.17 again: it also goes where the node’s IP is needed (the hand-out
  over several IPs, the node’s own addresses, the certificate for the IP);
- the site and the panel on the domain answer over HTTP/1.1 only; VLESS TLS links with ALPN h2 and http/1.1 keep
  working;
- the warnings about a VLESS Reality masking site of the VK group are gone, and VK sites can be chosen again;
- the events hidden with "Clear" show again;
- SSTP and OpenConnect installed on 3.3.7.18 stay on "1.2 only";
- the ⚠РФ tick has its former text, the consent given stays valid;
- the writes of the panel restart xray before the answer again: by the domain on 443 the panel may say "No connection
  to the panel" — reload the page before repeating; a repeat of "Add device" may make a second device again, and a
  TrustTunnel device restarts xray again;
- `tt://` in "Keys and subscriptions" on a computer is "Format not recognised" again (to add the key —
  `kaskadctl gw exit-add`, the key on its input);
- right after `kaskadctl ipcert issue` port 80 may count as taken for about a minute again — retry in a minute.

Rolling back from 3.3.7.16 to 3.3.7.15 or earlier, in this order: `kaskadctl gw v6 off --yes` (if IPv6
for devices was turned on), `kaskadctl site shared443 off` and `kaskadctl gw tt-down` (if the shared port 443 or
TrustTunnel was turned on), the rollback of the version, then the accounting by address goes (if the server has two
addresses of one family or more). The hand-out over several IPs, user groups and templates need no steps before the
rollback — what changes after it, also below.

**IPv6 for devices (IPv6 in the tunnel)** — before rolling back to 3.3.7.15 or earlier, where it is not:

1. First turn IPv6 for devices off: `kaskadctl gw v6 off --yes`. The command takes everything away and brings back the
   former `sysctl` values from `/etc/kaskad/gw/v6-sys.json`. Then — the steps below on TrustTunnel and the shared port
   443 (if they were turned on), then the rollback of the version.
2. The devices whose `.ovpn` files already have IPv6 are listed in `kaskadctl gw v6 show` (".ovpn files with IPv6").
   Look at the list before the rollback: after it issue `.ovpn` to these devices again. The old version takes IPv6 out
   of OpenVPN, and with such files IPv6 may go past the tunnel.
3. If you forgot to turn it off, nothing leaks, but rules, services and `sysctl` values stay on the server. Take them
   away by hand:
   - the DNS services with IPv6: `systemctl disable --now kaskad-gw-dns6 kaskad-gw-dnsdirect6`, then delete their files
     `kaskad-gw-dns6.service` and `kaskad-gw-dnsdirect6.service` from `/etc/systemd/system`;
   - `sysctl` — the values from `/etc/kaskad/gw/v6-sys.json`, as they were before the switch-on: `forwarding` →
     `sysctl -w net.ipv6.conf.all.forwarding=<value>`, each of `accept_ra` →
     `sysctl -w net.ipv6.conf.<interface>.accept_ra=<value>`. Do not set `forwarding=0` blindly: it may break Docker or
     a VPN next to Kaskad;
   - the files: `rm /etc/sysctl.d/90-kaskad-v6.conf /etc/systemd/network/*.network.d/90-kaskad-v6.conf`. The drop-in
     acts at the next bring-up of the network; do not restart the network now;
   - the `ip -6 rule` rules of Kaskad: `to <prefix> lookup main`, `fwmark 0x300/0xff00 lookup 200` and
     `from <prefix> fwmark 0/0xffff lookup 199` (usually the numbers 4001, 4003, 4004, but they may differ; the prefix —
     from `prefixes` in `v6-sys.json`). Take each away: `ip -6 rule del pref <number>`. The routes:
     `ip -6 route del local ::/0 dev lo table 200` and `ip -6 route del unreachable default table 199`;
   - ip6tables: `ip6tables -D FORWARD -m connmark --mark 0x4b000000/0xff000000 -m comment --comment kaskad:compat -j ACCEPT`
     and the same for `INPUT` with `kaskad:compat-in`;
   - at the end — `rm /etc/kaskad/gw/v6-sys.json`.
4. Removing Kaskad (menu 15) with IPv6 for devices on takes all this away by itself and brings back the former
   `sysctl` — also when `kaskadctl` does not answer.

**TrustTunnel and the shared port 443** — before rolling back to 3.3.7.15 or earlier, where they are not (if the
TrustTunnel inbound or exits or "Shared port 443" were turned on):

1. `kaskadctl site shared443 off` — TCP 443 goes back to its previous owner (VLESS TLS or Reality and the site behind
   it); links already given stay the same. If the shared 443 is not taken away before the rollback, xray of the old
   version may move to a spare port, and VLESS at `domain:443` does not open until the settings are applied again.
   Check — `kaskadctl site shared443 status`.
2. `kaskadctl gw tt-down` — takes off the machine the TrustTunnel server, the client programs of the TrustTunnel exits,
   the TrustTunnel watchdog timer, its UFW rules and the certificate renewal hook; the TrustTunnel records in the
   settings stay. Roll the version back only when the command says "The previous version can be brought back now";
   "Not everything is down" — fix the cause it names and run the command again.
3. The old version does not know TrustTunnel exits: in groups the other exits work, and give devices whose route goes
   straight to a TrustTunnel exit another exit before the rollback. TrustTunnel devices do not connect after the
   rollback.
4. Left behind, but neither read nor started by the old version: the users `kaskad-tt`, `kaskad-ttc`, `kaskad-sni` and
   the directories `/usr/lib/kaskad/tt`, `/opt/kaskad/gw/tt`, `/etc/kaskad/gw/tt`, `/etc/kaskad/gw/ttc`,
   `/etc/kaskad/gw/sni`. Back on 3.3.7.16 — turn on the TrustTunnel protocol ("Protocols") or a TrustTunnel exit
   in the panel, the shared port 443 — again in "Settings › Domain and site".
5. Among what is left are secrets, readable by root only (the copy of the key — also by the group `kaskad-tt`): the
   passwords of TrustTunnel devices — `/etc/kaskad/gw/tt/credentials.toml`, the keys of TrustTunnel exits —
   `/etc/kaskad/gw/ttc/*.toml`, the copy of the certificate's private key — `/opt/kaskad/gw/tt/tls/key.pem`.
   TrustTunnel is no longer needed — delete them with their directories:
   `rm -r /etc/kaskad/gw/tt /etc/kaskad/gw/ttc /opt/kaskad/gw/tt`.

**The accounting by address (the "went silent" watchdog)** — on a server with two addresses of one family or more
3.3.7.16 puts its own nft chains and sets: `gw_edge` and `gw_edge_ru` in the table `ip kaskad`, `gw_edge6` in
`ip6 kaskad6`. Taking them away before the rollback is no use — the collector puts them back every 2 min. After the
rollback to 3.3.7.15 they stay in the kernel until the server reboots. They only count packets (`policy accept`,
nothing is cut), but with the lists "Russian sites direct" the rule of `gw_edge` refers to the set `gw_ru`: while the rule
stands, turning the gateway off in the old version cannot take that set away alone and creates the whole table
`ip kaskad` anew. Take them away right after the rollback — the chain first, then the sets (the answer "No such file
or directory" — there is no such object): the commands above, after "Учёт по адресам". The files of the accounting and
the watchdog — `/var/lib/kaskad/gw/edge_ips.csv`, `edge_day.json` and `edge.json` — are not read by the old version;
addresses the watchdog took out of the hand-out are handed out again.

**The hand-out over several IPs, user groups and templates** — no steps before the rollback; after the rollback to
3.3.7.15:

1. Subscriptions, when the app refreshes them: IPv4 — the client address for everyone (users who were handed another
   address move to it; if the client address was the only one to "Accept and hand out", nothing changes), IPv6 — the
   lines of one of the handed-out IPv6 for everyone: the "IPv6 rows" of the levels and of the server do not act. The
   order of the lines is the old one (VLESS and Hysteria2 first), the subscription recipes and the "Subscription name" do not
   act: an app may pick another server.
2. The roles of the addresses stay: "Don’t accept" still does not accept, files and QR on other addresses work while
   that address takes connections. "Pin an address", "How to hand out", the change of the address every N days
   (`--rotate`) and the watchdog do not act.
3. The traffic path of users and devices is the same as on 3.3.7.16: groups and templates are already written into
   their fields. The groups, templates and recipes themselves stay in the settings and do not act.
4. Back on 3.3.7.16 — everything acts again, subscriptions take the addresses of the hand-out on refresh. A path you
   changed in the old version is "own": the mark of the template or the group is taken off, the journal gets a line.
   The issues of the old version are not recorded: which files are on which address — by the last record of 3.3.7.16,
   an extra mark "issue again" may show.

### Документы

- [docs/k3/SPEC-wave1.md](docs/k3/SPEC-wave1.md) — движок пробросов, переезд, возврат;
- [docs/k3/SPEC-wave2-gateway.md](docs/k3/SPEC-wave2-gateway.md) — шлюз;
- [docs/k3/TESTERS-3.1.md](docs/k3/TESTERS-3.1.md) — проверка шлюза на настоящих устройствах;
- [docs/k3/DESIGN-SYSTEM.md](docs/k3/DESIGN-SYSTEM.md) — дизайн-система веб-панели и мастера (токены, компоненты, шрифты);
- в самой программе — меню 13 «Инструкция» (12 страниц).

---

## Возможности

| Функция | Описание |
|---|---|
| **Каскад UDP** | AmneziaWG, WireGuard — одна команда |
| **Каскад TCP** | VLESS, XRay, VMess, Reality, Trojan |
| **Каскад MTProto** | Telegram-прокси |
| **Custom Rule** | Разные порты входа/выхода, SSH, RDP и т.д. |
| **GeoIP + Ping-test** | При добавлении IP: GeoIP (страна/ISP) + 3 пинга |
| **Live Ping** | Пинг с ASCII-графикой (обновление 1 сек) |
| **Telegram Bot** | Полное управление через кнопки (Inline и Reply-клавиатура) |
| **Прокси для API Telegram** | Бот ходит в Telegram через пул ключей VLESS и AmneziaWG 1.0–3.1 (`vpn://` и `.conf` приложения Amnezia и goAmnezia pro) с резервом |
| **Ping в боте** | 1 раз / 10 раз (среднее) / 60 секунд (непрерывно) |
| **Мониторинг** | Автопинг с порогом и частотой уведомлений (10с/60с/5м/15м) |
| **Имена/примечания** | Имена IP серверов + примечания, отображаются везде |
| **BBR Turbo** | Автоматическое включение Google BBR |
| **Безопасность** | Валидация IP/портов, маркировка правил, изоляция iptables |

---

## Установка

Подключитесь к VPS (Ubuntu/Debian/CentOS/Fedora) под `root`.

### Вариант A: репозиторий публичный

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/main/gokaskad/install.sh)
```

Или файлом: `curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/main/gokaskad/install.sh -o install.sh && bash install.sh`.
Однострочник сам сохраняет программу во временный файл, проверяет, что она скачана целиком, и продолжает с него —
результат тот же, что при запуске файлом. `curl … | bash` тоже работает, если открыт терминал (вопросы читаются с него).

### Вариант B: репозиторий приватный (с GitHub PAT)

```bash
```

Далее скрипт установит зависимости, включит IP forwarding/BBR и создаст глобальную команду `gokaskad`.

> Тот же PAT нужен пункту «Прокси для API Telegram» для ядра AmneziaWG (`bin/` репозитория приватный).
> Ключам AmneziaWG 3.x (их по умолчанию выдаёт goAmnezia pro) нужно ядро 3.1 — Kaskad 2.13 сам меняет
> на него прежнее ядро; пока нового нет, ключи 1.x/2.0 работают на старом, а меню говорит, чего не хватает.
> Скрипт ищет ключ сам: меню 8 → 6, `GITHUB_PAT` в `/etc/kaskad/config`, переменная `GH_TOKEN`,
> ключ goInstaller (`/opt/go-installer/token`); если нигде нет — спросит при первом добавлении AWG-ключа.
> Клон репозитория с `bin/` в `/opt/kaskad-pro` (или рядом со скриптом) избавляет от сети вовсе.

```bash
gokaskad
```

---

## Документация

Полная документация: **`DOCS.md`**

---

## Быстрый старт

### 1. Создать каскад (пример WireGuard)

```
Меню → 1
IP адрес зарубежного сервера: 192.0.2.4   (0 или Enter — назад)
Порт: 51820
Применить? y                                 (Enter или n — отменено, правило не создано)
```

Kaskad напишет: «В приложении на телефоне укажите адрес <IP этого сервера> и порт 51820» — замените в клиенте
Endpoint (адрес сервера) на IP этого сервера, порт тот же.

### 2. Настроить Telegram-бота

```
Меню → 8 → 1  →  Вставить токен от @BotFather
Меню → 8 → 2  →  Отправить сообщение боту, нажать Enter
Меню → 8 → 4  →  Запустить бота
```

В Telegram: `/start` — появится меню с кнопками.

### 3. Включить мониторинг

```
Меню → 7 → 1  →  Выбрать сервер → Интервал → Порог (мс)
Меню → 7 → 3  →  Запустить службу
```

Алерты приходят в Telegram, когда пинг превышает порог.

---

## Структура меню

Сверху — шапка «что с сервером»: IP и пробросы, домен и сертификат, адрес панели (маской, F1 — целиком на
5 минут), входы шлюза значками (● работает, ✗ не работает, ○ выключен), живые выходы и первая неполадка.
Ниже — пункты в два столбца (всё вместе — в окно 80×24):

```
 1) AmneziaWG / WireGuard (UDP)       12) PROMO
 2) VLESS / XRay (TCP)                13) Инструкция
 3) TProxy / MTProto (TCP)            14) Имена серверов
 4) Кастомное правило                 15) Удалить Kaskad PRO
 5) Правила                           16) Движок и перенос
 6) Ping (live)                       17) Шлюз: телефоны и роутеры
 7) Мониторинг                        18) Веб-панель
 8) Telegram Bot                      19) Домен и сайт
 9) Удалить правило                   20) Быстрая настройка (в браузере)
10) Сбросить всё                      21) Поиск неполадок
11) Обновить скрипт                    0) Выход
```

Номера 1–19 прежние. 21 — все неполадки списком с советом и переходом к нужному пункту цифрой.

---

## Telegram Bot — кнопки

```
🔀 AWG/WireGuard (UDP)     — добавить UDP каскад
🔀 VLESS/XRay (TCP)        — добавить TCP каскад
🔀 MTProto/TProxy (TCP)    — добавить TCP каскад
🛠 Custom Rule             — произвольное правило
📋 Правила                 — список активных правил
🏓 Ping                    — пинг (1x / 10x / 60 сек)
📊 Мониторинг              — добавить/удалить/список мониторов
❌ Удалить правило          — удалить конкретный каскад
🗑 Сбросить всё            — полная очистка (с подтверждением)
⌨️ Reply-клавиатура         — переключение типа меню
```

---

## Файлы и пути

| Путь | Назначение |
|---|---|
| `/usr/local/bin/gokaskad` | Глобальная команда запуска |
| `/opt/kaskad/bin/gokaskad` | Копия программы, которую запускают службы |
| `/opt/kaskad/bin/kaskadctl` | Ядро Kaskad 3 (Python): `fwd`, `net`, `migrate`, `gw` |
| `/etc/kaskad/config` | Токен бота и Chat ID |
| `/etc/kaskad/state.json` | Движок, пробросы и шлюз (Kaskad 3) |
| `/etc/kaskad/secrets.json` | Ключи и пароли шлюза, только root |
| `/etc/kaskad/monitors/` | Конфигурации мониторов |
| `/etc/kaskad/aliases` | Имена/примечания/GeoIP для IP |
| `/var/backups/kaskad/` | Резервные копии перед переездом на nftables |
| `/var/log/kaskad.log` | Лог всех действий |

---

## Системные службы

```bash
# Telegram-бот
systemctl status kaskad-bot
journalctl -u kaskad-bot -f

# Мониторинг
systemctl status kaskad-monitor
journalctl -u kaskad-monitor -f

# Движок пробросов nftables (Kaskad 3): загрузка таблицы и сторож раз в минуту
systemctl status kaskad-net kaskad-net-watch.timer
/opt/kaskad/bin/kaskadctl net status

# Шлюз (Kaskad 3.1): входы, DNS, xray, сборщик сессий
/opt/kaskad/bin/kaskadctl gw status
journalctl -u 'kaskad-gw-*' -n 50
```

---

## Лицензия

Для частного использования. Распространение запрещено.
||||||| C:\Go-All_Kimi_k3\_inspect\upstream_gokaskad_20261204\trees\head\README.md
# goKaskad K-3

**Каскадный менеджер VPN / Proxy с Telegram-ботом, мониторингом, GeoIP и live ping.**

> Канал: [YouTube @ru](https://github.com/potap1978/go-all)

**Не разбираетесь в серверах и терминале?** → [ИНСТРУКЦИЯ_ДЛЯ_ПОЛЬЗОВАТЕЛЯ.md](ИНСТРУКЦИЯ_ДЛЯ_ПОЛЬЗОВАТЕЛЯ.md) — пошагово простыми словами.

---

## Телефон и роутер через этот сервер (меню 17)

С версии 3.1.0 к серверу можно подключить телефон, компьютер или роутер: они выйдут в интернет через ваш
зарубежный VPN (или прямо с адреса сервера — тогда заблокированное в России не откроется).

1. После первой установки goKaskad K-3 спросит: «Хотите подключить к этому серверу телефоны и роутеры? (Y/n)» —
   нажмите Enter. Пропустили — `gokaskad` → **17**.
2. Мастер проведёт по шагам: проверка сервера → протоколы (WireGuard, AmneziaWG, L2TP/IPsec уже отмечены — Enter)
   → порты (Enter) → выход в интернет → установка → первое устройство.
3. Шаг «выход»: выберите «через зарубежный VPN» и вставьте ключ вашего VPN — `vless://…` или `vpn://…`.
   goKaskad K-3 проверит его и скажет «✓ выход работает».
4. Заведите пользователя (например, «Мама») и устройство (например, Android) — goKaskad K-3 сразу покажет настройки:
   сначала четыре шага (откуда поставить приложение, что скопировать, как отправить себе, что нажать), затем
   ссылку `vpn://`. Окно маленькое — экран идёт частями, «Enter — дальше».
5. Скопируйте ссылку, отправьте её себе — например, в «Избранное» Telegram, на телефоне в AmneziaVPN:
   «+» → «Вставить» → «Подключить».

Дальше:

- ещё одно устройство — **17 → 2 → 2**; настройки снова — **17 → 2 → 1**;
- файлы на компьютер — в выдаче «1) Сохранить в файлы»: goKaskad K-3 покажет готовую команду
  `scp -r root@<IP сервера>:/root/kaskad-issue/<устройство> .` (или WinSCP / Termius);
- всё ли работает — **17 → 5** «Состояние»: протоколы, выходы (ключи VPN) и проблемы; выход «не работает: сервер выхода
  не отвечает» — не работает ваш зарубежный VPN, добавьте другой ключ: **17 → 3** →
  «Добавить ключ выхода» (пункт 3; при маршруте «напрямую» или «блок» — 2);
- роутеры: Keenetic и OpenWrt — файл `.conf`; TP-Link, Huawei, Xiaomi, ASUS — L2TP (в меню роутера должен быть
  раздел «VPN-клиент», иначе роутер не подойдёт).

---

## MCP-сервер — управление узлом из Claude

`kaskad-mcp` даёт ИИ-агенту (Claude Code, Claude Desktop, Cursor) готовые инструменты: «добавь Маму с телефоном и
пришли QR», «добавь этот ключ выхода и проверь», «куда пойдёт трафик роутера до youtube.com». Агент делает то же,
что SSH-меню, бот и панель, теми же командами и с теми же проверками. Портов сервер не открывает: он работает через
ваш SSH, пока агент подключён. Ставится вместе с goKaskad K-3; проверка на сервере — `kaskad-mcp --check`.

**Claude Code — одной командой** (на своём компьютере, где уже работает `ssh root@HOST`):

```bash
claude mcp add kaskad -- ssh root@HOST kaskad-mcp
```

**Claude Desktop** — в файл `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`,
Windows: `%APPDATA%\Claude\`), затем перезапустить Claude Desktop:

```json
{
  "mcpServers": {
    "kaskad": {"command": "ssh", "args": ["-o", "BatchMode=yes", "root@HOST", "kaskad-mcp"]}
  }
}
```

Пароль SSH здесь не подойдёт — нужен вход по ключу. **Лучше отдельный ключ для агента**: им можно запустить только
MCP-сервер — ни командной строки, ни туннелей, даже если ваш компьютер взломают.

1. На своём компьютере: `ssh-keygen -t ed25519 -f ~/.ssh/kaskad_agent -N ""`.
2. На сервере: `gokaskad` → **18** (Веб-панель) → **«Ключи ИИ-агентов (MCP)»** → **1** и вставьте строку из файла
   `~/.ssh/kaskad_agent.pub`. goKaskad K-3 проверит ключ и допишет его в `/root/.ssh/authorized_keys` с запретами; там же —
   список ключей, удаление и готовые команды подключения (пункт 3). То же командой:
   `kaskadctl mcp key add < kaskad_agent.pub`.
3. Подключить: `claude mcp add kaskad -- ssh -i ~/.ssh/kaskad_agent -o IdentitiesOnly=yes -o BatchMode=yes root@HOST kaskad-mcp`.

Что важно знать:

- всё необратимое (удалить, переустановить, сбросить ключи, сменить порт или адрес в выданных настройках,
  обновить goKaskad K-3) агент делает только с параметром `confirm` — повтором того, что удаляет или меняет. Это защита от
  ошибки модели, а **не ваше согласие**: согласие даёте вы, когда Claude спрашивает разрешение на вызов инструмента.
  Не включайте для kaskad «разрешать всегда» на такие инструменты;
- пароли и ссылки входа в панель, ключи агентов, переезд движка и удаление goKaskad K-3 агенту недоступны — это делаете вы;
- каждый вызов записан в `/var/log/kaskad-mcp.log`, а каждое изменение — ещё и в `/var/log/kaskad.log`; если журнал
  не пишется, изменения через агента запрещены;
- ключи устройств агент получает, только когда просит настройки устройства (инструмент `device_issue`);
  QR-коды приходят картинками;
- долгие действия (установка протокола, первый ключ AmneziaWG, смена движка, сертификат, обновление) идут минутами.
  Claude Code по умолчанию ждёт ответа инструмента недолго — поднимите предел:
  `MCP_TOOL_TIMEOUT=3600000 claude` (в миллисекундах). Оборвал ожидание клиент — на сервере действие всё равно
  доделается; агент проверит результат чтением;
- сервер общается через stdin/stdout SSH: если `~/.bashrc` или `~/.profile` root печатает что-то при входе (приветствие,
  `echo`, `neofetch`), это ломает соединение — уберите вывод или оберните его в `if [ -t 1 ]; then … fi`;
- в Claude Code готовые сценарии — команды `/mcp__kaskad__onboard_person`, `/mcp__kaskad__add_exit`,
  `/mcp__kaskad__where_traffic`. Подробно — [docs/k3/SPEC-mcp.md](docs/k3/SPEC-mcp.md).

---

## goKaskad K-3 (версии 3.0.1, 3.1.0, 3.3.0, 3.3.1, 3.3.2, 3.3.3, 3.3.4, 3.3.5, 3.3.5.1, 3.3.6, 3.3.7, 3.3.7.1, 3.3.7.2, 3.3.7.3, 3.3.7.4, 3.3.7.5, 3.3.7.6, 3.3.7.7, 3.3.7.8, 3.3.7.9, 3.3.7.10, 3.3.7.11, 3.3.7.12, 3.3.7.13, 3.3.7.14, 3.3.7.15, 3.3.7.16, 3.3.7.17, 3.3.7.18, 3.3.7.19, 3.3.7.21, 3.3.7.22, 3.3.7.23, 3.3.7.24, 3.3.7.25, 3.3.7.26 и 3.3.7.27)

goKaskad K-3 выходит в ветке `dev` (до 3.3.3 — `k3`, она заморожена); в `main` пока Kaskad PRO 2.13.

### Что нового

**3.3.7.27 — проверка IPv6 NDP и автоматический обход фильтра хостера; зарубежные выходы VLESS на домене только с AAAA; ноды выхода с goAmnezia Pro ставятся на AmneziaWG 3.1; поддержка ядер Linux 6.8.0-151 и 7.0.0-44+**

- Проверка IPv6 NDP шлюза и автоматический обход фильтра хостера: если на внешнем интерфейсе сервера есть глобальный
  адрес IPv6 и шлюз IPv6 по умолчанию, goKaskad K-3 проверяет обнаружение соседей IPv6 — сравнивает адресный (unicast)
  запрос Neighbor Solicitation с локального адреса канала `fe80::…` к шлюзу IPv6 и групповой (multicast) Neighbor
  Solicitation с глобального адреса IPv6. Если адресный запрос с `fe80::` получает ответ (обычная исправная сеть —
  «IPv6 NDP шлюза (…): OK») или не отвечает ни один запрос (внешний IPv6 недоступен), обход остаётся полностью
  выключенным: ни служба `kaskad-gw-ndp.service`, ни правки `sysctl` не включаются. Только когда адресный запрос
  с `fe80::` остаётся без ответа, а групповой с глобального адреса IPv6 получает ответ (фильтр TAP гипервизора режет
  unicast-NDP, например после подключения дополнительных адресов IPv4 `/32` у части KVM-хостеров), goKaskad K-3 сам
  включает `kaskad-gw-ndp.service` (групповой Neighbor Solicitation и ответный Neighbor Advertisement с флагами
  solicited/override каждые 2,5–3,8 с, а также `net.ipv6.neigh.<интерфейс>.ucast_solicit=0` в
  `/etc/sysctl.d/90-kaskad-gw-ndp.conf`). Повторная проверка идёт примерно каждые 12 минут и по `kaskadctl gw check`:
  как только адресный запрос с `fe80::` снова проходит, служба останавливается и прежний `ucast_solicit` возвращается
  («GW IPv6 NDP: unicast-NDP заработал — встроенная защита выключена, настройки sysctl возвращены»). Состояние видно
  в `kaskadctl gw status`, `kaskadctl gw check` и в предупреждениях «Обзора» панели («IPv6 NDP шлюза — фильтр хостера
  блокирует unicast-NDP (…), включена встроенная защита keepalive»).
- Зарубежный выход VLESS на домене только с IPv6 (`AAAA`): если сервер выхода записан доменным именем, у которого в DNS
  есть только записи `AAAA` (без записей `A`), исходящее подключение xray шлюза теперь использует `ForceIPv6` вместо
  `ForceIPv4` — такой выход подключается и проходит проверку; домены, у которых есть и запись `A`, сохраняют
  `ForceIPv4`.
- Новая нода выхода с goAmnezia Pro по умолчанию ставит AmneziaWG 3.1: добавление новой ноды выхода — в окне панели,
  в мастере, в SSH-меню и командой `kaskadctl gw exit-node add` без `--ga-profile` — теперь устанавливает AmneziaWG 3.1
  (`awg3:3.1`) вместо 2.0 (`awg2:2.0`). Уже добавленные ноды выхода не меняются; флагом `--ga-profile` по-прежнему
  можно выбрать другой профиль.
- Ядра Linux `6.8.0-151` и `7.0.0-44` и новее (наборы `nftables` и модули при загрузке): исправлена ошибка `nftables`
  `Operation not supported` (`EOPNOTSUPP` на составных наборах `concat` с `flags interval` в `nft_set_pipapo`). Наборы
  `gw_ru` и `gw_ru6` переведены на простые адресные наборы интервалов с `auto-merge` (переводятся сами при обновлении),
  правила приёма по выбранным адресам в `gw_pre` и `gw_pre6` разделены по протоколам (`tcp` и `udp`), учёт по
  нескольким адресам в `gw_edge` и `gw_edge6` считает диапазоны портов отдельными правилами со счётчиками, сохраняя
  счётчики одиночных портов в наборах, а `kaskad-net.service` при загрузке заранее подгружает модули `nft_fib_ipv4`,
  `nft_fib_ipv6`, `nft_fib_inet`, `nft_tproxy`, `nf_tproxy_ipv4` и `nf_tproxy_ipv6`.

*In English.* **3.3.7.27 — conditional IPv6 NDP check and automatic workaround; foreign VLESS exits on an AAAA-only domain; new exit nodes with goAmnezia Pro default to AmneziaWG 3.1; Linux kernels 6.8.0-151 and 7.0.0-44+ support**

- Conditional gateway IPv6 NDP check and automatic workaround: when the server has an outer global IPv6 address and a
  default IPv6 gateway on its external interface, goKaskad K-3 probes IPv6 neighbor discovery — unicast Neighbor
  Solicitation from the link-local `fe80::…` address to the IPv6 gateway against multicast Neighbor Solicitation from
  the global IPv6 address. When unicast `fe80::` gets a reply (a healthy network — «Gateway IPv6 NDP (…): OK») or
  neither gets a reply (upstream IPv6 unreachable), the workaround stays completely off: neither
  `kaskad-gw-ndp.service` nor any `sysctl` override is enabled. Only when unicast `fe80::` gets no reply while
  multicast from the global IPv6 address gets a reply (a hypervisor TAP filter dropping unicast NDP, for example after
  extra `/32` IPv4 addresses are attached on some KVM hosters) does goKaskad K-3 automatically turn on
  `kaskad-gw-ndp.service` (multicast Neighbor Solicitation plus solicited/override Neighbor Advertisement every
  2.5–3.8 s and `net.ipv6.neigh.<iface>.ucast_solicit=0` via `/etc/sysctl.d/90-kaskad-gw-ndp.conf`). It is re-checked
  every ~12 minutes and on `kaskadctl gw check`: once unicast `fe80::` works again, the service stops and
  `ucast_solicit` is restored («GW IPv6 NDP: unicast NDP healthy again — built-in workaround disabled and sysctl
  restored»). Shown in `kaskadctl gw status`, `kaskadctl gw check` and in the panel warnings on «Overview» («Gateway
  IPv6 NDP — upstream filter blocks unicast NDP (…), built-in keepalive workaround is active»).
- A foreign VLESS exit on an IPv6-only (`AAAA`) domain: when an exit's server is written as a domain name that resolves
  only to `AAAA` records (no `A` records), the gateway's xray outbound now uses `ForceIPv6` instead of `ForceIPv4`, so
  such an exit connects and passes checks; domains that also have an `A` record keep `ForceIPv4`.
- A new exit node with goAmnezia Pro defaults to AmneziaWG 3.1: adding a new exit node — in the panel window, the
  wizard, the SSH menu and `kaskadctl gw exit-node add` without `--ga-profile` — now installs AmneziaWG 3.1
  (`awg3:3.1`) instead of 2.0 (`awg2:2.0`). Existing exit nodes are not changed; `--ga-profile` still selects another
  profile when needed.
- Linux kernels `6.8.0-151` and `7.0.0-44`+ (`nftables` sets and boot modules): fixes `nftables` `Operation not
  supported` (`EOPNOTSUPP` on `concat` sets with `flags interval` in `nft_set_pipapo`). `gw_ru` and `gw_ru6` now use
  plain address interval sets with `auto-merge` (migrated automatically on update), multi-IP inbound filters in `gw_pre`
  and `gw_pre6` are split per protocol (`tcp` and `udp`), multi-IP accounting in `gw_edge` and `gw_edge6` counts port
  ranges with scalar counter rules while keeping exact-port set counters, and `kaskad-net.service` preloads
  `nft_fib_ipv4`, `nft_fib_ipv6`, `nft_fib_inet`, `nft_tproxy`, `nf_tproxy_ipv4` and `nf_tproxy_ipv6` at boot.

**3.3.7.26 — новое имя goKaskad K-3; ссылка входа срабатывает только по кнопке «Войти»; в «Подписке» первым incy; правки безопасности, «Выходов», шапки, страниц пользователей и журнала**

- Новое имя — goKaskad K-3: так продукт называется в панели, мастере, SSH-меню, боте, на странице пользователя и
  в именах настроек в приложениях (раньше — «Kaskad», «Kaskad PRO» и «goKaskad PRO»). Приложения с подпиской
  покажут новое имя после следующего обновления подписки; настройки, добавленные ссылкой, QR-кодом или файлом,
  сохраняют прежнее имя, пока их не выдать заново. Профиль IKEv2 для iPhone, установленный заново, заменяет
  прежний, а не встаёт вторым. Имена VPN-подключений Windows («Kaskad IKEv2» и другие), iPhone и Mac
  («Kaskad IKEv2») и файлов .conf прежние. В текстах копий и переезда старые версии сохраняют прежнее имя —
  «Kaskad 3.2.13», а не «goKaskad K-3 3.2.13»; копия настроек называет свою версию «версия 3.3.2».
- Ссылка входа в панель и ссылка быстрой настройки теперь открывают страницу с одной кнопкой «Войти»: ссылка
  тратится только нажатием. Раньше её тратило уже открытие — это мог сделать робот предпросмотра ссылок
  в мессенджере или почте и получить вход в панель. Странице нужен JavaScript: без него — «Для входа нужен
  JavaScript.», ссылка не тратится. Известные роботы предпросмотра получают «не найдено» (404).
- Обновление из меню 11 и скачивание с GitHub ядра AmneziaWG, xray и файлов для нод выхода идут по
  перенаправлениям только на https — теперь и без ключа GitHub (с ключом так было и раньше).
- xray шлюза больше не открывает соединения с сетями устройств, частными адресами (локальная сеть хостера,
  служебные адреса облака) и адресами самого сервера — кроме DNS (порт 53). Раньше имя сайта, которое сначала
  отвечало обычным адресом, а потом частным, проходило к ним. Серверы выходов в частной сети, записанные в ключе
  адресом IPv4 или адресом IPv6 из fc00::/7, доступны, как раньше. Сервер выхода, записанный в ключе именем,
  которое указывает в частную сеть: его адрес узнаётся, когда сервер применяет настройки шлюза, и открыт только
  этот адрес; имя не нашлось — в журнале «… укажите в ключе IP вместо имени». Выход xray, у которого сервер —
  адрес этого же сервера, больше не работает: это не каскад.
- Панель на домене с действующим сертификатом этого домена теперь сообщает браузеру, что домен открывается только
  по https (HSTS, на 2 года): в режиме «домен» — только сам домен, с сайтом на домене — как у сайта, вместе
  с поддоменами. На IP-адресе и с сертификатом на IP — нет.
- Вкладка «Подписка» (в панели и на странице пользователя): первым и с пометкой «рекомендуем» всегда идёт incy,
  вторым — Karing, если он есть для этой системы. Под incy — одна серая строка «Другие приложения — некоторые
  выходы могут не работать из-за приложения», ниже — Karing и остальные. Если в подписке пользователя только
  AmneziaWG и WireGuard, в списке только incy: другие приложения такие ключи из подписки не берут. У incy на iPhone —
  «Нужен Apple ID другой страны — в российском App Store нет». Подписи QR-кодов: у ссылки подписки — «Ссылка
  подписки — для приложения из списка» (было «v2RayTun, Hiddify · ссылка подписки»), у страницы пользователя —
  «Камера телефона · откроет страницу пользователя»; строки «Версия кода …» под кодом больше нет.
- «Выдать настройки» › «Подписка», блок «Как увидит приложение»: теперь показывает все строки, которые получит
  приложение, — строки всех устройств пользователя в порядке подписки (ссылка одна на все его устройства); строки
  этого устройства отмечены «это устройство», число — всех строк. Раньше там были только строки одного устройства:
  «1 строка», когда приложение получало четыре.
- «Выходы › Все выходы»: столбцы шириной по своим значениям, а важнее всего имя выхода — пока оно не помещается,
  прячется ещё один необязательный столбец; очень длинное имя обрезается «…», целиком — при наведении. Метки ноды
  стоят после имени или под ним и имя не сжимают. Столбец адреса измеряется точно — «Отклик» не пропадает зря.
- Шапка: поиск и кнопки стоят на одном месте во всех разделах, заголовок не обрезается, имя сервера и путь
  показываются целиком или не показываются; значок установки ноды не сдвигает поиск. Телефон: пометки о проблемах,
  строки ошибок (длинная — до трёх строк, целиком — по нажатию на строку) и версии на нодах не обрезаются.
  Приостановленные пользователи, устройства и выходы приглушены цветом, а не прозрачностью — текст читается.
  Мастер: тема, подсказка про SSH и RU/EN внизу левой колонки видны и на экране высотой 800–900 точек.
- «Пользователи и устройства» и «Обзор» показывают, как есть: «нет выхода» уходит сразу после смены маршрута на
  рабочую группу и появляется сразу после выключения последнего выхода группы — без перезагрузки страницы. Где
  российские сайты работают — «нет выхода — работают только российские сайты». «Обзор»: «Нет выхода в интернет:
  N устройств» — «в группе нет работающего выхода»; карточка группы «нет выходов — N устройств …» не считает
  приостановленных. У выключенного выхода нет рукопожатия и времени «недоступны с …». «Добавить пользователя»
  и «Добавить устройство» предупреждают, если у выбранного маршрута нет работающего выхода, — со ссылкой «Открыть
  «Выходы»».
- «Скопировать» новой ссылки подписки копирует с первого нажатия. На компьютере WireGuard и AmneziaWG подключаются
  файлом, а не QR-кодом: Linux — команда `sudo wg-quick up ./<файл>` (AmneziaWG — `awg-quick`), Windows и macOS —
  «Импорт туннелей из файла». Кнопка браузера «Назад» возвращает в предыдущий раздел панели. Добавление ключа
  в «Выходах» больше не открывает окно о прокси бота.
- «Обзор», полоса «30 дней»: день, когда у устройств группы «Основная» 5 минут и дольше не было рабочего выхода,
  теперь красный — «Нет рабочего выхода N мин за сутки». Время, когда сервер был без связи, теперь тоже
  учитывается (раньше на настоящем сервере оно не считалось). Поэтому после обновления прошлые дни могут поменять
  цвет.
- Журнал: перезапуск xray шлюза пишет причину — «GW xray: перезапуск — …» (например, группа осталась без выходов
  или обновлена сама программа xray); замена выхода без перезапуска — «выходов заменено N», а не «выходов +4 −4».
  Лента и бот больше не повторяют «все выходы недоступны» для группы, которая уже стоит на последнем шаге (после
  обновления или перезапуска сборщика).
- Сертификат на IP-адрес сервера (панель, страница пользователя и подписка по https://IP:порт): если первый
  выпуск не удался, сервер сам пробует снова — таймер kaskad-ipcert.timer, раз в 12 часов (и до часа случайно).
  Раньше без сертификата таймера не было и попыток больше не было: подписка по адресу оставалась
  с самоподписанным сертификатом, который Happ и Karing не принимают. Сервер, у которого выпуск уже не удавался,
  получает таймер при обновлении; сервер с частным адресом не пробует.
- `kaskadctl gw`: команды, которым нужна группа выходов (`gw policy`, `gw exit-move`, `gw group-del`, `gw exit-add`
  и другие), принимают и её имя, не только id. Имя у нескольких групп или имя, совпавшее с id другой группы, —
  отказ с id групп; группы нет — «Группы выходов «…» нет. Список: kaskadctl gw groups».
- Протоколу больше нельзя назначить порт служебных DNS шлюза — 5364, 5374, 5384, 5394 и 5395 (5354 — и раньше):
  «это служебный порт goKaskad K-3: DNS шлюза (dnsmasq)». Раньше такой порт принимался, а служба DNS, запущенная
  позже, не могла его занять.

*In English.* **3.3.7.26 — the new name goKaskad K-3; a sign-in link works only by the «Sign in» button; incy first in «Subscription»; fixes of security, «Exits», the header, the user pages and the journal**

- The new name is goKaskad K-3: so the product is called in the panel, the wizard, the SSH menu, the bot, on the
  user's page and in the names of settings in the apps (before — «Kaskad», «Kaskad PRO» and «goKaskad PRO»). Apps
  with the subscription show the new name after the next refresh of the subscription; settings added by a link,
  a QR code or a file keep the old name until they are issued again. The IKEv2 profile for an iPhone, installed
  again, replaces the old one instead of standing next to it. The names of the VPN connections on Windows («Kaskad
  IKEv2» and the others), on an iPhone and a Mac («Kaskad IKEv2») and of the .conf files are as before. In the
  texts of backups and of the migration the old versions keep the old name — «Kaskad 3.2.13», not «goKaskad K-3
  3.2.13»; a settings backup names its version «version 3.3.2».
- A sign-in link of the panel and a quick setup link now open a page with one «Sign in» button: the link is spent
  only by pressing it. Before, opening it spent it already — a link-preview robot of a messenger or of mail could do
  that and get into the panel. The page needs JavaScript: without it — «Signing in needs JavaScript.», the link is
  not spent. Known preview robots get «not found» (404).
- The update from menu 11 and the downloads from GitHub of the AmneziaWG core, of xray and of the files for exit
  nodes follow redirects to https only — now without a GitHub key too (with a key it was so before).
- The gateway's xray no longer opens connections to the devices' networks, to private addresses (a hoster's local
  network, the service addresses of a cloud) and to the addresses of the server itself — but DNS (port 53). Before,
  a site name that answered a usual address first and a private one later got through to them. Exit servers in a
  private network written in the key as an IPv4 address or an IPv6 address of fc00::/7 are reachable as before.
  An exit server written in the key by a name that points into a private network: the address of the name is looked
  up when the server applies the gateway settings, and only that address is open; a name not found — in the journal
  «… write its IP in the key instead of the name». An xray exit whose server is the address of this very server no
  longer works: it is no cascade.
- The panel on a domain with a valid certificate of that domain now tells the browser that the domain opens by https
  only (HSTS, for 2 years): in the mode «domain» — the domain alone, with a site on the domain — as the site does,
  with the subdomains. Not on an IP address and not with the IP certificate.
- The tab «Subscription» (in the panel and on the user's page): incy always goes first, marked «recommended», Karing
  second when it exists for that system. Under incy — one grey line «Other apps — some exits may not work because
  of the app», below it Karing and the others. When the user's subscription has only AmneziaWG and WireGuard, the
  list is incy alone: other apps do not take such keys from a subscription. incy on an iPhone — «Needs a foreign Apple
  ID — not in the Russian App Store». The captions of QR codes: of a subscription link — «Subscription link — for an
  app of the list» (was «v2RayTun, Hiddify · subscription link»), of the user's page — «Phone camera · opens the
  user’s page»; the line «Code version …» under a code is gone.
- «Issue settings» › «Subscription», the block «How the app will see it»: it now shows every line the app gets — the
  lines of all the user's devices in the order of the subscription (one link for all of them); the lines of this
  device are marked «this device», the count is of all lines. Before, it showed the lines of one device only: «1 line»
  where the app got four.
- «Exits › All exits»: the columns are as wide as their values, and the exit's name comes first — while it does not
  fit, one more optional column hides; a very long name is cut with «…», whole on hover. Node tags stand after the
  name or under it and never squeeze it. The address column is measured exactly — «Latency» no longer goes for
  nothing.
- The header: the search and the buttons stand at one place in every section, the title is not cut, the server name
  and the path show whole or not at all; the mark of a node being installed no longer shifts the search. The phone:
  problem marks, error lines (a long one up to three lines, whole on a tap of the row) and the versions on nodes are
  not cut. Paused users, devices and exits are muted by colour, not by transparency — the text stays readable. The
  wizard: the theme, the SSH hint and RU/EN at the bottom of the left column show on a screen 800–900 points high too.
- «Users & devices» and «Overview» show things as they are: «no exit» goes away right after a route change to a
  working group and comes right after the last exit of a group is turned off — without reloading the page. Where
  Russian sites work — «no exit — only Russian sites work». «Overview»: «No way to the internet: N devices» — «no
  working exit in the group»; the group card «no exits — N devices …» does not count paused ones. A turned-off exit
  shows no handshake and no «down since …» time. «Add user» and «Add device» warn when the chosen route has no
  working exit — with the link «Open “Exits”».
- «Copy» of a new subscription link copies on the first press. On a computer WireGuard and AmneziaWG connect by the
  file, not by a QR code: Linux — the command `sudo wg-quick up ./<file>` (AmneziaWG — `awg-quick`), Windows and
  macOS — «Import tunnel(s) from file». The browser's «Back» button returns to the previous section of the panel.
  Adding a key in «Exits» no longer opens a window about the bot proxy.
- «Overview», the strip «30 days»: a day when the devices of the group «Main» had no working exit for 5 minutes or
  more is now red — «No working exit for N min during the day». The time the server was offline now counts too (on
  a real server it was not counted before). So past days may change their colour after the update.
- The journal: a restart of the gateway's xray says why — «GW xray: restart — …» (for example a group was left
  without exits, or xray itself was updated); an exit replaced without a restart — «exits replaced N», not «exits
  +4 −4». The feed and the bot no longer repeat «all exits are down» for a group already on its last step (after an
  update or a restart of the collector).
- The certificate of the server's IP address (the panel, the user's page and the subscription by https://IP:port):
  when the first issue failed, the server tries again by itself — the timer kaskad-ipcert.timer, every 12 hours (plus
  up to an hour at random). Before, there was no timer without a certificate and no more tries: the subscription by
  the address kept a self-signed certificate that Happ and Karing do not accept. A server whose issue failed before
  gets the timer at the update; a server with a private address does not try.
- `kaskadctl gw`: the commands that need a group of exits (`gw policy`, `gw exit-move`, `gw group-del`, `gw exit-add`
  and others) take its name too, not only its id. A name of several groups, or a name equal to the id of another
  group, is refused with the ids of the groups; no such group — «No group of exits “…”. List: kaskadctl gw groups».
- An inbound can no longer get a port of the gateway's DNS services — 5364, 5374, 5384, 5394 and 5395 (5354 — before
  too): «it is a service port of goKaskad K-3: the gateway DNS (dnsmasq)». Before, such a port was accepted, and the
  DNS service started later could not take it.

**3.3.7.25 — «Россия напрямую» открывает российские сайты и без зарубежных выходов; имена сайтов не уходят мимо выхода AmneziaWG; мелкие правки «Выходов», пометок «выдать заново» и журнала**

- «Россия напрямую» без рабочих выходов: если все зарубежные выходы недоступны и у «Основной» стоит «Блок»,
  российские сайты из списка «Сайты России — напрямую» теперь открываются у пользователей с «Россия напрямую»
  на WireGuard, AmneziaWG, IKEv2, L2TP, PPTP, SSTP, OpenVPN и OpenConnect: их адреса сервер узнаёт сам, напрямую.
  Так же — во внутренних группах, пока их российский трафик идёт с сервера напрямую. Остальные сайты, пользователи
  «Всё через выход» и устройства на SOCKS5, VLESS, Hysteria2 и TrustTunnel — как раньше.
- Адреса сайтов из этого списка у таких пользователей сервер теперь всегда узнаёт напрямую, и когда выходы
  работают: их российский трафик и так идёт с сервера. Для этого есть своя служба — «DNS шлюза для «Россия
  напрямую»» в списке служб; она работает, только пока есть такие пользователи. Если она остановилась, до её
  перезапуска эти пользователи спрашивают общий DNS шлюза, как в 3.3.7.24.
- «Выходы › Группы», карточки «Основной» и внутренних групп: строка про адреса сайтов короче и на экране компьютера
  помещается в одну строку со ссылкой «Подробнее». В «Подробнее» — у кого откроются российские сайты при «Блок»
  без рабочих выходов; на VLESS и похожих протоколах сайты из списка открываются с задержкой — 15–20 секунд
  (раньше карточка писала, что не откроются).
- Выход AmneziaWG у устройств на VLESS, SOCKS5, Hysteria2 и TrustTunnel: если адрес сайта не нашёлся через DNS
  выходов, сервер больше не спрашивает его у DNS хостера — сайт не открывается, а его имя не уходит мимо выхода.
  Сайт, у которого есть только адрес IPv6, через такой выход у них теперь не открывается.
- «Выходы › Все выходы» больше не перестраиваются каждые 2 секунды: открытое меню «⋯», наведение и выделение
  остаются, числа меняются на месте.
- Порт или MTU, возвращённые руками («Протоколы › … › Настройки» или `kaskadctl gw inbound set`), снимают пометку
  «ждёт настроек» с устройств, у которых в настройках и так это значение: «Что изменится» их не называет,
  подтверждение не спрашивается, в списке пользователей пометки нет. Устройство, которое между сменой и возвратом
  получило новые настройки — выдачей, через «Показать настройки» на своей странице или по подписке, — остаётся
  названным.
- «Не подключится — выдайте заново» и «лучше выдать заново» теперь решаются для каждого устройства: если
  устройству из всей правки нужен только новый MTU, оно не попадает в «не подключатся», и подтверждение ради него
  не спрашивается. Hysteria2: возврат порта называет в ответе только помеченные устройства, а не всех.
- Панель и мастер: скрытые служебные подписи больше не растягивают страницу пустым местом внизу (например,
  «Протоколы» на телефоне) и не прокручивают её при фокусе.
- Группа, которая уже стояла на последнем шаге («С сервера напрямую» или «Блок»), когда обновили сервер: время «с …»
  теперь — когда перестали работать её выходы, как пишет панель («все выходы недоступны с …»), а не время обновления.
  `kaskadctl gw groups` пишет и дату, если это было не сегодня: «последний шаг с 14.11, 11:39».
- Журнал: когда xray шлюза меняет маршрутизацию без перезапуска (например, у группы без выходов последний шаг
  меняют между «С сервера напрямую» и «Блок»), строка говорит «маршрутизация заменена целиком (правил: N)»,
  а не «клиентов +0 −0, правил +0 −0».
- Журнал: починка одной службы DNS шлюза больше не прячет на час строку о починке другой.

*In English.* **3.3.7.25 — «Russian sites direct» opens Russian sites even with no foreign exit working; site names no longer go past an AmneziaWG exit; small fixes of «Exits», the «issue again» marks and the journal**

- «Russian sites direct» with no working exits: if every foreign exit is down and «Main» is set to «Block», Russian
  sites from the «Russian sites — direct» list now open for users with «Russian sites direct» on WireGuard,
  AmneziaWG, IKEv2, L2TP, PPTP, SSTP, OpenVPN and OpenConnect: the server looks up their addresses itself, directly.
  The same applies in domestic groups while their Russian traffic goes directly from the server. Other sites, users
  of «All via exit» and devices on SOCKS5, VLESS, Hysteria2 and TrustTunnel are as before.
- For these users the server now always looks up the addresses of the sites on this list directly, also while the
  exits work: their Russian traffic leaves the server anyway. A service of its own does it — «gateway DNS for
  “Russian sites direct”» in the list of services; it runs only while there are such users. If it stops, these
  users ask the main gateway DNS until it is restarted, as in 3.3.7.24.
- «Exits › Groups», the cards of «Main» and of domestic groups: the line about site addresses is shorter and fits on
  one line with its «Details» link on a computer screen. «Details» says for whom Russian sites open with «Block» and
  no working exits; on VLESS and similar protocols the sites of the list open with a delay of 15–20 seconds (the
  card used to say they would not open).
- An AmneziaWG exit for devices on VLESS, SOCKS5, Hysteria2 and TrustTunnel: when a site's address is not found
  through the DNS of the exits, the server no longer asks the hoster's DNS for it — the site does not open, and its
  name does not go past the exit. A site with only an IPv6 address no longer opens for them through such an exit.
- «Exits › All exits» is no longer rebuilt every 2 seconds: an open «⋯» menu, hover and selection stay, the numbers
  change in place.
- A port or MTU set back by hand («Protocols › … › Settings» or `kaskadctl gw inbound set`) takes the «waits for
  settings» mark off the devices whose settings carry that value anyway: «What will change» does not name them, no
  confirmation is asked, the user list shows no mark. A device that got the new settings between the change and the
  set-back — issued, through «Show settings» on its page or by subscription — stays named.
- «Won’t connect — issue again» and «better to issue again» are now decided for each device: a device that needs
  only the new MTU of a change is not put among those that won’t connect, and no confirmation is asked for it.
  Hysteria2: setting its port back names only the marked devices in the answer, not everyone.
- The panel and the wizard: hidden service captions no longer stretch the page with empty space at the bottom (for
  example «Protocols» on a phone) and do not scroll it on focus.
- A group already on its last step («Directly from the server» or «Block») when the server was updated: its
  «since …» time is now when its exits stopped working, as the panel says («all exits are down since …»), not the
  time of the update.
  `kaskadctl gw groups` adds the date when it was not today: «last step since Nov 14, 11:39».
- The journal: when the gateway's xray changes its routing without a restart (for example the last step of a group
  with no exits is switched between «Directly from the server» and «Block»), the line says «routing replaced in full
  (rules: N)», not «clients +0 −0, rules +0 −0».
- The journal: a repair of one gateway DNS service no longer hides the line about a repair of another for an hour.

**3.3.7.24 — «Блок» обрывает и уже открытые соединения; мелкие правки «Схемы», «Выходов», шапки и мастера**

- Устройство или пользователь ушли в «Блок» — маршрут «Блок», перетаскивание на «Блок» на «Схеме», пауза
  пользователя, выключенное устройство — или у группы не осталось работающих выходов и на этот случай выбран «блок»:
  уже открытые соединения обрываются сразу, а не продолжают идти по старому пути (раньше закачка могла идти ещё
  минуту и дольше). Устройству, которому в блоке оставлены сайты России, остаются только они. Переход с выхода
  на выход соединения не обрывает.
- VLESS, SOCKS5 и Hysteria2: если из-за вашей правки устройство, которое шло через выход, осталось без выхода
  (вы убрали или выключили последний выход группы или перевели устройство в группу, где выходов нет), xray шлюза
  перезапускается — все устройства на VLESS, SOCKS5 и Hysteria2 переподключатся на пару секунд. Без перезапуска:
  выходы перестали отвечать сами; после обновления подписки в группе не осталось выходов; в группу без выходов
  перевели устройство, которое шло напрямую. Тогда открытые соединения этих протоколов могут дожить
  до переподключения приложения — так и написано в карточке устройства.
- TrustTunnel — исключение, как и раньше: когда устройство на TrustTunnel остаётся без выхода, xray ради него
  не перезапускается, его открытые соединения живут до переподключения приложения; карточка устройства говорит
  и о нём. «Блок», выбранный вами, обрывает и TrustTunnel.
- «Схема»: скорость чуть меньше 1 Мбит/с — «1,0 Мбит/с», а не «1 000 кбит/с».
- «Схема»: маршрут в удалённый выход или группу — «выход удалён» («группа удалена»), а не служебное «exit:e-…».
- Отказ «нода выхода уже добавлена» называет ноду её именем или адресом, а не служебным номером «(n-…)».
- «Выходы › Все выходы» в режиме стрима: глаз в столбце «Адрес» — в одной строке с точками.
- Метка ноды выхода в шапке меняется на месте, а не собирается заново при каждом опросе: поле поиска не дёргается.
- Мастер, «Готово» на телефоне: после «Выдать» страница больше не растягивается.
- Английские тексты добавления ноды выхода: слово «Exit» больше не стоит дважды подряд.

*In English.* **3.3.7.24 — «Block» cuts the connections already open too; small fixes of the «Scheme», «Exits», the header and the wizard**

- A device or user put to «Block» — the route «Block», a drag onto «Block» on the «Scheme», a paused user, a device
  turned off — or a group left without working exits with «block» chosen for that case: the connections already open
  are cut at once instead of going on the old way (a download could run on for a minute or longer). A device that
  keeps Russian sites while blocked keeps only them. Moving from one exit to another cuts nothing.
- VLESS, SOCKS5 and Hysteria2: when your own change leaves a device that went through an exit without one (you
  removed or turned off the last exit of its group, or moved the device into a group with no exits), the gateway's
  xray restarts — every device on VLESS, SOCKS5 and Hysteria2 reconnects for a couple of seconds. No restart when the
  exits stop answering by themselves, when a subscription refresh leaves a group without exits, or when a device
  that went directly is moved into a group with no exits: then open connections of these protocols may live on until
  the app reconnects, and the device card says so.
- TrustTunnel is an exception, as before: when a device on TrustTunnel is left without an exit, xray is not
  restarted for it, its open connections live on until the app reconnects; the device card names it too. A «Block»
  you choose cuts TrustTunnel as well.
- «Scheme»: a rate just under 1 Mbit/s reads «1.0 Mbit/s», not «1,000 kbit/s».
- «Scheme»: a route to a deleted exit or group reads «exit deleted» («group deleted»), not the service «exit:e-…».
- The refusal «exit node already added» names the node by its name or address, not by its service number «(n-…)».
- «Exits › All exits» in stream mode: the eye of the «Address» column is on the line of the dots.
- The exit node mark in the header changes in place, not rebuilt at every poll: the search field stays put.
- The wizard, «Done» on a phone: after «Issue» the page no longer stretches.
- English texts of adding an exit node: the word «Exit» no longer comes twice in a row.

**3.3.7.23 — «Схема» показывает правду: свои карточки у групп выходов, уровни, трафик у каждой линии; ввод не сбрасывается, имена выходов и строки устройств не обрезаются**

- Группы выходов на «Схеме». Устройство или пользователь с маршрутом в свою группу выходов ведётся к карточке этой
  группы с её выходами — раньше линия обрывалась на «Правилах», а причина говорила «в пуле нет живых выходов».
  «Пул» — это группа «Основная»: в нём только её выходы, а «работают N из M» считает только их.
- Уровни в карточке группы. Выходы идут по уровням в порядке использования, с названиями уровней; «сейчас» стоит у
  уровня, где закреплены устройства, — так же в карточке группы на вкладке «Выходы › Группы» и в `kaskadctl gw groups`
  (после сбоя, до возврата на первый уровень). Карточки выходов справа — в том же порядке: группа, уровень, место.
- Трафик у линий и карточек. У выхода — по его собственным счётчикам; выход VLESS с Vision считается по счётчику
  самого узла: xray досчитывает байты такого выхода, только когда соединение закрылось, — карточка стояла на нуле,
  а «Напрямую» забирала его трафик. Узел считает пакеты целиком, с заголовками, — на 5–8% больше, чем xray: квота
  такого выхода кончается чуть раньше. Соединения, открытые до обновления, узел считает с их переподключения.
  Счёт трафика закреплён за самим выходом, а не за его местом в пуле: удаление выхода выше (руками или сторожем) не
  сбивает счёт остальных — их открытые соединения считаются дальше и не попадают в карточку и квоту чужого выхода.
  У линии после правил — её доля счётчиков
  выходов: сначала устройствам, закреплённым за этим выходом (им не достаётся больше, чем через него прошло), остаток —
  остальным. Где у устройства два пути (выход и российские сайты напрямую), доля делится по скорости — это оценка.
  У «Напрямую» — трафик устройств с путём туда без того, что ушло через выходы (тоже оценка, это написано в карточке),
  у «Блока» — ничего. Счётчиков нет или скорость устройства ещё не известна — цифры нет, а не скорость всех
  закреплённых устройств и не 0; выключенный выход в пуле цифры у пула не прячет. У пучка — «3 из 5 на связи».
- Сборщик переставил устройство (возврат на первый уровень, «Лучший отклик», новое устройство) — «Схема» видит это
  сразу, без перезагрузки страницы. Сверка с сервером раз в минуту не мешает работать: открытый список в карточке
  справа не закрывается, прокрутка не сбрасывается, сервер не ответил — без всплывающей ошибки каждую минуту.
- Схема читается с первого взгляда: масштаб не мельче 62%, начало — с пользователей. Подписи линий стоят в промежутках
  между колонками и не ложатся на карточки: в узком промежутке — в две или три строки, «кбит/с» не разрывается.
  Колонки теперь чуть дальше друг от друга; схему, разложенную раньше, раздвигает кнопка «Выровнять».
- Выход ещё «работает», но последние проверки без ответа — жёлтая метка «нет ответа 1 из 2». Над названием выхода —
  его протокол: VLESS, Hysteria2 … или WireGuard. Внутренние выходы — в строке «Выходы» над схемой (зарубежных нет —
  «только внутренние, работают 1 из 2»); ключи внутренней группы не работают — линия от неё к «Напрямую».
- На телефоне путь устройства — в две строки, имя группы не обрезается. «Группы» считают устройства по маршруту:
  у группы, все выходы которой не работают, — не «0 устройств».
- Время «с ЧЧ:ММ» у группы на последнем шаге не сбрасывается на время перезапуска (обновления) Kaskad, и лента не
  пишет «последний шаг» второй раз.
- «Выходы › Группы»: имена выходов в таблице уровней видны целиком. Колонка «Выход» — по длинному имени, но не безгранично,
  «Нода» — по своим ячейкам; таблица растёт до ширины страницы, и на широком экране длинные имена не обрезаются.
  Не помещается — имя переносится на вторую строку, полностью — в подсказке; уменьшение масштаба браузера и «A A A»
  снова дают именам место.
- Окно «Добавить ноду выхода» и мастер больше не перерисовываются, когда ничего не изменилось: пароль root, адрес и
  другие поля не стираются посреди ввода, курсор и прокрутка не прыгают — и в «Режиме стрима» тоже. После «Показать»
  пароль в новом окне снова скрыт. В «Режиме стрима» у пароля root нет «Показать» — на экране он всегда точками.
  Отказ «нода уже есть» говорит словами, без кода, что на ноде и что делать. Если сервер переустановили, а в Kaskad
  осталась прежняя нода с этим адресом, окно так и пишет и даёт «Удалить ноду» прямо в отказе. Пока окно спрашивает
  ключ и пароль, метка в шапке — «подключается», а не «ставится · 1 из 5».
- «Пользователи», вид «Средне»: строка устройства с подсказкой «лучше выдать заново» стала выше на строку
  подсказки — подсказка не налезает на соседнее устройство и заканчивается «…», полный текст — при наведении.
  Подсказка начинается с того, что делать: «Выдайте заново: WireGuard, AmneziaWG 2.0», причины — после. На широком
  экране колонка имени шире — видна и причина; когда протоколов три, причина ещё может обрезаться — полный текст
  при наведении. Метка у имени устройства не обрезается, когда рядом есть место.

*In English.* **3.3.7.23 — «Scheme» tells the truth: cards for exit groups, levels, traffic on every line; input is not wiped, exit names and device rows are not cut**

- Exit groups on the «Scheme». A device or user routed to an exit group of its own leads to the card of that group
  with its exits — before, the line ended at «Rules» and the reason said «no live exits in the pool». «Pool» is the
  group «Main»: it holds only its own exits, and «N of M working» counts only them.
- Levels in a group card. Exits come level by level in the order of use, with the level names; «now» marks the level
  where the devices are pinned — so do the group card of «Exits › Groups» and `kaskadctl gw groups` (after an outage,
  until the return to the first level). The exit cards on the right follow the same order: group, level, place.
- Traffic on lines and cards. An exit — by its own counters; a VLESS exit with Vision counts by the node's own
  counter: xray adds the bytes of such an exit only when a connection closes — its card stood at zero and «Direct»
  took its traffic. The node counts whole packets, headers included — 5–8% more than xray: the quota of such an exit
  ends a little sooner. Connections opened before the update are counted once they reconnect.
  Traffic counting is bound to the exit itself, not to its place in the pool: deleting an exit above it (by hand or
  by the watchdog) does not break the counting of the others — their open connections keep being counted and never
  land in the card or the quota of another exit.
  A line after the rules — its share of the exits'
  counters: first the devices pinned to that exit (never more than went through it), the rest to the others. Where a
  device has two paths (an exit and Russian sites direct), the share is split by speed — an estimate. «Direct» — the
  traffic of devices with a path there minus what went through exits (an estimate too, the card says so); «Block» —
  nothing. No counters or the device's speed not known yet — no number, not the speed of all pinned devices and not
  0; a switched-off exit in the pool no longer hides the pool's number. A bundle says «3 of 5 online».
- The collector moved a device (back to the first level, «Best response», a new device) — the «Scheme» shows it at
  once, without reloading the page. The check with the server once a minute does not get in the way: an open list in
  the card on the right stays open, the scroll stays, no error pop-up every minute when the server does not answer.
- The scheme reads at first sight: zoom not below 62%, starting from the users. Line labels stand in the gaps between
  the columns and do not lie on cards: in a narrow gap — in two or three lines, «kbit/s» never breaks. The columns
  are a bit farther apart now; a scheme laid out before spreads with «Arrange».
- An exit still «working» whose last checks got no answer — a yellow «no answer 1 of 2». Above the exit name — its
  protocol: VLESS, Hysteria2 … or WireGuard. Domestic exits are in the «Exits» chip above the scheme (no foreign
  ones — «domestic only, 1 of 2 working»); the keys of a domestic group are down — a line from it to «Direct».
- On the phone the device path takes two lines, the group name is not cut. «Groups» count devices by route: a group
  with all its exits down no longer says «0 devices».
- «since HH:MM» of a group on its last step no longer resets to the restart (update) of Kaskad, and the feed does not
  say «last step» a second time.
- «Exits › Groups»: exit names in the levels table show in full. The «Exit» column follows the longest name, within a limit, «Node»
  its own cells; the table grows up to the page width, so long names are not cut on a wide screen. When there is no
  room, a name wraps to a second line and shows in full in the tooltip; browser zoom-out and «A A A» give names room
  again.
- The «Add exit node» window and the wizard no longer redraw when nothing changed: the root password, the address
  and other fields are not wiped while you type, the caret and the scroll do not jump — in «Stream mode» too. After
  «Show» the password is hidden again in a new window. In «Stream mode» the root password has no «Show» — it is
  always dots on screen. The refusal «the exit node is already there» says in words, without a code, what is on the
  node and what to do. If the server was reinstalled while Kaskad still has the earlier exit node with this address,
  the window says so and offers «Delete exit node» right in the refusal. While the window asks for the key and the
  password, the header mark says «connecting», not «installing · 1 of 5».
- «Users», «Medium» view: a device row with the hint «better to issue again» is one hint line taller — the hint no
  longer lies over the next device and ends with «…», the full text is in the tooltip. The hint starts with what to do:
  «Issue again: WireGuard, AmneziaWG 2.0», the reasons after it. On a wide screen the name column is wider — the
  reason shows too; with three protocols the reason may still be cut — the full text is in the tooltip. A mark at a
  device name is not cut while there is room next to it.

**3.3.7.22 — исправления: нода выхода сразу с goAmnezia Pro и goVLESS, предупреждение «нет IPv6», подсказки DNS в мастере, ключ GitHub надёжнее, трафик проверок без двойного счёта; ещё пять видео-подсказок в мастере**

- Нода выхода — сразу два продукта. В окне «Добавить ноду выхода» на шаге «Что ставим» выбраны goAmnezia Pro и
  goVLESS, как и обещает мастер; оставить один продукт — тем же выбором. goVLESS работает через TLS своим доменом и
  спрашивает домен ноды; домена нет — «Нет домена — поставить goVLESS с Reality» под полем. Reality — запасной
  вариант: такой трафик проще распознать и заблокировать. В SSH-меню и `kaskadctl gw exit-node add` ответ по Enter
  на «Что поставить на ноду выхода?» — тоже «Оба», а пустой домен — вопрос «1) Ввести домен 2) Поставить goVLESS с
  Reality», а не отказ уже после входа на ноду.
- У сервера Kaskad нет IPv6. Если выходы ноды ставятся и по IPv6, а у самого сервера Kaskad IPv6 нет, такие выходы
  не заработают — устройства пойдут по IPv4. Окно предупреждает до установки и предлагает «Только IPv4»; SSH-меню и
  `kaskadctl` спрашивают «1) IPv4 и IPv6 2) Только IPv4». Пока у нод есть выходы по IPv6, то же предупреждение — в
  «Ноды выхода» (и на телефоне), в «Группах» и на этапе «Выходы» мастера. Включите IPv6 у хостера сервера Kaskad —
  выходы заработают сами.
- Мастер, «Домен и сайт»: лишняя запись DNS названа сразу. Рядом с верной A-записью осталась прежняя или у имени
  есть запись AAAA на чужой адрес — вместо бесконечного «Пока не видно» мастер называет эти адреса и что сделать:
  удалить лишнюю запись. Записи A ещё нет совсем — «Пока не видно», как раньше, и там же — о чужой AAAA. Проверка
  каждые 10 секунд идёт дальше.
- Ключ GitHub — надёжнее. Ключ из клуба Kaskad отправляет только тому же адресу: если запрос перенаправят на другой
  сайт, другой порт или с https на http, ключ туда не уйдёт, а на http Kaskad не пойдёт вовсе. Так же — установщик и
  меню 11 «Обновить скрипт».
- Трафик проверок выходов — без двойного счёта. После отката на старую версию и нового обновления проверки, которые
  старая версия уже записала, второй раз не считаются: трафик проверок в статистике не удваивается.
- Ошибки базы статистики не повторяются без конца. Нет в базе нужной таблицы или столбца (например, базу оставила
  другая версия) — эта часть результата пропускается с одной строкой в журнале, остальное записывается. Временный
  сбой — база занята, нет места на диске — как раньше: те же данные запишутся в следующем круге.
- Ещё пять видео-подсказок в мастере «Быстрый старт», на русском и английском: «Пробросы» — «Проброс — что это и
  когда нужен», «Выходы» — «Нода выхода и уровни», «Домен и сайт» — «Свой домен: A‑запись и сертификат», «Дополнительно» — «Бот,
  ИИ-агент и копия настроек», «Готово» — «Первое подключение» (у классического Каскада «Готово» — проверка проброса,
  этот ролик там не показывается). Вместо кнопки «▶ Видео» в шапке этапа — плашка под заголовком, красная, в стиле
  YouTube: обложка, название и длина; плашки стоят по сетке карточек этапа, роликов два — две плашки в ряд одной
  высоты (на телефоне одна под другой). На телефоне и планшете ролик сразу открывается во
  весь экран, на компьютере — окном справа внизу по размеру экрана: половина ширины на 1280–1440 px, 40% на 1920,
  треть на 2560. Окно можно двигать, менять размер и сворачивать; место запоминается для каждого монитора.

*In English.* **3.3.7.22 — fixes: an exit node with goAmnezia Pro and goVLESS at once, a "no IPv6" warning, DNS hints in the wizard, a safer GitHub key, the probe traffic counted once; five more video hints in the wizard**

- An exit node gets two products at once. In the window "Add exit node", at "What to install", goAmnezia Pro and
  goVLESS are chosen, as the wizard promises; one product is the same choice. goVLESS works over TLS with your own
  domain and asks for the domain of the exit node; no domain — "No domain — install goVLESS with Reality" under the
  field. Reality is the fallback: this traffic is easier to detect and block. In the SSH menu and `kaskadctl gw
  exit-node add` Enter at "What to install on the exit node?" is "Both" as well, and an empty domain is the question
  "1) Enter a domain 2) Install goVLESS with Reality", not a refusal after signing in to the exit node.
- The Kaskad server without IPv6. When IPv6 exits of an exit node are about to be installed and the Kaskad server
  itself has no IPv6, such exits will not work — devices will go over IPv4. The window warns before the installation
  and offers "IPv4 only"; the SSH menu and `kaskadctl` ask "1) IPv4 and IPv6 2) IPv4 only". While exit nodes have
  IPv6 exits, the same warning stands in "Exit nodes" (on the phone too), in "Groups" and at the stage "Exits" of the
  wizard. Enable IPv6 at the hoster of the Kaskad server — the exits start working on their own.
- The wizard, "Domain and site": a leftover DNS record is named at once. An old A record stayed next to the right
  one, or the name has an AAAA record to another address — instead of an endless "Not visible yet" the wizard names
  these addresses and what to do: delete the leftover record. No A record at all yet — "Not visible yet" as before,
  with the foreign AAAA named in it. The check every 10 seconds goes on.
- The GitHub key — safer. Kaskad sends the club key only to the same address: when a request is redirected to
  another site, another port or from https to http, the key does not go there, and Kaskad does not go to http at all.
  The same in the installer and in menu 11 "Update the script".
- The probe traffic of the exits — counted once. After a rollback to an older version and a new update, the checks
  the older version had written already are not counted again: the probe traffic in the statistics is not doubled.
- Database errors are not retried forever. A table or a column missing in the database (for example, another
  version left it) — that part of a result is skipped with one line in the journal, the rest is written. A passing
  failure — the database is busy, the disk is full — as before: the same data is written in the next round.
- Five more video hints in the Quick Start wizard, in Russian and English: "Forwards" — "What a forward is and when
  you need one", "Exits" — "Exit node and levels", "Domain and site" — "Your domain: A record and certificate", "Extras" — "Bot, AI
  agent and settings backup", "Done" — "First connection" (the "Done" of the classic Kaskad checks a forward, this
  clip is not shown there). Instead of the "▶ Video" button in the head of the stage, a plaque under the title, red,
  YouTube style: the cover, the title and the length; the plaques follow the grid of the stage cards, two clips —
  two plaques of one height in a row (one under the other on a phone). On a phone or a tablet
  the clip opens full screen at once; on a computer — a window at the bottom right sized by the screen: half the
  width at 1280–1440 px, 40% at 1920, a third at 2560. The window moves, resizes and minimizes; its place is kept for
  each monitor.

**3.3.7.21 — ноды выхода в панели и мастере: окно добавления, дерево с названием и тегами, выдать и удалить выход, удалить ноду двумя путями, взять выходы уже стоящего продукта; без ложных тревог; активность SOCKS5; торренты закрыты и по протоколу; шаблоны расстановки выходов в группах; видео-подсказки в мастере «Быстрый старт»**

- Окно «Добавить ноду выхода». «Выходы» → «Ключи и подписки» → «Добавить ноду выхода» — три шага: «Подключение»
  (адрес, отпечаток ключа ноды — «Совпадает», потом пароль root; «Другой способ» — порт SSH и вход ключом), «Что
  ставим» (продукты, «Настроить», согласие с условиями; отказ проверки ноды — с причиной) и «Установка» — кольцо из
  пяти этапов: «Подключение», «Передача», «Установка», «Выходы», «Проверка связи». Пароль root отправляется только
  после «Совпадает» и не попадает ни в аргументы команд, ни в журнал, ни на диск. Окно можно закрыть — установка
  продолжится; 30 минут без ответа до начала установки — то же, что «Отмена». Добавление на сервере идёт одно: другое
  окно предложит «Отменить то добавление». На «Готово» — «Показать доступ» (вход в панели продуктов, один раз).
  Нода выхода — первый путь: в мастере «Быстрый старт», этап «Выходы», — «Добавить ноду выхода» (ключ —
  ниже, в «Уже есть ключ или подписка?»); в «Ключи и подписки» и «Все выходы» первая — «Добавить ноду выхода», на
  телефоне — зелёный «+» раздела «Выходы». Файлы ноды (goInstaller и продукты) — с ветки `test`, если ветка
  обновлений Kaskad `test`, `dev` или не записана; с `main` — только если записана `main`. Установка из `test` сама
  записывает `KASKAD_BRANCH="test"`, а сервер из `test` без этой строки записывает её при обновлении (меню 11). Отказ
  ноды в мастере — с причиной, кодом и «Проверить снова» (окно на тот же адрес); под кольцом — «шаг продукта N из M».
- Ход ноды — в шапке любого раздела. Пока нода ставится, подключается («Взять выходы»), удаляется или ей добавляют
  выход, рядом с меткой связи — метка с кольцом этапов: «Нода «Стокгольм» · ставится · 3 из 5»; нод несколько —
  «Ноды: 2 в работе» и список по нажатию. Нажатие открывает окно ноды на её этапе. Кончилось — «готово» на несколько
  секунд; поломка — «нужна помощь», пока окно ноды не открыли (и после перезагрузки страницы, и в другой вкладке, и
  если вкладку закрыли во время установки). Слов в метке столько, сколько помещается: заголовок раздела она не
  сжимает, поле поиска сужает только ради «3 из 5» и не до значка — тогда «ставится · 3 из 5», «3 из 5» или одно
  кольцо (в узкой шапке кольцу уступают место «A A A» и кнопка темы — они есть в «Виде»); на телефоне — кольцо и
  число нод в строке под заголовком; в режиме стрима адреса нет. Установка, чью службу на сервере Kaskad убили
  (нехватка памяти, kill -9), больше не «ставится» вечно: нода «прервано» с «Проверить снова» и «Удалить ноду».
- Нода — дерево в «Все выходы», как в «Пользователях». В строке ноды — её название (до 40 знаков; без названия —
  адрес ноды) и теги (до 5, каждый до 20 знаков: например страна, хостинг, назначение), под ней — её выходы.
  Состояние — по выходам: «работает», «работают 2 из 3» или «не отвечает»; так же считает и «Проверить снова». В меню
  «⋯» ноды — «Добавить выход», «Проверить снова», «Переименовать», «Теги», «Удалить ноду»; в kaskadctl —
  `kaskadctl gw exit-node rename <нода> <название>` и `kaskadctl gw exit-node tag <нода> --set <теги>`. Название и
  теги видны в «Все выходы», «Ключи и подписки» и в выборе выхода маршрута; поиск находит ноду по названию, тегу и
  адресу, тег — фильтром. Ноды свёрнуты, раскрытые помнятся в браузере; нод больше трёх — «Развернуть все» и
  «Свернуть все». На телефоне строка ноды открывает нижний лист с её выходами. MCP название и теги не меняет.
- Выдать и удалить выход ноды. «Добавить выход» (`kaskadctl gw exit-node exit-add <нода>`, `--product`, `--addr`,
  `--profile`) — продукт, адрес ноды и у goAmnezia Pro профиль AmneziaWG (3.1, 2.0 или 1.5 — из тех, что есть на
  ноде) на выбор, ключ сразу в пул; на адресе — один выход продукта и профиля: если он уже есть на ноде, Kaskad берёт
  его ключ снова, а не заводит второй; отказ продукта — с причиной. «Удалить выход» (корзина,
  `gw exit-node exit-del <нода>`) удаляет выход и его пользователя в продукте на ноде; нода не ответила — «Убрать
  только из Kaskad» (`--local`). MCP выходы нод не выдаёт и не удаляет: только панель и kaskadctl. Нода, добавленная
  на 3.3.7.19, этого не умеет (на ней старый посредник Kaskad): Kaskad так и пишет и просит удалить ноду и добавить
  её заново.
- Удалить ноду — двумя путями. «Удалить ноду» (`gw exit-node del <нода>`): «Убрать из Kaskad» — выходы уходят из
  пула, их пользователи — из продукта, продукт остаётся на ноде («Оставить выходы ключами», `--keep-exits` — выходы
  остаются обычными ключами); «Удалить всё с ноды» (`--purge`) — Kaskad откатывает свою установку и убирает свой
  вход, только у ноды, которую ставил Kaskad. Пока идёт откат, нода — «удаляется с ноды», потом её запись уходит, а
  панель сама, без обновления страницы, показывает окном, что удалено и что осталось на ноде (образы Docker, которые
  собрала установка продукта, у нод, добавленных начиная с 3.3.7.21, тоже удаляются; у нод, добавленных раньше, они названы среди того, что удалить самому; общие пакеты — Docker, nginx, certbot и другие — Kaskad не трогает). Откат не удался — строка ноды остаётся с причиной и «Проверить
  снова». До подтверждения Kaskad называет, чьи маршруты идут через выходы ноды. В kaskadctl по умолчанию — «Отмена»,
  для скриптов — `--yes`. Войти на ноду нельзя (сменился ключ сервера, отказ входа) — Kaskad называет причину и что
  убрать на ноде руками, пароль не спрашивает.
- Взять выходы уже стоящего продукта. На ноде уже стоит goAmnezia Pro или goVLESS (например, после «Убрать из
  Kaskad») — окно предлагает «Взять выходы с установленного», kaskadctl — `gw exit-node add --take`: Kaskad заводит в
  продукте своих пользователей и кладёт их ключи в пул, ничего не ставя; настройки продукта не меняются. У goAmnezia
  Pro берётся каждый включённый профиль AmneziaWG (3.1, 2.0, 1.5); профиль, от которого продукт отказался, Kaskad
  называет с причиной, остальные берёт. Продукт на ноде этого не умеет — вариант недоступен, с причиной. «Удалить
  всё с ноды» у такой ноды нет. Нода подключена к другому Kaskad (или осталась от переустановленного) — окно
  спрашивает «Забрать её?», kaskadctl — `gw exit-node add --retake`: прежний Kaskad теряет управление, продукты и
  выходы остаются.
- Тревоги о сертификатах — только по делу. Пока сертификат домена годен, о сертификате IP-адреса тревоги нет: ни в
  «Обзоре», ни в шапке SSH-меню, ни в пунктах 21 и 22, ни в сообщениях бота (`kaskadctl ipcert status` по-прежнему
  показывает его срок и попытки). После продления сертификата IP или домена предупреждение уходит в том же круге
  проверки, до 10 секунд (бот при выключенном шлюзе — за минуту), а «снова в норме» приходит сразу.
- Тексты о сертификатах. Если продление пробовали раньше выпуска этого сертификата, проверка так и пишет:
  «продление не запускалось после выпуска этого сертификата (последняя попытка — N ч назад)». Совет в шапке SSH-меню —
  «Причина и что делать — kaskadctl ipcert status или пункт 22.», к сертификату сайта — «Настройки → Домен и сайт»
  (раздела «Сайт» в панели нет). `kaskadctl ipcert status` пишет «не продлевается — последняя попытка не удалась»
  и что панель по адресу отдаёт сейчас; из отказов Let’s Encrypt убрано неверное «работаем на своём сертификате».
  Без домена `kaskadctl site status`, `kaskadctl panel status`, `kaskadctl panel public on` и «Настройки → Домен и
  сайт» называют сертификат, которым панель отвечает на самом деле: Let’s Encrypt для IP-адреса или самоподписанный
  сертификат узла.
- Повторы TCP — с 10%. Предупреждение «Повторы TCP» — с 10% повторно отправленных сегментов (было с 2%),
  снимается ниже 7,5%. Ниже 10% нет ни предупреждения, ни события, ни «Требует внимания», ни жёлтого «Здоровья
  сервера»; цифра в проверке видна, как раньше. Оценка сервера 0–1000 не меняется.
- Часы сервера — от 30 секунд. Тревога о сбитых часах — с расхождения 30 с (было 0,05 с), снимается ниже 20 с: с
  30 с отказывают выходы Shadowsocks 2022, с 2 минут — VMess. «Часы сервера не синхронизированы» — тревога, как
  раньше.
- xray без устройств — не сбой. Когда через xray шлюза ничего не идёт (например, удалено последнее устройство SOCKS5),
  Kaskad его останавливает, и проверка шлюза больше не пишет «xray шлюза (…) не работает…»; `kaskadctl gw status` —
  «xray: остановлен — не нужен: через него сейчас ничего не идёт». Нужен и упал — тревога, как раньше.
- Активность SOCKS5. Трафик устройств SOCKS5 попадает в активность пользователя, как у VLESS и Hysteria2: видно, в
  сети ли устройство, когда было и сколько передало (раньше там был ноль, даже когда трафик шёл). Считается TCP: UDP
  через SOCKS5 xray пользователю не приписывает.
- Торрент-трекеры и раздачи. Переключатель «Торренты» («Правила» → «Блокировка», SSH-меню,
  `kaskadctl rules block torrent on`) называется «Торрент-трекеры и раздачи» и закрывает не только трекеры и сайты
  из списка: шлюз отбрасывает поиск раздач по DHT, UDP-трекеры и открытое рукопожатие BitTorrent у WireGuard,
  AmneziaWG, L2TP, SSTP, OpenConnect и IKEv2 (DNS их устройств идёт только через шлюз, DoT и DoH публичных DNS
  закрыты), xray — рукопожатие у SOCKS5, VLESS, TrustTunnel и Hysteria2. К списку RoscomVPN добавлен свой список
  Kaskad: rutracker с адресами анонса t-ru.org, rutor, nnm-club, kinozal, The Pirate Bay, 1337x, зеркала RARBG, YTS,
  TorrentGalaxy, nyaa, EZTV и открытые трекеры. Он действует и без скачанных списков, а при обновлении правил к нему
  добавляется публичный список ngosang/trackerslist — его трекеры закрыты и по имени, и по адресу с портом. Анонс
  HTTP-трекера (`GET /announce?info_hash=`) тоже отбрасывается. Не блокируются: раздачи, начатые до включения, —
  обмен с уже найденными пирами по шифрованному каналу; трекеры по HTTPS и частные трекеры с ключом в адресе, которых
  нет в списках; у SOCKS5, VLESS, TrustTunnel и Hysteria2 — ещё DHT и UDP-трекеры через VLESS-выход и свой DNS
  устройства. Выключен — всё как раньше. Пока он включён, DoH и DoT к публичным DNS закрыты: если в приложении,
  браузере или телефоне пользователя они включены (в телефоне — частный DNS) и сайты не открываются, там нужен
  обычный DNS; если этот сервер — выход другого Kaskad, это касается и пользователей того Kaskad. Подсказка об этом —
  под переключателем. Сервер, у которого выход — другой Kaskad с этим переключателем, больше не теряет выходы:
  проверки выходов не обращаются к DoH публичных DNS, а проверки скорости, сервисов и страны при закрытом DoH
  спрашивают обычный DNS по TCP через тот же выход; результаты проверок скорости, сервисов и страны снова попадают в
  историю, `kaskadctl gw exit-speedtest <выход>` отвечает за секунды. В ссылке TrustTunnel появился такой же DNS.
  Пользователям TrustTunnel за таким выходом нужно заново добавить ссылку или конфиг в приложение — в прежней ссылке
  этого DNS нет. TrustTunnel без домена теперь подключается из приложений TrustTunnel и консольной программы: прежний
  самоподписанный сертификат они не принимали («unable to get local issuer certificate»). При обновлении сертификат
  выпускается заново, устройства TrustTunnel попадают в «Ждут новых настроек» — выдайте им настройки заново (ссылка,
  QR или файл `.toml`); прежние ссылки без домена не подключатся. Ключ такого сервера в пуле выходов другого Kaskad
  тоже добавьте заново. С доменом ничего не меняется.
- «Обзор» на английском. После переключения панели на English «Обзор» иногда показывал служебные ключи вместо
  текста — теперь текст на месте.
- Расстановка выходов в группах. «Выходы» → «Группы» → группа → «Расстановка выходов» — шаблоны, которые сами
  раскладывают выходы по уровням, и новые тоже: «IPv6, затем IPv4» (рекомендуем; два уровня — все выходы по IPv6, затем
  все по IPv4; при чистой установке — у группы «Основная»), «По протоколам» (IPv6, затем IPv4, в каждом свой уровень на
  AWG 3.1, AWG 2.0 и VLESS), «Только IPv4» (один уровень), «Скрытность», «Скорость», «По нодам», «Равномерно». Нажатие
  на шаблон открывает предпросмотр: уровни с выходами, что останется вне уровней, сколько устройств переедет, — и
  «Применить»; после — «Вернуть как было». Поведение и проверки группы, правило «если все выходы недоступны» и адреса
  выходов шаблон не меняет. «Свой шаблон» — свои правила уровней (до 12 шаблонов, до 10 правил, названия не
  повторяются). Правка уровней вручную снимает шаблон — «Своя расстановка». Выход с доменом вместо IP-адреса шаблон
  считает IPv4. Группа не остаётся без выходов: если ни один выход не подошёл к уровням шаблона, те, что он оставляет
  вне уровней, встают на уровень «Остальные», и группа об этом пишет. После обновления уровни групп остаются как были —
  шаблон выбираете сами. У внутренних групп шаблонов нет. `kaskadctl gw policy` называет шаблон группы в строке о новых
  выходах.
  Уровни группы — одной таблицей. Шапка колонок — одна над всеми уровнями, уровень — строкой-заголовком со способом
  выбора и «⋯». Новая колонка «Нода»: название ноды выхода, без названия — её IPv4 (IPv6, если IPv4 нет), у ключа,
  добавленного вручную, — адрес его сервера; в режиме стрима адреса скрыты. Поля «Уровень» у выхода больше нет: в другой
  уровень — «⋯» → «Перенести в уровень…» или за ручку; стрелки ↑↓ двигают выход внутри его уровня.
- Видео-подсказки в мастере «Быстрый старт». У этапа с роликом в шапке — кнопка «▶ Видео · 0:45» (у этапа с двумя
  роликами — две, с названиями). Ролик открывается в окне поверх страницы: окно тянется за шапку, меняет размер за
  угол, сворачивается в полоску и закрывается (× или Esc), место и размер помнит браузер; на телефоне — полоса над
  нижними кнопками этапа. Смотреть необязательно. Язык ролика — язык мастера. Ролики на сервере не лежат: панель
  берёт их с GitHub ключом сервера в память, сверяет размер и SHA-256 и отдаёт только вошедшему в мастер; из памяти
  ролик уходит через 10 минут без просмотра и по окончании мастера. Нет ключа GitHub или сети — кнопки просто нет,
  мастер работает как раньше.

*In English.* **3.3.7.21 — exit nodes in the panel and the wizard: the add window, a tree with names and tags, give and delete an exit, delete an exit node two ways, take the exits of a product already there; no false alarms; SOCKS5 activity; torrents closed by protocol too; exit layout templates in groups; video hints in the Quick Start wizard**

- The window "Add exit node". "Exits" → "Keys and subscriptions" → "Add exit node" — three steps: "Connect" (the
  address, the fingerprint of the exit node key — "Matches", then the root password; "Another way" — the SSH port and
  signing in with a key), "What to install" (the products, "Customize", accepting the terms; a refusal of the exit
  node check comes with its reason) and "Install" — a ring of five stages: "Connect", "Transfer", "Install", "Exits",
  "Connection check". The root password is sent only after "Matches" and never goes into command arguments, the
  journal or the disk. The window may be closed — the installation goes on; 30 minutes without an answer before the
  installation starts are the same as "Cancel". One add at a time on the server: another window offers "Cancel that
  one". On "Done" — "Show access" (the sign-in of the product panels, once).
  The exit node is the first way: in the wizard "Quick Start", the stage "Exits" — "Add exit node"
  (a key — below, in "Already have a key or a subscription?"); in "Keys and subscriptions" and "All exits" the
  first button is "Add exit node", on a phone — the green "+" of "Exits". The files of an exit node (goInstaller and
  the products) come from the branch `test` when the update branch of Kaskad is `test`, `dev` or not written; from
  `main` — only when `main` is written. An install from `test` writes `KASKAD_BRANCH="test"` itself, and a server from
  `test` without that line writes it on update (menu 11). A refused exit node in the wizard shows its reason, its code
  and "Check again" (the window on the same address); under the ring — "product step N of M".
- An exit node’s course — in the header of every section. While an exit node installs, connects ("Take the exits"),
  is removed or gets a new exit, a mark with the ring of stages stands next to the connection mark: "Exit node
  “Stockholm” · installing · 3 of 5"; several exit nodes — "Exit nodes in progress: 2" and a list on a click. A click
  opens the window of the exit node at its stage. Finished — "done" for a few seconds; a failure — "needs attention"
  until the window of the exit node is opened (after a page reload, in another tab, and when the tab was closed during
  the installation). The mark has as many words as fit: it never squeezes the section title and narrows the search
  field only for "3 of 5", never to an icon — then "installing · 3 of 5", "3 of 5" or the ring alone (in a narrow
  header "A A A" and the theme button give way to the ring — they are in "Appearance"); on a phone — the ring and
  the number of exit nodes in the line
  under the title; no address in stream mode. An installation whose service on the Kaskad server was killed (out of
  memory, kill -9) no longer shows "installing" for ever: the exit node is "interrupted" with "Check again" and
  "Delete exit node".
- An exit node is a tree in "All exits", as in "Users". Its row has its name (up to 40 characters; without a name —
  the address of the exit node) and its tags (up to 5, each up to 20 characters: for example a country, a hosting
  provider, a purpose), under it — its exits. The state is by its exits: "working", "2 of 3 work" or "not responding";
  "Check again" counts the same way. The menu "⋯" of the exit node — "Add an exit", "Check again", "Rename", "Tags",
  "Delete exit node"; in kaskadctl — `kaskadctl gw exit-node rename <node> <name>` and
  `kaskadctl gw exit-node tag <node> --set <tags>`. The name and the tags show in "All exits", "Keys and
  subscriptions" and the exit choice of a route; the search finds an exit node by its name, tag and address, a tag
  is a filter. Exit nodes are collapsed, the opened ones are remembered in the browser; more than three exit nodes —
  "Expand all" and "Collapse all". On a phone the row of an exit node opens a bottom sheet with its exits. MCP does
  not change the name or the tags.
- Give and delete an exit of an exit node. "Add an exit" (`kaskadctl gw exit-node exit-add <node>`, `--product`,
  `--addr`, `--profile`) — the product, an address of the exit node and for goAmnezia Pro the AmneziaWG profile (3.1,
  2.0 or 1.5 — of those the exit node has) to choose, the key goes straight to the pool; one exit of a product and a
  profile per address: if it is on the exit node already, Kaskad takes its key again instead of creating a second
  one; a refusal of the product comes with its reason. "Delete exit" (the trash, `gw exit-node exit-del <node>`)
  deletes the exit and its user in the product on the exit node; the exit node did not answer — "Remove from Kaskad
  only" (`--local`). MCP neither gives nor deletes exits of exit nodes: only the panel and kaskadctl do. An exit
  node added on 3.3.7.19 cannot do it (it has an old Kaskad helper): Kaskad says so and asks to delete the exit node
  and add it again.
- Delete an exit node — two ways. "Delete exit node" (`gw exit-node del <node>`): "Remove from Kaskad" — the exits
  leave the pool, their users leave the product, the product stays on the exit node ("Keep exits as keys",
  `--keep-exits` — the exits stay as ordinary keys); "Delete everything from the exit node" (`--purge`) — Kaskad rolls
  back its installation and removes its way in, only for an exit node Kaskad installed. While the rollback runs the
  exit node is "being removed from the exit node", then its record goes, and the panel itself, without reloading
  the page, shows in a window what was removed and what is left on the exit node (the Docker images the product’s
  installation built go too for exit nodes added since 3.3.7.21; for exit nodes added earlier they are named among what to remove yourself; shared packages — Docker, nginx, certbot and others — Kaskad does not touch). The rollback failed — the row of the exit node stays with the cause
  and "Check again". Before you confirm Kaskad says whose routes go through the exits of the exit node. In kaskadctl
  the default is "Cancel", for scripts — `--yes`. No way to sign in to the exit node (the server key changed, the
  sign-in refused) — Kaskad names the cause and what to remove on the exit node by hand, and asks for no password.
- Take the exits of a product already there. goAmnezia Pro or goVLESS is on the exit node already (for example, after
  "Remove from Kaskad") — the window offers "Take exits from the installed product", kaskadctl —
  `gw exit-node add --take`: Kaskad creates its users in the product and puts their keys into the pool, installing
  nothing; the settings of the product do not change. Of goAmnezia Pro every AmneziaWG profile that is on (3.1, 2.0,
  1.5) is taken; a profile the product refuses Kaskad names with its reason and takes the others. The product
  on the exit node cannot do it — the choice is unavailable, with the reason. Such an exit node has no "Delete
  everything from the exit node". The exit node is connected to another Kaskad (or left by a reinstalled one) — the
  window asks "Take it?", kaskadctl — `gw exit-node add --retake`: the former Kaskad loses the control, products
  and exits stay.
- Certificate alarms — only when they matter. While the domain certificate is valid there is no alarm about the IP
  address certificate: not in "Overview", the header of the SSH menu, items 21 and 22 or the messages of the bot
  (`kaskadctl ipcert status` still shows its term and tries). After the IP or domain certificate is renewed the
  warning goes within the same round of the check, up to 10 seconds (the bot with the gateway off — within a minute),
  and "back to normal" comes at once.
- The certificate texts. When a renewal was tried before this certificate was issued, the check says so: "no renewal
  was tried since this certificate was issued (the last try was N h ago)". The tip in the header of the SSH menu is
  "Cause and what to do — kaskadctl ipcert status or item 22.", for the site certificate — "Settings → Domain and
  site" (the panel has no section "Site"). `kaskadctl ipcert status` says "not renewing — the last try failed" and
  what the panel serves on the address now; the wrong "Kaskad keeps its own certificate" is gone from the refusals of
  Let’s Encrypt. Without a domain `kaskadctl site status`, `kaskadctl panel status`, `kaskadctl panel public on` and
  "Settings → Domain and site" name the certificate the panel really serves: Let’s Encrypt for the IP address or the
  self-signed certificate of the node.
- TCP retransmits — from 10%. The warning "TCP retransmits" comes from 10% of segments sent again (before — from
  2%) and goes below 7.5%. Below 10% there is no warning, no event, no "Needs attention" and no yellow "Server
  health"; the number is shown in the check as before. The server score 0–1000 does not change.
- The server clock — from 30 seconds. The alarm about a clock that is off comes from 30 s (before — 0.05 s) and goes
  below 20 s: from 30 s Shadowsocks 2022 exits refuse, from 2 minutes — VMess. "The server clock is not synchronised"
  is an alarm as before.
- xray without devices is no fault. When nothing goes through the gateway xray (for example, the last SOCKS5 device
  was deleted), Kaskad stops it, and the check of the gateway no longer says "Gateway xray (…) is down…";
  `kaskadctl gw status` — "xray: stopped — not needed: nothing goes through it now". Needed and down — an alarm as
  before.
- SOCKS5 activity. The traffic of SOCKS5 devices goes into the activity of a user, as with VLESS and Hysteria2: it
  shows whether a device is online, when it was and how much it sent (before — zero, even while traffic went). TCP
  is counted: xray does not tie UDP over SOCKS5 to a user.
- Torrent trackers and transfers. The switch "Torrents" ("Routing rules" → "Blocking", the SSH menu,
  `kaskadctl rules block torrent on`) is now "Torrent trackers and transfers" and closes more than the trackers and
  sites from the list: the gateway drops finding peers over DHT, UDP trackers and the plain BitTorrent handshake of
  WireGuard, AmneziaWG, L2TP, SSTP, OpenConnect and IKEv2 (the DNS of their devices goes only through the gateway, DoT
  and DoH of public DNS are closed), xray — the handshake of SOCKS5, VLESS, TrustTunnel and Hysteria2. Kaskad adds a
  list of its own to that of RoscomVPN: rutracker with its announce hosts t-ru.org, rutor, nnm-club, kinozal,
  The Pirate Bay, 1337x, RARBG mirrors, YTS, TorrentGalaxy, nyaa, EZTV and open trackers. It works without downloaded
  lists too, and an update of the rules adds the public list ngosang/trackerslist — its trackers are closed by name
  and by address with the port. The announce of an HTTP tracker (`GET /announce?info_hash=`) is dropped as well. Not
  blocked: transfers started before the switch — exchange with peers already found over an encrypted connection;
  HTTPS trackers and private trackers with a key in the address that are not on the lists; for SOCKS5, VLESS,
  TrustTunnel and Hysteria2 also DHT and UDP trackers through a VLESS exit and the device’s own DNS. Off — everything
  as before. While it is on, DoH and DoT to public DNS are closed: if a user’s app, browser or phone uses them
  (Private DNS on a phone) and sites don’t open, plain DNS is needed there; when this server is another Kaskad’s
  exit, the same goes for that Kaskad’s users. A hint under the switch says so. A server whose exit is another Kaskad
  with this switch on no longer loses its exits: the checks of the exits never ask the DoH of public DNS, and the
  speed, services and country checks ask plain DNS over TCP through the same exit when DoH is closed; the results of
  the speed, services and country checks reach the history again, and `kaskadctl gw exit-speedtest <exit>` answers
  within seconds. The TrustTunnel link carries such a DNS too. TrustTunnel users behind such an exit need to add the
  link or config to the app again — the old link does not have this DNS. TrustTunnel without a domain now connects
  from the TrustTunnel apps and the console client: they did not accept the earlier self-signed certificate ("unable
  to get local issuer certificate"). The update issues the certificate anew, the TrustTunnel devices appear in
  "Waiting for new settings" — give them the settings again (the link, the QR or the `.toml` file); the earlier links
  without a domain will not connect. Add such a server’s key to another Kaskad’s exit pool again too. With a domain
  nothing changes.
- "Overview" in English. After the panel was switched to English, "Overview" sometimes showed service keys instead of
  the text — now the text is in place.
- Exit layout in groups. "Exits" → "Groups" → a group → "Exit layout" — templates that lay the exits out on the levels
  by themselves, new ones too: "IPv6, then IPv4" (recommended; two levels — every IPv6 exit, then every IPv4 one; on a
  clean install — for the group "Main"), "By protocol" (IPv6, then IPv4, a level per AWG 3.1, AWG 2.0 and VLESS in
  each), "IPv4 only" (one level), "Stealth", "Speed", "By exit node", "Even". A click on a template opens a preview: the
  levels with their exits, what stays out of the levels, how many devices move — and "Apply"; after it — "Put it back".
  The template does not change the group’s behaviour and checks, the "all exits down" rule or the exits’ addresses. "Own
  template" — your own level rules (up to 12 templates, up to 10 rules, no two of one name). Editing the levels by hand
  turns the template off — "Own arrangement". An exit with a domain instead of an IP address counts as IPv4. A group is
  not left without exits: when no exit fits the levels of the template, the ones it leaves out stand on the level
  "Others", and the group says so. After the update the levels of the groups stay as they were — you choose a template
  yourself. Domestic groups have no templates. `kaskadctl gw policy` names the template of a group in the line about
  new exits.
  The levels of a group — one table. One column header above all the levels, a level is a heading line with its
  choice method and "⋯". A new column "Node": the exit node’s name, without a name — its IPv4 (IPv6 when there is no
  IPv4), for a key added by hand — its server address; stream mode hides the addresses. The exit’s "Level" field is
  gone: to another level — "⋯" → "Move to a level…" or by the grip; the ↑↓ arrows move an exit inside its level.
- Video hints in the Quick Start wizard. A stage with a clip has a button "▶ Video · 0:45" in its header (a stage
  with two clips — two, with their titles). The clip opens in a window over the page: drag it by the header, resize
  it by the corner, minimize it to a bar, close it (× or Esc); the browser remembers its place and size; on a phone it
  is a sheet above the bottom buttons of the stage. Watching is optional. The clip speaks the language of the wizard.
  The clips are not stored on the server: the panel takes them from GitHub with the server’s key into memory, checks
  the size and the SHA-256 and gives them only to whoever is signed in to the wizard; a clip leaves the memory after
  10 minutes without a view and when the wizard is finished. No GitHub key or no network — simply no button, the
  wizard works as before.

**3.3.7.19 — ноды выхода: goAmnezia Pro и goVLESS на ваш зарубежный сервер из Kaskad, IPv6 не уходит мимо выхода AmneziaWG, исправления панели**

- Ноды выхода. Нода выхода — ваш сервер за рубежом (от 2 ГБ памяти, amd64, Ubuntu 24.04 или Debian 12 и новее).
  Kaskad сам входит на неё по SSH, ставит через goInstaller goAmnezia Pro, goVLESS или оба и кладёт их выходы в пул —
  копировать ключи руками не нужно. Пока — из SSH: меню 17 → 3 → «Ноды выхода» или `kaskadctl gw exit-node add`;
  окно в панели будет позже. MCP ноды не добавляет: вход на сервер по SSH — только из SSH-меню или kaskadctl.
- Вход на ноду. До пароля Kaskad показывает отпечаток ключа ноды и спрашивает, совпадает ли он с тем, что показывает
  хостер. Пароль root вводится скрыто (для скриптов — одной строкой из stdin, `--password-stdin`) и не попадает ни в
  аргументы команд, ни в журнал, ни на диск. Вместо пароля можно добавить на ноде строку ключа для root: она действует
  60 минут, Kaskad уберёт её сам. Дальше Kaskad ходит на ноду под своим пользователем kaskad с узким списком команд.
- Установка. Условия продуктов показываются и принимаются до установки (`--accept-terms` — для скриптов).
  Установочные файлы собираются на этом сервере по ключу GitHub из настроек — ключ на ноду не уходит. Ветка
  goInstaller и продуктов — по ветке обновлений Kaskad: сервер на `main` берёт `main`, на `test` или `dev` — `test`;
  другую задаёт `--ref`. С какой ветки собраны файлы, видно на экране и в журнале. Вход в панели продуктов
  показывается один раз и только в терминале. Выходы ноды попадают в группу на выбор (`--group`).
- Управление нодами: `kaskadctl gw exit-node list` — ноды и их состояние, `gw exit-node show <нода>` — подробно,
  `gw exit-node retry <нода>` — «Проверить снова» (продолжить прерванную установку, добавить выходы, проверить ноги;
  ждёт итога, `--no-wait` — вернуться сразу), `gw exit-node del <нода>` — убрать ноду (`--keep-exits` — её выходы
  остаются обычными ключами). Установка идёт службой kaskad-exit-node@… и после перезапуска сервера продолжается с
  того же шага. Отказ или сбой — Kaskad убирает с ноды то, что поставил, а что осталось, пишет в `show`. Копия
  настроек (.kbk) переносит ноды: записи, ключ входа и отпечаток каждой ноды.
- IPv6 не уходит мимо выхода AmneziaWG. Выход AmneziaWG несёт только IPv4, и раньше сайт, у которого есть только
  адрес IPv6, открывался с IPv6 самого сервера Kaskad — мимо выхода. Теперь IPv6 закрыт для каждого выхода AmneziaWG:
  такой сайт через него не открывается, IPv4 идёт через выход, как шёл. Выходы VLESS не затронуты. Работающим выходам
  правило ставится при обновлении, без перезапуска xray и выходов.
- Итог действия — по свежему списку. Сообщения об удалении ключа и группы, переносе ключа, новой группе, удалении и
  обновлении подписок появляются после того, как панель перечитала список (раньше удалённая плитка ещё была на
  экране).
- «Применилось ли» — у большего числа действий. Если связь с панелью оборвалась на перезапуске шлюза, панель сама
  проверяет свежий список и пишет «Изменение применилось…» теперь и при удалении группы, удалении ключа в карточке
  выхода, добавлении и удалении подписки, а не просит повторить.
- Окно «Как подключить…» сразу после «Добавить устройство» считает и новое устройство (раньше — «2 устройства» при
  трёх).
- «Настройки» протокола: окно подтверждения «Что изменится» открывается до записи изменения — без ошибки 409 в консоли
  браузера.
- Телефон: в «Настройках» протокола метка «сейчас» больше не растягивается на всю ширину, подпись S4 на полосе MTU
  видна целиком.

*In English.* **3.3.7.19 — exit nodes: goAmnezia Pro and goVLESS on your server abroad from Kaskad, IPv6 no longer goes past an AmneziaWG exit, panel fixes**

- Exit nodes. An exit node is your server abroad (2 GB of memory or more, amd64, Ubuntu 24.04 or Debian 12 or newer).
  Kaskad signs in to it over SSH itself, installs goAmnezia Pro, goVLESS or both through goInstaller and puts their
  exits into the pool — no keys to copy by hand. For now — from SSH: menu 17 → 3 → "Exit nodes" or
  `kaskadctl gw exit-node add`; a panel window comes later. MCP adds no exit nodes: signing in to a server over SSH is
  for the SSH menu or kaskadctl only.
- Signing in to the exit node. Before the password Kaskad shows the fingerprint of the exit node key and asks whether
  it matches the one your hoster shows. The root password is typed hidden (for scripts — one line of stdin,
  `--password-stdin`) and never goes into command arguments, the journal or the disk. Instead of the password you can
  add a key line for root on the exit node: it is valid 60 minutes, Kaskad removes it itself. After that Kaskad signs
  in to the exit node as its own user kaskad with a narrow list of commands.
- The installation. The terms of the products are shown and accepted before the installation (`--accept-terms` — for
  scripts). The installation files are built on this server with the GitHub key of the settings — the key does not go
  to the exit node. The branch of goInstaller and the products follows the update branch of Kaskad: a server on `main`
  takes `main`, on `test` or `dev` — `test`; `--ref` sets another one. The branch the files came from is shown on the
  screen and in the journal. The sign-in of the product panels is shown once and only in the terminal. The exits of
  the exit node go to the group you choose (`--group`).
- Managing exit nodes: `kaskadctl gw exit-node list` — the exit nodes and their state, `gw exit-node show <node>` — in
  detail, `gw exit-node retry <node>` — "Check again" (continue a stopped installation, add the exits, check the legs;
  waits for the result, `--no-wait` — return at once), `gw exit-node del <node>` — remove the exit node
  (`--keep-exits` — its exits stay as ordinary keys). The installation runs as the service kaskad-exit-node@… and
  goes on from the same step after a restart of the server. On a refusal or a failure Kaskad removes from the exit
  node what it installed and says in `show` what is left. The copy of the settings (.kbk) carries the exit nodes: the
  records, the sign-in key and the fingerprint of each.
- IPv6 no longer goes past an AmneziaWG exit. An AmneziaWG exit carries IPv4 only, and before a site with an IPv6
  address only was opened from the IPv6 of the Kaskad server itself — past the exit. Now IPv6 is closed for every
  AmneziaWG exit: such a site does not open through it, IPv4 goes through the exit as before. VLESS exits are not
  touched. The working exits get the rule on the update, without a restart of xray or the exits.
- The result of an action — by the fresh list. The messages about deleting a key and a group, moving a key, a new
  group, deleting and refreshing subscriptions come after the panel has read the list again (before, the deleted tile
  was still on the screen).
- "Was it applied" — for more actions. When the connection to the panel dropped while the gateway restarted, the
  panel checks the fresh list itself and says "The change was applied…" now also for deleting a group, deleting a key
  in the exit card, adding and deleting a subscription, instead of asking to try again.
- The window "How to connect…" right after "Add device" counts the new device too (before — "2 devices" with three).
- The "Settings" of a protocol: the confirmation "What will change" opens before the change is written — without an
  error 409 in the browser console.
- Phone: in the "Settings" of a protocol the mark "now" no longer stretches across the whole width, the label S4 on
  the MTU bar is seen whole.

**3.3.7.18 — ключи, подписка и ссылки через домен сайта, предупреждение о самоподписанном сертификате ссылок, продление сертификата для IP, маскировка VLESS Reality без сайтов ВК, TLS 1.2 и HTTP/2 у новых SSTP, OpenConnect и VLESS TLS, своя сеть протокола, исправления панели**

- Ключи через домен сайта. Если адрес для клиентов определился сам, а у домена сайта одна A-запись — этот IP,
  AAAA-записи нет, домен не за Cloudflare, DNS проверен меньше 48 ч назад и сертификат домена действует, — в ключи, QR
  и подписку WireGuard, AmneziaWG, OpenVPN, L2TP, PPTP, SOCKS5 и VLESS Reality идёт домен. IKEv2 и протоколы на
  самоподписанном сертификате (SSTP, OpenConnect, Hysteria2) остаются на IP: их сертификат выпущен на IP. Выданные
  раньше ключи с IP работают, как работали. Что идёт на домен, а что на IP, — в `kaskadctl site status`.
- Когда ключи остаются на IP. Не выполнено хоть одно условие (несколько A-записей, есть AAAA, домен за Cloudflare,
  сертификат истёк, DNS давно не проверяли) — ключи на IP, как в 3.3.7.16. DNS домена проверяется раз в сутки, в 04:40;
  сразу — `kaskadctl site dns`. После обновления ключи могут быть на IP до этой проверки. Домен перенесли на другой
  сервер или за Cloudflare — новые ключи и подписка снова на IP; журнал и бот скажут «DNS домена … изменился» и
  назовут устройства, которым выдать ключи заново. «Убрать домен» и смена домена тоже их называют. Оставить ключи
  на IP: «Настройки › Шлюз» → «Адрес для клиентов» → «Сохранить» (адрес станет заданным вручную; вернуть домен —
  «Определить сам»), `kaskadctl gw host <IP>` или SSH-меню 17 → 4. Адрес, заданный вручную, не меняется.
- Ссылки страниц и подписок пользователей (/p/) — на домене, пока у панели действует сертификат домена, иначе на IP.
  Задали домен (в панели, мастере или `kaskadctl site domain`), а на сервере уже лежит действующий сертификат
  Let’s Encrypt этого домена и DNS ведёт сюда, — сертификат берётся сразу, без нового выпуска, и панель со ссылками
  переходит на домен. Так бывает после «Убрать домен» и того же домена снова. Ответ скажет, что ссылки пользователей
  теперь на домене и у скольких они есть: старые ссылки на IP открываются, пока у IP есть свой сертификат, а в
  приложениях подписку лучше добавить заново.
- Самоподписанный сертификат на порту ссылок теперь виден. Если ссылкам подписок и страниц достаётся самоподписанный
  сертификат (нет ни сертификата домена, ни сертификата для IP), приложения подписки ему не доверяют и подписку не
  обновляют, а страница открывается с предупреждением. Об этом говорят «Обзор», `kaskadctl panel status` и
  `site status`, шапка SSH-меню и бот (экран «Домен»), и сразу — что сделать: `kaskadctl ipcert issue` — сертификат
  Let’s Encrypt на IP (нужен открытый снаружи TCP 80; старые ссылки снова заработают) или, если на сервере лежит
  действующий сертификат домена, `kaskadctl site cert-installed` (ссылки перейдут на домен, подписку в приложениях нужно
  добавить заново).
- Сертификат для IP: продление и причина. Предупреждение «Сертификат для IP-адреса кончается через … ч» вместо
  «продление не идёт» называет причину: таймер kaskad-ipcert.timer выключен (включит `kaskadctl ipcert issue`),
  продление ни разу не запускалось, Let’s Encrypt не достучался до порта 80 или порт 80 занят (что открыть или
  освободить), а после неудачной попытки — её собственный текст. После обновления таймер продления ставится сам, если
  его нет, а сертификат для IP есть и нужен; выключенный вами таймер остаётся выключенным. Панель не открыта из
  интернета — сертификат для IP не нужен, и тревоги о нём больше нет.
- Порт 80 после сертификата для IP свободен сразу. Раньше сразу после `kaskadctl ipcert issue` новый выпуск
  сертификата для IP или сертификата домена (`kaskadctl site cert issue`) мог получить отказ «Порт 80/tcp занят другой
  программой», хотя порт 80 никто не слушал: после проверки Let’s Encrypt порт оставался занятым ещё около минуты.
- Маскировку VLESS Reality под сайты ВК больше не выбрать. «Защита от сканеров» goInstaller закрывает узлу связь с
  сетями ВК, и Reality с такой маской перестаёт работать. Новый выбор сайта ВК — отказ с причиной и тем, что выбрать
  вместо: другой сайт из списка или «Подобрать автоматически» (окно «Маскировка VLESS», мастер, меню SSH,
  `kaskadctl gw vless mask`, MCP `vless_mask`). В списках сайтов и в «Подобрать автоматически» сайтов ВК нет.
- Работающий VLESS Reality с маской ВК сам не переключается: обновление и `kaskadctl gw apply` маску не трогают, при
  обновлении в журнал пишется одна строка. Предупреждение «Сайт маскировки … — из группы ВК» видно в карточке VLESS в
  панели, в `kaskadctl gw vless show` и `gw inbound list`, в меню SSH, в боте и в MCP `vless_show`. Сменить —
  «Маскировка…» в карточке VLESS или `kaskadctl gw vless mask <сайт>`; где панель и мастер предлагали «Оставить
  Reality» или «Подтвердить Reality», теперь — «Сменить сайт маскировки…». После смены ссылки VLESS устройствам нужно
  выдать заново. Копия настроек (.kbk) переносит маску как есть, с тем же предупреждением.
- TLS 1.2 по умолчанию у новых SSTP и OpenConnect: «Версии TLS» — «только 1.2» (рекомендуем: работает стабильнее,
  фильтры режут реже). У уже стоящих версии не меняются. «1.2 и 1.3» и «только 1.3» выбираются, как прежде:
  «Протоколы» → у протокола «Настройки» → «Версии TLS».
- HTTP/2 у нового VLESS TLS: ALPN h2 и http/1.1 в ссылках и на сервере, сайт и панель на домене отвечают и по HTTP/2.
  VLESS, который переходит с Reality на TLS, тоже получает HTTP/2 — ссылки при этом переходе всё равно выдаются заново.
  У уже стоящего VLESS TLS — http/1.1, как было. ALPN видно в `kaskadctl gw vless show` и в «Подробнее» карточки VLESS.
  Версии TLS у VLESS — «1.2 и 1.3» или «только 1.3»: подключения VLESS идут только по TLS 1.3 (так устроен Vision).
- Своя сеть протокола: «Протоколы» → у протокола «Настройки» → «Сеть» — «Прежняя», «Случайная свободная» или «Своя»
  (третье число сети /24 внутри сети шлюза). Сеть, занятую другим протоколом, DNS шлюза, сетями сервера или адресом
  ключа выхода, не выбрать. Устройства сохраняют свой номер в новой сети; устройства WireGuard и AmneziaWG получают
  метку «ждёт настроек» — им настройки нужно выдать заново, остальные протоколы переподключаются сами. Из SSH — меню
  17 → 1 → протокол → «Сменить сеть» или `kaskadctl gw inbound set <вид> --net <сеть>|random|default`; что сейчас —
  `kaskadctl gw inbound show <вид>`. Протокол, впервые поставленный на 3.3.7.18, сразу получает случайную свободную
  сеть /24; у поставленных раньше сеть прежняя (L2TP, PPTP и SSTP делят одну сеть). Копия настроек переносит свои сети;
  перед откатом на 3.3.7.17 — шаг из «Как откатить».
- Новый текст галочки ⚠РФ: «Обязуюсь не посещать экстремистские и террористические сайты, в том числе сайты компании
  Meta» вместо «Скрипт не используется на территории РФ» — в панели, мастере, меню SSH, боте и MCP. Что галочка
  разрешает, не изменилось; данное раньше согласие остаётся в силе.
- Ответ панели — до перезапуска xray. Пользователи и устройства (добавить, удалить, доступ к протоколам, маршрут,
  пауза), группы, шаблоны, выходы и их подписки, схема, правила и переключатели протокола (SOCKS5 UDP и другие) сначала
  отвечают, а xray шлюза перезапускается сразу после ответа. Раньше, если панель открыта через домен на 443 (VLESS TLS
  перед сайтом), перезапуск обрывал ответ: панель писала «Нет связи с панелью», хотя изменение прошло, и устройство
  добавляли ещё раз. На стенде при создании пользователя с устройством устройство теперь одно. Повтор того же запроса
  «Добавить устройство» или «Добавить пользователя» сервер второй раз не выполняет — отвечает ответом первого, мастер
  на повторе возвращает уже созданное устройство. Не удался перезапуск после ответа — об этом говорят «Обзор», шапка
  SSH-меню, `kaskadctl gw status` и бот, пока xray не примет настройки (сборщик повторит сам; сразу —
  `kaskadctl gw apply`). Исключение — изменения, после которых строка пула ведёт к другому выходу: удаление ключа, за
  которым в пуле есть другие ключи (их номера сдвигаются), замена пула подпиской, перенос ключа между российской и
  зарубежной группами, удаление группы вместе с её ключами, новый ключ, пока не прошёл перезапуск после прошлого
  изменения, и изменение российских ключей, чьи туннели ждут применения. Тогда xray перезапускается в запросе, чтобы
  трафик не ушёл в другой выход; связь с панелью на миг рвётся, и панель сама проверяет свежий список: если удаление,
  перенос или добавление ключа прошло, она так и пишет («Изменение применилось…»), а не просит повторить.
- Устройство TrustTunnel — без перезапуска xray. Добавить или удалить устройство TrustTunnel, включить или снять у него
  TrustTunnel — xray шлюза берёт изменение на ходу, перезапускается только сервер TrustTunnel; у снятого устройства
  открытые соединения рвутся сразу. Если оборвать их не удалось (на сервере нет `ss` или ядро этого не умеет), xray
  перезапускается, как раньше, но после ответа панели. Перевод устройства TrustTunnel в «блок» по-прежнему
  перезапускает xray.
- Ключ `tt://` на компьютере: «Выходы» → «Ключи и подписки» больше не отбраковывает ключ по началу («Не узнали
  формат», «Добавить» не нажать). Ключи `tt://`, Hysteria2, Shadowsocks, Trojan, VMess и конфиг TOML TrustTunnel
  уходят на проверку сервера: годится ли ключ, говорит сервер — своей причиной. Текст, в котором сервер нашёл ссылку
  подписки (отдельной строкой или в строке с подписью: «Ссылка подписки: https://…»), добавляется как эта ссылка; две
  ссылки или ссылка рядом с ключом — «Вставьте одну ссылку подписки».
- «Очистить» в событиях: в «Обзоре» — у карточки «События» (рядом с «Все события») и в части «События». Показанные
  события уходят из списка во всех вкладках и на всех устройствах, новые появляются, как придут. Идущая авария (сервер
  без связи или не достаёт до российских адресов) остаётся в списке до её конца. События сервера и журнал не удаляются,
  бот работает как прежде. Из SSH — `kaskadctl gw events clear`.
- Имя группы выходов — сразу: «Выходы › Группы» → «⋯» → «Переименовать» — новое имя в шапке карточки сразу, без
  «Сохранить» (раньше там оставалось старое до сохранения состава); несохранённые правки остаются на месте. То же во
  «Внутренних группах».

*In English.* **3.3.7.18 — keys, the subscription and links by the site’s domain, a warning about a self-signed certificate of the links, renewal of the certificate for the IP, VLESS Reality masking without VK sites, TLS 1.2 and HTTP/2 for new SSTP, OpenConnect and VLESS TLS, an own network of a protocol, panel fixes**

- Keys by the site’s domain. When the client address was found by itself, the site’s domain has one A record — this
  IP, no AAAA record, the domain is not behind Cloudflare, DNS was checked less than 48 h ago and the domain’s
  certificate is valid, the keys, QR codes and the subscription of WireGuard, AmneziaWG, OpenVPN, L2TP, PPTP, SOCKS5
  and VLESS Reality carry the domain. IKEv2 and the protocols on a self-signed certificate (SSTP, OpenConnect,
  Hysteria2) stay on the IP: their certificate is issued for the IP. Keys given earlier with the IP work as they did.
  What goes on the domain and what on the IP — `kaskadctl site status`.
- When the keys stay on the IP. Any condition not met (several A records, an AAAA record, the domain behind
  Cloudflare, the certificate expired, DNS not checked for long) — the keys are on the IP, as in 3.3.7.16. The DNS of
  the domain is checked once a day, at 04:40; at once — `kaskadctl site dns`. After the update the keys may stay on
  the IP until that check. The domain moved to another server or behind Cloudflare — new keys and the subscription
  are on the IP again; the journal and the bot say "The DNS of … changed" and name the devices to give the keys to
  again. "Remove domain" and a change of the domain name them too. To keep the keys on the IP: "Settings › Gateway" →
  "Client address" → "Save" (the address becomes set manually; "Detect automatically" brings the domain back),
  `kaskadctl gw host <IP>` or the SSH menu 17 → 4. An address set manually does not change.
- Users’ page and subscription links (/p/) are on the domain while the panel has a valid certificate of the domain,
  otherwise on the IP. When a domain is set (in the panel, the wizard or `kaskadctl site domain`) and a valid
  Let’s Encrypt certificate of this domain is already on the server and DNS leads here, the certificate is taken at
  once, with no new issue, and the panel with the links moves to the domain. That happens after "Remove domain" and the
  same domain again. The reply says that the users’ links are now on the domain and how many users have them: old
  links on the IP open while the IP has its own certificate, and in the apps the subscription had better be added
  again.
- A self-signed certificate on the port of the links is now visible. When subscription and page links get a
  self-signed certificate (neither a certificate of the domain nor one for the IP), subscription apps do not trust it
  and do not update the subscription, and the page opens with a warning. "Overview", `kaskadctl panel status` and
  `site status`, the head of the SSH menu and the bot (the "Domain" screen) say so, with what to do:
  `kaskadctl ipcert issue` — a Let’s Encrypt certificate for the IP (TCP 80 must be open from outside; the old links
  work again) or, when a valid certificate of the domain is on the server, `kaskadctl site cert-installed` (the links
  move to the domain, the subscription has to be added again in the apps).
- The certificate for the IP: renewal and the reason. The warning "The IP address certificate expires in … h" now
  names the reason instead of "it is not being renewed": the timer kaskad-ipcert.timer is off
  (`kaskadctl ipcert issue` switches it on), no renewal was ever tried, Let’s Encrypt could not reach port 80 or port 80
  is taken (what to open or free), and after a failed try — its own text. After the update the renewal timer is set
  up by itself when it is missing while the certificate for the IP is there and needed; a timer you switched off stays
  off. The panel not open from the internet — the certificate for the IP is not needed, and there is no alarm about it
  any more.
- Port 80 after the certificate for the IP is free at once. Before, right after `kaskadctl ipcert issue` a new issue
  of a certificate for the IP or of the domain’s certificate (`kaskadctl site cert issue`) could be refused with "Port
  80/tcp is taken by another program" while nobody listened on port 80: after the check of Let’s Encrypt the port
  stayed taken for about a minute.
- VLESS Reality masking as VK sites can no longer be chosen. goInstaller’s "Scanner protection" cuts the node off from
  VK networks, and Reality with such a masking site stops working. A new choice of a VK site is refused with the reason
  and what to choose instead: another site of the list or "Pick automatically" (the "VLESS masking" window, the wizard,
  the SSH menu, `kaskadctl gw vless mask`, MCP `vless_mask`). The lists of sites and "Pick automatically" have no VK
  sites.
- A working VLESS Reality with a VK masking site is not switched by itself: the update and `kaskadctl gw apply` leave
  the masking site as it is, the update writes one line to the journal. The warning "The masking site … belongs to the
  VK group" shows on the VLESS card in the panel, in `kaskadctl gw vless show` and `gw inbound list`, in the SSH menu,
  in the bot and in MCP `vless_show`. To change it — "Masking…" on the VLESS card or `kaskadctl gw vless mask <site>`;
  where the panel and the wizard offered "Keep Reality" or "Confirm Reality", there is now "Change the masking site…".
  After the change the devices need their VLESS links again. A copy of the settings (.kbk) carries the masking site as
  it is, with the same warning.
- TLS 1.2 by default for new SSTP and OpenConnect: "TLS versions" — "1.2 only" (recommended: more stable; filtered
  less often). Installed ones keep their versions. "1.2 and 1.3" and "1.3 only" are chosen as before: "Protocols" →
  "Settings" of a protocol → "TLS versions".
- HTTP/2 for a new VLESS TLS: ALPN h2 and http/1.1 in the links and on the server, the site and the panel on the domain
  answer over HTTP/2 too. VLESS switching from Reality to TLS gets HTTP/2 as well — the links are given again at that
  switch anyway. An installed VLESS TLS keeps http/1.1, as before. ALPN shows in `kaskadctl gw vless show` and in
  "Details" of the VLESS card. TLS versions of VLESS are "1.2 and 1.3" or "1.3 only": VLESS connections use TLS 1.3
  only (this is how Vision works).
- An own network of a protocol: "Protocols" → "Settings" of a protocol → "Network" — "Previous", "Random free" or
  "Your own" (the third number of a /24 network inside the gateway network). A network taken by another protocol, the
  gateway DNS, the server’s networks or the address of an exit key cannot be chosen. Devices keep their number in the
  new network; WireGuard and AmneziaWG devices get the mark "waits for settings" and need their settings again, the
  other protocols reconnect by themselves. From SSH — the menu 17 → 1 → a protocol → "Change network" or
  `kaskadctl gw inbound set <kind> --net <network>|random|default`; what it is now — `kaskadctl gw inbound show <kind>`.
  A protocol installed for the first time on 3.3.7.18 gets a random free /24 network at once; installed earlier ones
  keep theirs (L2TP, PPTP and SSTP share one network). A copy of the settings carries the own networks; before a
  rollback to 3.3.7.17 — the step of "How to roll back".
- A new text of the ⚠РФ tick: "I undertake not to visit extremist and terrorist sites, including the sites of the Meta
  company" instead of "The script is not used in the Russian Federation" — in the panel, the wizard, the SSH menu, the
  bot and MCP. What the tick allows has not changed; a consent given earlier stays valid.
- The panel answers before xray restarts. Users and devices (add, delete, access to protocols, route, pause), groups,
  templates, exits and their subscriptions, the scheme, the rules and the switches of a protocol (SOCKS5 UDP and
  others) answer first, and the gateway xray restarts right after the answer. Before, when the panel is open by the
  domain on 443 (VLESS TLS in front of the site), the restart cut the answer: the panel said "No connection to the
  panel" while the change went through, and the device was added once more. On the test stand creating a user with a
  device now gives one device. A repeat of the same request "Add device" or "Add user" is not run by the server a
  second time — it answers with the reply of the first one, and the wizard on a repeat returns the device already
  made. A restart after the answer that failed is said by "Overview", the head of the SSH menu,
  `kaskadctl gw status` and the bot until xray takes the settings (the collector retries by itself; at once —
  `kaskadctl gw apply`). The exception is a change after which a line of the pool leads to another exit: deleting an
  exit key with other keys after it in the pool (their numbers shift), replacing the pool by a subscription, moving a
  key between a Russian and a foreign group, deleting a group with its keys, a new key while the restart of the
  previous change has not come yet, and a change of the Russian keys whose tunnels wait to be applied. Then xray
  restarts inside the request so that no traffic goes to another exit; the connection to the panel drops for a moment,
  and the panel checks the fresh list itself: when deleting, moving or adding the key went through, it says so ("The
  change was applied…") instead of asking to try again.
- A TrustTunnel device without a restart of xray. Adding or deleting a TrustTunnel device, switching TrustTunnel on or
  off for it — the gateway xray takes the change on the fly, only the TrustTunnel server restarts; the open
  connections of a device taken off go at once. When they could not be cut (no `ss` on the server or the kernel
  cannot do it), xray restarts as before, but after the panel’s answer. Moving a TrustTunnel device to "block" still
  restarts xray.
- A `tt://` key on a computer: "Exits" → "Keys and subscriptions" no longer refuses a key by its beginning ("Format not
  recognised", "Add" off). `tt://` keys, Hysteria2, Shadowsocks, Trojan, VMess and the TOML config of TrustTunnel go
  to the server’s check: whether the key fits, the server says — with its own reason. A text in which the server found
  a subscription link (on a line of its own or in a line with words: "Subscription link: https://…") is added as that
  link; two links or a link next to a key — "Paste one subscription link".
- "Clear" in the events: in "Overview" — on the "Events" card (next to "All events") and in the "Events" part. The
  shown events leave the list in all tabs and on all devices, new ones appear as they come. An outage going on (the
  server offline or not reaching Russian addresses) stays in the list until it ends. The server’s events and the
  journal are not deleted, the bot works as before. From SSH — `kaskadctl gw events clear`.
- An exit group’s name at once: "Exits › Groups" → "⋯" → "Rename" — the new name in the head of the card at once,
  without "Save" (the old one stayed there until the members were saved); unsaved edits stay in place. The same in
  "Domestic groups".

**3.3.7.17 — исправление: в ключах и подписке — домен сервера, а не IP**

- Если адрес для клиентов определился сам и это IP, на который указывает домен сайта с действующим сертификатом, ключи, QR и подписка теперь отдают домен. Адрес, заданный вручную (`kaskadctl gw host`), не меняется. В 3.3.7.18 правило доделано (выше): домен доходит до самих ключей, а там, где нужен IP узла (выдача по нескольким IP, свои адреса узла, сертификат для IP), снова IP, а не домен.

*In English.* **3.3.7.17 — fix: the keys and the subscription carry the server’s domain, not the IP**

- When the address for clients was found by itself and it is an IP the site’s domain with a valid certificate points to, the keys, QR codes and the subscription now give the domain. An address set by hand (`kaskadctl gw host`) stays. In 3.3.7.18 the rule is finished (above): the domain reaches the keys themselves, and where the node’s IP is needed (the hand-out over several IPs, the node’s own addresses, the certificate for the IP) it is the IP again, not the domain.

**3.3.7.16 — IPv6 для устройств, TrustTunnel (вход и выход) и общий порт 443, группы пользователей и шаблоны, выдача по нескольким IP, «Группы» и «Все выходы» в мс и Мбит/с, «мимо выходов» только с согласием**

- IPv6 для устройств: «Настройки › Шлюз» → «IPv6 для устройств» → «Настроить…» (по умолчанию выключено). Устройства
  WireGuard, AmneziaWG, OpenVPN, OpenConnect и IKEv2 получают адрес IPv6 внутри туннеля — открываются и сайты только с
  IPv6. IPv6 идёт тем же путём, что IPv4: напрямую — с IPv6 сервера, через выход — только когда проба IPv6 через этот
  выход прошла. Где у пути IPv6 нет (выход без IPv6, ключи AmneziaWG, группа «по соединениям»), он закрыт: устройство
  сразу берёт IPv4, утечки нет. До «Применить» — «Что изменится»; OpenVPN перезапустится один раз, при первом
  включении. Устройствам WireGuard, AmneziaWG и OpenVPN желательно выдать настройки заново (метка «ждёт настроек»
  пунктиром, «для IPv6»): прежние работают по IPv4. L2TP, PPTP и SSTP IPv6 не получают. Командная строка —
  `kaskadctl gw v6 show` и `gw v6 off --yes`, MCP — `gateway_v6_show` и `gateway_v6_off`; включают в панели.
- Утечка IPv6 у OpenConnect и IKEv2 закрыта всегда, и при выключенном «IPv6 для устройств»: оба протокола дают
  устройству адрес IPv6 и забирают весь его IPv6 в туннель, а сервер этот IPv6 никуда не пересылает — собственный IPv6
  устройства (от его провайдера) больше не идёт мимо сервера. Устройствам достаточно переподключиться. У L2TP, PPTP и
  SSTP в карточке протокола и при выдаче — «Собственный IPv6 устройства идёт мимо сервера — отключите IPv6 на
  устройстве или выберите WireGuard». На сервере с выключенным IPv6 защиты нет — выдача OpenConnect и IKEv2 так и пишет.
- Новый протокол TrustTunnel (от AdGuard): «Протоколы» → TrustTunnel → «Установить». TLS поверх TCP на своём порту, с
  «HTTP/3» (включён по умолчанию) — вторая ссылка по UDP на том же номере. Устройству — ссылка `tt://` и QR,
  компьютеру — ещё файл `.toml` для консольной программы; в подписку TrustTunnel не входит: ссылку дают «Выдать
  настройки» в панели и страница пользователя `/p/`. В окне «Как подключить…» — TrustTunnel (Android, iPhone, Mac; у
  iPhone и Mac — «Нет в App Store России — нужен Apple ID другой страны»), TrustTunnel CLI (Windows, Linux, Mac) и
  FreeTunnel («Сторонняя программа (не AdGuard)…»). Сертификат — копия сертификата домена, без домена —
  самоподписанный, он в самой ссылке. Маршруты устройств, правила и выходы — как у SOCKS5. Программу сервера Kaskad
  скачивает при установке и проверяет её подпись; серверы x86_64 и aarch64. Командная строка —
  `kaskadctl gw inbound install tt` и `gw tt show`, MCP — `gateway_tt_show`.
- Вход TrustTunnel без устройств не запускается и поломкой не считается. Пока у него нет ни одного устройства,
  служба стоит, а в «Протоколах» панели, на «Схеме», в меню SSH, в `kaskadctl gw inbound list`, `gw status` и
  `gw tt show` — «ждёт первого устройства», в боте — «⏳ ждёт первого устройства»; «Обзор» и `kaskadctl gw check`
  проблемы не показывают. Первое устройство запускает службу, отзыв последнего снова её останавливает, и после
  перезагрузки она не стартует. Вход с устройствами не поднялся — «НЕ работает», как у других протоколов; служба,
  которая падает при каждом запуске, перезапускается не больше 10 раз в минуту.
- Выход TrustTunnel: ключ `tt://` или конфиг TOML клиента TrustTunnel — вставкой в «Выходы» → «Добавить ключ», в
  `kaskadctl gw exit-add` или в MCP `exit_add` (TOML превращается в `tt://`; из подписки выходов берутся только ключи
  `tt://`). На каждый ключ на сервере работает своя программа-клиент, а в группах, балансировке и проверках такой
  выход — как VLESS. До 8 выходов TrustTunnel на сервер.
- Общий порт 443: «Настройки › Домен и сайт» → «Общий порт 443» — несколько протоколов на одном TCP 443, разбор по
  имени сервера: имя домена — к VLESS TLS и сайту за ним, как сейчас, имя TrustTunnel — к TrustTunnel, остальное — к
  прежнему хозяину 443 (VLESS TLS или Reality). UDP 443 остаётся у Hysteria2. Включается только в панели, после окна
  «Включить общий порт 443?»; выданные ссылки не меняются. Потом в настройках TrustTunnel — «TrustTunnel на 443»
  (устройства TrustTunnel получат метку «ждёт настроек» — выдайте им настройки заново). Если 443 держит сам сайт —
  отказ словами; упавший разборщик сторож перезапускает в течение минуты. Перед откатом версии —
  `kaskadctl site shared443 off`, затем `kaskadctl gw tt-down`; состояние — `kaskadctl site shared443 status`, MCP —
  `site_shared443_status` и `site_shared443_off`.
- Группы пользователей: «Пользователи и устройства» → «Группы» → «Список групп». У группы — свой путь трафика («Куда»:
  «Через выходы», «Напрямую» или «Блок», «Если выходы недоступны», «Российские сайты») и подписка из шаблона; у
  пользователя в маршруте — «как у группы», у имени — метка группы. Пользователь — не больше чем в одной группе, своё у
  пользователя и устройства сильнее; до 50 групп. «Путь и подписка» группы — карта пути по устройствам участников.
  Пропал шаблон или группа из пути — «Куда» становится блоком, бот присылает «⛔ Путь трафика сломан» (выключается в
  «Уведомлениях»). Просмотр из командной строки — `kaskadctl gw ugroup list` и `gw ugroup show`, MCP — `ugroups_list`.
- Шаблоны: «Пользователи и устройства» → «Группы» → «Шаблоны». Шаблон хранит разделы «Путь трафика» и (или) «Подписка»
  и выдаётся группе, пользователю или устройству связью: правка шаблона доходит до всех, кому он выдан, «Отвязать»
  оставляет значения своими. Встроенные — «Всё через выходы», «Россия напрямую», «Подписка: VLESS, затем AmneziaWG» —
  выдаются копией. В окне «Выдать шаблон «…»» — «Кому выдать», «Что изменится» по устройствам и «Выдать доступ к
  протоколам (один раз)». Подписка шаблона — «Название подписки» и «Строки по порядку» (до 12); у пользователя её
  правят в окне «Как подключить…». Везде видно, откуда значение: «своё», «из шаблона «…»», «через группу «…»», «как по
  умолчанию». Командная строка — `kaskadctl gw template list | show | issue | unlink` и `gw cfg show`, MCP —
  `templates_list`, `template_show`, `template_issue`, `template_unlink`, `cfg_show`.
- Выдача по нескольким IP («Настройки › Сервер › Адреса»): у IPv4, как у IPv6, — «Принимать и выдавать», «Только
  принимать» и «Не принимать», у адресов — постоянные номера, строка «Выдача». «Как раздавать»: «Один адрес», «Микс по
  пользователям» (по умолчанию: каждому пользователю — свой адрес из выдаваемых, его файлы и подписка — на нём) или
  «Все списком». После обновления остальные IPv4 — «Только принимать»: никто не переезжает. Адрес закрепляется у
  устройства, пользователя и группы («Адрес» → «Закрепить адрес», там же «Строки IPv6»); строка подписки — протокол и
  адрес: «Как выдача пользователя», «Адрес для клиентов», «Адрес N», «Все адреса», «IPv6», протокол можно повторить с
  другим адресом. Строки IPv6 — у любого протокола подписки. Файлы и QR — на адресе пользователя; разошлись — «адрес
  в настройках сменился — выдайте заново». VLESS TLS, SSTP, IKEv2, а Hysteria2 и OpenConnect с доменом — всегда на
  адресе для клиентов. Бот — «📍 Закреплённый адрес не выдаётся». Командная строка — `kaskadctl gw addresses role`,
  `give`, `pin`, `v6` и команды блока «Выход» — `direct`, `out`, `spread`, `reset`; MCP — `gateway_addresses_role`,
  `gateway_addresses_give`, `gateway_addresses_pin`, `gateway_addresses_v6`, `gateway_direct`, `gateway_out`,
  `gateway_spread`, `gateway_addresses_reset`, `sub_recipe_set`.
- Сторож «замолчал»: когда подключения принимают хотя бы два адреса одного семейства, Kaskad считает соединения по
  адресам. Адрес, на котором трафик пропал в то время суток, когда он обычно занят (20 мин тишины, на адресе не меньше
  2 устройств, учёт не меньше 7 дней), убирается из выдачи (подписки возьмут другой адрес при обновлении) — в ленте
  событий и в боте «Замолчал …». Адрес для клиентов и последний выдаваемый IPv6 сторож не убирает. Включён по
  умолчанию; вернуть адрес — `kaskadctl gw addresses back <IP>` (MCP `gateway_addresses_back`); чтобы сторож не
  убирал адреса из выдачи, а только сообщал, — `kaskadctl gw addresses give --drop-dark off`. И смена адреса подписки
  раз в N дней (от 1 до 90): `kaskadctl gw addresses give --rotate N` (`off` — выключить), в MCP — поле `rotate`:
  подписки сами берут новый адрес, файлы и QR не меняются.
- «Выходы › Группы» — в единицах: отклик в мс, мелко «обычно … мс», если сейчас хуже обычного больше чем на 20%; у
  способа «По скорости» — приём и отдача, «↓ … · ↑ … Мбит/с». Тест скорости меряет теперь и отдачу, в том же бюджете
  трафика (плановый — не больше четверти загрузки). Выход без замера до первого теста считается средним по измеренным
  («ждёт теста скорости»); без замеров совсем — «скорость ещё не измерялась — до теста поровну», а при выключенном
  тесте — ещё «Включить тест скорости». Строки уровня — всегда по рядам Р1 → Р2 → Р3; экран сам обновляется раз в
  10 с, строки плавно переезжают, раскрытое и фокус остаются, во время правки — «Порядок обновился · показать». Снятые
  сторожем — «Сняты сторожем · N» с причиной и временем и кнопкой «Вернуть».
- «Измерить скорость всех» — у уровня со способом «По скорости», когда замеров нет или они устарели: сервер меряет
  выходы по очереди, по одному. В строках — «в очереди · N», «меряю… ↓ … Мбит/с» живой цифрой, итог или «не удалось —
  …», сверху — «Измерено N из M» и «Остановить». Можно уйти со страницы — замеры идут на сервере; во время замера строки
  обновляются раз в 2 с. Сверх дневного бюджета тестов — предупреждение и «Измерить всё равно». Командная строка —
  `kaskadctl gw speedtest-all <группа>`, `gw speedtest-status` и `gw speedtest-stop`, MCP — `speedtest_all`,
  `speedtest_status`, `speedtest_stop`.
- «Выходы › Все выходы»: столбцы «Выход · Адрес · IP · Состояние · Тип · Группа · Отклик · Активность». Адрес —
  своим столбцом, из имени он убран (автоимя AmneziaWG — без адреса, имя, заданное вами, — как есть); «IP» — IPv4 или
  IPv6 по адресу выхода, у имени-домена — по тому, куда оно указывает, иначе «имя». Над таблицей рядом с «Все ·
  Работают · С проблемой» — «IPv4» и «IPv6» с числами (ничего не выбрано — видны все); выбор помнится в этом
  браузере. На телефоне адрес и IP — второй строкой под именем.
- Командная строка: маршрут мимо выходов — только с согласием. `kaskadctl gw user route … direct`,
  `gw device route … direct`, `--fail direct` и `inherit`, который ведёт мимо выходов, теперь без `--direct-ok`
  отказывают с кодом 3: команда показывает, какие устройства пойдут мимо выходов, и ничего не записывает. То же при
  создании: `gw user add … --route direct` и `gw device add … --route direct` (или `--fail direct`) — только с
  `--direct-ok`. В MCP — параметр `direct_ok=true` у `user_route`, `device_route`, `user_add`, `device_add`; в панели
  спрашивает окно «Пускать напрямую?». Скрипты, которые так пишут маршрут, — добавьте `--direct-ok`.
- Согласие нужно и для пользователя без устройств. `gw user route … direct` (и `--fail direct`, и `inherit`) для
  пользователя, у которого нет устройств или у каждого свой маршрут, тоже без `--direct-ok` отказывает с кодом 3 —
  его новые устройства без своего маршрута пошли бы мимо выходов. То же для группы пользователей: путь «напрямую» или
  участники без устройств в группе с таким путём — только с согласием. И для шаблона: сохранение или выдача шаблона с
  таким путём пользователю без устройств — тоже только с согласием; «Что изменится» и `gw template issue` без `--yes`
  сразу называют таких пользователей.
- Маршрут узла по умолчанию мимо выходов — тоже только с согласием: `gw route direct` и `--fail direct` — с
  `--direct-ok`, в MCP `default_route_set` — `direct_ok=true`, в панели и на «Схеме» спрашивает окно «Пускать
  напрямую?» (раньше «Схема» только предупреждала). Мастер установки не спрашивает: выбор «Напрямую» на его экране —
  и есть согласие (только пока мастер открыт: `kaskadctl setup step route` после его конца отказывает).
- Группа выходов с «Если все выходы недоступны» → «С сервера напрямую» — тоже только с согласием. Маршрут в такую
  группу, перенос выхода в неё (`gw exit-move`) и удаление группы с переводом пользователей «напрямую» или в такую
  группу (`gw group-del`) без `--direct-ok` отказывают с кодом 3 и называют, кто пойдёт мимо выходов; в MCP —
  `direct_ok=true` у `exit_move`, `exit_move_role`, `group_delete`. В панели сохранение такой группы, перенос и
  удаление спрашивают окно «Пускать напрямую?», а полоса «Что изменится» называет их ещё до «Сохранить».
- Меню SSH спрашивает согласие цифрами. Маршрут пользователя или устройства «напрямую»: меню показывает, кто пойдёт
  мимо выходов, и спрашивает «1) Да, пускать напрямую 2) Нет»; «Нет» — не ошибка: «Маршрут «…» не изменён». Маршрут
  узла по умолчанию — так же: «1) Да, мимо выходов 2) Нет, не менять».
- VLESS-выходы больше не снимаются, когда observatory шлюза замолкает (после перезапуска xray, при частоте «Редко»,
  «Лениво» или «Свой интервал»): после 40 с без новых проверок выход проверяет своя проба через тот же выход.
  Отвечает — выход работает и не помечается «нестабилен»; не отвечает минуту — снимается сразу (не позже чем через
  70 с при любой частоте). xray, который падает после каждого запуска, снимает свои выходы примерно за минуту.

*In English.* **3.3.7.16 — IPv6 for devices, TrustTunnel (inbound and exit) and the shared port 443, user groups and templates, hand-out over several IPs, "Groups" and "All exits" in ms and Mbps, "past the exits" only with consent**

- IPv6 for devices: "Settings › Gateway" → "IPv6 for devices" → "Set up…" (off by default). Devices of WireGuard,
  AmneziaWG, OpenVPN, OpenConnect and IKEv2 get an IPv6 address inside the tunnel — sites with IPv6 only open too.
  IPv6 takes the same path as IPv4: direct — from the server’s IPv6, through an exit — only once an IPv6 probe through
  that exit has passed. Where a path has no IPv6 (an exit without IPv6, AmneziaWG keys, a group "per connection"), it
  is closed: the device takes IPv4 at once, nothing leaks. Before "Apply" — "What will change"; OpenVPN restarts once,
  at the first switch-on. WireGuard, AmneziaWG and OpenVPN devices had better get their settings again (the dashed
  mark "waits for settings", "for IPv6"): the old ones work over IPv4. L2TP, PPTP and SSTP get no IPv6. Command line —
  `kaskadctl gw v6 show` and `gw v6 off --yes`, MCP — `gateway_v6_show` and `gateway_v6_off`; it is turned on in the
  panel.
- The IPv6 leak of OpenConnect and IKEv2 is closed always, with "IPv6 for devices" off as well: both protocols give
  the device an IPv6 address and take all its IPv6 into the tunnel, and the server forwards none of it — the device’s
  own IPv6 (of its provider) no longer goes past the server. Reconnecting the devices is enough. L2TP, PPTP and SSTP
  say in the protocol card and on issue: "The device’s own IPv6 bypasses the server — turn IPv6 off on the device or
  use WireGuard". On a server with IPv6 disabled there is no protection — the issue of OpenConnect and IKEv2 says so.
- A new protocol, TrustTunnel (by AdGuard): "Protocols" → TrustTunnel → "Install". TLS over TCP on its own port; with
  "HTTP/3" (on by default) — a second link over UDP on the same number. A device gets a `tt://` link and a QR, a
  computer also a `.toml` file for the command-line program; TrustTunnel is not in the subscription: the link comes
  from "Issue settings" in the panel and from the user’s page `/p/`. The window "How to connect…" offers TrustTunnel
  (Android, iPhone, Mac; for iPhone and Mac — "Not in the Russian App Store — an Apple ID of another country is
  needed"), TrustTunnel CLI (Windows, Linux, Mac) and FreeTunnel ("Third-party app (not by AdGuard)…"). The
  certificate is a copy of the domain’s one, without a domain — self-signed, inside the link itself. Device routes,
  rules and exits — as with SOCKS5. Kaskad downloads the server program on install and checks its signature; x86_64
  and aarch64 servers. Command line — `kaskadctl gw inbound install tt` and `gw tt show`, MCP — `gateway_tt_show`.
- The TrustTunnel inbound without devices is not started and is not counted as a breakage. While it has no device,
  the service stays stopped, and "Protocols" of the panel, the "Diagram", the SSH menu, `kaskadctl gw inbound list`,
  `gw status` and `gw tt show` say "waiting for the first device", the bot — "⏳ waiting for the first device";
  "Overview" and `kaskadctl gw check` show no problem. The first device starts the service, revoking the last one
  stops it again, and it does not start after a reboot. An inbound with devices that did not come up is "NOT
  running", as with other protocols; a service that crashes on every start restarts at most 10 times a minute.
- A TrustTunnel exit: a `tt://` key or a TOML config of the TrustTunnel client — pasted into "Exits" → "Add key", into
  `kaskadctl gw exit-add` or MCP `exit_add` (TOML turns into `tt://`; an exits subscription gives `tt://` keys only).
  Each key runs its own client program on the server, and in groups, balancing and checks such an exit is like VLESS.
  Up to 8 TrustTunnel exits per server.
- The shared port 443: "Settings › Domain and site" → "Shared port 443" — several protocols on one TCP 443, sorted by
  the server name: the domain name — to VLESS TLS and the site behind it, as now, the TrustTunnel name — to
  TrustTunnel, the rest — to the previous owner of 443 (VLESS TLS or Reality). UDP 443 stays with Hysteria2. It is
  turned on in the panel only, after the window "Turn on shared port 443?"; links already given stay the same. Then the
  settings of TrustTunnel have "TrustTunnel on 443" (TrustTunnel devices get the mark "waits for settings" — issue
  their settings again). If the site itself holds 443 — a refusal in words; a router that went down is restarted by the
  watchdog within a minute. Before rolling back the version — `kaskadctl site shared443 off`, then
  `kaskadctl gw tt-down`; the state — `kaskadctl site shared443 status`, MCP — `site_shared443_status` and
  `site_shared443_off`.
- User groups: "Users & devices" → "Groups" → "Group list". A group has its own traffic path ("Where": "Through
  exits", "Direct" or "Block", "If exits are down", "Russian sites") and a subscription from a template; a user’s route
  says "same as group", the name has the mark of the group. A user is in one group at most, a user’s or a device’s own
  setting is stronger; up to 50 groups. "Path and subscription" of a group — the map of the path over the members’
  devices. A template or a group of the path is gone — "Where" becomes a block, the bot sends "⛔ The traffic path is
  broken" (turned off in "Notifications"). Viewing from the command line — `kaskadctl gw ugroup list` and
  `gw ugroup show`, MCP — `ugroups_list`.
- Templates: "Users & devices" → "Groups" → "Templates". A template keeps the sections "Traffic path" and/or
  "Subscription" and is given to a group, a user or a device as a link: an edit of the template reaches everyone it is
  given to, "Unlink" keeps the values as their own. The built-in ones — "All through exits", "Russian sites direct", "VLESS,
  then AmneziaWG" — are given as a copy. The window "Give the template “…”" has "Give to", "What will change" by
  device and "Give access to protocols (once)". The subscription of a template — "Subscription name" and "Lines in
  order" (up to 12); for a user it is edited in the window "How to connect…". Everywhere you see where a value comes
  from: "own", "from the template “…”", "through the group “…”", "as by default". Command line —
  `kaskadctl gw template list | show | issue | unlink` and `gw cfg show`, MCP — `templates_list`, `template_show`,
  `template_issue`, `template_unlink`, `cfg_show`.
- Hand-out over several IPs ("Settings › Server › Addresses"): IPv4, like IPv6, has "Accept and hand out", "Accept
  only" and "Don’t accept", the addresses have permanent numbers, the row "Hand-out". "How to hand out": "One
  address", "Mix by users" (the default: each user gets an own address of the handed-out ones, the user’s files and
  subscription are on it) or "All listed". After the update the other IPv4 are "Accept only": nobody moves. An address
  is pinned to a device, a user and a group ("Address" → "Pin an address", there also "IPv6 rows"); a line of the
  subscription is a protocol and an address: "As the user’s hand-out", "Client address", "Address N", "All
  addresses", "IPv6", a protocol can repeat with another address. IPv6 lines — for any protocol of the subscription.
  Files and QR — on the user’s address; if they differ — "the address in the settings changed — issue again". VLESS
  TLS, SSTP, IKEv2, and Hysteria2 and OpenConnect with a domain are always on the client address. The bot — "📍 A
  pinned address isn’t handed out". Command line — `kaskadctl gw addresses role`, `give`, `pin`, `v6` and the
  commands of the block "Exit" — `direct`, `out`, `spread`, `reset`; MCP — `gateway_addresses_role`,
  `gateway_addresses_give`, `gateway_addresses_pin`, `gateway_addresses_v6`, `gateway_direct`, `gateway_out`,
  `gateway_spread`, `gateway_addresses_reset`, `sub_recipe_set`.
- The watchdog "went silent": when at least two addresses of one family take connections, Kaskad counts the
  connections by address. An address whose traffic is gone at a time of day when it is usually busy (20 min of quiet,
  at least 2 devices on it, at least 7 days of counting) is taken out of the hand-out (subscriptions take another
  address on refresh) — the event feed and the bot say "Went silent: …". The client address and the last handed-out
  IPv6 are never taken out. On by default; to give an address again — `kaskadctl gw addresses back <IP>` (MCP
  `gateway_addresses_back`); for the watchdog only to report and not to take addresses out of the hand-out —
  `kaskadctl gw addresses give --drop-dark off`. And a change of the subscription address every N days (1 to 90):
  `kaskadctl gw addresses give --rotate N` (`off` turns it off), MCP — the field `rotate`: subscriptions take the new
  address themselves, files and QR stay.
- "Exits › Groups" in units: latency in ms, small "usually … ms" when it is now worse than usual by more than 20%;
  the method "By speed" — download and upload, "↓ … · ↑ … Mbps". The speed test now measures upload too, in the same
  traffic budget (a planned one uploads at most a quarter of its download). An exit without a measurement counts as
  the mean of the measured ones until its first test ("awaiting a speed test"); with no measurements at all — "speed
  not measured yet — equal shares until the test", and with the test off also "Turn on the speed test". The rows of a
  level are always in the order R1 → R2 → R3; the screen refreshes by itself every 10 s, rows move smoothly, what is
  open and the focus stay, during an edit — "Order updated · show". Taken out by the watchdog — "Taken out by checks ·
  N" with the reason and time and the button "Return".
- "Measure all speeds" — at a level with the method "By speed" when there are no measurements or they are old: the
  server measures the exits one by one. The rows show "queued · N", "measuring… ↓ … Mbps" live, the result or
  "failed — …", the top — "Measured N of M" and "Stop". You can leave the page — measuring runs on the server; while it
  runs the rows refresh every 2 s. Over the daily test budget — a warning and "Measure anyway". Command line —
  `kaskadctl gw speedtest-all <group>`, `gw speedtest-status` and `gw speedtest-stop`, MCP — `speedtest_all`,
  `speedtest_status`, `speedtest_stop`.
- "Exits › All exits": the columns "Exit · Address · IP · State · Type · Group · Latency · Activity". The address
  has its own column and is out of the name (an automatic AmneziaWG name — without the address, a name you gave — as
  is); "IP" — IPv4 or IPv6 by the exit’s address, for a name (domain) — by where it points, otherwise "name". Above
  the table next to "All · Working · With problems" — "IPv4" and "IPv6" with counts (nothing chosen — all are shown);
  the choice is remembered in this browser. On a phone the address and IP are a second line under the name.
- Command line: a route past the exits only with consent. `kaskadctl gw user route … direct`,
  `gw device route … direct`, `--fail direct` and an `inherit` that goes past the exits now refuse with code 3 without
  `--direct-ok`: the command lists the devices that would go past the exits and writes nothing. The same on creation:
  `gw user add … --route direct` and `gw device add … --route direct` (or `--fail direct`) need `--direct-ok`. MCP —
  `direct_ok=true` of `user_route`, `device_route`, `user_add`, `device_add`; the panel asks in the window "Go direct?".
  Scripts that write such routes — add `--direct-ok`.
- The consent is needed for a user without devices too. `gw user route … direct` (and `--fail direct`, and `inherit`)
  of a user with no devices, or with each on its own route, refuses with code 3 without `--direct-ok` too — the
  user's new devices without an own route would go past the exits. The same for a group of users: a path "direct", or
  members without devices in a group with such a path — only with consent. And for a template: saving or issuing a
  template with such a path to a user without devices — only with consent too; "What will change" and
  `gw template issue` without `--yes` name such users at once.
- The node's default route past the exits — only with consent as well: `gw route direct` and `--fail direct` need
  `--direct-ok`, MCP `default_route_set` — `direct_ok=true`, the panel and the "Diagram" ask in the window "Go
  direct?" (the "Diagram" only warned before). The setup wizard does not ask: choosing "Direct" on its screen is the
  consent (only while the wizard is open: `kaskadctl setup step route` after it refuses).
- An exit group with "If all exits are down" → "Directly from the server" — only with consent as well. A route into
  such a group, moving an exit into it (`gw exit-move`) and deleting a group with its users moved "direct" or into
  such a group (`gw group-del`) refuse with code 3 without `--direct-ok` and name who would go past the exits; MCP —
  `direct_ok=true` of `exit_move`, `exit_move_role`, `group_delete`. In the panel saving such a group, a move and a
  deletion ask in the window "Go direct?", and the strip "What will change" names them before "Save".
- The SSH menu asks for the consent with numbers. A user's or a device's route "direct": the menu shows who goes past
  the exits and asks "1) Yes, send it directly 2) No"; "No" is not an error: "The route of “…” is not changed". The
  node's default route — the same way: "1) Yes, past the exits 2) No, keep it".
- VLESS exits are no longer taken down when the gateway's observatory goes silent (after an xray restart, at "Rare",
  "Lazy" or "Custom interval"): after 40 s with no new checks the exit is checked by its own probe through the same
  exit. It answers — the exit works and is not marked "unstable"; no answer for a minute — taken down at once (within
  70 s at any frequency). An xray that crashes after every start takes its exits down in about a minute.

**3.3.7.15 — настройки протокола одним окном (порт, MTU, TLS), безопасное применение с откатом через 2 мин, «ждут новых настроек» у всех протоколов, сеть шлюза, «Адреса сервера» с IPv6, «Разложить заново»**

- «Протоколы» → у протокола «Настройки»: порт, «MTU клиента» (WireGuard и AmneziaWG) и «Версии TLS» (VLESS TLS, SSTP,
  OpenConnect) — в одном окне и одним применением. До «Применить» — «Что изменится»: что перезапустится, какие
  устройства не подключатся до новой выдачи настроек, кому их желательно выдать заново, предупреждения. После — «Вернуть
  прежние»: всё последнее применение одним действием; если возврат оборвёт другие подключения (перезапуск общей службы)
  или ваше собственное — сначала спросит. MTU — от 1280 до предела сервера (MTU его сетевой карты, но не
  больше 1400, минус 80 байт заголовков и S4), меняется на ходу, без перезапуска; выше предела — отказ словами. Версии
  TLS: «1.2 и 1.3», «только 1.3», «только 1.2» (у VLESS — первые две); у SSTP на «только 1.3» — предупреждение «Windows
  10 и MikroTik могут не подключиться». Ссылки и файлы устройств от версии TLS не меняются. Сменили порт, а за 10 мин
  после выдачи никто не подключился — строка протокола спросит «порт закрыт у хостера?».
- Безопасное применение. Вы открыли панель или SSH через протокол, который меняете (WireGuard, AmneziaWG, OpenVPN и
  другие, где устройство получает адрес в туннеле), — подтверждение предупредит: «Вы подключены через WireGuard: после
  применения связь может оборваться», а рядом будет «Скачать мои новые настройки». У VLESS, SOCKS5 и Hysteria2 сервер
  этого не видит, поэтому при смене порта или TLS — строка «Если вы открыли панель через VLESS, SOCKS5 или Hysteria2
  этого сервера, связь может оборваться» и кнопка «Применить с откатом через 2 мин». Пока сервер ждёт, над разделами
  панели — полоса с остатком времени, «Подтвердить» и «Вернуть прежние»; из SSH — `kaskadctl gw pending confirm`. Не
  подтвердили за 2 мин — настройки возвращаются сами, в ленте событий и в боте: «Настройки WireGuard возвращены:
  подтверждения за 2 мин не было». Перезагрузка сервера в эти 2 мин ожидание не теряет. Так же меняется и сеть шлюза.
- «Ждут новых настроек» — у всех протоколов: после смены порта, MTU, сети шлюза или S4. В «Пользователях» у устройства —
  метка «ждёт настроек»: заливкой — «не подключится — выдайте заново», пунктиром — «желательно выдать заново», с
  причиной («сменился порт», «сменился MTU», «сменилась сеть шлюза»); фильтр «Ждут настроек». На «Обзоре» — «WireGuard:
  2 устройства ждут новых настроек» с именами и ссылкой в «Пользователи», в боте — «⏳ SSTP: ждут новых настроек — …»:
  там только те, кто не подключится. Метку снимает новая выдача настроек: «Выдать настройки» в панели, «Скачать .conf»
  (или другой файл настроек) на странице пользователя или свои новые настройки, скачанные перед применением;
  «Показать настройки» на странице и обновление подписки выдачей не считаются. «Сменился порт» снимает и первое подключение устройства на новом порту; у
  WireGuard и SOCKS5 — только новая выдача (подключённое устройство WireGuard само переходит на новый порт, а в его
  сохранённых настройках остаётся прежний). Прежний порт возвращайте кнопкой «Вернуть прежние»: после нового
  применения со старым портом метка у WireGuard и SOCKS5 остаётся.
- Сеть шлюза меняется в панели: «Настройки › Шлюз» → «Сеть шлюза» → «Сменить». В окне «Сменить сеть шлюза» — любая
  10.X.0.0/16, 172.16–31.X.0.0/16 или 192.168.0.0/16 (с предупреждением: она совпадёт с домашними сетями многих
  клиентов); сети, занятые на сервере (Docker, другой VPN), отмечены и не выбираются. «Что изменится»: WireGuard и
  AmneziaWG не подключатся до новой выдачи настроек, у MikroTik на SSTP, L2TP и PPTP до неё пропадёт DNS через туннель,
  остальные устройства переподключатся сами, переадресации на устройства сдвинутся вместе с их адресами. После —
  «Вернуть прежнюю сеть». Ключ выхода WireGuard или AmneziaWG с той же сетью, что у шлюза, по-прежнему не добавляется,
  но теперь рядом кнопка «Сменить сеть шлюза на 10.78.0.0/16». Из командной строки сеть при устройствах больше не
  меняется — Kaskad отправляет в панель; сеть вне 10.0.0.0/8, 172.16.0.0/12 и 192.168.0.0/16 не принимается.
- «Настройки › Сервер › Адреса» — страница «Адреса сервера»: IPv4 и IPv6 сервера и их роли — сначала полосой, столбец на
  адрес, затем списком. У IPv6 видно «авто · может смениться», «устаревает: хостер сменил префикс», «IPv6 есть, маршрута
  наружу нет», «наружу виден как …», «в AAAA-записи»; «Проверить заново» — проверка сейчас. «Приём» — у каждого адреса:
  у IPv4 «Принимать» или «Не принимать» (это прежний «Приём подключений»), у IPv6 — «Принимать и выдавать», «Только
  принимать» (по умолчанию, как раньше) или «Не принимать»: раньше IPv6 не ограничивался. SSH, порт 80 и пробросы
  открыты на всех адресах. Адреса из записей домена панели и своего сайта и из AAAA-записи домена, который получают
  устройства, закрываются только после подтверждения со списком «Что изменится»; адрес для клиентов — только после
  выбора другого. Хостер сменил префикс IPv6 — в ленте событий и в боте «Префикс IPv6 сменился: … → …», на странице —
  «Перенести роль на …».
- Там же блок «Выход» (только IPv4). «Сайты видят:» — с какого адреса уходит трафик устройств «напрямую», мимо выходов;
  «Напрямую — с адреса» — выбрать его, один на все протоколы. У каждого IPv4 — «Для выхода»: да или нет, можно ли с него
  ходить «напрямую» и к выходам. Снять «для выхода» с адреса маршрута можно с подтверждением — «напрямую» и выходы
  переедут на другой адрес; другого нет — отказ словами. «Разнести выходы по адресам»: выходам без своего адреса —
  адреса «для выхода» поровну; выходы со своим адресом не двигаются, нужно хотя бы два таких адреса. Вернуть выход на
  прежний путь — «по маршруту системы». «Сбросить выбор» снимает «для выхода», «напрямую» и строку IPv6, приём не
  меняет. Собственный трафик сервера (обновления, бот) идёт с адреса маршрута.
- IPv6 строкой в подписке: у IPv6 «Принимать и выдавать» — после всех строк IPv4 подписка получает такие же строки на
  этот IPv6, с « · IPv6» в конце имени: у VLESS Reality, Hysteria2 и `amneziawg://` для WireGuard и AmneziaWG. Файлы и
  QR — по IPv4, строки IPv4 — первыми, как раньше. Выдаётся только IPv6, у которого есть путь наружу и который снаружи
  виден самим собой. Включение и выключение перезапускают xray: VLESS Reality начинает или перестаёт слушать IPv6.
  Hysteria2 с маскировкой и AmneziaWG на движке «программа» получают строку, только если этот IPv6 — адрес маршрута
  IPv6.
- «Разложить заново» — в строке «Уровни» группы («Выходы › Группы» и «Выходы › Внутренние группы»): устройства группы
  раскладываются по выходам сейчас, как при «Ночной перебалансировке», не дожидаясь ночи. До нажатия — «сейчас» и
  «после» по выходам и кто переедет; «Открытые соединения доживут; у переехавших сайты увидят другой адрес — банки и
  почта могут попросить войти заново». Итог — в ленте событий: «устройства разложены заново — …». Нет связи у сервера —
  «Раскладка заморожена…»; в группе «по соединениям» раскладывать нечего.
- SSH-меню 17 → 1 → протокол → «Сменить порт»: сначала «Что изменится», затем «1) Применить 2) Отмена», у VLESS и SOCKS5
  — ещё «Применить с откатом через 2 мин». После смены в карточке протокола — «Вернуть прежние настройки». Если сервер
  ждёт подтверждения — «1) Оставить новые настройки 2) Вернуть прежние сейчас» без выбора по умолчанию, с отсчётом
  («Выбор (осталось 1:59):»); не ответили — настройки вернутся сами. MTU и TLS — в панели. Бот пишет «ждут новых
  настроек» по всем протоколам и сам присылает, что настройки вернулись или не вернулись и что сменился префикс IPv6.
  Новое в этом выпуске настраивается в панели: новых инструментов MCP нет, прежние `inbound_port`, `gateway_addresses` и
  `gateway_addresses_in` работают, как раньше; адрес из A-записи домена `gateway_addresses_in` не закрывает — это
  подтверждают в панели или `kaskadctl gw addresses in … --yes`.
- Защита IPv6: пока включён IKEv2, сервер не пересылает IPv6, пришедший из IPsec, — закрыта возможная утечка IPv6
  клиентов IKEv2 мимо выхода. `kaskadctl gw check` следит и за этим правилом.

*In English.* **3.3.7.15 — protocol settings in one window (port, MTU, TLS), safe apply with a rollback in 2 min, "waiting for new settings" for every protocol, the gateway network, "Server addresses" with IPv6, "Regroup"**

- "Protocols" → "Settings" of a protocol: the port, the "Client MTU" (WireGuard and AmneziaWG) and the "TLS versions"
  (VLESS TLS, SSTP, OpenConnect) — in one window and one apply. Before "Apply" — "What will change": what restarts,
  which devices won’t connect until their settings are issued again, which had better get them again, warnings. After it
  — "Restore previous": the whole last apply in one action; if the restore cuts other connections (a restart of a
  shared service) or your own, it asks first. MTU is from 1280 up to the server’s limit (the MTU of its
  network card, at most 1400, minus 80 bytes of headers and S4) and changes on the fly, without a restart; above the
  limit — a refusal in words. TLS versions: "1.2 and 1.3", "1.3 only", "1.2 only" (VLESS has the first two); SSTP on
  "1.3 only" warns "Windows 10 and MikroTik may fail to connect". Device links and files don’t depend on the TLS
  version. The port changed and nothing connected within 10 min of the issue — the protocol row asks "is the port closed
  at the hoster?".
- Safe apply. When you opened the panel or SSH through the protocol you change (WireGuard, AmneziaWG, OpenVPN and the
  others where a device gets an address in the tunnel), the confirmation warns: "You are connected through WireGuard:
  the link may drop after the change", with "Download my new settings" next to it. With VLESS, SOCKS5 and Hysteria2 the
  server can’t see it, so a change of the port or TLS gets the line "If you opened the panel through VLESS, SOCKS5 or
  Hysteria2 of this server, the connection may drop" and the button "Apply with a rollback in 2 min". While the server
  waits, a bar over the panel sections shows the time left, "Confirm" and "Restore previous"; from SSH —
  `kaskadctl gw pending confirm`. No confirmation within 2 min — the settings go back by themselves, in the event feed
  and the bot: "The WireGuard settings were reverted: no confirmation within 2 min". A reboot of the server within those
  2 min does not lose the wait. The gateway network is changed the same way.
- "Waiting for new settings" for every protocol: after a change of the port, the MTU, the gateway network or S4. In
  "Users" a device gets the mark "waits for settings": filled — "won’t connect — issue again", dashed — "better to issue
  again", with the reason ("the port changed", "the MTU changed", "the gateway network changed"); the filter "Waiting
  for settings". The "Overview" says "WireGuard: 2 devices wait for new settings" with the names and a link to "Users",
  the bot — "⏳ SSTP: waiting for new settings — …": only the ones that won’t connect. A new issue of the settings takes
  the mark off: "Issue settings" in the panel, "Download .conf" (or another settings file) on the user’s page or your
  new settings downloaded before applying; "Show settings" on the page and a refresh of the subscription are not an issue. "The port changed"
  also goes with the first connection of the device on the new port; for WireGuard and SOCKS5 — only a new issue (a
  connected WireGuard device moves to the new port by itself, while its saved settings keep the old one). Bring the
  old port back with "Restore previous": after a new application with it the mark stays on WireGuard and SOCKS5.
- The gateway network is changed in the panel: "Settings › Gateway" → "Gateway network" → "Change". The window "Change
  the gateway network" takes any 10.X.0.0/16, 172.16–31.X.0.0/16 or 192.168.0.0/16 (with a warning: it matches many
  clients’ home networks); networks taken on the server (Docker, another VPN) are marked and can’t be chosen. "What will
  change": WireGuard and AmneziaWG won’t connect until their settings are given again, MikroTik on SSTP, L2TP and PPTP
  loses DNS through the tunnel until then, the other devices reconnect by themselves, port forwards to devices move with
  their addresses. After it — "Restore the previous network". A WireGuard or AmneziaWG exit key with the same network as
  the gateway is still not added, but now there is the button "Change the gateway network to 10.78.0.0/16" next to it.
  From the command line the network no longer changes while there are devices — Kaskad sends you to the panel; a network
  outside 10.0.0.0/8, 172.16.0.0/12 and 192.168.0.0/16 is not taken.
- "Settings › Server › Addresses" — the page "Server addresses": the IPv4 and IPv6 addresses of the server and their
  roles — first as a bar, a column per address, then as a list. An IPv6 shows "auto · may change", "deprecated: the
  hoster changed the prefix", "IPv6 is here, no route out", "seen outside as …", "in the AAAA record"; "Check again"
  checks now. "Accepting" for each address: an IPv4 — "Accept" or "Don’t accept" (the former "Taking connections"), an
  IPv6 — "Accept and hand out", "Accept only" (the default, as before) or "Don’t accept": before, IPv6 was not limited.
  SSH, port 80 and port forwards stay open on every address. The addresses in the records of the domain of the panel and
  of the own site and in the AAAA record of the domain the devices get are closed only after a confirmation with the
  list "What changes"; the client address — only after another one is chosen. The hoster changed the IPv6 prefix — the
  event feed and the bot say "The IPv6 prefix changed: … → …", the page offers "Move the role to …".
- There, too, the block "Exit" (IPv4 only). "Sites see:" — the address the "direct" traffic of devices leaves from, past
  the exits; "Direct — from" chooses it, one for every protocol. Each IPv4 has "For exits": yes or no, whether "direct"
  traffic and the exits may go from it. "For exits" comes off the route address with a confirmation — "direct" and the
  exits move to another address; with no other one — a refusal in words. "Spread exits over addresses": the exits
  without their own address get the addresses "for exits" evenly; the exits with their own address never move, at least
  two such addresses are needed. An exit goes back to the old way with "by the system’s route". "Reset the choice" takes
  off "for exits", "direct" and the IPv6 line and leaves accepting as it is. The server’s own traffic (updates, the bot)
  goes from the route address.
- An IPv6 line in the subscription: for an IPv6 on "Accept and hand out", after all the IPv4 lines the subscription gets
  the same lines on that IPv6 with " · IPv6" at the end of the name: VLESS Reality, Hysteria2 and `amneziawg://` for
  WireGuard and AmneziaWG. Files and QR stay on IPv4, the IPv4 lines come first, as before. Only an IPv6 with a way out
  that is seen outside as itself is handed out. Turning it on or off restarts xray: VLESS Reality starts or stops
  listening on IPv6. Hysteria2 with the mask and AmneziaWG on the userspace engine get the line only when this IPv6 is
  the source of the IPv6 route.
- "Regroup" in the "Levels" row of a group ("Exits › Groups" and "Exits › Domestic groups"): the devices of the group
  are laid out over its exits now, as by "Night rebalancing", without waiting for the night. Before it — "now" and
  "after" by exits and who moves; "Open connections stay up; for the devices that move, sites will see another address —
  banks and mail may ask to sign in again". The result is in the event feed: "devices regrouped — …". The server is
  offline — "The layout is frozen…"; a "per connection" group has nothing to regroup.
- SSH menu 17 → 1 → a protocol → "Change port": first "What will change", then "1) Apply 2) Cancel", VLESS and SOCKS5
  also have "Apply with a rollback in 2 min". After the change the protocol card has "Return the previous settings".
  When the server waits for a confirmation — "1) Keep the new settings 2) Return the previous ones now" with no default
  choice and a countdown ("Choice (1:59 left):"); no answer — the settings return by themselves. MTU and TLS are in the
  panel. The bot says "waiting for new settings" for every protocol and tells by itself that settings went back or
  failed to, and that the IPv6 prefix changed. The new things of this release are set in the panel: there are no new MCP
  tools, the former `inbound_port`, `gateway_addresses` and `gateway_addresses_in` work as before;
  `gateway_addresses_in` does not close an address of a domain’s A record — that is confirmed in the panel or with
  `kaskadctl gw addresses in … --yes`.
- IPv6 protection: while IKEv2 is on, the server does not forward IPv6 that came out of IPsec — a possible leak of the
  IPv6 of IKEv2 clients past the exit is closed. `kaskadctl gw check` watches this rule too.

**3.3.7.14 — сетка на графиках и исправления после 3.3.7.13: чужие маршруты при удалении ключа AmneziaWG, ключ с доменом этого сервера, порядок в `gw groups`, понятные отказы**

- Графики — с сеткой: линии делений с числами слева, отметки времени — на круглых часах, в полночь или по датам, над
  колонкой чисел — единица («МБ за час», «мс»), у правого края — «сейчас». Шкала одна во всех окнах: «График»
  пользователя и устройства, «Графики» выхода, «Трафик сервера», замер скорости. «Графики» выхода за «90 сут»
  размечены 1-ми числами месяцев («1 окт.»); у молодого выхода, где таких чисел на оси меньше двух, — понедельниками
  или днями.
  Вид панели: «Знакомство с панелью» на телефонах ниже 680 px (360×640, 375×667) — карточка плотнее, над ней видно
  раздел; «Все выходы» на «Крупнее» — «Добавить ключ», которому не хватило места, стоит справа под переключателем вида.
- Удаление ключа AmneziaWG и удаление Kaskad больше не стирают чужие маршруты. Раньше таблица ноги (256 + номер)
  очищалась целиком (`ip route flush`) — вместе с маршрутами администратора, если он настроил в ней маршрутизацию по
  источнику для второго адреса сервера; у второго адреса пропадала исходящая связь. Теперь убираются только маршруты
  Kaskad.
- Ключ VLESS, Hysteria2, Shadowsocks, Trojan или VMess, у которого адрес сервера — домен этого же сервера, не
  добавляется: «адрес сервера в ключе указывает на этот сервер», как у AmneziaWG. Раньше так проверялся только
  IP-адрес. Ключ из подписки, который уже есть в выходах, остаётся.
- `kaskadctl gw groups` печатает выходы в порядке очереди, как «Уровни» в панели: в ручном уровне — по списку
  и с местом («место 1»), в автоматическом — по рядам («ряд 1», «ряд 2») и с откликом, по которому выбирает сервер.
  Раньше при ручном порядке сверху мог стоять не первый выход очереди.
- SSH-меню 17 → 4 → «Приём подключений» → «Несколько адресов»: неверный список (`abc`, `1,2`) получает понятный отказ
  — «abc — не внешний IPv4-адрес…» или «Адреса … на сервере сейчас нет…», как в `kaskadctl gw addresses in`. Раньше
  отвечало «Нет такого пункта».
- Шапка панели на ширине 1100–1199: пока полю поиска не хватает места, оно значком, как на узком экране. Раньше
  подсказка «⌘K» вылезала из поля на «Онлайн» в «Пользователях и устройствах».
- Копия настроек (`.kbk`): адрес для клиентов из копии проверяется при импорте так же, как `kaskadctl gw host`;
  негодный не переносится — сервер определит адрес сам. API панели отвечает 400 на NaN, Infinity и числа за
  пределами ±10^18 вместо внутренней ошибки; лимит квоты выхода — от 0,1 до 1 000 000 ГБ.

*In English.* **3.3.7.14 — a grid on the charts and fixes after 3.3.7.13: foreign routes on removing an AmneziaWG key, a key with the domain of this server, the order of `gw groups`, clear refusals**

- Charts have a grid: tick lines with numbers on the left, time marks on round hours, midnights or dates, the unit over
  the column of numbers ("MB per hour", "ms"), "now" at the right edge. One scale in every window: the "Chart" of a
  user and of a device, the "Charts" of an exit, "Server traffic", the speed test. The "Charts" of an exit over
  "90 days" are marked on the 1st of each month ("Oct 1"); for a young exit with fewer than two of them on the axis —
  on Mondays or days. The panel view: the "Panel tour" on phones lower than 680 px (360×640, 375×667) has a denser card,
  the section shows above it; "All exits" with "Larger" text: "Add key" that does not fit stands on the right under the
  view switch.
- Removing an AmneziaWG key and removing Kaskad no longer wipe foreign routes. The table of a leg (256 + its number)
  was flushed whole (`ip route flush`) — together with the admin's routes when they had set up source routing for a
  second address of the server in it; the second address lost its outgoing traffic. Now only Kaskad's routes go.
- A VLESS, Hysteria2, Shadowsocks, Trojan or VMess key whose server address is a domain of this very server is not
  added: "the server address in the key points to this server", as with AmneziaWG. Before, only an IP address was
  checked. A key of a subscription that is already among the exits stays.
- `kaskadctl gw groups` lists the exits in the order of the queue, as "Levels" in the panel: in a manual level — by its
  list and with the place ("place 1"), in an automatic one — by rows ("row 1", "row 2") and with the response the
  server chooses by. Before, with the manual order the top line could be not the first exit of the queue.
- SSH menu 17 → 4 → "Taking connections" → "Several addresses": a wrong list (`abc`, `1,2`) gets a clear refusal —
  "abc isn’t an external IPv4 address…" or "The address … is not on the server now…", as in
  `kaskadctl gw addresses in`. Before, it said "No such item".
- The panel header at 1100–1199 wide: while the search field has no room, it is an icon, as on a narrow screen.
  Before, the "⌘K" hint stuck out of the field onto "Live" in "Users & devices".
- A copy of the settings (`.kbk`): the client address of the copy is checked on import the way `kaskadctl gw host`
  checks it; a bad one does not come — the server finds its address itself. The panel API answers 400 to NaN, Infinity
  and numbers beyond ±10^18 instead of an internal error; the quota limit of an exit is 0.1 to 1,000,000 GB.

**3.3.7.13 — несколько IP на одном сервере, слабое звено балла и отдача из России, «Внутренние группы», порядок выходов в группах, UDP через SOCKS5, режим стрима в панели, поля чисел в условиях групп и в квоте выхода снова видны**

- В «Выходы › Группы» форма условия снова показывает поля чисел: порог проверки и «держится» (сколько замеров подряд
  или минут). В окне выхода («Выходы › Все выходы») в «Квота и проверки выхода» снова есть «Лимит, ГБ», «День сброса»
  и «Предупредить при, %». В 3.3.7.12 этих полей на экране не было: порог условия и квоту выхода в панели было не
  задать. Условия и квоты, сохранённые до 3.3.7.12, всё это время работали. Если же в 3.3.7.12 вы добавляли проверку
  («+ условие») или меняли в ней «Что проверять», её порог мог молча сохраниться нулём, а квота, включённая
  в 3.3.7.12, — с невидимыми 100 ГБ и предупреждением при 80%. Проверьте условия и квоты, заданные в 3.3.7.12.
- Форма условия — ровными колонками: подписи «Если», «держится», «то», «Вернуть, когда», «Для выходов» — слева одна
  под другой, поля и проверки начинаются с одной линии. В узком окне строки идут фразой, проверка — в две строки.
  «Только вручную» — в строке «Вернуть, когда», «Сообщить в бот» — в строке «Для выходов».
- Условие пересказано один раз: фраза — в строке над формой, она меняется сразу при правке; под формой — только сроки
  («… до ухода», «… до возврата»). У каждой проверки есть «×» («Убрать проверку»); у единственной он неактивен — нужно
  от 1 до 5 проверок.
- «Обзор › Сводка» → «Балл сервера»: слабое звено — только то, чей балл ниже среднего по звеньям этой проверки больше
  чем на 30%; такого звена нет — нет и предела «слабое + 350». Слабое звено видно на радаре: его вершина и подпись
  выделены, под значением — «слабое звено». «Почему итог не выше» — одна строка и только когда предел держит итог:
  «Слабое звено — отдача 77: итог не выше 346, без предела было бы 790». Итог прошлых проверок пересчитан по новому
  правилу: он меняется (растёт) только там, где предел держал его без такого провала звена.
- Сервер в России: полная проверка теперь сама замеряет отдачу — до серверов замера скорости российских провайдеров
  (iperf3; выбранная точка, а если она недоступна — следующая по списку, видит адрес сервера). Из тех же потоков —
  «Повторная отправка под нагрузкой» и «Рост отклика под нагрузкой». Выключить можно перед запуском: галочка в окне
  «Проверить сервер», вопрос в SSH-меню, `kaskadctl host bench --full --no-upload-ru` (в MCP — `no_upload_ru`); тогда в
  «Истории» у отдачи — «выключено при запуске», а не «не измерено». Быстрая проверка и проверки по расписанию отдачу
  из России по-прежнему не замеряют. Для замера нужна программа iperf3 — её предложат только для полной проверки
  с замером отдачи.
- «Под нагрузкой» на быстром сервере: раньше, если отдача доходила до предела трафика проверки быстрее 5 с (полная —
  при отдаче выше ≈ 3,2 Гбит/с), обе строки были «не измерено». Теперь они считаются по тому отрезку, который был:
  от первой четверти секунды до упора в предел, если он не короче 1 с; в «Истории» подсказка у значения говорит, что
  отрезок короткий и число менее надёжно. Короче 1 с — по-прежнему «не измерено». Скорость отдачи не меняется.
- В том же окне в «Как считается балл» больше нет списка эталонных серверов (хостер, тариф, процессор, город):
  остаётся, какие звенья выверены по эталонам, а какие пока предварительные. Сервер этот список панели больше не
  отдаёт.
- `kaskadctl gw policy` показывает у каждой группы ещё две строки — теми же словами, что панель: «Новые и
  перенесённые выходы» (у внутренней группы — «ключи»: куда они встают) и «Ночная перебалансировка» (нет или да и во
  сколько).
- «Выходы › Маршрут по умолчанию» и квота выхода: если их успели изменить в другом окне, пока вы правили, после
  «Сохранить» сразу появляется «… изменили, пока вы правили» со списком ваших правок и «Применить снова» — без
  лишнего пересчёта и без ожидания следующего обновления.
- Страница пользователя (`/p/…`) больше не просит у сервера значок сайта: в консоли браузера нет ошибки 404.
- На только что установленном сервере проверка сервера больше не обрывается ошибкой, когда несколько проверок
  начинаются одновременно.
- «Российские группы» теперь называются «Внутренние группы», а российские выходы и ключи — внутренними: в панели
  («Выходы › Внутренние группы»), в SSH-меню, в боте, в `kaskadctl` и в описаниях MCP. «Российские сайты»,
  «Россия напрямую» и пометка ⚠РФ называются как раньше; команды и настройки не изменились.
- Порядок выходов в группе («Выходы › Группы»). Строки уровня стоят так, как сервер раздаёт новые устройства:
  по силе, весу или скорости — по способу уровня; у строки — полоска «Сила» и число. Выходы, которые сейчас новых не
  получают, — внизу, в «Не участвуют», с причиной. Выход можно переставить: за ручку мышью или пальцем, стрелками ↑ ↓
  в строке или с клавиатуры (пробел, стрелки, пробел; Esc — отменить). Так же выход переносится в другой уровень, а
  уровни меняются местами. Переставили выходы внутри уровня — его способ становится «По порядку (вручную)»: автовыбор
  выключен, новые устройства идут на первый рабочий выход сверху, подключённые остаются на своих. Прежний способ
  сохранён, «Вернуть автовыбор» включает его снова. Мимо уровней выход не бросить — строка «Сюда нельзя». Правки
  копятся до «Сохранить», у переставленных видно «было: …», итог — в «Что изменится». `kaskadctl gw policy` пишет
  способ каждого уровня и строку про автовыбор, в MCP `exit_groups_list` — `method` и `order`.
- «Выходы › Внутренние группы»: ключи стоят по шагам, стрелками ↑ ↓ или перетаскиванием шаги меняются местами. Два
  ключа в одном шаге — только явно: ключ бросают на ключ другого шага, подпись «в один шаг с «…»» и строка в «Что
  изменится». У внутренней группы, её выходов и ключей вместо метки «РФ» теперь значок роутера — в карточке группы, в
  «Выходы · час» на «Обзоре», в окнах «Новая группа» и «Перенести … в другую группу», в окне выхода, на «Схеме».
  Экранный диктор читает его «Внутренняя группа».
  Пометка ⚠РФ у ресурсов, запрещённых в России, — как раньше.
- Несколько IP на одном сервере. `kaskadctl gw addresses` и SSH-меню («Шлюз › Адрес для клиентов») показывают адреса
  сервера: найденные на интерфейсах, внешние адреса облака с NAT и добавленные вручную (`kaskadctl gw addresses add`);
  у каждого — основной ли он, адрес ли для клиентов, A-запись домена. Адрес для клиентов в меню выбирается цифрой.
  IPv4 для клиентов должен быть адресом сервера, иначе — отказ с подсказкой. Если адрес пропал или сервер выходит в
  интернет с другого, видна жёлтая строка; сам Kaskad ничего не переключает. В MCP — `gateway_addresses`.
- «Приём подключений» (`kaskadctl gw addresses in A,B`, в MCP — `gateway_addresses_in`): протоколы и свой сайт
  принимают подключения только на выбранных адресах, на остальных их порты закрыты. SSH, пробросы и порт 80 открыты
  везде, IPv6 не ограничивается, панель в открытом режиме слушает только выбранные адреса. `--all` — снова на всех.
  Kaskad откажет, если без выбранных адресов останутся устройства, панель и подписки или вы сами, открывшие панель
  через другой адрес; адрес для клиентов вне выбранных он тоже не задаст. Пропали все выбранные адреса — подключения
  принимаются на всех. Hysteria2 с маскировкой и AmneziaWG на движке «программа» пока отвечают только с основного
  адреса — это сказано строкой.
- «IP выхода» (`kaskadctl gw addresses exit <выход> <адрес>`, `--group` — всем выходам группы, `main` — по маршруту
  системы; в MCP — `gateway_exit_src`): выход подключается к своему серверу с выбранного адреса. Пропал адрес —
  выход временно подключается с основного и возвращается сам. «Прокси для API Telegram» подключается к выходам
  VLESS, Hysteria2, Shadowsocks, Trojan и VMess всегда с основного адреса. Проверка сервера меряет канал основного
  адреса. Копия, восстановленная на другом сервере, выбор адресов не переносит.
- Нога выхода AmneziaWG не поднимается, если её таблицей маршрутизации уже пользуется не Kaskad: чужие маршруты
  Kaskad не трогает, трафик этой ноги закрыт и мимо выхода не уходит, в журнале службы — просьба сменить номер своей
  таблицы.
- SOCKS5: UDP пользователей теперь идёт по их маршруту, а не отбрасывается. Если у пользователей SOCKS5 разные
  маршруты, UDP закрыт, и выдача настроек говорит об этом. Открытый UDP идёт без правил «Россия напрямую» и списков
  пользователя — об этом тоже строка в выдаче.
- «Режим стрима» — для записи экрана и трансляций: «Настройки › Вид» или кнопка-глаз в шапке панели. Панель прячет
  адреса серверов, ключи, QR-коды, токены, логины, адрес панели и новый пароль панели: вместо значения — точки.
  Показать — щелчком на 10 секунд, скопировать — не показывая; QR рисуется только по «Показать QR». Сверху — полоса
  «Режим стрима включён» со «Скрыть показанное» и «Выключить»; выключение — с подтверждением. Галочка «И имена
  пользователей и устройств» заменяет их на «Пользователь 1», «Устройство 3». Режим действует только в этом браузере:
  телефон и другие компьютеры остаются обычными. Адресную строку браузера он не закрывает — «Скопировать команду» даёт
  команду окна без неё; что ещё остаётся видно, сказано в «Чего режим не закрывает».

*In English.* **3.3.7.13 — several IPs on one server, the weak link of the score and the upload from Russia, "Domestic groups", the order of exits in groups, UDP through SOCKS5, stream mode in the panel, the number fields in group conditions and in an exit's quota are back**

- In "Exits › Groups" the condition form shows its number fields again: the threshold of a check and "holds" (how
  many checks in a row or minutes). In an exit's window ("Exits › All exits") "The exit’s quota and checks" has
  "Limit, GB", "Reset day" and "Warn at, %" again. In 3.3.7.12 these fields were not on the screen: a condition's
  threshold and an exit's quota could not be set in the panel. The conditions and quotas saved before 3.3.7.12 kept
  working. But if in 3.3.7.12 you added a check ("+ condition") or changed "What to check" in it, its threshold could
  be saved as 0 without a word, and a quota turned on in 3.3.7.12 — with an unseen 100 GB and a warning at 80%. Check
  the conditions and quotas set in 3.3.7.12.
- The condition form is in even columns: the labels "If", "holds", "then", "Return when", "For exits" are on the left
  one under another, the fields and the checks start at one line. In a narrow window the rows read as a phrase, a
  check takes two lines. "Only by hand" is in the "Return when" row, "Tell the bot" is in the "For exits" row.
- A condition is told once: the phrase is in the row above the form and changes at once while you edit; under the
  form there are only the times ("… to leave", "… to return"). Every check has "×" ("Remove the check"); with a
  single check it is inactive — from 1 to 5 checks are needed.
- "Overview › Summary" → "Server score": the weak link is only the one whose score is more than 30% below the mean of
  the links of this check; with no such link there is no "weak + 350" limit. The weak link is seen on the radar: its
  vertex and label stand out, with "weak link" under the value. "Why the total is not higher" is one line and only when
  the limit holds the total: "Weak link — upload 77: the total is at most 346, without the limit 790". The total of past
  checks is recalculated by the new rule: it changes (grows) only where the limit held it without such a drop of a
  link.
- A server in Russia: a full check now measures the upload by itself — to the speed test servers of Russian providers
  (iperf3; the chosen point, and when it does not answer the next one of the list, sees the address of the server).
  The same streams give "resent under load" and "delay rise under load". It can be turned off before the start: the
  tick in the "Check the server" window, the question of the SSH menu, `kaskadctl host bench --full --no-upload-ru`
  (`no_upload_ru` in MCP); then "History" says "turned off at the start" for the upload, not "not measured". A quick
  check and the scheduled checks still do not measure the upload from Russia. The measurement needs iperf3 — it is offered
  only for a full check that measures the upload.
- "Under load" on a fast server: before, when the upload reached the traffic limit of the check in under 5 s (a full
  check — above ≈ 3.2 Gbit/s), both rows were "not measured". Now they are counted over the stretch there was: from the
  first quarter of a second to the limit, if it is 1 s or longer; in "History" the hint of the value says the stretch
  was short and the number is less reliable. Shorter than 1 s — still "not measured". The upload speed does not change.
- In the same window "How the score is counted" no longer lists the reference servers (hoster, plan, processor,
  city): it still says which links are checked against them and which are provisional for now. The server no longer
  sends this list to the panel.
- `kaskadctl gw policy` shows two more lines for each group, in the words of the panel: "New and moved exits" ("keys"
  for a domestic group: where they go) and "Night rebalancing" (no, or yes and at what time).
- "Exits › Default route" and an exit's quota: if they were changed in another window while you were editing, "Save"
  shows at once "… changed while you were editing" with the list of your edits and "Apply again" — with no extra
  recount and no wait for the next refresh.
- The user page (`/p/…`) no longer asks the server for a site icon: no 404 error in the browser console.
- On a freshly installed server a server check no longer stops with an error when several checks start at the same
  moment.
- "Russian groups" are now called "Domestic groups", and Russian exits and keys are now domestic: in the panel
  ("Exits › Domestic groups"), the SSH menu, the bot, `kaskadctl` and the MCP descriptions. "Russian sites",
  "Russian sites direct" and the ⚠RU mark keep their names; commands and settings did not change.
- The order of exits in a group ("Exits › Groups"). The rows of a tier stand the way the server hands out new
  devices: by strength, weight or speed — by the tier's way; each row has a "Strength" bar and a number. Exits that
  get no new devices now are at the bottom, in "Not taking part", with the reason. An exit can be moved: by its handle
  with the mouse or a finger, with the ↑ ↓ arrows in the row, or from the keyboard (Space, arrows, Space; Esc
  cancels). The same way an exit goes to another tier, and tiers swap places. Exits moved within a tier turn its way
  into "In order (manual)": automatic choice is off, new devices go to the first working exit from the top, connected
  ones stay where they are. The old way is kept, and "Turn automatic choice back on" brings it back. An exit cannot be
  dropped outside the tiers — the line says "Can’t drop here". Changes wait for "Save", moved rows show "was: …", the
  sum is in "What will change". `kaskadctl gw policy` shows the way of each tier and a line about automatic choice;
  in MCP `exit_groups_list` has `method` and `order`.
- "Exits › Domestic groups": keys stand by steps; the ↑ ↓ arrows or dragging swap the steps. Two keys in one step only
  on purpose: a key is dropped on a key of another step, with the label "one step with “…”" and a line in "What will
  change". A domestic group, its exits and keys now carry a router icon instead of the "RU" mark — on the group card,
  in "Exits · hour" on "Overview", in the "New group" and "Move … to another group" windows, in the exit window, on
  "Diagram". A screen reader reads it as "Domestic group". The ⚠RU mark of resources banned in Russia stays as before.
- Several IPs on one server. `kaskadctl gw addresses` and the SSH menu ("Gateway › Client address") show the server
  addresses: found on the interfaces, the external addresses of a NAT cloud and the ones added by hand
  (`kaskadctl gw addresses add`); for each — whether it is the primary one, the client address, the domain's A record.
  The client address is chosen in the menu by its number. An IPv4 client address must be an address of the server,
  else it is refused with a hint. If the address is gone or the server goes online from another one, a yellow line
  says so; Kaskad switches nothing by itself. In MCP — `gateway_addresses`.
- "Taking connections" (`kaskadctl gw addresses in A,B`, in MCP — `gateway_addresses_in`): the protocols and the own
  site take connections only on the chosen addresses, their ports are closed on the others. SSH, port forwards and
  port 80 stay open everywhere, IPv6 is not limited, the panel in the open mode listens only on the chosen addresses.
  `--all` — on every address again. Kaskad refuses when devices, the panel and the subscriptions, or you yourself
  with the panel opened through another address would be left without the chosen addresses; nor does it set a client
  address outside the chosen ones. When all the chosen addresses are gone, connections are taken on every one.
  Hysteria2 with the mask and AmneziaWG on the userspace engine answer only from the main address for now — a line
  says so.
- "Exit IP" (`kaskadctl gw addresses exit <exit> <address>`, `--group` — every exit of a group, `main` — by the
  system route; in MCP — `gateway_exit_src`): an exit connects to its server from the chosen address. The address is
  gone — the exit connects from the main one meanwhile and comes back by itself. The "Telegram API proxy" always
  connects to the VLESS, Hysteria2, Shadowsocks, Trojan and VMess exits from the main address. The server check
  measures the channel of the main address. A backup restored on another server does not carry the choice of
  addresses.
- An AmneziaWG exit leg does not come up when its routing table is already used by something other than Kaskad:
  Kaskad leaves foreign routes alone, the traffic of the leg is closed and does not go past the exit, and the service
  log asks to renumber your own table.
- SOCKS5: the UDP of the users now follows their route instead of being dropped. If the SOCKS5 users have different
  routes, UDP is closed and the issued settings say so. Open UDP skips the "Russian sites direct" rules and the user's
  lists — a line of the issued settings says that too.
- "Stream mode" is for screen recording and live streams: "Settings › Appearance" or the eye button in the panel
  header. The panel hides server addresses, keys, QR codes, tokens, logins, the panel address and a new panel
  password: dots stand instead of the value. A click reveals a value for 10 seconds, copying works without revealing;
  a QR code is drawn only after "Show QR". A bar on top says "Stream mode is on" with "Hide revealed" and "Turn off";
  turning it off asks first. The tick "Also user and device names" turns them into "User 1", "Device 3". The mode
  applies to this browser only: your phone and other computers stay as they are. It does not cover the browser address
  bar — "Copy command" gives the command of a window without it; what else stays visible is listed in "What it doesn’t
  cover".

**3.3.7.12 — новый «Обзор» с баллом сервера, «Пользователи» таблицей, «Выдать настройки» одним окном, порт при установке протокола, российские группы в общей карточке**

*Пользователи*

- Список «Пользователи» — таблицей со столбцами «Активность · сутки», «В сети», «Протоколы» и «Маршрут». Состояние
  пользователя — меткой у имени, кто в сети — точками. Линия активности длиннее, подписи объёма у неё больше нет.
- Столбцы «Активность · сутки», «Протоколы» и «Маршрут» сворачиваются нажатием на заголовок, а на узком окне — сами
  (сначала «Маршрут», потом «Протоколы»). Выбор запоминается в этом браузере.
- В строке пользователя — QR-код, добавление устройства и «⋯» (удаление — там), пауза — переключателем слева. Вместо
  «Выключен» теперь «На паузе» — в метке, в меню и в фильтре.
- Размер текста: «A A A» в шапке панели (на телефоне — «Aa») — мельче, обычный, крупнее. Меняется вся панель, выбор
  запоминается в этом браузере и на сервер не уходит. Тот же выбор — «Размер текста» в «Настройки › Вид».
- «График активности» в режиме «30 дней» делит время на сутки по часовому поясу сервера, а не браузера.

*Выдать настройки*

- «Выдать настройки» — одно окно с вкладками «Подписка (обновляется сама)» и «Статический ключ». Устройство выбирается
  сверху и не сбрасывается при смене вкладки. В подписке — ряд «Платформа» и приложения из каталога панели,
  «рекомендуем» — первым. Адреса подписки на экране нет, пока не нажать «QR-код» или «Скопировать»; при следующем
  открытии окна он снова скрыт. Выключенная подписка включается здесь же.
- Окно «Ссылка для приложений» показывает приложения тем же списком, адрес — только по нажатию.
- У приложений больше нет треугольников — ни в «Статическом ключе», ни на странице пользователя, ни в быстрой
  настройке. Пометки приложения (бесплатное ли, есть ли в российском App Store, проверено ли) — серой строкой под его
  именем, предупреждение о подделках в магазине — одной строкой над списком. Пометка пары «платформа и протокол» —
  серым под заголовком «Установите приложение», там же ссылка на инструкцию. Пометки, которые повторяли друг друга,
  убраны.

*Протоколы*

- Над списком «Протоколы» — схема «Устройства → Сервер → Выходы». Каждый протокол — строкой: точки устройств и сколько
  из них на связи, порт и «Для чего». Нажатие раскрывает строку: описание и кнопки действий, без «⋯»; удаление и
  перезапуск спрашивают подтверждение тут же, в строке.
- Окно установки протокола сразу предлагает свободный порт. Варианты: «Рекомендуемый», «Прежний» (порт и ключи
  с прошлой установки — выданные настройки продолжат работать), «Ближайший свободный», «Случайный свободный» и «Свой
  порт»; на кнопке — какой порт будет занят, например «Установить на 1195». Свой порт проверяется, пока вы его
  вводите: «свободен на сервере» или чем он занят. Если прежний порт занят, окно скажет, что устройствам этого
  протокола придётся выдать настройки заново.
- Служебные порты Kaskad теперь считаются занятыми — при установке, при смене порта и в быстрой настройке; раньше они
  выглядели свободными, а протокол на них работать не мог. Про порт выключенного протокола так и сказано: его держит
  протокол, который сейчас выключен.
- Новый протокол встаёт в конец списка, установленные не меняют мест (порядок помнит браузер).

*Обзор и проверка сервера*

- «Обзор» собран заново. «Сводка»: состояние сервера — паутинка звеньев, слова («Работает нормально», «Работает, есть
  предупреждения», «Требует внимания», при выключенном шлюзе — «Шлюз выключен») и балл сервера; справа — «30 дней»;
  ниже — трафик сервера за сутки и за 7 дней, «Выходы · час», здоровье сервера и события. Числа замечаний больше нет:
  остаются только строки о сбоях и о том, что ждёт вашего действия.
- «Балл сервера» — от 0 до 1000. Нажатие на него открывает окно: паутинка «обычно» и «свежие», что изменилось к
  прошлой проверке, итог по проверкам, «Почему итог не выше» и «Как считается балл». Балл есть только в панели.
- Первые 12 часов нового сервера итог помечен «предварительно»: сеть и потери пакетов ещё измеряются и в итог не
  входят; сколько часов набрано — в «Почему итог не выше». У звеньев, для которых ещё нет эталонных серверов, на большой
  паутинке стоит «≈»; в «Как считается балл» — какие звенья выверены и по каким эталонам.
- «Здоровье сервера»: у каждой метрики — ряд за сутки с порогом, число и что сделать.
- «Расписание проверок» и общий тест скорости (он был в «Выходы › Группы») — теперь в «Настройки › Проверка сервера»;
  старые ссылки ведут туда. В «Обзор › Проверка сервера» остались «Сейчас» и «История».
- «Звенья»: у звена без значения вместо «—» — короткая причина («ждём проб», «не измерялось», «под нагрузкой» и
  другие), полный текст — в подсказке. Пока истории мало, видны точки замеров и когда появится «обычно».
- «Отклик» и «Дрожание» на «Сейчас» больше не пишут «ждём проб», когда пробы идут; кривая отклика и «обычно» по ним
  тоже появились — и для уже накопленной истории.
- DNS-тест проверки сервера там, где шлюзом никто не пользуется (нет включённых протоколов), идёт через обычный DNS
  сервера и больше не пишет каждый раз ошибку.

*Выходы и российские группы*

- «Все выходы»: столбцы «Тип», «Отклик», «Группа» и «Активность» сворачиваются так же, как в «Пользователях»;
  «Отклик» у работающего выхода — последний измеренный, а не «—». В «Выходы · час» имя выхода видно целиком.
- Российский выход везде назван своим именем, а не служебным номером — в «Российских группах», в окне ключа и в
  `kaskadctl`.
- «Группы»: «Удалить группу» — в «⋯» шапки карточки, и её можно нажать, даже если есть несохранённые правки (окно
  предупредит, что они пропадут). В «⋯» выхода — «Убрать из группы». Редкие переключатели — ночная перебалансировка,
  обрыв соединений, «По соединениям», «Новые и перенесённые выходы» — под «Ещё»; «Ещё» раскрыт сам, если что-то из
  них включено.
- «Российские группы» — та же карточка, что у зарубежных групп: значок «РФ», что работает сейчас, своя кнопка добавления
  ключа и блок «О группе». «Ночная перебалансировка» у российской группы на виду: если в уровне два ключа и меняется
  способ выбора, подсказка скажет, что новые устройства раскладываются сразу, а подключённые перейдут ночью (или
  останутся на своём ключе, если ночная выключена). В «Группах» российских групп больше нет — там строка-ссылка
  «Российские группы».
- Последнюю российскую группу с ключами можно удалить вместе с ключами: «Удалить группу и ключи» в панели,
  `kaskadctl gw group-del … --with-keys` и MCP. Раньше это заканчивалось отказом.
- На «Сводке» в «Выходы · час» видны и российские выходы — с серым значком «РФ».

*Прочее*

- «Адрес для клиентов» — только в «Настройки › Шлюз» (в «Домен и сайт» — ссылка на него). Если устройства подключаются
  по домену, там же есть «Вернуть на IP»: окно перечислит устройства, которым нужны новые настройки, и скажет, какие
  протоколы и дальше идут по домену. Если сервер видит только частный адрес, домен остаётся.
- «Домен и сайт»: «Проверка сайта» запускается сама — при открытии страницы и после смены шаблона.
- «Настройки › Хранение данных» → «Удалить историю активности»: с подтверждением и тем, сколько места освободится;
  хранение остаётся включённым, запись начинается заново.
- «Настройки › Проверка сервера» при выключенном расписании — без пустых строк, в пояснениях нет команд.
- Слова состояния — те же, что в панели: `kaskadctl host health` и бот говорят «Всё в норме», «Есть предупреждения»,
  «Требует внимания», как «Здоровье сервера»; шапка SSH-меню — словами «Сводки» и «Здоровья сервера».
- Поле поиска в шапке — «Поиск по панели».

*In English.* **3.3.7.12 — a new "Overview" with the server score, "Users" as a table, "Issue settings" in one window, the port when installing a protocol, Russian groups in the common card**

*Users*

- The "Users" list is a table with the columns "Activity · day", "Online", "Protocols" and "Route". The state of a
  user is a label at the name, who is online — dots. The activity line is longer and has no traffic label.
- The columns "Activity · day", "Protocols" and "Route" fold with a click on the heading, and by themselves in a narrow
  window ("Route" first, then "Protocols"). The choice is kept in this browser.
- A user's row has the QR code, adding a device and "⋯" (deleting is there), the pause is a switch on the left. "Off"
  is now "Paused" — in the label, in the menu and in the filter.
- Text size: "A A A" in the panel header ("Aa" on a phone) — smaller, normal, larger. The whole panel changes, the
  choice is kept in this browser and does not go to the server. The same choice is "Text size" in "Settings ›
  Appearance".
- The "Activity chart" in "30 days" splits the time into days by the time zone of the server, not of the browser.

*Issue settings*

- "Issue settings" is one window with the tabs "Subscription (updates itself)" and "Static key". The device is chosen
  at the top and stays when the tab changes. The subscription has a "Platform" row and the apps from the panel's
  catalog, the recommended one first. The subscription address is not on the screen until you press "QR code" or
  "Copy"; the next time the window opens it is hidden again. A subscription that is off is turned on right there.
- The "Link for apps" window shows the apps in the same list, the address only on a press.
- The apps have no triangles any more — neither in "Static key", nor on the user's page, nor in the quick setup. The
  notes of an app (is it free, is it in the Russian App Store, is it checked) are a grey line under its name, the
  warning about fakes in the store is one line above the list. The note of a pair "platform and protocol" is grey
  under the heading "Install the app", together with the link to the guide. Notes that repeated each other are gone.

*Protocols*

- Above the "Protocols" list there is a diagram "Devices → Server → Exits". Each protocol is a row: the dots of the
  devices and how many of them are online, the port and "Used for". A click opens the row: a description and the
  action buttons, no "⋯"; deleting and restarting ask for a confirmation right there, in the row.
- The protocol install window offers a free port at once. The options: "Recommended", "Previous" (the port and the
  keys of the last install — the settings given out keep working), "Nearest free", "Random free" and "Your own port";
  the button says which port will be taken, for example "Install on 1195". Your own port is checked as you type it:
  "free on the server" or what holds it. If the previous port is taken, the window says that the devices of this
  protocol will need new settings.
- The service ports of Kaskad now count as taken — when installing, when changing a port and in the quick setup; they
  used to look free, but a protocol could not work on them. The port of a protocol that is off says so: a protocol that
  is off now holds it.
- A new protocol goes to the end of the list, the installed ones keep their places (the browser remembers the order).

*Overview and server check*

- "Overview" is built anew. "Summary": the state of the server — a web of the links, words ("Working normally",
  "Working, with warnings", "Needs attention", with the gateway off — "Gateway is off") and the server score; on the
  right — "30 days"; below — the server traffic for the day and for 7 days, "Exits · hour", the server health and the
  events. There is no count of remarks any more: only the lines about failures and about what waits for your action
  stay.
- The "Server score" goes from 0 to 1000. A click on it opens a window: a web of "usual" and "fresh", what changed
  since the previous check, the total by checks, "Why the total is not higher" and "How the score is counted". The
  score is in the panel only.
- In the first 12 hours of a new server the total is marked "provisional": the network and the packet loss are still
  being measured and are left out of the total; how many hours there are is in "Why the total is not higher". The
  links with no reference servers yet have "≈" on the big web; "How the score is counted" says which links are checked
  and against which references.
- "Server health": every metric has a row for the day with its threshold, a number and what to do.
- "Check schedule" and the common speed test (it was in "Exits › Groups") are now in "Settings › Server check"; the
  old links lead there. "Overview › Server check" keeps "Now" and "History".
- "Links": a link with no value has a short reason instead of "—" ("awaiting probes", "not measured yet", "under load"
  and others), the full text is in the tooltip. While the history is short, the dots of the measurements show and
  when "usual" will appear.
- "Latency" and "Jitter" on "Now" no longer say "awaiting probes" while the probes run; the latency curve and "usual"
  for them are there too — for the history already collected as well.
- The DNS test of the server check, where nobody uses the gateway (no protocol is on), goes through the server's usual
  DNS and no longer writes an error every time.

*Exits and Russian groups*

- "All exits": the columns "Type", "Latency", "Group" and "Activity" fold the same way as in "Users"; the "Latency" of
  a working exit is the last one measured, not "—". In "Exits · hour" the name of an exit is seen in full.
- A Russian exit is called by its name everywhere, not by a service number — in "Russian groups", in the key window
  and in `kaskadctl`.
- "Groups": "Delete group" is in the "⋯" of the card header, and it can be pressed even with unsaved edits (the window
  warns that they will be lost). The "⋯" of an exit has "Remove from the group". The rare switches — night
  rebalancing, cutting the connections, "Per connection", "New and moved exits" — are under "More"; "More" opens by
  itself if one of them is on.
- "Russian groups" have the same card as the foreign groups: the "RU" badge, what works now, a button of their own to
  add a key and the block "About the group". "Night rebalancing" of a Russian group is in sight: with two keys in a tier
  and a new way of choosing, a hint says that new devices are spread at once and the connected ones move at night (or
  stay on their key if the night one is off). "Groups" no longer has the Russian groups — there is a link row "Russian
  groups" there.
- The last Russian group with keys can be deleted together with its keys: "Delete group and keys" in the panel,
  `kaskadctl gw group-del … --with-keys` and MCP. It used to end with a refusal.
- In "Exits · hour" of the "Summary" the Russian exits are seen too — with a grey "RU" badge.

*Other*

- "Client address" is only in "Settings › Gateway" ("Domain and site" has a link to it). If the devices connect by
  the domain, there is "Back to IP" there too: the window lists the devices that need new settings and says which
  protocols keep going by the domain. If the server sees only a private address, the domain stays.
- "Domain and site": "Site check" runs by itself — when the page opens and after the template changes.
- "Settings › Data storage" → "Delete activity history": with a confirmation and how much space is freed; the storage
  stays on, the recording starts anew.
- "Settings › Server check" with the schedule off has no empty lines, and its texts have no commands.
- The words of the state are those of the panel: `kaskadctl host health` and the bot say "All normal", "There are
  warnings", "Needs attention", like "Server health"; the header of the SSH menu uses the words of "Summary" and "Server
  health".
- The search field in the header is "Search the panel".

**3.3.7.11 — «Пользователи» и «Выходы» раз в 5 секунд, «Вернуть как было» с доменом и сертификатом, перенос в российскую группу без ошибки, «График активности» в часах**

- Разделы «Пользователи» и «Выходы» обновляются сами, пока вкладка панели открыта: кто в сети, линия активности, объём
  за сутки и линии выходов — не реже раза в 5 секунд (без открытой панели сервер собирает данные в прежнем темпе).
  Состояние выхода, как и раньше, проверяется раз в 10 секунд. История активности не зависит от того, открыта ли
  панель. Перезагружать страницу не нужно.
- «Вернуть как было» в «Настройках» (и `kaskadctl backup undo`) после загрузки копии с другим доменом возвращает и домен
  этого сервера: сертификат, который остался на диске, снова в работе, сайт на домене включается, если был, VLESS снова
  идёт через TLS (или через Reality, если так было до загрузки), SSTP и OpenConnect снова на сертификате домена, если
  копия загружена уже на этой версии. Новый сертификат при этом не запрашивается; если на диске его больше нет или он
  истёк, заметка скажет выпустить его заново. Просьба выдать устройствам настройки заново из-за VLESS или Hysteria2
  появляется, только если их настройки и правда изменились. То же — когда загрузка копии не удалась и сервер сам
  возвращает прежние настройки. Копия с другого сервера, как и раньше, сама ничего не переключает. Загрузка копии
  и «Вернуть как было» больше не сбрасывают выбор движка AmneziaWG этого сервера (модуль ядра или программа).
- Перенос выхода в российскую группу больше не обрывается ошибкой «Неверный id выхода». Если один и тот же ключ лежит и
  среди зарубежных, и среди российских выходов, его двойник не попадает в группы и графики и не мешает сохранять
  группы; двойник, оставшийся от прошлых версий, убирается сам. Пока идёт перенос (или «Вернуть как было»), в ленте
  больше не появляется ложное «Выход «…» выключен».
- `kaskadctl gw exits` показывает и российские выходы — отдельным блоком «Российские выходы»; список зарубежных
  выходов прежний.
- «Российские сайты» → «Выбрать пользователей…»: если выбор того же пользователя успели изменить в другом окне или
  командой `kaskadctl rules ru-via`, сохранение ничего не затирает — панель скажет об этом и покажет текущий выбор.
- Лента и бот говорят о переключении уровней выходов без лишних повторов: пока устройства ждут возврата на основной
  уровень, новый короткий сбой не даёт второго «Переход с уровня …», а у группы без устройств возврат тоже сказан —
  «Снова основной уровень». В ленте у событий выхода стоит его имя, а не служебный номер.
- После добавления выхода AmneziaWG в ленте больше не появляется «Маршрутизация шлюза … восстановлена»: маршрут нового
  выхода сразу встаёт на своё место.
- Бот не присылает сообщение о сбое связи короче минуты (раньше приходило «… (0 мин)»); в ленте такой сбой виден, как и
  раньше.
- «График активности» (пункт в «⋯» у пользователя или устройства или нажатие на линию): в режиме «7 дней» подписан
  каждый день подряд, в режиме «Сутки» подписи идут ровно через 4 часа; время на связи — в часах («423 ч 5 мин», а не
  «17 д 15 ч»), в строке устройства — часы без минут, без обрезки. Нажатие на линию выхода в «Выходах» открывает окно
  выхода сразу на части «Графики».
- В окне «Поделиться» размер ролика указан пределом — «до 0,4 МБ», а не примерно. Карточка «От вашего устройства до
  сервера», если в это время идёт проверка сервера, отвечает прямо: «Идёт проверка сервера — замер подождёт её».
- Если когда-нибудь вернуться на эту версию с более новой, события новой версии в ленте и в боте будут словами, а не
  служебным ключом.

*In English.* **3.3.7.11 — "Users" and "Exits" every 5 seconds, "Undo" brings back the domain and the certificate, a move into a Russian group without an error, the "Activity chart" in hours**

- The "Users" and "Exits" sections update by themselves while the panel tab is open: who is online, the activity line,
  the day's traffic and the lines of the exits at least every 5 seconds (with no panel open the server collects at the
  usual pace). The state of an exit is still checked every 10 seconds. The activity history is the same whether the
  panel is open or not. There is no need to reload the page.
- "Undo" in "Settings" (and `kaskadctl backup undo`) after uploading a backup with another domain brings back this
  server's domain too: the certificate still on the disk is in use again, the site on the domain is turned on if it was
  there, VLESS goes through TLS again (or through Reality, if so it was before the upload), SSTP and OpenConnect are on
  the domain certificate again if the backup was uploaded on this version already. No new certificate is requested; if
  it is no longer on the disk or has expired, a note says to issue it again. The request to give the devices new
  settings because of VLESS or Hysteria2 shows up only if their settings really changed. The same goes when an upload
  fails and the server brings back the previous settings by itself. A backup of another server, as before, switches
  nothing by itself. Uploading a backup and "Undo" no longer reset this server's choice of the AmneziaWG engine (the
  kernel module or the program).
- Moving an exit into a Russian group no longer ends with the error "Wrong exit id". If the same key is both among the
  foreign and among the Russian exits, its double gets into no group and no chart and does not stop the groups from
  being saved; a double left by earlier versions goes away by itself. While a move (or "Undo") is under way, the feed
  no longer shows a false "Exit “…” is turned off".
- `kaskadctl gw exits` shows the Russian exits too — in a block of their own, "Russian exits"; the list of the foreign
  exits is as before.
- "Russian sites" → "Choose users…": if the choice of the same user was changed in another window or by
  `kaskadctl rules ru-via`, saving overwrites nothing — the panel says so and shows the current choice.
- The feed and the bot speak of switching the levels of exits without extra repeats: while the devices wait to return to
  the primary level, a new short failure does not give a second "Switched from level …", and for a group with no
  devices the return is said too — "Back on the primary level". In the feed the events of an exit have its name, not a
  service number.
- After an AmneziaWG exit is added, the feed no longer shows "Gateway routing … restored": the route of the new exit
  takes its place at once.
- The bot does not send a message about a connection failure shorter than a minute (it used to say "… (0 min)"); the
  feed shows such a failure as before.
- "Activity chart" (an item in "⋯" of a user or a device, or a tap on the line): in "7 days" every day in a row has its
  label, in "Day" the labels go exactly every 4 hours; the time online is in hours ("423 h 5 min", not "17 d 15 h"),
  in a device's row hours without minutes, never cut off. A tap on the line of an exit in "Exits" opens the exit's
  window right at "Charts".
- In the "Share" window the size of the clip is given as a bound — "up to 0.4 MB", not an estimate. The card "From
  your device to the server", while a server check is running, says it plainly: "A server check is running — the test
  will wait for it".
- If you ever go back to this version from a newer one, the events of the newer version in the feed and in the bot are
  words, not a service key.

**3.3.7.10 — «Пользователи», подписка со всеми протоколами, выбор при QR, российские сайты через свой роутер, «Поделиться», замер от устройства до сервера**

- «Люди» теперь «Пользователи»: раздел панели называется «Пользователи и устройства», а слово «пользователь» стоит во
  всех текстах панели, SSH-меню, бота и командной строки, на русском и английском. Команды и адреса не менялись.
- Подписка пользователя отдаёт все протоколы сервера: к VLESS и Hysteria2 добавились AmneziaWG и WireGuard. Ссылка та
  же — приложение получит новые ключи при следующем обновлении, добавлять подписку заново не нужно. VLESS и Hysteria2
  берут v2RayTun, Hiddify, v2rayN, Streisand и incy, AmneziaWG и WireGuard — incy на телефоне; приложение, которое
  какой-то протокол не знает, просто пропускает его строки.
- В подписке — ключи всех устройств пользователя, в имени каждой записи есть устройство, например «goKaskad PRO ·
  AmneziaWG 2.0 · Телефон». Ключ AmneziaWG или WireGuard работает на одном устройстве — на телефоне выбирайте запись
  своего телефона.
- Кнопка QR у пользователя и у устройства открывает выбор: «Подписка (обновляется сама)» — сменятся ключи или
  настройки, приложение подтянет новые само; «Статический ключ» — QR или файл, добавить один раз. Если подписке нечего
  отдать (например, у устройства только SOCKS5 или L2TP), сразу открывается статический ключ.
- Когда приложение само обновляет подписку, это не считается выдачей настроек: пометка «ждут новых настроек» остаётся
  до настоящей выдачи, а протокол не подозревается в закрытом порте зря.
- Разделы «Пользователи» и «Выходы» обновляются сами, пока вкладка панели открыта: линия активности и объём за сутки —
  примерно раз в 10 секунд, линии выходов — раз в минуту. Перезагружать страницу не нужно.
- Новые строки списка «Пользователи»: устройства — ветками под пользователем, у имени пользователя — число его
  устройств, система устройства — под его именем. На телефоне устройства раскрываются под пользователем по нажатию на
  «N из M»; раскрытое не сворачивается, когда список обновляется.
- Российские сайты выбранных пользователей могут идти через ваш роутер или сервер в России, а не напрямую с этого
  сервера. Российская группа выходов создаётся в «Выходы › Российские группы»: каждый ключ — свой шаг по порядку, а
  если ни один не отвечает — напрямую с сервера. Кому через какую группу, выбирается в «Правилах», блок «Российские
  сайты» → «Выбрать пользователей…»; выбор действует у пользователей с профилем «Россия напрямую», остальным —
  напрямую с сервера, как раньше. Эти соединения увидит интернет-провайдер роутера или сервера в России. В SSH-меню
  выбор виден в карточке пользователя, задать его можно и командой `kaskadctl rules ru-via`.
- Бот ходит в Telegram через выходы группы — так он работает и там, где Telegram закрыт, например на сервере в России.
  Группа выбирается в «Настройки › Бот и ИИ-агент» → «Как бот ходит в Telegram», там же можно выбрать «Напрямую»; по
  умолчанию, как и раньше, — «Основная». Если выходы группы не отвечают, а напрямую Telegram открывается, бот временно
  ходит напрямую и сам возвращается к выходам. Как бот ходит сейчас, сказано словами в панели, в SSH-меню бота и
  командой `kaskadctl bot proxy`.
- Когда бот спрашивает согласия на шаг, после которого устройствам понадобятся новые настройки, «Да» относится именно
  к названным устройствам: если с тех пор устройства поменялись, кнопка ничего не делает и бот спрашивает заново.
- «Поделиться» заработало. В «Обзор › Проверка сервера › Сейчас» кнопка открывает окно, где собирается ролик на 15
  секунд (GIF) или картинка (PNG) с цифрами последней проверки: квадрат или пост, тёмная или светлая тема, русский или
  английский. IP, домен и имя сервера в кадр не попадают; тариф, страну и модель процессора можно добавить галочками.
  Рядом с датой — время проверки по UTC и по Москве; под скачиванием и отдачей видно, до какой точки мерили, под
  откликом и потерями — до каких DNS сервер отправлял пинг. В боте — кнопка «📤 Поделиться проверкой» на экране
  «💻 Система» и команда `/share`: бот присылает ссылку, которая открывает это окно в панели. Если проверка показала,
  что сервер заметно хуже, чем обычно, бот об этом пишет.
- В «Обзор › Проверка сервера › Сейчас» появилась карточка «От вашего устройства до сервера»: кнопка «Проверить» за
  ≈ 20 секунд меряет отклик, скачивание и отдачу между вашим браузером и сервером и показывает, насколько растёт
  отклик под нагрузкой. Это замер пути, а не оценка самого сервера. Сколько трафика уйдёт, написано у кнопки, в
  мобильной сети панель спросит ещё раз; число проверок за час и за сутки ограничено, история хранится только на этом
  устройстве. Замер работает, когда панель открыта и по IP, и по домену.

*In English.* **3.3.7.10 — "Users", a subscription with every protocol, a choice at the QR button, Russian sites through your own router, "Share", a test from your device to the server**

- "People" are "Users" now: the panel section is called "Users & devices", and the word "user" is used in every text of
  the panel, the SSH menu, the bot and the command line, in Russian and in English. Commands and addresses did not
  change.
- A user's subscription gives every protocol of the server: AmneziaWG and WireGuard joined VLESS and Hysteria2. The link
  is the same — the app gets the new keys on its next refresh, there is no need to add the subscription again. VLESS
  and Hysteria2 are taken by v2RayTun, Hiddify, v2rayN, Streisand and incy, AmneziaWG and WireGuard by incy on a phone;
  an app that does not know a protocol just skips its lines.
- The subscription holds the keys of all the user's devices, and the name of each entry has its device, for example
  "goKaskad PRO · AmneziaWG 2.0 · Phone". An AmneziaWG or WireGuard key works on one device — on a phone pick the entry
  of that phone.
- The QR button of a user and of a device opens a choice: "Subscription (updates itself)" — if keys or settings change,
  the app picks up the new ones by itself; "Static key" — a QR code or a file, added once. If the subscription has
  nothing to give (for example, the device has only SOCKS5 or L2TP), the static key opens at once.
- When an app refreshes the subscription by itself, it does not count as giving out the settings: the mark "waiting for
  new settings" stays until they are really given out, and the protocol is not suspected of a closed port for nothing.
- The "Users" and "Exits" sections update by themselves while the panel tab is open: the activity line and the day's
  traffic about every 10 seconds, the lines of the exits once a minute. There is no need to reload the page.
- New rows of the "Users" list: devices are branches under their user, the user's name shows the number of devices, the
  device's system is under its name. On a phone the devices open under the user with a tap on "N of M"; what is open
  stays open when the list updates.
- The Russian sites of selected users can go through your own router or a server in Russia instead of straight from
  this server. A Russian group of exits is made in "Exits › Russian groups": each key is its own step in order, and if
  none answers — directly from the server. Who goes through which group is chosen in "Routing rules", the "Russian
  sites" block → "Choose users…"; the choice works for users with the "Russian sites direct" profile, the others go directly
  from the server as before. The internet provider of the router or of the server in Russia sees these connections. In
  the SSH menu the choice is shown in the user's card, and the command `kaskadctl rules ru-via` can set it too.
- The bot reaches Telegram through the exits of a group, so it works where Telegram is blocked too, for example on a
  server in Russia. The group is chosen in "Settings › Bot and AI agent" → "How the bot reaches Telegram", where you
  can also pick "Directly"; by default, as before, it is "Main". If the exits of the group do not answer while
  Telegram opens directly, the bot goes directly for a while and returns to the exits by itself. How the bot goes now
  is said in words in the panel, in the bot's SSH menu and by `kaskadctl bot proxy`.
- When the bot asks for a yes to a step after which devices will need new settings, "Yes" is about exactly the devices
  it named: if the devices have changed since, the button does nothing and the bot asks again.
- "Share" works now. In "Overview › Server check › Now" the button opens a window that makes a 15-second clip (GIF) or
  a picture (PNG) with the numbers of the latest check: square or post, dark or light theme, Russian or English. The
  IP, the domain and the name of the server never get into the frame; the tariff, the country and the processor model
  can be added with switches. Next to the date is the time of the check in UTC and in Moscow time; under download and
  upload you see which point was measured, under latency and loss — which DNS the server pinged. In the bot — the
  button "📤 Share the check" on the "💻 System" screen and the command `/share`: the bot sends a link that opens this
  window in the panel. If a check shows that the server is clearly worse than usual, the bot says so.
- "Overview › Server check › Now" has a new card "From your device to the server": the button "Run test" measures in
  about 20 seconds the latency, download and upload between your browser and the server and shows how much the latency
  grows under load. It measures the path, not the server itself. How much traffic it takes is written next to the
  button, on a mobile network the panel asks once more; the number of tests per hour and per day is limited, and the
  history is kept only on this device. The test works with the panel open both by IP and by domain.

**3.3.7.9 — история активности людей, российские выходы, окна VLESS по макету**

- Линия активности в «Людях» теперь рисуется по настоящим данным. Сервер сам копит историю: когда устройство было на
  связи и сколько трафика прошло — по 5 минут за сутки, по часу за 30 дней, итоги по дням за 400 дней. Адреса, сайты и
  отдельные соединения не записываются. История видна только администратору, страница человека её не показывает.
  Выключить и стереть — «Настройки › Хранение данных», «Хранить историю активности». Посмотреть из командной строки:
  `kaskadctl gw activity <человек|устройство>`.
- После обновления история начинается с нуля. Прежние графики выходов и «Проверка сервера» остаются как были.
- Российские выходы проверяются без частых обращений к сайтам — по времени соединения. Сообщения бота о них называют
  ключи по именам, а короткие пропадания собираются в одну сводку. О долгом сбое российской сети сервера бот пишет один
  раз. Выбор российской группы для людей появится в следующих версиях.
- Если выход AWG с именем хоста перестал отвечать, Kaskad сам заново узнаёт его адрес — не чаще раза в 5 минут.
- Окна VLESS — как в макете: имена устройств видны сразу, окна сайта короче. «Убрать домен» и «Выключить сайт» —
  красной кнопкой, как и без VLESS. На телефоне в списке протоколов виден режим VLESS.

*In English.* **3.3.7.9 — the history of people's activity, Russian exits, VLESS windows as designed**

- The activity line in "People" now shows real data. The server keeps the history itself: when a device was connected
  and how much traffic went through — every 5 minutes for a day, every hour for 30 days, daily totals for 400 days.
  Addresses, sites and single connections are not written. Only the admin sees the history, the person's page does not
  show it. To turn it off and erase it — "Settings › Data storage", "Keep activity history". To view it from the
  command line: `kaskadctl gw activity <person|device>`.
- After the update the history starts from zero. The exits' charts and "Server check" stay as they were.
- Russian exits are checked without frequent requests to sites — by the time of the connection. The bot's messages about
  them name the keys, and short outages come as one summary. About a long outage of the server's Russian network the bot
  writes once. Choosing a Russian group for people comes in the next versions.
- If an AWG exit with a host name stops answering, Kaskad looks up its address again by itself — not more than once in
  5 minutes.
- The VLESS windows are as designed: device names are seen at once, the site windows are shorter. "Remove the domain"
  and "Turn off the site" have a red button, as without VLESS. On a phone the protocols list shows the VLESS mode.

**3.3.7.8 — VLESS: свой сертификат (TLS) по умолчанию**

- Новая установка VLESS на сервере с доменом и сертификатом сама включает сайт на домене: VLESS работает в TLS со
  своим доменом на 443. Без домена — Reality, а когда домен и сертификат появятся и ссылок ещё никто не получал, VLESS
  перейдёт на TLS сам. Если ссылки уже выданы, Kaskad только рекомендует переход: называет устройства и говорит, как
  перейти, а цена предупреждает, что сайт на домене включится вместе с переходом.
- «Маскировка VLESS» в SSH-меню (17 → 1 → VLESS) вместо «Сменить сайт маскировки» и «Режим по сайту узла»:
  «1) Свой сертификат (TLS) — рекомендуем» и «2) Reality». По умолчанию предлагается текущий режим. Если TLS сейчас
  нельзя, пункт 1 называет причину и что исправить.
- В панели — окно «Маскировка VLESS» (Протоколы → VLESS → «Маскировка…»): свой сертификат первым, ниже Reality,
  цена — до нажатия. Режим — в имени карточки («VLESS · TLS» / «VLESS · Reality»), причина Reality — строкой под
  ним, в раскрытой — кнопка, которая устраняет причину, или рекомендация перейти на TLS с ценой. «Режим по сайту
  узла» убран.
- Мастер установки на шаге «Домен» включает сайт по «Дальше» — VLESS переходит на TLS; «Не включать сайт»
  оставляет Reality с согласием. Есть устройства VLESS — сначала цена: кому выдать ссылки заново.
- Reality при возможном TLS — сознательный выбор: сначала сайт маскировки, затем текст рисков и «Понимаю риски».
  Согласие записывается. Бот согласия не даёт: он показывает режим, причину и рекомендацию, а переключать — в панели
  или SSH-меню.
- Включение и выключение сайта, «Убрать домен» (в панели, боте и SSH-меню), переход между TLS и Reality, шаг
  мастера «сайт» сначала называют цену: кому придётся выдать ссылки VLESS заново. Без согласия ничего не меняется.
- Если смена домена не удалась и откат не вернул VLESS на прежние ссылки, Kaskad так и говорит и называет, кому выдать
  ссылки заново.
- Серверы после обновления работают как раньше: режим VLESS не меняется, пока вы его не выберете.

*In English.* **3.3.7.8 — VLESS: own certificate (TLS) by default**

- A new install of VLESS on a server with a domain and its certificate turns on the site on the domain by itself:
  VLESS works in TLS with its own domain on 443. Without a domain — Reality; when the domain and the certificate come
  and nobody has got links yet, VLESS goes to TLS by itself. If links are given out already, Kaskad only recommends the
  switch: it names the devices and says how to switch, and the price warns that the site on the domain goes on with
  the switch.
- “VLESS masking” in the SSH menu (17 → 1 → VLESS) instead of “Change masking site” and “Match the mode to the
  server’s site”: “1) Own certificate (TLS) — recommended” and “2) Reality”. The current mode is the default. If TLS
  isn’t possible now, item 1 names the reason and what to fix.
- In the panel — the “VLESS masking” window (Protocols → VLESS → “Masking…”): own certificate first, Reality below,
  the price before you press. The mode is in the card’s name (“VLESS · TLS” / “VLESS · Reality”), the reason for
  Reality is a line under it; the open card has a button that removes the reason or the recommendation to switch to
  TLS with its price. “Match the mode to the server’s site” is gone.
- The setup wizard turns the site on at the “Domain” step on “Next” — VLESS moves to TLS; “Don’t turn on the site”
  keeps Reality with the consent. With VLESS devices the price comes first: whom to give the links again.
- Reality while TLS is possible is a choice made on purpose: the masking site first, then the text of the risks and
  “I understand the risks”. The consent is recorded. The bot gives no consent: it shows the mode, the reason and the
  recommendation, and the switch is in the panel or the SSH menu.
- Switching the site on or off, “Remove the domain” (in the panel, the bot and the SSH menu), moving
  between TLS and Reality, the wizard step “site” name the price first: who will need the VLESS links again. Without a
  yes nothing changes.
- If a change of the domain fails and the undo does not bring VLESS back to its old links, Kaskad says so and names
  whom to give the links again.
- Servers work as before after the update: the VLESS mode does not change until you choose it.

**3.3.7.7 — новый вид панели и проверка сервера**

- Панель в новом виде: у каждого раздела своё меню второго уровня. «Обзор» собирает главное на одном экране.
  «Настройки» разложены по частям.
- «Люди» и «Все выходы» — плотные таблицы: свёрнутая строка, раскрытие по нажатию. В строке — линия активности за сутки.
  Можно выбрать плотность и показать только работающие или только с проблемой. «Группы» тоже показаны строками.
- Пометка ⚠РФ показана один раз — в «Списках».
- Новое — проверка сервера: процессор, память, диск, канал и сеть. Быстрая или полная проверка запускается кнопкой
  «Проверить сейчас» в «Обзор › Проверка сервера», в SSH-меню (пункт 22 «Нагрузка и сеть сервера» → «Проверить
  сервер»), командой `kaskadctl host bench` и из MCP (`host_bench`).
  - Каждое звено сравнивается с тем, как обычно работает этот же сервер: «в целом 100 от обычного» — значит, как
    всегда. Сравнение появляется, когда накопятся 3 дня истории. Порог отметок ▲/▼ задаётся в «Настройки › Проверка
    сервера».
  - Проверки можно поставить в расписание по дням и времени: в панели, в SSH-меню («Расписание проверок») и командой
    `kaskadctl host bench schedule`. В «Истории проверок» — каждая проверка подробно, сравнение двух и выгрузка.
  - Бот сообщает, когда проверка закончилась и когда проверки по расписанию пропущены, потому что сервер был занят.
  - Для тестов процессора, памяти и диска нужны программы sysbench и fio, для замера отдачи до точек провайдеров —
    iperf3. Если их нет, Kaskad спросит, ставить ли их; без согласия ничего не ставит. Проверка по расписанию
    программы не устанавливает.
  - Кнопка «Поделиться» заработает в версии 3.3.7.10.
- Сборка модуля ядра AmneziaWG при нехватке памяти теперь честно об этом говорит и сохраняет журнал сборки. Мы рекомендуем
  сервер от 2 ГБ памяти.
- Старые ссылки на разделы панели ведут на новые места.

*In English.* **3.3.7.7 — a new panel look and the server check**

- The panel has a new look: each section has its own second-level menu. "Overview" puts the main things on one screen.
  "Settings" are split into parts.
- "People" and "All exits" are dense tables: a collapsed row that opens on a tap, with a one-day activity line in the
  row. You can pick the density and show only the working ones or only the ones with a problem. "Groups" are shown as
  rows too.
- The ⚠RU mark is shown once, in "Lists".
- New: the server check — processor, memory, disk, channel and network. A quick or a full check starts with "Check
  now" in "Overview › Server check", in the SSH menu (item 22 "Server load & network" → "Check the server"), with
  `kaskadctl host bench` and from MCP (`host_bench`).
  - Each link is compared with how this same server usually works: "overall 100 of usual" means as always. The
    comparison appears after 3 days of history. The ▲/▼ mark threshold is set in "Settings › Server check".
  - Checks can be put on a schedule by days and time: in the panel, in the SSH menu ("Check schedule") and with
    `kaskadctl host bench schedule`. "Check history" shows each check in detail, compares two checks and exports
    them.
  - The bot tells you when a check has ended and when scheduled checks were skipped because the server was busy.
  - The processor, memory and disk tests need the programs sysbench and fio, the upload test to the points of the
    providers needs iperf3. If they are missing, Kaskad asks whether to install them; without a yes it installs
    nothing. A scheduled check never installs programs.
  - The "Share" button starts working in version 3.3.7.10.
- When there is not enough memory to build the AmneziaWG kernel module, Kaskad now says so plainly and keeps the build
  log. We recommend a server with 2 GB of memory or more.
- Old links to panel sections lead to their new places.

**3.3.7.6 — быстрая настройка снова с оформлением**

- В 3.3.7.5 мастер быстрой настройки на новых серверах открывался без оформления: не загружались шрифты, цвета и
  часть кнопок. Мастер брал общие файлы панели с корня порта, а 3.3.7.5 закрыл корень от сканеров. Теперь, пока мастер
  открыт, сервер отдаёт ему только эти файлы. Сама панель и всё остальное на корне порта по-прежнему не открываются.
- Если мастер уже открылся без оформления — обновите Kaskad и откройте быструю настройку заново из меню `gokaskad`.

*In English.* **3.3.7.6 — the quick setup has its look again**

- In 3.3.7.5 the quick setup wizard on new servers opened without its look: fonts, colors and some buttons did not
  load. The wizard took the shared files of the panel from the root of the port, and 3.3.7.5 closed the root to
  scanners. Now, while the wizard is open, the server gives it only these files. The panel itself and everything else
  at the root of the port still do not open.
- If the wizard has already opened without its look, update Kaskad and open the quick setup again from the `gokaskad`
  menu.

**3.3.7.5 — адрес панели с секретным путём**

Доступ к панели из интернета по порту теперь тоже открывается только по секретному адресу — так же, как панель на
домене: `https://адрес:порт/app-…/`. По прежнему адресу без пути — корень порта, страница входа, файлы панели —
отвечает обычная страница «не найдено», и по ней не видно, что там панель. Если доступ из интернета был включён, после
обновления старый адрес без пути сразу перестаёт открываться; новый — в меню сервера (пункт 18 и шапка главного меню:
F1 или «п» — показать целиком) и в `kaskadctl panel status --show`. Войти в панель после обновления нужно заново.
Страницы людей и выданные им ссылки работают как раньше.

- Ссылки людей — страницы, подписки для приложений, QR-коды, ссылки в боте и в меню — с сайтом на домене теперь
  строятся на домене. Уже выданные ссылки с портом открываются, пока включён запасной вход по порту; «Выключить
  запасной вход» предупреждает, что они перестанут открываться. Без домена панель и ссылки людей — по порту, на
  сертификате Let’s Encrypt для IP-адреса, если он выпущен; иначе — на самоподписанном.
- «Сменить домен» и «Убрать домен» предупреждают, что ссылки людей на домене перестанут открываться и людям нужно
  выдать новые. Если вход по порту выключен, «Убрать домен» сначала включает его — иначе у панели и у людей не
  останется адреса.
- На новой установке вход по порту выключается сам — после первого входа администратора в панель через домен и только
  если ни одной ссылки людей с портом ещё не выдавалось. Иначе он остаётся, а «Адрес панели» подсказывает, что его
  можно выключить. На обновлённых серверах он остаётся как был.

- У панели один секретный адрес. С сайтом на домене главный адрес — на домене, а вход по порту — запасной, по тому же
  секрету; «Сменить секретный адрес» меняет оба.
- В «Настройках» адрес панели показывает одна карточка «Адрес панели» (раздел «Доступ к панели»): маска, «Показать
  полностью», «Скопировать», «Сменить секретный адрес» и строка о запасном входе с кнопкой «Выключить запасной вход».
  Блок «Новый адрес панели» из карточки сертификата домена убран.
- Переключатели «на сертификате домена» для SSTP и OpenConnect есть и в карточках этих протоколов, в «Подробнее»: это
  та же настройка, что в «Настройках», с тем же предупреждением о настройках устройств.

*In English.* **3.3.7.5 — the panel address with a secret path**

Access to the panel from the internet by the port now also opens only at a secret address — just like the panel on the
domain: `https://address:port/app-…/`. The old address without the path — the root of the port, the login page, the
panel files — answers with an ordinary “not found” page that does not show a panel is there. If access from the
internet was on, the old address without the path stops opening right after the update; the new one is in the server
menu (item 18 and the head of the main menu: F1 or p shows it in full) and in `kaskadctl panel status --show`. Sign in
to the panel again after the update. People’s pages and the links given to them work as before.

- People’s links — pages, subscriptions for apps, QR codes, links in the bot and in the menu — are now built on the
  domain when the site on the domain is on. Links with the port given earlier keep opening while the backup entry by
  port is on; “Turn off the backup entry” warns that they stop opening. Without a domain the panel and people’s links
  are on the port, with a Let’s Encrypt certificate for the IP address if it was issued; otherwise a self-signed one.
- “Change domain” and “Remove domain” warn that people’s links on the domain stop opening and people need new ones.
  If the entry by the port is off, “Remove domain” switches it on first — otherwise neither the panel nor people keep
  an address.
- On a new install the entry by the port goes off by itself — after the admin’s first sign-in to the panel through the
  domain, and only if no people’s link with the port has been given yet. Otherwise it stays, and “Panel address”
  hints that it can be turned off. On updated servers it stays as it was.

- The panel has one secret address. With the site on the domain the main address is on the domain, and the entry by
  the port is a backup one under the same secret; “Change secret address” changes both.
- In “Settings” one card, “Panel address” (the “Panel access” section), shows the panel address: masked, “Show in
  full”, “Copy”, “Change secret address” and a line about the backup entry with “Turn off the backup entry”. The
  “New panel address” block is gone from the domain certificate card.
- The “on the domain certificate” switches for SSTP and OpenConnect are in the cards of these protocols too, under
  “Details”: the same setting as in “Settings”, with the same warning about device settings.

**3.3.7.4 — основа российских групп**

Внутри Kaskad готова основа российских групп. Включить их пока нельзя: выбор российской группы для человека или
устройства появится в следующих версиях, а в панели пункт «Российская» помечен «Появится в следующем обновлении». У
тех, кто обновляется, люди, группы, маршруты и ⚠РФ остаются как были.

Когда выбор появится:
- российские сайты человека или устройства пойдут через его российскую группу — выход в России или свой ключ,
  например домашний роутер; остальное — по его зарубежному маршруту;
- резерв — второй и третий ключ по уровням; если не отвечают все, российские сайты откроются напрямую с адреса
  сервера или закроются — как выбрано у группы;
- российский выход проверяется по российским адресам, без зарубежных;
- смена роутера закроет только открытые соединения xray через прежний роутер, сам xray не перезапускается;
- частота проверок группы — «Часто» или «Лениво»; у группы «Дом» по умолчанию «Часто», и пропавший домашний роутер
  заметен примерно за минуту.

*In English.* **3.3.7.4 — the groundwork of Russian groups**

The groundwork of Russian groups is inside Kaskad. They cannot be turned on yet: choosing a Russian group for a person
or a device comes in the next versions, and the “Russian” item in the panel is marked “Comes in the next update”. On
update, people, groups, routes and the ⚠RU marks stay as they were.

When the choice arrives:
- the Russian sites of a person or a device will go through their Russian group — an exit in Russia or your own key,
  for example a home router; the rest follows their foreign route;
- reserve — a second and a third key by tiers; if none answers, Russian sites open directly from the server’s address
  or are closed, as the group is set;
- a Russian exit is checked by Russian addresses, without foreign ones;
- changing the router closes only the open xray connections through the old router, xray itself does not restart;
- the group’s check frequency is “Often” or “Lazy”; a “Home” group defaults to “Often”, and a lost home router is
  noticed in about a minute.

**3.3.7.3 — панель: вёрстка, приложения incy и Karing, выход и отзыв доступа, карточки протоколов**

- Вёрстка панели по замечаниям. Подробности входа VLESS и Hysteria2 свёрнуты в «Подробнее»; строка журнала в
  карточке «не работает» — без служебных символов и не длиннее двух строк. Убраны пустоты в карточках «Протоколов»
  и в окне выдачи, «Настройки» — в одну колонку. На телефоне кнопки окон
  подписаны целиком, длинные имена в списках переносятся на вторую строку. Смена раздела закрывает открытые боковые
  панели.
- В списке приложений для подключения — incy и Karing там, где у них есть официальные сборки: VLESS на Android,
  Android TV, Windows, macOS и Linux, Hysteria2 на iOS, macOS, Android, Windows и Linux.
- «Выйти» закрывает сеанс на сервере, и только после ответа сервера панель показывает вход. Если ответа нет —
  панель говорит «Выход не подтверждён». После выхода на странице не остаётся данных сервера.
- Отзыв доступа доходит до уже открытых вкладок. Это срабатывает, когда вы:
  - выключили доступ из интернета;
  - включили «Пароль и в SSH-туннеле»;
  - задали первый пароль или сменили его в SSH-меню;
  - вышли в другой вкладке;
  - закрыли мастер быстрой установки;
  - сменили секретный путь или домен панели за nginx.

  Вкладка с доступом по старым правилам сразу перестаёт получать живые данные, а её запросы больше не выполняются.
- Карточки протоколов точнее называют причину. Если порт 443/udp занят чужой программой, карточка Hysteria2 говорит
  об этом, а VLESS и SOCKS5 больше не пишут «порт 443/tcp занят». Если у Hysteria2 нет файла сертификата, он не
  читается, к нему не подходит ключ или вышел срок, карточка показывает «не работает» — и на «Обзоре» тоже — и
  предлагает кнопку «Применить настройки»: сервер запишет сертификат заново и перезапустит Xray шлюза. Если сертификат
  остался тем же, ключи устройств прежние; если сменился — панель покажет, кому выдать ключи заново.
  Если сертификат домена и это не помогло — продлите его в «Настройки → Домен и сайт».

*In English.* **3.3.7.3 — the panel: layout, the incy and Karing apps, sign-out and revoked access, protocol cards**

- The panel layout after the review. The details of the VLESS and Hysteria2 inbounds are folded under “Details”; the log
  line on a “not working” card has no control characters and takes at most two lines. The empty gaps in the Protocols
  cards and in the issue window are gone, and Settings is one column. On a phone the
  dialog buttons show their whole labels, and long names in lists wrap to a second line. Switching sections closes
  the side panels that are open.
- The list of apps to connect with has incy and Karing where they have official builds: VLESS on Android,
  Android TV, Windows, macOS and Linux, Hysteria2 on iOS, macOS, Android, Windows and Linux.
- “Sign out” ends the session on the server, and the panel shows the login only after the server answers. With no
  answer, the panel says “Sign-out not confirmed”. After signing out, no server data stays on the page.
- Revoked access reaches tabs that are already open. This works when you:
  - turn the access from the internet off;
  - turn on “Password in SSH tunnel too”;
  - set the first password or change it in the SSH menu;
  - sign out in another tab;
  - close the quick setup wizard;
  - change the secret path or the domain of the panel behind nginx.

  A tab whose access came from the old rules stops getting live data at once, and its requests are no longer carried
  out.
- Protocol cards name the cause more precisely. When port 443/udp is taken by another program, the Hysteria2 card
  says so, and VLESS and SOCKS5 no longer say “port 443/tcp is taken”. When Hysteria2 has no certificate file, cannot
  read it, the key does not fit it or it has expired, the card shows “not working” (and so does the Overview) and
  offers an “Apply settings” button: the server writes the certificate again and restarts the gateway’s Xray. If the
  certificate stayed the same, the devices keep their keys; if it changed, the panel shows whom to give new keys. With
  the domain certificate, if that does not help, renew it in Settings → Domain and site.

**3.3.7.2 — исправление безопасности: копия настроек и DNS устройств**

- Копия настроек (`.kbk`) больше не может выполнить команды на сервере. Файлы мониторинга из копии раньше
  восстанавливались как есть, а SSH-меню и служба мониторинга читали их как скрипт. Теперь Kaskad берёт из них только
  адрес сервера и числа (интервал, порог, пауза между уведомлениями) и записывает своим форматом; файл без них не
  переносится — Kaskad говорит об этом при восстановлении. Файлы, которые уже лежат на сервере, проверяются при
  обновлении: лишние строки убираются, негодные файлы удаляются, всё записывается в журнал `/var/log/kaskad.log`.
- Восстановление копии с испорченным текстом больше не обрывается на полпути: вся копия проверяется до того, как
  что-то меняется, а любой сбой по дороге возвращает сервер как было — из копии на нём ничего не остаётся.
- Ключи ИИ-агентов из копии больше не переносятся сами: агент с таким ключом управляет сервером по SSH. Перенести их
  можно только явно — отметкой в окне «Загрузить копию» панели, ответом «2» на вопрос SSH-меню или флагом
  `kaskadctl backup import … --agents`; делайте это только со своей копией. «Вернуть как было» возвращает ключи точно.
- Имена и заметки серверов из копии и из прежних версий больше не обрезаются до 64 знаков. Файл имён, который копия
  привезла в 3.3.5–3.3.7, при обновлении очищается от служебных символов терминала.
- DNS устройств WireGuard, AmneziaWG, IKEv2, L2TP и других протоколов шлюза больше не уходит мимо выхода из-за того,
  что у кого-то другого маршрут «напрямую». Раньше общий DNS шлюза в этом случае мог спрашивать имена у 1.1.1.1 прямо
  с сервера для всех устройств. Теперь у устройств, которые сейчас идут напрямую, свой DNS (служба
  `kaskad-gw-dnsdirect`), а остальные спрашивают имена только через выход; нет живого выхода — их DNS молчит.
  Устройствам «напрямую» имена отдают DNS-серверы самого сервера (те же, что у хостинга), 1.1.1.1 — запасом: у
  сервера в России 1.1.1.1 бывает недоступен. Порты этих служб устройствам напрямую закрыты.
- Режим «Только Россия» (все выходы лежат, у человека «Россия напрямую»): у устройств WireGuard, AmneziaWG и других
  протоколов шлюза российские сайты открываются по адресу и из кэша, а по новому имени — нет. Раньше имена в этом
  режиме иногда разрешались через 1.1.1.1 мимо выхода — это и была закрытая утечка.
- Справка SSH-меню называет верный номер пункта «Добавить ключ выхода»: 17 → 3 → 3, а при маршруте «напрямую» или
  «блок» — 17 → 3 → 2.
- `kaskadctl gw exit … --enable --name … --json`: если имя не принято уже после включения, ответ — один JSON.

*In English.* **3.3.7.2 — a security fix: the settings copy and the DNS of devices**

- A settings copy (`.kbk`) can no longer run commands on the server. The monitoring files of a copy used to be restored
  as they were, and the SSH menu and the monitoring service read them as a script. Now Kaskad takes only the server
  address and the numbers (interval, threshold, pause between alerts) from them and writes them in its own format; a
  file without them is not moved, and Kaskad says so during the restore. The files already on the server are checked
  on the update: extra lines are removed, bad files are deleted, all of it goes to the log `/var/log/kaskad.log`.
- Restoring a copy with damaged text no longer stops half-way: the whole copy is checked before anything changes, and
  any failure on the way brings the server back as it was — nothing of the copy stays on it.
- The AI agent keys of a copy are no longer brought over by themselves: an agent with such a key runs the server over
  SSH. They come only when asked for — a tick in the panel’s “Load a copy” window, the answer “2” in the SSH menu, or
  `kaskadctl backup import … --agents`; do it only with your own copy. “Undo” brings the keys back exactly.
- Server names and notes from a copy and from earlier versions are no longer cut to 64 characters. The names file a
  copy brought in 3.3.5–3.3.7 is cleaned of terminal control characters on the update.
- The DNS of WireGuard, AmneziaWG, IKEv2, L2TP and the other gateway protocols no longer goes past the exit because
  someone else has the route “direct”. Before, the shared gateway DNS could then ask 1.1.1.1 for names straight from
  the server for every device. Now the devices going directly at the moment have their own DNS (the service
  `kaskad-gw-dnsdirect`), and the others ask for names only through the exit; with no live exit their DNS is silent.
  The devices going directly get names from the server’s own DNS servers (the hosting’s), with 1.1.1.1 as a reserve:
  a server in Russia may not reach 1.1.1.1 at all. The ports of these services are closed to the devices.
- The “Russia only” mode (every exit down, the person has “Russia directly”): for WireGuard, AmneziaWG and the other
  gateway protocols Russian sites open by address and from the cache, not by a new name. Before, names in this mode
  sometimes resolved through 1.1.1.1 past the exit — that was the leak now closed.
- The SSH menu guide gives the right number of “Add an exit key”: 17 → 3 → 3, and 17 → 3 → 2 with the route “direct”
  or “block”.
- `kaskadctl gw exit … --enable --name … --json`: when the name is refused after the switch, the answer is one JSON.

**3.3.7.1 — исправления 3.3.7, вход Hysteria2, группы выходов в kaskadctl и SSH-меню, переименование**

- **Ни одного включённого выхода** (не добавлены, выключены или сняты квотой), а у кого-то на сервере маршрут
  «напрямую». Раньше сервер сам узнавал адреса сайтов остальных людей мимо выхода — их имена видел провайдер
  сервера. Теперь их трафик блокируется: у людей с «Россия напрямую» российские сайты не открываются ни по имени, ни
  по адресу — на VLESS и SOCKS5 раньше открывались, на новом Hysteria2 так же закрыты. Если выходы есть, но не
  работают, всё как раньше.
- **«Россия напрямую» при повреждённом списке организаций ⚠РФ.** Если список не читается, согласие не записывается
  ни при установке, ни в SSH-меню, панели, боте или у ИИ-агентов: Kaskad пишет, что не прочитал список организаций
  ⚠РФ, и советует обновиться. Путь к файлу — в журнале.
- **Лента событий групп.** «Весь трафик идёт напрямую» больше не теряется, если за минуты до этого был сказан блок.
  Итог окна называет верный шаг, число устройств и название группы — и после перезапуска сборщика.
- **Здоровье сервера:** серьёзный уровень везде одними словами — «Есть серьёзные неполадки» (было «Серверу плохо»);
  «Повторов TCP» на тихом сервере не мигает: при малом числе повторов уровень не поднимается, а предупреждение
  держится, пока доля не опустится ниже 1,5%.
- **Новый вход Hysteria2 (UDP).** Устройства подключаются по Hysteria2: ссылка `hysteria2://`, QR-код и подписка, как
  у VLESS. С доменом — его сертификат, без домена — свой сертификат с отпечатком в ссылке. Маскировка Salamander и
  смена портов (диапазон до 100 портов) — в карточке входа; там же предупреждение, если домена нет. Блокировки UDP
  в мобильных сетях РФ не проверены — если не подключается, VLESS (TCP). Роутеры Hysteria2 не поддерживают — для них
  AmneziaWG или WireGuard. Добавление устройства не перезапускает остальные подключения.
- **Группы выходов — в kaskadctl, SSH-меню и для ИИ-агентов.** `kaskadctl gw groups` показывает группы, уровни и
  устройства без интернета; выход можно увести в запас, вернуть, поставить на обслуживание, задать ему квоту, перенести
  в другую группу; группу можно удалить. Перед необратимым Kaskad показывает, что изменится, и спрашивает цифрами.
  Маршрут человека или устройства можно направить на группу. В SSH-меню «Выходы» — пункт «Состояние и группы»
  (просмотр), «если выходы недоступны — как у группы». Настройка групп по-прежнему в панели.
- **Часовой пояс.** По умолчанию — Москва; сменить можно в мастере первой установки, в SSH-меню (11 → «Часовой пояс»),
  в `kaskadctl tz set` и у ИИ-агентов. По нему сбрасываются дневные квоты, считается трафик за день и время в
  уведомлениях; системный пояс сервера не меняется.
- **Ключ выхода с непроверенным сертификатом.** `kaskadctl gw exit-preview --tofu` показывает отпечаток сертификата;
  `kaskadctl gw exit-add --pin-tofu <отпечаток>` добавляет ключ, только если отпечаток тот же. ИИ-агентам — только с
  подтверждением человека.
- **Переименование.** Людей, устройства, выходы, подписи протоколов, подписки выходов, пробросы и серверы мониторинга
  можно переименовать в панели, SSH-меню, `kaskadctl` и у ИИ-агентов. Меняется только имя: ключи, ссылки подписок и
  маршруты работают как прежде, выданные раньше настройки остаются со старым именем. Имя — до 40 знаков.
- **SSH-меню** печатает старые имена с управляющими знаками безопасно — эти знаки показываются пробелом.

*In English.* **3.3.7.1 — fixes of 3.3.7, the Hysteria2 inbound, exit groups in kaskadctl and the SSH menu, renaming**

- **No exit is turned on** (none added, all turned off or taken out by the quota), and someone on the server has the
  route “Direct”. Before, the server itself looked up the addresses of the sites of everyone else past the exit — the
  provider of the server saw their names. Now their traffic is blocked: for people with “Russian sites direct” Russian
  sites don’t open — neither by name nor by address (on VLESS and SOCKS5 they opened before; on the new Hysteria2 they
  are closed the same way). If there are exits but they are down, nothing changes.
- **“Russian sites direct” with a damaged list of the ⚠RU organisations.** If the list can’t be read, the consent is
  not saved — neither at the install nor in the SSH menu, the panel, the bot or by AI agents: Kaskad says it could not
  read the list of the ⚠RU organisations and suggests updating. The path of the file is in the log.
- **The feed of group events.** “All traffic goes direct” is no longer lost when a block was told minutes before. The
  summary of the window names the right step, the number of devices and the group name — after a restart of the
  collector too.
- **Server health:** the serious level is said the same way everywhere — “Serious problems”; “TCP retransmits” no
  longer flickers on a quiet server: with few retransmits the level does not rise, and a warning stays until the share
  drops below 1.5%.
- **The new Hysteria2 inbound (UDP).** Devices connect over Hysteria2: a `hysteria2://` link, a QR code and the
  subscription, as with VLESS. With a domain — its certificate; without one — the server’s own certificate with its
  fingerprint in the link. Salamander obfuscation and port hopping (a range of up to 100 ports) are on the inbound card,
  with a warning when there is no domain. Blocking of UDP in Russian mobile networks has not been checked — if it does
  not connect, VLESS (TCP). Routers don’t support Hysteria2 — use AmneziaWG or WireGuard for them. Adding a device does not
  restart the other connections.
- **Exit groups — in kaskadctl, the SSH menu and for AI agents.** `kaskadctl gw groups` shows the groups, the tiers and
  the devices without internet; an exit can be put on standby, restored, put into maintenance, given a quota, moved to
  another group; a group can be deleted. Before an irreversible change Kaskad shows what changes and asks with numbers.
  The route of a person or a device can point to a group. The SSH menu “Exits” has “State and groups” (view only) and
  “if the exits are down — as its group”. Groups are still set up in the panel.
- **Time zone.** Moscow by default; change it in the first-install wizard, in the SSH menu (11 → “Time zone”), with
  `kaskadctl tz set` or by AI agents. It sets when day quotas reset, the traffic of the day and the time in
  notifications; the system zone of the server stays.
- **An exit key with an unverified certificate.** `kaskadctl gw exit-preview --tofu` shows the fingerprint of the
  certificate; `kaskadctl gw exit-add --pin-tofu <fingerprint>` adds the key only if the fingerprint is the same. AI
  agents — only with the person’s confirmation.
- **Renaming.** People, devices, exits, protocol labels, exit subscriptions, port forwards and monitored servers can be
  renamed in the panel, the SSH menu, `kaskadctl` and by AI agents. Only the name changes: keys, subscription links and
  routes keep working, settings issued before keep the old name. A name is up to 40 characters.
- **The SSH menu** prints old names with control characters safely — those characters are shown as spaces.

**3.3.7 — проверка и группы выходов, пометка ⚠РФ, здоровье сервера**

- **Внутри — всё из 3.3.6:** мобильная версия панели, поиск по всем настройкам, «Внешний вид» как у goAmnezia Pro и
  исправление безопасности 3.3.5.1 (подробнее — в записях ниже).
- **Проверка выходов.** Kaskad постоянно проверяет каждый выход: отклик и потери, по желанию — скорость и то,
  открываются ли сайты (например, YouTube). По итогам выход «годен», «ухудшен», «в запасе» или «снят». Когда выход
  считать ухудшенным, уводить в запас или снимать, задают условия; у каждого — порог возврата и сколько минут выход
  должен продержаться в норме, чтобы вернуться. В наборах «Экономно», «Стандарт» и «Строго» нестабильный выход (3
  падения за 15 минут) уходит в запас на 15 минут, если есть другие выходы. У выхода можно задать квоту трафика: когда
  она исчерпана, выход снимается, уходит в запас или Kaskad только сообщает. В подробностях выхода — графики. Бот
  сообщает, когда выход ухудшился, ушёл в запас, снят или снова годен и когда устройства переехали на другой выход;
  что присылать — в «Настройки → Уведомления». Kaskad следит и за страной выхода: сменилась — сообщает. Проверки шлют
  меньше лишних пакетов, а сколько трафика уйдёт на них в сутки, видно в карточке группы.
- **Новые ключи выхода: Hysteria2, Shadowsocks, Trojan и VMess** — ссылкой (`hysteria2://`, `ss://`, `trojan://`,
  `vmess://`) или в подписке, как VLESS. Адрес сервера в ключе проверяется так же строго, как у VLESS и AmneziaWG в
  3.3.6: ключ, который указывает на этот сервер или служебные адреса хостера, не добавляется.
- **Группы выходов** — вкладка «Выходы → Группы». В группе выходы стоят по уровням: устройства идут на первый уровень,
  где есть годный выход, следующий уровень — запасной; когда первый снова годен 10 минут подряд (срок можно изменить),
  устройства возвращаются. Способ выбора на уровне — поровну, лучший отклик, по весам или по скорости. В карточке
  группы — наборы проверок «Экономно», «Стандарт» и «Строго» (или свой) и условия; в подробностях выхода — его
  состояние, квота и графики. Маршрут человека и устройства можно направить на группу, а не только на один выход; в
  карточке «Маршрут по умолчанию» кнопка «Что изменится» до сохранения показывает, какие устройства переедут. Новый
  сервер сразу работает по набору «Стандарт». Обновлённый — «как раньше» (без условий), с плашкой «Включить
  «Стандарт»?». Для группы «Основная» есть режим «по соединениям» (по умолчанию выключен): каждое соединение выбирает
  выход отдельно, и сайты могут видеть разные IP. Вкладка «Группы», наборы, условия и плашка «Включить «Стандарт»?»
  пока только на компьютере — на телефоне они появятся следующим выпуском.
- **Пометка ⚠РФ.** Ресурсы Meta (кроме WhatsApp) и ФБК во встроенном списке «всегда через выход» помечены ⚠РФ — ресурс
  признан экстремистским в РФ. Пометка видна в «Правилах», на схеме, в «Куда пойдёт трафик?», в SSH-меню, в MCP и в
  мастере установки, а бот присылает сообщение о ⚠РФ. «Россия напрямую» включается только с галочкой «Скрипт не
  используется на территории РФ»; галочка относится к показанным организациям — появится новая, Kaskad попросит
  подтвердить снова. Без галочки весь трафик идёт по маршруту, как при «всё через выход». На сервере, где «Россия
  напрямую» уже работала, всё остаётся как раньше: панель и SSH-меню показывают плашку с просьбой подтвердить, бот
  присылает одно сообщение.
- **Здоровье сервера.** На «Обзоре» (и на телефоне) — светофор «Сервер»: процессор, память, диск, сеть, службы шлюза,
  сертификаты, часы. В боте экран «💻 Система» начинается с того же светофора, и бот присылает сообщения о проблемах
  сервера. Лёгкие пробы сети (раз в ≈ 30 с по 3 пакета ping к трём точкам) показывают потери и отклик сети хостера: на
  новой установке они включены, на обновлённом сервере выключены — Kaskad подскажет в итоге обновления, как включить:
  пункт 22 SSH-меню «Нагрузка и сеть сервера» или `kaskadctl host set --probes on`. Сводка — `kaskadctl host health` и
  в MCP.
- **Что важно при обновлении:** всё работает как раньше, делать ничего не нужно. Если «Россия напрямую» включена,
  подтвердите галочку по плашке. Пробы сети включаются вручную (см. выше), набор «Стандарт» — кнопкой в «Выходы →
  Группы» на компьютере. Одно отличие: если выключены или сняты все выходы, имена сайтов больше не разрешаются мимо
  них — российские сайты по имени тогда не откроются и у людей с «Россия напрямую» (раньше открывались через VPN
  SOCKS5 и VLESS).
- **Следующим выпуском:** российские группы выходов, группы выходов на телефоне, переименование людей и устройств
  (выходы, группы и уровни переименовываются уже сейчас), вход Hysteria2 на этом сервере, «Настройки → Время», тест
  сервера с баллом и звездой, расписание его проверок и «Поделиться» результатом.

*In English.* **3.3.7 — exit checks and exit groups, the ⚠RU mark, server health**

- **Includes everything of 3.3.6:** the mobile version of the panel, search across every setting, Appearance as in
  goAmnezia Pro and the security fix of 3.3.5.1 (see the entries below).
- **Exit checks.** Kaskad keeps checking every exit: response time and losses, and if you like, speed and whether
  sites open (YouTube, for example). As a result an exit is “healthy”, “degraded”, “standby” or “out”. Conditions set
  when an exit counts as degraded, goes to standby or is taken out; each has a return threshold and the minutes the
  exit has to stay fine to come back. In the “Economy”, “Standard” and “Strict” sets an unstable exit (3 failures in
  15 minutes) goes to standby for 15 minutes if there are other exits. An exit can have a traffic quota: when it is
  used up, the exit is taken out, goes to standby, or Kaskad only notifies. The details of an exit show charts. The
  bot tells you when an exit got degraded, went to standby, was taken out or is healthy again, and when devices moved
  to another exit; what it sends is set in Settings → Notifications. Kaskad also watches the country of an exit and
  tells you when it changes. The checks send fewer needless packets, and the card of a group shows how much traffic
  they take a day.
- **New exit keys: Hysteria2, Shadowsocks, Trojan and VMess** — as a link (`hysteria2://`, `ss://`, `trojan://`,
  `vmess://`) or in a subscription, like VLESS. The server address in the key is checked as strictly as for VLESS and
  AmneziaWG in 3.3.6: a key pointing to this server or to the hoster’s service addresses is not added.
- **Exit groups** — the Exits → Groups tab. In a group, exits stand on levels: devices go to the first level with a
  healthy exit, the next level is the backup one; when the first is healthy for 10 minutes in a row (the time can be
  changed), devices come back. The way of picking on a level is evenly, best response, by weight or by speed. The card
  of a group has the check sets “Economy”, “Standard” and “Strict” (or a custom one) and conditions; the details of an
  exit show its state, quota and charts. The route of a person and of a device can point to a group, not only to one
  exit; in the “Default route” card, “What will change” shows which devices will move before you save. A new server
  works with the “Standard” set at once. An updated one works “as before” (no conditions), with the banner “Turn on
  “Standard”?”. The “Main” group has the “Per connection” mode (off by default): each connection picks an exit on its
  own, and sites may see different IPs. The Groups tab, the sets, the conditions and the “Turn on “Standard”?” banner
  are on a computer only for now — on a phone they come in the next release.
- **The ⚠RU mark.** Meta resources (except WhatsApp) and FBK in the built-in “always via an exit” list are marked ⚠RU
  — recognised as extremist in Russia. The mark is shown in the routing rules, on the scheme, in “Where will the
  traffic go?”, in the SSH menu, in MCP and in the setup wizard, and the bot sends a message about ⚠RU. “Russian sites
  direct” turns on only with the tick “The script is not used in the Russian Federation”; the tick covers the
  organizations shown — when a new one appears, Kaskad asks to confirm again. Without the tick all traffic follows the
  route, as with “everything via an exit”. On a server where “Russian sites direct” already worked, everything stays
  as before: the panel and the SSH menu show a banner asking to confirm, and the bot sends one message.
- **Server health.** The Overview (on a phone too) has the “Server” light: CPU, memory, disk, network, the gateway
  services, certificates, the clock. In the bot the “💻 System” screen starts with the same light, and the bot sends
  messages about server problems. Light network probes (every ≈ 30 s, 3 ping packets to three points) show the losses
  and response time of the hoster’s network: on a new install they are on, on an updated server they are off — the
  summary of the update tells you how to turn them on: item 22 of the SSH menu “Server load & network” or `kaskadctl
  host set --probes on`. The summary is in `kaskadctl host health` and in MCP.
- **What matters when updating:** everything works as before, nothing needs to be done. If “Russian sites direct” is
  on, confirm the tick from the banner. Network probes are turned on by hand (see above), the “Standard” set — by the
  button in Exits → Groups on a computer. One difference: when all exits are off or removed, site names are no longer
  resolved around them — Russian sites by name then don’t open even for people with “Russian sites direct” (they used
  to open over SOCKS5 and VLESS).
- **In the next release:** Russian exit groups, exit groups on a phone, renaming people and devices (exits, groups and
  levels can be renamed already), a Hysteria2 inbound on this server, Settings → Time, the server test with a score
  and a star, a schedule of its checks and sharing its result.

**3.3.6 — панель на телефоне, поиск по всем настройкам, «Внешний вид» как у goAmnezia Pro**

- **Уже содержит исправление безопасности 3.3.5.1:** адрес и порт ключа в «Прокси для API Telegram» всегда
  проверяются, имена ключей в SSH-меню — без служебных символов терминала (подробнее — в записи 3.3.5.1 ниже).
  Перезагружать сервер после обновления на 3.3.6 не нужно — даже если после обновления с 3.3.5 или раньше его так и
  не перезагрузили: подключения AmneziaWG, поднятые прежней версией, Kaskad сам пересобирает по новым правилам.
- **Ключи AmneziaWG проверяются строже.** Адрес клиента в ключе (Address) — только из частных сетей (10.x,
  172.16–172.31.x, 192.168.x, 100.64–100.127.x, fc…/fd…) и не из сетей, маршрутов и DNS этого сервера и его шлюза.
  Адрес сервера (Endpoint) — не сам этот сервер: имя из ключа Kaskad проверяет сам и подключается по найденному IP.
  Такой ключ не добавляется: меню, панель и подписка говорят «ключ не подходит, попросите новый». Если он уже был
  в пуле, после обновления его подключение снимается. Ключ WARP с двумя строками Address (IPv4 и IPv6) теперь берёт
  адрес IPv4 и встаёт и там, где уже работает WARP goTelegram или goWARP. Ключ WARP, добавленный в 3.3.5 и снятый
  после обновления, — добавьте тот же файл .conf заново: новая версия возьмёт из него адрес IPv4. Ключ устройства
  другого сервера Kaskad годится как выход, если шлюзы двух серверов на разных сетях. По умолчанию оба берут
  10.77.0.0/16 — тогда Kaskad говорит «адрес клиента 10.77.0.10 попадает в сеть шлюза этого сервера 10.77.0.0/16»:
  переведите шлюз одного из серверов на другую сеть (в панели: Настройки › Шлюз › Сеть шлюза — там видна
  свободная сеть, например 10.78.0.0/16; устройства этого шлюза получат новые адреса, их ключи придётся выдать
  заново — выбирайте сервер, где устройств меньше). Имя сервера из ключа Kaskad
  разрешает, когда поднимает подключение (и при каждом его перезапуске): не разрешилось — подключение закрыто, трафик
  этого выхода не идёт мимо него; Kaskad пробует снова (первый час — раз в минуту, потом раз в 10 минут) и, когда DNS
  ответит, поднимает подключение сам (и на сервере, где включён только бот). Адрес сервера VLESS и Endpoint
  AmneziaWG тоже не могут указывать на этот сервер или служебные адреса хостера: 127.0.0.1, localhost, адрес
  метаданных 169.254.169.254, имя без точки (например, `vpn`), имена в зонах `.internal` и `.localhost.localdomain` —
  в том числе с точкой в конце (`localhost.`). Такой ключ, уже лежавший в пуле, после обновления снимается.
- **Новая мобильная версия панели.** На телефоне панель теперь своя, а не уменьшенная компьютерная: вкладки внизу
  экрана, остальные разделы — на странице «Ещё», списки людей, выходов и пробросов — строками, подробности — во весь
  экран, меню «⋯» и действия — листом снизу. Кнопка «Поделиться» у человека собирает в одном месте его страницу,
  подписку и QR или файл для устройства. На планшете в «Людях» список и подробности стоят рядом.
- **Поиск по всей панели.** Поле поиска — в шапке (на телефоне — под заголовком), открывается и с клавиатуры: ⌘K на
  Mac, Ctrl+K на Windows и Linux, «/» вне полей ввода. Ищет не только разделы, а каждую настройку и действие —
  по названию, подсказке и похожим словам на русском и английском («пароль» → «Настройки → Доступ к панели →
  Пароль панели»), а также людей, устройства, выходы, протоколы и пробросы («порт 443»). У каждого результата виден
  путь; выбор открывает нужное место и на пару секунд подсвечивает его. Последние выборы — в «Недавних».
- **«Внешний вид» — как у goAmnezia Pro.** Готовые темы, акцент, тема, оттенок фона, карточки, кнопки, скругление,
  меню, размер текста, подробность, яркие статусы, анимации и язык — в том же порядке, что у goAmnezia Pro, и
  одинаково в шторке, на телефоне и в «Настройках». Акцент «Каскад» — мятный в тёмной теме и фиолетовый в светлой;
  лишний двойной кружок в тёмной теме убран.
- **Мелкие исправления:**
  - на телефоне касание корзины другого выхода, пока открыт вопрос «Удалить?», открывает его вопрос с первого раза, и
    список под пальцем не прыгает;
  - после Esc, Enter или удаления курсор клавиатуры остаётся рядом — на кнопке или строке, а не в начале страницы;
  - подсветка найденного видна и в тёмной теме;
  - «Только этот выход выбран в маршруте: устройства «a», «b»» — имена одной строкой, без повтора слова;
  - в «Прокси для API Telegram» ключ назван своей подписью («Мой выход»), а не именем из строки подписки
    («3 GB left»);
  - удаление выхода в SSH-меню записывается в журнал, как в панели;
  - ключ, добавленный дважды: если при удалении копии маршруты не перешли из-за сбоя шлюза, Kaskad больше не советует
    «повторите», а говорит, что повтор не поможет, и предлагает сначала проверить шлюз.

*In English.* **3.3.6 — the panel on a phone, search across every setting, Appearance as in goAmnezia Pro**

- **Includes the security fix of 3.3.5.1:** the address and port of a key in “Telegram API proxy” are always
  checked, and key names in the SSH menu come without terminal control characters (see 3.3.5.1 below). No reboot
  is needed after updating to 3.3.6, even if the server was never rebooted after updating from 3.3.5 or earlier:
  Kaskad itself rebuilds the AmneziaWG connections brought up by the previous version under the new rules.
- **AmneziaWG keys are checked more strictly.** The client address in a key (Address) must be in a private network
  (10.x, 172.16–172.31.x, 192.168.x, 100.64–100.127.x, fc…/fd…) and outside the networks, routes and DNS servers of
  this server and its gateway. The server address (Endpoint) must not be this server itself: Kaskad checks the name
  from the key itself and connects to the IP it found. Such a key is not added: the menu, the panel and the
  subscription say “the key won’t do, ask for a new one”. If it was already in the pool, its connection is removed
  after the update. A WARP key with two Address lines (IPv4 and IPv6) now takes the IPv4 address and works even where
  the WARP of goTelegram or goWARP already runs. A WARP key added in 3.3.5 and removed after the update: add the same
  .conf file again — the new version takes its IPv4 address. A key of a device of another Kaskad server works as an
  exit when the gateways of the two servers are on different networks. By default both take 10.77.0.0/16 — then
  Kaskad says “the client address 10.77.0.10 falls within the gateway network of this server 10.77.0.0/16”: move
  the gateway of one of the servers to another network (in the panel: Settings › Gateway › Gateway network — it
  shows a free network, for example 10.78.0.0/16; the devices of that gateway get new addresses and their keys
  have to be issued again — pick the server with fewer devices). Kaskad resolves the server name
  from the key when it brings the connection up (and on each of its restarts): if the name does not resolve, the
  connection stays closed, and the traffic of this exit does not go around it; Kaskad tries again (the first hour once
  a minute, then once every 10 minutes) and brings the connection up by itself when DNS answers (on a server with
  only the bot too). The address of a VLESS server and an AmneziaWG Endpoint cannot point to this server or to the
  hoster’s service addresses either: 127.0.0.1, localhost, the metadata address 169.254.169.254, a name without a dot
  (for example, `vpn`), names in the `.internal` and `.localhost.localdomain` zones — with a trailing dot too
  (`localhost.`). Such a key already in the pool is removed after the update.
- **A new mobile version of the panel.** On a phone the panel has its own layout instead of a shrunk desktop one:
  tabs at the bottom, the other sections on the “More” page, people, exits and forwards as rows, details full
  screen, “⋯” menus and actions as a bottom sheet. “Share” on a person gathers their page, the subscription and a QR
  code or file for one device in one place. On a tablet, People shows the list and the details side by side.
- **Search across the whole panel.** The search field is in the header (on a phone — under the title); from the
  keyboard: ⌘K on a Mac, Ctrl+K on Windows and Linux, “/” outside text fields. It finds not only sections but every
  setting and action — by name, hint and similar words in English and Russian (“password” → “Settings → Panel
  access → Panel password”) — and people, devices, exits, protocols and forwards (“port 443”). Every result shows its
  path; picking one opens the place and highlights it for a couple of seconds. Recent picks are under “Recent”.
- **Appearance as in goAmnezia Pro.** Preset themes, accent, theme, background tint, cards, buttons, corner radius,
  menu, text size, detail, vivid statuses, animations and language — in the same order as in goAmnezia Pro, and the
  same in the drawer, on a phone and in Settings. The “Kaskad” accent is mint in the dark theme and violet in the
  light one; the extra double swatch of the dark theme is gone.
- **Small fixes:**
  - on a phone, tapping the trash button of another exit while “Delete?” is open opens its question on the first tap,
    and the list under the finger does not jump;
  - after Esc, Enter or a delete, the keyboard focus stays close — on the button or the row, not at the top of the page;
  - the highlight of a search result is visible in the dark theme too;
  - “This is the only exit in the route for: …” — the names in one line, without repeating the word;
  - in “Telegram API proxy” a key is called by its own label (“My exit”), not by the name from the subscription line
    (“3 GB left”);
  - deleting an exit in the SSH menu is written to the log, as in the panel;
  - a key added twice: when deleting the copy fails because the gateway could not move the routes, Kaskad no longer
    says “try again” — it says a retry will not help and suggests checking the gateway first.

**3.3.5.1 — исправление безопасности: всем, у кого 3.3.5, — обновиться**

- Исправлена проверка адреса ключа в меню «Прокси для API Telegram» (17 → 3): адрес и порт ключа теперь всегда
  проверяются. Ключ, у которого адрес или порт сервера не разобран, не добавляется — меню, панель и подписка так и
  говорят. Если такой ключ уже есть в пуле, он не работает и помечен — удалите его и добавьте ссылку заново.
- Имена ключей в SSH-меню показываются без служебных символов терминала.
- После обновления перезагрузите сервер (`reboot`): так уже поднятые подключения AmneziaWG пересоберутся по новым правилам.

*In English.* **3.3.5.1 — a security fix: everyone on 3.3.5 should update**

- Fixed the check of a key’s address in the “Telegram API proxy” menu (17 → 3): the address and port of a key are now
  always checked. A key whose server address or port can’t be read is not added — the menu, the panel and the
  subscription say so. If such a key is already in the pool, it doesn’t work and is marked — remove it and add the
  link again.
- Key names in the SSH menu are shown without terminal control characters.
- After the update, reboot the server (`reboot`) so that running AmneziaWG connections are rebuilt under the new rules.

**3.3.5 — смена имени ключа в подписке больше не отвязывает устройства, выход не «мигает» в «Событиях»**

- **Выход сохраняется, когда подписка переименовала ключ:** многие провайдеры пишут остаток трафика или срок в имя
  ключа («10GB left» → «9GB left»), и раньше каждое обновление подписки создавало новый выход: устройства и люди с
  маршрутом на прежний выход оставались без связи, пока маршрут не перепривязывали руками. Теперь ключ узнаётся по
  серверу и учётной записи (у VLESS — uuid, адрес и порт; у AmneziaWG — ключ сервера и ключ клиента): новая
  строка встаёт на место старой, id выхода, маршруты устройств и людей, подпись и выключатель выхода остаются
  прежними, а имя показывается новое — из подписки. Итог обновления: «обновлено 1 … маршруты устройств
  сохранены». Если у ключа другой uuid или другой сервер — это новый выход, как раньше. Id уже существующих
  выходов при обновлении до 3.3.5 не меняются. Ключ, удалённый руками, подписка не возвращает и под новым именем,
  если его удалили после первого обновления этой подписки на 3.3.5; удалённый раньше не возвращается, пока подписка
  отдаёт его той же строкой (с тем же именем и адресом).
- **Выход больше не «мигает» в «Событиях»:** выход считается упавшим, только если за последние 2 минуты не прошли
  не меньше половины проверок (минимум 4 проверки) — одинаково для VLESS и AmneziaWG. Одна потерянная проба или
  короткая серия больше не отрезает закреплённые устройства на 10–25 секунд. В окне — одна проверка на 10 секунд:
  перепроверка через 5 секунд заменяет результат, а проба VLESS считается один раз, сколько бы раз её ни прочитали.
  Полный отказ AmneziaWG замечается примерно за минуту, VLESS — за 1–1,5 минуты. Выход возвращается после двух удачных проверок подряд. Если xray узла
  молчит минуту или минуту не проверяет выход заново, выход «не работает» сразу. Пока проверок меньше четырёх, а не
  прошла половина из них, выход «проверяется», а не «работает». В журнале у VLESS теперь видна причина от xray
  (задержка и ошибка пробы). В ленте и в боте повторы одного вида на выход глушатся на 15 минут; если к концу этого
  окна состояние не то, что в ленте, приходит текущее — со счётчиком («не работает (обрывов за 15 мин: 3)»).
  Перезапуск сборщика и перезагрузка узла это не сбивают: если лента говорит не то, что сейчас, сразу приходит текущее
  состояние. Состояние в «Выходах» и `gw exits` показывается без задержки.
- **Предупреждения — только о своих ключах:** `gw exit-add` говорит о добавленных ключах, `gw exit-del` и
  обновление подписки — о своих. Остальные ключи пула с предупреждениями — одной строкой «Ещё в пуле ключей с
  предупреждениями: N — подробности в списке выходов».
- **Один ключ AmneziaWG — один выход, по любому адресу:** ключ узнаётся по ключу сервера и ключу клиента, без
  адреса. Тот же ключ по IP и по домену больше не добавляется второй раз (два подключения с одним ключом мешали друг
  другу: потери 25–100 %) — ни вручную, ни подпиской, ни импортом с заменой пула. Kaskad отвечает «этот ключ уже
  есть как e-… («имя»), по другому адресу». И наоборот: ключи разных людей одного сервера теперь — разные выходы
  (раньше второй считался дублем). Подписка, которая сменила адрес ключа (IP → домен), сохраняет выход и его
  маршруты. Сервер, восстановленный из резервной копии другого (с теми же ключами), Kaskad тоже считает тем же
  ключом — об этом говорит причина отказа.
- **Ключ, добавленный дважды до 3.3.5** (по IP и по домену): `gw exits`, панель и «Поиск неполадок» (пункт 21) говорят «Ключ «…»
  добавлен дважды: по IP и по домену. Работать будет только один — удалите лишний, маршруты перейдут на оставшийся».
  Kaskad сам ничего не удаляет: обновление подписки оставляет обе копии с их id и маршрутами. Когда вы удаляете лишнюю
  (панель, меню, мастер, `gw exit-del`, MCP), подтверждение называет оставшуюся, маршруты устройств и людей переходят
  на неё, а подписка удалённую копию больше не возвращает. Не удалось перевести маршруты (или оставшаяся копия
  выключена для шлюза) — удаление отменяется, Kaskad говорит почему.
- **Дубли подписки названы:** если ключ подписки уже есть в пуле другой строкой (такой же ключ goAmnezia добавлен
  руками или пришёл другой подпиской — по IP вместо домена; или подписка сама отдаёт его дважды), итог говорит
  «Пропущено дублей: N — этот ключ уже есть как e-… («имя»), по другому адресу» (или «записан иначе»), строка
  подписки — «пропущено дублей: N». Раньше было только «добавлено 1» без причины.
- **Меню 11:** после обновления шапка открытого меню говорит «обновлено до … — откройте меню заново», а не «есть …:
  11»; если новая версия сама сменила ветку, журнал пишет «Самообновление -> v… (test → dev, …)». Это работает
  начиная с обновления с 3.3.5 на следующие версии: обновление на 3.3.5 ещё проводит прежняя версия меню, поэтому
  после него шапка может показать «есть 3.3.5: 11» — просто откройте меню заново.
- Резервная копия переносит сохранённые id выходов вместе с подписками. Копия 3.3.5 открывается в 3.3.4, но
  переименованные подпиской ключи там получат новые id — маршруты на них придётся перепривязать.

**3.3.4 — сборки Kaskad 3 переехали в ветку `dev`, поддомен в мастере необязателен, xray закреплён на проверенной версии**

- **Ветка обновлений — `dev`:** ветка `k3` заморожена на 3.3.3, новые сборки выходят в `dev`. Сервер, у которого
  записана `KASKAD_BRANCH="k3"`, один раз сам переходит на `dev` — при обновлении или при первом запуске меню — и
  пишет «Ветка обновлений: k3 → dev». Старая команда `KASKAD_BRANCH=k3 ./install.sh` теперь тоже записывает `dev`.
  Меню 11 без записанной ветки идёт `main` → `test` → `dev`.
- **Поддомен в мастере необязателен:** поле подписано «Поддомен (необязательно)». Пусто — адресом станет сам домен,
  A-запись — «@». Мастер предупредит: если на самом домене уже работает сайт, он перестанет открываться — тогда
  лучше вписать поддомен.
- **xray закреплён на версии 26.3.27:** архив сверяется по sha256. Kaskad больше не скачивает «последнюю» версию и
  не берёт чужой xray с сервера (3x-ui, x-ui). При обновлении старый xray меняется только после проверки текущих
  настроек, прежний остаётся рядом для отката.
- **Ключи VLESS с `allowInsecure` больше не ломают добавление:** ключ с отпечатком сертификата (`pcs`) работает, без
  отпечатка — пропускается один, с понятной причиной; остальные ключи и подписка применяются («добавлено N,
  пропущено M»).
- **Выходы с самоподписанным сертификатом продолжают работать:** отпечаток закрепляется автоматически при
  обновлении. Для ключей с `allowInsecure`, которые уже были в пуле, Kaskad один раз проверяет сертификат их
  сервера. Настоящий сертификат (например, Let's Encrypt) — дальше обычная проверка, продление его не ломает;
  если он выписан на другое имя (ключ по IP, сертификат на домен), проверка идёт по имени из сертификата.
  Самоподписанный или другой, который не проходит проверку, — закрепляется его отпечаток. Это строже прежнего:
  раньше подходил любой сертификат; если закреплённый сертификат на сервере потом сменят, ключ нужно выдать
  заново, с отпечатком (`pcs`). Если сервер в момент обновления не ответил, ключ остаётся в пуле с
  предупреждением, но выход пока не работает; Kaskad сам пробует снова примерно раз в час. Через 7 дней без
  ответа повторы прекращаются — ключ нужно выдать заново, с отпечатком (`pcs`).
  Резервная копия: ключи с `allowInsecure` без отпечатка из копии старой версии на уже работающем узле 3.3.4
  принимаются, только если этот узел уже запомнил сертификат их сервера; остальные нужно выдать заново: с
  отпечатком (`pcs`) или, если у сервера настоящий сертификат, без `allowInsecure`. Ключ, который ещё ждёт
  ответа сервера, на другом узле из копии тоже не заработает. Копия 3.3.4, в которой Kaskad запомнил
  сертификаты серверов (отпечатки или отметки «сертификат настоящий»), в 3.3.3 не открывается; остальные копии
  3.3.4 открываются. Для отката на 3.3.3 держите копию, снятую до обновления.
- **Keenetic:** в подсказках L2TP/IPsec стоит выше IKEv2; IKEv2 помечен «не проверено» — нужен сертификат центра
  Kaskad.

**3.3.3 — мастер и панель проще и понятнее новичку, QR AmneziaWG 3.1 снова сканируется**

- **Домен в мастере — 4 шага с автопроверкой:** номер шага сам становится галочкой, когда имя записано верно и DNS
  отвечает; сертификат выпускается кнопкой, когда DNS готов. «Купить домен» ведёт на AdminVPS с подсказкой, где
  раздел «Домены»; если Let's Encrypt отказал — «Дальше без домена». В примерах и подсказках — просто «домен» и example.com, без зоны .ru.
- **Выходы — одно поле** для ключа и для подписки, видно сразу, с подсказкой форматов: вставили — мастер узнаёт ключ
  («ключ VLESS · имя») или подписку, «Добавить», строка в «Добавлено», × удаляет. Тот же ключ второй раз не добавится.
  Отдельной карточки «Автообновление подписки» больше нет. Нет своего сервера за рубежом — строка «Нет сервера за
  рубежом?» с хостингами AdminVPS (РФ и Европа) и Cloud VPS (Беларусь); так же в панели, в разделе «Выходы».
- **Порты для хостера — в итоге мастера:** «Откройте порты у хостера» с настоящими портами сервера и «Скопировать
  списком». Порт протокола занят — мастер говорит, какой порт и чем занят, даёт команду для SSH, «Установить снова» и
  «Не ставить».
- **Карточки «Протоколы» в панели:** одной высоты в ряду; у неработающего протокола — причина («служба остановлена»…),
  «Перезапустить» и «Журнал» (последние строки службы, «Скопировать»). Если служба общая с другими протоколами,
  панель предупредит, что их подключения тоже оборвутся на несколько секунд.
- **Telegram-бот и ключ ИИ-агента — по шагам**, одинаково в мастере (этап 5) и в панели («Настройки → Бот и
  ИИ-агент»): токен бота проверяется сам, «Отправить тест»; для агента — одна команда на своём компьютере, вставить
  строку, подключить Claude Code, Claude Desktop или Cursor; статус меняется сам, когда агент подключился.
- **«Поделиться ▾» у человека:** страница, ссылка для приложений (подписка) и «Выдать настройки» — ссылка сразу в меню
  с «Скопировать».
- **Вёрстка панели на телефоне и ноутбуке:** «Настройки», «Пробросы», шапка с длинным адресом, подписи схемы — без
  наездов и обрезок; тур по панели не уезжает за край экрана.
- **QR ключа AmneziaWG 3.1 — не больше 2 частей** (как ждёт приложение Amnezia), рамка крупнее, части сменяются раз
  в 2 секунды. На ноутбуке код помещается на экран целиком. Где ключ в один QR не влезает (`.conf` 3.1), окно даёт
  файл и QR страницы человека. Имя ключа — без платформы: «goKaskad PRO · AmneziaWG 3.1 · Мой телефон».
- **English без русских строк:** ход установки протоколов в мастере, лента событий «Overview» и всплывающие
  уведомления панели (в том числе события, случившиеся до смены языка) — по-английски.

**3.3.2 — новое окно «Выдать настройки» для 14 платформ, русский и английский везде, тёмная тема, мастер короче**

- **Два языка во всём:** установщик, SSH-меню, `kaskadctl`, мастер быстрого старта, веб-панель, страница человека,
  Telegram-бот и его меню команд — по-русски и по-английски полностью. Язык выбирается первым экраном при первой
  установке (цифрами; `KASKAD_LANG=ru|en` в окружении — без вопроса) и запоминается в `/etc/kaskad/config`. Сменить —
  в любой момент: меню 11 «Обновить · Язык», «Настройки» панели, переключатель в шапке мастера, «Язык / Language» в
  боте, `kaskadctl lang set ru|en` — меняется сразу везде. Страница человека `/p/…` — по умолчанию на языке сервера,
  у посетителя свой переключатель. Журнал `/var/log/kaskad.log` — на языке сервера.
- **Тёмная тема по умолчанию** в мастере, панели и на странице человека; светлая — кнопкой.
- **Мастер короче:** на каждом этапе — вопрос, выбор и «Дальше»; подробности — в «Подробнее» и видеоинструкциях.
  Раскладка не прыгает после загрузки списков; у L2TP/IPsec в итоге — его порты; почту для Let's Encrypt можно задать
  на этапе домена.
- **Новое окно «Выдать настройки»** — одно и то же в панели, на странице человека и в шаге 6 мастера: шаг 1
  «Установите приложение» (логотипы, «рекомендуем», ссылка в магазин и «QR · установить»), шаг 2 «Добавьте ключ»,
  шаг 3 «Включите VPN». На экране всегда один QR: QR магазина открывается карточкой, ключ на это время закрыт.
  Формат ключа задаёт выбранное приложение (`vpn://`, `.conf`, `vless://`). Ключ AmneziaWG 3.1 — частями в одной
  рамке, части сменяются сами раз в 2 секунды. Условия и ограничения — оранжевым треугольником с подсказкой и
  ссылками на документацию. На телефоне QR свёрнут, сверху «Открыть в магазине» и «Скопировать ключ».
- **14 платформ × 12 протоколов:** iPhone и iPad, Android, Android TV, Windows, macOS, Linux, роутеры Keenetic,
  MikroTik, OpenWrt, TP-Link, Huawei, Xiaomi, ASUS и «Другое». Для каждой пары — что ставить, с какой версии
  прошивки и где инструкция. Если штатно нельзя — окно подсказывает обходной путь (например, MikroTik + VLESS или
  AmneziaWG через контейнер) или протоколы, которые подойдут, с кнопками «Добавить устройству» и «Включить на
  сервере»; человеку на его странице — «Попросите администратора…». Каталог приложений проверен по российским
  App Store и Google Play: прямые ссылки, предупреждение о подделках.
- **Имена ключей:** в приложении — «goKaskad PRO · AmneziaWG 3.1 · Телефон мамы», у VLESS — после `#`; файлы —
  `goKaskadPro-<имя>.conf`, на Android и Linux — `gKP-<имя>` (не длиннее 15 знаков). Выданные раньше ключи не меняются.
- **Плашки протоколов у устройства** открывают выдачу сразу с этим протоколом; «Как у человека» показывает имя
  человека и действующий маршрут.
- **Знакомство с панелью при первом входе:** короткий тур поверх настоящей панели и схема пути трафика (из мастера их
  убрали).
- **Домен в шапке панели**, если он привязан (IP — подсказкой), крошки «домен › раздел».
- **SSH-меню:** явная `KASKAD_BRANCH=…` в команде установки записывает ветку обновлений; пункты 18 → 3 и 18 → 4
  спрашивают подтверждение цифрами и говорят «Не изменено», если отказались.
- **Обмен меню ↔ ядро — машинный:** меню, мастер и бот решают по кодам и полям `--json` и меткам `@K3:…`
  (`K3_MARKS=1`), а не по словам ответа — поэтому работают одинаково на любом языке.

**3.3.1 — доводка быстрого старта после живой проверки**

- **Смена домена в мастере:** после переключения мастер показывает плашку «Внимание» — выданные раньше ссылки VLESS
  (и настройки протоколов на сертификате домена) не подключатся. Кнопка «Выдать заново» ведёт на этап «Готово» и сразу
  выдаёт новые настройки устройству мастера тем же входом; остальные устройства — панель → «Люди и устройства».
  Плашка держится и после переезда мастера на новый домен.
- Предупреждения, которые сервер возвращал молча, теперь видны и на других шагах: сайт-маскировка, домен без
  сертификата, файл AmneziaWG, ключ выхода (предел ключей, «AWG-ядро недоступно»).
- **Неудачная проверка нового имени** больше не подменяет рабочий домен: после перезагрузки в поле — рабочий домен,
  а попытка — подсказкой «Последняя проверка: … — нет A-записи» с кнопкой «Проверить снова».
- **`backup undo`:** журнал пишет «BACKUP undo: возвращено — …» и только то, что вернулось (как «Возвращаю: …» в
  консоли); итог в панели — «Возвращено: …», а не «Перенесено: … бот, ключи агентов, пробросы».

**3.3.0 — быстрый старт в браузере, VLESS Reality, подписки выходов, копия настроек, новый вид панели**

- **Быстрая настройка в браузере** (пункт 20 и выбор после первой установки): одноразовая ссылка и QR, сертификат
  Let's Encrypt прямо на IP сервера (если свободен порт 80), шаги «пароль → перенос → протоколы → выходы → домен →
  дополнительно → первое устройство». Описание — [docs/k3/SPEC-setup.md](docs/k3/SPEC-setup.md). В этой сборке —
  ядро мастера и API (`/api/setup/*`); страница мастера по дизайну приходит отдельной веткой (`k3-qsui`).
- **Шапка главного SSH-меню** — что с сервером: IP и пробросы, домен и сертификат, адрес панели (маской, F1 —
  целиком на 5 минут), входы шлюза значками, живые выходы, первая неполадка. Пункт 21 «Поиск неполадок» — все неполадки
  с советом и переходом цифрой. [docs/k3/SPEC-ssh-menu.md](docs/k3/SPEC-ssh-menu.md).
- **Вход VLESS Reality** (меню 17 → Протоколы, панель, бот, MCP): ссылки `vless://` для v2RayTun, Hiddify,
  Streisand; сайт маскировки из списка или свой, проверка TLS 1.3 с узла, новые ключи узла.
  [docs/k3/SPEC-vless-inbound.md](docs/k3/SPEC-vless-inbound.md).
- **Подписки выходов** (17 → 3 → «Подписки выходов», панель → «Выходы»): ключи пула по ссылке VPN-сервиса,
  обновление раз в сутки; меняются только ключи подписки, ручные не трогаются. Понимает `amneziawg://`.
- **Копия настроек файлом** (16 «Движок и перенос» → 6, панель → «Настройки»): зашифрованный паролем файл `.kbk`
  со шлюзом, выходами, пробросами, доменом и ботом — перенос на другой сервер и «Вернуть как было».
  [docs/k3/SPEC-subs-backup.md](docs/k3/SPEC-subs-backup.md).
- **Новый вид веб-панели** — дизайн-система серии go: шрифты Onest, Rubik и JetBrains Mono (свои файлы, без
  внешних адресов), одна система цветов для тёмной и светлой темы, текст на акценте подбирается по контрасту.
- Кнопки по ролям (основная — одна на карточку, опасные действия — мягкой красной кнопкой со словом действия),
  статусы — точкой в своей колонке, информационные сообщения — нейтральные, таблицы «подпись — значение» одной
  сеткой с копированием значком, «Опасная зона» у карточек. «Выходы» — ровные плитки с действиями в одну строку,
  «Вид» в «Настройках» — с предпросмотром. Описание — [docs/k3/DESIGN-SYSTEM.md](docs/k3/DESIGN-SYSTEM.md).

**3.0.1 — пробросы на nftables**

- Таблица nftables `kaskad` вместо россыпи правил iptables. Проброс срабатывает только для адресов самого сервера: транзитный трафик (Docker, клиенты шлюза) он не перехватывает.
- У каждого проброса виден трафик (меню 5 «Правила»). Занятый порт (SSH, служба сервера, Docker) — предупреждение и вопрос.
- Переезд с бесплатного Kaskad и Kaskad PRO 2.x: предпросмотр, резервная копия в `/var/backups/kaskad`, проверка после переключения, автоматический откат.
- Сторож раз в минуту возвращает таблицу, если правила сбросили (`iptables -F`, `nft flush ruleset`, `ufw reload`).
- Меню 16 «Движок и перенос»: перевести на nftables, вернуть iptables, резервные копии, копия настроек файлом (перенос на другой сервер), вернуться на Kaskad 2.13.
- Службы запускают копию программы в `/opt/kaskad` (бесплатный скрипт поверх их не ломает); обновление идёт по ветке и не понижает версию; `iptables-persistent` на Debian 12+ и Ubuntu 24.04+ не ставится (он удаляет ufw); `ip_forward` и BBR — в `/etc/sysctl.d/90-kaskad-tuning.conf`.

**3.1.0 — шлюз (меню 17)**

Шлюз — переводчик протоколов: телефон, компьютер или роутер подключается к вашему серверу по привычному протоколу, а в интернет выходит через выходы пула «Прокси для API Telegram» (ключи VLESS и AmneziaWG) или напрямую.

- 11 входов: WireGuard, AmneziaWG 1.5 / 2.0 / 3.1, L2TP/IPsec, IKEv2, SSTP, PPTP, OpenVPN, OpenConnect, SOCKS5. Ставятся по выбору; мастер первой настройки отмечает WireGuard, AmneziaWG и L2TP/IPsec.
- Пользователи и устройства; настройки выдаются под систему устройства: QR, ссылка `vpn://`, файлы `.conf` и `.ovpn`, профиль `.mobileconfig`, скрипт PowerShell, поля для ручного ввода.
- Маршруты для всех, пользователя или устройства: пул выходов, один выход, напрямую, блок. Нет живого выхода — интернета нет, а не «напрямую».
- Клиенты шлюза не видят друг друга и частные сети сервера; IPv6 внутрь не пропускается; если правила шлюза пропали, трафик клиентов не уходит напрямую.
- Также: на свежем сервере Kaskad ждёт, пока система закончит обновления (apt занят), и говорит об этом; выходы AmneziaWG переживают перезапуск systemd-networkd.

### Системы

- **Debian 12 и 13, Ubuntu 24.04 и 26.04 (и новее)** — движок nftables и шлюз.
- Остальные системы (старее Debian 12 и Ubuntu 24.04, CentOS, Fedora) — как в 2.13: пробросы на iptables, шлюза нет.

### Требования к серверу

**Типовой случай — каскад на 10–15 устройств** (узел в России → выход за рубежом):

| | Узел в России (Kaskad) | Выход за рубежом |
|---|---|---|
| Процессор | 2 vCPU | 1 vCPU |
| Память | 2 ГБ (4 ГБ — если своих списков сайтов много) | 1 ГБ |
| Диск | 20 ГБ | — |
| Канал | 500 Мбит/с – 1 Гбит/с | не меньше, чем у узла |

В пике 10–15 устройств дают примерно 100–300 Мбит/с — это 5–28 % процессора узла с 2 vCPU.

- **Минимум (оценка, не замер):** 1 vCPU и 1 ГБ памяти (лучше 2 ГБ) — должно хватить, но без запаса: для
  нескольких устройств, AmneziaWG — модулем ядра (он экономнее программы).
- **Много устройств** (десятки, общий поток до ~1 Гбит/с): 2 vCPU, 2–4 ГБ. AmneziaWG в виде модуля ядра на одном
  ядре пропускает 1,2–1,6 Гбит/с, в каскаде — около 0,9 Гбит/с.
- **Виртуализация — KVM** (или выделенный сервер). OpenVZ и LXC не подходят: шлюзу нужны свои модули ядра и
  nftables.
- **Система:** Debian 12 или 13, Ubuntu 24.04 или 26.04 (см. «Системы» выше).
- **Трафик считается дважды:** каждый байт устройства проходит через узел два раза — от устройства к узлу и от узла
  к выходу (ответ — так же обратно). Если хостер считает весь трафик сервера, на устройства остаётся половина тарифа
  узла.

Сколько занимает Kaskad (замер на 2 vCPU AMD Ryzen 9 9950X, 4 ГБ, Ubuntu 24.04): в простое с 12 входами и панелью
система и Kaskad занимают около 580 МБ памяти, процессор — около 3 % от двух ядер, на диске — около 130 МБ. Поток
100 Мбит/с через узел — 4–13 % процессора: дороже всего AmneziaWG, дешевле — VLESS.

### Как обновиться

- **Уже Kaskad 3:** меню 11 «Обновить скрипт». Пока в `main` лежит 2.13, меню само берёт ветку `test`, а если и там версия старше вашей — `dev`; версию не понижает. Перед загрузкой меню пишет, какая ветка и откуда. Ветку можно закрепить: строка `KASKAD_BRANCH="test"` в `/etc/kaskad/config`. Сервер без этой строки, обновившись из `test`, записывает её сам (с 3.3.7.21).
- **Выпуски Kaskad 3 (ветка `test`):** команда установки с адресом `.../kaskad-pro/test/install.sh` сама записывает в `/etc/kaskad/config` строку `KASKAD_BRANCH="test"` и пишет «Ветка обновлений: test (выпуски Kaskad 3) — записана автоматически» (версия файла та же, что в `test`, и новее `main`). Дальше меню 11 и ноды выхода берут файлы из `test`.
- **Тестовые сборки Kaskad 3 (ветка `dev`):** команда установки с адресом `.../kaskad-pro/dev/install.sh` сама записывает в `/etc/kaskad/config` строку `KASKAD_BRANCH="dev"` и пишет «Ветка обновлений: dev (тестовые сборки) — записана автоматически». Дальше меню 11 и каталог шаблонов сайта берут файлы из `dev`. Ветку можно передать и явно: `KASKAD_BRANCH=dev ./install.sh` — явная переменная перебивает записанную строку и при запуске поверх установленного (строка «Ветка обновлений: … — записана из команды установки»); без переменной записанная ветка не меняется. Сервер, поставленный раньше без этой строки, запишет её сам при первом обновлении из меню 11. Сервер с записанной `k3` (до 3.3.4) один раз переходит на `dev` сам.
- **Вернуться на стабильную ветку:** в `/etc/kaskad/config` замените строку на `KASKAD_BRANCH="test"` (или `"main"`, когда там выйдет 3.x). Версия при этом не понижается: обновление придёт, когда на выбранной ветке появится версия новее вашей.
- **Бесплатный Kaskad и Kaskad PRO 2.x:** обновление 2.x из меню берёт только `main` (там 2.13), поэтому 3.x ставится командой с веткой `test`:

  ```bash
  export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/test/install.sh -o install.sh && chmod +x install.sh && ./install.sh
  ```

  Репозиторий закрытый: нужен ключ GitHub из клуба (тот же, что для «Варианта B» ниже, или goInstaller с выбором
  ветки `test`). При первом запуске Kaskad покажет, что перенесёт на nftables, и спросит согласие.
- **Вернуться на 2.13:** меню 16 → 4 «Вернуться на Kaskad 2.13».

### Как откатить

**Откат с 3.3.7.27 на 3.3.7.26** — на ядрах Linux `6.8.0-151` и `7.0.0-44` и новее откатываться на 3.3.7.26 нельзя:
3.3.7.26 использует наборы `concat` с `flags interval`, которые эти ядра отклоняют (`Operation not supported`). На более
ранних ядрах данные и настройки те же, после установки — один шаг (ниже). Ноды выхода, уже добавленные с AmneziaWG 3.1,
продолжают работать и в 3.3.7.26, а новые ноды снова ставятся с AmneziaWG 2.0 по умолчанию; зарубежные выходы VLESS на
домене только с `AAAA` возвращаются к `ForceIPv4` при следующем `kaskadctl gw apply`. Сам откат — 3.3.7.26 поверх: её
`install.sh` по коммиту выпуска (нужен ключ GitHub из клуба); меню 11 потом снова предложит 3.3.7.27.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/1f5bfd93c34b82d6da513d6eb6025b95ff7a0283/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

После установки выполните шаг очистки (безопасен и тогда, когда ни одна из этих возможностей не включалась): очистите
цепочки и удалите наборы без интервалов `gw_edge`, `gw_edge_ru` и `gw_edge6`, а также удалите простой набор `gw_ru6`,
чтобы учёт по адресам, `kaskadctl gw apply` и `kaskadctl rules load` в 3.3.7.26 чисто пересоздали наборы с интервалами
и составные `gw_ru` / `gw_ru6` на серверах с несколькими IP или IPv6 для устройств; остановите и уберите
`kaskad-gw-ndp.service` (3.3.7.26 о ней не знает), её файлы `/etc/sysctl.d/90-kaskad-gw-ndp.conf`,
`/etc/kaskad/gw/ndp.json` и `/run/kaskad/gw/ndp.json` с возвратом записанных в `ndp.json` прежних `ucast_solicit`
и `mcast_solicit`, если обход NDP включался.

```bash
nft 'flush chain ip kaskad gw_edge' 2>/dev/null; nft 'delete set ip kaskad gw_edge' 2>/dev/null; nft 'delete set ip kaskad gw_edge_ru' 2>/dev/null; nft 'flush chain ip6 kaskad6 gw_edge6; delete set ip6 kaskad6 gw_edge6' 2>/dev/null; nft 'flush chain ip6 kaskad6 gw_tun6; delete set ip6 kaskad6 gw_ru6' 2>/dev/null; kaskadctl gw apply >/dev/null 2>&1; kaskadctl rules load >/dev/null 2>&1;
systemctl disable --now kaskad-gw-ndp.service 2>/dev/null; jq -r 'if (type == "object") and ((.ifaces | type) == "object") then .ifaces | to_entries[] | select(.key | test("^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")) | (.key | gsub("\\."; "/")) as $i | .value | select(type == "object") | ("ucast_solicit", "mcast_solicit") as $l | .["ours_" + $l] as $o | .["orig_" + $l] as $w | select(($o | type) == "string" and ($w | type) == "string" and ($o | test("^[0-9]+$")) and ($w | test("^[0-9]+$")) and $o != $w) | ["net.ipv6.neigh.\($i).\($l)", $o, $w] | @tsv else empty end' /etc/kaskad/gw/ndp.json 2>/dev/null | while IFS=$'\t' read -r k o w; do [ "$(sysctl -n "$k" 2>/dev/null)" = "$o" ] && sysctl -q -w "$k=$w" 2>/dev/null || true; done; rm -f /etc/systemd/system/kaskad-gw-ndp.service /etc/sysctl.d/90-kaskad-gw-ndp.conf /etc/kaskad/gw/ndp.json /run/kaskad/gw/ndp.json; systemctl daemon-reload
```

**Откат с 3.3.7.26 на 3.3.7.25** — шагов нет: данные и настройки те же. После отката продукт снова называется
по-прежнему («Kaskad», «Kaskad PRO», «goKaskad PRO»; приложения с подпиской вернут прежнее имя при следующем
обновлении подписки), ссылка входа снова тратится уже открытием — и роботом предпросмотра тоже, а во вкладке
«Подписка» снова прежний порядок приложений. Ограда xray шлюза от сетей устройств, частных адресов и адресов самого
сервера уходит при следующем `kaskadctl gw apply` (установка выполняет его сама). Таймер kaskad-ipcert.timer, если
3.3.7.26 поставила его для сертификата на IP, остаётся: 3.3.7.25 его знает и по нему тоже пробует выпустить
сертификат. Браузеры, которые открывали панель на домене, ещё до 2 лет открывают этот домен только по https —
с действующим сертификатом домена это ничего не меняет. Полоса «30 дней» снова считает дни по-старому. Правки
«Выходов», шапки, страниц пользователей, журнала и `kaskadctl` уходят. Сам откат — 3.3.7.25 поверх: её `install.sh`
по коммиту выпуска (нужен ключ GitHub из клуба); меню 11 потом снова предложит 3.3.7.26.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/40df6156b82443afa46974774df2282da0916687/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Откат с 3.3.7.25 на 3.3.7.24** — данные и настройки те же, после установки — один шаг (ниже). После отката
российские сайты из списка «Сайты России — напрямую» у пользователей с «Россия напрямую» снова не открываются,
когда все зарубежные выходы недоступны, а их адреса снова идут через DNS выходов. Выход AmneziaWG у устройств
на VLESS, SOCKS5, Hysteria2 и TrustTunnel в xray шлюза снова настроен как в 3.3.7.24 — после следующего
`kaskadctl gw apply` (установка выполняет его сама): если адрес сайта не нашёлся через DNS выходов, сервер снова
спрашивает DNS хостера. Прежний порт или MTU в пометках «ждёт настроек» 3.3.7.24 не читает и при следующей записи
убирает: возврат порта или MTU руками снова называет всех. Мелкие правки «Выходов», панели, мастера и журнала
уходят. Сам откат — 3.3.7.24 поверх: её `install.sh` по коммиту выпуска (нужен ключ GitHub из клуба); меню 11
потом снова предложит 3.3.7.25.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/e7209998e6f6ed8a2b56e791dd54e0c613be9169/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

После установки уберите службу DNS «Россия напрямую»: 3.3.7.24 о ней не знает, сама её не остановит, а её порт
больше не закрыт от устройств. Службы kaskad-gw-dnsru6 может не быть — она есть, только когда устройствам выдаётся
IPv6; команда это учитывает.

```bash
for u in kaskad-gw-dnsru kaskad-gw-dnsru6; do systemctl disable --now $u 2>/dev/null; done; rm -f /etc/systemd/system/kaskad-gw-dnsru*.service /etc/kaskad/gw/dnsmasq-ru*.conf; systemctl daemon-reload
```

**Откат с 3.3.7.24 на 3.3.7.23** — шагов нет: данные и настройки те же. После отката «Блок» снова не обрывает
уже открытые соединения: они идут по старому пути, пока не закроются; мелкие правки «Схемы», «Выходов», шапки
и мастера уходят. Сам откат — 3.3.7.23 поверх: её `install.sh` по коммиту выпуска (нужен ключ GitHub из клуба);
меню 11 потом снова предложит 3.3.7.24.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/3096b743430c63a38c5c95acee1ef88672f51cb0/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Откат с 3.3.7.23 на 3.3.7.22** — шагов нет: данные и настройки те же. Новое поле времени шага в файле закреплений
3.3.7.22 просто не читает. Трафик выхода VLESS с Vision после отката снова считает xray — с нуля, без скачка в
квоте; правила, которыми его считал узел, ничего не считают и уходят при перезагрузке.
Файл меток `/var/lib/kaskad/gw/xmarks.json` остаётся, 3.3.7.22 его не читает. После отката «Схема», «Группы»,
окно ноды и «Пользователи» — как в 3.3.7.22. Сам откат —
3.3.7.22 поверх: её `install.sh` по коммиту выпуска (нужен ключ GitHub из клуба); меню 11 потом снова предложит 3.3.7.23.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/8368714bbeaa3f278231ffba2e7a8af1a664d951/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

Правила счёта узла можно снять и сразу после отката (ответ «No such file or directory» — такого объекта нет):

```bash
for t in "ip kaskad gw_xc_out gw_xc_in" "ip6 kaskad6 gw_xc_out6 gw_xc_in6"; do
  set -- $t; printf 'flush chain %s %s %s\ndelete chain %s %s %s\n' $1 $2 $3 $1 $2 $3 $1 $2 $4 $1 $2 $4 | nft -f -
done
for t in "ip kaskad" "ip6 kaskad6"; do
  nft list counters table $t | awk '$1 == "counter" && $2 ~ /^gw_x[tr]x_/ {print $2}' |
    while read n; do nft delete counter $t "$n"; done
done
```

**Откат с 3.3.7.22 на 3.3.7.21** — шагов нет: данные, записи нод и настройки у этих версий одни и те же. После
отката всё как в 3.3.7.21: окно ноды выбирает один продукт — goAmnezia Pro, предупреждения «нет IPv6» и названий
лишних записей DNS нет, перенаправления запросов с ключом GitHub проверяются по-старому (только имя сайта). Сам откат
— 3.3.7.21 поверх: скачайте её `install.sh` по коммиту выпуска и запустите (нужен ключ GitHub из клуба). Ветку
обновлений не меняйте: меню 11 потом снова предложит 3.3.7.22.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/faeb14471ad436f13ca54cd47180e2db2c13fb23/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Откат с 3.3.7.21 на 3.3.7.19** — без нод выхода шагов нет; пороги тревог и тексты о сертификатах вернутся
прежними (снова тревога о повторах TCP с 2%, о часах — с 0,05 с, о сертификате IP — и при годном домене). Если ноды
выхода добавлены:

1. Нода «удаляется с ноды» (в `kaskadctl gw exit-node list`) или открыто окно «Добавить ноду выхода» — дождитесь
   итога. «Удалить всё с ноды» 3.3.7.19 не знает: служба доведёт откат установки, но запись ноды останется с «не
   поставилась» — уберите её `kaskadctl gw exit-node del <нода>`.
2. Записи нод 3.3.7.21 версия 3.3.7.19 читает; их новые поля (адрес и профиль выхода, нода, взятая с уже стоящего
   продукта, причина, по которой Kaskad не может войти, название и теги ноды) она пропускает и не стирает — после
   нового обновления они на месте.
   Посредника Kaskad, которого ставит 3.3.7.21, 3.3.7.19 понимает. Окна добавления и строки ноды в «Все выходы» в
   3.3.7.19 нет — ноды ведутся из SSH-меню 17 → 3 и `kaskadctl gw exit-node`. Выдать и удалить выход ноды, «Удалить
   всё с ноды» и «Взять выходы» 3.3.7.19 не умеет, а её `kaskadctl gw exit-node del <нода>` убирает выходы только из
   пула — их пользователи остаются в продукте на ноде. Снять их или удалить всё с ноды — до отката.
3. Копия настроек (.kbk) 3.3.7.21 загружается в 3.3.7.19 и наоборот: файлы нод те же (записи, ключ входа и отпечаток
   каждой ноды), новые поля записей переходят как есть.

«Торрент-трекеры и раздачи» и активность SOCKS5 шагов не требуют: при откате шлюз заново собирает таблицу, xray и DNS
кодом 3.3.7.19. Отброс DHT, UDP-трекеров, рукопожатия и анонса BitTorrent, трекеры по адресу, свой список Kaskad и DNS
устройств только через шлюз уходят — переключатель снова закрывает трекеры и сайты из списков RoscomVPN, как в
3.3.7.19 (выключенный переключатель снимает эти правила и без отката). Скачанный список трекеров остаётся в
`/var/lib/kaskad/rules/trackers/`, 3.3.7.19 его не читает. Трафик SOCKS5 в активность 3.3.7.19 снова не считает.
xray шлюза перезапускается не больше одного раза — если меняются его настройки (переключатель включён или есть
устройства SOCKS5); так же — при обновлении на 3.3.7.21. Подключения через xray на мгновение рвутся, устройства
переподключаются сами. Сертификат TrustTunnel без домена, выпущенный заново при обновлении, остаётся: 3.3.7.19 его не
меняет, настройки, выданные устройствам TrustTunnel после обновления, работают и после отката.

«Расстановка выходов» шагов не требует: 3.3.7.19 шаблонов не знает, уровни групп остаются как есть, а свои шаблоны
и шаблон каждой группы она хранит и не стирает. Выходы, которые шаблон оставил вне уровней (например, IPv6 у «Только
IPv4»), 3.3.7.19 снова ставит на уровни — как новые выходы, обычно в последний уровень группы. После нового
обновления шаблон группы на месте; чтобы снова убрать эти выходы из уровней — «Применить» его в группе.

Сам откат — 3.3.7.19 поверх: скачайте её `install.sh` по коммиту выпуска и запустите (нужен ключ GitHub из клуба).
Пользователи, устройства, выходы, записи нод и настройки остаются. Ветку обновлений не меняйте: без `KASKAD_BRANCH` в
команде записанная ветка та же, и меню 11 потом снова предложит 3.3.7.21.

```bash
export GH_TOKEN=ВАШ_КЛЮЧ_GITHUB; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/7ae0cc34baed39d5ae747d77f03c49c830a3cb8a/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Откат с 3.3.7.19 на 3.3.7.18** — без нод выхода шагов нет. Если ноды выхода добавлены:

1. Нода в середине установки (в `kaskadctl gw exit-node list` — «проверка», «передача файлов», «установка», «приём
   результата» или «проверка выходов») — дождитесь итога: службу установки ноды 3.3.7.18 не знает.
2. Ноды 3.3.7.18 не видит и не ведёт; их выходы остаются в пуле и работают как обычные ключи. Убрать ноду вместе с
   пользователем kaskad на ней — до отката: `kaskadctl gw exit-node del <нода> --keep-exits` (выходы останутся
   обычными ключами, продукты на ноде — тоже).
3. Копия настроек (.kbk), сделанная на 3.3.7.19 с нодами выхода, на 3.3.7.18 не загрузится: в ней файлы нод, которых
   старая версия не знает («В копии чужой файл (…) — не загружаю»). Копия без нод — сделанная до их добавления или после
   `del` — загружается, как раньше.

После отката правила, которыми 3.3.7.19 закрыла IPv6 выходов AmneziaWG (`ip -6 rule` … `fwmark` … `unreachable`),
остаются до перезагрузки сервера и ничего не ломают; после перезагрузки 3.3.7.18 их не ставит, и IPv6 снова может уйти
мимо выхода AmneziaWG, как до 3.3.7.19.

**Откат с 3.3.7.18 на 3.3.7.17** — до отката два шага: своя сеть протоколов и копия настроек. Остальное шагов не
требует: ключи повтора запросов панель держит только в памяти, новые файлы 3.3.7.18 (скрытые события, сокет HTTP/2
сайта) старая версия не читает, таймер kaskad-ipcert.timer есть и в 3.3.7.17.

1. Своя сеть протоколов. Протокол, впервые поставленный на 3.3.7.18, получил случайную сеть /24, а своя сеть есть и у
   каждого протокола, где её меняли (у протокола «Настройки» → «Сеть», меню 17 → 1 → «Сменить сеть»,
   `kaskadctl gw inbound set … --net`). 3.3.7.17 своих сетей не знает: она поднимет протоколы на стандартных сетях, и
   устройства WireGuard и AmneziaWG не подключатся, пока им не выдать настройки заново. Поэтому до отката посмотрите
   `kaskadctl gw inbound show <вид>` у каждого протокола (строка «сеть: … (своя; стандартная — …)») и у каждого со
   своей сетью верните стандартную: `kaskadctl gw inbound set <вид> --net default --yes`; у OpenVPN — для каждого
   экземпляра, с `--net-proto udp` или `--net-proto tcp`. L2TP, PPTP и SSTP делят одну сеть — хватит команды для
   одного из них. Команда откажет, если стандартную сеть занял своей сетью другой протокол, — сначала верните
   стандартную ему. Затем выдайте заново настройки устройствам WireGuard и AmneziaWG с меткой «ждёт настроек»: их
   адреса в стандартной сети 3.3.7.17 оставит.
2. Копия настроек. Копию, где у протоколов своя сеть (первая строка файла — `KASKAD-BACKUP 2`), 3.3.7.17 и более
   ранние не примут: «Копия сделана более новой версией Kaskad». Снимите новую копию после шага 1 — у неё первая
   строка `KASKAD-BACKUP 1`.

После отката на 3.3.7.17:
- домен в ключах — снова по правилу 3.3.7.17: он попадает и туда, где нужен IP узла (выдача по нескольким IP, свои
  адреса узла, сертификат для IP);
- сайт и панель на домене отвечают только по HTTP/1.1; ссылки VLESS TLS с ALPN h2 и http/1.1 продолжают работать;
- предупреждения о маске VLESS Reality из группы ВК пропадают, и сайты ВК снова можно выбрать;
- события, скрытые кнопкой «Очистить», снова видны;
- SSTP и OpenConnect, поставленные на 3.3.7.18, остаются на «только 1.2»;
- у галочки ⚠РФ — прежний текст, данное согласие действует;
- записи панели снова перезапускают xray до ответа: через домен на 443 панель может написать «Нет связи с панелью» —
  прежде чем повторять, обновите страницу; повтор «Добавить устройство» снова может создать второе устройство, а
  устройство TrustTunnel снова перезапускает xray;
- `tt://` в «Ключах и подписках» на компьютере — снова «Не узнали формат» (добавить ключ — `kaskadctl gw exit-add`,
  ключ — на вход команды);
- сразу после `kaskadctl ipcert issue` порт 80 снова может около минуты считаться занятым — повторите через минуту.

Откат с 3.3.7.16 на 3.3.7.15 или более раннюю — по порядку: `kaskadctl gw v6 off --yes` (если включали IPv6 для
устройств), `kaskadctl site shared443 off` и `kaskadctl gw tt-down` (если включали общий порт 443 или TrustTunnel),
откат версии, затем — снять учёт по адресам (если у сервера два адреса одного семейства и больше). Выдача по
нескольким IP, группы пользователей и шаблоны шагов до отката не требуют — что после него меняется, тоже ниже.

**IPv6 для устройств (IPv6 в туннеле)** — перед откатом на версию 3.3.7.15 или более раннюю, где его нет:

1. Сначала выключите IPv6 устройств: `kaskadctl gw v6 off --yes`. Команда снимает всё и возвращает прежние
   значения `sysctl` из `/etc/kaskad/gw/v6-sys.json`. Потом — шаги ниже про TrustTunnel и общий порт 443 (если
   включали), затем откат версии.
2. Список устройств с файлами `.ovpn`, где уже есть IPv6, — в `kaskadctl gw v6 show` («Файлы .ovpn с IPv6»). Посмотрите
   его до отката: после отката выдайте этим устройствам `.ovpn` заново. Старая версия убирает IPv6 из OpenVPN, и у
   таких файлов IPv6 может пойти мимо туннеля.
3. Если выключить забыли, утечки нет, но на сервере остаются правила, службы и значения `sysctl`. Снимите их руками:
   - службы DNS с IPv6: `systemctl disable --now kaskad-gw-dns6 kaskad-gw-dnsdirect6`, затем удалите их файлы
     `kaskad-gw-dns6.service` и `kaskad-gw-dnsdirect6.service` из `/etc/systemd/system`;
   - `sysctl` — значения из `/etc/kaskad/gw/v6-sys.json`, как были до включения: `forwarding` →
     `sysctl -w net.ipv6.conf.all.forwarding=<значение>`, каждое из `accept_ra` →
     `sysctl -w net.ipv6.conf.<интерфейс>.accept_ra=<значение>`. Не ставьте вслепую `forwarding=0`: это может
     сломать Docker или соседний VPN;
   - файлы: `rm /etc/sysctl.d/90-kaskad-v6.conf /etc/systemd/network/*.network.d/90-kaskad-v6.conf`. Drop-in
     подействует при следующем подъёме сети, сеть сейчас не перезапускайте;
   - правила `ip -6 rule` Kaskad: `to <префикс> lookup main`, `fwmark 0x300/0xff00 lookup 200` и
     `from <префикс> fwmark 0/0xffff lookup 199` (обычно номера 4001, 4003, 4004, но могут быть другими; префикс — из
     `prefixes` в `v6-sys.json`). Снимите каждое: `ip -6 rule del pref <номер>`. Маршруты:
     `ip -6 route del local ::/0 dev lo table 200` и `ip -6 route del unreachable default table 199`;
   - ip6tables: `ip6tables -D FORWARD -m connmark --mark 0x4b000000/0xff000000 -m comment --comment kaskad:compat -j ACCEPT`
     и то же для `INPUT` с `kaskad:compat-in`;
   - в конце — `rm /etc/kaskad/gw/v6-sys.json`.
4. Удаление Kaskad (меню 15) при включённом IPv6 устройств снимает всё это само и возвращает прежние `sysctl` — и
   тогда, когда `kaskadctl` не отвечает.

**TrustTunnel и общий порт 443** — перед откатом на 3.3.7.15 или более раннюю, где их нет (если включали вход или
выходы TrustTunnel или «Общий порт 443»):

1. `kaskadctl site shared443 off` — TCP 443 возвращается прежнему хозяину (VLESS TLS или Reality и сайт за ним),
   выданные ссылки не меняются. Если общий 443 не снять до отката, xray старой версии может уйти на запасной порт, и
   VLESS по `домен:443` не откроется до следующего применения настроек. Проверить — `kaskadctl site shared443 status`.
2. `kaskadctl gw tt-down` — снимает с машины сервер TrustTunnel, программы-клиенты выходов TrustTunnel, сторожевой
   таймер TrustTunnel, его правила UFW и хук продления сертификата; записи TrustTunnel в настройках остаются.
   Откатывайте версию, только когда команда ответила «Теперь можно вернуть прежнюю версию»; «Снято не всё» —
   исправьте причину из ответа и повторите команду.
3. Выходы TrustTunnel старая версия не знает: в группах работают остальные выходы, а устройствам с маршрутом прямо на
   выход TrustTunnel до отката задайте другой выход. Устройства TrustTunnel после отката не подключаются.
4. Остаются, но старой версией не читаются и не запускаются: пользователи `kaskad-tt`, `kaskad-ttc`, `kaskad-sni` и
   каталоги `/usr/lib/kaskad/tt`, `/opt/kaskad/gw/tt`, `/etc/kaskad/gw/tt`, `/etc/kaskad/gw/ttc`, `/etc/kaskad/gw/sni`.
   Вернулись на 3.3.7.16 — включите в панели протокол TrustTunnel («Протоколы») или выход TrustTunnel, общий порт
   443 — снова в «Настройки › Домен и сайт».
5. Среди оставшегося — секреты, их читает только root (копию ключа — ещё группа `kaskad-tt`): пароли устройств
   TrustTunnel — `/etc/kaskad/gw/tt/credentials.toml`, ключи выходов TrustTunnel — `/etc/kaskad/gw/ttc/*.toml`, копия
   закрытого ключа сертификата — `/opt/kaskad/gw/tt/tls/key.pem`. TrustTunnel больше не нужен — удалите их вместе с
   каталогами: `rm -r /etc/kaskad/gw/tt /etc/kaskad/gw/ttc /opt/kaskad/gw/tt`.

**Учёт по адресам (сторож «замолчал»)** — у сервера с двумя адресами одного семейства и больше 3.3.7.16 ставит свои
цепочки и наборы nft: `gw_edge` и `gw_edge_ru` в таблице `ip kaskad`, `gw_edge6` в `ip6 kaskad6`. До отката снимать их
бесполезно — сборщик ставит их снова раз в 2 мин. После отката на 3.3.7.15 они остаются в ядре до перезагрузки
сервера. Они только считают пакеты (`policy accept`, ничего не режут), но при списках «Россия напрямую» правило
`gw_edge` ссылается на набор `gw_ru`: пока правило стоит, выключение шлюза в старой версии не может снять этот набор
отдельно и пересоздаёт всю таблицу `ip kaskad`. Снимите их сразу после отката — сначала цепочку, потом наборы (ответ
«No such file or directory» — такого объекта нет):

```bash
nft list chains | grep gw_edge; nft list sets | grep gw_edge
nft flush chain ip kaskad gw_edge; nft delete chain ip kaskad gw_edge
nft delete set ip kaskad gw_edge; nft delete set ip kaskad gw_edge_ru
nft flush chain ip6 kaskad6 gw_edge6; nft delete chain ip6 kaskad6 gw_edge6; nft delete set ip6 kaskad6 gw_edge6
```

Файлы учёта и сторожа — `/var/lib/kaskad/gw/edge_ips.csv`, `edge_day.json` и `edge.json` — старая версия не читает;
адреса, которые сторож убрал из выдачи, она выдаёт снова.

**Выдача по нескольким IP, группы пользователей и шаблоны** — до отката шагов нет; после отката на 3.3.7.15:

1. Подписки при обновлении в приложении: IPv4 — у всех адрес для клиентов (пользователи, которым выдавался другой
   адрес, переедут на него; если «Принимать и выдавать» был только адрес для клиентов, ничего не меняется), IPv6 —
   у всех строки одного из выдаваемых IPv6: «Строки IPv6» уровней и сервера не действуют. Порядок строк — прежний
   (VLESS и Hysteria2 первыми), рецепты подписки и «Название подписки» не действуют: приложение может выбрать другой
   сервер.
2. Роли адресов остаются: «Не принимать» по-прежнему не принимает, файлы и QR на других адресах работают, пока адрес
   принимает подключения. «Закрепить адрес», «Как раздавать», смена адреса раз в N дней (`--rotate`) и сторож не
   действуют.
3. Путь трафика пользователей и устройств — тот же, что в 3.3.7.16: группы и шаблоны уже вписаны в их поля. Сами
   группы, шаблоны и рецепты остаются в настройках и не действуют.
4. Вернулись на 3.3.7.16 — всё снова действует, подписки возьмут адреса выдачи при обновлении. Путь, который вы
   поменяли в старой версии, — «своё»: метка шаблона или группы снимается, в журнале — запись. Выдачи старой
   версии не записаны: какие файлы на каком адресе — по последней записи 3.3.7.16, возможна лишняя пометка «выдайте
   заново».

*In English.* **Rolling back from 3.3.7.27 to 3.3.7.26** — on Linux kernels `6.8.0-151` and `7.0.0-44`+, do not roll
back to 3.3.7.26: 3.3.7.26 uses `concat` + `flags interval` sets that those kernels reject (`Operation not supported`).
On earlier kernels the data and the settings are the same; after the installation, one step (below). Exit nodes already
added with AmneziaWG 3.1 keep working in 3.3.7.26, while new exit nodes default to AmneziaWG 2.0 again; foreign VLESS
exits on an `AAAA`-only domain return to `ForceIPv4` on `kaskadctl gw apply`. The rollback itself is 3.3.7.26 installed
over it: its `install.sh` by the commit of the release (the GitHub key of the club is needed); menu 11 offers 3.3.7.27
again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/1f5bfd93c34b82d6da513d6eb6025b95ff7a0283/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

After the installation run the cleanup step (safe even when none of these features were active): flush the chains and
delete the non-interval `gw_edge`, `gw_edge_ru` and `gw_edge6` sets and the plain `gw_ru6` set so 3.3.7.26's
multi-IP accounting, `kaskadctl gw apply` and `kaskadctl rules load` cleanly recreate the interval sets and 3.3.7.26's
`concat` `gw_ru` / `gw_ru6` sets on multi-IP or IPv6-for-devices servers; stop and remove `kaskad-gw-ndp.service`
(3.3.7.26 does not know it), `/etc/sysctl.d/90-kaskad-gw-ndp.conf`, `/etc/kaskad/gw/ndp.json` and
`/run/kaskad/gw/ndp.json`, restoring the recorded `ucast_solicit` and `mcast_solicit` values from `ndp.json` if the
NDP workaround had been active.

```bash
nft 'flush chain ip kaskad gw_edge' 2>/dev/null; nft 'delete set ip kaskad gw_edge' 2>/dev/null; nft 'delete set ip kaskad gw_edge_ru' 2>/dev/null; nft 'flush chain ip6 kaskad6 gw_edge6; delete set ip6 kaskad6 gw_edge6' 2>/dev/null; nft 'flush chain ip6 kaskad6 gw_tun6; delete set ip6 kaskad6 gw_ru6' 2>/dev/null; kaskadctl gw apply >/dev/null 2>&1; kaskadctl rules load >/dev/null 2>&1;
systemctl disable --now kaskad-gw-ndp.service 2>/dev/null; jq -r 'if (type == "object") and ((.ifaces | type) == "object") then .ifaces | to_entries[] | select(.key | test("^[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}$")) | (.key | gsub("\\."; "/")) as $i | .value | select(type == "object") | ("ucast_solicit", "mcast_solicit") as $l | .["ours_" + $l] as $o | .["orig_" + $l] as $w | select(($o | type) == "string" and ($w | type) == "string" and ($o | test("^[0-9]+$")) and ($w | test("^[0-9]+$")) and $o != $w) | ["net.ipv6.neigh.\($i).\($l)", $o, $w] | @tsv else empty end' /etc/kaskad/gw/ndp.json 2>/dev/null | while IFS=$'\t' read -r k o w; do [ "$(sysctl -n "$k" 2>/dev/null)" = "$o" ] && sysctl -q -w "$k=$w" 2>/dev/null || true; done; rm -f /etc/systemd/system/kaskad-gw-ndp.service /etc/sysctl.d/90-kaskad-gw-ndp.conf /etc/kaskad/gw/ndp.json /run/kaskad/gw/ndp.json; systemctl daemon-reload
```

*In English.* **Rolling back from 3.3.7.26 to 3.3.7.25** — no steps: the data and the settings are the same. After
the rollback the product is called as before («Kaskad», «Kaskad PRO», «goKaskad PRO»; apps with the subscription
take the old name back at the next refresh of the subscription), a sign-in link is spent by opening it again — by a
preview robot too, and the tab «Subscription» has the old order of apps again. The fence of the gateway's xray off
the devices' networks, private addresses and the addresses of the server itself goes at the next `kaskadctl gw
apply` (the installation runs it itself). The timer kaskad-ipcert.timer, if 3.3.7.26 set it for the IP certificate,
stays: 3.3.7.25 knows it and tries to issue the certificate by it too. Browsers that opened the panel on the domain
keep opening that domain by https only for up to 2 years — with a valid certificate of the domain this changes
nothing. The strip «30 days» counts the days the old way again. The fixes of «Exits», the header, the user pages,
the journal and `kaskadctl` are gone. The rollback itself is 3.3.7.25 installed over it: its `install.sh` by the
commit of the release (the GitHub key of the club is needed); menu 11 offers 3.3.7.26 again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/40df6156b82443afa46974774df2282da0916687/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

*In English.* **Rolling back from 3.3.7.25 to 3.3.7.24** — the data and the settings are the same; after the
installation, one step (below). After the rollback Russian sites from the «Russian sites — direct» list no longer
open for users with «Russian sites direct» while every foreign exit is down, and their addresses go through the DNS
of the exits again. An AmneziaWG exit for devices on VLESS, SOCKS5, Hysteria2 and TrustTunnel is set in the
gateway's xray as in 3.3.7.24 again — after the next `kaskadctl gw apply` (the installation runs it itself): when a
site's address is not found through the DNS of the exits, the server asks the hoster's DNS again. 3.3.7.24 does not
read the earlier port or MTU kept in the «waits for settings» marks and drops it at its next write: a port or MTU
set back by hand names everyone again. The small fixes of «Exits», the panel, the wizard and the journal are gone.
The rollback itself is 3.3.7.24 installed over it: its `install.sh` by the commit of the release (the GitHub key of
the club is needed); menu 11 offers 3.3.7.25 again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/e7209998e6f6ed8a2b56e791dd54e0c613be9169/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

After the installation remove the DNS service of «Russian sites direct»: 3.3.7.24 does not know it, does not stop
it, and its port is no longer closed to the devices. kaskad-gw-dnsru6 may be missing — it exists only while the
devices get IPv6; the command allows for that.

```bash
for u in kaskad-gw-dnsru kaskad-gw-dnsru6; do systemctl disable --now $u 2>/dev/null; done; rm -f /etc/systemd/system/kaskad-gw-dnsru*.service /etc/kaskad/gw/dnsmasq-ru*.conf; systemctl daemon-reload
```

*In English.* **Rolling back from 3.3.7.24 to 3.3.7.23** — no steps: the data and the settings are the same. After
the rollback «Block» no longer cuts the connections already open: they go on the old way until they close; the
small fixes of the «Scheme», «Exits», the header and the wizard are gone. The rollback itself is 3.3.7.23 installed
over it: its `install.sh` by the commit of the release (the GitHub key of the club is needed); menu 11 offers
3.3.7.24 again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/3096b743430c63a38c5c95acee1ef88672f51cb0/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

*In English.* **Rolling back from 3.3.7.23 to 3.3.7.22** — no steps: the data and the settings are the same. 3.3.7.22
simply does not read the new step-time field in the pins file. The traffic of a VLESS exit with Vision is counted by
xray again after the rollback — from zero, with no jump in the quota; the rules the node counted it with count nothing
and go at a reboot. The file of the marks `/var/lib/kaskad/gw/xmarks.json` stays; 3.3.7.22 does not read it.
After the rollback the «Scheme», «Groups», the node window and «Users» are as in 3.3.7.22. The rollback itself is 3.3.7.22 installed over it: its `install.sh` by the
commit of the release (the GitHub key of the club is needed); menu 11 offers 3.3.7.23 again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/8368714bbeaa3f278231ffba2e7a8af1a664d951/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

The counting rules of the node may also be taken away right after the rollback («No such file or directory» — no such
object):

```bash
for t in "ip kaskad gw_xc_out gw_xc_in" "ip6 kaskad6 gw_xc_out6 gw_xc_in6"; do
  set -- $t; printf 'flush chain %s %s %s\ndelete chain %s %s %s\n' $1 $2 $3 $1 $2 $3 $1 $2 $4 $1 $2 $4 | nft -f -
done
for t in "ip kaskad" "ip6 kaskad6"; do
  nft list counters table $t | awk '$1 == "counter" && $2 ~ /^gw_x[tr]x_/ {print $2}' |
    while read n; do nft delete counter $t "$n"; done
done
```

*In English.* **Rolling back from 3.3.7.22 to 3.3.7.21** — no steps: the data, the records of the exit nodes and
the settings of these versions are the same. After the rollback all is as in 3.3.7.21: the exit node window chooses
one product — goAmnezia Pro, there is no "no IPv6" warning and no naming of leftover DNS records, redirects of
requests with the GitHub key are checked the old way (the site name only). The rollback itself is 3.3.7.21 installed
over it: download its `install.sh` by the commit of the release and run it (the GitHub key of the club is needed). Do
not change the update branch: menu 11 offers 3.3.7.22 again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/faeb14471ad436f13ca54cd47180e2db2c13fb23/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

*In English.* **Rolling back from 3.3.7.21 to 3.3.7.19** — no steps without exit nodes; the thresholds of the alarms
and the certificate texts come back as they were (again an alarm about TCP retransmits from 2%, about the clock from
0.05 s, about the IP certificate even with a valid domain). When exit nodes were added:

1. An exit node "being removed from the exit node" (in `kaskadctl gw exit-node list`) or the window "Add exit node"
   open — wait for the result. 3.3.7.19 does not know "Delete everything from the exit node": the service finishes the
   rollback of the installation, but the record of the exit node stays as "not installed" — remove it with
   `kaskadctl gw exit-node del <node>`.
2. 3.3.7.19 reads the records of the exit nodes of 3.3.7.21; their new fields (the address and the profile of an
   exit, an exit node taken from a product already there, the cause Kaskad cannot sign in, the name and the tags of
   an exit node) it skips and does not erase — after the next update they are in place. 3.3.7.19 understands the
   Kaskad helper 3.3.7.21 installs. 3.3.7.19 has no add window and no exit node row in "All exits" — the exit nodes
   are managed from the SSH menu 17 → 3 and `kaskadctl gw exit-node`. 3.3.7.19 cannot give or delete an exit of an
   exit node, "Delete everything from the exit node" or "Take exits", and its `kaskadctl gw exit-node del <node>`
   removes the exits from the pool only — their users stay in the product on the exit node. Remove them or
   everything from the exit node before the rollback.
3. A copy of the settings (.kbk) of 3.3.7.21 loads into 3.3.7.19 and back: the files of the exit nodes are the same
   (the records, the sign-in key and the fingerprint of each), the new fields of the records go as they are.

"Torrent trackers and transfers" and the SOCKS5 activity need no steps: on the rollback the gateway builds its table,
xray and DNS again with the code of 3.3.7.19. Dropping DHT, UDP trackers, the BitTorrent handshake and announce,
trackers by address, Kaskad’s own list and the DNS of devices only through the gateway go — the switch again closes
the trackers and sites from the lists of RoscomVPN, as in 3.3.7.19 (a switch turned off removes these rules without a
rollback too). The downloaded tracker list stays in `/var/lib/kaskad/rules/trackers/`, 3.3.7.19 does not read it.
3.3.7.19 again does not count SOCKS5 traffic in the activity. The gateway xray restarts once at the most — when its
settings change (the switch is on or there are SOCKS5 devices); the same on the update to 3.3.7.21. Connections
through xray drop for a moment, devices reconnect by themselves. The TrustTunnel certificate without a domain issued
anew at the update stays: 3.3.7.19 does not change it, the settings given to TrustTunnel devices after the update work
after the rollback too.

"Exit layout" needs no step: 3.3.7.19 does not know the templates, the levels of the groups stay as they are, and it
keeps your templates and the template of each group without erasing them. The exits a template left out of the
levels (for example IPv6 ones of "IPv4 only") 3.3.7.19 puts on the levels again — as new exits, usually into the
last level of the group. After the next update the template of the group is in place; to take these exits out of the
levels again — "Apply" it in the group.

The rollback itself is 3.3.7.19 installed over it: download its `install.sh` by the commit of the release and run it
(the GitHub key of the club is needed). The users, devices, exits, records of the exit nodes and settings stay. Do not
change the update branch: without `KASKAD_BRANCH` in the command the written branch stays, and menu 11 offers
3.3.7.21 again later.

```bash
export GH_TOKEN=YOUR_GITHUB_KEY; curl -sL --proto-redir =https -H "Authorization: token $GH_TOKEN" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/7ae0cc34baed39d5ae747d77f03c49c830a3cb8a/install.sh -o install.sh && chmod +x install.sh && ./install.sh
```

**Rolling back from 3.3.7.19 to 3.3.7.18** — no steps without exit nodes. When exit nodes were added:

1. An exit node in the middle of its installation (in `kaskadctl gw exit-node list` — "checking", "sending files",
   "installing", "taking the result" or "checking the exits") — wait for the result: 3.3.7.18 does not know the
   installation service of an exit node.
2. 3.3.7.18 does not see or manage exit nodes; their exits stay in the pool and work as ordinary keys. To remove an
   exit node with the user kaskad on it — before the rollback: `kaskadctl gw exit-node del <node> --keep-exits` (the
   exits stay as ordinary keys, the products on the exit node too).
3. A copy of the settings (.kbk) made on 3.3.7.19 with exit nodes is not loaded by 3.3.7.18: it has the files of the
   exit nodes the older version does not know ("The backup contains an unknown file (…) — not loading it"). A copy without exit
   nodes — made before they were added or after `del` — loads as before.

After the rollback the rules with which 3.3.7.19 closed IPv6 of the AmneziaWG exits (`ip -6 rule` … `fwmark` …
`unreachable`) stay until the server reboots and break nothing; after a reboot 3.3.7.18 does not set them, and IPv6
may go past an AmneziaWG exit again, as before 3.3.7.19.

**Rolling back from 3.3.7.18 to 3.3.7.17** — two steps before it: the own networks of the protocols
and the copy of the settings. Nothing else needs a step: the panel keeps the keys of repeated requests in memory only,
the new files of 3.3.7.18 (the hidden events, the HTTP/2 socket of the site) are not read by the older version, the
timer kaskad-ipcert.timer is in 3.3.7.17 too.

1. The own networks of the protocols. A protocol installed for the first time on 3.3.7.18 got a random /24 network,
   and every protocol whose network was changed has its own one too ("Settings" of a protocol → "Network", the menu
   17 → 1 → "Change network", `kaskadctl gw inbound set … --net`). 3.3.7.17 does not know own networks: it brings the
   protocols up on the standard networks, and WireGuard and AmneziaWG devices do not connect until they get their
   settings again. So before the rollback look at `kaskadctl gw inbound show <kind>` of every protocol (the line
   "network: … (own; the standard one is …)") and give each one with its own network the standard one back:
   `kaskadctl gw inbound set <kind> --net default --yes`; for OpenVPN — for each instance, with `--net-proto udp` or
   `--net-proto tcp`. L2TP, PPTP and SSTP share one network — the command for one of them is enough. The command
   refuses when another protocol took the standard network with its own one — give the standard one back to that
   protocol first. Then give the settings again to the WireGuard and AmneziaWG devices marked "waits for settings":
   3.3.7.17 keeps their addresses in the standard network.
2. The copy of the settings. A copy where the protocols have own networks (the first line of the file is
   `KASKAD-BACKUP 2`) is not taken by 3.3.7.17 and earlier: "The backup was made by a newer Kaskad". Make a new copy
   after step 1 — its first line is `KASKAD-BACKUP 1`.

After the rollback to 3.3.7.17:
- the domain in the keys follows the rule of 3.3.7.17 again: it also goes where the node’s IP is needed (the hand-out
  over several IPs, the node’s own addresses, the certificate for the IP);
- the site and the panel on the domain answer over HTTP/1.1 only; VLESS TLS links with ALPN h2 and http/1.1 keep
  working;
- the warnings about a VLESS Reality masking site of the VK group are gone, and VK sites can be chosen again;
- the events hidden with "Clear" show again;
- SSTP and OpenConnect installed on 3.3.7.18 stay on "1.2 only";
- the ⚠РФ tick has its former text, the consent given stays valid;
- the writes of the panel restart xray before the answer again: by the domain on 443 the panel may say "No connection
  to the panel" — reload the page before repeating; a repeat of "Add device" may make a second device again, and a
  TrustTunnel device restarts xray again;
- `tt://` in "Keys and subscriptions" on a computer is "Format not recognised" again (to add the key —
  `kaskadctl gw exit-add`, the key on its input);
- right after `kaskadctl ipcert issue` port 80 may count as taken for about a minute again — retry in a minute.

Rolling back from 3.3.7.16 to 3.3.7.15 or earlier, in this order: `kaskadctl gw v6 off --yes` (if IPv6
for devices was turned on), `kaskadctl site shared443 off` and `kaskadctl gw tt-down` (if the shared port 443 or
TrustTunnel was turned on), the rollback of the version, then the accounting by address goes (if the server has two
addresses of one family or more). The hand-out over several IPs, user groups and templates need no steps before the
rollback — what changes after it, also below.

**IPv6 for devices (IPv6 in the tunnel)** — before rolling back to 3.3.7.15 or earlier, where it is not:

1. First turn IPv6 for devices off: `kaskadctl gw v6 off --yes`. The command takes everything away and brings back the
   former `sysctl` values from `/etc/kaskad/gw/v6-sys.json`. Then — the steps below on TrustTunnel and the shared port
   443 (if they were turned on), then the rollback of the version.
2. The devices whose `.ovpn` files already have IPv6 are listed in `kaskadctl gw v6 show` (".ovpn files with IPv6").
   Look at the list before the rollback: after it issue `.ovpn` to these devices again. The old version takes IPv6 out
   of OpenVPN, and with such files IPv6 may go past the tunnel.
3. If you forgot to turn it off, nothing leaks, but rules, services and `sysctl` values stay on the server. Take them
   away by hand:
   - the DNS services with IPv6: `systemctl disable --now kaskad-gw-dns6 kaskad-gw-dnsdirect6`, then delete their files
     `kaskad-gw-dns6.service` and `kaskad-gw-dnsdirect6.service` from `/etc/systemd/system`;
   - `sysctl` — the values from `/etc/kaskad/gw/v6-sys.json`, as they were before the switch-on: `forwarding` →
     `sysctl -w net.ipv6.conf.all.forwarding=<value>`, each of `accept_ra` →
     `sysctl -w net.ipv6.conf.<interface>.accept_ra=<value>`. Do not set `forwarding=0` blindly: it may break Docker or
     a VPN next to Kaskad;
   - the files: `rm /etc/sysctl.d/90-kaskad-v6.conf /etc/systemd/network/*.network.d/90-kaskad-v6.conf`. The drop-in
     acts at the next bring-up of the network; do not restart the network now;
   - the `ip -6 rule` rules of Kaskad: `to <prefix> lookup main`, `fwmark 0x300/0xff00 lookup 200` and
     `from <prefix> fwmark 0/0xffff lookup 199` (usually the numbers 4001, 4003, 4004, but they may differ; the prefix —
     from `prefixes` in `v6-sys.json`). Take each away: `ip -6 rule del pref <number>`. The routes:
     `ip -6 route del local ::/0 dev lo table 200` and `ip -6 route del unreachable default table 199`;
   - ip6tables: `ip6tables -D FORWARD -m connmark --mark 0x4b000000/0xff000000 -m comment --comment kaskad:compat -j ACCEPT`
     and the same for `INPUT` with `kaskad:compat-in`;
   - at the end — `rm /etc/kaskad/gw/v6-sys.json`.
4. Removing Kaskad (menu 15) with IPv6 for devices on takes all this away by itself and brings back the former
   `sysctl` — also when `kaskadctl` does not answer.

**TrustTunnel and the shared port 443** — before rolling back to 3.3.7.15 or earlier, where they are not (if the
TrustTunnel inbound or exits or "Shared port 443" were turned on):

1. `kaskadctl site shared443 off` — TCP 443 goes back to its previous owner (VLESS TLS or Reality and the site behind
   it); links already given stay the same. If the shared 443 is not taken away before the rollback, xray of the old
   version may move to a spare port, and VLESS at `domain:443` does not open until the settings are applied again.
   Check — `kaskadctl site shared443 status`.
2. `kaskadctl gw tt-down` — takes off the machine the TrustTunnel server, the client programs of the TrustTunnel exits,
   the TrustTunnel watchdog timer, its UFW rules and the certificate renewal hook; the TrustTunnel records in the
   settings stay. Roll the version back only when the command says "The previous version can be brought back now";
   "Not everything is down" — fix the cause it names and run the command again.
3. The old version does not know TrustTunnel exits: in groups the other exits work, and give devices whose route goes
   straight to a TrustTunnel exit another exit before the rollback. TrustTunnel devices do not connect after the
   rollback.
4. Left behind, but neither read nor started by the old version: the users `kaskad-tt`, `kaskad-ttc`, `kaskad-sni` and
   the directories `/usr/lib/kaskad/tt`, `/opt/kaskad/gw/tt`, `/etc/kaskad/gw/tt`, `/etc/kaskad/gw/ttc`,
   `/etc/kaskad/gw/sni`. Back on 3.3.7.16 — turn on the TrustTunnel protocol ("Protocols") or a TrustTunnel exit
   in the panel, the shared port 443 — again in "Settings › Domain and site".
5. Among what is left are secrets, readable by root only (the copy of the key — also by the group `kaskad-tt`): the
   passwords of TrustTunnel devices — `/etc/kaskad/gw/tt/credentials.toml`, the keys of TrustTunnel exits —
   `/etc/kaskad/gw/ttc/*.toml`, the copy of the certificate's private key — `/opt/kaskad/gw/tt/tls/key.pem`.
   TrustTunnel is no longer needed — delete them with their directories:
   `rm -r /etc/kaskad/gw/tt /etc/kaskad/gw/ttc /opt/kaskad/gw/tt`.

**The accounting by address (the "went silent" watchdog)** — on a server with two addresses of one family or more
3.3.7.16 puts its own nft chains and sets: `gw_edge` and `gw_edge_ru` in the table `ip kaskad`, `gw_edge6` in
`ip6 kaskad6`. Taking them away before the rollback is no use — the collector puts them back every 2 min. After the
rollback to 3.3.7.15 they stay in the kernel until the server reboots. They only count packets (`policy accept`,
nothing is cut), but with the lists "Russian sites direct" the rule of `gw_edge` refers to the set `gw_ru`: while the rule
stands, turning the gateway off in the old version cannot take that set away alone and creates the whole table
`ip kaskad` anew. Take them away right after the rollback — the chain first, then the sets (the answer "No such file
or directory" — there is no such object): the commands above, after "Учёт по адресам". The files of the accounting and
the watchdog — `/var/lib/kaskad/gw/edge_ips.csv`, `edge_day.json` and `edge.json` — are not read by the old version;
addresses the watchdog took out of the hand-out are handed out again.

**The hand-out over several IPs, user groups and templates** — no steps before the rollback; after the rollback to
3.3.7.15:

1. Subscriptions, when the app refreshes them: IPv4 — the client address for everyone (users who were handed another
   address move to it; if the client address was the only one to "Accept and hand out", nothing changes), IPv6 — the
   lines of one of the handed-out IPv6 for everyone: the "IPv6 rows" of the levels and of the server do not act. The
   order of the lines is the old one (VLESS and Hysteria2 first), the subscription recipes and the "Subscription name" do not
   act: an app may pick another server.
2. The roles of the addresses stay: "Don’t accept" still does not accept, files and QR on other addresses work while
   that address takes connections. "Pin an address", "How to hand out", the change of the address every N days
   (`--rotate`) and the watchdog do not act.
3. The traffic path of users and devices is the same as on 3.3.7.16: groups and templates are already written into
   their fields. The groups, templates and recipes themselves stay in the settings and do not act.
4. Back on 3.3.7.16 — everything acts again, subscriptions take the addresses of the hand-out on refresh. A path you
   changed in the old version is "own": the mark of the template or the group is taken off, the journal gets a line.
   The issues of the old version are not recorded: which files are on which address — by the last record of 3.3.7.16,
   an extra mark "issue again" may show.

### Документы

- [docs/k3/SPEC-wave1.md](docs/k3/SPEC-wave1.md) — движок пробросов, переезд, возврат;
- [docs/k3/SPEC-wave2-gateway.md](docs/k3/SPEC-wave2-gateway.md) — шлюз;
- [docs/k3/TESTERS-3.1.md](docs/k3/TESTERS-3.1.md) — проверка шлюза на настоящих устройствах;
- [docs/k3/DESIGN-SYSTEM.md](docs/k3/DESIGN-SYSTEM.md) — дизайн-система веб-панели и мастера (токены, компоненты, шрифты);
- в самой программе — меню 13 «Инструкция» (12 страниц).

---

## Возможности

| Функция | Описание |
|---|---|
| **Каскад UDP** | AmneziaWG, WireGuard — одна команда |
| **Каскад TCP** | VLESS, XRay, VMess, Reality, Trojan |
| **Каскад MTProto** | Telegram-прокси |
| **Custom Rule** | Разные порты входа/выхода, SSH, RDP и т.д. |
| **GeoIP + Ping-test** | При добавлении IP: GeoIP (страна/ISP) + 3 пинга |
| **Live Ping** | Пинг с ASCII-графикой (обновление 1 сек) |
| **Telegram Bot** | Полное управление через кнопки (Inline и Reply-клавиатура) |
| **Прокси для API Telegram** | Бот ходит в Telegram через пул ключей VLESS и AmneziaWG 1.0–3.1 (`vpn://` и `.conf` приложения Amnezia и goAmnezia pro) с резервом |
| **Ping в боте** | 1 раз / 10 раз (среднее) / 60 секунд (непрерывно) |
| **Мониторинг** | Автопинг с порогом и частотой уведомлений (10с/60с/5м/15м) |
| **Имена/примечания** | Имена IP серверов + примечания, отображаются везде |
| **BBR Turbo** | Автоматическое включение Google BBR |
| **Безопасность** | Валидация IP/портов, маркировка правил, изоляция iptables |

---

## Установка

Подключитесь к VPS (Ubuntu/Debian/CentOS/Fedora) под `root`.

### Вариант A: репозиторий публичный

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/gokaskad/main/install.sh)
```

Или файлом: `curl -fsSL https://raw.githubusercontent.com/potap1978/go-all/gokaskad/main/install.sh -o install.sh && bash install.sh`.
Однострочник сам сохраняет программу во временный файл, проверяет, что она скачана целиком, и продолжает с него —
результат тот же, что при запуске файлом. `curl … | bash` тоже работает, если открыт терминал (вопросы читаются с него).

### Вариант B: репозиторий приватный (с GitHub PAT)

```bash
bash <(curl -fsSL --proto-redir =https -H "Authorization: token YOUR_GITHUB_PAT" https://raw.githubusercontent.com/potap1978/go-all/gokaskad/main/install.sh)
```

Далее скрипт установит зависимости, включит IP forwarding/BBR и создаст глобальную команду `gokaskad`.

> Тот же PAT нужен пункту «Прокси для API Telegram» для ядра AmneziaWG (`bin/` репозитория приватный).
> Ключам AmneziaWG 3.x (их по умолчанию выдаёт goAmnezia pro) нужно ядро 3.1 — Kaskad 2.13 сам меняет
> на него прежнее ядро; пока нового нет, ключи 1.x/2.0 работают на старом, а меню говорит, чего не хватает.
> Скрипт ищет ключ сам: меню 8 → 6, `GITHUB_PAT` в `/etc/kaskad/config`, переменная `GH_TOKEN`,
> ключ goInstaller (`/opt/go-installer/token`); если нигде нет — спросит при первом добавлении AWG-ключа.
> Клон репозитория с `bin/` в `/opt/kaskad-pro` (или рядом со скриптом) избавляет от сети вовсе.

```bash
gokaskad
```

---

## Документация

Полная документация: **`DOCS.md`**

---

## Быстрый старт

### 1. Создать каскад (пример WireGuard)

```
Меню → 1
IP адрес зарубежного сервера: 192.0.2.4   (0 или Enter — назад)
Порт: 51820
Применить? y                                 (Enter или n — отменено, правило не создано)
```

goKaskad K-3 напишет: «В приложении на телефоне укажите адрес <IP этого сервера> и порт 51820» — замените в клиенте
Endpoint (адрес сервера) на IP этого сервера, порт тот же.

### 2. Настроить Telegram-бота

```
Меню → 8 → 1  →  Вставить токен от @BotFather
Меню → 8 → 2  →  Отправить сообщение боту, нажать Enter
Меню → 8 → 4  →  Запустить бота
```

В Telegram: `/start` — появится меню с кнопками.

### 3. Включить мониторинг

```
Меню → 7 → 1  →  Выбрать сервер → Интервал → Порог (мс)
Меню → 7 → 3  →  Запустить службу
```

Алерты приходят в Telegram, когда пинг превышает порог.

---

## Структура меню

Сверху — шапка «что с сервером»: IP и пробросы, домен и сертификат, адрес панели (маской, F1 — целиком на
5 минут), входы шлюза значками (● работает, ✗ не работает, ○ выключен), живые выходы и первая неполадка.
Ниже — пункты в два столбца (всё вместе — в окно 80×24):

```
 1) AmneziaWG / WireGuard (UDP)       12) PROMO
 2) VLESS / XRay (TCP)                13) Инструкция
 3) TProxy / MTProto (TCP)            14) Имена серверов
 4) Кастомное правило                 15) Удалить goKaskad K-3
 5) Правила                           16) Движок и перенос
 6) Ping (live)                       17) Шлюз: телефоны и роутеры
 7) Мониторинг                        18) Веб-панель
 8) Telegram Bot                      19) Домен и сайт
 9) Удалить правило                   20) Быстрая настройка (в браузере)
10) Сбросить всё                      21) Поиск неполадок
11) Обновить скрипт                    0) Выход
```

Номера 1–19 прежние. 21 — все неполадки списком с советом и переходом к нужному пункту цифрой.

---

## Telegram Bot — кнопки

```
🔀 AWG/WireGuard (UDP)     — добавить UDP каскад
🔀 VLESS/XRay (TCP)        — добавить TCP каскад
🔀 MTProto/TProxy (TCP)    — добавить TCP каскад
🛠 Custom Rule             — произвольное правило
📋 Правила                 — список активных правил
🏓 Ping                    — пинг (1x / 10x / 60 сек)
📊 Мониторинг              — добавить/удалить/список мониторов
❌ Удалить правило          — удалить конкретный каскад
🗑 Сбросить всё            — полная очистка (с подтверждением)
⌨️ Reply-клавиатура         — переключение типа меню
```

---

## Файлы и пути

| Путь | Назначение |
|---|---|
| `/usr/local/bin/gokaskad` | Глобальная команда запуска |
| `/opt/kaskad/bin/gokaskad` | Копия программы, которую запускают службы |
| `/opt/kaskad/bin/kaskadctl` | Ядро goKaskad K-3 (Python): `fwd`, `net`, `migrate`, `gw` |
| `/etc/kaskad/config` | Токен бота и Chat ID |
| `/etc/kaskad/state.json` | Движок, пробросы и шлюз (goKaskad K-3) |
| `/etc/kaskad/secrets.json` | Ключи и пароли шлюза, только root |
| `/etc/kaskad/monitors/` | Конфигурации мониторов |
| `/etc/kaskad/aliases` | Имена/примечания/GeoIP для IP |
| `/var/backups/kaskad/` | Резервные копии перед переездом на nftables |
| `/var/log/kaskad.log` | Лог всех действий |

---

## Системные службы

```bash
# Telegram-бот
systemctl status kaskad-bot
journalctl -u kaskad-bot -f

# Мониторинг
systemctl status kaskad-monitor
journalctl -u kaskad-monitor -f

# Движок пробросов nftables (Kaskad 3): загрузка таблицы и сторож раз в минуту
systemctl status kaskad-net kaskad-net-watch.timer
/opt/kaskad/bin/kaskadctl net status

# Шлюз (Kaskad 3.1): входы, DNS, xray, сборщик сессий
/opt/kaskad/bin/kaskadctl gw status
journalctl -u 'kaskad-gw-*' -n 50
```

---

## Лицензия

Для частного использования. Распространение запрещено.
