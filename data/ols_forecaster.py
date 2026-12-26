"""Earnie OLS price model as an Earnie-TarEd ``Forecaster``."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from data.price_forecast_model import PriceForecastModel, predict_prices
from optimizer.slot_duration import floor_to_hour_slot, normalize_quarter_hour_slot

METHOD_OLS = "ols"
SLOT = timedelta(minutes=15)


@dataclass(frozen=True)
class SeamAnchor:
    """Offset [ct/kWh] at the first predicted slot that decays into the rolling bias."""

    start: datetime
    anchor_cent: float
    decay_hours: float

    def __post_init__(self) -> None:
        if self.start.tzinfo is None:
            raise ValueError("SeamAnchor.start muss timezone-aware sein.")
        if self.decay_hours <= 0:
            raise ValueError("SeamAnchor.decay_hours muss > 0 sein.")

    def weight(self, slot: datetime) -> float:
        """Share of the anchor in the offset of ``slot``, 0…1."""
        slot_hour = slot.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        start_hour = self.start.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        hours = (slot_hour - start_hour).total_seconds() / 3600.0
        if hours <= 0:
            return 1.0
        return max(0.0, 1.0 - hours / self.decay_hours)


class OlsForecaster:
    """EPEX [ct/kWh] per 15-minute slot from the OLS model, plus an optional live bias."""

    def __init__(
        self,
        model: PriceForecastModel,
        feature_frame: pd.DataFrame,
        *,
        tz: ZoneInfo,
        bias_cent: float | None = None,
        seam: SeamAnchor | None = None,
    ) -> None:
        if seam is not None and bias_cent is None:
            raise ValueError("Ein Preis-Anschluss (seam) braucht einen live bias.")
        self.model = model
        self.feature_frame = feature_frame
        self.tz = tz
        self.bias_cent = bias_cent
        self.seam = seam

    def offset_cent(self, slot: datetime) -> float | None:
        """Correction [ct/kWh] added to the model price of ``slot``; None without a live bias."""
        if self.bias_cent is None:
            return None
        bias = float(self.bias_cent)
        if self.seam is None:
            return bias
        return bias + (self.seam.anchor_cent - bias) * self.seam.weight(slot)

    def forecast(self, known: Mapping[datetime, float], start: datetime, end: datetime) -> dict[datetime, float]:
        """``{UTC slot: price [ct/kWh]}`` for ``[start, end)``; slots without features are left out."""
        result: dict[datetime, float] = {}
        slot = start.astimezone(UTC)
        end_utc = end.astimezone(UTC)
        while slot < end_utc:
            epex = self._predict(slot)
            if epex is not None:
                offset = self.offset_cent(slot)
                result[slot] = float(epex) if offset is None else float(epex) + offset
            slot += SLOT
        return result

    def _predict(self, slot_utc: datetime) -> float | None:
        key = normalize_quarter_hour_slot(slot_utc.astimezone(self.tz))
        index = self.feature_frame.index
        lookup = key.replace(tzinfo=None) if index.tz is None else key
        if lookup not in index:
            lookup = floor_to_hour_slot(lookup)
            if lookup not in index:
                return None
        return float(predict_prices(self.model, self.feature_frame.loc[[lookup]])[0])
