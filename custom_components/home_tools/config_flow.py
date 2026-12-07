"""Einrichtung und Optionsmenü.

Das Optionsmenü setzt sich aus der Modulauswahl und den Feldern aller Module
zusammen (``HomeToolsModule.options_schema``). Neue Module bringen ihre
Einstellungen also automatisch mit.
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

from .const import CONF_MODULES, DOMAIN, NAME
from .modules import MODULES


def _modules_selector() -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=k, label=m.name) for k, m in MODULES.items()],
            multiple=True,
            mode=SelectSelectorMode.LIST,
        )
    )


class HomeToolsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Einrichtung über die UI."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            options: dict[str, Any] = {CONF_MODULES: user_input[CONF_MODULES]}
            for module in MODULES.values():
                options.update({module.opt_key(k): v for k, v in module.default_options.items()})
            return self.async_create_entry(title=NAME, data={}, options=options)

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_MODULES, default=list(MODULES)): _modules_selector()}
            ),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HomeToolsOptionsFlow:
        return HomeToolsOptionsFlow()


class HomeToolsOptionsFlow(OptionsFlow):
    """Optionsmenü (Zahnrad bzw. "Konfigurieren" in der Integration).

    Schritt 1: Module und ihre Grundeinstellungen.
    Schritt 2 (nur wenn ein Modul Felder liefert): abhängige Einstellungen,
    z. B. die Raumzuordnung der gewählten Saugroboter.
    """

    def __init__(self) -> None:
        self._options: dict[str, Any] = {}
        self._contexts: dict[str, dict[str, Any]] = {}

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            for module in MODULES.values():
                user_input = module.process_options(user_input)
            # Optionen, die nur im zweiten Schritt gepflegt werden, behalten
            self._options = {**self.config_entry.options, **user_input}
            return await self.async_step_details()

        options = dict(self.config_entry.options)
        fields: dict[Any, Any] = {
            vol.Required(
                CONF_MODULES, default=options.get(CONF_MODULES, list(MODULES))
            ): _modules_selector()
        }
        for module in MODULES.values():
            fields.update(module.options_schema(options))

        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))

    async def async_step_details(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        enabled = self._options.get(CONF_MODULES, list(MODULES))
        if user_input is not None:
            for key, module in MODULES.items():
                if key in self._contexts:
                    self._options = module.process_detail(self._options, user_input, self._contexts[key])
            return self.async_create_entry(data=self._options)

        fields: dict[Any, Any] = {}
        self._contexts = {}
        for key, module in MODULES.items():
            if key not in enabled:
                continue
            mod_fields, context = await module.async_detail_fields(self.hass, self._options)
            if mod_fields:
                fields.update(mod_fields)
                self._contexts[key] = context
        if not fields:
            return self.async_create_entry(data=self._options)
        return self.async_show_form(step_id="details", data_schema=vol.Schema(fields))
