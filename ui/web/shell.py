"""Frame of every web page: pages, version, attribution and the notices above the page."""
from __future__ import annotations

import time
from typing import Any

import config
from runtime_store import config_drift, config_write, run_state, sponsoring, version_track
from ui import live_mode, sponsor_button, truth_banner
from ui.doc_links import MANUAL_URL
from ui.fragment_refresh import charts_fragment_interval_sec, status_fragment_interval_sec
from ui.info_sidebar import missing_next_month_tariff_text
from ui.loxone_auth_banner import loxone_auth_notices
from ui.web.server import is_expert

_downgrade: str | None = None
_restored: str | None = None
# Changes with every start: the browser waits for it after a restart.
_BOOT = f"{time.time_ns()}"


def pages() -> list[str]:
    return ["cockpit", *(["monitor"] if is_expert() else []), "devices", "house_config", "service", "backend", "ehal", "backup"]


def _attribution() -> dict[str, Any]:
    """The „Banner der Wahrheit“ of ``ui/truth_banner.py``."""
    report = truth_banner._safe_registry_report()
    suffix = "" if report is None else truth_banner.attribution_registry_suffix(report)
    unofficial = truth_banner.is_unofficial_origin(truth_banner.resolve_build_origin())
    text = truth_banner._unofficial_message() if unofficial else truth_banner._attribution_line()
    return {
        "text": f"{text} {suffix}".strip(),
        "unofficial": unofficial,
        "bound": None if report is None else truth_banner.registry_is_bound(report),
    }


def meta() -> dict[str, Any]:
    start = config.get_ui_start_page()
    return {
        "boot": _BOOT,
        "pages": pages(),
        "start_page": start if start in pages() else "cockpit",
        "status_sec": status_fragment_interval_sec(),
        "charts_sec": charts_fragment_interval_sec(),
        "attribution": _attribution(),
        "sponsor": None if sponsoring.is_opted_out() else {
            "label": sponsor_button.SPONSOR_BUTTON_LABEL,
            "url": sponsoring.SPONSORS_URL,
            "help": sponsor_button.SPONSOR_HELP,
        },
        "links": {
            "Benutzer-Handbuch": MANUAL_URL,
            "Website": truth_banner.SITE_URL,
            "Fehler melden": f"{truth_banner.OFFICIAL_REPO_URL}/issues",
        },
    }


def _drift_text() -> str | None:
    if not config_drift.should_show_config_drift():
        return None
    try:
        items = config_drift.load_config_drift_items()
    except FileNotFoundError:
        return None  # as in app.py: no template to compare with
    return config_drift.format_drift_message(items) if items else None


def _shadow() -> tuple[str, str, str] | None:
    from runtime_store.shadow.mode import is_shadow_mode

    if not is_shadow_mode():
        return None
    from ui.shadow_banner import shadow_notice  # not part of the release image

    return shadow_notice()


def notices() -> list[dict[str, str]]:
    """What ``app.py`` shows above every page, and the plant notices of the Monitor."""
    global _downgrade, _restored
    _downgrade = version_track.consume_downgrade_warning() or _downgrade  # for every window
    _restored = config_write.consume_restore_notice() or _restored
    shadow, state = _shadow(), run_state.load_run_state()
    found: list[tuple[str, str | None]] = [
        *([(shadow[0], f"{shadow[1]}  \n{shadow[2]}")] if shadow else []),
        ("warning", _restored),
        *loxone_auth_notices(),
        ("warning", _downgrade),
        ("warning", live_mode.pv_source_notice_text(state)),
        ("warning", live_mode.ess_limit_echo_notice_text(state)),
        ("warning", missing_next_month_tariff_text()),
        ("warning", _drift_text()),
    ]
    return [{"kind": kind, "text": text} for kind, text in found if text]
