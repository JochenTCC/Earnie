"""Bounded EHAL write-test helpers (EHAL-Com Schreibtest).

Safe probes and optional tiny ``set_ess_active_power`` with clamps, silent gate,
read-after-write roundtrip, and restore to Automatik / EVCS 0 A.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

import config
from ehal import EhalWriteError
from integrations import ehal_live
from integrations.ehal_write_test_bounds import (
    ACTIVE_POWER_MAX_ABS_W,
    DEFAULT_EVCS_PROBE_CAP_A,
    DEFAULT_ROUNDTRIP_WAIT_S,
    FORCE_ESS_ACTIVE_POWER,
    SAFE_PROBE_FIELDS,
    WriteTestClampError,
    canonical_probe_field,
    clamp_probe_value,
    expected_loxone_wire_value,
    probe_kind,
    probe_value_bounds,
    read_back_tolerance,
    values_match,
)
from integrations.ehal_write_test_soft_fields import restore_neutral_setpoints
from integrations.ehal_write_probes import (  # noqa: F401  (re-exported)
    WriteTestBatchError,
    _dispatch_probe_writes,
    _ha_mapped_targets,
    _loxone_mapped_targets,
    _loxone_probe_wire_value,
    _marker_for_probe_field,
    _openems_mapped_targets,
    _publish_id_for_probe,
    _write_entity_scoped_probes,
    _write_flex_enable_probes,
    _write_loxone_mapped_probes,
    allowed_probe_fields,
    build_probe_setpoint,
    build_probes_setpoint,
    clamp_probe_values,
    default_ev_nominal_a,
)
from integrations.ehal_write_readback import (  # noqa: F401  (re-exported)
    _coerce_ess_mode_echo,
    _read_back_ha,
    _read_back_ha_push,
    _read_back_loxone,
)

logger = logging.getLogger(__name__)

# Re-export bounds API for callers / tests.
__all__ = [
    "ACTIVE_POWER_MAX_ABS_W",
    "DEFAULT_EVCS_PROBE_CAP_A",
    "DEFAULT_ROUNDTRIP_WAIT_S",
    "FORCE_ESS_ACTIVE_POWER",
    "SAFE_PROBE_FIELDS",
    "BatchRoundtripResult",
    "RoundtripResult",
    "RoundtripStatus",
    "WriteTestBatchError",
    "WriteTestClampError",
    "WriteTestSilentError",
    "allowed_probe_fields",
    "assert_writes_allowed",
    "build_probe_setpoint",
    "build_probes_setpoint",
    "canonical_probe_field",
    "clamp_probe_value",
    "default_ev_nominal_a",
    "expected_loxone_wire_value",
    "looks_like_housesim",
    "mapped_write_targets",
    "probe_kind",
    "probe_value_bounds",
    "read_back",
    "restore_safe_setpoints",
    "roundtrip",
    "roundtrip_batch",
    "values_match",
    "write_probe",
    "write_probes",
    "writes_allowed",
]


class RoundtripStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    PARTIAL = "partial"
    WRITE_ERROR = "write_error"
    SILENT = "silent"


@dataclass(frozen=True)
class RoundtripResult:
    status: RoundtripStatus
    field: str
    written: Any
    read_back: Any | None
    message: str
    write_error: EhalWriteError | None = None


@dataclass(frozen=True)
class BatchRoundtripResult:
    status: RoundtripStatus
    written: dict[str, Any]
    echoes: dict[str, Any | None]
    message: str
    field_results: tuple[RoundtripResult, ...]
    write_error: EhalWriteError | None = None


class WriteTestSilentError(RuntimeError):
    """Raised when Silent mode blocks a write-test."""


def writes_allowed() -> bool:
    """True when Silent mode is off (same gate as daemon southbound writes)."""
    return not bool(config.is_silent_mode())


def assert_writes_allowed() -> None:
    if not writes_allowed():
        raise WriteTestSilentError(
            "Silent-Modus aktiv — Schreibtest blockiert. "
            "Silent auf Optimierer-Dienst / Statusleiste ausschalten."
        )


def mapped_write_targets() -> dict[str, str]:
    """Live-write field id → backend address (entity / qualified ID / channel)."""
    if ehal_live.is_ha_backend():
        return _ha_mapped_targets()
    if ehal_live.is_openems_backend():
        return _openems_mapped_targets()
    return _loxone_mapped_targets()


















def write_probes(
    values: dict[str, Any],
    *,
    force_ess_active: bool = False,
    max_power_kw: float | None = None,
    ev_nominal_a: float | None = None,
) -> tuple[EhalWriteError | None, dict[str, Any]]:
    """Write clamped probes (adapter + entity-scoped / flex qualified-ID paths)."""
    assert_writes_allowed()
    if max_power_kw is None:
        max_power_kw = float(config.get_battery_params().get("max_power_kw") or 0.0)
    if ev_nominal_a is None:
        ev_nominal_a = default_ev_nominal_a()
    clamped = clamp_probe_values(
        values,
        max_power_kw=float(max_power_kw),
        ev_nominal_a=ev_nominal_a,
        force_ess_active=force_ess_active,
    )
    error = _dispatch_probe_writes(clamped)
    if error is not None:
        ehal_live.persist_write_error(error)
    else:
        ehal_live.clear_write_error()
    return error, clamped
















def write_probe(
    field: str,
    value: Any,
    *,
    force_ess_active: bool = False,
    max_power_kw: float | None = None,
    ev_nominal_a: float | None = None,
) -> EhalWriteError | None:
    """Write one clamped probe field via the active EHAL adapter."""
    error, _clamped = write_probes(
        {field: value},
        force_ess_active=force_ess_active,
        max_power_kw=max_power_kw,
        ev_nominal_a=ev_nominal_a,
    )
    return error


def read_back(field: str) -> Any | None:
    """Best-effort echo of the written setpoint; None when no readable echo."""
    if ehal_live.is_ha_backend():
        return _read_back_ha(field)
    if ehal_live.is_openems_backend():
        return None
    return _read_back_loxone(field)










def roundtrip(
    field: str,
    value: Any,
    *,
    force_ess_active: bool = False,
    wait_s: float = DEFAULT_ROUNDTRIP_WAIT_S,
    restore: bool = True,
    max_power_kw: float | None = None,
    ev_nominal_a: float | None = None,
) -> RoundtripResult:
    """Write → wait → read-back → optional restore (single field)."""
    batch = roundtrip_batch(
        {field: value},
        force_ess_active=force_ess_active,
        wait_s=wait_s,
        restore=restore,
        max_power_kw=max_power_kw,
        ev_nominal_a=ev_nominal_a,
    )
    if batch.field_results:
        return batch.field_results[0]
    return RoundtripResult(
        status=batch.status,
        field=canonical_probe_field(field),
        written=value,
        read_back=None,
        message=batch.message,
        write_error=batch.write_error,
    )


def _clamp_fail_result(values: dict[str, Any], exc: WriteTestClampError) -> BatchRoundtripResult:
    return BatchRoundtripResult(
        status=RoundtripStatus.FAIL,
        written=dict(values),
        echoes={},
        message=str(exc),
        field_results=(),
    )


def _write_wait_read_back(
    values: dict[str, Any],
    *,
    force_ess_active: bool,
    wait_s: float,
    max_power_kw: float,
    ev_nominal_a: float | None,
) -> BatchRoundtripResult:
    """Clamp + write the batch → wait → per-field read-back (no restore).

    Raises ``WriteTestClampError`` / ``WriteTestBatchError`` before anything is written;
    any other exception may come after a write.
    """
    error, clamped = write_probes(
        values,
        force_ess_active=force_ess_active,
        max_power_kw=max_power_kw,
        ev_nominal_a=ev_nominal_a,
    )
    if error is not None:
        return BatchRoundtripResult(
            status=RoundtripStatus.WRITE_ERROR,
            written=clamped,
            echoes={},
            message=str(error.get("message") or error),
            field_results=(),
            write_error=error,
        )

    if wait_s > 0:
        time.sleep(float(wait_s))

    field_results: list[RoundtripResult] = []
    echoes: dict[str, Any | None] = {}
    for field, written in clamped.items():
        echo, result = _roundtrip_read_back(field, written)
        echoes[field] = echo
        field_results.append(result)

    parts = [row.message for row in field_results]
    return BatchRoundtripResult(
        status=_batch_overall_status(field_results),
        written=clamped,
        echoes=echoes,
        message=" · ".join(parts) if parts else "Roundtrip ohne Felder.",
        field_results=tuple(field_results),
    )


def _restore_after_abort(exc: BaseException) -> None:
    """Restore safe setpoints while ``exc`` propagates; a failing restore never hides ``exc``."""
    logger.warning(
        "Write-test aborted (%s: %s) — restoring safe setpoints (Automatik / EVCS 0 A).",
        type(exc).__name__,
        exc,
    )
    try:
        restore_safe_setpoints()
    except Exception:  # noqa: BLE001 - original exception must propagate; logged loudly
        logger.critical(
            "Write-test restore FAILED after %s — forced write-test setpoints may still be "
            "active on the plant. Check the plant and restore Automatik / EVCS 0 A by hand.",
            type(exc).__name__,
            exc_info=True,
        )


def _roundtrip_read_back(field: str, written: Any) -> tuple[Any | None, RoundtripResult]:
    """Ein Feld zurücklesen und als (Echo, RoundtripResult) bewerten."""
    echo: Any | None = None
    try:
        echo = read_back(field)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Write-test read-back failed for %s: %s", field, exc)
        echo = None
    if echo is None:
        backend_hint = (
            "Miniserver-Callback fehlt oder Wert nicht im Publish-Ledger."
            if not ehal_live.is_ha_backend() and not ehal_live.is_openems_backend()
            else "kein lesbares Echo."
        )
        return echo, RoundtripResult(
            status=RoundtripStatus.PARTIAL,
            field=field,
            written=written,
            read_back=None,
            message=f"{field}: Schreiben OK, aber {backend_hint}",
        )
    if values_match(written, echo, abs_tol=read_back_tolerance(field)):
        return echo, RoundtripResult(
            status=RoundtripStatus.PASS,
            field=field,
            written=written,
            read_back=echo,
            message=f"{field}: Roundtrip OK.",
        )
    return echo, RoundtripResult(
        status=RoundtripStatus.FAIL,
        field=field,
        written=written,
        read_back=echo,
        message=(
            f"{field}: Mismatch — geschrieben {written!r}, "
            f"gelesen {echo!r}."
        ),
    )


def _batch_overall_status(field_results: list[RoundtripResult]) -> RoundtripStatus:
    """Gesamtstatus in Vorrangfolge FAIL → PARTIAL → PASS."""
    statuses = {row.status for row in field_results}
    if RoundtripStatus.FAIL in statuses:
        return RoundtripStatus.FAIL
    if RoundtripStatus.PARTIAL in statuses:
        return RoundtripStatus.PARTIAL
    return RoundtripStatus.PASS


def roundtrip_batch(
    values: dict[str, Any],
    *,
    force_ess_active: bool = False,
    wait_s: float = DEFAULT_ROUNDTRIP_WAIT_S,
    restore: bool = True,
    max_power_kw: float | None = None,
    ev_nominal_a: float | None = None,
) -> BatchRoundtripResult:
    """Write many fields in one setpoint → wait → per-field read-back → optional restore.

    With ``restore=True`` the safe setpoints are restored once a write may have happened —
    also when the write, the wait or the read-back raises (incl. Streamlit
    ``StopException`` / ``RerunException``); that exception still propagates.
    """
    if not writes_allowed():
        return BatchRoundtripResult(
            status=RoundtripStatus.SILENT,
            written=dict(values),
            echoes={},
            message="Silent-Modus aktiv — kein Schreibtest.",
            field_results=(),
        )
    if max_power_kw is None:
        max_power_kw = float(config.get_battery_params().get("max_power_kw") or 0.0)
    if ev_nominal_a is None:
        ev_nominal_a = default_ev_nominal_a()
    try:
        result = _write_wait_read_back(
            values,
            force_ess_active=force_ess_active,
            wait_s=wait_s,
            max_power_kw=float(max_power_kw),
            ev_nominal_a=ev_nominal_a,
        )
    except WriteTestClampError as exc:
        return _clamp_fail_result(values, exc)  # raised before any write: no restore
    except WriteTestSilentError:
        raise  # Silent switched on before the write: nothing written, restore must not write
    except WriteTestBatchError:
        raise  # batch rejected by up-front validation: nothing written, no restore
    except BaseException as exc:
        if restore:
            _restore_after_abort(exc)
        raise
    if restore:
        restore_safe_setpoints()
    return result


def restore_safe_setpoints() -> None:
    """Push Automatik + EVCS 0 A and the neutral heat pump, enable and target SoC values.

    Does not re-check Silent (caller already gated). The neutral values go out first: they
    only need the publish ledger, so a hub error in the push does not leave them set.
    """
    restore_neutral_setpoints()
    if ehal_live.is_ehal_network_backend():
        ehal_live._push_safe_setpoints_network()
    else:
        ehal_live._push_safe_setpoints_loxone()


def looks_like_housesim() -> bool:
    """Soft hint for UI caption (no hard block)."""
    try:
        adapter_id = str(getattr(ehal_live.get_adapter().cfg, "adapter_id", "") or "")
    except (ValueError, OSError, AttributeError):
        adapter_id = str(config.get("EHAL_ADAPTER_ID") or "")
    lowered = adapter_id.lower()
    if "house_sim" in lowered or "housesim" in lowered:
        return True
    base = str(config.get("EHAL_HA_BASE_URL") or "").lower()
    return "house_sim" in base or "housesim" in base
