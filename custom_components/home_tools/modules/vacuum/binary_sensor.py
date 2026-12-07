"""Binärsensor "Reinigung fällig"."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.util import dt as dt_util

from .entity_base import AreaEntity
from .tracker import KIND_BOTH, KIND_MOP, KIND_VACUUM, last_time

if TYPE_CHECKING:
    from . import VacuumModule


class AreaDueSensor(AreaEntity, BinarySensorEntity):
    """An, wenn der Raum länger als das Intervall nicht gereinigt wurde."""

    _attr_icon = "mdi:broom"

    def __init__(self, module: VacuumModule, area: str) -> None:
        super().__init__(module, area, "reinigungfaellig", "Reinigung fällig", "binary_sensor")

    @property
    def is_on(self) -> bool:
        last = last_time(self.records, {KIND_VACUUM, KIND_MOP, KIND_BOTH})
        if last is None:
            return True
        return (dt_util.utcnow() - last).total_seconds() > float(self._module.option("due_days")) * 86400

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        last = last_time(self.records, {KIND_VACUUM, KIND_MOP, KIND_BOTH})
        return {"days_since": None if last is None else (dt_util.utcnow() - last).days,
                "interval_days": float(self._module.option("due_days"))}
