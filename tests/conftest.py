"""Shared fixtures: skill sets as they are stored in config subentries."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components"))

from ha_assist_skills.const import (  # noqa: E402
    CONF_BODY,
    CONF_DESCRIPTION,
    CONF_NAME,
    CONF_SKILLS,
    CONF_SLUG,
    SUBENTRY_TYPE_SET,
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
    """A skill set, as the config entry holds it: a title and its data."""

    subentry_id: str
    title: str
    data: dict[str, Any] = field(default_factory=dict)
    subentry_type: str = SUBENTRY_TYPE_SET
    unique_id: str | None = None


class FakeEntry:
    """Enough of a ConfigEntry for the registry: id and subentries."""

    entry_id = "entry-1"

    def __init__(self, subentries: dict[str, FakeSubentry] | None = None) -> None:
        self.subentries = dict(subentries or {})


def skill_dict(
    name: str,
    description: str = "Use when the user asks about this.",
    body: str = "# Procedure\nDo the thing.",
    slug: str | None = None,
) -> dict[str, Any]:
    """One stored skill. Omitting the slug is deliberate: a stored entry can
    predate it, and reading must still work."""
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
    skills: list[dict[str, Any]] | None = None,
) -> FakeSubentry:
    return FakeSubentry(
        subentry_id=subentry_id,
        title=title,
        data={CONF_DESCRIPTION: description, CONF_SKILLS: list(skills or [])},
    )
