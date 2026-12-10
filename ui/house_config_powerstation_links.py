"""Powerstation <-> consumer attachment sync (split from ``house_config_battery_io``).

Shared document helpers (``_load_components_document`` ...) are resolved through
``ui.house_config_entities_io`` at call time so patches on that module stay effective.
Names stay importable from ``ui.house_config_battery_io`` / ``ui.house_config_entities_io``.
"""
from __future__ import annotations


def _ent():
    from ui import house_config_entities_io

    return house_config_entities_io


def _attached_ids_from_battery(item: dict) -> list[str]:
    ids = [
        str(cid).strip()
        for cid in (item.get("attached_consumer_ids") or [])
        if str(cid or "").strip()
    ]
    if ids:
        return ids
    singular = str(item.get("attached_consumer_id") or "").strip()
    return [singular] if singular else []


def _is_powerstation_entry(item: object) -> bool:
    return (
        isinstance(item, dict)
        and str(item.get("type") or "house").strip().lower() == "powerstation"
    )


def _replace_attached_ids(item: dict, new_ids: list[str]) -> bool:
    """Write ``new_ids`` as the attached lists of ``item``; return True if they changed."""
    if _attached_ids_from_battery(item) == new_ids:
        return False
    item["attached_consumer_ids"] = new_ids
    item["attached_consumer_id"] = new_ids[0] if new_ids else ""
    return True


def _save_batteries_if_changed(data: dict, batteries: list, changed: bool) -> None:
    if changed:
        data["batteries"] = batteries
        _ent()._save_components_document(data)


def _reserve_link_ids(item: dict, links: dict, *, backing_physical: str) -> list[str]:
    """Attached ids of one powerstation from the consumers' reserve links."""
    bid = str(item.get("id") or "").strip()
    # Authoritative from consumers: missing key → clear attached list.
    new_ids = list(links.get(bid, []))
    backing = str(item.get("backing") or "virtual").strip().lower()
    if backing == backing_physical and len(new_ids) > 1:
        new_ids = new_ids[:1]
    return new_ids


def sync_powerstation_attached_from_consumers(consumers: list[dict]) -> None:
    """Write attached_consumer_ids on powerstations linked via reserve mode."""
    from house_config.powerstation import (
        BACKING_PHYSICAL,
        reserve_links_from_consumers,
    )

    links = reserve_links_from_consumers(consumers)
    data = _ent()._load_components_document()
    batteries = list(data.get("batteries") or [])
    changed = False
    for item in batteries:
        if not _is_powerstation_entry(item):
            continue
        new_ids = _reserve_link_ids(item, links, backing_physical=BACKING_PHYSICAL)
        changed = _replace_attached_ids(item, new_ids) or changed
    _save_batteries_if_changed(data, batteries, changed)


def _strip_attached_from_other_powerstations(
    powerstation_id: str, claimed: set[str]
) -> None:
    """Remove claimed consumer ids from sibling powerstation attached lists."""
    if not claimed:
        return
    data = _ent()._load_components_document()
    batteries = list(data.get("batteries") or [])
    changed = False
    for item in batteries:
        if not _is_powerstation_entry(item):
            continue
        if str(item.get("id") or "").strip() == powerstation_id:
            continue
        new_ids = [cid for cid in _attached_ids_from_battery(item) if cid not in claimed]
        changed = _replace_attached_ids(item, new_ids) or changed
    _save_batteries_if_changed(data, batteries, changed)


NO_LIVE_PROFILE_FOR_POWERSTATION = (
    "Angeschlossene Verbraucher der Powerstation nicht übernommen: Es gibt kein "
    "Live-Szenario mit gültigem Hausprofil. Die Zuordnung gilt für das Hausprofil des "
    "Live-Szenarios — zuerst das Live-Szenario mit einem Hausprofil anlegen."
)


def _profiles_of(doc: dict) -> list[dict]:
    raw_profiles = doc.get("profiles") or {}
    if isinstance(raw_profiles, dict):
        return [p for p in raw_profiles.values() if isinstance(p, dict)]
    if isinstance(raw_profiles, list):
        return [p for p in raw_profiles if isinstance(p, dict)]
    return []


def live_profile_id_for_powerstation_links() -> str:
    """Live house profile id; ``ValueError`` (German) when none resolves."""
    from ui import house_config_io as _io

    live_id = _ent().resolve_live_profile_id(_io.load_house_profiles())
    if not live_id:
        raise ValueError(NO_LIVE_PROFILE_FOR_POWERSTATION)
    return live_id


def _rename_other_profile_link(
    consumer: dict, rec: dict, current_ps: str, *, ps_id: str, previous: str
) -> bool:
    """Non-live profile: move a link to the old powerstation id to the new one."""
    if previous and previous != ps_id and current_ps == previous:
        rec["powerstation_id"] = ps_id
        consumer["appliance_recommendation"] = rec
        return True
    return False


def _apply_live_profile_link(
    consumer: dict,
    rec: dict,
    current_ps: str,
    cid: str,
    *,
    ps_id: str,
    previous: str,
    wanted: set[str],
) -> bool:
    """Live profile: reserve mode for wanted consumers, advice for dropped ones."""
    from house_config.powerstation import MODE_ADVICE, MODE_RESERVE

    if cid in wanted:
        if (
            str(rec.get("mode") or "").strip().lower() == MODE_RESERVE
            and current_ps == ps_id
        ):
            return False
        rec["mode"] = MODE_RESERVE
        rec["powerstation_id"] = ps_id
        consumer["appliance_recommendation"] = rec
        return True
    if current_ps in {ps_id, previous} - {""}:
        rec["mode"] = MODE_ADVICE
        rec.pop("powerstation_id", None)
        consumer["appliance_recommendation"] = rec
        return True
    return False


def _sync_consumer_powerstation_link(
    consumer: object,
    *,
    is_live: bool,
    ps_id: str,
    previous: str,
    wanted: set[str],
) -> bool:
    """Update one consumer's reserve link; return True if it changed."""
    if not isinstance(consumer, dict):
        return False
    cid = str(consumer.get("id") or "").strip()
    if not cid:
        return False
    rec_raw = consumer.get("appliance_recommendation")
    rec = dict(rec_raw) if isinstance(rec_raw, dict) else {}
    current_ps = str(rec.get("powerstation_id") or "").strip()
    if not is_live:
        return _rename_other_profile_link(
            consumer, rec, current_ps, ps_id=ps_id, previous=previous
        )
    return _apply_live_profile_link(
        consumer, rec, current_ps, cid, ps_id=ps_id, previous=previous, wanted=wanted
    )


def sync_consumers_from_powerstation_attached(
    powerstation_id: str,
    attached_ids: list[str],
    *,
    old_id: str = "",
    links_changed: bool = True,
) -> None:
    """Battery-form authoritative: push the attached list into the live profile's consumers.

    The links belong to the live house profile (the runtime reads them against its
    consumers); other profiles keep their own reserve links. On a rename
    (``old_id``) their links to the old id move to the new one. A link change
    (``links_changed``) needs the live profile (``ValueError`` otherwise); a pure
    rename works without one.
    """
    from ui import house_config_io as _io

    ps_id = str(powerstation_id or "").strip()
    if not ps_id:
        return
    previous = str(old_id or "").strip()
    wanted = {str(cid).strip() for cid in attached_ids if str(cid or "").strip()}
    doc = _io.load_house_profiles()
    live_id = _ent().resolve_live_profile_id(doc)
    if not live_id and links_changed:
        raise ValueError(NO_LIVE_PROFILE_FOR_POWERSTATION)
    # No live profile on a pure rename: only the other-profile rewrite below applies.
    changed = False
    for profile in _profiles_of(doc):
        is_live = str(profile.get("id") or "").strip() == live_id
        for consumer in profile.get("consumers") or []:
            if _sync_consumer_powerstation_link(
                consumer,
                is_live=is_live,
                ps_id=ps_id,
                previous=previous,
                wanted=wanted,
            ):
                changed = True
    if changed:
        _io.save_house_profiles(doc)
    _strip_attached_from_other_powerstations(ps_id, wanted)
