"""AppTest: "An Earnie senden" below a finished support package."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store.support_upload import SupportUploadError, UploadReceipt
from tests.apptest.helpers import assert_clean
from ui import support_upload

_SCRIPT = Path(__file__).parent / "scripts" / "run_support_upload.py"


@pytest.fixture
def sends(monkeypatch):
    calls = []

    def send(zip_path, *, code, progress):
        calls.append((zip_path, code))
        progress(0.5)
        progress(1.0)
        return UploadReceipt("20261227-100000-1a2b3c4d", "2027-01-03T09:00:00Z")

    monkeypatch.setattr(support_upload, "upload_available", lambda: True)
    monkeypatch.setattr(support_upload, "send_support_package", send)
    return calls


def _run(path: str = "a.zip") -> AppTest:
    at = AppTest.from_file(str(_SCRIPT), default_timeout=30)
    at.session_state["zip_path"] = path
    at.run()
    assert_clean(at)
    return at


def _send(at: AppTest, *, code: str = "ABCD-EFGH-JKLM", consent: bool = True) -> None:
    at.text_input(key="support_upload_code").set_value(code)
    at.checkbox(key="support_upload_consent").set_value(consent)
    at.button(key="support_upload_send_btn").click().run()


def test_nothing_is_shown_without_a_key(monkeypatch):
    monkeypatch.setattr(support_upload, "upload_available", lambda: False)
    at = _run()
    assert not at.button and not at.markdown


@pytest.mark.parametrize(("code", "consent", "message"), [(" ", True, "Upload-Code"), ("ABCD", False, "Zustimmung")])
def test_code_and_consent_are_required(sends, code, consent, message):
    at = _run()
    _send(at, code=code, consent=consent)
    assert message in at.error[0].value
    assert sends == []


def test_a_sent_package_shows_its_id_and_a_new_package_can_be_sent(sends):
    at = _run()
    _send(at)
    assert_clean(at)
    assert sends == [("a.zip", "ABCD-EFGH-JKLM")]
    assert "20261227-100000-1a2b3c4d" in at.success[0].value
    assert not at.button
    at.session_state["zip_path"] = "b.zip"
    at.run()
    assert not at.success and at.button(key="support_upload_send_btn")


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (SupportUploadError("code_expired"), "abgelaufen"),
        (SupportUploadError("http_500"), "http_500"),
        (OSError("Datei fehlt"), "Datei fehlt"),
    ],
)
def test_a_failed_upload_shows_the_reason_and_can_be_repeated(sends, monkeypatch, error, message):
    def fail(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(support_upload, "send_support_package", fail)
    at = _run()
    _send(at)
    assert message in at.error[0].value
    assert not at.success
    assert at.button(key="support_upload_send_btn")
