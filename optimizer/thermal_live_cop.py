"""Live: efficiency of the heat pump by temperature."""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

from ehal.heat_fields import KIND_SOURCE_TEMP
from optimizer.heat_pump_cop import CopCurve

logger = logging.getLogger(__name__)

EFFICIENCY_JAZ = "jaz"
EFFICIENCY_SOURCE_SIGNAL = "cop_source_signal"
EFFICIENCY_OUTSIDE_FORECAST = "cop_outside_forecast"
EFFICIENCY_DEFAULT_CURVE = "cop_default_curve"
EFFICIENCY_JAZ_NO_SOURCE_VALUE = "jaz_no_source_value"

SEGMENT_STEP_K = 5.0
MAX_SEGMENTS = 4


@dataclass(frozen=True)
class LiveEfficiency:
    """How the Live store plan converts electricity to heat in this cycle."""

    source: str = EFFICIENCY_JAZ
    curve: CopCurve | None = None
    # °C
    source_temp_c: float | None = None
    scale: float = 1.0

    @property
    def by_temperature(self) -> bool:
        return self.curve is not None

    @property
    def own_curve(self) -> bool:
        """True with the user's own ``cop_points``."""
        return self.by_temperature and self.source != EFFICIENCY_DEFAULT_CURVE


def _warn_no_source_value_once(cid: str) -> None:
    from optimizer.live_cycle_scope import cycle_memo

    def _log() -> bool:
        logger.warning(
            "Wärmepumpe '%s': %s ist gemappt, liefert aber keinen Wert. Live plant in diesem "
            "Zyklus mit der JAZ und lädt nicht über den Sollwert – Signal im Backend prüfen.",
            cid,
            KIND_SOURCE_TEMP,
        )
        return True

    cycle_memo(("heat_source_temp_no_value", cid), _log)


def resolve_live_efficiency(
    consumer: dict,
    feedback: dict[str, float | None],
    *,
    house_profile: dict | None = None,
) -> LiveEfficiency:
    """Efficiency of this cycle from the heating system's COP points and the feedback reads."""
    from house_config.heat_source import consumer_heat_source, heat_source_cop_curve

    heat_source = consumer_heat_source(consumer)
    curve = heat_source_cop_curve(heat_source)
    if curve is None:
        if heat_source.get("type") != "heat_pump":
            return LiveEfficiency()
        return default_curve_efficiency(consumer, house_profile)
    if KIND_SOURCE_TEMP not in feedback:
        return LiveEfficiency(source=EFFICIENCY_OUTSIDE_FORECAST, curve=curve)
    value = feedback[KIND_SOURCE_TEMP]
    if value is None:
        _warn_no_source_value_once(str(consumer.get("id") or "?"))
        return LiveEfficiency(source=EFFICIENCY_JAZ_NO_SOURCE_VALUE)
    return LiveEfficiency(
        source=EFFICIENCY_SOURCE_SIGNAL, curve=curve, source_temp_c=float(value)
    )


def default_curve_scale(consumer: dict, house_profile: dict | None) -> float:
    """Scale factor of the default curve."""
    from optimizer.thermal_live_house import _thermal_with_nominal
    from optimizer.thermal_parameters import house_thermal_parameters

    if house_profile is None:
        raise ValueError(
            f"Wärmepumpe '{consumer.get('id') or '?'}': Standard-COP-Kennlinie braucht das "
            "Hausprofil (Referenzjahr für die Skalierung auf die JAZ)."
        )
    thermal = consumer.get("thermal") or consumer
    scale = house_thermal_parameters(
        _thermal_with_nominal(thermal, consumer), house_profile=house_profile
    ).heat_pump_cop_scale
    if scale is None:
        raise ValueError(
            f"Wärmepumpe '{consumer.get('id') or '?'}': das Jahresmodell des Referenzjahres "
            "liefert keinen COP-Skalierungsfaktor."
        )
    return float(scale)


def live_hourly_cop(consumer: dict, house_profile: dict | None):
    """``HourlyCop`` of a heat pump for the Live house plan without store."""
    from optimizer.heat_pump_default_cop import (
        SPEC_COP_POINTS,
        heat_pump_cop_spec,
        scaled_hourly_cop,
    )

    thermal = consumer.get("thermal") or consumer
    spec = heat_pump_cop_spec(thermal)
    if spec is None or float(thermal.get("living_area_m2", 0.0) or 0.0) <= 0.0:
        return None
    scale = 1.0 if spec.get(SPEC_COP_POINTS) else default_curve_scale(consumer, house_profile)
    return scaled_hourly_cop(spec, scale)


def default_curve_efficiency(consumer: dict, house_profile: dict | None) -> LiveEfficiency:
    """Efficiency from the default curve; the JAZ without living area."""
    from house_config.heat_source import consumer_heat_source
    from optimizer.heat_pump_default_cop import SOURCE_FIXED, default_cop_curve, heat_pump_type_norm

    thermal = consumer.get("thermal") or consumer
    if float(thermal.get("living_area_m2", 0.0) or 0.0) <= 0.0:
        return LiveEfficiency()
    scale = default_curve_scale(consumer, house_profile)
    hp_type = str(consumer_heat_source(consumer)["heat_pump_type"])
    norm, source = heat_pump_type_norm(hp_type)
    return LiveEfficiency(
        source=EFFICIENCY_DEFAULT_CURVE,
        curve=default_cop_curve(hp_type, scale=scale),
        source_temp_c=norm.source_c if source == SOURCE_FIXED else None,
        scale=float(scale),
    )


def segment_edges_c(band_min_c: float, setpoint_c: float, charge_max_c: float) -> list[float]:
    """Temperatures [°C] between the segments, bottom-up."""
    edges = [float(band_min_c)]
    if setpoint_c > band_min_c + 1e-9:
        edges.append(float(setpoint_c))
    above = float(charge_max_c) - float(setpoint_c)
    if above > 1e-9:
        count = min(MAX_SEGMENTS - (len(edges) - 1), math.ceil(above / SEGMENT_STEP_K - 1e-9))
        edges.extend(float(setpoint_c) + above * (i + 1) / count for i in range(count))
    if len(edges) < 2:
        raise ValueError(
            f"Speicherband ohne Breite ({band_min_c:g} °C bis {charge_max_c:g} °C): "
            "keine COP-Segmente möglich."
        )
    return edges


def segment_cops(
    efficiency: LiveEfficiency, edges_c: list[float], source_c_by_slot: list[float]
) -> list[list[float]]:
    """COP per segment (bottom-up) and slot."""
    curve = efficiency.curve
    if curve is None:
        raise ValueError("COP-Segmente ohne Kennlinie angefordert.")
    return [
        [curve.cop_at(source, upper) for source in source_c_by_slot] for upper in edges_c[1:]
    ]


def efficiency_observability(efficiency: LiveEfficiency, jaz: float) -> dict[str, Any]:
    return {
        "source": efficiency.source,
        "jaz": round(float(jaz), 3),
        "source_temp_c": efficiency.source_temp_c,
        "cop_points": (
            0
            if efficiency.curve is None or not efficiency.own_curve
            else len(efficiency.curve.points())
        ),
        "default_curve": efficiency.source == EFFICIENCY_DEFAULT_CURVE,
        "cop_scale": round(float(efficiency.scale), 4),
    }
