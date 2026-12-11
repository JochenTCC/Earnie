"""Live: efficiency of the heat pump by temperature (HeatControl P5, design § 8.2).

With COP points in the heating system (``heat_source.cop_points``) the Live store plan uses
the curve instead of the JAZ:

- **Source:** ``heatpump.<id>.sens_temperature_source`` held over the horizon where it is
  mapped (the backend reports the source temperature during operation and holds it at
  standstill; Earnie does not filter it), otherwise the outside temperature forecast per slot.
- **Sink:** the store band is split into segments, bottom-up: band minimum to setpoint, above
  it steps of ``SEGMENT_STEP_K``, at most ``MAX_SEGMENTS`` in all. The sink temperature of a
  segment is its upper edge.

A heat pump without points gets the default curve of its type (SUSI P7,
``optimizer.heat_pump_default_cop``), scaled to the JAZ with the factor of the house's
reference year (``ThermalParameters.heat_pump_cop_scale``, the same year model as the house
parameters). Source: the outdoor forecast per slot for air, the norm point's source
temperature for brine and ground water. The default curve is an estimate, so it prices the
heat inside the band only (D3): the band above the setpoint (P5 release) and the forced charge
of SG-Ready state 4 stay bound to the user's own points. Without living area (legacy path
without the house year model) there is no scale factor; the plan keeps the JAZ.

The source signal mapped but without a value in a cycle (own points): a warning, the JAZ for
that cycle, and no charge above the setpoint, because its cost is unknown.
"""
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
# SUSI P7: no own points, the heat pump type's default curve scaled to the JAZ.
EFFICIENCY_DEFAULT_CURVE = "cop_default_curve"
# COP points exist and the source signal is mapped, but it sent no value this cycle.
EFFICIENCY_JAZ_NO_SOURCE_VALUE = "jaz_no_source_value"

SEGMENT_STEP_K = 5.0
MAX_SEGMENTS = 4


@dataclass(frozen=True)
class LiveEfficiency:
    """How the Live store plan converts electricity to heat in this cycle."""

    source: str = EFFICIENCY_JAZ
    curve: CopCurve | None = None
    # Source temperature held over the horizon (signal); None = outside forecast per slot.
    source_temp_c: float | None = None
    # Default curve (SUSI P7): the factor it carries to match the JAZ; 1 for own points.
    scale: float = 1.0

    @property
    def by_temperature(self) -> bool:
        return self.curve is not None

    @property
    def own_curve(self) -> bool:
        """The user's own ``cop_points`` price the heat (not the default curve, D3)."""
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
    """Efficiency of this cycle from the heating system's COP points and the feedback reads.

    ``feedback`` holds the mapped level 3 reads (a mapped kind without a value is ``None``).
    A heat pump without points gets the scaled default curve (needs ``house_profile`` for the
    reference year's scale factor); every other heat source keeps its efficiency.
    """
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
    """Factor that scales the default curve to the JAZ over the house's reference year."""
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
    """``HourlyCop`` of a heat pump for the Live house plan without store (SUSI P7).

    None for every other heat source and without living area (legacy path). Own points are
    absolute (sink: the flow temperature, brine and ground water at the norm source); the
    default curve carries the reference year's scale factor.
    """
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
    """The heat pump type's default curve scaled to the JAZ (SUSI P7); JAZ without living area."""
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
    """Temperatures between the segments, bottom-up, from the band minimum to the maximum."""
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
    """COP per segment (bottom-up) and slot; the sink temperature is the segment's upper edge."""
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
