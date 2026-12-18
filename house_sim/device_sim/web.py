"""Web UI and script API of the device simulator.

``GET /`` page, ``GET /api/state`` snapshot, ``POST /api/events`` one event as JSON.
The page uses only this API. No login: bind it to a trusted network only.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .simulator import EventError, Simulator

_PAGE = Path(__file__).with_name("index.html")
_MAX_BODY = 10_000


class _Handler(BaseHTTPRequestHandler):
    server: "WebServer"

    def log_message(self, format: str, *args: object) -> None:
        """Quiet: the page polls every second."""

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, data: object) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def do_GET(self) -> None:
        if self.path == "/":
            self._send(200, _PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/state":
            self._send_json(200, self.server.simulator.snapshot())
        else:
            self._send_json(404, {"error": "not found"})

    def _read_body(self) -> bytes:
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= _MAX_BODY:
            raise EventError("body is empty or too large")
        return self.rfile.read(size)

    def _parse_event(self, body: bytes) -> object:
        # The JSON content type keeps other web sites from posting events silently.
        if self.headers.get_content_type() != "application/json":
            raise EventError("Content-Type: application/json expected")
        return json.loads(body)

    def do_POST(self) -> None:
        try:
            # Read first: a rejection with an unread body resets the connection on Windows.
            body = self._read_body()
            if self.path != "/api/events":
                self._send_json(404, {"error": "not found"})
                return
            self.server.simulator.trigger(self._parse_event(body))
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(200, {"ok": True})


class WebServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], simulator: Simulator) -> None:
        super().__init__(address, _Handler)
        self.simulator = simulator

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def start(self) -> None:
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
