"""Allocation of the slot powers to sources and sinks."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FlowAllocation:
    """Zuordnung der Leistungen eines Slots [kW] nach Herkunft und Ziel."""

    pv_to_load: float
    grid_to_load: float
    discharge_to_load: float
    charge_from_pv: float
    charge_from_grid: float
    export_from_pv: float
    export_from_battery: float

    @property
    def load_kw(self) -> float:
        return self.pv_to_load + self.grid_to_load + self.discharge_to_load

    @property
    def charge_kw(self) -> float:
        return self.charge_from_pv + self.charge_from_grid

    @property
    def export_kw(self) -> float:
        return self.export_from_pv + self.export_from_battery

    @property
    def discharge_kw(self) -> float:
        return self.discharge_to_load + self.export_from_battery


def allocate_slot_flows(
    *,
    pv: float,
    load_kw: float,
    battery_charge: float,
    battery_discharge: float,
    grid_import: float,
    grid_export: float,
) -> FlowAllocation:
    """Verteilt die Leistungen eines Slots [kW] auf Last, Laden und Einspeisung nach Herkunft."""
    load = max(load_kw, 0.0)
    charge = max(battery_charge, 0.0)
    discharge = max(battery_discharge, 0.0)
    export = max(grid_export, 0.0)

    pv_to_load = min(pv, load)
    load_rem = load - pv_to_load
    pv_rem = pv - pv_to_load

    grid_to_load = min(grid_import, load_rem)
    load_rem -= grid_to_load

    discharge_to_load = min(discharge, load_rem)
    discharge_rem = discharge - discharge_to_load

    charge_from_pv = min(charge, pv_rem)
    pv_rem -= charge_from_pv
    charge_from_grid = charge - charge_from_pv

    export_from_pv = min(export, pv_rem)
    export_from_battery = export - export_from_pv

    if export_from_battery > discharge_rem + 1e-6:
        export_from_battery = max(discharge_rem, 0.0)
    discharge_to_load = min(discharge - export_from_battery, load_rem)

    return FlowAllocation(
        pv_to_load=pv_to_load,
        grid_to_load=grid_to_load,
        discharge_to_load=discharge_to_load,
        charge_from_pv=charge_from_pv,
        charge_from_grid=charge_from_grid,
        export_from_pv=export_from_pv,
        export_from_battery=export_from_battery,
    )
