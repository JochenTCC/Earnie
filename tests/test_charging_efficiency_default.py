"""One default charging efficiency (0.90) for runtime, schema, house profile and Loxone import."""

from __future__ import annotations

from house_config.ev_profile import normalize_ev_charging_schedule
from house_config.profile_schema_defaults import ev_schedule_default
from integrations import loxone_greenfield_import
from settings.flexible_consumers import charging_efficiency


def test_default_charging_efficiency_is_the_same_everywhere() -> None:
    assert charging_efficiency({}) == 0.90
    assert ev_schedule_default("charging_efficiency") == 0.90
    assert loxone_greenfield_import._DEFAULT_EV_SCHEDULE["charging_efficiency"] == 0.90


def test_loaded_house_profile_without_a_value_gets_the_default() -> None:
    day = {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0}
    assert normalize_ev_charging_schedule({"weekday": day})["charging_efficiency"] == 0.90
