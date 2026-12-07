"""Geräte pro Raum und Modul.

Jedes Modul legt pro Bereich ein eigenes Gerät (Dienst) an, das dem Bereich
zugeordnet ist – z. B. "Aktive Szene" im Bereich Wohnzimmer. Weitere Module
erscheinen so als eigene Dienste im selben Raum.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.util import slugify

from ..const import CONF_UID_BASE, DOMAIN, MANUFACTURER

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


def area_name(hass: HomeAssistant, area_id: str) -> str:
    """Anzeigename eines Bereichs (Fallback: area_id)."""
    area = ar.async_get(hass).async_get_area(area_id)
    return area.name if area else area_id


def area_slug(hass: HomeAssistant, area_id: str) -> str:
    """Bereichsname als Teil einer entity_id, z. B. "Büro" -> "buro"."""
    return slugify(area_name(hass, area_id)) or slugify(area_id)


def uid_base(entry: ConfigEntry) -> str:
    """Basis für unique_ids/Geräte-IDs; bleibt bei der Aufteilung in Einträge gleich."""
    return entry.data.get(CONF_UID_BASE) or entry.entry_id


def module_device_info(
    hass: HomeAssistant, entry: ConfigEntry, area_id: str, module_key: str, name: str
) -> DeviceInfo:
    """DeviceInfo für das Gerät eines Moduls in einem Bereich."""
    return DeviceInfo(
        identifiers={(DOMAIN, f"{uid_base(entry)}_{module_key}_{area_id}")},
        name=name,
        suggested_area=area_name(hass, area_id),
        manufacturer=MANUFACTURER,
        model=name,
        entry_type=DeviceEntryType.SERVICE,
    )
