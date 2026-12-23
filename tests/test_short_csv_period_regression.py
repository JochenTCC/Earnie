"""Regression: a CSV shorter than a year was shown as "Jahresverbrauch" and compared with a year."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from ui.consumption_display import panel
from ui.consumption_display.aggregation import annual_kwh_from_bundle, short_period_label
from ui.consumption_display.types import ConsumptionDisplayMode, ConsumptionSeriesBundle


def _bundle(start: datetime, hours: int, *, actual: float, model: float) -> ConsumptionSeriesBundle:
    return ConsumptionSeriesBundle(
        timestamps=[(start + timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S") for i in range(hours)],
        consumer_series={},
        baseload=[model] * hours,
        actual_total=[actual] * hours,
    )


class _Page:
    def __init__(self):
        self.metrics: list[tuple[str, str]] = []
        self.infos: list[str] = []

    def metric(self, label, value):
        self.metrics.append((label, value))

    def info(self, text):
        self.infos.append(text)

    def caption(self, text):
        pass

    def columns(self, count):
        return [self] * count


def _render(monkeypatch, bundle, *, annual_kwh):
    page = _Page()
    monkeypatch.setattr(panel, "st", page)
    panel._render_metrics(
        ConsumptionDisplayMode.CSV_VALIDATION,
        bundle,
        annual_kwh=annual_kwh,
        actual_total_label="Ist-Jahresverbrauch (CSV)",
    )
    return page


def test_short_csv_is_labelled_with_its_period_and_compared_with_the_same_period(monkeypatch):
    bundle = _bundle(datetime(2026, 10, 1), 84 * 24, actual=1.0, model=1.05)
    page = _render(monkeypatch, bundle, annual_kwh=9000.0)
    assert page.metrics == [
        ("Ist-Verbrauch 01.10.–23.12.", "2016 kWh"),
        ("Modell-Verbrauch 01.10.–23.12.", "2117 kWh"),
    ]
    assert page.infos == []  # before: 2016 kWh against 9000 kWh a year


def test_short_csv_still_names_a_real_deviation(monkeypatch):
    bundle = _bundle(datetime(2026, 10, 1), 84 * 24, actual=1.0, model=2.0)
    page = _render(monkeypatch, bundle, annual_kwh=9000.0)
    assert len(page.infos) == 1 and "01.10.–23.12." in page.infos[0]


def test_full_year_keeps_the_annual_labels(monkeypatch):
    page = _render(monkeypatch, _bundle(datetime(2025, 1, 1), 8760, actual=1.0, model=1.0), annual_kwh=8760.0)
    assert [label for label, _ in page.metrics] == ["Ist-Jahresverbrauch (CSV)", "Modell-Jahresverbrauch"]


def test_full_year_in_local_time_is_a_year():
    """8759 rows: the spring hour does not exist, the autumn hour is stored once."""
    assert short_period_label(_bundle(datetime(2025, 1, 1), 8759, actual=1.0, model=1.0)) is None


def test_period_over_new_year_names_the_years():
    assert short_period_label(_bundle(datetime(2025, 12, 1), 48 * 24, actual=1.0, model=1.0)) == "01.12.2025–17.01.2026"


def test_equal_base_load_fits_the_period_not_a_year():
    """The rest of the period was spread over 8760 h, so the model came out far too low."""
    from ui.house_config_historical_modes import _baseload_display_equal

    probe = _bundle(datetime(2026, 10, 1), 84 * 24, actual=1.0, model=0.0)
    display, kwh, caption = _baseload_display_equal(probe, annual_kwh=9000.0, resolved=[])
    assert kwh == pytest.approx(2016.0)
    assert annual_kwh_from_bundle(display) == pytest.approx(2016.0)
    assert "01.10.–23.12." in caption and "kWh/a" not in caption
