"""Private (USS), shared-proportional (PSS) and resident (RSS) memory of processes, in MB.

USS and PSS only say something while no other test process maps the same libraries: a second
Earnie process beside the measured one makes both look smaller. ``anon`` is not affected.
"""
from __future__ import annotations

import sys


def memory_mb(pid: int) -> dict[str, float]:
    fields: dict[str, float] = {}
    with open(f"/proc/{pid}/smaps_rollup", encoding="ascii") as handle:
        for line in handle.readlines()[1:]:
            name, value = line.split(":")
            fields[name] = float(value.split()[0]) / 1024
    peak = 0.0
    with open(f"/proc/{pid}/status", encoding="ascii") as handle:
        for line in handle:
            if line.startswith("VmHWM:"):
                peak = float(line.split()[1]) / 1024
    return {
        "uss": round(fields["Private_Clean"] + fields["Private_Dirty"], 1),
        "pss": round(fields["Pss"], 1),
        "anon": round(fields["Pss_Anon"], 1),
        "rss": round(fields["Rss"], 1),
        "peak_rss": round(peak, 1),
    }


if __name__ == "__main__":
    for raw in sys.argv[1:]:
        print(raw, memory_mb(int(raw)))
