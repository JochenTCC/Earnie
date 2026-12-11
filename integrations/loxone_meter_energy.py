"""Loxone meter cumulative energy for slot-Ist ΔkWh overlay (VO push / inbox)."""
from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)

CHANNEL_PV = "pv"
CHANNEL_GRID = "grid"

FIELD_PV_ENERGY = "sens_pv_energy"
FIELD_GRID_IMPORT = "sens_grid_energy_import"
FIELD_GRID_EXPORT = "sens_grid_energy_export"
FIELD_CONSUMER_TOTAL = "sens_energy_total"
FIELD_ESS_CHARGE = "sens_ess_energy_charge"
FIELD_ESS_DISCHARGE = "sens_ess_energy_discharge"

PLANT_ENERGY_FIELDS = (
    FIELD_PV_ENERGY,
    FIELD_GRID_IMPORT,
    FIELD_GRID_EXPORT,
)
CONSUMER_ENERGY_FIELDS = (FIELD_CONSUMER_TOTAL,)
BATTERY_ENERGY_FIELDS = (FIELD_ESS_CHARGE, FIELD_ESS_DISCHARGE)
ENERGY_ACTIVATION_KINDS = frozenset(
    PLANT_ENERGY_FIELDS + CONSUMER_ENERGY_FIELDS + BATTERY_ENERGY_FIELDS
)


def meter_has_energy_states(meta: dict[str, Any] | None) -> bool:
    """True when LoxAPP3 Meter control exposes cumulative ``total``."""
    if not isinstance(meta, dict):
        return False
    if str(meta.get("type") or "") != "Meter":
        return False
    states = meta.get("states")
    if not isinstance(states, dict):
        return False
    return bool(str(states.get("total") or "").strip())


def meter_is_bidirectional(meta: dict[str, Any] | None) -> bool:
    if not isinstance(meta, dict):
        return False
    details = meta.get("details") if isinstance(meta.get("details"), dict) else {}
    details_type = str(details.get("type") or "").strip().lower()
    if details_type == "bidirectional":
        return True
    states = meta.get("states") if isinstance(meta.get("states"), dict) else {}
    return bool(str(states.get("totalNeg") or "").strip())


def energy_binding_activated(
    bindings: dict[str, Any] | None,
    field: str,
    *,
    qualified_id: str | None = None,
) -> bool:
    """True when the energy field key is present (Merker name may be empty).

    Consumers may hold the kind bare (``sens_energy_total``, meter import) or under the
    qualified id the mapping page stores (``consumer.kochen.sens_energy_total``); pass that
    consumer's own ``qualified_id`` so both count, and only for this consumer.
    """
    if not isinstance(bindings, dict):
        return False
    return field in bindings or (qualified_id is not None and qualified_id in bindings)


def _consumer_total_id(consumer: dict[str, Any]) -> str:
    from ehal.qualified_ids import qualified_consumer_id

    cid = str(consumer.get("id") or "").strip()
    return qualified_consumer_id(cid, str(consumer.get("type") or ""), FIELD_CONSUMER_TOTAL)


def activate_plant_energy_bindings(
    plant: dict[str, Any],
    *,
    pv: bool = False,
    grid: bool = False,
    bidirectional: bool = False,
) -> None:
    """Activate plant energy push fields on ``ehal_bindings`` (in-place)."""
    bindings = (
        dict(plant["ehal_bindings"])
        if isinstance(plant.get("ehal_bindings"), dict)
        else {}
    )
    if pv:
        bindings.setdefault(FIELD_PV_ENERGY, "")
    if grid:
        bindings.setdefault(FIELD_GRID_IMPORT, "")
        if bidirectional:
            bindings.setdefault(FIELD_GRID_EXPORT, "")
    plant["ehal_bindings"] = bindings


def activate_consumer_energy_bindings(consumer: dict[str, Any]) -> None:
    """Activate consumer energy push field on ``ehal_bindings`` (in-place).

    Consumers are mono only (``sens_energy_total``); they cannot export energy.
    """
    bindings = (
        dict(consumer["ehal_bindings"])
        if isinstance(consumer.get("ehal_bindings"), dict)
        else {}
    )
    bindings.setdefault(FIELD_CONSUMER_TOTAL, "")
    consumer["ehal_bindings"] = bindings


def activate_battery_energy_bindings(
    battery: dict[str, Any],
    *,
    bidirectional: bool = True,
) -> None:
    """Activate ESS energy push fields on ``batteries[].ehal_bindings`` (in-place).

    Storage meters are bipolar by default (charge + discharge). Keys are entity-scoped
    ``ess.{id}.sens_ess_energy_*`` when the battery has an id, else flat kinds.
    """
    from ehal.ess_fields import ess_field

    bindings = (
        dict(battery["ehal_bindings"])
        if isinstance(battery.get("ehal_bindings"), dict)
        else {}
    )
    bid = str(battery.get("id") or "").strip()
    charge_key = ess_field(bid, FIELD_ESS_CHARGE) if bid else FIELD_ESS_CHARGE
    discharge_key = ess_field(bid, FIELD_ESS_DISCHARGE) if bid else FIELD_ESS_DISCHARGE
    bindings.setdefault(charge_key, "")
    if bidirectional:
        bindings.setdefault(discharge_key, "")
    battery["ehal_bindings"] = bindings


def _read_counter(
    ehal_id: str,
    *,
    read_counter: Callable[..., float | None] | None,
    now: Any = None,
) -> float | None:
    if read_counter is not None:
        return read_counter(ehal_id, now=now) if now is not None else read_counter(ehal_id)
    from runtime_store.loxone_push_inbox import read_push_counter

    return (
        read_push_counter(ehal_id, now=now)
        if now is not None
        else read_push_counter(ehal_id)
    )


def read_plant_energy_readings(
    plant: dict[str, Any] | None = None,
    *,
    read_counter: Callable[..., float | None] | None = None,
    now: Any = None,
) -> dict[str, dict[str, float]]:
    """``{pv|grid: {total[, total_neg]}}`` from fresh inbox counters."""
    bindings = (
        (plant or {}).get("ehal_bindings")
        if isinstance((plant or {}).get("ehal_bindings"), dict)
        else {}
    )
    readings: dict[str, dict[str, float]] = {}
    if energy_binding_activated(bindings, FIELD_PV_ENERGY):
        # PV still bare plant (grid.meter-style pv.* deferred — see backlog 2.7.n).
        total = _read_counter(FIELD_PV_ENERGY, read_counter=read_counter, now=now)
        if total is not None:
            readings[CHANNEL_PV] = {"total": float(total)}
    if energy_binding_activated(bindings, FIELD_GRID_IMPORT):
        grid = _read_grid_energy(bindings, read_counter=read_counter, now=now)
        if "total" in grid:
            readings[CHANNEL_GRID] = grid
    return readings


def _read_grid_energy(
    bindings: dict[str, Any],
    *,
    read_counter: Callable[..., float | None] | None,
    now: Any,
) -> dict[str, float]:
    """``{total[, total_neg]}`` of the grid meter (import, export when activated)."""
    from ehal.qualified_ids import qualified_plant_id

    grid: dict[str, float] = {}
    import_id = qualified_plant_id(FIELD_GRID_IMPORT)
    total = _read_counter(import_id, read_counter=read_counter, now=now)
    if total is not None:
        grid["total"] = float(total)
    if energy_binding_activated(bindings, FIELD_GRID_EXPORT):
        export_id = qualified_plant_id(FIELD_GRID_EXPORT)
        total_neg = _read_counter(export_id, read_counter=read_counter, now=now)
        if total_neg is not None:
            grid["total_neg"] = float(total_neg)
    return grid


def _consumer_has_shared_meter(consumer: dict[str, Any]) -> bool:
    subtract_ids = (consumer.get("loxone_inputs") or {}).get("subtract_consumer_ids") or []
    return bool(subtract_ids)


def flex_energy_meter_config(
    consumers: list[dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """``{consumer_id: {}}`` for slot-Ist ΔE candidates (push fields; mono only)."""
    out: dict[str, dict[str, Any]] = {}
    for consumer in consumers or []:
        if not isinstance(consumer, dict):
            continue
        cid = str(consumer.get("id") or "").strip()
        if not cid or _consumer_has_shared_meter(consumer):
            continue
        bindings = consumer.get("ehal_bindings")
        if not energy_binding_activated(
            bindings, FIELD_CONSUMER_TOTAL, qualified_id=_consumer_total_id(consumer)
        ):
            continue
        out[cid] = {}
    return out


def read_flex_energy_readings(
    consumers: list[dict[str, Any]] | None,
    *,
    read_counter: Callable[..., float | None] | None = None,
    now: Any = None,
) -> dict[str, dict[str, float]]:
    """``{consumer_id: {total}}`` from fresh inbox counters (mono only)."""
    readings: dict[str, dict[str, float]] = {}
    for consumer in consumers or []:
        if not isinstance(consumer, dict):
            continue
        cid = str(consumer.get("id") or "").strip()
        if not cid or _consumer_has_shared_meter(consumer):
            continue
        total_id = _consumer_total_id(consumer)
        if not energy_binding_activated(
            consumer.get("ehal_bindings"), FIELD_CONSUMER_TOTAL, qualified_id=total_id
        ):
            continue
        total = _read_counter(total_id, read_counter=read_counter, now=now)
        if total is None:
            continue
        readings[cid] = {"total": float(total)}
    return readings


def load_live_profile_consumers() -> list[dict[str, Any]]:
    """Consumers from ``house_profiles.json`` live profile."""
    try:
        import os

        from house_config.profiles_store import load_house_profiles_document
        from runtime_store.persist_paths import resolve_house_profiles_json_path
        from ui.house_config_entities_io import resolve_live_profile_id
    except ImportError as exc:
        logger.warning("Zählerenergie: Live-Hausprofil nicht ladbar (%s) — keine Verbraucher.", exc)
        return []
    path = resolve_house_profiles_json_path()
    if not path or not os.path.isfile(path):
        return []
    try:
        doc = load_house_profiles_document(path)
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(doc, dict):
        return []
    profile_id = resolve_live_profile_id(doc)
    profiles = doc.get("profiles")
    if not profile_id:
        if profiles:
            logger.warning(
                "Zählerenergie: house_profile_id des Ist-Szenarios gibt es in "
                "house_profiles.json nicht — keine Verbraucher-Zähler gelesen."
            )
        return []
    if not isinstance(profiles, dict):
        return []
    profile = profiles.get(profile_id)
    if not isinstance(profile, dict):
        return []
    return [
        c for c in (profile.get("consumers") or []) if isinstance(c, dict)
    ]


def load_live_plant() -> dict[str, Any]:
    """Plant block from ``house_profiles.json``."""
    try:
        import os

        from house_config.profiles_store import load_house_profiles_document
        from runtime_store.persist_paths import resolve_house_profiles_json_path
    except ImportError:
        return {}
    path = resolve_house_profiles_json_path()
    if not path or not os.path.isfile(path):
        return {}
    try:
        doc = load_house_profiles_document(path)
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(doc, dict):
        return {}
    plant = doc.get("plant")
    return plant if isinstance(plant, dict) else {}


def _flex_power_sources(flex_kw: dict[str, Any] | None) -> dict[str, str]:
    return {str(key): "mean" for key in (flex_kw or {})}


def _flex_counter_delta(
    out: dict[str, Any],
    fid: str,
    open_read: Any,
    end_read: Any,
    *,
    bipolar_cfg: dict[str, Any] | None,
    dt_h: float,
    mean_kw: Any,
) -> float | None:
    """ΔkWh of one flex meter, ``None`` when missing or rejected (noted in ``out``)."""
    if not isinstance(open_read, dict) or not isinstance(end_read, dict):
        return None
    if counter_readings_too_coarse(*_channel_readings(open_read, end_read)):
        _note_coarse_counter(out, f"flex:{fid}")
        return None
    bipolar = bool((bipolar_cfg or {}).get("bidirectional"))
    delta = channel_delta_kwh(open_read, end_read, bipolar=bipolar)
    if delta is None:
        return None
    if _channel_jump_implausible(open_read, end_read, dt_h=dt_h):
        _note_implausible_counter(out, f"flex:{fid}", open_read, end_read)
        return None
    if _counter_disagrees(
        out,
        f"flex:{fid}",
        counter_kw=delta / dt_h,
        mean_kw=mean_kw,
        judge=mean_judges_counter(out),
    ):
        return None
    return delta


def _overlay_flex_counters(
    out: dict[str, Any],
    *,
    open_r: dict[str, Any],
    end_r: dict[str, Any],
    dt_h: float,
    flex_meter_config: dict[str, dict[str, Any]] | None,
) -> None:
    flex_open = open_r.get("flex")
    flex_end = end_r.get("flex")
    if not isinstance(flex_open, dict) or not isinstance(flex_end, dict):
        return
    flex_kw = dict(out.get("flex_kw") or {})
    flex_energy: dict[str, float] = dict(out.get("flex_energy_kwh") or {})
    flex_sources = _flex_power_sources(flex_kw)
    cfg = flex_meter_config or {}
    for consumer_id, open_read in flex_open.items():
        fid = str(consumer_id)
        delta = _flex_counter_delta(
            out,
            fid,
            open_read,
            flex_end.get(consumer_id),
            bipolar_cfg=cfg.get(fid),
            dt_h=dt_h,
            mean_kw=flex_kw.get(fid),
        )
        if delta is None:
            continue
        flex_kw[fid] = round(delta / dt_h, 3)
        flex_energy[fid] = round(delta, 4)
        flex_sources[fid] = "counter"
    out["flex_kw"] = flex_kw
    if flex_energy:
        out["flex_energy_kwh"] = flex_energy
    sources = out.setdefault("ist_power_source", {})
    sources["flex"] = flex_sources


# A counter whose readings only show 0.1 kWh steps or coarser (Loxone PV meter: whole kWh)
# misstates a quarter hour by >= 0.4 kW: one slot gets the whole step, its neighbours 0.
COUNTER_MAX_STEP_KWH = 0.01
_warned_coarse_channels: set[str] = set()


def _reading_step_kwh(value: float) -> float:
    """Finest decimal step the reading shows (1, 0.1, 0.01, 0.001 or finer)."""
    for digits in range(4):
        scaled = float(value) * 10**digits
        # Fixed tolerance in step units: float noise only, also on large totals.
        if abs(scaled - round(scaled)) < 1e-3:
            return 10.0**-digits
    return 10.0**-4


def counter_readings_too_coarse(*values: float | None) -> bool:
    """True when every reading shows only steps above ``COUNTER_MAX_STEP_KWH``.

    One reading with finer decimals proves the counter resolves finely. A fine counter
    lands on two round readings in a row only by chance (about 1 in 10 000 slots); that
    slot then keeps the sample mean.
    """
    present = [float(v) for v in values if v is not None]
    if not present:
        return False
    return min(_reading_step_kwh(v) for v in present) > COUNTER_MAX_STEP_KWH + 1e-12


def _channel_readings(*reads: dict[str, float] | None) -> list[float | None]:
    values: list[float | None] = []
    for read in reads:
        if isinstance(read, dict):
            values.extend(read.get(key) for key in ("total", "total_neg"))
    return values


def _note_coarse_counter(out: dict[str, Any], channel: str) -> None:
    out.setdefault("coarse_counters", []).append(channel)
    if channel in _warned_coarse_channels:
        return
    _warned_coarse_channels.add(channel)
    logger.warning(
        "Zählerenergie %s: Zählerstand kommt nur in Schritten > %.2f kWh — zu grob für "
        "Viertelstunden, Slot-Ist bleibt beim Leistungs-Mittelwert. Bitte handeln: "
        "den Zählerstand mit 3 Nachkommastellen senden (Loxone: Virtual-Output-Befehl "
        "<v.3> statt <v>; Home Assistant: Sensor in kWh mit Wh-Auflösung).",
        channel,
        COUNTER_MAX_STEP_KWH,
    )


def coarse_channel_label(channel: str, consumers: list[dict[str, Any]] | None = None) -> str:
    """User-facing name + EHAL id of a ``coarse_counters`` channel."""
    from ehal.qualified_ids import qualified_plant_id

    if channel == CHANNEL_PV:
        return f"PV-Zähler (`{FIELD_PV_ENERGY}`)"
    if channel == CHANNEL_GRID:
        return (
            f"Netzzähler (`{qualified_plant_id(FIELD_GRID_IMPORT)}` / "
            f"`{qualified_plant_id(FIELD_GRID_EXPORT)}`)"
        )
    if channel.startswith("flex:"):
        cid = channel.split(":", 1)[1]
        for consumer in consumers or []:
            if isinstance(consumer, dict) and str(consumer.get("id") or "") == cid:
                name = str(consumer.get("name") or cid)
                return f"Zähler {name} (`{_consumer_total_id(consumer)}`)"
        return f"Zähler Verbraucher {cid}"
    return channel


# No house draws or feeds this much; a counter step above it in one window is a rescale
# or a replaced meter (Loxone 923.0 -> 9233.11 kWh), not energy.
COUNTER_MAX_POWER_KW = 250.0


def counter_delta_implausible(delta_kwh: float | None, *, dt_h: float) -> bool:
    """True when ``delta_kwh`` over ``dt_h`` hours means more than ``COUNTER_MAX_POWER_KW``."""
    if delta_kwh is None or dt_h <= 0:
        return False
    return abs(float(delta_kwh)) > COUNTER_MAX_POWER_KW * dt_h


def _channel_jump_implausible(
    start: dict[str, float] | None, end: dict[str, float] | None, *, dt_h: float
) -> bool:
    """Each register on its own: a rescale of import and export must not cancel out."""
    if not isinstance(start, dict) or not isinstance(end, dict):
        return False
    return any(
        counter_delta_implausible(mono_delta_kwh(start.get(key), end.get(key)), dt_h=dt_h)
        for key in ("total", "total_neg")
    )


# A counter whose quarter-hour power differs from the sample mean by more than both
# limits counts something else (production 2026-12-02: Huawei register 32106 is the
# inverter's AC yield, battery discharge included, not PV). Backtest on 14 days of the
# maintainer's house: correct counters stay inside, the wrong PV register is caught.
COUNTER_MISMATCH_MIN_KW = 0.5
COUNTER_MISMATCH_FRACTION = 0.5
# Fewer samples than this (restart in the slot) make the mean too weak to judge a counter.
COUNTER_MISMATCH_MIN_SAMPLES = 10
# Nor does a mean with a longer stretch of the slot without samples, slot edges included
# (three sample intervals). Production 2026-12-11: restarts left the last 5 min of a slot
# without samples while the heat pump started; 0.17 kW mean against a correct 0.92 kW counter.
COUNTER_MISMATCH_MAX_SAMPLE_GAP_SEC = 90
# An import-only grid counter overstates the net grid by the slot's export mean. Up to this
# value the error stays far below the measured counter-vs-mean spread (0.29 kW) and the
# counter still wins; sample noise around 0 kW (-0.01 kW) must not drop it.
IMPORT_ONLY_MAX_EXPORT_KW = 0.05
_warned_mismatch_channels: set[str] = set()


def counter_mean_mismatch(counter_kw: float, mean_kw: float) -> bool:
    """True when counter and sample mean differ by more than 0.5 kW and half the larger."""
    diff = abs(float(counter_kw) - float(mean_kw))
    larger = max(abs(float(counter_kw)), abs(float(mean_kw)))
    return diff > max(COUNTER_MISMATCH_MIN_KW, COUNTER_MISMATCH_FRACTION * larger)


def mean_judges_counter(closed: dict[str, Any]) -> bool:
    """Only a mean of known, sufficient samples that cover the slot judges a counter.

    The sampler sets ``sample_count`` and ``max_sample_gap_sec``; without either the mean is
    no basis to reject a counter.
    """
    count = closed.get("sample_count")
    gap = closed.get("max_sample_gap_sec")
    return (
        isinstance(count, int)
        and count >= COUNTER_MISMATCH_MIN_SAMPLES
        and isinstance(gap, (int, float))
        and gap <= COUNTER_MISMATCH_MAX_SAMPLE_GAP_SEC
    )


def _counter_disagrees(
    out: dict[str, Any],
    channel: str,
    *,
    counter_kw: float,
    mean_kw: Any,
    judge: bool,
) -> bool:
    """Note and warn when the counter does not match the sample mean; True → keep mean."""
    if not judge or not isinstance(mean_kw, (int, float)):
        return False
    if not counter_mean_mismatch(counter_kw, float(mean_kw)):
        return False
    out.setdefault("mismatched_counters", {})[channel] = {
        "counter_kw": round(float(counter_kw), 3),
        "mean_kw": round(float(mean_kw), 3),
    }
    if channel not in _warned_mismatch_channels:
        _warned_mismatch_channels.add(channel)
        logger.warning(
            "Zählerenergie %s: Zähler ergibt %.2f kW, die Leistung im Mittel %.2f kW — "
            "zählt der Zähler etwas anderes (falsches Register, Batterie mitgezählt)? "
            "Slot-Ist bleibt beim Leistungs-Mittelwert, solange beide nicht zusammenpassen.",
            channel,
            counter_kw,
            float(mean_kw),
        )
    return True


def _note_implausible_counter(
    out: dict[str, Any],
    channel: str,
    start: dict[str, float] | None,
    end: dict[str, float] | None,
) -> None:
    out.setdefault("implausible_counters", []).append(channel)
    logger.warning(
        "Zählerenergie %s: Zählerstand springt von %s auf %s kWh in einer Viertelstunde "
        "(mehr als %.0f kW) — Skalierung oder Zähler geändert? Slot-Ist bleibt beim "
        "Leistungs-Mittelwert.",
        channel,
        (start or {}).get("total"),
        (end or {}).get("total"),
        COUNTER_MAX_POWER_KW,
    )


def mono_delta_kwh(start: float | None, end: float | None) -> float | None:
    """Non-negative counter delta; None on missing or reset."""
    if start is None or end is None:
        return None
    try:
        delta = float(end) - float(start)
    except (TypeError, ValueError):
        return None
    if delta < -1e-6:
        return None
    return max(0.0, delta)


def channel_delta_kwh(
    start: dict[str, float] | None,
    end: dict[str, float] | None,
    *,
    bipolar: bool,
) -> float | None:
    """PV: Δtotal. Grid bipolar: Δtotal − Δtotal_neg (EHAL + = import)."""
    if not isinstance(start, dict) or not isinstance(end, dict):
        return None
    d_pos = mono_delta_kwh(start.get("total"), end.get("total"))
    if d_pos is None:
        return None
    if not bipolar:
        return d_pos
    if "total_neg" not in start or "total_neg" not in end:
        return d_pos
    d_neg = mono_delta_kwh(start.get("total_neg"), end.get("total_neg"))
    if d_neg is None:
        return None
    return d_pos - d_neg


def _has_export_register(start: Any, end: Any) -> bool:
    """True when both grid readings carry ``total_neg`` (``channel_delta_kwh`` then nets)."""
    return all(isinstance(read, dict) and "total_neg" in read for read in (start, end))


def _checked_channel_delta(
    out: dict[str, Any],
    channel: str,
    start: dict[str, float] | None,
    end: dict[str, float] | None,
    *,
    bipolar: bool,
    dt_h: float,
) -> float | None:
    """Plant channel ΔkWh; ``None`` when missing, too coarse or implausible (noted in ``out``)."""
    delta = channel_delta_kwh(start, end, bipolar=bipolar)
    if delta is None:
        return None
    if counter_readings_too_coarse(*_channel_readings(start, end)):
        _note_coarse_counter(out, channel)
        return None
    if _channel_jump_implausible(start, end, dt_h=dt_h):
        _note_implausible_counter(out, channel, start, end)
        return None
    return delta


def overlay_counter_on_closed(
    closed: dict[str, Any],
    *,
    open_readings: dict[str, dict[str, float]] | None,
    end_readings: dict[str, dict[str, float]] | None,
    dt_h: float,
    flex_meter_config: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Prefer measured ΔkWh → avg kW for pv/grid and flex Meters; others stay mean.

    A counter too coarse for a quarter hour (``counter_readings_too_coarse``) keeps the
    sample mean; its channel is listed in ``coarse_counters``. So does a counter that
    jumps by more than ``COUNTER_MAX_POWER_KW`` allows (``implausible_counters``), and
    a PV, grid or flex counter whose power does not match the sample mean
    (``mismatched_counters``, with both values). A grid import counter without an
    export counter keeps the grid mean in a slot whose samples show export
    (``grid_export_kw`` above ``IMPORT_ONLY_MAX_EXPORT_KW``).
    """
    out = dict(closed)
    sources: dict[str, Any] = {
        "pv": "mean",
        "grid": "mean",
        "battery": "mean",
        "house": "mean",
        "baseload": "mean",
        "flex": _flex_power_sources(out.get("flex_kw")),
    }
    open_r = open_readings or {}
    end_r = end_readings or {}
    pv_delta = _checked_channel_delta(
        out,
        CHANNEL_PV,
        open_r.get(CHANNEL_PV),
        end_r.get(CHANNEL_PV),
        bipolar=False,
        dt_h=dt_h,
    )
    judge = mean_judges_counter(closed)
    if pv_delta is not None and _counter_disagrees(
        out, CHANNEL_PV, counter_kw=pv_delta / dt_h, mean_kw=closed.get("pv_kw"), judge=judge
    ):
        pv_delta = None
    if pv_delta is not None:
        out["pv_energy_kwh"] = round(pv_delta, 4)
        out["pv_kw"] = round(pv_delta / dt_h, 3)
        sources["pv"] = "counter"
    grid_delta = _checked_channel_delta(
        out,
        CHANNEL_GRID,
        open_r.get(CHANNEL_GRID),
        end_r.get(CHANNEL_GRID),
        bipolar=True,
        dt_h=dt_h,
    )
    # The grid is judged like PV. Field data (maintainer's house, 2748 quarter hours of
    # gapless 30-s samples rebuilt from the Prod push feed, 2026-11-12..12-10): the spread
    # between counter and sample mean stays below 0.29 kW, no slot trips the check
    # (scripts/evaluate_grid_counter_mean.py, docs/dev/signal-thread.md).
    # Without an export register the delta is import only: it is judged against the mean
    # of the positive samples, not the net mean (export would look like a mismatch).
    import_only = not _has_export_register(open_r.get(CHANNEL_GRID), end_r.get(CHANNEL_GRID))
    if grid_delta is not None and _counter_disagrees(
        out,
        CHANNEL_GRID,
        counter_kw=grid_delta / dt_h,
        mean_kw=closed.get("grid_import_kw") if import_only else closed.get("grid_kw"),
        judge=judge,
    ):
        grid_delta = None
    # An import-only counter is the net grid only in a slot without real export; with export the
    # counter would drop it (Chart 1 lost the export), so the grid keeps the net mean.
    if (
        grid_delta is not None
        and import_only
        and float(closed["grid_export_kw"]) > IMPORT_ONLY_MAX_EXPORT_KW
    ):
        grid_delta = None
    if grid_delta is not None:
        out["grid_energy_kwh"] = round(grid_delta, 4)
        out["grid_kw"] = round(grid_delta / dt_h, 3)
        sources["grid"] = "counter"
    out["ist_power_source"] = sources
    _overlay_flex_counters(
        out,
        open_r=open_r,
        end_r=end_r,
        dt_h=dt_h,
        flex_meter_config=flex_meter_config,
    )
    return out


def controls_by_name(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """LoxAPP3 control name → meta (casefold key for lookup)."""
    controls = doc.get("controls") if isinstance(doc.get("controls"), dict) else {}
    out: dict[str, dict[str, Any]] = {}
    for meta in controls.values():
        if not isinstance(meta, dict):
            continue
        name = str(meta.get("name") or "").strip()
        if name:
            out[name.casefold()] = meta
    return out
