"""Schalter "Saugauftrag" – Raum für den nächsten Auftrag auswählen."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from ...const import DOMAIN, MANUFACTURER
from ...core.devices import module_device_info

from .entity_base import DEVICE_NAME, AreaEntity

if TYPE_CHECKING:
    from . import VacuumModule


class AreaJobSwitch(AreaEntity, SwitchEntity):
    """Raum ist für den nächsten Saugauftrag ausgewählt."""

    _attr_icon = "mdi:checkbox-marked-circle-outline"

    def __init__(self, module: VacuumModule, area: str) -> None:
        super().__init__(module, area, "saugauftrag", "Saugauftrag", "switch")

    @property
    def is_on(self) -> bool:
        return bool(self._module.selected.get(self._area))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._module.set_selected(self._area, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._module.set_selected(self._area, False)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        robot = self._module.robot_for_area(self._area)
        return {"robot": robot.entity_id if robot else None}


class RepeatSwitch(SwitchEntity):
    """Doppelt saugen: gilt für Aufträge ohne eigene Angabe von ``repeat``."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_icon = "mdi:repeat"
    _attr_name = "Doppelt saugen"

    def __init__(self, module: VacuumModule) -> None:
        self._module = module
        self.entity_id = "switch.saugen_doppelt"
        self._attr_unique_id = module.unique_id("repeat_twice")
        area = next((r.area_id for r in module.robots.values() if r.area_id), None)
        if area:
            self._attr_device_info = module_device_info(module.hass, module.entry, area, module.key, DEVICE_NAME)
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, module.unique_id("main"))}, name=DEVICE_NAME,
                manufacturer=MANUFACTURER, model=DEVICE_NAME, entry_type=DeviceEntryType.SERVICE)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._module.repeat_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self._module.repeat_twice

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._module.set_repeat_twice(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._module.set_repeat_twice(False)


class ScheduleSwitch(AreaEntity, SwitchEntity):
    """Dauerauftrag des Raums: n=None schaltet beide Zeiten, n=1/2 die jeweilige Zeit.

    switch.<raum>_dauerauftrag, switch.<raum>_dauerauftrag_1, switch.<raum>_dauerauftrag_2
    """

    _attr_icon = "mdi:calendar-clock"

    def __init__(self, module: VacuumModule, area: str, n: int | None = None) -> None:
        suffix, name = ("dauerauftrag", "Dauerauftrag") if n is None else (f"dauerauftrag_{n}", f"Dauerauftrag Zeit {n} aktiv")
        super().__init__(module, area, suffix, name, "switch")
        self._slots = (1, 2) if n is None else (n,)

    @property
    def is_on(self) -> bool:
        c = self._module.schedule(self._area)
        return any(c.get(f"on{n}") for n in self._slots)

    async def async_turn_on(self, **kwargs: Any) -> None:
        for n in self._slots:
            self._module.set_schedule(self._area, f"on{n}", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        for n in self._slots:
            self._module.set_schedule(self._area, f"on{n}", False)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self._module.schedule(self._area)
        return {"times": [c[f"t{n}"] for n in self._slots if c.get(f"on{n}") and c.get(f"t{n}")]}


class ScheduleMopSwitch(SwitchEntity):
    """Daueraufträge mit Wischen (gilt für alle Daueraufträge, nur wischfähige Roboter)."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_icon = "mdi:water-outline"
    _attr_name = "Daueraufträge wischen"

    def __init__(self, module: VacuumModule) -> None:
        self._module = module
        self.entity_id = "switch.saugen_dauerauftrag_wischen"
        self._attr_unique_id = module.unique_id("schedule_mop")
        area = next((r.area_id for r in module.robots.values() if r.area_id), None)
        if area:
            self._attr_device_info = module_device_info(module.hass, module.entry, area, module.key, DEVICE_NAME)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._module.flag_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self._module.schedule_mop

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._module.set_schedule_mop(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._module.set_schedule_mop(False)


class AwaySwitch(AreaEntity, SwitchEntity):
    """Raum saugen, wenn niemand zu Hause ist (x Minuten nach Einschalten der Abwesenheits-Entität)."""

    _attr_icon = "mdi:home-export-outline"

    def __init__(self, module: VacuumModule, area: str) -> None:
        super().__init__(module, area, "dauerauftrag_abwesend", "Dauerauftrag bei Abwesenheit", "switch")

    @property
    def is_on(self) -> bool:
        return bool(self._module.schedule(self._area).get("away"))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._module.set_schedule(self._area, "away", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._module.set_schedule(self._area, "away", False)
