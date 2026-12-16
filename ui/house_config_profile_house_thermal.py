"""House-profile group „Heizung“ with the switch „Heizung betrachten“: building, heating
system („Haus Wärme“), control, gains; the absence setback renders in the group „Abwesenheit“.

The building's thermal properties belong to the house (``house_config.house_thermal``). Off
(default for a new house): the section's fields and the „Haus Wärme“ row are hidden and not
planned; the stored values are kept and come back when the switch is turned on again.
"""
from __future__ import annotations

from typing import Callable

import streamlit as st

from house_config.house_gains import (
    BASELOAD_GAIN_FACTOR_KEY,
    GROSS_FLOOR_AREA_KEY,
    GROSS_TO_LIVING_AREA_FACTOR,
    INTERNAL_GAINS_KEY,
    SOLAR_GAINS_KEY,
    WINDOW_DIRECTIONS,
    default_solar_gains_for_new_house,
    internal_gain_descriptor,
    normalize_baseload_gain_factor,
    suggested_window_areas_m2,
)
from house_config.house_thermal import (
    HEATING_ENABLED_KEY,
    HOUSE_THERMAL_KEY,
    PERSONS_KEY,
    default_house_thermal,
)
from house_config.profile_schema_defaults import profile_default
from house_config.thermal_labels import building_class_option_label
from ui.number_format import format_general
from ui.form_layout import (
    WIDE_LABEL_RATIOS,
    labeled_checkbox,
    labeled_number_input,
    labeled_selectbox,
)
from ui.house_config_profile_session import _scoped_key

# Run-local copy of the section's values for the consumer forms rendered after it.
_STATE_KEY = "house_heating_state"
_HEAT_LOSS_KEY = "house_heat_loss_kw_per_k"
_ABSENT_USE_KEY = "absent_mode_enabled"
_ABSENT_REDUCTION_KEY = "absent_temp_reduction_c"
_WINDOW_LABELS = {"s": "Süd", "e": "Ost", "w": "West", "n": "Nord"}
_MASS_LABELS = {
    "leicht": "Leicht (50 Wh/m²K)",
    "mittel": "Mittel (90 Wh/m²K)",
    "schwer": "Schwer (130 Wh/m²K)",
}


def house_heating_state(session_scope: str) -> dict:
    """Values of the section in this run (``heating_enabled``, ``persons``, ``thermal``)."""
    state = st.session_state.get(_scoped_key(session_scope, _STATE_KEY))
    if not isinstance(state, dict):
        raise RuntimeError(
            "Hausprofil: Heizungszustand fehlt – die Gruppe „Heizung“ hat in diesem Lauf "
            "noch nicht gerendert."
        )
    return state


def thermal_preview_fields(state: dict) -> dict:
    """Building fields of a „Haus Wärme“ preview (kWh/a), as the loader places them."""
    from house_config.house_thermal import consumer_thermal_from_house

    thermal = state.get(HOUSE_THERMAL_KEY) or default_house_thermal()
    out = consumer_thermal_from_house(thermal, int(state[PERSONS_KEY]))
    if state.get(INTERNAL_GAINS_KEY):
        out[INTERNAL_GAINS_KEY] = state[INTERNAL_GAINS_KEY]
    return out


def _render_building_fields(stored: dict, *, session_scope: str) -> dict:
    from optimizer.thermal_house import BUILDING_MASS_C_WH_PER_M2K

    out: dict = {
        "living_area_m2": float(
            labeled_number_input(
                "Wohnfläche (m²)",
                min_value=0.0,
                value=float(stored["living_area_m2"]),
                key=_scoped_key(session_scope, "house_thermal_area"),
            )
        ),
    }
    out["building_class"] = int(
        labeled_selectbox(
            "Gebäudeklasse",
            options=[1, 2, 3, 4],
            index=int(stored["building_class"]) - 1,
            format_func=building_class_option_label,
            key=_scoped_key(session_scope, "house_thermal_class"),
        )
    )
    mass_options = list(BUILDING_MASS_C_WH_PER_M2K.keys())
    out["building_mass"] = labeled_selectbox(
        "Bauweise (Wärmespeicher)",
        options=mass_options,
        index=mass_options.index(stored["building_mass"]),
        format_func=lambda key: _MASS_LABELS.get(key, key),
        key=_scoped_key(session_scope, "house_thermal_mass"),
    )
    st.caption(
        "DIN V 18599-2: wirksame Wärmekapazität C = Wert × Wohnfläche "
        "(für Aufheizen/Auskühlen in Übergangszeiten)."
    )
    use_exact_hwb = labeled_checkbox(
        "Genaue HWB-Angabe",
        value="hwb_kwh_m2" in stored,
        key=_scoped_key(session_scope, "house_thermal_hwb_use"),
    )
    if use_exact_hwb:
        from data.heating_need import specific_heating_kwh_m2

        default_hwb = float(
            stored.get("hwb_kwh_m2") or specific_heating_kwh_m2(out["building_class"])
        )
        out["hwb_kwh_m2"] = float(
            labeled_number_input(
                "HWB (kWh/m²a)",
                min_value=0.1,
                value=default_hwb,
                step=1.0,
                key=_scoped_key(session_scope, "house_thermal_hwb"),
            )
        )
    _render_gross_floor_area(stored, out, session_scope=session_scope)
    return out


def _render_gross_floor_area(stored: dict, out: dict, *, session_scope: str) -> None:
    living = float(out["living_area_m2"])
    use_gross = labeled_checkbox(
        "Bruttogrundfläche angeben",
        value=GROSS_FLOOR_AREA_KEY in stored,
        key=_scoped_key(session_scope, "house_thermal_gross_use"),
        help=(
            "Der HWB im Energieausweis bezieht sich auf die Bruttogrundfläche (BGF). Ohne "
            "Angabe rechnet Earnie wie SUSI mit Wohnfläche × 1,25."
        ),
    )
    if use_gross:
        out[GROSS_FLOOR_AREA_KEY] = float(
            labeled_number_input(
                "Bruttogrundfläche BGF (m²)",
                min_value=0.1,
                value=float(stored.get(GROSS_FLOOR_AREA_KEY) or living * GROSS_TO_LIVING_AREA_FACTOR),
                step=1.0,
                key=_scoped_key(session_scope, "house_thermal_gross"),
            )
        )
    else:
        st.caption(
            f"Bezugsfläche des HWB: Wohnfläche × 1,25 = "
            f"{living * GROSS_TO_LIVING_AREA_FACTOR:.0f} m² Bruttogrundfläche."
        )


def _render_solar_gain_fields(stored: dict, out: dict, *, session_scope: str) -> None:
    """Fenster und solare Gewinne (SUSI P2); bei „aus“ bleiben die Werte gespeichert."""
    block = dict(stored[SOLAR_GAINS_KEY])
    windows = dict(block["window_area_m2"])
    enabled = bool(
        labeled_checkbox(
            "Solare Gewinne durch Fenster",
            value=bool(block["enabled"]),
            key=_scoped_key(session_scope, "house_solar_enabled"),
            help=(
                "Ein: Die Sonne durch die Fenster heizt das Haus mit. Das ändert die "
                "Ergebnisse: Der Heizbedarf verschiebt sich aus sonnigen Mittagsstunden in "
                "Nacht und Übergangszeit; der Jahres-Heizwärmebedarf bleibt beim HWB."
            ),
        )
    )
    if enabled:
        for direction in WINDOW_DIRECTIONS:
            windows[direction] = float(
                labeled_number_input(
                    f"Fensterfläche {_WINDOW_LABELS[direction]} (m²)",
                    min_value=0.0,
                    value=float(windows[direction]),
                    step=0.5,
                    key=_scoped_key(session_scope, f"house_window_{direction}"),
                )
            )
        suggestion = suggested_window_areas_m2(
            float(out["living_area_m2"]), gross_floor_area_m2=out.get(GROSS_FLOOR_AREA_KEY)
        )
        st.caption(
            "Vorschlag nach SUSI (Quader, 2 Geschosse, Fensteranteil S 20 %, O/W 10 %, "
            "N 6 %): "
            + ", ".join(
                f"{_WINDOW_LABELS[d]} {format_general(suggestion[d])} m²" for d in WINDOW_DIRECTIONS
            )
            + "."
        )
        block["g_value"] = float(
            labeled_number_input(
                "g-Wert Verglasung",
                min_value=0.05,
                max_value=1.0,
                value=float(block["g_value"]),
                step=0.05,
                key=_scoped_key(session_scope, "house_solar_g"),
                help="Gesamtenergiedurchlassgrad (SUSI 0,55–0,65).",
            )
        )
        block["frame_shading_factor"] = float(
            labeled_number_input(
                "Abminderung Rahmen / Verschattung",
                min_value=0.05,
                max_value=1.0,
                value=float(block["frame_shading_factor"]),
                step=0.05,
                ratios=WIDE_LABEL_RATIOS,
                key=_scoped_key(session_scope, "house_solar_frame"),
                help="Rahmenanteil, Laibung, Vorsprünge, Verschmutzung (SUSI 0,4–0,65).",
            )
        )
    block["enabled"] = enabled
    block["window_area_m2"] = windows
    out[SOLAR_GAINS_KEY] = block


def _render_baseload_gain(value: float, *, session_scope: str) -> float:
    return float(
        labeled_number_input(
            "Grundlast als Wärme im Haus (Anteil)",
            min_value=0.0,
            max_value=1.0,
            value=float(value),
            step=0.05,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, "house_baseload_gain"),
            help=(
                "Interne Gewinne: Anteil des Haushaltsstroms (Grundlast), der als Wärme im "
                "beheizten Volumen landet. Standard 0,8 (Abzug für Außenbeleuchtung, Abluft, "
                "Warmwasser im Abfluss). Der Anteil je Verbraucher steht beim Verbraucher."
            ),
        )
    )


def _render_heat_loss_override(stored: dict, out: dict, *, session_scope: str) -> None:
    """Expert override of H; fills the slot ``_render_comfort_fields`` left (or drops it)."""
    h_value = float(stored.get(_HEAT_LOSS_KEY) or 0.0)
    h_input = labeled_number_input(
        "Haus-Verlustkoeffizient H (kW/K, 0 = auto aus HWB)",
        min_value=0.0,
        value=h_value,
        step=0.01,
        format="%.3f",
        key=_scoped_key(session_scope, "house_thermal_h"),
    )
    if float(h_input) > 0.0:
        out[_HEAT_LOSS_KEY] = float(h_input)
    else:
        out.pop(_HEAT_LOSS_KEY, None)


def _render_building_store_fields(stored: dict, out: dict, *, session_scope: str) -> None:
    """Comfort band of the building as a store (HeatControl P6); defaults are not written."""
    from house_config.house_thermal import COMFORT_AREA_SHARE_MIN, COMFORT_MAX_K
    from house_config.profile_schema_defaults import house_thermal_default

    fields = (
        (
            "comfort_below_k",
            "Komfortband für Earnie: kälter um (K)",
            "Earnie darf das Haus um so viele K unter die Solltemperatur auskühlen lassen, "
            "wenn der Strom gerade teuer ist. 0 = Gebäude nicht als Speicher nutzen.",
        ),
        (
            "comfort_above_k",
            "Komfortband für Earnie: wärmer um (K)",
            "Earnie darf das Haus um so viele K über die Solltemperatur aufheizen, wenn der "
            "Strom gerade günstig ist. 0 = Gebäude nicht als Speicher nutzen.",
        ),
    )
    for key, label, help_text in fields:
        value = float(
            labeled_number_input(
                label,
                min_value=0.0,
                max_value=COMFORT_MAX_K,
                value=float(stored.get(key, house_thermal_default(key))),
                step=0.1,
                help=help_text,
                key=_scoped_key(session_scope, f"house_thermal_{key}"),
            )
        )
        _set_unless_default(out, key, value)
    share = float(
        labeled_number_input(
            "Komfortband: Anteil der Wohnfläche",
            min_value=COMFORT_AREA_SHARE_MIN,
            max_value=1.0,
            value=float(stored.get("comfort_area_share", house_thermal_default("comfort_area_share"))),
            step=0.05,
            help=(
                "Anteil der Wohnfläche, deren Räume beim Komfortband mitmachen (z. B. nur die "
                "Räume mit Fußbodenheizung). Der Raumtemperatur-Fühler soll das Mittel genau "
                "dieser Räume melden."
            ),
            key=_scoped_key(session_scope, "house_thermal_comfort_area_share"),
        )
    )
    _set_unless_default(out, "comfort_area_share", share)


def _set_unless_default(out: dict, key: str, value: float) -> None:
    from house_config.profile_schema_defaults import house_thermal_default

    if value != float(house_thermal_default(key)):
        out[key] = value
    else:
        out.pop(key, None)


def _render_comfort_fields(stored: dict, out: dict, *, session_scope: str) -> None:
    out["target_temp_c"] = float(
        labeled_number_input(
            "Solltemperatur (°C)",
            value=float(stored["target_temp_c"]),
            step=0.5,
            key=_scoped_key(session_scope, "house_thermal_target_temp"),
        )
    )
    out["house_tolerance_c"] = float(
        labeled_number_input(
            "Heizband Toleranz (K)",
            min_value=0.05,
            value=float(stored["house_tolerance_c"]),
            step=0.1,
            key=_scoped_key(session_scope, "house_thermal_tolerance"),
        )
    )
    out["heating_limit_c"] = float(
        labeled_number_input(
            "Heizgrenze (°C Außentemperatur)",
            value=float(stored["heating_limit_c"]),
            step=0.5,
            help="Oberhalb dieser Tagesmitteltemperatur wird nicht geheizt.",
            key=_scoped_key(session_scope, "house_thermal_heating_limit"),
        )
    )
    _render_building_store_fields(stored, out, session_scope=session_scope)
    # Rendered last (group „Experte“, ``_render_heat_loss_override``); the slot keeps the
    # key order of the saved block.
    out[_HEAT_LOSS_KEY] = None
    # Rendered in the group „Abwesenheit“ (``render_absence_setback``). The slots keep the key
    # order of the saved block and hold this run's values until then.
    out[_ABSENT_USE_KEY] = bool(
        st.session_state.get(
            _scoped_key(session_scope, "house_thermal_absent_use"),
            stored[_ABSENT_USE_KEY],
        )
    )
    out[_ABSENT_REDUCTION_KEY] = float(
        st.session_state.get(
            _scoped_key(session_scope, "house_thermal_absent_reduction"),
            stored[_ABSENT_REDUCTION_KEY],
        )
    )


def render_absence_setback(state: dict, *, session_scope: str) -> None:
    """Heating setback during absence (group „Abwesenheit“); only with the heating on.

    Writes into the ``thermal`` block of ``state`` (slots set by the group „Heizung“).
    """
    if not state[HEATING_ENABLED_KEY]:
        return
    thermal = state[HOUSE_THERMAL_KEY]
    thermal[_ABSENT_USE_KEY] = bool(
        labeled_checkbox(
            "Heizung absenken wenn abwesend",
            value=bool(thermal[_ABSENT_USE_KEY]),
            key=_scoped_key(session_scope, "house_thermal_absent_use"),
            help=(
                "Bei wirksamem Abwesenheitsmodus (Live): Solltemperatur − Absenkung, "
                "Warmwasser 0."
            ),
        )
    )
    thermal[_ABSENT_REDUCTION_KEY] = float(
        labeled_number_input(
            "Temperaturabsenkung wenn abwesend (K)",
            min_value=0.0,
            value=float(thermal[_ABSENT_REDUCTION_KEY]),
            step=0.5,
            ratios=WIDE_LABEL_RATIOS,
            key=_scoped_key(session_scope, "house_thermal_absent_reduction"),
        )
    )


def render_house_heating_section(
    *,
    session_scope: str,
    existing: dict,
    persons: int,
    annual_kwh: float,
    render_system: Callable[[], tuple[int | None, dict | None]],
) -> tuple[dict, tuple[int | None, dict | None]]:
    """Switch, building fields, heating system, control, gains; returns the state and the
    result of ``render_system`` (index and edited item of the „Haus Wärme“ row).

    State: ``heating_enabled``, ``persons``, ``thermal`` (``None`` for a house that never had
    the section on; with the switch off the stored block passes through unchanged), the
    profile's ``baseload_internal_gain_factor`` and the internal-gain inputs of the „Haus
    Wärme“ preview (SUSI P2; other consumers as stored, they are auto-saved on every change).
    ``persons`` comes from the field „Personen im Haushalt“ (SUSI P6).

    ``render_system`` renders the block „Heizsystem“ below the building fields; it runs after
    the state is stored, because its heat-load hint and year estimate read the building,
    control and gain fields rendered below it. With the switch off it does not run.
    """
    from ui.house_config_profile_heating_system import on_heating_switch

    enabled = bool(
        labeled_checkbox(
            "Heizung betrachten",
            value=bool(existing.get(HEATING_ENABLED_KEY, profile_default(HEATING_ENABLED_KEY))),
            key=_scoped_key(session_scope, "house_heating_enabled"),
            on_change=on_heating_switch,
            args=(session_scope,),
            help=(
                "Ein: Earnie plant die Heizung mit den Gebäudedaten und dem Heizsystem dieser "
                "Gruppe; fehlt das Heizsystem, legt das Einschalten es an. Aus: Heizung wird "
                "nicht geplant, ihr Verbrauch bleibt in der Grundlast; eingegebene Werte "
                "bleiben gespeichert."
            ),
        )
    )
    stored_thermal = existing.get(HOUSE_THERMAL_KEY)
    baseload_gain = normalize_baseload_gain_factor(
        existing.get(BASELOAD_GAIN_FACTOR_KEY), label="Hausprofil"
    )
    system_slot = None
    if not enabled:
        st.caption(
            "Heizung wird nicht betrachtet: kein Heizsystem, der Heizungsverbrauch bleibt in "
            "der Grundlast."
        )
        state = {
            HEATING_ENABLED_KEY: False,
            PERSONS_KEY: int(persons),
            HOUSE_THERMAL_KEY: stored_thermal,
        }
    else:
        stored = stored_thermal
        if stored is None:
            # New building block: solar gains start on with the SUSI window suggestion.
            stored = default_house_thermal()
            stored[SOLAR_GAINS_KEY] = default_solar_gains_for_new_house(
                float(stored["living_area_m2"])
            )
        st.markdown("**Gebäude**")
        thermal = _render_building_fields(stored, session_scope=session_scope)
        system_slot = st.container()
        st.markdown("**Regelung**")
        _render_comfort_fields(stored, thermal, session_scope=session_scope)
        st.markdown("**Wärmegewinne**")
        _render_solar_gain_fields(stored, thermal, session_scope=session_scope)
        baseload_gain = _render_baseload_gain(baseload_gain, session_scope=session_scope)
        with st.expander("Experte", key=_scoped_key(session_scope, "house_heating_expert")):
            _render_heat_loss_override(stored, thermal, session_scope=session_scope)
        state = {
            HEATING_ENABLED_KEY: True,
            PERSONS_KEY: int(persons),
            HOUSE_THERMAL_KEY: thermal,
        }
    state[BASELOAD_GAIN_FACTOR_KEY] = baseload_gain
    state[INTERNAL_GAINS_KEY] = internal_gain_descriptor(
        annual_kwh=float(annual_kwh),
        baseload_factor=baseload_gain,
        consumers=[
            c for c in existing.get("consumers") or [] if c.get("type") != "thermal_annual"
        ],
    )
    st.session_state[_scoped_key(session_scope, _STATE_KEY)] = state
    if system_slot is None:
        return state, (None, None)
    with system_slot:
        return state, render_system()


def house_heating_payload(state: dict) -> dict:
    """Profile keys of the section for the house-profile save."""
    from house_config.house_cooling import COOLING_ENABLED_KEY

    out = {
        HEATING_ENABLED_KEY: state[HEATING_ENABLED_KEY],
        COOLING_ENABLED_KEY: bool(state.get(COOLING_ENABLED_KEY, False)),
        PERSONS_KEY: state[PERSONS_KEY],
        BASELOAD_GAIN_FACTOR_KEY: state[BASELOAD_GAIN_FACTOR_KEY],
    }
    if state.get(HOUSE_THERMAL_KEY) is not None:
        out[HOUSE_THERMAL_KEY] = dict(state[HOUSE_THERMAL_KEY])
    return out
