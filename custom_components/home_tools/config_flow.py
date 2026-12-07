"""Einrichtung und Optionsmenü.

Jedes Modul ist ein eigener Eintrag unter Geräte & Dienste → Home Tools
(z. B. "Szenen", "Saugen"). Weitere Module kommen über "Eintrag hinzufügen".
Das Optionsmenü zeigt nur die Felder des jeweiligen Moduls
(``HomeToolsModule.options_schema``) und – falls das Modul welche liefert –
einen zweiten Schritt mit abhängigen Einstellungen (``async_detail_fields``).
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import CONF_MODULE, CONF_OPTIONS, CONF_UID_BASE, DOMAIN
from .core.module import HomeToolsModule
from .modules import MODULES


def _title(module: type[HomeToolsModule]) -> str:
    return module.title or module.name


class HomeToolsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Einrichtung über die UI: ein Eintrag pro Modul."""

    VERSION = 2

    def _free_modules(self) -> list[str]:
        used = {e.data.get(CONF_MODULE) for e in self._async_current_entries(include_ignore=False)}
        return [k for k in MODULES if k not in used]

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        free = self._free_modules()
        if not free:
            return self.async_abort(reason="all_configured")

        if user_input is not None:
            key = user_input[CONF_MODULE]
            await self.async_set_unique_id(key)
            self._abort_if_unique_id_configured()
            module = MODULES[key]
            options = {module.opt_key(k): v for k, v in module.default_options.items()}
            return self.async_create_entry(title=_title(module), data={CONF_MODULE: key}, options=options)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MODULE, default=free[0]): SelectSelector(
                        SelectSelectorConfig(
                            options=[SelectOptionDict(value=k, label=_title(MODULES[k])) for k in free],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Aus der Migration: Modul aus dem alten Sammel-Eintrag übernehmen."""
        key = import_data[CONF_MODULE]
        await self.async_set_unique_id(key)
        self._abort_if_unique_id_configured()
        module = MODULES[key]
        options = {module.opt_key(k): v for k, v in module.default_options.items()}
        options.update(import_data.get(CONF_OPTIONS) or {})
        return self.async_create_entry(
            title=_title(module),
            data={CONF_MODULE: key, CONF_UID_BASE: import_data.get(CONF_UID_BASE)},
            options=options,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HomeToolsOptionsFlow:
        return HomeToolsOptionsFlow()


class HomeToolsOptionsFlow(OptionsFlow):
    """Optionsmenü eines Moduls (Zahnrad am Eintrag).

    Schritt 1: Grundeinstellungen des Moduls.
    Schritt 2 (nur wenn das Modul Felder liefert): abhängige Einstellungen,
    z. B. die Raumzuordnung der gewählten Saugroboter.
    """

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}
        self._context: dict[str, Any] = {}

    @property
    def _module(self) -> type[HomeToolsModule] | None:
        return MODULES.get(self.config_entry.data.get(CONF_MODULE, ""))

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        module = self._module
        if module is None:
            return self.async_abort(reason="unknown_module")
        if user_input is not None:
            user_input = module.process_options(user_input)
            # Optionen, die nur im zweiten Schritt gepflegt werden, behalten
            self._options = {**self.config_entry.options, **user_input}
            return await self.async_step_details()

        fields = module.options_schema(dict(self.config_entry.options))
        if not fields:
            self._options = dict(self.config_entry.options)
            return await self.async_step_details()
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))

    async def async_step_details(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        module = self._module
        assert module is not None
        if user_input is not None:
            self._options = module.process_detail(self._options, user_input, self._context)
            return self.async_create_entry(data=self._options)

        fields, self._context = await module.async_detail_fields(self.hass, self._options)
        if not fields:
            return self.async_create_entry(data=self._options)
        return self.async_show_form(step_id="details", data_schema=vol.Schema(fields))
