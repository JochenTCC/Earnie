"""Tests für Loxone-Debug-Hilfsfunktionen und run_state-Schreibtrace."""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("EARNIE_OFFLINE", "1")

from integrations.loxone_comm_trace import LoxoneWriteRecord, serialize_write_records
from integrations.loxone_connectivity import LoxoneCheck
from ui.loxone_debug import (
    _omitted_write_caption,
    build_ehal_write_rows,
    build_intended_write_rows,
    build_read_rows,
    build_telemetry_rows,
    build_write_rows_from_trace,
    mapping_column_label,
    read_check_status_label,
    rows_with_mapping_column_label,
    status_strip_banner,
    write_summary_from_rows,
)


def test_serialize_write_records():
    records = [
        LoxoneWriteRecord("Ernie_Mode", 1.0, True, "2026-07-14T10:00:00"),
        LoxoneWriteRecord("Ernie_SoC", 80.0, False, "2026-07-14T10:00:01"),
    ]
    payload = serialize_write_records(records)
    assert payload == [
        {"io_name": "Ernie_Mode", "value": 1.0, "success": True, "written_at": "2026-07-14T10:00:00"},
        {"io_name": "Ernie_SoC", "value": 80.0, "success": False, "written_at": "2026-07-14T10:00:01"},
    ]


def test_load_loxone_auth_error_none_when_missing():
    from runtime_store.loxone_auth_error import load_loxone_auth_error

    with patch("runtime_store.loxone_auth_error.auth_error_path", return_value="/no/such/file.json"):
        assert load_loxone_auth_error() is None

    checks = [
        LoxoneCheck("sens_ess_soc", "Ernie_SOC", True, "Wert=65.0"),
        LoxoneCheck("sens_pv_production_active", "Ernie_PV", False, "Timeout", severity="warning"),
    ]
    rows = build_read_rows(
        checks,
        "2026-07-14T12:00:00",
        expected_fields=["sens_ess_soc", "sens_pv_production_active"],
    )
    assert len(rows) == 2
    assert rows[0]["EHAL-Feld"] == "sens_ess_soc"
    assert "Mapping" not in rows[0]
    assert "Quelle" not in rows[0]
    assert rows[0]["Wert"] == "65 %"
    assert rows[0]["Wert (EHAL)"] == "65 %"
    assert rows[0]["Status"] == "OK"
    assert rows[0]["Zuletzt gelesen"] == "2026-07-14T12:00:00"
    assert rows[1]["Status"] == "Warnung"
    assert rows[1]["Wert"] == ""
    assert rows[1]["Wert (EHAL)"] == ""
    assert rows[1]["Detail"] == "Timeout"


def test_build_read_rows_formats_ready_by_loxone_counter():
    from integrations.loxone_client import LOXONE_EPOCH_TO_UNIX, format_ready_by_display

    lox_counter = 555135300.0
    checks = [
        LoxoneCheck(
            "ev.ev.get_evcs_ready_by_time",
            "Ladewecker",
            True,
            f"raw={lox_counter!r}",
        ),
    ]
    rows = build_read_rows(
        checks,
        "t0",
        expected_fields=["ev.ev.get_evcs_ready_by_time"],
    )
    unix = int(lox_counter + LOXONE_EPOCH_TO_UNIX)
    assert rows[0]["Wert"] == format_ready_by_display(lox_counter)
    assert f"unix {unix}" in rows[0]["Wert"]
    assert rows[0]["Wert"].count("-") >= 2


def test_build_read_rows_ready_by_keeps_tna_text():
    checks = [
        LoxoneCheck(
            "ev.ev.get_evcs_ready_by_time",
            "Ladewecker",
            True,
            "Wert=Morgen, 11:00",
        ),
    ]
    rows = build_read_rows(
        checks,
        "t0",
        expected_fields=["ev.ev.get_evcs_ready_by_time"],
    )
    assert rows[0]["Wert"] == "Morgen, 11:00"


def test_build_read_rows_includes_flex_power():
    checks = [
        LoxoneCheck("consumer.wp.sens_power_act", "Ernie_WP", True, "Wert=1.2"),
    ]
    rows = build_read_rows(
        checks, "t0", expected_fields=["consumer.wp.sens_power_act"]
    )
    assert len(rows) == 1
    assert rows[0]["EHAL-Feld"] == "consumer.wp.sens_power_act"
    assert "Mapping" not in rows[0]


def test_build_read_rows_unmapped_expected_empty_mapping():
    rows = build_read_rows(
        [],
        "t0",
        expected_fields=["sens_ess_soc", "evcs.car.sens_evcs_active_power"],
    )
    assert len(rows) == 2
    assert "Mapping" not in rows[0]
    assert rows[0]["Status"] == "Kein Mapping"
    assert rows[1]["EHAL-Feld"] == "evcs.car.sens_evcs_active_power"
    assert "Mapping" not in rows[1]


def test_read_check_status_label():
    assert read_check_status_label(LoxoneCheck("x", "io", True, "ok")) == "OK"
    assert read_check_status_label(LoxoneCheck("x", "io", False, "bad", severity="warning")) == "Warnung"
    assert read_check_status_label(LoxoneCheck("x", "io", False, "bad")) == "Fehler"


def test_read_check_status_label_prefers_push_state():
    from runtime_store.loxone_push_inbox import STATE_ZERO_ASSUMED_SILENT

    assert (
        read_check_status_label(
            LoxoneCheck("sens_grid_power_active", "io", True, "Wert=0.0", state=STATE_ZERO_ASSUMED_SILENT)
        )
        == STATE_ZERO_ASSUMED_SILENT
    )


def test_build_read_rows_push_zero_held_status():
    from runtime_store.loxone_push_inbox import STATE_ZERO_HELD

    rows = build_read_rows(
        [
            LoxoneCheck(
                "sens_grid_power_active",
                "Ernie_Grid",
                True,
                "Wert=0.0",
                state=STATE_ZERO_HELD,
            )
        ],
        "t0",
        expected_fields=["sens_grid_power_active"],
    )
    assert rows[0]["EHAL-Feld"] == "grid.meter.sens_grid_power_active"
    assert rows[0]["Status"] == STATE_ZERO_HELD
    assert rows[0]["Wert"] == "0 kW"
    assert rows[0]["Wert (EHAL)"] == "0 W"
    assert "Mapping" not in rows[0]


def test_build_read_rows_push_assumed_never_without_check():
    from runtime_store.loxone_push_inbox import STATE_ZERO_ASSUMED_NEVER

    with patch(
        "runtime_store.loxone_push_inbox.read_push_value",
        return_value=(0.0, STATE_ZERO_ASSUMED_NEVER),
    ), patch(
        "ui.loxone_debug_rows._inbox_last_read_local",
        return_value="12:00:00",
    ):
        rows = build_read_rows(
            [],
            "t0",
            expected_fields=["sens_grid_power_active"],
        )
    assert rows[0]["Status"] == STATE_ZERO_ASSUMED_NEVER
    assert rows[0]["Wert"] == "0 kW"
    assert rows[0]["Wert (EHAL)"] == "0 W"
    assert rows[0]["Status"] != "Kein Mapping"
    assert rows[0]["Zuletzt gelesen"] == "12:00:00"


def test_build_read_rows_push_last_known_soc():
    from runtime_store.loxone_push_inbox import STATE_LAST_KNOWN

    with patch(
        "runtime_store.loxone_push_inbox.read_push_value",
        return_value=(55.0, STATE_LAST_KNOWN),
    ), patch(
        "ui.loxone_debug_rows._inbox_last_read_local",
        return_value="11:59:00",
    ):
        rows = build_read_rows(
            [LoxoneCheck("sens_ess_soc", "", False, "IO-Name fehlt in config.json")],
            "t0",
            expected_fields=["sens_ess_soc"],
        )
    assert rows[0]["Status"] == STATE_LAST_KNOWN
    assert rows[0]["Wert"] == "55 %"
    assert rows[0]["Wert (EHAL)"] == "55 %"
    assert "Mapping" not in rows[0]


def test_build_read_rows_unmapped_still_kein_mapping_when_push_fails():
    with patch(
        "runtime_store.loxone_push_inbox.read_push_value",
        return_value=(None, "Lesefehler"),
    ):
        rows = build_read_rows(
            [],
            "t0",
            expected_fields=["sens_ess_soc"],
        )
    assert rows[0]["Status"] == "Kein Mapping"
    assert rows[0]["Wert"] == ""


def test_build_write_rows_from_trace_maps_set_fields():
    with patch(
        "ui.loxone_debug_rows.build_loxone_setpoint_io_index",
        return_value={"Ernie_Charge": "set_ess_charge_power_limit"},
    ), patch(
        "ui.loxone_debug_rows.loxone_write_field_to_io",
        return_value={"set_ess_charge_power_limit": "Ernie_Charge"},
    ), patch(
        "integrations.ehal_debug_mapping.has_mappable_live_batteries",
        return_value=False,
    ):
        rows = build_write_rows_from_trace(
            [
                {
                    "io_name": "Ernie_Charge",
                    "value": 1.5,
                    "success": True,
                    "written_at": "2026-07-14T10:00:00",
                },
                {
                    "io_name": "Other_Marker",
                    "value": 0.0,
                    "success": True,
                    "written_at": "2026-07-14T10:00:01",
                },
            ],
            expected_fields=["set_ess_charge_power_limit"],
        )
    assert len(rows) == 1
    assert rows[0]["EHAL-Feld"] == "set_ess_charge_power_limit"
    assert rows[0]["Mapping"] == "Ernie_Charge"
    assert rows[0]["Erfolg"] == "Ja"
    assert rows[0]["Wert"] == "1500 W"
    assert rows[0]["Wert (Hub)"] == "1,5 kW"


def test_build_write_rows_includes_unmapped_expected():
    with patch("ui.loxone_debug_rows.build_loxone_setpoint_io_index", return_value={}), patch(
        "ui.loxone_debug_rows.loxone_write_field_to_io", return_value={}
    ):
        rows = build_write_rows_from_trace(
            [],
            expected_fields=["set_ess_charge_power_limit", "set_ess_mode"],
        )
    assert len(rows) == 2
    assert rows[0]["Mapping"] == ""
    assert rows[0]["Wert"] == ""
    assert rows[1]["EHAL-Feld"] == "set_ess_mode"


def test_build_ehal_write_rows_includes_mapping():
    rows = build_ehal_write_rows(
        [
            {
                "field": "set_ess_charge_power_limit",
                "value": 1000,
                "success": True,
                "written_at": "t0",
                "message": "",
            }
        ],
        mapping={"set_ess_charge_power_limit": "number.ess_charge"},
        expected_fields=["set_ess_charge_power_limit"],
    )
    assert rows[0]["EHAL-Feld"] == "set_ess_charge_power_limit"
    assert rows[0]["Mapping"] == "number.ess_charge"


def test_build_intended_write_rows_for_silent_mode():
    with patch(
        "ui.loxone_debug_rows.build_loxone_setpoint_io_index",
        return_value={"Ernie_Mode": "set_ess_mode"},
    ), patch(
        "ui.loxone_debug_rows.loxone_write_field_to_io",
        return_value={"set_ess_mode": "Ernie_Mode"},
    ), patch(
        "integrations.ehal_debug_mapping.has_mappable_live_batteries",
        return_value=False,
    ):
        rows = build_intended_write_rows(
            {"Ernie_Mode": 2.0},
            "2026-07-14T09:00:00",
            expected_fields=["set_ess_mode"],
        )
    assert rows[0]["EHAL-Feld"] == "set_ess_mode"
    assert rows[0]["Mapping"] == "Ernie_Mode"
    assert rows[0]["Meldung"] == "Nicht gesendet (Silent-Modus)"
    assert rows[0]["Wert"] in ("—", "2", "2.0")
    assert "Wert (Hub)" in rows[0]


def test_build_intended_write_rows_powerstation_merker_silent():
    with patch(
        "ui.loxone_debug_rows.build_loxone_setpoint_io_index",
        return_value={
            "PS_Charge": "ess.ecoflow_delta_3.set_ess_charge_power_limit",
        },
    ), patch(
        "ui.loxone_debug_rows.loxone_write_field_to_io",
        return_value={
            "ess.ecoflow_delta_3.set_ess_charge_power_limit": "PS_Charge",
        },
    ):
        rows = build_intended_write_rows(
            {"PS_Charge": 0.5},
            "2026-10-09T09:00:00",
            expected_fields=["ess.ecoflow_delta_3.set_ess_charge_power_limit"],
        )
    assert rows[0]["EHAL-Feld"] == "ess.ecoflow_delta_3.set_ess_charge_power_limit"
    assert rows[0]["Mapping"] == "PS_Charge"
    assert rows[0]["Meldung"] == "Nicht gesendet (Silent-Modus)"
    assert rows[0]["Wert"] == "500 W"
    assert rows[0]["Wert (Hub)"] == "0,5 kW"


def test_write_summary_from_rows_matches_table_not_raw_trace():
    rows = [
        {"Erfolg": "Ja"},
        {"Erfolg": "Ja"},
        {"Erfolg": ""},
        {"Erfolg": "Nein"},
    ]
    assert write_summary_from_rows(rows) == "2/3 Schreibvorgänge erfolgreich"
    assert write_summary_from_rows([{"Erfolg": ""}]) == "Keine Schreibvorgänge erfasst."
    assert _omitted_write_caption(8, [
        {"Erfolg": "Ja"},
        {"Erfolg": "Ja"},
        {"Erfolg": "Ja"},
        {"Erfolg": "Ja"},
        {"Erfolg": "Ja"},
        {"Erfolg": "Ja"},
    ]) == (
        "2 weitere Schreibvorgänge (nicht gemappte Legacy-Merker) "
        "sind nicht in der Tabelle."
    )
    assert _omitted_write_caption(6, [{"Erfolg": "Ja"}] * 6) is None


def test_build_telemetry_rows_filters_and_maps():
    rows = build_telemetry_rows(
        {
            "schema_version": 2,
            "ts": "t",
            "adapter_id": "ha",
            "sens_ess_soc": 55.0,
            "sens_grid_power_active": 100,
        },
        "t0",
        mapping={"ess.house.sens_ess_soc": "sensor.soc", "sens_grid_power_active": "sensor.grid"},
        expected_fields=["sens_ess_soc", "sens_grid_power_active"],
    )
    assert len(rows) == 2
    assert rows[0]["EHAL-Feld"] == "sens_ess_soc"
    assert "Mapping" not in rows[0]
    assert rows[0]["Wert"] == "—"
    assert rows[0]["Wert (EHAL)"] == "55 %"
    assert "schema_version" not in {r["EHAL-Feld"] for r in rows}


def test_build_telemetry_rows_pads_unmapped_expected():
    rows = build_telemetry_rows(
        {"sens_ess_soc": 10.0},
        "t0",
        mapping={"ess.house.sens_ess_soc": "sensor.soc"},
        expected_fields=["sens_ess_soc", "sens_grid_power_active"],
    )
    assert len(rows) == 2
    by_field = {r["EHAL-Feld"]: r for r in rows}
    assert "Mapping" not in by_field["grid.meter.sens_grid_power_active"]
    assert by_field["grid.meter.sens_grid_power_active"]["Status"] == "Kein Mapping"


def test_mapping_column_label_by_backend():
    with patch("ui.loxone_debug.ehal_live.is_ha_backend", return_value=True), patch(
        "ui.loxone_debug.ehal_live.is_openems_backend", return_value=False
    ):
        assert mapping_column_label() == "Mapping auf Home Assistant"
    with patch("ui.loxone_debug.ehal_live.is_ha_backend", return_value=False), patch(
        "ui.loxone_debug.ehal_live.is_openems_backend", return_value=True
    ):
        assert mapping_column_label() == "Mapping auf OpenEMS"
    with patch("ui.loxone_debug.ehal_live.is_ha_backend", return_value=False), patch(
        "ui.loxone_debug.ehal_live.is_openems_backend", return_value=False
    ):
        assert mapping_column_label() == "Mapping auf Loxone"


def test_rows_with_mapping_column_label_renames_key():
    with patch("ui.loxone_debug.ehal_live.is_ha_backend", return_value=False), patch(
        "ui.loxone_debug.ehal_live.is_openems_backend", return_value=False
    ):
        out = rows_with_mapping_column_label(
            [
                {
                    "EHAL-Feld": "sens_ess_soc",
                    "Mapping": "Ernie_SOC",
                    "Wert": "1",
                    "Status": "OK",
                }
            ]
        )
    assert list(out[0].keys()) == [
        "EHAL-Feld",
        "Mapping auf Loxone",
        "Wert",
        "Status",
    ]
    assert out[0]["Mapping auf Loxone"] == "Ernie_SOC"


@pytest.mark.parametrize(
    ("silent", "daemon_running", "level", "fragment"),
    [
        (True, True, "warning", "sendet aber keine Daten"),
        (True, False, "warning", "Optimierer-Dienst läuft nicht"),
        (False, True, "success", "läuft und sendet Daten"),
        (False, False, "warning", "Loud-Modus konfiguriert"),
    ],
)
def test_status_strip_banner(silent, daemon_running, level, fragment):
    got_level, message = status_strip_banner(silent, daemon_running)
    assert got_level == level
    assert fragment in message
    assert ("Silent-Modus" if silent else "Loud-Modus") in message


@pytest.mark.parametrize(("reason", "level"), [(None, "success"), ("keine Verbindung", "warning")])
def test_the_banner_does_not_claim_sending_while_no_setpoint_reaches_the_broker(monkeypatch, reason, level):
    monkeypatch.setattr("integrations.ehal_live.is_mqtt_backend", lambda: True)
    monkeypatch.setattr("integrations.ehal_transport.setpoint_link_error", lambda: reason)
    got_level, message = status_strip_banner(False, True)
    assert got_level == level
    assert ("sendet Daten" in message) is (reason is None)


def test_status_strip_banner_unknown_daemon_treated_as_not_running():
    """With daemon_running False the status strip warns that the daemon is not running."""
    level, message = status_strip_banner(False, False)
    assert level == "warning"
    assert "läuft nicht" in message


def test_expected_live_read_fields_include_plant_ambient():
    from integrations.ehal_debug_mapping import (
        PLANT_LIVE_READ_FIELDS,
        expected_live_read_fields,
    )

    assert "sens_temperature_outside" in PLANT_LIVE_READ_FIELDS
    assert "sens_absent_mode" in PLANT_LIVE_READ_FIELDS
    with patch(
        "integrations.ehal_debug_mapping._all_live_consumers",
        return_value=[],
    ), patch(
        "integrations.ehal_debug_mapping._all_live_batteries",
        return_value=[],
    ):
        fields = expected_live_read_fields(network_backend=False)
    assert "sens_temperature_outside" in fields
    assert "sens_absent_mode" in fields
    assert "sens_ess_soc" not in fields
    assert "grid.meter.sens_grid_power_active" in fields
    assert "grid.meter.sens_grid_energy_import" in fields
    assert "grid.meter.sens_grid_energy_export" in fields
    assert "grid.meter.get_grid_export_power_limit" in fields
    assert "sens_grid_energy_import" not in fields
    assert "sens_grid_power_active" not in fields
    assert "request_optimize" in fields


def test_expected_live_read_fields_omit_bare_ess_when_batteries():
    from integrations.ehal_debug_mapping import expected_live_read_fields

    batteries = [{"id": "15_kwh_speicher", "type": "house"}]
    with patch(
        "integrations.ehal_debug_mapping._all_live_consumers",
        return_value=[],
    ), patch(
        "integrations.ehal_debug_mapping._all_live_batteries",
        return_value=batteries,
    ):
        fields = expected_live_read_fields(network_backend=False)
    assert "get_ess_soc_min" not in fields
    assert "sens_ess_soc" not in fields
    assert "ess.15_kwh_speicher.get_ess_soc_min" in fields
    assert "ess.15_kwh_speicher.sens_ess_soc" in fields
    assert "grid.meter.sens_grid_energy_import" in fields
    assert "sens_grid_energy_import" not in fields


def test_expected_live_write_fields_use_qualified_consumer_ids():
    from integrations.ehal_debug_mapping import expected_live_write_fields

    consumers = [
        {
            "id": "wallbox",
            "type": "ev",
            "ehal_bindings": {"set_evcs_max_current": "Ernie_A"},
        },
        {
            "id": "wp",
            "type": "thermal_annual",
            "ehal_bindings": {"flex.wp.set_enable": "Ernie_WP"},
        },
    ]
    with patch(
        "integrations.ehal_debug_mapping._all_live_consumers",
        return_value=consumers,
    ), patch(
        "integrations.ehal_debug_mapping._all_live_batteries",
        return_value=[],
    ), patch(
        "settings.ehal_marker_resolve.marker_flex_enable",
        side_effect=lambda c: (
            "Ernie_WP" if str(c.get("id")) == "wp" else ""
        ),
    ):
        fields = expected_live_write_fields(network_backend=False)
    assert "evcs.wallbox.set_evcs_max_current" in fields
    assert "heatpump.wp.set_enable" in fields
    assert "wallbox:set_evcs_max_current" not in fields
    assert "wp:flex.wp.set_enable" not in fields
    assert "grid.meter.set_grid_export_power_limit" in fields


def test_build_read_rows_grid_meter_push_lookup():
    """Live-Lesen looks up inbox under grid.meter.* (not bare sens_grid_*)."""
    from runtime_store.loxone_push_inbox import STATE_OK

    with patch(
        "runtime_store.loxone_push_inbox.read_push_value",
        side_effect=lambda ehal_id, **_kw: (
            (12.5, STATE_OK)
            if ehal_id == "grid.meter.sens_grid_energy_import"
            else (None, "Lesefehler")
        ),
    ), patch(
        "ui.loxone_debug_rows._inbox_last_read_local",
        return_value="12:00:00",
    ):
        rows = build_read_rows(
            [],
            "t0",
            expected_fields=["grid.meter.sens_grid_energy_import"],
        )
    assert rows[0]["EHAL-Feld"] == "grid.meter.sens_grid_energy_import"
    assert rows[0]["Wert"] == "12,5"
    assert rows[0]["Status"] == STATE_OK


def test_expected_live_read_fields_include_thermal_temps():
    from integrations.ehal_debug_mapping import expected_live_read_fields

    consumers = [
        {
            "id": "swimspa",
            "type": "thermal_rc",
            "ehal_bindings": {
                "sens_temperature_water": "Spa_Ist",
            },
        }
    ]
    with patch(
        "integrations.ehal_debug_mapping._all_live_consumers",
        return_value=consumers,
    ), patch(
        "integrations.ehal_debug_mapping._all_live_batteries",
        return_value=[],
    ):
        fields = expected_live_read_fields(network_backend=False)

    assert "pool.swimspa.sens_power_act" in fields
    assert "pool.swimspa.sens_temperature_water" in fields
    assert "pool.swimspa.get_temperature_water_setpoint" in fields
    assert "pool.swimspa.get_temperature_tolerance_c" in fields
    assert "pool.swimspa.sens_heating_active" in fields
    assert fields.index("pool.swimspa.sens_temperature_water") > fields.index(
        "pool.swimspa.sens_power_act"
    )


def test_build_telemetry_rows_uses_push_state_for_activated_ha_fields():
    rows = build_telemetry_rows(
        {"grid.meter.sens_grid_power_active": -874.0, "sens_power_consumers": 1473.0},
        "t-read",
        mapping={"sens_power_consumers": "—(abgeleitet)"},
        expected_fields=[
            "grid.meter.sens_grid_power_active",
            "ess.house.sens_ess_soc",
            "sens_power_consumers",
        ],
        push_info={
            "grid.meter.sens_grid_power_active": ("OK", "t-grid", -874.0),
            "ess.house.sens_ess_soc": ("0 angenommen (verstummt)", "t-soc", None),
        },
    )
    by_field = {r["EHAL-Feld"]: r for r in rows}
    grid = by_field["grid.meter.sens_grid_power_active"]
    assert grid["Status"] == "OK"
    assert grid["Zuletzt gelesen"] == "t-grid"
    assert grid["Wert (EHAL)"] == "-874 W"
    soc = by_field["ess.house.sens_ess_soc"]
    assert soc["Status"] == "0 angenommen (verstummt)"
    assert soc["Zuletzt gelesen"] == "t-soc"
    derived = by_field["sens_power_consumers"]
    assert derived["Status"] == "OK"
    assert derived["Zuletzt gelesen"] == "t-read"


def test_build_telemetry_rows_shows_the_pushed_value_of_signals_outside_the_telemetry():
    rows = build_telemetry_rows(
        {},
        "t-read",
        mapping={},
        expected_fields=["ess.house.sens_ess_soc", "ess.house.sens_ess_energy_charge"],
        push_info={
            "ess.house.sens_ess_soc": ("OK", "t-soc", 55.0),
            "ess.house.sens_ess_energy_charge": ("0 (gehalten)", "t-e", 0.0),
        },
    )
    by_field = {r["EHAL-Feld"]: r for r in rows}
    assert by_field["ess.house.sens_ess_soc"]["Wert (EHAL)"] == "55 %"
    assert by_field["ess.house.sens_ess_energy_charge"]["Wert (EHAL)"] != ""


def test_build_telemetry_rows_without_push_info_keeps_kein_mapping():
    rows = build_telemetry_rows(
        {},
        "t0",
        mapping={},
        expected_fields=["ess.house.sens_ess_soc"],
    )
    assert rows[0]["Status"] == "Kein Mapping"


def test_build_telemetry_rows_shows_push_detail_note():
    rows = build_telemetry_rows(
        {},
        "t-read",
        mapping={},
        expected_fields=["ess.house.sens_ess_power"],
        push_info={"ess.house.sens_ess_power": ("OK", "t-p", -1130.0)},
        push_details={"ess.house.sens_ess_power": "Vorzeichen gedreht (ehal.ha.sign: negate)"},
    )
    assert rows[0]["Wert (EHAL)"] == "-1130 W"
    assert rows[0]["Detail"] == "Vorzeichen gedreht (ehal.ha.sign: negate)"


def test_ha_push_read_info_applies_sign_like_the_live_read_path():
    # Issue #56: Live-Lesen applies the sign like the live read path
    from ui.loxone_debug import _ha_push_read_info

    qids = {
        "sens_grid_power_active": "grid.meter.sens_grid_power_active",
        "ess.house.sens_ess_power": "ess.house.sens_ess_power",
        "ess.house.sens_ess_soc": "ess.house.sens_ess_soc",
    }
    values = {
        "grid.meter.sens_grid_power_active": 500.0,
        "ess.house.sens_ess_power": 1130.0,
        "ess.house.sens_ess_soc": 40.0,
    }
    with patch(
        "integrations.ha_push_read.load_house_components_for_ha",
        return_value=({}, {}),
    ), patch(
        "integrations.ha_push_read.push_read_qualified_ids",
        return_value=qids,
    ), patch(
        "runtime_store.ehal_push_inbox.memory_snapshot",
        return_value={},
    ), patch(
        "runtime_store.ehal_push_inbox.read_push_value",
        side_effect=lambda qid: (values[qid], "OK"),
    ):
        info, details = _ha_push_read_info(
            {"sens_ess_power": "negate", "sens_ess_soc": "negate"}
        )

    assert info["ess.house.sens_ess_power"][2] == -1130.0
    assert info["grid.meter.sens_grid_power_active"][2] == 500.0
    assert info["ess.house.sens_ess_soc"][2] == 40.0
    assert details == {
        "ess.house.sens_ess_power": "Vorzeichen gedreht (ehal.ha.sign: negate)"
    }



def test_expand_ha_writes_maps_bare_ess_fields_to_entity_scoped_ids(monkeypatch):
    from integrations import ehal_debug_ha

    house = {"plant": {"ehal_bindings": {"set_grid_export_power_limit": ""}}, "profiles": {}}
    components = {
        "batteries": [
            {
                "id": "house",
                "ehal_bindings": {
                    "ess.house.set_ess_charge_power_limit": "",
                    "ess.house.set_ess_active_power": "",
                },
            }
        ]
    }
    monkeypatch.setattr(
        "integrations.ha_push_read.load_house_components_for_ha",
        lambda: (house, components),
    )
    rows = ehal_debug_ha.expand_ha_writes_for_live(
        [
            {"field": "set_ess_charge_power_limit", "value": 0.0},
            {"field": "set_ess_active_power", "value": 100.0},
            {"field": "set_ess_discharge_power_limit", "value": 5.0},
        ],
        house,
    )
    fields = [r["field"] for r in rows]
    assert fields[0] == "ess.house.set_ess_charge_power_limit"
    assert fields[1] == "ess.house.set_ess_active_power"
    assert fields[2] == "set_ess_discharge_power_limit"


def test_hub_write_failure_notice_is_a_warning_not_an_error():
    from ui import loxone_debug

    with patch("runtime_store.ehal_push_inbox.hub_write_failure_age_s", return_value=26.0), patch.object(
        loxone_debug.st, "warning"
    ) as warning, patch.object(loxone_debug.st, "error") as error:
        loxone_debug._render_hub_write_failure()
    warning.assert_called_once()
    assert "nicht angewendet" in warning.call_args.args[0] and "vor 26 s" in warning.call_args.args[0]
    error.assert_not_called()


def test_hub_write_failure_notice_names_no_home_assistant_with_mqtt():
    from ui import loxone_debug

    with patch("runtime_store.ehal_push_inbox.hub_write_failure_age_s", return_value=26.0), patch.object(
        loxone_debug.st, "warning"
    ) as warning, patch.object(loxone_debug.config, "get", return_value="mqtt"):
        loxone_debug._render_hub_write_failure()
    text = warning.call_args.args[0]
    assert text.startswith("Das Smarthome meldet") and "HA" not in text and "Home Assistant" not in text


def test_hub_write_failure_notice_is_silent_without_a_report():
    from ui import loxone_debug

    with patch("runtime_store.ehal_push_inbox.hub_write_failure_age_s", return_value=None), patch.object(
        loxone_debug.st, "warning"
    ) as warning, patch.object(loxone_debug.st, "error") as error:
        loxone_debug._render_hub_write_failure()
    warning.assert_not_called()
    error.assert_not_called()
