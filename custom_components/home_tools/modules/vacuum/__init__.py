"""Modul "Saugroboter & Raumreinigung".

* Verteilt Saugaufträge automatisch auf die Roboter: Jeder Raum (Bereich) ist
  über die Roborock-Raum-IDs (``roborock.get_maps``) einem Roboter zugeordnet.
  Mitlaufende Räume (z. B. Küche + Abstellraum) kommen automatisch dazu.
* Verfolgt jeden Lauf (``tracker.RunTracker``) und speichert pro Raum dauerhaft,
  wann er erfolgreich gesaugt und/oder gewischt wurde.
* Erfolgreich = Roboter war während des Saugens mindestens die Mindestzeit im
  Raum und der Lauf endete ohne Fehler im Dock.

Entitäten pro Raum (Gerät "Saugen"):
  sensor.<raum>_zuletztgesaugt, sensor.<raum>_zuletztgewischt,
  sensor.<raum>_reinigungen, binary_sensor.<raum>_reinigungfaellig,
  switch.<raum>_saugauftrag
Pro Roboter (am Gerät "Saugen" seines Raums): sensor.<roboter>_auftrag
Aktionen: home_tools.vacuum_start, home_tools.vacuum_mark_cleaned
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_ENTITY_ID, Platform
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from ...const import DOMAIN
from ...core.module import HomeToolsModule
from .tracker import (
    KIND_BOTH,
    KIND_MOP,
    KIND_VACUUM,
    CleanRecord,
    RunResult,
    RunTracker,
    match_area,
    prune,
)

_LOGGER = logging.getLogger(__name__)

# Werte in der Raum-Zuordnung, mit denen ein Roborock-Raum für diesen Roboter ignoriert wird
IGNORE_VALUES = {"-", "", "ignorieren", "ignore", "none"}

# Auswahlwerte im Schritt "Raumzuordnung"
ROOM_AUTO = "__auto__"
ROOM_IGNORE = "-"

STORE_VERSION = 1
SERVICE_START = "vacuum_start"
SERVICE_MARK = "vacuum_mark_cleaned"
SERVICE_SCHEDULE = "vacuum_schedule"


async def async_get_rooms(hass: HomeAssistant, entity_id: str) -> dict[str, str]:
    """Roborock-Räume eines Roboters: Raum-ID -> Raumname (leer bei Fehler)."""
    try:
        resp = await hass.services.async_call(
            "roborock", "get_maps", {ATTR_ENTITY_ID: entity_id}, blocking=True, return_response=True
        )
    except Exception as err:  # noqa: BLE001 – Roborock nicht verfügbar o. Ä.
        _LOGGER.warning("Räume von %s konnten nicht geladen werden: %s", entity_id, err)
        return {}
    data = (resp or {}).get(entity_id, resp) or {}
    rooms: dict[str, str] = {}
    for room_map in data.get("maps", []):
        for seg_id, room_name in (room_map.get("rooms") or {}).items():
            rooms[str(seg_id)] = str(room_name)
    return rooms


def _robot_overrides(overrides: dict[str, Any], entity_id: str) -> dict[str, str]:
    """Globale Einträge plus die des Roboters (Roboter gewinnt)."""
    flat = {k: v for k, v in overrides.items() if isinstance(v, str)}
    own = overrides.get(entity_id)
    if isinstance(own, dict):
        flat.update({str(k): v for k, v in own.items() if isinstance(v, str)})
    return flat


def _robot_label(hass: HomeAssistant, entity_id: str, area_names: dict[str, str]) -> str:
    """Eindeutiger Anzeigename: "Roboter Wohnzimmer" (Bereich des Roboters)."""
    reg = er.async_get(hass).async_get(entity_id)
    area_id = reg.area_id if reg else None
    if reg and not area_id and reg.device_id:
        device = dr.async_get(hass).async_get(reg.device_id)
        area_id = device.area_id if device else None
    if area_id and area_id in area_names:
        return f"Roboter {area_names[area_id]}"
    state = hass.states.get(entity_id)
    return (state.name if state else None) or entity_id


class Robot:
    """Ein Roboter mit seinen zugehörigen Entitäten und seiner Raumzuordnung."""

    def __init__(self, entity_id: str, can_mop: bool, min_seconds: float) -> None:
        self.entity_id = entity_id
        self.room_sensor: str | None = None
        self.mode_select: str | None = None
        self.error_sensor: str | None = None
        self.area_id: str | None = None
        self.segments: dict[str, list[int]] = {}  # area_id -> Roborock-Raum-IDs
        self.room_names: dict[str, str] = {}      # Roborock-Raumname -> area_id
        self.tracker = RunTracker(entity_id, can_mop, min_seconds)
        self.listeners: list[Callable[[], None]] = []

    @property
    def can_mop(self) -> bool:
        return self.tracker.can_mop

    def notify(self) -> None:
        for listener in list(self.listeners):
            listener()


class VacuumModule(HomeToolsModule):
    """Saugaufträge, Erfolgserkennung und Reinigungsverlauf pro Raum."""

    key = "vacuum"
    name = "Saugroboter & Raumreinigung"
    title = "Saugen"
    platforms = (Platform.SENSOR, Platform.BINARY_SENSOR, Platform.SWITCH, Platform.TIME, Platform.NUMBER)
    default_options = {
        "robots": [],
        "no_mop": [],
        "room_map": {},
        "companions": {},
        "min_minutes": 2.0,
        "due_days": 3.0,
        "keep_days": 90.0,
        "count_days": 30.0,
        "away_entity": "input_boolean.tools_nothome",
        "away_delay": 20.0,
    }

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        super().__init__(hass, entry)
        self.robots: dict[str, Robot] = {}
        self.areas: list[str] = []
        self.records: dict[str, list[CleanRecord]] = {}
        self.selected: dict[str, bool] = {}
        self.repeat_twice = False
        self._save_lock = asyncio.Lock()
        self._rooms_cache: dict[str, dict[str, str]] = {}  # Roboter -> {Raum-ID: Raumname}, letzter bekannter Stand
        self._active: dict[str, dict[str, Any]] = {}
        self.schedules: dict[str, dict[str, Any]] = {}
        self.schedule_mop = False
        self.away_delay = 20.0
        self._flag_listeners: list[Callable[[], None]] = []
        self.queue: dict[str, list[list[str]]] = {}
        self._repeat_listeners: list[Callable[[], None]] = []
        self._store: Store = Store(hass, STORE_VERSION, f"{DOMAIN}.{self.uid_base}.vacuum")
        self._adders: dict[Platform, AddEntitiesCallback] = {}
        self._added: set[Platform] = set()
        self._area_listeners: dict[str, list[Callable[[], None]]] = {}

    # ---- Konfigurationsmenü ----------------------------------------------

    @classmethod
    def options_schema(cls, options: dict[str, Any]) -> dict[Any, Any]:
        def current(key: str) -> Any:
            return options.get(cls.opt_key(key), cls.default_options[key])

        def number(minimum: float, maximum: float, step: float, unit: str) -> NumberSelector:
            return NumberSelector(NumberSelectorConfig(min=minimum, max=maximum, step=step,
                                                       unit_of_measurement=unit, mode=NumberSelectorMode.BOX))

        vacuums = EntitySelector(EntitySelectorConfig(domain="vacuum", multiple=True))
        return {
            vol.Optional(cls.opt_key("robots"), default=current("robots")): vacuums,
            vol.Optional(cls.opt_key("no_mop"), default=current("no_mop")): vacuums,
            vol.Required(cls.opt_key("min_minutes"), default=current("min_minutes")): number(0.5, 30, 0.5, "min"),
            vol.Required(cls.opt_key("due_days"), default=current("due_days")): number(1, 60, 1, "d"),
            vol.Required(cls.opt_key("count_days"), default=current("count_days")): number(1, 365, 1, "d"),
            vol.Required(cls.opt_key("keep_days"), default=current("keep_days")): number(7, 730, 1, "d"),
            vol.Required(cls.opt_key("away_delay"), default=current("away_delay")): number(0, 240, 1, "min"),
            # Abwesenheit: Räume mit „Abwesend“ werden x Minuten nach Einschalten dieser Entität gesaugt
            vol.Optional(cls.opt_key("away_entity"), default=current("away_entity")): EntitySelector(EntitySelectorConfig()),
        }

    @classmethod
    def process_options(cls, user_input: dict[str, Any]) -> dict[str, Any]:
        for key in ("robots", "no_mop"):
            user_input.setdefault(cls.opt_key(key), [])
        return user_input

    @classmethod
    async def async_detail_fields(
        cls, hass: HomeAssistant, options: dict[str, Any]
    ) -> tuple[dict[Any, Any], dict[str, Any]]:
        """Schritt "Raumzuordnung": pro Roboter und Roborock-Raum eine Auswahl.

        Automatisch / Nicht saugen / ein Bereich. Wählt man für zwei Räume
        denselben Bereich (Abstellraum -> Küche), werden sie gemeinsam gereinigt
        und gelten als ein Raum.
        """
        robots = list(options.get(cls.opt_key("robots")) or [])
        overrides = options.get(cls.opt_key("room_map")) or {}
        if not isinstance(overrides, dict):
            overrides = {}
        areas = sorted(
            ((a.id, a.name) for a in ar.async_get(hass).async_list_areas()), key=lambda x: x[1].lower()
        )
        area_names = dict(areas)
        fields: dict[Any, Any] = {}
        keymap: dict[str, tuple[str, str]] = {}
        labels = {eid: _robot_label(hass, eid, area_names) for eid in robots}
        for eid, label in labels.items():
            # Gleiche Namen (z. B. beide "Staubsauger") eindeutig machen
            if list(labels.values()).count(label) > 1:
                labels[eid] = f"{label} ({eid.split('.', 1)[1]})"
        for entity_id in robots:
            rooms = await async_get_rooms(hass, entity_id)
            if not rooms:
                continue
            robot_name = labels[entity_id]
            flat = _robot_overrides(overrides, entity_id)
            for seg_id, room_name in sorted(rooms.items(), key=lambda x: x[1].lower()):
                auto = match_area(room_name, area_names)
                current = flat.get(seg_id, flat.get(room_name))
                if current is None:
                    default = ROOM_AUTO
                elif current.strip().lower() in IGNORE_VALUES:
                    default = ROOM_IGNORE
                elif current in area_names:
                    default = current
                else:
                    default = ROOM_AUTO
                auto_label = f"Automatisch ({area_names[auto]})" if auto else "Automatisch (kein Bereich gefunden)"
                choices = [
                    SelectOptionDict(value=ROOM_AUTO, label=auto_label),
                    SelectOptionDict(value=ROOM_IGNORE, label="Nicht saugen"),
                    *(SelectOptionDict(value=aid, label=name) for aid, name in areas),
                ]
                key = f"{robot_name} · {room_name}"
                if key in keymap:  # zwei Räume gleichen Namens auf einer Karte
                    key = f"{key} ({seg_id})"
                keymap[key] = (entity_id, seg_id)
                fields[vol.Required(key, default=default)] = SelectSelector(
                    SelectSelectorConfig(options=choices, mode=SelectSelectorMode.DROPDOWN)
                )
        return fields, {"keymap": keymap}

    @classmethod
    def process_detail(
        cls, options: dict[str, Any], user_input: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        """Auswahl als ``{roboter: {raum_id: area_id | "-"}}`` speichern."""
        room_map: dict[str, Any] = {}
        for key, (entity_id, seg_id) in context.get("keymap", {}).items():
            value = user_input.get(key, ROOM_AUTO)
            if value != ROOM_AUTO:
                room_map.setdefault(entity_id, {})[seg_id] = value
        options = dict(options)
        options[cls.opt_key("room_map")] = room_map
        # Gemeinsam gereinigte Räume laufen jetzt über die Raumzuordnung
        options[cls.opt_key("companions")] = {}
        return options

    # ---- Lebenszyklus -----------------------------------------------------

    async def async_setup(self) -> None:
        stored = await self._store.async_load() or {}
        self.records = {
            area: [CleanRecord.from_dict(r) for r in recs]
            for area, recs in stored.get("records", {}).items()
        }
        self.selected = dict(stored.get("selected", {}))
        self.repeat_twice = bool(stored.get("repeat_twice", False))
        self._rooms_cache = dict(stored.get("rooms", {}))
        self._active = dict(stored.get("active", {}))  # Roboter -> {job, started}: laufender Auftrag, übersteht Neustarts
        self.schedule_mop = bool(stored.get("schedule_mop", False))
        # Verzögerung bei Abwesenheit: im Dashboard einstellbar (number.saugen_abwesend_verzoegerung), sonst Optionswert
        # Wurde der Wert im Optionsmenü geändert, gilt er; sonst der zuletzt (z. B. im Dashboard) eingestellte
        opt = float(self.option("away_delay"))
        self.away_delay = opt if stored.get("away_delay_opt") != opt else float(stored.get("away_delay", opt))
        self._away_delay_opt = opt
        self.schedules = dict(stored.get("schedules", {}))  # Bereich -> {on, t1, t2}: Daueraufträge
        self.queue = {k: [list(j) for j in v] for k, v in (stored.get("queue") or {}).items()}  # Roboter -> wartende Aufträge
        self._register_services()
        self.async_on_unload(async_at_started(self.hass, self._async_build))

    async def async_unload(self) -> None:
        await self._async_persist()
        for service in (SERVICE_START, SERVICE_MARK, SERVICE_SCHEDULE):
            if self.hass.services.has_service(DOMAIN, service):
                self.hass.services.async_remove(DOMAIN, service)
        await super().async_unload()

    async def async_setup_platform(self, platform: Platform, async_add_entities: AddEntitiesCallback) -> None:
        self._adders[platform] = async_add_entities
        if self.ready.is_set():
            self._add_entities(platform)

    # ---- Aufbau -----------------------------------------------------------

    async def _async_build(self, hass: HomeAssistant) -> None:
        robots = list(self.option("robots") or [])
        no_mop = set(self.option("no_mop") or [])
        min_seconds = float(self.option("min_minutes")) * 60
        overrides: dict[str, Any] = dict(self.option("room_map") or {})
        area_names = {a.id: a.name for a in ar.async_get(hass).async_list_areas()}

        for entity_id in robots:
            robot = Robot(entity_id, entity_id not in no_mop, min_seconds)
            self._find_related(robot)
            await self._load_segments(robot, area_names, overrides)
            self.robots[entity_id] = robot

        areas: set[str] = set()
        for robot in self.robots.values():
            areas.update(robot.segments)
        for main, extra in self.companions.items():
            if main in areas:
                areas.update(a for a in extra if a in area_names)
        self.areas = sorted(areas, key=lambda a: area_names.get(a, a))

        for robot in self.robots.values():
            self._start_tracking(robot)
        self.async_on_unload(async_track_time_interval(hass, self._tick, timedelta(minutes=30)))
        # Abwesenheit: x Minuten nach dem Einschalten Räume mit „Abwesend“ saugen
        self._away_timer: Callable[[], None] | None = None
        away = self.option("away_entity")
        if away:
            self.async_on_unload(async_track_state_change_event(hass, [away], self._away_changed))
            self.async_on_unload(self._cancel_away)
        # Daueraufträge: jede Minute prüfen
        self.async_on_unload(async_track_time_change(hass, self._minute, second=0))
        # Fortschritt laufender Aufträge regelmäßig neu berechnen
        self.async_on_unload(async_track_time_interval(hass, self._tick_running, timedelta(seconds=30)))

        missing = [r.entity_id for r in self.robots.values() if not r.segments]
        if missing:
            self._schedule_room_retry(missing, 1)

        self.ready.set()
        for platform in list(self._adders):
            self._add_entities(platform)
        _LOGGER.debug("Saug-Modul: Roboter %s, Räume %s", list(self.robots), self.areas)

    @property
    def companions(self) -> dict[str, list[str]]:
        raw = self.option("companions") or {}
        return {str(k): [str(x) for x in (v if isinstance(v, list) else [v])] for k, v in raw.items()}

    @callback
    def _find_related(self, robot: Robot) -> None:
        """Raum-, Modus- und Fehler-Entität am selben Gerät finden."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        reg = ent_reg.async_get(robot.entity_id)
        if reg is None or reg.device_id is None:
            return
        device = dev_reg.async_get(reg.device_id)
        robot.area_id = reg.area_id or (device.area_id if device else None)
        for e in er.async_entries_for_device(ent_reg, reg.device_id):
            key = (e.translation_key or "").lower()
            eid = e.entity_id
            if e.domain == "sensor" and (key in ("current_room", "room") or eid.endswith(("_aktuellerraum", "_current_room"))):
                robot.room_sensor = eid
            elif e.domain == "sensor" and "dock" not in eid and (key in ("vacuum_error", "error") or eid.endswith(("_fehler", "_vacuum_error"))):
                robot.error_sensor = eid
            elif e.domain == "select":
                state = self.hass.states.get(eid)
                options = [str(o).lower() for o in (state.attributes.get("options", []) if state else [])]
                if "vac_and_mop" in options or key in ("selected_cleaning_mode", "cleaning_mode", "mop_mode_type"):
                    robot.mode_select = robot.mode_select or eid

    async def _load_segments(self, robot: Robot, area_names: dict[str, str], overrides: dict[str, Any]) -> None:
        """Roborock-Räume abrufen und Bereichen zuordnen.

        Mehrere Roborock-Räume dürfen auf denselben Bereich zeigen (z. B.
        Abstellraum -> Küche): Sie werden dann immer gemeinsam gereinigt.
        """
        flat = _robot_overrides(overrides, robot.entity_id)
        rooms = await async_get_rooms(self.hass, robot.entity_id)
        if rooms:
            if self._rooms_cache.get(robot.entity_id) != rooms:
                self._rooms_cache[robot.entity_id] = rooms
                self._save()
        else:
            # Roboter/Integration gerade nicht erreichbar: letzten bekannten Stand nehmen,
            # damit die Raum-Entitäten nicht verschwinden
            rooms = self._rooms_cache.get(robot.entity_id, {})
            _LOGGER.warning("Räume von %s nicht abrufbar – nutze gespeicherten Stand (%d Räume)", robot.entity_id, len(rooms))
        for seg_id, room_name in rooms.items():
            key = next((k for k in (seg_id, room_name) if k in flat), None)
            if key is not None and flat[key].strip().lower() in IGNORE_VALUES:
                _LOGGER.debug("Roborock-Raum '%s' (%s) von %s per Zuordnung ignoriert", room_name, seg_id, robot.entity_id)
                continue
            area_id = flat.get(seg_id) if flat.get(seg_id) in area_names else match_area(room_name, area_names, flat)
            if area_id is None:
                _LOGGER.info("Roborock-Raum '%s' (%s) von %s keinem Bereich zugeordnet", room_name, seg_id, robot.entity_id)
                continue
            robot.room_names[room_name] = area_id
            try:
                robot.segments.setdefault(area_id, []).append(int(seg_id))
            except ValueError:
                continue
        robot.room_names.update({k: v for k, v in flat.items() if v in area_names and not k.isdigit()})

    @callback
    def _start_tracking(self, robot: Robot) -> None:
        tr = robot.tracker
        now = dt_util.utcnow().timestamp()
        if robot.room_sensor and (s := self.hass.states.get(robot.room_sensor)):
            tr.room_changed(self._area_for_room(robot, s.state), now)
        if robot.mode_select and (s := self.hass.states.get(robot.mode_select)):
            tr.mode_changed(s.state, now)
        if s := self.hass.states.get(robot.entity_id):
            saved = self._active.get(robot.entity_id)
            if saved and s.state in ("cleaning", "paused", "returning", "error", "segment_cleaning", "zoned_cleaning"):
                tr.pending_job = set(saved.get("job") or [])
            tr.state_changed(s.state, now)
            if saved and tr.run is not None and saved.get("started"):
                tr.run.started = float(saved["started"])
            elif saved and tr.run is None:
                self._active.pop(robot.entity_id, None)

        entities = [e for e in (robot.entity_id, robot.room_sensor, robot.mode_select, robot.error_sensor) if e]

        @callback
        def _changed(event: Event) -> None:
            new = event.data.get("new_state")
            if new is None:
                return
            ts = new.last_changed.timestamp()
            eid = event.data["entity_id"]
            if eid == robot.room_sensor:
                tr.room_changed(self._area_for_room(robot, new.state), ts)
            elif eid == robot.mode_select:
                tr.mode_changed(new.state, ts)
            elif eid == robot.error_sensor:
                tr.error_changed(new.state not in ("none", "ok", "unknown", "unavailable", ""))
            elif eid == robot.entity_id:
                if (result := tr.state_changed(new.state, ts)) is not None:
                    self._active.pop(robot.entity_id, None)
                    self._store_result(result)
                if self.queue.get(robot.entity_id):
                    self.hass.async_create_task(self._async_process_queue())
                elif tr.run is not None and not self._active.get(robot.entity_id, {}).get("started"):
                    self._active[robot.entity_id] = {"job": sorted(tr.run.job), "started": tr.run.started}
                    self._save()
            robot.notify()

        self.async_on_unload(async_track_state_change_event(self.hass, entities, _changed))

    def _area_for_room(self, robot: Robot, name: str | None) -> str | None:
        if not name or name in ("unknown", "unavailable"):
            return None
        if name in robot.room_names:
            return robot.room_names[name]
        areas = {a.id: a.name for a in ar.async_get(self.hass).async_list_areas()}
        return match_area(name, areas, {})

    # ---- Ergebnisse -------------------------------------------------------

    @callback
    def _store_result(self, result: RunResult) -> None:
        now = dt_util.utcnow().timestamp()
        keep = int(self.option("keep_days"))
        for rec in result.records:
            self.records[rec.area] = prune(self.records.get(rec.area, []) + [rec], keep, now)
            self._notify_area(rec.area)
        _LOGGER.debug("Lauf %s beendet: %s, Räume %s, fehlend %s", result.robot, result.status,
                      [r.area for r in result.records], result.missing)
        self._save()

    @callback
    def _save(self) -> None:
        """Sofort speichern; vorher mit der Datei zusammenführen.

        So gehen keine Reinigungen verloren, falls eine ältere Instanz des Moduls
        (z. B. nach einem Neuladen) noch einmal schreibt.
        """
        self.hass.async_create_task(self._async_persist())

    async def _async_persist(self) -> None:
        async with self._save_lock:
            stored = await self._store.async_load() or {}
            known = {(a, round(r.start), r.robot) for a, recs in self.records.items() for r in recs}
            now = dt_util.utcnow().timestamp()
            keep = int(self.option("keep_days"))
            for area, recs in (stored.get("records") or {}).items():
                for d in recs:
                    rec = CleanRecord.from_dict(d)
                    if (area, round(rec.start), rec.robot) not in known:
                        self.records.setdefault(area, []).append(rec)
            self.records = {a: prune(sorted(r, key=lambda x: x.start), keep, now) for a, r in self.records.items()}
            await self._store.async_save(
                {"records": {a: [r.as_dict() for r in recs] for a, recs in self.records.items()},
                 "selected": self.selected, "repeat_twice": self.repeat_twice,
                 "rooms": {**(stored.get("rooms") or {}), **self._rooms_cache},
                 "active": self._active, "schedules": self.schedules, "queue": self.queue,
                 "schedule_mop": self.schedule_mop, "away_delay": self.away_delay,
                 "away_delay_opt": getattr(self, "_away_delay_opt", None)}
            )

    @callback
    def _schedule_room_retry(self, robots: list[str], attempt: int) -> None:
        """Räume später erneut abrufen; sobald sie da sind, Modul neu laden (max. 15 Versuche, jede Minute)."""
        if attempt > 15:
            _LOGGER.warning("Räume von %s weiterhin nicht abrufbar", robots)
            return

        async def _retry(_now: datetime) -> None:
            if any([await async_get_rooms(self.hass, r) for r in robots]):
                _LOGGER.info("Räume von %s jetzt verfügbar – lade Saug-Modul neu", robots)
                self.hass.config_entries.async_schedule_reload(self.entry.entry_id)
            else:
                self._schedule_room_retry(robots, attempt + 1)

        self.async_on_unload(async_call_later(self.hass, 60, _retry))

    # ---- Daueraufträge ---------------------------------------------------

    def schedule(self, area: str) -> dict[str, Any]:
        c = self.schedules.setdefault(area, {"on1": False, "on2": False, "t1": None, "t2": None, "away": False})
        c.setdefault("away", False)
        if "on" in c:  # alte Form (ein Schalter für beide Zeiten)
            on = bool(c.pop("on"))
            c.setdefault("on1", on)
            c.setdefault("on2", on)
        return c

    @callback
    def set_schedule(self, area: str, key: str, value: Any) -> None:
        self.schedule(area)[key] = value
        # Uhrzeit gesetzt = aktiv, Uhrzeit entfernt = aus
        if key in ("t1", "t2"):
            self.schedule(area)["on" + key[1]] = bool(value)
        self._notify_area(area)
        self._save()

    @callback
    def set_away_delay(self, minutes: float) -> None:
        self.away_delay = float(minutes)
        for listener in list(self._flag_listeners):
            listener()
        self._save()

    @callback
    def set_schedule_mop(self, value: bool) -> None:
        self.schedule_mop = value
        for listener in list(self._flag_listeners):
            listener()
        self._save()

    def flag_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._flag_listeners.append(listener)
        return lambda: self._flag_listeners.remove(listener)

    @callback
    def _cancel_away(self) -> None:
        if self._away_timer:
            self._away_timer()
            self._away_timer = None

    @callback
    def _away_changed(self, event: Event) -> None:
        new, old = event.data.get("new_state"), event.data.get("old_state")
        if new is None:
            return
        if new.state == "on" and (old is None or old.state != "on"):
            self._cancel_away()
            delay = float(self.away_delay) * 60
            _LOGGER.info("Abwesend – Saugauftrag in %.0f min", delay / 60)
            self._away_timer = async_call_later(self.hass, delay, self._away_due)
        elif new.state != "on":
            self._cancel_away()

    async def _away_due(self, _now: datetime) -> None:
        self._away_timer = None
        st = self.hass.states.get(self.option("away_entity"))
        if st is None or st.state != "on":
            return
        areas = sorted(a for a in list(self.schedules) if a in self.areas and self.schedule(a).get("away"))
        if not areas:
            return
        _LOGGER.info("Abwesenheits-Auftrag: %s", areas)
        for robot, job in self._split_jobs(areas).items():
            self.queue.setdefault(robot, []).append(sorted(job))
        self._save()
        await self._async_process_queue()

    async def _minute(self, _now: datetime) -> None:
        now = dt_util.now()
        hm = f"{now.hour:02d}:{now.minute:02d}"
        due = sorted(a for a in list(self.schedules) if a in self.areas
                     and any(self.schedule(a).get(f"on{n}") and self.schedule(a).get(f"t{n}") == hm for n in (1, 2)))
        if due:
            _LOGGER.info("Dauerauftrag %s: %s", hm, due)
            for robot, job in self._split_jobs(due).items():
                self.queue.setdefault(robot, []).append(sorted(job))
            self._save()
        await self._async_process_queue()

    def _robot_free(self, robot: Robot) -> bool:
        st = self.hass.states.get(robot.entity_id)
        busy = st is None or st.state in ("cleaning", "paused", "returning", "error", "unavailable")
        return not busy and robot.tracker.run is None and not robot.tracker.pending_job

    async def _async_process_queue(self) -> None:
        """Wartende Aufträge starten, sobald ihr Roboter frei ist."""
        changed = False
        for entity_id, waiting in self.queue.items():
            robot = self.robots.get(entity_id)
            if not waiting or robot is None or not self._robot_free(robot):
                continue
            job = set(waiting.pop(0))
            changed = True
            _LOGGER.info("Starte wartenden Auftrag für %s: %s", entity_id, sorted(job))
            # Daueraufträge: Schalter "Daueraufträge wischen" bestimmt den Modus (nur wischfähige Roboter)
            await self._async_start_jobs({entity_id: job}, clean_mode="vac_and_mop" if self.schedule_mop else "vacuum")
            robot.notify()
        if changed:
            self._save()

    @callback
    def _tick_running(self, _now: datetime) -> None:
        for robot in self.robots.values():
            if robot.tracker.run is not None:
                robot.notify()

    @callback
    def _tick(self, _now: datetime) -> None:
        """Regelmäßig neu bewerten (z. B. "fällig" ändert sich mit der Zeit)."""
        for area in self.areas:
            self._notify_area(area)

    def area_listener(self, area: str, listener: Callable[[], None]) -> Callable[[], None]:
        self._area_listeners.setdefault(area, []).append(listener)
        return lambda: self._area_listeners[area].remove(listener)

    @callback
    def _notify_area(self, area: str) -> None:
        for listener in list(self._area_listeners.get(area, [])):
            listener()

    def robot_for_area(self, area: str) -> Robot | None:
        for robot in self.robots.values():
            if area in robot.segments:
                return robot
        for main, extra in self.companions.items():
            if area in extra:
                return self.robot_for_area(main)
        return None

    @callback
    def set_selected(self, area: str, value: bool) -> None:
        self.selected[area] = value
        self._notify_area(area)
        self._save()

    @callback
    def set_repeat_twice(self, value: bool) -> None:
        self.repeat_twice = value
        for listener in list(self._repeat_listeners):
            listener()
        self._save()

    def repeat_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._repeat_listeners.append(listener)
        return lambda: self._repeat_listeners.remove(listener)

    # ---- Aktionen ---------------------------------------------------------

    def _register_services(self) -> None:
        start_schema = vol.Schema({
            vol.Optional("areas"): vol.All(cv.ensure_list, [cv.string]),
            vol.Optional("repeat"): vol.All(vol.Coerce(int), vol.Range(min=1, max=3)),
            vol.Optional("fan_speed"): cv.string,
            vol.Optional("clean_mode"): cv.string,
        })
        mark_schema = vol.Schema({
            vol.Required("areas"): vol.All(cv.ensure_list, [cv.string]),
            vol.Optional("kind", default=KIND_VACUUM): vol.In([KIND_VACUUM, KIND_MOP, KIND_BOTH]),
        })
        self.hass.services.async_register(DOMAIN, SERVICE_START, self._svc_start, schema=start_schema,
                                          supports_response=SupportsResponse.OPTIONAL)
        self.hass.services.async_register(DOMAIN, SERVICE_MARK, self._svc_mark, schema=mark_schema)
        schedule_schema = vol.Schema({
            vol.Required("areas"): vol.All(cv.ensure_list, [cv.string]),
            vol.Optional("enabled"): cv.boolean,
            vol.Optional("enabled1"): cv.boolean,
            vol.Optional("enabled2"): cv.boolean,
            vol.Optional("away"): cv.boolean,
            vol.Optional("time1"): vol.Any(None, "", cv.string),
            vol.Optional("time2"): vol.Any(None, "", cv.string),
        })
        self.hass.services.async_register(DOMAIN, SERVICE_SCHEDULE, self._svc_schedule, schema=schedule_schema)

    async def _svc_start(self, call: ServiceCall) -> dict[str, Any]:
        areas = self._resolve_areas(call.data["areas"]) if call.data.get("areas") else [a for a, on in self.selected.items() if on]
        if not areas:
            raise HomeAssistantError("Keine Räume ausgewählt")
        jobs = self._split_jobs(areas)
        started = await self._async_start_jobs(jobs, call.data.get("repeat"), call.data.get("fan_speed"), call.data.get("clean_mode"))
        for area in areas:
            if self.selected.get(area):
                self.set_selected(area, False)
        return {"started": started}

    def _split_jobs(self, areas: list[str]) -> dict[str, set[str]]:
        """Räume auf die zuständigen Roboter verteilen."""
        jobs: dict[str, set[str]] = {}
        for area in areas:
            robot = self.robot_for_area(area)
            if robot is None:
                _LOGGER.warning("Für Raum %s ist kein Roboter zugeordnet", area)
                continue
            jobs.setdefault(robot.entity_id, set()).add(area)
            jobs[robot.entity_id].update(x for x in self.companions.get(area, []))
        return jobs

    async def _async_start_jobs(self, jobs: dict[str, set[str]], repeat: Any = None, fan_speed: str | None = None,
                                clean_mode: str | None = None) -> dict[str, Any]:
        started = {}
        for entity_id, job in jobs.items():
            robot = self.robots[entity_id]
            segs = sorted({s for a in job for s in robot.segments.get(a, [])})
            if not segs:
                continue
            if robot.mode_select and clean_mode and robot.can_mop:
                await self.hass.services.async_call("select", "select_option",
                    {ATTR_ENTITY_ID: robot.mode_select, "option": clean_mode}, blocking=True)
            if fan_speed:
                await self.hass.services.async_call("vacuum", "set_fan_speed",
                    {ATTR_ENTITY_ID: entity_id, "fan_speed": fan_speed}, blocking=True)
            robot.tracker.set_job(job)
            self._active[entity_id] = {"job": sorted(job), "started": None}
            # Ohne Angabe gilt der Schalter "Doppelt saugen"
            reps = int(repeat or (2 if self.repeat_twice else 1))
            # Einfache Form (Liste der Raum-IDs) funktioniert bei allen Roborock-Modellen;
            # Wiederholungen brauchen die erweiterte Form.
            params: list[Any] = segs if reps == 1 else [{"segments": segs, "repeat": reps}]
            await self.hass.services.async_call("vacuum", "send_command",
                {ATTR_ENTITY_ID: entity_id, "command": "app_segment_clean", "params": params}, blocking=True)
            started[entity_id] = {"areas": sorted(job), "segments": segs}
            robot.notify()
        return started

    def _resolve_areas(self, values: list[str]) -> list[str]:
        """Bereichs-IDs oder -Namen (beliebige Schreibweise) in area_ids umwandeln."""
        reg = ar.async_get(self.hass)
        out, unknown = [], []
        for v in values:
            area = reg.async_get_area(v) or reg.async_get_area_by_name(v)
            if area is None:
                area = next((a for a in reg.async_list_areas() if a.name.lower() == str(v).lower()), None)
            (out.append(area.id) if area else unknown.append(v))
        if unknown:
            raise HomeAssistantError(f"Unbekannte Bereiche: {', '.join(unknown)}")
        return out

    async def _svc_schedule(self, call: ServiceCall) -> None:
        """Dauerauftrag setzen: enabled, time1/time2 als "HH:MM" (leer = Zeit entfernen)."""
        def norm(v: Any) -> str | None:
            if not v:
                return None
            h, m = (int(x) for x in str(v).split(":")[:2])
            return f"{h:02d}:{m:02d}"
        for area in self._resolve_areas(call.data["areas"]):
            if "enabled" in call.data:
                self.set_schedule(area, "on1", bool(call.data["enabled"]))
                self.set_schedule(area, "on2", bool(call.data["enabled"]))
            if "away" in call.data:
                self.set_schedule(area, "away", bool(call.data["away"]))
            for n in (1, 2):
                if f"enabled{n}" in call.data:
                    self.set_schedule(area, f"on{n}", bool(call.data[f"enabled{n}"]))
            for key, field_ in (("t1", "time1"), ("t2", "time2")):
                if field_ in call.data:
                    self.set_schedule(area, key, norm(call.data[field_]))

    async def _svc_mark(self, call: ServiceCall) -> None:
        now = dt_util.utcnow().timestamp()
        for area in self._resolve_areas(call.data["areas"]):
            rec = CleanRecord(area, now, 0, call.data["kind"], "manuell", True)
            self.records[area] = prune(self.records.get(area, []) + [rec], int(self.option("keep_days")), now)
            self._notify_area(area)
        self._save()

    # ---- Entitäten --------------------------------------------------------

    @callback
    def _add_entities(self, platform: Platform) -> None:
        if platform in self._added or platform not in self._adders:
            return
        self._added.add(platform)
        add = self._adders[platform]
        if platform is Platform.SENSOR:
            from .sensor import AreaCountSensor, AreaLastSensor, RobotJobSensor  # noqa: PLC0415
            ents: list[Any] = []
            for area in self.areas:
                ents += [AreaLastSensor(self, area, KIND_VACUUM), AreaLastSensor(self, area, KIND_MOP), AreaCountSensor(self, area)]
            ents += [RobotJobSensor(self, robot) for robot in self.robots.values()]
            add(ents)
        elif platform is Platform.BINARY_SENSOR:
            from .binary_sensor import AreaDueSensor  # noqa: PLC0415
            add([AreaDueSensor(self, area) for area in self.areas])
        elif platform is Platform.SWITCH:
            from .switch import AreaJobSwitch, AwaySwitch, RepeatSwitch, ScheduleMopSwitch, ScheduleSwitch  # noqa: PLC0415
            add([AreaJobSwitch(self, area) for area in self.areas] + [ScheduleSwitch(self, area) for area in self.areas]
                + [ScheduleSwitch(self, area, n) for area in self.areas for n in (1, 2)]
                + [AwaySwitch(self, area) for area in self.areas]
                + [RepeatSwitch(self), ScheduleMopSwitch(self)])
        elif platform is Platform.NUMBER:
            from .number import AwayDelayNumber  # noqa: PLC0415
            add([AwayDelayNumber(self)])
        elif platform is Platform.TIME:
            from .time import ScheduleTime  # noqa: PLC0415
            add([ScheduleTime(self, area, n) for area in self.areas for n in (1, 2)])
