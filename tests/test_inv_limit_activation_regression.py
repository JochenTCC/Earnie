"""The activated AC limit of an inverter is written on every backend."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import config
from integrations import ehal_live, ehal_live_release
from integrations.ehal_live_inv import curtailed_limits_kw
from integrations.ehal_write import clear_published_for_tests, load_published, write_field
from optimizer.export_power_limit import EXPORT_LIMIT_UNCONSTRAINED_W

FIELD = "inv.wr_main.set_inv_ac_power_limit"
COMPONENTS = Path(__file__).parent / "fixtures" / "backtesting" / "components.json"
RATED_KW = 8.0
# published value per W
WIRE = {"loxone": 0.001, "ha": 1.0, "mqtt": 1.0}
PUSHED = sorted(WIRE)


class Plant:
    """One hybrid inverter with 6 kW of forecast PV; the adapters and the ledger are the real ones."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._path = tmp_path / "components.json"
        self._patch = monkeypatch
        self.values = {
            "EHAL_BACKEND": "ha",
            "EHAL_HA_BASE_URL": "http://ha.invalid",
            "EHAL_HA_TOKEN": "t",
        }
        monkeypatch.setenv("EARNIE_COMPONENTS_PATH", str(self._path))

    def use(
        self, backend: str, bindings: dict[str, str], *, control: str = "full", rated_kw: float | None = RATED_KW
    ) -> None:
        self.values["EHAL_BACKEND"] = backend
        doc = json.loads(COMPONENTS.read_text(encoding="utf-8"))
        inverter = doc["inverters"][0]
        inverter.update(ehal_bindings=bindings, control=control)
        if rated_kw is not None:
            inverter["max_ac_power_kw"] = rated_kw
        self._path.write_text(json.dumps(doc), encoding="utf-8")
        pv = [{"id": "test_pv", "inverter_id": "wr_main", "pv_kwp": 6.0}]
        self._patch.setattr(config, "_planning_inverters", [inverter], raising=False)
        self._patch.setattr(config, "_planning_pv_systems", pv, raising=False)

    @staticmethod
    def write(curtail_kw: float) -> tuple[object, list[dict]]:
        return ehal_live.write_inv_ac_limits_from_plan(
            plant_curtail_kw=curtail_kw,
            matrix_row={"expected_p_pv_by_system": {"test_pv": 6.0}},
        )


@pytest.fixture
def plant(tmp_path, monkeypatch) -> Plant:
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    clear_published_for_tests()
    monkeypatch.setattr("integrations.ehal_transport.setpoint_link_error", lambda: None)
    state = Plant(tmp_path, monkeypatch)
    real_get = config.get
    monkeypatch.setattr(
        config, "get", lambda key, *a, **kw: state.values[key] if key in state.values else real_get(key, *a, **kw)
    )
    yield state
    clear_published_for_tests()


@pytest.mark.parametrize("backend", PUSHED)
def test_an_activated_limit_is_lowered_and_released(plant, backend) -> None:
    plant.use(backend, {FIELD: ""})
    error, rows = plant.write(2.0)
    assert error is None
    name = "io_name" if backend == "loxone" else "field"
    assert [(row[name], row["success"]) for row in rows] == [(FIELD, True)]
    lowered = load_published()[FIELD] / WIRE[backend]
    assert lowered == pytest.approx((6.0 * 0.97 - 2.0) * 1000.0)
    plant.write(0.0)
    assert load_published() == {FIELD: pytest.approx(RATED_KW * 1000.0 * WIRE[backend])}


def test_ehal_com_shows_the_limit_sent_to_loxone(plant) -> None:
    from ui.loxone_debug import build_write_rows_from_trace

    plant.use("loxone", {FIELD: ""})
    _error, rows = plant.write(0.0)
    shown = build_write_rows_from_trace(rows, expected_fields=[FIELD])
    assert [(row["EHAL-Feld"], row["Erfolg"], row["Meldung"]) for row in shown] == [(FIELD, "Ja", "")]


@pytest.mark.parametrize("backend", PUSHED)
@pytest.mark.parametrize(
    ("bindings", "control"),
    [({}, "full"), ({"inv.wr_main.sens_inv_power_pv": ""}, "full"), ({FIELD: ""}, "read_only")],
)
def test_no_limit_without_activation_or_control(plant, backend, bindings, control) -> None:
    plant.use(backend, bindings, control=control)
    assert plant.write(2.0) == (None, [])
    assert load_published() == {}


@pytest.mark.parametrize("backend", PUSHED)
def test_silent_mode_releases_a_lowered_limit(plant, backend) -> None:
    plant.use(backend, {FIELD: ""})
    write_field(FIELD, 500.0 * WIRE[backend])
    ehal_live_release.release_setpoints("Test")
    assert load_published()[FIELD] == pytest.approx(RATED_KW * 1000.0 * WIRE[backend])


@pytest.mark.parametrize(
    ("address", "written"),
    [("", False), ("pvInverter0", False), ("pvInverter0/", False), ("pvInverter0/ActivePowerLimit", True)],
)
def test_openems_needs_a_component_and_a_channel(plant, monkeypatch, address, written) -> None:
    sent: list[dict] = []

    class Adapter:
        def write_mapped_fields(self, fields):
            sent.append(fields)

    plant.use("openems", {FIELD: address})
    monkeypatch.setattr(ehal_live, "get_network_adapter", Adapter)
    monkeypatch.setattr(ehal_live, "build_ehal_write_records", lambda *_a, **_k: [])
    plant.write(0.0)
    assert sent == ([{FIELD: RATED_KW * 1000.0}] if written else [])


# --- the maximum AC power is not set


@pytest.mark.parametrize("control", ["full", "limits_only", "read_only"])
def test_without_a_maximum_the_battery_may_discharge_on_top_of_the_pv(plant, monkeypatch, control) -> None:
    battery = {"id": "b", "inverter_id": "wr_main", "control": control, "max_discharge_power_kw": 5.0}
    monkeypatch.setattr(config, "get_battery_params_list", lambda: [battery])
    plant.use("ha", {FIELD: ""}, rated_kw=None)
    plant.write(0.0)
    assert load_published()[FIELD] == pytest.approx((6.0 + 5.0) * 1000.0)


# --- Earnie no longer controls the inverter


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


NOT_CONTROLLED = [({FIELD: ""}, "read_only"), ({}, "full")]


@pytest.mark.parametrize("backend", PUSHED)
@pytest.mark.parametrize(("bindings", "control"), NOT_CONTROLLED)
def test_a_limit_that_is_not_renewed_is_released_once_and_dropped(plant, monkeypatch, backend, bindings, control) -> None:
    fetched = {"yes": False}
    monkeypatch.setattr("integrations.ehal_write.fetched_since_published", lambda *_a: fetched["yes"])
    plant.use(backend, {FIELD: ""})
    plant.write(5.0)
    assert curtailed_limits_kw() == {"wr_main": pytest.approx(6.0 * 0.97 - 5.0)}
    plant.use(backend, bindings, control=control)
    plant.write(5.0)
    assert curtailed_limits_kw() == {}
    ehal_live_release.release_not_renewed(_now())
    rated = {FIELD: pytest.approx(RATED_KW * 1000.0 * WIRE[backend])}
    assert load_published() == rated
    ehal_live_release.release_not_renewed(_now())
    assert load_published() == rated, "the hub has not read the release yet"
    fetched["yes"] = True
    ehal_live_release.release_not_renewed(_now())
    assert load_published() == {}


@pytest.mark.parametrize("backend", PUSHED)
def test_a_limit_of_this_cycle_stays(plant, backend) -> None:
    plant.use(backend, {FIELD: ""})
    mark = _now()
    plant.write(5.0)
    lowered = load_published()
    ehal_live_release.release_not_renewed(mark)
    assert load_published() == lowered


@pytest.mark.parametrize("backend", PUSHED)
@pytest.mark.parametrize(("bindings", "control"), NOT_CONTROLLED)
def test_silent_mode_releases_the_limit_of_an_inverter_no_longer_controlled(plant, backend, bindings, control) -> None:
    plant.use(backend, {FIELD: ""})
    plant.write(5.0)
    plant.use(backend, bindings, control=control)
    ehal_live_release.release_setpoints("Test")
    assert load_published() == {FIELD: pytest.approx(RATED_KW * 1000.0 * WIRE[backend])}


@pytest.mark.parametrize("backend", PUSHED)
def test_the_limit_of_a_removed_inverter_is_lifted(plant, monkeypatch, backend) -> None:
    plant.use(backend, {FIELD: ""})
    plant.write(5.0)
    monkeypatch.setattr(config, "_planning_inverters", [], raising=False)
    ehal_live_release.release_not_renewed(_now())
    assert load_published() == {FIELD: pytest.approx(EXPORT_LIMIT_UNCONSTRAINED_W * WIRE[backend])}


# --- PV on several inverters


@pytest.fixture
def two_inverters(plant, monkeypatch) -> Plant:
    """A second PV inverter; battery and wallbox writers are stubs."""
    real_use = plant.use

    def use(backend: str, bindings: dict[str, str]) -> None:
        real_use(backend, bindings)
        second = {**config._planning_inverters[0], "id": "wr_garage", "ehal_bindings": {}}
        monkeypatch.setattr(config, "_planning_inverters", [*config._planning_inverters, second], raising=False)
        systems = [*config._planning_pv_systems, {"id": "garage", "inverter_id": "wr_garage", "pv_kwp": 3.0}]
        monkeypatch.setattr(config, "_planning_pv_systems", systems, raising=False)

    monkeypatch.setattr(plant, "use", use)
    monkeypatch.setattr(ehal_live, "_startup_ess_limit_telemetry", lambda _params: None)
    monkeypatch.setattr(ehal_live, "write_ess_setpoints_from_control", lambda *_a, **_k: (None, []))
    monkeypatch.setattr(ehal_live, "write_evcs_max_current_from_consumers", lambda *_a, **_k: (None, []))
    monkeypatch.setattr(ehal_live, "write_huawei_modbus_states", lambda *_a, **_k: [])
    monkeypatch.setattr(ehal_live, "write_flexible_consumer_states", lambda *_a, **_k: [])
    monkeypatch.setattr("integrations.ehal_live_ess_min_soc.plan_startup_cycle_logged", lambda: None)
    return plant


@pytest.mark.parametrize("step", ["start", "silent", "no_cycle", "stop"])
@pytest.mark.parametrize("backend", PUSHED)
def test_start_and_release_need_no_forecast_per_pv_system(two_inverters, monkeypatch, backend, step) -> None:
    from integrations import ehal_live_startup

    two_inverters.use(backend, {FIELD: ""})
    write_field(FIELD, 500.0 * WIRE[backend])
    now = [0.0]
    release = ehal_live_release.SetpointRelease(clock=lambda: now[0])
    monkeypatch.setattr(ehal_live_release, "silent_now", lambda: step == "silent")
    monkeypatch.setattr(ehal_live_release.SetpointRelease, "_no_permission", staticmethod(lambda: False))
    if step == "start":
        name = "loxone" if backend == "loxone" else "network"
        getattr(ehal_live_startup, f"_push_safe_setpoints_{name}")()
    elif step == "stop":
        assert release.release_before_stop()
    else:
        now[0] = 0.0 if step == "silent" else 21 * 60.0
        release.tick()
    assert load_published() == {FIELD: pytest.approx(RATED_KW * 1000.0 * WIRE[backend])}


def test_openems_starts_with_two_pv_inverters(two_inverters, monkeypatch) -> None:
    from integrations import ehal_live_startup

    sent: list[dict] = []

    class Adapter:
        def write_mapped_fields(self, fields):
            sent.append(fields)

    two_inverters.use("openems", {FIELD: "pvInverter0/ActivePowerLimit"})
    monkeypatch.setattr(ehal_live, "get_network_adapter", Adapter)
    monkeypatch.setattr(ehal_live, "build_ehal_write_records", lambda *_a, **_k: [])
    ehal_live_startup._push_safe_setpoints_network()
    assert sent == [{FIELD: RATED_KW * 1000.0}]


def test_curtailment_is_split_over_two_inverters(two_inverters) -> None:
    both = {"test_pv": 6.0, "garage": 3.0}
    two_inverters.use("ha", {FIELD: ""})
    ehal_live.write_inv_ac_limits_from_plan(
        plant_curtail_kw=2.0, matrix_row={"expected_p_pv_by_system": both}
    )
    assert load_published() == {FIELD: pytest.approx((6.0 * 0.97 - 2.0) * 1000.0)}


def test_curtailment_without_a_forecast_per_pv_system_fails_loudly(two_inverters) -> None:
    two_inverters.use("ha", {FIELD: ""})
    with pytest.raises(ValueError, match="expected_p_pv_by_system"):
        ehal_live.write_inv_ac_limits_from_plan(plant_curtail_kw=2.0, matrix_row={"expected_p_pv": 9.0})
    assert load_published() == {}
