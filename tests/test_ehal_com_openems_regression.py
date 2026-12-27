"""Regression: EHAL-Com lists written setpoints with OpenEMS."""
from __future__ import annotations

import pytest

from integrations import ehal_live
from ui.loxone_debug import build_ehal_write_rows


@pytest.fixture
def openems(monkeypatch):
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)


def test_openems_write_rows_list_written_and_expected_fields(openems):
    written = {
        "field": "set_ess_charge_power_limit",
        "value": 9800,
        "success": True,
        "written_at": "2026-12-26T12:45:00",
        "message": "",
    }

    rows = build_ehal_write_rows([written], mapping={"set_ess_charge_power_limit": "ess0/SetChargeLimit"})

    by_field = {row["EHAL-Feld"].rsplit(".", 1)[-1]: row for row in rows}
    sent = by_field["set_ess_charge_power_limit"]
    assert sent["Mapping"] == "ess0/SetChargeLimit"
    assert sent["Erfolg"] == "Ja"
    assert sent["Gesendet um"] == "2026-12-26T12:45:00"
    assert by_field["set_grid_export_power_limit"]["Erfolg"] == ""


def test_openems_write_rows_without_a_run_list_expected_fields(openems):
    rows = build_ehal_write_rows([], mapping={})

    assert "set_grid_export_power_limit" in {row["EHAL-Feld"].rsplit(".", 1)[-1] for row in rows}
    assert {row["Erfolg"] for row in rows} == {""}
