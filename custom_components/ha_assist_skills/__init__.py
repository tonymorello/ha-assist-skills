"""Assist Skills: procedural knowledge for Home Assistant assistants.

The integration is added once per bundle of skills — a config entry is the group,
so two bundles are two entries. Each entry registers one LLM API, which is what
puts "Skills: Kitchen" in an assistant's LLM API settings as a checkbox. What is
enabled is decided there, not here: this integration holds no per-agent
assignment.

An entry's prompt contribution is its index — skill names and descriptions only.
Bodies are read on demand, through the reader tool, and are rendered with Jinja
at that moment. So a skill can carry live state and still cost nothing until an
assistant decides it applies.

Skills name capabilities, they never bundle them: a procedure refers to scripts,
entities, or `homeassistant__search_actions`, and Home Assistant executes them.
This integration runs nothing, which is why nothing here depends on shell access.

The API reads its rows live, so authoring a skill changes nothing offered. Only
renaming an entry re-offers it, and under the same id: the id is written to the
entry once, at first setup, so a rename cannot silently break an assistant's
selection. An entry written in an older shape is brought up to this one on
setup: skills stored inside a set, or rows still naming a set, are moved and
cleaned, and set rows that carry nothing usable are dropped.
"""

from __future__ import annotations

import logging
import pathlib
from types import MappingProxyType
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from . import model
from .const import CONF_API_ID, CONF_BODY, CONF_DESCRIPTION, CONF_SLUG, DOMAIN
from .llm_api import EntryAPIRegistry, api_id_for
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the integration (config entries only)."""
    hass.data.setdefault(DOMAIN, {})
    async_setup_services(hass)
    await _offer_frontend_extensions(hass)
    return True


async def _offer_frontend_extensions(hass: HomeAssistant) -> None:
    """Ship the two small frontend extensions this integration needs.

    Both exist because the core UI offers no hook where we need one, and both
    decorate only our own screens; the save path and the service stay the
    authorities.

    - `web/grant_namer.js` names grant rows as they are built: the core action
      editor offers no alias field, so the browser is the only place a row can
      carry its name before the form is saved.
    - `web/skill_set_page.js` calls a set by its real name on our page (core's
      "Add entry" button reads "Add skill set") and adds "Move to another
      skill set" to the skill rows' menu — a move is core's add-and-remove
      pair, executed by the `move_skill` service here.

    The files are served as static paths and registered as extra frontend JS —
    the route custom panels take (see dynalite's `async_register_static_paths`).
    """
    if "http" not in hass.config.components:
        # No HTTP server means no frontend to serve; the config flow works
        # without it, and names still apply at save.
        return

    from homeassistant.components import frontend  # noqa: PLC0415
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    for name in ("grant_namer", "skill_set_page"):
        url = f"/local/{DOMAIN}_{name}.js"
        path = str(pathlib.Path(__file__).parent / "web" / f"{name}.js")
        await hass.http.async_register_static_paths(
            [StaticPathConfig(url, path, cache_headers=False)]
        )
        frontend.add_extra_js_url(hass, url)


def _ensure_api_id(hass: HomeAssistant, entry: ConfigEntry) -> str:
    """Give the entry an API id once, and keep it for the entry's whole life.

    The id is the bundle's title as a slug, which reads well in an assistant's
    configuration; a second entry that would collide gets its own suffix rather
    than failing to register.
    """
    api_id = api_id_for(entry)
    if entry.data.get(CONF_API_ID) == api_id:
        return api_id

    taken = {
        str(other.data.get(CONF_API_ID))
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    }
    if api_id in taken:
        api_id = f"{api_id}_{entry.entry_id[:8]}"

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_API_ID: api_id}
    )
    return api_id


async def _migrate_entry_shape(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Bring an entry written in the older shape up to this one.

    Done before the API is offered, so no bundle is ever presented with an empty
    index while its skills are sitting in a legacy field. Anything the plan
    refuses to move is reported rather than rewritten: what a broken skill should
    become is a human's call.
    """
    plan = model.plan_migration(entry)

    for item in plan.rows:
        try:
            hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    subentry_type="skill",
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

    for subentry_id in plan.strip:
        subentry = entry.subentries.get(subentry_id)
        if subentry is None:
            continue
        data = {
            key: value
            for key, value in subentry.data.items()
            if key in (CONF_SLUG, CONF_DESCRIPTION, CONF_BODY)
        }
        try:
            hass.config_entries.async_update_subentry(entry, subentry, data=data)
        except (ValueError, HomeAssistantError) as err:
            _LOGGER.error(
                "Assist Skills could not clean the skill row %s: %s", subentry_id, err
            )

    for subentry_id in plan.drop_sets:
        try:
            hass.config_entries.async_remove_subentry(entry, subentry_id)
        except (ValueError, HomeAssistantError) as err:
            _LOGGER.error(
                "Assist Skills could not remove the retired set row %s: %s",
                subentry_id,
                err,
            )

    for subentry_id in plan.keep_sets:
        _LOGGER.error(
            "Assist Skills left the retired set row %s alone: its stored skills "
            "are not valid, and a human decides what they should become",
            subentry_id,
        )

    if plan.rows or plan.strip or plan.drop_sets or plan.keep_sets:
        _LOGGER.info(
            "Assist Skills flattened an older entry: %d skill(s) moved, %d row(s) "
            "cleaned, %d retired set row(s) removed",
            len(plan.rows),
            len(plan.strip),
            len(plan.drop_sets),
        )


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Offer this entry's skills as one LLM API, and keep the offer in step."""
    await _migrate_entry_shape(hass, entry)
    _ensure_api_id(hass, entry)

    registry = EntryAPIRegistry(hass, entry)
    registry.sync()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = registry

    async def on_entry_change(hass: HomeAssistant, entry: ConfigEntry) -> None:
        # Fires for subentry adds, removals and renames alike. Authoring a skill
        # changes nothing offered; sync() only acts when the entry was renamed.
        registry.sync()

    entry.async_on_unload(entry.add_update_listener(on_entry_change))
    entry.async_on_unload(registry.unregister)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload: the entry's unload hooks unregister the API it offered."""
    registries: dict[str, Any] = hass.data.get(DOMAIN, {})
    registries.pop(entry.entry_id, None)
    return True
