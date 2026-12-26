# Roadmap

Diese Seite zeigt die Themen, an denen Earnie nach der laufenden Version weiterentwickelt wird. Sie nennt keine Termine und keine Reihenfolge: Was in eine Version kommt, wird erst bei deren Planung entschieden. Die Arbeit an der laufenden Version steht im [Backlog](backlog/Backlog.md), Erledigtes in [Backlog-Erledigt.md](backlog/Backlog-Erledigt.md).

## Themen

- **Wärmepumpe und Wärmespeicher:** Earnie soll Wärmepumpe und Heizstab vorausschauend steuern, mit einem Modell aus Speicher und Gebäude und einer Leistungszahl, die von der Außentemperatur abhängt.
- **Leistungsabhängige Netzentgelte:** Earnie soll die monatliche Spitzenleistung selbst planen, statt nur eine vom Benutzer gewählte Grenze einzuhalten.
- **Prognosen:** Die Prognosen für PV-Ertrag, Grundlast und Strompreis sollen genauer werden, u. a. mit weiteren PV-Prognosequellen und einer Korrektur aus gemessenen Werten.
- **Einrichtung:** Die Einrichtung soll nur nach den Angaben fragen, die das Ergebnis spürbar beeinflussen. Werte, die Earnie selbst aus den Messdaten erkennen kann, sollen nicht mehr eingegeben werden müssen.
- **Anlagen mit mehreren Zählern:** Earnie soll Anlagen mit Unterzählern, mehreren Batterien und mehreren Wechselrichtern vollständig abbilden.
- **Anbindung:** Earnie soll Zustand und Plan auch über MQTT bereitstellen und mehr Geräte über Home Assistant, Loxone und OpenEMS ansteuern.
- **Bedienung:** Diagramme, Hausprofil und Szenario-Editor sollen übersichtlicher und einfacher zu bedienen werden.
- **Cockpit für den Alltag:** Eine einfache Seite soll in Alltagssprache zeigen, was Earnie gerade tut und warum, was es vorhat und was es gespart hat. Dort lassen sich auch die Alltagswünsche einstellen, etwa wann das Auto wie voll sein soll oder dass niemand zu Hause ist, ohne Umweg über die Smarthome-Oberfläche. Eine erste Fassung mit Karten und einer Zeitachse des Tages gibt es schon, dazu ein Beispielhaus zum Vorführen. Wie verständlich die Seite ist und wie sie zu Entscheidungen anregt, ohne zu bevormunden, klären Tests mit Haushalten.
- **Support:** Support-Pakete sollen kleiner werden und sich direkt aus Earnie übermitteln lassen.

## Wünsche und Ideen

Wünsche und Ideen nehmen wir gern über [GitHub Issues](https://github.com/JochenTCC/Earnie/issues) entgegen. Bei der Planung einer Version prüfen wir die offenen Issues und übernehmen passende Wünsche ins Backlog.
