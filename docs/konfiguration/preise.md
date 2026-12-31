# Preise und Marktdaten

**Nachrechnen für Anwender:** [Tarife und Preise nachrechnen](../referenz/tarife-quellen.md) (auf Englisch) erklärt Schritt für Schritt Bezugs- und Einspeisepreis, SE-Fixkosten und Fake-Jahresrechnung.

Diese Seite beschreibt die Konfiguration: Tariftypen, JSON-Felder und Datenquellen.

## Überblick: Woher kommen die Preise?

Der Bezugspreis im Live-Betrieb hängt vom gewählten Tarif ab. Bei Spot-Tarifen (`spot_hourly`) kommt der Day-Ahead-Marktpreis dazu. Earnie holt ihn in dieser Reihenfolge:

1. Cache, solange er alle bereits veröffentlichten Preise enthält,
2. **ENTSO-E**, wenn `ENTSOE_API_TOKEN` in `config/.env` gesetzt ist,
3. **Energy-Charts** (Fraunhofer),
4. **aWATTar** (nur AT und DE).

Einzelheiten stehen unter [Marktpreise abrufen](#marktpreise-abrufen). Sind für spätere Stunden noch keine Preise veröffentlicht, ergänzt Earnie sie durch eine Schätzung (siehe [Fehlende Zukunftspreise](#fehlende-zukunftspreise-live)).

Quellen und rechtliche Grundlagen: [Tarife und Preise nachrechnen](../referenz/tarife-quellen.md) (auf Englisch), [OeMAG & Referenzmarktwert](../referenz/oemag-referenzmarktwert.md) (auf Englisch).

### Fixkosten (nur SE)

- **Lieferanten-Grundpreis:** `monthly_fee_eur`; doppelte Einträge fasst Earnie über `supplier_id` zusammen.
- **Weitere Monatsgebühren (optional):** `metering_monthly_fee_eur` und `other_monthly_fee_eur`. Sie zählen einmal je Hausanschluss, und zwar aus dem Bezugstarif, sonst aus dem Einspeisetarif.
- **Feste Netzbeträge:** Sie kommen nicht aus dem Tarif, sondern aus dem Netzbereich (siehe unten).
- **Netto oder brutto:** **EPEX-/Spot-Tarife** immer **netto** speichern und `prices_include_vat` = false setzen (gleiche Basis wie Settlement und Markup). Bei Festpreisen richtet sich netto/brutto nach `prices_include_vat`. Bei `prices_include_vat` = false schlägt Earnie den `vat_percent` des Tarifs auf die Monatsgebühren auf; bei true zählen sie unverändert.
- **Wirkung:** Die Fixkosten erscheinen nur in den Gesamt- und Monatskosten des **Szenario-Explorers** und in den Fake-Jahresrechnungen unter `{Log}/invoices/`. Die Live-Planung und die Stundenkosten der Simulation (`sim_cost`) enthalten sie nicht.

Details: [tarife-quellen.md](../referenz/tarife-quellen.md) §4 (auf Englisch).

### Netznutzungsentgelte (Arbeitspreis)

Der Arbeitspreis für die Netznutzung steht am Hausprofil unter **Netzanschluss & Netzentgelt** im Objekt `netznutzung` (Cent/kWh **netto**, ohne USt).

- Er ist unabhängig vom Lieferantentarif.
- Earnie addiert ihn **vor** der USt zum Bezugspreis. Das gilt im Live-Betrieb, im Szenario-Explorer und für alle Import-Typen.
- In Fake-Jahresrechnungen erscheint er als eigene Position, bei Zeitfenstern je Fenster aufgeschlüsselt.
- Der Arbeitspreis kann **zeitabhängig** sein (SNAP/WiNAP, siehe unten).
- **Leistungsabhängiges Netzentgelt:** In Österreich kommt ab 2027 je Monat ein Betrag für die höchste Viertelstunde des Netzbezugs dazu, siehe [Leistungsabhängiges Netzentgelt und Bezugsgrenze](#leistungsabhängiges-netzentgelt-und-bezugsgrenze).
- **Netzverlust und Abgaben je kWh:** Der Katalog führt je Netzbereich auch das Netzverlustentgelt und die bundesweiten Abgaben (Erneuerbaren-Förderbeitrag, Elektrizitätsabgabe für Haushalte). Earnie addiert sie wie den Arbeitspreis vor der USt zum Bezugspreis, im Live-Betrieb und im Szenario-Explorer. Zeitregeln wie SNAP ändern sie nicht.
- **Feste Beträge je Jahr:** Grundpauschale, Förderbeitrag auf die Grundpauschale und Erneuerbaren-Förderpauschale stehen ebenfalls im Katalog, in Österreich zusammen 76,82 € netto je Jahr. Der Szenario-Explorer zählt je Kalendermonat ein Zwölftel davon, mit der USt des Bezugstarifs; bei 20 % USt sind das 7,68 € je Monat. Die Fake-Jahresrechnung zeigt jeden Betrag einzeln. Live-Planung und Preise je Viertelstunde enthalten sie nicht.
- **Preise mit Stichtag:** Ein Netzbereich im Katalog kann mehrere Preisstände mit `valid_from` und `valid_to` enthalten. Jeder beginnt an einem Monatsersten und gilt ab diesem Tag ohne weiteres Zutun, in der Live-Planung und im Szenario-Explorer. Reicht ein Lauf über einen Stichtag, zeigt die Fake-Jahresrechnung beide Preise mit ihrem Zeitraum. Gilt für einen Tag kein Preisstand, bricht Earnie mit einer Meldung ab. Eigene Netzbereiche haben keine Stichtage.
- **Anzeige im Hauskonfigurator:** Unter dem gewählten Netzbereich steht, was heute gilt: Arbeitspreis, Zeitregeln und was je kWh und je Jahr dazukommt. Eine zweite Zeile nennt den nächsten Preisstand mit seinem Datum, wenn der Katalog ihn schon enthält.
- **Überholte Preise:** Fehlen die Preise für ein neues Jahr, rechnet Earnie mit den bisherigen weiter. Der Hauskonfigurator warnt dann mit dem Datum der letzten Prüfung („Netzpreise zuletzt am … geprüft“). Die Warnung kommt ab dem 1. Jänner oder wenn die Prüfung rund vier Monate zurückliegt.
- **Feld `grid_monthly_fee_eur`:** Tarife dürfen es nicht enthalten, die Netz-Grundgebühr gehört zum Netzbereich. Steht es noch in einem Benutzertarif, hilft der Migrations-Assistent (siehe [Benutzertarife](#benutzertarife-usertariffsjson)).

### Netznutzung am Hausprofil (`netznutzung`)

| Feld | Bedeutung |
| --- | --- |
| `area_id` | **Pflicht.** Netzbereich aus dem Katalog `earnie_env/config/grid_fees.json` (Seed aus öffentlichem [`share/config/grid_fees.json`](../../share/config/grid_fees.json); z. B. `AT-VBG`) oder ein Benutzer-Netzbereich aus `user_grid_fees.json` (eigener Arbeitspreis, siehe unten). Es gibt kein stillschweigendes „kein Netzentgelt“. |
| `power_metering` | Immer `unmetered_power` (nicht gemessene Leistung / Standard Haushalt). Wählt den Basis-Arbeitspreis im Katalog; keine UI-Einstellung. |
| `quarter_hour_meter` | Immer `true`. Earnie setzt voraus, dass ein Viertelstunden-Smart-Meter vorhanden ist (Voraussetzung der Katalogregeln SNAP/WiNAP); keine UI-Einstellung. |
| `include_status` | Welche Regel-Stati gelten. Standard ist nur `verordnet`; `entwurf` und `illustrativ` müssen bewusst aktiviert werden. |

**Zeitregeln** liegen im Katalog je Regelsatz (`rule_sets`). Eine Regel besteht aus:

- **Gültigkeit:** `valid_from` / `valid_to`.
- **Zeitraum:** Monate, Wochentage und Uhrzeitfenster. Ein Fenster darf über Mitternacht gehen und gilt in der Ortszeit des Hausprofils. Monat und Wochentag zählen nach dem Datum der Viertelstunde.
- **Wirkung:** `percent_off`, `absolute_cent` oder `add_cent`.
- **Voraussetzungen:** `requires`.
- **Status:** `status`.

Passt mehr als eine Regel, gewinnt die erste. Eine einbezogene Regel ohne Wert ist ein Fehler; Earnie ersetzt den Wert nicht stillschweigend.

| Regel | Fenster | Wirkung | Status |
| --- | --- | --- | --- |
| **SNAP** (Sommer-Nieder-Arbeitspreis) | 1.4.–30.9., 10–16 Uhr, NE 7 | −20 % auf den Arbeitspreis | verordnet (seit 1.4.2026) |
| **WiNAP** (Winter-Nieder-Arbeitspreis) | 1.10.–31.3., 22–4 Uhr, NE 7 | Höhe offen | Entwurf, im Katalog vorbereitet, standardmäßig aus |

Die Katalogwerte stammen aus den Verordnungen für 2026: SNE-V 2018 in der Novelle BGBl. II Nr. 305/2025 (Arbeitspreis, Grundpauschale, Netzverlustentgelt), Erneuerbaren-Förderbeitragsverordnung 2026 (BGBl. II Nr. 301/2025), Erneuerbaren-Förderpauschale-Verordnung 2025 (BGBl. II Nr. 416/2024) und Elektrizitätsabgabegesetz (BGBl. I Nr. 95/2025, Haushaltssatz befristet auf 2026). Der SNAP-Abschlag stammt von den Netzbetreibern. Netzbetreiber können Voraussetzungen (z. B. Opt-in) unterschiedlich handhaben.

### Eigener Arbeitspreis (Benutzer-Netzbereich)

Im Hauskonfigurator (**Netzanschluss & Netzentgelt** → **Netzbereich (Netznutzung)**) gibt es neben den Katalog-Netzbereichen die Auswahl **Eigener Arbeitspreis**. Earnie speichert den Wert als eigenen Netzbereich `user_<Hausprofil-ID>` in `user_grid_fees.json` (neben `grid_fees.json`) und trägt diese ID als `area_id` im Hausprofil ein.

- Ein neu angelegter eigener Arbeitspreis gilt für beide Messarten und hat keine Zeitregeln und keine festen Beträge.
- Das Formular ändert nur den Arbeitspreis. Steht im eigenen Netzbereich in `user_grid_fees.json` mehr, zum Beispiel Zeitregeln oder eine vom Migrations-Assistenten verschobene Grundgebühr, bleibt das beim Speichern erhalten. Eine Zeile unter dem Eingabefeld zeigt es an.
- Zeitregeln bearbeitet das Formular nicht; sie lassen sich direkt in `user_grid_fees.json` eintragen. Jeder Netzbereich aus dieser Datei steht auch in der Auswahl.
- `0` Cent/kWh heißt bewusst „kein Netzentgelt“.
- Verweist das Hausprofil auf seinen eigenen Netzbereich, der in `user_grid_fees.json` aber fehlt, bleibt das Feld **Netznutzung Arbeitspreis (Cent/kWh)** leer und Earnie zeigt einen Fehler. Das Hausprofil wird erst gespeichert, wenn ein Arbeitspreis eingetragen ist; Earnie setzt dafür nicht still 0 ein.
- IDs in `user_grid_fees.json` beginnen mit `user_`. Dieselbe ID in `grid_fees.json` und `user_grid_fees.json` ist ein Ladefehler.
- Ein neues Hausprofil hat keinen vorausgewählten Netzbereich; ohne Auswahl speichert der Hauskonfigurator das Profil nicht.

Beide Netzentgelt-Dateien gehören wie die Tarifdateien zum **Tarif-Track** (Feld `tariff_format`, siehe [speichern-laden.md](speichern-laden.md)).

**Migration älterer Hausprofile:** Ein Hausprofil mit dem Feld `base_cent_kwh` oder ohne `area_id` lädt Earnie nicht; die Fehlermeldung verweist auf den Migrations-Wizard bzw. `python -m scripts.migrate_config`.

- Einen eigenen Wert `base_cent_kwh` übernimmt der Wizard unverändert in den Benutzer-Netzbereich `user_<Hausprofil-ID>`.
- Hat ein Profil keinen Netzbereich und keinen Wert (oder `0`), fragt der Wizard nach: Katalog-Netzbereich wählen oder `user_<Hausprofil-ID>` mit 0 Cent/kWh anlegen.
- Das ältere Feld `netznutzung_arbeitspreis_cent_kwh` stellt derselbe Lauf ebenfalls um.

### Leistungsabhängiges Netzentgelt und Bezugsgrenze

Ab 2027 rechnen die österreichischen Netzbetreiber einen Teil des Netzentgelts leistungsabhängig ab (**leistungsabhängiges Netzentgelt**, Systemnutzungsentgelte-Verordnung SNE-G-V, BGBl. II Nr. 299/2026). Maßgeblich ist je Kalendermonat die höchste Viertelstunde des Netzbezugs, gemittelt über die Viertelstunde. Für Haushalte (Netzebene 7) gibt es zwei Sätze in Cent je kW und Monat: einen bis 10 kW und einen höheren für den Anteil darüber. Abgerechnet werden mindestens 2 kW. Ein angebrochener Monat zählt voll.

**Start je Netzbereich.** Die Verordnung gilt ab 1.1.2027, das gestufte leistungsabhängige Netzentgelt beginnt je Netzbereich später (§ 6 Abs. 3a SNE-G-V in der Fassung BGBl. II Nr. 372/2026):

| Netzbereich | Start |
| --- | --- |
| Kärnten, Klagenfurt | 1.7.2027 |
| Salzburg | 1.10.2027 |
| Kleinwalsertal | 1.7.2028 |
| alle anderen | 1.1.2028 |

**Übergangszeit.** Bis zum Start im Netzbereich gilt eine Übergangsregel (§ 6 Abs. 3a SNE-G-V): Kunden ohne Leistungsmessung zahlen einen festen Betrag je Zählpunkt statt eines leistungsabhängigen Netzentgelts, die Monatsspitze kostet dann nichts. „Ohne Leistungsmessung“ heißt, dass der Netzbetreiber die Leistung nicht misst und verrechnet; ein Viertelstunden-Smart-Meter allein ändert das nicht. Das betrifft in der Regel Haushalte, und Earnie rechnet immer mit nicht gemessener Leistung (`power_metering`, siehe [Netznutzung am Hausprofil](#netznutzung-am-hausprofil-netznutzung)). Kunden mit Leistungsmessung zahlen in der Übergangszeit einen einheitlichen Satz je kW, ohne 10-kW-Stufe. Ein eigener Eintrag (siehe unten) beginnt deshalb mit dem Start des gestuften leistungsabhängigen Netzentgelts im eigenen Netzbereich.

Earnie rechnet das leistungsabhängige Netzentgelt deshalb nur für Monate, die ein Eintrag des Netzbereichs abdeckt. Vor dem ersten Eintrag fällt keines an, und eine Bezugsgrenze bleibt inaktiv; Monitor und Szenario-Formular sagen dann „Die Grenze bleibt inaktiv bis …“. Fehlt nach dem Start ein Monat, meldet Earnie einen Fehler, statt mit 0 zu rechnen.

**Preise und ihr Status.** Die Sätze je Netzbereich legt die Tarifverordnung (SNE-T-V) fest. Für 2027 nennt sie nur Kärnten, Klagenfurt und Salzburg (BGBl. II Nr. 381/2026, § 5 Abs. 2). Der mitgelieferte Katalog enthält noch **keine** Sätze für das leistungsabhängige Netzentgelt. Wer trotzdem rechnen will, trägt sie in einen eigenen Netzbereich in `user_grid_fees.json` ein (siehe [Eigener Arbeitspreis](#eigener-arbeitspreis-benutzer-netzbereich)), zum Beispiel:

```json
"capacity_charges": [
  {
    "id": "lp_2027",
    "basis": "monthly_peak_15min",
    "min_kw": 2.0,
    "bands": [
      { "up_to_kw": 10, "cent_per_kw_month": 150 },
      { "up_to_kw": null, "cent_per_kw_month": 300 }
    ],
    "valid_from": "2028-01-01",
    "valid_to": null
  }
]
```

Die Zahlen sind Platzhalter. Die Felder bedeuten:

| Feld | Bedeutung |
| --- | --- |
| `id` | Kennung des Eintrags |
| `basis` | Abrechnungsgrundlage: höchste Viertelstunde des Kalendermonats (`monthly_peak_15min`) |
| `min_kw` | Mindestleistung in kW, die immer abgerechnet wird |
| `bands` | Stufen: Satz `cent_per_kw_month` (Cent je kW und Monat, netto) bis zur Leistung `up_to_kw`; `null` heißt ohne Obergrenze. Der höhere Satz gilt nur für den Anteil über der Stufe. |
| `valid_from` / `valid_to` | Gültigkeit; `null` heißt ohne Ende |

- **USt:** Die Sätze sind netto; Earnie rechnet die USt des Bezugstarifs dazu.
- **Status:** Ein eigener Eintrag ohne `status` gilt immer. Katalogeinträge tragen einen Status wie die Zeitregeln: `verordnet` gilt, `entwurf` und `illustrativ` nur, wenn `include_status` am Hausprofil sie einschließt. Ein ausgelassener Eintrag erscheint als Hinweis.
- **Formular:** Das Formular **Eigener Arbeitspreis** bearbeitet die Einträge nicht, behält sie aber beim Speichern.

**Was Earnie damit tut.**

- **Szenario-Explorer:** Er weist den Betrag je Kalendermonat aus, für jede Vergleichsstufe und für die Optimierung ([Tarife und Preise nachrechnen](../referenz/tarife-quellen.md) (auf Englisch)).
- **Monitor:** Er zeigt im laufenden Monat die gemessene Spitze, die abgerechnete Leistung und den Betrag bisher ([Betriebsmodi](../ui/betriebsmodi.md#sunset-2-sunset-seite-monitor)).
- **Bezugsgrenze:** Am Szenario lässt sich eine Grenze für den Netzbezug je Viertelstunde eintragen, dazu eine Sicherheitsmarge ([Konfiguration](overview.md), [Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md)). Der Plan hält den Bezug dann unter Grenze minus Sicherheitsmarge. Ob sich ein Überschreiten in einem Monat lohnen würde, prüft Earnie nicht; die passende Grenze ist selbst zu wählen.

**Empfohlenes Vorgehen.**

1. Im Szenario-Explorer Varianten mit verschiedenen Grenzen vergleichen. Eine enge Grenze kann mehr Strom kosten, als sie beim leistungsabhängigen Netzentgelt spart.
2. Die Grenze im Live-Betrieb auf **Beobachten** stellen. Earnie steuert dann wie ohne Grenze und zeigt auf dem Monitor, wo er eingegriffen hätte und was das gespart hätte.
3. Erst danach auf **Danach planen** umstellen.

**Batterie bei „Danach planen“.** In teuren Viertelstunden deckt die Batterie oft nur einen Teil des Verbrauchs, der Rest kommt aus dem Netz. Das ist beabsichtigt: So ist sie nicht zu früh leer, und der Bezug bleibt unter der Grenze. Earnie ändert dafür in Viertelstunden mit Grenze die Entladegrenze des Wechselrichters. Zwangsladen lädt höchstens so stark, dass der Bezug die Grenze einhält. Der Szenario-Explorer rechnet genauso.

**Ein zuverlässiger Plan, keine Garantie.** Earnie plant jede Viertelstunde so, dass der Bezug unter der Grenze bleibt. Die gemessene Spitze kann trotzdem höher liegen:

- **Keine Regelung innerhalb der Viertelstunde.** Earnie plant einmal je Viertelstunde. Schaltet jemand Herd, Wasserkocher oder Waschmaschine ein, steigt der Bezug, und Earnie reagiert erst mit dem nächsten Plan.
- **Verbrauchsprognose und Messung.** Der Plan rechnet mit einem geschätzten Verbrauch, und Earnie misst den Bezug selbst, nicht mit dem Zähler des Netzbetreibers. Die Sicherheitsmarge, vorbelegt mit 0,5 kW, fängt den üblichen Fehler beider ab, nicht jeden. Ist im Szenario eine kleinere Marge gespeichert, z. B. 0,3 kW, gilt diese; empfohlen ist, sie auf 0,5 kW anzuheben.
- **Plan hält die Grenze nicht.** Reichen Batterie und Verschieben nicht, etwa bei hoher Grundlast, leerer Batterie oder einem Verbraucher, der sein Ziel erreichen muss, nennt der Monitor die Viertelstunden und die Ursache.
- **Ohne Plan keine Grenze.** Im Automatikbetrieb und in Fenstern ohne Optimierung gilt die Grenze nicht; Protokoll und Monitor vermerken das.
- **Einmal überschritten.** Liegt die Spitze des Monats schon über der Grenze, plant Earnie bis zu dieser Spitze, weil sie ohnehin bezahlt wird.
- **Eigene Messung.** Earnie misst die Spitze nach der eigenen Systemuhr ([Betrieb](../einrichtung/betrieb.md)). Maßgeblich ist die Abrechnung des Netzbetreibers.

### Land am Hausprofil

Der Hauskonfigurator speichert unter Standort das Feld `land` (`AT`/`DE`/`CH`). Steht in `house_profiles.json` ein anderer Wert, ist das ein Ladefehler des Hausprofils mit Hinweis auf die erlaubten Werte. Fehlt das Feld, gilt `AT`. Im Szenarienkonfigurator ist der Filter **Land** Pflicht (kein „Alle“); er wird aus dem gewählten Hausprofil vorbelegt.

Optional speichert er daneben die **Region (Feiertage)** als Feld `region`: Bundesland bzw. Kanton für den Feiertagskalender (AT `1` Burgenland … `9` Wien, DE z. B. `BY`, CH z. B. `ZH`). Tarife mit Zeitregeln nach Wochentag oder Feiertag (z. B. Benutzertarife aus Earnie-TarEd, siehe unten) brauchen sie zum Rechnen. Ohne Region gibt es keinen Feiertagskalender. Eine unbekannte Region lehnt Earnie beim Speichern ab.

Die Region schlägt auch den **Netzbereich** vor. Jeder österreichische Katalog-Netzbereich nennt in `grid_fees.json` sein Bundesland (Feld `regions`). Liegt in der gewählten Region genau ein Netzbereich, setzt der Hauskonfigurator ihn beim Wählen der Region; eine Zeile unter dem Netzbereich sagt das. In Österreich gilt das für Burgenland, Niederösterreich, Salzburg und Wien. In Kärnten, Oberösterreich, Steiermark, Tirol und Vorarlberg gibt es zusätzlich ein Stadt- bzw. Talnetz (Klagenfurt, Linz, Graz, Innsbruck, Kleinwalsertal); dort ist der Netzbereich selbst zu wählen.

- Ein gewählter Netzbereich, der in der Region liegt, bleibt stehen, ebenso **Eigener Arbeitspreis**.
- Ein Netzbereich einer anderen Region wird ersetzt, wenn die neue Region eindeutig ist; sonst bleibt er stehen.
- Benutzer-Netzbereiche (`user_grid_fees.json`) haben keine Region und werden nie automatisch gesetzt.
- Hat eine ältere `grid_fees.json` noch kein Feld `regions`, setzt Earnie keinen Netzbereich; er ist dann selbst zu wählen.

## Bezugspreis (Live)

Im Live-Betrieb gilt der Bezugstarif des Ist-Szenarios (`import_tariff_id`). Earnie liest ihn aus `earnie_env/config/tariffs.json` (Vorlage: [`share/config/tariffs.json`](../../share/config/tariffs.json)). Aufschläge stehen **am Tarif-Eintrag** (`settlement_fee_cent_kwh`, `markup_percent`, `vat_percent` / `prices_include_vat`).

Die Preise berechnet die Tarif-Bibliothek [Earnie-TarEd](https://github.com/JochenTCC/Earnie-TarEd), für den Live-Betrieb und den Szenario-Explorer auf dieselbe Weise. Jedes Szenario braucht dafür einen **Bezugs- und einen Einspeisetarif** (Katalog, Benutzertarif oder **Eigener Festpreis**). Ohne Tarif bricht die Berechnung mit einer Meldung ab; Earnie nimmt weder den Tarif des Ist-Szenarios noch einen festen Ersatzwert. Ältere Szenarien mit `k_push_cent` / `feed_in_mode` ohne Einspeisetarif stellt der **Migrations-Wizard** um (Frage je Szenario).

### Marktpreise abrufen

Die Marktpreise (Live) gelten für die Preiszone, die zum Feld `land` des Hausprofils gehört (AT / DE-LU / CH).

- **Zeitraum:** Earnie erwartet Preise bis heute 24:00, ab 12:00 Ortszeit (Day-Ahead-Veröffentlichung) bis morgen 24:00. Spätere Stunden ergänzt die Strategie unter [Fehlende Zukunftspreise](#fehlende-zukunftspreise-live).
- **ENTSO-E:** Mit `ENTSOE_API_TOKEN` in `config/.env` fragt Earnie zuerst die **ENTSO-E Transparency Platform** ab. Für AT und DE-LU kommen meist Viertelstundenpreise, für CH derzeit Stundenpreise.
- **Energy-Charts:** Ohne Token oder wenn ENTSO-E nicht alle Preise liefert, folgt **Energy-Charts** (Fraunhofer).
- **aWATTar:** Danach folgt **aWATTar** mit Stundenpreisen, nur für AT (`api.awattar.at`) und DE (`api.awattar.de`). **CH hat keine dritte Quelle.**
- **Stundenpreise** gelten für alle vier Viertelstunden der Stunde.
- **Cache:** Der letzte Abruf liegt unter `runtime/tared_market/market_<zone>.json`. Ist er vollständig, fragt Earnie keine Quelle. Fehlt etwas, fragt Earnie höchstens alle 10 Minuten erneut nach.
- **Ausfall aller Quellen:** Earnie nimmt die vorhandenen Preise (auch aus dem Cache) und meldet die fehlenden Viertelstunden im Log; die Lücke füllt die Strategie für fehlende Preise. Ohne jeden Preis bricht der Lauf mit „Keine Day-Ahead-Preise“ ab.
- **Land:** Fehlt `land` im Hausprofil, gilt `AT`. Einen unbekannten Wert lehnt Earnie schon beim Laden des Hausprofils ab (siehe [Land am Hausprofil](#land-am-hausprofil)).

### Berechnung

Der **Bezugspreis in Cent/kWh** ergibt sich so:

```
(Marktpreis × (1 + markup_percent/100) + settlement_fee_cent_kwh
  + Netznutzung Arbeitspreis aus Hausprofil, inkl. Zeitregeln
  + Netzverlust und Abgaben je kWh des Netzbereichs)
  × (1 + vat_percent/100)   falls prices_include_vat = false
```

Netznutzung, Netzverlust und Abgaben sind immer Nettopreise. Bei `prices_include_vat = true` addiert Earnie sie deshalb mit USt auf den Brutto-Preis des Lieferanten: `Preis + Netzkosten × (1 + vat_percent/100)`.

`vat_percent` ist an **jedem** Tarif Pflicht (brutto und netto, `0` ist erlaubt); ein Tarif ohne `vat_percent` ist ein Ladefehler. Steht `vat_percent: 0` an einem Brutto-Tarif, warnt Earnie beim Laden und addiert die Netzkosten ohne USt.

| Feld (Spot-Import in tariffs.json) | Bedeutung |
| --- | --- |
| `settlement_fee_cent_kwh` | Fixer Aufschlag des Lieferanten auf den Börsenpreis in Cent/kWh (**nur Spot-Typen**; bei `fixed_cent` und `monthly_table` wirkungslos). Netzkosten gehören nicht hierher, sondern in `netznutzung` am Hausprofil. |
| `markup_percent` | Prozentualer Aufschlag (z. B. 3 ≈ Netzverlust) |
| `vat_percent` / `prices_include_vat` | USt (z. B. 20 % bei `prices_include_vat=false`) |

Das Hausprofil-Objekt `netznutzung` (siehe oben) gilt zusätzlich für **alle** Import-Typen, auch für Fixtarife. Ein Netzbereich mit 0 Cent/kWh (eigener Arbeitspreis `0`) bedeutet, dass keine Netzkosten angesetzt werden. Bei `fixed_cent` und `monthly_table` ist `settlement_fee_cent_kwh` ohne Wirkung; Earnie warnt beim Laden, wenn dort ein Wert ungleich 0 steht.

## Einspeisevergütung (Live)

Im Live-Betrieb gilt der Einspeisetarif des Ist-Szenarios (`export_tariff_id`). Bei Typ `fixed` kommt `k_push_cent` aus dem Tarif-Eintrag in `tariffs.json`. Der Tarif lässt sich im **Szenarienkonfigurator** ändern.

**Eigener Festpreis:** Die Dropdowns Bezug und Einspeise im Szenarienkonfigurator enthalten den Eintrag **Eigener Festpreis**. Earnie speichert die Cent/kWh-Werte am Szenario in `backtesting_scenarios.json` (`user_import_cent_kwh` / `user_export_cent_kwh`, Tarif-ID `__user_fixed__`), also nicht in `tariffs.json`.

- **Bezug:** Lieferanten-Arbeitspreis inkl. USt (wie Katalog-`fixed_cent`). Der Netznutzungs-Arbeitspreis aus dem Hausprofil kommt dazu, mit der Standard-USt des Hausprofil-Landes (AT 20 %, DE 19 %, CH 8,1 %).
- **Einspeise:** eingegebene Vergütung ohne weitere Aufschläge.

> **Hinweis:** Die Vergütung kann sich ändern (z. B. monatlich). Tarif in `tariffs.json` bzw. die gewählte `export_tariff_id` aktuell halten.

<a id="benutzertarife-usertariffsjson"></a>

### Benutzertarife (`user_tariffs.json`)

Eigene Tarife entstehen auf der Seite **Konfiguration → Tarife** (Tarif-Editor von [Earnie-TarEd](https://github.com/JochenTCC/Earnie-TarEd), eingebettet in Earnie; Beschreibung im [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#tarife-benutzertarife)). Sie liegen in `user_tariffs.json` **neben** `tariffs.json` (gleiches Verzeichnis, gleiche Struktur, IDs beginnen mit `user_`). Earnie liest die Datei, wenn sie existiert; fehlt sie, gibt es einfach keine Benutzertarife. Die Datei gehört zum Config-Paket (Export/Import).

- Nach jedem Speichern oder Löschen auf der Seite Tarife prüft Earnie die Tarife einmal (Katalog, Benutzertarife, Netzbereiche, Hausprofile und die Tarif-Verweise der Szenarien) und zeigt Befunde als Fehlermeldung.
- Nutzt ein Szenario einen Benutzertarif, fragt der Editor vor dem Löschen nach und nennt die Szenarien. Nach dem Löschen meldet die Prüfung diese Szenarien, bis dort ein anderer Tarif gewählt ist; Earnie setzt die Auswahl nicht von sich aus zurück.
- Im Szenarienkonfigurator erscheinen Benutzertarife mit dem Zusatz **· Benutzertarif** in den Dropdowns Bezug und Einspeise.
- Zeitregeln (`rules`) sowie Preisunter- und -obergrenze (`price_floor_cent_kwh` / `price_cap_cent_kwh`) gelten je Viertelstunde.
- Earnie-TarEd prüft die Datei streng: ein falsches ID-Präfix, ein unbekanntes Feld oder eine doppelte ID ist ein Ladefehler mit Hinweis auf `user_tariffs.json`. Jeder Benutzertarif braucht wie Katalog-Tarife ein `land` und einen `vat_percent` (`0` erlaubt). Monatspreise (`monthly_rates`) müssen über 0 ct/kWh liegen.
- **Fehlender USt-Satz:** Für Benutzertarife ohne `vat_percent` fragt der Migrations-Wizard den USt-Satz ab. Er schlägt den Standardsatz des Landes vor (AT 20 %, DE 19 %, CH 8,1 %), übernimmt ihn aber nur nach Bestätigung (Schaltfläche **Vorschlag übernehmen** oder eigener Wert).
- **Netz-Grundgebühr (`grid_monthly_fee_eur`):** Die monatliche Netz-Grundgebühr gehört zum Netzbereich. Ein Benutzertarif mit `grid_monthly_fee_eur` ist ein Ladefehler mit Hinweis auf die Migration.
  - Verwenden alle Hausprofile denselben Benutzer-Netzbereich, verschiebt der Migrations-Wizard den Betrag als feste Jahresgebühr (`grid_base_fee`) dorthin. Im Szenario-Explorer zählt sie wie die übrigen festen Beträge des Netzbereichs (siehe [Netznutzungsentgelte](#netznutzungsentgelte-arbeitspreis)).
  - Nutzen die Hausprofile verschiedene Netzbereiche oder einen Katalog-Netzbereich, oder haben mehrere Tarife verschiedene Werte, blockiert der Wizard und nennt die Tarife. Das Feld ist dann von Hand zu entfernen.
- **Teilen mit der Tarifdatenbank:** nur mit eigener Zustimmung auf der Seite *Tarife* (siehe [Benutzer-Handbuch](../user-manual/Benutzer-Handbuch-Earnie.md#tarife-benutzertarife)). Die Antwort steht in `runtime/tariff_share.json`; ohne Zustimmung bekommt der Editor weder Sendeweg noch Serververbindung.

## Planung & Backtesting

Der veröffentlichte Katalog liegt in [`share/config/tariffs.json`](../../share/config/tariffs.json); das Feld `catalog_as_of` nennt seinen Stand. Earnie rechnet mit `earnie_env/config/tariffs.json` und kopiert den Katalog beim ersten Start bei Bedarf dorthin. Szenarien in `backtesting_scenarios.json` verweisen auf `import_tariff_id` und `export_tariff_id` (oder auf `__user_fixed__` mit eigenen Cent-Feldern am Szenario, siehe oben).

**Tarif fehlt im Katalog:** Der Katalog (`tariffs.json` und `grid_fees.json`) enthält nicht alle Tarife und Netzbereiche. Gepflegt werden Korrekturen bestehender Einträge und die Monatswerte der Referenzkurven, neue Tarife und Netzbereiche kommen nicht dazu. Ein fehlender Tarif lässt sich als Benutzertarif auf der Seite *Tarife* anlegen (siehe [Benutzertarife](#benutzertarife-usertariffsjson)), ein fehlender Netzbereich als [Eigener Arbeitspreis](#eigener-arbeitspreis-benutzer-netzbereich).

### Import-Typen

| Typ | Bedeutung |
| --- | --- |
| `fixed_cent` | Fixer Arbeitspreis (`fix_cent_kwh`) + optional Hausprofil-Netznutzung AP |
| `spot_hourly` | EPEX × (1 + `markup_percent`%) + `settlement_fee_cent_kwh` + optional Hausprofil-Netznutzung AP |
| `monthly_table` | Monatstabelle Bezug (`monthly_rates`) + optional Hausprofil-Netznutzung AP |

### Export-Typen

| Typ | Bedeutung |
| --- | --- |
| `fixed` | Konstante Vergütung (`k_push_cent`) |
| `spot_hourly` | EPEX − `feed_in_fee_factor` × \|EPEX\| − `settlement_fee_cent_kwh` + `feed_in_fix_cent` (Faktor/Fix optional, Standard 0) |
| `monthly_table` | Monatskonstante Vergütung (`monthly_rates` am Tarif) |

Beispiel mit Prozentabschlag: Katalog-id `dynamic_epex` (aWATTar SUNNY SPOT) als `spot_hourly` mit `feed_in_fee_factor: 0.19`.

**Abrechnung je Viertelstunde oder je Stunde:** Earnie plant alle Tarife in Viertelstunden, sowohl solche mit Viertelstundenpreisen (z. B. VKW, Tibber) als auch solche mit Stundenpreisen (z. B. aWATTar HOURLY).

- Tarife mit `settlement_mtu: 60min` rechnen mit dem Mittel der vier Viertelstunden der Stunde.
- Liegen nur Stundenpreise vor, gelten sie für alle vier Viertelstunden. Das betrifft CH auf Energy-Charts, aWATTar als Ersatzquelle und die Zeit vor etwa Oktober 2025.
- Bei der Umstellung auf Winterzeit zählen die beiden Stunden um 02:00 Uhr getrennt.

**Ausfall der Preisquellen:** Fallen ENTSO-E und Energy-Charts aus, rechnet Earnie ersatzweise mit den Stundenpreisen von aWATTar und fragt stündlich weiter nach den Viertelstundenpreisen. Cockpit und Monitor zeigen eine Warnung,

- solange für kommende Viertelstunden nur Stundenpreise vorliegen (nur bei Tarifen mit Viertelstundenabrechnung),
- wenn Preise für heute fehlen oder die Preise für morgen um 14:00 Uhr noch nicht da sind,
- wenn keine Quelle Preise liefert; Earnie kann dann nicht neu planen.

**Fehlender Folgemonat:** Fehlt in `monthly_rates` ein Monat, den die Planung braucht (meist der **nächste Kalendermonat**), nutzt Earnie vorübergehend denselben Monat im Vorjahr, sonst den Vormonat, und schreibt eine Warnung ins Log.

- Ein Hinweis in der Sidebar und ein Eingabeformular im **Szenarienkonfigurator** erscheinen in den **letzten zwei Kalendertagen** des Monats, weil die Planung erst dann in den Folgemonat reicht.
- Die Eingabe (Cent/kWh) ergänzt den Monat in `earnie_env/config/tariffs.json`.
- Der neue Wert gilt ab dem nächsten Optimierungslauf von `main.py`; ein Neustart ist nicht nötig.

### Marktzonen (Backtesting)

| Land (`land`) | Zone | Datenquelle (API) |
| --- | --- | --- |
| AT | AT | Energy-Charts (`bzn=AT`) |
| DE | DE-LU | Energy-Charts (`bzn=DE-LU`) |
| CH | CH | Energy-Charts |

Day-Ahead-Daten: [Energy-Charts](https://energy-charts.info) (Fraunhofer ISE), Preise von Bundesnetzagentur | SMARD.de, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

**Plausibilität prüfen** (nach eigenen Änderungen an den Tarifdateien, vor dem Produktivstart oder dem Umzug auf das NAS):

```powershell
python -m scripts.validate_tariffs
```

### Monatspreis (`monthly_table`) – OeMAG / RefMarkt vs. aWATTar-SUNNY

Einspeisetarife mit Monatspreisen tragen **eigene** `monthly_rates`; mit diesen Werten rechnet Earnie. Die Referenzkurven in `tariffs.json` dienen nur der Katalogpflege:

| Feld | Bedeutung |
| --- | --- |
| `oemag_monthly_feed_in_rates` | Gesetzlicher Marktpreis der OeMAG je Monat, mindestens 12 Monate |
| `monthly_float_reference_cent_kwh` | Bezugswert für Tarife, die sich im Verhältnis zum OeMAG-Marktpreis ändern (z. B. 7,15) |
| `econtrol_referenzmarktwert_pv_monthly` | Referenzmarktwert PV der E-Control je Monat (§ 13 EAG), mindestens 12 Monate; Grundlage z. B. für VKW Flex |

Das Feld `monthly_seed` am Tarif nennt, aus welcher Kurve seine Monatswerte im Katalog stammen. So lassen sie sich nachrechnen:

- **OeMAG:** `OeMAG_Monat × arbeitspreis_kwh_cent / monthly_float_reference_cent_kwh − settlement_fee_cent_kwh`. Der Arbeitspreis `arbeitspreis_kwh_cent` steht in `monthly_seed`.
- **Referenzmarktwert:** `RefMarkt_PV − settlement_fee_cent_kwh`

Neue Monatswerte trägt `python -m scripts.update_tariff_curves` ein (siehe [Pflegehinweis](../referenz/oemag-referenzmarktwert.md#maintenance) (auf Englisch)). Rechtliche Abgrenzung OeMAG und Referenzmarktwert: [oemag-referenzmarktwert.md](../referenz/oemag-referenzmarktwert.md) (auf Englisch).

Die Fixwerte von aWATTar SUNNY liegen ebenfalls als `monthly_table` vor (z. B. `monthly_sunny_web_recherche`).

## Fehlende Zukunftspreise (Live)

Börsenpreise stehen nur bis zum Ende des laufenden oder des nächsten Tages fest. Earnie plant oft weiter voraus und braucht auch für diese Stunden einen Preis. Dafür gibt es zwei Strategien:

- **`forecast` (Standard):** Earnie schätzt die fehlenden Preise mit einer Preisprognose.
- **`mirror` (Spiegelung):** Earnie übernimmt den Preis derselben Uhrzeit vom letzten Tag mit bekanntem Preis, höchstens 7 Tage zurück.

**Wann gilt die Schätzung?** Nur für Stunden, für die keine Preisquelle (Cache, ENTSO-E, Energy-Charts, aWATTar) einen Preis liefert. Veröffentlichte Preise haben immer Vorrang. Sobald neue Börsenpreise vorliegen, rechnet Earnie beim nächsten Lauf mit ihnen.

**Woran ist sie zu erkennen?** Chart 1 auf dem Monitor hinterlegt Stunden mit geschätzten Preisen **grün** (siehe [Charts](../ui/charts.md#hintergrundzonen-und-marker)). Im neutralen Bereich davor plant Earnie mit veröffentlichten Preisen.

**Welche Daten nutzt die Prognose?** Wetterprognosen für mehrere Länder Europas und Daten zur Stromerzeugung in Europa, dazu die zuletzt veröffentlichten Börsenpreise. Alle Daten sind öffentlich.

> **Hinweis:** Prognose und Spiegelung sind Schätzungen, keine Garantie. Der spätere Börsenpreis kann deutlich abweichen. Mit den veröffentlichten Preisen ändert sich dann auch der Plan.

### Einstellungen für fehlende Preise

Block `market_prices` in `config.json`:

| Feld | Bedeutung |
| --- | --- |
| `missing_price_strategy` | `forecast` (Standard) oder `mirror` |
| `forecast_model_path` | Pfad zur Modelldatei der Preisprognose (Standard: `share/data/price_model_coefficients.json`). Fehlt die angegebene Datei, nimmt Earnie die mitgelieferte und meldet das im Log. |
| `live_bias_enabled` | Gleicht die Prognose an die zuletzt bekannten Börsenpreise an (`true` / `false`, Standard: `true`) |
| `live_bias_lookback_hours` | Zeitraum bekannter Preise für diesen Abgleich, in Stunden (ganze Zahl ab 1, Standard: `48`) |
| `live_bias_cap_cent_kwh` | Größte Änderung der Prognose durch den Abgleich, in ±Cent/kWh (größer als 0, Standard: `12.0`) |
| `live_bias_seam_hours` | Zahl der letzten Stunden mit bekanntem Preis, an die der Beginn der Prognose anschließt (ganze Zahl ab 1, Standard: `2`) |
| `live_bias_seam_decay_hours` | Dauer in Stunden, über die dieser Anschluss ausläuft; `0` schaltet ihn ab (Standard: `8`) |

Ohne eigene Angabe gelten die Standardwerte. Bei einem Wert außerhalb der genannten Grenzen meldet Earnie einen Fehler, der das Feld nennt.

### Wenn Daten für die Prognose fehlen

- **Wetterdaten nicht abrufbar:** Earnie nutzt die letzte Wetterprognose für die Preisprognose weiter, solange sie weniger als 6 h alt ist und alle gebrauchten Tage enthält, und meldet ihr Alter im Log. Sonst gilt die Spiegelung.
- **Automatische Spiegelung:** Fehlen die Modelldatei oder die Wetter- und Erzeugungsdaten, nutzt Earnie die Spiegelung und meldet das im Log („Preisprognose: …“). Nach einem fehlgeschlagenen Abruf versucht Earnie es nach einer Stunde wieder.
- **Einzelne Länder ohne Daten:** Fehlen die Erzeugungsdaten eines Landes, läuft die Prognose nach Möglichkeit weiter; das Log nennt das Land. Fehlt zu viel, nutzt Earnie die Spiegelung.
- **Höchstens 72 Stunden:** Prognose und Spiegelung füllen höchstens 72 Stunden ab dem ersten fehlenden Börsenpreis. Fehlen mehr, bricht die Preisberechnung mit einer Fehlermeldung ab.
- **Prognose abschalten:** Mit `missing_price_strategy: mirror` ruft Earnie keine Wetter- und Erzeugungsdaten für die Preisprognose ab.

**Datenquellen:** Wetterdaten von [Open-Meteo.com](https://open-meteo.com/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), EU-Stromerzeugung von [Energy-Charts](https://energy-charts.info) (Fraunhofer ISE). Siehe [Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen).

## Historische Preise

Für das **Backtesting** (Szenario-Explorer) legt `scenario_explorer_conf.price_source` die Quelle fest: `api` oder CSV über `path_price`.

- **API:** Mit `api` lädt Earnie Viertelstundenpreise von **Energy-Charts**. Antwortet Energy-Charts nicht und liegt nichts im Cache, bricht der Lauf mit einer Fehlermeldung ab.
- **Cache:** ein Monat pro Datei unter `runtime/tared_market/market_archive/<Zone>/JJJJ-MM.json`. Ein abgeschlossener Monat wird nicht erneut abgefragt; wiederholte Backtests laufen damit ohne Netz. Fehlende Viertelstunden meldet das Log als Warnung.
- **CSV** (`price_source` ≠ `api`): eine Energy-Charts-CSV unter `path_price`, Spalte `Day Ahead Auktion (<Zone>)`.
- **`price_provider`:** Das Feld hat keine Wirkung.
- **Preiszone:** Sie kommt aus dem Bezugstarif des Ist-Szenarios (`market_zone` / `land`), sonst aus `energy_charts_bzn`. Fehlen beide, bricht der Lauf ab.
- **Zeitraum (`price_range`):** Er umfasst 12 Kalendermonate bis zum letzten vollständigen Monat der Verbrauchsdaten (`cons_data`). Ein Monat zählt als vollständig, sobald auch der Tag danach aufgezeichnet ist.

### Monatliche Fixtarife (Backtesting)

Einspeisetarife vom Typ `monthly_table` liefern die Monatswerte (`monthly_rates`) aus `tariffs.json`. Der Live-Betrieb nutzt den Einspeisetarif des Ist-Szenarios.

### Preisreihe exportieren (`export_price_series`)

`scenario_explorer_conf.export_price_series` (Standard: `false`) schreibt bei `true` die Marktpreisreihe des Simulationszeitraums zusätzlich in eine eigene Datei.

- **Inhalt:** die **tarifunabhängigen** Börsenpreise des Laufs (netto Cent/kWh, je Viertelstunde, vor Markup, Netznutzung und USt).
- **Ablage:** `backtesting_prices.csv` im Log-Zielordner (Option `--output-dir` von `python -m scripts.run_backtesting`, Standard `.`), referenziert in `backtesting_log.json` als `price_series_file`.
- **Unterschied zu `backtesting.csv`:** Diese Datei gilt pro Szenario und enthält die fertigen Preise für Bezug (`k_act`) und Einspeisung (`k_push_act`). Die Preisreihe enthält dagegen die reinen Marktpreise, gemeinsam für **alle** Szenarien eines Laufs.
- **Zweck:** Weiterverwendung ohne erneuten Energy-Charts-Abruf, z. B. für externe Einsparpotenzial-Rechnungen.
