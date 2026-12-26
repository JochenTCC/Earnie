"""Environment variables: EARNIE_* only."""
from __future__ import annotations

import os
from datetime import date, timedelta


def read_env(suffix: str) -> str:
    """Read ``EARNIE_{suffix}`` from the process environment."""
    raw = os.environ.get(f"EARNIE_{suffix}")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    return ""


DEVICE_DETECTION_MODE = "device_detection"


def requested_ui_mode_keys() -> frozenset[str]:
    """Lower-case keys listed in ``EARNIE_UI_MODES`` (empty when unset)."""
    raw = read_env("UI_MODES")
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


def is_device_detection_enabled() -> bool:
    """True when ``EARNIE_UI_MODES`` lists ``device_detection``."""
    return DEVICE_DETECTION_MODE in requested_ui_mode_keys()


RULE_REFERENCE_MODE = "rule_reference"

HIDDEN_UI_MODE_KEYS = frozenset({DEVICE_DETECTION_MODE, RULE_REFERENCE_MODE})


def is_rule_reference_enabled() -> bool:
    """True when ``EARNIE_UI_MODES`` lists ``rule_reference``."""
    return RULE_REFERENCE_MODE in requested_ui_mode_keys()


def read_env_or(suffix: str, default: str) -> str:
    value = read_env(suffix)
    return value if value else default


def read_runtime_path() -> str:
    """``EARNIE_RUNTIME_PATH``."""
    return read_env("RUNTIME_PATH")


def read_runtime_path_or(default: str) -> str:
    value = read_runtime_path()
    return value if value else default


def is_truthy(suffix: str) -> bool:
    return read_env(suffix) == "1"


def is_explicit_offline() -> bool:
    """True when EARNIE_OFFLINE is set to ``1``."""
    return is_truthy("OFFLINE")


def is_planning_offline_gated() -> bool:
    """True during greenfield onboarding while the Live scenario is incomplete."""
    from ui.setup_readiness import (
        is_live_configuration_complete,
        needs_planning_onboarding,
    )

    if not needs_planning_onboarding():
        return False
    return not is_live_configuration_complete()


def is_effective_offline() -> bool:
    """True when live Loxone paths must stay offline (env flag or incomplete Live scenario)."""
    if is_explicit_offline():
        return True
    return is_planning_offline_gated()


CLIMATE_YEAR_SETTLE_DAYS = 7


def climate_year_is_settled(year: int, today: date) -> bool:
    """True when the weather archive has final values for the whole calendar ``year``."""
    return today > date(year, 12, 31) + timedelta(days=CLIMATE_YEAR_SETTLE_DAYS)


def natural_climate_reference_year(today: date) -> int:
    """Last calendar year with settled weather data as of ``today``."""
    year = today.year - 1
    return year if climate_year_is_settled(year, today) else year - 1


def read_climate_reference_year() -> int | None:
    """Year from ``EARNIE_CLIMATE_REFERENCE_YEAR``, ``None`` if unset; not a four-digit year raises."""
    raw = read_env("CLIMATE_REFERENCE_YEAR")
    if not raw:
        return None
    if not (raw.isdigit() and len(raw) == 4):
        raise ValueError(f"EARNIE_CLIMATE_REFERENCE_YEAR={raw!r} ist kein Jahr (JJJJ).")
    return int(raw)
