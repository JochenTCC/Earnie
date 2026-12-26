# PV & Batterie (Ist-Szenario)

Diese Parameter beschreiben die physische Anlage. Sie fließen in die MILP-Optimierung ein, im Live-Betrieb ebenso wie in der Simulation.

- **Ist-Szenario:** Es enthält die Entitäts-Referenzen (`backtesting_scenarios.json`, gewählt über `live_scenario_id` in `config.json`).
- **Technische Werte:** Sie liegen in `earnie_env/config/components.json` (`inverters[]`, `batteries[]`, `pv_systems[]`).

Ein Szenario kann **mehrere PV-Felder** (`pv_system_ids`) und **mehrere Batterien** (`battery_ids`) referenzieren. Prognose und Optimierung rechnen mit der **Summe** aller PV-Felder bzw. aller gewählten Speicher. Welche Wechselrichter beteiligt sind, ergibt sich aus `inverter_id` an PV-Feld und Batterie. Im Szenario gibt es dafür kein eigenes `inverter_ids[]`.

Im **Szenario-Explorer** (Verbrauchsdaten / cons_data) gilt für die PV-Linien:

- **Monatschart:** Je **eindeutiger PV-Konfiguration** über alle Szenarien erscheint eine Serie (Summe der PV-Felder in dieser Konfiguration). Die Legende verbindet die Bezeichnungen mit „ + “, z. B. „Dach Süd“ oder „Dach Nord + Dach Süd“.
- **Wochenchart:** Je **eindeutigem PV-Feld** erscheint eine Serie, zusätzlich die Summen der Mehrfach-Konfigurationen wie im Monatschart. Konfigurationen mit nur einem PV-Feld werden nicht doppelt gezeichnet.
- **Farben:** Die PV-Linien nutzen eine gelbliche Palette. Die historische Summe aus `cons_data` („PV Ist“) zeigen diese Charts **nicht** an.

| Parameter | Einheit | Quelle | Bedeutung |
| --------- | ------- | ------ | --------- |
| `pv_system_ids` | – | Szenario → `components.json` | Eine oder mehrere Referenzen auf `pv_systems[].id` |
| `battery_ids` | – | Szenario → `components.json` | Eine oder mehrere Referenzen auf **Hausbatterien** `batteries[].id` mit `type: house`. Powerstations sind hier nicht zulässig. |
| `id` / `id_locked` / `id_provisional_label` | – | `components.json` → `inverters[]` / `batteries[]` / `pv_systems[]` | Interne ID (EHAL-Slug / Kennung). Neue Einträge und Kopien starten mit freigegebener ID (`id_locked: false`, Vorschlag in `id_provisional_label`). Die erste geänderte **Bezeichnung** setzt `id` aus dem Label und sperrt die ID. Bestehende Einträge ohne Flag gelten als gesperrt. Einmalig steht der UI-Button „ID aus Bezeichnung übernehmen“ zur Verfügung. Zum einmaligen Bereinigen unsauberer IDs offline: `python -m scripts.clean_entity_ids_once --config-dir <config>` (Dry-Run; `--apply` schreibt; optional `--only-copy`). |
| `type` | enum | `components.json` → `batteries[]` | `house` (Default) oder `powerstation` (Reserve; Anbindung über ein manuelles Gerät mit `mode: reserve`) |
| `backing` / `role` / `attached_consumer_ids` | – | `components.json` → Powerstation | Nur bei `type: powerstation`: `virtual`\|`physical` bzw. `single_use`\|`standby_backup`. `attached_consumer_ids` (Liste) ist optional; die Zuordnung ist auch über manuelle Geräte mit `mode: reserve` + `powerstation_id` möglich. Die Zuordnung gilt für das Hausprofil des Ist-Szenarios: Beim Speichern dieses Profils übernimmt Earnie dessen Reserve-Geräte in die Liste, und wechselt das Ist-Szenario auf ein anderes Hausprofil, baut Earnie die Liste aus dessen Reserve-Geräten neu auf. Das Speichern eines anderen Hausprofils ändert die Powerstation nicht. Im Hauskonfigurator → Batterien bietet **Angeschlossene Verbraucher** nur die manuellen Geräte des Live-Profils an; eine Änderung dort schreibt nur in dieses Profil, die Reserve-Verknüpfungen anderer Hausprofile bleiben gespeichert. Ohne Ist-Szenario mit gültigem Hausprofil lehnt Earnie eine Änderung der angeschlossenen Verbraucher mit einer Meldung ab, und beim Speichern eines Hausprofils mit Reserve-Geräten erscheint ein Hinweis, dass die Powerstation nicht geändert wurde. Ältere Konfigurationen: `attached_consumer_id` entspricht dem ersten Listenelement. |
| `inverter_id` | – | `components.json` → `batteries[]` / `pv_systems[]` | Referenz auf `inverters[].id`. Pflicht für Hausbatterien, physische Powerstations und alle PV-Felder. Virtuelle Powerstations haben **keinen** Wechselrichter. |
| `kwp` | kWp | `components.json` → `pv_systems[]` | Installierte PV-Leistung je Anlage; die Summe ergibt `pv_kwp`. Earnie warnt bei unplausiblen Werten, siehe [Plausibilität der PV-Leistung](#plausibilität-der-pv-leistung) |
| `pv_tilt` | ° | `components.json` → `pv_systems[]` | Dachneigung **je Anlage** (bei mehreren Anlagen gibt es keine gemeinsame Neigung). Nachkommastellen sind erlaubt (z. B. `17.5`) |
| `pv_azimuth` | ° | `components.json` → `pv_systems[]` | Ausrichtung je Anlage: `0` = Süd, `-90` = Ost, `90` = West |
| `dc_loss_fraction` | 0–1 | `components.json` → `pv_systems[]` | DC-Verluste je Anlage außer der Modultemperatur: Verschmutzung, Mismatch, DC-Kabel, Alterung. Pflicht, Standard `0.1` (10 %); im Hauskonfigurator „DC-Verluste (%)“. Siehe [PV-Ertrag aus der Einstrahlung](#pv-ertrag-aus-der-einstrahlung) |
| `latitude`, `longitude` | ° | `house_profiles.json` (über das Szenario) | Standort für die PV-Prognose (Forecast.Solar / Open-Meteo) |
| `horizon_source`, `horizon` | – / ° | `house_profiles.json` | Horizont am Standort (Gelände, Gebäude, Bäume), siehe [Horizont](#horizont). Ohne die Felder rechnet Earnie mit freiem Horizont. |
| `k_push_cent` | Cent/kWh | `tariffs.json` (Export-Tarif) | **Einspeisevergütung** |
| `battery_capacity_kwh` | kWh | `components.json` → `batteries[]` | Nutzbare Speicherkapazität, ≥ 0. Einen negativen Wert lehnt Earnie beim Laden ab |
| `battery_max_charge_power_kw` | kW | `components.json` → `batteries[]` | Max. Ladeleistung |
| `battery_max_discharge_power_kw` | kW | `components.json` → `batteries[]` | Max. Entladeleistung |
| `battery_max_power_kw` | kW | `components.json` → `batteries[]` | **Veraltet:** eine gemeinsame Grenze für beide Richtungen. Steht sie noch in einer Konfiguration, überträgt Earnie sie beim Laden in Lade- und Entladegrenze. |
| `limits_from_live` | bool | `components.json` → `batteries[]` | Bei `true` kommen SOC-Min/Max und max. Lade-/Entladeleistung live aus `get_ess_*` (Fallback: Hauskonfigurator-Werte). Diese Lesewerte müssen statische Gerätegrenzen sein, nie ein Wert, den Earnie selbst schreibt. Folgt die gelesene Lade- oder Entladeleistung über mehrere Läufe dem Wert, den Earnie gerade geschrieben hat, warnt Earnie im Log und im Live-Monitor (Details: [EHAL-Referenz](../referenz/ehal.md#get_ess_-limits-device-capability-only-never-an-earnie-setpoint) (Entwickler-Doku auf Englisch)) |
| `efficiency` | 0–1 | `components.json` → `inverters[]` | Einweg-Wirkungsgrad DC↔AC (**η_inv**), Pflicht. Wirkt auf PV DC→AC und als Teil des Speicherpfads. Migration bestehender Konfigurationen: `python -m scripts.migrate_conversion_efficiency_once --config-dir <config>` |
| `battery_efficiency` | 0–1 | `components.json` → `batteries[]` | Einweg-Wirkungsgrad der Zellchemie (**η_batt**). Optimierung und Simulation nutzen **η_path = η_inv · η_batt** (Roundtrip ≈ η_path²). |
| `battery_min_soc` | % | `components.json` → `batteries[]` | Untere SOC-Grenze (Schutz). Liegt der gemessene SoC darunter, plant Earnie keine Entladung, bis die Grenze wieder erreicht ist; geladen wird preisoptimal, nicht sofort. Danach wird die Grenze nicht mehr unterschritten. Eine virtuelle Reserve hebt die Grenze nur in den Viertelstunden an, in denen sie sich lohnt (siehe unten). Werte außerhalb von 0 bis 100 % und Werte, die nicht unter `battery_max_soc` liegen, lehnt Earnie beim Laden ab |
| `battery_max_soc` | % | `components.json` → `batteries[]` | Obere SOC-Grenze. Liegt der gemessene SoC darüber, plant Earnie keine Ladung, bis die Grenze wieder erreicht ist; entladen wird preisoptimal, nicht sofort. Danach wird die Grenze nicht mehr überschritten. Werte außerhalb von 0 bis 100 % lehnt Earnie beim Laden ab |
| `threshold_power` | Anteil | `components.json` → `batteries[]` | Relativ zu `max(charge, discharge)` in kW (z. B. `0.2` = 20 %). Schwellwert für die Modus-Erkennung und für die Entscheidung zwischen Zwangsentladen und Automatik |
| `standby_power_kw` | kW | `components.json` → `batteries[]` | Dauerhafte AC-Eigenleistung der Batterie (in der Optimierung als Verbrauch rund um die Uhr) |
| `idle_drain_kw` | kW | `components.json` → `batteries[]` (optional, fehlt = 0) | Selbstentladung aus dem Speicher (DC), z. B. BMS und Wechselrichter im Haltebetrieb. Anders als `standby_power_kw` ist das kein Verbrauch im Haus, sondern Energie, die dem Speicher fehlt: Die Simulation zieht sie in jedem Slot vom SoC ab, solange der SoC über `battery_min_soc` liegt (auch durch den Floor einer virtuellen Reserve hindurch). Schreibt Earnie den Geräte-Min-SoC (`set_ess_min_soc`), endet sie dort: Am Geräte-Min-SoC hält der Wechselrichter die Ladung selbst und bezieht seine Standby-Leistung von außen. Die Optimierung (MILP) rechnet mit ihr, wo ihre Untergrenze die Batterie sicher darüber hält, etwa beim Halten einer virtuellen Reserve oberhalb des Geräte-Min-SoC: Steht die Batterie an der gehaltenen Grenze, sinkt die Grenze im Plan Slot für Slot um die Selbstentladung, ohne dass der Plan nachlädt; liegt sie darüber, zehrt die Selbstentladung zuerst an der freien Energie, und die Grenze sinkt erst mit, wenn die Selbstentladung die Batterie an sie herangeführt hat. Ein Nachladen nur für die Selbstentladung plant Earnie nie. Liegt die Untergrenze am Min-SoC, rechnet der Plan ohne sie, weil der SoC darüber frei verfügbar ist und der Plan jede Viertelstunde neu vom gemessenen SoC startet. Sie fließt außerdem in die Haltekosten und das Toleranzband der virtuellen Reserve ein. Die Batterieleistung zeigt sie meist nicht an. Earnie schätzt den Wert im Betrieb aus der Zeit zwischen zwei Rückgängen der SoC-Anzeige ohne Laden oder Entladen, nur solange die Anzeige über dem Min-SoC liegt (höherer Wert aus `battery_min_soc` und Geräte-Min-SoC) (Laufzeitdatei `idle_drain_learner.json`, Logzeile `idle_drain_learner`); der Schätzwert ist nur ein Vorschlag und wirkt erst, wenn er eingetragen wird. Im Hauskonfigurator steht das Feld als **Selbstentladung (kW)** unter der Standby-Leistung; liegt ein Schätzwert vor, steht er als Hinweis darunter. Unter „Analyse Verbrauch & Kosten“ steht der Schätzwert mit Spanne und letzten Einzelwerten beim Batterie-Chart. Der Wert 0 wird nicht gespeichert. |
| `control` | enum | `components.json` → `batteries[]` | Steuerbarkeit der Anlage: `full` (Default) = Zwangsladen/-entladen; `limits_only` = nur Lade-/Entladegrenzen (Automatik/Entladesperre); `read_only` = Eigenverbrauch ohne Sollwerte. Das Feld beschreibt die Installation und gilt deshalb auch für Simulation, Backtesting und Business Case. Einen anderen Wert lehnt Earnie mit einer Meldung ab, die die Batterie nennt. |
| `regulates_on` | enum | `components.json` → `batteries[]` (nur `type: house`) | Eigener Geräteregler: `grid` = regelt auf den Netzzähler (Eigenverbrauch / Zero-Export, Normalfall); `none` = folgt nur den Sollwerten. **Pflicht** für Hausbatterien, unabhängig von `control`. Powerstations haben dieses Feld nicht. Optional auch an `inverters[]` (dynamisches Einspeiselimit). |
| `timezone_name` | – | `house_profiles.json` | IANA-Zeitzone für die astronomischen Sonnenzeiten. Sie wird aus `land` abgeleitet (`AT`→`Europe/Vienna`, `DE`→`Europe/Berlin`, `CH`→`Europe/Zurich`); siehe `planning_horizon` |
| `netznutzung` | Objekt | `house_profiles.json` | Arbeitspreis der Netznutzung netto (ohne USt): Netzbereich aus dem Katalog (inkl. Zeitregeln SNAP/WiNAP) oder eigener Wert. Unabhängig vom Lieferantentarif, siehe [Preise](preise.md) |

### Virtuelle Powerstation (Carve-out)

Bei `type: powerstation` mit `backing: virtual` ist die Powerstation **kein eigener Speicher**. Sie reserviert einen kWh-Anteil der ersten Hausbatterie (`type: house`), den sogenannten Carve-out. Im Hauskonfigurator → Batterien sind dann nur noch diese Felder sichtbar:

- Bezeichnung, Typ, Backing, Rolle und **Angeschlossene Verbraucher** (Mehrfachauswahl).
- **Kapazität (kWh):** die maximale Reserve bzw. Größe des Carve-outs, nicht die Packgröße.

Mehrere manuelle Geräte können dieselbe virtuelle Powerstation nutzen. Sie teilen sich dann eine Energiereserve: Die Ziel-kWh sind die Summe der Gerätebedarfe, begrenzt durch die Kapazität. Jedes angeschlossene Gerät kann die Freigabe auslösen.

**Freigabe-Auslöser (Release-Trigger, ODER-verknüpft):**

- digitales `consumer.{slug}.sens_consumer_active` (0/1 „Gerät läuft“, VO/Merker `Earnie_Verbraucher_<Slug>_Aktiv`),
- Leistung über 0,05 kW auf `consumer.{slug}.sens_power_act` (Binding ggf. noch `flex.{slug}.*`), bestätigt durch einen zweiten Messwert über der Schwelle frühestens 10 und spätestens 35 Minuten nach dem ersten. Manche Geräte zeigen ausgeschaltet einzelne kurze Leistungswerte (etwa ein Geschirrspüler mit 0,09 kW); ein einzelner Wert gibt die Reserve deshalb nicht frei. Hält die Reserve Energie, prüft Earnie alle 30 Sekunden, und die Freigabe kommt etwa 10 Minuten nach dem Start; sonst sieht nur der Viertelstunden-Lauf die Leistung, und die Freigabe kommt 15 bis 30 Minuten nach dem Start,
- bei physischer Powerstation die Ausgangsleistung `ess.{id}.sens_ess_power`,
- Button **Gerät läuft jetzt (Trigger)** auf der Seite **Manuelle Geräte**. **Trigger zurücksetzen** daneben löscht den Vorrat und startet das Nachladen neu; der Button ist nur aktiv, solange die Reserve freigegeben ist. Eine volle oder ladende Reserve bleibt erhalten.

Solange ein Gerät aktiv ist, gibt Earnie die gehaltene Reserve frei, der SoC-Floor der Hausbatterie sinkt also. Earnie bucht die freigegebene Energie mit der Entladung der Hausbatterie ab.

**Laufende:** Waschmaschine, Trockner und Geschirrspüler laufen in Intervallen (Einweichen, Heizen, Trocknen) und melden dazwischen kein Signal. Ein Lauf endet deshalb erst 90 Minuten nach dem letzten Signal. Bis dahin bleibt die Reserve freigegeben, auch wenn die Energie schon verbraucht ist, und ein neues Signal gehört zum selben Lauf. Ein langes Programm zählt so als ein Lauf: Earnie hält die Reserve in den Pausen nicht wieder fest und schreibt dafür keinen Min-SoC ins Gerät.

Nach dem Laufende lädt Earnie **preisoptimal** vor dem nächsten Zeitraum nach, in dem sich die Reserve lohnt (siehe unten). Gibt es im Planungshorizont keinen solchen Zeitraum, lädt Earnie nicht nach.

<a id="reserve-abwesenheit"></a>
**Abwesenheit:** Ist der [Abwesenheitsmodus](flexible-verbraucher.md#abwesenheitsmodus-live) wirksam, hält Earnie keine virtuelle Reserve: kein SoC-Floor im Plan, kein Nachladen, kein Min-SoC fürs Gerät (`set_ess_min_soc`) und keine Freigabe-Prüfung. Das gilt für jede virtuelle Powerstation, unabhängig von „Inaktiv wenn abwesend“ an den Geräten. Die Reserve gilt dann als leer, denn das Haus darf ihre Energie nutzen. Nach der Rückkehr lädt Earnie sie wie jede leere Reserve preisoptimal nach. Physische Powerstations behalten ihre Reserve, die Energie liegt im eigenen Akku.

**Freigabe ohne Warten auf die nächste Viertelstunde:** Zwischen zwei Läufen prüft Earnie alle 30 Sekunden die Geräte virtueller Reserven, die Energie halten und noch nicht freigegeben sind (digitales Signal und Live-Leistung). Bei freigegebenen Reserven verlängert ein Signal den laufenden Lauf (siehe **Laufende**). Startet ein Gerät (digitales Signal sofort, Leistung nach 10 Minuten, siehe oben), gibt Earnie die Reserve frei und startet einen außerplanmäßigen Lauf (Trigger **Reserve-Freigabe** im Verlauf). Der neue Plan entscheidet, wann die freigegebene Energie genutzt wird; die Batterie muss das Gerät nicht selbst versorgen. Die Verzögerung liegt bei bis zu 30 Sekunden plus der Laufzeit der Optimierung.

- Pro Gerätestart gibt es genau einen Zusatzlauf. Die Freigabe bleibt bis zum Laufende bestehen; ein weiter laufendes Gerät weckt Earnie also nicht erneut. Sein Signal verlängert nur den Lauf.
- Beginnt der nächste reguläre Lauf ohnehin innerhalb seiner erwarteten Laufzeit (Vorlauf des Frühstarts), weckt Earnie nicht. Der reguläre Lauf übernimmt die Freigabe.
- Endet der Zusatzlauf erst nach dem nächsten Viertelstunden-Takt, startet Earnie sofort einen regulären Lauf für die neue Viertelstunde. Sonst blieben die Sollwerte der alten Viertelstunde bis zum übernächsten Takt stehen.
- Die Prüfung zwischen den Läufen liest nur Signale, die Earnie live abfragen kann: das digitale Aktiv-Signal (`sens_consumer_active`) und die Live-Leistung des Geräts. Signale, die nur in der Telemetrie eines Laufs stehen (etwa die Ausgangsleistung einer physischen Powerstation), sieht erst der nächste reguläre Lauf.
- Kann Earnie ein Signal nicht lesen (z. B. Smarthome nicht erreichbar), schreibt es eine Warnung ins Log, einmal pro Quelle und Wartezeit, und prüft weiter. Über ein nicht lesbares Signal gibt Earnie bis zum nächsten Lauf nichts frei.
- Der Füllstand einer physischen Powerstation kommt aus ihrem eigenen Ladestand (`ess.{id}.sens_ess_soc`). Liefert dieses Signal keinen Wert, rechnet Earnie ihn aus der gesendeten Ladeleistung und der Zeit und schreibt eine Warnung ins Log. Sobald wieder ein Wert kommt, gilt dieser.
- Leere Reserven und physische Powerstations lösen keinen Zusatzlauf aus. Physische Powerstations gibt der reguläre Lauf frei.
- Ein Smarthome kann denselben Effekt auch von außen auslösen, indem es beim Gerätestart `Earnie_Request_Optimize` sendet.

**Schutz der gehaltenen Reserve:** Der SoC-Floor ist der Mindest-SoC der Hausbatterie plus der Carve-out (z. B. 5 % + 1,1 kWh von 15 kWh = 12,3 %).

**Reserve nur, wo sie sich lohnt:** Earnie hält den Floor nicht rund um die Uhr, sondern nur in den Viertelstunden, in denen Strom aus der Batterie billiger ist als aus dem Netz. Das ist der Fall, wenn der Netzpreis höher ist als der günstigste Preis davor, geteilt durch den Wirkungsgrad hin und zurück (Wirkungsgrad²), plus die Kosten der Selbstentladung (`idle_drain_kw`) während der Haltezeit.

- Vor einem teuren Zeitraum baut Earnie die Reserve in den günstigsten Viertelstunden davor auf, ähnlich wie beim Laden eines E-Autos bis zu einer Abfahrtszeit. Am Anfang der ersten teuren Viertelstunde ist sie voll.
- In einer günstigen Phase gibt es keinen Floor. Eine volle Reserve wird dort nicht herausgedrängt; der Plan nutzt die Energie nur, wenn sich das lohnt. Ein SoC unter dem Floor löst in einer günstigen Phase keine Nachladung aus.
- Bei flachen Preisen lohnt sich die Reserve nie; Earnie hält und lädt dann nichts.
- Hält der Plan die Reserve gerade, merkt sich Earnie den Preis, zu dem sie geladen wurde (Laufzeitdatei `powerstation_reserves.json`, Felder `fill_basis_price` und `fill_basis_at`). Der nächste Lauf mitten in der teuren Phase sieht so weiter, dass die gespeicherte Energie günstig war, und hält den Floor. Fällt der Floor in einer günstigen Phase weg, wird die Reserve freigegeben oder ist sie leer, löscht Earnie diesen Preis.
- Für gespeicherte Energie zählt die Selbstentladung erst ab jetzt: Ladepreis und bisherige Haltezeit sind bereits bezahlt. Eine lange teure Phase hält den Floor deshalb bis zu ihrem Ende, auch wenn die Reserve schon Stunden davor geladen wurde.
- Liegt der SoC beim Start unter dem Mindest-SoC, führt Earnie ihn zurück und baut die Reserve bis zur ersten Viertelstunde auf, in der sie sich lohnt (soweit die Ladeleistung reicht).
- Reicht die Ladeleistung nicht, um die Reserve bis zur ersten teuren Viertelstunde aufzubauen, baut Earnie sie so schnell wie möglich auf und schreibt eine Warnung ins Log.

- Im Modus **Automatik** begrenzt Earnie das geschriebene Entladelimit auf die Energie über diesem Floor, die in einer Viertelstunde abfließen darf. Das gilt nur, wenn die Reserve in der aktuellen Viertelstunde gehalten wird; ohne Floor bleibt das volle Entladelimit. Bei 14 % SoC und einem Floor von 12,3 % sind das rund 0,9 kW. So kann ein großer Verbraucher (z. B. Pool) die Reserve nicht innerhalb eines Slots leeren, die danach aus dem Netz nachgeladen werden müsste. Weiter über dem Floor bleibt das volle Entladelimit.
- **Toleranz am Floor:** Die Anlage meldet den SoC in ganzen Prozent, und die Batterie verliert im Haltebetrieb durch Selbstentladung laufend etwas Energie. Damit das keine kurzen Lade- und Entladeimpulse auslöst, gilt um den Floor ein Toleranzband:
  - Liegt die Anzeige höchstens 1 % über dem Floor (z. B. 13 % bei 12,3 %), gibt Earnie nichts frei: kein Entladen im Plan und ein Entladelimit von 0 in **Automatik**. Hält das Gerät den Floor selbst (`set_ess_min_soc`, unten), darf der Plan diese Energie bis zum Wert des Geräts nutzen; das Gerät stoppt dort von selbst.
  - Liegt die Anzeige unter dem Floor, aber innerhalb des Nachladebands (z. B. 12 % oder 11 % bei 12,3 %), hält Earnie den Stand und lädt nicht nach. Die Selbstentladung darf weiterlaufen.
  - Erst wenn die Anzeige unter das Band fällt (z. B. 10 %), lädt Earnie in einem Block bis zum Floor nach.
  - Endet die teure Phase und kommt später eine weitere, ist die Reserve bis zu deren Beginn wieder voll; Earnie lädt dafür in den günstigsten Viertelstunden davor.
  - **Breite des Bands:** die Selbstentladung (`idle_drain_kw`) über 8 Planungsslots (2 Stunden bei Viertelstunden), mindestens aber 2 %. Ohne eingetragene Selbstentladung sind es 2 %. Bei 1 %/h Selbstentladung reicht ein Nachladeblock so für gut zwei Stunden. Hält das Gerät den Floor selbst (`set_ess_min_soc`, unten), entlädt sich die Batterie dort nicht; das Band ist dann 2 %.

Einige Felder sind ausgeblendet: Max. Lade-/Entladeleistung, Wirkungsgrad, SoC-Grenzen, Leistungsschwelle, Standby, Steuerbarkeit, `limits_from_live` und Verschleiß. Beim Speichern bzw. Normalisieren übernimmt Earnie diese Werte von der Hausbatterie. Ohne Hausbatterie speichert der Hauskonfigurator die virtuelle Powerstation nicht. Er zeigt dann einen Fehler; lege zuerst eine Hausbatterie an oder wähle Backing „Physisch“.

- Die Entladeleistung der virtuellen Powerstation ist immer `0`.
- Der Verschleiß bleibt aus, weil die Zyklen auf der Hausbatterie zählen.
- Ein `inverter_id` gibt es nicht.

Physische Powerstations (`backing: physical`) behalten das volle Batterie-Formular. Sie bekommen einen **integrierten Powerstation-Wechselrichter** (`owned_by` = Batterie-ID, Abschnitt „Integrierter Wechselrichter“ im Hauskonfigurator). Dieser speist nur die angeschlossenen Verbraucher, nicht den AC-Bus des Hauses. Sein AC-Eingang kann am Netz hängen (einseitige Last), das Gerät ist also **nicht** „netzlos“. Der Wechselrichter heißt `wr_<Batterie-ID>`. Gehört ein Wechselrichter mit dieser Kennung schon einem anderen Gerät (ein eigener Wechselrichter oder der einer anderen Batterie), speichert Earnie die Powerstation nicht und meldet die Kennung; dann den Wechselrichter umbenennen oder der Powerstation eine andere Kennung geben. Ändert sich die Batterie-ID, zieht er mit allen Feldern und Bindings auf die neue ID um. Felder, die der Abschnitt nicht zeigt (z. B. `max_ac_charge_kw`), bleiben beim Speichern erhalten.

#### Reserve über den Min-SoC des Geräts

Ist bei der Hausbatterie das optionale Signal `set_ess_min_soc` zugeordnet (Loxone oder Home Assistant, Einrichtung unter [Loxone-Anbindung](../einrichtung/loxone-anbindung.md#min-soc-des-geräts-set_ess_min_soc)), hält der Wechselrichter die virtuelle Reserve selbst. Earnie schreibt dann den Floor als Mindest-SoC ins Gerät:

- **Wert:** Mindest-SoC der Batterie plus der Anteil jeder virtuellen Reserve, auf 0,1 % aufgerundet. Eine volle Reserve zählt mit ihrem Ziel, z. B. 5 % + 1,1 kWh von 15 kWh = 12,4 %.
- **Verbraucher startet:** Earnie senkt den Wert nur um den Anteil dieser Reserve; andere Reserven bleiben gehalten.
- **Verbraucher fertig:** Earnie setzt den Wert auf den aktuellen Ladestand (ganze Prozent, abgerundet, höchstens der volle Floor). Der Rest der Reserve bleibt so im Speicher.
- **Reserve voll:** Earnie setzt den vollen Floor. Das Nachladen plant Earnie wie oben preisoptimal vor dem nächsten Zeitraum, in dem sich die Reserve lohnt.
- Pro Verbraucherlauf sind das zwei bis drei Schreibvorgänge; starten oder enden mehrere Verbraucher im selben Lauf, ist es einer.
- **Plan:** Der Plan entlädt nie unter den Wert, den das Gerät hält, auch nicht in einer günstigen Phase: Eine volle Reserve bleibt dann im Speicher. Liegt der Ladestand bereits darunter, lädt Earnie deswegen nicht sofort nach.
- **Selbstentladung:** Am Wert des Geräts entlädt sich die Batterie nicht, der Wechselrichter nimmt seinen Ruhestrom aus dem Netz. Für die Frage, ob sich die Reserve lohnt, zählt Earnie dann keine Selbstentladung als Haltekosten.
- **Halten am Floor:** Eine Viertelstunde, in der der Plan die Batterie am Floor hält, schickt Earnie als **Automatik** statt als Entladesperre, solange die Anzeige höchstens 1 % über dem Wert des Geräts liegt. Der Wechselrichter geht dann am Entladeschluss in den Ruhezustand. Weiter darüber bleibt die Entladesperre, wenn der Plan sie aus Preisgründen vorsieht. Das Entladelimit in **Automatik** begrenzt Earnie nur, wenn der Wechselrichter gerade weniger hält als den Floor (z. B. während des Nachladens oder direkt nach dem Anheben des Werts, bis der nächste Lauf den geschriebenen Wert übernimmt).
- **Schreiben nur bei einer Änderung:** Der Wert liegt im Flash des Geräts. Earnie schreibt ihn bei einem Zustandswechsel einer Reserve ab 0,1 % Unterschied, bei anderen Änderungen (Kapazität, Mindest-SoC, gelernter Bedarf) ab 0,5 %.
- **Tageslimit:** Höchstens `plant.ess_min_soc_max_writes_per_day` Schreibversuche pro Tag (Ortszeit; `house_profiles.json`, optional, Standard 6); ein fehlgeschlagener Versuch zählt mit. Ist das Limit erreicht, schreibt Earnie an diesem Tag nichts, warnt einmal im Log und plant mit dem Wert, den das Gerät hält. Eine Freigabe für einen startenden Verbraucher ist dann nicht möglich, er läuft aus Netz oder PV. Energie über dem gehaltenen Wert hält Earnie wie ohne das Signal mit Entladesperre und Entladelimit. Ab Mitternacht schreibt Earnie den offenen Wert.
- **Start:** Beim Start schreibt Earnie den Wert, wenn er sich vom zuletzt geschriebenen unterscheidet. Hat sich der Zustand einer Reserve seit dem letzten Lauf geändert, entscheidet erst der erste Lauf nach dem Abgleich der Gerätesignale. Der Wechselrichter behält den Wert über einen Neustart.
- **Silent-Modus, Shadow und Fail-safe:** Im Silent-Modus und im Shadow-Betrieb schreibt Earnie nichts und hält die Reserve wie ohne das Signal. Der Fail-safe des HA-Pakets schreibt das Signal nie; der letzte Wert hält die Reserve weiter.
- **Anzeige:** EHAL-Com → **Live-Schreiben** zeigt den gehaltenen Wert und die Schreibvorgänge des Tages. Jeder Schreibvorgang steht im Log (`set_ess_min_soc ess.<id>: … → … (Grund), …, Schreibung n/6 heute`) und als Zeile im Live-Schreiben. Laufzeitdatei: `runtime/ess_min_soc_state.json`.
- Bei mehreren Hausbatterien gilt das Signal nur für die erste, die die virtuellen Reserven trägt; eine Zuordnung an einer anderen Batterie meldet Earnie mit einer Warnung im Log.
- Mit dem Signal dient `get_ess_soc_min` nur zur Kontrolle des geschriebenen Werts (es liest oft dasselbe Register), nicht als Grenze. Meldet es einen anderen Wert als den geschriebenen, plant Earnie mit dem gemeldeten Wert und hält den Rest der Reserve mit Entladesperre und Entladelimit. Ein Wechselrichter übernimmt einen neuen Wert oft erst nach einigen Minuten; erst wenn er ihn 20 Minuten nach dem Schreiben noch nicht übernommen hat, warnt Earnie im Log. Earnie schreibt denselben Wert nicht erneut.

### Standby-Backup (`role: standby_backup`)

Diese Rolle ist für Dauerläufer ohne einzelnen Lauf-Auslöser gedacht (PC, Router, NAS, Hub, …). Earnie schaltet die Versorgung der angeschlossenen Verbraucher **preisgetrieben** zwischen Netz-Durchleitung (Pass-Through) und Batterie-Inselbetrieb um (`ess.<id>.set_ess_source_select`: `0` = Netz, `1` = Batterie). In günstigen Slots darf die Powerstation parallel laden (`set_ess_charge_power_limit`).

- **Nur `backing: physical`:** Earnie überspringt virtuelle Standby-Instanzen zur Laufzeit. Auf der Hausbatterie gibt es dafür keinen geschützten Floor; ggf. das globale `battery_min_soc` erhöhen.
- **Harte Voraussetzung:** Die physische Standby-Backup-Batterie braucht die Capability `supports_ess_source_select` und ein Mapping von `ess.<id>.set_ess_source_select`. Bei EcoFlow ist das der HA-Switch `switch.<device>_grid_bypass`; bei `ehal.backend=loxone` ein Pattern-B-Merker mit Bridge zu HA, siehe [EcoFlow Delta 3](../dev/done/ecoflow-delta3-loxone.md) (Lab-Anleitung). Anlage und Hausspeicher haben kein Feld für die Quellenwahl.
- **Quellenwahl und Ladegrenzen:** Beide brauchen an der physischen Powerstation jeweils ein **eigenes** Pattern-B-Binding. Sie greifen **nicht** auf die Mappings der Hausbatterie zurück, da sonst deren Lade-/Entladegrenzen überschrieben würden.
- **Reserve-Größe:** angeschlossene Last × teure Stunden im Horizont. Ein Lernen der Energie pro Lauf wie bei `single_use` gibt es hier nicht.

### Plausibilität der PV-Leistung

Die Leistung eines PV-Felds steht in **kWp**. Wer sie in Wp einträgt (7140 statt 7,14), lässt Earnie mit der tausendfachen Leistung planen. Earnie warnt deshalb in zwei Fällen:

- Ein einzelnes PV-Feld hat mehr als **100 kWp**.
- Die PV-Felder an einem Wechselrichter haben zusammen mehr als das **2-Fache** seiner max. PV-Eingangsleistung (`max_pv_input_kw`). Ohne diesen Wert am Wechselrichter gibt es den Vergleich nicht.

Die Warnung steht im Hauskonfigurator im Tab **PV-Felder**, für das geöffnete Feld und für alle gespeicherten Felder. Beim Start des Optimierer-Diensts steht sie zusätzlich im Log (`PV-Startup-Prüfung`). Earnie ändert den Wert nicht und rechnet mit ihm weiter; Speichern bleibt möglich, denn große Anlagen sind zulässig.

### Live-PV-Leistung

Die Live-PV-Leistung (AC-Summe der Anlage) leitet Earnie aus den netzgekoppelten Wechselrichtern ab: Σ(`inv.{id}.sens_inv_power_pv` · η_inv).

- **Mapping je Wechselrichter:** Jeder Wechselrichter mit angeschlossenen PV-Feldern braucht dieses Mapping. Fehlt die PV-Leistung des Wechselrichters, können vollständige String-Mappings `pv.{id}.sens_pv_production_active` die Summe je Wechselrichter ersetzen. Die Leistung je PV-Feld ist optional; eingeschaltet wird sie in der Signalliste unter „Optionale Signale aktivieren / deaktivieren“. Ein leerer Wert heißt dabei: der Wert kommt per Push (Loxone-Ausgang bzw. HA-Push mit der EHAL-ID als Namen).
- **Nicht berücksichtigt:** Powerstation- und Insel-Wechselrichter (`ac_connection: island`) zählen nicht mit.
- **Unvollständige Mappings** führen zu einem Fehler.
- **Kein Anlagen-Feld für PV:** `plant.ehal_bindings.sens_pv_production_active` gibt es nicht; ein vorhandenes eindeutiges Mapping überträgt die Migration auf den einzigen Wechselrichter.
- **Intervallenergie:** Die Intervallenergie für `cons_data` (`pv_kwh_interval`) integriert Earnie aus der abgeleiteten Anlagen-Leistung.

### PV-Prognose im Live-Betrieb

Earnie kennt zwei Quellen für die PV-Prognose:

- **forecast.solar** mit Neigung, Ausrichtung und kWp des Felds, bei eingeschaltetem Horizont auch mit der Horizontlinie (siehe *Horizont* unten). Earnie fragt höchstens alle 15 min neu ab und hält ein Rate-Limit (HTTP 429) ein. Dazwischen nutzt es die letzte Antwort. Diese liegt auch in `runtime/pv_forecast_cache.json` und überbrückt so einen Neustart, solange sie höchstens 6 h alt ist. forecast.solar liefert die Leistung **zum** jeweiligen Zeitpunkt (volle Stunden sowie Sonnenauf- und -untergang). Earnie nimmt für jeden Slot den Mittelwert dieses Verlaufs über die Dauer des Slots. Damit stimmt die Slot-Energie mit der Stundenenergie von forecast.solar überein, auch in der Stunde von Sonnenauf- und -untergang.
- **Open-Meteo-Einstrahlung** (Wettermodell `best_match`: Open-Meteo wählt das passende Modell für den Standort): Eine Abfrage je Standort liefert Global-, Direkt- und Diffusstrahlung (`shortwave_radiation`, `direct_normal_irradiance`, `diffuse_radiation`) und die Lufttemperatur (`temperature_2m`). Daraus rechnet Earnie die Einstrahlung auf Neigung und Ausrichtung jedes Felds. Die Abfrage gilt 35 min und dient auch für Kollektor, Fenster und Außentemperatur. Die Leistung rechnet Earnie wie im Szenarien-Explorer, siehe [PV-Ertrag aus der Einstrahlung](#pv-ertrag-aus-der-einstrahlung). forecast.solar liefert die Leistung aus einem eigenen Modell; darauf rechnet Earnie keine DC-Verluste.

Welche Quelle zuerst gilt, legt die **Hauptquelle der PV-Prognose** fest: Hauskonfigurator → Gruppe „Sonne & Horizont“ → „Anlagenweit“ (`plant.pv_forecast_source` in `house_profiles.json`, Werte `forecast_solar` oder `open_meteo`, ohne Eintrag forecast.solar). Die Einstellung gilt für alle Profile. Je PV-Feld geht Earnie so vor:

1. **Hauptquelle** abfragen.
2. Liefert sie für das Feld keine Daten, die **andere Quelle** nehmen. Das Log meldet das als WARNING, und das Cockpit zeigt einen Hinweis mit den betroffenen PV-Feldern.
3. **Abbruch des Zyklus**, wenn auch die andere Quelle nicht antwortet. Earnie plant dann nicht mit erfundenen PV-Werten, sondern meldet einen Fehler und versucht es im nächsten Zyklus erneut, wie bei fehlenden Day-Ahead-Preisen.

Wetterdaten: [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), siehe [Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen).

Die Quelle je PV-Feld steht im Laufzustand (`optimizer_run_state.json`, Feld `pv_forecast_sources`: `forecast_solar`, `open_meteo` oder `none` bei 0 kWp), die Hauptquelle im Feld `pv_forecast_primary`.

### PV-Ertrag aus der Einstrahlung

Wo Earnie den PV-Ertrag aus der Open-Meteo-Einstrahlung rechnet (Szenarien-Explorer, Jahresmodell, Prognose-Modus und PV-Prognose aus Open-Meteo im Live-Betrieb), gilt je PV-Feld und Stunde:

**DC-Leistung = Einstrahlung / 1000 W/m² × kWp × Temperaturfaktor × (1 − `dc_loss_fraction`)**

- **Temperaturfaktor** (Modell des Energieinstituts Vorarlberg, SUSI): Die Module sind 30 K wärmer als die Luft. Je Kelvin über 25 °C Modultemperatur sinkt die Leistung um 0,47 %. Bei 15 °C Lufttemperatur ist das Modul 45 °C warm, die Leistung liegt 9,4 % unter der Nennleistung; bei −5 °C liegt sie genau bei der Nennleistung.
- **DC-Verluste** (`dc_loss_fraction`, Standard 10 %): Verschmutzung, Mismatch, DC-Kabel und Alterung.
- **Wechselrichter:** Die Verluste des Wechselrichters kommen danach mit seinem Wirkungsgrad η_inv (`inverters[].efficiency`) dazu.

Für ein 30°-Süddach in Vorarlberg (47,2° N) ergab das Wetterjahr 2025 so rund 1300 kWh je kWp auf der DC-Seite und rund 1250 kWh je kWp nach dem Wechselrichter (η_inv 0,96). Kennen Sie den echten Jahresertrag Ihrer Anlage, passen Sie die DC-Verluste so an, dass der Szenarien-Explorer ihn trifft.

<a id="schnee-schalter"></a>

### Schnee auf den Modulen (Schnee-Schalter)

Die PV-Prognose kennt das Wetter, aber keinen Schnee auf den Modulen. Liegt Schnee, setzt man auf der Seite **Monitor** bei den verschneiten PV-Feldern den Haken **❄️ <Feld> verschneit**. Earnie plant diese Felder dann ohne PV-Ertrag: Es lädt in günstigen Stunden aus dem Netz und schiebt Verbraucher nicht in Stunden, in denen keine PV kommt. Für den laufenden Slot gilt wie immer die gemessene PV-Leistung. Steile Flächen werden oft früher frei als flache, deshalb hat jedes Feld einen eigenen Haken. Angeboten werden PV-Felder mit Wechselrichter und mehr als 0 kWp.

**Wann die Haken erscheinen:** Die Haken stehen nebeneinander (höchstens drei je Zeile) und nur, wenn sie gebraucht werden: wenn die Temperaturprognose (Open-Meteo) heute oder morgen mindestens eine Stunde unter 0 °C hat, oder solange ein Feld markiert ist. Eine frostige Nacht, die schon vorbei ist, zählt für den ganzen Tag. Ist die Prognose nicht abrufbar, erscheinen die Haken trotzdem, mit dem Hinweis „Temperaturprognose nicht verfügbar“.

**Wie lange Earnie ohne PV plant:** bis zum Ende des ersten Tags nach dem Einschalttag, an dem es laut Temperaturprognose (Open-Meteo, bis zu 15 Tage) nie unter 0 °C hat. Für den laufenden Tag zählen die bisher gemessenen Temperaturen mit. Ab diesem Zeitpunkt plant Earnie wieder mit der normalen PV-Prognose. Findet sich in der Prognose kein solcher Tag oder ist sie nicht abrufbar, plant Earnie bis zur Sicherheitsgrenze ohne PV. Neben dem Haken steht, seit wann das Feld markiert ist und bis wann die Planung ohne PV rechnet, zum Beispiel „Planung ohne PV bis Mi 24:00 – erster frostfreier Tag laut Prognose“.

**Wann der Schalter endet** (der Haken verschwindet dann von selbst):

- **PV wieder da:** Liefert ein markiertes Feld in 3 aufeinanderfolgenden Viertelstunden (also etwa 45 min) mindestens 50 % seiner Prognose, gibt Earnie es frei. Je Viertelstunde zählt der erste bewertete Optimierungslauf; weitere Läufe in derselben Viertelstunde zählen nicht. Bewertet werden nur Viertelstunden, in denen die Prognose der markierten Felder mindestens 0,1 kW je kWp beträgt; dunkle Viertelstunden zählen weder mit noch setzen sie zurück, eine Viertelstunde unter 50 % setzt die Zählung zurück.
- **Frostfreier Tag:** Earnie nimmt je Viertelstunde eine Außentemperatur auf: den Messwert von `sens_temperature_outside` (Anlagen-Signal im Hausprofil), wenn das Smarthome ihn per Push liefert (Loxone, HA-Push), sonst den Open-Meteo-Wert der laufenden Stunde. Ohne Mapping (oder bei OpenEMS) gilt immer Open-Meteo; ist das Signal gemappt, liefert aber keinen Wert, meldet das Log eine WARNING und die Viertelstunde nimmt Open-Meteo. Fiel sie an einem ganzen Kalendertag nach dem Einschalttag nie unter 0 °C, endet der Schalter in der ersten Viertelstunde des Folgetags. Der Tag zählt nur, wenn für mindestens 80 % seiner Viertelstunden eine Temperatur vorliegt (etwa wenn Earnie den ganzen Tag lief); sonst meldet das Log eine WARNING und der Tag zählt nicht.
- **Sicherheitsgrenze:** spätestens 14 Tage nach dem Einschalten.
- **Von Hand:** Haken entfernen.

**Messwert je Feld:** Hat ein PV-Feld eine eigene Leistungsmessung (`pv.{id}.sens_pv_production_active`, siehe *Mapping je Wechselrichter* oben), prüft Earnie die Regel „PV wieder da“ für dieses Feld einzeln. Sonst gilt die PV-Leistung des Wechselrichters (`inv.{id}.sens_inv_power_pv`) abzüglich der nicht markierten Felder daran; die markierten Felder an diesem Wechselrichter werden dann gemeinsam frei. Der Monitor weist darauf hin und nennt das Signal, das man in der Signalliste aktivieren muss. Fehlt der Messwert, ist die Viertelstunde nicht bewertbar (WARNING im Log); die anderen Regeln gelten trotzdem.

**Nachvollziehen:** Der Zustand liegt in `runtime/pv_snow_state.json` (übersteht einen Neustart) mit den letzten beendeten Einträgen und dem Grund. Solange der Schalter aktiv ist, nennt das Log ihn in jedem Zyklus samt Außentemperatur und Quelle, und jede Zeile im Produktiv-Log (`optimization_history.jsonl`) trägt das Feld `pv_snow` mit Faktor, Sicherheitsgrenze (`until`) und geplantem Ende (`planned_end`) je Feld.

**Fehler:** Ist `pv_snow_state.json` nicht lesbar oder schlägt die Prüfung fehl, plant und steuert Earnie weiter, aber ohne Schnee-Schalter (ungeschaltete PV-Prognose). Das Log meldet den Fehler als ERROR, die Zeile im Produktiv-Log trägt `pv_snow.error`, und der Monitor zeigt den Fehler mit **Schnee-Schalter-Zustand zurücksetzen**.

<a id="horizont"></a>

### Horizont (Verschattung durch Gelände und Gebäude)

Steht die Sonne hinter einem Berg, einem Nachbarhaus oder einem Baum, erreicht sie das Haus nicht direkt. Earnie kann das einrechnen: Im Hauskonfigurator unter **Sonne & Horizont** den Schalter **Horizont berücksichtigen** einschalten und für 16 Himmelsrichtungen (alle 22,5°) den Höhenwinkel des Horizonts einstellen. Das Diagramm zeigt je Richtung einen Balken, beschriftet mit Himmelsrichtung und Azimut wie bei den PV-Feldern (Süd 0°, Ost -90°, West 90°): den Balken mit der Maus auf die Höhe ziehen oder mit ▲ / ▼ in 1°-Schritten ändern. Richtungen, die die Sonne am Standort nie erreicht, sind grau und bleiben auf 0°.

**Messen:** vom Dach oder von der PV-Anlage aus mit der Kompass-App die Richtung und mit der Neigungsmesser-App des Handys den Winkel bis zur Oberkante von Berg, Haus oder Baum anpeilen. 0° heißt freier Horizont. Das Diagramm zeigt hinter den Balken den Horizont als graue Fläche und die Sonnenbahnen am 21. Juni, zur Tagundnachtgleiche und am 21. Dezember. Wo eine Sonnenbahn unter dem Horizont liegt, fehlt an diesem Tag die direkte Sonne.

| Feld | Bedeutung |
| ---- | --------- |
| `horizon_source` | `manual`: die Liste in `horizon` wird angewendet. `none`: kein Horizont; eine vorhandene Liste bleibt gespeichert, wirkt aber nicht (Schalter aus). |
| `horizon` | Liste aus `azimuth_deg` (0 = Süd, -90 = Ost, 90 = West, ±180 = Nord, wie bei den PV-Feldern) und `elevation_deg` (0–90°). Zwischen den Punkten interpoliert Earnie linear, auch über Nord hinweg. |

```json
"horizon_source": "manual",
"horizon": [{"azimuth_deg": -90, "elevation_deg": 4},
            {"azimuth_deg": -45, "elevation_deg": 12},
            {"azimuth_deg": 0, "elevation_deg": 18},
            {"azimuth_deg": 45, "elevation_deg": 9},
            {"azimuth_deg": 90, "elevation_deg": 0}]
```

**So rechnet Earnie:** Für jede Stunde bestimmt Earnie den Sonnenstand an mehreren Zeitpunkten (vier bei Archivdaten, sechs in der Live-Prognose). Liegt die Sonne unter dem Horizont ihrer Richtung, entfällt für diesen Teil der Stunde die direkte Einstrahlung auf die Fläche. Das diffuse Licht des Himmels und das vom Boden reflektierte Licht bleiben. Dafür braucht Earnie die Direktstrahlung (`direct_normal_irradiance`) von Open-Meteo. Die Live-Prognose enthält sie immer; bei Archivdaten fragt Earnie sie nur ab, wenn ein Horizont eingeschaltet ist.

**Wo der Horizont wirkt:**

- **PV-Ertrag** im Szenarien-Explorer und im Jahresmodell (Open-Meteo-Archiv), auch im Prognose-Modus des Szenarien-Explorers.
- **Solarthermie-Kollektor** und **solare Gewinne durch die Fenster**, im Jahresmodell und in der Live-Planung. Der Verlustkoeffizient H des Hauses wird mit den beschatteten Gewinnen kalibriert; die Jahres-Heizwärme bleibt also beim HWB.
- **PV-Prognose im Live-Betrieb:** Earnie übergibt den eingetragenen Horizont an forecast.solar (in 10°-Schritten, ganze Grad). Bei Open-Meteo wirkt er genauso, ob als Hauptquelle oder als Ersatz.

> **Wichtig für forecast.solar:** Ohne eingetragenen Horizont rechnet forecast.solar mit dem Gelände am Standort (PVGIS-Horizont). Der eingetragene Horizont **ersetzt** dieses Gelände. Tragen Sie deshalb auch entfernte Berge ein, nicht nur Nachbarhäuser und Bäume; sonst fehlt der Bergschatten in der PV-Prognose.

> **Hinweis:** Ein eingeschalteter Horizont ändert die Ergebnisse: PV-Ertrag und Kollektorwärme sinken vor allem im Winter und in den Randstunden. Ohne die beiden Felder oder mit ausgeschaltetem Schalter rechnet Earnie mit freiem Horizont.

## Wechselrichter (`inverters[]`)

PV-Felder und Batterien können über `inverter_id` auf denselben Wechselrichter verweisen (n:1). Im Hauskonfigurator gibt es dafür den Tab **Wechselrichter** und eine Auswahl in den PV- und Batterie-Formularen. Die Geräte-Vorlage **EcoFlow Delta 3** legt eine physische Powerstation samt integriertem Powerstation-Hybrid-Wechselrichter in einem Schritt an.

| Feld | Bedeutung |
|------|-----------|
| `type` | `hybrid` (PV-Module und Batterie am selben Gerät, DC), `pv_string` (nur PV-Module, auch wenn sein AC-Überschuss über einen anderen Wechselrichter eine Hausbatterie lädt), `battery` (AC-gekoppelter Batterie-Wechselrichter ohne PV-Eingang). Das PV-Formular bietet Batterie-Wechselrichter nicht an und nennt sie unter der Auswahl. |
| `ac_connection` | `grid_tied` = AC am Hausbus (Automatik/Optimieren möglich); `island` = speist nur angeschlossene Verbraucher, **nicht** den AC-Bus des Hauses (die PV dieses Wechselrichters zählt nicht in der Hausbilanz). Der AC-Eingang kann am Netz hängen (einseitige Last); `island` beschreibt also die **Bus-Teilnahme** und bedeutet nicht „netzlos“. |
| `max_ac_power_kw` | Optional: AC-Clipping bzw. Obergrenze der Entladung; ohne Wert gibt es keine Grenze |
| `max_pv_input_kw` | Optional: Obergrenze DC/MPPT |
| `max_ac_charge_kw` | Optional: Netzladen über den Wechselrichter |
| `control` | Steuerbarkeit heißt beim Wechselrichter: Earnie regelt PV über das AC-Limit (`set_inv_ac_power_limit`) ab. `full` (Default, im Hauskonfigurator „Abregelbar“): Bei netzgekoppelten Wechselrichtern senkt Earnie das AC-Limit, wenn der Plan PV abregelt (beim Hybrid-Wechselrichter auch um die geplante Ladung der Batterie, denn sie wird vor der AC-Seite geladen), sonst schreibt es die Nennleistung. `read_only` („Nur lesen“): Earnie schreibt kein AC-Limit und regelt diese PV nie ab. `limits_only` schreibt beim Wechselrichter ebenfalls kein AC-Limit; der Hauskonfigurator bietet den Wert nur an, wenn er schon gespeichert ist. Für `full` und `limits_only` ist `set_inv_ac_power_limit` ein Pflichtsignal. |
| `owned_by` | Batterie-ID bei integrierten Wechselrichtern (EcoFlow / physische Powerstation). Betrifft nur Oberfläche und Lebenszyklus: Anlegen, Anzeigen und Löschen geschehen zusammen mit der Batterie. |

**Einmal-Migration** älterer Konfigurationen (`batteries[].kind` oder fehlendes `inverters[]`): `python -m scripts.migrate_inverters_once --config-dir <config>` (mit `--dry-run` ohne Schreiben; ohne `--dry-run` wird geschrieben). Danach `kind` entfernen, da der Loader Restbestände sofort mit Fehler ablehnt.

**EHAL-Bindings:**

- **Batterien:** entity-scoped `ess.{slug}.*` in `batteries[].ehal_bindings`.
- **Wechselrichter:** `inv.{slug}.*` in `inverters[].ehal_bindings`.
- **PV-Felder:** optional `pv.{slug}.*` in `pv_systems[].ehal_bindings`.

In [EHAL-Com](../ui/ehal-com.md) erscheinen Hausspeicher, **physische** Powerstations, Wechselrichter und PV-Felder als Mapping-Entities. **Virtuelle** Powerstations haben kein eigenes Binding und nutzen die Hausbatterie. Speichern schreibt `components.json`, nicht `house_profiles.json`.

Die Quellenwahl `ess.{slug}.set_ess_source_select` gibt es nur an physischen `standby_backup`-Batterien, nicht in der Anlagen-Zeile. Die übrigen ESS-Felder gehören zur Batterie-Zeile. Loxone-Merker für mehrere Speicher tragen den Slug als Infix: `Earnie_Batterie_<Slug>_…`. Einmal-Migration von anlagenweiten (plant-flachen) Bindings auf die Batterie, inkl. Quellenwahl → Standby-Backup: `python -m scripts.migrate_ess_bindings_once --config-dir <config>`.

## Anlagen-Topologie (Live): drei Fragen

Vor dem Live-Betrieb muss die Wurzel der Bilanz klar sein: ein Zähler, ein Tarif und höchstens ein Regler auf diesen Zähler.

1. **Sitzt der Zähler direkt am Hausanschluss?** → `plant.grid_meter.at_house_connection` in `house_profiles.json` (Hauskonfigurator → **Netzanschluss & Netzentgelt**, Kasten „Anlagenweit“).
2. **Gibt es nur einen Tarif?** → `plant.grid_meter.single_tariff` (kein zweiter Abrechnungszähler hinter demselben Mapping).
3. **Regelt ein anderes Gerät selbst auf diesen Zähler?** → Hausbatterie mit `regulates_on: grid` (Eigenverbrauch / Zero-Export) oder `none` (folgt nur den Sollwerten). Fremdregler zählen ebenfalls mit; `control: read_only` heißt nur, dass Earnie nicht schreibt.

Im Live-Betrieb müssen beide `plant.grid_meter`-Flags `true` sein. Migration bestehender Anlagen:

```text
python -m scripts.migrate_topology_once --config-dir <config-dir>
```

Das Skript setzt `regulates_on: grid` für jede Hausbatterie und legt `plant.grid_meter` mit `true`/`true` an. Danach die drei Fragen bestätigen. Szenario-Explorer und Backtesting sind von den Live-Ablehnungen ausgenommen. Schema-Regeln, etwa eine Batterie an einem `pv_string`-Wechselrichter, gelten überall.

**Live-Bilanz:**

- **Speicherleistung:** Das Anlagen-`sens_ess_power` ist die Summe der gemappten `ess.{id}.sens_ess_power` aller netzgekoppelten Hausbatterien des Ist-Szenarios. Fehlt dort ein Binding oder ein Wert, ist das ein Fehler. Eine Batterie, die nur zum Vergleich in den Komponenten steht, zählt nicht mit. Meldet sie trotzdem Leistung, schreibt Earnie einmal eine Warnung ins Log, weil diese Leistung sonst als Hauslast erscheint.
- **PV bei mehreren Wechselrichtern:** Bei mehreren netzgekoppelten Wechselrichtern mit PV bildet Earnie die Anlagen-PV immer als Summe der gemappten `inv.*`/`pv.*`-Leistungen (× η_inv). Ein flaches Anlagen-PV-Mapping wird in diesem Fall nicht verwendet; unvollständige Mappings führen zu einem Fehler.
- **Abgeleitete Hauslast:** Eine negative Restbilanz unterhalb der Toleranz (`plant.balance_tolerance_pct` / `balance_tolerance_w`, Defaults 5 % / 100 W) gilt als Telemetrie-Fehler. Earnie setzt sie nicht stillschweigend auf `0`.

Details: [EHAL-Spec § Plant topology](../referenz/ehal.md) (Entwickler-Doku auf Englisch).

## Steuerbarkeit (`control`)

| Wert | MILP | Live-Sollwerte |
|------|------|----------------|
| `full` | Netzladen und Batterie-Export erlaubt | Zwangsladen / Zwangsentladen / Entladesperre / Automatik |
| `limits_only` | Nur PV-Überschuss laden, nur Hauslast decken | Nur Automatik / Entladesperre (Lade-/Entladegrenzen) |
| `read_only` | Eigenverbrauch-Kopplung (kein freier Fahrplan) | Keine ESS-Sollwerte. Beim Umstellen gibt Earnie die zuletzt gesendeten Werte einmal frei: Automatik, keine erzwungene Leistung, volle Lade- und Entladegrenze |

Bei Loxone ist mit `full` zusätzlich der Steuerbefehl `set_ess_mode` ein Pflichtsignal, weil Virtual Inputs den letzten Wert halten und Automatik nur über `set_ess_mode = 0` erkennbar ist (siehe [Loxone-Anbindung](../einrichtung/loxone-anbindung.md#batteriesteuerung)).

Verlangt `control` mehr, als das EHAL-Mapping hergibt (z. B. `full` ohne `set_ess_active_power` und ohne `plant.ha_ess_force`), warnt EHAL-Com. Für Huawei ohne Wirkleistungs-Entity gibt es optional `plant.ha_ess_force` (`driver: huawei_solar`, `device_id`, `duration_min`: ganze Minuten von 1 bis 1440, fehlt = 20; 0 lehnt Earnie beim Laden ab), siehe [EHAL-Spec](../referenz/ehal.md) (Entwickler-Doku auf Englisch) und [EHAL-Com](../ui/ehal-com.md).

<a id="einspeisegrenze"></a>

## Einspeisegrenze

Optional lässt sich im Hauskonfigurator eine statische Obergrenze für die Einspeisung setzen (`plant.max_export_power_kw`). Die wirksame Obergrenze ist das Minimum aus:

- dem Wert aus dem Hauskonfigurator,
- der vom Smarthome gemeldeten Grenze über EHAL (inbound, `get_grid_export_power_limit`),
- **0**, wenn der Einspeisetarif negativ ist (Einspeisung kostet dann Geld).

Gilt keine Begrenzung, schreibt Earnie die maximal mögliche Einspeisung der Anlage auf `set_grid_export_power_limit`. Dafür summiert Earnie über alle netzgekoppelten Wechselrichter `min(max_ac_power_kw, PV-kWp begrenzt durch max_pv_input_kw + Zwangsentlade-kW)`:

- **Insel-Wechselrichter** zählen nicht.
- **Ohne Wechselrichter in der Anlagen-Topologie** (keine Wechselrichter angelegt) rechnet Earnie mit der Summe aus PV-kWp und max. Entladeleistung der Batterien mit `control = full`. Batterien mit `limits_only` oder `read_only` zählen nicht. Powerstations (`type: powerstation`) zählen nicht mit, da sie nicht ins Hausnetz zurückspeisen.
- **Ist das Ergebnis 0 oder unbekannt** (weder PV-kWp noch Zwangsentladeleistung hinterlegt bzw. keine netzgekoppelten Wechselrichter), schreibt Earnie als Obergrenze `1000` kW (EHAL: 1 000 000 W).

Die Umsetzung im Smarthome-System (z. B. Abregelung in Loxone Config) beschreibt die jeweilige Anbindungs-Doku, für Loxone die [Loxone-Anbindung](../einrichtung/loxone-anbindung.md).

## SOC-Verhalten

Der Parameter `battery_wear` kann niedrigere End-SOCs wirtschaftlich bestrafen. Das ist ein weicher Anreiz, unabhängig vom Modus. Der Block gehört zum jeweiligen Eintrag in `components.json` → `batteries[]`.

Block `planning_horizon` in `config.json`:

```json
"planning_horizon": {
  "mode": "sunrise_window"
}
```

Details: [Spezifikation Sunset-Planungshorizont](../dev/done/planning-horizon-sunset.md) (Entwickler-Doku).

## Batterieverschleiß (`battery_wear`)

Die Optimierung nutzt ein lineares Amortisationsmodell in der Zielfunktion. Pro kWh Durchsatz (Laden **oder** Entladen) kommt ein Verschleiß-Anteil hinzu:

`ct/kWh = cycle_cost_fraction × replacement_cost_euro / expected_cycles / battery_capacity_kwh × 100`

Beispiel (5 kWh, 1500 €, 6000 Zyklen, 50 % zyklenbedingt): **2,5 ct/kWh**.

| Parameter | Bedeutung |
| --------- | --------- |
| `enabled` | `false` = kein Verschleiß-Term (explizit aus); `true` = die Parameter unten sind Pflicht |
| `replacement_cost_euro` | Ersatzkosten der Batterie |
| `expected_cycles` | Angenommene Vollzyklen bis zum Ersatz |
| `cycle_cost_fraction` | Anteil der Kosten, der auf Zyklen entfällt (Rest: Kalenderalterung) |

Im Hauskonfigurator unter **Batterien** schaltet die Checkbox „Verschleiß berücksichtigen“ die drei Parameter frei. Direktes Bearbeiten von `components.json` ist ebenfalls möglich.



## Ist-Szenario vs. `config.json`

Auf der Seite **Szenarienkonfigurator** erfolgt die Auswahl der Entitäts-Referenzen für das Ist-Szenario (PV und Batterien als Mehrfachauswahl). Earnie speichert das Ist-Szenario in `backtesting_scenarios.json` (`live_scenario_id` in `config.json`, Standard: `live`). Die PV- und Batterie-Entitäten selbst entstehen im **Hauskonfigurator**. Die Bezeichnung des Ist-Szenarios ist fest.

## Szenarien

Varianten lassen sich im Szenario-Explorer mit dem Referenz-Szenario (dem Ist-Szenario) vergleichen, ohne den Produktivbetrieb zu ändern, etwa ein größerer Speicher, mehrere PV-Felder oder ein anderer Strom-Tarif. Dafür weitere Einträge in `backtesting_scenarios.json` anlegen (siehe [Überblick](overview.md)).
