"""
cons_data_store.py – Lesen/Schreiben der generischen Stunden-Log-Datei (cons_data.csv).

Wird von profile_manager, main.py und scripts/generate_cons_data.py genutzt.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta
from typing import Iterable

import pandas as pd

import config
from runtime_store.persist_paths import (
    CONS_DATA_CSV,
    CONS_DATA_CSV_LEGACY,
    cons_data_pending_file,
    default_cons_data_file,
    resolve_cons_data_path,
    resolve_runtime_prefixed_path,
)
from runtime_store.file_metadata import (
    CONS_DATA_META_SCHEMA,
    CONS_DATA_PENDING_SCHEMA,
    read_schema_version,
    stamp_payload,
    strip_metadata,
)

logger = logging.getLogger(__name__)

METADATA_SUFFIX = ".meta.json"
PENDING_STATE_FILE = cons_data_pending_file()
CSV_SEP = ";"
SOURCE_LOXONE = "loxone"
SOURCE_SYNTHETIC = "synthetic"
SOURCE_MEASURED = "measured"


_REPLACE_ATTEMPTS = 3
_REPLACE_SLEEP_SEC = 0.2


def _replace_atomically(tmp_path: str, path: str) -> None:
    """``os.replace`` with short retries (Windows: a reader may hold the target open)."""
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp_path, path)
            return
        except PermissionError:
            if attempt + 1 == _REPLACE_ATTEMPTS:
                os.remove(tmp_path)
                raise
            time.sleep(_REPLACE_SLEEP_SEC * (attempt + 1))


def _write_json_atomic(path: str, payload: dict, **dump_kwargs) -> None:
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, **dump_kwargs)
    _replace_atomically(tmp_path, path)


def get_output_path() -> str:
    sim = config.get_scenario_explorer_conf()
    configured = sim.get("path_cons_data")
    if not configured:
        return default_cons_data_file()
    return resolve_cons_data_path(resolve_runtime_prefixed_path(configured))


def get_retention_months() -> int:
    sim = config.get_scenario_explorer_conf()
    value = sim.get("cons_data_retention_months", 24)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 24


def get_write_mode() -> str:
    """hourly | daily – wie gemessene Stunden in die CSV geschrieben werden."""
    sim = config.get_scenario_explorer_conf()
    mode = str(sim.get("cons_data_write_mode", "hourly")).strip().lower()
    return mode if mode in ("hourly", "daily") else "hourly"


def _consumer_column_ids() -> list[str]:
    from data.cons_data_house_profile import expected_cons_data_consumer_ids

    return expected_cons_data_consumer_ids()


def _consumer_ids_from_dataframe(df: pd.DataFrame) -> list[str]:
    skip = {"total", "baseload", "pv"}
    return sorted(
        str(col[: -len("_kw")])
        for col in df.columns
        if str(col).endswith("_kw") and str(col[: -len("_kw")]) not in skip
    )


def trim_retention(df: pd.DataFrame, months: int | None = None) -> pd.DataFrame:
    """Begrenzt die Historie auf die letzten N Monate (0 = unbegrenzt)."""
    if df.empty or months is None:
        months = get_retention_months()
    if months <= 0:
        return df
    cutoff = df.index.max() - pd.DateOffset(months=months)
    trimmed = df[df.index >= cutoff]
    if len(trimmed) < len(df):
        logger.info(
            "cons_data: Retention %s Monate – %s -> %s Stunden",
            months,
            len(df),
            len(trimmed),
        )
    return trimmed


def _numeric_column(series: pd.Series, col: str) -> pd.Series:
    """``series`` as numbers; a non-empty cell that is no number is a load error.

    Empty cells stay empty here (the caller turns them into 0.0: a consumer column that
    was added later has no values for the older hours).
    """
    numeric = pd.to_numeric(series, errors="coerce")
    text = series.astype(str).str.strip()
    bad = numeric.isna() & series.notna() & (text != "") & (text.str.lower() != "nan")
    if bad.any():
        sample = ", ".join(
            f"{ts} = {series.loc[ts]!r}" for ts in list(series.index[bad])[:3]
        )
        raise ValueError(
            f"cons_data: Spalte {col} enthält {int(bad.sum())} Wert(e), die keine Zahl sind "
            f"(z. B. {sample}). Die Zeilen in der Datei korrigieren oder die Verbrauchsdaten "
            "neu erzeugen."
        )
    return numeric


def _normalize_cons_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    if "timestamp" in df.columns:
        df = df.copy()
        df["timestamp"] = pd.to_datetime(df["timestamp"])
        df = df.set_index("timestamp")
    elif not isinstance(df.index, pd.DatetimeIndex):
        raise ValueError("DataFrame braucht Spalte 'timestamp' oder DatetimeIndex.")

    df = df.sort_index(kind="stable")
    df = df[~df.index.duplicated(keep="last")]

    for col in ("total_kw", "baseload_kw", "pv_kw"):
        if col not in df.columns:
            df[col] = 0.0

    for cid in _consumer_column_ids():
        col = f"{cid}_kw"
        if col not in df.columns:
            df[col] = 0.0

    flex_cols = [f"{cid}_kw" for cid in _consumer_column_ids()]
    numeric_cols = ["total_kw", "baseload_kw", "pv_kw", *flex_cols]
    for col in numeric_cols:
        df[col] = _numeric_column(df[col], col).fillna(0.0).round(3)

    if "source" not in df.columns:
        df["source"] = SOURCE_SYNTHETIC
    df["source"] = df["source"].astype(str)

    flex_sum = df[flex_cols].sum(axis=1) if flex_cols else 0.0
    inferred_baseload = (df["total_kw"] - flex_sum).clip(lower=0.0)
    mask = df["baseload_kw"].isna() | ((df["baseload_kw"] == 0.0) & (df["total_kw"] > 0))
    df.loc[mask, "baseload_kw"] = inferred_baseload.loc[mask]

    return df


def load_cons_data(path: str | None = None) -> pd.DataFrame:
    path = path or get_output_path()
    if not os.path.exists(path):
        return pd.DataFrame()

    df = pd.read_csv(path, sep=CSV_SEP, decimal=".")
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    return _normalize_cons_dataframe(df.set_index("timestamp"))


def keep_measured_rows(synthetic: pd.DataFrame, existing: pd.DataFrame) -> pd.DataFrame:
    """Synthetic rows from a new generation, with every non-synthetic row of ``existing``.

    A regeneration after a house-profile change must not drop the measured history: a
    measured (or Loxone) hour wins over the synthetic hour at the same timestamp.
    """
    if existing.empty:
        return synthetic
    kept = existing[existing["source"] != SOURCE_SYNTHETIC]
    if kept.empty:
        return synthetic
    fresh = synthetic[~synthetic.index.isin(kept.index)]
    return _normalize_cons_dataframe(pd.concat([fresh, kept]).sort_index())


_CURRENT_FINGERPRINT = object()
# Default of ``save_cons_data``: the base load warning in the meta stays as it is.
_KEEP_STORED = object()


def save_cons_data(
    df: pd.DataFrame,
    path: str | None = None,
    *,
    apply_retention: bool = True,
    synthesis_fingerprint: str | None | object = _CURRENT_FINGERPRINT,
    baseload_floor_message: str | None | object = _KEEP_STORED,
) -> str:
    """Write cons_data and its meta.

    ``synthesis_fingerprint`` is the house profile the synthetic rows were generated
    from. Default: the current profile (a full generation). Appending measured hours
    passes the stored value instead, so older synthetic rows stay detectable as stale.
    ``baseload_floor_message``: warning of a full generation whose synthetic base load sits
    at the minimum (``None``: fine); default: the stored one stays.
    """
    path = path or get_output_path()
    if baseload_floor_message is _KEEP_STORED:
        baseload_floor_message = (load_cons_data_meta(path) or {}).get("baseload_floor_message")
    df = _normalize_cons_dataframe(df)
    if apply_retention:
        df = trim_retention(df)

    export = df.reset_index()
    export["timestamp"] = export["timestamp"].dt.strftime("%Y-%m-%d %H:%M:%S")
    # Write next to the target and replace it: a crash mid-write must not cut the
    # only copy of the measured history.
    tmp_path = f"{path}.tmp"
    export.to_csv(tmp_path, sep=CSV_SEP, index=False, decimal=".")
    _replace_atomically(tmp_path, path)

    meta_path = path[: -len(".csv")] + METADATA_SUFFIX if path.endswith(".csv") else path + METADATA_SUFFIX
    from data.cons_data_house_profile import (
        current_cons_data_synthesis_fingerprint,
        expected_cons_data_consumer_ids,
    )

    meta = stamp_payload(
        {
            "output_file": path,
            "retention_months": get_retention_months(),
            "consumer_ids": expected_cons_data_consumer_ids()
            or _consumer_ids_from_dataframe(df),
            "house_profile_fingerprint": (
                current_cons_data_synthesis_fingerprint()
                if synthesis_fingerprint is _CURRENT_FINGERPRINT
                else synthesis_fingerprint
            ),
            "baseload_floor_message": baseload_floor_message,
            "date_range": {"min": str(df.index.min()), "max": str(df.index.max())},
            "row_count": len(df),
            "source_counts": df["source"].value_counts().to_dict() if not df.empty else {},
        },
        schema_version=CONS_DATA_META_SCHEMA,
    )
    _write_json_atomic(meta_path, meta, indent=2, ensure_ascii=False)

    return path


def append_measured_hours(
    new_rows: pd.DataFrame | list[dict],
    path: str | None = None,
) -> pd.DataFrame:
    path = path or get_output_path()
    existing = load_cons_data(path)

    if isinstance(new_rows, list):
        incoming = pd.DataFrame(new_rows)
    else:
        incoming = new_rows.copy()

    if incoming.empty:
        return existing

    if "timestamp" not in incoming.columns:
        raise ValueError("new_rows braucht eine Spalte 'timestamp'.")

    incoming["timestamp"] = pd.to_datetime(incoming["timestamp"])
    incoming = incoming.set_index("timestamp")
    incoming["source"] = SOURCE_MEASURED
    incoming = _normalize_cons_dataframe(incoming)

    if existing.empty:
        merged = incoming
    else:
        merged = pd.concat([existing, incoming])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()

    save_cons_data(
        merged,
        path,
        synthesis_fingerprint=_fingerprint_after_measured_append(merged, path),
    )
    return merged


def _fingerprint_after_measured_append(merged: pd.DataFrame, path: str) -> str | None | object:
    """Fingerprint for the meta after a measured append.

    Measured rows do not depend on the house profile: without synthetic rows the
    current fingerprint applies. With synthetic rows the stored one stays (None
    without meta), so a changed house profile still reports ``profile_mismatch``.
    """
    if not (merged["source"] == SOURCE_SYNTHETIC).any():
        return _CURRENT_FINGERPRINT
    meta = load_cons_data_meta(path)
    return meta.get("house_profile_fingerprint") if meta else None


def build_hour_row_from_measurements(
    hour_start: datetime,
    total_kw: float,
    baseload_kw: float | None = None,
    pv_kw: float = 0.0,
    flex_kw: dict[str, float] | None = None,
) -> dict:
    flex_kw = flex_kw or {}
    flex_sum = sum(flex_kw.values())
    if baseload_kw is None:
        baseload_kw = max(0.0, total_kw - flex_sum)
    row = {
        "timestamp": hour_start.replace(minute=0, second=0, microsecond=0),
        "total_kw": round(total_kw, 3),
        "baseload_kw": round(baseload_kw, 3),
        "pv_kw": round(pv_kw, 3),
        "source": SOURCE_MEASURED,
    }
    for cid in _consumer_column_ids():
        row[f"{cid}_kw"] = round(float(flex_kw.get(cid, 0.0)), 3)
    return row


def get_date_bounds() -> tuple[datetime | None, datetime | None]:
    df = load_cons_data()
    if df.empty:
        return None, None
    return df.index.min(), df.index.max()


def _meta_file_path(path: str) -> str:
    if path.endswith(".csv"):
        preferred = path[: -len(".csv")] + METADATA_SUFFIX
    else:
        preferred = path + METADATA_SUFFIX
    if os.path.isfile(preferred):
        return preferred
    norm = path.replace("\\", "/")
    if norm.endswith(CONS_DATA_CSV):
        legacy = path[: -len(CONS_DATA_CSV)] + CONS_DATA_CSV_LEGACY[: -len(".csv")] + METADATA_SUFFIX
        if os.path.isfile(legacy):
            return legacy
    return preferred


def is_cons_data_populated(path: str | None = None) -> bool:
    """True wenn CSV existiert und nach load_cons_data mindestens eine Datenzeile."""
    path = path or get_output_path()
    if not os.path.exists(path):
        return False
    return not load_cons_data(path).empty


def load_cons_data_meta(path: str | None = None) -> dict | None:
    """Liest cons_data.meta.json (legacy: cons_data_hourly.meta.json); None wenn fehlend/ungültig."""
    path = path or get_output_path()
    meta_path = _meta_file_path(path)
    if not os.path.isfile(meta_path):
        return None
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def cons_data_consumer_match_reason(path: str | None = None) -> str | None:
    """None wenn consumer_ids und Synthese-Fingerprint passen; sonst Grund-Code."""
    from data.cons_data_house_profile import current_cons_data_synthesis_fingerprint

    meta = load_cons_data_meta(path)
    if meta is None:
        return "missing_meta"
    stored = meta.get("consumer_ids")
    if not isinstance(stored, list):
        return "missing_meta"
    current = sorted(_consumer_column_ids())
    stored_sorted = sorted(str(item) for item in stored)
    if stored_sorted != current:
        return "id_mismatch"
    current_fp = current_cons_data_synthesis_fingerprint()
    if current_fp is not None:
        stored_fp = meta.get("house_profile_fingerprint")
        if stored_fp is None or str(stored_fp) != current_fp:
            return "profile_mismatch"
    return None


def ensure_cons_data_current(*, allow_stale: bool = False, path: str | None = None) -> None:
    """Abort when cons_data does not match the current house profile.

    Same condition that disables the start button in the SE UI
    (``ui.backtesting_cons_data.cons_data_ready``). ``allow_stale`` is an explicit
    opt-in (CLI ``--allow-stale-cons-data``) and only logs a warning.
    """
    reason = cons_data_consumer_match_reason(path)
    if reason is None:
        return
    message = (
        f"Verbrauchsdaten passen nicht zur aktuellen Konfiguration ({reason}) — "
        "python -m scripts.generate_cons_data ausführen oder in der UI neu generieren."
    )
    if allow_stale:
        logger.warning("%s (--allow-stale-cons-data: Lauf wird fortgesetzt)", message)
        return
    raise SystemExit(message)


def invalidate_cons_data_meta(path: str | None = None) -> bool:
    """Entfernt Meta-Datei — cons_data gilt danach als veraltet bis Neu-Generierung."""
    path = path or get_output_path()
    meta_path = _meta_file_path(path)
    if not os.path.isfile(meta_path):
        return False
    try:
        os.remove(meta_path)
    except OSError:
        return False
    return True


# ---------------------------------------------------------------------------
# Live-Sampling (main.py): Pro Durchlauf sammeln, stündlich/täglich flushen
# ---------------------------------------------------------------------------

def _load_pending_state() -> dict:
    if not os.path.exists(PENDING_STATE_FILE):
        return {"samples": [], "last_daily_flush": None}
    try:
        with open(PENDING_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        schema_version = read_schema_version(data, default=1)
        if schema_version > CONS_DATA_PENDING_SCHEMA:
            logger.warning(
                "cons_data pending: neuere Schema-Version %s (aktuell %s) – lese best effort",
                schema_version,
                CONS_DATA_PENDING_SCHEMA,
            )
        payload = strip_metadata(data)
        if "samples" not in payload:
            payload["samples"] = []
        return payload
    except (json.JSONDecodeError, OSError) as e:
        # Keep the unreadable file: the next save would otherwise overwrite the samples.
        kept = f"{PENDING_STATE_FILE}.unreadable-{datetime.now():%Y%m%d-%H%M%S}"
        try:
            os.replace(PENDING_STATE_FILE, kept)
        except OSError as move_exc:
            raise RuntimeError(
                f"cons_data pending state {PENDING_STATE_FILE} unreadable ({e}) and could "
                f"not be moved aside ({move_exc})."
            ) from e
        logger.error(
            "cons_data pending state unreadable (%s) — kept as %s, starting a new buffer.",
            e,
            kept,
        )
        return {"samples": [], "last_daily_flush": None}


def _save_pending_state(state: dict) -> None:
    payload = stamp_payload(strip_metadata(state), schema_version=CONS_DATA_PENDING_SCHEMA)
    _write_json_atomic(PENDING_STATE_FILE, payload, indent=2)


def record_live_sample(
    *,
    total_kw: float | None,
    pv_kwh_interval: float,
    flex_kw: dict[str, float] | None = None,
    sample_time: datetime | None = None,
) -> None:
    """Speichert einen Messpunkt aus einem main.py-Durchlauf (RAM + pending JSON)."""
    if total_kw is None:
        return

    sample_time = (sample_time or datetime.now()).replace(second=0, microsecond=0)
    state = _load_pending_state()
    state["samples"].append(
        {
            "ts": sample_time.isoformat(timespec="minutes"),
            "total_kw": round(float(total_kw), 3),
            "pv_kwh": round(max(0.0, float(pv_kwh_interval)), 4),
            "flex_kw": {k: round(float(v), 3) for k, v in (flex_kw or {}).items()},
        }
    )
    _save_pending_state(state)


def _aggregate_samples_to_hours(samples: Iterable[dict]) -> list[dict]:
    """Mittelt Leistungs-Samples pro Stunde; summiert PV-kWh-Intervalle."""
    buckets: dict[datetime, dict] = {}

    for sample in samples:
        ts = pd.to_datetime(sample["ts"]).to_pydatetime().replace(minute=0, second=0, microsecond=0)
        bucket = buckets.setdefault(
            ts,
            {"total_kw": [], "pv_kwh": 0.0, "flex_kw": {cid: [] for cid in _consumer_column_ids()}},
        )
        bucket["total_kw"].append(float(sample["total_kw"]))
        bucket["pv_kwh"] += float(sample.get("pv_kwh", 0.0))
        for cid, val in (sample.get("flex_kw") or {}).items():
            if cid in bucket["flex_kw"]:
                bucket["flex_kw"][cid].append(float(val))

    rows = []
    for hour_start, bucket in sorted(buckets.items()):
        total = round(sum(bucket["total_kw"]) / len(bucket["total_kw"]), 3)
        flex = {
            cid: round(sum(vals) / len(vals), 3) if vals else 0.0
            for cid, vals in bucket["flex_kw"].items()
        }
        rows.append(
            build_hour_row_from_measurements(
                hour_start,
                total_kw=total,
                pv_kw=round(bucket["pv_kwh"], 3),
                flex_kw=flex,
            )
        )
    return rows


def flush_pending_samples(now: datetime | None = None) -> int:
    """
    Schreibt abgeschlossene Stunden aus dem Pending-Puffer nach cons_data.csv.
    hourly: alle vollständigen Stunden vor der aktuellen
    daily: einmal pro Tag alle Stunden des Vortags (und älter)
    Returns: Anzahl geschriebener Stunden.
    """
    now = now or datetime.now()
    current_hour = now.replace(minute=0, second=0, microsecond=0)
    today = now.date()
    mode = get_write_mode()

    state = _load_pending_state()
    samples = state.get("samples") or []
    if not samples:
        return 0

    if mode == "daily":
        last_flush = state.get("last_daily_flush")
        if last_flush == str(today):
            return 0
        eligible = [
            s
            for s in samples
            if pd.to_datetime(s["ts"]).date() < today
        ]
        remaining = [
            s
            for s in samples
            if pd.to_datetime(s["ts"]).date() >= today
        ]
    else:
        eligible = [
            s
            for s in samples
            if pd.to_datetime(s["ts"]).replace(minute=0, second=0, microsecond=0) < current_hour
        ]
        remaining = [
            s
            for s in samples
            if pd.to_datetime(s["ts"]).replace(minute=0, second=0, microsecond=0) >= current_hour
        ]

    if not eligible:
        return 0

    rows = _aggregate_samples_to_hours(eligible)
    if rows:
        append_measured_hours(rows)
        logger.info("cons_data: %s gemessene Stunde(n) geschrieben (%s-Modus).", len(rows), mode)

    state["samples"] = remaining
    if mode == "daily":
        state["last_daily_flush"] = str(today)
    _save_pending_state(state)
    return len(rows)


def record_and_maybe_flush(
    *,
    total_kw: float | None,
    pv_kwh_interval: float,
    flex_kw: dict[str, float] | None = None,
    sample_time: datetime | None = None,
) -> int:
    """Ein Aufruf pro main.py-Durchlauf: Sample speichern und ggf. flushen."""
    record_live_sample(
        total_kw=total_kw,
        pv_kwh_interval=pv_kwh_interval,
        flex_kw=flex_kw,
        sample_time=sample_time,
    )
    return flush_pending_samples(sample_time)
