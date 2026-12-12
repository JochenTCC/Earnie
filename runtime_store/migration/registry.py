"""Ordered MigrationStep registry (ConfigMigration P1)."""
from __future__ import annotations

from runtime_store.migration.steps.consumer_bare_bindings import (
    STEP as CONSUMER_BARE_BINDINGS,
)
from runtime_store.migration.steps.consumer_flex_bindings import (
    STEP as CONSUMER_FLEX,
)
from runtime_store.migration.steps.conversion_efficiency import STEP as CONVERSION
from runtime_store.migration.steps.ehal_bindings import STEP as EHAL
from runtime_store.migration.steps.ess_bindings import STEP as ESS
from runtime_store.migration.steps.grid_area_levies import STEP as GRID_AREA_LEVIES
from runtime_store.migration.steps.grid_fee_profile import STEP as GRID_FEE
from runtime_store.migration.steps.inverters import STEP as INVERTERS
from runtime_store.migration.steps.loxone_binding_names import STEP as LOXONE_NAMES
from runtime_store.migration.steps.pool_filter import STEP as POOL_FILTER
from runtime_store.migration.steps.flexible_consumers_overlay import (
    STEP as FLEX_OVERLAY,
)
from runtime_store.migration.steps.debug_dump_flag_removal import (
    STEP as DEBUG_DUMP_FLAG_REMOVAL,
)
from runtime_store.migration.steps.ehal_http_port import STEP as EHAL_HTTP_PORT
from runtime_store.migration.steps.ha_pull_removal import STEP as HA_PULL_REMOVAL
from runtime_store.migration.steps.ha_sign import STEP as HA_SIGN
from runtime_store.migration.steps.heat_source import STEP as HEAT_SOURCE
from runtime_store.migration.steps.heating_power import STEP as HEATING_POWER
from runtime_store.migration.steps.heating_systems import STEP as HEATING_SYSTEMS
from runtime_store.migration.steps.house_cooling import STEP as HOUSE_COOLING
from runtime_store.migration.steps.house_gains import STEP as HOUSE_GAINS
from runtime_store.migration.steps.house_thermal import STEP as HOUSE_THERMAL
from runtime_store.migration.steps.required_signal_activation import (
    STEP as REQUIRED_SIGNALS,
)
from runtime_store.migration.steps.retire_plant_pv_binding import (
    STEP as RETIRE_PLANT_PV,
)
from runtime_store.migration.steps.deviation_marker_colors import (
    STEP as DEVIATION_MARKER_COLORS,
)
from runtime_store.migration.steps.deviation_energy_shortfall import (
    STEP as DEVIATION_ENERGY_SHORTFALL,
)
from runtime_store.migration.steps.forced_charge_hint import STEP as FORCED_CHARGE_HINT
from runtime_store.migration.steps.netznutzung_split import STEP as NETZNUTZUNG_SPLIT
from runtime_store.migration.steps.pv_dc_loss import STEP as PV_DC_LOSS
from runtime_store.migration.steps.heating_surface import STEP as HEATING_SURFACE
from runtime_store.migration.steps.house_absent_switch_removal import (
    STEP as HOUSE_ABSENT_SWITCH_REMOVAL,
)
from runtime_store.migration.steps.scenario_feed_in import STEP as SCENARIO_FEED_IN
from runtime_store.migration.steps.scenario_own_reference_removal import (
    STEP as SCENARIO_OWN_REFERENCE_REMOVAL,
)
from runtime_store.migration.steps.se_conf_defaults import STEP as SE_CONF_DEFAULTS
from runtime_store.migration.steps.tariff_format import STEP as TARIFF_FORMAT
from runtime_store.migration.steps.topology import STEP as TOPOLOGY
from runtime_store.migration.steps.v3_to_v4 import STEP as V3_TO_V4
from runtime_store.migration.steps.vat_deductible import STEP as VAT_DEDUCTIBLE
from runtime_store.migration.steps.wallboxes import STEP as WALLBOXES
from runtime_store.migration.steps.wallbox_charger_keys import (
    STEP as WALLBOX_CHARGER_KEYS,
)
from runtime_store.migration.types import MigrationStep

# Inventory order (Earnie-env-home chronology + code dependencies). Data model 5 comes after
# every dm4 step, data model 6 after every dm5 step; the tariff-track step consumes the dm5 grid-area hand-over; the correction of
# the site's grid catalog needs its format and runs last.
STEPS: tuple[MigrationStep, ...] = (
    EHAL,
    V3_TO_V4,
    ESS,
    LOXONE_NAMES,
    INVERTERS,
    CONVERSION,
    TOPOLOGY,
    POOL_FILTER,
    GRID_FEE,
    REQUIRED_SIGNALS,
    HA_PULL_REMOVAL,
    HA_SIGN,
    EHAL_HTTP_PORT,
    CONSUMER_FLEX,
    RETIRE_PLANT_PV,
    SE_CONF_DEFAULTS,
    FORCED_CHARGE_HINT,
    DEVIATION_ENERGY_SHORTFALL,
    DEVIATION_MARKER_COLORS,
    FLEX_OVERLAY,
    NETZNUTZUNG_SPLIT,
    SCENARIO_FEED_IN,
    HEAT_SOURCE,
    HEATING_SYSTEMS,
    HOUSE_THERMAL,
    HEATING_POWER,
    VAT_DEDUCTIBLE,
    HOUSE_GAINS,
    HOUSE_COOLING,
    WALLBOXES,
    DEBUG_DUMP_FLAG_REMOVAL,
    SCENARIO_OWN_REFERENCE_REMOVAL,
    CONSUMER_BARE_BINDINGS,
    WALLBOX_CHARGER_KEYS,
    PV_DC_LOSS,
    HEATING_SURFACE,
    HOUSE_ABSENT_SWITCH_REMOVAL,
    TARIFF_FORMAT,
    GRID_AREA_LEVIES,
)

STEP_BY_ID: dict[str, MigrationStep] = {step.id: step for step in STEPS}
