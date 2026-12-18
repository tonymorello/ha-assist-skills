"""Config flow: the integration once, then skill sets as subentries.

A skill set is a subentry — its own name, a routing description, and the skills
inside it. The set is also what an assistant enables: each set is offered as a
row in that assistant's LLM API settings, so enabling a set happens where tools
are enabled, not here. There is no per-agent assignment in this integration; the
agent's own API selection is the only switch, so there is one source of truth
and nothing to keep in sync.

Skills are authored here, one per dialog, with the fields separate: a name, the
description the assistant routes on, and the body it reads when the skill
applies. Bodies may contain Jinja; they are rendered when read, never in the
index.

Form schemas stay simple: bare types and selector objects only. The step is where
the caps and the uniqueness rules are enforced. A validator chain is not
dependable there — core 2026.12 renders one only when the schema is built from
probatio's native markers, and whether ``voluptuous`` resolves to those or to the
voluptuous-compat shim depends on import order (ha-assist-memory took an HTTP 500
"unable to serialize schema" from a ``vol.Length`` chain). Nothing enforces a
schema-side limit in storage either, and a bare callable has no field form at all.
Checking in the step is also where an error can name the value the human typed.
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback

from .const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SKILLS,
    CONF_SLUG,
    DOMAIN,
    MAX_SET_DESCRIPTION,
    SUBENTRY_TYPE_SET,
)
from .model import stored_slug, validate_skill

_SET_SCHEMA = vol.Schema(
    {
        vol.Required("set_name"): str,
        vol.Optional(CONF_DESCRIPTION, default=""): str,
    }
)

_MANAGE_SCHEMA = vol.Schema(
    {
        vol.Required("action"): SelectSelector(
            SelectSelectorConfig(
                options=[
                    {"value": "add_skill", "label": "Add a skill"},
                    {"value": "edit_skill", "label": "Edit a skill"},
                    {"value": "delete_skill", "label": "Delete a skill"},
                    {"value": "edit_set", "label": "Rename this set or change its description"},
                ],
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
    }
)

_SKILL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): str,
        vol.Required(CONF_DESCRIPTION): str,
        vol.Required(CONF_BODY): TextSelector(TextSelectorConfig(multiline=True)),
    }
)

# What a skill is stored as: the identifiers the assistant uses, alongside the
# text it reads.
_SKILL_KEYS = (CONF_NAME, CONF_SLUG, CONF_DESCRIPTION, CONF_BODY)


def _skill_options(skills: list[Any]) -> list[dict[str, str]]:
    """The skills of a set as choices: slug as the value, name as the label."""
    return [
        {"value": stored_slug(s), "label": str(s.get(CONF_NAME) or "<unnamed>")}
        for s in skills
        if stored_slug(s)
    ]


class AssistSkillsConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry for the integration; skill sets are added as subentries."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            await self.async_set_unique_id(DOMAIN)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(title="Assist Skills", data={})
        return self.async_show_form(step_id="user", data_schema=vol.Schema({}))

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Skill sets are the only subentry type."""
        return {"skill_set": SkillSetSubentryFlow}


class SkillSetSubentryFlow(ConfigSubentryFlow):
    """Create a set, then manage the skills inside it."""

    # Which skill the current dialog works on, and whether that is an edit.
    # Per-flow state: one flow instance handles one dialog.
    _edit_skill: bool = False
    _picked_slug: str | None = None
    _prefill: dict[str, Any] | None = None

    def _title_taken(self, title: str, *, exclude_id: str | None = None) -> bool:
        wanted = title.strip().lower()
        return any(
            sub.subentry_type == SUBENTRY_TYPE_SET
            and sub.subentry_id != exclude_id
            and sub.title.strip().lower() == wanted
            for sub in self._get_entry().subentries.values()
        )

    def _stored_skills(self) -> list[Any]:
        """The skills as stored, in order: the dialog edits storage, not objects."""
        raw = self._get_reconfigure_subentry().data.get(CONF_SKILLS)
        return list(raw) if isinstance(raw, list) else []

    def _refuse(self, step_id: str, schema: vol.Schema, user_input: dict, error: str):
        """Re-show a form with what was typed, and the reason it was refused."""
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors={"base": error},
        )

    # --- creating a set -----------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Create a set: a name and, optionally, what it is for."""
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=_SET_SCHEMA)

        title = str(user_input.get("set_name") or "").strip()
        if not title:
            return self._refuse("user", _SET_SCHEMA, user_input, "set_name_required")
        if self._title_taken(title):
            return self._refuse("user", _SET_SCHEMA, user_input, "set_name_taken")
        description = str(user_input.get(CONF_DESCRIPTION) or "").strip()
        if len(description) > MAX_SET_DESCRIPTION:
            return self._refuse("user", _SET_SCHEMA, user_input, "description_too_long")

        return self.async_create_entry(
            title=title,
            data={CONF_DESCRIPTION: description, CONF_SKILLS: []},
        )

    # --- managing a set -----------------------------------------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose what to do with this set. Skills are edited one at a time."""
        if user_input is None:
            return self.async_show_form(step_id="reconfigure", data_schema=_MANAGE_SCHEMA)

        action = str(user_input.get("action") or "")
        self._edit_skill = action == "edit_skill"
        if action == "add_skill":
            self._prefill = None
            return await self.async_step_add_skill()
        if action in ("edit_skill", "delete_skill"):
            if not _skill_options(self._stored_skills()):
                return self.async_abort(reason="no_skills")
            return await self.async_step_pick_skill()
        return await self.async_step_edit_set()

    async def async_step_pick_skill(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Which skill of this set the dialog works on."""
        if user_input is None:
            schema = vol.Schema(
                {
                    vol.Required("skill"): SelectSelector(
                        SelectSelectorConfig(
                            options=_skill_options(self._stored_skills()),
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            )
            return self.async_show_form(step_id="pick_skill", data_schema=schema)

        slug = str(user_input.get("skill") or "")
        current = next((s for s in self._stored_skills() if stored_slug(s) == slug), None)
        if current is None:
            return self.async_abort(reason="unknown_skill")
        self._picked_slug = slug
        if not self._edit_skill:
            return self.async_update_and_abort(
                self._get_entry(),
                self._get_reconfigure_subentry(),
                data_updates={
                    CONF_SKILLS: [s for s in self._stored_skills() if stored_slug(s) != slug]
                },
            )
        self._prefill = {
            CONF_NAME: current.get(CONF_NAME),
            CONF_DESCRIPTION: current.get(CONF_DESCRIPTION),
            CONF_BODY: current.get(CONF_BODY),
        }
        return await self.async_step_skill_form()

    async def async_step_add_skill(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Write a new skill into this set."""
        if user_input is None:
            return self.async_show_form(step_id="add_skill", data_schema=_SKILL_SCHEMA)
        return await self._write_skill(user_input, replace_slug=None)

    async def async_step_skill_form(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit the chosen skill, shown with what it currently says."""
        if user_input is None:
            schema = _SKILL_SCHEMA
            if self._prefill:
                schema = self.add_suggested_values_to_schema(schema, self._prefill)
            return self.async_show_form(
                step_id="skill_form",
                data_schema=schema,
                description_placeholders={"slug": self._picked_slug or ""},
            )
        return await self._write_skill(user_input, replace_slug=self._picked_slug or "")

    async def _write_skill(
        self, user_input: dict[str, Any], replace_slug: str | None
    ) -> SubentryFlowResult:
        """Validate one skill and store it, replacing the edited one in place."""
        skills = self._stored_skills()
        taken = {stored_slug(s) for s in skills if stored_slug(s) != replace_slug}
        skill, errors = validate_skill(
            {
                CONF_NAME: user_input.get(CONF_NAME),
                CONF_DESCRIPTION: user_input.get(CONF_DESCRIPTION),
                CONF_BODY: user_input.get(CONF_BODY),
            },
            taken,
        )
        if skill is None:
            step = "add_skill" if replace_slug is None else "skill_form"
            text = " ".join(errors).lower()
            if "already a skill" in text:
                error = "skill_name_taken"
            elif "too long to become a slug" in text:
                error = "name_too_long"
            elif "name" in text:
                error = "name_required"
            elif "description is over" in text:
                error = "description_too_long"
            elif "body is required" in text:
                error = "body_required"
            elif "body is over" in text:
                error = "body_too_long"
            else:
                error = "skill_invalid"
            # The model-facing reasons from model.validate_skill are the ones a
            # human can act on, so they travel as placeholders.
            return self._show_form_with_reasons(step, user_input, error, errors)

        stored = {key: getattr(skill, key) for key in _SKILL_KEYS}
        if replace_slug is None:
            skills = skills + [stored]
        else:
            skills = [
                stored if stored_slug(s) == replace_slug else s for s in skills
            ]
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            data_updates={CONF_SKILLS: skills},
        )

    def _show_form_with_reasons(
        self, step_id: str, user_input: dict[str, Any], error: str, reasons: list[str]
    ):
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(_SKILL_SCHEMA, user_input),
            errors={"base": error},
            description_placeholders={"reasons": "\n".join(reasons)},
        )

    async def async_step_edit_set(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Rename the set, or change what it says it is for."""
        subentry = self._get_reconfigure_subentry()
        if user_input is None:
            return self.async_show_form(
                step_id="edit_set",
                data_schema=self.add_suggested_values_to_schema(
                    _SET_SCHEMA,
                    {
                        "set_name": subentry.title,
                        CONF_DESCRIPTION: subentry.data.get(CONF_DESCRIPTION, ""),
                    },
                ),
            )
        title = str(user_input.get("set_name") or "").strip()
        if not title:
            return self._refuse("edit_set", _SET_SCHEMA, user_input, "set_name_required")
        if self._title_taken(title, exclude_id=subentry.subentry_id):
            return self._refuse("edit_set", _SET_SCHEMA, user_input, "set_name_taken")
        description = str(user_input.get(CONF_DESCRIPTION) or "").strip()
        if len(description) > MAX_SET_DESCRIPTION:
            return self._refuse("edit_set", _SET_SCHEMA, user_input, "description_too_long")
        return self.async_update_and_abort(
            self._get_entry(),
            subentry,
            title=title,
            data_updates={CONF_DESCRIPTION: description},
        )
