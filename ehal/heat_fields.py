"""EHAL field kinds of the heat pump / heat store, ``heatpump.<Kennung>.<kind>``.
Internal doc ``heat-control-sg-ready``.
"""
from __future__ import annotations

KIND_STORE_TEMP_EQ = "sens_temperature_heat_storage"
KIND_STORE_TEMP_LOW = "sens_temperature_heat_storage_low"

KIND_OPERATING_MODE = "sens_operating_mode"
KIND_SG_READY_STATE = "sens_sg_ready_state"
KIND_HEAT_POWER = "sens_heat_power"
KIND_SOURCE_TEMP = "sens_temperature_source"
KIND_SOLAR_ENERGY = "sens_heat_energy_solar"
KIND_SOLAR_POWER = "sens_heat_power_solar"
KIND_COLLECTOR_TEMP = "sens_temperature_collector"
KIND_STORE_TEMP_TOP = "sens_temperature_heat_storage_top"
KIND_DHW_TEMP = "sens_temperature_dhw"
KIND_ROOM_TEMP = "sens_temperature_room"
KIND_STORE_SETPOINT = "get_temperature_heat_storage_setpoint"
KIND_STORE_TOLERANCE = "get_temperature_heat_storage_tolerance"
KIND_STORE_MAX = "get_temperature_heat_storage_max"
KIND_DHW_MIN = "get_temperature_dhw_min"
KIND_ROOM_SETPOINT = "get_temperature_room_setpoint"

HEAT_STORE_TEMP_KINDS: tuple[str, ...] = (KIND_STORE_TEMP_EQ, KIND_STORE_TEMP_LOW)

HEAT_FEEDBACK_KINDS: tuple[str, ...] = (
    KIND_STORE_TEMP_TOP,
    KIND_STORE_SETPOINT,
    KIND_STORE_TOLERANCE,
    KIND_STORE_MAX,
    KIND_OPERATING_MODE,
    KIND_SG_READY_STATE,
    KIND_HEAT_POWER,
    KIND_SOURCE_TEMP,
    KIND_DHW_TEMP,
    KIND_DHW_MIN,
    KIND_ROOM_TEMP,
    KIND_ROOM_SETPOINT,
    KIND_SOLAR_ENERGY,
    KIND_SOLAR_POWER,
    KIND_COLLECTOR_TEMP,
)

HEAT_STORE_BAND_KINDS: tuple[str, ...] = (KIND_STORE_SETPOINT, KIND_STORE_TOLERANCE)

THERMAL_ANNUAL_READ_KINDS: tuple[str, ...] = HEAT_STORE_TEMP_KINDS + HEAT_FEEDBACK_KINDS

KIND_SET_SG_READY_STATE = "set_sg_ready_state"

# SG-Ready states Earnie sends.
SG_READY_NORMAL = 2
SG_READY_CHARGE = 3
SG_READY_FORCED_CHARGE = 4

# Store charge target, °C; 0 = no target.
KIND_SET_STORE_TARGET = "set_temperature_heat_storage_target"

# Room offset, K, may be negative; 0 = no shift.
KIND_SET_ROOM_OFFSET = "set_temperature_room_offset"

HEAT_SETPOINT_KINDS: tuple[str, ...] = (
    KIND_SET_SG_READY_STATE,
    KIND_SET_STORE_TARGET,
    KIND_SET_ROOM_OFFSET,
)


def sg_ready_state_for_plan(charges: bool, *, forced: bool = False) -> int:
    """SG-Ready state of one slot: 2 without a planned run, else 3, or 4 when ``forced``."""
    if not charges:
        return SG_READY_NORMAL
    return SG_READY_FORCED_CHARGE if forced else SG_READY_CHARGE


# ``sens_operating_mode``: what the controller requests.
OPERATING_MODES: dict[int, str] = {
    0: "off",
    1: "space_heating",
    2: "hot_water",
    3: "defrost",
    4: "locked",
    5: "cooling",
    6: "fault",
}
OPERATING_MODE_HOT_WATER = 2

HEAT_FIELD_LABELS_DE: dict[str, str] = {
    KIND_STORE_TEMP_EQ: "Wärmespeicher T_eq (°C)",
    KIND_STORE_TEMP_LOW: "Wärmespeicher T_low (°C)",
    KIND_STORE_TEMP_TOP: "Wärmespeicher oberster Fühler (°C)",
    KIND_STORE_SETPOINT: "Wärmespeicher Soll der Regelung (°C)",
    KIND_STORE_TOLERANCE: "Wärmespeicher Toleranz der Regelung (K)",
    KIND_STORE_MAX: "Wärmespeicher Maximaltemperatur (°C)",
    KIND_OPERATING_MODE: "Betriebsart (0 aus … 6 Störung)",
    KIND_SG_READY_STATE: "SG-Ready-Zustand der Regelung (1–4)",
    KIND_HEAT_POWER: "Wärmeleistung (W)",
    KIND_SOURCE_TEMP: "Quellentemperatur (°C)",
    KIND_DHW_TEMP: "Warmwasserspeicher Temperatur (°C)",
    KIND_DHW_MIN: "Warmwasser Komfort-Minimum (°C)",
    KIND_ROOM_TEMP: "Raumtemperatur (°C)",
    KIND_ROOM_SETPOINT: "Raum-Solltemperatur (°C)",
    KIND_SOLAR_ENERGY: "Solarthermie Wärmemengenzähler (kWh)",
    KIND_SOLAR_POWER: "Solarthermie Wärmeleistung (W)",
    KIND_COLLECTOR_TEMP: "Kollektortemperatur (°C)",
}
