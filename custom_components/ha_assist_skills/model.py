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
    MAX_SKILL_BODY,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_NAME,
    MAX_SKILL_SLUG,
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)


@dataclass(slots=True)
class Skill:
    """One procedure the assistant can read."""

    slug: str
    name: str
    description: str
    body: str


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


def validate_skill(
    raw: Any, taken: set[str] | frozenset[str] = frozenset()
) -> tuple[Skill | None, list[str]]:
    """Return the skill, or the errors naming the field that failed.

    `taken` is the set of slugs already used in this entry: two skills with the
    same slug would leave the assistant unable to choose between them.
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

    if errors:
        return None, errors
    return Skill(slug=slug, name=name, description=description, body=body), []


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

    for raw in records:
        skill, skill_errors = validate_skill(raw, taken)
        for err in skill_errors:
            errors.append(f"Skill {_label(raw)}: {err}")
        if skill is not None:
            taken.add(skill.slug)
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


def index_text(bundle: SkillBundle) -> str:
    """The prompt fragment: skill names and descriptions, never bodies.

    The reader tool's own name is left out on purpose — when several APIs are
    merged, Home Assistant namespaces and lists them itself.
    """
    if not bundle.skills:
        return _EMPTY.format(title=bundle.title)

    lines = [_INDEX_HEADER.format(title=bundle.title)]
    lines.append(_ROUTING)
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
