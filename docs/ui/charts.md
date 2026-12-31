# Charts & Panels

Diese Seite beschreibt Charts und Panels der Seite **Monitor** (Sunset-2-Sunset). Überblick über die Modi: [Betriebsmodi](betriebsmodi.md). Der **Szenario-Explorer** nutzt teilweise dieselben Charts, hat aber eigene Kosten- und Monatscharts.

## Seitenaufbau (Monitor / Sunset-2-Sunset)

| Bereich | Inhalt |
|---------|--------|
| Kopf | Seitentitel mit **?** (Geltungsbereich des Modus: Sunset-2-Sunset bzw. Szenario-Explorer) |
| Sidebar | Hinweise zu Env und Setup, Fortschritt der Ersteinrichtung, **Sichern & Übertragen** (Konfigurations-ZIP, Support-Paket); unten **Info / About** (Banner, Version, Kontakt). PV- und Batterie-Parameter liegen im **Szenarienkonfigurator** bzw. Hauskonfigurator, nicht in der Sidebar. |
| Menü | Navigation mit den Abschnitten Betrieb, Konfiguration, Daemon Control |
| Charts | Reihenfolge: Chart 1 → Navigation ←/→ → Sankey → Chart 2 |
| Sankey | Live-Energiefluss unter Chart 1 (nach der Navigation). Anlagenwerte (Plant) kommen über das EHAL-Backend; Flex und EV-SoC siehe [Energiefluss](#energiefluss-live-sankey). |
| Footer | Trennlinie, dann **Datenbasis** (Expander, Log-Pfad), dann Optimierungs-Takt / Countdown |

Wartet die Seite auf **main.py**, erscheint **über** den Charts ein blauer Sync-Hinweis (Countdown und **?**). Im Footer steht zusätzlich ein **?** beim nächsten main.py-Takt.

## Chart 1: Leistung, SoC & Preis

**Überschrift:** Fensterbezeichnung und Datumsbereich, z. B. „SA₀→SA₂ (Live)“ am Desktop bzw. „SA₀→SA₁ (Live)“ mobil. Das **?** daneben erklärt die Hintergrundzonen (grau, neutral, grün) und die Navigation.

**Welcher Plan:** Rechts von **Jetzt** zeigt Chart 1 genau den Plan, den Earnie in diesem Lauf an Batterie und Verbraucher geschickt hat: den ganzen Horizont aus derselben Optimierung, Slot für Slot.

**BL Ziel: gleiche Energie, gleiche Zeit.** BL Ziel ist die Gegenprobe zum Plan, ohne smarte Batterie und ohne preisabhängige Lastverschiebung. Damit der Vergleich fair bleibt, bekommt jeder Verbraucher dieselbe Restenergie und dieselbe Frist wie im Plan:

- **Mit Fertigstellungszeit:** Die Restenergie wird bis zu dieser Zeit geliefert.
- **Ohne Fertigstellungszeit:** Die Restenergie wird bis Mitternacht des aktuellen Tages geliefert. BL Ziel schiebt sie nicht in die günstige Nacht oder die PV des nächsten Tages.
- **Wärmepumpe, Pool mit Temperaturmodell und Heizstab (Live):** Ihre Energie verteilt sich in Plan und BL Ziel über das ganze Planungsfenster. BL Ziel liefert genau die Energie, die der Plan diesen Verbrauchern gibt.

**Vergleichsbatterie:** Alle Vergleichsläufe (BL Ziel, BL Profil) rechnen mit derselben Batterie wie der Plan, also mit den aktuellen Lade- und Entladegrenzen des Wechselrichters. Sperrt der Wechselrichter gerade das Entladen, entlädt auch die Vergleichsbatterie nicht. Eine virtuelle Reserve hält sie nie, denn die gibt es nur mit Earnie.

**Kein Plan (Automatik):** Findet die Optimierung in einem Lauf keinen gültigen Plan, stellt Earnie die Batterie auf Automatik. Für diesen Lauf gibt es dann keinen Plan: Chart 1 zeigt den Hinweis „kein Plan (Automatik)“ statt eines Verlaufs, und es gibt keine Ersparnis-Prognose. Earnie rechnet dafür keinen Ersatzplan. Der nächste Lauf mit Plan zeigt den Chart wieder.

**Plan berechnet, Anzeige fehlgeschlagen:** Hat ein Lauf einen Plan berechnet, aber Chart 1 und die Ersparnis-Prognose dazu konnten nicht erstellt werden, zeigt Chart 1 diesen Hinweis statt eines Verlaufs. Ob der Plan an die Anlage ging, hängt wie sonst vom Modus ab (im Silent-Modus nicht). Die Ursache steht im Log („Einsparungs-Prognose konnte nicht berechnet werden“ oder „Snapshot konnte nicht gespeichert werden“).

**Größe:** Auf Desktop und Tablet behält Chart 1 ein festes Seitenverhältnis Breite:Höhe, standardmäßig 3:1, und ist mindestens 320 px hoch. Ein breites Fenster macht den Chart also höher, ein schmales flacher. Siehe [Seitenverhältnis der Charts](#seitenverhältnis-der-charts).

**Linke Y-Achse (kW):** Die Balkenhöhe zeigt die Leistung. Die Balkenbreite folgt der Slotdauer (**15 min** über den ganzen Horizont), die Fläche ist also proportional zur Energie. **Ausnahme:** Geräte mit einer Laufzeit unter einer Stunde (`duration_h` < 1) können mit ihrer mittleren Leistung über die Stunde erscheinen, also niedriger als mit ihrer Nennleistung.

| Spur | Darstellung | Bedeutung |
|------|-------------|-----------|
| PV | Gelbe Linie | PV-Prognose (durchgängig über grau, neutral und grün) |
| Energiebilanz | Rauf/Runter-Balken (gestapelt) | **↑** woher der Strom kommt, **↓** wohin er geht. Rauf- und Runter-Säule sind gleich hoch. Farben: [Energiebilanz lesen](#raufrunter-algorithmus-wasserfall) |

<a id="raufrunter-algorithmus-wasserfall"></a>

### Energiebilanz lesen (Rauf/Runter-Balken)

Jede Viertelstunde hat eine Säule nach oben (Quellen) und eine nach unten (Verwendung). Kräftige Farben zeigen Erzeugung, Netzbezug und Verbrauch, gedämpfte Farben die Flüsse der Batterie und die Einspeisung.

| Segment | Richtung | Farbe | Bedeutung |
|---------|----------|-------|-----------|
| PV | ↑ | Gelb, kräftig | PV-Erzeugung |
| Netzbezug | ↑ | Blau, kräftig | Strom aus dem Netz |
| Batterie→Last | ↑ | Grün, gedämpft | Entladen für den Verbrauch im Haus |
| Batterie→Netz | ↑ und ↓ | Cyan, gedämpft | Entladen ins Netz, z. B. bei Zwangsentladen: oben als Entladung, unten mit gleicher Leistung als Einspeisung |
| Grundlast | ↓ | Braun, kräftig | Verbrauch ohne die einzeln gezeigten Verbraucher |
| Flexible Verbraucher | ↓ | Farbe des Verbrauchers | siehe [Flexible Verbraucher](#flexible-verbraucher) |
| PV→Batterie | ↓ | Gelb-Grün, gedämpft | Laden aus PV-Überschuss |
| Netz→Batterie | ↓ | Cyan, gedämpft | Laden aus dem Netz |
| PV→Netz | ↓ | Blassgelb, gedämpft | PV-Überschuss direkt ins Netz |

Dieselbe Aufteilung nutzt auch die Auswertung [Analyse Verbrauch & Kosten](#analyse-verbrauch--kosten-betrieb).

### Sonderfälle

- **Vorzeichen:** Bei Netz- und Batteriewerten sind Bezug und Laden positiv, Einspeisung und Entladen negativ.
- **Fehlende Einspeisung:** Fehlt für eine Viertelstunde ein Einspeisewert, zeigt der Chart den PV-Überschuss als gedämpfte PV-Einspeisung.
- **Batterie voll oder leer (neutraler und grüner Bereich):** Am oberen bzw. unteren SoC-Limit entfällt der geplante Lade- bzw. Entladeanteil. Der Unterschied erscheint dann als PV-Einspeisung bzw. Netzbezug.

### Ist-Werte im grauen Bereich (Produktiv-Log)

PV, Last, Netz, Batterieflüsse und **Flex-Verbraucher** zeigen im grauen Bereich Ist-Werte aus dem Produktiv-Log. Dieselben Werte nutzen die Analyse Verbrauch & Kosten und die Ist-Seite von Soll/Ist.

- **Viertelstunden-Mittel:** Earnie liest die Leistungen alle 30 s und speichert je Viertelstunde den Mittelwert. Gibt es in einer Viertelstunde weniger als drei Proben, zeigt der Chart stattdessen einen einzelnen Momentanwert.
- **Batterie:** Laden und Entladen stammen aus der gemessenen Batterieleistung, nicht aus dem Plan. Fehlt ein brauchbarer Mittelwert und passt das Vorzeichen der Messung nicht zum Verlauf des Ladezustands, nimmt Earnie die Änderung des Ladezustands.
- **PV:** Die gelbe Linie zeigt über alle Zonen die PV-Prognose der verwendeten Quelle (forecast.solar oder Open-Meteo, siehe [PV-Prognose im Live-Betrieb](../konfiguration/batterie-pv.md#pv-prognose-im-live-betrieb)), ohne Korrektur durch Live-Messwerte. Die PV-Balken zeigen im grauen Bereich dagegen die gemessene Leistung.

**Energiezähler (optional).** Sind Energiezähler zugeordnet, nimmt Earnie für diese Kanäle die Energie laut Zähler statt des Leistungsmittels:

| Backend | Felder | Kanäle |
|---------|--------|--------|
| Loxone (Virtual Output) | `sens_pv_energy`, `sens_grid_energy_*`, `consumer.*.sens_energy_total` | PV, Netz, Verbraucher |
| Home Assistant | `sens_pv_energy`, `sens_grid_energy_import`, `sens_grid_energy_export` in `plant.ehal_bindings` (`device_class=energy`, bevorzugt `state_class=total_increasing`) | PV und Netz; Batterie und Flex bleiben auf dem Leistungsmittel |

In diesen Fällen bleibt ein Kanal auf dem Leistungsmittel:

- **Zähler fehlt oder ist veraltet:** Es kommt kein Wert an, oder er ist älter als das Dreifache des Wiederholintervalls.
- **Gemeinsamer Zähler:** Der Zähler misst mehrere Verbraucher (`subtract_consumer_ids`).
- **Zähler zu grob:** Der Zählerstand hat höchstens eine Nachkommastelle, z. B. ganze kWh. **EHAL-Com** zeigt dann die Warnung *Zählerstände zu grob — bitte handeln*. Abhilfe bei Loxone: `<v.3>` statt `<v>` im Virtual-Output-Befehl.
- **Zähler springt:** Der Zählerstand steigt in einer Viertelstunde unplausibel stark, z. B. nach einer geänderten Skalierung in Loxone (923 → 9233 kWh). Das Log warnt mit altem und neuem Zählerstand.
- **Zähler passt nicht zur Leistung:** Zähler und gemessene Leistung weichen stark voneinander ab. Der Zähler misst dann etwas anderes, z. B. den Gesamtertrag eines Hybrid-Wechselrichters mit Batterieentladung statt des PV-Ertrags. **EHAL-Com** zeigt die Warnung *Zähler passt nicht zur Leistung — bitte prüfen*. Bei zu wenigen Messwerten, z. B. nach einem Neustart, entfällt diese Prüfung, und der Zähler gilt.
- **Bezugszähler ohne Einspeisezähler:** Er gilt für das Netz nur in Viertelstunden ohne nennenswerte Einspeisung, sonst würde die Einspeisung fehlen.

Beide Warnungen und ihre Abhilfe beschreibt [EHAL-Com](ehal-com.md) (auf Englisch).

**Netzbezug für das leistungsabhängige Netzentgelt.** Die Monatsspitze braucht den Bezug je Viertelstunde ohne Einspeisung. Ist ein Bezugszähler (`sens_grid_energy_import`) zugeordnet, stammt der Bezug aus diesem Zähler, auch wenn er nur alle paar Minuten einen neuen Stand meldet. Ohne Zähler oder bei unbrauchbaren Zählerständen gilt der Mittelwert der gemessenen Bezugsleistung.

**Zeitumstellung und Zeitzone:**

- **Herbst-Zeitumstellung:** Die Stunde 02:00–03:00 gibt es in dieser Nacht zweimal. Chart 1, Verbrauch & Kosten, Soll/Ist und das Ersparnis-Buch führen beide Durchläufe als eigene Viertelstunden. Bei Log-Zeilen ohne UTC-Zeitpunkt (aus Versionen vor 2.8) bleiben die Viertelstunden der doppelten Stunde leer.
- **Zeitzone des Rechners:** Die Charts zeigen alle Werte in der Zeitzone des Standorts (`timezone_name`), auch wenn der Rechner in einer anderen Zeitzone läuft (z. B. ein Container mit `TZ=UTC`). Log-Zeilen ohne UTC-Zeitpunkt liest Earnie in der Zeitzone des Rechners, der sie anzeigt. Hat ein Rechner mit anderer Zeitzone das Log geschrieben, sind diese Zeilen um den Unterschied verschoben.

### Flexible Verbraucher

**Farben:** Flexible Verbraucher erscheinen als gestapelte Runter-Segmente. Jeder bekommt automatisch eine von acht Farben. Pool, Poolfilter, E-Auto und Wärmepumpe haben feste Vorzugsfarben, die übrigen erhalten die nächste freie Farbe. Chart 1 und Sankey zeigen denselben Verbraucher in derselben Farbe. Eine eigene Wahl ist mit `chart_color_index` (0–7) möglich, siehe [Flexible Verbraucher](../konfiguration/flexible-verbraucher.md).

**Kräftig oder gedämpft:** Im grauen Bereich (Vergangenheit) sind die Farben der Verbraucher voll gesättigt. Im neutralen Bereich (laufender Plan) und im grünen Bereich (Preis-Prognose) sind sie gedämpft. Legende und Sankey zeigen immer die volle Farbe.

**Bekannte und manuelle Geräte (`earnie_role: known` und `manual`):** Die Planung zählt diese Geräte zur Grundlast. Chart 1 zeigt ihre geplante Leistung trotzdem als eigene Runter-Segmente. Live-Betrieb und Szenario-Explorer nehmen dabei an, dass die Geräte wie empfohlen starten.

**Legende (Monitor, Chart 1 und 2):** Die Legende steht auf allen Bildschirmgrößen unter dem Chart und lässt sich mit **Legende** aufklappen.

### Rechte Y-Achse (0–100, skaliert)

| Spur | Darstellung | Bedeutung |
|------|-------------|-----------|
| SoC (optimiert) | Grüne Linie; bei mehreren Speichern eine Linie je Speicher (`SoC · {Bezeichnung}`) in Farbvarianten | Ladezustand der Batterie bzw. Reserve: im Verlauf aus dem Log, danach laut Plan |
| ESS-Mode-Underlay | Dickere, halbtransparente Linie hinter dem SoC, nur am Hauptspeicher (Primär-SoC) | Batteriemodus, siehe unten |
| Reserve-Boden (SoC-Min angehoben) | Gelb-orange, schmaler und kräftiger als das ESS-Mode-Underlay, darüber am Hauptspeicher | Zeiten, in denen Earnie Energie für eine virtuelle Powerstation zurückhält, siehe unten |
| SoC BL Ziel | Dieselbe Farbe wie der SoC, gepunktet, eine durchgehende Linie | Speicherstand der Vergleichsbatterie, siehe unten |
| Preis (rot) | Strompreis skaliert | Hover: Cent/kWh |
| Einspeisepreis (orange, gestrichelt) | Einspeisevergütung skaliert | Hover: Cent/kWh |

**Mehrere Speicher:** Je größer die Kapazität, desto dicker die Linie. Virtuelle Powerstations erscheinen als **gestrichelte** Linien mit unterschiedlichen Strichmustern. So bleiben überlappende Linien unterscheidbar. Mehrere Hausbatterien simuliert Earnie einzeln. Der gemeinsame SoC der Anlage ist nach Energie gewichtet; fehlt im Log der SoC einer Batterie, hat der Verlauf dort eine Lücke.

**ESS-Mode-Underlay:** Die Farbe zeigt den Batteriemodus.

| Farbe | Modus |
|-------|-------|
| Cyan | Entladesperre (Hold) oder Zwangsleistung unter 5 % von `max_power_kw` |
| Blau | Zwangsladen ab 5 % |
| Magenta | Zwangsentladen ab 5 % |
| ohne Underlay | Automatik |

Hält der Wechselrichter die Batterie an seinem eigenen Min-SoC, sendet Earnie Automatik statt Entladesperre. Verlauf und Plan zeigen dort deshalb kein Underlay.

**Reserve-Boden:** Für eine virtuelle Powerstation hebt der Plan den minimalen SoC der Hausbatterie über den eingestellten Minimal-SoC, solange sich die Reserve lohnt. Das Band markiert die Slots, in denen der geplante SoC auf diesem Boden liegt und die Batterie deshalb nicht weiter entlädt. Liegt der SoC darüber, bleibt die Linie ohne Band. Der geplante SoC sinkt durch Entladen nicht unter diesen Boden und nicht unter den Min-SoC, den der Wechselrichter hält. Das Band erscheint nur im Plan, nicht im Verlauf und nicht beim Zwangsladen.

**SoC BL Ziel:** Links von **Jetzt** zeigt die Linie den gebuchten Verlauf des laufenden SA-Tages aus dem Ersparnis-Buch. Rechts davon läuft der Plan an derselben Stelle weiter. Die Linie springt deshalb weder bei **Jetzt** noch beim SA-Tageswechsel. Ohne Ersparnis-Buch (erster Start, nicht lesbar) gibt es keine Linie, ein Hinweis unter dem Chart sagt das. Im Szenario-Explorer gibt es kein Buch: Dort beginnt die Linie bei **Jetzt** am SoC aus dem Log.

**Verbraucher mit Tagesziel 0:** Verbraucher mit Tagesziel 0 (`daily_target_kwh` im Hausprofil) und Energie im Flex-Profil plant Earnie nicht. **SoC BL Ziel** enthält ihre Energie trotzdem, die BL-Ziel-Kosten und der BL-Ziel-Verbrauch in Chart 2 dagegen nicht. So vergleicht **Erwartet** gleiche Energie mit gleicher Energie.

**Abstand zwischen SoC und SoC BL Ziel:** Er entsteht durch Lastverschiebung (Flex oder E-Auto zeitlich anders platziert) und/oder durch die Batteriestrategie (Netzladen, Entladen, Halten).

### Hintergrundzonen und Marker

Die Hintergrundzonen (Details im **?** der Chart-1-Überschrift):

- **Grau:** Vergangenheit (Log).
- **Neutral:** Plan ab Jetzt, solange die Preise veröffentlicht sind.
- **Grün:** extrapolierte Preise bis zum Fensterrand.

Vertikale Marker zeigen **SA₀**, **SA₁** und **SA₂** sowie **Jetzt**, sobald die aktuelle Zeit im sichtbaren Fenster liegt.

### Soll/Ist-Icons

Soll/Ist-Icons erscheinen im grauen Log-Bereich, und zwar nur für Slots mit echtem Eintrag im Produktiv-Log:

| Symbol | Kategorie | Farbe | Bedeutung |
|--------|-----------|-------|-----------|
| ▲ | Hinweis | grün | Unkritische Abweichung (z. B. Wärmepumpe: Freigabe ohne Anlauf) |
| ◆ | Warnung | gelb | Erwartete Abweichung (z. B. Pool im Sollband, Zwangs-Laden lädt 60–80 % der Zielenergie, Wärmepumpe ohne Freigabe angesprungen) |
| ⬡ | Fehler | rot | Anweisung von Earnie nicht befolgt |

Die Marker liegen oberhalb der Chart-Fläche; beim **Hover** erscheinen Kategorie und Regeltext. Pro Slot sind mehrere Icons möglich, z. B. für Batterie und E-Auto.

**Regeln mit Energievergleich.** Diese Regeln vergleichen die im Slot gemessene Energie mit der geplanten. Fehlt für den Slot der gemessene Mittelwert, erscheint kein Marker. Kleine Fehlmengen lösen ebenfalls keinen Marker aus. Der Tooltip zum Zwangs-Laden nennt den erreichten Anteil sowie Soll und Ist in kWh.

| Fall | Marker | Bedingung (Standard) | Einstellbar als |
|------|--------|----------------------|-----------------|
| Zwangs-Laden: Ziel nicht erreicht | gelb | 60 % bis unter 80 % der Zielenergie und mehr als 0,1 kWh fehlen | `params.max_ratio`, `params.min_shortfall_kwh` |
| Zwangs-Laden: Ziel deutlich verfehlt | rot | unter 60 % der Zielenergie und mehr als 0,1 kWh fehlen | `params.max_ratio`, `params.min_shortfall_kwh` |
| Wärmepumpe: Freigabe, aber nicht angesprungen | grün | unter 50 % der geplanten Energie und mehr als 0,1 kWh fehlen | `params.max_ratio`, `params.min_shortfall_kwh` |
| Wärmepumpe: ohne Freigabe angesprungen | gelb | keine Freigabe geplant und mehr als 0,1 kWh aufgenommen (im Mittel mehr als 0,4 kW) | `params.min_energy_kwh` |

> **Hinweis:** Läuft die Wärmepumpe auch für Warmwasser und misst der Leistungswert das mit, kann die Warnung „ohne Freigabe angesprungen“ bei der Warmwasserbereitung erscheinen. Abhilfe: die Regel abschalten oder die Schwelle erhöhen.

**Regelwerk:** Die Regeln stehen in `config/deviation_rules.json` (Schema: `deviation_rules.schema.json`). Die Schwellen gelten je Regel.

**Regel abschalten:** Eine nicht benötigte Regel mit `"enabled": false` abschalten und in der Datei stehen lassen. Earnie wertet sie dann nicht aus. Wird die Regel `battery_forced_charge_target_missed` dagegen gelöscht, setzt die Konfig-Migration sie wieder ein und meldet den Schritt bis dahin als offen.

**Regeln der Vorlage** (`share/config/deviation_rules.example.json`):

| Regel-ID | Scope | Kategorie |
|----------|-------|-----------|
| `swimspa_thermal_band_ok` | swimspa | Warnung |
| `ev_pv_follow_missing` | ev | Fehler |
| `ev_should_charge` | ev | Fehler |
| `battery_forced_discharge_missing` | battery | Fehler |
| `battery_forced_charge_missing` | battery | Fehler |
| `battery_forced_charge_target_missed` | battery | Warnung |
| `wp_heating_enable_no_start` | wp_heating | Hinweis |
| `wp_heating_runs_without_enable` | wp_heating | Warnung |
| `swimspa_filter_should_run_missing` | pool_filter | Fehler |
| `swimspa_filter_runs_unexpectedly` | pool_filter | Fehler |
| `swimspa_filter_over_nominal` | pool_filter | Warnung |

## Seitenverhältnis der Charts

Chart 1, Chart 2 und das Energiefluss-Diagramm (Sankey) behalten auf Desktop und Tablet ein festes Seitenverhältnis Breite:Höhe. Die Werte stehen in `config.json` unter `ui.chart_aspect_ratios`, je Chart eine Zahl größer 0 und höchstens 10:

```json
"ui": {
  "chart_aspect_ratios": { "chart1": 3, "chart2": 3, "sankey": 3 }
}
```

Fehlt ein Wert, gilt 3 (also 3:1). Jeder Chart ist mindestens 320 px hoch, das Sankey mindestens so hoch, wie seine Verbraucher Platz brauchen. Das Sankey wird außerdem nach der aktuellen Gesamtleistung flacher (siehe [Energiefluss (Live-Sankey)](#energiefluss-live-sankey) unter „Höhe nach Gesamtleistung“). Eine Änderung wirkt beim nächsten Neuladen der Seite, ohne Neustart. Auf dem Smartphone behalten die Charts ihre feste Höhe (Chart 1 450 px, Chart 2 520 px, Sankey nach Anzahl der Verbraucher).

## Navigation nach Chart 1

| Steuerung | Verhalten |
|-----------|-----------|
| ← Zurück | Blättert SA-Zyklen im Produktiv-Log zurück |
| Vor → | Desktop: einen Zyklus Richtung Live (im Live-Fenster deaktiviert). Mobil: Wechsel SA₀→SA₁ ↔ SA₁→SA₂ bzw. einen Zyklus Richtung Live |

Die kompakten Buttons stehen in einer Zeile **ohne** Fließtext dazwischen (mobil-tauglich) und liegen **zwischen Chart 1 und Sankey**; Chart 2 folgt darunter. Der Desktop zeigt standardmäßig SA₀→SA₂, mobil bleibt es bei 24-h-Segmenten.

## Chart 2: Kontostand mit und ohne Earnie

**Überschrift** „Kontostand: mit und ohne Earnie“ mit **?**. Chart 2 ist eine Kontoansicht: Die Linien zeigen den **Kontostand seit Fensterstart**, also Stromkosten und Einspeiseerlöse zu den Preisen des Ersparnis-Buchs, ohne Grund- und Netzgebühren. Beide Linien beginnen bei 0 €; fällt eine Linie, wird bezahlt, steigt sie, kommt Geld durch Einspeisung herein. Es ist weder ein Bankkonto noch die Stromrechnung.

| Bereich | Mit Earnie | Vergleich |
|---------|------------|-----------|
| Links von **Jetzt** | gebuchte Kosten aus dem Ersparnis-Buch („Mit Earnie (gebucht)“) | Vergleichsanlage des Buchs: gleiche PV, gleiche Preise, je Gerät der gleiche Tagesverbrauch zur gewohnten Zeit, Batterie im Herstellermodus („Ohne Earnie (gebucht)“) |
| Rechts von **Jetzt** | Plan („Optimiert (Plan)“, gestrichelt) | **BL Ziel** ab dem Speicherstand der Vergleichsbatterie („BL Ziel (Plan)“, gestrichelt) |

Die Vergleichslinie ändert bei **Jetzt** also ihre Bedeutung: links die Vergleichsanlage des Buchs, rechts BL Ziel. Der **?**-Hilfetext sagt das ebenfalls.

**Abgeschlossene Tage und laufender Tag.** Das Buch rechnet jeden Tag nach, wenn er abgeschlossen ist, denn erst dann steht der Tagesverbrauch jedes Geräts fest. Für den laufenden Tag zählt bis dahin nur die Batterie; verschobene Geräte, E-Auto und Heizstab kommen beim Tagesabschluss dazu. Links von **Jetzt** kann sich die Vergleichslinie eines Tages deshalb mit seinem Abschluss noch ändern.

**SoC am Ende.** Plan und BL Ziel starten bei **Jetzt** von verschiedenen Speicherständen. Der Abstand der Linien enthält deshalb auch den Wert der Energie, die der Plan zu Beginn mehr oder weniger im Speicher hat. Das Label „SoC am Ende“ nennt, wie sich der Wert dieses Speicherabstands bis zum Fensterende ändert. Es steckt wie die SoC-Korrektur des Buchs in keinem Abstand: Erst „Erwartet“ und „SoC am Ende“ zusammen zeigen, was der Plan gegenüber BL Ziel bringt.

**Verankerung.** Ein Umschalter über dem Chart wählt, wie die Vergleichslinie liegt; die Wahl bleibt für die Sitzung erhalten.

- **Gemeinsamer Start** (Standard): Beide Linien beginnen bei 0 €. Der Abstand bei Jetzt ist das **bisher** Gesparte, am Fensterende das **Gesamte**.
- **Ist bei Jetzt**: Die Vergleichslinie ist so verschoben, dass sich beide Linien bei Jetzt treffen. Der Abstand am Fensterende ist das **erwartete**; das **bisher** Gesparte steht als Label bei Jetzt.

Die Fläche zwischen den Linien ist **grün**, wo die Linie mit Earnie oben liegt, und **rot**, wo sie unten liegt. Bei „Gemeinsamer Start“ heißt grün: seit Fensterstart gespart. Bei „Ist bei Jetzt“ heißt grün links von Jetzt: bis dahin mehr gespart als bis Jetzt; ein Tag, der gleichmäßig spart, ist dort also rot. Die Labels nennen die Beträge. Liegt das Fenster ganz in der Vergangenheit (Blättern), steht der Anker an seinem Ende; liegt es ganz in der Zukunft (Smartphone, zweiter Tag), gibt es keinen Umschalter und das Label heißt **Plan**.

**Labels.** **Bisher** steht bei Jetzt, **Erwartet** bzw. **Gesamt** am Fensterende. Die **SoC-Korrektur** des laufenden Tags (Speicherstand gegenüber der Vergleichsbatterie, bewertet zum mittleren Bezugspreis) steckt in keinem Abstand und steht als eigenes Label bei Jetzt. Abgeschlossene Tage im Fenster zeigen oben ihr **Ergebnis** aus dem Buch; Tage mit weniger als 80 % gebuchten Slots sind als „unvollständig“ markiert. Beträge stehen ohne Vorzeichen, die Bedeutung als Wort dabei: „gespart“ oder „mehr ausgegeben“, bei der SoC-Korrektur „gutgeschrieben“ oder „abgezogen“. Das Dezimalzeichen folgt der Sprache des Browsers: Steht in den Spracheinstellungen Englisch vor Deutsch, zeigt Earnie einen Punkt (`2.18 €`), sonst ein Komma (`2,18 €`). Das gilt auch für kWh, kW und Prozent, für Tabellen und für die Achsen der Charts. Nur Eingabefelder zeigen weiter einen Punkt.

**Orange Slots** hat das Buch nicht gezählt (fehlende Messwerte, Buch nicht gelaufen, fehlende Log-Daten). Sie zählen auf beiden Seiten null. Die gerade laufende Viertelstunde erscheint erst, wenn sie gebucht ist. Läuft das Buch nicht oder ist es nicht lesbar, steht unter dem Chart ein kurzer Hinweis.

**Verbrauchskontrolle.** Das kleine Panel darunter prüft nur, ob beide Seiten mit demselben Verbrauch gerechnet wurden; es ist kein zweites Ergebnis. Es zeigt Vergleich minus optimiert in kWh, **null am Horizontende** (auch wenn das sichtbare Fenster früher endet).

- **Bei Jetzt:** Der Wert ist der Energieunterschied des Plans über den restlichen Horizont. Ist er nennenswert, nennt ein Hinweis unter dem Chart den Unterschied: „Erwartet“ enthält dann auch den Preis dieser Energie.
- **Rechts von Jetzt:** Die Linie zeigt auch zeitlich verschobene Verbraucher. Sie verlässt null, solange eine Seite früher verbraucht, und kehrt zurück, wenn die andere aufholt.
- **Links von Jetzt:** Die Linie ist flach, weil beide Seiten je Tag dieselbe Energie haben.

### Kachel „Mit Earnie gespart“

Über Chart 2 zeigt der Monitor das Ergebnis aller abgeschlossenen SA-Tage seit Beginn der Zählung, mit Datum und Anzahl der Tage. War Earnie insgesamt teurer, heißt die Kachel „Mit Earnie mehr ausgegeben“. Verglichen wird mit einer Anlage ohne Earnie: gleiche PV, gleiche Preise und je Gerät der gleiche Tagesverbrauch, aber zur gewohnten Zeit:

- **Geräte:** laufen so, wie das Hausprofil sie beschreibt (eingestellte Startzeit, Wärmemodell).
- **Poolfilter:** läuft in seinem eigenen Fenster.
- **E-Auto:** lädt ab dem Einstecken mit voller Leistung.
- **Heizstab neben Gas, Öl oder Pellets:** bleibt aus, seine Wärme kommt aus dem Brennstoff.
- **Hausbatterie:** arbeitet im Herstellermodus (Eigenverbrauch), mit den aktuellen Lade- und Entladegrenzen des Wechselrichters und ohne virtuelle Reserve. Sperrt der Wechselrichter das Entladen, entlädt auch die Vergleichsbatterie nicht. Mehrere Hausbatterien zählen als eine gemeinsame Batterie (Kapazität und Leistung zusammengezählt).

**Heute bisher (vorläufig)** nennt den laufenden Tag mit denselben Zahlen wie **Bisher** und **SoC** in Chart 2, beide stammen aus demselben Stand. Vorläufig heißt: Bis zum Tagesabschluss zählt nur die Batterie, verschobene Geräte, E-Auto und Heizstab kommen dann dazu. Der Tag geht erst mit seinem Abschluss in die Summe ein. Die Zeile fehlt, solange der Tag keine gebuchte Viertelstunde hat oder Chart 2 noch keine Daten zeigt, und sobald der Tag zu Ende ist.

Der **?**-Hilfetext nennt den Vergleich, seine Grenzen und die Anzahl der unvollständigen Tage ([Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#monitor)). Er nennt auch die Geräte **ohne eigenen Zähler**: Ihr Verschieben ist nicht bewertet, sie zählen im Vergleich zur gemessenen Zeit. Auf Home Assistant zählt ein Gerät nur mit zugeordneter Leistung (`sens_power_act`, beim E-Auto die Ladeleistung der Wallbox) oder, bei Geräten ohne Leistungsvorgabe, mit Laufstatus (`sens_consumer_active`). Auf OpenEMS liest Earnie keine Leistung je Gerät; dort zählt nur die Batterie.

**Ohne Hausbatterie** läuft das Buch auch: Die Vergleichsanlage hat dann ebenfalls keine Batterie, und eine SoC-Korrektur gibt es nicht.

**Neue Zählung nach einem Update.** Ändert sich die Rechnung des Buchs, beginnt eine neue Zählung; die frühere Summe ist darin nicht enthalten. In der ersten Woche sagt das eine Zeile unter der Kachel. Wer die neue Zählung rückwirkend aus dem Verlauf füllen will, baut das Buch neu auf (Earnie vorher stoppen): `python -m scripts.build_savings_ledger --since <JJJJ-MM-TT> --rebuild`.

Die Kachel und ihre Zeile **Heute bisher** bleiben beim Blättern in frühere Tage gleich. Fehlt ein Ergebnis, steht dort kein Betrag, sondern der Grund: Das Buch läuft noch nicht, es gibt noch keinen abgeschlossenen Tag oder keine gebuchte Viertelstunde. Ein unlesbares Buch erscheint als Warnung.

## Energiefluss (Live-Sankey)

<a id="energiefluss-live-sankey"></a>

Der Sankey zeigt die aktuellen Leistungen und aktualisiert sich etwa alle 10 Sekunden. Die Verbraucher haben dieselben Farben wie in Chart 1. Liegt ein Optimierungslauf vor, zeigt er zusätzlich Soll und Ist für Batterie und Flex. Hat der Lauf Modus, Zielleistung oder Ziel-SoC der Batterie nicht gemeldet, steht an ihrer Stelle „—“, nicht 0 oder „Normal“.

| Teil | Backends | Benötigte Signale |
|------|----------|-------------------|
| PV / Netz / Batterie / Hausleistung | **Loxone, Home Assistant, OpenEMS** | Anlagenwerte des Backends |
| Flex-Leistungen (Verbraucherknoten, Grundlast-Aufteilung) | **Loxone, Home Assistant**; nicht OpenEMS | Push von `sens_power_act`, beim E-Auto `sens_evcs_active_power` |
| EV-SoC in der Knotenbeschriftung beim Laden | **Loxone, Home Assistant**; nicht OpenEMS | Push von `sens_evcs_soc_act` |

Lädt ein E-Auto, zeigt der Flex-Knoten den aktuellen SoC in der Beschriftung, sofern das Smarthome `sens_evcs_soc_act` des E-Autos an Earnie pusht (Loxone über Virtual Output, Home Assistant über das Paket aus EHAL-Com).

**Höhe nach Gesamtleistung:** Die Höhe des Sankey zeigt, wie viel Leistung gerade fließt. Die Gesamtleistung ist die Summe der Quellen (PV + Netzbezug + Batterie-Entladung). Maßstab ist die höchste Gesamtleistung im Produktiv-Log der letzten 7 Tage:

- **Volle Höhe:** Fließt so viel wie in dieser Spitze oder mehr, hat der Sankey die volle Höhe aus dem Seitenverhältnis (siehe [Seitenverhältnis der Charts](#seitenverhältnis-der-charts)).
- **Weniger Leistung:** Bei der halben Spitze ist er halb so hoch, und der Inhalt darunter rückt nach oben. Er wird nie kleiner, als die Beschriftungen der Verbraucher Platz brauchen. Die Höhe ändert sich in Stufen, damit das Bild bei kleinen Schwankungen ruhig bleibt.
- **Smartphone:** Dasselbe gilt für die feste Höhe des Diagramms.
- **Anzeige:** Unter dem Sankey stehen die Gesamtleistung und die Spitze, an der sie gemessen wird.
- **Keine Werte:** Enthält das Produktiv-Log der letzten 7 Tage keine Leistungswerte, bleibt die Höhe fest, und die Zeile unter dem Sankey sagt das.

Sind PV, Netz, Batterie und Haus alle exakt 0 kW, zeichnet Earnie keinen Sankey, sondern eine gelbe Warnung. Bei Loxone ist die häufigste Ursache ein zu seltener Push: Bleibt ein Leistungswert länger als 3 × Wiederholintervall aus (Standard 10 s, also 30 s), nimmt Earnie 0 an (Status „0 angenommen (verstummt)“, siehe [Push-Takt](../referenz/loxone-signals.md#push-cadence-sb-neutral) (auf Englisch)). Den Status je Signal zeigt **EHAL-Com → Live-Lesen**.

## Footer

| Element | Inhalt |
|---------|--------|
| **Datenbasis** | Expander: eingeklappt der Pfad zum Produktiv-Log; ausgeklappt Runtime, Merge-Pfad und Flex-Soll |
| **Optimierungs-Takt** | Viertelstunden; letzter Lauf von main.py bzw. App |
| **Nächster main.py-Takt** | Countdown und **?** (Erklärung zur Synchronisation) |
| **Quellenzeile** | Nachweis für Wetterdaten (Open-Meteo.com, CC BY 4.0) und Strommarktdaten; auf allen Seiten, die solche Daten zeigen ([Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen)) |

## Analyse Verbrauch & Kosten (Betrieb)

**Kontostand mit und ohne Earnie** (oben): dieselbe Kontoansicht wie [Chart 2](#chart-2-kontostand-mit-und-ohne-earnie), für das gewählte 7- oder 28-Tage-Fenster und ganz aus dem Ersparnis-Buch. Das Fenster liegt in der Vergangenheit, der Anker steht deshalb am Fensterende: **Gemeinsamer Start** (Standard) lässt beide Linien bei 0 € beginnen, der Abstand am Fensterende ist die Ersparnis des Zeitraums (Label **Zeitraum**); bei **Ist bei Jetzt** enden beide Linien dort. Der Umschalter ist unabhängig von dem im Monitor. Die y-Achse beginnt bei 0 € am Fensterstart, ihre Werte ändern sich also beim Blättern.

Statt der Verbrauchskontrolle zeigt das Panel darunter die **Ersparnis seit Fensterstart** auf eigener Skala, grün oder rot gefüllt. Statt eines Ergebnis-Labels je Tag sind nur **unvollständige** Tage markiert; die SoC-Korrekturen der Tage, die ganz im Zeitraum liegen, nennt eine Zeile unter dem Chart. Orange Bereiche hat das Buch nicht gezählt (z. B. vor seinem Start).

Die übrige Auswertung teilt die Energieflüsse genauso auf wie Chart 1 (siehe [Energiebilanz lesen](#raufrunter-algorithmus-wasserfall)).

- **Verteilung:** Netz-, PV- und Batteriestrom werden anteilig auf Grundlast und gemessene Flex-Verbraucher verteilt. Manuelle Geräte mit eigener Leistungsmessung erscheinen einzeln; ohne eigene Messung steckt ihr Verbrauch in der Grundlast, auch wenn ein Start geplant war.
- **Kosten am Verbrauchsort:** Kosten entstehen nur für den **Netzanteil** (Netzanteil × Importpreis); PV und Batterie-Entladung zählen mit 0 €.
- **Quelle und Zeitraum:** Grundlage ist das Produktiv-Log. Die Charts zeigen rollierende **7-** bzw. **28-Tage**-Fenster (mit Navigation: **←** / **→** blättern, **Gehe zu** springt zu einem Datum, und zwar in das Fenster, das den größten Teil dieses Tages enthält). Kommen neue Daten hinzu, bleibt die Ansicht beim neuesten Fenster bzw. gleich viele Fenster davor. Die Kennzahlen umfassen zusätzlich die letzten **365 Tage** vorhandener Log-Daten. Viertelstunden im Log ohne jeden Ist-Messwert lässt die Auswertung weg; eine Warnung auf der Seite nennt ihre Anzahl.
- **Verbrauch vs. Preis & PV:** Gestapelte Verbrauchsbalken je Verbraucher, darunter (negativ) die **Einspeisung** aus PV und Batterie. Dazu kommen die PV-Erzeugung als Fläche und der Importpreis als Stufenlinie. Balken und PV-Fläche teilen sich eine Achse in kWh je Viertelstunde und sind direkt vergleichbar. Die Farben entsprechen Chart 1 im Monitor.
- **Batterie-Energieflüsse:** Gestapelte Lade- und Entladebalken, inklusive **Standby** aus dem Hauskonfigurator (`standby_power_kw` × Fensterstunden).
- **Text unter dem Batterie-Chart:** Grundlage sind die gemessenen Lade- und Entladeenergien der Batterie, nicht die Balken. Die Balken zeigen nur Entladung, die eine Last oder Einspeisung aufnimmt.
  - **SoC-Korrektur:** Der Text nennt den SoC am Anfang und am Ende des Fensters. Die Änderung des Speicherinhalts ist für Wirkungsgrad und Standby herausgerechnet. Fehlt der SoC im ersten oder letzten Slot des Fensters oder fehlt die Batteriekapazität im Hauskonfigurator, rechnet Earnie ohne SoC-Korrektur, und der Text nennt den Grund.
  - **Wirkungsgrad:** Der Text nennt einen empfohlenen Wert für den Hauskonfigurator, daneben den Nominalwert.
  - **Standby:** Der Text nennt eine empfohlene Standby-Leistung in kW, daneben den Nominalwert. Bei einer Abweichung über 20 % erscheint ein Hinweis.
  - **Mehrere Hausbatterien:** Der Text nennt nur die gemessenen Summen und den Standby aller Batterien. Eine Empfehlung für Wirkungsgrad und Standby gibt es dann nicht, weil die Messung für alle Batterien zusammen gilt und die Werte je Batterie eingetragen werden.
  - **Selbstentladung:** Ein zweiter Text nennt einen Vergleichswert zur eingetragenen Selbstentladung (`idle_drain_kw`). Er wirkt erst, wenn er im Hauskonfigurator eingetragen wird.
  - **PV-Messung prüfen:** Dieser Hinweis erscheint, wenn in den Balken ein merklicher Teil der gemessenen Entladung fehlt, weil PV und Netz die Last laut Messung schon decken. Typische Ursache: Der PV-Wert ist die Eingangsleistung eines Hybrid-Wechselrichters und enthält die Batterieentladung. Abhilfe: die Summe der PV-String-Leistungen an `sens_inv_power_pv` senden.
- **Wärmeinhalt:** Der Chart darunter vergleicht den simulierten mit dem gemessenen Wärmeinhalt von Wärmespeichern und Pools. Dazu kommt ein Fächer der letzten 12 stündlichen Prognosen (bis zu 24 Stunden voraus). Lässt sich `optimization_history.jsonl` nicht lesen, zeigt die Seite an dieser Stelle einen Fehler mit der Ursache statt eines leeren Charts.

## Szenario-Explorer

Der Szenario-Explorer hat eigene Charts und eine eigene Monatsauswertung. Grundlage ist `runtime/backtesting_log.json`, nicht das Produktiv-Log. Die Sunset-2-Sunset-Navigation gibt es dort nicht.

**Gesamtkosten und -Verbrauch, Spalte „Jahres Verbrauch“:** In allen Zeilen der gebuchte Verbrauch der jeweiligen Stundenreihe (jeder Zeitslot einmal); der Speicher-Standby steht in einer eigenen Spalte. Erklärung: [Betriebsmodi](betriebsmodi.md#gesamtkosten-und--verbrauch), [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#gesamtkosten-jahres-verbrauch-kwh).
