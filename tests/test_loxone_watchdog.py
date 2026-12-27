"""Tests für Loxone-Watchdog: Soll-Ist-Vergleich und Korrektur."""
from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("EARNIE_OFFLINE", "1")

from integrations import loxone_watchdog as wd
from integrations.loxone_comm_trace import LoxoneWriteRecord


class TestExpectedSnapshotFromRunState:
    def test_uses_stored_loxone_sent_when_present(self):
        state = {
            "success": True,
            "loxone_sent": {"Earnie_Ziel_SoC": 75.0, "Earnie_Steuerbefehl": 0.0},
        }
        snapshot = wd.expected_loxone_snapshot_from_run_state(state)
        assert snapshot == {"Earnie_Ziel_SoC": 75.0, "Earnie_Steuerbefehl": 0.0}

    def test_returns_none_without_success(self):
        assert wd.expected_loxone_snapshot_from_run_state({"success": False}) is None

    def test_rebuilds_from_mode_when_loxone_sent_missing(self):
        state = {
            "success": True,
            "mode": 1,
            "target_power_kw": 2.0,
            "target_soc_percent": 60.0,
            "consumer_powers_kw": {},
        }
        with patch.object(
            wd.loxone_client,
            "build_sent_loxone_snapshot",
            return_value={"SoC": 60.0},
        ) as mock_build:
            snapshot = wd.expected_loxone_snapshot_from_run_state(state)

        assert snapshot == {"SoC": 60.0}
        mock_build.assert_called_once_with(1, 2.0, 60.0, {}, None, {})


class TestVerifyAndRestore:
    def test_no_mismatch_when_within_tolerance(self):
        expected = {"Earnie_Ziel_LadeLeistung": 2.0}
        published = {
            "Earnie_Ziel_LadeLeistung": {"value": 2.02, "published_at": "t0"},
        }
        with patch(
            "integrations.ehal_write.load_published_records", return_value=published
        ), patch(
            "integrations.ehal_write.published_fetched_at", return_value="t1"
        ), patch.object(
            wd, "_qualified_id_for_watchdog_key", return_value="Earnie_Ziel_LadeLeistung"
        ), patch.object(wd.config, "get_flexible_consumers", return_value=[]), patch.object(
            wd.config, "get", return_value=""
        ), patch.object(wd, "_restore_via_publish") as mock_restore:
            mismatches = wd.verify_and_restore_loxone_states(expected)

        assert mismatches == []
        mock_restore.assert_not_called()

    def test_corrects_charge_power_outside_tolerance(self):
        expected = {"Earnie_Ziel_LadeLeistung": 2.0}
        published = {
            "Earnie_Ziel_LadeLeistung": {"value": 1.8, "published_at": "t0"},
        }
        with patch(
            "integrations.ehal_write.load_published_records", return_value=published
        ), patch(
            "integrations.ehal_write.published_fetched_at", return_value="t1"
        ), patch.object(
            wd, "_qualified_id_for_watchdog_key", return_value="Earnie_Ziel_LadeLeistung"
        ), patch.object(wd.config, "get_flexible_consumers", return_value=[]), patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: (
                "Earnie_Steuerbefehl" if kind == "set_ess_mode" else ""
            ),
        ), patch.object(wd, "_restore_via_publish", return_value=True) as mock_restore:
            mismatches = wd.verify_and_restore_loxone_states(expected)

        assert len(mismatches) == 1
        assert mismatches[0].expected == 2.0
        assert mismatches[0].actual == 1.8
        assert mismatches[0].corrected is True
        mock_restore.assert_called_once_with("Earnie_Ziel_LadeLeistung", 2.0)

    def test_missing_ledger_triggers_republish(self):
        expected = {"Earnie_Steuerbefehl": 1.0}
        with patch(
            "integrations.ehal_write.load_published_records", return_value={}
        ), patch(
            "integrations.ehal_write.published_fetched_at", return_value=None
        ), patch.object(
            wd, "_qualified_id_for_watchdog_key", return_value="Earnie_Steuerbefehl"
        ), patch.object(wd.config, "get_flexible_consumers", return_value=[]), patch(
            "house_config.ess_bindings.resolve_primary_ess_binding",
            side_effect=lambda kind, **kw: (
                "Earnie_Steuerbefehl" if kind == "set_ess_mode" else ""
            ),
        ), patch.object(wd, "_restore_via_publish", return_value=True) as mock_restore:
            mismatches = wd.verify_and_restore_loxone_states(expected)

        assert len(mismatches) == 1
        assert mismatches[0].read_failed is True
        assert mismatches[0].corrected is True
        mock_restore.assert_called_once_with("Earnie_Steuerbefehl", 1.0)

    def test_restore_via_publish_uses_io_index(self):
        fake = LoxoneWriteRecord(
            "Earnie_Ziel_LadeLeistung", 2.0, True, "2026-10-08T12:00:00"
        )
        with patch(
            "integrations.ehal_debug_mapping.build_loxone_setpoint_io_index",
            return_value={"Earnie_Ziel_LadeLeistung": "set_ess_charge_power_limit"},
        ), patch(
            "integrations.loxone_writes._publish_setpoint_traced", return_value=fake
        ) as mock_pub:
            ok = wd._restore_via_publish("Earnie_Ziel_LadeLeistung", 2.0)
        assert ok is True
        mock_pub.assert_called_once_with(
            "set_ess_charge_power_limit", 2.0, io_name="Earnie_Ziel_LadeLeistung"
        )


class TestRunWatchdogCycle:
    LIMIT = "ess.house.set_ess_charge_power_limit"

    @pytest.fixture
    def cycle(self, tmp_path, monkeypatch):
        """Run one check of a 4 kW limit; returns the mismatches and the ledger value afterwards."""
        from integrations import ehal_write

        monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
        real_get = wd.config.get
        backend = {"name": ""}

        def get(key, *args, **kwargs):
            return backend["name"] if key == "EHAL_BACKEND" else real_get(key, *args, **kwargs)

        monkeypatch.setattr(wd.config, "get", get)
        monkeypatch.setattr(wd.config, "reload_config", lambda: None)
        monkeypatch.setattr(wd.config, "get_flexible_consumers", lambda **_kw: [])
        monkeypatch.setattr(
            "integrations.ehal_debug_mapping.build_loxone_setpoint_io_index",
            lambda **_kw: {self.LIMIT: self.LIMIT},
        )
        monkeypatch.setattr(
            wd.run_state,
            "load_run_state",
            lambda: {"success": True, "loxone_sent": {self.LIMIT: 4.0}},
        )

        def run(name: str, published: float):
            backend["name"] = name
            ehal_write.write_field(self.LIMIT, published)
            return wd.run_watchdog_cycle(), ehal_write.load_published()[self.LIMIT]

        ehal_write.clear_published_for_tests()
        yield run
        ehal_write.clear_published_for_tests()

    @pytest.mark.parametrize("backend", ["ha", "openems", "mqtt"])
    def test_a_limit_in_watts_is_not_overwritten_with_kilowatts(self, cycle, backend, caplog):
        with caplog.at_level("INFO"):
            assert cycle(backend, 4000.0) == ([], 4000.0)
        assert "nur mit dem Backend Loxone" in caplog.text

    @pytest.mark.parametrize("backend", ["loxone", ""])
    def test_loxone_drift_is_still_corrected(self, cycle, backend):
        mismatches, value = cycle(backend, 2.0)
        assert [(m.expected, m.actual, m.corrected) for m in mismatches] == [(4.0, 2.0, True)]
        assert value == 4.0
