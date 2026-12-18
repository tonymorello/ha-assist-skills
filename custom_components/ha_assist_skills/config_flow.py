"""Config flow: one entry, confirm-only, with the bundle directory."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import CONF_BUNDLE_DIR, DOMAIN

DEFAULT_BUNDLE_DIR = "skills"


class AssistSkillsConfigFlow(ConfigFlow, domain=DOMAIN):
    """A single config entry: pick the skills folder, confirm."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, object] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="user",
                data_schema=vol.Schema(
                    {
                        vol.Optional(
                            CONF_BUNDLE_DIR, default=DEFAULT_BUNDLE_DIR
                        ): str,
                    }
                ),
                description_placeholders={
                    "dir_hint": (
                        "Path relative to the Home Assistant config directory. "
                        "Each subdirectory is one capability bundle."
                    )
                },
            )

        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Assist Skills",
            data={CONF_BUNDLE_DIR: str(user_input[CONF_BUNDLE_DIR])},
        )
