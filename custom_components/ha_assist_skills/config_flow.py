"""Config flow: one entry per bundle of skills, and one kind of row.

A **config entry** is the group. It carries the name an assistant sees, and it
registers one LLM API, so "which skills does this assistant get" is answered in
that assistant's LLM API settings — where tools are enabled — and not here. There
is no per-agent assignment in this integration, so there is one source of truth
and nothing to keep in sync. Two bundles of skills are two entries: the same
primitive Home Assistant already uses for several connections to one service.

A **skill** is a subentry. That is what makes add, edit and delete native: the
integration page gets an "Add skill" button and each skill becomes a row with
Home Assistant's own edit and delete, instead of a dialog chain. Core does this
for mta and geocaching, and exposes `config_entries/subentries/update` and
`/delete` for every subentry.

Form schemas stay simple: bare types and selector objects only. The step is where
the caps and the uniqueness rules are enforced. A validator chain is not
dependable there — core 2026.12 renders one only when the schema is built from
probatio's native markers, and whether ``voluptuous`` resolves to those or to the
voluptuous-compat shim depends on import order (ha-assist-memory took an HTTP 500
"unable to serialize schema" from a ``vol.Length`` chain). Nothing enforces a
schema-side limit in storage either, and a bare callable has no field form at all.
Checking in the step is also where an error can name the value the human typed.

The procedure field is a ``TemplateSelector``: its editor completes entity ids
and checks the Jinja while typing, which is the point of writing procedures that
refer to live state.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.helpers.selector import TemplateSelector, TextSelector

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import service
from homeassistant.util import yaml as yaml_util

from .const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SLUG,
    CONF_TOOL_ACTION,
    CONF_TOOL_DATA,
    CONF_TOOL_DESCRIPTION,
    CONF_TOOL_NAME,
    CONF_TOOL_READ_ONLY,
    CONF_TOOLS,
    DOMAIN,
    MAX_SKILL_NAME,
    SUBENTRY_TYPE_SKILL,
)
from .model import (
    is_action,
    skill_record,
    stored_slug,
    tool_owners,
    validate_skill,
    validate_tools,
)

DEFAULT_BUNDLE_NAME = "Assist Skills"

_BUNDLE_SCHEMA = vol.Schema(
    {
        vol.Required("bundle_name", default=DEFAULT_BUNDLE_NAME): str,
    }
)

# The tools field holds YAML text: the row stores a list, and a list is easier to
# read and edit as YAML than as a form of nested fields. There is no YAML editor
# selector in Home Assistant 2026.12, so this is a plain multiline box; the step
# parses it and refuses what it cannot read, which is where an error can name the
# line the human typed.
_SKILL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Required(CONF_DESCRIPTION): str,
        vol.Required(CONF_BODY): TemplateSelector(),
        vol.Optional("tools"): TextSelector({"multiline": True}),
    }
)

# The skill form writes its row from the validated skill, field by field — see
# _write_skill. Nothing here enumerates the stored keys.


class AssistSkillsConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry per bundle of skills; the skills themselves are rows."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Name the bundle. The name is what an assistant is offered."""
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=_BUNDLE_SCHEMA)

        title = str(user_input.get("bundle_name") or "").strip()
        if not title:
            return self.async_show_form(
                step_id="user",
                data_schema=self.add_suggested_values_to_schema(
                    _BUNDLE_SCHEMA, user_input
                ),
                errors={"base": "bundle_name_required"},
            )
        if len(title) > MAX_SKILL_NAME:
            return self.async_show_form(
                step_id="user",
                data_schema=self.add_suggested_values_to_schema(
                    _BUNDLE_SCHEMA, user_input
                ),
                errors={"base": "bundle_name_too_long"},
            )
        return self.async_create_entry(title=title, data={})

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """One kind of row: a skill to author."""
        return {SUBENTRY_TYPE_SKILL: SkillSubentryFlow}


class _RefusingFlow(ConfigSubentryFlow):
    """Shared: re-show a form with what was typed, and the reason for refusing."""

    def _refuse(
        self, step_id: str, schema: vol.Schema, user_input: dict, error: str
    ) -> SubentryFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors={"base": error},
        )

    def _refuse_with_reasons(
        self,
        step_id: str,
        schema: vol.Schema,
        user_input: dict,
        error: str,
        reasons: list[str],
    ) -> SubentryFlowResult:
        """The model-facing reasons are the ones a human can act on, so they
        travel as placeholders rather than being re-derived here."""
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors={"base": error},
            description_placeholders={"reasons": "\n".join(reasons)},
        )


class SkillSubentryFlow(_RefusingFlow):
    """Author one skill: name it, say when to use it, write it."""

    def _taken_slugs(self, exclude_id: str | None) -> set[str]:
        """Identifiers already used in this bundle, except the edited row's."""
        taken = set()
        for sub in self._get_entry().subentries.values():
            if getattr(sub, "subentry_type", None) != SUBENTRY_TYPE_SKILL:
                continue
            if sub.subentry_id == exclude_id:
                continue
            slug = stored_slug(skill_record(sub))
            if slug:
                taken.add(slug)
        return taken

    def _declared_tool_owners(self, exclude_id: str | None) -> dict[str, str]:
        """Tool names this bundle already has, and the skill that declares each.

        A capability belongs to the bundle, not to the row that wrote it: a second
        skill that wants the same thing references it in its procedure rather than
        declaring it again. The edited row is excluded so saving an edit is not a
        collision with itself.
        """
        records = [
            skill_record(sub)
            for sub in self._get_entry().subentries.values()
            if getattr(sub, "subentry_type", None) == SUBENTRY_TYPE_SKILL
            and sub.subentry_id != exclude_id
        ]
        return tool_owners(records)

    @staticmethod
    def _parse_tools(
        text: Any,
    ) -> tuple[list[Any] | None, str | None, str | None]:
        """The YAML the form was given: (the list, the error to show, the reason).

        Blank is valid and yields nothing. A document that reads but is not a
        list is a different mistake from one that cannot be read at all, and the
        message differs: one says what YAML failed on, the other says what a tool
        list looks like.
        """
        if text is None or not str(text).strip():
            return [], None, None
        try:
            parsed = yaml_util.parse_yaml(str(text))
        except (HomeAssistantError, ValueError) as err:
            return None, "tools_invalid", f"The text could not be read as YAML: {err}"
        if not isinstance(parsed, list):
            return None, "tools_not_a_list", (
                "Write a list: each entry starts with '- name:', then "
                "description and action."
            )
        return parsed, None, None

    async def _unknown_actions(self, specs: list[Any]) -> list[str]:
        """Declared actions the registry does not know, checked after validation.

        This is the save-time check that makes a typo cost here instead of a
        silent failure in a conversation three days later. It reads the same
        descriptions `homeassistant__search_actions` reads, so an entity action
        is as valid as a service one.
        """
        if not specs:
            return []
        descriptions = await service.async_get_all_descriptions(self.hass)
        unknown: list[str] = []
        for spec in specs:
            domain, _, action = spec.action.partition(".")
            if not is_action(spec.action) or action not in descriptions.get(domain, {}):
                unknown.append(spec.action)
        return unknown

    def _refuse_tool_errors(
        self, step: str, user_input: dict, errors: list[str], owners: dict[str, str]
    ) -> SubentryFlowResult:
        """Map a tool validation failure to the string a human can act on."""
        text = " ".join(errors).lower()
        if "already a tool" in text:
            # Name the skill that already declares it, so the author is told to
            # reference it instead of writing a second copy.
            quoted = text.split("'")[1] if "'" in text else ""
            return self.async_show_form(
                step_id=step,
                data_schema=self.add_suggested_values_to_schema(_SKILL_SCHEMA, user_input),
                errors={"base": "tool_name_taken"},
                description_placeholders={
                    "reasons": "\n".join(errors),
                    "declared_by": owners.get(quoted, "another skill"),
                },
            )
        if "must be a list" in text or "is not a mapping" in text:
            error = "tools_not_a_list"
        elif "more than" in text:
            error = "tools_too_many"
        elif "'action'" in text:
            error = "tool_action_invalid"
        elif "'name'" in text:
            error = "tool_name_invalid"
        elif "'description'" in text:
            error = "tool_description_invalid"
        elif "'read_only'" in text:
            error = "tool_read_only_invalid"
        else:
            error = "tools_invalid"
        return self._refuse_with_reasons(step, _SKILL_SCHEMA, user_input, error, errors)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=_SKILL_SCHEMA)
        return await self._write_skill(user_input, exclude_id=None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit the skill."""
        subentry = self._get_reconfigure_subentry()
        stored_tools = subentry.data.get(CONF_TOOLS) or []
        schema = self.add_suggested_values_to_schema(
            _SKILL_SCHEMA,
            {
                CONF_NAME: subentry.title,
                CONF_DESCRIPTION: subentry.data.get(CONF_DESCRIPTION, ""),
                CONF_BODY: subentry.data.get(CONF_BODY, ""),
                # Round-tripped as YAML so an edit starts from what is stored.
                "tools": yaml_util.dump(stored_tools) if stored_tools else "",
            },
        )
        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=schema,
                description_placeholders={
                    # A row written by this flow stores the identifier; an older
                    # one may not, and then its title is what it derives from.
                    "slug": str(
                        subentry.data.get(CONF_SLUG) or stored_slug(skill_record(subentry))
                    )
                },
            )
        return await self._write_skill(user_input, exclude_id=subentry.subentry_id)

    async def _write_skill(
        self, user_input: dict[str, Any], exclude_id: str | None
    ) -> SubentryFlowResult:
        """Validate one skill and store it as this row."""
        step = "user" if exclude_id is None else "reconfigure"

        parsed_tools, error, reason = self._parse_tools(user_input.get("tools"))
        if parsed_tools is None:
            return self._refuse_with_reasons(
                step, _SKILL_SCHEMA, user_input, error or "tools_invalid", [reason or ""]
            )

        owners = self._declared_tool_owners(exclude_id)
        specs, errors = validate_tools(parsed_tools, set(owners))
        if errors:
            return self._refuse_tool_errors(step, user_input, errors, owners)

        unknown = await self._unknown_actions(specs)
        if unknown:
            error = "tool_action_unknown"
            return self._refuse_with_reasons(
                step,
                _SKILL_SCHEMA,
                user_input,
                error,
                [f"'{action}' is not an action Home Assistant knows." for action in unknown],
            )

        skill, errors = validate_skill(
            {
                CONF_NAME: user_input.get(CONF_NAME),
                CONF_DESCRIPTION: user_input.get(CONF_DESCRIPTION),
                CONF_BODY: user_input.get(CONF_BODY),
            },
            self._taken_slugs(exclude_id),
        )
        if skill is None:
            # The model names the field in its message; the dialog names the
            # field with the human's own wording. The quoted field names are the
            # seam between the two — match them exactly, not loosely, or a body
            # error can be reported as a name error.
            text = " ".join(errors).lower()
            if "already a skill" in text:
                error = "skill_name_taken"
            elif "too long to become a slug" in text:
                error = "name_too_long"
            elif "'name' is required" in text:
                error = "name_required"
            elif "'name' is over" in text:
                error = "name_too_long"
            elif "'description' is required" in text:
                error = "description_required"
            elif "'description' is over" in text:
                error = "description_too_long"
            elif "'body' is required" in text:
                error = "body_required"
            elif "'body' is over" in text:
                error = "body_too_long"
            else:
                error = "skill_invalid"
            return self._refuse_with_reasons(step, _SKILL_SCHEMA, user_input, error, errors)

        # The row's data, written from the validated skill field by field.
        # `name` is deliberately absent: the row title is the name, and storing
        # it twice is how the two would drift apart. A tool's name is stored
        # because it is authored text with no other home — its identifier is
        # derived from it, the same way a skill's slug is derived from the title.
        data: dict[str, Any] = {
            CONF_SLUG: skill.slug,
            CONF_DESCRIPTION: skill.description,
            CONF_BODY: skill.body,
        }
        if specs:
            data[CONF_TOOLS] = [
                {
                    CONF_TOOL_NAME: spec.name,
                    CONF_TOOL_DESCRIPTION: spec.description,
                    CONF_TOOL_ACTION: spec.action,
                    CONF_TOOL_DATA: spec.data,
                    CONF_TOOL_READ_ONLY: spec.read_only,
                }
                for spec in specs
            ]
        if exclude_id is None:
            return self.async_create_entry(title=skill.name, data=data)
        # Replacing the data rather than updating it: an edit that removes every
        # tool has to take the stored list with it, and `data_updates` can only
        # add or change keys.
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=skill.name,
            data=data,
        )
