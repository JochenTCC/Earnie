"""Lab only: no request leaves the machine; prices, PV and weather are synthetic.

Active for every Python process started with this directory on ``PYTHONPATH``
(``studies/poc_web_ui/lab.py`` does that for the daemon and the UI). Any host that is not
simulated here and is not loopback raises, so the usage ping and other server calls can
never reach a real server from a measurement run.
"""
from __future__ import annotations

import sys
import os
import json
import math
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import requests

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _days(query: dict) -> tuple[date, date]:
    today = datetime.now(timezone.utc).date()

    def _day(key: str, default: date) -> date:
        raw = (query.get(key) or query.get(f"{key}_date") or [""])[0]
        match = re.match(r"(\d{4}-\d{2}-\d{2})", raw)
        return date.fromisoformat(match.group(1)) if match else default

    return _day("start", today - timedelta(days=1)), _day("end", today + timedelta(days=2))


def _price(query: dict) -> dict:
    start, end = _days(query)
    end = min(end, datetime.now(timezone.utc).date() + timedelta(days=1))
    moment = datetime(start.year, start.month, start.day, tzinfo=timezone.utc)
    stop = datetime(end.year, end.month, end.day, tzinfo=timezone.utc) + timedelta(days=1)
    seconds, prices = [], []
    while moment < stop:
        hour = moment.hour + moment.minute / 60
        seconds.append(int(moment.timestamp()))
        prices.append(round(95 + 45 * math.sin((hour - 13) / 24 * 4 * math.pi) + 12 * math.sin(moment.day), 2))
        moment += timedelta(minutes=15)
    return {"unix_seconds": seconds, "price": prices, "unit": "EUR / MWh", "deprecated": False}


def _forecast_solar() -> dict:
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    watts = {}
    for quarter in range(4 * 24 * 3):
        moment = today + timedelta(minutes=15 * quarter)
        hour = moment.hour + moment.minute / 60
        value = 4200 * math.sin(math.pi * (hour - 8) / 8) if 8 < hour < 16 else 0
        watts[moment.strftime("%Y-%m-%d %H:%M:%S")] = round(max(0.0, value))
    return {"result": {"watts": watts}, "message": {"code": 0, "type": "success"}}


def _open_meteo(query: dict) -> dict:
    start, end = _days(query)
    hours = [datetime(start.year, start.month, start.day) + timedelta(hours=h)
             for h in range(24 * ((end - start).days + 1))]
    hourly: dict = {"time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours]}
    names = [n for part in query.get("hourly", []) for n in part.split(",") if n]
    for name in names:
        if "temperature" in name:
            hourly[name] = [round(10 - 9 * math.cos(2 * math.pi * h.timetuple().tm_yday / 365)
                                  + 3 * math.sin((h.hour - 9) / 24 * 2 * math.pi), 1) for h in hours]
        else:
            hourly[name] = [round(max(0.0, 400 * math.sin(math.pi * (h.hour - 7) / 10)), 1)
                            if 7 < h.hour < 17 else 0.0 for h in hours]
    return {"hourly": hourly, "utc_offset_seconds": 0, "timezone": "UTC"}


def _answer(url: str) -> dict:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    host = parsed.hostname or ""
    if host == "api.energy-charts.info" and parsed.path.endswith("/price"):
        return _price(query)
    if host == "api.forecast.solar":
        return _forecast_solar()
    if host.endswith("open-meteo.com"):
        return _open_meteo(query)
    raise requests.ConnectionError(f"poc_web_ui lab: request to {host!r} blocked")


_real_send = requests.Session.send
_real_urlopen = urllib.request.urlopen


def _send(self, request, **kwargs):
    if (urlparse(request.url).hostname or "") in _LOOPBACK:
        return _real_send(self, request, **kwargs)
    body = json.dumps(_answer(request.url)).encode()
    response = requests.Response()
    response.status_code = 200
    response._content = body
    response.headers["Content-Type"] = "application/json"
    response.encoding = "utf-8"
    response.url = request.url
    response.request = request
    return response


def _urlopen(url, *args, **kwargs):
    target = url if isinstance(url, str) else url.full_url
    if (urlparse(target).hostname or "") not in _LOOPBACK:
        raise urllib.error.URLError("poc_web_ui lab: request blocked")
    return _real_urlopen(url, *args, **kwargs)


requests.Session.send = _send
urllib.request.urlopen = _urlopen


# Switches of ``measure.py``: what single measures are worth.
if os.environ.get("EARNIE_LAB_NO_TRIM") == "1":
    import platform

    platform.libc_ver = lambda *_args, **_kwargs: ("", "")  # ui/web/server.py then keeps freed heap
if os.environ.get("EARNIE_LAB_NO_PYARROW") == "1":
    sys.modules["pyarrow"] = None  # pandas then runs without it
