# Home Tools (Home Assistant)

<img src="custom_components/home_tools/brand/icon.png" alt="Home Tools Icon" width="96">

Modulare Sammlung eigener Funktionen für Home Assistant. Jedes Modul ist ein
eigener Eintrag unter Geräte & Dienste → Home Tools („Szenen“, „Saugen“).

| Modul | Funktion |
|---|---|
| Aktive Szene pro Raum | Sensor mit dem Namen der aktiven Szene je Raum |
| Saugroboter & Raumreinigung *(Test)* | Saugaufträge pro Raum, Erfolgserkennung, Reinigungsverlauf – siehe [docs/modul-saugen.md](docs/modul-saugen.md) |

## Modul: Aktive Szene pro Raum

Zeigt pro Raum (Bereich) die gerade aktive Szene an. Für jeden Bereich mit
mindestens einer Szene entsteht ein Dienst **Szenen**, der dem Raum
zugeordnet ist, mit dem Sensor `sensor.[raum]_aktiveszene`,
z. B. `sensor.wohnzimmer_aktiveszene` → `Fernsehabend`.

Die Erkennung funktioniert wie bei Stateful Scenes: Eine Szene gilt als aktiv,
wenn alle ihre Entitäten den gespeicherten Zustand haben (mit Toleranz bei
Helligkeit, Farbe, Position, Lautstärke …).

## Modul: Saugroboter & Raumreinigung (Test)

Saugaufträge pro Raum, ohne Roboter auszuwählen: Jeder Raum ist über die
Roborock-Karte einem Roboter zugeordnet, mitlaufende Räume kommen automatisch
dazu. Das Modul erkennt pro Lauf, welche Räume wirklich gereinigt wurden
(Mindestzeit im Raum, ohne Fehler) und speichert pro Raum dauerhaft, wann
gesaugt bzw. gewischt wurde.

Pro Raum ein Dienst **Saugen** mit `sensor.[raum]_zuletztgesaugt`, `sensor.[raum]_zuletztgewischt`,
`sensor.[raum]_reinigungen`, `binary_sensor.[raum]_reinigungfaellig`,
`switch.[raum]_saugauftrag`. Pro Roboter: `sensor.[roboter]_auftrag`.
Aktionen: `home_tools.vacuum_start`, `home_tools.vacuum_mark_cleaned`.

Einrichten: Home Tools → Eintrag hinzufügen → „Saugen“, dann Zahnrad: Roboter auswählen; im zweiten
Schritt pro Roborock-Raum den Bereich wählen (oder „Nicht saugen“). Details:
[docs/modul-saugen.md](docs/modul-saugen.md).

## Installation

1. Ordner `custom_components/home_tools` nach `/config/custom_components/` kopieren
   (oder das Repository in HACS als benutzerdefiniertes Repository hinzufügen).
2. Home Assistant neu starten.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → Home Tools*.
4. Einstellungen später über **Konfigurieren** an der Integration.

Voraussetzung: Home Assistant 2024.11 oder neuer.

## So entscheidet der Sensor

| Situation | Anzeige |
|---|---|
| Genau eine Szene passt | deren Name |
| Mehrere Szenen passen | die zuletzt aktivierte (bei Gleichstand: die mit den meisten Entitäten) |
| Alle Lichter im Raum sind aus | `Aus` (hat Vorrang vor Szenen; Text einstellbar, leer = abgeschaltet) |
| Keine bzw. keine erreichbaren Lichter im Raum | passende Szene, sonst `Aus` |
| Keine Szene passt | Text aus den Optionen (Standard „Keine“, leer = unbekannt) |
| Szene wurde gerade aktiviert | sofort deren Name; der tatsächliche Zustand der Lampen danach gilt ebenfalls als „Szene aktiv“ (Lampen treffen Farben oft nicht exakt) |

**Raum einer Szene:** Bereich der `scene.*`-Entität. Ist keiner gesetzt und
liegen alle Geräte der Szene im selben Bereich, wird dieser genommen
(abschaltbar).

**Welche Szenen:** alle Szenen aus Home Assistant selbst (`scenes.yaml`,
Szenen-Editor, Packages). Szenen anderer Integrationen (z. B. Hue-Szenen)
haben keinen gespeicherten Soll-Zustand und werden übersprungen.

Ändern sich Szenen, Bereiche oder Zuordnungen, lädt sich die Integration
selbst neu.

**Attribute des Sensors:** `mismatch` (warum die zuletzt aktivierte Szene nicht passt), `scene_entity_id`, `last_activated`,
`matching_scenes`, `available_scenes`, `area_id`.

## Optionen

| Option | Standard | Bedeutung |
|---|---|---|
| Aktivierte Module | alle | Module an-/abschalten |
| Text, wenn alle Lichter aus | `Aus` | leer lassen → Funktion aus |
| Text ohne Szene | `Keine` | leer lassen → Zustand „unbekannt“ |
| Toleranz | 2 % | erlaubte Abweichung je Wertebereich |
| Entprellzeit | 1 s | Wartezeit nach einer Änderung |
| Einschwingzeit | 3 s | Szene gilt nach Aktivierung so lange als aktiv |
| Nicht verfügbare ignorieren | aus | `unavailable` blockiert die Szene nicht |
| Nur Ein/Aus vergleichen | aus | Attribute ignorieren |
| Bereich der Geräte nutzen | an | siehe oben |

## Aufbau und neue Module

```
custom_components/home_tools/
├── __init__.py          # Kern: lädt Module, leitet Plattformen weiter, räumt leere Geräte auf
├── config_flow.py       # Einrichtung (ein Eintrag pro Modul) + Optionsmenü
├── sensor.py            # Plattform sammelt Sensoren aller Module ein
├── core/
│   ├── module.py        # Basisklasse HomeToolsModule
│   └── devices.py       # ein Gerät (Dienst) pro Raum und Modul
└── modules/
    ├── __init__.py      # MODULES-Register
    ├── active_scene/    # Modul "Aktive Szene pro Raum"
    │   ├── __init__.py  # Modul + AreaTracker (Events, Entprellen, Auswahl)
    │   ├── matcher.py   # Vergleich Soll/Ist (ohne HA-Abhängigkeiten)
    │   ├── scene_store.py
    │   └── sensor.py
    └── vacuum/          # Modul "Saugroboter & Raumreinigung"
        ├── __init__.py  # Modul: Roboter, Raumzuordnung, Aktionen, Speicher
        ├── tracker.py   # Lauf-/Erfolgslogik (ohne HA-Abhängigkeiten)
        ├── entity_base.py
        ├── sensor.py · binary_sensor.py · switch.py
```

Neues Modul hinzufügen:

1. Ordner `modules/<name>/` anlegen, Klasse von `HomeToolsModule` ableiten
   (`key`, `name`, `platforms`, `default_options`, `async_setup`,
   `async_setup_platform`).
2. In `modules/__init__.py` in `MODULES` eintragen.
3. Optionsfelder über `options_schema` liefern und in `strings.json` sowie
   `translations/*.json` beschriften (Schlüssel `<modul>_<option>`).
4. Für eine neue Plattform (z. B. `select`, `switch`) eine Datei wie
   `sensor.py` im Hauptordner anlegen – sie ruft nur
   `module.async_setup_platform(...)` auf.
5. Entitäten mit `module_device_info(...)` an ein eigenes Gerät pro Raum
   hängen (Name = Modulfunktion, Bereich = Raum).

## Updates

Versionen sind Zahlen (z. B. `0.4.0`). Für ein Update `version` in
`custom_components/home_tools/manifest.json` erhöhen und auf `main` pushen –
die GitHub Action `.github/workflows/release.yml` legt daraus automatisch ein
Release an, das HACS als Update anbietet. Pushes ohne neue Version erscheinen
nicht als Update.

Das Icon liegt in `custom_components/home_tools/brand/` und wird ab
Home Assistant 2026.3 automatisch angezeigt.
