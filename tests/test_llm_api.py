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

from conftest import FakeEntry, make_set, skill_dict

from homeassistant.exceptions import TemplateError
from homeassistant.helpers import llm

from ha_assist_skills.llm_api import ReadSkillTool, SetAPI, SetRegistry, api_id_for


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


def with_hass(coro_fn):
    """Run an async check against a real Home Assistant instance."""
    import homeassistant.core as core

    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            hass = core.HomeAssistant(Path(tmp))
            try:
                return await coro_fn(hass)
            finally:
                await hass.async_stop()

    return asyncio.run(run())


# --- the set as an API -------------------------------------------------------


def test_a_set_is_named_for_the_assistant_that_selects_it():
    api = SetAPI(stub_hass(), make_set("s1", title="Weather"))
    assert api.id == "ha_assist_skills_weather"
    assert api.name == "Skills: Weather"
    assert api.requires_admin is False  # a voice assistant must be able to use it


def test_api_ids_come_from_the_title_and_survive_a_blank_one():
    assert api_id_for(make_set("s1", title="Paper Machine")) == "ha_assist_skills_paper-machine"
    assert api_id_for(make_set("abcdef0123", title="")).startswith("ha_assist_skills_abcdef01")


def test_the_prompt_is_the_index_and_the_only_tool_is_the_reader():
    subentry = make_set(
        "s1",
        title="Weather",
        description="Anything about weather or forecasts.",
        skills=[
            skill_dict("Weather Forecast", description="Use when asked about weather."),
            skill_dict("Severe Weather", description="Use when a storm is coming."),
        ],
    )

    async def build():
        return await SetAPI(stub_hass(), subentry).async_get_api_instance(context())

    instance = asyncio.run(build())
    assert [tool.name for tool in instance.tools] == ["skills_read"]
    assert instance.api_prompt.startswith("## Skills: Weather")
    assert "Anything about weather or forecasts." in instance.api_prompt
    assert "- weather-forecast: Use when asked about weather." in instance.api_prompt
    assert "- severe-weather: Use when a storm is coming." in instance.api_prompt
    assert "Do the thing." not in instance.api_prompt  # bodies stay out of prompts


def test_an_empty_set_is_still_visible_and_explains_itself():
    async def build():
        return await SetAPI(stub_hass(), make_set("s1", title="Kitchen")).async_get_api_instance(
            context()
        )

    instance = asyncio.run(build())
    assert instance.tools == []
    assert "no skills yet" in instance.api_prompt


# --- the reader tool ---------------------------------------------------------


def test_reading_a_skill_returns_its_rendered_body():
    subentry = make_set(
        "s1",
        skills=[
            skill_dict(
                "Water heater",
                description="Use when asked about hot water.",
                body="The target is {{ 50 + 5 }} degrees.",
            )
        ],
    )
    api = SetAPI(stub_hass(), subentry)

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
    subentry = make_set("s1", skills=[skill_dict("Weather Forecast", description="d")])
    api = SetAPI(stub_hass(), subentry)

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
    subentry = make_set(
        "s1",
        skills=[skill_dict("Weather Forecast", description="d"), skill_dict("Rain", description="d")],
    )
    api = SetAPI(stub_hass(), subentry)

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
    assert "rain" in result.data["message"]


def test_a_broken_template_is_reported_as_a_human_problem():
    subentry = make_set("s1", skills=[skill_dict("Broken", description="d", body="{{ 1 +")])
    api = SetAPI(stub_hass(), subentry)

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
    subentry = make_set("s1", skills=[skill_dict("Weather", description="d", body="old")])
    api = SetAPI(stub_hass(), subentry)

    async def call(hass):
        instance = await api.async_get_api_instance(context())
        subentry.data["skills"] = [skill_dict("Weather", description="d", body="new")]
        return await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "weather"}),
            context(),
        )

    result = with_hass(call)
    assert result.data["body"] == "new"


# --- the registry ------------------------------------------------------------


def test_each_set_becomes_its_own_registered_api():
    entry = FakeEntry(
        {
            "s1": make_set("s1", title="Weather"),
            "s2": make_set("s2", title="Paper Machine"),
            "other": SimpleNamespace(
                subentry_id="other", subentry_type="not_a_set", title="x", data={}
            ),
        }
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


def test_editing_skills_changes_nothing_in_the_api_list():
    entry = FakeEntry({"s1": make_set("s1", title="Weather")})
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()
    before = list(registry.registered)

    entry.subentries["s1"].data["skills"] = [skill_dict("Weather Forecast", description="d")]
    registry.sync()
    assert registry.registered == before


def test_a_removed_set_is_unregistered():
    entry = FakeEntry({"s1": make_set("s1", title="Weather"), "s2": make_set("s2", title="Garage")})
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    entry.subentries.pop("s2")
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather"]
    assert "ha_assist_skills_garage" not in llm._async_get_apis(hass)


def test_a_renamed_set_is_offered_under_its_new_name_only():
    entry = FakeEntry({"s1": make_set("s1", title="Weather")})
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    entry.subentries["s1"].title = "Weather and forecasts"
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather-and-forecasts"]
    assert "ha_assist_skills_weather" not in llm._async_get_apis(hass)


def test_titles_that_slugify_alike_both_stay_selectable():
    entry = FakeEntry(
        {"s1": make_set("s1", title="Ice Maker"), "s2": make_set("s2", title="ice-maker")}
    )
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()

    assert len(registry.registered) == 2
    assert "ha_assist_skills_ice-maker" in registry.registered
    assert any(i.startswith("ha_assist_skills_ice-maker_") for i in registry.registered)


def test_registration_survives_a_bad_description_in_a_set():
    """The registry does not read descriptions; a malformed set still registers."""
    entry = FakeEntry({"s1": make_set("s1", title="Weather")})
    entry.subentries["s1"].data["description"] = 12345
    hass = stub_hass()
    registry = SetRegistry(hass, entry)
    registry.sync()
    assert registry.registered == ["ha_assist_skills_weather"]
