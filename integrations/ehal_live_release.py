"""Release of the published setpoints in Silent mode or without a planning cycle (Loxone, HA, MQTT)."""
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
# [s]
RETRY_SEC = 60.0
# [s]
SERVE_MIN_SEC = 60.0
SERVE_MIN_POLLS = 4
# [s]
STOP_WAIT_SEC = 3.0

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


def mqtt_unconfirmed() -> bool:
    """True with MQTT while setpoints are not allowed, also when that changed after the last cycle."""
    from runtime_store.ehal_setup import mqtt_deselected
    from settings.system_settings import load_local_settings_document, load_mqtt_setpoints_confirmed

    if not live.is_mqtt_backend():
        return False
    if mqtt_deselected():
        return True
    path = live.config.LOCAL_SETTINGS_JSON_PATH
    return not load_mqtt_setpoints_confirmed(load_local_settings_document(path), path)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _marker_path() -> str:
    from runtime_store.persist_paths import runtime_path

    return runtime_path(RELEASE_FILENAME)


def _load_marker() -> dict[str, Any]:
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
    from integrations.ehal_write import load_published_records

    return any(rec["published_at"] > released_at for rec in load_published_records().values())


class SetpointRelease:
    """Decides when the published setpoints are released."""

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

        if not self._backend_reads_ledger() or is_shadow_mode() or self._clock() < self._retry_at:
            return
        if self._no_permission() or not self._writing.acquire(blocking=False):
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

    @staticmethod
    def _no_permission() -> bool:
        return mqtt_unconfirmed() or live.config.awaits_mqtt_confirmation()

    @staticmethod
    def _backend_reads_ledger() -> bool:
        return not live.is_openems_backend()

    def release_before_stop(self) -> bool:
        """Release the setpoints because the service ends; False when none may be sent."""
        if self._no_permission():
            return False
        if not _published_after(_load_marker().get("released_at", "")):
            return True
        if not self._writing.acquire(timeout=STOP_WAIT_SEC):
            logger.warning("Sollwerte beim Beenden nicht freigegeben: ein Schreibvorgang läuft noch.")
            return False
        try:
            release_setpoints("der Optimierer-Dienst wird beendet")
            return True
        finally:
            self._writing.release()

    @staticmethod
    def sends_to_broker(all_confirmed: Callable[[], bool]) -> bool:
        """Whether setpoints go to the MQTT broker; in Silent mode only the released ones, until confirmed."""
        if SetpointRelease._no_permission():
            return False
        if not silent_now():
            return True
        marker = _load_marker()
        released_at = marker.get("released_at", "")
        if not released_at or marker.get("delivered") or _published_after(released_at):
            return False
        age = _utc_now() - datetime.fromisoformat(released_at)
        if age >= timedelta(seconds=SERVE_MIN_SEC) and all_confirmed():
            _save_marker({**marker, "delivered": True})
        return True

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
            return True
        if marker.get("delivered"):
            return False
        self._served += 1
        age = _utc_now() - datetime.fromisoformat(released_at)
        if self._served >= SERVE_MIN_POLLS and age >= timedelta(seconds=SERVE_MIN_SEC):
            _save_marker({**marker, "delivered": True})
        return True


def release_setpoints(reason: str) -> None:
    """Publish the safe battery, export, inverter and mode values for the setpoints published before."""
    from ehal.qualified_ids import field_kind
    from integrations.ehal_write import load_published

    logger.warning(
        "Sollwerte werden freigegeben (%s): Batterie Automatik, keine erzwungene Leistung, "
        "Wärmepumpe Normalbetrieb. E-Auto und Freigaben bleiben unverändert.",
        reason,
    )
    published = load_published()
    _release_modes(published)
    kinds = {field_kind(qid) for qid in published}
    if kinds & {*_LIMIT_KINDS, _EXPORT_KIND}:
        _release_battery_limits(export=_EXPORT_KIND in kinds)
    if "set_inv_ac_power_limit" in kinds:
        mark = _utc_now().isoformat()
        live.write_inv_ac_limits_from_plan(plant_curtail_kw=0.0)
        _release_inverter_limits(mark)
    _save_marker({"released_at": _utc_now().isoformat(), "reason": reason, "delivered": False})


def _release_modes(published: dict[str, float]) -> None:
    from ehal.ess_fields import ess_field
    from ehal.qualified_ids import field_kind
    from integrations.ehal_live_adapters import ha_boolean_invert
    from integrations.ehal_write import write_field
    from integrations.ha_carrier_common import MODE_FAIL_SAFE_VALUES, mode_fail_safe_value
    from optimizer.powerstation_writes import _physical_powerstation_ids

    invert = ha_boolean_invert() if live.is_ha_backend() else {}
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
    from integrations.ehal_live_startup import StartupEssLimitsMissing
    from settings.ess_limits_resolve import apply_effective_ess_limits

    battery_params = live.config.get_battery_params()
    try:
        telemetry = live._startup_ess_limit_telemetry(battery_params)
    except StartupEssLimitsMissing as exc:
        logger.warning("Lade-/Entladegrenzen bleiben auf dem letzten Wert: %s", exc)
        return
    extra: dict[str, Any] = {"export_cap_kw": None} if export else {}
    if live.is_ehal_push_backend():
        error, _records = live.write_ess_setpoints_from_control(0, 0.0, telemetry=telemetry, **extra)
        if error is not None:
            raise RuntimeError(f"ESS-Sollwerte nicht freigegeben: {error}")
        return
    live.require_loxone_backend()
    live.write_huawei_modbus_states(
        0,
        0.0,
        99.0,
        battery_params=apply_effective_ess_limits(battery_params, telemetry=telemetry),
        **extra,
    )


def release_not_renewed(cycle_mark: str) -> None:
    """Release and then drop battery setpoints and inverter limits not rewritten since ``cycle_mark`` (UTC ISO)."""
    from ehal.ess_fields import parse_ess_entity_scoped
    from integrations.ehal_write import (
        fetched_since_published,
        load_published_records,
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
            continue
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
        elif neutral is None or fetched_since_published(qid, record["published_at"]):
            remove_published(qid)
    _release_inverter_limits(cycle_mark, drop=True)


def _release_inverter_limits(mark: str, *, drop: bool = False) -> None:
    from ehal.inverter_fields import parse_inv_entity_scoped
    from integrations.ehal_live_inv import released_inv_limit
    from integrations.ehal_write import (
        fetched_since_published,
        load_published_records,
        remove_published,
        write_field,
    )

    for qid, record in load_published_records().items():
        inverter_id, _kind = parse_inv_entity_scoped(qid) or ("", "")
        if not inverter_id or record["published_at"] >= mark:
            continue
        released = released_inv_limit(inverter_id)
        if record["value"] != released:
            logger.warning(
                "%s wird nicht mehr geplant (Wechselrichter nur gelesen, abgewählt oder Signal "
                "entfernt) — einmalig freigegeben: %s.",
                qid,
                released,
            )
            write_field(qid, released)
        elif drop and fetched_since_published(qid, record["published_at"]):
            remove_published(qid)


def _batteries_by_id() -> dict[str, dict]:
    from house_config.ess_bindings import mappable_batteries

    return {str(bat.get("id") or "").strip(): bat for bat in mappable_batteries()}


def _neutral_battery_value(kind: str, battery: dict | None) -> float | None:
    from ehal.field_registry import require_loxone_write

    if kind in ("set_ess_mode", "set_ess_active_power"):
        return 0.0
    key = "max_charge_power_kw" if kind == "set_ess_charge_power_limit" else "max_discharge_power_kw"
    max_kw = (battery or {}).get(key)
    if max_kw is None:
        return None
    max_w = float(max_kw) * 1000.0
    if live.is_ehal_push_backend():
        return max_w
    live.require_loxone_backend()
    return float(require_loxone_write(kind, max_w))


RELEASE = SetpointRelease()
