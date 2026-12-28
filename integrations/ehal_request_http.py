"""Hub → Earnie HTTP: request optimize, status.json, telemetry push."""
from __future__ import annotations

import hmac
import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable
from urllib.parse import parse_qs, unquote, urlparse

logger = logging.getLogger(__name__)

REQUEST_OPTIMIZE_PATH = "/ehal/loxone/request_optimize"
COCKPIT_CHANGED_PATH = "/ehal/cockpit/changed"
COCKPIT_QUIET_SEC = 10.0
STATUS_PATH = "/ehal/loxone/status.json"
STATUS_PATH_CANONICAL = "/ehal/status.json"
_STATUS_PATHS = frozenset(
    {
        STATUS_PATH.rstrip("/"),
        STATUS_PATH,
        STATUS_PATH_CANONICAL.rstrip("/"),
        STATUS_PATH_CANONICAL,
    }
)
TELEMETRY_PREFIX = "/ehal/telemetry/"
PUSH_TOKEN_ENV = "EARNIE_PUSH_TOKEN"
PUSH_TOKEN_ENV_LEGACY = "EARNIE_PILOT_PUSH_TOKEN"
PUSH_TOKEN_HEADER = "X-Earnie-Token"


def push_token() -> str:
    """``EARNIE_PUSH_TOKEN``, else ``EARNIE_PILOT_PUSH_TOKEN``, else ``""``."""
    return str(
        os.getenv(PUSH_TOKEN_ENV) or os.getenv(PUSH_TOKEN_ENV_LEGACY) or ""
    ).strip()


TOKEN_PATH_PREFIX = "/t/"


def split_token_prefix(raw_path: str) -> tuple[str | None, str]:
    """``/t/<token>/rest`` → (``token``, ``/rest``); other paths → (``None``, path)."""
    if not raw_path.startswith(TOKEN_PATH_PREFIX):
        return None, raw_path
    token, _, rest = raw_path[len(TOKEN_PATH_PREFIX):].partition("/")
    return unquote(token), "/" + rest


def match_telemetry_prefix(path: str) -> str | None:
    """Return the matched telemetry prefix, or None."""
    path_only = urlparse(path).path
    if path_only.startswith(TELEMETRY_PREFIX):
        return TELEMETRY_PREFIX
    return None


def _normalize_path(raw_path: str) -> str:
    path = urlparse(raw_path).path.rstrip("/") or "/"
    return path

_optimize_event = threading.Event()
_cockpit_lock = threading.Lock()
_cockpit_changed_at: float | None = None
_server: ThreadingHTTPServer | None = None
_server_local_only = False
_shadow_reported = False
_thread: threading.Thread | None = None
_lock = threading.Lock()


def optimize_request_event() -> threading.Event:
    return _optimize_event


def signal_optimize_request() -> None:
    _optimize_event.set()


def clear_optimize_request() -> None:
    _optimize_event.clear()


def consume_optimize_request() -> bool:
    """Return True once if a request was pending; clear the event."""
    if not _optimize_event.is_set():
        return False
    _optimize_event.clear()
    return True


def signal_cockpit_change(now: float | None = None) -> None:
    """Ask for one run ``COCKPIT_QUIET_SEC`` after the last call; ``now`` in monotonic seconds."""
    global _cockpit_changed_at
    with _cockpit_lock:
        _cockpit_changed_at = time.monotonic() if now is None else now


def clear_cockpit_change() -> None:
    global _cockpit_changed_at
    with _cockpit_lock:
        _cockpit_changed_at = None


def _consume_settled_cockpit_change(now: float) -> bool:
    global _cockpit_changed_at
    with _cockpit_lock:
        if _cockpit_changed_at is None or now - _cockpit_changed_at < COCKPIT_QUIET_SEC:
            return False
        _cockpit_changed_at = None
    _record_optimize_trigger()
    logger.info("Cockpit-Eingabe geändert — Optimierung wird vorzeitig angestoßen.")
    return True


def _record_optimize_trigger() -> None:
    try:
        from runtime_store.shadow.hooks import record_event

        record_event("trigger:request_optimize")
    except Exception:  # noqa: BLE001 — never fail the caller
        logger.exception("ehal_request_http: failed to record the optimize trigger")


class _LoxoneRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A003
        logger.debug("ehal_request_http: " + format, *args)

    def _record_peer(self, *, status_json: bool = False) -> None:
        try:
            from runtime_store.loxone_callback_status import record_loxone_callback

            peer = self.client_address[0] if self.client_address else ""
            record_loxone_callback(peer, status_json=status_json)
        except Exception:  # noqa: BLE001 — never fail the Miniserver callback path
            logger.exception("ehal_request_http: failed to record last callback")

    def do_GET(self) -> None:  # noqa: N802
        prefix_token, route = split_token_prefix(self.path)
        if prefix_token is not None:
            if match_telemetry_prefix(route) is not None:
                self._handle_telemetry_push(route, prefix_token)
            else:
                self.send_error(404)
            return
        path = _normalize_path(self.path)
        if path in _STATUS_PATHS:
            self._send_status_json()
            return
        if match_telemetry_prefix(self.path) is not None:
            self._handle_telemetry_push(self.path, None)
            return
        self.send_error(404)

    def _send_status_json(self) -> None:
        self._record_peer(status_json=True)
        from integrations.loxone_status_json import build_loxone_status_payload

        body = json.dumps(build_loxone_status_payload()).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_telemetry_push(self, route: str, prefix_token: str | None) -> None:
        expected = push_token()
        parsed = urlparse(route)
        matched = match_telemetry_prefix(parsed.path)
        if matched is None:
            self.send_error(404)
            return
        if expected:
            supplied = (
                self.headers.get(PUSH_TOKEN_HEADER)
                or prefix_token
                or (parse_qs(parsed.query).get("t") or [""])[0]
            )
            if not hmac.compare_digest(str(supplied).encode(), expected.encode()):
                self.send_error(401)
                return
        ehal_id, _, raw = unquote(parsed.path[len(matched):]).partition("/")
        from ehal.push_signals import HEARTBEAT_ID
        from runtime_store.ehal_push_inbox import record_push

        peer = self.client_address[0] if self.client_address else ""
        result = record_push(ehal_id, raw, peer)
        if result in ("ok", "new"):
            if ehal_id == HEARTBEAT_ID:
                self._record_peer()
            self.send_response(204)
            self.end_headers()
            return
        # bad_id / bad_raw → 400, full → 507
        self.send_error(507 if result == "full" else 400)

    def do_POST(self) -> None:  # noqa: N802
        path = _normalize_path(self.path)
        if path == COCKPIT_CHANGED_PATH:
            signal_cockpit_change()
            self.send_response(204)
            self.end_headers()
            return
        if path == REQUEST_OPTIMIZE_PATH.rstrip("/") or path == REQUEST_OPTIMIZE_PATH:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(length)
            self._record_peer()
            accept_optimize_request(self.client_address[0] if self.client_address else "")
            self.send_response(204)
            self.end_headers()
            return
        self.send_error(404)


class _LocalRequestHandler(_LoxoneRequestHandler):
    def _record_peer(self, *, status_json: bool = False) -> None:
        del status_json

    def do_GET(self) -> None:  # noqa: N802
        logger.warning(
            "HTTP %s abgelehnt: Mit dem Backend MQTT nimmt Earnie Signale nur über den Broker an.",
            _normalize_path(self.path),
        )
        self.send_error(409, "MQTT backend: signals only over the broker")


def accept_optimize_request(peer: str) -> None:
    """Queue one early run and note the receipt of ``request_optimize``."""
    signal_optimize_request()
    try:
        from ehal.push_signals import REQUEST_OPTIMIZE_ID
        from runtime_store.ehal_push_inbox import record_push

        record_push(REQUEST_OPTIMIZE_ID, "1", peer)
    except Exception:  # noqa: BLE001 — never fail the hub callback path
        logger.exception("ehal_request_http: failed to record request_optimize")
    _record_optimize_trigger()
    logger.info("Earnie_Request_Optimize received — early optimize queued.")


def start_ehal_request_http(
    port: int,
    *,
    host: str = "0.0.0.0",
    local_requests_only: bool = False,
) -> ThreadingHTTPServer:
    """Listener thread; ``local_requests_only``: run requests of this device; None in Shadow mode."""
    from runtime_store.shadow.mode import is_shadow_mode

    global _server, _server_local_only, _shadow_reported, _thread
    if is_shadow_mode():
        if not _shadow_reported:
            _shadow_reported = True
            logger.info(
                "Shadow Mode: EHAL request HTTP listener not started (port %s)",
                port,
            )
        return None  # type: ignore[return-value]
    if _server is not None and _server_local_only != local_requests_only:
        stop_ehal_request_http()
    if local_requests_only:
        host = "127.0.0.1"
    handler = _LocalRequestHandler if local_requests_only else _LoxoneRequestHandler
    with _lock:
        if _server is not None:
            return _server
        server = ThreadingHTTPServer((host, int(port)), handler)
        thread = threading.Thread(
            target=server.serve_forever,
            name="ehal-request-http",
            daemon=True,
        )
        thread.start()
        _server = server
        _server_local_only = local_requests_only
        _thread = thread
        if local_requests_only:
            logger.info("HTTP listener on %s:%s takes only run requests of the UI.", host, port)
            return server
        logger.info(
            "EHAL request HTTP listening on %s:%s (%s, %s, %s)",
            host,
            port,
            REQUEST_OPTIMIZE_PATH,
            STATUS_PATH,
            STATUS_PATH_CANONICAL,
        )
        return server


def stop_ehal_request_http() -> None:
    """Stop listener (tests)."""
    global _server, _thread
    with _lock:
        server = _server
        _server = None
        _thread = None
    if server is not None:
        server.shutdown()
        server.server_close()


def _run_on_poll(on_poll: Callable[[], None] | None) -> None:
    if on_poll is None:
        return
    try:
        on_poll()
    except Exception:  # noqa: BLE001 — wait loop must not die on poll hooks
        logger.exception("wait_for_optimize_or_timeout: on_poll failed")


def _clear_fired_event(ev: threading.Event, *, own_event: bool) -> None:
    if own_event:
        ev.clear()
    else:
        clear_optimize_request()


def _stop_requested(stop_fn: Callable[[], bool] | None) -> bool:
    return stop_fn is not None and stop_fn()


def wait_for_optimize_or_timeout(
    total_wait_sec: float,
    *,
    poll_interval_sec: float = 1.0,
    sleep_fn: Callable[[float], None] | None = None,
    event: threading.Event | None = None,
    on_poll: Callable[[], None] | None = None,
    clock_fn: Callable[[], float] | None = None,
    stop_fn: Callable[[], bool] | None = None,
) -> bool:
    """Wait for timeout, optimize request or settled Cockpit change; False on timeout or ``stop_fn``."""
    sleep = sleep_fn or time.sleep
    clock = clock_fn or time.monotonic
    ev = event if event is not None else _optimize_event
    if float(total_wait_sec) <= 0:
        clear_cockpit_change()
        return consume_optimize_request() if event is None else ev.is_set()

    deadline = clock() + float(total_wait_sec)
    poll = max(0.2, float(poll_interval_sec))
    while True:
        _run_on_poll(on_poll)
        if ev.is_set():
            _clear_fired_event(ev, own_event=event is not None)
            clear_cockpit_change()
            return True
        if _stop_requested(stop_fn):
            clear_cockpit_change()
            return False
        if _consume_settled_cockpit_change(clock()):
            return True
        remaining = deadline - clock()
        if remaining <= 0:
            clear_cockpit_change()
            return False
        sleep(min(poll, remaining))


start_loxone_request_http = start_ehal_request_http
stop_loxone_request_http = stop_ehal_request_http
