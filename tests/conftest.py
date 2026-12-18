"""Shared fixtures: skill rows as they are stored in config subentries.

Row data is wrapped in `MappingProxyType` on purpose: that is what a real
`ConfigSubentry` holds, and reading rows as if it were a `dict` (the
`isinstance(data, dict)` shape) sees nothing — which is how a stored skill
looked like nothing worth keeping and was deleted at startup.

Rows from the retired shapes (a skill naming a set, a set holding a list of
skills) are built by the `legacy_*` helpers, because migration is exactly the
part that has to read them.
"""

from __future__ import annotations

import asyncio
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components"))

from ha_assist_skills.const import (  # noqa: E402
    CONF_API_ID,
    CONF_BODY,
    DOMAIN,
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
    SUBENTRY_TYPE_SET_LEGACY,
    SUBENTRY_TYPE_SKILL,
)

from ha_assist_skills.model import slug_for  # noqa: E402


def with_hass(coro_fn):
    """Run an async check against a real HomeAssistant instance.

    Template validation needs a hass in the running context (``cv.template``
    refuses without one), so anything touching the template selector or rendering
    gets the real object rather than a stand-in.
    """
    import homeassistant.core as core

    async def run():
        with tempfile.TemporaryDirectory() as tmp:
            hass = core.HomeAssistant(Path(tmp))
            try:
                return await coro_fn(hass)
            finally:
                await hass.async_stop()

    return asyncio.run(run())


@dataclass
class FakeSubentry:
    """A row as the config entry holds it: a type, a title, and its data."""

    subentry_id: str
    title: str
    data: Any = field(default_factory=dict)
    subentry_type: str = SUBENTRY_TYPE_SKILL
    unique_id: str | None = None

    def __post_init__(self) -> None:
        """Read as core reads it. A `MappingProxyType` is not a `dict`, and any
        check that assumes one is the bug this fixture exists to catch."""
        if not isinstance(self.data, MappingProxyType):
            self.data = MappingProxyType(dict(self.data))


class FakeEntry:
    """Enough of a ConfigEntry for the registry: id, domain, title, data, rows."""

    entry_id = "entry-1"
    domain = DOMAIN

    def __init__(
        self,
        subentries: dict[str, FakeSubentry] | None = None,
        title: str = "Weather",
        data: dict[str, Any] | None = None,
    ) -> None:
        self.subentries = dict(subentries or {})
        self.title = title
        self.data = dict(data or {})


def replace_row(row: FakeSubentry, *, title: str | None = None, **changes: Any) -> FakeSubentry:
    """A row with some of its data changed.

    Core's rows are immutable, so an edit — changing a body, renaming a skill —
    is a new row rather than a mutation. Tests that simulate an edit have to do
    the same, or they would pass on a shape core never produces.
    """
    data = dict(row.data) | changes
    return FakeSubentry(
        subentry_id=row.subentry_id,
        title=row.title if title is None else title,
        data=data,
        subentry_type=row.subentry_type,
        unique_id=row.unique_id,
    )


def drop_field(row: FakeSubentry, key: str) -> FakeSubentry:
    """The same row without one field — what a cleanup pass writes back.

    ``replace_row`` merges, so it cannot remove anything: a cleanup writes a row
    built without the legacy key, which is what this does.
    """
    data = {name: value for name, value in row.data.items() if name != key}
    return FakeSubentry(
        subentry_id=row.subentry_id,
        title=row.title,
        data=data,
        subentry_type=row.subentry_type,
        unique_id=row.unique_id,
    )


def skill_dict(
    name: str,
    description: str = "Use when the user asks about this.",
    body: str = "# Procedure\nDo the thing.",
    slug: str | None = None,
) -> dict[str, Any]:
    """One skill as a plain record — the shape model.validate_skill accepts.
    Omitting the slug is deliberate: a stored entry can predate it, and reading
    must still work."""
    stored: dict[str, Any] = {
        CONF_NAME: name,
        CONF_DESCRIPTION: description,
        CONF_BODY: body,
    }
    if slug is not None:
        stored[CONF_SLUG] = slug
    return stored


def make_skill(
    subentry_id: str,
    name: str,
    description: str = "Use when the user asks about this.",
    body: str = "# Procedure\nDo the thing.",
    slug: str | None = None,
    tools: list[dict[str, Any]] | None = None,
) -> FakeSubentry:
    """A skill row as this flow writes it: the title is the name, and the
    identifier is stored beside the procedure's parts."""
    data: dict[str, Any] = {
        CONF_SLUG: slug if slug is not None else slug_for(name),
        CONF_DESCRIPTION: description,
        CONF_BODY: body,
    }
    if tools is not None:
        data[CONF_TOOLS] = list(tools)
    return FakeSubentry(
        subentry_id=subentry_id,
        title=name,
        data=data,
        subentry_type=SUBENTRY_TYPE_SKILL,
    )


def declared_tool(
    name: str = "Forecast today",
    action: str = "weather.get_forecasts",
    description: str = "Today's day and night outlook.",
    data: dict[str, Any] | None = None,
    read_only: bool = True,
    parameters: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A capability as a row stores it, after the form parsed it from YAML."""
    row: dict[str, Any] = {
        CONF_TOOL_NAME: name,
        CONF_TOOL_DESCRIPTION: description,
        CONF_TOOL_ACTION: action,
        CONF_TOOL_DATA: data if data is not None else {"type": "twice_daily"},
        CONF_TOOL_READ_ONLY: read_only,
    }
    if parameters:
        row[CONF_TOOL_PARAMETERS] = parameters
    return row


def parameter(
    name: str = "entity_id",
    description: str = "The weather entity to read.",
    required: bool = True,
    enum: list[str] | None = None,
) -> dict[str, Any]:
    """One field of an action offered to the assistant."""
    entry: dict[str, Any] = {
        CONF_NAME: name,
        CONF_DESCRIPTION: description,
        "required": required,
    }
    if enum is not None:
        entry["enum"] = enum
    return entry


def legacy_skill_pointing_at_a_set(
    subentry_id: str, set_id: str, name: str, **fields: Any
) -> FakeSubentry:
    """A skill row written by the shape that grouped skills under a set."""
    data: dict[str, Any] = {
        CONF_SET: set_id,
        CONF_NAME: name,
        CONF_DESCRIPTION: fields.get("description", "Use when asked."),
        CONF_BODY: fields.get("body", "# Procedure\nDo the thing."),
    }
    if "slug" in fields:
        data[CONF_SLUG] = fields["slug"]
    return FakeSubentry(
        subentry_id=subentry_id,
        title=name,
        data=data,
        subentry_type=SUBENTRY_TYPE_SKILL,
    )


def legacy_set_row(
    subentry_id: str,
    title: str = "Weather",
    description: str = "",
    legacy_skills: list[dict[str, Any]] | None = None,
) -> FakeSubentry:
    """A retired set row. `legacy_skills` is the pre-rows field."""
    data: dict[str, Any] = {CONF_DESCRIPTION: description}
    if legacy_skills is not None:
        data[CONF_SKILLS] = list(legacy_skills)
    return FakeSubentry(
        subentry_id=subentry_id,
        title=title,
        data=data,
        subentry_type=SUBENTRY_TYPE_SET_LEGACY,
    )


def weather_entry() -> FakeEntry:
    """The shape of a working install: one bundle, two skills."""
    return FakeEntry(
        {
            "skill-a": make_skill(
                "skill-a",
                "Weather today",
                "The outlook for today.",
                "# Today\nRead the weather entity.",
            ),
            "skill-b": make_skill(
                "skill-b",
                "Tomorrow",
                "The forecast for tomorrow.",
                "# Tomorrow\nRead the forecast for tomorrow.",
            ),
        },
        title="Weather",
        data={CONF_API_ID: "ha_assist_skills_weather"},
    )
