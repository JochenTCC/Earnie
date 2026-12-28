# Support upload (encrypted support packages)

This page says what is sent when a support package is uploaded, how it is encrypted, and what the server keeps. German user text: [Betrieb – Support-Paket](../einrichtung/betrieb.md#support-paket-debug-dump).

## 1. Principles

- **Only on request:** nothing is uploaded automatically. A user sends one package, with an upload code from the support and after giving consent.
- **Encrypted at the sender:** the file is encrypted in Earnie or in the browser with the public key of the maintainer. The server holds only the encrypted file and cannot read it.
- **Short stay:** the server deletes an upload once it has been fetched, at the latest after 7 days.
- **No registration needed.**

## 2. Ways to upload

- Earnie: **Sichern & Übertragen → Support-Paket → An Earnie senden**. The section appears only in versions that carry the public key.
- Web page: `https://cloudserver.earnie-hems.com/upload`, for support packages, configurations and logs.

## 3. Upload code

- 12 characters in three groups, for example `XXXX-XXXX-XXXX`. Upper and lower case, spaces and dashes do not matter.
- Bound to one support case, with an expiry date (default 14 days), a maximum size (at most 200 MB) and a number of uploads (default 3). A refused or incomplete upload does not count.
- The server stores only a hash of the code.

## 4. Requests

Base: `https://cloudserver.earnie-hems.com`. Every answer is JSON.

### `POST /support/v1/check`

Asks whether an upload would be accepted. No body. A refusal during `POST /support/v1/uploads` can reach the sender as a broken connection; asking again gives the reason. Once the whole body was sent, only `consent_version` proves a refusal; any other answer leaves open whether the upload arrived.

| Header | Meaning |
|---|---|
| `X-Earnie-Upload-Code` | upload code |
| `X-Earnie-Size` | size of the encrypted file in bytes |
| `X-Earnie-Consent-Version` | version of the consent text (§6) |

Answer `200`: `{"expires_at": "…", "max_bytes": 209715200, "uploads_left": 3}`

### `POST /support/v1/uploads`

The body is the encrypted file, with `Content-Length`.

| Header | Meaning |
|---|---|
| `X-Earnie-Upload-Code` | upload code |
| `X-Earnie-Kind` | `dump` (support package), `pack` (configuration) or `log` |
| `X-Earnie-Sha256` | SHA-256 of the body, lower-case hex |
| `X-Earnie-Client-Version` | Earnie version, or `web/1` |
| `X-Earnie-Consent-Version` | version of the consent text (§6) |

Answer `201`: `{"upload_id": "20261227-100000-1a2b3c4d", "server_delete_after": "2027-01-03T09:00:00Z"}`

### Refusals

`{"error": "<reason>"}`

| Status | Reasons |
|---|---|
| 400 | `bad_request`, `consent_version`, `incomplete`, `not_encrypted`, `checksum` |
| 403 | `code_invalid`, `code_expired`, `code_exhausted`, `closed` |
| 413 | `too_large` |
| 429 | `rate_limited` |
| 503 | `storage_full` |

## 5. Encryption envelope v1

`EARNSUP1` (8 bytes) | ephemeral X25519 public key (32 bytes) | chunks

- **Key:** HKDF-SHA256 over the X25519 shared secret, 32 bytes; salt = ephemeral public key followed by the maintainer's public key (raw); info = `earnie-support-upload/v1`.
- **Chunks:** AES-256-GCM over 1 MiB of plaintext each (the last one may be shorter), 16-byte tag after each chunk, no additional data.
- **Nonce:** chunk number from 0 (11 bytes, big endian), then `1` for the last chunk, else `0`.
- **Plaintext:** length of the file name (2 bytes, big endian), file name (UTF-8), file.

The public key is `share/support/upload_pubkey.pem`.

## 6. Consent text, version 1

> Ich stimme zu, dass die Datei verschlüsselt an das Earnie-Projekt übertragen und zur Bearbeitung meiner Support-Anfrage ausgewertet wird. Sie kann Konfiguration, Lastprofile und Logs der Anlage enthalten. Auf dem Server in Österreich liegt sie höchstens 7 Tage und nur verschlüsselt; spätestens sechs Monate nach Abschluss der Anfrage wird sie überall gelöscht. Die Zustimmung ist freiwillig und jederzeit widerrufbar: E-Mail mit der Upload-ID an support@earnie-hems.com.

A changed text gets a new version number in Earnie, on the web page and on the server.

## 7. What the server keeps

- With the encrypted file, until it is deleted: upload ID, the first characters of the code's hash, the alias and issue number of the support case, time of arrival, size, checksum, kind, client version, consent version, deletion date.
- After the deletion: a log line with upload ID, alias, issue number, kind, size and time, without content.
- IP address and User-Agent are not logged or stored. The IP address is used in memory only, for rate limiting.
