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

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.const import TargetKey
from homeassistant.helpers.selector import ActionSelector, TemplateSelector

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import service
from homeassistant.helpers.template import Template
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
    CONF_TOOL_PARAMETERS,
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

# The keys a service call accepts to select entities, whatever the action's own
# fields are (`const.TargetKey`). A parameter with one of these names is valid on
# any action that has a target.
_TARGET_KEYS = {key.value for key in TargetKey}

_BUNDLE_SCHEMA = vol.Schema(
    {
        vol.Required("bundle_name", default=DEFAULT_BUNDLE_NAME): str,
    }
)

# A skill is authored in one form; its capabilities in the next. Two steps
# because the second one is a code editor with its own loop — pick an action and
# the draft appears in the box, then the author edits it — and putting that on
# the same form as the procedure would make writing a skill feel like a form
# wizard.
_SKILL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Required(CONF_DESCRIPTION): str,
        vol.Required(CONF_BODY): TemplateSelector(),
    }
)

# `ActionSelector` is Home Assistant's own searchable picker over the action
# registry (the template integration uses it in its flows), so an action is
# chosen rather than typed. `declarations` is the code editor: it holds the
# YAML the row stores. There is no YAML editor selector in 2026.12; the template
# editor is the one that exists, and the declarations genuinely can contain
# Jinja — values in `data` are rendered when the tool is called.
_CAPABILITY_SCHEMA = vol.Schema(
    {
        vol.Optional("add_action"): ActionSelector(),
        vol.Optional("tools"): TemplateSelector(),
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
    """Author one skill: name it, say when to use it, write it, then grant it.

    Step one is the skill. Step two is what it may call: pick an action and the
    declaration is drafted into the editor, where it is edited, and it is only
    saved when the editor's contents validate.
    """

    def __init__(self) -> None:
        # Carried from the first step to the second: the flow object lives for
        # the whole dialog, so the skill being authored is not re-typed.
        self._draft: dict[str, Any] = {}
        self._tools: list[Any] = []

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
    def _text_of(value: Any) -> str:
        """The declarations the editor handed back, as the text that was typed.

        A `TemplateSelector` field arrives as a `Template` object, not a string;
        its `.template` is what the human wrote.
        """
        if isinstance(value, Template):
            return value.template
        return "" if value is None else str(value)

    @staticmethod
    def _parse_declarations(
        text: Any,
    ) -> tuple[list[Any] | None, str | None, str | None]:
        """The YAML the form was given: (the list, the error to show, the reason).

        Blank is valid and yields nothing. A document that reads but is not a
        list is a different mistake from one that cannot be read at all, and the
        message differs: one says what YAML failed on, the other says what a tool
        list looks like.
        """
        text = SkillSubentryFlow._text_of(text)
        if not text.strip():
            return [], None, None
        try:
            parsed = yaml_util.parse_yaml(text)
        except (HomeAssistantError, ValueError) as err:
            return None, "tools_invalid", f"The text could not be read as YAML: {err}"
        if not isinstance(parsed, list):
            return None, "tools_not_a_list", (
                "Write a list: each entry starts with '- name:', then "
                "description and action."
            )
        return parsed, None, None

    @staticmethod
    def _select_options(field: Any) -> list[str]:
        """The values an action's own field accepts, when it says so.

        Only a `select` field answers this; a free-form field has no list to
        check against, and a wrong value there is the action's to refuse.
        """
        if not isinstance(field, Mapping):
            return []
        selector = field.get("selector") or {}
        options = (selector.get("select") or {}).get("options")
        if not isinstance(options, list):
            return []
        return [str(option) for option in options]

    @staticmethod
    def _draft_for(action: str, description: Mapping[str, Any] | None) -> dict[str, Any]:
        """A starting declaration for a chosen action.

        The name is suggested from the action; the tool's description is left
        blank because it is the one thing only the author knows — when the
        assistant should reach for it. Fields the action requires, and the target
        it acts on, are drafted as parameters so the author is not typing them out
        from a services.yaml they no longer have.
        """
        _, _, service_name = action.partition(".")
        parameters: list[dict[str, Any]] = []
        fields = (description or {}).get("fields") or {}
        for field_name, field in fields.items():
            if not isinstance(field, Mapping) or not field.get("required"):
                continue
            options = SkillSubentryFlow._select_options(field)
            text = field_name if not options else f"{field_name}: one of {', '.join(options)}"
            parameters.append(
                {CONF_NAME: field_name, CONF_DESCRIPTION: text, "required": True}
            )
        if (description or {}).get("target"):
            parameters.append(
                {
                    CONF_NAME: TargetKey.ENTITY_ID.value,
                    CONF_DESCRIPTION: "the entity this action acts on",
                    "required": True,
                }
            )
        draft: dict[str, Any] = {
            CONF_TOOL_NAME: service_name.replace("_", " ").title(),
            CONF_TOOL_DESCRIPTION: "",
            CONF_TOOL_ACTION: action,
        }
        if parameters:
            draft[CONF_TOOL_PARAMETERS] = parameters
        return draft

    async def _registry_problems(self, specs: list[Any]) -> list[tuple[str, str]]:
        """What the action registry says is wrong with these declarations.

        Returns (error key, the sentence to show). This is the save-time check
        that makes a mistake cost here instead of a silent failure in a
        conversation three days later: the action must exist, a parameter must be
        a field the action has or a key its target accepts, an `enum` must stay
        inside the values the action offers, and a field the action requires must
        be either pinned or offered.

        It reads the same descriptions `homeassistant__search_actions` reads, so
        an entity action is as valid as a service one.
        """
        if not specs:
            return []
        descriptions = await service.async_get_all_descriptions(self.hass)
        problems: list[tuple[str, str]] = []
        for spec in specs:
            domain, _, action = spec.action.partition(".")
            if not is_action(spec.action):
                continue
            described = descriptions.get(domain, {}).get(action)
            if described is None:
                problems.append(
                    ("tool_action_unknown", f"'{spec.action}' is not an action Home Assistant knows.")
                )
                continue
            fields = described.get("fields") or {}
            offered = {parameter.name for parameter in spec.parameters}
            for parameter in spec.parameters:
                if parameter.name not in fields and parameter.name not in _TARGET_KEYS:
                    names = ", ".join(sorted(fields)) or "none"
                    problems.append(
                        (
                            "tool_parameter_unknown",
                            f"'{parameter.name}' is not a field of '{spec.action}'. "
                            f"That action's fields are: {names} (its target also "
                            f"accepts {', '.join(sorted(_TARGET_KEYS))}).",
                        )
                    )
                    continue
                allowed = self._select_options(fields.get(parameter.name))
                if allowed:
                    outside = [v for v in parameter.enum if v not in allowed]
                    if outside:
                        problems.append(
                            (
                                "tool_parameter_enum_out_of_range",
                                f"'{parameter.name}' of '{spec.action}' accepts only "
                                f"{', '.join(allowed)}; {', '.join(outside)} is not one of them.",
                            )
                        )
            for field_name, field in fields.items():
                if (
                    isinstance(field, Mapping)
                    and field.get("required")
                    and field_name not in spec.data
                    and field_name not in offered
                ):
                    problems.append(
                        (
                            "tool_parameter_required_missing",
                            f"'{spec.action}' requires '{field_name}'. Pin it in 'data' "
                            "or offer it as a parameter.",
                        )
                    )
        return problems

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
                data_schema=self.add_suggested_values_to_schema(
                    _CAPABILITY_SCHEMA, user_input
                ),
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
        return self._refuse_with_reasons(
            step, _CAPABILITY_SCHEMA, user_input, error, errors
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=_SKILL_SCHEMA)
        refused = await self._take_skill(user_input, exclude_id=None, step="user")
        if refused is not None:
            return refused
        return await self.async_step_capabilities()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit the skill."""
        subentry = self._get_reconfigure_subentry()
        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=self.add_suggested_values_to_schema(
                    _SKILL_SCHEMA,
                    {
                        CONF_NAME: subentry.title,
                        CONF_DESCRIPTION: subentry.data.get(CONF_DESCRIPTION, ""),
                        CONF_BODY: subentry.data.get(CONF_BODY, ""),
                    },
                ),
                description_placeholders={
                    # A row written by this flow stores the identifier; an older
                    # one may not, and then its title is what it derives from.
                    "slug": str(
                        subentry.data.get(CONF_SLUG) or stored_slug(skill_record(subentry))
                    )
                },
            )
        refused = await self._take_skill(
            user_input, exclude_id=subentry.subentry_id, step="reconfigure"
        )
        if refused is not None:
            return refused
        return await self.async_step_capabilities()

    async def _take_skill(
        self, user_input: dict[str, Any], exclude_id: str | None, step: str
    ) -> SubentryFlowResult | None:
        """Hold the skill from step one, or refuse it.

        The row's stored tools are carried along so the next step starts from
        what the row already has; an edit that changes no capability keeps them.
        """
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

        self._draft = {"skill": skill, "exclude_id": exclude_id}
        # An edit starts from the row's capabilities; a new skill starts from none.
        stored = [] if exclude_id is None else self._get_reconfigure_subentry().data.get(CONF_TOOLS) or []
        self._tools = list(stored)
        return None

    def _for_redisplay(self, user_input: dict[str, Any]) -> dict[str, Any]:
        """The typed values as text, so re-showing a form cannot be refused.

        A `TemplateSelector` field comes back as a `Template` object; a suggested
        value has to be a string the browser can put back in the box.
        """
        shown = dict(user_input)
        if "tools" in shown:
            shown["tools"] = self._text_of(shown["tools"])
        return shown

    async def async_step_capabilities(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """What this skill may call: pick an action, then edit what it becomes."""
        exclude_id = self._draft.get("exclude_id")
        step = "capabilities"

        if user_input is None:
            return self.async_show_form(
                step_id=step,
                data_schema=self.add_suggested_values_to_schema(
                    _CAPABILITY_SCHEMA,
                    {"tools": yaml_util.dump(self._tools) if self._tools else ""},
                ),
            )

        parsed, error, reason = self._parse_declarations(user_input.get("tools"))
        if parsed is None:
            return self._refuse_with_reasons(
                step,
                _CAPABILITY_SCHEMA,
                self._for_redisplay(user_input),
                error or "tools_invalid",
                [reason or ""],
            )

        chosen = user_input.get("add_action")
        if chosen:
            # The picker hands back the action, possibly with the fields the UI
            # filled in; only the action name matters here — the author writes the
            # rest in the editor.
            action = (
                str(chosen.get("action")) if isinstance(chosen, Mapping) else str(chosen)
            )
            domain, _, service_name = action.partition(".")
            descriptions = await service.async_get_all_descriptions(self.hass)
            described = descriptions.get(domain, {}).get(service_name)
            if described is None:
                return self._refuse_with_reasons(
                    step,
                    _CAPABILITY_SCHEMA,
                    self._for_redisplay(user_input),
                    "tool_action_unknown",
                    [f"'{action}' is not an action Home Assistant knows."],
                )
            self._tools = parsed + [self._draft_for(action, described)]
            return self.async_show_form(
                step_id=step,
                data_schema=self.add_suggested_values_to_schema(
                    _CAPABILITY_SCHEMA, {"tools": yaml_util.dump(self._tools)}
                ),
            )

        owners = self._declared_tool_owners(exclude_id)
        specs, errors = validate_tools(parsed, set(owners))
        if errors:
            return self._refuse_tool_errors(
                step, self._for_redisplay(user_input), errors, owners
            )

        problems = await self._registry_problems(specs)
        if problems:
            return self._refuse_with_reasons(
                step,
                _CAPABILITY_SCHEMA,
                self._for_redisplay(user_input),
                problems[0][0],
                [text for _, text in problems],
            )

        return self._write_row(specs, exclude_id)

    def _write_row(self, specs: list[Any], exclude_id: str | None) -> SubentryFlowResult:
        """Store the skill and its capabilities as this row."""
        skill = self._draft["skill"]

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
                    **({CONF_TOOL_PARAMETERS: [
                        {CONF_NAME: p.name, CONF_DESCRIPTION: p.description,
                         "required": p.required, **({"enum": p.enum} if p.enum else {})}
                        for p in spec.parameters
                    ]} if spec.parameters else {}),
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
