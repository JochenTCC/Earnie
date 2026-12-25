#!/usr/bin/env python3
"""Import a config pack (ZIP on stdin) in a process of its own; one line of JSON on stdout.

The web UI runs inside the daemon. The import loads the new configuration to check it, and that
must not happen in the daemon, where a planning cycle may be using the old one.
"""
from __future__ import annotations

import json
import sys
import zipfile

from runtime_store.config_pack import import_config_pack_bytes
from runtime_store.data_model import DataModelError
from runtime_store.shadow.errors import ConfigReadOnlyError


def main() -> int:
    try:
        written = import_config_pack_bytes(sys.stdin.buffer.read())
        answer = {"written": written}
    except zipfile.BadZipFile:
        answer = {"error": "Die Datei ist kein lesbares ZIP."}
    except (DataModelError, ValueError, OSError, KeyError, ConfigReadOnlyError) as exc:
        answer = {"error": str(exc)}
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
