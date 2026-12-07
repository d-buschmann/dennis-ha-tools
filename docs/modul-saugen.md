# Modul „Saugroboter & Raumreinigung“ – Spezifikation

Status: **Testversion (0.7.0)**. Ziel: Saugaufträge pro Raum ohne Roboterauswahl,
verlässliche Erkennung „Raum erfolgreich gereinigt“ und ein dauerhafter
Reinigungsverlauf pro Raum – als Grundlage für das Saug-Dashboard.

## Ausgangslage

* Zwei Roborock-Roboter (offizielle Integration):
  * `vacuum.wohnzimmer_staubsauger` (a135, kann wischen) – Wohnbereich
  * `vacuum.abstellraum_staubsauger` (a10, **kann nicht wischen**) – Küche + Abstellraum
* Kein eigener Raum: Abstellraum (gehört zur Küche), Arbeitsschrank (liegt im Schlafzimmer-Segment).
* Bisher: `input_boolean.*_staub_auftrag_*`, Start-Skripte, Saugstärke-Helfer.
  Der HA-Verlauf reicht nur 10 Tage und kennt keinen „Erfolg“.

## Raumzuordnung

1. Beim Start ruft das Modul je Roboter `roborock.get_maps` auf und erhält die
   Roborock-Räume (ID + Name).
2. Jeder Raumname wird einem HA-Bereich zugeordnet: exakter Name oder ID →
   Name enthält Bereichsnamen (z. B. „Robins Zimmer“ → Robin).
3. Abweichungen stellt man im Optionsmenü im zweiten Schritt **Raumzuordnung**
   ein: ein Auswahlfeld pro Roboter und Roborock-Raum mit
   *Automatisch (…)*, *Nicht saugen* oder einem Bereich.
   * *Nicht saugen*: Raum, den der Roboter kennt, aber nicht reinigt
     (Wohnzimmer-Roboter → Küche).
   * Zwei Räume auf denselben Bereich: werden immer gemeinsam gereinigt und
     zählen als ein Raum (Abstellraum → Küche).
   Gespeichert als `{roboter: {raum_id: area_id | "-"}}`.
4. Ein Bereich gehört dem Roboter, dessen Karte ihn (nicht ignoriert) enthält.

| Option | Standard |
|---|---|
| Saugroboter | – |
| Roboter ohne Wischfunktion | – |
| Raumzuordnung (Schritt 2) | Automatisch |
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
