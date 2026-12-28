"""Restart Earnie from the web UI: the process replaces itself with a new one.

With the web UI there is one process. It cannot be stopped and started from a page it serves
itself, so Start and Stop of the Streamlit page do not exist here. ``exec`` keeps the process id,
a container therefore goes on running.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading

from runtime_store.migration.gate import daemon_refuse_message, migration_blocks_normal_startup, plan_for_active_config
from runtime_store.support_upload import upload_running
from scripts.run_web import web_ui_selected

logger = logging.getLogger(__name__)

RESTARTING = "Earnie startet neu. Die Seite lädt sich danach selbst neu."

# The answer to the browser has to be out before the process is replaced.
_DELAY_SEC = 1.0


def _replace_process() -> None:
    logger.info("Neustart über die Weboberfläche")
    logging.shutdown()
    sys.stdout.flush()
    command = [sys.executable, *sys.orig_argv[1:]]
    if os.name == "nt":
        command = [subprocess.list2cmdline([part]) for part in command]
    os.execv(sys.executable, command)


def check_no_upload() -> None:
    """Raises ``ValueError`` while a support package is being sent."""
    if upload_running():
        raise ValueError("Gerade wird ein Support-Paket gesendet. Bitte warten, bis es fertig ist.")


def check_restart() -> None:
    """Raises ``ValueError`` when Earnie would not come up again."""
    if web_ui_selected():
        return
    plan = plan_for_active_config()
    if migration_blocks_normal_startup(plan):
        raise ValueError(daemon_refuse_message(plan))


def restart_soon() -> None:
    check_restart()
    timer = threading.Timer(_DELAY_SEC, _replace_process)
    timer.daemon = True
    timer.start()
