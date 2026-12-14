"""Reine Logik des Saug-Moduls (ohne Home-Assistant-Abhängigkeiten, testbar).

* ``RunTracker`` verfolgt einen Roboter: Wann startet/endet ein Lauf, in
  welchem Raum war er wie lange (nur während er wirklich saugt), mit welchem
  Modus, gab es Fehler?
* Am Ende eines Laufs entstehen ``CleanRecord``s für alle Räume, in denen der
  Roboter mindestens die Mindestzeit gereinigt hat.
* Hilfsfunktionen ordnen Roborock-Raumnamen den HA-Bereichen zu und werten
  den gespeicherten Verlauf aus.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

CLEANING_STATES = {"cleaning"}
END_STATES = {"docked", "idle", "charging"}
ERROR_STATES = {"error"}

KIND_VACUUM = "v"
KIND_MOP = "m"
KIND_BOTH = "b"

RESULT_IDLE = "bereit"
RESULT_RUNNING = "läuft"
RESULT_DONE = "fertig"
RESULT_PARTIAL = "unvollständig"
RESULT_ERROR = "fehler"
# Annahme für Räume ohne Verlauf: 10 Minuten
DEFAULT_ROOM_SECONDS = 600.0


def kind_from_mode(mode: str | None, can_mop: bool) -> str:
    """Reinigungsart aus dem Modus der Roborock-Select-Entität."""
    if not can_mop:
        return KIND_VACUUM
    value = (mode or "").lower()
    if value in ("", "vacuum", "unknown", "unavailable", "none"):
        return KIND_VACUUM
    if value == "mop":
        return KIND_MOP
    return KIND_BOTH  # vac_and_mop, vac_then_mop, custom …


def merge_kind(a: str | None, b: str) -> str:
    if not a or a == b:
        return b
    return KIND_BOTH


def normalize(text: str) -> str:
    """Raumnamen vergleichbar machen: klein, ohne Akzente/Satzzeichen."""
    text = unicodedata.normalize("NFKD", str(text).lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.replace("ß", "ss")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def match_area(
    name: str, areas: dict[str, str], overrides: dict[str, str] | None = None
) -> str | None:
    """Roborock-Raumname -> area_id.

    ``areas``: area_id -> Anzeigename. ``overrides``: Raumname -> area_id.
    Reihenfolge: Override, exakter Name/ID, Name enthält Bereichsnamen.
    """
    if not name:
        return None
    n = normalize(name)
    for key, area_id in (overrides or {}).items():
        if normalize(key) == n and area_id in areas:
            return area_id
    for area_id, area_name in areas.items():
        if n in (normalize(area_name), normalize(area_id)):
            return area_id
    best = None
    for area_id, area_name in areas.items():
        a = normalize(area_name)
        if a and (a in n or n in a) and (best is None or len(a) > len(normalize(areas[best]))):
            best = area_id
    return best


@dataclass
class CleanRecord:
    """Ein gereinigter Raum aus einem Lauf."""

    area: str
    start: float  # Unix-Zeit, als der Roboter den Raum betrat
    seconds: float
    kind: str
    robot: str
    success: bool

    def as_dict(self) -> dict[str, Any]:
        return {"a": self.area, "t": round(self.start), "s": round(self.seconds),
                "k": self.kind, "r": self.robot, "ok": self.success}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> CleanRecord:
        return cls(d["a"], float(d["t"]), float(d.get("s", 0)), d.get("k", KIND_VACUUM),
                   d.get("r", ""), bool(d.get("ok", True)))


@dataclass
class RunResult:
    robot: str
    status: str
    started: float
    ended: float
    records: list[CleanRecord]
    missing: list[str]
    job: list[str]


@dataclass
class _Run:
    started: float
    job: set[str] = field(default_factory=set)
    seconds: dict[str, float] = field(default_factory=dict)
    first_seen: dict[str, float] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)
    error: bool = False
    auto_job: bool = False  # außerhalb des Moduls gestartet: Auftrag = besuchte Räume


class RunTracker:
    """Verfolgt die Läufe eines Roboters."""

    def __init__(self, robot: str, can_mop: bool = True, min_seconds: float = 120) -> None:
        self.robot = robot
        self.can_mop = can_mop
        self.min_seconds = min_seconds
        self.state: str | None = None
        self.area: str | None = None
        self.mode: str | None = None
        self.run: _Run | None = None
        self._since: float | None = None  # Beginn des aktuellen Raum-Abschnitts beim Saugen
        self.pending_job: set[str] = set()
        self.last_result: RunResult | None = None

    # ---- Eingänge ---------------------------------------------------------

    def set_job(self, areas: set[str]) -> None:
        """Vom Modul gestarteter Auftrag; gilt für den nächsten Lauf."""
        self.pending_job = set(areas)
        if self.run is not None and (not self.run.job or self.run.auto_job):
            self.run.job = set(areas)
            self.run.auto_job = False

    def mode_changed(self, mode: str | None, now: float) -> None:
        self._close(now)
        self.mode = mode
        self._open(now)

    def room_changed(self, area: str | None, now: float) -> None:
        self._close(now)
        self.area = area
        self._track_visit()
        self._open(now)

    def _track_visit(self) -> None:
        if self.run is not None and self.run.auto_job and self.area and self.state in CLEANING_STATES:
            self.run.job.add(self.area)

    def error_changed(self, is_error: bool) -> None:
        if is_error and self.run is not None:
            self.run.error = True

    def state_changed(self, state: str | None, now: float) -> RunResult | None:
        self._close(now)
        self.state = state
        result = None
        if state in CLEANING_STATES and self.run is None:
            self.run = _Run(started=now, job=set(self.pending_job), auto_job=not self.pending_job)
            self.pending_job = set()
        elif self.run is not None and state in ERROR_STATES:
            self.run.error = True
        elif self.run is not None and state in END_STATES:
            result = self._finish(now)
        self._track_visit()
        self._open(now)
        return result

    # ---- intern -----------------------------------------------------------

    def _open(self, now: float) -> None:
        self._since = now if (self.run is not None and self.state in CLEANING_STATES) else None

    def _close(self, now: float) -> None:
        run, since = self.run, self._since
        self._since = None
        if run is None or since is None or self.area is None:
            return
        dur = max(0.0, now - since)
        if dur <= 0:
            return
        run.seconds[self.area] = run.seconds.get(self.area, 0.0) + dur
        run.first_seen.setdefault(self.area, since)
        run.kinds[self.area] = merge_kind(run.kinds.get(self.area), kind_from_mode(self.mode, self.can_mop))

    def _finish(self, now: float) -> RunResult:
        run = self.run
        assert run is not None
        self.run = None
        ok = not run.error
        records = [
            CleanRecord(area, run.first_seen[area], secs, run.kinds.get(area, KIND_VACUUM), self.robot, ok)
            for area, secs in run.seconds.items()
            if secs >= self.min_seconds
        ]
        cleaned = {r.area for r in records}
        missing = sorted(run.job - cleaned)
        if run.error:
            status = RESULT_ERROR
        elif missing:
            status = RESULT_PARTIAL
        else:
            status = RESULT_DONE
        self.last_result = RunResult(self.robot, status, run.started, now, records, missing, sorted(run.job))
        return self.last_result

    def _in_room(self, area: str) -> bool:
        """Roboter reinigt gerade diesen Bereich (dann gilt er noch nicht als fertig)."""
        return area == self.area and self.state in CLEANING_STATES

    def seconds_in(self, area: str, now: float) -> float:
        """Bisherige Reinigungszeit im Bereich während des laufenden Laufs (inkl. aktuellem Abschnitt)."""
        run = self.run
        if run is None:
            return 0.0
        secs = run.seconds.get(area, 0.0)
        if area == self.area and self._since is not None:
            secs += max(0.0, now - self._since)
        return secs

    def progress(self, expected: dict[str, float], now: float, default: float = DEFAULT_ROOM_SECONDS) -> int | None:
        """Fortschritt des gesamten Auftrags in % (gleitend).

        Fertige Räume (verlassen, Mindestzeit erreicht) zählen voll; im aktuellen
        Raum zählt die bisherige Zeit im Verhältnis zur üblichen Dauer früherer
        Läufe (höchstens 95 %, bis der Raum verlassen wird).
        """
        run = self.run
        if run is None or not run.job:
            return None
        total = 0.0
        for area in run.job:
            secs = self.seconds_in(area, now)
            if not self._in_room(area) and secs >= self.min_seconds:
                total += 1.0
            else:
                exp = max(expected.get(area, default), self.min_seconds)
                total += min(0.95, secs / exp)
        return round(total / len(run.job) * 100)

    def room_progress(self, expected: dict[str, float], now: float, default: float = DEFAULT_ROOM_SECONDS) -> dict[str, int]:
        """Fortschritt je Raum des Auftrags in % (fertig = 100, aktueller Raum gleitend, offen = 0)."""
        run = self.run
        if run is None:
            return {}
        out: dict[str, int] = {}
        for area in sorted(run.job):
            secs = self.seconds_in(area, now)
            if not self._in_room(area) and secs >= self.min_seconds:
                out[area] = 100
            else:
                out[area] = round(min(0.95, secs / max(expected.get(area, default), self.min_seconds)) * 100)
        return out

    def remaining_minutes(self, expected: dict[str, float], now: float, default: float = DEFAULT_ROOM_SECONDS) -> int | None:
        """Geschätzte Restzeit des Auftrags in Minuten (übliche Dauer offener Räume minus bisherige Zeit)."""
        run = self.run
        if run is None or not run.job:
            return None
        rest = 0.0
        for area in run.job:
            secs = self.seconds_in(area, now)
            if not self._in_room(area) and secs >= self.min_seconds:
                continue
            rest += max(0.0, max(expected.get(area, default), self.min_seconds) - secs)
        return round(rest / 60)

    @property
    def status(self) -> str:
        if self.run is not None:
            return RESULT_RUNNING
        return self.last_result.status if self.last_result else RESULT_IDLE

    @property
    def current_job(self) -> list[str]:
        if self.run is not None:
            return sorted(self.run.job)
        return sorted(self.pending_job)

    @property
    def cleaned_so_far(self) -> list[str]:
        if self.run is None:
            return []
        return sorted(a for a, s in self.run.seconds.items() if s >= self.min_seconds and not self._in_room(a))


# ---- Auswertung des Verlaufs -------------------------------------------------

def last_time(records: list[CleanRecord], kinds: set[str]) -> datetime | None:
    times = [r.start + r.seconds for r in records if r.success and r.kind in kinds]
    return datetime.fromtimestamp(max(times), tz=timezone.utc) if times else None


def day_map(records: list[CleanRecord], days: int, now: datetime) -> dict[str, str]:
    """Datum (lokal, ISO) -> Art, für die letzten ``days`` Tage (nur erfolgreiche)."""
    start = (now - timedelta(days=days - 1)).date()
    out: dict[str, str] = {}
    for r in records:
        if not r.success:
            continue
        d = datetime.fromtimestamp(r.start, tz=now.tzinfo).date()
        if d >= start:
            key = d.isoformat()
            out[key] = merge_kind(out.get(key), r.kind)
    return dict(sorted(out.items()))


def day_runs(records: list[CleanRecord], days: int, now: datetime, window: float = 3600) -> dict[str, list[str]]:
    """Datum (lokal, ISO) -> Arten der einzelnen erfolgreichen Reinigungen, zeitlich sortiert.

    Reinigungen, die weniger als ``window`` Sekunden (Standard 1 Stunde) nach der
    zuletzt gezählten beginnen, gelten als dieselbe (z. B. nach einer Unterbrechung);
    ihre Art wird zusammengeführt.
    """
    start = (now - timedelta(days=days - 1)).date()
    out: dict[str, list[str]] = {}
    last: float | None = None
    last_key: str | None = None
    for r in sorted(records, key=lambda x: x.start):
        if not r.success:
            continue
        d = datetime.fromtimestamp(r.start, tz=now.tzinfo).date()
        if d < start:
            continue
        key = d.isoformat()
        if last is not None and r.start - last < window and last_key in out:
            out[last_key][-1] = merge_kind(out[last_key][-1], r.kind)
            continue
        out.setdefault(key, []).append(r.kind)
        last, last_key = r.start, key
    return dict(sorted(out.items()))

def expected_durations(records: dict[str, list[CleanRecord]], robot: str, last: int = 10) -> dict[str, float]:
    """Übliche Reinigungsdauer je Bereich (Median der letzten erfolgreichen Läufe dieses Roboters)."""
    out: dict[str, float] = {}
    for area, recs in records.items():
        secs = sorted(r.seconds for r in sorted(recs, key=lambda x: x.start)[-last:] if r.success and r.robot == robot)
        if secs:
            mid = len(secs) // 2
            out[area] = secs[mid] if len(secs) % 2 else (secs[mid - 1] + secs[mid]) / 2
    return out


def prune(records: list[CleanRecord], keep_days: int, now: float) -> list[CleanRecord]:
    limit = now - keep_days * 86400
    return [r for r in records if r.start >= limit]
