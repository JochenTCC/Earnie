"""AppTest: registration in Info / About and together with an upload."""
from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store.support_upload import SupportUploadError, UploadJob, UploadReceipt
from tests.apptest.helpers import assert_clean
from ui import registration, support_upload

_SCRIPTS = Path(__file__).parent / "scripts"


class Fake:
    def __init__(self, state="none"):
        self.state = state
        self.codes = []
        self.error = None

    def register(self, *, code=""):
        self.codes.append(code)
        if self.error:
            raise SupportUploadError(self.error)
        self.state = "requested"
        return self.state

    def refresh(self):
        self.state = "approved"
        return self.state


@pytest.fixture
def fake(monkeypatch):
    fake = Fake()
    for module in (registration, support_upload):
        monkeypatch.setattr(module, "upload_available", lambda: True)
    monkeypatch.setattr(registration, "registration_state", lambda: fake.state)
    monkeypatch.setattr(registration, "register", fake.register)
    monkeypatch.setattr(registration, "refresh", fake.refresh)
    monkeypatch.setattr(registration, "poll_if_due", lambda: False)
    return fake


@pytest.fixture
def jobs(monkeypatch):
    started = []

    def start(zip_path, *, code):
        started.append((UploadJob(zip_path), code))
        return started[-1][0]

    monkeypatch.setattr(support_upload, "start_upload", start)
    return started


def _run(script, **state):
    at = AppTest.from_file(str(_SCRIPTS / script), default_timeout=30)
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    assert_clean(at)
    return at


def test_nothing_is_shown_without_upload(monkeypatch):
    monkeypatch.setattr(registration, "upload_available", lambda: False)
    at = _run("run_registration.py")
    assert not at.markdown and not at.button


def test_register_needs_consent_then_shows_the_state(fake):
    at = _run("run_registration.py")
    assert at.button(key="install_registration_btn").disabled
    at.checkbox(key="install_registration_consent").check().run()
    at.button(key="install_registration_btn").click().run()
    assert fake.codes == [""]
    assert "angefragt" in at.caption[0].value
    at.button(key="install_registration_refresh_btn").click().run()
    assert "ist registriert" in at.caption[0].value


def test_a_failed_registration_shows_the_reason(fake):
    fake.error = "offline"
    at = _run("run_registration.py", install_registration_consent=True)
    at.button(key="install_registration_btn").click().run()
    assert "nicht erreichbar" in at.error[0].value


def test_an_unreadable_key_is_shown(fake, monkeypatch):
    def broken():
        raise ValueError("kaputt")

    monkeypatch.setattr(registration, "registration_state", broken)
    at = _run("run_registration.py")
    assert "kaputt" in at.warning[0].value and not at.button


def test_a_registered_install_sends_without_a_code(fake, jobs):
    fake.state = "approved"
    at = _run("run_support_upload.py", zip_path="a.zip")
    assert not [box for box in at.checkbox if box.key == "support_upload_register"]
    at.checkbox(key="support_upload_consent").check()
    at.button(key="support_upload_send_btn").click().run()
    assert [code for _, code in jobs] == [""]


@pytest.mark.parametrize("wanted", [True, False])
def test_the_install_is_registered_after_the_upload_when_wanted(fake, jobs, wanted):
    at = _run("run_support_upload.py", zip_path="a.zip")
    at.text_input(key="support_upload_code").set_value("ABCD")
    at.checkbox(key="support_upload_consent").check()
    at.checkbox(key="support_upload_register").set_value(wanted)
    at.button(key="support_upload_send_btn").click().run()
    assert fake.codes == []
    job = jobs[0][0]
    job.receipt = UploadReceipt("20261230-100000-1a2b3c4d", "x")
    job.done.set()
    at.run()
    at.run()
    assert_clean(at)
    assert fake.codes == (["ABCD"] if wanted else [])
    assert bool(at.info) is wanted


def test_the_registration_is_sent_although_a_new_package_was_built(fake, jobs):
    at = _run("run_support_upload.py", zip_path="a.zip")
    at.text_input(key="support_upload_code").set_value("ABCD")
    at.checkbox(key="support_upload_consent").check()
    at.checkbox(key="support_upload_register").check()
    at.button(key="support_upload_send_btn").click().run()
    at.session_state["zip_path"] = "b.zip"
    at.run()
    jobs[0][0].receipt = UploadReceipt("20261230-100000-1a2b3c4d", "x")
    jobs[0][0].done.set()
    at.run()
    assert fake.codes == ["ABCD"] and "angefragt" in at.info[0].value


def test_an_older_registration_result_is_not_shown_after_an_upload(fake, jobs):
    at = _run("run_support_upload.py", zip_path="a.zip", install_registration_result=(False, "alter Fehler"))
    at.text_input(key="support_upload_code").set_value("ABCD")
    at.checkbox(key="support_upload_consent").check()
    at.button(key="support_upload_send_btn").click().run()
    jobs[0][0].receipt = UploadReceipt("20261230-100000-1a2b3c4d", "x")
    jobs[0][0].done.set()
    at.run()
    assert at.success and not at.error


def test_a_refused_upload_corrects_the_state_once(fake, jobs, monkeypatch):
    fake.state = "approved"
    refused = []
    monkeypatch.setattr(support_upload, "apply_refusal", refused.append)
    at = _run("run_support_upload.py", zip_path="a.zip")
    at.checkbox(key="support_upload_consent").check()
    at.button(key="support_upload_send_btn").click().run()
    jobs[0][0].error = SupportUploadError("install_revoked")
    jobs[0][0].done.set()
    at.run()
    at.run()
    assert refused == ["install_revoked"]
    assert "gesperrt" in at.error[0].value


def test_a_refusal_that_cannot_be_stored_is_shown(fake, jobs, monkeypatch):
    def read_only(_code):
        raise OSError("schreibgeschützt")

    fake.state = "approved"
    monkeypatch.setattr(support_upload, "apply_refusal", read_only)
    at = _run("run_support_upload.py", zip_path="a.zip")
    at.checkbox(key="support_upload_consent").check()
    at.button(key="support_upload_send_btn").click().run()
    jobs[0][0].error = SupportUploadError("install_unknown")
    jobs[0][0].done.set()
    at.run()
    assert_clean(at)
    assert "schreibgeschützt" in at.warning[0].value
