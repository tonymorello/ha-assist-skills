"""The LLM surface: one API per config entry, and the reader it exposes.

The API side needs no Home Assistant runtime — registration is a dict lookup —
so it runs against a stub. The reader is tested against a real Home Assistant
instance, because that is what rendering Jinja needs.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace

from conftest import FakeEntry, declared_tool, make_skill, replace_row, with_hass

from homeassistant.helpers import llm

from ha_assist_skills.const import CONF_API_ID, CONF_BODY
from ha_assist_skills.llm_api import EntryAPI, EntryAPIRegistry, api_id_for


class StubHass:
    """Enough of a hass for API registration, which is only a dict.

    Core's API cache keys on the hass object, so this one is hashable — the
    plain SimpleNamespace is not, and registration fails on it.
    """

    def __init__(self) -> None:
        self.data: dict = {}
        self.config = SimpleNamespace(config_dir=Path(tempfile.mkdtemp()))
        self.config_entries = SimpleNamespace(entries=[])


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


def entry_with(*rows, title: str = "Weather", api_id: str | None = "ha_assist_skills_weather"):
    return FakeEntry(
        {row.subentry_id: row for row in rows},
        title=title,
        data={CONF_API_ID: api_id} if api_id else {},
    )


def api_for(entry: FakeEntry, hass=None) -> EntryAPI:
    """The entry's API, reading its rows through the entry as core would."""
    return EntryAPI(hass or stub_hass(), entry, api_id_for(entry))


def weather_rows() -> list:
    return [
        make_skill("k1", "Weather Forecast", description="Use when asked about weather."),
        make_skill("k2", "Severe Weather", description="Use when a storm is coming."),
    ]


# --- the entry as an API -----------------------------------------------------


def test_the_bundle_is_named_for_the_assistant_that_selects_it():
    api = api_for(entry_with(title="Weather"))
    assert api.id == "ha_assist_skills_weather"
    assert api.name == "Skills: Weather"
    assert api.requires_admin is False  # a voice assistant must be able to use it


def test_the_id_is_the_one_stored_on_the_entry():
    entry = entry_with(title="Weather", api_id="ha_assist_skills_kitchen")
    assert api_id_for(entry) == "ha_assist_skills_kitchen"


def test_an_entry_without_a_stored_id_derives_one_from_its_title():
    entry = entry_with(title="Paper Machine", api_id=None)
    assert api_id_for(entry) == "ha_assist_skills_paper-machine"


def test_a_blank_title_still_produces_an_id():
    entry = entry_with(title="", api_id=None)
    entry.entry_id = "abcdef012345"
    assert api_id_for(entry).startswith("ha_assist_skills_abcdef01")


def test_the_prompt_is_the_index_and_the_only_tool_is_the_reader():
    entry = entry_with(*weather_rows())

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert [tool.name for tool in instance.tools] == ["skills_read"]
    assert instance.api_prompt.startswith("## Skills: Weather")
    assert "- weather-forecast: Use when asked about weather." in instance.api_prompt
    assert "- severe-weather: Use when a storm is coming." in instance.api_prompt
    assert "Do the thing." not in instance.api_prompt  # bodies stay out of prompts


def test_an_empty_bundle_is_still_visible_and_explains_itself():
    entry = entry_with(title="Kitchen")

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert instance.tools == []
    assert "no skills yet" in instance.api_prompt


def test_a_row_of_another_type_contributes_nothing():
    """A leftover row from the retired shape is content, not an index entry."""
    entry = entry_with(
        SimpleNamespace(
            subentry_id="s1",
            subentry_type="skill_set",
            title="Weather",
            data={"description": "Anything about weather."},
        )
    )

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert "weather" not in instance.api_prompt
    assert instance.tools == []


# --- the reader tool ---------------------------------------------------------


def test_reading_a_skill_returns_its_rendered_body():
    entry = entry_with(
        make_skill(
            "k1",
            "Water heater",
            description="Use when asked about hot water.",
            body="The target is {{ 50 + 5 }} degrees.",
        )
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
    entry = entry_with(make_skill("k1", "Weather Forecast", description="d"))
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
    assert "recycling" not in result.data["message"].split("Its skills are:")[-1]


def test_a_broken_template_is_reported_as_a_human_problem():
    entry = entry_with(make_skill("k1", "Broken", description="d", body="{{ 1 +"))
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
    entry = entry_with(make_skill("k1", "Weather", description="d", body="old"))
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
    """Rows appear without anything happening to the API, and the reader must
    still find them: the API reads rows live, not a snapshot. The bundle starts
    with one skill because an empty bundle offers no reader at all."""
    entry = entry_with(make_skill("k0", "Weather today", description="d", body="Read today."))
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        entry.subentries["k1"] = make_skill(
            "k1", "Recycling Day", description="d", body="Check the calendar."
        )
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "recycling-day"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is False
    assert result.data["body"] == "Check the calendar."


def test_a_deleted_skill_stops_being_readable():
    entry = entry_with(
        make_skill("k0", "Weather today", description="d", body="Read today."),
        make_skill("k1", "Recycling Day", description="d", body="Check the calendar."),
    )
    api = api_for(entry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        entry.subentries.pop("k1")
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "recycling-day"}),
            context(),
        )

    result = with_hass(call)
    assert result.error is True
    # The correction names only what is still here, so the assistant does not
    # reach again for a skill a human just removed.
    listed = result.data["message"].split("Its skills are:")[-1]
    assert "recycling-day" not in listed
    assert "weather-today" in listed


# --- the registry ------------------------------------------------------------


def test_the_entry_becomes_one_registered_api():
    entry = entry_with(*weather_rows())
    hass = stub_hass()
    registry = EntryAPIRegistry(hass, entry)
    registry.sync()

    assert registry.registered_api_id == "ha_assist_skills_weather"
    assert list(llm._async_get_apis(hass)) == ["ha_assist_skills_weather"]

    registry.unregister()
    assert registry.registered_api_id is None
    assert llm._async_get_apis(hass) == {}


def test_skill_rows_do_not_appear_as_apis():
    """Only the entry is offered. A skill row is content, not a switch."""
    entry = entry_with(make_skill("k1", "Weather Forecast", description="d"))
    hass = stub_hass()
    registry = EntryAPIRegistry(hass, entry)
    registry.sync()
    assert registry.registered_api_id == "ha_assist_skills_weather"
    assert len(llm._async_get_apis(hass)) == 1


def test_authoring_skills_changes_nothing_in_the_api_list():
    entry = entry_with()
    hass = stub_hass()
    registry = EntryAPIRegistry(hass, entry)
    registry.sync()

    entry.subentries["k1"] = make_skill("k1", "Weather Forecast", description="d")
    registry.sync()
    assert registry.registered_api_id == "ha_assist_skills_weather"
    assert len(llm._async_get_apis(hass)) == 1


def test_syncing_twice_does_not_register_twice():
    entry = entry_with()
    hass = stub_hass()
    registry = EntryAPIRegistry(hass, entry)
    registry.sync()
    registry.sync()
    assert len(llm._async_get_apis(hass)) == 1


def test_renaming_the_entry_refreshes_the_name_and_keeps_the_id():
    """The id an assistant stored must survive a rename, or the bundle silently
    stops being available to it."""
    entry = entry_with(title="Weather")
    hass = stub_hass()
    registry = EntryAPIRegistry(hass, entry)
    registry.sync()

    entry.title = "Weather and forecasts"
    registry.sync()

    assert registry.registered_api_id == "ha_assist_skills_weather"
    offered = llm._async_get_apis(hass)
    assert list(offered) == ["ha_assist_skills_weather"]


def test_unregister_is_safe_when_nothing_was_registered():
    entry = entry_with()
    registry = EntryAPIRegistry(stub_hass(), entry)
    registry.unregister()
    assert registry.registered_api_id is None


# --- the capabilities a skill declared ---------------------------------------
#
# Declaring a tool is how a skill reaches something an assistant cannot otherwise
# do — `weather.get_forecasts` is a service response, not state, and the
# read-only API a voice assistant has cannot produce it. What matters here is
# that the tool appears on the instance the prompt is built from, that it follows
# an edit without a re-registration, and that two bundles which want the same
# capability hand the model one tool.

FORECASTING = make_skill(
    "k1",
    "Weather today",
    description="Use when asked about today's weather.",
    body="Call the forecast tool.",
    tools=[declared_tool()],
)


def test_a_declared_capability_is_offered_beside_the_reader():
    entry = entry_with(FORECASTING)

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert [t.name for t in instance.tools] == [
        "skills_read",
        "ha_assist_skills__forecast-today",
    ]


def test_the_declared_tool_carries_the_authored_description():
    entry = entry_with(FORECASTING)

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    declared = instance.tools[1]
    assert declared.description == "Today's day and night outlook."
    assert declared.annotations.read_only is True


def test_an_edited_declaration_reaches_the_next_prompt():
    """Tools are compiled per instance, from the current rows: correcting a skill
    needs no reload, and the next turn is offered the corrected action."""
    entry = entry_with(FORECASTING)
    entry.subentries["k1"] = replace_row(
        entry.subentries["k1"],
        tools=[declared_tool(name="Forecast hours", action="weather.get_forecasts")],
    )

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert [t.name for t in instance.tools] == [
        "skills_read",
        "ha_assist_skills__forecast-hours",
    ]


def test_a_skill_with_no_tools_offers_nothing_extra():
    entry = entry_with(make_skill("k1", "Weather today"))

    async def build():
        return await api_for(entry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert [t.name for t in instance.tools] == ["skills_read"]


def merged(api_ids: list[tuple[str, list]]):
    """Two bundles merged the way a conversation merges the APIs its profile
    enables — which is where duplicate capabilities would show up twice."""
    apis = [
        api_for(entry_with(*rows, title=title, api_id=api_id))
        for api_id, title, rows in api_ids
    ]
    merged_api = llm.MergedAPI(apis)

    async def build():
        return await merged_api.async_get_api_instance(context())

    return asyncio.run(build())


def test_two_bundles_with_the_same_capability_offer_it_once():
    """`MergedAPI` dedupes by equality, so the capability the author wrote twice
    is one tool and one description, not two namespaced copies."""
    instance = merged(
        [
            ("ha_assist_skills_weather", "Weather", [FORECASTING]),
            ("ha_assist_skills_forecasts", "Forecasts", [FORECASTING]),
        ]
    )
    assert [t.name for t in instance.tools].count("ha_assist_skills__forecast-today") == 1


def test_two_different_definitions_of_a_name_stay_separate():
    """Where the definitions differ, they are different capabilities: core
    namespaces both so the model can tell which bundle it is calling."""
    instance = merged(
        [
            ("ha_assist_skills_weather", "Weather", [FORECASTING]),
            (
                "ha_assist_skills_forecasts",
                "Forecasts",
                [
                    make_skill(
                        "k1",
                        "Weather today",
                        description="Use when asked.",
                        body="Call the forecast tool.",
                        tools=[declared_tool(name="forecast today", data={"type": "hourly"})],
                    )
                ],
            ),
        ]
    )
    names = [t.name for t in instance.tools]
    assert sum("forecast-today" in name for name in names) == 2
    assert any(name != "ha_assist_skills__forecast-today" for name in names)
