"""Raumszenen – zeigt pro Raum die aktive Szene an (modular erweiterbar)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import CONF_MODULES, DOMAIN
from .core.module import RoomScenesModule
from .modules import MODULES

_LOGGER = logging.getLogger(__name__)


@dataclass
class RoomScenesData:
    """Laufzeitdaten eines Konfigurationseintrags."""

    modules: dict[str, RoomScenesModule]
    platforms: list[Platform] = field(default_factory=list)


type RoomScenesConfigEntry = ConfigEntry[RoomScenesData]


def enabled_modules(entry: ConfigEntry) -> list[str]:
    """Liste der aktivierten Modulschlüssel."""
    return list(entry.options.get(CONF_MODULES, list(MODULES)))


async def async_setup_entry(hass: HomeAssistant, entry: RoomScenesConfigEntry) -> bool:
    """Integration einrichten."""
    modules: dict[str, RoomScenesModule] = {}
    for key in enabled_modules(entry):
        module_cls = MODULES.get(key)
        if module_cls is None:
            _LOGGER.warning("Unbekanntes Modul '%s' wird übersprungen", key)
            continue
        modules[key] = module_cls(hass, entry)

    platforms = sorted({p for m in modules.values() for p in m.platforms})
    entry.runtime_data = RoomScenesData(modules=modules, platforms=platforms)

    for module in modules.values():
        await module.async_setup()

    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    entry.async_create_background_task(
        hass, _async_cleanup_devices(hass, entry), f"{DOMAIN}_cleanup_devices"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: RoomScenesConfigEntry) -> bool:
    """Integration entladen."""
    data = entry.runtime_data
    unloaded = await hass.config_entries.async_unload_platforms(entry, data.platforms)
    if unloaded:
        for module in data.modules.values():
            await module.async_unload()
    return unloaded


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Nach Änderungen im Optionsmenü neu laden."""
    await hass.config_entries.async_reload(entry.entry_id)


async def _async_cleanup_devices(hass: HomeAssistant, entry: RoomScenesConfigEntry) -> None:
    """Raum-Geräte entfernen, an denen keine Entität mehr hängt."""
    modules = entry.runtime_data.modules.values()
    try:
        await asyncio.wait_for(
            asyncio.gather(*(m.ready.wait() for m in modules)), timeout=600
        )
    except TimeoutError:
        return

    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if not er.async_entries_for_device(
            ent_reg, device.id, include_disabled_entities=True
        ):
            _LOGGER.debug("Entferne leeres Raum-Gerät %s", device.name)
            dev_reg.async_update_device(device.id, remove_config_entry_id=entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Manuelles Löschen von Raum-Geräten in der UI erlauben."""
    return True
