"""User messages for refused or failed requests to the support server."""
from __future__ import annotations

_ERROR_TEXTS = {
    "code_invalid": "Der Upload-Code ist nicht gültig. Bitte die Eingabe prüfen.",
    "code_expired": "Der Upload-Code ist abgelaufen. Der Support schickt gerne einen neuen.",
    "code_exhausted": "Der Upload-Code ist aufgebraucht. Der Support schickt gerne einen neuen.",
    "too_large": "Das Paket ist zu groß für diesen Upload-Code.",
    "http_413": "Das Paket ist zu groß für den Upload.",
    "rate_limited": "Zu viele Versuche. Bitte in 10 Minuten erneut versuchen.",
    "consent_version": "Der Zustimmungstext hat sich geändert. Bitte Earnie aktualisieren.",
    "storage_full": "Der Server nimmt gerade keine Pakete an. Bitte später erneut versuchen.",
    "install_unknown": "Diese Anlage ist beim Support nicht registriert. Bitte einen Upload-Code eingeben.",
    "install_pending": "Die Registrierung ist noch nicht bestätigt. Bitte einen Upload-Code eingeben.",
    "install_revoked": "Die Registrierung dieser Anlage ist gesperrt. Bitte einen Upload-Code eingeben.",
    "install_limit": "Heute wurden schon fünf Pakete ohne Code gesendet. Bitte morgen erneut senden.",
    "registrations_full": "Der Server nimmt gerade keine Registrierungen an. Bitte später erneut versuchen.",
    "clock": "Datum oder Uhrzeit dieses Geräts stimmen nicht. Bitte prüfen und erneut versuchen.",
    "signature": "Der Server konnte die Signatur dieser Anlage nicht prüfen. Bitte Earnie aktualisieren.",
    "entitlement": "Die Bestätigung des Servers ist ungültig. Bitte beim Support melden.",
    "checksum": "Das Paket kam beschädigt an. Bitte erneut senden.",
    "incomplete": "Die Übertragung wurde abgebrochen. Bitte erneut senden.",
    "closed": "Der Support-Upload ist derzeit nicht geöffnet.",
    "unconfirmed": (
        "Die Verbindung brach nach dem Senden ab. Das Paket ist möglicherweise angekommen; "
        "bitte beim Support nachfragen oder erneut senden."
    ),
    "certificate": (
        "Die sichere Verbindung zum Server kam nicht zustande (Zertifikat). "
        "Bitte Datum und Uhrzeit des Geräts prüfen."
    ),
    "offline": "Der Server ist nicht erreichbar. Bitte die Internetverbindung prüfen und erneut senden.",
}


def error_text(code: str) -> str:
    """User message for a refused or failed upload."""
    return _ERROR_TEXTS.get(code, f"Der Server hat die Anfrage abgelehnt ({code}).")
