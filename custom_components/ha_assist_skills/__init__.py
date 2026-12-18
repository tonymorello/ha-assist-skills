"""Assist Skills: procedural knowledge for Home Assistant assistants.

The integration is added once. Skill sets are added as subentries on that entry,
and each set is registered as its own LLM API, which is what puts "Skills:
Kitchen" in an assistant's LLM API settings as a checkbox. What is enabled is
decided there, not here: this integration holds no per-agent assignment.

A set's prompt contribution is its index — skill names and descriptions only.
Bodies are read on demand, through the set's reader tool, and are rendered with
Jinja at that moment. So a skill can carry live state and still cost nothing
until an assistant decides it applies.

Skills name capabilities, they never bundle them: a procedure refers to scripts,
entities, or `homeassistant__search_actions`, and Home Assistant executes them.
This integration runs nothing, which is why nothing here depends on shell access.

Adding, removing, or renaming a set changes the API list, so the entry's update
listener re-syncs it. Editing a skill inside a set needs nothing: the API reads
its subentry live when a prompt is built.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN
from .llm_api import SetRegistry

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the integration (config entries only)."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Offer one LLM API per skill set, and keep the offer in step with the entry."""
    registry = SetRegistry(hass, entry)
    registry.sync()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = registry

    async def on_entry_change(hass: HomeAssistant, entry: ConfigEntry) -> None:
        # Fires for subentry adds, removals, renames, and skill edits alike;
        # only the first three change what is offered, and sync() does nothing
        # when they have not.
        registry.sync()

    entry.async_on_unload(entry.add_update_listener(on_entry_change))
    entry.async_on_unload(registry.unregister_all)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload: the entry's unload hooks unregister the APIs it offered."""
    registries: dict[str, Any] = hass.data.get(DOMAIN, {})
    registries.pop(entry.entry_id, None)
    return True
