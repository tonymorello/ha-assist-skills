"""A granted action becomes a tool from what Home Assistant already documents.

Against a real Home Assistant, because a tool is a service call: the registry's
own cached description is set the way an integration sets it
(`async_set_service_schema`), and what matters is that the action is reached with
the fields and target the model chose, that a response is asked for only where the
action can return one, and that a stale or failing action says so instead of
raising into a conversation.

Each check registers its own action inside the same instance it calls through —
a service registered in one instance would not exist in the next.
"""

from __future__ import annotations

import pytest
from conftest import with_hass

from probatio import to_openapi
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import llm, service

from ha_assist_skills.model import Grant, Skill, SkillBundle, all_actions, index_text, tool_name
from ha_assist_skills.tools import (
    ActionGrantTool,
    _description,
    _parameters,
    _pinned_text,
    _target_config,
    grant_tools,
)

# The shape of weather.get_forecasts as the registry holds it: a required select
# field, a target limited to weather entities, and a response — and no description,
# which is the common case rather than the exception.
FORECASTS = {
    "fields": {
        "type": {
            "description": "",
            "required": True,
            "selector": {"select": {"options": ["daily", "hourly", "twice_daily"]}},
        }
    },
    "target": {"entity": [{"domain": ["weather"]}]},
    "response": {"optional": False},
}

# Some descriptions carry feature integers beside the domain. Core rejects those in
# a service description, so they are dropped rather than reaching a selector that
# would refuse the whole tool.
WITH_FEATURES = {
    **FORECASTS,
    "target": {"entity": [{"domain": ["weather"], "supported_features": [1, 2, 4]}]},
}

# The provider renders parameters with core's own serializer (the one it is given
# by the API instance), so the tests use that too.
def wire(schema):
    from homeassistant.helpers.llm import selector_serializer

    return to_openapi(schema, custom_serializer=selector_serializer)

DOCUMENTED = {**FORECASTS, "description": "Get forecasts from a weather service."}


# A grant of that action with nothing pinned: the assistant supplies the field and
# the target. Pins are tested where they matter.
GRANT = Grant("weather.get_forecasts")


def register(hass, domain="weather", name="get_forecasts", schema=None, supports=None, handler=None):
    """An action that exists, with the description its integration would write."""
    async def default(call):
        return {"forecast": [{"condition": "sunny"}]}

    hass.services.async_register(
        domain,
        name,
        handler or default,
        supports_response=supports if supports is not None else SupportsResponse.OPTIONAL,
    )
    if schema is not None:
        service.async_set_service_schema(hass, domain, name, schema)


def context():
    return llm.LLMContext(
        platform="local_openai_compatible",
        context=None,
        language=None,
        assistant="local_openai_compatible",
        device_id=None,
    )


async def call_on(hass, tool, args):
    return await tool.async_call(
        hass, llm.ToolInput(tool_name=tool.name, tool_args=args), context()
    )


def granted(schema=FORECASTS, args=None, supports=None, handler=None):
    """Register an action, grant it, and call it — one instance for all three."""

    async def run(hass):
        register(hass, schema=schema, supports=supports, handler=handler)
        tools = grant_tools(hass, [GRANT])
        return tools[0], await call_on(hass, tools[0], args or {})

    return with_hass(run)


# --- what the assistant is offered -------------------------------------------


def test_the_grant_is_offered_under_the_actions_own_name():
    """The name a procedure would already use for that action, so the skill's
    text and the tool list agree without anyone translating between them."""

    async def run(hass):
        register(hass, schema=FORECASTS)
        tools = grant_tools(hass, [GRANT])
        assert tools[0].name == "weather__get_forecasts"
        assert tools[0].title == "Get Forecasts"
        return True

    assert with_hass(run)


def test_a_renamed_grant_is_offered_under_the_name_the_author_chose():
    """The row's Rename is the name; its Add note joins what the tool says,
    after everything the registry provides — the author writes it knowing all of
    that. An unreadable Rename offers the derived name, never nothing."""

    async def run(hass):
        register(hass, schema=DOCUMENTED)
        named = Grant(
            "weather.get_forecasts",
            alias="get_weather_now",
            note="Say it before advising on rain.",
        )
        tools = grant_tools(hass, [named])
        assert tools[0].name == "get_weather_now"
        assert tools[0].title == "Get Weather Now"
        assert tools[0].description.startswith("Get forecasts from a weather service.")
        assert tools[0].description.endswith("Say it before advising on rain.")

        unreadable = Grant("weather.get_forecasts", alias="Get me the weather!")
        assert grant_tools(hass, [unreadable])[0].name == "weather__get_forecasts"
        return True

    assert with_hass(run)


def test_the_tool_is_attributed_to_this_integration():
    """It performs another integration's action, but this integration shipped it:
    core files a repair issue for an API whose tools name nothing."""

    async def run(hass):
        register(hass, schema=FORECASTS)
        assert grant_tools(hass, [GRANT])[0].integration == "ha_assist_skills"
        return True

    assert with_hass(run)


def test_the_parameters_are_the_actions_own_fields_and_its_target():
    """`target` is what core's parameter reader leaves out — without it the model
    has no way to say which entity the action reads."""
    spec = wire(_parameters(FORECASTS, GRANT))
    assert sorted(spec["properties"]) == ["target", "type"]
    assert spec["required"] == ["type"]
    assert spec["properties"]["type"]["enum"] == ["daily", "hourly", "twice_daily"]


def test_a_field_the_action_describes_keeps_its_own_text():
    described = {
        "fields": {"entity": {"description": "the entity to read", "required": True}},
        "target": {},
    }
    spec = wire(_parameters(described, GRANT))
    assert spec["properties"]["entity"]["description"] == "the entity to read"


def test_a_field_with_no_text_is_described_by_the_values_it_offers():
    described = {"fields": {"type": {"required": True, "selector": {"select": {"options": ["a", "b"]}}}}}
    spec = wire(_parameters(described, GRANT))
    assert spec["properties"]["type"]["description"] == "one of a, b"


def test_the_target_keeps_the_domain_the_action_limits_itself_to():
    assert _target_config(WITH_FEATURES) == {"entity": [{"domain": ["weather"]}]}


def test_the_target_is_offered_as_a_target_with_its_description():
    spec = wire(_parameters(FORECASTS, GRANT))
    text = spec["properties"]["target"]["description"]
    assert "entity_id" in text and "weather" in text


def test_a_field_the_skill_filled_in_is_not_offered():
    """Offering it would invite a value the call then ignores, which reads to the
    model as a choice it made."""
    pinned = Grant("weather.get_forecasts", {"type": "twice_daily"})
    spec = wire(_parameters(FORECASTS, pinned))
    assert sorted(spec["properties"]) == ["target"]
    assert spec.get("required", []) == []


def test_a_target_the_skill_filled_in_is_not_offered():
    pinned = Grant("weather.get_forecasts", {}, {"entity_id": "weather.khky"})
    spec = wire(_parameters(FORECASTS, pinned))
    assert sorted(spec["properties"]) == ["type"]


def test_the_model_is_told_what_the_skill_decided():
    """A field that vanished from the parameters has to be accounted for, whatever
    the action's own description says — including when the action documents itself
    well enough that we would otherwise copy that text untouched."""
    decided = Grant("weather.get_forecasts", {"type": "twice_daily"}, {"entity_id": "weather.khky"})

    async def run(hass):
        register(hass, schema=DOCUMENTED)
        documented = grant_tools(hass, [decided])[0]
        assert documented.description.startswith("Get forecasts from a weather service.")
        assert "Already decided by the skill" in documented.description

        register(hass, schema=FORECASTS)
        bare = grant_tools(hass, [decided])[0]
        assert "type=twice_daily" in bare.description
        assert "weather.khky" in bare.description
        return True

    assert with_hass(run)


def test_a_grant_with_nothing_filled_in_says_nothing_about_it():
    assert _pinned_text(GRANT) == ""


def test_what_was_decided_is_written_as_the_value_not_our_repr():
    """A model reproduces what it is shown. Shown a Python dict it may answer with
    a dict; shown an entity id it answers with the entity id.
    """
    assert _pinned_text(
        Grant("weather.get_forecasts", {}, {"entity_id": "weather.khky"})
    ) == (
        "Already decided by the skill, not yours to supply: acts on weather.khky."
    )
    assert _pinned_text(
        Grant("weather.get_forecasts", {"type": "twice_daily"}, {"entity_id": "weather.khky"})
    ) == (
        "Already decided by the skill, not yours to supply: "
        "type=twice_daily, acts on weather.khky."
    )
    assert "{" not in _pinned_text(
        Grant("light.turn_on", {}, {"entity_id": ["light.a", "light.b"]})
    )


def test_a_target_is_stated_in_the_words_it_means():
    """Devices, areas and floors are opaque ids and need their kind named; entity
    ids carry their own domain and do not. An excluded target is the house minus
    what is listed."""
    assert _pinned_text(Grant("light.turn_on", {}, {"entity_id": "light.a"})) == (
        "Already decided by the skill, not yours to supply: acts on light.a."
    )
    assert _pinned_text(
        Grant("light.turn_on", {}, {"device_id": "abc123", "area_id": "kitchen"})
    ) == (
        "Already decided by the skill, not yours to supply: "
        "acts on device abc123, area kitchen."
    )
    assert _pinned_text(
        Grant("light.turn_on", {}, {"entity_id": "light.a", "exclude": True})
    ) == (
        "Already decided by the skill, not yours to supply: "
        "acts on everything except light.a."
    )


def test_a_list_of_numbers_is_one_value():
    """An rgb triple joined without brackets reads as three separate numbers."""
    assert _pinned_text(Grant("light.turn_on", {"rgb_color": [255, 0, 0]})) == (
        "Already decided by the skill, not yours to supply: rgb_color=[255, 0, 0]."
    )


def test_an_action_that_documents_itself_is_offered_with_that_text():
    async def run(hass):
        register(hass, schema=DOCUMENTED)
        assert grant_tools(hass, [GRANT])[0].description == (
            "Get forecasts from a weather service."
        )
        return True

    assert with_hass(run)


def test_an_action_that_documents_nothing_is_described_from_its_schema():
    """A tool the model cannot read cannot be chosen, and most actions carry no
    description server-side — so this is the normal path, not a fallback."""
    text = _description(GRANT, FORECASTS)
    assert "weather.get_forecasts" in text
    assert "one of daily, hourly, twice_daily" in text
    assert "'target'" in text
    assert "returned in the result" in text


def test_optional_fields_are_named_as_optional():
    described = {
        "fields": {
            "brightness": {"required": False, "selector": {"number": {}}},
            "effect": {"required": True, "selector": {"select": {"options": ["x", "y"]}}},
        }
    }
    text = _description(Grant("light.turn_on"), described)
    assert "brightness (optional)" in text
    assert "effect (one of x, y)" in text


def test_an_action_with_nothing_in_the_registry_is_still_described():
    assert _description(Grant("climate.set_temperature"), None).startswith("Call climate.set_temperature.")


def test_the_values_the_skill_decided_are_the_ones_the_action_is_called_with():
    """The assistant supplies what was left open; the rest is the skill's."""
    seen: list[dict] = []

    async def handler(service_call):
        # Core folds the target into the call's data; what matters is that the
        # entity the author chose is the one the action sees.
        seen.append(dict(service_call.data))
        return {"forecast": []}

    decided = Grant("weather.get_forecasts", {"type": "twice_daily"}, {"entity_id": "weather.khky"})

    async def run(hass):
        register(hass, schema=FORECASTS, handler=handler)
        tool = grant_tools(hass, [decided])[0]
        await call_on(hass, tool, {})
        return True

    assert with_hass(run)
    # The author's target reaches the action as it was written; core resolves it
    # from the call's data, which accepts an entity id as the editor stores it.
    assert seen == [{"type": "twice_daily", "entity_id": "weather.khky"}]


# --- calling it --------------------------------------------------------------


def test_the_action_is_reached_with_the_fields_and_target_the_model_chose():
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {"forecast": [{"condition": "sunny"}]}

    tool, result = granted(
        schema=FORECASTS,
        args={"type": "twice_daily", "target": {"entity_id": "weather.khky"}},
        handler=handler,
    )
    assert seen == [{"type": "twice_daily", "entity_id": ["weather.khky"]}]
    assert not result.error
    assert result.data == {"response": {"forecast": [{"condition": "sunny"}]}}


def test_a_value_the_action_does_not_offer_is_refused_before_it_runs():
    """The model guessing `daily` costs it a sentence naming the field, not an
    exception in the middle of a turn."""
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {}

    tool, result = granted(
        schema=FORECASTS,
        args={"type": "weekly", "target": {"entity_id": "weather.khky"}},
        handler=handler,
    )
    assert seen == []
    assert result.error is True
    assert "type" in result.data["message"]


def test_a_missing_field_is_refused_before_the_action_runs():
    seen: list[dict] = []

    async def handler(service_call):
        seen.append(dict(service_call.data))
        return {}

    _, result = granted(schema=FORECASTS, args={"target": {"entity_id": "weather.khky"}}, handler=handler)
    assert seen == []
    assert result.error is True
    assert "type" in result.data["message"]


def test_an_action_that_cannot_answer_is_called_without_asking_for_one():
    """Core's own rule: asking a write-only action for a response is an error the
    registry raises, so it is consulted rather than guessed at."""
    calls: list[dict] = []

    async def handler(service_call):
        calls.append({"data": dict(service_call.data), "return_response": service_call.return_response})

    _, result = granted(
        schema={"fields": {}, "target": {"entity": [{"domain": ["light"]}]}} | {},
        args={"target": {"entity_id": "light.porch"}},
        supports=SupportsResponse.NONE,
        handler=handler,
    )
    assert calls == [{"data": {"entity_id": ["light.porch"]}, "return_response": False}]
    assert result.data == {"success": True}
    assert not result.error


def test_an_action_that_only_answers_is_asked_for_one():
    _, result = granted(
        schema=FORECASTS,
        args={"type": "hourly", "target": {"entity_id": "weather.khky"}},
        supports=SupportsResponse.ONLY,
    )
    assert not result.error
    assert result.data == {"response": {"forecast": [{"condition": "sunny"}]}}


def test_an_action_that_is_gone_says_so_and_names_a_human():
    """A row can outlive the integration that provided its action; the assistant
    gets a sentence, not a traceback."""
    async def run(hass):
        tools = grant_tools(hass, [GRANT])  # nothing registered
        assert tools == []
        tool = ActionGrantTool(hass, GRANT, None)
        result = await call_on(hass, tool, {"type": "hourly"})
        assert result.error is True
        assert "weather.get_forecasts" in result.data["message"]
        assert "no longer exists" in result.data["message"]
        return True

    assert with_hass(run)


def test_a_failing_action_reports_its_own_message():
    async def handler(service_call):
        raise ServiceValidationError("unsupported_forecast_type: daily")

    _, result = granted(
        schema=FORECASTS,
        args={"type": "hourly", "target": {"entity_id": "weather.khky"}},
        handler=handler,
    )
    assert result.error is True
    assert "unsupported_forecast_type" in result.data["message"]
    assert "weather.get_forecasts" in result.data["message"]


def test_any_action_failure_comes_back_as_a_tool_error():
    async def handler(service_call):
        raise HomeAssistantError("the service timed out")

    _, result = granted(
        schema=FORECASTS,
        args={"type": "hourly", "target": {"entity_id": "weather.khky"}},
        handler=handler,
    )
    assert result.error is True
    assert "timed out" in result.data["message"]


# --- grants as a set ---------------------------------------------------------


def test_granting_two_actions_builds_two_tools_in_order():
    async def run(hass):
        register(hass, schema=FORECASTS)
        register(hass, domain="light", name="turn_on", schema={"fields": {}})
        tools = grant_tools(hass, [Grant("light.turn_on"), GRANT])
        assert [t.name for t in tools] == ["light__turn_on", "weather__get_forecasts"]
        return True

    assert with_hass(run)


def test_granting_skips_an_action_that_does_not_exist():
    async def run(hass):
        assert grant_tools(hass, [Grant("weather.gone")]) == []
        return True

    assert with_hass(run)


def test_the_same_action_granted_twice_is_one_tool():
    """`MergedAPI` dedupes merged tools by equality, so two bundles granting the
    same action hand the assistant one tool rather than two namespaced copies."""

    async def run(hass):
        register(hass, schema=FORECASTS)
        tools = grant_tools(hass, [GRANT, GRANT])
        assert len(tools) == 1
        assert tools[0] == ActionGrantTool(hass, GRANT, FORECASTS)
        assert hash(tools[0]) == hash(ActionGrantTool(hass, GRANT, FORECASTS))
        return True

    assert with_hass(run)


def test_a_different_action_is_a_different_tool():
    async def run(hass):
        register(hass, schema=FORECASTS)
        assert ActionGrantTool(hass, GRANT, FORECASTS) != ActionGrantTool(
            hass, Grant("light.turn_on"), None
        )
        return True

    assert with_hass(run)


def test_another_kind_of_tool_is_not_equal_to_ours():
    """Equality is `NotImplemented` for other kinds, so core comparing our tool
    with one of its own falls back to that tool's own equality."""

    class Other(llm.Tool):
        name = "other"
        title = "Other"
        description = "Other"

        async def async_call(self, hass, tool_input, llm_context):
            return llm.ToolResult(data={})

    async def run(hass):
        register(hass, schema=FORECASTS)
        assert ActionGrantTool(hass, GRANT, FORECASTS) != Other()
        return True

    assert with_hass(run)


def test_the_index_names_a_grant_by_the_name_the_tool_is_offered_under():
    """The seam between the prompt and the tool list: a procedure written as
    `weather.get_forecasts` and an index that says the same name have to point at
    one tool whose name is also that."""

    async def run(hass):
        register(hass, schema=FORECASTS)
        tool = grant_tools(hass, [GRANT])[0]
        assert tool_name("weather.get_forecasts") == tool.name
        return True

    assert with_hass(run)


def test_a_bundle_naming_the_same_action_in_two_skills_offers_it_once():
    bundle = SkillBundle(
        title="Weather",
        skills=[
            Skill(slug="today", name="Today", description="d", body="b", grants=[GRANT]),
            Skill(
                slug="tomorrow",
                name="Tomorrow",
                description="d",
                body="b",
                grants=[GRANT],
            ),
        ],
    )
    assert all_actions(bundle) == ["weather.get_forecasts"]


def test_the_index_explains_grants_only_when_there_are_some():
    plain = SkillBundle(title="x", skills=[Skill(slug="a", name="A", description="d", body="b")])
    assert "grant" not in index_text(plain)
    granted_bundle = SkillBundle(
        title="x",
        skills=[Skill(slug="a", name="A", description="d", body="b", grants=[GRANT])],
    )
    index = index_text(granted_bundle)
    assert "weather__get_forecasts" in index
    assert "twice_daily" not in index  # names only — the fields are the tool's business


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
