# goAmnezia pro 1.0.15 — выпуск 24.12.2026: Keenetic / Netcraze + пресет `quic` (`<r 1000><r 182>`), предел 1000 байт на случайный тег и `b_first` на 3.1

Короткая сводка для человека и для ИИ: что вошло, где это в коде, как проверялось и как откатить.
**При расхождении с кодом верить коду.**

| | |
|---|---|
| Ветки | `main` = `dev` = 1.0.15 (метка `v1.0.15`, выпуск 24.12.2026 по решению владельца от `v1.0.14` `8fbac44`) |
| Учёт | `docs/FINDINGS_TRACKER.md`: точка продолжения 24.12.2026, строки `KEENETIC-QUIC-I1` и `RELEASE-1.0.15` |

---

## 0. Сводка

1. **Пресет `quic` совместим с роутерами Keenetic / Netcraze (1.5, 2.0 и 3.1).** Спецификация AmneziaWG CPS
   (`docs.amnezia.org/documentation/amnezia-wg/`) и прошивки KeeneticOS / Netcraze NDMS (и 5.1, и 5.2 с AWG 3.1)
   ограничивают один случайный тег `<r>`, `<rc>`, `<rd>` 1000 байтами: прежний `QUIC_I1` с хвостом `<r 1182>` отвергался
   при импорте `.conf` с «Invalid I1 value». Хвост разбит на `<r 1000><r 182>`:
   `QUIC_I1 = "<b 0xc30000000108><r 8><b 0x0000449e><r 1000><r 182>"` — на проводе те же ровно 1200 байт QUIC v1 Initial.
2. **Бесшовная миграция установленных и подхватываемых профилей `quic`.** Константа `LEGACY_QUIC_I1` сохранена для
   миграции: `_migrate_i1_universal`, `import-adopt` и `import-reconcile ... apply` переводят ровно `LEGACY_QUIC_I1` в
   обновлённый `QUIC_I1` без перезапуска контейнера, без перевыпуска ключей и без разрыва текущих сессий (с сохранением
   всех защит от чужих пиров в живом конфиге и отката).
3. **Проверка предела ≤ 1000 байт на каждый тег `<r>`/`<rc>`/`<rd>`.** В режиме записи (`write`) тег больше 1000 байт
   отклоняется кодом `rand_max` с понятным сообщением RU/EN и точным примером разбивки (`<r 1000><r 182>`); при подхвате
   (`adopt`) выдаётся предупреждение в `ipacket_warnings`, не блокирующее импорт и правку других параметров.
4. **Правило `b_first` снято с линии `3.1`, сохранено на `1.5` и `2.0`.** AWG 3.1 поддерживается в KeeneticOS 5.2+, где
   ошибка первого тега 5.1 исправлена: на профилях `3.1` разрешены валидные CPS-пакеты, начинающиеся с `<r>`, `<t>`,
   `<rc>`, `<rd>` (без отказа при записи и без ложного предупреждения о 5.1 при подхвате), тогда как `1.5` и `2.0`
   по-прежнему защищены правилом `b_first` для KeeneticOS 5.1.

---

## 1. Где это в коде и тестах

- `lib/awgkeys.py` — `QUIC_I1`, `LEGACY_QUIC_I1`, `IPACKET_RAND_MAX = 1000`, `i1_universal()`, `_ipacket_scan(..., line)`,
  `ipacket_problems(..., line)`, `ipacket_warnings(..., line)`, подкоманда `ipackets [--mode M] [--line L]` (с автоопределением
  `detect_line`, если `--line` не передан). На `1.5`/`2.0` в `write` `b_first` проверяется раньше `rand_max`, чтобы для
  `<r 1100>` сразу подсказать ведущий `<b 0x…>`.
- `lib/amnezia.sh`, `lib/import.sh`, `install.sh` — проброс линейки в `ga_amn_ipacket_reason` / `ga_amn_ipacket_warnings`,
  миграция `LEGACY_QUIC_I1` (`profile-i1-universal` `legacy-quic->quic`), предупреждения пропуска `amnezia_i1q_skip*` и
  строка обновления `mig_i1_quic`.
- `lib/lang/{ru,en}.d/{amnezia,menu}.sh` — словарные строки `amnezia_err_ipacket_rand_max`,
  `amnezia_warn_ipacket_rand_max`, `amnezia_i1q_skip*`, `mig_i1_quic` и «Что нового» 1.0.15 (`upd_l1`…`upd_l12`).
- `lib/common.sh`, `gopack.json`, `gopack.sha256` — версия `1.0.15` и свежие суммы пакета `tools/gopack.py`.
- Быстрый путь панели `lib/core_read.py` не затронут (`python3 tests/check_core_read.py` — 156 мест без изменений).
- Тесты: `tests/test_awgkeys.py`, `tests/test_params_dryrun.sh` (§14), `tests/test_import_dryrun.sh`,
  `tests/test_kmod_dryrun.sh`, `tests/test_dupline_dryrun.sh` (§9).

---

## 2. Как проверялось

- Статические проверки и сухие прогоны: `test_awgkeys.py` (130/130), `test_params_dryrun.sh` (211/211),
  `test_import_dryrun.sh` (216/216), `test_kmod_dryrun.sh` (76/76), `test_dupline_dryrun.sh`, `test_update_dryrun.sh`,
  `check_i18n_ssh.py`, `check_i18n_bot.py`, `check_actions.py`, `check_bootstrap_files.py`, `check_core_read.py`,
  `tools/gopack.py --check`, `shellcheck`.
- Проверяльщик (`reviewer`) + мутационная проверка на непатченном `8fbac44` (все новые тесты ловят прежнее поведение).
- **Живой стенд `test1` и реальный роутер Keenetic / Netcraze владельца (24.12.2026):**
  1. На `test1` (1.0.13) профиль `awg3` (3.1) переведён на `preset=quic` (`LEGACY_QUIC_I1` с `<r 1182>`), затем выполнено
     живое обновление на новый код: `awg3` автоматически мигрировал на `<r 1000><r 182>` в `config.json`, `state/` и
     контейнере без перезапуска (`StartedAt` контейнера не изменился).
  2. Поднят режим Pro с сертификатом Let's Encrypt и `awg3` (`3.1`, `preset=quic`) на `:443/udp`; проверены отказы
     `rand_max` на `<r 1182>`, `b_first` на `1.5` и приём `<r 2><b …>` на `3.1`.
  3. Владелец импортировал выданный `.conf` (`3.1`, `preset=quic`, `<r 1000><r 182>`) в живой роутер Keenetic / Netcraze:
     импорт прошёл без ошибки `Invalid I1 value`, подтверждены рукопожатие и растущий двусторонний обмен пакетами RX/TX
     на роутере и на сервере (`awg show awg0`, `traffic`).

---

## 3. Как откатить

`git revert` коммитов выпуска 1.0.15 (или возврат на тег `v1.0.14` `8fbac44`). Выданные клиентские ключи как с `<r 1182>`,
так и с `<r 1000><r 182>` полностью совместимы с серверным контейнером, поскольку сигнатурные пакеты `I1–I5` отправляет
только клиент, а на сервере они закомментированы.
