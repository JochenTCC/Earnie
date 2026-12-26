# Betrieb

Diese Seite beschreibt, was nach einem Update passiert, wie Optimierer-Dienst und App zusammenarbeiten und welche Laufzeitdateien entstehen.

## Update und Migration

Earnie entwickelt sein **Datenmodell** laufend weiter, also die Form, in der Haus, Komponenten, Szenarien und Signale in den Konfigurationsdateien stehen. Damit Ihre individuelle Konfiguration nach einem Update weiter passt, bringt Earnie sie mit dem **Migrations-Assistenten** automatisch auf den neuesten Stand des Datenmodells:

- **Keine Handarbeit:** Sie müssen die Konfigurationsdateien nicht selbst umschreiben. Ihre Einstellungen, Ihr Haus und Ihre Szenarien bleiben erhalten.
- **Nachvollziehbar:** Der Assistent zeigt vorher, was sich ändert, und fragt nach, wo eine Entscheidung nötig ist.
- **Sicher:** Vor jeder Änderung legt Earnie ein Backup an.

So läuft die neue Version direkt mit Ihrer bisherigen Konfiguration weiter.

Nach einem Image- oder Add-on-Update startet der Assistent, wenn sich die Form der Pack-Dateien ändert (strukturelle Schritte). Davon zu unterscheiden sind fehlende Keys in `config.json` nach einem Upgrade: Dort fehlen nur neue Einstellungsfelder (siehe [Container → Config-Updates](container.md#config-updates-nach-programm-upgrade)). Eine Ausnahme bildet der Block `scenario_explorer_conf`: Fehlende Einträge dort ergänzt die Migration selbst (siehe unten).

Der Assistent ergänzt außerdem die Netzbereiche Ihrer `grid_fees.json` um Netzverlustentgelt, bundesweite Abgaben und feste Beträge. Ihre Bezugspreise steigen dadurch, in Vorarlberg um rund 1,3 Cent/kWh brutto, und ältere Ergebnisse sind nicht mehr direkt vergleichbar. Weicht Ihr Arbeitspreis von der Verordnung ab, fragt der Assistent je Netzbereich nach. Eigene Netzbereiche in `user_grid_fees.json` bleiben unverändert.

### Ablauf

1. Earnie startet im **Migrationsmodus**. Verfügbar ist nur der Assistent (plus Log/Debug), **kein** normaler Hauskonfigurator und **kein** Auto-Start von `main.py`.
2. Der Assistent zeigt einen Hinweis (inkl. letzter laufender Version), die ausstehenden Schritte und JSON-Diffs. Ggf. stellt er Fragen und nennt manuelle To-dos außerhalb von Earnie.
3. **Backup anlegen und migrieren** legt zuerst ein Backup an, schreibt danach die neuen JSON-Dateien und zeigt den Report.
4. **Weiter zur App** lädt die normale UI. Der Optimierer-Dienst startet nur, wenn der Auto-Start aktiv ist, und zwar sofort nach erfolgreicher Migration (die Berichtsseite zeigt PID oder Fehler); sonst lässt er sich unter **Optimierer-Dienst** starten. Schlägt der Start fehl, bleibt die Migration gültig: Dienst unter **Optimierer-Dienst** starten oder den Container neu starten, bis dahin antwortet der EHAL-Port nicht.

Bringt eine Version neue Schritte mit, informieren die Release Notes vorab darüber (Abschnitt **Migration**).

Ein Schritt schreibt Verbraucher-Bindings von Legacy-`flex.{Kennung}.*` auf die typisierten Schlüssel `consumer.` / `heatpump.` / `pool.` um (gleiche Form wie Signalliste und `status.json`). Bei widersprüchlichen Merkernamen blockiert die Migration mit Hinweis auf den betroffenen Verbraucher.

Ein weiterer Schritt entfernt das flache Anlagen-PV-Mapping (`plant.ehal_bindings.sens_pv_production_active`). Bei genau einem netzgekoppelten Wechselrichter mit PV wird die Merker-/Entity-Adresse auf `inv.{id}.sens_inv_power_pv` übernommen; bei mehreren Wechselrichtern blockiert die Migration mit Hinweis, die WR-PV-Mappings manuell zu setzen.

Ein weiterer Schritt aktiviert fehlende Pflichtsignale als leere Schlüssel in `ehal_bindings`. Bei Loxone gehört bei jedem Speicher mit `control: full` der Steuerbefehl `ess.{slug}.set_ess_mode` dazu; danach die Virtual-In-Vorlage aus der Signalliste neu exportieren (siehe [Loxone-Anbindung](loxone-anbindung.md#batteriesteuerung)).

Ein weiterer Schritt ergänzt fehlende Einträge unter `scenario_explorer_conf` in `config.json` mit den Standardwerten aus der mitgelieferten `config.example.json`, z. B. `season_mirror_to_last_month` oder `export_price_series`. Vorhandene Einträge bleiben unverändert.

### Datenmodell 5: Netznutzung und Tarifformat

Beim Wechsel auf Datenmodell 5 laufen in **einem** Assistenten-Lauf (ein Backup) zwei Schritte:

- **`dm5.netznutzung_split`:** Das Hausprofil-Objekt `netznutzung` enthält nur noch den Netzbereich (`area_id`, Pflicht) und die Messart. Ein eigener Arbeitspreis (`area_id: null` mit `base_cent_kwh`) wird unverändert zum Benutzer-Netzbereich `user_<Hausprofil-ID>` in `user_grid_fees.json`. Hat ein Hausprofil weder Netzbereich noch eigenen Wert (oder `0`), fragt der Assistent: Katalog-Netzbereich wählen oder `user_<Hausprofil-ID>` (eigener Netzbereich mit 0 Cent/kWh, bewusst kein Netzentgelt). Details: [Preise](../konfiguration/preise.md#eigener-arbeitspreis-benutzer-netzbereich).
- **`tf1.tariff_format`:** `tariffs.json`, `user_tariffs.json`, `grid_fees.json` und `user_grid_fees.json` erhalten `tariff_format: 1`; `earnie_data_model` verschwindet aus `tariffs.json`. Für jeden Benutzertarif ohne `vat_percent` fragt der Assistent den USt-Satz ab (Pflicht, `0` erlaubt). Der Standardsatz des Landes (AT 20 %, DE 19 %, CH 8,1 %) steht als Vorschlag daneben und wird nur nach Klick auf **Vorschlag übernehmen** eingetragen.

Ebenfalls im selben Lauf verschiebt **`dm5.heating_systems`** die Wärmeerzeugung jeder Haus-Wärme (`heat_source`, `nominal_power_kw`, `min_on_quarterhours`, `heat_storage`, Heizstab in `parts`) in einen neuen Eintrag des Heizsystem-Katalogs `heating_systems[]` in `components.json` (Kennung `heating_<Hausprofil-ID>`, bei Kollision mit `_2`, `_3` …). Der Verbraucher behält den Wärmebedarf des Gebäudes und bekommt den Verweis `heating_system_id`. Die Ergebnisse bleiben gleich. Der Schritt erkennt auch Konfigurationen, die `dm5.heat_source` schon hinter sich haben. Details: [Heizsystem](../konfiguration/flexible-verbraucher.md#haus-wärme-heizsystem-heating_system_id).

Danach verschiebt **`dm5.house_thermal`** die Gebäudedaten der Haus-Wärme (Wohnfläche, HWB, Gebäudeklasse, Bauweise, Solltemperatur, Heizgrenze, Toleranz, Verlustkoeffizient, Absenkung bei Abwesenheit) vom Verbraucher in den Block `thermal` des Hausprofils und `persons` auf das Hausprofil. Jedes Hausprofil bekommt den Schalter `heating_enabled` („Heizung betrachten“): an bei einem Haus mit Haus-Wärme, sonst aus. Der Solarthermie-Kollektor bleibt am Verbraucher. Die Ergebnisse bleiben gleich. Zwei Haus-Wärme-Verbraucher in einem Hausprofil stoppen die Migration mit Hinweis. Details: [Gebäude / Wärmebedarf](../konfiguration/flexible-verbraucher.md#gebäude--wärmebedarf-hausprofil).

Zuletzt ersetzt **`dm5.heating_power`** in jedem Eintrag des Heizsystem-Katalogs die Nennleistung `nominal_power_kw` durch die Heizleistung `heating_power_kw` (kW thermisch): Nennleistung × JAZ bei einer Wärmepumpe, Nennleistung × Nutzungsgrad bei allen anderen Quellen. Earnie rechnet beim Laden mit Heizleistung / JAZ bzw. Nutzungsgrad wieder dieselbe elektrische Leistung aus, die Ergebnisse bleiben gleich. Brennstoffquellen verlieren die Mindestlaufzeit `min_on_quarterhours`. Ein Eintrag mit Nennleistung 0 bekommt keine Heizleistung; Earnie lehnt ihn dann beim Laden ab, bis die Heizleistung in `components.json` eingetragen ist. Details: [Heizsystem](../konfiguration/flexible-verbraucher.md#haus-wärme-heizsystem-heating_system_id).

**`dm5.vat_deductible`** schreibt in jedes Hausprofil `vat_deductible: false` (Vorsteuerabzug, Standard). Earnie wertet das Feld noch nicht aus, die Ergebnisse bleiben gleich. Details: [USt-Abzug](../konfiguration/flexible-verbraucher.md#personen-richtwert-haushaltsstrom).

**`dm5.house_gains`** schreibt die Gewinnfaktoren aus: `internal_gain_factor` an jeden Verbraucher (Geräte 0,8; E-Auto, Pool, Poolfilter und Haus Wärme 0), `internal_gain_factor: 0` an jeden Heizstab im Heizsystem-Katalog (`components.json`) und `baseload_internal_gain_factor: 0.8` an jedes Hausprofil. Jeder Gebäudeblock bekommt `solar_gains` mit `enabled: false` und den SUSI-Vorschlägen für die Fensterflächen; eingeschaltet wird im Hauskonfigurator. Vorhandene Werte bleiben stehen. **Die Ergebnisse ändern sich einmal für jedes Haus mit „Heizung betrachten“:** Der HWB gilt jetzt je m² Bruttogrundfläche (ohne Angabe Wohnfläche × 1,25, also rund 25 % mehr Jahres-Heizwärme als bisher), die internen Gewinne werden eingerechnet, und H wird so kalibriert, dass die Heizwärme nach Gewinnen beim HWB × BGF liegt. Wer den HWB bisher bewusst auf die Wohnfläche umgerechnet hat, trägt die Bruttogrundfläche ein oder passt den HWB an. Details: [Heizwärme und Gewinne](../konfiguration/flexible-verbraucher.md#heizwaerme-und-gewinne).

**`dm5.house_cooling`** schreibt `cooling_enabled: false` an jedes Hausprofil und entfernt das frühere Verbraucherfeld `appliance_kind` („Geräteart“). Eine Klimaanlage ist jetzt die Kühlung des Hausmodells, siehe [Kühlung](../konfiguration/flexible-verbraucher.md#kuehlung). Für jeden Verbraucher, der als Klimaanlage markiert war, zeigt der Assistent einen manuellen Schritt: die Klimaanlage im Hauskonfigurator unter **Kühlung** eintragen und „Kühlung betrachten“ einschalten, danach den alten Verbraucher entfernen, sonst zählt ihr Strom doppelt. Bis dahin zählt sie nicht mehr in den Earnie-Points.

Im selben Lauf ersetzt **`dm5.heat_source`** das Feld `heat_pump_type` der Haus-Wärme durch die Wärmequelle `heat_source` (`{"type": "heat_pump", "heat_pump_type": …}`). Fehlte `heat_pump_type`, schreibt der Schritt `luft`; das war bisher der Standardwert. Ein unbekannter Wert stoppt die Migration mit Hinweis. Details: [Wärmequelle](../konfiguration/flexible-verbraucher.md#haus-wärme-wärmequelle-heat_source).

Ohne diese Migration lädt Earnie Hausprofile mit `base_cent_kwh`, ohne `area_id`, mit `heat_pump_type` oder mit der Wärmeerzeugung direkt an der Haus-Wärme (ohne `heating_system_id`) und Tarifdateien ohne `tariff_format` nicht; die Meldung verweist auf den Assistenten.

### Datenmodell 6: Wallboxen

Beim Wechsel auf Datenmodell 6 läuft der Schritt **`dm6.wallboxes`**. Die Wallbox ist jetzt ein eigener Anlagenteil in `components.json` (`wallboxes[]`), wie Batterien und Wechselrichter. Das E-Auto bleibt ein Verbraucher im Hausprofil. Die Ladegrenzen stehen nicht mehr als Leistung (kW) am E-Auto, sondern als **Ladestrom (A)** an Auto und Wallbox:

- **Je E-Auto eine Wallbox** mit derselben Kennung, damit die EHAL-IDs `evcs.<Kennung>.*` gleich bleiben. Die Lade-Bindings des E-Autos (`sens_evcs_active_power`, `sens_evcs_connected`, `get_evcs_nominal_current`, `set_evcs_max_current`, `set_evcs_mode`) ziehen zur Wallbox um, die Auto-Bindings (SoC, Ladeziel, Fertig-um) bleiben am E-Auto.
- **Strom statt Leistung:** `nominal_power_kw` und `min_power_kw` werden mit der bisherigen Spannung und Phasenzahl in `max_current_a` und `min_current_a` umgerechnet (ohne Angabe 230 V und 1 Phase, wie bisher). Die Werte stehen an Auto **und** Wallbox, Spannung und Phasen an der Wallbox, die Phasen zusätzlich am Auto. Die Felder `nominal_power_voltage_v` und `nominal_power_phases` in `charging_schedule` entfallen.
- **Feste Zuordnung:** Jedes E-Auto bekommt `wallbox_assignment` mit `mode: fixed` und seiner Wallbox.

Earnie rechnet mit dem Paar aus Auto und Wallbox: größerer Mindeststrom, kleinerer Höchststrom, kleinere Phasenzahl, Leistung = Strom × Spannung der Wallbox × Phasen. Für ein migriertes Paar ergibt das genau die bisherige Leistung, die Ergebnisse bleiben gleich.

Steht dasselbe E-Auto (gleiche Kennung) in mehreren Hausprofilen, legt der Schritt eine gemeinsame Wallbox an, solange Leistung, Spannung, Phasen und Lade-Bindings übereinstimmen. Unterscheiden sie sich, stoppt die Migration mit Hinweis auf das Hausprofil: Ein E-Auto gehört zu genau einem Hausprofil. Vor der Migration die Werte angleichen oder das E-Auto in einem Profil umbenennen.

Ist bei einem E-Auto keine Ladeleistung oder 0 kW eingetragen, fragt der Schritt danach: Bisher hat Earnie ein solches E-Auto nicht geplant, eine Wallbox braucht aber eine Ladeleistung über 0. Ab dann plant Earnie das E-Auto mit; soll das nicht sein, das E-Auto nach der Migration im Hausprofil entfernen.

Im selben Datenmodell entfernt **`dm6.debug_dump_flag_removal`** den Schalter `ui.chart_debug_capture_enabled` aus `config.json`: Das Support-Paket ist immer verfügbar (Seitenleiste → **Sichern & Übertragen**). Bleibt der Schlüssel stehen, lädt Earnie die Config nicht. Ein noch vorhandener Eintrag in `runtime/local_settings.json` oder die Umgebungsvariable `EARNIE_UI_CHART_DEBUG_CAPTURE_ENABLED` blockieren nichts; Earnie schreibt nur eine Warnung ins Log – beides bitte entfernen.

Ebenfalls in Datenmodell 6 entfernt **`dm6.scenario_own_reference_removal`** den Szenario-Schalter `own_reference` („Eigene Referenz ohne Optimierung“) aus `backtesting_scenarios.json`: Welche Referenzen der Szenario-Explorer rechnet, wählen jetzt drei Kästchen je Lauf ([Referenzen wählen](../ui/betriebsmodi.md#referenzen-wählen)). Steht beim Ist-Szenario `"enabled": false`, setzt der Schritt es auf `true`, weil das Ist-Szenario im Szenario-Explorer immer läuft. Bleibt einer der beiden Einträge stehen, lädt Earnie die Szenarien nicht.

Ohne die Wallbox-Migration lädt Earnie Hausprofile mit `nominal_power_kw` oder `min_power_kw` am E-Auto nicht; die Meldung verweist auf den Assistenten. Details: [E-Auto und Wallbox](../konfiguration/flexible-verbraucher.md#e-auto-und-wallbox-ladestrom).

**`dm6.pv_dc_loss`** schreibt an jedes PV-Feld in `components.json` die DC-Verluste `dc_loss_fraction: 0.1` (10 %). Earnie rechnet die Open-Meteo-Einstrahlung mit der Modultemperatur und diesen Verlusten in PV-Leistung um. **Die Ergebnisse ändern sich einmal:** Der modellierte PV-Ertrag im Szenarien-Explorer, im Jahresmodell und in der PV-Prognose aus Open-Meteo sinkt um rund 15–20 %. Die Prognose von forecast.solar bleibt gleich. Ohne den Schritt lädt Earnie `components.json` nicht. Details: [PV-Ertrag aus der Einstrahlung](../konfiguration/batterie-pv.md#pv-ertrag-aus-der-einstrahlung).

**`dm6.heating_surface`** schreibt an jedes Heizsystem mit Wärmepumpe in `components.json` die Heizflächenleistung `heating_surface_w_per_m2`. Earnie rechnet daraus die Vorlauftemperatur und damit den [COP der Wärmepumpe je Stunde](../konfiguration/flexible-verbraucher.md#haus-wärme-cop-standardkennlinie). Der Wert folgt der Gebäudeklasse der Häuser, die das Heizsystem als eingebautes System nutzen: Klasse 1 und 2 = 25 W/m² (Fußbodenheizung), Klasse 3 = 70 W/m² (Niedertemperatur-Heizkörper), Klasse 4 = 85 W/m² (Heizkörper im Altbau); bei mehreren Klassen die höchste. Ein Heizsystem, das kein Haus als eingebautes System nutzt (eine Variante), nimmt die höchste Klasse aller Häuser der Datei, ohne Haus die Standardklasse. Der Assistent fragt nicht nach; er listet jedes Heizsystem mit Wert und Grundlage als Aufgabe. Bitte den Wert im Hauskonfigurator (Heizsystem → **Heizflächenleistung (W/m²)**) prüfen. Ohne den Schritt lädt Earnie `components.json` nicht. **Die Ergebnisse ändern sich einmal:** Die Wärmepumpe braucht im Winter mehr Strom und in der Übergangszeit weniger; der Jahresstrom bleibt ungefähr bei Wärme / JAZ.

**`dm6.house_absent_switch_removal`** entfernt den Schalter `absent_mode` („Abwesend / Urlaub“) aus den Hausprofilen in `house_profiles.json`: Abwesenheit schaltet man jetzt im [Cockpit](../user-manual/Benutzer-Handbuch-Earnie.md#cockpit) mit Rückkehrdatum oder im Smarthome. Der alte Schalter hatte kein Rückkehrdatum und wird nicht übernommen; nach der Migration gilt Earnie als anwesend. War er eingeschaltet, nennt der Assistent das Hausprofil als Aufgabe; die Abwesenheit bei Bedarf im Cockpit wieder einschalten. Bleibt der Schlüssel stehen, lädt Earnie die Hausprofile nicht.

### Loxone: alte Merkernamen behalten oder leeren

Beim Wechsel von Datenmodell 3 (offizielle 2.6) auf 4 fragt der Assistent bei Loxone-Installationen, ob die alten **Merkernamen** in den Bindungen erhalten bleiben sollen. Earnie braucht sie nicht mehr: Lesen läuft per Push mit der EHAL-ID, Schreiben über `status.json` mit der EHAL-ID.

- **Behalten:** Die Namen bleiben stehen. Im VI/VO-Export der Signalliste (**Daemon Control → EHAL-Com → Signalliste**) erscheinen sie in der Spalte **„Bisheriger Name“**. Damit lassen sich die betroffenen Stellen in der Loxone Config leicht finden.
- **Leeren:** Die Bindungen bleiben aktiv (Schlüssel mit leerem Wert), nur die Namen verschwinden – wie bei einer Neueinrichtung.

Die Frage kommt nur einmal (beim Wechsel 3 → 4). In beiden Fällen müssen die virtuellen Ein-/Ausgänge in der Loxone Config auf die neuen Titel umgestellt werden; der Assistent zeigt das als manuellen Schritt. Home Assistant und OpenEMS sind nicht betroffen, denn dort sind die Werte Entity-IDs.

### Home-Assistant-Add-on: Konfigurationsordner und `.env`

- Liegt die Konfiguration noch unter `/data/earnie_env/config/`, kopiert das Add-on sie beim Start einmalig nach `/config/` und benennt den alten Ordner in `config.migrated-<datum>` um. Earnie löscht ihn nicht.
- Liegt noch eine `.env` im Datenvolume (`/data/earnie_env/config/.env`), übernimmt Earnie beim Start einmalig ihre Werte nach `/config/.env`. Bei abweichenden Werten gilt der aus der alten Datei. Leere Werte und Werte aus der Vorlage (`.env.example`) übernimmt es nicht. Die alte Datei heißt danach `.env.migrated-<datum>`. Welche Schlüssel übernommen wurden, steht im Log (`addon_dotenv`, ohne die Werte).

### Backup

Vor dem Schreiben legt Earnie ein Verzeichnis an:

`{config}/backups/pre-migration-dm<von>-dm<nach>-<UTC-Zeitstempel>/`

Darin liegen die alten Pack-JSON, `manifest.json` (Earnie-Version, from/to, Schritt-IDs) und nach dem Lauf `report.json`. **Alle** Backups bleiben liegen; Earnie löscht sie nicht. Nicht mehr benötigte Ordner unter `backups/` lassen sich manuell entfernen.

| Kanal | Config-Wurzel | Backup-Pfad |
| --- | --- | --- |
| **Docker** (Synology, Proxmox, …) | Host `earnie_env/config/` → Container `/app/config` | `earnie_env/config/backups/pre-migration-…/`, siehe [Container](container.md) |
| **LoxBerry** | `…/data/plugins/earnie/earnie_env/config/` | `…/earnie_env/config/backups/pre-migration-…/`, siehe [LoxBerry-Plugin](loxberry-plugin.md) |
| **HA-Add-on** | Container `/config/` (= Host `addon_configs/…_earnie/` bzw. `_earnie_prerelease`) | `/config/backups/pre-migration-…/`. Gehört zu den HA-Backups des Add-ons; siehe [Home-Assistant-Add-on](homeassistant-addon.md) |

**Unterbrochene Migration:** Endet der Lauf mitten im Schreiben, zum Beispiel durch einen Stromausfall, stellt Earnie beim nächsten Start die Konfiguration aus diesem Backup selbst wieder her und zeigt einen Hinweis. Die Migration danach einfach erneut starten. Dasselbe gilt für den Import eines Config-Pakets; dafür legt Earnie vor jedem Import ein Backup unter `{config}/backups/pre-import-<UTC-Zeitstempel>/` an.

Es gibt **kein** automatisches Downgrade. Eine ältere Earnie-Version lehnt ein neueres Datenmodell ab. Der Rückweg führt über das manuelle Zurückkopieren des Backup-Ordners.

### Support-CLI

Für Entwicklung und Support gibt es dieselbe Kette wie im Assistenten auch auf der Kommandozeile:

```powershell
python -m scripts.migrate_config --config-dir PATH --dry-run
python -m scripts.migrate_config --config-dir PATH
```

Pflichtfragen (z. B. Loxone-Merkernamen, alte HA-Vorzeichen, Netzbereich, USt-Satz) beantwortet die CLI über eine JSON-Datei: `--answers answers.json` mit z. B. `{"loxone_binding_names.keep": "Behalten"}` (oder `"Leeren"`), `{"ha_sign.remove": "Entfernen"}` (oder `"Behalten"`), `{"dm5.netznutzung_split.area_id:<Hausprofil-ID>": "AT-VBG"}` bzw. `{"vat_percent:import:<Tarif-ID>": 20}`. `--dry-run` listet alle Fragen mit Auswahl und Vorschlag. Ohne Antwort bricht der Lauf ab, bevor etwas geschrieben wird.

### Wann die Migration blockiert

- **Datenmodell 1 oder 2:** zu alt. Support kontaktieren oder neu einrichten; eine automatische Kette gibt es nicht.
- **Earnie-Pack-Datei ohne `earnie_data_model`:** Die Version ist unbekannt. Earnie rät sie nicht und trägt sie auch nicht stillschweigend nach. Tarifdateien (`tariffs.json`, `user_tariffs.json`, `grid_fees.json`, `user_grid_fees.json`) gehören nicht dazu: ohne `tariff_format` sind sie im alten Format und werden von `tf1.tariff_format` migriert.
- **Unbekanntes `tariff_format`** (z. B. aus einer neueren Version): Earnie lehnt die Datei ab.
- **Benutzer-Netzbereich mit gleicher ID, aber anderem Preis** (`user_<Hausprofil-ID>` existiert schon in `user_grid_fees.json`): Earnie überschreibt ihn nicht; den Eintrag prüfen und korrigieren, dann erneut migrieren.

## Einstiegspunkte


| Komponente           | Befehl                            | Rolle                                                                                         |
| -------------------- | --------------------------------- | --------------------------------------------------------------------------------------------- |
| **Streamlit-App**    | `python -m scripts.run_streamlit` | Cockpit, Konfiguration und Analyse sowie Steuerung des Optimierer-Dienstes.                   |
| **Produktiv-Daemon** | `python main.py`                  | Liest Telemetrie über EHAL, optimiert und schreibt Steuerwerte. Läuft dauerhaft, auch als Kindprozess der Streamlit-App. |


Nur `main.py` steuert die Anlage im Produktivbetrieb (Schreibvorgänge über EHAL). Die App **zeigt** den berechneten 24–48-Stunden-Horizont (`live_optimization_debug.json.gz`). Unter **Daemon Control → Optimierer-Dienst** kann sie den Daemon starten, stoppen und neu starten. Vor dem Start prüft Earnie `runtime/main.lock`, um eine bereits laufende Instanz zu erkennen.

### Sichere Sollwerte und Silent / Loud

- **Sichere Sollwerte beim Start:** Beim Daemon-Start schreibt Earnie **einmal** sichere Sollwerte (ESS Automatik / Freigabe und EVCS aus), bevor der erste Optimierungslauf beginnt. Das gilt für alle EHAL-Backends (Loxone, HA, OpenEMS).
- **Lade-/Entladegrenzen beim Start:** Übernimmt die Batterie ihre Grenzen live vom Wechselrichter („Limits aus Live-Werten“), schreibt der Start dieselben Live-Grenzen wie der Optimierungslauf. Fehlt dabei die live gemeldete Lade- oder Entladegrenze, schreibt Earnie beim Start **keine** ESS-Sollwerte und meldet einen Fehler im Log; die übrigen sicheren Sollwerte werden trotzdem gesendet. Der erste Optimierungslauf schreibt die ESS-Sollwerte dann regulär.
- **Silent:** Im Silent-Modus entfällt dieser Schreibvorgang.
- **Umschalten auf Silent (Loxone, HA):** Earnie gibt die zuletzt gesendeten Sollwerte innerhalb weniger Sekunden **einmal** frei: Batterie auf Automatik ohne erzwungene Leistung und mit vollen Lade-/Entladegrenzen, keine Abregelung, Wärmepumpe im Normalbetrieb (SG-Ready 2, kein Speicherziel, keine Raumkorrektur). E-Auto-Sollwerte und Freigaben bleiben unverändert, ein ladendes E-Auto lädt also weiter. Danach sendet Earnie nichts mehr. Bei Home Assistant enthält `status.json` nach etwa einer Minute nur noch den Heartbeat. Bei Loxone bleiben die freigegebenen Werte abrufbar; geplante Werte und nie gesendete Signale fehlen im Silent-Modus ganz.
- **Kein vollständiger Durchlauf (Loxone, HA):** Läuft der Dienst, schließt aber 20 Minuten lang keinen Optimierungslauf ab (z. B. weil der Batterie-Ladestand fehlt), gibt Earnie die Sollwerte ebenso einmal frei und schreibt eine Warnung ins Log. Der nächste vollständige Lauf übernimmt wieder. Sind die live gemeldeten Lade-/Entladegrenzen gerade nicht lesbar, bleiben diese beiden Grenzen auf dem letzten Wert.
- **OpenEMS:** OpenEMS verwirft einen Sollwert nach 60 Sekunden (Einstellung `apiTimeout` des REST-Controllers). Earnie sendet die Sollwerte deshalb zwischen den Optimierungsläufen alle 30 Sekunden erneut. Fällt Earnie aus oder ist Silent aktiv, regelt OpenEMS nach spätestens etwa einer Minute wieder selbst. `apiTimeout` nicht unter 60 Sekunden stellen. Ein Schreibtest aus der Oberfläche wirkt bei laufendem Dienst nur kurz: Die nächste Wiederholung setzt wieder den Wert aus dem Plan.
- **Umschalten:** Silent / Loud wird unter **Daemon Control → Optimierer-Dienst** umgestellt und in `runtime/local_settings.json` → `silent_mode` gespeichert. Ein Neustart von `main.py` ist dafür nicht nötig.
- **Überspringen:** Mit `EARNIE_SKIP_SAFE_SETPOINTS_ON_START=1` entfallen die sicheren Sollwerte beim Start.

### Dienst-Log

Unter **Optimierer-Dienst → Dienst-Log** zeigt die App das Ende (Tail) von `runtime/earnie.log` in einem Expander.

- **Aktualisierung:** Die Anzeige aktualisiert sich automatisch alle 10 Sekunden. **Aktualisieren** oben und unten am Log lädt sofort neu.
- **Navigation:** Unten daneben führt **Gehe nach Oben** zurück zum Anfang des Log-Bereichs.
- **Filter:** Log-Level (`INFO` / `WARNING` / …) sind filterbar; Standard ist INFO und höher.
- **Trennstreifen:** Bei jedem erfolgreichen Start von `main.py` schreibt Earnie einen klaren Trennstreifen (Separator) mit PID und Version in `earnie.log`. So lassen sich Läufe leichter unterscheiden.
- **Startausgabe:** Startet die UI den Daemon (`EARNIE_AUTO_START_MAIN` oder Neustart-Button), landet die echte stdout/stderr-Ausgabe in `runtime/main_stdio.log` (nicht `DEVNULL`). Das hilft bei Startfehlern, bevor die Protokollierung in die Log-Datei beginnt. Das Python-Logging geht dann nur in `earnie.log`; `main_stdio.log` spiegelt die Konsolen-Ausgabe des Loggings nicht.
- **Rotation:** Bei jedem Start von `main.py` durch die App rotiert Earnie `main_stdio.log` bei ≥ 5 MiB oder Monatswechsel (max. 12 Archive `main_stdio.log.YYYY-MM-DD_HH-MM-SS`).

### Docker oder lokal

**Docker (empfohlen):** Alles läuft in einem Container (`earnie-productive` in den Synology-/LoxBerry-/Proxmox-Compose-Dateien; Dev-Stack: `earnie`). Die UI startet `main.py` automatisch, wenn `EARNIE_AUTO_START_MAIN=1` gesetzt ist (Standard in den Compose-Dateien).

**Lokal (venv / VS Code):** `main.py` und Streamlit können getrennt laufen. Der Auto-Start ist aus, solange `EARNIE_AUTO_START_MAIN` nicht auf `1` steht. So bleibt `main.py` beim Debugging unter eigener Kontrolle.

Die Konfiguration schreiben die Seiten **Hauskonfigurator**, **Szenarienkonfigurator** und **Manuelle Geräte**.

## Optimierungs-Takt

- **Viertelstunden-Grenzen:** Ein Lauf startet an jeder Viertelstunden-Grenze (`:00`, `:15`, `:30`, `:45`).
- **Sofort auf Anfrage:** Zusätzlich startet ein Lauf sofort, wenn das Loxone Virtual Out **`Earnie_Request_Optimize`** den HTTP-Dienst des Daemons aufruft (`POST /ehal/loxone/request_optimize`).
- **Port:** `system.ehal_http_port` in `config.json` bzw. `EARNIE_EHAL_HTTP_PORT` (Standard **8541**; die Namen `system.ehal_loxone_http_port` / `EARNIE_EHAL_LOXONE_HTTP_PORT` gelten ebenfalls). Vorlage `VO_Earnie_Status.xml` → `http://EARNIE_HOST:8541`.
- **Link-Nachweis (Hub → Earnie):** Ein wiederholendes Heartbeat-VO `Push_Earnie_Heartbeat` ruft `GET /ehal/telemetry/heartbeat_smarthome/<v>` auf.
- **Status für Virtual In:** Der Status je Entität liegt am selben Port unter `GET /ehal/loxone/status.json`.
- **Maximale Wartezeit:** `system.loop_timeout` in `config.json` legt die maximale Wartezeit zwischen Durchläufen in Sekunden fest (Standard 900 = 15 Min.).
- **Cockpit-Aktualisierung:** Die App lädt den Cockpit-Snapshot nach dem Viertelstunden-Wechsel, sobald `main.py` den aktuellen Slot abgeschlossen hat (typisch wenige Sekunden).

Countdown und letzter Lauf erscheinen unten in der App (siehe [Charts & Panels](../ui/charts.md)).

## Laufzeitdateien (`runtime/`)

Standardverzeichnis: `earnie_env/runtime/`. Es lässt sich mit `EARNIE_RUNTIME_PATH` überschreiben oder wird aus `EARNIE_ENV_PATH` abgeleitet.


| Datei                           | Inhalt                                                                                       |
| ------------------------------- | -------------------------------------------------------------------------------------------- |
| `cons_data.csv`          | Stündliche Verbrauchs- und PV-Basis (von `main.py` gepflegt).                                |
| `flexible_consumers_state.json` | Tagesenergie je Flex-Verbraucher.                                                            |
| `pv_counter_state.json`         | Letzte PV-Leistung mit Zeitstempel, aus der Earnie die PV-Energie über die Zeit aufsummiert. |
| `power_interval_sampler_state.json` | Zwischenpuffer der Leistungsproben (≤ 60 s) für Viertelstunden-Mittel im Produktiv-Log. Optional mit Energie-Ankern (`energy_anchors`): Aus Loxone-Zählern (ΔkWh) wird die mittlere Slot-Leistung berechnet. |
| `power_samples/`                | Nur mit `EARNIE_POWER_SAMPLE_LOG_DAYS`: Leistungsproben und Zählerstände je Tag, siehe *Rohdaten für einen Zählervergleich*. |
| `capacity_peaks.json`           | Höchster Netzbezug je Kalendermonat (Viertelstunde; der Monat zählt in der Zeitzone des Standorts, `timezone_name`, nicht in der des Hosts) für das leistungsabhängige Netzentgelt, mit Quelle (Zähler oder Mittel der Proben), Messbeginn und Zahl fehlender Viertelstunden. Ein Monat ohne Eintrag ist unbekannt. Mit Bezugsgrenze plant der Live-Betrieb bis zur gemessenen Spitze des Monats. Earnie misst selbst, deshalb kann der Wert unter dem des Stromzählers liegen. |
| `capacity_peaks_observe.json`   | Nur im Beobachtungsmodus der Bezugsgrenze (`import_cap_mode`: `observe`): geschätzter Monatshöchstwert, wenn Earnie die Grenze eingehalten hätte. Je Viertelstunde der gemessene Bezug plus die Änderung, die der Plan mit Grenze in dieser Viertelstunde vorgesehen hätte. Fehlt dieser Plan (Automatik, Modus gerade umgestellt), zählt die Viertelstunde als fehlend. Der Plan mit Grenze rechnet mit diesem Wert, nicht mit `capacity_peaks.json`. |
| `capacity_peaks_observe_measured.json` | Nur im Beobachtungsmodus: gemessener Monatshöchstwert über genau die Viertelstunden von `capacity_peaks_observe.json`. Der Monitor vergleicht beide für die geschätzte Ersparnis, damit Viertelstunden vor Beginn der Beobachtung nicht mitzählen. |
| `import_cap_report.json`        | Nur mit Bezugsgrenze: Viertelstunden, in denen der letzte Plan die Grenze nicht halten kann, mit Überschreitung und Ursache (Grundlast, Batterie- oder Wechselrichterleistung, Batterie leer oder Reserve, Verbraucher mit Ziel, keine Ursache erkannt), oder der Hinweis, dass die Grenze nicht eingeplant war (Automatik, Fenster ohne Optimierung). Dazu gemessene Viertelstunden über der Grenze bzw. über der bisherigen Monatsspitze, mit Ursache „Lastprognose“, wenn der Plan die Grenze hielt; aktueller und voriger Monat. Beides steht auch als Warnung in `earnie.log`. Im Beobachtungsmodus kommt der Bericht aus einem zweiten Plan mit Grenze, den Earnie nicht ausführt; dazu kommen die Viertelstunden, in denen dieser Plan anders gehandelt hätte, und die Prüfung läuft mit dem geschätzten statt dem gemessenen Bezug. |
| `cons_data_pending.json`        | Puffer für noch ausstehende `cons_data`-Messwerte (Samples).                                 |
| `consumption_profiles.csv`      | Berechnete Grundlast-Profile.                                                                |
| `total_consumption_profiles.csv` | Berechnete Gesamtverbrauchs-Profile.                                                        |
| `flexible_consumer_profiles.csv` | Berechnete Profile der gemessenen flexiblen Verbraucher (eine Spalte je Verbraucher).      |
| `earnie.log`                    | Rotierendes Python-Log von `main.py` (absoluter Pfad). Rotation monatlich, max. 12 Archive `earnie.log.YYYY-MM-DD_HH-MM-SS`. |
| `main_stdio.log`                | stdout/stderr des per UI/Auto-Start gestarteten `main.py`, zur Diagnose bei Startfehlern. Rotation bei jedem Start durch die App: ≥ 5 MiB oder Monatswechsel, max. 12 Archive `main_stdio.log.YYYY-MM-DD_HH-MM-SS`. Das Logging geht nur in `earnie.log`. |
| `main.lock` / `main.pid`        | Sperre gegen eine zweite Instanz des Produktiv-Daemons. `main.lock` wird gehalten; die PID steht zusätzlich in `main.pid` (für Status/Stop unter Windows). |
| `optimizer_run_state.json`      | Letzter erfolgreicher `main.py`-Durchlauf (SoC, Modus, Soll-Leistungen, Flex-Soll).          |
| `optimization_history.jsonl`    | Historie aller Produktiv-Durchläufe, eine Zeile JSON pro Lauf. Monatlich rotiert, max. 12 Archive. Enthält u. a. `consumption_snapshot`, optional `closed_interval`. |
| `live_optimization_debug.json.gz`  | Anzeige-Snapshot des Optimierungs-Horizonts (von `main.py` geschrieben, von der App gelesen). |
| `tared_market/market_<zone>.json` | Cache der Live-Day-Ahead-Preise (QH, letzte 7 Tage bis morgen; Zone z. B. `AT`; Quelle ENTSO-E, Energy-Charts oder aWATTar). Deckt er das erwartete Fenster ab, fragt Earnie keine Quelle. Eine Datei `live_day_ahead_<zone>.json` liest Earnie nicht; sie kann gelöscht werden. |
| `tared_market/market_archive/<zone>/` | Monats-Cache der Börsenpreise für Szenario-Explorer und Backtesting (`JJJJ-MM.json`, Quelle Energy-Charts). Abgeschlossene Monate werden nicht erneut abgefragt; löschen erzwingt einen neuen Abruf. |
| `local_settings.json`           | Lokale Betriebseinstellungen, z. B. `silent_mode` (auch über die Seite **Optimierer-Dienst**) und die Cycle-Recorder-Schlüssel `recorder_enabled` / `recorder_retention_days`. |
| `recorder/`                     | Cycle-Recorder-Ringpuffer (`cycles_YYYY-MM-DD.jsonl.gz`, Config-Snapshots unter `configs/`). Enthält Lastprofile für die Regression; bleibt lokal und ist standardmäßig an. |
| `timing/`                       | Optional: Phasen-Zeiten des Live-Zyklus (`cycles.jsonl`). Nur bei `EARNIE_CYCLE_TIMING=1`. |
| `profile/`                      | Optional: `cProfile`-Dumps (`cycle_*.prof`, `*_top30.txt`). Nur bei `EARNIE_CYCLE_PROFILE=1`, und nur kurz aktiv lassen. |
| `appliance_schedules.json`      | Geplante Laufzeiten manueller Geräte.                                                        |
| `powerstation_reserves.json`    | Reserve-Zustand virtueller/physischer Powerstations (stored/target kWh, Trigger).            |
| `ev_assignments.json`           | Zuordnung Auto ↔ Wallbox bei dynamischer Wallbox-Zuordnung, mit Beleg; vom Optimierer-Dienst bei jeder Änderung geschrieben. Nur Anzeige und Protokoll: Nach einem Neustart beginnt jede Zuordnung von vorn. |
| `ev_assignment_picks.json`      | Auswahl eines Autos im Monitor (Abschnitt **Wallboxen**); der Optimierer-Dienst übernimmt sie nur für dieselbe Steckung. |
| `backtesting_log.json`          | Ergebnis von Szenario-Explorer / `run_backtesting`.                                          |
| `usage_ping.json`               | Zustimmung und Zustand der optionalen Nutzungsstatistik (siehe [Nutzungsstatistik](#nutzungsstatistik)). |
| `feature_reviews.json`          | Zustand der einmaligen Feedback-Abfrage (gesendet oder abgebrochen, siehe [Feedback zum Szenario-Explorer](#feedback-zum-szenario-explorer)). |


Die App liest diese Dateien **read-only** für Panels und Abgleich.

### Live-Zyklus-Profiling (optional)

Earnie kann die Phasen-Zeiten und optional Aufruf-Profile des Optimierungszyklus (`main.py`) aufzeichnen. Daraus lässt sich ablesen, wo ein Lauf Zeit verliert. **Standard: aus** (kein Zusatzaufwand, keine Dateien).

| Variable | Wirkung |
| -------- | ------- |
| `EARNIE_CYCLE_TIMING=1` | Pro Zyklus eine Zeile in `runtime/timing/cycles.jsonl` plus eine INFO-Zeile in `earnie.log`. Phasen: `prices_matrix`, `ehal_read`, `prepare`, `milp_live`, `writes`, `savings`, ggf. `savings_*`, `persist`, `total`. |
| `EARNIE_CYCLE_PROFILE=1` | Zusätzlich `cProfile` → `runtime/profile/cycle_<slot>.prof` und Top-30-Text. **Nur 1–2 Zyklen** laufen lassen, danach die Variable entfernen. |

Lokale Auswertung (nach dem Kopieren von `timing/` von der NAS):

```powershell
python -m scripts.summarize_cycle_timing earnie_env/runtime/timing/cycles.jsonl
```

Einmaliger Test auf der NAS (lokales Image, Compose-Env): siehe [DEVELOPER.md – Cycle profiling on the NAS](../../DEVELOPER.md#cycle-profiling-on-the-nas-one-off) (Entwickler-Doku auf Englisch).

### Zyklus-Pünktlichkeit und Vorlauf (immer aktiv)

Earnie schreibt die Sollwerte für eine Viertelstunde genau zu deren Beginn, **nie früher**. Das sind die Zeitpunkte `hh:00`, `:15`, `:30` und `:45`, also der Takt der 15-Minuten-Strompreise. Dafür startet der reguläre Optimierungslauf etwas vor dem Takt (**Vorlauf**). Er rechnet schon für die kommende Viertelstunde und wartet mit dem Schreiben bis zum Takt.

- **Vorlauf automatisch:** Earnie misst, wie lange die Läufe bis zum fertigen Plan brauchen. Als Vorlauf dient der **Median** der letzten 96 regulären Läufe (ein Tag).
  - Der erste Lauf nach einem Prozessstart (`cold_start`) zählt nicht mit. Er enthält den Import und das Nachladen des Stromarchivs.
  - So ist der Plan im Mittel möglichst genau zum Takt fertig. Ist er lange vorher fertig, wären die zugrunde liegenden Messwerte alt. Ist er erst danach fertig, laufen so lange die alten Sollwerte weiter.
- **Grenzen:** Der Vorlauf beträgt mindestens **15 s** und höchstens **90 s**. Der Lauf startet also frühestens 90 s und spätestens 15 s vor dem Takt. Ohne Messwerte (neue Hardware, < 8 Läufe) gilt 60 s.
- **Warnungen in `earnie.log`:**
  - *„Vorlauf-Schätzung … > 90 s — Start wird nicht weiter vorverlegt“*: Die Läufe sind auf dieser Hardware zu langsam. Sollwerte kommen dann oft zu spät.
  - *„Plan für … s nach dem Takt fertig (> 90 s)“*: Ein einzelner Lauf war mehr als 90 s zu spät. Kürzere Verspätungen stehen mit demselben Text nur als Info im Log.
- **Ohne Vorlauf** laufen:
  - der erste Lauf nach dem Start,
  - außerplanmäßige Läufe (`Earnie_Request_Optimize`), die sofort schreiben,
  - der Betrieb mit `EARNIE_EARLY_START=off` (siehe [Umgebungsvariablen](#umgebungsvariablen-optional)).

  Ein `Earnie_Request_Optimize` während der Wartezeit bis zum Takt wird direkt danach ausgeführt.
- **Vorladen (Prefetch):** Direkt nach jedem Lauf lädt Earnie in der Wartezeit die langsamen Internet-Daten für den nächsten Lauf vor. Dazu gehören Day-Ahead-Preise, Wetterdaten für die Preisprognose, Außentemperatur und Kollektor-Einstrahlung (Open-Meteo).
  - Der nächste Lauf findet die Daten dann im Zwischenspeicher und ist schneller fertig.
  - In `earnie.log` steht dazu je Lauf eine Zeile `Prefetch für 13:00: … in … s` (oder „alles aus dem Cache“).
  - Schlägt das Vorladen fehl, holt der Lauf die Daten selbst.
  - Die PV-Prognose (forecast.solar) wird wegen des Abruflimits nicht vorgeladen.
- **Rechenzeit des Plans:** Wie lange Earnie an einem Plan rechnet, richtet sich nach der Geschwindigkeit des Geräts.
  - **Solver-Index:** Earnie löst einmal je Gerät acht mitgelieferte Testaufgaben in der Wartezeit zwischen zwei Läufen. 1,0 entspricht einem schnellen PC, 2,0 heißt doppelte Rechenzeit. Der Wert steht auf der Seite **Optimierer-Dienst** unter **Rechenleistung** und in `runtime/solver_index.json`. Bis zur Messung rechnet Earnie mit 1,0.
  - **Wann ein Plan fertig ist:** Zuerst sucht Earnie den nachweislich besten Plan. Nach 1 s × Index genügt ein Plan, der höchstens 1 % vom besten möglichen entfernt ist, nach 5 s × Index einer mit höchstens 10 %. Spätestens nach 20 s × Index gilt der beste bis dahin gefundene Plan. Ist das Gerät schneller als der Referenz-PC, bleiben die Zeiten gleich.
  - **Zweite Rechnung:** Beobachtet Earnie eine Bezugsgrenze nur, rechnet es im selben Lauf ein zweites Mal. Beide teilen sich die Zeit; die zweite bekommt mindestens 5 s × Index.
  - **Grenze durch den Takt:** Rechenzeit und übrige Schritte des Laufs müssen zusammen in 90 s passen. Reicht das für das Gerät nicht, kürzt Earnie die Zeit und schreibt einmal *„MILP-Zeitgrenze auf … s gekürzt“* ins Log.
  - Beendet die Zeitgrenze mehr als 5 % der Pläne eines Tages, zeigt die Seite **Optimierer-Dienst** eine Warnung.
- **Aktueller Zustand:** Ladestand und Leistung liest Earnie zu Beginn des Laufs, also höchstens 90 s vor dem Takt. Der Zustand wird nicht auf den Takt hochgerechnet; der Unterschied ist bei so kurzer Zeit vernachlässigbar.

Jeder Optimierungslauf protokolliert, ob die Pünktlichkeit gelingt. Das geschieht unabhängig vom optionalen Profiling oben:

- **`earnie.log`:** eine Zeile pro regulärem Lauf, z. B.
  `Pünktlichkeit: Tick 13:00 | Vorlauf 15 s | Weckzeit +0 s | Start +0 s | Plan fertig -2 s | Sollwerte +0 s | Dauer 17 s | 24 h: 80/96 pünktlich, P95 +9 s | 7 d: …`
  - *Tick* = Viertelstunde, für die der Lauf rechnet. *Vorlauf* = wie viel früher der Lauf gestartet wurde.
  - *Weckzeit* / *Start* = wann die Warteschleife geendet bzw. der Lauf begonnen hat, relativ zum geplanten Start (Tick minus Vorlauf).
  - *Plan fertig* = wann der Plan stand, relativ zum Tick. Negativ heißt, der Plan hat auf den Tick gewartet; positiv heißt, er war zu spät.
  - *Sollwerte* = wann die Befehle an das Smarthome-Backend gingen, relativ zum Tick.
  - *pünktlich* = Sollwerte spätestens 2 s nach dem Tick. Nicht in Quote und P95 enthalten sind außerplanmäßige Läufe und Läufe ohne geplanten Takt (erster Lauf nach dem Start, `EARNIE_EARLY_START=off`, verpasster Takt). Diese Läufe bleiben in der Datei; `on_time` ist dort leer.
  - *Ereignisse* nennt bekannte langsame Schritte des Laufs: `cold_start` (erster Lauf nach Start), `pv_forecast_fetch`, `weather_fetch`, `price_feature_refresh`, `day_ahead_fetch` (Abruf aus dem Netz statt Cache).
- **`runtime/cycle_stats.jsonl`:** dieselben Werte als eine JSON-Zeile pro Lauf (rollierend 7 Tage). Außerdem stehen dort Horizontlänge, Rechenzeit des Plans (`milp_sec`), ob die Zeitgrenze ihn beendet hat (`milp_limit_hit`), Earnie-Version und eine Plattform-Kennung (CPU, Python, Solver). Daraus berechnet Earnie den Vorlauf; Läufe auf anderer Hardware zählen nicht mit. Eine unlesbare Zeile (z. B. nach einem Stromausfall mitten im Schreiben) überspringt Earnie mit einer Warnung `cycle_stats: … unreadable line(s) … skipped (line …)` im Log; beim nächsten Aufräumen der 7-Tage-Datei fällt sie weg.

Eine Einstellung ist nicht nötig; die Datei bleibt lokal. Voraussetzung ist eine per NTP synchronisierte Systemuhr (bei NAS/Docker Standard).

**Systemuhr-Prüfung:** Takt und Pünktlichkeitslog richten sich nach der Systemuhr. Geht sie falsch, merkt das Log das nicht. Earnie schätzt deshalb die Abweichung:

- **Quelle:** das `Date`-Feld der Antworten, die Earnie ohnehin von Internet-Diensten bekommt (Strompreise, Wetter, PV-Prognose). Es gibt keine zusätzlichen Abrufe; Geräte im Heimnetz zählen nicht.
- **Warnung:** Weicht die Uhr um mehr als 2 s ab, steht in `earnie.log` höchstens stündlich eine Warnung *„Systemuhr geht ca. … s vor/nach … Zeitsynchronisation (NTP) des Hosts prüfen“*.
- **Schätzwert:** Er steht je Lauf als `clock_skew_sec` in `runtime/cycle_stats.jsonl`. Positiv heißt, die Systemuhr geht nach. Das Feld bleibt leer, solange weniger als 3 Antworten vorliegen.
- **Genauigkeit:** etwa ±0,5–1 s.
- **Leistungsabhängiges Netzentgelt:** Die Monatsspitze misst Earnie in Viertelstunden nach der eigenen Systemuhr. Bei 2 s Abweichung ist der Fehler höchstens 0,02 kW, auch wenn sich der Bezug genau an der Viertelstundengrenze um 10 kW ändert.

**Rohdaten für einen Zählervergleich:** Mit `EARNIE_POWER_SAMPLE_LOG_DAYS=<Tage>` in `.env` schreibt Earnie jede Leistungsprobe (alle 30 s) in `runtime/power_samples/JJJJ-MM-TT.jsonl`: Netzleistung, Bezugs- und Einspeisezähler zum selben Zeitpunkt, wann jeder dieser Werte als Push angekommen ist, und die geschätzte Uhrabweichung. Ältere Tage löscht Earnie selbst. Gedacht ist das für einen Vergleich mit dem Viertelstunden-Export aus dem Portal des Netzbetreibers. Leer oder `0` schaltet es aus.

**Test-Prognosen PV in Chart 1:** Läuft der PV-Prognose-Vergleich (`scripts/pv_forecast_compare.py fetch`, stündlich), kann Chart 1 dessen Prognosen als gepunktete Linien neben der eigenen PV-Prognose zeigen (je Stunde ein Punkt in der Stundenmitte, dazwischen gerade verbunden). Dazu `EARNIE_PV_FORECAST_COMPARE_DIR` auf das Ausgabeverzeichnis des Vergleichs setzen (das Verzeichnis mit `forecasts.jsonl`; im Container nur lesend einhängen). Über dem Chart erscheint dann der Schalter **Test-Prognosen PV einblenden**. Je Stunde zeigt jede Quelle den letzten Lauf vor Beginn der Stunde, summiert über alle PV-Felder; fehlt ein PV-Feld in einer Stunde, bleibt die Stunde leer. Earnie plant weiter nur mit seiner eigenen PV-Prognose. Ohne die Variable ändert sich nichts. Ist die Datei nicht lesbar, steht eine Warnung über dem Chart.

<a id="cycle-recorder-regression-r-rec"></a>

### Cycle-Recorder

Earnie speichert die Eingaben jedes Optimierungszyklus in einem lokalen Ringpuffer unter `runtime/recorder/`. Die Dateien enthalten **Lastprofile**, bleiben lokal und werden nicht hochgeladen. Die Config-Snapshots enthalten keine Passwörter, Tokens und Benutzernamen, auch nicht in Adressen der Form `http://benutzer:passwort@…`. Schneidet ein Stromausfall eine Aufzeichnung ab, fehlt im Support-Paket nur dieser eine Zyklus.

- **Standard:** an. Abschalten mit `recorder_enabled: false` in `runtime/local_settings.json`.
- **Aufbewahrung:** `recorder_retention_days` (Standard 7 Tage).
- **Support-Paket:** Das vollständige Support-Paket (siehe [unten](#support-paket-debug-dump)) enthält das aktuelle Recorder-Fenster und sollte nur an den Maintainer gehen.

### Log- und Historiendateien

Betriebsstatus der wichtigsten Log-, Historien- und Debug-Dateien:


| Datei                                | Status                         | Hinweis                                                       |
| ------------------------------------ | ------------------------------ | ------------------------------------------------------------- |
| `optimization_history.jsonl`         | **kanonisch**                  | Produktiv-Historie, eine JSON-Zeile pro Optimierungslauf. Monatlich rotiert, max. 12 Archive `optimization_history.jsonl.YYYY-MM-DD_HH-MM-SS`. |
| `earnie.log`                         | **aktiv**                      | Rotierendes Python-Log von `main.py` (monatlich, max. 12 Archive). |
| `main_stdio.log`                     | **aktiv**                      | stdout/stderr bei UI-/Auto-Start. Rotation beim Spawn (≥ 5 MiB oder Monat, max. 12 Archive). |
| `optimizer_run_state.json`           | **aktiv**                      | Letzter erfolgreicher `main.py`-Durchlauf.                    |
| `live_optimization_debug.json.gz`       | **aktiv**                      | Anzeige-Snapshot des Optimierungs-Horizonts für die Streamlit-App. |
| `cycle_stats.jsonl`                  | **aktiv**                      | Dauer, Vorlauf und Pünktlichkeit je Optimierungslauf (rollierend 7 Tage), siehe [Zyklus-Pünktlichkeit und Vorlauf](#zyklus-pünktlichkeit-und-vorlauf-immer-aktiv). |
| `savings_ledger.jsonl`               | **aktiv**                      | Ersparnis-Buch: eine JSON-Zeile je abgeschlossenem Tag von Sonnenaufgang zu Sonnenaufgang. Vergleicht die gemessenen Kosten mit einer Schattenanlage ohne Earnie (gleiche PV, gleiche Preise, je Gerät der gleiche Tagesverbrauch zur gewohnten Zeit, Batterie im Herstellermodus mit den Lade- und Entladegrenzen und der Energiereserve der echten Batterie; ohne Hausbatterie auch ohne Batterie). Wird nur angehängt, nicht rotiert. Ändert sich die Rechnung mit einem Update, beginnt eine neue Zählung. Nachträglich aus dem Verlauf aufbauen: `python -m scripts.build_savings_ledger --since <JJJJ-MM-TT>` (`--dry-run` zeigt nur die Tagestabelle, `--rebuild` ersetzt ein vorhandenes Buch; Earnie vorher stoppen). |
| `savings_ledger_slots.jsonl`         | **aktiv**                      | Viertelstundenwerte der abgeschlossenen Tage zum Ersparnis-Buch: eine JSON-Zeile je Tag. Wird nur angehängt, nicht rotiert. Fehlt die Datei oder ist sie defekt, neu aufbauen, ohne Buch und Zustand zu ändern: `python -m scripts.build_savings_ledger --since <JJJJ-MM-TT> --slots-only` (Earnie vorher stoppen; bricht ab, wenn der Verlauf nicht zum Buch passt). |
| `savings_ledger_state.json`          | **aktiv**                      | Zustand des Ersparnis-Buchs: SoC der Schattenbatterie, der laufende Tag und die Preise der letzten Viertelstunde. Nicht löschen: Ohne diese Datei beginnt eine neue Zählung. Eine unlesbare Datei wird als `savings_ledger_state.json.broken-<Zeitstempel>` beiseitegelegt. |
| `backtesting_log.json`               | **aktiv**                      | Ergebnis des Szenario-Explorers. |


## Umgebungsvariablen (optional)


| Variable                                | Wirkung                                                                                                                                                                                                                              |
| --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `EARNIE_ENV_PATH`                       | Wurzelverzeichnis für Persistenz (Standard: `earnie_env`). Daraus leiten sich `…/config` und `…/runtime` ab, sofern nicht separat gesetzt. |
| `EARNIE_CONFIG_PATH`                    | Pfad zum **Config-Verzeichnis** (Standard: `earnie_env/config`; auch `config/`). Enthält `config.json`, Sidecars, `.env` und `uploads/`. Ein Pfad zur `config.json`-Datei wird ebenfalls akzeptiert. |
| `EARNIE_RUNTIME_PATH`                   | Verzeichnis für Laufzeitdaten (Standard: `earnie_env/runtime`; auch `runtime`). |
| `EARNIE_EARLY_START`                    | `on` (Standard, auch wenn nicht gesetzt) oder `off`. Bei `on` starten reguläre Läufe 15–90 s vor dem Viertelstundentakt und schreiben die Sollwerte genau zum Takt. Bei `off` startet der Lauf erst zum Takt und schreibt, sobald er fertig ist. Andere Werte führen zu einem Fehler beim Start. Siehe [Zyklus-Pünktlichkeit und Vorlauf](#zyklus-pünktlichkeit-und-vorlauf-immer-aktiv). |
| `EARNIE_UI_MODES`                       | Kommagetrennt: `sunset2sunset` (Monitor, Manuelle Geräte), `scenario_explorer`, `live_environment` (Smarthome-Backend, EHAL-Com, Optimierer-Dienst, Analyse Verbrauch & Kosten), `price_forecast`. Ohne Variable gilt `sunset2sunset,scenario_explorer,live_environment` (`price_forecast` nur bei `ui.price_forecast_page_enabled=true`). Die Compose-Dateien für den Produktivbetrieb setzen `sunset2sunset,scenario_explorer,live_environment`, die Labor-Stacks `sunset2sunset,live_environment`, die Cloud `scenario_explorer`. Siehe [Betriebsmodi](../ui/betriebsmodi.md). |
| `EARNIE_UI_STREAMLIT_PORT`              | TCP-Port für Streamlit (überschreibt `ui.streamlit_port`; siehe [Streamlit-Ports](../dev/streamlit-ports.md), Entwickler-Doku auf Englisch).                                                                                                                  |
| `EARNIE_EHAL_HTTP_PORT`                 | TCP-Port für den Daemon-HTTP (`Earnie_Request_Optimize` / Telemetry inkl. Heartbeat / `status.json`). Überschreibt `system.ehal_http_port`; Standard **8541**. Der Name `EARNIE_EHAL_LOXONE_HTTP_PORT` gilt ebenfalls.                  |
| `EARNIE_AUTO_START_MAIN`                | `1` = beim Start von `scripts.run_streamlit` automatisch `main.py` starten, falls es nicht schon läuft (Docker-Compose setzt das). Ohne Variable bzw. lokal: aus.                                                                     |
| `EARNIE_OFFLINE`                        | `1` = keine Loxone-/Live-Verbindung erforderlich. Der Bootstrap füllt leere Entitäts-IDs im Ist-Szenario aus den Katalogen. Sinnvoll für die Streamlit Community Cloud. |
| `EARNIE_OPEN_METEO_CACHE_PATH`          | Verzeichnis für den Open-Meteo-Klimacache (Standard: `data/cache/open_meteo_utc`; ein Ordner `data/cache/open_meteo` wird nicht gelesen und kann gelöscht werden). Vor allem für Tests und Container mit eigenem Cache-Volume. |
| `EARNIE_ENERGY_CHARTS_CACHE_PATH`       | Verzeichnis für den Cache der EU-Marktdaten (Standard: `data/cache/energy_charts`): EU-Erzeugung und AT-Börsenpreise von Energy-Charts sowie das Open-Meteo-Archiv des EU-Wettergitters. Earnie legt nur abgeschlossene Tage ab (Energy-Charts älter als zwei Tage, Open-Meteo älter als sieben Tage), jüngere Daten lädt es jedes Mal neu. Ein zweiter Bau des Trainingsdatensatzes für denselben Zeitraum braucht dadurch kaum Netz. Mehrere Backtesting-Prozesse können sich das Verzeichnis teilen. |
| `EARNIE_OPEN_METEO_AS_OF`               | Pinnt den letzten Archivtag des Open-Meteo-Klimacaches (ISO-Datum, z. B. `2026-10-22`). Der Cache-Schlüssel des laufenden Jahres bleibt dann stabil – für eingefrorene Offline-Läufe. Die Datei eines fixierten Laufs bekommt eine Markierung (`….json.pinned`) und bleibt beim Aufräumen des Caches erhalten. Ein Datum nach dem tatsächlich letzten Archivtag oder ein ungültiges Format bricht mit Fehler ab. |
| `EARNIE_CLIMATE_REFERENCE_YEAR`         | Archivjahr (JJJJ), das Wärmemodell, Grundlast und Modellprofile statt des letzten vollen Kalenderjahres als Klima-Referenz nehmen – für eingefrorene Studienläufe mit anderem Preisjahr (z. B. `2024`). Ein Jahr nach dem letzten vollen Archivjahr oder ein ungültiger Wert bricht mit Fehler ab. Im Normalbetrieb nicht setzen. |
| `EARNIE_CLOUD_DEMO`                     | `1` = Betrieb in der Streamlit Community Cloud. Pro Browser-Sitzung gibt es einen leeren Greenfield-Workspace (Temp-Verzeichnis), Start in der **Einrichtung** (Einrichtungsassistent) und einen kurzen Willkommenshinweis. Einen Offline-Demo-Seed gibt es nicht. Typisch zusammen mit `EARNIE_OFFLINE=1`. |
| `EARNIE_USAGE_PING`                     | `off` = Kill-Switch: Es wird **nichts** gesendet, auch wenn die Zustimmung in der UI eingeschaltet ist. Andere Werte bzw. nicht gesetzt: Kill-Switch aus, die Zustimmung steuert. Siehe [Nutzungsstatistik](#nutzungsstatistik). |


Streamlit-Port-Übersicht (Stacks, Plattformen): [streamlit-ports.md](../dev/streamlit-ports.md) (Entwickler-Doku auf Englisch).

## Nutzungsstatistik

Earnie kann optional und anonym melden, dass eine Installation aktiv ist (Versionszähler). So sehen wir, wie viele Installationen pro Tag aktiv sind. Es gibt keine Nutzungsanalyse, kein Feature-Tracking und kein Fehlerreporting. Wenn Sie zustimmen, unterstützen Sie damit die Weiterentwicklung von Earnie – vielen Dank!

**Zustimmung (drei Zustände):** noch nicht gefragt (`unset`), zugestimmt (`on`) oder abgelehnt (`off`). Gesendet wird nur bei `on`.

- Beim ersten Öffnen des **Szenario-Explorers** erscheint ein Dialog (ohne `scenario_explorer` in `EARNIE_UI_MODES`: beim **Szenarienkonfigurator**).
- Unter **Daemon Control → Optimierer-Dienst** können Sie die Zustimmung jederzeit umschalten.
- Unter **Was wird gesendet?** sehen Sie die exakte JSON-Vorschau.
- Der Endpunkt ist fest in der App hinterlegt (`https://cloudserver.earnie-hems.com/ping`).
- Ein fehlgeschlagener Ping hat **keinen Einfluss** auf die Optimierung.
- In der Online-Demo auf Streamlit Community Cloud (`EARNIE_CLOUD_DEMO=1`) gibt es keinen Dialog und keine Nutzungsstatistik: Jede Browser-Sitzung hätte dort eine eigene Installations-ID und würde als neue Installation zählen. Stattdessen zählt die Demo anonym ihre Sitzungen: Pro Browser-Sitzung sendet der Streamlit-Server einmal `{"v": 1}` an den Earnie-Server (`/demo-session`), ohne ID, ohne Version und ohne Konfiguration. Die IP der Besucher:innen erreicht den Earnie-Server dabei nicht. `EARNIE_USAGE_PING=off` schaltet auch diese Zählung ab. Die Datenschutzerklärung der Webseite beschreibt Demo, Nutzungsstatistik und Bewertungen: [earnie-hems.com/datenschutzerklaerung](https://earnie-hems.com/datenschutzerklaerung/).

**Was wird gesendet** (feste Feldliste, sonst nichts):

| Feld | Bedeutung |
| ---- | --------- |
| `v` | Schema-Version: `1`, bzw. `2`, sobald `points` mitgesendet wird. |
| `id` | Zufällige Installations-ID (UUIDv4). Sie entsteht erst bei Zustimmung und wird bei Widerruf gelöscht. |
| `app_version` | Earnie-Versionsstring. |
| `context` | Installationskontext: `loxberry`, `homeassistant_addon` oder `manual`. |
| `stage` | Höchster erreichter Meilenstein: `explorer` (Szenario-Explorer bzw. Fallback Szenarienkonfigurator) bzw. `live` (erster erfolgreicher Live-Zyklus). |
| `points` | Nur im Live-Betrieb: Summe der **Earnie-Points** der Live-Anlage (ganze Zahl, siehe [Earnie-Points](#earnie-points)). |
| `points_v` | Nur zusammen mit `points`: Version der Berechnungsregel (aktuell `3`). |

**Nicht** gesendet werden u. a. Preise, Orte, Gerätenamen, Konfigurationsinhalte, Hardware-Fingerprint und Einzelwerte der Anlage (nur die Punktesumme).

Wer bereits zugestimmt hat, wird wegen `points` nicht erneut gefragt. Die exakte JSON-Vorschau unter **Was wird gesendet?** zeigt jederzeit, was gesendet wird. Möchten Sie das nicht, können Sie die Nutzungsstatistik jederzeit abschalten (siehe unten).

### Earnie-Points

Die Earnie-Points sind eine grobe Größenkennzahl **einer Anlage** (ein Standort). Earnie berechnet sie aus dem **Ist-Szenario**, nicht aus Szenarien des Szenarienkonfigurators. Die Seite **Optimierer-Dienst** zeigt sie unter **Earnie-Points dieser Anlage** mit Aufschlüsselung an. Für private, nicht gewerbliche Selbst-Hoster ist Earnie bis **15 Earnie-Points** kostenfrei; größere Anlagen bitte beim Projekt melden. Earnie prüft die Punkte nicht und schränkt bei mehr Punkten nichts ein. Fehlen Angaben im Ist-Szenario, zeigt Earnie den Grund an und sendet keine Punkte.

Regel (Version 3). Jeder Teil wird kaufmännisch auf ganze Punkte gerundet. Ein Ausbau der Anlage (mehr PV, mehr Speicher, eine weitere Wallbox) senkt die Punkte nie:

| Teil | Punkte |
| --- | --- |
| PV-Felder | 1 Punkt je 7 kWp |
| Speicher (Hausspeicher und Powerstations) | 1 Punkt je 4 kWh. Hat die Anlage mindestens eine Wallbox, zählt dieser Teil mindestens 3 Punkte, auch ganz ohne Speicher. |
| Wallboxen | 2 Punkte je Wallbox. Bei einer bidirektionalen Wallbox zählt zusätzlich der Autoakku mit einem Viertel wie ein Speicher, mindestens 1 Punkt. |
| Wärmepumpe / Klimaanlage | 1 Punkt je Wärmepumpe; 1 Punkt für eine Klimaanlage unter **Kühlung** (die Wärmepumpe, die auch kühlt, zählt nur einmal). Ein Kessel zählt hier nicht. |
| Heizstab | nach der Wärmequelle, die er ergänzt: Gas, Öl, Fernwärme 6; Pellets, Holz 3; Wärmepumpe, elektrische Direktheizung 0. |
| Weitere flexible Großverbraucher | 1 Punkt je von Earnie gesteuertem Verbraucher ab 2,5 kW (z. B. Pool) |

Die Phasenzahl einer Wallbox und die Größe der PV-Anlage ändern die Punkte für Speicher und Heizstab nicht.

**Abschalten:**

1. **UI:** Den Schalter **Anonyme Nutzungsstatistik senden** unter **Optimierer-Dienst** ausschalten.
2. **Kill-Switch:** Umgebungsvariable `EARNIE_USAGE_PING=off` setzen (überschreibt die UI).
3. **Home-Assistant-Add-on:** Die optionale Option `usage_ping` (`true`/`false`) spiegelt die Zustimmung, wenn sie gesetzt ist. Ohne die Option bleibt der bestehende Zustand unverändert.

Lokal liegt der Zustand in `runtime/usage_ping.json`.

### Datenschutz

- **Rechtsgrundlage:** Einwilligung (Art. 6 Abs. 1 lit. a DSGVO), dokumentiert mit dem Zustimmungsdatum.
- **IP-Adresse / User-Agent:** Der Empfänger speichert sie **nicht** (kein Access-Log für diese Route). Beim Transport ist die IP-Adresse trotzdem ein personenbezogenes Datum; deshalb steht dieser Hinweis hier.
- **Speicherung serverseitig:** Die Installations-ID wird mit einem täglich wechselnden Salt gehasht. Gespeichert werden nur Tageszähler, es gibt also keine geräteübergreifende Profilbildung über Tage. Die Earnie-Points gehen nur als Verteilung ein (Histogramm der Punktesummen pro Tag), nicht als Wert je Installation.
- **Earnie-Points:** eine grobe abgeleitete Zahl ohne Konfigurationsinhalte. Aus ihr lässt sich die Anlage nicht zurückrechnen; sie dient nur der Statistik (keine Lizenz- oder Abrechnungsprüfung).
- **Hosting:** Der Zähler-Endpunkt läuft auf einem gemieteten VPS bei **easyname** in **Österreich**.

### Feedback zum Szenario-Explorer

Wurde in einer Sitzung eine Simulation im **Szenario-Explorer** gestartet, kann beim Verlassen der Seite einmalig ein kurzer Feedback-Dialog erscheinen. Ihre Bewertung hilft uns, den Szenario-Explorer verständlicher zu machen – vielen Dank!

- **Inhalt:** Drei Fragen mit 1 bis 5 Sternen und ein optionaler Kommentar (max. 500 Zeichen).
- **Was wird gesendet:** nur die Sternebewertungen, der Kommentar und die Earnie-Version. Konfiguration, Zugangsdaten, Geräte-, Preis- und Standortdaten werden nicht gesendet.
- **Einmalig:** Nach **Senden** oder **Abbrechen** fragt Earnie auf dieser Installation nicht erneut. Der Zustand liegt in `runtime/feature_reviews.json`. In der Streamlit Community Cloud (`EARNIE_CLOUD_DEMO=1`) liegt `runtime/` im temporären Workspace der Browser-Sitzung. Dort gilt „einmalig“ deshalb nur pro Sitzung; in einer neuen Sitzung kann der Dialog wieder erscheinen.
- **Endpunkt:** fest in der App hinterlegt (`https://cloudserver.earnie-hems.com/review`). Schlägt das Senden fehl, zeigt der Dialog eine Fehlermeldung; die Optimierung ist nicht betroffen.

## Support-Paket (Debug-Dump)

Das Support-Paket hilft, Anzeige- und Optimierungsprobleme nachzuvollziehen, ohne die Produktivdateien erneut zu durchsuchen. Es ist immer verfügbar: Seitenleiste → **Sichern & Übertragen** → **Support-Paket**.

Ablauf:

1. Optional Anhänge hochladen (z. B. Screenshots).
2. Variante wählen:
   - **Konfiguration + Anhänge erstellen**, dann **Konfiguration + Anhänge herunterladen:** nur das Konfigurations-ZIP (wie unter [Speichern / Laden](../konfiguration/speichern-laden.md)) plus Anhänge – ohne Historie und Logs. Hilft nur bei Fragen, die **nicht** den Live-Betrieb betreffen (Einrichtung, Hausprofil, Szenarien, Backtesting).
   - **Support-Paket erstellen:** das vollständige Paket für Fragen zum Live-Betrieb. Optional Titel und Symptom eintragen und bei Bedarf **Vollständige Optimierer-Historie beilegen** ankreuzen, dann **Support-Paket erstellen** und anschließend **Support-Paket herunterladen**.

Das vollständige Paket enthält die Optimierungshistorie der Recorder-Tage (wie `recorder_retention_days`, Standard 7) und die aktiven Inputs. Die gesamte Historie seit Inbetriebnahme kommt nur mit dem Häkchen **Vollständige Optimierer-Historie beilegen** hinein; sie macht das Paket deutlich größer. Die Chart-Daten der Oberfläche (UI-Payload) schreibt Earnie mit, wenn die Monitor-Seite in dieser Browser-Sitzung schon geöffnet war (Stand: letzter Besuch der Seite); sonst fehlen sie.

| Inhalt | Pflicht / optional |
| ------ | ------------------ |
| `runtime/optimization_history.jsonl` | Pflicht. Standard: nur die Zeilen der Recorder-Tage (auch aus Monatsarchiven); mit Häkchen vollständig samt Monatsarchiven (`manifest.history`) |
| `optimizer_run_state.json`, `live_optimization_debug.json.gz`, `flexible_consumers_state.json`, `pv_counter_state.json`, `powerstation_reserves.json`, `capacity_peaks.json`, `capacity_peaks_observe.json`, `capacity_peaks_observe_measured.json`, `import_cap_report.json`, `cycle_stats.jsonl`, `daemon_heartbeat.json` | Optional, falls vorhanden |
| `earnie.log`, `main_stdio.log` | Optional, falls vorhanden (aktueller Monat) |
| `recorder/` (Cycle-Recorder-Ringpuffer inkl. Config-Snapshots) | Optional. Fenster = Retention (Default 7 Tage); enthält Lastprofile. Die Config-Snapshots liegen platzsparend in `recorder/configs.pack.json` (gleiche Zeilen nur einmal), die Zyklen als `recorder/cycles_<Datum>.jsonl.xz` (xz statt gzip). |
| `anhaenge/*` | Optional: hochgeladene Anhänge (`manifest.attachments`) |
| `manifest.chart` | Optional (nur wenn die Monitor-Seite in der Sitzung offen war) |
| `manifest.recorder` | Optional (`from` / `to` / `cycle_count` / `config_hashes`) |
| Titel / Symptom | Optional (`manifest.meta`) |

> **Datenschutz:** Das vollständige Paket kann Lastprofile aus dem Cycle-Recorder enthalten – so viele Tage, wie `recorder_retention_days` vorgibt (Standard 7) – und die Logs. Es nur an den Maintainer weitergeben und nicht in öffentliche Issues hochladen. Recorder abschalten: `recorder_enabled: false` in `local_settings.json` (siehe [Cycle-Recorder](#cycle-recorder)).

Gemeinsam in jedem vollständigen Paket:

- **`manifest.json`:** `schema_version: 3`, `dump_type: debug`, App-Version, Env-Overrides, aufgelöste Pfade; optional `chart`, immer `meta` (Titel/Symptom/case_id).
- **`inputs/*`:** aktive `config.json`, Sidecars, optional Preis-Modell und `cons_data.csv`.
- **`README.txt`:** Kurzbeschreibung der Struktur.

Dateiname: `debug_dump_YYYYMMDD_HHMMSS.zip` unter `runtime/chart_debug/` (oder `ui.chart_debug_capture_dir`).

### Replay (teilautomatisch)

```bash
python -m scripts.replay_debug_dump path/to/debug_dump_….zip
python -m scripts.replay_debug_dump path/to/debug_dump_….zip --html-out /tmp/chart1.html
```

Beim Entpacken eines ZIPs baut das Skript die Config-Snapshots aus `recorder/configs.pack.json` wieder als einzelne Dateien `recorder/configs/<hash>.json` auf; der Inhalt wird per Prüfsumme kontrolliert. Die Zyklen `recorder/cycles_*.jsonl.xz` schreibt es wieder als `cycles_*.jsonl.gz`. Wurde ein Paket von Hand entpackt, erledigt beides `python -m runtime_store.recorder_config_pack <Ordner>/recorder`.

Das Skript prüft die Pflichtdateien und führt einen Smoke-Pfad aus. Es parst die Historie und baut bei vorhandenem `chart.display_rows` zusätzlich Chart 1 neu auf. Akzeptiert werden nur Dumps mit `schema_version: 3` und `dump_type: debug`.

## Typische Betriebsfehler

- **App zeigt alte Werte:** `optimizer_run_state.json` fehlt oder `main.py` läuft nicht. Kopfzeile im Sankey „Energiefluss (Live)“ prüfen.
- **Keine Börsenpreise:** Liefert keine Quelle (ENTSO-E, Energy-Charts, aWATTar) und kein Cache einen Preis, bricht der Lauf mit einer Fehlermeldung ab. Netzwerk prüfen; Details im Log (`Day-Ahead …`).
- **Verbrauchsprofil fehlt oder ist nicht lesbar:** Die Live-Planung braucht die Profile `consumption_profiles.csv` (Grundlast), `total_consumption_profiles.csv` (Gesamtverbrauch) und, für gemessene flexible Verbraucher, `flexible_consumer_profiles.csv`. Earnie berechnet sie aus `cons_data.csv` neu, wenn eine Datei fehlt, einem gemessenen Verbraucher seine Spalte fehlt oder ein neuer Monat beginnt. Fehlt eine Datei trotzdem, ist sie nicht lesbar oder fehlen ihr Spalten oder Stunden, bricht der Lauf mit `Optimierung abgebrochen: Verbrauchsprofil …` ab. Earnie plant dann nicht mit erfundenen Lastwerten, sondern versucht es im nächsten Zyklus erneut. Abhilfe steht in der Meldung:
  - `cons_data.csv` fehlt oder ist leer: im Szenario-Explorer **Verbrauchsdaten generieren (synthetisch, Messwerte bleiben)** ausführen oder warten, bis gemessene Verbrauchsdaten vorliegen. Der nächste Zyklus berechnet die Profile daraus.
  - Profil-Datei nicht lesbar oder ohne Spalte: die genannte Datei in `runtime/` löschen. Der nächste Zyklus berechnet sie aus `cons_data.csv` neu.
  - In der App erscheint dieselbe Meldung als Fehler, wenn der Monitor einen Plan rechnen will.
- **`cons_data.csv` enthält einen Wert, der keine Zahl ist:** Steht in einer Leistungsspalte (`*_kw`) etwas anderes als eine Zahl mit Punkt als Dezimaltrenner (z. B. `1,5` nach einer Bearbeitung in einer Tabellenkalkulation), lädt Earnie die Datei nicht. Die Meldung nennt Spalte und Zeitstempel. Die Zeilen in der Datei korrigieren oder die Verbrauchsdaten neu erzeugen. Eine leere Zelle gilt als 0 kW.
- **Kaum Grundlast in der Verbrauchs-Baseline (Warnung im Live-Monitor und im Szenario-Explorer):** Die Verbraucher des Hausprofils brauchen fast den ganzen Jahresverbrauch, für die Grundlast bleibt nur die Untergrenze von 2 %. Die Baseline wird trotzdem erzeugt, für Stunden ohne Messwerte plant Earnie dann aber mit zu wenig Verbrauch. Die Meldung nennt einen passenden Jahresverbrauch. Prüfe zuerst, ob ein Verbraucher (z. B. die Wärmepumpe) zu hoch angesetzt ist, und erzeuge die Baseline nach der Änderung neu.
- **Batteriegrenze wird zurückgelesen (Warnung im Live-Monitor):** Die live gelesene maximale Lade- oder Entladeleistung folgt dem Wert, den Earnie selbst schreibt. Earnie plant dann mit seinem eigenen Sollwert als Gerätegrenze; ein geschriebenes Entladelimit von 0 sperrt so die Batterie auch für die nächsten Pläne. Verbinde `get_ess_max_charge_power` / `get_ess_max_discharge_power` mit der festen Grenze des Geräts oder schalte an der Batterie **Grenzwerte im Live-Betrieb vom Wechselrichter / Speicher übernehmen** ab.
- **Verbrauchs-Baseline veraltet (Warnung im Live-Monitor):** Für Stunden ohne Messwerte enthält `cons_data.csv` synthetische Werte aus der Hauskonfiguration. Ändert sich die Hauskonfiguration (z. B. Nennleistung, Laufzeiten oder Verbraucher), passen diese Werte und die daraus berechneten Profile nicht mehr; die Planung und die Linie **SoC BL Ziel** rechnen dann mit veralteten Lastformen. Der Live-Monitor zeigt das als Warnung. **Baseline neu erzeugen** schreibt die synthetischen Stunden aus der aktuellen Hauskonfiguration neu, behält alle gemessenen Stunden und berechnet die Profile sofort neu. Ein Fortschrittsbalken zeigt den Monat, der gerade berechnet wird (gilt auch für **Verbrauchsdaten generieren** im Szenario-Explorer). Die Klimadaten dafür lädt Earnie je Kalenderjahr aus dem Open-Meteo-Archiv; dauert dieser Download länger als 120 s (langsames Netz oder Ratenlimit), bricht die Generierung mit einer Meldung ab und kann später erneut gestartet werden.
- **Verbrauchsdaten generieren meldet „Das Ist-Szenario hat kein Hausprofil“:** Synthetische Verbrauchsdaten entstehen ausschließlich aus dem Hausprofil des Ist-Szenarios (Verbraucher, PV-Ausrichtung, Standort). Im Szenarienkonfigurator ein Hausprofil für das Ist-Szenario wählen und speichern, dann erneut generieren. Nennt die Meldung ein Hausprofil, das nicht gefunden wurde, wurde es gelöscht oder umbenannt; dann ein vorhandenes Hausprofil wählen.
- **Nur Migrations-Assistent nach Update:** Die Config muss angepasst werden, siehe [Update und Migration](#update-und-migration). `main.py` startet erst danach.
