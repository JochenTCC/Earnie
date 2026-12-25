"""Regression: HA live values with more house batteries in the catalogue than in the Live scenario.

Commit 9a765e1 (HAOE-5) bound every ESS lookup to the battery of the Live scenario, also the
explicit ``ess.<id>.sens_ess_power``. The plant sum asks every grid-tied house battery, so each
telemetry read failed with "incomplete grid-tied house ESS power coverage".
"""
from __future__ import annotations

import pytest

from ehal.ess_fields import ess_field
from integrations.ha_adapter import HaAdapter, HaConfig, HaHttpError
from runtime_store import loxone_push_inbox as inbox

SMALL, LARGE = "default_5kwh", "upgrade_10kwh"
GRID = "sens_grid_power_active"
GRID_QID = "grid.meter.sens_grid_power_active"
INBOX = {
    GRID_QID: 500.0,
    ess_field(SMALL, "sens_ess_power"): 1200.0,
    ess_field(LARGE, "sens_ess_power"): -300.0,
    ess_field(SMALL, "sens_ess_soc"): 40.0,
    ess_field(LARGE, "sens_ess_soc"): 80.0,
}


@pytest.fixture(autouse=True)
def plant(monkeypatch):
    """Two grid-tied house batteries in components.json, all values in the push inbox."""
    components = {
        "batteries": [
            {"id": bid, "type": "house", "inverter_id": "wr"} for bid in (SMALL, LARGE)
        ],
        "inverters": [{"id": "wr", "type": "hybrid", "ac_connection": "grid_tied", "efficiency": 1.0}],
        "pv_systems": [],
    }
    attribution = "integrations.pv_attribution"
    monkeypatch.setattr(f"{attribution}.load_house_for_attribution", lambda: {"plant": {}, "profiles": {}})
    monkeypatch.setattr(f"{attribution}.load_components_for_attribution", lambda: components)
    monkeypatch.setattr(
        "integrations.ha_push_read.read_push_value",
        lambda qid, **_kw: (INBOX[qid], inbox.STATE_OK) if qid in INBOX else (None, inbox.STATE_READ_ERROR),
    )


def _adapter(live_id: str, *, without: str = "") -> HaAdapter:
    fields = {GRID: GRID_QID, **{qid: qid for qid in INBOX if qid != GRID_QID}}
    fields.pop(without, None)
    return HaAdapter(
        HaConfig(
            base_url="",
            token="",
            adapter_id="test",
            entities=dict.fromkeys(fields, ""),
            push_read_qids=fields,
            live_battery_id=live_id,
        )
    )


@pytest.mark.parametrize("live_id", [SMALL, LARGE, ""])
def test_the_plant_power_is_the_sum_of_both_batteries(live_id) -> None:
    telemetry = _adapter(live_id).read_telemetry()
    assert telemetry["sens_ess_power"] == pytest.approx(900.0)
    assert telemetry["sens_power_consumers"] == pytest.approx(1400.0)


def test_an_unmapped_battery_does_not_get_the_power_of_the_live_one() -> None:
    missing = ess_field(LARGE, "sens_ess_power")
    with pytest.raises(HaHttpError, match=rf"missing: {missing}\)"):
        _adapter(SMALL, without=missing).read_telemetry()


@pytest.mark.parametrize(("live_id", "soc"), [(SMALL, 40.0), (LARGE, 80.0)])
def test_a_bare_kind_still_means_the_live_battery(live_id, soc) -> None:
    assert _adapter(live_id)._read_mapped_numeric("sens_ess_soc") == pytest.approx(soc)


def test_a_bare_kind_only_the_other_battery_has_is_not_read() -> None:
    adapter = _adapter(SMALL, without=ess_field(SMALL, "sens_ess_soc"))
    with pytest.raises(HaHttpError, match="mapping incomplete: sens_ess_soc"):
        adapter._read_mapped_numeric("sens_ess_soc")
