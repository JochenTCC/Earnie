"""Config pack (ZIP) for the browser; works without a configuration that loads."""
from __future__ import annotations

from typing import Any

from runtime_store.config_pack import build_config_pack_bytes, default_pack_filename
from ui.web.jobs import run_script
from ui.web.restart import RESTARTING, check_no_upload, restart_soon

_IMPORT_TIMEOUT_SEC = 120


def config_zip() -> tuple[str, bytes]:
    return default_pack_filename(), build_config_pack_bytes()


def import_config(payload: bytes) -> dict[str, Any]:
    """Import in a process of its own (``scripts/import_config_pack.py``), then restart."""
    check_no_upload()
    answer = run_script("scripts.import_config_pack", payload, timeout_sec=_IMPORT_TIMEOUT_SEC, name="Der Import")
    restart_soon()
    return {"message": f"Importiert: {len(answer['written'])} Datei(en). {RESTARTING}", "restarting": True}
