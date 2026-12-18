"""The LLM surface: one API per skill set, and the reader it exposes.

The API side needs no Home Assistant runtime — registration is a dict lookup —
so it runs against a stub. The reader is tested against a real Home Assistant
instance, because that is what rendering Jinja needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace

from conftest import FakeEntry, make_set, make_skill, replace_row, with_hass

from homeassistant.helpers import llm

from ha_assist_skills.const import CONF_BODY, CONF_SET
from ha_assist_skills.llm_api import SetAPI, SetRegistry, api_id_for
from ha_assist_skills.model import skills_for_set


class StubHass:
    """Enough of a hass for API registration, which is only a dict.

    Core's API cache keys on the hass object, so this one is hashable — the
    plain SimpleNamespace is not, and registration fails on it.
    """

    def __init__(self) -> None:
        self.data: dict = {}
        self.config = SimpleNamespace(config_dir=Path(tempfile.mkdtemp()))


def stub_hass() -> StubHass:
    return StubHass()


def context(assistant: str = "local_openai_compatible") -> llm.LLMContext:
    return llm.LLMContext(
        platform=assistant,
        context=None,
        language=None,
        assistant=assistant,
        device_id=None,
    )


def entry_with(*rows) -> FakeEntry:
    return FakeEntry({row.subentry_id: row for row in rows})


def api_for(entry: FakeEntry, set_id: str = "s1", hass=None) -> SetAPI:
    """The set's API, reading its rows through the entry as core would."""
    subentry = entry.subentries[set_id]
    return SetAPI(
        hass or stub_hass(),
        subentry,
        lambda: skills_for_set(entry.subentries.values(), set_id),
    )


def weather_rows() -> list:
    return [
        make_set("s1", title="Weather", description="Anything about weather or forecasts."),
        make_skill(
            "k1", "s1", "Weather Forecast", description="Use when asked about weather."
        ),
        make_skill("k2", "s1", "Severe Weather", description="Use when a storm is coming."),
    ]


# --- the set as an API -------------------------------------------------------


def test_a_set_is_named_for_the_assistant_that_selects_it():
    api = api_for(entry_with(make_set("s1", title="Weather")))
    assert api.id == "ha_assist_skills_weather"
    assert api.name == "Skills: Weather"
    assert api.requires_admin is False  # a voice assistant must be able to use it


def test_api_ids_come_from_the_title_and_survive_a_blank_one():
    assert api_id_for(make_set("s1", title="Paper Machine")) == "ha_assist_skills_paper-machine"
    assert api_id_for(make_set("abcdef0123", title="")).startswith("ha_assist_skills_abcdef01")


def test_the_prompt_is_the_index_and_the_only_tool_is_the_reader():
    entry = entry_with(*weather_rows())

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert [tool.name for tool in instance.tools] == ["skills_read"]
    assert instance.api_prompt.startswith("## Skills: Weather")
    assert "Anything about weather or forecasts." in instance.api_prompt
    assert "- weather-forecast: Use when asked about weather." in instance.api_prompt
    assert "- severe-weather: Use when a storm is coming." in instance.api_prompt
    assert "Do the thing." not in instance.api_prompt  # bodies stay out of prompts


def test_an_empty_set_is_still_visible_and_explains_itself():
    entry = entry_with(make_set("s1", title="Kitchen"))

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert instance.tools == []
    assert "no skills yet" in instance.api_prompt


def test_a_row_belonging_to_another_set_contributes_nothing_here():
    """Skills reach an assistant only through their set — the row's `set` field
    is the whole of the grouping, so a misplaced row is invisible, not leaked."""
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill("k1", "s2", "Recycling Day", description="When to put out bins."),
    )

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert "recycling-day" not in instance.api_prompt
    assert instance.tools == []


# --- the reader tool ---------------------------------------------------------


def test_reading_a_skill_returns_its_rendered_body():
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill(
            "k1",
            "s1",
            "Water heater",
            description="Use when asked about hot water.",
            body="The target is {{ 50 + 5 }} degrees.",
        ),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        tool = instance.tools[0]
        return await tool.async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "water-heater"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is False
    assert result.data["slug"] == "water-heater"
    assert result.data["body"] == "The target is 55 degrees."


def test_a_skill_is_found_by_its_name_too():
    """Models reach for the display name they were shown; both resolve."""
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill("k1", "s1", "Weather Forecast", description="d"),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "Weather Forecast"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is False
    assert result.data["slug"] == "weather-forecast"


def test_an_unknown_skill_names_the_ones_that_exist():
    """The model needs the real list to correct itself, not a bare failure."""
    entry = entry_with(*weather_rows())
    api = api_for(entry)

    async def call():
        instance = await api.async_get_api_instance(context())
        return await instance.tools[0].async_call(
            stub_hass(),
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "recycling"}),
            context(),
        )

    result = asyncio.run(call())
    assert result.error is True
    assert "weather-forecast" in result.data["message"]
    assert "severe-weather" in result.data["message"]


def test_a_broken_template_is_reported_as_a_human_problem():
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill("k1", "s1", "Broken", description="d", body="{{ 1 +"),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "broken"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is True
    assert "could not be rendered" in result.data["message"]
    assert "integration page" in result.data["message"]


def test_the_reader_sees_edits_made_after_the_prompt_was_built():
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill("k1", "s1", "Weather", description="d", body="old"),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        entry.subentries["k1"] = replace_row(entry.subentries["k1"], **{CONF_BODY: "new"})
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "weather"}),
            context(),
        )

    result = with_hass(call)
    assert result.data["body"] == "new"


def test_a_skill_added_after_the_prompt_was_built_is_readable():
    """Rows appear without anything happening to the set, and the reader must
    still find them — the API reads rows live, not a snapshot. The set starts
    with one skill because an empty set offers no reader at all."""
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill("k0", "s1", "Weather today", description="d", body="Read today."),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        entry.subentries["k1"] = make_skill(
            "k1", "s1", "Recycling Day", description="d", body="Check the calendar."
        )
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "recycling-day"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is False
    assert result.data["body"] == "Check the calendar."


def test_a_skill_moved_to_another_set_stops_being_readable_here():
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_set("s2", title="Garage"),
        make_skill("k0", "s1", "Weather today", description="d", body="Read today."),
        make_skill("k1", "s1", "Recycling Day", description="d", body="Check the calendar."),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        entry.subentries["k1"] = replace_row(entry.subentries["k1"], **{CONF_SET: "s2"})
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "recycling-day"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is True
    # The correction the assistant is given names only what is still here, so it
    # does not reach for a skill that now belongs to another set.
    listed = result.data["message"].split("Its skills are:")[-1]
    assert "recycling-day" not in listed
    assert "weather-today" in listed


# --- the registry ------------------------------------------------------------


def test_each_set_becomes_its_own_registered_api():
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_set("s2", title="Paper Machine"),
        SimpleNamespace(subentry_id="other", subentry_type="not_a_set", title="x", data={}),
    )
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    assert sorted(registry.registered) == [
        "ha_assist_skills_paper-machine",
        "ha_assist_skills_weather",
    ]
    assert sorted(llm._async_get_apis(hass)) == sorted(registry.registered)

    registry.unregister_all()
    assert registry.registered == []
    assert llm._async_get_apis(hass) == {}


def test_skill_rows_do_not_appear_as_apis():
    """Only sets are offered. A skill row is content, not a switch."""
    entry = entry_with(
        make_set("s1", title="Weather"),
        make_skill("k1", "s1", "Weather Forecast", description="d"),
    )
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather"]


def test_editing_or_adding_skills_changes_nothing_in_the_api_list():
    entry = entry_with(make_set("s1", title="Weather"))
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()
    before = list(registry.registered)

    entry.subentries["k1"] = make_skill("k1", "s1", "Weather Forecast", description="d")
    registry.sync()
    assert registry.registered == before


def test_a_removed_set_is_unregistered():
    entry = entry_with(make_set("s1", title="Weather"), make_set("s2", title="Garage"))
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    entry.subentries.pop("s2")
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather"]
    assert "ha_assist_skills_garage" not in llm._async_get_apis(hass)


def test_a_renamed_set_is_offered_under_its_new_name_only():
    entry = entry_with(make_set("s1", title="Weather"))
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    entry.subentries["s1"].title = "Weather and forecasts"
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather-and-forecasts"]
    assert "ha_assist_skills_weather" not in llm._async_get_apis(hass)


def test_titles_that_slugify_alike_both_stay_selectable():
    entry = entry_with(make_set("s1", title="Ice Maker"), make_set("s2", title="ice-maker"))
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    assert len(registry.registered) == 2
    assert "ha_assist_skills_ice-maker" in registry.registered
    assert any(i.startswith("ha_assist_skills_ice-maker_") for i in registry.registered)


def test_registration_survives_a_bad_description_in_a_set():
    """The registry does not read descriptions; a malformed set still registers."""
    entry = entry_with(make_set("s1", title="Weather"))
    entry.subentries["s1"] = replace_row(entry.subentries["s1"], description=12345)
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather"]
