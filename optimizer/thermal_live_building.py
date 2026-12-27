"""Live: the building beside the heat store."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from ehal.functions import FunctionState, function_statuses
from ehal.heat_fields import KIND_ROOM_TEMP, KIND_SET_ROOM_OFFSET
from optimizer.building_store import (
    ComfortBand,
    building_capacity_kwh_per_k,
    building_charge_max_kw,
    comfort_band,
)
from optimizer.thermal_store_model import BuildingLevelModel

logger = logging.getLogger(__name__)

BUILDING_FUNCTION_ID = "building_store"
BUILDING_KINDS: tuple[str, ...] = (KIND_ROOM_TEMP, KIND_SET_ROOM_OFFSET)

BUILDING_SOURCE_OFF = "off"
BUILDING_SOURCE_NOT_MAPPED = "not_mapped"
BUILDING_SOURCE_INCOMPLETE = "incomplete"
BUILDING_SOURCE_NO_STORE = "no_store"
BUILDING_SOURCE_ROOM_NO_VALUE = "room_no_value"
BUILDING_SOURCE_ROOM_IMPLAUSIBLE = "room_implausible"

# °C
ROOM_PLAUSIBLE_C = (5.0, 35.0)
BUILDING_SOURCE_MEASURED = "measured"

# h
OFFSET_LOOKAHEAD_H = 1.0


@dataclass(frozen=True)
class LiveBuilding:
    """Inputs of the Live building level (participating rooms only)."""

    band: ComfortBand
    capacity_kwh_per_k: float
    target_c: float
    room_temp_c: float
    heat_loss_kw_per_k: float
    need_kw_by_hour: list[float]
    charge_max_kw: float

    @property
    def bottom_c(self) -> float:
        return self.target_c - self.band.below_k

    def level_kwh(self, temp_c: float) -> float:
        return self.capacity_kwh_per_k * (float(temp_c) - self.bottom_c)

    def temp_c(self, level_kwh: float) -> float:
        return self.bottom_c + float(level_kwh) / self.capacity_kwh_per_k

    def level_model(self, hours: list[int], dt_h: float) -> BuildingLevelModel:
        """The building level over the matrix."""
        from optimizer.building_store import building_leak_per_slot

        per_k = self.capacity_kwh_per_k
        target = self.level_kwh(self.target_c)
        return BuildingLevelModel(
            capacity_kwh=per_k * self.band.width_k,
            start_kwh=self.level_kwh(self.room_temp_c),
            target_kwh=target,
            leak_per_slot=building_leak_per_slot(self.heat_loss_kw_per_k, per_k, dt_h, self.band),
            need_kwh=[float(self.need_kw_by_hour[hour]) * dt_h for hour in hours],
            charge_max_kwh=[self.charge_max_kw * dt_h] * len(hours),
            terminal_min_kwh=target,
        )


def building_function_state(consumer: dict) -> tuple[FunctionState, tuple[str, ...]]:
    """Mapping state of ``building_store`` on one ``thermal_annual`` consumer."""
    from settings.ehal_marker_resolve import marker_set_room_offset, marker_thermal_annual_read

    mapped: list[str] = []
    if marker_thermal_annual_read(consumer, KIND_ROOM_TEMP):
        mapped.append(KIND_ROOM_TEMP)
    if marker_set_room_offset(consumer):
        mapped.append(KIND_SET_ROOM_OFFSET)
    for status in function_statuses(mapped, fields=BUILDING_KINDS):
        if status.function.id == BUILDING_FUNCTION_ID:
            return status.state, status.missing
    raise RuntimeError(f"EHAL function '{BUILDING_FUNCTION_ID}' is not defined")


def need_kw_by_hour(
    band: ComfortBand,
    *,
    target_c: float,
    heating_limit_c: float,
    heat_loss_kw_per_k: float,
    ambient_c: list[float],
    gain_kw_by_hour: list[float] | None,
) -> list[float]:
    """Heat need [kW] per hour of the participating rooms."""
    gains = list(gain_kw_by_hour or [])
    out: list[float] = []
    for hour, ambient in enumerate(ambient_c):
        if float(ambient) >= float(heating_limit_c) - 1e-9:
            out.append(0.0)
            continue
        gain = float(gains[hour]) if hour < len(gains) else 0.0
        hold = float(heat_loss_kw_per_k) * (float(target_c) - float(ambient)) - gain
        out.append(band.area_share * max(0.0, hold))
    return out


def resolve_live_building(
    consumer: dict,
    thermal: dict,
    *,
    has_store: bool,
    room_temp_c: float | None,
    heat_loss_kw_per_k: float | None,
    ambient_c: list[float],
    gain_kw_by_hour: list[float] | None,
    heat_power_kw: float,
) -> tuple[LiveBuilding | None, str]:
    """The Live building of one heat pump and where its state comes from (``BUILDING_SOURCE_*``)."""
    band = comfort_band(thermal)
    if band is None:
        return None, BUILDING_SOURCE_OFF
    state, missing = building_function_state(consumer)
    cid = str(consumer.get("id") or "?")
    if state == "not_configured":
        return None, BUILDING_SOURCE_NOT_MAPPED
    if state == "incomplete":
        _log_once(
            ("building_incomplete", cid),
            logging.WARNING,
            "Wärmepumpe '%s': Gebäude als Speicher unvollständig gemappt, es fehlt: %s. Das Haus "
            "bleibt passiv.",
            cid,
            ", ".join(missing),
        )
        return None, BUILDING_SOURCE_INCOMPLETE
    if not has_store:
        _log_once(
            ("building_no_store", cid),
            logging.INFO,
            "Wärmepumpe '%s': Gebäude als Speicher plant Live nur neben einem Wärmespeicher; "
            "das Haus bleibt passiv.",
            cid,
        )
        return None, BUILDING_SOURCE_NO_STORE
    if room_temp_c is None:
        _log_once(
            ("building_room_no_value", cid),
            logging.WARNING,
            "Wärmepumpe '%s': %s ist gemappt, liefert aber keinen Wert. Das Haus bleibt in "
            "diesem Zyklus passiv (Raum-Offset 0) – Signal im Backend prüfen.",
            cid,
            KIND_ROOM_TEMP,
        )
        return None, BUILDING_SOURCE_ROOM_NO_VALUE
    low, high = ROOM_PLAUSIBLE_C
    if not low <= float(room_temp_c) <= high:
        _log_once(
            ("building_room_implausible", cid),
            logging.WARNING,
            "Wärmepumpe '%s': %s meldet %.1f °C, unplausibel (%.0f–%.0f °C). Das Haus bleibt "
            "in diesem Zyklus passiv (Raum-Offset 0) – Fühler im Backend prüfen.",
            cid,
            KIND_ROOM_TEMP,
            float(room_temp_c),
            low,
            high,
        )
        return None, BUILDING_SOURCE_ROOM_IMPLAUSIBLE
    if heat_loss_kw_per_k is None or float(heat_loss_kw_per_k) <= 0.0:
        raise ValueError(
            f"Wärmepumpe '{cid}': Gebäude als Speicher braucht den Wärmeverlust des Hauses H."
        )
    target = float(thermal.get("target_temp_c", 21.5) or 21.5)
    building = LiveBuilding(
        band=band,
        capacity_kwh_per_k=building_capacity_kwh_per_k(thermal, band),
        target_c=target,
        room_temp_c=float(room_temp_c),
        heat_loss_kw_per_k=float(heat_loss_kw_per_k),
        need_kw_by_hour=need_kw_by_hour(
            band,
            target_c=target,
            heating_limit_c=float(thermal.get("heating_limit_c", 15.0) or 15.0),
            heat_loss_kw_per_k=float(heat_loss_kw_per_k),
            ambient_c=ambient_c,
            gain_kw_by_hour=gain_kw_by_hour,
        ),
        charge_max_kw=building_charge_max_kw(heat_power_kw, band),
    )
    return building, BUILDING_SOURCE_MEASURED


def _log_once(key: tuple, level: int, msg: str, *args) -> None:
    from optimizer.live_cycle_scope import cycle_memo

    def _log() -> bool:
        logger.log(level, msg, *args)
        return True

    cycle_memo(key, _log)


def room_offset_k(building: LiveBuilding, level_vars, book: list[int], dt_h: float) -> float:
    """Room offset [K] to send."""
    if not book:
        return 0.0
    steps = max(1, int(round(OFFSET_LOOKAHEAD_H / float(dt_h))))
    slot = book[min(len(book), steps) - 1]
    planned_c = building.temp_c(level_vars.level_kwh(slot))
    offset = planned_c - building.target_c
    offset = min(building.band.above_k, max(-building.band.below_k, offset))
    return round(offset, 1)


def room_offsets(model) -> dict[str, float]:
    """Offset [K] per heat pump with a planned building level (empty outside Live)."""
    out: dict[str, float] = {}
    for cid, (building, level_vars, book) in (
        getattr(model, "live_building_levels", None) or {}
    ).items():
        offset = room_offset_k(building, level_vars.level, book, float(model.dt_h))
        out[cid] = offset
        logger.info(
            "Raum-Offset %s: %+.1f K (Raum %.1f °C, Soll %.1f °C, Band −%.1f/+%.1f K)",
            cid,
            offset,
            building.room_temp_c,
            building.target_c,
            building.band.below_k,
            building.band.above_k,
        )
    return out


def building_level_report(model) -> dict[str, dict]:
    """Planned room temperature per slot and the band slack, per heat pump with a house level."""
    from optimizer.thermal_store_model import STORE_SLACK_REPORT_KWH

    out: dict[str, dict] = {}
    for cid, (building, level_vars, book) in (
        getattr(model, "live_building_levels", None) or {}
    ).items():
        slack = level_vars.level.slack_kwh()
        if slack > STORE_SLACK_REPORT_KWH:
            logger.warning(
                "Wärmepumpe %s: Plan hält das Haus nicht im Komfortband (bis %.2f kWh außerhalb).",
                cid,
                slack,
            )
        out[cid] = {
            "planned_room_temp_c": [
                round(building.temp_c(level_vars.level.level_kwh(slot)), 2) for slot in book
            ],
            "flow_kwh": [round(level_vars.flow_kwh(slot), 3) for slot in book],
            "band_slack_kwh": round(slack, 3),
        }
    return out
