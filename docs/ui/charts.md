# Charts & Panels

Diese Seite beschreibt Charts und Panels der Seite **Monitor** (Sunset-2-Sunset; Code: `ui/simulation_results.py`, `ui/charts.py`, `ui/live_mode.py`). Überblick über die Modi: [Betriebsmodi](betriebsmodi.md). Der **Szenario-Explorer** nutzt teilweise dieselben Chart-Komponenten, hat aber eigene Kosten- und Monatscharts.

## Seitenaufbau (Monitor / Sunset-2-Sunset)

| Bereich | Inhalt |
|---------|--------|
| Kopf | Seitentitel mit **?** (Geltungsbereich des Modus: Sunset-2-Sunset bzw. Szenario-Explorer) |
| Sidebar | Hinweise zu Env und Setup, Fortschritt der Ersteinrichtung, **Sichern & Übertragen** (Konfigurations-ZIP, Support-Paket); unten **Info / About** (Banner, Version, Kontakt). PV- und Batterie-Parameter liegen im **Szenarienkonfigurator** bzw. Hauskonfigurator, nicht in der Sidebar. |
| Menü | `st.navigation` mit den Abschnitten Betrieb, Konfiguration, Daemon Control |
| Charts | Reihenfolge: Chart 1 → Navigation ←/→ → Sankey → Chart 2 |
| Sankey | Live-Energiefluss unter Chart 1 (nach der Navigation). Anlagenwerte (Plant) kommen über das EHAL-Backend; Flex und EV-SoC siehe [Energiefluss](#energiefluss-live-sankey). |
| Footer | Trennlinie, dann **Datenbasis** (Expander, Log-Pfad), dann Optimierungs-Takt / Countdown |

Wartet die Seite auf **main.py**, erscheint **über** den Charts ein blauer Sync-Hinweis (Countdown und **?**). Im Footer steht zusätzlich ein **?** beim nächsten main.py-Takt.

## Chart 1: Leistung, SoC & Preis

**Überschrift:** Fensterbezeichnung und Datumsbereich, z. B. „SA₀→SA₂ (Live)“ am Desktop bzw. „SA₀→SA₁ (Live)“ mobil. Das **?** daneben erklärt die Hintergrundzonen (grau, neutral, grün) und die Navigation.

**Welcher Plan:** Rechts von **Jetzt** zeigt Chart 1 genau den Plan, den Earnie in diesem Lauf an Batterie und Verbraucher geschickt hat: den ganzen Horizont aus derselben Optimierung, Slot für Slot.

**BL Ziel: gleiche Energie, gleiche Zeit.** BL Ziel bekommt dieselbe Restenergie je Verbraucher wie der Plan (was heute noch zu liefern ist), sodass beide Seiten dieselbe Energie liefern. BL Ziel bekommt dafür auch dieselbe Zeit wie der Plan: Ein Verbraucher ohne Fertigstellungszeit muss seine Restenergie bis Mitternacht des aktuellen Tages bekommen, einer mit Fertigstellungszeit bis zu dieser. BL Ziel verteilt die Energie nur auf diese Slots und schiebt sie nicht in die günstige Nacht oder die PV des nächsten Tages. Ausnahme Wärmepumpe, Pool mit Temperaturmodell und Heizstab (Live): Der Plan verteilt ihre Energie über das ganze Planungsfenster, nicht nur bis Mitternacht. Mit Wärmespeicher oder Pool hält er dabei das Temperaturband ein, bei einer Wärmepumpe ohne Speicher deckt er den Bedarf jedes Tages. BL Ziel liefert diesen Verbrauchern deshalb genau die Energie, die der Plan ihnen gibt, und verteilt sie ebenfalls über das ganze Planungsfenster.

**Vergleichsbatterie:** Alle Vergleichsläufe (BL Ziel, BL Profil) rechnen außerdem mit derselben Batterie wie der Plan: mit den aktuellen Lade- und Entladegrenzen des Wechselrichters. Sperrt der Wechselrichter gerade das Entladen, entlädt also auch die Vergleichsbatterie nicht. Eine virtuelle Reserve hält die Vergleichsbatterie nie: Sie ist eine Funktion von Earnie, eine Anlage ohne Earnie hat keine.

**Kein Plan (Automatik):** Findet die Optimierung in einem Lauf keinen gültigen Plan, stellt Earnie die Batterie auf Automatik. Für diesen Lauf gibt es dann keinen Plan: Chart 1 zeigt den Hinweis „kein Plan (Automatik)“ statt eines Verlaufs, und es gibt keine Ersparnis-Prognose. Earnie rechnet dafür keinen Ersatzplan. Der nächste Lauf mit Plan zeigt den Chart wieder.

**Plan berechnet, Anzeige fehlgeschlagen:** Hat ein Lauf einen Plan berechnet, aber Chart 1 und die Ersparnis-Prognose dazu konnten nicht erstellt werden, zeigt Chart 1 diesen Hinweis statt eines Verlaufs. Ob der Plan an die Anlage ging, hängt wie sonst vom Modus ab (im Silent-Modus nicht). Die Ursache steht im Log („Einsparungs-Prognose konnte nicht berechnet werden“ oder „Snapshot konnte nicht gespeichert werden“).

**Größe:** Auf Desktop und Tablet behält Chart 1 ein festes Seitenverhältnis Breite:Höhe, standardmäßig 3:1, und ist mindestens 320 px hoch. Ein breites Fenster macht den Chart also höher, ein schmales flacher. Siehe [Seitenverhältnis der Charts](#seitenverhältnis-der-charts).

**Linke Y-Achse (kW):** Die Balkenhöhe zeigt die Leistung. Die Balkenbreite folgt der Slotdauer (**15 min** über den ganzen Horizont), die Fläche ist also proportional zur Energie. **Ausnahme Verbraucher:** Generic-Schedules werden intern stündlich modelliert und auf Viertelstunden gehalten. Läufe mit `duration_h < 1` können deshalb als mittlere Leistung erscheinen (`nominal × duration_h` in `generic_schedule`).

| Spur | Darstellung | Bedeutung |
|------|-------------|-----------|
| PV | Gelbe Linie | PV-Prognose (durchgängig über grau, neutral und grün) |
| Energiebilanz | Rauf/Runter-Balken (gestapelt) | **↑ kräftig:** PV (gelb), Netzbezug (blau). **↓ kräftig:** Grundlast (braun), Flex. **Gedämpft:** Batterie→Last grün, Batterie→Netz cyan (↑ als Entladung, ↓ als Einspeisung), Netz→Batterie cyan, PV→Batterie gelb-grün, PV→Netz blassgelb. Rauf- und Runter-Säule sind gleich hoch. |

### Rauf/Runter-Algorithmus (Wasserfall)

Pro Slot verteilt Earnie die Leistungen aus den Chart-Feldern auf einzelne Flüsse (`ui/flow_balance_allocate.py`):

```
PV-Rest  := PV − min(PV, Last)
Last-Rest nach PV-Deckung
Netz     → min(Netzbezug, Last-Rest)
Entladen → min(Batterie-Entladen, verbleibende Last)
Laden    ← min(Laden, PV-Rest); PV-Rest reduzieren
Einspeisung (PV) ← min(Einspeisung, PV-Rest)
Einspeisung (Batterie) ← Rest der Einspeisung (≤ Entlade-Rest)
Entladen → Last ← verbleibende Entladung
```

Die gedämpften Segmente im Chart:

| Segment (Chart) | Farbe gedämpft | Bedeutung |
|-----------------|----------------|-----------|
| `battery_charge_pv` | Gelb-Grün | Laden aus PV-Rest |
| `battery_charge_grid` | Cyan | Laden aus Netz |
| `export_pv` | Blassgelb | PV direkt ins Netz |
| `export_battery` | Cyan | Einspeisung aus Entladung (Batterie→Netz) |
| `battery_discharge_load` | Grün | Entladen in die Last (0-Bilanz) |
| `battery_discharge_export` | Cyan | Entladen ins Netz (↑, gleiche kW wie `export_battery` ↓), z. B. bei Zwangsentladen |

Dieselbe Slot-Zuordnung nutzt auch die Auswertung [Analyse Verbrauch & Kosten](#analyse-verbrauch--kosten-live-cockpit).

### Sonderfälle

- **Vorzeichen:** `Netzbezug` und `Geplante Batterie-Aktion` sind vorzeichenkodiert. Bezug und Laden sind positiv, Einspeisung und Entladen negativ.
- **Fehlende Einspeisung:** Fehlt in der Zeile eine explizite Einspeisung, zeichnet der Chart den PV-Überschuss (`offset_kw > 0`) als gedämpfte PV-Einspeisung.
- **MILP (neutraler und grüner Bereich):** Gezeichnet wird der geplante Batteriewert. Am oberen bzw. unteren SoC-Limit entfällt der geplante Lade- bzw. Entladeanteil; der Überschuss erscheint dann als PV-Einspeisung bzw. Netzbezug. Im neutralen MILP-Bereich wird `Netzbezug` nach dem Live-Overlay aus Last, Flex, PV und Batterie neu abgeleitet.

### Ist-Werte im grauen Bereich (Produktiv-Log)

PV, Last, Netz, Batterieflüsse und **Flex-Verbraucher** zeigen im grauen Bereich Ist-Werte aus dem Produktiv-Log.

- **Viertelstunden-Mittel:** `main.py` schreibt in jede Log-Zeile `closed_interval`: den Mittelwert der Leistungsproben über die *vorherige* Viertelstunde. Ein eigener Thread des Optimierers nimmt alle 30 s eine Probe, auch während ein Optimierungslauf rechnet.
- **Nutzung der Mittelwerte:** Chart 1, Verbrauch & Kosten und die Ist-Seite von Soll/Ist nutzen diese Mittelwerte, sobald `sample_count ≥ 3`. Andernfalls dient die Probe am Entscheidungspunkt (`consumption_snapshot`) als Fallback. Ältere Log-Zeilen ohne `closed_interval` bleiben Punktproben.
- **Loxone-Zähler (optional, VO-Push):** Sind die Energie-Felder aktiviert (`sens_pv_energy` / `sens_grid_energy_*` bzw. `consumer.*.sens_energy_total`), liest der Sampler die vom Miniserver gepushten Zählerstände aus der Inbox. Für diese Kanäle setzt er die mittlere Slot-Leistung aus ΔkWh / 0,25 h (`ist_power_source`: `counter`). Den Zählerstand genau zu Beginn und Ende der Viertelstunde rechnet er linear zwischen dem letzten Stand davor und dem ersten danach (Probe alle 30 s oder Abschluss der Viertelstunde). So zählt die Energie bis zur Grenze, auch wenn der Zyklus die Viertelstunde erst eine Minute später abschließt, und die nächste Viertelstunde beginnt genau dort. Liegen die beiden Stände mehr als 5 Minuten auseinander (Neustart, Ausfall), beginnt die Viertelstunde beim ersten Stand in ihr und endet beim Stand des Abschlusses. Zu grobe Zähler (siehe unten) rechnet er nicht um. Veraltete oder fehlende Zähler (kein Push bzw. älter als 3 × VO-Repeat) lassen den Kanal auf dem Leistungsmittel. Dasselbe gilt für gemeinsame Zähler mit `subtract_consumer_ids` und für zu grobe Zähler: Zeigen beide Zählerstände einer Viertelstunde höchstens eine Nachkommastelle (z. B. ein PV-Zähler in ganzen kWh), bleibt der Kanal auf dem Leistungsmittel. Sonst bekäme eine Viertelstunde den ganzen Zählerschritt (1 kWh = 4 kW) und die übrigen 0. Das Log nennt solche Kanäle unter `coarse_counters`, der Daemon warnt einmal je Kanal, und **EHAL-Com** zeigt die Warnung *Zählerstände zu grob — bitte handeln* mit der Abhilfe (Loxone: `<v.3>` statt `<v>` im Virtual-Output-Befehl). Ebenso bleibt ein Kanal auf dem Leistungsmittel, wenn sein Zählerstand in einer Viertelstunde um mehr springt, als 250 kW erlauben (z. B. nach einer geänderten Skalierung in Loxone, 923 → 9233 kWh). Das Log warnt dann mit altem und neuem Zählerstand und nennt den Kanal unter `implausible_counters`. Schließlich prüft der Sampler PV-, Netz- und Verbraucherzähler gegen den Leistungsmittelwert derselben Viertelstunde: Weichen beide um mehr als 0,5 kW und um mehr als die Hälfte des größeren Werts ab, zählt der Zähler etwas anderes (z. B. den Gesamtertrag eines Hybrid-Wechselrichters mit Batterieentladung statt des PV-Ertrags). Der Kanal bleibt dann auf dem Leistungsmittel. Einen Bezugszähler ohne Einspeisezähler vergleicht er mit dem Mittel der Netzbezugs-Proben, nicht mit dem Netto-Mittel. Für das Netz der Viertelstunde nimmt er einen solchen Zähler nur, wenn die Proben im Mittel höchstens 0,05 kW Einspeisung zeigen (`grid_export_kw`); sonst fehlte die Einspeisung, und das Netz bleibt auf dem Leistungsmittel. Den Bezug für das leistungsabhängige Netzentgelt liefert der Zähler trotzdem. Auch die schnell schwankende Netzleistung (Kochfeld, Wasserkocher, Batterieregelung um 0 kW) bleibt mit Proben alle 30 s nah am Zähler: In vier Wochen Messdaten einer Anlage lagen Netzzähler und Leistungsmittel je Viertelstunde höchstens 0,29 kW auseinander. Das Log nennt den Kanal mit beiden Werten unter `mismatched_counters`, und **EHAL-Com** zeigt die Warnung *Zähler passt nicht zur Leistung — bitte prüfen*. Die Prüfung entfällt, und der Zähler gilt, wenn die Viertelstunde weniger als 10 Proben hat oder ein Abschnitt von mehr als 90 s ohne Probe bleibt, auch am Anfang oder Ende der Viertelstunde (`max_sample_gap_sec`, z. B. nach einem Neustart). Ein solcher Mittelwert kennt die Leistung in der Lücke nicht: Startet die Wärmepumpe während eines Neustarts, zeigt nur der Zähler ihren Verbrauch.
- **HA-Energiezähler (optional):** Zusätzliche Entities `sens_pv_energy` / `sens_grid_energy_import` / `sens_grid_energy_export` in `plant.ehal_bindings` (`device_class=energy`, bevorzugt `state_class=total_increasing`). Für PV und Netz gilt derselbe Vertrag ΔE / 0,25 h, einschließlich der Prüfung von PV- und Netzzähler gegen den Leistungsmittelwert; Batterie und Flex bleiben auf dem Leistungsmittel.
- **Netzbezug für das leistungsabhängige Netzentgelt:** Die Monatsspitze braucht den Bezug je Viertelstunde ohne Einspeisung. `closed_interval` trägt ihn als `grid_import_kw`. Ist ein Bezugszähler (`sens_grid_energy_import`) gebunden, merkt sich der Sampler bei jeder Probe und beim Abschluss der Viertelstunde dessen Stand mit dem Zeitpunkt, zu dem der Wert in der Inbox ankam. Den Stand genau zu Beginn und Ende der Viertelstunde rechnet er linear zwischen den Werten davor und danach (`grid_import_source`: `counter`, Fenster in `grid_import_start` / `grid_import_end`, größte Lücke um eine Grenze in `grid_import_gap_sec`). So zählt der Bezug genau ab der Grenze, auch wenn der Zähler nur alle paar Minuten einen neuen Stand meldet. Liegen die Stände um eine Grenze mehr als 5 Minuten auseinander oder fehlt einer (Neustart, Ausfall), beginnt oder endet das Fenster beim nächsten Stand innerhalb der Viertelstunde. Es muss dann mindestens 5 Minuten lang sein. Ohne Zähler, bei kürzerem Fenster, bei einem Zähler, der zurückspringt, zu grob zählt oder springt, und bei einem Netzzähler, der nicht zur Netzleistung passt (`mismatched_counters`), gilt der Mittelwert der positiven Netzproben (`mean`).
- **Herbst-Zeitumstellung:** Die Stunde 02:00–03:00 gibt es in dieser Nacht zweimal. Log-Zeilen, Proben und `closed_interval` tragen deshalb zusätzlich den Zeitpunkt in UTC (`written_at_utc`, `ts_utc`, `interval_start_utc`). Chart 1, Verbrauch & Kosten, Soll/Ist und das Ersparnis-Buch führen beide Durchläufe als eigene Viertelstunden. Log-Zeilen aus Versionen vor 2.8 haben diesen Zeitpunkt nicht; in der doppelten Stunde bleiben ihre Viertelstunden leer.
- **Zeitzone des Rechners:** Die Uhrzeiten im Log (`written_at`, `interval_start`) sind Uhrzeiten des Rechners, auf dem Earnie läuft. Die Charts ordnen jede Log-Zeile über ihren UTC-Zeitpunkt der Viertelstunde in der Zeitzone des Standorts (`timezone_name`) zu, auch wenn der Rechner in einer anderen Zeitzone läuft (z. B. ein Container mit `TZ=UTC`). Log-Zeilen ohne UTC-Zeitpunkt liest Earnie in der Zeitzone des Rechners, der sie anzeigt; zeigt ein anderer Rechner das Log an als der, der es geschrieben hat, und laufen beide in verschiedenen Zeitzonen, verschieben sich diese Zeilen um den Unterschied.
- **Zähler im Ersparnis-Buch:** Stammt PV oder Netz einer Viertelstunde aus einem Zähler, rechnet das Ersparnis-Buch die Hauslast aus der Bilanz PV + Netz + Batterie. So haben beide Seiten des Vergleichs denselben Verbrauch.
- **Batterie:** Die Aufteilung in Laden und Einspeisung ergibt sich aus der gemessenen Batterieleistung (`Ist Batterie-Leistung (kW)`), nicht aus `battery_plan_kw`. Widerspricht das Ist-Vorzeichen dem SoC-Schritt zum nächsten Log-Slot und fehlt ein brauchbares Slot-Mittel, leitet Earnie die Batterieleistung für die Balken aus dem SoC-Delta ab.

**PV im grauen Bereich:** Eine Prognose-Linie läuft über alle Zonen. Sie zeigt den Forecast.Solar-Wert **vor** dem Live-Overlay (Feld `forecast_pv_kw` im Log). Die PV-Balken (Rauf-Seite der Energiebilanz) nutzen im Log dagegen den **Ist**-Wert (`PV-Ist (kW)` aus `consumption_snapshot.pv_kw`).

### Flexible Verbraucher

**Farben:** Flexible Verbraucher erscheinen als gestapelte Runter-Segmente. Ihre Farbe stammt aus der festen **8er-Palette** in `ui/chart_colors.py` (`CONSUMER_PALETTE`, Farbton **260→40**, S≈90, L≈50). Jeder Verbraucher bekommt automatisch eine Farbe der Palette (**`chart_color_index`** 0–7): Pool, Poolfilter, E-Auto und Wärmepumpe feste Vorzugsfarben, die übrigen die nächste freie Farbe (`house_config/planning_flex_bridge.py`). Die Auflösung läuft zentral über `consumer_chart_color()`, sodass Chart 1 und Sankey dieselben Vollfarben zeigen.

**Generic `earnie_role: known` und `manual`:** Die Optimierung zählt diese Verbraucher zum Grundlast-Overlay. Chart 1 zieht ihre geplanten Slot-Leistungen trotzdem **sichtbar** aus `Verbrauch-Prognose` heraus und zeigt sie als eigene Runter-Segmente (`house_config/known_chart_display.py`). `manual` bleibt für die Empfehlungs-UI relevant. SE und Live rechnen den Default-Schedule mit, unter der Annahme, dass der Start wie empfohlen erfolgt.

**Zonenabhängige Sättigung (nur Flex-Balken in Chart 1):** Im grauen Bereich (Vergangenheit) erscheinen die Palettenfarben voll gesättigt. Im neutralen Bereich (laufender Plan) und im grünen Bereich (Preis-Prognose) sind sie gemeinsam gedämpft (`CONSUMER_CHART_SATURATION_MUTED`, derzeit 0,8). Die Zuordnung Slot → Zone erfolgt über `chart_zone_kind_for_slot_start()` / `UiChartZones`. Die Legende bleibt in Vollfarbe (`visible='legendonly'`), der Sankey ebenfalls in voller Sättigung.

**Legende (Monitor, Chart 1 und 2):** Die Plotly-Legende (`showlegend`) ist ausgeschaltet. Stattdessen steht unter dem Chart auf allen Bildschirmgrößen ein ausklappbares HTML-`<details>` mit Farbfeldern (`ui/chart_legend_mobile.py`, `margin.b` = 0). Im Chart bleibt so kein leerer Legendenstreifen.

### Rechte Y-Achse (0–100, skaliert)

| Spur | Darstellung | Bedeutung |
|------|-------------|-----------|
| SoC (optimiert) | Grüne Linie (`_HSL_SOC` in `ui/chart_colors.py`). Bei ≥2 SoC-Trägern (Haus-ESS, physische Powerstation, virtuelle Powerstation) eine Linie pro Entität (`SoC · {Bezeichnung}`, Farbvarianten um `_HSL_SOC`). Die **Linienstärke** skaliert mit der Speicherkapazität (≤5 kWh: 1 px, ≤10 kWh: 1,5 px, ≤15 kWh: 2 px, darüber 2,5 px). Virtuelle Powerstations erscheinen zusätzlich als **gestrichelte** Linien (Dash-Zyklus, nie durchgezogen), damit sich überlappende Reserven unterscheiden lassen. | Simulierter Batterie- bzw. Reserve-SOC: Haus-ESS live/MILP; physische `standby_backup`-PS live plus Forecast aus dem Standby-Plan (Inseln/Laden); virtuelle PS = `stored_kwh` / Kapazität, Forecast aus der Attribution des Haus-Batterieplans. Mit mehreren Hausbatterien simuliert Earnie jede Batterie einzeln; der gemeinsame SoC der Anlage ist energiegewichtet, im Verlauf aus den SoC-Werten aller Hausbatterien im Log (fehlt einer, bleibt dort eine Lücke) |
| ESS-Mode-Underlay | Dickere, halbtransparente Linie hinter dem SoC | Cyan = Entladesperre / Hold bzw. Zwangsleistung unter 5 % von `max_power_kw`; Blau = Zwangsladen ≥ 5 %; Magenta = Zwangsentladen ≥ 5 %; Automatik ohne Underlay. Hält der Wechselrichter die Batterie an seinem eigenen Min-SoC, sendet Earnie Automatik statt Entladesperre; Verlauf und Plan zeigen dort deshalb kein Underlay. Das Underlay erscheint nur am Primär-SoC. |
| Reserve-Boden (SoC-Min angehoben) | Gelb-orange, schmaler und kräftiger als das ESS-Mode-Underlay, darüber am Primär-SoC | Slots, in denen der Plan den minimalen SoC der Hausbatterie für eine virtuelle Powerstation-Reserve über den eingestellten Minimal-SoC hebt (dort lohnt sich die Reserve, siehe Powerstation). Beim Zwangsladen erscheint das Band nicht: Dort wird die Batterie gefüllt, nicht gehalten. Der geplante SoC sinkt durch Entladen nicht unter diesen Boden und nicht unter den Min-SoC, den der Wechselrichter hält. Nur im Plan, nicht im Verlauf. |
| SoC BL Ziel | Dieselbe Farbe, gepunktet, eine durchgehende Linie | Speicherstand der Vergleichsbatterie aus dem Ersparnis-Buch: links von **Jetzt** der gebuchte Verlauf des laufenden SA-Tages, rechts davon der Plan, der an derselben Stelle weiterläuft. Die Linie springt deshalb weder bei **Jetzt** noch beim SA-Tageswechsel. Ohne Ersparnis-Buch (erster Start, nicht lesbar) gibt es keine Linie, ein Hinweis unter dem Chart sagt das. Im Szenario-Explorer gibt es kein Buch: Dort beginnt die Linie bei **Jetzt** am Log-SOC. |
| Preis (rot) | Strompreis skaliert | Hover: Cent/kWh |
| Einspeisepreis (orange, gestrichelt) | Einspeisevergütung skaliert | Hover: Cent/kWh |

**Verbraucher mit Tagesziel 0:** Verbraucher mit Tagesziel 0 (`daily_target_kwh` im Hausprofil) und Energie im Flex-Profil plant der Optimierer nicht. **SoC BL Ziel** enthält ihre Profil-Energie trotzdem, damit die Linie die Konkurrenz um den Speicher zeigt. In die BL-Ziel-Kosten und den BL-Ziel-Verbrauch in Chart 2 geht diese Energie nicht ein. So vergleicht **Erwartet** gleiche Energie mit gleicher Energie.

**SoC-Plausibilität (Live-Monitor):** Der Abstand zwischen **SoC BL Ziel** und **SoC** entsteht durch Lastverschiebung (Flex oder E-Auto zeitlich anders platziert) und/oder durch die Batteriestrategie (Netzladen, Entladen, Halten).

### Hintergrundzonen und Marker

Die Hintergrundzonen (Details im **?** der Chart-1-Überschrift):

- **Grau:** Vergangenheit (Log).
- **Neutral:** Plan ab Jetzt, solange die Preise veröffentlicht sind.
- **Grün:** extrapolierte Preise bis zum Fensterrand.

Vertikale Marker zeigen **SA₀**, **SA₁** und **SA₂** sowie **Jetzt**, sobald die aktuelle Zeit im sichtbaren Fenster liegt.

### Soll/Ist-Icons

Soll/Ist-Icons erscheinen im grauen Log-Bereich, und zwar nur für Slots mit echtem Produktiv-Eintrag (`slot_quality == present`):

| Symbol | Kategorie | Farbe | Bedeutung |
|--------|-----------|-------|-----------|
| ▲ | Hinweis | grün | Unkritische Abweichung (z. B. Wärmepumpe: Freigabe ohne Anlauf) |
| ◆ | Warnung | gelb | Erwartete Abweichung (z. B. Pool im Sollband, Zwangs-Laden lädt 60–80 % der Zielenergie, Wärmepumpe ohne Freigabe angesprungen) |
| ⬡ | Fehler | rot | Anweisung von Earnie nicht befolgt |

Die Marker liegen oberhalb der Chart-Fläche; beim **Hover** erscheinen Kategorie-Label und Regeltext. Pro Slot sind mehrere Icons möglich (verschiedene Scopes, z. B. Batterie und E-Auto).

Beim Zwangs-Laden vergleicht Earnie die im Slot tatsächlich geladene Energie (mittlere Ladeleistung × Slotdauer) mit der Zielenergie (Soll-Leistung × Slotdauer). Ab 80 % gilt der Slot als erfüllt. Zwischen 60 % und 80 % erscheint eine gelbe Warnung, darunter ein roter Fehler. Beide Marker erscheinen nur, wenn im Slot zusätzlich mehr als 0,1 kWh fehlen. Kleine Zwangsladungen lösen deshalb keinen Marker aus, auch wenn der Anteil niedrig ist. Der Tooltip nennt den erreichten Anteil sowie Soll und Ist in kWh. Die Schwellen stehen je Regel als `params.max_ratio` (Anteil) und `params.min_shortfall_kwh` (Mindest-Fehlmenge) in den beiden Zwangs-Laden-Regeln. Fehlt für den Slot der gemessene Mittelwert, bewertet Earnie die Zwangsladung nicht, weil ein Momentanwert keine Energie ergibt.

Die Wärmepumpe („Freigabe, aber nicht angesprungen“) bewertet Earnie genauso: Der grüne Hinweis erscheint, wenn die Wärmepumpe im Slot weniger als 50 % der geplanten Energie aufgenommen hat **und** mehr als 0,1 kWh fehlen. Läuft sie nur etwas schwächer als geplant, erscheint kein Hinweis. Beide Schwellen stehen getrennt von den Zwangs-Laden-Regeln als `params.max_ratio` und `params.min_shortfall_kwh` in der Wärmepumpen-Regel. Auch hier gibt es ohne gemessenen Slot-Mittelwert kein Urteil.

Umgekehrt erscheint eine gelbe Warnung „Wärmepumpe: ohne Freigabe angesprungen“, wenn Earnie für den Slot keine Freigabe geplant hat, die Wärmepumpe aber mehr als 0,1 kWh aufgenommen hat (im Mittel mehr als 0,4 kW). Kurze Anläufe und Standby bleiben darunter. Die Schwelle steht als `params.min_energy_kwh` in der Regel. Ohne gemessenen Slot-Mittelwert gibt es auch hier kein Urteil. Läuft deine Wärmepumpe auch für Warmwasser und misst der Leistungswert das mit, kann die Warnung bei Warmwasserbereitung erscheinen; dann schaltest du die Regel ab oder erhöhst die Schwelle.

**Regelwerk:** `config/deviation_rules.json` (Schema: `deviation_rules.schema.json`). Pflegehinweis: [Spec Soll-Ist §5.3](../dev/done/soll-ist-abweichung.md) (Entwickler-Doku).

**Regel abschalten:** Eine Regel, die du nicht brauchst, schaltest du mit `"enabled": false` ab und lässt sie in der Datei stehen. Earnie wertet sie dann nicht aus. Löschst du die Regel `battery_forced_charge_target_missed` dagegen, setzt die Konfig-Migration sie wieder ein und meldet den Schritt bis dahin als offen.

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

**Abgeschlossene Tage und laufender Tag.** Das Buch rechnet jeden Tag nach, wenn er abgeschlossen ist: Erst dann steht fest, wie viel Energie jedes Gerät an diesem Tag bekommen hat, und erst dann lässt sich diese Energie in die gewohnte Zeit legen. Für den laufenden Tag zählt bis dahin nur die Batterie; verschobene Geräte, E-Auto und Heizstab kommen beim Tagesabschluss dazu. Links von **Jetzt** kann sich die Vergleichslinie eines Tages deshalb mit seinem Abschluss noch ändern.

**SoC am Ende.** Plan und BL Ziel starten bei **Jetzt** von verschiedenen Speicherständen. Der Abstand der Linien enthält deshalb auch den Wert der Energie, die der Plan zu Beginn mehr oder weniger im Speicher hat. Das Label „SoC am Ende“ nennt, wie sich der Wert dieses Speicherabstands bis zum Fensterende ändert, mit derselben Formel wie die SoC-Korrektur des Buchs. Es steckt wie diese in keinem Abstand: Erst „Erwartet“ und „SoC am Ende“ zusammen zeigen, was der Plan gegenüber BL Ziel bringt.

**Verankerung.** Ein Umschalter über dem Chart wählt, wie die Vergleichslinie liegt; die Wahl bleibt für die Sitzung erhalten.

- **Gemeinsamer Start** (Standard): Beide Linien beginnen bei 0 €. Der Abstand bei Jetzt ist das **bisher** Gesparte, am Fensterende das **Gesamte**.
- **Ist bei Jetzt**: Die Vergleichslinie ist so verschoben, dass sich beide Linien bei Jetzt treffen. Der Abstand am Fensterende ist das **erwartete**; das **bisher** Gesparte steht als Label bei Jetzt.

Die Fläche zwischen den Linien ist **grün**, wo die Linie mit Earnie oben liegt, und **rot**, wo sie unten liegt. Bei „Gemeinsamer Start“ heißt grün: seit Fensterstart gespart. Bei „Ist bei Jetzt“ heißt grün links von Jetzt: bis dahin mehr gespart als bis Jetzt; ein Tag, der gleichmäßig spart, ist dort also rot. Die Labels nennen die Beträge. Liegt das Fenster ganz in der Vergangenheit (Blättern), steht der Anker an seinem Ende; liegt es ganz in der Zukunft (Smartphone, zweiter Tag), gibt es keinen Umschalter und das Label heißt **Plan**.

**Labels.** **Bisher** steht bei Jetzt, **Erwartet** bzw. **Gesamt** am Fensterende. Die **SoC-Korrektur** des laufenden Tags (Speicherstand gegenüber der Vergleichsbatterie, bewertet zum mittleren Bezugspreis) steckt in keinem Abstand und steht als eigenes Label bei Jetzt. Abgeschlossene Tage im Fenster zeigen oben ihr **Ergebnis** aus dem Buch; Tage mit weniger als 80 % gebuchten Slots sind als „unvollständig“ markiert. Beträge stehen ohne Vorzeichen, die Bedeutung als Wort dabei: „gespart“ oder „mehr ausgegeben“, bei der SoC-Korrektur „gutgeschrieben“ oder „abgezogen“. Das Dezimalzeichen folgt der Sprache des Browsers: Steht in den Spracheinstellungen Englisch vor Deutsch, zeigt Earnie einen Punkt (`2.18 €`), sonst ein Komma (`2,18 €`). Das gilt auch für kWh, kW und Prozent, für Tabellen und für die Achsen der Charts. Nur Eingabefelder zeigen weiter einen Punkt.

**Orange Slots** hat das Buch nicht gezählt (fehlende Messwerte, Buch nicht gelaufen, fehlende Log-Daten). Sie zählen auf beiden Seiten null. Die gerade laufende Viertelstunde erscheint erst, wenn sie gebucht ist. Läuft das Buch nicht oder ist es nicht lesbar, steht unter dem Chart ein kurzer Hinweis.

**Verbrauchskontrolle.** Das kleine Panel darunter prüft nur, ob beide Seiten mit demselben Verbrauch gerechnet wurden; es ist kein zweites Ergebnis. Es zeigt Vergleich minus optimiert in kWh, **null am Horizontende** (auch wenn das sichtbare Fenster früher endet). Der Wert bei Jetzt ist der Energieunterschied des Plans über den restlichen Horizont. Rechts von Jetzt zeigt die Linie auch zeitlich verschobene Verbraucher: Sie verlässt null, solange eine Seite früher verbraucht, und kehrt zurück, wenn die andere aufholt. Links von Jetzt ist sie flach: Beide Seiten haben je Tag dieselbe Energie, das Buch verschiebt Geräte nur innerhalb eines Tages. Unterscheidet sich die Energie bei Jetzt um mindestens 0,5 kWh und mindestens 2 % des geplanten Verbrauchs, nennt ein Hinweis unter dem Chart den Unterschied: „Erwartet“ enthält dann auch den Preis dieser Energie.

### Kachel „Mit Earnie gespart“

Über Chart 2 zeigt der Monitor das Ergebnis aller abgeschlossenen SA-Tage seit Beginn der Zählung, mit Datum und Anzahl der Tage. War Earnie insgesamt teurer, heißt die Kachel „Mit Earnie mehr ausgegeben“. Verglichen wird mit einer Anlage ohne Earnie: gleiche PV, gleiche Preise und je Gerät der gleiche Tagesverbrauch, aber zur gewohnten Zeit: Geräte so, wie das Hausprofil sie beschreibt (eingestellte Startzeit, Wärmemodell), der Poolfilter in seinem eigenen Fenster, das E-Auto ab dem Einstecken mit voller Leistung, ein Heizstab neben Gas, Öl oder Pellets aus und seine Wärme aus dem Brennstoff; eine Hausbatterie im Herstellermodus (Eigenverbrauch). Mehrere Hausbatterien zählen im Vergleich als eine gemeinsame Batterie (Kapazität und Leistung zusammengezählt). Die Vergleichsbatterie hat in jeder Viertelstunde dieselben Grenzen wie die echte Batterie im Plan dieses Laufs: die aktuellen Lade- und Entladegrenzen des Wechselrichters. Sperrt der Wechselrichter das Entladen, entlädt also auch die Vergleichsbatterie nicht. Eine virtuelle Reserve hält sie nie, denn die gibt es nur mit Earnie.

**Heute bisher (vorläufig)** nennt den laufenden Tag mit denselben Zahlen wie **Bisher** und **SoC** in Chart 2, beide stammen aus demselben Stand. Vorläufig heißt: Bis zum Tagesabschluss zählt nur die Batterie, verschobene Geräte, E-Auto und Heizstab kommen dann dazu. Der Tag geht erst mit seinem Abschluss in die Summe ein. Die Zeile fehlt, solange der Tag keine gebuchte Viertelstunde hat oder Chart 2 noch keine Daten zeigt, und sobald der Tag zu Ende ist.

Der **?**-Hilfetext nennt den Vergleich, seine Grenzen und die Anzahl der unvollständigen Tage ([Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#monitor)). Er nennt auch die Geräte **ohne eigenen Zähler**: Ihr Verschieben ist nicht bewertet, sie zählen im Vergleich zur gemessenen Zeit. Auf Home Assistant zählt ein Gerät nur mit zugeordneter Leistung (`sens_power_act`, beim E-Auto die Ladeleistung der Wallbox) oder, bei Geräten ohne Leistungsvorgabe, mit Laufstatus (`sens_consumer_active`). Auf OpenEMS liest Earnie keine Leistung je Gerät; dort zählt nur die Batterie.

**Ohne Hausbatterie** läuft das Buch auch: Die Vergleichsanlage hat dann ebenfalls keine Batterie, und eine SoC-Korrektur gibt es nicht.

**Neue Zählung nach einem Update.** Ändert sich die Rechnung des Buchs, beginnt eine neue Zählung; die frühere Summe ist darin nicht enthalten. In der ersten Woche sagt das eine Zeile unter der Kachel. Wer die neue Zählung rückwirkend aus dem Verlauf füllen will, baut das Buch neu auf (Earnie vorher stoppen): `python -m scripts.build_savings_ledger --since <JJJJ-MM-TT> --rebuild`.

Die Kachel und ihre Zeile **Heute bisher** bleiben beim Blättern in frühere Tage gleich. Fehlt ein Ergebnis, steht dort kein Betrag, sondern der Grund: Das Buch läuft noch nicht, es gibt noch keinen abgeschlossenen Tag oder keine gebuchte Viertelstunde. Ein unlesbares Buch erscheint als Warnung.

## Energiefluss (Live-Sankey)

<a id="energiefluss-live-sankey"></a>

Der Sankey aktualisiert sich etwa alle 10 Sekunden (`STATUS`-Fragment). Die Flex-Knoten nutzen dieselbe **`chart_color_index`**-Palette wie Chart 1 (`consumer_chart_color`). Liegt ein Optimierungslauf vor, kommt das Produktiv-Overlay (Soll vs. Ist an Batterie und Flex) aus `runtime/optimizer_run_state.json`. Hat der Lauf Modus, Zielleistung oder Ziel-SoC der Batterie nicht gemeldet, steht an ihrer Stelle „—“, nicht 0 oder „Normal“.

| Teil | Quelle im Code | Backends heute |
|------|----------------|----------------|
| PV / Netz / Batterie / Hausleistung | `ehal_live.read_live_power_kw()` → aktiver Adapter | **Loxone, Home Assistant, OpenEMS** |
| Flex-Leistungen (Verbraucherknoten, Grundlast-Aufteilung) | `live_consumption.fetch_live_flex_kw_for_ui` → `ehal_live.resolve_flexible_consumers_live_power` (Implementierung in `integrations/loxone_live_power.py`, liest aus der Push-Inbox) | **Loxone, Home Assistant** (Push von `sens_power_act`, beim E-Auto `sens_evcs_active_power`); nicht OpenEMS |
| EV-SoC in der Knotenbeschriftung beim Laden | `fetch_loxone_actual_soc_percent` → Push-Eingang (`sens_evcs_soc_act`) | **Loxone, Home Assistant** (Push); nicht OpenEMS |

Lädt ein E-Auto, zeigt der Flex-Knoten den aktuellen SoC in der Beschriftung, sofern das Smarthome `sens_evcs_soc_act` des E-Autos an Earnie pusht (Loxone über Virtual Output, Home Assistant über das Paket aus EHAL-Com).

**Höhe nach Gesamtleistung:** Die Höhe des Sankey zeigt, wie viel Leistung gerade fließt. Die Gesamtleistung ist die Summe der Quellen (PV + Netzbezug + Batterie-Entladung). Earnie setzt sie ins Verhältnis zur höchsten Gesamtleistung im Produktiv-Log der letzten 7 Tage: Fließt so viel wie in dieser Spitze oder mehr, hat der Sankey die volle Höhe aus dem Seitenverhältnis (siehe [Seitenverhältnis der Charts](#seitenverhältnis-der-charts)); bei der halben Spitze ist er halb so hoch. Der Inhalt darunter rückt entsprechend nach oben, es bleibt kein leerer Bereich. Die Höhe ändert sich in Schritten von 5 %, damit das Bild bei kleinen Schwankungen ruhig bleibt und die Seite nur selten springt, und wird nie kleiner, als die Beschriftungen der Verbraucher Platz brauchen. Auf dem Smartphone gilt dasselbe für die feste Höhe des Diagramms. Unter dem Sankey steht die Gesamtleistung und die Spitze, an der sie gemessen wird. Den Wert der Spitze liest Earnie alle 10 Minuten neu. Enthält das Produktiv-Log der letzten 7 Tage keine Leistungswerte, bleibt die Höhe fest, und die Zeile unter dem Sankey sagt das.

Sind PV, Netz, Batterie und Haus alle exakt 0 kW, zeichnet Earnie keinen Sankey, sondern eine gelbe Warnung. Bei Loxone ist die häufigste Ursache ein zu seltener Push: Bleibt ein Leistungswert länger als 3 × Wiederholintervall aus (Standard 10 s, also 30 s), nimmt Earnie 0 an (Status „0 angenommen (verstummt)“, siehe [Push-Takt](../referenz/loxone-signals.md#push-cadence-sb-neutral) (auf Englisch)). Den Status je Signal zeigt **EHAL-Com → Live-Lesen**.

## Footer

| Element | Inhalt |
|---------|--------|
| **Datenbasis** | Expander: eingeklappt der Pfad zum Produktiv-Log; ausgeklappt Runtime, Merge-Pfad und Flex-Soll |
| **Optimierungs-Takt** | Viertelstunden; letzter Lauf von main.py bzw. App |
| **Nächster main.py-Takt** | Countdown und **?** (Erklärung zur Synchronisation) |
| **Quellenzeile** | Nachweis für Wetterdaten (Open-Meteo.com, CC BY 4.0) und Strommarktdaten; auf allen Seiten, die solche Daten zeigen ([Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen)) |

## Analyse Verbrauch & Kosten (Betrieb)

**Kontostand mit und ohne Earnie** (oben): dieselbe Kontoansicht wie [Chart 2](#chart-2-kontostand-mit-und-ohne-earnie), für das gewählte 7- oder 28-Tage-Fenster und ganz aus dem Ersparnis-Buch (abgeschlossene Tage aus der Slot-Datei, der laufende Tag aus dem Buch-Zustand). Das Fenster liegt in der Vergangenheit, der Anker steht deshalb am Fensterende: **Gemeinsamer Start** (Standard) lässt beide Linien bei 0 € beginnen, der Abstand am Fensterende ist die Ersparnis des Zeitraums (Label **Zeitraum**); bei **Ist bei Jetzt** enden beide Linien dort. Der Umschalter ist unabhängig von dem im Monitor. Die y-Achse beginnt bei 0 € am Fensterstart, ihre Werte ändern sich also beim Blättern. Statt der Verbrauchskontrolle (links von Jetzt immer flach) zeigt das Panel darunter die **Ersparnis seit Fensterstart** auf eigener Skala, grün oder rot gefüllt; bei mehreren Wochen wäre der Abstand im oberen Panel sonst kaum zu sehen. Statt eines Ergebnis-Labels je Tag sind nur **unvollständige** Tage markiert; die SoC-Korrekturen der Tage, die ganz im Zeitraum liegen, nennt eine Zeile unter dem Chart. Orange Bereiche hat das Buch nicht gezählt (z. B. vor seinem Start).

Die übrige Auswertung nutzt dieselbe Slot-Zuordnung wie Chart 1 (`allocate_slot_flows`, siehe [Rauf/Runter-Algorithmus](#raufrunter-algorithmus-wasserfall)).

- **Verteilung:** Die Zuordnung wird anteilig (pro rata) auf Grundlast und gemessene Flex-Verbraucher verteilt. Manuelle Geräte mit eigener Leistungsmessung erscheinen einzeln; ohne eigene Messung steckt ihr Verbrauch in der Grundlast, auch wenn ein Start geplant war.
- **Kosten am Verbrauchsort:** Kosten entstehen nur für den **Netzanteil** (Netzanteil × Importpreis); PV und Batterie-Entladung zählen mit 0 €.
- **Quelle und Zeitraum:** Grundlage ist das Produktiv-Log. Die Charts zeigen rollierende **7-** bzw. **28-Tage**-Fenster (mit Navigation: **←** / **→** blättern, **Gehe zu** springt zu einem Datum, und zwar in das Fenster, das den größten Teil dieses Tages enthält). Kommen neue Daten hinzu, bleibt die Ansicht beim neuesten Fenster bzw. gleich viele Fenster davor. Die Kennzahlen umfassen zusätzlich die letzten **365 Tage** vorhandener Log-Daten. Viertelstunden im Log ohne jeden Ist-Messwert lässt die Auswertung weg, denn ihre Prognose- und Planwerte sind kein Ist-Verbrauch; eine Warnung auf der Seite nennt ihre Anzahl.
- **Verbrauch vs. Preis & PV:** Gestapelte Verbrauchsbalken je Verbraucher, darunter (negativ) die **Einspeisung** aus PV und Batterie. Dazu kommen die PV-Erzeugung als Fläche und der Importpreis als Stufenlinie. Balken und PV-Fläche teilen sich eine Achse in kWh je Viertelstunde und sind direkt vergleichbar. Die Farben entsprechen Chart 1 im Monitor.
- **Batterie-Energieflüsse:** Gestapelte Lade- und Entladebalken, inklusive **Standby** aus dem Hauskonfigurator (`standby_power_kw` × Fensterstunden).
- **Caption zur Batterie:** Grundlage sind die gemessenen Lade- und Entladeenergien der Batterie, nicht die Balken. Die Balken zeigen nur Entladung, die eine Last oder Einspeisung aufnimmt.
  - **SoC-Korrektur:** Die Caption nennt den SoC am Anfang und am Ende des Fensters und rechnet die Änderung des Speicherinhalts (`ΔE = ΔSoC × Kapazität`) heraus. Steigt der SoC, zählt `ΔE / η` der Ladung nicht als Roundtrip. Fällt er, zählt `|ΔE| · η` der Entladung nicht als Roundtrip, weil diese Energie aus dem Bestand kam. Fehlt der SoC im ersten oder letzten Slot des Fensters oder fehlt die Batteriekapazität im Hauskonfigurator, rechnet Earnie ohne SoC-Korrektur, und die Caption nennt den Grund.
  - **Wirkungsgrad:** `η = √(E_Entladen / E_Laden)` aus den korrigierten Energien, als Empfehlung für den Hauskonfigurator; der Nominalwert bleibt genannt.
  - **Standby:** Die Caption vergleicht den Standby laut Hauskonfigurator (A) mit dem Rest nach Roundtrip mit nominalem η (B) und empfiehlt `Standby-Leistung ≈ B / Fensterstunden` in kW (Nominalwert genannt). Bei einer relativen Abweichung über 20 % erscheint ein Hinweis.
  - **Mehrere Hausbatterien:** Die Caption nennt nur die gemessenen Summen und den Standby aller Batterien. Eine Empfehlung für Wirkungsgrad und Standby gibt es dann nicht, weil die Messung für alle Batterien zusammen gilt und die Werte je Batterie eingetragen werden.
  - **Selbstentladung:** Eine zweite Caption zeigt den Lernwert der Selbstentladung (`idle_drain_kw`): Median, Anzahl und Spanne der Messungen sowie die letzten fünf Einzelwerte, daneben den eingetragenen Wert. Gezählt werden nur Messungen, bei denen die SoC-Anzeige über dem Min-SoC liegt (höherer Wert aus konfiguriertem Min-SoC und dem Geräte-Min-SoC, den Earnie schreibt). Ältere Messungen ohne diese Prüfung stehen als „nicht gezählt“ dabei. Ab drei Messungen gibt es einen Median.
  - **PV-Messung prüfen:** Fehlt in den Balken mehr als 0,1 kWh und mehr als 5 % der gemessenen Entladung, weil PV und Netz die Last laut Messung schon decken, erscheint ein Hinweis. Typische Ursache: Der PV-Wert ist die Eingangsleistung eines Hybrid-Wechselrichters und enthält die Batterieentladung. Abhilfe: die Summe der PV-String-Leistungen an `sens_inv_power_pv` senden.
- **Wärmeinhalt:** Darunter folgt ein Chart mit Sim `Q_sim` und Ist `Q_meas` aus `thermal_observability`. Dazu kommt ein Fächer der letzten 12 stündlichen Q-Prognosen (`horizon_q_sim_kwh`, gemeinsamer Horizont ≤ 24 h) für Wärmespeicher und Pools. Lässt sich `optimization_history.jsonl` nicht lesen, zeigt die Seite an dieser Stelle einen Fehler mit der Ursache statt eines leeren Charts.

## Szenario-Explorer

Eigene Charts und Monatsauswertung auf Basis von `runtime/backtesting_log.json`, ohne Sunset-2-Sunset-Navigation und ohne Zusammenführung mit dem Produktiv-Log. UI-Seite: **Szenario-Explorer** (`scenario_explorer`).

**Gesamtkosten und -Verbrauch, Spalte „Jahres Verbrauch“:** In allen Zeilen der gebuchte Verbrauch der jeweiligen Stundenreihe (jeder Zeitslot einmal); der Speicher-Standby steht in einer eigenen Spalte. Erklärung: [Betriebsmodi](betriebsmodi.md#gesamtkosten-und--verbrauch), [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#gesamtkosten-jahres-verbrauch-kwh).
