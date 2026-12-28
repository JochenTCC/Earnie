# Earnie – Benutzer-Handbuch

Dieses Handbuch beschreibt Earnie aus Sicht der Anwendung: vom ersten Start über die Was-wäre-wenn-Analyse bis zum Live-Betrieb.

- Technische Details (Container, Config-Schema, Entwicklung): [Anwender-Dokumentation](../README.md) und [README](../../README.md)
- Kurzformen wie EHAL, SE oder SoC: [Abkürzungen](../referenz/abbreviations.md) (auf Englisch)

---

## Übersicht

### Wofür ist Earnie gedacht?

**Earnie** ist ein Energie-Optimierer für Privathaushalte. Er plant und steuert, wann Strom bezogen, gespeichert, verbraucht oder eingespeist wird. Das Ziel: niedrigere Stromkosten und mehr Eigenverbrauch.

Am meisten bringt Earnie bei **dynamischen Spot-Tarifen** (z. B. aWATTar), deren Preise sich stündlich oder viertelstündlich ändern. Statt fester Regeln berechnet Earnie regelmäßig einen **Plan für die nächsten 24 bis 48 Stunden**. Dabei berücksichtigt er:

- aktuelle Strompreise (und eine Prognose, falls die Börse noch keine Preise veröffentlicht hat),
- die PV-Ertragsprognose aus dem Wetter am Standort,
- ggf. Heizbedarf für Haus oder Pool in Abhängigkeit von der aktuellen Wettervorhersage am Standort,
- Ladezustand und Grenzen des Batteriespeichers,
- steuerbare Verbraucher wie E-Auto, Wärmepumpe, Pool und Haushaltsgeräte.

Earnie lässt sich auf zwei Arten nutzen:


| Nutzung                                    | Zweck                                                                                                                                              |
| ------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Was-wäre-wenn (kein Smarthome nötig)**   | Haus und Varianten konfigurieren und einen Jahresvergleich rechnen – z. B. ob sich ein Speicher, ein größeres PV-Feld oder ein Spot-Tarif lohnt. |
| **Live-Betrieb (Gekoppelt mit Smarthome)** | Dauerhaft optimieren und Sollwerte an das Smarthome-Backend schreiben. Der Monitor zeigt Plan und Ist-Werte.                                       |


Im Hintergrund steuert allein der **Optimierer-Dienst** die Anlage. Die Web-Oberfläche (Streamlit) dient als Cockpit für Anzeige, Konfiguration und Analyse. Dort lässt sich der Optimierer-Dienst auch starten, stoppen und neu starten.

### Voraussetzungen

**Für die Was-wäre-wenn-Analyse (ohne Live-Steuerung):**

- PC oder Server mit Docker oder einer lokalen Python-Umgebung
- Webbrowser für die Oberfläche
- grobe Angaben zu Haus, Verbrauchern, Strom-Tarif(en) und – falls vorhanden – PV und Speicher
- Internetzugang für Wetter- und Preisdaten (je nach Szenario)

**Für den Live-Betrieb zusätzlich:**

- ein erreichbares Smarthome-Backend: [Loxone](https://www.loxone.com/) (Standard), [Home Assistant](https://www.home-assistant.io/) + evcc, OpenEMS (Lab-/Industrie-Prototyp) oder ein MQTT-Broker. Welches passt, erklärt [Smarthome-Backend wählen](../einrichtung/smarthome-backend-wahl.md).
- Signale bzw. Entities für Ladezustand, Leistungen, Freigaben und Sollwerte (siehe [Verbindung zum Smarthome](#verbindung-zu-smarthome))
- in der Regel PV und/oder Batteriespeicher sowie steuerbare Verbraucher
- empfohlen: ein dynamischer Bezugs- und/oder Einspeisetarif

Earnie ist unabhängig von Energieversorger und Systemlieferant.

### Support

- **Kontakt in der App:** In der Sidebar unter **Info / About** Art, Thema und Beschreibung eintragen, dann **GitHub-Issue öffnen**. Issues sind öffentlich, daher gehören keine Zugangsdaten oder andere Geheimnisse hinein. Ein ZIP für den Support (nur Konfiguration oder vollständig mit Historie und Logs) erstellt **Sichern & Übertragen → Support-Paket**; es bleibt lokal.
- **Registry und Vertrauliches:** Expander **Privater Support** an `support@earnie-hems.com`.
- **Projekt und Issues:** [GitHub – JochenTCC/Earnie](https://github.com/JochenTCC/Earnie/issues)
- **Website:** [earnie-hems.com](https://earnie-hems.com)
- **Community:** z. B. Diskussionen im Loxone-Umfeld (LoxForum u. Ä.)
- **Technische Doku:** [docs/README.md](../README.md)

### Earnie unterstützen

Wer die Weiterentwicklung von Earnie unterstützen möchte, kann das freiwillig über [GitHub Sponsors](https://github.com/sponsors/Earnie-HEMS) tun. Earnie bleibt für alle gleich; es gibt dafür keine Gegenleistung.

In der Sidebar steht dafür der Knopf **Earnie unterstützen**; er öffnet die Sponsors-Seite in einem neuen Tab. Earnie sendet dabei nichts, auch nicht, ob der Knopf geklickt wurde. Wer den Knopf nicht sehen möchte, setzt unter **Info / About** das Häkchen **Unterstützen-Knopf ausblenden**. Das lässt sich jederzeit wieder rückgängig machen; die Einstellung liegt lokal in `runtime/sponsoring.json`.

Einen vertraglichen Herstellersupport gibt es derzeit nicht. Umso mehr freuen wir uns über Ihre Rückmeldungen – gerade zu Hardware-Typen und Konfigurationen, die wir noch nicht kennen. Jeder Hinweis hilft, Earnie für alle besser zu machen.

---



## Installation

Die typischen Wege im Überblick:


| Weg                                             | Für wen                                                      | Hinweis                                                                                |
| ----------------------------------------------- | ------------------------------------------------------------ | -------------------------------------------------------------------------------------- |
| **Docker (empfohlen für den Produktivbetrieb)** | Synology NAS, LoxBerry, Proxmox LXC, PC (auch VMware `vctl`) | Persistente Ordner `earnie_env/config/` und `earnie_env/runtime/` außerhalb des Images |
| **Greenfield / Ersteinrichtung**                | erste Was-wäre-wenn-Tests auf dem eigenen Rechner            | eigener Stack, oft Port **8502** – getrennt vom Produktivsystem                        |
| **Lokal ohne Container**                        | Entwicklung, Tests                                           | siehe [DEVELOPER.md](../../DEVELOPER.md)                                               |


**Typischer Ablauf mit Docker:**

1. Projekt bzw. Compose-Datei bereitstellen und die Verzeichnisse `earnie_env/config/` und `earnie_env/runtime/` anlegen.
2. Container starten. Fehlende Dateien legt Earnie beim ersten Start an (Bootstrap).
3. Oberfläche im Browser öffnen (im Produktivbetrieb meist Port **8501**, siehe [Streamlit-Ports](../referenz/streamlit-ports.md)).
4. Für den späteren Live-Betrieb: auf der Seite **Smarthome-Backend** das Backend wählen und den Zugang hinterlegen ([Smarthome-Backend wählen](../einrichtung/smarthome-backend-wahl.md)). Danach mit dem Hauskonfigurator weitermachen.

Details: [Container](../einrichtung/container.md) · [VMware `vctl` (Windows-PC)](../einrichtung/vmware-vctl.md) · [Betrieb](../einrichtung/betrieb.md)

Nach dem ersten Start öffnet Earnie die Seite **Smarthome-Backend** (unter **Daemon Control**). Dort wird das Backend gewählt und verbunden; **Optimierer-Dienst** und **EHAL-Com** sind erst danach freigeschaltet. Weitere Seiten wie Monitor oder Szenario-Explorer erscheinen, sobald die Einrichtung weit genug ist. Die gerade geöffnete Seite bleibt dabei offen; eine neue Startseite gilt erst, wenn Earnie neu geöffnet wird.



---



## Erste Einrichtung (für die Was-wäre-wenn-Analyse)

In dieser Phase wird das Haus so abgebildet, dass Earnie **Vergleichsszenarien** rechnen kann – noch ohne echte Steuerung der Anlage. Das eignet sich, um Investitionen und Tarifwahl vorab zu prüfen oder um Earnie kennenzulernen.

Empfohlene Reihenfolge:

1. **Einrichtung:** Haus in wenigen Schritten anlegen (Ort, Haushalt, Geräte, E-Auto, PV, Batterie, Stromtarif); der Assistent legt Hausprofil, Komponenten und Ist-Szenario an.
2. **Hauskonfigurator:** weitere Verbraucher (Heizung, E-Auto, Pool), Wallboxen und Details ergänzen; ohne Assistent hier Haus, Wechselrichter, PV-Felder und Speicher anlegen.
3. **Szenarienkonfigurator:** Varianten bilden (mit/ohne Speicher, anderer Tarif, …).
4. **Ist-Szenario zuweisen:** festlegen, welche Bausteine als Basis gelten (das übernimmt die Einrichtung).
5. **Szenario-Explorer:** Verbrauch erzeugen, Rechnung starten, Ergebnisse auswerten.

> **Hinweis:** Ein eigenes Szenario ohne PV und Batterie ist nicht nötig. Diese Referenz rechnet der Szenario-Explorer mit, solange unter **Referenzen berechnen** das Kreuz **Historisch** gesetzt ist (Standard).



### Einrichtungsassistent

Unter **Konfiguration → Einrichtung** fragt Earnie in sieben Schritten nach Ort, Haushalt, Haushaltsgeräten (Waschmaschine, Trockner, Geschirrspüler), E-Auto (Größe, Strecken, Ladezeiten, Wallbox), Heizung (Wärmequelle, Wohnfläche, Gebäudezustand), PV-Anlage und Batterie sowie Stromtarif und zeigt dann einen Vorschlag. Jeder Wert trägt seine Herkunft: **Ihre Angabe**, **Typ-Vorgabe** oder **berechnet**. PV-Anlage und Batterie lassen sich auch „planen“: Earnie rechnet sie dann in Vergleichsszenarien, bei einem Festpreis zusätzlich „Mit dynamischem Tarif“. Mit **Übernehmen** legt Earnie Hausprofil mit Geräten, E-Auto und Heizung, Wechselrichter, PV-Feld, Batterie, Wallbox, Heizsystem, das Ist-Szenario und die Vergleichsszenarien an; **Jetzt rechnen** startet danach das erste Ergebnis im Szenario-Explorer. Solange noch kein Hausprofil existiert, ist die Einrichtung die Startseite. Details: [Einrichtungsassistent](../konfiguration/einrichtungsassistent.md).

### Hauskonfigurator

![Hauskonfigurator](../assets/Hauskonfigurator.png)

*Hauskonfigurator: Hausprofil, Verbraucher, PV und Speicher als Kataloge.*

Unter **Konfiguration → Hauskonfigurator** werden die baulichen und technischen Bausteine des Haushalts gepflegt. Gespeichert werden sie als Kataloge (Hausprofile, Komponenten), auf die die Szenarien später verweisen. Die Bereiche sind **Hausprofil**, **Heizsysteme** (Heizsystem-Varianten für den Szenario-Vergleich, siehe [Flexible Verbraucher](../konfiguration/flexible-verbraucher.md#haus-wärme-heizsystem-heating_system_id)), **Wechselrichter**, **PV-Felder**, **Batterien** und **Wallboxen**.

Die Sidebar zeigt, welche Schritte der Ersteinrichtung noch fehlen.

Änderungen im Hauskonfigurator und im Szenarienkonfigurator speichert Earnie **automatisch**. Komplette Konfigurationspakete (ZIP) lassen sich in der Sidebar unter **„Sichern & Übertragen“** exportieren und importieren – siehe [Speichern / Laden](../konfiguration/speichern-laden.md).

#### Hausprofil anlegen

Ein **Hausprofil** beschreibt den Standort und wer bzw. was im Haus Strom verbraucht. Unter Profilauswahl und **Bezeichnung** ist die Seite in **aufklappbare Gruppen** geteilt. Pflichtgruppen sind mit **Pflicht** markiert und beim Öffnen aufgeklappt; die übrigen zeigen ihren Stand im Titel, z. B. „Heizung — an“. Werte in zugeklappten Gruppen bleiben erhalten.

- **Verbrauch & Haushalt** (Pflicht): Jahresverbrauch und Personen im Haushalt, darunter der Vergleich mit dem Richtwert für Haushaltsstrom.
- **Standort** (Pflicht): Breite, Länge, Land und Region (Feiertage). Aus dem Land leitet Earnie die Zeitzone ab, die für Sonnenzeiten und PV-Prognose wichtig ist.
- **Netzanschluss & Netzentgelt** (Pflicht): Netzbereich oder eigener Arbeitspreis; ohne Netzbereich wird das Profil nicht gespeichert. Im Kasten **„Anlagenweit – gilt für alle Profile“** stehen die Einspeisebegrenzung und die Angaben zum Netz-Zähler (Live).
- **Sonne & Horizont:** Horizont (Berge, Nachbarhäuser, Bäume) und Vorschlagswerte für Neigung und Azimut neuer PV-Felder.
- **Verbraucher:** z. B. E-Auto, Pool oder generische Geräte. Direkt darunter die **Grundlast**: typischer Haushaltsverbrauch, der nach Abzug der Verbraucher bleibt. Das Feld **Interner Gewinn (Wärme)** eines Verbrauchers erscheint nur, wenn Heizung oder Kühlung betrachtet wird; sonst bleibt der gespeicherte Wert unverändert. Ein **Pool-Filter**, dessen Laufzeit pro Tag die Poolsteuerung vorgibt, wird am generischen Gerät unter **Earnie-Berücksichtigung** als „Pool-Filter (Laufzeit aus der Poolsteuerung)“ gewählt; der Name allein genügt nicht (siehe [Pool-Filter](../konfiguration/flexible-verbraucher.md#pool-filter-filter_schedule-und-loxone_remaining_hours)).
- **Heizung:** Schalter **„Heizung betrachten“**. Aus (Standard) bleibt die Heizung in der Grundlast und es ist nichts weiter einzugeben. An: Gebäude (Wohnfläche, Gebäudeklasse bzw. HWB, Bauweise), darunter das **Heizsystem** (siehe [Haus-Wärme](#haus-wärme)), dann Regelung (Solltemperatur, Heizband, Heizgrenze, Komfortband für Earnie, siehe [Gebäude als Speicher](../konfiguration/flexible-verbraucher.md#haus-wärme-gebäude-als-speicher)), Wärmegewinne und unter **Experte** der Verlustkoeffizient H. Die Gebäudedaten gelten für jedes Heizsystem und werden nur einmal eingegeben. Hat das Profil noch kein Heizsystem, legt das Einschalten es mit Vorschlagswerten an (Luft-Wärmepumpe, 10 kW). Ausschalten löscht keine Werte. Details: [Gebäude / Wärmebedarf](../konfiguration/flexible-verbraucher.md#gebäude--wärmebedarf-hausprofil).
- **Kühlung:** Klimaanlage im Hausmodell, siehe [Kühlung](../konfiguration/flexible-verbraucher.md#kuehlung).
- **Abwesenheit:** zeigt, ob der Abwesenheitsmodus im Live-Betrieb wirkt; eingeschaltet wird er im [Cockpit](#cockpit) (mit Rückkehrdatum) oder im Smarthome. Bei eingeschalteter Heizung stehen hier **„Heizung absenken wenn abwesend“** und die **Temperaturabsenkung**. Je Verbraucher optional **„Inaktiv wenn abwesend“** (im Verbraucher unter **Betrieb**). Der Modus wirkt, sobald die Abwesenheit im Cockpit **oder** das Abwesenheitssignal am aktiven Smarthome-Backend eingeschaltet ist (EHAL-Feld `sens_absent_mode`, Zuordnung in der **Signalliste**; Loxone-Namenskatalog: `Earnie_Abwesend`). Details: [Flexible Verbraucher – Abwesenheitsmodus](../konfiguration/flexible-verbraucher.md#abwesenheitsmodus-live).
- **Historische Messdaten (CSV):** optionale Messdaten, siehe unten.

Zuerst das Profil anlegen, danach die Geräte ergänzen. Ohne Standort und ein sinnvolles Profil sind Jahresvergleiche wenig aussagekräftig.

Ein Profil wird mit **Entfernen** rechts neben der Profilauswahl gelöscht. Das gilt nicht für das Profil des Ist-Szenarios und für Profile, auf die noch andere Szenarien verweisen.

Je mehr Spielraum Earnie beim Verschieben der Verbraucher bekommt, desto größer ist das Einsparpotenzial.

**Historische Leistungsprofile (optional):** In der Gruppe **Historische Messdaten (CSV)** lassen sich gemessene Verläufe hinterlegen – das Lastprofil (direkt oder als **Bilanz** aus PV, Batterie und Netz), optional ein PV-Erzeugungsprofil und Profile einzelner Verbraucher. Damit werden Ist und Modell vergleichbar, und die Rechnungen im Szenario-Explorer werden realistischer.

- Pro Verbraucher legt die Checkbox **„Von Basis-Last abziehen“** fest, ob die CSV-Last die berechnete Last ersetzt und von der Basislast abgezogen wird.
- Wie Earnie die Profile je Verbrauchstyp behandelt, beschreibt [Historische Leistungsprofil-CSV](../konfiguration/verbrauchs-csv.md).

**Basislast-Verteilung:** Sobald gemessene Daten vorliegen, steht am Ende der Gruppe **Historische Messdaten (CSV)** die Wahl, ob die Basislast als **Jahres-Rest gleichmäßig** oder als **Monats-Rest je Monat** verteilt wird. Die zweite Variante gilt auch für den Szenario-Explorer (Pfad A), solange nicht alle steuerbaren Verbraucher eine eigene CSV haben (Pfad B).

#### Haus-Wärme

Die Heizung des Hauses (Wärmepumpe oder andere Wärmequelle) ist der Block **Heizsystem** in der Gruppe **Heizung** des Hausprofils, direkt unter den Gebäudedaten. Er erscheint bei eingeschaltetem **„Heizung betrachten“**; ein Haus hat genau ein Heizsystem, es steht nicht in der Liste der Verbraucher.

- **Gebäudedaten** stehen darüber in derselben Gruppe. Ein Energieausweis des Gebäudes hilft dabei.
- **Heizsystem:** Bezeichnung, Wärmequelle, Heizleistung (kW, thermisch), Wärmespeicher und Heizstab; bei Wärmepumpe und Stromheizung zusätzlich die Mindestlaufzeit. Darunter der Solarthermie-Kollektor.
- **Temperaturabsenkung wenn abwesend** (in der Gruppe **Abwesenheit**): Bei wirksamem Abwesenheitsmodus und eingeschaltetem „Heizung absenken wenn abwesend“ gilt im Live-Betrieb Solltemperatur minus Absenkung. Den Warmwasserbedarf rechnet Earnie dann mit 0 Personen.
- **Wärmebedarf:** Earnie schätzt ihn aus Wetterdaten und den thermischen Parametern und plant den Strombedarf zeitlich ein.
- **Live-Betrieb:** Die Anbindung erfolgt später über die **Signalliste** (Leistung, Freigabe, ggf. Temperaturen).

Je genauer die thermischen Angaben, desto realistischer der Jahresvergleich. Für eine erste Orientierung reichen grobe Werte.

#### Elektro-Auto

E-Auto und Wallbox als planbarer Verbraucher:

- **Fahrzeug:** Akkukapazität, Wirkungsgrad sowie Phasen, Mindest- und Höchst-Ladestrom des Autos.
- **Wallbox:** feste Zuordnung zu einer Wallbox aus dem Bereich **Wallboxen** (Spannung, Phasen, Ladestrom der Wallbox). Geladen wird im gemeinsamen Bereich von Auto und Wallbox; die Ladeleistung in kW steht unter der Auswahl. **Neue Wallbox für dieses E-Auto anlegen** erzeugt eine Wallbox mit den Grenzen des Autos und 230 V. Mit **Wallbox-Zuordnung: Dynamisch** darf das Auto an mehreren Wallboxen laden, und mehrere Autos können sich Wallboxen teilen; Earnie erkennt, wo es steckt. Im Szenario-Explorer gilt dafür „wer zuerst kommt, lädt zuerst“ ([Dynamische Zuordnung](../konfiguration/flexible-verbraucher.md#dynamische-zuordnung-mehrere-autos-mehrere-wallboxen)).
- **Ladeplan Werktag / Ladeplan Wochenende:** ab wann das Auto da ist, bis wann es geladen sein soll und mit welchem Rest-SoC es täglich ankommt, getrennt für Werktage und Wochenende. Ist ein Ladeplan ausgeschaltet, steht dort „kein Laden an diesem Tagtyp“: Earnie plant an diesen Tagen kein tägliches Laden. Mindestens einer der beiden Ladepläne muss eingeschaltet sein.
- **Ziel-SoC:** gewünschter Ladestand beim Abfahren.
- **Prognose, wenn nicht angeschlossen:** optionale Lade-Prognose, auch wenn das Auto nicht an der Wallbox hängt (unabhängig vom Abwesenheitsmodus des Hauses).

Earnie entscheidet, **wann** am günstigsten geladen wird (günstige Viertelstunden, PV-Überschuss), sodass das Auto zum angegebenen Zeitpunkt den gewünschten Ladestand hat. Im Live-Betrieb meldet das Smarthome-Backend in der Regel „angesteckt“, den aktuellen SoC und die Fertig-Zeit. Earnie schreibt die Lade-Sollleistung und – falls genutzt – PV-Follow, damit genau der PV-Überschuss ins Auto fließt.

#### Pool

Ein Pool besteht meist aus mehreren Komponenten, die sich getrennt steuern lassen:

- **Heizung:** thermisches Modell (Wasservolumen, Solltemperatur, Wärmeverlust); die Tagesenergie ergibt sich aus dem Modell.
- **Filter:** Laufzeitbedarf in Stunden, ggf. mit eigenem Zeitfenster der Poolsteuerung. Earnie kann **zusätzlich** außerhalb dieses Fensters freigeben.
- **Jetdüsen:** eigene, getrennt steuerbare Komponente.

Für die Was-wäre-wenn-Analyse reichen Volumen, Solltemperatur und Filterstunden. Für den Live-Betrieb braucht es passende Signale für Temperaturen und Freigaben.

> **Hinweis:** Pools haben meist keine standardisierte Schnittstelle zum Smarthome. Die Anbindung erfordert daher Eigenleistung oder – durch einen Fachbetrieb – erhöhten Aufwand. Das Einsparpotenzial ist allerdings hoch.



#### Allgemeine Verbraucher

Waschmaschine, Trockner, Geschirrspüler und ähnliche Geräte sind **generische** Verbraucher. Earnie kennt drei Rollen:


| Rolle                  | Bedeutung                                                                                                                                                                                                                                                                                                                                      |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Bekannt** (`known`)  | Feste oder geplante Laufzeiten fließen in die Grundlast ein. Earnie verschiebt sie nicht, berücksichtigt sie aber bei der Optimierung.                                                                                                                                                                                                         |
| **Flexibel** (`flex`)  | Im Szenario-Explorer darf Earnie den Start innerhalb des erlaubten Zeitfensters verschieben. Im Live-Betrieb werden diese Geräte noch nicht geplant.                                                                                                                                                                                                                                                                        |
| **Manuell** (`manual`) | Erscheint auf der Seite *Manuelle Geräte* – entweder mit **Start-Empfehlung** (Sterne) oder als **Energiereserve** (Powerstation). Die Wahl erfolgt im Hauskonfigurator, beides zugleich ist nicht möglich. Bei der Start-Empfehlung rechnen Live-Optimierung und Szenario-Explorer die typische Zeitplan-Last trotzdem wie bei *bekannt* mit. |


Anzugeben sind Leistung und typische Laufzeit. Optional lässt sich später in der **Signalliste** ein Leistungssignal des Verbrauchers aktivieren – für die Ist-Anzeige und zur Kontrolle.

Wechselrichter werden im Tab **Wechselrichter** gepflegt (Typ, AC-Anschluss netzgekoppelt oder Insel, optionale Leistungsgrenzen). **Insel** bedeutet hier: Der Wechselrichter versorgt nur angeschlossene Verbraucher, nicht den AC-Bus des Hauses. Sein AC-Eingang kann trotzdem am Netz hängen – „Insel“ heißt also nicht „netzlos“. Ein neuer Wechselrichter („— neu —“) zeigt Vorschlagswerte und wird erst gespeichert, sobald einer der Werte geändert wird; das Öffnen eines vorhandenen Wechselrichters speichert nichts. Der Wirkungsgrad muss größer als 0 sein, bei 0 speichert Earnie nicht und nennt das Feld. Technische Details: [PV & Batterie](../konfiguration/batterie-pv.md).



<a id="pv-anlagen"></a>

#### PV-Felder

Im Komponenten-Katalog unter PV-Felder:

- **Leistung:** installierte Leistung in **kWp** (nicht Wp: 7140 Wp sind 7,14 kWp). Bei einem Feld über 100 kWp oder einer kWp-Summe über dem 2-Fachen der max. PV-Eingangsleistung des Wechselrichters zeigt Earnie eine Warnung, siehe [Plausibilität der PV-Leistung](../konfiguration/batterie-pv.md#plausibilität-der-pv-leistung).
- **Ausrichtung:** Dachneigung und Azimut (Süd ≈ 0°, Ost negativ, West positiv).
- **Wechselrichter:** der zugeordnete Wechselrichter (`inverter_id`). **Neuen Wechselrichter für dieses PV-Feld anlegen** legt einen Hybrid-Wechselrichter mit Vorschlagswerten an, speichert ihn sofort und wählt ihn aus; er steht danach im Tab **Wechselrichter** und lässt sich dort anpassen.

Es können mehrere PV-Felder angelegt werden. Szenarien können sie einzeln auswählen und kombinieren – so lässt sich z. B. eine geplante Erweiterung vorab durchrechnen.

PV ist optional: Das Öffnen des Tabs legt kein PV-Feld an. Ein neues Feld („— neu —“) zeigt Vorschlagswerte und wird erst gespeichert, sobald einer der Werte geändert wird.

Steht der gespeicherte Wechselrichter eines PV-Felds nicht zur Auswahl (gelöscht oder nicht PV-fähig), bleibt die Auswahl **Wechselrichter** leer und Earnie zeigt einen Hinweis. Das PV-Feld wird erst gespeichert, wenn ein Wechselrichter gewählt ist.

Den Standort übernimmt Earnie aus dem Hausprofil. Für die Ertragsprognose nutzt Earnie frei verfügbare, historische Wetterdaten.

#### Batteriespeicher

Relevante Parameter:

- **Kapazität:** nutzbare Kapazität in kWh.
- **Leistung:** maximale Lade- und Entladeleistung in kW.
- **Wirkungsgrad und SoC-Grenzen:** Wirkungsgrad sowie minimaler und maximaler SoC.
- **Wechselrichter:** der zugeordnete Wechselrichter (Hausbatterie) bzw. der integrierte Wechselrichter einer physischen Powerstation.
- **Verschleißkosten (optional):** Damit bewertet Earnie viele Ladezyklen wirtschaftlich.

Eine neue Batterie („— neu —“) zeigt Vorschlagswerte und wird erst gespeichert, sobald einer der Werte geändert wird; das Öffnen einer vorhandenen Batterie speichert nichts. Wirkungsgrad und Leistungs-Schwelle müssen größer als 0 sein; bei 0 speichert Earnie nicht und nennt das Feld. Steht der gespeicherte Wechselrichter einer Hausbatterie nicht zur Auswahl (gelöscht oder eingebauter Wechselrichter einer Powerstation), bleibt die Auswahl leer, ein Hinweis bittet um eine Wahl, und bis dahin speichert Earnie die Batterie nicht.

Im Live-Betrieb gibt Earnie über das Smarthome-System die Sollleistung sowie die Lade- und Entladegrenze vor, bei Loxone und Home Assistant zusätzlich den ESS-Modus. Ist bei der Batterie das Signal „Ziel-SoC“ (`set_ess_target_soc`) zugeordnet, sendet Earnie auch den Ziel-SoC: Beim Halten (Entladesperre) ist das der aktuelle Ladestand, beim Zwangsladen oder -entladen der geplante Ladestand am Ende der Viertelstunde, um einen kleinen Puffer weiter in Lade- bzw. Entladerichtung. Der Puffer beträgt 1 % plus ein Viertel der in der Viertelstunde geplanten Ladestandsänderung, bei 5 kW an einem 15-kWh-Speicher also rund 3 %. Er gleicht aus, dass zum Beispiel ein Huawei den Ladestand nur in ganzen Prozent meldet und sonst zu früh aufhört. Die eigentliche Wechselrichter-Logik bleibt in der Hausautomation bzw. im Wechselrichter.

### Szenarienkonfigurator

Unter **Konfiguration → Szenarienkonfigurator** entstehen **Varianten** des Haushalts, ohne dass sich am Live-Betrieb etwas ändert.

Ein Szenario verknüpft in der Regel:

- ein Hausprofil,
- Batterie und/oder PV-Feld(er),
- einen Bezugs- und einen Einspeisetarif.

Typische Vergleiche:

- Ist-Zustand gegenüber einem größeren Speicher
- ein PV-Feld gegenüber mehreren
- Fixpreis gegenüber Spot-Tarif
- ohne Batterie, aber mit PV, oder verschiedene Batteriegrößen

**Ist-Szenario:** Das Ist-Szenario (ID `live`) bildet das Haus ab, wie es heute ist (Batterie, PV, Tarife, Heizsystem), und ist die Basis für den Live-Betrieb. Im Szenario-Explorer heißt dasselbe Szenario **Referenz-Szenario**: Mit ihm werden alle weiteren Szenarien verglichen. Hat sein Hausprofil gemessene CSV-Daten, ist es ein **vermessenes Referenz-Szenario**. Alle weiteren Szenarien dienen nur der Analyse im Szenario-Explorer.

**Übersicht:** Oben steht eine Tabelle mit einer Zeile je Szenario: Position, Bezeichnung, **Aktiv im Explorer**, Hausprofil, Bezugs- und Einspeisetarif und Status (**Live**, **OK** oder **Verweis fehlt**, wenn das Szenario auf einen gelöschten Eintrag verweist). Ist der Szenario-Explorer in Ihrer Installation nicht freigeschaltet, fehlt die Tabelle: Sie bearbeiten dann das Ist-Szenario; schon vorhandene weitere Szenarien stehen in einer kurzen Liste und lassen sich öffnen und entfernen.

- **Öffnen:** Ein Klick auf die Bezeichnung öffnet das Szenario im Formular darunter; die offene Zeile ist hervorgehoben. Hat das offene Szenario ungespeicherte Änderungen, fragt Earnie vor dem Wechsel nach.
- **Aktiv im Explorer:** Deaktivierte Varianten überspringt der Szenario-Explorer. Der Haken wirkt sofort, ohne das Szenario zu öffnen; vorhandene Ergebnisse werden dadurch ungültig. Das Ist-Szenario ist immer aktiv, weil der Szenario-Explorer alle Varianten mit ihm vergleicht.
- **Reihenfolge:** Die Positionsauswahl am Zeilenanfang setzt ein Szenario direkt an die gewählte Stelle; das Ist-Szenario bleibt auf Position 1. In dieser Reihenfolge erscheinen die Szenarien später in Listen und Kostenvergleichen – das dient nur der Übersicht.
- **Neues Szenario:** **„…“ duplizieren** legt eine Kopie des offenen Szenarios an, **Neu (leer)** ein Szenario ohne Einstellungen. Beide werden sofort gespeichert und geöffnet.
- **Entfernen:** **Szenario entfernen …** am Ende des Formulars fragt vor dem Löschen nach. Das Ist-Szenario lässt sich nicht entfernen.

**Formular:** Das offene Szenario ist in aufklappbare Gruppen geteilt: **Bezeichnung**, **Komponenten** (Hausprofil, Batterien, PV-Felder, Heizsystem), **Tarife** und **Bezugsgrenze / Leistungsentgelt** (zugeklappt, der Titel zeigt die Grenze).

Welche Referenzen der Szenario-Explorer rechnet, wird dort für den ganzen Lauf gewählt, nicht je Szenario (siehe [Szenario-Explorer ausführen](#szenario-explorer-ausführen)).

**Tarife:** Bezugs- und Einspeisetarif kommen aus dem Tarifkatalog oder werden als **Eigener Festpreis** mit eigenem Wert in Cent/kWh eingetragen (der Wert gehört dann zum Szenario, nicht zum Katalog).

**Bezugsgrenze:** Optionale Grenze für den Netzbezug je Viertelstunde, gedacht für das leistungsabhängige Netzentgelt. Leer bedeutet keine Grenze. Der Plan zielt auf die Grenze minus eine **Sicherheitsmarge** (vorbelegt 0,5 kW). Sie fängt die üblichen Fehler von Lastprognose und Messung ab. Die Grenze wirkt nur in Monaten, in denen der Netzbereich ein leistungsabhängiges Netzentgelt hat, im Szenario-Explorer und im Live-Betrieb. Ist im laufenden Monat schon eine höhere Viertelstunde gemessen, plant Earnie bis zu dieser Höhe, weil sie ohnehin bezahlt wird. Ist der Monat noch ohne Messung, etwa direkt nach der Installation, hält der Plan die Grenze selbst. Kann Earnie nicht planen und schaltet in den Automatikbetrieb, gilt die Grenze nicht; das Protokoll und der [Monitor](#monitor) vermerken das. Der Monitor zeigt auch Monatsspitze, Betrag und Viertelstunden, in denen der Plan die Grenze nicht halten kann. Eine enge Grenze kann mehr kosten, als sie spart. Das zeigt ein Vergleich von Varianten mit verschiedenen Grenzen im Szenario-Explorer. Der Plan ist zuverlässig, aber keine Garantie: Earnie regelt nicht innerhalb der Viertelstunde nach, und Last, die die Prognose nicht kennt, kann die gemessene Spitze über die Grenze heben. Start je Netzbereich, Preise und Grenzen des Verfahrens: [Leistungsabhängiges Netzentgelt und Bezugsgrenze](../konfiguration/preise.md#leistungsabhängiges-netzentgelt-und-bezugsgrenze).

**Im Live-Betrieb: Beobachten oder Danach planen.** Mit einer Bezugsgrenze legt das Szenario fest, was Earnie im Live-Betrieb damit tut. Vorgeschlagen ist **Beobachten**: Earnie plant und steuert wie ohne Grenze. Jede Viertelstunde rechnet er zusätzlich einen Plan mit Grenze, führt ihn aber nicht aus. Der [Monitor](#monitor) zeigt dann, wo und wie Earnie eingegriffen hätte, die geschätzte Monatsspitze und das leistungsabhängige Netzentgelt mit Earnie. So lässt sich die Grenze ohne Risiko ansehen, bevor sie steuert. **Danach planen** hält die Grenze ein, wie oben beschrieben. Die Wahl gilt nur für das Ist-Szenario; der Szenario-Explorer plant immer mit der Grenze.

- Unter jedem gewählten Tarif steht eine **Vorschau**: Hinweise und Preiskurven, gerechnet mit Land, Region und Netzbereich des Hausprofils dieses Szenarios. Bitte die Werte auf Richtigkeit prüfen – für Vollständigkeit und Aktualität gibt es keine Garantie.
- Eigene Tarife (**· Benutzertarif** in den Listen) entstehen auf der Seite [Tarife](#tarife-benutzertarife). **Benutzertarife verwalten** öffnet sie mit dem Hausprofil des Szenarios; ist ein Benutzertarif gewählt, öffnet **Benutzertarif bearbeiten** genau diesen. Beide Knöpfe sind gesperrt, solange das Szenario ungespeicherte Änderungen hat.
- Land- und Tariftyp-Filter schränken nur die Liste ein. Ein gespeicherter Tarif bleibt gewählt, auch wenn er nicht zum Filter passt.
- Kurz vor Monatsende warnt der Editor, wenn einem Monatstarif (`monthly_table`) der Preis des nächsten Monats fehlt. Bei Katalogtarifen wird er direkt dort eingetragen; bei einem Benutzertarif führt **Im Tarif-Editor öffnen** auf die Seite Tarife.
- **Monatliche Fixkosten** (Grundpreis des Lieferanten, feste Beträge des Netzbereichs, optional Messstellen- und sonstige Kosten) fließen als Näherung in die Gesamt- und Monatskosten des Szenario-Explorers ein, nicht in die Live-Optimierung.
- Der volumetrische **Netznutzung-Arbeitspreis** wird im Hausprofil in der Gruppe **Netzanschluss & Netzentgelt** gepflegt (Netzbereich oder eigener Arbeitspreis). Er fließt in Live-Betrieb und Szenario-Explorer ein und steht in den Fake-Jahresrechnungen getrennt vom Lieferantenanteil.
- Nach jedem Lauf des Szenario-Explorers liegen **Fake-Jahresrechnungen** (Markdown) im Log-Ordner unter `invoices/` (Dateiname aus Szenarioname und ID): Bezug und Einspeisung mit Ø Tarif- und Ø Ist-Preis, die Katalogparameter stehen am Ende. Der nächste Lauf löscht die Rechnungen des vorigen; wer eine behalten möchte, kopiert sie vorher in einen anderen Ordner.

Nachrechnen: [Tarife und Preise nachrechnen](../referenz/tarife-quellen.md) (auf Englisch) · Technik: [Preise und Marktdaten](../konfiguration/preise.md)

### Tarife (Benutzertarife)

Unter **Konfiguration → Tarife** entstehen eigene Tarife, wenn der eigene Tarif nicht im Katalog steht: fester Preis, Spot-Tarif mit Aufschlag, Monatspreise oder Zeitfenster (zum Beispiel Nacht- oder Wochenendpreise). Die Seite erscheint zusammen mit dem Szenarienkonfigurator.

- **Hausprofil:** Oben wird das Hausprofil gewählt. Land, Region, Zeitzone und Netzbereich kommen von dort und werden nur angezeigt; ändern lassen sie sich im Hauskonfigurator. Vorschau und Prüfungen rechnen mit diesen Werten. Vorgewählt ist das Hausprofil des Ist-Szenarios. Fehlt das Ist-Szenario oder verweist es auf ein Hausprofil, das es nicht gibt, zeigt die Seite eine Warnung und wählt das erste Hausprofil.
- **Übersicht und Bearbeiten:** Oben schaltet **Ansicht** zwischen **Übersicht** und **Bearbeiten** um; daneben stehen **Neuer Bezugstarif** und **Neuer Einspeisetarif**, die das Formular in der Ansicht Bearbeiten öffnen. Die Seite startet in der Übersicht. Der Knopf **Benutzertarif bearbeiten** im Szenarienkonfigurator öffnet den Tarif direkt in der Ansicht Bearbeiten.
- **Tariftabellen:** Die Übersicht hat einen Reiter für Bezug und einen für Einspeisung. Jeder listet die eigenen Tarife (Herkunft **Eigener**), die Tarife des Katalogs `tariffs.json` (**Katalog**) und, sobald geladen, Vorlagen aus der Tarifdatenbank (**Vorlage**). Die Parameter stehen als Spalten (Anbieter, Preisart, Basispreis bzw. Vergütung, Auf- und Abschläge, Grundgebühr, Prüfstatus); **Alle Spalten zeigen** ergänzt weitere. **Preise** rechnet die Preisspalten auf brutto oder netto um. Filter je Reiter: Land (startet mit dem Land des Hausprofils), Preisart, Herkunft, Suche in Bezeichnung und Anbieter, **Nur meine Region**.
- **Auswählen und handeln:** Zeilen in der Tabelle anhaken, dann eine Aktion wählen. **Öffnen** (genau ein eigener Tarif) öffnet ihn zum Ändern. **Als Vorlage kopieren** (Katalogtarife oder Vorlagen) legt eigene Tarife an: eine einzelne Kopie öffnet sich ungespeichert in der Ansicht Bearbeiten, mehrere Kopien werden sofort gespeichert. **Löschen** gilt nur für eigene Tarife. **Vergleichen** zeigt ein bis fünf Tarife nebeneinander, mit den Parametern als Zeilen (**Nur Unterschiede** blendet gleiche aus) und der Preiskurve eines Tages. Eine Aktion, die nicht zur Auswahl passt, ist ausgegraut; der Mauszeiger darüber nennt den Grund.
- **Importieren:** Unter den Tabellen nimmt **JSON importieren** Tarife im JSON-Format auf.
- **Eingabe in vier Schritten:** Name, Anbieter, **Land des Tarifs** (vorbelegt mit dem Land des Hausprofils), Tarifart und Preis; danach Zeitfenster, Kosten und erweiterte Einstellungen. Rechts zeigt die Vorschau Hinweise, Preiskurven und einen Rechnungsvergleich.
- **Speichern:** **Tarif speichern** erscheint, sobald der Tarif gültig ist, und schreibt ihn nach `user_tariffs.json`. Im Szenarienkonfigurator steht er danach mit dem Zusatz **· Benutzertarif** zur Auswahl.
- **Prüfung:** Nach jedem Speichern oder Löschen prüft Earnie alle Tarife und die Szenarien, die sie verwenden, und zeigt Befunde als Fehlermeldung.
- **Löschen:** In der Übersicht den Tarif auswählen und **Löschen** klicken. Ein ungenutzter Tarif ist sofort entfernt. Wird er in einem Szenario verwendet, nennt Earnie die Szenarien und löscht erst nach **Trotzdem löschen**. Diese Szenarien meldet die Prüfung danach, bis dort ein anderer Tarif gewählt ist.
- **Teilen mit der Tarifdatenbank:** Benutzertarife lassen sich freiwillig an die kostenlose Earnie-TarEd-Tarifdatenbank senden, damit andere sie als Vorlage nutzen können. Dafür braucht es eine eigene Zustimmung im Abschnitt **Teilen mit der Tarifdatenbank** (Schalter **Teilen mit der Earnie-TarEd-Tarifdatenbank erlauben**), getrennt von der Nutzungsstatistik. Ohne Zustimmung sendet der Editor nichts und fragt beim Server nichts an. Auch mit Zustimmung ist kein Tarif vorausgewählt: Im Abschnitt *Teilen* des Editors wird jeder Tarif einzeln angehakt, vorher steht dort das genaue Paket. Gesendet wird nur der Tarif selbst (Typ, Produktname, Anbieter, Land, Preise, Gebühren, Regeln), keine Installations-ID, keine Adresse, keine Verbrauchsdaten und keine Notizen. Mit Zustimmung zeigt der Editor außerdem den Prüfstatus von Tarifen aus der Datenbank und kann Vorlagen laden. Der Schalter lässt sich jederzeit wieder ausschalten; bereits gesendete Tarife bleiben in der Datenbank. Mit `EARNIE_OFFLINE=1` oder `TARED_EXCHANGE_OFF=1` bleibt das Teilen auch mit Zustimmung aus.

Technik: [Benutzertarife](../konfiguration/preise.md#benutzertarife-usertariffsjson)

### Szenario-Explorer (Was-wäre-wenn-Analyse)

![Monatliche Stromkosten](../assets/Monatliche-Stromkosten.png)

*Szenario-Explorer: monatliche Stromkosten im Vergleich.*

Der Szenario-Explorer steht unter **Konfiguration → Szenario-Explorer**, sobald die Planungs-Konfiguration vollständig genug ist.

Er vergleicht eigene Szenarien mit dem Referenz-Szenario (dem Ist-Szenario) und mit weiteren Referenzen über einen langen Zeitraum, typischerweise 12 Monate (für Tests auch kürzer, z. B. nur März):

- **Optimierte Szenarien:** mit Earnie-Planung (Batterie und flexible Verbraucher, sofern im Szenario vorhanden). Das Referenz-Szenario ist immer dabei.
- **Historisch** (wählbar): das „nackte Haus“ ohne PV und ohne Speicher, mit den Tarifen des Referenz-Szenarios und ohne Lastverschiebung. Eine Grundgebühr des Einspeise-Anbieters fällt nicht an, denn ein Haus ohne PV und Speicher speist nicht ein.
- **Referenz ohne Speicher** (wählbar, je Szenario): Tarif und PV des Szenarios, ohne Speicher und ohne Lastverschiebung.
- **Wechselrichter-Eigenverbrauch** (wählbar, je Szenario): der Speicher des Szenarios im Eigenverbrauchsmodus des Wechselrichters, ohne Preislogik und ohne Lastverschiebung.

Der Szenario-Explorer ist kein tägliches Cockpit und ändert keine Steuerwerte an der Anlage.

> **Hinweis:** Die Ergebnisse sind Modellrechnungen. Live-Einsparungen können davon abweichen (Wetter, Verhalten, Tarifdetails, Grenzen der Hardware).

**Gleicher Jahresverbrauch:** Damit die Szenarien vergleichbar bleiben, hält Earnie den Gesamt-Jahresverbrauch in allen Szenarien gleich (Ausnahme: die Zeile Historisch, siehe [unten](#warum-weicht-historisch-beim-jahresverbrauch-ab)). Durch die Optimierung sind kleine Abweichungen möglich; sie werden angezeigt. Earnie reduziert den Verbrauch nicht – er optimiert nur, wann er anfällt.

#### Verbrauchsdaten erzeugen und prüfen

Vor oder beim Start einer Rechnung braucht der Szenario-Explorer eine belastbare **Lastgrundlage**:

- aus dem **Hausprofil** (Zeitpläne, thermische Modelle, Zeitfenster der flexiblen Verbraucher) und/oder
- aus historischen Verbrauchsdaten, falls vorhanden.

Die erzeugten Verbrauchsverläufe lassen sich im Explorer prüfen (Plausibilität, Monatsprofile). Stimmen Größenordnung oder Tagesgang nicht, zuerst Profil und Geräte korrigieren – sonst führen die Kostenvergleiche in die Irre.

Das Verbrauchsdiagramm zeigt die modellierte PV der Szenarien und braucht dafür Klimadaten aus dem Open-Meteo-Archiv. Antwortet das Archiv nicht (Zeitüberschreitung, Ratenlimit), steht an Stelle des Diagramms eine Fehlermeldung mit der Adresse und dem Grund; der Rest der Seite (Datenstatus, Szenarien, Start der Rechnung) bleibt nutzbar. Ein Neuladen der Seite versucht den Abruf erneut.

Ändern sich Parameter, aus denen der Verbrauch berechnet wird (Hausprofil, PV), müssen die Verbrauchsdaten **neu erzeugt** werden. Bis dahin bleibt der Start der Rechnung gesperrt.

**Lücken in den Verbrauchsdaten:** Szenario-Explorer und Backtesting rechnen nur mit lückenlosen Stundenwerten aus `cons_data.csv` (Verbrauch und PV). Fehlt eine Stunde oder ein ganzer Tag, den ein Rechenfenster braucht, bricht die Rechnung ab. Die Meldung nennt je Tag die fehlenden Uhrzeiten oder „keine Daten“. Abhilfe: den Zeitraum auf Tage mit vollständigen Daten einschränken oder die Verbrauchsdaten neu erzeugen. Zu beachten:

- Ein Rechenfenster kann über den Zeitraum hinausreichen: Mit Ladeplan eines E-Autos beginnt es am Vortag zur Abfahrtszeit, im Sonnenaufgangs-Modus reicht es vom Vortag bis zum Folgetag. Diese Tage müssen ebenfalls Daten haben.
- Am Tag der Umstellung auf Sommerzeit fehlt die Stunde 02:00 regulär; der Tag gilt mit 23 Stunden als vollständig.
- Mit **Verbrauchsdaten auf letzten Kalendermonat spiegeln** spiegelt Earnie einen Tag vor und einen Tag nach dem Zeitraum mit. Fehlen dafür Quellstunden, bricht schon das Spiegeln mit einer Liste der Lücken ab.

#### Szenario-Explorer ausführen

1. Die Auswahl der Szenarien prüfen und ggf. im Szenarienkonfigurator anpassen.
2. Optional **Verbrauchsdaten auf letzten Kalendermonat spiegeln (aktuelle Tarife)** aktivieren: Earnie legt die Verbrauchsmuster je Kalendermonat auf die letzten 12 vollständigen Monate, damit aktuelle Spot- und Tarifpreise gelten. Die CSV-Datei bleibt unverändert; die Auswahl wird in `scenario_explorer_conf` gespeichert.
3. Unter **Referenzen berechnen** ankreuzen, welche Vergleichsreihen der Lauf rechnen soll: **Historisch**, **Referenz ohne Speicher**, **Wechselrichter-Eigenverbrauch (L1)**. Die Auswahl gilt für alle aktiven Szenarien. Ohne Kreuz vergleicht der Explorer die Szenarien nur mit Live. Jede Referenz kostet Rechenzeit; Szenarien, die sich nur im Tarif unterscheiden, teilen sich die Rechnung.
4. Rechnung starten. Je nach Umfang kann das länger dauern.
5. Warten, bis die Auswertung fertig ist. Die Ergebnisse legt Earnie in der Laufzeitablage des Explorers ab.

**Lauf abbrechen:** Während der Rechnung steht im Fortschrittsblock die Schaltfläche **Abbrechen**. Earnie stoppt dann nach der gerade gerechneten Stunde und speichert nichts; die Ergebnisse des letzten vollständigen Laufs bleiben unverändert. Wer während der Rechnung eine andere Seite öffnet oder etwas anklickt, unterbricht nur die Anzeige: Die Rechnung läuft weiter, und beim nächsten Aufruf des Szenario-Explorers erscheinen Fortschritt und **Abbrechen** wieder. Nach einem Neuladen des Browser-Tabs ist der laufende Lauf nicht mehr sichtbar; er rechnet trotzdem zu Ende und speichert sein Ergebnis.

**Ein Lauf zur Zeit:** Auf einem Rechner läuft immer nur ein Lauf des Szenario-Explorers, denn alle Läufe teilen Fortschritt, Abbruch und Ergebnisablage. Wer einen zweiten Lauf startet, etwa in einem anderen Browser-Tab, bekommt eine Meldung und startet ihn nach dem Ende des ersten neu. Ist der erste Lauf abgestürzt, gibt Earnie die Sperre beim nächsten Start selbst frei.

> **Rechenzeit:** Earnie startet für jedes Szenario einen eigenen Prozess auf einem eigenen Prozessorkern. Auf Rechnern mit wenigen Kernen dauert die Rechnung entsprechend länger. Den Szenario-Explorer daher besser nicht auf der Hardware ausführen, die später den Live-Betrieb übernimmt.

**Was rechnet die Zeile „Historisch“?** Die zuvor erzeugte Last mit den Tarifen des Referenz-Szenarios, **ohne** PV und **ohne** Batterie. Die **Referenz ohne Speicher** rechnet dieselbe Last mit Tarif und PV-Ertrag des jeweiligen Szenarios; ein Szenario ohne PV mit dem Tarif von Live nimmt dafür die Zeile Historisch. Batterie und Lastverschiebung gehören zur **optimierten** Variante, nicht zu diesen Zeilen.

#### Ergebnisse des Szenario-Explorers

Die Auswertung umfasst unter anderem:

- **Gesamtkosten und -Verbrauch:** Tabelle mit Jahres Verbrauch, Speicher-Standby, Gesamtverbrauch, Jahres Kosten, Δ und Hinweis. Über der Tabelle wählt **Vergleichsbasis**, womit Δ jedes Szenario vergleicht: Live oder eine der gerechneten Referenzen; bei Referenz ohne Speicher und Wechselrichter-Eigenverbrauch zusätzlich die eigene Reihe des Szenarios oder die von Live. Der Wechsel rechnet nichts neu.
- **Kostenvergleich** je Monat (Referenz und optimierte Szenarien)
- **Monatsverläufe** und Plausibilitätsansichten
- Charts zu Leistung, Verbrauch und PV, je nach gewählter Ansicht

Die Ergebnisse sind eine **Entscheidungsgrundlage** für Investition und Tarifwahl, keine exakte Prognose der nächsten Stromrechnung. Eine Gewähr, dass sie genau so eintreffen, gibt es nicht.

Der volumetrische **Netznutzung Arbeitspreis** (Hausprofil) fließt in die Kosten ein. Trägt der Netzbereich ein **leistungsabhängiges Netzentgelt**, weist der Szenario-Explorer es je Kalendermonat aus. Die Planung kennt den Preis selbst nicht, die SE-Optimierung plant aber unter einer eingetragenen Bezugsgrenze.

<a id="gesamtkosten-jahres-verbrauch-kwh"></a>

##### Gesamtkosten und -Verbrauch: Jahres Verbrauch [kWh]

Alle Zeilen zählen dasselbe: den **gebuchten Hausverbrauch** der jeweiligen Zeitreihe. Das ist die Reihe, aus der Earnie auch Kosten, Bezug und Einspeisung berechnet. Jeder Zeitslot zählt dabei einmal. Die Fake-Jahresrechnungen zeigen unter „Verbrauch (Info)“ denselben Wert.


| Zeilentyp                            | Was die Spalte zählt                                                                               |
| ------------------------------------ | -------------------------------------------------------------------------------------------------- |
| **Historisch** (ohne Optimierung, …) | Last des Live-Hausprofils ohne PV und Batterie über dieselben Zeitfenster wie die Optimierung      |
| **Referenz ohne Speicher** (…)       | Last des Hausprofils des Szenarios über dieselben Zeitfenster wie die Optimierung                  |
| **Wechselrichter-Eigenverbrauch** | Grundlast und flexible Verbraucher mit derselben Energie wie die Optimierung, ohne Speicher-Standby |
| **Optimiertes Szenario**             | Gebuchte Last aus Grundlast und flexiblen Verbrauchern nach der Optimierung, ohne Speicher-Standby |


Die Spalte **Speicher-Standby** zeigt den Eigenverbrauch der Hausbatterie (`standby_power_kw`). Er erhöht Bezug und Kosten der optimierten Szenarien und ihrer Referenzen (die den Speicher behalten, nur ohne Optimierung), zählt aber nicht als Hausverbrauch. Die Zeile Historisch (ohne PV und Speicher) hat keinen Standby. Die Spalte **Gesamtverbrauch** ist Jahres Verbrauch plus Speicher-Standby: Bei optimierten Szenarien und Referenzen liegt sie um genau den Standby über Historisch. Der Pool-Filter zählt bei optimierten Szenarien mit seinem nativen Laufzeitfenster als feste Last, so wie in den Referenzen. Dasselbe gilt für eine **Dauerlast**: ein allgemeiner Verbraucher mit einem Lauf von 24 h an jedem Wochentag (z. B. Server, Dev-PC) wird in jedem Zeitslot mit seiner Nennleistung gebucht und nicht vom Optimierer verschoben, auch wenn er live an einer Powerstation hängt (deren Energie kommt ebenfalls aus dem Hausnetz).

<a id="warum-weicht-historisch-beim-jahresverbrauch-ab"></a>

**Warum weicht Historisch beim Jahresverbrauch ab?**

1. **Ist und Modell:** Die Zeile Historisch rechnet mit dem konfigurierten Live-Hausprofil, nicht mit dem gemessenen Zählerstand. Weichen Ist und Modell voneinander ab (unvollständige CSV, anderer Jahresverbrauch, synthetische Profile), unterscheidet sich die Spalte vom tatsächlich gemessenen Jahresverbrauch.
2. **Zeitfenster:** Referenzen und Optimierung rechnen über dieselben Zeitfenster (bei `sunrise_window` von Sonnenaufgang zu Sonnenaufgang). Decken sie trotzdem nicht dieselben Stunden ab, nennt die Spalte **Hinweis** die Zahl der abweichenden Stunden.
3. **PV und Batterie** verändern die Spalte „Jahres Verbrauch“ nicht. Gezählt wird der **Hausverbrauch** (Last), nicht der Netzbezug nach Abzug von PV und Speicher. Der Speicher-Standby steht in einer eigenen Spalte.
4. **Kleine Differenzen** zwischen Referenz und Optimierung desselben Szenarios sind normal (Lastverschiebung, Toleranz der Plausibilitätsprüfung).

Für den Abgleich von Ist und Modell eignen sich der Hauskonfigurator mit der Leistungsprofil-CSV sowie die Tabellen **Gesamtkosten und -Verbrauch** und **Verbrauchsvergleich** im Explorer.

Weicht der Jahresverbrauch einer Zeile um **mehr als 5 %** von der Live-Referenz ab, zeigt die Spalte **Hinweis** eine Warnung. Ausgenommen sind Szenarien mit einem anderen Heizsystem als die Live-Referenz, weil sich ihr Stromverbrauch gewollt ändert; den Strom eines Heizstabs rechnet Earnie vorher heraus. Dahinter kann ein Simulationsproblem stecken, das wir gerne nachvollziehen möchten. Melden Sie es am besten über **Info / About → Kontakt** als öffentliches Issue (ohne Zugangsdaten) oder senden Sie die Config-ZIP privat an `support@earnie-hems.com` – vielen Dank!

Technische Details: [Betriebsmodi – Szenario-Explorer](../ui/betriebsmodi.md#gesamtkosten-und--verbrauch) · [Historische Leistungsprofil-CSV](../konfiguration/verbrauchs-csv.md)

#### Nutzungsstatistik (optional)

Beim ersten Öffnen des Szenario-Explorers fragt Earnie, ob es anonym melden darf, dass diese Installation aktiv ist (Versionszähler). Fehlt der Szenario-Explorer in den UI-Modi, erscheint die Frage im Szenarienkonfigurator. So sehen wir, wie viele Installationen tatsächlich in Betrieb sind. Wenn Sie zustimmen, unterstützen Sie damit die Weiterentwicklung – ganz ohne Aufwand.

- **Was gesendet wird:** keine Preise, Orte, Gerätenamen oder Konfigurationsinhalte. Im Live-Betrieb kommt nur die Summe der **Earnie-Points** hinzu – eine grobe Kennzahl für die Größe der Anlage, die unter **Optimierer-Dienst** mit Aufschlüsselung angezeigt wird.
- **Freiwillig:** Die Zustimmung ist jederzeit widerrufbar und hat keinen Einfluss auf die Optimierung.
- **Einstellung:** Unter **Optimierer-Dienst** lässt sich die Zustimmung umschalten; **Was wird gesendet?** zeigt die exakte Feldliste.

Details, Berechnungsregel der Earnie-Points und Abschalten: [Betrieb – Nutzungsstatistik](../einrichtung/betrieb.md#nutzungsstatistik)

---



## Verbindung zu Smarthome

Überzeugt die Was-wäre-wenn-Analyse, folgt die Anbindung an die Smarthome-Steuerung. Earnie liefert **Sollwerte und Freigaben**; die eigentliche Schaltlogik (Wechselrichter, Wallbox, Relais) bleibt im Smarthome-Backend – auch aus Sicherheitsgründen oder bei Ausfall von Earnie.

Das Backend wird auf der Seite **Daemon Control → Smarthome-Backend** gewählt und bei Bedarf gewechselt. Welches Backend zur Anlage passt, erklärt [Smarthome-Backend wählen](../einrichtung/smarthome-backend-wahl.md). Für Loxone gibt es zusätzlich VI/VO-Vorlagen und Merker: [Loxone-Signale und Vorlagen](../referenz/loxone-signals.md) (auf Englisch).

### Vorbereitung der Smarthome-Konfiguration

Ausgangspunkt ist ein fertig konfiguriertes Haus: Hauskonfigurator und Ist-Szenario legen fest, welche Signale Earnie für den Live-Betrieb braucht.

1. **Gegebenenfalls Benutzer bzw. Token** am Smarthome-Backend anlegen – mit Rechten zum Lesen und Schreiben der benötigten IOs bzw. Entities.
2. **Signale aktivieren und Vorlagen exportieren:** Auf **Daemon Control → EHAL-Com** listet die **Signalliste** alle Signale des konfigurierten Hauses. Benötigte optionale Signale dort aktivieren, danach die Vorlagen für das Backend exportieren: bei Loxone eine ZIP mit VO- und VI-Vorlagen, bei Home Assistant ein YAML-Paket (Abschnitt **HA Push-Carrier**).
3. **Lese- und Schreibweg im Smarthome-Backend einrichten:** Anhand des Exports im Smarthome-Backend die Messwerte an Earnie senden (Lesen) und die Sollwerte von Earnie abholen (Schreiben über `status.json`, z. B. mit Loxone Virtual Inputs oder HA-Automationen).
4. **Verbindung prüfen:** Zurück auf **EHAL-Com** kontrollieren, ob **Live-Lesen** die Werte empfängt und **Live-Schreiben** bzw. die Match-Spalte der Signalliste den Abruf der Sollwerte bestätigt.
5. **Jahres-Leistungsprofile (optional):** per CSV-Upload hinterlegen ([Leistungsprofil-CSV](../konfiguration/verbrauchs-csv.md)). Die Offline-Daten für den Szenario-Explorer liegen danach in `cons_data.csv`.

Die einzelnen Schritte und Prüfkriterien beschreibt der Abschnitt [EHAL-Com](#ehal-com).

> **Hinweis (nur Loxone):** Auf **Smarthome-Backend** kann der **Loxone-Import** optional aus bestehenden Merker- und EFM-Namen typisierte Komponenten und Aktivierungen anlegen. Das betrifft ausschließlich Loxone – nicht Home Assistant oder OpenEMS. Die eigentliche Kommunikation läuft danach weiter über den VO-/VI-Export der Signalliste; Merker-Namen speichert Earnie nicht mehr als Binding-Werte.

Weitere Informationen: [Loxone-Anbindung](../einrichtung/loxone-anbindung.md) · [Home Assistant + evcc](../einrichtung/ha-evcc.md) · [EHAL-Com](../ui/ehal-com.md)

### Ist-Szenario (Szenarienkonfigurator)

Unter **Konfiguration → Szenarienkonfigurator** werden das Ist-Szenario und seine Bausteine gewählt (Hausprofil, Batterie, PV, Tarife). Die Bezeichnung des Ist-Szenarios ist fest.

Details: [PV & Batterie](../konfiguration/batterie-pv.md) · [Überblick](../konfiguration/overview.md)

### EHAL-Com

Die Seite **Daemon Control → EHAL-Com** bündelt die Kommunikation mit dem Smarthome-Backend: **Live-Lesen**, **Live-Schreiben** mit **Schreibtest** und die **Signalliste**. **Live-Schreiben** zeigt das Ergebnis des letzten Laufs, auch eines Laufs im Silent-Modus.

#### Kommunikation einrichten: empfohlene Reihenfolge

Die Schritte 1–2 und 6–8 gelten für alle Backends. Bei Lesen und Schreiben (Schritte 3–5) unterscheiden sich **Loxone / Home Assistant** (Push und `status.json`) von **OpenEMS** (Adapter über die REST-API).

1. **Backend wählen und Zugang hinterlegen:** Zugangsdaten und Backend-Wechsel liegen auf der Seite **Daemon Control → Smarthome-Backend** (Anbindung). Erst danach erscheinen **EHAL-Com** und **Optimierer-Dienst**.
2. **Signalliste prüfen:** Die Signalliste ist für jedes Backend der Vertrag zwischen Earnie und Smarthome. Sie zeigt je Signal die Richtung (Lesen oder Schreiben), die EHAL-ID, Bedeutung und Einheit sowie, ob es Pflicht oder optional und ob es aktiviert ist. Pflichtsignale aktiviert Earnie beim Speichern der Komponenten im Hauskonfigurator; optionale Signale werden hier zugeschaltet.
3. **Vorlagen exportieren (Loxone und Home Assistant):** Aus den aktivierten Signalen erzeugt die Seite die Vorlagen für das Smarthome-Backend (Loxone: ZIP mit VO- und VI-Vorlagen; Home Assistant: YAML-Paket unter **HA Push-Carrier**). Nach Änderungen an den aktivierten Signalen den Export erneut erzeugen. OpenEMS hat keinen solchen Export; die Signalliste und die Kanalzuordnung im Lab reichen.
4. **Lesen einrichten:**
   - **Loxone / Home Assistant:** Das Smarthome-Backend sendet die Messwerte (`sens_*`, `get_*`) regelmäßig an Earnie (Push, standardmäßig alle 10 Sekunden) – bei Loxone über Virtual Outputs, bei Home Assistant über das YAML-Paket.
   - **OpenEMS:** Earnie liest die Messwerte selbst aus den OpenEMS-Kanälen über den OpenEMS-Adapter (REST-API). Details: [OpenEMS-Lab](../einrichtung/openems-lab.md).
   - **MQTT:** Das Smarthome sendet die Messwerte an den Broker, Earnie liest sie dort. Details: [MQTT-Broker](../einrichtung/mqtt-broker.md).
5. **Schreiben einrichten:**
   - **Loxone / Home Assistant:** Earnie veröffentlicht Sollwerte und Freigaben (`set_*`) in `status.json`. Das Smarthome-Backend ruft sie im selben Takt ab und setzt sie auf die Geräte um (Loxone Virtual Inputs bzw. HA-Automationen). Schaltlogik und Schutzfunktionen bleiben dabei im Smarthome-Backend.
   - **OpenEMS:** Earnie schreibt die Sollwerte über denselben Adapter direkt in die OpenEMS-Kanäle (z. B. ESS-Sollleistung). Ein Abruf von `status.json` durch den Hub entfällt. Lab-Pfad: [OpenEMS-Lab](../einrichtung/openems-lab.md).
   - **MQTT:** Earnie sendet die Sollwerte an den Broker, das Smarthome übernimmt sie. Der Rückfall auf sichere Werte bei einem Ausfall gehört ins Smarthome. Details: [MQTT-Broker](../einrichtung/mqtt-broker.md#sollwerte-übernehmen).
6. **Lesen OK:** In **Live-Lesen** zeigen alle Pflichtwerte den Status **OK**. **Kein Mapping** bedeutet, dass das Signal nicht aktiviert ist, und nicht, dass der Wert 0 ist. Die Spalte **Match** der Signalliste zeigt, wann ein Wert zuletzt eingetroffen ist (bei Push-Backends) bzw. wann der Adapter zuletzt gelesen hat.
7. **Schreiben OK:** Der **Schreibtest** unter **Live-Schreiben** sendet einzelne Sollwerte gezielt, die Reaktion der Anlage lässt sich so direkt kontrollieren. Er ist nur bei ausgeschaltetem Silent-Modus nutzbar und fragt vor jedem Schreiben nach. Bei Loxone und Home Assistant zeigt die Spalte **Match** für Schreibsignale, wann das Smarthome-Backend `status.json` zuletzt abgerufen hat, bei MQTT, wann der Broker den Wert bestätigt hat und ob das Smarthome ihn zurückgemeldet hat.
8. **Monitor plausibel:** Den Optimierer-Dienst zunächst im Silent-Modus laufen lassen und Plan und Ist-Werte im [Monitor](#monitor) vergleichen. Passt beides, auf **Loud** umschalten.

#### Silent / Loud und Abwesenheitsmodus

- **Silent / Loud:** Der Umschalter liegt auf der Seite [Optimierer-Dienst](#optimierer-dienst) (gespeichert in `runtime/local_settings.json`). Sollwerte erreichen das Smarthome-Backend nur im Loud-Modus und bei laufendem Dienst. Beim Umschalten auf Silent gibt Earnie die letzten Sollwerte einmal frei (Batterie Automatik, Wärmepumpe Normalbetrieb; E-Auto und Freigaben bleiben unverändert).
- **Abwesenheitsmodus:** Das Signal ist das EHAL-Feld `sens_absent_mode`; es wird in der **Signalliste** aktiviert (Loxone-Namenskatalog: `Earnie_Abwesend`; siehe [EHAL-Com](../ui/ehal-com.md), [Loxone-Signale](../referenz/loxone-signals.md) (auf Englisch)).

#### Backend-spezifische Details

- **Loxone:** [Loxone-Anbindung](../einrichtung/loxone-anbindung.md) · [Loxone-Signale und Vorlagen](../referenz/loxone-signals.md) (auf Englisch). Optional und **nur Loxone:** Loxone-Import auf **Smarthome-Backend** (siehe Hinweis unter [Vorbereitung](#vorbereitung-der-smarthome-konfiguration)); zusätzlich `python -m scripts.verify_loxone_setup`.
- **Home Assistant:** [Home Assistant + evcc](../einrichtung/ha-evcc.md)
- **OpenEMS:** [OpenEMS-Lab](../einrichtung/openems-lab.md)
- **MQTT:** [MQTT-Broker](../einrichtung/mqtt-broker.md) – mit dem Pflichtschritt „Rückfall im Smarthome“; erst danach gibst du die Sollwerte frei
- **Alle Backends:** Signalnamen, Feldlisten und vollständige Checkliste unter [EHAL-Com](../ui/ehal-com.md).

---



## Live-Betrieb

Im Produktivbetrieb läuft der Optimierer dauerhaft: unter Docker gemeinsam mit der Oberfläche, lokal über `python main.py`. Er rechnet im **15-Minuten-Takt** (oder sofort, wenn das Smarthome-Backend eine Optimierung anfordert) und plant in **Viertelstunden-Slots**.

Für die laufende Viertelstunde rechnet Earnie mit dem gemessenen Verbrauch und der gemessenen PV-Leistung, danach mit der Prognose. Der Verbrauch des Hauses ohne die gesteuerten Geräte (Grundlast) ist dabei der mittlere Wert (Median) der letzten fünf Minuten; melden die Geräte mehr Leistung, als das Haus bekommt, gilt für die Grundlast die Prognose. Wird die PV gerade abgeregelt, gilt die Prognose, wenn sie höher ist: Der Messwert zeigt dann nicht, wie viel die Anlage liefern könnte.

Die Abschnitte folgen der Navigation: zuerst die Seiten unter **Betrieb** (Cockpit, Monitor, Manuelle Geräte, Analyse Verbrauch & Kosten), danach der Optimierer-Dienst unter **Daemon Control**.

### Cockpit

Das **Cockpit** unter **Betrieb → Cockpit** ist die Alltagsansicht für den Haushalt. Es zeigt Karten untereinander, am Handy in einer Spalte. Der Link **Zum Monitor** unten führt zur ausführlichen Ansicht mit allen Charts.

Neben dem Seitentitel steht, wie viel du mit Earnie insgesamt gespart hast, darunter seit wann gezählt wird. Es ist dieselbe Zahl wie im Monitor, aus dem Ersparnis-Buch. Gibt es noch keine Zahl, steht dort der Grund.

1. **Was Earnie gerade tut:** ein Satz mit Grund, z. B. „Die Sonne lädt gerade die Batterie.“. Was gerade fließt, stammt aus denselben Messwerten wie das Bild darunter; Preise und Späteres stammen aus dem Plan. Darunter stehen die Uhrzeit des letzten Plans und ob Earnie die Anlage erreicht.
2. **Energie gerade:** ein Bild deiner Anlage auf Sechseckfeldern, live gemessen, siehe [Energie gerade](#energie-gerade).
3. **Je E-Auto:** angeschlossen oder nicht, Ladestand und eine geschätzte Reichweite („ca.“, mit 18 kWh je 100 km gerechnet), darunter die Eingaben.
4. **Abwesenheit:** siehe unten.
5. **So plant Earnie:** die nächsten Schritte aus dem Plan der kommenden 24 Stunden, z. B. „17 Uhr · 🔋 versorgt das Haus“, der Preis jetzt, die günstigsten zwei Stunden und die geplante Sonnenenergie für den Rest von heute und für morgen. Schwankt der Preis um weniger als 2 ct (z. B. bei einem Festpreis), fehlen die günstigsten zwei Stunden. **Die nächsten 24 Stunden im Bild** klappt die [Zeitachse](#zeitachse-im-cockpit) auf.
6. **Mit Earnie gespart:** aufgeklappt die Ersparnis mit dem Chart „Ersparnis“ aus dem Monitor (Chart 2).

Fehlt ein Gerät, fehlt seine Karte. Ohne aktuellen Plan sagt der erste Satz das, und die Karte „So plant Earnie“ fehlt. Kann Earnie einen Live-Wert nicht lesen, steht das auf der Karte.

Die offene Seite aktualisiert sich von selbst: der Satz oben, „Energie gerade“ sowie Stecker und Ladestand der E-Autos alle 10 Sekunden (einstellbar in `config.json` unter `ui.fragment_refresh_status_sec`), „So plant Earnie“ jede Minute (`ui.fragment_refresh_charts_sec`). Eine Änderung dieser Zeiten gilt nach einem Neustart der Oberfläche. Begonnene Eingaben bleiben dabei stehen. Weil das Smarthome seine Werte in Abständen sendet, folgt das Bild einer Änderung im Haus mit einigen Sekunden Verzögerung.

**Eingaben:** Im Cockpit lassen sich die Alltagswünsche einstellen, die sonst nur die Smarthome-Oberfläche anbietet. Je E-Auto:

- **Fertig um:** bis wann das Auto geladen sein soll. Die Änderung gilt bis zu dieser Uhrzeit.
- **Ladeziel (%):** bis zu welchem Ladestand Earnie lädt. Gilt bis zur Fertig-um-Zeit des laufenden Ladevorgangs.
- **⚡ Jetzt laden:** lädt sofort bis zum Ladeziel, ohne auf günstigen Strom zu warten. Gilt bis zur Fertig-um-Zeit; Abstecken beendet es nicht. Meldet das Smarthome einen Sofort-Mindestladestand unter dem Ladeziel (z. B. 15 %), bleibt der Schalter aus, und darunter steht „Bis mindestens 15 % lädt Earnie immer sofort“. Ausschalten stellt diesen Mindestladestand wieder her. Nach dem Ausschalten lädt das Auto nur weiter, wenn der neue Plan es gerade vorsieht.
- **Ausnahmen beenden:** zurück zu den Werten aus dem Smarthome bzw. dem Hausprofil.

**Ab wann eine Änderung gilt:** Etwa 10 Sekunden nach deiner letzten Eingabe rechnet Earnie einmal neu, statt auf die nächste Viertelstunde zu warten. Stellst du mehrere Werte hintereinander ein, gelten sie alle zusammen in diesem einen Lauf. Bis der neue Plan steht, vergeht noch die Rechenzeit; läuft gerade eine Berechnung, kommt deine Änderung direkt danach an die Reihe. Das gilt für alle Eingaben je E-Auto, den Wochenplan und die Abwesenheit. Ist der Optimierer-Dienst nicht erreichbar, steht das auf der Karte: Die Änderung ist gespeichert und gilt ab seinem nächsten Lauf.

Diese Eingaben gelten **nur bis zur nächsten Fertig-Zeit**. Darunter steht je E-Auto **📅 Jede Woche (Hausprofil)**: der dauerhafte Ladeplan mit zwei Zeilen, **Werktage (Mo–Fr)** und **Wochenende (Sa–So)**. Je Zeile: Laden an diesem Tagtyp ein oder aus und **Fertig um** (volle Stunde). Wie voll das Auto wird, bestimmt das **Ladeziel**, nicht der Wochenplan. Eine Änderung speichert Earnie sofort im Hausprofil; sie erscheint auch im Hauskonfigurator (E-Auto → Ladeplan). Mindestens ein Tagtyp braucht einen Ladeplan. Wird ein Tagtyp aus- und wieder eingeschaltet, gilt sein letzter Plan mit Ankunft, Fertig-Zeit und Rest-SOC; nach einem Neuladen der Seite beginnt er mit der Vorgabe. Unter jeder eingeschalteten Zeile stehen Ankunft und Rest-SOC, mit denen Earnie rechnet. Beide lassen sich nur im Hauskonfigurator ändern. Der **Rest-SOC** ist der Ladestand, mit dem das Auto voraussichtlich heimkommt: Damit schätzt Earnie den Bedarf, solange das Auto weg oder sein Ladestand nicht bekannt ist. Ein höherer Rest-SOC bedeutet also weniger Ladeenergie. Ist das Auto angesteckt und sein Ladestand bekannt, rechnet Earnie mit dem gemessenen Wert.

Unter jeder Eingabe steht, woher der gültige Wert kommt: „im Cockpit geändert … · gilt bis …“, „aus dem Smarthome“ oder „Standard aus dem Hausprofil“. Ist im Smarthome kein Wecker gestellt, gilt die Zeit aus dem Hausprofil („kein Wecker im Smarthome · Standard aus dem Hausprofil“). Hat das Hausprofil für heute keinen Ladeplan, bleibt **Fertig um** leer („Heute kein Ladeplan im Hausprofil“). Ist das Ladeziel aus dem Smarthome noch nicht gelesen, steht dort „Ladeziel: noch nicht gelesen“, und **Jetzt laden** lässt sich erst einschalten, wenn der Wert da ist. Das Einschalten von **Jetzt laden** braucht eine Zeit bei **Fertig um**, denn bis dahin gilt die Änderung; das Ausschalten nur dann, wenn das Smarthome selbst sofortiges Laden bis zum Ladeziel verlangt. Cockpit und Smarthome dürfen denselben Wert ändern; es gilt die **jüngste Änderung**. Ändert jemand den Wert danach im Smarthome, gilt wieder der Smarthome-Wert. Ändern beide fast gleichzeitig (innerhalb von 15 Minuten), gilt der Smarthome-Wert. Ein Neustart von Earnie schaltet nichts um. Die Smarthome-Oberfläche zeigt nach einer Cockpit-Änderung weiter ihren eigenen Wert an.

**Abwesenheit:** **Ich bin verreist** mit **Zurück am** (Voreinstellung: in einer Woche) schaltet den Abwesenheitsmodus bis zum Rückkehrdatum ein (siehe [Abwesenheitsmodus](../konfiguration/flexible-verbraucher.md#abwesenheitsmodus-live)). Ein Rückkehrdatum ist Pflicht. Meldet das Smarthome Abwesenheit, gilt sie zusätzlich; aufheben lässt sie sich nur im Smarthome.

Sind die gespeicherten Eingaben nicht lesbar, zeigt das Cockpit den Fehler und **Eingaben zurücksetzen**; Earnie plant bis dahin ohne die Cockpit-Werte.

#### Energie gerade

Oben stehen die PV-Felder, in der Mitte Haus und Batterien, unten die Verbraucher. Das Stromnetz steht abgesetzt daneben, weil es nicht zum Haus gehört. Die PV-Felder hängen an einer gemeinsamen Leitung zum Haus, die Verbraucher an einer zweiten; sie zweigt zu jedem Gerät ab. Die Linien bewegen sich in die Richtung, in die der Strom fließt: je dicker, desto mehr Leistung. Die Farbe nennt die Hauptquelle: gelb Sonne, grün Batterie, weiß Netz. Eine dünne Linie heißt, dass gerade nichts fließt. Leistungen stehen mit höchstens drei Ziffern da, unter 1 kW in Watt, darüber in Kilowatt (847 W, 2,34 kW, 11,5 kW). Unter 50 W zeigen PV, Geräte und Netz statt einer Zahl „aus“ oder beim Stromnetz „Pause“. Sind in deinem Betriebssystem die Animationseffekte ausgeschaltet, steht das Bild still.

- **Himmel:** Links oben steht das Wetter aus der Prognose: große Sonne bei klarem Himmel (unter 25 % Bewölkung), Sonne mit Wolke bei wechselndem und nur Wolken bei trübem Wetter (ab 80 %), nachts der Mond. Eine kleine Sonne oder ein kleiner Mond ohne Wolken und Sterne heißt, dass Earnie die Bewölkung gerade nicht kennt. Darunter steht die Außentemperatur: vom Außenfühler, wenn einer zugeordnet ist (`sens_temperature_outside`) und einen Wert liefert, sonst aus der Wetterprognose. Woher der Wert stammt, zeigt der Hinweis, wenn du mit der Maus darauf zeigst. Kennt Earnie keinen der beiden Werte, fehlt die Anzeige.
- **Stromnetz:** Darüber stehen die Preise je kWh aus dem Plan: „→“ (vom Netz zum Haus) für den Bezug mit Netzentgelt und Mehrwertsteuer, „←“ (vom Haus zum Netz) für die Einspeisung. Grün ist im Vergleich der nächsten 24 Stunden gut für dich, gelb mittel, rot schlecht; bei einem Festpreis sind sie gelb. Fließt Strom, zeigt das Feld, was der Bezug pro Stunde kostet (−) oder die Einspeisung bringt (+), gerechnet mit der Leistung von jetzt. Unter dem Bild steht dasselbe als Satz. Ohne aktuellen Plan fehlen Preise und Betrag.
- **Haus:** der Verbrauch ohne die Geräte, die einen eigenen Messwert haben. Earnie errechnet ihn aus den übrigen Zahlen im Bild: PV, Netzbezug und Entladen der Batterie ergeben zusammen Haus, Geräte, Laden der Batterie und Einspeisung. Durch das Runden kann die Summe der angezeigten Zahlen etwas abweichen. Weil die Zähler nicht ganz genau messen, kann sie auch um rund 150 W abweichen, wenn das Haus fast nichts braucht.
- **„ca.“ beim Stromnetz:** Das Smarthome sendet jeden Messwert einzeln, und der Netzzähler folgt einem Gerät manchmal erst nach bis zu einer Minute. Ändert sich die Leistung der Geräte deutlich und der Netzzähler noch nicht, behält das Haus seinen letzten passenden Wert, und Earnie berechnet das Netz daraus. Das gilt höchstens zwei Minuten, dann zählen die Messwerte. Liefert in dieser Zeit in Wahrheit die Batterie den Strom und ihr Messwert kommt ebenfalls verspätet, ist der berechnete Netzwert zu hoch.
- **Haus „unklar“:** Die Geräte melden mehr, als im Haus ankommt, und Earnie hat keinen passenden Wert von kurz davor, zum Beispiel gleich nach dem Öffnen der Seite. Bleibt es so stehen, stimmt wahrscheinlich ein Messwert oder seine Zuordnung nicht.
- **Batterie:** Fünf Balken zeigen den Ladestand. Beim Laden blinkt der nächste Balken, beim Entladen der oberste gefüllte. Bis 100 W steht dort „wartet“ mit 0 W: So viel braucht die Batterie oft schon für sich selbst, auch wenn Earnie sie voll hält. Bei mehreren Batterien steht die Leistung für alle zusammen, dann blinkt kein Balken.
- **E-Auto:** mit Ladestand, wenn Earnie ihn lesen kann. Ist kein Auto angesteckt, steht dort eine freie Wallbox. Ohne Stecker-Signal zeigt Earnie immer das Auto. Können Autos an verschiedenen Wallboxen laden, steht je Wallbox ein Feld; „Auto ?“ heißt, dass Earnie das angesteckte Auto noch nicht erkannt hat.
- **„kein Wert“:** Das Gerät hat keinen eigenen Messwert, sein Verbrauch steckt beim Haus.
- **Namen:** PV-Felder und Verbraucher tragen ihre Bezeichnung aus dem Hauskonfigurator. Ist sie zu lang für das Feld, lässt Earnie zuerst die Wörter weg, die auch ein anderer Name enthält („PV-Anlage Dach Süd“ und „PV-Anlage Dach Nord“ werden zu „Süd“ und „Nord“), und kürzt dann mit „…“. Den vollen Namen nennt die Zeile unter dem Bild. Bei Batterien steht der Name nur im Hinweis, wenn du mit der Maus darauf zeigst; bei mehreren nennt ihn auch die Zeile unter dem Bild.
- **PV-Felder:** Zwei oder drei Felder erscheinen einzeln, wenn jedes einen Messwert hat und die Summe bis auf 10 % zur gesamten PV-Leistung passt (die Felder teilen sich dann diese Leistung), sonst ein Feld „PV“ mit der Summe.
- **Mehr als fünf Verbraucher:** Das fünfte Feld fasst die übrigen unter „Weitere“ zusammen.

#### Zeitachse im Cockpit

**So plant Earnie → Die nächsten 24 Stunden im Bild** zeigt untereinander auf gemeinsamer Zeitachse:

- ☀️ die geplante Sonnenleistung,
- der Preisstreifen (grün günstig, gelb mittel, rot teuer; bei einem Festpreis ganz gelb),
- 🔋 wann die Batterie lädt (blau) oder das Haus versorgt (rot),
- 🚗 wann ein Auto lädt, mit der Marke „⏰ Fertig-Zeit · Ladeziel“,
- ♨️ wann die Wärmepumpe läuft.

Eine senkrechte Linie markiert „jetzt“. Eine Zeile fehlt, wenn es das Gerät nicht gibt und der Plan es nicht nutzt.

#### Startseite und Beispielhaus

**Startseite:** Earnie öffnet mit dem Cockpit oder mit dem Monitor. Unten auf beiden Seiten steht, welche der beiden die Startseite ist; auf der anderen legt **Als Startseite verwenden** sie fest. Die Wahl gilt ab dem nächsten Öffnen von Earnie und steht in `config.json` unter `ui.start_page`. Ohne Wahl gilt die Voreinstellung der Installation (Umgebungsvariable `EARNIE_DEFAULT_START_PAGE`, siehe [Container](../einrichtung/container.md)), sonst der Monitor.

Die Seiten haben feste Adressen: `/cockpit` und `/monitor`. Die Startseite öffnet zusätzlich unter der Adresse der App ohne Pfad.

**Beispielhaus (Demo-Modus):** Zum Vorführen ohne eigene Anlage zeigt das Cockpit ein ausgedachtes Haus mit PV, Hausbatterie, Wärmepumpe und einem E-Auto an einem sonnigen Tag, auf den ein trüber folgt. Preise, Wetter und Verbrauch sind erfunden, den Plan dazu rechnet Earnie wie bei einer echten Anlage. Ein blauer Hinweis **Beispielhaus** mit der Uhrzeit steht oben auf der Seite. Die Uhr steht zuerst auf 17:30 Uhr: Das Auto ist gerade heimgekommen. In der Seitenleiste lässt **Zeitraffer → Abspielen** den Tag von 7:00 bis 7:00 Uhr laufen, eine Stunde dauert 8 Sekunden. Der Zeitraffer hält bei jeder Szene an (abschaltbar), und jede Szene lässt sich direkt wählen. Am Ende stehen die Stromkosten dieses Tages neben denen desselben Hauses mit demselben Tarif, aber ohne Earnie: Dort lädt das Auto sofort nach dem Anstecken, die Wärmepumpe läuft gleichmäßig, und die Batterie nimmt nur Sonnenstrom auf. Daneben steht, wie voll die Batterie in beiden Häusern noch ist. Es ist ein einzelner Beispieltag, kein Durchschnitt; die Ersparnis von 312 € ist ebenfalls nur ein Beispielwert. Alle Eingaben und der Wochenplan lassen sich bedienen: Nach einer Änderung von Fertig-Zeit, Ladeziel oder **Jetzt laden** plant Earnie den Rest des Tages neu. Die Abwesenheit ändert nur den Status-Satz. Ein Sprung zu einer früheren Szene und **Neue Testperson** löschen die Eingaben. Die Eingaben gelten nur im geöffneten Browser-Tab, nichts davon wird gespeichert. Der Link zum Monitor, die Startseiten-Wahl und der Chart unter **Mit Earnie gespart** fehlen. Eingeschaltet wird der Demo-Modus mit der Umgebungsvariable `EARNIE_COCKPIT_DEMO=1` (siehe [Container](../einrichtung/container.md#beispielhaus-für-vorführungen)).

### Monitor

![Earnie Monitor](../assets/Live-Monitoring-Chart1-2.png)

*Monitor (Chart 1): Vergangenheit, laufender Plan und Preisprognose in einem Sunset-2-Sunset-Fenster.*

Gibt es E-Autos mit dynamischer Wallbox-Zuordnung, steht oben der Abschnitt **Wallboxen**: je Wallbox frei, angesteckt und noch nicht erkannt, Probeladung läuft, oder das zugeordnete Auto mit dem Beleg (Steckabgleich, Probeladung, Auswahl von Hand). Bei einer angesteckten Wallbox wird das Auto aus der Liste gewählt und mit **Zuordnen** bestätigt; der Optimierer-Dienst übernimmt die Auswahl sofort. Ein dynamisches Auto, das noch nicht zugeordnet ist, plant Earnie mit **Prognose, wenn nicht angeschlossen** gegen die freien Wallboxen; Sollwerte bekommt es erst nach der Zuordnung.

Der Monitor unter **Betrieb → Monitor** (Sunset-2-Sunset) zeigt Vergangenheit, Gegenwart und Vorausschau in einem Cockpit. Am Desktop umfasst das Fenster SA₀→SA₂ (SA = Sonnenaufgang), auf dem Smartphone wird es in Abschnitte von Sonnenaufgang zu Sonnenaufgang geteilt. Chart 1, SoC-Linien und Sankey: [Charts & Panels](../ui/charts.md) · Modus: [Betriebsmodi](../ui/betriebsmodi.md)

**Abwesenheitsmodus:** Ist er wirksam (Abwesenheit im Cockpit und/oder Smarthome-Signal `sens_absent_mode`), erscheint oben der Hinweis „Abwesenheitsmodus aktiv“ mit der Quelle. Verbraucher mit der Option „Inaktiv wenn abwesend“ fallen dann aus der Live-Optimierung – außer der Haus-Wärme, die mit abgesenkter Temperatur weiterläuft. Die Energiereserven virtueller Powerstations hält Earnie in dieser Zeit nicht. Nach der Rückkehr lädt es sie preisoptimal wieder auf.

**Schnee auf den Modulen:** Liegt Schnee auf der PV, setzt man beim betroffenen PV-Feld den Haken **❄️ <Feld> verschneit**. Die Haken erscheinen auf dem Monitor, wenn die Temperaturprognose heute oder morgen Frost hat oder ein Feld markiert ist. Earnie plant dieses Feld dann ohne PV-Ertrag, bis laut Temperaturprognose der erste Tag ohne Frost vorbei ist, und lädt bei Bedarf günstig aus dem Netz. Der Schalter endet von selbst, sobald die PV etwa 45 Minuten lang (3 Viertelstunden) wieder mindestens die Hälfte der Prognose liefert, nach einem ganzen Tag ohne Frost oder spätestens nach 14 Tagen; von Hand durch Entfernen des Hakens. Details: [Schnee auf den Modulen](../konfiguration/batterie-pv.md#schnee-schalter)

**Leistungsabhängiges Netzentgelt:** Mit einer Bezugsgrenze im Ist-Szenario oder einem leistungsabhängigen Netzentgelt des Netzbereichs im laufenden Monat zeigt der Monitor unter Chart 2 (Bereich „Earnie-Effekt“) die Monatsspitze, die abgerechnete Leistung (mindestens die Mindestleistung), den Betrag des Monats bisher (brutto) und was ein kW mehr Spitze diesen Monat kostet. Ist im Monat noch nichts gemessen, steht „unbekannt“, nie 0. Kann der letzte Plan die Grenze in einzelnen Viertelstunden nicht halten, erscheint eine Warnung mit Anzahl, erster Viertelstunde und Hauptursache; die Einzelheiten und gemessene Überschreitungen stehen unter „Details zur Bezugsgrenze“. Hinweise nennen eine Grenze unter der Mindestleistung, eine noch inaktive Grenze und Zyklen, die die Grenze nicht eingeplant haben. Im Beobachtungsmodus kommt eine zweite Zeile dazu: die gemessene und die geschätzte Spitze seit Beginn der Beobachtung (ohne und mit Earnie), die geschätzte Ersparnis beim leistungsabhängigen Netzentgelt zwischen beiden und die Mehrkosten für Strom im aktuellen Plan; die Details listen die Viertelstunden, in denen Earnie eingegriffen hätte. Der Wert ist Earnies eigene Messung; maßgeblich ist die Abrechnung des Netzbetreibers. Details: [Betriebsmodi](../ui/betriebsmodi.md#sunset-2-sunset-seite-monitor)

**Mit Earnie gespart:** Die Kachel unter der Überschrift „Earnie-Effekt“, über Chart 2, zeigt das Ergebnis aller abgeschlossenen Sonnenaufgangs-Tage seit Beginn der Zählung, mit Datum und Anzahl der Tage. Darunter steht der laufende Tag („Heute bisher (vorläufig)“) mit denselben Zahlen wie in Chart 2, sobald der Tag gebuchte Viertelstunden hat. War Earnie insgesamt teurer, heißt die Kachel „Mit Earnie mehr ausgegeben“.

- **Vergleich:** gleiche PV, gleiche Preise und je Gerät der gleiche Tagesverbrauch, aber zur gewohnten Zeit: Geräte so, wie das Hausprofil sie beschreibt (eingestellte Startzeit, Wärmemodell), der Poolfilter in seinem eigenen Fenster, das E-Auto ab dem Einstecken mit voller Leistung, ein Heizstab neben Gas, Öl oder Pellets aus und seine Wärme aus dem Brennstoff; eine Hausbatterie im Herstellermodus (Eigenverbrauch), mehrere Hausbatterien als eine gemeinsame Batterie. Die Vergleichsbatterie hat dieselben Lade- und Entladegrenzen und dieselbe Energiereserve wie die echte Batterie zur selben Zeit. Grundlage sind die gemessenen Werte, keine Planwerte.
- **Laufender Tag:** Bis zum Tagesabschluss zählt nur die Batterie. Erst dann steht fest, wie viel Energie jedes Gerät bekommen hat; verschobene Geräte, E-Auto und Heizstab kommen dann dazu.
- **Grenzen:** Die gewohnte Zeit ist das Modell aus dem Hausprofil, nicht der tatsächliche Tagesablauf. Gemessene Verbrauchsprofile nimmt das Buch bewusst nicht: Sie stammen aus der Zeit, in der Earnie die Geräte schon verschiebt. Geräte ohne eigenen Zähler zählen zur gemessenen Zeit, der Hilfetext der Kachel nennt sie. Was Powerstations aus ihrem Speicher liefern, ist nicht bewertet; ihr Laden zählt zur tatsächlichen Zeit.
- **Ohne Hausbatterie:** Das Buch läuft auch dann; die Vergleichsanlage hat keine Batterie und es gibt keine SoC-Korrektur.
- **Genauigkeit:** Das Ergebnis hängt vom eingestellten Batterie-Wirkungsgrad ab und ist keine Stromrechnung. Einzelne Tage schwanken, aussagekräftig sind längere Zeiträume.
- **Unvollständige Tage:** Tage mit weniger als 80 % gebuchten Viertelstunden zählen mit. Der Hilfetext der Kachel nennt ihre Anzahl, Chart 2 markiert sie mit „unvollständig“.

**Ersparnis in Chart 2:** Chart 2 ist eine Kontoansicht: Zwei Linien zeigen den Kontostand seit Fensterstart mit und ohne Earnie (links von Jetzt gebucht aus dem Ersparnis-Buch, rechts der Plan gegen BL Ziel); fällt eine Linie, wird bezahlt. Die Fläche zwischen den Linien ist grün, wo die Linie mit Earnie oben liegt, sonst rot. Mit **Gemeinsamer Start** (Standard) beginnen beide bei 0 € (Abstand bei Jetzt = bisher, am Ende = gesamt), mit dem Umschalter **Ist bei Jetzt** treffen sich die Linien bei Jetzt (Abstand am Ende = erwartet, „Bisher“ als Label bei Jetzt). Das Panel darunter prüft, ob beide Seiten mit demselben Verbrauch gerechnet wurden. Beträge stehen ohne Vorzeichen, die Bedeutung als Wort dabei („gespart“, „mehr ausgegeben“). Das Dezimalzeichen folgt der Sprache des Browsers: Steht in den Spracheinstellungen Englisch vor Deutsch, zeigt Earnie einen Punkt (`2.18 €`), sonst ein Komma (`2,18 €`). Das gilt auch für kWh, kW und Prozent, für Tabellen und für die Achsen der Charts. Nur Eingabefelder zeigen weiter einen Punkt. Die SoC-Korrektur steht als eigenes Label, abgeschlossene Tage zeigen ihr **Ergebnis** aus dem Buch, ein Fenster ohne Vergangenheit den **Plan**. Details: [Charts](../ui/charts.md#chart-2-kontostand-mit-und-ohne-earnie).

#### Chart 1: Plan und SoC-Linien

Rechts von **Jetzt** zeigt Chart 1 genau den Plan, den Earnie in diesem Lauf an die Anlage gesendet hat. Findet die Optimierung keinen gültigen Plan, stellt Earnie die Batterie auf Automatik; Chart 1 zeigt dann „kein Plan (Automatik)“ statt eines Verlaufs, bis ein späterer Lauf wieder einen Plan hat.

Ab **Jetzt** können zwei SoC-Verläufe zu sehen sein: **SoC** (Plan der Optimierung) und **SoC BL Ziel** (Gegenprobe ohne smarte Batterie und ohne preisabhängige Lastverschiebung, mit denselben Lade- und Entladegrenzen wie der Plan, aber ohne virtuelle Reserve). Kurzfassung und Farben: [Charts & Panels – Chart 1](../ui/charts.md#chart-1-leistung-soc--preis)

### Manuelle Geräte

Die Seite **Betrieb → Manuelle Geräte** zeigt alle Verbraucher mit der Rolle **manuell**. Im Hauskonfigurator wird je Gerät unter **Unterstützung** eine von zwei Varianten gewählt:

- **Start-Empfehlung:** Sterne und optional ein Tagesplan. Geplante Läufe erscheinen in Chart 1.
- **Energiereserve:** Status der Powerstation und Trigger. Die Reserve hält Earnie nur in den einzelnen Slots, in denen Strom aus der Batterie billiger ist als aus dem Netz; davor lädt er sie in den günstigsten Slots auf. Bei flachen Preisen hält er keine Reserve. Details: [Virtuelle Powerstation](../konfiguration/batterie-pv.md#virtuelle-powerstation-carve-out).

<a id="analyse-verbrauch-kosten"></a>

### Analyse Verbrauch & Kosten

Die Seite **Betrieb → Analyse Verbrauch & Kosten** gibt es nur im Live-Betrieb mit bestehender Smarthome-Verbindung (UI-Modus `live_environment`). Ganz oben steht der **Kontostand mit und ohne Earnie** für den gewählten Zeitraum, aus dem Ersparnis-Buch und in derselben Darstellung wie Chart 2 im Monitor: Zwei Linien zeigen den Kontostand seit Fensterstart, mit **Gemeinsamer Start** (Standard) beginnen beide bei 0 € (der Abstand am Ende ist die Ersparnis des Zeitraums), mit dem Umschalter **Ist bei Jetzt** enden beide am Fensterende. Weil bei mehreren Wochen die Gesamtkosten die Skala bestimmen, zeigt ein Panel darunter die **Ersparnis seit Fensterstart** allein: grün gespart, rot mehr ausgegeben. Unvollständige Tage sind markiert; die SoC-Korrekturen der abgeschlossenen Tage stecken in keinem Abstand, eine Zeile unter dem Chart nennt ihre Summe.

Darunter wertet die Seite das Produktiv-Log aus:

- die letzten **7** oder **28 Tage** (verschiebbar; gilt auch für den Kontostand),
- eine Kennzahl für die letzten **365 Tage** vorhandener Log-Daten,
- Batterieflüsse,
- den **Wärmeinhalt** (Simulation und Ist) aus der Live-Historie.

Details in der App und unter [Betriebsmodi](../ui/betriebsmodi.md).

### Optimierer-Dienst

Die Seite **Daemon Control → Optimierer-Dienst** steuert den Dienst, der im Hintergrund die Anlage regelt:

- **Dienst:** Start, Stopp und Neustart.
- **Jetzt neu berechnen:** Der Dienst rechnet im Viertelstunden-Takt (:00 / :15 / :30 / :45) neu und kurz nach einer Eingabe im Cockpit. Konfigurationsänderungen auf anderen Seiten, z. B. an Tarifen, Hausprofil oder Szenario, wirken erst im nächsten Lauf. Die Schaltfläche stößt sofort einen Lauf an. Sie ist nur aktiv, wenn der Dienst läuft und eine Konfigurationsdatei seit dem letzten Lauf geändert wurde. Ein Neustart des Dienstes beschleunigt nichts.
- **Silent / Loud:** Im Silent-Modus schreibt der Dienst keine Sollwerte an das Smarthome-Backend, im Loud-Modus schon (siehe [EHAL-Com](#ehal-com)). Das Cockpit zeigt dann „Earnie beobachtet nur und steuert nichts (Silent).“
- **Dienst-Log:** `earnie.log` mit Level-Filter (Standard: INFO und höher), automatischer Aktualisierung alle 10 Sekunden und der Schaltfläche **Gehe nach Oben**.

Details: [Betrieb](../einrichtung/betrieb.md)

---



<a id="kurz-checkliste-go-live"></a>

## Kurz-Checkliste: vom ersten Start zum Go-Live

1. Installieren (Docker oder Greenfield) und die Oberfläche öffnen.
2. **Einrichtung** und **Hauskonfigurator:** Haus, PV und Batterie über den Assistenten anlegen, dann Wärme, Auto, Pool und Geräte ergänzen.
3. **Szenarienkonfigurator:** Ist-Szenario und Vergleichsvarianten bilden.
4. **Szenario-Explorer:** Verbrauch prüfen, Rechnung starten, Ergebnisse bewerten.
5. **Smarthome-Backend:** Backend wählen und Zugang speichern ([Smarthome-Backend wählen](../einrichtung/smarthome-backend-wahl.md)). Danach auf **EHAL-Com** die Vorlagen aus der Signalliste exportieren, Lesen und Schreiben im Smarthome-Backend einrichten und die Verbindung prüfen ([EHAL-Com](#ehal-com)).
6. Ist-Szenario und EHAL-Com prüfen, dann auf **Optimierer-Dienst** von Silent auf Loud umschalten.
7. Den Dienst dauerhaft laufen lassen, den Monitor beobachten und nachjustieren.

Bei Fragen helfen die [Anwender-Dokumentation](../README.md) und die Hover-Hilfe zu `config.json` im Code-Editor (Schema). Bleibt etwas unklar, melden Sie sich gerne über die [Support-Kanäle](#support).

### Lizenzbedingungen

Earnie ist **Source-Available** und für die **private, nicht-kommerzielle Nutzung** in Privathaushalten vorgesehen. Kommerzielle Nutzung, Weiterverkauf und SaaS-Angebote sind nur mit schriftlicher Zustimmung erlaubt.

Die Software wird „wie besehen“ bereitgestellt. Eingriffe in Speicher und Großverbraucher erfolgen auf eigenes Risiko.

Für alle, die Konfiguration und Wartung nicht selbst übernehmen möchten, sind kommerzielle Angebote geplant.

Vollständige Bedingungen: [LICENSE.md](../../LICENSE.md).

### Datenquellen und Lizenzen

Earnie rechnet mit frei verfügbaren Daten, deren Lizenz eine Nennung der Quelle verlangt. Seiten, die solche Daten oder daraus berechnete Werte zeigen, nennen die Quellen in einer kleinen Zeile am Seitenende. Das Beispielhaus im Cockpit hat erfundene Daten und deshalb keine solche Zeile.

- **Wetterdaten:** [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Earnie rechnet daraus z. B. PV-Ertrag, Wärmebedarf und Preisprognose.
  - **Prognose:** Open-Meteo wählt das Wettermodell nach dem Standort. In Mitteleuropa ist das vor allem ICON des Deutschen Wetterdienstes (DWD), ergänzt um globale Modelle, u. a. von ECMWF. Für die Preisprognose fragt Earnie Punkte in zwölf Ländern Europas ab. Dort kommen auch Modelle anderer Wetterdienste dazu, z. B. von Météo-France, KNMI, DMI und MET Norway.
  - **Archiv:** Vergangene Jahre stammen aus Wettermodellen von ECMWF und aus ERA5 des Copernicus-Klimadienstes. Enthält veränderte Informationen des Copernicus Climate Change Service (2026). Weder die Europäische Kommission noch ECMWF sind für die Verwendung dieser Informationen verantwortlich.
- **Börsenpreise und EU-Stromerzeugung:** u. a. [Energy-Charts](https://energy-charts.info) (Fraunhofer ISE), Preise von Bundesnetzagentur | SMARD.de, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Earnie rechnet daraus Strompreise und Preisprognose. Weitere Preisquellen im Live-Betrieb: [Preise](../konfiguration/preise.md).
- **Ortssuche im Einrichtungsassistenten:** [GeoNames](https://www.geonames.org/) über [Open-Meteo.com](https://open-meteo.com/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

### Banner der Wahrheit

Ein kurzes Attributions-Banner kennzeichnet Earnie und seine Nutzungsbedingungen: Name, Hinweis auf die nicht-kommerzielle Nutzung, Link zum offiziellen Repository und Version. Es erscheint in der Sidebar unter **Info / About** (unten) und zusätzlich am unteren Ende des Hauptbereichs.

Bei erkennbar inoffiziellen oder veränderten Builds (z. B. abweichende Git-Remote) kann zusätzlich ein Warnhinweis erscheinen. Das Banner ist bewusst gut sichtbar.

Unter **Info / About** stehen außerdem der vollständige **Hardware-Fingerprint** (kopierbar) und der Registry-Status (`unbound`, `valid` bzw. gebunden, `mismatch` oder `invalid_sig`). Die Registry ist optional und blockiert den Start nicht.

### Hardware-Registry (`earnie_registry.json`)

Die Datei `earnie_registry.json` bindet eine Earnie-Installation einmalig an ihren Hardware-Fingerprint (Host und optional Smarthome-IDs). Ohne diese Datei bleibt die private Nutzung möglich; der Status lautet dann `unbound`.

Die signierte Datei lässt sich **nicht selbst erzeugen**. Earnie berechnet nur den Fingerprint, die Datei stellt das Earnie-Projekt aus (derzeit per E-Mail, später ggf. über ein Cloud-Portal). Offizielle Images prüfen die Signatur mit einem öffentlichen Schlüssel; der private Schlüssel bleibt beim Aussteller.

**Datei anfordern:**

1. Earnie starten (Docker oder lokal).
2. In der Sidebar **Info / About** öffnen und den vollständigen, 64-stelligen **Hardware-Fingerprint** kopieren (Anzeige als Code-Block).
3. Alternativ auf dem Host (Projektwurzel, mit Python-Umgebung):
  ```text
   python -m scripts.print_hardware_fingerprint
  ```
   Die Ausgabe enthält `fingerprint=` (vollständig) und `fingerprint_display=` (Kurzform).
4. Über **Info / About → Registry per E-Mail anfordern** an `support@earnie-hems.com` senden. Betreff („Earnie Registry“), Fingerprint und Datenschutzhinweis sind im Mailtext bereits enthalten.
  - Die Speicherung der Absenderadresse für Supportzwecke ist standardmäßig aus (**Nein**, DSGVO); bei Bedarf auf **Ja** stellen.
  - Optional das Support-Paket (**Sichern & Übertragen**) an die Mail anhängen oder mit einem Upload-Code [direkt aus Earnie senden](../einrichtung/betrieb.md#an-earnie-senden) – nicht in öffentlichen GitHub-Issues.
5. Die Antwort enthält die Datei `earnie_registry.json`.
6. Datei ablegen:

  | Installation         | Ablageort                                                     |
  | -------------------- | ------------------------------------------------------------- |
  | Docker / typisch     | `earnie_env/runtime/earnie_registry.json`                     |
  | eigener Runtime-Pfad | Ordner aus `EARNIE_RUNTIME_PATH` bzw. `…/runtime/`            |
  | abweichender Pfad    | Umgebungsvariable `EARNIE_REGISTRY_PATH` auf die Datei setzen |

7. Oberfläche neu laden und unter **Info / About** prüfen. Die Registry sollte als `valid` erscheinen.
  - **mismatch:** Fingerprint und Datei passen nicht mehr zusammen (z. B. anderer Host) – neuen Fingerprint senden und die Datei neu anfordern.
  - **invalid_sig:** Die Datei ist beschädigt oder nicht gültig signiert – neu anfordern.
   In beiden Fällen startet Earnie trotzdem (weiche Prüfung).

**Inhalt der Datei (kurz):** Fingerprint, Ausstellungszeit, optional ein Ablaufdatum, Aussteller und eine Ed25519-Signatur. Eine selbst gebaute Datei ohne passende Signatur ist ungültig (`invalid_sig`).
