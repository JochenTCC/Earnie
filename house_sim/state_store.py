"""In-memory HA state objects and service write application."""
from __future__ import annotations

import copy
import threading
from typing import Any


WRITE_SERVICES = frozenset(
    {
        ("number", "set_value"),
        ("input_number", "set_value"),
        ("select", "select_option"),
    }
)

HUAWEI_FORCE_SERVICES = frozenset(
    {
        ("huawei_solar", "forcible_charge"),
        ("huawei_solar", "forcible_discharge"),
        ("huawei_solar", "stop_forcible_charge"),
    }
)


def _entity_domain(entity_id: str) -> str:
    return str(entity_id).split(".", 1)[0].strip().lower()


def _apply_select_option(
    current: dict[str, Any], entity_id: str, data: dict[str, Any]
) -> tuple[int, str]:
    """``select.select_option`` on the stored state object (caller holds the lock)."""
    attrs = current.get("attributes") or {}
    option = data.get("option")
    if option is None:
        return 400, "Missing option"
    options = attrs.get("options")
    # Like HA: an option outside the entity's list is rejected.
    if isinstance(options, list) and str(option) not in [str(o) for o in options]:
        return 400, f"Invalid option {option!r} for {entity_id}"
    current["state"] = str(option)
    return 200, "ok"


def _apply_set_value(
    current: dict[str, Any], entity_id: str, data: dict[str, Any]
) -> tuple[int, str]:
    """``number`` / ``input_number`` ``set_value`` on the stored state (caller holds the lock)."""
    attrs = current.get("attributes") or {}
    if "value" not in data:
        return 400, "Missing value"
    # Like HA: number/input_number reject values outside min/max.
    try:
        value = float(data["value"])
    except (TypeError, ValueError):
        return 400, f"Non-numeric value for {entity_id}"
    lo, hi = attrs.get("min"), attrs.get("max")
    if (lo is not None and value < float(lo)) or (
        hi is not None and value > float(hi)
    ):
        return 400, f"Value {value} out of range [{lo}, {hi}] for {entity_id}"
    current["state"] = str(data["value"])
    return 200, "ok"


class StateStore:
    """Thread-safe map of entity_id → HA state object."""

    def __init__(self, entities: list[dict[str, Any]] | None = None) -> None:
        self._lock = threading.RLock()
        self._states: dict[str, dict[str, Any]] = {}
        self._force_service_status: int | None = None
        self._huawei_force_active_w: float | None = None
        for item in entities or []:
            self.upsert(item)

    def upsert(self, payload: dict[str, Any]) -> None:
        entity_id = str(payload.get("entity_id") or "").strip()
        if not entity_id:
            raise ValueError("HA state object requires entity_id")
        attrs = payload.get("attributes")
        if not isinstance(attrs, dict):
            attrs = {}
        with self._lock:
            self._states[entity_id] = {
                "entity_id": entity_id,
                "state": str(payload.get("state", "")),
                "attributes": dict(attrs),
            }

    def get(self, entity_id: str) -> dict[str, Any] | None:
        with self._lock:
            raw = self._states.get(entity_id)
            return copy.deepcopy(raw) if raw is not None else None

    def list_states(self) -> list[dict[str, Any]]:
        with self._lock:
            return [copy.deepcopy(v) for v in self._states.values()]

    def set_state(self, entity_id: str, state: str) -> None:
        with self._lock:
            current = self._states.get(entity_id)
            if current is None:
                raise KeyError(entity_id)
            current["state"] = str(state)

    def set_attribute(self, entity_id: str, key: str, value: Any) -> None:
        with self._lock:
            current = self._states.get(entity_id)
            if current is None:
                raise KeyError(entity_id)
            current["attributes"][key] = value

    def force_service_status(self, status: int | None) -> None:
        """When set, every service POST returns this HTTP status (tests)."""
        with self._lock:
            self._force_service_status = status

    def service_force_status(self) -> int | None:
        with self._lock:
            return self._force_service_status

    def huawei_force_active_w(self) -> float | None:
        """Signed EHAL active power from last huawei_solar force service, or None."""
        with self._lock:
            return self._huawei_force_active_w

    def apply_service(
        self, domain: str, service: str, data: dict[str, Any]
    ) -> tuple[int, str]:
        """Apply HA service call. Returns (http_status, message)."""
        forced = self.service_force_status()
        if forced is not None:
            return forced, f"Forced HTTP {forced}"

        domain_l = str(domain).strip().lower()
        service_l = str(service).strip().lower()
        if (domain_l, service_l) in HUAWEI_FORCE_SERVICES:
            return self._apply_huawei_force(service_l, data)
        if (domain_l, service_l) not in WRITE_SERVICES:
            return 400, f"Unsupported service {domain_l}.{service_l}"

        entity_id = str(data.get("entity_id") or "").strip()
        if not entity_id:
            return 400, "Missing entity_id"
        if _entity_domain(entity_id) != domain_l:
            return 400, f"Entity domain mismatch for {entity_id}"

        with self._lock:
            current = self._states.get(entity_id)
            if current is None:
                return 404, f"Unknown entity {entity_id}"
            if service_l == "select_option":
                return _apply_select_option(current, entity_id, data)
            return _apply_set_value(current, entity_id, data)

    def _apply_huawei_force(
        self, service_l: str, data: dict[str, Any]
    ) -> tuple[int, str]:
        device_id = str(data.get("device_id") or "").strip()
        if not device_id:
            return 400, "Missing device_id"
        with self._lock:
            if service_l == "stop_forcible_charge":
                self._huawei_force_active_w = None
                return 200, "ok"
            try:
                power = abs(float(data.get("power")))
            except (TypeError, ValueError):
                return 400, "Missing or non-numeric power"
            # EHAL sign: + discharge, − charge
            if service_l == "forcible_discharge":
                self._huawei_force_active_w = power
            else:
                self._huawei_force_active_w = -power
            return 200, "ok"

    def text_state(self, entity_id: str) -> str | None:
        """Raw state string, ``None`` for a missing or unavailable entity."""
        payload = self.get(entity_id)
        if payload is None:
            return None
        text = str(payload.get("state", ""))
        if text.strip().lower() in ("unavailable", "unknown"):
            return None
        return text

    def numeric_state(self, entity_id: str) -> float | None:
        payload = self.get(entity_id)
        if payload is None:
            return None
        text = str(payload.get("state", "")).strip().replace(",", ".")
        if text.lower() in ("", "unavailable", "unknown", "none"):
            return None
        try:
            return float(text)
        except ValueError:
            return None
