"""Schalter "Saugauftrag" – Raum für den nächsten Auftrag auswählen."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.switch import SwitchEntity

from .entity_base import AreaEntity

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
        return {"robot": robot.entity_id if robot else None,
                "companions": self._module.companions.get(self._area, [])}
