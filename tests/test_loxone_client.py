"""Tests für Loxone-Kommunikation: Parsing, HTTP-Abruf/-Senden, Steuerwerte."""
from __future__ import annotations

import os
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import MagicMock, patch

import pytest
import requests

os.environ.setdefault("EARNIE_OFFLINE", "1")

from integrations import loxone_client as lc
from integrations.loxone_client import (
    _parse_loxone_numeric,
    _parse_loxone_value,
)


class TestLoxoneValueParsing:
    @pytest.mark.parametrize(
        "raw,expected_value,expected_unit",
        [
            ("3.5 kW", 3.5, "kw"),
            ("3,5 kW", 3.5, "kw"),
            ("16 A", 16.0, "a"),
            ("16A", 16.0, "a"),
            ("50 %", 50.0, "pct"),
            ("1200 W", 1200.0, "w"),
            ("42", 42.0, None),
            ("  7.2 kWh  ", 7.2, "kwh"),
            ("21.7°", 21.7, "c"),
            ("21,7 °C", 21.7, "c"),
            ("4 h", 4.0, "h"),
        ],
    )
    def test_parse_loxone_value_with_units(self, raw, expected_value, expected_unit):
        value, unit = _parse_loxone_value(raw)
        assert value == pytest.approx(expected_value)
        assert unit == expected_unit

    def test_parse_empty_raises(self):
        with pytest.raises(ValueError, match="leerer Wert"):
            _parse_loxone_value("")

    def test_parse_loxone_numeric_strips_units(self):
        assert _parse_loxone_numeric("65.5 %") == pytest.approx(65.5)


class TestFilterNativeStartHourParsing:
    @pytest.mark.parametrize(
        "raw,expected_hour,expected_fmt",
        [
            ("10", 10.0, "integer"),
            ("10.0", 10.0, "integer"),
            ("10 h", 10.0, "integer"),
            ("10:30", 10.0, "hm"),
            ("00:00", 0.0, "hm"),
            (22, 22.0, "integer"),
        ],
    )
    def test_parse_filter_start_hour(self, raw, expected_hour, expected_fmt):
        hour, fmt = lc.parse_filter_native_start_hour(raw)
        assert hour == pytest.approx(expected_hour)
        assert fmt == expected_fmt

    def test_parse_unknown_returns_none(self):
        hour, fmt = lc.parse_filter_native_start_hour("morgen")
        assert hour is None
        assert fmt == "unknown"


def _mock_http_response(*, json_data: dict | None = None, status_ok: bool = True) -> MagicMock:
    response = MagicMock()
    response.json.return_value = json_data or {}
    if status_ok:
        response.raise_for_status.return_value = None
    else:
        response.raise_for_status.side_effect = requests.HTTPError("HTTP 500")
    return response


class TestFetchLoxoneReadyByTime:
    """Q7: push inbox only — SpecialState10 / Tna / Merker poll removed."""

    def test_no_value_without_push(self):
        assert lc.fetch_loxone_ready_by_time("Ladewecker") is None

    def test_empty_name_returns_none(self):
        assert lc.fetch_loxone_ready_by_time("") is None


class TestFormatReadyByDisplay:
    def test_converts_loxone_counter_to_human_unix(self):
        text = lc.format_ready_by_display(555135300.0)
        unix = int(555135300.0 + lc.LOXONE_EPOCH_TO_UNIX)
        assert f"unix {unix}" in text
        assert text.startswith("20")

    def test_keeps_already_unix(self):
        unix = 555135300.0 + lc.LOXONE_EPOCH_TO_UNIX
        text = lc.format_ready_by_display(unix)
        assert f"unix {int(unix)}" in text

    def test_keeps_tna_text(self):
        assert lc.format_ready_by_display("Morgen, 11:00") == "Morgen, 11:00"


class TestFetchLoxoneGenericValue:
    def test_unbound_merker_returns_none(self):
        assert lc.fetch_loxone_generic_value("SOC") is None

    def test_empty_name_returns_none(self):
        assert lc.fetch_loxone_generic_value("") is None

    def test_unbound_missing_value_warns_once_until_value_arrives(
        self, monkeypatch, caplog
    ):
        """Regression: the 30 s sampler logged 5 WARNING lines per read for
        unexported optional getters (2.7.0 tester support)."""
        qid = "ess.bat1.get_ess_soc_min"
        monkeypatch.setattr(lc, "_unbound_missing_warned", set())
        # Explicit offline mode stays silent (main); the live path warns.
        monkeypatch.setattr(
            "runtime_store.env_vars.is_explicit_offline", lambda: False
        )
        reads: list[tuple[float | None, str]] = [
            (None, "Lesefehler"),
            (None, "Lesefehler"),
            (10.0, "OK"),
            (None, "Lesefehler"),
        ]
        with (
            patch(
                "ehal.loxone_push_source.resolve_push_binding",
                return_value=None,
            ),
            patch(
                "runtime_store.ehal_push_inbox.read_push_value",
                side_effect=reads,
            ),
            caplog.at_level("DEBUG", logger="integrations.loxone_client"),
        ):
            results = [lc.fetch_loxone_generic_value(qid) for _ in reads]

        assert results == [None, None, 10.0, None]
        unbound = [r for r in caplog.records if "unbound" in r.getMessage()]
        assert [r.levelname for r in unbound] == ["WARNING", "DEBUG", "WARNING"]


class TestFetchLoxoneLivePower:
    def _patch_topology(self, *, values: dict[str, float | None]):
        house = {
            "plant": {
                "ehal_bindings": {
                    "sens_grid_power_active": "Grid",
                }
            }
        }
        components = {
            "batteries": [
                {
                    "id": "bat1",
                    "type": "house",
                    "inverter_id": "wr1",
                    "regulates_on": "grid",
                    "ehal_bindings": {"ess.bat1.sens_ess_power": "Bat"},
                }
            ],
            "inverters": [
                {
                    "id": "wr1",
                    "type": "hybrid",
                    "ac_connection": "grid_tied",
                    "control": "full",
                    "efficiency": 1.0,
                    "ehal_bindings": {"inv.wr1.sens_inv_power_pv": "PV"},
                }
            ],
            "pv_systems": [
                {"id": "roof", "inverter_id": "wr1", "ehal_bindings": {}}
            ],
        }

        def _fetch(io_name: str):
            return values.get(str(io_name))

        return (
            patch(
                "optimizer.live_export_limit.load_house_doc",
                return_value=house,
            ),
            patch(
                "runtime_store.persist_paths.resolve_components_json_path",
                return_value="components.json",
            ),
            patch(
                "house_config.components_store.load_components_document",
                return_value=components,
            ),
            patch.object(lc, "fetch_loxone_generic_value", side_effect=_fetch),
            patch.object(lc.config, "get", return_value="io"),
        )

    def test_computes_house_from_components(self):
        patches = self._patch_topology(
            values={"PV": 2.5, "Bat": -1.0, "Grid": 0.5}
        )
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            result = lc.fetch_loxone_live_power()

        assert result == {
            "pv": 2.5,
            "battery": -1.0,
            "grid": 0.5,
            "house": 2.0,
        }

    def test_negative_pv_omitted_fails_coverage(self):
        """Inv PV below 0 beyond the balance tolerance → incomplete coverage → None."""
        patches = self._patch_topology(
            values={"PV": -0.3, "Bat": 1.0, "Grid": 0.2}
        )
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            assert lc.fetch_loxone_live_power() is None

    def test_returns_none_when_any_value_missing(self):
        patches = self._patch_topology(
            values={"PV": 1.0, "Bat": None, "Grid": 0.5}
        )
        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            assert lc.fetch_loxone_live_power() is None


class TestEssSetpointsMapping:
    @pytest.mark.parametrize(
        "mode,target,max_kw,active,charge,discharge,cmd",
        [
            (0, 2.0, 5.0, None, 5.0, 5.0, 0),
            (1, 2.5, 5.0, -2.5, 5.0, 0.0, 1),
            (2, 1.0, 5.0, None, 5.0, 0.0, 1),
            (3, 1.8, 5.0, 1.8, 0.0, 5.0, 2),
        ],
    )
    def test_map_ess_setpoints(self, mode, target, max_kw, active, charge, discharge, cmd):
        assert lc.map_ess_setpoints(mode, target, max_kw) == (
            active,
            charge,
            discharge,
            cmd,
        )


class TestFlexibleConsumerHelpers:
    def _consumer(self, *, signal_type: str = "power") -> dict:
        return {
            "id": "swimspa",
            "name": "SwimSpa",
            "nominal_power_kw": 2.8,
            "ehal_bindings": {
                "flex.swimspa.set_enable": "Earnie_SwimSpa_Freigabe",
                "flex.swimspa.sens_power_act": "Earnie_Swim-Spa-P_act",
            },
            "loxone_inputs": {"signal_type": signal_type},
        }

    def test_flex_consumer_enable_on_when_power_positive(self):
        consumer = self._consumer()
        enabled = lc.flex_consumer_enable_value(consumer, {"swimspa": 1.2}, {})
        assert enabled == 1

    def test_flex_consumer_enable_off_when_inactive_context(self):
        consumer = self._consumer()
        ctx = {"swimspa": {"active": False}}
        enabled = lc.flex_consumer_enable_value(consumer, {"swimspa": 2.0}, ctx)
        assert enabled == 0

    def _ev_consumer(self) -> dict:
        return {
            "id": "eauto",
            "name": "E-Auto",
            "nominal_power_kw": 3.5,
            "min_power_kw": 1.4,
            "ehal_bindings": {
                "set_evcs_max_current": "Earnie_EAuto_Soll_A",
                "set_evcs_mode": "Earnie_EAuto_Modus",
            },
        }

    def test_flex_consumer_setpoint_skipped_on_immediate_charge(self):
        """Sofort laden schreibt nur den Modus Merker (now=2), keinen pv_follow."""
        consumer = self._ev_consumer()
        ctx = {"eauto": {"skip_loxone_output": True}}
        assert lc._flexible_consumer_output_values(consumer, {"eauto": 3.5}, ctx) == {
            "Earnie_EAuto_Modus": 2.0,
        }

    def test_flex_consumer_setpoint_clamped(self):
        consumer = self._ev_consumer()
        assert lc.flex_consumer_power_setpoint_kw(consumer, {"eauto": 2.1}, {}, {"eauto": 0}) == 2.1
        assert lc.flex_consumer_power_setpoint_kw(consumer, {"eauto": 2.1}, {}, {"eauto": 1}) == 3.5
        assert lc.flex_consumer_power_setpoint_kw(consumer, {"eauto": 0.0}, {}, {"eauto": 1}) == 0.0

    def test_no_pv_follow_write_helper(self):
        assert not hasattr(lc, "flex_consumer_pv_follow_value")

    def test_resolve_live_power_binary_signal(self):
        consumer = self._consumer(signal_type="binary")
        with patch.object(lc, "fetch_loxone_generic_value", return_value=1.0):
            assert lc.resolve_consumer_live_power_kw(consumer) == 2.8
        with patch.object(lc, "fetch_loxone_generic_value", return_value=0.0):
            assert lc.resolve_consumer_live_power_kw(consumer) == 0.0

    def test_resolve_live_power_reads_entity_scoped_binding(self):
        """EHAL-only consumers resolve the power Merker from ``flex.{id}.sens_power_act``."""
        consumer = {
            "id": "waschmaschine",
            "name": "Waschmaschine",
            "nominal_power_kw": 2.0,
            "signal_type": "power",
            "ehal_bindings": {
                "flex.waschmaschine.sens_power_act": "Zaehler Waschmaschine"
            },
            "loxone_inputs": {},
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=0.85) as fetch:
            assert lc.resolve_consumer_live_power_kw(consumer) == 0.85
            fetch.assert_called_with("Zaehler Waschmaschine")
        live = None
        with patch.object(lc, "fetch_loxone_generic_value", return_value=0.85):
            live = lc.resolve_flexible_consumers_live_power(consumers=[consumer])
        assert live.measured_ids == frozenset({"waschmaschine"})
        assert live.chart_kw["waschmaschine"] == 0.85
        assert live.kw["waschmaschine"] == 0.85

    def test_default_live_power_includes_house_profile_known_meter(self, monkeypatch):
        """Known house-profile loads with Merker must enter live flex/Sankey."""
        known = {
            "id": "tv",
            "label": "TV",
            "type": "generic",
            "earnie_role": "known",
            "ehal_bindings": {"flex.tv.sens_power_act": "Zaehler TV"},
        }
        monkeypatch.setattr(
            lc.config,
            "get_flexible_consumers",
            lambda optimizer_only=False: [],
        )
        monkeypatch.setattr(
            lc,
            "_house_profile_power_consumers",
            lambda: [known],
        )
        with patch.object(lc, "fetch_loxone_generic_value", return_value=0.14):
            live = lc.resolve_flexible_consumers_live_power()
        assert "tv" in live.measured_ids
        assert live.kw["tv"] == 0.14
        assert live.chart_kw["tv"] == 0.14

    def test_generic_with_zaehler_binding_keeps_analog_kw(self):
        """Manual generic + Zähler must not collapse analog kW via binary 0.5 threshold."""
        from house_config.planning_flex_bridge import planning_consumer_to_milp

        house = {
            "id": "geschirrspueler",
            "label": "Geschirrspüler",
            "type": "generic",
            "earnie_role": "manual",
            "nominal_power_kw": 0.35,
            "schedule": {
                "runs_per_week": 6,
                "duration_h": 2.5,
                "start_hour": 12,
                "start_shift_h": 8.0,
            },
            "ehal_bindings": {
                "flex.geschirrspueler.sens_power_act": "Zähler Geschirrspüler"
            },
        }
        milp = planning_consumer_to_milp(house)
        assert milp["signal_type"] == "power"
        with patch.object(lc, "fetch_loxone_generic_value", return_value=0.06):
            live = lc.resolve_flexible_consumers_live_power(consumers=[milp])
        assert live.kw["geschirrspueler"] == 0.06
        assert live.chart_kw["geschirrspueler"] == 0.06


class TestSharedMeterSubtraction:
    """Fall B: SwimSpa-Heizungszähler misst Heizung + Filter am selben Zähler."""

    def _consumers(self) -> list[dict]:
        return [
            {
                "id": "swimspa",
                "name": "SwimSpa",
                "nominal_power_kw": 2.8,
                "signal_type": "power",
                "ehal_bindings": {
                    "flex.swimspa.sens_power_act": "Earnie_Swim-Spa-P_act",
                },
                "loxone_inputs": {
                    "subtract_consumer_ids": ["pool_filter"],
                },
            },
            {
                "id": "pool_filter",
                "name": "SwimSpa Filter",
                "nominal_power_kw": 0.18,
                "signal_type": "binary",
                "ehal_bindings": {
                    "flex.pool_filter.sens_power_act": "homie_bwa_spa_filter2",
                    "sens_filter_active": "homie_bwa_spa_filter1",
                },
                "loxone_inputs": {
                    "signal_type": "binary",
                },
            },
        ]

    def _reads(self, mapping: dict[str, float | None]):
        def _fake(io_name: str):
            return mapping.get(io_name)

        return _fake

    def test_filter_running_is_subtracted_from_heating_total(self):
        reads = self._reads(
            {"Earnie_Swim-Spa-P_act": 2.98, "homie_bwa_spa_filter2": 1.0}
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            result = lc.fetch_flexible_consumers_live_kw(consumers=self._consumers())
        assert result["pool_filter"] == 0.18
        assert result["swimspa"] == 2.8
        assert round(result["swimspa"] + result["pool_filter"], 3) == 2.98

    def test_filter_active_alone_assigns_chart_without_sens_power_act(self):
        """Dump 20260808_232225: only sens_filter_active bound — still chart-Ist."""
        consumers = [
            {
                "id": "pool_swimspa",
                "name": "Pool / SwimSpa",
                "nominal_power_kw": 2.8,
                "signal_type": "power",
                "ehal_bindings": {
                    "flex.pool_swimspa.sens_power_act": "Zaehler Swimspa",
                },
                "loxone_inputs": {
                    "subtract_consumer_ids": ["pool_filter"],
                },
            },
            {
                "id": "pool_filter",
                "name": "Pool-Filter",
                "nominal_power_kw": 0.18,
                "signal_type": "binary",
                "ehal_bindings": {
                    "sens_filter_active": "Earnie_Pool_Filter_aktiv",
                    "flex.pool_filter.set_enable": "Earnie_Pool_Filter_Freigabe",
                },
            },
        ]
        reads = self._reads(
            {"Zaehler Swimspa": 0.18, "Earnie_Pool_Filter_aktiv": 1.0}
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            live = lc.resolve_flexible_consumers_live_power(
                fallbacks={"pool_filter": 0.18},
                consumers=consumers,
            )
        assert live.kw["pool_filter"] == 0.18
        assert live.chart_kw["pool_filter"] == 0.18
        assert "pool_filter" in live.measured_ids
        assert live.kw["pool_swimspa"] == 0.0

    def test_native_filter1_when_filter2_off(self):
        """Autonomer Filter: filter1=1, filter2=0, Gesamtzähler nur Filterlast."""
        reads = self._reads(
            {
                "Earnie_Swim-Spa-P_act": 0.18,
                "homie_bwa_spa_filter2": 0.0,
                "homie_bwa_spa_filter1": 1.0,
            }
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            result = lc.fetch_flexible_consumers_live_kw(consumers=self._consumers())
        assert result["pool_filter"] == 0.18
        assert result["swimspa"] == 0.0

    def test_native_filter_inferred_when_binary_silent_in_native_window(self):
        """Prod-Dump 2026-07-07 10:15: Merker 0, Gesamtzähler nur Filterlast."""
        reads = self._reads(
            {
                "Earnie_Swim-Spa-P_act": 0.18,
                "homie_bwa_spa_filter2": 0.0,
                "homie_bwa_spa_filter1": 0.0,
            }
        )
        filter_contexts = {
            "pool_filter": {
                "native_start_hour": 10,
                "native_duration_hours": 4.0,
            }
        }
        slot = datetime(2026, 7, 7, 10, 15)
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            live = lc.resolve_flexible_consumers_live_power(
                consumers=self._consumers(),
                filter_contexts=filter_contexts,
                slot_datetime=slot,
            )
        assert live.kw["pool_filter"] == 0.18
        assert live.kw["swimspa"] == 0.0
        assert live.chart_kw["pool_filter"] == 0.18
        assert live.chart_kw["swimspa"] == 0.0

    def test_native_filter_inferred_at_sub_nominal_meter_reading(self):
        """Prod-Dump 2026-07-09 12:05: Gesamtzähler ~0,15 kW, Toleranz ±0,05."""
        reads = self._reads(
            {
                "Earnie_Swim-Spa-P_act": 0.15,
                "homie_bwa_spa_filter2": 0.0,
                "homie_bwa_spa_filter1": 0.0,
            }
        )
        filter_contexts = {
            "pool_filter": {
                "native_start_hour": 10,
                "native_duration_hours": 4.0,
            }
        }
        slot = datetime(2026, 7, 9, 12, 5, tzinfo=ZoneInfo("Europe/Vienna"))
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            live = lc.resolve_flexible_consumers_live_power(
                consumers=self._consumers(),
                filter_contexts=filter_contexts,
                slot_datetime=slot,
            )
        assert live.kw["pool_filter"] == 0.18
        assert live.kw["swimspa"] == 0.0

    def test_chart_kw_omits_milp_fallback_when_meter_missing(self):
        reads = self._reads(
            {"Earnie_Swim-Spa-P_act": None, "homie_bwa_spa_filter2": 0.0}
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            live = lc.resolve_flexible_consumers_live_power(
                fallbacks={"swimspa": 2.8},
                consumers=self._consumers(),
            )
        assert live.kw["swimspa"] == 2.8
        assert "swimspa" not in live.chart_kw
        assert "swimspa" not in live.measured_ids

    def test_filter_off_leaves_heating_unchanged(self):
        reads = self._reads(
            {"Earnie_Swim-Spa-P_act": 2.8, "homie_bwa_spa_filter2": 0.0}
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            result = lc.fetch_flexible_consumers_live_kw(consumers=self._consumers())
        assert result["pool_filter"] == 0.0
        assert result["swimspa"] == 2.8

    def test_no_subtraction_when_heating_uses_fallback(self):
        """Zähler antwortet nicht → Fallback (Heizungs-Soll, bereits filterfrei), kein Abzug."""
        reads = self._reads(
            {"Earnie_Swim-Spa-P_act": None, "homie_bwa_spa_filter2": 1.0}
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            result = lc.fetch_flexible_consumers_live_kw(
                fallbacks={"swimspa": 2.8}, consumers=self._consumers()
            )
        assert result["swimspa"] == 2.8
        assert result["pool_filter"] == 0.18

    def test_deduction_clamped_to_zero(self):
        reads = self._reads(
            {"Earnie_Swim-Spa-P_act": 0.1, "homie_bwa_spa_filter2": 1.0}
        )
        with patch.object(lc, "fetch_loxone_generic_value", side_effect=reads):
            result = lc.fetch_flexible_consumers_live_kw(consumers=self._consumers())
        assert result["swimspa"] == 0.0

    def test_resolve_nominal_current_binding_as_amperes(self):
        consumer = {
            "id": "eauto",
            "nominal_power_kw": 3.5,
            "ehal_bindings": {"get_evcs_nominal_current": "Ladestrom Max"},
            "charging_schedule": {
                "nominal_power_voltage_v": 230.0,
                "nominal_power_phases": 3,
            },
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=16.0) as gen:
            live = lc.resolve_consumer_nominal_power_kw(consumer)
        assert live == pytest.approx(11.04)
        gen.assert_called_once_with("Ladestrom Max")

    def test_resolve_nominal_current_inbox_float(self):
        consumer = {
            "id": "eauto",
            "nominal_power_kw": 3.5,
            "ehal_bindings": {"get_evcs_nominal_current": "Earnie_EAuto_MaxStrom"},
            "charging_schedule": {
                "nominal_power_voltage_v": 230.0,
                "nominal_power_phases": 3,
            },
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=16.0):
            live = lc.resolve_consumer_nominal_power_kw(consumer)
        assert live == pytest.approx(11.04)

    def test_resolve_nominal_current_wallbox_qualified_binding_as_amperes(self):
        """Fixed pair view (DM6): the wallbox's charger binding arrives qualified
        (``evcs.<Wallbox>.get_evcs_nominal_current``); the live 16 A must be converted
        with the pair's 220 V / 1 phase, never taken as 16 kW."""
        consumer = {
            "id": "e_auto",
            "type": "ev",
            "nominal_power_kw": 3.5,
            "ehal_bindings": {"evcs.e_auto.get_evcs_nominal_current": ""},
            "charging_schedule": {
                "nominal_power_voltage_v": 220.0,
                "nominal_power_phases": 1,
            },
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=16.0) as gen:
            live = lc.resolve_consumer_nominal_power_kw(consumer)
        assert live == pytest.approx(3.52)
        gen.assert_called_once_with("evcs.e_auto.get_evcs_nominal_current")

    def test_resolve_nominal_power_ignores_legacy_charging_nest(self):
        """Nest-only ``nominal_power_kw_name`` is no longer resolved (entity-scoped only)."""
        consumer = {
            "id": "eauto",
            "nominal_power_kw": 3.5,
            "charging_schedule": {
                "loxone": {"nominal_power_kw_name": "Ladestrom Max"},
            },
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=16.0):
            assert lc.resolve_consumer_nominal_power_kw(consumer) == 3.5

    def test_resolve_nominal_power_fallback_on_missing_io(self):
        consumer = {"id": "x", "nominal_power_kw": 1.6, "ehal_bindings": {}}
        assert lc.resolve_consumer_nominal_power_kw(consumer) == 1.6

    def test_resolve_battery_capacity_from_binding(self):
        consumer = {
            "id": "eauto",
            "ehal_bindings": {"sens_evcs_bat_capacity": "Batteriekapazität_E-Auto"},
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=77.0) as gen:
            assert lc.resolve_consumer_battery_capacity_kwh(consumer) == pytest.approx(77.0)
        gen.assert_called_once_with("Batteriekapazität_E-Auto")

    def test_resolve_battery_capacity_ignores_legacy_charging_nest(self):
        consumer = {
            "id": "eauto",
            "charging_schedule": {
                "loxone": {"battery_capacity_kwh_name": "Batteriekapazität_E-Auto"},
            },
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=77.0):
            assert lc.resolve_consumer_battery_capacity_kwh(consumer) is None

    def test_resolve_battery_capacity_fails_without_loxone_value(self):
        consumer = {
            "id": "eauto",
            "ehal_bindings": {"sens_evcs_bat_capacity": "Batteriekapazität_E-Auto"},
        }
        with patch.object(lc, "fetch_loxone_generic_value", return_value=None):
            assert lc.resolve_consumer_battery_capacity_kwh(consumer) is None

    def test_resolve_battery_capacity_fails_without_io_name(self):
        consumer = {"id": "eauto", "ehal_bindings": {}}
        assert lc.resolve_consumer_battery_capacity_kwh(consumer) is None


class TestBuildSentSnapshot:
    def test_snapshot_contains_huawei_and_consumer_merker(self):
        consumers = [
            {
                "id": "swimspa",
                "name": "SwimSpa",
                "nominal_power_kw": 2.8,
                "optimizer_enabled": True,
                "daily_target_kwh": 8.0,
                "daily_target_source": "historical",
                "ehal_bindings": {
                    "flex.swimspa.set_enable": "Earnie_SwimSpa_Freigabe",
                },
            }
        ]
        ess_names = {
            "set_ess_active_power": "Earnie_Batterie_Sollleistung",
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }

        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_battery_params", return_value={"max_power_kw": 5.0, "battery_capacity_kwh": 15.0, "min_soc": 5.0, "max_soc": 100.0}
        ), patch.object(
            lc.config, "get_flexible_consumers", return_value=consumers
        ), patch(
            "integrations.ehal_debug_mapping.has_mappable_live_batteries",
            return_value=False,
        ):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=1,
                target_power_kw=2.0,
                target_soc=80.0,
                consumer_powers={"swimspa": 2.8},
                charging_contexts={},
            )

        assert "Earnie_Ziel_SoC" not in snapshot
        assert snapshot["Earnie_Batterie_Sollleistung"] == -2.0
        assert snapshot["Earnie_Ziel_LadeLeistung"] == 5.0
        assert snapshot["Earnie_Ziel_Entladeleistung"] == 0.0
        assert snapshot["Earnie_Steuerbefehl"] == 1.0
        assert snapshot["Earnie_SwimSpa_Freigabe"] == 1.0

    def test_snapshot_contains_power_setpoint_as_amps(self):
        consumers = [
            {
                "id": "eauto",
                "name": "E-Auto",
                "nominal_power_kw": 3.5,
                "min_power_kw": 1.4,
                "optimizer_enabled": True,
                "daily_target_kwh": 10.0,
                "daily_target_source": "config",
                "ehal_bindings": {
                    "set_evcs_max_current": "Earnie_EAuto_Ziel_kW",
                    "set_evcs_mode": "Earnie_EAuto_Modus",
                },
            }
        ]
        ess_names = {
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }

        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_flexible_consumers", return_value=consumers
        ):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=0,
                target_power_kw=0.0,
                target_soc=80.0,
                consumer_powers={"eauto": 2.5},
                charging_contexts={},
                consumer_pv_follow={"eauto": 0},
            )

        # 2.5 kW @ 230 V / 1 ph → A
        assert snapshot["Earnie_EAuto_Ziel_kW"] == pytest.approx(2.5 * 1000.0 / 230.0, abs=1e-3)
        assert "Earnie_EAuto_pv_follow" not in snapshot

    def test_snapshot_pv_follow_sends_pmax_as_amps(self):
        consumers = [
            {
                "id": "eauto",
                "name": "E-Auto",
                "nominal_power_kw": 3.5,
                "min_power_kw": 1.4,
                "optimizer_enabled": True,
                "daily_target_kwh": 10.0,
                "daily_target_source": "config",
                "ehal_bindings": {
                    "set_evcs_max_current": "Earnie_EAuto_Ziel_kW",
                    "set_evcs_mode": "Earnie_EAuto_Modus",
                },
            }
        ]
        ess_names = {
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }

        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_flexible_consumers", return_value=consumers
        ):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=0,
                target_power_kw=0.0,
                target_soc=80.0,
                consumer_powers={"eauto": 2.0},
                charging_contexts={},
                consumer_pv_follow={"eauto": 1},
            )

        assert snapshot["Earnie_EAuto_Ziel_kW"] == pytest.approx(3.5 * 1000.0 / 230.0, abs=1e-3)
        assert snapshot["Earnie_EAuto_Modus"] == 1.0

    def test_snapshot_suppresses_power_when_anticipated_absent(self):
        consumers = [
            {
                "id": "eauto",
                "name": "E-Auto",
                "nominal_power_kw": 3.5,
                "min_power_kw": 1.4,
                "optimizer_enabled": True,
                "daily_target_kwh": 10.0,
                "daily_target_source": "config",
                "ehal_bindings": {
                    "set_evcs_max_current": "Earnie_EAuto_Ziel_kW",
                    "set_evcs_mode": "Earnie_EAuto_Modus",
                },
            }
        ]
        ess_names = {
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }
        absent_ctx = {
            "eauto": {
                "active": True,
                "plugged_in": False,
                "anticipated": True,
                "target_kwh": 14.222,
            }
        }

        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_flexible_consumers", return_value=consumers
        ):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=0,
                target_power_kw=0.0,
                target_soc=80.0,
                consumer_powers={"eauto": 2.76},
                charging_contexts=absent_ctx,
                consumer_pv_follow={"eauto": 1},
            )

        assert snapshot["Earnie_EAuto_Ziel_kW"] == 0.0
        assert snapshot["Earnie_EAuto_Modus"] == 0.0

    def test_snapshot_set_evcs_mode_off_when_absent_or_standby(self):
        consumers = [
            {
                "id": "eauto",
                "name": "E-Auto",
                "nominal_power_kw": 3.5,
                "min_power_kw": 1.4,
                "optimizer_enabled": True,
                "daily_target_kwh": 10.0,
                "daily_target_source": "config",
                "ehal_bindings": {
                    "set_evcs_max_current": "Earnie_EAuto_Soll_A",
                    "set_evcs_mode": "Earnie_EAuto_Modus",
                },
            }
        ]
        ess_names = {
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }
        cases = (
            {
                "powers": {"eauto": 2.0},
                "pv_follow": {"eauto": 1},
                "ctx": {
                    "eauto": {
                        "active": True,
                        "plugged_in": False,
                        "anticipated": True,
                        "target_kwh": 10.0,
                    }
                },
                "expect_amps": 0.0,
                "expect_mode": 0.0,
            },
            {
                "powers": {"eauto": 2.0},
                "pv_follow": {"eauto": 0},
                "ctx": {
                    "eauto": {
                        "active": False,
                        "plugged_in": True,
                        "target_kwh": 0.0,
                    }
                },
                "expect_amps": 0.0,
                "expect_mode": 0.0,
            },
            {
                "powers": {"eauto": 0.0},
                "pv_follow": {"eauto": 0},
                "ctx": {"eauto": {"active": True, "plugged_in": True}},
                "expect_amps": 0.0,
                "expect_mode": 0.0,
            },
        )
        for case in cases:
            with patch("house_config.ess_bindings.resolve_primary_ess_binding", side_effect=lambda kind, **kw: ess_names.get(kind, "")), patch.object(lc.config, "get_flexible_consumers", return_value=consumers):
                snapshot = lc.build_sent_loxone_snapshot(
                    mode=0,
                    target_power_kw=0.0,
                    target_soc=80.0,
                    consumer_powers=case["powers"],
                    charging_contexts=case["ctx"],
                    consumer_pv_follow=case["pv_follow"],
                )
            assert snapshot["Earnie_EAuto_Soll_A"] == case["expect_amps"]
            assert snapshot["Earnie_EAuto_Modus"] == case["expect_mode"]
            assert "Earnie_EAuto_pv_follow" not in snapshot

    def test_snapshot_set_evcs_mode_pv_and_now_encoding(self):
        consumers = [
            {
                "id": "eauto",
                "name": "E-Auto",
                "nominal_power_kw": 3.5,
                "min_power_kw": 1.4,
                "optimizer_enabled": True,
                "daily_target_kwh": 10.0,
                "daily_target_source": "config",
                "ehal_bindings": {
                    "set_evcs_max_current": "Earnie_EAuto_Soll_A",
                    "set_evcs_mode": "Earnie_EAuto_Modus",
                },
            }
        ]
        ess_names = {
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }
        # PV surplus → mode=1
        with patch("house_config.ess_bindings.resolve_primary_ess_binding", side_effect=lambda kind, **kw: ess_names.get(kind, "")), patch.object(lc.config, "get_flexible_consumers", return_value=consumers):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=0,
                target_power_kw=0.0,
                target_soc=80.0,
                consumer_powers={"eauto": 2.0},
                charging_contexts={"eauto": {"active": True, "plugged_in": True}},
                consumer_pv_follow={"eauto": 1},
            )
        assert snapshot["Earnie_EAuto_Modus"] == 1.0
        assert "Earnie_EAuto_pv_follow" not in snapshot

        # Fixed set_evcs_max_current (not PV) → mode=2
        with patch("house_config.ess_bindings.resolve_primary_ess_binding", side_effect=lambda kind, **kw: ess_names.get(kind, "")), patch.object(lc.config, "get_flexible_consumers", return_value=consumers):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=0,
                target_power_kw=0.0,
                target_soc=80.0,
                consumer_powers={"eauto": 2.0},
                charging_contexts={"eauto": {"active": True, "plugged_in": True}},
                consumer_pv_follow={"eauto": 0},
            )
        assert snapshot["Earnie_EAuto_Soll_A"] > 0.0
        assert snapshot["Earnie_EAuto_Modus"] == 2.0
        assert "Earnie_EAuto_pv_follow" not in snapshot

        # Sofort laden skip → mode=2 (no amp setpoint from Earnie)
        with patch("house_config.ess_bindings.resolve_primary_ess_binding", side_effect=lambda kind, **kw: ess_names.get(kind, "")), patch.object(lc.config, "get_flexible_consumers", return_value=consumers):
            values = lc._flexible_consumer_output_values(
                consumers[0],
                {"eauto": 3.5},
                {"eauto": {"skip_loxone_output": True}},
            )
        assert values["Earnie_EAuto_Modus"] == 2.0
        assert "Earnie_EAuto_pv_follow" not in values


    def test_build_snapshot_does_not_send_to_loxone(self):
        consumers = [
            {
                "id": "eauto",
                "name": "E-Auto",
                "nominal_power_kw": 3.5,
                "min_power_kw": 1.4,
                "optimizer_enabled": True,
                "daily_target_kwh": 10.0,
                "daily_target_source": "config",
                "ehal_bindings": {
                    "set_evcs_max_current": "Earnie_EAuto_Ziel_kW",
                    "set_evcs_mode": "Earnie_EAuto_Modus",
                },
            }
        ]
        ess_names = {
            "set_ess_charge_power_limit": "Earnie_Ziel_LadeLeistung",
            "set_ess_discharge_power_limit": "Earnie_Ziel_Entladeleistung",
            "set_ess_mode": "Earnie_Steuerbefehl",
        }

        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_flexible_consumers", return_value=consumers
        ):
            snapshot = lc.build_sent_loxone_snapshot(
                mode=0,
                target_power_kw=0.0,
                target_soc=80.0,
                consumer_powers={"eauto": 2.5},
                charging_contexts={},
                consumer_pv_follow={"eauto": 0},
            )

        assert snapshot["Earnie_EAuto_Ziel_kW"] == pytest.approx(2.5 * 1000.0 / 230.0, abs=1e-3)
        # Earnie charges via set_evcs_max_current without PV-follow → Modus "now"
        assert snapshot["Earnie_EAuto_Modus"] == 2.0


class TestSendHuaweiAndConsumers:
    def test_send_huawei_modbus_states_returns_c1_records(self):
        ess_names = {
            "set_ess_active_power": "Active",
            "set_ess_charge_power_limit": "Charge",
            "set_ess_discharge_power_limit": "Discharge",
            "set_ess_mode": "Cmd",
        }
        io_index = {
            "Active": "set_ess_active_power",
            "Charge": "set_ess_charge_power_limit",
            "Discharge": "set_ess_discharge_power_limit",
            "Cmd": "set_ess_mode",
        }
        fake_record = lc.LoxoneWriteRecord(
            io_name="x", value=1.0, success=True, written_at="2026-07-14T10:00:00"
        )
        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_battery_params", return_value={"max_power_kw": 5.0, "battery_capacity_kwh": 15.0, "min_soc": 5.0, "max_soc": 100.0}
        ), patch(
            "integrations.ehal_debug_mapping.build_loxone_setpoint_io_index",
            return_value=io_index,
        ), patch(
            "integrations.ehal_debug_mapping.has_mappable_live_batteries",
            return_value=False,
        ), patch(
            "integrations.loxone_writes._publish_setpoint_traced",
            return_value=fake_record,
        ) as mock_pub:
            records = lc.send_huawei_modbus_states(mode=3, target_power_kw=1.5, target_soc=55.0)

        assert len(records) == 4
        assert mock_pub.call_count == 4
        qids = [c.args[0] for c in mock_pub.call_args_list]
        assert "set_ess_active_power" in qids
        assert "set_ess_charge_power_limit" in qids
        assert "set_ess_discharge_power_limit" in qids
        assert "set_ess_mode" in qids
        assert "SoC" not in qids

    def test_send_huawei_modbus_states_calls_ess_outputs_only(self):
        ess_names = {
            "set_ess_charge_power_limit": "Charge",
            "set_ess_discharge_power_limit": "Discharge",
            "set_ess_mode": "Cmd",
        }
        io_index = {
            "Charge": "set_ess_charge_power_limit",
            "Discharge": "set_ess_discharge_power_limit",
            "Cmd": "set_ess_mode",
        }
        with patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: ess_names.get(kind, ""),
        ), patch.object(
            lc.config, "get_battery_params", return_value={"max_power_kw": 5.0, "battery_capacity_kwh": 15.0, "min_soc": 5.0, "max_soc": 100.0}
        ), patch(
            "integrations.ehal_debug_mapping.build_loxone_setpoint_io_index",
            return_value=io_index,
        ), patch(
            "integrations.ehal_debug_mapping.has_mappable_live_batteries",
            return_value=False,
        ), patch(
            "integrations.loxone_writes._publish_setpoint_traced",
            return_value=lc.LoxoneWriteRecord("x", 0.0, True, "t"),
        ) as mock_pub:
            lc.send_huawei_modbus_states(mode=3, target_power_kw=1.5, target_soc=55.0)

        assert mock_pub.call_count == 3
        qids = [c.args[0] for c in mock_pub.call_args_list]
        assert set(qids) == {
            "set_ess_charge_power_limit",
            "set_ess_discharge_power_limit",
            "set_ess_mode",
        }

    def test_send_flexible_consumer_states_skips_without_output(self):
        consumers = [
            {
                "id": "hidden",
                "name": "Hidden",
                "nominal_power_kw": 1.0,
                "optimizer_enabled": True,
                "daily_target_kwh": 1.0,
                "daily_target_source": "config",
                "loxone_outputs": {},
            }
        ]
        with patch.object(lc.config, "get_flexible_consumers", return_value=consumers), patch(
            "integrations.loxone_writes._publish_setpoint_traced",
            return_value=lc.LoxoneWriteRecord("x", 0.0, True, "t"),
        ) as mock_pub:
            lc.send_flexible_consumer_states({"hidden": 1.0})

        mock_pub.assert_not_called()
