"""EHAL, the Earnie Hardware Access Layer: wire types and schema validation.

No network I/O. Spec: docs/referenz/ehal.md
"""

from ehal.models import (
    EHAL_SCHEMA_VERSION,
    EhalCapabilities,
    EhalSetpoint,
    EhalTelemetry,
    EhalWriteError,
)
from ehal.validate import (
    EhalValidationError,
    validate_capabilities,
    validate_setpoint,
    validate_telemetry,
    validate_write_error,
)

__all__ = [
    "EHAL_SCHEMA_VERSION",
    "EhalCapabilities",
    "EhalSetpoint",
    "EhalTelemetry",
    "EhalValidationError",
    "EhalWriteError",
    "validate_capabilities",
    "validate_setpoint",
    "validate_telemetry",
    "validate_write_error",
]
