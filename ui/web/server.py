"""Web UI served by the daemon, without Streamlit (``internal doc web-ui``).

Off by default; ``EARNIE_WEB_UI_PORT`` switches it on (``scripts/run_web.py`` sets it). The browser draws the charts, the daemon
only sends their data, so neither Streamlit nor Plotly is loaded here.

All answers are built one after the other in one thread: several windows then do not multiply
the working memory. ``cached`` keeps the last chart answers, because every open window asks for
the same ones. Like the Streamlit pages, the port has no login and belongs in the home network
only. A write needs the header ``X-Earnie-Web``, which a foreign web page cannot send, and
every request a local host name (against DNS rebinding).
"""
from __future__ import annotations

import ctypes
import gzip
import importlib.util
import ipaddress
import json
import logging
import os
import platform
import shutil
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl, urlsplit

logger = logging.getLogger(__name__)

PORT_ENV = "EARNIE_WEB_UI_PORT"
EXPERT_ENV = "EARNIE_WEB_UI_EXPERT"
WRITE_HEADER = "X-Earnie-Web"
MAX_BODY_BYTES = 16 * 1024
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
CACHED_ANSWERS = 4
STATIC_DIR = Path(__file__).parent / "static"
_STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/editor.js": ("editor.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
SUPERVISOR_IP = "172.30.32.2"  # fixed, developers.home-assistant.io "Ingress"
_LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".fritz.box")
_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://tile.openstreetmap.org; frame-ancestors 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def configured_port() -> int | None:
    raw = str(os.getenv(PORT_ENV) or "").strip()
    if not raw:
        return None
    if not raw.isdecimal() or not 1 <= int(raw) <= 65535:
        raise ValueError(f"{PORT_ENV} muss ein Port von 1 bis 65535 sein (ist {raw!r}).")
    return int(raw)


def is_expert() -> bool:
    """Expert version: adds the Monitor. ``1`` on, unset / empty / ``0`` off, else an error."""
    raw = os.environ.get(EXPERT_ENV, "").strip()
    if raw not in ("", "0", "1"):
        raise ValueError(f"{EXPERT_ENV}: 1 oder 0 erwartet (erhalten: {raw!r}).")
    return raw == "1"


def is_local_host(header: str | None) -> bool:
    """Host names that only exist in the home network, and plain IP addresses."""
    try:
        name = (urlsplit(f"//{header or ''}").hostname or "").rstrip(".")
    except ValueError:
        return False
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return "." not in name or name.endswith(_LOCAL_SUFFIXES)


def is_home_assistant_ingress(client_ip: str) -> bool:
    """The Supervisor's proxy in front of the add-on: Home Assistant has checked the login.

    It passes on the browser's ``Host``, which is a public name with remote access.
    """
    from runtime_store.install_context import detect_install_context

    return client_ip == SUPERVISOR_IP and detect_install_context() == "homeassistant_addon"


def plotly_js_path() -> Path:
    """``plotly.min.js``: a file of the image without Plotly, else of the installed package (not imported)."""
    shipped = STATIC_DIR / "plotly.min.js"
    if shipped.is_file():
        return shipped
    spec = importlib.util.find_spec("plotly")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("Paket plotly fehlt: ohne plotly.min.js zeigt die Weboberfläche keine Charts.")
    return Path(spec.submodule_search_locations[0]) / "package_data" / "plotly.min.js"


def _return_free_memory() -> None:
    """Give freed heap back to the system (glibc keeps it otherwise).

    Measured (``internal doc web-ui-poc``): without it the daemon jumps from 133 to 187 MB
    while someone pages through the history, with it it stays at 125 MB.
    """
    if platform.libc_ver()[0] == "glibc":
        ctypes.CDLL(None).malloc_trim(0)


class Builder:
    """Builds the answers, one at a time."""

    def __init__(self) -> None:
        self._thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="web-ui")
        self._cache: OrderedDict[tuple, bytes] = OrderedDict()

    def run(self, request, build: Callable[[], Any]) -> bytes:
        return self._thread.submit(self._build, request, build).result()

    def run_beside(self, request, build: Callable[[], Any]) -> bytes:
        """In the thread of the caller; only for work that waits for another process or the smart home."""
        return self._build(request, build)

    def run_cached(self, request, key: Callable[[], tuple], build: Callable[[], Any]) -> bytes:
        return self._thread.submit(self._build_cached, request, key, build).result()

    def close(self) -> None:
        self._thread.shutdown(wait=False, cancel_futures=True)

    def run_raw(self, request, build: Callable[[], Any]) -> Any:
        """The result as it is (files), built in the same thread."""
        return self._thread.submit(self._build_raw, request, build).result()

    @staticmethod
    def _build_raw(request, build: Callable[[], Any]) -> Any:
        from ui.web.request import web_request

        with web_request(request):
            result = build()
        _return_free_memory()
        return result

    @staticmethod
    def _build(request, build: Callable[[], Any]) -> bytes:
        from ui.web.figure import plain
        from ui.web.request import web_request

        with web_request(request):
            text = json.dumps(plain(build()), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        packed = gzip.compress(text.encode("utf-8"), compresslevel=5, mtime=0)
        _return_free_memory()
        return packed

    def _build_cached(self, request, key: Callable[[], tuple], build: Callable[[], Any]) -> bytes:
        from ui.number_format import viewer_language
        from ui.s2_viewport import is_phone_request
        from ui.web.request import web_request

        with web_request(request):
            full_key = (key(), viewer_language(), is_phone_request())
        if full_key not in self._cache:
            self._cache[full_key] = self._build(request, build)
        self._cache.move_to_end(full_key)
        while len(self._cache) > CACHED_ANSWERS:
            self._cache.popitem(last=False)
        return self._cache[full_key]


class Handler(BaseHTTPRequestHandler):
    server_version = "Earnie"
    sys_version = ""
    timeout = 30
    builder: Builder

    def log_message(self, format: str, *args) -> None:  # noqa: A002 - signature of the base class
        logger.debug("web ui: " + format, *args)

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_ok():
            return
        url = urlsplit(self.path)
        if url.path in _STATIC:
            name, mime = _STATIC[url.path]
            self._send(200, gzip.compress((STATIC_DIR / name).read_bytes(), mtime=0), mime)
        elif url.path == "/plotly.min.js":
            self._send_plotly()
        else:
            self._answer(url.path, dict(parse_qsl(url.query)))

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_ok():
            return
        self._write(urlsplit(self.path).path)

    def _write(self, path: str) -> None:
        from ui.web import backend, backup, consumption, ehal_com, pack
        from ui.web.editor import client as editor

        jobs = {
            "/api/backend/job": backend.run_job,
            "/api/editor/file": editor.store_file,
            "/api/service/consumption": consumption.generate,
        }
        uploads = {"/api/backup/import": pack.import_config, "/api/support/full": backup.full_package}
        files = {
            "/api/support/config": backup.config_only_zip,
            "/api/ehal/export": ehal_com.export_zip,
            "/api/ehal/carrier": ehal_com.carrier_package,
        }
        large = {"/api/editor/run", "/api/editor/file", *uploads, *files}
        if path not in {"/api/input", *large, *jobs}:
            self._error(404, "Unbekannte Adresse.")
            return
        raw = self._read_body(MAX_UPLOAD_BYTES if path in large else MAX_BODY_BYTES)
        if raw is None:
            return
        if path == "/api/editor/run":
            self._guarded(lambda: editor.run(raw, self._request({}).headers))
            return
        if path in jobs:
            # Not in the builder thread: other pages go on while a search runs for minutes.
            self._guarded(lambda: self.builder.run_beside(self._request({}), lambda: jobs[path](raw)))
            return
        if path in files:
            self._send_built_file(lambda: files[path](raw))
            return
        if path in uploads:
            self._guarded(lambda: self.builder.run(self._request({}), lambda: uploads[path](raw)))
            return

        def build():
            from ui.web import payload

            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Eingabe ist kein JSON-Objekt.")
            return payload.change_input(body)

        self._guarded(lambda: self.builder.run(self._request({}), build))

    def _read_body(self, limit: int) -> bytes | None:
        """The input of a write; ``None`` when it was refused (the answer is sent)."""
        if self.headers.get(WRITE_HEADER) != "1":
            self._error(403, f"Header {WRITE_HEADER} fehlt.")
            return None
        length = self.headers.get("Content-Length") or ""
        if not length.isdecimal() or int(length) > limit:
            self.close_connection = True
            self._error(413, f"Eingabe ohne Länge oder größer als {limit // 1024} KB.")
            return None
        return self.rfile.read(int(length))

    # --- answers ----------------------------------------------------------------------------

    def _answer(self, path: str, params: dict[str, str]) -> None:
        from ui.web import backend, backup, devices, ehal_com, pack, payload, service, shell

        if path.startswith("/api/monitor/") and not is_expert():
            self._error(404, f"Den Monitor gibt es nur in der Expertenversion ({EXPERT_ENV}=1).")
            return
        if path == "/api/editor/component":
            self._send_component(params)
            return
        if path == "/api/backup/config.zip":
            self._send_built_file(pack.config_zip)
            return
        if path == "/api/support/package":
            self._send_package(params.get("name", ""))
            return
        plain_answers = {
            "/api/meta": shell.meta,
            "/api/notices": shell.notices,
            "/api/cockpit/live": payload.cockpit_live,
            "/api/cockpit/page": payload.cockpit_page,
            "/api/devices/page": devices.page,
            "/api/service/page": service.page,
            "/api/service/log": lambda: service.log(params),
            "/api/backup/page": backup.page,
            "/api/backend/page": backend.page,
            "/api/ehal/page": ehal_com.page,
            "/api/monitor/live": payload.monitor_live,
        }
        chart_answers = {
            "/api/cockpit/savings": payload.cockpit_savings,
            "/api/monitor/charts": payload.monitor_charts,
        }
        request = self._request(params)
        if path == "/api/ehal/live":
            self._guarded(lambda: self.builder.run_beside(request, ehal_com.live))
        elif path in plain_answers:
            self._guarded(lambda: self.builder.run(request, plain_answers[path]))
        elif path in chart_answers:
            self._guarded(lambda: self.builder.run_cached(
                request, lambda: (path, payload.charts_key(params)), lambda: chart_answers[path](params)
            ))
        else:
            self._error(404, "Unbekannte Adresse.")

    def _request(self, params: dict[str, str]):
        from ui.web.request import WebRequest

        headers = {name: self.headers.get(name) or "" for name in ("User-Agent", "Accept-Language")}
        return WebRequest(headers=headers, query_params=params)

    def _guarded(self, build: Callable[[], Any], send: Callable[[Any], None] | None = None) -> None:
        try:
            body = build()
        except (ValueError, OSError) as exc:
            logger.warning("web ui: %s: %s", self.path, exc)
            self._error(422, str(exc))
        except Exception:  # noqa: BLE001 - a page error must not reach the daemon; it is logged and shown
            logger.exception("web ui: %s failed", self.path)
            self._error(500, "Interner Fehler, Details stehen im Log.")
        else:
            (send or self._send_json)(body)

    def _send_component(self, params: dict[str, str]) -> None:
        """A part of an editor component as a file: the page may not run scripts from anywhere else."""
        from ui.web.editor import client as editor

        mime = {"js": "text/javascript", "css": "text/css", "html": "text/plain"}.get(params.get("part", ""))
        if mime is None:
            self._error(404, "Unbekannte Adresse.")
            return
        self._guarded(
            lambda: gzip.compress(editor.component(params.get("name", ""), params["part"]).encode("utf-8"), mtime=0),
            lambda body: self._send(200, body, f"{mime}; charset=utf-8"),
        )

    def _send_json(self, body: bytes) -> None:
        self._send(200, body, "application/json; charset=utf-8")

    def _send_built_file(self, build: Callable[[], tuple[str, bytes]]) -> None:
        def send(result: tuple[str, bytes]) -> None:
            name, data = result
            self.send_response(200)
            self._headers("application/zip" if name.endswith(".zip") else "text/yaml; charset=utf-8", len(data), "no-store")
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.end_headers()
            self.wfile.write(data)

        self._guarded(lambda: self.builder.run_raw(self._request({}), build), send)

    def _send_package(self, name: str) -> None:
        """Streamed from the file: a package with the whole history can be large."""
        from ui.web import backup

        def send(path: Path) -> None:
            with path.open("rb") as file:
                self.send_response(200)
                self._headers("application/zip", os.fstat(file.fileno()).st_size, "no-store")
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
                self.end_headers()
                shutil.copyfileobj(file, self.wfile)

        self._guarded(lambda: self.builder.run_raw(self._request({}), lambda: backup.package_path(name)), send)

    def _host_ok(self) -> bool:
        if is_local_host(self.headers.get("Host")) or is_home_assistant_ingress(self.client_address[0]):
            return True
        self._error(403, "Diese Adresse gehört nicht zum Heimnetz.")
        return False

    def _error(self, status: int, text: str) -> None:
        body = gzip.compress(json.dumps({"error": text}, ensure_ascii=False).encode("utf-8"), mtime=0)
        self._send(status, body, "application/json; charset=utf-8")

    def _send(self, status: int, gzipped: bytes, mime: str) -> None:
        self.send_response(status)
        self._headers(mime, len(gzipped), "no-store")
        self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(gzipped)

    def _send_plotly(self) -> None:
        """Streamed from the file: 4.7 MB that never lie in memory as a whole."""
        path = plotly_js_path()
        with path.open("rb") as file:
            self.send_response(200)
            self._headers("text/javascript; charset=utf-8", path.stat().st_size, "max-age=604800")
            self.end_headers()
            shutil.copyfileobj(file, self.wfile)

    def _headers(self, mime: str, length: int, cache: str) -> None:
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        for name, value in _SECURITY_HEADERS.items():
            self.send_header(name, value)


class WebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int, host: str, handler: type[Handler] = Handler) -> None:
        self.builder = Builder()
        super().__init__((host, port), type("BoundHandler", (handler,), {"builder": self.builder}))

    def handle_error(self, request, client_address) -> None:
        logger.debug("web ui: connection from %s ended", client_address, exc_info=True)

    def server_close(self) -> None:
        super().server_close()
        self.builder.close()
        from ui.web.editor.client import editor

        editor.stop()


def start_web_ui(port: int, *, host: str = "0.0.0.0") -> WebServer:
    """Listen in the background; the page modules load with the first request."""
    from ui import frontend

    frontend.select_web()
    plotly_js_path()
    is_expert()  # a wrong value stops the start, not the first request
    server = WebServer(port, host)
    threading.Thread(target=server.serve_forever, name="web-ui-http", daemon=True).start()
    logger.info("Web UI listening on %s:%s", host, server.server_address[1])
    return server


def start_configured_web_ui() -> WebServer | None:
    port = configured_port()
    return None if port is None else start_web_ui(port)
