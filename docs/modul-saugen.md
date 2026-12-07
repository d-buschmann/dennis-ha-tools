# Modul „Saugroboter & Raumreinigung“ – Spezifikation

Status: **Testversion (0.7.0)**. Ziel: Saugaufträge pro Raum ohne Roboterauswahl,
verlässliche Erkennung „Raum erfolgreich gereinigt“ und ein dauerhafter
Reinigungsverlauf pro Raum – als Grundlage für das Saug-Dashboard.

## Ausgangslage

* Zwei Roborock-Roboter (offizielle Integration):
  * `vacuum.wohnzimmer_staubsauger` (a135, kann wischen) – Wohnbereich
  * `vacuum.abstellraum_staubsauger` (a10, **kann nicht wischen**) – Küche + Abstellraum
* Mitlaufende Räume: Schlafzimmer + Arbeitsschrank, Küche + Abstellraum.
* Bisher: `input_boolean.*_staub_auftrag_*`, Start-Skripte, Saugstärke-Helfer.
  Der HA-Verlauf reicht nur 10 Tage und kennt keinen „Erfolg“.

## Raumzuordnung

1. Beim Start ruft das Modul je Roboter `roborock.get_maps` auf und erhält die
   Roborock-Räume (ID + Name).
2. Jeder Raumname wird einem HA-Bereich zugeordnet: exakter Name oder ID →
   Name enthält Bereichsnamen (z. B. „Robins Zimmer“ → Robin).
3. Abweichungen regelt die Option **Raumzuordnung** (Name oder Raum-ID → area_id),
   global oder je Roboter:
   ```yaml
   "Vici's Zimmer": kinderzimmer_2
   vacuum.abstellraum_staubsauger:
     "16": kuche
   ```
4. Ein Bereich gehört dem Roboter, dessen Karte ihn enthält. Mitlaufende Räume
   (Option **Mitlaufende Räume**) werden beim Start automatisch ergänzt:
   ```yaml
   schlafzimmer: [arbeitszimmer]
   kuche: [abstellraum]
   ```

## Erfolgserkennung

Ein Lauf beginnt, wenn der Roboter in `cleaning` wechselt, und endet bei
`docked`/`charging`/`idle`. Während des Laufs:

* Zeit pro Raum wird nur gezählt, solange der Roboter **saugt** (nicht bei
  Rückfahrt/Pause), Raum aus `…_aktuellerraum`.
* Art pro Raum aus dem Reinigungsmodus (`select` mit `vac_and_mop`):
  `vacuum` → gesaugt, `mop` → gewischt, sonst beides. Roboter ohne Wischfunktion
  → immer gesaugt.
* Fehler: Zustand `error` oder Fehlersensor ≠ `none`.

Am Ende gilt ein Raum als **gereinigt**, wenn der Roboter dort mindestens die
**Mindestzeit** (Standard 2 min) gesaugt hat. `success` ist falsch, wenn der Lauf
einen Fehler hatte. Auftragsergebnis: `fertig`, `unvollständig` (bestellte Räume
nicht erreicht) oder `fehler`.

## Entitäten

Pro Raum (Gerät **Saugen** im Bereich):

| Entität | Inhalt |
|---|---|
| `sensor.<raum>_zuletztgesaugt` | Zeitstempel letzte erfolgreiche Reinigung (gesaugt oder beides) |
| `sensor.<raum>_zuletztgewischt` | dito für gewischt |
| `sensor.<raum>_reinigungen` | Anzahl Reinigungstage im Zeitraum; Attribute `days` (`{"2026-12-06": "v"\|"m"\|"b"}`) und `history` (letzte 20) |
| `binary_sensor.<raum>_reinigungfaellig` | an, wenn länger als „fällig nach“ nicht gereinigt |
| `switch.<raum>_saugauftrag` | Raum für den nächsten Auftrag auswählen (ersetzt `input_boolean`) |

Pro Roboter (am Gerät **Saugen** des Raums, in dem er steht): `sensor.<roboter>_auftrag` –
`bereit`/`läuft`/`fertig`/`unvollständig`/`fehler`, Attribute `job`,
`cleaned_so_far`, `last_cleaned`, `last_missing`, `segments`, …

## Aktionen

* `home_tools.vacuum_start` – `areas` (leer = alle eingeschalteten Schalter),
  `repeat` (1–3), `fan_speed`, `clean_mode`. Verteilt auf die Roboter, ergänzt
  mitlaufende Räume, startet parallel per `vacuum.send_command`
  `app_segment_clean`, setzt die Auswahl-Schalter zurück. Antwort: welche Räume
  und Raum-IDs je Roboter gestartet wurden.
* `home_tools.vacuum_mark_cleaned` – `areas`, `kind` (`v`/`m`/`b`) für manuelles Saugen.

## Optionen

| Option | Standard |
|---|---|
| Saugroboter | – |
| Roboter ohne Wischfunktion | – |
| Raumzuordnung | `{}` |
| Mitlaufende Räume | `{}` |
| Mindestzeit im Raum | 2 min |
| Reinigung fällig nach | 3 Tage |
| Zeitraum für „Reinigungen“ | 30 Tage |
| Verlauf aufbewahren | 90 Tage |

## Speicherung

`.storage/home_tools.<entry_id>.vacuum`: Reinigungen pro Raum (gekürzt auf die
Aufbewahrungsdauer) und die Auftrags-Auswahl. Unabhängig vom Recorder.

## Offene Punkte / zu testen

* Ob `roborock.get_maps` bei beiden Modellen Raumnamen liefert (sonst Raumzuordnung per ID).
* `app_segment_clean`: einfache Liste der Raum-IDs; Wiederholungen nutzen die
  erweiterte Form `[{"segments": [...], "repeat": n}]` – ggf. modellabhängig.
* Optional später: Roborock-Reinigungshistorie als zusätzliche Bestätigung,
  Intervall pro Raum, Zeitpläne.
