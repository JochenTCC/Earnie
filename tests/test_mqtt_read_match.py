"""Text of the match column for read signals over MQTT."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from ehal.push_signals import HEARTBEAT_ID, HUB_WRITE_FAILED_ID, REQUEST_OPTIMIZE_ID
from integrations import ehal_live
from runtime_store import ehal_push_inbox as inbox_store
from ui.mqtt_read_match import inactive_match, read_match

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
SOC, GRID = "ess.house.sens_ess_soc", "grid.meter.sens_grid_power_active"
ENERGY, PLUG = "grid.meter.sens_grid_energy_import", "evcs.box.sens_evcs_connected"
READY = "ev.car.get_evcs_ready_by_time"


@pytest.fixture(autouse=True)
def _mqtt(monkeypatch):
    monkeypatch.setattr(ehal_live, "is_mqtt_backend", lambda: True)


def _at(age_s: float) -> str:
    return (NOW - timedelta(seconds=age_s)).isoformat()


def _row(value: float | None, age_s: float, raw: str | None = None, **more) -> dict:
    text = raw if raw is not None else f"{value:g}"
    return {"raw": text, "value": value, "parse_ok": value is not None, "last_ts": _at(age_s), **more}


def _match(ehal_id: str, row: dict | None, *, status=None, connected=True, link_age_s=3.0):
    inbox = {HEARTBEAT_ID: _row(1.0, link_age_s)}
    if row is not None:
        inbox[ehal_id] = row
    return read_match(ehal_id, inbox, status or {}, connected=connected, now=NOW)


@pytest.mark.parametrize(
    ("ehal_id", "row", "kind", "text"),
    [
        (SOC, None, "never", "nie empfangen"),
        (SOC, _row(62.5, 4), "ok", "empfangen: 62.5 %, vor 4 s"),
        (GRID, _row(-1250.0, 12), "ok", "empfangen: -1250 W, vor 12 s"),
        (GRID, _row(-1250.0, 45), "stale", "empfangen: -1250 W, vor 45 s, gilt höchstens 5 min"),
        (GRID, _row(-1250.0, 400), "error", "empfangen: -1250 W, vor 7 min, gilt nicht mehr"),
        (GRID, _row(0.0, 400), "ok", "empfangen: 0 W, vor 7 min"),
        (PLUG, _row(1.0, 400), "ok", "empfangen: 1, vor 7 min"),
        (ENERGY, _row(812.3, 45), "error", "empfangen: 812.3 kWh, vor 45 s, gilt nicht mehr"),
        (SOC, _row(None, 5, "3.2 kW"), "error", "nicht lesbar: „3.2 kW“, vor 5 s"),
        (PLUG, _row(2.0, 5), "error", "nicht lesbar: „2“, vor 5 s"),
        (READY, _row(None, 5, ""), "ok", "empfangen: keine Fertig-Zeit, vor 5 s"),
        (READY, _row(0.0, 5), "ok", "empfangen: keine Fertig-Zeit, vor 5 s"),
        (REQUEST_OPTIMIZE_ID, None, "ok", "noch nie angefordert"),
        (REQUEST_OPTIMIZE_ID, _row(1.0, 7200), "ok", "zuletzt angefordert vor 2 h"),
        (HUB_WRITE_FAILED_ID, None, "ok", "keine Störung gemeldet"),
        (HUB_WRITE_FAILED_ID, _row(1.0, 8), "error", "Smarthome meldet: Sollwert nicht übernommen, vor 8 s"),
        (HUB_WRITE_FAILED_ID, _row(1.0, 90), "ok", "keine Störung, letzte Meldung vor 90 s"),
    ],
)
def test_state_of_a_read_signal(ehal_id, row, kind, text):
    assert _match(ehal_id, row) == (kind, text)


def test_ready_by_text_is_readable(monkeypatch):
    monkeypatch.setattr("ui.mqtt_read_match.read_push_ready_by_time", lambda *_a, **_k: "Morgen, 07:00")
    assert _match(READY, _row(None, 5, "Morgen, 07:00")) == ("ok", "empfangen: Morgen, 07:00, vor 5 s")


def test_retained_value_is_shown_as_ignored_until_a_live_one_arrives():
    status = {"retained_ignored": {SOC: _at(20)}}
    assert _match(SOC, None, status=status)[0] == "error"
    assert "ignoriert" in _match(SOC, _row(50.0, 90), status=status)[1]
    assert _match(SOC, _row(50.0, 4), status=status) == ("ok", "empfangen: 50 %, vor 4 s")


def test_after_an_outage_a_held_zero_is_no_longer_valid():
    assert _match(GRID, _row(0.0, 400), link_age_s=400)[0] == "error"
    assert _match(GRID, _row(0.0, 400, before_outage=True))[0] == "error"


def test_without_a_connection_nothing_looks_current():
    kind, text = _match(SOC, _row(62.5, 4), connected=False)
    assert kind == "stale" and text.endswith("derzeit nicht verbunden")


def test_a_signal_that_is_not_activated():
    assert inactive_match(SOC, {"not_activated": {SOC: _at(5)}}) == ("stale", "empfangen, aber nicht aktiviert")
    assert inactive_match(SOC, {}) == ("inactive", "nicht aktiviert")


@pytest.mark.parametrize("age_s", [5.0, 45.0, 200.0, 400.0])
@pytest.mark.parametrize("ehal_id", [SOC, GRID, ENERGY, PLUG])
@pytest.mark.parametrize("value", [0.0, 1.0])
@pytest.mark.parametrize("link_age_s", [3.0, 400.0])
def test_the_list_agrees_with_what_the_optimizer_reads(monkeypatch, ehal_id, value, age_s, link_age_s):
    row = _row(value, age_s)
    signals = {HEARTBEAT_ID: _row(1.0, link_age_s), ehal_id: row}
    monkeypatch.setattr(inbox_store, "_memory", signals)
    monkeypatch.setattr(
        inbox_store, "_last_known", {ehal_id: (value, datetime.fromisoformat(row["last_ts"]))}
    )
    read, _state = inbox_store.read_push_value(ehal_id, now=NOW)
    kind, _text = read_match(ehal_id, signals, {}, connected=True, now=NOW)
    assert (kind == "error") is (read is None)
