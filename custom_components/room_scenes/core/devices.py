"""Gemeinsames Raum-Gerät.

Alle Module hängen ihre Entitäten an dasselbe Gerät pro Bereich, damit ein
Raum in Home Assistant als ein Gerät mit mehreren Entitäten erscheint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from ..const import DOMAIN, MANUFACTURER

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


def area_device_info(hass: HomeAssistant, entry: ConfigEntry, area_id: str) -> DeviceInfo:
    """DeviceInfo für das Raum-Gerät eines Bereichs."""
    area = ar.async_get(hass).async_get_area(area_id)
    area_name = area.name if area else area_id
    return DeviceInfo(
        identifiers={(DOMAIN, f"{entry.entry_id}_area_{area_id}")},
        name=area_name,
        suggested_area=area_name,
        manufacturer=MANUFACTURER,
        model="Raum",
        entry_type=DeviceEntryType.SERVICE,
    )
