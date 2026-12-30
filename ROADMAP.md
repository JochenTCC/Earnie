# Roadmap

Earnie wird in Increments von acht Wochen entwickelt, die aus vier Sprints bestehen. Diese Seite zeigt die Ziele des laufenden Increments und danach die Themen, an denen Earnie weiterentwickelt wird. Die Themen haben keine Reihenfolge: Was in ein Increment kommt, wird erst bei dessen Planung entschieden. Die Arbeit des laufenden Sprints steht im [Backlog](backlog/Sprint.md), Erledigtes in [Backlog-Erledigt.md](backlog/Backlog-Erledigt.md).

## Ziele im Increment 2027/1 (Januar und Februar 2027)

Das Increment bringt die Version 2.9:

- **Einfachere Einrichtung:** Ein Assistent führt mit Fragen in Alltagssprache durch die erste Einrichtung. Nach Tests mit Haushalten wird er verbessert.
- **Cockpit für den Alltag:** Eine einfache Seite zeigt, was Earnie gerade tut und warum, was es vorhat und was es gespart hat. Dort lassen sich auch die Alltagswünsche einstellen.
- **Anbindung über MQTT:** Eine erste Version spricht mit dem Smarthome nur über einen MQTT-Broker.
- **Wärmepumpe:** Earnie soll die Wärmepumpe seltener starten lassen und das Haus auf Wunsch als Wärmespeicher nutzen.
- **Abgaben und Netzentgelte 2027:** Die neuen Werte kommen in den Katalog, auch solche, die erst im Lauf des Jahres gelten.
- **Vorlagen für Home Assistant und Loxone:** Sie sollen sich ohne Nacharbeit importieren lassen.
- **Support:** Support-Pakete lassen sich direkt aus Earnie verschlüsselt übermitteln.

## Themen

- **Wärmepumpe und Wärmespeicher:** Earnie soll Wärmepumpe und Heizstab vorausschauend steuern.
- **Leistungsabhängige Netzentgelte:** Earnie soll die monatliche Spitzenleistung selbst planen, statt nur eine vom Benutzer gewählte Grenze einzuhalten.
- **Prognosen:** Die Prognosen für PV-Ertrag, Grundlast und Strompreis sollen genauer werden, u. a. mit weiteren PV-Prognosequellen.
- **Einrichtung:** Die Einrichtung soll nur nach den Angaben fragen, die das Ergebnis spürbar beeinflussen.
- **Anlagen mit mehreren Zählern:** Earnie soll Anlagen mit Unterzählern, mehreren Batterien und mehreren Wechselrichtern vollständig abbilden.
- **Anbindung:** Earnie soll mehr Geräte über MQTT, Home Assistant, Loxone und OpenEMS ansteuern.
- **Bedienung:** Diagramme, Hausprofil und Szenario-Editor sollen übersichtlicher und einfacher zu bedienen werden.
- **Cockpit:** Tests mit Haushalten klären, wie verständlich die Seite ist und wie sie zu Entscheidungen anregt, ohne zu bevormunden.

## Wünsche und Ideen

Wünsche und Ideen nehmen wir gern über [GitHub Issues](https://github.com/JochenTCC/Earnie/issues) entgegen. Bei der Planung eines Increments prüfen wir die offenen Issues und übernehmen passende Wünsche ins Backlog.
