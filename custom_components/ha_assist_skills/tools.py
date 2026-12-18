"""Skill-declared capabilities, as real tools on the bundle's API.

A skill's procedure names what to use; a declared tool is the one case where we
hand the assistant something to call. The author writes a Home Assistant action,
the fields they pin, and the fields the assistant may supply — and the tool's
schema is built from that, the same way core's own tools declare theirs
(`components/config/llm.py`: a schema of required and optional keys, each with a
description and a validator, coerced by calling the schema inside the call).

The scope is the whole point. Enabling the core "Home Assistant" API would give
an assistant every action in the registry (and fail the turn outright for a
non-admin caller, since that API requires admin). A skill grants itself exactly
the actions it names, and nothing else gains them.

One action per tool. A capability that needs several steps is a script: Home
Assistant exposes exposed scripts as tools by itself (`components/script/llm.py`),
with the UI's code assistance and validation behind them, so a second mechanism
here would only be worse.

A parameter costs prompt tokens on every turn the bundle is enabled for, so the
author declares few of them and each description stays short. Where the action
offers a closed set of values, `enum` says so: the model is told the options
instead of guessing and being refused.

Equality is defined over the whole declaration, so when two bundles declare the
same capability `MergedAPI` collapses them into one tool instead of shipping two
namespaced copies (`helpers/llm.py:570`). A different parameter list is a
different tool, because it answers a different question.
"""

from __future__ import annotations

import logging
from typing import Any, override

import probatio
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm

from .const import DOMAIN, TOOL_NAME_PREFIX
from .model import ParameterSpec, ToolSpec

_LOGGER = logging.getLogger(__name__)

# Core's own shape for "a non-empty string, trimmed of what the model padded".
_TEXT = probatio.All(str, probatio.Strip, probatio.NonEmpty())


def parameter_schema(specs: list[ParameterSpec]) -> probatio.Schema:
    """The schema a list of parameter declarations becomes.

    Built as one dict of markers: ``probatio.Schema`` is immutable, so the
    entries are collected first and handed over in one call.
    """
    entries: dict[Any, Any] = {}
    for spec in specs:
        marker = (
            probatio.Required(spec.name, description=spec.description)
            if spec.required
            else probatio.Optional(spec.name, description=spec.description)
        )
        entries[marker] = (
            probatio.All(str, probatio.Strip, probatio.In(list(spec.enum)))
            if spec.enum
            else _TEXT
        )
    return probatio.Schema(entries)


class SkillTool(llm.Tool):
    """One capability a skill declared: one action, its pinned fields, and the
    fields the assistant may fill in."""

    def __init__(self, spec: ToolSpec) -> None:
        self.spec = spec
        self.name = f"{TOOL_NAME_PREFIX}{spec.slug}"
        self.title = spec.name
        self.description = spec.description
        self.parameters = parameter_schema(spec.parameters)
        self.annotations = llm.ToolAnnotations(
            read_only=spec.read_only,
            destructive=not spec.read_only,
            idempotent=spec.read_only,
            open_world=False,
        )
        self.integration = DOMAIN

    def __eq__(self, other: Any) -> bool:
        """Two identical declarations are the same tool.

        Core dedupes merged tools by equality; without this, two bundles that
        declare the same action with the same fields would each reach the model.
        The parameters and description are part of it because a tool that takes
        different arguments is not the same tool.
        """
        if not isinstance(other, SkillTool):
            return NotImplemented
        return (
            self.spec.action == other.spec.action
            and self.spec.data == other.spec.data
            and self.spec.description == other.spec.description
            and [
                (p.name, p.description, p.required, tuple(p.enum))
                for p in self.spec.parameters
            ]
            == [
                (p.name, p.description, p.required, tuple(p.enum))
                for p in other.spec.parameters
            ]
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.spec.action,
                tuple(sorted(self.spec.data.items())),
                self.spec.description,
                tuple(
                    (p.name, p.description, p.required, tuple(p.enum))
                    for p in self.spec.parameters
                ),
            )
        )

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

        data = dict(self.spec.data)
        if self.spec.parameters:
            # Calling the schema coerces and refuses in one step, as core's tools
            # do. A refusal is the model's mistake to correct, so it comes back as
            # a tool error naming the field rather than an exception mid-turn.
            try:
                data.update(self.parameters(tool_input.tool_args or {}))
            except probatio.Invalid as err:
                return llm.ToolResult(
                    error=True,
                    data={"message": f"The arguments for '{self.name}' are wrong: {err}"},
                )

        return_response = (
            hass.services.supports_response(domain, action) is not SupportsResponse.NONE
        )
        try:
            response = await hass.services.async_call(
                domain,
                action,
                data,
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
