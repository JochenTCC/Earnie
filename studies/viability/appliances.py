"""Washing machine, dishwasher and dryer profiles of a study house (section ``geraete``)."""
from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

HOURS_PER_DAY = 24
DAYS_PER_WEEK = 7
MARGIN_DAYS = 31
_EPS = 1e-9


@dataclass(frozen=True)
class Appliance:
    id: str
    runs_per_week: float
    kwh_per_run: float
    duration_h: float
    annual_kwh: float
    profile_csv: str

    @property
    def power_kw(self) -> float:
        return self.kwh_per_run / self.duration_h


def start_hour_weights(params: dict) -> dict[int, float]:
    """Draw weight per start hour of the appliance start window ``fenster_start`` (not normalised)."""
    first, last = params["geraete"]["fenster_start"]
    peak = params["geraete"]["haeufung_gewicht"]
    width = params["geraete"]["haeufung_breite_h"]
    return {
        hour: 1.0 + sum(
            peak * math.exp(-0.5 * ((hour - center) / width) ** 2)
            for center in params["geraete"]["haeufungen"]
        )
        for hour in range(first, last + 1)
    }


def daily_runs(
    appliance_id: str, runs_per_week: float, house_id: str, params: dict
) -> dict[date, int]:
    """Start hour per day with a run; the same house and seed give the same runs."""
    grid = params["geraete"]
    year = int(params["preisjahr"])
    rng = random.Random(f"{grid['seed']}:{house_id}:{appliance_id}")  # NOSONAR python:S2245 reproducible study data
    weights = start_hour_weights(params)
    hours, values = list(weights), list(weights.values())
    day = date(year, 1, 1) - timedelta(days=MARGIN_DAYS)
    end = date(year, 12, 31) + timedelta(days=MARGIN_DAYS)
    runs: dict[date, int] = {}
    while day <= end:
        if rng.random() < runs_per_week / DAYS_PER_WEEK:
            runs[day] = rng.choices(hours, values)[0]
        day += timedelta(days=1)
    return runs


def _hour_shares(duration_h: float) -> list[float]:
    whole = int(math.floor(duration_h + _EPS))
    rest = duration_h - whole
    return [1.0] * whole + ([rest] if rest > _EPS else [])


def write_profile(path: Path, runs: dict[date, int], power_kw: float, duration_h: float, params: dict) -> float:
    """Write the hourly profile [kW] as Earnie CSV; returns the energy of the price year [kWh]."""
    year = int(params["preisjahr"])
    shares = _hour_shares(duration_h)
    first = date(year, 1, 1) - timedelta(days=MARGIN_DAYS)
    days = (date(year, 12, 31) - first).days + 1 + MARGIN_DAYS
    load: dict[tuple[int, int], float] = {}
    for day, start in runs.items():
        base = (day - first).days * HOURS_PER_DAY + start
        for step, share in enumerate(shares):
            offset, hour = divmod(base + step, HOURS_PER_DAY)
            key = (offset, hour)
            if key in load:
                raise SystemExit(f"Zwei Laeufe ueberlappen am {first + timedelta(days=offset)} {hour:02d}:00: {path.name}")
            load[key] = power_kw * share
    annual = 0.0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:  # NOSONAR pythonsecurity:S2083 built from the study folder
        writer = csv.writer(handle, delimiter=";", lineterminator="\n")
        writer.writerow(["timestamp", "power_kw"])
        for offset in range(days):
            day = first + timedelta(days=offset)
            for hour in range(HOURS_PER_DAY):
                kw = load.get((offset, hour), 0.0)
                if day.year == year:
                    annual += kw
                writer.writerow([f"{day.isoformat()} {hour:02d}:00:00", f"{kw:.4f}"])
    return annual


def build_appliances(house, params: dict, config_dir: Path) -> list[Appliance]:
    """Write the profiles under ``<config>/appliances`` and return the appliances; empty when switched off."""
    grid = params["geraete"]
    if not grid["aktiv"]:
        return []
    per_week = grid["laeufe_je_woche"][str(house.axes["personen"])]
    built: list[Appliance] = []
    for appliance_id, spec in grid["geraete"].items():
        runs_per_week = float(per_week[appliance_id])
        power = spec["kwh_je_lauf"] / spec["dauer_h"]
        runs = daily_runs(appliance_id, runs_per_week, house.id, params)
        relative = f"appliances/{appliance_id}.csv"
        annual = write_profile(config_dir / relative, runs, power, spec["dauer_h"], params)
        built.append(
            Appliance(appliance_id, runs_per_week, spec["kwh_je_lauf"], spec["dauer_h"], round(annual, 1),
                      f"config/{relative}")
        )
    return built


def baseload_target_kwh(household_kwh: float, profile_consumers: list[dict]) -> float:
    """Flat baseload [kWh/a] the house must keep beside the consumers with a CSV profile."""
    return household_kwh - sum(float(c["annual_kwh"]) for c in profile_consumers if c.get("use_profile_csv"))


def flex_schedule(appliance: Appliance, params: dict) -> dict:
    """Earnie schedule dict of a ``flex`` appliance with its allowed start window."""
    first, last = params["geraete"]["fenster_earnie"]
    shift = (last - first) // 2
    return {
        "runs_per_week": max(1, math.ceil(appliance.runs_per_week - _EPS)),
        "duration_h": appliance.duration_h,
        "start_hour": first + shift,
        "start_shift_h": float(shift),
    }


def appliance_consumer(appliance: Appliance, template: dict, params: dict) -> dict:
    """House profile row of an appliance in the role ``geraete.rolle``, using its CSV profile."""
    role = params["geraete"]["rolle"]
    consumer = {k: v for k, v in template.items() if k not in ("appliance_recommendation", "schedule")}
    consumer.update(
        nominal_power_kw=round(appliance.power_kw, 4),
        annual_kwh=appliance.annual_kwh,
        earnie_role=role,
        profile_csv=appliance.profile_csv,
        use_profile_csv=True,
    )
    if role == "flex":
        consumer["schedule"] = flex_schedule(appliance, params)
    return consumer
