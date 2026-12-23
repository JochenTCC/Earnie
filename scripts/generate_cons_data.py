#!/usr/bin/env python3
"""
generate_cons_data.py – Erzeugt cons_data.csv aus dem Hausprofil des Ist-Szenarios.

Einmaliger Migrations-Job; laufende Pflege erfolgt über main.py (cons_data_store).

Aufruf: python -m scripts.generate_cons_data
"""
from __future__ import annotations

import argparse
import os
from datetime import date, datetime, timedelta

import pandas as pd

from runtime_store.config_load import load_config_or_exit

config = load_config_or_exit()
from data import cons_data_store
from data.cons_data_house_profile import (
    SynthesisProgress,
    build_synthetic_dataframe_from_house_profile,
    require_runtime_house_profile,
    resolve_runtime_house_profile,
)
from data.modeled_climate import ModeledClimateContext

_FLOOR_MESSAGE_ATTR = "baseload_floor_message"

SOURCE_LOXONE = cons_data_store.SOURCE_LOXONE
SOURCE_SYNTHETIC = cons_data_store.SOURCE_SYNTHETIC

get_output_path = cons_data_store.get_output_path
load_cons_data = cons_data_store.load_cons_data
save_cons_data = cons_data_store.save_cons_data
append_measured_hours = cons_data_store.append_measured_hours
build_hour_row_from_measurements = cons_data_store.build_hour_row_from_measurements


def build_from_loxone() -> pd.DataFrame | None:
    """Legacy one-shot: raw Loxone path pair removed (v3). Use main.py / house CSVs."""
    print(
        "[WARN] build_from_loxone: path_consumption/path_production wurden entfernt. "
        "cons_data pflegt main.py; Hausprofil-CSVs im Hauskonfigurator."
    )
    return None


def build_synthetic(
    start: date | None = None,
    end: date | None = None,
    *,
    progress: SynthesisProgress | None = None,
) -> pd.DataFrame:
    today = datetime.now().date()
    if end is None:
        end = today - timedelta(days=1)
    if start is None:
        retention = cons_data_store.get_retention_months()
        days = max(365, retention * 31) if retention > 0 else 395
        start = end - timedelta(days=days)

    house_profile = require_runtime_house_profile()
    from house_config.baseload import (
        ensure_baseload_not_over_allocated,
        profile_baseload_floor_message,
    )

    ensure_baseload_not_over_allocated(
        house_profile, context="cons_data-Generierung"
    )
    floor_message = profile_baseload_floor_message(house_profile)
    if floor_message is not None:
        print(f"[WARN] {floor_message}")  # a warning only: the baseline is generated
    # Every PV system with its own tilt, azimuth and losses, as the simulation models them.
    # No PV system in the live scenario means no PV in the data.
    climate = ModeledClimateContext.from_scenario(
        {
            "_house_profile": house_profile,
            "_planning_pv_systems": config.get_planning_pv_systems(),
        }
    )
    df = build_synthetic_dataframe_from_house_profile(
        house_profile,
        start=start,
        end=end,
        kwp=sum(system.kwp for system in climate.pv_systems),
        source=SOURCE_SYNTHETIC,
        climate=climate,
        progress=progress,
    )
    df = cons_data_store._normalize_cons_dataframe(df)
    df.attrs[_FLOOR_MESSAGE_ATTR] = floor_message
    consumer_ids = [
        col[: -len("_kw")]
        for col in df.columns
        if str(col).endswith("_kw")
        and str(col[: -len("_kw")]) not in {"total", "baseload", "pv"}
    ]
    print(
        f"[OK] Synthetische Daten aus Hausprofil '{house_profile.get('id')}' erzeugt: "
        f"{df.index.min()} -> {df.index.max()} ({len(df)} Stunden, "
        f"{len(consumer_ids)} Verbraucher)"
    )
    return df


def generate(
    source: str = "auto",
    output: str | None = None,
    synthetic_start: date | None = None,
    synthetic_end: date | None = None,
    progress: SynthesisProgress | None = None,
) -> pd.DataFrame:
    """``progress``: see :func:`build_synthetic_dataframe_from_house_profile` (synthesis
    only; Loxone reports nothing)."""
    output = output or get_output_path()

    if source == "auto":
        df = build_from_loxone()
        if df is None or df.empty:
            print("[INFO] Fallback auf synthetische Daten aus dem Hausprofil ...")
            df = build_synthetic(synthetic_start, synthetic_end, progress=progress)
    elif source == "loxone":
        df = build_from_loxone()
        if df is None or df.empty:
            raise SystemExit("Abbruch: Keine Loxone-Daten verfügbar.")
    elif source == "synthetic":
        df = build_synthetic(synthetic_start, synthetic_end, progress=progress)
    else:
        raise SystemExit(f"Unbekannte Quelle: {source}")

    floor_message = df.attrs.get(_FLOOR_MESSAGE_ATTR)
    # Read right before writing: main.py appends measured hours to the same file.
    existing = load_cons_data(output)
    df = cons_data_store.keep_measured_rows(df, existing)
    measured = int((df["source"] != SOURCE_SYNTHETIC).sum()) if not df.empty else 0
    print(f"[OK] {measured} gemessene Stunden übernommen.")
    save_cons_data(df, output, baseload_floor_message=floor_message)
    _warn_if_unbalanced(df)
    return df


def _warn_if_unbalanced(df: pd.DataFrame) -> None:
    """Print a warning when Σ cons_data in the SE window misses the Jahresverbrauch."""
    from data.cons_data_balance import cons_data_window_balance

    profile = resolve_runtime_house_profile()
    if not profile:
        return
    balance = cons_data_window_balance(df, profile)
    if balance["status"] != "ok":
        print(f"[WARN] {balance['message']}")


def print_stats(path: str | None = None) -> None:
    path = path or get_output_path()
    df = load_cons_data(path)
    if df.empty:
        print(f"Keine Daten in {path}")
        return
    print(f"\n[STATS] {path}")
    print(f"  Zeitraum: {df.index.min()} -> {df.index.max()}")
    print(f"  Stunden:  {len(df)}")
    print(f"  Quellen:  {df['source'].value_counts().to_dict()}")
    print(f"  Total kWh (Summe Stundenmittel): {df['total_kw'].sum():.1f}")
    print(f"  PV kWh:   {df['pv_kw'].sum():.1f}")


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.strptime(value, "%Y-%m-%d").date()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generische Stunden-Log-Datei für Earnie erzeugen."
    )
    parser.add_argument(
        "--source",
        choices=("auto", "loxone", "synthetic"),
        default="auto",
    )
    parser.add_argument("--output", default=None)
    parser.add_argument("--synthetic-start", type=_parse_date, default=None)
    parser.add_argument("--synthetic-end", type=_parse_date, default=None)
    parser.add_argument("--stats", action="store_true")
    args = parser.parse_args()

    if args.stats:
        print_stats(args.output)
        return

    generate(
        source=args.source,
        output=args.output,
        synthetic_start=args.synthetic_start,
        synthetic_end=args.synthetic_end,
    )
    print_stats(args.output or get_output_path())


if __name__ == "__main__":
    main()
