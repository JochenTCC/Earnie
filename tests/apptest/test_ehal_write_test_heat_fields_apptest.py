"""AppTest: the Schreibtest table shows value fields for the heat pump and SoC setpoints.

Backlog: "Bugfix — the Schreibtest cannot send the heat pump's store target and other
setpoints" (found 2026-12-23). Nothing reaches a hub: ``write_probes`` is patched.
"""
from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from tests.apptest.helpers import assert_clean

TARGET = "heatpump.waermepumpe.set_temperature_heat_storage_target"
OFFSET = "heatpump.waermepumpe.set_temperature_room_offset"
SG_READY = "heatpump.waermepumpe.set_sg_ready_state"
TARGET_SOC = "ess.house.set_ess_target_soc"
MIN_SOC = "ess.house.set_ess_min_soc"
FIELDS = [TARGET, OFFSET, SG_READY, TARGET_SOC, MIN_SOC]


@pytest.fixture(autouse=True)
def _plant(monkeypatch) -> None:
    from integrations import ehal_live
    from ui import ehal_write_test as ui

    monkeypatch.setattr(ui, "writes_allowed", lambda: True)
    monkeypatch.setattr(ui, "allowed_probe_fields", lambda *_a, **_k: list(FIELDS))
    monkeypatch.setattr(ui, "mapped_write_targets", lambda: {f: f for f in FIELDS})
    monkeypatch.setattr(ui, "default_ev_nominal_a", lambda: None)
    monkeypatch.setattr(ui.config, "get_battery_params", lambda *_a, **_k: {"max_power_kw": 5.0})
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(
        ehal_live,
        "fetch_heat_feedback",
        lambda *_a, **_k: {"get_temperature_heat_storage_max": 49.0},
    )
    monkeypatch.setattr(
        "integrations.ehal_debug_mapping._all_live_consumers",
        lambda: [{"id": "waermepumpe", "type": "thermal_annual"}],
    )


def _script() -> None:
    from ui import ehal_write_test as ui

    ui.render_write_test_section()


def test_ticked_rows_are_queued_with_their_values() -> None:
    at = AppTest.from_function(_script, default_timeout=30).run()
    assert_clean(at)
    assert at.number_input(key=f"ehal_write_test_val_{TARGET}").max == 49.0
    assert at.number_input(key=f"ehal_write_test_val_{OFFSET}").min == -1.0
    assert at.number_input(key=f"ehal_write_test_val_{TARGET_SOC}").value == 99.0
    for field in (TARGET, OFFSET, SG_READY, TARGET_SOC):
        at.checkbox(key=f"ehal_write_test_incl_{field}").check()
    at.run()
    at.number_input(key=f"ehal_write_test_val_{TARGET}").set_value(47.0)
    at.selectbox(key=f"ehal_write_test_val_{SG_READY}").set_value(3)
    at.run()
    at.button(key="ehal_write_test_manual_btn").click().run()
    assert_clean(at)
    assert at.session_state["ehal_write_test_pending"]["values"] == {
        TARGET: 47.0,
        OFFSET: 0.0,
        SG_READY: 3,
        TARGET_SOC: 99.0,
    }


def test_the_device_min_soc_row_says_why_it_cannot_be_sent() -> None:
    at = AppTest.from_function(_script, default_timeout=30).run()
    assert_clean(at)
    assert any("Tageslimit" in caption.value for caption in at.caption)
    assert at.checkbox(key=f"ehal_write_test_incl_{MIN_SOC}").disabled
    assert not at.checkbox(key=f"ehal_write_test_incl_{TARGET}").disabled
