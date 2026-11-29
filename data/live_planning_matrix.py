"""Live planning matrix assembly helpers (extracted from profile_manager)."""
from __future__ import annotations

import logging
from datetime import datetime

from data import market_prices
from data import pv_forecast
from data.price_forecast_live import is_extrapolated_source

logger = logging.getLogger(__name__)


def assemble_live_planning_rows(
    market_data: list,
    target_hours: list,
) -> tuple[list, dict[str, list[float]]]:
    """Load forecast vectors and build the optimization matrix with flex columns."""
    from data.profile_manager import (
        _build_optimization_matrix,
        _load_consumption_profile,
        _load_flexible_consumer_hourly_profiles,
        _load_total_consumption_profile,
    )

    logger.info("Matrix-Aufbau: Grundlast-Profil laden …")
    forecast_consumption = _load_consumption_profile(target_hours)
    logger.info("Matrix-Aufbau: Gesamtverbrauchs-Profil laden …")
    forecast_total = _load_total_consumption_profile(target_hours)
    logger.info("Matrix-Aufbau: Flexible Verbraucher-Profile laden …")
    flex_profiles = _load_flexible_consumer_hourly_profiles(target_hours)
    logger.info("Matrix-Aufbau: PV-Prognose laden …")
    forecast_pv_by_system = pv_forecast.get_hourly_pv_forecast_by_system_for_hours(
        target_hours
    )
    forecast_pv_raw_by_system = forecast_pv_by_system
    snow_factors = _snow_factors_for_planning(forecast_pv_by_system)
    if snow_factors:
        from data.pv_snow import apply_snow_factors

        forecast_pv_by_system = apply_snow_factors(
            forecast_pv_by_system, snow_factors, slot_starts=list(target_hours)
        )
        # Series are kW per quarter-hour slot.
        reduced_kwh = 0.25 * sum(
            sum(forecast_pv_raw_by_system[sid]) - sum(forecast_pv_by_system[sid])
            for sid in snow_factors
        )
        logger.info(
            "PV-Schnee-Schalter aktiv: %s (Prognose um %.1f kWh reduziert).",
            ", ".join(
                f"{sid}×{f:g} bis {end:%d.%m. %H:%M}"
                for sid, (f, end) in sorted(snow_factors.items())
            ),
            reduced_kwh,
        )
    forecast_pv = pv_forecast.sum_pv_forecast_by_system(
        forecast_pv_by_system, len(target_hours)
    )
    logger.info("Matrix-Aufbau: Optimierungsmatrix zusammenstellen …")
    optimization_matrix = _build_optimization_matrix(
        market_data,
        forecast_consumption,
        forecast_pv,
        forecast_total_consumption=forecast_total,
        target_hours=target_hours,
    )
    for i, row in enumerate(optimization_matrix):
        row["expected_flex_kw"] = {
            cid: flex_profiles[cid][i]
            for cid in flex_profiles
        }
        if forecast_pv_by_system:
            row["expected_p_pv_by_system"] = {
                sid: float(series[i])
                for sid, series in forecast_pv_by_system.items()
            }
    if snow_factors and optimization_matrix:
        # Raw weather forecast of the current slot: basis of the release check (main.py).
        optimization_matrix[0]["expected_p_pv_by_system_raw"] = {
            sid: float(series[0]) for sid, series in forecast_pv_raw_by_system.items()
        }
    return optimization_matrix, flex_profiles


def _snow_factors_for_planning(
    by_system: dict[str, list[float]],
) -> dict[str, tuple[float, datetime]]:
    """Active snow factor and planned end per configured plane (``data.pv_snow``).

    The planned end is the end of the first frost-free day after the activation day in
    the Open-Meteo forecast, else the safety limit (``pv_snow.planned_ends``).

    Entries for planes without a forecast series (plane removed from the configuration)
    are left out with a warning; the daemon's release check ends them in the same cycle.
    An unreadable state file is logged as ERROR and the forecast stays unscaled; the
    daemon check reports the same error in the run log (``pv_snow.error``) and the
    Monitor panel shows it.
    """
    from zoneinfo import ZoneInfo

    import config
    from data import pv_snow
    from runtime_store import pv_snow_state
    from runtime_store.planning_clock import planning_now

    now = planning_now(ZoneInfo(config.get_planning_timezone()))
    try:
        state = pv_snow_state.load_state()
        ends = pv_snow.planned_ends(state, now=now)
        factors = {
            sid: (float(state["planes"][sid]["factor"]), end)
            for sid, (end, _reason) in ends.items()
        }
    except (ValueError, OSError) as exc:
        logger.error(
            "PV-Schnee-Schalter: Zustand nicht lesbar (%s) — Prognose ungeschaltet.", exc
        )
        return {}
    unknown = sorted(set(factors) - set(by_system))
    for sid in unknown:
        logger.warning(
            "PV-Schnee-Schalter: Fläche '%s' hat keine PV-Prognose — nicht angewendet.",
            sid,
        )
    return {sid: f for sid, f in factors.items() if sid in by_system}


def log_live_flex_horizon(flex_profiles: dict[str, list[float]]) -> None:
    flex_horizon_sums = {
        cid: round(sum(values), 2)
        for cid, values in flex_profiles.items()
        if round(sum(values), 2) > 0.0
    }
    if flex_horizon_sums:
        logger.info(
            "Flex-Profile im Planungshorizont (kWh): %s",
            ", ".join(f"{cid}={kwh}" for cid, kwh in sorted(flex_horizon_sums.items())),
        )
    else:
        logger.warning(
            "Flex-Profile im Planungshorizont sind leer — SoC BL Ziel kann zu hoch sein."
        )


def warn_live_matrix_price_extrapolation(optimization_matrix: list) -> None:
    mirrored_share = market_prices.mirrored_price_share(
        [
            {
                "price_source": row.get("price_source"),
            }
            for row in optimization_matrix
        ]
    )
    extrapolated_share = sum(
        1 for row in optimization_matrix if is_extrapolated_source(row.get("price_source"))
    ) / len(optimization_matrix)
    if extrapolated_share > 0.2:
        print(
            f"[WARN] Preis-Extrapolation: {extrapolated_share:.0%} der {len(optimization_matrix)} "
            "Planungs-Slots ohne Day-Ahead-Preis "
            f"(gespiegelt: {mirrored_share:.0%})."
        )
