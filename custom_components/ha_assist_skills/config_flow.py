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

from .const import (
    CONF_ACTIONS,
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SLUG,
    DOMAIN,
    MAX_SKILL_NAME,
    SUBENTRY_TYPE_SKILL,
)
from .model import (
    Grant,
    action_owners,
    grants_of_row,
    skill_record,
    stored_slug,
    validate_grants,
    validate_skill,
)

DEFAULT_BUNDLE_NAME = "Assist Skills"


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

# One field, and it is Home Assistant's own searchable picker over the action
# registry (the template integration uses it in its flows): search an action,
# choose a target, add it. Nothing here asks the author for a name, a description
# or a parameter list — the tool a grant becomes is built from the action's own
# registry entry (see tools.py), which is the same text the picker itself shows.
#
# The editor can hand back an action with fields filled in; the fields are
# dropped, because the model supplies them and a value that must never vary
# belongs in a script.
_CAPABILITY_SCHEMA = vol.Schema(
    {
        vol.Optional("actions"): ActionSelector(),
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
        granted_by: str | None = None,
    ) -> SubentryFlowResult:
        """The model-facing reasons are the ones a human can act on, so they
        travel as placeholders rather than being re-derived here."""
        placeholders = {"reasons": "\n".join(reasons)}
        if granted_by is not None:
            placeholders["granted_by"] = granted_by
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors={"base": error},
            description_placeholders=placeholders,
        )


class SkillSubentryFlow(_RefusingFlow):
    """Author one skill: name it, say when to use it, write it, then grant it.

    Step one is the skill. Step two is what it may call: an action is picked from
    Home Assistant's own picker, and nothing about it is typed — the tool the
    grant becomes is built from the registry when an assistant is asked.
    """

    def __init__(self) -> None:
        # Carried from the first step to the second: the flow object lives for
        # the whole dialog, so the skill being authored is not re-typed.
        self._draft: dict[str, Any] = {}
        self._granted: list[Grant] = []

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

    def _granted_action_owners(self, exclude_id: str | None) -> dict[str, str]:
        """Actions this bundle already grants, and the skill that grants each.

        A capability belongs to the bundle, not to the row that wrote it: a second
        skill that wants the same thing names it in its procedure rather than
        granting it again. The edited row is excluded so saving an edit is not a
        collision with itself.
        """
        records = [
            skill_record(sub)
            for sub in self._get_entry().subentries.values()
            if getattr(sub, "subentry_type", None) == SUBENTRY_TYPE_SKILL
            and sub.subentry_id != exclude_id
        ]
        return action_owners(records)

    async def _unknown_actions(self, actions: list[str]) -> list[str]:
        """Actions the registry does not know, as the sentences to show.

        This reads the same descriptions `homeassistant__search_actions` reads, so
        an entity action counts as much as a service one. The picker cannot hand
        back an unknown action, but a row stored months ago can: an integration
        removed, an action renamed. Checking at save means that is noticed here
        rather than in a conversation where nobody can see why nothing happened.
        """
        if not actions:
            return []
        descriptions = await service.async_get_all_descriptions(self.hass)
        unknown: list[str] = []
        for action in actions:
            domain, _, name = action.partition(".")
            if descriptions.get(domain, {}).get(name) is None:
                unknown.append(f"'{action}' is not an action Home Assistant knows.")
        return unknown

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
        # An edit starts from the row's grants; a new skill starts from none. The
        # value is passed back to the picker as suggested values, in the shape the
        # picker itself writes.
        self._granted = (
            []
            if exclude_id is None
            else grants_of_row(self._get_reconfigure_subentry().data.get(CONF_ACTIONS))
        )
        return None

    async def async_step_capabilities(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """What this skill may call. Picking the actions is the whole of it."""
        exclude_id = self._draft.get("exclude_id")
        step = "capabilities"

        if user_input is None:
            # An edit starts from what the row already grants, in the shape the
            # editor itself writes: passing the ids would open the picker on an
            # empty list, and the skill's grants would look as though they had
            # gone missing.
            return self.async_show_form(
                step_id=step,
                data_schema=self.add_suggested_values_to_schema(
                    _CAPABILITY_SCHEMA,
                    {"actions": [grant.as_config() for grant in self._granted]},
                ),
            )

        owners = self._granted_action_owners(exclude_id)
        grants, refused = validate_grants(user_input.get("actions"), owners)
        if refused:
            # The reasons are exact phrases from validate_grants — the same seam
            # _take_skill uses, matched rather than guessed at.
            action, why = next(iter(refused.items()))
            if why.startswith("already granted"):
                error = "action_taken"
            elif why.startswith("a skill grants at most"):
                error = "actions_too_many"
            else:
                error = "action_invalid"
            granted_by = why.split("'")[1] if why.startswith("already granted") else ""
            return self._refuse_with_reasons(
                step,
                _CAPABILITY_SCHEMA,
                user_input,
                error,
                [f"'{action}' is {why}."],
                granted_by=granted_by or "another skill",
            )

        unknown = await self._unknown_actions([grant.action for grant in grants])
        if unknown:
            return self._refuse_with_reasons(
                step, _CAPABILITY_SCHEMA, user_input, "action_unknown", unknown
            )

        return self._write_row(grants, exclude_id)

    def _write_row(self, grants: list[Grant], exclude_id: str | None) -> SubentryFlowResult:
        """Store the skill and the actions it grants as this row."""
        skill = self._draft["skill"]

        # The row's data, written from the validated skill field by field.
        # `name` is deliberately absent: the row title is the name, and storing it
        # twice is how the two would drift apart. A grant is stored in the action
        # editor's own shape, so re-opening the skill shows what was chosen; the
        # action's description, fields and limits are not stored, because they
        # come from the registry at the moment the assistant is asked (tools.py).
        data: dict[str, Any] = {
            CONF_SLUG: skill.slug,
            CONF_DESCRIPTION: skill.description,
            CONF_BODY: skill.body,
        }
        if grants:
            data[CONF_ACTIONS] = [grant.as_config() for grant in grants]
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
