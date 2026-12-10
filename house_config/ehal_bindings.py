"""Entity-centric EHAL bindings migration (2.4.k; Merker event-triggers removed)."""
from __future__ import annotations

import copy

from ehal.heat_fields import THERMAL_ANNUAL_READ_KINDS
from integrations.loxone_ehal_mapping import EHAL_TO_BLOCKS
from house_config.ehal_bindings_filter import (  # noqa: F401  (re-exported)
    FILTER_EHAL_FIELDS,
    FILTER_ENTITY_ID,
    assemble_filter_bindings,
    ehal_map_to_filter_bindings,
    filter_bindings_to_ehal_map,
    filter_ehal_fields_for_consumer,
    migrate_swimspa_filter_bindings,
)
from house_config.ehal_bindings_util import (  # noqa: F401  (re-exported)
    _nonempty,
    _put_binding,
    _put_stored_binding,
    _stored_binding_map,
)

# Inverse of plant EHAL_TO_BLOCKS for §C keys only (not legacy unprefixed aliases).
BLOCKS_TO_EHAL: dict[str, str] = {
    block: field
    for field, block in EHAL_TO_BLOCKS.items()
    if field.startswith(("sens_", "set_", "get_"))
}

_EV_CHARGING_TO_EHAL: dict[str, str] = {
    "plugged_in_name": "sens_evcs_connected",
    "actual_soc_name": "sens_evcs_soc_act",
    "battery_capacity_kwh_name": "sens_evcs_bat_capacity",
    "nominal_power_kw_name": "get_evcs_nominal_current",
    "ready_by_time_name": "get_evcs_ready_by_time",
    "charge_immediate_name": "charge_immediate_name",
    "get_evcs_limit_soc": "get_evcs_limit_soc",
    "set_evcs_mode": "set_evcs_mode",
    "sens_evcs_connected": "sens_evcs_connected",
    "sens_evcs_soc_act": "sens_evcs_soc_act",
    "sens_evcs_bat_capacity": "sens_evcs_bat_capacity",
    "sens_evcs_nominal_current": "get_evcs_nominal_current",
    "get_evcs_nominal_current": "get_evcs_nominal_current",
    "get_evcs_ready_by_time": "get_evcs_ready_by_time",
}

_THERMAL_LOXONE_TO_EHAL: dict[str, str] = {
    "actual_temp_name": "sens_temperature_water",
    "setpoint_temp_name": "get_temperature_water_setpoint",
    "tolerance_c_name": "get_temperature_tolerance_c",
    "heating_active_name": "sens_heating_active",
    # ambient_temp_name → plant only (see _promote_ambient_to_plant)
}

THERMAL_RC_EHAL_FIELDS: tuple[str, ...] = (
    "sens_temperature_water",
    "get_temperature_water_setpoint",
    "get_temperature_tolerance_c",
    "sens_heating_active",
)

# Store temperatures (level 0) + feedback signals (level 3), see ``ehal.heat_fields``.
THERMAL_ANNUAL_EHAL_FIELDS: tuple[str, ...] = THERMAL_ANNUAL_READ_KINDS


def consumer_bare_stored_kinds(consumer_type: str) -> tuple[str, ...]:
    """Consumer kinds stored bare in ``ehal_bindings`` (no ``<namespace>.<Kennung>.``).

    The mapping UI stores these kinds bare; every writer (signal list included) uses the
    same spelling, so one kind never sits under two keys of one consumer.
    """
    ctype = str(consumer_type or "").strip()
    if ctype == "thermal_annual":
        return THERMAL_ANNUAL_EHAL_FIELDS
    if ctype == "thermal_rc":
        return THERMAL_RC_EHAL_FIELDS
    return ()

_INPUT_MARKER_KEYS: frozenset[str] = frozenset(
    {
        "power_name",
        "alternate_binary_power_name",
        "sens_evcs_active_power",
        "flex.power_name",
        "sens_filter_active",
    }
)
_OUTPUT_MARKER_KEYS: frozenset[str] = frozenset(
    {
        "enable_name",
        "power_setpoint_name",
        "set_evcs_max_current",
        "set_evcs_current",
        "set_evcs_mode",
        "flex.enable_name",
    }
)

_LEGACY_SYSTEM_TRIGGER_KEYS: frozenset[str] = frozenset(
    {
        "event_triggers",
        "event_trigger_enabled",
        "event_poll_interval_sec",
    }
)






def migrate_loxone_blocks_to_plant(blocks: dict | None) -> dict[str, str]:
    """Map legacy ``loxone_blocks`` role keys → ``plant.ehal_bindings`` (§C)."""
    out: dict[str, str] = {}
    if not isinstance(blocks, dict):
        return out
    for block_key, address in blocks.items():
        field = BLOCKS_TO_EHAL.get(str(block_key))
        if field:
            _put_binding(out, field, address)
    return out


def _migrate_charging_loxone(lox: dict, bindings: dict[str, str]) -> None:
    for legacy_key, ehal_field in _EV_CHARGING_TO_EHAL.items():
        if legacy_key in lox:
            _put_binding(bindings, ehal_field, lox.get(legacy_key))


def _migrate_consumer_inputs(
    inputs: dict, cid: str, ctype: str, bindings: dict[str, str]
) -> None:
    from ehal.flex_fields import (
        KIND_SENS_CONSUMER_ACTIVE,
        KIND_SENS_POWER_ACT,
        consumer_storage_field,
    )

    if cid:
        _put_binding(
            bindings,
            consumer_storage_field(cid, ctype, KIND_SENS_POWER_ACT),
            inputs.get("power_name"),
        )
    else:
        _put_binding(bindings, "flex.power_name", inputs.get("power_name"))
    alt = _nonempty(inputs.get("alternate_binary_power_name"))
    if not alt:
        return
    _put_binding(bindings, "flex.alternate_binary_power_name", alt)
    # Manuals: alternate binary is the Gerät-läuft indicator (2.7.p).
    # Pool filter keeps sens_filter_active via _migrate_filter_bindings.
    if cid and ctype != "pool_filter":
        _put_binding(
            bindings,
            consumer_storage_field(cid, ctype, KIND_SENS_CONSUMER_ACTIVE),
            alt,
        )


def _migrate_consumer_outputs(
    outputs: dict, cid: str, ctype: str, bindings: dict[str, str]
) -> None:
    from ehal.flex_fields import KIND_SET_ENABLE, consumer_storage_field

    if cid:
        _put_binding(
            bindings,
            consumer_storage_field(cid, ctype, KIND_SET_ENABLE),
            outputs.get("enable_name"),
        )
    else:
        _put_binding(bindings, "flex.enable_name", outputs.get("enable_name"))
    # Non-EV flex never writes a kW setpoint (enable-only). EV uses set_evcs_max_current.
    if ctype == "ev":
        setpoint = (
            outputs.get("power_setpoint_name")
            or outputs.get("set_evcs_max_current")
            or outputs.get("set_evcs_current")
        )
        _put_binding(bindings, "set_evcs_max_current", setpoint)
    _put_binding(bindings, "set_evcs_mode", outputs.get("set_evcs_mode"))


def _migrate_consumer_io(consumer: dict, bindings: dict[str, str]) -> None:
    cid = _nonempty(consumer.get("id"))
    ctype = str(consumer.get("type") or "").strip()
    inputs = consumer.get("loxone_inputs")
    if isinstance(inputs, dict):
        _migrate_consumer_inputs(inputs, cid, ctype, bindings)
    outputs = consumer.get("loxone_outputs")
    if isinstance(outputs, dict):
        _migrate_consumer_outputs(outputs, cid, ctype, bindings)


def _strip_obsolete_flex_power_setpoint(bindings: dict[str, str]) -> None:
    """Drop removed entity-scoped / stub flex kW setpoint keys (never written live)."""
    for key in list(bindings):
        name = str(key or "").strip()
        if name in ("flex.power_setpoint_name", "flex.set_power_setpoint"):
            bindings.pop(key, None)
            continue
        if name.startswith("flex.") and name.endswith(".set_power_setpoint"):
            bindings.pop(key, None)


def _migrate_thermal_loxone(consumer: dict, bindings: dict[str, str]) -> None:
    thermal = consumer.get("thermal_control")
    if not isinstance(thermal, dict):
        return
    lox = thermal.get("loxone")
    if not isinstance(lox, dict):
        return
    for legacy_key, ehal_field in _THERMAL_LOXONE_TO_EHAL.items():
        if legacy_key in lox:
            _put_binding(bindings, ehal_field, lox.get(legacy_key))


def migrate_consumer_legacy_to_ehal_bindings(consumer: dict) -> dict[str, str]:
    """Flatten nested Loxone ``*_name`` nests into ``ehal_bindings`` (§C + transitional)."""
    from ehal.flex_fields import canonicalize_consumer_bindings

    bindings: dict[str, str] = {}
    existing = consumer.get("ehal_bindings")
    if isinstance(existing, dict):
        for key, value in existing.items():
            key_s = str(key)
            if key_s == "set_evcs_current":
                field = "set_evcs_max_current"
            elif key_s == "sens_evcs_nominal_current":
                field = "get_evcs_nominal_current"
            else:
                field = key_s
            _put_stored_binding(bindings, field, value)
    sched = consumer.get("charging_schedule")
    if isinstance(sched, dict) and isinstance(sched.get("loxone"), dict):
        _migrate_charging_loxone(sched["loxone"], bindings)
    _migrate_consumer_io(consumer, bindings)
    _migrate_thermal_loxone(consumer, bindings)
    _strip_obsolete_flex_power_setpoint(bindings)
    cid = _nonempty(consumer.get("id"))
    if cid:
        ctype = str(consumer.get("type") or "").strip()
        expanded = canonicalize_consumer_bindings(bindings, cid, ctype)
        _strip_obsolete_flex_power_setpoint(expanded)
        return expanded
    return bindings
















def _strip_thermal_loxone(consumer: dict) -> bool:
    thermal = consumer.get("thermal_control")
    if not isinstance(thermal, dict) or "loxone" not in thermal:
        return False
    thermal = dict(thermal)
    thermal.pop("loxone", None)
    if thermal:
        consumer["thermal_control"] = thermal
    else:
        consumer.pop("thermal_control", None)
    return True


def _strip_input_markers(consumer: dict) -> bool:
    inputs = consumer.get("loxone_inputs")
    if not isinstance(inputs, dict):
        return False
    kept = {
        key: value
        for key, value in inputs.items()
        if str(key) not in _INPUT_MARKER_KEYS
    }
    if kept == inputs:
        return False
    if kept:
        consumer["loxone_inputs"] = kept
    else:
        consumer.pop("loxone_inputs", None)
    return True


def _strip_output_markers(consumer: dict) -> bool:
    if not isinstance(consumer.get("loxone_outputs"), dict):
        return False
    consumer.pop("loxone_outputs", None)
    return True


def _strip_schedule_loxone(consumer: dict, schedule_key: str) -> bool:
    sched = consumer.get(schedule_key)
    if not isinstance(sched, dict) or "loxone" not in sched:
        return False
    sched = dict(sched)
    sched.pop("loxone", None)
    consumer[schedule_key] = sched
    return True


def _strip_target_hours_name(consumer: dict) -> bool:
    if "loxone_target_hours_name" not in consumer:
        return False
    consumer.pop("loxone_target_hours_name", None)
    return True


def _normalize_swimspa_filter_nest(consumer: dict) -> bool:
    stored = consumer.get("swimspa_filter_bindings")
    if not isinstance(stored, dict) or not stored:
        return False
    ehal = stored.get("ehal_bindings")
    if isinstance(ehal, dict) and ehal and set(stored.keys()) != {"ehal_bindings"}:
        consumer["swimspa_filter_bindings"] = {"ehal_bindings": dict(ehal)}
        return True
    if not any(k != "ehal_bindings" for k in stored):
        return False
    mapped = filter_bindings_to_ehal_map(stored)
    consumer["swimspa_filter_bindings"] = {"ehal_bindings": mapped} if mapped else {}
    return True


def _strip_consumer_marker_nests(consumer: dict) -> bool:
    """Remove legacy Merker address nests after ehal_bindings is populated."""
    # Every step runs (list, not ``any`` over a generator): each one mutates ``consumer``.
    results = [
        _strip_thermal_loxone(consumer),
        _strip_input_markers(consumer),
        _strip_output_markers(consumer),
        _strip_schedule_loxone(consumer, "charging_schedule"),
        _strip_schedule_loxone(consumer, "filter_schedule"),
        _strip_target_hours_name(consumer),
        _normalize_swimspa_filter_nest(consumer),
    ]
    return any(results)


def strip_legacy_marker_nests(house_doc: dict | None) -> dict:
    """Drop legacy Merker nests from all consumers after migration."""
    house = copy.deepcopy(house_doc) if isinstance(house_doc, dict) else {}
    for profile in _profiles_iterable(house):
        consumers = profile.get("consumers")
        if not isinstance(consumers, list):
            continue
        for consumer in consumers:
            if isinstance(consumer, dict):
                _strip_consumer_marker_nests(consumer)
    return house


def _house_consumers(house: dict):
    """Dict consumers of every profile whose ``consumers`` is a list, in order."""
    for profile in _profiles_iterable(house):
        consumers = profile.get("consumers")
        if not isinstance(consumers, list):
            continue
        for consumer in consumers:
            if isinstance(consumer, dict):
                yield consumer


def _consumer_ambient_address(consumer: dict) -> str:
    """Outside-temperature address of one consumer (bindings first, then thermal nest)."""
    bindings = consumer.get("ehal_bindings")
    if isinstance(bindings, dict):
        ambient = _nonempty(bindings.get("sens_temperature_outside"))
        if ambient:
            return ambient
    thermal = consumer.get("thermal_control")
    if not isinstance(thermal, dict):
        return ""
    lox = thermal.get("loxone")
    if not isinstance(lox, dict):
        return ""
    return _nonempty(lox.get("ambient_temp_name"))


def _promote_ambient_to_plant(house: dict, plant_bindings: dict[str, str]) -> bool:
    if _nonempty(plant_bindings.get("sens_temperature_outside")):
        return False
    for consumer in _house_consumers(house):
        ambient = _consumer_ambient_address(consumer)
        if ambient:
            plant_bindings["sens_temperature_outside"] = ambient
            return True
    return False


def _strip_consumer_ambient_bindings(house: dict) -> bool:
    """Remove leftover ``sens_temperature_outside`` from consumer ehal_bindings."""
    changed = False
    for profile in _profiles_iterable(house):
        consumers = profile.get("consumers")
        if not isinstance(consumers, list):
            continue
        for consumer in consumers:
            if not isinstance(consumer, dict):
                continue
            bindings = consumer.get("ehal_bindings")
            if not isinstance(bindings, dict):
                continue
            if "sens_temperature_outside" not in bindings:
                continue
            cleaned = dict(bindings)
            cleaned.pop("sens_temperature_outside", None)
            consumer["ehal_bindings"] = cleaned
            changed = True
    return changed


def _strip_consumer_energy_export_bindings(house: dict) -> bool:
    """Remove obsolete ``sens_energy_export`` from consumer ehal_bindings.

    Consumers cannot export energy; only ``sens_energy_total`` remains.
    """
    changed = False
    for profile in _profiles_iterable(house):
        consumers = profile.get("consumers")
        if not isinstance(consumers, list):
            continue
        for consumer in consumers:
            if not isinstance(consumer, dict):
                continue
            bindings = consumer.get("ehal_bindings")
            if not isinstance(bindings, dict):
                continue
            if "sens_energy_export" not in bindings:
                continue
            cleaned = dict(bindings)
            cleaned.pop("sens_energy_export", None)
            consumer["ehal_bindings"] = cleaned
            changed = True
    return changed


def _profiles_iterable(house_doc: dict) -> list[dict]:
    profiles = house_doc.get("profiles")
    if isinstance(profiles, dict):
        return list(profiles.values())
    if isinstance(profiles, list):
        return [p for p in profiles if isinstance(p, dict)]
    return []


def resolve_plant_binding(
    house_doc: dict | None,
    ehal_field: str,
    config_doc: dict | None = None,
) -> str:
    """Plant read/write address from ``plant.ehal_bindings`` only.

    Merker if set; else qualified / bare EHAL id when the binding key is present with
    an empty Merker (Q8 activation — reads and ``set_*`` writes).

    ESS kinds (``sens_ess_*`` / ``set_ess_*`` / …) are not resolved here — use
    ``house_config.ess_bindings.resolve_primary_ess_binding``.
    """
    _ = config_doc  # kept for call-site compat; plant bindings are house-only
    field = _nonempty(ehal_field)
    if not field:
        return ""
    from ehal.ess_fields import is_plant_flat_ess_field

    if is_plant_flat_ess_field(field):
        return ""
    house = house_doc if isinstance(house_doc, dict) else {}
    plant = house.get("plant") if isinstance(house.get("plant"), dict) else {}
    bindings = plant.get("ehal_bindings") if isinstance(plant.get("ehal_bindings"), dict) else {}
    direct = _nonempty(bindings.get(field))
    if direct:
        return direct
    if field not in bindings:
        return ""
    from ehal.loxone_push_source import is_pushable_kind
    from ehal.qualified_ids import field_kind, qualified_plant_id

    kind = field_kind(field)
    # Q8: empty Merker → exchange ID (grid.meter.* for GRID_KINDS; bare otherwise).
    if kind.startswith("set_") or is_pushable_kind(field):
        return qualified_plant_id(field)
    return ""


def _strip_entity_event_triggers(house: dict) -> bool:
    """Drop legacy ``event_triggers`` from plant and consumers; return True if changed."""
    changed = False
    plant = house.get("plant") if isinstance(house.get("plant"), dict) else None
    if isinstance(plant, dict) and "event_triggers" in plant:
        plant = dict(plant)
        plant.pop("event_triggers", None)
        house["plant"] = plant
        changed = True
    for profile in _profiles_iterable(house):
        consumers = profile.get("consumers")
        if not isinstance(consumers, list):
            continue
        for index, consumer in enumerate(consumers):
            if not isinstance(consumer, dict) or "event_triggers" not in consumer:
                continue
            cleaned = dict(consumer)
            cleaned.pop("event_triggers", None)
            consumers[index] = cleaned
            changed = True
    return changed


def _assert_no_residual_flat_ess(house: dict) -> None:
    """Fail when retired plant-flat ESS bindings remain (entity-scoped keys required)."""
    from house_config.ess_bindings import mappable_batteries
    from runtime_store.migrate_v4 import residual_plant_flat_ess_keys

    residual_flat = residual_plant_flat_ess_keys(house)
    # Flat plant SoC is always illegal (schema_version 4); other plant-flat ESS
    # fail when batteries exist to hold entity-scoped keys.
    if "sens_ess_soc" in residual_flat:
        raise ValueError(
            "plant.ehal_bindings still has retired flat sens_ess_soc. "
            "Use ess.{id}.sens_ess_soc on batteries[].ehal_bindings. "
            "Run: python -m scripts.migrate_ess_bindings_once "
            "--config-dir <config dir>"
        )
    if residual_flat and mappable_batteries():
        raise ValueError(
            "plant.ehal_bindings still has plant-flat ESS keys "
            f"({', '.join(residual_flat)}). "
            "Run: python -m scripts.migrate_ess_bindings_once "
            "--config-dir <config dir>"
        )


def _strip_all_marker_nests(house: dict) -> bool:
    changed = False
    for profile in _profiles_iterable(house):
        for consumer in profile.get("consumers") or []:
            if isinstance(consumer, dict) and _strip_consumer_marker_nests(consumer):
                changed = True
    return changed


def _migrate_house_bindings_in_memory(house: dict, *, strip_legacy: bool) -> bool:
    """Migrate consumer nests / plant bindings in ``house`` in place; True if changed."""
    plant = dict(house.get("plant") or {}) if isinstance(house.get("plant"), dict) else {}
    bindings = _stored_binding_map(plant.get("ehal_bindings"))
    consumers_changed = _migrate_all_consumers(house)
    ambient_changed = _promote_ambient_to_plant(house, bindings)
    plant_changed = bindings != (plant.get("ehal_bindings") or {})
    if plant_changed:
        plant["ehal_bindings"] = bindings
    if plant:
        house["plant"] = plant
    # Every step runs, in this order (list, not a short-circuit ``or``).
    results = [
        consumers_changed,
        ambient_changed,
        plant_changed,
        _strip_consumer_ambient_bindings(house),
        _strip_consumer_energy_export_bindings(house),
        _strip_entity_event_triggers(house),
    ]
    if strip_legacy:
        results.append(_strip_all_marker_nests(house))
    return any(results)


def _config_ha_entities(config: dict) -> dict:
    """Flat ``ehal.ha.entities`` map of ``config`` ({} when absent or not a dict)."""
    ehal = config.get("ehal") if isinstance(config.get("ehal"), dict) else {}
    ha = ehal.get("ha") if isinstance(ehal.get("ha"), dict) else {}
    return ha.get("entities") if isinstance(ha.get("entities"), dict) else {}


def _migrate_config_ha_entities(
    house: dict, config: dict, *, strip_legacy: bool
) -> tuple[dict, dict, bool]:
    """Move flat ``ehal.ha.entities`` onto the house (2.6.g); strip them with ``strip_legacy``."""
    from house_config.ha_ehal_bindings import (
        migrate_ha_entities_to_house,
        strip_ha_entities_from_config,
    )

    ha_entities = _config_ha_entities(config)
    if not ha_entities:
        return house, config, False
    house, changed = migrate_ha_entities_to_house(house, ha_entities)
    if strip_legacy:
        config, stripped = strip_ha_entities_from_config(config)
        changed = changed or stripped
    return house, config, bool(changed)


def ensure_migrated(
    house_doc: dict | None,
    config_doc: dict | None,
    *,
    strip_legacy: bool = True,
    migrate_secrets: bool = True,
) -> tuple[dict, dict, bool]:
    """One-shot in-memory migration of blocks/consumer nests → entity bindings.

    Also migrates flat ``ehal.ha.entities`` → entity-scoped (2.6.g) and strips the
    flat map when ``strip_legacy`` is true. With ``strip_legacy`` and
    ``migrate_secrets``, also moves ``ehal.ha`` URL/token into ``.env`` and
    strips those JSON keys (2.6.i). Pack migration chain sets
    ``migrate_secrets=False`` (pure docs).
    """
    house = copy.deepcopy(house_doc) if isinstance(house_doc, dict) else {}
    config = copy.deepcopy(config_doc) if isinstance(config_doc, dict) else {}
    blocks = config.get("loxone_blocks") if isinstance(config.get("loxone_blocks"), dict) else {}
    if blocks:
        raise ValueError(
            "config.loxone_blocks is no longer migrated automatically. "
            "Run: python -m scripts.migrate_ehal_bindings "
            "--path <house_profiles.json> --config <config.json>"
        )
    _assert_no_residual_flat_ess(house)
    changed = _migrate_house_bindings_in_memory(house, strip_legacy=strip_legacy)
    house, config, ha_changed = _migrate_config_ha_entities(
        house, config, strip_legacy=strip_legacy
    )
    changed = changed or ha_changed
    if strip_legacy and migrate_secrets:
        from runtime_store.ha_secrets_migrate import migrate_ha_secrets_to_dotenv

        config, secret_changed = migrate_ha_secrets_to_dotenv(config)
        changed = changed or bool(secret_changed)
    return house, config, changed


def needs_ehal_bindings_migration(
    house_doc: dict | None,
    config_doc: dict | None = None,
) -> bool:
    """True when pack still has legacy Loxone nests or flat HA entities."""
    config = config_doc if isinstance(config_doc, dict) else {}
    blocks = config.get("loxone_blocks")
    if isinstance(blocks, dict) and blocks:
        return True
    if _config_ha_entities(config):
        return True
    house = house_doc if isinstance(house_doc, dict) else {}
    return any(_consumer_has_legacy_markers(c) for c in _house_consumers(house))


def _consumer_has_legacy_markers(consumer: dict) -> bool:
    thermal = consumer.get("thermal_control")
    if isinstance(thermal, dict) and isinstance(thermal.get("loxone"), dict):
        return True
    inputs = consumer.get("loxone_inputs")
    if isinstance(inputs, dict) and any(k in _INPUT_MARKER_KEYS for k in inputs):
        return True
    if isinstance(consumer.get("loxone_outputs"), dict):
        return True
    sched = consumer.get("charging_schedule")
    if isinstance(sched, dict) and isinstance(sched.get("loxone"), dict):
        return True
    fsched = consumer.get("filter_schedule")
    if isinstance(fsched, dict) and isinstance(fsched.get("loxone"), dict):
        return True
    if consumer.get("loxone_target_hours_name"):
        return True
    stored = consumer.get("swimspa_filter_bindings")
    if isinstance(stored, dict) and any(k != "ehal_bindings" for k in stored):
        return True
    return False


def _migrate_all_consumers(house: dict) -> bool:
    changed = False
    for profile in _profiles_iterable(house):
        consumers = profile.get("consumers")
        if not isinstance(consumers, list):
            continue
        for consumer in consumers:
            if not isinstance(consumer, dict):
                continue
            migrated = migrate_consumer_legacy_to_ehal_bindings(consumer)
            existing = consumer.get("ehal_bindings")
            existing_map = _stored_binding_map(existing)
            if migrated != existing_map:
                consumer["ehal_bindings"] = migrated
                changed = True
            if migrate_swimspa_filter_bindings(consumer):
                changed = True
    return changed


_PLANT_BLOCK_KEYS: frozenset[str] = frozenset(BLOCKS_TO_EHAL.keys())
_OBSOLETE_BLOCK_KEYS: frozenset[str] = frozenset(
    {"log_filename", "pv_tuning_log_file"}
)


def strip_migrated_config_keys(config_doc: dict | None) -> dict:
    """Drop legacy Merker event-trigger keys; drop migrated/obsolete ``loxone_blocks`` keys.

    Also clears flat ``ehal.ha.entities`` after entity-scoped migrate (2.6.g) and
    strips ``ehal.ha`` URL/token keys (2.6.i; dotenv write is separate).
    """
    from house_config.ha_ehal_bindings import strip_ha_entities_from_config
    from runtime_store.ha_secrets_migrate import strip_ha_secrets_from_config

    config = copy.deepcopy(config_doc) if isinstance(config_doc, dict) else {}
    system = dict(config.get("system") or {}) if isinstance(config.get("system"), dict) else {}
    if isinstance(config.get("system"), dict) or any(k in system for k in _LEGACY_SYSTEM_TRIGGER_KEYS):
        for key in _LEGACY_SYSTEM_TRIGGER_KEYS:
            system.pop(key, None)
        config["system"] = system
    blocks = config.get("loxone_blocks")
    if isinstance(blocks, dict):
        remaining = {
            key: value
            for key, value in blocks.items()
            if str(key) not in _PLANT_BLOCK_KEYS
            and str(key) not in _OBSOLETE_BLOCK_KEYS
        }
        if remaining:
            config["loxone_blocks"] = remaining
        else:
            config.pop("loxone_blocks", None)
    config, _ = strip_ha_entities_from_config(config)
    config, _ = strip_ha_secrets_from_config(config)
    return config
