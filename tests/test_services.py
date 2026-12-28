"""The move service, on the real config-entry machinery.

Core has no move for subentries — the service is the add-and-remove pair under
one name — and what stops it is the config flow's own rule: a name, or the
identifier derived from it, already taken in the destination. The entries are
real `ConfigEntry` objects with `source="ignore"`: that is how core adds an
entry without ever setting up its integration, and nothing a move touches needs
the integration running — only the manager's two calls.
"""

from __future__ import annotations

from types import MappingProxyType

import pytest
from conftest import with_hass

from ha_assist_skills import services
from ha_assist_skills.const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_SLUG,
    DOMAIN,
    SUBENTRY_TYPE_SKILL,
)

from homeassistant.config_entries import (
    ConfigEntries,
    ConfigEntry,
    ConfigSubentry,
    ConfigSubentryData,
)
from homeassistant.core import ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir


def skill_data(name: str, slug: str | None = None) -> dict:
    data: dict = {CONF_DESCRIPTION: "When asked.", CONF_BODY: "Do the thing."}
    if slug is not None:
        data[CONF_SLUG] = slug
    return data


def make_entry(entry_id: str, title: str, rows: list[tuple[str, dict]]) -> ConfigEntry:
    return ConfigEntry(
        domain=DOMAIN,
        entry_id=entry_id,
        title=title,
        data={},
        options=None,
        unique_id=None,
        source="ignore",
        version=1,
        minor_version=1,
        discovery_keys=MappingProxyType({}),
        subentries_data=[
            ConfigSubentryData(
                subentry_type=SUBENTRY_TYPE_SKILL,
                title=name,
                data=MappingProxyType(data),
            )
            for name, data in rows
        ],
    )


async def manager_for(hass) -> ConfigEntries:
    """The bare harness has neither the manager nor the registries: a remove
    in core clears devices, entities and issues bound to the row, and the
    entity registry loads only after the manager reports itself initialized.
    The temp dir holds no store, so all of it comes up empty."""
    if hass.config_entries is None:
        hass.config_entries = ConfigEntries(hass, {})
        await hass.config_entries.async_initialize()
    if "device_registry" not in hass.data:
        dr.async_setup(hass)
    await dr.async_load(hass, load_empty=True)
    await er.async_load(hass, load_empty=True)
    await ir.async_load(hass, load_empty=True)
    return hass.config_entries


async def add_two_sets(hass) -> ConfigEntry:
    await manager_for(hass)
    source = make_entry("set-a", "Kitchen", [("Timers", skill_data("Timers", "timers"))])
    target = make_entry("set-b", "Weather", [])
    await hass.config_entries.async_add(source)
    await hass.config_entries.async_add(target)
    return source


def move(hass, entry_id: str, subentry_id: str, target_entry_id: str):
    return services._move_skill(
        ServiceCall(
            hass,
            DOMAIN,
            "move_skill",
            {
                "entry_id": entry_id,
                "subentry_id": subentry_id,
                "target_entry_id": target_entry_id,
            },
        )
    )


def test_the_service_is_registered_once():
    async def scenario(hass):
        services.async_setup_services(hass)
        services.async_setup_services(hass)  # a second entry setup must not clash
        assert hass.services.has_service(DOMAIN, "move_skill")

    with_hass(scenario)


def test_core_calls_the_handler_the_way_the_handler_declares():
    """Register through the service machinery and call through it: core hands
    the handler the call alone. A direct handler call with a hand-written
    signature would pass even when the registered one cannot be called — the
    first live move on vm106 proved it (2026-12-28)."""
    async def scenario(hass):
        await add_two_sets(hass)
        services.async_setup_services(hass)
        row_id = next(iter(hass.config_entries.async_get_entry("set-a").subentries))
        await hass.services.async_call(
            DOMAIN,
            "move_skill",
            {"entry_id": "set-a", "subentry_id": row_id, "target_entry_id": "set-b"},
            blocking=True,
        )
        assert hass.config_entries.async_get_entry("set-a").subentries == {}
        assert len(hass.config_entries.async_get_entry("set-b").subentries) == 1

    with_hass(scenario)


def test_a_move_leaves_the_source_and_arrives_in_the_target():
    async def scenario(hass):
        source = await add_two_sets(hass)
        row_id = next(iter(source.subentries))

        await move(hass, "set-a", row_id, "set-b")

        assert source.subentries == {}
        moved = next(iter(hass.config_entries.async_get_entry("set-b").subentries.values()))
        assert moved.title == "Timers"
        assert moved.subentry_type == SUBENTRY_TYPE_SKILL
        # The data rides unchanged: a skill valid in one set is valid in the
        # other, and rewriting it on the way is how drift starts.
        assert moved.data[CONF_SLUG] == "timers"
        assert moved.data[CONF_BODY] == "Do the thing."

    with_hass(scenario)


def test_a_name_taken_in_the_destination_stops_the_move():
    async def scenario(hass):
        source = await add_two_sets(hass)
        row_id = next(iter(source.subentries))
        target = hass.config_entries.async_get_entry("set-b")
        hass.config_entries.async_add_subentry(
            target,
            ConfigSubentry(
                subentry_type=SUBENTRY_TYPE_SKILL,
                title="Timers",
                data=MappingProxyType(skill_data("Timers", "timers-elsewhere")),
                unique_id=None,
            ),
        )

        with pytest.raises(HomeAssistantError, match="already has a skill named 'Timers'"):
            await move(hass, "set-a", row_id, "set-b")

        # Refused means untouched: the move would have put two skills under one
        # name the assistant routes on.
        assert list(source.subentries) == [row_id]
        assert len(target.subentries) == 1

    with_hass(scenario)


def test_an_identifier_taken_under_a_different_name_stops_the_move():
    """The rule is the flow's: uniqueness is by identifier, not by display
    name. Two skills whose identifiers match would both be routed as one."""
    async def scenario(hass):
        source = await add_two_sets(hass)
        row_id = next(iter(source.subentries))
        target = hass.config_entries.async_get_entry("set-b")
        hass.config_entries.async_add_subentry(
            target,
            ConfigSubentry(
                subentry_type=SUBENTRY_TYPE_SKILL,
                title="Kitchen Timers",
                data=MappingProxyType(skill_data("Kitchen Timers", "timers")),
                unique_id=None,
            ),
        )

        with pytest.raises(HomeAssistantError):
            await move(hass, "set-a", row_id, "set-b")
        assert row_id in source.subentries

    with_hass(scenario)


def test_rows_written_before_slugs_were_stored_are_told_apart_by_name():
    """A stored slug is absent on both sides of a legacy row: comparing two
    missing slugs would refuse every move between two legacy sets."""
    async def scenario(hass):
        await manager_for(hass)
        source = make_entry("set-a", "Kitchen", [("Timers", skill_data("Timers"))])
        target = make_entry("set-b", "Weather", [("Forecasts", skill_data("Forecasts"))])
        await hass.config_entries.async_add(source)
        await hass.config_entries.async_add(target)
        row_id = next(iter(source.subentries))

        await move(hass, "set-a", row_id, "set-b")

        assert len(target.subentries) == 2
        assert source.subentries == {}

    with_hass(scenario)


def test_a_move_is_refused_when_the_ids_are_not_ours():
    async def scenario(hass):
        source = await add_two_sets(hass)
        row_id = next(iter(source.subentries))

        for bad in (
            {"entry_id": "no-such", "subentry_id": row_id, "target_entry_id": "set-b"},
            {"entry_id": "set-a", "subentry_id": "no-such", "target_entry_id": "set-b"},
            {"entry_id": "set-a", "subentry_id": row_id, "target_entry_id": "no-such"},
            {"entry_id": "set-a", "subentry_id": row_id, "target_entry_id": "set-a"},
        ):
            with pytest.raises(HomeAssistantError):
                await services._move_skill(
                    ServiceCall(hass, DOMAIN, "move_skill", bad)
                )
        assert row_id in source.subentries

    with_hass(scenario)
