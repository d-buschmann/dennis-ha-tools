"""Einstellbare Zahlen des Saug-Moduls."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfTime

from ...core.devices import module_device_info
from .entity_base import DEVICE_NAME

if TYPE_CHECKING:
    from . import VacuumModule


class AwayDelayNumber(NumberEntity):
    """Minuten nach Beginn der Abwesenheit, bis die Räume mit „Abwesend“ gesaugt werden."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_icon = "mdi:timer-sand"
    _attr_name = "Abwesend: Verzögerung"
    _attr_native_min_value = 0
    _attr_native_max_value = 240
    _attr_native_step = 5
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_mode = NumberMode.BOX

    def __init__(self, module: VacuumModule) -> None:
        self._module = module
        self.entity_id = "number.saugen_abwesend_verzoegerung"
        self._attr_unique_id = module.unique_id("away_delay")
        area = next((r.area_id for r in module.robots.values() if r.area_id), None)
        if area:
            self._attr_device_info = module_device_info(module.hass, module.entry, area, module.key, DEVICE_NAME)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._module.flag_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> float:
        return self._module.away_delay

    async def async_set_native_value(self, value: float) -> None:
        self._module.set_away_delay(value)
