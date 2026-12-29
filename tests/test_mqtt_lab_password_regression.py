import base64
import hashlib

from scripts.mqtt_lab import mosquitto_password_line


def test_password_line_uses_strong_iteration_count():
    user, fields = mosquitto_password_line("earnie", "secret").strip().split(":")
    _, kind, iterations, salt, digest = fields.split("$")

    assert (user, kind) == ("earnie", "7")
    assert int(iterations) >= 100_000
    assert base64.b64decode(digest) == hashlib.pbkdf2_hmac(
        "sha512", b"secret", base64.b64decode(salt), int(iterations)
    )
