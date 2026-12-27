"""SIGTERM ends the service in order with MQTT and stays the system default with the other backends."""
from __future__ import annotations

import signal
import subprocess
import sys

import pytest

import main
from integrations import ehal_live

_CHILD = """
import atexit, os, signal, sys, time
sys.path.insert(0, os.getcwd())
import main
from integrations import ehal_live
ehal_live.is_mqtt_backend = lambda: {mqtt}
atexit.register(lambda: print("released", flush=True))
main._sync_stop_signal()
os.kill(os.getpid(), signal.SIGTERM)
time.sleep(5)
"""


@pytest.fixture
def _restore_handler():
    before = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, before)


@pytest.mark.usefixtures("_restore_handler")
def test_the_handler_follows_the_backend(monkeypatch):
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    for mqtt, handler in ((False, signal.SIG_DFL), (True, main._end_service), (False, signal.SIG_DFL)):
        monkeypatch.setattr(ehal_live, "is_mqtt_backend", lambda mqtt=mqtt: mqtt)
        main._sync_stop_signal()
        assert signal.getsignal(signal.SIGTERM) == handler
    with pytest.raises(SystemExit):
        main._end_service(signal.SIGTERM, None)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends a process on SIGTERM without a handler")
@pytest.mark.parametrize(("mqtt", "output"), [(True, "released"), (False, "")])
def test_sigterm_runs_the_exit_steps_only_with_mqtt(mqtt, output):
    done = subprocess.run(
        [sys.executable, "-c", _CHILD.format(mqtt=mqtt)], capture_output=True, text=True, timeout=120, check=False
    )
    assert done.stdout.strip().endswith(output) and ("released" in done.stdout) is mqtt
