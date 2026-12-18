"""One LLM API per skill set: the index of its skills, and a reader for bodies.

The set is the unit an assistant enables. Home Assistant builds that list from
the registered APIs — `llm.async_get_apis()` feeds the agent's multi-select in
ha-local-openai's config flow, and `MergedAPI` merges whatever is chosen — so
registering one API per set is what puts "Skills: Kitchen" in front of a human
as a checkbox. Nothing here is enabled by default: unchecked, neither the index
nor the reader reaches that assistant's prompt.

The API reads its subentry live on every prompt, so editing a skill needs no
re-registration. Only adding, removing, or renaming a set does, because that is
what changes the API list.

This integration executes nothing. A skill's procedure names capabilities Home
Assistant already exposes (scripts, entities, `homeassistant__search_actions`);
we contribute know-how, and the agent does the work.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, override

import voluptuous as vol

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, TemplateError
from homeassistant.helpers import config_validation as cv, llm

from .const import DOMAIN, SUBENTRY_TYPE_SET
from .model import (
    SkillSet,
    find_skill,
    index_text,
    parse_set,
    render_body,
    skills_for_set,
    slug_for,
)

_LOGGER = logging.getLogger(__name__)


class ReadSkillTool(llm.Tool):
    """Return one skill's full procedure, rendered."""

    name = "skills_read"
    title = "Read a skill"
    description = (
        "Return a skill's full procedure, rendered. Pass the slug from the "
        "Skills section. Read it before acting on a task it covers."
    )
    annotations = llm.ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    integration = DOMAIN
    parameters = vol.Schema(
        {
            vol.Required("skill"): cv.string,
        }
    )

    def __init__(self, current_set: Callable[[], SkillSet]) -> None:
        # A callable, not a snapshot: a prompt built from a stale set would
        # read a skill the human has since edited away.
        self._current_set = current_set

    @staticmethod
    def _error(message: str) -> llm.ToolResult:
        return llm.ToolResult(error=True, data={"message": message})

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        skill_set = self._current_set()
        ref = str((tool_input.tool_args or {}).get("skill", ""))
        skill = find_skill(skill_set, ref)
        if skill is None:
            known = ", ".join(s.slug for s in skill_set.skills) or "none — this set is empty"
            return self._error(
                f"No skill '{ref}' in this set. Its skills are: {known}."
            )
        try:
            body = render_body(hass, skill)
        except TemplateError as err:
            # The model can be told to fix nothing; the human edits the skill.
            return self._error(
                f"The skill '{skill.slug}' could not be rendered: {err}. "
                "A human needs to correct it in the Assist Skills integration page."
            )
        return llm.ToolResult(
            data={"slug": skill.slug, "name": skill.name, "body": body}
        )


class SetAPI(llm.API):
    """One skill set, presented as an API an assistant can be given."""

    def __init__(
        self,
        hass: HomeAssistant,
        subentry: Any,
        records_provider: Callable[[], list[dict[str, Any]]],
        api_id: str | None = None,
    ) -> None:
        super().__init__(
            hass=hass,
            id=api_id or api_id_for(subentry),
            name=f"Skills: {subentry.title}",
        )
        self._subentry = subentry
        # A callable, not a snapshot: skills are separate rows now, and a prompt
        # built from a stale list would offer a skill the human has since moved
        # away or renamed.
        self._records = records_provider

    @override
    async def async_get_api_instance(
        self, llm_context: llm.LLMContext
    ) -> llm.APIInstance:
        skill_set, errors = parse_set(self._subentry, self._records())
        for err in errors:
            _LOGGER.error("Assist Skills: %s", err)

        # An empty set stays visible with no tools: the assistant learns the
        # set exists and that a human has to fill it, rather than guessing.
        tools = [] if not skill_set.skills else [ReadSkillTool(self._live_set)]
        return llm.APIInstance(
            api=self,
            api_prompt=index_text(skill_set),
            llm_context=llm_context,
            tools=tools,
        )

    def _live_set(self) -> SkillSet:
        """Re-read the rows: the reader must see edits made after the prompt."""
        skill_set, _ = parse_set(self._subentry, self._records())
        return skill_set


def api_id_for(subentry: Any) -> str:
    """A stable API id for a set: its title's slug, prefixed by the domain."""
    slug = slug_for(subentry.title) or subentry.subentry_id[:8]
    return f"{DOMAIN}_{slug}"


class SetRegistry:
    """Keeps one registered API per skill set, in step with the config entry."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self._hass = hass
        self._entry = entry
        # subentry_id -> (title, api_id, unregister)
        self._apis: dict[str, tuple[str, str, Callable[[], None]]] = {}

    @property
    def registered(self) -> list[str]:
        """The API ids currently offered to assistants, for logs and tests."""
        return [api_id for _, api_id, _ in self._apis.values()]

    def _provider_for(self, subentry_id: str) -> Callable[[], list[dict[str, Any]]]:
        """Read this set's skill rows as they are, not as they were.

        Skills are separate subentries now, so a set's contents change without
        anything happening to the set. Reading through the entry is what keeps
        the API and the reader current without re-registering on every edit.
        """
        entry = self._entry
        return lambda: skills_for_set(entry.subentries.values(), subentry_id)

    def sync(self) -> None:
        """Register sets that appeared, drop sets that went away or were renamed.

        Renaming changes both the id and the name shown to a human, so the old
        API is unregistered and a new one offered: an assistant that had the
        set selected loses it, which is the honest outcome of renaming it.
        Adding or editing a skill needs nothing — the API reads the rows live.
        """
        wanted = {
            sub.subentry_id: sub
            for sub in self._entry.subentries.values()
            if sub.subentry_type == SUBENTRY_TYPE_SET
        }

        for subentry_id, (title, _, unregister) in list(self._apis.items()):
            current = wanted.get(subentry_id)
            if current is None or current.title != title:
                unregister()
                del self._apis[subentry_id]

        taken = {api_id for _, api_id, _ in self._apis.values()}
        for subentry_id, sub in wanted.items():
            if subentry_id in self._apis:
                continue
            api_id = api_id_for(sub)
            if api_id in taken:
                # Two titles that slugify alike: the second keeps its own id so
                # both stay selectable rather than one failing to register.
                api_id = f"{api_id}_{subentry_id[:8]}"
            try:
                unregister = llm.async_register_api(
                    self._hass,
                    SetAPI(
                        self._hass, sub, self._provider_for(subentry_id), api_id=api_id
                    ),
                )
            except HomeAssistantError as err:
                _LOGGER.error(
                    "Assist Skills could not offer the set '%s': %s", sub.title, err
                )
                continue
            self._apis[subentry_id] = (sub.title, api_id, unregister)
            taken.add(api_id)

        counts = {
            title: len(skills_for_set(self._entry.subentries.values(), subentry_id))
            for subentry_id, (title, _, _) in self._apis.items()
        }
        _LOGGER.info(
            "Assist Skills offering %d set(s): %s",
            len(self._apis),
            ", ".join(
                sorted(f"{title} ({n} skill(s))" for title, n in counts.items())
            )
            or "(none)",
        )

    def unregister_all(self) -> None:
        """Drop every API (unload)."""
        for _, _, unregister in list(self._apis.values()):
            unregister()
        self._apis.clear()
