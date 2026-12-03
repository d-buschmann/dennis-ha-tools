"""Einrichtung und Optionsmenü.

Das Optionsmenü setzt sich aus der Modulauswahl und den Feldern aller Module
zusammen (``RoomScenesModule.options_schema``). Neue Module bringen ihre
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


class RoomScenesConfigFlow(ConfigFlow, domain=DOMAIN):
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
    def async_get_options_flow(config_entry: ConfigEntry) -> RoomScenesOptionsFlow:
        return RoomScenesOptionsFlow()


class RoomScenesOptionsFlow(OptionsFlow):
    """Optionsmenü (Zahnrad bzw. "Konfigurieren" in der Integration)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            for module in MODULES.values():
                user_input = module.process_options(user_input)
            return self.async_create_entry(data=user_input)

        options = dict(self.config_entry.options)
        fields: dict[Any, Any] = {
            vol.Required(
                CONF_MODULES, default=options.get(CONF_MODULES, list(MODULES))
            ): _modules_selector()
        }
        for module in MODULES.values():
            fields.update(module.options_schema(options))

        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))
