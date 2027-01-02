#!/usr/bin/env python3
# goDNS — Copyright (c) 2026 potap1978. All rights reserved.
"""goDNS — окна статистики запросов поверх НАКОПИТЕЛЬНЫХ счётчиков dnsdist.

Зачем это на python3, а не на bash: та же причина, что у json_get — python3
есть на всех целевых образах, а арифметика с ~1600 строками, свёрткой в
корзины и тремя ловушками на bash превращается в поле мин. Все строки для
человека живут в lib/stats.sh (t/tf); этот файл печатает только данные.

Модель. dnsdist отдаёт через консоль ТОЛЬКО накопительные счётчики
(dumpStats), окон он не считает. Окна получаются вычитанием срезов, которые
раз в минуту снимает systemd-таймер. Файл срезов — одно состояние
фиксированного размера:

    V  1                                             формат
    R  ts  svcmark  queries  cachehits  servfail     последний сырой срез
    M  минута  срезов  Δзапросы  Δкэш  Δservfail  разрыв   (≤ 24 часов)
    H  час     срезов  Δзапросы  Δкэш  Δservfail  разрыв   (≤ 7 суток)

Поминутные строки старше суток сворачиваются в часовые ПРИ ДОБАВЛЕНИИ
среза, часовые старше недели отбрасываются: ~1440 M + ~169 H строк, размер
файла постоянен навсегда (ловушка 3).

Три ловушки, из-за которых наивное вычитание врёт:
 1. Перезапуск службы обнуляет счётчики. «Текущее < предыдущего» — это
    старт с нуля, а не отрицательный трафик. Чтобы отличить перезапуск от
    аномалии, в срезе хранится ActiveEnterTimestampMonotonic службы: метка
    сменилась — счётчики законно начались заново, и дельта равна текущему
    значению. Метка та же, а счётчик упал — данные не объяснить, дельта
    берётся текущим значением, срез помечается разрывом.
 2. Перезагрузка сервера оставляет ДЫРУ между срезами. Часы без срезов —
    не «ноль запросов», а отсутствие сервера. Пауза больше GAP_SEC помечает
    срез разрывом; окно с разрывом внутри показывается как приблизительное,
    а скорость считается по ПОКРЫТОМУ времени (срезов × 60 с), не по ширине
    окна.
 3. Рост файла — см. свёртку выше.

Подкоманды:
    ingest <файл>                    срезы из stdin: ts svcmark q hits fails
    report <файл> [--now N]         все окна + спарклайны + возраст, TSV
    window <файл> <окно> [--now N]  одно число (rc 1 — данных нет)
    spark  <файл> <N> [K] [--now N] спарклайн: N знаков по K срезов
"""

import math
import os
import sys
import tempfile
import time

SLICE = 60                  # шаг срезов, секунд
GAP_SEC = 150               # пауза больше этой = разрыв (2.5 интервала)
STALE_SEC = 150             # свежих срезов нет — хвост окна дырявый
MIN_HORIZON = 24 * 3600     # поминутный слой
HOUR_HORIZON = 7 * 24 * 3600
BARS = "▁▂▃▄▅▆▇█"
GAP_CHAR = "·"

# имя, ширина, запас на неточность границы (свёртка и шаг срезов)
WINDOWS = [
    ("1m", 60, 150),
    ("15m", 900, 150),
    ("1h", 3600, 150),
    ("1d", 86400, 300),
    ("7d", 604800, 4200),
]


class State:
    def __init__(self):
        self.raw = None          # (ts, svcmark, q, h, f)
        self.mins = {}           # минута -> [n, dq, dh, df, gap]
        self.hours = {}          # час    -> [n, dq, dh, df, gap]


def _int(s, default=0):
    try:
        return int(s)
    except (TypeError, ValueError):
        try:
            return int(float(s))
        except (TypeError, ValueError):
            return default


def _load_with_meta(path):
    st = State()
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return st, 0, 0
    n_lines = raw.count(b"\n")
    n_bytes = len(raw)
    for line in raw.decode("utf-8", "replace").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        tag = parts[0]
        if tag == "R" and len(parts) >= 6:
            st.raw = (_int(parts[1]), parts[2],
                      _int(parts[3]), _int(parts[4]), _int(parts[5]))
        elif tag in ("M", "H") and len(parts) >= 7:
            ts = _int(parts[1])
            row = [_int(parts[2]), _int(parts[3]), _int(parts[4]),
                   _int(parts[5]), 1 if parts[6] == "1" else 0]
            (st.mins if tag == "M" else st.hours)[ts] = row
    return st, n_lines, n_bytes


def load(path):
    return _load_with_meta(path)[0]


def save(path, st):
    d = os.path.dirname(path) or "."
    os.makedirs(d, mode=0o751, exist_ok=True)
    # Заголовок по-английски: это машинный файл, и его читают рядом с
    # английскими именами полей. Всё, что видит оператор, живёт в меню и
    # панели — они переведены.
    out = ["# goDNS pro — query statistics. Machine file, do not edit by hand.",
           "# M/H: timestamp  slices  d_queries  d_cache  d_servfail  gap",
           "V\t1"]
    if st.raw:
        ts, mark, q, h, f = st.raw
        out.append("R\t%d\t%s\t%d\t%d\t%d" % (ts, mark, q, h, f))
    for tag, table in (("H", st.hours), ("M", st.mins)):
        for ts in sorted(table):
            n, dq, dh, df, gap = table[ts]
            out.append("%s\t%d\t%d\t%d\t%d\t%d\t%d" % (tag, ts, n, dq, dh, df, gap))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".stats.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def rollup(st, now):
    """Поминутные старше суток — в часовые корзины; часовые старше недели — вон.

    Зовётся на каждом срезе, поэтому обычно переносит ноль или одну строку.
    """
    cut_min = now - MIN_HORIZON
    for ts in [t for t in st.mins if t < cut_min]:
        n, dq, dh, df, gap = st.mins.pop(ts)
        hour = ts - ts % 3600
        b = st.hours.setdefault(hour, [0, 0, 0, 0, 0])
        b[0] += n
        b[1] += dq
        b[2] += dh
        b[3] += df
        b[4] |= gap
    cut_hour = now - HOUR_HORIZON
    for ts in [t for t in st.hours if t + 3600 <= cut_hour]:
        del st.hours[ts]


def apply_sample(st, ts, mark, q, h, f):
    prev = st.raw
    st_raw_new = (ts, mark, q, h, f)
    if prev is None:
        # Первый срез — только точка отсчёта: окна для него неизвестны.
        st.raw = st_raw_new
        return
    pts, pmark, pq, ph, pf = prev
    if ts <= pts:
        # Часы ушли назад или повтор той же секунды — не портим историю.
        return
    gap = 1 if ts - pts > GAP_SEC else 0
    marks_known = mark != "-" and pmark != "-"
    if marks_known and mark != pmark:
        # Ловушка 1: служба перезапускалась (или сервер перезагружался) —
        # счётчики законно начались с нуля, дельта = текущее значение.
        dq, dh, df = q, h, f
    elif q < pq:
        # Счётчик упал, а метка старта та же (или мы её не знаем) —
        # объяснить нечем; берём текущее значение и честно помечаем разрыв.
        dq, dh, df = q, h, f
        gap = 1
    else:
        dq, dh, df = q - pq, max(0, h - ph), max(0, f - pf)
    minute = ts - ts % SLICE
    row = st.mins.setdefault(minute, [0, 0, 0, 0, 0])
    row[0] += 1
    row[1] += dq
    row[2] += dh
    row[3] += df
    row[4] |= gap
    st.raw = st_raw_new
    rollup(st, ts)


def cmd_ingest(path):
    lock_fd = _user_lock_open(path)
    try:
        st = load(path)
        changed = False
        for line in sys.stdin:
            parts = line.split()
            if len(parts) < 5:
                continue
            apply_sample(st, _int(parts[0]), parts[1],
                         _int(parts[2]), _int(parts[3]), _int(parts[4]))
            changed = True
        if changed:
            save(path, st)
    finally:
        os.close(lock_fd)
    return 0


def human(n):
    if n < 1000:
        return str(n)
    for div, suf in ((1000 * 1000, "M"), (1000, "k")):
        if n >= div:
            v = n / div
            return ("%.1f%s" if v < 10 else "%.0f%s") % (v, suf)
    return str(n)


def window_stats(st, now):
    """[(имя, raw|None, human, метка full|approx|none, rate, cache%, fails)]"""
    all_rows = [(ts, r) for ts, r in st.mins.items()]
    all_rows += [(ts, r) for ts, r in st.hours.items()]
    oldest = min((ts for ts, _ in all_rows), default=None)
    newest_m = max(st.mins, default=None)
    res = []
    for name, width, slack in WINDOWS:
        if name == "1m":
            # «За минуту» — последний срез, а не сумма по календарной
            # границе: иначе на 59-й секунде цикла таймера окно мигало бы
            # прочерком, хотя данные секундной свежести есть.
            if newest_m is None or newest_m < now - STALE_SEC:
                res.append((name, None, "-", "none", None, None, None))
                continue
            picked = [(newest_m, st.mins[newest_m])]
        else:
            cut = now - width
            picked = [(ts, r) for ts, r in all_rows if ts >= cut]
            if not picked:
                res.append((name, None, "-", "none", None, None, None))
                continue
        n = sum(r[0] for _, r in picked)
        dq = sum(r[1] for _, r in picked)
        dh = sum(r[2] for _, r in picked)
        df = sum(r[3] for _, r in picked)
        mark = "full"
        if any(r[4] for _, r in picked):
            mark = "approx"        # ловушка 2: внутри окна есть разрыв
        if name != "1m":
            if oldest is not None and oldest > now - width + slack:
                mark = "approx"    # данные не достают до начала окна
            if newest_m is None or newest_m < now - STALE_SEC:
                mark = "approx"    # свежих срезов нет — дыра в хвосте окна
        rate = dq / (n * SLICE) if n else None
        cache = int(round(dh * 100.0 / dq)) if dq else None
        res.append((name, dq, human(dq), mark, rate, cache, df))
    return res


def buckets(st, nchars, k, now):
    """Разбивка на N корзин по K минутных срезов.

    Возвращает (end, vals, peak); None в vals — слот без данных.

    Отдельная функция, потому что тем же числам нужны ДВА представления:
    блочная строка для терминала и настоящий график в веб-панели. Считать
    их порознь нельзя — терминал и панель разошлись бы в цифрах, и
    объяснить это расхождение было бы нечем.

    Правый край — ПОСЛЕДНИЙ срез, а не текущая минута: срез текущей минуты
    ещё не снят почти всегда, и привязка к now рисовала бы вечную дыру
    справа.
    """
    if not st.mins:
        return None, [], None
    newest = max(st.mins)
    end = newest + SLICE
    step = k * SLICE
    span = nchars * step
    start = end - span
    sums = [0] * nchars
    seen = [False] * nchars
    peak = None
    for ts, r in st.mins.items():
        if start <= ts < end:
            idx = (ts - start) // step
            dq = r[1]
            sums[idx] += dq
            seen[idx] = True
            if peak is None or dq > peak:
                peak = dq
    vals = [sums[i] if seen[i] else None for i in range(nchars)]
    return end, vals, peak


def _format_series_row(name, k, end, vals, peak):
    if end is None:
        return "series\t%s\t-\t-\t-\t-" % name
    body = ",".join("-" if v is None else str(v) for v in vals)
    return "series\t%s\t%d\t%d\t%s\t%s" % (
        name, k * SLICE, end, body, peak if peak is not None else "-")


def series_row(st, name, nchars, k, now):
    """Строка отчёта с ЧИСЛАМИ ряда — для графика в панели.

    series <имя> <шаг-секунд> <конец-epoch> <v,v,-,v…> <пик>
    Прочерк вместо значения — слот без данных, ровно как «·» в терминале.
    """
    end, vals, peak = buckets(st, nchars, k, now)
    return _format_series_row(name, k, end, vals, peak)


def _format_sparkline(end, vals, peak):
    if end is None:
        return "-", None
    top = max((v for v in vals if v), default=0)
    chars = []
    for v in vals:
        if v is None:
            chars.append(GAP_CHAR)
        elif v == 0 or top == 0:
            chars.append(BARS[0])
        else:
            chars.append(BARS[max(1, int(math.ceil(v * 7.0 / top)))])
    return "".join(chars), peak


def sparkline(st, nchars, k, now):
    """N знаков по K минутных срезов; '·' — слот без данных."""
    end, vals, peak = buckets(st, nchars, k, now)
    return _format_sparkline(end, vals, peak)


def fmt_rate(rate):
    if rate is None:
        return "-"
    if rate >= 100:
        return "%.0f" % rate
    if rate >= 10:
        return "%.1f" % rate
    return "%.2f" % rate


def cmd_report(path, now):
    st, n_lines, n_bytes = _load_with_meta(path)
    for name, dq, hum, mark, rate, cache, df in window_stats(st, now):
        print("w\t%s\t%s\t%s\t%s\t%s\t%s\t%s" % (
            name,
            dq if dq is not None else "-",
            hum, mark, fmt_rate(rate),
            cache if cache is not None else "-",
            df if df is not None else "-"))
    b1 = buckets(st, 30, 2, now)
    b24 = buckets(st, 48, 30, now)
    chars, peak = _format_sparkline(*b1)
    print("spark\t%s\t%s" % (chars, peak if peak is not None else "-"))
    chars, peak = _format_sparkline(*b24)
    print("spark24\t%s\t%s" % (chars, peak if peak is not None else "-"))
    print(_format_series_row("1h", 2, *b1))
    print(_format_series_row("24h", 30, *b24))
    newest_m = max(st.mins, default=None)
    if st.raw and st.raw[0] >= (newest_m or 0):
        print("last\t%d" % max(0, now - st.raw[0]))
    elif newest_m:
        print("last\t%d" % max(0, now - newest_m))
    else:
        print("last\t-")
    print("size\t%d\t%d" % (n_lines, n_bytes))
    return 0


def cmd_window(path, name, now):
    st = load(path)
    for wname, dq, _hum, _mark, _rate, _cache, _df in window_stats(st, now):
        if wname == name:
            if dq is None:
                return 1
            print(dq)
            return 0
    return 2


# ═══════════════════════════════════════════════════════════════════════
# Per-user & global-blocked statistics (bounded file size forever)
# ═══════════════════════════════════════════════════════════════════════
# Tracks keys: "_global", "_admin", "_dot", and each "u_<8hex>" user.
# Storage budget per key:
#   • 1 K header row (raw counter snapshot + cumulative totals + last_seen)
#   • <= 61 M rows (1-minute non-zero delta buckets for last 1h)
#   • <= 169 H rows (1-hour non-zero delta buckets for last 7d)
# Plus <= 230 shared C coverage rows across the entire file (<50 KB for 50 users).

import fcntl
import json

USER_MIN_HORIZON = 3600
USER_HOUR_HORIZON = 7 * 24 * 3600


class UserKeyState:
    def __init__(self):
        self.raw = None          # (ts, svcmark, queries, blocked)
        self.total_q = 0
        self.total_b = 0
        self.last_seen = 0
        self.mins = {}           # minute_ts -> [dq, db]
        self.hours = {}          # hour_ts   -> [dq, db]


class UserStatsState:
    def __init__(self):
        self.keys = {}           # key -> UserKeyState
        self.cov_mins = {}       # minute_ts -> [slices, gap]
        self.cov_hours = {}      # hour_ts   -> [slices, gap]
        self.last_cov_ts = None


def _valid_user_stat_key(key):
    if not key or len(key) > 64:
        return False
    for ch in key:
        o = ord(ch)
        if o <= 32 or o == 127 or ch == "\t":
            return False
    return True


def _user_lock_open(path):
    d = os.path.dirname(path) or "."
    os.makedirs(d, mode=0o751, exist_ok=True)
    lock_path = path + ".lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o640)
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _parse_packed_buckets(base_slot, step, blob, out_dict):
    if not blob or blob == "-":
        return
    cur_off = 0
    for item in blob.split(","):
        if item == "":
            cur_off += 1
            continue
        if item.startswith("+"):
            cur_off += max(0, _int(item[1:], 0))
            continue
        if ":" in item:
            segs = item.split(":")
            off = _int(segs[0], -1)
            dq = max(0, _int(segs[1], 0))
            db = max(0, _int(segs[2], 0)) if len(segs) >= 3 else 0
            if off >= 0 and (dq > 0 or db > 0):
                out_dict[base_slot + off * step] = [dq, db]
                cur_off = off + 1
            continue
        segs = item.split("/")
        dq = max(0, _int(segs[0], 0))
        db = max(0, _int(segs[1], 0)) if len(segs) >= 2 else 0
        if dq > 0 or db > 0:
            out_dict[base_slot + cur_off * step] = [dq, db]
        cur_off += 1


def _pack_buckets(table, step):
    pts = [(ts, dq, db) for ts, (dq, db) in sorted(table.items()) if dq > 0 or db > 0]
    if not pts:
        return None
    base = pts[0][0]
    items = []
    cur_off = 0
    for ts, dq, db in pts:
        off = max(0, (ts - base) // step)
        gap = off - cur_off
        if gap == 1:
            items.append("")
        elif gap > 1:
            items.append("+%d" % gap)
        if db > 0:
            items.append("%d/%d" % (dq, db))
        else:
            items.append("%d" % dq)
        cur_off = off + 1
    return base, ",".join(items)


def user_load(path):
    ust = UserStatsState()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return ust
    for line in lines:
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        tag = parts[0]
        if tag == "C" and len(parts) >= 4:
            layer = parts[1]
            step = SLICE if layer == "M" else 3600
            target = ust.cov_mins if layer == "M" else ust.cov_hours
            if len(parts) == 4 and (":" in parts[3] or parts[3] == "-"):
                base = _int(parts[2])
                if parts[3] != "-":
                    for item in parts[3].split(","):
                        segs = item.split(":")
                        if len(segs) >= 2:
                            off = _int(segs[0], -1)
                            n = max(0, _int(segs[1], 0))
                            g = 1 if (len(segs) >= 3 and segs[2] == "1") else 0
                            if off >= 0 and n > 0:
                                target[base + off * step] = [n, g]
            elif len(parts) >= 5:
                ts = _int(parts[2])
                row = [_int(parts[3]), 1 if parts[4] == "1" else 0]
                target[ts] = row
        elif tag == "K" and len(parts) >= 9:
            key = parts[1]
            if not _valid_user_stat_key(key):
                continue
            ks = ust.keys.setdefault(key, UserKeyState())
            rts = _int(parts[2], -1)
            if rts >= 0:
                ks.raw = (rts, parts[3], _int(parts[4]), _int(parts[5]))
            ks.total_q = max(0, _int(parts[6]))
            ks.total_b = max(0, _int(parts[7]))
            ks.last_seen = max(0, _int(parts[8]))
        elif tag in ("P", "Q") and len(parts) >= 4:
            key = parts[1]
            if not _valid_user_stat_key(key):
                continue
            ks = ust.keys.setdefault(key, UserKeyState())
            base = _int(parts[2])
            if tag == "P":
                _parse_packed_buckets(base, SLICE, parts[3], ks.mins)
            else:
                _parse_packed_buckets(base, 3600, parts[3], ks.hours)
        elif tag in ("M", "H") and len(parts) >= 5:
            key = parts[1]
            if not _valid_user_stat_key(key):
                continue
            ks = ust.keys.setdefault(key, UserKeyState())
            ts = _int(parts[2])
            dq = max(0, _int(parts[3]))
            db = max(0, _int(parts[4]))
            if dq > 0 or db > 0:
                (ks.mins if tag == "M" else ks.hours)[ts] = [dq, db]
    return ust


def user_save(path, ust):
    d = os.path.dirname(path) or "."
    os.makedirs(d, mode=0o751, exist_ok=True)
    out = [
        "# goDNS pro — per-user query statistics. Machine file, do not edit by hand.",
        "# K: key  raw_ts  svcmark  raw_q  raw_b  total_q  total_b  last_seen",
        "# P/Q: packed minute (1h) / hour (7d) delta buckets per key",
        "V\t1",
    ]
    for layer, step, table in (("H", 3600, ust.cov_hours), ("M", SLICE, ust.cov_mins)):
        pts = [(ts, n, gap) for ts, (n, gap) in sorted(table.items()) if n > 0]
        if pts:
            base = pts[0][0]
            items = []
            for ts, n, gap in pts:
                off = max(0, (ts - base) // step)
                items.append("%d:%d:1" % (off, n) if gap else "%d:%d" % (off, n))
            out.append("C\t%s\t%d\t%s" % (layer, base, ",".join(items)))
    for key in sorted(ust.keys):
        ks = ust.keys[key]
        if ks.raw is not None:
            rts, rmark, rq, rb = ks.raw
        else:
            rts, rmark, rq, rb = -1, "-", 0, 0
        out.append("K\t%s\t%d\t%s\t%d\t%d\t%d\t%d\t%d" % (
            key, rts, rmark, rq, rb, ks.total_q, ks.total_b, ks.last_seen))
        ph = _pack_buckets(ks.hours, 3600)
        if ph is not None:
            out.append("Q\t%s\t%d\t%s" % (key, ph[0], ph[1]))
        pm = _pack_buckets(ks.mins, SLICE)
        if pm is not None:
            out.append("P\t%s\t%d\t%s" % (key, pm[0], pm[1]))
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".ustats.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        os.chmod(tmp, 0o640)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def user_rollup(ust, now):
    """Roll 1-minute buckets older than 1h into 1-hour buckets; prune > 7d."""
    cut_min = now - USER_MIN_HORIZON
    for ts in [t for t in ust.cov_mins if t < cut_min]:
        n, gap = ust.cov_mins.pop(ts)
        hour = ts - (ts % 3600)
        hb = ust.cov_hours.setdefault(hour, [0, 0])
        hb[0] += n
        hb[1] |= gap
    for ks in ust.keys.values():
        for ts in [t for t in ks.mins if t < cut_min]:
            dq, db = ks.mins.pop(ts)
            if dq > 0 or db > 0:
                hour = ts - (ts % 3600)
                hb = ks.hours.setdefault(hour, [0, 0])
                hb[0] += dq
                hb[1] += db
    cut_hour = now - USER_HOUR_HORIZON
    for ts in [t for t in ust.cov_hours if t + 3600 <= cut_hour]:
        del ust.cov_hours[ts]
    for ks in ust.keys.values():
        for ts in [t for t in ks.hours if t + 3600 <= cut_hour]:
            del ks.hours[ts]


def apply_user_sample(ust, ts, mark, key, q, b):
    if not _valid_user_stat_key(key) or ts <= 0:
        return False
    q = max(0, q)
    b = max(0, b)
    ks = ust.keys.setdefault(key, UserKeyState())
    prev = ks.raw
    if prev is None:
        ks.raw = (ts, mark, q, b)
        return True
    pts, pmark, pq, pb = prev
    if ts <= pts:
        return True
    gap = 1 if (ts - pts > GAP_SEC) else 0
    marks_known = (mark != "-" and pmark != "-")
    if marks_known and mark != pmark:
        # Trap 1: service restarted (ActiveEnterTimestampMonotonic changed),
        # so dnsdist counters started over from zero.
        dq, db = q, b
    elif q < pq or b < pb:
        # Counter decreased without a service mark change: take current
        # value for the reset counter(s) and flag a gap.
        dq = q if q < pq else (q - pq)
        db = b if b < pb else (b - pb)
        gap = 1
    else:
        dq = q - pq
        db = b - pb

    ks.raw = (ts, mark, q, b)
    ks.total_q += dq
    ks.total_b += db
    if dq > 0:
        ks.last_seen = ts

    minute = ts - (ts % SLICE)
    cov = ust.cov_mins.setdefault(minute, [0, 0])
    if ust.last_cov_ts != ts:
        cov[0] += 1
        ust.last_cov_ts = ts
    cov[1] |= gap

    if dq > 0 or db > 0:
        mb = ks.mins.setdefault(minute, [0, 0])
        mb[0] += dq
        mb[1] += db
    return True


def cmd_user_ingest(path):
    lock_fd = _user_lock_open(path)
    try:
        ust = user_load(path)
        changed = False
        max_ts = 0
        for line in sys.stdin:
            parts = line.split()
            if len(parts) < 5:
                continue
            ts = _int(parts[0], -1)
            mark = parts[1]
            key = parts[2]
            q = _int(parts[3], -1)
            b = _int(parts[4], 0)
            if ts <= 0 or q < 0:
                continue
            if apply_user_sample(ust, ts, mark, key, q, max(0, b)):
                changed = True
                if ts > max_ts:
                    max_ts = ts
        if changed:
            if max_ts > 0:
                user_rollup(ust, max_ts)
            user_save(path, ust)
    finally:
        os.close(lock_fd)
    return 0


def _covered_hours_set(ust, now):
    cov = set(ust.cov_hours)
    for m_ts in ust.cov_mins:
        if m_ts <= now:
            cov.add(m_ts - (m_ts % 3600))
    return cov


def _user_key_metrics(ust, ks, now, _cov_hours=None):
    cut_1h = now - 3600
    cut_7d = now - 7 * 86400
    cur_hour = now - (now % 3600)
    start_24h = cur_hour - 23 * 3600
    end_24h = start_24h + 24 * 3600

    q_1h = b_1h = 0
    q_7d = b_7d = 0
    min_by_hour = {}

    for ts, (dq, db) in ks.mins.items():
        if ts > now:
            continue
        if ts >= cut_1h:
            q_1h += dq
            b_1h += db
        if ts >= cut_7d:
            q_7d += dq
            b_7d += db
        if start_24h <= ts < end_24h:
            h_slot = ts - (ts % 3600)
            mb = min_by_hour.get(h_slot)
            if mb is None:
                min_by_hour[h_slot] = [dq, db]
            else:
                mb[0] += dq
                mb[1] += db

    for ts, (dq, db) in ks.hours.items():
        if ts > now:
            continue
        if ts >= cut_1h:
            q_1h += dq
            b_1h += db
        if ts + 3600 > cut_7d:
            q_7d += dq
            b_7d += db

    cov_hours = _covered_hours_set(ust, now) if _cov_hours is None else _cov_hours

    # Compute 24h totals from the exact same 24 hourly slots as series_24h so
    # queries_24h == sum(series_24h) with zero 1-hour boundary skew.
    q_24h = b_24h = 0
    series_24h = []
    covered_flags = []
    for i in range(24):
        slot_h = start_24h + i * 3600
        hq, hb = ks.hours.get(slot_h, (0, 0))
        mb = min_by_hour.get(slot_h)
        slot_q = hq + (mb[0] if mb is not None else 0)
        slot_b = hb + (mb[1] if mb is not None else 0)
        q_24h += slot_q
        b_24h += slot_b
        series_24h.append(slot_q)
        covered_flags.append(slot_h in cov_hours)

    top = max(series_24h) if series_24h else 0
    chars = []
    for val, cov in zip(series_24h, covered_flags):
        if not cov and val == 0:
            chars.append(GAP_CHAR)
        elif val == 0 or top == 0:
            chars.append(BARS[0])
        else:
            chars.append(BARS[max(1, int(math.ceil(val * 7.0 / top)))])
    spark_24h = "".join(chars)

    return {
        "queries_1h": q_1h,
        "queries_24h": q_24h,
        "queries_7d": q_7d,
        "queries_total": ks.total_q,
        "blocked_1h": b_1h,
        "blocked_24h": b_24h,
        "blocked_7d": b_7d,
        "blocked_total": ks.total_b,
        "last_seen": ks.last_seen,
        "series_24h": series_24h,
        "spark_24h": spark_24h,
    }


def _ordered_user_keys(keys):
    special = [k for k in ("_global", "_admin", "_dot") if k in keys]
    regular = sorted(k for k in keys if k not in ("_global", "_admin", "_dot"))
    return special + regular


def cmd_user_report(path, fmt, now):
    ust = user_load(path)
    ordered = _ordered_user_keys(ust.keys)
    cov_hours = _covered_hours_set(ust, now)
    if fmt == "tsv":
        for key in ordered:
            m = _user_key_metrics(ust, ust.keys[key], now, _cov_hours=cov_hours)
            series_str = ",".join(str(v) for v in m["series_24h"])
            print("%s\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%d\t%s\t%s" % (
                key,
                m["queries_1h"], m["queries_24h"], m["queries_7d"], m["queries_total"],
                m["blocked_1h"], m["blocked_24h"], m["blocked_7d"], m["blocked_total"],
                m["last_seen"], series_str, m["spark_24h"],
            ))
        return 0

    report = {}
    for key in ordered:
        report[key] = _user_key_metrics(ust, ust.keys[key], now, _cov_hours=cov_hours)
    print(json.dumps(report, ensure_ascii=False))
    return 0


def cmd_user_purge(path, key):
    if not key or not os.path.exists(path):
        return 0
    lock_fd = _user_lock_open(path)
    try:
        ust = user_load(path)
        if key in ust.keys:
            del ust.keys[key]
            user_save(path, ust)
    finally:
        os.close(lock_fd)
    return 0


def main(argv):
    if len(argv) < 3:
        print(
            "usage: stats.py ingest|report|window|spark|user-ingest|user-report|user-purge <file> …",
            file=sys.stderr,
        )
        return 2
    cmd, path = argv[1], argv[2]
    rest = argv[3:]
    now = int(time.time())
    if "--now" in rest:
        i = rest.index("--now")
        v = rest[i + 1] if i + 1 < len(rest) else ""
        if v.strip():
            now = _int(v, now)
        del rest[i:i + 2]
    if cmd == "ingest":
        return cmd_ingest(path)
    if cmd == "report":
        return cmd_report(path, now)
    if cmd == "window":
        if not rest:
            return 2
        return cmd_window(path, rest[0], now)
    if cmd == "spark":
        if not rest:
            return 2
        n = _int(rest[0], 30)
        k = _int(rest[1], 1) if len(rest) > 1 else 1
        st = load(path)
        chars, _peak = sparkline(st, max(1, n), max(1, k), now)
        if chars == "-":
            return 1
        print(chars)
        return 0
    if cmd == "user-ingest":
        return cmd_user_ingest(path)
    if cmd == "user-report":
        fmt = "json"
        if "--tsv" in rest:
            fmt = "tsv"
        elif "--json" in rest:
            fmt = "json"
        return cmd_user_report(path, fmt, now)
    if cmd == "user-purge":
        if not rest:
            return 2
        return cmd_user_purge(path, rest[0])
    print("stats.py: unknown subcommand %r" % cmd, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
