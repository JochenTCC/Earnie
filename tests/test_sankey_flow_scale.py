"""Monitor Sankey: the drawn height follows the total power flow (reference: 7-day peak)."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone

import plotly.graph_objects as go
import pytest

from runtime_store import power_flow_peak
from ui import sankey, sankey_scale


def _fig(height: int = 400) -> go.Figure:
    fig = go.Figure(data=[go.Sankey(node={"label": ["a", "b"]}, link={"source": [0], "target": [1], "value": [1]})])
    fig.update_layout(height=height)
    return fig


# --- pure scale functions -------------------------------------------------------------


def test_source_flow_sums_only_the_sources():
    # Export (grid < 0) and charging (battery < 0) are sinks, not sources.
    assert power_flow_peak.source_flow_kw(5.0, -2.0, -1.0) == 5.0
    assert power_flow_peak.source_flow_kw(1.0, 2.0, 3.0) == 6.0


def test_low_flow_is_clamped_to_the_floor():
    assert sankey_scale.flow_fraction(0.5, 12.0, floor=0.3) == 0.3


def test_mid_flow_is_proportional_in_steps():
    assert sankey_scale.flow_fraction(6.0, 12.0, floor=0.3) == 0.5
    # 6.2 / 12 = 0.517 → same step as 6.0: small changes do not move the figure.
    assert sankey_scale.flow_fraction(6.2, 12.0, floor=0.3) == 0.5


def test_flow_above_the_reference_is_clamped_to_full_height():
    assert sankey_scale.flow_fraction(15.0, 12.0, floor=0.3) == 1.0


def test_many_consumers_at_low_power_keep_room_for_their_labels():
    floor = sankey_scale.floor_fraction(550, consumer_count=10)
    assert floor == pytest.approx((60 + 11 * 30) / 550)
    assert sankey_scale.flow_fraction(0.3, 12.0, floor=floor) == pytest.approx(floor, abs=1e-4)


def test_floor_never_exceeds_the_full_height():
    assert sankey_scale.floor_fraction(280, consumer_count=20) == 1.0


def test_reference_must_be_positive():
    with pytest.raises(ValueError, match="Bezugsleistung"):
        sankey_scale.flow_fraction(1.0, 0.0, floor=0.3)



# --- 7-day peak from the Produktiv-Log --------------------------------------------------


def _entry(pv: float, grid: float, battery: float, *, closed: dict | None = None) -> dict:
    entry = {"consumption_snapshot": {"pv_kw": pv, "grid_kw": grid, "battery_kw": battery, "house_kw": pv + grid + battery}}
    if closed is not None:
        entry["closed_interval"] = closed
    return entry


def test_peak_is_the_highest_source_sum_of_the_window(monkeypatch):
    seen: dict = {}

    def _load(start, end):
        seen["span_days"] = (end - start).days
        return [_entry(2.0, 1.0, 0.0), _entry(8.0, -3.0, 2.5), _entry(0.0, 4.0, 0.0)]

    monkeypatch.setattr(power_flow_peak.optimization_history, "load_replay_entries_between", _load)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    assert power_flow_peak.peak_source_flow_kw(now=now) == 10.5
    assert seen["span_days"] == 7


def test_peak_also_reads_the_closed_interval_mean(monkeypatch):
    closed = {"sample_count": 99, "pv_kw": 9.0, "grid_kw": 3.0, "battery_kw": 0.0}
    monkeypatch.setattr(
        power_flow_peak.optimization_history,
        "load_replay_entries_between",
        lambda start, end: [_entry(1.0, 0.5, 0.0, closed=closed)],
    )
    assert power_flow_peak.peak_source_flow_kw() == 12.0


def test_no_history_gives_no_reference(monkeypatch):
    monkeypatch.setattr(
        power_flow_peak.optimization_history, "load_replay_entries_between", lambda start, end: []
    )
    assert power_flow_peak.peak_source_flow_kw() is None


# --- applied to the figure ----------------------------------------------------------------


_LIVE = {"pv": 3.0, "grid": 3.0, "battery": -1.0, "house": 5.0}


def test_desktop_returns_the_share_for_the_box_and_leaves_the_trace_full():
    fig = _fig(400)
    caption, fraction = sankey._apply_flow_scale(fig, _LIVE, reference_kw=12.0, consumer_count=2, phone=False)
    assert fraction == 0.5
    # The trace fills its box; the box itself shrinks (no empty space below the Sankey).
    assert fig.data[0].domain.y is None
    assert fig.layout.height == 400
    assert "Gesamtleistung 6,00 kW" in caption
    assert "Spitze der letzten 7 Tage (12,00 kW)" in caption


def test_phone_scales_the_figure_height_instead():
    fig = _fig(400)
    _caption, fraction = sankey._apply_flow_scale(fig, _LIVE, reference_kw=12.0, consumer_count=2, phone=True)
    assert fraction == 0.5
    assert fig.layout.height == 200
    assert fig.data[0].domain.y is None


def test_without_reference_the_height_stays_and_the_caption_says_so():
    fig = _fig(400)
    caption, fraction = sankey._apply_flow_scale(fig, _LIVE, reference_kw=None, consumer_count=2, phone=False)
    assert fraction == 1.0
    assert fig.layout.height == 400
    assert fig.data[0].domain.y is None
    assert "Höhe des Diagramms ist fest" in caption


def test_unreadable_log_shows_the_error_and_keeps_the_full_height(monkeypatch):
    from runtime_store.optimization_history import HistoryReadError
    import ui.history_read_error as read_error

    def _boom():
        raise HistoryReadError("kaputt")

    shown: list[str] = []
    monkeypatch.setattr(sankey, "_flow_reference_kw", _boom)
    monkeypatch.setattr(read_error.st, "error", shown.append)
    fig = _fig(400)
    assert sankey._scale_live_flow_sankey(fig, _LIVE, None) == (None, 1.0)
    assert fig.data[0].domain.y is None
    assert shown and "kaputt" in shown[0]


# --- through the Monitor fragment body ---------------------------------------------------


class _FakeSt:
    def __init__(self) -> None:
        self.captions: list[str] = []
        self.charts: list[go.Figure] = []
        self.markdowns: list[str] = []

    def write(self, *_args, **_kwargs) -> None:
        pass

    def markdown(self, text: str = "", **_kwargs) -> None:
        self.markdowns.append(text)

    @contextmanager
    def container(self, **_kwargs):
        yield

    def caption(self, text: str = "", **_kwargs) -> None:
        self.captions.append(text)

    def plotly_chart(self, fig, **_kwargs) -> None:
        self.charts.append(fig)


def test_monitor_shrinks_the_sankey_box_to_the_current_flow(monkeypatch):
    import config
    from ui import chart_aspect, s2_viewport

    fake = _FakeSt()
    monkeypatch.setattr(sankey, "st", fake)
    monkeypatch.setattr(chart_aspect, "st", fake)
    monkeypatch.setattr(chart_aspect, "is_phone_request", lambda: False)
    monkeypatch.setattr(s2_viewport, "is_phone_request", lambda: False)
    monkeypatch.setattr(config, "get_ui_chart_aspect_ratio", lambda cid: {"sankey": 2.0}[cid])
    monkeypatch.setattr(sankey, "reload_runtime_config", lambda: None)
    monkeypatch.setattr(sankey.run_state, "load_run_state", lambda: None)
    monkeypatch.setattr(sankey.produktiv, "produktiv_caption", lambda _s: "")
    monkeypatch.setattr(sankey.live_consumption, "fetch_live_flex_kw_for_ui", lambda _s: {})
    monkeypatch.setattr(sankey, "_sankey_breakdown_consumers", lambda: [])
    monkeypatch.setattr(sankey, "_flow_reference_kw", lambda: 12.0)
    monkeypatch.setattr(sankey.ehal_live, "read_live_power_kw", lambda: dict(_LIVE))

    sankey._render_live_power_flow_body(current_soc=50.0)

    assert len(fake.charts) == 1
    # Half the peak flows: the box is half as high (2:1 → 4:1, min height 300 → 150 px)
    # and the trace fills it, so nothing stays empty below the Sankey.
    assert fake.charts[0].data[0].domain.y is None
    box_css = [text for text in fake.markdowns if "aspect-ratio" in text]
    assert box_css and "aspect-ratio: 4 / 1" in box_css[0]
    assert "min-height: 150px" in box_css[0]
    assert any("Spitze der letzten 7 Tage (12,00 kW)" in text for text in fake.captions)