"""Open-Meteo archive and forecast (https://open-meteo.com/, data CC BY 4.0), all times in UTC."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from opendata.http import Session

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
MODEL_META_URL = "https://api.open-meteo.com/data/{model}/static/meta.json"
MODEL_ICON_D2 = "dwd_icon_d2"
MODEL_RUN_SETTLE_S = 600.0
MAX_FORECAST_DAYS = 16
# Archive: recent days are filled from forecast models, later replaced by ERA5 reanalysis.
ARCHIVE_SETTLE_DAYS = 7


@dataclass(frozen=True)
class ModelRun:
    """Latest run of a weather model; epoch seconds, interval in seconds."""

    available_at: float
    interval_s: float

    @property
    def usable_at(self) -> float:
        return self.available_at + MODEL_RUN_SETTLE_S

    @property
    def next_expected_at(self) -> float:
        return self.usable_at + self.interval_s


def _hourly(variables: str | Sequence[str]) -> str:
    return variables if isinstance(variables, str) else ",".join(variables)


def utc_forecast_params(forecast_days: int) -> dict[str, Any]:
    """Query parameters of the UTC forecast window, with one past and one extra forecast day."""
    return {
        "timezone": "UTC",
        "past_days": 1,
        "forecast_days": min(MAX_FORECAST_DAYS, forecast_days + 1),
    }


def model_run(session: Session, model: str) -> ModelRun:
    """Latest published run of ``model``; an incomplete answer raises ``ValueError``."""
    url = MODEL_META_URL.format(model=model)
    payload = session.get_json(url, {})
    try:
        return ModelRun(
            available_at=float(payload["last_run_availability_time"]),
            interval_s=float(payload["update_interval_seconds"]),
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Open-Meteo: Laufzeiten von {model} unvollständig") from exc


def archive(
    session: Session,
    *,
    latitude: float,
    longitude: float,
    start_date: date,
    end_date: date,
    hourly: str | Sequence[str],
    extra_params: dict[str, Any] | None = None,
    cached: bool = False,
) -> dict[str, Any]:
    """Archive payload for the UTC days ``start_date`` … ``end_date``; ``cached`` uses the disk cache."""
    params: dict[str, Any] = {
        "latitude": latitude,
        "longitude": longitude,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "hourly": _hourly(hourly),
        "timezone": "UTC",
        **(extra_params or {}),
    }
    if cached:
        return session.get_json_cached(
            ARCHIVE_URL, params, last_day=end_date, settle_days=ARCHIVE_SETTLE_DAYS
        )
    return session.get_json(ARCHIVE_URL, params)


def previous_runs(
    session: Session,
    *,
    latitude: float,
    longitude: float,
    start_date: date,
    end_date: date,
    hourly: str | Sequence[str],
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Archived forecasts per UTC day; ``_previous_day1`` = 24 h earlier, from 2024-01-19, gaps ``null``."""
    params: dict[str, Any] = {
        "latitude": latitude,
        "longitude": longitude,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "hourly": _hourly(hourly),
        "timezone": "UTC",
        **(extra_params or {}),
    }
    return session.get_json_cached(
        PREVIOUS_RUNS_URL, params, last_day=end_date, settle_days=ARCHIVE_SETTLE_DAYS
    )


def forecast(
    session: Session,
    *,
    latitude: float | Sequence[float],
    longitude: float | Sequence[float],
    forecast_days: int,
    hourly: str | Sequence[str],
    extra_params: dict[str, Any] | None = None,
) -> Any:
    """Forecast payload, ``forecast_days`` from today; coordinate sequences give one entry per location."""
    params: dict[str, Any] = {
        "latitude": latitude if isinstance(latitude, (int, float)) else ",".join(str(v) for v in latitude),
        "longitude": longitude if isinstance(longitude, (int, float)) else ",".join(str(v) for v in longitude),
        "hourly": _hourly(hourly),
        **utc_forecast_params(forecast_days),
        **(extra_params or {}),
    }
    return session.get_json(FORECAST_URL, params)
