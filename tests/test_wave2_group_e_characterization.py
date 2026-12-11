"""Characterization tests for the wave-2 complexity splits, group E (docs/dev/complexity-gate-15.md).

Inputs -> today's output for branches the existing tests do not reach. Pure refactor guard:
these were written and run green before the split.
"""
from __future__ import annotations

import json
import logging
import math  # noqa: F401  (NaN inputs)
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from runtime_store import ha_secrets_migrate as hsm
from runtime_store import idle_drain_learner as learner
from runtime_store import offline_demo_seed as seed
from runtime_store import power_interval_sampler as sampler
from runtime_store import savings_ledger_flex as slf
from runtime_store.history_chart_rows import (
    CHART_IST_BATTERY_KW_COLUMN,
    SLOT_PRESENT,
    _reconcile_history_battery_with_soc,
)
from runtime_store.migration.steps import netznutzung_split as nn
from runtime_store.migration.types import HANDOFF_USER_GRID_AREAS

# --- ha_secrets_migrate.migrate_ha_secrets_to_dotenv ----------------------------------------


@pytest.fixture
def tmp_dotenv(tmp_path: Path, monkeypatch) -> Path:
    """``.env`` under tmp_path only, never the real runtime/.env."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("EARNIE_DOTENV_PATH", str(tmp_path / ".env"))
    return tmp_path / ".env"


def _ha_config(**ha) -> dict:
    return {"ehal": {"backend": "ha", "ha": {**ha, "sign": {"x": "ehal"}}}}


def test_migrate_without_write_only_strips(tmp_dotenv: Path) -> None:
    out, changed = hsm.migrate_ha_secrets_to_dotenv(
        _ha_config(base_url="http://a", token="t"), write_dotenv=False
    )
    assert changed is True
    assert out == {"ehal": {"backend": "ha", "ha": {"sign": {"x": "ehal"}}}}
    assert not tmp_dotenv.exists()


@pytest.mark.parametrize("doc", [None, {}, {"ehal": "x"}, {"ehal": {"ha": []}}, _ha_config()])
def test_migrate_without_secrets_changes_nothing(tmp_dotenv: Path, doc) -> None:
    out, changed = hsm.migrate_ha_secrets_to_dotenv(doc)
    assert changed is False
    assert out == (doc if isinstance(doc, dict) else {})
    assert not tmp_dotenv.exists()


def test_migrate_empty_json_values_strip_without_write(tmp_dotenv: Path) -> None:
    out, changed = hsm.migrate_ha_secrets_to_dotenv(_ha_config(base_url="  ", token=None))
    assert changed is True
    assert out["ehal"]["ha"] == {"sign": {"x": "ehal"}}
    assert not tmp_dotenv.exists()


def test_migrate_writes_only_the_key_missing_in_env(tmp_dotenv: Path, caplog) -> None:
    tmp_dotenv.write_text("EHAL_HA_BASE_URL=http://env\n", encoding="utf-8")
    caplog.set_level(logging.INFO, logger=hsm.__name__)
    _out, changed = hsm.migrate_ha_secrets_to_dotenv(_ha_config(base_url="http://json", token="tok"))
    assert changed is True
    text = tmp_dotenv.read_text(encoding="utf-8")
    assert "http://env" in text and "http://json" not in text
    assert "tok" in text
    assert "migrate_ha_secrets_to_dotenv: wrote EHAL_HA_TOKEN to .env" in caplog.text


def test_migrate_env_has_both_keys_no_write(tmp_dotenv: Path, monkeypatch) -> None:
    tmp_dotenv.write_text("EHAL_HA_BASE_URL=http://env\nEHAL_HA_TOKEN=e\n", encoding="utf-8")
    calls = []
    monkeypatch.setattr(hsm, "upsert_dotenv_keys", lambda updates: calls.append(updates))
    _out, changed = hsm.migrate_ha_secrets_to_dotenv(_ha_config(base_url="http://json", token="tok"))
    assert changed is True  # the strip alone
    assert calls == []


def test_migrate_unreadable_env_counts_as_empty(tmp_dotenv: Path, monkeypatch) -> None:
    tmp_dotenv.write_text("EHAL_HA_BASE_URL=http://env\n", encoding="utf-8")

    def boom(_path):
        raise OSError("locked")

    calls = []
    monkeypatch.setattr(hsm, "read_ha_dotenv_file", boom)
    monkeypatch.setattr(hsm, "upsert_dotenv_keys", lambda updates: calls.append(dict(updates)))
    hsm.migrate_ha_secrets_to_dotenv(_ha_config(base_url="http://json", token="tok"))
    assert calls == [{"EHAL_HA_BASE_URL": "http://json", "EHAL_HA_TOKEN": "tok"}]
    assert list(calls[0]) == ["EHAL_HA_BASE_URL", "EHAL_HA_TOKEN"]


def test_migrate_missing_env_file_writes_both(tmp_dotenv: Path, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(hsm, "read_ha_dotenv_file", lambda _p: pytest.fail("not read"))
    monkeypatch.setattr(hsm, "upsert_dotenv_keys", lambda updates: calls.append(dict(updates)))
    hsm.migrate_ha_secrets_to_dotenv(_ha_config(token="tok"))
    assert calls == [{"EHAL_HA_TOKEN": "tok"}]


def test_migrate_write_error_is_logged_and_still_strips(tmp_dotenv: Path, monkeypatch, caplog) -> None:
    def boom(_updates):
        raise OSError("disk full")

    monkeypatch.setattr(hsm, "upsert_dotenv_keys", boom)
    caplog.set_level(logging.WARNING, logger=hsm.__name__)
    out, changed = hsm.migrate_ha_secrets_to_dotenv(_ha_config(base_url="http://json"))
    assert changed is True
    assert out["ehal"]["ha"] == {"sign": {"x": "ehal"}}
    assert "migrate_ha_secrets_to_dotenv: could not write .env: disk full" in caplog.text


# --- history_chart_rows._reconcile_history_battery_with_soc ---------------------------------

_PARAMS = {
    "battery_capacity_kwh": 5.0,
    "max_power_kw": 2.5,
    "efficiency": 0.92,
    "min_soc": 10.0,
    "max_soc": 100.0,
}
SOC = "Simulierter SoC (%)"


def _row(soc, ist):
    return {SOC: soc, CHART_IST_BATTERY_KW_COLUMN: ist}


def test_reconcile_single_row_returns_the_same_list() -> None:
    rows = [_row(40.0, -2.5)]
    assert _reconcile_history_battery_with_soc(rows, [SLOT_PRESENT], battery_params=_PARAMS) is rows


@pytest.mark.parametrize(
    "first,second,qualities,mean_usable",
    [
        (_row("x", -2.5), _row(50.0, 0.0), None, None),  # unparseable SoC
        (_row(42.0, "bad"), _row(50.0, 0.0), None, None),  # unparseable Ist
        (_row(math.nan, -2.5), _row(50.0, 0.0), None, None),
        (_row(42.0, math.nan), _row(50.0, 0.0), None, None),
        (_row(42.0, -2.5), _row(math.nan, 0.0), None, None),
        (_row(42.0, None), _row(50.0, 0.0), None, None),
        (_row(42.0, -2.5), _row(None, 0.0), None, None),
        (_row(42.0, -2.5), _row(50.0, 0.0), ["missing", SLOT_PRESENT], None),
        (_row(42.0, -2.5), _row(50.0, 0.0), [SLOT_PRESENT, "missing"], None),
        (_row(42.0, -2.5), _row(50.0, 0.0), None, [True]),
        (_row(42.0, 2.5), _row(50.0, 0.0), None, None),  # no contradiction
    ],
)
def test_reconcile_keeps_the_ist_value(first, second, qualities, mean_usable) -> None:
    qualities = qualities or [SLOT_PRESENT, SLOT_PRESENT]
    rows = [first, second]
    out = _reconcile_history_battery_with_soc(
        rows, qualities, mean_usable=mean_usable, battery_params=_PARAMS
    )
    assert out == [first, second]  # NaN objects compare equal by identity here
    assert out is not rows
    assert out[0] is not first
    assert out[0][CHART_IST_BATTERY_KW_COLUMN] is first[CHART_IST_BATTERY_KW_COLUMN]


def test_reconcile_short_mean_usable_list_and_string_numbers() -> None:
    rows = [_row("42", "-2.5"), _row("50", 0.0), _row(51.0, 1.0)]
    out = _reconcile_history_battery_with_soc(
        rows, [SLOT_PRESENT] * 3, mean_usable=[False], battery_params=_PARAMS
    )
    assert out[0][CHART_IST_BATTERY_KW_COLUMN] == pytest.approx(1.739, abs=0.05)
    assert out[1][CHART_IST_BATTERY_KW_COLUMN] == 0.0
    assert out[2][CHART_IST_BATTERY_KW_COLUMN] == 1.0


# --- idle_drain_learner.observe_sample -----------------------------------------------------

T0 = datetime(2026, 11, 21, 18, 0)


def _observe(path, minute, soc, kw=0.0, **kw_args):
    params = {"battery_id": "haus", "capacity_kwh": 15.0, "hold_power_kw": 0.1, "floor_soc_pct": 5.0}
    params.update(kw_args)
    sample = {"ts": (T0 + timedelta(minutes=minute)).isoformat(), "soc_percent": soc, "battery_kw": kw}
    return learner.observe_sample(sample, state_path=str(path), **params)


@pytest.mark.parametrize(
    "kwargs,sample,message",
    [
        ({"capacity_kwh": 0.0}, {"ts": T0.isoformat()}, "capacity_kwh must be > 0"),
        ({"hold_power_kw": -0.1}, {"ts": T0.isoformat()}, "hold_power_kw must be >= 0"),
        ({}, {"ts": "nonsense"}, "sample without valid ts"),
    ],
)
def test_observe_rejects_bad_input(tmp_path, kwargs, sample, message) -> None:
    params = {"battery_id": "haus", "capacity_kwh": 15.0, "hold_power_kw": 0.1, "floor_soc_pct": 5.0}
    params.update(kwargs)
    with pytest.raises(ValueError, match=message):
        learner.observe_sample(sample, state_path=str(tmp_path / "s.json"), **params)


def test_observe_without_soc_writes_nothing(tmp_path) -> None:
    path = tmp_path / "s.json"
    assert learner.observe_sample(
        {"ts": T0.isoformat(), "soc_percent": None},
        battery_id="haus",
        capacity_kwh=15.0,
        hold_power_kw=0.1,
        floor_soc_pct=5.0,
        state_path=str(path),
    ) is None
    assert not path.exists()


def _state(path) -> dict:
    return learner.load_state(str(path))


def test_observe_state_sequence(tmp_path) -> None:
    path = tmp_path / "s.json"
    assert _observe(path, 0, 12.0) is None
    first = _state(path)
    assert first["anchor"] is None
    assert first["last"] == {"ts": "2026-11-21T18:00:00", "soc": 12.0}
    # the same sample again: no change at all
    before = path.read_text(encoding="utf-8")
    assert _observe(path, 0, 11.0) is None
    assert path.read_text(encoding="utf-8") == before
    # a drop: anchor, down, idle
    assert _observe(path, 10, 11.0) is None
    assert _state(path)["anchor"] == {"ts": "2026-11-21T18:10:00", "soc": 11.0, "down": True, "idle": True}
    # not idle afterwards: the anchor stays but is no longer idle
    assert _observe(path, 11, 11.0, kw=1.0) is None
    assert _state(path)["anchor"]["idle"] is False
    # next drop half a minute later: no episode (anchor not idle), new anchor
    assert _observe(path, 11.5, 10.0) is None
    assert _state(path)["anchor"] == {"ts": "2026-11-21T18:11:30", "soc": 10.0, "down": True, "idle": True}
    # a gap too long resets anchor and last
    gap_min = learner.MAX_SAMPLE_GAP_SEC / 60.0 + 100
    assert _observe(path, 11.5 + gap_min, 9.0) is None
    state = _state(path)
    assert state["anchor"] is None
    # time going back resets too
    assert _observe(path, 50, 8.0) is None
    assert _state(path)["anchor"] is None
    # a rise: anchor up
    assert _observe(path, 51, 9.0) is None
    assert _state(path)["anchor"]["down"] is False


def test_observe_other_battery_resets_the_state(tmp_path) -> None:
    path = tmp_path / "s.json"
    _observe(path, 0, 12.0)
    _observe(path, 10, 11.0)
    state = _state(path)
    state["unsupported"] = "x"
    state["episodes"] = [{"drain_kw": 1.0}]
    path.write_text(json.dumps(state), encoding="utf-8")
    _observe(path, 10.5, 11.0, battery_id="other")
    state = _state(path)
    assert state["battery_id"] == "other"
    assert state["anchor"] is None
    assert state.get("episodes") in (None, [])
    assert "unsupported" not in state


def test_observe_episode_and_floor(tmp_path) -> None:
    path = tmp_path / "s.json"
    for minute in range(0, 11):
        _observe(path, minute, 12.0 if minute < 10 else 11.0)
    minute = 10.5
    while minute < 82:
        _observe(path, minute, 11.0)
        minute += 0.5
    episode = _observe(path, 82, 10.0)
    assert episode is not None
    assert episode["drain_kw"] == pytest.approx(0.125)
    assert _state(path)["episodes"] == [episode]
    # the same pattern ending at the floor: no episode
    path2 = tmp_path / "s2.json"
    for minute in range(0, 11):
        _observe(path2, minute, 12.0 if minute < 10 else 11.0, floor_soc_pct=10.0)
    minute = 10.5
    while minute < 82:
        _observe(path2, minute, 11.0, floor_soc_pct=10.0)
        minute += 0.5
    assert _observe(path2, 82, 10.0, floor_soc_pct=10.0) is None


# --- netznutzung_split.apply / _split_profile ----------------------------------------------


def _docs(profiles, **extra) -> dict:
    docs = {"house_profiles.json": {"profiles": profiles}}
    docs.update(extra)
    return docs


def test_apply_on_list_profiles_and_non_dict_track_docs() -> None:
    profiles = [
        {"id": "a", "netznutzung": {"area_id": None, "base_cent_kwh": 5.0}, "land": "at"},
        {"id": "b", "netznutzung": {"area_id": "AT-1", "power_metering": "x"}},
        {"id": " ", "netznutzung": None},
        "not a profile",
    ]
    docs = _docs(profiles, **{"config.json": "broken"})
    result = nn.apply(docs, {})
    assert result.blockers == ()
    house = result.docs["house_profiles.json"]
    assert house["profiles"][0]["netznutzung"] == {
        "area_id": "user_a",
        "power_metering": "unmetered_power",
        "quarter_hour_meter": True,
        "include_status": ["verordnet"],
    }
    assert house["profiles"][1] == profiles[1]
    assert result.changed_files == ("house_profiles.json",)
    handed = result.docs[HANDOFF_USER_GRID_AREAS]["areas"]
    assert [area["id"] for area in handed] == ["user_a"]
    assert docs["house_profiles.json"]["profiles"][0]["netznutzung"]["area_id"] is None


def test_apply_dry_run_and_existing_handoff() -> None:
    profiles = {
        "p": {"netznutzung": {"area_id": None}},
        "q": {"netznutzung": {"area_id": None, "base_cent_kwh": 2.0}},
    }
    docs = _docs(profiles, **{HANDOFF_USER_GRID_AREAS: {"areas": [{"id": "old"}]}})
    result = nn.apply(docs, {})
    assert result.docs["house_profiles.json"]["profiles"]["p"] == {"netznutzung": {"area_id": None}}
    assert [a["id"] for a in result.docs[HANDOFF_USER_GRID_AREAS]["areas"]] == ["old", "user_q"]


def test_apply_answers_catalog_own_and_unknown() -> None:
    profiles = {"p": {"label": "Haus", "netznutzung": None}}
    grid = {"grid_fees.json": {"areas": [{"id": "AT-9"}]}}
    catalog = nn.apply(_docs(profiles, **grid), {nn.question_id("p"): " AT-9 "})
    assert catalog.docs["house_profiles.json"]["profiles"]["p"]["netznutzung"]["area_id"] == "AT-9"
    assert HANDOFF_USER_GRID_AREAS not in catalog.docs
    own = nn.apply(_docs(profiles, **grid), {nn.question_id("p"): "user_p"})
    assert own.docs[HANDOFF_USER_GRID_AREAS]["areas"][0]["id"] == "user_p"
    existing = nn.apply(
        _docs(profiles, **grid, **{"user_grid_fees.json": {"areas": [{"id": "user_p"}]}}),
        {nn.question_id("p"): "user_p"},
    )
    assert HANDOFF_USER_GRID_AREAS not in existing.docs
    docs = _docs(profiles, **grid)
    bad = nn.apply(docs, {nn.question_id("p"): "nope"})
    assert bad.docs is docs
    assert bad.changed_files == ()
    assert len(bad.blockers) == 1
    assert bad.blockers[0].message_de == (
        "Unbekannte Antwort 'nope' für dm5.netznutzung_split.area_id:p (erlaubt: AT-9, user_p)."
    )


def test_split_profile_dry_run_returns_nothing() -> None:
    profile = {"netznutzung": {"area_id": None}}
    assert nn._split_profile("p", profile, {}, {}) == (None, None)
    assert profile == {"netznutzung": {"area_id": None}}


def test_apply_without_house_doc() -> None:
    result = nn.apply({"config.json": {"x": 1}}, {})
    assert result.changed_files == ("config.json",)


# --- offline_demo_seed._first_fixed_export_id / _fill_empty_refs ---------------------------


@pytest.mark.parametrize(
    "exports,expected",
    [
        ([], ""),
        (["x", {"id": "", "type": "fixed", "k_push_cent": 1}], ""),
        (["x", {"id": "fixed_37ct", "type": "fixed", "k_push_cent": 1}], "fixed_37ct"),
        ([{"id": "a", "type": "fixed", "k_push_cent": 1}, {"id": "fixed_37ct", "type": "fixed", "k_push_cent": 2}], "fixed_37ct"),
        ([{"id": "a", "type": "fixed", "k_push_cent": 1}, {"id": "fixed_37ct", "type": "spot"}], "a"),
        ([{"id": "spot"}, {"id": " ", "type": "fixed", "k_push_cent": 1}, {"id": "b", "type": "fixed", "k_push_cent": 1}], "b"),
        ([{"id": "spot", "type": "spot"}, {"id": "c", "type": "fixed"}], "spot"),
        ([{"id": "a", "type": "fixed", "k_push_cent": 0}], "a"),
        (["x", {"id": "fixed_37ct", "type": "fixed"}, {"id": "fixed_37ct", "type": "fixed", "k_push_cent": 1}], "fixed_37ct"),
        ([{"id": "", "type": "fixed", "k_push_cent": 1}], ""),
    ],
)
def test_first_fixed_export_id(exports, expected) -> None:
    assert seed._first_fixed_export_id(exports) == expected


@pytest.mark.parametrize(
    "settings,defaults,filled,after",
    [
        (
            {"battery_ids": [], "import_tariff_id": "", "battery_id": "old"},
            {"battery_ids": ["b"], "import_tariff_id": "i", "export_tariff_id": "e", "house_profile_id": "h", "pv_system_ids": ["pv"]},
            ["battery_ids", "import_tariff_id", "export_tariff_id", "house_profile_id", "pv_system_ids"],
            {"battery_ids": ["b"], "import_tariff_id": "i", "export_tariff_id": "e", "house_profile_id": "h", "pv_system_ids": ["pv"]},
        ),
        (
            {"battery_ids": ["x"], "import_tariff_id": "keep", "pv_system_ids": [" "]},
            {"battery_ids": [], "import_tariff_id": "i", "export_tariff_id": "", "pv_system_ids": []},
            [],
            {"battery_ids": ["x"], "import_tariff_id": "keep", "pv_system_ids": [" "]},
        ),
        (
            {},
            {"battery_ids": [], "house_profile_id": "h"},
            ["house_profile_id"],
            {"house_profile_id": "h"},
        ),
    ],
)
def test_fill_empty_refs(settings, defaults, filled, after) -> None:
    assert seed._fill_empty_refs(settings, defaults) == filled
    assert settings == after
    assert list(settings) == list(after)


# --- power_interval_sampler._default_read_energy -------------------------------------------


class _Env:
    """Patch the modules ``_default_read_energy`` imports."""

    def __init__(self, monkeypatch):
        import config
        from integrations import ehal_live, ha_meter_energy, loxone_meter_energy

        self.mp = monkeypatch
        self.wrapped = []
        monkeypatch.setattr(
            sampler,
            "_with_import_push_time",
            lambda readings, import_id: self.wrapped.append((readings, import_id)) or ("wrapped", readings, import_id),
        )
        self.ehal_live = ehal_live
        self.ha = ha_meter_energy
        self.lox = loxone_meter_energy
        self.config = config
        monkeypatch.setattr(sampler, "_HA_PUSH_ID_WARNED", False)

    def backend(self, *, ha=False, network=False, name="loxone"):
        self.mp.setattr(self.ehal_live, "is_ha_backend", lambda: ha)
        self.mp.setattr(self.ehal_live, "is_ehal_network_backend", lambda: network)
        self.mp.setattr(self.config, "get", lambda key, *a, **k: name if key == "EHAL_BACKEND" else None)


def test_default_read_energy_ha_with_push_id(monkeypatch) -> None:
    env = _Env(monkeypatch)
    env.backend(ha=True)
    monkeypatch.setattr(env.ha, "read_ha_plant_energy", lambda: {"grid": {"total": 1.0}})
    adapter = types.SimpleNamespace(cfg=types.SimpleNamespace(push_read_qids={env.lox.FIELD_GRID_IMPORT: "q1"}))
    monkeypatch.setattr(env.ehal_live, "get_ha_adapter", lambda: adapter)
    assert sampler._default_read_energy() == ("wrapped", {"grid": {"total": 1.0}}, "q1")
    adapter.cfg.push_read_qids = None
    assert sampler._default_read_energy() == ("wrapped", {"grid": {"total": 1.0}}, None)


@pytest.mark.parametrize("readings", [None, {}])
def test_default_read_energy_ha_empty_readings(monkeypatch, readings) -> None:
    env = _Env(monkeypatch)
    env.backend(ha=True)
    monkeypatch.setattr(env.ha, "read_ha_plant_energy", lambda: readings)
    assert sampler._default_read_energy() is readings
    assert env.wrapped == []


def test_default_read_energy_ha_read_fails(monkeypatch) -> None:
    env = _Env(monkeypatch)
    env.backend(ha=True)

    def boom():
        raise RuntimeError("down")

    monkeypatch.setattr(env.ha, "read_ha_plant_energy", boom)
    assert sampler._default_read_energy() is None


def test_default_read_energy_ha_adapter_fails_warns_once(monkeypatch, caplog) -> None:
    env = _Env(monkeypatch)
    env.backend(ha=True)
    readings = {"grid": {"total": 1.0}}
    monkeypatch.setattr(env.ha, "read_ha_plant_energy", lambda: readings)

    def boom():
        raise RuntimeError("no adapter")

    monkeypatch.setattr(env.ehal_live, "get_ha_adapter", boom)
    caplog.set_level(logging.DEBUG, logger=sampler.__name__)
    assert sampler._default_read_energy() is readings
    assert sampler._default_read_energy() is readings
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "nicht verfügbar (no adapter)" in warnings[0].getMessage()
    assert sampler._HA_PUSH_ID_WARNED is True


@pytest.mark.parametrize("network,name", [(True, "loxone"), (False, "openems"), (False, "HA ")])
def test_default_read_energy_other_backends(monkeypatch, network, name) -> None:
    env = _Env(monkeypatch)
    env.backend(network=network, name=name)
    assert sampler._default_read_energy() is None
    assert env.wrapped == []


@pytest.mark.parametrize("name", ["", "Loxone", " none ", None])
def test_default_read_energy_loxone(monkeypatch, name) -> None:
    env = _Env(monkeypatch)
    env.backend(name=name)
    monkeypatch.setattr(env.lox, "load_live_plant", lambda: "plant")
    monkeypatch.setattr(env.lox, "read_plant_energy_readings", lambda plant: {"pv": {"total": 2.0}})
    monkeypatch.setattr(env.lox, "load_live_profile_consumers", lambda: ["c"])
    monkeypatch.setattr(env.lox, "read_flex_energy_readings", lambda consumers: {"ev": {"total": 3.0}})
    from ehal.qualified_ids import qualified_plant_id

    out = sampler._default_read_energy()
    assert out == (
        "wrapped",
        {"pv": {"total": 2.0}, "flex": {"ev": {"total": 3.0}}},
        qualified_plant_id(env.lox.FIELD_GRID_IMPORT),
    )
    assert list(out[1]) == ["pv", "flex"]


def test_default_read_energy_loxone_failures_and_empty(monkeypatch) -> None:
    env = _Env(monkeypatch)
    env.backend()

    def boom(*_a):
        raise RuntimeError("x")

    monkeypatch.setattr(env.lox, "load_live_plant", boom)
    monkeypatch.setattr(env.lox, "load_live_profile_consumers", lambda: [])
    monkeypatch.setattr(env.lox, "read_flex_energy_readings", lambda consumers: {})
    assert sampler._default_read_energy()[1] is None
    monkeypatch.setattr(env.lox, "load_live_plant", lambda: "p")
    monkeypatch.setattr(env.lox, "read_plant_energy_readings", lambda plant: None)
    monkeypatch.setattr(env.lox, "load_live_profile_consumers", boom)
    assert sampler._default_read_energy()[1] is None


def test_default_read_energy_import_failure(monkeypatch) -> None:
    _Env(monkeypatch)
    monkeypatch.setitem(sys.modules, "integrations.loxone_meter_energy", None)
    assert sampler._default_read_energy() is None


# --- power_interval_sampler.finalize_closed_interval ---------------------------------------


def _sample(ts: datetime, pv: float, *, utc: datetime | None = None) -> dict:
    sample = {"ts": ts.isoformat(timespec="seconds"), "pv_kw": pv, "grid_kw": 0.2, "battery_kw": 0.0,
              "house_kw": 1.0, "baseload_kw": 0.5, "flex_sum_kw": 0.0}
    if utc is not None:
        sample["ts_utc"] = utc.isoformat()
    return sample


def test_finalize_prunes_wall_clock_samples_and_anchors(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    start = datetime(2026, 9, 14, 13, 0)
    samples = [
        _sample(start - timedelta(minutes=20), 9.0),
        _sample(start + timedelta(minutes=1), 1.0),
        _sample(start + timedelta(minutes=2), 3.0),
        {"ts": "garbage", "pv_kw": 5.0},
        _sample(start + timedelta(minutes=16), 7.0),
    ]
    state = sampler._empty_state()
    state["samples"] = samples
    state["energy_anchors"] = {
        (start - timedelta(minutes=15)).isoformat(): {"pv": 1.0},
        (start + timedelta(minutes=15)).isoformat(): {"pv": 2.0},
        "not a time": {"pv": 3.0},
    }
    path.write_text(json.dumps(state), encoding="utf-8")
    closed = sampler.finalize_closed_interval(
        start, state_path=str(path), read_energy=lambda: None, now=start + timedelta(minutes=15)
    )
    assert closed["sample_count"] == 2
    assert closed["pv_kw"] == 2.0
    assert "interval_start_utc" in closed
    after = json.loads(path.read_text(encoding="utf-8"))
    assert [s.get("ts") for s in after["samples"]] == ["garbage", samples[4]["ts"]]
    assert list(after["energy_anchors"]) == [(start + timedelta(minutes=15)).isoformat(), "not a time"]


def test_finalize_aware_start_matches_by_instant(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    start_utc = datetime(2026, 9, 14, 11, 0, tzinfo=timezone.utc)
    local = datetime(2026, 9, 14, 13, 0)
    state = sampler._empty_state()
    state["samples"] = [
        _sample(local + timedelta(minutes=1), 2.0, utc=start_utc + timedelta(minutes=1)),
        _sample(local + timedelta(minutes=2), 4.0, utc=start_utc + timedelta(minutes=2)),
        _sample(local + timedelta(minutes=16), 8.0, utc=start_utc + timedelta(minutes=16)),
        _sample(local - timedelta(minutes=1), 8.0, utc=start_utc - timedelta(minutes=1)),
    ]
    path.write_text(json.dumps(state), encoding="utf-8")
    aware_start = start_utc.astimezone(timezone(timedelta(hours=2)))
    closed = sampler.finalize_closed_interval(aware_start, state_path=str(path), read_energy=lambda: None)
    assert closed["sample_count"] == 2
    assert closed["pv_kw"] == 3.0
    assert closed["interval_start"] == "2026-09-14T13:00:00"
    assert closed["interval_start_utc"].startswith("2026-09-14T11:00:00")
    after = json.loads(path.read_text(encoding="utf-8"))
    assert [s["pv_kw"] for s in after["samples"]] == [8.0]


def test_finalize_without_matching_samples_keeps_the_file(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    state = sampler._empty_state()
    state["samples"] = [_sample(datetime(2026, 9, 14, 12, 0), 1.0)]
    path.write_text(json.dumps(state), encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    assert sampler.finalize_closed_interval(datetime(2026, 9, 14, 13, 0), state_path=str(path)) is None
    assert path.read_text(encoding="utf-8") == before


# --- savings_ledger_flex.consumer_windows --------------------------------------------------

_DAY = datetime(2026, 7, 14, 6, 0)
_STARTS = [_DAY + timedelta(minutes=15 * i) for i in range(96)]


def test_consumer_windows_rejects_aware_times() -> None:
    with pytest.raises(ValueError, match="naive local times"):
        slf.consumer_windows({"id": "x"}, [datetime(2026, 1, 1, tzinfo=timezone.utc)], logged_native=None)


def test_consumer_windows_plain_consumer() -> None:
    windows = slf.consumer_windows({"id": "x"}, _STARTS, logged_native=None)
    assert windows == slf.ConsumerWindows(enable_slots=None, native_slots=None, native_source=None)


@pytest.mark.parametrize(
    "fallback,logged,native,source",
    [
        ({"native_start_hour": 10}, None, None, None),
        ({}, None, None, None),
        ({"native_start_hour": 10, "native_duration_hours": 1}, {"native_start_hour": 7, "native_duration_hours": 0.5},
         frozenset({4, 5, 6, 7}), slf.NATIVE_SOURCE_LOG),  # whole hour 07:xx
    ],
)
def test_consumer_windows_filter_sources(fallback, logged, native, source) -> None:
    flt = {"id": "pool", "filter_schedule": {"enabled": True, "config_fallback": fallback}}
    windows = slf.consumer_windows(flt, _STARTS, logged_native=logged)
    assert windows.native_slots == native
    assert windows.native_source == source
    assert windows.enable_slots is None
