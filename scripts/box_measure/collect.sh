#!/usr/bin/env bash
# Earnie-Box measurement collector: write load, RAM, performance on the Pi.
#
# Runs on the Pi as root, samples every --interval seconds for --hours, then writes one
# directory per stage. Evaluate on any machine with:
#   python -m scripts.box_measure_report <dir> [<dir> ...]
#
# Usage (detached, survives SSH logout):
#   sudo systemd-run --unit=box-measure-C /opt/earnie-box/box_measure/collect.sh \
#     --stage C --hours 24 --earnie-runtime /opt/earnie-box/earnie_env/runtime \
#     --out /opt/earnie-box/measurements
#   journalctl -u box-measure-C -f        # progress
#   sudo systemctl stop box-measure-C     # stop early; the collected data is kept
#
# While running, data is buffered in RAM (/run) so the collector does not add to the SD
# card writes it measures; it is moved to --out at the end. A power loss during the run
# loses the buffer. --no-ram-buffer writes to --out directly (measurement then includes
# the collector's own small writes).
#
# Optional tools (installed: apt install sysstat fatrace): pidstat (writes per process),
# fatrace (writes per file). Missing tools are listed in meta.json, not silently skipped.

set -u
export LC_ALL=C

STAGE=""
HOURS=24
INTERVAL=60
EARNIE_RUNTIME=""
OUT_DIR="./box-measure"
FATRACE_MINUTES=0
EDGE_CHANNEL=""
EDGE_AUTH=""
EDGE_URL="http://127.0.0.1:8084"
RAM_BUFFER=1

usage() {
    cat <<'EOF'
collect.sh --stage NAME [options]
  --stage NAME            stage label, e.g. A, B, C, D (required)
  --hours H               duration in hours (default 24)
  --interval S            sample interval in seconds (default 60)
  --earnie-runtime DIR    Earnie runtime dir on the host (e.g. /opt/earnie-box/earnie_env/runtime);
                          omit for stages without Earnie (A, B)
  --out DIR               where the stage directory is written (default ./box-measure)
  --fatrace-minutes N     record file writes for the first N minutes (default 0 = off)
  --edge-channel CH       OpenEMS channel with the Edge cycle time, e.g. _cycle/MeasuredCycleTime
                          (check the name in Felix first); needs --edge-auth
  --edge-auth USER:PASS   Basic auth for the Edge REST API
  --edge-url URL          Edge REST base URL (default http://127.0.0.1:8084)
  --no-ram-buffer         write to --out directly instead of buffering in /run
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --stage) STAGE="$2"; shift 2 ;;
        --hours) HOURS="$2"; shift 2 ;;
        --interval) INTERVAL="$2"; shift 2 ;;
        --earnie-runtime) EARNIE_RUNTIME="$2"; shift 2 ;;
        --out) OUT_DIR="$2"; shift 2 ;;
        --fatrace-minutes) FATRACE_MINUTES="$2"; shift 2 ;;
        --edge-channel) EDGE_CHANNEL="$2"; shift 2 ;;
        --edge-auth) EDGE_AUTH="$2"; shift 2 ;;
        --edge-url) EDGE_URL="$2"; shift 2 ;;
        --no-ram-buffer) RAM_BUFFER=0; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    esac
done

die() { echo "collect.sh: $*" >&2; exit 2; }

[ -n "$STAGE" ] || die "--stage is required"
case "$STAGE" in *[!A-Za-z0-9_-]*) die "--stage may only contain letters, digits, - and _" ;; esac
[ "$(id -u)" -eq 0 ] || die "run as root (per-process I/O and fatrace need it)"
case "$HOURS" in ''|*[!0-9.]*) die "--hours must be a number" ;; esac
case "$INTERVAL" in ''|*[!0-9]*) die "--interval must be whole seconds" ;; esac
if [ -n "$EDGE_CHANNEL" ] && [ -z "$EDGE_AUTH" ]; then die "--edge-channel needs --edge-auth"; fi
if [ -n "$EARNIE_RUNTIME" ] && [ ! -d "$EARNIE_RUNTIME" ]; then die "no such directory: $EARNIE_RUNTIME"; fi

ROOT_SRC="$(findmnt -no SOURCE /)"
PARTITION="$(basename "$ROOT_SRC")"
DEVICE="$(lsblk -no PKNAME "$ROOT_SRC" 2>/dev/null | head -n1)"
[ -n "$DEVICE" ] || DEVICE="$PARTITION"
DISK_STAT="/sys/block/$DEVICE/stat"
FS_LIFETIME="/sys/fs/ext4/$PARTITION/lifetime_write_kbytes"
[ -r "$DISK_STAT" ] || die "cannot read $DISK_STAT"

START_EPOCH="$(date +%s)"
END_EPOCH=$(( START_EPOCH + $(awk -v h="$HOURS" 'BEGIN { printf "%d", h * 3600 }') ))
RUN_NAME="${STAGE}-$(date -d "@$START_EPOCH" +%Y%m%dT%H%M%S)"
mkdir -p "$OUT_DIR" || die "cannot create $OUT_DIR"
FINAL_DIR="$(cd "$OUT_DIR" && pwd)/$RUN_NAME"
if [ "$RAM_BUFFER" -eq 1 ]; then
    WORK_DIR="/run/box-measure/$RUN_NAME"
else
    WORK_DIR="$FINAL_DIR"
fi
mkdir -p "$WORK_DIR" || die "cannot create $WORK_DIR"

have() { command -v "$1" >/dev/null 2>&1; }

json_str() { printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }

tools_json() {
    local first=1 t
    printf '{'
    for t in docker pidstat fatrace vcgencmd curl; do
        [ $first -eq 1 ] || printf ','
        first=0
        if have "$t"; then printf '"%s":true' "$t"; else printf '"%s":false' "$t"; fi
    done
    printf '}'
}

CYCLES_JSONL=""
CYCLES_START_LINES=0
if [ -n "$EARNIE_RUNTIME" ]; then
    CYCLES_JSONL="$EARNIE_RUNTIME/timing/cycles.jsonl"
    if [ -f "$CYCLES_JSONL" ]; then
        CYCLES_START_LINES="$(wc -l < "$CYCLES_JSONL")"
    fi
fi

write_meta() {
    local end="$1"
    {
        printf '{\n'
        printf '  "stage": %s,\n' "$(json_str "$STAGE")"
        printf '  "hostname": %s,\n' "$(json_str "$(hostname)")"
        printf '  "model": %s,\n' "$(json_str "$(tr -d '\0' < /proc/device-tree/model 2>/dev/null)")"
        printf '  "kernel": %s,\n' "$(json_str "$(uname -r)")"
        printf '  "page_size": %s,\n' "$(getconf PAGESIZE)"
        printf '  "device": %s,\n' "$(json_str "$DEVICE")"
        printf '  "partition": %s,\n' "$(json_str "$PARTITION")"
        printf '  "interval_sec": %s,\n' "$INTERVAL"
        printf '  "start_epoch": %s,\n' "$START_EPOCH"
        printf '  "end_epoch": %s,\n' "$end"
        printf '  "utc_offset": %s,\n' "$(json_str "$(date +%z)")"
        printf '  "earnie_runtime": %s,\n' "$( [ -n "$EARNIE_RUNTIME" ] && json_str "$EARNIE_RUNTIME" || printf 'null')"
        printf '  "edge_channel": %s,\n' "$( [ -n "$EDGE_CHANNEL" ] && json_str "$EDGE_CHANNEL" || printf 'null')"
        printf '  "fatrace_minutes": %s,\n' "$FATRACE_MINUTES"
        printf '  "ram_buffer": %s,\n' "$( [ "$RAM_BUFFER" -eq 1 ] && printf 'true' || printf 'false')"
        printf '  "tools": %s,\n' "$(tools_json)"
        printf '  "containers": ['
        if have docker; then
            docker ps --format '{{.Names}}|{{.Image}}' 2>/dev/null | awk -F'|' 'BEGIN{f=1} {if(!f)printf ","; f=0; gsub(/"/,"",$0); printf "{\"name\":\"%s\",\"image\":\"%s\"}", $1, $2}'
        fi
        printf ']\n'
        printf '}\n'
    } > "$WORK_DIR/meta.json"
}

sample_system() {
    local now="$1" disk fs mem_total mem_avail swap_total swap_free psi_some psi_full temp throttled
    disk="$(awk '{print $1","$3","$5","$7}' "$DISK_STAT")"
    fs=""
    [ -r "$FS_LIFETIME" ] && fs="$(cat "$FS_LIFETIME")"
    mem_total="$(awk '/^MemTotal:/{print $2}' /proc/meminfo)"
    mem_avail="$(awk '/^MemAvailable:/{print $2}' /proc/meminfo)"
    swap_total="$(awk '/^SwapTotal:/{print $2}' /proc/meminfo)"
    swap_free="$(awk '/^SwapFree:/{print $2}' /proc/meminfo)"
    psi_some=""; psi_full=""
    if [ -r /proc/pressure/memory ]; then
        psi_some="$(awk '/^some/{split($2,a,"="); print a[2]}' /proc/pressure/memory)"
        psi_full="$(awk '/^full/{split($2,a,"="); print a[2]}' /proc/pressure/memory)"
    fi
    temp=""; throttled=""
    if have vcgencmd; then
        temp="$(vcgencmd measure_temp 2>/dev/null | sed -n "s/^temp=\([0-9.]*\).*/\1/p")"
        throttled="$(vcgencmd get_throttled 2>/dev/null | sed -n 's/^throttled=//p')"
    fi
    echo "$now,$disk,$fs,$mem_total,$mem_avail,$swap_total,$swap_free,$psi_some,$psi_full,$temp,$throttled" \
        >> "$WORK_DIR/samples.csv"
}

sample_processes() {
    local now="$1" name pattern pid status rss hwm
    for spec in "earnie_main:main\.py" "earnie_ui:run_streamlit" "edge:openems"; do
        name="${spec%%:*}"
        pattern="${spec#*:}"
        for pid in $(pgrep -f "$pattern" 2>/dev/null); do
            [ "$pid" = "$$" ] && continue
            status="/proc/$pid/status"
            [ -r "$status" ] || continue
            rss="$(awk '/^VmRSS:/{print $2}' "$status")"
            hwm="$(awk '/^VmHWM:/{print $2}' "$status")"
            [ -n "$rss" ] || continue
            echo "$now,$name,$pid,$rss,$hwm" >> "$WORK_DIR/proc_mem.csv"
        done
    done
}

sample_docker() {
    local now="$1"
    have docker || return 0
    docker stats --no-stream --format '{{json .}}' 2>/dev/null | while IFS= read -r line; do
        printf '{"epoch":%s,"stats":%s}\n' "$now" "$line"
    done >> "$WORK_DIR/docker_stats.jsonl"
}

sample_edge() {
    local now="$1" value
    [ -n "$EDGE_CHANNEL" ] || return 0
    value="$(curl -s -m 5 -u "$EDGE_AUTH" "$EDGE_URL/rest/channel/$EDGE_CHANNEL" \
        | sed -n 's/.*"value"[[:space:]]*:[[:space:]]*\([-0-9.]*\).*/\1/p')"
    echo "$now,$value" >> "$WORK_DIR/edge_cycle.csv"
}

BG_PIDS=""
finalize() {
    trap - INT TERM
    local end
    end="$(date +%s)"
    for p in $BG_PIDS; do kill "$p" 2>/dev/null; done
    wait 2>/dev/null
    if [ -n "$EARNIE_RUNTIME" ]; then
        if [ -f "$CYCLES_JSONL" ]; then
            tail -n +"$(( CYCLES_START_LINES + 1 ))" "$CYCLES_JSONL" > "$WORK_DIR/cycles.jsonl"
        fi
        if [ -d "$EARNIE_RUNTIME/recorder" ]; then
            mkdir -p "$WORK_DIR/recorder"
            find "$EARNIE_RUNTIME/recorder" -maxdepth 1 -name 'cycles_*.jsonl.gz' \
                -newermt "@$START_EPOCH" -exec cp -p {} "$WORK_DIR/recorder/" \;
        fi
    fi
    write_meta "$end"
    if [ "$WORK_DIR" != "$FINAL_DIR" ]; then
        mkdir -p "$(dirname "$FINAL_DIR")"
        cp -a "$WORK_DIR" "$FINAL_DIR" && rm -rf "$WORK_DIR"
    fi
    echo "collect.sh: done, data in $FINAL_DIR"
    exit 0
}
trap finalize INT TERM

echo "epoch,reads_completed,sectors_read,writes_completed,sectors_written,fs_lifetime_kb,mem_total_kb,mem_available_kb,swap_total_kb,swap_free_kb,psi_some_avg10,psi_full_avg10,temp_c,throttled" \
    > "$WORK_DIR/samples.csv"
echo "epoch,name,pid,vmrss_kb,vmhwm_kb" > "$WORK_DIR/proc_mem.csv"
[ -n "$EDGE_CHANNEL" ] && echo "epoch,value" > "$WORK_DIR/edge_cycle.csv"
write_meta null

if have pidstat; then
    pidstat -d -h "$INTERVAL" > "$WORK_DIR/pidstat_io.txt" 2>/dev/null &
    BG_PIDS="$BG_PIDS $!"
fi
if [ "$FATRACE_MINUTES" -gt 0 ]; then
    if have fatrace; then
        timeout "$(( FATRACE_MINUTES * 60 ))" fatrace -f W -t > "$WORK_DIR/fatrace.txt" 2>/dev/null &
        BG_PIDS="$BG_PIDS $!"
    else
        echo "collect.sh: fatrace not installed, --fatrace-minutes ignored (see meta.json tools)" >&2
    fi
fi

echo "collect.sh: stage $STAGE on /dev/$DEVICE ($PARTITION), until $(date -d "@$END_EPOCH"), buffer $WORK_DIR"
while :; do
    now="$(date +%s)"
    sample_system "$now"
    sample_processes "$now"
    sample_docker "$now"
    sample_edge "$now"
    [ "$now" -ge "$END_EPOCH" ] && break
    sleep "$INTERVAL" &
    wait $!
done
finalize
