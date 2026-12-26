"""Warns when a battery's live power limit is Earnie's own setpoint read back."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import config
from integrations.loxone_ess_setpoints import ess_c1_kind_values

logger = logging.getLogger("main")

MIN_MATCHES = 4
_TOLERANCE_KW = 0.02

DIRECTION_CHARGE = "charge"
DIRECTION_DISCHARGE = "discharge"
_KINDS = {
    DIRECTION_CHARGE: ("get_ess_max_charge_power", "set_ess_charge_power_limit"),
    DIRECTION_DISCHARGE: ("get_ess_max_discharge_power", "set_ess_discharge_power_limit"),
}


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= _TOLERANCE_KW


@dataclass
class _Track:
    written: float | None = None
    read: float | None = None
    matches: int = 0
    followed_change: bool = False
    active: bool = False

    def note(self, read: float | None, written: float | None) -> bool:
        if read is None or self.written is None or not _same(read, self.written):
            self.matches, self.followed_change, self.active = 0, False, False
        else:
            changed = self.matches > 0 and self.read is not None and not _same(read, self.read)
            self.followed_change = self.followed_change or changed
            self.matches += 1
            self.active = self.followed_change and self.matches >= MIN_MATCHES
        self.read, self.written = read, written
        return self.active


class EssLimitEchoDetector:
    def __init__(self) -> None:
        self._tracks = {direction: _Track() for direction in _KINDS}

    def note_cycle(
        self, read_kw: dict[str, float | None], written_kw: dict[str, float | None]
    ) -> list[str]:
        """Directions whose read limit is Earnie's own setpoint; a new finding is logged once."""
        found = []
        for direction, track in self._tracks.items():
            was_active = track.active
            if not track.note(read_kw.get(direction), written_kw.get(direction)):
                continue
            found.append(direction)
            if not was_active:
                get_kind, set_kind = _KINDS[direction]
                logger.warning(
                    "Batteriegrenze %s folgt seit %d Zyklen dem von Earnie geschriebenen %s: "
                    "Earnie liest wohl seinen eigenen Sollwert zurück. Der Lesewert muss die "
                    "feste Gerätegrenze sein (oder limits_from_live abschalten).",
                    get_kind,
                    track.matches,
                    set_kind,
                )
        return found


_detector = EssLimitEchoDetector()


def reset_for_tests() -> None:
    global _detector
    _detector = EssLimitEchoDetector()


def _read_limits_kw(battery: dict, telemetry: dict | None) -> dict[str, float | None]:
    from settings.ess_limits_resolve import live_power_limits_kw

    charge, discharge = live_power_limits_kw(battery, telemetry=telemetry)
    return {DIRECTION_CHARGE: charge, DIRECTION_DISCHARGE: discharge}


def _written_limits_kw(control, battery: dict, telemetry: dict | None) -> dict[str, float | None]:
    from settings.ess_limits_resolve import apply_effective_ess_limits

    values = dict(
        ess_c1_kind_values(
            control.mode,
            control.target_power,
            control.target_soc,
            apply_effective_ess_limits(battery, telemetry=telemetry),
            automatik_discharge_cap_kw=control.automatik_discharge_cap,
        )
    )
    return {direction: values.get(set_kind) for direction, (_get, set_kind) in _KINDS.items()}


def note_cycle(control, telemetry: dict | None, *, setpoints_sent: bool) -> list[str]:
    """Feed one live cycle; directions to warn about (``ess_limit_echo`` of the run state)."""
    battery = config.get_battery_params()
    if not battery or not battery.get("limits_from_live"):
        return _detector.note_cycle({}, {})
    written = _written_limits_kw(control, battery, telemetry) if setpoints_sent else {}
    return _detector.note_cycle(_read_limits_kw(battery, telemetry), written)
