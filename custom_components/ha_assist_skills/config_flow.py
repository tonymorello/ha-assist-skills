"""Config flow: the integration once, then two kinds of row.

A **skill set** is a subentry — its own name and a routing description. It is
also what an assistant enables: each set is offered as a row in that assistant's
LLM API settings, so enabling a set happens where tools are enabled, not here.
There is no per-agent assignment in this integration; the agent's own API
selection is the only switch, so there is one source of truth and nothing to
keep in sync.

A **skill** is a subentry of its own type. That is what makes add, edit and
delete native: the integration page gets an "Add skill" button and each skill
becomes a row with Home Assistant's own edit and delete, instead of a dialog
chain routed through the set's reconfigure step. Core does this for mta and
geocaching, and exposes `config_entries/subentries/update` and `/delete` for
every subentry. Rows are listed per entry and are not grouped by set, so the
set's own dialog lists the skills that belong to it — that list is the grouping.

Skill rows name their set through ``CONF_SET``. Moving a skill between sets is
an edit of that field, which is why the set selector stays in the edit form.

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
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TemplateSelector,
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
    CONF_SET,
    CONF_SLUG,
    DOMAIN,
    MAX_SET_DESCRIPTION,
    MAX_SET_NAME,
    MAX_SKILL_BODY,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    SUBENTRY_TYPE_SET,
    SUBENTRY_TYPE_SKILL,
)
from .model import sets_of, skill_record, stored_slug, validate_skill

_SET_SCHEMA = vol.Schema(
    {
        vol.Required("set_name"): str,
        vol.Optional(CONF_DESCRIPTION, default=""): str,
    }
)

# The skill form writes its row from the validated skill, field by field — see
# _write_skill. Nothing here enumerates the stored keys.


def _set_choices(entry: Any) -> list[dict[str, str]]:
    """The sets of an entry as choices: subentry id as value, title as label."""
    return sorted(
        ({"value": subentry_id, "label": sub.title} for subentry_id, sub in sets_of(
            entry.subentries.values()
        ).items()),
        key=lambda choice: choice["label"].lower(),
    )


def _skill_schema(set_choices: list[dict[str, str]]) -> vol.Schema:
    """A skill form: which set it belongs to, and the three texts."""
    return vol.Schema(
        {
            vol.Required(CONF_SET): SelectSelector(
                SelectSelectorConfig(options=set_choices, mode=SelectSelectorMode.DROPDOWN)
            ),
            vol.Required(CONF_NAME): str,
            vol.Required(CONF_DESCRIPTION): str,
            vol.Required(CONF_BODY): TemplateSelector(),
        }
    )


class AssistSkillsConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry for the integration; sets and skills are added as subentries."""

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
        """Two kinds of row: a set to enable, and a skill to author."""
        return {"skill_set": SkillSetSubentryFlow, "skill": SkillSubentryFlow}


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


class SkillSetSubentryFlow(_RefusingFlow):
    """Create a set, and rename it or change what it says it covers.

    Skills are not managed here: they are rows of their own. The dialog does show
    which rows belong to this set, since the integration page lists rows without
    grouping them.
    """

    def _title_taken(self, title: str, *, exclude_id: str | None = None) -> bool:
        wanted = title.strip().lower()
        return any(
            sub.subentry_type == SUBENTRY_TYPE_SET
            and sub.subentry_id != exclude_id
            and sub.title.strip().lower() == wanted
            for sub in self._get_entry().subentries.values()
        )

    def _read_set_form(
        self, user_input: dict[str, Any], step_id: str, subentry_id: str
    ) -> tuple[str, str] | SubentryFlowResult:
        """(title, description) if the form is acceptable, else the form to re-show."""
        title = str(user_input.get("set_name") or "").strip()
        if not title:
            return self._refuse(step_id, _SET_SCHEMA, user_input, "set_name_required")
        if len(title) > MAX_SET_NAME:
            return self._refuse(step_id, _SET_SCHEMA, user_input, "set_name_too_long")
        if self._title_taken(title, exclude_id=subentry_id):
            return self._refuse(step_id, _SET_SCHEMA, user_input, "set_name_taken")
        description = str(user_input.get(CONF_DESCRIPTION) or "").strip()
        if len(description) > MAX_SET_DESCRIPTION:
            return self._refuse(step_id, _SET_SCHEMA, user_input, "description_too_long")
        return title, description

    # --- creating a set -----------------------------------------------------

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Create a set: a name and, optionally, what it is for."""
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=_SET_SCHEMA)

        read = self._read_set_form(user_input, "user", "")
        if not isinstance(read, tuple):
            return read
        title, description = read
        return self.async_create_entry(
            title=title, data={CONF_DESCRIPTION: description}
        )

    # --- renaming a set -----------------------------------------------------

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Rename the set, or change what it says it is for."""
        subentry = self._get_reconfigure_subentry()
        schema = self.add_suggested_values_to_schema(
            _SET_SCHEMA,
            {
                "set_name": subentry.title,
                CONF_DESCRIPTION: subentry.data.get(CONF_DESCRIPTION, ""),
            },
        )
        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=schema,
                description_placeholders={"skills": self._skill_index()},
            )

        read = self._read_set_form(user_input, "reconfigure", subentry.subentry_id)
        if not isinstance(read, tuple):
            return read
        title, description = read
        return self.async_update_and_abort(
            self._get_entry(),
            subentry,
            title=title,
            data_updates={CONF_DESCRIPTION: description},
        )

    def _skill_index(self) -> str:
        """The rows that belong to this set, as the dialog reads them live."""
        skills = sorted(
            (
                (stored_slug(skill_record(sub)), sub.title)
                for sub in self._get_entry().subentries.values()
                if sub.subentry_type == SUBENTRY_TYPE_SKILL
                and sub.data.get(CONF_SET) == self._get_reconfigure_subentry().subentry_id
            ),
            key=lambda pair: (pair[1] or "").lower(),
        )
        if not skills:
            return "No skills yet — use \"Add skill\" and choose this set."
        return "\n".join(f"- {name} ({slug})" for slug, name in skills)


class SkillSubentryFlow(_RefusingFlow):
    """Author one skill: choose its set, name it, say when to use it, write it."""

    def _owning_set_id(self) -> str:
        subentry = self._get_reconfigure_subentry()
        return str(subentry.data.get(CONF_SET) or "")

    def _taken_slugs(self, set_id: str, exclude_id: str | None) -> set[str]:
        """Identifiers already used in the target set, except the edited row's."""
        taken = set()
        for sub in self._get_entry().subentries.values():
            if sub.subentry_type != SUBENTRY_TYPE_SKILL:
                continue
            if sub.subentry_id == exclude_id or sub.data.get(CONF_SET) != set_id:
                continue
            slug = stored_slug(skill_record(sub))
            if slug:
                taken.add(slug)
        return taken

    def _schema(self) -> vol.Schema:
        choices = _set_choices(self._get_entry())
        if not choices:
            # Reaching this dialog with no set is possible only from the domain
            # page; the form says so rather than offering an empty dropdown.
            return vol.Schema(
                {
                    vol.Required(CONF_SET): SelectSelector(
                        SelectSelectorConfig(
                            options=[{"value": "", "label": "Add a skill set first"}],
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(CONF_NAME): str,
                    vol.Required(CONF_DESCRIPTION): str,
                    vol.Required(CONF_BODY): TemplateSelector(),
                }
            )
        return _skill_schema(choices)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="user", data_schema=self._schema())
        return await self._write_skill(user_input, exclude_id=None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit the skill, or move it to another set."""
        subentry = self._get_reconfigure_subentry()
        schema = self.add_suggested_values_to_schema(
            self._schema(),
            {
                CONF_SET: self._owning_set_id(),
                CONF_NAME: subentry.title,
                CONF_DESCRIPTION: subentry.data.get(CONF_DESCRIPTION, ""),
                CONF_BODY: subentry.data.get(CONF_BODY, ""),
            },
        )
        if user_input is None:
            return self.async_show_form(
                step_id="reconfigure",
                data_schema=schema,
                description_placeholders={"slug": str(subentry.data.get(CONF_SLUG) or "")},
            )
        return await self._write_skill(user_input, exclude_id=subentry.subentry_id)

    async def _write_skill(
        self, user_input: dict[str, Any], exclude_id: str | None
    ) -> SubentryFlowResult:
        """Validate one skill and store it as this row, moving it if asked."""
        step = "user" if exclude_id is None else "reconfigure"
        schema = self._schema()
        set_id = str(user_input.get(CONF_SET) or "")
        sets = sets_of(self._get_entry().subentries.values())
        if set_id not in sets:
            return self._refuse(step, schema, user_input, "unknown_set")

        name = str(user_input.get(CONF_NAME) or "").strip()
        if len(name) > MAX_SKILL_NAME:
            return self._refuse(step, schema, user_input, "name_too_long")

        skill, errors = validate_skill(
            {
                CONF_NAME: user_input.get(CONF_NAME),
                CONF_DESCRIPTION: user_input.get(CONF_DESCRIPTION),
                CONF_BODY: user_input.get(CONF_BODY),
            },
            self._taken_slugs(set_id, exclude_id),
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
            return self._refuse_with_reasons(step, schema, user_input, error, errors)

        # The row's data, written from the validated skill field by field.
        # `name` is deliberately absent: the row title is the name (see below),
        # and storing it twice is how the two would drift apart.
        data = {
            CONF_SET: set_id,
            CONF_SLUG: skill.slug,
            CONF_DESCRIPTION: skill.description,
            CONF_BODY: skill.body,
        }
        if exclude_id is None:
            return self.async_create_entry(title=skill.name, data=data)
        return self.async_update_and_abort(
            self._get_entry(),
            self._get_reconfigure_subentry(),
            title=skill.name,
            data_updates=data,
        )
