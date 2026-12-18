"""Minimal Modbus TCP server (FC3, FC4, FC6, FC16) for simulated devices."""
from __future__ import annotations

import socketserver
import struct
import threading
import time
from typing import Callable, Mapping, Protocol

ILLEGAL_FUNCTION = 0x01
ILLEGAL_DATA_ADDRESS = 0x02
ILLEGAL_DATA_VALUE = 0x03
DEVICE_FAILURE = 0x04
GATEWAY_TARGET_FAILED = 0x0B

_MAX_READ = 125
_MAX_WRITE = 123


class ModbusError(Exception):
    """Answered to the client as a Modbus exception response."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


class RegisterUnit(Protocol):
    """One Modbus unit ID; addresses are the ones on the wire (0-based)."""

    def read(self, address: int, count: int) -> list[int]: ...

    def write(self, address: int, values: list[int]) -> None: ...


def _read_request(unit: RegisterUnit, pdu: bytes) -> bytes:
    if len(pdu) != 5:
        raise ModbusError(ILLEGAL_DATA_VALUE, "malformed read request")
    address, count = struct.unpack(">HH", pdu[1:5])
    if not 1 <= count <= _MAX_READ:
        raise ModbusError(ILLEGAL_DATA_VALUE, f"register count {count}")
    values = unit.read(address, count)
    return struct.pack(f">BB{count}H", pdu[0], 2 * count, *values)


def _write_single(unit: RegisterUnit, pdu: bytes) -> bytes:
    if len(pdu) != 5:
        raise ModbusError(ILLEGAL_DATA_VALUE, "malformed write request")
    address, value = struct.unpack(">HH", pdu[1:5])
    unit.write(address, [value])
    return pdu


def _write_multiple(unit: RegisterUnit, pdu: bytes) -> bytes:
    if len(pdu) < 6:
        raise ModbusError(ILLEGAL_DATA_VALUE, "malformed write request")
    address, count, size = struct.unpack(">HHB", pdu[1:6])
    if not 1 <= count <= _MAX_WRITE or size != 2 * count or len(pdu) != 6 + size:
        raise ModbusError(ILLEGAL_DATA_VALUE, "register count does not match the data")
    unit.write(address, list(struct.unpack(f">{count}H", pdu[6:])))
    return pdu[:5]


_HANDLERS: dict[int, Callable[[RegisterUnit, bytes], bytes]] = {
    3: _read_request,
    4: _read_request,
    6: _write_single,
    16: _write_multiple,
}


def handle_pdu(units: Mapping[int, RegisterUnit], unit_id: int, pdu: bytes) -> bytes:
    """Answer one request PDU; errors become exception responses."""
    function = pdu[0]
    try:
        unit = units.get(unit_id)
        if unit is None:
            raise ModbusError(GATEWAY_TARGET_FAILED, f"no device with unit ID {unit_id}")
        handler = _HANDLERS.get(function)
        if handler is None:
            raise ModbusError(ILLEGAL_FUNCTION, f"function {function}")
        return handler(unit, pdu)
    except ModbusError as exc:
        return bytes([function | 0x80, exc.code])


class _Handler(socketserver.BaseRequestHandler):
    server: "ModbusTcpServer"

    def _receive(self, size: int) -> bytes | None:
        data = b""
        while len(data) < size:
            chunk = self.request.recv(size - len(data))
            if not chunk:
                return None
            data += chunk
        return data

    def handle(self) -> None:
        try:
            while self._serve_one():
                pass
        except OSError:
            return  # client closed the connection

    def _serve_one(self) -> bool:
        header = self._receive(7)
        if header is None:
            return False
        transaction, protocol, length, unit_id = struct.unpack(">HHHB", header)
        if protocol != 0 or not 2 <= length <= 254:
            return False
        pdu = self._receive(length - 1)
        if pdu is None or not self.server.is_online():
            return False
        delay_s = self.server.response_delay_s()
        if delay_s > 0:
            time.sleep(delay_s)
        answer = handle_pdu(self.server.units, unit_id, pdu)
        self.request.sendall(
            struct.pack(">HHHB", transaction, 0, len(answer) + 1, unit_id) + answer
        )
        return True


class ModbusTcpServer(socketserver.ThreadingTCPServer):
    """Serves several unit IDs on one port.

    While ``is_online()`` is false every connection is closed without an answer,
    like a device that lost its network.
    """

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        units: Mapping[int, RegisterUnit],
        *,
        is_online: Callable[[], bool],
        response_delay_s: Callable[[], float],
    ) -> None:
        super().__init__(address, _Handler)
        self.units = units
        self.is_online = is_online
        self.response_delay_s = response_delay_s
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def start(self) -> None:
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
