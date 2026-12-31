# Cockpit

Das Cockpit unter **Betrieb → Cockpit** ist die Alltagsansicht für den Haushalt. Es zeigt in einfachen Worten, was Earnie gerade tut, was es vorhat und was es gespart hat. Auch die Alltagswünsche lassen sich hier einstellen, z. B. wann das Auto geladen sein soll. Die ausführliche Ansicht mit allen Charts ist der [Monitor](betriebsmodi.md#sunset-2-sunset-seite-monitor).

![Cockpit mit dem Beispielhaus](../assets/Cockpit-Ueberblick.png)

*Das Cockpit mit dem Beispielhaus: oben der Satz zur Lage, darunter das Bild „Energie gerade“.*

## Aufbau der Seite

Die Karten stehen untereinander, am Handy in einer Spalte:

| Karte | Inhalt |
|-------|--------|
| **Seitentitel** | Ersparnis mit Earnie insgesamt, darunter der Beginn der Zählung |
| **Satz zur Lage** | was Earnie gerade tut und warum, siehe [Was Earnie gerade tut](#was-earnie-gerade-tut) |
| **Energie gerade** | Bild der Anlage mit den gemessenen Leistungen, siehe [Energie gerade](#energie-gerade) |
| **🚗 je E-Auto** | Stecker, Ladestand, Reichweite und die Eingaben zum Laden, siehe [E-Auto laden](#e-auto-laden) |
| **🏖️ Abwesenheit** | Schalter für Reisen, siehe [Abwesenheit](#abwesenheit) |
| **So plant Earnie** | nächste Schritte, Preis und Sonne, siehe [So plant Earnie](#so-plant-earnie) |
| **💶 Mit Earnie gespart** | Verlauf der Ersparnis zum Aufklappen, siehe [Ersparnis](#ersparnis) |

Fehlt ein Gerät im Haus, fehlt auch seine Karte. „So plant Earnie“ fehlt, solange es keinen aktuellen Plan gibt. Der Link **Zum Monitor** am Ende der Seite führt zu allen Charts.

Die offene Seite aktualisiert sich von selbst:

- Der Satz zur Lage, „Energie gerade“ und die Zeile zum E-Auto erneuern sich alle 10 Sekunden (`ui.fragment_refresh_status_sec` in `config.json`).
- „So plant Earnie“ erneuert sich jede Minute (`ui.fragment_refresh_charts_sec`).
- Begonnene Eingaben bleiben dabei stehen.

Andere Zeiten gelten nach einem Neustart der Oberfläche. Das Smarthome sendet seine Werte in Abständen, deshalb folgt das Bild einer Änderung im Haus mit einigen Sekunden Verzögerung.

## Was Earnie gerade tut

Die oberste Karte beschreibt die Lage in einem Satz und nennt den Grund. Die Angaben zum aktuellen Stromfluss beruhen auf denselben Messwerten wie „Energie gerade“, Preise und spätere Schritte auf dem Plan.

| Beispiel | Bedeutung |
|----------|-----------|
| „Die Sonne lädt gerade die Batterie.“ | Die PV liefert mehr, als das Haus braucht. |
| „Earnie lädt die Batterie mit günstigem Netzstrom.“ | Der Strom ist jetzt günstiger als später. |
| „Earnie hält die Batterie für später voll.“ | Die Batterie gibt nichts ab, weil der Strom später teurer ist oder dringender gebraucht wird. |
| „Die Batterie versorgt gerade das Haus.“ | Earnie vermeidet damit Strom aus dem Netz. |
| „Das Auto lädt ab 2 Uhr.“ | Earnie wartet auf günstigeren Strom oder auf Sonne. |
| „Das Haus nimmt gerade Strom aus dem Netz.“ | Es gibt gerade nichts zu verschieben. |

Unter dem Satz steht, wann der Plan entstanden ist und ob Earnie die Anlage erreicht („● verbunden“). Meldungen wie „Earnie hat noch keinen aktuellen Plan.“ erklärt der Abschnitt [Wenn etwas nicht stimmt](#wenn-etwas-nicht-stimmt).

## Energie gerade

![Energie gerade](../assets/Cockpit-Energie-gerade.png)

*Energie gerade im Beispielhaus: oben die PV, in der Mitte Haus und Batterie, unten die Verbraucher, abgesetzt das Stromnetz.*

### Das Bild lesen

- **Linien:** Sie bewegen sich in die Richtung, in die der Strom fließt. Je dicker die Linie, desto mehr Leistung. Eine dünne Linie heißt, dass gerade nichts fließt.
- **Farbe:** Sie zeigt die Hauptquelle: Gelb steht für Sonne, Grün für Batterie, Weiß für Netz.
- **Zahlen:** Unter 1 kW steht die Leistung in Watt, darüber in Kilowatt (847 W, 2,34 kW, 11,5 kW). Unter 50 W steht bei PV und Geräten „aus“ und beim Stromnetz „Pause“.
- **Animation:** Sind die Animationseffekte im Betriebssystem ausgeschaltet, steht das Bild still.

### Die Felder

- **Himmel:** Links oben steht das Wetter aus der Prognose. Bei klarem Himmel (unter 25 % Bewölkung) erscheint die Sonne, bei wechselndem Wetter die Sonne mit Wolke, bei trübem Wetter (ab 80 %) erscheinen Wolken. Nachts ersetzt der Mond die Sonne. Eine kleine Sonne oder ein kleiner Mond allein heißt, dass Earnie die Bewölkung gerade nicht kennt.
- **Außentemperatur:** Sie kommt vom Außenfühler (`sens_temperature_outside`), sonst aus der Wetterprognose. Die Quelle zeigt der Hinweis beim Zeigen mit der Maus. Ohne beide Werte fehlt die Anzeige.
- **PV:** Zwei oder drei PV-Felder erscheinen einzeln, wenn jedes einen Messwert hat und die Summe bis auf 10 % zur gesamten PV-Leistung passt. Sonst steht dort ein Feld „PV“ mit der Summe.
- **Haus:** Das Feld zeigt den Verbrauch ohne die Geräte mit eigenem Messwert. Earnie errechnet ihn aus den übrigen Zahlen im Bild. Durch Rundung und Messfehler kann die Summe abweichen, bei sehr kleinem Verbrauch um rund 150 W.
- **Batterie:** Fünf Balken zeigen den Ladestand. Beim Laden blinkt der nächste Balken, beim Entladen der oberste gefüllte. Bis 100 W steht dort „wartet“ mit 0 W, weil die Batterie so viel oft schon für sich selbst braucht. Bei mehreren Batterien steht die Leistung für alle zusammen, und kein Balken blinkt.
- **E-Auto:** Das Feld nennt auch den Ladestand, wenn Earnie ihn lesen kann. Ohne angestecktes Auto steht dort eine freie Wallbox, ohne Stecker-Signal immer das Auto. Können Autos an verschiedenen Wallboxen laden, hat jede Wallbox ein Feld. „Auto ?“ heißt, dass Earnie das angesteckte Auto noch nicht erkannt hat.
- **Weitere Verbraucher:** Ab dem sechsten Verbraucher fasst das fünfte Feld die übrigen unter „Weitere“ zusammen.

### Stromnetz und Preise

Über dem Stromnetz stehen die Preise je kWh aus dem Plan:

- „→“ ist der Preis für den Bezug mit Netzentgelt und Mehrwertsteuer.
- „←“ ist der Preis für die Einspeisung.
- Die Farbe bewertet den Preis im Vergleich der nächsten 24 Stunden: **Grün** ist günstig für den Haushalt, **Gelb** mittel, **Rot** ungünstig. Bei einem Festpreis sind die Preise gelb.

Fließt Strom, nennt das Feld auch den Betrag pro Stunde bei der jetzigen Leistung: „−“ für Kosten, „+“ für Erlös. Unter dem Bild steht dasselbe als Satz. Ohne aktuellen Plan fehlen Preise und Betrag.

### Namen der Geräte

PV-Felder und Verbraucher tragen ihre Bezeichnung aus dem Hauskonfigurator. Ist sie zu lang für das Feld, lässt Earnie zuerst die Wörter weg, die auch ein anderer Name enthält. Aus „PV-Anlage Dach Süd“ und „PV-Anlage Dach Nord“ werden „Süd“ und „Nord“. Reicht das nicht, kürzt Earnie mit „…“. Die vollen Namen stehen in der Zeile unter dem Bild.

Der Name einer Batterie steht im Hinweis beim Zeigen mit der Maus, bei mehreren Batterien auch in der Zeile unter dem Bild.

### „kein Wert“, „ca.“ und „unklar“

- **„kein Wert“:** Das Gerät hat keinen eigenen Messwert. Sein Verbrauch steckt beim Haus.
- **„ca.“ beim Stromnetz:** Der Netzzähler hinkt den Geräten gerade hinterher. Earnie berechnet das Netz deshalb für höchstens zwei Minuten aus den Geräten und dem letzten passenden Wert fürs Haus. Liefert in dieser Zeit die Batterie den Strom und kommt auch ihr Messwert verspätet, ist der berechnete Wert zu hoch.
- **Haus „unklar“:** Die Geräte melden mehr Leistung, als im Haus ankommt. Kurz nach dem Öffnen der Seite ist das normal. Bleibt es so stehen, stimmt wahrscheinlich ein Messwert oder seine Zuordnung nicht.

## E-Auto laden

![Eingaben zum E-Auto](../assets/Cockpit-E-Auto.png)

*Die Karte eines E-Autos mit den Eingaben für die nächste Ladung.*

Die erste Zeile zeigt, ob das Auto angeschlossen ist, wie voll es ist und wie weit es ungefähr kommt. Die Reichweite schätzt Earnie mit 18 kWh je 100 km.

### Einmalige Wünsche

Diese Eingaben gelten nur bis zur nächsten Fertig-Zeit, danach gilt wieder der Wochenplan.

| Eingabe | Wirkung |
|---------|---------|
| **Fertig um** | Bis zu dieser Uhrzeit soll das Auto geladen sein. |
| **Ladeziel (%)** | Bis zu diesem Ladestand lädt Earnie. |
| **⚡ Jetzt laden** | Das Auto lädt sofort bis zum Ladeziel, ohne auf günstigen Strom zu warten. Abstecken beendet die Eingabe nicht. |
| **Ausnahmen beenden** | Es gelten wieder die Werte aus dem Smarthome bzw. dem Hausprofil. |

Nach dem Ausschalten von **Jetzt laden** lädt das Auto nur weiter, wenn der neue Plan es gerade vorsieht.

> **Hinweis:** **Jetzt laden** braucht ein bekanntes Ladeziel und eine Zeit bei **Fertig um**, denn bis dahin gilt die Eingabe.

Manche Smarthomes geben einen Mindestladestand vor, bis zu dem das Auto immer sofort lädt. Liegt er unter dem Ladeziel, bleibt der Schalter aus. Darunter steht dann z. B. „Bis mindestens 15 % lädt Earnie immer sofort“. Nach dem Ausschalten von **Jetzt laden** gilt dieser Mindestladestand wieder.

### Jede Woche

**📅 Jede Woche (Hausprofil)** öffnet den dauerhaften Ladeplan mit den Zeilen **Werktage (Mo–Fr)** und **Wochenende (Sa–So)**:

- Der Schalter legt fest, ob das Auto an diesen Tagen lädt. Mindestens eine der beiden Zeilen braucht einen Ladeplan.
- **Fertig um** ist hier eine volle Stunde.
- Wie voll das Auto wird, bestimmt das **Ladeziel**, nicht der Wochenplan.

Earnie speichert eine Änderung sofort im Hausprofil. Sie erscheint auch im Hauskonfigurator (E-Auto → Ladeplan). Nach dem Wiedereinschalten einer Zeile gilt ihr letzter Plan, nach einem Neuladen der Seite die Vorgabe.

Unter jeder eingeschalteten Zeile stehen Ankunft und **Rest-SOC**. Fehlt der Rest-SOC im Hauskonfigurator, steht dort „Kein tägliches Laden an diesem Tagtyp“. Der Rest-SOC ist der Ladestand, mit dem das Auto voraussichtlich heimkommt. Damit schätzt Earnie den Bedarf, solange das Auto weg oder sein Ladestand unbekannt ist. Ist das Auto angesteckt und sein Ladestand bekannt, zählt der gemessene Wert. Ankunft und Rest-SOC lassen sich im Hauskonfigurator ändern.

### Woher der gültige Wert kommt

Unter jeder Eingabe steht ihre Herkunft:

| Anzeige | Bedeutung |
|---------|-----------|
| „im Cockpit geändert … · gilt bis …“ | Die Eingabe im Cockpit gilt bis zum genannten Zeitpunkt. |
| „aus dem Smarthome“ | Der Wert kommt aus dem Smarthome. |
| „Standard aus dem Hausprofil“ | Es gibt keinen anderen Wert, der Wochenplan gilt. |
| „kein Wecker im Smarthome · Standard aus dem Hausprofil“ | Im Smarthome ist keine Zeit gestellt, der Wochenplan gilt. |
| „Heute kein Ladeplan im Hausprofil“ | **Fertig um** ist leer, weil für heute keine Ladung vorgesehen ist. |
| „Ladeziel: noch nicht gelesen“ | Der Wert aus dem Smarthome fehlt noch. |

Cockpit und Smarthome dürfen denselben Wert ändern. Es gilt die **jüngste Änderung**. Earnie bemerkt eine Änderung im Smarthome erst bei der nächsten Berechnung. Ändern beide den Wert kurz nacheinander, kann deshalb der Wert aus dem Smarthome gelten, obwohl die Eingabe im Cockpit jünger ist. Die Smarthome-Oberfläche zeigt nach einer Änderung im Cockpit ihren eigenen Wert an.

## Abwesenheit

**Ich bin verreist** schaltet den [Abwesenheitsmodus](../konfiguration/flexible-verbraucher.md#abwesenheitsmodus-live) sofort ein. Geräte, die bei Abwesenheit pausieren, bleiben dann aus. Der Modus endet von selbst zu dem Zeitpunkt, der unter **Zurück am** und **um** steht. Voreingestellt sind eine Woche und 16:00 Uhr.

**Reise planen** trägt Reisen im Voraus ein, auch mehrere:

1. **Vorlage** wählen. Sommer- und Osterurlaub dauern zwei Wochen, der Skiurlaub eine.
2. **Abreise am** setzen. Das Cockpit rechnet daraus **Rückkehr am**; das Datum lässt sich ändern.
3. Bei Bedarf die Uhrzeiten anpassen. Voreingestellt sind 10:00 Uhr für die Abreise und 16:00 Uhr für die Rückkehr.
4. **Reise speichern** anklicken.

Die Reise steht danach unter **Geplante Reisen**. Zur Abreise schaltet sich der Abwesenheitsmodus ein, zur Rückkehr wieder aus. Reisen dürfen sich nicht überschneiden. Zum Ändern eine geplante Reise löschen und neu eintragen. Ab dem Tag vor der Abreise startet **Jetzt abreisen** die Reise sofort.

Pausiert das E-Auto bei Abwesenheit, lädt Earnie es während der Reise nicht. **Fertig um**, **Ladeziel** und **Jetzt laden** wirken dann ebenfalls nicht. Bleibt das Auto zu Hause, beginnt das Laden erst nach der Rückkehr.

Der Abwesenheitsmodus gilt immer für den ganzen Plan. Ist die Heizung bei Abwesenheit abgesenkt, beginnt sie erst zur Rückkehr wieder zu heizen. Soll das Haus dann schon warm sein, die Rückkehr einige Stunden früher eintragen.

Meldet auch das Smarthome Abwesenheit, gilt sie zusätzlich. Aufheben lässt sie sich dann nur im Smarthome.

## Ab wann eine Änderung gilt

Etwa 10 Sekunden nach der letzten Eingabe rechnet Earnie einen neuen Plan. Mehrere Änderungen hintereinander gelten zusammen in diesem einen Lauf. Hinzu kommt die Rechenzeit. Läuft gerade eine Berechnung, ist die Änderung direkt danach an der Reihe.

Das gilt für alle Eingaben zum E-Auto, für den Wochenplan und für **Ich bin verreist**. Eine geplante Reise wirkt ab dem ersten Lauf nach der Abreise. Ein Neustart von Earnie ändert an den Eingaben nichts.

## So plant Earnie

- **Nächste Schritte:** Die Karte nennt bis zu drei Schritte aus dem Plan der nächsten 24 Stunden, z. B. „17 Uhr · 🔋 versorgt das Haus“.
- **Preis:** Hier stehen der Preis jetzt und die günstigsten zwei Stunden. Schwankt der Preis um weniger als 2 ct, z. B. bei einem Festpreis, steht dort nur der Preis jetzt.
- **Sonne:** Hier steht die erwartete Sonnenenergie für den Rest von heute und für morgen. „noch offen“ heißt, dass der Plan noch nicht bis zum Ende von morgen reicht.

### Zeitachse

![Die nächsten 24 Stunden im Bild](../assets/Cockpit-Zeitachse.png)

*Die nächsten 24 Stunden im Beispielhaus.*

**Die nächsten 24 Stunden im Bild** zeigt untereinander auf gemeinsamer Zeitachse:

- ☀️ die geplante Sonnenleistung,
- den Preis: grün günstig, gelb mittel, rot teuer,
- 🔋 wann die Batterie lädt (blau) oder das Haus versorgt (rot),
- 🚗 wann ein Auto lädt, mit der Marke „⏰ Fertig-Zeit · Ladeziel“,
- ♨️ wann die Wärmepumpe läuft.

Eine senkrechte Linie markiert „jetzt“. Eine Zeile fehlt, wenn es das Gerät im Haus nicht gibt.

## Ersparnis

Die Zahl neben dem Seitentitel ist die Ersparnis mit Earnie im Vergleich zum selben Haus ohne Earnie. Es ist dieselbe Zahl wie im Monitor. Gibt es noch keine Zahl, steht dort der Grund. **💶 Mit Earnie gespart** klappt den Verlauf als Chart auf, siehe [Charts & Panels](charts.md).

## Startseite

Earnie öffnet mit dem Cockpit oder mit dem Monitor. Auf der gewählten Startseite steht das unten als Hinweis. Auf der anderen Seite steht dort der Knopf **Als Startseite verwenden**. Die Wahl gilt ab dem nächsten Öffnen von Earnie und steht in `config.json` unter `ui.start_page`. Ohne Wahl gilt die Voreinstellung der Installation (`EARNIE_DEFAULT_START_PAGE`, siehe [Container](../einrichtung/container.md)), sonst der Monitor.

Die Seiten haben feste Adressen: `/cockpit` und `/monitor`. So lässt sich das Cockpit z. B. am Handy als Lesezeichen ablegen.

## Beispielhaus

Zum Vorführen ohne eigene Anlage zeigt das Cockpit ein ausgedachtes Haus mit PV, Batterie, Wärmepumpe und E-Auto. Eingeschaltet wird es mit der Umgebungsvariable `EARNIE_COCKPIT_DEMO=1` (siehe [Container](../einrichtung/container.md#beispielhaus-für-vorführungen)). Ein blauer Hinweis **Beispielhaus** mit der Uhrzeit steht oben auf der Seite.

- **Was echt ist:** Preise, Wetter, Verbrauch und die Ersparnis neben dem Seitentitel sind erfunden. Den Plan dazu rechnet Earnie wie bei einer echten Anlage.
- **Zeitraffer:** Die Uhr steht zuerst auf 17:30 Uhr, das Auto ist gerade heimgekommen. **Abspielen** in der Seitenleiste lässt die Uhr ab der gewählten Szene bis 7:00 Uhr am nächsten Morgen laufen, eine Stunde dauert 8 Sekunden. Den ganzen Tag zeigt der Zeitraffer ab der Szene **7:00 Morgen**. Bei jeder Szene hält der Zeitraffer an, der Schalter **Bei jeder Szene anhalten** ändert das. Jede Szene lässt sich auch direkt wählen.
- **Eingaben:** Nach einer Änderung von Fertig-Zeit, Ladeziel oder **Jetzt laden** plant Earnie den Rest des Tages neu. Die Abwesenheit ändert nur den Satz zur Lage. Die Eingaben gelten nur im geöffneten Browser-Tab, Earnie speichert sie nicht. **Neue Testperson** und der Sprung zu einer früheren Szene löschen sie.
- **Kosten am Ende des Tages:** Sie stehen neben den Kosten desselben Hauses ohne Earnie, mit demselben Tarif. Dort lädt das Auto sofort nach dem Anstecken, die Wärmepumpe läuft gleichmäßig, und die Batterie nimmt nur Sonnenstrom auf. Daneben steht, wie voll die Batterie in beiden Häusern noch ist. Es ist ein einzelner Beispieltag, kein Durchschnitt.

Im Beispielhaus fehlen der Link zum Monitor, die Wahl der Startseite und der Chart zur Ersparnis.

## Wenn etwas nicht stimmt

| Anzeige | Bedeutung und Abhilfe |
|---------|-----------------------|
| „Earnie erreicht deine Anlage gerade nicht.“ | Batterie und Geräte regeln sich selbst, Earnie spart in dieser Zeit nicht. Bleibt die Meldung, die Anbindung auf der Seite [Smarthome-Backend](smarthome-backend.md) prüfen. |
| „Earnie hat gerade keinen Plan.“ | Die Geräte laufen im Normalbetrieb, bis der nächste Plan steht. |
| „Earnie hat noch keinen aktuellen Plan.“ | Der Plan entsteht alle 15 Minuten neu. Bleibt die Meldung, auf der Seite **Optimierer-Dienst** nachsehen, ob der Dienst läuft. |
| „Earnie hat geplant, kann den Plan aber gerade nicht zeigen.“ | Die Anzeige kommt mit dem nächsten Plan zurück. |
| „Earnie beobachtet nur und steuert nichts …“ | Der Dienst sendet keine Sollwerte. Umschalten lässt sich das auf der Seite **Optimierer-Dienst**. |
| „Live-Werte gerade nicht lesbar.“ | Das Smarthome liefert keine Messwerte. |
| „Die Batterie lädt gerade aus dem Netz.“ | Earnie hat das nicht geplant. Meist regelt der Wechselrichter nur kurz nach. |
| „Gespeichert. Der Optimierer-Dienst ist gerade nicht erreichbar …“ | Die Änderung gilt ab dem nächsten Lauf des Dienstes. |
| „Die Cockpit-Eingaben sind nicht lesbar …“ | Earnie plant ohne die Eingaben. **Eingaben zurücksetzen** legt die Datei leer neu an, alle Ausnahmen entfallen. |
