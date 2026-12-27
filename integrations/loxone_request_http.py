"""Deprecated alias of ``integrations.ehal_request_http``."""
from __future__ import annotations

import sys

from integrations import ehal_request_http as _impl

sys.modules[__name__] = _impl
