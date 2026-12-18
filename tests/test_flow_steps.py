"""The flow steps themselves, driven directly.

The schemas are checked in test_config_flow.py; this drives the code that runs
when the form is submitted. It exists because the first live run of the row
shape failed here, at the line that builds the stored data — a step path that
nothing but a submitted form reaches:

    AttributeError: 'Skill' object has no attribute 'set'

A subentry flow needs only `handler`, `source`, `context` and a hass whose
`config_entries` can look the entry up (core's `_get_entry` /
`_get_reconfigure_subentry`), so these run against a stub rather than a whole
Home Assistant.
"""

from __future__ import annotations

import asyncio

import pytest
from conftest import FakeEntry, declared_tool, make_skill

from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER

from ha_assist_skills import config_flow as flow_module

from ha_assist_skills.config_flow import AssistSkillsConfigFlow, SkillSubentryFlow
from ha_assist_skills.const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SET,
    CONF_SLUG,
    CONF_TOOLS,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    SUBENTRY_TYPE_SKILL,
)


class StubConfigEntries:
    """The lookups a flow makes, plus the updates it asks for."""

    def __init__(self, entry: FakeEntry) -> None:
        self._entry = entry
        self.updated: list[tuple[str, dict, str | None]] = []

    def async_get_known_entry(self, entry_id: str) -> FakeEntry:
        return self._entry

    def async_update_subentry(self, entry, subentry, *, data=None, title=None, unique_id=None):
        self.updated.append((subentry.subentry_id, dict(data) if data else {}, title))
        if data is not None:
            subentry.data = dict(data)
        if title is not None:
            subentry.title = title
        return True


class StubHass:
    def __init__(self, entry: FakeEntry) -> None:
        self.config_entries = StubConfigEntries(entry)


def skill_flow(entry: FakeEntry, *, source: str = SOURCE_USER, subentry_id: str | None = None):
    """A subentry flow as core would hand it to its step methods.

    `source` is read from the flow's context, which is where the manager puts
    it; `_get_reconfigure_subentry` reads the row id from the same place.
    """
    flow = SkillSubentryFlow()
    flow.handler = ("entry-1", SUBENTRY_TYPE_SKILL)
    flow.context = {"source": source}
    if subentry_id is not None:
        flow.context["subentry_id"] = subentry_id
    flow.hass = StubHass(entry)
    return flow


def bundle_flow(entry: FakeEntry | None = None):
    flow = AssistSkillsConfigFlow()
    flow.context = {"source": SOURCE_USER}
    flow.hass = StubHass(entry or FakeEntry({}))
    return flow


def bundle(title: str) -> FakeEntry:
    return FakeEntry({}, title=title)


GOOD = {
    CONF_NAME: "Weather Today",
    CONF_DESCRIPTION: "Use when asked about today's weather.",
    CONF_BODY: "Read the weather entity.",
}


# --- naming a bundle ---------------------------------------------------------


def test_naming_a_bundle_creates_the_entry():
    result = asyncio.run(bundle_flow().async_step_user({"bundle_name": "Weather"}))
    assert result["type"] == "create_entry"
    assert result["title"] == "Weather"
    # The API id is written at setup, not here: the flow should not decide it.
    assert result["data"] == {}


def test_a_bundle_without_a_name_is_refused():
    for submitted in ({"bundle_name": ""}, {"bundle_name": "   "}, {"bundle_name": None}):
        result = asyncio.run(bundle_flow().async_step_user(submitted))
        assert result["type"] == "form"
        assert result["errors"] == {"base": "bundle_name_required"}


def test_a_bundle_name_over_the_cap_is_refused():
    result = asyncio.run(bundle_flow().async_step_user({"bundle_name": "x" * (MAX_SKILL_NAME + 1)}))
    assert result["errors"] == {"base": "bundle_name_too_long"}


# --- adding ------------------------------------------------------------------


def test_adding_a_skill_stores_the_row_the_reader_needs():
    """The exact contract the reader depends on: the derived slug and the two
    texts. This is the line that broke on the first live run."""
    result = add_skill(bundle("Weather"), skill=dict(GOOD))

    assert result["type"] == "create_entry"
    assert result["title"] == "Weather Today"  # the row shows the name
    assert result["data"][CONF_SLUG] == "weather-today"
    assert result["data"][CONF_DESCRIPTION] == GOOD[CONF_DESCRIPTION]
    assert result["data"][CONF_BODY] == GOOD[CONF_BODY]
    # The name lives in the row title; storing it again is how the two drift.
    assert CONF_NAME not in result["data"]
    # There is no group field left to fill in.
    assert CONF_SET not in result["data"]


def test_a_skill_can_be_added_to_an_empty_bundle():
    """The entry exists before any skill does, and the first one has nothing to
    conflict with."""
    result = add_skill(bundle("Kitchen"), skill=dict(GOOD))
    assert result["type"] == "create_entry"


def test_a_missing_field_is_named_by_that_field():
    """Each failure has its own message; a generic one would leave the human
    guessing which of the three boxes was wrong."""
    entry = bundle("Weather")
    for missing, reason in (
        (CONF_NAME, "name_required"),
        (CONF_DESCRIPTION, "description_required"),
        (CONF_BODY, "body_required"),
    ):
        user_input = {k: v for k, v in GOOD.items() if k != missing}
        result = asyncio.run(skill_flow(entry).async_step_user(user_input))
        assert result["type"] == "form", missing
        assert result["errors"] == {"base": reason}, missing
        assert result["description_placeholders"]["reasons"], missing


def test_a_description_over_the_cap_is_named_as_the_description():
    long_description = "x" * (MAX_SKILL_DESCRIPTION + 1)
    result = asyncio.run(
        skill_flow(bundle("Weather")).async_step_user({**GOOD, CONF_DESCRIPTION: long_description})
    )
    assert result["errors"] == {"base": "description_too_long"}


def test_a_name_already_used_in_the_bundle_is_refused():
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="existing")})
    result = asyncio.run(skill_flow(entry).async_step_user(dict(GOOD)))
    assert result["errors"] == {"base": "skill_name_taken"}


def test_a_name_that_would_become_another_skill_identifier_is_refused():
    """Uniqueness is on the identifier the assistant reads, not the spelling."""
    entry = FakeEntry({"k1": make_skill("k1", "weather today", body="existing")})
    result = asyncio.run(skill_flow(entry).async_step_user(dict(GOOD)))
    assert result["errors"] == {"base": "skill_name_taken"}


# --- editing ----------------------------------------------------------------


def test_editing_a_skill_rewrites_the_row_and_keeps_its_identity():
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    result = edit_skill(
        entry,
        "k1",
        skill={**GOOD, CONF_NAME: "Weather Tomorrow", CONF_BODY: "Read tomorrow."},
    )

    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    row = entry.subentries["k1"]
    assert row.title == "Weather Tomorrow"
    assert row.data[CONF_SLUG] == "weather-tomorrow"  # the identifier follows the name
    assert row.data[CONF_BODY] == "Read tomorrow."


def test_editing_a_skill_does_not_take_its_own_slug_as_a_conflict():
    """Saving an unchanged row must not refuse because the row itself holds that
    slug, and renaming to the same name is a no-op on the identifier."""
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    result = edit_skill(entry, "k1", skill=dict(GOOD))
    assert result["type"] == "abort"


def test_the_edit_form_is_prefilled_with_the_skill_as_stored():
    entry = FakeEntry(
        {"k1": make_skill("k1", "Weather Today", description="d", body="old procedure")}
    )
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    result = asyncio.run(flow.async_step_reconfigure(None))

    assert result["type"] == "form"
    assert result["description_placeholders"]["slug"] == "weather-today"
    # Core sets a prefill as `suggested_value` in the marker's description
    # (data_entry_flow.add_suggested_values_to_schema), not as a default.
    assert prefill_of(result) == {
        "name": "Weather Today",
        "description": "d",
        "body": "old procedure",
    }


def test_an_edit_with_a_bad_value_leaves_the_row_as_it_was():
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", body="old")})
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
    result = asyncio.run(flow.async_step_reconfigure({**GOOD, CONF_BODY: "   "}))

    assert result["type"] == "form"
    assert result["errors"] == {"base": "body_required"}
    assert entry.subentries["k1"].data[CONF_BODY] == "old"


# --- a skill declaring a capability -------------------------------------------
#
# The action registry is what a declared action is checked against, and the real
# one needs a whole Home Assistant. The lookup is stubbed to a registry carrying
# the two actions these checks use — `weather.get_forecasts` written as the live
# one actually is, with a required `type` whose options are a select list, and a
# target limited to weather entities — and everything else, from parsing the YAML
# to refusing a duplicate to storing the list, is the code under test.

FORECASTS_DESCRIPTION = {
    "fields": {
        "type": {
            "required": True,
            "selector": {"select": {"options": ["daily", "hourly", "twice_daily"]}},
        }
    },
    "target": {"entity": [{"domain": ["weather"]}]},
}

KNOWN = {"weather": {"get_forecasts": FORECASTS_DESCRIPTION}, "light": {"turn_on": {}}}


@pytest.fixture
def registry(monkeypatch):
    async def descriptions(hass):
        return KNOWN

    monkeypatch.setattr(flow_module.service, "async_get_all_descriptions", descriptions)


TOOL_YAML = """- name: Forecast today
  description: Today's day and night outlook.
  action: weather.get_forecasts
  data:
    type: twice_daily
    entity_id: weather.khky
  read_only: true
"""


async def _add(entry: FakeEntry, skill: dict, capabilities: dict):
    """Walk the dialog: the skill step, then the capabilities step."""
    flow = skill_flow(entry)
    first = await flow.async_step_user(skill)
    if first["type"] != "form" or first["step_id"] != "capabilities":
        return first
    return await flow.async_step_capabilities(capabilities)


def add_skill(entry: FakeEntry, *, skill: dict = GOOD, tools: str = "", **extra):
    return asyncio.run(_add(entry, skill, {"tools": tools, **extra}))


async def _edit(entry: FakeEntry, subentry_id: str, skill: dict, capabilities: dict):
    flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id=subentry_id)
    first = await flow.async_step_reconfigure(skill)
    if first["type"] != "form" or first["step_id"] != "capabilities":
        return first
    return await flow.async_step_capabilities(capabilities)


def edit_skill(entry: FakeEntry, subentry_id: str, *, skill: dict = GOOD, tools: str = ""):
    return asyncio.run(_edit(entry, subentry_id, skill, {"tools": tools}))


def prefill_of(result) -> dict:
    """What the dialog would put in the boxes: core stores a prefill as
    `suggested_value` on the field's description."""
    return {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }


def test_the_skill_step_hands_over_to_the_capabilities_step():
    entry = FakeEntry({})
    result = asyncio.run(skill_flow(entry).async_step_user(GOOD))
    assert result["type"] == "form"
    assert result["step_id"] == "capabilities"
    # A new skill starts with an empty box, not a skeleton to delete.
    assert prefill_of(result)["tools"] == ""


def test_a_declared_tool_is_stored_as_a_list_of_its_parts(registry):
    result = add_skill(FakeEntry({}), tools=TOOL_YAML)

    assert result["type"] == "create_entry"
    assert result["data"][CONF_TOOLS] == [
        {
            "name": "Forecast today",
            "description": "Today's day and night outlook.",
            "action": "weather.get_forecasts",
            "data": {"type": "twice_daily", "entity_id": "weather.khky"},
            "read_only": True,
        }
    ]


PARAMETERS_YAML = """- name: Forecast
  description: Read a forecast from a weather entity.
  action: weather.get_forecasts
  parameters:
    - name: entity_id
      description: the weather entity to read
      required: true
    - name: type
      description: how fine-grained the forecast should be
      required: true
      enum: [hourly, twice_daily]
  read_only: true
"""


def test_parameters_are_stored_with_the_declaration(registry):
    result = add_skill(FakeEntry({}), tools=PARAMETERS_YAML)

    assert result["type"] == "create_entry"
    assert result["data"][CONF_TOOLS][0]["parameters"] == [
        {"name": "entity_id", "description": "the weather entity to read", "required": True},
        {
            "name": "type",
            "description": "how fine-grained the forecast should be",
            "required": True,
            "enum": ["hourly", "twice_daily"],
        },
    ]


def test_a_skill_with_no_tools_stores_no_tools_key():
    result = add_skill(FakeEntry({}))
    assert result["type"] == "create_entry"
    assert CONF_TOOLS not in result["data"]


def test_blank_tools_stores_nothing(registry):
    result = add_skill(FakeEntry({}), tools="   ")
    assert result["type"] == "create_entry"
    assert CONF_TOOLS not in result["data"]


def test_tools_that_are_not_yaml_are_refused_with_the_text(registry):
    result = add_skill(FakeEntry({}), tools="- name: [unclosed")
    assert result["errors"] == {"base": "tools_invalid"}
    assert "YAML" in result["description_placeholders"]["reasons"]
    assert result["step_id"] == "capabilities"


def test_tools_that_are_not_a_list_are_refused(registry):
    result = add_skill(
        FakeEntry({}), tools="name: Forecast today\naction: weather.get_forecasts\n"
    )
    assert result["errors"] == {"base": "tools_not_a_list"}


def test_a_tool_written_for_an_action_that_does_not_exist_is_refused(registry):
    """This is why the check is here: a typo in an action id would otherwise cost
    a silent failure in a conversation, not a message in the dialog."""
    result = add_skill(
        FakeEntry({}), tools=TOOL_YAML.replace("weather.get_forecasts", "weather.get_forcast")
    )
    assert result["errors"] == {"base": "tool_action_unknown"}
    assert "weather.get_forcast" in result["description_placeholders"]["reasons"]


def test_a_tool_missing_a_description_is_refused_by_field(registry):
    result = add_skill(
        FakeEntry({}), tools="- name: Forecast\n  action: weather.get_forecasts\n"
    )
    assert result["errors"] == {"base": "tool_description_invalid"}


def test_a_parameter_the_action_does_not_have_is_refused(registry):
    """The model passes the name straight to the action, so a field the action
    has never heard of is a call that fails every time. It costs here instead."""
    yaml = PARAMETERS_YAML.replace("entity_id", "location")
    result = add_skill(FakeEntry({}), tools=yaml)

    assert result["errors"] == {"base": "tool_parameter_unknown"}
    reasons = result["description_placeholders"]["reasons"]
    assert "'location'" in reasons
    assert "type" in reasons  # what the action really has is named


def test_a_parameter_value_the_action_does_not_offer_is_refused(registry):
    """`weekly` is not a forecast type any weather entity can answer, so the tool
    would be offered with a value it can never serve."""
    yaml = PARAMETERS_YAML.replace("[hourly, twice_daily]", "[weekly, hourly]")
    result = add_skill(FakeEntry({}), tools=yaml)

    assert result["errors"] == {"base": "tool_parameter_enum_out_of_range"}
    assert "daily" in result["description_placeholders"]["reasons"]


def test_a_field_the_action_requires_must_be_pinned_or_offered(registry):
    """`weather.get_forecasts` cannot be called without a type: the tool would be
    offered to the model and fail on every call."""
    yaml = "- name: Forecast\n  description: Any forecast.\n  action: weather.get_forecasts\n"
    result = add_skill(FakeEntry({}), tools=yaml)

    assert result["errors"] == {"base": "tool_parameter_required_missing"}
    assert "'type'" in result["description_placeholders"]["reasons"]


def test_target_keys_are_parameters_on_any_action_with_a_target(registry):
    yaml = "- name: Forecast\n  description: Any forecast.\n  action: weather.get_forecasts\n  parameters:\n    - name: entity_id\n      description: the weather entity\n      required: true\n    - name: type\n      description: the forecast granularity\n      required: true\n"
    result = add_skill(FakeEntry({}), tools=yaml)
    assert result["type"] == "create_entry"


def test_picking_an_action_drafts_its_declaration(registry):
    """The author picks an action and gets a starting point: the required fields
    and the target drafted as parameters, the tool's own description left blank
    because only the author knows when the assistant should reach for it."""
    result = add_skill(FakeEntry({}), add_action="weather.get_forecasts")

    assert result["step_id"] == "capabilities"
    drafted = prefill_of(result)["tools"]
    assert "action: weather.get_forecasts" in drafted
    assert "name: Get Forecasts" in drafted
    assert "description: ''" in drafted
    assert "- name: type" in drafted
    assert "one of daily, hourly, twice_daily" in drafted
    assert "- name: entity_id" in drafted


def test_the_picker_accepts_the_actions_own_fields_from_the_ui(registry):
    """An `ActionSelector` may hand back the action with data attached; only the
    action name is used."""
    result = add_skill(FakeEntry({}), add_action={"action": "light.turn_on", "data": {}})

    drafted = prefill_of(result)["tools"]
    assert "action: light.turn_on" in drafted
    # An action with no required fields and no target is drafted without any.
    assert "parameters" not in drafted


def test_drafting_keeps_what_was_already_written(registry):
    """Adding a capability is additive: what is in the box stays, the draft is
    appended, so a skill can be built one action at a time."""
    result = add_skill(FakeEntry({}), tools=TOOL_YAML, add_action="light.turn_on")

    drafted = prefill_of(result)["tools"]
    assert "action: weather.get_forecasts" in drafted
    assert "action: light.turn_on" in drafted


def test_a_second_skill_cannot_declare_a_name_the_first_one_has(registry):
    """The message names the skill that owns it: the author is pointed at the
    capability that exists instead of being told the name is busy."""
    entry = FakeEntry(
        {
            "k1": make_skill(
                "k1", "Morning Round", tools=[declared_tool(name="Forecast today")]
            )
        }
    )
    result = add_skill(entry, tools=TOOL_YAML)

    assert result["errors"] == {"base": "tool_name_taken"}
    assert result["description_placeholders"]["declared_by"] == "Morning Round"


def test_editing_a_row_is_not_a_collision_with_itself(registry):
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", tools=[declared_tool()])})
    result = edit_skill(entry, "k1", tools=TOOL_YAML)

    assert result["type"] == "abort"
    assert entry.subentries["k1"].data[CONF_TOOLS][0]["action"] == "weather.get_forecasts"


def test_an_edit_starts_from_the_stored_tools_as_yaml(registry):
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", tools=[declared_tool()])})

    async def run():
        flow = skill_flow(entry, source=SOURCE_RECONFIGURE, subentry_id="k1")
        await flow.async_step_reconfigure(GOOD)
        return await flow.async_step_capabilities(None)

    result = asyncio.run(run())
    assert "action: weather.get_forecasts" in prefill_of(result)["tools"]


def test_an_edit_that_removes_every_tool_takes_the_stored_list_with_it(registry):
    """`data_updates` can only add keys, so an edit replaces the row's data."""
    entry = FakeEntry({"k1": make_skill("k1", "Weather Today", tools=[declared_tool()])})
    result = edit_skill(entry, "k1", tools="")

    assert result["type"] == "abort"
    assert CONF_TOOLS not in entry.subentries["k1"].data
