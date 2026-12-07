"""Binary_sensor-Plattform: sammelt die Entitäten aller aktivierten Module ein."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

if TYPE_CHECKING:
    from . import HomeToolsConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeToolsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Entitäten der Module hinzufügen."""
    for module in entry.runtime_data.modules.values():
        if Platform.BINARY_SENSOR in module.platforms:
            await module.async_setup_platform(Platform.BINARY_SENSOR, async_add_entities)
