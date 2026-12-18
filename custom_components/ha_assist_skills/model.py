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
from collections.abc import Iterable, Mapping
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
    CONF_TOOLS_LEGACY,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)


@dataclass(slots=True)
class Skill:
    """One procedure the assistant can read, and the actions it grants.

    ``actions`` are ``domain.action`` ids and nothing more: the tool a grant
    becomes is built from Home Assistant's own registry (see tools.py), so
    granting a capability is a choice, not a document.
    """

    slug: str
    name: str
    description: str
    body: str
    actions: list[str] = field(default_factory=list)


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


_ACTION_RE = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")


def is_action(value: str) -> bool:
    """True if the text reads as an action: a domain, then an action name.

    Only the shape — whether it exists is the registry's to say, and the form
    offers actions from the picker rather than accepting typed text. A grant is an
    id and nothing else, so this is the whole of what we decide about it here.
    """
    return bool(_ACTION_RE.fullmatch(value.strip()))


def action_configs(ids: Iterable[str]) -> list[dict[str, str]]:
    """Grant ids in the shape Home Assistant's own action editor writes.

    The capability step hands the picker back what a row already grants, so it has
    to be the picker's own shape rather than the ids: the editor takes a sequence
    of script actions, each naming its action with an ``action`` key
    (``helpers/service.py`` reads that key when it prepares a call). A bare string
    is nothing the editor recognises, so an edit would open on an empty list and
    the grants a skill already has would look as though they had been lost.
    """
    return [{"action": action} for action in ids]


def action_ids_of_row(raw: Any) -> list[str]:
    """The action ids a stored row grants, however invalid the rest of it is.

    The form needs these to refuse a second grant of the same action: a
    half-written row still occupies what it names, so a broken row must not make
    that action look free.
    """
    ids: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        named = str(item.get("action") if isinstance(item, Mapping) else item or "")
        if is_action(named.strip()):
            ids.append(named.strip())
    return ids


def validate_actions(
    raw: Any, owners: Mapping[str, str] | None = None
) -> tuple[list[str], dict[str, str]]:
    """The actions a skill grants, and any that were refused.

    Only the shape is decided here: an id must read ``domain.action``, a skill
    must stay within the limit, and an action another skill already grants is
    refused by name — the assistant would be offered the same tool twice and the
    second grant says nothing new. Whether the action exists at all is decided by
    the config flow, which has the action registry.

    A value from the capability editor arrives as a sequence of script actions: an
    action plus whatever fields someone filled in while picking it. Those fields
    are dropped, because the model supplies them from what the action itself
    documents; a field that must never vary belongs in a script instead.
    """
    if raw is None:
        return [], {}
    if not isinstance(raw, list):
        raw = [raw]

    ids: list[str] = []
    refused: dict[str, str] = {}
    already = dict(owners or {})
    for item in raw:
        if isinstance(item, Mapping):
            named = str(item.get("action") or "")
        elif isinstance(item, str):
            named = item
        else:
            refused[f"{item!r}"] = "not an action"
            continue
        named = named.strip()
        if not is_action(named):
            refused[named or f"{item!r}"] = "not a 'domain.action' id"
        elif named in ids:
            continue  # the same action picked twice grants one tool
        elif named in already:
            refused[named] = f"already granted by '{already[named]}'"
        elif len(ids) >= MAX_ACTIONS_PER_SKILL:
            refused[named] = f"a skill grants at most {MAX_ACTIONS_PER_SKILL} actions"
        else:
            ids.append(named)
            already[named] = ""  # claimed by this skill
    return ids, refused


def validate_skill(
    raw: Any,
    taken: set[str] | frozenset[str] = frozenset(),
    owners: Mapping[str, str] | None = None,
) -> tuple[Skill | None, list[str]]:
    """Return the skill, or the errors naming the field that failed.

    `taken` is the set of slugs already used in this entry: two skills with the
    same slug would leave the assistant unable to choose between them.
    `owners` is which skill grants each action, shared across the whole bundle
    rather than per skill.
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

    actions, refused = validate_actions(raw.get(CONF_ACTIONS), owners)
    errors.extend([f"'{action}' is {why}" for action, why in refused.items()])

    if errors:
        return None, errors
    return (
        Skill(
            slug=slug, name=name, description=description, body=body, actions=actions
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


def action_owners(records: list[dict[str, Any]]) -> dict[str, str]:
    """Which skill grants each action in a bundle, including broken rows.

    An action is occupied once it is written, so the form can say "already granted
    by 'Weather'" instead of only "already taken". Where two rows claim the same
    action, the first one owns it — the second is the one being refused.
    """
    owners: dict[str, str] = {}
    for record in records:
        for action in action_ids_of_row(record.get(CONF_ACTIONS)):
            owners.setdefault(action, str(record.get(CONF_NAME) or "<unnamed>"))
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
    owners: dict[str, str] = {}

    for raw in records:
        skill, skill_errors = validate_skill(raw, taken, owners)
        for err in skill_errors:
            errors.append(f"Skill {_label(raw)}: {err}")
        if skill is not None:
            taken.add(skill.slug)
            for action in skill.actions:
                owners[action] = skill.name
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

# Only when some skill grants an action. A granted action is offered to the model
# by name and description on its own, so the index only says where to learn when
# to use it — and the name the procedure should use is the action's own, written
# with a double underscore (`weather.get_forecasts` is offered as
# `weather__get_forecasts`).
_CAPABILITY_NOTE = (
    "This bundle also grants actions you may call directly, by the names listed "
    "here (the action's own name with '.' replaced by '__'); a skill's procedure "
    "says when to call them:\n{grants}"
)


def tool_name(action_id: str) -> str:
    """The tool name a granted action is offered under.

    Core's own convention (`{domain}__{name}`, as `homeassistant__call_action`
    names things), so a procedure that says `weather.get_forecasts` and the tool
    list agree without anyone translating between the two.
    """
    return action_id.replace(".", "__")


def all_actions(bundle: SkillBundle) -> list[str]:
    """Every action the bundle grants, in skill order, each once.

    Unique by construction: parsing refuses an action another skill already
    grants, so the list is safe to hand to one API instance.
    """
    return list(dict.fromkeys(a for skill in bundle.skills for a in skill.actions))


def index_text(bundle: SkillBundle) -> str:
    """The prompt fragment: skill names and descriptions, never bodies.

    The reader tool's own name is left out on purpose — when several APIs are
    merged, Home Assistant namespaces and lists them itself.
    """
    if not bundle.skills:
        return _EMPTY.format(title=bundle.title)

    lines = [_INDEX_HEADER.format(title=bundle.title)]
    lines.append(_ROUTING)
    if any(skill.actions for skill in bundle.skills):
        grants = "\n".join(f"  - {tool_name(a)}" for a in all_actions(bundle))
        lines.append(_CAPABILITY_NOTE.format(grants=grants))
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
