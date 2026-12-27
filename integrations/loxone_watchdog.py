"""Prüft Loxone-Steuerwerte gegen den letzten main.py-Durchlauf und korrigiert Abweichungen."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import config
from integrations import loxone_client
from runtime_store import run_state
from settings.ehal_marker_resolve import (
    marker_flex_enable,
    marker_set_evcs_max_current,
    marker_set_evcs_mode,
)

logger = logging.getLogger(__name__)

POWER_TOLERANCE_KW = 0.05


@dataclass(frozen=True)
class LoxoneMismatch:
    io_name: str
    expected: float
    actual: float | None
    corrected: bool
    read_failed: bool


def expected_loxone_snapshot_from_run_state(state: dict[str, Any]) -> dict[str, float] | None:
    """Soll-Zustand aus run_state (bevorzugt gespeichertes loxone_sent)."""
    if not state or not state.get("success"):
        return None

    sent = state.get("loxone_sent")
    if isinstance(sent, dict) and sent:
        return {str(k): float(v) for k, v in sent.items()}

    required = ("mode", "target_power_kw", "target_soc_percent")
    if not all(key in state for key in required):
        logger.warning("run_state ohne loxone_sent und unvollständige Optimierungsdaten")
        return None

    return loxone_client.build_sent_loxone_snapshot(
        int(state["mode"]),
        float(state["target_power_kw"]),
        float(state["target_soc_percent"]),
        state.get("consumer_powers_kw") or {},
        None,
        state.get("consumer_pv_follow") or {},
    )


def _tolerance_for_io(
    io_name: str,
    flex_enable_names: set[str],
    flex_setpoint_names: set[str],
    flex_mode_names: set[str],
) -> float:
    from house_config.ess_bindings import resolve_primary_ess_binding

    if io_name and io_name == resolve_primary_ess_binding("set_ess_mode"):
        return 0.0
    if io_name in flex_enable_names:
        return 0.0
    if io_name in flex_mode_names:
        return 0.0
    if io_name in flex_setpoint_names:
        return POWER_TOLERANCE_KW
    return POWER_TOLERANCE_KW


def _values_match(expected: float, actual: float, tolerance: float) -> bool:
    return abs(expected - actual) <= tolerance


def _restore_via_publish(io_name: str, expected_value: float) -> bool:
    from integrations.ehal_debug_mapping import build_loxone_setpoint_io_index
    from integrations.loxone_writes import _publish_setpoint_traced

    field = str(build_loxone_setpoint_io_index().get(io_name) or "").strip()
    if not field:
        logger.warning(
            "Watchdog: no EHAL field for %s — cannot publish restore", io_name
        )
        return False
    return bool(
        _publish_setpoint_traced(field, float(expected_value), io_name=io_name).success
    )


def verify_and_restore_loxone_states(
    expected: dict[str, float],
) -> list[LoxoneMismatch]:
    """Compare expected values with the publish ledger, re-publish drift; returns the mismatches."""
    from integrations.ehal_write import load_published_records, published_fetched_at

    mismatches: list[LoxoneMismatch] = []
    flex_enable_names = {
        str(marker_flex_enable(c) or "")
        for c in config.get_flexible_consumers(optimizer_only=True)
    }
    flex_enable_names.discard("")
    flex_setpoint_names = {
        str(marker_set_evcs_max_current(c) or "")
        for c in config.get_flexible_consumers(optimizer_only=True)
    }
    flex_setpoint_names.discard("")
    flex_mode_names = {
        str(marker_set_evcs_mode(c) or "")
        for c in config.get_flexible_consumers(optimizer_only=True)
    }
    flex_mode_names.discard("")

    published = load_published_records()
    fetched = published_fetched_at()
    if not fetched:
        logger.warning("Watchdog: no Miniserver status.json callback yet")

    for io_name, expected_value in expected.items():
        if not io_name:
            continue

        qid = _qualified_id_for_watchdog_key(io_name)
        rec = published.get(qid) or published.get(io_name)
        if rec is None:
            corrected = _restore_via_publish(io_name, expected_value)
            mismatches.append(
                LoxoneMismatch(io_name, expected_value, None, corrected, True)
            )
            continue

        actual_value = float(rec["value"])
        tolerance = _tolerance_for_io(
            io_name, flex_enable_names, flex_setpoint_names, flex_mode_names
        )
        if fetched and _values_match(expected_value, actual_value, tolerance):
            continue

        corrected = _restore_via_publish(io_name, expected_value)
        mismatches.append(
            LoxoneMismatch(io_name, expected_value, actual_value, corrected, False)
        )

    return mismatches


def _qualified_id_for_watchdog_key(io_name: str) -> str:
    from integrations.ehal_debug_mapping import build_loxone_setpoint_io_index

    field = str(build_loxone_setpoint_io_index().get(io_name) or "").strip()
    return field or str(io_name).strip()


def run_watchdog_cycle() -> list[LoxoneMismatch]:
    """Ein Prüfdurchlauf: run_state laden, vergleichen, ggf. korrigieren."""
    from integrations.ehal_live import is_loxone_backend
    from runtime_store.shadow.hooks import assert_not_shadow_backend

    assert_not_shadow_backend("loxone_watchdog")
    config.reload_config()
    if not is_loxone_backend():
        logger.info(
            "Backend %s: keine Prüfung, der Watchdog arbeitet nur mit dem Backend Loxone.",
            config.get("EHAL_BACKEND"),
        )
        return []
    state = run_state.load_run_state()
    expected = expected_loxone_snapshot_from_run_state(state or {})
    if not expected:
        logger.info("Kein gültiger main.py-Sollzustand – Prüfung übersprungen")
        return []

    completed = (state or {}).get("completed_at", "?")
    logger.debug("Prüfe %s Loxone-Sollwerte (main.py %s)", len(expected), completed)
    return verify_and_restore_loxone_states(expected)
