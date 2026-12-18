"""Skill sets and skills: the stored shape, its validation, the index, the read.

A skill set is a config subentry's data — a description and a list of skills.
A skill is a display name, a slug derived from it, a short description, and a
body: the markdown procedure the assistant follows. The description is what the
assistant routes on and is in every prompt the set is enabled for; the body is
read only when the assistant decides the skill applies. Bodies may contain
Jinja, rendered at read time, so live state in a skill costs nothing until that
skill is used.

Skills name capabilities, they never bundle them. A procedure refers to what
Home Assistant already exposes — `script__weather_forecast`, a weather entity,
`homeassistant__search_actions` — so a skill keeps working when the underlying
action is rewritten, and this integration executes nothing.

Validation is loud per skill: a bad skill is reported with the field that
failed and skipped; the rest of the set still loads.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import slugify as unicode_slug

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import TemplateError
from homeassistant.helpers.template import Template

from .const import (
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SKILLS,
    CONF_SLUG,
    MAX_SET_DESCRIPTION,
    MAX_SKILL_BODY,
    MAX_SKILL_DESCRIPTION,
    MAX_SKILL_SLUG,
)


@dataclass(slots=True)
class Skill:
    """One procedure the assistant can read."""

    slug: str
    name: str
    description: str
    body: str


@dataclass(slots=True)
class SkillSet:
    """One set, as stored: a title, a routing hint, and its skills."""

    title: str
    description: str
    skills: list[Skill] = field(default_factory=list)


def slug_for(name: str) -> str:
    """The identifier a name becomes. Home Assistant's own slugify, lowercase."""
    return unicode_slug.slugify(name)


def stored_slug(raw: Any) -> str:
    """The slug of a stored skill, deriving it when the entry predates slugs.

    The identifier follows the name, so a stored slug is only ever a legacy
    value or one we wrote; reading a set must not depend on it being present.
    """
    if not isinstance(raw, dict):
        return ""
    slug = str(raw.get(CONF_SLUG) or "").strip()
    return slug or slug_for(str(raw.get(CONF_NAME) or ""))


def validate_skill(raw: Any, taken: set[str] = frozenset()) -> tuple[Skill | None, list[str]]:
    """Return the skill, or the errors naming the field that failed.

    `taken` is the set of slugs already used in this set: two skills with the
    same slug would leave the assistant unable to choose between them.
    """
    if not isinstance(raw, dict):
        return None, ["the skill is not a mapping"]

    errors: list[str] = []
    name = str(raw.get(CONF_NAME) or "").strip()
    description = str(raw.get(CONF_DESCRIPTION) or "").strip()
    body = str(raw.get(CONF_BODY) or "").strip()

    if not name:
        errors.append("'name' is required — the assistant is shown this name")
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
        errors.append(f"'name' is too long to become a slug ({MAX_SKILL_SLUG} characters max)")
    elif slug and slug in taken:
        errors.append(f"'{slug}' is already a skill in this set")

    if errors:
        return None, errors
    return Skill(slug=slug, name=name, description=description, body=body), []


def _label(raw: Any) -> str:
    """What to call a skill that failed, in the error the human reads."""
    if isinstance(raw, dict):
        return str(raw.get(CONF_NAME) or raw.get(CONF_SLUG) or "<unnamed>") or "<unnamed>"
    return f"<{raw!r}>"


def parse_set(subentry: Any) -> tuple[SkillSet, list[str]]:
    """Read one set's stored data, skipping skills that are not valid.

    Errors are returned rather than raised: a set with one bad skill still
    offers the skills that parse, and the caller logs what was dropped.
    """
    skills: list[Skill] = []
    errors: list[str] = []
    taken: set[str] = set()

    raw_skills = subentry.data.get(CONF_SKILLS)
    if raw_skills is None:
        raw_skills = []
    elif not isinstance(raw_skills, list):
        errors.append(f"'{CONF_SKILLS}' is not a list; no skills were read")
        raw_skills = []

    for raw in raw_skills:
        skill, skill_errors = validate_skill(raw, taken)
        for err in skill_errors:
            errors.append(f"Skill {_label(raw)}: {err}")
        if skill is not None:
            taken.add(skill.slug)
            skills.append(skill)

    description = str(subentry.data.get(CONF_DESCRIPTION) or "").strip()
    if len(description) > MAX_SET_DESCRIPTION:
        errors.append(
            f"Set '{subentry.title}': description over {MAX_SET_DESCRIPTION} characters; "
            "the set is still offered without it"
        )
        description = ""

    return SkillSet(title=subentry.title, description=description, skills=skills), errors


_INDEX_HEADER = "## Skills: {title}"
_ROUTING = (
    "When a task below matches, read that skill with the skill reader tool, "
    "then follow its procedure."
)
_EMPTY = (
    "## Skills: {title}\n"
    "This set has no skills yet. A human adds them from the Assist Skills "
    "integration page."
)


def index_text(skill_set: SkillSet) -> str:
    """The prompt fragment for a set: names and descriptions, never bodies.

    The reader tool's own name is left out on purpose — when several APIs are
    merged, Home Assistant namespaces and lists them itself.
    """
    if not skill_set.skills:
        return _EMPTY.format(title=skill_set.title)

    lines = [_INDEX_HEADER.format(title=skill_set.title)]
    if skill_set.description:
        lines.append(skill_set.description)
    lines.append(_ROUTING)
    lines.extend(f"- {skill.slug}: {skill.description}" for skill in skill_set.skills)
    return "\n".join(lines)


def find_skill(skill_set: SkillSet, ref: str) -> Skill | None:
    """The skill a reference names: slug first, display name as a fallback."""
    wanted = (ref or "").strip().lower()
    if not wanted:
        return None
    for skill in skill_set.skills:
        if skill.slug == wanted:
            return skill
    for skill in skill_set.skills:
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
