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
    CONF_NAME,
    CONF_SET,
    CONF_SKILLS,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)
from ha_assist_skills.model import (
    find_skill,
    index_text,
    parse_bundle,
    plan_migration,
    render_body,
    skill_record,
    skills_of,
    slug_for,
    stored_slug,
    validate_skill,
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
