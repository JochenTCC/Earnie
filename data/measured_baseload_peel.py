"""Takes the loads the live plan adds again out of the measured base load."""
from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd
import requests

import config
from opendata import FetchBudgetExceeded, fetch_budget
from opendata.http import ApiUnreachableError

logger = logging.getLogger(__name__)

_CLIMATE_FETCH_BUDGET_S = 60.0


def peel_loads_added_by_plan(df: pd.DataFrame) -> pd.DataFrame:
    """``df`` with measured ``BaseLoad`` [kW] minus the loads the live plan adds; may be negative."""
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
    from house_config.consumption_csv import consumer_uses_profile_csv

    return {
        str(consumer.get("id") or "")
        for consumer in profile.get("consumers", [])
        if consumer_uses_profile_csv(consumer)
    }


def _plan_added_ids(profile: dict, milp_ids: set[str]) -> list[str]:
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
