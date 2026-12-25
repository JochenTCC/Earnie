"""Column name of a consumer's immediate-charge flag in the simulation rows."""
from __future__ import annotations

from optimizer.targets import consumer_immediate_charge_column_name


def test_consumer_immediate_charge_column_name_by_type():
    ev = {"name": "E-Auto", "type": "ev"}
    generic = {"name": "SwimSpa", "type": "generic"}
    assert consumer_immediate_charge_column_name(ev) == "E-Auto sofort_laden"
    assert consumer_immediate_charge_column_name(generic) == "SwimSpa Aktiv"
