"""PV power plausibility (kWp): warnings for a likely Wp/kWp mix-up."""
from __future__ import annotations

import logging

from house_config.pv_power_plausibility import pv_array_kwp_warning, pv_power_warnings
from scripts import startup_checks as sc


def _pv(pv_id: str, kwp: float, inverter_id: str = "wr") -> dict:
    return {"id": pv_id, "label": pv_id.upper(), "pv_kwp": kwp, "dc_loss_fraction": 0.1, "inverter_id": inverter_id}


def test_plausible_plant_has_no_warning():
    inverters = [{"id": "wr", "label": "WR", "max_pv_input_kw": 12.0}]
    assert pv_power_warnings([_pv("sued", 7.14), _pv("west", 4.2)], inverters) == []


def test_array_at_the_bound_has_no_warning():
    assert pv_array_kwp_warning(100.0, label="Hof") is None


def test_single_array_in_wp_warns_and_names_the_mixup():
    messages = pv_power_warnings([_pv("sued", 7140.0)], [{"id": "wr"}])
    assert len(messages) == 1
    assert "„SUED“" in messages[0]
    assert "7140 kWp" in messages[0]
    assert "Wp statt kWp" in messages[0]


def test_sum_per_inverter_far_above_its_pv_input_warns():
    inverters = [{"id": "wr", "label": "Hybrid", "max_pv_input_kw": 10.0}]
    messages = pv_power_warnings([_pv("a", 60.0), _pv("b", 50.0)], inverters)
    assert len(messages) == 1
    assert "„Hybrid“" in messages[0]
    assert "110 kWp" in messages[0]
    assert "10 kW" in messages[0]


def test_sum_at_twice_the_pv_input_has_no_warning():
    inverters = [{"id": "wr", "max_pv_input_kw": 10.0}]
    assert pv_power_warnings([_pv("a", 12.0), _pv("b", 8.0)], inverters) == []


def test_inverter_without_pv_input_limit_is_not_compared():
    assert pv_power_warnings([_pv("a", 60.0), _pv("b", 50.0)], [{"id": "wr"}]) == []


def test_sum_counts_only_the_arrays_of_that_inverter():
    inverters = [
        {"id": "wr1", "max_pv_input_kw": 10.0},
        {"id": "wr2", "max_pv_input_kw": 10.0},
    ]
    assert pv_power_warnings([_pv("a", 15.0, "wr1"), _pv("b", 15.0, "wr2")], inverters) == []


def test_startup_check_logs_each_warning(monkeypatch, caplog):
    doc = {"pv_systems": [_pv("sued", 7140.0), _pv("west", 4200.0)], "inverters": [{"id": "wr"}]}
    monkeypatch.setattr(sc, "resolve_components_json_path", lambda: "components.json")
    monkeypatch.setattr(sc, "load_components_document", lambda path: doc)
    monkeypatch.setattr(sc, "normalize_components_document", lambda d: d)
    with caplog.at_level(logging.WARNING, logger=sc.logger.name):
        sc.run_pv_power_plausibility_on_startup()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert "7140 kWp" in warnings[0]
    assert "4200 kWp" in warnings[1]


def test_startup_check_is_silent_for_a_plausible_plant(monkeypatch, caplog):
    doc = {"pv_systems": [_pv("sued", 7.14)], "inverters": [{"id": "wr", "max_pv_input_kw": 8.0}]}
    monkeypatch.setattr(sc, "resolve_components_json_path", lambda: "components.json")
    monkeypatch.setattr(sc, "load_components_document", lambda path: doc)
    monkeypatch.setattr(sc, "normalize_components_document", lambda d: d)
    with caplog.at_level(logging.WARNING, logger=sc.logger.name):
        sc.run_pv_power_plausibility_on_startup()
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def _form_warnings(monkeypatch, fields: dict, *, stable_id: str, stored: list[dict], inverters: list[dict]):
    import ui.planning_pv_form as form

    shown: list[str] = []
    monkeypatch.setattr(form, "list_pv_systems", lambda: stored)
    monkeypatch.setattr(form, "list_inverters", lambda: inverters)
    monkeypatch.setattr(form.st, "warning", shown.append)
    form._render_pv_power_warnings(fields, stable_id=stable_id)
    return shown


def test_form_warns_for_the_value_in_the_form_not_the_stored_one(monkeypatch):
    fields = {"label": "Dach Süd", "kwp": 7140.0, "dc_loss_fraction": 0.1, "inverter_id": "wr"}
    shown = _form_warnings(
        monkeypatch, fields, stable_id="sued", stored=[_pv("sued", 7.14)], inverters=[{"id": "wr"}]
    )
    assert len(shown) == 1
    assert "„Dach Süd“" in shown[0] and "7140 kWp" in shown[0]


def test_form_shows_warnings_of_other_stored_arrays(monkeypatch):
    fields = {"label": "Neu", "kwp": 5.0, "dc_loss_fraction": 0.1, "inverter_id": "wr"}
    shown = _form_warnings(
        monkeypatch, fields, stable_id="", stored=[_pv("west", 4200.0)], inverters=[{"id": "wr"}]
    )
    assert len(shown) == 1
    assert "„WEST“" in shown[0]


def test_form_sums_the_form_value_with_the_stored_arrays_per_inverter(monkeypatch):
    fields = {"label": "Ost", "kwp": 15.0, "dc_loss_fraction": 0.1, "inverter_id": "wr"}
    shown = _form_warnings(
        monkeypatch,
        fields,
        stable_id="ost",
        stored=[_pv("ost", 5.0), _pv("west", 8.0)],
        inverters=[{"id": "wr", "label": "Hybrid", "max_pv_input_kw": 10.0}],
    )
    assert len(shown) == 1
    assert "23 kWp" in shown[0]


def test_form_is_silent_for_a_plausible_plant(monkeypatch):
    fields = {"label": "Dach Süd", "kwp": 7.14, "dc_loss_fraction": 0.1, "inverter_id": "wr"}
    shown = _form_warnings(
        monkeypatch, fields, stable_id="sued", stored=[_pv("sued", 7.14)], inverters=[{"id": "wr"}]
    )
    assert shown == []


def test_startup_check_reads_the_stored_components_file(tmp_path, monkeypatch, caplog):
    """The stored document says ``kwp``; the check must not need the normalized ``pv_kwp``."""
    import json

    path = tmp_path / "components.json"
    path.write_text(
        json.dumps(
            {
                "inverters": [
                    {
                        "id": "wr",
                        "label": "WR",
                        "type": "hybrid",
                        "ac_connection": "grid_tied",
                        "control": "full",
                        "efficiency": 0.97,
                        "max_pv_input_kw": 8.0,
                    }
                ],
                "batteries": [],
                "pv_systems": [
                    {"id": "sued", "label": "Süd", "kwp": 7140.0, "dc_loss_fraction": 0.1, "pv_tilt": 30, "pv_azimuth": 0, "inverter_id": "wr"}
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(sc, "resolve_components_json_path", lambda: str(path))
    with caplog.at_level(logging.WARNING, logger=sc.logger.name):
        sc.run_pv_power_plausibility_on_startup()
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 2
    assert "„Süd“: 7140 kWp" in warnings[0]
    assert "max. PV-Eingangsleistung (8 kW)" in warnings[1]
