"""Environment variables: EARNIE_* only (no ENERGY_OPTIMIZER_* fallback)."""
from __future__ import annotations

import os
from datetime import date, timedelta


def read_env(suffix: str) -> str:
    """Read ``EARNIE_{suffix}`` from the process environment."""
    raw = os.environ.get(f"EARNIE_{suffix}")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    return ""


# Dev-only UI mode key: grid per-phase push logging for device detection (NILM).
DEVICE_DETECTION_MODE = "device_detection"


def requested_ui_mode_keys() -> frozenset[str]:
    """Lower-case keys listed in ``EARNIE_UI_MODES`` (empty when unset)."""
    raw = read_env("UI_MODES")
    return frozenset(part.strip().lower() for part in raw.split(",") if part.strip())


def is_device_detection_enabled() -> bool:
    """True when ``EARNIE_UI_MODES`` lists ``device_detection``.

    Read by UI and daemon (both load ``config/.env``). Off unless listed explicitly;
    the default mode set without the variable never includes it.
    """
    return DEVICE_DETECTION_MODE in requested_ui_mode_keys()


# Dev-only UI mode key: rule-based reference ladder (L1 / L2, "Standard-Regeln") in the SE.
RULE_REFERENCE_MODE = "rule_reference"

# UI mode keys without a page of their own; not offered to users.
HIDDEN_UI_MODE_KEYS = frozenset({DEVICE_DETECTION_MODE, RULE_REFERENCE_MODE})


def is_rule_reference_enabled() -> bool:
    """True when ``EARNIE_UI_MODES`` lists ``rule_reference``.

    Hidden switch for the SE comparison against the Standard-Regeln: the UI then computes
    the ladder runs and shows the headline and the saving column. Off unless listed
    explicitly; the default mode set without the variable never includes it.
    """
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
    """
    Greenfield stays offline until the Live scenario is complete
    (entity refs in backtesting_scenarios.json via Szenarienkonfigurator).
    """
    from ui.setup_readiness import (
        is_live_configuration_complete,
        needs_planning_onboarding,
    )

    if not needs_planning_onboarding():
        return False
    return not is_live_configuration_complete()


def is_effective_offline() -> bool:
    """
    True when live Loxone paths must stay offline: explicit env flag or
    incomplete Live scenario during greenfield onboarding.
    """
    if is_explicit_offline():
        return True
    return is_planning_offline_gated()


CLIMATE_YEAR_SETTLE_DAYS = 7
"""Days until the weather archive holds final values (``opendata.open_meteo.ARCHIVE_SETTLE_DAYS``)."""


def climate_year_is_settled(year: int, today: date) -> bool:
    """The archive has final values for the whole calendar ``year``: from 8 January of the next."""
    return today > date(year, 12, 31) + timedelta(days=CLIMATE_YEAR_SETTLE_DAYS)


def natural_climate_reference_year(today: date) -> int:
    """Last calendar year with settled weather data; it changes on 8 January, not on 1 January."""
    year = today.year - 1
    return year if climate_year_is_settled(year, today) else year - 1


def read_climate_reference_year() -> int | None:
    """``EARNIE_CLIMATE_REFERENCE_YEAR``: the archive year the climate models take as reference instead of
    the last full calendar year (frozen study runs). Unset: None. Anything but a four-digit year fails loud."""
    raw = read_env("CLIMATE_REFERENCE_YEAR")
    if not raw:
        return None
    if not (raw.isdigit() and len(raw) == 4):
        raise ValueError(f"EARNIE_CLIMATE_REFERENCE_YEAR={raw!r} ist kein Jahr (JJJJ).")
    return int(raw)
