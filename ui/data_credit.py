"""Credit line for third-party data at the end of every page that shows them (CC BY 4.0).

Open-Meteo and Energy-Charts require a visible credit with link, licence and a hint that the
data were changed. ``ui/navigation.py`` appends the line, so it also shows when a page returns
early (not after ``st.stop()``, which the pages use only for an error without a result). Values computed from the data count as well (PV forecast, heat demand, plan, costs).
"""
from __future__ import annotations

import streamlit as st

_CC_BY = "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)"

# ``best_match`` is DWD ICON in Central Europe, the archive is ERA5 (Copernicus) and ECMWF IFS;
# the EU grid of the price forecast adds national models, hence "u. a.".
WEATHER_CREDIT = (
    f"Wetterdaten: [Open-Meteo.com](https://open-meteo.com/) ({_CC_BY}), u. a. aus Modellen von "
    "DWD (ICON), ECMWF und Copernicus, von Earnie weiterverarbeitet"
)
# "u. a.": live prices can also come from ENTSO-E or aWATTar and the cache mixes the sources;
# the price forecast always uses the power generation data of Energy-Charts.
POWER_MARKET_CREDIT = (
    "Börsenpreise und EU-Stromerzeugung: u. a. [Energy-Charts](https://energy-charts.info) "
    f"(Fraunhofer ISE; Preise: Bundesnetzagentur | SMARD.de, {_CC_BY}), von Earnie weiterverarbeitet"
)
PLACE_SEARCH_CREDIT = (
    "Ortsdaten: [GeoNames](https://www.geonames.org/) über "
    f"[Open-Meteo.com](https://open-meteo.com/) ({_CC_BY})"
)

_WEATHER_AND_MARKET = (WEATHER_CREDIT, POWER_MARKET_CREDIT)

# Keys = ``url_path`` values from ``ui/navigation.py``; every page needs an entry, ``()`` = no such data.
PAGE_CREDITS: dict[str, tuple[str, ...]] = {
    "cockpit": _WEATHER_AND_MARKET,
    "monitor": _WEATHER_AND_MARKET,
    "devices": _WEATHER_AND_MARKET,
    "consumer-analysis": _WEATHER_AND_MARKET,
    "price-forecast": _WEATHER_AND_MARKET,
    "scenario-explorer": _WEATHER_AND_MARKET,
    "setup": (WEATHER_CREDIT, PLACE_SEARCH_CREDIT),
    "house-config": (WEATHER_CREDIT,),
    "scenario-editor": (),
    "tariffs": (),
    "smarthome-backend": (),
    "ehal-com": (),
    "optimizer-daemon": (),
}


def render_data_credit(url_path: str) -> None:
    """One small caption with the sources of the page; the Cockpit's demo house has invented data."""
    credits = PAGE_CREDITS[url_path]
    if not credits:
        return
    if url_path == "cockpit":
        from ui import cockpit_demo

        if cockpit_demo.active():
            return
    st.caption(" · ".join(credits))
