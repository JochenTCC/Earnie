"""Cached EHAL adapter factories (OpenEMS / HA / Loxone), split from ``ehal_live``.

Late-bound through ``integrations.ehal_live`` (``live``) so patches applied to
the façade (``config``, adapters, backend checks, ...) stay effective.
"""
from __future__ import annotations

import logging
import threading

from ehal.models import canonicalize_ha_entity_keys
from integrations.ha_adapter import HaAdapter, HaConfig
from integrations.loxone_adapter import LoxoneAdapter, LoxoneConfig
from integrations.ehal_live_ref import live
from integrations.openems_adapter import OpenemsAdapter, OpenemsConfig

# Keep the historic logger name so log filters keep working after the split.
logger = logging.getLogger("integrations.ehal_live")

_openems_adapter: OpenemsAdapter | None = None
_ha_adapter: HaAdapter | None = None
_loxone_adapter: LoxoneAdapter | None = None
# The signal thread reads live values while the cycle reads and writes: both get the same
# cached adapter, never one each (the cycle reads write results back from its instance).
_factory_lock = threading.RLock()


def get_openems_adapter() -> OpenemsAdapter:
    global _openems_adapter
    base_url = str(live.config.get("EHAL_OPENEMS_BASE_URL") or "").strip()
    if not base_url:
        raise ValueError(
            "ehal.backend=openems requires ehal.openems.base_url "
            "(EHAL_OPENEMS_BASE_URL)."
        )
    cfg = OpenemsConfig(
        base_url=base_url,
        username=str(live.config.get("EHAL_OPENEMS_USERNAME") or "x"),
        password=str(live.config.get("EHAL_OPENEMS_PASSWORD") or "admin"),
        adapter_id=str(live.config.get("EHAL_ADAPTER_ID") or "openems-lab"),
        ess_component=str(live.config.get("EHAL_OPENEMS_ESS_COMPONENT") or "ess0"),
        evcs_channels=ev_charger_openems_channels(),
        timeout_sec=float(live.config.get("GLOBAL_TIMEOUT") or 10),
    )
    with _factory_lock:
        if _openems_adapter is not None and _openems_adapter.cfg != cfg:
            _openems_adapter = None
        if _openems_adapter is None:
            _openems_adapter = OpenemsAdapter(cfg)
        return _openems_adapter


def refresh_openems_setpoints() -> int:
    """Repeat the setpoints held for OpenEMS; returns how many were sent.

    Silent mode releases them instead: the plant then goes back to its own control, and
    ending silent mode does not bring an old plan back.
    """
    from settings.system_settings import silent_mode_switched_on

    if not live.is_openems_backend():
        if _openems_adapter is not None:
            # Backend switched: coming back must not bring the old plan back.
            _openems_adapter.release_setpoints()
        return 0
    adapter = live.get_openems_adapter()
    # The saved switch too: the daemon's config sees it only in the next cycle.
    if live.config.is_loxone_silent_mode() or silent_mode_switched_on(
        live.config.LOCAL_SETTINGS_JSON_PATH
    ):
        adapter.release_setpoints()
        return 0
    return adapter.refresh_setpoints()


def _resolve_ha_credentials() -> tuple[str, str]:
    """HA base URL and token when configured (add-on: Supervisor proxy), else empty.

    HA runs push-only: Home Assistant calls Earnie (``/ehal/telemetry``, ``status.json``)
    and Earnie never calls the HA API, so neither value is required (HA testbed F1).
    """
    from integrations.ha_supervisor import resolve_ha_base_url, resolve_ha_token

    base_url = resolve_ha_base_url(str(live.config.get("EHAL_HA_BASE_URL") or ""))
    token = resolve_ha_token(str(live.config.get("EHAL_HA_TOKEN") or ""))
    return base_url, token


def _ha_entities(house) -> dict:
    """Activated HA binding keys from house profiles; legacy flat map when empty."""
    from house_config.ha_ehal_bindings import aggregate_ha_entities

    aggregated = aggregate_ha_entities(house)
    if aggregated:
        return aggregated
    legacy = live.config.get("EHAL_HA_ENTITIES") or {}
    return legacy if isinstance(legacy, dict) else {}


def _config_dict(key: str) -> dict:
    """Config value that must be a mapping; anything else counts as empty."""
    value = live.config.get(key) or {}
    return value if isinstance(value, dict) else {}


def ha_boolean_invert() -> dict[str, str]:
    """``ehal.ha.boolean_invert`` of ``config.json`` as the HA adapter and the YAML package use it."""
    return canonicalize_ha_entity_keys(
        {str(k): str(v) for k, v in _config_dict("EHAL_HA_BOOLEAN_INVERT").items()}
    )


def get_ha_adapter() -> HaAdapter:
    global _ha_adapter
    from house_config.ess_bindings import live_battery_id
    from house_config.ha_ehal_bindings import load_house_profiles_for_ha
    from runtime_store.ehal_setup import HA_TRANSPORT_PUSH

    base_url, token = _resolve_ha_credentials()
    house = load_house_profiles_for_ha()
    entities = _ha_entities(house)
    from integrations.ha_push_read import (
        load_house_components_for_ha,
        push_read_qualified_ids,
        setpoint_qualified_ids,
    )

    house_doc, components_doc = load_house_components_for_ha()
    if house is not None and isinstance(house, dict):
        house_doc = house
    push_qids = push_read_qualified_ids(house_doc, components_doc)
    setpoint_qids = setpoint_qualified_ids(house_doc, components_doc)
    sign = _config_dict("EHAL_HA_SIGN")
    ha_ess_force = None
    if isinstance(house, dict):
        plant = house.get("plant")
        if isinstance(plant, dict) and plant.get("ha_ess_force"):
            ha_ess_force = plant.get("ha_ess_force")
    cfg = HaConfig(
        base_url=base_url,
        token=token,
        adapter_id=str(live.config.get("EHAL_ADAPTER_ID") or "earnie-hems"),
        entities=canonicalize_ha_entity_keys(
            {str(k): str(v) for k, v in entities.items()},
            keep_empty=True,
        ),
        sign=canonicalize_ha_entity_keys({str(k): str(v) for k, v in sign.items()}),
        boolean_invert=ha_boolean_invert(),
        timeout_sec=float(live.config.get("GLOBAL_TIMEOUT") or 10),
        ha_ess_force=ha_ess_force if isinstance(ha_ess_force, dict) else None,
        transport=HA_TRANSPORT_PUSH,
        push_read_qids=push_qids,
        setpoint_qids=setpoint_qids,
        live_battery_id=live_battery_id(),
    )
    with _factory_lock:
        if _ha_adapter is not None and _ha_adapter.cfg != cfg:
            _ha_adapter = None
        if _ha_adapter is None:
            _ha_adapter = HaAdapter(cfg)
        return _ha_adapter


def _components_batteries() -> list | None:
    """``batteries`` of the components document; ``None`` without a path or on a load error."""
    try:
        from house_config.components_store import load_components_document
        from runtime_store.persist_paths import resolve_components_json_path

        path = resolve_components_json_path()
        if not path:
            return None
        doc = load_components_document(path)
        raw = doc.get("batteries") if isinstance(doc, dict) else []
    except Exception:  # noqa: BLE001
        return None
    return raw if isinstance(raw, list) else []


def _standby_battery_merker(bat: dict) -> str:
    """Quellenwahl Merker of one physical standby_backup powerstation, else empty."""
    from ehal.ess_fields import binding_address
    from house_config.powerstation import (
        BACKING_PHYSICAL,
        ROLE_STANDBY_BACKUP,
        is_powerstation,
    )

    if not is_powerstation(bat):
        return ""
    if str(bat.get("role") or "") != ROLE_STANDBY_BACKUP:
        return ""
    if str(bat.get("backing") or "") != BACKING_PHYSICAL:
        return ""
    bid = str(bat.get("id") or "").strip()
    if not bid:
        return ""
    bindings = bat.get("ehal_bindings")
    return binding_address(
        bindings if isinstance(bindings, dict) else {},
        bid,
        "set_ess_source_select",
    )


def _standby_source_select_merker() -> str:
    """Entity-scoped Quellenwahl Merker from the physical standby_backup battery."""
    from house_config.powerstation import ehal_mappable_batteries

    raw = _components_batteries()
    if raw is None:
        return ""
    for bat in ehal_mappable_batteries(raw):
        addr = _standby_battery_merker(bat)
        if addr:
            return addr
    return ""


def get_loxone_adapter() -> LoxoneAdapter:
    global _loxone_adapter
    from house_config.ehal_bindings import resolve_plant_binding
    from house_config.ess_bindings import resolve_primary_ess_binding
    from optimizer.live_export_limit import load_house_doc

    house = load_house_doc()
    export_out = resolve_plant_binding(house, "set_grid_export_power_limit")
    # Capability / residual flat write_setpoints: entity-scoped standby Merker only.
    ess_source_select = _standby_source_select_merker()
    cfg = LoxoneConfig(
        adapter_id=str(live.config.get("EHAL_ADAPTER_ID") or "loxone-home"),
        charge_power_name=str(
            resolve_primary_ess_binding("set_ess_charge_power_limit") or ""
        ),
        discharge_power_name=str(
            resolve_primary_ess_binding("set_ess_discharge_power_limit") or ""
        ),
        active_power_name=str(
            resolve_primary_ess_binding("set_ess_active_power") or ""
        ),
        control_cmd_name=str(resolve_primary_ess_binding("set_ess_mode") or ""),
        evcs_markers=ev_charger_markers(),
        grid_export_limit_out_name=str(export_out or ""),
        ess_source_select_name=str(ess_source_select or ""),
        timeout_sec=float(live.config.get("GLOBAL_TIMEOUT") or 10),
    )
    with _factory_lock:
        if _loxone_adapter is not None and _loxone_adapter.cfg != cfg:
            _loxone_adapter = None
        if _loxone_adapter is None:
            _loxone_adapter = LoxoneAdapter(cfg)
        return _loxone_adapter


def ev_charger_openems_channels() -> tuple[tuple[str, str, str], ...]:
    """(charger Kennung, component, channel) of every live EV with an OpenEMS address.

    The address is the wallbox binding ``set_evcs_max_current`` = ``<component>/<channel>``
    (like the inverter limits); an EV whose wallbox has none is not written.
    """
    from ehal.qualified_ids import charger_id_of_ev, field_kind

    out: list[tuple[str, str, str]] = []
    for consumer in live.live_charger_consumers():
        bindings = consumer.get("ehal_bindings") or {}
        address = next(
            (
                str(value or "")
                for key, value in bindings.items()
                if field_kind(key) == "set_evcs_max_current" and str(value or "").strip()
            ),
            "",
        )
        parts = live._openems_channel_parts(address)
        if parts is None:
            continue
        out.append((charger_id_of_ev(consumer), *parts))
    return tuple(out)


def ev_charger_markers() -> tuple[tuple[str, str, str], ...]:
    """(charger Kennung, current marker, mode marker) of every live charger (M2, M3)."""
    from ehal.qualified_ids import charger_id_of_ev
    from settings.ehal_marker_resolve import (
        marker_set_evcs_max_current,
        marker_set_evcs_mode,
    )

    return tuple(
        (
            charger_id_of_ev(consumer),
            marker_set_evcs_max_current(consumer),
            marker_set_evcs_mode(consumer),
        )
        for consumer in live.live_charger_consumers()
    )


def reset_adapter_cache() -> None:
    """Test helper: drop cached adapter instances."""
    global _openems_adapter, _ha_adapter, _loxone_adapter
    with _factory_lock:
        _openems_adapter = None
        _ha_adapter = None
        _loxone_adapter = None
