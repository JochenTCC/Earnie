"""MQTT 3.1.1 broker for tests: QoS 0/1, retained messages, last will, login, ACL on subscribe."""
from __future__ import annotations

import contextlib
import socket
import ssl
import struct
import threading
from dataclasses import dataclass, field

CONNECT, CONNACK, PUBLISH, PUBACK = 1, 2, 3, 4
SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 12, 13, 14
ACCEPTED, BAD_LOGIN, NOT_AUTHORIZED = 0, 4, 5


def topic_matches(pattern: str, topic: str) -> bool:
    want, have = pattern.split("/"), topic.split("/")
    for index, level in enumerate(want):
        if level == "#":
            return True
        if index >= len(have) or level not in ("+", have[index]):
            return False
    return len(want) == len(have)


def _text(data: bytes, at: int) -> tuple[str, int]:
    size = struct.unpack_from("!H", data, at)[0]
    return data[at + 2 : at + 2 + size].decode(), at + 2 + size


def _blob(data: bytes, at: int) -> tuple[bytes, int]:
    size = struct.unpack_from("!H", data, at)[0]
    return data[at + 2 : at + 2 + size], at + 2 + size


def _packet(kind: int, body: bytes, flags: int = 0) -> bytes:
    size, head = len(body), bytearray([kind << 4 | flags])
    while True:
        size, digit = divmod(size, 128)
        head.append(digit | (0x80 if size else 0))
        if not size:
            return bytes(head) + body


@dataclass
class _Client:
    sock: socket.socket
    client_id: str = ""
    filters: list[str] = field(default_factory=list)
    will: tuple[str, bytes, bool] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send(self, packet: bytes) -> None:
        with self.lock:
            self.sock.sendall(packet)


class TestBroker:
    """Listens on 127.0.0.1; ``login`` = (user, password) or None for open access."""

    __test__ = False

    def __init__(
        self,
        *,
        login: tuple[str, str] | None = None,
        denied: tuple[str, ...] = (),
        tls: ssl.SSLContext | None = None,
    ) -> None:
        self.login = login
        self.tls = tls
        self.denied = denied
        self.retained: dict[str, bytes] = {}
        self.published: list[tuple[str, bytes, bool, str]] = []
        self.confirms = True
        self.cuts_on: tuple[str, ...] = ()
        self.cuts_above: int | None = None
        self.cuts = 0
        self._clients: list[_Client] = []
        self._lock = threading.RLock()
        self._listener: socket.socket | None = None
        self.port = 0

    def start(self, port: int = 0) -> "TestBroker":
        listener = socket.socket()
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen()
        self._listener = listener
        self.port = listener.getsockname()[1]
        threading.Thread(target=self._accept, args=(listener,), daemon=True).start()
        return self

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            with contextlib.suppress(OSError):
                listener.shutdown(socket.SHUT_RDWR)
            listener.close()
        for client in list(self._clients):
            self.drop(client)

    def drop(self, client: _Client) -> None:
        try:
            client.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        client.sock.close()

    def drop_client(self, client_id: str) -> None:
        for client in list(self._clients):
            if client.client_id == client_id:
                self.drop(client)

    def client_ids(self) -> list[str]:
        with self._lock:
            return [client.client_id for client in self._clients]

    def topics_from(self, client_id: str) -> list[str]:
        return [topic for topic, _payload, _retain, sender in self.published if sender == client_id]

    def received(self, prefix: str) -> list[tuple[str, str, bool]]:
        """``(topic below prefix, payload, retain)`` of everything the installs published there."""
        return [
            (topic[len(prefix):], payload.decode(), retain)
            for topic, payload, retain, sender in list(self.published)
            if topic.startswith(prefix) and sender != "smarthome"
        ]

    def send(self, topic: str, payload: str | bytes, *, retain: bool = False) -> None:
        """Publish as a smarthome would."""
        data = payload.encode() if isinstance(payload, str) else payload
        self._route(topic, data, retain, "smarthome")

    # -- protocol

    def _accept(self, listener: socket.socket) -> None:
        while True:
            try:
                sock, _address = listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(_Client(sock),), daemon=True).start()

    def _serve(self, client: _Client) -> None:
        clean = False
        try:
            if self.tls is not None:
                client.sock = self.tls.wrap_socket(client.sock, server_side=True)
            while True:
                kind, flags, body = self._read(client.sock)
                if kind == DISCONNECT:
                    clean = True
                    return
                if not self._handle(client, kind, flags, body):
                    clean = True
                    return
        except (OSError, IndexError, struct.error):
            pass
        finally:
            with self._lock:
                if client in self._clients:
                    self._clients.remove(client)
            client.sock.close()
            if client.will is not None and not clean:
                self._route(*client.will, client.client_id)

    @staticmethod
    def _read(sock: socket.socket) -> tuple[int, int, bytes]:
        def exactly(count: int) -> bytes:
            data = b""
            while len(data) < count:
                part = sock.recv(count - len(data))
                if not part:
                    raise ConnectionError
                data += part
            return data

        head = exactly(1)[0]
        size = shift = 0
        while True:
            digit = exactly(1)[0]
            size |= (digit & 0x7F) << shift
            shift += 7
            if not digit & 0x80:
                break
        return head >> 4, head & 0x0F, exactly(size)

    def _handle(self, client: _Client, kind: int, flags: int, body: bytes) -> bool:
        if kind == CONNECT:
            return self._connect(client, body)
        if kind == PINGREQ:
            client.send(_packet(PINGRESP, b""))
        elif kind == SUBSCRIBE:
            self._subscribe(client, body)
        elif kind == PUBLISH:
            topic, at = _text(body, 0)
            too_large = self.cuts_above is not None and len(body) > self.cuts_above
            if too_large or any(topic_matches(pattern, topic) for pattern in self.cuts_on):
                self.cuts += 1
                raise ConnectionAbortedError(topic)
            if flags >> 1 & 3:
                if self.confirms:
                    client.send(_packet(PUBACK, body[at : at + 2]))
                at += 2
            self._route(topic, body[at:], bool(flags & 1), client.client_id)
        return True

    def _connect(self, client: _Client, body: bytes) -> bool:
        _name, at = _text(body, 0)
        flags = body[at + 1]
        at += 4
        client.client_id, at = _text(body, at)
        if flags & 0x04:
            will_topic, at = _text(body, at)
            will_payload, at = _blob(body, at)
            client.will = (will_topic, will_payload, bool(flags & 0x20))
        user = password = ""
        if flags & 0x80:
            user, at = _text(body, at)
        if flags & 0x40:
            password, at = _text(body, at)
        if self.login is not None and (user, password) != self.login:
            client.send(_packet(CONNACK, bytes([0, BAD_LOGIN if user else NOT_AUTHORIZED])))
            return False
        with self._lock:
            self._clients.append(client)
        client.send(_packet(CONNACK, bytes([0, ACCEPTED])))
        return True

    def _subscribe(self, client: _Client, body: bytes) -> None:
        at, granted, accepted = 2, bytearray(), []
        while at < len(body):
            pattern, at = _text(body, at)
            at += 1
            if pattern in self.denied:
                granted.append(0x80)
            else:
                granted.append(1)
                accepted.append(pattern)
        with self._lock:
            client.filters.extend(accepted)
            client.send(_packet(SUBACK, body[:2] + bytes(granted)))
            for topic, payload in self.retained.items():
                if any(topic_matches(pattern, topic) for pattern in accepted):
                    client.send(self._message(topic, payload, retain=True))

    def _route(self, topic: str, payload: bytes, retain: bool, sender: str) -> None:
        with self._lock:
            self.published.append((topic, payload, retain, sender))
            if retain and payload:
                self.retained[topic] = payload
            elif retain:
                self.retained.pop(topic, None)
            for client in list(self._clients):
                if any(topic_matches(pattern, topic) for pattern in client.filters):
                    try:
                        client.send(self._message(topic, payload, retain=False))
                    except OSError:
                        pass

    @staticmethod
    def _message(topic: str, payload: bytes, *, retain: bool) -> bytes:
        name = topic.encode()
        return _packet(PUBLISH, struct.pack("!H", len(name)) + name + payload, flags=int(retain))
