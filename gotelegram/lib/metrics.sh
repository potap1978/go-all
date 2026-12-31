#!/usr/bin/env bash
# lib/metrics.sh — качество работы goTelegram: потери server→сеть Telegram по окнам
# (1м/5м/1ч/1д), «идёт ли трафик», статус WARP-вотчдога. Активный сэмплер (TCP-коннекты
# к дата-центрам Telegram) — работает и с WARP, и без, чтобы можно было решить, включать ли WARP.

MET_LOSS_LOG="${MET_LOSS_LOG:-/var/log/gotelegram-loss.log}"
MET_LOSS_MAX=$((6*1024*1024))            # ~6 МБ (>1 суток при 30с)
MET_TIMER="${MET_TIMER:-gotelegram-metrics}"
# Подсети дата-центров Telegram (как в WARP-модуле)
MET_TG_SUBNETS="91.108.4.0/22 91.108.8.0/22 91.108.12.0/22 91.108.16.0/22 91.108.20.0/22 91.108.56.0/22 91.105.192.0/23 149.154.160.0/20 185.76.151.0/24"
# Резервные цели: используются, только если карты ДЦ ещё нет (первые минуты
# после установки, пока telemt не забрал proxy-config у Telegram).
MET_TG_PROBES="${MET_TG_PROBES:-149.154.167.51 91.108.56.107}"
# Карта «ДЦ-группа → middle-proxy эндпоинт», которую telemt сам регулярно
# забирает у Telegram. Единственный достоверный источник: адреса в ней — те же,
# которыми ходит сам прокси. Захардкоженная пара выше мерила КЛИЕНТСКИЕ адреса
# ДЦ на :443 — канал, которым сервер не пользуется вообще.
MET_TG_MAP="${MET_TG_MAP:-/var/lib/telemt/cache/proxy-config-v4.txt}"
MET_PROBE_TIMEOUT="${MET_PROBE_TIMEOUT:-3}"   # сек на один коннект
MET_PROBE_PER_GROUP="${MET_PROBE_PER_GROUP:-3}"  # сколько эндпоинтов щупать в группе
MET_PROBE_CONCURRENCY="${MET_PROBE_CONCURRENCY:-12}"  # max concurrent sockets inside the single python3 process
# Объём трафика через Cloudflare = счётчики WARP-интерфейса (rx+tx) по дельте за тик.
MET_CF_IFACE="${MET_CF_IFACE:-gtwarp}"
MET_CF_LOG="${MET_CF_LOG:-/var/log/gotelegram-cf.log}"
MET_CF_SNAP="${MET_CF_SNAP:-/run/gotelegram-cf.snap}"
MET_CF_MAX=$((6*1024*1024))

_met_dir() { echo "${GOTELEGRAM_DIR:-/opt/gotelegram}"; }

# Логи метрик создаём под umask 077 (по умолчанию было бы 644 в /var/log).
_met_log_ensure() {
    local f
    for f in "$@"; do
        [ -n "$f" ] || continue
        if [ -L "$f" ]; then
            rm -f "$f" 2>/dev/null || continue
        fi
        if [ ! -e "$f" ]; then
            ( umask 077; : > "$f" ) 2>/dev/null || true
            chmod 600 "$f" 2>/dev/null || true
        fi
    done
}

# Return "<size_bytes> <octal_mode>" in a single stat call (GNU and BSD/macOS).
_met_stat_size_mode() {
    local f="$1" out=""
    [ -f "$f" ] && [ ! -L "$f" ] || { echo "0 600"; return 0; }
    out=$(stat -c '%s %a' "$f" 2>/dev/null || stat -f '%z %Lp' "$f" 2>/dev/null || echo "0 600")
    printf '%s\n' "$out"
}

# Emit "<group> <ip> <port>" lines from Telegram proxy-config (IPv4 and [IPv6], strict validation, no head SIGPIPE).
_met_map_endpoints() {
    [ -s "$MET_TG_MAP" ] || return 1
    awk '
        /^[[:space:]]*proxy_for[[:space:]]/ {
            g = $2; ep = $3
            sub(/;.*$/, "", ep)
            if (g !~ /^-?[0-9]+$/) next
            ip = ""; port = ""
            if (ep ~ /^\[[0-9A-Fa-f:.]+\]:[0-9]+$/) {
                sub(/^\[/, "", ep)
                split(ep, a, /\]:/)
                ip = a[1]; port = a[2]
            } else if (ep ~ /^[0-9.]+:[0-9]+$/) {
                split(ep, a, ":")
                ip = a[1]; port = a[2]
            }
            if (ip != "" && port ~ /^[0-9]+$/ && port + 0 >= 1 && port + 0 <= 65535) {
                print g, ip, port
                if (++n >= 200) exit
            }
        }
    ' "$MET_TG_MAP" 2>/dev/null
}

# ДЦ-группы, к которым прокси прямо сейчас реально подключён. Смысл: незачем
# записывать в «потери» Сингапур, если ни один наш клиент туда не ходит — метрика
# должна отвечать на вопрос «плохо ли МОИМ пользователям», а не «как дела у Telegram».
_met_live_groups() {
    local ss_out eps="${1:-}"
    # Note: with state filter, ss omits the State column; take the last field in both formats.
    ss_out=$(ss -tnH state established 2>/dev/null) || true
    [ -n "$ss_out" ] || return 1
    if [ -z "$eps" ]; then
        eps=$(_met_map_endpoints) || return 1
    fi
    [ -n "$eps" ] || return 1
    awk -v S="$ss_out" '
        BEGIN {
            n = split(S, lines, "\n")
            for (i = 1; i <= n; i++) {
                m = split(lines[i], f, /[[:space:]]+/)
                peer = f[m]
                if (peer == "") continue
                sub(/:[0-9]+$/, "", peer)
                gsub(/^\[|\]$/, "", peer)
                sub(/^::ffff:/, "", peer)
                if (peer != "") live[peer] = 1
            }
        }
        ($2 in live) && !seen[$1]++ { print $1 }
    ' <<< "$eps"
}

# Реальная проба узла (отправка байтов + ожидание ответа/EOF): голый TCP-connect
# через Cloudflare WARP всегда возвращает ~7 мс даже для мёртвых адресов.
_met_endpoint_responds() {
    local ip="$1" port="$2" t="${3:-3}"
    if type _warp_endpoint_responds >/dev/null 2>&1; then
        _warp_endpoint_responds "$ip" "$port" "$t"
        return $?
    fi
    if command -v python3 >/dev/null 2>&1; then
        python3 - "$ip" "$port" "$t" 2>/dev/null <<'PY'
import socket, sys, time
ip, port, timeout_s = sys.argv[1], int(sys.argv[2]), max(0.2, float(sys.argv[3]))
af = socket.AF_INET6 if ":" in ip else socket.AF_INET
deadline = time.monotonic() + timeout_s
s = socket.socket(af, socket.SOCK_STREAM)
try:
    s.settimeout(timeout_s)
    s.connect((ip, port))
    rem = deadline - time.monotonic()
    if rem <= 0:
        sys.exit(1)
    s.settimeout(rem)
    s.sendall(b"\xef" * 8)
    rem = deadline - time.monotonic()
    if rem <= 0:
        sys.exit(1)
    s.settimeout(rem)
    s.recv(1)
    sys.exit(0)
except OSError:
    sys.exit(1)
finally:
    try:
        s.close()
    except OSError:
        pass
PY
        return $?
    fi
    timeout "$t" "${BASH:-bash}" -c 'ip="$1"; port="$2"; exec 3<>/dev/tcp/"${ip}"/"${port}" 2>/dev/null || exit 1
        printf "\357\357\357\357\357\357\357\357" >&3 2>/dev/null || exit 1
        head -c 1 <&3 >/dev/null 2>&1' _ "$ip" "$port" 2>/dev/null
}

# Active quality probe: prints "<ok> <total>" with 100 points per probed DC group.
# Runs all probes inside ONE single-threaded python3 asyncio event loop using raw
# non-blocking sockets (loop.sock_connect/sendall/recv — zero getaddrinfo threads,
# zero /tmp directories) bounded by asyncio.Semaphore(MET_PROBE_CONCURRENCY=12),
# keeping PEAK PYTHON = 1, PEAK RUNNING (R) <= 1, and worst-case 36-blackhole time <= 9s.
_met_probe() {
    [ -s "$MET_TG_MAP" ] || { _met_probe_legacy "${1:-2}"; return; }

    if command -v python3 >/dev/null 2>&1; then
        local ss_out="" out="" rc=0
        ss_out=$(ss -tnH state established 2>/dev/null || true)
        out=$(MET_SS_OUT="$ss_out" python3 - "$MET_TG_MAP" "$MET_PROBE_TIMEOUT" "$MET_PROBE_PER_GROUP" "$MET_PROBE_CONCURRENCY" 2>/dev/null <<'PY'
import asyncio, ipaddress, os, re, socket, sys

map_path = sys.argv[1]
try:
    timeout_s = max(0.2, float(sys.argv[2]))
except ValueError:
    timeout_s = 3.0
try:
    per_group = max(1, int(sys.argv[3]))
except ValueError:
    per_group = 3
try:
    concurrency = max(1, min(64, int(sys.argv[4])))
except ValueError:
    concurrency = 12

line_re = re.compile(r"^\s*proxy_for\s+(-?\d+)\s+(?:\[([0-9A-Fa-f:.]+)\]|([0-9.]+)):(\d+);")
entries = []
try:
    with open(map_path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            m = line_re.match(raw)
            if not m:
                continue
            grp = m.group(1)
            ip_s = m.group(2) if m.group(2) is not None else m.group(3)
            try:
                port = int(m.group(4))
                if not (1 <= port <= 65535):
                    continue
                addr = ipaddress.ip_address(ip_s)
            except ValueError:
                continue
            entries.append((grp, addr, port))
            if len(entries) >= 200:
                break
except OSError:
    sys.exit(2)

if not entries:
    sys.exit(2)

live_peers = set()
ss_out = os.environ.get("MET_SS_OUT", "")
if ss_out:
    for raw in ss_out.splitlines():
        parts = raw.split()
        if not parts:
            continue
        peer = parts[-1]
        idx = peer.rfind(":")
        if idx <= 0:
            continue
        host = peer[:idx]
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        if host.lower().startswith("::ffff:"):
            host = host[7:]
        try:
            live_peers.add(ipaddress.ip_address(host))
        except ValueError:
            continue

live_groups = []
live_seen = set()
all_groups = []
all_seen = set()
by_group = {}
for grp, addr, port in entries:
    if grp not in all_seen:
        all_seen.add(grp)
        all_groups.append(grp)
    if addr in live_peers and grp not in live_seen:
        live_seen.add(grp)
        live_groups.append(grp)
    bucket = by_group.setdefault(grp, [])
    if len(bucket) < per_group:
        bucket.append((addr, port))

target_groups = live_groups if live_groups else all_groups
if not target_groups:
    sys.exit(2)

async def probe_endpoint(loop, sem, addr, port):
    async with sem:
        af = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
        s = socket.socket(af, socket.SOCK_STREAM)
        s.setblocking(False)
        async def _io():
            await loop.sock_connect(s, (str(addr), port))
            await loop.sock_sendall(s, b"\xef" * 8)
            await loop.sock_recv(s, 1)
        try:
            await asyncio.wait_for(_io(), timeout=timeout_s)
            return True
        except (OSError, asyncio.TimeoutError):
            return False
        finally:
            try:
                s.close()
            except OSError:
                pass

async def main():
    loop = asyncio.get_running_loop()
    sem = asyncio.Semaphore(concurrency)
    tasks = []
    for grp in target_groups:
        for addr, port in by_group.get(grp, ()):
            tasks.append((grp, asyncio.create_task(probe_endpoint(loop, sem, addr, port))))
    if not tasks:
        return None
    results = await asyncio.gather(*(t for _, t in tasks))
    counts = {}
    for (grp, _), ok_flag in zip(tasks, results):
        tried, okc = counts.get(grp, (0, 0))
        counts[grp] = (tried + 1, okc + (1 if ok_flag else 0))
    total = 0
    ok = 0
    for grp in target_groups:
        tried, okc = counts.get(grp, (0, 0))
        if tried <= 0:
            continue
        total += 100
        ok += (okc * 100) // tried
    if total <= 0:
        return None
    return f"{ok} {total}"

res = asyncio.run(main())
if not res:
    sys.exit(2)
print(res)
PY
) || rc=$?
        if [ "$rc" -eq 0 ] && [[ "$out" =~ ^[0-9]+[[:space:]][0-9]+$ ]]; then
            echo "$out"
            return 0
        fi
        _met_probe_legacy "${1:-2}"
        return
    fi

    # Bounded shell fallback when python3 is absent: strict field validation, <=6 concurrent workers,
    # and EXIT/INT/TERM/HUP cleanup trap inside an isolated subshell so $tmp never leaks on SIGTERM.
    local eps groups per_grp=3 _fb_rc=0
    [[ "$MET_PROBE_PER_GROUP" =~ ^[1-9][0-9]*$ ]] && per_grp="$MET_PROBE_PER_GROUP"
    eps=$(_met_map_endpoints) || { _met_probe_legacy "${1:-2}"; return; }
    [ -n "$eps" ] || { _met_probe_legacy "${1:-2}"; return; }
    groups=$(_met_live_groups "$eps")
    [ -n "$groups" ] || groups=$(awk '!seen[$1]++ {print $1}' <<< "$eps")

    (
        local tmp="" g gg ip port cnt tried okc pct val running=0 max_jobs=6 total=0 ok=0
        local -a pids=()
        _met_fb_cleanup() {
            local p
            for p in ${pids[@]+"${pids[@]}"}; do
                kill "$p" 2>/dev/null || true
            done
            wait ${pids[@]+"${pids[@]}"} 2>/dev/null || true
            pids=()
            [ -n "${tmp:-}" ] && rm -rf "$tmp" 2>/dev/null || true
            tmp=""
        }
        trap '_met_fb_cleanup' EXIT
        trap '_met_fb_cleanup; trap - INT; kill -INT $BASHPID' INT
        trap '_met_fb_cleanup; trap - TERM; kill -TERM $BASHPID' TERM
        trap '_met_fb_cleanup; trap - HUP; kill -HUP $BASHPID' HUP
        tmp=$(mktemp -d 2>/dev/null) || exit 2

        while IFS= read -r g; do
            [[ "$g" =~ ^-?[0-9]+$ ]] || continue
            cnt=0
            while IFS=' ' read -r gg ip port; do
                [ "$gg" = "$g" ] || continue
                [[ "$ip" =~ ^[0-9A-Fa-f:.]+$ ]] || continue
                [[ "$port" =~ ^[0-9]+$ ]] && [ "$port" -ge 1 ] && [ "$port" -le 65535 ] || continue
                cnt=$((cnt+1)); [ "$cnt" -gt "$per_grp" ] && break
                ( _met_endpoint_responds "$ip" "$port" "$MET_PROBE_TIMEOUT" \
                    && printf '1\n' > "$tmp/$g.$cnt" || printf '0\n' > "$tmp/$g.$cnt" ) &
                pids+=("$!")
                running=$((running+1))
                if [ "$running" -ge "$max_jobs" ]; then
                    wait ${pids[@]+"${pids[@]}"} 2>/dev/null || true
                    pids=()
                    running=0
                fi
            done <<< "$eps"
        done <<< "$groups"
        wait ${pids[@]+"${pids[@]}"} 2>/dev/null || true
        pids=()

        while IFS= read -r g; do
            [[ "$g" =~ ^-?[0-9]+$ ]] || continue
            tried=0; okc=0
            for f in "$tmp/$g."*; do
                [ -f "$f" ] || continue
                tried=$((tried+1))
                val=""
                IFS= read -r val < "$f" 2>/dev/null || val=""
                [ "$val" = "1" ] && okc=$((okc+1))
            done
            [ "$tried" -gt 0 ] || continue
            pct=$(( okc * 100 / tried ))
            total=$((total+100)); ok=$((ok+pct))
        done <<< "$groups"
        _met_fb_cleanup
        [ "$total" -gt 0 ] || exit 2
        echo "$ok $total"
    ) || _fb_rc=$?
    [ "$_fb_rc" -eq 0 ] && return 0
    [ "$_fb_rc" -gt 128 ] && return "$_fb_rc"
    _met_probe_legacy "${1:-2}"
}

# Старый способ — только как запасной, пока карты ДЦ ещё нет на диске.
_met_probe_legacy() {
    local n="${1:-2}" ip i ok=0 total=0 port=443
    [[ "$n" =~ ^[1-9][0-9]*$ ]] || n=2
    type _warp_probe_port >/dev/null 2>&1 && port=$(_warp_probe_port)
    if command -v python3 >/dev/null 2>&1; then
        local out=""
        out=$(python3 - "$port" "$n" $MET_TG_PROBES 2>/dev/null <<'PY'
import asyncio, ipaddress, socket, sys

port = int(sys.argv[1])
repeats = max(1, int(sys.argv[2]))
ips = []
for raw in sys.argv[3:]:
    try:
        ips.append(ipaddress.ip_address(raw))
    except ValueError:
        continue

async def probe_one(loop, sem, addr):
    async with sem:
        af = socket.AF_INET6 if addr.version == 6 else socket.AF_INET
        s = socket.socket(af, socket.SOCK_STREAM)
        s.setblocking(False)
        async def _io():
            await loop.sock_connect(s, (str(addr), port))
            await loop.sock_sendall(s, b"\xef" * 8)
            await loop.sock_recv(s, 1)
        try:
            await asyncio.wait_for(_io(), timeout=2.0)
            return 1
        except (OSError, asyncio.TimeoutError):
            return 0
        finally:
            try:
                s.close()
            except OSError:
                pass

async def main():
    loop = asyncio.get_running_loop()
    sem = asyncio.Semaphore(12)
    tasks = [asyncio.create_task(probe_one(loop, sem, addr)) for addr in ips for _ in range(repeats)]
    if not tasks:
        return "0 0"
    res = await asyncio.gather(*tasks)
    return f"{sum(res)} {len(tasks)}"

print(asyncio.run(main()))
PY
) || out=""
        if [[ "$out" =~ ^[0-9]+[[:space:]][0-9]+$ ]]; then
            echo "$out"
            return 0
        fi
    fi
    for ip in $MET_TG_PROBES; do
        for ((i=1; i<=n; i++)); do
            total=$((total+1))
            _met_endpoint_responds "$ip" "$port" 2 && ok=$((ok+1))
        done
    done
    echo "$ok $total"
}

# суммарные байты (rx+tx) WARP-интерфейса; пусто если интерфейса нет (WARP выкл)
_met_cf_bytes() {
    [ -d "/sys/class/net/$MET_CF_IFACE" ] || return 1
    local rx=0 tx=0
    IFS= read -r rx < "/sys/class/net/$MET_CF_IFACE/statistics/rx_bytes" 2>/dev/null || rx=0
    IFS= read -r tx < "/sys/class/net/$MET_CF_IFACE/statistics/tx_bytes" 2>/dev/null || tx=0
    [[ "$rx" =~ ^[0-9]+$ ]] || rx=0
    [[ "$tx" =~ ^[0-9]+$ ]] || tx=0
    echo $((rx+tx))
}
# записать дельту байтов через CF за интервал (обрабатывает сброс счётчика при пересоздании iface)
_met_cf_sample() {
    if [ ! -d "/sys/class/net/$MET_CF_IFACE" ]; then
        [ -e "$MET_CF_SNAP" ] && rm -f "$MET_CF_SNAP" 2>/dev/null
        return 0
    fi
    local rx=0 tx=0 cur prev="" delta now="" sz=0 mode="600"
    IFS= read -r rx < "/sys/class/net/$MET_CF_IFACE/statistics/rx_bytes" 2>/dev/null || rx=0
    IFS= read -r tx < "/sys/class/net/$MET_CF_IFACE/statistics/tx_bytes" 2>/dev/null || tx=0
    [[ "$rx" =~ ^[0-9]+$ ]] || rx=0
    [[ "$tx" =~ ^[0-9]+$ ]] || tx=0
    cur=$((rx+tx))
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
    [ -r "$MET_CF_SNAP" ] && { IFS= read -r prev < "$MET_CF_SNAP" 2>/dev/null || prev=""; }
    printf '%s\n' "$cur" > "$MET_CF_SNAP" 2>/dev/null
    [[ "$prev" =~ ^[0-9]+$ ]] || return 0
    if [ "$cur" -ge "$prev" ] 2>/dev/null; then delta=$((cur-prev)); else delta="$cur"; fi
    _met_log_ensure "$MET_CF_LOG"
    printf '%s %s\n' "$now" "$delta" >> "$MET_CF_LOG" 2>/dev/null
    read -r sz mode <<< "$(_met_stat_size_mode "$MET_CF_LOG")"
    [ "$mode" != "600" ] && chmod 600 "$MET_CF_LOG" 2>/dev/null || true
    if [ "$sz" -gt "$MET_CF_MAX" ] 2>/dev/null; then
        ( umask 077; tail -c $((MET_CF_MAX/2)) "$MET_CF_LOG" | tail -n +2 > "$MET_CF_LOG.tmp" ) 2>/dev/null \
            && mv -f "$MET_CF_LOG.tmp" "$MET_CF_LOG" && chmod 600 "$MET_CF_LOG" 2>/dev/null
    fi
}
# Все 4 окна CF-трафика (1м 5м 1ч 1д) за один проход awk
_met_cf_all_windows() {
    if [ ! -f "$MET_CF_LOG" ]; then
        echo "0Б 0Б 0Б 0Б"
        return 0
    fi
    local now=""
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
    awk -v now="$now" '
        function hum(b) {
            if (b >= 1073741824) return sprintf("%.1fГБ", b / 1073741824)
            if (b >= 1048576)    return sprintf("%.1fМБ", b / 1048576)
            if (b >= 1024)       return sprintf("%.0fКБ", b / 1024)
            return sprintf("%dБ", b + 0)
        }
        $1 ~ /^[0-9]+$/ {
            ts = $1 + 0; v = $2 + 0
            if (ts >= now - 86400) s4 += v
            if (ts >= now - 3600)  s3 += v
            if (ts >= now - 300)   s2 += v
            if (ts >= now - 60)    s1 += v
        }
        END {
            printf "%s %s %s %s\n", hum(s1), hum(s2), hum(s3), hum(s4)
        }
    ' "$MET_CF_LOG" 2>/dev/null || echo "0Б 0Б 0Б 0Б"
}
# байты через CF за окно (сек) → человекочитаемо
metrics_cf_window() {
    local win="$1" now cutoff b
    now=$(date +%s); cutoff=$((now-win))
    if [ -f "$MET_CF_LOG" ]; then b=$(awk -v c="$cutoff" '$1>=c{s+=$2} END{printf "%d",s+0}' "$MET_CF_LOG" 2>/dev/null); else b=0; fi
    _met_bytes_human "${b:-0}"
}
_met_bytes_human() {
    local b="${1:-0}"
    if [ "$b" -ge 1073741824 ] 2>/dev/null; then awk -v b="$b" 'BEGIN{printf "%.1fГБ",b/1073741824}'
    elif [ "$b" -ge 1048576 ] 2>/dev/null; then awk -v b="$b" 'BEGIN{printf "%.1fМБ",b/1048576}'
    elif [ "$b" -ge 1024 ] 2>/dev/null; then awk -v b="$b" 'BEGIN{printf "%.0fКБ",b/1024}'
    else printf '%sБ' "${b:-0}"; fi
}

# Один тик сэмплера (для systemd-таймера): проба + запись "epoch total ok" + кап лога.
metrics_sample_tick() {
    local now="" r ok total
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
    r=$(_met_probe 2); ok=${r% *}; total=${r#* }
    _met_log_ensure "$MET_LOSS_LOG"
    printf '%s %s %s\n' "$now" "$total" "$ok" >> "$MET_LOSS_LOG" 2>/dev/null
    _met_log_cap
    _met_cf_sample
}

_met_log_cap() {
    [ -f "$MET_LOSS_LOG" ] || return 0
    local sz=0 mode="600"
    read -r sz mode <<< "$(_met_stat_size_mode "$MET_LOSS_LOG")"
    [ "$mode" != "600" ] && chmod 600 "$MET_LOSS_LOG" 2>/dev/null || true
    if [ "$sz" -gt "$MET_LOSS_MAX" ] 2>/dev/null; then
        ( umask 077; tail -c $((MET_LOSS_MAX/2)) "$MET_LOSS_LOG" | tail -n +2 > "$MET_LOSS_LOG.tmp" ) 2>/dev/null \
            && mv -f "$MET_LOSS_LOG.tmp" "$MET_LOSS_LOG" && chmod 600 "$MET_LOSS_LOG" 2>/dev/null
    fi
}

# Все 4 окна потерь (1м 5м 1ч 1д) + максимум за один проход awk
_met_loss_all_windows() {
    [ -f "$MET_LOSS_LOG" ] || { echo "- - - - 0"; return 0; }
    local now=""
    printf -v now '%(%s)T' -1 2>/dev/null || now=""
    [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
    awk -v now="$now" '
        $1 ~ /^[0-9]+$/ && $2+0 > 0 {
            ts = $1 + 0; t = $2 + 0; o = $3 + 0
            if (ts >= now - 86400) { t4 += t; o4 += o }
            if (ts >= now - 3600)  { t3 += t; o3 += o }
            if (ts >= now - 300)   { t2 += t; o2 += o }
            if (ts >= now - 60)    { t1 += t; o1 += o }
        }
        END {
            mx = 0
            w1 = (t1 > 0) ? int((t1 - o1) * 100 / t1) : "-"
            w2 = (t2 > 0) ? int((t2 - o2) * 100 / t2) : "-"
            w3 = (t3 > 0) ? int((t3 - o3) * 100 / t3) : "-"
            w4 = (t4 > 0) ? int((t4 - o4) * 100 / t4) : "-"
            if (w1 != "-" && w1 > mx) mx = w1
            if (w2 != "-" && w2 > mx) mx = w2
            if (w3 != "-" && w3 > mx) mx = w3
            if (w4 != "-" && w4 > mx) mx = w4
            printf "%s %s %s %s %d\n", w1, w2, w3, w4, mx
        }
    ' "$MET_LOSS_LOG" 2>/dev/null || echo "- - - - 0"
}

# Потери % за окно (сек). echo целое % или "-" если нет данных.
metrics_loss_window() {
    local win="$1" now cutoff
    now=$(date +%s); cutoff=$((now-win))
    [ -f "$MET_LOSS_LOG" ] || { echo "-"; return; }
    awk -v c="$cutoff" '$1>=c && $2>0 {t+=$2; o+=$3} END{ if(t>0) printf "%d",(t-o)*100/t; else printf "-" }' "$MET_LOSS_LOG" 2>/dev/null
}

# Число установленных соединений телемт→дата-центры Telegram (апстрим-трафик).
metrics_tg_established() {
    local net f="" c=0
    for net in $MET_TG_SUBNETS; do f="${f:+$f or }dst $net"; done
    c=$(ss -tnH state established "( $f )" 2>/dev/null | wc -l)
    echo "${c:-0}"
}

# Идёт ли трафик: есть апстрим к Telegram ИЛИ клиенты на :443. echo 1/0.
metrics_traffic_active() {
    local up cl port
    up=$(metrics_tg_established)
    port=$(config_get port 2>/dev/null || echo 443)
    cl=$(ss -tnH state established "( sport = :$port )" 2>/dev/null | wc -l)
    { [ "${up:-0}" -gt 0 ] 2>/dev/null || [ "${cl:-0}" -gt 0 ] 2>/dev/null; } && echo 1 || echo 0
}

# Максимальные потери по всем окнам (для порога 10%). echo целое (0 если нет данных).
metrics_loss_max() {
    local _w1 _w5 _wh _wd max
    read -r _w1 _w5 _wh _wd max <<< "$(_met_loss_all_windows)"
    echo "${max:-0}"
}

# Статус WARP-вотчдога: "on|off|none" + возраст последней проверки (сек) через ':'.
# echo "state:age_sec"  (age = -1 если неизвестно)
warp_watch_status() {
    local st="none" age="-1" ts now=""
    if [ -f /etc/systemd/system/gotelegram-warp-watch.timer ] \
       || [ -f /lib/systemd/system/gotelegram-warp-watch.timer ] \
       || systemctl list-unit-files gotelegram-warp-watch.timer --no-legend 2>/dev/null | awk '/^gotelegram-warp-watch[.]timer([[:space:]]|$)/{f=1} END{exit !f}'; then
        if systemctl is-active --quiet gotelegram-warp-watch.timer 2>/dev/null; then st="on"; else st="off"; fi
        # последняя проверка: mtime fail-файла нет → берём последний запуск сервиса
        ts=$(systemctl show gotelegram-warp-watch.service -p ExecMainExitTimestamp --value 2>/dev/null)
        [ -z "$ts" ] && ts=$(systemctl show gotelegram-warp-watch.service -p ActiveEnterTimestamp --value 2>/dev/null)
        if [ -n "$ts" ] && [ "$ts" != "n/a" ]; then
            local ep; ep=$(date -d "$ts" +%s 2>/dev/null)
            if [ -n "$ep" ]; then
                printf -v now '%(%s)T' -1 2>/dev/null || now=""
                [[ "$now" =~ ^[0-9]+$ ]] || now=$(date +%s)
                age=$(( now - ep ))
            fi
        fi
    fi
    echo "${st}:${age}"
}

# ── systemd timer for quality sampler (30s + RandomizedDelaySec=5 against LOAD_FREQ resonance) ──
metrics_install_timer() {
    local gd sdir
    gd="$(_met_dir)"
    sdir="${MET_SYSTEMD_DIR:-/etc/systemd/system}"
    [ -f "$MET_LOSS_LOG" ] && [ ! -L "$MET_LOSS_LOG" ] && chmod 600 "$MET_LOSS_LOG" 2>/dev/null || true
    [ -f "$MET_CF_LOG" ] && [ ! -L "$MET_CF_LOG" ] && chmod 600 "$MET_CF_LOG" 2>/dev/null || true
    command -v systemctl >/dev/null 2>&1 || return 0
    mkdir -p "$sdir" 2>/dev/null || true
    cat > "${sdir}/${MET_TIMER}.service" <<EOF
[Unit]
Description=goTelegram quality sampler (loss to Telegram)
[Service]
Type=oneshot
Nice=19
IOSchedulingClass=best-effort
IOSchedulingPriority=7
ExecStart=/bin/bash -c 'source "${gd}/lib/metrics.sh" && metrics_sample_tick'
EOF
    cat > "${sdir}/${MET_TIMER}.timer" <<EOF
[Unit]
Description=goTelegram quality sampler каждые 30с
[Timer]
OnBootSec=30
OnUnitActiveSec=30
AccuracySec=1s
RandomizedDelaySec=5
[Install]
WantedBy=timers.target
EOF
    systemctl daemon-reload 2>/dev/null || true
    systemctl enable --now "${MET_TIMER}.timer" >/dev/null 2>&1 || true
    systemctl restart "${MET_TIMER}.timer" >/dev/null 2>&1 || true
}
metrics_remove_timer() {
    local sdir="${MET_SYSTEMD_DIR:-/etc/systemd/system}"
    systemctl disable --now "${MET_TIMER}.timer" >/dev/null 2>&1 || true
    systemctl stop "${MET_TIMER}.service" >/dev/null 2>&1 || true
    rm -f "${sdir}/${MET_TIMER}.timer" "${sdir}/${MET_TIMER}.service" 2>/dev/null
    systemctl daemon-reload 2>/dev/null || true
    systemctl reset-failed "${MET_TIMER}.timer" "${MET_TIMER}.service" >/dev/null 2>&1 || true
}

# JSON качества (для бота/вебки при желании)
metrics_quality_json() {
    local w1 w5 wh wd tr wm ws c1 c5 ch cd
    read -r w1 w5 wh wd wm <<< "$(_met_loss_all_windows)"
    read -r c1 c5 ch cd <<< "$(_met_cf_all_windows)"
    tr=$(metrics_traffic_active); ws=$(warp_watch_status)
    printf '{"status":"ok","traffic":%s,"loss_1m":"%s","loss_5m":"%s","loss_1h":"%s","loss_1d":"%s","loss_max":%s,"watchdog":"%s","cf_1m":"%s","cf_5m":"%s","cf_1h":"%s","cf_1d":"%s"}\n' \
        "$tr" "$w1" "$w5" "$wh" "$wd" "${wm:-0}" "$ws" "$c1" "$c5" "$ch" "$cd"
}

# ── рендер блока «Качество» для главного меню (цвета из common.sh) ────────────
_met_color() {
    local v="$1"
    [ "$v" = "-" ] && { printf '%s—%s' "${DIM}" "${NC}"; return; }
    local c="${GREEN}"; [ "$v" -ge 5 ] 2>/dev/null && c="${YELLOW}"; [ "$v" -ge 10 ] 2>/dev/null && c="${RED}"
    printf '%s%s%%%s' "$c" "$v" "${NC}"
}
metrics_menu_block() {
    local w1 w5 wh wd tr wm ws wstate wage warp_on c1 c5 ch cd
    read -r w1 w5 wh wd wm <<< "$(_met_loss_all_windows)"
    tr=$(metrics_traffic_active)
    ws=$(warp_watch_status); wstate="${ws%:*}"; wage="${ws#*:}"
    warp_on="off"; [ "$(config_get warp_egress 2>/dev/null)" = "on" ] && warp_on="on"
    echo -e "  ${WHITE}$(t q_loss)${NC}  1м $(_met_color "$w1") · 5м $(_met_color "$w5") · 1ч $(_met_color "$wh") · 1д $(_met_color "$wd")"
    local trs wps wds
    [ "$tr" = "1" ] && trs="${GREEN}● $(t q_traffic_on)${NC}" || trs="${YELLOW}○ $(t q_traffic_off)${NC}"
    [ "$warp_on" = "on" ] && wps="${GREEN}$(t q_warp_on)${NC}" || wps="${DIM}$(t q_warp_off)${NC}"
    case "$wstate" in
        on)  if [ "$wage" -ge 0 ] 2>/dev/null; then wds="${GREEN}● $(t q_wd_on)${NC} ${DIM}($(tf q_wd_ago "$wage"))${NC}"; else wds="${GREEN}● $(t q_wd_on)${NC}"; fi ;;
        off) wds="${YELLOW}○ $(t q_wd_off)${NC}" ;;
        *)   wds="${DIM}$(t q_wd_none)${NC}" ;;
    esac
    echo -e "  $(t q_traffic): ${trs} · WARP: ${wps} · $(t q_watchdog): ${wds}"
    if [ "$warp_on" = "on" ]; then
        read -r c1 c5 ch cd <<< "$(_met_cf_all_windows)"
        echo -e "  ${WHITE}$(t q_cf_traffic)${NC} 1м ${c1} · 5м ${c5} · 1ч ${ch} · 1д ${cd}"
    fi
    if [ "$wm" != "-" ] && [ "$wm" -ge 10 ] 2>/dev/null; then
        if [ "$warp_on" = "on" ]; then
            echo -e "  ${YELLOW}⚠ $(tf q_hint_high_on "$wm")${NC}"
        else
            # Совет про WARP больше не прячем при middle-proxy: запрета по конфигу нет,
            # включение решается замером порта ME. Где он проходит — WARP реально поможет,
            # где нет — включение само откатится и объяснит причину.
            echo -e "  ${YELLOW}⚠ $(tf q_hint_high_off "$wm")${NC}"
        fi
    fi
}

# ── оффер WARP при первой установке (объясняет зачем) ────────────────────────
offer_warp_setup() {
    type warp_egress_enable >/dev/null 2>&1 || return 0
    local ch k
    echo ""
    echo -e "  ${BOLD}${WHITE}$(t warp_offer_title)${NC}"
    echo -e "  ${DIM}$(t warp_offer_desc1)${NC}"
    echo -e "  ${DIM}$(t warp_offer_desc2)${NC}"
    echo -e "  ${CYAN}1${NC}) $(t warp_offer_free)"
    echo -e "  ${CYAN}2${NC}) $(t warp_offer_key)"
    echo -e "  ${CYAN}0${NC}) $(t warp_offer_skip)"
    echo -ne "  ${WHITE}$(t choose): ${NC}"
    if ! read -r ch; then
        echo "" >&2
        log_dim "$(t warp_offer_later)"
        return 1
    fi
    case "$ch" in
        1) warp_egress_enable "" || true ;;
        2) echo -ne "  $(t warp_ask_key)"
           if ! read -r k; then
               echo "" >&2
               log_dim "$(t warp_offer_later)"
               return 1
           fi
           if [ -z "$k" ]; then log_warning "$(t warp_key_empty)"
           elif ! _warp_valid_key "$k"; then log_error "$(t warp_key_badfmt)"
           else warp_egress_enable "$k" || true; fi ;;
        *) log_dim "$(t warp_offer_later)" ;;
    esac
}
