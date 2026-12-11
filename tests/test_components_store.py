# tests/test_components_store.py
"""Tests für config/components.json Sidecar."""
from __future__ import annotations

import pytest

from house_config.components_store import (
    load_components_document,
    normalize_components_document,
    save_components_document,
)

_WR_MAIN = {
    "id": "wr_main",
    "label": "Haupt-WR",
    "type": "hybrid",
    "ac_connection": "grid_tied",
    "control": "full",
    "efficiency": 0.97,
}


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "components.json"
    save_components_document(
        str(path),
        {
            "inverters": [_WR_MAIN],
            "batteries": [
                {
                    "id": "bat",
                    "label": "5 kWh",
                    "inverter_id": "wr_main",
                    "battery_capacity_kwh": 5.0,
                    "battery_max_charge_power_kw": 3.0,
                    "battery_max_discharge_power_kw": 2.5,
                    "battery_efficiency": 0.97,
                    "battery_min_soc": 10.0,
                    "battery_max_soc": 100.0,
                    "threshold_power": 0.05,
                    "limits_from_live": True,
                    "control": "limits_only",
                    "regulates_on": "grid",
                    "battery_wear": {"enabled": False},
                }
            ],
            "pv_systems": [
                {
                    "id": "pv",
                    "label": "Dach",
                    "kwp": 9.0,
                    "dc_loss_fraction": 0.1,
                    "pv_tilt": 30,
                    "pv_azimuth": 0,
                    "inverter_id": "wr_main",
                }
            ],
        },
    )
    loaded = load_components_document(str(path))
    bat = loaded["batteries"][0]
    assert bat["id"] == "bat"
    assert bat["battery_max_charge_power_kw"] == 3.0
    assert bat["battery_max_discharge_power_kw"] == 2.5
    assert bat["limits_from_live"] is True
    assert bat["control"] == "limits_only"
    assert bat["inverter_id"] == "wr_main"
    assert "battery_max_power_kw" not in bat
    assert loaded["pv_systems"][0]["kwp"] == 9.0
    assert loaded["inverters"][0]["id"] == "wr_main"


def test_save_migrates_legacy_max_power_to_split_fields(tmp_path):
    path = tmp_path / "components.json"
    save_components_document(
        str(path),
        {
            "inverters": [_WR_MAIN],
            "batteries": [
                {
                    "id": "bat",
                    "label": "5 kWh",
                    "inverter_id": "wr_main",
                    "battery_capacity_kwh": 5.0,
                    "battery_max_power_kw": 2.5,
                    "battery_efficiency": 0.97,
                    "battery_min_soc": 10.0,
                    "battery_max_soc": 100.0,
                    "threshold_power": 0.05,
                    "regulates_on": "grid",
                    "battery_wear": {"enabled": False},
                }
            ],
            "pv_systems": [],
        },
    )
    bat = load_components_document(str(path))["batteries"][0]
    assert bat["battery_max_charge_power_kw"] == 2.5
    assert bat["battery_max_discharge_power_kw"] == 2.5
    assert bat["limits_from_live"] is False
    assert "battery_max_power_kw" not in bat


def test_normalize_rejects_duplicate_battery_ids():
    with pytest.raises(ValueError, match="doppelte id"):
        normalize_components_document(
            {
                "inverters": [_WR_MAIN],
                "batteries": [
                    {
                        "id": "bat",
                        "inverter_id": "wr_main",
                        "battery_capacity_kwh": 5.0,
                        "battery_max_power_kw": 2.5,
                        "battery_efficiency": 0.97,
                        "battery_min_soc": 10.0,
                        "battery_max_soc": 100.0,
                        "regulates_on": "grid",
                    },
                    {
                        "id": "bat",
                        "inverter_id": "wr_main",
                        "battery_capacity_kwh": 8.0,
                        "battery_max_power_kw": 4.0,
                        "battery_efficiency": 0.95,
                        "battery_min_soc": 10.0,
                        "battery_max_soc": 100.0,
                        "regulates_on": "grid",
                    },
                ],
                "pv_systems": [],
            }
        )


def test_load_missing_file_returns_empty_catalog(tmp_path):
    doc = load_components_document(str(tmp_path / "missing.json"))
    assert doc == {
        "inverters": [],
        "batteries": [],
        "pv_systems": [],
        "heating_systems": [],
        "wallboxes": [],
    }


def test_save_persists_powerstation_type_fields(tmp_path):
    path = tmp_path / "components.json"
    save_components_document(
        str(path),
        {
            "inverters": [],
            "batteries": [
                {
                    "id": "ps_wm",
                    "label": "1 kWh Virtuell",
                    "type": "powerstation",
                    "backing": "virtual",
                    "role": "single_use",
                    "attached_consumer_id": "waschmaschine",
                    "battery_capacity_kwh": 1.0,
                    "battery_max_charge_power_kw": 1.0,
                    "battery_max_discharge_power_kw": 0.0,
                    "battery_efficiency": 0.95,
                    "battery_min_soc": 5.0,
                    "battery_max_soc": 100.0,
                    "threshold_power": 0.05,
                    "battery_wear": {"enabled": False},
                }
            ],
            "pv_systems": [],
        },
    )
    bat = load_components_document(str(path))["batteries"][0]
    assert bat["type"] == "powerstation"
    assert bat["backing"] == "virtual"
    assert bat["role"] == "single_use"
    assert bat["attached_consumer_ids"] == ["waschmaschine"]
    assert bat["attached_consumer_id"] == "waschmaschine"


def test_save_persists_powerstation_without_attached_consumer(tmp_path):
    path = tmp_path / "components.json"
    save_components_document(
        str(path),
        {
            "inverters": [],
            "batteries": [
                {
                    "id": "ps_wm",
                    "label": "1 kWh Virtuell",
                    "type": "powerstation",
                    "backing": "virtual",
                    "role": "single_use",
                    "battery_capacity_kwh": 1.0,
                    "battery_max_charge_power_kw": 1.0,
                    "battery_max_discharge_power_kw": 0.0,
                    "battery_efficiency": 0.95,
                    "battery_min_soc": 5.0,
                    "battery_max_soc": 100.0,
                    "threshold_power": 0.05,
                    "battery_wear": {"enabled": False},
                }
            ],
            "pv_systems": [],
        },
    )
    bat = load_components_document(str(path))["batteries"][0]
    assert bat["type"] == "powerstation"
    assert bat.get("attached_consumer_id", "") == ""


def test_reject_pre_inverter_topology(tmp_path):
    path = tmp_path / "components.json"
    path.write_text(
        '{"batteries":[{"id":"a","kind":"battery_inverter"}],"pv_systems":[]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="migrate_inverters_once"):
        load_components_document(str(path))


@pytest.mark.parametrize(
    ("section", "bad_id"),
    [
        ("batteries", "Bat-1"),
        ("inverters", "WR Haupt"),
        ("pv_systems", "pv.sued"),
        ("wallboxes", "x" * 65),
    ],
)
def test_load_rejects_id_outside_ehal_slug(tmp_path, section, bad_id):
    """An id the inbox would refuse as Kennung is a load error, not a silent signal loss."""
    import json

    from house_config.components_store import clear_components_doc_cache

    path = tmp_path / "components.json"
    doc = {"inverters": [_WR_MAIN], "batteries": [], "pv_systems": []}
    if section == "inverters":
        doc["inverters"] = [dict(_WR_MAIN, id=bad_id)]
    else:
        doc[section] = [{"id": bad_id, "inverter_id": "wr_main", "regulates_on": "grid"}]
    path.write_text(json.dumps(doc), encoding="utf-8")
    clear_components_doc_cache()
    with pytest.raises(ValueError, match=r"EHAL-Kennung nicht erlaubt"):
        load_components_document(str(path))


def test_normalize_rejects_id_outside_ehal_slug():
    doc = {"inverters": [dict(_WR_MAIN, id="WR-Main")], "batteries": [], "pv_systems": []}
    with pytest.raises(ValueError, match=r"inverters\[0\] id 'WR-Main'"):
        normalize_components_document(doc)
