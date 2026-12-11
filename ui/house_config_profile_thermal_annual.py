"""thermal_annual consumer fields of the house profile editor (split from house_config_profile_thermal)."""
from __future__ import annotations

import logging

from ui.number_format import format_decimal, format_general
from ui.house_config_profile_session import _live_markers_enabled, _scoped_key
import streamlit as st
from house_config.profile_schema_defaults import (
    consumer_default,
    heat_storage_default,
)
from ui.form_layout import (
    WIDE_LABEL_RATIOS,
    labeled_checkbox,
    labeled_number_input,
    labeled_selectbox,
)


_HEAT_SOURCE_LABELS = {
    "heat_pump": "Wärmepumpe",
    "oil": "Öl",
    "gas": "Gas",
    "pellets": "Pellets",
    "district_heat": "Fernwärme",
    "wood": "Stückholz",
    "electric_direct": "Stromheizung (direkt)",
}
_HEAT_PUMP_LABELS = {"luft": "Luft", "erde": "Erde (Sole)", "grundwasser": "Grundwasser"}
_FUEL_UNIT_LABELS = {
    "ct_per_liter": "ct/l",
    "ct_per_kwh": "ct/kWh",
    "eur_per_ton": "€/t",
    "eur_per_rm": "€/rm",
}


def _heat_source_select_start(existing: dict) -> tuple[str, str]:
    """Start values ``(type, heat_pump_type)`` of the heat-source selectboxes.

    The expander preview uses the same values: on the switch to "Haus Wärme" it runs
    before the selectboxes exist and must compute with what the form is about to show.
    """
    from house_config.heat_source import HEAT_PUMP_TYPES, HEAT_SOURCE_TYPES

    source_type = str(existing.get("type") or "heat_pump")
    if source_type not in HEAT_SOURCE_TYPES:
        source_type = HEAT_SOURCE_TYPES[0]
    hp_type = str(existing.get("heat_pump_type") or "luft")
    if hp_type not in HEAT_PUMP_TYPES:
        hp_type = HEAT_PUMP_TYPES[0]
    return source_type, hp_type


def _render_fuel_price_field(
    heat_source: dict,
    existing: dict,
    index: int,
    *,
    same_type: bool,
    session_scope: str,
) -> None:
    """Optional own fuel price of a fuel heat source (written into ``heat_source``)."""
    from house_config.heat_source import fuel_price_in_unit, fuel_unit, heat_source_defaults

    source_type = heat_source["type"]
    unit = _FUEL_UNIT_LABELS[str(fuel_unit(heat_source))]
    default_price = fuel_price_in_unit({"type": source_type})
    as_of = heat_source_defaults()["fuel_price_as_of"]
    own_price = labeled_checkbox(
        f"Eigener Brennstoffpreis (Standard {format_general(default_price)} {unit}, Stand {as_of})",
        value=same_type and existing.get("fuel_price") not in (None, ""),
        key=_scoped_key(session_scope, f"hc_fuel_price_use_{index}_{source_type}"),
    )
    if own_price:
        heat_source["fuel_price"] = labeled_number_input(
            f"Brennstoffpreis ({unit})",
            min_value=0.01,
            value=float((existing.get("fuel_price") if same_type else None) or default_price),
            step=0.5,
            key=_scoped_key(session_scope, f"hc_fuel_price_{index}_{source_type}"),
        )


def _render_heat_source_fields(thermal: dict, index: int, *, session_scope: str) -> dict:
    """Heat source (SUSI P1): type, heat-pump kind, optional efficiency / fuel price."""
    from house_config.heat_source import (
        HEAT_PUMP_TYPES,
        HEAT_SOURCE_TYPES,
        default_efficiency,
        heat_source_is_electric,
    )

    existing = thermal.get("heat_source") if isinstance(thermal.get("heat_source"), dict) else {}
    start_type, start_hp = _heat_source_select_start(existing)
    source_type = labeled_selectbox(
        "Wärmequelle",
        options=list(HEAT_SOURCE_TYPES),
        index=list(HEAT_SOURCE_TYPES).index(start_type),
        format_func=lambda key: _HEAT_SOURCE_LABELS.get(key, key),
        key=_scoped_key(session_scope, f"hc_heat_source_{index}"),
    )
    heat_source: dict = {"type": source_type}
    if source_type == "heat_pump":
        heat_source["heat_pump_type"] = labeled_selectbox(
            "WP-Typ",
            options=list(HEAT_PUMP_TYPES),
            index=list(HEAT_PUMP_TYPES).index(start_hp),
            format_func=lambda key: _HEAT_PUMP_LABELS.get(key, key),
            key=_scoped_key(session_scope, f"hc_wp_{index}"),
        )
        # COP points (HeatControl P5) have no editor yet: they are kept as stored.
        if existing.get("cop_points"):
            heat_source["cop_points"] = [dict(point) for point in existing["cop_points"]]
            st.caption(
                f"COP-Kennlinie: {len(heat_source['cop_points'])} Punkte aus `components.json` "
                "(`heat_source.cop_points`). Live plant den Wärmespeicher damit statt mit der JAZ."
            )
    # The own values are keyed per source type: Streamlit ignores ``value=`` once a key
    # holds state, so a shared key kept the old type's JAZ / price after a switch.
    same_type = existing.get("type") == source_type
    default_eff = default_efficiency(heat_source)
    eff_label = "JAZ" if source_type == "heat_pump" else "Nutzungsgrad"
    own_eff = labeled_checkbox(
        f"Eigene {eff_label} (Standard {format_decimal(default_eff)})",
        value=same_type and existing.get("efficiency") not in (None, ""),
        key=_scoped_key(session_scope, f"hc_heat_eff_use_{index}_{source_type}"),
    )
    if own_eff:
        heat_source["efficiency"] = labeled_number_input(
            eff_label,
            min_value=0.05,
            value=float((existing.get("efficiency") if same_type else None) or default_eff),
            step=0.05,
            key=_scoped_key(session_scope, f"hc_heat_eff_{index}_{source_type}"),
        )
    if not heat_source_is_electric(heat_source):
        _render_fuel_price_field(
            heat_source, existing, index, same_type=same_type, session_scope=session_scope
        )
    return heat_source


def render_generation_power_fields(
    heat_source: dict,
    existing: dict,
    *,
    power_key: str,
    min_on_key: str,
    heat_load_hint=None,
) -> dict:
    """Heizleistung (thermal kW, every heat source); Mindestlaufzeit only for electric sources.

    ``heat_load_hint``: renders the heat-load hint of the house below the heating power
    (SUSI P7, reference system only); None shows none.

    Returns the catalog fields (``heating_power_kw``, ``min_on_quarterhours``). For an
    electric source the derived electric power (heating power / JAZ or Nutzungsgrad, what the
    optimizer plans with) is shown below the field. There is no start default: an entry
    without heating power shows 0 and saving asks for a value.
    """
    from house_config.heat_source import heat_source_efficiency, heat_source_is_electric
    from house_config.heating_systems import HEATING_POWER_KEY, heating_input_power_kw

    power = float(
        labeled_number_input(
            "Heizleistung (kW, thermisch)",
            min_value=0.0,
            value=float(existing.get(HEATING_POWER_KEY) or 0.0),
            step=0.5,
            help=(
                "Wärmeleistung des Wärmeerzeugers (Typenschild / Auslegung), für jede "
                "Wärmequelle. Sie begrenzt die Wärme, die das Modell je Stunde liefern kann."
            ),
            ratios=WIDE_LABEL_RATIOS,
            key=power_key,
        )
    )
    fields: dict = {HEATING_POWER_KEY: power}
    if power <= 0.0:
        st.warning("Heizleistung eintragen (muss größer als 0 sein).")
    if heat_load_hint is not None:
        heat_load_hint()
    if not heat_source_is_electric(heat_source):
        return fields
    if power > 0.0:
        eff_label = "JAZ" if heat_source["type"] == "heat_pump" else "Nutzungsgrad"
        st.caption(
            f"≈ {format_decimal(heating_input_power_kw(heat_source, power))} kW elektrisch bei "
            f"{eff_label} {format_decimal(heat_source_efficiency(heat_source))} (damit plant der Optimierer)."
        )
    if heat_source["type"] == "heat_pump":
        fields.update(_render_heating_surface_field(existing, key=f"{power_key}__surface"))
    fields["min_on_quarterhours"] = int(
        labeled_number_input(
            "Mindestlaufzeit (Viertelstunden)",
            min_value=1,
            value=int(
                existing.get("min_on_quarterhours")
                or consumer_default("min_on_quarterhours", consumer_type="thermal_annual")
            ),
            ratios=WIDE_LABEL_RATIOS,
            key=min_on_key,
        )
    )
    return fields


HEATING_SURFACE_HELP = (
    "Leistung der Heizflächen je m² bei Normaußentemperatur. Daraus folgt die "
    "Vorlauftemperatur (W/m² / 3 + 31,7 °C), mit der Earnie den COP der Wärmepumpe je Stunde "
    "rechnet. Richtwerte: Fußbodenheizung 25, Niedertemperatur-Heizkörper 70, Heizkörper im "
    "Altbau 85 W/m²."
)


def _suggested_heating_surface(existing: dict) -> float:
    """Richtwert by the house's building class (normalized consumer), else class 3."""
    from house_config.heating_surface import SURFACE_BY_BUILDING_CLASS
    from house_config.profile_schema_defaults import house_thermal_default

    thermal = existing.get("thermal")
    raw = thermal.get("building_class") if isinstance(thermal, dict) else None
    building_class = int(house_thermal_default("building_class") if raw in (None, "") else raw)
    return SURFACE_BY_BUILDING_CLASS[building_class]


def _existing_heating_surface(existing: dict) -> float | None:
    """Catalog entry: top level; normalized consumer: next to the heat source in ``thermal``."""
    from house_config.heating_systems import HEATING_SURFACE_KEY

    if existing.get(HEATING_SURFACE_KEY) not in (None, ""):
        return float(existing[HEATING_SURFACE_KEY])
    thermal = existing.get("thermal")
    if isinstance(thermal, dict) and thermal.get(HEATING_SURFACE_KEY) not in (None, ""):
        return float(thermal[HEATING_SURFACE_KEY])
    return None


def _render_heating_surface_field(existing: dict, *, key: str) -> dict:
    """Heizflächenleistung of a heat pump (SUSI P7).

    Without a stored value the field starts at the Richtwert of the building class and says
    so; the value is written only when the user saves the form.
    """
    from house_config.heating_systems import HEATING_SURFACE_KEY
    from optimizer.heat_pump_default_cop import flow_temperature_c

    surface = float(
        labeled_number_input(
            "Heizflächenleistung (W/m²)",
            min_value=0.0,
            value=float(_existing_heating_surface(existing) or _suggested_heating_surface(existing)),
            step=5.0,
            help=HEATING_SURFACE_HELP,
            ratios=WIDE_LABEL_RATIOS,
            key=key,
        )
    )
    if surface <= 0.0:
        st.warning(
            "Heizflächenleistung eintragen (Fußbodenheizung 25, Niedertemperatur-Heizkörper 70, "
            "Heizkörper im Altbau 85 W/m²)."
        )
        return {HEATING_SURFACE_KEY: surface}
    caption = f"Vorlauftemperatur ≈ {format_decimal(flow_temperature_c(surface))} °C."
    if _existing_heating_surface(existing) is None:
        caption += " Richtwert nach Gebäudeklasse; bitte prüfen."
    st.caption(caption)
    return {HEATING_SURFACE_KEY: surface}


HEATING_ROD_HINT = (
    "Der Heizstab hat keinen festen Jahresverbrauch und steht deshalb weder im "
    "Jahresverbrauch noch in den Verbrauchsdaten. Wann er läuft, plant der Optimierer: "
    "im Szenarien-Explorer (Ergebnisspalte „<Kennung des Verbrauchers>_heating_rod“), "
    "im Live-Betrieb über die EHAL-Signale des Heizstabs (EHAL-Com)."
)


def render_heat_load_hint(thermal: dict, *, location: dict) -> None:
    """Heizlast-Richtwert next to the heating power (SUSI P7): a hint, never written.

    An archive that cannot be reached is shown as a message (no invented value).
    """
    from data.heat_load import KW_PER_PERSON, heat_load_hint

    if float(thermal.get("living_area_m2", 0.0) or 0.0) <= 0.0:
        st.caption("Heizlast-Richtwert: Wohnfläche in der Gruppe „Heizung“ eintragen.")
        return
    house_profile = {"latitude": location["latitude"], "longitude": location["longitude"]}
    try:
        hint = heat_load_hint(thermal, house_profile=house_profile)
    except Exception as exc:  # archive unreachable or incomplete: shown, never a default value
        logging.getLogger(__name__).warning("Heizlast-Richtwert nicht verfügbar: %s", exc)
        st.info(
            "Heizlast-Richtwert nicht verfügbar: das Open-Meteo-Archiv der letzten 10 Jahre "
            f"ließ sich nicht laden ({exc})."
        )
        return
    climate = hint.climate
    st.caption(
        f"Heizlast-Richtwert ≈ {format_decimal(hint.heat_load_kw)} kW: "
        f"{format_decimal(hint.annual_space_heat_kwh, 0)} kWh/a Raumwärme bei "
        f"Normaußentemperatur {format_decimal(climate.design_temp_c)} °C (kältestes "
        f"Tagesmittel {climate.first_year}–{climate.last_year}), "
        f"{format_decimal(climate.hgt_kd_per_year, 0)} Heizgradtage 20/12 und "
        f"{format_decimal(KW_PER_PERSON)} kW je Person für Warmwasser. Nur ein Hinweis; "
        "maßgeblich ist die Heizleistung der Anlage."
    )


def _render_heating_rod_fields(
    consumer: dict, index: int, *, session_scope: str
) -> list[dict]:
    """Heating rod part (only with heat storage); η = 1 into the store, planned by the MILP."""
    from house_config.heat_source import (
        HEATING_ROD_PART_ID,
        HEATING_ROD_PART_TYPE,
        heating_rod_part,
    )

    existing = heating_rod_part(consumer)
    enabled = labeled_checkbox(
        "Heizstab im Wärmespeicher",
        value=existing is not None,
        key=_scoped_key(session_scope, f"hc_rod_use_{index}"),
    )
    if not enabled:
        return []
    power = labeled_number_input(
        "Heizstab Leistung (kW)",
        min_value=0.1,
        value=float((existing or {}).get("nominal_power_kw") or 3.0),
        step=0.5,
        help=(
            "Lädt den Wärmespeicher mit Wirkungsgrad 1. Der Optimierer setzt ihn ein, "
            "wenn Strom günstiger ist als Wärme aus der Hauptquelle."
        ),
        ratios=WIDE_LABEL_RATIOS,
        key=_scoped_key(session_scope, f"hc_rod_kw_{index}"),
    )
    st.caption(HEATING_ROD_HINT)
    return [
        {
            "id": HEATING_ROD_PART_ID,
            "type": HEATING_ROD_PART_TYPE,
            "nominal_power_kw": float(power),
        }
    ]


def _render_wp_annual_metric(item: dict, *, location: dict) -> None:
    """Heat demand (kWh_th/a) as the main figure, below it electricity / fuel of the system."""
    from data.modeled_climate import (
        thermal_annual_fuel_kwh_from_archive,
        thermal_annual_heat_kwh_from_archive,
        thermal_annual_kwh_from_archive,
    )
    from house_config.heat_source import heat_source_is_electric

    latitude = location["latitude"]
    longitude = location["longitude"]

    from data.solar_horizon import stored_horizon_fields

    # The horizon of the form shades collector and windows of the estimate (SUSI P3a).
    horizon_fields = stored_horizon_fields(location)
    thermal_preview = {**item, "latitude": latitude, "longitude": longitude, **horizon_fields}
    house_profile = {
        "latitude": latitude,
        "longitude": longitude,
        "default_pv_tilt": location["default_pv_tilt"],
        "default_pv_azimuth": location["default_pv_azimuth"],
        **horizon_fields,
    }
    heat_annual, ref_year = thermal_annual_heat_kwh_from_archive(
        thermal_preview, house_profile=house_profile
    )
    st.metric("Geschätzter Wärmebedarf (kWh_th/a)", f"{heat_annual:.0f}")
    st.caption(
        "Wärme, die das Heizsystem liefert: Raumwärme und Warmwasser abzüglich Solarthermie. "
        "Fast unabhängig vom Heizsystem; nur Heizleistung und Speicherverlust wirken darauf."
    )
    if heat_source_is_electric(item["heat_source"]):
        wp_annual, _ = thermal_annual_kwh_from_archive(
            thermal_preview, house_profile=house_profile, reference_year=ref_year
        )
        st.metric("Strombedarf mit diesem Heizsystem (kWh/a)", f"{wp_annual:.0f}")
    else:
        fuel_annual, _ = thermal_annual_fuel_kwh_from_archive(
            thermal_preview, house_profile=house_profile, reference_year=ref_year
        )
        st.metric(
            "Brennstoffbedarf mit diesem Heizsystem (kWh/a Endenergie)", f"{fuel_annual:.0f}"
        )
    st.caption(
        f"Basis: Open-Meteo-Archiv {ref_year} "
        f"({format_decimal(latitude, 4)}°N, {format_decimal(longitude, 4)}°E)"
    )


def _render_thermal_storage_fields(
    thermal: dict,
    index: int,
    *,
    session_scope: str,
) -> dict | None:
    """Optional heat storage; volume 0 disables coupled path (legacy open-loop)."""
    existing = thermal.get("heat_storage") if isinstance(thermal.get("heat_storage"), dict) else {}
    volume = labeled_number_input(
        "Wärmespeicher Volumen (Liter)",
        min_value=0.0,
        value=float(
            existing.get("volume_liters") or heat_storage_default("volume_liters")
        ),
        step=50.0,
        help=(
            "0 = bisheriges Modell (Solar als Tages-Gutschrift). "
            ">0 = gekoppelt: Solar und WP speisen den Speicher, Hausbedarf entnimmt."
        ),
        ratios=WIDE_LABEL_RATIOS,
        key=_scoped_key(session_scope, f"hc_storage_vol_{index}"),
    )
    if float(volume) <= 0.0:
        return None
    return {
        "volume_liters": float(volume),
        "heat_loss_kw_per_k": labeled_number_input(
            "Wärmespeicher Verlust (kW/K)",
            min_value=0.0,
            value=float(
                existing.get("heat_loss_kw_per_k")
                or heat_storage_default("heat_loss_kw_per_k")
            ),
            step=0.005,
            format="%.3f",
            help=(
                "U des Speichers gegen Umgebung (typ. ~0.005–0.02), "
                "nicht Gebäude-LT+LV aus dem Energieausweis. "
                "Zu groß → Sommer-WP-Bedarf trotz Solar zu hoch."
            ),
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_storage_u_{index}"),
        ),
        "setpoint_c": labeled_number_input(
            "Wärmespeicher Soll (°C)",
            value=float(
                existing.get("setpoint_c", heat_storage_default("setpoint_c"))
            ),
            step=1.0,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_storage_set_{index}"),
        ),
        "tolerance_c": labeled_number_input(
            "Wärmespeicher Toleranz (K)",
            min_value=0.1,
            value=float(
                existing.get("tolerance_c") or heat_storage_default("tolerance_c")
            ),
            step=0.5,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_storage_tol_{index}"),
        ),
        "boost_k": labeled_number_input(
            "Wärmespeicher Boost (K)",
            min_value=0.0,
            value=float(existing.get("boost_k", heat_storage_default("boost_k")) or 0.0),
            step=1.0,
            help=(
                "Um so viel hebt die Regelung das Soll an, wenn Earnie die Wärmepumpe "
                "freigibt (Freigabe 1 bzw. SG-Ready-Zustand 3). Earnie lädt auf Vorrat "
                "bis Soll + Boost. 0 = nur bis zum Soll."
            ),
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_storage_boost_{index}"),
        ),
    }


def _reference_system_heading(consumer: dict, *, session_scope: str) -> str:
    """Section heading of the generation fields; names the referenced catalog entry.

    The form consumer carries the generation fields inline, not ``heating_system_id``; the
    reference comes from the saved house file, as on save (``merge_inline_heating_systems``).
    ``session_scope`` is the profile id (``__new__`` for an unsaved profile).
    """
    from house_config.heating_systems import (
        HEATING_SYSTEM_ID_KEY,
        load_heating_systems_for_house,
        read_raw_json,
        reference_ids_by_profile,
    )
    from runtime_store.persist_paths import resolve_house_profiles_json_path

    house_path = resolve_house_profiles_json_path()
    system_id = str(consumer.get(HEATING_SYSTEM_ID_KEY) or "").strip()
    if not system_id:
        refs = reference_ids_by_profile(read_raw_json(house_path)).get(session_scope, {})
        system_id = refs.get(str(consumer.get("id") or ""), "")
    entry = load_heating_systems_for_house(house_path).get(system_id) if system_id else None
    if entry is None:
        return "**Heizsystem (Referenzsystem, wird beim Speichern angelegt)**"
    return f"**Heizsystem (Referenzsystem: {entry['label']})**"


def _preview_input_power_kw(item: dict) -> float:
    """Input power of the edited system for previews; 0 while the heating power is missing."""
    from house_config.heating_systems import HEATING_POWER_KEY, heating_input_power_kw

    power = float(item.get(HEATING_POWER_KEY) or 0.0)
    if power <= 0.0:
        return 0.0
    return heating_input_power_kw(item["heat_source"], power)


def _render_reference_system_fields(
    item: dict,
    consumer: dict,
    thermal: dict,
    index: int,
    *,
    session_scope: str,
    location: dict | None = None,
) -> None:
    """Generation fields; saving moves them into the referenced ``heating_systems[]`` entry.

    With ``location`` the heat-load hint of the house sits below the heating power.
    """
    st.markdown(_reference_system_heading(consumer, session_scope=session_scope))
    st.caption(
        "Die eingebaute Heizung. Weitere Heizsysteme für den Vergleich im Szenario-Explorer "
        "im Bereich „Heizsysteme“ oben anlegen."
    )
    item["heat_source"] = _render_heat_source_fields(
        thermal, index, session_scope=session_scope
    )
    from ui.house_config_heating_change import reserve_gate_slot

    reserve_gate_slot(session_scope, index)
    item.update(
        render_generation_power_fields(
            item["heat_source"],
            consumer,
            power_key=_scoped_key(session_scope, f"hc_heat_power_{index}"),
            min_on_key=_scoped_key(session_scope, f"hc_ta_min_qh_{index}"),
            heat_load_hint=(
                None
                if location is None
                else lambda: _render_house_heat_load_hint(session_scope, location)
            ),
        )
    )
    if item["heat_source"]["type"] != "heat_pump":
        # The heating-surface power belongs to a heat pump (SUSI P7): after a switch to another
        # source the loaded value must not travel into the new catalog entry.
        from house_config.heating_systems import HEATING_SURFACE_KEY

        item.pop(HEATING_SURFACE_KEY, None)
        thermal.pop(HEATING_SURFACE_KEY, None)
        if isinstance(item.get("thermal"), dict):
            item["thermal"].pop(HEATING_SURFACE_KEY, None)
    # Form preview only (expander kWh/a, CSV scaling); saving drops it, the loader derives it.
    item["nominal_power_kw"] = _preview_input_power_kw(item)
    storage = _render_thermal_storage_fields(
        thermal, index, session_scope=session_scope
    )
    if storage is not None:
        item["heat_storage"] = storage
        from ui.house_config_live_band import render_live_band_override

        render_live_band_override(consumer)
        parts = _render_heating_rod_fields(consumer, index, session_scope=session_scope)
        if parts:
            item["parts"] = parts


def _heating_surface_ready(item: dict) -> bool:
    """A heat pump needs its heating-surface power (> 0) before the year estimate can run;
    the field above already warns while it is 0 (SUSI P7)."""
    from house_config.heating_systems import HEATING_SURFACE_KEY

    if item["heat_source"].get("type") != "heat_pump":
        return True
    return float(item.get(HEATING_SURFACE_KEY) or 0.0) > 0.0


def _render_house_heat_load_hint(session_scope: str, location: dict) -> None:
    from ui.house_config_profile_house_thermal import (
        house_heating_state,
        thermal_preview_fields,
    )

    render_heat_load_hint(
        thermal_preview_fields(house_heating_state(session_scope)), location=location
    )


def _render_thermal_annual_fields(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
    location: dict,
) -> dict:
    """„Haus Wärme“: collector, heating system and consumption estimate.

    The building fields come from the house group „Heizung“; the returned
    item holds only the consumer's own fields.
    """
    from ui.house_config_profile_house_thermal import (
        house_heating_state,
        thermal_preview_fields,
    )

    thermal = consumer.get("thermal") or consumer
    st.caption(
        "Gebäudedaten (Wohnfläche, HWB, Solltemperatur, …) stehen oben in der Gruppe "
        "„Heizung“."
    )
    item = _render_thermal_solar_fields(
        thermal,
        index,
        session_scope=session_scope,
        default_tilt=location["default_pv_tilt"],
        default_azimuth=location["default_pv_azimuth"],
    )
    _render_reference_system_fields(
        item, consumer, thermal, index, session_scope=session_scope, location=location
    )
    if _live_markers_enabled():
        st.caption(
            "WP-Bindings unter **Daemon Control → EHAL-Com** "
            "(Entity-Mapping, `flex.*`) pflegen."
        )
    if item["nominal_power_kw"] > 0.0 and _heating_surface_ready(item):
        preview = {**thermal_preview_fields(house_heating_state(session_scope)), **item}
        _render_wp_annual_metric(preview, location=location)
    return item


def _render_thermal_solar_fields(
    thermal: dict,
    index: int,
    *,
    session_scope: str,
    default_tilt: float | None = None,
    default_azimuth: float | None = None,
) -> dict:
    if default_tilt is None:
        default_tilt = consumer_default("solar_thermal_tilt_deg")
    if default_azimuth is None:
        default_azimuth = consumer_default("solar_thermal_azimuth_deg")
    tilt_fallback = int(thermal.get("solar_thermal_tilt_deg", default_tilt))
    azimuth_fallback = int(thermal.get("solar_thermal_azimuth_deg", default_azimuth))
    return {
        "solar_thermal_area_m2": labeled_number_input(
            "Solar-Kollektor Fläche (m²)",
            min_value=0.0,
            value=float(
                thermal.get("solar_thermal_area_m2")
                or consumer_default("solar_thermal_area_m2")
            ),
            step=1.0,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_solar_area_{index}"),
        ),
        "solar_thermal_tilt_deg": labeled_number_input(
            "Solar-Kollektor Neigung (°)",
            min_value=0,
            max_value=90,
            value=tilt_fallback,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_solar_tilt_{index}"),
        ),
        "solar_thermal_azimuth_deg": labeled_number_input(
            "Solar-Kollektor Azimut (°)",
            min_value=-180,
            max_value=180,
            value=azimuth_fallback,
            help="0 = Süd, -90 = Ost, 90 = West",
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, f"hc_solar_azimuth_{index}"),
        ),
    }


def _profile_geo_from_session(session_scope: str) -> tuple[float | None, float | None, str | None]:
    """Live Standort widgets — form edit drops lat/lon from thermal_rc until save."""
    lat_key = _scoped_key(session_scope, "house_profile_latitude")
    lon_key = _scoped_key(session_scope, "house_profile_longitude")
    land_key = _scoped_key(session_scope, "house_profile_land")
    lat = float(st.session_state[lat_key]) if lat_key in st.session_state else None
    lon = float(st.session_state[lon_key]) if lon_key in st.session_state else None
    timezone_name = None
    if land_key in st.session_state:
        from house_config.geo_timezone import timezone_for_land

        timezone_name = timezone_for_land(str(st.session_state[land_key]))
    return lat, lon, timezone_name


def _overlay_session_fields(target: dict, session_scope: str, fields) -> None:
    """Copy live widget values (``(field, key_suffix, cast)``) into ``target``."""
    for field, key_suffix, cast in fields:
        key = _scoped_key(session_scope, key_suffix)
        if key in st.session_state:
            target[field] = cast(st.session_state[key])


def _overlay_profile_geo(target: dict, session_scope: str) -> None:
    lat, lon, timezone_name = _profile_geo_from_session(session_scope)
    if lat is not None:
        target["latitude"] = lat
    if lon is not None:
        target["longitude"] = lon
    if timezone_name:
        target["timezone_name"] = timezone_name


def _overlay_generic_schedule(preview: dict, index: int, session_scope: str) -> None:
    sched = dict(preview.get("schedule") or {})
    _overlay_session_fields(
        sched,
        session_scope,
        (
            ("runs_per_week", f"hc_runs_{index}", int),
            ("duration_h", f"hc_duration_{index}", float),
        ),
    )
    preview["schedule"] = sched


def _overlay_ev_fields(preview: dict, index: int, session_scope: str) -> None:
    _overlay_session_fields(
        preview,
        session_scope,
        (
            ("battery_capacity_kwh", f"hc_ev_cap_{index}", float),
            ("min_power_kw", f"hc_ev_min_{index}", float),
        ),
    )
    sched = dict(preview.get("charging_schedule") or {})
    _overlay_session_fields(
        sched,
        session_scope,
        (
            ("target_soc_percent", f"hc_ev_target_soc_{index}", float),
            ("charging_efficiency", f"hc_ev_eff_{index}", float),
        ),
    )
    preview["charging_schedule"] = sched


def _overlay_thermal_rc_fields(preview: dict, index: int, session_scope: str) -> None:
    rc = dict(preview.get("thermal_rc") or {})
    _overlay_session_fields(
        rc,
        session_scope,
        (
            ("water_volume_liters", f"hc_rc_vol_{index}", float),
            ("setpoint_c", f"hc_rc_set_{index}", float),
            ("tolerance_c", f"hc_rc_tol_{index}", float),
            ("heat_loss_kw_per_k", f"hc_rc_u_{index}", float),
            ("heating_efficiency", f"hc_rc_eff_{index}", float),
        ),
    )
    _overlay_profile_geo(rc, session_scope)
    preview["thermal_rc"] = rc


def _overlay_thermal_annual_fields(
    preview: dict, index: int, session_scope: str
) -> None:
    from ui.house_config_profile_house_thermal import (
        house_heating_state,
        thermal_preview_fields,
    )

    preview.update(thermal_preview_fields(house_heating_state(session_scope)))
    stored = preview.get("heat_source") if isinstance(preview.get("heat_source"), dict) else {}
    start_type, start_hp = _heat_source_select_start(stored)
    heat_source = {**stored, "type": start_type, "heat_pump_type": start_hp}
    _overlay_session_fields(
        heat_source,
        session_scope,
        (
            ("type", f"hc_heat_source_{index}", str),
            ("heat_pump_type", f"hc_wp_{index}", str),
        ),
    )
    if heat_source.get("type") != stored.get("type"):
        heat_source.pop("efficiency", None)
        heat_source.pop("fuel_price", None)
    if heat_source.get("type") != "heat_pump":
        heat_source.pop("heat_pump_type", None)
        heat_source.pop("cop_points", None)
    preview["heat_source"] = heat_source
    _overlay_session_fields(
        preview, session_scope, (("heating_power_kw", f"hc_heat_power_{index}", float),)
    )
    preview["nominal_power_kw"] = _preview_input_power_kw(preview)
    _overlay_profile_geo(preview, session_scope)


def _live_consumer_for_annual(
    consumer: dict,
    index: int,
    *,
    session_scope: str,
) -> dict:
    """Overlay live widget values onto consumer so expander kWh/a matches edits."""
    preview = dict(consumer)
    nom_key = _scoped_key(session_scope, f"hc_nom_{index}")
    if nom_key in st.session_state:
        preview["nominal_power_kw"] = float(st.session_state[nom_key])
    type_key = _scoped_key(session_scope, f"hc_type_{index}")
    if type_key in st.session_state:
        preview["type"] = st.session_state[type_key]
    c_type = str(preview.get("type", "generic"))
    if c_type == "generic":
        _overlay_generic_schedule(preview, index, session_scope)
    elif c_type == "thermal_annual":
        _overlay_thermal_annual_fields(preview, index, session_scope)
    elif c_type == "ev":
        _overlay_ev_fields(preview, index, session_scope)
    elif c_type == "thermal_rc":
        _overlay_thermal_rc_fields(preview, index, session_scope)
    return preview
