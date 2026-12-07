"""Gemeinsame Basis der Raum-Entitäten des Saug-Moduls."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.entity import Entity

from ...core.devices import area_name, area_slug, module_device_info

if TYPE_CHECKING:
    from . import VacuumModule

DEVICE_NAME = "Saugen"


class AreaEntity(Entity):
    """Entität eines Raums, hängt am Gerät "Saugen" des Bereichs."""

    # Eigener Name statt "<Gerät> <Entität>": sonst hieße jede "Saugen Saugauftrag"
    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, module: VacuumModule, area: str, suffix: str, name: str, domain: str) -> None:
        self._module = module
        self._area = area
        self._attr_name = f"{area_name(module.hass, area)} {name}"
        self._attr_unique_id = module.unique_id(f"{area}_{suffix}")
        self.entity_id = f"{domain}.{area_slug(module.hass, area)}_{suffix}"
        self._attr_device_info = module_device_info(module.hass, module.entry, area, module.key, DEVICE_NAME)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._module.area_listener(self._area, self.async_write_ha_state))

    @property
    def records(self):
        return self._module.records.get(self._area, [])
