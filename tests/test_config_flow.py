"""The form schemas, checked the way the frontend receives them.

Home Assistant serializes a flow's `data_schema` with probatio's field codec
before sending it to the browser (`helpers/data_entry_flow.py`), and a construct
with no field form fails the request rather than the flow — the shape of the
500 "unable to serialize schema" that ha-assist-memory hit with a validator
chain. So the schemas are serialized here, exactly as core does, before anyone
opens the dialog.

The step logic itself — refusal reasons, prefilled edits, moving a skill between
sets — needs the real config-entry machinery; it is exercised on Britannia.
"""

from __future__ import annotations

import probatio
import pytest
import voluptuous as vol
from conftest import make_set, make_skill, skill_dict, with_hass

from homeassistant.helpers import config_validation as cv

from ha_assist_skills.config_flow import (
    AssistSkillsConfigFlow,
    _SET_SCHEMA,
    _set_choices,
    _skill_schema,
)
from ha_assist_skills.model import stored_slug

CHOICES = [{"value": "s1", "label": "Weather"}]


def as_the_frontend_sees(schema) -> list:
    """The exact call core makes when it sends a flow form to the browser."""
    serialized = probatio.to_field_list(schema, custom_serializer=cv.custom_serializer)
    assert isinstance(serialized, list)
    return serialized


def validate_through_the_field(schema, value):
    """Validate like a flow step does: with a hass in the running context.

    ``cv.template`` (what the template field runs) refuses to validate without
    one, so a bare synchronous schema call is not the same thing the dialog does.
    """

    async def _validate(hass):
        return schema(value)

    return with_hass(_validate)


# --- what the integration page offers ----------------------------------------


def test_both_kinds_of_row_are_offered_as_subentry_types():
    """The two buttons on the integration page come from this mapping. Register
    one type and the other has no way to exist."""
    types = AssistSkillsConfigFlow.async_get_supported_subentry_types(object())
    assert sorted(types) == ["skill", "skill_set"]


# --- the set form ------------------------------------------------------------


def test_the_set_form_serializes():
    fields = as_the_frontend_sees(_SET_SCHEMA)
    names = [f["name"] for f in fields]
    assert names == ["set_name", "description"]
    assert fields[0]["required"] is True  # a set without a name is nothing
    assert fields[1]["required"] is False


# --- the skill form ----------------------------------------------------------


def test_the_skill_form_names_its_set_and_edits_the_body_as_a_template():
    fields = as_the_frontend_sees(_skill_schema(CHOICES))
    assert [f["name"] for f in fields] == ["set", "name", "description", "body"]
    assert all(f["required"] is True for f in fields)

    # A skill belongs to exactly one set, chosen from the ones that exist: an
    # empty list here would be a form that can never be submitted correctly.
    select = fields[0]["selector"]["select"]
    assert select["options"] == CHOICES
    assert select["multiple"] is False

    # The procedure is edited as a template, not a plain textarea: the frontend's
    # template editor completes entity ids and validates the Jinja while typing,
    # which is the only editor in 2026.12 that knows about entities.
    assert fields[2]["type"] == "string"
    assert fields[3]["selector"]["template"] == {}


def test_the_body_field_accepts_markdown_that_happens_to_contain_jinja():
    """A skill body is markdown with optional templates — the field must allow both."""
    body = (
        "# Weather today\n\n"
        "Call weather.get_forecasts.\n\n"
        "Sun state: {{ states('sun.sun') }}\n"
    )
    result = validate_through_the_field(
        _skill_schema(CHOICES),
        {"set": "s1", "name": "N", "description": "d", "body": body},
    )
    # What comes back is the template's own text: Home Assistant's Template
    # strips around it (helpers/template/__init__.py), so a procedure keeps its
    # inner blank lines and loses surrounding ones. Content survives; padding
    # never mattered.
    assert result["body"] == body.strip()


def test_the_body_field_refuses_jinja_that_cannot_parse():
    """Broken Jinja is caught on the way in, not on the first turn that reads it."""
    with pytest.raises(vol.Invalid):
        validate_through_the_field(
            _skill_schema(CHOICES),
            {"set": "s1", "name": "N", "description": "d", "body": "{{ ('x'"},
        )


def test_the_field_codec_has_no_field_form_for_a_bare_callable():
    """Why limits are enforced in the step and nothing but bare types is in a schema.

    Core's flow forms are serialized with probatio's field codec before the
    browser sees them; a construct with no field form fails the whole request,
    which is the 500 ha-assist-memory took from a validator chain. Whether a
    chain serializes depends on which marker set the schema was built from
    (probatio's native markers render ``lengthMax``, the vol-compat shim does
    not), so this asserts only the case that fails under both: a bare callable.
    """
    broken = vol.Schema({vol.Required("description"): (lambda value: value)})
    with pytest.raises(ValueError) as err:
        as_the_frontend_sees(broken)
    assert "unable to serialize" in str(err.value).lower()


# --- the set picker in the skill form ----------------------------------------


def test_the_picker_offers_set_ids_labelled_by_title_in_a_stable_order():
    entry = object.__new__(type("E", (), {}))
    entry.subentries = {
        "s2": make_skill("s2", "x", "Not a set"),
        "s1": make_set("s1", title="weather"),
        "s3": make_set("s3", title="Paper Machine"),
    }
    assert _set_choices(entry) == [
        {"value": "s3", "label": "Paper Machine"},
        {"value": "s1", "label": "weather"},
    ]


def test_the_picker_is_empty_when_there_is_no_set_to_choose():
    entry = object.__new__(type("E", (), {}))
    entry.subentries = {}
    assert _set_choices(entry) == []


def test_reading_a_stored_slug_is_the_same_derivation_the_form_uses():
    """The identifier the flow stores is the one the reader resolves."""
    assert stored_slug(skill_dict("Weather Forecast")) == "weather-forecast"
