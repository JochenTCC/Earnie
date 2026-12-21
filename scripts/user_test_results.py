#!/usr/bin/env python3
"""List, export and delete the stored results of the user test environment.

    python -m scripts.user_test_results --root <folder> list [--csv <file>]
    python -m scripts.user_test_results --root <folder> delete Testkandidat-2027-01-14-01
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from runtime_store.user_test import (
    COST_NOTE,
    MARKER_NAME,
    RESULTS_NAME,
    RETENTION_DAYS,
    UserTestError,
    contact_of,
    delete_result,
    list_results,
    result_rows,
    run_folders,
    write_csv,
)


def _print_rows(rows: list[dict]) -> None:
    last = None
    for row in rows:
        if row["id"] != last:
            last = row["id"]
            late = f"  ! älter als {RETENTION_DAYS} Tage, bitte löschen" if row["past_retention"] else ""
            period = f", {row['days']} Tage ab {row['period_start']}" if row["days"] else ""
            print(
                f"\n{row['id']} (Lauf {row['run']}): {row['persons']} Personen, "
                f"{row['annual_kwh']:.0f} kWh/Jahr, PV {row['has_pv']}, Batterie "
                f"{row['has_battery']}, E-Auto {row['has_ev']}, Heizung {row['heat_source']}"
                f"{period}{late}"
            )
        if row["cost_eur"] is None:
            print("  noch nicht gerechnet (scripts.user_test_calculate)")
            continue
        print(
            f"  {row['scenario']:<42} {row['cost_eur']:>10.2f} EUR  "
            f"{row['difference_to_present_eur']:>+10.2f} EUR zum Ist-Szenario"
        )


def _print_contacts(root: Path, results: list[dict]) -> None:
    """Who wants the result by mail; only on the screen, never in the CSV."""
    contacts = [(result, contact_of(root, result)) for result in results]
    if any(contact for _result, contact in contacts):
        print("\nErgebnis per E-Mail gewünscht:")
    for result, contact in contacts:
        if contact:
            print(f"  {result['id']} (Lauf {result['run']}): {contact['email']}, Ort {contact['place']}")


def _list(root: Path, csv_path: Path | None) -> None:
    results = list_results(root)
    rows = result_rows(results, date.today())
    if not rows:
        print("Keine gespeicherten Ergebnisse.")
        return
    _print_rows(rows)
    _print_contacts(root, results)
    print(f"\n{COST_NOTE}. Differenz negativ = günstiger als die bisherigen Tarife.")
    if csv_path is not None:
        write_csv(rows, csv_path)
        print(f"CSV geschrieben: {csv_path}")


def _delete(root: Path, result_id: str) -> int:
    folder = root / RESULTS_NAME / result_id
    print(f"Gelöscht wird {folder} mit {len(run_folders(root, result_id))} Lauf/Läufen, endgültig.")
    if input("Zum Bestätigen die Kennung eingeben: ").strip() != result_id:
        print("Abgebrochen, nichts gelöscht.")
        return 1
    delete_result(root, result_id)
    print("Gelöscht.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ergebnisse der Testumgebung")
    parser.add_argument("--root", required=True, type=Path, help="Testordner von run_user_test")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="Ergebnisse zeigen")
    listing.add_argument("--csv", type=Path, help="zusätzlich als CSV schreiben")
    commands.add_parser("delete", help="ein Ergebnis löschen").add_argument("id")
    args = parser.parse_args(argv)
    try:
        if not (args.root / MARKER_NAME).is_file():
            raise UserTestError(f"{args.root} ist kein Testordner ({MARKER_NAME} fehlt).")
        if args.command == "delete":
            return _delete(args.root, args.id)
        _list(args.root, args.csv)
    except UserTestError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
