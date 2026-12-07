"""Register aller verfügbaren Module.

Neue Module hier eintragen – Kern, Plattformen und Konfigurationsmenü
greifen automatisch darauf zu.
"""

from __future__ import annotations

from ..core.module import HomeToolsModule
from .active_scene import ActiveSceneModule
from .vacuum import VacuumModule

MODULES: dict[str, type[HomeToolsModule]] = {
    module.key: module
    for module in (
        ActiveSceneModule,
        VacuumModule,
    )
}
