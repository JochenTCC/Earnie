"""User test environment (SetupAssistant P8, design internal doc setup-assistant-user-test).

``scripts/run_user_test.py`` owns a test folder and starts the app with
``EARNIE_USER_TEST_ROOT`` pointing to it::

    <root>/.earnie-user-test      marker
    <root>/workspace/             config/, runtime/, cache/ of the current person
    <root>/results/<id>/lauf-NN/  stored results
    <root>/counter.json           last number per date

The app writes the consent, stores the house after „Übernehmen“ and asks for a reset; only the
launcher deletes the workspace (it restarts the app, so no cached value of a person survives).
``scripts/user_test_calculate.py`` adds the costs after the appointment. Every failure raises
``UserTestError`` with a German message; nothing is stored half.
"""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import tempfile
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from runtime_store.env_vars import read_env

ROOT_ENV_SUFFIX = "USER_TEST_ROOT"
COMMIT_ENV_SUFFIX = "USER_TEST_COMMIT"
MARKER_NAME = ".earnie-user-test"
RESET_REQUEST_NAME = "reset-request"
COUNTER_NAME = "counter.json"
WORKSPACE_NAME = "workspace"
RESULTS_NAME = "results"
WORKSPACE_DIRS = ("config", "runtime", "cache")
CONSENT_FILE = "user_test_consent.json"
CONTACT_FILE = "user_test_contact.json"
STATE_FILE = "user_test_state.json"
RESULT_FILE = "result.json"
ID_PREFIX = "Testkandidat"
RETENTION_DAYS = 90
# 2: stored without a simulation; ``calculation`` is added later.
RESULT_FORMAT_VERSION = 2
# Changes with every edit of the consent page, so a result says which text was agreed to.
CONSENT_TEXT_VERSION = 2
# About 10 km: enough for sun and weather, not enough to find a house.
COORDINATE_DECIMALS = 1
PLACE_REPLACEMENT = "Ort"
COST_NOTE = (
    "Stromkosten im Zeitraum in EUR: Energie, Netz, Abgaben und anteilige Grundgebühren, "
    "abzüglich Einspeiseerlös; ohne Brennstoffe wie Gas oder Pellets"
)
_CONFIG_FILES = ("house_profiles.json", "components.json", "backtesting_scenarios.json")
# Only there with an own grid fee („Eigener Arbeitspreis“).
_OPTIONAL_CONFIG_FILES = ("user_grid_fees.json",)
# References to the shipped catalogs and the time zone: a place name in them stays, else the
# calculation would not find the tariff. They say no more than tariff and grid area do.
_CATALOG_KEYS = frozenset(
    {"import_tariff_id", "export_tariff_id", "grid_area_id", "area_id", "timezone_name"}
)
_ANSWERS_FILE = "setup_assistant.json"
_CALCULATION_FILES = ("backtesting_log.json", "backtesting.csv")
_ID_RE = re.compile(rf"{ID_PREFIX}-(\d{{4}}-\d{{2}}-\d{{2}})-(\d{{2,}})")
_RUN_RE = re.compile(r"lauf-(\d{2,})")
_MAIL_RE = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")
_store_lock = threading.Lock()


class UserTestError(RuntimeError):
    """A step of the test environment failed; the message is German and names the reason."""


# --- folder ----------------------------------------------------------------------------------


def check_root(root: Path) -> Path:
    """The resolved test folder, or ``UserTestError`` when it must not be used.

    Refused: a folder inside a git repository (results must never reach one; this also covers
    ``earnie_env``) and a folder with foreign content.
    """
    resolved = root.resolve()
    for parent in (resolved, *resolved.parents):
        if (parent / ".git").exists():
            raise UserTestError(
                f"Der Testordner {resolved} liegt im Git-Repository {parent}. Testergebnisse "
                "dürfen nie in ein Repository gelangen; bitte einen Ordner außerhalb wählen."
            )
    if resolved.exists() and not resolved.is_dir():
        raise UserTestError(f"{resolved} ist kein Ordner.")
    if resolved.exists() and not (resolved / MARKER_NAME).is_file() and any(resolved.iterdir()):
        raise UserTestError(
            f"Der Ordner {resolved} enthält schon andere Dateien und ist kein Testordner "
            f"({MARKER_NAME} fehlt). Bitte einen neuen oder leeren Ordner wählen."
        )
    return resolved


def prepare_root(root: Path) -> Path:
    """Create the test folder (or take the existing one) with a workspace; returns its path."""
    resolved = check_root(root)
    resolved.mkdir(parents=True, exist_ok=True)
    (resolved / MARKER_NAME).touch()
    (resolved / RESULTS_NAME).mkdir(exist_ok=True)
    workspace = _checked_workspace(resolved)
    for name in WORKSPACE_DIRS:
        (workspace / name).mkdir(parents=True, exist_ok=True)
    return resolved


def _checked_workspace(root: Path) -> Path:
    """``<root>/workspace`` of a marked test folder; never a link to somewhere else."""
    if not (root / MARKER_NAME).is_file():
        raise UserTestError(f"{root} ist kein Testordner ({MARKER_NAME} fehlt).")
    workspace = root / WORKSPACE_NAME
    if workspace.is_symlink() or workspace.is_junction() or workspace.resolve() != (
        root.resolve() / WORKSPACE_NAME
    ):
        raise UserTestError(f"{workspace} ist eine Verknüpfung; Zurücksetzen verweigert.")
    return workspace


def reset_workspace(root: Path, *, attempts: int = 20, wait_s: float = 0.5) -> None:
    """Delete the person's workspace and create an empty one; ``results`` stay untouched.

    Windows releases the files of an ended process with a delay, so a refused delete is tried
    again before it is an error.
    """
    workspace = _checked_workspace(root)
    for attempt in range(attempts):
        try:
            if workspace.exists():
                shutil.rmtree(workspace)
            break
        except OSError as exc:
            if attempt == attempts - 1:
                raise UserTestError(
                    f"Der Arbeitsbereich {workspace} lässt sich nicht löschen: {exc}"
                ) from exc
            time.sleep(wait_s)
    (root / RESET_REQUEST_NAME).unlink(missing_ok=True)
    prepare_root(root)


# --- inside the app --------------------------------------------------------------------------


def is_user_test() -> bool:
    return bool(read_env(ROOT_ENV_SUFFIX))


def active_root() -> Path:
    """The test folder of the running app; its env root must be the workspace in it."""
    from runtime_store.persist_paths_base import env_root

    root = Path(read_env(ROOT_ENV_SUFFIX)).resolve()
    workspace = _checked_workspace(root)
    if Path(env_root()).resolve() != workspace.resolve():
        raise UserTestError(
            f"Die Testumgebung arbeitet nicht in {workspace}, sondern in {env_root()}. Bitte nur "
            "mit „python -m scripts.run_user_test“ starten."
        )
    return root


def _runtime_file(root: Path, name: str) -> Path:
    return root / WORKSPACE_NAME / "runtime" / name


def _read_json(path: Path) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise UserTestError(f"{path.name} ist nicht lesbar: {exc}") from exc
    if not isinstance(doc, dict):
        raise UserTestError(f"{path.name} ist kein JSON-Objekt.")
    return doc


def _write_json(path: Path, doc: dict[str, Any]) -> None:
    """Replace ``path`` in one step, so a crash leaves the old file, never half of a new one."""
    handle, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(doc, stream, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def has_consent(root: Path) -> bool:
    return _runtime_file(root, CONSENT_FILE).is_file()


def record_consent(root: Path, *, now: datetime, result_mail: str | None = None) -> None:
    """Store the consent; with ``result_mail`` also the address the person wants the result at.

    The address stays in a file of its own, so it reaches neither ``result.json`` nor the CSV.
    """
    contact = _runtime_file(root, CONTACT_FILE)
    if result_mail is None:
        contact.unlink(missing_ok=True)
    else:
        address = result_mail.strip()
        if len(address) > 254 or not _MAIL_RE.fullmatch(address):
            raise UserTestError("Bitte geben Sie eine gültige E-Mail-Adresse ein.")
        _write_json(contact, {"email": address})
    _write_json(
        _runtime_file(root, CONSENT_FILE),
        {"text_version": CONSENT_TEXT_VERSION, "given_at": now.isoformat(timespec="seconds")},
    )


def request_reset(root: Path) -> None:
    """Ask the launcher for an empty environment (it ends and restarts this app)."""
    (root / RESET_REQUEST_NAME).touch()


def reset_requested(root: Path) -> bool:
    return (root / RESET_REQUEST_NAME).is_file()


# --- results ---------------------------------------------------------------------------------


def result_ids(root: Path) -> list[str]:
    folder = root / RESULTS_NAME
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if p.is_dir() and _ID_RE.fullmatch(p.name))


def run_folders(root: Path, result_id: str) -> list[Path]:
    folder = root / RESULTS_NAME / result_id
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_dir() and _RUN_RE.fullmatch(p.name))


def current_id(root: Path) -> str | None:
    """The id of the current person once something was stored (or tried to be) for them."""
    path = _runtime_file(root, STATE_FILE)
    return str(_read_json(path)["id"]) if path.is_file() else None


def _assign_id(root: Path, day: date) -> str:
    """The person's id; numbers count per day and are never given twice, even after a deletion."""
    known = current_id(root)
    if known is not None:
        return known
    counter_path = root / COUNTER_NAME
    counter = _read_json(counter_path) if counter_path.is_file() else {}
    key = day.isoformat()
    last = counter.get(key, 0)
    if isinstance(last, bool) or not isinstance(last, int):
        raise UserTestError(f"{COUNTER_NAME}: Wert für {key} ist keine ganze Zahl ({last!r}).")
    used = [
        int(match.group(2))
        for match in map(_ID_RE.fullmatch, result_ids(root))
        if match and match.group(1) == key
    ]
    number = max([last, *used]) + 1
    result_id = f"{ID_PREFIX}-{key}-{number:02d}"
    _write_json(counter_path, {**counter, key: number})
    _write_json(_runtime_file(root, STATE_FILE), {"id": result_id})
    return result_id


def is_applied(root: Path) -> bool:
    """The person pressed „Übernehmen“ at least once (the assistant created its objects)."""
    path = root / WORKSPACE_NAME / "config" / _ANSWERS_FILE
    return path.is_file() and bool(_read_json(path).get("created"))


def store_house(root: Path, *, now: datetime) -> Path:
    """Store answers and configuration of the current person; returns the folder of the run.

    Without a change since the last run nothing is written and that run is returned. After a
    change the person gets the next ``lauf-NN`` under the same id; no run is ever overwritten.
    """
    with _store_lock:
        if not has_consent(root):
            raise UserTestError("Ohne Einwilligung wird nichts gespeichert.")
        if not is_applied(root):
            raise UserTestError("Der Vorschlag ist noch nicht übernommen.")
        try:
            return _last_unchanged_run(root) or _store_run(root, now=now)
        except (OSError, ValueError, LookupError, TypeError) as exc:
            raise UserTestError(f"Das Haus konnte nicht gespeichert werden: {exc!r}") from exc


def has_unstored_changes(root: Path) -> bool:
    """The configuration differs from the last stored run (e.g. edited in the Hauskonfigurator)."""
    return is_applied(root) and _last_unchanged_run(root) is None


def _scrubbed_house(root: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]], Any]:
    """(answers, configuration documents, place label): the first two without the place."""
    config = root / WORKSPACE_NAME / "config"
    answers = _read_json(config / _ANSWERS_FILE)["answers"]
    documents = _read_house_documents(config)
    scrub = _place_scrubber(answers["haus"], documents["house_profiles.json"])
    return (
        scrub(answers),
        {name: scrub(doc) for name, doc in documents.items()},
        answers["haus"].get("place_label"),
    )


def house_files(folder: Path) -> list[str]:
    """Names of the configuration documents in a config folder or a stored run."""
    return [*_CONFIG_FILES, *(n for n in _OPTIONAL_CONFIG_FILES if (folder / n).is_file())]


def _read_house_documents(folder: Path) -> dict[str, dict[str, Any]]:
    return {name: _read_json(folder / name) for name in house_files(folder)}


def _last_unchanged_run(root: Path) -> Path | None:
    known = current_id(root)
    runs = run_folders(root, known) if known else []
    if not runs:
        return None
    _answers, documents, _place = _scrubbed_house(root)
    return runs[-1] if _read_house_documents(runs[-1]) == documents else None


def _store_run(root: Path, *, now: datetime) -> Path:
    answers, documents, place = _scrubbed_house(root)
    result = _result_document(root, answers, documents, now=now)
    result_id = _assign_id(root, now.date())
    runs = run_folders(root, result_id)
    number = int(_RUN_RE.fullmatch(runs[-1].name).group(1)) + 1 if runs else 1
    target = root / RESULTS_NAME / result_id / f"lauf-{number:02d}"
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".tmp-", dir=target.parent))
    try:
        result.update(id=result_id, run=number)
        _write_json(staging / RESULT_FILE, result)
        _write_json(staging / "answers.json", answers)
        for name, doc in documents.items():
            _write_json(staging / name, doc)
        contact = _runtime_file(root, CONTACT_FILE)
        if contact.is_file():
            # Agreed to on the consent page: address and place, but not the searched text (it may
            # be a street) and no exact coordinates.
            _write_json(staging / CONTACT_FILE, {**_read_json(contact), "place": place})
        os.replace(staging, target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return target


def _place_pattern(haus: dict[str, Any]) -> re.Pattern[str] | None:
    """Matches the place names of the answers as whole words; ``None`` without a name."""
    from house_config.id_slug import slug_id

    label = str(haus.get("place_label") or "")
    query = str(haus.get("place_query") or "")
    # Region and country in the label („…, Vorarlberg“) say no more than the grid area does.
    names = {label.split(",")[0].strip(), *(part.strip() for part in query.split(","))}
    names = {n for n in names if re.search(r"[^\W\d_]", n)}
    if not names:
        return None
    # Ids carry the name as a slug („batterie_haus_bad_neudorf“).
    names |= {slug_id(n) for n in names}
    words = "|".join(re.escape(w) for w in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<![^\W_])(?:{words})(?![^\W_])", re.IGNORECASE)


def _own_id_map(profiles_doc: dict[str, Any]) -> dict[str, str]:
    """Ids built from the place („haus_bad_neudorf“ and its own grid area) -> neutral ones."""
    from house_config.own_grid_fee import own_area_id

    own_ids: dict[str, str] = {}
    for number, profile in enumerate(_profiles(profiles_doc), start=1):
        old, new = str(profile["id"]), f"haus_{number}"
        own_ids |= {old: new, own_area_id(old): own_area_id(new)}
    return own_ids


def _clean_leaf(value: Any, key: str, own_ids: dict[str, str], pattern: re.Pattern | None) -> Any:
    if key in ("place_label", "place_query"):
        return None
    if key in ("latitude", "longitude") and isinstance(value, (int, float)):
        return round(float(value), COORDINATE_DECIMALS)
    if not isinstance(value, str):
        return value
    if value in own_ids:
        return own_ids[value]
    if pattern is None or key in _CATALOG_KEYS:
        return value
    return pattern.sub(PLACE_REPLACEMENT, value)


def _place_scrubber(haus: dict[str, Any], profiles_doc: dict[str, Any]):
    """A function that removes the place from a document: names, search text, exact coordinates."""
    pattern = _place_pattern(haus)
    own_ids = _own_id_map(profiles_doc)

    def clean(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {own_ids.get(k, k): clean(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(item, key) for item in value]
        return _clean_leaf(value, key, own_ids, pattern)

    return clean


def _profiles(doc: dict[str, Any]) -> list[dict[str, Any]]:
    profiles = doc.get("profiles") or []
    if isinstance(profiles, dict):
        return [{**profile, "id": pid} for pid, profile in profiles.items()]
    return list(profiles)


def _result_document(
    root: Path,
    answers: dict[str, Any],
    documents: dict[str, dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, Any]:
    from version import __version__

    live_id = _read_json(root / WORKSPACE_NAME / "config" / "config.json")["live_scenario_id"]
    pv, haushalt = answers["pv_batterie"], answers["haushalt"]
    return {
        "format_version": RESULT_FORMAT_VERSION,
        "stored_at": now.isoformat(timespec="seconds"),
        "consent": _read_json(_runtime_file(root, CONSENT_FILE)),
        "earnie_version": __version__,
        "commit": read_env(COMMIT_ENV_SUFFIX) or None,
        "house": {
            "persons": haushalt.get("persons"),
            "annual_kwh": _live_profile(live_id, documents)["annual_kwh"],
            "has_pv": pv.get("has_pv"),
            "has_battery": pv.get("has_battery"),
            "has_ev": answers["eauto"].get("has_ev"),
            "heat_source": answers["heizung"].get("heat_source"),
        },
        "present_scenario_id": live_id,
        "calculation": None,
    }


# --- later calculation -----------------------------------------------------------------------


def add_calculation(
    run_folder: Path, runtime: Path, *, now: datetime, commit: str, seconds: int
) -> None:
    """Add the finished simulation in ``runtime`` to a stored run; ``result.json`` comes last.

    So a run counts as calculated only when every file is there.
    """
    from version import __version__

    result = read_result(run_folder)
    log = _read_json(runtime / _CALCULATION_FILES[0])
    try:
        calculation = {
            "calculated_at": now.isoformat(timespec="seconds"),
            "earnie_version": __version__,
            "commit": commit,
            "computing_seconds": seconds,
            **_costs(log, _read_json(run_folder / "backtesting_scenarios.json"), result),
        }
        for name in _CALCULATION_FILES:
            part = run_folder / f".{name}.tmp"
            shutil.copyfile(runtime / name, part)
            os.replace(part, run_folder / name)
        _write_json(run_folder / RESULT_FILE, {**result, "calculation": calculation})
    except (OSError, ValueError, LookupError, TypeError) as exc:
        raise UserTestError(f"Das Rechenergebnis ist unvollständig: {exc!r}") from exc


def _costs(
    log: dict[str, Any], scenarios_doc: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    """Period and yearly costs per stored scenario; a missing scenario is an error."""
    if log["live_scenario_id"] != result["present_scenario_id"]:
        raise ValueError(f"Ist-Szenario ist {log['live_scenario_id']!r}")
    start, end = (date.fromisoformat(log["period"][key][:10]) for key in ("start", "end"))
    totals = log["summary"]["total_eur"]
    return {
        "period": {"start": str(start), "end": str(end), "days": (end - start).days + 1},
        "cost_note": COST_NOTE,
        "scenarios": [
            {
                "id": scenario["id"],
                "label": log["labels"][scenario["id"]],
                "import_tariff_id": scenario["settings"].get("import_tariff_id"),
                "export_tariff_id": scenario["settings"].get("export_tariff_id"),
                "cost_eur": float(totals[scenario["id"]]),
            }
            for scenario in scenarios_doc["scenarios"]
        ],
    }


def _live_profile(live_id: str, documents: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The house profile of the present scenario; ``LookupError`` without one."""
    scenarios = {s["id"]: s for s in documents["backtesting_scenarios.json"]["scenarios"]}
    profiles = {p["id"]: p for p in _profiles(documents["house_profiles.json"])}
    return profiles[scenarios[live_id]["settings"]["house_profile_id"]]


# --- reading and deleting --------------------------------------------------------------------


def read_result(run_folder: Path) -> dict[str, Any]:
    result = _read_json(run_folder / RESULT_FILE)
    if result.get("format_version") != RESULT_FORMAT_VERSION:
        raise UserTestError(
            f"{run_folder} hat Format {result.get('format_version')!r}, erwartet wird "
            f"{RESULT_FORMAT_VERSION}."
        )
    return result


def latest_runs(root: Path) -> list[Path]:
    """The last run of every person: an earlier one is the state before a correction."""
    return [runs[-1] for result_id in result_ids(root) if (runs := run_folders(root, result_id))]


def list_results(root: Path) -> list[dict[str, Any]]:
    """The ``result.json`` of every person's last run, by id."""
    return [read_result(folder) for folder in latest_runs(root)]


def contact_of(root: Path, result: dict[str, Any]) -> dict[str, Any] | None:
    """Address and place of a person who wants the result by mail, else ``None``."""
    path = root / RESULTS_NAME / result["id"] / f"lauf-{result['run']:02d}" / CONTACT_FILE
    return _read_json(path) if path.is_file() else None


def is_past_retention(result: dict[str, Any], today: date) -> bool:
    stored = datetime.fromisoformat(result["stored_at"]).date()
    return today > stored + timedelta(days=RETENTION_DAYS)


CSV_COLUMNS = (
    "id", "run", "stored_at", "past_retention", "persons", "annual_kwh", "has_pv", "has_battery",
    "has_ev", "heat_source", "calculated_at", "period_start", "period_end", "days", "scenario",
    "import_tariff_id", "export_tariff_id", "cost_eur", "difference_to_present_eur",
    "computing_seconds", "earnie_version", "commit", "calculated_with_commit",
)


def result_rows(results: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    """One row per scenario, or a single one without costs while a house is not calculated.

    The difference is scenario minus present tariff (negative: cheaper).
    """
    rows = []
    for result in results:
        house = {
            "id": result["id"],
            "run": result["run"],
            "stored_at": result["stored_at"],
            "past_retention": is_past_retention(result, today),
            **result["house"],
            "earnie_version": result["earnie_version"],
            "commit": result["commit"],
        }
        if result["calculation"] is None:
            rows.append({**dict.fromkeys(CSV_COLUMNS), **house})
        else:
            rows.extend({**house, **cost} for cost in _cost_rows(result))
    return rows


def _cost_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    calculation = result["calculation"]
    costs = {s["id"]: s["cost_eur"] for s in calculation["scenarios"]}
    present = costs[result["present_scenario_id"]]
    return [
        {
            "calculated_at": calculation["calculated_at"],
            "period_start": calculation["period"]["start"],
            "period_end": calculation["period"]["end"],
            "days": calculation["period"]["days"],
            "scenario": scenario["label"],
            "import_tariff_id": scenario["import_tariff_id"],
            "export_tariff_id": scenario["export_tariff_id"],
            "cost_eur": round(scenario["cost_eur"], 2),
            "difference_to_present_eur": round(scenario["cost_eur"] - present, 2),
            "computing_seconds": calculation["computing_seconds"],
            "calculated_with_commit": calculation["commit"],
        }
        for scenario in calculation["scenarios"]
    ]


def write_csv(rows: list[dict[str, Any]], path: Path) -> None:
    for parent in path.resolve().parents:
        if (parent / ".git").exists():
            raise UserTestError(f"{path} liegt im Git-Repository {parent}; bitte anderswo ablegen.")
    # utf-8-sig, semicolon and decimal comma: opens correctly in a German Excel.
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, CSV_COLUMNS, delimiter=";")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {k: str(v).replace(".", ",") if isinstance(v, float) else v for k, v in row.items()}
            )


def delete_result(root: Path, result_id: str) -> None:
    """Delete every run of ``result_id``; its number is not given again (``counter.json``)."""
    check_root(root)
    if not (root / MARKER_NAME).is_file():
        raise UserTestError(f"{root} ist kein Testordner ({MARKER_NAME} fehlt).")
    if result_id not in result_ids(root):
        raise UserTestError(f"Es gibt kein Ergebnis „{result_id}“.")
    if result_id == current_id(root):
        raise UserTestError(
            f"„{result_id}“ gehört zur aktuellen Testperson; die offene Seite würde es wieder "
            "speichern. Bitte zuerst „Nächste Testperson“ wählen, dann löschen."
        )
    shutil.rmtree(root / RESULTS_NAME / result_id)
