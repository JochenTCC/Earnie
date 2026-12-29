"""Prepare the folder of the MQTT lab: ``python -m scripts.mqtt_lab [--dir mqtt_lab] [--tls]``.

Writes the broker files, the simulated house and the Earnie configuration with new passwords.
Then start ``docker/compose/mqtt-lab.yml``; guide: ``docs/entwicklung/mqtt-lab-setup.md``.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import ipaddress
import json
import secrets
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import logger_config
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "house_sim" / "mqtt_lab"
_ITERATIONS = 100_000
_HISTORY_DAYS = 365
_CERTIFICATE_DAYS = 365
TLS_PORT = 8883
CA_FILENAME = "broker-ca.crt"
_TLS_LISTENER = f"""
listener {TLS_PORT}
certfile /mosquitto/config/server.crt
keyfile /mosquitto/config/server.key
"""


def mosquitto_password_line(user: str, password: str) -> str:
    """Line of a Mosquitto password file (PBKDF2-SHA512, type 7)."""
    salt = secrets.token_bytes(12)
    digest = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, _ITERATIONS)
    encoded = (base64.b64encode(part).decode() for part in (salt, digest))
    return f"{user}:$7${_ITERATIONS}${'$'.join(encoded)}\n"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _write_consumption(runtime: Path, load_w_by_hour: list[float], today: date) -> None:
    kw = [round(load_w / 1000, 3) for load_w in load_w_by_hour]
    first = datetime(today.year, today.month, today.day) - timedelta(days=_HISTORY_DAYS)
    history = ["timestamp;total_kw;baseload_kw;pv_kw;source"]
    for hour in range(24 * _HISTORY_DAYS):
        moment = first + timedelta(hours=hour)
        load = kw[moment.hour]
        history.append(f"{moment:%Y-%m-%d %H:%M:%S};{load};{load};0.0;synthetic")
    _write(runtime / "cons_data.csv", "\n".join(history) + "\n")
    profile = ["Month;Weekday;Hour;Consumption"]
    profile += [
        f"{month};{weekday};{hour};{kw[hour]}"
        for month in range(1, 13) for weekday in range(7) for hour in range(24)
    ]
    for name in ("consumption_profiles.csv", "total_consumption_profiles.csv"):
        _write(runtime / name, "\n".join(profile) + "\n")


def self_signed_certificate() -> tuple[bytes, bytes]:
    """New certificate for the broker of the lab and its private key (PEM)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Earnie MQTT lab")])
    now = datetime.now(timezone.utc)
    hosts = [
        x509.DNSName("broker"), x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    usage = x509.KeyUsage(True, False, False, False, False, True, True, False, False)
    certificate = (
        x509.CertificateBuilder(name, name, key.public_key(), x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=_CERTIFICATE_DAYS))
        .add_extension(x509.SubjectAlternativeName(hosts), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(usage, critical=True)
        .sign(key, hashes.SHA256())
    )
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    return certificate.public_bytes(serialization.Encoding.PEM), private


def _use_tls(target: Path) -> None:
    certificate, key = self_signed_certificate()
    (target / "broker" / "server.crt").write_bytes(certificate)
    (target / "broker" / "server.key").write_bytes(key)
    (target / "config" / CA_FILENAME).write_bytes(certificate)
    conf = target / "broker" / "mosquitto.conf"
    _write(conf, conf.read_text(encoding="utf-8") + _TLS_LISTENER)
    path = target / "config" / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["ehal"]["mqtt"].update(port=TLS_PORT, tls=True, ca_file=CA_FILENAME)
    _write(path, json.dumps(config, indent=2, ensure_ascii=False) + "\n")


def prepare(target: Path, *, tls: bool = False) -> None:
    """Create the lab folder; ``FileExistsError`` when the target is in use."""
    if target.exists() and not (target.is_dir() and not any(target.iterdir())):
        raise FileExistsError(f"{target} is not empty; nothing was changed. Name a new folder with --dir")
    _write(target / ".gitignore", "*\n")
    logins = {"earnie": secrets.token_urlsafe(18), "smarthome": secrets.token_urlsafe(18)}
    (target / "broker").mkdir(parents=True)
    for name in ("mosquitto.conf", "acl"):
        shutil.copyfile(TEMPLATE / name, target / "broker" / name)
    _write(
        target / "broker" / "passwd",
        "".join(mosquitto_password_line(user, password) for user, password in logins.items()),
    )
    _write(target / "house.env", f"HOUSE_SIM_MQTT_PASSWORD={logins['smarthome']}\n")
    shutil.copyfile(TEMPLATE / "house.json", target / "house.json")
    shutil.copytree(TEMPLATE / "earnie", target / "config")
    (target / "config" / "config.template.json").rename(target / "config" / "config.json")
    _write(
        target / "config" / ".env",
        f"EARNIE_MQTT_USER=earnie\nEARNIE_MQTT_PASSWORD={logins['earnie']}\n",
    )
    settings = {"silent_mode": False, "mqtt_setpoints_confirmed": True}
    _write(target / "runtime" / "local_settings.json", json.dumps(settings, indent=2) + "\n")
    house = json.loads((target / "house.json").read_text(encoding="utf-8"))
    _write_consumption(
        target / "runtime", house["true_plant"]["load_w_by_hour"], datetime.now().date()
    )
    if tls:
        _use_tls(target)


def main(argv: list[str] | None = None) -> int:
    logger_config.configure_utf8_stdio()
    parser = argparse.ArgumentParser(prog="python -m scripts.mqtt_lab", description=__doc__)
    parser.add_argument("--dir", type=Path, default=ROOT / "mqtt_lab", help="folder of the lab")
    parser.add_argument("--tls", action="store_true", help="Earnie connects with TLS (new certificate)")
    args = parser.parse_args(argv)
    target = args.dir.resolve()
    try:
        prepare(target, tls=args.tls)
    except FileExistsError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"MQTT lab prepared in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
