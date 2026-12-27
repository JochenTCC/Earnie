"""Warning about missing or only hourly exchange prices, shown on the Monitor and the Cockpit."""
from __future__ import annotations

from datetime import datetime, timedelta

import config
from runtime_store import market_price_status as mps
from ui.chart_context import live_now
from ui.frontend import st


def _uses_quarter_hour_prices() -> bool:
    settings = config.get_resolved_runtime_settings() or {}
    specs = (settings.get("_import_tariff_spec"), settings.get("_export_tariff_spec"))
    return any(
        spec and spec.get("type") == "spot_hourly" and spec.get("settlement_mtu") != "60min"
        for spec in specs
    )


def market_price_notice() -> tuple[str, str] | None:
    """(kind, text) while the exchange prices are missing or only hourly, else ``None``."""
    status = mps.load_status()
    problem = mps.current_problem(status, live_now())
    if problem == mps.PROBLEM_UNAVAILABLE:
        return "error", (
            "**Keine Börsenstrompreise:** ENTSO-E, Energy-Charts und aWATTar liefern keine Preise. "
            "Earnie kann gerade nicht neu planen."
        )
    elif problem == mps.PROBLEM_MISSING:
        since = datetime.fromisoformat(status["missing_from"])
        return "warning", (
            f"**Börsenstrompreise unvollständig:** Ab {since:%d.%m. %H:%M} Uhr fehlen die Preise. "
            "Earnie plant dort mit geschätzten Preisen und fragt weiter nach."
        )
    elif problem == mps.PROBLEM_HOURLY and _uses_quarter_hour_prices():
        until = datetime.fromisoformat(status["hourly_last"]) + timedelta(minutes=15)
        return "warning", (
            f"**Nur Stundenpreise bis {until:%d.%m. %H:%M} Uhr:** ENTSO-E und Energy-Charts liefern "
            "nicht alle Viertelstundenpreise. Earnie rechnet ersatzweise mit den Stundenpreisen von "
            "aWATTar und fragt weiter nach."
        )
    return None


def render_market_price_notice() -> None:
    """Warn when the exchange prices are missing or only hourly (source outage)."""
    notice = market_price_notice()
    if notice is not None:
        kind, text = notice
        getattr(st, kind)(text)
