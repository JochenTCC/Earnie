"""Compact form of the cycle recorder (config snapshots, cycle segments) inside a debug dump."""
from __future__ import annotations

import gzip
import hashlib
import json
import lzma
import re
import zlib
from pathlib import Path
from typing import Any, Iterable

PACK_FILENAME = "configs.pack.json"
PACK_ARCNAME = f"recorder/{PACK_FILENAME}"
PACK_FORMAT = 1

SEGMENT_GZ_SUFFIX = ".jsonl.gz"
SEGMENT_XZ_SUFFIX = ".jsonl.xz"
SEGMENT_XZ_PRESET = 3

# Snapshot names: letters, digits, ``_`` and ``-``.
_SNAPSHOT_NAME_RE = re.compile(r"[A-Za-z0-9_-]+")


class ConfigPackError(ValueError):
    """Pack cannot be built or expanded without losing bytes."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find_snapshot(configs: Path, config_hash: str) -> Path | None:
    """Snapshot file of ``config_hash`` (``.json.gz`` or ``.json``), or ``None``."""
    for suffix in (".json.gz", ".json"):
        path = configs / f"{config_hash}{suffix}"
        if path.is_file():
            return path
    return None


def read_snapshot_bytes(path: Path) -> bytes:
    """JSON text of a snapshot file, compressed or not."""
    data = path.read_bytes()
    return gzip.decompress(data) if path.suffix == ".gz" else data


_GZIP_MAGIC = b"\x1f\x8b\x08"


def read_gzip_members(data: bytes) -> tuple[bytes, int]:
    """``(text of all intact members, number of damaged parts)`` of gzip data."""
    parts: list[bytes] = []
    damaged = 0
    in_damage = False
    pos = 0
    while pos < len(data):
        member = zlib.decompressobj(wbits=31)
        try:
            text = member.decompress(data[pos:])
        except zlib.error:
            text = b""
        if member.eof:
            parts.append(text)
            pos = len(data) - len(member.unused_data)
            in_damage = False
            continue
        if not in_damage:
            damaged += 1
            in_damage = True
        following = data.find(_GZIP_MAGIC, pos + 1)
        pos = len(data) if following < 0 else following
    return b"".join(parts), damaged


def _redacted_original(original: bytes) -> bytes | None:
    from runtime_store.secret_redaction import redact_file_text

    try:
        doc = json.loads(original.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    files = doc.get("files") if isinstance(doc, dict) else None
    if not isinstance(files, dict):
        return original
    clean = {
        name: redact_file_text(name, text) if isinstance(text, str) else text
        for name, text in files.items()
    }
    return original if clean == files else _serialize_snapshot({**doc, "files": clean})


def _serialize_snapshot(doc: dict[str, Any]) -> bytes:
    return json.dumps(doc, ensure_ascii=False).encode("utf-8")


class _LineTable:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self._index: dict[str, int] = {}

    def runs_for(self, text: str) -> list[list[int]]:
        runs: list[list[int]] = []
        for line in text.splitlines(keepends=True):
            idx = self._index.get(line)
            if idx is None:
                idx = len(self.lines)
                self.lines.append(line)
                self._index[line] = idx
            if runs and runs[-1][0] + runs[-1][1] == idx:
                runs[-1][1] += 1
            else:
                runs.append([idx, 1])
        return runs


def _text_from_runs(lines: list[str], runs: list[list[int]]) -> str:
    parts: list[str] = []
    for start, count in runs:
        if start < 0 or count < 0 or start + count > len(lines):
            raise ConfigPackError(f"line run out of range: {start}+{count} of {len(lines)}")
        parts.extend(lines[start : start + count])
    return "".join(parts)


def build_config_pack(snapshot_paths: Iterable[Path | str]) -> tuple[bytes, dict[str, Any]]:
    """(pack JSON bytes, summary) of the snapshot files, secrets removed; unreadable ones left out."""
    table = _LineTable()
    snapshots: dict[str, Any] = {}
    raw_count = 0
    original_bytes = 0
    unreadable = 0
    for path_like in sorted(Path(p) for p in snapshot_paths):
        original = _redacted_original(read_snapshot_bytes(path_like))
        if original is None:
            unreadable += 1
            continue
        original_bytes += len(original)
        name = path_like.name.removesuffix(".gz").removesuffix(".json")
        entry: dict[str, Any] = {"sha256": _sha256(original)}
        doc = json.loads(original.decode("utf-8"))
        files = doc.get("files") if isinstance(doc, dict) else None
        if isinstance(files, dict) and all(isinstance(v, str) for v in files.values()):
            skeleton = dict(doc)
            skeleton["files"] = {key: None for key in files}
            entry["skeleton"] = skeleton
            entry["runs"] = {key: table.runs_for(text) for key, text in files.items()}
            if _serialize_snapshot(_rebuild_doc(entry, table.lines)) != original:
                del entry["skeleton"], entry["runs"]
        if "skeleton" not in entry:
            entry["raw"] = original.decode("utf-8", errors="strict")
            raw_count += 1
        snapshots[name] = entry
    pack = {"format": PACK_FORMAT, "lines": table.lines, "snapshots": snapshots}
    data = json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    summary = {
        "arcname": PACK_ARCNAME,
        "format": PACK_FORMAT,
        "snapshot_count": len(snapshots),
        "raw_snapshot_count": raw_count,
        "unreadable_snapshot_count": unreadable,
        "unique_lines": len(table.lines),
        "original_bytes": original_bytes,
        "packed_bytes": len(data),
    }
    return data, summary


def _rebuild_doc(entry: dict[str, Any], lines: list[str]) -> dict[str, Any]:
    doc = dict(entry["skeleton"])
    doc["files"] = {
        key: _text_from_runs(lines, entry["runs"][key]) for key in entry["skeleton"]["files"]
    }
    return doc


def _rebuild_snapshot_bytes(name: str, entry: dict[str, Any], lines: list[str]) -> bytes:
    if "raw" in entry:
        data = str(entry["raw"]).encode("utf-8")
    elif "skeleton" in entry and "runs" in entry:
        data = _serialize_snapshot(_rebuild_doc(entry, lines))
    else:
        raise ConfigPackError(f"snapshot {name!r} has neither raw nor skeleton/runs")
    if _sha256(data) != entry.get("sha256"):
        raise ConfigPackError(f"snapshot {name!r}: rebuilt bytes do not match sha256")
    return data


def expand_packed_configs(recorder_root: Path | str) -> int:
    """Write the snapshots of configs.pack.json and remove it; returns their number, 0 without pack."""
    root = Path(recorder_root)
    pack_path = root / PACK_FILENAME
    if not pack_path.is_file():
        return 0
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    if not isinstance(pack, dict) or pack.get("format") != PACK_FORMAT:
        raise ConfigPackError(
            f"unsupported config pack format {pack.get('format') if isinstance(pack, dict) else None!r} "
            f"in {pack_path} (expected {PACK_FORMAT})"
        )
    lines = pack.get("lines")
    snapshots = pack.get("snapshots")
    if not isinstance(lines, list) or not isinstance(snapshots, dict):
        raise ConfigPackError(f"invalid config pack shape: {pack_path}")
    for name in snapshots:
        if not _SNAPSHOT_NAME_RE.fullmatch(str(name)):
            raise ConfigPackError(f"snapshot name {name!r} in {pack_path} is not a plain file stem")
    rebuilt = {name: _rebuild_snapshot_bytes(name, entry, lines) for name, entry in snapshots.items()}
    configs = root / "configs"
    configs.mkdir(parents=True, exist_ok=True)
    _write_snapshot_files(configs, rebuilt)
    pack_path.unlink()
    return len(rebuilt)


def _write_snapshot_files(configs: Path, rebuilt: dict[str, bytes]) -> None:
    for name, data in rebuilt.items():
        target = configs / f"{name}.json"
        if target.is_file():
            if target.read_bytes() != data:
                raise ConfigPackError(f"{target} exists with different content")
            continue
        tmp = target.with_suffix(".json.tmp")
        tmp.write_bytes(data)
        tmp.replace(target)


def segment_xz_arcname(arcname: str) -> str:
    """``recorder/cycles_<date>.jsonl.gz`` → ``recorder/cycles_<date>.jsonl.xz``."""
    if not arcname.endswith(SEGMENT_GZ_SUFFIX):
        raise ConfigPackError(f"not a recorder segment: {arcname!r}")
    return arcname[: -len(SEGMENT_GZ_SUFFIX)] + SEGMENT_XZ_SUFFIX


def compress_segment_xz(gz_path: Path | str) -> tuple[bytes, int]:
    """(xz bytes, JSONL text length [bytes]) of a gzip segment; damaged members are left out."""
    text, _damaged = read_gzip_members(Path(gz_path).read_bytes())
    return lzma.compress(text, preset=SEGMENT_XZ_PRESET), len(text)


def expand_xz_segments(recorder_root: Path | str) -> int:
    """Rewrite ``cycles_*.jsonl.xz`` as ``.jsonl.gz``, removing the ``.xz``; returns their number."""
    root = Path(recorder_root)
    if not root.is_dir():
        return 0
    sources = sorted(root.glob(f"cycles_*{SEGMENT_XZ_SUFFIX}"))
    for source in sources:
        try:
            text = lzma.decompress(source.read_bytes())
        except lzma.LZMAError as exc:
            raise ConfigPackError(f"{source}: damaged xz segment ({exc})") from exc
        target = source.with_name(source.name[: -len(SEGMENT_XZ_SUFFIX)] + SEGMENT_GZ_SUFFIX)
        if target.is_file():
            with gzip.open(target, "rb") as handle:
                if handle.read() != text:
                    raise ConfigPackError(f"{target} exists with different content")
        else:
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_bytes(gzip.compress(text, mtime=0))
            tmp.replace(target)
        source.unlink()
    return len(sources)


def expand_recorder_dump(recorder_root: Path | str) -> dict[str, int]:
    """Expand the packed config snapshots and the xz cycle segments of a dump's ``recorder/``."""
    return {
        "configs": expand_packed_configs(recorder_root),
        "segments": expand_xz_segments(recorder_root),
    }


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description=(
            "Expand an extracted debug dump's recorder/: configs.pack.json into "
            "configs/<hash>.json and cycles_*.jsonl.xz into cycles_*.jsonl.gz."
        )
    )
    parser.add_argument("recorder_dir", help="the dump's recorder/ folder")
    args = parser.parse_args(argv)
    counts = expand_recorder_dump(args.recorder_dir)
    print(
        f"expanded {counts['configs']} config snapshot(s), "
        f"{counts['segments']} cycle segment(s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
