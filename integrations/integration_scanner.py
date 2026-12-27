"""LAN discovery for smarthome backends (Loxone / Home Assistant / OpenEMS).

Suggestions only: nothing here writes config or connects to a backend.
See internal doc ``SB-Identification-Draft`` and internal doc ``smarthome-backend-page``.
"""
from __future__ import annotations

import http.client
import logging
import os
import socket
from dataclasses import dataclass, field
from typing import Literal, Sequence

logger = logging.getLogger(__name__)

BackendKind = Literal["loxone", "home_assistant", "openems"]
ScanMode = Literal["targeted", "full_passive", "full_active"]

_MDNS_HA_SERVICE_TYPE = "_home-assistant._tcp.local."
_SSDP_MULTICAST_ADDR = ("239.255.255.250", 1900)
_OPENEMS_PORTS: tuple[int, ...] = (8080, 8085)
_OPENEMS_FELIX_PATH = "/system/console"
_LAN_SUBNET_ENV = "EARNIE_LAN_SUBNET"
_DOCKER_BRIDGE_OCTET1 = 172
_DOCKER_BRIDGE_OCTET2_MIN = 16
_DOCKER_BRIDGE_OCTET2_MAX = 31


@dataclass(frozen=True)
class DiscoveredBackend:
    """One discovery hit. A suggestion — never auto-connected."""

    kind: BackendKind
    host: str
    method: Literal["mdns", "ssdp", "port_scan", "supervisor"]
    port: int | None = None
    name: str | None = None
    extra: dict = field(default_factory=dict)


# --- Home Assistant


def _ha_service_info_to_backend(info) -> DiscoveredBackend | None:
    addresses = list(getattr(info, "addresses", None) or [])
    if not addresses:
        return None
    host = socket.inet_ntoa(addresses[0])
    raw_props = getattr(info, "properties", None) or {}
    props: dict[str, str] = {}
    for key, value in raw_props.items():
        key_str = key.decode("utf-8", "replace") if isinstance(key, bytes) else str(key)
        if value is None:
            continue
        value_str = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
        props[key_str] = value_str
    name = props.get("location_name") or str(getattr(info, "name", "") or "").split(".")[0] or None
    return DiscoveredBackend(
        kind="home_assistant",
        host=host,
        method="mdns",
        port=getattr(info, "port", None),
        name=name,
        extra={
            "base_url": props.get("base_url"),
            "internal_url": props.get("internal_url"),
            "uuid": props.get("uuid"),
            "version": props.get("version"),
        },
    )


def discover_home_assistant(*, timeout_sec: float = 4.0) -> list[DiscoveredBackend]:
    """Discover HA: Supervisor Core proxy first (add-on), then mDNS."""
    from integrations.ha_supervisor import discover_home_assistant_via_supervisor

    via_supervisor = discover_home_assistant_via_supervisor(
        timeout_sec=min(timeout_sec, 3.0)
    )
    if via_supervisor:
        return via_supervisor

    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError as exc:
        logger.warning(
            "Home Assistant mDNS discovery unavailable (missing optional dependency zeroconf): %s",
            exc,
        )
        return []

    found: list[DiscoveredBackend] = []

    class _Listener:
        def add_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
            info = zc.get_service_info(service_type, name)
            if info is None:
                return
            backend = _ha_service_info_to_backend(info)
            if backend is not None:
                found.append(backend)

        def remove_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
            return None

        def update_service(self, zc: Zeroconf, service_type: str, name: str) -> None:
            return None

    zc = None
    try:
        zc = Zeroconf()
        ServiceBrowser(zc, _MDNS_HA_SERVICE_TYPE, _Listener())
        import time

        time.sleep(timeout_sec)
    except OSError as exc:
        logger.warning("Home Assistant mDNS discovery failed: %s", exc)
    finally:
        if zc is not None:
            zc.close()

    by_host = {backend.host: backend for backend in found}
    return list(by_host.values())


# --- Loxone SSDP

_SSDP_REQUEST = (
    "M-SEARCH * HTTP/1.1\r\n"
    "HOST: 239.255.255.250:1900\r\n"
    'MAN: "ssdp:discover"\r\n'
    "MX: 2\r\n"
    "ST: ssdp:all\r\n"
    "\r\n"
).encode("utf-8")


def _parse_ssdp_headers(raw: bytes) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in raw.decode("utf-8", "replace").split("\r\n")[1:]:
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        headers[key.strip().lower()] = value.strip()
    return headers


def _ssdp_response_to_backend(host: str, headers: dict[str, str]) -> DiscoveredBackend | None:
    server = headers.get("server", "")
    if "loxone" not in server.lower():
        return None
    location = headers.get("location", "")
    port = 80
    if location:
        try:
            port = int(location.split("://", 1)[-1].split("/", 1)[0].split(":")[1])
        except (IndexError, ValueError):
            port = 80
    name = server.replace("UPnP/1.0", "").strip() or None
    return DiscoveredBackend(
        kind="loxone",
        host=host,
        method="ssdp",
        port=port,
        name=name,
        extra={"location": location or None, "server": server},
    )


def _bind_ssdp_socket(sock: socket.socket) -> str | None:
    local_ip = local_ipv4_address()
    if not local_ip:
        return None
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except OSError:
        pass
    try:
        sock.bind((local_ip, 0))
    except OSError as exc:
        logger.warning("Loxone SSDP bind to %s failed: %s", local_ip, exc)
        return None
    try:
        sock.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_MULTICAST_IF,
            socket.inet_aton(local_ip),
        )
    except OSError:
        pass
    return local_ip


def discover_loxone(*, timeout_sec: float = 3.0) -> list[DiscoveredBackend]:
    """Loxone Miniservers found on the LAN; empty when none or on a socket error."""
    import time

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(min(0.4, timeout_sec))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    found: dict[str, DiscoveredBackend] = {}
    try:
        _bind_ssdp_socket(sock)
        sock.sendto(_SSDP_REQUEST, _SSDP_MULTICAST_ADDR)
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            backend = _ssdp_response_to_backend(addr[0], _parse_ssdp_headers(data))
            if backend is not None:
                found[backend.host] = backend
    except OSError as exc:
        logger.warning("Loxone SSDP discovery failed: %s", exc)
    finally:
        sock.close()
    return list(found.values())


# --- OpenEMS port scan


def _looks_like_felix_console(headers: dict[str, str], body: str) -> bool:
    www_auth = headers.get("www-authenticate", "")
    if "felix" in www_auth.lower():
        return True
    if "felix" in body.lower():
        return True
    return False


def _probe_felix_console(host: str, port: int, *, timeout_sec: float) -> bool:
    conn = http.client.HTTPConnection(host, port, timeout=timeout_sec)
    try:
        conn.request("GET", _OPENEMS_FELIX_PATH)
        response = conn.getresponse()
        body = response.read(4096).decode("utf-8", "replace")
        headers = {k.lower(): v for k, v in response.getheaders()}
        return _looks_like_felix_console(headers, body)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def _tcp_port_open(host: str, port: int, *, timeout_sec: float) -> bool:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_sec)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def is_docker_bridge_ipv4(ip: str) -> bool:
    """True for addresses in ``172.16.0.0/12`` (Docker / hassio typical ranges)."""
    parts = str(ip or "").strip().split(".")
    if len(parts) != 4:
        return False
    try:
        first, second = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return (
        first == _DOCKER_BRIDGE_OCTET1
        and _DOCKER_BRIDGE_OCTET2_MIN <= second <= _DOCKER_BRIDGE_OCTET2_MAX
    )


def local_ipv4_address() -> str | None:
    """Best-effort local IPv4 address, or None."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))
        return str(probe.getsockname()[0] or "") or None
    except OSError:
        return None
    finally:
        probe.close()


def hosts_from_ipv4_prefix(prefix: str, *, exclude_ip: str | None = None) -> list[str]:
    """Expand ``a.b.c`` to ``a.b.c.1``–``.254``, optionally excluding one host."""
    base = str(prefix or "").strip().rstrip(".")
    parts = base.split(".")
    if len(parts) != 3:
        return []
    try:
        if not all(0 <= int(p) <= 255 for p in parts):
            return []
    except ValueError:
        return []
    skip = str(exclude_ip or "").strip()
    return [f"{base}.{i}" for i in range(1, 255) if f"{base}.{i}" != skip]


def parse_lan_subnet_cidr(cidr: str) -> str | None:
    """Return ``a.b.c`` prefix for a ``/24`` CIDR (``a.b.c.0/24`` or ``a.b.c.N/24``)."""
    raw = str(cidr or "").strip()
    if "/" not in raw:
        return None
    addr, _, mask = raw.partition("/")
    if mask.strip() != "24":
        return None
    parts = addr.strip().split(".")
    if len(parts) != 4:
        return None
    try:
        if not all(0 <= int(p) <= 255 for p in parts):
            return None
    except ValueError:
        return None
    return ".".join(parts[:3])


def configured_lan_subnet() -> str:
    return str(os.environ.get(_LAN_SUBNET_ENV) or "").strip()


def is_bridge_network_without_lan_subnet() -> bool:
    """True when the process IP looks like Docker and no ``EARNIE_LAN_SUBNET`` is set."""
    if configured_lan_subnet():
        return False
    ip = local_ipv4_address()
    return bool(ip and is_docker_bridge_ipv4(ip))


def resolve_scan_hosts() -> list[str] | None:
    """Hosts for an active LAN scan; None in a Docker network without LAN subnet; [] without local IP."""
    from_env = parse_lan_subnet_cidr(configured_lan_subnet())
    if from_env:
        return hosts_from_ipv4_prefix(from_env)

    from integrations.ha_supervisor import supervisor_host_lan_ipv4

    host_ip = supervisor_host_lan_ipv4()
    if host_ip and not is_docker_bridge_ipv4(host_ip):
        prefix = ".".join(host_ip.split(".")[:3])
        return hosts_from_ipv4_prefix(prefix, exclude_ip=host_ip)

    local_ip = local_ipv4_address()
    if not local_ip:
        return []
    if is_docker_bridge_ipv4(local_ip):
        return None
    prefix = ".".join(local_ip.split(".")[:3])
    return hosts_from_ipv4_prefix(prefix, exclude_ip=local_ip)


def local_ipv4_hosts_for_scan(*, subnet_size: int = 24) -> list[str]:
    """Hosts of the local /24 without the own IP; [] without IP; other sizes raise."""
    if subnet_size != 24:
        raise ValueError("only /24 is supported for now")
    local_ip = local_ipv4_address()
    if not local_ip:
        return []
    prefix = ".".join(local_ip.split(".")[:3])
    return hosts_from_ipv4_prefix(prefix, exclude_ip=local_ip)


def discover_openems(
    hosts: Sequence[str] | None = None,
    *,
    timeout_sec: float = 0.5,
) -> list[DiscoveredBackend]:
    """OpenEMS hits of a TCP scan (ports 8080/8085, opt-in); [] when there are no hosts to scan."""
    if hosts is not None:
        candidates = list(hosts)
    else:
        resolved = resolve_scan_hosts()
        if resolved is None:
            logger.info(
                "OpenEMS scan skipped: container IP is in 172.16.0.0/12 and "
                "%s is unset — set a LAN CIDR (e.g. 192.168.1.0/24) first",
                _LAN_SUBNET_ENV,
            )
            return []
        candidates = resolved
    found: list[DiscoveredBackend] = []
    for host in candidates:
        open_ports = [
            port
            for port in _OPENEMS_PORTS
            if _tcp_port_open(host, port, timeout_sec=timeout_sec)
        ]
        if not open_ports:
            continue
        felix_confirmed = 8080 in open_ports and _probe_felix_console(
            host, 8080, timeout_sec=timeout_sec
        )
        found.append(
            DiscoveredBackend(
                kind="openems",
                host=host,
                method="port_scan",
                port=8080 if 8080 in open_ports else open_ports[0],
                name=None,
                extra={"open_ports": open_ports, "felix_console_confirmed": felix_confirmed},
            )
        )
    return found


# --- Dispatch


def scan_for_backends(
    mode: ScanMode = "full_passive",
    *,
    only_kinds: Sequence[BackendKind] | None = None,
    timeout_sec: float | None = None,
) -> list[DiscoveredBackend]:
    """Hits for ``mode`` ``targeted``, ``full_passive`` or ``full_active`` (adds OpenEMS; needs consent)."""
    from runtime_store.shadow.hooks import assert_not_shadow_backend

    assert_not_shadow_backend("integration_scanner")
    kinds = set(only_kinds) if only_kinds else None
    run_ha = kinds is None or "home_assistant" in kinds
    run_loxone = kinds is None or "loxone" in kinds
    run_openems = mode == "full_active" and (kinds is None or "openems" in kinds)

    results: list[DiscoveredBackend] = []
    if run_ha:
        kwargs = {"timeout_sec": timeout_sec} if timeout_sec is not None else {}
        results.extend(discover_home_assistant(**kwargs))
    if run_loxone:
        kwargs = {"timeout_sec": timeout_sec} if timeout_sec is not None else {}
        results.extend(discover_loxone(**kwargs))
    if run_openems:
        kwargs = {"timeout_sec": timeout_sec} if timeout_sec is not None else {}
        results.extend(discover_openems(**kwargs))
    return results
