"""Register aller verfügbaren Module.

Neue Module hier eintragen – Kern, Plattformen und Konfigurationsmenü
greifen automatisch darauf zu.
"""

from __future__ import annotations

from ..core.module import RoomScenesModule
from .active_scene import ActiveSceneModule

MODULES: dict[str, type[RoomScenesModule]] = {
    module.key: module
    for module in (
        ActiveSceneModule,
    )
}
