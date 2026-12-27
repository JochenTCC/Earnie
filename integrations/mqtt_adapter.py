"""MQTT adapter: telemetry of the push inbox in EHAL units; setpoints are not sent yet."""
from __future__ import annotations

from integrations.ha_adapter import HaAdapter

SETPOINTS_NOT_SENT = "Mit dem Backend MQTT sendet Earnie noch keine Sollwerte."


class MqttAdapter(HaAdapter):
    """Reads like the HA push adapter, without sign or inversion settings."""

    hub_label = "MQTT"

    def _publish_setpoint_push(
        self, field_name: str, value: float | str
    ) -> tuple[bool, str | None, str]:
        del field_name, value
        return False, None, SETPOINTS_NOT_SENT
