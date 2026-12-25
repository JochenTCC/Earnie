"""Solver speed of this device and plans that ran into the time limit (page Optimierer-Dienst)."""
from __future__ import annotations

from datetime import datetime, timedelta

from ui.frontend import st

from optimizer import solver_index
from runtime_store import cycle_duration_stats
from ui.number_format import format_decimal

# Above this share of the cycles of a day the model or the device needs attention.
LIMIT_SHARE_WARN = 0.05


def performance_lines(now: datetime) -> tuple[list[str], str | None]:
    """``(info lines, warning)``; raises ``OSError`` when the statistics cannot be read."""
    measured = solver_index.load(cycle_duration_stats.platform_info()["id"])
    if measured is None:
        speed = "noch nicht gemessen (läuft nach einem der nächsten Optimierungsläufe)"
    else:
        prefix = "mindestens " if measured.lower_bound else ""
        speed = (
            f"{prefix}{format_decimal(measured.index, 1)} (1,0 = Referenz-PC, größer = langsamer)"
        )
    summary = cycle_duration_stats.milp_limit_summary(
        cycle_duration_stats.load_records(), now=now, window=timedelta(hours=24)
    )
    hits, cycles = summary["limit_hit"], summary["cycles"]
    lines = [f"**Solver-Index:** {speed}"]
    if cycles:
        lines.append(f"**Pläne an der Zeitgrenze (24 h):** {hits} von {cycles}")
    warning = None
    if cycles and hits / cycles > LIMIT_SHARE_WARN:
        warning = (
            f"{hits} von {cycles} Plänen der letzten 24 Stunden hat die Zeitgrenze beendet. "
            "Dieses Gerät ist für die Anlage knapp bemessen; Pläne können schlechter ausfallen."
        )
    return lines, warning


def render_solver_performance() -> None:
    st.subheader("Rechenleistung")
    try:
        lines, warning = performance_lines(datetime.now())
    except (OSError, ValueError) as exc:
        st.warning(f"Laufstatistik nicht lesbar: {exc}")
        return
    st.markdown("  \n".join(lines))
    if warning:
        st.warning(warning)
