"""OpenEMS Edge REST client → EHAL documents (network API only; Separate Works)."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Collection
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from requests.auth import HTTPBasicAuth
from urllib3.exceptions import ProtocolError

from ehal import (
    EHAL_SCHEMA_VERSION,
    EhalCapabilities,
    EhalSetpoint,
    EhalTelemetry,
    EhalWriteError,
    validate_capabilities,
    validate_setpoint,
    validate_telemetry,
    validate_write_error,
)
from ehal.validate import EhalValidationError
from integrations.openems_setpoint_hold import SetpointHold

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OpenemsConfig:
    base_url: str
    username: str
    password: str
    adapter_id: str
    ess_component: str = "ess0"
    # One row per charger: (Kennung in ``evcs.<Kennung>.*``, component, write channel),
    # from the wallbox binding ``set_evcs_max_current`` = ``<component>/<channel>``.
    evcs_channels: tuple[tuple[str, str, str], ...] = ()
    timeout_sec: float = 10.0


class OpenemsHttpError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class _OpenemsWriteOutcome:
    """Fehlfelder und Meldungen eines Setpoint-Schreibvorgangs."""

    failed: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    hub_status: str | None = None


_ESS_WRITE_CHANNELS = {
    "set_ess_active_power": "SetActivePowerEquals",
    "set_ess_charge_power_limit": "SetActivePowerGreaterOrEquals",
    "set_ess_discharge_power_limit": "SetActivePowerLessOrEquals",
}


def _utc_ts() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def openems_grid_to_ehal_w(openems_grid_w: float) -> float:
    """OpenEMS ``_sum/GridActivePower``: + = buy-from-grid, − = sell-to-grid.

    EHAL uses the same convention (+ = import), so the role ``openems`` block keeps the sign.
    """
    return openems_read_to_ehal("sens_grid_power_active", openems_grid_w)


def openems_read_to_ehal(field: str, raw: float) -> float:
    """Convert a read OpenEMS channel value with the role ``openems`` block of ``field``.

    Sign and lower bound live in ``share/ehal/roles/*.json``, never in the adapter; a field
    without a block is a programming error and raises.
    """
    from ehal.field_registry import apply_openems_read, openems_spec

    spec = openems_spec(field)
    if spec is None:
        raise KeyError(f"no openems conversion for {field}")
    return apply_openems_read(raw, spec)


def _check_plant_ess_power(value_w: float, batteries: list[dict]) -> None:
    """Bound the plant ESS power by the batteries behind it (same rule as the HA push).

    OpenEMS reports one ESS component for the plant, so the reference is the sum of the
    grid-tied house batteries. Without a configured power for every battery nothing is
    checked (no reference to bound by).
    """
    from integrations.power_plausibility import (
        ImplausiblePowerError,
        battery_reference_kw,
        check_power_w,
    )

    references = [battery_reference_kw(b) for b in batteries]
    if not references or any(r is None for r in references):
        return
    try:
        check_power_w(
            "sens_ess_power",
            value_w,
            sum(r for r in references if r is not None),
            what="the batteries' max charge / discharge power",
        )
    except ImplausiblePowerError as exc:
        raise OpenemsHttpError(str(exc)) from exc


def ehal_charge_limit_to_openems(charge_limit_w: float) -> float:
    """EHAL charge magnitude (W) → SetActivePowerGreaterOrEquals value."""
    from ehal.field_registry import require_openems_write

    return require_openems_write("set_ess_charge_power_limit", float(charge_limit_w))


def ehal_discharge_limit_to_openems(discharge_limit_w: float) -> float:
    """EHAL discharge magnitude (W) → SetActivePowerLessOrEquals value."""
    from ehal.field_registry import require_openems_write

    return require_openems_write(
        "set_ess_discharge_power_limit", float(discharge_limit_w)
    )


def evcs_amps_to_watts(amps: float, *, voltage_v: float, phases: int) -> float:
    return float(amps) * float(voltage_v) * max(1, int(phases))


def _components_inverters() -> list:
    """``inverters`` of the components document; empty without a path or on a load error."""
    try:
        from house_config.components_store import load_components_document
        from runtime_store.persist_paths import resolve_components_json_path

        path = resolve_components_json_path()
        if not path:
            return []
        doc = load_components_document(path)
    except Exception:  # noqa: BLE001 — capability probe must stay usable
        return []
    raw = doc.get("inverters") if isinstance(doc, dict) else []
    return raw if isinstance(raw, list) else []


def _split_channel_address(addr: str) -> tuple[str, str] | None:
    """``component/channel`` → stripped parts; ``None`` without both."""
    if not addr or "/" not in addr:
        return None
    component, channel = addr.split("/", 1)
    component = component.strip()
    channel = channel.strip()
    if component and channel:
        return component, channel
    return None


def _openems_inv_limit_channels() -> dict[str, tuple[str, str]]:
    """``inv.{id}.set_inv_ac_power_limit`` → (component, channel) from components."""
    from ehal.inverter_fields import binding_address, inv_field

    out: dict[str, tuple[str, str]] = {}
    for inv in _components_inverters():
        if not isinstance(inv, dict):
            continue
        inv_id = str(inv.get("id") or "").strip()
        if not inv_id:
            continue
        bindings = inv.get("ehal_bindings")
        bind_map = bindings if isinstance(bindings, dict) else {}
        field = inv_field(inv_id, "set_inv_ac_power_limit")
        parts = _split_channel_address(
            binding_address(bind_map, inv_id, "set_inv_ac_power_limit")
        )
        if parts is not None:
            out[field] = parts
    return out


# ESS setpoint fields without an OpenEMS channel (see ``_report_unwired_ess_fields``).
_OPENEMS_SKIPPED_ESS_FIELDS = ("set_grid_export_power_limit",)
_OPENEMS_UNCONFIGURED_ESS_FIELDS = ("set_ess_target_soc", "set_ess_min_soc")
# Live-trace reason for skipped ESS fields (German: shown in the UI).
_OPENEMS_SKIPPED_ESS_MESSAGES = {
    "set_grid_export_power_limit": (
        "Übersprungen: kein OpenEMS-Kanal für die Einspeisegrenze angebunden "
        "(Grenze wird von Earnie nicht durchgesetzt)"
    ),
}


class OpenemsAdapter:
    """REST-only OpenEMS ↔ EHAL adapter (no OpenEMS libraries)."""

    def __init__(self, cfg: OpenemsConfig) -> None:
        self.cfg = cfg
        self._supports_ess_write = True
        self._evcs_channels = {
            cid: (component, channel) for cid, component, channel in cfg.evcs_channels
        }
        self._supports_evcs_current = bool(self._evcs_channels)
        self._inv_limit_channels = _openems_inv_limit_channels()
        self._supports_inv_power_limit = bool(self._inv_limit_channels)
        self._last_write_error: EhalWriteError | None = None
        self._last_skipped: list[str] = []
        self._hold = SetpointHold()
        self._auth = HTTPBasicAuth(cfg.username, cfg.password)
        self._base = cfg.base_url.rstrip("/")
        # One kept-alive connection instead of one per value: the Edge accepts only about 10
        # new connections per 5 s and lets the next one wait (measured with 2026.12.0). It
        # also serves at most 5 at a time, so each adapter keeps only one open.
        self._session = requests.Session()
        for scheme in ("http://", "https://"):
            self._session.mount(scheme, HTTPAdapter(pool_connections=1, pool_maxsize=1))

    @staticmethod
    def _send(method: Callable[..., requests.Response], url: str, **kwargs: Any):
        """One request; a second try when the Edge had closed the idle connection.

        Reads and setpoints may be sent twice. Timeouts and refused connections raise.
        """
        try:
            return method(url, **kwargs)
        except requests.ConnectionError as exc:
            if not (exc.args and isinstance(exc.args[0], ProtocolError)):
                raise
            return method(url, **kwargs)

    def last_write_error(self) -> EhalWriteError | None:
        return self._last_write_error

    def last_skipped_fields(self) -> list[str]:
        return list(self._last_skipped)

    def capabilities(self) -> EhalCapabilities:
        doc: dict[str, Any] = {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": _utc_ts(),
            "adapter_id": self.cfg.adapter_id,
            "supports_ess_write": self._supports_ess_write,
            "supports_evcs_current": self._supports_evcs_current,
            "supports_ess_source_select": False,
            "supports_inv_power_limit": self._supports_inv_power_limit,
        }
        return validate_capabilities(doc)

    def read_channel(self, component: str, channel: str) -> float | None:
        path = f"/rest/channel/{component}/{channel}"
        feed_key = f"openems:get:{path}"
        from runtime_store.shadow.hooks import replay_openems_get
        from runtime_store.shadow.transport import hub_get, safe_record

        def _value_from_payload(payload: dict | None) -> float | None:
            if payload is None:
                return None
            value = payload.get("value")
            if value is None:
                return None
            return float(value)

        def _live() -> float | None:
            url = self._channel_url(component, channel)
            try:
                response = self._send(
                    self._session.get, url, auth=self._auth, timeout=self.cfg.timeout_sec
                )
            except requests.RequestException as exc:
                safe_record(feed_key, ok=False, error=str(exc))
                raise OpenemsHttpError(f"OpenEMS GET failed: {exc}") from exc
            if response.status_code != 200:
                try:
                    body = response.json()
                except ValueError:
                    body = response.text
                safe_record(
                    feed_key,
                    ok=False,
                    status=int(response.status_code),
                    payload=body,
                    error=f"HTTP {response.status_code}",
                )
                raise OpenemsHttpError(
                    f"OpenEMS GET {component}/{channel} → HTTP {response.status_code}",
                    status_code=response.status_code,
                )
            payload = response.json()
            safe_record(
                feed_key, ok=True, payload=payload, status=int(response.status_code)
            )
            return _value_from_payload(payload if isinstance(payload, dict) else None)

        return hub_get(
            replay=lambda: _value_from_payload(replay_openems_get(feed_key)),
            live=_live,
        )

    def write_channel(self, component: str, channel: str, value: float) -> None:
        """Write one channel; a value OpenEMS accepted is repeated until it is replaced."""
        target = (component, channel)
        with self._hold.lock:
            # A failed write must not leave the value of the previous plan in the repeat.
            self._hold.drop(target)
            if self._post_channel(component, channel, value):
                self._hold.note(target, value)

    def refresh_setpoints(self) -> int:
        """Send the held setpoints again (signal thread); returns how many were sent.

        OpenEMS drops a REST setpoint after ``apiTimeout``. Raises the first error after
        trying the others; without any answer from the Edge it stops at once, so a cycle
        waits for one HTTP timeout at most. Failed values stay held for the next repeat.
        """
        sent = 0
        first_error: OpenemsHttpError | None = None
        with self._hold.lock:
            for (component, channel), value in self._hold.current().items():
                try:
                    self._post_channel(component, channel, value)
                    sent += 1
                except OpenemsHttpError as exc:
                    if exc.status_code is None:
                        raise
                    first_error = first_error or exc
        if first_error is not None:
            raise first_error
        return sent

    def release_setpoints(self) -> None:
        """Stop repeating; OpenEMS drops the values after its ``apiTimeout``."""
        self._hold.clear()

    def mark_cycle_start(self) -> int:
        return self._hold.mark()

    def withdraw_not_renewed(self, mark: int, *, keep_chargers: Collection[str] = ()) -> None:
        """Take back every held value the cycle since ``mark`` did not write again.

        The plan no longer covers it (battery now read-only, binding removed), so the repeat
        must not go on. ``keep_chargers``: wallboxes someone else controls (test charge).
        """
        keep = {self._evcs_channels[c] for c in keep_chargers if c in self._evcs_channels}
        with self._hold.lock:
            for target in self._hold.not_written_since(mark):
                if target not in keep:
                    self._withdraw(target)

    def withdraw_charger(self, charger_id: str) -> None:
        """Take back the held current of one wallbox (its car changed)."""
        target = self._evcs_channels.get(charger_id)
        if target is not None:
            with self._hold.lock:
                self._withdraw(target)

    def _withdraw(self, target: tuple[str, str]) -> None:
        """Stop repeating one held value and clear it in OpenEMS at once (``null``)."""
        if not self._hold.drop(target):
            return
        try:
            self._post_channel(*target, None)
        except OpenemsHttpError as exc:
            logger.warning(
                "OpenEMS: alter Sollwert %s/%s nicht zurückgenommen, er verfällt dort "
                "nach dem REST-Timeout: %s",
                *target,
                exc,
            )

    def _release_omitted_ess_values(self, doc: dict[str, Any]) -> None:
        """Take back held ESS values the new setpoint omits (Automatik: the active power).

        Left alone, the last repeat keeps the old value for up to ``apiTimeout``, and an old
        ``SetActivePowerEquals`` wins over the new limits. ``null`` withdraws it at once.
        """
        for field_name, channel in _ESS_WRITE_CHANNELS.items():
            if field_name not in doc:
                self._withdraw((self.cfg.ess_component, channel))

    def _post_channel(self, component: str, channel: str, value: float | None) -> bool:
        """POST one value (``None`` withdraws it); ``False`` when Shadow blocked it."""
        from runtime_store.shadow.hooks import block_write_if_shadow

        target = f"{component}/{channel}"
        if block_write_if_shadow(
            backend="openems",
            target=target,
            value=None if value is None else float(value),
            source="openems_adapter.write_channel",
        ):
            return False
        url = self._channel_url(component, channel)
        try:
            response = self._send(
                self._session.post,
                url,
                auth=self._auth,
                json={"value": None if value is None else int(round(value))},
                headers={"Content-Type": "application/json"},
                timeout=self.cfg.timeout_sec,
            )
        except requests.RequestException as exc:
            raise OpenemsHttpError(f"OpenEMS POST failed: {exc}") from exc
        if response.status_code != 200:
            raise OpenemsHttpError(
                f"OpenEMS POST {component}/{channel} → HTTP {response.status_code}",
                status_code=response.status_code,
            )
        return True

    def read_ess_soc_pct(self) -> float | None:
        """Primary ESS SoC from OpenEMS channels (not on plant telemetry doc)."""
        soc = self.read_channel(self.cfg.ess_component, "Soc")
        if soc is None:
            soc = self.read_channel("_sum", "EssSoc")
        return None if soc is None else float(soc)

    def read_telemetry(self) -> EhalTelemetry:
        grid_raw = self.read_channel("_sum", "GridActivePower")
        pv_raw = self.read_channel("_sum", "ProductionActivePower")
        if grid_raw is None or pv_raw is None:
            raise OpenemsHttpError("OpenEMS telemetry missing required channel value(s)")

        grid_w = openems_grid_to_ehal_w(grid_raw)
        # Plant AC PV from _sum (already AC); not a telemetry document field. Converted with
        # the pv role block (lower bound 0: a standby draw is no negative production).
        plant_pv_w = openems_read_to_ehal("sens_pv_production_active", pv_raw)
        doc: dict[str, Any] = {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": _utc_ts(),
            "adapter_id": self.cfg.adapter_id,
            "sens_grid_power_active": grid_w,
        }
        ess_power = self._ess_battery_power_w()
        if ess_power is not None:
            doc["sens_ess_power"] = openems_read_to_ehal("sens_ess_power", ess_power)

        evcs_powers = {
            component: self._evcs_power_w(component)
            for component, _channel in self._evcs_channels.values()
        }
        silent = sorted(c for c, power in evcs_powers.items() if power is None)
        if evcs_powers and not silent:
            # Plant total of all chargers (one component per wallbox).
            doc["sens_evcs_active_power"] = sum(
                openems_read_to_ehal("sens_evcs_active_power", power)
                for power in evcs_powers.values()
            )
        elif len(silent) < len(evcs_powers):
            # A silent charger is no 0 W charger: leave the plant total missing.
            logger.warning(
                "OpenEMS charger power missing adapter_id=%s components=%s: "
                "sens_evcs_active_power not reported",
                self.cfg.adapter_id,
                ",".join(silent),
            )

        from integrations.plant_balance import (
            balance_tolerances_from_plant,
            derive_sens_power_consumers_w,
            grid_tied_house_batteries,
        )
        from integrations.pv_attribution import (
            load_components_for_attribution,
            load_house_for_attribution,
        )

        house = load_house_for_attribution()
        components = load_components_for_attribution()
        plant = house.get("plant") if isinstance(house.get("plant"), dict) else {}
        batteries = [
            b for b in (components.get("batteries") or []) if isinstance(b, dict)
        ]
        inverters = [
            inv
            for inv in (components.get("inverters") or [])
            if isinstance(inv, dict)
        ]
        eligible = grid_tied_house_batteries(batteries, inverters)
        if eligible and doc.get("sens_ess_power") is None:
            raise OpenemsHttpError(
                "Cannot derive plant sens_ess_power: OpenEMS channel missing "
                "while a grid-tied house battery is configured."
            )
        if eligible:
            _check_plant_ess_power(doc["sens_ess_power"], eligible)
        if doc.get("sens_ess_power") is None:
            doc["sens_ess_power"] = 0.0
        pct, watts = balance_tolerances_from_plant(plant)
        try:
            doc["sens_power_consumers"] = derive_sens_power_consumers_w(
                doc,
                plant_pv_w=plant_pv_w,
                tolerance_pct=pct,
                tolerance_w=watts,
            )
        except ValueError as exc:
            raise OpenemsHttpError(str(exc)) from exc
        return validate_telemetry(doc)

    def _invalid_setpoint_error(
        self,
        raw: dict[str, Any],
        exc: EhalValidationError,
    ) -> EhalWriteError:
        """Write-Error für ein Setpoint-Dokument, das die Validierung nicht besteht."""
        known = [
            k
            for k in (
                "set_ess_active_power",
                "set_ess_charge_power_limit",
                "set_ess_discharge_power_limit",
                "set_ess_mode",
                "set_evcs_max_current",
                "set_evcs_mode",
            )
            if k in raw
        ]
        return self._record_write_error(
            failed_fields=known or ["set_ess_charge_power_limit"],
            message=f"Invalid EHAL setpoint: {exc}",
            hub_status=None,
            retryable=False,
        )

    # ESS-path fields OpenEMS has no channel for. Class-level immutable defaults; the
    # ESS write rebinds them per instance (``__init__`` stays untouched).
    _last_unconfigured: tuple[str, ...] = ()
    _warned_unwired: frozenset[str] = frozenset()

    def last_skipped_messages(self) -> dict[str, str]:
        """Skip reason per field of the last write where it differs from the generic one."""
        return {
            f: _OPENEMS_SKIPPED_ESS_MESSAGES[f]
            for f in self._last_skipped
            if f in _OPENEMS_SKIPPED_ESS_MESSAGES
        }

    def last_unconfigured_fields(self) -> list[str]:
        """ESS fields of the last write OpenEMS ignores by design (no trace row)."""
        return list(self._last_unconfigured)

    def _report_unwired_ess_fields(self, doc: dict[str, Any]) -> None:
        """Report ESS fields without an OpenEMS channel instead of dropping them silently.

        ``set_grid_export_power_limit``: skipped (trace row "Übersprungen") — the plan
        assumes a feed-in cap that nothing on OpenEMS enforces. ``set_ess_target_soc``:
        unconfigured (no row) — ignoring it is documented Design C1 behaviour.
        ``set_ess_mode`` stays out of both: Design C1 encodes it in active power + limits.
        """
        skipped = [f for f in _OPENEMS_SKIPPED_ESS_FIELDS if f in doc]
        unconfigured = [f for f in _OPENEMS_UNCONFIGURED_ESS_FIELDS if f in doc]
        self._last_skipped = skipped
        self._last_unconfigured = tuple(unconfigured)
        for field_name in skipped + unconfigured:
            if field_name in self._warned_unwired:
                continue
            self._warned_unwired = self._warned_unwired | {field_name}
            logger.warning(
                "OpenEMS setpoint %s not written adapter_id=%s: no OpenEMS channel "
                "wired for this field%s",
                field_name,
                self.cfg.adapter_id,
                (
                    " — feed-in cap is NOT enforced on this plant"
                    if field_name == "set_grid_export_power_limit"
                    else ""
                ),
            )

    def _write_ess_setpoints(
        self,
        doc: dict[str, Any],
        outcome: _OpenemsWriteOutcome,
    ) -> None:
        """Design C1: active_power → Equals; limits → Greater/Less; set_ess_mode ignored.

        Fields without an OpenEMS channel are reported via
        :meth:`_report_unwired_ess_fields` (skipped / unconfigured), never as written.
        """
        self._report_unwired_ess_fields(doc)
        if "set_ess_active_power" in doc and self._supports_ess_write:
            ok, status, msg = self._try_ess_write(
                "SetActivePowerEquals",
                float(doc["set_ess_active_power"]),
            )
            if not ok:
                outcome.failed.append("set_ess_active_power")
                outcome.messages.append(msg)
                outcome.hub_status = status

        if "set_ess_charge_power_limit" in doc and self._supports_ess_write:
            ok, status, msg = self._try_ess_write(
                "SetActivePowerGreaterOrEquals",
                ehal_charge_limit_to_openems(doc["set_ess_charge_power_limit"]),
            )
            if not ok:
                outcome.failed.append("set_ess_charge_power_limit")
                outcome.messages.append(msg)
                outcome.hub_status = status or outcome.hub_status

        if "set_ess_discharge_power_limit" in doc and self._supports_ess_write:
            ok, status, msg = self._try_ess_write(
                "SetActivePowerLessOrEquals",
                ehal_discharge_limit_to_openems(doc["set_ess_discharge_power_limit"]),
            )
            if not ok:
                outcome.failed.append("set_ess_discharge_power_limit")
                outcome.messages.append(msg)
                outcome.hub_status = status or outcome.hub_status

    def write_evcs_setpoints(
        self,
        charger_id: str,
        setpoint: EhalSetpoint | dict[str, Any],
        *,
        voltage_v: float,
        phases: int,
    ) -> EhalWriteError | None:
        """EVCS current limit as active power on this charger's component.

        A failed write is reported for this charger only and retried on the next
        cycle. ``set_evcs_mode`` has no channel.
        """
        raw = dict(setpoint)
        try:
            doc = validate_setpoint(raw)
        except EhalValidationError as exc:
            return self._invalid_setpoint_error(raw, exc)
        self._last_skipped = []
        if "set_evcs_max_current" not in doc:
            return None
        target = self._evcs_channels.get(charger_id)
        if target is None:
            self._last_skipped = ["set_evcs_max_current"]
            return None
        watts = evcs_amps_to_watts(
            doc["set_evcs_max_current"], voltage_v=voltage_v, phases=phases
        )
        ok, status, msg = self._try_evcs_write(*target, watts)
        if ok:
            return None
        return self._record_write_error(
            failed_fields=["set_evcs_max_current"],
            message=msg,
            hub_status=status,
            retryable=True,
        )

    def write_setpoints(
        self,
        setpoint: EhalSetpoint | dict[str, Any],
    ) -> EhalWriteError | None:
        """Write ESS setpoints; on failure return write_error (retried next cycle).

        Charger setpoints go through :meth:`write_evcs_setpoints`.
        """
        raw = dict(setpoint)
        try:
            doc = validate_setpoint(raw)
        except EhalValidationError as exc:
            return self._invalid_setpoint_error(raw, exc)

        outcome = _OpenemsWriteOutcome()
        evcs = [k for k in ("set_evcs_max_current", "set_evcs_mode") if k in doc]
        if evcs:
            raise ValueError(
                f"EVCS-Sollwerte {evcs} gehören an eine Wallbox: write_evcs_setpoints "
                "mit der Kennung des Ladepunkts verwenden."
            )
        with self._hold.lock:
            self._release_omitted_ess_values(doc)
            self._write_ess_setpoints(doc, outcome)

        if not outcome.failed:
            self._last_write_error = None
            return None

        return self._record_write_error(
            failed_fields=outcome.failed,
            message="; ".join(outcome.messages),
            hub_status=outcome.hub_status,
            retryable=True,
        )

    def write_mapped_fields(
        self, fields: dict[str, float | int | str]
    ) -> EhalWriteError | None:
        """Write entity-scoped inverter limits (``inv.{id}.set_inv_ac_power_limit``)."""
        from ehal.field_registry import require_openems_write
        from ehal.inverter_fields import inv_field_kind

        outcome = _OpenemsWriteOutcome()
        self._last_skipped = []
        # Refresh channel map each write (bindings may change without adapter rebuild).
        self._inv_limit_channels = _openems_inv_limit_channels()
        self._supports_inv_power_limit = bool(self._inv_limit_channels)

        for field_name, value in fields.items():
            key = str(field_name or "").strip()
            if inv_field_kind(key) != "set_inv_ac_power_limit":
                outcome.failed.append(key or "unknown")
                outcome.messages.append(f"Unsupported OpenEMS mapped field {key}")
                continue
            channel_pair = self._inv_limit_channels.get(key)
            if channel_pair is None:
                self._last_skipped.append(key)
                continue
            component, channel = channel_pair
            try:
                hub_w = float(
                    require_openems_write("set_inv_ac_power_limit", float(value))
                )
                self.write_channel(component, channel, hub_w)
            except (OpenemsHttpError, KeyError, TypeError, ValueError) as exc:
                outcome.failed.append(key)
                outcome.messages.append(str(exc))
                status = getattr(exc, "status_code", None)
                if status is not None:
                    outcome.hub_status = str(status)
                self._supports_inv_power_limit = False

        if not outcome.failed:
            self._last_write_error = None
            return None
        return self._record_write_error(
            failed_fields=outcome.failed,
            message="; ".join(outcome.messages),
            hub_status=outcome.hub_status,
            retryable=True,
        )

    def _channel_url(self, component: str, channel: str) -> str:
        comp = quote(component, safe="")
        chan = quote(channel, safe="")
        return f"{self._base}/rest/channel/{comp}/{chan}"

    def _ess_battery_power_w(self) -> float | None:
        """Battery power (``+`` = discharge).

        On a hybrid inverter ``ActivePower`` of the ESS is the AC output of PV and battery
        together; the battery alone is ``DcDischargePower``. Only a hybrid ESS has that
        channel (HTTP 404 otherwise). Any other failure raises: falling back to
        ``ActivePower`` would count the PV twice in the house load.
        """
        try:
            return self.read_channel(self.cfg.ess_component, "DcDischargePower")
        except OpenemsHttpError as exc:
            if exc.status_code != 404:
                raise
        power = self._optional_channel(self.cfg.ess_component, "ActivePower")
        return self._optional_channel("_sum", "EssActivePower") if power is None else power

    def _optional_channel(self, component: str, channel: str) -> float | None:
        try:
            return self.read_channel(component, channel)
        except OpenemsHttpError:
            return None

    def _try_ess_write(self, channel: str, value: float) -> tuple[bool, str | None, str]:
        try:
            self.write_channel(self.cfg.ess_component, channel, value)
            return True, None, ""
        except OpenemsHttpError as exc:
            logger.warning(
                "OpenEMS ESS write failed adapter_id=%s channel=%s: %s",
                self.cfg.adapter_id,
                channel,
                exc,
            )
            status = str(exc.status_code) if exc.status_code is not None else None
            return False, status, str(exc)

    def _evcs_power_w(self, component: str) -> float | None:
        power = self._optional_channel(component, "ActivePower")
        if power is None:
            power = self._optional_channel(component, "ChargePower")
        return None if power is None else float(power)

    def _try_evcs_write(
        self, component: str, channel: str, watts: float
    ) -> tuple[bool, str | None, str]:
        try:
            self.write_channel(component, channel, watts)
            return True, None, ""
        except OpenemsHttpError as exc:
            logger.warning(
                "OpenEMS EVCS write failed adapter_id=%s: %s",
                self.cfg.adapter_id,
                exc,
            )
            status = str(exc.status_code) if exc.status_code is not None else None
            return False, status, str(exc)

    def _record_write_error(
        self,
        *,
        failed_fields: list[str],
        message: str,
        hub_status: str | None,
        retryable: bool,
    ) -> EhalWriteError:
        # Capabilities stay as configured: a failed write is reported on every cycle
        # and retried on the next one instead of disabling control for the process.
        payload: dict[str, Any] = {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": _utc_ts(),
            "adapter_id": self.cfg.adapter_id,
            "failed_fields": failed_fields,
            "message": message,
            "retryable": retryable,
        }
        if hub_status is not None:
            payload["hub_status"] = hub_status
        error = validate_write_error(payload)
        self._last_write_error = error
        return error

