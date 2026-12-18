"""Skills: the stored shape, its validation, the index, the read.

A skill is a config subentry: a title (the display name), a slug derived from
it, a short description, and a body — the markdown procedure the assistant
follows. Giving skills their own rows is what makes add, edit and delete native.

There is no grouping layer between the entry and its skills. The config entry is
the group: one entry, one LLM API, one thing an assistant can be given.

The description is what the assistant routes on and is in every prompt the API
is enabled for; the body is read only when the assistant decides the skill
applies. Bodies may contain Jinja, rendered at read time, so live state in a
skill costs nothing until that skill is used.

Skills name capabilities, they never bundle them. A procedure refers to what
Home Assistant already exposes — `script__weather_forecast`, a weather entity,
`homeassistant__search_actions` — so a skill keeps working when the underlying
action is rewritten, and this integration executes nothing.

Validation is loud per skill: a bad skill is reported with the field that failed
and skipped; the rest of the bundle still loads.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import slugify as unicode_slug

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

from .const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SET,
    CONF_SKILLS,
    CONF_SLUG,
    CONF_TOOL_ACTION,
    CONF_TOOL_DATA,
    CONF_TOOL_DESCRIPTION,
    CONF_TOOL_NAME,
    CONF_TOOL_PARAMETERS,
    CONF_TOOL_READ_ONLY,
    CONF_TOOLS,
    MAX_PARAM_DESCRIPTION,
    MAX_PARAM_NAME,
    MAX_PARAMS_PER_TOOL,
    MAX_SKILL_BODY,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    MAX_SKILL_SLUG,
    MAX_TOOL_DESCRIPTION,
    MAX_TOOL_NAME,
    MAX_TOOLS_PER_SKILL,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)


@dataclass(slots=True)
class ParameterSpec:
    """One field of an action the assistant is allowed to supply.

    `name` is the action's own field name — the model is offered that name, so
    an invented one would be a call the action refuses. `enum` constrains the
    value to the action's own options where it has them; leaving it out passes
    through whatever the model chooses and lets the action answer.
    """

    name: str
    description: str
    required: bool = False
    enum: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ToolSpec:
    """One capability a skill declares: exactly one action, with its fields.

    Fields the assistant supplies are `parameters`; fields written by the author
    are `data`. A capability needing several actions is a script — Home Assistant
    exposes exposed scripts as tools itself (`components/script/llm.py`), better
    than a second mechanism here.

    The slug is derived from the name the same way a skill's is, so what the
    author typed as a display name is what the assistant is offered. `read_only`
    is the author's statement, not our guess: Home Assistant treats a tool that
    declares nothing as writing, destructive and open-world (`helpers/llm.py`).
    """

    slug: str
    name: str
    description: str
    action: str
    data: dict[str, Any] = field(default_factory=dict)
    parameters: list[ParameterSpec] = field(default_factory=list)
    read_only: bool = False


@dataclass(slots=True)
class Skill:
    """One procedure the assistant can read, and what it grants itself."""

    slug: str
    name: str
    description: str
    body: str
    tools: list[ToolSpec] = field(default_factory=list)


@dataclass(slots=True)
class SkillBundle:
    """One entry's skills, as read: the name an assistant sees, and the list."""

    title: str
    skills: list[Skill] = field(default_factory=list)


@dataclass(slots=True)
class MigrationPlan:
    """What an entry written in the older shape needs.

    `rows` are skills to create, `strip` are skill rows still carrying a legacy
    field, `drop_sets` are legacy set rows that hold nothing worth keeping, and
    `keep_sets` are set rows whose stored list contains something invalid — a
    human decides what a broken skill becomes, not a migration.
    """

    rows: list[dict[str, Any]] = field(default_factory=list)
    strip: list[str] = field(default_factory=list)
    drop_sets: list[str] = field(default_factory=list)
    keep_sets: list[str] = field(default_factory=list)


def slug_for(name: str) -> str:
    """The identifier a name becomes. Home Assistant's own slugify, lowercase."""
    return unicode_slug.slugify(name)


def stored_slug(raw: Any) -> str:
    """The slug of a stored skill, deriving it when the entry predates slugs.

    The identifier follows the name, so a stored slug is only ever a legacy
    value or one we wrote; reading a bundle must not depend on it being present.
    """
    if not isinstance(raw, Mapping):
        return ""
    slug = str(raw.get(CONF_SLUG) or "").strip()
    return slug or slug_for(str(raw.get(CONF_NAME) or ""))


_FIELD_NAME_RE = re.compile(r"[a-z][a-z0-9_]*")


def is_action(value: str) -> bool:
    """`domain.action`, both halves present. The same shape cv.service accepts."""
    domain, _, action = value.partition(".")
    return bool(domain) and bool(action) and "." not in action


def is_field_name(value: str) -> bool:
    """An action field name: a lowercase key, nothing dotted or spaced."""
    return bool(value) and value == value.strip().lower() and _FIELD_NAME_RE.fullmatch(value) is not None


def validate_parameter(raw: Any, taken: set[str]) -> tuple[ParameterSpec | None, list[str]]:
    """One parameter of a declared capability, or the errors naming what failed.

    Whether the name is really a field of the action is decided by the config
    flow, which has the action registry; here we only decide the shape.
    """
    if not isinstance(raw, Mapping):
        return None, ["a parameter is not a mapping of name and description"]

    errors: list[str] = []
    name = str(raw.get(CONF_NAME) or "").strip()
    description = str(raw.get(CONF_DESCRIPTION) or "").strip()
    required = raw.get("required", False)
    enum = raw.get("enum")

    if not name:
        errors.append("'name' is required — the model is offered this name")
    elif len(name) > MAX_PARAM_NAME:
        errors.append(f"'name' is over {MAX_PARAM_NAME} characters")
    elif not is_field_name(name):
        errors.append(
            f"'name' is not an action field name: {name!r} — use a lowercase key "
            "like 'entity_id'"
        )
    elif name in taken:
        errors.append(f"'{name}' is declared twice on this tool")
    if not description:
        errors.append(
            "'description' is required — it is how the model knows what to put here"
        )
    elif len(description) > MAX_PARAM_DESCRIPTION:
        errors.append(f"'description' is over {MAX_PARAM_DESCRIPTION} characters")
    if not isinstance(required, bool):
        errors.append("'required' must be true or false")
    if enum is not None:
        if not isinstance(enum, list) or not enum:
            errors.append("'enum' must be a non-empty list of allowed values")
        elif any(not isinstance(v, str) or not v.strip() for v in enum):
            errors.append("'enum' must contain only non-empty strings")
        elif len(enum) > 20:
            errors.append("'enum' is over 20 values")

    if errors:
        return None, errors
    return (
        ParameterSpec(
            name=name,
            description=description,
            required=bool(required),
            enum=[str(v).strip() for v in enum] if enum else [],
        ),
        [],
    )


def validate_tool(raw: Any, taken: set[str]) -> tuple[ToolSpec | None, list[str]]:
    """One declared capability, or the errors naming the field that failed.

    `taken` holds the tool slugs already declared in this bundle, across every
    skill: one name for two different actions would leave the assistant guessing
    which one it called.
    """
    if not isinstance(raw, Mapping):
        return None, ["a tool is not a mapping of name, description and action"]

    errors: list[str] = []
    name = str(raw.get(CONF_TOOL_NAME) or "").strip()
    description = str(raw.get(CONF_TOOL_DESCRIPTION) or "").strip()
    action = str(raw.get(CONF_TOOL_ACTION) or "").strip()
    data = raw.get(CONF_TOOL_DATA)
    read_only = raw.get(CONF_TOOL_READ_ONLY, False)
    raw_parameters = raw.get(CONF_TOOL_PARAMETERS)

    if not name:
        errors.append("'name' is required — the assistant is offered this name")
    elif len(name) > MAX_TOOL_NAME:
        errors.append(f"'name' is over {MAX_TOOL_NAME} characters")
    if not description:
        errors.append(
            "'description' is required — it is the only thing the model reads "
            "before deciding to call this tool"
        )
    elif len(description) > MAX_TOOL_DESCRIPTION:
        errors.append(f"'description' is over {MAX_TOOL_DESCRIPTION} characters")
    if not action:
        errors.append(
            "'action' is required — write it as 'domain.action', e.g. "
            "'weather.get_forecasts'"
        )
    elif not is_action(action):
        errors.append(f"'action' is not 'domain.action': {action!r}")
    if data is not None and not isinstance(data, Mapping):
        errors.append("'data' must be a mapping of the action's fields")
    if not isinstance(read_only, bool):
        errors.append("'read_only' must be true or false")

    slug = slug_for(name) if name else ""
    if slug and len(slug) > MAX_SKILL_SLUG:
        errors.append(
            f"'name' is too long to become a tool name ({MAX_SKILL_SLUG} characters max)"
        )
    elif slug and slug in taken:
        errors.append(f"'{slug}' is already a tool in this bundle")

    parameters: list[ParameterSpec] = []
    if raw_parameters is not None and raw_parameters != "" and raw_parameters != []:
        if not isinstance(raw_parameters, list):
            errors.append("'parameters' must be a list of field declarations")
        elif len(raw_parameters) > MAX_PARAMS_PER_TOOL:
            errors.append(f"'parameters' is over {MAX_PARAMS_PER_TOOL} fields")
        else:
            seen: set[str] = set()
            for raw_parameter in raw_parameters:
                spec, parameter_errors = validate_parameter(raw_parameter, seen)
                errors.extend(parameter_errors)
                if spec is not None:
                    seen.add(spec.name)
                    parameters.append(spec)
    # A field both pinned and offered would mean the model's value is silently
    # thrown away, so it is a mistake rather than a precedence rule.
    if isinstance(data, Mapping):
        for spec in parameters:
            if spec.name in data:
                errors.append(
                    f"'{spec.name}' is both a parameter and pinned in 'data' — "
                    "choose one"
                )

    if errors:
        return None, errors
    return (
        ToolSpec(
            slug=slug,
            name=name,
            description=description,
            action=action,
            data=dict(data) if data else {},
            parameters=parameters,
            read_only=bool(read_only),
        ),
        [],
    )


def validate_tools(raw: Any, taken: set[str]) -> tuple[list[ToolSpec], list[str]]:
    """The declared capabilities of one skill. Absent is valid and yields none.

    Stored as a list of mappings; a bundle's tool set is small by design, so the
    cap is on the count as well as on each field.
    """
    if raw is None or raw == "" or raw == []:
        return [], []
    if not isinstance(raw, list):
        return [], ["'tools' must be a list of tools, each with name, description and action"]
    if len(raw) > MAX_TOOLS_PER_SKILL:
        return [], [f"'tools' has more than {MAX_TOOLS_PER_SKILL} entries"]

    specs: list[ToolSpec] = []
    errors: list[str] = []
    for item in raw:
        spec, tool_errors = validate_tool(item, taken)
        errors.extend(tool_errors)
        if spec is not None:
            taken.add(spec.slug)
            specs.append(spec)
    return specs, errors


def tool_slugs_of_row(raw: Any) -> list[str]:
    """The tool slugs a stored row declares, however invalid the rest of it is.

    The form needs these to refuse a second declaration of the same name; a
    half-written tool still occupies its name, so a broken row must not make
    that name look free.
    """
    if not isinstance(raw, list):
        return []
    slugs: list[str] = []
    for item in raw:
        if isinstance(item, Mapping):
            name = str(item.get(CONF_TOOL_NAME) or "").strip()
            if name:
                slugs.append(slug_for(name))
    return slugs


def validate_skill(
    raw: Any,
    taken: set[str] | frozenset[str] = frozenset(),
    taken_tools: set[str] | frozenset[str] = frozenset(),
) -> tuple[Skill | None, list[str]]:
    """Return the skill, or the errors naming the field that failed.

    `taken` is the set of slugs already used in this entry: two skills with the
    same slug would leave the assistant unable to choose between them.
    `taken_tools` is the same for capability names, which are shared across the
    whole bundle rather than per skill.
    """
    if not isinstance(raw, Mapping):
        return None, ["the skill is not a mapping"]

    errors: list[str] = []
    name = str(raw.get(CONF_NAME) or "").strip()
    description = str(raw.get(CONF_DESCRIPTION) or "").strip()
    body = str(raw.get(CONF_BODY) or "").strip()

    if not name:
        errors.append("'name' is required — the assistant is shown this name")
    elif len(name) > MAX_SKILL_NAME:
        errors.append(f"'name' is over {MAX_SKILL_NAME} characters")
    if not description:
        errors.append(
            "'description' is required — it is what the assistant routes on, "
            "so a skill without one is never chosen"
        )
    elif len(description) > MAX_SKILL_DESCRIPTION:
        errors.append(
            f"'description' is over {MAX_SKILL_DESCRIPTION} characters — it is "
            "paid for on every prompt"
        )
    if not body:
        errors.append("'body' is required — the procedure the assistant follows")
    elif len(body) > MAX_SKILL_BODY:
        errors.append(f"'body' is over {MAX_SKILL_BODY} characters")

    slug = slug_for(name) if name else ""
    if slug and len(slug) > MAX_SKILL_SLUG:
        errors.append(
            f"'name' is too long to become a slug ({MAX_SKILL_SLUG} characters max)"
        )
    elif slug and slug in taken:
        errors.append(f"'{slug}' is already a skill here")

    tools, tool_errors = validate_tools(raw.get(CONF_TOOLS), set(taken_tools))
    errors.extend(tool_errors)

    if errors:
        return None, errors
    return (
        Skill(
            slug=slug, name=name, description=description, body=body, tools=tools
        ),
        [],
    )


def _label(raw: Any) -> str:
    """What to call a skill that failed, in the error the human reads."""
    if isinstance(raw, Mapping):
        return str(raw.get(CONF_NAME) or raw.get(CONF_SLUG) or "<unnamed>") or "<unnamed>"
    return f"<{raw!r}>"


def _data_of(subentry: Any) -> Mapping[str, Any]:
    """A row's data as a mapping.

    Home Assistant holds a subentry's data as a ``MappingProxyType``: it reads
    like a dict but is not one, so every check of the form ``isinstance(data,
    dict)`` sees nothing. Reading rows through such a check made every skill row
    look empty, and an empty row looks like nothing worth keeping — which is how
    a skill added from the UI vanished again.
    """
    data = getattr(subentry, "data", None)
    return data if isinstance(data, Mapping) else {}


def skill_record(subentry: Any) -> dict[str, Any]:
    """A skill subentry as a plain record: its title is its name.

    The title is authoritative because it is what the integration page shows and
    what an assistant is offered; ``CONF_NAME`` is only a fallback for a row
    written by the older shape.
    """
    data = _data_of(subentry)
    return {
        CONF_NAME: getattr(subentry, "title", None) or data.get(CONF_NAME),
        CONF_DESCRIPTION: data.get(CONF_DESCRIPTION),
        CONF_BODY: data.get(CONF_BODY),
        CONF_SLUG: data.get(CONF_SLUG),
        CONF_TOOLS: data.get(CONF_TOOLS),
    }


def skills_of(subentries: Any) -> list[dict[str, Any]]:
    """Every skill record of an entry, in subentry order."""
    return [
        skill_record(sub)
        for sub in subentries
        if getattr(sub, "subentry_type", None) == SUBENTRY_TYPE_SKILL
    ]


def skill_ids(subentries: Any) -> list[str]:
    """The ids of the skill rows, for the legacy sweep."""
    return [
        sub.subentry_id
        for sub in subentries
        if getattr(sub, "subentry_type", None) == SUBENTRY_TYPE_SKILL
    ]


def tool_owners(records: list[dict[str, Any]]) -> dict[str, str]:
    """Which skill declares each tool slug in a bundle, including broken rows.

    A name is occupied once it is written, so the form can say "already declared
    by 'Weather today'" instead of only "already taken". Where two rows claim the
    same name, the first one owns it — the second is the one being refused.
    """
    owners: dict[str, str] = {}
    for record in records:
        for slug in tool_slugs_of_row(record.get(CONF_TOOLS)):
            owners.setdefault(slug, str(record.get(CONF_NAME) or "<unnamed>"))
    return owners


def plan_migration(entry: Any) -> MigrationPlan:
    """What an entry written before this shape needs.

    The first shape kept skills inside a set's data; the second gave them rows
    but tied each one to a set. Both leftovers are moved here: valid stored
    skills become rows, rows still naming a set or a name field are cleaned of
    those fields, and legacy set rows that carry nothing usable are dropped. A
    set whose list holds anything invalid is left alone in full — rewriting a
    broken entry by hand is a human's call rather than a migration's.
    """
    subentries = list(entry.subentries.values())
    plan = MigrationPlan()

    taken: set[str] = set()
    for sub in subentries:
        if getattr(sub, "subentry_type", None) == SUBENTRY_TYPE_SKILL:
            slug = stored_slug(skill_record(sub))
            if slug:
                taken.add(slug)
            if CONF_SET in _data_of(sub) or CONF_NAME in _data_of(sub):
                plan.strip.append(sub.subentry_id)

    for sub in subentries:
        if getattr(sub, "subentry_type", None) != SUBENTRY_TYPE_SET_LEGACY:
            continue
        legacy = _data_of(sub).get(CONF_SKILLS)
        if not isinstance(legacy, list) or not legacy:
            # An empty set row is a heading with nothing under it: the entry
            # itself is the heading now.
            plan.drop_sets.append(sub.subentry_id)
            continue
        moved: list[dict[str, Any]] = []
        whole = True
        for raw in legacy:
            skill, _ = validate_skill(raw, taken)
            if skill is None:
                whole = False
                break
            taken.add(skill.slug)
            moved.append(
                {
                    "title": skill.name,
                    "data": {
                        CONF_SLUG: skill.slug,
                        CONF_DESCRIPTION: skill.description,
                        CONF_BODY: skill.body,
                    },
                }
            )
        # Moving the good ones and leaving the bad would store some skills
        # twice, so an unusable list is left untouched and reported.
        if whole:
            plan.rows.extend(moved)
            plan.drop_sets.append(sub.subentry_id)
        else:
            plan.keep_sets.append(sub.subentry_id)

    return plan


def parse_bundle(title: str, records: list[dict[str, Any]]) -> tuple[SkillBundle, list[str]]:
    """Read an entry's skill records, skipping skills that are not valid.

    Errors are returned rather than raised: a bundle with one bad skill still
    offers the skills that parse, and the caller logs what was dropped.
    """
    skills: list[Skill] = []
    errors: list[str] = []
    taken: set[str] = set()
    taken_tools: set[str] = set()

    for raw in records:
        skill, skill_errors = validate_skill(raw, taken, taken_tools)
        for err in skill_errors:
            errors.append(f"Skill {_label(raw)}: {err}")
        if skill is not None:
            taken.add(skill.slug)
            taken_tools.update(tool.slug for tool in skill.tools)
            skills.append(skill)

    return SkillBundle(title=title, skills=skills), errors


_INDEX_HEADER = "## Skills: {title}"
_ROUTING = (
    "When a task below matches, read that skill with the skill reader tool, "
    "then follow its procedure."
)
_EMPTY = (
    "## Skills: {title}\n"
    "This bundle has no skills yet. A human adds them from the Assist Skills "
    "integration page."
)

# Only when some skill declares one: a tool is offered to the model by name and
# description on its own, so the index just says where to learn when to use it.
_CAPABILITY_NOTE = (
    "Some skills declare tools. Those tools are available to you; the skill's "
    "procedure says when to call them."
)


def all_tools(bundle: SkillBundle) -> list[ToolSpec]:
    """Every capability the bundle declares, in skill order.

    Names are unique by construction: parsing refuses a duplicate within a skill
    and across the bundle, so the list is safe to hand to one API instance.
    """
    tools: list[ToolSpec] = []
    for skill in bundle.skills:
        tools.extend(skill.tools)
    return tools


def index_text(bundle: SkillBundle) -> str:
    """The prompt fragment: skill names and descriptions, never bodies.

    The reader tool's own name is left out on purpose — when several APIs are
    merged, Home Assistant namespaces and lists them itself.
    """
    if not bundle.skills:
        return _EMPTY.format(title=bundle.title)

    lines = [_INDEX_HEADER.format(title=bundle.title)]
    lines.append(_ROUTING)
    if any(skill.tools for skill in bundle.skills):
        lines.append(_CAPABILITY_NOTE)
    lines.extend(f"- {skill.slug}: {skill.description}" for skill in bundle.skills)
    return "\n".join(lines)


def find_skill(bundle: SkillBundle, ref: str) -> Skill | None:
    """The skill a reference names: slug first, display name as a fallback."""
    wanted = (ref or "").strip().lower()
    if not wanted:
        return None
    for skill in bundle.skills:
        if skill.slug == wanted:
            return skill
    for skill in bundle.skills:
        if skill.name.lower() == wanted:
            return skill
    return None


def render_body(hass: HomeAssistant, skill: Skill) -> str:
    """Render the body, Jinja and all. Raises TemplateError on a bad template.

    Rendering here, at read time, is the whole discipline: nothing in a body
    reaches a prompt until a skill is actually used. A body of plain markdown
    passes through unchanged — a template is only what the braces make it.
    """
    return Template(skill.body, hass).async_render()
