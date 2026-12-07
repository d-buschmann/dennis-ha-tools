"""Basisklasse für Module der Integration.

Ein Modul ist eine abgeschlossene Funktion (z. B. "aktive Szene pro Raum").
Der Kern lädt alle aktivierten Module, leitet die Plattformen weiter, die sie
brauchen, und baut aus ihren Optionsfeldern das Konfigurationsmenü.

Ein neues Modul:
1. Unterordner in ``modules/`` anlegen und eine Klasse von ``HomeToolsModule``
   ableiten.
2. Klasse in ``modules/__init__.py`` in ``MODULES`` eintragen.
3. Optionsfelder in ``options_schema`` liefern und in den Übersetzungen
   beschriften.
"""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, ClassVar

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry


class HomeToolsModule(ABC):
    """Basisklasse aller Module."""

    #: Eindeutiger Schlüssel, zugleich Präfix für Optionen und unique_ids.
    key: ClassVar[str]
    #: Anzeigename im Konfigurationsmenü.
    name: ClassVar[str]
    #: Titel des eigenen Eintrags unter Geräte & Dienste.
    title: ClassVar[str] = ""
    #: Plattformen, für die das Modul Entitäten liefert.
    platforms: ClassVar[tuple[Platform, ...]] = ()
    #: Standardwerte der Moduloptionen (ohne Präfix).
    default_options: ClassVar[dict[str, Any]] = {}

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        #: Wird gesetzt, sobald das Modul seine Entitäten kennt.
        self.ready = asyncio.Event()
        self._unsubs: list[Callable[[], None]] = []

    # ---- Optionen ---------------------------------------------------------

    @classmethod
    def opt_key(cls, key: str) -> str:
        """Optionsschlüssel mit Modulpräfix, z. B. ``active_scene_tolerance``."""
        return f"{cls.key}_{key}"

    def option(self, key: str) -> Any:
        """Aktuellen Optionswert lesen (fällt auf den Standard zurück)."""
        return self.entry.options.get(self.opt_key(key), self.default_options[key])

    @classmethod
    def options_schema(cls, options: dict[str, Any]) -> dict[Any, Any]:
        """Felder für das Optionsmenü (voluptuous-Marker -> Selector)."""
        return {}

    @classmethod
    def process_options(cls, user_input: dict[str, Any]) -> dict[str, Any]:
        """Eingaben aus dem Optionsmenü vor dem Speichern nachbearbeiten."""
        return user_input

    @classmethod
    async def async_detail_fields(
        cls, hass: HomeAssistant, options: dict[str, Any]
    ) -> tuple[dict[Any, Any], dict[str, Any]]:
        """Felder für den zweiten Schritt des Optionsmenüs.

        Für Einstellungen, die von den Eingaben im ersten Schritt abhängen
        (z. B. Räume der gewählten Saugroboter). Liefert ``(felder, kontext)``;
        der Kontext geht unverändert an ``process_detail`` zurück.
        """
        return {}, {}

    @classmethod
    def process_detail(
        cls, options: dict[str, Any], user_input: dict[str, Any], context: dict[str, Any]
    ) -> dict[str, Any]:
        """Eingaben aus dem zweiten Schritt in die Optionen übernehmen."""
        return options

    def unique_id(self, suffix: str) -> str:
        """Stabile unique_id für Entitäten dieses Moduls."""
        return f"{self.uid_base}_{self.key}_{suffix}"

    @property
    def uid_base(self) -> str:
        from .devices import uid_base  # noqa: PLC0415

        return uid_base(self.entry)

    # ---- Lebenszyklus -----------------------------------------------------

    @abstractmethod
    async def async_setup(self) -> None:
        """Modul starten (Listener registrieren, Daten laden)."""

    async def async_setup_platform(
        self, platform: Platform, async_add_entities: AddEntitiesCallback
    ) -> None:
        """Entitäten für eine Plattform hinzufügen."""

    async def async_unload(self) -> None:
        """Modul beenden; Standard: alle registrierten Listener lösen."""
        while self._unsubs:
            self._unsubs.pop()()

    @callback
    def async_on_unload(self, unsub: Callable[[], None]) -> None:
        """Abmeldefunktion merken, die beim Entladen aufgerufen wird."""
        self._unsubs.append(unsub)
