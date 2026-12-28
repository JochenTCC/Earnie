"""AppTest: "An Earnie senden" below a finished support package."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store.support_upload import SupportUploadError, UploadJob, UploadReceipt
from tests.apptest.helpers import assert_clean
from ui import support_upload

_SCRIPT = Path(__file__).parent / "scripts" / "run_support_upload.py"


@pytest.fixture
def jobs(monkeypatch):
    started = []

    def start(zip_path, *, code):
        job = UploadJob(zip_path)
        started.append((job, code))
        return job

    monkeypatch.setattr(support_upload, "upload_available", lambda: True)
    monkeypatch.setattr(support_upload, "start_upload", start)
    return started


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


def _finish(job: UploadJob, *, error: Exception | None = None) -> None:
    if error is None:
        job.receipt = UploadReceipt("20261227-100000-1a2b3c4d", "2027-01-03T09:00:00Z")
    job.error = error
    job.done.set()


def test_nothing_is_shown_without_a_key(monkeypatch):
    monkeypatch.setattr(support_upload, "upload_available", lambda: False)
    at = _run()
    assert not at.button and not at.markdown


@pytest.mark.parametrize(("code", "consent", "message"), [(" ", True, "Upload-Code"), ("ABCD", False, "Zustimmung")])
def test_code_and_consent_are_required(jobs, code, consent, message):
    at = _run()
    _send(at, code=code, consent=consent)
    assert message in at.error[0].value
    assert jobs == []


def test_reruns_during_the_upload_neither_lose_nor_repeat_it(jobs):
    at = _run()
    _send(at)
    ((job, code),) = jobs
    assert (job.zip_path, code) == ("a.zip", "ABCD-EFGH-JKLM")
    job.share = 0.4
    at.run()
    at.run()
    assert_clean(at)
    assert len(jobs) == 1 and not at.button
    _finish(job)
    at.run()
    assert "20261227-100000-1a2b3c4d" in at.success[0].value
    assert not at.button


def test_a_new_package_can_be_sent_after_the_first(jobs):
    at = _run()
    _send(at)
    at.session_state["zip_path"] = "b.zip"
    at.run()
    assert not at.button
    _finish(jobs[0][0])
    at.run()
    assert not at.success and at.button(key="support_upload_send_btn")


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (SupportUploadError("code_expired"), "abgelaufen"),
        (SupportUploadError("unconfirmed"), "möglicherweise angekommen"),
        (SupportUploadError("http_500"), "http_500"),
        (OSError("Datei fehlt"), "Datei fehlt"),
    ],
)
def test_a_failed_upload_shows_the_reason_and_can_be_repeated(jobs, error, message):
    at = _run()
    _send(at)
    _finish(jobs[0][0], error=error)
    at.run()
    assert message in at.error[0].value
    assert not at.success
    at.button(key="support_upload_send_btn").click().run()
    assert [code for _, code in jobs] == ["ABCD-EFGH-JKLM"] * 2
    assert not at.error


def test_an_error_of_the_previous_package_is_still_shown(jobs):
    at = _run()
    _send(at)
    at.session_state["zip_path"] = "b.zip"
    _finish(jobs[0][0], error=SupportUploadError("code_expired"))
    at.run()
    assert at.error[0].value.startswith("a.zip: ") and "abgelaufen" in at.error[0].value
    assert at.button(key="support_upload_send_btn")


@pytest.mark.parametrize("stored", [True, False])
def test_an_id_that_is_not_stored_must_be_noted(jobs, stored):
    at = _run()
    _send(at)
    job = jobs[0][0]
    job.receipt = UploadReceipt("the-id", "later", stored=stored)
    job.done.set()
    at.run()
    assert_clean(at)
    assert "the-id" in at.success[0].value
    assert [("notieren" in warning.value) for warning in at.warning] == ([] if stored else [True])


def test_the_last_upload_id_is_shown_in_a_new_session(tmp_path):
    def app(folder):
        from ui.support_upload import render_last_sent

        render_last_sent(folder)

    at = AppTest.from_function(app, args=(str(tmp_path),)).run()
    assert not at.caption
    row = '{"sent_at": "2026-12-27T16:21:48", "file_name": "a.zip", "upload_id": "20261227-162148-6fcd8183"}'
    (tmp_path / "support_uploads.jsonl").write_text(row + "\n", encoding="utf-8")
    at.run()
    assert at.caption[0].value == "Letzte gespeicherte Upload-ID: `20261227-162148-6fcd8183` (27.12.2026 16:21, `a.zip`)"
    (tmp_path / "support_uploads.jsonl").write_text("{", encoding="utf-8")
    at.run()
    assert_clean(at)
    assert "nicht lesbar" in at.warning[0].value
