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

from conftest import FakeEntry, make_skill, replace_row, with_hass

from homeassistant.components.conversation import chat_log as chat_log_module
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

GRANTING = make_skill(
    "k1",
    "Weather today",
    description="Use when asked about today's weather.",
    body="Call weather.get_forecasts with the weather entity.",
    actions=["weather.get_forecasts"],
)


def register_forecasts(hass):
    """The action the skill grants, with the description its integration writes."""
    from homeassistant.core import SupportsResponse
    from homeassistant.helpers import service

    async def handler(service_call):
        return {"forecast": [{"condition": "sunny"}]}

    hass.services.async_register(
        "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
    )
    service.async_set_service_schema(
        hass,
        "weather",
        "get_forecasts",
        {
            "fields": {
                "type": {
                    "description": "How fine.",
                    "required": True,
                    "selector": {"select": {"options": ["hourly", "twice_daily"]}},
                }
            },
            "target": {"entity": [{"domain": ["weather"]}]},
        },
    )


def instance_of(entry, prepare=None):
    """An API instance built against a real Home Assistant — the tools a bundle
    grants are read from the live registry, so they need one."""

    async def run(hass):
        if prepare is not None:
            prepare(hass)
        return await EntryAPI(hass, entry, api_id_for(entry)).async_get_api_instance(context())

    return with_hass(run)


class FakeChatLog:
    """The part a read touches: the conversation id to key the read state by,
    and the API instance the session is running — the object the read joins."""

    conversation_id = "01TESTCONVERSATION"

    def __init__(self):
        self.llm_api = None


def read_in_session(entry, skill, prepare=None):
    """Build a session's instance, read a skill through it, return both."""

    def drive(api, chat_log, hass):
        if prepare is not None:
            prepare(hass)

        async def run():
            instance = await api.async_get_api_instance(context())
            chat_log.llm_api = instance
            result = await instance.tools[0].async_call(
                hass,
                llm.ToolInput(tool_name="skills_read", tool_args={"skill": skill}),
                context(),
            )
            return instance, result

        return run()

    return session(entry, drive)


def session(entry, fn):
    """Run `fn(api, chat_log, hass)` with a chat log set, as a conversation
    does — the contextvar is what makes the read reach the session."""

    async def run(hass):
        api = EntryAPI(hass, entry, api_id_for(entry))
        chat_log = FakeChatLog()
        token = chat_log_module.current_chat_log.set(chat_log)
        try:
            return await fn(api, chat_log, hass)
        finally:
            chat_log_module.current_chat_log.reset(token)

    return with_hass(run)


def test_a_granted_tool_is_offered_only_after_its_skill_is_read():
    """Tools are coupled to the skill: a fresh session sees the reader alone,
    even when the action is registered and granted."""
    instance = instance_of(entry_with(GRANTING), register_forecasts)
    assert [t.name for t in instance.tools] == ["skills_read"]


def test_reading_a_skill_joins_its_tools_to_the_session():
    """The read is the unlock: the tool lands in the live instance the call is
    running through, and the result names what became callable."""
    instance, result = read_in_session(entry_with(GRANTING), "weather-today", register_forecasts)
    assert [t.name for t in instance.tools] == ["skills_read", "weather__get_forecasts"]
    assert result.data["tools"] == ["weather__get_forecasts"]


def test_a_read_in_one_conversation_unlocks_only_that_conversation():
    """Read state belongs to the session, never to the bundle: another
    conversation starts from nothing."""
    entry = entry_with(GRANTING)

    def drive(api, chat_log, hass):
        register_forecasts(hass)

        async def run():
            instance = await api.async_get_api_instance(context())
            chat_log.llm_api = instance
            await instance.tools[0].async_call(
                hass,
                llm.ToolInput(tool_name="skills_read", tool_args={"skill": "weather-today"}),
                context(),
            )
            other = FakeChatLog()
            other.conversation_id = "01OTHERCONVERSATION"
            chat_log_module.current_chat_log.set(other)
            return await api.async_get_api_instance(context())

        return run()

    rebuilt = session(entry, drive)
    assert [t.name for t in rebuilt.tools] == ["skills_read"]


def test_a_rebuilt_instance_starts_from_what_the_conversation_read():
    """The instance may be rebuilt — a restart, a changed cache key — and the
    conversation keeps what it unlocked: unlocking never walks backwards."""
    entry = entry_with(GRANTING)

    def drive(api, chat_log, hass):
        register_forecasts(hass)

        async def run():
            instance = await api.async_get_api_instance(context())
            chat_log.llm_api = instance
            await instance.tools[0].async_call(
                hass,
                llm.ToolInput(tool_name="skills_read", tool_args={"skill": "weather-today"}),
                context(),
            )
            return await api.async_get_api_instance(context())

        return run()

    rebuilt = session(entry, drive)
    assert [t.name for t in rebuilt.tools] == ["skills_read", "weather__get_forecasts"]


def test_a_read_without_a_session_unlocks_nothing_extra():
    """Outside a conversation — a task entity, a test — the read returns the
    procedure and claims no session to join."""

    async def run(hass):
        register_forecasts(hass)
        api = EntryAPI(hass, entry_with(GRANTING), api_id_for(entry_with(GRANTING)))
        instance = await api.async_get_api_instance(context())
        result = await instance.tools[0].async_call(
            hass,
            llm.ToolInput(tool_name="skills_read", tool_args={"skill": "weather-today"}),
            context(),
        )
        return instance.tools, result

    tools, result = with_hass(run)
    assert [t.name for t in tools] == ["skills_read"]
    assert result.error is False
    assert "tools" not in result.data


def test_the_granted_tool_is_the_actions_own_description_and_fields():
    """Nothing here was authored by us: the text and the options are what the
    integration that owns the action published."""
    instance, _ = read_in_session(entry_with(GRANTING), "weather-today", register_forecasts)
    granted = instance.tools[1]
    from probatio import to_openapi

    spec = to_openapi(granted.parameters, custom_serializer=llm.selector_serializer)
    assert granted.integration == "ha_assist_skills"
    assert spec["properties"]["type"]["description"] == "How fine."
    assert spec["properties"]["type"]["enum"] == ["hourly", "twice_daily"]
    assert spec["required"] == ["type"]


def test_an_edited_grant_reaches_the_next_instance():
    """Tools are built per instance, from the current rows: changing what a
    skill grants needs no reload — a rebuilt instance for the same conversation
    offers the new action, from the read that already happened."""
    entry = entry_with(GRANTING)

    def drive(api, chat_log, hass):
        register_forecasts(hass)
        hass.services.async_register("light", "turn_on", lambda call: None)

        async def run():
            instance = await api.async_get_api_instance(context())
            chat_log.llm_api = instance
            await instance.tools[0].async_call(
                hass,
                llm.ToolInput(tool_name="skills_read", tool_args={"skill": "weather-today"}),
                context(),
            )
            entry.subentries["k1"] = replace_row(
                entry.subentries["k1"], actions=["light.turn_on"]
            )
            rebuilt = await api.async_get_api_instance(context())
            return [t.name for t in rebuilt.tools]

        return run()

    assert session(entry, drive) == ["skills_read", "light__turn_on"]


def test_a_granted_action_that_is_gone_is_simply_not_offered():
    """A bundle whose action no longer exists hands the assistant nothing extra
    rather than a tool that only fails — not on the read, and not after it."""
    instance, result = read_in_session(entry_with(GRANTING), "weather-today")
    assert [t.name for t in instance.tools] == ["skills_read"]
    assert "tools" not in result.data


def test_a_skill_with_no_grants_offers_nothing_extra():
    instance, result = read_in_session(
        entry_with(make_skill("k1", "Weather today")), "weather-today", register_forecasts
    )
    assert [t.name for t in instance.tools] == ["skills_read"]
    assert "tools" not in result.data


def merged_api(api_ids: list[tuple[str, str, list]], prepare=None, read_skill=None):
    """Two bundles merged the way a conversation merges the APIs its profile
    enables — which is where duplicate grants would show up twice. The APIs are
    built inside the instance, because their grants are read from its registry.
    `read_skill` unlocks it through each bundle first, under one chat log: the
    merged build then carries what both conversations unlocked."""

    async def run(hass):
        if prepare is not None:
            prepare(hass)
        apis = [
            EntryAPI(hass, entry_with(*rows, title=title, api_id=api_id), api_id)
            for api_id, title, rows in api_ids
        ]
        if read_skill is not None:
            chat_log = FakeChatLog()
            token = chat_log_module.current_chat_log.set(chat_log)
            try:
                for api in apis:
                    instance = await api.async_get_api_instance(context())
                    chat_log.llm_api = instance
                    await instance.tools[0].async_call(
                        hass,
                        llm.ToolInput(tool_name="skills_read", tool_args={"skill": read_skill}),
                        context(),
                    )
                # The merged build happens inside the same session: an instance
                # seeds from the conversation it is being built for.
                return await llm.MergedAPI(apis).async_get_api_instance(context())
            finally:
                chat_log_module.current_chat_log.reset(token)
        return await llm.MergedAPI(apis).async_get_api_instance(context())

    return with_hass(run)


def test_two_bundles_granting_the_same_action_offer_it_once():
    """`MergedAPI` dedupes by equality, so an action granted in two bundles is
    one tool with one description, not two namespaced copies."""
    instance = merged_api(
        [
            ("ha_assist_skills_weather", "Weather", [GRANTING]),
            ("ha_assist_skills_forecasts", "Forecasts", [GRANTING]),
        ],
        register_forecasts,
        read_skill="weather-today",
    )
    assert [t.name for t in instance.tools].count("weather__get_forecasts") == 1


def test_the_instance_carries_the_serializer_a_provider_needs():
    """A provider renders tool parameters to JSON through this hook; without it a
    Selector object reaches the codec and the whole prompt fails, not just our
    tool. Every granted tool has selectors, so this API supplies the serializer."""
    instance = instance_of(entry_with(GRANTING), register_forecasts)
    assert instance.custom_serializer is not None


def test_a_provider_can_render_a_granted_tool():
    """`ha-local-openai`'s `_format_tool`, reproduced: the OpenAPI it sends for a
    tool we synthesised from a bare action id."""
    import json

    from probatio import to_openapi

    instance, _ = read_in_session(
        entry_with(GRANTING), "weather-today", register_forecasts
    )
    granted = instance.tools[1]
    schema = to_openapi(granted.parameters, custom_serializer=instance.custom_serializer)
    payload = json.dumps(
        {"type": "function", "name": granted.name, "description": granted.description,
         "parameters": schema, "strict": False}
    )
    assert '"weather__get_forecasts"' in payload
    assert "hourly" in payload and "twice_daily" in payload
    assert "target" in schema["properties"]


def test_the_merged_instance_keeps_a_serializer():
    instance = merged_api(
        [("ha_assist_skills_weather", "Weather", [GRANTING])], register_forecasts
    )
    assert instance.custom_serializer is not None
