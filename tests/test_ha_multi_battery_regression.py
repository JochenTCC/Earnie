"""Regression: HA live values with more house batteries in the catalogue than in the Live scenario.

Commit 9a765e1 (HAOE-5) bound every ESS lookup to the battery of the Live scenario, also the
explicit ``ess.<id>.sens_ess_power``. The plant sum asks every grid-tied house battery, so each
telemetry read failed with "incomplete grid-tied house ESS power coverage".

Decided 2026-12-25: only the batteries of the Live scenario count for the sum (HA and Loxone).
"""
from __future__ import annotations

import pytest

from ehal.ess_fields import ess_field
from ehal.field_registry import loxone_spec
from integrations import loxone_live_power, plant_balance
from integrations.ha_adapter import HaAdapter, HaConfig, HaHttpError
from integrations.loxone_adapter import LoxoneAdapter, LoxoneAdapterError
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


def _read(qid: str, **_kw):
    return (INBOX[qid], inbox.STATE_OK) if qid in INBOX else (None, inbox.STATE_READ_ERROR)


@pytest.fixture
def scenario(monkeypatch):
    """Set the batteries of the Live scenario (``None``: not resolved)."""

    def _set(*ids: str | None) -> None:
        planning = None if ids == (None,) else [{"id": bid} for bid in ids]
        monkeypatch.setattr("config.CONFIG._planning_batteries", planning, raising=False)

    _set(SMALL, LARGE)
    return _set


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
    monkeypatch.setattr("integrations.ha_push_read.read_push_value", _read)
    monkeypatch.setattr(inbox, "read_push_value", _read)
    monkeypatch.setattr(plant_balance, "_left_out_warned", set(), raising=False)
    return components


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
def test_the_plant_power_is_the_sum_of_both_batteries(scenario, live_id) -> None:
    telemetry = _adapter(live_id).read_telemetry()
    assert telemetry["sens_ess_power"] == pytest.approx(900.0)
    assert telemetry["sens_power_consumers"] == pytest.approx(1400.0)


def test_an_unmapped_battery_does_not_get_the_power_of_the_live_one(scenario) -> None:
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


@pytest.mark.parametrize(
    ("live", "power"), [((SMALL,), 1200.0), ((LARGE,), -300.0), ((), 0.0), ((None,), 900.0)]
)
def test_only_batteries_of_the_live_scenario_count(scenario, live, power) -> None:
    scenario(*live)
    assert _adapter(SMALL).read_telemetry()["sens_ess_power"] == pytest.approx(power)


def test_a_silent_battery_outside_the_live_scenario_does_not_block(scenario, monkeypatch, caplog) -> None:
    monkeypatch.delitem(INBOX, ess_field(LARGE, "sens_ess_power"))
    scenario(SMALL)
    assert _adapter(SMALL).read_telemetry()["sens_ess_power"] == pytest.approx(1200.0)
    assert LARGE not in caplog.text


def test_a_running_battery_outside_the_live_scenario_is_logged_once(scenario, caplog) -> None:
    scenario(SMALL)
    for _ in range(2):
        _adapter(SMALL).read_telemetry()
    assert [LARGE in r.getMessage() and "-300 W" in r.getMessage() for r in caplog.records] == [True]


def test_a_live_battery_missing_in_the_components_fails(scenario) -> None:
    scenario(SMALL, "gone")
    with pytest.raises(HaHttpError, match="gone"):
        _adapter(SMALL).read_telemetry()


@pytest.mark.parametrize(("live", "power"), [((SMALL,), 1200.0), ((SMALL, LARGE), None)])
def test_loxone_asks_only_batteries_of_the_live_scenario(scenario, plant, monkeypatch, live, power) -> None:
    """Loxone sends kW; the second battery sends nothing."""
    own = ess_field(SMALL, "sens_ess_power")
    values = {own: 1.2}
    for bat in plant["batteries"]:
        bat["ehal_bindings"] = {ess_field(bat["id"], "sens_ess_power"): ""}
    monkeypatch.setattr(inbox, "read_push_value", lambda qid, **_kw: (values.get(qid), inbox.STATE_OK))
    monkeypatch.setattr("integrations.loxone_client.fetch_loxone_generic_value", values.get)
    scenario(*live)
    adapter = LoxoneAdapter.__new__(LoxoneAdapter)
    if power is None:
        with pytest.raises(LoxoneAdapterError, match=LARGE):
            adapter._sum_ess_power_w(plant["batteries"], plant["inverters"])
    else:
        assert adapter._sum_ess_power_w(plant["batteries"], plant["inverters"]) == pytest.approx(power)
    assert loxone_live_power._live_house_ess_power_w(plant, loxone_spec("sens_ess_power")) == power
