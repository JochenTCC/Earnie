"""Prepare the folder of the MQTT lab: ``python -m scripts.mqtt_lab [--dir mqtt_lab]``.

Writes the broker files, the simulated house and the Earnie configuration with new passwords.
Then start ``docker/compose/mqtt-lab.yml``; guide: ``docs/entwicklung/mqtt-lab-setup.md``.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import logger_config

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "house_sim" / "mqtt_lab"
_ITERATIONS = 1000
_HISTORY_DAYS = 365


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


def prepare(target: Path) -> None:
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


def main(argv: list[str] | None = None) -> int:
    logger_config.configure_utf8_stdio()
    parser = argparse.ArgumentParser(prog="python -m scripts.mqtt_lab", description=__doc__)
    parser.add_argument("--dir", type=Path, default=ROOT / "mqtt_lab", help="folder of the lab")
    target = parser.parse_args(argv).dir.resolve()
    try:
        prepare(target)
    except FileExistsError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"MQTT lab prepared in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
