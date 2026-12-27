"""AppTest-Smoketest für EHAL-Com / Loxone-Debug, offline ohne Zugangsdaten."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_loxone_debug.py"


@pytest.fixture(autouse=True)
def _no_loxone_credentials(monkeypatch):
    monkeypatch.delenv("LOXONE_IP", raising=False)
    monkeypatch.delenv("LOXONE_USER", raising=False)
    monkeypatch.delenv("LOXONE_PASS", raising=False)
    monkeypatch.setattr(
        "ui.loxone_debug.loxone_env_configured", lambda: False
    )


def test_renders_without_exception():
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert not at.exception


def test_title_and_missing_credentials_notice():
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert at.title[0].value == "🔗 EHAL-Com"
    assert any(
        "Zugangsdaten fehlen" in caption.value for caption in at.caption
    )


def test_backend_selector_moved_to_smarthome_backend_page():
    """No backend selectbox here; a caption points to Smarthome-Backend."""
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert not any(sb.label == "Smarthome-Backend" for sb in at.selectbox)
    assert any(
        "Smarthome-Backend" in caption.value for caption in at.caption
    )
    assert not any(sh.value == "Anbindung" for sh in at.subheader)


def test_signal_list_replaces_mapping_chapter():
    """The page shows Signalliste and no Loxone mapping chapter."""
    at = AppTest.from_file(str(_SCRIPT)).run()
    assert not any(sh.value == "Loxone Struktur → EHAL Mapping" for sh in at.subheader)
    assert any(sh.value == "Signalliste" for sh in at.subheader)
