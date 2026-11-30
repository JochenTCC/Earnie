"""Consumer entries of house profiles: normalize + serialize (split from profiles_store)."""
from __future__ import annotations

from house_config.earnie_role import (
    DEFAULT_MANUAL_HORIZON_H,
    EARNIE_ROLE_FLEX,
    EARNIE_ROLE_KNOWN,
    EARNIE_ROLES,
    infer_earnie_role_from_legacy,
)
from house_config.consumer_points_fields import (
    normalize_points_fields,
    serialize_points_fields,
)
from house_config.ev_profile import normalize_ev_charging_schedule
from house_config.generic_schedule import (
    derive_duration_h,
    generic_annual_kwh,
    normalize_generic_schedule,
)
from house_config.house_cooling import COOLING_KEY, serialize_cooling
from house_config.house_gains import (
    INTERNAL_GAIN_FACTOR_KEY,
    normalize_consumer_gain_factor,
)
from house_config.profiles_thermal_annual import normalize_thermal_annual_consumer
from settings.flexible_consumers import reject_legacy_id


CONSUMER_TYPES = frozenset({"generic", "thermal_annual", "ev", "thermal_rc"})

# MILP pool_filter fields (dm4.pool_filter). Must survive normalize→serialize or
# Hauskonfigurator auto_persist reverts migration and the wizard loops forever.
_POOL_FILTER_ID = "pool_filter"
_POOL_FILTER_MILP_KEYS = (
    "daily_target_source",
    "daily_target_kwh",
    "filter_schedule",
    "signal_type",
    "min_on_quarterhours",
)


def _is_pool_filter_consumer(consumer: dict) -> bool:
    return str(consumer.get("id") or "").strip() == _POOL_FILTER_ID


def _copy_pool_filter_milp_fields(source: dict, target: dict) -> None:
    """Copy pool_filter MILP keys present on ``source`` onto ``target``."""
    for key in _POOL_FILTER_MILP_KEYS:
        if key not in source:
            continue
        value = source[key]
        if key == "filter_schedule" and isinstance(value, dict):
            target[key] = dict(value)
        else:
            target[key] = value


def _copy_loxone_binding(raw: dict, spec: dict) -> None:
    loxone_inputs = raw.get("loxone_inputs")
    if isinstance(loxone_inputs, dict) and loxone_inputs:
        spec["loxone_inputs"] = dict(loxone_inputs)
    loxone_outputs = raw.get("loxone_outputs")
    if isinstance(loxone_outputs, dict) and loxone_outputs:
        spec["loxone_outputs"] = dict(loxone_outputs)


def _clean_ehal_bindings(bindings: dict) -> dict[str, str]:
    """Keep activated binding keys; empty values are Loxone activation flags (Q8)."""
    cleaned: dict[str, str] = {}
    for key, value in bindings.items():
        field = str(key).strip()
        if not field:
            continue
        cleaned[field] = str(value).strip()
    return cleaned


def _copy_ehal_entity_fields(raw: dict, spec: dict) -> None:
    from ehal.flex_fields import canonicalize_consumer_bindings

    bindings = raw.get("ehal_bindings")
    if isinstance(bindings, dict) and bindings:
        cleaned = _clean_ehal_bindings(bindings)
        if cleaned:
            cid = str(spec.get("id") or raw.get("id") or "").strip()
            ctype = str(spec.get("type") or raw.get("type") or "").strip()
            spec["ehal_bindings"] = (
                canonicalize_consumer_bindings(cleaned, cid, ctype)
                if cid
                else dict(cleaned)
            )


def _legacy_loxone_power_name(raw: dict) -> str:
    rec = raw.get("appliance_recommendation")
    if isinstance(rec, dict):
        return str(rec.get("loxone_power_name", "")).strip()
    return ""


def _loxone_power_name_from_raw(raw: dict) -> str:
    inputs = raw.get("loxone_inputs")
    if isinstance(inputs, dict):
        name = str(inputs.get("power_name", "")).strip()
        if name:
            return name
    return _legacy_loxone_power_name(raw)


def _set_generic_loxone_inputs(spec: dict, power_name: str) -> None:
    if power_name:
        spec["loxone_inputs"] = {"power_name": power_name}
    else:
        spec.pop("loxone_inputs", None)


def _thermal_rc_source(raw: dict) -> dict:
    nested = raw.get("thermal_rc")
    if isinstance(nested, dict):
        return nested
    return raw


def _normalize_thermal_rc(raw: dict, index: int, profile_id: str) -> dict:
    source = _thermal_rc_source(raw)
    volume = float(source.get("water_volume_liters", 0.0) or 0.0)
    if volume <= 0:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: "
            "water_volume_liters muss > 0 sein."
        )
    efficiency = float(source.get("heating_efficiency", 0.0) or 0.0)
    if not 0.0 < efficiency <= 1.0:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: "
            "heating_efficiency muss zwischen 0 (exklusiv) und 1 liegen."
        )
    heat_loss = source.get("heat_loss_kw_per_k")
    if heat_loss is None:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: heat_loss_kw_per_k fehlt."
        )
    heat_loss = float(heat_loss)
    if heat_loss < 0:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: "
            "heat_loss_kw_per_k muss >= 0 sein."
        )
    setpoint = source.get("setpoint_c")
    tolerance = source.get("tolerance_c")
    if setpoint is None or tolerance is None:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: "
            "setpoint_c und tolerance_c sind Pflicht für thermal_rc."
        )
    block: dict = {
        "water_volume_liters": volume,
        "setpoint_c": float(setpoint),
        "tolerance_c": float(tolerance),
        "heat_loss_kw_per_k": heat_loss,
        "heating_efficiency": efficiency,
    }
    extra_paths = source.get("heat_paths")
    if isinstance(extra_paths, list) and extra_paths:
        block["heat_paths"] = extra_paths
    return block


def _normalize_schedule(raw: dict | None, *, consumer: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    runs = int(raw.get("runs_per_week", 0) or 0)
    if runs <= 0:
        return None
    schedule_input = dict(raw)
    if float(schedule_input.get("duration_h", 0.0) or 0.0) <= 0:
        derived = derive_duration_h({**consumer, "schedule": schedule_input})
        if derived is not None and derived > 0:
            schedule_input["duration_h"] = derived
    from house_config.planning_flex_bridge import POOL_FILTER_ID

    is_pool_filter = str(consumer.get("id") or "").strip() == POOL_FILTER_ID
    return normalize_generic_schedule(schedule_input, may_cross_midnight=is_pool_filter)


def _normalize_earnie_role(
    spec: dict,
    raw: dict,
    *,
    consumer_id: str,
    profile_id: str,
    index: int,
) -> None:
    """Setzt earnie_role und abhängige Felder für generic-Verbraucher."""
    schedule = spec.get("schedule")
    if not schedule:
        spec.pop("earnie_role", None)
        spec.pop("appliance_recommendation", None)
        return

    explicit = str(raw.get("earnie_role", "") or "").strip().lower()
    if explicit in EARNIE_ROLES:
        role = explicit
    else:
        role = infer_earnie_role_from_legacy({**raw, "schedule": schedule})

    spec["earnie_role"] = role

    if role == EARNIE_ROLE_KNOWN:
        schedule["start_shift_h"] = 0.0
        spec.pop("appliance_recommendation", None)
        _set_generic_loxone_inputs(spec, _loxone_power_name_from_raw(raw))
        return

    if role == EARNIE_ROLE_FLEX:
        shift = float(schedule.get("start_shift_h", 0.0) or 0.0)
        if shift <= 0:
            raise ValueError(
                f"profiles '{profile_id}' consumers[{index}] '{consumer_id}': "
                "earnie_role=flex erfordert schedule.start_shift_h > 0."
            )
        spec.pop("appliance_recommendation", None)
        return

    from settings import appliances as appliance_settings

    shift = float(schedule.get("start_shift_h", 0.0) or 0.0)
    if shift < 1:
        schedule["start_shift_h"] = DEFAULT_MANUAL_HORIZON_H
    rec = raw.get("appliance_recommendation")
    if isinstance(rec, dict):
        rec_input = dict(rec)
    else:
        rec_input = {
            "power_source": "manual",
            "default_power_kw": spec["nominal_power_kw"],
        }
    power_source = str(rec_input.get("power_source", "manual")).strip().lower()
    power_name = _loxone_power_name_from_raw(raw)
    power_binding = appliance_settings.has_power_binding(raw)
    if power_source == "loxone" and not (power_name or power_binding):
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}] '{consumer_id}': "
            "earnie_role=manual mit power_source=loxone erfordert loxone_inputs.power_name "
            "oder ein sens_power_act-Binding (EHAL-Com)."
        )
    if power_source == "loxone":
        _set_generic_loxone_inputs(spec, power_name)
    else:
        spec.pop("loxone_inputs", None)
    spec["appliance_recommendation"] = appliance_settings.normalize_appliance_recommendation_block(
        rec_input,
        consumer_id=consumer_id,
        nominal_power_kw=spec["nominal_power_kw"],
        loxone_power_name=power_name if power_source == "loxone" else "",
        power_binding=power_binding,
    )


def _normalize_ev_consumer(
    raw: dict,
    spec: dict,
    *,
    profile_id: str,
    index: int,
) -> None:
    """EV with current limits; the pair view is added by ``_normalize_consumer`` (M1)."""
    from house_config.wallboxes import normalize_ev_current_fields, reject_legacy_ev_fields

    label = f"profiles '{profile_id}' consumers[{index}] '{spec['id']}'"
    reject_legacy_ev_fields(raw, label=label)
    battery_capacity = float(raw.get("battery_capacity_kwh", 0.0) or 0.0)
    if battery_capacity <= 0:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: "
            "battery_capacity_kwh muss > 0 sein."
        )
    spec.update(normalize_ev_current_fields(raw, label=label))
    spec["min_on_quarterhours"] = max(1, int(raw.get("min_on_quarterhours", 1) or 1))
    spec["battery_capacity_kwh"] = battery_capacity
    spec["charging_schedule"] = normalize_ev_charging_schedule(raw.get("charging_schedule"))
    _copy_loxone_binding(raw, spec)


def _normalize_thermal_annual_consumer(
    raw: dict,
    spec: dict,
    *,
    heating_systems: dict | None,
    house_thermal: dict | None,
    persons: int,
) -> None:
    normalize_thermal_annual_consumer(
        raw,
        spec,
        copy_loxone_binding=_copy_loxone_binding,
        heating_systems=heating_systems,
        house_thermal=house_thermal,
        persons=persons,
    )


def _normalize_thermal_rc_consumer(
    raw: dict, spec: dict, *, profile_id: str, index: int
) -> None:
    spec["thermal_rc"] = _normalize_thermal_rc(raw, index, profile_id)
    min_on = raw.get("min_on_quarterhours")
    if min_on is not None:
        spec["min_on_quarterhours"] = max(1, int(min_on))
    if raw.get("heating_power_threshold_kw") is not None:
        spec["heating_power_threshold_kw"] = float(raw["heating_power_threshold_kw"])
    if raw.get("actual_temp_step_c") is not None:
        spec["actual_temp_step_c"] = float(raw["actual_temp_step_c"])
    _copy_loxone_binding(raw, spec)
    thermal_control = raw.get("thermal_control")
    if isinstance(thermal_control, dict):
        loxone = thermal_control.get("loxone")
        if isinstance(loxone, dict) and loxone:
            spec["thermal_control"] = {"loxone": dict(loxone)}


# Documented planning defaults when ``nominal_power_kw`` is missing (user docs
# flexible-verbraucher.md: pool heater 2.8 kW, pool filter 0.18 kW).
THERMAL_RC_DEFAULT_POWER_KW = 2.8
POOL_FILTER_DEFAULT_POWER_KW = 0.18
# Marks a ``nominal_power_kw`` that came from the documented default (the file had none): the
# save leaves it out while unchanged, so a later default still applies (decision 2026-11-30).
NOMINAL_POWER_DEFAULT_KEY = "_nominal_power_default_kw"
# With a defaulted power: the ``annual_kwh`` the file had. Absent = the file had none, so the
# annual energy follows default power x schedule and is not written either.
ANNUAL_KWH_ENTERED_KEY = "_annual_kwh_entered"


def _type_default_power_kw(consumer_type: str, consumer_id: str) -> float | None:
    from house_config.planning_flex_bridge import POOL_FILTER_ID

    if consumer_type == "thermal_rc":
        return THERMAL_RC_DEFAULT_POWER_KW
    if consumer_id == POOL_FILTER_ID:
        return POOL_FILTER_DEFAULT_POWER_KW
    return None


def _documented_default_power_kw(raw: dict, consumer_type: str, consumer_id: str) -> float | None:
    """The documented default when ``nominal_power_kw`` is missing, else ``None``.

    An already normalized consumer (load -> save, form) carries the marker: its value is still
    the default while unchanged and while the marker is the default of its current type.
    """
    type_default = _type_default_power_kw(consumer_type, consumer_id)
    value = raw.get("nominal_power_kw")
    if value is None or (isinstance(value, str) and not value.strip()):
        return type_default
    if (
        type_default is not None
        and nominal_power_is_default(raw)
        and float(raw[NOMINAL_POWER_DEFAULT_KEY]) == type_default
    ):
        return type_default
    return None


def _entered_annual_kwh(raw: dict):
    """``annual_kwh`` the file had, for a consumer with a defaulted power."""
    if NOMINAL_POWER_DEFAULT_KEY in raw:
        return raw.get(ANNUAL_KWH_ENTERED_KEY)
    return raw.get("annual_kwh")


def _normalized_nominal_power_kw(raw: dict, consumer_type: str, consumer_id: str) -> float:
    """``nominal_power_kw`` of a consumer; a missing value takes the documented default.

    Only a missing key (or empty value) takes the default; an explicit 0 stays 0, so the
    planning refuses it. Other types keep 0.0 for a missing value.
    """
    default = _documented_default_power_kw(raw, consumer_type, consumer_id)
    if default is not None:
        return default
    value = raw.get("nominal_power_kw")
    if value is None or (isinstance(value, str) and not value.strip()):
        return 0.0
    return float(value)


def _normalize_consumer(
    raw: dict,
    index: int,
    profile_id: str,
    *,
    heating_systems: dict | None = None,
    house_thermal: dict | None = None,
    persons: int = 0,
    wallboxes: dict | None = None,
) -> dict:
    """One consumer; ``house_thermal`` / ``persons`` feed a ``thermal_annual`` consumer.

    ``wallboxes`` is the ``components.json`` catalog (id → wallbox); an EV resolves its
    fixed wallbox there (fail loud when missing).
    """
    if not isinstance(raw, dict):
        raise ValueError(f"profiles '{profile_id}' consumers[{index}] muss ein Objekt sein.")
    consumer_id = str(raw.get("id", "")).strip()
    if not consumer_id:
        raise ValueError(f"profiles '{profile_id}' consumers[{index}]: id fehlt.")
    reject_legacy_id(raw, f"{profile_id}/{consumer_id}")
    consumer_type = str(raw.get("type", "generic")).strip().lower()
    if consumer_type not in CONSUMER_TYPES:
        raise ValueError(
            f"profiles '{profile_id}' consumers[{index}]: "
            f"type muss generic, thermal_annual, ev oder thermal_rc sein."
        )
    label = str(raw.get("label", consumer_id)).strip() or consumer_id
    spec: dict = {
        "id": consumer_id,
        "label": label,
        "type": consumer_type,
        "nominal_power_kw": _normalized_nominal_power_kw(raw, consumer_type, consumer_id),
        "profile_csv": str(raw.get("profile_csv", "")).strip(),
        "use_profile_csv": bool(raw.get("use_profile_csv", False)),
        "absent_mode_enabled": bool(raw.get("absent_mode_enabled", False)),
        INTERNAL_GAIN_FACTOR_KEY: normalize_consumer_gain_factor(
            raw.get(INTERNAL_GAIN_FACTOR_KEY),
            consumer_type=consumer_type,
            label=f"profiles '{profile_id}' consumers '{consumer_id}'",
            consumer_id=consumer_id,
        ),
    }
    default_power = _documented_default_power_kw(raw, consumer_type, consumer_id)
    if default_power is not None:
        spec[NOMINAL_POWER_DEFAULT_KEY] = default_power
        entered_annual = _entered_annual_kwh(raw)
        if consumer_type == "generic" and entered_annual is not None:
            spec[ANNUAL_KWH_ENTERED_KEY] = float(entered_annual)
    if "id_locked" in raw:
        spec["id_locked"] = bool(raw.get("id_locked"))
    provisional = str(raw.get("id_provisional_label") or "").strip()
    if provisional and not spec.get("id_locked", True):
        spec["id_provisional_label"] = provisional
    if consumer_type == "generic":
        spec["schedule"] = _normalize_schedule(raw.get("schedule"), consumer=raw)
        # CSV-backed or schedule-less generics keep the configured annual_kwh.
        spec["annual_kwh"] = generic_annual_kwh({**spec, "annual_kwh": raw.get("annual_kwh")})
        if _is_pool_filter_consumer(spec):
            # MILP Sollstunden path — no earnie_role overlay (dm4.pool_filter).
            _copy_pool_filter_milp_fields(raw, spec)
        else:
            _normalize_earnie_role(
                spec,
                raw,
                consumer_id=consumer_id,
                profile_id=profile_id,
                index=index,
            )
    elif consumer_type == "ev":
        _normalize_ev_consumer(
            raw, spec, profile_id=profile_id, index=index
        )
    if consumer_type == "thermal_annual":
        _normalize_thermal_annual_consumer(
            raw,
            spec,
            heating_systems=heating_systems,
            house_thermal=house_thermal,
            persons=persons,
        )
    elif consumer_type == "thermal_rc":
        _normalize_thermal_rc_consumer(raw, spec, profile_id=profile_id, index=index)
    if consumer_type != "thermal_annual" and COOLING_KEY in raw:
        raise ValueError(
            f"profiles '{profile_id}' consumers '{consumer_id}': cooling gehört an den "
            "Haus-Wärme-Verbraucher (type thermal_annual)."
        )
    normalize_points_fields(raw, spec, profile_id=profile_id, index=index)
    _copy_ehal_entity_fields(raw, spec)
    _copy_rod_bindings(raw, spec, profile_id=profile_id)
    if consumer_type == "ev":
        from house_config.wallboxes import resolve_ev_pair

        # After the bindings: the pair view merges the wallbox's charger bindings in.
        resolve_ev_pair(
            spec,
            wallboxes,
            label=f"profiles '{profile_id}' consumers[{index}] '{consumer_id}'",
        )
    return spec


def _copy_rod_bindings(raw: dict, spec: dict, *, profile_id: str) -> None:
    from house_config.heating_rod_bindings import ROD_BINDINGS_KEY, normalize_rod_bindings

    if ROD_BINDINGS_KEY not in raw:
        return
    label = f"profiles '{profile_id}' consumers '{spec['id']}'"
    if spec["type"] != "thermal_annual":
        raise ValueError(
            f"{label}: {ROD_BINDINGS_KEY} gehört an den Haus-Wärme-Verbraucher "
            "(type thermal_annual)."
        )
    spec[ROD_BINDINGS_KEY] = normalize_rod_bindings(
        raw[ROD_BINDINGS_KEY], consumer_id=spec["id"], label=label
    )


def _attach_ehal_entity_fields(out: dict, consumer: dict) -> None:
    from house_config.heating_rod_bindings import ROD_BINDINGS_KEY

    if consumer.get("ehal_bindings"):
        out["ehal_bindings"] = dict(consumer["ehal_bindings"])
    if consumer.get(ROD_BINDINGS_KEY):
        out[ROD_BINDINGS_KEY] = dict(consumer[ROD_BINDINGS_KEY])


def _copy_loxone_io_fields(consumer: dict, out: dict, *, outputs: bool = True) -> None:
    if consumer.get("loxone_inputs"):
        out["loxone_inputs"] = dict(consumer["loxone_inputs"])
    if outputs and consumer.get("loxone_outputs"):
        out["loxone_outputs"] = dict(consumer["loxone_outputs"])


def _serialize_generic_fields(consumer: dict, out: dict) -> None:
    if not nominal_power_is_default(consumer):
        out["annual_kwh"] = consumer.get("annual_kwh", 0.0)
    elif consumer.get(ANNUAL_KWH_ENTERED_KEY) is not None:
        out["annual_kwh"] = consumer[ANNUAL_KWH_ENTERED_KEY]
    # else: derived from the default power; the next load derives it again from the schedule.
    if consumer.get("schedule"):
        out["schedule"] = consumer["schedule"]
    if _is_pool_filter_consumer(consumer):
        _copy_pool_filter_milp_fields(consumer, out)
    elif consumer.get("earnie_role"):
        out["earnie_role"] = consumer["earnie_role"]
    rec = consumer.get("appliance_recommendation")
    if isinstance(rec, dict):
        cleaned = dict(rec)
        cleaned.pop("default_runtime_h", None)
        out["appliance_recommendation"] = cleaned
    _copy_loxone_io_fields(consumer, out, outputs=False)


def _serialize_ev_fields(consumer: dict, out: dict) -> None:
    out["min_on_quarterhours"] = consumer.get("min_on_quarterhours", 1)
    out["battery_capacity_kwh"] = consumer["battery_capacity_kwh"]
    out["charging_schedule"] = consumer["charging_schedule"]
    _copy_loxone_io_fields(consumer, out)


# Consumer-owned part of a normalized thermal_annual ``thermal`` block. The building fields
# belong to the house profile (``house_config.house_thermal``), the generation fields to the
# heating-system catalog.
_THERMAL_ANNUAL_CONSUMER_FIELDS = (
    "solar_thermal_area_m2",
    "solar_thermal_tilt_deg",
    "solar_thermal_azimuth_deg",
)


def _serialize_thermal_annual_fields(consumer: dict, out: dict) -> None:
    thermal = consumer["thermal"]
    out.pop("nominal_power_kw", None)
    # The absent-mode setback is stored at the house (thermal.absent_mode_enabled).
    out.pop("absent_mode_enabled", None)
    for key in _THERMAL_ANNUAL_CONSUMER_FIELDS:
        out[key] = thermal[key]
    out["heating_system_id"] = consumer["heating_system_id"]
    # Optional fields the normalizer reads (normalize_thermal_annual_consumer); a save must keep them.
    for key in ("optimizer_flex", "max_on_quarterhours", "max_pulses_per_day"):
        if key in consumer:
            out[key] = consumer[key]
    if consumer.get("thermal_flex_window"):
        out["thermal_flex_window"] = dict(consumer["thermal_flex_window"])
    if consumer.get(COOLING_KEY):
        out[COOLING_KEY] = serialize_cooling(consumer[COOLING_KEY])
    _copy_loxone_io_fields(consumer, out)


def _serialize_thermal_rc_fields(consumer: dict, out: dict) -> None:
    rc = consumer.get("thermal_rc")
    if isinstance(rc, dict):
        out["thermal_rc"] = dict(rc)
    if consumer.get("min_on_quarterhours") is not None:
        out["min_on_quarterhours"] = consumer["min_on_quarterhours"]
    if consumer.get("heating_power_threshold_kw") is not None:
        out["heating_power_threshold_kw"] = consumer["heating_power_threshold_kw"]
    if consumer.get("actual_temp_step_c") is not None:
        out["actual_temp_step_c"] = consumer["actual_temp_step_c"]
    _copy_loxone_io_fields(consumer, out)
    if consumer.get("thermal_control"):
        out["thermal_control"] = dict(consumer["thermal_control"])


def nominal_power_is_default(consumer: dict) -> bool:
    """``nominal_power_kw`` is the unchanged documented default of a value the file lacked."""
    default = consumer.get(NOMINAL_POWER_DEFAULT_KEY)
    return default is not None and float(consumer.get("nominal_power_kw") or 0.0) == float(default)


def _serialize_consumer(consumer: dict) -> dict:
    out: dict = {
        "id": consumer["id"],
        "label": consumer["label"],
        "type": consumer["type"],
    }
    if not nominal_power_is_default(consumer):
        out["nominal_power_kw"] = consumer["nominal_power_kw"]
    if "id_locked" in consumer:
        out["id_locked"] = bool(consumer.get("id_locked"))
    provisional = str(consumer.get("id_provisional_label") or "").strip()
    if provisional and not out.get("id_locked", True):
        out["id_provisional_label"] = provisional
    if consumer.get("profile_csv"):
        out["profile_csv"] = consumer["profile_csv"]
    out["use_profile_csv"] = bool(consumer.get("use_profile_csv", False))
    out["absent_mode_enabled"] = bool(consumer.get("absent_mode_enabled", False))
    out[INTERNAL_GAIN_FACTOR_KEY] = normalize_consumer_gain_factor(
        consumer.get(INTERNAL_GAIN_FACTOR_KEY),
        consumer_type=consumer["type"],
        label=f"consumer '{consumer['id']}'",
        consumer_id=consumer["id"],
    )
    if consumer["type"] == "generic":
        _serialize_generic_fields(consumer, out)
    elif consumer["type"] == "ev":
        _serialize_ev_fields(consumer, out)
    if consumer["type"] == "thermal_annual" and consumer.get("thermal"):
        _serialize_thermal_annual_fields(consumer, out)
    elif consumer["type"] == "thermal_rc":
        _serialize_thermal_rc_fields(consumer, out)
    serialize_points_fields(consumer, out)
    _attach_ehal_entity_fields(out, consumer)
    if consumer["type"] == "ev":
        from house_config.wallboxes import split_ev_view

        split_ev_view(consumer, out)
    return out
