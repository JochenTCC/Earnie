"""AppTest: a failing Open-Meteo archive stops only the cons_data chart, not the page.

The cons_data panel models PV from the Open-Meteo archive. A timeout (or an HTTP error after
the last retry) there used to end the
whole Scenario Explorer page in a traceback: no run buttons, and a consent answer clicked in
the same rerun was lost.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import requests
from streamlit.testing.v1 import AppTest

from opendata.http import ApiUnreachableError
from runtime_store import usage_ping

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_backtesting.py"
_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"


_TIMEOUT = ApiUnreachableError(f"API nicht erreichbar ({_ARCHIVE_URL}): ReadTimeout")
# What the session raises once every retry of a rate-limited request is used up.
_RATE_LIMITED = requests.HTTPError(f"429 for url: {_ARCHIVE_URL}")


@pytest.fixture(params=[_TIMEOUT, _RATE_LIMITED], ids=["timeout", "http_429"])
def archive_times_out(request, monkeypatch, tmp_path):
    from data import open_meteo_solar_archive as archive

    def _timeout(**_kwargs):
        raise request.param

    monkeypatch.setattr(archive, "_fetch_hourly_archive_chunk", _timeout)
    monkeypatch.setattr(archive, "_fetch_archive_payload", _timeout)
    # A climate bundle cached by an earlier test (disk or memory) would hide the call.
    monkeypatch.setenv("EARNIE_OPEN_METEO_CACHE_PATH", str(tmp_path / "open_meteo_empty"))
    archive.clear_open_meteo_bundle_mem_cache()
    yield request.param
    archive.clear_open_meteo_bundle_mem_cache()


@pytest.fixture
def consent_unset(monkeypatch):
    monkeypatch.delenv("EARNIE_USAGE_PING", raising=False)
    monkeypatch.delenv("EARNIE_CLOUD_DEMO", raising=False)
    monkeypatch.setattr(usage_ping, "spawn_maybe_send_ping", lambda: False)


def _chart_errors(at: AppTest) -> list[str]:
    return [err.value for err in at.error if "Open-Meteo" in err.value]


def test_archive_timeout_shows_an_error_box_and_keeps_the_run_controls(archive_times_out):
    at = AppTest.from_file(str(_SCRIPT), default_timeout=30).run()

    assert not at.exception
    errors = _chart_errors(at)
    assert len(errors) == 1
    assert _ARCHIVE_URL in errors[0]
    assert str(archive_times_out) in errors[0]
    assert "PV" in errors[0]
    assert [b for b in at.button if b.key == "backtesting_run_btn"]
    assert [b for b in at.button if b.key == "backtesting_cons_data_generate_btn"]


def test_consent_answer_is_saved_in_the_rerun_that_hits_the_timeout(
    archive_times_out, consent_unset
):
    at = AppTest.from_file(str(_SCRIPT), default_timeout=30).run()
    assert usage_ping.load_state().get("consent", "unset") == "unset"

    at.button(key="usage_ping_dialog_no").click().run()

    assert not at.exception
    assert usage_ping.load_state()["consent"] == "off"
    assert _chart_errors(at)
