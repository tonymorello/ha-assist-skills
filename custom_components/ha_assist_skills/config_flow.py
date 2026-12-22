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
from homeassistant.data_entry_flow import section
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
    normalize_tool_name,
    offered_name,
    skill_record,
    stored_slug,
    tool_name,
    valid_tool_name,
    validate_grants,
    validate_skill,
)

DEFAULT_BUNDLE_NAME = "Assist Skills"


_BUNDLE_SCHEMA = vol.Schema(
    {
        vol.Required("bundle_name", default=DEFAULT_BUNDLE_NAME): str,
    }
)

# The skill is authored in one screen: what it says, and — in a collapsed box at
# the bottom — what it may call. The box opens Home Assistant's own searchable
# picker over the action registry. Each row can be renamed and annotated from its
# own menu (the action block's `alias` and `note`); an unnamed row takes the name
# its action derives (`weather.get_forecasts` becomes `weather__get_forecasts`).
# The rule is stated where the picks live.
# The skill's fields, before the boxes are attached. The box itself is attached
# by `_skill_schema`: a collapsed section carrying Home Assistant's own
# ActionSelector. Nothing about an action is typed — the tool a grant becomes is
# built from the action's own registry entry (see tools.py). The editor can hand
# back an action with fields filled in; whatever the author filled is kept as a
# decision (see model.Grant): the field is removed from what the assistant may
# supply and the call uses the author's value.
# The `capabilities` section field must carry NO default: the frontend's
# initial-data builder (compute-initial-ha-form-data.ts) checks a field's
# default before recursing into an expandable's children, so a `default={}`
# there would seed the box with {} and never read the suggested values its
# inner field carries. Absence of the key is what makes an edit prefill; a
# submit with the box untouched simply omits the key, and `_take_grants` reads
# it as an empty pick.
_SKILL_FIELDS: dict[Any, Any] = {
    vol.Required(CONF_NAME): str,
    vol.Required(CONF_DESCRIPTION): str,
    vol.Required(CONF_BODY): TemplateSelector(),
}


def _skill_schema(active_tools: list[str]) -> vol.Schema:
    """The merged form: the skill's text, a read-only mirror of the tools the
    assistant holds right now when there are any, then the picker in a box.

    The mirror sits where the old reference line lived — between the procedure
    and the picker — because it is read while writing, not acted on. An empty
    section carries nothing: heading and description only. It is built from
    stored rows every time the form opens, so it cannot drift from what the
    tools seam will offer — it is the same read.
    """
    fields = dict(_SKILL_FIELDS)
    if active_tools:
        fields[vol.Optional("available")] = section(vol.Schema({}), {"collapsed": True})
    fields[vol.Optional("capabilities")] = section(
        vol.Schema({vol.Optional("actions"): ActionSelector()}), {"collapsed": True}
    )
    return vol.Schema(fields)

# The shape with no active tools anywhere — what a first skill sees. Kept as a
# name because it is also the honest empty case the tests check against.
_SKILL_SCHEMA = _skill_schema([])

# The skill form writes its row from the validated skill, field by field — see
# _write_row. Nothing here enumerates the stored keys.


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
        placeholders: dict[str, str] | None = None,
    ) -> SubentryFlowResult:
        """The model-facing reasons are the ones a human can act on, so they
        travel as placeholders rather than being re-derived here.

        """
        shown = {"reasons": "\n".join(reasons)}
        if granted_by is not None:
            shown["granted_by"] = granted_by
        if placeholders:
            shown.update(placeholders)
        placeholders = shown
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors={"base": error},
            description_placeholders=placeholders,
        )


class SkillSubentryFlow(_RefusingFlow):
    """Author one skill on one screen: the procedure, with the action picker in
    a collapsed box below it.

    The names a grant produces follow the picker's own rule — `weather.get_forecasts`
    is offered as `weather__get_forecasts` — so the rule is stated in the box,
    where the picks live. Nothing about an action is typed: the tool a grant becomes
    is built from the registry when an assistant is asked.
    """

    def __init__(self) -> None:
        # Carried across re-renders: the flow object lives for the whole dialog,
        # so validated picks and the edited row's identifier survive a refused
        # submit, and the form can be re-rendered with the same reference.
        self._granted: list[Grant] = []
        self._exclude_id: str | None = None
        self._slug: str | None = None
        self._skill: Any = None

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

    def _granted_tool_names(self, exclude_id: str | None) -> set[str]:
        """Names this bundle already offers — renamed or derived, either.

        A bundle must offer each tool under one name only: two rows sharing a
        name would leave a procedure unable to say which tool it means. Derived
        names are unique by construction (actions are unique in a bundle), so
        this set only ever blocks a Rename onto a name another row holds.
        """
        names: set[str] = set()
        for sub in self._get_entry().subentries.values():
            if getattr(sub, "subentry_type", None) != SUBENTRY_TYPE_SKILL:
                continue
            if sub.subentry_id == exclude_id:
                continue
            for grant in grants_of_row(sub.data.get(CONF_ACTIONS)):
                names.add(offered_name(grant))
        return names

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

    def _active_tool_names(self) -> list[str]:
        """Every tool the assistant can call right now: the grants of every
        skill row of every enabled bundle, spelled as the author must write
        them. Read live from stored rows; the mirror cannot drift."""
        names: list[str] = []
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            # ConfigEntry carries `disabled_by`, not a `disabled` flag: any
            # reason at all means the bundle offers nothing.
            if entry.disabled_by is not None:
                continue
            for sub in entry.subentries.values():
                if getattr(sub, "subentry_type", None) != SUBENTRY_TYPE_SKILL:
                    continue
                for grant in grants_of_row(sub.data.get(CONF_ACTIONS)):
                    name = offered_name(grant)
                    if name not in names:
                        names.append(name)
        return sorted(names)

    def _reference(self) -> dict[str, str]:
        """The placeholders the merged form needs: on an edit, the identifier
        naming which skill this is, and the list the mirror box renders."""
        placeholders = {}
        if self._slug is not None:
            placeholders["slug"] = self._slug
        tools = self._active_tool_names()
        if tools:
            placeholders["tools"] = "\n".join(f"- {name}" for name in tools)
        return placeholders

    def _skill_form(
        self, step: str, suggested: dict[str, Any] | None
    ) -> SubentryFlowResult:
        """The one form: the skill's text, with the picker in a collapsed box.

        The picker opens on what the row already grants, in the shape the editor
        itself writes: passing bare ids opens it on an empty list, and the
        skill's grants would look as though they had gone missing.
        """
        return self.async_show_form(
            step_id=step,
            data_schema=self.add_suggested_values_to_schema(
                _skill_schema(self._active_tool_names()), suggested,
            ),
            description_placeholders=self._reference(),
        )

    async def _take_grants(
        self, user_input: dict[str, Any], exclude_id: str | None, step: str
    ) -> SubentryFlowResult | None:
        """Hold what was picked, or refuse it."""
        owners = self._granted_action_owners(exclude_id)
        picks = (user_input.get("capabilities") or {}).get("actions")
        grants, refused = validate_grants(picks, owners)
        if refused:
            # The reasons are exact phrases from validate_grants — the same seam
            # _take_skill uses, matched rather than guessed at.
            action, why = next(iter(refused.items()))
            if why.startswith("already granted"):
                error = "action_taken"
            elif why.startswith("a skill grants at most"):
                error = "actions_too_many"
            elif why.startswith("its note is over"):
                error = "tool_note_too_long"
            else:
                error = "action_invalid"
            granted_by = why.split("'")[1] if why.startswith("already granted") else ""
            schema = _skill_schema(self._active_tool_names())
            return self._refuse_with_reasons(
                step,
                schema,
                user_input,
                error,
                [f"'{action}' is {why}."],
                granted_by=granted_by or "another skill",
                placeholders=self._reference(),
            )

        # Nothing to check when nothing was picked: the lookup is a whole
        # registry read, and an empty pick is the normal way to finish a skill.
        unknown = await self._unknown_actions([grant.action for grant in grants]) if grants else []
        if unknown:
            schema = _skill_schema(self._active_tool_names())
            return self._refuse_with_reasons(
                step,
                schema,
                user_input,
                "action_unknown",
                unknown,
                placeholders=self._reference(),
            )

        # Names last: they belong only to what survived the other checks. A
        # Rename must be a name a provider accepts — slugifying free text would
        # silently break the procedure that names it — and no two tools of one
        # bundle may share a name, whether it was chosen or derived.
        taken_names = self._granted_tool_names(exclude_id)
        used: set[str] = set()
        for grant in grants:
            # Case is corrected here, once: the stored row, the offered name,
            # and the collision check all see the same lowercase text.
            name = (
                normalize_tool_name(grant.alias)
                if grant.alias
                else tool_name(grant.action)
            )
            if grant.alias and not valid_tool_name(name):
                schema = _skill_schema(self._active_tool_names())
                return self._refuse_with_reasons(
                    step,
                    schema,
                    user_input,
                    "tool_name_invalid",
                    [
                        f"'{grant.action}' was renamed to '{grant.alias}'. A "
                        "tool name uses only lowercase letters, digits, _ and "
                        "-, up to 64 characters.",
                    ],
                    placeholders=self._reference(),
                )
            if name in taken_names or name in used:
                schema = _skill_schema(self._active_tool_names())
                return self._refuse_with_reasons(
                    step,
                    schema,
                    user_input,
                    "tool_name_taken",
                    [
                        f"'{name}' is already a tool name in this bundle. "
                        "Rename one of the rows so each tool has its own.",
                    ],
                    placeholders=self._reference(),
                )
            used.add(name)
            # Every row that saves carries its name: an unnamed row is stored
            # under the canonical name it was offered, so the row itself shows
            # what the assistant calls it, and changing it later is the same
            # edit. A hand-written name is stored normalised (lowercase); a
            # derived one is byte-identical to the fallback — an annotation of
            # the derivation, not a departure from it.
            grant.alias = name

        self._granted = grants
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        self._exclude_id = None
        self._slug = None
        if user_input is None:
            return self._skill_form("user", None)
        refused = await self._take_grants(user_input, exclude_id=None, step="user")
        if refused is not None:
            return refused
        refused = await self._take_skill(user_input, exclude_id=None, step="user")
        if refused is not None:
            return refused
        return self._write_row(self._granted, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Edit the skill, opened on the whole row: its text and its grants."""
        subentry = self._get_reconfigure_subentry()
        self._exclude_id = subentry.subentry_id
        # A row written by this flow stores the identifier; an older one may
        # not, and then its title is what it derives from.
        self._slug = str(
            subentry.data.get(CONF_SLUG) or stored_slug(skill_record(subentry))
        )
        if user_input is None:
            # The reference line for an edit is the row's own grants: they are
            # what the author is writing against, and a refusal that follows
            # re-renders from the same list until a submit replaces it.
            granted = grants_of_row(subentry.data.get(CONF_ACTIONS))
            self._granted = granted
            return self._skill_form(
                "reconfigure",
                {
                    CONF_NAME: subentry.title,
                    CONF_DESCRIPTION: subentry.data.get(CONF_DESCRIPTION, ""),
                    CONF_BODY: subentry.data.get(CONF_BODY, ""),
                    "capabilities": {"actions": [g.as_config() for g in granted]},
                },
            )
        refused = await self._take_grants(
            user_input, exclude_id=subentry.subentry_id, step="reconfigure"
        )
        if refused is not None:
            return refused
        refused = await self._take_skill(
            user_input, exclude_id=subentry.subentry_id, step="reconfigure"
        )
        if refused is not None:
            return refused
        return self._write_row(self._granted, subentry.subentry_id)

    async def _take_skill(
        self, user_input: dict[str, Any], exclude_id: str | None, step: str
    ) -> SubentryFlowResult | None:
        """Hold the skill, or refuse it."""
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
            schema = _skill_schema(self._active_tool_names())
            return self._refuse_with_reasons(
                step,
                schema,
                user_input,
                error,
                errors,
                placeholders=self._reference(),
            )

        self._skill = skill
        return None

    def _write_row(self, grants: list[Grant], exclude_id: str | None) -> SubentryFlowResult:
        """Store the skill and the actions it grants as this row."""
        skill = self._skill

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
