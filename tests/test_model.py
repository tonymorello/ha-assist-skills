"""The stored shape: validation, gathering rows, the index, resolving a reference.

No Home Assistant runtime here except where Jinja is involved: the model is plain
data on purpose, so its rules are testable without a core.
"""

from __future__ import annotations

import pytest
from conftest import (  # noqa: F401
    drop_field,
    legacy_set_row,
    legacy_skill_pointing_at_a_set,
    declared_tool,
    parameter,
    make_skill,
    replace_row,
    skill_dict,
    weather_entry,
    with_hass,
)

from ha_assist_skills.const import (
    CONF_NAME,
    CONF_SET,
    CONF_SKILLS,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)
from ha_assist_skills.model import (
    all_tools,
    find_skill,
    index_text,
    parse_bundle,
    plan_migration,
    render_body,
    skill_record,
    skills_of,
    slug_for,
    stored_slug,
    tool_owners,
    validate_skill,
    validate_tools,
)


# --- the identifier a name becomes -------------------------------------------


def test_slug_is_derived_from_the_name():
    assert slug_for("Weather Forecast") == "weather-forecast"
    assert slug_for("  HVAC Schedule  ") == "hvac-schedule"


def test_a_stored_skill_without_a_slug_still_resolves():
    assert stored_slug(skill_dict("Weather Forecast")) == "weather-forecast"
    assert stored_slug(skill_dict("Weather Forecast", slug="custom")) == "custom"
    assert stored_slug("not a mapping") == ""


# --- a row read as a record ---------------------------------------------------


def test_a_row_title_is_the_name():
    row = make_skill("k1", "Weather Forecast", description="d", body="b")
    record = skill_record(row)
    assert record["name"] == "Weather Forecast"
    assert stored_slug(record) == "weather-forecast"


def test_a_row_without_a_title_falls_back_to_the_stored_name():
    """Only a row written by the older shape has a name field beside its title."""
    row = replace_row(make_skill("k1", "Ignored"), title="", **{CONF_NAME: "From Data"})
    assert skill_record(row)["name"] == "From Data"


def test_skills_of_reads_only_skill_rows():
    rows = [
        legacy_set_row("s1"),
        make_skill("k1", "One"),
        make_skill("k2", "Two"),
    ]
    assert [r["name"] for r in skills_of(rows)] == ["One", "Two"]


def test_a_row_left_as_core_stores_it_is_read_in_full():
    """The live symptom (VM106, 2026-12-18): a skill added from the UI vanished.

    A `ConfigSubentry` holds its data as a `MappingProxyType`, which is a
    `Mapping` but not a `dict`. Reading rows through `isinstance(data, dict)`
    made every row look empty, and an empty row is exactly what a cleanup pass
    throws away. The fixture wraps row data the way core does, so this fails if
    any read goes back to assuming a dict.
    """
    from types import MappingProxyType

    entry = weather_entry()
    assert isinstance(entry.subentries["skill-a"].data, MappingProxyType)
    records = skills_of(entry.subentries.values())
    assert len(records) == 2
    assert all(r["description"] and r["body"] for r in records)


# --- validation --------------------------------------------------------------


def test_a_valid_skill_parses():
    skill, errors = validate_skill(
        {
            "name": "Weather Forecast",
            "description": "Use when asked about the weather.",
            "body": "# Weather\nCall script__weather_forecast.",
        }
    )
    assert errors == []
    assert skill is not None
    assert skill.slug == "weather-forecast"


def test_description_is_required_and_named_in_the_error():
    skill, errors = validate_skill({"name": "Weather", "description": "", "body": "do it"})
    assert skill is None
    assert any("description" in e for e in errors)


def test_description_cap_is_enforced():
    skill, errors = validate_skill(
        {"name": "Weather", "description": "x" * (MAX_SKILL_DESCRIPTION + 1), "body": "do it"}
    )
    assert skill is None
    assert any("paid for on every prompt" in e for e in errors)


def test_name_cap_is_named_as_a_name_problem():
    skill, errors = validate_skill(
        {"name": "x" * (MAX_SKILL_NAME + 1), "description": "d", "body": "do it"}
    )
    assert skill is None
    assert any("'name' is over" in e for e in errors)


def test_body_is_required():
    skill, errors = validate_skill({"name": "Weather", "description": "Use it.", "body": "   "})
    assert skill is None
    assert any("body" in e for e in errors)


def test_duplicate_slug_is_refused():
    _, errors = validate_skill(
        {"name": "Weather", "description": "Use it.", "body": "do it"}, taken={"weather"}
    )
    assert any("already a skill here" in e for e in errors)


def test_a_non_mapping_is_reported_not_raised():
    skill, errors = validate_skill("just a string")
    assert skill is None
    assert errors == ["the skill is not a mapping"]


# --- reading a bundle: bad skills are skipped and named ----------------------


def test_parse_bundle_keeps_the_good_skills_and_reports_the_bad():
    bundle, errors = parse_bundle(
        "Weather",
        [
            skill_dict("Weather Forecast"),
            {"name": "Broken", "description": ""},  # no description, no body
            "not even a mapping",
        ],
    )
    assert [s.slug for s in bundle.skills] == ["weather-forecast"]
    # Each bad skill is named once per problem it has, so the human can fix it.
    assert len(errors) == 3
    assert any("Broken" in e for e in errors)
    assert any("not even a mapping" in e for e in errors)


def test_parse_bundle_with_no_rows_is_an_empty_bundle_not_an_error():
    bundle, errors = parse_bundle("Weather", [])
    assert bundle.skills == []
    assert errors == []
    assert bundle.title == "Weather"


def test_two_skills_in_a_bundle_do_not_share_an_identifier():
    bundle, errors = parse_bundle(
        "Household",
        [skill_dict("Recycling Day"), skill_dict("recycling day")],
    )
    assert [s.slug for s in bundle.skills] == ["recycling-day"]
    assert any("already a skill here" in e for e in errors)


# --- moving an older entry into this shape ------------------------------------


def test_migration_turns_stored_skills_into_rows():
    entry = _Entry(
        [
            legacy_set_row(
                "s1",
                legacy_skills=[
                    skill_dict("Weather Today", body="Read today."),
                    skill_dict("Tomorrow", body="Read tomorrow."),
                ],
            )
        ]
    )
    plan = plan_migration(entry)
    assert [item["title"] for item in plan.rows] == ["Weather Today", "Tomorrow"]
    # A row stores nothing but the procedure's parts: no name, no set.
    assert all(item["data"].keys() <= {"slug", "description", "body"} for item in plan.rows)
    assert all(item["data"]["slug"] for item in plan.rows)
    assert plan.drop_sets == ["s1"]


def test_migration_leaves_a_set_with_a_broken_skill_alone():
    entry = _Entry(
        [
            legacy_set_row(
                "s1",
                legacy_skills=[skill_dict("Good", body="do it"), {"name": "", "body": ""}],
            )
        ]
    )
    plan = plan_migration(entry)
    # Half-migrating would store "Good" twice, so nothing moves until a human
    # fixes the broken one, and the retired row stays for that human to see.
    assert plan.rows == []
    assert plan.keep_sets == ["s1"]
    assert plan.drop_sets == []


def test_migration_does_not_duplicate_a_slug_that_already_has_a_row():
    entry = _Entry(
        [
            legacy_set_row("s1", legacy_skills=[skill_dict("Weather Today", body="Read today.")]),
            make_skill("k1", "Weather Today", body="Already a row."),
        ]
    )
    plan = plan_migration(entry)
    assert plan.rows == []
    assert plan.keep_sets == ["s1"]


def test_migration_strips_the_fields_this_shape_no_longer_writes():
    """Rows written when skills pointed at a set still carry `set` and `name`."""
    entry = _Entry(
        [
            legacy_skill_pointing_at_a_set("k1", "s1", "Weather Today", slug="weather-today"),
            make_skill("k2", "Clean"),
        ]
    )
    plan = plan_migration(entry)
    assert plan.strip == ["k1"]
    cleaned = drop_field(drop_field(entry.subentries["k1"], CONF_SET), CONF_NAME)
    assert set(cleaned.data) == {"slug", "description", "body"}


def test_migration_retires_an_empty_set_row():
    entry = _Entry([legacy_set_row("s1", title="Weather", description="Anything about weather.")])
    plan = plan_migration(entry)
    assert plan.drop_sets == ["s1"]
    assert plan.rows == []


def test_migration_of_a_current_entry_does_nothing():
    plan = plan_migration(weather_entry())
    assert (plan.rows, plan.strip, plan.drop_sets, plan.keep_sets) == ([], [], [], [])


class _Entry:
    """A config entry-shaped stand-in for the migration planner."""

    entry_id = "entry-1"

    def __init__(self, rows) -> None:
        self.subentries = {row.subentry_id: row for row in rows}
        self.title = "Weather"
        self.data = {}


# --- the index: names and descriptions, never bodies -------------------------


def test_index_names_skills_and_omits_bodies():
    rows = [
        make_skill(
            "k1",
            "Weather Forecast",
            description="Use when asked about current weather.",
            body="A long procedure that must not reach the prompt.",
        ),
    ]
    bundle, _ = parse_bundle("Weather", skills_of(rows))
    index = index_text(bundle)

    assert index.startswith("## Skills: Weather")
    assert "- weather-forecast: Use when asked about current weather." in index
    assert "must not reach the prompt" not in index
    assert "skill reader tool" in index  # how the assistant is told to read it


def test_empty_bundle_says_so_instead_of_offering_nothing():
    bundle, _ = parse_bundle("Kitchen", skills_of([]))
    index = index_text(bundle)
    assert "## Skills: Kitchen" in index
    assert "no skills yet" in index


# --- resolving a reference ---------------------------------------------------


def test_find_skill_by_slug_then_by_name():
    rows = [make_skill("k1", "Weather Forecast", description="d", body="b")]
    bundle, _ = parse_bundle("Weather", skills_of(rows))
    assert find_skill(bundle, "weather-forecast").slug == "weather-forecast"
    assert find_skill(bundle, "  Weather Forecast ").slug == "weather-forecast"
    assert find_skill(bundle, "WEATHER-FORECAST").slug == "weather-forecast"
    assert find_skill(bundle, "") is None
    assert find_skill(bundle, "something else") is None


# --- rendering: Jinja at read time, plain prose unchanged --------------------


def test_plain_markdown_passes_through():
    skill, _ = validate_skill({"name": "n", "description": "d", "body": "Just prose."})

    async def check(hass):
        assert render_body(hass, skill) == "Just prose."

    with_hass(check)


def test_templates_render_when_the_skill_is_read():
    skill, _ = validate_skill(
        {"name": "Water heater", "description": "d", "body": "The target is {{ 55 + 5 }} degrees."}
    )

    async def check(hass):
        assert render_body(hass, skill) == "The target is 60 degrees."

    with_hass(check)


def test_a_broken_template_raises_to_the_caller():
    from homeassistant.exceptions import TemplateError

    skill, _ = validate_skill({"name": "n", "description": "d", "body": "{{ 1 +"})

    async def check(hass):
        with pytest.raises(TemplateError):
            render_body(hass, skill)

    with_hass(check)


# --- the shape of the storage itself ------------------------------------------


def test_the_only_row_type_is_skill():
    assert SUBENTRY_TYPE_SKILL == "skill"
    assert SUBENTRY_TYPE_SET_LEGACY == "skill_set"


def test_a_current_row_carries_no_grouping_field():
    """`set` is a legacy key; nothing written by this shape should have it."""
    row = make_skill("k1", "Weather Today")
    assert CONF_SET not in row.data
    assert CONF_SKILLS not in row.data


# --- a capability a skill declares -------------------------------------------
#
# Declaring a tool is the one place a skill grants the assistant something to
# call, so the rules here are the permission system: one name per bundle, an
# action that is shaped like an action, and a read-only statement the author
# wrote rather than one we guessed.

TOOL = declared_tool()


def tools_of(*entries):
    specs, errors = validate_tools(list(entries), set())
    return specs, errors


def test_a_skill_without_tools_is_still_a_skill():
    skill, errors = validate_skill(skill_dict("Weather Today"), set())
    assert not errors
    assert skill.tools == []


def test_an_empty_tools_field_declares_nothing():
    """Absent, blank and empty are the same thing: a skill with no capabilities is
    still a skill, and nothing about it is an error."""
    for empty in (None, "", []):
        specs, errors = validate_tools(empty, set())
        assert not errors, empty
        assert specs == []


def test_a_capability_needs_a_name_a_description_and_an_action():
    specs, errors = tools_of({"action": "weather.get_forecasts"})
    assert specs == []
    assert any("'name' is required" in e for e in errors)
    assert any("'description' is required" in e for e in errors)


def test_the_description_is_required_because_the_model_reads_only_it():
    _, errors = tools_of({"name": "Forecast", "action": "weather.get_forecasts"})
    assert any("'description' is required" in e for e in errors)


def test_an_action_is_written_as_domain_dot_action():
    for bad in ("weather", ".get_forecasts", "a.b.c", ""):
        _, errors = tools_of({"name": "x", "description": "d", "action": bad})
        assert any("'action'" in e for e in errors), bad


def test_data_must_be_a_mapping():
    _, errors = tools_of({"name": "x", "description": "d", "action": "weather.get_forecasts", "data": "twice_daily"})
    assert any("'data' must be a mapping" in e for e in errors)


def test_read_only_is_written_by_the_author_and_not_guessed():
    _, errors = tools_of({**TOOL, "read_only": "yes"})
    assert any("'read_only' must be true or false" in e for e in errors)

    spec, errors = tools_of({**TOOL, "read_only": True})
    assert not errors and spec[0].read_only is True


def test_a_tool_that_says_nothing_is_recorded_as_unsafe():
    """Core treats an undeclared tool as writing and destructive; we store the
    absence as False rather than inventing a read."""
    spec, errors = tools_of({"name": "Water the garden", "description": "d", "action": "script.water"})
    assert not errors
    assert spec[0].read_only is False


# A parameter is a field of the action the assistant may fill in. The shape is
# checked here; whether the name is really one of that action's fields is the
# config flow's job, because only it can read the action registry.

def test_a_parameter_needs_a_name_and_a_description():
    _, errors = tools_of({**TOOL, "parameters": [{}]})
    assert any("'name' is required" in e for e in errors)
    assert any("'description' is required" in e for e in errors)


def test_a_parameter_name_is_an_actions_field_name():
    """The model is offered this name and passes it to the action, so anything
    else is a call the action will refuse. Surrounding space is trimmed, as with
    every other stored name."""
    for bad in ("Entity Id", "entity.id", "type of forecast", "_x", "1field"):
        _, errors = tools_of({**TOOL, "parameters": [parameter(bad)]})
        assert any("'name' is not an action field name" in e for e in errors), bad

    specs, errors = tools_of({**TOOL, "parameters": [parameter(" entity_id ")]})
    assert not errors
    assert specs[0].parameters[0].name == "entity_id"


def test_a_parameter_name_is_declared_once():
    _, errors = tools_of(
        {**TOOL, "parameters": [parameter("entity_id"), parameter("entity_id")]}
    )
    assert any("'entity_id' is declared twice" in e for e in errors)


def test_enum_must_be_a_list_of_values():
    for bad in ([], "hourly", ["", "  "]):
        _, errors = tools_of({**TOOL, "parameters": [parameter("type", enum=bad)]})
        assert any("'enum'" in e for e in errors), bad


def test_parameters_must_be_a_list_of_a_few_fields():
    _, errors = tools_of({**TOOL, "parameters": {"entity_id": {}}})
    assert any("'parameters' must be a list" in e for e in errors)

    too_many = [parameter(f"field_{n}") for n in range(7)]
    _, errors = tools_of({**TOOL, "parameters": too_many})
    assert any("over" in e and "parameters" in e for e in errors)


def test_a_field_cannot_be_both_offered_and_pinned():
    """Silently throwing away the model's value is a bug the author should see at
    save time, not a precedence rule."""
    _, errors = tools_of(
        {
            **TOOL,
            "data": {"entity_id": "weather.khky"},
            "parameters": [parameter("entity_id")],
        }
    )
    assert any("'entity_id' is both a parameter and pinned" in e for e in errors)


def test_a_parameter_stored_as_a_record_is_read_back():
    entry = declared_tool(
        name="Forecast",
        action="weather.get_forecasts",
        data={},
        parameters=[parameter("type", enum=["hourly", "twice_daily"])],
    )
    _, read_errors = validate_tools(entry["parameters"], set())
    assert read_errors  # a bare parameter list is not a tool list
    specs, errors = tools_of(entry)
    assert not errors
    assert specs[0].parameters[0].name == "type"
    assert specs[0].parameters[0].enum == ["hourly", "twice_daily"]
    assert specs[0].parameters[0].required is True


def tools_must_be_a_list():
    _, errors = validate_tools({"name": "x"}, set())
    assert errors and "must be a list" in errors[0]
    _, errors = validate_tools("weather.get_forecasts", set())
    assert errors and "must be a list" in errors[0]


def test_a_bundle_cannot_have_many_capabilities():
    from ha_assist_skills.const import MAX_TOOLS_PER_SKILL

    entries = [
        declared_tool(name=f"Cap {i}", action=f"example.service_{i}")
        for i in range(MAX_TOOLS_PER_SKILL + 1)
    ]
    _, errors = tools_of(*entries)
    assert any("more than" in e for e in errors)


def test_two_tools_with_the_same_name_are_one_name():
    _, errors = tools_of(TOOL, declared_tool(name="forecast today"))
    assert any("forecast-today" in e and "already a tool" in e for e in errors)


def test_a_capability_name_is_taken_across_the_whole_bundle():
    """Reading a bundle enforces the same rule the form does: the second row is
    dropped with an error naming the name, and the first keeps it."""
    rows = [
        make_skill("k1", "Weather today", tools=[TOOL]),
        make_skill("k2", "Tomorrow", tools=[declared_tool(name="forecast today")]),
    ]
    bundle, errors = parse_bundle("Weather", [skill_record(r) for r in rows])
    assert any("already a tool" in e for e in errors)
    assert any("Tomorrow" in e for e in errors)
    assert [t.slug for t in bundle.skills[0].tools] == ["forecast-today"]
    # A row that claims a name it does not have is not a valid skill, so it is
    # dropped rather than offered with its tools missing — the same rule any other
    # invalid field follows.
    assert len(bundle.skills) == 1


def test_a_capability_reaches_the_assistant_with_its_authored_fields():
    row = make_skill("k1", "Weather today", tools=[TOOL])
    bundle, errors = parse_bundle("Weather", [skill_record(row)])
    assert not errors
    spec = bundle.skills[0].tools[0]
    assert spec.action == "weather.get_forecasts"
    assert spec.data == {"type": "twice_daily"}


def test_all_tools_lists_the_bundle_in_declaration_order():
    rows = [
        make_skill("k1", "Weather today", tools=[TOOL]),
        make_skill("k2", "Severe weather", tools=[declared_tool(name="Open the shutters", action="cover.open_cover")]),
    ]
    bundle, errors = parse_bundle("Weather", [skill_record(r) for r in rows])
    assert not errors
    assert [t.slug for t in all_tools(bundle)] == ["forecast-today", "open-the-shutters"]


def test_the_index_mentions_tools_only_when_some_skill_declares_one():
    plain = parse_bundle("Weather", [skill_record(make_skill("k1", "Weather today"))])[0]
    assert "tools" not in index_text(plain).lower()

    declared = parse_bundle(
        "Weather", [skill_record(make_skill("k1", "Weather today", tools=[TOOL]))]
    )[0]
    assert "declare tools" in index_text(declared).lower()


def test_a_name_is_occupied_even_by_a_row_that_is_not_valid():
    """A half-written tool still owns its name, so a broken row cannot make that
    name look free to a second skill."""
    broken = make_skill(
        "k1", "Weather today", tools=[{"name": "Forecast today"}]
    )
    owners = tool_owners([skill_record(broken)])
    assert owners == {"forecast-today": "Weather today"}


def test_tool_owners_reports_the_first_skill_as_the_owner():
    rows = [
        make_skill("k1", "Weather today", tools=[TOOL]),
        make_skill("k2", "Tomorrow", tools=[declared_tool(name="forecast today")]),
    ]
    assert tool_owners([skill_record(r) for r in rows]) == {"forecast-today": "Weather today"}
