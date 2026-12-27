"""Page „Manuelle Geräte“ for the browser: start recommendations, plans and energy reserves.

Texts and rules come from ``ui/pages/page_devices.py``. The browser names a start by its time, not
by its place in the table: the starts move on every half hour while the page stays open.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

import config
from runtime_store import appliance_schedules
from runtime_store.live_display_loader import load_live_display_snapshot
from runtime_store.powerstation_reserves import set_trigger
from settings import appliances as appliance_settings
from settings.json_io import read_json_dict
from ui import doc_links
from ui.number_format import format_decimal, format_euro
from ui.pages import page_devices as shared
from ui.web.panels import flag, text_field


def _thresholds() -> dict[str, float]:
    """Read from the file: this process keeps its configuration until the next planning cycle."""
    raw = read_json_dict(config.CONFIG.config_path).get("appliance_recommendation")
    return appliance_settings.normalize_appliance_recommendation(raw)


def _advice_card(appliance: dict, matrix: list, settings) -> dict[str, Any]:
    card: dict[str, Any] = {
        "id": str(appliance["id"]),
        "name": appliance["name"],
        "captions": shared.appliance_captions(appliance),
    }
    try:
        rec = shared.recommendation(appliance, matrix, settings)
    except ValueError as exc:
        return {**card, "warning": str(exc)}
    active = appliance_schedules.active_schedule_for(appliance["id"])
    best = rec.cheapest
    return {
        **card,
        "best": f"Günstigste Startzeit: **{best.start_datetime:%H:%M} Uhr** · {format_euro(best.cost_eur)}",
        "now": _delta(rec.immediate.cost_eur, best.cost_eur, unit=" €"),
        "plan": shared.plan_text(active) if active else None,
        "skipped": shared.skipped_text(rec) if rec.skipped_start_slots else None,
        "starts": [
            {
                "at": option.start_datetime.isoformat(),
                "time": f"{option.start_datetime:%H:%M}",
                "stars": option.stars,
                "ranking": shared.stars_text(option.stars),
                "delta": _delta(option.cost_eur, best.cost_eur),
                "planned": bool(active and shared.schedule_matches_option(active, option.start_datetime)),
            }
            for option in rec.options
        ],
    }


def _delta(cost_eur: float, best_eur: float, unit: str = "") -> dict[str, Any]:
    delta = shared.delta_to_best_eur(cost_eur, best_eur)
    return {"text": f"{format_decimal(delta, signed=True)}{unit}", "color": shared.delta_color(delta)}


def _reserve_card(appliance: dict) -> dict[str, Any]:
    linked = bool(shared.powerstation_of(appliance))
    return {
        "id": str(appliance["id"]),
        "name": appliance["name"],
        "captions": shared.reserve_lines(appliance) if linked else [],
        "released": linked and shared.reserve_released(appliance),
        "error": None if linked else shared.NO_POWERSTATION,
    }


def page(message: str | None = None) -> dict[str, Any]:
    appliances = config.get_appliances()
    advice, reserve = shared.split_by_mode(appliances)
    docs = doc_links.get_page_docs("devices")
    out: dict[str, Any] = {
        "title": shared.PAGE_TITLE,
        "help": f"{shared.DEVICES_HELP}\n\n{doc_links.markdown_doc_link(docs.primary)}",
        "message": message,
        "intro": shared.INTRO if appliances else None,
        "notice": None if appliances else {"kind": "info", "text": shared.NO_DEVICES},
        "advice": [],
        "stars": None,
        "reserve": [_reserve_card(appliance) for appliance in reserve],
        "labels": {
            "plan_hint": shared.PLAN_HINT,
            "on": shared.TRIGGER_ON,
            "off": shared.TRIGGER_OFF,
            "off_help": shared.TRIGGER_OFF_HELP,
            "off_locked_help": shared.TRIGGER_OFF_LOCKED_HELP,
        },
    }
    if not advice:
        return out
    matrix, kind, text = shared.planning_data(load_live_display_snapshot())
    out["notice"] = {"kind": kind, "text": text}
    if matrix:
        values = _thresholds()
        settings = shared.star_thresholds(values)
        out["advice"] = [_advice_card(appliance, matrix, settings) for appliance in advice]
        out["stars"] = {
            "help": shared.STAR_HELP,
            "fields": [
                {"key": key, "label": label, "min": minimum, "step": step, "value": values[key]}
                for key, label, minimum, step in shared.STAR_FIELDS
            ],
        }
    return out


# --- inputs --------------------------------------------------------------------------------


def _device(body: dict[str, Any], *, reserve: bool) -> dict:
    wanted = text_field(body, "device")
    devices = shared.split_by_mode(config.get_appliances())[1 if reserve else 0]
    found = next((a for a in devices if str(a["id"]) == wanted), None)
    if found is None:
        raise ValueError(f"Unbekanntes Gerät: {wanted!r}.")
    return found


def _change_plan(body: dict[str, Any]) -> str | None:
    """Plan the start the browser showed, or remove the plan for it."""
    appliance, on = _device(body, reserve=False), flag(body)
    start = datetime.fromisoformat(text_field(body, "start"))
    if start.tzinfo is None:
        raise ValueError("'start' braucht eine Zeitzone.")
    if not on:
        active = appliance_schedules.active_schedule_for(appliance["id"])
        if active and shared.schedule_matches_option(active, start):
            appliance_schedules.remove_schedule(appliance["id"])
        return None
    matrix, _kind, text = shared.planning_data(load_live_display_snapshot())
    if not matrix:
        raise ValueError(text)
    rec = shared.recommendation(appliance, matrix, shared.star_thresholds(_thresholds()))
    if start not in [option.start_datetime for option in rec.options]:
        raise ValueError("Die Startzeiten haben sich verschoben, bitte neu auswählen.")
    appliance_schedules.save_schedule(
        appliance["id"],
        start_at=start,
        power_kw=shared.appliance_power_kw(appliance),
        runtime_h=shared.appliance_runtime_h(appliance),
    )
    return None


def _change_trigger(body: dict[str, Any]) -> None:
    appliance, on = _device(body, reserve=True), flag(body)
    powerstation = shared.powerstation_of(appliance)
    if not powerstation:
        raise ValueError(shared.NO_POWERSTATION)
    if not on and not shared.reserve_released(appliance):
        raise ValueError(shared.TRIGGER_OFF_LOCKED_HELP)
    set_trigger(powerstation, active=on)


def _change_stars(body: dict[str, Any]) -> str:
    from runtime_store.shadow.errors import ConfigReadOnlyError

    values = {}
    for key, label, minimum, _step in shared.STAR_FIELDS:
        value = body.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
            raise ValueError(f"{label}: Zahl ab {format_decimal(minimum, 1)} erwartet.")
        values[key] = float(value)
    if values["pct_stars_1"] <= values["pct_stars_4"]:
        raise ValueError("„Ab 1 Stern“ muss größer sein als „Bis 4 Sterne“.")
    try:
        appliance_settings.update_appliance_recommendation_in_file(
            config.CONFIG.config_path, _thresholds(), values
        )
    except ConfigReadOnlyError as exc:
        raise ValueError(str(exc)) from exc
    return shared.STARS_SAVED


INPUTS = {"device_plan": _change_plan, "device_trigger": _change_trigger, "device_stars": _change_stars}


def change(body: dict[str, Any]) -> dict[str, Any]:
    return page(INPUTS[body["kind"]](body))
