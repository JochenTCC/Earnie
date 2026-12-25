"""Isolated lab install for the web UI POC: example house, pushed live values, no internet.

  python -m studies.poc_web_ui.lab build <dir>              # config pack + empty runtime
  python -m studies.poc_web_ui.lab history <dir> --days 30  # after the first daemon cycle
  python -m studies.poc_web_ui.lab push <dir>               # live values, every 10 s

``environment(dir)`` is the process environment the measurement starts the daemon and the UI
with. ``lab_site/sitecustomize.py`` blocks every host outside this machine.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SITE = Path(__file__).resolve().parent / "lab_site"
UI_PORT = 18501
EHAL_PORT = 18541
PUSH_TOKEN = "poc-lab"


def environment(lab: Path) -> dict[str, str]:
    lab = lab.resolve()
    return {
        **os.environ,
        "PYTHONPATH": f"{SITE}{os.pathsep}{ROOT}",
        "PYTHONUTF8": "1",
        "TZ": "Europe/Vienna",
        "EARNIE_ENV_PATH": str(lab),
        "EARNIE_DOTENV_PATH": str(lab / "config" / ".env"),
        "EARNIE_USAGE_PING": "off",
        "EARNIE_PUSH_TOKEN": PUSH_TOKEN,
        "EARNIE_UI_MODES": "sunset2sunset,live_environment",
        "EARNIE_VERIFY_LOXONE_ON_START": "0",
    }


def build(lab: Path) -> None:
    config_dir = lab / "config"
    config_dir.mkdir(parents=True)
    (lab / "runtime").mkdir()
    for name in ("config", "components", "house_profiles", "backtesting_scenarios", "tariffs"):
        document = json.loads((ROOT / f"share/config/{name}.example.json").read_text("utf-8"))
        document.pop("$schema", None)
        if name == "config":
            document["ehal"] = {
                "backend": "ha",
                "adapter_id": "earnie-hems",
                "ha": {"sign": {"sens_grid_power_active": "ehal", "sens_ess_power": "ehal"}},
            }
            document["ui"]["streamlit_port"] = UI_PORT
            document["system"]["ehal_http_port"] = EHAL_PORT
        (config_dir / f"{name}.json").write_text(json.dumps(document, indent=2), encoding="utf-8")
    (config_dir / ".env").write_text("", encoding="utf-8")
    consumption(lab)


def consumption(lab: Path) -> None:
    """One year of hourly consumption, columns as the pack's own header names them."""
    path = lab / "runtime" / "cons_data.csv"
    header = "timestamp;total_kw;baseload_kw;wp_heating_kw;ev_kw;pv_kw;source"
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    lines = [header]
    for index in range(365 * 24, 0, -1):
        slot = now - timedelta(hours=index)
        base = 0.35 + 0.25 * (7 <= slot.hour <= 21)
        heat = 0.9 if slot.month in (11, 12, 1, 2) and slot.hour % 3 == 0 else 0.0
        car = 3.6 if slot.weekday() in (1, 4) and 19 <= slot.hour <= 21 else 0.0
        sun = 2.5 * max(0.0, math.sin(math.pi * (slot.hour - 7) / 10)) if 7 < slot.hour < 17 else 0.0
        lines.append(f"{slot:%Y-%m-%d %H:%M:%S};{base + heat + car:.3f};{base:.3f};{heat};{car};{sun:.3f};loxone")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _live_value(ehal_id: str, now: datetime) -> float:
    """Plausible, moving values; the grid closes the balance."""
    hour = now.hour + now.minute / 60
    pv = 4200 * math.sin(math.pi * (hour - 8) / 8) if 8 < hour < 16 else 0.0
    house = 600 + 250 * math.sin(now.minute / 60 * 2 * math.pi)
    battery = 400.0
    if "soc" in ehal_id:
        return 55.0
    if "sens_inv_power_pv" in ehal_id:
        return round(pv)
    if "sens_ess_power" in ehal_id:
        return battery
    if "sens_grid_power_active" in ehal_id:
        return round(house - pv - battery)
    if "temperature" in ehal_id:
        return 3.0
    return 0.0


def push_ids(lab: Path) -> list[str]:
    from ehal.push_signals import read_signals_from_docs

    docs = [json.loads((lab / "config" / f"{n}.json").read_text("utf-8")) for n in ("house_profiles", "components")]
    ids = [signal.ehal_id for signal in read_signals_from_docs(*docs)]
    return [*ids, "evcs.ev.sens_evcs_active_power"]  # activated on the wallbox, not in the signal list


def push_values(lab: Path) -> list[str]:
    """``id=value`` of now, heartbeat included, for a pusher that loads no project code."""
    from ehal.push_signals import HEARTBEAT_ID

    now = datetime.now()
    return [*(f"{name}={_live_value(name, now)}" for name in push_ids(lab)), f"{HEARTBEAT_ID}=1"]


def push(lab: Path, interval_s: float) -> None:
    from house_sim.push_harness import PushClient

    ids = push_ids(lab)
    port = json.loads((lab / "config" / "config.json").read_text("utf-8"))["system"]["ehal_http_port"]
    client = PushClient(f"http://127.0.0.1:{port}", token=PUSH_TOKEN)
    while True:
        now = datetime.now()
        try:
            for ehal_id in ids:
                client.push_value(ehal_id, _live_value(ehal_id, now))
            client.push_heartbeat()
        except OSError:
            pass  # the daemon is not up yet or restarts between two stages
        time.sleep(interval_s)


def history(lab: Path, days: int) -> int:
    """Clone the newest real log entry over ``days`` with a day curve (current entry layout)."""
    path = lab / "runtime" / "optimization_history.jsonl"
    template = json.loads(path.read_text("utf-8").strip().splitlines()[-1])
    end = datetime.fromisoformat(template["written_at"])
    end = end.replace(minute=end.minute // 15 * 15, second=5, microsecond=0)
    with path.open("w", encoding="utf-8") as handle:
        for index in range(days * 96, -1, -1):
            slot = end - timedelta(minutes=15 * index)
            entry = copy.deepcopy(template)
            stamp = slot.isoformat(timespec="seconds")
            entry["written_at"] = stamp
            entry["written_at_utc"] = slot.astimezone(timezone.utc).isoformat(timespec="seconds")
            hour = slot.hour + slot.minute / 60
            pv = max(0.0, 4.2 * math.sin(math.pi * (hour - 8) / 8)) if 8 < hour < 16 else 0.0
            entry["soc_percent"] = round(55 + 35 * math.sin((hour - 10) / 24 * 2 * math.pi), 1)
            snapshot = entry.get("consumption_snapshot") or {}
            snapshot["pv_kw"] = round(pv, 2)
            snapshot["grid_kw"] = round(snapshot.get("house_kw", 0.6) - pv, 2)
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return days * 96 + 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("build", "history", "push"))
    parser.add_argument("lab", type=Path)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--interval", type=float, default=10.0)
    args = parser.parse_args()
    if args.command == "build":
        build(args.lab)
    elif args.command == "history":
        print(f"{history(args.lab, args.days)} entries")
    else:
        push(args.lab, args.interval)


if __name__ == "__main__":
    main()
