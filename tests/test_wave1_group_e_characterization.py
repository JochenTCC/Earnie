"""Characterization tests for the wave-1 complexity splits (group E).

Inputs -> output as the code behaved before the split (internal doc complexity-gate-15 § 3.4).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import config
from data.planning_window import UiChartWindow
from ui import chart_consumer_stack as ccs

_TZ = ZoneInfo("Europe/Vienna")


# --- ui.chart_consumer_stack -------------------------------------------------------------


def _window() -> UiChartWindow:
    sa0 = datetime(2026, 7, 5, 5, 0, tzinfo=_TZ)
    sa1 = sa0 + timedelta(days=1)
    sa2 = sa0 + timedelta(days=2)
    return UiChartWindow(
        start=sa0,
        end=sa1,
        sa0=sa0,
        sa1=sa1,
        sa2=sa2,
        segment_index=0,
        slot_datetimes=(sa0,),
    )


_FLEX = [
    {"id": "spa", "name": "Spa", "chart_color_index": 0},
    {"id": "car", "name": "Car", "chart_color_index": 2},
]
_APPLIANCES = [
    {"id": "spa", "name": "Spa dup"},  # same id as flex -> not a recommendation appliance
    {"id": "wash", "name": "Wash", "chart_color_index": 5},
    {"id": "dry", "name": "Dry", "chart_color_index": "bad"},
    {"id": "dish", "name": "Dish"},
]
_KNOWN = [
    {"id": "tv", "name": "TV", "chart_color_index": 7},
    {"id": "fridge", "name": "Fridge", "chart_color_index": 8},
]


@pytest.fixture
def stack_env(monkeypatch):
    monkeypatch.setattr(ccs, "_chart_flex_consumers", lambda **_k: [dict(c) for c in _FLEX])
    monkeypatch.setattr(config, "get_appliances", lambda: [dict(a) for a in _APPLIANCES])
    monkeypatch.setattr(ccs, "_chart_known_generics", lambda *_a, **_k: [dict(c) for c in _KNOWN])


def test_appliance_energy_without_appliances_is_empty(monkeypatch):
    monkeypatch.setattr(ccs, "_chart_flex_consumers", lambda **_k: [])
    monkeypatch.setattr(config, "get_appliances", lambda: [])
    assert ccs._appliance_horizon_energy_kwh([{"x": 1}], _window(), pd.DataFrame()) == {}


def test_appliance_energy_from_matrix_and_schedules(stack_env, monkeypatch):
    import runtime_store.appliance_schedules as sched

    window = _window()
    monkeypatch.setattr(sched, "purge_expired", lambda: {"wash": {}})
    calls: list[datetime] = []

    def _kw(slot, schedules):
        calls.append(slot)
        return {"wash": 1.5, "ghost": 0.25}

    monkeypatch.setattr(ccs, "appliance_kw_for_slot", _kw)
    matrix = [
        {"slot_datetime": window.sa0},
        {"slot_datetime": window.sa0 - timedelta(hours=1)},  # before horizon
        {"slot_datetime": "not a datetime"},
        {"slot_datetime": window.sa2},
        {"slot_datetime": window.sa2 + timedelta(hours=1)},  # after horizon
    ]
    result = ccs._appliance_horizon_energy_kwh(matrix, window, pd.DataFrame())
    assert result == {"wash": 3.0, "dry": 0.0, "dish": 0.0, "ghost": 0.5}
    assert list(result) == ["wash", "dry", "dish", "ghost"]
    assert calls == [window.sa0, window.sa2]

    # No chart window: every datetime row counts.
    calls.clear()
    result = ccs._appliance_horizon_energy_kwh(matrix, None, pd.DataFrame())
    assert result["wash"] == 6.0
    assert len(calls) == 4


def test_appliance_energy_matrix_without_schedules_is_zero(stack_env, monkeypatch):
    import runtime_store.appliance_schedules as sched

    monkeypatch.setattr(sched, "purge_expired", lambda: {})
    df = pd.DataFrame({"Wash (kW)": [9.0]})
    result = ccs._appliance_horizon_energy_kwh([{"slot_datetime": _window().sa0}], _window(), df)
    assert result == {"wash": 0.0, "dry": 0.0, "dish": 0.0}


def test_appliance_energy_from_dataframe(stack_env):
    window = _window()
    df = pd.DataFrame(
        {
            "slot_datetime": [
                window.sa0,
                window.sa0 - timedelta(hours=2),
                "text",
                window.sa2,
            ],
            "Wash (kW)": [1.0, 10.0, 2.0, 0.0],
            "Dry (kW)": [0.5, 0.5, 0.5, 0.5],
        }
    )
    assert ccs._appliance_horizon_energy_kwh(None, window, df) == {
        "wash": 3.0,
        "dry": 1.5,
        "dish": 0.0,
    }
    assert ccs._appliance_horizon_energy_kwh([], None, df) == {
        "wash": 13.0,
        "dry": 2.0,
        "dish": 0.0,
    }


def test_active_consumer_bar_columns_order_and_discovered_colors(stack_env):
    df = pd.DataFrame(
        {
            "Spa (kW)": [0.0, 1.0],
            "Car (kW)": [0.0, 0.0],  # zero -> inactive
            "Wash (kW)": [1.0, None],
            "Dry (kW)": [2.0, 0.0],
            "Dish (kW)": [0.0, 0.3],
            "TV (kW)": [0.1, 0.0],
            "Fridge (kW)": [None, None],
            "Sauna (kW)": [3.0, 0.0],  # discovered fallback column
            "Netzbezug (kW)": [5.0, 5.0],  # reserved
            "Other": [1.0, 1.0],
        }
    )
    active = ccs._active_consumer_bar_columns(df)
    assert [(c["id"], col) for c, col in active] == [
        ("spa", "Spa (kW)"),
        ("wash", "Wash (kW)"),
        ("dry", "Dry (kW)"),
        ("dish", "Dish (kW)"),
        ("tv", "TV (kW)"),
        ("sauna", "Sauna (kW)"),
    ]
    assert active[1][0]["chart_kind"] == active[2][0]["chart_kind"]
    discovered = active[-1][0]
    assert discovered == {"id": "sauna", "name": "Sauna", "chart_color_index": discovered["chart_color_index"]}
    # Used indices: flex 0, 2; wash 5 ("bad" skipped); known 7, 8.
    from house_config.planning_flex_bridge import _allocate_chart_color_index

    assert discovered["chart_color_index"] == _allocate_chart_color_index({0, 2, 5, 7, 8}, "sauna")


def test_known_energy_from_df_branches():
    window = _window()
    known = [{"id": "tv", "name": "TV"}, {"id": "fridge", "name": "Fridge"}]
    df = pd.DataFrame(
        {
            "slot_datetime": [window.sa0, window.sa2 + timedelta(hours=1), "x"],
            "TV (kW)": [1.0, 4.0, 0.0],
        }
    )
    assert ccs._known_energy_from_df(df, window, []) == {}
    assert ccs._known_energy_from_df(None, window, known) == {"tv": 0.0, "fridge": 0.0}
    assert ccs._known_energy_from_df(pd.DataFrame(), window, known) == {"tv": 0.0, "fridge": 0.0}
    assert ccs._known_energy_from_df(df, window, known) == {"tv": 1.0, "fridge": 0.0}
    assert ccs._known_energy_from_df(df, None, known) == {"tv": 5.0, "fridge": 0.0}


# --- ui.house_config_battery_io ---------------------------------------------------------

from ui import house_config_battery_io as bio  # noqa: E402


@pytest.fixture
def components_doc(monkeypatch):
    """In-memory components document behind ``house_config_entities_io``."""
    from ui import house_config_entities_io as ent

    state: dict = {"doc": {}, "saves": 0}

    def _load():
        import copy

        return copy.deepcopy(state["doc"])

    def _save(data):
        state["doc"] = data
        state["saves"] += 1

    monkeypatch.setattr(ent, "_load_components_document", _load)
    monkeypatch.setattr(ent, "_save_components_document", _save)
    return state


def _ps(bid: str, ids, *, backing: str = "virtual", singular: str | None = None) -> dict:
    item = {"id": bid, "type": "powerstation", "backing": backing}
    if ids is not None:
        item["attached_consumer_ids"] = list(ids)
    if singular is not None:
        item["attached_consumer_id"] = singular
    return item


def test_sync_powerstation_attached_from_consumers(components_doc, monkeypatch):
    import house_config.powerstation as ps

    components_doc["doc"] = {
        "batteries": [
            "not a dict",
            {"id": "house", "type": "house"},
            _ps("ps_v", ["a"]),
            _ps("ps_p", [], backing="physical"),
            _ps("ps_gone", None, singular="z"),
            _ps("ps_same", ["q"]),
        ],
        "other": 1,
    }
    monkeypatch.setattr(
        ps,
        "reserve_links_from_consumers",
        lambda consumers: {"ps_v": ["a", "b"], "ps_p": ["c", "d"], "ps_same": ["q"]},
    )
    bio.sync_powerstation_attached_from_consumers([])
    assert components_doc["saves"] == 1
    assert components_doc["doc"] == {
        "batteries": [
            "not a dict",
            {"id": "house", "type": "house"},
            {**_ps("ps_v", ["a", "b"]), "attached_consumer_id": "a"},
            {**_ps("ps_p", ["c"], backing="physical"), "attached_consumer_id": "c"},
            {**_ps("ps_gone", [], singular=""), "attached_consumer_id": ""},
            _ps("ps_same", ["q"]),
        ],
        "other": 1,
    }
    assert list(components_doc["doc"]["batteries"][4]) == [
        "id",
        "type",
        "backing",
        "attached_consumer_id",
        "attached_consumer_ids",
    ]


def test_sync_powerstation_attached_without_change_does_not_save(components_doc, monkeypatch):
    import house_config.powerstation as ps

    components_doc["doc"] = {"batteries": [_ps("ps", ["a"])]}
    monkeypatch.setattr(ps, "reserve_links_from_consumers", lambda consumers: {"ps": ["a"]})
    bio.sync_powerstation_attached_from_consumers([])
    assert components_doc["saves"] == 0


def test_strip_attached_from_other_powerstations(components_doc):
    components_doc["doc"] = {
        "batteries": [
            "x",
            _ps("me", ["a", "b"]),
            {"id": "house", "type": "house", "attached_consumer_ids": ["a"]},
            _ps("other", ["a", "c"]),
            _ps("legacy", None, singular="b"),
            _ps("free", ["d"]),
        ]
    }
    bio._strip_attached_from_other_powerstations("me", set())
    assert components_doc["saves"] == 0
    bio._strip_attached_from_other_powerstations("me", {"x_none"})
    assert components_doc["saves"] == 0
    bio._strip_attached_from_other_powerstations("me", {"a", "b"})
    assert components_doc["saves"] == 1
    assert components_doc["doc"]["batteries"] == [
        "x",
        _ps("me", ["a", "b"]),
        {"id": "house", "type": "house", "attached_consumer_ids": ["a"]},
        {**_ps("other", ["c"]), "attached_consumer_id": "c"},
        {**_ps("legacy", [], singular=""), "attached_consumer_id": ""},
        _ps("free", ["d"]),
    ]


def test_battery_spec_from_raw_full_and_minimal():
    raw = {
        "battery_capacity_kwh": "10",
        "threshold_power": 0.1,
        "standby_power_kw": None,
        "limits_from_live": 1,
        "idle_drain_kw": "0.02",
        "battery_max_power_kw": 3,
        "battery_max_discharge_power_kw": 4,
        "battery_efficiency": 0.9,
        "battery_min_soc": None,
        "battery_max_soc": 0.95,
        "control": {"x": 1},
        "regulates_on": "grid",
        "type": "powerstation",
        "inverter_id": "  wr1 ",
        "backing": "physical",
        "role": "r",
        "attached_consumer_id": "a",
        "attached_consumer_ids": ["a"],
    }
    spec = bio._battery_spec_from_raw(raw, entity_id="b1", label="")
    assert spec == {
        "id": "b1",
        "label": "b1",
        "battery_capacity_kwh": 10.0,
        "threshold_power": 0.1,
        "standby_power_kw": 0.0,
        "limits_from_live": True,
        "idle_drain_kw": 0.02,
        "battery_max_charge_power_kw": 3.0,
        "battery_max_discharge_power_kw": 4.0,
        "battery_efficiency": 0.9,
        "battery_max_soc": 0.95,
        "control": {"x": 1},
        "regulates_on": "grid",
        "type": "powerstation",
        "inverter_id": "wr1",
        "backing": "physical",
        "role": "r",
        "attached_consumer_id": "a",
        "attached_consumer_ids": ["a"],
    }
    assert list(spec) == list(
        {
            "id": 0, "label": 0, "battery_capacity_kwh": 0, "threshold_power": 0,
            "standby_power_kw": 0, "limits_from_live": 0, "idle_drain_kw": 0,
            "battery_max_charge_power_kw": 0, "battery_max_discharge_power_kw": 0,
            "battery_efficiency": 0, "battery_max_soc": 0, "control": 0, "regulates_on": 0,
            "type": 0, "inverter_id": 0, "backing": 0, "role": 0,
            "attached_consumer_id": 0, "attached_consumer_ids": 0,
        }
    )
    minimal = bio._battery_spec_from_raw(
        {"battery_capacity_kwh": 5, "inverter_id": "  "}, entity_id="b2", label="L"
    )
    assert minimal == {
        "id": "b2",
        "label": "L",
        "battery_capacity_kwh": 5.0,
        "threshold_power": 0.05,
        "standby_power_kw": 0.0,
        "limits_from_live": False,
    }


def test_merge_existing_battery_fields_cases():
    stored = [
        {"id": "other"},
        {
            "id": "b1",
            "battery_wear": {"enabled": True},
            "control": "ctl",
            "regulates_on": "grid",
            "idle_drain_kw": "0.5",
            "type": "house",
            "inverter_id": "wr",
            "role": None,
        },
    ]
    spec: dict = {"id": "b1"}
    bio._merge_existing_battery_fields(spec, {}, stored, "b1")
    assert spec == {
        "id": "b1",
        "control": "ctl",
        "regulates_on": "grid",
        "type": "house",
        "role": None,
        "inverter_id": "wr",
        "idle_drain_kw": 0.5,
        "battery_wear": {"enabled": True},
    }
    assert list(spec) == [
        "id", "control", "regulates_on", "type", "role", "inverter_id", "idle_drain_kw",
        "battery_wear",
    ]

    # Switch to powerstation drops regulates_on; spec values win; raw wear / bindings win.
    spec = {"id": "b1", "type": "Powerstation", "control": "mine", "idle_drain_kw": 0.0}
    bio._merge_existing_battery_fields(
        spec, {"battery_wear": {"w": 1}, "ehal_bindings": {"b": 1}}, stored, "b1"
    )
    assert spec == {
        "id": "b1",
        "type": "Powerstation",
        "control": "mine",
        "idle_drain_kw": 0.0,
        "role": None,
        "inverter_id": "wr",
        "battery_wear": {"w": 1},
        "ehal_bindings": {"b": 1},
    }

    # Unknown id / empty lookup: only the wear default.
    for lookup in ("missing", ""):
        spec = {"id": "x"}
        bio._merge_existing_battery_fields(spec, {"ehal_bindings": None}, stored, lookup)
        assert spec == {"id": "x", "battery_wear": {"enabled": False}}


_HOUSE = {
    "id": "h",
    "type": "house",
    "battery_capacity_kwh": 10,
    "inverter_id": "wr_main",
    "battery_max_charge_power_kw": 3,
    "battery_max_discharge_power_kw": 3,
    "battery_efficiency": 0.9,
}


def _invs() -> list[dict]:
    return [
        {"id": "wr_main", "type": "hybrid"},
        {"id": "wr_old", "type": "hybrid", "owned_by": "old"},
        {"id": "wr_x", "owned_by": "ps"},
    ]


def _inv_owners(data: dict) -> list[tuple[str, str | None]]:
    return [(inv["id"], inv.get("owned_by")) for inv in data["inverters"]]


def test_inverter_ownership_physical_rename_moves_island_inverter_and_pv_refs():
    data = {
        "batteries": [dict(_HOUSE), {"id": "old"}],
        "inverters": _invs(),
        "pv_systems": [{"id": "pv", "inverter_id": "wr_old"}, "junk"],
    }
    spec = {"id": "ps", "type": "powerstation", "backing": "physical", "label": "PS",
            "battery_capacity_kwh": 1}
    out = bio._apply_battery_inverter_ownership(spec, data, entity_id="ps", old_id="old")
    assert out == {**spec, "inverter_id": "wr_ps"}
    assert _inv_owners(data) == [("wr_main", None), ("wr_ps", "ps")]
    assert data["pv_systems"] == [{"id": "pv", "inverter_id": "wr_ps"}]


def test_inverter_ownership_physical_rename_without_owned_inverter_creates_one():
    data = {"batteries": [dict(_HOUSE)], "inverters": [{"id": "wr_main"}]}
    spec = {"id": "ps", "type": "powerstation", "backing": "physical", "battery_capacity_kwh": 1}
    out = bio._apply_battery_inverter_ownership(spec, data, entity_id="ps", old_id="old2")
    assert out["inverter_id"] == "wr_ps"
    assert _inv_owners(data) == [("wr_main", None), ("wr_ps", "ps")]
    assert data["inverters"][1]["label"] == "Powerstation-WR ps"
    assert "pv_systems" not in data


def test_inverter_ownership_virtual_rename_drops_owned_inverters():
    data = {"batteries": [dict(_HOUSE)], "inverters": _invs()}
    spec = {"id": "ps", "type": "powerstation", "inverter_id": "zz", "battery_capacity_kwh": 1}
    out = bio._apply_battery_inverter_ownership(spec, data, entity_id="ps", old_id="old")
    assert "inverter_id" not in out
    assert out["battery_max_charge_power_kw"] == 3.0
    assert _inv_owners(data) == [("wr_main", None)]


def test_inverter_ownership_house_rename_keeps_referenced_inverter():
    data = {"batteries": [dict(_HOUSE)], "inverters": _invs()}
    spec = {"id": "h2", "type": "house", "inverter_id": "wr_main", "battery_capacity_kwh": 1}
    out = bio._apply_battery_inverter_ownership(spec, data, entity_id="h2", old_id="old")
    assert out == spec
    assert _inv_owners(data) == [("wr_main", None), ("wr_x", "ps")]


@pytest.mark.parametrize(
    ("spec", "batteries", "message"),
    [
        (
            {"id": "h2", "type": "house", "battery_capacity_kwh": 1},
            [dict(_HOUSE)],
            "Batterie 'h2': inverter_id fehlt (virtuelle Powerstations ausgenommen).",
        ),
        (
            {"id": "ps", "type": "powerstation", "battery_capacity_kwh": 1},
            [],
            "Batterie 'ps': eine virtuelle Powerstation braucht eine Hausbatterie als "
            "Carve-out-Basis.",
        ),
    ],
)
def test_inverter_ownership_errors(spec, batteries, message):
    data = {"batteries": batteries, "inverters": _invs()}
    with pytest.raises(ValueError) as exc:
        bio._apply_battery_inverter_ownership(dict(spec), data, entity_id=spec["id"], old_id="")
    assert str(exc.value).startswith(message)
    assert data["inverters"] == _invs()


# --- ui.loxone_debug_rows.build_read_rows ------------------------------------------------

from integrations.loxone_connectivity import LoxoneCheck  # noqa: E402
import ui.loxone_debug  # noqa: E402, F401  (first: breaks the loxone_debug_rows import cycle)
from ui import loxone_debug_rows as ldr  # noqa: E402


@pytest.fixture
def read_rows_env(monkeypatch):
    calls: list[tuple] = []
    pushed = {"f_push"}

    monkeypatch.setattr(ldr, "is_live_read_field", lambda name: not str(name).startswith("nolive"))
    monkeypatch.setattr(
        ldr,
        "canonicalize_live_display_field",
        lambda name, has_batteries: "" if name == "blank" else str(name).strip(),
    )

    def _push(field, *, read_at, backend="loxone"):
        calls.append(("push", field, backend))
        return {"row": "push", "field": field, "backend": backend} if field in pushed else None

    monkeypatch.setattr(ldr, "_try_push_live_row", _push)
    monkeypatch.setattr(
        ldr, "_empty_mapped_read_row", lambda field, read_at: {"row": "empty", "field": field}
    )
    monkeypatch.setattr(
        ldr,
        "_read_row_from_check",
        lambda field, item, *, mapping, read_at: {
            "row": "check",
            "field": field,
            "mapping": mapping,
            "io": item.io_name,
        },
    )
    return calls


def _checks() -> list[LoxoneCheck]:
    return [
        LoxoneCheck(label="nolive_x", io_name="io0", passed=True, detail=""),
        LoxoneCheck(label="blank", io_name="io1", passed=True, detail=""),
        LoxoneCheck(label="f_mapped", io_name=" io2 ", passed=True, detail=""),
        LoxoneCheck(label="f_unmapped", io_name="  ", passed=False, detail="d"),
        LoxoneCheck(label="f_push", io_name="", passed=False, detail="d"),
        LoxoneCheck(label="f_extra", io_name=None, passed=False, detail="d"),
    ]


def test_build_read_rows_loxone_transport(read_rows_env, monkeypatch):
    monkeypatch.setattr(ldr.ehal_live, "is_ha_push_transport", lambda: False)
    rows = ldr.build_read_rows(
        _checks(), "12:00", expected_fields=["f_missing", "nolive_y", "f_push", "f_mapped", "f_push_only"]
    )
    assert rows == [
        {"row": "empty", "field": "f_missing"},
        {"row": "push", "field": "f_push", "backend": "loxone"},
        {"row": "check", "field": "f_mapped", "mapping": "io2", "io": " io2 "},
        {"row": "empty", "field": "f_push_only"},
        {"row": "check", "field": "f_unmapped", "mapping": "", "io": "  "},
        {"row": "check", "field": "f_extra", "mapping": "", "io": None},
    ]
    assert read_rows_env == [
        ("push", "f_missing", "loxone"),
        ("push", "f_push", "loxone"),
        ("push", "f_push_only", "loxone"),
        ("push", "f_unmapped", "loxone"),
        ("push", "f_extra", "loxone"),
    ]


def test_build_read_rows_ha_push_transport(read_rows_env, monkeypatch):
    monkeypatch.setattr(ldr.ehal_live, "is_ha_push_transport", lambda: True)
    rows = ldr.build_read_rows(_checks(), "12:00", expected_fields=["f_push", "f_mapped"])
    assert rows == [
        {"row": "push", "field": "f_push", "backend": "ha"},
        {"row": "empty", "field": "f_mapped"},
        {"row": "empty", "field": "f_unmapped"},
        {"row": "empty", "field": "f_extra"},
    ]


def test_build_read_rows_default_expected_fields(read_rows_env, monkeypatch):
    monkeypatch.setattr(ldr.ehal_live, "is_ha_push_transport", lambda: False)
    monkeypatch.setattr(
        ldr, "expected_live_read_fields", lambda *, network_backend: ["f_mapped", "f_new"]
    )
    rows = ldr.build_read_rows(_checks()[2:3], "t")
    assert [row["field"] for row in rows] == ["f_mapped", "f_new"]


# --- ui.planning_battery_fields._manual_consumer_options --------------------------------

from ui import planning_battery_fields as pbf  # noqa: E402


class _FakeSt:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def error(self, text):
        self.calls.append(("error", text))

    def caption(self, text):
        self.calls.append(("caption", text))


def _patch_profiles(monkeypatch, doc, live_id="live"):
    import ui.house_config_entities_io as ent
    import ui.house_config_io as hio

    fake = _FakeSt()
    monkeypatch.setattr(pbf, "st", fake)
    if isinstance(doc, Exception):
        def _raise():
            raise doc

        monkeypatch.setattr(hio, "load_house_profiles", _raise)
    else:
        monkeypatch.setattr(hio, "load_house_profiles", lambda: doc)
    monkeypatch.setattr(ent, "resolve_live_profile_id", lambda _doc: live_id)
    return fake


_LIVE_CONSUMERS = [
    "junk",
    {"id": "auto", "earnie_role": "auto", "label": "A"},
    {"id": " m1 ", "earnie_role": " Manual ", "label": " Washer "},
    {"id": "m2", "earnie_role": "manual", "label": "  "},
    {"id": "", "earnie_role": "manual"},
    {"id": "m1", "earnie_role": "manual", "label": "dup"},
    {"id": "m3", "earnie_role": "manual"},
]


@pytest.mark.parametrize("as_list", [False, True])
def test_manual_consumer_options_live_profile(monkeypatch, as_list):
    profiles = [
        {"id": "other", "consumers": [{"id": "x", "earnie_role": "manual"}]},
        "junk",
        {"id": "live", "consumers": _LIVE_CONSUMERS},
        {"id": "live", "consumers": [{"id": "m4", "earnie_role": "manual", "label": "Late"}]},
    ]
    raw = profiles if as_list else {f"k{i}": p for i, p in enumerate(profiles)}
    fake = _patch_profiles(monkeypatch, {"profiles": raw})
    options, labels = pbf._manual_consumer_options()
    assert options == ["", "m1", "m2", "m3", "m4"]
    assert labels == {
        "": "— Verbraucher wählen —",
        "m1": "Washer (m1)",
        "m2": "m2 (m2)",
        "m3": "m3 (m3)",
        "m4": "Late (m4)",
    }
    assert fake.calls == []


def test_manual_consumer_options_odd_profiles_and_errors(monkeypatch):
    fake = _patch_profiles(monkeypatch, {"profiles": "weird"})
    assert pbf._manual_consumer_options() == ([""], {"": "— Verbraucher wählen —"})
    assert fake.calls == []

    fake = _patch_profiles(monkeypatch, {"profiles": {}}, live_id="")
    assert pbf._manual_consumer_options() == ([""], {"": "— Verbraucher wählen —"})
    assert fake.calls == [("caption", bio.NO_LIVE_PROFILE_FOR_POWERSTATION)]

    fake = _patch_profiles(monkeypatch, ValueError("kaputt"))
    assert pbf._manual_consumer_options() == ([""], {"": "— Verbraucher wählen —"})
    assert fake.calls == [("error", "Hausprofile nicht lesbar — Verbraucher-Auswahl leer: kaputt")]


# --- ui.planning_battery_form -------------------------------------------------------------

from ui import planning_battery_form as pbform  # noqa: E402


class _FakeSession(dict):
    pass


class _FakeStForm:
    def __init__(self, session=None):
        self.session_state = _FakeSession(session or {})
        self.captions: list[str] = []

    def caption(self, text):
        self.captions.append(text)


def _base_fields(**overrides) -> dict:
    fields = {
        "label": "Akku",
        "capacity": 10.0,
        "max_charge": 3.0,
        "max_discharge": 4.0,
        "efficiency": 0.9,
        "min_soc": 5.0,
        "max_soc": 95.0,
        "threshold_percent": 5.0,
        "standby_power": None,
        "battery_wear": {"enabled": False},
    }
    fields.update(overrides)
    return fields


def test_battery_save_payload_house_minimal(monkeypatch):
    monkeypatch.setattr(pbform, "st", _FakeStForm())
    payload = pbform._battery_save_payload(_base_fields())
    assert payload == {
        "label": "Akku",
        "type": "house",
        "battery_capacity_kwh": 10.0,
        "battery_max_charge_power_kw": 3.0,
        "battery_max_discharge_power_kw": 4.0,
        "battery_efficiency": 0.9,
        "battery_min_soc": 5.0,
        "battery_max_soc": 95.0,
        "threshold_power": 0.05,
        "standby_power_kw": 0.0,
        "idle_drain_kw": 0.0,
        "control": pbform.DEFAULT_BATTERY_CONTROL,
        "limits_from_live": False,
        "ehal_bindings": {},
        "battery_wear": {"enabled": False},
        "regulates_on": pbform.REGULATES_ON_GRID,
    }
    assert list(payload)[-1] == "regulates_on"


def test_battery_save_payload_house_full(monkeypatch):
    monkeypatch.setattr(
        pbform, "st", _FakeStForm({pbform._SESSION_PROVISIONAL_LABEL_KEY: " sess "})
    )
    fields = _base_fields(
        type="house",
        standby_power=0.01,
        idle_drain="0.02",
        control="limits_only",
        limits_from_live=1,
        ehal_bindings={"a": "b"},
        regulates_on="  ",
        inverter_id=" wr1 ",
    )
    payload = pbform._battery_save_payload(fields)
    assert list(payload)[-3:] == ["regulates_on", "inverter_id", pbform.ID_PROVISIONAL_LABEL_KEY]
    assert payload["regulates_on"] == pbform.REGULATES_ON_GRID
    assert payload["inverter_id"] == "wr1"
    assert payload[pbform.ID_PROVISIONAL_LABEL_KEY] == "sess"
    assert payload["limits_from_live"] is True
    assert payload["control"] == "limits_only"
    assert payload["idle_drain_kw"] == 0.02

    payload = pbform._battery_save_payload(
        {**fields, "regulates_on": " None ", pbform.ID_PROVISIONAL_LABEL_KEY: " own "}
    )
    assert payload["regulates_on"] == "none"
    assert payload[pbform.ID_PROVISIONAL_LABEL_KEY] == "own"


@pytest.mark.parametrize(
    ("extra", "expected_tail"),
    [
        (
            {"attached_consumer_ids": [" a ", "", None, "b"], "inverter_id": "wr"},
            {
                "backing": "virtual",
                "role": "single_use",
                "attached_consumer_ids": ["a", "b"],
                "attached_consumer_id": "a",
            },
        ),
        (
            {"attached_consumer_ids": [], "attached_consumer_id": " s ", "backing": "physical",
             "role": "multi", "inverter_id": "wr"},
            {
                "inverter_id": "wr",
                "backing": "physical",
                "role": "multi",
                "attached_consumer_ids": ["s"],
                "attached_consumer_id": "s",
            },
        ),
        (
            {"attached_consumer_id": "  ", "backing": "physical"},
            {
                "backing": "physical",
                "role": "single_use",
                "attached_consumer_ids": [],
                "attached_consumer_id": "",
            },
        ),
    ],
)
def test_battery_save_payload_powerstation(monkeypatch, extra, expected_tail):
    monkeypatch.setattr(pbform, "st", _FakeStForm())
    payload = pbform._battery_save_payload(_base_fields(type="powerstation", **extra))
    assert "regulates_on" not in payload
    tail_keys = list(payload)[15:]
    assert {k: payload[k] for k in tail_keys} == expected_tail
    assert tail_keys == list(expected_tail)


@pytest.fixture
def tab_env(monkeypatch):
    rec: dict = {"warn": [], "persist": [], "id_from_label": [], "delete": []}
    fake = _FakeStForm()
    monkeypatch.setattr(pbform, "st", fake)
    rec["st"] = fake
    rec["ctx"] = {
        "battery_ids": ["b1", "batterie", "akku"],
        "is_new": False,
        "existing": {"id": "b1"},
        "session_scope": "scope",
        "reseeded": True,
    }
    rec["fields"] = _base_fields(inverter_id="wr")
    rec["preset"] = False
    monkeypatch.setattr(pbform, "_render_battery_select", lambda: rec["ctx"])
    monkeypatch.setattr(pbform, "render_ecoflow_preset_button", lambda *, is_new: rec["preset"])

    def _fields(scope, *, exclude_id, battery_id):
        rec["fields_args"] = (scope, exclude_id, battery_id)
        return rec["fields"]

    monkeypatch.setattr(pbform, "_render_battery_fields", _fields)
    monkeypatch.setattr(pbform, "warn_not_saved", lambda what, blockers: rec["warn"].append((what, list(blockers))))
    monkeypatch.setattr(pbform, "_persist_battery_form", lambda fields, **kw: rec["persist"].append(kw))
    monkeypatch.setattr(pbform, "_render_battery_id_from_label", lambda sid, f: rec["id_from_label"].append(sid))
    monkeypatch.setattr(pbform, "_render_battery_delete", lambda sid: rec["delete"].append(sid))
    return rec


def test_battery_tab_existing_ready(tab_env):
    pbform.render_battery_planning_tab()
    assert tab_env["st"].captions == [
        "Nicht optional, da ansonsten identisch mit Nicht optimierter Referenz."
    ]
    assert tab_env["fields_args"] == ("scope", "b1", "b1")
    assert tab_env["warn"] == []
    assert tab_env["persist"] == [
        {"stable_id": "b1", "entity_id": "b1", "is_new": False, "ready": True, "reseeded": True}
    ]
    assert tab_env["id_from_label"] == ["b1"]
    assert tab_env["delete"] == ["b1"]


def test_battery_tab_preset_button_returns_early(tab_env):
    tab_env["preset"] = True
    pbform.render_battery_planning_tab()
    assert "fields_args" not in tab_env
    assert tab_env["persist"] == []


@pytest.mark.parametrize(
    ("fields", "blockers", "entity_id"),
    [
        (
            {"label": " ", "capacity": 0, "efficiency": None, "threshold_percent": 0,
             "inverter_id": " "},
            [
                "Bezeichnung",
                "Kapazität > 0",
                "Wechselrichter wählen (Tab Wechselrichter zuerst anlegen)",
                "Wirkungsgrad > 0",
                "Leistungs-Schwelle > 0",
            ],
            "eintrag",
        ),
        ({"label": "", "inverter_id": ""}, ["Bezeichnung", "Wechselrichter wählen (Tab Wechselrichter zuerst anlegen)"], "batterie_2"),
        ({"label": "Akku", "type": "Powerstation", "inverter_id": ""}, [], "akku_2"),
        ({"label": "Akku", "type": "powerstation", "backing": "Physical", "inverter_id": ""}, [], "akku_2"),
        ({"label": "Akku", "type": "house", "backing": "physical", "inverter_id": ""},
         ["Wechselrichter wählen (Tab Wechselrichter zuerst anlegen)"], "akku_2"),
    ],
)
def test_battery_tab_new_blockers_and_entity_id(tab_env, fields, blockers, entity_id):
    tab_env["ctx"] = {**tab_env["ctx"], "is_new": True, "reseeded": False}
    tab_env["fields"] = _base_fields(**fields)
    pbform.render_battery_planning_tab()
    assert tab_env["fields_args"] == ("scope", "", "")
    assert tab_env["warn"] == ([("Batterie", blockers)] if blockers else [])
    assert tab_env["persist"] == [
        {"stable_id": "", "entity_id": entity_id, "is_new": True, "ready": not blockers,
         "reseeded": False}
    ]
    assert tab_env["id_from_label"] == []
    assert tab_env["delete"] == []


# --- ui.scenario_form_helpers.build_scenario_settings ------------------------------------

from house_config.tariffs_store import USER_FIXED_TARIFF_ID  # noqa: E402
from ui.scenario_form_helpers import build_scenario_settings  # noqa: E402


def test_build_scenario_settings_full_key_order():
    settings = build_scenario_settings(
        battery_ids=[" b1 ", "", None, "b2"],
        battery_id="ignored",
        pv_system_ids=["pv1", "  "],
        import_tariff_id=USER_FIXED_TARIFF_ID,
        export_tariff_id=USER_FIXED_TARIFF_ID,
        house_profile_id="hp",
        use_imported_pv=True,
        user_import_cent_kwh=30,
        user_export_cent_kwh="8.5",
        heating_system_ids={"z": "h2", "a": "h1"},
        import_cap_kw=11,
        import_cap_margin_kw="0.5",
        import_cap_mode=3,
    )
    assert settings == {
        "battery_ids": ["b1", "b2"],
        "pv_system_ids": ["pv1"],
        "import_tariff_id": USER_FIXED_TARIFF_ID,
        "user_import_cent_kwh": 30.0,
        "export_tariff_id": USER_FIXED_TARIFF_ID,
        "user_export_cent_kwh": 8.5,
        "house_profile_id": "hp",
        "use_imported_pv": True,
        "heating_system_ids": {"a": "h1", "z": "h2"},
        "import_cap_kw": 11.0,
        "import_cap_margin_kw": 0.5,
        "import_cap_mode": "3",
    }
    assert list(settings) == [
        "battery_ids", "pv_system_ids", "import_tariff_id", "user_import_cent_kwh",
        "export_tariff_id", "user_export_cent_kwh", "house_profile_id", "use_imported_pv",
        "heating_system_ids", "import_cap_kw", "import_cap_margin_kw", "import_cap_mode",
    ]
    assert list(settings["heating_system_ids"]) == ["a", "z"]


def test_build_scenario_settings_sparse_and_legacy():
    assert build_scenario_settings(
        import_tariff_id="", export_tariff_id="", house_profile_id=""
    ) == {}
    assert build_scenario_settings(
        battery_ids=["  "],
        battery_id=" legacy ",
        import_tariff_id="tar_a",
        export_tariff_id="tar_b",
        house_profile_id="",
        user_import_cent_kwh=30,
        user_export_cent_kwh=8,
        heating_system_ids={},
        import_cap_kw=None,
        import_cap_margin_kw=1.0,
        import_cap_mode="hard",
    ) == {"battery_ids": ["legacy"], "import_tariff_id": "tar_a", "export_tariff_id": "tar_b"}
    assert build_scenario_settings(
        battery_id="  ",
        import_tariff_id=USER_FIXED_TARIFF_ID,
        export_tariff_id="",
        house_profile_id="",
        import_cap_kw=0,
    ) == {"import_tariff_id": USER_FIXED_TARIFF_ID, "import_cap_kw": 0.0}
