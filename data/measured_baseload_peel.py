"""Takes the loads the live plan adds again out of the measured base load.

Measured rows of cons_data meter only the controllable consumers. Every other load of the
house stays inside ``baseload_kw``, also the ones the live plan models from the house profile
and adds on top (``profile_manager._apply_house_profile_baseload_overlay``): known fixed
consumers, the air conditioning and a heat pump that the optimizer does not plan
(``optimizer_flex: false``). They must count once:

    base load = (measured base load + own columns of these consumers) - modeled kW

The own column is filled only in hours from a time when the consumer was controllable and had
its own meter. There its load has already left the base load: putting it back first keeps it
from being taken out twice.
"""
from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd
import requests

import config
from opendata import FetchBudgetExceeded, fetch_budget
from opendata.http import ApiUnreachableError

logger = logging.getLogger(__name__)

# Network time for the archive weather of the measured years; the daemon cycle waits for it.
_CLIMATE_FETCH_BUDGET_S = 60.0


def peel_loads_added_by_plan(df: pd.DataFrame) -> pd.DataFrame:
    """Measured ``BaseLoad`` without the loads the live plan adds from the house profile.

    ``df`` is the profile frame of ``profile_manager``. Single hours may turn negative, because
    a device runs at other hours than its model; the caller cuts off at 0 after averaging.
    Synthetic rows hold none of these loads and stay as they are.
    """
    measured = df["Measured"].astype(bool)
    profile = config.get_resolved_runtime_settings().get("_house_profile")
    if not profile or not measured.any():
        return df
    from house_config.planning_flex_bridge import (
        fixed_generic_hourly_overlay,
        milp_flex_thermal_annual_ids,
    )

    slots = list(df.index[measured].to_pydatetime())
    milp_ids = milp_flex_thermal_annual_ids(config.get_flexible_consumers())
    csv_ids = _profile_csv_ids(profile)
    fixed_kw = fixed_generic_hourly_overlay(
        profile, slots, skip_ids=csv_ids, meter_residual_mode=False
    )
    thermal_kw = _thermal_kw(profile, slots, csv_ids=csv_ids, milp_ids=milp_ids)
    own_columns = _own_columns(df, _plan_added_ids(profile, milp_ids))
    df = df.copy()
    df.loc[measured, "BaseLoad"] = (
        df.loc[measured, "BaseLoad"]
        + df.loc[measured, own_columns].sum(axis=1)
        - pd.Series(fixed_kw, index=df.index[measured])
        - pd.Series(thermal_kw, index=df.index[measured])
    )
    return df


def _profile_csv_ids(profile: dict) -> set[str]:
    """Consumers modeled from a recorded CSV: it ends in the past, so the live plan adds
    nothing for them and their load has to stay in the base load."""
    from house_config.consumption_csv import consumer_uses_profile_csv

    return {
        str(consumer.get("id") or "")
        for consumer in profile.get("consumers", [])
        if consumer_uses_profile_csv(consumer)
    }


def _plan_added_ids(profile: dict, milp_ids: set[str]) -> list[str]:
    """cons_data ids of the consumers in the live plan's fixed and thermal overlay."""
    from house_config.consumption_csv import consumer_uses_profile_csv
    from house_config.house_cooling import cooling_consumer, cooling_id
    from house_config.planning_flex_converters import split_planning_generic_consumers

    fixed, _flex = split_planning_generic_consumers(profile)
    ids = [str(consumer["id"]) for consumer in fixed]
    for consumer in profile.get("consumers", []):
        kind = consumer.get("type")
        if kind == "thermal_annual" and str(consumer["id"]) not in milp_ids:
            ids.append(str(consumer["id"]))
        elif kind == "thermal_rc" and consumer_uses_profile_csv(consumer):
            ids.append(str(consumer["id"]))
    carrier = cooling_consumer(profile)
    if carrier is not None:
        ids.append(cooling_id(carrier))
    return ids


def _own_columns(df: pd.DataFrame, consumer_ids: list[str]) -> list[str]:
    """Columns of the profile frame that hold the own meter of ``consumer_ids``."""
    from data.cons_data_house_profile import (
        consumer_labels_for_ids,
        expected_cons_data_consumer_ids,
    )

    with_column = set(expected_cons_data_consumer_ids())
    labels = consumer_labels_for_ids([cid for cid in consumer_ids if cid in with_column])
    return [label for label in labels.values() if label in df.columns]


def _thermal_kw(
    profile: dict, slots: list[datetime], *, csv_ids: set[str], milp_ids: set[str]
) -> list[float]:
    """Modeled kW of air conditioning and unplanned heat pump with the weather of ``slots``.

    The measurement holds the weather that really was, so the model runs with the archive
    weather of the measured hours. When the archive cannot be reached, the reference year that
    the live plan uses anyway takes its place, with a warning (maintainer decision 2026-12-26).
    """
    from data.modeled_climate import ModeledClimateContext
    from house_config.house_cooling import cooling_consumer
    from house_config.planning_flex_bridge import thermal_hourly_overlay
    from optimizer.thermal_live_solar import _profile_with_geo

    weather_loads = cooling_consumer(profile) is not None or any(
        consumer.get("type") == "thermal_annual"
        and str(consumer["id"]) not in csv_ids | milp_ids
        for consumer in profile.get("consumers", [])
    )
    if not weather_loads:
        return [0.0] * len(slots)
    skip = {"skip_consumer_ids": csv_ids, "milp_flex_thermal_ids": milp_ids}
    climate = ModeledClimateContext.for_house_profile(_profile_with_geo(profile), kwp=0.0)
    try:
        with fetch_budget(_CLIMATE_FETCH_BUDGET_S):
            return thermal_hourly_overlay(profile, slots, climate=climate, **skip)
    except (ApiUnreachableError, FetchBudgetExceeded, requests.RequestException) as exc:
        logger.warning(
            "Verbrauchsprofile: Archivwetter der gemessenen Stunden nicht ladbar (%s) – "
            "Klimaanlage und nicht gesteuerte Wärmepumpe werden mit dem Referenzjahr aus der "
            "Grundlast herausgerechnet (ungenauer, bis die Profile neu berechnet werden).",
            exc,
        )
    return thermal_hourly_overlay(profile, slots, **skip)
