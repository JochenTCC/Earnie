"""Gestapelte Verbraucher-Balken und Stack-Reihenfolge."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

import config
import pandas as pd

from data.planning_window import UiChartWindow, normalize_hour_slot
from optimizer.appliance_schedule import (
    appliance_as_chart_consumer,
    appliance_column_name,
    appliance_kw_for_slot,
)
from optimizer.targets import (
    consumer_column_name,
    consumer_immediate_charge_column_name,
    consumer_pv_follow_column_name,
)
from runtime_store.history_timeline import PV_IST_COLUMN
from ui.chart_colors import (
    COLOR_STEER_BASELINE,
    COLOR_STEER_DEFAULT,
    COLOR_STEER_ENTLADESPERRE,
    COLOR_STEER_FORCE_CHARGE,
    COLOR_STEER_FORCE_DISCHARGE,
)
from ui.chart_slot_axis import _safe_float, _safe_int_flag

_CONSUMER_BAR_OPACITY = 0.65

_CHART_FLEX_OVERRIDE: ContextVar[list[dict] | None] = ContextVar(
    "chart_flex_override",
    default=None,
)

_RESERVED_KW_COLUMNS = frozenset(
    {
        "PV-Prognose (kW)",
        PV_IST_COLUMN,
        "Verbrauch-Prognose (kW)",
        "Netzbezug (kW)",
        "Geplante Batterie-Aktion (kW)",
        "Ist Batterie-Leistung (kW)",
    }
)


@contextmanager
def chart_flex_consumers_context(flex_consumers: list[dict] | None):
    """Override resolved flex registry for Chart 1 / flow-balance (backtesting bundle)."""
    token = _CHART_FLEX_OVERRIDE.set(
        list(flex_consumers) if flex_consumers is not None else None
    )
    try:
        yield
    finally:
        _CHART_FLEX_OVERRIDE.reset(token)


def _recommendation_appliances(flex_consumers: list[dict]) -> list[dict]:
    """Manual recommendation appliances not already shown as MILP-flex segments."""
    flex_ids = {consumer["id"] for consumer in flex_consumers}
    return [appliance for appliance in config.get_appliances() if appliance["id"] not in flex_ids]


def _chart_known_generics(flex_consumers: list[dict] | None = None) -> list[dict]:
    """House-profile known generics as Chart-1 stack entries (not MILP flex)."""
    from house_config.known_chart_display import chart_known_generics
    from house_config.planning_flex_bridge import _used_chart_color_indices

    flex = flex_consumers if flex_consumers is not None else _chart_flex_consumers()
    used = _used_chart_color_indices(flex)
    for appliance in _recommendation_appliances(flex):
        raw = appliance.get("chart_color_index")
        if raw is None:
            continue
        try:
            used.add(int(raw))
        except (TypeError, ValueError):
            continue
    return chart_known_generics(used_color_indices=used)


def _chart_flex_consumers(*, optimizer_only: bool = True) -> list[dict]:
    """Resolved flex list (config + house-profile planning merge)."""
    override = _CHART_FLEX_OVERRIDE.get()
    if override is not None:
        return list(override)
    from simulation.engine import resolved_flexible_consumers

    scenario = config.get_resolved_runtime_settings()
    return resolved_flexible_consumers(scenario, optimizer_only=optimizer_only)


def _discovered_flex_columns(
    df: pd.DataFrame,
    known_columns: set[str],
    flex_consumers: list[dict],
    *,
    used_color_indices: set[int] | None = None,
) -> list[tuple[dict, str]]:
    """Fallback: any ``{name} (kW)`` column with horizon sum > 0 not yet registered."""
    from house_config.planning_flex_bridge import (
        _allocate_chart_color_index,
        _used_chart_color_indices,
    )

    known_names = {consumer["name"] for consumer in flex_consumers}
    used = set(used_color_indices or ())
    used |= _used_chart_color_indices(flex_consumers)
    discovered: list[tuple[dict, str]] = []
    for column in df.columns:
        if column in known_columns or column in _RESERVED_KW_COLUMNS:
            continue
        if not str(column).endswith(" (kW)"):
            continue
        name = str(column)[: -len(" (kW)")]
        if name in known_names:
            continue
        if df[column].fillna(0.0).sum() <= 0:
            continue
        consumer_id = name.lower().replace(" ", "_").replace("-", "_")
        index = _allocate_chart_color_index(used, consumer_id)
        used.add(index)
        discovered.append(
            (
                {
                    "id": consumer_id,
                    "name": name,
                    "chart_color_index": index,
                },
                column,
            )
        )
    return discovered


_CONSUMER_PV_FOLLOW_PATTERN = "/"


_CONSUMER_IMMEDIATE_CHARGE_PATTERN = "+"


_STACK_ORDER_BY_SA0: dict[str, tuple[str, ...]] = {}


def _consumer_bar_pattern_shapes(
    segment: pd.DataFrame,
    power_col: str,
    pv_follow_col: str | None,
    immediate_col: str | None = None,
) -> list[str]:
    """Muster je Stunde: Sofort-Laden → Karo (+), pv_follow → Schräg (/), sonst Vollfläche."""
    shapes: list[str] = []
    for _, row in segment.iterrows():
        power = _safe_float(row.get(power_col, 0.0))
        if power <= 1e-6:
            shapes.append("")
            continue
        if immediate_col and immediate_col in segment.columns:
            if _safe_int_flag(row.get(immediate_col, 0)) == 1:
                shapes.append(_CONSUMER_IMMEDIATE_CHARGE_PATTERN)
                continue
        if pv_follow_col and pv_follow_col in segment.columns:
            if _safe_int_flag(row.get(pv_follow_col, 0)) == 1:
                shapes.append(_CONSUMER_PV_FOLLOW_PATTERN)
                continue
        shapes.append("")
    return shapes


def _consumer_bar_marker(
    color: str,
    pattern_shapes: list[str],
    opacity: float,
) -> dict:
    marker: dict = {"color": color, "opacity": opacity}
    if any(shape for shape in pattern_shapes):
        # fgcolor muss sich von bgcolor unterscheiden — sonst ist die Schraffur unsichtbar.
        marker["pattern"] = {
            "shape": pattern_shapes,
            "fgcolor": "rgba(255, 255, 255, 0.8)",
            "bgcolor": color,
            "solidity": 0.35,
            "fillmode": "overlay",
        }
    return marker


def _chart_has_immediate_charge_bars(df: pd.DataFrame) -> bool:
    for consumer in _chart_flex_consumers():
        imm_col = consumer_immediate_charge_column_name(consumer)
        power_col = f"{consumer['name']} (kW)"
        if imm_col not in df.columns or power_col not in df.columns:
            continue
        mask = (df[imm_col].fillna(0).astype(int) == 1) & (df[power_col].fillna(0.0) > 0)
        if mask.any():
            return True
    return False


def _chart_has_pv_follow_bars(df: pd.DataFrame) -> bool:
    for consumer in _chart_flex_consumers():
        pv_col = consumer_pv_follow_column_name(consumer)
        power_col = f"{consumer['name']} (kW)"
        if pv_col not in df.columns or power_col not in df.columns:
            continue
        mask = (df[pv_col].fillna(0).astype(int) == 1) & (df[power_col].fillna(0.0) > 0)
        if mask.any():
            return True
    return False


def _is_entladesperre_command(cmd) -> bool:
    return "Entladesperre" in str(cmd)


def get_bar_colors(df: pd.DataFrame) -> list[str]:
    """Batterie-Balkenfarbe je Steuerbefehl (Modus)."""
    colors = []
    for cmd in df["Steuerbefehl"]:
        text = str(cmd)
        if text.startswith("Zwangsladen"):
            colors.append(COLOR_STEER_FORCE_CHARGE)
        elif text.startswith("Zwangsentladen"):
            colors.append(COLOR_STEER_FORCE_DISCHARGE)
        elif _is_entladesperre_command(text):
            colors.append(COLOR_STEER_ENTLADESPERRE)
        elif text == "Baseline":
            colors.append(COLOR_STEER_BASELINE)
        elif text.startswith("Baseline (Ziel)"):
            colors.append(COLOR_STEER_BASELINE)
        else:
            colors.append(COLOR_STEER_DEFAULT)
    return colors


def _column_has_plan(df: pd.DataFrame, col: str) -> bool:
    return col in df.columns and df[col].fillna(0.0).sum() > 0


def _add_color_index(used_indices: set[int], raw) -> None:
    """Add ``raw`` as int to ``used_indices``; ignore missing or non-numeric values."""
    if raw is None:
        return
    try:
        used_indices.add(int(raw))
    except (TypeError, ValueError):
        pass


def _active_consumer_bar_columns(df: pd.DataFrame) -> list[tuple[dict, str]]:
    """Verbraucher-Spalten mit sichtbaren Planwerten (> 0 kWh über den Tag)."""
    from house_config.planning_flex_bridge import _used_chart_color_indices

    flex_consumers = _chart_flex_consumers()
    active: list[tuple[dict, str]] = []
    known_columns: set[str] = set()
    used_indices = _used_chart_color_indices(flex_consumers)
    for consumer in flex_consumers:
        col = consumer_column_name(consumer)
        if _column_has_plan(df, col):
            active.append((consumer, col))
            known_columns.add(col)
    for appliance in _recommendation_appliances(flex_consumers):
        col = appliance_column_name(appliance)
        if _column_has_plan(df, col):
            active.append((appliance_as_chart_consumer(appliance), col))
            known_columns.add(col)
            _add_color_index(used_indices, appliance.get("chart_color_index"))
    known_generics = _chart_known_generics(flex_consumers)
    used_indices |= _used_chart_color_indices(known_generics)
    for consumer in known_generics:
        col = consumer_column_name(consumer)
        if _column_has_plan(df, col):
            active.append((consumer, col))
            known_columns.add(col)
    for consumer, col in _discovered_flex_columns(
        df,
        known_columns,
        flex_consumers,
        used_color_indices=used_indices,
    ):
        active.append((consumer, col))
    return active


def _slot_in_chart_horizon(slot: datetime, chart_window: UiChartWindow | None) -> bool:
    if chart_window is None:
        return True
    normalized = normalize_hour_slot(slot)
    return (
        normalize_hour_slot(chart_window.sa0)
        <= normalized
        <= normalize_hour_slot(chart_window.sa2)
    )


def _add_scheduled_appliance_energy(
    energy: dict[str, float],
    matrix: list[dict],
    chart_window: UiChartWindow | None,
) -> None:
    """Add scheduled appliance kW per MILP-matrix slot inside the horizon, in place."""
    from runtime_store.appliance_schedules import purge_expired

    schedules = purge_expired()
    if not schedules:
        return
    for row in matrix:
        slot = row.get("slot_datetime")
        if not isinstance(slot, datetime) or not _slot_in_chart_horizon(slot, chart_window):
            continue
        for appliance_id, kw in appliance_kw_for_slot(slot, schedules).items():
            energy[appliance_id] = energy.get(appliance_id, 0.0) + kw


def _add_df_column_energy(
    energy: dict[str, float],
    df: pd.DataFrame,
    entries: list[dict],
    column_name,
    *,
    in_horizon,
) -> None:
    """Add ``column_name(entry)`` values of ``df`` rows that pass ``in_horizon``, in place.

    Rows whose ``slot_datetime`` is not a datetime always count.
    """
    for _, row in df.iterrows():
        slot = row.get("slot_datetime")
        if isinstance(slot, datetime) and not in_horizon(slot):
            continue
        for entry in entries:
            col = column_name(entry)
            if col in df.columns:
                energy[entry["id"]] += float(row.get(col, 0.0) or 0.0)


def _appliance_horizon_energy_kwh(
    matrix: list[dict] | None,
    chart_window: UiChartWindow | None,
    df: pd.DataFrame,
) -> dict[str, float]:
    """Geplante Energie (kWh) manueller Geräte über SA₀…SA₂."""
    appliances = _recommendation_appliances(_chart_flex_consumers())
    energy = {appliance["id"]: 0.0 for appliance in appliances}
    if not appliances:
        return energy
    if matrix:
        _add_scheduled_appliance_energy(energy, matrix, chart_window)
        return energy
    _add_df_column_energy(
        energy,
        df,
        appliances,
        appliance_column_name,
        in_horizon=lambda slot: _slot_in_chart_horizon(slot, chart_window),
    )
    return energy


def clear_consumer_stack_order_cache() -> None:
    """Test-Hilfe: Stack-Reihenfolge-Cache leeren."""
    _STACK_ORDER_BY_SA0.clear()


def _known_energy_from_df(
    df: pd.DataFrame,
    chart_window: UiChartWindow | None,
    known_consumers: list[dict],
) -> dict[str, float]:
    """Sum known chart columns from the (already peeled) display DataFrame."""
    energy = {consumer["id"]: 0.0 for consumer in known_consumers}
    if not known_consumers or df is None or df.empty:
        return energy
    _add_df_column_energy(
        energy,
        df,
        known_consumers,
        consumer_column_name,
        in_horizon=lambda slot: _slot_in_chart_horizon(slot, chart_window),
    )
    return energy


def _sum_matrix_horizon_energy(
    energy: dict[str, float],
    matrix: list[dict],
    consumers: list[dict],
    chart_window: UiChartWindow,
) -> None:
    """Add MILP-matrix flex energy inside SA₀…SA₂ to ``energy`` in place."""
    horizon_start = normalize_hour_slot(chart_window.sa0)
    horizon_end = normalize_hour_slot(chart_window.sa2)
    for row in matrix:
        slot = row.get("slot_datetime")
        if not isinstance(slot, datetime):
            continue
        slot = normalize_hour_slot(slot)
        if not (horizon_start <= slot <= horizon_end):
            continue
        for consumer in consumers:
            col = consumer_column_name(consumer)
            energy[consumer["id"]] += float(row.get(col, 0.0) or 0.0)


def _sum_df_horizon_energy(
    energy: dict[str, float],
    df: pd.DataFrame,
    consumers: list[dict],
    chart_window: UiChartWindow,
) -> None:
    """Add display-DataFrame flex energy inside SA₀…SA₂ to ``energy`` in place."""
    horizon_start = normalize_hour_slot(chart_window.sa0)
    horizon_end = normalize_hour_slot(chart_window.sa2)
    for _, row in df.iterrows():
        slot = row.get("slot_datetime")
        if isinstance(slot, datetime):
            slot = normalize_hour_slot(slot)
            if not (horizon_start <= slot <= horizon_end):
                continue
        for consumer in consumers:
            col = consumer_column_name(consumer)
            if col in df.columns:
                energy[consumer["id"]] += float(row.get(col, 0.0) or 0.0)


def _merge_appliance_and_known_energy(
    energy: dict[str, float],
    matrix: list[dict] | None,
    chart_window: UiChartWindow | None,
    df: pd.DataFrame,
    known_consumers: list[dict],
) -> dict[str, float]:
    """Add appliance energy and overwrite known-generic totals from the DataFrame."""
    for appliance_id, kwh in _appliance_horizon_energy_kwh(
        matrix, chart_window, df
    ).items():
        energy[appliance_id] = energy.get(appliance_id, 0.0) + kwh
    for consumer_id, kwh in _known_energy_from_df(
        df, chart_window, known_consumers
    ).items():
        energy[consumer_id] = kwh
    return energy


def _consumer_horizon_energy_kwh(
    matrix: list[dict] | None,
    chart_window: UiChartWindow | None,
    df: pd.DataFrame,
) -> dict[str, float]:
    """Geplante Flex-Energie (kWh) je Verbraucher über SA₀…SA₂."""
    consumers = _chart_flex_consumers()
    known_consumers = _chart_known_generics(consumers)
    energy = {consumer["id"]: 0.0 for consumer in consumers}
    for appliance in _recommendation_appliances(consumers):
        energy[appliance["id"]] = 0.0
    for consumer in known_consumers:
        energy[consumer["id"]] = 0.0
    if matrix and chart_window is not None:
        _sum_matrix_horizon_energy(energy, matrix, consumers, chart_window)
        return _merge_appliance_and_known_energy(
            energy, matrix, chart_window, df, known_consumers
        )
    if chart_window is not None:
        _sum_df_horizon_energy(energy, df, consumers, chart_window)
        return _merge_appliance_and_known_energy(
            energy, None, chart_window, df, known_consumers
        )
    for consumer in consumers:
        col = consumer_column_name(consumer)
        if col in df.columns:
            energy[consumer["id"]] = float(df[col].fillna(0.0).sum())
    return _merge_appliance_and_known_energy(
        energy, matrix, chart_window, df, known_consumers
    )


def _stack_order_cache_key(chart_window: UiChartWindow | None) -> str:
    if chart_window is None:
        return "default"
    return chart_window.sa0.isoformat()


def _consumer_stack_order_ids(
    energy_kwh: dict[str, float],
    cache_key: str,
) -> tuple[str, ...]:
    if cache_key in _STACK_ORDER_BY_SA0:
        return _STACK_ORDER_BY_SA0[cache_key]
    flex = _chart_flex_consumers()
    stack_entries = [
        *flex,
        *(
            appliance_as_chart_consumer(appliance)
            for appliance in _recommendation_appliances(flex)
        ),
        *_chart_known_generics(flex),
    ]
    ordered = sorted(
        stack_entries,
        key=lambda entry: (-energy_kwh.get(entry["id"], 0.0), entry["id"]),
    )
    order = tuple(entry["id"] for entry in ordered)
    _STACK_ORDER_BY_SA0[cache_key] = order
    return order


def ordered_active_consumers_for_stack(
    df: pd.DataFrame,
    *,
    matrix: list[dict] | None = None,
    chart_window: UiChartWindow | None = None,
) -> list[tuple[dict, str]]:
    """Aktive Flex-Verbraucher für gestapelte Chart-1-Balken (größter Bedarf unten)."""
    active = _active_consumer_bar_columns(df)
    if not active:
        return []
    energy = _consumer_horizon_energy_kwh(matrix, chart_window, df)
    order_ids = _consumer_stack_order_ids(energy, _stack_order_cache_key(chart_window))
    order_index = {consumer_id: index for index, consumer_id in enumerate(order_ids)}
    active.sort(key=lambda pair: order_index.get(pair[0]["id"], len(order_ids)))
    return active

