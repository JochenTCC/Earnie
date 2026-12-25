"""All-or-nothing replacement of several config files (migration, config-pack import).

The pack files depend on each other, so a process killed between two of them leaves a set
that does not load, or loads with a part missing. ``config_write`` therefore

1. copies the files it will replace to a backup folder,
2. writes the marker :data:`MARKER_NAME` that names this folder,
3. lets the caller write, and
4. removes the marker.

A marker found at the next start means that step 3 was interrupted: the backup is put back
(:func:`restore_interrupted_write`), before the migration gate and before any config load.
A lock file separates an interrupted write from one that is still running in another process
or browser session.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

logger = logging.getLogger(__name__)

MARKER_NAME = ".config_write_open.json"
BACKUPS_DIR = "backups"
_LOCK_NAME = ".config_write.lock"
_NOTICE_NAME = ".config_write_restored.json"
UPLOADS_PREFIX = "uploads/"

LOCK_TIMEOUT_SEC = 30.0
_LOCK_POLL_SEC = 0.1


class ConfigWriteError(ValueError):
    """The config set cannot be written or restored now (the message says why)."""


def new_backup_dir(root: str | Path, prefix: str) -> Path:
    """Create ``backups/<prefix>-<UTC time>`` below ``root``; never an existing folder."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = Path(root) / BACKUPS_DIR / f"{prefix}-{stamp}"
    base.parent.mkdir(parents=True, exist_ok=True)
    for number in range(1, 100):
        folder = base if number == 1 else base.with_name(f"{base.name}-{number}")
        try:
            folder.mkdir()
        except FileExistsError:
            continue
        return folder
    raise ConfigWriteError(f"Backup-Ordner nicht anlegbar: {base}")


@contextmanager
def config_write(
    root: str | Path,
    names: Iterable[str],
    *,
    backup_dir: Path,
    label_de: str,
    keep_backup_on_error: bool = True,
) -> Iterator[None]:
    """Context in which the caller replaces the config files ``names`` of ``root``.

    ``names``: pack file names and ``uploads/...``. ``label_de`` names the action in the
    notice after an interruption. An error inside the context puts the old files back.
    """
    from settings.json_io import refuse_shadow_config_write, write_json_atomic

    root = Path(root)
    marker = root / MARKER_NAME
    refuse_shadow_config_write(str(marker))
    with _write_lock(root):
        if marker.is_file():
            raise ConfigWriteError(
                "Ein früherer Schreibvorgang der Konfiguration wurde unterbrochen. Bitte "
                "Earnie neu starten: dann wird die Konfiguration von davor wiederhergestellt."
            )
        saved, created = _copy_to_backup(root, names, backup_dir)
        write_json_atomic(
            str(marker),
            {
                "label_de": label_de,
                "backup": backup_dir.relative_to(root).as_posix(),
                "saved": saved,
                "created": created,
            },
        )
        _fsync_dir(root)
        try:
            yield
        except BaseException:
            _put_back(root, backup_dir, saved, created)
            _remove_marker(root)
            if not keep_backup_on_error:
                shutil.rmtree(backup_dir)
            raise
        _remove_marker(root)


def restore_interrupted_write(root: str | Path | None = None) -> str | None:
    """Put the previous files back when the last config write was interrupted.

    Returns the German notice (also kept for the UI, :func:`consume_restore_notice`), or
    ``None`` when nothing was interrupted. Raises ``ConfigWriteError`` when the backup is
    incomplete: the set on disk is then unknown and must not be used.
    """
    folder = Path(root) if root is not None else _active_config_dir()
    if not (folder / MARKER_NAME).is_file():
        return None
    from runtime_store.shadow.mode import is_shadow_config_readonly

    if is_shadow_config_readonly():
        raise ConfigWriteError(
            "Die Konfiguration der Live-Instanz wird gerade geschrieben oder der "
            "Schreibvorgang wurde unterbrochen. Shadow liest sie erst wieder, wenn die "
            "Live-Instanz neu gestartet und die Konfiguration vollständig ist."
        )
    with _write_lock(folder):
        # Another process (daemon, UI) may have finished or restored it meanwhile.
        if not (folder / MARKER_NAME).is_file():
            return None
        return _restore_from_marker(folder)


def consume_restore_notice(root: str | Path | None = None) -> str | None:
    """The notice of the last automatic restore, once (whichever process restored)."""
    folder = Path(root) if root is not None else _active_config_dir()
    path = folder / BACKUPS_DIR / _NOTICE_NAME
    if not path.is_file():
        return None
    text = json.loads(path.read_text(encoding="utf-8")).get("text_de")
    path.unlink(missing_ok=True)
    return str(text) if text else None


def _active_config_dir() -> Path:
    from runtime_store.persist_paths import config_dir

    return Path(config_dir())


def _live_path(root: Path, name: str) -> Path:
    if name.startswith(UPLOADS_PREFIX):
        from runtime_store.persist_paths import resolve_uploads_dir

        return Path(resolve_uploads_dir()) / name[len(UPLOADS_PREFIX):]
    from runtime_store.migration.io_util import pack_file_paths

    return pack_file_paths(root)[name]


def _copy_to_backup(
    root: Path, names: Iterable[str], backup_dir: Path
) -> tuple[list[str], list[str]]:
    """Copy the existing files, byte for byte; ``(saved, created)`` names."""
    saved: list[str] = []
    created: list[str] = []
    for name in dict.fromkeys(names):
        live = _live_path(root, name)
        if not live.is_file():
            created.append(name)
            continue
        target = backup_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(live, target)
        _fsync_file(target)
        saved.append(name)
    return saved, created


def _put_back(root: Path, backup_dir: Path, saved: list[str], created: list[str]) -> None:
    from settings.json_io import write_bytes_atomic

    for name in saved:
        live = _live_path(root, name)
        live.parent.mkdir(parents=True, exist_ok=True)
        write_bytes_atomic(str(live), (backup_dir / name).read_bytes())
    for name in created:
        _live_path(root, name).unlink(missing_ok=True)


def _restore_from_marker(root: Path) -> str:
    marker = json.loads((root / MARKER_NAME).read_text(encoding="utf-8"))
    backup_dir = root / marker["backup"]
    missing = [name for name in marker["saved"] if not (backup_dir / name).is_file()]
    if missing:
        raise ConfigWriteError(
            f"{marker['label_de']} wurde unterbrochen, und im Backup {backup_dir} fehlen "
            f"{', '.join(missing)}. Bitte die Konfiguration aus einer eigenen Sicherung "
            f"zurückspielen und danach {root / MARKER_NAME} löschen."
        )
    _put_back(root, backup_dir, marker["saved"], marker["created"])
    notice = (
        f"{marker['label_de']} wurde unterbrochen (zum Beispiel durch einen Stromausfall). "
        "Earnie hat die Konfiguration von davor wiederhergestellt "
        f"(Backup `{marker['backup']}`). Bitte den Vorgang wiederholen."
    )
    logger.warning("%s", notice)
    from settings.json_io import write_json_atomic

    write_json_atomic(str(root / BACKUPS_DIR / _NOTICE_NAME), {"text_de": notice})
    _remove_marker(root)
    return notice


def _remove_marker(root: Path) -> None:
    _fsync_dir(root)
    (root / MARKER_NAME).unlink(missing_ok=True)
    _fsync_dir(root)


def _fsync_file(path: Path) -> None:
    # Append mode: Windows refuses fsync on a read-only handle.
    with open(path, "ab") as handle:
        os.fsync(handle.fileno())


def _fsync_dir(path: Path) -> None:
    """Make the renames in ``path`` durable; Windows has no directory handle for it."""
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError as exc:
        # Some network file systems refuse fsync on a directory.
        logger.debug("fsync for %s refused: %s", path, exc)
    finally:
        os.close(fd)


def _lock_path(root: Path) -> Path:
    """Runtime folder for the active config (shared by daemon and UI), else ``backups/``."""
    from runtime_store.persist_paths import runtime_dir

    active = os.path.realpath(root) == os.path.realpath(_active_config_dir())
    folder = Path(runtime_dir()) if active else root / BACKUPS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder / _LOCK_NAME


@contextmanager
def _write_lock(root: Path) -> Iterator[None]:
    """Exclusive lock of the config folder; waits for a write that is still running."""
    from runtime_store.single_instance import release_file_lock

    with open(_lock_path(root), "a+", encoding="utf-8") as handle:
        locked = _wait_for_lock(handle)
        try:
            yield
        finally:
            if locked:
                release_file_lock(handle)


def _wait_for_lock(handle) -> bool:
    """True with the lock held; False when the file system has no locks (logged)."""
    from runtime_store.single_instance import acquire_file_lock

    deadline = time.monotonic() + LOCK_TIMEOUT_SEC
    while True:
        try:
            acquire_file_lock(handle)
            return True
        except (BlockingIOError, PermissionError):
            if time.monotonic() >= deadline:
                raise ConfigWriteError(
                    "Die Konfiguration wird gerade von einem anderen Vorgang geschrieben. "
                    "Bitte kurz warten und erneut versuchen."
                ) from None
            time.sleep(_LOCK_POLL_SEC)
        except OSError as exc:
            # E.g. a network share without lock support. The marker still protects the
            # files; only two writers at the same moment are not kept apart.
            logger.warning("Dateisperre für die Konfiguration nicht möglich: %s", exc)
            return False
