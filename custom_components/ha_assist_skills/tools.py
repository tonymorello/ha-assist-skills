"""Capabilities a skill grants, taken from what Home Assistant already documents.

Each grant names an action and whatever the author filled in while picking it. The
tool is built from the action's own entry in Home Assistant's service-description cache — the
same source core's action tools read (`helpers/llm.py::ActionTool`): the fields
are the action's fields, validated by the selectors the action declares. What the
action acts on is passed as a `target`, which core resolves the way a script's
target is resolved (an area or a device becomes its entities).

So nothing here is authored. Two things the cache does not hand over are handled
where they are needed, and both are stated rather than hidden:

- **Description.** Only a minority of the live registry's actions carry prose in
  the cache — `services.yaml` stopped being written for most integrations, and the
  human text the automation editor shows comes from the frontend's own
  translations. A tool the model cannot read cannot be chosen, so an action with
  no description gets one assembled from its own schema: its name, its fields, the
  values a select field offers, and whether it returns an answer.
- **Target.** The registry keeps `target` beside `fields`, and core's
  `_get_cached_action_parameters` reads only `fields` — so an action tool built
  the plain way could not name what it acts on. Adding it is the one piece here
  that assembles rather than inherits. The registry's entity filters are reused
  minus `supported_features`: the registry writes feature integers, the selector
  wants a different shape, and the action refuses an unsupported entity itself.

What the author filled in is pinned: that field, or the target, is removed from
what the assistant may supply, and the call uses the author's value. What was left
blank stays the assistant's. A capability that needs several steps together is a
script: Home Assistant exposes exposed scripts as tools on the Assist API by itself
(`components/script/llm.py`), with its own code editor, `fields:` for parameters,
and `return:` for the answer.

Equality is the offered name plus the declaration (`model.declaration_key`),
so two skills redeclaring one tool collapse into a single copy while the same
action pinned differently stays two tools with two names (`helpers/llm.py`).
"""

from __future__ import annotations

import json
from typing import Any, override

import probatio
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import selector, service
from homeassistant.helpers.llm import ActionTool, LLMContext, ToolInput, ToolResult

from homeassistant.const import CONF_EXCLUDE, TargetKey

from .const import DOMAIN
from .model import Grant, declaration_key, offered_name, offered_title

# The keys a target selector accepts in an entity filter. `supported_features` is
# deliberately absent — see the module docstring.
_TARGET_FILTER_KEYS = ("domain", "integration", "device_class")

# How a pinned target reads to the model, in the order the keys are worth saying.
# An entity id carries its own domain, so it needs no label; the rest are opaque
# ids and do.
_TARGET_WORDS = {
    TargetKey.ENTITY_ID: None,
    TargetKey.DEVICE_ID: "device",
    TargetKey.AREA_ID: "area",
    TargetKey.FLOOR_ID: "floor",
    TargetKey.LABEL_ID: "label",
}


def _target_config(described: dict[str, Any] | None) -> dict[str, Any]:
    """The action's own target limits, in the shape a target selector takes."""
    target = (described or {}).get("target") or {}
    filters: list[dict[str, Any]] = []
    for entry in target.get("entity") or []:
        if not isinstance(entry, dict):
            continue
        kept = {key: entry[key] for key in _TARGET_FILTER_KEYS if entry.get(key)}
        if kept:
            filters.append(kept)
    config: dict[str, Any] = {}
    if filters:
        config["entity"] = filters
    if target.get("device"):
        config["device"] = target["device"]
    return config


def _select_options(config: dict[str, Any]) -> list[Any]:
    """The values a field offers, when its selector is a closed list."""
    sel = config.get("selector") or {}
    inner = sel.get("select")
    if isinstance(inner, dict):
        return list(inner.get("options") or [])
    return []


def _field_text(field: str, config: dict[str, Any]) -> str:
    """What the model reads about a field: the action's own text if it has any,
    otherwise the values it offers, otherwise its name."""
    text = config.get("description") or config.get("name")
    if text:
        return str(text)
    options = _select_options(config)
    if options:
        return f"one of {', '.join(str(o) for o in options)}"
    selector_kind = next(iter(config.get("selector") or {}), "")
    if selector_kind == "boolean":
        return "true or false"
    return field


def _parameters(described: dict[str, Any] | None, grant: Grant) -> probatio.Schema:
    """The action's fields, with the selectors it declares, plus its target.

    Built as one dict of markers — `probatio.Schema` is immutable — following core's
    `_get_cached_action_parameters`, which puts real selectors in a tool's
    parameters. This is the one place we add to what core gives: `target` lives
    beside `fields` in the registry and core's reader skips it.

    Whatever the skill pinned is absent here on purpose. A field the assistant
    cannot change is not offered: leaving it in the schema would invite a value
    that the call then ignores, which reads to the model as a choice it made.
    """
    schema: dict[probatio.Marker, Any] = {}
    for field, config in ((described or {}).get("fields") or {}).items():
        if not isinstance(config, dict) or field in grant.data:
            continue
        text = _field_text(field, config)
        marker: probatio.Marker
        if config.get("required"):
            marker = probatio.Required(field, description=text)
        else:
            marker = probatio.Optional(field, description=text)
        schema[marker] = (
            selector.selector(config["selector"])
            if "selector" in config
            else probatio.Any(str, int, float, bool, list, dict)
        )

    if (described or {}).get("target") is not None and not grant.target:
        config = _target_config(described)
        limits = [
            f"{key}: {'/'.join(str(v) for v in value) if isinstance(value, list) else value}"
            for entry in config.get("entity", [])
            for key, value in entry.items()
        ]
        text = "What the action acts on: entity_id, device_id or area_id."
        if limits:
            text += f" Limited to {'; '.join(limits)}."
        schema[probatio.Optional("target", description=text)] = selector.TargetSelector(config)
    return probatio.Schema(schema)


def _value_text(value: Any) -> str:
    """A value as it reads, not as our interpreter prints it.

    A model choosing a call needs the identifier or the number; quotes and braces
    are our representation, and a string that looks like a Python literal invites
    it to reproduce the repr instead of the value.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        # Ids read as a plain list; a list of numbers is one value (an rgb triple),
        # so it keeps its brackets rather than becoming three loose ones.
        if all(isinstance(item, str) for item in value):
            return ", ".join(value)
        return json.dumps(list(value))
    if isinstance(value, dict):
        return json.dumps(value)
    return str(value)


def _target_text(target: dict[str, Any]) -> str:
    """What the action acts on, in the words the target means.

    Entity ids carry their domain, so they need no label; devices, areas, floors
    and labels are opaque ids and do. An excluded target is the house minus what
    is listed — saying that is shorter than listing the alternative.
    """
    named = [
        _value_text(target[key])
        if word is None
        else f"{word} {_value_text(target[key])}"
        for key, word in _TARGET_WORDS.items()
        if key in target
    ]
    if not named:
        return _value_text(target)
    if target.get(CONF_EXCLUDE):
        return "everything except " + ", ".join(named)
    return ", ".join(named)


def _pinned_text(grant: Grant) -> str:
    """What the skill already decided, so the model does not look for it."""
    decided = [f"{field}={_value_text(value)}" for field, value in grant.data.items()]
    if grant.target:
        decided.append(f"acts on {_target_text(grant.target)}")
    if not decided:
        return ""
    return (
        "Already decided by the skill, not yours to supply: "
        + ", ".join(decided)
        + "."
    )


def _description(grant: Grant, described: dict[str, Any] | None) -> str:
    """A description assembled from the action's own schema, for the actions that
    document nothing.

    Mechanical on purpose: it states what the tool does and what it needs, and
    leaves *when* to use it to the skill's procedure — which is the half only a
    human can write.
    """
    action_id = grant.action
    parts = [f"Call {action_id}."]
    named: list[str] = []
    for field, config in ((described or {}).get("fields") or {}).items():
        if not isinstance(config, dict):
            continue
        options = _select_options(config)
        hint = f" (one of {', '.join(str(o) for o in options)})" if options else ""
        named.append(f"{field}{hint}" if config.get("required") else f"{field}{hint} (optional)")
    if named:
        parts.append("Fields: " + ", ".join(named) + ".")
    if (described or {}).get("target") is not None and not grant.target:
        parts.append("Pass what it acts on in 'target'.")
    if (described or {}).get("response") is not None:
        parts.append("The action's answer is returned in the result.")
    return " ".join(parts)


class ActionGrantTool(ActionTool):
    """One action, offered as a tool with the parameters that action declares."""

    def __init__(
        self, hass: HomeAssistant, grant: Grant, described: dict[str, Any] | None
    ) -> None:
        action_id = grant.action
        domain, _, name = action_id.partition(".")
        super().__init__(hass, domain, name)
        # The tool belongs to this integration even though it performs another
        # integration's action; core files a repair issue for an API whose tools
        # do not name their own integration (`components/llm/__init__.py:116`).
        self.integration = DOMAIN
        self._action_id = action_id
        self._grant = grant
        # The row's Rename is the name; without one, the derived name stands.
        # The title is friendly text either way, never the raw name.
        self.name = offered_name(grant)
        self.title = offered_title(grant)
        self.parameters = _parameters(described, grant)
        if not self.description:
            self.description = _description(grant, described)
        # Whether the action documents itself or not, a value the skill decided is
        # absent from the parameters — so the model is told, rather than left to
        # look for a field that is no longer there.
        pinned = _pinned_text(grant)
        if pinned:
            self.description = f"{self.description} {pinned}"
        # The row's Add note is the author's own guidance, last because it is
        # written knowing everything above it.
        if grant.note:
            self.description = f"{self.description} {grant.note}"

    @override
    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Call the action the way a script step would."""
        domain, _, name = self._action_id.partition(".")
        # First whether the action exists: a row can outlive the integration that
        # provided it, and that is the fact the assistant needs whatever
        # arguments it guessed. Core checks after its template renders, which
        # awaits; nothing here awaits before this point.
        if not hass.services.has_service(domain, name):
            return ToolResult(
                error=True,
                data={
                    "message": f"The action '{self._action_id}' no longer exists. "
                    "A human needs to correct the skill."
                },
            )

        # A refusal is the model's mistake to correct, so it comes back as a tool
        # error naming the field rather than an exception in the middle of a turn.
        try:
            args = self.parameters(tool_input.tool_args or {})
        except probatio.Invalid as err:
            return ToolResult(
                error=True,
                data={"message": f"'{self._action_id}' was called with: {err}"},
            )

        # Core's own rule (`CallActionTool`): ask for a response only where the
        # action can give one.
        return_response = (
            hass.services.supports_response(domain, name) is not SupportsResponse.NONE
        )
        # The skill's own values first: the model cannot have supplied them, they
        # are absent from the schema, and a field it was offered is untouched.
        model_target = args.pop("target", None)
        args = {**self._grant.data, **args}
        target = self._grant.target or model_target or None
        try:
            result = await hass.services.async_call(
                domain,
                name,
                args,
                target=target,
                blocking=True,
                context=llm_context.context,
                return_response=return_response,
            )
        except (HomeAssistantError, probatio.Invalid) as err:
            # The action's failure is the model's to report and the human's to
            # fix; the message names the action so neither guesses.
            return ToolResult(
                error=True, data={"message": f"'{self._action_id}' failed: {err}"}
            )
        if return_response:
            # The key core's own `call_action` uses, so a model that has called
            # an action before sees the same shape here.
            return ToolResult(data={"response": result})
        return ToolResult(data={"success": True})

    @override
    def __eq__(self, other: Any) -> bool:
        # Identity is the name plus the declaration: two rows redeclaring one
        # tool collapse into a single copy (core's merge dedupes by equality),
        # and the same action pinned with different parameters stays two.
        return (
            isinstance(other, ActionGrantTool)
            and other.name == self.name
            and declaration_key(other._grant) == declaration_key(self._grant)
        )

    @override
    def __hash__(self) -> int:
        return hash((self.name, declaration_key(self._grant)))


def grant_tools(hass: HomeAssistant, grants: Any) -> list[ActionGrantTool]:
    """Tools for the actions a bundle grants, built from the live registry.

    Built per API instance, so an edited skill changes what the assistant is
    offered on its next prompt with no re-registration. An action that is gone —
    an integration unloaded, a typo left in an old row — is skipped here, and
    `async_call` says so plainly if the model still reaches for it.

    Deduplicated by tool identity (name plus declaration): skills may share a
    tool by redeclaring it, and one copy serves them all.
    """
    tools: list[ActionGrantTool] = []
    seen: set[tuple[str, str]] = set()
    for grant in grants or []:
        key = (offered_name(grant), declaration_key(grant))
        if key in seen:
            continue
        seen.add(key)
        action_id = grant.action
        domain, _, name = action_id.partition(".")
        described = service.async_get_cached_service_description(hass, domain, name)
        if described is None and not hass.services.has_service(domain, name):
            continue
        tools.append(ActionGrantTool(hass, grant, described))
    return tools
