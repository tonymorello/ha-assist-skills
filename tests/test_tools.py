"""Declared capabilities: the one path in this integration that runs something.

Against a real Home Assistant, because a tool is a service call: what matters is
that the action is reached with the fields the author wrote, that a response is
asked for only when the action can return one, and that a stale or failing
action says so instead of raising into a conversation.

Each check registers its own action inside the same Home Assistant instance it
calls through — a service registered in one instance would not exist in the next.
"""

from __future__ import annotations

import pytest
from conftest import declared_tool, parameter, with_hass

from probatio import to_openapi
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import llm

from ha_assist_skills.const import TOOL_NAME_PREFIX
from ha_assist_skills.model import slug_for, validate_tools
from ha_assist_skills.tools import SkillTool, skill_tools

FORECAST = declared_tool(
    name="Forecast today",
    action="weather.get_forecasts",
    data={"type": "twice_daily", "entity_id": "weather.khky"},
)


def spec_of(entry: dict):
    """The validated declaration, as it would be after a saved row was read."""
    specs, errors = validate_tools([entry], set())
    assert not errors
    return specs[0]


def tool_entry(entry: dict = FORECAST) -> SkillTool:
    return SkillTool(spec_of(entry))


async def call_on(hass, tool: SkillTool, args: dict | None = None) -> llm.ToolResult:
    return await tool.async_call(
        hass,
        llm.ToolInput(tool_name=tool.name, tool_args=args or {}),
        llm.LLMContext(
            platform="local_openai_compatible",
            context=None,
            language=None,
            assistant="local_openai_compatible",
            device_id=None,
        ),
    )


def call(tool: SkillTool) -> llm.ToolResult:
    """Call against a fresh instance with nothing registered."""

    async def run(hass):
        return await call_on(hass, tool)

    return with_hass(run)


# --- what the assistant is offered -------------------------------------------


def test_the_name_says_where_the_tool_came_from():
    """Core only namespaces a tool when two APIs collide, so a tool shipped
    without a prefix would go out bare and could shadow another integration's."""
    assert tool_entry().name == f"{TOOL_NAME_PREFIX}forecast-today"
    assert tool_entry().title == "Forecast today"


def test_a_query_is_offered_as_a_query():
    """Core defaults an undeclared tool to writing and destructive; the author's
    `read_only` is what overrules that, because we cannot infer it."""
    tool = tool_entry()
    assert tool.annotations.read_only is True
    assert tool.annotations.destructive is False

    writes = tool_entry(declared_tool(name="Turn on", action="light.turn_on", read_only=False))
    assert writes.annotations.read_only is False
    assert writes.annotations.destructive is True


def test_no_arguments_are_offered():
    """The fields were written by the author; the model only decides when."""
    assert dict(tool_entry().parameters.schema) == {}


def test_the_description_is_what_the_model_reads():
    assert tool_entry().description == "Today's day and night outlook."


def test_the_integration_is_attributed_to_us():
    assert tool_entry().integration == "ha_assist_skills"


# --- calling it --------------------------------------------------------------


def test_the_action_is_reached_with_the_authored_fields():
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {"forecast": [{"condition": "sunny"}]}

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, tool_entry())

    result = with_hass(run)
    assert seen == [{"type": "twice_daily", "entity_id": "weather.khky"}]
    assert result.data == {"response": {"forecast": [{"condition": "sunny"}]}}
    assert not result.error


def test_an_action_without_a_response_is_called_without_asking_for_one():
    """Asking a write-only action for a response is our error, so the registry
    is consulted rather than guessed at."""
    calls: list[dict] = []

    async def handler(service_call):
        calls.append({"data": dict(service_call.data), "return_response": service_call.return_response})
        return None

    turning_on = tool_entry(
        declared_tool(
            name="Turn on the porch light",
            action="light.turn_on",
            data={"entity_id": "light.porch"},
            read_only=False,
        )
    )

    async def run(hass):
        hass.services.async_register("light", "turn_on", handler)
        return await call_on(hass, turning_on)

    result = with_hass(run)
    assert calls == [{"data": {"entity_id": "light.porch"}, "return_response": False}]
    assert result.data == {"success": True}
    assert not result.error


def test_an_action_that_is_gone_says_so():
    """A row can outlive the integration that provided its action; the assistant
    gets a sentence, not a traceback."""
    result = call(tool_entry())
    assert result.error is True
    assert "weather.get_forecasts" in result.data["message"]


def test_a_failing_action_reports_its_own_message():
    async def handler(service_call):
        raise ServiceValidationError("unsupported_forecast_type: daily")

    daily = tool_entry(
        declared_tool(name="Daily", action="weather.get_forecasts", data={"type": "daily"})
    )

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, daily)

    result = with_hass(run)
    assert result.error is True
    assert "unsupported_forecast_type" in result.data["message"]
    assert "weather.get_forecasts" in result.data["message"]


# --- a tool the assistant fills in -------------------------------------------

WITH_ARGS = declared_tool(
    name="Forecast",
    action="weather.get_forecasts",
    data={},
    parameters=[
        parameter("entity_id", "The weather entity to read."),
        parameter("type", "How fine-grained the forecast should be.", enum=["hourly", "twice_daily"]),
    ],
)


def test_the_parameters_reach_the_model_as_a_schema():
    """What ha-local-openai turns into the function's `parameters` object."""
    schema = to_openapi(tool_entry(WITH_ARGS).parameters)
    assert sorted(schema["properties"]) == ["entity_id", "type"]
    assert schema["required"] == ["entity_id", "type"]
    assert schema["properties"]["type"]["enum"] == ["hourly", "twice_daily"]
    assert schema["properties"]["entity_id"]["description"] == "The weather entity to read."
    assert schema["additionalProperties"] is False


def test_only_the_declared_parameters_are_offered():
    """A pinned field stays the author's; the model is not invited to override it."""
    pinned = declared_tool(
        name="Forecast",
        action="weather.get_forecasts",
        data={"type": "twice_daily"},
        parameters=[parameter("entity_id", "The weather entity to read.")],
    )
    schema = to_openapi(tool_entry(pinned).parameters)
    assert list(schema["properties"]) == ["entity_id"]
    assert schema["required"] == ["entity_id"]


def test_the_assistants_fields_are_added_to_the_authored_ones():
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {"forecast": []}

    tool = tool_entry(
        declared_tool(
            name="Forecast",
            action="weather.get_forecasts",
            data={"type": "twice_daily"},
            parameters=[parameter("entity_id", "The weather entity to read.")],
        )
    )

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, tool, {"entity_id": "weather.khky"})

    result = with_hass(run)
    assert seen == [{"type": "twice_daily", "entity_id": "weather.khky"}]
    assert not result.error


def test_the_models_values_are_trimmed_before_the_action_sees_them():
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {"forecast": []}

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, tool_entry(WITH_ARGS), {"entity_id": "  weather.khky  ", "type": "hourly"})

    with_hass(run)
    assert seen == [{"entity_id": "weather.khky", "type": "hourly"}]


def test_a_value_the_action_does_not_offer_is_refused_before_it_runs():
    """The model guessing `daily` costs it a sentence naming the field, not an
    exception in the middle of the turn."""
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {"forecast": []}

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, tool_entry(WITH_ARGS), {"entity_id": "weather.khky", "type": "daily"})

    result = with_hass(run)
    assert seen == []
    assert result.error is True
    assert "type" in result.data["message"]


def test_a_missing_field_is_refused_before_the_action_runs():
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {"forecast": []}

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, tool_entry(WITH_ARGS), {"type": "hourly"})

    result = with_hass(run)
    assert seen == []
    assert result.error is True
    assert "entity_id" in result.data["message"]


def test_a_field_the_tool_never_offered_is_refused():
    async def handler(service_call):
        return {"forecast": []}

    async def run(hass):
        hass.services.async_register(
            "weather", "get_forecasts", handler, supports_response=SupportsResponse.ONLY
        )
        return await call_on(hass, tool_entry(WITH_ARGS), {"entity_id": "weather.khky", "type": "hourly", "units": "imperial"})

    result = with_hass(run)
    assert result.error is True


# --- two declarations of the same capability ---------------------------------


def test_the_same_declaration_compares_equal():
    """`MergedAPI` dedupes merged tools by equality, so two bundles that declare
    the same thing hand the assistant one tool instead of two namespaced copies."""
    assert tool_entry() == tool_entry()
    assert hash(tool_entry()) == hash(tool_entry())


def test_a_different_action_is_a_different_tool():
    other = tool_entry(declared_tool(name="Forecast today", action="weather.get_hours"))
    assert tool_entry() != other


def test_different_fields_are_a_different_tool():
    other = tool_entry(declared_tool(name="Forecast today", action="weather.get_forecasts"))
    assert tool_entry() != other


def test_a_different_parameter_list_is_a_different_tool():
    """Same action, different question: a tool that takes an entity is not a tool
    that takes none, so collapsing them would lose the schema."""
    narrower = tool_entry(
        declared_tool(name="Forecast today", action="weather.get_forecasts")
    )
    assert tool_entry(WITH_ARGS) != narrower

    other_options = tool_entry(
        declared_tool(
            name="Forecast today",
            action="weather.get_forecasts",
            data={},
            parameters=[
                parameter("entity_id", "The weather entity to read."),
                parameter("type", "How fine.", enum=["hourly"]),
            ],
        )
    )
    assert tool_entry(WITH_ARGS) != other_options


def test_the_same_parameters_compare_equal():
    assert tool_entry(WITH_ARGS) == tool_entry(WITH_ARGS)
    assert hash(tool_entry(WITH_ARGS)) == hash(tool_entry(WITH_ARGS))


def test_another_kind_of_tool_is_not_equal_to_ours():
    """`NotImplemented` rather than False, so core comparing our tool with one of
    its own falls back to that tool's own equality instead of failing silently."""

    class Other(llm.Tool):
        name = "other"
        title = "Other"
        description = "Other"

        async def async_call(self, hass, tool_input, llm_context):
            return llm.ToolResult(data={})

    assert tool_entry() != Other()


def test_skill_tools_follow_declaration_order():
    specs, errors = validate_tools(
        [FORECAST, declared_tool(name="Turn on", action="light.turn_on")], set()
    )
    assert not errors
    tools = skill_tools(specs)
    assert [t.name for t in tools] == [
        f"{TOOL_NAME_PREFIX}forecast-today",
        f"{TOOL_NAME_PREFIX}turn-on",
    ]


def test_names_that_slug_alike_are_one_name():
    """The identifier is derived, so 'Forecast Today' and 'forecast today' cannot
    both occupy a tool name."""
    assert slug_for("Forecast Today") == slug_for("forecast  today")


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
