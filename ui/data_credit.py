"""Credit line for third-party data on every page that shows them (CC BY 4.0: Open-Meteo, Energy-Charts).

Licence requires a visible credit with link, licence and a hint that the data were changed.
"""
from __future__ import annotations

from ui.frontend import st

_CC_BY = "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)"

# best_match: DWD ICON; archive: ERA5 (Copernicus), ECMWF IFS; price-forecast grid adds national models
WEATHER_CREDIT = (
    f"Wetterdaten: [Open-Meteo.com](https://open-meteo.com/) ({_CC_BY}), u. a. aus Modellen von "
    "DWD (ICON), ECMWF und Copernicus, von Earnie weiterverarbeitet"
)
# live prices: also ENTSO-E or aWATTar; price forecast: Energy-Charts generation data
POWER_MARKET_CREDIT = (
    "Börsenpreise und EU-Stromerzeugung: u. a. [Energy-Charts](https://energy-charts.info) "
    f"(Fraunhofer ISE; Preise: Bundesnetzagentur | SMARD.de, {_CC_BY}), von Earnie weiterverarbeitet"
)
PLACE_SEARCH_CREDIT = (
    "Ortsdaten: [GeoNames](https://www.geonames.org/) über "
    f"[Open-Meteo.com](https://open-meteo.com/) ({_CC_BY})"
)

_WEATHER_AND_MARKET = (WEATHER_CREDIT, POWER_MARKET_CREDIT)

# keys = ``url_path`` of ``ui/navigation.py``; every page needs an entry, ``()`` = no such data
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
    """Caption with the data sources of the page; none for pages without or for the Cockpit demo."""
    credits = PAGE_CREDITS[url_path]
    if not credits:
        return
    if url_path == "cockpit":
        from ui import cockpit_demo

        if cockpit_demo.active():
            return
    st.caption(" · ".join(credits))
