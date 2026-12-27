# Anonymous feature reviews (star ratings)

This page says what a feature review sends and what the server keeps. German user text: [Betrieb – Feedback zum Szenario-Explorer](../einrichtung/betrieb.md#feedback-zum-szenario-explorer).

## 1. Goal

Collect voluntary, anonymous feedback after a feature was used: 1–5 stars on up to three questions and an optional short comment. Earnie asks once per installation, when the Szenario-Explorer is left after a simulation was started.

Not a goal: linking reviews to the installation ID of the [usage ping](usage-ping.md), configuration uploads, profiles.

## 2. Principles

- **Explicit send:** pressing **Senden** is the consent for this payload only. Cancelling sends nothing.
- **Once per question set:** after sending or cancelling, the dialog does not return. State file: `runtime/feature_reviews.json`.
- **Data minimisation:** fixed payload; no installation ID, no configuration, no prices, no locations.
- **Visible errors:** if sending fails, the dialog shows the error and can be sent again.

## 3. Payload (schema v1)

`POST https://cloudserver.earnie-hems.com/review`

```json
{
  "v": 1,
  "review_id": "scenario_explorer",
  "app_version": "2.7.0",
  "ratings": [5, 4, 3],
  "comment": ""
}
```

- `review_id`: `[a-z0-9_]{1,64}`.
- `ratings`: 1–3 integers from 1 to 5, in the order of the questions.
- `comment`: at most 500 characters, `""` when empty.

## 4. What the server keeps

- The payload plus the time of receipt (UTC). IP address and User-Agent are not logged or stored; the IP address is used in memory only, for rate limiting.
- The server blanks `comment` 730 days after receipt; `review_id`, `app_version`, `ratings` and the time of receipt stay.
