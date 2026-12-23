"""Warn when a battery's live power limit is Earnie's own setpoint read back.

With ``limits_from_live`` the plan takes ``get_ess_max_charge_power`` /
``get_ess_max_discharge_power`` as the device's limits. If the smarthome feeds them from the
register (or Merker) that ``set_ess_*_power_limit`` writes, Earnie plans one cycle later with
its own setpoint as the device maximum: a discharge limit of 0 for a hold then blocks the
battery. Detection: over ``MIN_MATCHES`` cycles in a row the read limit equals the limit
written the cycle before, and it followed at least one change. A static limit never changes,
and a derating by the device is read before Earnie writes it. It only warns, the plan stays.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import config
from integrations.loxone_ess_setpoints import ess_c1_kind_values

# The cycle's log lines keep the daemon's logger name (dump workflow, caplog tests).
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
    """One direction of the primary battery over the cycles of this process."""

    written: float | None = None
    read: float | None = None
    matches: int = 0
    followed_change: bool = False
    active: bool = False

    def note(self, read: float | None, written: float | None) -> bool:
        """This cycle's read limit and the limit written after it (kW); True while it is an echo."""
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
    """Limits this cycle sent for the primary battery, the same values on every backend."""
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
