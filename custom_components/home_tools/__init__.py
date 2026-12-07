"""Home Tools – modulare Sammlung eigener Home-Assistant-Funktionen."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import CONF_MODULE, CONF_MODULES, CONF_OPTIONS, CONF_UID_BASE, DOMAIN
from .core.devices import uid_base
from .core.module import HomeToolsModule
from .modules import MODULES

_LOGGER = logging.getLogger(__name__)


@dataclass
class HomeToolsData:
    """Laufzeitdaten eines Konfigurationseintrags."""

    modules: dict[str, HomeToolsModule]
    platforms: list[Platform] = field(default_factory=list)


type HomeToolsConfigEntry = ConfigEntry[HomeToolsData]


def enabled_modules(entry: ConfigEntry) -> list[str]:
    """Modul dieses Eintrags (ein Eintrag pro Modul)."""
    key = entry.data.get(CONF_MODULE)
    return [key] if key else list(entry.options.get(CONF_MODULES, list(MODULES)))


def module_options(module_cls: type[HomeToolsModule], options: dict) -> dict:
    """Nur die Optionen eines Moduls (Präfix ``<modul>_``)."""
    prefix = f"{module_cls.key}_"
    return {k: v for k, v in options.items() if k.startswith(prefix)}


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Version 1 (alle Module in einem Eintrag) -> 2 (ein Eintrag pro Modul).

    Der bestehende Eintrag behält das erste Modul, für die übrigen werden
    eigene Einträge angelegt. ``uid_base`` bleibt die alte entry_id, damit
    Entitäten, Geräte und gespeicherte Daten erhalten bleiben.
    """
    if entry.version > 1:
        return True
    keys = [k for k in entry.options.get(CONF_MODULES, list(MODULES)) if k in MODULES] or list(MODULES)[:1]
    first, rest = keys[0], keys[1:]
    hass.config_entries.async_update_entry(
        entry,
        version=2,
        title=MODULES[first].title or MODULES[first].name,
        unique_id=first,
        data={CONF_MODULE: first, CONF_UID_BASE: entry.entry_id},
        options=module_options(MODULES[first], entry.options),
    )
    for key in rest:
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data={
                    CONF_MODULE: key,
                    CONF_UID_BASE: entry.entry_id,
                    CONF_OPTIONS: module_options(MODULES[key], entry.options),
                },
            )
        )
    _LOGGER.info("Home Tools aufgeteilt: %s bleibt, neue Einträge für %s", first, rest)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: HomeToolsConfigEntry) -> bool:
    """Eintrag (= ein Modul) einrichten."""
    _adopt_registry_entries(hass, entry)
    modules: dict[str, HomeToolsModule] = {}
    for key in enabled_modules(entry):
        module_cls = MODULES.get(key)
        if module_cls is None:
            _LOGGER.warning("Unbekanntes Modul '%s' wird übersprungen", key)
            continue
        modules[key] = module_cls(hass, entry)

    platforms = sorted({p for m in modules.values() for p in m.platforms})
    entry.runtime_data = HomeToolsData(modules=modules, platforms=platforms)

    for module in modules.values():
        await module.async_setup()

    await hass.config_entries.async_forward_entry_setups(entry, platforms)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    entry.async_create_background_task(
        hass, _async_cleanup_devices(hass, entry), f"{DOMAIN}_cleanup_devices"
    )
    return True


def _adopt_registry_entries(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Entitäten und Geräte des eigenen Moduls von anderen Home-Tools-Einträgen übernehmen.

    Nach der Aufteilung hängen sie noch am alten Eintrag; so behalten sie
    entity_id, Namen und Einstellungen.
    """
    prefixes = tuple(f"{uid_base(entry)}_{key}_" for key in enabled_modules(entry))
    others = {e.entry_id for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id != entry.entry_id}
    if not others:
        return
    ent_reg = er.async_get(hass)
    for reg in list(ent_reg.entities.values()):
        if reg.platform == DOMAIN and reg.config_entry_id in others and str(reg.unique_id).startswith(prefixes):
            ent_reg.async_update_entity(reg.entity_id, config_entry_id=entry.entry_id)
    dev_reg = dr.async_get(hass)
    for device in list(dev_reg.devices.values()):
        if not any(
            len(ident) >= 2 and ident[0] == DOMAIN and str(ident[1]).startswith(prefixes)
            for ident in device.identifiers
        ):
            continue
        for other in others & set(device.config_entries):
            dev_reg.async_update_device(
                device.id, add_config_entry_id=entry.entry_id, remove_config_entry_id=other
            )


async def async_unload_entry(hass: HomeAssistant, entry: HomeToolsConfigEntry) -> bool:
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


async def _async_cleanup_devices(hass: HomeAssistant, entry: HomeToolsConfigEntry) -> None:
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
