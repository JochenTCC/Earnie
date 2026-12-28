"""Which device minimum SoC goes to the MQTT broker, over failed writes, breaks and restarts."""
from __future__ import annotations

import pytest

import config
from house_config import ess_bindings
from integrations import ehal_live_ess_min_soc as channel
from integrations import ess_min_soc_repeat, mqtt_setpoints
from integrations.ehal_write import clear_published_for_tests, load_published_records, write_field
from integrations.mqtt_setpoints import SetpointPublisher, load_setpoint_state

FIELD = "ess.house.set_ess_min_soc"
MIN = 60.0
DAY = 1440 * MIN


class Plant:
    """Cycles of the service, its ledger and a broker that can be away."""

    def __init__(self, monkeypatch) -> None:
        self.now = 0.0
        self.is_up = True
        self.sent: list[tuple[str, str]] = []
        self.battery = {
            "id": "house", "type": "house", "control": "full", "ehal_bindings": {FIELD: ""},
            "min_soc": 10.0, "max_soc": 100.0, "battery_capacity_kwh": 10.0,
        }
        self.silent = False
        self._monkeypatch = monkeypatch
        self._mid = 0
        self.start()

    def start(self) -> None:
        """A new process of the service with the same runtime folder."""
        ess_min_soc_repeat.forget_decided()
        found = {qid: row["published_at"] for qid, row in load_published_records().items()}
        self.publisher = SetpointPublisher(
            found, load=load_published_records, allowed=lambda _confirmed: not self.silent, clock=lambda: self.now
        )

    def cycle(self, reserve_pct: float = 0.0, *, startup: bool = False, state: str = "standby") -> None:
        reserves = [] if not reserve_pct else [{
            "powerstation_id": "A", "backing": "virtual", "state": state,
            "target_kwh": reserve_pct / 10.0, "stored_kwh": reserve_pct / 10.0,
        }]
        planned = channel.plan_cycle(dict(self.battery), reserves, 80.0, startup=startup)
        if planned is None:
            return
        success = None
        if planned.write_pct is not None:
            write_field(FIELD, planned.write_pct)
            success = self.is_up
        channel.finish_cycle(planned, success=success)

    def run(self, seconds: float) -> list[str]:
        """Let time pass; what a smarthome receives in it."""
        first, end = len(self.sent), self.now + seconds
        while self.now < end:
            self.now = min(end, self.now + 5 * MIN)
            self.publisher.observe()
            if self.is_up:
                self.publisher.pump(self._publish)
        return [value for qid, value in self.sent[first:] if qid == FIELD]

    def reconnect(self) -> None:
        self.is_up = True
        self.publisher.connected()

    def _publish(self, qid: str, value: str) -> int:
        self._mid += 1
        self.sent.append((qid, value))
        self.publisher.confirm(self._mid)
        return self._mid


@pytest.fixture
def plant(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    clear_published_for_tests()
    real_get = config.get
    monkeypatch.setattr(
        config, "get", lambda key, *a, **kw: "mqtt" if key == "EHAL_BACKEND" else real_get(key, *a, **kw)
    )
    monkeypatch.setattr(mqtt_setpoints, "ACK_WRITE_INTERVAL_S", 0.0)
    monkeypatch.setattr(channel, "_state_failure", None)
    monkeypatch.setattr(channel, "max_writes_per_day", lambda: 6)
    monkeypatch.setattr("runtime_store.shadow.mode.is_shadow_mode", lambda: False)
    plant = Plant(monkeypatch)
    monkeypatch.setattr(ess_bindings, "mappable_batteries", lambda _batteries=None: [plant.battery])
    monkeypatch.setattr(channel.live.config, "is_loxone_silent_mode", lambda: plant.silent)
    monkeypatch.setattr(channel.live.config, "get_planning_timezone", lambda: "Europe/Vienna")
    yield plant
    ess_min_soc_repeat.forget_decided()
    clear_published_for_tests()


def test_the_decided_value_is_repeated_for_days(plant):
    plant.cycle()
    assert set(plant.run(3 * DAY)) == {"10"}
    assert plant.run(10 * MIN) == ["10", "10"]


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("away", [10 * MIN, 3 * DAY])
def test_a_failed_raise_is_not_sent_after_its_reserve_has_ended(plant, restart, away):
    plant.cycle()
    plant.run(10 * MIN)
    plant.is_up = False
    plant.cycle(30.0)
    plant.run(10 * MIN)
    if restart:
        plant.start()
    plant.cycle(startup=restart)
    plant.run(away)
    plant.reconnect()
    assert set(plant.run(DAY)) == {"10"}


def test_a_failed_raise_goes_out_while_it_is_still_wanted(plant):
    plant.cycle()
    plant.is_up = False
    plant.cycle(30.0)
    plant.run(5 * MIN)
    plant.reconnect()
    assert set(plant.run(5 * MIN)) == {"40"}
    plant.cycle(30.0)
    assert set(plant.run(DAY)) == {"40"}


def test_a_value_that_failed_is_not_renewed_without_a_new_decision(plant):
    plant.cycle()
    plant.is_up = False
    plant.cycle(30.0)
    plant.run(DAY)
    plant.reconnect()
    assert plant.run(DAY) == []


def test_a_change_blocked_by_the_daily_limit_does_not_leave_a_failed_value(plant, monkeypatch):
    plant.cycle()
    plant.is_up = False
    plant.cycle(30.0)
    monkeypatch.setattr(channel, "max_writes_per_day", lambda: 1)
    plant.cycle(20.0)
    plant.reconnect()
    assert set(plant.run(DAY)) == {"10"}


def test_after_a_restart_nothing_is_sent_before_the_first_decision(plant):
    plant.cycle()
    plant.run(DAY)
    plant.start()
    assert plant.run(DAY) == []
    plant.cycle()
    assert set(plant.run(DAY)) == {"10"}


def test_a_start_that_cannot_decide_waits_for_the_first_cycle(plant):
    plant.cycle(30.0)
    plant.run(10 * MIN)
    plant.start()
    plant.cycle(30.0, startup=True, state="discharging")
    assert plant.run(DAY) == []


def test_a_minimum_changed_while_earnie_was_off_replaces_the_old_one(plant):
    plant.cycle()
    plant.run(10 * MIN)
    plant.battery["min_soc"] = 20.0
    plant.start()
    assert plant.run(10 * MIN) == []
    plant.cycle(startup=True)
    assert set(plant.run(DAY)) == {"20"}


@pytest.mark.parametrize("pause", ["read_only", "deactivated", "silent"])
def test_after_a_break_in_control_a_cycle_decides_first(plant, pause):
    plant.cycle()
    plant.run(10 * MIN)
    bindings = plant.battery["ehal_bindings"]
    if pause == "read_only":
        plant.battery["control"] = "read_only"
    elif pause == "deactivated":
        plant.battery["ehal_bindings"] = {}
    else:
        plant.silent = True
    plant.run(DAY)
    plant.battery.update(control="full", ehal_bindings=bindings, min_soc=20.0)
    plant.silent = False
    assert plant.run(DAY) == []
    plant.cycle()
    assert set(plant.run(DAY)) == {"20"}


def test_another_base_topic_waits_for_the_next_decision(plant, monkeypatch):
    from integrations import ehal_transport
    from settings.mqtt_settings import MqttSettings

    class Link:
        def __init__(self, _settings) -> None: ...
        def start(self) -> None: ...
        def stop(self) -> None: ...

    wanted = {"base": "earnie"}
    monkeypatch.setattr(ehal_transport, "_link", None)
    monkeypatch.setattr(ehal_transport, "_link_settings", None)
    monkeypatch.setattr(ehal_transport, "_new_link", Link)
    monkeypatch.setattr(
        ehal_transport, "load_mqtt_settings",
        lambda _block: MqttSettings(host="127.0.0.1", port=1883, base_topic=wanted["base"]),
    )
    ehal_transport._sync_link()
    plant.cycle()
    ehal_transport._sync_link()
    assert ess_min_soc_repeat.is_decided(FIELD, 10.0), "the same connection changes nothing"
    wanted["base"] = "house2"
    ehal_transport._sync_link()
    assert not ess_min_soc_repeat.is_decided(FIELD, 10.0)
    plant.cycle()
    assert ess_min_soc_repeat.is_decided(FIELD, 10.0)


def test_a_value_the_ledger_has_lost_is_published_again(plant):
    plant.cycle()
    clear_published_for_tests()
    plant.start()
    plant.cycle(startup=True)
    assert set(plant.run(DAY)) == {"10"}


def test_the_state_file_says_which_value_is_repeated(plant):
    plant.cycle()
    plant.run(10 * MIN)
    published = load_published_records()[FIELD]["published_at"]
    assert load_setpoint_state()["lasting"] == {FIELD: {"published_at": published}}
    plant.battery["control"] = "read_only"
    plant.run(10 * MIN)
    assert load_setpoint_state()["lasting"] == {}


def test_an_unreadable_configuration_only_skips_a_renewal(plant, monkeypatch):
    plant.cycle()
    plant.run(10 * MIN)

    def locked(_batteries=None):
        raise PermissionError("locked")

    with monkeypatch.context() as patched:
        patched.setattr(ess_bindings, "mappable_batteries", locked)
        assert set(plant.run(15 * MIN)) == {"10"}
    assert set(plant.run(DAY)) == {"10"}
