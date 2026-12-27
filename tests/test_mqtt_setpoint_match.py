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
        (LIMIT, 5000.0, None, "published", "5000, vom Broker bestätigt"),
        (LIMIT, 5000.0, (4999.6, LATE), "published", "bestätigt (4999.6)"),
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


@pytest.mark.parametrize(("connected", "kind"), [(True, "published"), (False, "stale")])
def test_without_a_connection_no_setpoint_looks_current(connected, kind):
    from ehal.signal_list import build_signal_rows
    from ui.mqtt_setpoint_match import with_broker_state

    components = {"batteries": [{"id": "house", "type": "house", "ehal_bindings": {MODE: ""}}]}
    rows = build_signal_rows({}, components, inbox={}, published={}, fetched_at=None, backend="mqtt")
    published = {MODE: {"value": 1.0, "published_at": LATE}}
    done = with_broker_state(rows, published, _state(MODE, 1.0, None), connected=connected)
    row = next(r for r in done if r.ehal_id == MODE)
    assert row.match_kind == kind and ("nicht verbunden" in row.match_text) is not connected
