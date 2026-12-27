"""HA backend: the Schreibtest publishes every ticked row."""
from __future__ import annotations

import pytest

from integrations import ehal_live
from integrations import ehal_write_test as ewt
from integrations.ehal_write import load_published
from integrations.ehal_write_test import write_probes
from integrations.ha_adapter import HaAdapter, HaConfig

INV_QID = "inv.wr_main.set_inv_ac_power_limit"
HEATPUMP_QID = "heatpump.waermepumpe.set_enable"
ESS_QID = "ess.house.set_ess_charge_power_limit"
EVCS_QID = "evcs.e_auto.set_evcs_max_current"


@pytest.fixture
def ha_adapter(monkeypatch: pytest.MonkeyPatch) -> HaAdapter:
    adapter = HaAdapter(
        HaConfig(
            base_url="http://ha:8123",
            token="t",
            adapter_id="test",
            entities={
                INV_QID: "",
                ESS_QID: "",
                EVCS_QID: "",
            },
            setpoint_qids={
                ESS_QID: ESS_QID,
                HEATPUMP_QID: HEATPUMP_QID,
                EVCS_QID: EVCS_QID,
            },
        )
    )
    monkeypatch.setattr(ewt.config, "is_silent_mode", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ha_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "is_openems_backend", lambda: False)
    monkeypatch.setattr(ehal_live, "is_ehal_network_backend", lambda: True)
    monkeypatch.setattr(ehal_live, "get_ha_adapter", lambda: adapter)
    monkeypatch.setattr(ehal_live, "get_adapter", lambda: adapter)
    monkeypatch.setattr(ehal_live, "get_network_adapter", lambda: adapter)
    monkeypatch.setattr(
        ehal_live,
        "live_ev_consumers",
        lambda: [{"id": "e_auto", "type": "ev", "charger_id": "e_auto", "charging_schedule": {}}],
    )
    return adapter


def test_inverter_ac_limit_is_published(ha_adapter: HaAdapter) -> None:
    error, _ = write_probes({INV_QID: 3000.0}, max_power_kw=10.0)
    assert error is None
    assert load_published()[INV_QID] == pytest.approx(3000.0)


def test_flex_set_enable_is_published(ha_adapter: HaAdapter) -> None:
    error, _ = write_probes({HEATPUMP_QID: 1}, max_power_kw=10.0)
    assert error is None
    assert load_published()[HEATPUMP_QID] == pytest.approx(1.0)


def test_a_mixed_selection_publishes_all_rows(ha_adapter: HaAdapter) -> None:
    error, _ = write_probes(
        {INV_QID: 2000.0, HEATPUMP_QID: 1, ESS_QID: 1500.0}, max_power_kw=10.0
    )
    assert error is None
    published = load_published()
    assert published[INV_QID] == pytest.approx(2000.0)
    assert published[HEATPUMP_QID] == pytest.approx(1.0)
    assert published[ESS_QID] == pytest.approx(1500.0)


def test_an_unmapped_flex_row_fails_loudly(ha_adapter: HaAdapter) -> None:
    with pytest.raises(ValueError, match="pool.pool_filter.set_enable"):
        write_probes({"pool.pool_filter.set_enable": 1}, max_power_kw=10.0)
    assert "pool.pool_filter.set_enable" not in load_published()


def test_charger_current_is_published_for_its_ev(ha_adapter: HaAdapter) -> None:
    """A wallbox current probe is published under its charger ID."""
    error, _ = write_probes({EVCS_QID: 6.0}, max_power_kw=10.0, ev_nominal_a=16.0)
    assert error is None
    assert load_published()[EVCS_QID] == pytest.approx(6.0)
