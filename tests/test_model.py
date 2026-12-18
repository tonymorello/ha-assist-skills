"""The stored shape: validation, gathering rows, the index, resolving a reference.

No Home Assistant runtime here except where Jinja is involved: the model is plain
data on purpose, so its rules are testable without a core.
"""

from __future__ import annotations

import pytest
from conftest import (  # noqa: F401
    make_set,
    make_skill,
    replace_row,
    skill_dict,
    weather_entry,
    with_hass,
)

from ha_assist_skills.const import (
    CONF_NAME,
    MAX_SET_DESCRIPTION,
    MAX_SKILL_DESCRIPTION,
    SUBENTRY_TYPE_SET,
)
from ha_assist_skills.model import (
    find_skill,
    index_text,
    orphan_skill_ids,
    parse_set,
    plan_migration,
    render_body,
    sets_of,
    skill_record,
    skills_for_set,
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
    row = make_skill("k1", "s1", "Weather Forecast", description="d", body="b")
    record = skill_record(row)
    assert record["name"] == "Weather Forecast"
    assert record["set"] == "s1"
    assert stored_slug(record) == "weather-forecast"


def test_a_row_without_a_title_falls_back_to_the_stored_name():
    row = replace_row(make_skill("k1", "s1", "Ignored"), title="", **{CONF_NAME: "From Data"})
    assert skill_record(row)["name"] == "From Data"


def test_sets_of_and_skills_for_set_only_read_their_own_type():
    entry_sets = sets_of(
        [
            make_set("s1"),
            make_skill("k1", "s1", "One"),
            make_skill("k2", "s2", "Orphan"),
        ]
    )
    assert list(entry_sets) == ["s1"]
    # skills_for_set filters by the set it is asked about: a row pointing at a
    # removed set belongs to nobody.
    found = skills_for_set(
        [
            make_skill("k1", "s1", "One"),
            make_skill("k2", "s2", "Two"),
            make_set("s1"),
        ],
        "s1",
    )
    assert [r["name"] for r in found] == ["One"]


def test_orphan_skill_ids_names_rows_whose_set_is_gone():
    rows = [
        make_set("s1"),
        make_skill("k1", "s1", "Kept"),
        make_skill("k2", "gone", "Orphan"),
        make_skill("k3", "", "Orphan without a set"),
    ]
    assert orphan_skill_ids(rows) == ["k2", "k3"]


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


def test_body_is_required():
    skill, errors = validate_skill({"name": "Weather", "description": "Use it.", "body": "   "})
    assert skill is None
    assert any("body" in e for e in errors)


def test_duplicate_slug_is_refused():
    _, errors = validate_skill(
        {"name": "Weather", "description": "Use it.", "body": "do it"}, taken={"weather"}
    )
    assert any("already a skill" in e for e in errors)


def test_a_non_mapping_is_reported_not_raised():
    skill, errors = validate_skill("just a string")
    assert skill is None
    assert errors == ["the skill is not a mapping"]


# --- reading a set: bad skills are skipped and named -------------------------


def test_parse_set_keeps_the_good_skills_and_reports_the_bad():
    skill_set, errors = parse_set(
        make_set("s1"),
        [
            skill_dict("Weather Forecast"),
            {"name": "Broken", "description": ""},  # no description, no body
            "not even a mapping",
        ],
    )
    assert [s.slug for s in skill_set.skills] == ["weather-forecast"]
    # Each bad skill is named once per problem it has, so the human can fix it.
    assert len(errors) == 3
    assert any("Broken" in e for e in errors)
    assert any("not even a mapping" in e for e in errors)


def test_parse_set_with_no_rows_is_an_empty_set_not_an_error():
    skill_set, errors = parse_set(make_set("s1"), [])
    assert skill_set.skills == []
    assert errors == []


def test_oversized_set_description_is_dropped_with_a_warning():
    subentry = make_set("s1", description="x" * (MAX_SET_DESCRIPTION + 1))
    skill_set, errors = parse_set(subentry, [])
    assert skill_set.description == ""
    assert any("without it" in e for e in errors)
    assert skill_set.title == "Weather"


# --- moving the old stored skills into rows ------------------------------------


def test_migration_turns_stored_skills_into_rows():
    entry = _Entry(
        [
            make_set(
                "s1",
                legacy_skills=[
                    skill_dict("Weather Today", body="Read today."),
                    skill_dict("Tomorrow", body="Read tomorrow."),
                ],
            )
        ]
    )
    to_create, to_clean = plan_migration(entry)
    assert [item["title"] for item in to_create] == ["Weather Today", "Tomorrow"]
    assert all(item["data"]["set"] == "s1" for item in to_create)
    assert all(item["data"]["slug"] for item in to_create)
    # Every skill moved, so the old field is cleared.
    assert to_clean == ["s1"]


def test_migration_leaves_a_set_with_a_broken_skill_alone():
    entry = _Entry(
        [
            make_set(
                "s1",
                legacy_skills=[skill_dict("Good", body="do it"), {"name": "", "body": ""}],
            )
        ]
    )
    to_create, to_clean = plan_migration(entry)
    # Half-migrating would store "Good" twice, so nothing moves until a human
    # fixes the broken one.
    assert to_create == []
    assert to_clean == []


def test_migration_does_not_duplicate_a_slug_that_already_has_a_row():
    entry = _Entry(
        [
            make_set("s1", legacy_skills=[skill_dict("Weather Today", body="Read today.")]),
            make_skill("k1", "s1", "Weather Today", body="Already a row."),
        ]
    )
    to_create, to_clean = plan_migration(entry)
    assert to_create == []
    assert to_clean == []


class _Entry:
    """A config entry-shaped stand-in for the migration planner."""

    entry_id = "entry-1"

    def __init__(self, rows) -> None:
        self.subentries = {row.subentry_id: row for row in rows}


# --- the index: names and descriptions, never bodies -------------------------


def test_index_names_skills_and_omits_bodies():
    rows = [
        make_set("s1", title="Weather", description="Anything about weather or forecasts."),
        make_skill(
            "k1",
            "s1",
            "Weather Forecast",
            description="Use when asked about current weather.",
            body="A long procedure that must not reach the prompt.",
        ),
    ]
    skill_set, _ = parse_set(rows[0], skills_for_set(rows, "s1"))
    index = index_text(skill_set)

    assert index.startswith("## Skills: Weather")
    assert "Anything about weather or forecasts." in index
    assert "- weather-forecast: Use when asked about current weather." in index
    assert "must not reach the prompt" not in index
    assert "skill reader tool" in index  # how the assistant is told to read it


def test_empty_set_says_so_instead_of_offering_nothing():
    row = make_set("s1", title="Kitchen")
    skill_set, _ = parse_set(row, skills_for_set([row], "s1"))
    index = index_text(skill_set)
    assert "## Skills: Kitchen" in index
    assert "no skills yet" in index


# --- resolving a reference ---------------------------------------------------


def test_find_skill_by_slug_then_by_name():
    rows = [make_set("s1"), make_skill("k1", "s1", "Weather Forecast", description="d", body="b")]
    skill_set, _ = parse_set(rows[0], skills_for_set(rows, "s1"))
    assert find_skill(skill_set, "weather-forecast").slug == "weather-forecast"
    assert find_skill(skill_set, "  Weather Forecast ").slug == "weather-forecast"
    assert find_skill(skill_set, "WEATHER-FORECAST").slug == "weather-forecast"
    assert find_skill(skill_set, "") is None
    assert find_skill(skill_set, "something else") is None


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


def test_subentry_types_match_the_flow_registration():
    assert SUBENTRY_TYPE_SET == "skill_set"


def test_a_row_read_as_core_reads_it_is_not_an_orphan():
    """The live symptom (VM106, 2026-12-18): a skill added from the UI vanished.

    A `ConfigSubentry` holds its data as a `MappingProxyType`, which is a
    `Mapping` but not a `dict`. Reading rows through `isinstance(data, dict)`
    made every row look empty, and a skill row with no visible set is exactly
    what housekeeping deletes. The fixture wraps row data the way core does, so
    this fails if any read goes back to assuming a dict.
    """
    from types import MappingProxyType

    from ha_assist_skills.model import orphan_skill_ids, skills_for_set

    entry = weather_entry()
    assert isinstance(entry.subentries["skill-a"].data, MappingProxyType)
    assert orphan_skill_ids(entry.subentries.values()) == []
    assert len(skills_for_set(entry.subentries.values(), "set-1")) == 2
