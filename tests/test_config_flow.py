"""The form schemas, checked the way the frontend receives them.

Home Assistant serializes a flow's `data_schema` with probatio's field codec
before sending it to the browser (`helpers/data_entry_flow.py`), and a construct
with no field form fails the request rather than the flow — the shape of the
500 "unable to serialize schema" that ha-assist-memory hit with a validator
chain. So the schemas are serialized here, exactly as core does, before anyone
opens the dialog.

The step logic itself — refusals, prefilled edits — needs the config-entry
machinery and is exercised in test_flow_steps.py.
"""

from __future__ import annotations

import probatio
import pytest
import voluptuous as vol
from conftest import skill_dict, with_hass

from homeassistant.helpers import config_validation as cv

from ha_assist_skills.config_flow import (
    AssistSkillsConfigFlow,
    _BUNDLE_SCHEMA,
    _SKILL_SCHEMA,
    _skill_schema,
)
from ha_assist_skills.model import stored_slug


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


def test_only_one_kind_of_row_is_offered():
    """The buttons on the integration page come from this mapping. A second type
    would be a second thing to explain, and the config entry is already the
    group."""
    types = AssistSkillsConfigFlow.async_get_supported_subentry_types(object())
    assert list(types) == ["skill"]


# --- the bundle form ---------------------------------------------------------


def test_the_bundle_form_asks_for_one_name():
    fields = as_the_frontend_sees(_BUNDLE_SCHEMA)
    names = [f["name"] for f in fields]
    assert names == ["bundle_name"]
    assert fields[0]["required"] is True  # a bundle without a name has no label


# --- the skill form ----------------------------------------------------------


def test_the_mirror_section_serializes_as_a_closed_box():
    """The dialog receives the mirror as an expandable carrying no fields:
    a heading and its description are all it has to render."""
    fields = as_the_frontend_sees(_skill_schema(["get_weather_now"]))
    mirror = next(f for f in fields if f["name"] == "available")
    assert mirror["type"] == "expandable"
    assert mirror["expanded"] is False
    assert mirror["schema"] == []


def test_the_skill_form_has_its_three_fields_and_a_collapsed_box():
    """One screen: what the skill says, and the grants behind an expandable box.

    The box is collapsed by default — capabilities are the author's last
    decision, not the first thing the dialog shows.
    """
    fields = as_the_frontend_sees(_SKILL_SCHEMA)
    assert [f["name"] for f in fields] == ["name", "description", "body", "capabilities"]
    assert [f["required"] for f in fields[:3]] == [True, True, True]
    assert fields[0]["type"] == "string"
    assert fields[1]["type"] == "string"

    # The procedure is edited as a template, not a plain textarea: the frontend's
    # template editor completes entity ids and validates the Jinja while typing,
    # which is the only editor in 2026.12 that knows about entities.
    assert fields[2]["selector"]["template"] == {}

    # The box is Home Assistant's expandable section, closed, holding its own
    # searchable picker over the action registry: it serializes as `{}` because
    # everything it offers — every action, its fields, its targets — comes from
    # the registry, not from our schema.
    box = fields[3]
    assert box["optional"] is True
    assert box["type"] == "expandable"
    assert box["expanded"] is False
    # No `default` key: the frontend's initial-data builder
    # (compute-initial-ha-form-data.ts) stops at a field's default before it
    # ever recurses into an expandable's children — with a default here, an
    # edit would open an empty box over rows that do hold grants.
    assert "default" not in box
    assert [f["name"] for f in box["schema"]] == ["actions"]
    assert box["schema"][0]["selector"]["action"] == {}


def test_the_body_field_accepts_markdown_that_happens_to_contain_jinja():
    """A skill body is markdown with optional templates — the field must allow both."""
    body = (
        "# Weather today\n\n"
        "Call weather.get_forecasts.\n\n"
        "Sun state: {{ states('sun.sun') }}\n"
    )
    result = validate_through_the_field(
        _SKILL_SCHEMA, {"name": "N", "description": "d", "body": body}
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
            _SKILL_SCHEMA, {"name": "N", "description": "d", "body": "{{ ('x'"}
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


def test_reading_a_stored_slug_is_the_same_derivation_the_form_uses():
    """The identifier the flow stores is the one the reader resolves."""
    assert stored_slug(skill_dict("Weather Forecast")) == "weather-forecast"


def test_the_box_passes_its_sequence_through_unchanged():
    """`ActionSelector` validates nothing of the block and rewrites nothing — it is
    the browser-side picker, and the value arrives as written. That is why the
    step reads the id out of the block and refuses what is not one
    (test_flow_steps): the schema cannot do it."""
    accepted = validate_through_the_field(
        _SKILL_SCHEMA, {"name": "N", "description": "d", "body": "b"}
    )
    assert accepted.get("capabilities", {}) == {}

    picked = validate_through_the_field(
        _SKILL_SCHEMA,
        {
            "name": "N",
            "description": "d",
            "body": "b",
            "capabilities": {
                "actions": [{"action": "weather.get_forecasts", "data": {"type": "hourly"}}]
            },
        },
    )
    assert picked["capabilities"]["actions"] == [
        {"action": "weather.get_forecasts", "data": {"type": "hourly"}}
    ]


def test_the_skill_step_no_longer_takes_the_tools_field():
    """A field that moved is refused, not silently dropped: a stale submission
    would otherwise look like a skill with no capabilities."""
    with pytest.raises(vol.Invalid):
        validate_through_the_field(
            _SKILL_SCHEMA,
            {
                "name": "Weather Today",
                "description": "d",
                "body": "Read the entity.",
                "tools": "- name: Forecast\n",
            },
        )
