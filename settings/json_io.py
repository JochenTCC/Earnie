"""JSON-Lese- und Schreib-Hilfen für Konfigurationsdateien."""
from __future__ import annotations

import json
import logging
import os
import stat
import tempfile
import time


def read_json_dict(path: str) -> dict:
    """Liest JSON mit UTF-8; Fallback cp1252 (häufig bei manueller Bearbeitung auf Windows/Synology)."""
    last_decode_error: UnicodeDecodeError | None = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            with open(path, "r", encoding=encoding) as f:
                return json.load(f)
        except UnicodeDecodeError as e:
            last_decode_error = e
        except json.JSONDecodeError as e:
            # from None: avoid debugger/cause-chain focus on stdlib JSONDecodeError
            raise ValueError(
                f"Kritischer Konfigurationsfehler: '{path}' enthält ungültiges JSON "
                f"(Zeile {e.lineno}, Spalte {e.colno}): {e.msg}"
            ) from None
    raise ValueError(
        f"Konfigurationsdatei '{path}' ist weder UTF-8 noch cp1252 "
        f"(z. B. Umlaute wie in 'Wärmepumpe'). Bitte als UTF-8 speichern."
    ) from last_decode_error


def _is_tariff_track_path(path: str) -> bool:
    """True when ``path`` is a tariff-track file or template (no earnie_data_model stamp)."""
    from pathlib import Path

    from runtime_store.data_model import is_tariff_track_file

    return is_tariff_track_file(Path(path).name)


def refuse_shadow_config_write(path: str) -> None:
    """Raise ``ConfigReadOnlyError`` when Shadow mode protects ``path`` (config dir)."""
    from runtime_store.shadow.mode import is_shadow_config_readonly

    if is_shadow_config_readonly():
        from runtime_store.persist_paths import config_dir
        from runtime_store.shadow.errors import ConfigReadOnlyError

        try:
            from pathlib import Path

            target = Path(path).resolve()
            cfg_root = Path(config_dir()).resolve()
            if target == cfg_root or cfg_root in target.parents:
                raise ConfigReadOnlyError(
                    f"Shadow Mode: Konfiguration schreibgeschützt ({path})"
                )
        except ConfigReadOnlyError:
            raise
        except Exception:
            # If path resolution fails, still refuse config-dir writes by string check
            cfg = config_dir().replace("\\", "/").rstrip("/")
            norm = str(path).replace("\\", "/")
            if norm == cfg or norm.startswith(cfg + "/"):
                raise ConfigReadOnlyError(
                    f"Shadow Mode: Konfiguration schreibgeschützt ({path})"
                )


def _read_umask() -> int:
    # os.umask can only be read by setting it; done once at import (no thread race later).
    # Probe with the most restrictive mask (0o777) so no file can be created permissively meanwhile.
    umask = os.umask(0o777)
    os.umask(umask)
    return umask


_NEW_FILE_MODE = 0o666 & ~_read_umask()


def _target_mode(path: str) -> int:
    """Mode of the existing file, else the default of a new file (0o666 minus umask)."""
    try:
        return stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        return _NEW_FILE_MODE


logger = logging.getLogger(__name__)

# Windows: a reader that has the target open (daemon, second UI session, virus scanner)
# makes ``os.replace`` fail with PermissionError until it closes the file. Readers hold it
# for milliseconds, so retry briefly before the error goes up.
REPLACE_RETRIES = 10
REPLACE_RETRY_SEC = 0.05


def replace_with_retry(tmp_path: str, path: str) -> None:
    """``os.replace`` that waits briefly for a reader holding ``path`` open (Windows)."""
    for attempt in range(1, REPLACE_RETRIES + 1):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if attempt == REPLACE_RETRIES:
                raise
            if attempt == 1:
                logger.info("%s ist gerade geöffnet — Ersetzen wird kurz wiederholt.", path)
            time.sleep(REPLACE_RETRY_SEC)


def write_bytes_atomic(path: str, content: bytes) -> None:
    """Replace ``path`` with ``content``: temp file next to it, ``fsync``, rename.

    A crash, a power cut or a full disk leaves the old file or the new one, never a part
    of it. The mode of an existing file is kept.
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=directory
    )
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        # mkstemp creates 0600; keep the mode an open(path, "w") would have given.
        os.chmod(tmp_path, _target_mode(path))
        replace_with_retry(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except FileNotFoundError:
            pass
        raise


def write_json_atomic(path: str, data: dict) -> None:
    """``write_bytes_atomic`` of the JSON text; no data-model stamp, no shadow check."""
    text = json.dumps(data, indent=4, ensure_ascii=False) + "\n"
    write_bytes_atomic(path, text.encode("utf-8"))


def write_json_dict(path: str, data: dict) -> None:
    from runtime_store.data_model import stamp_data_model

    refuse_shadow_config_write(path)
    if not _is_tariff_track_path(path):
        stamp_data_model(data)
    write_json_atomic(path, data)
