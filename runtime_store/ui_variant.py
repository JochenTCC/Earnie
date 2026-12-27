"""Development switch between the Streamlit UI and the web UI (``EARNIE_UI_SWITCH=1``)."""
from __future__ import annotations

import contextlib
import importlib.util
import os
import sys
import threading
from pathlib import Path

from runtime_store.daemon_heartbeat import served_port_path
from runtime_store.env_vars import is_truthy

STREAMLIT = "streamlit"
WEB = "web"
VARIANTS = (STREAMLIT, WEB)
_FILENAME = "ui_variant"
_LAUNCHER = "scripts.run_streamlit"
_DELAY_SEC = 1.0


def variant_path() -> Path:
    return served_port_path().with_name(_FILENAME)


def switch_enabled() -> bool:
    return is_truthy("UI_SWITCH")


def switch_available() -> bool:
    """True when this process can come up again with the other UI."""
    return (
        switch_enabled()
        and sys.platform == "linux"
        and _LAUNCHER in sys.orig_argv
        and importlib.util.find_spec("streamlit") is not None
    )


def chosen_variant() -> str | None:
    """The UI chosen with the switch; ``None`` without the switch or before the first choice."""
    path = variant_path()
    if not switch_enabled() or not path.is_file():
        return None
    value = path.read_text(encoding="utf-8").strip()
    if value not in VARIANTS:
        raise ValueError(f"{path}: {STREAMLIT} oder {WEB} erwartet (erhalten: {value!r}).")
    return value


def choose(variant: str) -> None:
    """Store the UI for this and every later start."""
    if variant not in VARIANTS:
        raise ValueError(f"Unbekannte Oberfläche: {variant!r}.")
    if not switch_available():
        raise ValueError("Der Wechsel der Oberfläche ist hier nicht verfügbar (EARNIE_UI_SWITCH=1).")
    path = variant_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{variant}\n", encoding="utf-8")


def _keep_open_files_out_of_the_next_process() -> None:
    for name in os.listdir("/proc/self/fd"):
        if int(name) > 2:
            with contextlib.suppress(OSError):
                os.set_inheritable(int(name), False)


def _replace_process() -> None:
    sys.stdout.flush()
    _keep_open_files_out_of_the_next_process()
    os.environ.pop("EARNIE_WEB_UI_PORT", None)
    os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])


def restart_with_chosen_variant() -> None:
    """Replace this process after the answer to the browser is out."""
    timer = threading.Timer(_DELAY_SEC, _replace_process)
    timer.daemon = True
    timer.start()
