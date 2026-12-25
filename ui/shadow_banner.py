"""Shadow Mode UI banner and helpers (2.7.f S3)."""
from __future__ import annotations

from datetime import datetime, timezone

from runtime_store.shadow.cycle import feed_health
from runtime_store.shadow.mode import is_shadow_config_readonly, is_shadow_mode
from runtime_store.shadow.writes import read_shadow_writes
from ui.frontend import st
from version import __version__


def shadow_notice() -> tuple[str, str, str] | None:
    """(kind, text, versions) while Shadow Mode is active."""
    if not is_shadow_mode():
        return None
    health = feed_health()
    age = health.get("heartbeat_age_sec")
    age_txt = f"{int(age)} s" if isinstance(age, (int, float)) else "?"
    hb = health.get("heartbeat_ts") or "?"
    stand = hb
    if isinstance(hb, str) and hb.endswith("Z"):
        try:
            dt = datetime.fromisoformat(hb.replace("Z", "+00:00"))
            stand = dt.astimezone().strftime("%H:%M:%S")
        except ValueError:
            stand = hb
    if is_shadow_config_readonly():
        cfg_note = "Konfiguration schreibgeschützt (Prod-Config)"
    else:
        cfg_note = "lokale Config schreibbar"
    msg = (
        f"**Shadow-Modus** — Eingänge aus Prod-Feed "
        f"(Stand {stand}, Alter {age_txt}), keine Backend-Schreibzugriffe, "
        f"{cfg_note}"
    )
    versions = f"Shadow v{__version__} · Prod v{health.get('prod_version') or '?'}"
    if health.get("stale"):
        return "warning", msg + " — **Prod-Feed veraltet**", versions
    return "info", msg, versions


def render_shadow_banner() -> None:
    """Persistent banner on every page while Shadow Mode is active."""
    notice = shadow_notice()
    if notice is None:
        return
    kind, text, versions = notice
    (st.warning if kind == "warning" else st.info)(text)
    st.caption(versions)


WOULD_WRITE_TITLE = "Shadow — would write"
WOULD_WRITE_NONE = "Noch keine blockierten Schreibvorgänge in dieser Runtime."


def would_write_rows(*, limit: int = 50) -> list[dict[str, str]]:
    """Recent shadow_writes.jsonl rows (would-write log), newest first."""
    return [
        {
            "Zeit": r.get("ts", ""),
            "cycle_seq": r.get("cycle_seq", ""),
            "Backend": r.get("backend", ""),
            "Ziel": r.get("target", ""),
            "Wert": str(r.get("value", "")),
            "Quelle": r.get("source", ""),
        }
        for r in reversed(read_shadow_writes(limit=limit))
    ]


def render_shadow_would_write_table() -> None:
    if not is_shadow_mode():
        return
    st.subheader(WOULD_WRITE_TITLE)
    rows = would_write_rows()
    if not rows:
        st.caption(WOULD_WRITE_NONE)
        return
    st.dataframe(rows, hide_index=True, width="stretch")


def render_shadow_feed_connection_note() -> None:
    """Replace live backend probes with feed status on Smarthome page."""
    if not is_shadow_mode():
        return
    health = feed_health()
    st.info("Shadow — Feed (kein Backend-Probe)")
    st.caption(
        f"cycle_seq={health.get('cycle_seq')} · "
        f"heartbeat_age={health.get('heartbeat_age_sec')} · "
        f"backend={health.get('ehal_backend') or '?'}"
    )
