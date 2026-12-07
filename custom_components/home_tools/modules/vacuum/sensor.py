"""Sensoren des Saug-Moduls."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from ...const import DOMAIN, MANUFACTURER
from ...core.devices import module_device_info
from .entity_base import DEVICE_NAME, AreaEntity
from .tracker import KIND_BOTH, KIND_MOP, KIND_VACUUM, day_map, day_runs, expected_durations, last_time

if TYPE_CHECKING:
    from . import Robot, VacuumModule


class AreaLastSensor(AreaEntity, SensorEntity):
    """Zeitpunkt der letzten erfolgreichen Reinigung (gesaugt bzw. gewischt)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, module: VacuumModule, area: str, kind: str) -> None:
        mop = kind == KIND_MOP
        super().__init__(module, area, "zuletztgewischt" if mop else "zuletztgesaugt",
                         "Zuletzt gewischt" if mop else "Zuletzt gesaugt", "sensor")
        self._kinds = {KIND_MOP, KIND_BOTH} if mop else {KIND_VACUUM, KIND_BOTH}
        self._attr_icon = "mdi:water-check-outline" if mop else "mdi:robot-vacuum"

    @property
    def native_value(self):
        return last_time(self.records, self._kinds)


class AreaCountSensor(AreaEntity, SensorEntity):
    """Anzahl Reinigungstage im Zeitraum; Attribute für Heatmap/Verlauf."""

    _attr_icon = "mdi:calendar-check"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "Tage"

    def __init__(self, module: VacuumModule, area: str) -> None:
        super().__init__(module, area, "reinigungen", "Reinigungen", "sensor")

    @property
    def _days(self) -> dict[str, str]:
        return day_map(self.records, int(self._module.option("count_days")), dt_util.now())

    @property
    def native_value(self) -> int:
        return len(self._days)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        recent = sorted(self.records, key=lambda r: r.start, reverse=True)[:20]
        robot = self._module.robot_for_area(self._area)
        return {
            "area_id": self._area,
            "robot": robot.entity_id if robot else None,
            "days": self._days,  # {"2026-12-06": "v"|"m"|"b"}
            # einzelne Reinigungen pro Tag: {"2026-12-06": ["v", "m"]}
            "runs": day_runs(self.records, int(self._module.option("count_days")), dt_util.now()),
            "history": [
                {"time": dt_util.as_local(dt_util.utc_from_timestamp(r.start)).isoformat(),
                 "kind": r.kind, "minutes": round(r.seconds / 60, 1), "robot": r.robot, "success": r.success}
                for r in recent
            ],
        }


class RobotJobSensor(SensorEntity):
    """Status des aktuellen bzw. letzten Auftrags eines Roboters."""

    _attr_has_entity_name = False
    _attr_should_poll = False
    _attr_icon = "mdi:clipboard-list-outline"

    def __init__(self, module: VacuumModule, robot: Robot) -> None:
        self._module = module
        self._robot = robot
        obj = robot.entity_id.split(".", 1)[1]
        self.entity_id = f"sensor.{obj}_auftrag"
        self._attr_unique_id = module.unique_id(f"robot_{slugify(robot.entity_id)}")
        state = module.hass.states.get(robot.entity_id)
        self._attr_name = f"{state.name if state else obj} Auftrag"
        # Am Gerät "Saugen" des Raums, in dem der Roboter steht – so gibt es pro
        # Raum genau zwei Dienste: "Szenen" und "Saugen".
        if robot.area_id:
            self._attr_device_info = module_device_info(module.hass, module.entry, robot.area_id, module.key, DEVICE_NAME)
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{module.uid_base}_{module.key}_robot_{robot.entity_id}")},
                name=DEVICE_NAME, manufacturer=MANUFACTURER, model=DEVICE_NAME, entry_type=DeviceEntryType.SERVICE)

    async def async_added_to_hass(self) -> None:
        self._robot.listeners.append(self.async_write_ha_state)
        self.async_on_remove(lambda: self._robot.listeners.remove(self.async_write_ha_state))

    @property
    def native_value(self) -> str:
        return self._robot.tracker.status

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        tr = self._robot.tracker
        last = tr.last_result
        exp = expected_durations(self._module.records, self._robot.entity_id)
        now = dt_util.utcnow().timestamp()
        return {
            "vacuum": self._robot.entity_id,
            "areas": sorted(self._robot.segments),
            "segments": self._robot.segments,
            "can_mop": self._robot.can_mop,
            "room_sensor": self._robot.room_sensor,
            "mode_select": self._robot.mode_select,
            "job": tr.current_job,
            "cleaned_so_far": tr.cleaned_so_far,
            # laufender Lauf: Bereich, in dem der Roboter gerade ist, und Startzeit
            "current_area": tr.area if tr.run is not None else None,
            # gleitender Fortschritt des ganzen Auftrags (fertige Räume + Zeit im aktuellen Raum ggü. früheren Läufen)
            "progress": tr.progress(exp, now),
            "room_progress": tr.room_progress(exp, now),
            "queue": self._module.queue.get(self._robot.entity_id, []),
            "remaining_min": tr.remaining_minutes(exp, now),
            "run_started": dt_util.as_local(dt_util.utc_from_timestamp(tr.run.started)).isoformat() if tr.run is not None else None,
            "last_status": last.status if last else None,
            "last_cleaned": [r.area for r in last.records] if last else [],
            "last_missing": last.missing if last else [],
            "last_end": dt_util.as_local(dt_util.utc_from_timestamp(last.ended)).isoformat() if last else None,
        }
