"""Entity-scoped get_ess_* enrichment for powerstation / ESS live limits."""
from __future__ import annotations

from unittest.mock import patch

from integrations.ehal_live_ess_limits import enrich_telemetry_with_ess_live_limits


def test_enrich_adds_entity_scoped_soc_limits_for_limits_from_live():
    bat = {
        "id": "ecoflow_delta_3",
        "limits_from_live": True,
        "ehal_bindings": {
            "ess.ecoflow_delta_3.get_ess_soc_min": "",
            "ess.ecoflow_delta_3.get_ess_soc_max": "",
        },
    }

    def _fake_read(address: str, kind: str):
        if kind == "get_ess_soc_min":
            return 10.0
        if kind == "get_ess_soc_max":
            return 95.0
        return None

    with (
        patch(
            "integrations.ehal_live_ess_limits._batteries_needing_live_limits",
            return_value=[bat],
        ),
        patch(
            "integrations.ehal_live_ess_limits._read_limit_from_address",
            side_effect=_fake_read,
        ),
    ):
        out = enrich_telemetry_with_ess_live_limits({})

    assert out["ess.ecoflow_delta_3.get_ess_soc_min"] == 10.0
    assert out["ess.ecoflow_delta_3.get_ess_soc_max"] == 95.0


def test_enrich_skips_when_limits_from_live_off():
    with patch(
        "integrations.ehal_live_ess_limits._batteries_needing_live_limits",
        return_value=[],
    ):
        out = enrich_telemetry_with_ess_live_limits({"get_ess_soc_max": 80.0})
    assert out == {"get_ess_soc_max": 80.0}


def test_ha_negative_max_charge_power_reads_as_zero_like_the_plant_path(monkeypatch):
    """A negative max charge or discharge power reads as 0 per battery; the SoC minimum does not."""
    from types import SimpleNamespace

    from integrations import ehal_live_ess_limits as limits
    from integrations import ha_push_read

    fake_live = SimpleNamespace(
        is_openems_backend=lambda: False,
        is_ha_backend=lambda: True,
        is_ehal_push_backend=lambda: True,
        get_push_adapter=lambda: SimpleNamespace(cfg=SimpleNamespace(sign={})),
    )
    monkeypatch.setattr(limits, "live", fake_live)
    monkeypatch.setattr(ha_push_read, "read_push_ehal_value", lambda addr, **_: -1500.0)
    qid = "ess.ecoflow_delta_3.get_ess_max_charge_power"
    assert limits._read_limit_from_address(qid, "get_ess_max_charge_power") == 0.0
    assert limits._read_limit_from_address(
        "ess.ecoflow_delta_3.get_ess_max_discharge_power", "get_ess_max_discharge_power"
    ) == 0.0
    assert limits._read_limit_from_address(
        "ess.ecoflow_delta_3.get_ess_soc_min", "get_ess_soc_min"
    ) == -1500.0
