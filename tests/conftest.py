"""Shared fixtures: sets and skills as they are stored in config subentries.

Row data is wrapped in `MappingProxyType` on purpose: that is what a real
`ConfigSubentry` holds, and reading rows as if it were a `dict` (the
`isinstance(data, dict)` shape) sees nothing — which is how a stored skill
looked like an orphan and was deleted at startup.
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
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SET,
    CONF_SKILLS,
    CONF_SLUG,
    SUBENTRY_TYPE_SET,
    SUBENTRY_TYPE_SKILL,
)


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
    subentry_type: str = SUBENTRY_TYPE_SET
    unique_id: str | None = None

    def __post_init__(self) -> None:
        """Read as core reads it. A `MappingProxyType` is not a `dict`, and any
        check that assumes one is the bug this fixture exists to catch."""
        if not isinstance(self.data, MappingProxyType):
            self.data = MappingProxyType(dict(self.data))


class FakeEntry:
    """Enough of a ConfigEntry for the registry: id and subentries."""

    entry_id = "entry-1"

    def __init__(self, subentries: dict[str, FakeSubentry] | None = None) -> None:
        self.subentries = dict(subentries or {})


def replace_row(row: FakeSubentry, *, title: str | None = None, **changes: Any) -> FakeSubentry:
    """A row with some of its data changed.

    Core's rows are immutable, so an edit — changing a body, moving a skill to
    another set — is a new row rather than a mutation. Tests that simulate an
    edit have to do the same, or they would pass on a shape core never produces.
    """
    data = dict(row.data) | changes
    return FakeSubentry(
        subentry_id=row.subentry_id,
        title=row.title if title is None else title,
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


def make_set(
    subentry_id: str,
    title: str = "Weather",
    description: str = "",
    legacy_skills: list[dict[str, Any]] | None = None,
) -> FakeSubentry:
    """A set row. `legacy_skills` is the pre-rows field, used by migration tests."""
    data: dict[str, Any] = {CONF_DESCRIPTION: description}
    if legacy_skills is not None:
        data[CONF_SKILLS] = list(legacy_skills)
    return FakeSubentry(subentry_id=subentry_id, title=title, data=data)


def make_skill(
    subentry_id: str,
    set_id: str,
    name: str,
    description: str = "Use when the user asks about this.",
    body: str = "# Procedure\nDo the thing.",
    slug: str | None = None,
) -> FakeSubentry:
    """A skill row: its title is its name, and it points at its set."""
    data: dict[str, Any] = {CONF_SET: set_id, CONF_DESCRIPTION: description, CONF_BODY: body}
    if slug is not None:
        data[CONF_SLUG] = slug
    return FakeSubentry(
        subentry_id=subentry_id,
        title=name,
        data=data,
        subentry_type=SUBENTRY_TYPE_SKILL,
    )


def weather_entry() -> FakeEntry:
    """The shape of a working install: one set, two skills."""
    return FakeEntry(
        {
            "set-1": make_set("set-1", "Weather", "Anything about the weather."),
            "skill-a": make_skill(
                "skill-a",
                "set-1",
                "Weather today",
                "The outlook for today.",
                "# Today\nRead the weather entity.",
            ),
            "skill-b": make_skill(
                "skill-b",
                "set-1",
                "Tomorrow",
                "The forecast for tomorrow.",
                "# Tomorrow\nRead the forecast for tomorrow.",
            ),
        }
    )
