# Betriebsmodi und Navigation

Die Streamlit-App ordnet ihre Seiten in Abschnitte. Welche Seiten sichtbar sind, steuert die Umgebungsvariable **`EARNIE_UI_MODES`**.

```text
EARNIE_UI_MODES=sunset2sunset,scenario_explorer,live_environment
```

Ohne diese Variable stehen in der Entwicklung **Sunset-2-Sunset** (Seite **Monitor**), **Szenario-Explorer** und **Daemon Control** zur Verfügung, und mit `ui.price_forecast_page_enabled: true` in `config.json` auch **Preis-Prognose (Dev)**.

- **Gültige Keys:** `sunset2sunset`, `scenario_explorer`, `live_environment` und `price_forecast`. Die Aliase `live` und `historical` gibt es nicht.
- **Entwickler-Schalter ohne eigene Seite:** `device_detection` (Phasen-Log der Geräteerkennung), standardmäßig aus und nur für die Entwicklung gedacht.
- **Ältere Env-Konfiguration:** Enthält sie die Keys `backtesting` oder `scenario_exploration`, erscheint ein Hinweis in der Sidebar. Gültig sind nur die oben genannten Keys.

Details zum Deployment: [Betrieb](../einrichtung/betrieb.md).

| Key | Seite | Abschnitt | Produktivbetrieb |
|-----|-------|-----------|------------------|
| `sunset2sunset` | **Cockpit**, **Monitor**, **Manuelle Geräte** | Betrieb | ja (Hauptansicht; ohne Key kein Abschnitt Betrieb) |
| `scenario_explorer` | **Szenario-Explorer** | Konfiguration | optional (Entwicklung / Community Cloud) |
| `live_environment` | **Smarthome-Backend**, **EHAL-Com**, **Optimierer-Dienst**, **Analyse Verbrauch & Kosten** (Betrieb) | Daemon Control / Betrieb | ja (ohne Key kein Live- und Daemon-Anteil) |
| `price_forecast` | **Preis-Prognose (Dev)** | Betrieb | nur Entwicklung |

Beispiel Community Cloud (nur Szenario-Explorer): `EARNIE_UI_MODES=scenario_explorer`. Betrieb und Daemon Control entfallen dann.

Einige Seiten hängen nicht von `EARNIE_UI_MODES` ab:

- **Hauskonfigurator** und **Szenarienkonfigurator:** Sie werden je nach Fortschritt der Einrichtung freigeschaltet.
- **Analyse Verbrauch & Kosten:** Die Seite erscheint nur mit `live_environment` und nur im Abschnitt Betrieb. Ohne Live-Verbindung zur Smarthome-Steuerung zeigt sie einen Hinweis statt der Analyse. Die Analyse nutzt rollierende **7-/28-Tage**-Charts (keine Kalenderwochen) und eine Kennzahl über die letzten **365 Tage** vorhandener Log-Daten.

Die Sidebar enthält oben den Knopf **Earnie unterstützen** (freiwillige Unterstützung über GitHub Sponsors, siehe [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#earnie-unterstützen)), darunter **„Sichern & Übertragen“** und Setup-Hinweise. Dort liegen der Export und Import der Config-Sidecars und `uploads/` als ZIP (siehe [Speichern / Laden](../konfiguration/speichern-laden.md)) und das Support-Paket (siehe [Betrieb → Support-Paket](../einrichtung/betrieb.md#support-paket-debug-dump)).

Unten in der Sidebar liegt der Abschnitt **Info / About** mit folgenden Inhalten:

- Banner der Wahrheit und Version.
- Häkchen **Unterstützen-Knopf ausblenden** (blendet den Knopf aus, jederzeit umkehrbar).
- Kontakt über ein **GitHub-Issue** mit Art, Thema und Beschreibung; ein lokales ZIP für den Support erstellt **Sichern & Übertragen → Support-Paket**.
- Privater Ausnahmekanal `support@earnie-hems.com` für Registry-Anfragen und vertrauliche Inhalte.

### Navigationsabschnitte (nach vollständiger Einrichtung)

| Abschnitt | Seiten |
|-----------|--------|
| **Betrieb** | Cockpit, Monitor, Manuelle Geräte, Analyse Verbrauch & Kosten (bei `live_environment`), Preis-Prognose (Dev) |
| **Konfiguration** | Hauskonfigurator, Szenarienkonfigurator, Tarife (zusammen mit dem Szenarienkonfigurator), Szenario-Explorer (wenn freigeschaltet) |
| **Daemon Control** | Smarthome-Backend, EHAL-Com, Optimierer-Dienst |

**Optimierer-Dienst:** Die Seite bietet Start, Stopp und Neustart, das Dienst-Log und den Umschalter **Silent / Loud** (`silent_mode` in `runtime/local_settings.json`). Für den Umschalter ist kein Neustart von `main.py` nötig. Mit dem Backend MQTT gibt es dort zuerst die Freigabe **Sollwerte über MQTT freigeben**. Details: [Betrieb](../einrichtung/betrieb.md) · Schreibverhalten: [EHAL-Com](ehal-com.md).

Während der Ersteinrichtung (Greenfield) sind zunächst nur **Konfiguration** und **Daemon Control** sichtbar. Die Daemon-Seiten erscheinen dabei auch dann, wenn `live_environment` in der Env fehlt. Solange kein Smarthome-Backend gewählt ist, zeigt Daemon Control nur **Smarthome-Backend**. Optimierer-Dienst und EHAL-Com erscheinen erst danach.

Chart- und Panel-Details: [Charts & Panels](charts.md).

## Sunset-2-Sunset (Seite Monitor)

**Zweck:** Der Monitor ist ein einheitliches Produktiv-Cockpit ohne Grenze zwischen Live und Historie.

- **Vergangenheit:** aus dem Produktiv-Log (`optimization_history.jsonl`).
- **Gegenwart und Vorausschau:** aus dem **Produktiv-Snapshot** (`live_optimization_debug.json.gz`), den `main.py` schreibt.
- **Darstellung:** Am Desktop zeigt die Seite ein Fenster SA₀→SA₂, mobil zwei benachbarte Segmente von Sonnenaufgang zu Sonnenaufgang.

**Abwesenheitsmodus:** Ist der wirksame Live-Abwesenheitsmodus aktiv, zeigt die Seite unter dem Titel den Hinweis „Abwesenheitsmodus aktiv“, optional mit der Quelle Cockpit, Smarthome oder beide. Auslöser ist die Abwesenheit im Cockpit **oder** das Anlagen-Feld `sens_absent_mode` am aktiven Backend (Loxone-Merker, HA-Entity oder OpenEMS `component/Channel`). Konfiguration: [Flexible Verbraucher](../konfiguration/flexible-verbraucher.md#abwesenheitsmodus-live).

**Schnee-Schalter:** Unter dem Titel stehen nebeneinander je PV-Feld der Haken **❄️ <Feld> verschneit**, sofern die Temperaturprognose heute oder morgen Frost hat oder ein Feld markiert ist; sonst fehlt der Bereich. Haken setzen markiert das Feld als verschneit, Haken entfernen beendet den Schalter. Unter einem gesetzten Haken steht, seit wann das Feld markiert ist und bis wann die Planung ohne PV rechnet. Endet der Schalter von selbst, ist der Haken beim nächsten Neuladen weg, und eine Zeile nennt Uhrzeit und Grund. Ist der gespeicherte Zustand nicht lesbar, zeigt die Seite den Fehler und **Schnee-Schalter-Zustand zurücksetzen**. Regeln: [Schnee auf den Modulen](../konfiguration/batterie-pv.md#schnee-schalter).

**Leistungsabhängiges Netzentgelt:** Hat das Ist-Szenario eine **Bezugsgrenze** oder der Netzbereich im laufenden Monat ein **leistungsabhängiges Netzentgelt**, zeigt die Seite unter Chart 2 (Bereich „Earnie-Effekt“) den Abschnitt „Leistungsabhängiges Netzentgelt“:

- **Monatsspitze** (höchste gemessene Viertelstunde des Netzbezugs), **Abgerechnet** (Spitze, mindestens die Mindestleistung des Netzbereichs), **Bisher (brutto)** (Betrag des Monats mit der USt des Bezugstarifs) und **Nächstes kW** (was ein kW mehr Spitze diesen Monat kostet). Darunter stehen Messbeginn, Zeitpunkt der Spitze und fehlende Viertelstunden. Ist im Monat noch keine Viertelstunde gemessen, steht „unbekannt“ statt 0 und beim Betrag der Mindestbetrag. Earnie misst selbst; maßgeblich ist die Abrechnung des Netzbetreibers. Warum die gemessene Spitze trotz Plan über der Grenze liegen kann: [Leistungsabhängiges Netzentgelt und Bezugsgrenze](../konfiguration/preise.md#leistungsabhängiges-netzentgelt-und-bezugsgrenze).
- Mit Bezugsgrenze: Grenze, Sicherheitsmarge und bis wohin geplant wird. Liegt die Spitze schon darüber, plant Earnie bis zur Spitze.
- **Warnung**, wenn der letzte Plan die Grenze in Viertelstunden nicht halten kann: Anzahl, erste Viertelstunde und häufigste Ursache (Grundlast, Batterie oder Wechselrichter an der Leistungsgrenze, Batterie leer oder Reserve, Verbraucher muss sein Ziel erreichen, keine Ursache erkannt). Gemessene Viertelstunden über der Grenze nennt eine Zeile darunter, mit „Lastprognose“, wenn der Plan die Grenze hielt. Einzelheiten stehen im aufklappbaren Bereich „Details zur Bezugsgrenze“.
- **Hinweise:** Grenze unter der Mindestleistung des Netzbereichs (Earnie plant trotzdem mit der eingegebenen Grenze), Grenze inaktiv bis zum Beginn des leistungsabhängigen Netzentgelts, oder der letzte Zyklus hat die Grenze nicht eingeplant (Automatikbetrieb oder Fenster ohne Optimierung).
- **Beobachtungsmodus** (Bezugsgrenze mit „Im Live-Betrieb: Beobachten“): Ein Hinweis sagt, dass Earnie ohne die Grenze plant und steuert. Die Zahlen oben bleiben die gemessenen. Eine zweite Zeile vergleicht die Viertelstunden seit Beginn der Beobachtung:
  - **Spitze ohne Earnie:** höchste gemessene Viertelstunde in dieser Zeit.
  - **Spitze mit Earnie:** geschätzte Spitze derselben Viertelstunden, wenn Earnie die Grenze eingehalten hätte.
  - **Ersparnis (geschätzt):** Netzentgelt für die Spitze ohne Earnie minus Netzentgelt für die Spitze mit Earnie.
  - **Mehrkosten Energie:** was das Einhalten der Grenze im aktuellen Plan über den Planungshorizont an Strom mehr kostet, keine Monatssumme.
  - **Beginn und Lücken:** Darunter stehen der Beginn der Beobachtung und die Viertelstunden ohne Vergleich (Automatik, Modus gerade umgestellt). Sie zählen in keiner der beiden Spitzen.
  - **Genauigkeit:** Die Werte mit Earnie sind eine Schätzung aus dem gemessenen Bezug und einem Vergleichsplan mit Grenze. Ist die Lastprognose einer Viertelstunde weit daneben, ist es auch die Schätzung.
  - **Warnung und Details:** Die Warnung bezieht sich auf den Vergleichsplan, und die Zeile über der Grenze nennt die geschätzten Viertelstunden. Unter „Details zur Bezugsgrenze“ zeigt die Tabelle **Wo Earnie eingegriffen hätte** je Viertelstunde den gemessenen und den geschätzten Bezug, die Batterie ohne und mit Grenze und geänderte Verbraucher.
- Lässt sich der Abschnitt nicht berechnen, etwa weil dem Netzbereich für den Monat ein leistungsabhängiges Netzentgelt fehlt oder dem Ist-Szenario mit Bezugsgrenze die Wahl „Im Live-Betrieb“ fehlt, zeigt er den Fehler; der Rest der Seite bleibt bedienbar.

Eine **Nachrechnung** beliebiger Kalendertage bietet der Monitor nicht.

### Sonnenaufgang-Anker SA₀, SA₁, SA₂

Die Anker liegen immer auf dem **Sonnenaufgang**, nie auf dem Sonnenuntergang:

| Situation | SA₀ | SA₁ | SA₂ |
|-----------|-----|-----|-----|
| Gerade in der SA-Stunde | **jetzt** | morgen | übermorgen |
| Jede andere Stunde | letzter SA (Vergangenheit) | nächster SA | übernächster SA |

### Chart-Fenster & Navigation

**Desktop / Tablet:** Das sichtbare Fenster reicht von **SA₀ bis SA₂** (etwa 48 h). Die Pfeile ← und → verschieben es um einen Sonnenaufgang-Zyklus; in der Live-Ansicht ist → deaktiviert.

**Mobil:** Zwei umschaltbare Segmente mit je etwa 24 h:

| Index | Fenster | Standard |
|-------|---------|----------|
| 0 | SA₀ → SA₁ | ja (App-Start) |
| 1 | SA₁ → SA₂ | per „Vor →“ |

| Steuerung | Verhalten |
|-----------|-----------|
| ← Zurück | Weitere SA-Zyklen zurück, soweit `optimization_history.jsonl` reicht |
| Vor → | Desktop: Zyklus Richtung Live (in der Live-Ansicht deaktiviert). Mobil: Wechsel zwischen SA₀→SA₁ und SA₁→SA₂ bzw. Zyklus Richtung Live |
| Navigation | Kompakte Buttons **zwischen Chart 1 und Sankey** (Chart 2 folgt darunter) |

Die Beschriftung lautet z. B. „SA₀→SA₂ (Live)“ am Desktop bzw. „SA₀→SA₁ (Live)“ / „SA₁→SA₂ (Vorausschau)“ mobil, jeweils mit Datumsbereich. Vertikale Marker **SA₀**, **SA₁** und **SA₂** gliedern das Chart. Der Marker **Jetzt** erscheint, sobald die aktuelle Zeit im sichtbaren Fenster liegt.

### Datenquellen

| Bereich | Quelle |
|---------|--------|
| Vergangenheit (grau) | Produktiv-Log, 15-Min-Slots |
| Ab Jetzt (neutral: veröffentlichte Preise, grün: extrapolierte Preise) | Produktiv-Snapshot in Viertelstunden bis zum Fensterrand SA₁ bzw. SA₂ |

Prognose und Plan beruhen u. a. auf Wetterdaten von [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), siehe [Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen).

Der Plan ab Jetzt stammt aus dem **Produktiv-Durchlauf** (`main.py` → `live_optimization_debug.json.gz`). Fehlende Log-Slots bleiben **leer** und sind orange markiert; der letzte Wert wird nicht fortgeschrieben.

**Wenn `main.py` nicht läuft:** Ist der Snapshot höchstens 1 h alt, zeigt die Seite ihn mit einem Hinweis an. Bei älteren Snapshots ist optional eine **einmalige** UI-Simulation möglich (opt-in, im Normalbetrieb ohne forecast.solar). Ihr Ergebnis gilt nur in der eigenen Browser-Sitzung; Cockpit und Geräte zeigen es nicht als Plan des Dienstes.

### Ist-Szenario (Entitäts-Referenzen)

Die Parameter für PV, Batterie und Einspeisung kommen über Entitäts-IDs aus dem **Ist-Szenario**. Es liegt in `backtesting_scenarios.json` und wird über `live_scenario_id` in `config.json` gewählt; bearbeitet wird es auf der Seite **Szenarienkonfigurator**.

### Panels

| Panel | Verhalten |
|-------|-----------|
| Charts 1 & 2 | Chart 1: Leistung, SoC und Preis. Chart 2: Kontostand mit und ohne Earnie (siehe [Kennzahlen-Horizont](#kennzahlen-horizont)) |
| Sankey | Liegt **zwischen Navigation und Chart 2**. Zeigt die Anlagenleistungen (PV, Netz, Batterie) über das aktive EHAL-Backend; Flex-Knoten und das EV-SoC-Label gibt es mit Loxone und Home Assistant, nicht mit OpenEMS (siehe [Charts](charts.md#energiefluss-live-sankey)) |
| Countdown / Optimierungs-Takt | immer sichtbar |
| Auto-Refresh | Desktop: nur in der Live-Ansicht; mobil: nur im Fenster SA₀→SA₁ |

Details: [Charts & Panels](charts.md).

### Kennzahlen-Horizont

**Chart 2** ist eine Kontoansicht: Kontostand mit und ohne Earnie seit Fensterstart, links von Jetzt gebucht aus dem Ersparnis-Buch, rechts der Plan. Ein Umschalter wählt **Ist bei Jetzt** oder **Gemeinsamer Start**; der Abstand zwischen den Linien ist die Ersparnis (**Bisher**, **Erwartet**, **Gesamt**). Abgeschlossene Tage zeigen ihr **Ergebnis** aus dem Buch. Details: [Charts](charts.md#chart-2-kontostand-mit-und-ohne-earnie).

Earnie plant immer den vollen Horizont **Jetzt → SA₂**. Die Chart-Fenster dienen nur der Darstellung; kumulierte Kurven darin sind Ausschnitte.

## Szenario-Explorer

**Zweck:** Langzeit-Auswertung des letzten gespeicherten Laufs (Ergebnisdatei `runtime/backtesting_log.json`).

Die Seite hat **keine Cockpit-Parameter**. Für den nächsten Lauf stehen der Planungshorizont, das Spiegeln der Verbrauchsdaten und die Referenzen zur Wahl. In den Ergebnissen lassen sich die Vergleichsbasis sowie Tag und Szenario der Detailansicht wählen.

**Inhalt:**

- **Kostenvergleich:** Gesamt- und Monatskosten der optimierten Szenarien, verglichen mit Live und den gewählten Referenzen.
- **Plausibilisierung:** Plausibilitätsprüfung und Stundenverläufe pro Monat.
- **Verbrauch spiegeln (optional):** Mit `scenario_explorer_conf.season_mirror_to_last_month` legt Earnie Verbrauch und PV je Kalendermonat auf die letzten 12 vollständigen Monate. So gelten die aktuellen Tarife; die CSV bleibt unverändert.
  - Je Monat nimmt Earnie das jüngste Jahr, das alle Stunden des Monats enthält. Fehlt eine Stunde, nimmt Earnie ein älteres Jahr oder bricht mit einer Meldung ab.
  - Die Stunde, die am Tag der Sommerzeit-Umstellung fehlt (02:00 in der Planungszeitzone), zählt nicht als Lücke.
- **Szenarioauswahl:** Nur Szenarien mit `enabled` (Standard true) aus dem Szenarienkonfigurator erscheinen. Das Referenz-Szenario (das Ist-Szenario des Live-Betriebs) läuft immer; in der Übersicht des Szenarienkonfigurators ist „Aktiv im Explorer“ bei ihm gesperrt.
- **Verbrauchsdaten:** Sie müssen zu Hausprofil und PV passen. Nach einer Änderung daran sind sie neu zu erzeugen (siehe [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#verbrauchsdaten-erzeugen-und-prüfen)).

Der Szenario-Explorer hat keine Sonnenaufgang-Navigation wie der Monitor und führt das Produktiv-Log nicht mit ein. Für den täglichen Produktivbetrieb ist er nicht gedacht.

Zwei Einstellungen bestimmen, wie der Szenario-Explorer plant:

- **Planungshorizont** (Auswahl auf der Seite):
  - `sunrise_window` (Standard) plant wie der Live-Betrieb bis zum übernächsten Sonnenaufgang und bucht von Sonnenaufgang zu Sonnenaufgang. Jede Stunde des Zeitraums zählt dabei genau einmal. `ready_by` ist nur die Lade-Deadline des E-Autos.
  - `fixed_24h` ist ein Vergleichsmodus mit 24-h-Fenstern, die an `ready_by` ausgerichtet sind.
  - Eine Änderung macht vorhandene Ergebnisse bis zur Neuberechnung ungültig.
- **Neuoptimierung** (`commit_hours` in `backtesting_scenarios.json`): legt fest, wie viele Stunden eines Plans gelten, bevor Earnie neu plant. Der Standard ist **24**; **1** bedeutet stündliche Neuoptimierung.

> **Hinweis:** Die Neuoptimierung im Szenario-Explorer ist nicht dasselbe wie die periodische Neuoptimierung im Live-Betrieb. Eine 1:1-Übereinstimmung mit dem Live-Betrieb ist nicht nachgewiesen.

Mit mehreren Hausbatterien zeigt die SoC-Spalte den gemeinsamen SoC der Anlage: die gespeicherte Energie aller Hausbatterien geteilt durch ihre Gesamtkapazität.

### Referenzen wählen

Über den Startknöpfen stehen drei Kästchen. Sie gelten für alle aktiven Szenarien und legen fest, welche Vergleichsreihen der nächste Lauf neben den Szenarien rechnet:

| Kästchen | Was gerechnet wird |
|---|---|
| **Historisch** | eine Reihe: das Referenz-Szenario ohne PV und ohne Speicher, mit seinem Tarif, ohne Grundgebühr für die Einspeisung |
| **Referenz ohne Speicher** | je Szenario: Tarif und PV des Szenarios, der Speicher lädt und entlädt nicht (sein Standby zählt mit), Verbraucher zu ihren üblichen Zeiten |
| **Wechselrichter-Eigenverbrauch (L1)** | je Szenario: der Speicher im Eigenverbrauchsmodus des Wechselrichters, ohne Preislogik, Verbraucher zu ihren üblichen Zeiten |

Vorbelegt sind die Kästchen des letzten Laufs, beim ersten Lauf **Historisch** und **Referenz ohne Speicher**. Ist keines angekreuzt, rechnet der Lauf nur die Szenarien, und die Tabelle vergleicht sie mit Live. Jede Referenz kostet Rechenzeit; die Zahl der parallelen Aufgaben unter den Knöpfen zählt sie mit.

Szenarien, die sich nur im Tarif unterscheiden, teilen sich die Rechnung für Referenz ohne Speicher und L1. Ein Szenario ohne PV mit dem Tarif von Live nimmt als Referenz ohne Speicher die Reihe Historisch.

Ohne Kästchen gibt es dieselbe Auswahl beim Kommandozeilen-Lauf: `python -m scripts.run_backtesting --references historical,l0,l1` (oder `none`); ohne die Option rechnet er Historisch und Referenz ohne Speicher.

### Gesamtkosten und -Verbrauch

Die Tabelle **Gesamtkosten und -Verbrauch** hat die Spalten `Szenario`, `Jahres Verbrauch [kWh]`, `Speicher-Standby [kWh]`, `Gesamtverbrauch [kWh]` (= Jahres Verbrauch + Speicher-Standby), `CO2 [kg]`, `Jahres Kosten [€]`, `Δ vs … [€]` und `Hinweis`.

Über der Tabelle wählt **Vergleichsbasis**, womit die Spalte Δ jedes optimierte Szenario vergleicht: **Live (mit Earnie)** oder eine der Referenzen, die der Lauf gerechnet hat (Historisch, Referenz ohne Speicher, L1).

- **Reihe:** Bei Referenz ohne Speicher und L1 steht zusätzlich die eigene Reihe des Szenarios (gleicher Tarif, gleiche PV, gleicher Speicher) oder die Reihe von Live (alle Szenarien gegen dieselbe Zeile) zur Wahl.
- **Vorbelegung:** Referenz ohne Speicher von Live, wenn sie gerechnet wurde, sonst Live. **Reihe** steht anfangs immer auf **Reihe von Live**.
- **Wechsel:** Er rechnet nichts neu.
- **Bedeutung:** Δ = Jahres Kosten des Szenarios minus Jahres Kosten der Basis, negativ heißt günstiger. Den Ladestand am Periodenende bewertet die Spalte nicht.
- **Spaltenname:** Er nennt die gewählte Basis, zum Beispiel `Δ vs Referenz ohne Speicher von Live [€]`.
- **Ältere Läufe:** Läufe ohne gespeicherte Referenzauswahl bieten keine Vergleichsbasis an und zeigen die Spalte leer, bis sie neu berechnet sind.

Mit dem Kästchen **Wechselrichter-Eigenverbrauch (L1)** kommt je Szenario die Zeile **Wechselrichter-Eigenverbrauch** dazu. Sie zeigt die Kosten mit der Batterie im Eigenverbrauchsmodus des Wechselrichters. Die flexiblen Verbraucher laufen zu ihren üblichen Zeiten und verbrauchen dieselbe Energie wie in der Optimierung. Ein Heizstab läuft dort nicht. Szenarien mit gleichem Haus, Speicher, Tarif und gleichen Verbrauchern teilen sich diese Zeile.

In der **Abweichungsliste** vergleichen die Charts eines Fensters mit **BL Ziel**. Fehlen einem Lauf dafür Daten (etwa bei älteren Läufen mit mehreren Batterien), rechnet Earnie das Fenster beim Öffnen einzeln nach und zeigt den Hinweis **Nachrechnung**. Übernommen wird dabei nur der Ladestand der Batterie, nicht der Wärmespeicherstand und nicht die Bezugsspitze des Monats. Das Chart kann deshalb von den gebuchten Kosten abweichen.

Heizt ein Hausprofil mit einem Brennstoff (Öl, Gas, Pellets, Fernwärme, Stückholz, siehe [Wärmequelle](../konfiguration/flexible-verbraucher.md#haus-wärme-wärmequelle-heat_source)), kommen die Spalten `Brennstoff [kWh]` und `Brennstoffkosten [€]` dazu:

- `Jahres Kosten [€]` enthält dann Strom **und** Brennstoff.
- Der Brennstoff zählt für die gebuchten Tage; die Wärme eines Heizstabs ist davon abgezogen.
- `CO2 [kg]` = Netzbezug × 226 g/kWh plus Brennstoff × Faktor des Energieträgers.

Der volumetrische **Netznutzung Arbeitspreis** (je Netzgebiet aus `grid_fees.json`) fließt in die Kosten des Szenario-Explorers ein. Trägt der Netzbereich ein **leistungsabhängiges Netzentgelt**, weist die Seite es in einer eigenen Tabelle aus und rechnet es in die Kosten ein. Den Preis selbst berücksichtigt die Planung nicht. Sie hält aber eine eingetragene **Bezugsgrenze** ein, soweit das möglich ist. Die Referenzen (Referenz ohne Speicher, Wechselrichter-Eigenverbrauch) rechnen ohne Grenze.

Mit Bezugsgrenze zeigt die Tabelle:

- die Grenze, die gebuchten Viertelstunden darüber und die Tage mit mindestens einer solchen Viertelstunde,
- die **Hauptursachen** mit der Zahl ihrer Viertelstunden. Sie entsprechen der Warnung auf der Monitor-Seite (Grundlast, Batterie oder Wechselrichter an der Leistungsgrenze, Batterie leer oder Reserve, Verbraucher muss sein Ziel erreichen, keine Ursache erkannt, Grenze nicht eingeplant).

Zwei Ursachen gibt es nur im Szenario-Explorer:

- **„Monatsspitze schon höher, Grenze angehoben“:** Der Plan hielt seine Grenze, diese lag aber nach einer früheren Spitze des Monats über der eingetragenen.
- **„Gebucht über dem Plan“:** Die gebuchte Viertelstunde lag über dem, was der Plan erlaubte.

Eine einmal überschrittene Grenze steigt für den Rest des Monats auf die neue Spitze. Deshalb kann ein einziger Ausreißer viele Viertelstunden über der Grenze nach sich ziehen. Nachrechnen: [Tarife und Preise nachrechnen](../referenz/tarife-quellen.md) (auf Englisch).

**Was die Verbrauchsspalten zählen:**

- **`Jahres Verbrauch [kWh]`:** der gebuchte Hausverbrauch der Zeile, ohne Speicher-Standby. Er gehört zur selben Reihe wie Kosten, Bezug und Einspeisung; jeder Zeitslot zählt einmal.
- **`Speicher-Standby [kWh]`:** die Standby-Leistung der Hausbatterie (`standby_power_kw`) über den Zeitraum. Sie steckt bei den optimierten Szenarien und ihren Referenzen in Bezug und Kosten, auch bei der Referenz ohne Speicher. Als Hausverbrauch zählt sie nicht, deshalb steht sie in einer eigenen Spalte. Historisch hat keinen Standby.
- **Zeile Historisch:** Sie rechnet die Last des Live-Hausprofils ohne PV und Batterie, nicht den gemessenen Zählerstand.
- **Gleicher Zeitraum:** Referenzen, Historisch und optimierte Szenarien rechnen über dieselben Zeitslots. Es zählt nur Energie innerhalb des Zeitraums. Bei gleichem Hausprofil und Heizsystem stimmt `Jahres Verbrauch` bis auf kleine Abweichungen durch die Lastverschiebung mit Historisch überein; `Gesamtverbrauch` liegt zusätzlich um den Speicher-Standby höher.

Ausführlicher erklärt das [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#gesamtkosten-jahres-verbrauch-kwh), warum Zeilen voneinander abweichen können.

Die Spalte **Hinweis** zeigt:

- **Doppelt gebuchte Zeitslots:** Die Reihe enthält Slots mehrfach; im Jahres Verbrauch zählen sie einmal, in den Kosten mehrfach.
- **Zeitslots ohne Buchung:** Zwischen erstem und letztem Slot fehlen Stunden. Verbrauch und Kosten dieser Stunden fehlen in der Zeile.
- **Andere Zeitslots als die Referenz:** Die gebuchten Slot-Mengen von Szenario und Referenz weichen ab (z. B. durch Fenster, die nur die Optimierung bucht). Kosten und Verbrauch beider Zeilen stehen dann nicht ganz auf derselben Basis.
- **Abweichung > 5 % zur Live-Referenz:** Warnung mit Verweis auf **Info / About**, Bereich Kontakt. Dort ein öffentliches Issue ohne Secrets anlegen; die vollständige Config-ZIP nur privat an `support@earnie-hems.com` senden.
  - Die Zeilen Historisch und Live-Referenz bleiben ohne diese Warnung.
  - Szenarien mit einem anderen Heizsystem als die Live-Referenz (`heating_system_ids`, z. B. Gas statt Wärmepumpe) prüft Earnie nicht, weil sich ihr Stromverbrauch gewollt ändert.
  - Den Strom eines Heizstabs zieht Earnie vor dem Vergleich ab.

Ältere Läufe ohne gespeicherte Verbrauchswerte zeigen keine Zahl und den Hinweis, den Szenario-Explorer neu zu berechnen.

### Verbrauchsvergleich (Debug)

Diese Tabelle steht unter den Gesamtkosten und dient der Kontrolle eines Laufs. Sie zeigt je optimiertem Szenario:

| Spalte | Bedeutung |
| ------ | --------- |
| `Ohne PV und Speicher [kWh]` | gebuchter Verbrauch der Zeile Historisch |
| `Referenz ohne Speicher (Live) [kWh]` | gebuchter Verbrauch der Referenz ohne Speicher von Live |
| `Soll Fenster [kWh]` | Verbrauch, den die Planungsfenster zusammen erreichen sollen |
| `Geplant MILP [kWh]` | Verbrauch, den Earnie in diesen Fenstern geplant hat |
| `Optimiert (kWh)` | gebuchter Verbrauch des Szenarios, ohne Standby |
| `Δ kWh (Referenz ohne Speicher)` | Optimiert minus Referenz ohne Speicher von Live |
| `Hinweis` | nennt eine zeitliche Lastverschiebung bei gleicher Energie |
| `Plausibilität` | Zahl der Fenster, deren Plan zum Soll passt |

So lassen sich die Werte lesen:

- **`Optimiert` unter `Geplant MILP`:** Bei `sunrise_window` ist etwa ein Tagesverbrauch Abstand normal, denn `Soll Fenster` und `Geplant MILP` zählen auch Stunden am Rand außerhalb des Zeitraums.
- **Größerer Abstand:** Geplante Energie kommt nicht in der gebuchten Reihe an, z. B. bei doppelt gebuchten Zeitslots (Spalte **Hinweis** in den Gesamtkosten).
- **`Plausibilität`:** Sie prüft nur den Plan gegen das Soll, nicht die gebuchte Reihe.
