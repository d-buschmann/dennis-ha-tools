"""Vergleich Soll-Zustand (Szene) gegen Ist-Zustand (Entität).

Bewusst ohne Home-Assistant-Imports, damit die Logik einfach testbar ist.
Vorbild ist Stateful Scenes: Zustand vergleichen, dann je Domain die
relevanten Attribute mit einer Toleranz.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

UNAVAILABLE_STATES = {"unavailable", "unknown"}
NO_EFFECT = {"none", "off", ""}
COLOR_MODES = {"hs", "xy", "rgb", "rgbw", "rgbww"}


@dataclass(frozen=True, slots=True)
class MatchOptions:
    """Einstellungen für den Vergleich."""

    tolerance: float = 2.0  # Prozent des jeweiligen Wertebereichs
    ignore_attributes: bool = False
    ignore_unavailable: bool = False


def _num(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _norm(value: Any) -> str:
    if value is True:
        return "on"
    if value is False:
        return "off"
    return str(value).strip().lower()


def _eq(target: Any, current: Any, _tol: float) -> bool:
    return _norm(target) == _norm(current)


def _numeric(scale: float) -> Callable[[Any, Any, float], bool]:
    """Vergleich mit Toleranz in Prozent eines festen Bereichs."""

    def compare(target: Any, current: Any, tol: float) -> bool:
        t, c = _num(target), _num(current)
        if t is None or c is None:
            return _eq(target, current, tol)
        return abs(t - c) <= max(scale * tol / 100, 1e-9)

    return compare


def _relative(target: Any, current: Any, tol: float) -> bool:
    """Vergleich mit Toleranz in Prozent des Sollwerts (z. B. Kelvin)."""
    t, c = _num(target), _num(current)
    if t is None or c is None:
        return _eq(target, current, tol)
    return abs(t - c) <= max(abs(t) * tol / 100, 1e-9)


def _hs(target: Any, current: Any, tol: float) -> bool:
    """Farbton (kreisförmig) und Sättigung vergleichen."""
    try:
        th, ts = float(target[0]), float(target[1])
        ch, cs = float(current[0]), float(current[1])
    except (TypeError, ValueError, IndexError):
        return False
    if abs(ts - cs) > 100 * tol / 100:
        return False
    if ts < 5 and cs < 5:  # fast weiß: Farbton bedeutungslos
        return True
    diff = abs(th - ch) % 360
    return min(diff, 360 - diff) <= 360 * tol / 100


# Domain -> (Attribut, Vergleich). Nur Attribute, die in der Szene stehen,
# werden geprüft.
ATTRIBUTE_RULES: dict[str, tuple[tuple[str, Callable[[Any, Any, float], bool]], ...]] = {
    "cover": (
        ("current_position", _numeric(100)),
        ("current_tilt_position", _numeric(100)),
    ),
    "valve": (("current_position", _numeric(100)),),
    "fan": (
        ("percentage", _numeric(100)),
        ("oscillating", _eq),
        ("direction", _eq),
        ("preset_mode", _eq),
    ),
    "media_player": (
        ("volume_level", _numeric(1)),
        ("is_volume_muted", _eq),
        ("source", _eq),
        ("sound_mode", _eq),
    ),
    "climate": (
        ("temperature", _numeric(50)),
        ("target_temp_high", _numeric(50)),
        ("target_temp_low", _numeric(50)),
        ("preset_mode", _eq),
        ("fan_mode", _eq),
        ("swing_mode", _eq),
    ),
    "water_heater": (("temperature", _numeric(50)),),
    "humidifier": (("humidity", _numeric(100)), ("mode", _eq)),
}


def _both(target: Mapping[str, Any], current: Mapping[str, Any], attr: str) -> bool:
    return target.get(attr) is not None and current.get(attr) is not None


def _light_mismatch(
    target: Mapping[str, Any], current: Mapping[str, Any], tol: float
) -> str | None:
    def diff(attr: str) -> str:
        return f"{attr}: Szene {target.get(attr)}, ist {current.get(attr)}"

    if _both(target, current, "brightness") and not _numeric(255)(
        target["brightness"], current["brightness"], tol
    ):
        return diff("brightness")

    t_mode = target.get("color_mode")
    c_mode = current.get("color_mode")

    if t_mode == "color_temp":
        if c_mode and c_mode != "color_temp":
            return diff("color_mode")
        if _both(target, current, "color_temp_kelvin"):
            if not _relative(target["color_temp_kelvin"], current["color_temp_kelvin"], tol):
                return diff("color_temp_kelvin")
        elif _both(target, current, "color_temp"):
            if not _relative(target["color_temp"], current["color_temp"], tol):
                return diff("color_temp")
    elif t_mode in COLOR_MODES or t_mode is None:
        if _both(target, current, "hs_color"):
            if not _hs(target["hs_color"], current["hs_color"], tol):
                return diff("hs_color")
        elif t_mode is None and _both(target, current, "color_temp_kelvin"):
            if not _relative(target["color_temp_kelvin"], current["color_temp_kelvin"], tol):
                return diff("color_temp_kelvin")

    effect = target.get("effect")
    if effect is not None and _norm(effect) not in NO_EFFECT:
        if _norm(effect) != _norm(current.get("effect")):
            return diff("effect")
    return None


def entity_mismatch(
    domain: str,
    target_state: Any,
    target_attrs: Mapping[str, Any],
    current_state: str | None,
    current_attrs: Mapping[str, Any],
    opts: MatchOptions,
) -> str | None:
    """None, wenn die Entität passt – sonst der Grund als kurzer Text."""
    if current_state is None or current_state in UNAVAILABLE_STATES:
        return None if opts.ignore_unavailable else f"Zustand: {current_state or 'fehlt'}"

    t_state = _norm(target_state)
    t_num, c_num = _num(target_state), _num(current_state)
    if t_num is not None and c_num is not None:
        if not _relative(t_num, c_num, opts.tolerance):
            return f"Zustand: Szene {target_state}, ist {current_state}"
    elif t_state != _norm(current_state):
        return f"Zustand: Szene {target_state}, ist {current_state}"

    if opts.ignore_attributes or t_state == "off":
        return None

    if domain == "light":
        return _light_mismatch(target_attrs, current_attrs, opts.tolerance)

    for attr, compare in ATTRIBUTE_RULES.get(domain, ()):
        if _both(target_attrs, current_attrs, attr) and not compare(
            target_attrs[attr], current_attrs[attr], opts.tolerance
        ):
            return f"{attr}: Szene {target_attrs[attr]}, ist {current_attrs[attr]}"
    return None


def entity_matches(
    domain: str,
    target_state: Any,
    target_attrs: Mapping[str, Any],
    current_state: str | None,
    current_attrs: Mapping[str, Any],
    opts: MatchOptions,
) -> bool:
    """True, wenn die Entität dem Soll-Zustand der Szene entspricht."""
    return (
        entity_mismatch(domain, target_state, target_attrs, current_state, current_attrs, opts)
        is None
    )
