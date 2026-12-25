"""Release of the published setpoints when nobody plans any more (Loxone and Home Assistant).

Both hubs poll ``status.json`` and keep the last value, so a forced charge stays in place for
as long as Earnie serves it. Two cases need a release while the daemon runs:

- **Silent:** the user switched to Silent mode. The last setpoints are released once; on Home
  Assistant ``status.json`` then serves the heartbeat only.
- **No cycle:** no setpoints were dispatched for ``MAX_HOLD_SEC`` (e.g. no SoC, repeated
  errors). The setpoints are released once; the next completed cycle takes over again.

Released means: battery Automatik without forced power, limits at their maximum, no
curtailment, heat pump in normal operation (the values of the HA package's watchdog,
``MODE_FAIL_SAFE_VALUES``). EV setpoints, the enables and the battery's minimum SoC stay as
they are: a charging EV goes on, and heating is not blocked. OpenEMS drops held setpoints by
itself (``openems_setpoint_hold``).

``release_not_renewed`` does the same for a battery that a completed cycle no longer controls
(now ``read_only``, a binding removed, another battery in the Live scenario): released once, and
taken out of ``status.json`` after the hub fetched it.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

from integrations.ehal_live_ref import live
from integrations.openems_setpoint_hold import MAX_HOLD_SEC

logger = logging.getLogger("integrations.ehal_live")

RELEASE_FILENAME = "setpoint_release.json"
# A failed release is tried again after this time.
RETRY_SEC = 60.0
# Home Assistant polls every 10 s by default. The released values stay readable for at least
# this long and this many polls before ``status.json`` drops them in Silent mode.
SERVE_MIN_SEC = 60.0
SERVE_MIN_POLLS = 4

_LIMIT_KINDS = (
    "set_ess_mode",
    "set_ess_active_power",
    "set_ess_charge_power_limit",
    "set_ess_discharge_power_limit",
)
_EXPORT_KIND = "set_grid_export_power_limit"


def silent_now() -> bool:
    """Silent mode, also when it was switched on after the last cycle loaded the config."""
    from settings.system_settings import silent_mode_switched_on

    return bool(live.config.is_loxone_silent_mode()) or silent_mode_switched_on(
        live.config.LOCAL_SETTINGS_JSON_PATH
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _marker_path() -> str:
    from runtime_store.persist_paths import runtime_path

    return runtime_path(RELEASE_FILENAME)


def _load_marker() -> dict[str, Any]:
    """Last release; empty when there was none or the file is damaged (then release again)."""
    try:
        with open(_marker_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        datetime.fromisoformat(data["released_at"])
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("%s nicht lesbar (%s) — Sollwerte werden neu freigegeben.", RELEASE_FILENAME, exc)
        return {}
    return data


def _save_marker(marker: dict[str, Any]) -> None:
    path = _marker_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(marker, handle)
    os.replace(tmp, path)


def _published_after(released_at: str) -> bool:
    """Whether a setpoint was published after ``released_at`` (empty: any setpoint at all)."""
    from integrations.ehal_write import load_published_records

    # Both stamps are UTC ISO texts of the same format.
    return any(rec["published_at"] > released_at for rec in load_published_records().values())


class SetpointRelease:
    """Decides when to release; ``tick`` runs in the signal thread, ``dispatching`` in the cycle."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._writing = threading.Lock()
        self._last_dispatch = clock()
        self._released = False
        self._retry_at = 0.0
        self._served = 0

    @contextmanager
    def dispatching(self) -> Iterator[None]:
        """Around the setpoint writes of a cycle: no release in between, and the time restarts."""
        with self._writing:
            yield
            self._last_dispatch = self._clock()
            self._released = False

    def tick(self) -> None:
        """Release when due. Never waits for a cycle that is writing."""
        from runtime_store.shadow.mode import is_shadow_mode

        if live.is_openems_backend() or is_shadow_mode() or self._clock() < self._retry_at:
            return
        if not self._writing.acquire(blocking=False):
            return
        try:
            reason = self._due()
            if reason is None:
                return
            self._retry_at = self._clock() + RETRY_SEC
            release_setpoints(reason)
            self._retry_at = 0.0
            self._released = True
            self._served = 0
        finally:
            self._writing.release()

    def _due(self) -> str | None:
        if silent_now():
            if _published_after(_load_marker().get("released_at", "")):
                return "Silent-Modus eingeschaltet"
            return None
        if self._released or self._clock() - self._last_dispatch <= MAX_HOLD_SEC:
            return None
        if not _published_after(""):
            return None
        return f"seit {MAX_HOLD_SEC / 60:.0f} Minuten kein vollständiger Durchlauf"

    def serve_setpoints(self) -> bool:
        """Whether ``status.json`` still carries setpoints for Home Assistant (one call = one poll)."""
        if not silent_now():
            return True
        marker = _load_marker()
        released_at = marker.get("released_at", "")
        if not released_at or _published_after(released_at):
            return True  # the release is still to come
        if marker.get("delivered"):
            return False
        self._served += 1
        age = _utc_now() - datetime.fromisoformat(released_at)
        if self._served >= SERVE_MIN_POLLS and age >= timedelta(seconds=SERVE_MIN_SEC):
            _save_marker({**marker, "delivered": True})
        return True


def release_setpoints(reason: str) -> None:
    """Publish the safe values once for every setpoint that was published before."""
    from ehal.qualified_ids import field_kind
    from integrations.ehal_write import load_published

    logger.warning(
        "Sollwerte werden freigegeben (%s): Batterie Automatik, keine erzwungene Leistung, "
        "Wärmepumpe Normalbetrieb. E-Auto und Freigaben bleiben unverändert.",
        reason,
    )
    published = load_published()
    # The fixed values first: they need neither live limits nor a complete config.
    _release_modes(published)
    kinds = {field_kind(qid) for qid in published}
    if kinds & {*_LIMIT_KINDS, _EXPORT_KIND}:
        _release_battery_limits(export=_EXPORT_KIND in kinds)
    if "set_inv_ac_power_limit" in kinds:
        live.write_inv_ac_limits_from_plan(plant_curtail_kw=0.0)
    _save_marker({"released_at": _utc_now().isoformat(), "reason": reason, "delivered": False})


def _release_modes(published: dict[str, float]) -> None:
    from ehal.ess_fields import ess_field
    from ehal.qualified_ids import field_kind
    from integrations.ehal_live_adapters import ha_boolean_invert
    from integrations.ehal_write import write_field
    from integrations.ha_carrier_common import MODE_FAIL_SAFE_VALUES, mode_fail_safe_value
    from optimizer.powerstation_writes import _physical_powerstation_ids

    invert = ha_boolean_invert() if live.is_ha_backend() else {}
    # Idle powerstation: no charging (the value of every cycle without a plan for it).
    idle_charge = {
        ess_field(ps_id, "set_ess_charge_power_limit") for ps_id in _physical_powerstation_ids()
    }
    for qid in published:
        kind = field_kind(qid)
        if kind in MODE_FAIL_SAFE_VALUES:
            write_field(qid, mode_fail_safe_value(qid, {}, invert))
        elif kind in ("set_ess_mode", "set_ess_active_power") or qid in idle_charge:
            write_field(qid, 0.0)


def _release_battery_limits(*, export: bool) -> None:
    """House battery Automatik with its full limits, as the daemon start writes it."""
    from integrations.ehal_live_startup import StartupEssLimitsMissing
    from settings.ess_limits_resolve import apply_effective_ess_limits

    battery_params = live.config.get_battery_params()
    try:
        telemetry = live._startup_ess_limit_telemetry(battery_params)
    except StartupEssLimitsMissing as exc:
        logger.warning("Lade-/Entladegrenzen bleiben auf dem letzten Wert: %s", exc)
        return
    extra: dict[str, Any] = {"export_cap_kw": None} if export else {}
    if live.is_ha_backend():
        error, _records = live.write_ess_setpoints_from_control(0, 0.0, telemetry=telemetry, **extra)
        if error is not None:
            raise RuntimeError(f"ESS-Sollwerte nicht freigegeben: {error}")
        return
    # Target SoC 99 as the optimizer's Automatik; 0 would ask to discharge to empty.
    live.write_huawei_modbus_states(
        0,
        0.0,
        99.0,
        battery_params=apply_effective_ess_limits(battery_params, telemetry=telemetry),
        **extra,
    )


def release_not_renewed(cycle_mark: str) -> None:
    """Release battery setpoints this cycle did not write again, then drop them.

    ``cycle_mark``: UTC ISO time at which the cycle began to write.
    """
    from ehal.ess_fields import parse_ess_entity_scoped
    from integrations.ehal_write import (
        load_published_records,
        published_fetched_at,
        remove_published,
        write_field,
    )
    from optimizer.powerstation_writes import _physical_powerstation_ids

    batteries: dict[str, dict] | None = None
    for qid, record in load_published_records().items():
        battery_id, kind = parse_ess_entity_scoped(qid) or ("", "")
        if kind not in _LIMIT_KINDS or record["published_at"] >= cycle_mark:
            continue
        if battery_id in _physical_powerstation_ids():
            continue  # written before the cycle mark, every cycle
        if batteries is None:
            batteries = _batteries_by_id()
        neutral = _neutral_battery_value(kind, batteries.get(battery_id))
        if neutral is not None and record["value"] != neutral:
            logger.warning(
                "%s wird nicht mehr geplant (Batterie nur gelesen, abgewählt oder Signal "
                "entfernt) — einmalig freigegeben: %s.",
                qid,
                neutral,
            )
            write_field(qid, neutral)
        elif neutral is None or (published_fetched_at() or "") > record["published_at"]:
            remove_published(qid)


def _batteries_by_id() -> dict[str, dict]:
    from house_config.ess_bindings import mappable_batteries

    return {str(bat.get("id") or "").strip(): bat for bat in mappable_batteries()}


def _neutral_battery_value(kind: str, battery: dict | None) -> float | None:
    """Value that releases ``kind``; ``None`` for a limit of a battery that no longer exists."""
    from ehal.field_registry import require_loxone_write

    if kind in ("set_ess_mode", "set_ess_active_power"):
        return 0.0
    key = "max_charge_power_kw" if kind == "set_ess_charge_power_limit" else "max_discharge_power_kw"
    max_kw = (battery or {}).get(key)
    if max_kw is None:
        return None
    max_w = float(max_kw) * 1000.0
    return max_w if live.is_ha_backend() else float(require_loxone_write(kind, max_w))


# One instance per process: the cycle, the signal thread and the HTTP server share it.
RELEASE = SetpointRelease()
