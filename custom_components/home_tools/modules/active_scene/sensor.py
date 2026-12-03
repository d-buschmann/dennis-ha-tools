"""Sensor "Aktive Szene" – ein Gerät (Dienst) pro Raum."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorEntity

from ...core.devices import area_slug, module_device_info

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import ActiveSceneModule, AreaTracker

DEVICE_NAME = "Aktive Szene"


def sensor_entity_id(hass: HomeAssistant, area_id: str) -> str:
    """Gewünschte entity_id, z. B. sensor.wohnzimmer_aktiveszene."""
    return f"sensor.{area_slug(hass, area_id)}_aktiveszene"


class ActiveSceneSensor(SensorEntity):
    """Name der aktiven Szene eines Bereichs."""

    _attr_has_entity_name = True
    _attr_name = None  # Entität heißt wie das Gerät: "Aktive Szene"
    _attr_should_poll = False

    def __init__(self, module: ActiveSceneModule, tracker: AreaTracker) -> None:
        self._module = module
        self._tracker = tracker
        self.entity_id = sensor_entity_id(module.hass, tracker.area_id)
        self._attr_unique_id = module.unique_id(tracker.area_id)
        self._attr_device_info = module_device_info(
            module.hass, module.entry, tracker.area_id, module.key, DEVICE_NAME
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._tracker.add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> str | None:
        if self._tracker.all_off and self._module.off_state:
            return self._module.off_state
        if self._tracker.active:
            return self._tracker.active.name
        return self._module.no_scene_state

    @property
    def icon(self) -> str:
        if self._tracker.all_off and self._module.off_state:
            return "mdi:lightbulb-off-outline"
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
            "mismatch": self._tracker.mismatch,
            "all_lights_off": self._tracker.all_off,
            "lights": self._tracker.lights,
            "area_id": self._tracker.area_id,
        }
