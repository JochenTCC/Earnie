"""State and plan on the broker: only with the switch, valid, never old ones as current."""
from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import config
from ehal.validate import EhalValidationError, validate_mqtt_state
from integrations import ehal_live, mqtt_link, mqtt_retained, mqtt_state, mqtt_state_payload
from integrations.mqtt_contract import STATE_DOCUMENTS
from integrations.mqtt_link import LinkHandlers, MqttLink
from integrations.mqtt_setpoints import SetpointPublisher
from integrations.mqtt_state import RUN_ABORTED, RUN_FAILED, RUN_OK, StateBoard, StatePublisher
from integrations.mqtt_state_places import RECORD_FILENAME
from integrations.mqtt_status import LinkReport, load_mqtt_status
from live_cycle import persist
from optimizer.sim_chart_rows import sync_chart_row_netzbezug
from runtime_store import savings_ledger as sl
from runtime_store.live_optimization_debug import NO_PLAN_AUTOMATIK, NO_PLAN_FORECAST_FAILED
from settings.mqtt_settings import MqttSettings
from tests.mqtt_test_broker import TestBroker

VIENNA = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 12, 28, 9, 0, 4, tzinfo=timezone.utc)
CONSUMERS = [
    {"id": "car", "name": "Auto von Erika Muster", "type": "ev"},
    {"id": "wp", "name": "Wärmepumpe", "type": "thermal_annual"},
]
BATTERY = [{"id": "house", "battery_capacity_kwh": 10.0}]
NO_SAVINGS = {
    "schema": "earnie/savings/1", "status": "not_started", "currency": "EUR",
    "baseline": mqtt_state_payload.BASELINE, "total": None, "today": None,
}
TOPICS = {f"earnie/{name}" for name in STATE_DOCUMENTS}


def _until(condition, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.02)


def _row(start: datetime, **values) -> dict:
    row = {
        "slot_datetime": start.isoformat(), "PV-Prognose (kW)": 1.0, "Verbrauch-Prognose (kW)": 0.4,
        "Geplante Batterie-Aktion (kW)": 2.5, "Netzbezug (kW)": 13.24, "Simulierter SoC (%)": 42.04,
        "Auto von Erika Muster (kW)": 11.0, "Wärmepumpe (kW)": 0.336,
        "Strompreis (Cent/kWh)": 30.0, "Steuerbefehl": "Zwangsladen (2.5 kW)",
    }
    return {**row, **values}


def _snapshot(slots: int = 3) -> dict:
    first = datetime(2026, 12, 28, 10, 0, tzinfo=VIENNA)
    return {"simulation_rows": [_row(first + timedelta(minutes=15 * i)) for i in range(slots)]}


def _run(**values) -> dict:
    run = {
        "mode": 1, "target_power_kw": 2.5, "battery_plan_kw": 2.5, "ehal_writes": [],
        "consumer_powers_kw": {"car": 11.0, "wp": 0.336}, "consumer_pv_follow": {"car": 1},
        "charging_contexts": {}, "flex_live_kw": None,
    }
    return {**run, **values}


class Time:
    """Clock and wall time that the test moves on."""

    def __init__(self) -> None:
        self.passed = 0.0

    def clock(self) -> float:
        return self.passed

    def now(self) -> datetime:
        return NOW + timedelta(seconds=self.passed)


@pytest.fixture
def plant(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    for name, value in (("RETRY_MIN_S", 0.05), ("RETRY_MAX_S", 0.2), ("RETAINED_WAIT_S", 0.2),
                        ("POLL_S", 0.02), ("CONFIRM_POLL_S", 0.02)):
        monkeypatch.setattr(mqtt_link, name, value)
    monkeypatch.setattr(mqtt_retained, "CHECK_S", 0.0)
    block = {"host": "broker", "port": 1883, "publish_state": True}
    state = SimpleNamespace(
        time=Time(), mode="controlling", failed=False, savings=NO_SAVINGS, backend="mqtt",
        batteries=BATTERY, block=block, tmp=tmp_path,
    )
    state.new_board = lambda: StateBoard(
        clock=state.time.clock, now=state.time.now, zone=lambda: VIENNA, mode=lambda: state.mode,
        setpoint_failed=lambda: state.failed, savings=lambda _now: state.savings,
    )
    state.board = state.new_board()
    real_get = config.get
    values = {"EHAL_BACKEND": lambda: state.backend, "EHAL_MQTT": lambda: state.block}
    monkeypatch.setattr(
        config, "get",
        lambda key, *a, **kw: values[key]() if key in values else real_get(key, *a, **kw),
    )
    monkeypatch.setattr(config, "get_flexible_consumers", lambda *a, **kw: CONSUMERS)
    monkeypatch.setattr(config, "get_battery_params_list", lambda: state.batteries)
    monkeypatch.setattr(mqtt_state, "BOARD", state.board)
    return state


@pytest.fixture
def broker():
    server = TestBroker().start()
    yield server
    server.stop()


class Service:
    """One process of an install; ``crash`` leaves the last will."""

    def __init__(self, plant, broker: TestBroker, board: StateBoard, instance="aaaa", base="earnie") -> None:
        self.broker, self.instance = broker, instance
        self.state = StatePublisher(board)
        self.state.set_enabled(True)
        settings = MqttSettings(host="127.0.0.1", port=broker.port, base_topic=base)
        self.report = LinkReport(settings)
        self.link = MqttLink(
            settings, instance, "2.9.0", LinkHandlers(lambda _i: False, lambda *_r: None, lambda: None),
            self.report, SetpointPublisher({}, allowed=lambda _c: False), self.state,
        )

    def start(self) -> "Service":
        self.link.start()
        _until(lambda: self.link.setpoint_error() is None)
        return self

    def crash(self) -> None:
        self.link._stop.set()
        self.link._session.abort()
        _until(lambda: not self.link._thread.is_alive())
        _until(lambda: self.broker.retained.get("earnie/status") == b"offline")


@pytest.fixture
def services(plant, broker):
    running: list[Service] = []

    def start(**kwargs) -> Service:
        board = kwargs.pop("board", plant.board)
        running.append(Service(plant, broker, board, **kwargs).start())
        return running[-1]

    yield start
    for service in running:
        service.link.stop()


def _cycle(board: StateBoard, result: str = RUN_OK, run: dict | None = None, snapshot: dict | None = None) -> None:
    board.run_started()
    if result == RUN_OK:
        board.note_documents(*mqtt_state_payload.documents_of_run(run or _run(), snapshot or _snapshot()))
    board.run_ended(result)


def _held(broker: TestBroker, name: str, base: str = "earnie") -> dict:
    return json.loads(broker.retained[f"{base}/{name}"])


def _held_topics(broker: TestBroker, base: str = "earnie") -> set[str]:
    return {t for t in broker.retained if t == f"{base}/plan" or t.startswith(f"{base}/state/")}


# --- content


def test_plan_series_have_ehal_units_signs_and_ids_and_balance(plant):
    _cycle(plant.board)
    plan = plant.board.documents()["plan"]
    assert (plan["status"], plan["reason"]) == ("current", None)
    assert plan["created_at"] == "2026-12-28T10:00:04+01:00"
    assert plan["valid_until"] == "2026-12-28T10:20:04+01:00"
    assert (plan["start"], plan["slot_minutes"], plan["slot_count"]) == ("2026-12-28T10:00:00+01:00", 15, 3)
    assert plan["battery_w"] == [-2500] * 3, "charging is negative as in the EHAL signals"
    assert plan["battery_soc_percent"] == [42.0] * 3
    assert plan["consumers_w"] == {"ev.car": [11000] * 3, "heatpump.wp": [336] * 3}
    flex = sum(series[0] for series in plan["consumers_w"].values())
    balance = plan["base_load_w"][0] + flex - plan["pv_w"][0] - plan["battery_w"][0]
    assert plan["grid_w"][0] == pytest.approx(balance, abs=10)


def test_devices_with_a_fixed_schedule_count_as_base_load(plant):
    snapshot = _snapshot()
    snapshot["simulation_rows"][1].update({"Kochen (kW)": 1.5, "Netzbezug (kW)": 14.74})
    _cycle(plant.board, snapshot=snapshot)
    plan = plant.board.documents()["plan"]
    assert plan["base_load_w"] == [400, 1900, 400]
    assert set(plan["consumers_w"]) == {"ev.car", "heatpump.wp"}
    for slot in range(3):
        flex = sum(series[slot] for series in plan["consumers_w"].values())
        balance = plan["base_load_w"][slot] + flex - plan["pv_w"][slot] - plan["battery_w"][slot]
        assert plan["grid_w"][slot] == pytest.approx(balance, abs=10)


@pytest.mark.parametrize(
    ("mode", "name", "target"),
    [(0, "automatic", None), (1, "charge", -2500), (2, "hold", None), (3, "discharge", 2500)],
)
def test_decision_names_the_battery_mode_and_signs_the_power(plant, mode, name, target):
    _cycle(plant.board, run=_run(mode=mode))
    decision = plant.board.documents()["state/decision"]
    assert decision["battery"] == {"mode": name, "target_power_w": target, "planned_power_w": -2500}
    assert decision["consumers"] == [
        {"id": "ev.car", "power_w": 11000, "pv_follow": True, "immediate_charge": False},
        {"id": "heatpump.wp", "power_w": 336, "pv_follow": False, "immediate_charge": False},
    ]
    assert decision["sent"] is True


def test_silent_run_is_marked_as_not_sent(plant):
    plant.mode = "silent"
    _cycle(plant.board, run=_run(ehal_writes=None))
    documents = plant.board.documents()
    assert documents["state/decision"]["sent"] is False
    assert (documents["state/run"]["mode"], documents["state/run"]["health"]) == ("silent", "ok")


def test_house_without_battery_has_no_battery_values(plant):
    plant.batteries = []
    _cycle(plant.board)
    documents = plant.board.documents()
    assert documents["state/decision"]["battery"] is None
    assert not {"battery_w", "battery_soc_percent"} & set(documents["plan"])


def test_documents_carry_no_names_and_no_error_texts(plant):
    plant.failed = True
    _cycle(plant.board)
    text = json.dumps(plant.board.documents(), ensure_ascii=False)
    assert not re.search(r"Erika|Wärmepumpe|broker|[A-Z]:\\|/runtime", text)
    assert plant.board.documents()["state/run"]["problems"] == ["setpoint_failed"]


def test_an_immediately_charging_car_is_named_with_its_power(plant):
    context = {"immediate_charge": True, "immediate_charge_kw": 11.0, "immediate_horizon_slots": 2}
    run = _run(
        consumer_powers_kw={"wp": 0.336}, consumer_pv_follow={}, charging_contexts={"car": context},
        flex_live_kw={"car": 10.504},
    )
    consumers = [
        {"id": "ev.car", "power_w": 11000, "pv_follow": False, "immediate_charge": True},
        {"id": "heatpump.wp", "power_w": 336, "pv_follow": False, "immediate_charge": False},
    ]
    for powers in ({"car": 0.0, "wp": 0.336}, {"wp": 0.336}):
        _cycle(plant.board, run={**run, "consumer_powers_kw": powers})
        found = plant.board.documents()["state/decision"]["consumers"]
        assert sorted(found, key=lambda row: row["id"]) == consumers


def test_a_plan_with_a_negative_house_load_is_refused(plant, caplog):
    snapshot = _snapshot()
    snapshot["simulation_rows"][0]["Verbrauch-Prognose (kW)"] = -10.6
    assert mqtt_state_payload.documents_of_run(_run(), snapshot)[1] == "not_available"
    assert "base load" in caplog.text
    snapshot["simulation_rows"][0]["Verbrauch-Prognose (kW)"] = -0.01
    assert mqtt_state_payload.documents_of_run(_run(), snapshot)[1]["base_load_w"][0] == 0


def test_with_a_negative_feed_in_price_the_balance_shows_the_unused_pv(plant):
    snapshot = _snapshot()
    row = snapshot["simulation_rows"][1]
    row.update({
        "PV-Prognose (kW)": 9.0, "Geplante Batterie-Aktion (kW)": 1.0, "Auto von Erika Muster (kW)": 0.0,
        "Einspeisevergütung (Cent/kWh)": -2.0,
    })
    sync_chart_row_netzbezug(row)
    _cycle(plant.board, snapshot=snapshot)
    plan = plant.board.documents()["plan"]
    needed = plan["base_load_w"][1] + sum(s[1] for s in plan["consumers_w"].values()) - plan["battery_w"][1]
    assert (plan["pv_w"][1], plan["grid_w"][1], needed) == (9000, 0, 1736)


@pytest.mark.parametrize("fault", ["gap", "number"])
def test_a_refused_plan_is_withdrawn_and_the_decision_stays(plant, caplog, fault):
    _cycle(plant.board)
    snapshot = _snapshot()
    if fault == "gap":
        del snapshot["simulation_rows"][1]
    else:
        snapshot["simulation_rows"][1]["Simulierter SoC (%)"] = float("nan")
    _cycle(plant.board, snapshot=snapshot)
    documents = plant.board.documents()
    assert (documents["plan"]["status"], documents["plan"]["reason"]) == ("none", "not_available")
    assert documents["state/decision"]["status"] == "current"
    assert documents["state/run"]["problems"] == ["no_plan"]
    assert "Plan nicht veröffentlicht" in caplog.text


def test_an_unknown_schema_version_is_invalid():
    with pytest.raises(EhalValidationError):
        validate_mqtt_state("mqtt_plan", {"schema": "earnie/plan/2", "status": "none", "reason": "starting"})


# --- validity


def test_before_the_first_run_there_is_no_plan(plant):
    documents = plant.board.documents()
    assert documents["plan"] == {"schema": "earnie/plan/1", "status": "none", "reason": "starting"}
    assert documents["state/decision"]["status"] == "none"
    assert documents["state/run"]["health"] == "starting"
    plant.time.passed = 21 * 60.0
    assert plant.board.documents()["state/run"]["problems"] == ["no_run"]
    assert plant.board.documents()["state/run"]["health"] == "error"


@pytest.mark.parametrize(
    ("result", "reason"), [(RUN_FAILED, "run_failed"), (RUN_ABORTED, "run_aborted")]
)
def test_a_failed_run_marks_the_older_plan_as_outdated(plant, result, reason):
    _cycle(plant.board)
    plant.time.passed = 900.0
    _cycle(plant.board, result)
    documents = plant.board.documents()
    for name in ("plan", "state/decision"):
        assert (documents[name]["status"], documents[name]["reason"]) == ("outdated", reason)
        assert documents[name]["created_at"] == "2026-12-28T10:00:04+01:00", "time of the plan, not of the failure"
    run = documents["state/run"]
    assert (run["health"], run["problems"], run["plan"]) == ("error", [reason], "outdated")
    assert run["last_run"] == {"result": result, "finished_at": "2026-12-28T10:15:04+01:00"}
    assert run["last_success_at"] == "2026-12-28T10:00:04+01:00"
    _cycle(plant.board)
    assert plant.board.documents()["plan"]["status"] == "current"
    assert plant.board.documents()["state/run"]["health"] == "ok"


def test_a_missing_run_outdates_the_plan_when_its_validity_ends(plant):
    _cycle(plant.board)
    plant.time.passed = 20 * 60.0
    assert plant.board.documents()["plan"]["status"] == "current"
    plant.time.passed += 1.0
    documents = plant.board.documents()
    assert (documents["plan"]["status"], documents["plan"]["reason"]) == ("outdated", "too_old")
    assert documents["state/run"]["problems"] == ["plan_outdated"]


@pytest.mark.parametrize(
    ("no_plan", "reason"),
    [(NO_PLAN_AUTOMATIK, "no_solution"), (NO_PLAN_FORECAST_FAILED, "not_available")],
)
def test_a_run_without_a_plan_withdraws_the_older_one(plant, no_plan, reason):
    _cycle(plant.board)
    _cycle(plant.board, snapshot={"no_plan": no_plan, "simulation_rows": []})
    documents = plant.board.documents()
    assert documents["plan"] == {"schema": "earnie/plan/1", "status": "none", "reason": reason}
    assert documents["state/decision"]["status"] == "current"
    assert (documents["state/run"]["health"], documents["state/run"]["problems"]) == ("warning", ["no_plan"])


def test_a_complete_run_without_documents_withdraws_the_older_plan(plant):
    _cycle(plant.board)
    plant.board.run_started()
    plant.board.run_ended(RUN_OK)
    assert plant.board.documents()["plan"]["reason"] == "not_available"


# --- the hook in the cycle


def test_the_cycle_hands_over_only_with_switch_and_backend(plant, monkeypatch):
    persist._publish_state(_run(), _snapshot())
    plant.board.run_ended(RUN_OK)
    assert plant.board.documents()["plan"]["status"] == "current"
    for backend, publish in (("mqtt", False), ("loxone", True), ("ha", True), ("openems", True)):
        plant.backend, plant.block = backend, {**plant.block, "publish_state": publish}
        board = plant.new_board()
        monkeypatch.setattr(mqtt_state, "BOARD", board)
        monkeypatch.setattr(mqtt_state, "documents_of_run", lambda *_a: pytest.fail("not wanted"))
        persist._publish_state(_run(), _snapshot())
        assert board._documents is None


def test_an_unusable_plan_does_not_stop_the_cycle(plant, caplog):
    persist._publish_state(_run(), {"simulation_rows": [{"slot_datetime": "x"}]})
    persist._publish_state(_run(), None)
    assert "nicht veröffentlicht" in caplog.text


def test_main_notes_how_each_run_ended(plant, monkeypatch):
    import main as main_module

    results: list[str] = []
    monkeypatch.setattr(plant.board, "run_ended", results.append)
    monkeypatch.setattr(main_module, "_main_cycle", lambda *_a, **_k: True)
    assert main_module._noted_cycle("quarter_hour", None, None) is True
    monkeypatch.setattr(main_module, "_main_cycle", lambda *_a, **_k: False)
    assert main_module._noted_cycle("quarter_hour", None, None) is False

    def broken(*_a, **_k):
        raise RuntimeError("solver")

    monkeypatch.setattr(main_module, "_main_cycle", broken)
    with pytest.raises(RuntimeError, match="solver"):
        main_module._noted_cycle("quarter_hour", None, None)
    assert results == [RUN_OK, RUN_ABORTED, RUN_FAILED]


# --- savings


def _state() -> sl.LedgerState:
    return sl.LedgerState(
        savings_v=sl.SAVINGS_V, chain_start=NOW - timedelta(days=5), chain_start_reason="first_run",
        shadow_soc=None, day_start=NOW - timedelta(hours=2), day_end=NOW + timedelta(hours=22),
        last_slot_start=None, soc_actual_end=None, prev_correction_eur=None, slots=(),
    )


def _day(state: sl.LedgerState, days_ago: int, saving: float, **values) -> dict:
    return {
        "chain_start": state.chain_start.isoformat(), "savings_v": sl.SAVINGS_V, "slots_present": 96,
        "saving_adjusted_eur": saving, "incomplete": False,
        "day_end": (state.day_start - timedelta(days=days_ago)).isoformat(), **values,
    }


@pytest.fixture
def ledger(plant, monkeypatch):
    plant.batteries = []
    book = SimpleNamespace(state=_state(), reason=None, rows=[])
    monkeypatch.setattr(
        mqtt_state_payload.store, "peek_state",
        lambda: SimpleNamespace(state=book.state, restart_reason=book.reason),
    )
    monkeypatch.setattr(mqtt_state_payload.store, "read_rows", lambda: book.rows)
    return book


def test_savings_are_the_total_of_the_cockpit_with_period_and_baseline(ledger):
    from ui.ledger_kpi import build_ledger_kpi

    ledger.rows = [_day(ledger.state, 1, 1.204), _day(ledger.state, 0, -0.3, incomplete=True)]
    document = validate_mqtt_state("mqtt_savings", mqtt_state_payload.build_savings(NOW))
    kpi = build_ledger_kpi(ledger.state, ledger.rows, consumer_names={}, openems=False)
    assert document["total"]["saving_eur"] == round(kpi.total_euro, 2) == 0.9
    assert (document["total"]["days"], document["total"]["incomplete_days"]) == (2, 1)
    assert document["total"]["from"] == "2026-12-23T09:00:04+00:00"
    assert document["total"]["until"] == "2026-12-28T07:00:04+00:00"
    assert (document["status"], document["currency"]) == ("ok", "EUR")
    assert document["baseline"] == "same_plant_without_earnie"
    assert document["today"] is None


def test_savings_without_figures_name_the_reason_and_no_zero(ledger):
    def build() -> dict:
        return validate_mqtt_state("mqtt_savings", mqtt_state_payload.build_savings(NOW))

    assert (build()["status"], build()["total"]) == ("no_closed_day", None)
    ledger.rows = [_day(ledger.state, 0, 0.0, slots_present=0)]
    assert (build()["status"], build()["total"]) == ("no_data", None)
    ledger.rows = [{"chain_start": ledger.state.chain_start.isoformat(), "savings_v": sl.SAVINGS_V}]
    assert build()["status"] == "unreadable"
    ledger.state = None
    assert build()["status"] == "not_started"
    ledger.reason = sl.CHAIN_STATE_UNREADABLE
    assert build()["status"] == "unreadable"


def test_the_figures_of_today_are_those_of_the_cockpit(plant, ledger, monkeypatch):
    from tests import test_ledger_kpi as kpi

    plant.batteries = BATTERY
    monkeypatch.setattr(sl, "shadow_battery_params", lambda _batteries: kpi.BATTERY)
    ledger.state = kpi._state(kpi._slot(kpi.DAY_START + timedelta(minutes=6), with_eur=0.1, without_eur=0.3))
    shown = kpi._chart_ledger(ledger.state)
    today = validate_mqtt_state("mqtt_savings", mqtt_state_payload.build_savings(kpi.NOW))["today"]
    assert today["saving_eur"] == round(shown["saving_euro"], 2) != 0.0
    assert today["soc_correction_eur"] == round(shown["soc_correction_euro"], 2)
    assert datetime.fromisoformat(today["until"]) == datetime.fromisoformat(shown["open_day_end"]).replace(microsecond=0)


def test_the_figures_of_today_end_with_the_day(plant):
    today = {
        "saving_eur": 0.4, "soc_correction_eur": -0.1,
        "from": (NOW - timedelta(hours=2)).isoformat(), "until": (NOW + timedelta(minutes=5)).isoformat(),
    }
    plant.savings = {**NO_SAVINGS, "status": "no_closed_day", "today": today}
    assert plant.board.documents()["state/savings"]["today"] == today
    plant.time.passed = 301.0
    assert plant.board.documents()["state/savings"]["today"] is None


# --- on the broker


def test_state_and_plan_are_retained_valid_and_sent_only_on_a_change(plant, broker, services):
    _cycle(plant.board)
    services()
    _until(lambda: _held_topics(broker) == TOPICS)
    for name, kind in STATE_DOCUMENTS.items():
        validate_mqtt_state(kind, _held(broker, name))
    time.sleep(0.3)
    assert len(broker.received("earnie/plan")) == 1 and all(row[2] for row in broker.received("earnie/plan"))
    order = [topic for topic, payload, _r, _s in broker.published if payload != b"offline"]
    assert order.index("earnie/plan") < order.index("earnie/status"), "no old plan while online"


def test_switch_off_sends_nothing(plant, broker, services):
    _cycle(plant.board)
    service = Service(plant, broker, plant.board)
    service.state.set_enabled(False)
    service.start()
    time.sleep(0.2)
    service.link.stop()
    assert {topic for topic, *_rest in broker.published} == {"earnie/info", "earnie/status"}
    assert not (plant.tmp / RECORD_FILENAME).exists()


def test_switching_off_and_on_again_removes_and_restores_without_a_reconnect(plant, broker, services):
    _cycle(plant.board)
    service = services()
    _until(lambda: _held_topics(broker) == TOPICS)
    service.state.set_enabled(False)
    _until(lambda: not _held_topics(broker) and _recorded(plant) == [])
    service.state.set_enabled(True)
    _until(lambda: _held_topics(broker) == TOPICS)
    assert _held(broker, "plan")["status"] == "current"
    assert broker.received("earnie/status") == [("", "online", True)]


def test_an_orderly_stop_removes_state_and_plan_before_offline(plant, broker, services):
    _cycle(plant.board)
    service = services()
    _until(lambda: _held_topics(broker) == TOPICS)
    service.link.stop()
    assert not _held_topics(broker)
    assert broker.retained["earnie/status"] == b"offline"
    assert broker.published[-1][0] == "earnie/status"
    assert json.loads((plant.tmp / RECORD_FILENAME).read_text(encoding="utf-8")) == {"published": []}


def test_a_restart_after_a_crash_replaces_the_old_plan_before_online(plant, broker, services):
    _cycle(plant.board)
    services().crash()
    assert _held(broker, "plan")["status"] == "current", "only status and valid_until tell that it is over"
    seen = len(broker.published)
    services(board=plant.new_board())
    _until(lambda: broker.retained["earnie/status"] == b"online")
    assert _held(broker, "plan") == {"schema": "earnie/plan/1", "status": "none", "reason": "starting"}
    topics = [topic for topic, *_rest in broker.published[seen:]]
    assert topics.index("earnie/plan") < topics.index("earnie/status")


@pytest.mark.parametrize("change", ["switch", "base"])
def test_a_change_made_while_earnie_was_down_removes_the_old_documents(plant, broker, services, change):
    _cycle(plant.board)
    services().crash()
    if change == "base":
        service = services(base="earnie/house2")
        _until(lambda: _held_topics(broker, "earnie/house2"))
    else:
        service = Service(plant, broker, plant.new_board())
        service.state.set_enabled(False)
        service.start()
    with _heartbeat_of(service):
        _until(lambda: not _held_topics(broker))
    if change == "switch":
        service.link.stop()


def _lose_broker(broker: TestBroker, service: Service, *, confirmed: bool) -> int:
    _until(lambda: _held_topics(broker) == TOPICS)
    if confirmed:
        _until(lambda: not service.state._batch_is_open())
    broker.stop()
    broker.confirms = True
    return broker.port


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_broker_outage_queues_nothing(plant, broker, services, confirmed):
    broker.confirms = confirmed
    _cycle(plant.board)
    service = services()
    port = _lose_broker(broker, service, confirmed=confirmed)
    broker.published.clear()
    for passed in (900.0, 1800.0):
        plant.time.passed = passed
        _cycle(plant.board)
    broker.start(port)
    with _heartbeat_of(service):
        _until(lambda: broker.received("earnie/plan"))
    _until(lambda: broker.retained["earnie/status"] == b"online")
    plans = [json.loads(payload)["created_at"] for _t, payload, _r in broker.received("earnie/plan")]
    assert plans == ["2026-12-28T10:30:04+01:00"]


@pytest.mark.parametrize("confirmed", [True, False])
def test_an_outage_longer_than_the_validity_brings_no_old_plan_back(plant, broker, services, confirmed):
    broker.confirms = confirmed
    _cycle(plant.board)
    service = services()
    port = _lose_broker(broker, service, confirmed=confirmed)
    broker.published.clear()
    plant.time.passed = 3600.0
    broker.start(port)
    with _heartbeat_of(service):
        _until(lambda: broker.received("earnie/plan"))
    assert json.loads(broker.received("earnie/plan")[0][1])["status"] == "outdated"


def test_a_second_install_keeps_its_hands_off_the_documents_of_the_first(plant, broker, services):
    _cycle(plant.board)
    services()
    _until(lambda: _held_topics(broker) == TOPICS)
    other = _with_leftovers(plant, broker, instance="bbbb")
    other.link.start()
    _until(lambda: other.report._head["state"] == "in_use")
    other.link.stop()
    assert _held(broker, "plan")["status"] == "current"
    assert not any(place.documents for place in other.state._places)


def _state_errors(caplog) -> int:
    return caplog.text.count("Zustand und Plan nicht gesendet")


def test_a_lasting_error_in_the_state_is_logged_once_and_keeps_the_connection(
    plant, broker, services, monkeypatch, caplog
):
    service = services()
    monkeypatch.setattr(mqtt_retained, "CHECK_S", 0.1)
    tries = []

    def broken() -> dict:
        tries.append(1)
        raise OSError(f"no access to tmp{len(tries)}")

    documents = plant.board.documents
    monkeypatch.setattr(plant.board, "documents", broken)
    _until(lambda: len(tries) >= 4)
    assert _state_errors(caplog) == 1
    assert service.link.setpoint_error() is None
    monkeypatch.setattr(plant.board, "documents", documents)
    _cycle(plant.board)
    _until(lambda: _held_topics(broker) == TOPICS and _held(broker, "plan")["status"] == "current")
    seen = len(tries)
    monkeypatch.setattr(plant.board, "documents", broken)
    _until(lambda: len(tries) >= seen + 2)
    assert _state_errors(caplog) == 2, "a new error after a good send is news"


CUTTING = [("earnie/plan",), ("earnie/state/#",), ("earnie/plan", "earnie/state/#")]


def _heartbeats_arrive(service: Service) -> None:
    topics = service.broker.published
    before = len([t for t, *_rest in topics if t == "earnie/heartbeat"])

    def arrived() -> bool:
        with contextlib.suppress(mqtt_link.MqttLinkError):
            service.link.send_heartbeat()
        return len([t for t, *_rest in list(topics) if t == "earnie/heartbeat"]) >= before + 5

    _until(arrived)


class Setpoints:
    """One setpoint that goes out on every connection and counts when the broker has confirmed it."""

    def __init__(self) -> None:
        self.mid, self.done = None, False

    def connected(self) -> None:
        self.mid, self.done = None, False

    def pump(self, publish) -> bool:
        if self.mid is None:
            self.mid = publish("ess.house.set_ess_mode", "0")
        return True

    def confirm(self, mid: int) -> None:
        self.done = self.done or mid == self.mid

    def all_confirmed(self) -> bool:
        return self.done

    def is_waiting(self) -> bool:
        return not self.done


@contextlib.contextmanager
def _heartbeat_of(service: Service):
    done = threading.Event()

    def beat() -> None:
        while not done.wait(0.03):
            with contextlib.suppress(mqtt_link.MqttLinkError):
                service.link.send_heartbeat()

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    yield
    done.set()
    thread.join()


def _given_up(plant) -> list[dict]:
    return load_mqtt_status().get("state_given_up") or []


def _runs_on_without_state(service: Service) -> None:
    cuts = service.broker.cuts
    _until(lambda: service.link.setpoint_error() is None)
    _heartbeats_arrive(service)
    time.sleep(0.2)
    assert service.broker.cuts == cuts


@pytest.mark.parametrize("topics", CUTTING)
def test_a_broker_that_always_cuts_on_the_state_is_given_up_after_two(plant, broker, services, topics, caplog):
    broker.cuts_on = topics
    _cycle(plant.board)
    service = Service(plant, broker, plant.board)
    service.link._setpoints = Setpoints()
    service.link.start()
    with _heartbeat_of(service):
        _until(lambda: broker.cuts == 2)
        first = [topic for topic, *_rest in list(broker.published)]
        _until(lambda: _given_up(plant))
        plant.time.passed = 900.0
        _cycle(plant.board)
        _runs_on_without_state(service)
    service.link.stop()
    assert broker.cuts == 2
    assert {"earnie/status", "earnie/heartbeat", "earnie/set/ess.house.set_ess_mode"} <= set(first)
    assert len(broker.received("earnie/set/")) >= 2, "again on the connection without state"
    assert not _held_topics(broker), "nothing that looks current stays next to online"
    assert _given_up(plant) == [{"kind": "state", "base_topic": "earnie", "sending": True, "left": []}]
    assert caplog.text.count("Zustand und Plan werden dort nicht mehr gesendet") == 1


def test_the_second_try_waits_for_heartbeat_and_setpoints(plant, broker):
    broker.cuts_on = ("earnie/plan",)
    _cycle(plant.board)
    service = Service(plant, broker, plant.board)
    service.link._setpoints = setpoints = Setpoints()
    service.link.start()
    _until(lambda: service.link.setpoint_error() is None and setpoints.done)
    time.sleep(0.2)
    assert broker.cuts == 1, "no heartbeat yet"
    setpoints.done = False
    service.link.send_heartbeat()
    time.sleep(0.2)
    assert broker.cuts == 1, "setpoint not confirmed yet"
    setpoints.done = True
    _until(lambda: broker.cuts == 2 and _given_up(plant))
    service.link.stop()


def test_after_one_drop_the_state_is_sent_again(plant, broker, services):
    service = services()
    _until(lambda: _held_topics(broker) == TOPICS)
    for passed in (900.0, 1800.0):
        plant.time.passed = passed
        broker.cuts_on = ("earnie/plan",)
        cuts = broker.cuts
        _cycle(plant.board)
        _until(lambda: broker.cuts == cuts + 1)
        broker.cuts_on = ()
        created_at = plant.board.documents()["plan"]["created_at"]
        with _heartbeat_of(service):
            _until(lambda: _held(broker, "plan").get("created_at") == created_at)
        assert not _given_up(plant), "a confirmed try starts the count again"


def test_a_plan_that_became_too_large_is_removed_when_it_is_given_up(plant, broker, services):
    service = services()
    _until(lambda: _held_topics(broker) == TOPICS)
    _cycle(plant.board)
    _until(lambda: _held(broker, "plan")["status"] == "current")
    broker.cuts_above = 700
    plant.time.passed = 900.0
    _cycle(plant.board, snapshot=_snapshot(100))
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant))
        _runs_on_without_state(service)
    assert broker.cuts == 2 and not _held_topics(broker)
    assert _given_up(plant)[0]["left"] == []


class Wire:
    """Connections without a network: every message is noted, message IDs start at 1 on each connection."""

    def __init__(self, plant) -> None:
        self.publisher = StatePublisher(plant.board)
        self.publisher.set_enabled(True)
        self.sent: list[str] = []
        self.fails_on = ""

    def connect(self) -> None:
        self.sent.clear()
        self.publisher.connected("broker", "earnie")

    def pump(self, *, served: bool) -> None:
        self.publisher.pump(self.publish, served=served)

    def publish(self, topic: str, _payload: str) -> int:
        self.sent.append(topic)
        if topic == self.fails_on:
            raise mqtt_link.MqttLinkError("Verbindung zum Broker verloren")
        return len(self.sent)

    def confirm(self, *mids: int) -> None:
        for mid in mids:
            self.publisher.confirm(mid)


@pytest.mark.parametrize("fails_on", ["earnie/plan", "earnie/state/decision"])
def test_a_publish_that_fails_after_it_was_sent_counts_as_a_loss(plant, fails_on):
    _cycle(plant.board)
    wire = Wire(plant)
    wire.fails_on = fails_on
    for losses in (1, 2):
        wire.connect()
        with pytest.raises(mqtt_link.MqttLinkError):
            for _ in range(3):
                wire.pump(served=True)
                wire.confirm(len(wire.sent))
        assert wire.publisher.connection_lost()
        assert wire.publisher._current.losses == losses


def test_late_confirmations_do_not_hide_a_loss(plant):
    _cycle(plant.board)
    wire = Wire(plant)
    wire.connect()
    wire.pump(served=False)
    plant.time.passed = 900.0
    _cycle(plant.board)
    wire.confirm(1, 2, 3)
    wire.pump(served=False)
    assert len(wire.sent) == 4, "the new plan waits until the documents before it are confirmed"
    wire.confirm(4)
    wire.pump(served=False)
    assert wire.sent[4] == "earnie/plan"
    wire.confirm(1, 4, 99)
    assert wire.publisher.connection_lost()
    wire.connect()
    wire.pump(served=True)
    wire.confirm(99)
    assert wire.publisher.connection_lost()
    assert wire.publisher._current.is_refused


def test_a_loss_with_nothing_on_the_way_does_not_count(plant):
    _cycle(plant.board)
    wire = Wire(plant)
    wire.connect()
    wire.pump(served=False)
    wire.confirm(1, 2, 3, 4)
    assert not wire.publisher.connection_lost()
    assert wire.publisher._current.losses == 0


def test_the_second_try_waits_for_each_confirmation(plant):
    _cycle(plant.board)
    wire = Wire(plant)
    publisher, publish, sent = wire.publisher, wire.publish, wire.sent
    publisher.connected("broker", "earnie")
    publisher.pump(publish, served=False)
    assert len(sent) == 4 and publisher.connection_lost()
    sent.clear()
    publisher.connected("broker", "earnie")
    publisher.pump(publish, served=False)
    assert not sent
    publisher.pump(publish, served=True)
    publisher.pump(publish, served=True)
    assert sent == ["earnie/plan"]
    publisher.confirm(1)
    publisher.pump(publish, served=True)
    assert sent == ["earnie/plan", "earnie/state/decision"]
    assert publisher.connection_lost()
    sent.clear()
    publisher.connected("broker", "earnie")
    publisher.pump(publish, served=True)
    assert sent == ["earnie/plan"], "the plan is known to be stored and is removed"


def test_a_document_that_cannot_be_removed_is_named(plant, broker, services, caplog):
    _cycle(plant.board)
    service = services()
    _until(lambda: _held_topics(broker) == TOPICS)
    broker.cuts_on = ("earnie/plan",)
    plant.time.passed = 900.0
    _cycle(plant.board)
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant))
        _runs_on_without_state(service)
    service.link.stop()
    assert broker.cuts == 3, "two tries and one removal"
    assert _held_topics(broker) == TOPICS
    assert _given_up(plant)[0]["left"] == [f"earnie/{name}" for name in STATE_DOCUMENTS]
    assert "Noch am Broker gespeichert: earnie/plan" in caplog.text


def test_the_plan_is_removed_first_when_other_topics_are_refused(plant, broker, services):
    _cycle(plant.board)
    service = services()
    _until(lambda: _held_topics(broker) == TOPICS)
    broker.cuts_on = ("earnie/state/#",)
    plant.time.passed = 900.0
    _cycle(plant.board)
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant))
    assert "earnie/plan" not in _held_topics(broker)


def test_an_orderly_stop_right_after_giving_up_removes_the_plan(plant, broker, services):
    broker.cuts_on = ("earnie/state/#",)
    _cycle(plant.board)
    service = services()
    _until(lambda: service.state._current.losses == 1 and service.link.setpoint_error() is None)
    service.link.send_heartbeat()
    _until(lambda: service.state._current.losses == 2)
    _until(lambda: service.link.setpoint_error() is None)
    assert _held_topics(broker) == {"earnie/plan"}, "no heartbeat on this connection yet"
    service.link.stop()
    assert not _held_topics(broker) and broker.cuts == 2


def _with_leftovers(plant, broker, *, base: str = "earnie", confirmed: bool = False, **kwargs) -> Service:
    row = {"broker": f"127.0.0.1:{broker.port}", "base_topic": base,
           "documents": dict.fromkeys(STATE_DOCUMENTS, confirmed)}
    record = plant.tmp / RECORD_FILENAME
    record.write_text(json.dumps({"published": [row]}), encoding="utf-8")
    return Service(plant, broker, plant.new_board(), **kwargs)


@pytest.mark.parametrize("confirmed", [True, False])
def test_a_removal_that_is_cut_costs_two_connections_with_the_switch_off(plant, broker, confirmed):
    broker.cuts_on = ("earnie/plan", "earnie/state/#")
    service = _with_leftovers(plant, broker, confirmed=confirmed)
    service.state.set_enabled(False)
    service.start()
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant))
        _runs_on_without_state(service)
    assert broker.cuts == 2 and _recorded(plant) == ["earnie"], "the documents may still be there"
    service.link.stop()
    assert broker.cuts == 2 and broker.published[-1][:2] == ("earnie/status", b"offline")


@pytest.mark.parametrize("base", ["earnie", "old"])
@pytest.mark.parametrize("sent_first", [False, True])
def test_a_loss_seen_first_by_a_failed_publish_counts(plant, broker, monkeypatch, sent_first, base):
    broker.cuts_on = (f"{base}/plan", f"{base}/state/#")
    real = mqtt_link._Session.publish
    seen: set[int] = set()

    def publish(self, topic, payload, *, qos, retain=False):
        if retain and id(self) in seen:
            raise mqtt_link.MqttLinkError("Verbindung zum Broker verloren")
        if retain:
            seen.add(id(self))
        mid = real(self, topic, payload, qos=qos, retain=retain)
        if retain and sent_first:
            raise mqtt_link.MqttLinkError("Verbindung zum Broker verloren")
        return mid

    monkeypatch.setattr(mqtt_link._Session, "publish", publish)
    monkeypatch.setattr(mqtt_link.paho.Client, "is_connected", lambda _self: True)
    monkeypatch.setattr(mqtt_link, "RETRY_MAX_S", 60.0)
    service = _with_leftovers(plant, broker, base=base)
    service.state.set_enabled(False)
    service.link._delay = 1.0
    service.link.start()
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant))
        _runs_on_without_state(service)
    assert broker.cuts == 2
    assert service.link._delay == mqtt_link.RETRY_MIN_S
    service.link.stop()


@pytest.mark.parametrize("cuts", [("old/plan", "old/state/#"), ()])
def test_a_new_base_topic_is_served_when_the_old_one_is_refused(plant, broker, cuts, caplog):
    broker.cuts_on = cuts
    _cycle(plant.board)
    service = _with_leftovers(plant, broker, base="old")
    service.state._board = plant.board
    service.start()
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant) or _recorded(plant) == ["earnie"])
        _until(lambda: _held_topics(broker) == TOPICS)
        plant.time.passed = 900.0
        _cycle(plant.board)
        _until(lambda: _held(broker, "plan")["created_at"] == plant.board.documents()["plan"]["created_at"])
        _runs_on_without_state(service)
    service.link.stop()
    if not cuts:
        assert broker.cuts == 0 and not _given_up(plant)
        return
    left = [f"old/{name}" for name in STATE_DOCUMENTS]
    assert broker.cuts == 2
    assert _given_up(plant) == [{"kind": "state", "base_topic": "old", "sending": False, "left": left}]
    assert "old/plan" in caplog.text and "Löschen" in caplog.text


def _recorded(plant) -> list[str]:
    text = ""
    while not text:
        with contextlib.suppress(PermissionError):
            text = (plant.tmp / RECORD_FILENAME).read_text(encoding="utf-8")
    return [row["base_topic"] for row in json.loads(text)["published"]]


@pytest.mark.parametrize("again", ["switch", "settings"])
def test_after_a_change_the_state_is_tried_again(plant, broker, services, again):
    broker.cuts_on = ("earnie/plan",)
    _cycle(plant.board)
    service = services()
    with _heartbeat_of(service):
        _until(lambda: _given_up(plant))
        broker.cuts_on = ()
        service.state.set_enabled(True)
        time.sleep(0.2)
        assert not _held_topics(broker), "the regular sync of the service is no change"
        if again == "switch":
            service.state.set_enabled(False)
            _until(lambda: _recorded(plant) == [])
            service.state.set_enabled(True)
        else:
            service.state.try_again()
        _until(lambda: _held_topics(broker) == TOPICS)
        _until(lambda: not _given_up(plant))


def test_losses_with_every_document_confirmed_do_not_stop_the_state(plant, broker, services):
    _cycle(plant.board)
    service = services()
    for received in (1, 2, 3):
        _until(lambda: len(broker.received("earnie/state/savings")) == received)
        _until(lambda: not service.state._batch_is_open())
        broker.drop_client("earnie-aaaa")
    _until(lambda: len(broker.received("earnie/plan")) == 4)
    assert not _given_up(plant)


def test_a_broker_that_confirms_nothing_loses_the_state_and_not_the_setpoints(plant, broker, services):
    broker.confirms = False
    _cycle(plant.board)
    service = services()
    _until(lambda: len(broker.received("earnie/plan")) == 1)
    broker.drop_client("earnie-aaaa")
    with _heartbeat_of(service):
        _until(lambda: len(broker.received("earnie/plan")) == 2)
        broker.drop_client("earnie-aaaa")
        _until(lambda: _given_up(plant))
        _heartbeats_arrive(service)


def test_two_days_with_eight_devices_stay_small(plant, monkeypatch):
    consumers = [{"id": f"device_{i}", "name": f"G{i}", "type": "generic"} for i in range(8)]
    monkeypatch.setattr(config, "get_flexible_consumers", lambda *a, **kw: consumers)
    snapshot = _snapshot(192)
    for row in snapshot["simulation_rows"]:
        row.update({f"G{i} (kW)": 1.234 for i in range(8)})
    _cycle(plant.board, run=_run(consumer_powers_kw={}), snapshot=snapshot)
    size = len(json.dumps(plant.board.documents()["plan"], separators=(",", ":")))
    assert size < 16_000


def test_default_board_reads_mode_and_errors_of_the_service(plant, monkeypatch):
    from integrations import ehal_live_release

    flags = {"unconfirmed": True, "silent": True}
    monkeypatch.setattr(ehal_live_release, "mqtt_unconfirmed", lambda: flags["unconfirmed"])
    monkeypatch.setattr(ehal_live_release, "silent_now", lambda: flags["silent"])
    monkeypatch.setattr(config, "awaits_mqtt_confirmation", lambda: False)
    monkeypatch.setattr(ehal_live, "load_write_error", lambda: {"message": "secret"})
    assert mqtt_state._mode() == "awaiting_confirmation"
    flags["unconfirmed"] = False
    assert mqtt_state._mode() == "silent"
    flags["silent"] = False
    assert mqtt_state._mode() == "controlling"
    assert mqtt_state._setpoint_failed() is True
