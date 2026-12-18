"""Skill-declared capabilities, as real tools on the bundle's API.

A skill's procedure names what to use; a declared tool is the one case where we
hand the assistant something to call. The author writes a Home Assistant action
and its fields — `weather.get_forecasts` with `type: twice_daily` and an
`entity_id` — and the assistant gets a tool with no arguments, whose name says
where it came from. This is how a skill reaches data no entity carries: a
forecast is a service response, not state, and the read-only path an assistant
without the admin API has cannot produce it.

The scope is the whole point. Enabling the core "Home Assistant" API would give
an assistant every action in the registry (and fail the turn outright for a
non-admin caller, since that API requires admin). A skill grants itself exactly
the actions it names, and nothing else gains them.

One tool per declaration, no arguments: the fields are written when the skill is
authored, by someone who knows which entity and which forecast type. Leaving the
model to invent them would need a schema per field and a description per schema,
paid for on every prompt.

Equality is defined over the declaration, so when two bundles declare the same
capability, `MergedAPI` collapses them into one tool instead of shipping two
namespaced copies of it (`helpers/llm.py:570`). Different definitions stay
separate, because they are different.
"""

from __future__ import annotations

import logging
from typing import Any, override

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm

from .const import DOMAIN, TOOL_NAME_PREFIX
from .model import ToolSpec

_LOGGER = logging.getLogger(__name__)


class SkillTool(llm.Tool):
    """One capability a skill declared: a fixed action, with its fields."""

    def __init__(self, spec: ToolSpec) -> None:
        self.spec = spec
        self.name = f"{TOOL_NAME_PREFIX}{spec.slug}"
        self.title = spec.name
        self.description = spec.description
        self.annotations = llm.ToolAnnotations(
            read_only=spec.read_only,
            destructive=not spec.read_only,
            idempotent=spec.read_only,
            open_world=False,
        )
        self.integration = DOMAIN

    def __eq__(self, other: Any) -> bool:
        """Two declarations of the same capability are the same tool.

        Core dedupes merged tools by equality; without this, two bundles that
        declare the same action would each reach the model.
        """
        if not isinstance(other, SkillTool):
            return NotImplemented
        return self.spec.action == other.spec.action and self.spec.data == other.spec.data

    def __hash__(self) -> int:
        return hash((self.spec.action, tuple(sorted(self.spec.data.items()))))

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext
    ) -> llm.ToolResult:
        domain, _, action = self.spec.action.partition(".")

        # Checked again here: an action can be gone by the time the assistant
        # decides to call it, and a stale row should say so rather than raise.
        if not hass.services.has_service(domain, action):
            return llm.ToolResult(
                error=True,
                data={
                    "message": (
                        f"The action '{self.spec.action}' this tool was written for "
                        "no longer exists. A human needs to correct the skill."
                    )
                },
            )

        return_response = (
            hass.services.supports_response(domain, action) is not SupportsResponse.NONE
        )
        try:
            response = await hass.services.async_call(
                domain,
                action,
                dict(self.spec.data),
                blocking=True,
                context=llm_context.context,
                return_response=return_response,
            )
        except HomeAssistantError as err:
            # The action's own failure is the model's to report and the human's
            # to fix; the message names the action so neither guesses.
            return llm.ToolResult(
                error=True,
                data={"message": f"'{self.spec.action}' failed: {err}"},
            )

        if return_response:
            return llm.ToolResult(data={"response": response})
        return llm.ToolResult(data={"success": True})


def skill_tools(specs: list[ToolSpec]) -> list[llm.Tool]:
    """Tool objects for a bundle's declarations, in declaration order."""
    return [SkillTool(spec) for spec in specs]
