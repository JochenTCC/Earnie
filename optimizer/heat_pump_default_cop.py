"""Default COP curve of a heat pump by type and temperature."""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from optimizer.heat_pump_cop import CopCurve

KELVIN = 273.15
HEAT_EXCHANGER_OFFSET_K = 5.0
# °C. Source: SUSI (Energieinstitut Vorarlberg).
AIR_SOURCE_HOLD_ABOVE_C = 12.0
SOURCE_OUTDOOR = "outdoor"
SOURCE_FIXED = "fixed"

# Source: SUSI (Energieinstitut Vorarlberg).
FLOW_TEMP_PER_W_PER_M2 = 1.0 / 3.0
FLOW_TEMP_OFFSET_C = 31.7
# °C. Source: SUSI (Energieinstitut Vorarlberg).
HOT_WATER_SINK_C = 60.0

_AIR_SOURCE_GRID_C = tuple(float(t) for t in range(-25, int(AIR_SOURCE_HOLD_ABOVE_C) + 1))
_SINK_GRID_C = tuple(float(t) for t in range(20, 81, 5))


@dataclass(frozen=True)
class CopNormPoint:
    source_c: float
    sink_c: float
    cop: float


def flow_temperature_c(heating_surface_w_per_m2: float) -> float:
    """Flow temperature [°C] of space heating."""
    value = float(heating_surface_w_per_m2)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(f"Heizflächenleistung muss > 0 W/m² sein (ist {value:g}).")
    return value * FLOW_TEMP_PER_W_PER_M2 + FLOW_TEMP_OFFSET_C


def carnot_cop(quality: float, source_c: float, sink_c: float) -> float:
    """COP for a source and sink temperature."""
    t_hot = float(sink_c) + HEAT_EXCHANGER_OFFSET_K + KELVIN
    t_cold = float(source_c) - HEAT_EXCHANGER_OFFSET_K + KELVIN
    lift = t_hot - t_cold
    if lift <= 0.0:
        raise ValueError(
            f"Senke {sink_c:g} °C liegt nicht über der Quelle {source_c:g} °C; "
            "kein COP der Carnot-Form."
        )
    return float(quality) * t_hot / lift


def quality_factor(norm: CopNormPoint) -> float:
    """Quality factor of a heat pump."""
    if norm.cop <= 0.0:
        raise ValueError(f"COP am Normpunkt muss > 0 sein (ist {norm.cop:g}).")
    return norm.cop / carnot_cop(1.0, norm.source_c, norm.sink_c)


def heat_pump_type_norm(hp_type: str) -> tuple[CopNormPoint, str]:
    """Norm point and source kind of a heat pump type from the defaults file."""
    from house_config.heat_source import heat_source_defaults

    types = heat_source_defaults()["heat_pump_types"]
    if hp_type not in types:
        raise ValueError(f"Wärmepumpentyp '{hp_type}' unbekannt (erlaubt: {', '.join(types)}).")
    entry = types[hp_type]
    raw = entry["cop_norm_point"]
    source = str(entry["source"])
    if source not in (SOURCE_OUTDOOR, SOURCE_FIXED):
        raise ValueError(f"Wärmepumpentyp '{hp_type}': source '{source}' unbekannt.")
    norm = CopNormPoint(
        source_c=float(raw["source_c"]), sink_c=float(raw["sink_c"]), cop=float(raw["cop"])
    )
    return norm, source


def default_cop_curve(hp_type: str, *, scale: float = 1.0) -> CopCurve:
    """Default curve of a heat pump type as a grid, optionally scaled (``jaz_scale_factor``)."""
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError(f"Skalierung der COP-Kennlinie muss > 0 sein (ist {scale:g}).")
    norm, source = heat_pump_type_norm(hp_type)
    quality = quality_factor(norm) * float(scale)
    sources = _AIR_SOURCE_GRID_C if source == SOURCE_OUTDOOR else (norm.source_c,)
    grid = tuple(
        tuple(carnot_cop(quality, src, sink) for sink in _SINK_GRID_C) for src in sources
    )
    return CopCurve(source_c=sources, sink_c=_SINK_GRID_C, cop=grid)


def jaz_scale_factor(
    curve: CopCurve,
    *,
    jaz: float,
    source_c: Sequence[float],
    heat_kwh: Sequence[float],
    sink_c: Sequence[float],
) -> float:
    """Scale factor of ``curve`` for the given ``jaz``."""
    if not (len(source_c) == len(heat_kwh) == len(sink_c)):
        raise ValueError("jaz_scale_factor: Quelle, Wärme und Senke brauchen gleich viele Werte.")
    if not math.isfinite(jaz) or jaz <= 0.0:
        raise ValueError(f"JAZ muss > 0 sein (ist {jaz:g}).")
    heat_total = 0.0
    electric_total = 0.0
    for src, heat, sink in zip(source_c, heat_kwh, sink_c):
        heat = float(heat)
        if heat < 0.0:
            raise ValueError(f"jaz_scale_factor: negative Wärme ({heat:g} kWh).")
        if heat <= 0.0:
            continue
        heat_total += heat
        electric_total += heat / curve.cop_at(float(src), float(sink))
    if heat_total <= 0.0:
        raise ValueError("jaz_scale_factor: das Jahr hat keinen Wärmebedarf.")
    raw_spf = heat_total / electric_total
    return float(jaz) / raw_spf


SPEC_HP_TYPE = "heat_pump_type"
SPEC_SURFACE = "heating_surface_w_per_m2"
SPEC_COP_POINTS = "cop_points"


def heat_pump_cop_spec(thermal: dict) -> dict | None:
    """COP inputs of a normalized ``thermal`` block (JSON-able); None for every other source."""
    from house_config.heating_systems import HEATING_SURFACE_KEY

    heat_source = thermal["heat_source"]
    if heat_source.get("type") != "heat_pump":
        return None
    surface = thermal.get(HEATING_SURFACE_KEY)
    if surface in (None, ""):
        raise ValueError(
            "Wärmepumpe ohne Heizflächenleistung (heating_surface_w_per_m2 im Heizsystem): "
            "Konfiguration migrieren (Streamlit-Seite „Konfigurations-Migration“ oder "
            "python -m scripts.migrate_config --config-dir <config>) oder den Wert im "
            "Hauskonfigurator (Abschnitt Heizsystem) eintragen."
        )
    if not float(surface) > 0.0:
        raise ValueError(
            f"Heizflächenleistung muss > 0 W/m² sein (ist {float(surface):g}): im "
            "Hauskonfigurator (Abschnitt Heizsystem) eintragen, z. B. Fußbodenheizung 25, "
            "Niedertemperatur-Heizkörper 70, Heizkörper im Altbau 85 W/m²."
        )
    spec: dict = {SPEC_HP_TYPE: str(heat_source["heat_pump_type"]), SPEC_SURFACE: float(surface)}
    if heat_source.get("cop_points"):
        spec[SPEC_COP_POINTS] = [dict(point) for point in heat_source["cop_points"]]
    return spec


@dataclass(frozen=True)
class HourlyCop:
    """COP of one plant by outdoor temperature."""

    curve: CopCurve
    fixed_source_c: float | None
    space_sink_c: float
    hot_water_sink_c: float = HOT_WATER_SINK_C
    scale: float = 1.0

    def _source(self, ambient_c: float) -> float:
        return float(ambient_c) if self.fixed_source_c is None else self.fixed_source_c

    def at(self, ambient_c: float, sink_c: float) -> float:
        return self.curve.cop_at(self._source(ambient_c), sink_c) * self.scale

    def space(self, ambient_c: float) -> float:
        return self.at(ambient_c, self.space_sink_c)

    def hot_water(self, ambient_c: float) -> float:
        return self.at(ambient_c, self.hot_water_sink_c)

    def mixed(self, ambient_c: float, space_kw: float, hot_water_kw: float) -> float:
        """COP of space heat and hot water together."""
        space_kw = max(0.0, float(space_kw))
        hot_water_kw = max(0.0, float(hot_water_kw))
        total = space_kw + hot_water_kw
        if total <= 0.0:
            return self.space(ambient_c)
        electric = space_kw / self.space(ambient_c) + hot_water_kw / self.hot_water(ambient_c)
        return total / electric


def space_heat_weights(
    ambient_c: Sequence[float],
    *,
    heating_limit_c: float,
    target_temp_c: float,
    annual_space_heat_kwh: float,
) -> list[float]:
    """Space heat [kWh] per hour."""
    degree_hours = [
        max(0.0, float(target_temp_c) - float(t)) if float(t) < float(heating_limit_c) else 0.0
        for t in ambient_c
    ]
    total_dh = sum(degree_hours)
    if total_dh <= 0.0:
        return [0.0] * len(degree_hours)
    return [float(annual_space_heat_kwh) * dh / total_dh for dh in degree_hours]


def hourly_cop_profile(
    cop: HourlyCop,
    ambient_c: Sequence[float],
    *,
    space_heat_kwh: Sequence[float],
    hot_water_kwh_per_hour: float,
) -> list[float]:
    """COP of each hour."""
    if len(space_heat_kwh) != len(ambient_c):
        raise ValueError("hourly_cop_profile: Außentemperatur und Raumwärme brauchen gleich viele Stunden.")
    return [
        cop.mixed(t, space, hot_water_kwh_per_hour)
        for t, space in zip(ambient_c, space_heat_kwh)
    ]


def _unscaled_hourly_cop(spec: dict) -> HourlyCop:
    hp_type = str(spec[SPEC_HP_TYPE])
    norm, source = heat_pump_type_norm(hp_type)
    fixed = None if source == SOURCE_OUTDOOR else norm.source_c
    flow = flow_temperature_c(float(spec[SPEC_SURFACE]))
    if spec.get(SPEC_COP_POINTS):
        from optimizer.heat_pump_cop import cop_curve_from_points

        curve = cop_curve_from_points(spec[SPEC_COP_POINTS], label="heat_source")
    else:
        curve = default_cop_curve(hp_type)
    return HourlyCop(curve=curve, fixed_source_c=fixed, space_sink_c=flow)


def scaled_hourly_cop(spec: dict, scale: float) -> HourlyCop:
    """COP model of a plant with a known scale factor."""
    base = _unscaled_hourly_cop(spec)
    if spec.get(SPEC_COP_POINTS) and abs(float(scale) - 1.0) > 1e-12:
        raise ValueError("Eigene COP-Punkte sind absolut und werden nicht skaliert.")
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError(f"Skalierung der COP-Kennlinie muss > 0 sein (ist {scale:g}).")
    return HourlyCop(
        curve=base.curve,
        fixed_source_c=base.fixed_source_c,
        space_sink_c=base.space_sink_c,
        hot_water_sink_c=base.hot_water_sink_c,
        scale=float(scale),
    )


def hourly_cop(
    spec: dict,
    *,
    jaz: float,
    ambient_c: Sequence[float],
    heating_limit_c: float,
    target_temp_c: float,
    annual_space_heat_kwh: float,
    hot_water_kwh_per_hour: float,
) -> HourlyCop:
    """COP model of a plant over a reference year (``ambient_c`` one value per hour)."""
    base = _unscaled_hourly_cop(spec)
    if spec.get(SPEC_COP_POINTS):
        return base
    space = space_heat_weights(
        ambient_c,
        heating_limit_c=heating_limit_c,
        target_temp_c=target_temp_c,
        annual_space_heat_kwh=annual_space_heat_kwh,
    )
    hot = float(hot_water_kwh_per_hour)
    sources = [base._source(t) for t in ambient_c] * 2
    heat = [*space, *([hot] * len(space))]
    sinks = [base.space_sink_c] * len(space) + [base.hot_water_sink_c] * len(space)
    factor = jaz_scale_factor(base.curve, jaz=jaz, source_c=sources, heat_kwh=heat, sink_c=sinks)
    return HourlyCop(
        curve=base.curve,
        fixed_source_c=base.fixed_source_c,
        space_sink_c=base.space_sink_c,
        hot_water_sink_c=base.hot_water_sink_c,
        scale=factor,
    )
