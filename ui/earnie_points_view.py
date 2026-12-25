"""Read-only Earnie-Points of the live plant (Optimierer-Dienst)."""
from __future__ import annotations

import logging

from ui.frontend import st

from runtime_store.usage_points import compute_live_points

logger = logging.getLogger(__name__)

# Maintainer decision 2026-11-13: private, non-commercial self-hosting is free up to this total.
# Communicated only; nothing is checked or limited (LICENSE.md unchanged).
FREE_SELF_HOST_POINTS = 15

PART_LABELS = (
    ("pv", "PV-Felder"),
    ("storage", "Speicher"),
    ("wallbox", "Wallboxen"),
    ("heat", "Wärmepumpe / Klimaanlage"),
    ("heating_rod", "Heizstab"),
    ("other", "Weitere flexible Großverbraucher"),
)


POINTS_CAPTION = (
    "Grobe Größenkennzahl des **Ist-Szenarios** (PV, Speicher, Wallboxen, "
    "Wärmepumpen / Klimaanlagen, Heizstab, flexible Großverbraucher). Nur die Gesamtsumme "
    "kann Teil der Nutzungsstatistik sein. Regel: Betriebs-Doku, Abschnitt "
    "Nutzungsstatistik. Für private, nicht gewerbliche Selbst-Hoster ist Earnie bis "
    f"**{FREE_SELF_HOST_POINTS} Earnie-Points** kostenfrei."
)


def points_or_error() -> tuple[dict[str, int] | None, str | None]:
    try:
        return compute_live_points(), None
    except Exception as exc:  # noqa: BLE001 — UI shows the reason instead of a number
        logger.warning("earnie_points_view: Earnie-Points nicht berechenbar: %s", exc)
        return None, f"Earnie-Points nicht berechenbar: {exc}"


def breakdown_rows(result: dict[str, int]) -> list[dict[str, object]]:
    return [{"Bereich": label, "Punkte": int(result[key])} for key, label in PART_LABELS]


def render_earnie_points() -> None:
    """Subheader, total and breakdown; a calculation error is shown, never hidden."""
    st.subheader("Earnie-Points dieser Anlage")
    st.caption(POINTS_CAPTION)
    result, error = points_or_error()
    if result is None:
        st.warning(error)
        return
    st.metric("Earnie-Points gesamt", int(result["total"]))
    st.table(breakdown_rows(result))
