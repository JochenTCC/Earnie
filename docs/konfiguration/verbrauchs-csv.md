# Historische Leistungsprofil-CSV (Hausprofil)

Im **Hauskonfigurator** lassen sich Jahres-Leistungsprofile als CSV hinterlegen – für das gesamte Haus und optional je Verbraucher. Gemeint ist die Leistung, die Verbraucher im Haus tatsächlich bezogen haben. Woher sie stammt (Netz, PV-Feld oder Batterie), spielt keine Rolle. Kennzahlen in **kWh** (z. B. Monatsverbrauch, Jahresverbrauch) bleiben Energiegrößen und heißen Verbrauch bzw. Erzeugung.

Zusätzlich kann ein **PV-Erzeugungsprofil [kW]** (Summe aller PV-Felder) importiert werden. Auch hier zählt die gesamte Leistung der PV-Felder, unabhängig davon, ob Verbraucher im Haus sie direkt genutzt haben, ob sie in die Batterie geflossen ist oder ins Netz eingespeist wurde.

**Begriffe:**

- **Profil:** Zeitreihe der **Leistung** (Lastprofil, Leistungsprofil, PV-Erzeugungsprofil; Einheit kW).
- **Verbrauch bzw. Erzeugung:** Summen und Kennzahlen der **Energie** (Einheit kWh).

## Kanonisches Format

```text
timestamp;power_kw
2023-01-01 00:00:00;3.177
```


| Regel        | Bedeutung                                                                                                                                                          |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Trennzeichen | Semikolon (`;`)                                                                                                                                                    |
| Zeitstempel  | ISO-ähnlich `YYYY-MM-DD HH:MM:SS`, in Ortszeit. Zeitstempel mit Zeitzonen-Angabe (`+00:00`, `Z`, z. B. aus einem Home-Assistant-Export) lehnt der Import mit einer Fehlermeldung ab. |
| Zeitumstellung | Als Ortszeit gilt die Zeitzone der Planung (`timezone_name`, aus dem Land des Standorts abgeleitet). Am Tag der Sommerzeit-Umstellung gibt es die Stunde 02:00 nicht: Die normalisierte Datei hat an diesem Tag 23 Stunden. In der Herbstnacht gibt es 02:00–03:00 zweimal; die Uhrzeit trägt keinen Hinweis auf den Durchlauf, deshalb fasst der Import beide Durchläufe zu einer Zeile 02:00 zusammen (der Tag hat 24 Zeilen). Bei Energiezählern (kWh) rechnet Earnie die Leistung über die tatsächlich vergangene Zeit; die beiden Durchläufe der Herbstnacht unterscheidet er an der Reihenfolge der Zeilen in der Datei (der zweite Durchlauf beginnt, wo die Uhrzeit zurückspringt). Enthält eine Zähler-CSV am Tag der Sommerzeit-Umstellung im Frühjahr eine Uhrzeit zwischen 02:00 und 03:00 (etwa von einem Logger ohne Sommerzeit), lehnt der Import die Datei mit einer Fehlermeldung ab. |
| Spaltenkopf  | `timestamp`, danach `power_kw`, `kw`, `leistung_kw` oder `leistung` (Leistung in kW) bzw. `power_w`, `w` oder `leistung_w` (Leistung in W). Eine Datei mit Kopfzeile `timestamp;…` ohne eine dieser Spalten lehnt der Import mit einer Fehlermeldung ab. Mit ISO-Zeitstempeln liest Earnie die Datei immer im kanonischen Format, auch bei Spaltenkopf `leistung`; Tag und Monat werden nie vertauscht. Eine Datei, die ISO-Zeitstempel und `TT.MM.JJJJ` mischt, lehnt der Import mit einer Fehlermeldung ab. |
| Leistung     | Last bzw. PV-Erzeugung als **Leistungsprofil**, positiv, in kW oder in W (siehe Spaltenkopf und Einheit)                                                              |
| Einheit      | Bei `power_w`, `w` und `leistung_w` legt die Kopfzeile die Einheit fest: Earnie teilt durch 1000 und rät nicht, auch ein kleines Gerät mit 40 W bleibt 0,04 kW. Liegt der 99-%-Wert einer W-Spalte nach der Umrechnung über 50 kW, lehnt der Import die Datei ab. Bei den übrigen Spaltennamen erkennt Earnie Watt am 99-%-Wert der Beträge: über 100 gilt die Datei als Watt und wird durch 1000 geteilt, bis 50 als kW. Liegt der Wert dazwischen, ist die Einheit unklar und der Import bricht mit einer Fehlermeldung ab. |
| Länge        | Kurze Serien sind zur visuellen Kontrolle erlaubt. Für den **Szenario-Explorer** mit importiertem PV bzw. Meter-Bezug sind **≥8760 Stunden** (ca. 12 Monate) nötig, sonst rechnet er mit synthetischen Werten. |
| Abtastung    | Beliebig. Beim Import rechnet Earnie auf Stundenwerte um: zuerst Zero-Order-Hold auf ein 1‑Minuten-Raster, dann Stundenmittel = ∫P·dt / 1 h. Bei Lücken gilt der letzte Wert bis zum nächsten Sample. |


Beim Upload schreibt Earnie eine **normalisierte** Datei nach `earnie_env/config/uploads/` (im Container: `config/uploads/`). Der Dateiname setzt sich aus Hausprofil, Rolle bzw. Verbraucher und Originalname zusammen: `{Profil}_{Rolle oder Verbraucher}_{Originalname}_resampled.csv` (z. B. `mein_haus_verbrauch_BEZUG-2025-22.7.2026_resampled.csv`).

- **Gleicher Originalname, gleiches Ziel:** Ein erneuter Upload überschreibt die vorhandene resampled-Datei, aber erst, wenn die neue Datei gültig ist. Ist sie ungültig, bleibt die bisherige Datei unverändert.
- **Gleicher Originalname, anderes Profil, andere Rolle oder anderer Verbraucher:** Jedes Ziel bekommt eine eigene Datei.
- **Anderer Originalname:** Earnie legt eine neue Datei an, und der Profil-Pfad zeigt auf diese neue Datei.

## Importmodus (Hausprofil)

In der Gruppe **Historische Messdaten (CSV)** des Hausprofils stehen drei Modi zur Wahl:


| Modus                     | Inhalt                                                                                                                        |
| ------------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| **Getrennte CSVs**        | Lastprofil (für den Abgleich Ist vs. Modell) und optional PV-Erzeugungsprofil als eigene Dateien.                              |
| **Loxone Energiemonitor** | Eine Statistik-Datei. `Leistung Verbrauch [kW]` ist Pflicht und dient direkt als Lastprofil. Optional sind `Leistung Produktion [kW]` (PV), `Leistung Batterie` und `Leistung Energieversorger [kW]` (Netz). Eine Bilanz-Ableitung findet nicht statt, der SOC wird ignoriert. Earnie prüft alle Spalten, bevor es eine Datei schreibt: Ist eine Spalte ungültig, übernimmt Earnie nichts aus der Datei, und die Dateien des bisherigen Imports bleiben unverändert. Das gilt auch, wenn sich eine der Dateien nicht ersetzen lässt (etwa weil sie in einem anderen Programm geöffnet ist): Earnie setzt die schon ersetzten Dateien zurück. Gelingt das Zurücksetzen nicht, meldet der Hauskonfigurator „Energiemonitor-Import unvollständig“ und nennt die betroffenen Dateien und ihre Sicherungen. |
| **Bilanz**                | Aus PV und Netz (Batterie optional, sonst 0) leitet Earnie das Lastprofil ab: \(P_\mathrm{Ges} = P_\mathrm{PV} + P_\mathrm{Batt} + P_\mathrm{Grid}\) |


**Bevorzugter Import:** Leistungsdaten in kW (`timestamp;power_kw`). Kumulierte **Energiezähler [kWh]** werden ebenfalls akzeptiert und automatisch in mittlere Leistung [kW] umgerechnet (siehe [Energiezähler-CSV](#energiezähler-csv-kwh)).

**Bilanz-Vorzeichen:**

- **Positiv** bei Batterie und Netz bedeutet Leistung **in** das Haussystem (Entladen bzw. Netzbezug).
- **Negativ** bedeutet Laden bzw. Einspeisung.
- Ein negatives \(P_\mathrm{Ges}\) setzt Earnie auf 0 und gibt eine Warnung aus.
- PV ist Erzeugung und zählt immer positiv. Für Batterie und Netz lässt sich das Vorzeichen optional umkehren. Earnie speichert diese Einstellung im Hausprofil und leitet das Lastprofil beim nächsten Öffnen nicht neu ab, solange sich weder ein Pfad noch ein Vorzeichen geändert hat.
- Fehlt im Hausprofil die Vorzeichen-Einstellung, weist der Hauskonfigurator darauf hin und behält das gespeicherte Lastprofil, bis ein Pfad oder ein Vorzeichen geändert wird.

Gespeicherte Pfade im Hausprofil:

- `total_profile_csv`: Lastprofil
- `pv_profile_csv`: optionales PV-Erzeugungsprofil
- `battery_profile_csv` / `grid_profile_csv`: Serien für den Modus Bilanz
- `historical_csv_source`: gewählter Modus (`separate` / `energiemonitor` / `balance`). Fehlt das Feld, gilt `separate`. Ein anderer Wert ist ein Ladefehler des Hausprofils mit Hinweis auf die erlaubten Werte.
- `balance_sign_inverts`: nur im Modus Bilanz, Vorzeichen-Umkehr für `battery` und `grid`; ein Feld `pv` liest Earnie und verwirft es (bei `true` mit Warnung im Log: das Lastprofil im Modus Bilanz neu ableiten)

### Historische Messdaten (CSV)

Die Gruppe **Historische Messdaten (CSV)** ist **optional** und beim Öffnen zugeklappt; ihr Titel zeigt, ob ein Lastprofil hinterlegt ist. Sie enthält den Datenimport (getrennte CSVs, Energiemonitor oder Bilanz) und einen Leistungsplot zur Kontrolle (QC).

### Gesamt-Lastverhalten

Der Abschnitt **Gesamt-Lastverhalten** ist immer sichtbar, unabhängig von den CSV-Importen:

- **Mit Lastprofil-CSV** (direkt, Energiemonitor oder Bilanz): Der Abschnitt zeigt den **Monatsverbrauch** (Ist vs. gestapeltes Modell, Energie in kWh) und den **stündlichen Verlauf** (Leistung). „Ist“ ist im Modus Bilanz das aus PV, Batterie und Netz abgeleitete Lastprofil, in den anderen Modi die hochgeladene Verbrauchsdatei.
- **Ohne CSV:** Der Abschnitt zeigt nur das modellierte Hausprofil (Monats- und Wochencharts).

## Loxone-CSV (Einzelserie)

Exportierte Loxone-Dateien mit einer Leistungsserie erkennt Earnie beim Import. Earnie rechnet sie in das kanonische Format um, einschließlich stündlicher Mittelung.

Akzeptierte Layouts:


| Layout                   | Beispiel-Kopfzeile                                | Wertspalte                                                                      |
| ------------------------ | ------------------------------------------------- | ------------------------------------------------------------------------------- |
| Getrennt Datum + Zeit    | `Datum;Zeit;Wert` oder `Datum;Zeit;Wert;Leistung` | Spalte `Leistung`, falls vorhanden; sonst die **letzte** Spalte nach Datum/Zeit |
| Kombinierter Zeitstempel | `Datum/Uhrzeit;Wert` bzw. `dd.mm.YYYY HH:MM:SS;…` | Spalte `Leistung`, falls vorhanden; sonst die letzte Spalte                     |


**Trennzeichen und Dezimalzeichen:**

- Üblich ist `;` als Spaltentrenner mit `,` als Dezimalzeichen (z. B. `0,03`).
- Excel-Exporte mit deutscher Einstellung nutzen oft `,` als Spaltentrenner und ebenfalls `,` als Dezimalzeichen. Die Zahlen stehen dann in Anführungszeichen (`"0,03"`).
- Earnie erkennt beide Varianten sowie `,` als Spaltentrenner mit `.` als Dezimalzeichen.

Dreispaltige Digitalsignale (`Datum;Zeit;0/1`) sind zulässig. Beim Verbraucher-Import lassen sie sich optional mit der Nennleistung skalieren (siehe [Digitale Ein/Aus-Signale](#digitale-einaus-signale-01)).

## Energiezähler-CSV (kWh)

Neben Leistungszeitreihen erkennt Earnie **kumulierte Zählerstände** automatisch und rechnet sie in stündliche mittlere Leistung (kW) um:

```text
Datum;Zeit;Counter [kWh]
01.01.2025;02:00:00;5652,226
01.01.2025;03:00:00;5652,435
```

| Regel | Bedeutung |
| ----- | --------- |
| Wert | Zählerstand in **kWh**, also integrierte Energie ∫P·dt (keine Momentanleistung) |
| Umrechnung | \(P(t_i)=(E_{i+1}-E_i)/\Delta t_i\) mit \(\Delta t_i\) in Stunden (beliebige Abtastung) |
| Erkennung | Kopf der gelesenen Spalte (`Leistung`, sonst die letzte) mit `[kWh]` oder Namen wie `Zähler`/`Counter`/`Ertrag`; sonst eine Heuristik (selten nahe 0, kaum fallend, große Medianwerte) |
| Energie je Intervall | Fallen die Werte einer `[kWh]`-Spalte immer wieder, ist es kein Zählerstand (z. B. Viertelstundenwerte vom Smart-Meter-Portal). Earnie lehnt die Datei ab; bitte Zählerstand oder Leistung [kW] exportieren |
| Leistung bleibt | Kopfzeile mit `[kW]` oder `Leistung` → normaler Import als Leistungsserie |
| Zähler-Reset | Ein negatives Intervall wird **ignoriert** (`P=0`) und als Warnung im Log vermerkt |

Das gilt für **Lastprofil [kW] (Gesamt)**, **PV-Erzeugungsprofil [kW]** und Verbraucher-CSVs im Modus Getrennte CSVs.

### Bilanz Netz-Leistung: Leistung oder zwei Energiezähler

Für den Upload **Netz-Leistung** im Modus Bilanz gilt zusätzlich:

| Variante | Kopfzeile (Wertspalten) | Verhalten |
| -------- | ----------------------- | --------- |
| Leistung | Erste Wertspalte mit `[kW]` (eine bipolare Serie) | Positiv = Netzbezug, negativ = Einspeisung |
| Zwei Zähler | Erste Wertspalte Bezug `[kWh]`, zweite Einspeisung `[kWh]` | Beide gelten als kumulierte Zähler → \(\Delta E/\Delta t\); Netzleistung \(P = P_\mathrm{Bezug} - P_\mathrm{Einspeisung}\) |
| Ungültig | Nur eine Wertspalte mit `[kWh]` | Earnie lehnt den Import ab, weil für das Netz Bezug und Einspeisung nötig sind |

```text
Datum;Zeit;Bezug [kWh];Einspeisung [kWh]
01.01.2025;00:00:00;1000,000;200,000
01.01.2025;01:00:00;1002,000;200,500
```

Ergebnis: \(P_\mathrm{Bezug}=2\,\mathrm{kW}\) und \(P_\mathrm{Einspeisung}=0{,}5\,\mathrm{kW}\), also Netz \(+1{,}5\,\mathrm{kW}\).

Diese Zwei-Spalten-Regel gilt **nur** für **Netz-Leistung** im Modus Bilanz. Batterie, PV und Last nutzen den oben beschriebenen Import mit einem Zähler.

## Gesamt-CSV (`total_profile_csv`)

Die Gesamt-CSV ist optional. Sie dient dem Abgleich Ist vs. Modell und ist die Grundlage für die Rest-Grundlast, wenn Verbraucher-CSVs abgezogen werden.

Die Kennzahlen **Ist-Jahresverbrauch** und **Modell-Jahresverbrauch** beziehen sich auf die **letzten 8760 Stunden** der CSV (ca. 12 Monate), auch wenn die Datei länger ist. Monats- und Wochencharts nutzen die gesamte Zeitreihe.

Umfasst die CSV weniger als ein Jahr (es fehlt mehr als ein Tag auf 8760 Stunden), zeigt Earnie stattdessen die Summe des abgedeckten Zeitraums, zum Beispiel **Ist-Verbrauch 01.10.–23.12.**, und daneben den **Modell-Verbrauch** für denselben Zeitraum. Der Hinweis auf eine Abweichung (mehr als 15 %) vergleicht dann diese beiden Werte. Auf ein ganzes Jahr hochgerechnet wird nicht.

Für den Abgleich **Ist vs. Modell** (Hauskonfigurator, Abschnitt **Gesamt-Lastverhalten**) lässt sich die Verteilung der Modell-Basislast wählen (`baseload_distribution` am Hausprofil). Die Auswahl **Basislast-Verteilung** steht am Ende der Gruppe **Historische Messdaten (CSV)**, sobald eine Gesamt-CSV oder eine Bilanz vorliegt:

| Modus | Verhalten |
| ----- | --------- |
| **Jahres-Rest gleichmäßig** (`equal`, Standard) | Eine konstante Grundlast aus dem Jahres-Rest Ist − Verbraucher (letzte 8760 h; bei einer kürzeren CSV aus deren Zeitraum). Im Chart beträgt sie mindestens **1 %** des konfigurierten Jahresverbrauchs. Im Szenario-Explorer gleichmäßig über alle Stunden. |
| **Monats-Rest je Monat** (`monthly`) | Pro Kalendermonat `max(0, Ist − Verbraucher)`, gleichmäßig auf die Stunden des Monats verteilt. Im Chart gibt es keine 1 %-Untergrenze. Monate, in denen die Verbraucher mehr als das Ist ergeben, bleiben ohne Basislast. **Gilt für die Charts und den Szenario-Explorer (außer beim stündlichen Rest)**, sofern eine Gesamt-CSV vorhanden ist. |

Fehlt `baseload_distribution`, gilt `equal`. Einen anderen Wert als `equal` oder `monthly` lehnt Earnie beim Laden des Hausprofils mit einer Fehlermeldung ab.

Die Modell-Basislast im Chart entspricht dem gewählten Jahres- oder Monats-Rest plus den gestapelten Verbrauchern. Der stündliche Rest des Szenario-Explorers (siehe [Verbraucher-CSV](#verbraucher-csv-profile_csv--use_profile_csv)) fließt nicht in den Chart ein.

## PV-Erzeugungsprofil (`pv_profile_csv`)

Optionaler Jahresverlauf der PV-Leistung als Summe über alle PV-Felder. Im Szenarienkonfigurator lässt sich pro Szenario festlegen, ob der Szenario-Explorer dieses Profil statt der PV aus Wetterdaten (Open-Meteo) für die Berechnung nutzt.

- **Mindestlänge:** Die PV-CSV muss dafür mindestens ca. **12 Monate** abdecken.
- **Kürzere Importe** bleiben im Hauskonfigurator sichtbar, der Szenario-Explorer verwendet sie aber **nicht** und greift auf Open-Meteo zurück.
- **Darstellung:** In den Lastverhaltens-Charts erscheint importiertes PV zusätzlich als **punktierte** Linie („PV importiert“). Fehlt die eingetragene Datei, zeigt Earnie eine Warnung mit dem Pfad; die Charts erscheinen ohne die importierte PV-Linie.
- **Zeiten außerhalb der CSV:** Stunden, die die PV-CSV nicht enthält, bleiben im Verlauf eine **Lücke**. Im Monatschart zählt Earnie nur die Stunden aus der CSV. Ein Monat, den die CSV nur teilweise abdeckt, hat einen **hohlen Punkt**; der Tooltip nennt „Teilmonat: n von m Stunden aus der CSV“. Ein Monat ganz ohne CSV-Daten bleibt leer.

## Verbraucher-CSV (`profile_csv` + `use_profile_csv`)

Pro Verbraucher:

1. CSV-Pfad angeben oder Datei hochladen.
2. Checkbox **„Von Basis-Last abziehen“** setzen oder leer lassen.

- **Aktiv:** Earnie nutzt die Last aus der CSV statt der Synthese und zieht sie von der Basislast ab (im Hauskonfigurator und, beim stündlichen Rest, im Szenario-Explorer).
- **Inaktiv:** Earnie nutzt das synthetische Modell bzw. den Schedule. Der Pfad kann gespeichert bleiben, fließt aber nicht in die Modellierung ein.

| earnie_role | Hauskonfigurator | Szenario-Explorer | Live |
| ----------- | ---------------- | ----------------- | ---- |
| Bekannt | Abzug von Basislast | feste zusätzliche Last aus CSV (nicht Schedule) | wie Szenario-Explorer |
| Gesteuert | Abzug von Basislast | Earnie plant die Energie aus der CSV und optimiert den Zeitpunkt | wird noch nicht geplant (nur Szenario-Explorer) |
| Manuelles Gerät | Abzug von Basislast | wie Gesteuert | Nutzer-Tagesplan, wenn aktiv; sonst weder CSV noch Default-Schedule |

**Basislast im Szenario-Explorer:**

- **Stündlicher Rest:** Gibt es eine Gesamt-CSV und haben alle Verbraucher der Rollen Gesteuert und Manuell eine aktive CSV, zieht Earnie jede Stunde vom gemessenen Gesamtverbrauch alle Verbraucher ab, die es selbst als eigene Last rechnet: Verbraucher mit aktiver CSV, die Wärmepumpe (**Haus Wärme**) sowie E-Auto und Verbraucher vom Typ **Temperatur (RC)**, wenn Earnie sie plant. Feste Verbraucher ohne CSV bleiben im Rest.
- **Sonst** gilt die im Hauskonfigurator gewählte Verteilung: Monats-Rest je Monat oder ein gleichmäßiger Jahres-Rest.

### Digitale Ein/Aus-Signale (0/1)

Enthält die CSV nach der Erkennung überwiegend nur die Werte **0** und **1** (z. B. den Schaltzustand eines Geräts), fragt der Hauskonfigurator beim Import einmalig nach. Zur Wahl steht, die Werte mit der **Nennleistung (kW)** des Verbrauchers zu multiplizieren.

- **Ja:** Earnie schreibt die Datei als kanonisches Leistungsprofil neu (0 bzw. Nennleistung).
- **Nein:** Die Werte bleiben unverändert (0/1).

Die Haus-Gesamt-CSV (`total_profile_csv`) wird nicht so skaliert, weil es dort keine einzelne Nennleistung gibt.

## Von Loxone Energieflussmonitor zum Hausprofil

Kurzanleitung für die Einrichtung.

1. In Loxone **Energieflussmonitor** und **Zähler** für Netz, PV, Speicher und Verbraucher anlegen (flach bzw. bewusst flach halten).
2. Auf der Seite **Smarthome-Backend** den **Loxone-Import** ausführen. Er übernimmt Merker und EFM-Zähler ins Hausprofil bzw. in die `ehal_bindings`, optional auch Live-`flex.{slug}.sens_power_act` = Zähler-Bezeichnung. Freigabe-Merker (`flex.{slug}.set_enable`) und Feintuning bleiben Handarbeit unter **EHAL-Com → Signalliste**.
3. **Statistik-CSVs einzeln** je Serie exportieren und im Hauskonfigurator hochladen. Für das Haus stehen Energiemonitor, Bilanz oder getrennte CSVs zur Wahl. Für Verbraucher dient die Einzelserie als `profile_csv`, ggf. mit „Von Basis-Last abziehen“. Einen Import aller EFM-Leistungsflüsse in einem Schritt als Mehrspalten-Datei gibt es **nicht**.

## Abgrenzung Live-Loxone und CSV-Ebenen


| Ebene            | Ort                                                                    | Zweck                            |
| ---------------- | ---------------------------------------------------------------------- | -------------------------------- |
| Runtime          | `scenario_explorer_conf.path_cons_data` → `cons_data.csv`       | Live + Szenario-Explorer         |
| Hausmodell       | `house_profiles`: `total_profile_csv`, `pv_profile_csv`, `profile_csv` | Planung, Ist-vs-Modell, Synthese |
| Offline-Flex-Log | `path_historical_log` am Hausprofil-Verbraucher (nur Pool-Filter)      | Einzelserie → cons_data          |


Das Feld `path_historical_log` (Hausprofil-Verbraucher, nur Pool-Filter) gehört zum Offline-Weg Loxone-Log → `cons_data.csv`. Es ist unabhängig von den Jahres-CSVs im Hausprofil.
