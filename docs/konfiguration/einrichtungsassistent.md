# Einrichtungsassistent

Die Seite **Konfiguration → Einrichtung** legt ein Haus für die Was-wäre-wenn-Analyse an, ohne dass Sie Earnies Datenmodell kennen müssen. Der Assistent fragt nach dem, was Sie über Ihr Haus wissen, leitet daraus Hausprofil, Komponenten, Ist-Szenario und Vergleichsszenarien ab und zeigt jeden Wert mit seiner Herkunft. Gespeichert wird erst, wenn Sie den Vorschlag übernehmen; **Jetzt rechnen** startet danach das erste Ergebnis im Szenario-Explorer.

Solange noch kein Hausprofil existiert, öffnet Earnie die Einrichtung als Startseite. Das gilt für die Online-Demo und für Installationen ohne Live-Betrieb; mit Live-Betrieb (`live_environment`) beginnt Earnie beim **Smarthome-Backend**.

## Ablauf

Oben zeigt eine Zeile die Schritte; ein Häkchen heißt, dass der Schritt vollständig ist. Mit **Weiter** und **Zurück** wechseln Sie die Schritte. Dabei speichert Earnie Ihre Antworten, Sie können die Seite also verlassen und später weitermachen.

| Schritt | Fragen | Pflicht |
| --- | --- | --- |
| 1 Haus | Land, Ort (Suche), Position auf der Karte oder Koordinaten, Netzbetreiber bzw. Netzbereich | Land, Koordinaten, Netzbereich |
| 2 Haushalt | Personen im Haushalt, Jahresverbrauch insgesamt, ob werktags tagsüber jemand zu Hause ist | Personen; die Anwesenheit, sobald ein Gerät angekreuzt ist |
| 3 Geräte | Waschmaschine, Wäschetrockner, Geschirrspüler: vorhanden? Effizienzklasse A–G oder „weiß ich nicht“ und dann das Alter | Klasse bzw. Alter je angekreuztem Gerät |
| 4 E-Auto | E-Auto, das zu Hause lädt, ja/nein; Größe (Kleinwagen, Kompaktklasse, SUV / Mittelklasse, Van / Bus) oder eigene Werte für Akku und Verbrauch; Strecke an einem Werktag und an einem Wochenendtag; werktags weg ab und zurück um (Uhrzeit, volle Stunden); Laden an Haushaltssteckdose oder Wallbox 3,7 / 11 / 22 kW | ja/nein; mit E-Auto alle Angaben |
| 5 Heizung | Wärmequelle (Wärmepumpe Luft, Erdreich oder Grundwasser, Stromdirektheizung, Gas, Öl, Pellets, Stückholz, Fernwärme) oder „nicht betrachten“; beheizte Wohnfläche; Zustand des Gebäudes; Heizleistung, falls bekannt | Wärmequelle oder „nicht betrachten“; sonst Wohnfläche und Zustand |
| 6 PV und Batterie | PV-Anlage ja/nein/planen; je PV-Feld Leistung in kWp, Ausrichtung (Himmelsrichtung oder Winkel), Dachneigung; Batterie ja/nein/planen, nutzbare Kapazität in kWh | Leistung und Kapazität, wenn vorhanden; bei „planen“ Ausrichtung und Dachneigung, Leistung und Kapazität dürfen leer bleiben |
| 7 Strom | Stromtarif (Bezug), Einspeisetarif (nur mit vorhandener oder geplanter PV-Anlage); jeweils aus der Tarifliste oder als eigener Festpreis | beide |
| 8 Vorschlag | Vorschlag prüfen und **Übernehmen** | |

### Ort suchen

Geben Sie den Ortsnamen ein, klicken Sie **Suchen** und wählen Sie einen Treffer. Earnie übernimmt Koordinaten, Zeitzone und das Bundesland bzw. den Kanton (für die Feiertage) und zeigt die Position auf einer Karte.

Das Haus lässt sich auf der Karte genau markieren: Karte mit der Maus oder dem Finger verschieben, mit **+** und **−** (auch Strg + Mausrad oder zwei Finger) vergrößern und auf das Haus klicken. Earnie trägt die Koordinaten der Markierung ein. Breiten- und Längengrad lassen sich auch von Hand ändern.

- Die Suche findet Orte und manche Postleitzahlen, aber keine Straßenadressen. Wählen Sie den Ort und markieren Sie das Haus danach auf der Karte.
- Für die Suche sendet Earnie nur den Suchtext und das Land an den Ortsdienst von [Open-Meteo](https://open-meteo.com/). Die Kartenbilder lädt der Browser von [OpenStreetMap](https://www.openstreetmap.org/copyright); der Dienst sieht dabei Ihre IP-Adresse und den gezeigten Ausschnitt, also ungefähr, wo Ihr Haus liegt, aber nicht den genauen Punkt. Ihre übrigen Antworten schickt der Assistent an keinen der beiden Dienste.
- Die Ortsdaten stammen von [GeoNames](https://www.geonames.org/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)), siehe [Datenquellen und Lizenzen](../user-manual/Benutzer-Handbuch-Earnie.md#datenquellen-und-lizenzen).
- Ist der Dienst nicht erreichbar, zeigt der Schritt eine Fehlermeldung. Geben Sie dann Breiten- und Längengrad von Hand ein. Earnie setzt nie eine Standard-Position ein.

### PV-Felder

Jede Dachfläche mit eigener Ausrichtung oder Neigung ist ein PV-Feld; die Felder sind nummeriert. Sobald ein Feld vollständig ist, fragt der Schritt nach einem weiteren (**PV-Feld 2 hinzufügen**). Bei mehreren Feldern steht an jedem Feld ein Knopf zum Entfernen.

Die Ausrichtung ist eine Himmelsrichtung oder mit **eigener Winkel** eine Gradzahl: 0° = Süd, −90° = Ost, 90° = West, wie im Hauskonfigurator. Aus einem Kompasswert ergibt sie sich durch Abziehen von 180, zum Beispiel 210° auf dem Kompass = 30°.

### Netzbetreiber

Der Netzbereich bestimmt das Netzentgelt. Für Österreich wählen Sie den Bereich aus der Liste. Fehlt Ihr Netzbetreiber, oder kennt Earnie für Ihr Land keine Netzbereiche (derzeit Deutschland und Schweiz), wählen Sie **Eigenes Netzentgelt (Arbeitspreis)** und tragen den Arbeitspreis in Cent/kWh von der Stromrechnung ein. Earnie legt daraus einen eigenen Netzbereich des Hausprofils an, wie das Feld **Eigener Arbeitspreis** im Hauskonfigurator.

## Vorschlag

Der letzte Schritt zeigt je Thema eine Karte mit allen abgeleiteten Werten und deren Herkunft:

| Herkunft | Bedeutung |
| --- | --- |
| **Ihre Angabe** | Wert aus Ihrer Antwort |
| **Typ-Vorgabe** | üblicher Wert, z. B. die Dachneigung „normal“ = 35° oder der Wirkungsgrad des Wechselrichters |
| **berechnet** | aus Ihren Antworten berechnet; die Erklärung nennt die Rechnung |

Mit **Antworten ändern** springen Sie zum Schritt der Karte zurück. Fehlen noch Antworten, nennt der Vorschlag sie mit einem Knopf **Ergänzen** je Schritt.

So leitet der Assistent die Werte ab:

- **Jahresverbrauch:** der ganze Strom im Haus, auch für Wärmepumpe und E-Auto. Zählen Sie einen eigenen Wärmepumpenzähler und selbst verbrauchten PV-Strom dazu. Ohne Angabe nimmt Earnie den Richtwert für die Haushaltsgröße (1 Person 1.700, 2 Personen 3.400, 3 Personen 4.200, ab 4 Personen 4.700 kWh im Jahr, Haushaltsstrom ohne Heizung) und zählt den Strom für E-Auto und Heizung dazu. Bei „nicht betrachten“ fehlt der Heizstrom darin; tragen Sie den Verbrauch dann selbst ein. Weicht Ihr Wert um mehr als 40 % vom Richtwert ab, weist die Karte darauf hin; der Wert bleibt, wie Sie ihn angegeben haben.
- **Geräte:** je angekreuztem Gerät ein allgemeiner Verbraucher, den Earnie im Szenario-Explorer verschieben darf (im Live-Betrieb noch nicht). Der Strom je Lauf kommt aus der Effizienzklasse (ohne Klasse aus dem Alter: neu = Klasse B, bis 10 Jahre = D, älter = F), die Läufe pro Woche aus der Zahl der Personen, Startzeit und Verschiebefenster aus der Anwesenheit tagsüber; ein Lauf dauert 2 Stunden. Der Jahresverbrauch eines Geräts ist Strom je Lauf × Läufe pro Woche × 52. Brauchen Geräte, E-Auto und Heizung zusammen mehr, als der Jahresverbrauch hergibt, zeigt der Vorschlag den Widerspruch und **Übernehmen** bleibt gesperrt, bis Sie eine Antwort ändern; Earnie kürzt nichts.
- **E-Auto:** ein E-Auto mit einer Wallbox (bei der Haushaltssteckdose eine Wallbox mit 10 A einphasig). Akku und Verbrauch kommen aus der Größe oder aus Ihren Werten. Aus der Strecke berechnet Earnie, mit wie viel Prozent das Auto heimkommt: Ladeziel 80 % minus Strecke × Verbrauch ÷ Akku. Beispiel Kompaktklasse (60 kWh, 16,4 kWh/100 km) mit 40 km: 80 % − 10,9 % = 69,1 %. Werktags darf Earnie von „zurück um“ bis „weg ab“ laden (nur volle Stunden: 07:30 Uhr Abfahrt als 07:00, 16:30 Uhr Rückkehr als 17:00 angeben), am Wochenende von 14 bis 9 Uhr. Phasen und Stromstärke kommen aus dem Anschluss (3,7 kW einphasig 16 A, 11 kW dreiphasig 16 A, 22 kW dreiphasig 32 A), die Ladeverluste aus Messungen des ADAC (Steckdose 14,2 %, 3,7 kW 9,4 %, 11 und 22 kW 6,9 %). Braucht eine Strecke mehr, als der Akku zwischen 80 % und 10 % hergibt, zeigt der Schritt die Zahlen und **Übernehmen** bleibt gesperrt; Laden unterwegs bildet Earnie nicht ab.
- **Heizung:** ein Heizsystem „Heizung“ mit Ihrer Wärmequelle im Hausprofil (Gruppe **Heizung**); im Hausprofil ist **Heizung betrachten** eingeschaltet, Wohnfläche und Gebäudeklasse sind gesetzt. Der Zustand bestimmt die Gebäudeklasse und den Wärmebedarf je m²: Passivhaus = Klasse 1 (15 kWh/m² im Jahr), Neubau oder umfassend saniert = 2 (45), Bestand teilweise saniert = 3 (80), Altbau unsaniert = 4 (130). Dazu kommt Warmwasser mit 2 kWh je Person und Tag. Beispiel: 140 m² Bestand, 3 Personen = 11.200 + 2.184 = 13.384 kWh Wärme im Jahr; eine Luft-Wärmepumpe (Jahresarbeitszahl 3,5) braucht dafür etwa 3.824 kWh Strom. Ohne Ihre Heizleistung schätzt Earnie sie aus der Heizwärme geteilt durch die Vollbenutzungsstunden: rund 1.000 Stunden im Jahr für Passivhaus und Neubau, rund 1.800 Stunden für Bestand und Altbau (Werte nach nPro, die sich auf den Leitfaden Energienutzungsplan Bayern und den Recknagel stützen). Im Beispiel 11.200 ÷ 1.800 = 6,2, aufgerundet 6,5 kW. Das ist ein Überschlag; tragen Sie die Heizleistung vom Typenschild oder aus der Heizlastberechnung ein, wenn Sie sie kennen. Der Vorschlag rechnet ohne Wetter; der Szenario-Explorer rechnet den Wärmebedarf mit dem Wetter am Ort. Gas, Öl, Pellets, Stückholz und Fernwärme brauchen keinen Strom und zählen nicht zum Jahresverbrauch.
- **Bei Abwesenheit:** Geräte und E-Auto pausieren, solange im [Cockpit](../ui/cockpit.md#abwesenheit) eine Reise läuft oder das Smarthome Abwesenheit meldet. Der Vorschlag zeigt das je Gerät. Ändern lässt es sich im Hauskonfigurator beim Verbraucher („Inaktiv wenn abwesend“). Die Heizung senkt Earnie nur ab, wenn das dort in der Gruppe **Abwesenheit** eingeschaltet ist.
- **Bezeichnung des Hauses:** „Haus“ und der Ortsname, ohne Ortssuche „Mein Haus“.
- **PV-Anlage:** je Angabe ein PV-Feld (**PV-Feld 1**, **PV-Feld 2** …) mit Ihrer Leistung, der Ausrichtung (Süd = 0°, Ost = −90°, West = 90° oder Ihr Winkel) und der Neigung (flach 10°, normal 35°, steil 50° oder Ihr Winkel).
- **Batterie:** Ihre nutzbare Kapazität; Lade- und Entladeleistung = Kapazität × 0,5 (z. B. 5 kW bei 10 kWh), Ladebereich 10–100 %, Wirkungsgrad 95 %. Batterieverschleiß rechnet der Assistent nicht ein; im Hauskonfigurator können Sie ihn mit Ersatzkosten und Zyklenzahl einschalten.
- **Wechselrichter:** einer für PV und Batterie. Seine AC-Leistung ist der größere Wert aus der Summe der PV-Leistung ÷ 1,1 und der Entladeleistung der Batterie; Wirkungsgrad 97 %.
- **Strom:** die gewählten Tarife oder Ihre Festpreise. Ohne PV-Anlage speist das Haus nichts ein; der Einspeisetarif im Ist-Szenario ist dann ein Festpreis von 0 Cent/kWh.
- **Geplante PV-Anlage oder Batterie („planen“):** Earnie legt sie als eigene Komponente mit „(geplant)“ im Namen an und rechnet sie nur in einem Vergleichsszenario, nicht im Ist-Szenario. Ohne Ihre Angabe kommt die Größe aus einer Faustformel (bei PV nur mit einem einzigen Feld; bei mehreren braucht jedes seine Leistung): PV 1,5 kWp je 1.000 kWh Jahresverbrauch (auf 0,5 kWp aufgerundet), Batterie 1 kWh je 1.000 kWh Jahresverbrauch (auf ganze kWh abgerundet), höchstens 1,5 kWh je kWp PV. Die HTW Berlin empfiehlt PV mit mindestens 0,5 kW und eine Batterie mit höchstens 1,5 kWh je 1.000 kWh Jahresverbrauch und höchstens 1,5 kWh je kW PV; die Faustformel liegt innerhalb dieser Grenzen, die Faktoren 1,5 und 1 selbst sind Annahmen von Earnie.
- **Vergleichsszenarien:** „Mit PV … kWp“ (Ist-Szenario plus geplante PV-Anlage mit Ihrem Einspeisetarif), „Mit Batterie … kWh“ (plus geplante Batterie, bei geplanter PV auch mit ihr) und, wenn Ihr Bezugstarif ein Festpreis ist, „Mit dynamischem Tarif“ (Ist-Szenario mit einem stündlichen Börsentarif Ihres Landes: Österreich aWATTar HOURLY, Deutschland Tibber Dynamic, Schweiz EKZ Dynamischer Tarif). Die Karte **Szenarien** im Vorschlag listet sie.

Die Typ-Vorgaben stehen mit ihren Quellen in `share/config/setup_type_defaults.json`.

Woher die Gerätewerte kommen:

- **Strom je Lauf:** Waschmaschine (7 kg) und Geschirrspüler (13 Maßgedecke) aus den Klassengrenzen und Bezugswerten der EU-Energielabel (Verordnungen 2019/2014 und 2019/2017), jeweils für die Mitte der Klasse im Eco-Programm. Beispiel: Waschmaschine Klasse C 0,56 kWh, Geschirrspüler Klasse D 0,79 kWh. Wäschetrockner (8 kg): Klassengrenzen der Verordnung 2023/2534, verankert an den Werten der EU-Kommission (Wärmepumpentrockner etwa 1,0 kWh, Kondenstrockner mit Heizstab 2,7 kWh je Lauf).
- **Läufe pro Woche:** Waschen nach den Zahlen des IKW für Deutschland (90 Wäschen pro Person und Jahr, in kleinen Haushalten mehr pro Person); Geschirrspüler und Trockner nach den mittleren Läufen pro Gerät in der EU (220 bzw. 107 im Jahr), auf die Haushaltsgröße verteilt.
- **Annahmen von Earnie ohne Quelle:** Laufdauer 2 Stunden, Klasse aus dem Alter, Startzeiten und Verschiebefenster.

Die Werte und Quellen stehen in `share/config/setup_type_defaults.json`. Im Alltag liegt der Verbrauch oft über dem Eco-Programm; wählen Sie im Zweifel die schlechtere Klasse.

Woher die E-Auto-Werte kommen: Akku und Verbrauch je Größe sind die Mediane der aktuellen ADAC-Tests (Stand 11/2026) mit nutzbarem Akku; der ADAC-Verbrauch enthält die Ladeverluste an der Wallbox, Earnie rechnet ihn auf den Verbrauch aus dem Akku um (× 0,931). Für „Van / Bus“ gibt es nur ein getestetes Modell. Ohne Quelle sind Ladeziel 80 %, Rest mindestens 10 %, die Zeiten am Wochenende und das Laden des Autos mit 11 kW (dreiphasig 16 A).

> **Hinweis:** Mit „nicht betrachten“ rechnet Earnie ohne Heizung; heizen Sie mit Strom, steckt dieser Strom dann im Jahresverbrauch als Grundlast. Ein zweites E-Auto, einen Heizstab oder einen Wärmespeicher legen Sie im [Hauskonfigurator](../user-manual/Benutzer-Handbuch-Earnie.md#hauskonfigurator) an.

## Übernehmen

**Übernehmen** schreibt in einem Schritt:

- das Hausprofil mit den Geräten, dem E-Auto und der Heizung (`house_profiles.json`),
- Wechselrichter, PV-Felder, Batterie, Wallbox und Heizsystem, soweit vorhanden (`components.json`),
- das Ist-Szenario mit Hausprofil, Komponenten und Tarifen (`backtesting_scenarios.json`),
- die Vergleichsszenarien (`backtesting_scenarios.json`),
- bei eigenem Netzentgelt den eigenen Netzbereich (`user_grid_fees.json`).

Scheitert ein Teil, bleibt alles wie vorher und die Seite zeigt die Meldung. Alle Werte lassen sich im Hauskonfigurator und im Szenarienkonfigurator ändern.

## Erstes Ergebnis

Nach dem Übernehmen zeigt die Seite **Jetzt rechnen**. Der Knopf wechselt in den **Szenario-Explorer**, erzeugt dort die Verbrauchsdaten aus dem Hausprofil (dafür lädt Earnie Klimadaten von Open-Meteo) und rechnet das Ist-Szenario und alle Vergleichsszenarien über den Standardzeitraum, mit den Voreinstellungen der Seite. Das dauert je nach Rechner einige Minuten; der Fortschritt erscheint im Szenario-Explorer. Schlägt die Erzeugung der Verbrauchsdaten fehl, zeigt der Szenario-Explorer die Meldung und rechnet nicht. Läuft im Szenario-Explorer schon eine Berechnung, startet das erste Ergebnis nicht; nach deren Ende rechnen Sie mit dem Startknopf des Szenario-Explorers neu.

Darunter steht die Liste **So wird das Ergebnis genauer**: gemessenen Verbrauch hochladen, Heizung anlegen, Batterie, Wechselrichter und PV genauer beschreiben, Geräte und E-Auto prüfen, jeweils mit dem Ort im Hauskonfigurator.

Der Assistent ändert nur, was er selbst angelegt hat. Verweist das Ist-Szenario schon auf ein Hausprofil, eine Batterie oder ein PV-Feld, die nicht vom Assistenten stammen, übernimmt er nichts und nennt die Objekte; das Ist-Szenario ändern Sie dann im Szenarienkonfigurator.

## Antworten wieder öffnen

Die Antworten liegen in `setup_assistant.json` neben `house_profiles.json` und sind Teil des Konfigurationspakets unter **Sichern & Übertragen** (siehe [Speichern / Laden](speichern-laden.md)). Öffnen Sie die Einrichtung erneut, zeigt sie Ihre Antworten und den Vorschlag. Unter dem Vorschlag steht **Was sich beim erneuten Übernehmen ändert**: je Objekt des Assistenten, ob es neu ist, entfernt wird oder welche Felder sich ändern (mit altem und neuem Wert). Erneutes **Übernehmen** ersetzt die Objekte, die der Assistent angelegt hat, auch seine Vergleichsszenarien; haben Sie z. B. die Batterie auf „nein“ gestellt oder ein Gerät abgewählt, entfernt er seine Batterie, Wallbox, geplante Anlage, sein Vergleichsszenario bzw. das Gerät wieder. Eigene Szenarien aus dem Szenarienkonfigurator bleiben; verwendet eines davon eine Komponente, die der Assistent entfernen würde, übernimmt er nichts und nennt das Szenario. Im Hausprofil ersetzt er nur seine eigenen Angaben (Bezeichnung, Ort, Personen, Jahresverbrauch, Netzbereich) und seine Geräte samt E-Auto und Heizung; Verbraucher und Einstellungen, die Sie im Hauskonfigurator ergänzt haben, bleiben. Gibt es im Hausprofil schon eine Heizung aus dem Hauskonfigurator, übernimmt der Assistent keine eigene Heizung und nennt sie; mit „nicht betrachten“ lässt er sie, wie sie ist. Änderungen an den Objekten des Assistenten selbst überschreibt er dabei.
