# Earnie-Points

This page is the source of the points rule. German user text with the same table: [Betrieb – Earnie-Points](../einrichtung/betrieb.md#earnie-points); both must stay in sync.

## 1. Purpose

The Earnie-Points rate the size and complexity of one **plant** (one location).

- Earnie calculates them from the **live** configuration only, not from scenarios of the Scenario Explorer.
- Private, non-commercial self-hosting is free up to **15 points**. Nothing in Earnie checks or limits this.
- Only the total is sent, and only with consent to the [usage ping](usage-ping.md).

## 2. Rule (version 3, since 2026-11-13)

Every part is rounded **half up** to whole points (0.5 → 1). **No upgrade lowers the points** (more PV, more storage, another wallbox).

| Part | What counts | Points |
|---|---|---|
| `pv` | kWp of the PV systems of the live scenario | `kwp / 7` |
| `storage` | kWh of the house batteries of the live scenario and of all powerstations | `kwh / 4`; at least 3 when the plant has a wallbox, also without any storage |
| `wallbox` | the distinct wallboxes the electric cars of the house profile use | 2 per wallbox; **bidirectional** wallboxes add their car batteries (below) |
| `heat` | heat pumps and air conditioning of the house profile | 1 per heat pump, 1 for the air conditioning. A boiler scores 0. |
| `heating_rod` | heating rod beside another heat source | by that heat source (table below) |
| `other` | other flexible large consumers controlled by Earnie, from 2.5 kW | 1 per consumer |
| `total` | sum of the parts above | |

Heating-rod points by the heat source the rod backs up:

| Gas | Oil | District heat | Pellets | Wood | Electric direct | Heat pump |
|---|---|---|---|---|---|---|
| 6 | 6 | 6 | 3 | 3 | 0 | 0 |

Formulas (`half_up(x) = floor(x + 0.5)`):

```text
pv          = half_up(kwp / 7)
storage     = half_up(kwh / 4)                        without a wallbox
            = max(3, half_up(kwh / 4))                with at least one wallbox
wallbox     = 2 * wallboxes
            + max(bidirectional, half_up(car_kwh / 4 / 4))   if bidirectional > 0
heating_rod = points(heat_source)
```

`car_kwh` is the sum of the battery capacities of the cars with a bidirectional wallbox, `bidirectional` their number.

Boundaries: 3.4 kWp = 0, 3.5 kWp = 1, 10.5 kWp = 2; 1.9 kWh = 0, 2 kWh = 1, 6 kWh = 2, 10 kWh = 3, 14 kWh = 4.

### Details

- **Wallboxes:** the number of phases and the number of cars do not count. A wallbox shared by several cars counts once.
- **Storage with a wallbox:** the minimum of 3 points applies once per plant.
- **Bidirectional:** a car battery counts a quarter of a stationary storage, at least 1 point per bidirectional wallbox. It does not count towards the minimum of 3 storage points.
- **Heating rod:** the heat source is the one of the heating system in the live scenario.
- **Manual consumers never count.** Only consumers that Earnie controls do.
- **Air conditioning:** counts 1 point regardless of its power. A reversible heat pump that heats and cools counts once.
- **No double counting:** each consumer contributes to one part.
- Missing or invalid values are an error that names the component. Earnie then shows the reason and sends no points.

## 3. Examples

| Plant | pv | storage | wallbox | heat | heating_rod | other | total |
|---|---|---|---|---|---|---|---|
| 7 kWp + wallbox, no storage | 1 | 3 | 2 | 0 | 0 | 0 | 6 |
| 10 kWp + 10 kWh + heat pump | 1 | 3 | 0 | 1 | 0 | 0 | 5 |
| 20 kWp + 15 kWh + wallbox + gas boiler with heating rod | 3 | 4 | 2 | 0 | 6 | 0 | 15 |

## 4. Rule changes

A change of the rule gets a new version number (`points_v`) and is recorded on this page. Points of different versions are not comparable.
