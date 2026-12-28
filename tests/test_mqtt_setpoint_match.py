"""Text of the match column for setpoints over MQTT."""
from __future__ import annotations

import pytest

from ui.mqtt_setpoint_match import setpoint_match

MODE = "ess.house.set_ess_mode"
LIMIT = "ess.house.set_ess_charge_power_limit"
EARLY, LATE = "2026-12-27T10:00:00+00:00", "2026-12-27T10:05:00+00:00"


def _state(qid: str, value: float, ack: tuple[float, str] | None) -> dict:
    row = {"value": value, "published_at": LATE, "confirmed_at": LATE, "value_at": LATE}
    acks = {} if ack is None else {qid: {"value": ack[0], "at": ack[1]}}
    return {"setpoints": {qid: row}, "acks": acks}


@pytest.mark.parametrize(
    ("qid", "value", "ack", "kind", "text"),
    [
        (LIMIT, 5000.0, None, "published", "ohne Rückmeldung des Smarthomes"),
        (LIMIT, 5000.0, (4999.6, LATE), "acknowledged", "bestätigt (4999.6)"),
        (LIMIT, 5000.0, (4000.0, LATE), "stale", "Smarthome meldet 4000"),
        (LIMIT, 5000.0, (4000.0, EARLY), "published", "steht aus"),
        (MODE, 1.0, (0.0, LATE), "stale", "Smarthome meldet 0"),
    ],
)
def test_acknowledgement_of_the_smarthome(qid, value, ack, kind, text):
    published = {qid: {"value": value, "published_at": LATE}}
    got = setpoint_match(qid, published, _state(qid, value, ack))
    assert got[0] == kind and text in got[1]


def test_never_sent_and_not_confirmed():
    empty = {"setpoints": {}, "acks": {}}
    assert setpoint_match(MODE, {}, empty)[0] == "never"
    record = {MODE: {"value": 1.0, "published_at": "2026-12-27T11:00:00+00:00"}}
    assert setpoint_match(MODE, record, empty)[0] == "awaiting_fetch"
    assert setpoint_match(MODE, record, _state(MODE, 1.0, None))[0] == "awaiting_fetch"


MIN_SOC = "ess.house.set_ess_min_soc"
NOW = "2026-12-27T10:06:00+00:00"


def _shown(qid: str, *, now: str = NOW, ack=None, lasting=None, **changes) -> tuple[str, str]:
    from datetime import datetime

    from ehal.signal_list import build_signal_rows
    from ui.mqtt_setpoint_match import with_broker_state

    components = {"batteries": [{"id": "house", "type": "house", "ehal_bindings": {qid: ""}}]}
    rows = build_signal_rows({}, components, backend="mqtt")
    broker = {"inbox": {}, "status": {}, "connected": True, "pause": None, **changes}
    published = {qid: {"value": 1.0, "published_at": LATE}}
    done = with_broker_state(
        rows, published, {**_state(qid, 1.0, ack), "lasting": lasting or {}}, now=datetime.fromisoformat(now), **broker
    )
    row = next(r for r in done if r.ehal_id == qid)
    return row.match_kind, row.match_text


def test_only_the_smarthome_makes_a_setpoint_acknowledged():
    assert _shown(MODE)[0] == "published"
    assert _shown(MODE, ack=(1.0, LATE))[0] == "acknowledged"


def test_a_setpoint_that_is_not_sent_now_says_why():
    kind, text = _shown(MODE, pause="Silent-Modus", ack=(1.0, LATE))
    assert kind == "paused" and text.endswith("wird derzeit nicht gesendet (Silent-Modus)")


def test_a_setpoint_not_renewed_for_20_minutes_is_no_longer_current():
    later = "2026-12-27T10:26:00+00:00"
    assert _shown(MODE, now=later)[0] == "stale" and "nicht mehr gesendet" in _shown(MODE, now=later)[1]
    assert _shown(MIN_SOC, now=later)[0] == "stale"
    kind, text = _shown(MIN_SOC, now=later, lasting={MIN_SOC: {"published_at": LATE}})
    assert kind == "published" and "nicht" not in text, "it is repeated without a time limit"
    assert _shown(MIN_SOC, now=later, lasting={MIN_SOC: {"published_at": "older"}})[0] == "stale"


def test_an_unreadable_acknowledgement_is_named():
    kind, text = _shown(MODE, status={"unreadable": {f"ack/{MODE}": "„ON“"}})
    assert kind == "stale" and "Rückmeldung nicht lesbar" in text


@pytest.mark.parametrize(("connected", "kind"), [(True, "published"), (False, "stale")])
def test_without_a_connection_no_setpoint_looks_current(connected, kind):
    shown = _shown(MODE, connected=connected)
    assert shown[0] == kind and ("nicht verbunden" in shown[1]) is not connected


@pytest.mark.parametrize("unreadable", [{}, {f"ack/{MIN_SOC}": "„ON“"}])
def test_an_unconfirmed_minimum_soc_is_shown_as_unconfirmed(unreadable):
    from datetime import datetime

    from ui.mqtt_setpoint_match import _write_match

    now = datetime.fromisoformat("2026-12-27T10:26:00+00:00")
    published = {MIN_SOC: {"value": 1.0, "published_at": LATE}}
    kind, text = _write_match(MIN_SOC, published, {"setpoints": {}, "acks": {}}, unreadable, None, now)
    assert kind == "stale"
    assert "noch nicht bestätigt" in text
