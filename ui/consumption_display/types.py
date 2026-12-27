"""Typen für die gemeinsame Verbrauchs-UI."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ConsumptionDisplayMode(str, Enum):
    CSV_VALIDATION = "csv_validation"
    CONS_DATA = "cons_data"
    MODELED_PROFILE = "modeled_profile"


@dataclass(frozen=True)
class ScenarioConsumerSeries:
    """Stündliche Leistung [kW] je Verbraucher für ein Szenario (index-aligned zu Timestamps)."""

    label: str
    consumer_kw: dict[str, list[float]]


@dataclass(frozen=True)
class ScenarioConsumerOverlayBundle:
    """Alle Szenarien mit einheitlicher Verbraucher-Reihenfolge für Vergleichs-Charts."""

    consumer_ids: list[str]
    consumer_labels: dict[str, str]
    scenarios: tuple[ScenarioConsumerSeries, ...]


@dataclass(frozen=True)
class BaselineOptimizedOverlay:
    """Profil-Baseline vs. optimierter Verbrauch für ein Szenario (gleiche Timestamps)."""

    scenario_label: str
    consumer_ids: list[str]
    consumer_labels: dict[str, str]
    baseline_kw: dict[str, list[float]]
    optimized_kw: dict[str, list[float]]


@dataclass(frozen=True)
class ConsumptionSeriesBundle:
    """Stündliche Verbrauchsserien für Charts und Aggregation."""

    timestamps: list[str]
    consumer_series: dict[str, list[float]]
    baseload: list[float]
    pv: list[float] | None = None
    actual_total: list[float] | None = None
    consumer_labels: dict[str, str] = field(default_factory=dict)
    pv_by_system: dict[str, list[float]] = field(default_factory=dict)
    pv_system_labels: dict[str, str] = field(default_factory=dict)
    pv_by_config: dict[str, list[float]] = field(default_factory=dict)
    pv_config_labels: dict[str, str] = field(default_factory=dict)
    pv_imported: list[float] | None = None
    temp_series: dict[str, list[float]] = field(default_factory=dict)
    temp_labels: dict[str, str] = field(default_factory=dict)
    heat_content_series: dict[str, list[float]] = field(default_factory=dict)
    heat_content_labels: dict[str, str] = field(default_factory=dict)

    def hour_count(self) -> int:
        return len(self.timestamps)

    def consumer_ids(self) -> list[str]:
        return list(self.consumer_series.keys())
