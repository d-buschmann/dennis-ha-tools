"""Szenen einlesen und Bereichen zuordnen.

Quelle 1: die geladenen Szenen-Entitäten von Home Assistant selbst
(``scene_config.states``). Das deckt scenes.yaml, !include und Packages ab.
Quelle 2 (Fallback, wie bei Stateful Scenes): scenes.yaml direkt lesen.

Szenen anderer Integrationen (z. B. Hue-Szenen) haben keinen Soll-Zustand
und werden übersprungen.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import load_yaml

_LOGGER = logging.getLogger(__name__)

SCENE_DOMAIN = "scene"


@dataclass(slots=True)
class SceneTarget:
    """Soll-Zustand einer Entität in einer Szene."""

    state: str
    attributes: dict[str, Any]


@dataclass(slots=True)
class SceneDefinition:
    """Eine auswertbare Szene."""

    entity_id: str
    name: str
    area_id: str | None
    targets: dict[str, SceneTarget]


def _targets_from_entity(hass: HomeAssistant, entity_id: str) -> dict[str, SceneTarget] | None:
    component = hass.data.get(SCENE_DOMAIN)
    get_entity = getattr(component, "get_entity", None)
    if get_entity is None:
        return None
    entity = get_entity(entity_id)
    states = getattr(getattr(entity, "scene_config", None), "states", None)
    if not states:
        return None
    return {
        eid: SceneTarget(str(state.state), dict(state.attributes))
        for eid, state in states.items()
    }


def _load_scenes_yaml(path: str) -> dict[str, dict[str, Any]]:
    try:
        data = load_yaml(path)
    except (FileNotFoundError, HomeAssistantError) as err:
        _LOGGER.debug("scenes.yaml nicht lesbar: %s", err)
        return {}
    if not isinstance(data, list):
        return {}
    return {str(s["id"]): s for s in data if isinstance(s, dict) and "id" in s}


def _state_str(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    return str(value)


def _targets_from_yaml(
    hass: HomeAssistant, entity_id: str, configs: dict[str, dict[str, Any]]
) -> dict[str, SceneTarget] | None:
    reg_entry = er.async_get(hass).async_get(entity_id)
    if reg_entry is None or reg_entry.platform != "homeassistant":
        return None
    config = configs.get(str(reg_entry.unique_id))
    if not config:
        return None
    targets: dict[str, SceneTarget] = {}
    for eid, value in (config.get("entities") or {}).items():
        if isinstance(value, dict):
            attrs = dict(value)
            state = attrs.pop("state", None)
            if state is None:
                continue
            targets[eid] = SceneTarget(_state_str(state), attrs)
        else:
            targets[eid] = SceneTarget(_state_str(value), {})
    return targets or None


def _area_of(hass: HomeAssistant, entity_id: str) -> str | None:
    reg_entry = er.async_get(hass).async_get(entity_id)
    if reg_entry is None:
        return None
    if reg_entry.area_id:
        return reg_entry.area_id
    if reg_entry.device_id:
        device = dr.async_get(hass).async_get(reg_entry.device_id)
        if device:
            return device.area_id
    return None


def resolve_area(
    hass: HomeAssistant, scene_id: str, targets: dict[str, SceneTarget], fallback: bool
) -> str | None:
    """Bereich der Szene; optional Bereich der Geräte, wenn alle in einem Raum liegen."""
    area = _area_of(hass, scene_id)
    if area or not fallback:
        return area
    areas = {_area_of(hass, eid) for eid in targets}
    if len(areas) == 1 and None not in areas:
        return areas.pop()
    return None


async def async_load_scenes(hass: HomeAssistant, area_fallback: bool) -> list[SceneDefinition]:
    """Alle auswertbaren Szenen inklusive Bereich laden."""
    yaml_configs: dict[str, dict[str, Any]] | None = None
    scenes: list[SceneDefinition] = []

    for scene_id in hass.states.async_entity_ids(SCENE_DOMAIN):
        targets = _targets_from_entity(hass, scene_id)
        if targets is None:
            if yaml_configs is None:
                yaml_configs = await hass.async_add_executor_job(
                    _load_scenes_yaml, hass.config.path("scenes.yaml")
                )
            targets = _targets_from_yaml(hass, scene_id, yaml_configs)
        if not targets:
            _LOGGER.debug("Szene %s hat keinen auswertbaren Soll-Zustand", scene_id)
            continue

        state = hass.states.get(scene_id)
        scenes.append(
            SceneDefinition(
                entity_id=scene_id,
                name=state.name if state else scene_id,
                area_id=resolve_area(hass, scene_id, targets, area_fallback),
                targets=targets,
            )
        )
    return scenes
