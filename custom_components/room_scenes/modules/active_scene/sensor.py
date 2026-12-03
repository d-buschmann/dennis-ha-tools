"""Sensor "Aktive Szene" je Raum-Gerät."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity

from ...core.devices import area_device_info

if TYPE_CHECKING:
    from . import ActiveSceneModule, AreaTracker


class ActiveSceneSensor(SensorEntity):
    """Name der aktiven Szene eines Bereichs."""

    _attr_has_entity_name = True
    _attr_translation_key = "active_scene"
    _attr_should_poll = False

    def __init__(self, module: ActiveSceneModule, tracker: AreaTracker) -> None:
        self._module = module
        self._tracker = tracker
        self._attr_unique_id = module.unique_id(tracker.area_id)
        self._attr_device_info = area_device_info(module.hass, module.entry, tracker.area_id)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> str | None:
        if self._tracker.active:
            return self._tracker.active.name
        return self._module.no_scene_state

    @property
    def icon(self) -> str:
        return "mdi:palette" if self._tracker.active else "mdi:palette-outline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        active = self._tracker.active
        last = self._tracker.last_activated.get(active.entity_id) if active else None
        return {
            "scene_entity_id": active.entity_id if active else None,
            "last_activated": last.isoformat() if last else None,
            "matching_scenes": [s.name for s in self._tracker.matching],
            "available_scenes": [s.name for s in self._tracker.scenes],
            "area_id": self._tracker.area_id,
        }
