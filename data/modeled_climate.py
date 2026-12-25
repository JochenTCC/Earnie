"""Open-Meteo-Klimakontext für modellierte Verbraucher und Backtesting-PV."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

import config
from data.heating_need import (
    daily_electric_kwh,
    daily_fuel_kwh,
    daily_heat_kwh,
    heating_params_from_thermal,
    hourly_heat_pump_cop,
    thermal_daily_pwm_hourly_profile,
)
from data.heating_need_pwm import weekly_flat_hourly_profile_from_daily
from data.open_meteo_solar_archive import (
    DEFAULT_PV_DC_LOSS_FRACTION,
    OpenMeteoClimateBundle,
    TiltedSurface,
    build_open_meteo_climate_bundle,
    build_open_meteo_climate_bundle_for_year,
    last_full_archive_year,
    validate_dc_loss_fraction,
)
from data.solar_horizon import HorizonProfile, horizon_from_profile
from runtime_store.env_vars import climate_year_is_settled

logger = logging.getLogger(__name__)


def collector_surface_from_thermal(thermal: dict, profile: dict) -> TiltedSurface:
    tilt = float(
        thermal.get(
            "solar_thermal_tilt_deg",
            profile.get("default_pv_tilt", 18.0),
        )
    )
    azimuth = float(
        thermal.get(
            "solar_thermal_azimuth_deg",
            profile.get("default_pv_azimuth", 0.0),
        )
    )
    return TiltedSurface(tilt_deg=tilt, azimuth_deg=azimuth)


def pv_surface_from_profile(
    profile: dict | None,
    *,
    pv_tilt: float | None = None,
    pv_azimuth: float | None = None,
) -> TiltedSurface:
    if pv_tilt is None:
        if profile:
            pv_tilt = float(profile.get("default_pv_tilt", 18.0))
        else:
            pv_tilt = float(config.get("PV_TILT", cast=float))
    if pv_azimuth is None:
        if profile:
            pv_azimuth = float(profile.get("default_pv_azimuth", 0.0))
        else:
            pv_azimuth = float(config.get("PV_AZIMUTH", cast=float))
    return TiltedSurface(tilt_deg=float(pv_tilt), azimuth_deg=float(pv_azimuth))


def _surface_key(surface: TiltedSurface) -> tuple[float, float]:
    return (round(surface.tilt_deg, 3), round(surface.azimuth_deg, 3))


def _append_unseen_surface(
    surfaces: list[TiltedSurface],
    seen: set[tuple[float, float]],
    surface: TiltedSurface,
) -> None:
    key = _surface_key(surface)
    if key not in seen:
        seen.add(key)
        surfaces.append(surface)


def _collector_surface_or_none(consumer: dict, profile: dict) -> TiltedSurface | None:
    """Collector surface of a thermal consumer; ``None`` without solar thermal area."""
    thermal = consumer.get("thermal") or consumer
    area_m2 = float(thermal.get("solar_thermal_area_m2", 0.0) or 0.0)
    if area_m2 <= 0.0:
        return None
    return collector_surface_from_thermal(thermal, profile)


def _surfaces_for_profile(
    profile: dict | None,
    pv_surfaces: list[TiltedSurface],
) -> list[TiltedSurface]:
    surfaces = list(pv_surfaces)
    seen = {_surface_key(surface) for surface in surfaces}
    if not profile:
        return surfaces
    for consumer in profile.get("consumers", []):
        if consumer.get("type") != "thermal_annual":
            continue
        surface = _collector_surface_or_none(consumer, profile)
        if surface is not None:
            _append_unseen_surface(surfaces, seen, surface)
    from optimizer.house_gains import window_surfaces_for_thermal

    for consumer in profile.get("consumers", []):
        if consumer.get("type") != "thermal_annual":
            continue
        for surface in window_surfaces_for_thermal(consumer.get("thermal") or consumer):
            _append_unseen_surface(surfaces, seen, surface)
    return surfaces


@dataclass(frozen=True)
class ModeledPvSystem:
    """One PV array (surface + kWp) for modeled production."""

    id: str
    label: str
    surface: TiltedSurface
    kwp: float
    # DC losses besides temperature (SUSI P3b); components carry it as ``dc_loss_fraction``.
    dc_loss_fraction: float


def _planning_pv_field(item: dict, pv_id: str, key: str) -> float:
    value = item.get(key)
    if value is None or value == "":
        raise ValueError(
            f"PV-Anlage '{pv_id}': Feld '{key}' fehlt in _planning_pv_systems "
            "(Komponente der PV-Anlage prüfen)."
        )
    return float(value)


def _planning_system_from_item(index: int, item: object) -> ModeledPvSystem:
    if not isinstance(item, dict):
        raise ValueError(
            f"PV-Anlage Nr. {index + 1} in _planning_pv_systems ist kein Objekt "
            f"({item!r})."
        )
    pv_id = str(item.get("id") or f"pv_{index}").strip() or f"pv_{index}"
    label = str(item.get("label") or pv_id).strip() or pv_id
    return ModeledPvSystem(
        id=pv_id,
        label=label,
        surface=TiltedSurface(
            tilt_deg=_planning_pv_field(item, pv_id, "pv_tilt"),
            azimuth_deg=_planning_pv_field(item, pv_id, "pv_azimuth"),
        ),
        kwp=_planning_pv_field(item, pv_id, "pv_kwp"),
        dc_loss_fraction=validate_dc_loss_fraction(
            item.get("dc_loss_fraction"), where=f"PV-Anlage '{pv_id}'"
        ),
    )


def _legacy_planning_systems(scenario_params: dict) -> list[ModeledPvSystem]:
    """One system from the scalar ``pv_kwp`` / ``pv_tilt`` / ``pv_azimuth`` keys.

    Without a PV component there is no ``dc_loss_fraction``: the system takes the documented
    default :data:`DEFAULT_PV_DC_LOSS_FRACTION`.
    """
    profile = scenario_params.get("_house_profile")
    if not isinstance(profile, dict):
        profile = None
    kwp = float(scenario_params.get("pv_kwp", 0.0) or 0.0)
    surface = pv_surface_from_profile(
        profile,
        pv_tilt=(
            float(scenario_params["pv_tilt"])
            if "pv_tilt" in scenario_params
            else None
        ),
        pv_azimuth=(
            float(scenario_params["pv_azimuth"])
            if "pv_azimuth" in scenario_params
            else None
        ),
    )
    if kwp <= 0.0:
        return []
    return [
        ModeledPvSystem(
            id="pv",
            label="PV",
            surface=surface,
            kwp=kwp,
            dc_loss_fraction=DEFAULT_PV_DC_LOSS_FRACTION,
        )
    ]


def _planning_systems_from_scenario(scenario_params: dict) -> list[ModeledPvSystem]:
    planning = scenario_params.get("_planning_pv_systems")
    if isinstance(planning, list) and planning:
        systems = [
            _planning_system_from_item(index, item) for index, item in enumerate(planning)
        ]
        if systems:
            return systems
    return _legacy_planning_systems(scenario_params)


def _single_system(
    *,
    profile: dict | None,
    kwp: float,
    pv_tilt: float | None = None,
    pv_azimuth: float | None = None,
    dc_loss_fraction: float,
    system_id: str = "pv",
    label: str = "PV",
) -> list[ModeledPvSystem]:
    if float(kwp) <= 0.0:
        return []
    return [
        ModeledPvSystem(
            id=system_id,
            label=label,
            surface=pv_surface_from_profile(
                profile,
                pv_tilt=pv_tilt,
                pv_azimuth=pv_azimuth,
            ),
            kwp=float(kwp),
            dc_loss_fraction=validate_dc_loss_fraction(
                dc_loss_fraction, where=f"PV-Anlage '{system_id}'"
            ),
        )
    ]


def planning_dc_loss_fraction(planning_pv_systems: list[dict]) -> float:
    """kWp-weighted ``dc_loss_fraction`` of resolved PV systems, for paths that model the plant
    as one surface; :data:`DEFAULT_PV_DC_LOSS_FRACTION` when there is no PV component."""
    total_kwp = 0.0
    weighted = 0.0
    for index, item in enumerate(planning_pv_systems or []):
        pv_id = str(item.get("id") or f"pv_{index}")
        kwp = float(item.get("pv_kwp") or 0.0)
        loss = validate_dc_loss_fraction(item.get("dc_loss_fraction"), where=f"PV-Anlage '{pv_id}'")
        total_kwp += kwp
        weighted += kwp * loss
    if total_kwp <= 0.0:
        return DEFAULT_PV_DC_LOSS_FRACTION
    return weighted / total_kwp


def _hours_in_year(year: int) -> int:
    return (date(year + 1, 1, 1) - date(year, 1, 1)).days * 24


def _slot_hour_index_in_year(slot_dt: datetime) -> int:
    """Wall-clock hours since 1 January of the slot's year (8784 positions in a leap year)."""
    year_start = datetime(slot_dt.year, 1, 1)
    naive = slot_dt.replace(tzinfo=None) if slot_dt.tzinfo else slot_dt
    return int((naive - year_start).total_seconds() // 3600)


def _profile_kw_at(profile: list[float], index: int, *, what: str, year: int) -> float:
    if not 0 <= index < len(profile):
        raise ValueError(
            f"{what}: Jahresprofil {year} hat {len(profile)} Stunden, Stunde {index} fehlt "
            "(Archiv deckt den Slot nicht ab)."
        )
    return float(profile[index])


def _reference_year_slot(slot_dt: datetime, reference_year: int) -> datetime:
    """Same calendar day and hour in ``reference_year``; 29 February becomes 28 February."""
    try:
        return slot_dt.replace(year=reference_year)
    except ValueError:
        return slot_dt.replace(year=reference_year, day=28)


def _last_full_archive_year(archive_end: date) -> int:
    """Last calendar year the Open-Meteo archive covers completely, with settled values."""
    from runtime_store.planning_clock import planning_now

    year = archive_end.year if archive_end >= date(archive_end.year, 12, 31) else archive_end.year - 1
    today = planning_now().date()
    just_ended = today.year == year + 1 and not climate_year_is_settled(year, today)
    return year - 1 if just_ended else year


@dataclass
class ModeledClimateContext:
    """Gemeinsame Open-Meteo-Quelle für PV und Solar-Kollektor."""

    lat: float
    lon: float
    timezone: str
    pv_systems: list[ModeledPvSystem] = field(default_factory=list)
    house_profile: dict | None = None
    _range_bundles: dict[tuple[date, date], OpenMeteoClimateBundle] = field(
        default_factory=dict,
        repr=False,
    )
    _year_bundles: dict[int, OpenMeteoClimateBundle] = field(
        default_factory=dict,
        repr=False,
    )
    # (consumer_id, heating_system_id, year): scenarios may swap the heating system.
    _thermal_year_profiles: dict[tuple[str, str, int], list[float]] = field(
        default_factory=dict,
        repr=False,
    )
    # Same key: the heat pump's COP per hour of the year model (SUSI P7); None = no hour COP.
    _thermal_year_cops: dict[tuple[str, str, int], list[float] | None] = field(
        default_factory=dict,
        repr=False,
    )
    _thermal_rc_year_profiles: dict[tuple[str, int], list[float]] = field(
        default_factory=dict,
        repr=False,
    )
    # (consumer_id, heating_system_id, heating switch, cooling block, year).
    _cooling_year_profiles: dict[tuple, list[float]] = field(
        default_factory=dict,
        repr=False,
    )
    _reference_year_logged: set = field(default_factory=set, repr=False)

    @property
    def pv_kwp(self) -> float:
        return sum(float(system.kwp) for system in self.pv_systems)

    @property
    def pv_surface(self) -> TiltedSurface:
        if self.pv_systems:
            return self.pv_systems[0].surface
        return pv_surface_from_profile(self.house_profile)

    def _pv_surfaces(self) -> list[TiltedSurface]:
        return [system.surface for system in self.pv_systems]

    @property
    def horizon(self) -> HorizonProfile | None:
        """Horizon of the house profile (SUSI P3a); None without one."""
        return horizon_from_profile(self.house_profile)

    @classmethod
    def for_house_profile(
        cls,
        profile: dict,
        *,
        kwp: float,
        dc_loss_fraction: float = DEFAULT_PV_DC_LOSS_FRACTION,
    ) -> ModeledClimateContext:
        """One PV surface of ``kwp`` on the profile's roof; ``dc_loss_fraction`` as the PV
        systems' :func:`planning_dc_loss_fraction` (the default when there is no component)."""
        lat = float(profile["latitude"])
        lon = float(profile["longitude"])
        timezone = str(profile.get("timezone_name") or config.get_planning_timezone())
        return cls(
            lat=lat,
            lon=lon,
            timezone=timezone,
            pv_systems=_single_system(
                profile=profile, kwp=kwp, dc_loss_fraction=dc_loss_fraction
            ),
            house_profile=profile,
        )

    @classmethod
    def from_config(cls, *, kwp: float | None = None) -> ModeledClimateContext:
        lat = float(config.get("LATITUDE", cast=float))
        lon = float(config.get("LONGITUDE", cast=float))
        timezone = str(config.get_planning_timezone())
        resolved_kwp = float(kwp if kwp is not None else config.get("PV_KWP", cast=float))
        return cls(
            lat=lat,
            lon=lon,
            timezone=timezone,
            pv_systems=_single_system(
                profile=None,
                kwp=resolved_kwp,
                dc_loss_fraction=planning_dc_loss_fraction(config.get_planning_pv_systems()),
            ),
            house_profile=None,
        )

    @classmethod
    def from_scenario(cls, scenario_params: dict) -> ModeledClimateContext:
        profile = scenario_params.get("_house_profile")
        if not isinstance(profile, dict):
            profile = None
        systems = _planning_systems_from_scenario(scenario_params)
        if profile is not None:
            lat = float(profile["latitude"])
            lon = float(profile["longitude"])
            timezone = str(profile.get("timezone_name") or config.get_planning_timezone())
        else:
            lat = float(config.get("LATITUDE", cast=float))
            lon = float(config.get("LONGITUDE", cast=float))
            timezone = str(config.get_planning_timezone())
        ctx = cls(
            lat=lat,
            lon=lon,
            timezone=timezone,
            pv_systems=systems,
            house_profile=profile,
        )
        if "latitude" in scenario_params:
            ctx.lat = float(scenario_params["latitude"])
        if "longitude" in scenario_params:
            ctx.lon = float(scenario_params["longitude"])
        if scenario_params.get("timezone_name"):
            ctx.timezone = str(scenario_params["timezone_name"])
        return ctx

    def _bundle_for_calendar_year(self, year: int) -> OpenMeteoClimateBundle:
        if year not in self._year_bundles:
            self._year_bundles[year] = build_open_meteo_climate_bundle_for_year(
                year,
                lat=self.lat,
                lon=self.lon,
                timezone=self.timezone,
                surfaces=_surfaces_for_profile(self.house_profile, self._pv_surfaces()),
                horizon=self.horizon,
            )
        return self._year_bundles[year]

    def bundle_for_range(self, start: date, end: date) -> OpenMeteoClimateBundle:
        key = (start, end)
        if key not in self._range_bundles:
            self._range_bundles[key] = build_open_meteo_climate_bundle(
                start,
                end,
                lat=self.lat,
                lon=self.lon,
                timezone=self.timezone,
                surfaces=_surfaces_for_profile(self.house_profile, self._pv_surfaces()),
                horizon=self.horizon,
            )
        return self._range_bundles[key]

    def _archive_slot(self, slot_dt: datetime, *, what: str) -> datetime:
        """``slot_dt`` itself inside the Open-Meteo archive, else the same day and hour of the
        last full archive year (reference-year rule as the thermal RC profiles; logged once
        per kind and year). Maintainer decision 2026-11-29 (review data 12)."""
        from data.open_meteo_solar_archive import archive_latest_complete_date

        from data.open_meteo_climate_series import local_wall_clock_slot

        archive_end = archive_latest_complete_date()
        # The archive bundles are indexed by local wall clock without zone.
        slot_dt = local_wall_clock_slot(slot_dt, self.timezone)
        wall = slot_dt
        if wall.date() <= archive_end:
            return slot_dt
        reference_year = _last_full_archive_year(archive_end)
        log_key = (what, reference_year, archive_end)
        if log_key not in self._reference_year_logged:
            self._reference_year_logged.add(log_key)
            logger.info(
                "Klima (%s): Slots nach dem Archivende %s nutzen das Referenzjahr %d "
                "(gleicher Tag, gleiche Stunde).",
                what,
                archive_end.isoformat(),
                reference_year,
            )
        return _reference_year_slot(slot_dt, reference_year)

    def archive_temperature_c(self, year: int) -> pd.Series:
        """Hourly archive air temperature of calendar ``year`` (local wall clock)."""
        return self._bundle_for_calendar_year(year).temperature_c

    def pv_kw_at(self, slot_dt: datetime) -> float:
        slot_dt = self._archive_slot(slot_dt, what="PV")
        bundle = self._bundle_for_calendar_year(slot_dt.year)
        total = 0.0
        for system in self.pv_systems:
            total += bundle.pv_kw_at(
                system.surface, system.kwp, slot_dt, dc_loss_fraction=system.dc_loss_fraction
            )
        return total

    def pv_kw_for_slots(self, slot_datetimes: list[datetime]) -> list[float]:
        return [self.pv_kw_at(slot_dt) for slot_dt in slot_datetimes]

    def pv_kw_by_system_for_slots(
        self,
        slot_datetimes: list[datetime],
    ) -> dict[str, list[float]]:
        """Per-system kW series keyed by PV system id (for weekly charts)."""
        if not self.pv_systems:
            return {}
        by_year: dict[int, OpenMeteoClimateBundle] = {}
        result: dict[str, list[float]] = {
            system.id: [] for system in self.pv_systems
        }
        for slot_dt in slot_datetimes:
            slot_dt = self._archive_slot(slot_dt, what="PV")
            year = slot_dt.year
            if year not in by_year:
                by_year[year] = self._bundle_for_calendar_year(year)
            bundle = by_year[year]
            for system in self.pv_systems:
                result[system.id].append(
                    bundle.pv_kw_at(
                        system.surface,
                        system.kwp,
                        slot_dt,
                        dc_loss_fraction=system.dc_loss_fraction,
                    )
                )
        return result

    def pv_system_labels(self) -> dict[str, str]:
        return {system.id: system.label for system in self.pv_systems}

    def _reference_house_heat_loss(self, consumer: dict, thermal: dict) -> float | None:
        """Envelope H [kW/K] calibrated once on the reference year.

        ``house_year_result`` calibrates H on the series it is given so that the annual
        heat demand equals the spec. For an incomplete calendar year (the current year,
        archive ends yesterday) that squeezes the full-year demand into fewer days and
        inflates every month. H is a building property: calibrate on the complete
        reference year and apply it to the weather of any year.
        """
        from house_config.heating_systems import consumer_input_power_kw
        from optimizer.thermal_parameters import house_thermal_parameters

        thermal_with_nominal = dict(thermal)
        if "nominal_power_kw" not in thermal_with_nominal:
            thermal_with_nominal["nominal_power_kw"] = consumer_input_power_kw(consumer)
        return house_thermal_parameters(
            thermal_with_nominal, house_profile=self.house_profile
        ).house_heat_loss_kw_per_k

    def _thermal_hourly_profile_for_year(self, consumer: dict, year: int) -> list[float]:
        consumer_id = str(consumer.get("id") or consumer.get("label") or "thermal")
        key = (consumer_id, str(consumer.get("heating_system_id") or ""), year)
        if key in self._thermal_year_profiles:
            return self._thermal_year_profiles[key]

        daily = daily_electric_kwh(**self._thermal_year_kwargs(consumer, year))
        nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
        hours = _hours_in_year(year)
        if nominal > 0.0:
            profile = thermal_daily_pwm_hourly_profile(
                daily,
                nominal_power_kw=nominal,
                hours_per_year=hours,
            )
        else:
            profile = weekly_flat_hourly_profile_from_daily(daily, hours_per_year=hours)
        self._thermal_year_profiles[key] = profile
        return profile

    def _thermal_year_kwargs(self, consumer: dict, year: int) -> dict:
        """Year-model keywords of a thermal consumer with the climate of calendar ``year``."""
        from house_config.heating_systems import consumer_input_power_kw
        from optimizer.house_gains import thermal_climate_kwargs

        bundle = self._bundle_for_calendar_year(year)
        thermal = consumer.get("thermal") or consumer
        params = heating_params_from_thermal(thermal)
        if "hp_electric_kw" not in params:
            params["hp_electric_kw"] = consumer_input_power_kw(consumer)
        climate = thermal_climate_kwargs(
            bundle, thermal, collector_surface_from_thermal(thermal, self.house_profile or {})
        )
        house_h = self._reference_house_heat_loss(consumer, thermal)
        if house_h is not None and params.get("house_heat_loss_kw_per_k") is None:
            params["house_heat_loss_kw_per_k"] = house_h
        return {**params, **climate}

    def thermal_daily_for_date(self, consumer: dict, profile: dict, day: date, daily_fn) -> float:
        """Day value of the year model (``daily_fn``: electricity, heat or fuel per day).

        Same house and same days as ``thermal_consumer_kw_at``: H of the reference year, and a
        day after the archive end is the same day of the last full archive year.
        """
        slot = self._archive_slot(datetime(day.year, day.month, day.day, 12), what="Heizung")
        kwargs = self._thermal_year_kwargs(consumer, slot.year)
        kwargs["latitude"] = float(profile["latitude"])
        kwargs["longitude"] = float(profile["longitude"])
        daily = daily_fn(**kwargs)
        return float(daily[slot.timetuple().tm_yday - 1])

    def heat_pump_cop_at(self, consumer: dict, slot_dt: datetime) -> float | None:
        """The year model's COP of the heat pump at ``slot_dt`` (SUSI P7), same slot mapping as
        ``thermal_consumer_kw_at``; None where the year model has no COP by the hour."""
        slot_dt = self._archive_slot(slot_dt, what="Heizung")
        consumer_id = str(consumer.get("id") or consumer.get("label") or "thermal")
        key = (consumer_id, str(consumer.get("heating_system_id") or ""), slot_dt.year)
        if key not in self._thermal_year_cops:
            self._thermal_year_cops[key] = hourly_heat_pump_cop(
                **self._thermal_year_kwargs(consumer, slot_dt.year)
            )
        profile = self._thermal_year_cops[key]
        if profile is None:
            return None
        return _profile_kw_at(
            profile, _slot_hour_index_in_year(slot_dt), what="Heizung COP", year=slot_dt.year
        )

    def thermal_consumer_kw_at(self, consumer: dict, slot_dt: datetime) -> float:
        slot_dt = self._archive_slot(slot_dt, what="Heizung")
        profile = self._thermal_hourly_profile_for_year(consumer, slot_dt.year)
        return _profile_kw_at(
            profile, _slot_hour_index_in_year(slot_dt), what="Heizung", year=slot_dt.year
        )

    def cooling_kw_at(self, consumer: dict, profile: dict, slot_dt: datetime) -> float:
        """Air-conditioning kW at ``slot_dt`` with the weather of the slot's year.

        H is the reference-year calibration (as for the heating, ``_reference_house_heat_loss``).
        """
        from optimizer.house_cooling import cooling_year_hourly_kw

        slot_dt = self._archive_slot(slot_dt, what="Kühlung")
        year = slot_dt.year
        key = (
            str(consumer.get("id") or ""),
            str(consumer.get("heating_system_id") or ""),
            bool(profile.get("heating_enabled")),
            tuple(sorted((consumer.get("cooling") or {}).items())),
            year,
        )
        profile_kw = self._cooling_year_profiles.get(key)
        if profile_kw is None:
            thermal = consumer["thermal"]
            profile_kw = cooling_year_hourly_kw(
                consumer,
                profile,
                bundle=self._bundle_for_calendar_year(year),
                collector=collector_surface_from_thermal(thermal, profile),
                house_heat_loss_kw_per_k=self._reference_house_heat_loss(consumer, thermal),
            )
            self._cooling_year_profiles[key] = profile_kw
        return _profile_kw_at(
            profile_kw, _slot_hour_index_in_year(slot_dt), what="Kühlung", year=year
        )

    def _thermal_rc_archive_year(self, year: int) -> int:
        from data.open_meteo_solar_archive import archive_latest_complete_date

        archive_end = archive_latest_complete_date()
        if date(year, 12, 31) <= archive_end:
            return year
        return min(year - 1, _last_full_archive_year(archive_end))

    def _thermal_rc_hourly_profile_for_year(self, consumer: dict, year: int) -> list[float]:
        from house_config.thermal_rc_profile import thermal_rc_hourly_kw_from_ambient

        consumer_id = str(consumer.get("id") or consumer.get("label") or "thermal_rc")
        key = (consumer_id, year)
        if key in self._thermal_rc_year_profiles:
            return self._thermal_rc_year_profiles[key]

        archive_year = self._thermal_rc_archive_year(year)
        bundle = self._bundle_for_calendar_year(archive_year)
        profile = thermal_rc_hourly_kw_from_ambient(consumer, bundle.temperature_wall_clock())
        if len(profile) < 8760:
            pad = profile[-1] if profile else 0.0
            profile = profile + [pad] * (8760 - len(profile))
        self._thermal_rc_year_profiles[key] = profile
        return profile

    def thermal_rc_consumer_kw_at(self, consumer: dict, slot_dt: datetime) -> float:
        profile = self._thermal_rc_hourly_profile_for_year(consumer, slot_dt.year)
        archive_year = self._thermal_rc_archive_year(slot_dt.year)
        # The profile carries the archive year's weather: index that year's day and hour.
        lookup = (
            slot_dt if archive_year == slot_dt.year else _reference_year_slot(slot_dt, archive_year)
        )
        return _profile_kw_at(
            profile, _slot_hour_index_in_year(lookup), what="Thermik RC", year=archive_year
        )

    def seed_year_bundle(self, year: int, bundle: OpenMeteoClimateBundle) -> None:
        """Test-Hilfe: vorgefertigtes Bundle für ein Kalenderjahr."""
        self._year_bundles[year] = bundle

    def seed_range_bundle(
        self,
        start: date,
        end: date,
        bundle: OpenMeteoClimateBundle,
    ) -> None:
        """Test-Hilfe: vorgefertigtes Bundle für einen Datumsbereich."""
        self._range_bundles[(start, end)] = bundle


def pv_kw_for_slots(
    slot_datetimes: list[datetime],
    scenario_params: dict,
) -> list[float]:
    climate = ModeledClimateContext.from_scenario(scenario_params)
    return climate.pv_kw_for_slots(slot_datetimes)


def _planning_timezone_for_thermal(thermal: dict, profile: dict) -> str:
    tz = thermal.get("timezone_name") or profile.get("timezone_name")
    if tz:
        return str(tz)
    if getattr(config, "CONFIG", None) is None:
        raise RuntimeError(
            "Zeitzone für Wetterdaten fehlt (weder thermal noch Hausprofil setzen "
            "timezone_name) und Config ist noch nicht aufgebaut."
        )
    return str(config.get_planning_timezone())


def reference_climate_for_thermal(
    thermal: dict,
    *,
    house_profile: dict | None,
    year: int,
) -> tuple[OpenMeteoClimateBundle, TiltedSurface]:
    """Open-Meteo archive bundle (temperature + collector surface) for one calendar year."""
    lat = float(thermal["latitude"])
    lon = float(thermal["longitude"])
    profile = house_profile or {}
    timezone = _planning_timezone_for_thermal(thermal, profile)
    profile_stub = {
        **profile,
        "latitude": lat,
        "longitude": lon,
    }
    collector = collector_surface_from_thermal(thermal, profile_stub)
    from optimizer.house_gains import thermal_bundle_surfaces

    bundle = build_open_meteo_climate_bundle_for_year(
        year,
        lat=lat,
        lon=lon,
        timezone=timezone,
        surfaces=thermal_bundle_surfaces(thermal, collector),
        # The thermal block carries the profile's horizon like latitude / longitude.
        horizon=horizon_from_profile(thermal) or horizon_from_profile(house_profile),
    )
    return bundle, collector


def thermal_annual_kwh_from_archive(
    thermal: dict,
    *,
    house_profile: dict | None = None,
    reference_year: int | None = None,
) -> tuple[float, int]:
    """
    WP-Jahresbedarf (kWh/a) aus Open-Meteo-Archiv am Standort.

    Returns (annual_kwh, reference_year).
    """
    return _thermal_annual_from_archive(
        thermal,
        house_profile=house_profile,
        reference_year=reference_year,
        daily_fn=daily_electric_kwh,
    )


def thermal_annual_fuel_kwh_from_archive(
    thermal: dict,
    *,
    house_profile: dict | None = None,
    reference_year: int | None = None,
) -> tuple[float, int]:
    """Brennstoffbedarf (kWh/a Endenergie) aus dem Open-Meteo-Archiv; 0 bei elektrischer Quelle."""
    return _thermal_annual_from_archive(
        thermal,
        house_profile=house_profile,
        reference_year=reference_year,
        daily_fn=daily_fuel_kwh,
    )


def thermal_annual_heat_kwh_from_archive(
    thermal: dict,
    *,
    house_profile: dict | None = None,
    reference_year: int | None = None,
) -> tuple[float, int]:
    """Wärme der Wärmequelle (kWh_th/a) aus dem Open-Meteo-Archiv, für jede Wärmequelle."""
    return _thermal_annual_from_archive(
        thermal,
        house_profile=house_profile,
        reference_year=reference_year,
        daily_fn=daily_heat_kwh,
    )


def _thermal_annual_from_archive(
    thermal: dict,
    *,
    house_profile: dict | None,
    reference_year: int | None,
    daily_fn,
) -> tuple[float, int]:
    year = reference_year if reference_year is not None else last_full_archive_year()
    bundle, collector = reference_climate_for_thermal(
        thermal, house_profile=house_profile, year=year
    )
    from optimizer.house_gains import thermal_climate_kwargs

    params = heating_params_from_thermal(thermal)
    daily = daily_fn(**params, **thermal_climate_kwargs(bundle, thermal, collector))
    return round(sum(daily), 3), year
