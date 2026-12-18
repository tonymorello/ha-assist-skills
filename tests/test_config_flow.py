"""The form schemas, checked the way the frontend receives them.

Home Assistant serializes a flow's `data_schema` with probatio's field codec
before sending it to the browser (`helpers/data_entry_flow.py`), and a construct
with no field form fails the request rather than the flow — the shape of the
500 "unable to serialize schema" that ha-assist-memory hit with a validator
chain. So the schemas are serialized here, exactly as core does, before anyone
opens the dialog.

The step logic itself — refusal reasons, prefilled edits, replace-in-place —
needs the real config-entry machinery; it is exercised on Britannia.
"""

from __future__ import annotations

import probatio
import pytest
import voluptuous as vol

from conftest import skill_dict, with_hass

from homeassistant.helpers import config_validation as cv

from ha_assist_skills.config_flow import (
    _MANAGE_SCHEMA,
    _SET_SCHEMA,
    _SKILL_SCHEMA,
    _skill_options,
)
from ha_assist_skills.model import stored_slug


def as_the_frontend_sees(schema) -> list:
    """The exact call core makes when it sends a flow form to the browser."""
    serialized = probatio.to_field_list(schema, custom_serializer=cv.custom_serializer)
    assert isinstance(serialized, list)
    return serialized


def test_the_set_form_serializes():
    fields = as_the_frontend_sees(_SET_SCHEMA)
    names = [f["name"] for f in fields]
    assert names == ["set_name", "description"]
    assert fields[0]["required"] is True  # a set without a name is nothing
    assert fields[1]["required"] is False


def test_the_manage_choices_serialize():
    fields = as_the_frontend_sees(_MANAGE_SCHEMA)
    [action] = fields
    select = action["selector"]["select"]
    options = select["options"]
    assert [o["value"] for o in options] == [
        "add_skill",
        "edit_skill",
        "delete_skill",
        "edit_set",
    ]
    assert all(o.get("label") for o in options)  # a choice nobody can read is a trap
    assert select["multiple"] is False


def test_the_skill_form_edits_the_body_as_a_template():
    fields = as_the_frontend_sees(_SKILL_SCHEMA)
    assert [f["name"] for f in fields] == ["name", "description", "body"]
    assert all(f["required"] is True for f in fields)
    # The procedure is edited as a template, not a plain textarea: the frontend's
    # template editor completes entity ids and validates the Jinja while typing,
    # which is the only editor in 2026.12 that knows about entities.
    assert fields[2]["selector"]["template"] == {}
    assert fields[0]["type"] == "string"


def validate_through_the_field(schema, value):
    """Validate like a flow step does: with a hass in the running context.

    ``cv.template`` (what the template field runs) refuses to validate without
    one, so a bare synchronous schema call is not the same thing the dialog does.
    """
    async def _validate(hass):
        return schema(value)

    return with_hass(_validate)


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
    import voluptuous as vol

    broken = vol.Schema({vol.Required("description"): (lambda value: value)})
    with pytest.raises(ValueError) as err:
        as_the_frontend_sees(broken)
    assert "unable to serialize" in str(err.value).lower()


# --- the skill picker --------------------------------------------------------


def test_the_picker_offers_slugs_and_labels_with_names():
    options = _skill_options(
        [skill_dict("Weather Forecast"), skill_dict("Severe Weather", slug="storm")]
    )
    assert options == [
        {"value": "weather-forecast", "label": "Weather Forecast"},
        {"value": "storm", "label": "Severe Weather"},
    ]


def test_the_picker_says_nothing_about_entries_it_cannot_name():
    """A stored entry with neither a usable name nor a slug cannot be chosen."""
    assert _skill_options([{"description": "d"}, "junk"]) == []


def test_reading_a_stored_slug_matches_the_picker():
    """The value the picker offers is the value the edit step looks up."""
    stored = skill_dict("Weather Forecast")
    assert stored_slug(stored) == "weather-forecast"
