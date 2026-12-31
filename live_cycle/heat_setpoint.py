"""Store setpoint readings in the Live cycle; a failure is logged and never stops the cycle."""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from ehal.heat_fields import (
    HEAT_STORE_BAND_KINDS,
    KIND_OPERATING_MODE,
    KIND_STORE_SETPOINT,
    KIND_STORE_TOLERANCE,
)
from house_config.tared_tariffs import is_holiday, profile_timezone
from integrations import ehal_live
from optimizer.heat_setpoint_profile import CLASS_FREE, CLASS_WORKDAY
from optimizer.thermal_coupled import heat_storage_enabled
from optimizer.thermal_live_band import heat_storage_band_state
from runtime_store import heat_setpoint_learner
from runtime_store.planning_clock import planning_now
from settings.ehal_marker_resolve import marker_thermal_annual_read

logger = logging.getLogger("main")

STATUS_UNSUPPORTED = "unsupported"
STATUS_ERROR = "error"


def day_class_of(house_profile: dict) -> Callable[[date], str]:
    """Day class by date: weekend, and holiday where the profile has a region."""
    region = str(house_profile.get("region") or "").strip()

    def classify(day: date) -> str:
        free = day.weekday() >= 5 or (
            bool(region) and is_holiday(day, str(house_profile["land"]), region)
        )
        return CLASS_FREE if free else CLASS_WORKDAY

    return classify


def _absent(absent_status: dict) -> bool | None:
    if absent_status["effective"]:
        return True
    unknown = absent_status["cockpit_error"] or absent_status["ehal_state"] == "unreadable"
    return None if unknown else False


def _missing_signal(consumer: dict) -> str | None:
    state, missing = heat_storage_band_state(consumer)
    if state != "available":
        return ", ".join(missing or HEAT_STORE_BAND_KINDS)
    return None if marker_thermal_annual_read(consumer, KIND_OPERATING_MODE) else KIND_OPERATING_MODE


def _observe(consumer: dict, house_profile: dict, absent_status: dict) -> dict[str, Any]:
    missing = _missing_signal(consumer)
    if missing:
        return {"status": STATUS_UNSUPPORTED, "missing": missing}
    zone = ZoneInfo(profile_timezone(house_profile))
    read_at = datetime.now(zone)
    values = ehal_live.fetch_heat_feedback(
        consumer, kinds=(*HEAT_STORE_BAND_KINDS, KIND_OPERATING_MODE)
    )
    sample = heat_setpoint_learner.SetpointSample(
        read_at=read_at,
        setpoint_c=values[KIND_STORE_SETPOINT],
        tolerance_c=values[KIND_STORE_TOLERANCE],
        operating_mode=values[KIND_OPERATING_MODE],
        absent=_absent(absent_status),
    )
    return heat_setpoint_learner.observe(
        str(consumer["id"]), sample, planning_now(zone), day_class_of(house_profile)
    )


def observe_cycle(house_profile: dict, absent_status: dict) -> None:
    """Book the readings of every heat store and set the forecasts of this cycle."""
    forecasts: dict[str, dict[str, Any]] = {}
    for consumer in house_profile.get("consumers") or []:
        thermal = consumer.get("thermal") or consumer
        if consumer.get("type") != "thermal_annual" or not heat_storage_enabled(
            thermal.get("heat_storage")
        ):
            continue
        cid = str(consumer["id"])
        try:
            forecasts[cid] = _observe(consumer, house_profile, absent_status)
        except Exception as exc:  # noqa: BLE001 — the cycle must still plan and write
            logger.warning("heat_setpoint_learner: %s not booked: %s", cid, exc)
            forecasts[cid] = {"status": STATUS_ERROR, "error": str(exc)}
    heat_setpoint_learner.publish_cycle_forecasts(forecasts)
