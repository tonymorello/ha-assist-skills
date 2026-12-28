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
    make_skill,
    replace_row,
    skill_dict,
    weather_entry,
    with_hass,
)

from ha_assist_skills.const import (
    CONF_ACTIONS,
    CONF_NAME,
    CONF_TOOLS_LEGACY,
    CONF_SET,
    CONF_SKILLS,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    MAX_TOOL_NOTE,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)
from ha_assist_skills.model import (
    Grant,
    declaration_key,
    grants_of_row,
    tool_owners,
    all_actions,
    find_skill,
    is_action,
    normalize_tool_name,
    offered_name,
    offered_title,
    index_text,
    parse_bundle,
    plan_migration,
    render_body,
    skill_record,
    skills_of,
    slug_for,
    tool_name,
    stored_slug,
    validate_skill,
    validate_grants,
)


# --- the identifier a name becomes -------------------------------------------


def test_the_two_identifier_shapes_are_deliberately_different():
    """A skill is kebab-case, a callable keeps underscores, so a model can tell a
    procedure it should read from an action it can call without looking anything up.
    """
    assert slug_for("Weather Forecast Ops") == "weather-forecast-ops"
    assert tool_name("weather.get_forecasts") == "weather__get_forecasts"
    assert "_" not in slug_for("Weather Forecast Ops")
    assert "-" not in tool_name("weather.get_forecasts")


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


def test_a_grant_is_listed_under_the_skill_that_grants_it():
    """Printed above the skill list, a tool name reads as another skill — and it
    names no procedure that decides when to call it."""
    bundle, errors = parse_bundle(
        "House",
        skills_of(
            [
                make_skill("k1", "Weather Today", description="asked about weather", body="b", actions=[WEATHER_ACTION]),
                make_skill("k2", "Clean Up", description="asked about tidying", body="b2"),
            ]
        ),
    )
    assert not errors
    lines = index_text(bundle).split("\n")

    at = lines.index("- weather-today: asked about weather")
    assert lines[at + 1] == "  Calls: weather__get_forecasts"
    # the skill that grants nothing gets no Calls line, and comes after
    assert lines.index("- clean-up: asked about tidying") > at + 1
    assert sum(1 for l in lines if l.startswith("  Calls:")) == 1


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


# --- the actions a skill grants ----------------------------------------------
#
# A grant is an action id and nothing else: no name, no description, no parameter
# list. The rules here are therefore few, and they are the ones that keep an
# assistant from being offered the same tool twice or told to call something that
# cannot be a tool. Whether the action exists is the registry's to say, and the
# config flow asks it.

WEATHER_ACTION = "weather.get_forecasts"


def granted(*items, owners=None):
    return validate_grants(list(items), owners)


def test_a_skill_with_no_grants_is_still_a_skill():
    """Most procedures need nothing of their own: the assistant already reaches the
    entities it is allowed to see."""
    skill, errors = validate_skill(skill_dict("Weather Today"), set())
    assert not errors
    assert skill.grants == []


def test_no_grants_in_any_shape_is_nothing_granted():
    for raw in (None, [], "", [""]):
        grants, refused = validate_grants(raw)
        assert grants == []
        assert all(why for why in refused.values()) or not raw


def test_an_action_id_is_accepted_as_written():
    grants, refused = granted(WEATHER_ACTION)
    assert [g.action for g in grants] == [WEATHER_ACTION]
    assert not refused


def test_what_was_filled_in_while_picking_is_kept():
    """The capability editor hands back the action plus whatever was filled in.
    Filling one in is the author deciding it, so it is kept and pinned."""
    grants, refused = granted(
        {"action": WEATHER_ACTION, "data": {"type": "hourly"}, "target": {"entity_id": "weather.khky"}}
    )
    assert grants == [
        Grant(action=WEATHER_ACTION, data={"type": "hourly"}, target={"entity_id": "weather.khky"})
    ]
    assert not refused


def test_a_blank_field_stays_blank():
    grants, _ = granted({"action": WEATHER_ACTION})
    assert grants[0].data == {}
    assert grants[0].target == {}


def test_the_editors_own_shape_is_what_a_row_is_written_with():
    """Re-opening a skill shows what was chosen, so a grant writes itself back in
    the shape the editor reads."""
    grant = Grant(WEATHER_ACTION, {"type": "hourly"}, {"entity_id": "weather.khky"})
    assert grant.as_config() == {
        "action": WEATHER_ACTION,
        "data": {"type": "hourly"},
        "target": {"entity_id": "weather.khky"},
    }
    assert Grant(WEATHER_ACTION).as_config() == {"action": WEATHER_ACTION}


def test_the_authors_rename_and_note_are_kept_and_the_rest_of_the_block_noise_is_not():
    """`alias` and `note` are the row's Rename and Add note: the author wrote
    them, the row must show them again, and the tool is built from them.
    `enabled` and `response_variable` remain noise about script mechanics."""
    grants, _ = granted(
        {
            "action": WEATHER_ACTION,
            "alias": "forecast",
            "note": "for the morning",
            "enabled": False,
            "response_variable": "fx",
        }
    )
    assert grants[0].as_config() == {
        "action": WEATHER_ACTION,
        "alias": "forecast",
        "note": "for the morning",
    }


def test_a_rename_that_is_not_a_name_falls_back_to_the_derived_one():
    """Reading is forgiving where saving refused: a stored name a provider could
    not accept offers the derived name rather than nothing."""
    named = Grant(WEATHER_ACTION, alias="Get me the weather!")
    unnamed = Grant(WEATHER_ACTION)
    long_name = Grant(WEATHER_ACTION, alias="x" * 65)
    assert offered_name(named) == "weather__get_forecasts"
    assert offered_name(unnamed) == "weather__get_forecasts"
    assert offered_name(long_name) == "weather__get_forecasts"
    assert offered_name(Grant(WEATHER_ACTION, alias="get_weather_forecast")) == (
        "get_weather_forecast"
    )
    assert offered_title(named) == "Get Forecasts"
    assert offered_title(Grant(WEATHER_ACTION, alias="get_weather_forecast")) == (
        "Get Weather Forecast"
    )


def test_a_mixed_case_name_is_offered_lowercase():
    """Case is corrected, not refused: the offered name is lowercase text, the
    title still reads as words. The save applies the same normalisation, so
    row, offer, and procedure agree."""
    assert normalize_tool_name("MyTool") == "mytool"
    assert offered_name(Grant(WEATHER_ACTION, alias="MyTool")) == "mytool"
    assert offered_title(Grant(WEATHER_ACTION, alias="My_Tool")) == "My Tool"


def test_a_note_over_the_limit_is_refused_by_name():
    grants, refused = granted(
        {"action": WEATHER_ACTION, "note": "n" * (MAX_TOOL_NOTE + 1)}
    )
    assert not grants
    assert refused[WEATHER_ACTION].startswith("its note is over")


def test_a_row_written_before_targets_were_kept_still_reads():
    """Rows hold bare ids from before values were kept; both shapes parse."""
    assert grants_of_row([WEATHER_ACTION]) == [Grant(WEATHER_ACTION)]
    assert grants_of_row([{"action": WEATHER_ACTION, "target": {"entity_id": "weather.khky"}}]) == [
        Grant(WEATHER_ACTION, {}, {"entity_id": "weather.khky"})
    ]
    assert grants_of_row(["not-an-action", 7, {"target": {"entity_id": "weather.khky"}}]) == []


def test_text_that_is_not_an_action_id_is_refused():
    for bad in ("weather", "weather get forecasts", "get_forecasts", "Weather.get", "weather.get_forecasts.extra", ""):
        grants, refused = granted(bad)
        assert grants == []
        assert bad in refused or repr(bad) in refused


def test_the_shape_rules_are_only_about_the_id():
    assert is_action("light.turn_on")
    assert is_action("my_domain.my_action_2")
    assert not is_action("light")
    assert not is_action(".turn_on")
    assert not is_action("LIGHT.turn_on")
    assert not is_action("light.turn.on")


def test_a_value_that_is_not_text_is_refused():
    grants, refused = granted(7)
    assert grants == []
    assert "7" in refused


def test_the_same_action_picked_twice_grants_one_tool():
    grants, refused = granted(WEATHER_ACTION, WEATHER_ACTION)
    assert [g.action for g in grants] == [WEATHER_ACTION]
    assert not refused


def test_a_second_skill_redeclaring_the_same_tool_shares_it():
    """Same action, same parameters, same name: not a collision but a
    redeclaration — modular skills sharing one capability. The grant is kept in
    this row as written, so deleting either skill leaves the other's copy."""
    same = declaration_key(Grant(WEATHER_ACTION))
    ids, refused = granted(
        WEATHER_ACTION, owners={offered_name(Grant(WEATHER_ACTION)): (same, "Morning Round")}
    )
    assert [g.action for g in ids] == [WEATHER_ACTION]
    assert not refused


def test_a_name_claimed_with_a_different_tool_is_refused():
    """One name means one tool: same name with different fixed parameters is a
    collision, and the message names who owns the name."""
    other = declaration_key(Grant(WEATHER_ACTION))
    ids, refused = granted(
        {"action": WEATHER_ACTION, "data": {"type": "hourly"}},
        owners={offered_name(Grant(WEATHER_ACTION)): (other, "Morning Round")},
    )
    assert ids == []
    assert refused[WEATHER_ACTION].startswith("already offered by 'Morning Round'")


def test_a_skill_grants_at_most_the_stated_number():
    """Every grant is a tool in every prompt the bundle is enabled for."""
    from ha_assist_skills.const import MAX_ACTIONS_PER_SKILL

    ids, refused = granted(*[f"example.action_{n}" for n in range(MAX_ACTIONS_PER_SKILL + 2)])
    assert len(ids) == MAX_ACTIONS_PER_SKILL
    assert "at most" in refused[f"example.action_{MAX_ACTIONS_PER_SKILL}"]


def test_a_half_written_row_contributes_no_owner():
    """A row that cannot be read names nothing: an unreadable row must not
    occupy a tool name, and valid rows still contribute theirs."""
    records = [
        skill_record(make_skill("k1", "Morning Round", actions=[WEATHER_ACTION])),
        skill_record(make_skill("k2", "Severe weather", actions=["light.turn_on"])),
        skill_record(make_skill("k3", "Broken", actions=["not-an-action", 7])),
    ]
    assert tool_owners(records) == {
        "weather__get_forecasts": (declaration_key(Grant(WEATHER_ACTION)), "Morning Round"),
        "light__turn_on": (declaration_key(Grant("light.turn_on")), "Severe weather"),
    }


def test_a_granted_action_is_recorded_on_the_row_it_belongs_to():
    row = make_skill("k1", "Weather Today", actions=[WEATHER_ACTION])
    record = skill_record(row)
    assert record[CONF_ACTIONS] == [WEATHER_ACTION]


def test_a_skill_gathers_the_actions_it_grants():
    skill, errors = validate_skill(
        {
            "name": "Weather Today",
            "description": "Use when the user asks about this.",
            "body": "# Procedure\nDo the thing.",
            "actions": [WEATHER_ACTION],
        },
        set(),
    )
    assert not errors
    assert [g.action for g in skill.grants] == [WEATHER_ACTION]


def test_a_skill_refuses_a_name_that_means_another_tool():
    """A redeclaration of the same tool is sharing (see validate_grants); the
    refusal here is the same name with a different declaration — the bundle
    message names the skill that owns the name."""
    _, errors = validate_skill(
        {
            "name": "Weather Today",
            "description": "Use when the user asks about this.",
            "body": "# Procedure\nDo the thing.",
            "actions": [{"action": WEATHER_ACTION, "data": {"type": "hourly"}}],
        },
        set(),
        {"weather__get_forecasts": (declaration_key(Grant(WEATHER_ACTION)), "Morning Round")},
    )
    assert any(WEATHER_ACTION in e and "Morning Round" in e for e in errors)


def test_the_bundle_grants_each_action_once_in_row_order():
    bundle, errors = parse_bundle(
        "Weather",
        [
            skill_record(make_skill("k1", "Weather today", actions=[WEATHER_ACTION])),
            skill_record(make_skill("k2", "Severe weather", actions=["light.turn_on"])),
        ],
    )
    assert not errors
    assert all_actions(bundle) == [WEATHER_ACTION, "light.turn_on"]


def test_two_stored_rows_redeclaring_one_tool_load_and_offer_once():
    """A row written by hand, or edited before this rule existed: modular
    sharing. Both rows load, the tool is offered once, and either row can be
    deleted with the other's copy still standing."""
    bundle, errors = parse_bundle(
        "Weather",
        [
            skill_record(make_skill("k1", "Morning Round", actions=[WEATHER_ACTION])),
            skill_record(make_skill("k2", "Weather today", actions=[WEATHER_ACTION])),
        ],
    )
    assert not errors
    assert all_actions(bundle) == [WEATHER_ACTION]
    assert [s.name for s in bundle.skills] == ["Morning Round", "Weather today"]


def test_the_index_tells_the_assistant_the_grants_are_called_by_their_own_names():
    """A procedure that says `weather.get_forecasts` has to match what the tool
    list says, or the model is offered a name it will never reach."""
    bundle, errors = parse_bundle(
        "Weather",
        [skill_record(make_skill("k1", "Weather today", actions=[WEATHER_ACTION]))],
    )
    assert not errors
    index = index_text(bundle)
    assert "weather__get_forecasts" in index


def test_a_row_written_by_the_previous_shape_loses_its_declaration():
    """The version before this one stored a `tools` list of authored declarations.
    Nothing reads that key now, so migration strips it rather than leaving a key
    that means nothing; the procedure survives, and the action is picked again on
    the capability step if it is still wanted."""
    legacy = replace_row(
        make_skill("k1", "Weather Today", slug="weather-today"),
        **{CONF_TOOLS_LEGACY: [{"name": "Forecast today", "action": WEATHER_ACTION}]},
    )
    plan = plan_migration(_Entry([legacy, make_skill("k2", "Clean")]))
    assert plan.strip == ["k1"]
    assert set(dict(legacy.data)) == {"slug", "description", "body", CONF_TOOLS_LEGACY}


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__])
