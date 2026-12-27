"""A year of production log for the memory test on the Pi (internal doc web-ui-pi-test).

  python3 studies/poc_web_ui/year_log.py earnie_env/runtime            # write
  python3 studies/poc_web_ui/year_log.py earnie_env/runtime --remove   # take it away again

Repeats the entries of the installation's own log on every quarter hour before its first entry,
as monthly archives like Earnie writes them. The log itself is only read. The files end in
``.loadtest``. For load only: the figures are repeated, not a real year. Standard library only,
so it runs on the Pi outside the container.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

LOG = "optimization_history.jsonl"
MARK = ".loadtest"
QUARTER = timedelta(minutes=15)
_WRITTEN = re.compile(r'"written_at_utc": "([^"]+)"')
_MOMENT = re.compile(r"(20\d\d-\d\d-\d\d)(?:([T ])(\d\d:\d\d(?::\d\d)?))?")
_MAX_TEMPLATES = 31 * 96


def _own_logs(runtime: Path) -> list[Path]:
    return [path for path in sorted(runtime.glob(f"{LOG}*")) if not path.name.endswith((MARK, ".gz"))]


def _templates(runtime: Path) -> tuple[list[tuple[datetime, str]], datetime]:
    """The newest usable entries with their time, and the time of the very first entry."""
    first: datetime | None = None
    found: list[tuple[datetime, str]] = []
    unreadable = 0
    for path in _own_logs(runtime):
        with open(path, encoding="utf-8") as lines:
            for raw in lines:
                line = raw.lstrip("\0")
                written = _WRITTEN.search(line)
                if written is None or not line.endswith("}\n"):
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    unreadable += 1
                    continue
                moment = datetime.fromisoformat(written.group(1).replace("Z", "+00:00")).astimezone(timezone.utc)
                first = moment if first is None else min(first, moment)
                if entry.get("success") and entry.get("closed_interval"):
                    found.append((moment, line))
                    del found[:-_MAX_TEMPLATES]
    if unreadable:
        print(f"{unreadable} unreadable line{'s' if unreadable > 1 else ''} skipped", flush=True)
    if first is None or not found:
        raise SystemExit(
            f"No planning run with measured values in {runtime / LOG}. Let Earnie run for an hour, then try again."
        )
    return found, first


def shifted(line: str, by: timedelta) -> str:
    """The entry with every date and time in it moved by ``by``."""
    known: dict[str, str] = {}

    def move(match: re.Match[str]) -> str:
        text = match.group()
        if text not in known:
            day, separator, clock = match.groups()
            if clock is None:
                known[text] = (date.fromisoformat(day) + timedelta(days=round(by / timedelta(days=1)))).isoformat()
            else:
                moment = datetime.fromisoformat(f"{day}T{clock}") + by
                form = "%H:%M:%S" if len(clock) > 5 else "%H:%M"
                known[text] = f"{moment:%Y-%m-%d}{separator}{moment.strftime(form)}"
        return known[text]

    return _MOMENT.sub(move, line)


def _by_quarter(templates: list[tuple[datetime, str]]) -> list[list[tuple[datetime, str]]]:
    """For each quarter hour of the day the entries logged then, else those of the nearest one."""
    logged: dict[int, list[tuple[datetime, str]]] = {}
    for moment, line in templates:
        logged.setdefault((moment.hour * 60 + moment.minute) // 15, []).append((moment, line))
    return [
        logged[min(logged, key=lambda known: min(abs(known - wanted), 96 - abs(known - wanted)))]
        for wanted in range(96)
    ]


def write_year(runtime: Path, days: int) -> list[Path]:
    if generated(runtime):
        raise SystemExit("There are generated files already. Run with --remove first.")
    templates, first = _templates(runtime)
    choices = _by_quarter(templates)
    end = first.replace(minute=first.minute // 15 * 15, second=0, microsecond=0)
    slot = end - timedelta(days=days)
    written: list[Path] = []
    while slot < end:
        month_end = min(end, (slot.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1))
        path = runtime / f"{LOG}.{month_end:%Y-%m-%d_%H-%M-%S}{MARK}"
        with open(path, "w", encoding="utf-8", newline="\n") as out:
            while slot < month_end:
                same = choices[(slot.hour * 60 + slot.minute) // 15]
                moment, line = same[slot.toordinal() % len(same)]
                # Keeps the second of the run inside its quarter hour.
                start = moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)
                out.write(shifted(line, slot - start))
                slot += QUARTER
        written.append(path)
        print(f"{path.name}: {path.stat().st_size / 1e6:.0f} MB", flush=True)
    return written


def generated(runtime: Path) -> list[Path]:
    return sorted(runtime.glob(f"{LOG}.*{MARK}"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runtime", type=Path, help="runtime folder of the TEST copy")
    parser.add_argument("--days", type=int, default=335, help="days before the first entry (default: 335)")
    parser.add_argument("--remove", action="store_true", help="delete the generated files")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if not args.runtime.is_dir():
        raise SystemExit(f"No such folder: {args.runtime}")
    if args.days < 1:
        raise SystemExit("--days must be at least 1")
    if args.remove:
        for path in generated(args.runtime):
            path.unlink()
            print(f"removed: {path.name}")
        return
    files = write_year(args.runtime, args.days)
    print(f"{len(files)} files, {sum(path.stat().st_size for path in files) / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
