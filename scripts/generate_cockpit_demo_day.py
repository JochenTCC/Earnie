"""Generate the example day of the Cockpit demo mode (epic Cockpit, phase P7).

Writes ``ui/assets/cockpit_example_day.json``: a made-up winter day of a house with PV,
house battery, heat pump and one EV, seen at 17:30. No recorded data: every figure comes
from the story below, so the file holds nothing of a real house.

Story: some sun around noon (today's has set), cheap power in the night, expensive power in
the morning and evening. The battery covers the evening, holds through the late evening,
recharges from the grid in the cheap night hours and covers the morning peak. The family car
is plugged in at 35 % and charges at night to 80 % by 7:00. The heat pump runs in the cheap
night hours and at noon with the sun.

Run (UTF-8 env)::

    python -m scripts.generate_cockpit_demo_day

``tests/test_cockpit_demo.py`` checks that the committed file equals the generator output.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

OUTPUT = Path(__file__).resolve().parent.parent / "ui" / "assets" / "cockpit_example_day.json"

START_MINUTE = 17 * 60 + 30  # first slot: today 17:30, the demo clock
END_MINUTE = 48 * 60  # last slot ends tomorrow 24:00 (full day for the sun line)
SLOT_MIN = 15

BATTERY_KWH = 10.0
BATTERY_SOC_START = 64.0
BATTERY_MIN_KWH = 1.0
BATTERY_GRID_CHARGE_KW = 2.5
EV_CHARGE_KW = 7.0
FEED_IN_CT = 7.0
HOLD = "Entladesperre"

# (from hour, price ct) — the price applies up to the next entry.
PRICES = (
    (0, 16.0), (1, 11.5), (5, 18.0), (6, 30.0), (9, 24.0), (11, 20.0),
    (15, 26.0), (17, 34.0), (20, 28.0), (22, 21.0),
)
LOADS = ((0, 0.35), (6, 0.9), (9, 0.5), (12, 0.7), (14, 0.5), (17, 1.3), (21, 0.6))


def _table(table: tuple[tuple[int, float], ...], hour: float) -> float:
    return [value for start, value in table if start <= hour][-1]


def _pv_kw(day: int, hour: float) -> float:
    """Tomorrow some sun from 8:00 to 16:30, peak 2.8 kW; today's sun has set at 17:30."""
    if day == 0 or not 8.0 <= hour <= 16.5:
        return 0.0
    return round(2.8 * math.sin(math.pi * (hour - 8.0) / 8.5), 2)


def _heat_kw(day: int, hour: float) -> float:
    if day == 1 and (2.0 <= hour < 4.0):
        return 1.6
    if day == 1 and (11.0 <= hour < 14.0):
        return 1.4
    return 0.0


def _ev_kw(day: int, hour: float) -> float:
    return EV_CHARGE_KW if day == 1 and 1.0 <= hour < 4.75 else 0.0


def _battery(day: int, hour: float, rest_kw: float, stored_kwh: float) -> tuple[float, str]:
    """(battery kW, > 0 charges; command) for one slot; ``rest_kw`` is load minus sun."""
    hours = SLOT_MIN / 60.0
    if day == 1 and 2.0 <= hour < 4.0:
        room = (BATTERY_KWH - stored_kwh) / hours
        return min(BATTERY_GRID_CHARGE_KW, room), ""
    if rest_kw < 0:  # sun surplus
        return min(-rest_kw, (BATTERY_KWH - stored_kwh) / hours), ""
    if 21.0 <= hour or hour < 6.0 or 9.0 <= hour < 17.0:
        return 0.0, HOLD
    return -min(rest_kw, max(0.0, stored_kwh - BATTERY_MIN_KWH) / hours), ""


def _slot(minute: int, stored_kwh: float) -> tuple[dict, float]:
    day, hour = divmod(minute / 60.0, 24.0)
    day = int(day)
    pv = _pv_kw(day, hour)
    load = _table(LOADS, hour)
    heat = _heat_kw(day, hour)
    ev = _ev_kw(day, hour)
    battery, command = _battery(day, hour, load + heat + ev - pv, stored_kwh)
    battery = round(battery, 2) + 0.0  # no -0.0 in the file
    row = {
        "price_ct": _table(PRICES, hour),
        "feed_in_ct": FEED_IN_CT,
        "pv_kw": pv,
        "load_kw": load,
        "battery_kw": battery,
        "grid_kw": round(load + heat + ev + battery - pv, 2) + 0.0,
        "battery_command": command,
        "ev_kw": ev,
        "heat_kw": heat,
    }
    return row, stored_kwh + battery * SLOT_MIN / 60.0


def build() -> dict:
    stored = BATTERY_KWH * BATTERY_SOC_START / 100.0
    slots = []
    for minute in range(START_MINUTE, END_MINUTE, SLOT_MIN):
        row, stored = _slot(minute, stored)
        slots.append(row)
    return {
        "schema_version": 1,
        "story": (
            "Erfundenes Beispielhaus, Wintertag um 17:30: PV, Hausbatterie, Wärmepumpe "
            "und ein E-Auto."
        ),
        "now_clock": "17:30",
        "planned_clock": "17:15",
        "savings": {"euro": 312.0, "since_days_ago": 280},
        "power_kw": {"pv": 0.0, "house": 1.3, "battery": 1.2, "grid": 0.1},
        "battery": {"soc_percent": BATTERY_SOC_START},
        "heat_pump": True,
        "evs": [
            {
                "id": "familienauto",
                "type": "ev",
                "name": "Familienauto",
                "plugged": True,
                "soc_percent": 35.0,
                "capacity_kwh": 58.0,
                "charging_schedule": {
                    "target_soc_percent": 80.0,
                    "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 60.0},
                    "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 40.0},
                },
            }
        ],
        "slots_start_clock": "17:30",
        "slots": slots,
    }


def render() -> str:
    return json.dumps(build(), ensure_ascii=False, indent=1) + "\n"


def main() -> None:
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(f"geschrieben: {OUTPUT}")


if __name__ == "__main__":
    main()
