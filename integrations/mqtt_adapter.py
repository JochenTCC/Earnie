"""MQTT adapter: telemetry of the push inbox and setpoints of the ledger, both in EHAL units."""
from __future__ import annotations

import logging

from integrations.ha_adapter import HaAdapter

logger = logging.getLogger(__name__)


class MqttAdapter(HaAdapter):
    """Reads like the HA push adapter, without sign or inversion settings."""

    hub_label = "MQTT"

    def _publish_setpoint_push(
        self, field_name: str, value: float | str
    ) -> tuple[bool, str | None, str]:
        from integrations.ehal_transport import setpoint_link_error

        ok, status, message = super()._publish_setpoint_push(field_name, value)
        if not ok:
            return ok, status, message
        error = setpoint_link_error()
        return error is None, None, error or ""

    def _warn_if_hub_reports_unapplied(self) -> None:
        from runtime_store.ehal_push_inbox import hub_write_failure_age_s

        age = hub_write_failure_age_s()
        if age is not None:
            logger.warning(
                "Das Smarthome meldet nicht angewendete Sollwerte (hub_write_failed vor %.0f s).", age
            )
