# Opt-in usage ping (installation statistics)

This page says what the usage ping sends, when, and what the server keeps. German user text: [Betrieb – Nutzungsstatistik](../einrichtung/betrieb.md#nutzungsstatistik).

## 1. Goal

Count active Earnie installations per day, with the least data possible. Strictly opt-in, revocable at any time, no effect on optimisation if the ping fails or is disabled.

Not a goal: usage analytics, feature tracking, error reporting, any per-user profile.

## 2. Principles

- **Opt-in:** consent is `unset` (never asked), `on` or `off`. Only `on` sends.
- **Kill switch:** the environment variable `EARNIE_USAGE_PING=off` overrides the consent.
- **Data minimisation:** the payload is a fixed list of keys (§4). No free text, no configuration content, no prices, no locations, no device names.
- **No effect on operation:** a failed ping is logged and never affects the optimisation.
- **Transparency:** the UI shows the exact JSON that would be sent („Was wird gesendet?“).
- **Cloud demo:** the demo sends no installation ping and asks for no consent. It counts sessions instead, see §4.

## 3. Consent, ID and timing

- Earnie asks once, when the Szenario-Explorer is opened for the first time (in installations without the Szenario-Explorer: the Szenarienkonfigurator).
- Consent can be changed at any time under **Optimierer-Dienst**, or with the optional option `usage_ping` of the Home Assistant add-on.
- The installation ID is a random UUIDv4, created on opt-in and deleted on opt-out. It is not derived from the hardware.
- Earnie sends at most one successful ping per UTC day. It sends again on the same day after a Scenario Explorer calculation or when the Earnie-Points change. After a failure it retries after an hour at the earliest.
- State file: `runtime/usage_ping.json`.
- Endpoint: `POST https://cloudserver.earnie-hems.com/ping`.

## 4. Payload

### Schema v1

```json
{"v": 1, "id": "<uuid4>", "app_version": "2.7.0", "context": "homeassistant_addon", "stage": "explorer"}
```

| Key | Meaning |
|---|---|
| `v` | schema version |
| `id` | random installation ID |
| `app_version` | Earnie version |
| `context` | `loxberry`, `homeassistant_addon` or `manual` |
| `stage` | highest stage reached: `explorer` (Scenario Explorer opened) or `live` (first successful live cycle) |

The client sends exactly these keys. The date comes from the server (UTC).

### Schema v2 (Earnie-Points)

```json
{"v": 2, "id": "<uuid4>", "app_version": "2.7.0", "context": "homeassistant_addon", "stage": "live", "points": 5, "points_v": 3}
```

- Sent only when `stage` is `live` and the points of the live plant could be calculated; otherwise v1.
- `points` is the total of the [Earnie-Points](earnie-points.md) (integer, 0–99), `points_v` the version of the rule (integer, 1–999). The breakdown and a tariff name are not sent.

### Cloud demo session counter

A new browser session of the cloud demo sends exactly `{"v": 1}` to `POST /demo-session`: no ID, no app version. The request comes from the demo server, so the receiver never sees the visitor's IP address. The welcome note of the demo says so. `EARNIE_USAGE_PING=off` stops it too.

## 5. What the server keeps

- Requests that do not match a schema or are too large are rejected.
- IP address and User-Agent are not logged or stored. The IP address is used in memory only, for rate limiting.
- Installations are counted once per UTC day with a hash of the ID and a random salt. The salt is discarded at the end of the day, so days cannot be linked.
- Only daily totals are stored: installations, stages, install contexts, versions, a histogram of the points, demo sessions.

## 6. Privacy

- Legal basis: consent (Art. 6(1)(a) GDPR).
- The server is a rented VPS at **easyname** in **Austria**.
- German privacy text: [Betrieb – Nutzungsstatistik](../einrichtung/betrieb.md#nutzungsstatistik).
