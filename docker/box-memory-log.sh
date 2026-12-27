#!/bin/sh
# Memory of the Earnie-Box over time, one CSV line per interval (internal doc web-ui-pi-test).
#   sudo sh docker/box-memory-log.sh memory.csv [seconds, default 30]
# PSS needs root. It is read from /proc because Raspberry Pi OS switches the memory cgroup off
# by default, and "docker stats" then shows 0.
set -eu
out=${1:?usage: sudo sh docker/box-memory-log.sh FILE.csv [SECONDS]}
interval=${2:-30}
[ "$(id -u)" = 0 ] || { echo "root needed: sudo sh $0 $*" >&2; exit 1; }

meminfo_mb() { awk -v key="$1:" '$1 == key { printf "%d", $2 / 1024 }' /proc/meminfo; }

# PSS of a container's processes in MB; empty while the container is not running.
container_mb() {
    pids=$(docker top "$1" -o pid 2>/dev/null | tail -n +2) || return 0
    [ -n "$pids" ] || return 0
    for pid in $pids; do cat "/proc/$pid/smaps_rollup" 2>/dev/null || :; done |
        awk '$1 == "Pss:" { sum += $2 } END { printf "%d", sum / 1024 }'
}

throttled() { command -v vcgencmd >/dev/null && vcgencmd get_throttled | cut -d= -f2 || :; }

[ -s "$out" ] || echo "time,total_mb,available_mb,swap_used_mb,earnie_mb,openems_mb,load1,throttled" > "$out"
while :; do
    swap=$(($(meminfo_mb SwapTotal) - $(meminfo_mb SwapFree)))
    echo "$(date '+%Y-%m-%dT%H:%M:%S'),$(meminfo_mb MemTotal),$(meminfo_mb MemAvailable),$swap,$(container_mb earnie-box),$(container_mb openems_edge_box),$(cut -d' ' -f1 /proc/loadavg),$(throttled)" >> "$out"
    sleep "$interval"
done
