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

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import slugify as unicode_slug

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

from .const import (
    CONF_ACTIONS,
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SET,
    CONF_SKILLS,
    CONF_SLUG,
    MAX_ACTIONS_PER_SKILL,
    MAX_SKILL_BODY,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    MAX_SKILL_SLUG,
    MAX_TOOL_NAME,
    MAX_TOOL_NOTE,
    CONF_TOOLS_LEGACY,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)


@dataclass(slots=True)
class Grant:
    """One action a skill may call, with whatever the author filled in.

    The action's id is the grant; ``data`` and ``target`` are only what was set in
    the action editor while picking it. Both are pinned: the assistant cannot
    supply a field the skill has decided, and the call uses the author's value.
    What was left blank stays the assistant's to fill, from what the action
    documents.

    ``alias`` and ``note`` are the row's own Rename and Add note: the name the
    tool is offered under, and text added to what the assistant reads about it.
    An unnamed grant takes the derived name (`offered_name`), so a name is
    always defined; nothing else about a grant is typed — its fields and limits
    still come from the registry (see tools.py).
    """

    action: str
    data: dict[str, Any] = field(default_factory=dict)
    target: dict[str, Any] = field(default_factory=dict)
    alias: str = ""
    note: str = ""

    def as_config(self) -> dict[str, Any]:
        """The grant in the shape Home Assistant's action editor writes and reads.

        An editor handed a bare id shows nothing, so an edit would open on an
        empty list and the skill's grants would look as though they had been lost.
        ``alias`` and ``note`` are kept because the author wrote them through the
        row's menu and the row must show them again; the remaining block noise
        (``enabled``, ``continue_on_error``, …) says nothing about a capability.
        """
        config: dict[str, Any] = {"action": self.action}
        if self.alias:
            config["alias"] = self.alias
        if self.note:
            config["note"] = self.note
        if self.data:
            config["data"] = dict(self.data)
        if self.target:
            config["target"] = dict(self.target)
        return config


@dataclass(slots=True)
class Skill:
    """One procedure the assistant can read, and the actions it grants.

    Each grant names an action and pins whatever the author filled in (see Grant);
    the tool a grant becomes is built from Home Assistant's own registry.
    """

    slug: str
    name: str
    description: str
    body: str
    grants: list[Grant] = field(default_factory=list)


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
    """The identifier a name becomes: kebab-case, Home Assistant's own slugify.

    "Weather Forecast Ops" is `weather-forecast-ops`. Hyphens are what a skill
    looks like, so nothing a model reads confuses a skill with a callable.
    """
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


_ACTION_RE = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


def is_action(value: str) -> bool:
    """True if the text reads as an action: a domain, then an action name.

    Only the shape — whether it exists is the registry's to say, and the form
    offers actions from the picker rather than accepting typed text. A grant is an
    id and nothing else, so this is the whole of what we decide about it here.
    """
    return bool(_ACTION_RE.fullmatch(value.strip()))


def _values(config: Mapping[str, Any], key: str) -> dict[str, Any]:
    """A grant's ``data`` or ``target``: kept when it is a mapping, else absent."""
    value = config.get(key)
    return dict(value) if isinstance(value, Mapping) else {}


def _text(config: Mapping[str, Any], key: str) -> str:
    """A grant's ``alias`` or ``note``: kept when it is text, else absent.

    These are the action row's Rename and Add note. A block carrying a
    non-string for either was not written by the menu, so it reads as absent.
    """
    value = config.get(key)
    return str(value).strip() if isinstance(value, str) else ""


def grants_of_row(raw: Any) -> list[Grant]:
    """The grants a stored row holds, however invalid the rest of it is.

    Rows written before targets were kept hold bare ids, and an action block with
    no ``action`` key (a group, a condition) is not a capability. The form needs
    these both to re-display what a skill grants and to refuse a second grant of
    the same action: a half-written row still occupies what it names.
    """
    grants: list[Grant] = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, Mapping):
            named = str(item.get("action") or "")
        elif isinstance(item, str):
            named = item
        else:
            continue
        named = named.strip()
        if not is_action(named):
            continue
        config = item if isinstance(item, Mapping) else {}
        grants.append(
            Grant(
                action=named,
                data=_values(config, "data"),
                target=_values(config, "target"),
                alias=_text(config, "alias"),
                note=_text(config, "note"),
            )
        )
    return grants


def declaration_key(grant: Grant) -> str:
    """What a grant *is*, apart from its name: the action and its parameters.

    A tool's identity is its offered name plus this key. Two grants sharing
    both are one tool written twice — which modular skills are allowed to do,
    so a capability survives the deletion of either row. Two grants sharing
    only the name are two different tools claiming it, and a procedure could
    not say which it means; that is the collision the flow refuses. Values
    are compared after JSON canonicalisation, so key order cannot make the
    same declaration look different.
    """
    return json.dumps([grant.action, grant.data, grant.target], sort_keys=True)


def validate_grants(
    raw: Any, owners: Mapping[str, tuple[str, str]] | None = None
) -> tuple[list[Grant], dict[str, str]]:
    """The grants a skill asked for, and any that were refused.

    Only the shape and the name's identity are decided here: an id must read
    ``domain.action``, a skill must stay within the limit, and a name may mean
    one tool only. An identical redeclaration of a tool another skill offers
    is accepted — modular skills sharing a capability is the point, and the
    copies collapse at offering — while a name claimed with a different action
    or parameters is refused: two tools under one name leave a procedure
    unable to say which it means. Whether the action exists at all is decided
    by the config flow, which has the action registry.

    The values that come with an id are kept as they arrived, because filling
    one in is the author deciding it. An action block with no fields is a
    grant of the action alone.
    """
    if raw is None:
        return [], {}
    if not isinstance(raw, list):
        raw = [raw]

    grants: list[Grant] = []
    refused: dict[str, str] = {}
    # offered name -> (declaration, owner skill); an empty owner is this row.
    claimed = dict(owners or {})
    for item in raw:
        if isinstance(item, Mapping):
            named = str(item.get("action") or "")
        elif isinstance(item, str):
            named = item
        else:
            refused[f"{item!r}"] = "not an action"
            continue
        named = named.strip()
        config = item if isinstance(item, Mapping) else {}
        if not is_action(named):
            refused[named or f"{item!r}"] = "not a 'domain.action' id"
            continue
        grant = Grant(
            action=named,
            data=_values(config, "data"),
            target=_values(config, "target"),
            alias=_text(config, "alias"),
            note=_text(config, "note"),
        )
        name = offered_name(grant)
        decl = declaration_key(grant)
        owner = claimed.get(name)
        if owner is not None:
            known_decl, owner_skill = owner
            if known_decl != decl:
                refused[named] = (
                    f"already offered by '{owner_skill or 'this row'}' as a "
                    f"different tool under the name '{name}'"
                )
                continue
            if not owner_skill:
                # This row wrote this exact tool already; one copy per row is
                # enough. A redeclaration of another skill's tool is kept in
                # this row as written: the shared capability must survive the
                # deletion of either skill, and copies collapse at offering.
                continue
        if len(grants) >= MAX_ACTIONS_PER_SKILL:
            refused[named] = f"a skill grants at most {MAX_ACTIONS_PER_SKILL} actions"
        elif len(_text(config, "note")) > MAX_TOOL_NOTE:
            refused[named] = f"its note is over {MAX_TOOL_NOTE} characters"
        else:
            grants.append(grant)
            claimed[name] = (decl, "")
    return grants, refused


def validate_skill(
    raw: Any,
    taken: set[str] | frozenset[str] = frozenset(),
    owners: Mapping[str, str] | None = None,
) -> tuple[Skill | None, list[str]]:
    """Return the skill, or the errors naming the field that failed.

    `taken` is the set of slugs already used in this entry: two skills with the
    same slug would leave the assistant unable to choose between them.
    `owners` is which tool each offered name means across the whole bundle —
    its declaration and the skill that wrote it, shared rather than per skill.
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

    grants, refused = validate_grants(raw.get(CONF_ACTIONS), owners)
    errors.extend([f"'{action}' is {why}" for action, why in refused.items()])

    if errors:
        return None, errors
    return (
        Skill(
            slug=slug, name=name, description=description, body=body, grants=grants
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
        CONF_ACTIONS: data.get(CONF_ACTIONS),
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


def tool_owners(records: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """Which tool each offered name means, and the skill that wrote it.

    A name belongs to exactly one tool. An identical redeclaration is legal —
    the second skill shares the capability rather than claiming a new name —
    so the owner record carries the declaration too: matching it is agreement,
    differing from it is the collision the flow refuses. Where two rows claim
    one name with different declarations, the first one owns it — the second
    is the one being refused.
    """
    owners: dict[str, tuple[str, str]] = {}
    for record in records:
        skill = str(record.get(CONF_NAME) or record.get(CONF_SLUG) or "<unnamed>")
        for grant in grants_of_row(record.get(CONF_ACTIONS)):
            owners.setdefault(offered_name(grant), (declaration_key(grant), skill))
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
            if (
                CONF_SET in _data_of(sub)
                or CONF_NAME in _data_of(sub)
                or CONF_TOOLS_LEGACY in _data_of(sub)
            ):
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
    owners: dict[str, tuple[str, str]] = {}

    for raw in records:
        skill, skill_errors = validate_skill(raw, taken, owners)
        for err in skill_errors:
            errors.append(f"Skill {_label(raw)}: {err}")
        if skill is not None:
            taken.add(skill.slug)
            for grant in skill.grants:
                owners[offered_name(grant)] = (declaration_key(grant), skill.name)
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

# The two identifier shapes, deliberately different: a skill is kebab-case (a slug
# Home Assistant itself produces from its name), a tool is an action name with its
# separator kept (`weather.get_forecasts` is offered as `weather__get_forecasts`,
# core's own convention). Hyphens therefore mean a skill you read, underscores mean
# an action you call, and the index lists a grant under the skill that grants it so
# a procedure and the tool list agree without anyone translating between them.
_GRANTS_LINE = (
    "Each skill may grant tools you may call directly. They are listed under "
    "the skill that grants them and become callable the moment you read that "
    "skill — name them exactly, in that same turn. Before you have read a "
    "skill its tools are not callable; never call a tool you have not read, "
    "and never invent a name."
)


def tool_name(action_id: str) -> str:
    """The tool name a granted action is offered under.

    Core's own convention (`{domain}__{name}`, as `homeassistant__call_action`
    names things), so a procedure that says `weather.get_forecasts` and the tool
    list agree without anyone translating between the two — and underscores keep it
    unmistakably a callable, where a skill's slug is kebab-case. A row's Rename
    overrides it; `offered_name` is what actually gets offered.
    """
    return action_id.replace(".", "__")


_TOOL_NAME_RE = re.compile(rf"[a-z0-9_-]{{1,{MAX_TOOL_NAME}}}")


def normalize_tool_name(name: str) -> str:
    """One normalisation point: tool names are lowercase.

    Renames arrive as free text; lowercasing at save keeps the stored row, the
    offered name, and the name a procedure writes in agreement. Titles are
    derived from the name, so the friendly label still reads as words.
    """
    return name.lower()


def valid_tool_name(name: str) -> bool:
    """True if the text is a name a provider would accept for a tool.

    The row's Rename takes free text; only this shape survives the trip to an
    OpenAI-compatible endpoint, and a procedure can only name what it can see.
    Check the normalised form: case is corrected, not refused.
    """
    return bool(_TOOL_NAME_RE.fullmatch(normalize_tool_name(name)))


def offered_name(grant: Grant) -> str:
    """The name this grant's tool is offered under: its Rename, else derived."""
    normalised = normalize_tool_name(grant.alias)
    return normalised if valid_tool_name(normalised) else tool_name(grant.action)


def offered_title(grant: Grant) -> str:
    """The friendly label for the offered name: a Rename as words, or the
    action's own method name without its domain — which way is only UI text."""
    normalised = normalize_tool_name(grant.alias)
    source = normalised if valid_tool_name(normalised) else grant.action.partition(".")[2]
    return source.replace("_", " ").title()


def all_grants(bundle: SkillBundle) -> list[Grant]:
    """Every distinct tool of the bundle, in skill order.

    Identity is the offered name plus the declaration: skills may redeclare
    one another's tool — modular sharing is allowed — and the copies collapse
    here, one serving both. Deleting either row leaves the other's copy
    standing, which is what sharing means.
    """
    seen: dict[tuple[str, str], Grant] = {}
    for skill in bundle.skills:
        for grant in skill.grants:
            seen.setdefault((offered_name(grant), declaration_key(grant)), grant)
    return list(seen.values())


def all_actions(bundle: SkillBundle) -> list[str]:
    """The action names the bundle grants — what the index and the form need."""
    return [grant.action for grant in all_grants(bundle)]


def index_text(bundle: SkillBundle) -> str:
    """The prompt fragment: skill names and descriptions, never bodies.

    Grants are listed under the skill that grants them, not as a separate block at
    the top: a bare list of tool names before the skills reads as part of the skill
    list, and it says nothing about which procedure decides when to call one.

    The reader tool's own name is left out on purpose — when several APIs are
    merged, Home Assistant namespaces and lists them itself.
    """
    if not bundle.skills:
        return _EMPTY.format(title=bundle.title)

    lines = [_INDEX_HEADER.format(title=bundle.title), _ROUTING]
    if any(skill.grants for skill in bundle.skills):
        lines.append(_GRANTS_LINE)
    for skill in bundle.skills:
        lines.append(f"- {skill.slug}: {skill.description}")
        if skill.grants:
            lines.append(
                "  Calls: " + ", ".join(offered_name(g) for g in skill.grants)
            )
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
