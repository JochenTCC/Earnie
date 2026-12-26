# Flexible Verbraucher

Steuerbare Verbraucher (Pool, E-Auto, Wärmepumpe, Filter, Generics) liegen im **Hausprofil** (`earnie_env/config/house_profiles.json`). Live-Parameter und Bindings stehen dort je Verbraucher unter `consumers[].ehal_bindings`. Ein Block `flexible_consumers[]` in `config.json` (auch `[]`) bricht den Start mit einer Fehlermeldung ab; der Migrations-Assistent (`python -m scripts.migrate_config`) löscht einen leeren Block. Enthält er noch Einträge, bricht die Migration ab: Verbraucher dann zuerst im Hausprofil anlegen und den Block danach löschen. Eine doppelte `id` im Hausprofil ist ein Konfigurationsfehler.

Die Optimierung legt fest, **wann** die Verbraucher laufen. Ob die Anlage technisch laufen kann, entscheidet sie nicht. Die Freigabe an das Smarthome ist ein 0/1-Signal (E-Auto: Leistungs-Sollwert + PV-Follow). Die Feldnamen unten gelten für die aufgelöste Flex-Struktur im Hausprofil.

## Pflichtfelder (je Verbraucher)

| Feld | Bedeutung |
| ---- | --------- |
| `id` / `id_locked` / `id_provisional_label` | Interne Kennung bzw. EHAL-Slug (z. B. `eauto`). Neue Einträge starten freigegeben (`id_locked: false`, Startwert in `id_provisional_label`). Die erste geänderte **Bezeichnung** setzt `id` aus dem Label und sperrt die Kennung. Bestehende Einträge ohne Flag gelten als gesperrt. |
| `name` / `label` | Anzeigename in Charts und UI |
| `nominal_power_kw` | Nennleistung für die MILP |
| `chart_color_index` | Optional: Farbindex 0–7 für Chart 1 und Sankey. Fehlt er, vergibt Earnie die Farbe automatisch (siehe [Charts](../ui/charts.md)). |
| `optimizer_enabled` | `false` = von der Optimierung ausgeschlossen |
| `bidirectional` | Nur Typ `ev`, optional (`true`/`false`, fehlt = `false`): Die Wallbox kann entladen (V2G). Der Autoakku fließt dann in die [Earnie-Points](../einrichtung/betrieb.md#earnie-points) ein (mindestens 1 Punkt). Im Hauskonfigurator: **Wallbox bidirektional (V2G)**. |

## Abwesenheits- / Urlaubsmodus (Live)

<a id="abwesenheitsmodus-live"></a>

Die folgenden Hausprofil-Felder wirken nur in der **Live**-Optimierung; der Szenario-Explorer bleibt unverändert.

| Feld | Ort | Bedeutung |
| ---- | --- | --------- |
| `absent_mode_enabled` | Verbraucher | „Inaktiv wenn abwesend“. Bei wirksamem Modus nimmt Earnie diese Verbraucher aus der Live-MILP. Die Haus-Wärme hat das Feld nicht, sie wird über `thermal.absent_mode_enabled` abgesenkt. |
| `thermal.absent_mode_enabled` | Profil (Gruppe Abwesenheit) | „Heizung absenken wenn abwesend“. Bei wirksamem Modus bleibt die Haus-Wärme in der Planung, mit abgesenkter Solltemperatur. |
| `thermal.absent_temp_reduction_c` | Profil (Gruppe Abwesenheit) | Absenkung in K; Live-Soll = `target_temp_c` − Absenkung. Warmwasser (`persons`) ist dann 0. |
| `plant.ehal_bindings.sens_absent_mode` | Plant | Optionales Smarthome-Signal 0/1, per **oder** mit der Abwesenheit im Cockpit verknüpft. Live-Lesen über das aktive EHAL-Backend: Loxone-VO/Merker (Default-Name `Earnie_Abwesend`), HA-Entity (`binary_sensor` / `input_boolean` / …), OpenEMS-Kanal als `componentId/ChannelId` |

Der Modus ist wirksam, sobald die Abwesenheit im [Cockpit](../user-manual/Benutzer-Handbuch-Earnie.md#cockpit) läuft (bis zum Rückkehrdatum) **oder** das EHAL-Live-Signal aktiv ist (alle Backends). Die Abwesenheit im Cockpit wirkt dabei **backend-unabhängig**; eine Abwesenheit aus dem Smarthome kann das Cockpit nicht aufheben. Der Hauskonfigurator zeigt in der Gruppe **Abwesenheit** den Zustand und, bei eingeschalteter Heizung, die Absenkung. Verbraucher mit Opt-in nimmt Earnie aus der Live-MILP-Liste. Die Haus-Wärme bleibt in der Optimierung, mit reduzierter Solltemperatur, wenn „Heizung absenken wenn abwesend“ an ist. Die Energiereserven virtueller Powerstations hält Earnie im Abwesenheitsmodus nicht. Nach der Rückkehr lädt es sie neu, siehe [Virtuelle Powerstation](batterie-pv.md#reserve-abwesenheit).

<a id="personen-richtwert-haushaltsstrom"></a>

## Personen und Richtwert Haushaltsstrom (Hausprofil)

Direkt unter dem **Jahresverbrauch** steht im Hauskonfigurator das Feld **Personen im Haushalt** (`persons`, Standard 2). Es gilt für jedes Haus, auch bei ausgeschaltetem „Heizung betrachten“. Earnie nutzt es für den Warmwasserbedarf der Heizung und für einen Richtwert zum Jahresverbrauch.

Darunter vergleicht Earnie den **Haushaltsstrom** des Profils mit dem Richtwert aus SUSI (Energieinstitut Vorarlberg):

| Personen | Richtwert Haushaltsstrom |
| -------- | ------------------------ |
| 1 | 1.700 kWh/a |
| 2 | 3.400 kWh/a |
| 3 | 4.200 kWh/a |
| ab 4 | 4.700 kWh/a |

- **Haushaltsstrom** = Jahresverbrauch minus Haus Wärme, E-Auto und Pool (Typ `thermal_rc`), denn der Richtwert enthält keinen Strom für Heizung, E-Auto oder Pool. Geräte-Verbraucher (z. B. Waschmaschine) gehören zum Haushaltsstrom und bleiben drin. Der Heizstab hat keinen eigenen Jahresverbrauch.
- Weicht der Haushaltsstrom um **mehr als ±40 %** vom Richtwert ab, zeigt Earnie eine Warnung. Sie ist nur ein Hinweis zum Prüfen von Jahresverbrauch, Personenzahl und Verbrauchern; gespeichert wird trotzdem.
- Bei ausgeschaltetem „Heizung betrachten“ plant Earnie die Haus-Wärme nicht und zieht sie nicht ab. Ein Heizungsstrom (z. B. einer Wärmepumpe) steckt dann im Haushaltsstrom; Earnie weist darauf hin.

**USt-Abzug (`vat_deductible`):** Das Hausprofil trägt außerdem das Feld `vat_deductible` (`true` = der Betreiber kann die Vorsteuer abziehen, Standard `false`). Earnie wertet es noch nicht aus und rechnet unverändert; im Hauskonfigurator gibt es dafür noch kein Feld, Speichern behält den Wert aus der Datei.

<a id="gebäude--wärmebedarf-hausprofil"></a>

## Gebäude / Wärmebedarf (Hausprofil)

Die wärmetechnischen Eigenschaften gehören zum Haus, nicht zur Heizung. Im Hauskonfigurator stehen sie in der Gruppe **Heizung** des Hausprofils, nach den Verbrauchern: Gebäude, das Heizsystem, Regelung, Wärmegewinne und unter **Experte** der Verlustkoeffizient H. Die Absenkung bei Abwesenheit steht in der Gruppe **Abwesenheit**.

**Schalter „Heizung betrachten“** (`heating_enabled`):

- **Aus** (Standard für ein neues Haus): Gebäudefelder und Heizsystem sind ausgeblendet, die Heizung wird nicht geplant. Ihr Verbrauch bleibt in der Grundlast. Wer die Heizung nicht betrachten will, gibt hier nichts ein.
- **An:** Earnie plant die Heizung mit den Gebäudedaten dieser Gruppe. Sie gelten für jedes Heizsystem und werden nur einmal eingegeben. Das Heizsystem selbst ist der Block **Heizsystem** unter den Gebäudedaten; in der Datei ist es der Verbraucher „Haus Wärme“ (`thermal_annual`), in der Liste der Verbraucher steht er nicht. Hat das Profil noch kein Heizsystem, legt das Einschalten es mit Vorschlagswerten an (Luft-Wärmepumpe, 10 kW, Heizflächenleistung 70 W/m²). Steht der Schalter schon auf an und fehlt das Heizsystem (z. B. nach einer Bearbeitung der Datei von Hand), zeigt die Gruppe einen Hinweis und den Button **Heizsystem anlegen**.
- Ausschalten löscht nichts: Gebäudedaten und Heizsystem bleiben gespeichert und sind beim Wiedereinschalten unverändert da. Ein Szenario, das für dieses Haus ein Heizsystem wählt, meldet bei ausgeschaltetem Schalter einen Fehler.

| Feld | Bedeutung |
| ---- | --------- |
| `thermal.living_area_m2` | Wohnfläche (m²) |
| `thermal.building_class` | Gebäudeklasse 1–4 (bestimmt den HWB, wenn kein genauer Wert angegeben ist) |
| `thermal.hwb_kwh_m2` | Optional: genauer Heizwärmebedarf (kWh/m²a) laut Energieausweis, bezogen auf die Bruttogrundfläche |
| `thermal.gross_floor_area_m2` | Optional: Bruttogrundfläche BGF (m²). Fehlt sie, rechnet Earnie mit Wohnfläche × 1,25 (siehe [Heizwärme und Gewinne](#heizwaerme-und-gewinne)) |
| `thermal.building_mass` | Bauweise `leicht` / `mittel` / `schwer` (Wärmekapazität nach DIN V 18599-2) |
| `thermal.target_temp_c` | Solltemperatur (°C) |
| `thermal.house_tolerance_c` | Heizband-Toleranz (K) um die Solltemperatur |
| `thermal.comfort_below_k`, `thermal.comfort_above_k` | Komfortband für Earnie: so viele K darf Earnie das Haus unter bzw. über die Solltemperatur bringen; beide 0 (Standard) = Gebäude nicht als Speicher nutzen. Höchstens 3 K. Siehe [Gebäude als Speicher](#haus-wärme-gebäude-als-speicher) |
| `thermal.comfort_area_share` | Anteil der Wohnfläche, deren Räume beim Komfortband mitmachen (0,05 bis 1, Standard 1,0) |
| `thermal.heating_limit_c` | Heizgrenze: im Live-Speicherplan kein Raumwärmebedarf oberhalb dieser Außentemperatur. Im Jahresmodell nur Startwert der H-Kalibrierung; dort ergibt sich die Heizpause aus den Gewinnen |
| `thermal.house_heat_loss_kw_per_k` | Optional: Verlustkoeffizient H (kW/K); fehlt er, kalibriert Earnie H aus dem HWB |
| `thermal.solar_gains` | Solare Gewinne durch die Fenster, siehe [Heizwärme und Gewinne](#heizwaerme-und-gewinne) |
| `baseload_internal_gain_factor` | Am Hausprofil: Anteil der Grundlast, der das Haus mitheizt (Standard 0,8) |
| `thermal.absent_mode_enabled`, `thermal.absent_temp_reduction_c` | Absenkung bei Abwesenheit, siehe [Abwesenheitsmodus](#abwesenheitsmodus-live) |
| `persons` | Personen im Haushalt (Warmwasserbedarf); steht direkt am Hausprofil, im Hauskonfigurator neben dem Jahresverbrauch (siehe [Richtwert Haushaltsstrom](#personen-richtwert-haushaltsstrom)) |

```json
{"id": "haus", "heating_enabled": true, "persons": 3,
 "thermal": {"living_area_m2": 140, "hwb_kwh_m2": 55, "building_mass": "mittel",
             "target_temp_c": 21.5, "absent_mode_enabled": true},
 "consumers": [{"id": "wp", "type": "thermal_annual", "heating_system_id": "heating_haus"}]}
```

Fehlende Felder bekommen die Standardwerte aus `house_profiles.schema.json`. Eine negative Wohnfläche, ein eingetragener `hwb_kwh_m2` oder `house_heat_loss_kw_per_k` von 0 oder kleiner und ein `absent_mode_enabled`, das nicht `true` oder `false` ist, lehnt Earnie beim Laden mit einer Meldung ab, die Hausprofil und Feld nennt. Wer den Wert der Gebäudeklasse bzw. das kalibrierte H nutzen will, lässt `hwb_kwh_m2` bzw. `house_heat_loss_kw_per_k` leer. Ein Haus hat höchstens eine Haus-Wärme. Gebäudefelder am Verbraucher lehnt Earnie beim Laden ab; ältere Konfigurationen stellt die [Migration](../einrichtung/betrieb.md) um (`dm5.house_thermal`).

<a id="heizwaerme-und-gewinne"></a>

### Heizwärme und Gewinne

**Jahres-Heizwärme = HWB × Bruttogrundfläche.** Der HWB im Energieausweis bezieht sich auf die Bruttogrundfläche (BGF), nicht auf die Wohnfläche. Ohne `gross_floor_area_m2` rechnet Earnie wie SUSI mit BGF = Wohnfläche × 1,25. Die Wärmekapazität des Hauses (Bauweise) rechnet weiter mit der Wohnfläche. Ohne genauen HWB gilt der Wert der Gebäudeklasse, ebenfalls je m² BGF.

**Interne Gewinne.** Strom, der im Haus verbraucht wird, wird zum größten Teil zu Raumwärme und senkt den Heizbedarf. Earnie rechnet dafür keine Pauschale in W/m², sondern nimmt die modellierten Verbräuche:

| Quelle | Feld | Standard |
| ------ | ---- | -------- |
| Grundlast (Jahresverbrauch minus modellierte Verbraucher) | `baseload_internal_gain_factor` am Hausprofil; im Hauskonfigurator **Grundlast als Wärme im Haus** | 0,8 |
| Geräte (Typ `generic`) | `internal_gain_factor` am Verbraucher; im Hauskonfigurator **Interner Gewinn (Wärme)**, letztes Feld des Verbrauchers, sichtbar nur bei eingeschalteter Heizung oder Kühlung | 0,8 |
| E-Auto (`ev`), Pool (`thermal_rc`), Poolfilter (`pool_filter`) | `internal_gain_factor` | 0 (außen) |
| Haus Wärme (`thermal_annual`), Heizstab | `internal_gain_factor` | immer 0: ihre Wärme ist das Hausmodell selbst |

Stündliche interne Gewinne = Σ Verbraucherleistung × Faktor plus Grundlast × Faktor. Ein Haushalt mit hohem Stromverbrauch heizt sich also stärker mit als ein sparsamer. Die interne Gewinne rechnet Earnie für jedes Haus mit „Heizung betrachten“, auch ohne solare Gewinne.

**Solare Gewinne** (`thermal.solar_gains`, im Hauskonfigurator **Solare Gewinne durch Fenster**):

| Feld | Bedeutung | Standard |
| ---- | --------- | -------- |
| `enabled` | Fenstergewinne einrechnen | neues Haus: an; nach der Migration: aus |
| `window_area_m2.s` / `.e` / `.w` / `.n` | Fensterfläche je Himmelsrichtung (m², senkrecht) | Vorschlag nach SUSI |
| `g_value` | Gesamtenergiedurchlassgrad der Verglasung | 0,6 |
| `frame_shading_factor` | Abminderung für Rahmen, Laibung, Vorsprünge, Verschmutzung | 0,5 |

Gewinn je Stunde = Σ Fensterfläche × g-Wert × Abminderung × Einstrahlung auf die senkrechte Fläche (Open-Meteo, vier Flächen Süd/Ost/West/Nord). Der Vorschlag im Hauskonfigurator folgt dem SUSI-Quader: BGF über 2 Geschosse, Seitenverhältnis 1,5, Geschosshöhe 2,6 m, Fensteranteil der Fassade Süd 20 %, Ost/West 10 %, Nord 6 %. Die Verschattung durch Gelände und Nachbargebäude kommt über den [Horizont](batterie-pv.md#horizont) des Hausprofils dazu: Steht die Sonne dahinter, entfällt die direkte Einstrahlung auf die Fenster.

```json
"thermal": {"living_area_m2": 140, "hwb_kwh_m2": 55, "gross_floor_area_m2": 180,
            "solar_gains": {"enabled": true,
                            "window_area_m2": {"s": 12, "e": 4, "w": 4, "n": 3.5},
                            "g_value": 0.6, "frame_shading_factor": 0.5}},
"baseload_internal_gain_factor": 0.8
```

**H wird mit den Gewinnen kalibriert.** Der HWB ist bereits ein Netto-Wert nach Gewinnen. Earnie bestimmt den Verlustkoeffizienten H deshalb so, dass die Jahres-Heizwärme nach Abzug der Gewinne wieder HWB × BGF ergibt. Der Jahresbedarf bleibt also gleich, er verteilt sich nur anders: mehr Heizung in kalten Nächten und im Winter, weniger an sonnigen Tagen und in der Übergangszeit. Überschüssige Gewinne heizen das Haus über die Solltemperatur hinaus, höchstens um 3 K (darüber wird gelüftet oder verschattet). Ein fest eingetragenes H (`house_heat_loss_kw_per_k`) bleibt unverändert; dann senken die Gewinne den Jahresbedarf.

Die Live-Planung rechnet mit denselben Gewinnen. Die Fenster-Einstrahlung kommt aus der Open-Meteo-Prognose; fällt sie aus, nimmt Earnie die Werte des Vorjahres und schreibt eine Warnung ins Log. Die Grundlast kommt aus der Verbrauchsprognose, die Geräte aus ihren Zeitplänen. Bei einer Heizsystem-Variante im Szenario bleibt die Grundlast die des eingebauten Systems.

Solare Gewinne brauchen stündliche Wetterdaten. Ohne Open-Meteo-Archiv, also nur mit dem Offline-Klima aus Tageswerten, bricht die Berechnung mit einer Meldung ab.

Wetterdaten: [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), siehe [Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen).

**Stunden nach dem Archivende:** Das Open-Meteo-Archiv reicht nur bis wenige Tage vor heute. Für spätere Stunden nimmt das Klimamodell (modellierte PV, Heizung, Kühlung) denselben Tag und dieselbe Stunde des letzten vollständigen Archivjahres und schreibt das ins Log (je Planungslauf und Art). Ein neues Referenzjahr gilt erst ab dem 8. Januar, weil die letzten Dezembertage bis dahin vorläufige Werte sind. Die Poolheizung (`thermal_rc`) rechnet in diesem Fall das ganze Jahr mit dem letzten vollständigen Archivjahr. Ein Schaltjahr hat im Klimamodell 8784 Stunden; fällt der 29. Februar auf ein Referenzjahr ohne diesen Tag, gilt der 28. Februar.

<a id="kuehlung"></a>

### Kühlung (Klimaanlage)

Eine Klimaanlage ist kein eigener Verbraucher, sondern die umgekehrte Wärmequelle des Hausmodells. Sie steht als Block `cooling` am Verbraucher „Haus Wärme“ (`thermal_annual`). Eingeschaltet wird sie mit dem Schalter `cooling_enabled` am Hausprofil, im Hauskonfigurator **Kühlung betrachten** im Abschnitt **Kühlung**.

| Feld | Bedeutung | Standard |
| ---- | --------- | -------- |
| `cooling_enabled` (Hausprofil) | Kühlung im Hausmodell rechnen | aus |
| `cooling.type` | `split`: eigenes Klimagerät (Split oder Monoblock). `heat_pump`: die Wärmepumpe des Heizsystems kühlt (reversibel, nur mit Wärmequelle Wärmepumpe) | Pflicht; im Hauskonfigurator Klimagerät |
| `cooling.seer` | Saisonale Kälteleistungszahl: Kälte je kWh Strom (Datenblatt) | Klimagerät 5,0, Wärmepumpe 4,0 |
| `cooling.cooling_power_kw` | Kälteleistung in kW (thermisch, nicht die Stromaufnahme) | 3,5 |
| `cooling.setpoint_c` | Ab dieser Raumtemperatur kühlt das Gerät (°C) | 26 |

```json
"cooling_enabled": true,
"consumers": [{"id": "haus_waerme", "type": "thermal_annual", "heating_system_id": "heating_haus",
               "cooling": {"type": "split", "seer": 5.0, "cooling_power_kw": 3.5, "setpoint_c": 26}}]
```

So rechnet Earnie:

- Das Hausmodell läuft stündlich mit denselben solaren und internen Gewinnen wie die Heizung. Liegt die Raumtemperatur über dem Sollwert, nimmt die Klimaanlage die überschüssige Wärme heraus, höchstens mit ihrer Kälteleistung. Ein zu kleines Gerät lässt das Haus also wärmer. Strom je Stunde = Kälte / SEER.
- Vorher wird gelüftet: Das Haus kühlt über Fenster und Verschattung bis Solltemperatur + 3 K ab, solange es draußen kühler ist. Die Klimaanlage läuft deshalb vor allem an heißen Tagen, wenn die Außenluft selbst über dem Kühl-Sollwert liegt. Ohne solare Gewinne kühlt sie in Mitteleuropa kaum.
- Der Strom der Klimaanlage ist ein **fester Verbraucher**. Earnie zieht ihn von der Grundlast ab, rechnet ihn stündlich in die Verbrauchsprognose (Live und Szenarien-Explorer) und zeigt ihn im Hauskonfigurator als „Klimaanlage im Hausmodell: … kWh/a Strom“ sowie als eigene Reihe „Klimaanlage“ im Gesamt-Lastverhalten und in den synthetischen Verbrauchsdaten des Szenarien-Explorers. Nach dem Einschalten meldet der Szenarien-Explorer die synthetischen Verbrauchsdaten als veraltet; neu erzeugen. Beim Richtwert Haushaltsstrom zählt er wie die Heizung nicht mit.
- Im Live-Betrieb steckt der Strom der Klimaanlage in der gemessenen Grundlast, weil sie keinen eigenen Zähler hat. Earnie rechnet ihn dort mit dem Wetter der gemessenen Stunden heraus, bevor es ihn für die geplanten Stunden wieder ergänzt. Er zählt also nur einmal. Lässt sich das Wetter nicht laden, nimmt Earnie das Referenzjahr und schreibt eine Warnung ins Log.
- Earnie plant die Klimaanlage noch nicht als flexiblen Verbraucher und schaltet sie im Live-Betrieb nicht. Der Kühlstrom ist nie Teil des Wärmepumpen-Tagesziels.
- „Kühlung betrachten“ ist unabhängig von „Heizung betrachten“. Ist die Heizung aus, rechnet das Hausmodell die Heizung trotzdem mit, damit die Raumtemperatur stimmt; ihr Strom bleibt dann aber in der Grundlast. Die Kühlung braucht das Hausmodell, also einmal ausgefüllte Gebäudedaten und einen Verbraucher „Haus Wärme“.
- In den [Earnie-Points](../einrichtung/betrieb.md#earnie-points) zählt ein Klimagerät wie eine Wärmepumpe (1 Punkt). Eine reversible Wärmepumpe zählt nur einmal.

Ein Verbraucherfeld `appliance_kind: "air_conditioner"` entfernt die Migration `dm5.house_cooling` (siehe [Betrieb](../einrichtung/betrieb.md)).

## Tagesenergie-Ziel

| Feld | Bedeutung |
| ---- | --------- |
| `daily_target_kwh` | Festes 24-h-Ziel in kWh (bei `daily_target_source: config`) |
| `daily_target_source` | `config` = fester Wert / `charging_schedule`; `historical` = Profil aus der Vergangenheit; `loxone` = Live-EHAL-Wert in kWh (Config-Enum-Name historisch); `loxone_remaining_hours` = Live-Schulden in Stunden × `nominal_power_kw` (Pool-Filter); `thermal` = RC-Modell (Pool-Heizung) |
| `min_on_quarterhours` | Mindestlaufzeit pro Einschaltung in 15-Minuten-Slots |
| `path_historical_log` | Historische Leistungs-CSV (Offline → `cons_data`; typisch ein Loxone-Export). Wird aus dem Hausprofil nur für den Pool-Filter übernommen; der Loxone-Log-Import (`integrations/loxone_log_import.py`) dient Migration und Tests |
| `signal_type` | `power` (kW) oder `binary` (Ein/Aus × `nominal_power_kw`) |
| `log_signal_type` | Optional: abweichendes Format nur für `path_historical_log` |

**Live-Wert für heute fehlt:** Lässt sich bei `daily_target_source: loxone` der Live-Wert für heute nicht lesen (kein Binding, kein Wert oder ein negativer Wert), nimmt Earnie `daily_target_kwh` und schreibt eine Warnung ins Log, die Verbraucher und Merker nennt. Den bis jetzt geloggten Verbrauch von heute nimmt Earnie dafür nie, denn er deckt nur einen Teil des Tages ab.

**Tage ohne Verbrauchsdaten:** Holt sich ein Ziel einen vergangenen Tag aus `cons_data.csv` (`historical`, oder `loxone` / `loxone_remaining_hours` für einen anderen Tag als heute) und hat dieser Tag dort keine Zeilen, nimmt Earnie im Live-Betrieb `daily_target_kwh` und schreibt eine Warnung ins Log. Fehlen an einem Tag nur einzelne Stunden, zählen sie mit 0 kW, ebenfalls mit Warnung. Szenario-Explorer und Backtesting rechnen geloggte Tage dagegen nur mit vollständigen Daten: Fehlt in `cons_data.csv` ein Tag oder eine Stunde, die ein Rechenfenster braucht, bricht die Rechnung mit Datum und fehlenden Stunden ab (siehe [Benutzerhandbuch](../user-manual/Benutzer-Handbuch-Earnie.md#verbrauchsdaten-erzeugen-und-prüfen)). Dasselbe gilt für den Kostenvergleich eines historischen Tages. Am Tag der Sommerzeit-Umstellung gelten 23 Stunden als vollständig.

## Smarthome-Anbindung pro Verbraucher (EHAL)

| Verbraucher | Lesen (EHAL) | Schreiben (EHAL) |
| ----------- | ------------ | ---------------- |
| Pool, Wärmepumpe, Filter | `ehal_bindings` / Leistung (`sens_*` bzw. Flex-Power) | `ehal_bindings` Freigabe (`set_enable` / Flex-Enable, 0/1) |
| E-Auto | EVCS-Telemetrie (`sens_evcs_*`, …) | `set_evcs_max_current`, `set_evcs_mode` / PV-Follow |

Optional lässt sich die Leistung anderer Verbraucher vom Ist-Wert abziehen (Pool − Filter).

Feldnamen und Mapping-UI: [EHAL-Com](../ui/ehal-com.md). Loxone-Default-Namen und VO/VI-Vorlagen: [Loxone-Signale](../referenz/loxone-signals.md) (auf Englisch).

## Pool: `thermal_control`

Bei `daily_target_source: thermal` leitet das RC-Modell das Tagesenergie-Ziel aus Wassertemperatur und Umgebung ab.

**Live:** Die Optimierung führt die Wassertemperatur über den ganzen Planungshorizont, Viertelstunde für Viertelstunde, mit derselben Messung und Außentemperatur-Prognose wie das RC-Modell. Das Wasser bleibt zwischen `setpoint_c − tolerance_c` und `setpoint_c + tolerance_c` (Werte aus dem Smarthome, sonst aus der Konfiguration). Wann geheizt wird, entscheidet der Optimierer nach Preis: Er heizt in den günstigsten Viertelstunden, die das Band halten, auch nach Mitternacht. Liegt das Wasser beim Start unter dem Band, heizt Earnie es so schnell wie möglich zurück ins Band. Die heute schon gelieferte Energie steckt in der gemessenen Wassertemperatur und wird nicht noch einmal abgezogen. Hält das Band nicht (zu wenig Leistung oder Freigabe), plant der Optimierer trotzdem, mit hohen Strafkosten für die Wärme außerhalb des Bands, und meldet das im Log. Ein/Aus plant Earnie dabei wie bei der Wärmepumpe nur in den ersten 12 Stunden als echtes Schalten, danach als Anteil der Laufzeit (siehe **Fernerer Horizont** unter Live-Band).

| Feld | Bedeutung |
| ---- | --------- |
| `thermal_control.enabled` | Modell aktiv |
| `thermal_control.setpoint_c` / `tolerance_c` | Soll-Temperatur und Band |
| `thermal_control.water_volume_liters` | Wasservolumen |
| `thermal_control.heat_loss_kw_per_k` | Wärmeverlust pro Kelvin |
| `consumers[].ehal_bindings` | EHAL-Felder am Pool-Verbraucher: `sens_temperature_water`, `get_temperature_water_setpoint`, `get_temperature_tolerance_c`, `sens_heating_active`. Die Außentemperatur liegt hausweit unter `plant.ehal_bindings.sens_temperature_outside`. |
| `thermal_control.history_logs` | CSV-Pfade für die Kalibrierung; optional `heating_active_csv` / `filter_active_csv` statt einer reinen Leistungsschwelle. Mit Indikatoren zählt eine Stunde als Heizstunde, sobald die Heizung darin überhaupt lief; der Filter wird mit Nennleistung × Einschaltanteil der Stunde abgezogen |

Fehlt `nominal_power_kw` am Pool (`thermal_rc`), plant Earnie mit 2,8 kW. Diesen Vorgabewert schreibt Earnie beim Speichern nicht in die Datei. Eine eingetragene Leistung von 0 kW lehnt die Planung mit einer Meldung ab, die den Verbraucher nennt.

Details: [EHAL-Com](../ui/ehal-com.md), [Loxone-Signale](../referenz/loxone-signals.md) (auf Englisch) (Loxone-Defaults), [Pool-Filter](../dev/done/swimspa-filter.md) (Entwickler-Doku).

## Haus Wärme: Heizsystem (`heating_system_id`)

Der Verbraucher `type: thermal_annual` ist die Heizung des Hauses: Verweis auf das Heizsystem, Solarthermie-Kollektor, Verbrauchsdaten (Zähler-CSV) und Smarthome-Bindings. Die Gebäudedaten nimmt er immer aus dem Hausprofil, siehe [Gebäude / Wärmebedarf](#gebäude--wärmebedarf-hausprofil). Die Wärmeerzeugung steht in einem eigenen Katalog: `heating_systems[]` in `components.json`. Ein Eintrag enthält:

| Feld | Bedeutung |
| ---- | --------- |
| `id`, `label` | Kennung und Bezeichnung des Heizsystems |
| `heat_source` | Hauptwärmequelle, siehe [Wärmequelle](#haus-wärme-wärmequelle-heat_source) |
| `heating_power_kw` | Pflicht, > 0. Heizleistung des Wärmeerzeugers in kW thermisch (Typenschild / Auslegung), für jede Wärmequelle |
| `heating_surface_w_per_m2` | Pflicht bei Wärmepumpe, > 0, nur dort erlaubt. Leistung der Heizflächen je m² bei Normaußentemperatur; daraus folgt die Vorlauftemperatur, siehe [Wirkungsgrad je Stunde](#haus-wärme-cop-standardkennlinie) |
| `min_on_quarterhours` | Mindestlaufzeit in Viertelstunden, nur bei Wärmepumpe und Stromheizung. Ganze Zahl ab 1; einen kleineren Wert lehnt Earnie beim Laden ab |
| `heat_storage` | Optionaler Wärmespeicher, siehe [Wärmespeicher](#haus-wärme-optionaler-wärmespeicher-heat_storage) |
| `parts` | Optionaler Heizstab, siehe [Heizstab](#haus-wärme-heizstab-im-wärmespeicher-parts) |

```json
"heating_systems": [
  {"id": "heating_haus", "label": "Heizsystem Haus",
   "heat_source": {"type": "heat_pump", "heat_pump_type": "erde"},
   "heating_power_kw": 8.2, "heating_surface_w_per_m2": 25, "min_on_quarterhours": 4,
   "heat_storage": {"volume_liters": 800}}
]
```

**Heizleistung und Eingangsleistung:** Earnie leitet die Eingangsleistung aus Heizleistung und Wirkungsgrad ab: Heizleistung / JAZ bei einer Wärmepumpe, Heizleistung / Nutzungsgrad bei allen anderen Quellen. Im Beispiel sind das 8,2 kW / 4,3 ≈ 1,9 kW elektrisch. Mit dieser elektrischen Leistung plant der Optimierer Wärmepumpe und Stromheizung. Bei Brennstoffen und Fernwärme ist es die Brennstoffleistung. Sie begrenzt nur die Wärme je Stunde in der Jahressimulation, denn diese Quellen plant der Optimierer nicht. Ein Heizsystem ohne Heizleistung lehnt Earnie beim Laden ab; es gibt keinen Standardwert.

**Referenzsystem:** Der Verbraucher verweist mit `heating_system_id` (Pflicht) auf das eingebaute Heizsystem. Live-Betrieb, Grundlast und die Vorschau im Hauskonfigurator rechnen immer mit diesem System. Der Hauskonfigurator legt den Eintrag beim Speichern an (Kennung `heating_<Hausprofil-ID>`) und ändert ihn direkt im Katalog. Am Verbraucher steht nur der Verweis.

- **Ein Haus je Heizsystem:** Ein Heizsystem ist Referenzsystem höchstens eines Hauses, weil eine Änderung sonst auch die Grundlast des anderen Hauses verschiebt. Verweisen zwei Hausprofile auf denselben Eintrag (z. B. von Hand in `house_profiles.json`), lehnt Earnie das Speichern ab.
- **Nur Verweis am Verbraucher:** Die Felder der Wärmeerzeugung (`heat_source`, `heat_storage`, `parts`, `heating_power_kw`, `min_on_quarterhours`) gehören in den Katalog. Stehen sie oder `nominal_power_kw` zusätzlich am Verbraucher, lehnt Earnie die Datei beim Laden ab, statt sie still zu überschreiben.
- **Hausprofil entfernen:** Das Referenzsystem bleibt im Katalog und ist danach eine gewöhnliche Variante (änderbar, im Szenario wählbar, entfernbar).

Im Block **Heizsystem** der Gruppe **Heizung** (Hausprofil, nur bei eingeschaltetem „Heizung betrachten“) stehen:

- **Heizsystem (Referenzsystem: …):** Bezeichnung, Wärmequelle, **Heizleistung (kW, thermisch)**, Wärmespeicher und Heizstab; bei Wärmepumpe und Stromheizung zusätzlich die Mindestlaufzeit und darunter die abgeleitete elektrische Leistung („≈ … kW elektrisch bei JAZ …“), bei einer Wärmepumpe außerdem die **Heizflächenleistung (W/m²)** mit der Vorlauftemperatur darunter. Sie landen beim Speichern im Katalogeintrag des Referenzsystems. Dieselben Felder hat das Formular einer Variante im Bereich **Heizsysteme**.
- **Heizlast-Richtwert** unter der Heizleistung des Referenzsystems: ein Hinweis zur Auslegung, den Earnie nie speichert, siehe [Heizlast-Richtwert](#haus-wärme-heizlast-richtwert).
- **Solarthermie:** Kollektorfläche, Neigung, Azimut. Sie bleiben am Verbraucher. Ein neuer Kollektor startet mit 18° Neigung nach Süden.
- Darunter die Schätzung für ein Jahr, gerechnet mit den Gebäudedaten des Hausprofils und dem Wetter des letzten vollständigen Jahres am Standort:
  - **Geschätzter Wärmebedarf (kWh_th/a)** als Hauptzahl: die Wärme, die das Heizsystem liefert (Raumwärme und Warmwasser abzüglich Solarthermie). Sie hängt fast nur vom Gebäude ab. Das Heizsystem wirkt nur über die Heizleistung (reicht sie an kalten Tagen nicht, liefert es weniger Wärme) und über den Verlust des Wärmespeichers.
  - **Strombedarf mit diesem Heizsystem (kWh/a)** bei Wärmepumpe und Stromheizung bzw. **Brennstoffbedarf mit diesem Heizsystem (kWh/a Endenergie)** bei Brennstoffen und Fernwärme: Wärmebedarf / JAZ bzw. Nutzungsgrad. Bei einer Wärmepumpe rechnet Earnie jede Stunde mit ihrem COP; über das Jahr ergibt das wieder ungefähr die JAZ.

<a id="haus-wärme-heizlast-richtwert"></a>

**Heizlast-Richtwert:** Unter der Heizleistung des Referenzsystems zeigt der Hauskonfigurator, welche Heizleistung das Haus ungefähr braucht. Earnie rechnet wie der Heizrechner des Energieinstituts Vorarlberg:

Heizlast = Jahres-Raumwärme × (20 °C − Normaußentemperatur) / (Heizgradtage 20/12 × 24 h) + 0,6 kW je Person

- **Jahres-Raumwärme:** HWB × Bruttogrundfläche aus der Gruppe „Heizung“, ohne Warmwasser. Das Warmwasser deckt der Zuschlag je Person.
- **Normaußentemperatur:** das kälteste Tagesmittel der letzten 10 vollständigen Jahre im Open-Meteo-Archiv am Standort.
- **Heizgradtage 20/12:** Summe von (20 °C − Tagesmittel) über die Tage mit einem Mittel unter 12 °C, gemittelt über dieselben 10 Jahre.
- **Beispiel:** 12.000 kWh Raumwärme, −12 °C Normaußentemperatur, 3.200 Heizgradtage und 3 Personen ergeben 12.000 × 32 / (3.200 × 24) + 1,8 = 6,8 kW.
- **Nur ein Hinweis:** Der Wert landet nicht in der Konfiguration. Maßgeblich für Planung und Simulation bleibt `heating_power_kw`, die Leistung der eingebauten Anlage.
- **Ohne Archiv:** Lässt sich das Archiv nicht laden (keine Verbindung), steht dort eine Meldung statt eines Werts. Ohne Wohnfläche bittet der Hinweis darum, sie in der Gruppe „Heizung“ einzutragen.

**Heizsystem wechseln:** Das Referenzsystem ändert sich nur hier, im Abschnitt **Heizsystem** des Hauses. Ein anderes Heizsystem aus dem Katalog übernimmt ein Haus nicht; wer eine modellierte Variante eingebaut hat, trägt ihre Werte hier ein. Ändert sich die **Wärmequelle** gegenüber der gespeicherten Datei (z. B. Gas → Wärmepumpe), passen die Verbrauchsdaten des Hauses nicht mehr, denn sie stammen vom bisherigen System. Earnie speichert dann erst nach einer Wahl und zeigt direkt unter der Wärmequelle eine Warnung. Die Buttons nennen die beiden Systeme, im Beispiel Gas → Wärmepumpe:

- **Mit CSV-Messdaten** (Lastprofil des Hauses oder Zähler-CSV der Haus-Wärme): **Messdaten entfernen und zu Wärmepumpe wechseln** (entfernt Lastprofil, Batterie- und Netz-CSV des Hauses sowie die Zähler-CSV der Haus-Wärme; das PV-Profil bleibt) oder **Bei Gas bleiben**.
- **Nur mit Jahresverbrauch:** Jahresverbrauch oben an das neue Heizsystem anpassen und **Zu Wärmepumpe wechseln**, oder **Bei Gas bleiben**. Der Wechsel übernimmt den Jahresverbrauch, wie er oben steht; bei einem Neubau, dessen Jahresverbrauch schon eine Schätzung für das neue Heizsystem ist, den Wert unverändert lassen.

Alte Daten und neues Heizsystem zugleich gibt es nicht. WP-Typ, JAZ bzw. Nutzungsgrad, Leistung, Speicher und Heizstab sind Feinabstimmung und speichern ohne Warnung. Wer die Wärmequelle vor dem Speichern zurückstellt, hat nichts geändert. Eine von Hand bearbeitete `house_profiles.json` prüft Earnie nicht.

**Varianten:** Weitere Heizsysteme entstehen im Hauskonfigurator im Bereich **Heizsysteme**: Heizsystem auswählen (z. B. das Referenzsystem) und **Als neue Variante kopieren**. Dort ist das Referenzsystem eines Hauses nur lesbar, weil eine Änderung die Grundlast dieses Hauses verschiebt. Änderungen an einer Variante speichert Earnie automatisch, sobald die Eingaben gültig sind; eine Heizleistung von 0 kW wird nicht gespeichert. Ein Heizsystem, auf das ein Hausprofil oder ein Szenario verweist, lässt sich nicht entfernen. Die Auswahl im Szenario beschreibt [Heizsystem im Szenario](#heizsystem-im-szenario-heating_system_ids).

<a id="haus-wärme-wärmequelle-heat_source"></a>

### Wärmequelle (`heat_source`)

Jedes Heizsystem hat eine Hauptwärmequelle `heat_source` (Pflicht). Im Hauskonfigurator heißt das Feld **Wärmequelle**.

| Feld | Bedeutung |
| ---- | --------- |
| `heat_source.type` | `heat_pump` (Wärmepumpe), `oil` (Öl), `gas` (Gas), `pellets` (Pellets), `district_heat` (Fernwärme), `wood` (Stückholz) oder `electric_direct` (Stromheizung ohne Wärmepumpe) |
| `heat_source.heat_pump_type` | Nur bei `heat_pump`, Pflicht: `luft`, `erde` (Sole) oder `grundwasser` |
| `heat_source.efficiency` | Optional. Jahresarbeitszahl (JAZ) der Wärmepumpe bzw. Jahresnutzungsgrad der übrigen Quellen. Ohne Angabe gilt der Standardwert der Tabelle unten. |
| `heat_source.fuel_price` | Optional, nur bei Brennstoffen. Preis in der Einheit des Energieträgers. Ohne Angabe gilt der Standardpreis der Tabelle unten. |
| `heat_source.cop_points` | Optional, nur bei `heat_pump`. COP nach Quellen- und Senkentemperatur, siehe [Wirkungsgrad nach Temperatur](#haus-wärme-cop-punkte). |

**Standardwerte** (Datei `share/config/heat_source_defaults.json`, mit Quellenangabe je Wert):

| Wärmequelle | JAZ / Nutzungsgrad | Energieinhalt | Standardpreis | CO2 (g/kWh) |
| ----------- | ------------------ | ------------- | ------------- | ----------- |
| Wärmepumpe Luft / Erde / Grundwasser | 3,5 / 4,3 / 4,2 | – | Stromtarif | 156 (Strom) |
| Stromheizung | 0,99 | – | Stromtarif | 156 (Strom) |
| Öl | 0,90 | 10 kWh/l | 175 ct/l | 271 |
| Gas | 0,95 | 1 kWh/kWh | 12,11 ct/kWh | 271 |
| Pellets | 0,85 | 4.900 kWh/t | 447,7 €/t | 9 |
| Fernwärme | 0,95 | 1 kWh/kWh | 11,6 ct/kWh | 42 |
| Stückholz | 0,80 | 1.800 kWh/rm | 133 €/rm | 9 |

Quellen: Nutzungsgrade und Energieinhalte aus SUSI (Energieinstitut Vorarlberg). Die CO2-Faktoren stammen aus der Tabelle „Brennstoffe im Vergleich 2026“ des Energieinstituts Vorarlberg (Stand 16.11.2026, g CO2 je kWh Endenergie); Fernwärme steht dort nicht und kommt weiter aus Hexit (ebenfalls Energieinstitut Vorarlberg). Die Brennstoffpreise sind Stand November 2026, Haushaltspreise in Vorarlberg inkl. MwSt. und Zustellung:

- **Öl, Gas, Pellets, Stückholz:** Tabelle „Brennstoffe im Vergleich 2026“ des Energieinstituts Vorarlberg (Stand 16.11.2026). Öl ist der Jahresdurchschnitt Vorarlberg, Gas der aktuelle Preis der VKW, Pellets der Preis von proPellets Austria für 6 t ohne Einblaspauschale.
- **Stückholz:** Das Energieinstitut rechnet mit 155 €/rm bei 2.100 kWh/rm, also 7,38 ct/kWh. Earnie rechnet wie SUSI mit 1.800 kWh/rm; der Standardpreis ist deshalb auf denselben Preis je kWh umgerechnet (133 €/rm).
- **Fernwärme:** Arbeitspreis (brutto) der Nahwärmenetze der VKW 2026, Median der mittleren Tarifstufe von vier Netzen (Hard, Latschau, Sulz, Schetteregg; alle Stufen 10,0 bis 14,5 ct/kWh). Grund- und Messpreis sind nicht enthalten, weil Earnie nur die Kosten je bezogener kWh braucht.

Die Preise schwanken stark (Heizöl kostete im Herbst 2026 rund zwei Drittel mehr als ein Jahr davor). Für eine belastbare Rechnung den eigenen Preis in `fuel_price` eintragen.

**Wie rechnet Earnie mit der Wärmequelle?** Die Jahressimulation des Hauses bleibt gleich: Wärmebedarf, Warmwasser und Wärmespeicher laufen unverändert. Die Wärmequelle bestimmt nur, welche Energie dafür nötig ist:

- **Wärmepumpe:** Strombedarf je Stunde = gelieferte Wärme / COP der Stunde (siehe [Wirkungsgrad je Stunde](#haus-wärme-cop-standardkennlinie)). Über das Jahr entspricht das der JAZ. Die elektrische Leistung ist `heating_power_kw` / JAZ; die Wärme, die die Wärmepumpe je Stunde liefern kann, ist diese elektrische Leistung × COP der Stunde und sinkt deshalb an kalten Tagen.
- **Stromheizung:** Strombedarf = gelieferte Wärme / Nutzungsgrad. Die elektrische Leistung ist `heating_power_kw` / Nutzungsgrad.
- **Brennstoffe:** Brennstoffbedarf (Endenergie) = gelieferte Wärme / Nutzungsgrad. Die Heizung bezieht keinen Strom und ist kein flexibler Verbraucher in der Optimierung. `heating_power_kw` begrenzt die Wärme je Stunde.

Verteilverluste rechnet Earnie nicht zusätzlich ein. Der Wärmeverlust des Gebäudes ist auf den HWB kalibriert, der Speicherverlust ist eigens modelliert.

<a id="haus-wärme-cop-standardkennlinie"></a>

#### Wirkungsgrad je Stunde (Standardkennlinie)

Eine Wärmepumpe arbeitet schlechter, je heißer sie liefern muss und je kälter ihre Quelle ist. Earnie rechnet deshalb jede Stunde mit einem eigenen COP, in der Jahressimulation, im Szenarien-Explorer und im Live-Betrieb. Ohne eigene [COP-Punkte](#haus-wärme-cop-punkte) nimmt Earnie eine Standardkennlinie je Wärmepumpentyp:

| Typ | Normpunkt (Datenblatt) | Quelle über das Jahr |
| --- | ---------------------- | -------------------- |
| Luft | A−7/W35: COP 3,4 | Außenluft; über 12 °C gilt der Wert bei 12 °C |
| Erde (Sole) | B5/W35: COP 5,2 | 5 °C das ganze Jahr |
| Grundwasser | W10/W35: COP 6,5 | 10 °C das ganze Jahr |

- **Form der Kennlinie:** COP = g × T_warm / (T_warm − T_kalt), mit T_warm = Senke + 5 K und T_kalt = Quelle − 5 K (in Kelvin, je 5 K für die Wärmetauscher). Der Gütegrad g ist so gewählt, dass die Kennlinie durch den Normpunkt geht. Eine Luft-Wärmepumpe kommt damit bei 35 °C Vorlauf auf etwa 4,1 bei 2 °C und 4,65 bei 7 °C Außentemperatur; bei 55 °C Vorlauf und −7 °C auf etwa 2,6.
- **Senke Raumwärme:** die Vorlauftemperatur nach SUSI, `heating_surface_w_per_m2` / 3 + 31,7 °C, das ganze Jahr gleich (keine Heizkurve). Richtwerte: Fußbodenheizung 25 W/m² (≈ 40 °C), Niedertemperatur-Heizkörper 70 W/m² (≈ 55 °C), Heizkörper im Altbau 85 W/m² (≈ 60 °C).
- **Senke Warmwasser:** 60 °C. Mit Wärmespeicher teilen sich Raumwärme und Warmwasser den Speicher; der COP der Stunde ist dann der nach Wärme gewichtete Mittelwert beider.
- **Angleich an die JAZ:** Earnie skaliert die Standardkennlinie je Anlage so, dass sie über ein Jahr genau die eingestellte JAZ (`heat_source.efficiency`, sonst der Standardwert) ergibt. Die JAZ bestimmt also den Jahresstrom, die Kennlinie verteilt ihn auf die Stunden: Im Winter braucht die Wärmepumpe mehr Strom, in der Übergangszeit weniger. Jahressimulation und Szenarien-Explorer gleichen über das gerechnete Jahr an, der Live-Betrieb über das Referenzjahr des Hauses (das letzte vollständige Archivjahr). Die simulierte JAZ trifft den eingestellten Wert auf wenige Prozent genau.
- **Szenarien-Explorer:** Wärme, die die Wärmepumpe in einer milden Stunde erzeugt, kostet weniger Strom als in einer kalten. Der Speicher (oder die Masse des Hauses) nimmt die Wärme auf; das Tagesziel ist Wärme, nicht Strom. Der Optimierer kann deshalb Wärme in die wärmeren Stunden des Tages legen und dabei Strom sparen.
- **Live-Betrieb mit Wärmespeicher:** Die Standardkennlinie bepreist die Wärme im Speicherband wie [COP-Punkte](#haus-wärme-cop-punkte): Quelle ist bei Luft die Außentemperatur-Prognose, bei Sole und Grundwasser die Quelltemperatur der Tabelle. Weil sie eine Schätzung ist, öffnet sie das Band über `Sollwert + boost_k` nicht und löst keine Zwangsladung (SG-Ready-Zustand 4) aus; beides bleibt eigenen COP-Punkten vorbehalten.
- **Live-Betrieb ohne Wärmespeicher:** Der Hausplan rechnet Heizleistung und Warmwasser jeder Stunde mit ihrem COP.
- **Ohne Wohnfläche** (Haus ohne Gebäudedaten) gibt es keine Jahressimulation des Hauses; Earnie rechnet dann mit der festen JAZ.
- **Historie:** `optimization_history.jsonl` nennt unter `thermal_observability[].efficiency` die Quelle `cop_default_curve`, `default_curve: true` und den Faktor `cop_scale`, mit dem die Kennlinie an die JAZ angeglichen ist.

<a id="haus-wärme-cop-punkte"></a>

#### Eigene Wirkungsgrade nach Temperatur (`cop_points`)

Mit eigenen COP-Punkten im Heizsystem ersetzt Earnie die Standardkennlinie durch die Werte der eigenen Anlage. Im Live-Betrieb kann Earnie damit auch das Band über dem Sollwert nutzen.

```json
"heat_source": {
  "type": "heat_pump", "heat_pump_type": "erde", "efficiency": 4.3,
  "cop_points": [
    {"source_c": 0, "sink_c": 35, "cop": 4.5},
    {"source_c": 0, "sink_c": 55, "cop": 2.8},
    {"source_c": 5, "sink_c": 35, "cop": 5.2},
    {"source_c": 5, "sink_c": 55, "cop": 3.2}
  ]
}
```

- **Woher die Punkte kommen:** aus dem Datenblatt der Wärmepumpe (Normpunkte wie B0/W35: Sole 0 °C, Vorlauf 35 °C; bei Luft A2/W35) oder aus eigenen Messungen mit einem Wärmemengenzähler. `source_c` ist die Quellentemperatur.
- **`sink_c` ist die Speichertemperatur:** Earnie vergleicht `sink_c` mit der Temperatur, auf die der Speicher geladen wird. Das Datenblatt gibt dagegen die Vorlauftemperatur an, und der Vorlauf liegt beim Laden einige Kelvin über dem Speicher. Datenblattwerte deshalb um diese Differenz niedriger eintragen, zum Beispiel B0/W35 bei 5 K Differenz als `"sink_c": 30`. Ohne diese Verschiebung rechnet Earnie heißes Laden zu günstig.
- **Speichermaximum:** `get_temperature_heat_storage_max` auf die Temperatur setzen, die der Speicher tatsächlich erreicht, nicht auf die höchste Vorlauftemperatur der Wärmepumpe. Ein zu hohes Maximum lässt Earnie Ladungen planen, die ihr Ziel nicht erreichen.
- **Raster:** Jede Quellentemperatur braucht jede Senkentemperatur. Eine einzige Quellentemperatur mit mehreren Senkentemperaturen ist erlaubt; dann hängt der Wirkungsgrad nur von der Ladetemperatur ab.
- **Zwischen den Punkten** rechnet Earnie linear, außerhalb gilt der Randwert. Earnie rechnet nicht über die Punkte hinaus.
- **Absolute Werte:** Earnie nimmt die Punkte, wie sie eingetragen sind, und gleicht sie nicht an die JAZ an. Datenblattwerte sind oft etwas besser als der Betrieb; zeigt die Historie, dass der Speicher weniger Wärme bekommt als geplant, die Punkte entsprechend senken.
- **Prüfung beim Laden:** Lücken im Raster, doppelte Punkte, ein COP ≤ 0, ein COP, der mit der Senkentemperatur steigt oder mit der Quellentemperatur fällt, und `cop_points` an einer anderen Wärmequelle lehnt Earnie mit einer Fehlermeldung ab.
- **Ohne Punkte** plant Earnie mit der [Standardkennlinie](#haus-wärme-cop-standardkennlinie), und das Band endet bei `Sollwert + boost_k`.
- **Pflege:** in `components.json` am Heizsystem. Der Hauskonfigurator zeigt die Anzahl der Punkte an und behält sie beim Speichern; ein Eingabefeld gibt es noch nicht.
- **Geltungsbereich:** Live-Planung, Jahressimulation und Szenarien-Explorer. In der Jahressimulation ist die Senke die Vorlauftemperatur aus `heating_surface_w_per_m2` (Raumwärme) bzw. 60 °C (Warmwasser), die Quelle bei Luft die Außentemperatur, bei Sole und Grundwasser die Quelltemperatur des Normpunkts (5 °C bzw. 10 °C). Die abgeleitete elektrische Leistung rechnet mit der JAZ.

**So rechnet Live mit den Punkten:**

- **Quellentemperatur:** Ist `sens_temperature_source` zugeordnet (Sole, Grundwasser), gilt der gemeldete Wert über den ganzen Planungshorizont. Sonst nimmt Earnie je Viertelstunde die Außentemperatur-Prognose; bei einer Luft-Wärmepumpe lohnen sich damit die warmen Stunden des Tages.
- **Ladetemperatur:** Earnie teilt das Speicherband in bis zu vier Stufen: von der Untergrenze bis zum Sollwert, darüber in Schritten von etwa 5 K. Für jede Stufe gilt der COP bei ihrer oberen Temperatur. Der Optimierer füllt die günstigen Stufen zuerst und lädt nur dann heißer, wenn der Preisvorteil den schlechteren COP und den Speicherverlust übersteigt.
- **Band bis zur Maximaltemperatur:** Mit COP-Punkten, aktivem [Ladeziel](#haus-wärme-ladeziel) und gemeldeter Maximaltemperatur (`get_temperature_heat_storage_max`) reicht das Band bis zu dieser Maximaltemperatur statt bis `Sollwert + boost_k`. Fehlt das Ladeziel oder die Maximaltemperatur, bleibt es bei `Sollwert + boost_k`, bepreist mit den COP-Punkten.
- **Quellensignal ohne Wert:** Ist `sens_temperature_source` zugeordnet, liefert aber in einem Lauf keinen Wert, plant Earnie diesen Lauf mit der JAZ und lädt nicht über den Sollwert. Das `earnie.log` warnt in jedem solchen Lauf.
- **Vereinfachung:** Ein heißer Speicher kühlt von oben ab. Im Plan darf eine heiße Stufe nie voller sein als die darunter; damit rechnet Earnie das Nachladen eines teilweise entladenen heißen Speichers etwas zu günstig, aber nie so, als wäre der Speicher kalt.
- **Heiße Ladung nur, wenn sie sich lohnt:** Plant Earnie eine Ladung über `Sollwert + boost_k`, rechnet es einen zweiten Plan, in dem die Wärmepumpe höchstens bis dorthin lädt. Für beide Pläne bestimmt es den Strom so, wie sich der Speicher tatsächlich erwärmt, und führt den günstigeren aus. Kann der zweite Plan das Band nicht halten, etwa weil zu wenige Starts übrig sind, bleibt es bei der heißen Ladung. Der Vergleich entfällt bei einer erzwungenen Ladung (SG-Ready-Zustand 4) und solange eine begonnene heiße Ladung läuft. Das `earnie.log` nennt das Ergebnis, `optimization_history.jsonl` unter `thermal_observability[].heat_control.store_level.hot_charge_check`.
- **Historie:** `optimization_history.jsonl` nennt je Lauf unter `thermal_observability[].efficiency`, womit geplant wurde (`source`: `jaz`, `cop_source_signal`, `cop_outside_forecast`, `cop_default_curve` oder `jaz_no_source_value`) und mit welcher Quellentemperatur.

**Solarthermie:** Erwartet die Prognose mehr Kollektorwärme, als das Haus in derselben Zeit verbraucht, hält Earnie den Platz für diesen Überschuss über dem Sollwert frei: Die Wärmepumpe lädt nur so weit, dass der Überschuss der nächsten 24 Stunden noch in den Speicher passt. Kollektorwärme, die das Haus bis dahin oder gleichzeitig verbraucht, braucht keinen Platz. Bis zum Sollwert lädt die Wärmepumpe unverändert. Das gilt mit und ohne COP-Punkte.

<a id="haus-wärme-heizstab-im-wärmespeicher-parts"></a>

### Heizstab im Wärmespeicher (`parts`)

Ein Heizstab lädt den Wärmespeicher elektrisch mit Wirkungsgrad 1. Er ist ein Teil des Heizsystems und kein eigener Verbraucher:

```json
"parts": [{"id": "heating_rod", "type": "heating_rod", "nominal_power_kw": 3.0}]
```

- **Nur mit Wärmespeicher:** Ohne `heat_storage` lehnt Earnie den Heizstab beim Laden ab. Eine reine Elektroheizung ohne Speicher ist die Wärmequelle `electric_direct`.
- **Kennung:** In Signalen und Ergebnissen heißt der Heizstab `<Kennung des Verbrauchers>_heating_rod`, z. B. `waermepumpe_heating_rod`.
- **Kein eigener Verbrauch im Hauskonfigurator:** Der Heizstab hat keinen festen Jahresverbrauch. Er steht deshalb weder im Jahresverbrauch noch als Spalte in den Verbrauchsdaten; unter den Heizstab-Feldern im Hauskonfigurator steht ein Hinweis dazu. Wie viel er läuft, entscheidet der Optimierer: Im Szenarien-Explorer zeigt die Ergebnisspalte `<Kennung des Verbrauchers>_heating_rod` seine Energie, im Live-Betrieb schaltet Earnie ihn über seine EHAL-Signale (siehe [Heizstab im Live-Betrieb](#heizstab-im-live-betrieb)).
- **Neben einer Wärmepumpe:** Der Optimierer verteilt die Tageswärme auf Wärmepumpe und Heizstab. Der Heizstab lohnt sich, wenn Strom in einem Zeitfenster weniger kostet als der Strompreis der Wärmepumpe geteilt durch ihren COP in dieser Stunde, z. B. bei negativen Preisen. Die Wärmepumpe braucht dafür die Planung durch den Optimierer (`optimizer_flex` nicht `false`).
- **Neben einem Brennstoff:** Jede kWh Heizstab-Wärme spart Brennstoff im Wert von Brennstoffpreis / Nutzungsgrad. Der Optimierer setzt den Heizstab ein, wenn Strom günstiger ist, z. B. bei PV-Überschuss mit niedriger Einspeisevergütung.
- **Im Szenarien-Explorer:** Der Speicher begrenzt den Heizstab. Er nimmt Heizstab-Wärme auf, bis er zwischen Untergrenze und Sollwert voll ist (Volumen × `tolerance_c`), und gibt sie mit der Wärme wieder ab, die die Hauptquelle laut Jahresmodell liefern würde, gleichmäßig über den Tag verteilt. So bleibt Wärme eines sonnigen Tages für die Folgetage im Speicher, und an einem Tag kann der Heizstab mehr Wärme liefern, als das Haus an diesem Tag braucht. Ein Tag ohne Wärme aus der Hauptquelle hält den Heizstab aus. Der höhere Wärmeverlust eines heißeren Speichers ist nicht berücksichtigt, und der Speicher gilt am Anfang des Heizstab-Betriebs als leer, sein Band also als ganz frei. Beides überschätzt den Nutzen etwas. Neben einer Wärmepumpe bleibt zusätzlich die Tageswärme die Grenze.

#### Heizstab im Live-Betrieb

Live plant den Heizstab nur, wenn alle drei Signale vorhanden sind. Fehlt eines, bleibt er aus und das Log nennt das fehlende Signal:

| Signal | Bedeutung |
|---|---|
| `heatpump.<Kennung>_heating_rod.set_enable` | Freigabe 0/1, schaltet den Heizstab |
| `heatpump.<Kennung>_heating_rod.sens_power_act` oder `.sens_consumer_active` | Gemessene Leistung oder Laufstatus. Ohne Messung zählt der laufende Heizstab als Grundlast. Mit dem Laufstatus rechnet Earnie Status × Nennleistung. |
| `sens_temperature_heat_storage` am Verbraucher | Speichertemperatur, aus ihr rechnet Earnie die freie Kapazität |

Die Signale ordnest du in der EHAL-Zuordnung der eigenen Zeile des Heizstabs zu. Earnie speichert sie am Verbraucher in `heating_rod_ehal_bindings`, nicht im Heizsystem, weil die Verdrahtung zum Haus gehört und das Heizsystem im Szenario austauschbar bleibt.

- **Wie viel:** Neben einem Brennstoff bis zu jeder Viertelstunde höchstens die freie Wärme des Speichers bis zum Sollwert plus die Wärme, die der Speicher bis dahin an Haus und Warmwasser abgibt. Diese Wärme müsste sonst der Kessel nachheizen, der Heizstab ersetzt sie. So füllt der Heizstab den Speicher nie über den Sollwert, auch wenn eine einzelne Viertelstunde sehr billig ist. Neben einer Wärmepumpe begrenzt der geplante Speicherstand. Ist der Speicher voll und gibt bis dahin keine Wärme ab, bleibt der Heizstab aus. Reicht die Wärme nicht für eine Viertelstunde Heizstab, bleibt er ebenfalls aus.
- **Wann:** Im ganzen Planungshorizont, auch nach Mitternacht, höchstens vier Einschaltungen je Tag. In Live zählen die Einschaltungen mit, die heute schon gemessen wurden.
- **Neben einer Wärmepumpe:** Sie liefert dieselbe Wärme mit weniger Strom, der Heizstab läuft deshalb selten, z. B. bei negativen Preisen. Beide zusammen können den Speicher dann über die freie Wärme hinaus laden, bis die nächste Messung den Heizstab abschaltet.
- **Neben einem Brennstoff:** Die Kachel „Mit Earnie gespart“ vergleicht mit einer Anlage, in der der Heizstab aus bleibt und seine Wärme aus dem Brennstoff kommt, zum selben Brennstoffpreis wie in der Planung. Der Heizstab-Strom zählt als Kosten mit Earnie, der gesparte Brennstoff als Ersparnis. Ohne Brennstoffpreis zählt der Heizstab im Vergleich zur gemessenen Zeit.

**Sicherheit liegt beim Smarthome:** Earnie gibt den Heizstab nur frei. Den Übertemperaturschutz und das Verhalten beim Ausfall von Earnie muss die Anlage selbst sicherstellen, z. B. über den Sicherheitsthermostat und ein Abschalten, wenn die Freigabe nicht mehr aktualisiert wird. Eine einmal gesetzte Freigabe bleibt sonst stehen, bis Earnie wieder schreibt.

**Kein fester Verbrauch:** Der Heizstab hat keinen eigenen Verbrauch in den Hausdaten, weder als CSV noch als Jahres-kWh. Der Optimierer entscheidet allein, wann er läuft. So bleibt das Heizsystem im Szenario frei austauschbar.

**Mögliche Doppelzählung:** Lief ein Heizstab im Haus während des Messzeitraums (z. B. über eine PV-Überschussregelung), steckt sein Verbrauch im gemessenen Gesamtverbrauch und damit in der Grundlast. Plant der Optimierer den Heizstab im Szenario zusätzlich, zählt dieser Strom doppelt. Earnie nimmt das in Kauf und zeigt dazu keinen Hinweis.

Die Felder `heating_rod_profile_csv` und `heating_rod_annual_kwh` am Verbraucher lehnt Earnie beim Laden ab; sie sind aus `house_profiles.json` zu entfernen.

<a id="haus-wärme-optionaler-wärmespeicher-heat_storage"></a>

### Optionaler Wärmespeicher (`heat_storage`)

Im Heizsystem lässt sich unter `heat_storage` ein **Pufferspeicher** modellieren. Solarthermie und Wärmepumpe speisen den Speicher; Raumheizung und Warmwasser entnehmen Wärme nur aus dem Speicher. Ohne Speicher bzw. bei `volume_liters = 0` wirkt Solarthermie als Tages-Gutschrift auf den WP-Bedarf.

**Temperaturband (Jahressimulation):** Die Speichertemperatur darf zwischen `setpoint_c − tolerance_c` und **95 °C** liegen. Die Wärmepumpe heizt hart nach, wenn die Temperatur unter die Untergrenze fallen würde. Sie speist höchstens bis zum Sollwert (`setpoint_c`) und bleibt darüber aus. Überschusswärme oberhalb des Sollwerts kommt nur von der Solarthermie; deren Eingang wird erst oberhalb von 95 °C begrenzt.

**Verschiebung im Szenarien-Explorer:** Der Szenarien-Explorer darf die Tagesenergie einer Wärmepumpe innerhalb ihres Fensters verschieben, aber nur so weit, wie Speicher und Haus die Wärme puffern können. Die Wärme der Wärmepumpe (und eines Heizstabs daneben) füllt einen Pegel, die Wärme, die das Jahresmodell in derselben Viertelstunde braucht, leert ihn. Der Pegel bleibt in jeder Viertelstunde zwischen 0 und der Kapazität:

- **Mit Speicher:** Speicherband, also Volumen × (`tolerance_c` + `boost_k`). Der Speicher verliert Wärme nach `heat_loss_kw_per_k`: Je weiter der Pegel über der Mitte des normalen Bands liegt, desto mehr. Wärme auf Vorrat lohnt sich deshalb nur, wenn der Preisvorteil den Verlust bis zur Nutzung übersteigt. Ohne Komfortband für Earnie zählt das Haus neben einem Speicher nicht als Puffer. Mit Komfortband ist es ein zweiter Pegel neben dem Speicher, siehe [Gebäude als Speicher](#haus-wärme-gebäude-als-speicher).
- **Ohne Speicher:** Hausmasse (Wohnfläche × Bauweise, wie in Live) × Komfortband `house_tolerance_c`; die Wärmepumpe heizt das Haus direkt. Mit Komfortband für Earnie ist der Pegel stattdessen das Komfortband der beteiligten Räume, mit dem Wärmeverlust des Hauses über der Solltemperatur.

Jedes Fenster beginnt mit dem Pegel, mit dem das vorige endete; das erste Fenster beginnt in der Mitte des normalen Bands. Hält das Band nicht (z. B. bei einem kurzen Freigabefenster), plant der Optimierer trotzdem, aber mit hohen Strafkosten für die Wärme außerhalb des Bands. Live nutzt dasselbe Speichermodell (siehe **Live-Band**). Ohne Speicher und ohne Wohnfläche bricht der Szenarien-Explorer mit einer Meldung ab.

| Feld | Bedeutung |
| ---- | --------- |
| `heat_storage.volume_liters` | Speichervolumen; `≤ 0` oder fehlend = kein Speicher |
| `heat_storage.heat_loss_kw_per_k` | Speicherverlust gegen die Umgebung; fehlt er, gilt 0,02 kW/K. 0 = verlustfreier Speicher |
| `heat_storage.setpoint_c` / `tolerance_c` | Normaler Sollwert der Regelung und Untergrenze (`setpoint − tolerance`); Obergrenze im Normalbetrieb = Sollwert, absolute Obergrenze (Solarthermie) = 95 °C |
| `heat_storage.boost_k` | Fester Boost in K: um so viel hebt die Regelung das Soll an, wenn Earnie die Wärmepumpe freigibt (Freigabe 1 bzw. SG-Ready-Zustand 3). Earnie lädt auf Vorrat bis `setpoint + boost`. Vorgabe 0 = nur bis zum Sollwert |

**Schichtspeicher → Temperaturen für Earnie:** Hat der Speicher mehrere Fühler, muss das **Smarthome-Backend** eine **äquivalente Temperatur** `T_eq` bilden (volumengewichtetes Mittel). Zusätzlich liefert es den **untersten Fühler** `T_low`. Bindings am `thermal_annual`-Verbraucher: `sens_temperature_heat_storage` (`T_eq`) und `sens_temperature_heat_storage_low` (`T_low`). Anleitung: [Wärmespeicher Schichtung / T_eq](waermespeicher-schichtung-teq.md).

**Live-Band:** Mit aktivem `heat_storage` führt die Live-Optimierung den Speicherstand selbst, Viertelstunde für Viertelstunde:

- **Start:** die gemessene `T_eq`. Liefert sie keinen Wert oder liegt sie nicht zwischen 0 und 95 °C, startet der Plan bei der Solltemperatur, und das `earnie.log` warnt.
- **Zufluss:** die geplante Wärme der Wärmepumpe (Strom × COP der jeweiligen Stufe, aus eigenen [COP-Punkten](#haus-wärme-cop-punkte) oder der [Standardkennlinie](#haus-wärme-cop-standardkennlinie)) und eines Heizstabs daneben.
- **Abfluss:** Wärmebedarf von Haus und Warmwasser abzüglich Kollektorertrag, aus der Prognose des Normalbetriebs (siehe **Live-Prognose**), dazu der Speicherverlust nach `heat_loss_kw_per_k`. Kollektorwärme, die in einen vollen Speicher nicht mehr passt, verfällt ohne Kosten.
- **Band:** Der Speicher bleibt zwischen `setpoint − tolerance` und `setpoint + boost_k` (höchstens `get_temperature_heat_storage_max`). Mit eigenen COP-Punkten und Ladeziel reicht das Band bis `get_temperature_heat_storage_max`. Vor erwarteter Kollektorwärme bleibt der Platz dafür über dem Sollwert frei. Wann und wie weit die Wärmepumpe lädt, entscheidet der Optimierer nach Preis und Verlust.
- **Ende des Horizonts:** Der Speicher endet mindestens auf dem mittleren Stand, den der Normalbetrieb am letzten Tag des Horizonts hätte. Earnie leert ihn also nicht auf Kosten der Zeit danach.
- **Band hält nicht:** Reicht die Leistung nicht, plant der Optimierer trotzdem, mit hohen Strafkosten für die Wärme außerhalb des Bands. Das `earnie.log` warnt dann („Plan hält den Speicher nicht im Band“).
- **Unterster Fühler:** Liegt `T_low` unter `setpoint − tolerance`, erzwingt Earnie die Freigabe in der ersten Stunde.
- **Starts:** Die Wärmepumpe startet höchstens `max_pulses_per_day`-mal pro Tag (Vorgabe 4). Earnie zählt dabei die Starts, die heute schon gemessen wurden, auch die eigenen Starts der Regelung: Ein Start ist eine Viertelstunde mit im Mittel mehr als 0,5 kW nach einer darunter. Läuft die Wärmepumpe beim Optimierungslauf gerade, setzt der Plan diesen Lauf fort und zählt ihn nicht noch einmal. Sind die Starts des Tages aufgebraucht, plant Earnie heute keinen weiteren; reicht das für das Band nicht, warnt das `earnie.log` wie oben. Eine Höchstdauer je Lauf gibt es mit Speicher nicht; das Band begrenzt die Ladung.
- **Mindestlaufzeit:** Ein Lauf dauert mindestens die **Mindestlaufzeit** des Heizsystems (`min_on_quarterhours`, in Viertelstunden), und diese Viertelstunden laufen mit voller Leistung. Für eine Sole-Wärmepumpe empfehlen Hersteller meist 20–30 Minuten, also 2 Viertelstunden.
- **Fernerer Horizont:** Ein/Aus plant Earnie nur in den ersten 12 Stunden als echtes Schalten. Danach plant es je Viertelstunde einen Anteil der Laufzeit (z. B. 40 % der Leistung im Mittel); Energie und Band rechnet es dort genauso. Ausgeführt wird ohnehin nur der aktuelle Slot, und jeder Lauf plant neu. Chart 1 zeigt im ferneren Horizont deshalb auch Teilleistungen. Das gilt für Wärmepumpe, Heizstab und Pool im Live-Betrieb; der Szenarien-Explorer schaltet über den ganzen Horizont.

**Speicherband aus der Regelung:** Meldet das Smarthome-Backend Sollwert und Toleranz der Heizungsregelung, plant Live mit diesen Werten und nicht mit `heat_storage.setpoint_c` / `tolerance_c`. Plan und Regelung können dann nicht auseinanderlaufen.

- **Voraussetzung:** Beide Signale sind am `thermal_annual`-Verbraucher zugeordnet: `get_temperature_heat_storage_setpoint` und `get_temperature_heat_storage_tolerance`. Ist nur eines zugeordnet, plant Live weiter mit den konfigurierten Werten; die EHAL-Zuordnung und das `earnie.log` nennen das fehlende Signal.
- **Jeder Lauf liest neu:** Earnie liest beide Werte in jedem Optimierungslauf und hält sie über den Planungshorizont konstant. Ein Sollwert, der einer Heizkurve folgt, wandert so von Lauf zu Lauf mit.
- **Kein Wert:** Sind beide Signale zugeordnet, aber eines liefert in einem Lauf keinen Wert (z. B. direkt nach dem Aktivieren, bevor das Backend sendet), plant Live in diesem Lauf mit den konfigurierten Werten. Das `earnie.log` warnt in jedem solchen Lauf und nennt das Signal, der Hauskonfigurator zeigt den Hinweis unter den Speicherfeldern. Eine negative Toleranz bricht den Speicherplan dagegen mit einer Fehlermeldung ab.
- **Szenarien-Explorer:** Er hat kein Backend und rechnet weiter mit `setpoint_c` / `tolerance_c`. Der Hauskonfigurator zeigt unter den Speicherfeldern, dass Live das Band der Regelung nutzt, und mit welchen aktuellen Werten.
- **Historie:** `optimization_history.jsonl` hält je Lauf fest, woher das Band kam (`thermal_observability[].band_source`: `backend`, `config` oder `config_no_value`, wenn beide Signale zugeordnet sind, aber ein Wert fehlte).

Die Ladung bis `Sollwert + boost_k` (höchstens bis zur gemeldeten Maximaltemperatur `get_temperature_heat_storage_max`) gilt auch mit dem Band aus der Regelung. Deren Sollwert muss der normale sein, ohne den Boost: Enthielte er ihn, würde Earnie seine eigene Ladung als Normalbetrieb sehen. Der Boost gehört deshalb in `boost_k`. Die Jahressimulation bleibt dagegen reines Bang-Bang an der Untergrenze. Das gilt für jeden regulären Optimierungslauf, auch wenn Earnie die Live-Telemetrie eines Laufs verwirft (z. B. Nullwerte oder negativer Hausverbrauch) und die Matrix bei Prognosewerten bleibt.

**Live-Prognose über den Planungshorizont:** Die Live-Optimierung simuliert den Normalbetrieb des Speichers nur über den Planungshorizont. Daraus kommen der Wärmebedarf je Stunde und der Endstand für das Live-Band. Startwert ist die gemessene Speichertemperatur. Eingänge sind die Außentemperatur **und die Kollektor-Einstrahlung aus der Open-Meteo-Wetterprognose** (Neigung/Ausrichtung aus `solar_thermal_tilt_deg` / `solar_thermal_azimuth_deg`).

- **Einstrahlungsprognose fällt aus:** Earnie nutzt dann die Werte des letzten vollständigen Kalenderjahres am selben Tag und zur selben Stunde und schreibt eine Warnung ins `earnie.log`. Die verwendete Quelle steht je Lauf in `optimization_history.jsonl` (`collector_solar_source`: `open_meteo`, `fallback_archive_year` oder `none`).
- **Wärmeverlust des Gebäudes:** Ohne eigenen Wert in `house_heat_loss_kw_per_k` kalibriert Earnie den Wärmeverlust (H) aus dem **letzten vollständigen Kalenderjahr** des Open-Meteo-Archivs. Das laufende, unvollständige Jahr fließt nicht ein.
- **Hauskonfigurator beim ersten Öffnen:** Für den Jahresbedarf einer Wärmepumpe (`thermal_annual`) lädt der Hauskonfigurator die Klimadaten des Archivs einmal von Open-Meteo und legt sie im Cache ab (`data/cache/open_meteo_utc`, anderes Verzeichnis über `EARNIE_OPEN_METEO_CACHE_PATH`). Währenddessen zeigt die Seite einen Hinweis. Dauert der Abruf länger als 30 s (langsames Netz, Ratenlimit), bricht Earnie ab und zeigt eine Fehlermeldung; ein erneutes Öffnen versucht es noch einmal.

**Live ohne Wärmespeicher:** Auch ohne `heat_storage` rechnet die Live-Optimierung nur über den Planungshorizont. Die Simulation des Hauses startet mit der [Haustemperatur](#haus-waerme-haustemperatur). Sie nutzt die Außentemperatur-Prognose und dieselben Regeln wie die Jahressimulation. Daraus ergeben sich der WP-Bedarf je Viertelstunde und die Tagesziele; jedes Tagesziel gilt für die Viertelstunden seines Tages im Horizont, also auch für die Tage nach Mitternacht. Liegt das Haus mehr als 1 K unter seinem Band (Solltemperatur minus `house_tolerance_c`, bei einem größeren Komfortband minus `comfort_below_k`), heizt die Wärmepumpe sofort, unabhängig vom Strompreis, und läuft weiter, bis höchstens 0,5 K zum Band fehlen. Ihre eigenen Grenzen (Zeitfenster, längste Laufzeit, Starts je Tag) gelten weiter. Ohne Wohnfläche (`living_area_m2 = 0`) plant Earnie nur Warmwasser und zieht den prognostizierten Kollektorertrag pro Tag ab. Szenario-Explorer und Backtesting nutzen die Jahressimulation mit historischem Wetter.

<a id="haus-waerme-haustemperatur"></a>
**Haustemperatur in Live (mit und ohne Speicher):** Jeder Lauf plant ab der aktuellen Haustemperatur. Earnie nimmt den ersten vorhandenen Wert:

1. den Raumfühler `sens_temperature_room`, wenn er zugeordnet ist und zwischen 5 und 40 °C liegt. Er muss zur Solltemperatur passen: Zeigt er dauerhaft weniger an, plant Earnie zu viel Wärme.
2. die Haustemperatur, die Earnie von Lauf zu Lauf weiterrechnet. Ohne Speicher zählt dafür der gemessene Strom der Wärmepumpe (`sens_power_act`), ohne Messung der geplante. Verschobene Wärme geht so nicht verloren, gelieferte Wärme wird nicht noch einmal geplant.
3. die Solltemperatur, beim ersten Lauf und nach mehr als zwei Stunden Pause.

Ohne Speicher zählen auch hier die Starts von heute. Sind sie aufgebraucht, erlaubt Earnie nur dann einen weiteren, wenn das Haus unter dem Heizband liegt.

**Feste Uhrzeiten (`thermal_flex_window`):** Außerhalb des Fensters beginnt kein neuer Lauf, auch nicht bei negativen Preisen. Ein Lauf, der schon läuft, darf zu Ende gehen.

<a id="haus-wärme-sg-ready"></a>

### Betriebszustand (SG-Ready)

Statt oder neben der Freigabe kann Earnie der Wärmepumpe einen **SG-Ready-Zustand** senden: `heatpump.<Kennung>.set_sg_ready_state`. Damit lässt sich eine Standard-SG-Ready-Wärmepumpe über zwei Relaiskontakte im Smarthome ansteuern.

| Zustand | Wann Earnie ihn sendet | Was die Regelung tut |
| ------- | ---------------------- | -------------------- |
| 4 Zwangsladung | wo der Plan die Wärmepumpe jetzt laufen lässt **und** der Bezugspreis der Viertelstunde negativ ist oder der Plan in ihr PV-Überschuss abregelt; nur mit eigenen [COP-Punkten](#haus-wärme-cop-punkte) | lädt bis zu ihren Maximaltemperaturen, ohne auf eine Hysterese zu warten |
| 3 Laden | wo der Plan die Wärmepumpe sonst laufen lässt (wie Freigabe 1) | hebt das Soll um den festen Boost an und lädt bis `Sollwert + boost_k` |
| 2 Normal | sonst (wie Freigabe 0) | arbeitet mit ihren eigenen Sollwerten |

- **Zustand 4:** Ohne eigene COP-Punkte sendet Earnie ihn nicht, weil die Standardkennlinie die Wärme über dem Sollwert nur schätzt. Das Ladeende ist in Zustand 4 das obere Ende des Bands. Den Heizstab gibt Zustand 4 nicht frei; er hat seine eigene Freigabe. Koppelt eine Wärmepumpe ihren Heizstab intern an Zustand 4, den Zustand im Backend auf 3 begrenzen.
- **Zustand 1:** Earnie sendet die Sperre noch nicht. Sie kommt erst, wenn entschieden ist, ob Earnie sie überhaupt nutzt.
- **Optional:** Das Signal ist ein optionales Schreibsignal am `thermal_annual`-Verbraucher. Aktivieren in EHAL-Com unter **Optionale Signale aktivieren**. Die Freigabe `set_enable` bleibt Pflicht und wird weiter gesendet; ein Backend, das nur den Zustand braucht, ignoriert sie.
- **Boost:** Der Boost der Wärmepumpe gehört in `heat_storage.boost_k` des Heizsystems (Hauskonfigurator, **Wärmespeicher Boost (K)**). Bei einer SG-Ready-Wärmepumpe steht er in deren Einstellungen für Zustand 3.
- **Rückfallebene:** Ist Earnie nicht erreichbar, muss das Backend auf Zustand 2 zurückfallen. Das Home-Assistant-Paket aus EHAL-Com enthält dafür einen Watchdog, der den Zustand nach dem Timeout auf 2 setzt. Für Loxone: [Rückfallebene in Loxone Config](../referenz/loxone-signals.md#earnie-dead-fallback-in-loxone-config) (auf Englisch).

<a id="haus-wärme-ladeziel"></a>

### Speicher-Ladeziel

Mit dem Ladeziel `heatpump.<Kennung>.set_temperature_heat_storage_target` (°C) sagt Earnie der Regelung, **wie weit** sie den Speicher laden soll, statt nur ob. Die Ladung wird dosiert, statt zwischen Soll und Soll + Boost umzuschalten.

- **Berechnung:** Wo der Plan die Wärmepumpe jetzt laufen lässt, plant Earnie die Speichertemperatur am Ende dieses Laufs (aus dem Speicherstand des Optimierers, siehe **Live-Band**). Gesendet wird dieses Ladeende **minus die Toleranz** des Speicherbands. Die Regelung liest das Ziel als Sollwert: Sie fordert unter Sollwert − Toleranz an und beendet die Ladung bei Sollwert + Toleranz, also genau beim geplanten Ladeende. Die Toleranz in Earnie (`tolerance_c` oder `get_temperature_heat_storage_tolerance`) muss deshalb die Schaltdifferenz der Regelung sein; das Backend gibt das Ziel unverändert weiter.
- **Kleinste Ladung:** Eine Ladung, die die Regelung startet, umfasst mindestens ihre ganze Schaltdifferenz, also 2 × Toleranz. Earnie plant jeden Start mit mindestens dieser Wärme (beim schlechtesten COP des Speichers). Eine kleinere Ladung würde die Regelung gar nicht starten.
- **Letzte Viertelstunde eines Laufs:** Mit Ladeziel plant Earnie alle Viertelstunden eines Laufs mit voller Leistung, nur die letzte mit dem Teil, der bis zum Ziel noch fehlt. Bepreist wird sie mit dieser Energie. Die Regelung beendet die Ladung beim Ladeende, mitten in der Viertelstunde.
- **Laufende Ladung:** Hat die Wärmepumpe nach einem Ziel zu laden begonnen, hält Earnie den Lauf, bis der Speicher das Ladeende (Ziel + Toleranz) erreicht: Der Plan lässt sie weiterlaufen und sendet das Ziel am Ende des Laufs, nie ein niedrigeres. So beendet die Regelung die Ladung und nicht der Viertelstundentakt. Erreicht der Speicher das Ladeende nach 2 Stunden noch nicht (z. B. wegen Warmwasservorrang), plant Earnie wieder frei; das `earnie.log` warnt („der Plan hält ihn nicht länger“).
- **Grenzen:** Das Ladeende liegt mindestens beim Sollwert und höchstens bei `Sollwert + boost_k`. Meldet die Regelung `get_temperature_heat_storage_max`, begrenzt Earnie zusätzlich darauf. Diese Grenze gilt auch für die Ladung auf Vorrat. Kennt Earnie den Wirkungsgrad der Wärmepumpe nach Temperatur ([COP-Punkte](#haus-wärme-cop-punkte)), reicht das Ziel bis zur gemeldeten Maximaltemperatur.
- **0 = kein Ziel:** Läuft die Wärmepumpe im Plan jetzt nicht und lädt auch nicht auf ein Ziel von Earnie, oder gibt es keinen Plan (Automatik, Start), sendet Earnie 0. Die Regelung arbeitet dann mit ihren eigenen Sollwerten. Ein Backend kann das Ziel deshalb auch ohne Freigabe- oder Zustandseingang nutzen: Ziel > 0 heißt bis zum Ziel laden, 0 heißt Normalbetrieb.
- **Optional:** Aktivieren in EHAL-Com unter **Optionale Signale aktivieren**. Merker-Vorschlag für Loxone: `Earnie_Waermespeicher_Ladeziel`.
- **Rückfallebene:** Ist Earnie nicht erreichbar, muss das Backend 0 annehmen. Das Home-Assistant-Paket setzt das Ziel über den Watchdog auf 0, für Loxone siehe [Rückfallebene](../referenz/loxone-signals.md#earnie-dead-fallback-in-loxone-config) (auf Englisch).
- **Abweichung:** Meldet die Regelung über `sens_operating_mode` „gesperrt“ (4) oder „Störung“ (6), während der Plan die Wärmepumpe laufen lässt, schreibt Earnie eine Warnung ins `earnie.log`. Ein Warmwasserlauf während einer geplanten Heizungsladung ist keine Abweichung.
- **Historie:** `optimization_history.jsonl` hält je Lauf unter `thermal_observability[].heat_control` das Ziel, ob die Wärmepumpe geplant lief, die gemeldete Betriebsart und eine Abweichung fest. Unter `store_level` stehen die geplante Speichertemperatur je Viertelstunde (`planned_temp_c`), der geforderte Endstand (`terminal_min_temp_c`) und wie weit der Plan das Band verlassen musste (`band_slack_kwh`). Unter `runs` stehen die gemessenen Starts und Läufe der Wärmepumpe: `today` für den laufenden Tag (`starts`, `runs`, `median_run_min`, Laufzeit im Median in Minuten) und `previous_day` für den Vortag. Am Tageswechsel schreibt das `earnie.log` die Zahlen des abgelaufenen Tags („Tag … mit … Starts, Laufzeit im Median … min“). Misst das Backend die Leistung der Wärmepumpe nicht direkt, sondern rechnet sie aus der Anforderung, zählt Earnie Anforderungen der Regelung, nicht Verdichterstarts.

<a id="haus-wärme-gebäude-als-speicher"></a>

### Gebäude als Speicher

Das Haus selbst speichert Wärme: Ein schweres Haus mit 150 m² hält etwa 20 kWh je Kelvin. Mit einem **Komfortband** darf Earnie das Haus in günstigen Stunden etwas wärmer heizen und in teuren etwas abkühlen lassen. Die Wärmepumpe läuft dann mehr, wenn der Strom günstig ist.

**Einstellen** (Hauskonfigurator, Gruppe **Heizung**, unter der Heizgrenze):

| Feld | Bedeutung |
| ---- | --------- |
| **Komfortband für Earnie: kälter um (K)** (`comfort_below_k`) | So weit darf das Haus unter die Solltemperatur fallen |
| **Komfortband für Earnie: wärmer um (K)** (`comfort_above_k`) | So weit darf Earnie das Haus über die Solltemperatur heizen |
| **Komfortband: Anteil der Wohnfläche** (`comfort_area_share`) | Anteil der Wohnfläche, deren Räume mitmachen, z. B. nur die Räume mit Fußbodenheizung |

Beide Seiten 0 (Standard) heißt: Das Haus ist kein Speicher, Earnie plant wie ohne diese Funktion. Ein asymmetrisches Band ist möglich, z. B. 0,5 K kälter und 1 K wärmer. Das Band gilt rund um die Uhr. Es ist unabhängig von der Heizband-Toleranz `house_tolerance_c`, die das Verhalten der Heizung ohne Earnie beschreibt.

**Was Earnie damit plant:**

- **Zwei Pegel:** Neben dem Wärmespeicher hat das Haus einen eigenen Pegel: Wärme über der Unterkante des Komfortbands der beteiligten Räume (Wohnfläche × Bauweise × Anteil). Ohne Eingriff bekommt das Haus aus dem Speicher genau die Wärme, die es bei Solltemperatur braucht. Earnie darf ihm mehr geben (es wird wärmer) oder weniger (es kühlt ab), solange es im Band bleibt.
- **Laderate:** Mehr Wärme als die Heizleistung der Wärmepumpe (Leistung × Wirkungsgrad) × Anteil der Wohnfläche bekommt das Haus in einer Viertelstunde nicht. Die Heizflächen sind auf diese Leistung ausgelegt.
- **Verluste:** Ist das Haus wärmer als die Solltemperatur, verliert es mehr Wärme nach außen (Verlustkoeffizient H). Wärme auf Vorrat im Haus lohnt sich deshalb nur, wenn der Preisvorteil diesen Verlust übersteigt. Ein Haus unter der Solltemperatur verliert zwar weniger, diese Ersparnis rechnet Earnie aber nicht an: Sie wäre eine dauerhafte Absenkung, keine Verschiebung. Earnie lässt das Haus deshalb nicht ohne Preisgrund am unteren Rand des Bands.
- **Ende des Plans:** Am Ende des Plans ist das Haus wieder mindestens bei der Solltemperatur.
- **Szenarien-Explorer:** Das Komfortband allein reicht. Den Bedarf des Hauses schätzt der Szenarien-Explorer aus der Wärme des Jahresmodells abzüglich Warmwasser. Die regelbasierte Referenz (L2) nutzt das Haus ebenfalls: Wärme über dem Normalstand des Speichers geht ins Haus, und das Haus gibt erst Wärme zurück, wenn der Speicher leer würde.

**Live** plant das Haus nur, wenn alles da ist:

1. ein Komfortband (siehe oben),
2. ein Wärmespeicher im Heizsystem (Häuser ohne Pufferspeicher plant Live ohne Gebäudespeicher),
3. die beiden Signale am `thermal_annual`-Verbraucher:
   - `sens_temperature_room` (°C): Mittel der Räume, die mitmachen. Merker-Vorschlag `Earnie_Raum_Temp`.
   - `heatpump.<Kennung>.set_temperature_room_offset` (K, optionales Schreibsignal): Verschiebung des Raum-Sollwerts. Aktivieren in EHAL-Com unter **Optionale Signale aktivieren**. Merker-Vorschlag `Earnie_Raum_Offset`.

Ist nur der Offset aktiviert, warnt die EHAL-Zuordnung, dass die Raumtemperatur fehlt, und das Haus bleibt passiv. Die Raumtemperatur allein ist ein Rückmeldesignal und wird nur aufgezeichnet.

- **Start:** Der Hauspegel beginnt bei der gemessenen Raumtemperatur. Liefert der Fühler in einem Lauf keinen Wert oder einen Wert außerhalb von 5 bis 35 °C (z. B. 0 als Vorgabewert des Hubs), bleibt das Haus in diesem Lauf passiv (Offset 0). Das `earnie.log` warnt dann („liefert aber keinen Wert“ bzw. „unplausibel“), Earnie setzt keine Raumtemperatur ein.
- **Bedarf:** Ohne Eingriff bekommen die beteiligten Räume in Live die Wärme, die sie bei Solltemperatur brauchen (Verlustkoeffizient H × (Soll − Außentemperatur) − Gewinne, unter der Heizgrenze). Dieselbe Wärme zieht der Plan auch vom Speicher ab.
- **Offset:** Earnie sendet die geplante Raumtemperatur in einer Stunde minus die Solltemperatur, innerhalb des Bands, auf 0,1 K gerundet. Positiv heißt: Raum-Sollwert anheben, negativ: absenken. 0 heißt Normalbetrieb, auch ohne Plan (Automatik, Start).
- **Rückfallebene:** Ist Earnie nicht erreichbar, muss das Backend 0 annehmen. Das Home-Assistant-Paket setzt den Offset über den Watchdog auf 0, für Loxone siehe [Rückfallebene](../referenz/loxone-signals.md#earnie-dead-fallback-in-loxone-config) (auf Englisch).
- **Historie:** `thermal_observability[].building` hält fest, ob das Haus geplant wurde (`source`: `measured`, `room_no_value`, `room_implausible`, `incomplete`, `no_store`, `not_mapped`) und mit welcher Raumtemperatur. Unter `heat_control` stehen der gesendete Offset (`room_offset_k`) und die geplante Raumtemperatur je Viertelstunde (`building_level.planned_room_temp_c`). Ohne Komfortband fehlen diese Einträge.

**Raumregelung einrichten.** Earnie steuert für das ganze Haus genau einen Wert, den Offset. Wie er wirkt, entscheidet das Backend:

- **Raumregelung im Smarthome** (z. B. Intelligente Raumregelung in Loxone): Offset auf die Sollwerte der Räume addieren, die mitmachen. Die anderen Räume (z. B. Schlafzimmer, Räume mit Wandheizung) bleiben unverändert. Der Anteil der Wohnfläche im Hauskonfigurator muss zu diesen Räumen passen, und `sens_temperature_room` muss ihr Mittel sein.
- **Thermostatventile oder Stellantriebe je Raum:** Sie arbeiten gegen das Aufheizen. Erreicht ein Raum seinen eigenen Sollwert, schließen sie, und die zusätzliche Wärme kommt nicht ins Haus. Entweder legt das Backend den Offset auf ihre Sollwerte, oder sie stehen auf dem oberen Ende des Komfortbands und begrenzen nur noch.
- **Smarte Thermostate mit eigenem Zeitplan:** Das Backend addiert den Offset auf den Sollwert, den der Zeitplan gerade vorgibt. Tut es das nicht, bleibt der Offset ohne Wirkung. Earnie merkt das nur daran, dass die Raumtemperatur nicht dem Plan folgt.
- **Heizkurve mit Raumaufschaltung:** Den Offset auf den Raum-Sollwert der Wärmepumpe geben, nicht daran vorbei, sonst senkt die Raumaufschaltung den Vorlauf wieder ab.

Die Funktion ist an keiner Anlage erprobt. Laderate und Wärmekapazität (Bauweise) sind Annahmen; sie werden gegen die Aufzeichnung einer Anlage mit Raumfühler und Offset geprüft.

<a id="haus-wärme-rückmeldesignale"></a>

### Rückmeldesignale der Heizung

Zusätzlich zu `T_eq` und `T_low` kann das Smarthome-Backend weitere Werte der Heizungsregelung melden. Alle sind optional und werden nur gelesen. Earnie steuert damit nichts. Zuordnung in der EHAL-Zuordnung am `thermal_annual`-Verbraucher, Anzeige in EHAL-Com unter Live-Lesen als `heatpump.<Kennung>.<Signal>`.

| Signal | Einheit | Bedeutung | Wirkung in Earnie |
| ------ | ------- | --------- | ----------------- |
| `get_temperature_heat_storage_setpoint` | °C | Aktueller Speicher-Sollwert der Regelung | Mit der Toleranz zusammen: Live plant mit diesem Band (siehe oben) |
| `get_temperature_heat_storage_tolerance` | K | Band unter dem Sollwert, in dem die Regelung noch keine Wärme anfordert | wie oben |
| `get_temperature_heat_storage_max` | °C | Höchste Speichertemperatur, die die Regelung zulässt | begrenzt Ladung auf Vorrat und Ladeziel; mit COP-Punkten und Ladeziel das obere Ende des Bands |
| `sens_temperature_heat_storage_top` | °C | Oberster Speicherfühler (Warmwasser-Komfort, obere Ladegrenze) | wird aufgezeichnet |
| `sens_operating_mode` | – | Betriebsart, die die Regelung anfordert: 0 aus, 1 Raumheizung, 2 Warmwasser, 3 Abtauen, 4 gesperrt, 5 Kühlen, 6 Störung | wird aufgezeichnet |
| `sens_sg_ready_state` | – | SG-Ready-Zustand 1–4, den die Regelung anwendet | wird aufgezeichnet |
| `sens_heat_power` | W (Loxone: kW) | Wärmeleistung des Erzeugers (Wärmemengenzähler) | wird aufgezeichnet |
| `sens_temperature_source` | °C | Quellentemperatur (Sole, Grundwasser) im Betrieb; im Stillstand hält das Backend den letzten gültigen Wert (siehe unten) | mit [COP-Punkten](#haus-wärme-cop-punkte): Quellentemperatur für den Wirkungsgrad; sonst wird aufgezeichnet |
| `sens_temperature_dhw` | °C | Getrennter Warmwasserspeicher, falls vorhanden | wird aufgezeichnet |
| `get_temperature_dhw_min` | °C | Komfort-Minimum für Warmwasser | wird aufgezeichnet |
| `sens_temperature_room` | °C | Referenzraum oder Mittel mehrerer Räume | mit [Gebäude als Speicher](#haus-wärme-gebäude-als-speicher): Startwert des Hauspegels; immer: [Haustemperatur](#haus-waerme-haustemperatur) am Beginn des Plans |
| `get_temperature_room_setpoint` | °C | Wirksame Raum-Solltemperatur | wird aufgezeichnet |

- **Betriebsart ist eine Anforderung:** Ob der Verdichter läuft, liest Earnie weiter aus der elektrischen Leistung. Eine Wärmepumpe mit eigener Regelung kann eine Anforderung verzögern.
- **Quellentemperatur nur im Betrieb gültig:** Ein Fühler im Sole- oder Grundwasserkreis zeigt die Quelle nur, solange die Wärmepumpe läuft. Im Stillstand nimmt die Flüssigkeit in den Leitungen die Temperatur der Umgebung an. `sens_temperature_source` ist deshalb die Quellentemperatur im Betrieb, und das Backend hält sie:
  - „Läuft“ heißt: Der Verdichter läuft (elektrische Leistung über einer Schwelle). Die Anforderung der Regelung reicht nicht, sie kommt vor der Anlaufverzögerung.
  - Werte zählen erst nach einer Einschwingzeit ab dem Start (einige Minuten, aus den Kurven der Anlage abgelesen).
  - Gesendet wird der Mittelwert über den Lauf nach der Einschwingzeit. Beim Stopp friert das Backend ihn ein und hält ihn bis zum nächsten gültigen Lauf. Einfachere Variante: der letzte Wert nach der Einschwingzeit.

  Earnie verwendet den Wert so, wie er gemeldet wird, und filtert nicht selbst. Wer den rohen Fühler zuordnet, meldet im Stillstand eine falsche Quellentemperatur.
- **Aufzeichnung:** Earnie liest die zugeordneten Signale in jedem Optimierungslauf. Die Werte stehen in `optimization_history.jsonl` unter `thermal_observability[].feedback` und im Zyklus-Recorder bei den gelesenen Push-Werten. Ein zugeordnetes Signal ohne Wert steht dort als `null`.
- **Nicht zugeordnet:** Das Signal fehlt in der Aufzeichnung. Earnie setzt keinen Ersatzwert ein.

Entwickler-Spec: [thermals-p2.md](../dev/done/thermals-p2.md), [heat-control-sg-ready.md](../dev/heat-control-sg-ready.md).

## Heizsystem im Szenario (`heating_system_ids`)

Ein weiteres Szenario kann für die Haus-Wärme ein anderes Heizsystem aus dem Katalog wählen, z. B. Gas statt Wärmepumpe. Im Szenarienkonfigurator steht dafür je Haus-Wärme-Verbraucher die Auswahl **Heizsystem**. Sie bietet das Referenzsystem des eigenen Hauses (Vorgabe) und die Varianten an, also die Heizsysteme, die kein Haus als Referenzsystem nutzt. Das Referenzsystem eines anderen Hauses steht nicht zur Wahl; eine solche Wahl in der Datei lehnt Earnie beim Rechnen ab. Gespeichert wird nur eine abweichende Wahl:

```json
"settings": {"house_profile_id": "haus", "heating_system_ids": {"waermepumpe": "gas_variante"}}
```

- **Grundlast bleibt:** Der Jahresverbrauch des Hauses gilt für das eingebaute Heizsystem. Earnie leitet die Grundlast deshalb immer mit dem Referenzsystem ab und tauscht danach nur die Wärmeerzeugung. Ein Gas-System senkt so den Strombedarf um den Anteil der Wärmepumpe und bringt Brennstoffkosten hinzu.
- **Messdaten:** Hat das Referenzsystem einen eigenen Zähler (Verbrauchs-CSV am Verbraucher), zieht Earnie die gemessenen Werte exakt ab. Ohne eigenen Zähler zieht Earnie das modellierte Profil des Referenzsystems ab; dessen Modellfehler bleibt dann in der Grundlast. Der Szenario-Explorer nennt in den Ergebnissen, welcher Fall vorliegt. Die Variante selbst ist immer modelliert.
- **Referenzspalte:** Szenarien mit unterschiedlichem Heizsystem bekommen getrennte Referenzwerte, weil sich die Hauslast unterscheidet.
- **Heizstab:** Der Szenario-Explorer plant mit dem Heizsystem des Szenarios. Eine Variante mit Heizstab setzt ihn auch dann ein, wenn das Referenzsystem keinen hat; eine Variante ohne Heizstab plant keinen, auch wenn das Referenzsystem einen hat.
- **Verbrauchswarnung:** Die Warnung „Verbrauch weicht >5% von Live-Referenz ab“ entfällt für Szenarien mit einem anderen Heizsystem als die Live-Referenz, weil sich deren Stromverbrauch gewollt ändert. Den Strom des Heizstabs rechnet Earnie vor dem Vergleich heraus.
- **Kühlung über die Wärmepumpe:** Kühlt das Haus mit der Wärmepumpe (`cooling.type: heat_pump`), braucht auch die Variante eine Wärmepumpe. Bei ausgeschalteter Kühlung („Kühlung betrachten“ aus) prüft Earnie das nicht. Sonst lehnt Earnie eine Variante mit anderer Wärmequelle für dieses Haus mit einer Meldung ab, die Heizsystem und Verbraucher nennt.
- **Ist-Szenario:** Das Ist-Szenario rechnet immer mit dem Referenzsystem. Statt der Auswahl zeigt der Szenarienkonfigurator dort die Zeile „Heizsystem: … (Referenzsystem, Änderung im Hauskonfigurator)“. Eine Auswahl `heating_system_ids` im Ist-Szenario lehnt Earnie ab.
- **Andere Häuser:** Eine Wärmepumpen-Variante ist auf die Heizlast eines Hauses ausgelegt. Earnie erlaubt sie trotzdem für ein anderes Haus und prüft die Auslegung derzeit nicht.

## E-Auto und Wallbox: Ladestrom

E-Auto und Wallbox sind getrennt. Die Wallbox steht in `components.json` unter `wallboxes[]`, das E-Auto ist ein Verbraucher im Hausprofil und verweist mit `wallbox_assignment` auf seine Wallbox. Die Ladegrenzen sind **Ströme**, keine Leistungen: Eine Leistung hängt vom Paar ab (Spannung, Phasen), ein Strom ist eine Eigenschaft des Geräts.

| Feld | Ort | Bedeutung |
| ---- | --- | --------- |
| `voltage_v` | Wallbox | Spannung je Phase (meist 230 V) |
| `phases` | Wallbox und E-Auto | Phasen, mit denen das Gerät lädt (1–3) |
| `min_current_a` | Wallbox und E-Auto | Kleinster Ladestrom (A) |
| `max_current_a` | Wallbox und E-Auto | Größter Ladestrom (A), größer als 0; einen Wert von 0 lehnt Earnie beim Laden ab |
| `ehal_bindings` | Wallbox | Lade-Felder: `sens_evcs_active_power`, `sens_evcs_connected`, `get_evcs_nominal_current`, `set_evcs_max_current` (Pflicht), `set_evcs_mode` |
| `wallbox_assignment` | E-Auto | `{"mode": "fixed", "wallbox_id": "<Kennung>"}`: feste Wallbox; `{"mode": "dynamic", "wallbox_ids": ["<Kennung>", …]}`: das Auto darf an diesen Wallboxen laden (siehe [Dynamische Zuordnung](#dynamische-zuordnung-mehrere-autos-mehrere-wallboxen)) |
| `unknown_vehicle` | Wallbox | Nur bei dynamischer Zuordnung: wie die Wallbox ein noch nicht erkanntes Auto lädt (`off`, `pv_only`, `immediate`) |

Für ein Paar aus Auto und Wallbox gilt der **größere** Mindeststrom, der **kleinere** Höchststrom und die **kleinere** Phasenzahl. Daraus rechnet Earnie die Ladeleistung: Strom × Spannung der Wallbox × Phasen. Ein einphasiges Auto an einer dreiphasigen Wallbox lädt also einphasig. Liegt der Mindeststrom des Paars über seinem Höchststrom, haben Auto und Wallbox keinen gemeinsamen Ladestrom: Earnie lehnt das Hausprofil beim Laden mit einer Meldung ab und begrenzt nichts stillschweigend.

Im Hauskonfigurator werden Auto und Wallbox getrennt gepflegt:

- **Bereich Wallboxen:** Bezeichnung, **Spannung (V)**, **Phasen**, **Mindest-** und **Höchst-Ladestrom (A)** der Wallbox. Die Kennung entsteht beim Anlegen aus der Bezeichnung und bleibt danach fest, weil die E-Autos und die IDs `evcs.<Kennung>.*` auf sie verweisen. Unter den Feldern stehen die zugeordneten E-Autos mit dem Ladebereich des Paars. Eine Wallbox, der noch ein E-Auto zugeordnet ist, lässt sich nicht entfernen. Eine Änderung, nach der ein zugeordnetes E-Auto keinen gemeinsamen Ladestrom mehr hätte, speichert Earnie nicht und zeigt eine Meldung. Eine neue Wallbox („— neu —“) zeigt Vorschlagswerte und wird erst gespeichert, sobald einer der Werte geändert wird; das Öffnen des Bereichs legt keine Wallbox an.
- **E-Auto im Hausprofil:** **Phasen des Autos**, **Mindest-** und **Höchst-Ladestrom des Autos (A)** und die Auswahl **Wallbox**. Darunter zeigt Earnie die Daten der Wallbox und die Ladeleistung des Paars in kW. **Neue Wallbox für dieses E-Auto anlegen** erzeugt eine Wallbox mit den Grenzen des Autos und 230 V. Ohne Wallbox wird das E-Auto nicht gespeichert: Hat das Auto noch keine gültige feste Wallbox (neues E-Auto, Wechsel von dynamischer Zuordnung oder eine gespeicherte Wallbox, die es nicht gibt), bleibt die Auswahl leer, und ein Hinweis bittet, eine Wallbox zu wählen. Bis dahin speichert Earnie das Hausprofil nicht.

Bei fester Zuordnung lädt eine Wallbox innerhalb eines Hausprofils genau ein E-Auto; zwei fest zugeordnete E-Autos eines Profils an derselben Wallbox lehnt Earnie mit einer Meldung ab. Mehrere Autos an einer Wallbox gehen über die [dynamische Zuordnung](#dynamische-zuordnung-mehrere-autos-mehrere-wallboxen). Dasselbe E-Auto in mehreren Hausprofilen (kopierte Profile) nutzt dieselbe Wallbox. Die Lade-Bindings der Wallbox pflegt die Seite EHAL-Com.

Im Live-Betrieb schreibt Earnie Ladestrom und Lademodus je E-Auto an dessen Wallbox, mit der Spannung der Wallbox und den Phasen des Paars. Die EHAL-IDs tragen dabei die Kennung der Wallbox (`evcs.<Wallbox>.set_evcs_max_current`). Nach der Migration hat jede Wallbox die Kennung ihres E-Autos, die IDs bleiben dort also gleich. Schlägt das Schreiben an einer Wallbox fehl, schreibt Earnie an die übrigen weiter. Unter OpenEMS steht die Komponente je Wallbox im Binding `set_evcs_max_current` (`<Komponente>/SetChargePowerLimit`, z.B. `evcs0/SetChargePowerLimit`); eine Wallbox ohne diese Adresse wird nicht geschrieben.

Ein importiertes E-Auto (Loxone-Import) bekommt beim Speichern eine eigene Wallbox mit seiner Kennung.

### Dynamische Zuordnung: mehrere Autos, mehrere Wallboxen

Ein E-Auto mit **Wallbox-Zuordnung: Dynamisch** hat keine feste Wallbox, sondern eine Liste **Erlaubte Wallboxen**. Earnie findet selbst heraus, an welcher Wallbox es steckt, und plant es dann mit dem Ladebereich dieses Paars.

Solange ein dynamisches Auto keiner Wallbox zugeordnet ist, plant Earnie es nur mit **Prognose, wenn nicht angeschlossen**, und zwar gegen die Wallboxen, die gerade frei sind:

- Es zählen nur erlaubte Wallboxen, an denen bei Planungsbeginn kein Auto steckt. Eine belegte Wallbox bleibt für den ganzen Planungshorizont belegt; nach dem Abstecken plant Earnie sofort neu.
- Je Viertelstunde laden höchstens so viele dieser Autos, wie freie Wallboxen da sind, die sie nutzen dürfen, und zusammen nicht mehr als deren Höchstleistung. Welches Auto an welche Wallbox kommt, legt Earnie im Voraus nicht fest. Reicht die Zeit nicht für alle, nutzt Earnie die Wallboxen voll aus, und ein Teil der Ladeziele bleibt offen. Hat ein Auto die frühere Fertig-um-Zeit, bekommt es die günstigen Viertelstunden zuerst.
- Geplant wird mit der kleinsten Höchstleistung unter den freien Wallboxen, die das Auto nutzen darf. Sobald es zugeordnet ist, gilt der Ladebereich des echten Paars.
- Ist keine erlaubte Wallbox frei, plant Earnie das Auto nicht (Ladekontext „keine freie Wallbox“). Ohne Prognose wird ein nicht zugeordnetes Auto nicht geplant.
- Für ein nicht zugeordnetes Auto sendet Earnie keine Sollwerte.

Earnie rät nie. Es ordnet ein Auto nur mit einem dieser Belege zu, in dieser Reihenfolge:

1. **Steckabgleich:** Die Wallbox meldet „angesteckt“, und innerhalb von 5 Minuten meldet genau ein in Frage kommendes Auto über sein eigenes Signal **Auto meldet angesteckt** (`ev.<Kennung>.sens_ev_connected`) dasselbe. Wurde zur selben Zeit noch eine andere Wallbox angesteckt, an der dieses Auto laden dürfte, gilt der Abgleich nicht.
2. **Probeladung:** Earnie stellt die Wallbox für höchstens 2 Minuten auf den Mindeststrom und beobachtet die **Auto-Ladeleistung** (`ev.<Kennung>.sens_ev_charge_power`) der Kandidaten. Lädt genau ein Auto mit mindestens 500 W, ist es zugeordnet. Probeladungen laufen nacheinander, nie an zwei Wallboxen zugleich, und nicht, solange ein Kandidat „Sofort laden“ anfordert. Etwa 0,05 kWh je Probeladung.
3. **Auswahl im Monitor:** Unter **Betrieb → Monitor**, Abschnitt **Wallboxen**, wird das Auto für die angesteckte Wallbox ausgewählt.

Ein Auto ohne die beiden Signale lässt sich nur im Monitor zuordnen. Im Silent-Modus sendet Earnie keine Sollwerte, also auch keine Probeladung; dann bleiben Steckabgleich und Auswahl. Abstecken an der Wallbox beendet die Zuordnung sofort. Nach einem Neustart des Optimierer-Dienstes beginnt jede Zuordnung von vorn: Ein schon angestecktes Auto wird per Probeladung oder Auswahl neu erkannt.

Die Feldwerte (5 Minuten, 2 Minuten, 500 W, Abfrage alle 10 Sekunden) sind feste, dokumentierte Werte dieser Version.

**Unbekanntes Auto** (`unknown_vehicle`, Bereich **Wallboxen**): Solange an einer Wallbox kein Auto erkannt ist, lädt sie so:

| Wert | Hauskonfigurator | Verhalten |
| --- | --- | --- |
| `off` | Nicht laden | 0 A |
| `pv_only` | Nur PV-Überschuss (PV-Modus der Wallbox) | Earnie setzt den PV-Modus der Wallbox (`set_evcs_mode = pv`) und den Höchststrom; die Wallbox regelt selbst. Braucht das Binding `set_evcs_mode`. |
| `immediate` | Sofort laden (Höchststrom) | Höchststrom der Wallbox, Modus `now` |

Die Angabe ist Pflicht an jeder Wallbox, die ein dynamisches Auto nutzen darf. Lädt an einer Wallbox mit `immediate` ein unbekanntes Auto, während an einer anderen eine Probeladung läuft, kann die Probeladung mehrdeutig werden; dann bleibt die Auswahl im Monitor.

**Regeln beim Laden des Hausprofils:**

- Eine Wallbox ist innerhalb eines Hausprofils entweder einem Auto fest zugeordnet oder für dynamische Autos freigegeben, nicht beides.
- Ein dynamisches Auto trägt keine Lade-Bindings; die stehen an den Wallboxen. Auf der Seite **EHAL-Com** hat jede solche Wallbox eine eigene Zeile (`evcs.<Wallbox>.*`), die Zeile des Autos zeigt nur die Auto-Felder.
- Höchstens 8 Wallboxen, die sich dynamische Autos teilen, je zusammenhängender Gruppe.

**Im Live-Betrieb** braucht jede Wallbox eines dynamischen Autos zusätzlich das Binding `sens_evcs_connected`, sonst erkennt Earnie kein angestecktes Auto. Fehlt es, startet der Optimierer-Dienst nicht, und fällt es im laufenden Betrieb weg, bricht jeder Zyklus mit dieser Meldung ab. Szenario-Explorer und Backtesting brauchen das Binding nicht; eine nur geplante Wallbox in einer Studie kommt ohne aus.

**Szenario-Explorer und Backtesting:** Dort gibt es kein Anstecken. Earnie ordnet deshalb einmal pro Lauf zu:

- **Wer zuerst kommt, lädt zuerst:** Reihenfolge nach `car_available_from_hour` des Werktags-Plans, bei gleicher Ankunft nach Kennung.
- Jedes Auto bekommt die erste Wallbox seiner Liste, deren Ladefenster (`car_available_from_hour` bis `ready_by_hour`) frei ist. Zwei Autos mit getrennten Fenstern können sich also eine Wallbox teilen.
- Ein Auto ohne freie Wallbox wird nicht geladen.
- Ergibt der Wochenend-Plan eine andere Zuordnung, bricht der Lauf mit einer Meldung ab.
- Die Zuordnung steht vor dem Start im Scenario Explorer und im Lauf-Log.

## E-Auto: `charging_schedule`

Die folgenden Felder gelten, wenn der Block gesetzt ist und `enabled: true` enthält.

| Feld | Bedeutung |
| ---- | --------- |
| `target_soc_percent` | Ziel-SOC beim Abfahren in % (meist 100; fehlt das Feld, gilt 100). 0 ist ein gültiges Ziel; einen Wert außerhalb von 0 bis 100 lehnt Earnie beim Laden ab |
| `charging_efficiency` | Lade-Wirkungsgrad (Netz → Akku) |
| `forecast_when_absent` | Ladebedarf auch dann prognostizieren, wenn das Auto nicht angeschlossen ist (Live- und Config-Pfad) |
| `weekday` / `weekend` | `car_available_from_hour`, `ready_by_hour`, `daily_rest_soc`. Mindestens einer der beiden Blöcke ist nötig. Ein fehlender Block oder ein Block ohne `daily_rest_soc` heißt: an diesem Tagtyp kein tägliches Ladeziel. `ready_by_hour` gilt für den Tag der Abfahrt: Am Sonntagabend zählt die Fertig-Zeit für Werktage, am Freitagabend die fürs Wochenende. Hat der Tag der Abfahrt keine Fertig-Zeit, gilt die des laufenden Tages. Im Hauskonfigurator schaltet **Ladeplan Werktag** / **Ladeplan Wochenende** den Block ein oder aus; ausgeschaltet steht dort „kein Laden an diesem Tagtyp“. Beim Einschalten füllt das Formular leere Felder mit 18 / 7 Uhr und 40 % (Werktag) bzw. 20 / 9 Uhr und 30 % (Wochenende). |
| `loxone` | Legacy-Block (Config-Key): `plugged_in_name`, `ready_by_time_name`, `soc_at_plug_in_name`, `battery_capacity_kwh_name`, `nominal_power_kw_name`, `charge_immediate_*`. Die Adressen gehören heute unter `ehal_bindings` bzw. auf die Seite EHAL-Com. |

**Ladeziel erreicht, Auto noch angesteckt:** Earnie lädt erst wieder nach dem Abstecken oder bei neuem Bedarf: „Jetzt laden“, ein höheres Ladelimit oder ein Ladestand, der seit dem Ziel um mindestens 5 Prozentpunkte gefallen ist.

**Ohne Ladestand des Autos:** Mit Steckersignal, aber ohne `ev.{id}.sens_evcs_soc_act` lädt Earnie die Energie von `daily_rest_soc` bis zum Ladelimit und zieht ab, was schon geladen wurde.

**Verspätete Rückkehr:** Startpunkt ist `car_available_from_hour`.

- **Ankunfts-Slot vorbei:** Ist das Auto dann noch nicht angeschlossen, setzt Earnie den internen Connect-Zeitpunkt auf ReadyAt − benötigte Ladezeit − 1 h (mindestens „jetzt“).
- **Frist (ReadyAt):** ReadyAt kommt zuerst aus FertigUm/`get_evcs_ready_by_time`, sonst aus der Config-`ready_by_hour`. Earnie überspringt den Ladezyklus nur ganz, wenn weder Live-FertigUm noch Config-`ready_by` eine gültige Frist liefern oder die Frist schon abgelaufen ist.
- **Vor der geplanten Ankunft:** Der Connect-Zeitpunkt bleibt die Ankunftsstunde (kein „ab jetzt“).
- **Auto nicht angesteckt:** Der **aktuelle** Viertelstunden-Slot bleibt ohne Ladeplan und ohne Live-Sollwert. Zukünftige Slots darf Earnie weiter planen.

**Steckersignal ohne neuen Wert:** Bleibt der Push aus, gilt der zuletzt gemeldete Stand (angesteckt oder abgesteckt) ohne Zeitgrenze weiter, auch nach einem Neustart. Ein gemeldetes `0` zählt sofort als abgesteckt. Kommt statt `1` oder `0` ein unlesbarer Text, gilt der letzte Stand noch 5 Minuten. Danach hat das Signal keinen Wert, ebenso wenn noch nie einer ankam (bei Loxone auch, solange seit der Einrichtung noch kein Auto angesteckt war): Earnie plant dann wie ohne angestecktes Auto, und das `earnie.log` warnt mit „Steckersignal … ohne Wert“ und dem Namen des Signals.

Entwickler-Spec: [ev-return-prognosis.md](../dev/done/ev-return-prognosis.md).

Ladeziel in kWh (vereinfacht; die Akkukapazität stammt aus Live-EHAL, wenn gebunden):

`(target_soc_percent − Rest-SOC) / 100 × Akkukapazität_Live / charging_efficiency`

`nominal_power_kw_name` (Legacy unter `charging_schedule.loxone`) überschreibt zur Laufzeit die Höchstleistung des Paars, wenn der Live-Wert lesbar ist.

### SOC-Ziele im Live-Betrieb (EHAL)

| Signal | EHAL-Feld / Default-VO-Name (Loxone) | Bedeutung |
| ------ | ------------------------------------ | --------- |
| Ladeziel (Limit) | `get_evcs_limit_soc` / `Earnie_EAuto_LimitSOC` | Oberes SOC-Ziel bis FertigUm; die Restenergie plant Earnie preisoptimiert. |
| SOC-Min Sofort | `get_evcs_soc_min_immediate` / `Earnie_EAuto_SOCMinSofort` | Sofort-Boden: Earnie erzwingt bis zu diesem SOC eine Lieferung so schnell wie möglich (MILP) und plant danach normal bis zum Limit. Ein Wert ≤ 0 oder ein fehlendes Binding = inaktiv; ein Wert über dem Limit wird auf das Limit begrenzt. |
| Sofortladen | `set_evcs_mode=now` / Legacy-Sofortsignal | Volllast bis zum Limit, **außerhalb** der MILP-Planung (das Smarthome steuert). Unterscheidet sich von SOC-Min Sofort. |

Der Block `charging_schedule.milp` am EV-Verbraucher ist **Pflicht**, sobald Earnie den Ladestrom vorgibt (`set_evcs_max_current` gebunden). Ohne ihn bricht die Live-Optimierung mit einer Meldung ab, die das E-Auto nennt. Der Szenario-Explorer braucht ihn nicht. Die Werte stehen im Hauskonfigurator beim E-Auto im zugeklappten Bereich **Erweitert** unter **MILP-Feintuning**:

| Feld (UI) | Schlüssel | Bedeutung | Vorschlag |
| --- | --- | --- | --- |
| Kontinuierlich laden ab Restmenge (kWh) | `live_modus_a_min_remaining_kwh` | Liegt die noch zu ladende Energie darüber, gibt Earnie eine stetige Ladeleistung vor; darunter schaltet es in ganzen Viertelstunden. Muss > 0 sein. | 2 × Mindestleistung des Paars (Mindeststrom × Spannung × Phasen) |
| Tie-Break Einschalten (ε₁) | `tie_break_on_epsilon` | Kleine Strafe je Lade-Viertelstunde; weit unter dem kleinsten Bezugspreis. | 0,001 |
| Tie-Break Zeitpunkt (ε₂) | `tie_break_time_epsilon` | Kleine Strafe für spätes Laden; bei gleichen Kosten lädt Earnie früher. | 0,0001 |

Fehlt der Block, trägt das Formular die Vorschläge ein. Der Hauskonfigurator speichert automatisch: Schon das Öffnen der Seite schreibt die Vorschläge in `house_profiles.json`, danach läuft die Live-Optimierung.

## Pool-Filter: `filter_schedule` und `loxone_remaining_hours`

Der Filter ist ein eigener Verbraucher `pool_filter`. Die Heizung bleibt ein separater Verbraucher, z. B. `pool` mit `daily_target_source: thermal`.

Im Hauskonfigurator entsteht er über **Verbraucher hinzufügen** → **Earnie-Berücksichtigung** „Pool-Filter (Laufzeit aus der Poolsteuerung)“, einmal je Hausprofil. Earnie vergibt dann die Kennung `pool_filter` und trägt die Felder unten ein. Ein Gerät, das nur „Pool-Filter“ heißt, bleibt ein normaler Verbraucher. Der Import aus Loxone legt den Filter an, wenn er die Signale `Earnie_Pool_Filter_*` findet. Ohne das Signal `get_filter_remaining_hours` plant Earnie den Filter nicht.

Bei jeder Nutzung des Pools wächst der Zähler der Sollstunden in der Poolsteuerung, jeder Filterlauf senkt ihn wieder. Läuft der Filter in seinem eigenen Fenster, rechnet Earnie diese Stunden auf die Sollstunden an und plant nur den Rest.

| Feld | Bedeutung |
| ---- | --------- |
| `daily_target_source` | `loxone_remaining_hours`: Ziel_kWh = `Sollstunden` × `nominal_power_kw` (Config-Enum-Name historisch) |
| `get_filter_remaining_hours` | EHAL-Feld am Verbraucher `pool_filter`; Binding-Adresse in `ehal_bindings` |
| `filter_schedule.enabled` | `true` = das native Duty-Cycle-Fenster sperrt MILP-Slots |
| `filter_schedule.counter_includes_native` | `true` (gilt auch ohne Eintrag) = der Zähler `get_filter_remaining_hours` zählt auch die festen Filterläufe; `false` = er enthält nur die Stunden, die Earnie zusätzlich laufen lassen soll |
| `filter_schedule.config_fallback` | Festes Fenster für Backtesting/Offline (kein natives Live-Fenster) |

Fehlt `nominal_power_kw` am Filter, plant Earnie mit 0,18 kW. Diesen Vorgabewert schreibt Earnie beim Speichern nicht in die Datei. Den Jahresverbrauch rechnet Earnie wie bei einer eingetragenen Leistung aus Leistung und Zeitplan, also so, wie der Filter geplant wird; ein eingetragenes `annual_kwh` ersetzt Earnie dabei. Eine eingetragene Leistung von 0 kW lehnt die Planung mit einer Meldung ab, die den Verbraucher nennt.

**Was zählt der Restlaufzeit-Zähler?** Das bestimmt im Hauskonfigurator beim Pool-Filter der Schalter **Restlaufzeit-Zähler enthält die festen Filterläufe**:

- **An (Vorgabe):** Der Zähler sinkt bei jedem Filterlauf, auch beim festen. Earnie zieht die festen Läufe im Planungszeitraum ab und plant nur den Rest. Bei 5 h im Zähler und 4 h festem Lauf bleibt 1 h.
- **Aus:** Der Zähler sinkt nur bei Läufen, die Earnie freigibt. Earnie plant den vollen Wert zusätzlich zum festen Lauf. Bei 2 h im Zähler plant Earnie 2 h.

Die Einstellung muss zur Logik im Smarthome passen. Steht sie auf „An“, obwohl der Zähler nur die Earnie-Läufe enthält, plant Earnie zu wenig oder gar nichts.

Earnie schaltet nur **ergänzend** außerhalb des nativen Fensters ein (`flex.pool_filter.set_enable`). Entwickler-Spec: [Pool-Filter](../dev/done/swimspa-filter.md).

Im **Szenario-Explorer** läuft der Filter im Fenster aus `filter_schedule.config_fallback` mit `nominal_power_kw` als feste Last. Diese Energie bucht Earnie auf `pool_filter` und rechnet sie gegen das Tagesziel. Earnie plant nur den Rest außerhalb des Fensters. Bei Sonnenaufgang-Fenstern zählt dabei nur der native Lauf im jeweiligen Buchungsfenster.

## Manuelle Geräte (Hausprofil, `type: generic`)

Waschmaschine, Trockner usw. sind **`generic`-Verbraucher** in `house_profiles.json` (optional mit `appliance_recommendation`). Die Seite **Manuelle Geräte** zeigt je nach Modus die Start-Empfehlung oder den Reserve-Status. Die Startpläne speichert Earnie in `runtime/appliance_schedules.json`, den Reserve-Zustand in `runtime/powerstation_reserves.json`. Geplante Laufzeiten (Advice) erscheinen in Chart 1 (Flow-Balance).

**Unterstützung (genau ein Modus, Default `advice`):** Im Hauskonfigurator erhält jedes manuelle Gerät genau einen der beiden Modi.

| `appliance_recommendation.mode` | Verhalten |
| --- | --- |
| `advice` | Startempfehlung mit 1–5 Sternen auf **Manuelle Geräte**; optional mit Tagesplan-Häkchen |
| `reserve` | Powerstation mit `role: single_use` (`powerstation_id` → `components.batteries[]` mit `type: powerstation`); kein Sterne-Ranking. Bei `backing: virtual` dürfen mehrere manuelle Geräte dieselbe Powerstation teilen (gemeinsamer Carve-out). |

**Startempfehlung (Opportunitätskosten, nur `advice`):** Ranking und Sterne bewerten jede Planungsstunde nach Opportunitätskosten statt nach dem reinen Bezugspreis. PV-Überschuss (`expected_p_pv − expected_p_act`) zählt mit dem Einspeisetarif (`k_push_act`), der Rest mit dem Bezugspreis (`k_act`). Batteriepfade enthält diese Näherung nicht.

| Feld | Bedeutung |
| ---- | --------- |
| `id`, `label` | Kennung und Anzeigename |
| `appliance_recommendation.mode` | `advice` (Default) oder `reserve` |
| `appliance_recommendation.powerstation_id` | Bei `reserve`: ID der Powerstation in `components.json`. Die Verknüpfung wirkt aus dem Hausprofil des Ist-Szenarios; in einem anderen Hausprofil bleibt sie gespeichert, ändert die Powerstation aber nicht ([Batterie & PV](batterie-pv.md)). |
| `appliance_recommendation.power_source` | `loxone` oder `manual` (Config-Enum; `loxone` = Live-Binding) |
| `loxone_inputs.power_name` | Bei `power_source: loxone`: Legacy-Adresse für die Ist-Leistung (`known` und `manual`); Mapping bevorzugt über `ehal_bindings` |
| `ehal_bindings.flex.{id}.sens_consumer_active` | Speicher-Schlüssel im Profil; im Live-/VO-Austausch: `consumer.{id}.sens_consumer_active` |
| `appliance_recommendation.default_power_kw` | Standard-Leistung für Empfehlung bzw. Reserve |
| `schedule.duration_h` | Laufzeit pro Lauf (auch bei Advice/Reserve: Ziel-kWh ≈ P × t) |

**Dauerlast:** `duration_h` ≥ 24 bei `runs_per_week` 7 (z. B. Server, Dev-PC) ist kein verschiebbarer Lauf. Der Szenario-Explorer bucht einen solchen Verbraucher in jedem Zeitslot mit `nominal_power_kw` als feste Last (Jahresverbrauch wie in der Referenz); im Live-Betrieb bleibt er ein manueller Verbraucher (Reserve/Powerstation wie konfiguriert).

**Prüfung des Zeitplans:** Bei `runs_per_week` > 0 lehnt Earnie das Hausprofil beim Laden mit einer Meldung ab, die das Feld nennt, wenn `schedule.start_hour` fehlt oder keine ganze Stunde von 0 bis 23 ist, `schedule.start_shift_h` außerhalb von 0 bis 12 h liegt oder `schedule.duration_h` fehlt bzw. nicht größer als 0 ist und sich nicht aus `annual_kwh`, `nominal_power_kw` und `runs_per_week` ableiten lässt. Ein Lauf muss außerdem am selben Tag enden (`start_hour` + `duration_h` ≤ 24), denn Tagesprofil, Tagesziel und erlaubte Stunden buchen einen Lauf in seinem Kalendertag; sonst die Startzeit vorverlegen oder die Dauer kürzen. Ausgenommen sind eine Dauerlast (`duration_h` ≥ 24) und der Pool-Filter (`pool_filter`): Er plant über sein eigenes Fenster, das auch über Mitternacht laufen darf.

**Reserve-Release:** Beim Start eines angeschlossenen Geräts gibt Earnie die virtuelle Energiereserve frei. Als Start gilt: digital aktiv **oder** Leistung ≥ Schwelle **oder** UI-Button. Im Nachlauf bucht Earnie den Restvorrat ab und lädt danach preisoptimal vor dem nächsten Zeitraum nach, in dem sich die Reserve lohnt ([Batterie & PV](batterie-pv.md)). Austausch-ID: `consumer.{hk_id}.sens_consumer_active`; Loxone-Default-VO/Merker `Earnie_Verbraucher_<Slug>_Aktiv` in `VO_Earnie_Consumer.xml`.

## Baseline in der UI

Charts und Tabellen zeigen zwei Baselines:

- **BL Profil:** Historisches Verbrauchsmuster ohne Verschiebung.
- **BL Ziel:** Gleiche Tagesenergie wie die Optimierung, aber ohne zeitliche Verschiebung. Dient dem Vergleich „was wäre ohne Optimierung“.

## Hausprofil: Generic-Verbraucher und `earnie_role`

Im Hausprofil (`house_profiles.json`, `type: generic`) legt `earnie_role` (Standard: `known`) fest, wie die Live-Optimierung den Verbraucher berücksichtigt.

| `earnie_role` | Bedeutung | `start_shift_h` |
| ------------- | --------- | --------------- |
| `known` | Geplante Laufzeiten werden zur **Grundlast** (`expected_p_act`) addiert; die MILP behandelt sie nicht als Flex-Last. | wird auf `0` gesetzt (fester Start) |
| `flex` | Im **Szenario-Explorer** optimierbare Flex-Last (MILP). **Live** plant Earnie diese Geräte noch nicht: Das Gerät bleibt unberücksichtigt, bis du es als `known` oder `manual` einrichtest. | Verschiebungsfenster (± h) |
| `manual` | **Manuelles Gerät** auf **Betrieb → Manuelle Geräte**; Modus `advice` (Start-Empfehlung) oder `reserve` (Powerstation). Im **Szenario-Explorer** optimiert die MILP es wie `flex` (CSV-Energie als Ziel, wenn „Von Basis-Last abziehen“ aktiv ist, sonst Schedule). **Live mit `advice`:** nur der aktive Nutzer-Tagesplan, kein Default-Wochen-Overlay. | Bei `advice`: **Empfehlungshorizont (h)**; bei `reserve`: Powerstation-Anbindung |

Die Einstellung liegt im **Hauskonfigurator** unter „Earnie-Berücksichtigung“. Thermische Verbraucher (Pool, Wärmepumpe) und das E-Auto sind davon nicht betroffen.

Ein `flex`- oder `manual`-Gerät läuft in ganzen Blöcken von `schedule.duration_h`. Bleibt im Planungsfenster weniger Platz als ein Block (zum Beispiel, weil das Fenster um 08:00 endet und der Lauf um 07:00 beginnen dürfte), plant Earnie den Lauf im nächsten Fenster; die übrigen Verbraucher werden normal geplant.

### Leistungsquelle (optional Live-Binding)

Bei `earnie_role: known` oder `manual` lässt sich optional eine **Live-Leistungsquelle** einrichten. Die Config-Keys heißen noch `loxone_*`.

| Feld | Bedeutung |
| ---- | --------- |
| `loxone_inputs.power_name` | Legacy-Adresse für die Ist-Leistung (einheitlich für `known` und `manual`); bevorzugt `ehal_bindings` |
| `appliance_recommendation.power_source` | `manual` oder `loxone` (nur bei `manual`; `loxone` = Live-Binding) |
| `appliance_recommendation.default_power_kw` | Nennleistung für Empfehlung/Grundlast |
| `schedule.duration_h` | Nenndauer pro Lauf, zugleich Laufzeit für Advice/Reserve |

Earnie speichert die Adresse. Die Live-Leistung (`sens_power_act` / aktiv) fließt in die Reserve-Freigabe ein. Overlay und Startzeit-Empfehlung nutzen die Nennleistung aus dem Profil.
