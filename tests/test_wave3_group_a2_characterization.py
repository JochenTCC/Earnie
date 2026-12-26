"""Characterization tests for the wave-3 complexity splits of group A2 (ui helpers).

Written against the code before the split: they pin today's outputs, session-state writes
and Streamlit calls of the split functions (internal doc complexity-gate-15 § 3.4).
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from runtime_store.migration.types import Question


class _Rerun(Exception):
    """Stands in for Streamlit's rerun exception (stops the script run)."""


def _cm() -> MagicMock:
    """Context manager mock that does not swallow exceptions."""
    mock = MagicMock()
    mock.__exit__.return_value = False
    return mock


def _fake_st(*, pressed: tuple[str, ...] = (), session: dict | None = None) -> MagicMock:
    """MagicMock ``st``: ``button`` is True for keys in ``pressed``; ``rerun`` raises."""
    fake = MagicMock()
    fake.session_state = {} if session is None else session
    fake.button.side_effect = lambda *args, **kwargs: kwargs.get("key") in pressed
    fake.rerun.side_effect = _Rerun
    fake.spinner.return_value = _cm()
    fake.columns.side_effect = lambda spec, **_: [
        _cm() for _ in range(spec if isinstance(spec, int) else len(spec))
    ]
    return fake


def _top_calls(fake: MagicMock) -> list[tuple]:
    """(name, args) of direct ``st.<name>(...)`` calls in order."""
    return [
        (name, args)
        for name, args, _kwargs in fake.mock_calls
        if name and "." not in name and not name.startswith("__")
    ]


def _hc_key(scope: str, base: str) -> str:
    """Scoped consumer widget key (``hc_*`` keys carry the widget generation)."""
    from ui.house_config_profile_session import _scoped_key

    return _scoped_key(scope, base)


def _names(fake: MagicMock) -> list[str]:
    return [name for name, _ in _top_calls(fake)]


# --- ui.planning_battery_state -------------------------------------------------------


def test_battery_seed_invalid_control_and_regulates_fall_back_singular_attached_id():
    from ui.planning_battery_state import _battery_seed_from_existing

    seed = _battery_seed_from_existing(
        {
            "control": "bogus",
            "regulates_on": "x",
            "attached_consumer_id": " ev1 ",
            "battery_max_charge_power_kw": 3.0,
            "battery_max_discharge_power_kw": 2.0,
            "battery_wear": {"enabled": True, "replacement_cost_euro": 900},
        }
    )
    assert list(seed.items()) == [
        ("label", "5 kWh Speicher"),
        ("capacity", 5.0),
        ("max_charge", 3.0),
        ("max_discharge", 2.0),
        ("efficiency", 0.97),
        ("min_soc", 10.0),
        ("max_soc", 100.0),
        ("threshold_percent", 5.0),
        ("standby_power", 0.0),
        ("idle_drain", 0.0),
        ("control", "full"),
        ("regulates_on", "grid"),
        ("bat_type", "house"),
        ("backing", "virtual"),
        ("role", "single_use"),
        ("attached_ids", ["ev1"]),
        ("limits_from_live", False),
        ("inverter_id", ""),
        ("wear_enabled", True),
        ("wear_replacement_cost", 900.0),
        ("wear_expected_cycles", 6000.0),
        ("wear_cycle_fraction", 0.5),
    ]


def test_battery_seed_normalizes_valid_values_and_prefers_attached_list():
    from ui.planning_battery_state import _battery_seed_from_existing

    seed = _battery_seed_from_existing(
        {
            "control": " FULL ",
            "regulates_on": "None",
            "attached_consumer_ids": ["a", " ", None, "b "],
            "attached_consumer_id": "z",
            "type": "powerstation",
            "backing": "Physical",
            "role": "standby_backup",
            "battery_max_power_kw": 1.5,
        }
    )
    assert seed["control"] == "full"
    assert seed["regulates_on"] == "none"
    assert seed["attached_ids"] == ["a", "b"]
    assert (seed["bat_type"], seed["backing"], seed["role"]) == (
        "powerstation",
        "physical",
        "standby_backup",
    )
    assert (seed["max_charge"], seed["max_discharge"]) == (1.5, 1.5)
    assert seed["wear_enabled"] is False


def test_battery_seed_read_only_control_kept_and_empty_attached():
    from ui.planning_battery_state import _battery_seed_from_existing

    seed = _battery_seed_from_existing(
        {"control": "read_only", "battery_max_power_kw": 1.0, "attached_consumer_ids": []}
    )
    assert seed["control"] == "read_only"
    assert seed["regulates_on"] == "grid"
    assert seed["attached_ids"] == []


def test_new_battery_template_clones_source_and_pairs_charge_only_power(monkeypatch):
    import ui.planning_battery_state as mod

    monkeypatch.setattr(mod, "default_inverter_id_for_new_house", lambda: "wr_default")
    bats = [
        {
            "id": "b1",
            "label": "Haus",
            "type": "powerstation",
            "battery_capacity_kwh": 7,
            "battery_max_charge_power_kw": 3.0,
            "battery_max_discharge_power_kw": 0.0,
            "control": "",
            "regulates_on": " NONE ",
            "inverter_id": "inv_x",
            "battery_wear": {"enabled": True},
            "ehal_bindings": {"x": 1},
        },
        {"id": "b2", "battery_max_power_kw": 2.0},
    ]
    assert list(mod.new_battery_template(bats, source_id="b1").items()) == [
        ("label", "Haus copy"),
        ("battery_capacity_kwh", 7.0),
        ("battery_max_charge_power_kw", 3.0),
        ("battery_max_discharge_power_kw", 3.0),
        ("battery_efficiency", 0.97),
        ("battery_min_soc", 10.0),
        ("battery_max_soc", 100.0),
        ("threshold_power", 0.05),
        ("standby_power_kw", 0.0),
        ("idle_drain_kw", 0.0),
        ("control", "full"),
        ("regulates_on", "none"),
        ("limits_from_live", False),
        ("inverter_id", "inv_x"),
        ("ehal_bindings", {}),
        ("battery_wear", {"enabled": True}),
    ]
    live = mod.new_battery_template(bats, source_id="zz", live_battery_id=" b2 ")
    assert live["label"] == "b2 copy"
    assert live["inverter_id"] == "wr_default"
    assert live["regulates_on"] == "grid"
    assert live["battery_wear"] == {}
    assert mod.new_battery_template(bats, source_id="zz") == {}
    assert mod.new_battery_template(["x", {"id": " "}], source_id="") == {}


# --- ui.planning_inverter_form._seed_inv_widget_state --------------------------------


def _seed_inv(monkeypatch, scope: str, existing: dict) -> dict:
    import ui.planning_inverter_form as mod

    session: dict = {}
    monkeypatch.setattr(mod, "st", SimpleNamespace(session_state=session))
    monkeypatch.setattr(mod, "list_inverters", lambda: [{"id": "a", "label": "Haupt-Wechselrichter"}])
    mod._seed_inv_widget_state(scope, existing)
    return session


def test_seed_inv_new_uses_defaults_and_unique_label(monkeypatch):
    import ui.planning_inverter_form as mod

    session = _seed_inv(monkeypatch, "__new__", {})
    assert list(session.items()) == [
        ("__new____planning_inv_label", "Haupt-Wechselrichter 2"),
        (mod._SESSION_PROVISIONAL_LABEL_KEY, "Haupt-Wechselrichter 2"),
        ("__new____planning_inv_type", mod._TYPE_LABELS_DE["hybrid"]),
        ("__new____planning_inv_ac", mod._AC_LABELS_DE["grid_tied"]),
        ("__new____planning_inv_control", mod._INV_CONTROL_LABELS_DE["full"]),
        ("__new____planning_inv_efficiency", 0.97),
        ("__new____planning_inv_max_ac", 0.0),
        ("__new____planning_inv_max_pv", 0.0),
        ("__new____planning_inv_max_charge", 0.0),
    ]


def test_seed_inv_unlocked_existing_falls_back_on_invalid_values(monkeypatch):
    import ui.planning_inverter_form as mod

    session = _seed_inv(
        monkeypatch,
        "wr1",
        {
            "id": "wr1",
            "label": "WR",
            "type": "BOGUS",
            "ac_connection": "Island",
            "control": "nope",
            "max_ac_power_kw": "5",
            "max_pv_input_kw": "",
            "efficiency": "",
            "id_locked": False,
            "id_provisional_label": " Prov ",
        },
    )
    assert list(session.items()) == [
        ("wr1__planning_inv_label", "WR"),
        (mod._SESSION_PROVISIONAL_LABEL_KEY, "Prov"),
        ("wr1__planning_inv_type", mod._TYPE_LABELS_DE["hybrid"]),
        ("wr1__planning_inv_ac", mod._AC_LABELS_DE["island"]),
        ("wr1__planning_inv_control", mod._INV_CONTROL_LABELS_DE["full"]),
        ("wr1__planning_inv_efficiency", 0.97),
        ("wr1__planning_inv_max_ac", 5.0),
        ("wr1__planning_inv_max_pv", 0.0),
        ("wr1__planning_inv_max_charge", 0.0),
    ]


def test_seed_inv_locked_existing_keeps_valid_values_without_provisional(monkeypatch):
    import ui.planning_inverter_form as mod

    session = _seed_inv(
        monkeypatch,
        "wr2",
        {
            "id": "wr2",
            "label": "WR2",
            "type": "pv_string",
            "ac_connection": "weird",
            "control": "limits_only",
            "max_ac_charge_kw": 3,
            "max_pv_input_kw": 8,
            "efficiency": 0.9,
        },
    )
    assert mod._SESSION_PROVISIONAL_LABEL_KEY not in session
    assert session["wr2__planning_inv_type"] == mod._TYPE_LABELS_DE["pv_string"]
    assert session["wr2__planning_inv_ac"] == mod._AC_LABELS_DE["grid_tied"]
    assert session["wr2__planning_inv_control"] == mod._INV_CONTROL_LABELS_DE["limits_only"]
    assert session["wr2__planning_inv_efficiency"] == 0.9
    assert session["wr2__planning_inv_max_pv"] == 8.0
    assert session["wr2__planning_inv_max_charge"] == 3.0


def test_seed_inv_unlocked_existing_without_provisional_uses_label(monkeypatch):
    import ui.planning_inverter_form as mod

    session = _seed_inv(monkeypatch, "wr3", {"id": "wr3", "label": " L ", "id_locked": False})
    assert session[mod._SESSION_PROVISIONAL_LABEL_KEY] == "L"


# --- ui.planning_pv_form._seed_pv_widget_state ---------------------------------------


def _seed_pv(monkeypatch, scope, existing, profiles, default_profile) -> dict:
    import ui.planning_pv_form as mod

    session: dict = {}
    monkeypatch.setattr(mod, "st", SimpleNamespace(session_state=session))
    monkeypatch.setattr(mod, "list_pv_systems", lambda: [{"id": "x", "label": "Dach Süd"}])
    monkeypatch.setattr(mod, "_default_pv_inverter_id", lambda: "inv_default")
    mod._seed_pv_widget_state(
        scope, existing, profiles=profiles, default_profile=default_profile
    )
    return session


def test_seed_pv_new_without_profiles(monkeypatch):
    import ui.planning_pv_form as mod

    session = _seed_pv(monkeypatch, "__new__", {}, {}, {"default_pv_tilt": 25})
    assert list(session.items()) == [
        ("__new____planning_pv_label", "Dach Süd 2"),
        (mod._SESSION_PROVISIONAL_LABEL_KEY, "Dach Süd 2"),
        ("__new____planning_pv_kwp", 10.0),
        ("__new____planning_pv_tilt", 25.0),
        ("__new____planning_pv_azimuth", 0.0),
        ("__new____planning_pv_inverter_id", "inv_default"),
        ("__new____planning_pv_dc_loss_percent", 10.0),
    ]


@pytest.mark.parametrize(
    ("default_profile", "expected"),
    [({"id": "zz"}, "p1"), ({"id": "p2"}, "p2"), ({}, "p1")],
)
def test_seed_pv_new_with_profiles_picks_default_profile(monkeypatch, default_profile, expected):
    profiles = {"p2": {"id": "p2"}, "p1": {"id": "p1"}}
    session = _seed_pv(monkeypatch, "__new__", {}, profiles, default_profile)
    assert list(session)[0] == "__new____planning_pv_defaults_profile"
    assert session["__new____planning_pv_defaults_profile"] == expected


def test_seed_pv_existing_unlocked_and_locked(monkeypatch):
    import ui.planning_pv_form as mod

    session = _seed_pv(
        monkeypatch,
        "pv1",
        {"id": "pv1", "label": "Ost", "kwp": 5, "dc_loss_fraction": 0.1, "tilt": 30, "pv_azimuth": -90, "inverter_id": " ", "id_locked": False},
        {"p": {}},
        {"default_pv_azimuth": 10},
    )
    assert list(session.items()) == [
        ("pv1__planning_pv_label", "Ost"),
        (mod._SESSION_PROVISIONAL_LABEL_KEY, "Ost"),
        ("pv1__planning_pv_kwp", 5.0),
        ("pv1__planning_pv_tilt", 30.0),
        ("pv1__planning_pv_azimuth", -90.0),
        ("pv1__planning_pv_inverter_id", "inv_default"),
        ("pv1__planning_pv_dc_loss_percent", 10.0),
    ]
    session = _seed_pv(
        monkeypatch,
        "pv2",
        {"id": "pv2", "label": "W", "pv_kwp": 3, "dc_loss_fraction": 0.1, "inverter_id": "inv9", "azimuth": 45},
        {},
        {"default_pv_tilt": 12},
    )
    assert list(session.items()) == [
        ("pv2__planning_pv_label", "W"),
        ("pv2__planning_pv_kwp", 3.0),
        ("pv2__planning_pv_tilt", 12.0),
        ("pv2__planning_pv_azimuth", 45.0),
        ("pv2__planning_pv_inverter_id", "inv9"),
        ("pv2__planning_pv_dc_loss_percent", 10.0),
    ]


# --- ui.scenario_form_refs.drop_missing_refs -----------------------------------------


def test_drop_missing_refs_characterization():
    from ui.scenario_form_refs import drop_missing_refs

    out = drop_missing_refs(
        {
            "battery_id": " b1 ",
            "house_profile_id": "p1",
            "import_tariff_id": "t1",
            "pv_system_ids": ["x", " y "],
            "export_tariff_id": "e",
        },
        {
            "battery_ids": ["b1"],
            "house_profile_id": ["p1"],
            "import_tariff_id": ["nope"],
            "pv_system_ids": ["x"],
        },
    )
    assert list(out.items()) == [
        ("import_tariff_id", "t1"),
        ("pv_system_ids", [" y "]),
        ("export_tariff_id", "e"),
    ]
    assert drop_missing_refs({"battery_id": "", "pv_system_ids": ["x"]}, {"pv_system_ids": ["x"]}) == {
        "battery_ids": []
    }
    assert drop_missing_refs(None, {}) == {}
    assert drop_missing_refs({"battery_id": "a", "battery_ids": ["c"]}, {}) == {
        "battery_id": "a",
        "battery_ids": ["c"],
    }
    assert drop_missing_refs({"battery_ids": ["a", "b"]}, {"battery_ids": ["a"], "pv_system_ids": ["q"]}) == {
        "battery_ids": ["b"]
    }


# --- ui.setup_readiness.standby_backup_readiness_messages ----------------------------


def test_standby_backup_messages_characterization():
    from ui.setup_readiness import standby_backup_readiness_messages

    messages = standby_backup_readiness_messages(
        {
            "batteries": [
                {"id": "ps", "type": "powerstation", "role": "standby_backup", "backing": "physical", "ehal_bindings": "bad"},
                {"id": "ps2", "type": "powerstation", "role": "standby_backup", "backing": "virtual"},
                {"type": "powerstation", "role": "standby_backup", "backing": "physical"},
                "x",
                {"id": "h", "type": "house", "role": "standby_backup"},
                {"id": "ps3", "type": "powerstation", "role": "single_use"},
            ]
        }
    )
    assert messages == [
        "Powerstation „ps“ (Standby-Backup): Mapping für `ess.ps.set_ess_source_select` / "
        "Quellenwahl fehlt — Funktion nicht verfügbar.",
        "Powerstation „ps2“: Standby-Backup ist nur mit Backing „Physisch“ aktiv "
        "(virtuell wird übersprungen).",
        "Powerstation „?“ (Standby-Backup): Mapping für `ess.?.set_ess_source_select` / "
        "Quellenwahl fehlt — Funktion nicht verfügbar.",
    ]


# --- ui.house_config_profile_save ----------------------------------------------------


def test_merge_passthrough_consumer_fields_characterization():
    from ui.house_config_profile_save import _merge_passthrough_consumer_fields as merge

    out = merge(
        {
            "min_on_quarterhours": 4,
            "thermal_control": {"a": 1},
            "loxone_inputs": [1],
            "charging_schedule": {"loxone": {"x": 1}, "milp": {"y": 2}},
        },
        {"type": "thermal_annual", "loxone_inputs": [2]},
    )
    assert list(out.items()) == [
        ("type", "thermal_annual"),
        ("loxone_inputs", [2]),
        ("thermal_control", {"a": 1}),
        ("charging_schedule", {"loxone": {"x": 1}, "milp": {"y": 2}}),
    ]
    assert list(
        merge(
            {"min_on_quarterhours": 4, "charging_schedule": {"loxone": {"x": 1}, "milp": {}}},
            {"type": "ev", "charging_schedule": {"loxone": {"k": 0}}},
        ).items()
    ) == [("type", "ev"), ("charging_schedule", {"loxone": {"k": 0}}), ("min_on_quarterhours", 4)]
    assert merge(
        {"charging_schedule": {"loxone": "bad", "milp": {"m": 1}}},
        {"charging_schedule": {"milp": {"q": 1}}},
    ) == {"charging_schedule": {"milp": {"q": 1}}}
    assert merge({"charging_schedule": "bad"}, {"a": 1}) == {"a": 1}
    edited_sched = {"loxone": {"k": 0}}
    out = merge({"charging_schedule": {"milp": {"m": 1}}}, {"charging_schedule": edited_sched})
    assert out["charging_schedule"] == {"loxone": {"k": 0}, "milp": {"m": 1}}
    assert edited_sched == {"loxone": {"k": 0}}


def _profile_save_env(monkeypatch, *, persisted_known: bool = True, first_write: bool = True):
    import ui.auto_persist as ap
    import ui.house_config_historical_csv as hist
    import ui.house_config_profile_save as mod

    calls: dict = {"auto_persist": [], "seed": []}
    session: dict = {}
    fake = _fake_st(session=session)
    monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(hist, "historical_csv_save_fields", lambda scope, existing: {"h": 1})
    monkeypatch.setattr(mod, "_resolve_profile_id", lambda **kw: "pid")
    monkeypatch.setattr(mod, "_house_profile_payload", lambda **kw: {"payload": kw["label"]})
    monkeypatch.setattr(mod, "payload_fingerprint", lambda payload: repr(payload))
    monkeypatch.setattr(mod, "_first_render_write_pending", lambda payload, pid: first_write)
    monkeypatch.setattr(mod, "_label_changed", lambda label, existing: label != existing.get("label"))

    def _auto_persist(**kwargs):
        calls["auto_persist"].append(kwargs)
        return True

    monkeypatch.setattr(ap, "auto_persist", _auto_persist)
    monkeypatch.setattr(ap, "persisted_state_known", lambda key: persisted_known)
    monkeypatch.setattr(ap, "seed_persisted", lambda key, payload: calls["seed"].append((key, payload)))
    return mod, fake, calls


def _profile_save_kwargs(**overrides) -> dict:
    kwargs = dict(
        session_scope="s",
        is_new=False,
        stable_profile_id="pid",
        label="Haus",
        profile_ids=["pid"],
        annual_kwh=3000.0,
        location={"latitude": 47.0, "netznutzung": {"area_id": "AT-1"}},
        resolved=[],
        existing={"label": "Haus"},
        preview_id="pid",
        heating={},
    )
    kwargs.update(overrides)
    return kwargs


@pytest.mark.parametrize(
    "overrides",
    [
        {"label": " "},
        {"location": {"latitude": None, "netznutzung": {"area_id": "AT-1"}}},
        {"held": True},
        {"location": {"latitude": 47.0}},
        {"location": {"latitude": 47.0, "netznutzung": {"area_id": ""}}},
        {"location": {"latitude": 47.0, "netznutzung": {"area_id": "__own__"}}},
    ],
)
def test_render_house_profile_save_returns_early(monkeypatch, overrides):
    mod, fake, calls = _profile_save_env(monkeypatch)
    mod._render_house_profile_save(**_profile_save_kwargs(**overrides))
    assert calls == {"auto_persist": [], "seed": []}
    assert fake.session_state == {}


def test_render_house_profile_save_own_area_with_price_saves(monkeypatch):
    from house_config.own_grid_fee import OWN_AREA, OWN_BASE_KEY

    mod, fake, calls = _profile_save_env(monkeypatch)
    location = {"latitude": 47.0, "netznutzung": {"area_id": OWN_AREA, OWN_BASE_KEY: 0.1}}
    mod._render_house_profile_save(**_profile_save_kwargs(location=location))
    assert len(calls["auto_persist"]) == 1
    call = calls["auto_persist"][0]
    assert call["state_key"] == "house_profile::s::pid"
    assert call["payload"] == {"payload": "Haus"}
    assert call["success_caption"] == "Gespeichert"
    assert call["rerun_follows"] is False


def test_render_house_profile_save_new_waits_for_change_then_saves(monkeypatch):
    mod, fake, calls = _profile_save_env(monkeypatch)
    mod._render_house_profile_save(**_profile_save_kwargs(is_new=True))
    assert calls["auto_persist"] == []
    assert list(fake.session_state) == [mod._NEW_PROFILE_BASELINE_PREFIX + "s"]
    fake.session_state[mod._NEW_PROFILE_BASELINE_PREFIX + "s"] = "other"
    with pytest.raises(_Rerun):
        mod._render_house_profile_save(**_profile_save_kwargs(is_new=True, label="Neu"))
    assert calls["auto_persist"][0]["rerun_follows"] is True


def test_render_house_profile_save_unknown_state_seeds_or_reformats(monkeypatch):
    mod, fake, calls = _profile_save_env(monkeypatch, persisted_known=False, first_write=False)
    mod._render_house_profile_save(**_profile_save_kwargs())
    assert calls["seed"] == [("house_profile::s::pid", {"payload": "Haus"})]
    assert calls["auto_persist"] == []

    mod, fake, calls = _profile_save_env(monkeypatch, persisted_known=False, first_write=True)
    mod._render_house_profile_save(**_profile_save_kwargs())
    assert calls["auto_persist"][0]["success_caption"] == (
        "Gespeichert – Datei auf das aktuelle Format gebracht"
    )


# --- ui.house_config_profile_consumers._render_consumer_form_body ---------------------


def _consumer_body(monkeypatch, consumer: dict, *, c_type: str, gain_shown: bool = True):
    import ui.house_config_profile_consumers as mod

    fake = _fake_st()
    monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(mod, "_seed_ev_defaults_on_type_switch", lambda c, i, session_scope: c)
    monkeypatch.setattr(
        mod,
        "_render_consumer_identity_fields",
        lambda c, i, session_scope: (c_type, "Lbl", 2.5),
    )
    seen: dict = {}

    def _dispatch(c, i, t, nominal, *, session_scope, location):
        seen["location"] = location
        return {"dispatch": t}

    monkeypatch.setattr(mod, "_dispatch_consumer_type_fields", _dispatch)
    monkeypatch.setattr(mod, "_render_points_fields", lambda c, i, t, session_scope: {"points": 1})

    def _csv(c, i, *, session_scope, nominal_power_kw):
        seen["nominal_power_kw"] = nominal_power_kw
        return {"csv": 1}

    monkeypatch.setattr(mod, "_render_consumer_profile_csv_fields", _csv)
    monkeypatch.setattr(mod, "_form_power_kw", lambda item: 7.0)
    monkeypatch.setattr(mod, "labeled_checkbox", lambda label, value, key, help: ("cb", value, key))
    monkeypatch.setattr(
        mod, "_render_internal_gain_factor", lambda c, t, i, session_scope: 0.8
    )
    item = mod._render_consumer_form_body(
        consumer,
        3,
        internal_gain_shown=gain_shown,
        latitude=47.0,
        longitude=11.0,
        session_scope="sc",
        horizon_fields=None,
    )
    return item, fake, seen


def test_consumer_form_body_new_consumer_seeds_provisional_label(monkeypatch):
    from house_config.entity_id_lock import ID_PROVISIONAL_LABEL_KEY
    from house_config.house_gains import INTERNAL_GAIN_FACTOR_KEY

    consumer = {"label": " Pumpe ", "absent_mode_enabled": True}
    item, fake, seen = _consumer_body(monkeypatch, consumer, c_type="generic")
    assert consumer[ID_PROVISIONAL_LABEL_KEY] == "Pumpe"
    assert list(item.items()) == [
        ("label", "Lbl"),
        ("type", "generic"),
        ("nominal_power_kw", 2.5),
        ("absent_mode_enabled", ("cb", True, _hc_key("sc", "hc_absent_opt_in_3"))),
        (ID_PROVISIONAL_LABEL_KEY, "Pumpe"),
        ("dispatch", "generic"),
        ("points", 1),
        ("csv", 1),
        (INTERNAL_GAIN_FACTOR_KEY, 0.8),
    ]
    assert _top_calls(fake) == [("markdown", ("**Betrieb**",))]
    assert seen["nominal_power_kw"] == 7.0
    assert seen["location"]["latitude"] == 47.0
    assert "default_pv_tilt" not in seen["location"]

    # Without heating and cooling the gain is not an input: the type's default passes.
    item, fake, _ = _consumer_body(
        monkeypatch, {"label": "Pumpe"}, c_type="generic", gain_shown=False
    )
    assert item[INTERNAL_GAIN_FACTOR_KEY] == 0.8
    assert _top_calls(fake) == [("markdown", ("**Betrieb**",))]


def test_consumer_form_body_locked_thermal_annual_and_ev(monkeypatch):
    from house_config.entity_id_lock import ID_PROVISIONAL_LABEL_KEY
    from house_config.profiles_consumers import NOMINAL_POWER_DEFAULT_KEY

    consumer = {
        "id": "wp",
        "label": "WP",
        ID_PROVISIONAL_LABEL_KEY: "Prov",
        NOMINAL_POWER_DEFAULT_KEY: 2.8,
    }
    item, fake, _ = _consumer_body(monkeypatch, consumer, c_type="thermal_annual")
    assert list(item.items()) == [
        ("label", "Lbl"),
        ("type", "thermal_annual"),
        ("nominal_power_kw", 2.5),
        (NOMINAL_POWER_DEFAULT_KEY, 2.8),
        ("dispatch", "thermal_annual"),
        ("points", 1),
        ("csv", 1),
    ]
    assert _top_calls(fake) == []

    consumer = {"id": "car", "label": "", "id_locked": False}
    item, _, _ = _consumer_body(monkeypatch, consumer, c_type="ev")
    assert ID_PROVISIONAL_LABEL_KEY not in consumer
    assert "nominal_power_kw" not in item
    assert list(item)[:3] == ["label", "type", "absent_mode_enabled"]

    consumer = {"id": "car", "label": "Auto", "id_locked": False, ID_PROVISIONAL_LABEL_KEY: " P "}
    item, _, _ = _consumer_body(monkeypatch, consumer, c_type="ev")
    assert consumer[ID_PROVISIONAL_LABEL_KEY] == " P "
    assert item[ID_PROVISIONAL_LABEL_KEY] == "P"


# --- ui.house_config_profile_csv._render_digital_csv_scale_prompt ---------------------


def _csv_prompt(monkeypatch, *, decision=None, looks=True, detect_error=False,
                normalize_error=False, pressed=(), nominal=2.0):
    import config
    import house_config.consumption_csv as cc
    import ui.house_config_profile_csv as mod

    events: list = []
    session: dict = {}
    fake = _fake_st(pressed=tuple(_hc_key("sc", f"hc_digital_{p}_1") for p in pressed), session=session)
    monkeypatch.setattr(mod, "st", fake)
    decision_key = mod._digital_csv_decision_key("sc", 1, "/p.csv")
    if decision is not None:
        session[decision_key] = decision
    monkeypatch.setattr(config, "get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr(mod, "_raw_upload_of", lambda path: "")

    def _looks(path, timezone_name):
        events.append(("looks", path, timezone_name))
        if detect_error:
            raise ValueError("kaputt")
        return looks

    monkeypatch.setattr(cc, "profile_csv_looks_digital", _looks)
    monkeypatch.setattr(mod, "_drop_raw_upload", lambda path: events.append(("drop", path)))

    def _ensure(path, digital_scale_kw=None):
        events.append(("ensure", path, digital_scale_kw))
        if normalize_error:
            raise OSError("weg")

    monkeypatch.setattr(mod, "_ensure_consumer_csv_normalized", _ensure)
    raised = False
    try:
        mod._render_digital_csv_scale_prompt(
            "/p.csv", index=1, session_scope="sc", nominal_power_kw=nominal
        )
    except _Rerun:
        raised = True
    return events, fake, session.get(decision_key), raised


def test_digital_csv_prompt_decided_yes_and_no(monkeypatch):
    events, fake, decision, raised = _csv_prompt(monkeypatch, decision="yes")
    assert (events, _top_calls(fake), decision, raised) == ([], [], "yes", False)
    events, fake, _, _ = _csv_prompt(monkeypatch, decision="no")
    assert events == [("ensure", "/p.csv", None)]
    assert _top_calls(fake) == []
    events, fake, _, _ = _csv_prompt(monkeypatch, decision="no", normalize_error=True)
    assert _top_calls(fake) == [("warning", ("CSV noch nicht normalisierbar: weg",))]


def test_digital_csv_prompt_detection_paths(monkeypatch):
    events, fake, _, _ = _csv_prompt(monkeypatch, detect_error=True)
    assert events == [("looks", "/p.csv", "Europe/Vienna")]
    assert _top_calls(fake) == [("warning", ("CSV noch nicht normalisierbar: kaputt",))]
    events, fake, _, _ = _csv_prompt(monkeypatch, looks=False)
    assert events[1:] == [("drop", "/p.csv"), ("ensure", "/p.csv", None)]
    assert _top_calls(fake) == []
    events, fake, _, _ = _csv_prompt(monkeypatch, looks=False, normalize_error=True)
    assert _top_calls(fake) == [("warning", ("CSV noch nicht normalisierbar: weg",))]


def test_digital_csv_prompt_digital_no_click(monkeypatch):
    events, fake, decision, raised = _csv_prompt(monkeypatch)
    assert _names(fake) == ["info", "columns", "button", "button"]
    assert _top_calls(fake)[0] == (
        "info",
        ("Digitales Ein/Aus-Signal (0/1) erkannt. Mit Nennleistung **2,000 kW** multiplizieren?",),
    )
    assert (decision, raised, events[1:]) == (None, False, [])


def test_digital_csv_prompt_yes_click(monkeypatch):
    events, fake, decision, raised = _csv_prompt(monkeypatch, pressed=("yes",))
    assert events[1:] == [("ensure", "/p.csv", 2.0)]
    assert (decision, raised) == ("yes", True)
    assert _names(fake) == ["info", "columns", "button", "success", "rerun"]
    assert _top_calls(fake)[3] == ("success", ("CSV mit 2,000 kW skaliert und gespeichert.",))

    events, fake, decision, raised = _csv_prompt(monkeypatch, pressed=("yes",), nominal=0.0)
    assert events[1:] == []
    assert _names(fake) == ["info", "columns", "button", "error", "button"]
    assert (decision, raised) == (None, False)

    events, fake, decision, raised = _csv_prompt(monkeypatch, pressed=("yes",), normalize_error=True)
    assert _top_calls(fake)[3] == ("error", ("Skalierung fehlgeschlagen: weg",))
    assert _names(fake)[4:] == ["button"]
    assert (decision, raised) == (None, False)


def test_digital_csv_prompt_no_click(monkeypatch):
    events, fake, decision, raised = _csv_prompt(monkeypatch, pressed=("no",))
    assert events[1:] == [("ensure", "/p.csv", None), ("drop", "/p.csv")]
    assert (decision, raised) == ("no", True)
    events, fake, decision, raised = _csv_prompt(monkeypatch, pressed=("no",), normalize_error=True)
    assert _top_calls(fake)[-1] == ("error", ("Normalisierung fehlgeschlagen: weg",))
    assert (decision, raised) == (None, False)


# --- ui.house_config_profile_ev._render_wallbox_choice --------------------------------


def _wallbox_choice(monkeypatch, *, wallboxes, consumer, session=None, picked="w1", pressed=False):
    import ui.house_config_profile_ev as mod
    import ui.house_config_wallbox_io as wio

    key = mod._wallbox_select_key(0, "sc")
    fake = _fake_st(
        pressed=(mod._scoped_key("sc", "hc_ev_new_wallbox_0"),) if pressed else (),
        session=dict(session or {}),
    )
    monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(wio, "wallboxes_map", lambda: wallboxes)
    seen: dict = {}

    def _select(label, **kwargs):
        seen["select"] = (label, kwargs["options"], kwargs["key"], fake.session_state.get(kwargs["key"]))
        seen["labels"] = [kwargs["format_func"](w) for w in kwargs["options"]]
        return picked

    monkeypatch.setattr(mod, "labeled_selectbox", _select)
    monkeypatch.setattr(
        mod, "_create_wallbox_for_ev", lambda c, select_key: seen.setdefault("create", (c, select_key))
    )
    result = mod._render_wallbox_choice(consumer, {"phases": 3}, 0, session_scope="sc")
    return result, fake, seen, key


def test_wallbox_choice_without_wallboxes(monkeypatch):
    result, fake, seen, key = _wallbox_choice(
        monkeypatch, wallboxes={}, consumer={}, session={"x": 1}, pressed=True
    )
    assert result == ""
    assert _top_calls(fake)[0] == (
        "warning",
        ("Noch keine Wallbox angelegt — das E-Auto wird erst mit einer Wallbox gespeichert.",),
    )
    assert seen["create"] == ({"phases": 3}, key)
    assert "select" not in seen


def test_wallbox_choice_pending_and_stale_values(monkeypatch):
    import ui.house_config_profile_ev as mod

    wallboxes = {"w1": {"label": "Garage"}, "w2": {"label": "Hof"}}
    # Pending applied first, then the unknown id is dropped again.

    key = mod._wallbox_select_key(0, "sc")
    result, fake, seen, _ = _wallbox_choice(
        monkeypatch,
        wallboxes=wallboxes,
        consumer={"wallbox_assignment": {"wallbox_id": "w2"}},
        session={f"{key}__pending": "gone"},
        picked="w2",
    )
    assert result == "w2"
    assert seen["select"][3] == "w2"
    assert seen["labels"] == ["Garage", "Hof"]
    assert "warning" not in _names(fake)

    result, fake, seen, _ = _wallbox_choice(
        monkeypatch,
        wallboxes=wallboxes,
        consumer={},
        session={f"{key}__pending": "w1"},
        picked="w1",
    )
    assert seen["select"][3] == "w1"
    assert fake.session_state == {key: "w1"}


def test_wallbox_choice_warns_without_valid_choice(monkeypatch):
    import ui.house_config_profile_ev as mod

    wallboxes = {"w1": {"label": "Garage"}}
    key = mod._wallbox_select_key(0, "sc")
    result, fake, seen, _ = _wallbox_choice(
        monkeypatch,
        wallboxes=wallboxes,
        consumer={"wallbox_assignment": {"wallbox_id": "old"}},
        session={key: "old"},
        picked=None,
    )
    assert result == ""
    assert _top_calls(fake)[0] == (
        "warning",
        (
            "Die gespeicherte Wallbox `old` gibt es nicht mehr. "
            "Wallbox wählen — bis dahin wird das Hausprofil nicht gespeichert.",
        ),
    )
    result, fake, seen, _ = _wallbox_choice(
        monkeypatch, wallboxes=wallboxes, consumer={}, session={key: None}, picked=None
    )
    assert _top_calls(fake)[0] == (
        "warning",
        ("Wallbox wählen — bis dahin wird das Hausprofil nicht gespeichert.",),
    )


# --- ui.house_config_profile_generic._render_manual_powerstation_id -------------------


def _powerstation_id(monkeypatch, *, batteries, consumer, selected):
    import ui.house_config_io as io
    import ui.house_config_profile_generic as mod

    fake = _fake_st()
    monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(io, "list_batteries", lambda: batteries)
    seen: dict = {}

    def _select(label, **kwargs):
        seen["options"] = kwargs["options"]
        seen["index"] = kwargs["index"]
        seen["labels"] = [kwargs["format_func"](v) for v in kwargs["options"]] + [
            kwargs["format_func"]("zz"),
            kwargs["format_func"](None),
        ]
        return selected

    monkeypatch.setattr(mod, "labeled_selectbox", _select)
    result = mod._render_manual_powerstation_id(consumer, 2, session_scope="sc")
    return result, fake, seen


def test_manual_powerstation_id_characterization(monkeypatch):
    batteries = [
        {"id": "ps1", "label": "Ecoflow", "type": "powerstation", "backing": " Virtual "},
        {"id": "ps2", "type": "powerstation", "backing": "physical"},
        {"id": "h1", "type": "house"},
        {"id": "h2"},
    ]
    consumer = {"appliance_recommendation": {"powerstation_id": " gone "}}
    result, fake, seen = _powerstation_id(
        monkeypatch, batteries=batteries, consumer=consumer, selected="ps1"
    )
    assert result == "ps1"
    assert seen["options"] == ["", "ps1", "ps2", "gone"]
    assert seen["index"] == 3
    assert seen["labels"] == [
        "— Powerstation wählen —",
        "Ecoflow (ps1)",
        "ps2 (ps2)",
        "gone (fehlt in components.json)",
        "zz",
        "—",
    ]
    assert _names(fake) == ["caption"]

    result, fake, seen = _powerstation_id(
        monkeypatch, batteries=batteries, consumer={}, selected="ps2"
    )
    assert (result, seen["index"], _names(fake)) == ("ps2", 0, [])
    result, fake, _ = _powerstation_id(monkeypatch, batteries=batteries, consumer={}, selected=None)
    assert result == ""
    assert _top_calls(fake) == [("error", ("Modus Energiereserve erfordert eine Powerstation.",))]
    result, fake, _ = _powerstation_id(monkeypatch, batteries=batteries, consumer={}, selected="nope")
    assert (result, _names(fake)) == ("nope", [])
    result, fake, _ = _powerstation_id(monkeypatch, batteries=[], consumer={}, selected="")
    assert _names(fake) == ["warning"]


# --- ui.house_config_profile_thermal_annual._render_heat_source_fields ----------------


def _heat_source(monkeypatch, thermal: dict, *, selects: list, checks: dict, numbers: dict):
    import ui.house_config_profile_thermal_annual as mod

    fake = _fake_st()
    monkeypatch.setattr(mod, "st", fake)
    seen: list = []
    select_values = list(selects)

    def _select(label, **kwargs):
        seen.append(("select", label, kwargs["index"], kwargs["key"]))
        return select_values.pop(0)

    def _check(label, **kwargs):
        seen.append(("check", label, kwargs["value"], kwargs["key"]))
        return checks.get(kwargs["key"], False)

    def _number(label, **kwargs):
        seen.append(("number", label, kwargs["value"], kwargs["key"]))
        return numbers[kwargs["key"]]

    monkeypatch.setattr(mod, "labeled_selectbox", _select)
    monkeypatch.setattr(mod, "labeled_checkbox", _check)
    monkeypatch.setattr(mod, "labeled_number_input", _number)
    result = mod._render_heat_source_fields(thermal, 0, session_scope="sc")
    return result, fake, seen


def test_heat_source_heat_pump_with_cop_points_and_own_efficiency(monkeypatch):
    thermal = {
        "heat_source": {
            "type": "heat_pump",
            "heat_pump_type": "erde",
            "efficiency": 4.2,
            "cop_points": [{"t": 0, "cop": 3}],
        }
    }
    result, fake, seen = _heat_source(
        monkeypatch,
        thermal,
        selects=["heat_pump", "erde"],
        checks={_hc_key("sc", "hc_heat_eff_use_0_heat_pump"): True},
        numbers={_hc_key("sc", "hc_heat_eff_0_heat_pump"): 4.5},
    )
    assert list(result.items()) == [
        ("type", "heat_pump"),
        ("heat_pump_type", "erde"),
        ("cop_points", [{"t": 0, "cop": 3}]),
        ("efficiency", 4.5),
    ]
    assert seen[2][0] == "check" and seen[2][2] is True
    assert seen[3] == ("number", "JAZ", 4.2, _hc_key("sc", "hc_heat_eff_0_heat_pump"))
    assert _names(fake) == ["caption"]


def test_heat_source_fuel_switch_with_own_price(monkeypatch):
    from house_config.heat_source import fuel_price_in_unit

    thermal = {"heat_source": {"type": "heat_pump", "efficiency": 4.2, "fuel_price": 9.0}}
    result, fake, seen = _heat_source(
        monkeypatch,
        thermal,
        selects=["gas"],
        checks={_hc_key("sc", "hc_heat_eff_use_0_gas"): True, _hc_key("sc", "hc_fuel_price_use_0_gas"): True},
        numbers={_hc_key("sc", "hc_heat_eff_0_gas"): 0.9, _hc_key("sc", "hc_fuel_price_0_gas"): 12.5},
    )
    assert list(result.items()) == [("type", "gas"), ("efficiency", 0.9), ("fuel_price", 12.5)]
    # A source switch starts from the defaults, not from the old type's values.
    assert seen[1][2] is False
    assert seen[3][0] == "check" and seen[3][2] is False
    assert seen[4] == (
        "number",
        seen[4][1],
        float(fuel_price_in_unit({"type": "gas"})),
        _hc_key("sc", "hc_fuel_price_0_gas"),
    )
    assert _names(fake) == []


def test_heat_source_fuel_kept_values_without_own_price(monkeypatch):
    thermal = {"heat_source": {"type": "gas", "fuel_price": 9.0}}
    result, fake, seen = _heat_source(
        monkeypatch,
        thermal,
        selects=["gas"],
        checks={_hc_key("sc", "hc_fuel_price_use_0_gas"): False},
        numbers={},
    )
    assert result == {"type": "gas"}
    assert [s[0] for s in seen] == ["select", "check", "check"]
    assert seen[2][2] is True
    result, _, seen = _heat_source(
        monkeypatch,
        {"heat_source": {"type": "gas", "fuel_price": 9.0}},
        selects=["gas"],
        checks={_hc_key("sc", "hc_fuel_price_use_0_gas"): True},
        numbers={_hc_key("sc", "hc_fuel_price_0_gas"): 9.0},
    )
    assert seen[-1][2] == 9.0
    assert result == {"type": "gas", "fuel_price": 9.0}


# --- ui.pages.page_config_migration --------------------------------------------------


def test_render_questions_characterization(monkeypatch):
    import ui.pages.page_config_migration as mod

    fake = _fake_st()
    fake.checkbox.return_value = True
    fake.selectbox.return_value = "b"
    fake.text_input.return_value = "txt"
    monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(mod, "_render_number_question", lambda q, label, key: (label, key))
    questions = (
        Question(id="q1", step_id="s", prompt_de="Bool?", kind="bool", required=True),
        Question(id="q2", step_id="s", prompt_de="Wahl?", kind="choice", required=True, choices=("a", "b")),
        Question(id="q3", step_id="s", prompt_de="Leer?", kind="choice", required=False),
        Question(id="q4", step_id="s", prompt_de="Text?", kind="str", required=False),
        Question(id="q5", step_id="s", prompt_de="Zahl?", kind="number", required=False),
        Question(id="q6", step_id="s", prompt_de="Was?", kind="date", required=True),
        Question(id="q7", step_id="s", prompt_de="Opt?", kind="choice", required=False, choices=("x",)),
    )
    answers = mod._render_questions(questions)
    assert list(answers.items()) == [
        ("q1", True),
        ("q2", "b"),
        ("q4", "txt"),
        ("q5", ("Zahl? (optional)", "cfg_mig_ans_q5")),
        ("q7", "b"),
    ]
    assert [(n, a, k) for n, a, k in fake.mock_calls if n in {"selectbox", "checkbox", "text_input"}] == [
        ("checkbox", ("Bool?",), {"key": "cfg_mig_ans_q1"}),
        (
            "selectbox",
            ("Wahl?",),
            {"options": ["a", "b"], "index": None, "placeholder": "Bitte wählen", "key": "cfg_mig_ans_q2"},
        ),
        ("text_input", ("Text? (optional)",), {"key": "cfg_mig_ans_q4"}),
        (
            "selectbox",
            ("Opt? (optional)",),
            {"options": ["x"], "index": 0, "placeholder": "Bitte wählen", "key": "cfg_mig_ans_q7"},
        ),
    ]
    assert [c for c in _top_calls(fake) if c[0] in {"subheader", "error"}] == [
        ("subheader", ("Fragen",)),
        ("error", ("Frage `q3` hat keine Auswahloptionen.",)),
        ("error", ("Unbekannter Fragetyp `date` für `q6`.",)),
    ]
    fake.reset_mock()
    assert mod._render_questions(()) == {}
    assert _top_calls(fake) == []


def _report_view(monkeypatch, payload, *, pressed=(), continue_error=None):
    import runtime_store.main_daemon as md
    import ui.flash as flash_mod
    import ui.pages.page_config_migration as mod

    fake = _fake_st(pressed=pressed)
    monkeypatch.setattr(mod, "st", fake)
    events: list = []
    monkeypatch.setattr(mod, "_report_from_session", lambda: payload)
    monkeypatch.setattr(mod, "_clear_report_session", lambda: events.append("clear"))
    monkeypatch.setattr(mod, "_render_manual_todos", lambda todos, as_checklist: events.append(("todos", todos, as_checklist)))
    monkeypatch.setattr(mod, "_render_daemon_state", lambda daemon: events.append(("daemon", daemon)))
    monkeypatch.setattr(mod, "STEP_BY_ID", {"s1": SimpleNamespace(title_de="Schritt eins")})

    def _continue():
        events.append("continue")
        if continue_error is not None:
            raise md.DaemonError(continue_error)

    monkeypatch.setattr(mod, "continue_after_migration", _continue)
    monkeypatch.setattr(flash_mod, "flash", lambda level, text: events.append(("flash", level, text)))
    raised = False
    try:
        mod._render_report_view()
    except _Rerun:
        raised = True
    return fake, events, raised


def test_report_view_missing_payload(monkeypatch):
    fake, events, raised = _report_view(monkeypatch, None)
    assert events == ["clear"]
    assert _top_calls(fake) == [("error", ("Migrationsbericht fehlt — bitte Seite neu laden.",))]
    assert raised is False


def test_report_view_full_payload_without_click(monkeypatch):
    payload = {
        "backup_dir": "/b",
        "applied_step_ids": ["s1", "s9"],
        "written_files": ["a.json", "b.json"],
        "manual_todos": [{"text_de": "t"}],
        "daemon": {"state": "running"},
    }
    fake, events, raised = _report_view(monkeypatch, payload)
    assert _top_calls(fake) == [
        ("title", ("Konfigurations-Migration",)),
        ("success", ("Migration abgeschlossen.",)),
        ("markdown", ("**Backup:** `/b`",)),
        ("subheader", ("Durchgeführte Schritte",)),
        ("markdown", ("- Schritt eins (`s1`)",)),
        ("markdown", ("- s9 (`s9`)",)),
        ("caption", ("Geschriebene Dateien: `a.json`, `b.json`",)),
        ("button", ("Weiter zur App",)),
    ]
    assert events == [("todos", [{"text_de": "t"}], True), ("daemon", {"state": "running"})]
    assert raised is False


def test_report_view_empty_payload_continue_click(monkeypatch):
    fake, events, raised = _report_view(monkeypatch, {}, pressed=("cfg_mig_continue",))
    assert _names(fake) == ["title", "success", "button", "rerun"]
    assert events == [("todos", [], True), ("daemon", {}), "continue", "clear"]
    assert raised is True
    fake, events, raised = _report_view(
        monkeypatch, {}, pressed=("cfg_mig_continue",), continue_error="boom"
    )
    assert events[2:] == [
        "continue",
        (
            "flash",
            "error",
            "main.py konnte nicht gestartet werden: boom — unter **Optimierer-Dienst** "
            "erneut starten oder den Container neu starten.",
        ),
        "clear",
    ]
    assert raised is True


# --- ui.pages.page_smarthome_backend._render_discovery_flow ---------------------------


def _discovery(monkeypatch, *, session=None, pressed=(), auto_scan=True, scan=(),
               bridge=False, hosts=("h",)):
    import ui.pages.page_smarthome_backend as mod

    fake = _fake_st(pressed=pressed, session=dict(session or {}))
    monkeypatch.setattr(mod, "st", fake)
    events: list = []
    monkeypatch.setattr(mod, "_render_credentials_step", lambda b: events.append(("cred", b)))

    def _scan(*, active):
        events.append(("scan", active))
        return list(scan)

    monkeypatch.setattr(mod, "_run_scan", _scan)
    monkeypatch.setattr(mod, "_render_scan_results", lambda r: events.append(("results", r)))
    monkeypatch.setattr(mod, "_render_lan_subnet_prompt", lambda: events.append("lan"))
    monkeypatch.setattr(mod, "_offer_ha_on_bridge", lambda: bridge)
    monkeypatch.setattr(mod, "_render_bridge_ha_shortcut", lambda: events.append("bridge"))
    monkeypatch.setattr(mod, "resolve_scan_hosts", lambda: hosts)
    monkeypatch.setattr(mod, "_render_manual_selection", lambda: events.append("manual"))
    raised = False
    try:
        mod._render_discovery_flow(auto_scan=auto_scan)
    except _Rerun:
        raised = True
    return fake, events, raised


def test_discovery_flow_chosen_backend(monkeypatch):
    import ui.pages.page_smarthome_backend as mod

    fake, events, raised = _discovery(monkeypatch, session={mod._SESSION_CHOSEN_BACKEND: "ha"})
    assert (events, _top_calls(fake), raised) == ([("cred", "ha")], [], False)


def test_discovery_flow_manual_scan_button(monkeypatch):
    import ui.pages.page_smarthome_backend as mod

    fake, events, raised = _discovery(monkeypatch, auto_scan=False)
    assert (events, _names(fake), raised) == (["manual"], ["button"], False)
    fake, events, raised = _discovery(
        monkeypatch, auto_scan=False, pressed=("sb_start_scan_button",), scan=["hit"]
    )
    assert events == [("scan", False)]
    assert fake.session_state == {mod._SESSION_RESULTS: ["hit"]}
    assert _names(fake) == ["button", "spinner", "rerun"]
    assert raised is True


def test_discovery_flow_auto_scan_with_results(monkeypatch):
    import ui.pages.page_smarthome_backend as mod

    fake, events, raised = _discovery(monkeypatch, scan=["hit"], bridge=True)
    assert events == [("scan", False), ("results", ["hit"]), "lan", "manual"]
    assert _names(fake) == ["spinner", "button"]
    assert raised is False
    fake, events, raised = _discovery(
        monkeypatch,
        session={mod._SESSION_RESULTS: ["x"], mod._SESSION_RAN_ACTIVE: True},
        pressed=("sb_rescan_button",),
    )
    assert events == [("results", ["x"]), "lan"]
    assert fake.session_state == {}
    assert raised is True


def test_discovery_flow_empty_results_offers_active_scan(monkeypatch):
    import ui.pages.page_smarthome_backend as mod

    fake, events, raised = _discovery(
        monkeypatch, session={mod._SESSION_RESULTS: []}, bridge=True
    )
    assert events == [("results", []), "lan", "bridge", "manual"]
    assert _names(fake) == ["caption", "button", "button"]
    fake, events, raised = _discovery(
        monkeypatch,
        session={mod._SESSION_RESULTS: []},
        pressed=("sb_active_scan_button",),
        scan=["oems"],
    )
    assert events == [("results", []), "lan", ("scan", True)]
    assert fake.session_state == {mod._SESSION_RESULTS: ["oems"], mod._SESSION_RAN_ACTIVE: True}
    assert _names(fake) == ["caption", "button", "spinner", "rerun"]
    assert raised is True
    fake, events, raised = _discovery(monkeypatch, session={mod._SESSION_RESULTS: []}, hosts=None)
    assert _top_calls(fake)[:2] == [
        (
            "caption",
            (
                "Zusätzlich per aktivem Portscan nach OpenEMS suchen? Kann im Heimnetz "
                "Firewall-/IDS-Warnungen auslösen (z. B. UniFi).",
            ),
        ),
        ("caption", ("Erweiterte Suche erst nach Angabe von `EARNIE_LAN_SUBNET` möglich.",)),
    ]
    assert _names(fake)[2:] == ["button"]
    fake, events, raised = _discovery(
        monkeypatch, session={mod._SESSION_RESULTS: [], mod._SESSION_RAN_ACTIVE: True}
    )
    assert _names(fake) == ["button"]


# --- ui.pages.scenario_editor_overview._render_row ------------------------------------


def _row(monkeypatch, scenario, positions, *, active="", live_id="live", profiles=None):
    import ui.pages.scenario_editor_overview as mod

    fake = _fake_st()
    cols = [MagicMock() for _ in mod._COLUMNS]
    fake.columns.side_effect = None
    fake.columns.return_value = cols
    monkeypatch.setattr(mod, "st", fake)
    monkeypatch.setattr(mod, "entity_human_label", lambda item: f"H:{item.get('label')}")
    monkeypatch.setattr(mod, "_row_status", lambda s, live_id, catalogs: "OK")
    catalogs = {
        "profiles": profiles or {},
        "import_tariffs": [{"id": "t1", "label": "Bezug"}],
        "export_tariffs": [],
    }
    mod._render_row(scenario, 3, positions, active=active, live_id=live_id, catalogs=catalogs)
    return fake, cols


def test_scenario_row_live_and_movable(monkeypatch):
    import ui.pages.scenario_editor_overview as mod

    scenario = {"id": "live", "label": "Live", "settings": {"house_profile_id": "p1"}}
    fake, cols = _row(monkeypatch, scenario, [2, 3], active="live", profiles={"p1": {"label": "Haus"}})
    assert cols[0].mock_calls[0] == (("caption", ("3 · fest",), {}))
    assert cols[1].button.call_args.kwargs["type"] == "primary"
    assert cols[2].checkbox.call_args.kwargs["disabled"] is True
    assert fake.session_state == {mod.ACTIVE_KEY_PREFIX + "live": True}
    assert cols[3].write.call_args.args == ("H:Haus",)
    assert cols[4].write.call_args.args == ("—",)
    assert cols[5].write.call_args.args == ("—",)
    assert cols[6].write.call_args.args == ("OK",)

    scenario = {
        "id": "s2",
        "enabled": False,
        "settings": {"house_profile_id": "gone", "import_tariff_id": "t1", "export_tariff_id": "e9"},
    }
    fake, cols = _row(monkeypatch, scenario, [2, 3])
    assert fake.session_state == {
        mod.POSITION_KEY_PREFIX + "s2": 3,
        mod.ACTIVE_KEY_PREFIX + "s2": False,
    }
    select = cols[0].selectbox.call_args
    assert select.args == ("Position s2",)
    assert select.kwargs["options"] == [2, 3]
    assert cols[1].button.call_args.args == ("s2",)
    assert cols[1].button.call_args.kwargs["type"] == "secondary"
    assert cols[3].write.call_args.args == ("gone",)
    assert cols[4].write.call_args.args == ("H:Bezug",)
    assert cols[5].write.call_args.args == ("e9",)

    fake, cols = _row(monkeypatch, {"id": "s3", "label": "S3"}, [2])
    assert cols[0].mock_calls[0] == (("caption", ("3",), {}))
    assert cols[3].write.call_args.args == ("—",)
