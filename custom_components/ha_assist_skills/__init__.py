"""Assist Skills: procedural knowledge for Home Assistant assistants.

The integration is added once. Skill sets and skills are added as subentries on
that entry, and each set is registered as its own LLM API, which is what puts
"Skills: Kitchen" in an assistant's LLM API settings as a checkbox. What is
enabled is decided there, not here: this integration holds no per-agent
assignment.

A set's prompt contribution is its index — skill names and descriptions only.
Bodies are read on demand, through the set's reader tool, and are rendered with
Jinja at that moment. So a skill can carry live state and still cost nothing
until an assistant decides it applies.

Skills name capabilities, they never bundle them: a procedure refers to scripts,
entities, or `homeassistant__search_actions`, and Home Assistant executes them.
This integration runs nothing, which is why nothing here depends on shell access.

Adding or renaming a set changes the API list, so the entry's update listener
re-syncs it. Adding, editing or deleting a skill changes nothing offered: the API
reads the skill rows live when a prompt is built. Two housekeeping steps ride
along with that listener — skill rows whose set was deleted are removed, since
nothing can read them, and skills stored inside a set's data by the earlier
shape of this integration are moved into rows of their own.
"""

from __future__ import annotations

import logging
from types import MappingProxyType
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import model
from .const import CONF_SKILLS, DOMAIN, SUBENTRY_TYPE_SKILL
from .llm_api import SetRegistry

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the integration (config entries only)."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def _migrate_legacy_skills(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Move skills stored inside a set's data into rows of their own.

    Done before the registry syncs, so no set is ever offered with an empty
    index while its skills are sitting in the old field. A set whose stored list
    holds anything invalid keeps that list as it is: a human decides what a
    broken skill should become, not a migration.
    """
    to_create, to_clean = model.plan_migration(entry)

    for item in to_create:
        try:
            hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    subentry_type=SUBENTRY_TYPE_SKILL,
                    title=item["title"],
                    data=MappingProxyType(item["data"]),
                    unique_id=None,
                ),
            )
        except (ValueError, HomeAssistantError) as err:
            _LOGGER.error(
                "Assist Skills could not create the skill '%s' as a row: %s",
                item["title"],
                err,
            )

    for subentry_id in to_clean:
        subentry = entry.subentries.get(subentry_id)
        if subentry is None:
            continue
        data = {key: value for key, value in subentry.data.items() if key != CONF_SKILLS}
        hass.config_entries.async_update_subentry(entry, subentry, data=data)

    if to_create or to_clean:
        _LOGGER.info(
            "Assist Skills moved %d stored skill(s) into their own rows", len(to_create)
        )


async def _drop_orphan_skills(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove skill rows whose set no longer exists.

    Deleting a set deletes only the set. Leaving its skills behind would leave
    rows that open an editor for a skill no assistant can reach, and a rename
    would then hit a name collision with something invisible.
    """
    for subentry_id in model.orphan_skill_ids(entry.subentries.values()):
        try:
            hass.config_entries.async_remove_subentry(entry, subentry_id)
        except (ValueError, HomeAssistantError) as err:
            _LOGGER.error("Assist Skills could not remove an orphan skill: %s", err)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Offer one LLM API per skill set, and keep the offer in step with the entry."""
    await _migrate_legacy_skills(hass, entry)

    registry = SetRegistry(hass, entry)
    registry.sync()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = registry

    async def on_entry_change(hass: HomeAssistant, entry: ConfigEntry) -> None:
        # Fires for subentry adds, removals and renames alike. Only sets change
        # what is offered; sync() does nothing when they have not. Orphaned
        # skill rows are dropped first so the sync reads the entry as it is.
        await _drop_orphan_skills(hass, entry)
        registry.sync()

    entry.async_on_unload(entry.add_update_listener(on_entry_change))
    entry.async_on_unload(registry.unregister_all)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload: the entry's unload hooks unregister the APIs it offered."""
    registries: dict[str, Any] = hass.data.get(DOMAIN, {})
    registries.pop(entry.entry_id, None)
    return True
