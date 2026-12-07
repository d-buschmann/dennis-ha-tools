"""Uhrzeiten der Daueraufträge (zwei je Raum)."""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from homeassistant.components.time import TimeEntity

from .entity_base import AreaEntity

if TYPE_CHECKING:
    from . import VacuumModule


class ScheduleTime(AreaEntity, TimeEntity):
    """Uhrzeit 1 oder 2 des Dauerauftrags eines Raums."""

    _attr_icon = "mdi:clock-outline"

    def __init__(self, module: VacuumModule, area: str, n: int) -> None:
        super().__init__(module, area, f"dauerauftrag_{n}", f"Dauerauftrag Zeit {n}", "time")
        self._key = f"t{n}"

    @property
    def native_value(self) -> time | None:
        v = self._module.schedule(self._area).get(self._key)
        if not v:
            return None
        h, m = (int(x) for x in str(v).split(":")[:2])
        return time(h, m)

    async def async_set_value(self, value: time) -> None:
        self._module.set_schedule(self._area, self._key, f"{value.hour:02d}:{value.minute:02d}")
