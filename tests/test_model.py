"""The stored shape: validation, the index, and resolving a skill by reference.

No Home Assistant runtime here except where Jinja is involved: the model is plain
data on purpose, so its rules are testable without a core.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from conftest import make_set, skill_dict

from ha_assist_skills.const import MAX_SET_DESCRIPTION, MAX_SKILL_DESCRIPTION, SUBENTRY_TYPE_SET
from ha_assist_skills.model import (
    find_skill,
    index_text,
    parse_set,
    render_body,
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
    subentry = make_set(
        "s1",
        skills=[
            skill_dict("Weather Forecast"),
            {"name": "Broken", "description": ""},  # no description, no body
            "not even a mapping",
        ],
    )
    skill_set, errors = parse_set(subentry)
    assert [s.slug for s in skill_set.skills] == ["weather-forecast"]
    # Each bad skill is named once per problem it has, so the human can fix it.
    assert len(errors) == 3
    assert any("Broken" in e for e in errors)
    assert any("not even a mapping" in e for e in errors)


def test_parse_set_survives_a_missing_or_wrong_skills_key():
    for value in (None, {"not": "a list"}, "a string"):
        subentry = make_set("s1")
        if value is None:
            subentry.data.pop("skills")
        else:
            subentry.data["skills"] = value
        skill_set, errors = parse_set(subentry)
        assert skill_set.skills == []
        if value is not None:
            assert errors


def test_oversized_set_description_is_dropped_with_a_warning():
    subentry = make_set("s1", description="x" * (MAX_SET_DESCRIPTION + 1))
    skill_set, errors = parse_set(subentry)
    assert skill_set.description == ""
    assert any("without it" in e for e in errors)
    assert skill_set.title == "Weather"


# --- the index: names and descriptions, never bodies -------------------------


def test_index_names_skills_and_omits_bodies():
    subentry = make_set(
        "s1",
        title="Weather",
        description="Anything about weather or forecasts.",
        skills=[
            skill_dict(
                "Weather Forecast",
                description="Use when asked about current weather.",
                body="A long procedure that must not reach the prompt.",
            )
        ],
    )
    skill_set, _ = parse_set(subentry)
    index = index_text(skill_set)

    assert index.startswith("## Skills: Weather")
    assert "Anything about weather or forecasts." in index
    assert "- weather-forecast: Use when asked about current weather." in index
    assert "must not reach the prompt" not in index
    assert "skill reader tool" in index  # how the assistant is told to read it


def test_empty_set_says_so_instead_of_offering_nothing():
    skill_set, _ = parse_set(make_set("s1", title="Kitchen"))
    index = index_text(skill_set)
    assert "## Skills: Kitchen" in index
    assert "no skills yet" in index


# --- resolving a reference ---------------------------------------------------


def test_find_skill_by_slug_then_by_name():
    subentry = make_set("s1", skills=[skill_dict("Weather Forecast", description="d", body="b")])
    skill_set, _ = parse_set(subentry)
    assert find_skill(skill_set, "weather-forecast").slug == "weather-forecast"
    assert find_skill(skill_set, "  Weather Forecast ").slug == "weather-forecast"
    assert find_skill(skill_set, "WEATHER-FORECAST").slug == "weather-forecast"
    assert find_skill(skill_set, "") is None
    assert find_skill(skill_set, "something else") is None


# --- rendering: Jinja at read time, plain prose unchanged --------------------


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


def test_subentry_type_matches_the_flow_registration():
    assert SUBENTRY_TYPE_SET == "skill_set"
