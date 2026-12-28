"""The one service this integration offers: moving a skill between sets.

Core has no move for subentries — the pair is `async_add_subentry` and
`async_remove_subentry` — and the row menu offers no extension point, so the
menu item is a frontend shim and the move is executed here. The rules that
stop it are the config flow's own: a name, or the identifier derived from it,
already taken in the destination means the move would put two skills under one
name the assistant routes on.

The move carries the row's stored data unchanged. Nothing is rewritten on the
way: a skill that was valid in one set is valid in the other, and an edit in
either set after the move is the ordinary edit flow.
"""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_SLUG, DOMAIN, SUBENTRY_TYPE_SKILL

SERVICE_MOVE_SKILL = "move_skill"

_MOVE_SCHEMA = vol.Schema(
    {
        vol.Required("entry_id"): str,
        vol.Required("subentry_id"): str,
        vol.Required("target_entry_id"): str,
    }
)


def _skill_set(hass: HomeAssistant, entry_id: str) -> ConfigEntry:
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise HomeAssistantError(
            "There is no skill set of this integration with that entry id."
        )
    return entry


async def _move_skill(call: ServiceCall) -> None:
    # Core calls a service handler with the call alone; the hass object rides
    # on it. A `(hass, call)` signature registers fine and then fails on the
    # first live call — seen on vm106, 2026-12-28.
    hass = call.hass
    source = _skill_set(hass, call.data["entry_id"])
    target = _skill_set(hass, call.data["target_entry_id"])
    if source.entry_id == target.entry_id:
        raise HomeAssistantError("That skill is already in the chosen skill set.")

    row = source.subentries.get(call.data["subentry_id"])
    if row is None or row.subentry_type != SUBENTRY_TYPE_SKILL:
        raise HomeAssistantError("No skill of this integration has that row id.")

    slug = row.data.get(CONF_SLUG)
    taken = any(
        other.subentry_type == SUBENTRY_TYPE_SKILL
        and (
            other.title == row.title
            # Rows written before slugs were stored hold none: two of them are
            # distinguished by their names, and reading derives identifiers
            # from those. A missing slug on both sides is not a collision.
            or (slug is not None and other.data.get(CONF_SLUG) == slug)
        )
        for other in target.subentries.values()
    )
    if taken:
        raise HomeAssistantError(
            f"The skill set '{target.title}' already has a skill named "
            f"'{row.title}'. Rename the one there, or this one, and try again."
        )

    hass.config_entries.async_add_subentry(
        target,
        ConfigSubentry(
            subentry_type=SUBENTRY_TYPE_SKILL,
            title=row.title,
            data=row.data,
            unique_id=None,
        ),
    )
    hass.config_entries.async_remove_subentry(source, row.subentry_id)


def async_setup_services(hass: HomeAssistant) -> None:
    """Register the move service. Called once, from the integration's setup."""
    if hass.services.has_service(DOMAIN, SERVICE_MOVE_SKILL):
        return
    hass.services.async_register(
        DOMAIN, SERVICE_MOVE_SKILL, _move_skill, schema=_MOVE_SCHEMA
    )
