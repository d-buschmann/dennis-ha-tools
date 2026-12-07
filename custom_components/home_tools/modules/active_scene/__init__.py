"""Modul "Aktive Szene pro Raum".

Pro Bereich mit mindestens einer Szene entsteht ein Raum-Gerät mit dem Sensor
"Aktive Szene". Ablauf (angelehnt an Stateful Scenes):

* Ändert sich eine Entität, die in einer Szene vorkommt, wird der Raum nach
  der Entprellzeit neu bewertet.
* Wird eine Szene aktiviert (der Zustand einer scene.*-Entität ist der
  Zeitpunkt der letzten Aktivierung), gilt sie für die Einschwingzeit als
  aktiv – so flackert der Sensor nicht, während Lichter noch überblenden.
* Passen mehrere Szenen, gewinnt die zuletzt aktivierte; bei Gleichstand die
  mit den meisten Entitäten.
* Ändern sich Szenen, Bereiche oder Zuordnungen, lädt sich die Integration
  automatisch neu.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol

from homeassistant.const import Platform
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_added_domain,
    async_track_state_change_event,
    async_track_state_removed_domain,
)
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from ...core.module import HomeToolsModule
from .matcher import UNAVAILABLE_STATES, MatchOptions, entity_mismatch
from .scene_store import SCENE_DOMAIN, SceneDefinition, SceneTarget, async_load_scenes

_LOGGER = logging.getLogger(__name__)

RELOAD_DELAY = 2.0

LIGHTS_OFF = "off"
LIGHTS_ON = "on"
LIGHTS_NONE = "none"


class AreaTracker:
    """Hält die aktive Szene eines Bereichs."""

    def __init__(
        self,
        module: ActiveSceneModule,
        area_id: str,
        scenes: list[SceneDefinition],
        lights: list[str],
    ) -> None:
        self.module = module
        self.hass = module.hass
        self.area_id = area_id
        self.scenes = scenes
        self.lights = lights
        self.all_off = False
        self.active: SceneDefinition | None = None
        self.matching: list[SceneDefinition] = []
        self.last_activated: dict[str, datetime] = {}
        self._listeners: list[Callable[[], None]] = []
        self._cancel_eval: Callable[[], None] | None = None
        self._hold_until: datetime | None = None
        self._hold_scene: SceneDefinition | None = None
        self._learn_until: datetime | None = None
        # Tatsächlicher Zustand nach dem Aktivieren je Szene. Lampen treffen
        # die gespeicherte Farbe oft nicht exakt; der gelernte Zustand gilt
        # dann ebenfalls als "Szene aktiv".
        self.learned: dict[str, dict[str, SceneTarget]] = {}
        self.mismatch: str | None = None

        for scene in scenes:
            state = self.hass.states.get(scene.entity_id)
            if state and (when := dt_util.parse_datetime(state.state)):
                self.last_activated[scene.entity_id] = when

    @callback
    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def schedule_evaluate(self, delay: float) -> None:
        if self._cancel_eval:
            self._cancel_eval()
        self._cancel_eval = async_call_later(self.hass, max(delay, 0), self._evaluate_later)

    @callback
    def _evaluate_later(self, _now: datetime) -> None:
        self._cancel_eval = None
        self.evaluate()

    @callback
    def scene_activated(self, scene: SceneDefinition, when: datetime) -> None:
        """Szene wurde aktiviert: sofort anzeigen, nach Einschwingzeit prüfen."""
        self.last_activated[scene.entity_id] = when
        settle = float(self.module.option("settle_time"))
        self._hold_until = dt_util.utcnow() + timedelta(seconds=settle)
        self._hold_scene = scene
        # Etwas länger lernen als die Einschwingzeit: manche Lampen melden
        # ihren Endzustand erst nach der Überblendung.
        self._learn_until = dt_util.utcnow() + timedelta(seconds=settle + max(settle, 5.0))
        self.learned.pop(scene.entity_id, None)
        self._set(scene, self.matching if scene in self.matching else [scene], False)
        self.schedule_evaluate(settle)

    @callback
    def evaluate(self) -> None:
        now = dt_util.utcnow()
        if self._hold_until and now < self._hold_until:
            self._learn()
            self.schedule_evaluate((self._hold_until - now).total_seconds())
            return
        self._hold_until = None
        if self._hold_scene is not None:
            self._learn()
            if self._learn_until is None or now >= self._learn_until:
                self._hold_scene = None
            else:
                self.schedule_evaluate((self._learn_until - now).total_seconds())

        # Grund merken, warum die zuletzt aktivierte Szene nicht passt.
        last = max(
            self.scenes,
            key=lambda s: self.last_activated[s.entity_id].timestamp()
            if s.entity_id in self.last_activated
            else 0.0,
        )
        self.mismatch = (
            self.module.scene_mismatch(last, self.learned.get(last.entity_id))
            if last.entity_id in self.last_activated
            else None
        )
        if self.mismatch:
            self.mismatch = f"{last.name}: {self.mismatch}"

        matching = [
            s for s in self.scenes if self.module.scene_matches(s, self.learned.get(s.entity_id))
        ]
        lights = self.module.lights_status(self.lights)
        # Lichter vorhanden und alle aus -> "Aus" (vor Szenen).
        # Keine (erreichbaren) Lichter -> passende Szene, sonst ebenfalls "Aus".
        all_off = lights == LIGHTS_OFF or (lights == LIGHTS_NONE and not matching)
        active = None
        if matching and not all_off:
            active = max(
                matching,
                key=lambda s: (
                    self.last_activated[s.entity_id].timestamp()
                    if s.entity_id in self.last_activated
                    else 0.0,
                    len(s.targets),
                ),
            )
        self._set(active, matching, all_off)

    @callback
    def _learn(self) -> None:
        """Ist-Zustand der gerade aktivierten Szene als Referenz speichern."""
        scene = self._hold_scene
        if scene is None:
            return
        snapshot: dict[str, SceneTarget] = {}
        for entity_id in scene.targets:
            state = self.hass.states.get(entity_id)
            if state is None or state.state in UNAVAILABLE_STATES:
                continue
            snapshot[entity_id] = SceneTarget(state.state, dict(state.attributes))
        # Nur lernen, wenn alle Entitäten den Ein/Aus-Zustand der Szene haben –
        # sonst wurde die Szene gar nicht (vollständig) umgesetzt.
        if all(
            entity_id in snapshot
            and snapshot[entity_id].state.lower() == str(target.state).lower()
            for entity_id, target in scene.targets.items()
            if entity_id.split(".", 1)[0] == "light"
        ):
            self.learned[scene.entity_id] = snapshot

    @callback
    def _set(
        self, active: SceneDefinition | None, matching: list[SceneDefinition], all_off: bool
    ) -> None:
        changed = (
            active is not self.active or matching != self.matching or all_off != self.all_off
        )
        self.active, self.matching, self.all_off = active, matching, all_off
        if changed:
            for listener in list(self._listeners):
                listener()

    @callback
    def shutdown(self) -> None:
        if self._cancel_eval:
            self._cancel_eval()
            self._cancel_eval = None


class ActiveSceneModule(HomeToolsModule):
    """Aktive Szene pro Raum als Sensor."""

    key = "active_scene"
    name = "Aktive Szene pro Raum"
    title = "Szenen"
    platforms = (Platform.SENSOR,)
    default_options = {
        "off_state": "Aus",
        "no_scene_state": "Keine",
        "tolerance": 2.0,
        "debounce": 1.0,
        "settle_time": 3.0,
        "ignore_unavailable": False,
        "ignore_attributes": False,
        "area_fallback": True,
    }

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        super().__init__(hass, entry)
        self.trackers: dict[str, AreaTracker] = {}
        self._scenes: dict[str, SceneDefinition] = {}
        self._member_areas: dict[str, set[str]] = defaultdict(set)
        self._add_entities: AddEntitiesCallback | None = None
        self._entities_added = False
        self._cancel_reload: Callable[[], None] | None = None
        self._match_opts = MatchOptions()

    # ---- Konfigurationsmenü ----------------------------------------------

    @classmethod
    def options_schema(cls, options: dict[str, Any]) -> dict[Any, Any]:
        def current(key: str) -> Any:
            return options.get(cls.opt_key(key), cls.default_options[key])

        def number(minimum: float, maximum: float, step: float, unit: str) -> NumberSelector:
            return NumberSelector(
                NumberSelectorConfig(
                    min=minimum,
                    max=maximum,
                    step=step,
                    unit_of_measurement=unit,
                    mode=NumberSelectorMode.BOX,
                )
            )

        return {
            vol.Optional(
                cls.opt_key("off_state"),
                description={"suggested_value": current("off_state")},
            ): TextSelector(),
            vol.Optional(
                cls.opt_key("no_scene_state"),
                description={"suggested_value": current("no_scene_state")},
            ): TextSelector(),
            vol.Required(cls.opt_key("tolerance"), default=current("tolerance")): number(0, 25, 0.5, "%"),
            vol.Required(cls.opt_key("debounce"), default=current("debounce")): number(0, 30, 0.5, "s"),
            vol.Required(cls.opt_key("settle_time"), default=current("settle_time")): number(0, 60, 0.5, "s"),
            vol.Required(
                cls.opt_key("ignore_unavailable"), default=current("ignore_unavailable")
            ): BooleanSelector(),
            vol.Required(
                cls.opt_key("ignore_attributes"), default=current("ignore_attributes")
            ): BooleanSelector(),
            vol.Required(cls.opt_key("area_fallback"), default=current("area_fallback")): BooleanSelector(),
        }

    @classmethod
    def process_options(cls, user_input: dict[str, Any]) -> dict[str, Any]:
        # Leeres Textfeld wird vom Frontend weggelassen -> bewusst "leer" speichern.
        user_input.setdefault(cls.opt_key("no_scene_state"), "")
        user_input.setdefault(cls.opt_key("off_state"), "")
        return user_input

    # ---- Lebenszyklus -----------------------------------------------------

    async def async_setup(self) -> None:
        self._match_opts = MatchOptions(
            tolerance=float(self.option("tolerance")),
            ignore_attributes=bool(self.option("ignore_attributes")),
            ignore_unavailable=bool(self.option("ignore_unavailable")),
        )
        # Szenen stehen erst nach dem HA-Start sicher vollständig bereit.
        self.async_on_unload(async_at_started(self.hass, self._async_build))

    async def async_unload(self) -> None:
        for tracker in self.trackers.values():
            tracker.shutdown()
        if self._cancel_reload:
            self._cancel_reload()
            self._cancel_reload = None
        await super().async_unload()

    async def async_setup_platform(
        self, platform: Platform, async_add_entities: AddEntitiesCallback
    ) -> None:
        if platform is not Platform.SENSOR:
            return
        self._add_entities = async_add_entities
        if self.ready.is_set():
            self._async_add_sensors()

    # ---- Aufbau -----------------------------------------------------------

    async def _async_build(self, hass: HomeAssistant) -> None:
        scenes = await async_load_scenes(hass, bool(self.option("area_fallback")))
        self._scenes = {s.entity_id: s for s in scenes}

        by_area: dict[str, list[SceneDefinition]] = defaultdict(list)
        for scene in scenes:
            if scene.area_id:
                by_area[scene.area_id].append(scene)
            else:
                _LOGGER.debug("Szene %s ist keinem Bereich zugeordnet", scene.entity_id)

        lights = self._lights_by_area(set(by_area)) if self.off_state else {}
        self.trackers = {
            aid: AreaTracker(self, aid, sc, lights.get(aid, [])) for aid, sc in by_area.items()
        }
        for area_id, area_scenes in by_area.items():
            for scene in area_scenes:
                for member in scene.targets:
                    self._member_areas[member].add(area_id)
            for light in lights.get(area_id, []):
                self._member_areas[light].add(area_id)

        for tracker in self.trackers.values():
            tracker.evaluate()

        self._remove_stale_entities()
        self._register_listeners(hass)

        self.ready.set()
        if self._add_entities:
            self._async_add_sensors()

    @callback
    def _lights_by_area(self, area_ids: set[str]) -> dict[str, list[str]]:
        """Alle aktiven Licht-Entitäten je Bereich (eigener oder Geräte-Bereich)."""
        ent_reg = er.async_get(self.hass)
        dev_reg = dr.async_get(self.hass)
        result: dict[str, list[str]] = defaultdict(list)
        for reg_entry in ent_reg.entities.values():
            if reg_entry.domain != "light" or reg_entry.disabled_by is not None:
                continue
            area_id = reg_entry.area_id
            if area_id is None and reg_entry.device_id:
                device = dev_reg.async_get(reg_entry.device_id)
                area_id = device.area_id if device else None
            if area_id in area_ids:
                result[area_id].append(reg_entry.entity_id)
        return result

    def lights_status(self, lights: list[str]) -> str:
        """LIGHTS_OFF, LIGHTS_ON oder LIGHTS_NONE (keine erreichbaren Lichter)."""
        if not self.off_state:
            return LIGHTS_ON  # Funktion abgeschaltet
        known = [
            state.state
            for entity_id in lights
            if (state := self.hass.states.get(entity_id)) is not None
            and state.state not in UNAVAILABLE_STATES
        ]
        if not known:
            return LIGHTS_NONE
        return LIGHTS_OFF if all(value == "off" for value in known) else LIGHTS_ON

    @callback
    def _async_add_sensors(self) -> None:
        if self._entities_added or self._add_entities is None:
            return
        from .sensor import ActiveSceneSensor  # noqa: PLC0415

        self._entities_added = True
        self._add_entities(
            ActiveSceneSensor(self, tracker) for tracker in self.trackers.values()
        )

    @callback
    def _remove_stale_entities(self) -> None:
        ent_reg = er.async_get(self.hass)
        prefix = self.unique_id("")
        valid = {self.unique_id(area_id) for area_id in self.trackers}
        for reg_entry in er.async_entries_for_config_entry(ent_reg, self.entry.entry_id):
            if reg_entry.unique_id.startswith(prefix) and reg_entry.unique_id not in valid:
                ent_reg.async_remove(reg_entry.entity_id)

        # Alte IDs (…_aktive_szene) auf das Schema …_aktiveszene umstellen.
        from .sensor import sensor_entity_id  # noqa: PLC0415

        for area_id in self.trackers:
            current = ent_reg.async_get_entity_id("sensor", self.entry.domain, self.unique_id(area_id))
            wanted = sensor_entity_id(self.hass, area_id)
            if (
                current
                and current != wanted
                and current.endswith("_aktive_szene")
                and ent_reg.async_get(wanted) is None
            ):
                ent_reg.async_update_entity(current, new_entity_id=wanted)

    @callback
    def _register_listeners(self, hass: HomeAssistant) -> None:
        if self._member_areas:
            self.async_on_unload(
                async_track_state_change_event(hass, list(self._member_areas), self._member_changed)
            )
        if self._scenes:
            self.async_on_unload(
                async_track_state_change_event(hass, list(self._scenes), self._scene_changed)
            )
        self.async_on_unload(async_track_state_added_domain(hass, SCENE_DOMAIN, self._structure_changed))
        self.async_on_unload(async_track_state_removed_domain(hass, SCENE_DOMAIN, self._structure_changed))
        self.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._entity_registry_changed))
        self.async_on_unload(hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, self._device_registry_changed))
        self.async_on_unload(hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, self._structure_changed))

    # ---- Auswertung -------------------------------------------------------

    def _targets_mismatch(self, targets: dict[str, SceneTarget]) -> str | None:
        for entity_id, target in targets.items():
            current: State | None = self.hass.states.get(entity_id)
            reason = entity_mismatch(
                entity_id.split(".", 1)[0],
                target.state,
                target.attributes,
                current.state if current else None,
                current.attributes if current else {},
                self._match_opts,
            )
            if reason:
                name = current.name if current else entity_id
                return f"{name} – {reason}"
        return None

    def scene_mismatch(
        self, scene: SceneDefinition, learned: dict[str, SceneTarget] | None = None
    ) -> str | None:
        """None, wenn die Szene passt (gespeichert oder gelernt), sonst der Grund."""
        reason = self._targets_mismatch(scene.targets)
        if reason and learned:
            # Gelernter Zustand: gleiche Entitäten, Ist-Werte nach dem Aktivieren.
            merged = {**scene.targets, **learned}
            if self._targets_mismatch(merged) is None:
                return None
        return reason

    def scene_matches(
        self, scene: SceneDefinition, learned: dict[str, SceneTarget] | None = None
    ) -> bool:
        return self.scene_mismatch(scene, learned) is None

    @property
    def off_state(self) -> str | None:
        return str(self.option("off_state")) or None

    @property
    def no_scene_state(self) -> str | None:
        return str(self.option("no_scene_state")) or None

    # ---- Ereignisse -------------------------------------------------------

    @callback
    def _member_changed(self, event: Event) -> None:
        debounce = float(self.option("debounce"))
        for area_id in self._member_areas.get(event.data["entity_id"], ()):
            if tracker := self.trackers.get(area_id):
                tracker.schedule_evaluate(debounce)

    @callback
    def _scene_changed(self, event: Event) -> None:
        old: State | None = event.data.get("old_state")
        new: State | None = event.data.get("new_state")
        if old is None or new is None or old.state == new.state:
            return
        if new.state in UNAVAILABLE_STATES:
            return
        scene = self._scenes.get(new.entity_id)
        if scene is None or scene.area_id is None:
            return
        when = dt_util.parse_datetime(new.state) or dt_util.utcnow()
        if tracker := self.trackers.get(scene.area_id):
            tracker.scene_activated(scene, when)

    @callback
    def _entity_registry_changed(self, event: Event) -> None:
        data = event.data
        entity_id: str = data.get("entity_id", "")
        is_scene = entity_id.startswith(f"{SCENE_DOMAIN}.")
        is_light = entity_id.startswith("light.")
        if data.get("action") in ("create", "remove"):
            if is_scene or (is_light and self.off_state):
                self._structure_changed(event)
            return
        changes = data.get("changes", {})
        if ("area_id" in changes or "device_id" in changes or "disabled_by" in changes) and (
            is_scene or entity_id in self._member_areas or (is_light and self.off_state)
        ):
            self._structure_changed(event)

    @callback
    def _device_registry_changed(self, event: Event) -> None:
        if event.data.get("action") == "update" and "area_id" in event.data.get("changes", {}):
            self._structure_changed(event)

    @callback
    def _structure_changed(self, _event: Event | None = None) -> None:
        """Szenen/Bereiche geändert: Integration gebündelt neu laden."""
        if self._cancel_reload:
            self._cancel_reload()

        @callback
        def _reload(_now: datetime) -> None:
            self._cancel_reload = None
            _LOGGER.debug("Szenen oder Bereiche geändert – lade neu")
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)

        self._cancel_reload = async_call_later(self.hass, RELOAD_DELAY, _reload)
