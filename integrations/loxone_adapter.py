"""Loxone Miniserver markers → EHAL documents (schema_version 3 / §C Design C1)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ehal import (
    EHAL_SCHEMA_VERSION,
    EhalCapabilities,
    EhalSetpoint,
    EhalTelemetry,
    EhalWriteError,
    validate_capabilities,
    validate_setpoint,
    validate_telemetry,
    validate_write_error,
)
from ehal.ess_fields import is_plant_flat_ess_field
from ehal.field_catalog import EVCS_MODE_VALUES, SETPOINT_FIELDS
from ehal.field_registry import (
    PLANT_OPTIONAL_READ_FIELDS,
    PLANT_REQUIRED_READ_FIELDS,
    apply_loxone_read,
    loxone_spec,
    require_loxone_write,
)
from ehal.functions import (
    available_functions,
    incomplete_function_fields,
    incomplete_function_messages,
)
from ehal.qualified_ids import qualified_battery_id, qualified_plant_id
from ehal.validate import EhalValidationError
from integrations import loxone_client

logger = logging.getLogger(__name__)


def primary_ess_id_for_plant_read() -> str:
    """Primary house battery id for ESS kinds → entity-scoped exchange IDs."""
    try:
        from house_config.components_store import load_components_document
        from house_config.ess_bindings import live_battery_first
        from house_config.powerstation import ehal_mappable_batteries, primary_house_battery
        from runtime_store.persist_paths import resolve_components_json_path

        path = resolve_components_json_path()
        if path:
            doc = load_components_document(path)
            raw = doc.get("batteries") if isinstance(doc, dict) else []
            mapped = ehal_mappable_batteries(raw if isinstance(raw, list) else [])
            primary = primary_house_battery(live_battery_first(mapped))
            bid = str((primary or {}).get("id") or "").strip()
            if bid:
                return bid
    except Exception:  # noqa: BLE001 — read path must stay usable
        logger.debug("primary ESS id from components failed", exc_info=True)
    try:
        import settings.config as config
        from house_config.powerstation import primary_house_battery

        get_list = getattr(config, "get_battery_params_list", None)
        batteries = get_list() if callable(get_list) else []
        primary = primary_house_battery(
            [b for b in (batteries or []) if isinstance(b, dict)]
        )
        return str((primary or {}).get("id") or "").strip()
    except Exception:  # noqa: BLE001
        logger.debug("primary ESS id from battery params failed", exc_info=True)
        return ""


def exchange_id_for_plant_read(field: str) -> str | None:
    """Exchange QID for a plant telemetry kind; ESS → ``ess.<primary>.<kind>``.

    Returns ``None`` when an ESS kind has no primary house battery (optional
    fields omit; required fields raise in ``_require_field``).
    """
    kind = str(field or "").strip()
    if not kind:
        return None
    if is_plant_flat_ess_field(kind):
        primary = primary_ess_id_for_plant_read()
        if not primary:
            return None
        return qualified_battery_id(primary, kind)
    return qualified_plant_id(kind)


def _components_inverters() -> list:
    """``inverters`` of the components document; empty without a path or on a load error."""
    try:
        from house_config.components_store import load_components_document
        from runtime_store.persist_paths import resolve_components_json_path

        path = resolve_components_json_path()
        if not path:
            return []
        doc = load_components_document(path)
    except Exception:  # noqa: BLE001 — capability probe must stay usable
        return []
    raw = doc.get("inverters") if isinstance(doc, dict) else []
    return raw if isinstance(raw, list) else []


def _inverter_limit_write_map() -> dict[str, str]:
    """Entity-scoped ``inv.{id}.set_inv_ac_power_limit`` → Merker (capability + P5 writes)."""
    from ehal.inverter_fields import binding_address, inv_field

    out: dict[str, str] = {}
    for inv in _components_inverters():
        if not isinstance(inv, dict):
            continue
        inv_id = str(inv.get("id") or "").strip()
        if not inv_id:
            continue
        bindings = inv.get("ehal_bindings")
        bind_map = bindings if isinstance(bindings, dict) else {}
        field = inv_field(inv_id, "set_inv_ac_power_limit")
        addr = binding_address(bind_map, inv_id, "set_inv_ac_power_limit")
        if not addr and field in bind_map:
            addr = field
        if addr:
            out[field] = addr
    return out


@dataclass(frozen=True)
class LoxoneConfig:
    """Write-activation flags (non-empty = wired).

    Plant ESS write flags come from primary-battery entity-scoped
    (``ess.{id}.set_*`` / Q8). EV/export may be Merker titles or qualified
    EHAL IDs. Reads use qualified IDs + the field registry.
    """

    adapter_id: str
    charge_power_name: str = ""
    discharge_power_name: str = ""
    active_power_name: str = ""
    control_cmd_name: str = ""
    # One row per charger: (Kennung in ``evcs.<Kennung>.*``, current marker, mode marker).
    evcs_markers: tuple[tuple[str, str, str], ...] = ()
    grid_export_limit_out_name: str = ""
    ess_source_select_name: str = ""
    timeout_sec: float = 10.0


class LoxoneAdapterError(RuntimeError):
    """Raised when required Loxone marker reads fail."""


def _dict_items(components: dict, key: str) -> list[dict]:
    """Dict entries of ``components[key]`` (non-dict entries dropped)."""
    return [item for item in (components.get(key) or []) if isinstance(item, dict)]


def _attribute_plant_pv(
    doc: dict[str, Any],
    components: dict,
    inverters: list[dict],
    pv_systems: list[dict],
) -> tuple[dict[str, Any], float]:
    """Merge scoped inv/pv Loxone reads; return (working doc, plant AC PV W)."""
    from integrations.pv_attribution import (
        collect_scoped_pv_live_from_bindings,
        derive_plant_pv_ac_w,
        read_scoped_pv_loxone,
        with_attributed_plant_pv,
    )

    scoped = collect_scoped_pv_live_from_bindings(
        components, read_value=read_scoped_pv_loxone
    )
    try:
        out = with_attributed_plant_pv(
            doc,
            scoped_live=scoped,
            inverters=inverters,
            pv_systems=pv_systems,
        )
        from integrations.pv_attribution import scoped_pv_live_from_telemetry

        merged = dict(scoped)
        merged.update(scoped_pv_live_from_telemetry(out))
        plant_pv = derive_plant_pv_ac_w(merged, inverters, pv_systems)
        return out, plant_pv
    except ValueError as exc:
        raise LoxoneAdapterError(str(exc)) from exc


def _utc_ts() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def loxone_battery_kw_to_ehal_w(battery_kw: float) -> float:
    """Loxone battery Merker (kW, ``+`` = discharge) → EHAL sens_ess_power (W, same sign)."""
    spec = loxone_spec("sens_ess_power")
    if spec is None:
        raise KeyError("no loxone conversion for sens_ess_power")
    converted = apply_loxone_read(battery_kw, spec)
    if converted is None:
        raise ValueError(f"loxone sens_ess_power omitted for raw={battery_kw!r}")
    return converted


class LoxoneAdapter:
    """Push inbox / markers ↔ EHAL (§C wire names); reads are registry-driven."""

    def __init__(self, cfg: LoxoneConfig) -> None:
        self.cfg = cfg
        # A function is only usable when all its fields are mapped (ehal.functions).
        write_map = {
            "set_ess_active_power": cfg.active_power_name,
            "set_ess_charge_power_limit": cfg.charge_power_name,
            "set_ess_discharge_power_limit": cfg.discharge_power_name,
            "set_ess_source_select": cfg.ess_source_select_name,
            "set_evcs_max_current": next(
                (current for _cid, current, _mode in cfg.evcs_markers if current), ""
            ),
            "set_grid_export_power_limit": cfg.grid_export_limit_out_name,
        }
        write_map.update(_inverter_limit_write_map())
        # Write-side still uses non-empty names as wired flags.
        functions = available_functions(write_map)
        self._supports_ess_write = "ess_limits" in functions
        self._supports_ess_active = "ess_active" in functions
        self._supports_evcs_current = "evcs_current" in functions
        self._supports_grid_export_limit = "grid_export_limit" in functions
        self._supports_ess_source_select = "ess_source_select" in functions
        self._supports_inv_power_limit = "inverter_limit" in functions
        for message in incomplete_function_messages(write_map):
            logger.warning("Loxone mapping adapter_id=%s: %s", cfg.adapter_id, message)
        self._incomplete_fields = incomplete_function_fields(write_map)
        self._evcs_markers = {cid: (current, mode) for cid, current, mode in cfg.evcs_markers}
        self._last_write_error: EhalWriteError | None = None
        self._last_skipped: list[str] = []
        self._warned_skips: set[str] = set()

    def last_write_error(self) -> EhalWriteError | None:
        return self._last_write_error

    def last_skipped_fields(self) -> list[str]:
        """Setpoint fields of the last write dropped because a function is incomplete."""
        return list(self._last_skipped)

    def _skip(self, field_name: str) -> None:
        # Live trace only for a half-mapped function. Never-configured fields
        # (and unmapped modes) are still not written, but not shown as Übersprungen.
        if field_name in self._incomplete_fields:
            self._last_skipped.append(field_name)
        if field_name not in self._warned_skips:
            self._warned_skips.add(field_name)
            logger.warning(
                "Loxone setpoint %s skipped adapter_id=%s: function not available "
                "(mapping incomplete or not configured)",
                field_name,
                self.cfg.adapter_id,
            )

    def capabilities(self) -> EhalCapabilities:
        doc: dict[str, Any] = {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": _utc_ts(),
            "adapter_id": self.cfg.adapter_id,
            "supports_ess_write": self._supports_ess_write,
            "supports_evcs_current": self._supports_evcs_current,
            "supports_ess_source_select": self._supports_ess_source_select,
            "supports_inv_power_limit": self._supports_inv_power_limit,
        }
        return validate_capabilities(doc)

    def read_telemetry(self) -> EhalTelemetry:
        from integrations.plant_balance import balance_tolerances_from_plant
        from integrations.pv_attribution import (
            load_components_for_attribution,
            load_house_for_attribution,
        )

        house = load_house_for_attribution()
        components = load_components_for_attribution()
        plant = house.get("plant") if isinstance(house.get("plant"), dict) else {}
        batteries = _dict_items(components, "batteries")
        inverters = _dict_items(components, "inverters")
        pv_systems = _dict_items(components, "pv_systems")
        # sens_ess_power comes from Σ ess.{id} (Topology P2), not primary-only.
        required = tuple(
            f for f in PLANT_REQUIRED_READ_FIELDS if f != "sens_ess_power"
        )
        doc: dict[str, Any] = {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": _utc_ts(),
            "adapter_id": self.cfg.adapter_id,
        }
        for field in required:
            doc[field] = self._require_field(field)
        doc, plant_pv_w = _attribute_plant_pv(
            doc, components, inverters, pv_systems
        )
        doc["sens_ess_power"] = self._sum_ess_power_w(batteries, inverters)
        pct, watts = balance_tolerances_from_plant(plant)
        try:
            doc["sens_power_consumers"] = self._read_or_derive_consumers(
                doc,
                plant_pv_w=plant_pv_w,
                tolerance_pct=pct,
                tolerance_w=watts,
            )
        except ValueError as exc:
            raise LoxoneAdapterError(str(exc)) from exc
        for field in PLANT_OPTIONAL_READ_FIELDS:
            value = self._read_optional_field(field)
            if value is not None:
                doc[field] = value
        # Drop entity-scoped keys before schema validate (additionalProperties false).
        plant_doc = {
            k: v
            for k, v in doc.items()
            if not (
                str(k).startswith("inv.") or str(k).startswith("pv.")
            )
        }
        return validate_telemetry(plant_doc)

    def _sum_ess_power_w(
        self, batteries: list[dict], inverters: list[dict]
    ) -> float:
        """Σ grid-tied house ESS power [W] of the Live scenario, read per battery."""
        from integrations.plant_balance import plant_batteries, sum_grid_tied_house_ess_power_w

        spec = loxone_spec("sens_ess_power")
        try:
            batteries = plant_batteries(
                batteries, inverters, to_w=lambda raw: apply_loxone_read(raw, spec)
            )
        except ValueError as exc:
            raise LoxoneAdapterError(str(exc)) from exc

        bat_by_id = {
            str(b.get("id") or "").strip(): b
            for b in batteries
            if str(b.get("id") or "").strip()
        }

        def _read_ess(bid: str) -> float | None:
            return self._read_ess_power_w_for_battery(bat_by_id.get(bid) or {})

        try:
            return sum_grid_tied_house_ess_power_w(
                batteries=batteries,
                inverters=inverters,
                read_power_w=_read_ess,
            )
        except ValueError as exc:
            raise LoxoneAdapterError(str(exc)) from exc

    def _read_ess_power_w_for_battery(self, battery: dict) -> float | None:
        """Read one ``ess.{id}.sens_ess_power`` (W); None if binding/value missing."""
        from house_config.ess_bindings import resolve_battery_ess_binding

        spec = loxone_spec("sens_ess_power")
        if spec is None:
            return None
        qid = resolve_battery_ess_binding(battery, "sens_ess_power")
        if not qid:
            return None
        raw = loxone_client.fetch_loxone_generic_value(qid)
        value = apply_loxone_read(raw, spec)
        if value is None:
            return None
        return float(value)

    def _read_optional_field(self, field: str) -> float | None:
        spec = loxone_spec(field)
        if spec is None:
            return None
        qid = exchange_id_for_plant_read(field)
        if qid is None:
            return None
        raw = loxone_client.fetch_loxone_generic_value(qid)
        return apply_loxone_read(raw, spec)

    def write_setpoints(
        self,
        setpoint: EhalSetpoint | dict[str, Any],
        **_kwargs: Any,
    ) -> EhalWriteError | None:
        """Write ESS / plant setpoints to Loxone markers.

        Charger setpoints go through :meth:`write_evcs_setpoints` (one call per charger).
        """
        raw = dict(setpoint)
        try:
            doc = validate_setpoint(raw)
        except EhalValidationError as exc:
            known = [k for k in SETPOINT_FIELDS if k in raw]
            return self._record_write_error(
                failed_fields=known or ["set_ess_charge_power_limit"],
                message=f"Invalid EHAL setpoint: {exc}",
                hub_status=None,
                retryable=False,
            )

        evcs = [k for k in ("set_evcs_max_current", "set_evcs_mode") if k in doc]
        if evcs:
            raise ValueError(
                f"EVCS-Sollwerte {evcs} gehören an eine Wallbox: write_evcs_setpoints "
                "mit der Kennung des Ladepunkts verwenden."
            )
        failed: list[str] = []
        messages: list[str] = []
        self._last_skipped = []

        self._write_ess_setpoints(doc, failed, messages)
        self._write_ess_mode_and_source(doc, failed, messages)

        if not failed:
            self._last_write_error = None
            return None

        return self._record_write_error(
            failed_fields=failed,
            message="; ".join(messages),
            hub_status=None,
            retryable=True,
        )

    def _write_or_fail(
        self,
        marker_name: str,
        value: float,
        *,
        field: str,
        name: str,
        failed: list[str],
        messages: list[str],
    ) -> None:
        """Publish one setpoint; on failure record ``name`` and the message."""
        ok, msg = self._try_marker_write(marker_name, value, field=field)
        if not ok:
            failed.append(name)
            messages.append(msg)

    def _write_ess_mode_and_source(
        self, doc: dict[str, Any], failed: list[str], messages: list[str]
    ) -> None:
        if "set_ess_mode" in doc and not self.cfg.control_cmd_name:
            self._skip("set_ess_mode")
        elif "set_ess_mode" in doc:
            self._write_or_fail(
                self.cfg.control_cmd_name,
                float(doc["set_ess_mode"]),
                field="set_ess_mode",
                name="set_ess_mode",
                failed=failed,
                messages=messages,
            )
        if "set_ess_source_select" not in doc:
            return
        if not self._supports_ess_source_select:
            self._skip("set_ess_source_select")
            return
        select_val = 1.0 if float(doc["set_ess_source_select"]) >= 0.5 else 0.0
        self._write_or_fail(
            self.cfg.ess_source_select_name,
            select_val,
            field="set_ess_source_select",
            name="set_ess_source_select",
            failed=failed,
            messages=messages,
        )

    def _write_ess_setpoints(
        self, doc: dict[str, Any], failed: list[str], messages: list[str]
    ) -> None:
        for field_name, supported in (
            ("set_ess_active_power", self._supports_ess_active),
            ("set_ess_charge_power_limit", self._supports_ess_write),
            ("set_ess_discharge_power_limit", self._supports_ess_write),
        ):
            if field_name in doc and not supported:
                self._skip(field_name)
        for field_name, supported, marker_name in (
            ("set_ess_active_power", self._supports_ess_active, self.cfg.active_power_name),
            ("set_ess_charge_power_limit", self._supports_ess_write, self.cfg.charge_power_name),
            (
                "set_ess_discharge_power_limit",
                self._supports_ess_write,
                self.cfg.discharge_power_name,
            ),
        ):
            if field_name not in doc or not supported:
                continue
            self._write_or_fail(
                marker_name,
                require_loxone_write(field_name, doc[field_name]),
                field=field_name,
                name=field_name,
                failed=failed,
                messages=messages,
            )
        if "set_grid_export_power_limit" not in doc:
            return
        if not self.cfg.grid_export_limit_out_name:
            self._skip("set_grid_export_power_limit")
            return
        from ehal.qualified_ids import qualified_plant_id

        self._write_or_fail(
            self.cfg.grid_export_limit_out_name,
            require_loxone_write(
                "set_grid_export_power_limit",
                doc["set_grid_export_power_limit"],
            ),
            field=qualified_plant_id("set_grid_export_power_limit"),
            name="set_grid_export_power_limit",
            failed=failed,
            messages=messages,
        )

    def write_evcs_setpoints(
        self,
        charger_id: str,
        setpoint: EhalSetpoint | dict[str, Any],
        *,
        voltage_v: float,
        phases: int,
    ) -> EhalWriteError | None:
        """Current and mode of one charger (``evcs.<charger_id>.*``) via status.json.

        A failed publish is reported for this charger only and retried on the next cycle.
        """
        from ehal.qualified_ids import qualified_charger_id

        del voltage_v, phases  # Loxone takes the current in A
        raw = dict(setpoint)
        try:
            doc = validate_setpoint(raw)
        except EhalValidationError as exc:
            return self._record_write_error(
                failed_fields=[k for k in SETPOINT_FIELDS if k in raw]
                or ["set_evcs_max_current"],
                message=f"Invalid EHAL setpoint: {exc}",
                hub_status=None,
                retryable=False,
            )
        self._last_skipped = []
        current_marker, mode_marker = self._evcs_markers.get(charger_id, ("", ""))
        failed: list[str] = []
        messages: list[str] = []
        if "set_evcs_max_current" in doc and not current_marker:
            self._skip("set_evcs_max_current")
        elif "set_evcs_max_current" in doc:
            self._write_or_fail(
                current_marker,
                float(doc["set_evcs_max_current"]),
                field=qualified_charger_id(charger_id, "set_evcs_max_current"),
                name="set_evcs_max_current",
                failed=failed,
                messages=messages,
            )
        if "set_evcs_mode" in doc:
            self._write_evcs_mode(charger_id, doc, mode_marker, failed, messages)
        if not failed:
            return None
        return self._record_write_error(
            failed_fields=failed,
            message="; ".join(messages),
            hub_status=None,
            retryable=True,
        )

    def _write_evcs_mode(
        self,
        charger_id: str,
        doc: dict[str, Any],
        mode_marker: str,
        failed: list[str],
        messages: list[str],
    ) -> None:
        from ehal.qualified_ids import qualified_charger_id

        mode_l = str(doc["set_evcs_mode"] or "").strip().lower()
        if not mode_marker:
            self._skip("set_evcs_mode")
        elif mode_l not in EVCS_MODE_VALUES:
            failed.append("set_evcs_mode")
            messages.append(f"Unsupported set_evcs_mode: {doc['set_evcs_mode']!r}")
        else:
            # Publish ``set_evcs_mode`` (off=0, pv=1, now=2) via status.json.
            self._write_or_fail(
                mode_marker,
                EVCS_MODE_VALUES[mode_l],
                field=qualified_charger_id(charger_id, "set_evcs_mode"),
                name="set_evcs_mode",
                failed=failed,
                messages=messages,
            )

    def _read_or_derive_consumers(
        self,
        telemetry: dict[str, Any],
        *,
        plant_pv_w: float,
        tolerance_pct: float,
        tolerance_w: float,
    ) -> float:
        from integrations.plant_balance import derive_sens_power_consumers_w

        measured = self._read_optional_field("sens_power_consumers")
        if measured is not None:
            return measured
        return derive_sens_power_consumers_w(
            telemetry,
            plant_pv_w=plant_pv_w,
            tolerance_pct=tolerance_pct,
            tolerance_w=tolerance_w,
        )

    def _require_field(self, field: str) -> float:
        spec = loxone_spec(field)
        if spec is None:
            raise LoxoneAdapterError(f"Loxone conversion missing for {field}")
        qid = exchange_id_for_plant_read(field)
        if qid is None:
            raise LoxoneAdapterError(
                f"Loxone ESS read {field} needs primary house battery "
                f"(ess.<id>.{field})"
            )
        raw = loxone_client.fetch_loxone_generic_value(qid)
        value = apply_loxone_read(raw, spec)
        if value is None:
            raise LoxoneAdapterError(f"Loxone marker read failed for {field} ({qid})")
        return value

    def _try_marker_write(
        self, marker_name: str, value: float, *, field: str = ""
    ) -> tuple[bool, str]:
        """Publish setpoint via status.json (2.7.q Q5).

        ``field`` is the qualified EHAL id. ``marker_name`` is display-only and may
        be empty after Q8 (falls back to ``field``).
        """
        from integrations.loxone_writes import _publish_setpoint_traced

        qid = str(field or "").strip()
        marker = str(marker_name or "").strip() or qid
        if not qid:
            return False, "EHAL field empty for Loxone publish"
        try:
            rec = _publish_setpoint_traced(qid, float(value), io_name=marker)
        except (OSError, ValueError, TypeError) as exc:
            logger.warning(
                "Loxone publish failed adapter_id=%s field=%s: %s",
                self.cfg.adapter_id,
                qid,
                exc,
            )
            return False, str(exc)
        if not rec.success:
            msg = f"Loxone publish failed for {qid}"
            logger.warning(
                "Loxone publish failed adapter_id=%s field=%s",
                self.cfg.adapter_id,
                qid,
            )
            return False, msg
        return True, ""

    def _record_write_error(
        self,
        *,
        failed_fields: list[str],
        message: str,
        hub_status: str | None,
        retryable: bool,
    ) -> EhalWriteError:
        # Capabilities stay as configured: a failed write is reported on every cycle
        # and retried on the next one instead of disabling control for the process.
        payload: dict[str, Any] = {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": _utc_ts(),
            "adapter_id": self.cfg.adapter_id,
            "failed_fields": failed_fields,
            "message": message,
            "retryable": retryable,
        }
        if hub_status is not None:
            payload["hub_status"] = hub_status
        error = validate_write_error(payload)
        self._last_write_error = error
        return error
