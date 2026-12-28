"""One LLM API per config entry: the index of its skills, and a reader for bodies.

The entry is the unit an assistant enables. Home Assistant builds that list from
the registered APIs — `llm.async_get_apis()` feeds the agent's multi-select in
ha-local-openai's config flow, and `MergedAPI` merges whatever is chosen — so
registering one API per entry is what puts "Skills: Kitchen" in front of a human
as a checkbox. Nothing here is enabled by default: unchecked, neither the index
nor the reader reaches that assistant's prompt.

The API reads its rows live on every prompt, so adding, editing or deleting a
skill needs no re-registration. Renaming the entry changes the name shown to a
human, so the API is offered again under the same id: an assistant that had it
selected keeps it, because the id it stored is not the name.

A skill names capabilities rather than bundling them: a procedure refers to what
Home Assistant already exposes — a script, an entity, `homeassistant__search_actions`
— so it keeps working when the underlying action is rewritten. A skill may also
declare a tool, and that is the one thing here that runs something: the action
the author wrote, with the fields the author wrote, and nothing else. The agent
still decides when to call it.

A skill's tools are gated on reading it: an instance offers `skills_read` and
nothing else until a skill has been read in that conversation. The read joins
the skill's tools to the session's live API instance — `read_skill` runs inside
the chat log's context, and core resolves tool names from that instance at call
time — so a tool is callable in the same turn that read its skill, with nothing
changed in core or in the agent integration. Home Assistant pins the instance
per conversation (ChatLog caches it so providers can cache the prompt), which
is why the join happens at the read, not at the next build: reading records
the skill against the conversation id so an instance rebuilt later — after a
restart, a changed cache key — still starts from what that conversation
unlocked.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, override

import voluptuous as vol

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, TemplateError
from homeassistant.helpers import config_validation as cv, llm

from .const import CONF_API_ID, DOMAIN
from .model import (
    Skill,
    SkillBundle,
    find_skill,
    index_text,
    parse_bundle,
    render_body,
    skills_of,
    slug_for,
)
from .tools import grant_tools

_LOGGER = logging.getLogger(__name__)


def _active_session() -> tuple[str | None, Any | None]:
    """The conversation id, and the API instance of the running chat log.

    Core sets `conversation.chat_log.current_chat_log` around every request,
    and a tool call runs inside it — that is how a read reaches the session
    Home Assistant pinned to this conversation. Outside a conversation (a
    task entity, a test) there is none, which callers treat as no unlocking.
    """
    try:
        from homeassistant.components.conversation.chat_log import (  # noqa: PLC0415
            current_chat_log,
        )
    except ImportError:  # a core without the contextvar: reads stay page-only
        return None, None
    chat_log = current_chat_log.get()
    if chat_log is None:
        return None, None
    return chat_log.conversation_id, getattr(chat_log, "llm_api", None)


class ReadSkillTool(llm.Tool):
    """Return one skill's full procedure, rendered, and unlock its tools."""

    name = "skills_read"
    title = "Read a skill"
    description = (
        "Return a skill's full procedure, rendered, and make the tools listed "
        "under it callable. Pass the slug from the Skills section. Read it "
        "before acting on a task it covers — the tools join this session the "
        "moment you read, so you may call them in the same turn."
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

    def __init__(
        self,
        bundle_provider: Callable[[], SkillBundle],
        on_read: Callable[[Skill], list[str]] | None = None,
    ) -> None:
        # A callable, not a snapshot: a prompt built from stale rows would read
        # a skill the human has since edited away.
        self._bundle = bundle_provider
        # What a read unlocks: names joined to the live session, if any. Held
        # as a callback so the tool stays a reader and the state lives with
        # the API that owns the bundle.
        self._on_read = on_read

    @staticmethod
    def _error(message: str) -> llm.ToolResult:
        return llm.ToolResult(error=True, data={"message": message})

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        bundle = self._bundle()
        ref = str((tool_input.tool_args or {}).get("skill", ""))
        skill = find_skill(bundle, ref)
        if skill is None:
            known = ", ".join(s.slug for s in bundle.skills) or "none — this bundle is empty"
            return self._error(
                f"No skill '{ref}' in this bundle. Its skills are: {known}."
            )
        try:
            body = render_body(hass, skill)
        except TemplateError as err:
            # The model can be told to fix nothing; the human edits the skill.
            return self._error(
                f"The skill '{skill.slug}' could not be rendered: {err}. "
                "A human needs to correct it in the Assist Skills integration page."
            )
        # Unlock before answering: the tool call itself is what joins the
        # session, and the result stating what became callable is the model's
        # cue to use it now. Names already in the session are not repeated.
        unlocked = self._on_read(skill) if self._on_read is not None else []
        data: dict[str, Any] = {"slug": skill.slug, "name": skill.name, "body": body}
        if unlocked:
            data["tools"] = unlocked
        return llm.ToolResult(data=data)


class EntryAPI(llm.API):
    """One config entry's skills, presented as an API an assistant can be given."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: Any,
        api_id: str,
    ) -> None:
        super().__init__(hass=hass, id=api_id, name=f"Skills: {entry.title}")
        self._entry = entry
        # conversation id -> the slugs read in it. Home Assistant pins one API
        # instance per conversation, so this is what a rebuilt instance reads
        # to start from where the conversation left off: unlocking never walks
        # backwards. It lives here rather than in the chat log because the
        # instance itself is the stateful object and this API owns it.
        self._read: dict[str, set[str]] = {}

    def _bundle(self) -> SkillBundle:
        """Re-read the rows: a prompt and a reader must see the current state."""
        bundle, errors = parse_bundle(
            self._entry.title, skills_of(self._entry.subentries.values())
        )
        for err in errors:
            _LOGGER.error("Assist Skills: %s", err)
        return bundle

    def _unlock(self, skill: Skill) -> list[str]:
        """Record the read, and join this skill's tools to the live session.

        The read runs inside the chat log's context, so the session's instance
        is reachable through core's contextvar. Core resolves a tool name from
        that instance at call time, so tools appended here are callable in the
        same turn that read their skill, and the next request's wire re-forms
        from the same list — nothing in core or the agent integration changes.
        A name the session already holds is left alone: two skills sharing a
        tool by redeclaration share the one copy already there.
        """
        conversation_id, instance = _active_session()
        if conversation_id is None:
            # Not a conversation: no session to join. The read still returns
            # the procedure, which is all a task entity asked for.
            return []
        self._read.setdefault(conversation_id, set()).add(skill.slug)
        if instance is None:
            return []
        present = {tool.name for tool in instance.tools}
        added = [
            tool
            for tool in grant_tools(self.hass, skill.grants)
            if tool.name not in present
        ]
        instance.tools.extend(added)
        return [tool.name for tool in added]

    @override
    async def async_get_api_instance(
        self, llm_context: llm.LLMContext
    ) -> llm.APIInstance:
        bundle = self._bundle()

        # A skill's tools enter the registry only after the skill has been
        # read. A fresh instance therefore offers the reader alone; one
        # rebuilt for a conversation that already read skills starts with
        # those skills' tools, from the read state.
        tools = [] if not bundle.skills else [ReadSkillTool(self._bundle, self._unlock)]
        conversation_id, _ = _active_session()
        read = self._read.get(conversation_id, ()) if conversation_id else set()
        if read:
            tools.extend(
                grant_tools(
                    self.hass,
                    [g for s in bundle.skills if s.slug in read for g in s.grants],
                )
            )
        # The actions the bundle grants become tools here, per instance, read from
        # the live registry: an edited skill changes what the assistant is offered
        # on its next prompt with no re-registration, and an action that stops
        # existing simply stops being offered.
        return llm.APIInstance(
            api=self,
            api_prompt=index_text(bundle),
            llm_context=llm_context,
            tools=tools,
            # A provider renders a tool's parameters into JSON through this hook.
            # Without it, `to_openapi` meets a Selector object and raises — which
            # would break every prompt of an agent given this bundle. Core merges
            # the serializers of the APIs an agent has enabled, so an API that
            # offers none is only safe when another covers it; every granted tool
            # here has selectors, so this one covers itself.
            custom_serializer=llm.selector_serializer,
        )


def api_id_for(entry: Any) -> str:
    """The API id of an entry: the one it was given, else its title's slug.

    The id is generated once and stored in the entry's data so that renaming a
    bundle changes what a human reads, not what every assistant has selected.
    """
    stored = entry.data.get(CONF_API_ID)
    if stored:
        return str(stored)
    slug = slug_for(entry.title) or entry.entry_id[:8]
    return f"{DOMAIN}_{slug}"


class EntryAPIRegistry:
    """Keeps the entry's API offered, and in step with its name."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        self._hass = hass
        self._entry = entry
        # (title, api_id, unregister) while offered, None otherwise.
        self._current: tuple[str, str, Callable[[], None]] | None = None

    @property
    def registered_api_id(self) -> str | None:
        """The API id currently offered, for logs and tests."""
        return None if self._current is None else self._current[1]

    def sync(self) -> None:
        """Offer the entry's API; re-offer it if the entry was renamed.

        Adding or editing a skill needs nothing — the API reads the rows live.
        A rename only refreshes the display name: the id is the one stored on
        the entry, so assistants keep their selection.
        """
        api_id = api_id_for(self._entry)
        title = self._entry.title

        if self._current is not None:
            current_title, _, unregister = self._current
            if current_title == title:
                return
            unregister()
            self._current = None

        try:
            unregister = llm.async_register_api(
                self._hass, EntryAPI(self._hass, self._entry, api_id)
            )
        except HomeAssistantError as err:
            _LOGGER.error(
                "Assist Skills could not offer '%s' (id %s): %s", title, api_id, err
            )
            return

        self._current = (title, api_id, unregister)
        count = len(skills_of(self._entry.subentries.values()))
        _LOGGER.info(
            "Assist Skills offering '%s' as %s with %d skill(s)", title, api_id, count
        )

    def unregister(self) -> None:
        """Drop the API (unload)."""
        if self._current is not None:
            self._current[2]()
            self._current = None
